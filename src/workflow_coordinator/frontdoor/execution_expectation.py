"""The execution expectation ``wfc request`` writes beside the request (QW5 S1).

``wfc request`` previews an execution envelope the written Consumer Request
does not carry, and ``wfc run --request`` resolves its own envelope from the
committed config and its own flags. The expectation is the small, deterministic
statement of the per-phase bindings that were accepted at ``wfc request``, so
a launch can notice that it resolved something else. This module is only the
pure core of that mechanism: the name derivation, the artifact's bytes, a
strict parser and the comparison. It reads no file, writes no file, starts no
provider; ``wfc run`` calls it once, from ``_authorize``, through
``_execution_expectation_gate``.

The one rule is **compare, never consume**. The expectation is untrusted
comparison data. It is never an input to ``config.resolve_execution`` and
never supplies a binding; the only thing it can do is make a launch stop. A
tampered, stale or hostile file can therefore at worst refuse the operator's
own launch -- every state it introduces is at least as refusing as having no
expectation. Nothing here may be changed to let a launch read a binding out of
it.

An operator statement that a difference is intended (an *accepted
difference*) is a separate, later concept and replaces no existing
authorization; this core only reports differences.

Design: ``docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/
qw5-handover-design/`` (decision, Q1 to Q7, slices S1 to S4).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

from ..api_access import DEFAULT_ACCESS_SOURCE
from ..commissioning import CommissionError, _mapping, _text, _yaml_load
from .config import ExecutionEnvelope
from .request import ConsumerRequest

EXPECTATION_SCHEMA_VERSION = 1
EXPECTATION_SUFFIX = ".execution.yaml"

# The only fields that have a command-line layer, in the order the shared
# renderer shows them. ``max_budget_usd`` exists only for an ``api_key`` phase.
BINDING_FIELDS = ("adapter", "model", "reasoning", "access", "max_budget_usd")
_REQUIRED_BINDING_FIELDS = frozenset({"adapter", "model", "reasoning", "access"})

# The one statement of an absent expectation. A missing artifact never aborts a
# launch (existing requests keep working), but the absence must be visible as a
# missing safeguard; ``wfc run`` prints exactly this line.
NO_EXPECTATION_STATEMENT = (
    "no execution expectation found: the launched bindings are not protected against drift"
)

_ENVELOPE_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
_HEADER = (
    "# Execution expectation written by `wfc request`: the accepted per-phase bindings.\n"
    "# `wfc run` compares its own bindings with it and never reads a binding out of it.\n"
)
_CONTEXT = "execution expectation"
_TOP_LEVEL_KEYS = frozenset({
    "schema_version", "commission_id", "work_item_id", "envelope_digest", "phase_bindings", "decided_by",
})


def expectation_path_for(request_path: Path) -> Path:
    """The one name derivation both commands call: a trailing ``.yaml`` or
    ``.yml`` of the request is replaced by ``.execution.yaml``, anything else
    gets ``.execution.yaml`` appended. Pure: the path is never touched."""

    if request_path.suffix in (".yaml", ".yml"):
        return request_path.with_name(request_path.stem + EXPECTATION_SUFFIX)
    return request_path.with_name(request_path.name + EXPECTATION_SUFFIX)


@dataclass(frozen=True)
class ExecutionExpectation:
    """What an expectation file states, parsed under its closed schema.

    ``phase_bindings`` is the gate; ``decided_by`` (the layer that decided
    each field) is carried for the message only and never decides anything.
    """

    commission_id: str
    work_item_id: str
    envelope_digest: str
    phase_bindings: Mapping[str, Mapping[str, str]]
    decided_by: Mapping[str, Mapping[str, str]]


@dataclass(frozen=True)
class ExecutionDifference:
    """One difference between the accepted bindings and a resolved envelope.

    For a field difference ``field`` names the field and ``accepted`` /
    ``resolved`` are its values on each side, ``None`` where a side does not
    state it (``max_budget_usd`` of a subscription phase). For a phase present
    on one side only ``field`` is ``None`` and the present side carries the
    phase's whole binding as one line (``format_phase_binding``), the absent
    side ``None``. ``accepted_by`` / ``resolved_by`` name the deciding layer.
    """

    phase: str
    field: str | None
    accepted: str | None
    resolved: str | None
    accepted_by: str | None
    resolved_by: str | None

    @property
    def key(self) -> str:
        """``PHASE.FIELD`` (or ``PHASE`` for a phase on one side only)."""

        return self.phase if self.field is None else f"{self.phase}.{self.field}"


def format_phase_binding(binding: Mapping[str, str]) -> str:
    """One phase's binding as ``field=value`` words in ``BINDING_FIELDS`` order."""

    return " ".join(f"{name}={binding[name]}" for name in BINDING_FIELDS if name in binding)


def _projected_bindings(
    envelope: ExecutionEnvelope,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """The effective five-field binding of every executing phase and the layer
    that decided each field, read from the resolved envelope. The writer and
    the comparison share this one projection, so what is written and what is
    compared cannot drift. ``access`` unnamed by every layer is the WFC
    default and says so, exactly as the shared renderer does."""

    bindings: dict[str, dict[str, str]] = {}
    decided: dict[str, dict[str, str]] = {}
    for phase, binding in envelope.configuration.phase_bindings.items():
        values = {
            "adapter": binding.adapter, "model": binding.model,
            "reasoning": binding.reasoning, "access": binding.access,
        }
        if binding.max_budget_usd is not None:
            values["max_budget_usd"] = binding.max_budget_usd
        layers = envelope.sources.get(phase, {})
        bindings[phase] = values
        decided[phase] = {
            name: layers.get(name, DEFAULT_ACCESS_SOURCE if name == "access" else "unknown")
            for name in values
        }
    return bindings, decided


def expectation_text(request: ConsumerRequest, envelope: ExecutionEnvelope) -> str:
    """The expectation's bytes: deterministic for identical inputs, sorted
    keys, and no timestamp, path, host fact or credential -- ``access`` is a
    mode word and nothing here names a key file."""

    bindings, decided = _projected_bindings(envelope)
    document = {
        "schema_version": EXPECTATION_SCHEMA_VERSION,
        "commission_id": request.commission_id,
        "work_item_id": request.work_item_id,
        "envelope_digest": f"sha256:{envelope.digest}",
        "phase_bindings": {phase: bindings[phase] for phase in sorted(bindings)},
        "decided_by": {phase: decided[phase] for phase in sorted(decided)},
    }
    return _HEADER + yaml.safe_dump(document, sort_keys=True, allow_unicode=True, default_flow_style=False)


def _field_values(
    value: Any, *, context: str, required: frozenset[str], optional: frozenset[str] = frozenset(),
) -> dict[str, str]:
    data = _mapping(value, context=context, required=set(required), optional=set(optional))
    return {name: _text(data[name], context=f"{context}.{name}") for name in BINDING_FIELDS if name in data}


def _phase_mapping(value: Any, *, context: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not value:
        raise CommissionError(f"{context} must be a non-empty mapping of phase name to binding")
    for phase in value:
        if not isinstance(phase, str) or not phase.strip():
            raise CommissionError(f"{context} phase names must be non-empty strings")
    return value


def expectation_from_yaml(text: str) -> ExecutionExpectation:
    """Parse an expectation under its closed schema, treating it as untrusted.

    Refused by name: an unexpected key, an unknown ``schema_version``, a
    ``phase_bindings`` that is not a mapping of phase to binding, a binding
    with an unknown or missing field, a ``decided_by`` that does not describe
    exactly the phases and fields of ``phase_bindings``, and a malformed
    digest. Raises ``CommissionError``.
    """

    data = _yaml_load(text, context=_CONTEXT)
    if isinstance(data, dict) and "schema_version" in data:
        version = data["schema_version"]
        if isinstance(version, bool) or version != EXPECTATION_SCHEMA_VERSION:
            raise CommissionError(
                f"{_CONTEXT}.schema_version {version!r} is not supported "
                f"(expected {EXPECTATION_SCHEMA_VERSION})"
            )
    data = _mapping(data, context=_CONTEXT, required=set(_TOP_LEVEL_KEYS))
    commission_id = _text(data["commission_id"], context=f"{_CONTEXT}.commission_id")
    work_item_id = _text(data["work_item_id"], context=f"{_CONTEXT}.work_item_id")
    digest = _text(data["envelope_digest"], context=f"{_CONTEXT}.envelope_digest")
    if _ENVELOPE_DIGEST.fullmatch(digest) is None:
        raise CommissionError(f"{_CONTEXT}.envelope_digest must be sha256: followed by 64 lowercase hex digits")

    raw_bindings = _phase_mapping(data["phase_bindings"], context=f"{_CONTEXT}.phase_bindings")
    bindings = {
        phase: _field_values(
            raw_bindings[phase], context=f"{_CONTEXT}.phase_bindings.{phase}",
            required=_REQUIRED_BINDING_FIELDS, optional=frozenset({"max_budget_usd"}),
        )
        for phase in sorted(raw_bindings)
    }
    raw_decided = _phase_mapping(data["decided_by"], context=f"{_CONTEXT}.decided_by")
    if set(raw_decided) != set(bindings):
        raise CommissionError(
            f"{_CONTEXT}.decided_by must name exactly the phases of phase_bindings: "
            f"{', '.join(sorted(set(raw_decided) ^ set(bindings)))}"
        )
    decided = {
        phase: _field_values(
            raw_decided[phase], context=f"{_CONTEXT}.decided_by.{phase}",
            required=frozenset(bindings[phase]),
        )
        for phase in sorted(raw_decided)
    }
    return ExecutionExpectation(
        commission_id=commission_id, work_item_id=work_item_id, envelope_digest=digest,
        phase_bindings=bindings, decided_by=decided,
    )


def compare(expected: ExecutionExpectation, envelope: ExecutionEnvelope) -> tuple[ExecutionDifference, ...]:
    """Every difference between the accepted bindings and the resolved
    envelope, ordered by phase and then by ``BINDING_FIELDS``.

    Values alone decide: a field whose value agrees is no difference even when
    a different layer decided it now, since a value that stops coming from the
    command line because the operator committed it is a convergence, not a
    drift. A phase present on one side only is one difference of its own. The
    envelope digest is not compared: a config change elsewhere moves it
    without moving a binding and must not stop a launch. Pure; the expectation
    is never used to build or alter a binding.
    """

    resolved, resolved_layers = _projected_bindings(envelope)
    accepted = expected.phase_bindings
    differences: list[ExecutionDifference] = []
    for phase in sorted(set(accepted) | set(resolved)):
        if phase not in resolved:
            differences.append(ExecutionDifference(
                phase, None, format_phase_binding(accepted[phase]), None, None, None))
            continue
        if phase not in accepted:
            differences.append(ExecutionDifference(
                phase, None, None, format_phase_binding(resolved[phase]), None, None))
            continue
        for name in BINDING_FIELDS:
            accepted_value = accepted[phase].get(name)
            resolved_value = resolved[phase].get(name)
            if accepted_value == resolved_value:
                continue
            differences.append(ExecutionDifference(
                phase, name, accepted_value, resolved_value,
                expected.decided_by.get(phase, {}).get(name), resolved_layers[phase].get(name),
            ))
    return tuple(differences)
