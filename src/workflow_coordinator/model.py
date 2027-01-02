"""Immutable records, closed vocabularies and pure helpers of the coordinator.

Beside the Run, Hop, Finding, profile, result and reduction records the
reducer reads, this module holds vocabulary the reducer does not read: the
execution configuration with its sidecar, service and context-view
declarations, dispatch markers, execution-evidence documents and staged
qualification attempts, and usage records.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType
from typing import TYPE_CHECKING, Mapping

if TYPE_CHECKING:
    from .resource_plan import DevelopmentEnvironment


# Reserved workflow-effect action tokens.  ``authorized_actions`` /
# ``RepositoryPolicy.actions`` are an open descriptive capability vocabulary;
# only these two tokens carry normative Coordinator meaning (see FTR
# section 11.4.7).  They name *workflow effects*, never shell commands exposed to
# the agent:
#
# * ``EDIT_ACTION`` -- the semantic worker may mutate authorized worktree content.
# * ``COMMIT_ACTION`` -- a successful invocation may return a CommitIntent that the
#   trusted Coordinator materializes as one bounded ordinary local Git commit.
#
# ``COMMIT_ACTION`` never grants the agent authority to run ``git add`` /
# ``git commit`` or any other Git command; the agent remains forbidden from
# mutating Git metadata and the sandbox is unchanged.
EDIT_ACTION = "edit"
COMMIT_ACTION = "commit"
COORDINATOR_HARD_MAX_AUTONOMOUS_HOPS = 64
COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS = 1500


class CoordinatorValue(str, Enum):
    """String enum whose values serialize without a custom JSON protocol."""


class DurableArtifact(CoordinatorValue):
    REQUIRED = "required"
    OPTIONAL = "optional"
    NONE = "none"


class ReviewAuthority(CoordinatorValue):
    ADVISORY = "advisory"
    GATE = "gate"


class EvidenceInconclusive(CoordinatorValue):
    """What a phase declares for an evidence verdict that is no answer at all.

    R-3 (plan 5.1/5.5). ``STOP`` is the behaviour of every profile compiled
    before this key existed and stays the default: an inconclusive verdict
    (a timeout, a signal, a command that could not start) is reduced through
    the unchanged ``required_evidence_error`` mechanical stop. ``RECONCILE``
    declares instead that such a Hop *waits*: it is charged, left unreduced,
    and the Run stops ``reconcile_required`` with reason
    ``hop_completion_pending`` until a human runs ``wfc resume``.

    It is a *disposition*, never a diagnosis: nothing here decides why the
    evidence did not answer, and no route follows from it.
    """

    STOP = "stop"
    RECONCILE = "reconcile"


class FindingState(CoordinatorValue):
    OPEN = "open"
    RESOLVED = "resolved"
    RESIDUAL = "residual"
    SUPERSEDED = "superseded"


class FindingAuthority(CoordinatorValue):
    AGENT = "agent"
    SUPERVISOR = "supervisor"
    GATE = "gate"
    HUMAN = "human"


class ConvergenceRole(CoordinatorValue):
    """Closed profile-v3 phase role vocabulary."""

    NONE = "none"
    CORRECTOR = "corrector"
    EVALUATOR = "evaluator"
    DIAGNOSIS = "diagnosis"
    REFRAME = "reframe"
    STRATEGY_GATE = "strategy_gate"


class ConvergenceProtocol(CoordinatorValue):
    REPEATED_COUNTEREXAMPLE_V1 = "repeated_counterexample_v1"


class CorrectionObligationOwner(CoordinatorValue):
    GATE = "gate"
    HUMAN = "human"


class CoverageDisposition(CoordinatorValue):
    ADDRESSED = "addressed"
    BLOCKED = "blocked"
    ESCALATION = "escalation"


class ConvergenceAssessmentResult(CoordinatorValue):
    CLOSED = "closed"
    CARRIED_NEW_COUNTEREXAMPLE = "carried_new_counterexample"
    CARRIED_UNMET = "carried_unmet"
    RESIDUALIZED = "residualized"
    SUPERSEDED = "superseded"


class DiagnosisClassification(CoordinatorValue):
    REQUIREMENT_AMBIGUITY = "requirement_ambiguity"
    PROBLEM_SOLUTION_MODEL_MISMATCH = "problem_solution_model_mismatch"
    DECOMPOSITION_MISMATCH = "decomposition_mismatch"
    EVIDENCE_GAP = "evidence_gap"
    CAPABILITY_GAP = "capability_gap"
    AUTHORITY_SCOPE_GAP = "authority_scope_gap"
    REGRESSION_CHAIN = "regression_chain"
    UNKNOWN = "unknown"


class StrategyRevisionKind(CoordinatorValue):
    CLARIFY_REQUIREMENT_INTERPRETATION = "clarify_requirement_interpretation"
    CHANGE_PROBLEM_SOLUTION_MODEL = "change_problem_solution_model"
    REDECOMPOSE_WORK = "redecompose_work"
    CHANGE_EVIDENCE_STRATEGY = "change_evidence_strategy"
    USE_AUTHORIZED_CAPABILITY = "use_authorized_capability"
    ADDRESS_REGRESSION_CHAIN = "address_regression_chain"
    OTHER = "other"


class StrategyAssessmentResult(CoordinatorValue):
    ACCEPTED = "accepted"
    CHANGES_REQUIRED = "changes_required"


class RouteEffect(CoordinatorValue):
    GOTO = "goto"
    COMPLETE = "complete"
    AWAIT_HUMAN = "await_human"
    SUSPEND_FOR_PREREQUISITE = "suspend_for_prerequisite"
    STOP = "stop"


class RunStatus(CoordinatorValue):
    READY = "ready"
    RUNNING = "running"
    AWAITING_SUPERVISOR = "awaiting_supervisor"
    AWAITING_HUMAN = "awaiting_human"
    AWAITING_HUMAN_BUDGET = "awaiting_human_budget"
    SUSPENDED = "suspended"
    RECONCILE_REQUIRED = "reconcile_required"
    COMPLETED = "completed"
    STOPPED = "stopped"


class Outcome(CoordinatorValue):
    COMPLETED = "completed"
    CHANGES_REQUIRED = "changes_required"
    BLOCKED = "blocked"
    FAILED = "failed"


class WorkStatus(CoordinatorValue):
    COMPLETED = "completed"
    BLOCKED = "blocked"


class ReviewDisposition(CoordinatorValue):
    ACCEPT = "accept"
    CHANGES_REQUIRED = "changes_required"


class WorkflowRole(CoordinatorValue):
    """Closed phase-function vocabulary; role names grant no authority."""

    WORKER = "worker"
    INDEPENDENT_REVIEWER = "independent_reviewer"


class ResultContractKind(CoordinatorValue):
    """Provider-neutral identity for a projected semantic result contract."""

    GENERIC_ROUTING_RESULT = "generic-routing-result"
    WORK_RESULT = "work-result"
    REVIEW_VERDICT = "review-verdict"


@dataclass(frozen=True)
class ExecutionBinding:
    """One explicit, authority-neutral production execution choice.

    ``access`` selects the provider's billing path (S2 of
    FTR-WFC-ANTHROPIC-API-ADAPTER): ``subscription`` (today's behaviour) or
    ``api_key``, which carries the per-invocation cap ``max_budget_usd`` as
    the exact decimal text given (``api_access``)."""

    adapter: str
    model: str
    reasoning: str
    access: str = "subscription"
    max_budget_usd: str | None = None


GIT_READ_KEY = "git_read"


@dataclass(frozen=True)
class GitReadDeclaration:
    """The normalized ``git_read`` declaration of a Consumer Config
    (FTR-WFC-GIT-READ-MCP-SIDECAR S3, MD-4): ``phases`` is ``None`` when every
    executing phase declares the capability, else the restricting names in
    sorted order. It holds nothing else -- the tools and limits are fixed in
    code (MD-8, MD-13). Parsed by ``serialization.git_read_declaration_from_data``."""

    phases: tuple[str, ...] | None = None

    def applies_to(self, phase: str) -> bool:
        return self.phases is None or phase in self.phases

    def to_data(self) -> dict[str, object]:
        """The normalized mapping the execution envelope pins: ``{}`` for
        every phase, else ``{"phases": [...]}``."""
        return {} if self.phases is None else {"phases": list(self.phases)}


# Generic external MCP services (slice GM-S4a of
# FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION): the *declaration* half.
# The operator's Consumer Config key, pinned in the execution envelope, and
# the Commission's required availability per phase. Nothing here starts,
# registers or dispatches anything: the bridge core (``mcp_bridge``, GM-S3)
# stays unreachable, and the dispatch half is GM-S4b.
MCP_SERVICES_KEY = "mcp_services"

# The Commission's key, in the Consumer Request and in the compiled profile.
# Named for what it means -- "do not start this phase's Hop without the
# service" -- so that neither an operator nor a Commission author reads it as
# an obligation to call (GM-R15; the design's declaration section).
MCP_REQUIRED_AVAILABILITY_KEY = "required_service_availability"

# GM-Q-5, decided 2026-12-17: the credential reference is one launch-shell
# variable name under this single reserved prefix, and nothing else. The
# prefix is reserved in the code-owned table (``resource_plan``
# ``RESERVED_ENVIRONMENT_NAMES``, ``WFC_MCP_*``), so no consumer declaration
# and no operator extra-name list can pass such a variable into a provider
# environment. Only the *name* is ever declared, pinned, shown or recorded:
# the path it holds, the file and the token are the host's (MS-1, MS-2).
MCP_CREDENTIAL_PREFIX = "WFC_MCP_"

# The service names WFC keeps for itself, as fixed names and one family, in
# the style of the reserved environment-name table. A declared service is
# exposed to a model as ``mcp__<service name>__<tool>``, beside WFC's own
# servers ``wfc_git`` (``git_read_server.SERVER_NAME``) and ``wfc_retrieval``
# (``retrieval_server.SERVER_NAME``); the two are listed by name before their
# family so a refusal can say which server a declaration collides with, and
# the family keeps every later WFC-owned server out of a consumer's reach.
# The names are spelled here rather than imported: ``model`` must not pull in
# a sidecar process module. ``tests/unit/test_mcp_service_declaration.py``
# pins them against the servers' own constants.
RESERVED_SERVICE_NAMES: tuple[str, ...] = ("wfc", "wfc_git", "wfc_retrieval", "wfc_*")

# Per-call time: the default and the hard maximum of contract SC-22. The
# bridge core enforces whatever maximum it is given and left the figure to
# this, the declaration slice (CQ-6; the GM-S3 design note's handover). It is
# confirmed here as the proposed 120 s, equal to ``mcp_bridge.LIMITS``'
# figures, which a test pins against each other -- production code here never
# imports the inert bridge.
MCP_CALL_TIMEOUT_DEFAULT_SECONDS = 30.0
MCP_CALL_TIMEOUT_MAXIMUM_SECONDS = 120.0

# Bounds of the declaration itself, defined once here as the capability's
# other limits are (``git_read.LIMITS``, ``CONTEXT_VIEW_LIMITS``) and with no
# configuration interface: a change is a code change with its tests. The tool
# bound is the bridge's own surface bound (SC-23) -- an allow-list longer than
# the surface a service may list could never be satisfied.
MCP_SERVICES_LIMIT = 8
MCP_SERVICE_TOOLS_LIMIT = 24

# The plan-time refusals this slice names. A malformed declaration is refused
# by the key it names (the ``git_read`` pattern); these three are refusals of
# a *well-formed* declaration and carry a name of their own.
MCP_SERVICE_NAME_RESERVED = "mcp_service_name_reserved"
MCP_CREDENTIAL_REFERENCE_UNRESERVED = "mcp_credential_reference_unreserved"
MCP_SERVICE_NOT_AUTHORIZED = "mcp_service_not_authorized"

# The two refusals the *dispatch* half adds (GM-S4b), both of the operator's
# own configuration and both fail-closed before any provider process exists:
# the declared credential reference is not set in the shell that runs wfc, and
# the file it names is not admissible by its metadata or does not hold one
# token (MS-1). Neither refusal ever names a path, a file or a value (MS-2).
MCP_CREDENTIAL_REFERENCE_ABSENT = "mcp_credential_reference_absent"
MCP_CREDENTIAL_FILE_REFUSED = "mcp_credential_file_refused"

# The only transport of contract version 1: MCP over HTTP in the
# request-and-response form (SC-1). An ``https`` address is that same
# transport with transport encryption (SC-18, CQ-5), not a second value.
MCP_TRANSPORTS: tuple[str, ...] = ("http",)


def reserved_service_name(name: str) -> str | None:
    """The entry of `RESERVED_SERVICE_NAMES` that ``name`` collides with, or
    ``None``. A trailing ``*`` is a prefix family, as in the reserved
    environment-name table."""

    for pattern in RESERVED_SERVICE_NAMES:
        if pattern.endswith("*"):
            if name.startswith(pattern[:-1]):
                return pattern
        elif name == pattern:
            return pattern
    return None


@dataclass(frozen=True)
class McpServiceDeclaration:
    """One normalized entry of the Consumer Config's ``mcp_services``: every
    fact the operator states about one external MCP service, and nothing the
    service or a Commission could add (GM-R3).

    It carries the credential *reference* only -- the name of a launch-shell
    variable under `MCP_CREDENTIAL_PREFIX` -- never a path, a file or a token
    (MS-1, MS-2). ``phases`` is ``None`` when every executing phase is
    authorized, else the restricting names in sorted order, exactly as
    `GitReadDeclaration` keys its authorization. Parsed by
    ``serialization.mcp_service_declaration_from_data``; pinned in the
    execution envelope by ``frontdoor.config.resolve_execution``.

    ``log_arguments`` and ``pinned_digest`` are declared-and-pinned facts
    here and nothing more: the plan marks both deferrable, and the code that
    would act on them (the call log and the frozen surface) belongs to the
    dispatch half GM-S4b.
    """

    name: str
    address: str
    transport: str
    tools: tuple[str, ...]
    credential: str
    phases: tuple[str, ...] | None = None
    call_timeout_seconds: float = MCP_CALL_TIMEOUT_DEFAULT_SECONDS
    log_arguments: bool = False
    pinned_digest: str | None = None

    def applies_to(self, phase: str) -> bool:
        """Whether the operator authorized ``phase`` to use this service.
        Authorization alone: a boundary mode is not read here, and neither is
        any Commission (the six facts stay apart)."""

        return self.phases is None or phase in self.phases

    def to_data(self) -> dict[str, object]:
        """The normalized mapping the execution envelope pins, in one fixed
        key order. An omitted optional fact stays omitted, so a declaration
        that states nothing optional pins the same bytes it always did."""

        data: dict[str, object] = {
            "address": self.address,
            "transport": self.transport,
            "tools": list(self.tools),
            "credential": self.credential,
        }
        if self.phases is not None:
            data["phases"] = list(self.phases)
        if self.call_timeout_seconds != MCP_CALL_TIMEOUT_DEFAULT_SECONDS:
            data["call_timeout_seconds"] = self.call_timeout_seconds
        if self.log_arguments:
            data["log_arguments"] = True
        if self.pinned_digest is not None:
            data["pinned_digest"] = self.pinned_digest
        return data


@dataclass(frozen=True)
class RunExecutionConfiguration:
    """Pinned execution choices, keyed by executing phase (format 2).

    Execution selection is phase-only: every envelope the Front Door resolves
    is format 2 and fills ``phase_bindings``. ``bindings`` is the retired
    format-1 keying, kept readable for a hand-authored engine-level envelope
    and for an archived Run that recorded one; nothing produces it, and the
    Front Door refuses to start a provider on it on every path -- first
    launch, resume, mechanical recovery and budget extension alike
    (``frontdoor.lifecycle._pinned_configuration``). A workflow
    role still carries authorization, personas, reviewer independence, scope
    and Finding authority -- it selects no execution setting.

    ``boundary`` is one Run-wide value, never per-role or per-phase: a
    security property that depends on which model a phase is bound to is a
    trap (<<enablement>>). ``"direct"`` is today's unisolated behaviour.

    ``development_environment`` is the Consumer Config's normalized
    development declaration (``resource_plan.DevelopmentEnvironment``,
    FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION S6), pinned with the envelope
    (D2); ``None`` when the envelope carries none, which keeps every
    envelope without the key byte-identical.

    ``git_read`` is the Consumer Config's normalized Git read declaration
    (`GitReadDeclaration`, FTR-WFC-GIT-READ-MCP-SIDECAR S3, MD-4), pinned the
    same way and ``None`` when absent.

    ``mcp_services`` holds the Consumer Config's declared external MCP
    services (`McpServiceDeclaration`, GM-S4a), sorted by service name and
    pinned the same way; empty when the envelope declares none, which keeps
    every envelope without the key byte-identical.
    """

    schema_version: int
    bindings: Mapping[WorkflowRole, ExecutionBinding]
    phase_bindings: Mapping[str, ExecutionBinding] = field(default_factory=lambda: MappingProxyType({}))
    sha256: str = ""
    boundary: str = "direct"
    development_environment: DevelopmentEnvironment | None = None
    git_read: GitReadDeclaration | None = None
    mcp_services: tuple[McpServiceDeclaration, ...] = ()

    def binding_for(self, phase: str, role: WorkflowRole) -> ExecutionBinding:
        """The binding of ``phase``; ``role`` is read only for a format-1 envelope."""

        if self.schema_version == 2:
            return self.phase_bindings[phase]
        return self.bindings[role]

    def git_read_active(self, phase: str) -> bool:
        """Whether ``phase`` gets the Git read capability: declared for the
        phase and the Run under ``bubblewrap`` (MD-3: under ``direct`` the
        declaration is inert). The one activation rule the plan display, the
        pre-launch check and the dispatch frame share."""

        return (self.git_read is not None and self.boundary == "bubblewrap"
                and self.git_read.applies_to(phase))

    def mcp_services_for(self, phase: str) -> tuple[McpServiceDeclaration, ...]:
        """The declared external MCP services ``phase`` may be given, in
        declaration order (GM-S4b): declared for the Run, authorized for this
        phase and the Run under ``bubblewrap`` (MS-11: under ``direct`` the
        declaration is inert and shown as such). The one activation rule the
        plan display, the dispatch frame and the scope share, as
        `git_read_active` is for the Git read capability.

        Being given a service means being offered it: whether it is *delivered*
        is the probe's answer at dispatch, and whether this Commission
        *requires* it is the profile's per-phase fact -- neither is read
        here, because the six facts stay apart.
        """

        if self.boundary != "bubblewrap":
            return ()
        return tuple(service for service in self.mcp_services if service.applies_to(phase))


# Context Sculpting (slice CX2 of FTR-WFC-CONTEXT-SCULPTING): the
# Commission-declared effective view of one phase. The design is
# docs/warm_storage/post-beta-planning/cold-storage-retrieval/architecture-and-design.adoc
# (``declaration``, ``computation``, ``write-authority``, ``guarantees``).
CONTEXT_VIEW_KEY = "context_view"


class ViewState(CoordinatorValue):
    """The three declarable states of a ``context_view`` entry. There is no
    ``editable``: write authority comes only from the existing grants (V-1)."""

    VISIBLE = "visible"
    RETRIEVABLE = "retrievable"
    HIDDEN = "hidden"


NON_VISIBLE_VIEW_STATES = frozenset({ViewState.RETRIEVABLE, ViewState.HIDDEN})

# The refusal names of the effective view, each raised as a
# `ContextViewRefusal` naming the path and the phase.
DUPLICATE_VIEW_PATH = "duplicate_view_path"
VIEW_PATH_ABSENT = "view_path_absent"
VIEW_PATH_NOT_SUPPORTED = "view_path_not_supported"
VIEW_DECLARATION_INSIDE_WRITE_GRANT = "view_declaration_inside_write_grant"
CONTEXT_VIEW_REQUIRES_BUBBLEWRAP = "context_view_requires_bubblewrap"
HIDDEN_PATH_READABLE_THROUGH_GIT_READ = "hidden_path_readable_through_git_read"


@dataclass(frozen=True)
class ViewDeclaration:
    """One ``context_view`` entry as it applies to one phase: a literal
    repository-relative path, its declared state and the optional one-line
    ``reason`` (shown by ``wfc plan`` and recorded in the Run, never projected
    into a prompt)."""

    path: str
    state: ViewState
    reason: str | None = None

    def to_data(self) -> dict[str, str]:
        data = {"path": self.path, "state": self.state.value}
        if self.reason is not None:
            data["reason"] = self.reason
        return data


class ContextViewRefusal(ValueError):
    """A named refusal of a phase's effective view; the view is refused as a
    whole, never applied in part."""

    def __init__(self, name: str, *, phase: str, path: str, detail: str) -> None:
        self.name = name
        self.phase = phase
        self.path = path
        super().__init__(f"{name}: context_view path {path} for phase {phase}: {detail}")


class ViewPathKind(CoordinatorValue):
    """What a declared path is in the checkout, read with ``lstat`` and never
    through a symlink (`execution_launcher.view_path_facts`)."""

    FILE = "file"
    DIRECTORY = "directory"
    ABSENT = "absent"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class ViewPathFact:
    kind: ViewPathKind
    detail: str = ""


# QW1 element E1 (docs/warm_storage/post-beta-planning/quick-wins-implementation-
# planning/qw1-resource-preflight.adoc): the Commission's ``required_inputs``.
# A literal, repository-relative path each receiving phase must be able to
# read with its file tools. It is an availability *requirement* within the
# authorization that already exists -- the checkout the phase may read --
# and never creates or widens one (as ``required_service_availability``).
REQUIRED_INPUTS_KEY = "required_inputs"

# One refusal name for the three ways a required input is not there: absent,
# not a regular file or a real directory reached without a symlink, or
# outside the checkout.
REQUIRED_INPUT_ABSENT = "required_input_absent"


@dataclass(frozen=True)
class RequiredInput:
    """One ``required_inputs`` entry as it applies to one phase: a literal
    repository-relative path and the optional one-line ``reason`` (recorded in
    the profile and the manifest, never projected into a prompt)."""

    path: str
    reason: str | None = None

    def to_data(self) -> dict[str, str]:
        data = {"path": self.path}
        if self.reason is not None:
            data["reason"] = self.reason
        return data


class RequiredInputRefusal(ValueError):
    """A named refusal of a phase's required input, naming path and phase."""

    def __init__(self, name: str, *, phase: str, path: str, detail: str) -> None:
        self.name = name
        self.phase = phase
        self.path = path
        super().__init__(f"{name}: required_inputs path {path} for phase {phase}: {detail}")


def check_required_inputs(
    phase: str, inputs: tuple[RequiredInput, ...] | list[RequiredInput], *,
    path_facts: Mapping[str, ViewPathFact],
) -> None:
    """Judge one phase's required inputs against the checkout facts of their
    paths (`execution_launcher.view_path_facts`, ``lstat`` only): the first
    input, in path order, that does not exist or is not a regular file or a
    real directory reached without a symlink -- a symlink may lead outside
    the checkout -- raises `RequiredInputRefusal`
    (``REQUIRED_INPUT_ABSENT``). Whether the path is Git-tracked or ignored
    is deliberately not asked. Pure: the same facts give the same answer at
    authorization and at every dispatch."""

    for item in sorted(inputs, key=lambda entry: entry.path.encode("utf-8")):
        fact = path_facts.get(item.path)
        if fact is None:
            raise ValueError(f"internal: no checkout fact for the required_inputs path {item.path!r}")
        if fact.kind is ViewPathKind.ABSENT:
            raise RequiredInputRefusal(
                REQUIRED_INPUT_ABSENT, phase=phase, path=item.path, detail="the path does not exist in the checkout")
        if fact.kind is ViewPathKind.UNSUPPORTED:
            raise RequiredInputRefusal(
                REQUIRED_INPUT_ABSENT, phase=phase, path=item.path,
                detail=fact.detail or "the path is not a regular file or a real directory inside the checkout")


@dataclass(frozen=True)
class ViewWriteSet:
    """A phase's classified write set (`execution_launcher.classify_writable_scope`),
    repository-relative: existing-file grants, existing-directory grants,
    creation grants, and each absent declared durable artifact with the
    existing directory today's mechanism grants for it."""

    files: tuple[str, ...] = ()
    directories: tuple[str, ...] = ()
    creations: tuple[str, ...] = ()
    artifact_directories: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class RetrievableRoot:
    """One root the retrieval sidecar serves for a phase (slice CX4 of
    FTR-WFC-CONTEXT-SCULPTING): a ``retrievable`` declaration whose parent is
    not itself retrievable, with the sub-paths inside it that are not served.
    ``excluded_in_view`` are in the phase's filesystem view (declared
    ``visible`` or a write grant, READABLE or EDITABLE); ``excluded_hidden``
    are declared ``hidden``. Each list holds only its outermost paths, sorted
    by path bytes; a path inside an exclusion is not served either way."""

    path: str
    excluded_in_view: tuple[str, ...] = ()
    excluded_hidden: tuple[str, ...] = ()

    def to_data(self) -> dict[str, object]:
        return {"path": self.path, "excluded_in_view": list(self.excluded_in_view),
                "excluded_hidden": list(self.excluded_hidden)}


@dataclass(frozen=True)
class ContextView:
    """The effective view of one phase of one Hop, the one value the plan
    display, the pre-launch check, the boundary grant, the retrieval grant and
    the Run record share.

    ``declarations`` are the resolved declarations present in the checkout,
    sorted by path bytes; ``non_visible`` the roots the boundary removes from
    the view; ``visible_exceptions`` the declared ``visible`` paths inside
    them that no write grant already covers (write exceptions follow from the
    write set itself, V-2); ``absent`` the declared paths an earlier Hop
    removed (recorded, without effect); ``artifact_creations`` the absent
    durable artifacts granted as a creation grant instead of a directory grant
    because their directory holds a non-visible path (CS-ESC-1 (a));
    ``retrievable`` the roots the retrieval sidecar serves, sorted by path
    bytes. Empty in every field when the phase declares nothing."""

    phase: str
    declarations: tuple[ViewDeclaration, ...] = ()
    non_visible: tuple[str, ...] = ()
    visible_exceptions: tuple[str, ...] = ()
    absent: tuple[str, ...] = ()
    artifact_creations: tuple[str, ...] = ()
    retrievable: tuple[RetrievableRoot, ...] = ()

    @property
    def retrieval_active(self) -> bool:
        """Whether the phase gets the retrieval sidecar: its view has at least
        one retrievable root (a view exists only under ``bubblewrap``). The one
        rule the plan display, the pre-launch check and the dispatch frame
        share."""
        return bool(self.retrievable)

    def to_record(self) -> dict[str, object]:
        record: dict[str, object] = {
            "phase": self.phase,
            "declarations": [declaration.to_data() for declaration in self.declarations],
            "non_visible": list(self.non_visible),
            "visible_exceptions": list(self.visible_exceptions),
            "absent": list(self.absent),
            "durable_artifact_creation_grants": list(self.artifact_creations),
        }
        if self.retrievable:
            # Only with served roots, so a view without retrieval records
            # exactly as before.
            record["retrievable"] = [root.to_data() for root in self.retrievable]
        return record


@dataclass(frozen=True)
class WorkItem:
    schema_version: int
    work_item_id: str
    authority_source: str
    profile_ref: str
    repository: str
    scope: tuple[str, ...]
    initial_phase: str
    max_autonomous_hops: int
    personas: Mapping[WorkflowRole, str]
    profile_labels: tuple[str, ...] = ()
    durable_artifacts: Mapping[str, tuple[str, ...]] | None = None


@dataclass(frozen=True)
class EvidenceCommand:
    argv: tuple[str, ...]
    timeout_seconds: int


@dataclass(frozen=True)
class RepositoryPolicy:
    schema_version: int
    policy_id: str
    revision: str
    scope: tuple[str, ...]
    governance_paths: tuple[str, ...]
    work_item_scope_ceiling: tuple[str, ...]
    max_autonomous_hops: int
    actions: tuple[str, ...]
    evidence_commands: Mapping[str, EvidenceCommand]


@dataclass(frozen=True)
class ReviewDescriptor:
    purpose: str
    breadth: str
    authority: ReviewAuthority
    context: str
    blocking_policy: str
    trigger: str
    exit: str
    finding_authority: tuple[str, ...] = ()
    failed_evidence_route: str | None = None


@dataclass(frozen=True)
class Route:
    effect: RouteEffect
    target: str | None = None
    question: str | None = None
    supervisor: bool = False


@dataclass(frozen=True)
class Phase:
    role: WorkflowRole
    role_components: tuple[str, ...]
    modifier_components: tuple[str, ...]
    repository_policy_components: tuple[str, ...]
    durable_artifact: DurableArtifact
    authorized_scope: tuple[str, ...]
    authorized_actions: tuple[str, ...]
    human_gates: tuple[str, ...]
    evidence: tuple[str, ...]
    review: ReviewDescriptor | None
    routes: Mapping[str, Route]
    convergence_role: ConvergenceRole = ConvergenceRole.NONE
    normal_correction_route: str | None = None
    escape_route: str | None = None
    evidence_failure_route: str | None = None
    # R-3: the second optional key of profile schema 2 (plan 5.1). Absent
    # from every profile compiled today, so every existing Phase construction
    # and every compiled profile keeps ``STOP``, which is today's behaviour.
    evidence_inconclusive: EvidenceInconclusive = EvidenceInconclusive.STOP
    # CX2 of FTR-WFC-CONTEXT-SCULPTING: the Commission's ``context_view``
    # entries that apply to this phase, compiled into the profile; empty for
    # every profile compiled without the key.
    context_view: tuple[ViewDeclaration, ...] = ()
    # GM-S4a: the service names whose availability this Commission requires
    # before this phase's Hop starts, sorted; empty for every profile
    # compiled without the key. A start precondition and nothing more -- it
    # never obliges the agent to call, and it is not shown to the agent
    # (GM-R15). Each name is authorized by the Consumer Config for this
    # phase, which `commissioning.compile_commission` refuses otherwise.
    required_service_availability: tuple[str, ...] = ()
    # QW1 E1: the Commission's ``required_inputs`` that apply to this phase,
    # sorted by path bytes; empty for every profile compiled without the key.
    # A requirement only: it adds no read or write grant and no prompt text.
    required_inputs: tuple[RequiredInput, ...] = ()


@dataclass(frozen=True)
class ConvergenceConfiguration:
    protocol: ConvergenceProtocol
    qualified_cycle_limit: int


@dataclass(frozen=True)
class WorkflowProfile:
    schema_version: int
    profile_id: str
    revision: str
    phases: Mapping[str, Phase]
    convergence: ConvergenceConfiguration | None = None

    def executing_phase_roles(self, initial_phase: str) -> dict[str, WorkflowRole]:
        """Project possible Hop phases from the entry and declared goto routes."""

        roles: dict[str, WorkflowRole] = {}
        pending = [initial_phase]
        while pending:
            key = pending.pop()
            if key in roles:
                continue
            phase = self.phases[key]
            roles[key] = phase.role
            pending.extend(
                route.target for route in phase.routes.values()
                if route.effect is RouteEffect.GOTO and route.target is not None
            )
        return roles


@dataclass(frozen=True)
class Escalation:
    kind: str
    question: str


@dataclass(frozen=True)
class SemanticStop:
    """Immutable observation of a correlated request for human authority."""

    kind: str
    question: str
    source_hop_id: str


@dataclass(frozen=True)
class ProposedFinding:
    """Observation of a Finding a stopped Hop's result proposed (QW3, C2).

    It is recorded on a Run that stopped for human authority or a scope change
    -- a stop the Coordinator does not route -- so that the Findings the agent
    returned are not invisible there.  It is *not* ledger state: it carries no
    ``finding_id``, is never read by any Finding rule, and exercises no
    disposition authority.  The authoritative Finding ledger (``Run.findings``)
    is neither read from nor written through it.
    """

    invariant: str
    blocking: bool
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class SuccessorProvenance:
    """Backward-only linkage written when a fresh successor Run is created."""

    predecessor_run_id: str
    predecessor_work_item_id: str
    predecessor_final_head: str
    authority_decision_ref: str
    authority_decision_sha256: str
    continuation_descriptor_sha256: str
    salvage_manifest_sha256: str | None


@dataclass(frozen=True)
class ExistingFindingDelta:
    """A proposal about a Finding already owned by the Coordinator ledger."""

    finding_id: str
    proposed_state: FindingState
    evidence_refs: tuple[str, ...]
    successor_ref: str | None = None
    new_material_evidence: bool = False


@dataclass(frozen=True)
class FindingCitation:
    """Evidence-only reference to an existing Coordinator-owned Finding."""

    finding_id: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class ResolveFinding:
    """The resolved disposition target."""


@dataclass(frozen=True)
class ResidualFinding:
    """The residual disposition target."""


@dataclass(frozen=True)
class SupersedeFinding:
    """The superseded disposition target and its required successor."""

    successor_ref: str


@dataclass(frozen=True)
class ReopenFinding:
    """The reopened disposition target and its provenance assertion."""

    new_material_evidence: bool


FindingTransitionTarget = (
    ResolveFinding | ResidualFinding | SupersedeFinding | ReopenFinding
)


@dataclass(frozen=True)
class FindingTransition:
    """A state-changing proposal about an existing Finding."""

    finding_id: str
    target: FindingTransitionTarget
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class NewFindingDelta:
    """An agent-authored proposal for a new Finding."""

    finding_id: None
    invariant: str
    blocking: bool
    proposed_state: FindingState
    evidence_refs: tuple[str, ...]
    successor_ref: str | None = None
    new_material_evidence: bool = False
    local_ref: str | None = None


FindingDeltaValue = (
    ExistingFindingDelta | FindingCitation | FindingTransition | NewFindingDelta
)


@dataclass(frozen=True)
class CommitIntent:
    """An agent's bounded semantic request for one Coordinator-created commit.

    This is deliberately distinct from ``claimed_commits``: it names neither a
    Git command nor a commit that already exists.
    """

    paths: tuple[str, ...]
    subject: str


@dataclass(frozen=True)
class CommitPlan:
    """The commit a Hop is about to make, named read-only before staging.

    What a recovery decides from it is one bit: a Hop with a plan but no
    ``commit_observed`` record is refused, because K4 forbids acting on a
    Git state no record names.  Everything here is therefore identity of the
    *prepared operation*, held for the human who then does the salvage, and
    nothing is an authorization: having a plan grants no scope and commits
    nothing.

    Reduced to exactly that (WI-WFC-EVIDENCE-RECOVERY-FIXES-002, feature
    review N4). It used to carry a per-path state, Git mode, SHA-256 and
    byte count, computed by re-reading every committed file before every
    commit of every program and compared with nothing -- content identity
    for a commit adoption that K4 forbids and no code implements. Every field
    is already in the caller's hand when the plan is made, so describing the
    plan costs no file read at all.

    ``subject`` and ``message`` are the Coordinator-composed subject line and
    complete message (FTR-WFC-STRUCTURED-COMMIT-MESSAGES, which added
    ``message``), i.e. exactly what is then committed, not the agent's
    semantic subject alone.
    """

    subject: str
    base_head: str
    #: The already validated, scope-checked paths of the prepared commit, as
    #: names only: unread provenance, not content identity.
    paths: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class CorrectionObligation:
    owner: CorrectionObligationOwner
    introduced_by_hop: str


@dataclass(frozen=True)
class CoverageClaim:
    finding_id: str
    disposition: CoverageDisposition
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class ConvergenceAssessment:
    finding_id: str
    correction_hop_id: str
    result: ConvergenceAssessmentResult
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class ConvergenceFact:
    """A replay-derived count for one tracked obligation and strategy generation."""

    finding_id: str
    strategy_generation: int
    qualified_cycle_count: int
    qualified_cycle_limit: int
    goalpost_reached: bool
    source_evaluator_hops: tuple[str, ...]


@dataclass(frozen=True)
class DiagnosisReport:
    escape_hop_id: str
    finding_ids: tuple[str, ...]
    classification: DiagnosisClassification
    analysis: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class StrategyRevision:
    escape_hop_id: str
    diagnosis_hop_id: str
    finding_ids: tuple[str, ...]
    kind: StrategyRevisionKind
    plan: str
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class StrategyAssessment:
    escape_hop_id: str
    diagnosis_hop_id: str
    revision_hop_id: str
    finding_ids: tuple[str, ...]
    result: StrategyAssessmentResult
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class RoutingResult:
    schema_version: int
    outcome: Outcome
    requested_route: str
    scope_changed: bool
    requires_human: bool
    escalation: Escalation | None
    findings: tuple[FindingDeltaValue, ...]
    claimed_commits: tuple[str, ...]
    commit_intent: CommitIntent | None
    evidence_refs: tuple[str, ...]
    summary: str
    coverage_claims: tuple[CoverageClaim, ...] = ()
    convergence_assessments: tuple[ConvergenceAssessment, ...] = ()
    diagnosis: DiagnosisReport | None = None
    strategy_revision: StrategyRevision | None = None
    strategy_assessment: StrategyAssessment | None = None


@dataclass(frozen=True)
class WorkResult:
    """The worker-only result family projected outside convergence phases."""

    schema_version: int
    status: WorkStatus
    requested_route: str
    scope_changed: bool
    requires_human: bool
    escalation: Escalation | None
    findings: tuple[FindingDeltaValue, ...]
    claimed_commits: tuple[str, ...]
    commit_intent: CommitIntent | None
    evidence_refs: tuple[str, ...]
    summary: str

    @property
    def outcome(self) -> Outcome:
        return Outcome(self.status.value)


@dataclass(frozen=True)
class ReviewVerdict:
    """The review-only result family projected outside convergence phases."""

    schema_version: int
    verdict: ReviewDisposition
    requested_route: str
    scope_changed: bool
    requires_human: bool
    escalation: Escalation | None
    findings: tuple[FindingDeltaValue, ...]
    claimed_commits: tuple[str, ...]
    commit_intent: CommitIntent | None
    evidence_refs: tuple[str, ...]
    summary: str

    @property
    def outcome(self) -> Outcome:
        return (
            Outcome.COMPLETED
            if self.verdict is ReviewDisposition.ACCEPT
            else Outcome.CHANGES_REQUIRED
        )


ResultValue = RoutingResult | WorkResult | ReviewVerdict


@dataclass(frozen=True)
class Finding:
    finding_id: str
    invariant: str
    blocking: bool
    state: FindingState
    introduced_by_hop: str
    changed_by_hop: str
    evidence_refs: tuple[str, ...]
    disposition: str
    successor_ref: str | None = None
    external_work_item_ref: str | None = None
    correction_obligation: CorrectionObligation | None = None


@dataclass(frozen=True)
class Hop:
    hop_id: str
    sequence: int
    phase: str
    role: str
    context: str
    started_at: str
    ended_at: str | None
    base_head: str
    end_head: str
    actual_commits: tuple[str, ...]
    invocation_status: str
    outcome: str
    finding_delta_ids: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    applied_route: str | None
    stop_reason: str | None
    summary: str
    attribution: str
    pre_route_anchor_sha256: str | None = None
    result_contract_kind: ResultContractKind | None = None
    result_contract_version: int | None = None
    requested_route: str | None = None
    route_reason: str | None = None
    diagnosis: DiagnosisReport | None = None
    strategy_revision: StrategyRevision | None = None
    strategy_assessment: StrategyAssessment | None = None

    def compact(self) -> "HopSummary":
        return HopSummary(
            hop_id=self.hop_id,
            sequence=self.sequence,
            role=self.role,
            outcome=self.outcome,
            base_head=self.base_head,
            end_head=self.end_head,
            actual_commits=self.actual_commits,
            finding_delta_ids=self.finding_delta_ids,
            evidence_refs=self.evidence_refs,
            applied_route=self.applied_route,
            stop_reason=self.stop_reason,
            summary=self.summary,
            attribution=self.attribution,
            pre_route_anchor_sha256=self.pre_route_anchor_sha256,
            result_contract_kind=self.result_contract_kind,
            result_contract_version=self.result_contract_version,
            requested_route=self.requested_route,
            route_reason=self.route_reason,
            phase=self.phase,
            diagnosis=self.diagnosis,
            strategy_revision=self.strategy_revision,
            strategy_assessment=self.strategy_assessment,
        )


@dataclass(frozen=True)
class HopSummary:
    hop_id: str
    sequence: int
    role: str
    outcome: str
    base_head: str
    end_head: str
    actual_commits: tuple[str, ...]
    finding_delta_ids: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    applied_route: str | None
    stop_reason: str | None
    summary: str
    attribution: str
    coverage_claims: tuple[CoverageClaim, ...] = ()
    convergence_assessments: tuple[ConvergenceAssessment, ...] = ()
    pre_route_anchor_sha256: str | None = None
    result_contract_kind: ResultContractKind | None = None
    result_contract_version: int | None = None
    requested_route: str | None = None
    route_reason: str | None = None
    phase: str | None = None
    diagnosis: DiagnosisReport | None = None
    strategy_revision: StrategyRevision | None = None
    strategy_assessment: StrategyAssessment | None = None


@dataclass(frozen=True)
class BudgetExtension:
    """One recorded maintainer extension of a Run's effective Hop ceiling.

    O8 (`FTR-WFC-STOPPED-RUN-CONTINUATION-ECONOMY`, decision D7a): the Run's
    ``hop_limit`` stays the one enforced effective ceiling, and this record
    -- append-only, one element per granted extension -- states *who/what
    authorised it, when, how much, and against which Run state*. The
    admitted ``WorkItem.max_autonomous_hops`` and the Commission digest are
    never rewritten, so the originally admitted ceiling stays verifiable and
    is reconstructible from the Run alone as
    ``hop_limit - sum(additional_hops)``.

    ``hop_used_at_grant`` is what makes `WFC-AUTO-05` ("used Hops are never
    reset or refunded") a persistence invariant rather than a convention:
    closed-wire validation refuses a Run whose ``hop_used`` is below any
    recorded grant's charge.
    """

    sequence: int
    granted_at: str
    additional_hops: int
    hop_limit_before: int
    hop_limit_after: int
    hop_used_at_grant: int
    run_status_at_grant: str
    stop_reason_at_grant: str
    current_head_at_grant: str
    authority: str
    authority_sha256: str


@dataclass(frozen=True)
class Run:
    schema_version: int
    run_id: str
    work_item_id: str
    profile_id: str
    profile_revision: str
    policy_id: str
    policy_revision: str
    repository: str
    baseline_head: str
    current_head: str
    phase: str
    status: RunStatus
    hop_limit: int
    hop_used: int
    hops: tuple[HopSummary, ...] = ()
    findings: tuple[Finding, ...] = ()
    child_run_id: str | None = None
    suspension_head: str | None = None
    reconcile_reason: str | None = None
    reconcile_anchor: str | None = None
    stop_reason: str | None = None
    human_question: str | None = None
    anomalies: tuple[str, ...] = ()
    semantic_stop: SemanticStop | None = None
    successor_provenance: SuccessorProvenance | None = None
    # The boundary mode this Run was created with; "direct" for every Run
    # from before this slice. A resumed Hop must use the same mode as the
    # Run it continues -- recovery requires an unchanged implementation
    # identity, and the boundary mode is part of that identity.
    boundary: str = "direct"
    # O8: every recorded maintainer extension of this Run's effective Hop
    # ceiling, in grant order. Empty for every Run that was never extended
    # (which is every Run from before this slice), and the key is omitted
    # from the persisted document in that case, so an unextended Run's
    # ``run.json`` bytes are unchanged by this field's existence.
    budget_extensions: tuple[BudgetExtension, ...] = ()
    # QW3 (C2): the new Findings the result of the Hop that stopped this Run
    # for human authority or a scope change proposed, as observation only
    # (see ``ProposedFinding``).  Empty for every Run that stopped otherwise
    # (which is every Run from before this field), and the key is omitted from
    # the persisted document in that case, so such a Run's ``run.json`` bytes
    # are unchanged by this field's existence.
    proposed_findings: tuple[ProposedFinding, ...] = ()

    @property
    def hop_remaining(self) -> int:
        return self.hop_limit - self.hop_used

    @property
    def admitted_hop_limit(self) -> int:
        """The ceiling admission itself judged, before any recorded extension."""

        return self.hop_limit - sum(
            extension.additional_hops for extension in self.budget_extensions
        )

    @property
    def extended_hops(self) -> int:
        return sum(extension.additional_hops for extension in self.budget_extensions)


def is_closed_terminal_worker_shape(profile: WorkflowProfile, phase: Phase) -> bool:
    """Return whether ``phase`` is the closed, review-less terminal Worker shape.

    The evidence conjunct is deliberately *structural*: the shape requires a
    non-empty Coordinator-required evidence binding, and reads neither a
    command name nor a command count.  An ordered evidence sequence is a
    Commission's own declaration, so a predicate that identifies an admitted
    workflow shape must not depend on it (FTR-WFC-EVIDENCE-COMMAND-SEQUENCE,
    Design decision (a)).  What the two consumers of this predicate need is
    carried by the structural conjuncts plus the fact that this terminal
    Worker is gated by Coordinator-run evidence at all: an *ungated*
    single-phase self-check Worker is not this shape and still selects the
    Worker result contract.
    """

    if len(profile.phases) != 1 or profile.convergence is not None:
        return False
    if (
        phase.role is not WorkflowRole.WORKER
        or phase.review is not None
        or phase.modifier_components != ("simple-self-check",)
        or not phase.evidence
        or phase.convergence_role is not ConvergenceRole.NONE
        or phase.normal_correction_route is not None
        or phase.escape_route is not None
        or phase.evidence_failure_route is not None
        or set(phase.routes) != {"accept"}
    ):
        return False
    accept = phase.routes["accept"]
    return (
        accept.effect is RouteEffect.COMPLETE
        and accept.target is None
        and accept.question is None
        and not accept.supervisor
    )


def select_result_contract(
    profile: WorkflowProfile, phase: Phase, run: Run,
) -> ResultContractKind:
    """Select the semantic contract from admitted, provider-neutral facts.

    A convergence phase and a closed terminal worker shape get the generic
    RoutingResult contract; any other worker phase without review gets the
    WorkResult contract, an independent reviewer phase with review the
    ReviewVerdict contract, and every other combination the generic one.
    Keeping those facts at this single seam keeps the choice out of phase-name
    special cases and out of the adapters.
    """

    # The complete admitted selection key, read here rather than inferred by
    # an adapter. The mapping below does not use it; it names the facts a
    # distinct mapping at this seam may consult.
    _selection_key = (
        phase.role,
        phase.review is not None,
        () if phase.review is None else phase.review.finding_authority,
        phase.convergence_role,
        profile.schema_version,
        run.schema_version,
    )
    if phase.convergence_role is not ConvergenceRole.NONE:
        return ResultContractKind.GENERIC_ROUTING_RESULT
    if is_closed_terminal_worker_shape(profile, phase):
        return ResultContractKind.GENERIC_ROUTING_RESULT
    if phase.role is WorkflowRole.WORKER and phase.review is None:
        return ResultContractKind.WORK_RESULT
    if phase.role is WorkflowRole.INDEPENDENT_REVIEWER and phase.review is not None:
        return ResultContractKind.REVIEW_VERDICT
    return ResultContractKind.GENERIC_ROUTING_RESULT


def result_contract_version(
    kind: ResultContractKind, profile: WorkflowProfile, phase: Phase, run: Run,
) -> int:
    """Return the legacy wire version for one selected semantic contract."""

    if kind not in {
        ResultContractKind.GENERIC_ROUTING_RESULT,
        ResultContractKind.WORK_RESULT,
        ResultContractKind.REVIEW_VERDICT,
    }:
        raise ValueError(f"unsupported result contract kind: {kind}")
    if kind in {ResultContractKind.WORK_RESULT, ResultContractKind.REVIEW_VERDICT}:
        return 3 if profile.schema_version == 3 else 1
    return (
        2
        if profile.schema_version == 3
        or phase.convergence_role is not ConvergenceRole.NONE
        else 1
    )


def admits_result_contract_version(kind: ResultContractKind, version: int) -> bool:
    """Return whether P3 defines a wire contract for this kind/version pair."""

    return version in {1, 2} or (
        version == 3
        and kind in {ResultContractKind.WORK_RESULT, ResultContractKind.REVIEW_VERDICT}
    )


@dataclass(frozen=True)
class StatFingerprint:
    st_dev: int
    st_ino: int
    st_mode: int
    st_size: int
    st_mtime_ns: int


@dataclass(frozen=True)
class UntrustedDiagnosticCapture:
    """A bounded, explicitly untrusted stdout/stderr tail for a failed observation.

    Never trusted A2 evidence: not digested, not an identity/outcome fact,
    and not consulted by any reducer/routing decision. Present only to give
    a correction Hop a recoverable diagnostic signal it would otherwise have
    to re-run the command to obtain.
    """

    stdout_tail_base64: str
    stdout_tail_truncated: bool
    stderr_tail_base64: str
    stderr_tail_truncated: bool


@dataclass(frozen=True)
class Observation:
    provider: str
    status: str
    command_name: str
    command: tuple[str, ...]
    summary: str
    artifact_ref: str | None
    argv_digest: str
    authored_argv0: str
    timeout_seconds: int
    cwd_policy: str
    invocation_path: str | None
    canonical_path: str | None
    stat_fingerprint: StatFingerprint | None
    environment_policy: str
    path_source: str
    path_digest: str
    exit_code: int | None
    signal: int | None
    error_class: str | None
    stdout_byte_count: int | None
    stdout_sha256: str | None
    stdout_body_omitted: bool | None
    stderr_byte_count: int | None
    stderr_sha256: str | None
    stderr_body_omitted: bool | None
    untrusted_diagnostic: UntrustedDiagnosticCapture | None = None
    # Optional timing facts of an actually spawned evidence process: its UTC
    # start (ISO-8601, ``YYYY-MM-DDTHH:MM:SS.ffffffZ``) and its wall-clock
    # duration in seconds. Both present or both absent; absent for an
    # Observation recorded before they existed and for one whose process was
    # never spawned. Informational only: not consulted by any validation,
    # verdict, reducer or routing decision, and omitted from every persisted
    # projection when absent, so existing records keep their exact bytes.
    started_at: str | None = None
    duration_seconds: float | None = None


#: The optional, absent-tolerant timing keys of a persisted Observation.
OBSERVATION_TIMING_FIELDS = ("started_at", "duration_seconds")


@dataclass(frozen=True)
class MechanicalFacts:
    state_error: str | None = None
    repository_anomaly: str | None = None
    policy_anomaly: str | None = None
    required_evidence_error: str | None = None
    required_evidence_failed: bool = False


@dataclass(frozen=True)
class Reduction:
    run: Run
    route_key: str | None
    autonomous_route: bool
    supervisor_required: bool


@dataclass(frozen=True)
class DispatchMarker:
    schema_version: int
    run_id: str
    hop_id: str
    sequence: int
    invocation_id: str
    base_head: str
    budget_reserved: int
    pre_route_anchor_sha256: str | None = None


@dataclass(frozen=True)
class ExecutionEvidenceRunIdentity:
    run_id: str
    work_item_id: str
    profile_id: str
    profile_revision: str


@dataclass(frozen=True)
class RequiredEvidenceIdentity:
    command_name: str
    argv_digest: str
    timeout_seconds: int


class UsageCoverage(CoordinatorValue):
    """How completely one invocation's provider-reported token usage was
    captured: both headline figures (``complete``), only one of them
    (``partial``), or neither (``none`` -- including an unparsable or absent
    provider report)."""

    COMPLETE = "complete"
    PARTIAL = "partial"
    NONE = "none"


# A conservative sanity bound against a corrupted or placeholder provider
# value (e.g. a sentinel near a 64-bit boundary); no real token count
# plausibly approaches it, so anything beyond it is treated as unparsable,
# never as a real figure.
MAX_PLAUSIBLE_TOKEN_COUNT = 1_000_000_000_000


def coerce_token_count(value: object) -> int | None:
    """Defensively parse one provider-reported token figure.

    Returns the reported value only when it is a non-negative ``int`` within
    ``MAX_PLAUSIBLE_TOKEN_COUNT``; any other JSON shape (bool, float, str,
    negative, too large, missing) yields ``None`` -- an unknown figure is
    never guessed and never zero-filled.
    """

    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0 or value > MAX_PLAUSIBLE_TOKEN_COUNT:
        return None
    return value


def usage_coverage_for(input_tokens: int | None, output_tokens: int | None) -> UsageCoverage:
    """The one coverage rule shared by every provider: both headline figures
    reported is ``complete``, exactly one is ``partial``, neither is
    ``none``."""

    if input_tokens is not None and output_tokens is not None:
        return UsageCoverage.COMPLETE
    if input_tokens is not None or output_tokens is not None:
        return UsageCoverage.PARTIAL
    return UsageCoverage.NONE


# Sanity bound for the provider's own cost estimate in US dollars (a
# corrupted or placeholder value is unknown, like an implausible token count).
MAX_PLAUSIBLE_COST_USD = 1_000_000_000.0
_COST_BASIS_MAX_LENGTH = 32


def coerce_cost_usd(value: object) -> float | None:
    """Defensively parse the provider's own cost estimate (never computed by
    WFC): a finite, non-negative ``int``/``float`` within
    ``MAX_PLAUSIBLE_COST_USD``; anything else is ``None`` (unknown)."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number < 0 or number > MAX_PLAUSIBLE_COST_USD:
        return None
    return number


def coerce_cost_basis(value: object) -> str | None:
    """The provider's label of what an estimate is based on (observed:
    ``list``), kept only as a short lowercase identifier; provider text of any
    other shape is dropped."""

    if not isinstance(value, str) or not 0 < len(value) <= _COST_BASIS_MAX_LENGTH:
        return None
    if not value.isascii() or not value[0].isalpha():
        return None
    if not all(c.islower() or c.isdigit() or c == "_" for c in value):
        return None
    return value


@dataclass(frozen=True)
class ServerToolRequests:
    """Provider-reported requests of the provider's server-side tools, which
    an API account bills per request; each figure ``None`` when not reported."""

    web_search: int | None = None
    web_fetch: int | None = None


@dataclass(frozen=True)
class ModelUsage:
    """One model's token figures from a provider's own per-model breakdown
    (for example Claude's ``modelUsage``); absent when the provider reports
    only an invocation-level aggregate (for example Codex). The cache-creation
    split, the server-tool requests and, for an ``api_key`` invocation only,
    the provider's estimate are each ``None`` when not reported."""

    model: str
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_creation_tokens: int | None
    reasoning_output_tokens: int | None
    cache_creation_5m_tokens: int | None = None
    cache_creation_1h_tokens: int | None = None
    server_tool_requests: ServerToolRequests | None = None
    estimated_cost_usd: float | None = None
    cost_basis: str | None = None


@dataclass(frozen=True)
class UsageRecord:
    """Provider-neutral token usage for one invocation.

    Every figure is either a non-negative integer the provider reported or
    ``None`` (unknown) -- never estimated and never zero-filled for "not
    reported".

    ``input_includes_cache_read`` preserves the one real cross-provider
    semantic difference this record keeps rather than silently normalising
    away: Codex's ``input_tokens`` already includes ``cached_input_tokens``
    (cache read); Claude's ``input_tokens`` excludes both cache read and
    cache creation. It is meaningful only when ``input_tokens`` is not
    ``None``.

    ``access`` attributes every figure to its billing path (S4 of
    FTR-WFC-ANTHROPIC-API-ADAPTER). ``estimated_cost_usd`` and ``cost_basis``
    are the *provider's own* estimate, carried for an ``api_key`` invocation
    only and never computed by WFC; a ``subscription`` record carries tokens
    only. ``turns`` is informational.
    """

    coverage: UsageCoverage
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_creation_tokens: int | None
    reasoning_output_tokens: int | None
    input_includes_cache_read: bool
    per_model: tuple[ModelUsage, ...] = ()
    access: str | None = None
    server_tool_requests: ServerToolRequests | None = None
    cache_creation_5m_tokens: int | None = None
    cache_creation_1h_tokens: int | None = None
    turns: int | None = None
    estimated_cost_usd: float | None = None
    cost_basis: str | None = None


# The one shared "nothing captured" value: every adapter returns this,
# rather than ``None``, when its invocation's provider output carried no
# parsable usage at all (including a timeout or crash with no output) -- a
# captured-but-empty record is still a record, distinct from no record ever
# having been persisted for a Hop (see ``frontdoor.audit``).
NO_USAGE_REPORTED = UsageRecord(
    coverage=UsageCoverage.NONE,
    input_tokens=None,
    output_tokens=None,
    cache_read_tokens=None,
    cache_creation_tokens=None,
    reasoning_output_tokens=None,
    input_includes_cache_read=False,
)


@dataclass(frozen=True)
class StagedQualificationAttempt:
    """One immutable schema-4 pre-route execution attempt."""

    hop_id: str
    hop_sequence: int
    invocation_id: str
    pre_route_anchor_sha256: str
    phase: str
    workflow_role: str
    persona: str
    persona_sha256: str
    adapter: str
    executable: str
    model: str | None
    reasoning: str | None
    context: str
    timeout_seconds: float
    returncode: int | None
    timed_out: bool
    candidate_result_present: bool
    candidate_result_sha256: str
    publication: str
    outcome: str
    base_head: str
    end_head: str
    actual_commits: tuple[str, ...]
    required_evidence: tuple[RequiredEvidenceIdentity, ...]
    trusted_observations: tuple[Observation, ...]
    # The boundary mode this Hop actually dispatched under, projected beside
    # adapter/executable/model/reasoning (<<provider>>); "direct" for every
    # attempt recorded before this slice. Not part of the pre-route anchor:
    # the anchor binds route-independent qualification facts, and the
    # boundary mode is neither.
    boundary: str = "direct"


@dataclass(frozen=True)
class ExecutionEvidenceDocument:
    schema_version: int
    run: ExecutionEvidenceRunIdentity
    attempts: tuple[StagedQualificationAttempt, ...]


@dataclass(frozen=True)
class LegacyExecutionEvidenceDocument:
    """Audit-readable but mechanically ineligible execution evidence."""

    schema_version: int
    attempts: tuple[Mapping[str, object], ...]


@dataclass(frozen=True)
class TrustedQualificationIndex:
    """Lossless validated schema-4 input, never a persisted qualification cache."""

    run: ExecutionEvidenceRunIdentity | None
    attempts: tuple[StagedQualificationAttempt, ...]

    @classmethod
    def empty(cls) -> "TrustedQualificationIndex":
        return cls(run=None, attempts=())


def new_run(
    work_item: WorkItem,
    profile: WorkflowProfile,
    policy: RepositoryPolicy,
    *,
    run_id: str,
    baseline_head: str,
    boundary: str = "direct",
) -> Run:
    """Create one attempt after its human-authored inputs have been validated."""

    if work_item.initial_phase not in profile.phases:
        raise ValueError(f"unknown initial phase: {work_item.initial_phase}")
    if work_item.repository not in policy.scope:
        raise ValueError("work item repository is outside repository policy scope")
    if boundary not in {"direct", "bubblewrap"}:
        raise ValueError(f"unrecognised boundary mode: {boundary!r}")
    return Run(
        schema_version=3 if profile.schema_version == 3 else 2,
        run_id=run_id,
        work_item_id=work_item.work_item_id,
        profile_id=profile.profile_id,
        profile_revision=profile.revision,
        policy_id=policy.policy_id,
        policy_revision=policy.revision,
        repository=work_item.repository,
        baseline_head=baseline_head,
        current_head=baseline_head,
        phase=work_item.initial_phase,
        status=RunStatus.READY,
        hop_limit=work_item.max_autonomous_hops,
        hop_used=0,
        boundary=boundary,
    )


def record_hop(run: Run, hop: Hop) -> Run:
    """Charge one accepted invocation and retain only its compact Run summary."""

    allowed_statuses = {RunStatus.READY, RunStatus.AWAITING_SUPERVISOR}
    if run.status not in allowed_statuses:
        raise ValueError(f"Run status prohibits invocation: {run.status.value}")
    expected_sequence = run.hop_used + 1
    if hop.sequence != expected_sequence:
        raise ValueError(f"expected Hop sequence {expected_sequence}, got {hop.sequence}")
    if run.hop_used >= run.hop_limit:
        raise ValueError("autonomous Hop budget exhausted")
    if any(existing.hop_id == hop.hop_id for existing in run.hops):
        raise ValueError(f"duplicate Hop ID: {hop.hop_id}")
    summary = hop.compact()
    if run.schema_version != 3:
        summary = replace(summary, phase=None)
    return replace(
        run,
        current_head=hop.end_head,
        status=(
            RunStatus.AWAITING_SUPERVISOR
            if run.status is RunStatus.AWAITING_SUPERVISOR
            else RunStatus.RUNNING
        ),
        hop_used=expected_sequence,
        hops=(*run.hops, summary),
        stop_reason=None,
        human_question=None,
    )


def _view_path_key(path: str) -> bytes:
    return path.encode("utf-8")


def _view_inside(path: str, ancestor: str) -> bool:
    return path.startswith(f"{ancestor}/")


def _view_at_or_inside(path: str, other: str) -> bool:
    return path == other or _view_inside(path, other)


def _view_parent(path: str) -> str:
    return path.rpartition("/")[0]


def effective_view(
    phase: str,
    declarations: tuple[ViewDeclaration, ...] | list[ViewDeclaration],
    *,
    path_facts: Mapping[str, ViewPathFact],
    write_set: ViewWriteSet | None,
    boundary: str,
    git_read_active: bool,
    admission: bool,
) -> ContextView:
    """The effective view of ``phase`` (design, ``computation``): pure and
    order-independent, from the phase's declarations, the checkout facts of
    the declared paths (``path_facts``), the classified write set, the Run's
    boundary and the phase's ``git_read`` activation.

    Refusals, in this order, each a `ContextViewRefusal` naming the path and
    the phase: any declaration outside ``bubblewrap``; the same path twice;
    a ``hidden`` path where ``git_read`` is active; a path that is not a regular
    file or a real directory reached without a symlink; a path that does not
    exist -- at admission (``admission=True``, ``wfc plan`` and ``wfc run``)
    only: at a dispatch it is recorded as absent and has no effect; a
    ``retrievable`` or ``hidden`` path that equals a write grant or lies
    inside a writable directory grant (V-3, CS-ESC-2's decision-free MVP).

    Resolution: a path takes the state of the longest declared path that
    equals it or is its ancestor, else it is visible. Every write grant is an
    exact visible exception (V-2); no declaration adds, widens or narrows the
    write set (V-1), with the one exception decided as CS-ESC-1 (a): an
    absent durable artifact whose granted directory is itself non-visible or
    holds a declared non-visible path is granted as a creation grant for the
    artifact alone (``artifact_creations``), so the directory's masked entries
    are neither shown nor writable. Without ``write_set`` (a phase whose scope
    is not classifiable at the current checkout) V-3 and CS-ESC-1 are left to
    the dispatch, which always classifies.

    Retrieval (slice CX4): every ``retrievable`` declaration whose parent is
    not retrievable is a served root; its exclusions are the outermost
    declarations inside it that are not ``retrievable`` -- ``visible`` ones
    and the write grants inside it in view, ``hidden`` ones hidden -- so the
    sidecar serves exactly the RESEARCHABLE part, and the boundary's
    ``non_visible`` and the served roots come from this one value."""

    if not declarations:
        return ContextView(phase)
    ordered = sorted(declarations, key=lambda item: (_view_path_key(item.path), item.state.value))

    def refuse(name: str, path: str, detail: str) -> None:
        raise ContextViewRefusal(name, phase=phase, path=path, detail=detail)

    if boundary != "bubblewrap":
        refuse(CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, ordered[0].path,
               f"a restricted view exists only under boundary: bubblewrap, and this Run is {boundary}; "
               "it is never run with the full view instead")
    seen: set[str] = set()
    for declaration in ordered:
        if declaration.path in seen:
            refuse(DUPLICATE_VIEW_PATH, declaration.path, "the path is declared more than once for this phase")
        seen.add(declaration.path)
    if git_read_active:
        for declaration in ordered:
            if declaration.state is ViewState.HIDDEN:
                refuse(HIDDEN_PATH_READABLE_THROUGH_GIT_READ, declaration.path,
                       "git_read is active for this phase and would read the path at the Hop base and in "
                       "its history; exclude the phase from git_read.phases or do not declare the path hidden")
    present: list[ViewDeclaration] = []
    absent: list[str] = []
    for declaration in ordered:
        fact = path_facts.get(declaration.path)
        if fact is None:
            raise ValueError(f"internal: no checkout fact for the context_view path {declaration.path!r}")
        if fact.kind is ViewPathKind.UNSUPPORTED:
            refuse(VIEW_PATH_NOT_SUPPORTED, declaration.path,
                   fact.detail or "the path is not a regular file or a real directory reached without a symlink")
        if fact.kind is ViewPathKind.ABSENT:
            if admission:
                refuse(VIEW_PATH_ABSENT, declaration.path, "the path does not exist in the checkout")
            absent.append(declaration.path)
            continue
        present.append(declaration)

    states = {declaration.path: declaration.state for declaration in present}

    def state_of(path: str) -> ViewState:
        candidate = path
        while candidate:
            state = states.get(candidate)
            if state is not None:
                return state
            candidate = _view_parent(candidate)
        return ViewState.VISIBLE

    hidden_or_retrievable = [item for item in present if item.state in NON_VISIBLE_VIEW_STATES]
    artifact_creations: list[str] = []
    file_grants: tuple[str, ...] = ()
    directory_grants: list[str] = []
    creations: tuple[str, ...] = ()
    if write_set is not None:
        file_grants = write_set.files
        directory_grants = list(write_set.directories)
        for artifact, directory in sorted(write_set.artifact_directories):
            if state_of(directory) in NON_VISIBLE_VIEW_STATES or any(
                    _view_inside(item.path, directory) for item in hidden_or_retrievable):
                artifact_creations.append(artifact)
            else:
                directory_grants.append(directory)
        creations = (*write_set.creations, *artifact_creations)
        for declaration in hidden_or_retrievable:
            for granted in file_grants:
                if declaration.path == granted:
                    refuse(VIEW_DECLARATION_INSIDE_WRITE_GRANT, declaration.path,
                           f"the path equals the phase's writable file grant {granted}; narrow the scope or "
                           "the declaration")
            for granted in (*directory_grants, *creations):
                if _view_at_or_inside(declaration.path, granted):
                    refuse(VIEW_DECLARATION_INSIDE_WRITE_GRANT, declaration.path,
                           f"the path is or lies inside the phase's write grant {granted}; narrow the scope or "
                           "the declaration")

    def covered_by_write_grant(path: str) -> bool:
        return path in file_grants or any(_view_at_or_inside(path, granted) for granted in directory_grants)

    non_visible = [item.path for item in hidden_or_retrievable
                   if state_of(_view_parent(item.path)) is ViewState.VISIBLE]
    visible_exceptions = [
        item.path for item in present
        if item.state is ViewState.VISIBLE and state_of(_view_parent(item.path)) in NON_VISIBLE_VIEW_STATES
        and not covered_by_write_grant(item.path)
    ]
    write_paths = (*file_grants, *directory_grants, *creations)
    retrievable = [
        _retrievable_root(item.path, present, write_paths) for item in present
        if item.state is ViewState.RETRIEVABLE and state_of(_view_parent(item.path)) is not ViewState.RETRIEVABLE
    ]
    return ContextView(
        phase=phase,
        declarations=tuple(present),
        non_visible=tuple(sorted(non_visible, key=_view_path_key)),
        visible_exceptions=tuple(sorted(visible_exceptions, key=_view_path_key)),
        absent=tuple(sorted(absent, key=_view_path_key)),
        artifact_creations=tuple(sorted(artifact_creations, key=_view_path_key)),
        retrievable=tuple(sorted(retrievable, key=lambda root: _view_path_key(root.path))),
    )


def _retrievable_root(
    root: str, present: list[ViewDeclaration], write_paths: tuple[str, ...],
) -> RetrievableRoot:
    """The served root ``root`` with its outermost exclusions: the declared
    ``visible`` paths and the write grants inside it (in the view) and the
    declared ``hidden`` paths inside it, each kept only when no other
    exclusion contains it."""
    candidates: dict[str, bool] = {}  # path -> in the view
    for item in present:
        if item.state is not ViewState.RETRIEVABLE and _view_inside(item.path, root):
            candidates[item.path] = item.state is ViewState.VISIBLE
    for granted in write_paths:
        if _view_inside(granted, root):
            # V-3 refuses a hidden declaration at a write grant, so a grant
            # never overrides a hidden candidate here.
            candidates.setdefault(granted, True)
    outermost = [path for path in candidates
                 if not any(other != path and _view_inside(path, other) for other in candidates)]
    ordered = sorted(outermost, key=_view_path_key)
    return RetrievableRoot(
        root,
        excluded_in_view=tuple(path for path in ordered if candidates[path]),
        excluded_hidden=tuple(path for path in ordered if not candidates[path]),
    )
