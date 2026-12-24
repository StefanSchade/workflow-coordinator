"""Bounded consumer-neutral Commission request parsing (BP2b).

A ``ConsumerRequest`` is the task-shaped half of a BP2b compile input.  It
deliberately carries no execution binding: no adapter, model, reasoning
effort, or provider key is a legal field anywhere in this grammar.  Execution
choices are resolved separately, per executing phase, by
``frontdoor.config.resolve_execution``; the ``personas`` key here is keyed by
workflow *role*, which is an authority fact and selects no execution setting.
``evidence`` is an *ordered* list of named commands -- the sequence the
Coordinator runs, in that order and fail-fast, as the pre-launch baseline
probe and after every gated Hop (FTR-WFC-EVIDENCE-COMMAND-SEQUENCE).
The closed-schema parsing helpers reused from ``commissioning`` reject any
unexpected field, which is what actually refuses a forged binding key -- this
module does not additionally deny-list field names. Three keys are optional.
``context_view`` (CX2 of FTR-WFC-CONTEXT-SCULPTING) declares per-phase path
visibility; it is parsed by ``serialization.context_view_entry_from_data``
and compiled per phase by ``commissioning.compile_commission``.
``required_service_availability`` (GM-S4a of
FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION), names the declared
external MCP services whose availability a phase's Hop needs before it
starts; it is a start precondition only and never an obligation to call
(GM-R15), and the Consumer Config alone decides which services exist and
which phase may use them.
``required_inputs`` (QW1 E1) names literal repository-relative paths each
receiving phase must be able to read with its file tools; like the key above
it requires within an existing authorization and never creates or widens one.
It is parsed by ``serialization.required_input_entry_from_data``, resolved per
phase by ``commissioning.compile_commission`` and judged at the checkout at
authorization and at every dispatch.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from ..commissioning import CommissionError, TaskBinding, _SHA, _mapping, _path, _text, _within, _yaml_load
from ..model import (
    CONTEXT_VIEW_KEY,
    COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS,
    MCP_REQUIRED_AVAILABILITY_KEY,
    MCP_SERVICES_LIMIT,
    REQUIRED_INPUTS_KEY,
    RequiredInput,
    ViewDeclaration,
)
from ..serialization import (
    CONTEXT_VIEW_LIMITS,
    REQUIRED_INPUTS_LIMITS,
    ValidationError,
    context_view_entry_from_data,
    mcp_required_availability_entry_from_data,
    required_input_entry_from_data,
)

_SUPPORTED_PROGRAMS = {("simple", "v1"), ("robust", "v1"), ("robust", "v2")}
_REQUIRED_PERSONAS = {
    ("simple", "v1"): {"worker"},
    ("robust", "v1"): {"worker", "independent_reviewer"},
    ("robust", "v2"): {"worker", "independent_reviewer"},
}
_REQUIRED_ARTIFACTS = {
    ("simple", "v1"): frozenset(),
    ("robust", "v1"): frozenset({"broad_review", "focused_review"}),
    ("robust", "v2"): frozenset({"broad_review", "focused_review"}),
}


@dataclass(frozen=True)
class ProgramRef:
    id: str
    revision: str


# Deliberately the same shape ``policy.evidence_commands`` enforces
# (``serialization._evidence_commands``): a request must never be able to
# compile into a policy its own loader would refuse.
_EVIDENCE_COMMAND_NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}")
DEGENERATE_EVIDENCE_COMMAND_NAME = "task-check"


@dataclass(frozen=True)
class EvidenceCommandRequest:
    """One named gate of the ordered evidence sequence (O7, decision D6)."""

    name: str
    argv: tuple[str, ...]
    timeout_seconds: int


@dataclass(frozen=True)
class GuidanceRef:
    """A consumer-owned repository_policy source, pinned like any other input."""

    path: str
    source_commit: str


@dataclass(frozen=True)
class ContextViewEntry:
    """One entry of the optional ``context_view`` list (CX2 of
    FTR-WFC-CONTEXT-SCULPTING): the declaration and the executing phases it
    applies to (``None``: every executing phase)."""

    declaration: ViewDeclaration
    phases: tuple[str, ...] | None = None

    def applies_to(self, phase: str) -> bool:
        return self.phases is None or phase in self.phases


@dataclass(frozen=True)
class RequiredServiceAvailabilityEntry:
    """One entry of the optional ``required_service_availability`` list
    (GM-S4a): the declared service whose availability this Commission needs
    before a phase's Hop starts, and the executing phases it applies to
    (``None``: every executing phase).

    It states a *start precondition*, never a use: the agent is not told of
    it, nothing obliges a call, and a required service that is delivered and
    never called is a normal outcome (GM-R15). It can neither create nor
    widen an authorization -- the Consumer Config declares which services
    exist and which phase may use them, and requiring a service outside that
    is refused at plan time."""

    service: str
    phases: tuple[str, ...] | None = None

    def applies_to(self, phase: str) -> bool:
        return self.phases is None or phase in self.phases


@dataclass(frozen=True)
class RequiredInputEntry:
    """One entry of the optional ``required_inputs`` list (QW1 E1): the path
    each receiving phase must be able to read, and the executing phases it
    applies to (``None``: every executing phase). A requirement inside the
    authorization that already exists -- the checkout -- never a grant."""

    declaration: RequiredInput
    phases: tuple[str, ...] | None = None

    def applies_to(self, phase: str) -> bool:
        return self.phases is None or phase in self.phases


@dataclass(frozen=True)
class ConsumerRequest:
    schema_version: int
    commission_id: str
    work_item_id: str
    authority_source: str
    program: ProgramRef
    task: TaskBinding
    scope: tuple[str, ...]
    personas: Mapping[str, str]
    evidence: tuple[EvidenceCommandRequest, ...]
    max_autonomous_hops: int
    durable_artifacts: Mapping[str, tuple[str, ...]]
    guidance: GuidanceRef
    raw_text: str
    # Empty without the optional key, which leaves every compiled byte as it was.
    context_view: tuple[ContextViewEntry, ...] = ()
    # GM-S4a: empty without the optional key, likewise.
    required_service_availability: tuple[RequiredServiceAvailabilityEntry, ...] = ()
    # QW1 E1: empty without the optional key, likewise.
    required_inputs: tuple[RequiredInputEntry, ...] = ()


def _evidence_command_request(value: Any, *, context: str, name: str | None) -> EvidenceCommandRequest:
    """Parse one gate. ``name`` is None for a list item, which names itself."""

    required = {"argv", "timeout_seconds"} if name is not None else {"name", "argv", "timeout_seconds"}
    data = _mapping(value, context=context, required=required)
    if name is None:
        name = _text(data["name"], context=f"{context}.name")
        if _EVIDENCE_COMMAND_NAME.fullmatch(name) is None:
            raise CommissionError(
                f"{context}.name must match [a-z][a-z0-9_-]{{0,63}}: {name!r}"
            )
    raw_argv = data["argv"]
    if not isinstance(raw_argv, list) or not raw_argv:
        raise CommissionError(f"{context}.argv must be a non-empty list")
    argv: list[str] = []
    for index, item in enumerate(raw_argv):
        if not isinstance(item, str) or "\0" in item:
            raise CommissionError(f"{context}.argv[{index}] must be a string without NUL")
        if index == 0 and not item:
            raise CommissionError(f"{context}.argv[0] must be non-empty")
        argv.append(item)
    timeout = data["timeout_seconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS:
        raise CommissionError(
            f"{context}.timeout_seconds must be a non-boolean integer in 1..{COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS}"
        )
    return EvidenceCommandRequest(name, tuple(argv), timeout)


def _evidence_sequence(value: Any, *, context: str) -> tuple[EvidenceCommandRequest, ...]:
    """Parse the ordered, non-empty evidence sequence in either admitted form.

    A YAML *list* declares the ordered named gates; a single YAML *mapping*
    is the degenerate list of exactly one gate named ``task-check`` -- the
    pre-O7 form, which stays admitted unchanged (FTR-WFC-EVIDENCE-COMMAND-
    SEQUENCE, Design decision (c)). The two are distinguished by type, never
    by a flag, so no request can declare both.
    """

    if isinstance(value, dict):
        if "name" in value:
            # Refuse by name rather than through the closed schema's generic
            # "forbidden field" message: naming a command is exactly what the
            # list form is for, and the author is one bracket away from it.
            raise CommissionError(
                f"{context} names a command, so it must be a list of commands, not one mapping"
            )
        return (
            _evidence_command_request(
                value, context=context, name=DEGENERATE_EVIDENCE_COMMAND_NAME
            ),
        )
    if not isinstance(value, list) or not value:
        raise CommissionError(
            f"{context} must be a non-empty list of named commands, or one "
            "{argv, timeout_seconds} mapping as the degenerate single-command form"
        )
    commands = tuple(
        _evidence_command_request(item, context=f"{context}[{index}]", name=None)
        for index, item in enumerate(value)
    )
    names = [command.name for command in commands]
    if len(set(names)) != len(names):
        duplicates = sorted({name for name in names if names.count(name) > 1})
        raise CommissionError(f"{context} command names must be unique: {', '.join(duplicates)}")
    return commands


def _guidance_ref(value: Any, *, context: str) -> GuidanceRef:
    data = _mapping(value, context=context, required={"path", "source_commit"})
    source_commit = _text(data["source_commit"], context=f"{context}.source_commit")
    if not _SHA.fullmatch(source_commit):
        raise CommissionError(f"{context}.source_commit must be a full lowercase 40-character SHA")
    return GuidanceRef(_path(data["path"], context=f"{context}.path"), source_commit)


def _program_ref(value: Any, *, context: str) -> ProgramRef:
    data = _mapping(value, context=context, required={"id", "revision"})
    program = ProgramRef(_text(data["id"], context=f"{context}.id"), _text(data["revision"], context=f"{context}.revision"))
    if (program.id, program.revision) not in _SUPPORTED_PROGRAMS:
        raise CommissionError(
            "only the closed simple@v1, robust@v1 and robust@v2 programs are supported by the consumer compiler"
        )
    return program


def _context_view(value: Any, *, context: str) -> tuple[ContextViewEntry, ...]:
    """The optional ``context_view`` list, strictly (design, ``declaration``):
    a non-empty list of at most ``CONTEXT_VIEW_LIMITS.entries`` entries with
    the keys ``path``, ``state``, ``phases`` and ``reason``; every other key is
    refused by name. Duplicate paths and phase names are judged per executing
    phase by the compiler, which knows the program."""

    if not isinstance(value, list) or not value:
        raise CommissionError(f"{context} must be a non-empty list of path declarations")
    if len(value) > CONTEXT_VIEW_LIMITS.entries:
        raise CommissionError(f"{context} holds more than {CONTEXT_VIEW_LIMITS.entries} declarations")
    entries: list[ContextViewEntry] = []
    for index, item in enumerate(value):
        try:
            declaration, phases = context_view_entry_from_data(item, context=f"{context}[{index}]", allow_phases=True)
        except ValidationError as error:
            raise CommissionError(str(error)) from error
        entries.append(ContextViewEntry(declaration, phases))
    return tuple(entries)


def _required_service_availability(
    value: Any, *, context: str,
) -> tuple[RequiredServiceAvailabilityEntry, ...]:
    """The optional ``required_service_availability`` list, strictly: a
    non-empty list of at most ``MCP_SERVICES_LIMIT`` entries with the keys
    ``service`` and ``phases``; every other key is refused by name. Whether
    the phases are executing phases of the program, and whether the Consumer
    Config authorizes each service for them, is judged by the compiler, which
    knows both (`commissioning.compile_commission`)."""

    if not isinstance(value, list) or not value:
        raise CommissionError(f"{context} must be a non-empty list of service requirements")
    if len(value) > MCP_SERVICES_LIMIT:
        raise CommissionError(f"{context} holds more than {MCP_SERVICES_LIMIT} requirements")
    entries: list[RequiredServiceAvailabilityEntry] = []
    for index, item in enumerate(value):
        try:
            service, phases = mcp_required_availability_entry_from_data(item, context=f"{context}[{index}]")
        except ValidationError as error:
            raise CommissionError(str(error)) from error
        entries.append(RequiredServiceAvailabilityEntry(service, phases))
    if len({entry.service for entry in entries}) != len(entries):
        raise CommissionError(f"{context} names a service more than once")
    return tuple(entries)


def _required_inputs(value: Any, *, context: str) -> tuple[RequiredInputEntry, ...]:
    """The optional ``required_inputs`` list, strictly: a non-empty list of at
    most ``REQUIRED_INPUTS_LIMITS.entries`` entries with the keys ``path``,
    ``phases`` and ``reason``; every other key is refused by name. Whether the
    phases are executing phases of the program, and a path twice for one
    phase, is judged by the compiler, which knows the program."""

    if not isinstance(value, list) or not value:
        raise CommissionError(f"{context} must be a non-empty list of required inputs")
    if len(value) > REQUIRED_INPUTS_LIMITS.entries:
        raise CommissionError(f"{context} holds more than {REQUIRED_INPUTS_LIMITS.entries} required inputs")
    entries: list[RequiredInputEntry] = []
    for index, item in enumerate(value):
        try:
            declaration, phases = required_input_entry_from_data(
                item, context=f"{context}[{index}]", allow_phases=True)
        except ValidationError as error:
            raise CommissionError(str(error)) from error
        entries.append(RequiredInputEntry(declaration, phases))
    return tuple(entries)


def consumer_request_from_yaml(text: str) -> ConsumerRequest:
    """Parse exactly the deliberately small consumer-request vocabulary."""

    raw = _yaml_load(text, context="Consumer Request")
    data = _mapping(
        raw,
        context="Consumer Request",
        required={
            "schema_version", "commission_id", "work_item_id", "authority_source", "program", "task",
            "scope", "personas", "evidence", "max_autonomous_hops", "durable_artifacts", "guidance",
        },
        optional={CONTEXT_VIEW_KEY, MCP_REQUIRED_AVAILABILITY_KEY, REQUIRED_INPUTS_KEY},
    )
    if data["schema_version"] != 1:
        raise CommissionError("Consumer Request.schema_version must be 1")
    program = _program_ref(data["program"], context="Consumer Request.program")
    task_data = _mapping(
        data["task"], context="Consumer Request.task",
        required={"title", "body", "acceptance", "withheld_authority", "escalation_default"},
    )
    task = TaskBinding(**{key: _text(value, context=f"Consumer Request.task.{key}") for key, value in task_data.items()})
    if not isinstance(data["scope"], list) or not data["scope"]:
        raise CommissionError("Consumer Request.scope must be a non-empty list")
    scope = tuple(_path(value, context="Consumer Request.scope") for value in data["scope"])
    if len(set(scope)) != len(scope):
        raise CommissionError("Consumer Request.scope must not contain duplicates")
    required_personas = _REQUIRED_PERSONAS[(program.id, program.revision)]
    personas_data = _mapping(data["personas"], context="Consumer Request.personas", required=required_personas)
    personas = {role: _text(value, context=f"Consumer Request.personas.{role}") for role, value in personas_data.items()}
    hops = data["max_autonomous_hops"]
    if not isinstance(hops, int) or isinstance(hops, bool) or hops <= 0:
        raise CommissionError("Consumer Request.max_autonomous_hops must be a positive integer")
    artifacts_raw = data["durable_artifacts"]
    if not isinstance(artifacts_raw, dict) or any(not isinstance(key, str) for key in artifacts_raw):
        raise CommissionError("Consumer Request.durable_artifacts must be a string-keyed mapping")
    artifacts: dict[str, tuple[str, ...]] = {}
    for phase, values in artifacts_raw.items():
        if not isinstance(values, list) or not values:
            raise CommissionError(f"Consumer Request.durable_artifacts.{phase} must be a non-empty list")
        paths = tuple(_path(value, context=f"Consumer Request.durable_artifacts.{phase}") for value in values)
        if len(set(paths)) != len(paths):
            raise CommissionError(f"Consumer Request.durable_artifacts.{phase} contains duplicates")
        artifacts[phase] = paths
    required_artifacts = _REQUIRED_ARTIFACTS[(program.id, program.revision)]
    if set(artifacts) != required_artifacts:
        if not required_artifacts:
            raise CommissionError(f"{program.id}@{program.revision} contains forbidden durable-artifact mappings")
        raise CommissionError(
            f"{program.id}@{program.revision} requires exactly durable-artifact mappings: "
            + ", ".join(sorted(required_artifacts))
        )
    if any(not _within(path, scope) for paths in artifacts.values() for path in paths):
        raise CommissionError("Consumer Request durable-artifact paths must be contained in Consumer Request scope")
    return ConsumerRequest(
        schema_version=1,
        commission_id=_text(data["commission_id"], context="Consumer Request.commission_id"),
        work_item_id=_text(data["work_item_id"], context="Consumer Request.work_item_id"),
        authority_source=_text(data["authority_source"], context="Consumer Request.authority_source"),
        program=program,
        task=task,
        scope=scope,
        personas=personas,
        evidence=_evidence_sequence(data["evidence"], context="Consumer Request.evidence"),
        max_autonomous_hops=hops,
        durable_artifacts=artifacts,
        guidance=_guidance_ref(data["guidance"], context="Consumer Request.guidance"),
        raw_text=text,
        context_view=(
            _context_view(data[CONTEXT_VIEW_KEY], context=f"Consumer Request.{CONTEXT_VIEW_KEY}")
            if CONTEXT_VIEW_KEY in data else ()
        ),
        required_service_availability=(
            _required_service_availability(
                data[MCP_REQUIRED_AVAILABILITY_KEY],
                context=f"Consumer Request.{MCP_REQUIRED_AVAILABILITY_KEY}")
            if MCP_REQUIRED_AVAILABILITY_KEY in data else ()
        ),
        required_inputs=(
            _required_inputs(data[REQUIRED_INPUTS_KEY], context=f"Consumer Request.{REQUIRED_INPUTS_KEY}")
            if REQUIRED_INPUTS_KEY in data else ()
        ),
    )
