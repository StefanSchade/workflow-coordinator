"""Offline Codex/OpenAI strict Structured Outputs conformance tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    AgentExecutionRequest,
    Invocation,
    ResultValidationError,
    validated_result,
)
from workflow_coordinator.codex_adapter import (
    ENVIRONMENT_NAMES as CODEX_ENVIRONMENT_NAMES,
    CodexCliAdapter,
    OpenAIStrictSchemaError,
    assert_openai_strict_schema,
    structured_result_envelope_openai_schema,
)
from workflow_coordinator.model import ResultContractKind, UsageCoverage
from workflow_coordinator.structured_result_schema import COMMIT_INTENT_PATHS_DESCRIPTION
from workflow_coordinator.serialization import (
    EXISTING_FINDING_DELTA_KEYS,
    FINDING_CITATION_KEYS,
    FINDING_TRANSITION_KEYS,
    NEW_FINDING_DELTA_KEYS,
    NEW_FINDING_DELTA_V2_KEYS,
    ROUTING_RESULT_REQUIRED_KEYS,
    ROUTING_RESULT_V2_REQUIRED_KEYS,
)


_PERMITTED_ROUTES = ("accept", "correction")


def _invocation(run_id: str = "RUN-A", hop_id: str = "H003", invocation_id: str = "INV-X") -> Invocation:
    return Invocation(run_id, hop_id, invocation_id)


def _envelope_schema(invocation: Invocation | None = None) -> dict:
    """The projection is invocation-specific, so every schema test dispatches one."""
    return structured_result_envelope_openai_schema(
        invocation or _invocation(), permitted_routes=_PERMITTED_ROUTES
    )


def test_exact_codex_projection_conforms_to_supported_openai_strict_subset():
    assert_openai_strict_schema(_envelope_schema())


def test_schema_version_uses_the_documented_single_value_enum_in_both_envelopes():
    schema = _envelope_schema()
    assert schema["properties"]["schema_version"] == {"type": "integer", "enum": [1]}
    assert schema["properties"]["result"]["properties"]["schema_version"] == {"type": "integer", "enum": [1]}


def test_conformance_rejects_both_historical_live_defects():
    opaque = _envelope_schema()
    opaque["properties"]["result"] = {"type": "object"}
    with pytest.raises(OpenAIStrictSchemaError, match="object must be strict"):
        assert_openai_strict_schema(opaque)
    untyped_enum = _envelope_schema()
    del untyped_enum["properties"]["schema_version"]["type"]
    with pytest.raises(OpenAIStrictSchemaError, match="explicit type"):
        assert_openai_strict_schema(untyped_enum)


def test_conformance_walks_nested_properties_arrays_and_nullable_anyof_branches():
    schema = _envelope_schema()
    nested = schema["properties"]["result"]["properties"]
    del nested["findings"]["items"]["anyOf"][0]["properties"]["invariant"]["type"]
    with pytest.raises(OpenAIStrictSchemaError, match="invariant: explicit type"):
        assert_openai_strict_schema(schema)
    schema = _envelope_schema()
    del schema["properties"]["result"]["properties"]["escalation"]["anyOf"][0]["type"]
    with pytest.raises(OpenAIStrictSchemaError, match=r"anyOf\[0\]: explicit type"):
        assert_openai_strict_schema(schema)


def test_projection_derives_from_canonical_semantic_contract_facts():
    result = _envelope_schema()["properties"]["result"]
    assert set(result["required"]) == set(ROUTING_RESULT_REQUIRED_KEYS)
    new_finding, existing_finding = result["properties"]["findings"]["items"]["anyOf"]
    assert set(new_finding["required"]) == set(NEW_FINDING_DELTA_KEYS)
    assert set(existing_finding["required"]) == set(EXISTING_FINDING_DELTA_KEYS)
    assert "invariant" not in existing_finding["properties"]
    assert "blocking" not in existing_finding["properties"]
    commit_intent = result["properties"]["commit_intent"]["anyOf"][1]
    assert commit_intent["properties"]["paths"] == {
        "type": "array", "items": {"type": "string"},
        "description": COMMIT_INTENT_PATHS_DESCRIPTION,
    }
    assert commit_intent["required"] == ["paths", "subject"]


def test_result_v2_projection_is_strict_closed_and_null_only_for_later_slice_records():
    schema = structured_result_envelope_openai_schema(_invocation(), 2, permitted_routes=_PERMITTED_ROUTES)
    assert_openai_strict_schema(schema)
    assert schema["properties"]["schema_version"]["enum"] == [2]
    result = schema["properties"]["result"]
    assert set(result["required"]) == set(ROUTING_RESULT_V2_REQUIRED_KEYS)
    new_finding, existing_finding = result["properties"]["findings"]["items"]["anyOf"]
    assert set(new_finding["required"]) == set(NEW_FINDING_DELTA_V2_KEYS)
    assert "local_ref" not in existing_finding["properties"]
    for field in ("diagnosis", "strategy_revision", "strategy_assessment"):
        assert result["properties"][field]["anyOf"][0] == {"type": "null"}
        assert result["properties"][field]["anyOf"][1]["additionalProperties"] is False


def test_v3_projection_is_available_only_to_work_and_review_families():
    worker = structured_result_envelope_openai_schema(
        _invocation(), 3, ResultContractKind.WORK_RESULT, permitted_routes=_PERMITTED_ROUTES
    )
    review = structured_result_envelope_openai_schema(
        _invocation(), 3, ResultContractKind.REVIEW_VERDICT, permitted_routes=_PERMITTED_ROUTES
    )
    for schema in (worker, review):
        assert_openai_strict_schema(schema)
        findings = schema["properties"]["result"]["properties"]["findings"]["items"]["anyOf"]
        new_finding, citation, transition = findings
        assert "local_ref" in new_finding["properties"]
        assert set(citation["required"]) == {"finding_id", "evidence_refs"}
        assert set(transition["properties"]) == {"finding_id", "target", "evidence_refs"}
    with pytest.raises(OpenAIStrictSchemaError, match="unsupported"):
        structured_result_envelope_openai_schema(
            _invocation(), 3, ResultContractKind.GENERIC_ROUTING_RESULT,
            permitted_routes=_PERMITTED_ROUTES,
        )


def test_codex_execute_admits_only_the_v3_family_pairs(tmp_path: Path):
    executable = tmp_path / "fake-codex"
    executable.write_text("#!/usr/bin/env python3\npass\n")
    executable.chmod(0o755)
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable=str(executable)
    )
    request = AgentExecutionRequest(
        _invocation(), "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
        contract_version=3, result_contract_kind=ResultContractKind.WORK_RESULT,
        permitted_routes=_PERMITTED_ROUTES,
    )
    adapter.execute(request)
    emitted = json.loads(
        (tmp_path / "structured-result.schema.json").read_text(encoding="utf-8")
    )
    assert emitted == structured_result_envelope_openai_schema(
        request.invocation, 3, ResultContractKind.WORK_RESULT, permitted_routes=_PERMITTED_ROUTES
    )
    with pytest.raises(RuntimeError, match="unsupported result contract version"):
        adapter.execute(
            AgentExecutionRequest(
                _invocation(), "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
                contract_version=3,
                result_contract_kind=ResultContractKind.GENERIC_ROUTING_RESULT,
                permitted_routes=_PERMITTED_ROUTES,
            )
        )


def test_contract_version_selector_defaults_to_v1_and_rejects_mixed_envelopes():
    invocation = _invocation()
    result_v2 = {
        "schema_version": 2,
        "outcome": "completed",
        "requested_route": "done",
        "scope_changed": False,
        "requires_human": False,
        "escalation": None,
        "findings": [],
        "claimed_commits": [],
        "commit_intent": None,
        "evidence_refs": [],
        "summary": "done",
        "coverage_claims": [],
        "convergence_assessments": [],
        "diagnosis": None,
        "strategy_revision": None,
        "strategy_assessment": None,
    }
    envelope = json.dumps({
        "schema_version": 2,
        "run_id": invocation.run_id,
        "hop_id": invocation.hop_id,
        "invocation_id": invocation.invocation_id,
        "result": result_v2,
    })
    assert validated_result(envelope, invocation, 2).schema_version == 2
    with pytest.raises(ResultValidationError, match="unsupported schema version"):
        validated_result(envelope, invocation)

    mixed = json.loads(envelope)
    mixed["schema_version"] = 1
    with pytest.raises(ResultValidationError, match="does not match"):
        validated_result(json.dumps(mixed), invocation, 1)


@pytest.mark.parametrize("contract_version", [1, 2])
def test_codex_execute_uses_the_generic_kind_for_both_legacy_versions(
    tmp_path: Path, contract_version: int,
):
    executable = tmp_path / "fake-codex"
    executable.write_text("#!/usr/bin/env python3\npass\n")
    executable.chmod(0o755)
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable=str(executable)
    )
    request = AgentExecutionRequest(
        _invocation(), "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
        contract_version=contract_version,
        result_contract_kind=ResultContractKind.GENERIC_ROUTING_RESULT,
        permitted_routes=_PERMITTED_ROUTES,
    )
    adapter.execute(request)
    emitted = json.loads(
        (tmp_path / "structured-result.schema.json").read_text(encoding="utf-8")
    )
    assert emitted == structured_result_envelope_openai_schema(
        request.invocation, contract_version, permitted_routes=_PERMITTED_ROUTES
    )


def test_codex_argv_is_adapter_owned_and_request_is_provider_neutral(tmp_path: Path):
    request = AgentExecutionRequest(
        Invocation("RUN", "H001", "INV"), "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 1,
        permitted_routes=_PERMITTED_ROUTES,
    )
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable="fake-codex"
    )
    argv = adapter.argv(request, tmp_path / "schema.json", tmp_path / "result.json")
    assert argv == (
        "fake-codex", "--ask-for-approval", "never", "exec", "--ephemeral", "--json",
        "--color", "never", "--sandbox", "workspace-write", "--model", "explicit-model",
        "-c", 'model_reasoning_effort="high"',
        "-c", "sandbox_workspace_write.network_access=true", "--cd", str(tmp_path.resolve()),
        "--output-schema", str(tmp_path / "schema.json"),
        "--output-last-message", str(tmp_path / "result.json"), "-",
    )
    assert sum("sandbox_workspace_write.network_access" in arg for arg in argv) == 1
    assert "codex" not in request.result_contract
    assert not hasattr(adapter, "outcome")


@pytest.mark.parametrize("returncode", [0, 7])
def test_execute_preserves_cwd_input_and_results_with_the_composed_environment(
        tmp_path: Path, monkeypatch, returncode: int):
    """D5: the child receives the composed environment, not the inherited
    one -- an unrelated launch variable and a credential stay behind, a
    declared name and the base pass."""
    repository = tmp_path / "repository"
    repository.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WFC_CODEX_TEST_INHERITED", "synthetic-parent-value")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-secret")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("HOME", "/example/home")
    captured = tmp_path / "captured.json"
    candidate = json.dumps({
        "schema_version": 1, "run_id": "RUN", "hop_id": "H001", "invocation_id": "INV",
        "result": {"schema_version": 1, "outcome": "completed", "requested_route": "accept",
                   "scope_changed": False, "requires_human": False, "escalation": None,
                   "findings": [], "claimed_commits": [], "commit_intent": None,
                   "evidence_refs": [], "summary": "synthetic result"},
    })
    executable = tmp_path / "fake-codex"
    executable.write_text(
        "#!/usr/bin/env python3\nimport json, os, sys\nfrom pathlib import Path\n"
        f"Path({str(captured)!r}).write_text(json.dumps({{\n"
        "'argv': sys.argv[1:], 'cwd': os.getcwd(), 'prompt': sys.stdin.read(),\n"
        "'environment': dict(os.environ)}))\n"
        "output = Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        f"output.write_text({candidate!r})\n"
        "print('synthetic stdout')\nprint('synthetic stderr', file=sys.stderr)\n"
        f"raise SystemExit({returncode})\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    request = AgentExecutionRequest(
        Invocation("RUN", "H001", "INV"), "exact prompt\nsecond line\n", repository,
        ROUTING_RESULT_ENVELOPE_CONTRACT, 5, permitted_routes=_PERMITTED_ROUTES,
    )
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable=str(executable)
    )

    outcome = adapter.execute(request)

    observed = json.loads(captured.read_text(encoding="utf-8"))
    environment = observed.pop("environment")
    assert observed == {
        "argv": list(adapter.argv(
            request, tmp_path / "structured-result.schema.json", tmp_path / "result-message.json"
        )[1:]),
        "cwd": str(tmp_path), "prompt": request.prompt,
    }
    assert "WFC_CODEX_TEST_INHERITED" not in environment and "OPENAI_API_KEY" not in environment
    assert environment["HTTPS_PROXY"] == "http://proxy.example:3128"
    assert environment["HOME"] == "/example/home"
    # The interpreter may itself add a coerced LC_CTYPE (PEP 538), which is a
    # declared name anyway; nothing outside the composition appears.
    assert set(environment) <= {
        "PATH", "HOME", "USER", "LANG", "TMPDIR", "TMP", "TEMP", *CODEX_ENVIRONMENT_NAMES}
    assert observed["argv"][observed["argv"].index("--cd") + 1] == str(repository.resolve())
    assert outcome.candidate_result == candidate
    assert validated_result(outcome.candidate_result, request.invocation).requested_route == "accept"
    assert outcome.returncode == returncode
    assert outcome.timed_out is False
    assert outcome.stdout == "synthetic stdout\n"
    assert outcome.stderr == "synthetic stderr\n"
    assert outcome.diagnostics == (() if returncode == 0 else ("Codex CLI exited 7",))


def test_pathologically_nested_stdout_never_raises_out_of_execute_and_candidate_still_lands(tmp_path: Path):
    # F004: json.loads() raises RecursionError (not JSONDecodeError) on very
    # deep nesting; usage parsing of raw stdout must never let that escape
    # execute() and must never prevent an otherwise-valid candidate result
    # from reaching the engine.
    repository = tmp_path / "repository"
    repository.mkdir()
    candidate = json.dumps({
        "schema_version": 1, "run_id": "RUN", "hop_id": "H001", "invocation_id": "INV",
        "result": {"schema_version": 1, "outcome": "completed", "requested_route": "accept",
                   "scope_changed": False, "requires_human": False, "escalation": None,
                   "findings": [], "claimed_commits": [], "commit_intent": None,
                   "evidence_refs": [], "summary": "synthetic result"},
    })
    executable = tmp_path / "fake-codex"
    executable.write_text(
        "#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n"
        "output = Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        f"output.write_text({candidate!r})\n"
        "sys.stdout.write('[' * 200000 + ']' * 200000)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    request = AgentExecutionRequest(
        Invocation("RUN", "H001", "INV"), "prompt", repository,
        ROUTING_RESULT_ENVELOPE_CONTRACT, 5, permitted_routes=_PERMITTED_ROUTES,
    )
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable=str(executable)
    )

    outcome = adapter.execute(request)

    assert outcome.candidate_result == candidate
    assert outcome.returncode == 0
    assert outcome.usage.coverage is UsageCoverage.NONE


def test_adapter_rejects_an_unsupported_result_contract_before_launch(tmp_path: Path):
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable="must-not-run"
    )
    request = AgentExecutionRequest(Invocation("RUN", "H001", "INV"), "prompt", tmp_path, "other-contract", 1)
    with pytest.raises(RuntimeError, match="unsupported result contract"):
        adapter.execute(request)


def test_projected_worker_and_review_schemas_have_disjoint_vocabulary():
    worker = structured_result_envelope_openai_schema(
        _invocation(), 1, ResultContractKind.WORK_RESULT, permitted_routes=_PERMITTED_ROUTES
    )["properties"]["result"]
    review = structured_result_envelope_openai_schema(
        _invocation(), 1, ResultContractKind.REVIEW_VERDICT, permitted_routes=_PERMITTED_ROUTES
    )["properties"]["result"]
    assert "outcome" not in worker["properties"]
    assert worker["properties"]["status"]["enum"] == ["completed", "blocked"]
    assert "changes_required" not in str(worker)
    assert "status" not in review["properties"]
    assert review["properties"]["verdict"]["enum"] == ["accept", "changes_required"]


def test_adapter_rejects_an_unsupported_selected_kind_before_launch(tmp_path: Path):
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable="must-not-run"
    )
    request = AgentExecutionRequest(
        Invocation("RUN", "H001", "INV"), "prompt", tmp_path,
        ROUTING_RESULT_ENVELOPE_CONTRACT, 1,
        result_contract_kind="future-kind",  # type: ignore[arg-type]
    )
    with pytest.raises(RuntimeError, match="unsupported result contract kind"):
        adapter.execute(request)


def test_production_adapter_has_no_model_or_reasoning_fallback(tmp_path: Path):
    with pytest.raises(TypeError):
        CodexCliAdapter(tmp_path)
    with pytest.raises(ValueError, match="explicit and non-empty"):
        CodexCliAdapter(tmp_path, model="", reasoning_effort="high")


def test_conformance_rejects_constructs_outside_the_projection_subset():
    schema = _envelope_schema()
    schema["properties"]["result"]["oneOf"] = []
    with pytest.raises(OpenAIStrictSchemaError, match="unsupported keywords"):
        assert_openai_strict_schema(schema)
    schema = _envelope_schema()
    schema["properties"]["schema_version"] = {"type": "integer", "const": 1}
    with pytest.raises(OpenAIStrictSchemaError, match="unsupported keywords"):
        assert_openai_strict_schema(schema)


def test_dispatched_correlation_identity_is_projected_as_exact_value_enums():
    schema = _envelope_schema(_invocation("RUN-A", "H003", "INV-X"))["properties"]
    assert schema["run_id"] == {"type": "string", "enum": ["RUN-A"]}
    assert schema["hop_id"] == {"type": "string", "enum": ["H003"]}
    assert schema["invocation_id"] == {"type": "string", "enum": ["INV-X"]}


def test_identity_projection_is_invocation_specific_with_no_unconstrained_fallback():
    first = _envelope_schema(_invocation("RUN-A", "H003", "INV-X"))["properties"]
    second = _envelope_schema(_invocation("RUN-B", "H004", "INV-Y"))["properties"]
    for field in ("run_id", "hop_id", "invocation_id"):
        assert first[field] != second[field]
        assert len(first[field]["enum"]) == 1 and len(second[field]["enum"]) == 1
    with pytest.raises(TypeError):
        structured_result_envelope_openai_schema()


def test_invocation_specific_identity_projection_stays_inside_the_strict_subset():
    schema = _envelope_schema(_invocation("RUN-A", "H003", "INV-X"))
    assert_openai_strict_schema(schema)
    del schema["properties"]["run_id"]["type"]
    with pytest.raises(OpenAIStrictSchemaError, match="run_id: explicit type"):
        assert_openai_strict_schema(schema)


def test_execute_writes_the_schema_derived_from_the_exact_dispatched_invocation(tmp_path: Path):
    executable = tmp_path / "fake-codex"
    executable.write_text("#!/usr/bin/env python3\npass\n")
    executable.chmod(0o755)
    invocation = _invocation("RUN-WIRED", "H007", "INV-WIRED")
    request = AgentExecutionRequest(
        invocation, "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
        permitted_routes=_PERMITTED_ROUTES,
    )
    adapter = CodexCliAdapter(tmp_path, model="explicit-model", reasoning_effort="high", executable=str(executable))

    adapter.execute(request)

    emitted = json.loads((tmp_path / "structured-result.schema.json").read_text(encoding="utf-8"))
    assert emitted == structured_result_envelope_openai_schema(invocation, permitted_routes=_PERMITTED_ROUTES)
    assert emitted["properties"]["run_id"]["enum"] == ["RUN-WIRED"]


def test_execute_never_repairs_a_divergent_returned_identity(tmp_path: Path):
    """The adapter must not manufacture the identity ``validated_result`` checks."""
    divergent = json.dumps({
        "schema_version": 1, "run_id": "RUN-WIRED,", "hop_id": "H007", "invocation_id": "INV-WIRED",
        "result": {"schema_version": 1, "outcome": "completed", "requested_route": "done",
                   "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                   "claimed_commits": [], "commit_intent": None, "evidence_refs": [], "summary": "done"},
    })
    executable = tmp_path / "fake-codex"
    executable.write_text(
        "#!/usr/bin/env python3\nfrom pathlib import Path\n"
        f"Path({str(tmp_path / 'result-message.json')!r}).write_text({divergent!r})\n"
    )
    executable.chmod(0o755)
    invocation = _invocation("RUN-WIRED", "H007", "INV-WIRED")
    request = AgentExecutionRequest(
        invocation, "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
        permitted_routes=_PERMITTED_ROUTES,
    )
    adapter = CodexCliAdapter(tmp_path, model="explicit-model", reasoning_effort="high", executable=str(executable))

    outcome = adapter.execute(request)

    assert json.loads(outcome.candidate_result)["run_id"] == "RUN-WIRED,"
    with pytest.raises(ResultValidationError, match="does not correlate"):
        validated_result(outcome.candidate_result, invocation)


def test_requested_route_is_projected_as_the_exact_permitted_route_enum():
    """H001 correction: ``requested_route`` must enumerate current-phase routes,
    never an unconstrained string an agent could satisfy with ``""``."""
    schema = structured_result_envelope_openai_schema(
        _invocation(), permitted_routes=("accept", "correction")
    )
    requested_route_schema = schema["properties"]["result"]["properties"]["requested_route"]
    assert requested_route_schema == {"type": "string", "enum": ["accept", "correction"]}
    assert "" not in requested_route_schema["enum"]


def test_findings_surface_is_projected_from_the_admitted_finding_authority():
    """AD-4/H1: the ``findings`` surface follows the admitted phase's own
    ``finding_authority``, so a disposition that phase cannot perform is
    unexpressible instead of merely refused later by the reducer."""
    def finding_shapes(finding_authority, contract_version=1):
        schema = structured_result_envelope_openai_schema(
            _invocation(), contract_version, ResultContractKind.WORK_RESULT,
            permitted_routes=_PERMITTED_ROUTES, finding_authority=finding_authority,
        )
        assert_openai_strict_schema(schema)
        return schema["properties"]["result"]["properties"]["findings"]["items"]["anyOf"]

    # An empty authority admits no authoritative state transition: the only
    # state left is ``open``, which needs none, and v3's transition shape is
    # not projected at all.
    for shape in finding_shapes(()):
        assert shape["properties"]["proposed_state"]["enum"] == ["open"]
    new_finding, citation = finding_shapes((), 3)
    assert set(citation["required"]) == set(FINDING_CITATION_KEYS)
    assert new_finding["properties"]["proposed_state"]["enum"] == ["open"]

    # ``resolve`` admits exactly the resolution shape, and nothing else.
    for shape in finding_shapes(("resolve",)):
        assert shape["properties"]["proposed_state"]["enum"] == ["open", "resolved"]
    transition = finding_shapes(("resolve",), 3)[2]
    assert set(transition["required"]) == set(FINDING_TRANSITION_KEYS)
    assert transition["properties"]["target"]["anyOf"] == [
        {"type": "object", "additionalProperties": False, "required": ["state"],
         "properties": {"state": {"type": "string", "enum": ["resolved"]}}},
    ]


def test_dispatched_schema_carries_the_requests_finding_authority(tmp_path: Path):
    """The narrowing is only worth anything if the admitted authority actually
    reaches the dispatched provider schema, so assert the written artifact."""
    executable = tmp_path / "fake-codex"
    executable.write_text("#!/usr/bin/env python3\npass\n")
    executable.chmod(0o755)
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable=str(executable)
    )
    adapter.execute(AgentExecutionRequest(
        _invocation(), "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
        permitted_routes=_PERMITTED_ROUTES, finding_authority=("resolve",),
    ))

    emitted = json.loads((tmp_path / "structured-result.schema.json").read_text(encoding="utf-8"))

    assert emitted == structured_result_envelope_openai_schema(
        _invocation(), permitted_routes=_PERMITTED_ROUTES, finding_authority=("resolve",)
    )
    for shape in emitted["properties"]["result"]["properties"]["findings"]["items"]["anyOf"]:
        assert shape["properties"]["proposed_state"]["enum"] == ["open", "resolved"]


@pytest.mark.parametrize(
    "kind",
    [
        ResultContractKind.GENERIC_ROUTING_RESULT,
        ResultContractKind.WORK_RESULT,
        ResultContractKind.REVIEW_VERDICT,
    ],
)
def test_every_result_family_projects_the_same_corrected_requested_route_enum(kind):
    schema = structured_result_envelope_openai_schema(
        _invocation(), 1, kind, permitted_routes=_PERMITTED_ROUTES
    )
    assert schema["properties"]["result"]["properties"]["requested_route"] == {
        "type": "string", "enum": list(_PERMITTED_ROUTES),
    }


def test_schema_builder_fails_closed_on_an_empty_permitted_route_set():
    """Item 6: an incoherent (empty) permitted-route set must refuse to build a
    schema rather than inventing a route or falling back to an unconstrained
    string (which is exactly how the original defect admitted ``""``)."""
    with pytest.raises(
        OpenAIStrictSchemaError, match="requires at least one current-phase permitted route"
    ):
        structured_result_envelope_openai_schema(_invocation(), permitted_routes=())


def test_codex_execute_fails_closed_before_any_provider_invocation_when_unroutable(tmp_path: Path):
    executable = tmp_path / "must-not-run"
    adapter = CodexCliAdapter(
        tmp_path, model="explicit-model", reasoning_effort="high", executable=str(executable)
    )
    request = AgentExecutionRequest(
        _invocation(), "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
        permitted_routes=(),
    )
    with pytest.raises(RuntimeError, match="no permitted routes"):
        adapter.execute(request)
    assert not (tmp_path / "structured-result.schema.json").exists()
    assert not executable.exists()
