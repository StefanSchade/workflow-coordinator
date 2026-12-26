"""Bounded consumer repository configuration and execution resolution (BP2b).

``ConsumerConfig`` is the durable, per-repository half of a BP2b compile
input (governance target, scope ceiling, hop ceiling, and the repository's
default execution binding). ``resolve_execution`` combines the config and the
CLI execution flags against the executing phases of the chosen program,
producing one ``RunExecutionConfiguration`` with its own stable digest --
entirely outside the Commission's own immutable bytes, per C1.

Execution selection is **phase-only** (format 2). A model, adapter and
reasoning level are chosen for an *executing phase*; a workflow role never
selects an execution setting. Roles remain what they always were in the
authority model -- authorization, personas, reviewer independence, scope and
Finding authority -- and nothing here reads them. The retired format 1, whose
``default_execution`` was a map of roles, is refused by
``consumer_config_from_yaml`` with the migration diagnostic in
``CONSUMER_CONFIG_MIGRATION``; see ``docs/operator_manual/ch03_running``.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml

from ..api_access import (
    ACCESS_API_KEY,
    ACCESS_MODES,
    ACCESS_SUBSCRIPTION,
    ApiAccessError,
    check_access_selection,
    max_budget_usd_value,
)
from ..commissioning import CommissionError, _mapping, _path, _text, _yaml_load
from ..model import (
    GIT_READ_KEY,
    MCP_SERVICES_KEY,
    GitReadDeclaration,
    McpServiceDeclaration,
    RunExecutionConfiguration,
    WorkflowRole,
)
from ..pacing import INTERVAL_CONFIG_KEY, interval_refusal
from ..resource_plan import (
    DEVELOPMENT_ENVIRONMENT_KEY,
    DevelopmentEnvironment,
    DevelopmentEnvironmentError,
    development_environment_from_data,
)
from ..serialization import (
    ACCESS_BINDING_KEYS,
    ValidationError,
    execution_binding_value,
    git_read_declaration_from_data,
    mcp_services_from_data,
    mcp_services_to_data,
    run_execution_configuration_from_yaml,
)

_ADAPTERS = {"codex_cli", "claude_cli"}

# One Consumer Config format number is supported at a time, and an
# unsupported one is refused by name rather than silently reinterpreted
# (``wfc_consumer_config_compatibility_design_note``, recommendations 1 and
# 2). Format 1 is the retired role-keyed execution format: it is named
# separately so its refusal can state the actual migration instead of a bare
# "unsupported".
CONSUMER_CONFIG_SCHEMA_VERSION = 2
RETIRED_ROLE_KEYED_SCHEMA_VERSION = 1

CONSUMER_CONFIG_MIGRATION = (
    "execution selection is phase-only: set 'schema_version: 2', replace the role-keyed "
    "'default_execution' map with one role-free binding of adapter/model/reasoning (or an "
    "empty 'default_execution: {}'), and name every per-phase difference under "
    "'phase_execution.<phase>' using phase names the selected program actually executes "
    "(for robust@v1: implement, broad_review, correct, focused_review). Workflow roles "
    "stay authorization-only and no longer select a model, so '--execution-override' now "
    "takes PHASE.FIELD=VALUE and a Run-wide choice is '--execution-default FIELD=VALUE'."
)

EVIDENCE_RAW_CHOICES = ("local", "commit", "discard")
_DEFAULT_EVIDENCE_RAW = "local"

# The execution boundary is one optional Consumer Config key, validated to
# these two modes; it is never taken from a flag, an environment variable or
# a Commission (``tests/unit/test_boundary_is_config_only.py``). An absent key
# resolves to ``direct`` exactly as it always has -- the envelope bytes and
# digest do not change -- and ``BOUNDARY_SOURCE_*`` only records which of the
# two it was, for the ``wfc plan``/``wfc run`` display.
BOUNDARY_CHOICES = ("bubblewrap", "direct")
BOUNDARY_SOURCE_CONFIG = "config:boundary"
BOUNDARY_SOURCE_DEFAULT = "wfc:default"

# The managed block ``wfc init`` writes into a new Evidence repository's root
# ``.gitignore``. Content-style globs (``**`` suffix, not a trailing-slash
# directory match) so a per-Attempt ``commit``-mode archive can still
# re-include its own raw files with a nested ``!`` negation -- a
# directory-match pattern (``archive/**/run/``) would make Git refuse to
# traverse into ``run/`` at all, and no later rule could ever re-include a
# file beneath it.
EVIDENCE_GITIGNORE_MARKER_BEGIN = "# >>> wfc managed evidence raw-retention block (do not edit by hand) >>>"
EVIDENCE_GITIGNORE_MARKER_END = "# <<< wfc managed evidence raw-retention block <<<"
EVIDENCE_GITIGNORE_PATTERNS = ("archive/**/manifest.json", "archive/**/run/**", "archive/**/ops/**")


def evidence_gitignore_block() -> str:
    """The exact managed block text ``wfc init`` writes into a fresh Evidence repository."""

    lines = (EVIDENCE_GITIGNORE_MARKER_BEGIN, *EVIDENCE_GITIGNORE_PATTERNS, EVIDENCE_GITIGNORE_MARKER_END)
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class EvidenceConfigValue:
    """The parsed, optional ``evidence`` block of a Consumer Config.

    ``repository`` is ``None`` when the author omitted the key (the default
    location applies); when present it is stored exactly as authored --
    resolution against the payload repository root happens in
    ``resolve_evidence``, never here.
    """

    repository: str | None
    raw: str


@dataclass(frozen=True)
class EvidenceSettings:
    """The resolved Evidence destination and raw-retention mode for one repository."""

    path: Path
    raw: str


@dataclass(frozen=True)
class ConsumerConfig:
    schema_version: int
    repository_name: str
    governance_dir: str
    work_item_scope_ceiling: tuple[str, ...]
    max_autonomous_hops: int
    # One role-free, Run-wide default binding, as a field map that may be
    # partial or empty (``wfc init`` writes it empty): only the *effective*
    # per-phase binding has to be complete. Nothing keys this by role.
    default_execution: Mapping[str, str]
    raw_text: str
    evidence: EvidenceConfigValue | None = None
    phase_execution: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    boundary: str = "direct"
    # Which of ``BOUNDARY_SOURCE_*`` stated ``boundary``: the Config's own key
    # or the absent-key default. Carried only so ``wfc plan``/``wfc run`` can
    # say so; it is never part of the execution envelope text or digest.
    boundary_source: str = BOUNDARY_SOURCE_DEFAULT
    hop_timeout_seconds: float | None = None
    # Optional pacing interval (FTR-WFC-DETERMINISTIC-PACING, C1): the minimum
    # time from the start of one dispatch to the start of the next, a cadence
    # and not a budget. ``None`` means no pacing. Like ``hop_timeout_seconds``
    # it is a Run-wide operating number that authorizes nothing, so it is never
    # part of the execution envelope text or digest (D6).
    min_dispatch_interval_seconds: float | None = None
    # Optional, one-line declaration of this repository's own Run-checkout
    # preparation hook (FTR-WFC-RUN-CHECKOUT-PREPARATION, D4 Option A): a
    # repository-relative path to an executable committed in the repository.
    # Only ``wfc prepare-checkout`` reads it, and only from the *committed*
    # config at the base ref; nothing in authorization, launch, admission or
    # archiving sees this key.
    checkout_preparation_hook: str | None = None
    # Optional consumer-declared development resources (FTR-WFC-CONTROLLED-
    # DEVELOPMENT-EXECUTION, S6): one key in format 2, strictly parsed by
    # ``resource_plan.development_environment_from_data`` and pinned in the
    # execution envelope only when present (D2).
    development_environment: DevelopmentEnvironment | None = None
    # Optional Git read declaration (FTR-WFC-GIT-READ-MCP-SIDECAR S3, MD-4):
    # maintainer authority through the committed config, no per-Commission
    # switch; pinned in the execution envelope only when present.
    git_read: GitReadDeclaration | None = None
    # Optional declaration of external MCP services (GM-S4a of
    # FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION): the operator's
    # facts per service -- address, transport, tool allow-list, authorized
    # phases, per-call time, the credential by reference and whether
    # arguments may be logged -- strictly parsed by
    # ``serialization.mcp_services_from_data`` and pinned in the execution
    # envelope only when present. Empty without the key.
    mcp_services: tuple[McpServiceDeclaration, ...] = ()


@dataclass(frozen=True)
class ExecutionEnvelope:
    """An execution binding set with an identity independent of the Commission."""

    configuration: RunExecutionConfiguration
    text: str
    digest: str
    # Which precedence layer decided each effective field, per phase, so
    # ``wfc plan`` and ``wfc run`` can show it: no binding is ever presented
    # without the source that chose it. Never part of ``text``, so it cannot
    # move ``digest``.
    sources: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # Which of ``BOUNDARY_SOURCE_*`` stated the Run-wide boundary mode, for
    # the same display; ``None`` for an envelope read back from pinned bytes,
    # which record the mode but not where it was stated. Never part of
    # ``text``, so it cannot move ``digest``.
    boundary_source: str | None = None


def _single_line_value(value: Any, *, context: str) -> str:
    text = _text(value, context=context)
    if text.splitlines() != [text]:
        raise CommissionError(f"{context} must be a single-line value")
    return text


def _hop_timeout_seconds(value: Any, *, context: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise CommissionError(f"{context} must be a positive, finite number of seconds")
    return float(value)


def _min_dispatch_interval_seconds(value: Any, *, context: str) -> float:
    """The pacing interval, or a refusal that names why it is inadmissible (DP-7)."""

    problem = interval_refusal(value)
    if problem is not None:
        raise CommissionError(f"{context}: {problem}")
    return float(value)


def _evidence_config_value(value: Any, *, context: str) -> EvidenceConfigValue:
    data = _mapping(value, context=context, required=set(), optional={"repository", "raw"})
    repository = None
    if "repository" in data:
        repository = _single_line_value(data["repository"], context=f"{context}.repository")
    raw = _DEFAULT_EVIDENCE_RAW
    if "raw" in data:
        raw_value = data["raw"]
        if raw_value not in EVIDENCE_RAW_CHOICES:
            raise CommissionError(
                f"{context}.raw must be one of: {', '.join(EVIDENCE_RAW_CHOICES)}"
            )
        raw = raw_value
    return EvidenceConfigValue(repository=repository, raw=raw)


_EXECUTION_FIELD_ORDER = ("adapter", "model", "reasoning")
# The access fields (S2 of FTR-WFC-ANTHROPIC-API-ADAPTER) travel through the
# same layers, field by field, but are optional: ``access`` defaults to
# ``subscription`` (source ``wfc:default``), and ``max_budget_usd`` is
# required for, and only for, an ``api_key`` phase.
_ACCESS_FIELD_ORDER = ACCESS_BINDING_KEYS
_EXECUTION_FIELDS = set(_EXECUTION_FIELD_ORDER)
_ALL_EXECUTION_FIELDS = _EXECUTION_FIELDS | set(_ACCESS_FIELD_ORDER)
_FIELD_NAMES_TEXT = "adapter/model/reasoning/access/max_budget_usd"

# The four precedence layers, lowest first. Phase-specific beats Run-wide;
# within each, the CLI beats the committed config. One rule, no interaction
# with workflow roles, and nothing silently beats a more specific statement.
LAYER_CONFIG_DEFAULT = "config:default_execution"
LAYER_CLI_DEFAULT = "cli:--execution-default"
LAYER_CONFIG_PHASE = "config:phase_execution"
LAYER_CLI_PHASE = "cli:--execution-override"
EXECUTION_PRECEDENCE = (LAYER_CONFIG_DEFAULT, LAYER_CLI_DEFAULT, LAYER_CONFIG_PHASE, LAYER_CLI_PHASE)


def execution_overrides_from_flags(values: list[str]) -> dict[str, dict[str, str]]:
    """Parse the phase override flags shared by preview and authorization.

    The key is an executing *phase*, never a workflow role: a role grants
    authority and selects nothing here. The value is carried verbatim and
    validated once, in ``resolve_execution``, so preview and authorization
    cannot disagree about it.
    """

    overrides: dict[str, dict[str, str]] = {}
    for item in values:
        dotted_key, equals, value = item.partition("=")
        if not equals:
            raise CommissionError(f"--execution-override must be PHASE.FIELD=VALUE, got: {item}")
        phase, _, field_name = dotted_key.partition(".")
        if not phase or field_name not in _ALL_EXECUTION_FIELDS:
            raise CommissionError(
                f"--execution-override must be PHASE.FIELD=VALUE with FIELD one of "
                f"{_FIELD_NAMES_TEXT}, got: {item}"
            )
        overrides.setdefault(phase, {})[field_name] = value
    return overrides


def execution_defaults_from_flags(values: list[str]) -> dict[str, str]:
    """Parse the Run-wide ``--execution-default FIELD=VALUE`` flags.

    One Run-wide choice for every executing phase, so a whole Commission can
    be launched on one model without naming each phase, and without any role
    standing in for "all of them".
    """

    defaults: dict[str, str] = {}
    for item in values:
        field_name, equals, value = item.partition("=")
        if not equals or field_name not in _ALL_EXECUTION_FIELDS:
            raise CommissionError(
                f"--execution-default must be FIELD=VALUE with FIELD one of "
                f"{_FIELD_NAMES_TEXT}, got: {item}"
            )
        defaults[field_name] = value
    return defaults


def _execution_fields(value: Any, *, context: str, partial: bool) -> dict[str, str]:
    data = _mapping(
        value, context=context,
        required=set() if partial else _EXECUTION_FIELDS, optional=_ALL_EXECUTION_FIELDS,
    )
    fields = {}
    for key, value in sorted(data.items()):
        try:
            if key == "max_budget_usd":
                # A quoted cap keeps its exact spelling; a YAML number is
                # admitted as its shortest decimal text (``api_access``).
                selected = max_budget_usd_value(value, context=f"{context}.{key}")
            else:
                selected = execution_binding_value(value, context=f"{context}.{key}")
        except (ValidationError, ApiAccessError) as error:
            raise CommissionError(str(error)) from error
        if key == "adapter" and selected not in _ADAPTERS:
            raise CommissionError(f"{context}.adapter must be one of: {', '.join(sorted(_ADAPTERS))}")
        if key == "access" and selected not in ACCESS_MODES:
            raise CommissionError(f"{context}.access must be one of: {', '.join(ACCESS_MODES)}")
        fields[key] = selected
    return fields


def _check_schema_version(value: Any) -> None:
    """Refuse an unsupported format by name, and format 1 with its migration.

    A legacy, role-keyed Consumer Config is refused here -- loudly, before
    anything else in the file is interpreted -- rather than reinterpreted
    under phase-only rules: its ``default_execution`` means something this
    Runtime no longer implements, and guessing a phase for a role would be
    exactly the silent alteration of a human-authorized binding that the
    authority model forbids.
    """

    # Numeric equality, so ``1.0`` is format 1 and earns the migration text
    # rather than a bare "unsupported": the operator's mistake is the format,
    # not the spelling. ``bool`` is excluded first -- YAML ``true`` equals 1
    # in Python, and calling it "the retired role-keyed format" would name a
    # migration the author never attempted.
    if not isinstance(value, bool):
        if value == CONSUMER_CONFIG_SCHEMA_VERSION:
            return
        if value == RETIRED_ROLE_KEYED_SCHEMA_VERSION:
            raise CommissionError(
                f"Consumer Config.schema_version {RETIRED_ROLE_KEYED_SCHEMA_VERSION} is the retired "
                f"role-keyed execution format; this Runtime supports format "
                f"{CONSUMER_CONFIG_SCHEMA_VERSION} only. Migrate the committed config: "
                + CONSUMER_CONFIG_MIGRATION
            )
    raise CommissionError(
        f"Consumer Config.schema_version has an unsupported format: {value!r}; this Runtime "
        f"supports format {CONSUMER_CONFIG_SCHEMA_VERSION} only"
    )


def _refuse_role_keyed_default_execution(raw: Mapping[Any, Any]) -> None:
    """Name the retired shape when a format-2 config still keys by role.

    The generic "forbidden field" refusal would be true but unhelpful for the
    one mistake a migration actually makes: bumping ``schema_version`` while
    leaving the role map in place.
    """

    nested = sorted(str(key) for key, value in raw.items() if isinstance(value, dict))
    if not nested:
        return
    roles = [name for name in nested if name in {role.value for role in WorkflowRole}]
    detail = (
        f"role-keyed entries: {', '.join(roles)}" if roles else f"nested entries: {', '.join(nested)}"
    )
    raise CommissionError(
        "Consumer Config.default_execution must be one role-free binding of "
        f"adapter/model/reasoning, not a map of bindings ({detail}). "
        + CONSUMER_CONFIG_MIGRATION
    )


def consumer_config_from_yaml(text: str) -> ConsumerConfig:
    """Parse the deliberately small per-repository consumer-config vocabulary."""

    raw = _yaml_load(text, context="Consumer Config")
    data = _mapping(
        raw,
        context="Consumer Config",
        required={
            "schema_version", "repository_name", "governance_dir", "work_item_scope_ceiling",
            "max_autonomous_hops", "default_execution",
        },
        optional={
            "evidence", "phase_execution", "boundary", "hop_timeout_seconds",
            INTERVAL_CONFIG_KEY,
            "checkout_preparation_hook", DEVELOPMENT_ENVIRONMENT_KEY, GIT_READ_KEY,
            MCP_SERVICES_KEY,
        },
    )
    _check_schema_version(data["schema_version"])
    boundary = data.get("boundary", "direct")
    boundary_source = BOUNDARY_SOURCE_CONFIG if "boundary" in data else BOUNDARY_SOURCE_DEFAULT
    if boundary not in {"direct", "bubblewrap"}:
        raise CommissionError("Consumer Config.boundary must be direct or bubblewrap")
    governance_dir = _path(data["governance_dir"], context="Consumer Config.governance_dir")
    if not isinstance(data["work_item_scope_ceiling"], list) or not data["work_item_scope_ceiling"]:
        raise CommissionError("Consumer Config.work_item_scope_ceiling must be a non-empty list")
    ceiling = tuple(_path(value, context="Consumer Config.work_item_scope_ceiling") for value in data["work_item_scope_ceiling"])
    if len(set(ceiling)) != len(ceiling):
        raise CommissionError("Consumer Config.work_item_scope_ceiling must not contain duplicates")
    hops = data["max_autonomous_hops"]
    if not isinstance(hops, int) or isinstance(hops, bool) or hops <= 0:
        raise CommissionError("Consumer Config.max_autonomous_hops must be a positive integer")
    default_execution_raw = data["default_execution"]
    if not isinstance(default_execution_raw, dict):
        raise CommissionError("Consumer Config.default_execution must be a mapping")
    _refuse_role_keyed_default_execution(default_execution_raw)
    # Partial (and legitimately empty, as ``wfc init`` writes it): only the
    # effective per-phase binding has to be complete.
    default_execution = _execution_fields(
        default_execution_raw, context="Consumer Config.default_execution", partial=True,
    )
    phase_execution_raw = data.get("phase_execution", {})
    if not isinstance(phase_execution_raw, dict) or not all(isinstance(key, str) for key in phase_execution_raw):
        raise CommissionError("Consumer Config.phase_execution must be a mapping with string keys")
    phase_execution: dict[str, dict[str, str]] = {}
    for key, binding_value in sorted(phase_execution_raw.items()):
        phase = _single_line_value(key, context="Consumer Config.phase_execution phase key")
        context = f"Consumer Config.phase_execution.{phase}"
        fields = _execution_fields(binding_value, context=context, partial=True)
        if not fields:
            raise CommissionError(f"{context} must specify at least one field")
        phase_execution[phase] = fields
    evidence = None
    if "evidence" in data:
        evidence = _evidence_config_value(data["evidence"], context="Consumer Config.evidence")
    hop_timeout_seconds = None
    if "hop_timeout_seconds" in data:
        hop_timeout_seconds = _hop_timeout_seconds(
            data["hop_timeout_seconds"], context="Consumer Config.hop_timeout_seconds"
        )
    min_dispatch_interval_seconds = None
    if INTERVAL_CONFIG_KEY in data:
        min_dispatch_interval_seconds = _min_dispatch_interval_seconds(
            data[INTERVAL_CONFIG_KEY], context=f"Consumer Config.{INTERVAL_CONFIG_KEY}"
        )
    checkout_preparation_hook = None
    if "checkout_preparation_hook" in data:
        checkout_preparation_hook = _path(
            data["checkout_preparation_hook"], context="Consumer Config.checkout_preparation_hook",
        )
    development_environment = None
    if DEVELOPMENT_ENVIRONMENT_KEY in data:
        try:
            development_environment = development_environment_from_data(
                data[DEVELOPMENT_ENVIRONMENT_KEY], context=f"Consumer Config.{DEVELOPMENT_ENVIRONMENT_KEY}",
            )
        except DevelopmentEnvironmentError as error:
            raise CommissionError(str(error)) from error
    git_read = None
    if GIT_READ_KEY in data:
        try:
            git_read = git_read_declaration_from_data(data[GIT_READ_KEY], context=f"Consumer Config.{GIT_READ_KEY}")
        except ValidationError as error:
            raise CommissionError(str(error)) from error
    mcp_services: tuple[McpServiceDeclaration, ...] = ()
    if MCP_SERVICES_KEY in data:
        try:
            mcp_services = mcp_services_from_data(
                data[MCP_SERVICES_KEY], context=f"Consumer Config.{MCP_SERVICES_KEY}")
        except ValidationError as error:
            raise CommissionError(str(error)) from error
    return ConsumerConfig(
        schema_version=CONSUMER_CONFIG_SCHEMA_VERSION,
        repository_name=_text(data["repository_name"], context="Consumer Config.repository_name"),
        governance_dir=governance_dir,
        work_item_scope_ceiling=ceiling,
        max_autonomous_hops=hops,
        default_execution=default_execution,
        raw_text=text,
        evidence=evidence,
        phase_execution=phase_execution,
        boundary=boundary,
        boundary_source=boundary_source,
        hop_timeout_seconds=hop_timeout_seconds,
        min_dispatch_interval_seconds=min_dispatch_interval_seconds,
        checkout_preparation_hook=checkout_preparation_hook,
        development_environment=development_environment,
        git_read=git_read,
        mcp_services=mcp_services,
    )


def _unknown_phase_refusal(what: str, unknown: list[str], phases: tuple[str, ...]) -> CommissionError:
    """One refusal text for every key that is not an executing phase.

    When the unknown key happens to be a workflow role, say so: that is the
    one mistake a reader of the retired format makes, and the fix is a phase
    name, never a reinterpretation of the role.
    """

    roles = [name for name in unknown if name in {role.value for role in WorkflowRole}]
    hint = (
        f" ({', '.join(roles)} names a workflow role, not a phase: roles carry authorization only "
        f"and select no execution setting)"
        if roles else ""
    )
    return CommissionError(
        f"{what} unknown or nonexecuting phases in the selected program: "
        f"{', '.join(unknown)}{hint}; executing phases are: {', '.join(sorted(phases))}"
    )


def resolve_execution(
    config: ConsumerConfig,
    overrides: Mapping[str, Mapping[str, str]],
    executing_phases: Iterable[str],
    *,
    defaults: Mapping[str, str] | None = None,
) -> ExecutionEnvelope:
    """Resolve one complete binding per executing phase, by phase alone.

    Precedence, field by field and lowest first: the config's role-free
    ``default_execution``, then ``--execution-default FIELD=VALUE``, then the
    config's ``phase_execution.<phase>``, then ``--execution-override
    PHASE.FIELD=VALUE``. Phase-specific beats Run-wide; within each, the CLI
    beats the committed config. ``executing_phases`` names every phase
    reachable from the Commission's entry phase (a mapping is accepted and
    only its keys are read: this resolver never sees a workflow role).

    Fail-closed throughout: a key that is not an executing phase, an
    incomplete effective binding, an invalid value and a mixed-adapter result
    are each refused, never defaulted.

    A ``development_environment`` declaration enters the envelope only when
    present, after ``boundary``, in its normalized form (S6, D2); its
    ``phases`` must name executing phases. Without it the envelope text, and
    so its digest, is exactly what it was before S6.

    A ``git_read`` declaration (FTR-WFC-GIT-READ-MCP-SIDECAR S3) follows the
    same rule after ``development_environment``: pinned in its normalized
    form only when present, its ``phases`` naming executing phases. Whether
    it is active for a phase is the envelope's own rule
    (``RunExecutionConfiguration.git_read_active``).

    An ``mcp_services`` declaration (GM-S4a) follows after ``git_read``,
    again pinned in its normalized form only when present and with each
    service's ``phases`` naming executing phases. Nothing of it is started,
    registered or dispatched here or anywhere else in this slice: it is a
    pinned declaration and a plan display.

    ``access`` and ``max_budget_usd`` (S2 of FTR-WFC-ANTHROPIC-API-ADAPTER)
    follow the same layers; ``access`` unnamed by every layer is
    ``subscription``, absent from ``sources`` and shown with the source
    ``wfc:default``. Both enter the
    envelope only for an ``api_key`` phase, and the selection rules of
    ``api_access.check_access_selection`` are refusals here.
    """

    phases = tuple(dict.fromkeys(executing_phases))
    if not phases:
        raise CommissionError("execution resolution needs at least one executing phase")
    cli_defaults = _execution_fields(
        dict(defaults or {}), context="execution default", partial=True,
    )
    unknown_overrides = sorted(set(overrides) - set(phases))
    if unknown_overrides:
        raise _unknown_phase_refusal("execution overrides name", unknown_overrides, phases)
    unknown_phases = sorted(set(config.phase_execution) - set(phases))
    if unknown_phases:
        raise _unknown_phase_refusal("phase_execution names", unknown_phases, phases)
    development = config.development_environment
    if development is not None and development.phases is not None:
        unknown_development = sorted(set(development.phases) - set(phases))
        if unknown_development:
            raise _unknown_phase_refusal(
                f"{DEVELOPMENT_ENVIRONMENT_KEY}.phases names", unknown_development, phases)
    git_read = config.git_read
    if git_read is not None and git_read.phases is not None:
        unknown_git_read = sorted(set(git_read.phases) - set(phases))
        if unknown_git_read:
            raise _unknown_phase_refusal(f"{GIT_READ_KEY}.phases names", unknown_git_read, phases)
    for service in config.mcp_services:
        if service.phases is None:
            continue
        unknown_service_phases = sorted(set(service.phases) - set(phases))
        if unknown_service_phases:
            raise _unknown_phase_refusal(
                f"{MCP_SERVICES_KEY}.{service.name}.phases names", unknown_service_phases, phases)

    bindings: dict[str, dict[str, str]] = {}
    sources: dict[str, dict[str, str]] = {}
    for phase in sorted(phases):
        # ``EXECUTION_PRECEDENCE`` is the single declared order; applying the
        # layers by iterating it means the documented rule and the code
        # cannot drift apart.
        stated = {
            LAYER_CONFIG_DEFAULT: dict(config.default_execution),
            LAYER_CLI_DEFAULT: cli_defaults,
            LAYER_CONFIG_PHASE: dict(config.phase_execution.get(phase, {})),
            LAYER_CLI_PHASE: _execution_fields(
                dict(overrides.get(phase, {})),
                context=f"execution override for phase {phase}", partial=True,
            ),
        }
        fields: dict[str, str] = {}
        source: dict[str, str] = {}
        for layer in EXECUTION_PRECEDENCE:
            for field_name, value in stated[layer].items():
                fields[field_name] = value
                source[field_name] = layer
        missing = sorted(_EXECUTION_FIELDS - fields.keys())
        if missing:
            raise CommissionError(
                f"execution binding for phase {phase} is missing: " + ", ".join(missing)
                + " -- supply them in default_execution, phase_execution."
                + f"{phase}, --execution-default or --execution-override {phase}.FIELD=VALUE"
            )
        # Unnamed by every layer: subscription. ``sources`` keeps naming only
        # the layers that decided a field; the display shows this default as
        # ``wfc:default`` (``plan.render_effective_execution_lines``).
        fields.setdefault("access", ACCESS_SUBSCRIPTION)
        try:
            check_access_selection(
                adapter=fields["adapter"], access=fields["access"],
                max_budget_usd=fields.get("max_budget_usd"), context=f"execution binding for phase {phase}",
            )
        except ApiAccessError as error:
            raise CommissionError(str(error)) from error
        bindings[phase] = {name: fields[name] for name in _EXECUTION_FIELD_ORDER}
        sources[phase] = {name: source[name] for name in _EXECUTION_FIELD_ORDER}
        if "access" in source:
            sources[phase]["access"] = source["access"]
        if fields["access"] == ACCESS_API_KEY:
            # Pinned per phase only for an API-billed phase: an envelope
            # whose phases are all subscription keeps today's exact bytes.
            for name in _ACCESS_FIELD_ORDER:
                bindings[phase][name] = fields[name]
                sources[phase][name] = source[name]
    if len({binding["adapter"] for binding in bindings.values()}) != 1:
        raise CommissionError("mixed execution adapters are incompatible with the single scalar executable")
    envelope: dict[str, object] = {"schema_version": 2, "phase_bindings": bindings}
    if config.boundary != "direct":
        envelope["boundary"] = config.boundary
    if development is not None:
        envelope[DEVELOPMENT_ENVIRONMENT_KEY] = development.to_data()
    if git_read is not None:
        envelope[GIT_READ_KEY] = git_read.to_data()
    if config.mcp_services:
        envelope[MCP_SERVICES_KEY] = mcp_services_to_data(config.mcp_services)
    text = yaml.safe_dump(envelope, sort_keys=False, allow_unicode=True)
    configuration = run_execution_configuration_from_yaml(text)
    return ExecutionEnvelope(
        configuration=configuration, text=text, digest=configuration.sha256, sources=sources,
        boundary_source=config.boundary_source,
    )


def resolve_evidence(
    config: ConsumerConfig,
    repository_root: Path | str,
    environ: Mapping[str, str] | None = None,
) -> EvidenceSettings:
    """Resolve the Evidence destination and raw-retention mode for ``config``.

    Absent an ``evidence`` block, the default applies: raw retention
    ``local`` and a repository at ``<data home>/wfc/evidence/<repository_name>``,
    where data home is ``$XDG_DATA_HOME`` falling back to ``~/.local/share``.
    An explicit ``repository`` is resolved against ``repository_root`` when
    relative (including one that escapes it with ``..``, as self-development
    does); an absolute ``repository`` is used as given.
    """

    env = os.environ if environ is None else environ
    repository_root = Path(repository_root)
    evidence = config.evidence
    raw = evidence.raw if evidence is not None else _DEFAULT_EVIDENCE_RAW
    repository_setting = evidence.repository if evidence is not None else None

    if repository_setting is not None:
        candidate = Path(repository_setting)
        path = candidate if candidate.is_absolute() else Path(os.path.normpath(repository_root / candidate))
    else:
        data_home = env.get("XDG_DATA_HOME")
        if data_home:
            base = Path(data_home)
        else:
            home = env.get("HOME")
            if not home:
                raise CommissionError("cannot resolve the default Evidence location: HOME is not set")
            base = Path(home) / ".local" / "share"
        path = base / "wfc" / "evidence" / config.repository_name
    return EvidenceSettings(path=path, raw=raw)
