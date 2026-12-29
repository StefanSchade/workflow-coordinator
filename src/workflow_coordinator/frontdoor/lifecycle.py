"""BP4a installed lifecycle controller: ``wfc run`` / ``wfc resume`` / ``wfc status``.

A thin, restartable driver *above* the unchanged engine (``operator.py`` via
its existing bare-flag entry point). This module never duplicates reducer,
Finding, review, routing, adapter, admission (``operator.admit_parsed``) or
``trusted_commit``/``bounded_path_commit`` logic; it only orchestrates the
existing BP2b/BP3 compiler and admission seams, launches the existing engine
as a separate process, and classifies its persisted facts.

Lifecycle order, each step journaled write-ahead (an "intent" record fsynced
before the step's real effect, a completion record after): authorize both
digests once; pre-launch checks; a one-shot baseline probe; the Commission
commit (``git_facts.bounded_path_commit``); ``frontdoor.verify.verify_commission``;
engine launch; wait; classification. ``run`` performs the first authorization;
``resume`` continues an already-authorized checkout purely from journal and
filesystem facts -- it never re-prompts, never recommits, and never resumes
the engine's own Run/Hop/session.

Exactly-once launch cannot always be proven from a dead controller's remains.
Per maintainer decision DG-3 (2026-11-19, Variant B), this module refuses
honestly instead of inventing a guarantee: an unresolved ``launch_intent`` is
always ``uncertain_launch`` and is never launched past, and a free ownership
lock never implies "safe to relaunch" once any launch attempt occurred.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Mapping

from ..commissioning import CommissionError, _path, compile_commission, compiled_required_inputs
from ..evidence import (
    UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES,
    evidence_liveness_path,
    evidence_processes_provably_absent,
)
from ..git_facts import (
    GitPreflightError,
    NewPathCommitIntent,
    TrustedCommitError,
    bounded_path_commit,
    git_lock_files,
    observe_hop,
    observe_repository,
    repository_head,
    repository_identity,
)
from ..hop_journal import (
    PLAN_COMPLETE_ACCEPTED,
    HopRecoveryPlan,
    LiveGitState,
    hop_journal_path,
    plan_hop_recovery,
    read_hop_journal,
)
from ..dispatch_hold import (
    DISPATCH_HOLD_FILENAME,
    TERMINAL_STATUSES as HOLD_TERMINAL_STATUSES,
    HoldRefusal,
    dispatch_hold_projection,
    hold_withholds_dispatch,
)
from ..implementation_identity import implementation_identity, same_authorized_implementation
from ..pacing import INTERVAL_FLAG, interval_refusal
from ..model import DispatchMarker, FindingState, Run, RunStatus
from ..persistence import (
    atomic_write_json,
    atomic_write_text,
    checkpoint_projection,
    load_dispatch_marker,
    read_dispatch_hold,
    write_dispatch_marker,
    write_run_snapshot,
)
from ..reducer import (
    BUDGET_EXTENSION_MAX_PER_CALL,
    DISPATCH_HOLD_STOP_REASON,
    HOP_COMPLETION_RECONCILE_REASON,
    ReductionError,
    budget_extension_total_bound,
    diagnose_budget_extension_amount,
    diagnose_budget_extension_state,
    diagnose_evidence_diagnostic_context_recovery_eligibility,
    diagnose_hold_recovery_eligibility,
    diagnose_mechanical_recovery_eligibility,
    diagnose_quiescent_interruption_recovery_eligibility,
    diagnose_unstarted_continuation_redrive_eligibility,
    extend_hop_budget,
    refuse_degenerate_authority,
    require_reconcile,
    resume_after_dispatch_hold,
    resume_after_evidence_diagnostic_context_stop,
    resume_after_reconcile,
)
from ..serialization import (
    load_run,
    repository_policy_from_yaml,
    run_execution_configuration_from_yaml,
    workflow_profile_from_yaml,
)
from .config import (
    ExecutionEnvelope,
    consumer_config_from_yaml,
    execution_defaults_from_flags,
    execution_overrides_from_flags,
    resolve_execution,
)
from . import postrun, preservation
from .report import one_line
from ..api_access import ACCESS_API_KEY, ApiAccessError, admit_api_key_file
from ..execution_boundary import BoundaryConfigurationError
from ..execution_launcher import check_development_resources, development_resource_locations
from ..operator import check_claude_credential_selectors, check_development_composition, required_inputs_refusal
from ..resource_plan import ResourcePlanError, resolve_development_environment
from .execution_expectation import (
    BINDING_FIELDS, NO_EXPECTATION_STATEMENT, ExecutionDifference, compare, expectation_from_yaml,
    expectation_path_for,
)
from .plan import (
    BoundaryScopeReport, boundary_scope_report, context_view_report, git_read_prerequisite_refusal,
    render_boundary_lines, render_boundary_scope_lines, render_context_view_lines,
    render_development_environment_lines, render_effective_execution_lines, render_execution_difference_lines,
    render_git_read_lines, render_mcp_service_lines, required_service_availability_by_phase,
)
from .journal import (
    CanonicalCheckout,
    Journal,
    JournalError,
    JournalRecord,
    canonical_checkout,
    checkout_directory,
    journal_path,
    query_lock_held,
    release_lock,
    require_disjoint_journal_root,
    state_home,
    try_acquire_lock,
)
from .request import consumer_request_from_yaml
from .verify import verify_commission

DEFAULT_CONFIG_PATH = ".wfc/config.yaml"
DEFAULT_EXECUTABLE = "codex"
DEFAULT_HOP_TIMEOUT_SECONDS = 14400.0
MAX_LAUNCH_ATTEMPTS = 3
#: The ``WFC-Commit-Kind`` trailer value of the Commission commit; its
#: subject is unchanged (``feat(commission): commission ID for WORK_ITEM``).
COMMISSION_COMMIT_KIND = "commission"


def _default_engine_command() -> tuple[str, ...]:
    """The real, installed ``wfc`` console-script entry point.

    ``frontdoor.cli`` has no ``__main__`` guard (it is a library module
    dispatched by that installed script, not a runnable ``-m`` target), so
    the legacy bare-flag path can only be reached by invoking the actual
    installed ``wfc`` script -- the same one documented in
    ``pyproject.toml``'s ``[project.scripts]`` -- found next to the current
    interpreter.
    """

    sibling = Path(sys.executable).parent / "wfc"
    if sibling.is_file():
        return (str(sibling),)
    found = shutil.which("wfc")
    if found:
        return (found,)
    raise RuntimeError("the installed `wfc` console script could not be located")


# ``None`` resolves lazily (at launch time) to the real installed engine via
# ``_default_engine_command``. Tests may set this to a fake engine fixture's
# argv prefix; production code never does.
_ENGINE_COMMAND: tuple[str, ...] | None = None


def _resolve_engine_command() -> tuple[str, ...]:
    return _ENGINE_COMMAND if _ENGINE_COMMAND is not None else _default_engine_command()


EXIT_CODES: dict[str, int] = {
    "completed": 0,
    "awaiting_human": 10,
    "awaiting_human_budget": 11,
    "reconcile_required": 12,
    "stopped": 13,
    "interrupted": 14,
    "engine_active": 15,
    "engine_exited_before_state": 16,
    "uncertain_launch": 17,
    "inconsistent": 18,
    "launch_failed_no_engine": 19,
    "refused_unauthorized": 20,
    "refused_drift": 21,
    "refused_prelaunch": 22,
    "refused_probe": 23,
    "refused_identity_changed": 24,
    "refused_launch_exhausted": 25,
    "refused_active_lifecycle": 26,
    "refused_journal_root": 27,
    "refused_no_lifecycle": 28,
    "not_launched": 29,
    "lifecycle_active": 30,
    "no_lifecycle": 31,
    # B, WI-WFC-RECOVERY-ROUTING-001 (additive; every value above is frozen
    # and unchanged): the regular mechanical-recovery predicate (re-verified
    # against live Run and checkout facts) refused. Never mutates anything;
    # the cached classification this `wfc resume` attempt started from is
    # unaffected and remains the truthful record of the engine's own outcome.
    "refused_not_recoverable": 33,
    # O8, WI-WFC-BETA2-O8-001 (additive; every value above is frozen and
    # unchanged): `wfc extend-budget` refused by name. Never mutates
    # anything; the Run keeps its `awaiting_human_budget` record, its stop
    # reason and every charged Hop.
    "refused_budget_extension": 34,
}

# O8: the outcome of ``wfc extend-budget --preview``. Deliberately *not* an
# ``EXIT_CODES`` entry: that table is the Run-outcome classification
# vocabulary ``wfc report`` must carry a fixed next-human-choice line for,
# and a preview is not a Run outcome -- it writes nothing, is never recorded
# in a ``classified`` journal record, and can therefore never appear in an
# audit or a report. ``cmd_extend_budget`` maps it to exit 0 explicitly.
BUDGET_EXTENSION_PREVIEW_CLASSIFICATION = "budget_extension_preview"

# O10B, WI-WFC-BETA2-O10B-001: the outcome of ``wfc resume --preview``,
# deliberately not an ``EXIT_CODES`` entry for exactly the reason the
# budget-extension preview above is not one either: it writes nothing, takes
# no lock, is never recorded in a ``classified`` journal record and can
# therefore never appear in an audit or a report. ``cmd_resume`` maps it to
# exit 0 explicitly.
RECOVERY_PREVIEW_CLASSIFICATION = "recovery_preview"

# O10B: the two same-Run recovery classes ``wfc resume`` admits, named so
# that a journal record, a printed block and a refusal all say the same
# word. Every stop outside both classes keeps refusing, or no-opping,
# exactly as before -- see ``_diagnose_recovery``.
RECOVERY_CLASS_DURABLE_ARTIFACT = "durable_artifact_anomaly"
RECOVERY_CLASS_QUIESCENT_INTERRUPTION = "quiescent_interruption"

# R-3, WI-WFC-EVIDENCE-RECOVERY-R3-001: the third class, named on the same
# terms. It differs from the two above in three ways and in no others (plan
# 5.7): it needs no free Hop, because completing an accepted Hop invokes no
# agent and charges nothing new; it returns the Run to ``running`` for that
# same pending Hop rather than to ``ready`` (through the engine's own
# ``reducer.resume_pending_hop``, immediately before the reduction that
# requires exactly that state); and it is admitted from the ``interrupted``
# classification as well, for a Hop whose ``hop_accepted`` record verifies.
#
# It shares everything else: live HEAD and worktree re-verified before any
# mutation, unchanged Commission and implementation identity, the ownership
# lock, a journaled intent, ``wfc resume --preview``, and a named refusal
# that mutates nothing. It is reachable only for a phase declaring
# ``evidence_inconclusive: reconcile`` -- S-4, WI-WFC-EVIDENCE-RECOVERY-S4-002:
# every phase of ``robust@v2`` declares it; no other offered program does.
RECOVERY_CLASS_HOP_COMPLETION = "hop_completion"

# FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, slice P1: the dispatch-hold class. A
# Run the engine stopped at the dispatch boundary because a hold was recorded
# (``stop_reason=dispatch_hold_requested`` inside ``awaiting_human``), resumable
# once the hold is withdrawn. Like the durable-artifact class it returns the
# Run to ``ready`` and retires no marker (there is none: a hold is observed
# where no Hop exists); unlike it, the Run is moved by its own pure inverse of
# the stop (``reducer.resume_after_dispatch_hold``), not through a reconcile.
RECOVERY_CLASS_DISPATCH_HOLD = "dispatch_hold"

# HED slice 1, D-HED-4 part 3: the fifth class. A Run the engine stopped at its
# dispatch boundary because the bounded untrusted evidence output of the last
# failed gate does not fit the prompt context budget even at the floor
# (``stop_reason=evidence_diagnostic_context_does_not_fit`` inside
# ``awaiting_human``). It is the dispatch-hold pattern again, not a second
# mechanism: the Run is moved by its own pure inverse of the stop
# (``reducer.resume_after_evidence_diagnostic_context_stop``) back to ``ready``,
# no marker is retired (none exists: the stop precedes any charge), and the
# engine's own next dispatch evaluates the same fit check -- the Front Door does
# not -- so a resume while the cause persists ends in the same stop, with no
# provider call and no Hop charged. Every other element of a recovery (identity,
# HEAD, worktree, budget, ownership lock) is the shared one.
RECOVERY_CLASS_EVIDENCE_DIAGNOSTIC_CONTEXT = "evidence_diagnostic_context"

# BUG-WFC-EXTEND-BUDGET-CONTINUATION-PREFLIGHT-GAP, narrow variant: the sixth
# class. A ``ready`` Run, nothing in flight, that the Coordinator's own
# continuation launch (``wfc extend-budget`` or a mechanical recovery) left
# unstarted because the engine refused before it began. Unlike every class
# above it writes no Run state at all -- the Run is already where the engine
# would put it -- so it has no rollback; ``wfc resume`` only starts the engine
# again, under the shared live-fact re-verification, and the engine's own
# preflight decides again whether it can run.
RECOVERY_CLASS_UNSTARTED_CONTINUATION = "unstarted_continuation"

# The classes whose stop checkpoint a failed continuation launch restores byte
# for byte instead of re-projecting it from the restored Run.
_CHECKPOINT_BYTES_KEPT_CLASSES = frozenset({
    RECOVERY_CLASS_DISPATCH_HOLD, RECOVERY_CLASS_EVIDENCE_DIAGNOSTIC_CONTEXT,
})

# BP6c (additive; every value in EXIT_CODES above is frozen and unchanged):
# the post-classification archive/audit/report step itself refused or
# failed. This is never a ``LifecycleResult.classification`` value -- the
# engine outcome's own classification is reported unchanged, so this stays
# outside EXIT_CODES's classification-keyed domain (which `wfc report`'s
# fixed next-choice table is pinned against, one line per real
# classification). It only ever replaces the *exit code* a caller sees, via
# ``LifecycleResult.postrun_exit_override``.
ARCHIVE_FAILED_EXIT_CODE = 32

_TERMINAL_CLASSIFICATIONS = frozenset({
    "completed", "awaiting_human", "awaiting_human_budget", "reconcile_required",
    "stopped", "interrupted", "engine_exited_before_state",
})


class LifecycleError(RuntimeError):
    """A truthful, step-bounded refusal; never a fabricated guarantee."""

    def __init__(self, message: str, *, classification: str):
        super().__init__(message)
        self.classification = classification


@dataclass(frozen=True)
class LifecycleResult:
    classification: str
    message: str
    run_id: str | None = None
    run_status: str | None = None
    end_head: str | None = None
    state_root: str | None = None
    checkout_state_root: str | None = None
    # BP6c additions: never set by anything upstream of the post-run step,
    # so every existing construction of this dataclass is unaffected.
    postrun_exit_override: int | None = None
    postrun_notice: str | None = None
    postrun_report_text: str | None = None
    # O8: every recorded maintainer Hop-budget extension of this checkout's
    # Run, read from the checkout's own append-only journal, for the
    # report-only ``wfc status`` surface. Empty for every checkout that was
    # never extended, so no existing construction of this dataclass changes.
    budget_extensions: tuple[Mapping[str, Any], ...] = ()
    # O10B: every same-Run recovery actually performed on this checkout, read
    # from the checkout's own append-only journal, for the report-only
    # ``wfc status``/``wfc run``/``wfc resume`` surface. Empty for every
    # checkout that was never recovered, so no existing construction of this
    # dataclass changes.
    recovery_events: tuple[Mapping[str, Any], ...] = ()
    # QW3 (C2): the Findings the stopped Hop proposed, read from the Run's own
    # ``proposed_findings`` for the report-only ``wfc status`` surface. They are
    # observation, not ledger state. Empty for every Run that proposed nothing
    # while stopped, so no existing construction of this dataclass changes.
    proposed_findings: tuple[Mapping[str, Any], ...] = ()
    # FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, P2: the dispatch hold of this
    # checkout's Run (``_dispatch_hold_facts``), read from the live record for
    # the report-only ``wfc status`` surface. ``None`` for every Run that has
    # no hold recorded and was not stopped at one, so no existing construction
    # of this dataclass changes.
    dispatch_hold: Mapping[str, Any] | None = None

    @property
    def exit_code(self) -> int:
        if self.postrun_exit_override is not None:
            return self.postrun_exit_override
        return EXIT_CODES.get(self.classification, 1)


@dataclass(frozen=True)
class RunInputs:
    repository: Path
    config_path: str
    request_path: Path
    target_dir: str | None
    # ``--execution-override PHASE.FIELD=VALUE``: the per-phase layer, keyed
    # by an executing phase of the selected program. Never by a workflow
    # role, which carries authorization only.
    overrides: Mapping[str, Mapping[str, str]]
    executable: str
    hop_timeout_seconds: float
    confirm: Callable[[str, str], bool]
    # ``--execution-default FIELD=VALUE``: the Run-wide layer, above the
    # committed ``default_execution`` and below any per-phase statement.
    execution_defaults: Mapping[str, str] = field(default_factory=dict)
    # Where the launch ritual's human-readable statement of the resolved
    # bindings goes. The CLI passes ``print``; the default discards it, so
    # this controller writes to no stream of its own.
    announce: Callable[[str], None] = lambda _line: None
    # QW5 S3: what the operator said at ``wfc run`` about the execution
    # expectation ``wfc request`` wrote beside the request. Empty by default:
    # the launch then discovers and compares, which is the whole safeguard.
    expectation: ExpectationStatements = field(default_factory=lambda: ExpectationStatements())
    # FTR-WFC-DETERMINISTIC-PACING, C1: the resolved pacing interval, ``None``
    # for no pacing. A Run-wide operating number like ``hop_timeout_seconds``:
    # journalled with the authorization and handed to the engine, never part of
    # the execution envelope or its digest.
    min_dispatch_interval_seconds: float | None = None


# --------------------------------------------------------------------------
# QW5 S3: the execution expectation -- compared, never consumed.
# --------------------------------------------------------------------------

# The bare ``--accept-execution-change``: every ``model`` and ``reasoning``
# difference (Q4). It never admits ``adapter``, ``access``, ``max_budget_usd``
# or a phase present on one side only; those are admitted only by name.
ACCEPT_WHOLESALE = "*"
_WHOLESALE_FIELDS = frozenset({"model", "reasoning"})
_EXPECTED_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class ExpectationStatements:
    """The operator's own statements about the execution expectation.

    ``accept_changes`` -- ``--accept-execution-change``: ``ACCEPT_WHOLESALE``
    and/or ``PHASE.FIELD`` (or ``PHASE`` for a phase present on one side only).
    It states that a difference is intended and is journalled; it replaces no
    authorization. ``ignore`` -- ``--no-execution-expectation``: the artifact
    is not read. ``expected_digest`` -- ``--expect-execution-envelope``: the
    digest-only grade, a gate that never loosens another.
    """

    accept_changes: tuple[str, ...] = ()
    ignore: bool = False
    expected_digest: str | None = None


def accept_changes_from_flags(values: list[str]) -> tuple[str, ...]:
    """Parse ``--accept-execution-change [PHASE.FIELD]`` values, refusing by name
    a statement that could never name a difference."""

    accepted: list[str] = []
    for value in values:
        if value == ACCEPT_WHOLESALE:
            accepted.append(value)
            continue
        phase, dot, field_name = value.partition(".")
        if not phase or (dot and field_name not in BINDING_FIELDS):
            raise LifecycleError(
                "--accept-execution-change takes no value, or PHASE.FIELD with FIELD one of "
                f"{', '.join(BINDING_FIELDS)}, or a PHASE; got: {value}",
                classification="refused_prelaunch",
            )
        accepted.append(value)
    return tuple(dict.fromkeys(accepted))


def expected_digest_from_flag(value: str | None) -> str | None:
    if value is not None and _EXPECTED_DIGEST.fullmatch(value) is None:
        raise LifecycleError(
            f"--expect-execution-envelope must be sha256: followed by 64 lowercase hex digits, got: {value}",
            classification="refused_prelaunch",
        )
    return value


def _refuse_expectation(message: str) -> LifecycleError:
    return LifecycleError(message, classification="refused_drift")


def _read_expectation(path: Path) -> str | None:
    """The sibling's text, ``None`` when there is none. A sibling that exists
    but cannot be read as text is refused, never treated as absent: a damaged
    safeguard must not look like one that was never written."""

    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as error:
        raise _refuse_expectation(
            f"the execution expectation {path.name} exists but cannot be read ({error.__class__.__name__}); "
            "re-emit it with `wfc request --force`, or pass --no-execution-expectation to launch without it"
        ) from error


def _admit_differences(
    differences: tuple[ExecutionDifference, ...], accept_changes: tuple[str, ...],
) -> tuple[list[ExecutionDifference], list[ExecutionDifference]]:
    """Split the differences into those the operator stated are intended and
    the rest. The bare statement admits ``model`` and ``reasoning`` only."""

    named = {item for item in accept_changes if item != ACCEPT_WHOLESALE}
    wholesale = ACCEPT_WHOLESALE in accept_changes
    admitted, remaining = [], []
    for difference in differences:
        if difference.key in named or (wholesale and difference.field in _WHOLESALE_FIELDS):
            admitted.append(difference)
        else:
            remaining.append(difference)
    return admitted, remaining


def _difference_record(difference: ExecutionDifference) -> dict[str, Any]:
    return {
        "key": difference.key, "accepted": difference.accepted, "resolved": difference.resolved,
        "accepted_by": difference.accepted_by, "resolved_by": difference.resolved_by,
    }


def _refusal_for_differences(name: str, remaining: list[ExecutionDifference], admitted: int) -> LifecycleError:
    named_only = [d.key for d in remaining if d.field not in _WHOLESALE_FIELDS]
    count = f"{len(remaining)} difference{'s' if len(remaining) != 1 else ''}"
    if admitted:
        count += f"; {admitted} more accepted by --accept-execution-change"
    lines = [
        "the execution binding accepted for this request is not the one this launch resolved "
        f"({count}, expectation {name}):",
        *render_execution_difference_lines(remaining),
        "Repeat the accepted flags, re-emit with `wfc request --force`, or state the change with "
        "--accept-execution-change.",
    ]
    if named_only:
        lines.append(
            "The bare flag admits only model and reasoning differences; accept the others by name: "
            + " ".join(f"--accept-execution-change {key}" for key in named_only) + "."
        )
    lines.append("Accepting a difference is an operator statement; the launch still needs its own authorization.")
    return _refuse_expectation("\n".join(lines))


def _execution_expectation_gate(inputs: RunInputs, request: Any, envelope: ExecutionEnvelope) -> dict[str, Any]:
    """Discover, compare and, on a difference, refuse -- before every
    pre-launch check, the confirmation, the lock and any Commission write.

    The expectation is read as untrusted comparison data and never reaches
    ``resolve_execution``: it can stop this launch and cannot supply a
    binding. Returns the journalled fact for the ``authorized`` record.
    """

    statements = inputs.expectation
    path = expectation_path_for(inputs.request_path)
    name = path.name
    record: dict[str, Any] = {"source": None, "digest": None, "outcome": "absent"}
    if statements.accept_changes:
        record["accept_statements"] = list(statements.accept_changes)
    announced_unused = list(statements.accept_changes)

    if statements.ignore:
        record["outcome"] = "ignored"
        inputs.announce(
            "execution expectation ignored by --no-execution-expectation: the launched bindings are "
            "not compared with any accepted bindings"
        )
    else:
        text = _read_expectation(path)
        if text is not None:
            try:
                expected = expectation_from_yaml(text)
            except CommissionError as error:
                raise _refuse_expectation(
                    f"the execution expectation {name} is not valid: {error}; re-emit it with "
                    "`wfc request --force`, or pass --no-execution-expectation to launch without it"
                ) from error
            if (expected.commission_id, expected.work_item_id) != (request.commission_id, request.work_item_id):
                raise _refuse_expectation(
                    f"the execution expectation {name} belongs to commission {expected.commission_id} / "
                    f"work item {expected.work_item_id}, not to this request's commission "
                    f"{request.commission_id} / work item {request.work_item_id}: it is a mispaired file; "
                    "re-emit the pair with `wfc request --force`"
                )
            record.update(source=name, digest=expected.envelope_digest)
            differences = compare(expected, envelope)
            if not differences:
                record["outcome"] = "matched"
                inputs.announce(
                    f"accepted execution expectation: matched {len(expected.phase_bindings)} phase bindings "
                    f"({expected.envelope_digest} from {name})"
                )
            else:
                admitted, remaining = _admit_differences(differences, statements.accept_changes)
                if remaining:
                    raise _refusal_for_differences(name, remaining, len(admitted))
                record["outcome"] = "accepted_difference"
                record["accepted_differences"] = [_difference_record(d) for d in admitted]
                used = {d.key for d in admitted}
                wholesale_used = any(d.field in _WHOLESALE_FIELDS for d in admitted)
                announced_unused = [
                    item for item in statements.accept_changes
                    if (not wholesale_used if item == ACCEPT_WHOLESALE else item not in used)
                ]
                inputs.announce(
                    f"execution difference accepted by the operator (--accept-execution-change; it replaces no "
                    f"authorization), {len(admitted)} against {name}:"
                )
                for line in render_execution_difference_lines(admitted):
                    inputs.announce(line)

    if statements.expected_digest is not None:
        record["expected_envelope_digest"] = statements.expected_digest
        resolved_digest = f"sha256:{envelope.digest}"
        if resolved_digest != statements.expected_digest:
            diagnosis = [
                f"the execution envelope this launch resolved ({resolved_digest}) is not the expected one "
                f"({statements.expected_digest}). "
                + (
                    "No expectation file was read, so the accepted side is unavailable for a field-level "
                    "comparison; the resolved side is:"
                    if record["source"] is None else
                    "The resolved side is:"
                ),
                *render_effective_execution_lines(envelope),
                "Repeat the accepted flags, or pass the digest of the envelope you mean to launch.",
            ]
            raise _refuse_expectation("\n".join(diagnosis))
        if record["outcome"] == "absent":
            record["outcome"] = "digest_matched"
        inputs.announce(f"execution envelope matched the expected digest {resolved_digest}")
    elif record["outcome"] == "absent":
        inputs.announce(NO_EXPECTATION_STATEMENT)

    for item in announced_unused:
        inputs.announce(
            "--accept-execution-change "
            + ("(bare)" if item == ACCEPT_WHOLESALE else item)
            + " matched no difference"
        )
    return record


def _fsync_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        os.write(descriptor, text.encode("utf-8"))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _git(repository: Path, *args: str) -> str:
    completed = subprocess.run(("git", "-C", str(repository), *args), text=True, capture_output=True)
    if completed.returncode:
        raise GitPreflightError(completed.stderr.strip() or "Git fact lookup failed")
    return completed.stdout.strip()


def _git_succeeds(repository: Path, *args: str) -> bool:
    return subprocess.run(
        ("git", "-C", str(repository), *args), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ).returncode == 0


def _git_blob_text(repository: Path, revision: str, path: str) -> str:
    """Exact blob text at ``revision:path``, with no trailing-whitespace strip."""

    completed = subprocess.run(
        ("git", "-C", str(repository), "show", f"{revision}:{path}"), text=True, capture_output=True,
    )
    if completed.returncode:
        raise GitPreflightError(completed.stderr.strip() or "Git fact lookup failed")
    return completed.stdout


def _materials_digest(texts: Mapping[str, str], request_file_path: str, request_raw_text: str) -> str:
    materials = dict(texts)
    materials[request_file_path] = request_raw_text
    per_path = {path: hashlib.sha256(text.encode("utf-8")).hexdigest() for path, text in materials.items()}
    return hashlib.sha256(json.dumps(per_path, sort_keys=True).encode("utf-8")).hexdigest()


def _compile(
    repository: Path, config_text: str, request_text: str, *, target_dir: str | None,
    overrides: Mapping[str, Mapping[str, str]], defaults: Mapping[str, str],
) -> tuple[Any, Any, Any, ExecutionEnvelope, str, str]:
    config = consumer_config_from_yaml(config_text)
    request = consumer_request_from_yaml(request_text)
    compiled = compile_commission(request, config, repository=repository, target_dir=target_dir)
    envelope = resolve_execution(config, overrides, tuple(compiled.phase_roles), defaults=defaults)
    request_file_path = f"{compiled.target_dir}/request.yaml"
    digest = _materials_digest(compiled.texts, request_file_path, request.raw_text)
    return request, config, compiled, envelope, request_file_path, digest


def _pinned_envelope_text(checkout_dir: Path, authorized: JournalRecord) -> str:
    try:
        data = (checkout_dir / "commission" / "envelope.yaml").read_bytes()
        text = data.decode("utf-8")
    except (OSError, UnicodeError) as error:
        raise LifecycleError("pinned execution envelope is unavailable or invalid", classification="refused_drift") from error
    if hashlib.sha256(data).hexdigest() != authorized.data["envelope_digest"]:
        raise LifecycleError("execution envelope digest changed since authorization", classification="refused_drift")
    return text


def _pinned_configuration(checkout_dir: Path, authorized: JournalRecord):
    """The pinned envelope, parsed, with a pre-phase-only one refused by name.

    The Front Door only ever writes a phase-keyed (format 2) envelope, so a
    role-keyed one can only come from a checkout authorized before execution
    selection became phase-only. Such a checkout is refused rather than
    reinterpreted: deciding which phase a role's binding meant is exactly the
    silent alteration the authority model forbids. (The engine still *reads*
    the retired shape for an archived Run; see
    ``model.RunExecutionConfiguration``.)

    Every path that can start a provider process on this checkout's pinned
    envelope passes through here, so the refusal cannot be reached around,
    and on each one it lands before that path's first mutation:

    - a fresh first launch, through ``_do_prelaunch`` (``_envelope_adapter``)
      and again at ``_do_verify``;
    - a ``wfc resume`` that re-enters a partially advanced lifecycle, which
      runs neither of those, through ``_advance``'s re-entry guard -- ahead
      of ``_do_commit`` -- and finally at ``_engine_argv``, which also covers
      a bounded no-engine launch retry (``_continue_after_launch``);
    - a continuation of an already-classified Run, through
      ``_continuation_engine_argv``, the seam both continuation callers
      share, plus the pre-mutation check each of them makes
      (``_attempt_mechanical_recovery`` and the recorded budget extension)
      so they refuse by name rather than rewrite the Run and roll it back.

    The digest check in ``_pinned_envelope_text`` is a different question and
    would not catch this: a legacy checkout's recorded digest matches its own
    legacy bytes.
    """

    configuration = run_execution_configuration_from_yaml(_pinned_envelope_text(checkout_dir, authorized))
    if configuration.schema_version != 2 or not configuration.phase_bindings:
        raise LifecycleError(
            "this checkout was authorized with a role-keyed execution envelope (format "
            f"{configuration.schema_version}), which this Runtime no longer launches: execution "
            "selection is phase-only. Authorize the Commission again with `wfc run` (its bindings "
            "come from default_execution/phase_execution and the --execution-default/"
            "--execution-override flags)",
            classification="refused_drift",
        )
    return configuration


def _cached_commission(repository: Path, checkout_dir: Path, authorized: JournalRecord):
    commission_dir = checkout_dir / "commission"
    request = consumer_request_from_yaml((commission_dir / "request.yaml").read_text(encoding="utf-8"))
    config = consumer_config_from_yaml((commission_dir / "config.yaml").read_text(encoding="utf-8"))
    compiled = compile_commission(request, config, repository=repository, target_dir=authorized.data["target_dir"])
    return request, compiled


# --------------------------------------------------------------------------
# Step 1: authorization (``run`` only).
# --------------------------------------------------------------------------

NO_WRITABLE_SCOPE_CLASSIFICATION_LINE = (
    "execution boundary (direct): no writable-scope classification applies under `direct`; "
    "`bubblewrap` classifies each writable scope entry"
)


def _initial_phase_scope_lines(report: BoundaryScopeReport | None) -> list[str]:
    """B5-C1: how each entry of the *initial* phase's writable scope would be
    granted at this checkout -- the phase ``_refuse_unconstructible_initial_boundary``
    judges -- in the exact per-entry wording ``wfc plan`` prints
    (``render_boundary_scope_lines``), from the report ``wfc plan`` builds.
    Output only: it checks and refuses nothing; the refusal stays where it was.
    Later phases are re-derived at their own dispatch and shown by ``wfc plan``.
    Under ``direct`` there is no report, and one line says so."""

    if report is None:
        return [NO_WRITABLE_SCOPE_CLASSIFICATION_LINE]
    prefix = f"  {report.initial_phase}: "
    initial_only = replace(report, lines=tuple(line for line in report.lines if line.startswith(prefix)))
    return [
        *render_boundary_scope_lines(initial_only),
        f"  (initial phase {report.initial_phase} only; `wfc plan` shows every phase)",
    ]


def _authorize(inputs: RunInputs, checkout_dir: Path, journal: Journal) -> tuple[JournalRecord, Any]:
    # O2(a): the same A1-normalized, repository-relative shape
    # ``verify_commission`` re-checks post-commit (``frontdoor/verify.py``,
    # via ``commissioning._path``), checked here before authorization
    # instead -- the input either passes this identical shape check or is
    # refused now, not after a Commission commit, as ``inconsistent``.
    _path(inputs.config_path, context="--config")
    request_text = inputs.request_path.read_text(encoding="utf-8")
    config_text = (inputs.repository / inputs.config_path).read_text(encoding="utf-8")
    request_1, _, compiled, envelope, request_file_path, commission_digest = _compile(
        inputs.repository, config_text, request_text, target_dir=inputs.target_dir,
        overrides=inputs.overrides, defaults=inputs.execution_defaults,
    )
    # The launch ritual states what it is about to launch, in the exact text
    # ``wfc plan`` printed for the same inputs: the human authorizes bindings
    # they can read, not only a digest. A development declaration (S6) is
    # repeated with its paths resolved and its store-selection checks run
    # against this launch environment; a refusal lands before authorization.
    # The execution boundary mode and where it came from (the Config key or
    # the absent-key default) come first, so an unisolated Run is never one
    # the operator did not see.
    for line in render_boundary_lines(envelope, compiled):
        inputs.announce(line)
    # B5-C1: how each entry of the initial phase's writable scope will be
    # granted (the phase `_refuse_unconstructible_initial_boundary` judges),
    # computed here with one call, as the read-view report is computed further
    # below; shown only -- the refusal, if any, still lands at pre-launch.
    for line in _initial_phase_scope_lines(
        boundary_scope_report(inputs.repository, compiled, envelope.configuration.boundary),
    ):
        inputs.announce(line)
    for line in render_effective_execution_lines(envelope):
        inputs.announce(line)
    for line in render_development_environment_lines(envelope):
        inputs.announce(line)
    for line in render_git_read_lines(envelope):
        inputs.announce(line)
    # GM-S4a: the declared external MCP services per phase, with the
    # Commission's required availability, exactly as `wfc plan` shows them --
    # credential by reference only. Nothing of the capability is started,
    # registered or dispatched, so there is nothing to check here beyond the
    # plan-time refusals `_compile` already raised.
    for line in render_mcp_service_lines(envelope, required_service_availability_by_phase(compiled)):
        inputs.announce(line)
    # QW5 S3: the accepted execution expectation beside the request, if any,
    # is compared with the bindings just announced -- never consumed -- and a
    # difference refuses here: after the operator could read both sides, and
    # before every environment check below, the confirmation, the lock and
    # the Commission write. ``--yes`` therefore cannot wave a drift through.
    expectation_fact = _execution_expectation_gate(inputs, request_1, envelope)
    # CX2 of FTR-WFC-CONTEXT-SCULPTING: the Commission's context_view per
    # phase at this checkout, as `wfc plan` shows it; a refusal (a `direct`
    # Run, `hidden` with active `git_read`, an absent or unsupported path, a
    # declaration inside a write grant; with a `retrievable` path (CX4) an
    # unmet prerequisite of the retrieval capability or a refused snapshot
    # of its served roots) lands here, before authorization. Nothing is
    # printed or checked without the key.
    context_view = context_view_report(inputs.repository, compiled, envelope.configuration)
    for line in render_context_view_lines(context_view):
        inputs.announce(line)
    if context_view is not None and context_view.refusal is not None:
        raise LifecycleError(context_view.refusal, classification="refused_prelaunch")
    # QW1 E1: a Commission's ``required_inputs`` not all readable in this
    # checkout now is refused by name here, before the confirmation, the lock
    # and any write -- the same one judgement (`required_inputs_refusal`) the
    # pre-launch step and every dispatch apply. Nothing is read without the key.
    if request_1.required_inputs:
        required_refusal = required_inputs_refusal(inputs.repository, compiled_required_inputs(compiled))
        if required_refusal is not None:
            raise LifecycleError(required_refusal, classification="refused_prelaunch")
    refuse_git_read_prerequisites_prelaunch(envelope.configuration, repository=inputs.repository)
    refuse_credential_selectors_prelaunch(envelope.configuration)
    refuse_unadmissible_api_key_file_prelaunch(envelope.configuration, repository=inputs.repository,
                                               run_state=checkout_dir)
    for line in development_prelaunch_lines(envelope.configuration, repository=inputs.repository,
                                            run_state=checkout_dir):
        inputs.announce(line)
    if not inputs.confirm(commission_digest, envelope.digest):
        raise LifecycleError("authorization refused", classification="refused_unauthorized")

    # Re-derive both digests once more right after authorization is granted:
    # a real gap (an interactive prompt, or a scripted caller racing an edit)
    # must never let a human approve one Commission and silently launch a
    # different one.
    request_text_2 = inputs.request_path.read_text(encoding="utf-8")
    config_text_2 = (inputs.repository / inputs.config_path).read_text(encoding="utf-8")
    request, config, compiled_2, envelope_2, request_file_path_2, commission_digest_2 = _compile(
        inputs.repository, config_text_2, request_text_2, target_dir=inputs.target_dir,
        overrides=inputs.overrides, defaults=inputs.execution_defaults,
    )
    if commission_digest_2 != commission_digest or envelope_2.digest != envelope.digest:
        raise LifecycleError(
            "commission digest drifted between plan and authorization", classification="refused_drift",
        )

    lock = try_acquire_lock(checkout_dir)
    if lock is None:
        raise LifecycleError(
            "active lifecycle already running for this checkout", classification="refused_prelaunch",
        )
    try:
        base_head = repository_head(inputs.repository)
        commission_dir = checkout_dir / "commission"
        _fsync_write_text(commission_dir / "request.yaml", request_text_2)
        _fsync_write_text(commission_dir / "config.yaml", config_text_2)
        _fsync_write_text(commission_dir / "envelope.yaml", envelope_2.text)
        journal.append("authorize_intent", {
            "commission_digest": commission_digest_2, "envelope_digest": envelope_2.digest,
        })
        record = journal.append("authorized", {
            "commission_digest": commission_digest_2, "envelope_digest": envelope_2.digest,
            "target_dir": compiled_2.target_dir, "overrides": dict(inputs.overrides),
            "execution_defaults": dict(inputs.execution_defaults),
            "execution_expectation": expectation_fact,
            "request_file_path": request_file_path_2, "config_path": inputs.config_path,
            "commission_id": request.commission_id, "work_item_id": request.work_item_id,
            "executable_argument": inputs.executable, "hop_timeout_seconds": inputs.hop_timeout_seconds,
            "base_head": base_head,
            "engine_state_root": str(checkout_dir / "engine-state"),
            # Only when an interval resolved, so an unpaced authorization is
            # journalled byte-for-byte as before.
            **(
                {} if inputs.min_dispatch_interval_seconds is None
                else {"min_dispatch_interval_seconds": inputs.min_dispatch_interval_seconds}
            ),
        })
    except Exception:
        release_lock(lock)
        raise
    return record, lock


# --------------------------------------------------------------------------
# Step 2: pre-launch checks.
# --------------------------------------------------------------------------

def _resolve_executable(executable: str) -> str:
    if os.path.isabs(executable) or os.sep in executable:
        return str(Path(executable).resolve())
    found = shutil.which(executable)
    if found is None:
        raise LifecycleError(f"provider executable is not resolvable on PATH: {executable}", classification="refused_prelaunch")
    return found


# O2(b): each adapter's own known provider binary name -- the same bare
# names already defaulted elsewhere (``DEFAULT_EXECUTABLE``, the adapters'
# own ``executable`` defaults). Used only to catch an *unambiguous* mismatch;
# never widened into a registry of acceptable names.
_ADAPTER_KNOWN_BASENAME = {"codex_cli": "codex", "claude_cli": "claude"}


def _envelope_adapter(checkout_dir: Path, authorized: JournalRecord) -> str:
    """The single adapter the authorized envelope resolved to.

    ``resolve_execution`` already refuses a mixed-adapter envelope, so every
    phase binding names the same adapter; any one of them is representative.
    """

    return next(iter(_pinned_configuration(checkout_dir, authorized).phase_bindings.values())).adapter


def _refuse_cross_adapter_executable_mismatch(executable_argument: str, executable_path: str, adapter: str) -> None:
    """Refuse only an unambiguous cross-adapter ``--executable``, by name.

    Never an explicit path (absolute or containing a separator) and never an
    unrecognized bare name -- both stay launchable, so a legitimate provider
    wrapper is never blocked (BUG-WFC-PRELAUNCH-REFUSAL-ERGONOMICS (b)).
    """

    if os.path.isabs(executable_argument) or os.sep in executable_argument:
        return
    basename = os.path.basename(executable_path)
    other_basenames = {name for other, name in _ADAPTER_KNOWN_BASENAME.items() if other != adapter}
    if basename in other_basenames:
        raise LifecycleError(
            f"--executable resolved to '{basename}', the known binary of a different adapter than "
            f"this envelope's '{adapter}'; pass the executable for '{adapter}' or an explicit path",
            classification="refused_prelaunch",
        )


def _refuse_unconstructible_initial_boundary(repository: Path, checkout_dir: Path, authorized: JournalRecord) -> None:
    """Under ``boundary: bubblewrap``, refuse before the Commission commit and
    the engine launch when the initial phase's writable scope is a
    constellation the boundary cannot construct at the clean authorized
    baseline (the very refusal its first dispatch would otherwise reach after
    a Run exists). Read-only; the same classification ``wfc plan`` reports.
    Later phases are not judged here: earlier Hops change the checkout, and
    every dispatch re-derives its grant."""

    configuration = _pinned_configuration(checkout_dir, authorized)
    if configuration.boundary == "direct":
        return
    _, compiled = _cached_commission(repository, checkout_dir, authorized)
    report = boundary_scope_report(repository, compiled, configuration.boundary)
    if report is not None and report.refusal is not None:
        raise LifecycleError(report.refusal, classification="refused_prelaunch")


def _refuse_absent_required_inputs(repository: Path, checkout_dir: Path, authorized: JournalRecord) -> None:
    """QW1 E1: refuse by name, before the Commission commit and the engine
    launch, a Commission whose ``required_inputs`` are not all readable in
    this checkout now (absent, not a regular file or a real directory, or
    outside the checkout). `_authorize` has already judged them before the
    confirmation; this repeats it for a lifecycle resumed after that point or
    a staged (ignored) input removed since. Read-only; the engine re-checks
    the executing phase's inputs before every dispatch. Nothing is read
    without the key."""

    pinned = consumer_request_from_yaml((checkout_dir / "commission" / "request.yaml").read_text(encoding="utf-8"))
    if not pinned.required_inputs:
        return
    _, compiled = _cached_commission(repository, checkout_dir, authorized)
    refusal = required_inputs_refusal(repository, compiled_required_inputs(compiled))
    if refusal is not None:
        raise LifecycleError(refusal, classification="refused_prelaunch")


def refuse_git_read_prerequisites_prelaunch(configuration, *, repository: Path) -> None:
    """When some phase has the Git read capability active
    (FTR-WFC-GIT-READ-MCP-SIDECAR S3), refuse by name before authorization
    and before the Commission commit a host that does not meet the
    capability's prerequisites (no system ``python3`` in the view, Git older
    than 2.45, alternates); the dispatch frame re-checks at every dispatch.
    Nothing is checked when no phase has it active (MD-16). A
    ``refused_prelaunch`` ``LifecycleError``."""

    refusal = git_read_prerequisite_refusal(repository, configuration)
    if refusal is not None:
        raise LifecycleError(refusal, classification="refused_prelaunch")


def refuse_credential_selectors_prelaunch(
    configuration, *, environ: Mapping[str, str] | None = None,
) -> None:
    """Refuse by name a Claude credential selector or ``WFC_ANTHROPIC_*`` name
    in the launch environment's ``WFC_CLAUDE_EXTRA_ENV_NAMES`` when any phase
    binds the Claude adapter (`operator.check_claude_credential_selectors`),
    before authorization and before the Commission commit. A
    ``refused_prelaunch`` ``LifecycleError`` naming the entry."""

    environment = os.environ if environ is None else environ
    for adapter in sorted({binding.adapter for binding in configuration.phase_bindings.values()}):
        try:
            check_claude_credential_selectors(adapter=adapter, environ=environment)
        except ResourcePlanError as error:
            raise LifecycleError(
                f"the Claude provider environment is refused: {error}", classification="refused_prelaunch",
            ) from error


def refuse_unadmissible_api_key_file_prelaunch(
    configuration, *, repository: Path, run_state: Path, environ: Mapping[str, str] | None = None,
) -> None:
    """When any phase is ``access: api_key``, admit the launch environment's
    ``WFC_ANTHROPIC_API_KEY_FILE`` by its metadata alone
    (`api_access.admit_api_key_file`) before authorization and before the
    Commission commit; the engine re-checks it at every dispatch with the
    Run's own locations. A ``refused_prelaunch`` ``LifecycleError`` naming
    the variable, never the path."""

    if not any(binding.access == ACCESS_API_KEY for binding in configuration.phase_bindings.values()):
        return
    environment = os.environ if environ is None else environ
    protected, _ = development_resource_locations(repository=repository, run_state=run_state,
                                                  environ=environment)
    try:
        admit_api_key_file(environment, protected=protected)
    except ApiAccessError as error:
        raise LifecycleError(f"the API key file is refused: {error}", classification="refused_prelaunch") from error


def development_prelaunch_lines(
    configuration, *, repository: Path, run_state: Path, environ: Mapping[str, str] | None = None,
) -> list[str]:
    """The pre-launch check of a development declaration (S6): resolve it
    against the launch environment the gates and the engine inherit, refuse
    a variable each receiving phase's adapter composition already owns
    (`operator.check_development_composition`), check
    every resource against the I-2 list the Front Door can see (the engine
    re-checks with the Run's own locations at every dispatch) and return the
    resolved paths and the store-selection outcomes. A refusal is a
    ``refused_prelaunch`` ``LifecycleError`` naming the resource, variable or
    entry. Empty when nothing is declared."""

    declaration = configuration.development_environment
    if declaration is None:
        return []
    environment = os.environ if environ is None else environ
    receiving = [phase for phase in sorted(configuration.phase_bindings) if declaration.applies_to(phase)]
    if not receiving:
        return []
    try:
        plan = resolve_development_environment(declaration, phase=receiving[0], launch_environment=environment)
        for phase in receiving:
            check_development_composition(plan, adapter=configuration.phase_bindings[phase].adapter,
                                          mode=configuration.boundary, environ=environment)
        authentication = environment.get("WFC_BOUNDARY_AUTHENTICATION_PATH")
        identities = check_development_resources(
            tuple((item.name, Path(str(item.path))) for item in plan.resources),
            repository=repository, run_state=run_state,
            authentication_path=Path(authentication) if authentication else None, environ=environment,
        )
    except (ResourcePlanError, BoundaryConfigurationError) as error:
        raise LifecycleError(
            f"the development environment cannot be provided from this launch environment: {error}",
            classification="refused_prelaunch",
        ) from error
    lines = [
        "development resources resolved against this launch environment (phases "
        f"{', '.join(receiving)}; re-checked at every dispatch):",
    ]
    for item in plan.resources:
        kind = identities[Path(str(item.path))]["kind"]
        lines.append(f"  {item.name}: {item.path} ({kind}, from ${item.path_from}, read-only)")
    lines.extend(f"  {check.describe()}" for check in plan.checks)
    return lines


def _refuse_unprovidable_development(repository: Path, checkout_dir: Path, authorized: JournalRecord) -> None:
    """The same check at pre-launch, against the pinned envelope, so a
    launch environment changed since authorization is refused before the
    Commission commit and the engine launch."""

    development_prelaunch_lines(_pinned_configuration(checkout_dir, authorized), repository=repository,
                                run_state=checkout_dir)


def _do_prelaunch(repository: Path, checkout_dir: Path, journal: Journal, authorized: JournalRecord) -> JournalRecord:
    journal.append("prelaunch_intent", {})

    executable_argument = authorized.data["executable_argument"]
    executable_path = _resolve_executable(executable_argument)
    if not os.path.isfile(executable_path) or not os.access(executable_path, os.X_OK):
        raise LifecycleError(
            f"provider executable does not exist or is not executable: {executable_path}",
            classification="refused_prelaunch",
        )
    _refuse_cross_adapter_executable_mismatch(
        executable_argument, executable_path, _envelope_adapter(checkout_dir, authorized),
    )
    executable_sha256 = hashlib.sha256(Path(executable_path).read_bytes()).hexdigest()
    package_identity = implementation_identity()

    checkout = canonical_checkout(repository)
    require_disjoint_journal_root(state_home(), checkout)

    facts = observe_repository(repository)
    if facts.head != authorized.data["base_head"]:
        raise LifecycleError("repository HEAD moved since authorization", classification="refused_prelaunch")
    if not facts.clean or facts.unresolved_submodules:
        raise LifecycleError("repository worktree is not clean at the authorized baseline", classification="refused_prelaunch")

    engine_state_root = Path(authorized.data["engine_state_root"])
    if engine_state_root.exists():
        raise LifecycleError("engine state root already exists", classification="refused_prelaunch")
    _refuse_unconstructible_initial_boundary(repository, checkout_dir, authorized)
    _refuse_absent_required_inputs(repository, checkout_dir, authorized)
    refuse_git_read_prerequisites_prelaunch(_pinned_configuration(checkout_dir, authorized), repository=repository)
    refuse_credential_selectors_prelaunch(_pinned_configuration(checkout_dir, authorized))
    refuse_unadmissible_api_key_file_prelaunch(_pinned_configuration(checkout_dir, authorized),
                                               repository=repository, run_state=checkout_dir)
    _refuse_unprovidable_development(repository, checkout_dir, authorized)

    return journal.append("prelaunch_passed", {
        "executable_path": executable_path, "executable_sha256": executable_sha256,
        "package_identity": package_identity, "head": facts.head,
        "engine_state_root": str(engine_state_root),
    })


def _verify_identities_unchanged(prelaunch: JournalRecord) -> None:
    # Only the authorization-relevant identity (version, tree digest, resource
    # digests) is compared; a moved ``source_commit`` is provenance, not a change
    # of the authorized implementation.
    current_identity = implementation_identity()
    if not same_authorized_implementation(prelaunch.data["package_identity"], current_identity):
        raise LifecycleError(
            "package implementation identity changed since authorization", classification="refused_identity_changed",
        )
    executable_path = prelaunch.data["executable_path"]
    try:
        digest = hashlib.sha256(Path(executable_path).read_bytes()).hexdigest()
    except OSError as error:
        raise LifecycleError(
            f"provider executable is no longer available: {error}", classification="refused_prelaunch",
        ) from error
    if digest != prelaunch.data["executable_sha256"]:
        raise LifecycleError(
            "provider executable changed since authorization", classification="refused_identity_changed",
        )


# --------------------------------------------------------------------------
# Step 3: the one-shot baseline probe.
# --------------------------------------------------------------------------

def _bounded_untrusted_tail(stdout: bytes, stderr: bytes) -> str:
    """The already-captured probe output, bounded and labelled untrusted.

    Reuses the in-Hop evidence path's own limit
    (``evidence.UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES``) rather than
    choosing a new one. Printed only, as part of a refusal message: nothing
    here is written to disk or to any journal/evidence record
    (BUG-WFC-PRELAUNCH-REFUSAL-ERGONOMICS (c)).
    """

    limit = UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES

    def rendered(label: str, value: bytes) -> str:
        tail = value[-limit:]
        notice = f" (showing the last {limit} of {len(value)} bytes)" if len(value) > limit else ""
        return f"{label} tail, untrusted{notice}:\n{tail.decode('utf-8', 'backslashreplace')}"

    return rendered("stdout", stdout) + "\n" + rendered("stderr", stderr)


def _do_probe(repository: Path, checkout_dir: Path, journal: Journal, authorized: JournalRecord) -> JournalRecord:
    journal.append("probe_intent", {})

    facts_before = observe_repository(repository)
    if facts_before.head != authorized.data["base_head"] or not facts_before.clean or facts_before.unresolved_submodules:
        raise LifecycleError("repository is not at the clean authorized baseline", classification="refused_prelaunch")

    request_text = (checkout_dir / "commission" / "request.yaml").read_text(encoding="utf-8")
    request = consumer_request_from_yaml(request_text)
    # The whole declared sequence, in declared order, fail-fast, with each
    # command's own timeout: exactly what the Coordinator will run as the
    # task-check after every Worker Hop. A probe over only a cheap prefix
    # would admit a Run whose first Hop fails the task-check for a reason
    # that was already there (FTR-WFC-EVIDENCE-COMMAND-SEQUENCE, Design
    # decision (d)). Every refusal names the command it belongs to.
    for command in request.evidence:
        try:
            completed = subprocess.run(
                list(command.argv), cwd=str(repository), timeout=command.timeout_seconds,
                capture_output=True,
            )
        except subprocess.TimeoutExpired as error:
            raise LifecycleError(
                f"baseline probe command '{command.name}' timed out; no provider ran: {error}",
                classification="refused_probe",
            ) from error
        except OSError as error:
            raise LifecycleError(
                f"baseline probe command '{command.name}' is unresolvable; no provider ran: {error}",
                classification="refused_probe",
            ) from error

        facts_after = observe_repository(repository)
        if completed.returncode != 0:
            raise LifecycleError(
                f"baseline probe command '{command.name}' failed with exit code "
                f"{completed.returncode}; no provider ran\n"
                + _bounded_untrusted_tail(completed.stdout, completed.stderr),
                classification="refused_probe",
            )
        if facts_after.head != facts_before.head or not facts_after.clean or facts_after.unresolved_submodules:
            changed = sorted({*facts_after.tracked_changes, *facts_after.untracked_changes})
            raise LifecycleError(
                f"baseline probe command '{command.name}' mutated the repository; no provider ran "
                f"(changed: {', '.join(changed) or 'HEAD moved'})",
                classification="refused_probe",
            )
    return journal.append("probe_passed", {"commands": [command.name for command in request.evidence]})


# --------------------------------------------------------------------------
# Step 4: the Commission commit.
# --------------------------------------------------------------------------

def _try_adopt_commit(
    repository: Path, base_head: str, expected_paths: tuple[str, ...], expected_subject: str,
    expected_texts: Mapping[str, str],
) -> str | None:
    head = _git(repository, "rev-parse", "HEAD")
    if head == base_head:
        return None
    if not _git_succeeds(repository, "rev-parse", f"{head}^"):
        return None
    parent = _git(repository, "rev-parse", f"{head}^")
    if parent != base_head:
        return None
    subject = _git(repository, "show", "-s", "--format=%s", head)
    if subject != expected_subject:
        return None
    changed = sorted(filter(None, _git(repository, "diff", "--no-renames", "--name-only", f"{base_head}..{head}").splitlines()))
    if changed != sorted(expected_paths):
        return None
    for path in expected_paths:
        if not _git_succeeds(repository, "cat-file", "-e", f"{head}:{path}"):
            return None
        actual = _git_blob_text(repository, head, path)
        if actual != expected_texts[path]:
            return None
    return head


def _materialize_commission(repository: Path, expected_texts: Mapping[str, str]) -> None:
    """Write the compiled Commission plus the request file, tolerating exact-
    content leftovers from a crash between materialization and the commit
    call on a prior attempt at this same step.  Any other pre-existing
    content at a destination path is a contradiction, not a resumable crash.
    """

    for path, text in expected_texts.items():
        destination = repository / path
        if destination.exists():
            if destination.read_text(encoding="utf-8") != text:
                raise LifecycleError(
                    f"unexpected content already present at {path}; refusing to overwrite",
                    classification="inconsistent",
                )
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")


def _reconcile_stray_staged_state(repository: Path, base_head: str, expected_texts: Mapping[str, str]) -> None:
    """Undo index leftovers from a crash inside a prior attempt at this exact
    step, after that attempt's own ``git add`` (inside ``bounded_path_commit``)
    but before its ``git commit``. ``bounded_path_commit`` itself is never
    modified or re-entered here; this only restores the clean index it
    requires before staging again. Reconciliation proceeds only when every
    currently staged path is one of this lifecycle's own expected new leaves,
    absent at ``base_head``, with byte-identical staged content; anything
    else staged is a contradiction, refused by name with no auto-clean.
    """

    staged = sorted(filter(None, _git(repository, "diff", "--no-ext-diff", "--cached", "--name-only").splitlines()))
    if not staged:
        return
    unexpected = sorted(set(staged) - set(expected_texts))
    if unexpected:
        raise LifecycleError(
            "unexpected staged state blocks the Commission commit: " + ", ".join(unexpected),
            classification="inconsistent",
        )
    for path in staged:
        if _git_succeeds(repository, "cat-file", "-e", f"{base_head}:{path}"):
            raise LifecycleError(
                f"staged path already exists at base HEAD, refusing to reconcile: {path}",
                classification="inconsistent",
            )
        if _git_blob_text(repository, "", path) != expected_texts[path]:
            raise LifecycleError(
                f"staged content does not match the expected Commission text, refusing to reconcile: {path}",
                classification="inconsistent",
            )
    _git(repository, "reset", "-q", "HEAD", "--", *staged)


def _do_commit(repository: Path, checkout_dir: Path, journal: Journal, authorized: JournalRecord) -> JournalRecord:
    _pinned_envelope_text(checkout_dir, authorized)
    request, compiled = _cached_commission(repository, checkout_dir, authorized)
    request_text = request.raw_text
    request_file_path = f"{compiled.target_dir}/request.yaml"
    digest = _materials_digest(compiled.texts, request_file_path, request_text)
    if digest != authorized.data["commission_digest"]:
        raise LifecycleError(
            "commission digest changed since authorization; refusing to commit a different Commission",
            classification="refused_drift",
        )

    base_head = authorized.data["base_head"]
    all_paths = tuple(sorted({*compiled.texts.keys(), request_file_path}))
    subject = f"feat(commission): commission {request.commission_id} for {request.work_item_id}"
    expected_texts = dict(compiled.texts)
    expected_texts[request_file_path] = request_text

    journal.append("commission_commit_intent", {"paths": list(all_paths), "subject": subject})

    facts = observe_repository(repository)
    if facts.head != base_head:
        adopted = _try_adopt_commit(repository, base_head, all_paths, subject, expected_texts)
        if adopted is None:
            raise LifecycleError(
                "repository HEAD moved unexpectedly since authorization; refusing a second commit",
                classification="inconsistent",
            )
        commit = adopted
    else:
        _materialize_commission(repository, expected_texts)
        _reconcile_stray_staged_state(repository, base_head, expected_texts)
        intent = NewPathCommitIntent(paths=all_paths, subject=subject)
        try:
            # The subject stays exactly ``subject``: ``_try_adopt_commit``
            # adopts a crashed attempt's commit by that subject, its paths
            # and contents. The ``WFC-Commit-Kind`` trailer is below the
            # subject line and takes no part in adoption.
            committed = bounded_path_commit(
                repository, expected_repository=repository, base_head=base_head, allowed_paths=all_paths,
                intent=intent, work_item_id=request.work_item_id, hop_id=request.commission_id,
                commit_kind=COMMISSION_COMMIT_KIND,
            )
        except TrustedCommitError as error:
            raise LifecycleError(f"Commission commit refused: {error}", classification="refused_prelaunch") from error
        commit = committed.commit

    return journal.append("commission_committed", {
        "commit": commit, "request_file_path": request_file_path,
        "work_item_id": request.work_item_id, "commission_id": request.commission_id,
        "target_dir": compiled.target_dir,
    })


# --------------------------------------------------------------------------
# Step 5: re-verification at the new HEAD.
# --------------------------------------------------------------------------

def _do_verify(repository: Path, checkout_dir: Path, journal: Journal, authorized: JournalRecord, commit_rec: JournalRecord) -> JournalRecord:
    envelope_text = _pinned_envelope_text(checkout_dir, authorized)
    envelope = ExecutionEnvelope(
        configuration=_pinned_configuration(checkout_dir, authorized), text=envelope_text,
        digest=authorized.data["envelope_digest"],
    )
    journal.append("verify_intent", {})
    try:
        verify_commission(
            commit_rec.data["request_file_path"], authorized.data["config_path"],
            repository=repository, expected_head=commit_rec.data["commit"],
            execution_envelope=envelope, target_dir=commit_rec.data["target_dir"],
        )
    except CommissionError as error:
        raise LifecycleError(f"post-commit verification failed: {error}", classification="inconsistent") from error
    return journal.append("verify_passed", {})


# --------------------------------------------------------------------------
# Step 6-8: engine launch, wait, classification.
# --------------------------------------------------------------------------

def _pacing_argv(authorized: JournalRecord) -> list[str]:
    """The pacing interval on the engine's command line, or nothing.

    Read back from the authorization record, so a relaunch of the same
    checkout (``wfc resume``, a recovery, a budget extension) paces exactly as
    its first launch did. Absent, the argv is what it was before pacing.
    """

    interval = authorized.data.get("min_dispatch_interval_seconds")
    return [] if interval is None else [INTERVAL_FLAG, str(interval)]


def _engine_argv(repository: Path, checkout_dir: Path, authorized: JournalRecord, prelaunch: JournalRecord, commit_rec: JournalRecord) -> list[str]:
    # ``_pinned_configuration``, not just the digest: the bounded no-engine
    # launch retry in ``_continue_after_launch`` reaches this builder without
    # passing ``_advance``'s re-entry guard or re-running prelaunch/verify,
    # so the last check before a provider can start belongs here.
    _pinned_configuration(checkout_dir, authorized)
    _, compiled = _cached_commission(repository, checkout_dir, authorized)
    envelope_cache_path = checkout_dir / "commission" / "envelope.yaml"
    return [
        *_resolve_engine_command(),
        "--repository", str(repository),
        "--state-root", prelaunch.data["engine_state_root"],
        "--expected-head", commit_rec.data["commit"],
        "--work-item", compiled.paths["work_item"],
        "--profile", compiled.paths["profile"],
        "--policy", compiled.paths["policy"],
        "--components", compiled.paths["components"],
        "--task", compiled.paths["task"],
        "--execution-bindings", str(envelope_cache_path),
        "--execution-bindings-sha256", authorized.data["envelope_digest"],
        "--timeout-seconds", str(authorized.data["hop_timeout_seconds"]),
        *_pacing_argv(authorized),
        "--executable", prelaunch.data["executable_path"],
    ]


def _continuation_engine_argv(
    repository: Path, checkout_dir: Path, authorized: JournalRecord, prelaunch: JournalRecord,
    *, current_head: str,
) -> list[str]:
    """B, WI-WFC-RECOVERY-ROUTING-001: identical to ``_engine_argv`` except
    ``--expected-head`` is the Run's own live current HEAD (never the
    original baseline) and ``--continue-existing`` selects the engine's
    continuation admission path, which never creates a new Run.

    ``_pinned_configuration`` rather than ``_pinned_envelope_text``: a
    continuation launches a provider on the pinned envelope exactly as the
    first launch does, so it owes the same format refusal. This is the single
    seam both continuation callers share; each also checks it pre-mutation, so
    the refusal here is the backstop, not the ordinary diagnosis."""

    _pinned_configuration(checkout_dir, authorized)
    _, compiled = _cached_commission(repository, checkout_dir, authorized)
    envelope_cache_path = checkout_dir / "commission" / "envelope.yaml"
    return [
        *_resolve_engine_command(),
        "--repository", str(repository),
        "--state-root", prelaunch.data["engine_state_root"],
        "--expected-head", current_head,
        "--work-item", compiled.paths["work_item"],
        "--profile", compiled.paths["profile"],
        "--policy", compiled.paths["policy"],
        "--components", compiled.paths["components"],
        "--task", compiled.paths["task"],
        "--execution-bindings", str(envelope_cache_path),
        "--execution-bindings-sha256", authorized.data["envelope_digest"],
        "--timeout-seconds", str(authorized.data["hop_timeout_seconds"]),
        *_pacing_argv(authorized),
        "--executable", prelaunch.data["executable_path"],
        "--continue-existing",
    ]


def _do_launch(
    repository: Path, checkout_dir: Path, journal: Journal, lock, authorized: JournalRecord,
    prelaunch: JournalRecord, commit_rec: JournalRecord,
) -> tuple[JournalRecord, subprocess.Popen]:
    engine_state_root = Path(prelaunch.data["engine_state_root"])
    if engine_state_root.exists():
        raise LifecycleError("engine state root unexpectedly exists before launch", classification="inconsistent")

    argv = _engine_argv(repository, checkout_dir, authorized, prelaunch, commit_rec)
    journal.append("launch_intent", {"argv": argv})
    try:
        process = subprocess.Popen(argv, pass_fds=(lock.fd,), close_fds=True, cwd=str(repository))
    except OSError as error:
        journal.append("launch_failed_no_engine", {"error": str(error)})
        raise LifecycleError(f"engine failed to launch: {error}", classification="launch_failed_no_engine") from error
    record = journal.append("launch_spawned", {"pid": process.pid, "start_time": time.time()})
    return record, process


def _classify(run, dispatch_marker_present: bool, summary_path: Path, facts) -> str:
    status = run.status
    if status == RunStatus.COMPLETED:
        consistent = False
        if summary_path.exists():
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                summary = None
            if isinstance(summary, dict):
                consistent = (
                    summary.get("run_status") == "completed"
                    and summary.get("worktree_clean") is True
                    and summary.get("final_head") == facts.head
                )
        if consistent and facts.clean and not facts.unresolved_submodules:
            return "completed"
        return "inconsistent"
    if status in (RunStatus.AWAITING_HUMAN, RunStatus.AWAITING_HUMAN_BUDGET, RunStatus.RECONCILE_REQUIRED, RunStatus.STOPPED):
        return status.value
    if status in (RunStatus.READY, RunStatus.RUNNING, RunStatus.AWAITING_SUPERVISOR, RunStatus.SUSPENDED) or dispatch_marker_present:
        return "interrupted"
    return "inconsistent"


def _classify_from_state_root(repository: Path, engine_state_root: Path):
    """Read-only; returns ``(classification, run or None)``. Never mutates."""

    association_path = engine_state_root / "checkout-association.json"
    if not association_path.exists():
        return "inconsistent", None
    try:
        association = json.loads(association_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "inconsistent", None
    checkout_id = association.get("checkout_id")
    if not checkout_id:
        return "inconsistent", None
    run_root = engine_state_root / "checkouts" / checkout_id
    run_path = run_root / "run.json"
    if not run_path.exists():
        return "inconsistent", None
    try:
        run = load_run(run_path)
    except Exception:
        return "inconsistent", None
    dispatch_marker_present = (run_root / "dispatch.json").exists()
    summary_path = engine_state_root / "operator-summary.json"
    facts = observe_repository(repository)
    return _classify(run, dispatch_marker_present, summary_path, facts), run


def _evaluate(repository: Path, checkout_dir: Path, journal: Journal) -> LifecycleResult:
    """Pure (no side effect) read of the furthest truthful lifecycle state."""

    # O8: every granted Hop-budget extension of this checkout's Run, so
    # ``wfc status`` shows it on every reported shape, not only after a
    # continuation. Read-only; a checkout that was never extended reports
    # an empty tuple, exactly as before.
    extensions = _journaled_budget_extensions(journal)
    # O10B: every same-Run recovery performed on this checkout, for the same
    # reason and on the same read-only terms as the extensions above.
    recoveries = _journaled_recovery_events(journal)

    classified = journal.latest(("classified",))
    if classified is not None:
        data = classified.data
        return LifecycleResult(
            classification=data["classification"], message="lifecycle already classified (no-op)",
            run_id=data.get("run_id"), run_status=data.get("run_status"), end_head=data.get("end_head"),
            state_root=data.get("state_root"), checkout_state_root=data.get("checkout_state_root"),
            budget_extensions=extensions, recovery_events=recoveries,
            proposed_findings=_recorded_proposed_findings(data.get("checkout_state_root")),
            dispatch_hold=_recorded_dispatch_hold(data.get("checkout_state_root")),
        )

    authorized = journal.latest(("authorized",))
    if authorized is None:
        return LifecycleResult(classification="no_lifecycle", message="no lifecycle recorded for this checkout")

    launch_marker = journal.latest(("launch_intent", "launch_spawned", "launch_failed_no_engine"))
    if launch_marker is None:
        held = query_lock_held(checkout_dir)
        classification = "lifecycle_active" if held else "not_launched"
        return LifecycleResult(classification=classification, message="authorized; launch not yet reached")
    if launch_marker.kind == "launch_intent":
        return LifecycleResult(
            classification="uncertain_launch",
            message="a launch attempt's outcome is unknown (crash between intent and completion)",
        )
    if launch_marker.kind == "launch_failed_no_engine":
        attempts = journal.count("launch_intent")
        return LifecycleResult(
            classification="launch_failed_no_engine",
            message=f"no engine process was ever created (attempt {attempts} of {MAX_LAUNCH_ATTEMPTS})",
        )

    # launch_spawned.
    if query_lock_held(checkout_dir):
        # A hold written while a Hop is in flight is the case an operator most
        # wants to see recorded, so the live record is read here too
        # (read-only; the Run is not touched).
        return LifecycleResult(
            classification="engine_active",
            message="the engine (or its launcher) still holds the ownership lock",
            dispatch_hold=_recorded_dispatch_hold(
                _registered_checkout_root(authorized.data.get("engine_state_root")),
            ),
        )

    engine_state_root = Path(authorized.data["engine_state_root"])
    if not engine_state_root.exists():
        return LifecycleResult(
            classification="engine_exited_before_state", message="no provider dispatch recorded",
            state_root=str(engine_state_root),
        )
    classification, run = _classify_from_state_root(repository, engine_state_root)
    if classification == "inconsistent":
        return LifecycleResult(classification="inconsistent", message="engine/journal facts are contradictory", state_root=str(engine_state_root))
    association = json.loads((engine_state_root / "checkout-association.json").read_text(encoding="utf-8"))
    run_root = engine_state_root / "checkouts" / association["checkout_id"]
    return LifecycleResult(
        classification=classification, message=f"classified: {classification}",
        run_id=run.run_id, run_status=run.status.value, end_head=run.current_head,
        state_root=str(engine_state_root), checkout_state_root=str(run_root),
        budget_extensions=extensions, recovery_events=recoveries,
        proposed_findings=_proposed_finding_facts(run),
        dispatch_hold=_dispatch_hold_facts(run_root, run),
    )


def _proposed_finding_facts(run: Run) -> tuple[Mapping[str, Any], ...]:
    """QW3 (C2): the Run's recorded proposals as plain, report-only facts."""

    return tuple(
        {"invariant": item.invariant, "blocking": item.blocking, "evidence_refs": item.evidence_refs}
        for item in run.proposed_findings
    )


def _recorded_proposed_findings(checkout_state_root: Any) -> tuple[Mapping[str, Any], ...]:
    """Read-only: the proposals in a classified checkout's ``run.json``.

    ``wfc status`` of a classified checkout reports from the journal, not from
    the Run, so it reads the Run here for this one fact. A missing or unreadable
    Run reports nothing rather than failing the status report.
    """

    if not isinstance(checkout_state_root, str) or not checkout_state_root:
        return ()
    try:
        run = load_run(Path(checkout_state_root) / "run.json")
    except Exception:
        return ()
    return _proposed_finding_facts(run)


def _registered_checkout_root(engine_state_root: Any) -> Path | None:
    """The Run's own state directory under an engine state root, if registered.

    Read-only and total: an engine that has not registered its checkout yet,
    or an association that cannot be read, has no Run directory to report on.
    """

    if not isinstance(engine_state_root, str) or not engine_state_root:
        return None
    try:
        association = json.loads(
            (Path(engine_state_root) / "checkout-association.json").read_text(encoding="utf-8")
        )
        checkout_id = association["checkout_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(checkout_id, str) or not checkout_id:
        return None
    return Path(engine_state_root) / "checkouts" / checkout_id


def _recorded_dispatch_hold(checkout_state_root: Any) -> Mapping[str, Any] | None:
    """Read-only: the hold of a checkout whose Run is read from its ``run.json``.

    ``wfc status`` of a classified checkout reports from the journal, not from
    the Run, so the Run is read here for the facts the hold's view needs. A
    Run that cannot be read is reported without them rather than failing the
    status report.
    """

    if isinstance(checkout_state_root, Path):
        checkout_state_root = str(checkout_state_root)
    if not isinstance(checkout_state_root, str) or not checkout_state_root:
        return None
    try:
        run: Run | None = load_run(Path(checkout_state_root) / "run.json")
    except Exception:
        run = None
    return _dispatch_hold_facts(checkout_state_root, run)


def _dispatch_hold_facts(checkout_state_root: Path | str, run: Run | None) -> Mapping[str, Any] | None:
    """The dispatch hold of this checkout's Run as plain, report-only facts.

    FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, P2: a projection and nothing else.
    It reads the live record with ``persistence.read_dispatch_hold`` (which
    only reads) and applies the engine's own pure decision
    (``dispatch_hold.hold_withholds_dispatch``), so a record that names
    another Run or cannot be read is shown as refused, never as a hold, and
    never echoes what that file said. ``None`` when there is nothing to show:
    no record and a Run that is not stopped at a hold.

    ``state`` is ``held`` (a readable record of this Run), ``refused`` (one
    that cannot be trusted; ``refusal`` names it) or ``released`` (no record
    left, but the Run is still stopped at the hold until ``wfc resume``).
    ``observed_before_hop`` is the boundary at which the engine stopped the
    Run -- the Hop it would have dispatched -- and is ``None`` for a record the
    engine has not met yet (a hold recorded while a Hop is in flight, or on a
    Run that is not stopped at it). ``reason`` is the operator's own text and
    is carried only for a readable record of this Run.
    """

    record = read_dispatch_hold(Path(checkout_state_root) / DISPATCH_HOLD_FILENAME)
    stopped_at_hold = (
        run is not None
        and run.status is RunStatus.AWAITING_HUMAN
        and run.stop_reason == DISPATCH_HOLD_STOP_REASON
    )
    boundary = run.hop_used + 1 if run is not None and stopped_at_hold else None
    if record is None:
        if not stopped_at_hold:
            return None
        return {
            "state": "released", "refusal": None, "requested_at": None, "reason": None,
            "observed_before_hop": boundary, "terminal": False,
        }
    refusal: str | None = None
    requested_at: str | None = None
    reason: str | None = None
    if run is not None:
        view = dispatch_hold_projection(hold_withholds_dispatch(record, run=run), run=run)
        refusal = view.get("refusal")
        requested_at = view.get("requested_at")
        reason = view.get("reason")
    elif isinstance(record, HoldRefusal):
        refusal = record.name
    else:
        requested_at, reason = record.requested_at, record.reason
    return {
        "state": "refused" if refusal is not None else "held",
        "refusal": refusal, "requested_at": requested_at, "reason": reason,
        "observed_before_hop": boundary,
        "terminal": run is not None and run.status in HOLD_TERMINAL_STATUSES,
    }


_HOLD_NEXT_OBSERVED = (
    "`wfc hold --release`, then `wfc resume` (`wfc resume --preview` first, if unsure)"
)


def _dispatch_hold_description(facts: Mapping[str, Any]) -> dict[str, str | None]:
    """Fixed wording for one hold, shared by ``wfc status`` and ``wfc resume --preview``.

    Every value is fixed text, a validated UTC instant, a Hop number or the
    operator's own reason on one terminal line; nothing read from a record
    that could not be trusted is ever copied in.
    """

    observed_before = facts.get("observed_before_hop")
    observed = observed_before is not None
    state = facts["state"]
    if state == "released":
        text = "released; the Run stays stopped at the hold until `wfc resume`"
        follow = "`wfc resume` (`wfc resume --preview` first, if unsure)"
    elif state == "refused":
        text = (
            f"refused ({facts['refusal']}): {HoldRefusal(facts['refusal']).detail}; "
            "it was not followed"
        )
        follow = _HOLD_NEXT_OBSERVED if observed else "`wfc hold --release` removes the record"
    elif observed:
        text, follow = "held", _HOLD_NEXT_OBSERVED
    elif facts.get("terminal"):
        text = "recorded, but the Run is terminal, so it withholds nothing"
        follow = "`wfc hold --release` removes the record"
    else:
        text = "recorded, not yet observed by the engine"
        follow = "`wfc hold --release` withdraws it before the engine observes it"
    if observed:
        when: str | None = (
            f"the engine stopped the Run at the boundary before Hop {observed_before}; "
            "nothing was dispatched and no Hop was charged"
        )
    elif facts.get("terminal"):
        when = None
    else:
        when = "not yet; the engine stops the Run before the next Hop it would dispatch"
    reason = facts.get("reason")
    return {
        "state": text,
        "requested_at": facts.get("requested_at"),
        "observed": when,
        "reason": (
            None if not isinstance(reason, str)
            else f"{_stdout_safe(one_line(reason, 500))}  (operator-supplied text, never an authority)"
        ),
        "next": follow,
    }


def _dispatch_hold_preview_lines(facts: Mapping[str, Any] | None) -> list[str]:
    """The hold's lines in the ``wfc resume --preview`` block; none without a hold."""

    if facts is None:
        return []
    described = _dispatch_hold_description(facts)
    lines = [f"  dispatch hold     {described['state']}"]
    for label, key in (
        ("hold requested", "requested_at"), ("hold observed", "observed"),
        ("hold reason", "reason"),
    ):
        if described[key] is not None:
            lines.append(f"  {label:<17} {described[key]}")
    return lines


def _print_dispatch_hold(result: LifecycleResult) -> None:
    """P2: report-only; the hold, its operator-supplied reason and when it was observed.

    Printed for every checkout whose Run has a hold recorded or is stopped at
    one, so a hold is never visible only as the bare classification
    ``awaiting_human``.
    """

    if result.dispatch_hold is None:
        return
    described = _dispatch_hold_description(result.dispatch_hold)
    print(f"DISPATCH HOLD: {described['state']}")
    for label, key in (
        ("requested at", "requested_at"), ("observed", "observed"),
        ("reason", "reason"), ("next", "next"),
    ):
        if described[key] is not None:
            print(f"  {label}: {described[key]}")


def _record_classification_if_new(journal: Journal, result: LifecycleResult) -> LifecycleResult:
    if journal.latest(("classified",)) is not None:
        return result  # Already durably recorded; never append a second "classified" record.
    if result.classification not in _TERMINAL_CLASSIFICATIONS:
        return result
    journal.append("classified", {
        "classification": result.classification, "run_id": result.run_id, "run_status": result.run_status,
        "end_head": result.end_head, "state_root": result.state_root, "checkout_state_root": result.checkout_state_root,
    })
    return result


# --------------------------------------------------------------------------
# B, WI-WFC-RECOVERY-ROUTING-001: the regular, authorized mechanical-
# recovery path through ``wfc resume``. Reachable only from an already
# ``classified`` checkout (otherwise ``_advance`` below is unaffected and
# handles every other shape exactly as before); named refusals never mutate
# anything, and a successful recovery only ever appends new journal records,
# never rewrites or deletes one, and never touches the already-archived
# attempt from a prior classification.
#
# O10B, WI-WFC-BETA2-O10B-001: the identical path now admits a *second*
# recovery class, the proven-quiescent post-dispatch interruption, through
# its own pure predicate and the same live-fact re-verification in the same
# pre-mutation order. Every stop outside both classes keeps its behaviour
# exactly: refusing by name where a class's own predicate is in play and one
# element fails, and the unchanged "lifecycle already classified (no-op)"
# otherwise. See ``FTR-WFC-ATOMIC-HOP-RECOVERY``'s Design section for the
# per-class evaluation and the classes it deliberately leaves out.
# --------------------------------------------------------------------------

def _refused_recovery(run: Run, reason: str) -> LifecycleResult:
    return LifecycleResult(
        classification="refused_not_recoverable",
        message=f"mechanical recovery refused: {reason}",
        run_id=run.run_id, run_status=run.status.value, end_head=run.current_head,
    )


def _journaled_recovery_events(journal: Journal) -> tuple[Mapping[str, Any], ...]:
    """O10B: every same-Run recovery actually performed on this checkout.

    Read-only, from the append-only journal, in the order they happened. A
    recovery whose continuation launch failed and was rolled back is
    excluded here (it changed nothing in the end), while its ``*_intent``
    and ``*_rolled_back`` records stay in the journal as the attempt's own
    auditable trace -- exactly the rule O8's budget-extension projection
    uses, for the same reason.
    """

    performed: list[Mapping[str, Any]] = []
    for record in journal.read_all():
        if record.kind == "mechanical_recovery_intent":
            performed.append(dict(record.data))
        elif record.kind == "mechanical_recovery_rolled_back" and performed:
            # Written under the same held ownership lock as the recovery it
            # undoes, and nothing else can recover in between, so it always
            # undoes exactly the latest attempt.
            performed.pop()
    return tuple(performed)


@dataclass(frozen=True)
class _RecoveryDiagnosis:
    """The recovery decision for one persisted Run, before any live fact.

    Exactly one of three shapes, which is what keeps every non-admitted stop
    fail-closed: ``in_scope=False`` ("never a candidate for either
    predicate", so the caller falls through to its own unchanged behaviour),
    ``refusal`` set ("in scope, and this named element is violated"), or
    ``recovery_class`` and ``proven`` set ("every element of that class's
    predicate holds").
    """

    in_scope: bool
    recovery_class: str | None = None
    proven: str | None = None
    refusal: str | None = None
    # Only the durable-artifact class has an anomaly text; the interruption
    # class deliberately has none rather than a fabricated one.
    anomaly: str | None = None
    # The charged uncertain Hop the interruption class proved quiescent.
    interrupted_hop_id: str | None = None


_NOT_IN_SCOPE = _RecoveryDiagnosis(in_scope=False)


def _hold_facts(checkout_state_root: Path | str) -> dict[str, bool]:
    """The two live facts the dispatch-hold predicate takes as parameters.

    One cheap, read-only look at the Run directory: whether *anything* is at
    the hold's location (a malformed record counts -- an unreadable request
    is not no request) and whether a dispatch marker is present.
    """

    root = Path(checkout_state_root)
    return {
        "hold_present": os.path.lexists(root / DISPATCH_HOLD_FILENAME),
        "dispatch_marker_present": (root / "dispatch.json").exists(),
    }


def _diagnose_recovery(
    run: Run, *, hold_present: bool = True, dispatch_marker_present: bool = True,
) -> _RecoveryDiagnosis:
    """Decide which same-Run recovery class, if any, this Run belongs to.

    The three pure predicates are consulted in order and are mutually
    exclusive by construction: the durable-artifact one requires a
    ``mechanical_preemption:`` stop reason, the interruption one requires
    ``reconcile_reason == "interruption"`` with its own
    ``reconcile_requires_explicit_resume`` stop reason, and the dispatch-hold
    one requires exactly ``dispatch_hold_requested``; the evidence-diagnostic
    one requires exactly ``evidence_diagnostic_context_does_not_fit``. The
    third class is the third pure predicate and one more branch here -- and so
    is the fourth -- deliberately not a registry (the Design section rejects a
    framework for a handful of classes). The two live facts only the hold
    predicate reads default to the *refusing* answer (a hold is present, a
    dispatch marker is present), so a caller that leaves them out -- the
    pre-existing one-argument form -- can never see a held Run as resumable;
    the pure predicate itself has no defaults. The evidence-diagnostic
    predicate reads the marker fact only, with the same default. The two older
    predicates never see them, which is why they diagnose exactly as before
    whether a hold record is present or not.
    """

    anomaly, refusal = diagnose_mechanical_recovery_eligibility(run)
    if anomaly is not None:
        return _RecoveryDiagnosis(
            in_scope=True, recovery_class=RECOVERY_CLASS_DURABLE_ARTIFACT,
            proven=f"recoverable durable-artifact anomaly: {anomaly}", anomaly=anomaly,
        )
    if refusal is not None:
        return _RecoveryDiagnosis(
            in_scope=True, recovery_class=RECOVERY_CLASS_DURABLE_ARTIFACT, refusal=refusal,
        )

    hop_id, refusal = diagnose_quiescent_interruption_recovery_eligibility(run)
    if hop_id is not None:
        return _RecoveryDiagnosis(
            in_scope=True, recovery_class=RECOVERY_CLASS_QUIESCENT_INTERRUPTION,
            proven=(
                f"quiescent post-dispatch interruption at charged uncertain Hop {hop_id}: "
                "no commit, no HEAD movement, no recorded repository anomaly, no staged "
                "qualification attempt, no route and no Finding delta"
            ),
            interrupted_hop_id=hop_id,
        )
    if refusal is not None:
        return _RecoveryDiagnosis(
            in_scope=True, recovery_class=RECOVERY_CLASS_QUIESCENT_INTERRUPTION, refusal=refusal,
        )

    stop_reason, refusal = diagnose_hold_recovery_eligibility(
        run, hold_present=hold_present, dispatch_marker_present=dispatch_marker_present,
    )
    if stop_reason is not None:
        return _RecoveryDiagnosis(
            in_scope=True, recovery_class=RECOVERY_CLASS_DISPATCH_HOLD,
            proven=(
                "dispatch hold withdrawn: the Run was stopped at a dispatch boundary with "
                "no Hop in flight, no dispatch marker, no recorded anomaly and no other "
                "open question, and the hold record is no longer present"
            ),
        )
    if refusal is not None:
        return _RecoveryDiagnosis(
            in_scope=True, recovery_class=RECOVERY_CLASS_DISPATCH_HOLD, refusal=refusal,
        )

    stop_reason, refusal = diagnose_evidence_diagnostic_context_recovery_eligibility(
        run, dispatch_marker_present=dispatch_marker_present,
    )
    if stop_reason is not None:
        return _RecoveryDiagnosis(
            in_scope=True, recovery_class=RECOVERY_CLASS_EVIDENCE_DIAGNOSTIC_CONTEXT,
            proven=(
                "the Run was stopped at a dispatch boundary because the bounded untrusted "
                "evidence output of the last failed gate did not fit the prompt context "
                "budget, with no Hop in flight, no dispatch marker, no recorded anomaly and "
                "no other open question; whether it fits now is decided by the engine's own "
                "check at the next dispatch, not here"
            ),
        )
    if refusal is not None:
        return _RecoveryDiagnosis(
            in_scope=True, recovery_class=RECOVERY_CLASS_EVIDENCE_DIAGNOSTIC_CONTEXT,
            refusal=refusal,
        )
    return _NOT_IN_SCOPE


def _recovery_commission_identity_ok(repository: Path, checkout_dir: Path, authorized: JournalRecord) -> bool:
    """Re-verify the exact same Commission-digest check ``_do_commit`` makes
    at first launch, read-only, against the cached request/config this
    checkout authorized -- "no changed Commission/envelope identity"."""

    try:
        _pinned_envelope_text(checkout_dir, authorized)
        request, compiled = _cached_commission(repository, checkout_dir, authorized)
    except (LifecycleError, OSError, UnicodeError, CommissionError):
        return False
    request_file_path = f"{compiled.target_dir}/request.yaml"
    digest = _materials_digest(compiled.texts, request_file_path, request.raw_text)
    return digest == authorized.data["commission_digest"]


_COMMISSION_IDENTITY_REFUSAL = "Commission or execution envelope identity changed since authorization"


def _recovery_identity_refusal(
    repository: Path, checkout_dir: Path, authorized: JournalRecord, prelaunch: JournalRecord,
) -> str | None:
    """The first identity refusal a same-Run recovery would hit, else ``None``.

    The one check shared by ``wfc resume`` (both recovery classes) and
    ``wfc resume --preview``, in the one order: Commission/envelope identity,
    the pinned envelope's own format, then the package implementation identity
    and the provider executable (``_verify_identities_unchanged``). Read-only.
    """

    if not _recovery_commission_identity_ok(repository, checkout_dir, authorized):
        return _COMMISSION_IDENTITY_REFUSAL
    try:
        _pinned_configuration(checkout_dir, authorized)
        _verify_identities_unchanged(prelaunch)
    except LifecycleError as error:
        return str(error)
    return None


def _do_continuation_launch(
    repository: Path, checkout_dir: Path, journal: Journal, lock, authorized: JournalRecord,
    prelaunch: JournalRecord, *, current_head: str,
    record_prefix: str = "mechanical_recovery",
    refusal_classification: str = "refused_not_recoverable",
    what: str = "recovery",
) -> tuple[JournalRecord, subprocess.Popen]:
    """Distinct record kinds from ``_do_launch``'s own ``launch_*`` family:
    a continuation launch must never be mistaken for, or retried by, the
    original launch's own crash-matrix bookkeeping (``MAX_LAUNCH_ATTEMPTS``,
    ``_continue_after_launch``), which stays unchanged and unaware of it.

    O8: ``record_prefix``/``refusal_classification``/``what`` keep the two
    continuation callers' journal vocabularies and named refusals distinct
    (mechanical recovery versus a recorded budget extension). The defaults
    are the pre-O8 mechanical-recovery values, so that path's records and
    refusal classification are unchanged.
    """

    argv = _continuation_engine_argv(repository, checkout_dir, authorized, prelaunch, current_head=current_head)
    journal.append(f"{record_prefix}_launch_intent", {"argv": argv})
    try:
        process = subprocess.Popen(argv, pass_fds=(lock.fd,), close_fds=True, cwd=str(repository))
    except OSError as error:
        journal.append(f"{record_prefix}_launch_failed", {"error": str(error)})
        raise LifecycleError(
            f"{what} continuation engine failed to launch: {error}",
            classification=refusal_classification,
        ) from error
    record = journal.append(f"{record_prefix}_launch_spawned", {"pid": process.pid, "start_time": time.time()})
    return record, process


def _recovery_candidate_run(classified: JournalRecord) -> tuple[Path, Run] | None:
    """The persisted Run a classified checkout might recover, or ``None``.

    ``None`` is the "never in scope" answer for every classification outside
    the recovery classes' own statuses and for an absent or unreadable Run
    record -- deliberately identical to the pre-O10B behaviour, which fell
    through to the unchanged no-op for exactly these shapes.

    R-3 adds ``interrupted``: an engine that died before it could write its
    pending stop leaves the pre-Hop Run plus the marker, and that shape
    classifies ``interrupted``. Admitting it here only produces a
    *candidate*; every existing predicate returns "never in scope" for an
    ``interrupted`` Run (neither a ``mechanical_preemption:`` stop reason nor
    an interruption reconcile reason can be present), so a Run that matches
    no class still falls through to the unchanged no-op.
    """

    if classified.data.get("classification") not in (
        "reconcile_required", "awaiting_human", "interrupted",
    ):
        return None
    checkout_state_root_value = classified.data.get("checkout_state_root")
    if not checkout_state_root_value:
        return None
    run_path = Path(checkout_state_root_value) / "run.json"
    if not run_path.is_file():
        return None
    try:
        return run_path, load_run(run_path)
    except Exception:
        return None


def _correlated_predecessor_marker(
    run_root: Path, run: Run,
) -> tuple[Path, DispatchMarker] | str | None:
    """O10B: the already-reconciled predecessor dispatch marker, or a refusal.

    Returns ``(path, marker)`` when a marker is present and correlates
    *exactly* with the charged uncertain Hop the pure predicate proved
    quiescent, ``None`` when no marker file exists at all (nothing to
    retire; the recovery proceeds), or a refusal string. The correlation is
    derived from the Coordinator's own two records -- the marker it wrote
    before dispatching and the Hop it charged afterwards -- never from any
    agent claim: an uncorrelated marker means this checkout's state is not
    the state the predicate reasoned about, so it is refused rather than
    silently retired.
    """

    marker_path = run_root / "dispatch.json"
    if not marker_path.exists():
        return None
    try:
        marker = load_dispatch_marker(marker_path)
    except Exception as error:
        return f"the predecessor dispatch marker is not readable: {error}"
    hop = run.hops[-1]
    if (
        marker.run_id != run.run_id
        or marker.hop_id != hop.hop_id
        or marker.sequence != hop.sequence
        or marker.base_head != hop.base_head
        or marker.pre_route_anchor_sha256 is not None
    ):
        return (
            "the predecessor dispatch marker does not correlate with the charged "
            f"uncertain Hop {hop.hop_id}"
        )
    return marker_path, marker


# --------------------------------------------------------------------------
# R-3: the third class's own read-only diagnosis. Everything below this
# comment is strictly read-only; the class's single effect (a journaled
# intent plus the continuation launch) is in
# ``_attempt_hop_completion_recovery``.
# --------------------------------------------------------------------------

def _governing_profile(repository: Path, checkout_dir: Path, authorized: JournalRecord):
    """Re-derive the Run's governing profile from the authorized Commission.

    The same derivation the two existing classes use for their own
    re-verification, lifted so the third class can consult the planner
    *before* any mutation. ``None`` when it cannot be derived at all, which
    every caller treats as "cannot decide", never as "no reconcile phase".
    """

    try:
        _, compiled = _cached_commission(repository, checkout_dir, authorized)
        return workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    except Exception:
        return None


def _hop_completion_candidate(run: Run, *, checkout_state_root: Path) -> bool:
    """Whether this checkout could possibly hold a completable accepted Hop.

    One cheap filesystem check and one Run field, evaluated before anything
    more expensive (re-deriving the governing profile) runs: without a
    dispatch marker and without the pending reconcile reason, there is no
    in-flight Hop for this class to reason about at all. Keeping this ahead
    of the profile derivation is what makes the third class cost an ordinary
    no-op resume nothing it did not cost before.
    """

    return (
        run.status is RunStatus.RECONCILE_REQUIRED
        and run.reconcile_reason == HOP_COMPLETION_RECONCILE_REASON
    ) or (checkout_state_root / "dispatch.json").exists()


def _hop_completion_plan(
    repository: Path, run: Run, *, checkout_state_root: Path, profile,
) -> HopRecoveryPlan | None:
    """The pure plan for this checkout, from the marker, journal and live Git.

    Read-only throughout: it loads the marker, reads the Hop journal,
    observes Git and asks ``plan_hop_recovery``. ``None`` only when the
    profile could not be derived at all -- a state in which this class
    cannot decide anything and must leave the checkout to its unchanged
    behaviour.
    """

    if profile is None:
        return None
    marker_path = checkout_state_root / "dispatch.json"
    marker = None
    marker_error: str | None = None
    if marker_path.exists():
        try:
            marker = load_dispatch_marker(marker_path)
        except Exception as error:
            marker_error = f"the dispatch marker is not readable: {error}"
    journal_error: str | None = None
    records: tuple | None = ()
    if marker_error is None:
        try:
            records = read_hop_journal(hop_journal_path(checkout_state_root))
        except Exception as error:
            records, journal_error = None, f"{type(error).__name__}: {error}"
    live = None
    if marker is not None:
        try:
            facts = observe_repository(repository)
            delta = observe_hop(
                repository, base_head=marker.base_head, claims_existing_commits=False,
            )
            live = LiveGitState(
                head=facts.head,
                clean=facts.clean and not facts.unresolved_submodules,
                commits_since_base=delta.actual_commits,
                lock_files=git_lock_files(repository),
                anomalies=delta.anomalies,
            )
        except (GitPreflightError, OSError, ValueError):
            live = None
    return plan_hop_recovery(
        run, marker, records, live, profile,
        journal_error=journal_error, marker_error=marker_error,
    )


#: The exact residue K5 leaves open, stated to the human who resumes rather
#: than implied. Printed by ``wfc resume --preview`` whenever a new evidence
#: attempt would run.
_LIVENESS_RESIDUE = (
    "a descendant that both left its evidence command's process group and closed the "
    "inherited liveness descriptor is invisible to this signal (checkpoint K5's stated "
    "residue); the unchanged HEAD/worktree checks and the evidence contract -- a command "
    "may be killed and run again on any HEAD of the Run -- are what bound it"
)


def _attempt_mechanical_recovery(
    repository: Path, checkout_dir: Path, journal: Journal, classified: JournalRecord,
) -> LifecycleResult | None:
    """Return ``None`` when this checkout's cached classification was never
    in scope for same-Run recovery at all (the caller then falls through
    to the unchanged "lifecycle already classified (no-op)" behaviour for
    every other classification, and for an "awaiting_human"/
    "reconcile_required" Run that matches neither recovery class's own
    predicate). Otherwise always returns a ``LifecycleResult``: a named
    refusal (no mutation at all) or a completed continuation (new journal
    records only, Run moved to ``READY`` and the engine re-driven to a
    further ``classified`` record)."""

    candidate = _recovery_candidate_run(classified)
    if candidate is None:
        return None
    run_path, run = candidate
    checkout_state_root_value = classified.data["checkout_state_root"]

    diagnosis = _diagnose_recovery(run, **_hold_facts(checkout_state_root_value))
    if not diagnosis.in_scope:
        # R-3: the third class, consulted only where neither existing
        # predicate was ever in play, so their behaviour is untouched. It
        # returns ``None`` for every Run it does not own, which is the same
        # scope gate as before.
        completion = _attempt_hop_completion_recovery(
            repository, checkout_dir, journal, run,
            checkout_state_root=Path(checkout_state_root_value),
        )
        if completion is not None:
            return completion
        # The sixth class, consulted only where the third's scope gate also
        # answered ``None`` -- so a Run with a dispatch marker or a pending
        # reconcile never reaches it. It too returns ``None`` for every Run
        # it does not own.
        return _attempt_unstarted_continuation_redrive(
            repository, checkout_dir, journal, classified, run,
            checkout_state_root=Path(checkout_state_root_value),
        )
    if diagnosis.refusal is not None:
        return _refused_recovery(run, diagnosis.refusal)
    recovery_class = diagnosis.recovery_class

    authorized = journal.latest(("authorized",))
    prelaunch = journal.latest(("prelaunch_passed",))
    if authorized is None or prelaunch is None:
        return _refused_recovery(run, "lifecycle authorization or launch provenance is incomplete")

    facts = observe_repository(repository)
    if facts.head != run.current_head:
        return _refused_recovery(run, "current HEAD differs from the Run's recorded end HEAD")
    if not facts.clean or facts.unresolved_submodules:
        return _refused_recovery(run, "worktree is not clean with resolved submodules")
    if run.hop_used >= run.hop_limit:
        return _refused_recovery(run, "no autonomous Hop budget remains for a continuation")
    # Pre-mutation, in this order (``_recovery_identity_refusal``, shared with
    # ``wfc resume --preview``): the Commission/envelope identity; the pinned
    # envelope's own format refusal, stated in its own words (a checkout
    # authorized with a role-keyed envelope is not launchable here either, and
    # saying so is clearer than letting the backstop in
    # ``_continuation_engine_argv`` fire after the Run has been rewritten and
    # rolled back again); then the package implementation identity and the
    # provider executable, so the one ordinary cause of a launch failure here
    # (a since-removed/changed executable) is a refusal with no side effect,
    # not a mutated Run with no process to drive it.
    identity_refusal = _recovery_identity_refusal(repository, checkout_dir, authorized, prelaunch)
    if identity_refusal is not None:
        return _refused_recovery(run, identity_refusal)

    try:
        _, compiled = _cached_commission(repository, checkout_dir, authorized)
        profile = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    except Exception as error:
        return _refused_recovery(run, f"governing profile could not be re-derived: {error}")

    # F004: every remaining predicate element -- the pure reconcile/resume
    # re-verification and the continuation engine's resolvability -- is
    # checked, and the ownership lock is taken, *before* any mutation below,
    # for the same reason the provider-executable re-verification above
    # already runs pre-mutation. Otherwise a since-removed/renamed `wfc`
    # console script, a concurrent lifecycle holding the lock, or a failed
    # reconcile/resume re-verification is discovered only after the Run has
    # already been rewritten to `ready` with its mechanical diagnosis
    # erased, leaving it unresumable.
    try:
        if recovery_class == RECOVERY_CLASS_DISPATCH_HOLD:
            # P1: the hold stop changed status, stop reason and question
            # alone, so its own pure inverse restores exactly those -- no
            # reconcile detour, no ``reconcile_*`` residue in the Run.
            resumed = resume_after_dispatch_hold(run, profile, current_head=facts.head)
        elif recovery_class == RECOVERY_CLASS_EVIDENCE_DIAGNOSTIC_CONTEXT:
            # D-HED-4 part 3: the same three fields, the same inverse shape;
            # the engine's next dispatch re-evaluates the fit check.
            resumed = resume_after_evidence_diagnostic_context_stop(
                run, profile, current_head=facts.head,
            )
        else:
            reconciled = run if run.status is RunStatus.RECONCILE_REQUIRED else require_reconcile(
                run, reason="mechanical_recoverable", current_head=run.current_head,
            )
            resumed = resume_after_reconcile(reconciled, profile, current_head=facts.head)
    except ReductionError as error:
        return _refused_recovery(run, f"recovery predicate re-verification failed: {error}")

    # O10B: the interruption class is the only one with a predecessor
    # dispatch marker still in place, and it must be retired below -- so its
    # exact correlation with the charged uncertain Hop is established here,
    # pre-mutation, like every other element. The durable-artifact class
    # reaches its stop after the marker was already retired normally
    # (`slice4.py:429`), so there is nothing to correlate or retire for it.
    marker_to_retire: tuple[Path, DispatchMarker] | None = None
    if recovery_class == RECOVERY_CLASS_QUIESCENT_INTERRUPTION:
        correlated = _correlated_predecessor_marker(Path(checkout_state_root_value), run)
        if isinstance(correlated, str):
            return _refused_recovery(run, correlated)
        marker_to_retire = correlated
    try:
        engine_argv0 = _resolve_engine_command()[0]
    except RuntimeError as error:
        return _refused_recovery(run, str(error))
    if not os.path.isfile(engine_argv0) or not os.access(engine_argv0, os.X_OK):
        return _refused_recovery(run, f"no engine executable is available for a continuation: {engine_argv0}")

    lock = try_acquire_lock(checkout_dir)
    if lock is None:
        return _refused_recovery(run, "active lifecycle already running for this checkout")
    # P1: the hold stop's checkpoint carries the hold's own view, which a
    # re-projection of the restored Run cannot rebuild, so its exact bytes
    # are kept for the rollback below. The evidence-diagnostic stop's
    # checkpoint likewise carries the execution-evidence digest the engine's
    # stop wrote, which a re-projection without the evidence document cannot
    # rebuild. Only these two classes do so; the older classes' rollback is
    # untouched.
    checkpoint_path = Path(checkout_state_root_value) / "checkpoint.json"
    checkpoint_before = (
        checkpoint_path.read_bytes()
        if recovery_class in _CHECKPOINT_BYTES_KEPT_CLASSES and checkpoint_path.is_file()
        else None
    )
    try:
        journal.append("mechanical_recovery_intent", {
            "run_id": run.run_id, "checkout_state_root": checkout_state_root_value,
            # Unchanged for the durable-artifact class; ``None`` for the
            # interruption class, which has no anomaly text and must not be
            # given a fabricated one.
            "anomaly": diagnosis.anomaly, "from_status": run.status.value,
            # O10B: additive, and always present from this slice on, so a
            # reader never has to infer the class from the anomaly text.
            "recovery_class": recovery_class, "proven": diagnosis.proven,
            "work_item_id": run.work_item_id, "phase": run.phase,
            "interrupted_hop_id": diagnosis.interrupted_hop_id,
            "hop_used_at_resume": run.hop_used, "hop_limit_at_resume": run.hop_limit,
        })
        write_run_snapshot(run_path, resumed)
        atomic_write_json(Path(checkout_state_root_value) / "checkpoint.json", checkpoint_projection(resumed, profile))
        journal.append("mechanical_recovery_resumed", {
            "run_id": resumed.run_id, "to_status": resumed.status.value,
            "recovery_class": recovery_class,
        })
        # O10B, in exactly this order: the resumed Run snapshot and its
        # checkpoint are durably persisted *before* the already-reconciled
        # predecessor marker is retired, and the marker is retired before any
        # later dispatch is permitted -- the ordering
        # ``FTR-WFC-ATOMIC-HOP-RECOVERY`` makes mandatory. What leaving the
        # marker in place would cost depends on the Run's schema version. A
        # schema-3 Run re-enters ``slice4.run_real_one_hop``'s stale-marker
        # branch (guarded by ``run.schema_version == 3``), which re-reconciles
        # the identical already-charged uncertain Hop and does not unlink the
        # marker, so that Run can never progress. The schema-2 Runs the Front
        # Door creates today take the branch below it, which unlinks the stale
        # marker itself and returns the Run at ``READY`` for the next
        # dispatch, so there the cost is one wasted engine iteration. The
        # retirement is kept for both: it removes that iteration now and keeps
        # this class correct for a schema-3 continuation.
        # Retiring it enables no replay (the Hop id is in
        # ``run.hops``, so the next dispatch takes the following sequence
        # with a fresh invocation identity) and loses no information (the
        # predicate proved no staged qualification attempt refers to it).
        if marker_to_retire is not None:
            marker_to_retire[0].unlink()
            journal.append("mechanical_recovery_marker_retired", {
                "run_id": run.run_id, "recovery_class": recovery_class,
                "interrupted_hop_id": diagnosis.interrupted_hop_id,
            })

        _, process = _do_continuation_launch(
            repository, checkout_dir, journal, lock, authorized, prelaunch, current_head=facts.head,
        )
    except LifecycleError as error:
        # F004: a launch failure here would otherwise leave the Run rewritten
        # to `ready` with its mechanical diagnosis erased and no process to
        # drive it -- unresumable. Roll the Run and checkpoint back to their
        # pre-recovery state and record the rollback; the journal stays
        # append-only, nothing already written is rewritten or deleted.
        # O10B: a retired marker is restored from its own identical bytes
        # too, so a rolled-back attempt leaves the Run and the marker exactly
        # as it found them (the checkpoint is re-projected from the restored
        # Run, as on the pre-existing path).
        write_run_snapshot(run_path, run)
        if recovery_class in _CHECKPOINT_BYTES_KEPT_CLASSES and checkpoint_before is not None:
            atomic_write_text(Path(checkout_state_root_value) / "checkpoint.json", checkpoint_before.decode("utf-8"))
        else:
            atomic_write_json(Path(checkout_state_root_value) / "checkpoint.json", checkpoint_projection(run, profile))
        if marker_to_retire is not None:
            write_dispatch_marker(*marker_to_retire)
        journal.append("mechanical_recovery_rolled_back", {"run_id": run.run_id, "error": str(error)})
        release_lock(lock)
        raise
    process.wait()
    release_lock(lock)

    engine_state_root = Path(prelaunch.data["engine_state_root"])
    continuation_classification, continued_run = _classify_from_state_root(repository, engine_state_root)
    if continuation_classification == "inconsistent":
        raise LifecycleError(
            "engine/journal facts are contradictory after a recovery continuation", classification="inconsistent",
        )
    association = json.loads((engine_state_root / "checkout-association.json").read_text(encoding="utf-8"))
    run_root = engine_state_root / "checkouts" / association["checkout_id"]
    result = LifecycleResult(
        classification=continuation_classification,
        message=(
            f"mechanically recovered ({recovery_class}); "
            f"classified: {continuation_classification}"
        ),
        run_id=continued_run.run_id, run_status=continued_run.status.value, end_head=continued_run.current_head,
        state_root=str(engine_state_root), checkout_state_root=str(run_root),
        budget_extensions=_journaled_budget_extensions(journal),
        recovery_events=_journaled_recovery_events(journal),
    )
    journal.append("classified", {
        "classification": result.classification, "run_id": result.run_id, "run_status": result.run_status,
        "end_head": result.end_head, "state_root": result.state_root, "checkout_state_root": result.checkout_state_root,
    })
    return result


# The continuation engines the Coordinator itself starts on an existing Run,
# by the journal kind that records the spawn. The original launch's own
# ``launch_spawned`` is deliberately absent: a Run that only ever had its first
# launch is not one the sixth class owns.
_CONTINUATION_SPAWN_KINDS = frozenset({
    "budget_extension_launch_spawned", "mechanical_recovery_launch_spawned",
})
# The trace of a re-drive attempt that never obtained an engine process (its
# own spawn failure, rolled back). Nothing was written to the Run, so such an
# attempt neither makes the Run eligible nor ends its eligibility: the journal
# walk steps over it.
_REDRIVE_TRACE_KINDS = frozenset({
    "mechanical_recovery_intent", "mechanical_recovery_launch_intent",
    "mechanical_recovery_launch_failed", "mechanical_recovery_rolled_back",
})
# Any other launch-family record that, found first, means the latest launch was
# not a spawned continuation (the original launch, or a continuation whose
# spawn failed or whose outcome is unknown).
_NON_CONTINUATION_LAUNCH_KINDS = frozenset({
    "launch_intent", "launch_spawned", "launch_failed_no_engine",
    "budget_extension_launch_intent", "budget_extension_launch_failed",
})


def _continuation_launch_precedes_classification(
    journal: Journal, classified: JournalRecord,
) -> JournalRecord | None:
    """The continuation spawn record the latest classification followed, or
    ``None``.

    Read-only, from the append-only journal. Walks back from the end, steps
    over every record that is not launch-family and over the trace of a
    re-drive that never obtained a process, and answers with the first
    launch-family record found only when it is a continuation spawn written
    *before* ``classified`` -- so the cached classification is the verdict on
    that continuation, never a stale one. The original launch, a failed or
    unknown continuation spawn and an absent record all answer ``None``.
    """

    for record in reversed(journal.read_all()):
        if record.kind in _REDRIVE_TRACE_KINDS:
            continue
        if record.kind in _CONTINUATION_SPAWN_KINDS:
            return record if record.seq < classified.seq else None
        if record.kind in _NON_CONTINUATION_LAUNCH_KINDS:
            return None
    return None


def _redrive_live_refusal(repository: Path, run: Run):
    """``(facts, None)`` when the live Git facts match the Run, else
    ``(None, reason)``: the two cheap live elements the re-drive owes before
    anything starts, shared by ``wfc resume`` and its preview, in this order."""

    try:
        facts = observe_repository(repository)
    except (GitPreflightError, OSError) as error:
        return None, f"live repository facts could not be observed: {error}"
    if facts.head != run.current_head:
        return None, "current HEAD differs from the Run's recorded end HEAD"
    if not facts.clean or facts.unresolved_submodules:
        return None, "worktree is not clean with resolved submodules"
    return facts, None


def _unstarted_continuation_proof(
    journal: Journal, classified: JournalRecord, run: Run, *, checkout_state_root: Path,
) -> str | None:
    """What the pure predicate proves for this checkout, or ``None`` when the
    Run is not an unstarted continuation (the caller keeps its unchanged
    behaviour). The cached classification must be exactly ``interrupted``."""

    if classified.data.get("classification") != "interrupted":
        return None
    if _continuation_launch_precedes_classification(journal, classified) is None:
        return None
    return diagnose_unstarted_continuation_redrive_eligibility(
        run,
        dispatch_marker_present=(checkout_state_root / "dispatch.json").exists(),
        continuation_launch_recorded=True,
    )


def _attempt_unstarted_continuation_redrive(
    repository: Path, checkout_dir: Path, journal: Journal, classified: JournalRecord, run: Run, *,
    checkout_state_root: Path,
) -> LifecycleResult | None:
    """The sixth class: start the engine again on a ``ready`` Run that a
    Coordinator continuation left unstarted.

    ``None`` is the scope gate (the Run is not one; the caller keeps its
    unchanged behaviour). Otherwise a named refusal (nothing mutated) or a
    completed continuation. Like ``_attempt_hop_completion_recovery`` it
    writes *no* Run state, so it needs no rollback: the grant, the charged
    Hops and the checkpoint stay byte for byte as they are, and the only new
    records are the journal's append-only trace. If the engine refuses again
    the Run is exactly as it was and ``wfc resume`` can be retried.

    The journal vocabulary is the existing ``mechanical_recovery_*`` family
    with this class's own ``recovery_class``; no record kind is added.
    """

    proven = _unstarted_continuation_proof(
        journal, classified, run, checkout_state_root=checkout_state_root,
    )
    if proven is None:
        return None
    authorized = journal.latest(("authorized",))
    prelaunch = journal.latest(("prelaunch_passed",))
    if authorized is None or prelaunch is None:
        return _refused_recovery(run, "lifecycle authorization or launch provenance is incomplete")

    facts, live_refusal = _redrive_live_refusal(repository, run)
    if live_refusal is not None:
        return _refused_recovery(run, live_refusal)
    identity_refusal = _recovery_identity_refusal(repository, checkout_dir, authorized, prelaunch)
    if identity_refusal is not None:
        return _refused_recovery(run, identity_refusal)
    try:
        engine_argv0 = _resolve_engine_command()[0]
    except RuntimeError as error:
        return _refused_recovery(run, str(error))
    if not os.path.isfile(engine_argv0) or not os.access(engine_argv0, os.X_OK):
        return _refused_recovery(run, f"no engine executable is available for a continuation: {engine_argv0}")
    lock = try_acquire_lock(checkout_dir)
    if lock is None:
        return _refused_recovery(run, "active lifecycle already running for this checkout")
    try:
        journal.append("mechanical_recovery_intent", {
            "run_id": run.run_id, "checkout_state_root": str(checkout_state_root),
            "anomaly": None, "from_status": run.status.value,
            "recovery_class": RECOVERY_CLASS_UNSTARTED_CONTINUATION, "proven": proven,
            "work_item_id": run.work_item_id, "phase": run.phase,
            "interrupted_hop_id": None,
            "hop_used_at_resume": run.hop_used, "hop_limit_at_resume": run.hop_limit,
        })
        _, process = _do_continuation_launch(
            repository, checkout_dir, journal, lock, authorized, prelaunch, current_head=facts.head,
        )
    except LifecycleError:
        # Nothing was written to the Run, so there is nothing to restore; the
        # attempt's own trace stays, and the rollback record excludes it from
        # the recorded recovery events.
        journal.append("mechanical_recovery_rolled_back", {
            "run_id": run.run_id, "error": "continuation launch failed",
        })
        release_lock(lock)
        raise
    process.wait()
    release_lock(lock)

    engine_state_root = Path(prelaunch.data["engine_state_root"])
    continuation_classification, continued_run = _classify_from_state_root(repository, engine_state_root)
    if continuation_classification == "inconsistent":
        raise LifecycleError(
            "engine/journal facts are contradictory after a recovery continuation",
            classification="inconsistent",
        )
    association = json.loads((engine_state_root / "checkout-association.json").read_text(encoding="utf-8"))
    run_root = engine_state_root / "checkouts" / association["checkout_id"]
    result = LifecycleResult(
        classification=continuation_classification,
        message=(
            f"engine started again on the unstarted continuation ({RECOVERY_CLASS_UNSTARTED_CONTINUATION}); "
            f"classified: {continuation_classification}"
        ),
        run_id=continued_run.run_id, run_status=continued_run.status.value,
        end_head=continued_run.current_head,
        state_root=str(engine_state_root), checkout_state_root=str(run_root),
        budget_extensions=_journaled_budget_extensions(journal),
        recovery_events=_journaled_recovery_events(journal),
    )
    journal.append("classified", {
        "classification": result.classification, "run_id": result.run_id,
        "run_status": result.run_status, "end_head": result.end_head,
        "state_root": result.state_root, "checkout_state_root": result.checkout_state_root,
    })
    return result


def _attempt_hop_completion_recovery(
    repository: Path, checkout_dir: Path, journal: Journal, run: Run, *,
    checkout_state_root: Path,
) -> LifecycleResult | None:
    """R-3's class: complete one interrupted, accepted Hop through the engine.

    ``None`` is the scope gate -- this Run holds no pending or completable
    accepted Hop, so the caller keeps its own unchanged behaviour. Otherwise
    a named refusal (nothing mutated at all) or a completed continuation.

    This class writes *no* Run state of its own, which is why it needs no
    rollback: the normalization of an uncharged accepted Hop and the
    ``reconcile_required`` to ``running`` transition both happen inside the
    engine, in the same process that then reduces the Hop exactly once. What
    this function owns is the authority to start that engine: every identity
    and liveness element below is re-verified first, and the journaled
    intent records what was proven at that moment.
    """

    if not _hop_completion_candidate(run, checkout_state_root=checkout_state_root):
        return None
    authorized = journal.latest(("authorized",))
    prelaunch = journal.latest(("prelaunch_passed",))
    if authorized is None or prelaunch is None:
        return None
    profile = _governing_profile(repository, checkout_dir, authorized)
    plan = _hop_completion_plan(
        repository, run, checkout_state_root=checkout_state_root, profile=profile,
    )
    if plan is None or not plan.in_scope:
        return None
    if plan.plan != PLAN_COMPLETE_ACCEPTED:
        return _refused_recovery(run, plan.reason or "the recovery plan is refused")

    # Every remaining element is a live fact, re-verified here and in this
    # order, before the engine is started: the Commission and envelope
    # identity, the pinned envelope's own format, the provider executable's
    # unchanged implementation identity, evidence-process liveness where a
    # new attempt would run, the engine's own availability, and finally the
    # checkout's ownership lock.
    identity_refusal = _recovery_identity_refusal(repository, checkout_dir, authorized, prelaunch)
    if identity_refusal is not None:
        return _refused_recovery(run, identity_refusal)
    if plan.reusable_attempt is None and not evidence_processes_provably_absent(
        evidence_liveness_path(checkout_state_root)
    ):
        # Checkpoint P3: a new attempt starts only on a positive "nothing is
        # alive" signal; a signal that cannot be evaluated counts as alive.
        return _refused_recovery(
            run,
            "an evidence process of the pending Hop may still be alive: the Run's "
            "evidence liveness lock is held or could not be evaluated",
        )
    try:
        engine_argv0 = _resolve_engine_command()[0]
    except RuntimeError as error:
        return _refused_recovery(run, str(error))
    if not os.path.isfile(engine_argv0) or not os.access(engine_argv0, os.X_OK):
        return _refused_recovery(
            run, f"no engine executable is available for a continuation: {engine_argv0}"
        )
    lock = try_acquire_lock(checkout_dir)
    if lock is None:
        return _refused_recovery(run, "active lifecycle already running for this checkout")
    try:
        journal.append("mechanical_recovery_intent", {
            "run_id": run.run_id, "checkout_state_root": str(checkout_state_root),
            "anomaly": None, "from_status": run.status.value,
            "recovery_class": RECOVERY_CLASS_HOP_COMPLETION, "proven": plan.proven,
            "work_item_id": run.work_item_id, "phase": run.phase,
            "interrupted_hop_id": plan.hop_id,
            "hop_used_at_resume": run.hop_used, "hop_limit_at_resume": run.hop_limit,
        })
        # The continuation runs at the HEAD the records name, which for a Hop
        # interrupted after its commit is *not* the Run's own recorded end
        # HEAD -- that is the state this class exists to finish.
        _, process = _do_continuation_launch(
            repository, checkout_dir, journal, lock, authorized, prelaunch,
            current_head=plan.completing_head,
        )
    except LifecycleError:
        # Nothing was written to the Run, the marker or the journal's facts
        # beyond the append-only intent, so there is nothing to roll back;
        # the record of the attempt stays, as the other classes' rolled-back
        # attempts do.
        journal.append("mechanical_recovery_rolled_back", {
            "run_id": run.run_id, "error": "continuation launch failed",
        })
        release_lock(lock)
        raise
    process.wait()
    release_lock(lock)

    engine_state_root = Path(prelaunch.data["engine_state_root"])
    continuation_classification, continued_run = _classify_from_state_root(
        repository, engine_state_root,
    )
    if continuation_classification == "inconsistent":
        raise LifecycleError(
            "engine/journal facts are contradictory after a recovery continuation",
            classification="inconsistent",
        )
    association = json.loads(
        (engine_state_root / "checkout-association.json").read_text(encoding="utf-8")
    )
    run_root = engine_state_root / "checkouts" / association["checkout_id"]
    result = LifecycleResult(
        classification=continuation_classification,
        message=(
            f"mechanically recovered ({RECOVERY_CLASS_HOP_COMPLETION}); "
            f"classified: {continuation_classification}"
        ),
        run_id=continued_run.run_id, run_status=continued_run.status.value,
        end_head=continued_run.current_head,
        state_root=str(engine_state_root), checkout_state_root=str(run_root),
        budget_extensions=_journaled_budget_extensions(journal),
        recovery_events=_journaled_recovery_events(journal),
    )
    journal.append("classified", {
        "classification": result.classification, "run_id": result.run_id,
        "run_status": result.run_status, "end_head": result.end_head,
        "state_root": result.state_root, "checkout_state_root": result.checkout_state_root,
    })
    return result


# --------------------------------------------------------------------------
# O10B: ``wfc resume --preview`` -- the recovery decision, before it is acted
# on. Strictly read-only: no ownership lock, no Run, checkpoint or marker
# write, no journal record, no engine launch. It therefore never appears in
# an audit or a report, which is why its classification is not an
# ``EXIT_CODES`` entry.
# --------------------------------------------------------------------------

_RECOVERY_PREVIEW_WOULD_DO = (
    "retire the already-reconciled predecessor dispatch marker, move this identical "
    "Run back to `ready` at its unchanged phase, charge no further Hop for the "
    "recovery itself, and continue the engine's own Hop loop at the next Hop"
)
# P1: the dispatch-hold class retires no marker (a hold is observed where no
# Hop exists, so there is none), and the preview must not promise one.
_RECOVERY_PREVIEW_WOULD_DO_HOLD = (
    "move this identical Run back to `ready` at its unchanged phase, charge no Hop for "
    "the resume itself, and continue the engine's own Hop loop at the next Hop -- where "
    "a hold recorded again would stop it again"
)
# D-HED-4 part 3: the evidence-diagnostic class retires no marker either, and
# the preview must not promise that the Hop will dispatch: the fit check is the
# engine's, evaluated at the next dispatch, and the Front Door does not predict it.
_RECOVERY_PREVIEW_WOULD_DO_EVIDENCE_DIAGNOSTIC_CONTEXT = (
    "move this identical Run back to `ready` at its unchanged phase, charge no Hop for "
    "the resume itself, replay no charged Hop, and continue the engine's own Hop loop at "
    "the next Hop -- where the engine evaluates the same context-fit check again: if the "
    "untrusted evidence output of the last failed gate still does not fit, it stops again "
    "with this same reason, with no provider call and no Hop charged"
)
# The unstarted-continuation class writes nothing to the Run and retires no
# marker (none exists); the preview must say that the engine alone decides
# whether it can start this time.
_RECOVERY_PREVIEW_WOULD_DO_UNSTARTED_CONTINUATION = (
    "write nothing to the Run -- its recorded Hop budget grant, charged Hops and "
    "checkpoint stay byte for byte -- and start the continuation engine again on this "
    "identical `ready` Run; the engine's own preflight decides again whether it can start "
    "(for example when a required environment variable such as "
    "WFC_BOUNDARY_AUTHENTICATION_PATH is still unset it refuses again, with this Run unchanged)"
)
_RECOVERY_PREVIEW_HEADING = "RECOVERY PREVIEW (nothing was changed)"

# Every class other than the ones named here retires a marker, which is the
# default text.
_PREVIEW_WOULD_DO_BY_CLASS = {
    RECOVERY_CLASS_UNSTARTED_CONTINUATION: _RECOVERY_PREVIEW_WOULD_DO_UNSTARTED_CONTINUATION,
    RECOVERY_CLASS_DISPATCH_HOLD: _RECOVERY_PREVIEW_WOULD_DO_HOLD,
    RECOVERY_CLASS_EVIDENCE_DIAGNOSTIC_CONTEXT: _RECOVERY_PREVIEW_WOULD_DO_EVIDENCE_DIAGNOSTIC_CONTEXT,
}


def _recovery_preview_live_facts(repository: Path, run: Run) -> list[str]:
    """The two cheap live Git facts, observed read-only, so a preview that
    says "would proceed" is not contradicted by the first refusal the real
    resume would hit. The identity check is made separately
    (``_recovery_identity_lines``); the remaining live elements (engine
    availability, the checkout lock) are named as still unchecked rather
    than guessed at."""

    try:
        facts = observe_repository(repository)
    except (GitPreflightError, OSError) as error:
        return [f"  live facts        could not be observed: {error}"]
    clean = facts.clean and not facts.unresolved_submodules
    return [
        f"  live head         {facts.head}"
        + ("  (matches)" if facts.head == run.current_head else "  (DIFFERS from the Run's end HEAD)"),
        f"  live worktree     {'clean' if clean else 'NOT clean with resolved submodules'}",
    ]


_PREVIEW_IDENTITY_UNCHANGED = (
    "  identity check    the Commission/envelope identity, the pinned envelope's format, "
    "the package implementation identity and the provider executable are unchanged since "
    "authorization"
)


def _recovery_identity_lines(identity_refusal: str | None) -> list[str]:
    """The preview's outcome of the identity check ``wfc resume`` makes.

    ``identity_refusal`` is what ``_recovery_identity_refusal`` returned for
    this checkout -- the same function, over the same journal records, in the
    same order as the real resume -- so a refusal the real resume would make
    is stated here by name instead of being promised away.
    """

    if identity_refusal is None:
        return [_PREVIEW_IDENTITY_UNCHANGED]
    return [
        f"  would refuse      {identity_refusal}",
        "  would then do     nothing at all; the Run keeps its state, its marker, "
        "its journal and every charged Hop byte for byte",
    ]


def _hop_completion_preview_lines(
    repository: Path, run: Run, plan: HopRecoveryPlan, *,
    checkout_state_root: Path | None, profile=None,
    identity_refusal: str | None = None,
) -> list[str]:
    """R-3's own preview lines: the decision, the residue and the re-runs.

    A preview that would re-run evidence names every command it would run
    again and the recorded state of the last attempt (plan 5.8, scenario 6),
    and states K5's residue, so the human resuming has the facts the
    Coordinator cannot prove rather than a reassurance it cannot give.
    """

    lines = [f"  recovery class    {RECOVERY_CLASS_HOP_COMPLETION}"]
    if plan.plan != PLAN_COMPLETE_ACCEPTED:
        lines.append(f"  would refuse      {plan.reason}")
        lines.append(
            "  would then do     nothing at all; the Run keeps its state, its marker, "
            "its journal and every charged Hop byte for byte"
        )
        return lines
    lines.append(f"  proven            {plan.proven}")
    lines.append(f"  accepted hop      {plan.hop_id}")
    lines.append(f"  completing head   {plan.completing_head}")
    lines.extend(_recovery_preview_live_facts(repository, run))
    lines.extend(_recovery_identity_lines(identity_refusal))
    if identity_refusal is not None:
        return lines
    if plan.reusable_attempt is not None:
        lines.append(
            f"  evidence          attempt {plan.reusable_attempt} is complete and "
            f"{plan.reusable_outcome} on that HEAD and would be used as recorded; no "
            "command would run again"
        )
        if plan.reusable_outcome == "inconclusive":
            lines.append(
                f"  allowance         spent ({plan.attempts_started} of "
                f"{plan.attempt_cap}), so this reduces to the unchanged mechanical "
                "stop rather than asking again"
            )
    else:
        last = plan.facts.last_attempt if plan.facts else None
        declared = (
            tuple(str(item.get("command_name")) for item in last.plan)
            if last is not None and last.plan
            # No attempt was recorded at all (the engine died between the
            # commit record and the first spawn), so the phase's own declared
            # sequence is what would run.
            else (profile.phases[run.phase].evidence if profile is not None else ())
        )
        commands = ", ".join(declared)
        lines.append(
            f"  evidence          attempt {plan.next_attempt} of {plan.attempt_cap} "
            f"would run the whole declared sequence again on that HEAD"
            + (f": {commands}" if commands else "")
        )
        if last is not None:
            lines.append(
                f"  last attempt      {last.attempt} recorded "
                f"{last.outcome or 'no verdict (interrupted)'} with statuses "
                f"{', '.join(last.observed_statuses) or 'none observed'}"
            )
        liveness = (
            evidence_processes_provably_absent(
                evidence_liveness_path(checkout_state_root)
            )
            if checkout_state_root is not None
            else False
        )
        lines.append(
            "  evidence liveness "
            + (
                "no process that inherited this Run's liveness descriptor is alive"
                if liveness
                else "NOT provable right now; `wfc resume` would refuse by name"
            )
        )
        lines.append(f"  liveness residue  {_LIVENESS_RESIDUE}")
    lines.append(
        "  would then do     complete this already-charged Hop exactly once: no agent "
        "invocation, no commit, no further charged Hop, one reduction, then retire the "
        "marker"
    )
    lines.append(
        "  not yet checked   the engine's availability and the checkout's ownership "
        "lock, each of which can still refuse by name"
    )
    return lines


def _recovery_preview_block(
    repository: Path, run: Run, diagnosis: _RecoveryDiagnosis, *, classification: str,
    plan: HopRecoveryPlan | None = None,
    checkout_state_root: Path | None = None,
    profile=None,
    identity_refusal: str | None = None,
) -> str:
    """The one visible preview block, printed before any decision is acted on."""

    open_blocking = tuple(
        finding.finding_id for finding in run.findings
        if finding.state is FindingState.OPEN and finding.blocking
    )
    lines = [
        _RECOVERY_PREVIEW_HEADING,
        f"  run id            {run.run_id}",
        f"  work item         {run.work_item_id}",
        f"  phase             {run.phase}",
        f"  classification    {classification}",
        f"  run status        {run.status.value} ({run.stop_reason})",
        f"  reconcile reason  {run.reconcile_reason}",
        f"  hops used         {run.hop_used} of {run.hop_limit} (charged; never refunded)",
        f"  open findings     {', '.join(open_blocking) if open_blocking else 'none open and blocking'}",
    ]
    # P2: the live hold, read-only, so the preview names what the real resume
    # would meet before it names its own decision.
    if checkout_state_root is not None:
        lines.extend(_dispatch_hold_preview_lines(_dispatch_hold_facts(checkout_state_root, run)))
    if not diagnosis.in_scope and plan is not None and plan.in_scope:
        return "\n".join(
            lines
            + _hop_completion_preview_lines(
                repository, run, plan, checkout_state_root=checkout_state_root,
                profile=profile, identity_refusal=identity_refusal,
            )
        ) + "\n"
    lines.append(
        f"  recovery class    {diagnosis.recovery_class or 'none -- not a recovery class'}"
    )
    if diagnosis.refusal is not None:
        lines.append(f"  would refuse      {diagnosis.refusal}")
        lines.append(
            "  would then do     nothing at all; the Run keeps its stop and every charged Hop"
        )
    elif diagnosis.proven is not None:
        lines.append(f"  proven            {diagnosis.proven}")
        lines.extend(_recovery_preview_live_facts(repository, run))
        lines.extend(_recovery_identity_lines(identity_refusal))
        if identity_refusal is None:
            lines.append(
                "  would then do     "
                + _PREVIEW_WOULD_DO_BY_CLASS.get(
                    diagnosis.recovery_class, _RECOVERY_PREVIEW_WOULD_DO,
                )
            )
            lines.append(
                "  not yet checked   the engine's availability and the checkout's "
                "ownership lock, each of which can still refuse by name"
            )
    else:
        lines.append(
            "  would then do     nothing recovery-related; `wfc resume` reports this "
            "checkout's already recorded classification unchanged"
        )
    return "\n".join(lines) + "\n"


def _preview_recovery(
    repository: Path, checkout_dir: Path, journal: Journal, out,
) -> LifecycleResult:
    """Report what ``wfc resume`` would decide for this checkout, changing nothing."""

    journaled = {
        "budget_extensions": _journaled_budget_extensions(journal),
        "recovery_events": _journaled_recovery_events(journal),
    }
    classified = journal.latest(("classified",))
    if classified is None:
        evaluated = _evaluate(repository, checkout_dir, journal)
        out.write(
            f"{_RECOVERY_PREVIEW_HEADING}\n"
            f"  classification    {evaluated.classification}\n"
            "  recovery class    none -- no classified Run to recover\n"
            "  would then do     advance this already-authorized lifecycle from its "
            "journal and filesystem facts, which is `wfc resume`'s ordinary behaviour "
            "and not a recovery\n"
        )
        return LifecycleResult(
            classification=RECOVERY_PREVIEW_CLASSIFICATION,
            message="preview only; no recovery decision is pending for this checkout",
            **journaled,
        )

    classification = str(classified.data.get("classification"))
    candidate = _recovery_candidate_run(classified)
    if candidate is None:
        out.write(
            f"{_RECOVERY_PREVIEW_HEADING}\n"
            f"  classification    {classification}\n"
            "  recovery class    none -- this classification admits no same-Run recovery\n"
            "  would then do     nothing recovery-related; `wfc resume` reports this "
            "checkout's already recorded classification unchanged\n"
        )
        return LifecycleResult(
            classification=RECOVERY_PREVIEW_CLASSIFICATION,
            message="preview only; this classification admits no same-Run recovery",
            run_id=classified.data.get("run_id"),
            run_status=classified.data.get("run_status"),
            end_head=classified.data.get("end_head"),
            checkout_state_root=classified.data.get("checkout_state_root"),
            **journaled,
        )

    _, run = candidate
    diagnosis = _diagnose_recovery(
        run, **_hold_facts(classified.data["checkout_state_root"]),
    )
    plan: HopRecoveryPlan | None = None
    profile = None
    if not diagnosis.in_scope:
        # R-3: the third class's own read-only decision, consulted on
        # exactly the terms `wfc resume` itself would -- the same pure
        # planner, over the same marker, journal and live Git.
        authorized = journal.latest(("authorized",))
        state_root_value = classified.data.get("checkout_state_root")
        if (
            authorized is not None
            and state_root_value
            and _hop_completion_candidate(
                run, checkout_state_root=Path(state_root_value),
            )
        ):
            profile = _governing_profile(repository, checkout_dir, authorized)
            plan = _hop_completion_plan(
                repository, run,
                checkout_state_root=Path(state_root_value), profile=profile,
            )
        # The sixth class, on exactly the terms `wfc resume` consults it: only
        # where the third class's scope gate answered "not in scope", through
        # the same proof and the same live-fact refusal.
        if (plan is None or not plan.in_scope) and classified.data.get("checkout_state_root"):
            proven = _unstarted_continuation_proof(
                journal, classified, run,
                checkout_state_root=Path(classified.data["checkout_state_root"]),
            )
            if proven is not None:
                _, live_refusal = _redrive_live_refusal(repository, run)
                diagnosis = _RecoveryDiagnosis(
                    in_scope=True, recovery_class=RECOVERY_CLASS_UNSTARTED_CONTINUATION,
                    proven=None if live_refusal is not None else proven, refusal=live_refusal,
                )
    # The identity check `wfc resume` makes -- the same function over the same
    # journal records -- made only where the preview would otherwise promise
    # the recovery, so it can no longer promise one the real resume refuses.
    identity_refusal: str | None = None
    would_proceed = diagnosis.proven is not None or (
        plan is not None and plan.plan == PLAN_COMPLETE_ACCEPTED
    )
    if would_proceed:
        authorized_record = journal.latest(("authorized",))
        prelaunch_record = journal.latest(("prelaunch_passed",))
        if authorized_record is None or prelaunch_record is None:
            identity_refusal = "lifecycle authorization or launch provenance is incomplete"
        else:
            identity_refusal = _recovery_identity_refusal(
                repository, checkout_dir, authorized_record, prelaunch_record,
            )
    out.write(
        _recovery_preview_block(
            repository, run, diagnosis, classification=classification, plan=plan,
            checkout_state_root=(
                Path(classified.data["checkout_state_root"])
                if classified.data.get("checkout_state_root")
                else None
            ),
            profile=profile, identity_refusal=identity_refusal,
        )
    )
    if diagnosis.refusal is not None:
        message = f"preview only; recovery would refuse: {diagnosis.refusal}"
    elif identity_refusal is not None:
        message = f"preview only; recovery would refuse: {identity_refusal}"
    elif diagnosis.proven is not None:
        message = (
            f"preview only; recovery would proceed for class {diagnosis.recovery_class} "
            "once every live fact still holds"
        )
    elif plan is not None and plan.plan == PLAN_COMPLETE_ACCEPTED:
        message = (
            f"preview only; recovery would proceed for class "
            f"{RECOVERY_CLASS_HOP_COMPLETION} once every live fact still holds"
        )
    elif plan is not None and plan.in_scope:
        message = f"preview only; recovery would refuse: {plan.reason}"
    else:
        message = "preview only; this Run matches no same-Run recovery class"
    return LifecycleResult(
        classification=RECOVERY_PREVIEW_CLASSIFICATION, message=message,
        run_id=run.run_id, run_status=run.status.value, end_head=run.current_head,
        checkout_state_root=classified.data.get("checkout_state_root"),
        **journaled,
    )


# --------------------------------------------------------------------------
# O8, WI-WFC-BETA2-O8-001: ``wfc extend-budget`` -- the explicit, recorded
# maintainer extension of a budget-stopped Run's effective Hop ceiling
# (decision D7a; the design is the record's own ``Design`` section).
#
# Reachable only from a checkout already ``classified`` as
# ``awaiting_human_budget``; every other classification, Run state, amount
# or authority statement is refused by name and mutates nothing at all.
# A granted extension only ever *appends* journal records and raises the
# Run's own ``hop_limit`` -- it never resets or refunds a charged Hop, never
# rewrites the admitted Commission or its digest, and never reads, writes,
# opens or closes a Finding (D7b). ``wfc resume``'s mechanical-recovery
# path above is untouched by it.
# --------------------------------------------------------------------------

def _refused_budget_extension(reason: str, run: Run | None = None) -> LifecycleResult:
    return LifecycleResult(
        classification="refused_budget_extension",
        message=f"budget extension refused: {reason}",
        run_id=None if run is None else run.run_id,
        run_status=None if run is None else run.status.value,
        end_head=None if run is None else run.current_head,
    )


def _utc_timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# The environment requirement the grant itself cannot check: the continuation
# engine runs its own preflight only after the grant is recorded. Stated before
# the grant and again where the stranded state is refused, so the operator
# learns it before, not after.
_CONTINUATION_ENVIRONMENT_HINT = (
    "the continuation engine inherits this environment: when the Run's execution boundary "
    "needs a provider authentication location, WFC_BOUNDARY_AUTHENTICATION_PATH must be set "
    "now. If the engine refuses before it starts, the grant stays recorded and `wfc resume` "
    "starts the engine again once the environment is fixed"
)
_INTERRUPTED_EXTENSION_REFUSAL_HINT = (
    "; if a budget extension was already granted and its continuation engine refused before it "
    "started (for example WFC_BOUNDARY_AUTHENTICATION_PATH unset), fix the environment and run "
    "`wfc resume --preview`, then `wfc resume`: that starts the engine again without a new grant"
)


def _budget_extension_confirmation(
    run: Run, *, additional_hops: int, authority: str, policy_max_autonomous_hops: int,
) -> str:
    """The one visible confirmation block, printed before any mutation.

    States exactly what the human is authorizing: which Run, how far it has
    already been charged, the ceiling now and after, both bounds with this
    Run's consumption of them, and the authority statement with its digest.
    """

    bound = budget_extension_total_bound(run)
    already = run.extended_hops
    lines = [
        "BUDGET EXTENSION (recorded maintainer authority)",
        f"  run id            {run.run_id}",
        f"  work item         {run.work_item_id}",
        f"  phase             {run.phase}",
        f"  run status        {run.status.value} ({run.stop_reason})",
        f"  hops used         {run.hop_used} of {run.hop_limit} (charged; never refunded)",
        f"  admitted ceiling  {run.admitted_hop_limit}",
        f"  current ceiling   {run.hop_limit}",
        f"  additional hops   {additional_hops}",
        f"  new ceiling       {run.hop_limit + additional_hops}",
        f"  per-call bound    {BUDGET_EXTENSION_MAX_PER_CALL}",
        f"  total bound       {bound} ({already + additional_hops} granted for this Run after this extension)",
        f"  policy ceiling    {policy_max_autonomous_hops}",
        f"  authority         {authority}",
        f"  authority sha256  {hashlib.sha256(authority.encode('utf-8')).hexdigest()}",
        f"  environment       {_CONTINUATION_ENVIRONMENT_HINT}",
    ]
    return "\n".join(lines) + "\n"


def _journaled_budget_extensions(journal: Journal) -> tuple[Mapping[str, Any], ...]:
    """Every granted extension recorded for this checkout, in grant order.

    Read-only, from the append-only journal: a rolled-back grant is excluded
    here (it changed nothing in the end), while its ``*_intent`` and
    ``*_rolled_back`` records stay in the journal as the attempt's own
    auditable trace.
    """

    granted: list[Mapping[str, Any]] = []
    for record in journal.read_all():
        if record.kind == "budget_extension_granted":
            granted.append(dict(record.data))
        elif record.kind == "budget_extension_rolled_back" and granted:
            # A rollback is written under the same held ownership lock as
            # the grant it undoes, and nothing else can be granted in
            # between, so it always undoes exactly the latest grant.
            granted.pop()
    return tuple(granted)


def extend_budget_lifecycle(
    repository: Path, *, additional_hops: int, authority: str, preview: bool = False,
    out=None,
) -> LifecycleResult:
    """Record one maintainer Hop-budget extension and continue the same Run.

    Returns a named ``refused_budget_extension`` result (nothing mutated) or,
    on success, the continuation's own further classification. ``preview``
    prints the identical confirmation block, takes no ownership lock and
    changes nothing.
    """

    # Resolved at call time, never bound as a default: a caller (or a test)
    # that redirects ``sys.stdout`` must see the confirmation block.
    out = sys.stdout if out is None else out
    checkout, checkout_dir, journal = _prepare_checkout(repository)
    classified = journal.latest(("classified",))
    if classified is None:
        raise LifecycleError(
            "no lifecycle recorded for this checkout; nothing to extend",
            classification="refused_no_lifecycle",
        )
    classification = classified.data.get("classification")
    if classification != "awaiting_human_budget":
        return _refused_budget_extension(
            "this checkout's recorded classification is not awaiting_human_budget: "
            f"{classification}"
            + (_INTERRUPTED_EXTENSION_REFUSAL_HINT if classification == "interrupted" else "")
        )
    checkout_state_root_value = classified.data.get("checkout_state_root")
    if not checkout_state_root_value:
        return _refused_budget_extension("the classified Run's own state root is not recorded")
    run_path = Path(checkout_state_root_value) / "run.json"
    if not run_path.is_file():
        return _refused_budget_extension(f"no Run record is present at {run_path.name}")
    try:
        run = load_run(run_path)
    except Exception as error:
        return _refused_budget_extension(f"the recorded Run is not loadable: {error}")

    state_refusal = diagnose_budget_extension_state(run)
    if state_refusal is not None:
        return _refused_budget_extension(state_refusal, run)

    authorized = journal.latest(("authorized",))
    prelaunch = journal.latest(("prelaunch_passed",))
    if authorized is None or prelaunch is None:
        return _refused_budget_extension(
            "lifecycle authorization or launch provenance is incomplete", run,
        )

    try:
        _, compiled = _cached_commission(repository, checkout_dir, authorized)
        profile = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
        policy = repository_policy_from_yaml(compiled.texts[compiled.paths["policy"]])
    except Exception as error:
        return _refused_budget_extension(
            f"the governing profile or policy could not be re-derived: {error}", run,
        )
    if run.phase not in profile.phases:
        return _refused_budget_extension(
            f"the Run's recorded phase is absent from the governing profile: {run.phase}", run,
        )

    # The admitted policy ceiling, re-derived from this checkout's cached,
    # digest-verified Commission -- never read from the live
    # ``.wfc/config.yaml``, which the invoking agent can edit.
    policy_max_autonomous_hops = policy.max_autonomous_hops
    amount_refusal = diagnose_budget_extension_amount(
        run, additional_hops, policy_max_autonomous_hops=policy_max_autonomous_hops,
    )
    if amount_refusal is not None:
        return _refused_budget_extension(amount_refusal, run)
    authority_refusal = refuse_degenerate_authority(authority)
    if authority_refusal is not None:
        return _refused_budget_extension(authority_refusal, run)

    out.write(_budget_extension_confirmation(
        run, additional_hops=additional_hops, authority=authority,
        policy_max_autonomous_hops=policy_max_autonomous_hops,
    ))
    if preview:
        return LifecycleResult(
            classification=BUDGET_EXTENSION_PREVIEW_CLASSIFICATION,
            message="preview only; no extension was recorded and nothing was changed",
            run_id=run.run_id, run_status=run.status.value, end_head=run.current_head,
            checkout_state_root=str(checkout_state_root_value),
            budget_extensions=_journaled_budget_extensions(journal),
        )

    # Every remaining predicate element -- the live Git facts, the
    # Commission/envelope identity, the provider and engine executables, and
    # the pure reduction itself -- is checked, and the ownership lock taken,
    # *before* any mutation, for the same reason the mechanical-recovery path
    # above does it: a refusal must never leave the Run rewritten to `ready`
    # with its honest budget stop erased and no process to drive it.
    facts = observe_repository(repository)
    if facts.head != run.current_head:
        return _refused_budget_extension(
            "current HEAD differs from the Run's recorded end HEAD", run,
        )
    if not facts.clean or facts.unresolved_submodules:
        return _refused_budget_extension(
            "worktree is not clean with resolved submodules", run,
        )
    if not _recovery_commission_identity_ok(repository, checkout_dir, authorized):
        return _refused_budget_extension(
            "Commission or execution envelope identity changed since authorization", run,
        )
    try:
        # Same pre-mutation format refusal as the mechanical-recovery path:
        # a recorded budget extension continues the Run on its own pinned
        # envelope, so a role-keyed (format 1) one is refused by name before
        # the grant is recorded, not after.
        _pinned_configuration(checkout_dir, authorized)
        _verify_identities_unchanged(prelaunch)
    except LifecycleError as error:
        return _refused_budget_extension(str(error), run)
    try:
        engine_argv0 = _resolve_engine_command()[0]
    except RuntimeError as error:
        return _refused_budget_extension(str(error), run)
    if not os.path.isfile(engine_argv0) or not os.access(engine_argv0, os.X_OK):
        return _refused_budget_extension(
            f"no engine executable is available for a continuation: {engine_argv0}", run,
        )
    granted_at = _utc_timestamp()
    try:
        extended = extend_hop_budget(
            run, additional_hops=additional_hops, authority=authority,
            granted_at=granted_at, policy_max_autonomous_hops=policy_max_autonomous_hops,
        )
    except ReductionError as error:
        return _refused_budget_extension(f"budget extension re-verification failed: {error}", run)

    lock = try_acquire_lock(checkout_dir)
    if lock is None:
        return _refused_budget_extension(
            "active lifecycle already running for this checkout", run,
        )
    grant = extended.budget_extensions[-1]
    grant_facts = {
        "run_id": run.run_id, "work_item_id": run.work_item_id,
        "checkout_state_root": checkout_state_root_value,
        "sequence": grant.sequence, "granted_at": grant.granted_at,
        "additional_hops": grant.additional_hops,
        "hop_limit_before": grant.hop_limit_before, "hop_limit_after": grant.hop_limit_after,
        "hop_used_at_grant": grant.hop_used_at_grant,
        "run_status_at_grant": grant.run_status_at_grant,
        "stop_reason_at_grant": grant.stop_reason_at_grant,
        "current_head_at_grant": grant.current_head_at_grant,
        "authority": grant.authority, "authority_sha256": grant.authority_sha256,
        "phase": run.phase,
    }
    try:
        journal.append("budget_extension_intent", grant_facts)
        write_run_snapshot(run_path, extended)
        atomic_write_json(
            Path(checkout_state_root_value) / "checkpoint.json",
            checkpoint_projection(extended, profile),
        )
        journal.append("budget_extension_granted", grant_facts)
        _, process = _do_continuation_launch(
            repository, checkout_dir, journal, lock, authorized, prelaunch,
            current_head=facts.head, record_prefix="budget_extension",
            refusal_classification="refused_budget_extension", what="budget extension",
        )
    except LifecycleError as error:
        # The continuation engine resolved at the pre-mutation check and then
        # failed to spawn: roll the Run and checkpoint back to their
        # pre-extension state so the Run keeps its honest budget stop rather
        # than sitting in `ready` with no process driving it. The journal
        # stays append-only -- the grant record and this rollback record are
        # both kept, so the attempt is auditable -- and because the grant is
        # no longer in the Run it also does not consume the total bound.
        write_run_snapshot(run_path, run)
        atomic_write_json(
            Path(checkout_state_root_value) / "checkpoint.json",
            checkpoint_projection(run, profile),
        )
        journal.append("budget_extension_rolled_back", {
            "run_id": run.run_id, "sequence": grant.sequence, "error": str(error),
        })
        release_lock(lock)
        raise
    process.wait()
    release_lock(lock)

    engine_state_root = Path(prelaunch.data["engine_state_root"])
    continuation_classification, continued_run = _classify_from_state_root(repository, engine_state_root)
    if continuation_classification == "inconsistent":
        raise LifecycleError(
            "engine/journal facts are contradictory after a budget-extension continuation",
            classification="inconsistent",
        )
    association = json.loads((engine_state_root / "checkout-association.json").read_text(encoding="utf-8"))
    run_root = engine_state_root / "checkouts" / association["checkout_id"]
    result = LifecycleResult(
        classification=continuation_classification,
        message=(
            f"Hop budget extended by {grant.additional_hops} to {grant.hop_limit_after} on "
            f"recorded maintainer authority; classified: {continuation_classification}"
        ),
        run_id=continued_run.run_id, run_status=continued_run.status.value,
        end_head=continued_run.current_head,
        state_root=str(engine_state_root), checkout_state_root=str(run_root),
        budget_extensions=_journaled_budget_extensions(journal),
    )
    journal.append("classified", {
        "classification": result.classification, "run_id": result.run_id, "run_status": result.run_status,
        "end_head": result.end_head, "state_root": result.state_root, "checkout_state_root": result.checkout_state_root,
    })
    preservation.run_pending_preservation(repository, checkout_dir, journal)
    postrun_status = postrun.run_pending_postrun(repository, checkout_dir, journal)
    return _apply_postrun(result, postrun_status)


# --------------------------------------------------------------------------
# The shared advance/drive loop used by both ``run`` and ``resume``.
# --------------------------------------------------------------------------

def _advance(repository: Path, checkout_dir: Path, journal: Journal, *, authorize: Callable[[], tuple[JournalRecord, Any]] | None) -> LifecycleResult:
    existing_authorized = journal.latest(("authorized",))
    if existing_authorized is None:
        if authorize is None:
            raise LifecycleError("no lifecycle recorded for this checkout; nothing to resume", classification="refused_no_lifecycle")
        authorized, lock = authorize()
        held_lock = lock
    else:
        if authorize is not None:
            raise LifecycleError(
                "a lifecycle already exists for this checkout; use `wfc resume`", classification="refused_active_lifecycle",
            )
        authorized = existing_authorized
        held_lock = None

    launch_marker = journal.latest(("launch_intent", "launch_spawned", "launch_failed_no_engine"))
    if launch_marker is not None and launch_marker.kind == "launch_intent":
        if held_lock is not None:
            release_lock(held_lock)
        raise LifecycleError(
            "a launch attempt's outcome is unknown (crash between intent and completion)",
            classification="uncertain_launch",
        )

    if launch_marker is not None:
        if held_lock is not None:
            release_lock(held_lock)
        return _continue_after_launch(repository, checkout_dir, journal, authorized, launch_marker)

    lock = held_lock
    if lock is None:
        lock = try_acquire_lock(checkout_dir)
        if lock is None:
            raise LifecycleError("active lifecycle already running for this checkout", classification="refused_prelaunch")
    try:
        prelaunch = journal.latest(("prelaunch_passed",))
        if prelaunch is not None:
            # Re-entry here skips ``_do_prelaunch``, which is where a fresh
            # lifecycle refuses a role-keyed (format 1) pinned envelope. Doing
            # it again before the steps below keeps that refusal ahead of
            # ``_do_commit``, so a checkout that can never launch is never the
            # reason a Commission is committed.
            _pinned_configuration(checkout_dir, authorized)
            _verify_identities_unchanged(prelaunch)
        if prelaunch is None:
            prelaunch = _do_prelaunch(repository, checkout_dir, journal, authorized)

        probe = journal.latest(("probe_passed",))
        if probe is None:
            probe = _do_probe(repository, checkout_dir, journal, authorized)

        commit_rec = journal.latest(("commission_committed",))
        if commit_rec is None:
            commit_rec = _do_commit(repository, checkout_dir, journal, authorized)

        verify_rec = journal.latest(("verify_passed",))
        if verify_rec is None:
            verify_rec = _do_verify(repository, checkout_dir, journal, authorized, commit_rec)

        spawned, process = _do_launch(repository, checkout_dir, journal, lock, authorized, prelaunch, commit_rec)
    except LifecycleError:
        release_lock(lock)
        raise

    process.wait()
    release_lock(lock)
    return _finish_after_spawn(repository, journal, prelaunch)


def _finish_after_spawn(repository: Path, journal: Journal, prelaunch: JournalRecord) -> LifecycleResult:
    """Classify right after this very process confirmed the engine has exited.

    Only valid immediately after a ``wait()`` on a child this process itself
    spawned -- there is no lock query here because none is needed: we just
    watched the only other holder of that lock terminate.
    """

    engine_state_root = Path(prelaunch.data["engine_state_root"])
    if not engine_state_root.exists():
        result = LifecycleResult(
            classification="engine_exited_before_state", message="no provider dispatch recorded",
            state_root=str(engine_state_root),
        )
        return _record_classification_if_new(journal, result)
    classification, run = _classify_from_state_root(repository, engine_state_root)
    if classification == "inconsistent":
        raise LifecycleError("engine/journal facts are contradictory", classification="inconsistent")
    association = json.loads((engine_state_root / "checkout-association.json").read_text(encoding="utf-8"))
    run_root = engine_state_root / "checkouts" / association["checkout_id"]
    result = LifecycleResult(
        classification=classification, message=f"classified: {classification}",
        run_id=run.run_id, run_status=run.status.value, end_head=run.current_head,
        state_root=str(engine_state_root), checkout_state_root=str(run_root),
    )
    return _record_classification_if_new(journal, result)


def _continue_after_launch(
    repository: Path, checkout_dir: Path, journal: Journal, authorized: JournalRecord, launch_marker: JournalRecord,
) -> LifecycleResult:
    if launch_marker.kind == "launch_failed_no_engine":
        attempts = journal.count("launch_intent")
        if attempts >= MAX_LAUNCH_ATTEMPTS:
            raise LifecycleError(
                f"launch attempts exhausted ({attempts} of {MAX_LAUNCH_ATTEMPTS})",
                classification="refused_launch_exhausted",
            )
        lock = try_acquire_lock(checkout_dir)
        if lock is None:
            raise LifecycleError("active lifecycle already running for this checkout", classification="refused_prelaunch")
        try:
            prelaunch = journal.latest(("prelaunch_passed",))
            commit_rec = journal.latest(("commission_committed",))
            _verify_identities_unchanged(prelaunch)
            spawned, process = _do_launch(repository, checkout_dir, journal, lock, authorized, prelaunch, commit_rec)
        except LifecycleError:
            release_lock(lock)
            raise
        process.wait()
        release_lock(lock)
        return _finish_after_spawn(repository, journal, prelaunch)

    # launch_spawned: a previous (possibly now-dead) controller already launched.
    result = _evaluate(repository, checkout_dir, journal)
    if result.classification == "inconsistent":
        raise LifecycleError("engine/journal facts are contradictory", classification="inconsistent")
    return _record_classification_if_new(journal, result)


# --------------------------------------------------------------------------
# Public entry points.
# --------------------------------------------------------------------------

def _prepare_checkout(repository: Path) -> tuple[CanonicalCheckout, Path, Journal]:
    checkout = canonical_checkout(repository)
    root = state_home()
    require_disjoint_journal_root(root, checkout)
    checkout_dir = checkout_directory(checkout, root=root)
    journal = Journal(journal_path(checkout_dir))
    return checkout, checkout_dir, journal


def _apply_postrun(result: LifecycleResult, status: postrun.PostrunStatus) -> LifecycleResult:
    """Fold the post-run archive/audit/report step's outcome into the
    lifecycle result. Never changes ``classification``, ``run_id`` or any
    other engine-outcome field -- only adds a print-only notice/report and,
    on refusal only, overrides the reported exit code (``archive_failed``)."""

    if status.kind == "absent":
        return result
    if status.kind == "refused":
        return replace(
            result, postrun_exit_override=ARCHIVE_FAILED_EXIT_CODE, postrun_notice=status.notice,
        )
    if status.kind == "skipped":
        return replace(result, postrun_notice=status.notice)
    return replace(result, postrun_report_text=status.report_text)


def _refuse_inadmissible_interval(interval: object) -> None:
    """DP-7: an interval that is not admissible is refused by name, before
    anything is created, journalled or charged. ``None`` is no pacing."""

    if interval is None:
        return
    problem = interval_refusal(interval)
    if problem is not None:
        raise LifecycleError(problem, classification="refused_prelaunch")


def run_lifecycle(inputs: RunInputs) -> LifecycleResult:
    _refuse_inadmissible_interval(inputs.min_dispatch_interval_seconds)
    checkout, checkout_dir, journal = _prepare_checkout(inputs.repository)

    def authorize() -> tuple[JournalRecord, Any]:
        return _authorize(inputs, checkout_dir, journal)

    result = _advance(inputs.repository, checkout_dir, journal, authorize=authorize)
    preservation.run_pending_preservation(inputs.repository, checkout_dir, journal)
    postrun_status = postrun.run_pending_postrun(inputs.repository, checkout_dir, journal)
    return _apply_postrun(result, postrun_status)


def resume_lifecycle(repository: Path, *, preview: bool = False, out=None) -> LifecycleResult:
    checkout, checkout_dir, journal = _prepare_checkout(repository)
    if preview:
        # O10B: strictly read-only, and returns before `_advance` can take the
        # ownership lock or any other step can perform an effect. ``out`` is
        # resolved at call time, never bound as a default, so a caller (or a
        # test) that redirects ``sys.stdout`` sees the preview block.
        return _preview_recovery(
            repository, checkout_dir, journal, sys.stdout if out is None else out,
        )
    classified = journal.latest(("classified",))
    if classified is not None:
        # B, WI-WFC-RECOVERY-ROUTING-001: attempt mechanical recovery before
        # ``_advance``'s own unconditional "lifecycle already classified
        # (no-op)" shortcut would otherwise apply. ``None`` means this
        # checkout's classification was never in scope (every other
        # classification, and an "awaiting_human"/"reconcile_required" Run
        # that is not the honest mechanical-recoverable class): fall through
        # to the unchanged no-op path below, exactly as before this
        # WorkItem. A named refusal changes nothing, so preservation/postrun
        # (which key off the *cached* classification, unaffected by a
        # refusal) are skipped; a successful recovery's own further
        # ``classified`` record is handled identically to any other.
        recovered = _attempt_mechanical_recovery(repository, checkout_dir, journal, classified)
        if recovered is not None:
            if recovered.classification == "refused_not_recoverable":
                return recovered
            preservation.run_pending_preservation(repository, checkout_dir, journal)
            postrun_status = postrun.run_pending_postrun(repository, checkout_dir, journal)
            return _apply_postrun(recovered, postrun_status)
    result = _advance(repository, checkout_dir, journal, authorize=None)
    preservation.run_pending_preservation(repository, checkout_dir, journal)
    postrun_status = postrun.run_pending_postrun(repository, checkout_dir, journal)
    return _apply_postrun(result, postrun_status)


def status_lifecycle(repository: Path) -> LifecycleResult:
    checkout, checkout_dir, journal = _prepare_checkout(repository)
    return _evaluate(repository, checkout_dir, journal)


# --------------------------------------------------------------------------
# CLI.
# --------------------------------------------------------------------------

def _make_confirm(*, yes: bool, out=sys.stdout, in_=sys.stdin) -> Callable[[str, str], bool]:
    def confirm(commission_digest: str, envelope_digest: str) -> bool:
        print(f"Commission digest: sha256:{commission_digest}", file=out)
        print(f"Execution envelope digest: sha256:{envelope_digest}", file=out)
        if yes:
            return True
        if not (hasattr(in_, "isatty") and in_.isatty() and hasattr(out, "isatty") and out.isatty()):
            return False
        print("Authorize this lifecycle? [y/N] ", end="", file=out)
        answer = in_.readline().strip().lower()
        return answer in ("y", "yes")
    return confirm


def _parse_run_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="wfc run", description=__doc__)
    parser.add_argument("--repository", default=".")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--request", required=True, help="path to an already-authored Consumer Request YAML file")
    parser.add_argument("--target-dir", default=None)
    parser.add_argument(
        "--execution-default", action="append", default=[], metavar="FIELD=VALUE",
        help="one Run-wide execution field (adapter/model/reasoning/access/max_budget_usd) for every executing "
             "phase, above the committed default_execution (repeatable)",
    )
    parser.add_argument(
        "--execution-override", action="append", default=[], metavar="PHASE.FIELD=VALUE",
        help="one execution field for one executing phase; the highest precedence layer "
             "(repeatable). PHASE is a program phase, never a workflow role",
    )
    parser.add_argument(
        "--accept-execution-change", action="append", default=[], nargs="?", const=ACCEPT_WHOLESALE,
        metavar="PHASE.FIELD",
        help="state that a difference from the execution expectation `wfc request` wrote beside the "
             "request is intended (journalled; it replaces no authorization). Bare: every model and "
             "reasoning difference. adapter, access, max_budget_usd and a phase present on one side only "
             "are accepted by name only: PHASE.FIELD, or PHASE (repeatable)",
    )
    parser.add_argument(
        "--no-execution-expectation", action="store_true",
        help="do not read the execution expectation beside the request; the launched bindings are then "
             "not compared with any accepted bindings (journalled)",
    )
    parser.add_argument(
        "--expect-execution-envelope", default=None, metavar="sha256:DIGEST",
        help="refuse unless this launch resolves exactly this execution envelope digest -- a digest-only "
             "gate for a request that has no expectation file; it never loosens the file comparison",
    )
    parser.add_argument("--executable", default=DEFAULT_EXECUTABLE)
    parser.add_argument(
        "--hop-timeout-seconds", type=float, default=None,
        help=(
            "per-Hop timeout in seconds for the engine process; a CAP meant only to end a "
            "genuinely hung provider invocation, never a budget. Precedence: this flag, then "
            "the hop_timeout_seconds key in .wfc/config.yaml, then the built-in default of "
            f"{int(DEFAULT_HOP_TIMEOUT_SECONDS)} seconds (4 hours)."
        ),
    )
    parser.add_argument(
        "--min-dispatch-interval-seconds", type=float, default=None,
        help=(
            "pacing: the minimum time in seconds from the start of one Hop's dispatch to the "
            "start of the next dispatch of this Run, at most 3600; a cadence, not a budget -- "
            "a Hop that already took longer waits zero seconds. Precedence: this flag, then the "
            "min_dispatch_interval_seconds key in .wfc/config.yaml, then no pacing. A value that "
            "is not positive, not finite or above 3600 is refused before anything is created."
        ),
    )
    parser.add_argument("--yes", action="store_true")
    return parser.parse_args(argv)


def _parse_simple_args(prog: str, argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("--repository", default=".")
    return parser.parse_args(argv)


def _parse_extend_budget_args(argv: list[str]) -> argparse.Namespace:
    """O8: deliberately no ``--yes``.

    The launch ritual's ``--yes`` is an authorisation *gesture*; this command
    asks for an explicit amount and a statement of the maintainer's own
    instruction instead, and refuses a gesture in its place. Both value
    arguments are required: there is no default amount and no default
    authority statement (see `FTR-WFC-STOPPED-RUN-CONTINUATION-ECONOMY`'s
    Design section, "What this cannot enforce, stated honestly").
    """

    parser = argparse.ArgumentParser(
        prog="wfc extend-budget",
        description=(
            "Record an explicit maintainer extension of a budget-stopped Run's Hop "
            "ceiling and continue the same Run. Used Hops are never reset or refunded, "
            "the admitted Commission and its digest are never rewritten, and only the "
            "independent reviewer may ever dispose of a Finding. An agent never extends "
            "a budget without the maintainer's explicit instruction in the current "
            "session, and says so in its report."
        ),
    )
    parser.add_argument("--repository", default=".")
    parser.add_argument(
        "--additional-hops", type=int, required=True, metavar="N",
        help=(
            "how many autonomous Hops to add to this Run's effective ceiling; "
            f"at most {BUDGET_EXTENSION_MAX_PER_CALL} per call, and in total at most "
            "half the ceiling the Commission itself admitted"
        ),
    )
    parser.add_argument(
        "--authority", required=True, metavar="STATEMENT",
        help=(
            "the maintainer's own instruction, quoted, recorded verbatim in the Run, "
            "the journal and the archive; a bare authorisation token is refused"
        ),
    )
    parser.add_argument(
        "--preview", action="store_true",
        help="print the confirmation block and change nothing at all",
    )
    return parser.parse_args(argv)


def _print_result(result: LifecycleResult) -> None:
    print(f"CLASSIFICATION: {result.classification}")
    print(f"MESSAGE: {result.message}")
    if result.run_id:
        print(f"RUN ID: {result.run_id}")
    if result.run_status:
        print(f"RUN STATUS: {result.run_status}")
    if result.end_head:
        print(f"END HEAD: {result.end_head}")
    if result.state_root:
        print(f"STATE ROOT: {result.state_root}")
    if result.checkout_state_root:
        print(f"CHECKOUT STATE ROOT: {result.checkout_state_root}")
    _print_budget_extensions(result)
    _print_recovery_events(result)
    _print_dispatch_hold(result)
    _print_proposed_findings(result)


def _print_proposed_findings(result: LifecycleResult) -> None:
    """QW3 (C2): report-only; the Findings a stopped Hop proposed.

    They are observation, not ledger state: a stop for human authority or a
    scope change never applies a Finding delta, so without this line the stop
    reads as if nothing had been found. Agent text is printed on one line with
    no control character.
    """

    proposed = result.proposed_findings
    if not proposed:
        return
    blocking = sum(1 for item in proposed if item.get("blocking") is True)
    print(f"PROPOSED FINDINGS (observation only, not ledger state): {len(proposed)}, {blocking} blocking")
    for item in proposed:
        kind = "blocking" if item.get("blocking") is True else "non-blocking"
        print(f"  {kind}: {_stdout_safe(one_line(str(item.get('invariant'))))}")


def _print_recovery_events(result: LifecycleResult) -> None:
    """O10B: report-only; one block per same-Run recovery actually performed.

    Printed by every surface that prints a ``LifecycleResult``, so a
    recovery of this checkout's Run is never invisible on the command an
    operator actually runs.
    """

    for index, event in enumerate(result.recovery_events, start=1):
        print(f"RECOVERY {index}:")
        print(f"  class: {event.get('recovery_class')}")
        print(f"  run id: {event.get('run_id')}  phase: {event.get('phase')}")
        if event.get("interrupted_hop_id"):
            print(f"  interrupted hop: {event.get('interrupted_hop_id')} (charged; never replayed)")
        print(
            f"  resumed from: {event.get('from_status')} at "
            f"{event.get('hop_used_at_resume')} of {event.get('hop_limit_at_resume')} hops "
            "(charged; never refunded)"
        )
        print(f"  proven: {_stdout_safe(str(event.get('proven')))}")


def _print_budget_extensions(result: LifecycleResult) -> None:
    """O8: report-only; one block per recorded maintainer Hop-budget grant.

    Printed by every surface that prints a ``LifecycleResult``, so an
    extension is never invisible on the command an operator actually runs.
    """

    for extension in result.budget_extensions:
        print(f"BUDGET EXTENSION {extension.get('sequence')}:")
        print(
            f"  additional hops: {extension.get('additional_hops')} "
            f"({extension.get('hop_limit_before')} -> {extension.get('hop_limit_after')})"
        )
        print(f"  hops used at grant: {extension.get('hop_used_at_grant')} (charged; never refunded)")
        print(f"  granted at: {extension.get('granted_at')}")
        print(f"  run state at grant: {extension.get('run_status_at_grant')} ({extension.get('stop_reason_at_grant')})")
        print(f"  authority: {_stdout_safe(str(extension.get('authority')))}")
        print(f"  authority sha256: {extension.get('authority_sha256')}")


def _stdout_safe(text: str) -> str:
    """A journaled refusal reason can embed a worktree path that is not valid
    UTF-8 (``os.fsdecode`` admits lone surrogates); print it losslessly
    rather than letting a strict-encoding stdout raise ``UnicodeEncodeError``
    and abort the report before the operator sees the reason.
    """

    encoding = sys.stdout.encoding or "utf-8"
    return text.encode(encoding, "backslashreplace").decode(encoding, "replace")


def _print_preservation_status(status: preservation.PreservationStatus) -> None:
    """Report-only: never called from any BP4a write path, never mutates."""

    if status.kind == "absent":
        return
    print(f"PRESERVATION: {status.kind}")
    for key in ("ref", "commit", "tree", "file_count", "bytes", "quiescence", "reason"):
        if key in status.data:
            print(f"  {key}: {_stdout_safe(str(status.data[key]))}")


def _print_postrun_status(status: postrun.PostrunStatus) -> None:
    """Report-only: never called from any BP4a write path, never mutates."""

    if status.kind == "absent":
        return
    print(f"ARCHIVE: {status.kind}")
    for key in ("outcome", "commit", "destination_relative", "retention", "reason_code", "reason"):
        if key in status.data:
            print(f"  {key}: {_stdout_safe(str(status.data[key]))}")


def _print_postrun_notice(result: LifecycleResult) -> None:
    """``wfc run``/``wfc resume`` only: the loud ARCHIVE SKIPPED/FAILED line
    and, on a successful archive, the consolidated report text."""

    if result.postrun_notice:
        print(_stdout_safe(result.postrun_notice))
    if result.postrun_report_text:
        sys.stdout.write(_stdout_safe(result.postrun_report_text))


def _resolve_hop_timeout_seconds(flag_value: float | None, repository: Path, config_path: str) -> float:
    """Precedence: the ``--hop-timeout-seconds`` flag, then ``.wfc/config.yaml``'s
    ``hop_timeout_seconds``, then ``DEFAULT_HOP_TIMEOUT_SECONDS``."""

    if flag_value is not None:
        return flag_value
    config_text = (repository / config_path).read_text(encoding="utf-8")
    config = consumer_config_from_yaml(config_text)
    if config.hop_timeout_seconds is not None:
        return config.hop_timeout_seconds
    return DEFAULT_HOP_TIMEOUT_SECONDS


def _resolve_min_dispatch_interval_seconds(
    flag_value: float | None, repository: Path, config_path: str,
) -> float | None:
    """Precedence: the ``--min-dispatch-interval-seconds`` flag, then
    ``.wfc/config.yaml``'s ``min_dispatch_interval_seconds``, then ``None`` (no
    pacing). A flag value that is not admissible is refused by name here, and a
    config value was already refused when the config was parsed (DP-7)."""

    if flag_value is not None:
        _refuse_inadmissible_interval(flag_value)
        return float(flag_value)
    config_text = (repository / config_path).read_text(encoding="utf-8")
    return consumer_config_from_yaml(config_text).min_dispatch_interval_seconds


def cmd_run(argv: list[str]) -> int:
    args = _parse_run_args(argv)
    try:
        repository = repository_identity(Path(args.repository))
        overrides = execution_overrides_from_flags(args.execution_override)
        defaults = execution_defaults_from_flags(args.execution_default)
        hop_timeout_seconds = _resolve_hop_timeout_seconds(args.hop_timeout_seconds, repository, args.config)
        min_dispatch_interval_seconds = _resolve_min_dispatch_interval_seconds(
            args.min_dispatch_interval_seconds, repository, args.config,
        )
        inputs = RunInputs(
            repository=repository, config_path=args.config, request_path=Path(args.request).resolve(),
            target_dir=args.target_dir, overrides=overrides, executable=args.executable,
            hop_timeout_seconds=hop_timeout_seconds, confirm=_make_confirm(yes=args.yes),
            execution_defaults=defaults, announce=print,
            min_dispatch_interval_seconds=min_dispatch_interval_seconds,
            expectation=ExpectationStatements(
                accept_changes=accept_changes_from_flags(args.accept_execution_change),
                ignore=args.no_execution_expectation,
                expected_digest=expected_digest_from_flag(args.expect_execution_envelope),
            ),
        )
        result = run_lifecycle(inputs)
    except (LifecycleError, CommissionError, GitPreflightError, JournalError, OSError) as error:
        classification = getattr(error, "classification", "refused_prelaunch")
        print(f"wfc run: {error}", file=sys.stderr)
        return EXIT_CODES.get(classification, 2)
    _print_result(result)
    _print_postrun_notice(result)
    return result.exit_code


def _parse_resume_args(argv: list[str]) -> argparse.Namespace:
    """O10B: ``wfc resume`` gains exactly one flag, ``--preview``.

    Deliberately not a separate ``wfc preview-recovery`` subcommand: a
    preview of a command belongs to that command, as O8 already decided for
    ``wfc extend-budget --preview``; and deliberately not the default, which
    would silently change ``wfc resume``'s behaviour for every other
    classification.
    """

    parser = argparse.ArgumentParser(
        prog="wfc resume",
        description=(
            "Continue an already-authorized checkout from its journal and filesystem "
            "facts. For a Run whose own recorded facts satisfy one of the same-Run "
            "recovery predicates -- a recoverable durable-artifact anomaly, a "
            "proven-quiescent post-dispatch interruption, or a dispatch hold that has "
            "been withdrawn with `wfc hold --release` -- it recovers that identical "
            "Run: the stopped Hop stays charged, the interrupted invocation is never "
            "replayed, and every other stop keeps refusing by name."
        ),
    )
    parser.add_argument("--repository", default=".")
    parser.add_argument(
        "--preview", action="store_true",
        help=(
            "print the recovery decision -- the class, what was proven or which element "
            "would refuse, and what resume would then do -- and change nothing at all"
        ),
    )
    return parser.parse_args(argv)


def cmd_resume(argv: list[str]) -> int:
    args = _parse_resume_args(argv)
    try:
        repository = repository_identity(Path(args.repository))
        result = resume_lifecycle(repository, preview=args.preview)
    except (LifecycleError, CommissionError, GitPreflightError, JournalError, OSError) as error:
        classification = getattr(error, "classification", "refused_prelaunch")
        print(f"wfc resume: {error}", file=sys.stderr)
        return EXIT_CODES.get(classification, 2)
    _print_result(result)
    _print_postrun_notice(result)
    if result.classification == RECOVERY_PREVIEW_CLASSIFICATION:
        # A preview reports successfully that it changed nothing; it is not
        # a Run outcome and therefore carries no EXIT_CODES value.
        return 0
    return result.exit_code


def cmd_extend_budget(argv: list[str]) -> int:
    args = _parse_extend_budget_args(argv)
    try:
        repository = repository_identity(Path(args.repository))
        result = extend_budget_lifecycle(
            repository, additional_hops=args.additional_hops, authority=args.authority,
            preview=args.preview,
        )
    except (LifecycleError, CommissionError, GitPreflightError, JournalError, OSError) as error:
        classification = getattr(error, "classification", "refused_budget_extension")
        print(f"wfc extend-budget: {error}", file=sys.stderr)
        return EXIT_CODES.get(classification, 2)
    _print_result(result)
    _print_postrun_notice(result)
    if result.classification == BUDGET_EXTENSION_PREVIEW_CLASSIFICATION:
        # A preview reports successfully that it changed nothing; it is not
        # a Run outcome and therefore carries no EXIT_CODES value.
        return 0
    return result.exit_code


def cmd_status(argv: list[str]) -> int:
    args = _parse_simple_args("wfc status", argv)
    try:
        repository = repository_identity(Path(args.repository))
        result = status_lifecycle(repository)
        preservation_status = preservation.latest_preservation_status(repository)
        postrun_status = postrun.latest_postrun_status(repository)
    except (CommissionError, GitPreflightError, JournalError, OSError) as error:
        print(f"wfc status: {error}", file=sys.stderr)
        return 2
    _print_result(result)
    _print_preservation_status(preservation_status)
    _print_postrun_status(postrun_status)
    # ``status`` is purely read-only reporting (like the legacy
    # ``--state-root`` status, which always exits 0): a 0 exit means the
    # report was produced truthfully, not that the reported state is good
    # news. Only "nothing to report" is itself a failure to report anything.
    return 0 if result.classification != "no_lifecycle" else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["run"]:
        return cmd_run(args[1:])
    if args[:1] == ["resume"]:
        return cmd_resume(args[1:])
    if args[:1] == ["status"]:
        return cmd_status(args[1:])
    if args[:1] == ["extend-budget"]:
        return cmd_extend_budget(args[1:])
    print("wfc: expected one of: run, resume, status, extend-budget", file=sys.stderr)
    return 2
