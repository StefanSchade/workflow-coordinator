"""Consumer-neutral BP2b compile/verify coverage against a real non-Python repository.

Every fixture repository here is a disposable, from-scratch Git repository
with no WFC governance/self-development files and no Python-project
assumptions -- the whole point of BP2b.  Package-owned resources come from
this installed checkout's own ``resources/roles/*.txt``; nothing here reads
or writes `governance/`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import subprocess
from pathlib import Path

import pytest
import yaml

from workflow_coordinator import commissioning
from workflow_coordinator.commissioning import CommissionError, compile_commission
from workflow_coordinator.frontdoor.config import (
    BOUNDARY_SOURCE_CONFIG,
    BOUNDARY_SOURCE_DEFAULT,
    consumer_config_from_yaml,
    execution_defaults_from_flags,
    execution_overrides_from_flags,
    resolve_execution,
)
from workflow_coordinator.frontdoor.request import consumer_request_from_yaml
from workflow_coordinator.frontdoor.verify import verify_commission
from workflow_coordinator.serialization import run_execution_configuration_from_yaml
from tests.support import phase, profile, route


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A from-scratch, non-Python, non-WFC repository."""

    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks/check.sh"
    check.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src/app.txt").write_text("hello\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests/app_test.txt").write_text("hello\n", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs/reviews").mkdir()
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable non-Python consumer repository")
    assert not list(repo.rglob("*.py")) and not (repo / "pyproject.toml").exists()
    assert not (repo / "governance").exists()
    return repo


def simple_request_text(head: str, *, scope: str = "src, tests") -> str:
    return f"""schema_version: 1
commission_id: consumer-simple-test
work_item_id: WI-CONSUMER-SIMPLE-TEST
authority_source: Maintainer authorizes the stated bounded consumer test only.
program: {{id: simple, revision: v1}}
task:
  title: Consumer simple test
  body: Compile the consumer-neutral simple program.
  acceptance: The compiled bundle admits without a provider call.
  withheld_authority: Nothing outside the requested scope is authorized.
  escalation_default: Use a typed scope escalation when another path is needed.
scope: [{scope}]
personas:
  worker: Bounded worker persona.
evidence:
  argv: [sh, checks/check.sh]
  timeout_seconds: 10
max_autonomous_hops: 1
durable_artifacts: {{}}
guidance: {{path: GUIDANCE.md, source_commit: {head}}}
"""


def robust_request_text(
    head: str, *, scope: str = "src, tests, docs",
    broad: str = "docs/reviews/broad.md", focused: str = "docs/reviews/focused.md",
) -> str:
    return f"""schema_version: 1
commission_id: consumer-robust-test
work_item_id: WI-CONSUMER-ROBUST-TEST
authority_source: Maintainer authorizes the stated bounded consumer test only.
program: {{id: robust, revision: v1}}
task:
  title: Consumer robust test
  body: Compile the consumer-neutral robust program.
  acceptance: The compiled bundle admits without a provider call.
  withheld_authority: Nothing outside the requested scope is authorized.
  escalation_default: Use a typed scope escalation when another path is needed.
scope: [{scope}]
personas:
  worker: Bounded worker persona.
  independent_reviewer: Independent adversarial reviewer persona.
evidence:
  argv: [sh, checks/check.sh]
  timeout_seconds: 10
max_autonomous_hops: 5
durable_artifacts:
  broad_review: [{broad}]
  focused_review: [{focused}]
guidance: {{path: GUIDANCE.md, source_commit: {head}}}
"""


def config_text(*, scope: str = "src, tests, docs", default: str = "model: model-a") -> str:
    """A format-2 Consumer Config: one role-free default binding, no role keys."""

    return f"""schema_version: 2
repository_name: consumer-repo
governance_dir: .wfc/commissions
work_item_scope_ceiling: [{scope}]
max_autonomous_hops: 5
default_execution: {{adapter: codex_cli, {default}, reasoning: medium}}
"""


@pytest.mark.parametrize(
    ("escalation", "expected"),
    [
        ("Plain escalation.", "Plain escalation."),
        ("|\n    Literal escalation.\n", "Literal escalation."),
        ("|+\n    Literal escalation.\n\n", "Literal escalation."),
        ('"First line.\\r\\nSecond line.\\r\\n\\r\\n"', "First line.\r\nSecond line."),
    ],
)
def test_compiled_task_has_one_final_newline(repository: Path, escalation: str, expected: str) -> None:
    head = git(repository, "rev-parse", "HEAD")
    text = simple_request_text(head).replace(
        "Use a typed scope escalation when another path is needed.", escalation,
    )
    request = consumer_request_from_yaml(text)
    compiled = compile_commission(request, consumer_config_from_yaml(config_text()), repository=repository)
    assert compiled.texts[compiled.paths["task"]] == (
        "# Consumer simple test\n\nCompile the consumer-neutral simple program.\n\n"
        "## Acceptance\n\nThe compiled bundle admits without a provider call.\n\n"
        "## Withheld authority\n\nNothing outside the requested scope is authorized.\n\n"
        "## Default escalation\n\n"
        + expected
        + "\n"
    )


def commit_compiled(repository: Path, compiled, message: str = "test: materialize compiled Commission") -> str:
    compiled.write_to(repository)
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", message)
    return git(repository, "rev-parse", "HEAD")


# ---------------------------------------------------------------------------
# Parsing-level refusals (ConsumerRequest / ConsumerConfig)
# ---------------------------------------------------------------------------


def test_consumer_request_rejects_forged_binding_key(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    text = simple_request_text(head)
    forged = text.rstrip("\n") + "\nbindings: {worker: {adapter: codex_cli, model: x, reasoning: low}}\n"
    with pytest.raises(CommissionError, match="forbidden"):
        consumer_request_from_yaml(forged)


def test_consumer_request_rejects_execution_fields_nested_in_evidence(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    text = simple_request_text(head).replace(
        "evidence:\n  argv: [sh, checks/check.sh]\n  timeout_seconds: 10\n",
        "evidence:\n  argv: [sh, checks/check.sh]\n  timeout_seconds: 10\n  provider: codex_cli\n",
    )
    with pytest.raises(CommissionError, match="forbidden"):
        consumer_request_from_yaml(text)


_SINGLE_EVIDENCE_BLOCK = "evidence:\n  argv: [sh, checks/check.sh]\n  timeout_seconds: 10\n"
_SEQUENCE_EVIDENCE_BLOCK = """evidence:
  - name: lint
    argv: [sh, checks/lint.sh]
    timeout_seconds: 30
  - name: format-check
    argv: [sh, checks/format.sh]
    timeout_seconds: 20
  - name: task-check
    argv: [sh, checks/check.sh]
    timeout_seconds: 10
"""


def sequence_request_text(head: str, *, block: str = _SEQUENCE_EVIDENCE_BLOCK, robust: bool = False) -> str:
    """The same request as above, with an ordered evidence sequence (O7)."""

    base = robust_request_text(head) if robust else simple_request_text(head)
    assert _SINGLE_EVIDENCE_BLOCK in base
    return base.replace(_SINGLE_EVIDENCE_BLOCK, block)


# ---------------------------------------------------------------------------
# The ordered evidence-command sequence (O7, D6;
# docs/backlog/FTR-WFC-EVIDENCE-COMMAND-SEQUENCE.adoc Design).
# ---------------------------------------------------------------------------


def test_consumer_request_parses_the_ordered_evidence_sequence_in_declared_order(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(sequence_request_text(head))
    assert [command.name for command in request.evidence] == ["lint", "format-check", "task-check"]
    assert [command.argv for command in request.evidence] == [
        ("sh", "checks/lint.sh"), ("sh", "checks/format.sh"), ("sh", "checks/check.sh"),
    ]
    assert [command.timeout_seconds for command in request.evidence] == [30, 20, 10]


def test_consumer_request_single_mapping_is_the_degenerate_task_check_list(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    assert len(request.evidence) == 1
    assert request.evidence[0].name == "task-check"
    assert request.evidence[0].argv == ("sh", "checks/check.sh")
    assert request.evidence[0].timeout_seconds == 10


@pytest.mark.parametrize(
    ("block", "message"),
    [
        ("evidence: []\n", "non-empty list"),
        ("evidence:\n  - [sh, checks/check.sh]\n", "must be a mapping"),
        (
            "evidence:\n  - {name: lint, argv: [sh, checks/lint.sh]}\n",
            "missing required field",
        ),
        (
            "evidence:\n  - {name: lint, argv: [sh, l.sh], timeout_seconds: 10, provider: codex_cli}\n",
            "forbidden field",
        ),
        (
            "evidence:\n  - {name: Lint, argv: [sh, l.sh], timeout_seconds: 10}\n",
            r"must match \[a-z\]",
        ),
        (
            "evidence:\n  - {name: lint, argv: [sh, l.sh], timeout_seconds: 10}\n"
            "  - {name: lint, argv: [sh, m.sh], timeout_seconds: 10}\n",
            "must be unique: lint",
        ),
        (
            "evidence:\n  - {name: lint, argv: [], timeout_seconds: 10}\n",
            "argv must be a non-empty list",
        ),
        (
            "evidence:\n  - {name: lint, argv: [sh, l.sh], timeout_seconds: 1501}\n",
            "timeout_seconds must be a non-boolean integer in 1..1500",
        ),
        (
            "evidence:\n  - {name: lint, argv: [sh, l.sh], timeout_seconds: true}\n",
            "timeout_seconds must be a non-boolean integer in 1..1500",
        ),
        (
            "evidence:\n  name: lint\n  argv: [sh, l.sh]\n  timeout_seconds: 10\n",
            "must be a list of commands, not one mapping",
        ),
    ],
    ids=[
        "empty-list", "item-not-a-mapping", "missing-field", "forbidden-field", "name-shape",
        "duplicate-name", "empty-argv", "timeout-above-cap", "boolean-timeout",
        "named-single-mapping",
    ],
)
def test_consumer_request_refuses_a_malformed_evidence_sequence(
    repository: Path, block: str, message: str,
) -> None:
    head = git(repository, "rev-parse", "HEAD")
    with pytest.raises(CommissionError, match=message):
        consumer_request_from_yaml(sequence_request_text(head, block=block))


def test_consumer_request_accepts_the_hard_maximum_evidence_timeout(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    block = "evidence:\n  - {name: lint, argv: [sh, l.sh], timeout_seconds: 1500}\n"
    request = consumer_request_from_yaml(sequence_request_text(head, block=block))
    assert [command.timeout_seconds for command in request.evidence] == [1500]


def test_consumer_compile_gives_every_gated_phase_the_identical_ordered_sequence(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(sequence_request_text(head, robust=True))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)

    phases = yaml.safe_load(compiled.texts[compiled.paths["profile"]])["phases"]
    ordered = ["lint", "format-check", "task-check"]
    # The program decides WHICH phases are gated; the Commission decides WHAT
    # the gates are. Every gated phase receives the identical, complete list,
    # so no Commission can give one phase a weaker gate than another.
    assert phases["broad_review"]["evidence"] == ordered
    assert phases["focused_review"]["evidence"] == ordered
    assert phases["implement"]["evidence"] == []
    assert phases["correct"]["evidence"] == []

    policy = yaml.safe_load(compiled.texts[compiled.paths["policy"]])
    assert list(policy["evidence_commands"]) == ordered
    assert policy["evidence_commands"]["lint"] == {"argv": ["sh", "checks/lint.sh"], "timeout_seconds": 30}
    assert policy["evidence_commands"]["task-check"] == {"argv": ["sh", "checks/check.sh"], "timeout_seconds": 10}


def test_consumer_compile_of_a_degenerate_request_is_byte_identical_to_an_explicit_task_check(
    repository: Path,
) -> None:
    """The migration property of Design decision (b): a request that declares
    one command named ``task-check`` compiles exactly as it did before O7, so
    no Commission digest moves for it."""

    head = git(repository, "rev-parse", "HEAD")
    config = consumer_config_from_yaml(config_text())
    degenerate = compile_commission(
        consumer_request_from_yaml(simple_request_text(head)), config, repository=repository,
    )
    explicit = compile_commission(
        consumer_request_from_yaml(sequence_request_text(
            head,
            block="evidence:\n  - {name: task-check, argv: [sh, checks/check.sh], timeout_seconds: 10}\n",
        )),
        config,
        repository=repository,
    )
    compiled_without_request_digest = {
        path: text for path, text in explicit.texts.items() if path != explicit.paths["manifest"]
    }
    assert compiled_without_request_digest == {
        path: text for path, text in degenerate.texts.items() if path != degenerate.paths["manifest"]
    }
    # Only the request's own bytes (and therefore its digest) differ.
    assert explicit.manifest["request"]["sha256"] != degenerate.manifest["request"]["sha256"]
    assert explicit.manifest["digests"][explicit.paths["profile"]] == degenerate.manifest["digests"][degenerate.paths["profile"]]


def test_consumer_sequence_end_to_end_admits_every_command(repository: Path) -> None:
    for name in ("lint.sh", "format.sh"):
        script = repository / "checks" / name
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(0o755)
    head = git(repository, "rev-parse", "HEAD")
    request_text = sequence_request_text(head)
    request = consumer_request_from_yaml(request_text)
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    compiled.write_to(repository)
    (repository / "sequence-request.yaml").write_text(request_text, encoding="utf-8")
    (repository / "sequence-config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize an ordered-sequence Commission")
    expected_head = git(repository, "rev-parse", "HEAD")

    envelope = resolve_execution(config, {}, compiled.phase_roles)
    _, result = verify_commission(
        "sequence-request.yaml", "sequence-config.yaml",
        repository=repository, expected_head=expected_head, execution_envelope=envelope,
    )
    # admit_parsed prepares every selected command, in declared order, and
    # fails closed if any one of them cannot resolve to an executable.
    prepared = result[13]
    assert list(prepared) == ["lint", "format-check", "task-check"]


def test_consumer_request_rejects_direct_program(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    text = simple_request_text(head).replace("program: {id: simple, revision: v1}", "program: {id: direct, revision: v1}")
    with pytest.raises(CommissionError, match="simple@v1, robust@v1 and robust@v2"):
        consumer_request_from_yaml(text)


def test_consumer_request_rejects_path_traversal_scope(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    text = simple_request_text(head, scope="../etc")
    with pytest.raises(CommissionError, match="A1-normalized"):
        consumer_request_from_yaml(text)


def test_consumer_request_rejects_bad_sha_guidance(repository: Path) -> None:
    text = simple_request_text("not-a-sha")
    with pytest.raises(CommissionError, match="40-character SHA"):
        consumer_request_from_yaml(text)


def test_consumer_config_rejects_a_role_keyed_default_execution_with_the_migration(
    repository: Path,
) -> None:
    """The one mistake a migration makes: format 2 with the retired role map."""

    text = config_text().replace(
        "default_execution: {adapter: codex_cli, model: model-a, reasoning: medium}",
        "default_execution:\n  worker: {adapter: codex_cli, model: model-a, reasoning: medium}",
    )
    with pytest.raises(CommissionError) as error:
        consumer_config_from_yaml(text)
    assert "not a map of bindings (role-keyed entries: worker)" in str(error.value)
    assert "execution selection is phase-only" in str(error.value)


def test_consumer_config_refuses_the_retired_role_keyed_format_with_the_migration(
    repository: Path,
) -> None:
    """A whole committed format-1 config is refused by format number, naming
    the migration -- never reinterpreted under phase-only rules."""

    text = """schema_version: 1
repository_name: consumer-repo
governance_dir: .wfc/commissions
work_item_scope_ceiling: [src]
max_autonomous_hops: 5
default_execution:
  worker: {adapter: codex_cli, model: model-a, reasoning: medium}
"""
    with pytest.raises(CommissionError) as error:
        consumer_config_from_yaml(text)
    message = str(error.value)
    assert "schema_version 1 is the retired role-keyed execution format" in message
    assert "this Runtime supports format 2 only" in message
    assert "'phase_execution.<phase>'" in message


# ``true``/``false`` are in this list on purpose: YAML ``true`` *equals* 1 in
# Python, and a bare boolean must not be mistaken for the retired format-1
# config and handed a migration its author never attempted.
@pytest.mark.parametrize("version", ["0", "3", "'2'", "null", "2.5", "true", "false"])
def test_consumer_config_refuses_any_other_schema_version_by_name(version: str) -> None:
    text = config_text().replace("schema_version: 2", f"schema_version: {version}")
    with pytest.raises(CommissionError, match="unsupported format"):
        consumer_config_from_yaml(text)


@pytest.mark.parametrize("version", ["1.0", "1"])
def test_consumer_config_treats_a_numerically_equal_version_as_that_format(version: str) -> None:
    """``1.0`` is format 1, so it earns the migration text, not a bare
    "unsupported": the operator's mistake is the format, not the spelling."""

    text = config_text().replace("schema_version: 2", f"schema_version: {version}")
    with pytest.raises(CommissionError, match="retired role-keyed execution format"):
        consumer_config_from_yaml(text)


def test_consumer_config_accepts_a_numerically_equal_supported_version() -> None:
    """``2.0`` is format 2, and is normalized to the integer the rest of the
    Runtime compares against."""

    config = consumer_config_from_yaml(config_text().replace("schema_version: 2", "schema_version: 2.0"))
    assert config.schema_version == 2


def test_consumer_config_accepts_an_empty_default_execution(repository: Path) -> None:
    """``wfc init`` writes it empty; only the *effective* binding must be complete."""

    config = consumer_config_from_yaml(
        config_text().replace(
            "default_execution: {adapter: codex_cli, model: model-a, reasoning: medium}",
            "default_execution: {}",
        )
    )
    assert config.default_execution == {}


# ---------------------------------------------------------------------------
# compile_commission: literal field-for-field equivalence to v1 self-dev rendering
# ---------------------------------------------------------------------------


def test_consumer_compile_simple_matches_v1_apart_from_guidance_and_component_paths(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)

    again = compile_commission(request, config, repository=repository)
    assert compiled.texts == again.texts

    phases = yaml.safe_load(compiled.texts[compiled.paths["profile"]])["phases"]
    assert phases == {
        "implement": {
            "role": "worker",
            "components": {"role": ["worker"], "modifiers": ["simple-self-check"], "repository_policy": ["repository_policy"]},
            "durable_artifact": "none",
            "authorized_actions": ["edit", "commit"],
            "human_gates": [],
            "evidence": ["task-check"],
            "review": None,
            "routes": {"accept": {"effect": "complete"}},
            "authorized_scope": ["src", "tests"],
        }
    }
    component_ids = [entry["id"] for entry in compiled.manifest["selected_components"]]
    assert sorted(component_ids) == sorted(["worker", "simple-self-check", "repository_policy"])


def test_consumer_compile_robust_matches_v1_apart_from_guidance_and_component_paths(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)

    phases = yaml.safe_load(compiled.texts[compiled.paths["profile"]])["phases"]
    scope = ["src", "tests", "docs"]
    broad = ["docs/reviews/broad.md"]
    focused = ["docs/reviews/focused.md"]
    assert phases == {
        "implement": {"role": "worker", "components": {"role": ["worker"], "modifiers": [], "repository_policy": ["repository_policy"]}, "durable_artifact": "none", "authorized_actions": ["edit", "commit"], "human_gates": [], "evidence": [], "review": None, "routes": {"broad_review": {"effect": "goto", "target": "broad_review"}}, "authorized_scope": scope},
        "broad_review": {"role": "independent_reviewer", "components": {"role": ["reviewer"], "modifiers": [], "repository_policy": ["repository_policy"]}, "durable_artifact": "required", "authorized_actions": ["review", "edit", "commit"], "human_gates": [], "evidence": ["task-check"], "review": {"purpose": "independent adversarial full-scope review of the rendered Commission", "breadth": "broad", "authority": "gate", "context": "fresh", "blocking_policy": "blocking_only", "trigger": "profile_selected", "exit": "declared_route", "finding_authority": ["resolve"], "failed_evidence_route": "correction"}, "routes": {"accept": {"effect": "complete"}, "correction": {"effect": "goto", "target": "correct"}}, "authorized_scope": broad},
        "correct": {"role": "worker", "components": {"role": ["worker"], "modifiers": [], "repository_policy": ["repository_policy"]}, "durable_artifact": "none", "authorized_actions": ["edit", "commit"], "human_gates": [], "evidence": [], "review": None, "routes": {"focused_review": {"effect": "goto", "target": "focused_review"}}, "authorized_scope": scope},
        "focused_review": {"role": "independent_reviewer", "components": {"role": ["reviewer"], "modifiers": [], "repository_policy": ["repository_policy"]}, "durable_artifact": "required", "authorized_actions": ["review", "edit", "commit"], "human_gates": [], "evidence": ["task-check"], "review": {"purpose": "independent focused verification of correction and disposition of the prior broad/focused Findings", "breadth": "focused", "authority": "gate", "context": "fresh", "blocking_policy": "blocking_only", "trigger": "profile_selected", "exit": "declared_route", "finding_authority": ["resolve"], "failed_evidence_route": "correction"}, "routes": {"correction": {"effect": "goto", "target": "correct"}, "renew_broad_review": {"effect": "goto", "target": "broad_review"}}, "authorized_scope": focused},
    }


def test_consumer_compile_rejects_scope_overlapping_governance_dir(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head, scope=".wfc/commissions"))
    config = consumer_config_from_yaml(config_text(scope=".wfc/commissions"))
    with pytest.raises(CommissionError, match="overlaps"):
        compile_commission(request, config, repository=repository)


def test_consumer_compile_rejects_hops_above_config_ceiling(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    text = simple_request_text(head).replace("max_autonomous_hops: 1", "max_autonomous_hops: 99")
    request = consumer_request_from_yaml(text)
    config = consumer_config_from_yaml(config_text())
    with pytest.raises(CommissionError, match="exceeds the Consumer Config ceiling"):
        compile_commission(request, config, repository=repository)


def test_consumer_compile_admits_a_thirty_two_hop_ceiling_and_request(repository: Path) -> None:
    """A Consumer Config ceiling of 32 compiles, because the product ceiling is 64.

    The compiled WorkItem and policy are re-parsed through the unchanged schemas
    inside ``compile_commission``, so this node fails while
    ``COORDINATOR_HARD_MAX_AUTONOMOUS_HOPS`` is below 32.
    """

    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(
        simple_request_text(head).replace("max_autonomous_hops: 1", "max_autonomous_hops: 32")
    )
    config = consumer_config_from_yaml(
        config_text().replace("max_autonomous_hops: 5", "max_autonomous_hops: 32")
    )
    compiled = compile_commission(request, config, repository=repository)
    item = yaml.safe_load(compiled.texts[compiled.paths["work_item"]])
    policy = yaml.safe_load(compiled.texts[compiled.paths["policy"]])
    assert item["max_autonomous_hops"] == 32
    assert policy["max_autonomous_hops"] == 32


def test_consumer_compile_refuses_thirty_three_hops_under_that_ceiling(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(
        simple_request_text(head).replace("max_autonomous_hops: 1", "max_autonomous_hops: 33")
    )
    config = consumer_config_from_yaml(
        config_text().replace("max_autonomous_hops: 5", "max_autonomous_hops: 32")
    )
    with pytest.raises(CommissionError, match="exceeds the Consumer Config ceiling"):
        compile_commission(request, config, repository=repository)


def test_consumer_compile_rejects_tampered_package_resource(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import workflow_coordinator.commissioning as commissioning

    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    config = consumer_config_from_yaml(config_text())
    monkeypatch.setitem(commissioning._PACKAGE_RESOURCE_DIGESTS, "roles/worker.txt", "0" * 64)
    with pytest.raises(CommissionError, match="digest mismatch"):
        compile_commission(request, config, repository=repository)


# ---------------------------------------------------------------------------
# resolve_execution: separate identity, independent of Commission bytes
# ---------------------------------------------------------------------------


_WORKER_PHASE = ("implement",)
_TWO_PHASES = ("implement", "assess")


def test_resolve_execution_digest_differs_only_with_binding_and_not_with_phase_order() -> None:
    config = consumer_config_from_yaml(config_text())
    envelope_a = resolve_execution(config, {}, _WORKER_PHASE)
    envelope_b = resolve_execution(config, {"implement": {"model": "model-b"}}, _WORKER_PHASE)
    again_a = resolve_execution(config, {}, _WORKER_PHASE)
    assert envelope_a.digest == again_a.digest
    assert envelope_a.digest != envelope_b.digest
    assert envelope_a.configuration.phase_bindings != envelope_b.configuration.phase_bindings
    # Phase order is not identity: the envelope is sorted by phase name.
    assert resolve_execution(config, {}, tuple(reversed(_TWO_PHASES))).text == resolve_execution(
        config, {}, _TWO_PHASES,
    ).text


def test_resolve_execution_binds_only_by_phase_and_never_by_role() -> None:
    """The resolver is given phase names only; a role name in any position is
    just an unknown phase, refused with the fact that roles select nothing."""

    config = consumer_config_from_yaml(config_text())
    envelope = resolve_execution(config, {}, _WORKER_PHASE)
    assert set(envelope.configuration.phase_bindings) == {"implement"}
    assert envelope.configuration.bindings == {}
    with pytest.raises(CommissionError) as error:
        resolve_execution(config, {"worker": {"model": "x"}}, _WORKER_PHASE)
    message = str(error.value)
    assert "worker names a workflow role, not a phase" in message
    assert "executing phases are: implement" in message


def test_resolve_execution_rejects_an_override_naming_a_nonexecuting_phase() -> None:
    config = consumer_config_from_yaml(config_text())
    with pytest.raises(CommissionError, match="unknown or nonexecuting phases.*broad_review"):
        resolve_execution(config, {"broad_review": {"model": "x"}}, _WORKER_PHASE)


def test_resolve_execution_rejects_incomplete_binding_naming_every_source() -> None:
    config = consumer_config_from_yaml(
        config_text().replace(
            "default_execution: {adapter: codex_cli, model: model-a, reasoning: medium}",
            "default_execution: {adapter: codex_cli}",
        )
    )
    with pytest.raises(CommissionError) as error:
        resolve_execution(config, {}, _TWO_PHASES)
    message = str(error.value)
    assert "execution binding for phase assess is missing: model, reasoning" in message
    assert "--execution-override assess.FIELD=VALUE" in message


def test_resolve_execution_applies_the_four_precedence_layers_and_names_each_source() -> None:
    """One rule: phase-specific beats Run-wide, and inside each the CLI beats
    the committed config -- field by field, with the deciding layer reported."""

    config = consumer_config_from_yaml(
        config_text() + "phase_execution:\n  assess: {model: config-phase-model}\n"
    )
    envelope = resolve_execution(
        config,
        {"assess": {"reasoning": "cli-phase-reasoning"}},
        _TWO_PHASES,
        defaults={"model": "cli-default-model"},
    )
    bindings = envelope.configuration.phase_bindings
    assert bindings["implement"].model == "cli-default-model"
    assert bindings["assess"].model == "config-phase-model"
    assert bindings["assess"].reasoning == "cli-phase-reasoning"
    assert bindings["implement"].reasoning == "medium"
    assert envelope.sources["implement"] == {
        "adapter": "config:default_execution",
        "model": "cli:--execution-default",
        "reasoning": "config:default_execution",
    }
    assert envelope.sources["assess"] == {
        "adapter": "config:default_execution",
        "model": "config:phase_execution",
        "reasoning": "cli:--execution-override",
    }


def test_resolve_execution_gives_one_reviewer_role_two_distinct_review_models() -> None:
    """The acceptance case: distinct broad/focused models for the single
    independent_reviewer role, chosen per Run without touching the config."""

    config = consumer_config_from_yaml(config_text())
    phases = ("implement", "broad_review", "correct", "focused_review")
    envelope = resolve_execution(
        config,
        {"broad_review": {"model": "broad-model"}, "focused_review": {"model": "focused-model"}},
        phases,
    )
    bindings = envelope.configuration.phase_bindings
    assert bindings["broad_review"].model == "broad-model"
    assert bindings["focused_review"].model == "focused-model"
    assert bindings["implement"].model == bindings["correct"].model == "model-a"
    # Both review phases carry the same role, so a role-keyed model could not
    # have expressed this at all.
    workflow = commissioning._consumer_program_template("robust", "v1")
    assert {workflow["phases"][name]["role"] for name in ("broad_review", "focused_review")} == {
        "independent_reviewer",
    }


@pytest.mark.parametrize("flag", [
    "implement.effort=high",    # not one of the three fields
    ".model=x",                 # no phase
    "implement.model",          # no value
    "implement=model-a",        # no field
])
def test_execution_override_flag_shape_is_refused_by_name(flag: str) -> None:
    with pytest.raises(CommissionError, match="must be PHASE.FIELD=VALUE"):
        execution_overrides_from_flags([flag])


def test_execution_override_flag_parsing_does_not_judge_the_phase_name() -> None:
    """Shape here, meaning in the one resolver: ``worker.model=x`` is a
    well-formed flag, and the single place that knows which phases execute is
    the place that refuses it (see
    ``test_resolve_execution_binds_only_by_phase_and_never_by_role``). Splitting
    the judgement would let ``wfc plan`` and ``wfc run`` disagree."""

    assert execution_overrides_from_flags(["worker.model=x"]) == {"worker": {"model": "x"}}


@pytest.mark.parametrize("flag", ["effort=high", "model", "worker.model=x", ""])
def test_execution_default_flag_shape_is_refused_by_name(flag: str) -> None:
    with pytest.raises(CommissionError, match="must be FIELD=VALUE"):
        execution_defaults_from_flags([flag])


@pytest.mark.parametrize("value, message", [
    ("model= ", "model must be a non-empty string"),
    ('reasoning=a\nb', "single-line"),
])
def test_execution_default_values_are_validated_in_the_one_resolver(value: str, message: str) -> None:
    config = consumer_config_from_yaml(config_text())
    with pytest.raises(CommissionError, match=message):
        resolve_execution(
            config, {}, _WORKER_PHASE, defaults=execution_defaults_from_flags([value]),
        )


def test_consumer_config_boundary_key_is_optional_and_propagates_to_the_envelope() -> None:
    direct_by_default = consumer_config_from_yaml(config_text())
    assert direct_by_default.boundary == "direct"
    direct_envelope = resolve_execution(direct_by_default, {}, _WORKER_PHASE)
    assert "boundary" not in direct_envelope.text
    assert direct_envelope.configuration.boundary == "direct"

    config = consumer_config_from_yaml(config_text() + "boundary: bubblewrap\n")
    assert config.boundary == "bubblewrap"
    envelope = resolve_execution(config, {}, _WORKER_PHASE)
    assert "boundary: bubblewrap" in envelope.text
    assert envelope.configuration.boundary == "bubblewrap"

    with pytest.raises(CommissionError, match="boundary must be direct or bubblewrap"):
        consumer_config_from_yaml(config_text() + "boundary: other\n")


def test_an_absent_boundary_key_keeps_the_pre_existing_envelope_bytes_and_digest() -> None:
    """QW4: the absent-key default still resolves to ``direct`` with the
    envelope bytes and digest it always had -- exactly those of an explicit
    ``boundary: direct`` -- and only the *carried* source tells the two apart,
    never the envelope text."""

    absent_config = consumer_config_from_yaml(config_text())
    explicit_config = consumer_config_from_yaml(config_text() + "boundary: direct\n")
    assert (absent_config.boundary, absent_config.boundary_source) == ("direct", BOUNDARY_SOURCE_DEFAULT)
    assert (explicit_config.boundary, explicit_config.boundary_source) == ("direct", BOUNDARY_SOURCE_CONFIG)

    absent = resolve_execution(absent_config, {}, _WORKER_PHASE)
    explicit = resolve_execution(explicit_config, {}, _WORKER_PHASE)
    assert absent.text == explicit.text
    assert absent.digest == explicit.digest
    assert "boundary" not in absent.text
    assert (absent.boundary_source, explicit.boundary_source) == (BOUNDARY_SOURCE_DEFAULT, BOUNDARY_SOURCE_CONFIG)

    stated = resolve_execution(
        consumer_config_from_yaml(config_text() + "boundary: bubblewrap\n"), {}, _WORKER_PHASE)
    assert stated.boundary_source == BOUNDARY_SOURCE_CONFIG
    assert stated.text != absent.text and "boundary: bubblewrap" in stated.text


def test_consumer_config_hop_timeout_seconds_key_is_optional() -> None:
    config = consumer_config_from_yaml(config_text())
    assert config.hop_timeout_seconds is None

    config = consumer_config_from_yaml(config_text() + "hop_timeout_seconds: 3600\n")
    assert config.hop_timeout_seconds == 3600.0

    config = consumer_config_from_yaml(config_text() + "hop_timeout_seconds: 1800.5\n")
    assert config.hop_timeout_seconds == 1800.5


@pytest.mark.parametrize("invalid", ["0", "-1", "true", "false", "'900'", ".nan", ".inf", "-.inf"])
def test_consumer_config_rejects_invalid_hop_timeout_seconds(invalid: str) -> None:
    with pytest.raises(CommissionError, match="hop_timeout_seconds must be a positive, finite number"):
        consumer_config_from_yaml(config_text() + f"hop_timeout_seconds: {invalid}\n")


def test_consumer_config_min_dispatch_interval_seconds_key_is_optional() -> None:
    """FTR-WFC-DETERMINISTIC-PACING C1, mirroring the ``hop_timeout_seconds``
    cases: absent means no pacing, and the admissible edges both parse."""

    config = consumer_config_from_yaml(config_text())
    assert config.min_dispatch_interval_seconds is None

    config = consumer_config_from_yaml(config_text() + "min_dispatch_interval_seconds: 120\n")
    assert config.min_dispatch_interval_seconds == 120.0

    config = consumer_config_from_yaml(config_text() + "min_dispatch_interval_seconds: 0.5\n")
    assert config.min_dispatch_interval_seconds == 0.5

    config = consumer_config_from_yaml(config_text() + "min_dispatch_interval_seconds: 3600\n")
    assert config.min_dispatch_interval_seconds == 3600.0


@pytest.mark.parametrize(
    ("invalid", "name"),
    [
        ("0", "pacing_interval_not_positive"),
        ("-1", "pacing_interval_not_positive"),
        ("3601", "pacing_interval_above_cap"),
        ("3600.5", "pacing_interval_above_cap"),
        ("86400", "pacing_interval_above_cap"),
        ("true", "pacing_interval_not_a_number"),
        ("false", "pacing_interval_not_a_number"),
        ("'120'", "pacing_interval_not_a_number"),
        ("[120]", "pacing_interval_not_a_number"),
        (".nan", "pacing_interval_not_finite"),
        (".inf", "pacing_interval_not_finite"),
        ("-.inf", "pacing_interval_not_finite"),
    ],
)
def test_consumer_config_refuses_an_inadmissible_min_dispatch_interval_by_name(
    invalid: str, name: str,
) -> None:
    """AC-C1-6: refused when the config is parsed, which is before anything is
    created or charged, and the refusal names the key and the reason."""

    with pytest.raises(
        CommissionError,
        match=rf"Consumer Config\.min_dispatch_interval_seconds: {name}: ",
    ):
        consumer_config_from_yaml(config_text() + f"min_dispatch_interval_seconds: {invalid}\n")


def test_the_min_dispatch_interval_never_enters_the_envelope_text_or_digest() -> None:
    """AC-C1-7 and D6(a): two launches of one Commission that differ only in
    their pacing are the same authorized work, so the interval is in no
    envelope text and moves no digest."""

    plain = consumer_config_from_yaml(config_text())
    envelope = resolve_execution(plain, {}, _WORKER_PHASE)
    for interval in ("1", "120", "3600", "0.5"):
        paced = consumer_config_from_yaml(
            config_text() + f"min_dispatch_interval_seconds: {interval}\n"
        )
        assert paced.min_dispatch_interval_seconds == float(interval)
        paced_envelope = resolve_execution(paced, {}, _WORKER_PHASE)
        assert paced_envelope.text == envelope.text
        assert paced_envelope.digest == envelope.digest
        assert "min_dispatch_interval" not in paced_envelope.text
        assert "interval" not in paced_envelope.text
        assert paced_envelope.configuration == envelope.configuration
        assert paced_envelope.sources == envelope.sources
    # The same holds beside the neighbouring Run-wide operating number, and
    # next to a key that *is* pinned (the boundary), whose digest does move.
    both = consumer_config_from_yaml(
        config_text() + "hop_timeout_seconds: 600\nmin_dispatch_interval_seconds: 90\n"
    )
    assert resolve_execution(both, {}, _WORKER_PHASE).digest == envelope.digest
    pinned = consumer_config_from_yaml(
        config_text() + "boundary: bubblewrap\nmin_dispatch_interval_seconds: 90\n"
    )
    assert resolve_execution(pinned, {}, _WORKER_PHASE).digest != envelope.digest


def test_the_min_dispatch_interval_moves_no_compiled_governing_text_but_the_config_hash(
    repository: Path,
) -> None:
    """Every compiled governing text is the same with and without the interval.
    The one text that differs is the manifest, and only in the hash of the
    config file's own bytes -- which any edit of the committed config moves,
    ``hop_timeout_seconds`` included; that predates pacing and is not the
    execution envelope or its digest."""

    import json

    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    plain = compile_commission(request, consumer_config_from_yaml(config_text()), repository=repository)
    paced = compile_commission(
        request,
        consumer_config_from_yaml(config_text() + "min_dispatch_interval_seconds: 120\n"),
        repository=repository,
    )
    assert paced.paths == plain.paths
    manifest = next(path for path in plain.texts if path.endswith("commission-manifest.json"))
    assert {k: v for k, v in paced.texts.items() if k != manifest} == {
        k: v for k, v in plain.texts.items() if k != manifest
    }
    plain_manifest, paced_manifest = json.loads(plain.texts[manifest]), json.loads(paced.texts[manifest])
    assert plain_manifest["config"]["sha256"] != paced_manifest["config"]["sha256"]
    plain_manifest["config"].pop("sha256")
    paced_manifest["config"].pop("sha256")
    assert plain_manifest == paced_manifest


def test_phase_bindings_follow_executing_topology_and_merge_field_by_field() -> None:
    workflow = profile({
        "draft": phase({"continue": route("goto", "revise")}),
        "revise": phase({"done": route("complete")}),
        "unused": phase({"done": route("complete")}),
    })
    phases = tuple(workflow.executing_phase_roles("draft"))
    assert set(phases) == {"draft", "revise"}  # "unused" is unreachable
    defaults = {"model": "cli-model", "reasoning": "high"}
    text = config_text() + "phase_execution:\n  revise: {model: revision-model}\n"
    envelope = resolve_execution(consumer_config_from_yaml(text), {}, phases, defaults=defaults)
    parsed = run_execution_configuration_from_yaml(envelope.text)
    assert parsed == envelope.configuration
    assert parsed.schema_version == 2
    assert parsed.phase_bindings.keys() == {"draft", "revise"}
    assert [(b.adapter, b.model, b.reasoning) for b in parsed.phase_bindings.values()] == [
        ("codex_cli", "cli-model", "high"),
        ("codex_cli", "revision-model", "high"),
    ]
    with pytest.raises(TypeError):
        parsed.phase_bindings["draft"] = parsed.phase_bindings["revise"]
    reordered = resolve_execution(
        consumer_config_from_yaml(text), {}, tuple(reversed(phases)), defaults=defaults,
    )
    changed = resolve_execution(
        consumer_config_from_yaml(text.replace("revision-model", "different")), {}, phases,
        defaults=defaults,
    )
    assert reordered.text == envelope.text
    assert envelope.digest == hashlib.sha256(envelope.text.encode()).hexdigest() != changed.digest

    # Unknown, unreachable and misspelled phase keys all fail closed, in the
    # committed config and on the command line alike.
    for key in ("unused", "continue", "done", "typo", "worker"):
        config = consumer_config_from_yaml(text.replace("revise:", f"{key}:"))
        with pytest.raises(CommissionError, match=f"unknown or nonexecuting phases.*{key}"):
            resolve_execution(config, {}, phases, defaults=defaults)
        with pytest.raises(CommissionError, match=f"unknown or nonexecuting phases.*{key}"):
            resolve_execution(
                consumer_config_from_yaml(text), {key: {"model": "x"}}, phases, defaults=defaults,
            )


@pytest.mark.parametrize("invalid, message", [
    ("phase_execution: []", "must be a mapping"),
    ("phase_execution: {3: {model: x}}", "with string keys"),
    ("phase_execution: {[implement]: {model: x}}", "(?s)invalid Consumer Config YAML:.*found unhashable key"),
    ("phase_execution: {implement: {}}", "at least one field"),
    ("phase_execution: {implement: {model: x, effort: high}}", "forbidden field.*effort"),
    ("phase_execution: {implement: {model: x, 3: y}}", "keys must be strings"),
    ("phase_execution: {implement: {adapter: other}}", "adapter must be one of"),
    ("phase_execution: {implement: {model: false}}", "model must be a non-empty string"),
    ("phase_execution: {implement: {model: ' '}}", "model must be a non-empty string"),
    ("phase_execution: {implement: {model: null}}", "model must be a non-empty string"),
    ('phase_execution: {implement: {model: "x\\0y"}}', "NUL"),
    ('phase_execution: {implement: {model: "\\uD800"}}', "model must be valid UTF-8"),
    ('phase_execution: {implement: {reasoning: "high\\nmedium"}}', "single-line"),
])
def test_config_refuses_invalid_phase_execution_values(invalid: str, message: str) -> None:
    with pytest.raises(CommissionError, match=message):
        consumer_config_from_yaml(config_text() + invalid)


def test_phase_resolution_checks_effective_completeness_and_adapter_mix() -> None:
    phases = ("implement", "amend")
    config = consumer_config_from_yaml(config_text() + "phase_execution: {amend: {adapter: claude_cli}}")
    with pytest.raises(CommissionError, match="mixed execution adapters"):
        resolve_execution(config, {}, phases)
    full = consumer_config_from_yaml(config_text() + "phase_execution: {implement: {adapter: claude_cli}, amend: {adapter: claude_cli}}")
    assert {binding.adapter for binding in resolve_execution(full, {}, phases).configuration.phase_bindings.values()} == {"claude_cli"}
    # A Run-wide CLI adapter is one statement for every phase, so it cannot
    # produce a mix on its own.
    assert {
        binding.adapter
        for binding in resolve_execution(
            consumer_config_from_yaml(config_text()), {}, phases, defaults={"adapter": "claude_cli"},
        ).configuration.phase_bindings.values()
    } == {"claude_cli"}

    config = dataclasses.replace(config, default_execution={})
    with pytest.raises(CommissionError, match="phase amend is missing: model, reasoning"):
        resolve_execution(config, {}, phases)
    resolved = resolve_execution(
        config, {"amend": {"model": "cli-model", "reasoning": "high"}}, ("amend",),
    )
    assert resolved.configuration.phase_bindings["amend"].model == "cli-model"


def test_every_resolved_envelope_is_phase_keyed_format_two() -> None:
    """No input shape produces the retired role-keyed envelope any more --
    not an empty ``phase_execution``, not an absent one."""

    for config in (config_text(), config_text() + "phase_execution: {}\n"):
        envelope = resolve_execution(consumer_config_from_yaml(config), {}, _WORKER_PHASE)
        assert envelope.text == (
            "schema_version: 2\nphase_bindings:\n"
            "  implement:\n    adapter: codex_cli\n    model: model-a\n    reasoning: medium\n"
        )
        assert envelope.digest == hashlib.sha256(envelope.text.encode()).hexdigest()
        assert envelope.configuration.schema_version == 2
        assert envelope.configuration.bindings == {}


# ---------------------------------------------------------------------------
# Full acceptance: compile, commit by hand, verify+admit, differing bindings
# ---------------------------------------------------------------------------


def test_consumer_simple_end_to_end_admits_with_differing_execution_digests(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    expected_head = commit_compiled(repository, compiled)

    envelope_a = resolve_execution(config, {}, _WORKER_PHASE)
    envelope_b = resolve_execution(config, {"implement": {"model": "model-b"}}, _WORKER_PHASE)
    assert envelope_a.digest != envelope_b.digest

    # Request/Config are supplied as separately committed inputs for `verify_commission`.
    (repository / "consumer-simple-test-request.yaml").write_text(simple_request_text(head), encoding="utf-8")
    (repository / "consumer-simple-test-config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize consumer request/config inputs")
    expected_head = git(repository, "rev-parse", "HEAD")

    compiled_a, result_a = verify_commission(
        "consumer-simple-test-request.yaml", "consumer-simple-test-config.yaml",
        repository=repository, expected_head=expected_head, execution_envelope=envelope_a,
    )
    compiled_b, result_b = verify_commission(
        "consumer-simple-test-request.yaml", "consumer-simple-test-config.yaml",
        repository=repository, expected_head=expected_head, execution_envelope=envelope_b,
    )
    assert compiled_a.texts == compiled_b.texts == compiled.texts
    components_a, components_b = result_a[8], result_b[8]
    assert components_a["worker"].content == components_b["worker"].content
    assert components_a["repository_policy"].content == "Keep changes small and reviewed.\n"
    assert result_a[16] != result_b[16]  # execution_configuration differs with the binding


def test_consumer_robust_end_to_end_admits_both_roles(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    (repository / "docs/reviews/broad.md").write_text("broad review placeholder\n", encoding="utf-8")
    (repository / "docs/reviews/focused.md").write_text("focused review placeholder\n", encoding="utf-8")
    compiled.write_to(repository)
    (repository / "consumer-robust-test-request.yaml").write_text(robust_request_text(head), encoding="utf-8")
    (repository / "consumer-robust-test-config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize compiled robust Commission")
    expected_head = git(repository, "rev-parse", "HEAD")

    envelope = resolve_execution(config, {}, compiled.phase_roles)
    _, result = verify_commission(
        "consumer-robust-test-request.yaml", "consumer-robust-test-config.yaml",
        repository=repository, expected_head=expected_head, execution_envelope=envelope,
    )
    components = result[8]
    assert components["worker"].content and components["reviewer"].content
    assert components["repository_policy"].content == "Keep changes small and reviewed.\n"


def test_consumer_verify_rejects_tampered_compiled_component(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    commit_compiled(repository, compiled)
    (repository / "consumer-simple-test-request.yaml").write_text(simple_request_text(head), encoding="utf-8")
    (repository / "consumer-simple-test-config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize consumer request/config inputs")

    worker_component = repository / f"{compiled.target_dir}/components/worker.txt"
    worker_component.write_text(worker_component.read_text(encoding="utf-8") + "\ntampered\n", encoding="utf-8")
    git(repository, "add", str(worker_component.relative_to(repository)))
    git(repository, "commit", "-q", "-m", "test: tamper compiled worker component")
    tampered_head = git(repository, "rev-parse", "HEAD")

    envelope = resolve_execution(config, {}, _WORKER_PHASE)
    with pytest.raises(CommissionError, match="compiled projection equivalence mismatch"):
        verify_commission(
            "consumer-simple-test-request.yaml", "consumer-simple-test-config.yaml",
            repository=repository, expected_head=tampered_head, execution_envelope=envelope,
        )


def test_consumer_verify_rejects_tampered_guidance(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    compiled.write_to(repository)
    (repository / "consumer-simple-test-request.yaml").write_text(simple_request_text(head), encoding="utf-8")
    (repository / "consumer-simple-test-config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize consumer request/config inputs")

    (repository / "GUIDANCE.md").write_text("Tampered guidance.\n", encoding="utf-8")
    git(repository, "add", "GUIDANCE.md")
    git(repository, "commit", "-q", "-m", "test: tamper guidance after pin")
    tampered_head = git(repository, "rev-parse", "HEAD")

    envelope = resolve_execution(config, {}, _WORKER_PHASE)
    with pytest.raises(CommissionError, match="consumer guidance differs from its pinned source object"):
        verify_commission(
            "consumer-simple-test-request.yaml", "consumer-simple-test-config.yaml",
            repository=repository, expected_head=tampered_head, execution_envelope=envelope,
        )


def test_consumer_verify_rejects_dirty_or_mismatched_head(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    expected_head = commit_compiled(repository, compiled)
    (repository / "consumer-simple-test-request.yaml").write_text(simple_request_text(head), encoding="utf-8")
    (repository / "consumer-simple-test-config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize consumer request/config inputs")
    expected_head = git(repository, "rev-parse", "HEAD")

    envelope = resolve_execution(config, {}, _WORKER_PHASE)
    with pytest.raises(CommissionError, match="current HEAD does not equal expected HEAD"):
        verify_commission(
            "consumer-simple-test-request.yaml", "consumer-simple-test-config.yaml",
            repository=repository, expected_head="0" * 40, execution_envelope=envelope,
        )

    (repository / "src/app.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(CommissionError, match="worktree preconditions fail"):
        verify_commission(
            "consumer-simple-test-request.yaml", "consumer-simple-test-config.yaml",
            repository=repository, expected_head=expected_head, execution_envelope=envelope,
        )


def test_consumer_verify_rejects_binding_role_mismatch(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    (repository / "docs/reviews/broad.md").write_text("broad review placeholder\n", encoding="utf-8")
    (repository / "docs/reviews/focused.md").write_text("focused review placeholder\n", encoding="utf-8")
    compiled.write_to(repository)
    (repository / "consumer-robust-test-request.yaml").write_text(robust_request_text(head), encoding="utf-8")
    (repository / "consumer-robust-test-config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize compiled robust Commission")
    expected_head = git(repository, "rev-parse", "HEAD")

    worker_only_config = consumer_config_from_yaml(config_text())
    envelope = resolve_execution(worker_only_config, {}, _WORKER_PHASE)
    with pytest.raises(CommissionError, match="operator admission refused"):
        verify_commission(
            "consumer-robust-test-request.yaml", "consumer-robust-test-config.yaml",
            repository=repository, expected_head=expected_head, execution_envelope=envelope,
        )


def test_consumer_verify_rejects_envelope_digest_mismatched_with_its_own_text(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(simple_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    expected_head = commit_compiled(repository, compiled)
    (repository / "consumer-simple-test-request.yaml").write_text(simple_request_text(head), encoding="utf-8")
    (repository / "consumer-simple-test-config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize consumer request/config inputs")
    expected_head = git(repository, "rev-parse", "HEAD")

    envelope = resolve_execution(config, {}, _WORKER_PHASE)
    forged = dataclasses.replace(envelope, digest="0" * 64)
    with pytest.raises(CommissionError, match="execution envelope digest does not match its own bound text"):
        verify_commission(
            "consumer-simple-test-request.yaml", "consumer-simple-test-config.yaml",
            repository=repository, expected_head=expected_head, execution_envelope=forged,
        )
