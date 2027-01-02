"""One-Hop Slice-3 vertical composition; Git and profile remain authoritative."""

from __future__ import annotations

import subprocess
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from .adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    AgentExecutionPort,
    AgentExecutionRequest,
    AgentExecutionOutcome,
    ExecutionNotStartedError,
    ExecutionResultValidationError,
    Invocation,
    ResultValidationError,
    validated_result,
)
from .evidence import (
    EvidenceOutcome,
    EvidenceRunner,
    FAIL_CLOSED_EVIDENCE_RUNNER,
    PreparedEvidenceCommand,
    evidence_verdict,
    observe_required_evidence,
    observed_evidence_outcome,
    runner_with_liveness_descriptor,
)
from .execution_boundary import BoundaryConfigurationError
from .execution_launcher import writable_repository_grant_roots
from .git_facts import (
    IGNORED_STATE_UNCHECKED_ANOMALY,
    GitDelta,
    GitPreflightError,
    IgnoredStateSnapshot,
    TrustedCommitError,
    commit_subject_error,
    ignored_state_anomaly,
    ignored_state_changes,
    ignored_state_unchecked_anomaly,
    observe_repository,
    observe_hop,
    preflight_hop,
    snapshot_ignored_state,
    trusted_commit,
)
from .hop_journal import (
    EVIDENCE_TRIGGER_INITIAL,
    IGNORED_STATE_CHECK_PASSED,
    HopJournalWriter,
    JournalError,
)
from .model import (
    COMMIT_ACTION,
    EDIT_ACTION,
    Hop,
    ExecutionEvidenceDocument,
    MechanicalFacts,
    Observation,
    Phase,
    ReviewAuthority,
    Run,
    RequiredEvidenceIdentity,
    StagedQualificationAttempt,
    TrustedQualificationIndex,
    WorkflowProfile,
    record_hop,
    result_contract_version,
    select_result_contract,
)
from .persistence import (
    checkpoint_projection,
    execution_evidence_run_identity,
    trusted_qualification_index_for_run,
)
from .prompt import (
    AgentOperatingContract,
    ContextItem,
    PromptComponent,
    PromptPackage,
    assemble_prompt,
)
from .reducer import (
    ACCEPTED_INVOCATION_STATUS,
    AGENT_ATTRIBUTION,
    COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP,
    DURABLE_ARTIFACT_ANOMALY_NO_COMMIT_INTENT,
    DURABLE_ARTIFACT_ANOMALY_NO_DECLARED_PATH,
    DURABLE_ARTIFACT_ANOMALY_NOT_IN_TRUSTED_COMMIT,
    DURABLE_ARTIFACT_ANOMALY_NOT_NAMED_BY_INTENT,
    DURABLE_ARTIFACT_ANOMALY_NOT_REGULAR_TRACKED_FILE,
    Reduction,
    derive_convergence_facts,
    hop_completion_admitted,
    permitted_route_keys,
    reduce_result,
    stop_for_hop_completion_pending,
    validate_convergence_route_history,
)
from .serialization import (
    canonical_candidate_result,
    canonical_candidate_result_sha256,
    execution_evidence_from_json,
    execution_evidence_to_json,
    pre_route_anchor_sha256,
)


class VerticalRunError(RuntimeError):
    """A required Slice-3 boundary failed closed before route reduction."""


@dataclass(frozen=True)
class VerticalRun:
    reduction: Reduction
    prompt: PromptPackage
    checkpoint: dict[str, object]
    terminal: str
    execution_outcome: AgentExecutionOutcome
    observations: tuple[Observation, ...]
    staged_attempt: StagedQualificationAttempt | None
    qualification_index: TrustedQualificationIndex
    execution_evidence_json: str | None
    # The phase's declared evidence sequence, in order, as the Hop planned it.
    # ``observations`` is the prefix that actually ran (fail-fast), so the two
    # together are what a reader needs to see a gate that was planned and
    # never reached. Derived once here and never re-derived by a consumer.
    required_evidence: tuple[RequiredEvidenceIdentity, ...] = ()
    # R-3: this Hop was charged and deliberately *not* reduced -- its
    # evidence did not answer and its phase declares ``reconcile``. The one
    # thing a caller must do differently is leave the dispatch marker in
    # place, because the Hop is not finished. ``False`` for every other Hop,
    # so no existing caller changes.
    hop_completion_pending: bool = False


def convergence_prompt_context(
    run: Run,
    profile: WorkflowProfile,
    qualification_index: TrustedQualificationIndex,
) -> ContextItem | None:
    """Build the complete required pre-dispatch v3 convergence projection."""

    if run.schema_version != 3 or profile.convergence is None:
        return None
    validate_convergence_route_history(run, profile, qualification_index)
    facts = derive_convergence_facts(
        run,
        qualification_index,
        profile.convergence.qualified_cycle_limit,
    )
    latest_coverage = {}
    latest_assessment = {}
    for hop in run.hops:
        for claim in hop.coverage_claims:
            latest_coverage[claim.finding_id] = {
                "source_hop_id": hop.hop_id,
                "disposition": claim.disposition.value,
                "evidence_refs": list(claim.evidence_refs),
                "attribution": "agent_attributed",
            }
        for assessment in hop.convergence_assessments:
            latest_assessment[assessment.finding_id] = {
                "source_hop_id": hop.hop_id,
                "correction_hop_id": assessment.correction_hop_id,
                "result": assessment.result.value,
                "evidence_refs": list(assessment.evidence_refs),
                "attribution": "agent_attributed",
            }
    obligations = []
    for finding in sorted(run.findings, key=lambda item: item.finding_id):
        if (
            finding.correction_obligation is None
            or finding.state.value != "open"
            or not finding.blocking
        ):
            continue
        obligations.append(
            {
                "finding_id": finding.finding_id,
                "owner": finding.correction_obligation.owner.value,
                "introduced_by_hop": finding.correction_obligation.introduced_by_hop,
                "state": finding.state.value,
                "blocking": finding.blocking,
                "coordinator_attribution": "coordinator_derived",
                "invariant": finding.invariant,
                "evidence_refs": list(finding.evidence_refs),
                "semantic_attribution": "agent_attributed",
                "latest_coverage": latest_coverage.get(finding.finding_id),
                "latest_evaluation": latest_assessment.get(finding.finding_id),
            }
        )
    escapes = []
    accepted_escapes = {
        hop.strategy_assessment.escape_hop_id for hop in run.hops
        if hop.strategy_assessment is not None and hop.strategy_assessment.result.value == "accepted"
    }
    generations: dict[str, int] = {}
    for hop in run.hops:
        if hop.route_reason and hop.route_reason.startswith("convergence_escape:"):
            triggers = tuple(
                item for item in hop.route_reason.partition(":")[2].split(",") if item
            )
            escapes.append(
                {
                    "evaluator_hop_id": hop.hop_id,
                    "triggering_finding_ids": list(triggers),
                    "trigger_generations": {item: generations.get(item, 0) for item in triggers},
                    "state": "consumed" if hop.hop_id in accepted_escapes else "unconsumed",
                    "requested_route": hop.requested_route,
                    "applied_route": hop.applied_route,
                    "route_reason": hop.route_reason,
                    "attribution": "coordinator_derived",
                    "diagnosis": next(({"hop_id": item.hop_id, "classification": item.diagnosis.classification.value, "analysis": item.diagnosis.analysis, "evidence_refs": list(item.diagnosis.evidence_refs), "attribution": "agent_attributed"} for item in run.hops if item.diagnosis is not None and item.diagnosis.escape_hop_id == hop.hop_id), None),
                    "strategy_revision": next(({"hop_id": item.hop_id, "kind": item.strategy_revision.kind.value, "plan": item.strategy_revision.plan, "evidence_refs": list(item.strategy_revision.evidence_refs), "attribution": "agent_attributed"} for item in reversed(run.hops) if item.strategy_revision is not None and item.strategy_revision.escape_hop_id == hop.hop_id), None),
                    "strategy_assessment": next(({"hop_id": item.hop_id, "result": item.strategy_assessment.result.value, "evidence_refs": list(item.strategy_assessment.evidence_refs), "attribution": "agent_attributed"} for item in reversed(run.hops) if item.strategy_assessment is not None and item.strategy_assessment.escape_hop_id == hop.hop_id), None),
                }
            )
        if hop.strategy_assessment is not None and hop.strategy_assessment.result.value == "accepted":
            for finding_id in hop.strategy_assessment.finding_ids:
                generations[finding_id] = generations.get(finding_id, 0) + 1
    payload = {
        "provenance": "coordinator_derived",
        "protocol": profile.convergence.protocol.value,
        "qualified_cycle_limit": profile.convergence.qualified_cycle_limit,
        "open_tracked_obligations": obligations,
        "convergence_facts": [
            {
                "finding_id": fact.finding_id,
                "strategy_generation": fact.strategy_generation,
                "qualified_cycle_count": fact.qualified_cycle_count,
                "qualified_cycle_limit": fact.qualified_cycle_limit,
                "goalpost_reached": fact.goalpost_reached,
                "source_evaluator_hops": list(fact.source_evaluator_hops),
                "attribution": "coordinator_derived",
            }
            for fact in facts
        ],
        "escape_routes": escapes,
    }
    return ContextItem(
        reference=f"Coordinator convergence projection for {run.run_id}",
        content="[convergence_context]\n" + json.dumps(
            payload, sort_keys=True, separators=(",", ":")
        ),
        required=True,
    )


def _subject_anomalies(
    repository: Path, commits: tuple[str, ...], run: Run, hop_id: str
) -> tuple[str, ...]:
    """Return post-acceptance diagnostics; a committed Hop must still be recorded.

    It reads each observed commit's subject line. For the trusted commit that
    is the Coordinator-composed subject (``compose_hop_commit_message``),
    which carries both identity tokens by construction; the check still keys
    on those tokens, so any other commit in the range is diagnosed as before.
    """

    anomalies: list[str] = []
    for commit in commits:
        subject = subprocess.run(
            ("git", "-C", str(repository), "show", "-s", "--format=%s", commit),
            check=True,
            text=True,
            capture_output=True,
        ).stdout.strip()
        if commit_subject_error(subject, work_item_id=run.work_item_id, hop_id=hop_id):
            anomalies.append(f"WFC-GIT-08 commit subject lacks WorkItem/Hop identity: {subject}")
    return tuple(anomalies)


def _durable_artifact_anomalies(
    repository: Path,
    phase: Phase,
    delta: GitDelta,
    durable_artifacts: tuple[str, ...],
    result,
) -> tuple[str, ...]:
    """Keep durable policy failures in the post-acceptance mechanical-facts path."""

    if (
        phase.durable_artifact.value != "required"
        or result.outcome.value not in {"completed", "changes_required"}
    ):
        return ()
    if not durable_artifacts:
        return (DURABLE_ARTIFACT_ANOMALY_NO_DECLARED_PATH,)
    if result.commit_intent is None:
        # QW3 (C1).  A disposition that asks for human authority or reports a
        # scope change *must not* carry a CommitIntent: ``permitted_intent`` in
        # ``run_one_hop`` refuses one for each of the three disposition flags
        # (``requires_human``, a non-null ``escalation``, ``scope_changed``),
        # and the Hop prompt instructs the agent accordingly.  Demanding the
        # intent here as well made the rule unsatisfiable and let a mechanical
        # anomaly preempt the semantic stop the agent legitimately raised.
        # So the missing-intent anomaly yields to precisely those three flags,
        # and the Run stops with its own ``human_authority`` / ``scope_changed``
        # reason.  The set is deliberately not wider than ``permitted_intent``'s
        # disposition refusals: an omission under any other disposition (an
        # intent that *was* admissible) still stops with the anomaly.  The
        # outcome conjunct of ``permitted_intent`` needs no counterpart here:
        # this function already returned for every outcome but ``completed``
        # and ``changes_required``.  Its remaining conjunct (a ``changes_required``
        # intent is admitted only for a gate review, and only for the declared
        # artifact) concerns what an intent may name, not the disposition, and
        # is deliberately left out: such an omission still stops with the anomaly.
        if result.requires_human or result.escalation is not None or result.scope_changed:
            return ()
        return (DURABLE_ARTIFACT_ANOMALY_NO_COMMIT_INTENT,)
    if any(path not in result.commit_intent.paths for path in durable_artifacts):
        return (DURABLE_ARTIFACT_ANOMALY_NOT_NAMED_BY_INTENT,)
    if not delta.actual_commits or any(path not in delta.changed_paths for path in durable_artifacts):
        return (DURABLE_ARTIFACT_ANOMALY_NOT_IN_TRUSTED_COMMIT,)
    for path in durable_artifacts:
        completed = subprocess.run(
            ("git", "-C", str(repository), "ls-tree", "-z", delta.end_head, "--", path),
            check=False,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        entries = tuple(filter(None, completed.stdout.split("\0")))
        try:
            metadata, tracked_path = entries[0].split("\t", 1)
            mode, object_type, object_id = metadata.split(" ", 2)
        except (IndexError, ValueError):
            mode = object_type = object_id = tracked_path = ""
        regular_versioned_file = (
            completed.returncode == 0
            and len(entries) == 1
            and tracked_path == path
            and mode in {"100644", "100755"}
            and object_type == "blob"
            and bool(object_id)
            and (repository / path).is_file()
        )
        if not regular_versioned_file:
            return (DURABLE_ARTIFACT_ANOMALY_NOT_REGULAR_TRACKED_FILE,)
    return ()


def _ignored_state_before_dispatch(
    repository: Path, phase: Phase, durable_artifacts: tuple[str, ...],
) -> IgnoredStateSnapshot | None:
    """D4/S5: the Coordinator's own snapshot of the Git-ignored entries inside
    this Hop's writable repository grants, taken before the provider runs and
    kept in this process only. Everything already there -- whatever
    authorized checkout preparation or an earlier gate left -- is the
    baseline, so state the agent leaves unchanged can never be refused.

    ``None`` when the phase grants no writable repository path: then nothing
    is computed and the Hop is exactly as before. A snapshot that cannot be
    taken (Git fails, the bounded walk is exhausted) refuses the dispatch as
    not started rather than letting the agent run unobserved.
    """

    try:
        grants = writable_repository_grant_roots(
            repository, phase.authorized_scope, durable_artifacts
        )
    except BoundaryConfigurationError as error:
        raise ExecutionNotStartedError(
            f"{IGNORED_STATE_UNCHECKED_ANOMALY} before dispatch: {error}"
        ) from error
    if not grants:
        return None
    try:
        return snapshot_ignored_state(repository, grants)
    except (GitPreflightError, OSError) as error:
        raise ExecutionNotStartedError(
            f"{IGNORED_STATE_UNCHECKED_ANOMALY} before dispatch: {error}"
        ) from error


def _ignored_state_before_evidence(
    repository: Path, before: IgnoredStateSnapshot,
) -> tuple[tuple[str, ...], dict[str, object]]:
    """Compare the grants' ignored entries with the pre-dispatch snapshot.

    Returns the refusal anomaly (empty when nothing changed) and the minimal
    record that the check ran. A comparison that cannot be completed is a
    refusal of its own, never "nothing changed" (fail closed).
    """

    record: dict[str, object] = {"grants": len(before.grants)}
    try:
        after = snapshot_ignored_state(repository, before.grants)
        changes = ignored_state_changes(repository, before, after)
    except (GitPreflightError, OSError) as error:
        return (ignored_state_unchecked_anomaly(error),), {**record, "result": "unchecked"}
    anomaly = ignored_state_anomaly(changes)
    record.update(
        entries=len(after.entries),
        result="changed" if anomaly else IGNORED_STATE_CHECK_PASSED,
        changed=len(changes),
    )
    return ((anomaly,) if anomaly else ()), record


class IgnoredStateRejection(ExecutionResultValidationError):
    """A rejected agent result whose invocation also left agent-written
    Git-ignored state inside its writable grants (D4, slice S5).

    Still an ``ExecutionResultValidationError``, so the caller charges the
    same uncertain dispatch as for any rejected result; it additionally
    records ``repository_anomalies`` on the Run, which is what makes the
    existing quiescent-interruption resume refuse by name instead of
    dispatching a fresh Hop whose baseline would include that state.
    """

    def __init__(self, outcome: AgentExecutionOutcome, message: str, repository_anomalies: tuple[str, ...]):
        super().__init__(outcome, message)
        self.repository_anomalies = repository_anomalies


def run_one_hop(
    run: Run, profile: WorkflowProfile, repository: Path, adapter: AgentExecutionPort, components: dict[str, PromptComponent],
    *, agent_operating_contract: AgentOperatingContract, task_payload: str,
    invocation_id: str, persona: str, durable_artifacts: tuple[str, ...] = (),
    execution_timeout_seconds: float = 900.0,
    registered_checkout_validator: Callable[[], None] | None = None,
    context_items: tuple[ContextItem, ...] = (),
    evidence_runner: EvidenceRunner = FAIL_CLOSED_EVIDENCE_RUNNER,
    evidence_commands: dict[str, PreparedEvidenceCommand] | None = None,
    execution_binding: Mapping[str, object] | None = None,
    publish_staged_attempt: Callable[
        [StagedQualificationAttempt], tuple[ExecutionEvidenceDocument, str]
    ] | None = None,
    hop_journal: HopJournalWriter | None = None,
    evidence_liveness_descriptor: int | None = None,
) -> VerticalRun:
    """Execute one Hop through ``adapter`` and reduce the observed facts.

    This is the production Hop composition, which the engine reaches through
    ``slice4.run_real_one_hop``; which execution port runs is the caller's.

    ``hop_journal``, when given, makes this Hop's in-flight facts durable at
    the three boundaries where they are established and nowhere else: the
    validated result and the commit plan before Git is mutated, the observed
    commit before the first evidence command, and each Observation before
    the next command starts.  Nothing below reads a record back, and no
    route or anomaly depends on one; a failed record write raises rather
    than letting the Hop proceed past a fact it failed to persist.  Omitted
    (the default), every effect and byte of this function is exactly as
    before.

    ``evidence_liveness_descriptor`` (R-3, checkpoint K5/P3) is the engine's
    already-locked liveness descriptor, inherited by every evidence command
    this Hop spawns so that a later recovery can prove no such process is
    still alive.  It grants nothing and is never the ownership lock.

    R-3 adds exactly one new disposition: a Hop whose phase declares
    ``evidence_inconclusive: reconcile`` and whose evidence did not answer
    is charged and left *unreduced* (``VerticalRun.hop_completion_pending``),
    so that a human can resume it.  Every other phase, verdict and program
    reduces exactly as before.

    D4 (slice S5 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION): for a phase
    with writable repository grants, the Git-ignored entries inside them are
    snapshotted before dispatch and compared after the agent; any agent
    change is a repository anomaly that stops the Run before a single
    evidence command runs. A phase without a writable grant computes nothing.
    """

    phase = profile.phases[run.phase]
    selected_result_contract = select_result_contract(profile, phase, run)
    selected_result_contract_version = result_contract_version(
        selected_result_contract, profile, phase, run
    )
    try:
        preflight_hop(repository, expected_repository=repository, expected_head=run.current_head)
    except GitPreflightError as error:
        raise ExecutionNotStartedError(str(error)) from error
    hop_id = f"H{run.hop_used + 1:03d}"
    invocation = Invocation(run.run_id, hop_id, invocation_id)
    try:
        prompt = assemble_prompt(
            run, phase, components, agent_operating_contract=agent_operating_contract,
            invocation=invocation, persona=persona, task_payload=task_payload,
            profile=profile,
            context=context_items,
            contract_version=selected_result_contract_version,
            result_contract_kind=selected_result_contract,
        )
    except Exception as error:
        raise ExecutionNotStartedError(str(error)) from error
    ignored_before = _ignored_state_before_dispatch(repository, phase, durable_artifacts)
    # Reuses the one canonical projection of "routes this Hop may request"
    # (also the source of ``next_permitted_route_keys``), so the dispatched
    # provider schema can never diverge from what the reducer would honor.
    # ``finding_authority`` is the same admitted phase fact the prompt header
    # projects and the reducer re-derives for its own enforcement, so the
    # dispatched Finding surface follows the phase's declared authority
    # without any phase name taking part.
    try:
        outcome = adapter.execute(AgentExecutionRequest(
            invocation, prompt.text, repository,
            ROUTING_RESULT_ENVELOPE_CONTRACT, execution_timeout_seconds,
            contract_version=selected_result_contract_version,
            result_contract_kind=selected_result_contract,
            permitted_routes=permitted_route_keys(run, profile),
            finding_authority=() if phase.review is None else phase.review.finding_authority,
        ))
        if outcome.returncode not in (None, 0) or outcome.timed_out:
            raise ExecutionResultValidationError(
                outcome,
                "agent execution provider transport did not complete cleanly",
            )
        if outcome.candidate_result is None:
            raise ExecutionResultValidationError(outcome, "agent execution produced no candidate structured result")
        try:
            result = validated_result(
                outcome.candidate_result,
                invocation,
                selected_result_contract_version,
                selected_result_contract,
            )
        except ResultValidationError as error:
            raise ExecutionResultValidationError(outcome, str(error)) from error
    except ExecutionResultValidationError as error:
        # The agent ran, but its result is not accepted: the caller charges
        # an uncertain dispatch. Whatever it left in ignored state must not
        # become the next Hop's baseline, so the D4 refusal travels with the
        # rejection and is recorded on the Run (see `IgnoredStateRejection`).
        if ignored_before is None:
            raise
        anomalies, _ = _ignored_state_before_evidence(repository, ignored_before)
        if not anomalies:
            raise
        raise IgnoredStateRejection(error.outcome, str(error), anomalies) from error
    # D4/S5: after the agent, before the trusted commit and long before any
    # evidence command. The trusted commit changes no ignored path, so this
    # is the state evidence would see. A non-empty result is a repository
    # anomaly like the dirty-worktree one -- the same mechanical human stop
    # and the same ``wfc resume`` refusal -- except that it also withholds
    # trusted evidence for this Hop: a gate must never read what the agent
    # planted. Its outcome is durable in ``hop_accepted`` before Git is
    # mutated, so no recovery can complete this Hop past it.
    ignored_state_anomalies: tuple[str, ...] = ()
    ignored_state_record: dict[str, object] | None = None
    if ignored_before is not None:
        ignored_state_anomalies, ignored_state_record = _ignored_state_before_evidence(
            repository, ignored_before
        )
    delta: GitDelta | None = None
    trusted_commit_error: str | None = None
    accepted_recorded = False

    def record_accepted(commit_plan) -> None:
        """Make fact A (and B, when there is one) durable, exactly once.

        Called from ``trusted_commit``'s pre-mutation hook on the committing
        path -- the one moment where the plan is known and no commit exists
        yet -- and once directly below for a Hop that mutates no Git at all.
        """

        nonlocal accepted_recorded
        if hop_journal is None or accepted_recorded:
            return
        hop_journal.record_hop_accepted(
            base_head=run.current_head,
            phase=run.phase,
            workflow_role=phase.role.value,
            result_contract_kind=selected_result_contract.value,
            result_contract_version=selected_result_contract_version,
            canonical_result=canonical_candidate_result(outcome.candidate_result),
            returncode=outcome.returncode,
            timed_out=outcome.timed_out,
            commit_plan=commit_plan,
            ignored_state=ignored_state_record,
        )
        accepted_recorded = True

    if result.commit_intent is not None:
        review_artifact_commit = (
            result.outcome.value == "changes_required"
            and phase.review is not None
            and phase.review.authority is ReviewAuthority.GATE
            and set(result.commit_intent.paths).issubset(durable_artifacts)
        )
        permitted_intent = (
            result.outcome.value in {"completed", "changes_required"}
            and not result.scope_changed
            and not result.requires_human
            and result.escalation is None
            and (
                result.outcome.value == "completed"
                or review_artifact_commit
            )
        )
        missing_actions = tuple(
            action
            for action in (EDIT_ACTION, COMMIT_ACTION)
            if action not in phase.authorized_actions
        )
        if missing_actions:
            # Fail closed before Git is mutated: a trusted commit of agent-created
            # semantic worktree mutation requires BOTH ``edit`` (authorizing the
            # mutation) and ``commit`` (authorizing the Coordinator's landing).  A
            # non-null CommitIntent with either authority missing can never become a
            # commit.  Any worktree mutation the agent already made is left
            # observable and surfaces as a repository anomaly below.
            joined = " and ".join(f"'{action}'" for action in missing_actions)
            noun = "action" if len(missing_actions) == 1 else "actions"
            trusted_commit_error = (
                "commit intent is not authorized: current phase does not grant the "
                f"{joined} {noun}; a trusted commit of agent-created worktree "
                f"mutation requires both '{EDIT_ACTION}' and '{COMMIT_ACTION}'"
            )
        elif not permitted_intent:
            trusted_commit_error = "commit intent is not permitted for this result disposition"
        else:
            try:
                if registered_checkout_validator is not None:
                    registered_checkout_validator()
                committed = trusted_commit(
                    repository,
                    expected_repository=repository,
                    base_head=run.current_head,
                    allowed_paths=phase.authorized_scope,
                    intent=result.commit_intent,
                    work_item_id=run.work_item_id,
                    hop_id=hop_id,
                    # Commit-message trailers: the current phase and the
                    # agent's *requested* route. The applied route does not
                    # exist yet -- it follows the commit, Evidence and routing.
                    phase=run.phase,
                    requested_route=result.requested_route,
                    # Only when there is something to record: otherwise the
                    # plan would be computed (reading every planned path)
                    # for a caller that journals nothing.
                    before_mutation=(
                        record_accepted if hop_journal is not None else None
                    ),
                )
                delta = committed.delta
            except TrustedCommitError as error:
                trusted_commit_error = str(error)
                delta = error.delta
            except JournalError:
                # Deliberately *not* folded into the boundary diagnostic
                # below, which would turn a missing record into a mere
                # ``trusted_commit`` anomaly and carry on: the write-ahead
                # record of the accepted result and the commit plan is the
                # one thing that must be durable before this Hop mutates
                # Git, so failing to write it ends the Hop here (the caller
                # charges it as an uncertain dispatch, exactly as it does
                # for any other boundary failure at this point) rather than
                # continuing towards an unrecorded commit.
                raise
            except Exception as error:
                trusted_commit_error = f"trusted commit boundary failure: {type(error).__name__}: {error}"
    # A Hop that reached no Git mutation at all -- no intent, an intent its
    # disposition or phase authority refuses, or an intent whose pre-staging
    # checks failed before anything was staged -- still owes fact A, with no
    # commit plan because no commit was ever owed or prepared.
    record_accepted(None)
    if delta is None:
        delta = observe_hop(
            repository,
            base_head=run.current_head,
            claimed_commits=result.claimed_commits,
            allowed_paths=phase.authorized_scope,
            max_commits=0,
        )
    post_acceptance_anomalies = (
        *_subject_anomalies(repository, delta.actual_commits, run, hop_id),
        *_durable_artifact_anomalies(
            repository, phase, delta, durable_artifacts, result
        ),
    )
    authorized_evidence = evidence_commands or {}
    # The phase's declared sequence, derived once here (it was derived a few
    # lines further down before this slice) so the journal's attempt plan and
    # the published attempt row are the same tuple rather than two
    # projections of it.
    required_plan = tuple(
        RequiredEvidenceIdentity(
            command_name=authorized_evidence[name].command_name,
            argv_digest=authorized_evidence[name].argv_digest,
            timeout_seconds=authorized_evidence[name].timeout_seconds,
        )
        for name in phase.evidence
    )
    record_observation: Callable[[int, Observation, str | None], None] | None = None
    if hop_journal is not None:
        # Fact C, before any evidence command is spawned: from here on the
        # Hop's commit is named by a recorded id, not inferred from content.
        hop_journal.record_commit_observed(
            base_head=delta.base_head,
            end_head=delta.end_head,
            actual_commits=delta.actual_commits,
            changed_paths=delta.changed_paths,
            commit_attempted=result.commit_intent is not None,
            trusted_commit_error=trusted_commit_error,
            anomalies=(*delta.anomalies, *post_acceptance_anomalies, *ignored_state_anomalies),
        )
    evidence_refused = bool(ignored_state_anomalies)
    if hop_journal is not None and not evidence_refused:
        # One attempt per Hop in this slice; a second attempt is a repeat of
        # evidence, which no path here performs.  The record is written even
        # for an empty plan, so "this phase owed no evidence" is a durable
        # fact rather than the absence of one.
        hop_journal.record_evidence_attempt_started(
            attempt=1,
            head=delta.end_head,
            trigger=EVIDENCE_TRIGGER_INITIAL,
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
                attempt=1,
                ordinal=ordinal,
                observation=observation,
                boundary_error=boundary_error,
            )

    if evidence_refused:
        # D4: no attempt is started and no command is spawned. The planned
        # sequence stays ``required_plan``, so "planned and never reached" is
        # visible as the difference between plan and (no) Observations.
        observations, observation_errors = (), ()
    else:
        observations, observation_errors = observe_required_evidence(
            phase.evidence, authorized_evidence,
            # Checkpoint K5/P3: every command of this attempt inherits the
            # engine's evidence liveness descriptor, when it holds one, so a
            # later recovery of this Hop has a positive "nothing is alive"
            # signal. A runner without the optional hook -- every fake, the
            # fail-closed default -- and any runner while the engine holds no
            # descriptor is used exactly as before.
            runner_with_liveness_descriptor(evidence_runner, evidence_liveness_descriptor),
            on_observation=record_observation,
        )
    if hop_journal is not None and not evidence_refused:
        hop_journal.record_evidence_attempt_completed(
            attempt=1,
            planned_command_count=len(required_plan),
            observed_command_count=len(observations),
        )
    post_evidence = observe_repository(repository)
    post_evidence_anomalies: tuple[str, ...] = ()
    if post_evidence.head != delta.end_head:
        post_evidence_anomalies += (
            "post-evidence HEAD differs from trusted pre-evidence Hop end HEAD",
        )
    if not post_evidence.clean or post_evidence.unresolved_submodules:
        post_evidence_anomalies += (
            "post-evidence worktree is not clean with resolved submodules",
        )
    verdict = evidence_verdict(observations, observation_errors)
    # Derived once, before the disposition below reads it twice: the
    # controlling repository fact of this Hop, in exactly the order and text
    # ``reduce_result`` has always received.
    repository_anomaly = "; ".join(
        (*delta.anomalies, *post_acceptance_anomalies, *ignored_state_anomalies,
         *post_evidence_anomalies,
         f"trusted_commit:{trusted_commit_error}" if trusted_commit_error else "")
    ).strip("; ") or None
    # R-3: the pending disposition of plan 5.5. Every conjunct is load
    # bearing. The phase must declare it (D17, so no ``v1`` program reaches
    # this at all); the verdict must be exactly ``inconclusive`` (a clean
    # ``fail`` is conclusive and routes, an integrity error is never
    # resumable); a journal must have recorded this attempt, since an
    # unrecorded pending Hop could never be completed; no repository anomaly
    # may be outstanding, because a controlling mechanical fact preempts
    # every evidence disposition and must still reach today's stop; and the
    # attempt allowance must not already be spent.
    evidence_outcome_value = observed_evidence_outcome(
        observations, observation_errors, planned_command_count=len(required_plan),
    )
    # This function runs exactly one attempt, the Hop's first, so one
    # attempt is durably recorded by the time the allowance is read. A cap
    # of one therefore leaves no room to wait and reduces here as `stop`
    # would, which is the degenerate case that keeps the bound honest.
    attempts_started = 1
    hop_completion_pending = (
        hop_journal is not None
        and hop_completion_admitted(run, profile)
        and evidence_outcome_value is EvidenceOutcome.INCONCLUSIVE
        and repository_anomaly is None
        and attempts_started < COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP
    )
    anchor = None
    attempt = None
    evidence_json = None
    qualification_index = TrustedQualificationIndex.empty()
    if run.schema_version == 3 and not observation_errors:
        run_identity = execution_evidence_run_identity(run)
        candidate_digest = canonical_candidate_result_sha256(outcome.candidate_result)
        anchor = pre_route_anchor_sha256(
            run_identity,
            hop_id=hop_id,
            hop_sequence=run.hop_used + 1,
            invocation_id=invocation_id,
            phase=run.phase,
            workflow_role=phase.role.value,
            outcome=result.outcome.value,
            base_head=run.current_head,
            end_head=delta.end_head,
            actual_commits=delta.actual_commits,
            candidate_result_sha256=candidate_digest,
            required_evidence=required_plan,
        )
        binding = dict(execution_binding or {})
        attempt = StagedQualificationAttempt(
            hop_id=hop_id,
            hop_sequence=run.hop_used + 1,
            invocation_id=invocation_id,
            pre_route_anchor_sha256=anchor,
            phase=run.phase,
            workflow_role=phase.role.value,
            persona=persona,
            persona_sha256=hashlib.sha256(persona.encode("utf-8")).hexdigest(),
            adapter=str(binding.get("adapter") or "local"),
            executable=str(binding.get("executable") or "local"),
            model=(
                binding.get("model")
                if isinstance(binding.get("model"), str)
                else None
            ),
            reasoning=(
                binding.get("reasoning")
                if isinstance(binding.get("reasoning"), str)
                else None
            ),
            context="fresh",
            timeout_seconds=execution_timeout_seconds,
            returncode=outcome.returncode,
            timed_out=outcome.timed_out,
            candidate_result_present=True,
            candidate_result_sha256=candidate_digest,
            publication="staged",
            outcome=result.outcome.value,
            base_head=run.current_head,
            end_head=delta.end_head,
            actual_commits=delta.actual_commits,
            required_evidence=required_plan,
            trusted_observations=observations,
            boundary=str(binding.get("boundary") or "direct"),
        )
        if publish_staged_attempt is None:
            document = ExecutionEvidenceDocument(4, run_identity, (attempt,))
            evidence_json = execution_evidence_to_json(document)
            parsed = execution_evidence_from_json(evidence_json)
            assert isinstance(parsed, ExecutionEvidenceDocument)
            document = parsed
        else:
            document, evidence_json = publish_staged_attempt(attempt)
    accepted = record_hop(
        run,
        Hop(
            hop_id,
            run.hop_used + 1,
            run.phase,
            phase.role.value,
            "fresh",
            "local",
            "local",
            run.current_head,
            delta.end_head,
            delta.actual_commits,
            ACCEPTED_INVOCATION_STATUS,
            result.outcome.value,
            (),
            result.evidence_refs,
            None,
            None,
            result.summary,
            AGENT_ATTRIBUTION,
            anchor,
            selected_result_contract,
            selected_result_contract_version,
        ),
    )
    if attempt is not None:
        qualification_index = trusted_qualification_index_for_run(accepted, document)
    if hop_completion_pending:
        # The accepted invocation is charged exactly once and keeps its Hop
        # id; its validated result, its commit state and this attempt's
        # Observations are already durable in the Hop journal. Nothing is
        # reduced: no route, no Finding delta, no stop reason of its own.
        reduction = stop_for_hop_completion_pending(accepted)
    else:
        reduction = reduce_result(
            accepted,
            result,
            profile,
            hop_id=hop_id,
            facts=MechanicalFacts(
                repository_anomaly=repository_anomaly,
                required_evidence_error=verdict.required_evidence_error,
                required_evidence_failed=verdict.required_evidence_failed,
            ),
            trusted_qualification_index=(
                qualification_index if attempt is not None else None
            ),
        )
    checkpoint = checkpoint_projection(
        reduction.run,
        profile,
        observations=observations,
        qualified_cycle_limit=(
            profile.convergence.qualified_cycle_limit
            if profile.convergence is not None
            else None
        ),
        execution_evidence_json=evidence_json,
    )
    terminal = f"{run.work_item_id}/{run.run_id} {reduction.run.status.value} {hop_id} {delta.base_head}..{delta.end_head}"
    return VerticalRun(
        reduction,
        prompt,
        checkpoint,
        terminal,
        outcome,
        observations,
        attempt,
        qualification_index,
        evidence_json,
        required_plan,
        hop_completion_pending,
    )
