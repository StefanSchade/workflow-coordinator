"""Installed ``wfc plan`` -- a non-executing preview of a bounded task.

``wfc plan`` never runs a project command, provider, or Git mutation: it
only parses a task document and CLI-supplied fields into the exact BP2b
``ConsumerRequest``/``ConsumerConfig`` shapes, then calls the accepted
``commissioning.compile_commission`` and ``frontdoor.config.resolve_execution``
to preview the Commission bytes and the separately resolved execution
envelope that would later be compiled/resolved for real. Both of those
calls are themselves read-only (no file is written below the repository);
this module adds no further mutation on top of them. It never calls
``frontdoor.verify.verify_commission`` or ``operator.admit_parsed`` -- those
belong to actual admission, not to a preview. There is no durable binding
left behind by this preview: any temporary artifact BP2b's own verification
path once returned no longer exists once that call returns, and nothing
here should be treated as live launch provenance.

Under ``boundary: bubblewrap`` the preview also reads, with ``lstat`` only,
how each phase's writable scope would be granted at the current checkout
(``boundary_scope_report``, the launcher's own
``classify_writable_scope``). An initial phase whose scope the boundary
cannot construct is refused (exit 2), so the preview never presents it as
executable; ``wfc run`` refuses the same constellation before launch. Later
phases are reported only: earlier Hops change the checkout, and every
dispatch re-derives its grant.

A Commission's optional ``context_view`` (CX2 of FTR-WFC-CONTEXT-SCULPTING)
is shown per phase and judged at the current checkout by
``context_view_report``, and any refusal is named (exit 2); ``wfc run``'s
authorization ritual prints and refuses the same before authorization. A
phase with a ``retrievable`` path shows its active retrieval capability
(CX4); its host prerequisites are checked and the snapshot of its served
roots at ``HEAD`` is built in memory through the confined Git runner, so an
unmet prerequisite or an over-large view is refused before authorization. The
plan flags declare no ``context_view``: the key is written in the Consumer
Request YAML that ``wfc run --request`` reads, so a preview built from flags
carries none and prints no such line. The Commission's
``required_service_availability`` (GM-S4a) is written in the same place and
read back from the compiled profile here, so a flag-built preview carries
none of it either.

After the boundary lines, ``render_effective_read_view_lines`` shows per
executing phase what the phase can read at the checkout (QW1 element E2): how
the checkout is exposed under the Run's boundary, each declared development
resource with its reachability class, the ``git_read`` activation and the
``context_view`` state. It is built from the envelope and the compiled
profile alone, is output only, and states as fact only what the adapters and
the boundary verifiably do; the rest is labelled "not guaranteed".

The Consumer Config's optional ``mcp_services`` declaration (GM-S4a of
FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION) is shown per phase by
``render_mcp_service_lines`` with the credential by reference only. It is a
declaration and nothing else: this slice starts, registers and dispatches no
service, and the display says so.

``wfc request`` (``frontdoor/emit_request.py``, D1 Option B) shares every
argument definition and the request-construction/compile path with ``wfc
plan`` through ``add_plan_input_arguments`` and ``resolve_plan_inputs``
below -- it adds only an explicit ``--output`` and overwrite/location
refusals on top. Nothing here is written to by that command: ``wfc plan``
itself still performs no write of any kind.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from ..api_access import ACCESS_API_KEY, API_KEY_FILE_VARIABLE, DEFAULT_ACCESS_SOURCE
from ..commissioning import CommissionError, CompiledCommission, _path, compile_commission
from ..execution_boundary import BoundaryConfigurationError
from ..execution_launcher import (
    BUBBLEWRAP, CREATE_FILE, ScopeEntry, apply_context_view, classify_writable_scope, effective_context_view,
)
from .. import git_read
from .. import retrieval
from ..model import (
    COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS,
    MCP_SERVICES_KEY,
    ContextView,
    ContextViewRefusal,
    ViewDeclaration,
    ViewState,
)
from ..serialization import workflow_profile_from_yaml
from ..git_facts import GitPreflightError, repository_head, repository_identity
from ..operator import (
    GIT_READ_PREREQUISITES, MCP_BRIDGE_PREREQUISITES, RETRIEVAL_PREREQUISITES, GitReadPrerequisiteError,
    OperatorPreflightError, check_git_read_prerequisites, git_read_common_dir, retrieval_snapshot_refusal,
)
from ..resource_plan import DevelopmentEnvironment
from .config import (
    BOUNDARY_SOURCE_DEFAULT, ConsumerConfig, ExecutionEnvelope, consumer_config_from_yaml,
    execution_defaults_from_flags, execution_overrides_from_flags, resolve_execution,
)
from .execution_expectation import ExecutionDifference
from .request import DEGENERATE_EVIDENCE_COMMAND_NAME, ConsumerRequest, consumer_request_from_yaml

DEFAULT_CONFIG_PATH = ".wfc/config.yaml"
DEFAULT_EVIDENCE_TIMEOUT_SECONDS = 900


@dataclass(frozen=True)
class TaskDocument:
    """The parsed, human-authored task description for one `wfc plan` preview."""

    title: str
    body: str
    acceptance: str
    withheld_authority: str
    escalation_default: str
    raw_text: str


_TASK_DOCUMENT_RE = re.compile(
    r"\A#\s+(?P<title>.+?)\s*\n+(?P<body>.*?)"
    r"\n+##\s+Acceptance\s*\n+(?P<acceptance>.*?)"
    r"\n+##\s+Withheld authority\s*\n+(?P<withheld_authority>.*?)"
    r"\n+##\s+Default escalation\s*\n+(?P<escalation_default>.*?)\s*\Z",
    re.DOTALL,
)


def task_document_from_markdown(text: str) -> TaskDocument:
    """Parse the same task-document shape ``commissioning._task_text`` renders.

    This reuses an existing, already-rendered convention rather than
    inventing a new one: ``# <title>`` then a body, then, in order,
    ``## Acceptance``, ``## Withheld authority`` and ``## Default escalation``.
    """

    match = _TASK_DOCUMENT_RE.match(text)
    if not match:
        raise CommissionError(
            "task document must be '# <title>' followed by a body, then "
            "'## Acceptance', '## Withheld authority' and '## Default escalation' "
            "sections, in that order"
        )
    fields = {key: value.strip() for key, value in match.groupdict().items()}
    empty = sorted(key for key, value in fields.items() if not value)
    if empty:
        raise CommissionError(f"task document section(s) must not be empty: {', '.join(empty)}")
    return TaskDocument(raw_text=text, **fields)


def _parse_key_value(item: str, *, flag: str, separator: str = "=") -> tuple[str, str]:
    if separator not in item:
        raise CommissionError(f"{flag} must contain '{separator}', got: {item}")
    key, _, value = item.partition(separator)
    key, value = key.strip(), value.strip()
    if not key or not value:
        raise CommissionError(f"{flag} must be a non-empty KEY{separator}VALUE pair, got: {item}")
    return key, value


def _personas_from_flags(values: list[str]) -> dict[str, str]:
    personas: dict[str, str] = {}
    for item in values:
        role, value = _parse_key_value(item, flag="--persona")
        if role in personas:
            raise CommissionError(f"--persona names role more than once: {role}")
        personas[role] = value
    return personas


def _durable_artifacts_from_flags(values: list[str]) -> dict[str, list[str]]:
    artifacts: dict[str, list[str]] = {}
    for item in values:
        phase, path = _parse_key_value(item, flag="--durable-artifact")
        artifacts.setdefault(phase, []).append(path)
    return artifacts


class _EvidenceSequenceAction(argparse.Action):
    """Collect the three evidence flags into one list in command-line order.

    Grouping has to be positional, because an ordered sequence of gates is
    what the operator is declaring: ``--evidence-command`` opens a gate and
    the ``--evidence-argv``/``--evidence-timeout`` that follow belong to it.
    One shared ordered accumulator is the only way argparse can preserve
    that; the grouping itself is ``evidence_sequence_from_flags``.
    """

    def __call__(self, parser, namespace, values, option_string=None):
        tokens = getattr(namespace, self.dest, None)
        if tokens is None:
            tokens = []
            setattr(namespace, self.dest, tokens)
        tokens.append((option_string, values))


def evidence_sequence_from_flags(
    tokens: list[tuple[str, Any]] | None, *, default_timeout: int
) -> list[dict[str, Any]]:
    """Group the ordered evidence flags into the declared gate sequence.

    Tokens given before any ``--evidence-command`` attach to an implicit
    first gate named ``task-check``, so every command line written before the
    ordered sequence existed keeps its exact meaning (FTR-WFC-EVIDENCE-
    COMMAND-SEQUENCE, Design decision (c)).
    """

    gates: list[dict[str, Any]] = []

    def current() -> dict[str, Any]:
        if not gates:
            gates.append({"name": DEGENERATE_EVIDENCE_COMMAND_NAME, "argv": [], "timeout_seconds": None})
        return gates[-1]

    for option, value in tokens or []:
        if option == "--evidence-command":
            name = str(value).strip()
            if any(gate["name"] == name for gate in gates):
                raise CommissionError(f"--evidence-command names a gate more than once: {name}")
            gates.append({"name": name, "argv": [], "timeout_seconds": None})
        elif option == "--evidence-argv":
            current()["argv"].append(str(value))
        elif option == "--evidence-timeout":
            gate = current()
            if gate["timeout_seconds"] is not None:
                raise CommissionError(
                    f"--evidence-timeout is given more than once for evidence command: {gate['name']}"
                )
            gate["timeout_seconds"] = value
        else:  # pragma: no cover -- argparse never produces another option here
            raise CommissionError(f"unsupported evidence flag: {option}")
    if not gates:
        raise CommissionError("at least one --evidence-argv token is required")
    for gate in gates:
        if not gate["argv"]:
            raise CommissionError(f"evidence command declares no --evidence-argv token: {gate['name']}")
        if gate["timeout_seconds"] is None:
            gate["timeout_seconds"] = default_timeout
    return gates


class PlanInputError(CommissionError):
    """A refusal resolving the shared ``plan``/``request`` CLI inputs."""


def _program_ref_from_flag(value: str) -> tuple[str, str]:
    if "@" not in value:
        raise CommissionError(f"--program must be ID@REVISION, got: {value}")
    program_id, _, revision = value.partition("@")
    if not program_id or not revision:
        raise CommissionError(f"--program must be ID@REVISION, got: {value}")
    return program_id, revision


def _evidence_request_value(evidence: list[dict[str, Any]]) -> Any:
    """Render the declared gate sequence in the admitted form it needs.

    A sequence of exactly one gate named ``task-check`` -- what every pre-O7
    command line declares, however it was spelled -- is written as the
    degenerate ``{argv, timeout_seconds}`` mapping, so such a command line
    still produces a byte-identical Consumer Request and therefore identical
    projected digests. Every other sequence is written as the ordered list.
    The form follows the declared meaning, not the spelling, so two spellings
    of one sequence cannot project two different digests.
    """

    if len(evidence) == 1 and evidence[0]["name"] == DEGENERATE_EVIDENCE_COMMAND_NAME:
        return {"argv": list(evidence[0]["argv"]), "timeout_seconds": evidence[0]["timeout_seconds"]}
    return [
        {"name": gate["name"], "argv": list(gate["argv"]), "timeout_seconds": gate["timeout_seconds"]}
        for gate in evidence
    ]


def consumer_request_from_plan_inputs(
    *, task: TaskDocument, commission_id: str, work_item_id: str, authority_source: str,
    program: str, scope: list[str], personas: list[str], evidence: list[dict[str, Any]],
    max_autonomous_hops: int, durable_artifact: list[str],
    guidance_path: str, guidance_commit: str,
) -> ConsumerRequest:
    """Assemble and strictly re-parse one ``ConsumerRequest`` from plan CLI inputs.

    Building the YAML text and calling ``consumer_request_from_yaml`` (rather
    than constructing the dataclass directly) exercises the identical closed
    BP2b schema a committed request would, including its field-forgery and
    scope refusals.
    """

    program_id, program_revision = _program_ref_from_flag(program)
    request_data = {
        "schema_version": 1,
        "commission_id": commission_id,
        "work_item_id": work_item_id,
        "authority_source": authority_source,
        "program": {"id": program_id, "revision": program_revision},
        "task": {
            "title": task.title, "body": task.body, "acceptance": task.acceptance,
            "withheld_authority": task.withheld_authority, "escalation_default": task.escalation_default,
        },
        "scope": list(scope),
        "personas": _personas_from_flags(personas),
        "evidence": _evidence_request_value(evidence),
        "max_autonomous_hops": max_autonomous_hops,
        "durable_artifacts": _durable_artifacts_from_flags(durable_artifact),
        "guidance": {"path": guidance_path, "source_commit": guidance_commit},
    }
    request_text = yaml.safe_dump(request_data, sort_keys=True, allow_unicode=True)
    return consumer_request_from_yaml(request_text)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class BoundaryScopeReport:
    """How each phase's writable scope would be granted under ``bubblewrap``
    at the current checkout. ``refusal`` is set when the *initial* phase's
    scope cannot be constructed: that is exactly what its first dispatch
    would refuse. A later phase is only reported (``lines``), because the
    Hops before it change the checkout and every dispatch re-derives its
    grant."""

    initial_phase: str
    lines: tuple[str, ...]
    refusal: str | None = None


def boundary_scope_report(
    repository: Path, compiled: CompiledCommission, boundary: str,
) -> BoundaryScopeReport | None:
    """Read-only (``lstat`` only); ``None`` unless ``boundary`` is
    ``bubblewrap``. Uses the launcher's own classification, so this preview
    and the dispatch frame cannot disagree about one checkout state."""
    if boundary != BUBBLEWRAP:
        return None
    phases = yaml.safe_load(compiled.texts[compiled.paths["profile"]])["phases"]
    initial = yaml.safe_load(compiled.texts[compiled.paths["work_item"]])["initial_phase"]
    artifacts = compiled.request.durable_artifacts
    lines: list[str] = []
    refusal: str | None = None
    for phase_key in sorted(phases, key=lambda key: (key != initial, key)):
        try:
            entries = classify_writable_scope(
                repository, tuple(phases[phase_key]["authorized_scope"]), tuple(artifacts.get(phase_key, ())),
            )
        except BoundaryConfigurationError as error:
            if phase_key == initial:
                refusal = (
                    f"execution boundary (bubblewrap) cannot be constructed for the initial phase "
                    f"{phase_key} at the current checkout: {error}"
                )
                lines.append(f"  {phase_key}: REFUSED: {error}")
            else:
                lines.append(
                    f"  {phase_key}: not constructible at the current checkout (re-checked when this "
                    f"phase is dispatched): {error}"
                )
            continue
        lines.extend(f"  {phase_key}: {entry.entry}: {entry.describe()}" for entry in entries)
    return BoundaryScopeReport(initial, tuple(lines), refusal)


def render_boundary_scope_lines(report: BoundaryScopeReport | None) -> list[str]:
    if report is None:
        return []
    return [
        "execution boundary (bubblewrap) writable scope at the current checkout, by phase "
        "(re-derived at every dispatch):",
        *report.lines,
    ]


@dataclass(frozen=True)
class ContextViewReport:
    """The Commission's ``context_view`` per executing phase at the current
    checkout (CX2 of FTR-WFC-CONTEXT-SCULPTING). ``refusal`` names the first
    refused phase: every phase is judged, since a declaration, the boundary
    and ``git_read`` are fixed for the Run and every declared path must exist
    at admission; each dispatch judges its phase again."""

    lines: tuple[str, ...]
    refusal: str | None = None


# The design's wording of the MVP's HIDDEN guarantee (``guarantees``), shown
# whenever a phase declares a hidden path.
HIDDEN_GUARANTEE = (
    "hidden, the MVP guarantee: for one phase of a bubblewrap Run, a path whose effective state is HIDDEN is "
    "unreachable through every channel WFC itself provides inside that Hop -- the filesystem view, the "
    "retrieval sidecar and Git -- and the Commission is refused where the Git read sidecar would reopen it; "
    "it is not protected against content that reaches the Hop through Coordinator-supplied text, through "
    "copies in visible files, through the network or through other phases"
)


def _shown_declaration(declaration: ViewDeclaration) -> str:
    return declaration.path if declaration.reason is None else f'{declaration.path} ("{declaration.reason}")'


def _view_exceptions(view: ContextView, entries: tuple[ScopeEntry, ...] | None) -> list[tuple[str, str]]:
    """(path, label) of every exception inside a non-visible path: the
    declared visible exceptions and the write grants, as the boundary shows
    them (a creation grant at exactly its file)."""
    shown = [(path, "visible") for path in view.visible_exceptions]
    for entry in apply_context_view(entries or (), view):
        path = entry.entry if entry.kind == CREATE_FILE else entry.granted
        if any(path.startswith(f"{root}/") for root in view.non_visible):
            shown.append((path, "writable, created" if entry.kind == CREATE_FILE else "writable"))
    return sorted(shown, key=lambda item: item[0].encode("utf-8"))


def _render_view(view: ContextView, entries: tuple[ScopeEntry, ...] | None) -> str:
    parts: list[str] = []
    for state in (ViewState.RETRIEVABLE, ViewState.HIDDEN, ViewState.VISIBLE):
        declared = [item for item in view.declarations if item.state is state]
        if declared:
            parts.append(f"{state.value} " + ", ".join(_shown_declaration(item) for item in declared))
    exceptions = _view_exceptions(view, entries)
    if view.retrieval_active:
        parts.append(f"retrieval: active (tools: {', '.join(retrieval.TOOLS)})")
    if exceptions:
        parts.append("exceptions: " + ", ".join(f"{path} ({label})" for path, label in exceptions))
    if entries is None:
        parts.append("write exceptions re-derived when this phase is dispatched (its scope is not "
                     "constructible at the current checkout)")
    if any(item.state is ViewState.HIDDEN for item in view.declarations):
        parts.append("git_read: inactive for this phase")
    return "; ".join(parts)


# The line shown whenever some phase has the retrieval capability active
# (CX4): its prerequisites, named as the capability's, not WFC's.
RETRIEVAL_PREREQUISITES_LINE = (
    "retrieval prerequisites (of the activated capability, not of WFC): " + ", ".join(RETRIEVAL_PREREQUISITES))


def retrieval_refusal(repository: Path, views: list[ContextView]) -> str | None:
    """The named refusal of the retrieval capability of ``views`` (the
    phases whose effective view has a retrievable root), or ``None``: first
    its host prerequisites (`operator.check_git_read_prerequisites`, the
    same three), then, per distinct set of served roots, the snapshot at
    ``HEAD`` (`operator.retrieval_snapshot_refusal`). Nothing is checked
    without such a phase."""
    if not views:
        return None
    try:
        check_git_read_prerequisites(git_read_common_dir(repository), capability="the retrieval capability")
    except (GitReadPrerequisiteError, OperatorPreflightError) as error:
        return f"retrieval refused: {error}"
    checked: dict[tuple, str | None] = {}
    for view in views:
        if view.retrievable not in checked:
            checked[view.retrievable] = retrieval_snapshot_refusal(repository, view)
        refused = checked[view.retrievable]
        if refused is not None:
            return f"retrieval refused for phase {view.phase}: the snapshot of its served roots at HEAD: {refused}"
    return None


def context_view_report(repository: Path, compiled: CompiledCommission, configuration) -> ContextViewReport | None:
    """``None`` when no phase of the compiled profile declares a
    ``context_view``, so a Commission without the key is previewed exactly as
    before. Uses the launcher's own classification and `model.effective_view`
    at admission, so ``wfc plan``, ``wfc run``'s authorization and every
    dispatch apply the same rules. Reads the checkout with ``lstat`` only;
    where some phase has a retrievable root, `retrieval_refusal` also checks
    the capability's prerequisites and builds the snapshot in memory through
    the confined Git runner -- nothing is written."""
    profile = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    if not any(phase.context_view for phase in profile.phases.values()):
        return None
    initial = yaml.safe_load(compiled.texts[compiled.paths["work_item"]])["initial_phase"]
    artifacts = compiled.request.durable_artifacts
    lines: list[str] = []
    refusal: str | None = None
    retrieving: list[ContextView] = []
    for phase_key in sorted(profile.phases, key=lambda key: (key != initial, key)):
        phase = profile.phases[phase_key]
        if not phase.context_view:
            lines.append(f"  {phase_key}: none")
            continue
        entries: tuple[ScopeEntry, ...] | None = None
        if configuration.boundary == BUBBLEWRAP:
            try:
                entries = classify_writable_scope(
                    repository, phase.authorized_scope, tuple(artifacts.get(phase_key, ())))
            except BoundaryConfigurationError:
                entries = None  # the boundary scope report names it
        try:
            view = effective_context_view(
                phase=phase_key, declarations=phase.context_view, repository=repository, scope_entries=entries,
                boundary=configuration.boundary, git_read_active=configuration.git_read_active(phase_key),
                admission=True,
            )
        except ContextViewRefusal as error:
            lines.append(f"  {phase_key}: REFUSED: {error}")
            if refusal is None:
                refusal = f"context_view refused: {error}"
            continue
        lines.append(f"  {phase_key}: {_render_view(view, entries)}")
        if view.retrieval_active:
            retrieving.append(view)
    if retrieving:
        lines.append(RETRIEVAL_PREREQUISITES_LINE)
        if refusal is None:
            refusal = retrieval_refusal(repository, retrieving)
    if refusal is None and any(item.state is ViewState.HIDDEN
                               for phase in profile.phases.values() for item in phase.context_view):
        lines.append(HIDDEN_GUARANTEE)
    return ContextViewReport(tuple(lines), refusal)


def render_context_view_lines(report: ContextViewReport | None) -> list[str]:
    """The ``context_view`` lines of ``wfc plan`` and of ``wfc run``'s
    authorization ritual; none without a declaration."""
    if report is None:
        return []
    return ["context_view by phase (Commission; enforced under bubblewrap):", *report.lines]


def render_commission_preview_lines(
    *, header: str, task: TaskDocument, request: ConsumerRequest, config: ConsumerConfig,
    compiled: CompiledCommission, envelope: ExecutionEnvelope,
) -> list[str]:
    """The Commission/envelope preview body shared by ``wfc plan`` and ``wfc
    request`` (D1 Option B) -- everything both commands print identically for
    the same inputs, up to and excluding each command's own closing
    statement. Reused, never duplicated, so the two can never silently drift
    apart on what a given input set projects."""

    lines: list[str] = []
    lines.append(header)
    lines.append(f"program: {request.program.id}@{request.program.revision}")
    lines.append(f"authority_source: {request.authority_source}")
    lines.append("")
    lines.append("Task:")
    lines.append(f"  title: {task.title}")
    lines.append(f"  body: {task.body}")
    lines.append(f"  acceptance: {task.acceptance}")
    lines.append(f"  withheld_authority: {task.withheld_authority}")
    lines.append(f"  escalation_default: {task.escalation_default}")
    lines.append("")
    lines.append(f"scope: {', '.join(request.scope)}")
    lines.append(
        "personas: " + ", ".join(f"{role}={value}" for role, value in sorted(request.personas.items()))
    )
    lines.append(f"max_autonomous_hops: {request.max_autonomous_hops} (config ceiling: {config.max_autonomous_hops})")
    total = sum(command.timeout_seconds for command in request.evidence)
    plural = "" if len(request.evidence) == 1 else "s"
    lines.append(
        f"evidence: {len(request.evidence)} ordered fail-fast command{plural}, "
        f"worst case {total}s in total"
    )
    for position, command in enumerate(request.evidence, start=1):
        lines.append(
            f"  {position}. {command.name}  timeout {command.timeout_seconds}s  "
            f"argv: {' '.join(command.argv)}"
        )
    if request.durable_artifacts:
        lines.append("durable_artifacts:")
        for phase in sorted(request.durable_artifacts):
            lines.append(f"  {phase}: {', '.join(request.durable_artifacts[phase])}")
    lines.append(f"guidance: {request.guidance.path}@{request.guidance.source_commit}")
    lines.append("")
    lines.append(f"projected Commission target directory (not created by plan): {compiled.target_dir}")
    lines.append("projected Commission files (not written by plan):")
    for path in sorted(compiled.texts):
        lines.append(f"  {path}  sha256:{_sha256(compiled.texts[path])}")
    manifest_digest = hashlib.sha256(json.dumps(compiled.manifest, sort_keys=True).encode("utf-8")).hexdigest()
    lines.append(f"projected Commission manifest digest: sha256:{manifest_digest}")
    lines.append("")
    lines.extend(render_boundary_lines(envelope, compiled))
    lines.extend(render_effective_execution_lines(envelope))
    lines.extend(render_development_environment_lines(envelope))
    lines.extend(render_git_read_lines(envelope))
    lines.extend(render_mcp_service_lines(envelope, required_service_availability_by_phase(compiled)))
    lines.append(f"execution envelope digest: sha256:{envelope.digest}")
    lines.append("")
    lines.append(
        "phase roles (authorization only -- a role never selects a model, adapter or "
        "reasoning level):"
    )
    for phase, role in sorted(compiled.phase_roles.items()):
        lines.append(f"  {phase}: {role.value}")
    return lines


def render_effective_execution_lines(envelope: ExecutionEnvelope) -> list[str]:
    """The effective binding of every executing phase, with the layer that
    chose each field. Selection is by phase alone, so this is the whole
    resolved envelope and not a projection of some other keying; naming the
    deciding layer is what keeps a default from being silent. Shared by ``wfc
    plan``/``wfc request`` and the ``wfc run`` authorization ritual, so the
    operator reads the same text in both."""

    lines = [
        "effective execution by phase (separate from the Commission; not published), "
        "with the layer that decided each field:"
    ]
    billed = []
    for phase in sorted(envelope.configuration.phase_bindings):
        binding = envelope.configuration.phase_bindings[phase]
        sources = envelope.sources.get(phase, {})
        shown = [
            ("adapter", binding.adapter), ("model", binding.model), ("reasoning", binding.reasoning),
            ("access", binding.access),
        ]
        if binding.access == ACCESS_API_KEY:
            shown.append(("max_budget_usd", binding.max_budget_usd))
            billed.append(f"{phase} (cap USD {binding.max_budget_usd} per invocation)")
        defaults = {"access": DEFAULT_ACCESS_SOURCE}
        fields = " ".join(
            f"{name}={value} [{sources.get(name, defaults.get(name, 'unknown'))}]" for name, value in shown)
        lines.append(f"  {phase}: {fields}")
    if billed:
        # A billed phase is never a surprise (S2 of FTR-WFC-ANTHROPIC-API-ADAPTER).
        lines.append(
            "API billing: " + ", ".join(billed) + " -- billed per token to the Console organization of "
            f"the key file named by ${API_KEY_FILE_VARIABLE}; the cap stops one invocation on the CLI's "
            "own estimate and can be overshot, it is no Run budget; the only server-side spend control is the "
            "Console's (enforcement untested)")
    return lines


def render_execution_difference_lines(differences: Sequence[ExecutionDifference]) -> list[str]:
    """One line per difference between the accepted execution expectation and
    the resolved envelope: the phase and field (``PHASE.FIELD``), both values
    and both deciding layers, in the vocabulary of
    ``render_effective_execution_lines`` (``value [layer]``). A phase present
    on one side only is one line carrying that side's whole binding. Shared
    by the ``wfc run`` refusal and the announcement of an accepted
    difference, so the operator reads one rendering of both."""

    lines = []
    for difference in differences:
        if difference.field is None:
            accepted = (
                f"accepted {difference.accepted}" if difference.accepted is not None
                else "accepted (phase is not in the accepted expectation)"
            )
            resolved = (
                f"resolved {difference.resolved}" if difference.resolved is not None
                else "resolved (phase is not in this launch)"
            )
        else:
            accepted = f"accepted {_difference_side(difference.accepted, difference.accepted_by)}"
            resolved = f"resolved {_difference_side(difference.resolved, difference.resolved_by)}"
        lines.append(f"  {difference.key}  {accepted}  {resolved}")
    return lines


def _difference_side(value: str | None, layer: str | None) -> str:
    shown = "(not set)" if value is None else value
    return shown if layer is None else f"{shown} [{layer}]"


def _declares_context_view(compiled: CompiledCommission) -> bool:
    """Whether any phase of the compiled profile declares a ``context_view``."""
    profile = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    return any(phase.context_view for phase in profile.phases.values())


def render_boundary_lines(envelope: ExecutionEnvelope, compiled: CompiledCommission | None = None) -> list[str]:
    """The effective execution boundary mode of the Run and where it came
    from -- the Consumer Config's own ``boundary`` key or the absent-key
    default (``direct``) -- and, under ``direct``, each declared capability
    that needs ``bubblewrap`` and therefore does nothing: ``git_read`` and
    ``mcp_services`` (Consumer Config) and, when ``compiled`` is given and a
    phase of its profile declares one, the Commission's ``context_view``,
    which is not silent but refused by name by its own lines
    (``render_context_view_lines``). When ``compiled`` is given the effective
    read view of every executing phase follows
    (``render_effective_read_view_lines``). Nothing here changes what the
    mode resolves to or the envelope bytes: the source is carried beside the
    envelope, never in it. Shared by ``wfc plan``/``wfc request`` and the
    ``wfc run`` authorization ritual, so the operator reads the same text in
    both, before the authorization gesture."""

    lines = _boundary_mode_lines(envelope, compiled)
    if compiled is not None:
        lines.extend(render_effective_read_view_lines(envelope, compiled))
    return lines


# The adapter whose file tools WFC verifiably confines to the checkout in
# both boundary modes (``claude_adapter.py``: ``--restricted`` in ``argv``
# and ``permissions.blockReadsOutsideWorkingDirectories: True`` in
# ``_settings``, neither conditional on the mode).
_CLAUDE_ADAPTER = "claude_cli"

EFFECTIVE_READ_VIEW_HEADER = (
    "effective read view by phase (what each executing phase can read at the checkout; shown only -- it "
    "adds no grant, widens no read and changes no boundary behaviour):"
)


def _checkout_exposure(mode: str, adapter: str) -> str:
    """How one phase's checkout is exposed: from ``execution_boundary.build_argv``
    (bubblewrap: the checkout bound read-only, ``.git`` masked by an empty
    read-only directory or file, write grants as staged or bound paths) and from
    the adapters (the Claude file tools are confined to the working directory
    in both modes; Codex runs its own native sandbox under ``direct``, named
    only in ``codex_adapter.py``)."""
    if mode == BUBBLEWRAP:
        exposure = ("private staged view built by WFC -- read-only except this phase's write grants, "
                    "`.git` empty in it")
        if adapter == _CLAUDE_ADAPTER:
            exposure += "; the Claude file tools are confined to the checkout as well"
        return exposure
    if adapter == _CLAUDE_ADAPTER:
        return ("direct, no WFC view -- the provider's own file tools are confined to the checkout "
                "(Claude `--restricted`, `blockReadsOutsideWorkingDirectories`)")
    return ("direct, no WFC view -- what the provider can read is decided by its own sandbox "
            "(Codex's native sandbox), not verified by WFC: not guaranteed")


def _resource_reach(mode: str, adapter: str) -> str:
    """The reachability class of a declared development resource. Under
    ``bubblewrap`` the view binds it read-only at its own path
    (``build_argv``: ``readable_resource_paths``); the Claude file tools still
    stop at the checkout. Under ``direct`` Claude's generated settings allow
    reading it for the shell only; Codex gets no such translation
    (``01_preparation.adoc``, development resources)."""
    if mode == BUBBLEWRAP:
        note = "; the Claude file tools still stop at the checkout" if adapter == _CLAUDE_ADAPTER else ""
        return f"view-bound (bound read-only at its own path in the view{note})"
    if adapter == _CLAUDE_ADAPTER:
        return "shell only (the Claude file tools are confined to the checkout)"
    return "not guaranteed (WFC builds no view and Codex gets no resource translation under direct)"


def _context_view_state(mode: str, declarations: tuple[ViewDeclaration, ...]) -> str:
    if mode != BUBBLEWRAP:
        return "declared, refused under direct (it needs bubblewrap)"
    hidden = [item for item in declarations if item.state in (ViewState.HIDDEN, ViewState.RETRIEVABLE)]
    if not hidden:
        return "declared, hides nothing"
    exceptions = [item for item in declarations if item.state is ViewState.VISIBLE]
    text = "restricted view -- not shown in it: " + ", ".join(
        f"{_shown_declaration(item)} [{item.state.value}]" for item in hidden)
    if exceptions:
        text += "; visible exceptions: " + ", ".join(_shown_declaration(item) for item in exceptions)
    return text + " (the context_view lines state the effective view at this checkout)"


def render_effective_read_view_lines(envelope: ExecutionEnvelope, compiled: CompiledCommission) -> list[str]:
    """One block per executing phase of what the phase can read at the checkout,
    from values the Run already holds -- the boundary mode and adapter of the
    envelope, the declared development resources, the ``git_read`` activation
    and the Commission's ``context_view`` -- and nothing read from the file
    system. Output only: no grant, ``allowRead`` entry or boundary behaviour
    depends on it.

    What is verified is stated as fact; what the source does not settle is
    labelled "not guaranteed". Untracked and Git-ignored paths (for example the
    staged ``build/wfc/inputs/``) are not hidden by WFC's own view in either
    mode -- ``bubblewrap`` binds the whole working tree but ``.git`` and the
    ``context_view`` paths, and nothing consults Git status -- but whether the
    provider's own file tools list them is a provider property the source does
    not settle, so it is not guaranteed. A phase with no development resource,
    ``git_read`` or ``context_view`` gets exactly three lines, and none of them
    names a mechanism key."""

    configuration = envelope.configuration
    mode = configuration.boundary
    declaration = configuration.development_environment
    profile = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    lines = [EFFECTIVE_READ_VIEW_HEADER]
    for phase in sorted(configuration.phase_bindings):
        adapter = configuration.phase_bindings[phase].adapter
        lines.append(f"  {phase}: checkout root: {_checkout_exposure(mode, adapter)}")
        if mode == BUBBLEWRAP:
            hiding = ("not hidden by WFC's view, which binds the whole working tree but `.git` and any path "
                      "a view restriction hides")
        else:
            hiding = "not hidden by WFC, which builds no view"
        lines.append(
            f"  {phase}: untracked and Git-ignored paths in the checkout (for example build/wfc/inputs/): "
            f"{hiding}; whether the provider's own file tools list them: not guaranteed"
        )
        resources = declaration.resources if declaration is not None and declaration.applies_to(phase) else ()
        git_read_named = configuration.git_read is not None and configuration.git_read.applies_to(phase)
        profile_phase = profile.phases.get(phase)
        view = profile_phase.context_view if profile_phase is not None else ()
        if not (resources or git_read_named or view):
            # No key name here: a Commission declaring none of the mechanisms
            # shows none of their names (tests pin that for git_read and
            # context_view).
            lines.append(f"  {phase}: no development resource, Git read capability or view restriction declared "
                         "for this phase")
            continue
        for item in resources:
            lines.append(
                f"  {phase}: development resource {item.name} ({item.resource_class.value}, read-only): "
                f"{_resource_reach(mode, adapter)}"
            )
        if git_read_named:
            if configuration.git_read_active(phase):
                lines.append(f"  {phase}: git_read: active (tools: {', '.join(git_read.TOOLS)})")
            else:
                lines.append(
                    f"  {phase}: git_read: declared but inert under {mode} (agents run git themselves)")
        if view:
            lines.append(f"  {phase}: context_view: {_context_view_state(mode, view)}")
    return lines


def _boundary_mode_lines(envelope: ExecutionEnvelope, compiled: CompiledCommission | None) -> list[str]:
    """The mode, its source and the capabilities that are inert under ``direct``."""

    configuration = envelope.configuration
    mode = configuration.boundary
    source = envelope.boundary_source or "unknown"
    lines = [
        "execution boundary (one value for the whole Run; set only in the Consumer Config, "
        f"pinned in the execution envelope): {mode} [{source}]"
    ]
    if mode == BUBBLEWRAP:
        lines.append(
            "  bubblewrap: WFC builds the filesystem view each Hop runs in -- the recommended mode for "
            "normal operation"
        )
        return lines
    if source == BOUNDARY_SOURCE_DEFAULT:
        lines.append(
            "  WARNING: the Consumer Config states no `boundary`, so this Run is unisolated (direct) by "
            "the absent-key default, not by a recorded choice. State `boundary: bubblewrap` (recommended) "
            "or `boundary: direct` in the Consumer Config"
        )
    lines.append(
        "  direct: WFC builds no isolation of its own for a Hop; whatever isolation exists is the "
        "provider's and the surrounding environment's, not verified by WFC, and not equivalent to the "
        "provider's native sandbox. Chiefly a debugging option or a deliberately chosen special case; "
        "recommended for normal operation: bubblewrap"
    )
    if configuration.git_read is not None:
        lines.append(
            "  inert under direct: git_read is declared in this Config but needs bubblewrap, so it does "
            "nothing (agents run git themselves)"
        )
    if configuration.mcp_services:
        lines.append(
            f"  inert under direct: {MCP_SERVICES_KEY} is declared in this Config but needs bubblewrap, so "
            "it is pinned and shown only"
        )
    if compiled is not None and _declares_context_view(compiled):
        lines.append(
            "  inert under direct: context_view is declared by this Commission but needs bubblewrap, so "
            "a Run under direct is refused by name (see the context_view lines)"
        )
    return lines


def _budget_text(declaration: DevelopmentEnvironment) -> str:
    parts = []
    if declaration.work_area_budget_mib is not None:
        parts.append(f"{declaration.work_area_budget_mib} MiB")
    if declaration.work_area_budget_files is not None:
        parts.append(f"{declaration.work_area_budget_files} files")
    stated = ", ".join(parts) if parts else "the WFC defaults"
    return f"fresh work area per invocation, budget {stated} (reported, not enforced)"


def render_development_environment_lines(envelope: ExecutionEnvelope) -> list[str]:
    """Per executing phase, the declared development resources (name, class,
    the launch variable naming each path), the work-area budget and the
    ``shared``/``agent_only`` names (FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION
    S6). Names only, no host path or value: those come from the launch
    environment, which ``wfc run`` resolves and checks. Empty when the
    envelope carries no declaration, so an undeclared preview is unchanged."""

    declaration = envelope.configuration.development_environment
    if declaration is None:
        return []
    resources = ", ".join(
        f"{item.name} ({item.resource_class.value}, path from ${item.path_from}, read-only)"
        for item in declaration.resources) or "none"
    shared = ", ".join(name for name, _ in declaration.shared) or "none"
    agent_only = ", ".join(name for name, _ in declaration.agent_only) or "none"
    lines = [
        "development environment by phase (Consumer Config; pinned in the execution envelope):",
    ]
    for phase in sorted(envelope.configuration.phase_bindings):
        if not declaration.applies_to(phase):
            lines.append(f"  {phase}: none (not named in development_environment.phases)")
            continue
        lines.append(f"  {phase}: resources: {resources}")
        lines.append(f"  {phase}: {_budget_text(declaration)}")
        if declaration.path_prepend:
            lines.append(f"  {phase}: path_prepend (the launch PATH must begin with these): "
                         + ", ".join(declaration.path_prepend))
        lines.append(f"  {phase}: shared (must equal the launch environment): {shared}")
        lines.append(f"  {phase}: agent_only: {agent_only}")
    return lines


def render_git_read_lines(envelope: ExecutionEnvelope) -> list[str]:
    """Per executing phase, whether the Git read capability
    (FTR-WFC-GIT-READ-MCP-SIDECAR S3) is active, declared but inert under
    ``direct`` (MD-3), or not declared for the phase; for an active Claude
    phase the launch-profile variant it runs under (MD-10), and, when any
    phase is active, the host prerequisites -- named as the capability's,
    not WFC's (MD-16). Empty when the envelope carries no declaration, so an
    undeclared preview is unchanged. Shared by ``wfc plan``/``wfc request``
    and the ``wfc run`` authorization ritual."""

    configuration = envelope.configuration
    declaration = configuration.git_read
    if declaration is None:
        return []
    lines = ["git_read by phase (Consumer Config; pinned in the execution envelope):"]
    for phase in sorted(configuration.phase_bindings):
        if not declaration.applies_to(phase):
            lines.append(f"  {phase}: git_read: none (not named in git_read.phases)")
        elif not configuration.git_read_active(phase):
            lines.append(f"  {phase}: git_read: declared, inactive under {configuration.boundary}")
        elif configuration.phase_bindings[phase].adapter == "claude_cli":
            lines.append(
                f"  {phase}: git_read: active (tools: {', '.join(git_read.TOOLS)}); Claude launch-profile "
                "variant: without --safe-mode, with --disable-slash-commands, "
                "CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 and CLAUDE_CODE_DISABLE_AUTO_MEMORY=1")
        else:
            lines.append(f"  {phase}: git_read: active (tools: {', '.join(git_read.TOOLS)})")
    if any(configuration.git_read_active(phase) for phase in configuration.phase_bindings):
        lines.append(
            "git_read prerequisites (of the activated capability, not of WFC; checked for its active "
            "phases): " + ", ".join(GIT_READ_PREREQUISITES))
    return lines


def required_service_availability_by_phase(compiled: CompiledCommission) -> dict[str, tuple[str, ...]]:
    """The Commission's required availability per executing phase, read back
    from the compiled profile -- the same bytes a Run is authorized on, not
    the request object. Empty for a Commission without the key."""

    profile = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    return {
        phase_key: phase.required_service_availability
        for phase_key, phase in profile.phases.items()
        if phase.required_service_availability
    }


def render_mcp_service_lines(
    envelope: ExecutionEnvelope, required: Mapping[str, tuple[str, ...]] | None = None,
) -> list[str]:
    """Per executing phase, every declared external MCP service (GM-S4a): the
    operator's facts, the tools the service may contribute, and whether this
    Commission requires the service to be available before the phase's Hop
    starts.

    The credential appears by *reference* only -- the launch-shell variable
    name -- and never its path, its file or its token (MS-2); the address is
    shown as declared, so whether a service lies outside the operator's own
    network is visible (MS-10). Empty when the envelope carries no
    declaration, so an undeclared preview is unchanged. Shared by ``wfc
    plan``/``wfc request`` and the ``wfc run`` authorization ritual.

    Nothing here claims a service is *running*: whether an authorized service
    is delivered is decided by the probe at dispatch, which this display
    cannot anticipate (GM-S4b). The closing lines say what happens then --
    the dispatch-frame facts, the refusals of the availability matrix and the
    one host prerequisite of the activated capability -- and under ``direct``
    the declaration stays inert (MS-11).
    """

    configuration = envelope.configuration
    if not configuration.mcp_services:
        return []
    required = required or {}
    lines = [f"{MCP_SERVICES_KEY} by phase (Consumer Config; pinned in the execution envelope):"]
    for phase in sorted(configuration.phase_bindings):
        for service in configuration.mcp_services:
            label = f"  {phase}: {service.name}:"
            if not service.applies_to(phase):
                lines.append(f"{label} none (not named in {MCP_SERVICES_KEY}.{service.name}.phases)")
                continue
            state = (
                "declared, authorized for this phase" if configuration.boundary == "bubblewrap"
                else f"declared, inactive under {configuration.boundary}"
            )
            if service.name in required.get(phase, ()):
                state += "; the Commission requires it available before this phase's Hop starts"
            lines.append(f"{label} {state}")
            lines.append(
                f"{label} address {service.address}, transport {service.transport}, per-call timeout "
                f"{service.call_timeout_seconds:g}s, arguments: "
                + ("logged in clear beside their digest" if service.log_arguments else "digest only")
                + f", credential by reference from ${service.credential} (the name only -- no path, file "
                "or token is stored, shown or recorded)"
            )
            lines.append(f"{label} tools: {', '.join(service.tools)}")
            if service.pinned_digest is not None:
                lines.append(f"{label} pinned tool-surface digest: sha256:{service.pinned_digest}")
    if configuration.boundary == "bubblewrap":
        lines.append(
            f"{MCP_SERVICES_KEY}: at dispatch each authorized service is probed once; an available one is "
            "registered for that Hop and its tools appear as mcp__<service>__<tool>, an unavailable "
            "optional one is stated as a fact and the Hop runs without it, and a required unavailable, "
            "an unauthorized or an incompatible service refuses the dispatch as not started without "
            "charging a Hop (GM-S4b, the availability matrix)"
        )
        lines.append(
            f"{MCP_SERVICES_KEY} prerequisites (of the activated capability, not of WFC; checked for its "
            "authorized phases): " + ", ".join(MCP_BRIDGE_PREREQUISITES)
        )
    else:
        lines.append(
            f"{MCP_SERVICES_KEY}: declared and pinned only -- under {configuration.boundary} no bridged "
            "service is started, registered or dispatched, and no Hop receives one (MS-11)"
        )
    return lines


def git_read_prerequisite_refusal(repository: Path, configuration) -> str | None:
    """The named refusal of the activated Git read capability's host
    prerequisites (`operator.check_git_read_prerequisites`), or ``None`` when
    they hold. Checked only when some phase has the capability active: no
    declaration, an undeclared phase and ``direct`` check nothing (MD-16)."""

    if not any(configuration.git_read_active(phase) for phase in configuration.phase_bindings):
        return None
    try:
        check_git_read_prerequisites(git_read_common_dir(repository))
    except (GitReadPrerequisiteError, OperatorPreflightError) as error:
        return str(error)
    return None


def render_plan_summary(
    *, task: TaskDocument, request: ConsumerRequest, config: ConsumerConfig,
    compiled: CompiledCommission, envelope: ExecutionEnvelope,
    boundary_scope: BoundaryScopeReport | None = None,
    context_view: ContextViewReport | None = None,
) -> str:
    """Render a deterministic, human-readable preview; nothing here is written."""

    header = f"wfc plan preview -- commission {request.commission_id} / work item {request.work_item_id}"
    lines = render_commission_preview_lines(
        header=header, task=task, request=request, config=config, compiled=compiled, envelope=envelope,
    )
    lines.extend(render_boundary_scope_lines(boundary_scope))
    lines.extend(render_context_view_lines(context_view))
    lines.append("")
    lines.append(
        "NEXT EXPLICIT ACTION: nothing was run or written by this preview -- no project "
        "command, provider, Commission write or Git mutation. Launching a Run is separate, "
        "later work (not part of this preview)."
    )
    return "\n".join(lines) + "\n"


def add_plan_input_arguments(parser: argparse.ArgumentParser) -> None:
    """Every argument ``wfc plan`` and ``wfc request`` (D1 Option B) take in
    common -- the one argument definition each shares, never redefined."""

    parser.add_argument("task", help="path to a '# title' / body / Acceptance / Withheld authority / "
                                      "Default escalation task document")
    parser.add_argument("--repository", default=".", help="consumer repository root (default: current directory)")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH,
                         help=f"Consumer Config path, relative to --repository (default: {DEFAULT_CONFIG_PATH})")
    parser.add_argument("--scope", action="append", default=[], required=True, metavar="PATH",
                         help="repository-relative scope path (repeatable, at least one)")
    parser.add_argument("--commission-id", required=True)
    parser.add_argument("--work-item-id", required=True)
    parser.add_argument("--authority-source", required=True)
    parser.add_argument("--program", required=True, help="ID@REVISION, e.g. simple@v1, robust@v1 or robust@v2")
    parser.add_argument("--persona", action="append", default=[], required=True, metavar="ROLE=PERSONA",
                         help="persona text for one program role (repeatable, one per required role)")
    # One ordered accumulator for the three evidence flags: the gates run in
    # the order declared here, fail-fast, as the pre-launch baseline probe and
    # as the task-check after every Worker Hop.
    parser.add_argument("--evidence-command", action=_EvidenceSequenceAction, dest="evidence_tokens",
                         default=None, metavar="NAME",
                         help="open a new evidence command in the ordered sequence; the "
                              "--evidence-argv/--evidence-timeout that follow belong to it "
                              "(repeatable; name must match [a-z][a-z0-9_-]{0,63})")
    parser.add_argument("--evidence-argv", action=_EvidenceSequenceAction, dest="evidence_tokens",
                         default=None, required=True, metavar="TOKEN",
                         help="one argv token of the evidence command currently open, or of an "
                              "implicit first command named task-check (repeatable, at least one)")
    parser.add_argument("--evidence-timeout", action=_EvidenceSequenceAction, dest="evidence_tokens",
                         default=None, type=int, metavar="SECONDS",
                         help="timeout of the evidence command currently open "
                              f"(default {DEFAULT_EVIDENCE_TIMEOUT_SECONDS}; at most "
                              f"{COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS} per command)")
    parser.add_argument("--max-autonomous-hops", type=int, default=None,
                         help="defaults to the Consumer Config's own ceiling")
    parser.add_argument("--durable-artifact", action="append", default=[], metavar="PHASE=PATH",
                         help="required-artifact path for a review phase (repeatable; robust@v1/robust@v2 only)")
    parser.add_argument("--guidance-path", required=True)
    parser.add_argument("--guidance-commit", default=None,
                         help="40-character pinned commit SHA; defaults to the repository's current HEAD")
    parser.add_argument("--execution-default", action="append", default=[], metavar="FIELD=VALUE",
                         help="one Run-wide execution field (adapter/model/reasoning/access/"
                              "max_budget_usd) for every "
                              "executing phase, above the committed default_execution (repeatable)")
    parser.add_argument("--execution-override", action="append", default=[], metavar="PHASE.FIELD=VALUE",
                         help="one execution field for one executing phase; the highest precedence "
                              "layer (repeatable). PHASE is a program phase, never a workflow role")
    parser.add_argument("--target-dir", default=None,
                         help="defaults to '<governance_dir>/<commission-id>'")


@dataclass(frozen=True)
class ResolvedPlanInputs:
    """Everything ``render_commission_preview_lines`` needs, resolved once
    from the shared CLI inputs -- the one place ``wfc plan`` and ``wfc
    request`` each call, never duplicating the resolution steps."""

    repository: Path
    task: TaskDocument
    request: ConsumerRequest
    config: ConsumerConfig
    compiled: CompiledCommission
    envelope: ExecutionEnvelope
    boundary_scope: BoundaryScopeReport | None = None
    # The named refusal of an active Git read capability's host
    # prerequisites; ``None`` when none is active or they hold.
    git_read_refusal: str | None = None
    # The Commission's context_view per phase (CX2); ``None`` without one.
    context_view: ContextViewReport | None = None


def resolve_plan_inputs(args: argparse.Namespace) -> ResolvedPlanInputs:
    """Resolve the shared ``plan``/``request`` CLI inputs through the exact
    BP2b compile/resolve path, raising ``PlanInputError`` (never printing or
    exiting) on any refusal so each command can prefix it with its own name."""

    try:
        repository = repository_identity(Path(args.repository))
    except GitPreflightError as error:
        raise PlanInputError(str(error)) from error

    try:
        task_text = Path(args.task).read_text(encoding="utf-8")
    except OSError as error:
        raise PlanInputError(f"cannot read task document '{args.task}': {error}") from error

    try:
        _path(args.config, context="--config")
    except CommissionError as error:
        raise PlanInputError(str(error)) from error

    config_path = Path(args.config)
    config_file = repository / config_path
    try:
        config_text = config_file.read_text(encoding="utf-8")
    except OSError as error:
        raise PlanInputError(
            f"cannot read Consumer Config '{config_file}': {error} (run `wfc init` first, or pass --config)"
        ) from error

    try:
        task = task_document_from_markdown(task_text)
        config = consumer_config_from_yaml(config_text)
        guidance_commit = args.guidance_commit or repository_head(repository)
        max_autonomous_hops = args.max_autonomous_hops if args.max_autonomous_hops is not None else config.max_autonomous_hops
        evidence = evidence_sequence_from_flags(
            args.evidence_tokens, default_timeout=DEFAULT_EVIDENCE_TIMEOUT_SECONDS,
        )
        request = consumer_request_from_plan_inputs(
            task=task, commission_id=args.commission_id, work_item_id=args.work_item_id,
            authority_source=args.authority_source, program=args.program, scope=args.scope,
            personas=args.persona, evidence=evidence,
            max_autonomous_hops=max_autonomous_hops, durable_artifact=args.durable_artifact,
            guidance_path=args.guidance_path, guidance_commit=guidance_commit,
        )
        compiled = compile_commission(request, config, repository=repository, target_dir=args.target_dir)
        overrides = execution_overrides_from_flags(args.execution_override)
        defaults = execution_defaults_from_flags(args.execution_default)
        envelope = resolve_execution(config, overrides, tuple(compiled.phase_roles), defaults=defaults)
    except (CommissionError, GitPreflightError) as error:
        raise PlanInputError(str(error)) from error

    return ResolvedPlanInputs(
        repository=repository, task=task, request=request, config=config, compiled=compiled, envelope=envelope,
        boundary_scope=boundary_scope_report(repository, compiled, envelope.configuration.boundary),
        git_read_refusal=git_read_prerequisite_refusal(repository, envelope.configuration),
        context_view=context_view_report(repository, compiled, envelope.configuration),
    )


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="wfc plan",
        description=(
            "Preview a bounded task: parse it and the given fields into a BP2b Consumer "
            "Request/Config, project the Commission bytes and resolve the separate "
            "execution envelope. Entirely read-only: no project command, provider, "
            "Commission write or Git mutation."
        ),
    )
    add_plan_input_arguments(parser)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    try:
        inputs = resolve_plan_inputs(args)
    except PlanInputError as error:
        print(f"wfc plan: {error}", file=sys.stderr)
        return 2
    if inputs.boundary_scope is not None and inputs.boundary_scope.refusal is not None:
        print(f"wfc plan: {inputs.boundary_scope.refusal}", file=sys.stderr)
        return 2
    if inputs.git_read_refusal is not None:
        print(f"wfc plan: {inputs.git_read_refusal}", file=sys.stderr)
        return 2
    if inputs.context_view is not None and inputs.context_view.refusal is not None:
        print(f"wfc plan: {inputs.context_view.refusal}", file=sys.stderr)
        return 2

    print(
        render_plan_summary(
            task=inputs.task, request=inputs.request, config=inputs.config,
            compiled=inputs.compiled, envelope=inputs.envelope, boundary_scope=inputs.boundary_scope,
            context_view=inputs.context_view,
        ),
        end="",
    )
    return 0
