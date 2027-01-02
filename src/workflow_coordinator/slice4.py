"""The provider-capable Hop boundary on the engine's production path.

The engine's dispatch frame runs every Hop through `run_real_one_hop` (dispatch
marker, uncertain-dispatch recovery, then the vertical Hop) and completes an
interrupted accepted Hop through `complete_accepted_hop`; the checkout
association it registers and validates keeps the state root external to the
repository the agent works in. The proof harness calls the same entry point.
Without an injected execution port a concrete Codex CLI adapter is constructed
here; this is not an adapter registry.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Mapping

from .adapter import (
    AgentExecutionOutcome,
    AgentExecutionRequest,
    ExecutionNotStartedError,
    ExecutionResultValidationError,
    Invocation, AgentExecutionPort,
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    ResultValidationError,
    validated_result,
)
from .claude_adapter import ClaudeCliError
from .codex_adapter import CodexCliAdapter, CodexCliError
from .execution_launcher import BoundaryGrant
from .git_facts import (
    GitPreflightError, git_lock_files, observe_hop, observe_repository, preflight_hop,
)
from .evidence import (
    EvidenceOutcome,
    EvidenceRunner,
    FAIL_CLOSED_EVIDENCE_RUNNER,
    PreparedEvidenceCommand,
    acquire_evidence_liveness_lock,
    evidence_liveness_path,
    evidence_outcome,
    evidence_verdict,
    observation_error,
    observe_required_evidence,
    observed_evidence_outcome,
    runner_with_liveness_descriptor,
)
from .hop_journal import (
    EVIDENCE_TRIGGER_RESUME,
    PLAN_COMPLETE_ACCEPTED,
    HopIdentity,
    HopJournalWriter,
    JournalError,
    LiveGitState,
    hop_journal_path,
    plan_hop_recovery,
    read_hop_journal,
)
from .model import (
    DispatchMarker, ExecutionEvidenceDocument, Hop, MechanicalFacts, Observation,
    RequiredEvidenceIdentity, ResultContractKind, Run, RunStatus, WorkflowProfile,
    record_hop, result_contract_version, select_result_contract,
)
from .persistence import (
    atomic_write_json, checkpoint_projection, recover_uncertain_dispatch,
    execution_evidence_run_identity, load_dispatch_marker, observation_from_data,
    publish_execution_evidence, write_dispatch_marker, write_run_snapshot,
)
from .prompt import AgentOperatingContract, ContextItem, PromptComponent
from .reducer import (
    ACCEPTED_INVOCATION_STATUS,
    AGENT_ATTRIBUTION,
    COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP,
    ReductionError,
    hop_completion_admitted,
    reduce_result,
    resume_pending_hop,
    stop_for_hop_completion_pending,
)
from .serialization import execution_evidence_from_json
from .vertical import IgnoredStateRejection, VerticalRun, run_one_hop


class Slice4Error(RuntimeError):
    """The real-agent boundary cannot safely proceed."""


class HopCompletionNotApplicable(Slice4Error):
    """R-3's class was never in play for this state; nothing was changed.

    Distinct from a refusal on purpose: the planner's ``none``,
    ``charge_uncertain`` and ``finish_reduced`` plans name paths that already
    exist and must keep behaving exactly as they did, so a caller falls
    through to its own unchanged handling rather than reporting a refusal for
    a class that never applied.
    """


class HopCompletionRefused(Slice4Error):
    """R-3: a named refusal of a pending Hop completion; nothing was changed.

    Raised before any write on every doubtful state the planner names, and
    before any mutation for every live fact this boundary re-verifies
    itself. A caller may report it; it never means a partial completion,
    because the first write of the completion happens only after every
    refusal below is past.
    """


class EvidenceLivenessRefused(Slice4Error):
    """A dispatch refused because this Run's liveness lock is still held.

    WI-WFC-EVIDENCE-RECOVERY-FIXES-002, feature review N1: its own class, so
    the engine frame can record the one human stop this refusal deserves
    (``reducer.EVIDENCE_PROCESS_ALIVE_STOP_REASON``) instead of letting a
    Run end unexplained, while every *other* refusal of this boundary keeps
    its own meaning. Raised before any dispatch, so no provider ran and no
    Hop was charged.
    """


def dispatch_eligible(run: Run) -> bool:
    """Small fail-closed assertion at the provider-capable boundary."""
    return run.status.value == "ready" and run.hop_used < run.hop_limit


@dataclass(frozen=True)
class CheckoutAssociation:
    checkout_id: str
    canonical_path: str
    git_dir: str
    common_dir: str


@dataclass(frozen=True)
class RealHopRun:
    """A completed vertical Hop or an honestly unreduced uncertain recovery."""

    vertical: VerticalRun | None
    run: Run
    checkpoint: dict[str, object]
    outcome: AgentExecutionOutcome | None
    outcome_error: str | None = None

    @property
    def reduction(self):
        return self.vertical.reduction if self.vertical is not None else None


def _git(repository: Path, *args: str) -> str:
    completed = subprocess.run(("git", "-C", str(repository), *args), text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if completed.returncode:
        raise Slice4Error(completed.stderr.strip() or "Git fact lookup failed")
    return completed.stdout.strip()


def _facts(repository: Path) -> tuple[str, str, str]:
    root = Path(_git(repository, "rev-parse", "--show-toplevel")).resolve()
    git_dir = Path(_git(root, "rev-parse", "--absolute-git-dir")).resolve()
    common_dir = Path(_git(root, "rev-parse", "--git-common-dir"))
    if not common_dir.is_absolute():
        common_dir = (root / common_dir).resolve()
    return str(root), str(git_dir), str(common_dir)


def _require_external_state_root(state_root: Path, repository: Path) -> None:
    """Reject both nesting directions before coordinator state can be written."""
    root = state_root.resolve()
    checkout = Path(_facts(repository)[0])
    if root == checkout or checkout in root.parents or root in checkout.parents:
        raise Slice4Error("trusted state root must be disjoint from agent workspace")


def register_checkout(state_root: Path, repository: Path) -> CheckoutAssociation:
    """Create the one opaque association, or validate its existing exact facts."""
    state_root = state_root.resolve()
    _require_external_state_root(state_root, repository)
    canonical_path, git_dir, common_dir = _facts(repository)
    mapping = state_root / "checkout-association.json"
    if mapping.exists():
        return validate_checkout(state_root, repository)
    association = CheckoutAssociation(str(uuid.uuid4()), canonical_path, git_dir, common_dir)
    atomic_write_json(mapping, {"schema_version": 1, **association.__dict__})
    (state_root / "checkouts" / association.checkout_id).mkdir(parents=True, exist_ok=True)
    return association


def validate_checkout(state_root: Path, repository: Path) -> CheckoutAssociation:
    """Fail closed; a moved checkout needs explicit maintainer re-registration."""
    state_root = state_root.resolve()
    _require_external_state_root(state_root, repository)
    mapping = state_root / "checkout-association.json"
    try:
        data = json.loads(mapping.read_text(encoding="utf-8"))
        expected = CheckoutAssociation(**{key: data[key] for key in CheckoutAssociation.__dataclass_fields__})
    except (FileNotFoundError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise Slice4Error("external checkout association is absent or malformed") from error
    if (
        set(data) != {"schema_version", *CheckoutAssociation.__dataclass_fields__}
        or data.get("schema_version") != 1
        or not all(isinstance(value, str) and value for value in expected.__dict__.values())
    ):
        raise Slice4Error("external checkout association has unsupported schema")
    try:
        uuid.UUID(expected.checkout_id)
    except ValueError as error:
        raise Slice4Error("external checkout association has malformed checkout ID") from error
    actual = _facts(repository)
    if actual != (expected.canonical_path, expected.git_dir, expected.common_dir):
        raise Slice4Error("checkout/Git association mismatch; explicit maintainer re-registration required")
    return expected


def checkout_state_root(state_root: Path, association: CheckoutAssociation) -> Path:
    return state_root.resolve() / "checkouts" / association.checkout_id


def invoke_codex(
    *, repository: Path, state_root: Path, association: CheckoutAssociation,
    prompt: str, expected: Invocation, timeout_seconds: float,
    model: str, reasoning_effort: str, permitted_routes: tuple[str, ...], executable: str = "codex",
) -> AgentExecutionOutcome:
    """Compatibility wrapper for the concrete Codex execution port."""
    _require_external_state_root(state_root, repository)
    validate_checkout(state_root, repository)
    run_root = checkout_state_root(state_root, association)
    try:
        return CodexCliAdapter(
            run_root,
            model=model,
            reasoning_effort=reasoning_effort,
            executable=executable,
        ).execute(
            AgentExecutionRequest(
                expected, prompt, repository, ROUTING_RESULT_ENVELOPE_CONTRACT, timeout_seconds,
                permitted_routes=permitted_routes,
            )
        )
    except CodexCliError as error:
        raise Slice4Error(str(error)) from error


# --------------------------------------------------------------------------
# R-3, WI-WFC-EVIDENCE-RECOVERY-R3-001: completing one interrupted, accepted
# Hop -- exactly once.
#
# Reached only through an explicit ``wfc resume`` (the Front Door's third
# recovery class launches this engine; nothing here runs on a timer or on a
# fresh ``wfc run``), and only for a phase that declares
# ``evidence_inconclusive: reconcile``. It invokes no agent, makes no commit,
# charges no further Hop and reduces the Hop at most once:
#
# * **No second agent invocation.** No adapter is constructed on this path at
#   all. The accepted result is read from the Hop journal, re-validated
#   against the same contract and the same invocation identity, and used as
#   it was.
# * **No second commit.** K4: the commit state must be one a record *names*.
#   Nothing here stages, commits or completes a commit; ``trusted_commit`` is
#   not called, not even with a stored intent.
# * **No second charge.** Either the Hop is already charged (then it keeps
#   its id) or ``record_hop`` charges it once, which refuses a duplicate id
#   by itself (``model.py``'s own check).
# * **No second reduction, and no mixed attempt.** A complete ``passed`` or
#   ``failed`` attempt on the completing HEAD is used as recorded; anything
#   else runs the *whole* declared sequence again as one new attempt, under
#   the durable attempt cap.
# --------------------------------------------------------------------------

def _live_git_state(repository: Path, *, base_head: str) -> LiveGitState | None:
    """Observe the live facts the planner compares against the records.

    Read-only and trusted: ``observe_repository`` and ``observe_hop`` are the
    product's own observations, and ``git_lock_files`` the checkpoint's G6
    condition. ``None`` means "could not be observed at all", which the
    planner turns into a refusal rather than an assumption.
    """

    try:
        facts = observe_repository(repository)
        delta = observe_hop(
            repository, base_head=base_head, claims_existing_commits=False,
        )
        locks = git_lock_files(repository)
    except (GitPreflightError, OSError, ValueError):
        return None
    return LiveGitState(
        head=facts.head,
        clean=facts.clean and not facts.unresolved_submodules,
        commits_since_base=delta.actual_commits,
        lock_files=locks,
        anomalies=delta.anomalies,
    )


def _recorded_plan_matches(
    recorded: tuple[Mapping[str, object], ...],
    prepared: tuple[RequiredEvidenceIdentity, ...],
) -> bool:
    """Whether the Commission's prepared sequence is the recorded one.

    Compares exactly what K6 makes repeatable: the command names, the
    authored argv digests and the timeouts. The executable's own resolution
    facts are deliberately *not* compared -- repairing the environment is a
    reason to resume, and each Observation records its own resolution -- and
    the preview states that difference to the human instead.
    """

    return tuple(
        (
            str(item.get("command_name")),
            str(item.get("argv_digest")),
            item.get("timeout_seconds"),
        )
        for item in recorded
    ) == tuple(
        (item.command_name, item.argv_digest, item.timeout_seconds) for item in prepared
    )


def complete_accepted_hop(
    run: Run,
    profile: WorkflowProfile,
    repository: Path,
    *,
    state_root: Path,
    association: CheckoutAssociation,
    evidence_runner: EvidenceRunner = FAIL_CLOSED_EVIDENCE_RUNNER,
    evidence_commands: dict[str, PreparedEvidenceCommand] | None = None,
    publish_completion_evidence: "Callable[[Mapping[str, object]], None] | None" = None,
) -> RealHopRun:
    """Complete the Run's one interrupted accepted Hop, or refuse by name.

    Every refusal is a ``HopCompletionRefused`` raised before the first
    write, so a refused call leaves ``run.json``, the dispatch marker, the
    Hop journal and the repository byte-identical.

    The order is the one the invariants need, not a convenient one: read the
    records, observe live Git, take the pure plan, re-validate the stored
    result, compute the normalized charge and its pure transition back to
    running, re-validate a recorded attempt's Observations or prove that no
    evidence process of this Hop is alive -- and only then write: the
    normalized charge *durably*, then run or reuse exactly one attempt, then
    reduce at most once (N2, WI-WFC-EVIDENCE-RECOVERY-FIXES-002: every one
    of those refusals used to sit behind the normalization's own write).
    """

    if validate_checkout(state_root, repository) != association:
        raise HopCompletionRefused("provided checkout association does not match trusted state")
    run_root = checkout_state_root(state_root, association)
    dispatch_path = run_root / "dispatch.json"
    evidence_path = run_root / "execution-evidence.json"
    prepared = evidence_commands or {}

    def evidence_text() -> str | None:
        return evidence_path.read_text(encoding="utf-8") if evidence_path.exists() else None

    marker: DispatchMarker | None = None
    marker_error: str | None = None
    if dispatch_path.exists():
        try:
            marker = load_dispatch_marker(dispatch_path)
        except Exception as error:
            # Not raised here: the planner decides whether this class owns
            # the state at all, so an unreadable marker on a Run this class
            # does not own stays the pre-existing path's business.
            marker_error = f"the dispatch marker is not readable: {error}"
    journal_error: str | None = None
    records: tuple | None = ()
    if marker_error is None:
        try:
            records = read_hop_journal(hop_journal_path(run_root))
        except (JournalError, OSError, ValueError) as error:
            records, journal_error = None, f"{type(error).__name__}: {error}"

    live = _live_git_state(
        repository, base_head=marker.base_head if marker is not None else run.current_head,
    )
    plan = plan_hop_recovery(
        run, marker, records, live, profile,
        journal_error=journal_error, marker_error=marker_error,
    )
    if plan.plan != PLAN_COMPLETE_ACCEPTED:
        if plan.in_scope:
            raise HopCompletionRefused(plan.reason or "the recovery plan is refused")
        raise HopCompletionNotApplicable(
            f"this Run holds no completable accepted Hop (plan {plan.plan})"
        )
    assert marker is not None and live is not None and plan.facts is not None
    facts = plan.facts
    completing_head = plan.completing_head
    hop_id = marker.hop_id
    phase = profile.phases[run.phase]

    # The result the Coordinator accepted, re-validated from the recorded
    # canonical bytes against the same contract and the same invocation
    # identity. Nothing here trusts the record's own word for either.
    selected_kind = select_result_contract(profile, phase, run)
    selected_version = result_contract_version(selected_kind, profile, phase, run)
    if (
        facts.result_contract_kind != selected_kind.value
        or facts.result_contract_version != selected_version
    ):
        raise HopCompletionRefused(
            "the recorded result contract "
            f"{facts.result_contract_kind}@{facts.result_contract_version} is not the one "
            f"this phase selects ({selected_kind.value}@{selected_version})"
        )
    try:
        result = validated_result(
            facts.accepted_result_canonical,
            Invocation(run.run_id, hop_id, marker.invocation_id),
            selected_version,
            ResultContractKind(facts.result_contract_kind),
        )
    except (ResultValidationError, ValueError) as error:
        raise HopCompletionRefused(
            f"the recorded accepted result no longer validates: {error}"
        ) from error

    required_plan = tuple(
        RequiredEvidenceIdentity(
            command_name=prepared[name].command_name,
            argv_digest=prepared[name].argv_digest,
            timeout_seconds=prepared[name].timeout_seconds,
        )
        for name in phase.evidence
        if name in prepared
    )
    if len(required_plan) != len(phase.evidence):
        raise HopCompletionRefused(
            "the phase's declared evidence commands are not all prepared for this "
            "continuation"
        )
    last_attempt = facts.last_attempt
    if last_attempt is not None and not _recorded_plan_matches(
        last_attempt.plan, required_plan
    ):
        raise HopCompletionRefused(
            "the declared evidence sequence changed since the recorded attempt: the "
            "recorded command names, argv digests and timeouts are not the prepared ones"
        )

    # ---- the charge this completion would normalize, computed only ------
    # Nothing is written yet (N2, WI-WFC-EVIDENCE-RECOVERY-FIXES-002): the
    # pending shape, the pure transition back to running, the recorded
    # Observations and the liveness proof are all decided *before* the first
    # write, so a refusal of any of them leaves this Run byte-identical.
    pending: Run | None = None
    if run.status is not RunStatus.RECONCILE_REQUIRED:
        charged = record_hop(
            run,
            Hop(
                hop_id,
                marker.sequence,
                run.phase,
                facts.workflow_role,
                "fresh",
                "local",
                "local",
                marker.base_head,
                completing_head,
                tuple((facts.commit_observed or {}).get("actual_commits") or ()),
                ACCEPTED_INVOCATION_STATUS,
                result.outcome.value,
                (),
                result.evidence_refs,
                None,
                None,
                result.summary,
                AGENT_ATTRIBUTION,
                None,
                selected_kind,
                selected_version,
            ),
        )
        pending = stop_for_hop_completion_pending(charged).run
    try:
        running = resume_pending_hop(
            run if pending is None else pending, profile, current_head=completing_head,
        )
    except ReductionError as error:
        raise HopCompletionRefused(
            f"the pending Hop could not be returned to running: {error}"
        ) from error

    # ---- the evidence: reuse one conclusive attempt, or run one anew ----
    identity = HopIdentity(
        run_id=marker.run_id, hop_id=hop_id, sequence=marker.sequence,
        invocation_id=marker.invocation_id,
    )
    observation_errors: tuple[str, ...] = ()
    post_evidence_anomalies: tuple[str, ...] = ()
    recorded_observations: tuple[Observation, ...] = ()
    liveness = None
    if plan.reusable_attempt is not None:
        recorded_observations = _recorded_observations(
            records or (), hop_id=hop_id, attempt=plan.reusable_attempt,
        )
        # The same boundary validation a freshly observed Observation passes,
        # re-applied to the recorded one against the command authority this
        # continuation prepared: a recorded Observation is used *as
        # recorded*, but only once it still matches the command it claims to
        # be an observation of.
        for item in recorded_observations:
            error = observation_error(item, expected=prepared[item.command_name]) if (
                item.command_name in prepared
            ) else f"no prepared command named {item.command_name}"
            if error is not None:
                raise HopCompletionRefused(
                    f"the recorded Observation of attempt {plan.reusable_attempt} does "
                    f"not match its prepared command: {error}"
                )
    else:
        # Checkpoint P3: no new attempt starts until this is proven. A
        # signal that cannot be evaluated counts as "alive". Taken here, as
        # the last refusal before the first write, and held until this Hop's
        # one attempt is over.
        liveness = acquire_evidence_liveness_lock(evidence_liveness_path(run_root))
        if liveness is None:
            raise HopCompletionRefused(
                "an evidence process of this Hop may still be alive: the Run's evidence "
                "liveness lock is held by a process that inherited it"
            )

    # ---- from here on this Run is written ------------------------------
    try:
        if pending is not None:
            _write_pending(
                run_root, pending, profile, marker=marker, evidence_json=evidence_text(),
            )
            run = pending
        hop_journal = HopJournalWriter(hop_journal_path(run_root), identity=identity)
    except BaseException:
        # The liveness lock is taken before this write (N2), so a write that
        # fails must not leave this process holding it: the next resume
        # would then refuse its own Run as possibly alive.
        if liveness is not None:
            liveness.release()
        raise
    if plan.reusable_attempt is not None:
        observations = recorded_observations
        outcome_value = evidence_outcome(
            tuple(item.status for item in observations),
            integrity_error=False,
            planned_command_count=len(required_plan),
        )
        attempt_ordinal = plan.reusable_attempt
        reused = True
    else:
        attempt_ordinal = plan.next_attempt
        reused = False
        assert liveness is not None
        try:
            hop_journal.record_evidence_attempt_started(
                attempt=attempt_ordinal,
                head=completing_head,
                trigger=EVIDENCE_TRIGGER_RESUME,
                plan=[
                    {
                        "command_name": item.command_name,
                        "argv_digest": item.argv_digest,
                        "timeout_seconds": item.timeout_seconds,
                    }
                    for item in required_plan
                ],
            )

            def record_observation(ordinal, observation, boundary_error):
                hop_journal.record_evidence_command_observed(
                    attempt=attempt_ordinal,
                    ordinal=ordinal,
                    observation=observation,
                    boundary_error=boundary_error,
                )

            observations, observation_errors = observe_required_evidence(
                phase.evidence, prepared,
                runner_with_liveness_descriptor(evidence_runner, liveness.descriptor),
                on_observation=record_observation,
            )
            hop_journal.record_evidence_attempt_completed(
                attempt=attempt_ordinal,
                planned_command_count=len(required_plan),
                observed_command_count=len(observations),
            )
        finally:
            liveness.release()
        outcome_value = observed_evidence_outcome(
            observations, observation_errors, planned_command_count=len(required_plan),
        )
        post_evidence = observe_repository(repository)
        if post_evidence.head != completing_head:
            post_evidence_anomalies += (
                "post-evidence HEAD differs from trusted pre-evidence Hop end HEAD",
            )
        if not post_evidence.clean or post_evidence.unresolved_submodules:
            post_evidence_anomalies += (
                "post-evidence worktree is not clean with resolved submodules",
            )

    attempts_started = facts.attempts_started if reused else attempt_ordinal
    recorded_anomalies = tuple((facts.commit_observed or {}).get("anomalies") or ())
    trusted_commit_error = (facts.commit_observed or {}).get("trusted_commit_error")
    repository_anomaly = "; ".join(
        (
            *recorded_anomalies,
            *post_evidence_anomalies,
            f"trusted_commit:{trusted_commit_error}" if trusted_commit_error else "",
        )
    ).strip("; ") or None

    # ---- the disposition ----------------------------------------------
    still_pending = (
        outcome_value is EvidenceOutcome.INCONCLUSIVE
        and repository_anomaly is None
        and attempts_started < COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP
    )
    if still_pending:
        pending = stop_for_hop_completion_pending(running).run
        checkpoint = _write_pending(
            run_root, pending, profile, marker=marker, evidence_json=evidence_text(),
            observations=observations,
        )
        _publish_completion_evidence(
            publish_completion_evidence, run=pending, marker=marker, facts=facts,
            phase_key=run.phase, outcome=result.outcome.value,
            completing_head=completing_head, observations=observations,
            required_plan=required_plan, attempt=attempt_ordinal, reused=reused,
            evidence_outcome=outcome_value.value, pending=True,
        )
        return RealHopRun(None, pending, checkpoint, None)

    verdict = evidence_verdict(observations, observation_errors)
    reduction = reduce_result(
        running,
        result,
        profile,
        hop_id=hop_id,
        facts=MechanicalFacts(
            repository_anomaly=repository_anomaly,
            required_evidence_error=verdict.required_evidence_error,
            required_evidence_failed=verdict.required_evidence_failed,
        ),
    )
    reduced = reduction.run
    write_run_snapshot(run_root / "run.json", reduced)
    checkpoint = checkpoint_projection(
        reduced, profile, observations=observations,
        execution_evidence_json=evidence_text(), dispatch_marker=marker,
    )
    atomic_write_json(run_root / "checkpoint.json", checkpoint)
    _publish_completion_evidence(
        publish_completion_evidence, run=reduced, marker=marker, facts=facts,
        phase_key=run.phase, outcome=result.outcome.value,
        completing_head=completing_head, observations=observations,
        required_plan=required_plan, attempt=attempt_ordinal, reused=reused,
        evidence_outcome=outcome_value.value, pending=False,
    )
    # Last, and only now: the Hop is reduced and durable, so its marker has
    # nothing left to protect (J5, unchanged order).
    dispatch_path.unlink(missing_ok=True)
    return RealHopRun(None, reduced, checkpoint, None)


def _write_pending(
    run_root: Path, pending: Run, profile: WorkflowProfile, *,
    marker: DispatchMarker, evidence_json: str | None,
    observations: tuple[Observation, ...] = (),
) -> dict[str, object]:
    """Publish the pending shape durably, keeping the marker in place.

    The marker stays because the Hop is not finished: it is the only record
    that correlates ``run.json`` with the journal's Hop, and retiring it
    before the reduction would make the Hop uncompletable.
    """

    write_run_snapshot(run_root / "run.json", pending)
    checkpoint = checkpoint_projection(
        pending, profile, observations=observations,
        execution_evidence_json=evidence_json, dispatch_marker=marker,
    )
    atomic_write_json(run_root / "checkpoint.json", checkpoint)
    return checkpoint


def _recorded_observations(
    records, *, hop_id: str, attempt: int,
) -> tuple[Observation, ...]:
    """Rebuild one recorded attempt's Observations, in command order.

    I8: a complete attempt is a durable fact and is used *as recorded*. The
    projection the journal holds is the one the evidence row and the
    checkpoint already use, so nothing is re-rendered or re-judged here.
    """

    from .hop_journal import EVIDENCE_COMMAND_OBSERVED

    selected = sorted(
        (
            record for record in records
            if record.kind == EVIDENCE_COMMAND_OBSERVED
            and record.data.get("hop_id") == hop_id
            and record.data.get("attempt") == attempt
        ),
        key=lambda record: record.data.get("ordinal"),
    )
    try:
        return tuple(
            observation_from_data(record.data["observation"]) for record in selected
        )
    except (KeyError, TypeError, ValueError) as error:
        raise HopCompletionRefused(
            f"a recorded Observation of attempt {attempt} cannot be read back: {error}"
        ) from error


def _publish_completion_evidence(
    publish, *, run: Run, marker: DispatchMarker, facts, phase_key: str,
    outcome: str, completing_head: str, observations: tuple[Observation, ...],
    required_plan: tuple[RequiredEvidenceIdentity, ...], attempt: int, reused: bool,
    evidence_outcome: str, pending: bool,
) -> None:
    """Hand the completion's own evidence row to the caller that owns the file.

    J4's second disjunct made the row reconstructible from the journal; this
    is that reconstruction, published through the engine frame that owns
    ``execution-evidence.json`` rather than written here, so one list of
    attempts stays one list. Every field comes from a record or from this
    attempt's own Observations: no provider fact is invented, which is why
    ``context`` says ``resumed`` and no diagnostics are claimed.
    """

    if publish is None:
        return
    publish(
        {
            "hop_id": marker.hop_id,
            "invocation_id": marker.invocation_id,
            "phase": phase_key,
            "workflow_role": facts.workflow_role,
            "context": "resumed",
            "returncode": facts.returncode,
            "timed_out": facts.timed_out,
            "candidate_result_present": True,
            "candidate_result_sha256": facts.accepted_result_sha256,
            "outcome": outcome,
            "base_head": marker.base_head,
            "end_head": completing_head,
            "actual_commits": list(
                (facts.commit_observed or {}).get("actual_commits") or ()
            ),
            "evidence_attempt": attempt,
            "evidence_attempt_reused": reused,
            "evidence_outcome": evidence_outcome,
            "hop_completion_pending": pending,
            "required_evidence": [
                {
                    "command_name": item.command_name,
                    "argv_digest": item.argv_digest,
                    "timeout_seconds": item.timeout_seconds,
                }
                for item in required_plan
            ],
            "trusted_observations": [
                _observation_data(item) for item in observations
            ],
        }
    )


def _observation_data(observation: Observation) -> dict:
    from .persistence import observation_to_data

    return observation_to_data(observation)


def run_real_one_hop(
    run: Run, profile: WorkflowProfile, repository: Path, components: dict[str, PromptComponent],
    *, agent_operating_contract: AgentOperatingContract, state_root: Path,
    association: CheckoutAssociation, task_payload: str,
    invocation_id: str, persona: str, timeout_seconds: float, executable: str = "codex",
    model: str | None = None,
    reasoning_effort: str | None = None,
    durable_artifacts: tuple[str, ...] = (),
    adapter: AgentExecutionPort | None = None,
    context_items: tuple[ContextItem, ...] = (),
    evidence_runner: EvidenceRunner = FAIL_CLOSED_EVIDENCE_RUNNER,
    evidence_commands: dict[str, PreparedEvidenceCommand] | None = None,
    execution_binding: Mapping[str, object] | None = None,
    boundary: BoundaryGrant | None = None,
    publish_completion_evidence: Callable[[Mapping[str, object]], None] | None = None,
) -> RealHopRun:
    """Plug the concrete process boundary into the sole accepted vertical path."""
    if validate_checkout(state_root, repository) != association:
        raise Slice4Error("provided checkout association does not match trusted state")
    run_root = checkout_state_root(state_root, association)
    dispatch_path = run_root / "dispatch.json"
    evidence_path = run_root / "execution-evidence.json"

    def evidence_text() -> str | None:
        return evidence_path.read_text(encoding="utf-8") if evidence_path.exists() else None

    # R-3: before every pre-existing marker branch, and only for a phase that
    # declares the pending disposition (D17), ask the pure planner whether
    # this is the one interrupted accepted Hop it can complete. Every other
    # answer -- including every answer for every program WFC offers today --
    # falls straight through to the unchanged branches below.
    if dispatch_path.exists() and hop_completion_admitted(run, profile):
        try:
            return complete_accepted_hop(
                run, profile, repository,
                state_root=state_root, association=association,
                evidence_runner=evidence_runner,
                evidence_commands=evidence_commands,
                publish_completion_evidence=publish_completion_evidence,
            )
        except HopCompletionNotApplicable:
            # Not this class's state after all (no record names the marker's
            # Hop, the Hop is already reduced, the charge is an uncertain
            # one): the unchanged branches below own it, exactly as before.
            pass
    if dispatch_path.exists():
        pending = load_dispatch_marker(dispatch_path)
        existing = next((hop for hop in run.hops if hop.hop_id == pending.hop_id), None)
        if existing is not None:
            if (
                pending.run_id != run.run_id
                or existing.sequence != pending.sequence
                or existing.base_head != pending.base_head
            ):
                raise Slice4Error("dispatch marker conflicts with completed Hop pair")
            if run.schema_version == 3 and existing.role == "uncertain_dispatch":
                if (
                    existing.outcome != "uncertain"
                    or existing.applied_route is not None
                    or existing.pre_route_anchor_sha256
                    != pending.pre_route_anchor_sha256
                ):
                    raise Slice4Error("dispatch marker conflicts with charged uncertain Hop")
                delta = observe_hop(
                    repository,
                    base_head=run.current_head,
                    allowed_paths=profile.phases[run.phase].authorized_scope,
                )
                recovered = recover_uncertain_dispatch(
                    run,
                    pending,
                    current_head=delta.end_head,
                    actual_commits=delta.actual_commits,
                )
                new_anomalies = tuple(
                    anomaly
                    for anomaly in delta.anomalies
                    if anomaly not in recovered.anomalies
                )
                if new_anomalies:
                    recovered = replace(
                        recovered,
                        anomalies=(*recovered.anomalies, *new_anomalies),
                    )
                checkpoint = checkpoint_projection(
                    recovered,
                    profile,
                    execution_evidence_json=evidence_text(),
                    dispatch_marker=pending,
                )
                write_run_snapshot(run_root / "run.json", recovered)
                atomic_write_json(run_root / "checkpoint.json", checkpoint)
                return RealHopRun(None, recovered, checkpoint, None)
            raw_evidence = evidence_text()
            if run.schema_version != 3:
                checkpoint = checkpoint_projection(
                    run, profile, execution_evidence_json=raw_evidence
                )
                atomic_write_json(run_root / "checkpoint.json", checkpoint)
                dispatch_path.unlink(missing_ok=True)
                return RealHopRun(None, run, checkpoint, None)
            if (
                existing.pre_route_anchor_sha256 is None
                or existing.pre_route_anchor_sha256
                != pending.pre_route_anchor_sha256
                or raw_evidence is None
            ):
                raise Slice4Error("dispatch marker conflicts with completed Hop pair")
            parsed_evidence = execution_evidence_from_json(raw_evidence)
            if not isinstance(parsed_evidence, ExecutionEvidenceDocument):
                raise Slice4Error("completed dispatch pair lacks schema-4 evidence")
            matching_rows = tuple(
                attempt
                for attempt in parsed_evidence.attempts
                if attempt.hop_id == existing.hop_id
            )
            if (
                len(matching_rows) != 1
                or matching_rows[0].invocation_id != pending.invocation_id
                or matching_rows[0].pre_route_anchor_sha256
                != pending.pre_route_anchor_sha256
            ):
                raise Slice4Error("dispatch marker conflicts with completed Hop pair")
            checkpoint = checkpoint_projection(
                run,
                profile,
                execution_evidence_json=raw_evidence,
                dispatch_marker=pending,
            )
            atomic_write_json(run_root / "checkpoint.json", checkpoint)
            dispatch_path.unlink(missing_ok=True)
            return RealHopRun(None, run, checkpoint, None)
        delta = observe_hop(
            repository,
            base_head=run.current_head,
            allowed_paths=profile.phases[run.phase].authorized_scope,
        )
        recovered = recover_uncertain_dispatch(
            run,
            pending,
            current_head=delta.end_head,
            actual_commits=delta.actual_commits,
        )
        checkpoint = checkpoint_projection(
            recovered,
            profile,
            execution_evidence_json=evidence_text(),
            dispatch_marker=pending,
        )
        write_run_snapshot(run_root / "run.json", recovered)
        atomic_write_json(run_root / "checkpoint.json", checkpoint)
        return RealHopRun(None, recovered, checkpoint, None)

    if not dispatch_eligible(run):
        raise Slice4Error("Run is not dispatch-eligible")
    if adapter is None and (model is None or reasoning_effort is None):
        raise Slice4Error("explicit model and reasoning are required for Codex execution")
    try:
        preflight_hop(
            repository,
            expected_repository=repository,
            expected_head=run.current_head,
        )
    except GitPreflightError as error:
        raise Slice4Error(str(error)) from error
    hop_id = f"H{run.hop_used + 1:03d}"
    marker = DispatchMarker(
        1,
        run.run_id,
        hop_id,
        run.hop_used + 1,
        invocation_id,
        run.current_head,
        1,
        None,
    )
    write_run_snapshot(run_root / "run.json", run)
    write_dispatch_marker(dispatch_path, marker)
    # Per-invocation, never per-checkout (F2); see operator.py's matching
    # comment for the identity and archive-lifetime rationale. This is the
    # second of the two construction sites <<a-carrier>> names (used only by
    # a caller that injects no adapter, e.g. the Codex proof harness) --
    # created here only in that case, since an injected adapter already
    # carries its own ``result_directory`` and its caller (operator.py's
    # dispatch frame) has already created that directory itself; creating
    # it again here too would collide with that one, not reuse it.
    channel_dir = run_root / "provider-channel" / invocation_id
    if adapter is None:
        try:
            channel_dir.mkdir(parents=True)
        except FileExistsError as error:
            raise Slice4Error(
                f"provider channel directory already exists for invocation {invocation_id}: {channel_dir}"
            ) from error
    execution_port = adapter or CodexCliAdapter(
        channel_dir,
        model=model,
        reasoning_effort=reasoning_effort,
        executable=executable,
        boundary=boundary,
    )

    def require_registered_checkout() -> None:
        if validate_checkout(state_root, repository) != association:
            raise Slice4Error("provided checkout association does not match trusted state")

    def recover_uncertain(
        outcome: AgentExecutionOutcome | None,
        outcome_error: str | None = None,
        ignored_state_anomalies: tuple[str, ...] = (),
    ) -> RealHopRun:
        """Retain dispatch authority unless execution was proven absent.

        ``ignored_state_anomalies`` is the D4 refusal a rejected result
        carried (`vertical.IgnoredStateRejection`): recorded like any other
        repository anomaly, so no same-Run resume adopts that state.
        """
        delta = observe_hop(
            repository, base_head=run.current_head,
            allowed_paths=profile.phases[run.phase].authorized_scope,
        )
        recovered = recover_uncertain_dispatch(
            run, marker, current_head=delta.end_head, actual_commits=delta.actual_commits,
        )
        anomalies = (*delta.anomalies, *ignored_state_anomalies)
        if anomalies:
            recovered = replace(recovered, anomalies=(*recovered.anomalies, *anomalies))
        checkpoint = checkpoint_projection(
            recovered,
            profile,
            execution_evidence_json=evidence_text(),
            dispatch_marker=marker,
        )
        write_run_snapshot(run_root / "run.json", recovered)
        atomic_write_json(run_root / "checkpoint.json", checkpoint)
        return RealHopRun(None, recovered, checkpoint, outcome, outcome_error)

    def publish_staged(attempt):
        nonlocal marker
        marker = replace(
            marker, pre_route_anchor_sha256=attempt.pre_route_anchor_sha256
        )
        write_dispatch_marker(dispatch_path, marker)
        return publish_execution_evidence(
            evidence_path,
            execution_evidence_run_identity(run),
            attempt,
        )

    # The Hop journal is bound to exactly the identity the marker above was
    # written with, and lives beside ``run.json`` in this Run root.  It is
    # created here, at the one engine entry point every Run passes through,
    # rather than inside ``run_one_hop``, because this is the frame that
    # knows the Run root at all; a caller that drives ``run_one_hop``
    # directly (a test, the N=1 proof) journals nothing and is unchanged.
    hop_journal = HopJournalWriter(
        hop_journal_path(run_root),
        identity=HopIdentity(
            run_id=run.run_id,
            hop_id=hop_id,
            sequence=run.hop_used + 1,
            invocation_id=invocation_id,
        ),
    )

    # Checkpoint K5/P3: hold this Run's evidence liveness lock for the whole
    # Hop and let every evidence command inherit the descriptor, so that a
    # later recovery of *this* Hop has a positive "nothing of it is alive"
    # signal. Held across the provider call too, which costs nothing: the
    # engine's own death releases it unless an evidence descendant kept it.
    #
    # A lock this engine cannot take means some process that inherited it may
    # still be running. For a phase that declares the pending disposition
    # that is a fail-closed refusal before any dispatch, because the signal
    # this Hop would need is already compromised. For every other phase --
    # every program WFC offers today -- the Hop proceeds without a
    # descriptor, exactly as it did before this slice: no recovery will ever
    # consult the signal, and refusing a dispatch that used to work would be
    # a behaviour change for a program R-3 must not touch.
    liveness = acquire_evidence_liveness_lock(evidence_liveness_path(run_root))
    if liveness is None and hop_completion_admitted(run, profile):
        # N1: refused by its own class, which the engine frame records as a
        # named human stop. The marker of the dispatch that did not happen
        # is retired first, so the Run is left at a dispatch boundary with
        # no in-flight Hop to correlate.
        dispatch_path.unlink(missing_ok=True)
        raise EvidenceLivenessRefused(
            "an evidence process of this Run may still be alive: its evidence liveness "
            "lock is held by a process that inherited it"
        )
    try:
        try:
            vertical = run_one_hop(
                run, profile, repository, execution_port, components, task_payload=task_payload,
                agent_operating_contract=agent_operating_contract,
                invocation_id=invocation_id, persona=persona,
                durable_artifacts=durable_artifacts,
                execution_timeout_seconds=timeout_seconds,
                registered_checkout_validator=require_registered_checkout,
                context_items=context_items,
                evidence_runner=evidence_runner,
                evidence_commands=evidence_commands,
                execution_binding=(
                    execution_binding
                    or {
                        "adapter": "local" if adapter is not None else "codex_cli",
                        "executable": executable,
                        "model": model,
                        "reasoning": reasoning_effort,
                    }
                ),
                publish_staged_attempt=publish_staged,
                hop_journal=hop_journal,
                evidence_liveness_descriptor=(
                    None if liveness is None else liveness.descriptor
                ),
            )
        except IgnoredStateRejection as error:
            return recover_uncertain(error.outcome, str(error), error.repository_anomalies)
        except ExecutionResultValidationError as error:
            return recover_uncertain(error.outcome, str(error))
        except (CodexCliError, ClaudeCliError) as error:
            dispatch_path.unlink(missing_ok=True)
            raise Slice4Error(str(error)) from error
        except ExecutionNotStartedError:
            dispatch_path.unlink(missing_ok=True)
            raise
        except Exception:
            return recover_uncertain(None)
    finally:
        if liveness is not None:
            liveness.release()
    write_run_snapshot(run_root / "run.json", vertical.reduction.run)
    checkpoint = checkpoint_projection(
        vertical.reduction.run,
        profile,
        observations=vertical.observations,
        execution_evidence_json=evidence_text(),
        dispatch_marker=marker,
    )
    atomic_write_json(run_root / "checkpoint.json", checkpoint)
    if not vertical.hop_completion_pending:
        # R-3: a pending Hop is not finished, so its marker stays -- it is
        # the only record that correlates this Run with the journal's Hop,
        # and the completion path needs it. Every other Hop retires it here,
        # after its reduced ``run.json`` is durable, exactly as before (J5).
        dispatch_path.unlink(missing_ok=True)
    vertical = replace(vertical, checkpoint=checkpoint)
    return RealHopRun(vertical, vertical.reduction.run, checkpoint, vertical.execution_outcome)
