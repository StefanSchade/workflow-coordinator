"""The ``CommitIntent.paths`` description in both structured-result projections.

The schema is what the provider model reads when it fills ``commit_intent``;
the description states the Agent Operating Contract's own rule there.  These
tests pin that exactly one annotation was added, that it is the one shared
constant in every projection the builders produce, that the Codex strict-subset
checker admits only that annotation, and that the contract itself is untouched.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.resources
import json
from collections.abc import Iterator
from typing import Any

import pytest

from workflow_coordinator import prompt
from workflow_coordinator.adapter import Invocation
from workflow_coordinator.codex_adapter import (
    OpenAIStrictSchemaError,
    assert_openai_strict_schema,
    projected_result_openai_schema,
    routing_result_openai_schema,
    structured_result_envelope_openai_schema,
)
from workflow_coordinator.model import ResultContractKind, admits_result_contract_version
from workflow_coordinator.structured_result_schema import (
    COMMIT_INTENT_PATHS_DESCRIPTION,
    projected_result_schema,
    routing_result_schema,
    structured_result_envelope_schema,
)

_ROUTES = ("broad_review", "correction")
_INVOCATION = Invocation("RUN-D", "H001", "INV-D")
_AUTHORITIES: tuple[tuple[str, ...] | None, ...] = (
    None, (), ("resolve",), ("resolve", "residual", "supersede", "reopen"),
)
_FAMILY_KINDS = tuple(ResultContractKind)
_EXPECTED_TEXT = (
    "List in CommitIntent.paths only files you actually changed in this Hop, "
    "one regular file per path. Do not list a directory or an unchanged file."
)
# SHA-256 of the canonical JSON of every projection one builder produces for the
# matrix above, taken from the code before the description existed.
_PRE_CHANGE_DIGESTS: dict[str, str] = {
    "claude-routing": "e727b94656d70f417566a7e036d3a5808eef2b1dd9c229b1204b929c820fe203",
    "claude-projected": "691d0c1787128ceab7627b314998074c44b2fe362cab155eb6b9754ff5d04f73",
    "claude-envelope": "b7429124158aed4209545ca0ab27dacf703725a6f04c44b4b6a34fb89e7a8b74",
    "codex-routing": "b1d16bb061baf55eac4232eb0a09b45e033676bcc708e393ed7490251b9e22d9",
    "codex-projected": "1e20b6155fa0579a2691da87a86377ff1fe979aebc9cd125371066a92e986f11",
    "codex-envelope": "b7429124158aed4209545ca0ab27dacf703725a6f04c44b4b6a34fb89e7a8b74",
}
# ``result`` is the node a builder returns for the routing/projected builders;
# the envelope builders wrap it one level deeper.
_COMMIT_INTENT_PATHS = ("properties", "commit_intent", "anyOf", 1, "properties", "paths")


def _admitted_kind_versions() -> Iterator[tuple[ResultContractKind, int]]:
    for kind in _FAMILY_KINDS:
        for version in (1, 2, 3):
            if admits_result_contract_version(kind, version):
                yield kind, version


def _claude_variants() -> Iterator[tuple[str, str, dict[str, Any]]]:
    """(builder, label, schema) for every Claude/envelope projection input."""
    for version in (1, 2):
        for authority in _AUTHORITIES:
            yield "claude-routing", f"v{version}/{authority}", routing_result_schema(
                version, permitted_routes=_ROUTES, finding_authority=authority)
    for kind, version in _admitted_kind_versions():
        for authority in _AUTHORITIES:
            label = f"{kind.value}/v{version}/{authority}"
            yield "claude-projected", label, projected_result_schema(
                kind, version, permitted_routes=_ROUTES, finding_authority=authority)
            yield "claude-envelope", label, structured_result_envelope_schema(
                _INVOCATION, version, kind, permitted_routes=_ROUTES, finding_authority=authority)


def _codex_variants() -> Iterator[tuple[str, str, dict[str, Any]]]:
    """(builder, label, schema) for every Codex projection input."""
    for version in (1, 2):
        yield "codex-routing", f"v{version}", routing_result_openai_schema(
            version, permitted_routes=_ROUTES)
    for kind, version in _admitted_kind_versions():
        label = f"{kind.value}/v{version}"
        yield "codex-projected", label, projected_result_openai_schema(
            kind, version, permitted_routes=_ROUTES)
        for authority in _AUTHORITIES:
            yield "codex-envelope", f"{label}/{authority}", structured_result_envelope_openai_schema(
                _INVOCATION, version, kind, permitted_routes=_ROUTES, finding_authority=authority)


def _all_variants() -> list[tuple[str, str, dict[str, Any]]]:
    return [*_claude_variants(), *_codex_variants()]


def _result_node(builder: str, schema: dict[str, Any]) -> dict[str, Any]:
    return schema["properties"]["result"] if builder.endswith("envelope") else schema


def _at(node: Any, path: tuple[Any, ...]) -> Any:
    for step in path:
        node = node[step]
    return node


def _description_locations(node: Any, location: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    """Every place a ``description`` key occurs, at any depth."""
    found: list[tuple[Any, ...]] = []
    if isinstance(node, dict):
        for key, child in node.items():
            if key == "description":
                found.append((*location, key))
            found.extend(_description_locations(child, (*location, key)))
    elif isinstance(node, list):
        for index, child in enumerate(node):
            found.extend(_description_locations(child, (*location, index)))
    return found


def _problems(builder: str, schema: dict[str, Any]) -> list[str]:
    """What is wrong with the description placement of one projection."""
    result = _result_node(builder, schema)
    expected_location = (
        ("properties", "result", *_COMMIT_INTENT_PATHS, "description")
        if builder.endswith("envelope") else (*_COMMIT_INTENT_PATHS, "description")
    )
    found = _description_locations(schema)
    problems = []
    if found != [expected_location]:
        problems.append(f"description locations {found} != [{expected_location}]")
    paths = _at(result, _COMMIT_INTENT_PATHS)
    if paths.get("description") != COMMIT_INTENT_PATHS_DESCRIPTION:
        problems.append("commit_intent.paths description is not the constant")
    return problems


def _stripped(builder: str, schema: dict[str, Any]) -> dict[str, Any]:
    """A copy with exactly the one annotation deleted."""
    copied = copy.deepcopy(schema)
    del _at(_result_node(builder, copied), _COMMIT_INTENT_PATHS)["description"]
    return copied


def _digest(schemas: list[dict[str, Any]]) -> str:
    return hashlib.sha256(
        json.dumps(schemas, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def test_the_description_text_is_exactly_the_decided_sentence() -> None:
    assert COMMIT_INTENT_PATHS_DESCRIPTION == _EXPECTED_TEXT


def test_the_matrix_covers_every_builder_family_kind_and_version() -> None:
    builders = {builder for builder, _, _ in _all_variants()}
    assert builders == {
        "claude-routing", "claude-projected", "claude-envelope",
        "codex-routing", "codex-projected", "codex-envelope",
    }
    labels = {label for builder, label, _ in _all_variants() if builder == "claude-envelope"}
    for kind, version in _admitted_kind_versions():
        assert any(label.startswith(f"{kind.value}/v{version}/") for label in labels)
    assert {(kind, version) for kind, version in _admitted_kind_versions()} >= {
        (ResultContractKind.WORK_RESULT, 3), (ResultContractKind.REVIEW_VERDICT, 3),
        (ResultContractKind.GENERIC_ROUTING_RESULT, 1), (ResultContractKind.GENERIC_ROUTING_RESULT, 2),
    }


@pytest.mark.parametrize("builder", [
    "claude-routing", "claude-projected", "claude-envelope",
    "codex-routing", "codex-projected", "codex-envelope",
])
def test_every_projection_carries_exactly_the_constant_on_commit_intent_paths(builder: str) -> None:
    variants = [(label, schema) for name, label, schema in _all_variants() if name == builder]
    assert variants
    for label, schema in variants:
        assert _problems(builder, schema) == [], label
        paths = _at(_result_node(builder, schema), _COMMIT_INTENT_PATHS)
        # The annotation sits beside the unchanged array shape.
        assert paths == {
            "type": "array", "items": {"type": "string"},
            "description": COMMIT_INTENT_PATHS_DESCRIPTION,
        }, label


def test_the_commit_intent_node_around_paths_is_otherwise_unchanged() -> None:
    for builder, label, schema in _all_variants():
        intent = _at(_result_node(builder, schema), _COMMIT_INTENT_PATHS[:-2])
        assert set(intent["properties"]) == {"paths", "subject"}, label
        assert intent["required"] == ["paths", "subject"], label
        assert intent["additionalProperties"] is False and intent["type"] == "object", label
        assert intent["properties"]["subject"] == {"type": "string"}, label


@pytest.mark.parametrize("builder", [
    "claude-routing", "claude-projected", "claude-envelope",
    "codex-routing", "codex-projected", "codex-envelope",
])
def test_removing_that_one_key_leaves_the_pre_change_schema(builder: str) -> None:
    """Every other byte of every projection is the pre-change schema.

    The pinned digests were taken over the schemas with exactly the one key
    deleted; any other drift (a second annotation, a changed enum, a moved
    property) changes the digest.
    """
    stripped = [
        _stripped(name, schema) for name, _, schema in sorted(
            _all_variants(), key=lambda item: (item[0], item[1])) if name == builder
    ]
    assert _digest(stripped) == _PRE_CHANGE_DIGESTS[builder]


def test_both_projections_stay_equal_once_the_description_is_removed() -> None:
    claude = {(b.removeprefix("claude-"), l): _stripped(b, s)
              for b, l, s in _claude_variants() if b != "claude-routing"}
    codex = {(b.removeprefix("codex-"), l): _stripped(b, s)
             for b, l, s in _codex_variants() if b != "codex-routing"}
    for (builder, label), schema in codex.items():
        # The Codex per-family copy carries no Finding authority narrowing.
        if builder == "projected":
            assert schema == claude[(builder, f"{label}/None")], label
        else:
            assert schema == claude[(builder, label)], label


def test_a_missing_altered_or_extra_description_is_detected() -> None:
    for builder, schema in (
        ("claude-envelope", structured_result_envelope_schema(
            _INVOCATION, 3, ResultContractKind.WORK_RESULT, permitted_routes=_ROUTES)),
        ("codex-projected", projected_result_openai_schema(
            ResultContractKind.WORK_RESULT, 3, permitted_routes=_ROUTES)),
    ):
        assert _problems(builder, schema) == []
        removed = _stripped(builder, schema)
        assert _problems(builder, removed)
        altered = copy.deepcopy(schema)
        _at(_result_node(builder, altered), _COMMIT_INTENT_PATHS)["description"] += " "
        assert _problems(builder, altered)
        for extra_at in (
            ("properties", "summary"),
            ("properties", "commit_intent", "anyOf", 1, "properties", "subject"),
        ):
            extra = copy.deepcopy(schema)
            _at(_result_node(builder, extra), extra_at)["description"] = COMMIT_INTENT_PATHS_DESCRIPTION
            assert _problems(builder, extra)
        top = copy.deepcopy(schema)
        top["description"] = "x"
        assert _problems(builder, top)


def test_the_strict_checker_accepts_every_codex_projection_with_the_description() -> None:
    count = 0
    for _, _, schema in _codex_variants():
        assert_openai_strict_schema(schema)
        count += 1
    assert count


def _codex_envelope() -> dict[str, Any]:
    return structured_result_envelope_openai_schema(
        _INVOCATION, 3, ResultContractKind.WORK_RESULT, permitted_routes=_ROUTES)


def _paths_node(schema: dict[str, Any]) -> dict[str, Any]:
    return _at(schema["properties"]["result"], _COMMIT_INTENT_PATHS)


def test_the_strict_checker_still_rejects_another_unsupported_keyword() -> None:
    for keyword, value in (("pattern", "x"), ("minItems", 1), ("title", "t"), ("default", [])):
        schema = _codex_envelope()
        _paths_node(schema)[keyword] = value
        with pytest.raises(OpenAIStrictSchemaError, match=rf"unsupported keywords \['{keyword}'\]"):
            assert_openai_strict_schema(schema)
    # description does not widen what else a node may carry.
    schema = _codex_envelope()
    _paths_node(schema)["pattern"] = "x"
    with pytest.raises(OpenAIStrictSchemaError, match="unsupported keywords"):
        assert_openai_strict_schema(schema)


@pytest.mark.parametrize("value", [5, None, True, ["a"], {"type": "string"}])
def test_the_strict_checker_rejects_a_description_that_is_not_a_string(value: Any) -> None:
    schema = _codex_envelope()
    _paths_node(schema)["description"] = value
    with pytest.raises(OpenAIStrictSchemaError, match="description must be a string"):
        assert_openai_strict_schema(schema)


def test_the_strict_checker_rejects_a_node_mixing_anyof_with_description() -> None:
    schema = _codex_envelope()
    escalation = schema["properties"]["result"]["properties"]["escalation"]
    assert set(escalation) == {"anyOf"}
    escalation["description"] = "x"
    with pytest.raises(OpenAIStrictSchemaError, match="pure anyOf node"):
        assert_openai_strict_schema(schema)


def test_a_description_cannot_stand_in_for_a_schema_node() -> None:
    schema = _codex_envelope()
    schema["properties"]["result"]["properties"]["summary"] = {"description": "text only"}
    with pytest.raises(OpenAIStrictSchemaError, match="explicit type is required"):
        assert_openai_strict_schema(schema)


def test_the_operating_contract_resource_and_its_provenance_are_untouched() -> None:
    contract = prompt.load_agent_operating_contract()
    data = (importlib.resources.files(prompt.__package__) / prompt.RESOURCE).read_bytes()
    provenance = contract.provenance()
    assert provenance["version"] == 7
    assert provenance["byte_count"] == len(data)
    assert provenance["sha256"] == hashlib.sha256(data).hexdigest()
    # The exact pinned digest and byte count are asserted by
    # ``tests/architecture/test_package_boundaries.py`` and
    # ``tests/unit/test_a3_operating_contract.py``; neither is edited here.

