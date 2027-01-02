"""Explicit workflow reduction: preemption, then finite deterministic routing."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import re

from .model import (
    COORDINATOR_HARD_MAX_AUTONOMOUS_HOPS,
    BudgetExtension,
    ConvergenceFact,
    ConvergenceAssessmentResult,
    ConvergenceRole,
    CorrectionObligation,
    CorrectionObligationOwner,
    CoverageDisposition,
    EvidenceInconclusive,
    Finding,
    FindingAuthority,
    FindingCitation,
    ExistingFindingDelta,
    FindingDeltaValue,
    FindingState,
    HopSummary,
    MechanicalFacts,
    NewFindingDelta,
    FindingTransition,
    Outcome,
    ProposedFinding,
    Reduction,
    ReviewAuthority,
    ReopenFinding,
    ResidualFinding,
    ResolveFinding,
    SupersedeFinding,
    Route,
    RouteEffect,
    RoutingResult,
    ResultValue,
    ReviewVerdict,
    StrategyAssessmentResult,
    Run,
    RunStatus,
    ResultContractKind,
    SemanticStop,
    TrustedQualificationIndex,
    WorkflowProfile,
    WorkResult,
    admits_result_contract_version,
    result_contract_version,
    select_result_contract,
)


class ReductionError(ValueError):
    """State and profile cannot be reduced without guessing."""


MECHANICAL_PREEMPTION_PREFIX = "mechanical_preemption:"

# The exact, closed vocabulary of ``vertical._durable_artifact_anomalies``
# anomaly texts -- the one class of post-acceptance mechanical stop that is
# honestly recoverable without any human decision (A, WI-WFC-RECOVERY-
# ROUTING-001). ``vertical.py`` imports these names so the anomaly text a
# boundary observes and the text this reducer recognizes can never drift
# apart. The separate ``vertical._subject_anomalies`` (WFC-GIT-08 commit
# subject) class is deliberately excluded: a malformed commit subject is a
# distinct, un-reviewed authorship defect, not a consistent post-acceptance
# fact about an otherwise-accepted Hop.
DURABLE_ARTIFACT_ANOMALY_NO_DECLARED_PATH = "required durable artifact has no declared path"
DURABLE_ARTIFACT_ANOMALY_NO_COMMIT_INTENT = "required durable artifact has no CommitIntent"
DURABLE_ARTIFACT_ANOMALY_NOT_NAMED_BY_INTENT = "required durable artifact is not named by the CommitIntent"
DURABLE_ARTIFACT_ANOMALY_NOT_IN_TRUSTED_COMMIT = "required durable artifact was not changed in the trusted commit"
DURABLE_ARTIFACT_ANOMALY_NOT_REGULAR_TRACKED_FILE = (
    "required durable artifact is absent or not a regular Git-tracked file at end HEAD"
)
RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES = frozenset({
    DURABLE_ARTIFACT_ANOMALY_NO_DECLARED_PATH,
    DURABLE_ARTIFACT_ANOMALY_NO_COMMIT_INTENT,
    DURABLE_ARTIFACT_ANOMALY_NOT_NAMED_BY_INTENT,
    DURABLE_ARTIFACT_ANOMALY_NOT_IN_TRUSTED_COMMIT,
    DURABLE_ARTIFACT_ANOMALY_NOT_REGULAR_TRACKED_FILE,
})

# O10B, WI-WFC-BETA2-O10B-001: the exact recorded shape of a post-dispatch
# interruption. Named once here so the boundary that *writes* it
# (``persistence.recover_uncertain_dispatch``) and the predicate that
# *recognizes* it (``diagnose_quiescent_interruption_recovery_eligibility``
# below) can never drift apart -- the same reason
# ``RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES`` above is imported by
# ``vertical.py`` rather than duplicated there. See
# ``FTR-WFC-ATOMIC-HOP-RECOVERY``'s Design section for why each of these is
# load-bearing rather than merely descriptive.
INTERRUPTION_RECONCILE_REASON = "interruption"
# Written for ``interruption`` *and* ``prerequisite_return`` (which is why
# the text itself is neutral); it is the Hop-level interruption facts below,
# never this text alone, that identify this class.
EXPLICIT_RESUME_STOP_REASON = "reconcile_requires_explicit_resume"
INTERRUPTION_RECONCILE_QUESTION = "Validate current reality and explicitly authorize resume."
UNCERTAIN_DISPATCH_ROLE = "uncertain_dispatch"
UNCERTAIN_DISPATCH_OUTCOME = "uncertain"
UNCERTAIN_DISPATCH_HOP_STOP_REASON = "interrupted_after_dispatch_marker"
UNCERTAIN_DISPATCH_ATTRIBUTION = "coordinator"

# R-3, WI-WFC-EVIDENCE-RECOVERY-R3-001: the pending state of an accepted Hop
# that cannot be reduced yet (plan 5.7). One new ``reconcile_reason`` value
# and no new key, in ``run.json`` or anywhere else. The Hop is charged, in
# ``run.hops``, with no applied route; the Run waits for an explicit
# ``wfc resume``, which is why it shares the neutral explicit-resume stop
# reason with the two other reconcile reasons rather than inventing one.
#
# Written only for a phase declaring ``evidence_inconclusive: reconcile``
# (decision D17), so no ``v1`` program can ever reach it.
HOP_COMPLETION_RECONCILE_REASON = "hop_completion_pending"
HOP_COMPLETION_RECONCILE_QUESTION = (
    "Validate current reality and explicitly authorize completing the pending Hop."
)
# WI-WFC-EVIDENCE-RECOVERY-FIXES-002 (feature review N1): the dispatch-time
# refusal of a Hop whose Run's evidence liveness lock is still held, which
# under K5 means a process an earlier evidence command left behind kept the
# inherited descriptor. It is the consumer's responsibility, so it is a
# recorded human stop with a named reason rather than an engine error that
# leaves the Run unexplained. Nothing is killed and no descendant guarantee
# is made or implied: the stop states what was observed and what the human
# must do.
EVIDENCE_PROCESS_ALIVE_STOP_REASON = "evidence_process_may_still_be_alive"
EVIDENCE_PROCESS_ALIVE_QUESTION = (
    "An evidence process of this Run may still be alive: the Run's evidence liveness "
    "lock is held by a process that inherited it, so no further Hop was dispatched. "
    "An evidence command must leave no process behind (the consumer's responsibility); "
    "identify and end that process, then decide how to continue from the recorded "
    "state -- salvage is the supported way on."
)

# FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, slice P1 (decision D2a): a dispatch
# hold is an ``awaiting_human`` stop discriminated by this one ``stop_reason``,
# never a new ``RunStatus``. The question is fixed text -- it names the hold and
# how to withdraw it, and never repeats the operator's own reason (that text
# stays in the hold record, as operator-supplied text, never an authority).
# One reason covers both a readable hold and a hold record that cannot be
# trusted (malformed, truncated, foreign): the second is stopped for the same
# cause -- a hold may exist -- and is withdrawn and resumed the same way, so
# the question is what names the defect (``dispatch_hold`` owns those texts).
DISPATCH_HOLD_STOP_REASON = "dispatch_hold_requested"
DISPATCH_HOLD_QUESTION = (
    "A dispatch hold is recorded for this Run, so no further Hop was dispatched. "
    "Nothing was charged and no provider was called. Withdraw it with "
    "`wfc hold --release`, then continue with `wfc resume`."
)

# HED slice 1, maintainer decision D-HED-4 (hop-evidence-diagnostics/06): the
# bounded untrusted tail of a failed gate is a *required* context item of the
# next review-less Worker Hop, never dropped silently. The dispatch frame lowers
# its per-stream bound by one named rule down to a named floor
# (``operator.UNTRUSTED_EVIDENCE_DIAGNOSTIC_PROJECTION_FLOOR_BYTES``); when even
# the floor does not fit the remaining prompt budget it records this stop
# instead of letting the refusal escape as an operator error that leaves the Run
# unexplained. Recorded before anything is charged, as the evidence-liveness
# refusal above is: no provider is called and no Hop is charged. The question is
# followed by the observed size, so the text itself is fixed.
#
# D-HED-4 part 3: the stop is recoverable by ``wfc resume`` in the sense that
# resume returns the Run to ``ready`` (``resume_after_evidence_diagnostic_context
# _stop``) and the engine then evaluates the *same* fit check at its next
# dispatch, as it does on every ``ready`` dispatch. The Front Door does not
# evaluate the check itself, so a resume while the cause persists ends in this
# same stop again, with no provider call and no Hop charged.
EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON = "evidence_diagnostic_context_does_not_fit"
EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_QUESTION = (
    "The bounded untrusted evidence output of the last failed gate does not fit the prompt "
    "context budget of the next Hop even at the smallest per-stream bound the Coordinator "
    "applies, so no Hop was dispatched. Nothing was charged and no provider was called. The "
    "output is a required context item and is never dropped silently. `wfc resume` returns "
    "this identical Run to `ready` and the engine evaluates the same fit check again at its "
    "next dispatch: it continues the Run if the block now fits and otherwise stops again with "
    "this same reason, calling no provider and charging no Hop. The check reads the Run's "
    "recorded state, the pinned Commission's prompt components and the live dispatch facts; "
    "`wfc resume` itself refuses a changed Commission, HEAD or worktree, so a Run whose "
    "pinned context is too large continues only through a successor Run."
)

#: ``Hop.invocation_status`` of an accepted invocation, and the attribution
#: it carries -- the two values ``vertical.run_one_hop`` writes for every
#: accepted Hop, named here so the completion path can write the identical
#: Hop record and the predicate below can recognize it.
ACCEPTED_INVOCATION_STATUS = "accepted"
AGENT_ATTRIBUTION = "agent"

#: The Coordinator's own cap on evidence attempts per Hop (plan 5.7, D15).
#: Counted from durable ``evidence_attempt_started`` records, so no crash can
#: reset it (I12): the first, ordinary attempt plus at most two explicitly
#: resumed re-runs. Scenario 3 of plan 5.8 is the bound's rationale -- a
#: repeat with the same signal exhausts the allowance and ends in the
#: unchanged mechanical stop, rather than retrying until green.
COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP = 3


def trusted_evaluator_qualification(
    index: TrustedQualificationIndex,
    evaluator_hop_id: str,
) -> bool:
    """Return the mechanical conjunct for one exactly correlated evaluator Hop."""

    matching = tuple(
        attempt for attempt in index.attempts if attempt.hop_id == evaluator_hop_id
    )
    if len(matching) != 1:
        return False
    attempt = matching[0]
    required = {
        (item.command_name, item.argv_digest, item.timeout_seconds)
        for item in attempt.required_evidence
    }
    observations = {
        (item.command_name, item.argv_digest, item.timeout_seconds): item.status
        for item in attempt.trusted_observations
    }
    return set(observations) == required and all(
        observations[identity] == "pass" for identity in required
    )


def derive_convergence_facts(
    run: Run,
    trusted_qualification_index: TrustedQualificationIndex,
    qualified_cycle_limit: int,
) -> tuple[ConvergenceFact, ...]:
    """Derive convergence facts from immutable accepted Hop history.

    Slice 1 admits and validates coverage, assessment correlation, evidence
    freshness, and post-assessment Finding state.  This read-side projection
    deliberately does not duplicate those admission rules or persist a shadow
    counter.  Later slices may add generation advancement; Slice 2 has no
    accepted event that can produce a generation other than zero.
    """

    if (
        isinstance(qualified_cycle_limit, bool)
        or not isinstance(qualified_cycle_limit, int)
        or qualified_cycle_limit <= 0
    ):
        raise ValueError("qualified_cycle_limit must be a positive integer")
    if run.schema_version != 3:
        return ()
    if trusted_qualification_index.run is not None:
        expected_identity = (
            run.run_id,
            run.work_item_id,
            run.profile_id,
            run.profile_revision,
        )
        actual_identity = (
            trusted_qualification_index.run.run_id,
            trusted_qualification_index.run.work_item_id,
            trusted_qualification_index.run.profile_id,
            trusted_qualification_index.run.profile_revision,
        )
        if actual_identity != expected_identity:
            raise ReductionError("trusted qualification index identity mismatch")

    eligible_findings = {
        finding.finding_id: finding
        for finding in run.findings
        if (
            finding.correction_obligation is not None
            and finding.state is FindingState.OPEN
            and finding.blocking
        )
    }
    source_hops: dict[str, list[str]] = {
        finding_id: [] for finding_id in eligible_findings
    }
    generations: dict[str, int] = {finding_id: 0 for finding_id in eligible_findings}
    hops_by_id = {hop.hop_id: hop for hop in run.hops}
    hop_order = {hop.hop_id: index for index, hop in enumerate(run.hops)}

    for evaluator_hop in run.hops:
        for assessment in evaluator_hop.convergence_assessments:
            if (
                assessment.finding_id not in eligible_findings
                or assessment.result
                is not ConvergenceAssessmentResult.CARRIED_NEW_COUNTEREXAMPLE
                or assessment.finding_id not in evaluator_hop.finding_delta_ids
                or not trusted_evaluator_qualification(
                    trusted_qualification_index, evaluator_hop.hop_id
                )
            ):
                continue
            correction_hop = hops_by_id.get(assessment.correction_hop_id)
            if (
                correction_hop is None
                or hop_order[correction_hop.hop_id] >= hop_order[evaluator_hop.hop_id]
            ):
                continue
            matching_claims = tuple(
                claim
                for claim in correction_hop.coverage_claims
                if claim.finding_id == assessment.finding_id
            )
            if (
                len(matching_claims) != 1
                or matching_claims[0].disposition is not CoverageDisposition.ADDRESSED
            ):
                continue
            source_hops[assessment.finding_id].append(evaluator_hop.hop_id)
        # An accepted assessment is the only immutable event that starts the
        # next generation; exact correlation was checked on admission.
        accepted = evaluator_hop.strategy_assessment
        if accepted is not None and accepted.result is StrategyAssessmentResult.ACCEPTED:
            for finding_id in accepted.finding_ids:
                if finding_id in generations:
                    generations[finding_id] += 1
                    source_hops[finding_id] = []

    return tuple(
        ConvergenceFact(
            finding_id=finding_id,
            strategy_generation=generations[finding_id],
            qualified_cycle_count=len(source_hops[finding_id]),
            qualified_cycle_limit=qualified_cycle_limit,
            goalpost_reached=(
                len(source_hops[finding_id]) >= qualified_cycle_limit
            ),
            source_evaluator_hops=tuple(source_hops[finding_id]),
        )
        for finding_id in sorted(eligible_findings)
    )


def validate_convergence_route_history(
    run: Run,
    profile: WorkflowProfile,
    trusted_qualification_index: TrustedQualificationIndex,
) -> None:
    """Replay-check every persisted Slice-3 escape decision.

    The Run wire provides syntax and concrete Finding identity checks.  This
    profile/evidence-aware boundary additionally proves the source phase,
    pinned route declarations, and exact post-assessment goalpost set.
    """

    if run.schema_version != 3 or not any(
        hop.route_reason is not None for hop in run.hops
    ):
        return
    if profile.schema_version != 3 or profile.convergence is None:
        raise ReductionError("Run v3 requires its pinned convergence profile")
    if (
        run.profile_id != profile.profile_id
        or run.profile_revision != profile.revision
    ):
        raise ReductionError("pinned profile identity changed")

    hop_order = {hop.hop_id: index for index, hop in enumerate(run.hops)}

    def is_budget_preempted_route(boundary: int, hop: HopSummary) -> bool:
        """Whether this persisted Hop's route was preempted by the Hop budget.

        ``reduce_result`` charges the Hop before testing the autonomous budget.
        A preempted dispatch therefore leaves the record as the final Hop and
        atomically records an exhausted, budget-stopped Run -- the live shape
        below.

        O8: a recorded maintainer budget extension releases exactly that stop,
        so the same Hop is no longer the final one and the Run is no longer
        budget-stopped, while the *historical* fact the exemption rests on --
        this Hop's route really was preempted by an exhausted budget -- is
        unchanged. The extension record is that fact's evidence: it pins the
        stop reason it was granted against and the used-Hop count at the
        grant, which is this Hop's own sequence. Without this conjunct an
        extended v3 convergence Run could never be projected again.
        """

        if (
            hop.applied_route is None
            and hop.stop_reason == "autonomous_hop_budget_exhausted"
            and any(
                extension.stop_reason_at_grant == "autonomous_hop_budget_exhausted"
                and extension.hop_used_at_grant == hop.sequence
                for extension in run.budget_extensions
            )
        ):
            return True
        return (
            hop.applied_route is None
            and hop.stop_reason == "autonomous_hop_budget_exhausted"
            and boundary == len(run.hops) - 1
            and hop.sequence == boundary + 1 == run.hop_used == run.hop_limit
            and run.status is RunStatus.AWAITING_HUMAN_BUDGET
            and run.stop_reason == "autonomous_hop_budget_exhausted"
        )

    def trigger_is_active_at(finding: Finding, boundary: int) -> bool:
        """Reconstruct the causal Finding state at a strategy-record boundary."""

        # A direct persisted state change already recorded at or before the
        # boundary is authoritative.  Otherwise replay the only v3 assessment
        # transitions from the open/blocking introduction state.
        if hop_order[finding.changed_by_hop] <= boundary:
            return finding.state is FindingState.OPEN and finding.blocking
        state, blocking = FindingState.OPEN, True
        for prior in run.hops[: boundary + 1]:
            assessment = next(
                (item for item in prior.convergence_assessments
                 if item.finding_id == finding.finding_id),
                None,
            )
            if assessment is None:
                continue
            if assessment.result is ConvergenceAssessmentResult.CLOSED:
                state = FindingState.RESOLVED
            elif assessment.result is ConvergenceAssessmentResult.RESIDUALIZED:
                state, blocking = FindingState.RESIDUAL, False
            elif assessment.result is ConvergenceAssessmentResult.SUPERSEDED:
                state = FindingState.SUPERSEDED
            else:
                state, blocking = FindingState.OPEN, True
        return state is FindingState.OPEN and blocking

    # Wire validation establishes causal correlation.  This profile-pinned
    # replay boundary additionally establishes the authority facts that live
    # reduction proves before a strategy record is admitted.
    for boundary, hop in enumerate(run.hops):
        records = (
            (ConvergenceRole.DIAGNOSIS, hop.diagnosis),
            (ConvergenceRole.REFRAME, hop.strategy_revision),
            (ConvergenceRole.STRATEGY_GATE, hop.strategy_assessment),
        )
        for expected_role, record in records:
            if record is None:
                continue
            phase = profile.phases.get(hop.phase or "")
            if (
                phase is None
                or phase.convergence_role is not expected_role
                or hop.role != phase.role.value
            ):
                raise ReductionError(
                    f"strategy record Hop {hop.hop_id} lacks its profile phase/role authority"
                )
            escape = next(
                (item for item in run.hops if item.hop_id == record.escape_hop_id),
                None,
            )
            if escape is None or escape.applied_route is None:
                raise ReductionError(
                    f"strategy record Hop {hop.hop_id} references an unapplied escape"
                )
            for finding_id in record.finding_ids:
                finding = next(
                    (item for item in run.findings if item.finding_id == finding_id),
                    None,
                )
                if finding is None or finding.correction_obligation is None or not trigger_is_active_at(finding, boundary):
                    raise ReductionError(
                        f"strategy record Hop {hop.hop_id} references a non-open, non-blocking, or untracked trigger"
                    )
            if expected_role is ConvergenceRole.STRATEGY_GATE:
                route = phase.routes.get(hop.requested_route or "")
                budget_preempted = is_budget_preempted_route(boundary, hop)
                if (
                    route is None
                    or (
                        hop.applied_route != hop.requested_route
                        and not budget_preempted
                    )
                    or (record.result is StrategyAssessmentResult.ACCEPTED and (
                        hop.outcome != Outcome.COMPLETED.value
                        or route.effect is not RouteEffect.GOTO
                        or profile.phases.get(route.target or "") is None
                        or profile.phases[route.target or ""].convergence_role is not ConvergenceRole.CORRECTOR
                    ))
                    or (record.result is StrategyAssessmentResult.CHANGES_REQUIRED and (
                        hop.outcome != Outcome.CHANGES_REQUIRED.value
                        or route.effect is not RouteEffect.GOTO
                        or profile.phases.get(route.target or "") is None
                        or profile.phases[route.target or ""].convergence_role is not ConvergenceRole.REFRAME
                    ))
                ):
                    raise ReductionError(
                        f"strategy assessment Hop {hop.hop_id} lacks route authority"
                    )
    for boundary, hop in enumerate(run.hops):
        if hop.route_reason is None:
            continue
        phase = profile.phases.get(hop.phase or "")
        if phase is None or phase.convergence_role is not ConvergenceRole.EVALUATOR:
            raise ReductionError(
                f"convergence escape Hop {hop.hop_id} is not an evaluator phase"
            )
        if (
            hop.outcome != Outcome.CHANGES_REQUIRED.value
            or hop.requested_route != phase.normal_correction_route
        ):
            raise ReductionError(
                f"convergence escape Hop {hop.hop_id} did not request its normal correction route"
            )
        escape_route = phase.routes.get(phase.escape_route or "")
        if hop.applied_route is None:
            budget_preempted = (
                hop.stop_reason == "autonomous_hop_budget_exhausted"
            )
            supervisor_pending = (
                hop.stop_reason == "supervisor_judgment_required"
                and escape_route is not None
                and escape_route.supervisor
            )
            if not (budget_preempted or supervisor_pending):
                raise ReductionError(
                    f"convergence escape Hop {hop.hop_id} lacks an applied escape route"
                )
        elif hop.applied_route != phase.escape_route:
            raise ReductionError(
                f"convergence escape Hop {hop.hop_id} applied the wrong escape route"
            )

        prefix_hops = run.hops[: boundary + 1]
        boundary_findings: list[Finding] = []
        for finding in run.findings:
            obligation = finding.correction_obligation
            introduced_at = hop_order.get(finding.introduced_by_hop)
            if obligation is None or introduced_at is None or introduced_at > boundary:
                continue
            state = FindingState.OPEN
            blocking = True
            for prior_hop in prefix_hops[introduced_at:]:
                matching = next(
                    (
                        assessment
                        for assessment in prior_hop.convergence_assessments
                        if assessment.finding_id == finding.finding_id
                    ),
                    None,
                )
                if matching is None:
                    continue
                if matching.result is ConvergenceAssessmentResult.CLOSED:
                    state = FindingState.RESOLVED
                elif matching.result is ConvergenceAssessmentResult.RESIDUALIZED:
                    state = FindingState.RESIDUAL
                    blocking = False
                elif matching.result is ConvergenceAssessmentResult.SUPERSEDED:
                    state = FindingState.SUPERSEDED
                else:
                    state = FindingState.OPEN
                    blocking = True
            boundary_findings.append(
                replace(finding, state=state, blocking=blocking)
            )
        boundary_run = replace(
            run,
            hops=prefix_hops,
            hop_used=len(prefix_hops),
            findings=tuple(boundary_findings),
        )
        expected = tuple(
            fact.finding_id
            for fact in derive_convergence_facts(
                boundary_run,
                trusted_qualification_index,
                profile.convergence.qualified_cycle_limit,
            )
            if fact.goalpost_reached
        )
        actual = tuple(hop.route_reason.removeprefix("convergence_escape:").split(","))
        if actual != expected:
            raise ReductionError(
                f"convergence escape Hop {hop.hop_id} trigger set is not replayable"
            )


def _is_recoverable_mechanical_repository_anomaly(
    run: Run, result: ResultValue, facts: MechanicalFacts, error: str,
) -> bool:
    """Decide eligibility for A's reconcile-required reclassification.

    Called only where the existing mechanical-error ordering has already
    established that ``error`` (``facts.repository_anomaly``) is the single
    controlling mechanical fact for this Hop. ``error`` is the exact,
    unjoined anomaly text: a concatenation of more than one anomaly (worktree
    dirty, moved HEAD, a WFC-GIT-08 subject defect, ...) can never equal one
    of ``RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES`` verbatim, so membership
    alone proves "worktree clean, HEAD at this Hop's own end HEAD, no other
    anomaly".
    """

    if error not in RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES:
        return False
    if facts.policy_anomaly or facts.required_evidence_error:
        return False
    if result.requires_human or result.escalation is not None:
        return False
    return not any(
        finding.state is FindingState.OPEN and finding.blocking
        for finding in run.findings
    )


def diagnose_mechanical_recovery_eligibility(run: Run) -> tuple[str | None, str | None]:
    """Decide B's recovery-predicate eligibility and, where relevant, name
    exactly which element is violated.

    Returns ``(anomaly, None)`` when every predicate element holds (B may
    proceed to its own live-fact re-verification), or ``(None, reason)``
    once a named reason is known. The one case that returns ``(None, None)``
    -- ``stop_reason`` does not even carry the ``mechanical_preemption:``
    prefix -- is the scope gate: that Run was never a candidate for this
    predicate at all (an ordinary semantic ``awaiting_human`` stop, or any
    other classification), so its caller must fall back to its own
    unrelated, pre-existing behaviour rather than naming a refusal for a
    predicate that was never in play.

    Pure and status-agnostic by design: it inspects only ``stop_reason``,
    ``semantic_stop``, ``human_question``, ``hops`` and ``findings``, so the
    identical predicate decides eligibility both for a *new* Run A classifies
    as ``reconcile_required`` and for an *already archived*, terminal
    ``awaiting_human`` Run stopped before this predicate existed (B). Any
    live-fact re-verification (current HEAD, clean worktree, remaining Hop
    budget, lifecycle/Commission identity) is a separate boundary concern
    layered on top of this result, never folded into it.
    """

    if run.stop_reason is None or not run.stop_reason.startswith(MECHANICAL_PREEMPTION_PREFIX):
        return None, None
    anomaly = run.stop_reason[len(MECHANICAL_PREEMPTION_PREFIX):]
    if not run.hops:
        return None, "the Run has no recorded Hop outcome"
    if run.semantic_stop is not None:
        return None, "the Run has an open semantic stop"
    if run.human_question is not None:
        return None, "the Run has an open human question"
    if any(finding.state is FindingState.OPEN and finding.blocking for finding in run.findings):
        return None, "the Run has an open blocking Finding"
    if anomaly not in RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES:
        return None, f"the stop reason is not the recoverable durable-artifact anomaly class: {anomaly}"
    return anomaly, None


def diagnose_quiescent_interruption_recovery_eligibility(
    run: Run,
) -> tuple[str | None, str | None]:
    """Decide O10B's quiescent-interruption eligibility and name what fails.

    Returns ``(hop_id, None)`` when every conjunct holds -- ``hop_id`` is the
    charged uncertain Hop that was proven quiescent, so a caller can name it
    -- or ``(None, reason)`` once a named reason is known, or ``(None, None)``
    for the scope gate: this Run never reached reconciliation through a
    post-dispatch interruption at all, so its caller must fall back to its
    own unrelated, pre-existing behaviour rather than naming a refusal for a
    predicate that was never in play.

    Deliberately the same shape, and the same split of concerns, as
    ``diagnose_mechanical_recovery_eligibility`` above: pure and total over
    the *persisted Run only*. Every live fact (current HEAD, clean worktree,
    remaining Hop budget, Commission and implementation identity, the
    correlated predecessor dispatch marker, predecessor liveness) is a
    separate boundary concern layered on top of this result and never folded
    into it.

    What the conjuncts prove, and why that is enough, is argued in
    ``docs/backlog/FTR-WFC-ATOMIC-HOP-RECOVERY.adoc``'s Design section. The
    short form: because the interrupted Hop stays charged and the
    interrupted invocation is never replayed, this predicate decides only
    that nothing useful is being discarded and nothing unreviewed is being
    adopted. It is *not* asked to prove the absence of side effects outside
    Git, which no primitive here can prove and on which this class
    therefore does not rely.

    An open blocking Finding is deliberately *not* a refusal here (unlike
    the durable-artifact predicate above, whose own conjunct is unchanged):
    an interrupted correction Hop with an open Finding is exactly the case
    this record's "Case A" names as the valid same-Run resume, resume
    changes no Finding state, and Finding disposition stays entirely with
    the independent reviewer. The resumed phase receives precisely the Run
    state it would have received had the interrupted invocation returned an
    empty failed result.
    """

    if (
        run.status is not RunStatus.RECONCILE_REQUIRED
        or run.reconcile_reason != INTERRUPTION_RECONCILE_REASON
    ):
        return None, None

    # In scope from here on: every exit below names its own refusal.
    if run.stop_reason != EXPLICIT_RESUME_STOP_REASON:
        return None, (
            "the Run's stop reason is not the interrupted-dispatch reconcile reason: "
            f"{run.stop_reason}"
        )
    if run.human_question != INTERRUPTION_RECONCILE_QUESTION:
        # ``record_hop`` clears ``human_question`` before ``require_reconcile``
        # writes this exact boilerplate, and an idempotent re-entry preserves
        # it, so anything else here is a question some other path left open.
        return None, "the Run has an open human question of its own"
    if run.semantic_stop is not None:
        return None, "the Run has an open semantic stop"
    if run.anomalies:
        return None, (
            "the interrupted invocation left recorded repository anomalies: "
            + "; ".join(run.anomalies)
        )
    if not run.hops:
        return None, "the Run has no recorded Hop outcome"

    hop = run.hops[-1]
    if hop.role != UNCERTAIN_DISPATCH_ROLE:
        return None, (
            "the Run's last Hop is not the Coordinator's charged uncertain Hop: "
            f"{hop.hop_id} ({hop.role})"
        )
    if (
        hop.outcome != UNCERTAIN_DISPATCH_OUTCOME
        or hop.stop_reason != UNCERTAIN_DISPATCH_HOP_STOP_REASON
        or hop.attribution != UNCERTAIN_DISPATCH_ATTRIBUTION
    ):
        return None, (
            f"the charged uncertain Hop {hop.hop_id} does not carry the recorded "
            "post-dispatch interruption shape"
        )
    if hop.applied_route is not None or hop.finding_delta_ids or hop.evidence_refs:
        return None, (
            f"the charged uncertain Hop {hop.hop_id} claims a route, a Finding delta "
            "or evidence"
        )
    if hop.actual_commits or hop.base_head != hop.end_head:
        return None, (
            f"the interrupted invocation left a commit at Hop {hop.hop_id}: "
            + (", ".join(hop.actual_commits) or f"{hop.base_head} -> {hop.end_head}")
        )
    if hop.end_head != run.current_head or run.reconcile_anchor != run.current_head:
        return None, (
            "HEAD moved after the interrupted invocation was charged: Hop "
            f"{hop.hop_id} ended at {hop.end_head}, reconciled at "
            f"{run.reconcile_anchor}, recorded end HEAD {run.current_head}"
        )
    if hop.pre_route_anchor_sha256 is not None:
        return None, (
            "the interrupted invocation published a staged qualification attempt at "
            f"Hop {hop.hop_id}"
        )
    return hop.hop_id, None


def diagnose_hold_recovery_eligibility(
    run: Run, *, hold_present: bool, dispatch_marker_present: bool,
) -> tuple[str | None, str | None]:
    """Decide the dispatch-hold class's eligibility and name what fails.

    The third pure recovery predicate (FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS,
    slice P1), in the shape of its two neighbours: ``(stop_reason, None)``
    when every conjunct holds, ``(None, reason)`` once a named reason is
    known, ``(None, None)`` for the scope gate -- this Run is not stopped for
    a dispatch hold at all, so a caller must fall back to its own behaviour
    rather than name a refusal for a predicate that was never in play.

    The scope gate is the stop reason alone, which is what keeps the three
    classes mutually exclusive by construction: the durable-artifact class
    needs a ``mechanical_preemption:`` reason and the interruption class a
    ``reconcile_required`` status with its own reason, and neither can equal
    ``DISPATCH_HOLD_STOP_REASON``.

    The two facts a Run record cannot carry are parameters, never defaults, so
    no caller can forget to decide them: whether the hold record still exists
    (the conjunct that makes ``wfc resume`` on a still-held Run refuse by
    name instead of re-stopping at once) and whether a dispatch marker is
    present (a hold is observed where no Hop exists, so a marker means this
    stop is not the one the predicate reasons about). Every other live fact
    -- HEAD, worktree, budget, Commission identity -- is the boundary's
    concern, as for the two neighbours.
    """

    if run.stop_reason != DISPATCH_HOLD_STOP_REASON:
        return None, None

    # In scope from here on: every exit below names its own refusal.
    if run.status is not RunStatus.AWAITING_HUMAN:
        return None, (
            "the Run carries the dispatch-hold stop reason but is not awaiting a human: "
            f"{run.status.value}"
        )
    if run.human_question is None or not run.human_question.startswith(DISPATCH_HOLD_QUESTION):
        return None, "the Run has an open human question of its own"
    if run.semantic_stop is not None:
        return None, "the Run has an open semantic stop"
    if run.anomalies:
        return None, "the Run has recorded anomalies: " + "; ".join(run.anomalies)
    if run.hops:
        hop = run.hops[-1]
        if hop.role == UNCERTAIN_DISPATCH_ROLE or hop.outcome == UNCERTAIN_DISPATCH_OUTCOME:
            return None, (
                f"the Run's last Hop {hop.hop_id} did not reduce normally: it is the "
                "charged uncertain Hop of an interrupted dispatch"
            )
    if dispatch_marker_present:
        return None, (
            "a dispatch marker is present, so a Hop may be in flight or interrupted; "
            "this is not a stop between Hops"
        )
    if hold_present:
        return None, (
            "the dispatch hold is still recorded; withdraw it with `wfc hold --release` "
            "and resume afterwards"
        )
    return DISPATCH_HOLD_STOP_REASON, None


def diagnose_evidence_diagnostic_context_recovery_eligibility(
    run: Run, *, dispatch_marker_present: bool,
) -> tuple[str | None, str | None]:
    """Decide the evidence-diagnostic-context class's eligibility (D-HED-4 part 3).

    The fourth pure recovery predicate, in the shape of
    ``diagnose_hold_recovery_eligibility``: ``(stop_reason, None)`` when every
    conjunct holds, ``(None, reason)`` once a named reason is known, and
    ``(None, None)`` for the scope gate -- this Run is not stopped for an
    evidence-diagnostic overflow at all, so a caller must fall back to its own
    behaviour. The scope gate is the stop reason alone, which keeps the classes
    mutually exclusive by construction: no other class can equal
    ``EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON``.

    Unlike the hold, this stop has no live fact the Run record cannot carry
    except the dispatch marker (a parameter, never a default): whether the
    block now fits is decided by the engine's own fit check at the next
    dispatch, never here, so there is no "cause removed" conjunct. The stop is
    recorded before anything is created or charged, so a marker means this is
    not the stop the predicate reasons about.
    """

    if run.stop_reason != EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON:
        return None, None

    # In scope from here on: every exit below names its own refusal.
    if run.status is not RunStatus.AWAITING_HUMAN:
        return None, (
            "the Run carries the evidence-diagnostic-context stop reason but is not awaiting "
            f"a human: {run.status.value}"
        )
    if run.human_question is None or not run.human_question.startswith(
        EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_QUESTION
    ):
        return None, "the Run has an open human question of its own"
    if run.semantic_stop is not None:
        return None, "the Run has an open semantic stop"
    if run.anomalies:
        return None, "the Run has recorded anomalies: " + "; ".join(run.anomalies)
    if not run.hops:
        # The block describes a predecessor Hop's failed gate, so a Run that
        # stopped for it has charged at least that Hop.
        return None, "the Run has charged no Hop, so there is no failed gate for the stop to describe"
    hop = run.hops[-1]
    if hop.role == UNCERTAIN_DISPATCH_ROLE or hop.outcome == UNCERTAIN_DISPATCH_OUTCOME:
        return None, (
            f"the Run's last Hop {hop.hop_id} did not reduce normally: it is the "
            "charged uncertain Hop of an interrupted dispatch"
        )
    if dispatch_marker_present:
        return None, (
            "a dispatch marker is present, so a Hop may be in flight or interrupted; "
            "this is not a stop between Hops"
        )
    return EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON, None


def diagnose_unstarted_continuation_redrive_eligibility(
    run: Run, *, dispatch_marker_present: bool, continuation_launch_recorded: bool,
) -> str | None:
    """Decide whether a ``ready`` Run is one a Coordinator continuation left
    unstarted, and return what was proven, or ``None``.

    ``wfc extend-budget`` (and a mechanical recovery) record their change and
    then spawn the continuation engine; an engine that refuses before it
    starts leaves the Run ``ready`` with nothing in flight. This predicate
    names exactly that shape, so ``wfc resume`` can start the engine again
    without writing any Run state: the Run is already where the engine would
    put it.

    Unlike its neighbours it has no refusal channel. ``None`` is the scope
    gate and the whole negative answer: every Run that does not match keeps
    the behaviour it had before this predicate existed (the recorded
    classification, unchanged), including a ``ready`` Run that has a dispatch
    marker (that is a Hop in flight or interrupted, and belongs to the
    existing classes) and a ``ready`` Run with no Hop budget left.

    Every conjunct is required:

    * ``ready`` with no stop reason, open question or semantic stop -- the
      Run is not waiting for anything but a process;
    * no dispatch marker -- no Hop is in flight or interrupted (a parameter,
      never a default, like the neighbours' live facts);
    * ``hop_used < hop_limit`` -- an autonomous Hop is available, so the
      re-drive never needs, and never records, a budget decision;
    * the Coordinator itself continued this Run last
      (``continuation_launch_recorded``, decided by the caller from its own
      journal) -- a ``ready`` Run it never continued is not its to start.

    Every other live fact -- HEAD, worktree, Commission identity -- is the
    boundary's concern, as for the neighbours.
    """

    if run.status is not RunStatus.READY:
        return None
    if run.stop_reason is not None or run.human_question is not None or run.semantic_stop is not None:
        return None
    if dispatch_marker_present or not continuation_launch_recorded:
        return None
    if run.hop_used >= run.hop_limit:
        return None
    return (
        "the Run is `ready` with nothing in flight (no dispatch marker, no open stop or "
        f"question) and {run.hop_limit - run.hop_used} autonomous Hop(s) of budget remain, "
        "and the Coordinator's own last launch of this Run's engine was a continuation: that "
        "engine left no Hop in flight (it may have refused before it started); no Run state "
        "is written to start it again"
    )


def hop_completion_admitted(run: Run, profile: WorkflowProfile) -> bool:
    """Whether this Run's current phase declares the pending disposition.

    The one gate every R-3 path consults before it changes anything at all,
    so a phase that does not declare ``evidence_inconclusive: reconcile``
    reaches no new code path, no new state and no new refusal (decision D17).
    Whether a phase declares it is the workflow program's choice.

    Deliberately also closed against the convergence schema: a schema-3 Run
    publishes a staged qualification attempt and reduces through the trusted
    qualification index, and completing such a Hop from the journal would
    have to reconstruct that attempt. R-3 does not, so it must not leave a
    schema-3 Hop pending either -- such a phase keeps the unchanged
    mechanical stop. Every Commission the Front Door compiles is schema 2.
    """

    phase = profile.phases.get(run.phase)
    return (
        phase is not None
        and phase.evidence_inconclusive is EvidenceInconclusive.RECONCILE
        and run.schema_version == 2
        and profile.schema_version == 2
    )


def stop_for_hop_completion_pending(run: Run) -> Reduction:
    """The pending stop of an accepted Hop that cannot be reduced yet.

    ``run`` is the Run with the accepted Hop already charged by
    ``record_hop`` (so the invocation is charged exactly once and keeps its
    Hop id) and with no route applied to it. Nothing here reads or writes a
    Finding, a route, or an evidence fact: the Hop's own result is untouched
    in the Hop journal, and the only decision taken is "not yet".
    """

    return Reduction(
        run=require_reconcile(
            run,
            reason=HOP_COMPLETION_RECONCILE_REASON,
            current_head=run.current_head,
        ),
        route_key=None,
        autonomous_route=False,
        supervisor_required=False,
    )


def diagnose_hop_completion_recovery_eligibility(
    run: Run,
) -> tuple[str | None, str | None]:
    """Decide R-3's pending-Hop eligibility over the persisted Run alone.

    The third predicate, in the same shape and with the same split of
    concerns as the two existing ones: ``(hop_id, None)`` when every
    Run-side conjunct holds, ``(None, reason)`` once a named reason is
    known, ``(None, None)`` for the scope gate -- this Run never reached the
    pending state, so a caller must fall back to its own unrelated
    behaviour rather than naming a refusal for a predicate that was never in
    play.

    It decides only what the Run record itself can decide. Everything the
    journal, the dispatch marker and live Git must agree on is
    ``hop_journal.plan_hop_recovery``'s, and every live fact (HEAD, the
    worktree, Commission and implementation identity, the ownership lock,
    evidence-process liveness) stays a boundary concern layered on top.

    An open blocking Finding is deliberately not a refusal here, for the
    same reason it is not one for the quiescent-interruption class: nothing
    on this path reads, writes or disposes of a Finding, and the pending
    Hop's own stored result applies its deltas through the unchanged
    ``reduce_result`` when, and only when, the Hop is finally reduced.
    """

    if (
        run.status is not RunStatus.RECONCILE_REQUIRED
        or run.reconcile_reason != HOP_COMPLETION_RECONCILE_REASON
    ):
        return None, None

    # In scope from here on: every exit below names its own refusal.
    if run.stop_reason != EXPLICIT_RESUME_STOP_REASON:
        return None, (
            "the Run's stop reason is not the pending-Hop reconcile reason: "
            f"{run.stop_reason}"
        )
    if run.human_question != HOP_COMPLETION_RECONCILE_QUESTION:
        return None, "the Run has an open human question of its own"
    if run.semantic_stop is not None:
        return None, "the Run has an open semantic stop"
    if run.anomalies:
        return None, (
            "the pending Hop left recorded repository anomalies: " + "; ".join(run.anomalies)
        )
    if not run.hops:
        return None, "the Run has no recorded Hop outcome"
    hop = run.hops[-1]
    if (
        hop.role == UNCERTAIN_DISPATCH_ROLE
        or hop.outcome == UNCERTAIN_DISPATCH_OUTCOME
        or hop.attribution != AGENT_ATTRIBUTION
    ):
        # I4: a Hop charged as an uncertain dispatch is never converted into
        # a completable accepted Hop, whatever the journal holds. The compact
        # Run summary drops ``invocation_status``, so the recorded shape is
        # identified by exactly the three fields the quiescent-interruption
        # predicate uses to recognize its own charge.
        return None, (
            f"the Run's last Hop {hop.hop_id} is not an accepted agent invocation: "
            f"{hop.role}/{hop.outcome}/{hop.attribution}"
        )
    if hop.applied_route is not None or hop.stop_reason is not None:
        return None, f"the pending Hop {hop.hop_id} is already reduced"
    if hop.end_head != run.current_head or run.reconcile_anchor != run.current_head:
        return None, (
            "HEAD moved after the pending Hop was charged: Hop "
            f"{hop.hop_id} ended at {hop.end_head}, reconciled at "
            f"{run.reconcile_anchor}, recorded end HEAD {run.current_head}"
        )
    if run.hop_used < hop.sequence:
        return None, f"the pending Hop {hop.hop_id} is not charged"
    return hop.hop_id, None


def recoverable_mechanical_stop_anomaly(run: Run) -> str | None:
    """Return the durable-artifact anomaly text if ``run``'s recorded stop is
    eligible for mechanical recovery, else ``None`` (collapsing both
    ``diagnose_mechanical_recovery_eligibility`` outcomes that mean "not
    eligible" -- callers that need to distinguish "never in scope" from "in
    scope but a named element is violated" use that function directly).
    """

    anomaly, _ = diagnose_mechanical_recovery_eligibility(run)
    return anomaly


def _stop_for_recoverable_mechanical(run: Run, reason: str) -> Reduction:
    """A's honest non-terminal classification for the durable-artifact class.

    Mirrors ``_stop_for_human`` except the Run lands in ``reconcile_required``
    (not the terminal ``awaiting_human``) with its ``mechanical_preemption:``
    stop reason and anomaly text preserved verbatim -- recoverable through
    the ordinary ``wfc resume`` predicate re-verification in B, never through
    a human decision.
    """

    return Reduction(
        run=require_reconcile(
            replace(run, stop_reason=reason),
            reason="mechanical_recoverable",
            current_head=run.current_head,
        ),
        route_key=None,
        autonomous_route=False,
        supervisor_required=False,
    )


def _proposed_findings(result) -> tuple[ProposedFinding, ...]:
    """QW3 (C2): the new Findings a stopping result proposed, as observation.

    A Run that stops for human authority or a scope change returns before the
    Finding delta is validated and applied, so the ledger never learns of the
    Findings the agent returned.  Applying the delta there would create ledger
    state from a result the Coordinator did not admit for routing, which is
    why this records the proposals instead: invariant, blocking flag and
    evidence references only, with no ``finding_id`` and no state, and with
    no effect on any Finding rule.  Only proposals of *new* Findings are
    recorded; a citation of or transition for an existing Finding is already
    visible in the ledger it names.  A ``failed`` outcome discards every
    proposal (see the ``result_failed`` stop), so it records none.
    """

    if result.outcome is Outcome.FAILED:
        return ()
    return tuple(
        ProposedFinding(
            invariant=delta.invariant,
            blocking=delta.blocking,
            evidence_refs=delta.evidence_refs,
        )
        for delta in result.findings
        if isinstance(delta, NewFindingDelta)
    )


def _stop_for_human(run: Run, reason: str, question: str | None = None) -> Reduction:
    return Reduction(
        run=replace(
            run,
            status=RunStatus.AWAITING_HUMAN,
            stop_reason=reason,
            human_question=question,
        ),
        route_key=None,
        autonomous_route=False,
        supervisor_required=False,
    )


def _with_hop_decision(
    reduction: Reduction,
    hop_id: str,
    *,
    requested_route: str | None = None,
    route_reason: str | None = None,
) -> Reduction:
    """Correlate the reducer decision back into the compact accepted-Hop record."""

    updated_hops = tuple(
        (
            replace(
                hop,
                applied_route=reduction.route_key,
                stop_reason=reduction.run.stop_reason,
                requested_route=requested_route,
                route_reason=route_reason,
            )
            if hop.hop_id == hop_id
            else hop
        )
        for hop in reduction.run.hops
    )
    return replace(reduction, run=replace(reduction.run, hops=updated_hops))


def _profile_phase(run: Run, profile: WorkflowProfile):
    if run.schema_version not in {1, 2, 3} or profile.schema_version not in {2, 3}:
        return None, "unsupported state/profile schema version"
    if profile.schema_version == 3 and run.schema_version != 3:
        return None, "profile v3 requires Run schema_version 3"
    if run.profile_id != profile.profile_id or run.profile_revision != profile.revision:
        return None, "pinned profile identity changed"
    phase = profile.phases.get(run.phase)
    if phase is None:
        return None, f"Run references unknown phase: {run.phase}"
    return phase, None


def _next_finding_id(findings: tuple[Finding, ...]) -> str:
    used = {finding.finding_id for finding in findings}
    sequence = 1
    while f"F{sequence:03d}" in used:
        sequence += 1
    return f"F{sequence:03d}"


def _finding_operation(previous: FindingState | None, proposed: FindingState) -> str | None:
    creation_operations = {
        FindingState.OPEN: None,
        FindingState.RESOLVED: "resolve",
        FindingState.RESIDUAL: "residual",
        FindingState.SUPERSEDED: "supersede",
    }
    if previous is None:
        return creation_operations[proposed]
    transition_operations = {
        (FindingState.OPEN, FindingState.RESOLVED): "resolve",
        (FindingState.OPEN, FindingState.RESIDUAL): "residual",
        (FindingState.OPEN, FindingState.SUPERSEDED): "supersede",
        (FindingState.RESOLVED, FindingState.OPEN): "reopen",
        (FindingState.RESOLVED, FindingState.SUPERSEDED): "supersede",
    }
    return transition_operations.get((previous, proposed))


def _may_dispose(
    authority: FindingAuthority,
    operation: str,
    permitted_gate_operations: tuple[str, ...],
) -> bool:
    if authority is FindingAuthority.HUMAN:
        return True
    if authority is FindingAuthority.GATE:
        return operation in permitted_gate_operations
    return False


def apply_finding_deltas(
    run: Run,
    deltas: tuple[FindingDeltaValue, ...],
    *,
    hop_id: str,
    authority: FindingAuthority,
    permitted_gate_operations: tuple[str, ...] = (),
    convergence_role: ConvergenceRole = ConvergenceRole.NONE,
    result_schema_version: int = 1,
) -> Run:
    """Apply proposals while keeping authoritative disposition out of supervisor APIs."""

    updated, _ = _apply_finding_deltas(
        run,
        deltas,
        hop_id=hop_id,
        authority=authority,
        permitted_gate_operations=permitted_gate_operations,
        convergence_role=convergence_role,
        result_schema_version=result_schema_version,
    )
    return updated


def _apply_finding_deltas(
    run: Run,
    deltas: tuple[FindingDeltaValue, ...],
    *,
    hop_id: str,
    authority: FindingAuthority,
    permitted_gate_operations: tuple[str, ...] = (),
    convergence_role: ConvergenceRole = ConvergenceRole.NONE,
    result_schema_version: int = 1,
) -> tuple[Run, tuple[str, ...]]:
    """Atomically validate/apply proposals and report truthful changed IDs."""

    if result_schema_version == 1:
        return _apply_legacy_finding_deltas(
            run,
            deltas,
            hop_id=hop_id,
            authority=authority,
            permitted_gate_operations=permitted_gate_operations,
        )
    if result_schema_version == 3:
        return _apply_v3_finding_deltas(
            run,
            deltas,
            hop_id=hop_id,
            authority=authority,
            permitted_gate_operations=permitted_gate_operations,
            convergence_role=convergence_role,
        )
    if result_schema_version != 2:
        raise ReductionError("unsupported result schema version")
    return _apply_v2_finding_deltas(
        run,
        deltas,
        hop_id=hop_id,
        authority=authority,
        permitted_gate_operations=permitted_gate_operations,
        convergence_role=convergence_role,
    )


def _apply_legacy_finding_deltas(
    run: Run,
    deltas: tuple[FindingDeltaValue, ...],
    *,
    hop_id: str,
    authority: FindingAuthority,
    permitted_gate_operations: tuple[str, ...] = (),
) -> tuple[Run, tuple[str, ...]]:
    """The unchanged result-v1 Finding transaction."""

    if authority is FindingAuthority.SUPERVISOR and deltas:
        raise ReductionError("supervisor cannot authoritatively change Finding state")

    findings = list(run.findings)
    by_id = {finding.finding_id: index for index, finding in enumerate(findings)}
    changed_ids: list[str] = []

    def changed(finding_id: str) -> None:
        if finding_id not in changed_ids:
            changed_ids.append(finding_id)

    for delta in deltas:
        if delta.finding_id is None:
            finding_id = _next_finding_id(tuple(findings))
            operation = _finding_operation(None, delta.proposed_state)
            if operation is not None and not _may_dispose(
                authority, operation, permitted_gate_operations
            ):
                raise ReductionError(
                    f"{authority.value} cannot create Finding {finding_id} as {delta.proposed_state.value}"
                )
            if delta.proposed_state is FindingState.RESIDUAL and delta.blocking:
                raise ReductionError("residual Finding must be non-blocking")
            if delta.proposed_state is FindingState.SUPERSEDED and not delta.successor_ref:
                raise ReductionError("superseded Finding requires successor_ref")
            if delta.proposed_state is not FindingState.SUPERSEDED and delta.successor_ref is not None:
                raise ReductionError("successor_ref is valid only for supersession")
            findings.append(
                Finding(
                    finding_id=finding_id,
                    invariant=delta.invariant,
                    blocking=delta.blocking,
                    state=delta.proposed_state,
                    introduced_by_hop=hop_id,
                    changed_by_hop=hop_id,
                    evidence_refs=delta.evidence_refs,
                    disposition=f"{authority.value}: {delta.proposed_state.value}",
                    successor_ref=delta.successor_ref,
                )
            )
            by_id[finding_id] = len(findings) - 1
            changed(finding_id)
            continue

        if not isinstance(delta, ExistingFindingDelta):
            raise ReductionError("existing Finding must use the existing-Finding delta form")
        index = by_id.get(delta.finding_id)
        if index is None:
            raise ReductionError(f"unknown Finding ID: {delta.finding_id}")
        previous = findings[index]

        same_state = delta.proposed_state is previous.state
        if same_state:
            appended = tuple(
                dict.fromkeys(
                    reference
                    for reference in delta.evidence_refs
                    if reference not in previous.evidence_refs
                )
            )
            if appended:
                findings[index] = replace(
                    previous,
                    changed_by_hop=hop_id,
                    evidence_refs=(*previous.evidence_refs, *appended),
                )
                changed(previous.finding_id)
            continue

        operation = _finding_operation(previous.state, delta.proposed_state)
        if operation is None and delta.proposed_state is not previous.state:
            raise ReductionError(
                f"invalid Finding transition: {previous.state.value} -> {delta.proposed_state.value}"
            )
        if operation is not None and not _may_dispose(
            authority, operation, permitted_gate_operations
        ):
            raise ReductionError(f"{authority.value} cannot perform Finding operation {operation}")
        if operation == "reopen" and not delta.new_material_evidence:
            raise ReductionError("resolved Finding reopening requires new material evidence")
        if delta.proposed_state is FindingState.SUPERSEDED and not delta.successor_ref:
            raise ReductionError("superseded Finding requires successor_ref")
        if delta.proposed_state is not FindingState.SUPERSEDED and delta.successor_ref is not None:
            raise ReductionError("successor_ref is valid only for supersession")

        findings[index] = replace(
            previous,
            blocking=False if delta.proposed_state is FindingState.RESIDUAL else previous.blocking,
            state=delta.proposed_state,
            changed_by_hop=hop_id,
            evidence_refs=tuple(dict.fromkeys((*previous.evidence_refs, *delta.evidence_refs))),
            disposition=f"{authority.value}: {delta.proposed_state.value}",
            successor_ref=delta.successor_ref,
        )
        changed(previous.finding_id)
    return replace(run, findings=tuple(findings)), tuple(changed_ids)


def _apply_v2_finding_deltas(
    run: Run,
    deltas: tuple[FindingDeltaValue, ...],
    *,
    hop_id: str,
    authority: FindingAuthority,
    permitted_gate_operations: tuple[str, ...],
    convergence_role: ConvergenceRole,
) -> tuple[Run, tuple[str, ...]]:
    """Validate and publish one result-v2 Finding graph transaction."""

    if authority is FindingAuthority.SUPERVISOR and deltas:
        raise ReductionError("supervisor cannot authoritatively change Finding state")
    if convergence_role in {
        ConvergenceRole.DIAGNOSIS,
        ConvergenceRole.REFRAME,
        ConvergenceRole.STRATEGY_GATE,
    }:
        if deltas:
            raise ReductionError(
                f"{convergence_role.value} result cannot mutate Findings"
            )
        return run, ()

    originals = {finding.finding_id: finding for finding in run.findings}
    local_refs: dict[str, NewFindingDelta] = {}
    existing_delta_ids: set[str] = set()

    # Pass 1: validate proposal-local facts and authority without allocating IDs.
    for delta in deltas:
        if delta.finding_id is None:
            if not isinstance(delta, NewFindingDelta):
                raise ReductionError("new Finding must use the new-Finding delta form")
            if delta.successor_ref is not None and delta.successor_ref.startswith("local:"):
                raise ReductionError(
                    "local successor references are valid only on existing-Finding deltas"
                )
            if delta.local_ref is not None:
                if re.fullmatch(r"N[1-9][0-9]*", delta.local_ref) is None:
                    raise ReductionError("local_ref must match N[1-9][0-9]*")
                if delta.local_ref in local_refs:
                    raise ReductionError(f"duplicate local_ref: {delta.local_ref}")
                local_refs[delta.local_ref] = delta
            if delta.proposed_state is FindingState.OPEN and delta.blocking:
                if convergence_role is not ConvergenceRole.EVALUATOR:
                    raise ReductionError(
                        "only an evaluator may create an open blocking Finding in result v2"
                    )
            operation = _finding_operation(None, delta.proposed_state)
            if operation is not None and not _may_dispose(
                authority, operation, permitted_gate_operations
            ):
                raise ReductionError(
                    f"{authority.value} cannot create Finding as {delta.proposed_state.value}"
                )
            if delta.proposed_state is FindingState.RESIDUAL and delta.blocking:
                raise ReductionError("residual Finding must be non-blocking")
            if delta.proposed_state is FindingState.SUPERSEDED and not delta.successor_ref:
                raise ReductionError("superseded Finding requires successor_ref")
            if delta.proposed_state is not FindingState.SUPERSEDED and delta.successor_ref is not None:
                raise ReductionError("successor_ref is valid only for supersession")
            continue

        if not isinstance(delta, ExistingFindingDelta):
            raise ReductionError("existing Finding must use the existing-Finding delta form")
        if delta.finding_id in existing_delta_ids:
            raise ReductionError(f"duplicate Finding delta: {delta.finding_id}")
        existing_delta_ids.add(delta.finding_id)
        previous = originals.get(delta.finding_id)
        if previous is None:
            raise ReductionError(f"unknown Finding ID: {delta.finding_id}")
        if (
            convergence_role is ConvergenceRole.CORRECTOR
            and previous.correction_obligation is not None
        ):
            raise ReductionError(
                "corrector must use coverage_claims rather than a tracked Finding delta"
            )
        same_state = delta.proposed_state is previous.state
        operation = None if same_state else _finding_operation(previous.state, delta.proposed_state)
        if not same_state and operation is None:
            raise ReductionError(
                f"invalid Finding transition: {previous.state.value} -> {delta.proposed_state.value}"
            )
        if operation is not None and not _may_dispose(
            authority, operation, permitted_gate_operations
        ):
            raise ReductionError(f"{authority.value} cannot perform Finding operation {operation}")
        if operation == "reopen":
            if convergence_role is ConvergenceRole.EVALUATOR:
                raise ReductionError("evaluator result v2 cannot reopen a Finding")
            if not delta.new_material_evidence:
                raise ReductionError("resolved Finding reopening requires new material evidence")
        if delta.proposed_state is FindingState.SUPERSEDED and not delta.successor_ref:
            raise ReductionError("superseded Finding requires successor_ref")
        if delta.proposed_state is not FindingState.SUPERSEDED and delta.successor_ref is not None:
            raise ReductionError("successor_ref is valid only for supersession")

    # Pass 2: allocate prospective concrete IDs in result order.
    allocated: dict[int, str] = {}
    local_to_concrete: dict[str, str] = {}
    reserved = list(run.findings)
    for index, delta in enumerate(deltas):
        if delta.finding_id is not None:
            continue
        finding_id = _next_finding_id(tuple(reserved))
        allocated[index] = finding_id
        if delta.local_ref is not None:
            local_to_concrete[delta.local_ref] = finding_id
        obligation = (
            CorrectionObligation(CorrectionObligationOwner.GATE, hop_id)
            if delta.proposed_state is FindingState.OPEN and delta.blocking
            else None
        )
        reserved.append(
            Finding(
                finding_id=finding_id,
                invariant=delta.invariant,
                blocking=delta.blocking,
                state=delta.proposed_state,
                introduced_by_hop=hop_id,
                changed_by_hop=hop_id,
                evidence_refs=delta.evidence_refs,
                disposition=f"{authority.value}: {delta.proposed_state.value}",
                successor_ref=delta.successor_ref,
                correction_obligation=obligation,
            )
        )

    prospective = list(run.findings)
    by_id = {finding.finding_id: index for index, finding in enumerate(prospective)}
    changed_ids: list[str] = []

    # Pass 3: resolve successors and build the complete prospective ledger.
    def resolved_successor(raw: str | None) -> str | None:
        if raw is None:
            return None
        if raw.startswith("local:"):
            token = raw.removeprefix("local:")
            concrete = local_to_concrete.get(token)
            if concrete is None:
                raise ReductionError(f"unknown local successor reference: {raw}")
            target = reserved[next(
                idx for idx, finding in enumerate(reserved) if finding.finding_id == concrete
            )]
            if (
                target.state is not FindingState.OPEN
                or not target.blocking
                or target.correction_obligation is None
            ):
                raise ReductionError(
                    "local successor must target a same-result open blocking tracked obligation"
                )
            return concrete
        if raw not in originals:
            raise ReductionError(f"unknown concrete successor Finding ID: {raw}")
        return raw

    for index, delta in enumerate(deltas):
        if delta.finding_id is None:
            finding_id = allocated[index]
            staged = next(item for item in reserved if item.finding_id == finding_id)
            staged = replace(staged, successor_ref=resolved_successor(delta.successor_ref))
            prospective.append(staged)
            by_id[finding_id] = len(prospective) - 1
            changed_ids.append(finding_id)
            continue
        previous = prospective[by_id[delta.finding_id]]
        successor_ref = resolved_successor(delta.successor_ref)
        same_state = delta.proposed_state is previous.state
        appended = tuple(
            reference
            for reference in dict.fromkeys(delta.evidence_refs)
            if reference not in previous.evidence_refs
        )
        if same_state and not appended and successor_ref == previous.successor_ref:
            continue
        prospective[by_id[delta.finding_id]] = replace(
            previous,
            blocking=(
                False if delta.proposed_state is FindingState.RESIDUAL else previous.blocking
            ),
            state=delta.proposed_state,
            changed_by_hop=hop_id,
            evidence_refs=(*previous.evidence_refs, *appended),
            disposition=(
                previous.disposition
                if same_state
                else f"{authority.value}: {delta.proposed_state.value}"
            ),
            successor_ref=successor_ref,
        )
        changed_ids.append(delta.finding_id)

    prospective_by_id = {finding.finding_id: finding for finding in prospective}
    for finding in prospective:
        if finding.state is FindingState.OPEN and finding.blocking:
            if finding.correction_obligation is None:
                raise ReductionError(
                    f"open blocking Finding {finding.finding_id} is not a tracked obligation"
                )
        if finding.successor_ref is not None:
            successor = prospective_by_id.get(finding.successor_ref)
            if successor is None:
                raise ReductionError(f"unknown successor Finding ID: {finding.successor_ref}")
            if (
                finding.correction_obligation is not None
                and successor.correction_obligation is None
            ):
                raise ReductionError("tracked obligation successor must also be tracked")

    edges = {
        finding.finding_id: finding.successor_ref
        for finding in prospective
        if finding.successor_ref is not None
    }
    for start in edges:
        seen: set[str] = set()
        cursor: str | None = start
        while cursor in edges:
            if cursor in seen:
                raise ReductionError("Finding supersession graph contains a cycle")
            seen.add(cursor)
            cursor = edges[cursor]

    return replace(run, findings=tuple(prospective)), tuple(changed_ids)


def _apply_v3_finding_deltas(
    run: Run,
    deltas: tuple[FindingDeltaValue, ...],
    *,
    hop_id: str,
    authority: FindingAuthority,
    permitted_gate_operations: tuple[str, ...],
    convergence_role: ConvergenceRole,
) -> tuple[Run, tuple[str, ...]]:
    """Apply v3's structural citation/transition Finding transaction."""

    if authority is FindingAuthority.SUPERVISOR and deltas:
        raise ReductionError("supervisor cannot authoritatively change Finding state")
    if convergence_role in {
        ConvergenceRole.DIAGNOSIS,
        ConvergenceRole.REFRAME,
        ConvergenceRole.STRATEGY_GATE,
    }:
        if deltas:
            raise ReductionError(f"{convergence_role.value} result cannot mutate Findings")
        return run, ()

    originals = {finding.finding_id: finding for finding in run.findings}
    local_refs: dict[str, NewFindingDelta] = {}
    existing_delta_ids: set[str] = set()

    # Pass 1: validate proposal-local facts and authority without allocating IDs.
    for delta in deltas:
        if isinstance(delta, NewFindingDelta):
            if delta.successor_ref is not None and delta.successor_ref.startswith("local:"):
                raise ReductionError(
                    "local successor references are valid only on existing-Finding deltas"
                )
            if delta.local_ref is not None:
                if re.fullmatch(r"N[1-9][0-9]*", delta.local_ref) is None:
                    raise ReductionError("local_ref must match N[1-9][0-9]*")
                if delta.local_ref in local_refs:
                    raise ReductionError(f"duplicate local_ref: {delta.local_ref}")
                local_refs[delta.local_ref] = delta
            if delta.proposed_state is FindingState.OPEN and delta.blocking:
                if convergence_role is not ConvergenceRole.EVALUATOR:
                    raise ReductionError(
                        "only an evaluator may create an open blocking Finding in result v2"
                    )
            operation = _finding_operation(None, delta.proposed_state)
            if operation is not None and not _may_dispose(
                authority, operation, permitted_gate_operations
            ):
                raise ReductionError(
                    f"{authority.value} cannot create Finding as {delta.proposed_state.value}"
                )
            if delta.proposed_state is FindingState.RESIDUAL and delta.blocking:
                raise ReductionError("residual Finding must be non-blocking")
            if delta.proposed_state is FindingState.SUPERSEDED and not delta.successor_ref:
                raise ReductionError("superseded Finding requires successor_ref")
            if (
                delta.proposed_state is not FindingState.SUPERSEDED
                and delta.successor_ref is not None
            ):
                raise ReductionError("successor_ref is valid only for supersession")
            continue

        if not isinstance(delta, (FindingCitation, FindingTransition)):
            raise ReductionError("existing Finding must use a v3 citation or transition")
        if delta.finding_id in existing_delta_ids:
            raise ReductionError(f"duplicate Finding delta: {delta.finding_id}")
        existing_delta_ids.add(delta.finding_id)
        previous = originals.get(delta.finding_id)
        if previous is None:
            raise ReductionError(f"unknown Finding ID: {delta.finding_id}")
        if (
            convergence_role is ConvergenceRole.CORRECTOR
            and previous.correction_obligation is not None
        ):
            raise ReductionError(
                "corrector must use coverage_claims rather than a tracked Finding delta"
            )
        if isinstance(delta, FindingCitation):
            continue

        target = delta.target
        if isinstance(target, ResolveFinding):
            proposed_state, operation = FindingState.RESOLVED, "resolve"
        elif isinstance(target, ResidualFinding):
            proposed_state, operation = FindingState.RESIDUAL, "residual"
        elif isinstance(target, SupersedeFinding):
            proposed_state, operation = FindingState.SUPERSEDED, "supersede"
        elif isinstance(target, ReopenFinding):
            proposed_state, operation = FindingState.OPEN, "reopen"
            if convergence_role is ConvergenceRole.EVALUATOR:
                raise ReductionError("evaluator result v2 cannot reopen a Finding")
            if not target.new_material_evidence:
                raise ReductionError("resolved Finding reopening requires new material evidence")
        else:
            raise ReductionError("unknown Finding transition target")
        if _finding_operation(previous.state, proposed_state) != operation:
            raise ReductionError(
                f"invalid Finding transition: {previous.state.value} -> {proposed_state.value}"
            )
        if not _may_dispose(authority, operation, permitted_gate_operations):
            raise ReductionError(f"{authority.value} cannot perform Finding operation {operation}")

    # Pass 2: allocate prospective concrete IDs in result order.
    allocated: dict[int, str] = {}
    local_to_concrete: dict[str, str] = {}
    reserved = list(run.findings)
    for index, delta in enumerate(deltas):
        if not isinstance(delta, NewFindingDelta):
            continue
        finding_id = _next_finding_id(tuple(reserved))
        allocated[index] = finding_id
        if delta.local_ref is not None:
            local_to_concrete[delta.local_ref] = finding_id
        obligation = (
            CorrectionObligation(CorrectionObligationOwner.GATE, hop_id)
            if delta.proposed_state is FindingState.OPEN and delta.blocking
            else None
        )
        reserved.append(
            Finding(
                finding_id=finding_id,
                invariant=delta.invariant,
                blocking=delta.blocking,
                state=delta.proposed_state,
                introduced_by_hop=hop_id,
                changed_by_hop=hop_id,
                evidence_refs=delta.evidence_refs,
                disposition=f"{authority.value}: {delta.proposed_state.value}",
                successor_ref=delta.successor_ref,
                correction_obligation=obligation,
            )
        )

    def resolved_successor(raw: str | None) -> str | None:
        if raw is None:
            return None
        if raw.startswith("local:"):
            concrete = local_to_concrete.get(raw.removeprefix("local:"))
            if concrete is None:
                raise ReductionError(f"unknown local successor reference: {raw}")
            target = next(item for item in reserved if item.finding_id == concrete)
            if (
                target.state is not FindingState.OPEN
                or not target.blocking
                or target.correction_obligation is None
            ):
                raise ReductionError(
                    "local successor must target a same-result open blocking tracked obligation"
                )
            return concrete
        if raw not in originals:
            raise ReductionError(f"unknown concrete successor Finding ID: {raw}")
        return raw

    # Pass 3: resolve successors and build the complete prospective ledger.
    prospective = list(run.findings)
    by_id = {finding.finding_id: index for index, finding in enumerate(prospective)}
    changed_ids: list[str] = []
    for index, delta in enumerate(deltas):
        if isinstance(delta, NewFindingDelta):
            finding_id = allocated[index]
            staged = next(item for item in reserved if item.finding_id == finding_id)
            prospective.append(
                replace(staged, successor_ref=resolved_successor(delta.successor_ref))
            )
            by_id[finding_id] = len(prospective) - 1
            changed_ids.append(finding_id)
            continue

        previous = prospective[by_id[delta.finding_id]]
        appended = tuple(
            reference
            for reference in dict.fromkeys(delta.evidence_refs)
            if reference not in previous.evidence_refs
        )
        if isinstance(delta, FindingCitation):
            if not appended:
                continue
            prospective[by_id[delta.finding_id]] = replace(
                previous,
                changed_by_hop=hop_id,
                evidence_refs=(*previous.evidence_refs, *appended),
            )
            changed_ids.append(delta.finding_id)
            continue

        target = delta.target
        if isinstance(target, ResolveFinding):
            state, successor_ref = FindingState.RESOLVED, None
        elif isinstance(target, ResidualFinding):
            state, successor_ref = FindingState.RESIDUAL, None
        elif isinstance(target, SupersedeFinding):
            state = FindingState.SUPERSEDED
            successor_ref = resolved_successor(target.successor_ref)
        else:
            state, successor_ref = FindingState.OPEN, None
        prospective[by_id[delta.finding_id]] = replace(
            previous,
            blocking=False if state is FindingState.RESIDUAL else previous.blocking,
            state=state,
            changed_by_hop=hop_id,
            evidence_refs=(*previous.evidence_refs, *appended),
            disposition=f"{authority.value}: {state.value}",
            successor_ref=successor_ref,
        )
        changed_ids.append(delta.finding_id)

    prospective_by_id = {finding.finding_id: finding for finding in prospective}
    for finding in prospective:
        if (
            finding.state is FindingState.OPEN
            and finding.blocking
            and finding.correction_obligation is None
        ):
            raise ReductionError(
                f"open blocking Finding {finding.finding_id} is not a tracked obligation"
            )
        if finding.successor_ref is not None:
            successor = prospective_by_id.get(finding.successor_ref)
            if successor is None:
                raise ReductionError(f"unknown successor Finding ID: {finding.successor_ref}")
            if (
                finding.correction_obligation is not None
                and successor.correction_obligation is None
            ):
                raise ReductionError("tracked obligation successor must also be tracked")

    edges = {
        finding.finding_id: finding.successor_ref
        for finding in prospective
        if finding.successor_ref is not None
    }
    for start in edges:
        seen: set[str] = set()
        cursor: str | None = start
        while cursor in edges:
            if cursor in seen:
                raise ReductionError("Finding supersession graph contains a cycle")
            seen.add(cursor)
            cursor = edges[cursor]
    return replace(run, findings=tuple(prospective)), tuple(changed_ids)


def _has_open_blocker(run: Run) -> bool:
    return any(
        finding.state is FindingState.OPEN and finding.blocking
        for finding in run.findings
    )


def _apply_route(run: Run, route_key: str, route: Route) -> Reduction:
    if route.effect is RouteEffect.GOTO:
        return Reduction(
            run=replace(
                run,
                phase=route.target or run.phase,
                status=RunStatus.READY,
                stop_reason=None,
                human_question=None,
            ),
            route_key=route_key,
            autonomous_route=True,
            supervisor_required=False,
        )
    if route.effect is RouteEffect.COMPLETE:
        if _has_open_blocker(run):
            return _stop_for_human(run, "completion_blocked_by_open_blocking_findings")
        return Reduction(
            run=replace(run, status=RunStatus.COMPLETED, stop_reason=None, human_question=None),
            route_key=route_key,
            autonomous_route=True,
            supervisor_required=False,
        )
    if route.effect is RouteEffect.AWAIT_HUMAN:
        return _stop_for_human(run, f"route:{route_key}", route.question)
    if route.effect is RouteEffect.SUSPEND_FOR_PREREQUISITE:
        return _stop_for_human(
            run,
            "prerequisite_requires_explicit_human_authorization",
            "Authorize and scope a separate prerequisite Run?",
        )
    return Reduction(
        run=replace(run, status=RunStatus.STOPPED, stop_reason=f"route:{route_key}"),
        route_key=route_key,
        autonomous_route=False,
        supervisor_required=False,
    )


def _escape_trigger_ids(hop) -> tuple[str, ...] | None:
    if not hop.route_reason or not hop.route_reason.startswith("convergence_escape:"):
        return None
    values = tuple(hop.route_reason.partition(":")[2].split(","))
    return values if values and all(values) else None


def _validate_strategy_chain(run: Run, result: RoutingResult, role: ConvergenceRole) -> None:
    """Validate Slice-4's single active escape chain before any state changes."""

    accepted_escapes = {
        hop.strategy_assessment.escape_hop_id
        for hop in run.hops
        if hop.strategy_assessment is not None
        and hop.strategy_assessment.result is StrategyAssessmentResult.ACCEPTED
    }
    escapes = [(hop, _escape_trigger_ids(hop)) for hop in run.hops]
    active = [(hop, ids) for hop, ids in escapes if ids is not None and hop.hop_id not in accepted_escapes]
    if len(active) != 1:
        raise ReductionError("strategy record requires exactly one unconsumed escape")
    escape, trigger_ids = active[0]
    assert trigger_ids is not None
    if tuple(sorted(trigger_ids)) != trigger_ids or len(set(trigger_ids)) != len(trigger_ids):
        raise ReductionError("escape trigger set is not canonical")
    open_ids = {
        finding.finding_id for finding in run.findings
        if finding.correction_obligation is not None
        and finding.state is FindingState.OPEN and finding.blocking
    }
    if not set(trigger_ids).issubset(open_ids):
        raise ReductionError("escape trigger Finding is no longer open and tracked")
    hop_by_id = {hop.hop_id: hop for hop in run.hops}
    hop_order = {hop.hop_id: index for index, hop in enumerate(run.hops)}
    if role is ConvergenceRole.DIAGNOSIS:
        report = result.diagnosis
        assert report is not None
        if report.escape_hop_id != escape.hop_id or report.finding_ids != trigger_ids:
            raise ReductionError("diagnosis does not exactly correlate to the active escape")
        return
    if role is ConvergenceRole.REFRAME:
        revision = result.strategy_revision
        assert revision is not None
        diagnosis = hop_by_id.get(revision.diagnosis_hop_id)
        if (revision.escape_hop_id != escape.hop_id or revision.finding_ids != trigger_ids
                or diagnosis is None or diagnosis.diagnosis is None
                or hop_order[diagnosis.hop_id] <= hop_order[escape.hop_id]
                or diagnosis.outcome != Outcome.COMPLETED.value
                or diagnosis.diagnosis.escape_hop_id != escape.hop_id
                or diagnosis.diagnosis.finding_ids != trigger_ids):
            raise ReductionError("revision does not exactly correlate to a reduced diagnosis")
        return
    assessment = result.strategy_assessment
    assert assessment is not None
    diagnosis = hop_by_id.get(assessment.diagnosis_hop_id)
    revision = hop_by_id.get(assessment.revision_hop_id)
    if (assessment.escape_hop_id != escape.hop_id or assessment.finding_ids != trigger_ids
            or diagnosis is None or diagnosis.diagnosis is None
            or hop_order[diagnosis.hop_id] <= hop_order[escape.hop_id]
            or diagnosis.outcome != Outcome.COMPLETED.value
            or diagnosis.diagnosis.escape_hop_id != escape.hop_id
            or diagnosis.diagnosis.finding_ids != trigger_ids
            or revision is None or revision.strategy_revision is None
            or hop_order[revision.hop_id] <= hop_order[diagnosis.hop_id]
            or revision.outcome != Outcome.COMPLETED.value
            or revision.strategy_revision.escape_hop_id != escape.hop_id
            or revision.strategy_revision.diagnosis_hop_id != diagnosis.hop_id
            or revision.strategy_revision.finding_ids != trigger_ids):
        raise ReductionError("strategy assessment does not exactly correlate to the active chain")
    revisions = [hop for hop in run.hops if hop.strategy_revision is not None
                 and hop.strategy_revision.escape_hop_id == escape.hop_id
                 and hop.strategy_revision.diagnosis_hop_id == diagnosis.hop_id]
    if not revisions or revisions[-1].hop_id != revision.hop_id:
        raise ReductionError("strategy assessment must reference the latest revision")


def _validate_convergence_records_before_apply(
    run: Run,
    result: ResultValue,
    *,
    phase,
    profile: WorkflowProfile,
    route: Route,
) -> None:
    role = phase.convergence_role
    typed = (
        getattr(result, "diagnosis", None),
        getattr(result, "strategy_revision", None),
        getattr(result, "strategy_assessment", None),
    )
    if role is ConvergenceRole.NONE:
        if any(item is not None for item in typed):
            raise ReductionError("ordinary phase cannot submit strategy records")
        if getattr(result, "coverage_claims", ()) or getattr(result, "convergence_assessments", ()):
            raise ReductionError("ordinary phase cannot submit convergence records")
        if run.schema_version == 3 and any(
            isinstance(delta, NewFindingDelta)
            and delta.proposed_state is FindingState.OPEN
            and delta.blocking
            for delta in result.findings
        ):
            raise ReductionError(
                "Run v3 ordinary phase cannot create an untracked open blocker"
            )
        return
    if run.schema_version != 3:
        raise ReductionError("result v2 convergence reduction requires Run schema_version 3")

    tracked_open = {
        finding.finding_id: finding
        for finding in run.findings
        if (
            finding.correction_obligation is not None
            and finding.state is FindingState.OPEN
            and finding.blocking
        )
    }
    if role is ConvergenceRole.CORRECTOR:
        if any(item is not None for item in typed):
            raise ReductionError("corrector cannot submit strategy records")
        if result.convergence_assessments:
            raise ReductionError("corrector cannot submit convergence assessments")
        claim_ids = [claim.finding_id for claim in result.coverage_claims]
        if len(set(claim_ids)) != len(claim_ids):
            raise ReductionError("duplicate coverage claim")
        for claim in result.coverage_claims:
            finding = next(
                (item for item in run.findings if item.finding_id == claim.finding_id),
                None,
            )
            if (
                finding is None
                or finding.correction_obligation is None
                or finding.state is not FindingState.OPEN
                or not finding.blocking
            ):
                raise ReductionError(
                    f"coverage references unknown, closed, superseded, or untracked Finding: {claim.finding_id}"
                )
            if (
                claim.disposition is CoverageDisposition.BLOCKED
                and result.outcome is not Outcome.BLOCKED
            ):
                raise ReductionError("blocked coverage requires outcome blocked")
            if claim.disposition is CoverageDisposition.ESCALATION and not (
                result.requires_human and result.escalation is not None
            ):
                raise ReductionError("escalation coverage requires a result escalation")
            if (
                claim.disposition is CoverageDisposition.ADDRESSED
                and route.effect is RouteEffect.COMPLETE
            ):
                raise ReductionError("addressed coverage cannot take a complete route")
        if set(claim_ids) != set(tracked_open):
            raise ReductionError("coverage claims must cover every open tracked obligation exactly once")
        return

    if role in {
        ConvergenceRole.DIAGNOSIS,
        ConvergenceRole.REFRAME,
        ConvergenceRole.STRATEGY_GATE,
    }:
        if result.coverage_claims or result.convergence_assessments:
            raise ReductionError(
                f"{role.value} cannot submit Slice-1 convergence records"
            )
        expected = {
            ConvergenceRole.DIAGNOSIS: (True, False, False),
            ConvergenceRole.REFRAME: (False, True, False),
            ConvergenceRole.STRATEGY_GATE: (False, False, True),
        }[role]
        present = tuple(item is not None for item in typed)
        if present != expected:
            raise ReductionError(f"{role.value} requires exactly its typed strategy record")
        _validate_strategy_chain(run, result, role)
        if result.findings:
            raise ReductionError(f"{role.value} result cannot mutate Findings")
        if role is ConvergenceRole.STRATEGY_GATE:
            assessment = result.strategy_assessment
            assert assessment is not None
            if route.effect is RouteEffect.COMPLETE:
                raise ReductionError("strategy gate cannot complete the Run")
            if assessment.result is StrategyAssessmentResult.ACCEPTED and (
                result.outcome is not Outcome.COMPLETED
                or route.effect is not RouteEffect.GOTO
                or profile.phases.get(route.target or "") is None
                or profile.phases[route.target or ""].convergence_role is not ConvergenceRole.CORRECTOR
            ):
                raise ReductionError("accepted strategy assessment requires completed outcome and a correction route")
            if assessment.result is StrategyAssessmentResult.CHANGES_REQUIRED and (
                result.outcome is not Outcome.CHANGES_REQUIRED
                or route.effect is not RouteEffect.GOTO
                or profile.phases.get(route.target or "") is None
                or profile.phases[route.target or ""].convergence_role is not ConvergenceRole.REFRAME
            ):
                raise ReductionError("changes_required strategy assessment requires changes_required outcome and a reframe route")
        return

    if result.coverage_claims:
        raise ReductionError("evaluator cannot submit coverage claims")
    if any(item is not None for item in typed):
        raise ReductionError("evaluator cannot submit strategy records")
    if phase.review is None or phase.review.authority is not ReviewAuthority.GATE:
        raise ReductionError("evaluator must be a gate review")
    if "reopen" in phase.review.finding_authority:
        raise ReductionError("evaluator result v2 cannot advertise reopen authority")
    assessment_ids = [item.finding_id for item in result.convergence_assessments]
    if len(set(assessment_ids)) != len(assessment_ids):
        raise ReductionError("duplicate convergence assessment")
    prior_hops = run.hops[:-1]
    assessed_correction_hop_ids = {
        assessment.correction_hop_id
        for hop in prior_hops
        for assessment in hop.convergence_assessments
    }
    requested_correction_hop_ids = {
        assessment.correction_hop_id
        for assessment in result.convergence_assessments
    }
    reused_correction_hop_ids = (
        requested_correction_hop_ids & assessed_correction_hop_ids
    )
    if reused_correction_hop_ids:
        reused = ", ".join(sorted(reused_correction_hop_ids))
        raise ReductionError(f"correction Hop already assessed: {reused}")
    unassessed_correction_hops = [
        hop
        for hop in prior_hops
        if (
            hop.coverage_claims
            and hop.hop_id not in assessed_correction_hop_ids
        )
    ]
    expected_correction = (
        unassessed_correction_hops[-1] if unassessed_correction_hops else None
    )
    if expected_correction is not None:
        expected_ids = {claim.finding_id for claim in expected_correction.coverage_claims}
        if set(assessment_ids) != expected_ids:
            raise ReductionError("convergence assessments must be total for the correction Hop")
    elif assessment_ids:
        raise ReductionError("convergence assessment references no recorded correction Hop")
    delta_by_id = {
        delta.finding_id: delta
        for delta in result.findings
        if isinstance(delta, ExistingFindingDelta)
    }
    for assessment in result.convergence_assessments:
        if (
            expected_correction is None
            or assessment.correction_hop_id != expected_correction.hop_id
        ):
            raise ReductionError("assessment correction_hop_id does not match correction coverage")
        finding = tracked_open.get(assessment.finding_id)
        if finding is None:
            raise ReductionError(
                f"assessment references unknown, closed, or superseded Finding: {assessment.finding_id}"
            )
        if assessment.finding_id not in delta_by_id:
            raise ReductionError("assessment requires a matching Finding delta")
    assessed = set(assessment_ids)
    for delta in result.findings:
        if (
            isinstance(delta, ExistingFindingDelta)
            and delta.finding_id in tracked_open
            and delta.finding_id not in assessed
        ):
            raise ReductionError("tracked evaluator Finding delta requires an assessment")


def _validate_assessments_after_apply(
    before: Run, after: Run, result: RoutingResult
) -> None:
    before_by_id = {finding.finding_id: finding for finding in before.findings}
    after_by_id = {finding.finding_id: finding for finding in after.findings}
    delta_by_id = {
        delta.finding_id: delta
        for delta in result.findings
        if isinstance(delta, ExistingFindingDelta)
    }
    expected_states = {
        ConvergenceAssessmentResult.CLOSED: FindingState.RESOLVED,
        ConvergenceAssessmentResult.RESIDUALIZED: FindingState.RESIDUAL,
        ConvergenceAssessmentResult.SUPERSEDED: FindingState.SUPERSEDED,
        ConvergenceAssessmentResult.CARRIED_NEW_COUNTEREXAMPLE: FindingState.OPEN,
        ConvergenceAssessmentResult.CARRIED_UNMET: FindingState.OPEN,
    }
    for assessment in result.convergence_assessments:
        delta = delta_by_id[assessment.finding_id]
        after_finding = after_by_id[assessment.finding_id]
        expected = expected_states[assessment.result]
        if delta.proposed_state is not expected or after_finding.state is not expected:
            raise ReductionError(
                f"{assessment.result.value} assessment does not match Finding delta"
            )
        if assessment.result in {
            ConvergenceAssessmentResult.CARRIED_NEW_COUNTEREXAMPLE,
            ConvergenceAssessmentResult.CARRIED_UNMET,
        } and not after_finding.blocking:
            raise ReductionError("carried assessment must leave Finding open and blocking")
        if (
            assessment.result is ConvergenceAssessmentResult.RESIDUALIZED
            and after_finding.blocking
        ):
            raise ReductionError("residualized assessment must leave Finding non-blocking")
        if assessment.result is ConvergenceAssessmentResult.SUPERSEDED:
            if after_finding.successor_ref is None:
                raise ReductionError("superseded assessment requires a valid successor")
        if assessment.result is ConvergenceAssessmentResult.CARRIED_NEW_COUNTEREXAMPLE:
            previous_refs = set(before_by_id[assessment.finding_id].evidence_refs)
            for hop in before.hops:
                previous_refs.update(
                    evidence_ref
                    for claim in hop.coverage_claims
                    if claim.finding_id == assessment.finding_id
                    for evidence_ref in claim.evidence_refs
                )
                previous_refs.update(
                    evidence_ref
                    for prior_assessment in hop.convergence_assessments
                    if prior_assessment.finding_id == assessment.finding_id
                    for evidence_ref in prior_assessment.evidence_refs
                )
            new_refs = set(assessment.evidence_refs) - previous_refs
            if not new_refs or not new_refs.issubset(set(delta.evidence_refs)):
                raise ReductionError(
                    "carried_new_counterexample requires new Finding evidence"
                )


def reduce_result(
    run: Run,
    result: ResultValue,
    profile: WorkflowProfile,
    *,
    hop_id: str,
    facts: MechanicalFacts = MechanicalFacts(),
    trusted_qualification_index: TrustedQualificationIndex | None = None,
) -> Reduction:
    """Apply mandatory preemption before any Finding or route authority."""

    route_reason: str | None = None

    def finish(reduction: Reduction) -> Reduction:
        return _with_hop_decision(
            reduction,
            hop_id,
            requested_route=result.requested_route,
            route_reason=route_reason,
        )

    phase, profile_error = _profile_phase(run, profile)
    correlated_hop = bool(run.hops and run.hops[-1].hop_id == hop_id)
    result_state_error = None
    current_hop = run.hops[-1] if correlated_hop else None
    persisted_kind = None if current_hop is None else current_hop.result_contract_kind
    persisted_version = None if current_hop is None else current_hop.result_contract_version
    if (persisted_kind is None) != (persisted_version is None):
        result_state_error = "persisted result contract identity is incomplete"
    elif persisted_kind is not None:
        if (
            persisted_kind not in set(ResultContractKind)
            or not admits_result_contract_version(persisted_kind, persisted_version)
        ):
            result_state_error = "persisted result contract identity is unsupported"
        else:
            expected_result_version = persisted_version
    elif phase is not None:
        selected_kind = select_result_contract(profile, phase, run)
        expected_result_version = result_contract_version(
            selected_kind, profile, phase, run
        )
    else:
        expected_result_version = None
    actual_kind = (
        ResultContractKind.WORK_RESULT if isinstance(result, WorkResult)
        else ResultContractKind.REVIEW_VERDICT if isinstance(result, ReviewVerdict)
        else ResultContractKind.GENERIC_ROUTING_RESULT
    )
    if (
        result_state_error is None
        and not admits_result_contract_version(actual_kind, result.schema_version)
    ):
        result_state_error = "result contract identity is unsupported"
    elif result_state_error is None and persisted_kind is not None and actual_kind is not persisted_kind:
        result_state_error = "result semantic family does not match persisted contract identity"
    elif result_state_error is None and persisted_kind is None and actual_kind is not ResultContractKind.GENERIC_ROUTING_RESULT:
        result_state_error = "unpersisted result semantic family is unsupported"
    if result_state_error is None and result.schema_version != expected_result_version:
        result_state_error = "unsupported result schema version"
    elif run.status is not RunStatus.RUNNING or not correlated_hop:
        result_state_error = "result is not correlated to the current accepted Hop"
    elif (
        profile.schema_version == 3
        and phase is not None
        and phase.convergence_role is ConvergenceRole.EVALUATOR
        and trusted_qualification_index is None
    ):
        result_state_error = "current evaluator lacks trusted qualification input"
    elif trusted_qualification_index is not None and run.schema_version == 3:
        current_hop = run.hops[-1]
        expected_identity = (
            run.run_id,
            run.work_item_id,
            run.profile_id,
            run.profile_revision,
        )
        actual_identity = (
            None
            if trusted_qualification_index.run is None
            else (
                trusted_qualification_index.run.run_id,
                trusted_qualification_index.run.work_item_id,
                trusted_qualification_index.run.profile_id,
                trusted_qualification_index.run.profile_revision,
            )
        )
        matching = tuple(
            attempt
            for attempt in trusted_qualification_index.attempts
            if attempt.hop_id == hop_id
            and attempt.hop_sequence == current_hop.sequence
            and attempt.pre_route_anchor_sha256
            == current_hop.pre_route_anchor_sha256
        )
        if actual_identity != expected_identity:
            result_state_error = "trusted qualification index identity mismatch"
        elif len(matching) != 1:
            result_state_error = (
                "current Hop lacks one exact staged qualification attempt"
            )
    # Capture the correlated semantic observation *before* selecting the
    # controlling mechanical stop.  It is observation only: no route, Finding,
    # commit, or scope authority flows from it.
    observed_run = run
    if result_state_error is None and (result.requires_human or result.escalation is not None):
        question = result.escalation.question if result.escalation else "Agent requested human authority."
        kind = result.escalation.kind if result.escalation else "operational"
        observed_run = replace(
            run,
            semantic_stop=SemanticStop(kind=kind, question=question, source_hop_id=hop_id),
            proposed_findings=_proposed_findings(result),
        )
    mechanical_errors = (
        ("profile_error", profile_error),
        ("result_state_error", result_state_error),
        ("state_error", facts.state_error),
        ("repository_anomaly", facts.repository_anomaly),
        ("policy_anomaly", facts.policy_anomaly),
        ("required_evidence_error", facts.required_evidence_error),
    )
    for name, error in mechanical_errors:
        if error:
            # A controlling mechanical fact is not merely an explanatory stop
            # string.  It is durable diagnostic state too, so a semantic stop
            # captured above cannot hide the dirty/evidence/policy condition
            # which preempted it.
            diagnosed = replace(
                observed_run,
                anomalies=tuple(dict.fromkeys((*observed_run.anomalies, error))),
            )
            if name == "repository_anomaly" and _is_recoverable_mechanical_repository_anomaly(
                run, result, facts, error,
            ):
                return finish(
                    _stop_for_recoverable_mechanical(diagnosed, f"{MECHANICAL_PREEMPTION_PREFIX}{error}")
                )
            return finish(_stop_for_human(diagnosed, f"mechanical_preemption:{error}"))
    if result.requires_human or result.escalation is not None:
        question = (
            result.escalation.question if result.escalation else "Agent requested human authority."
        )
        suffix = f":{result.escalation.kind}" if result.escalation else ""
        return finish(
            _stop_for_human(observed_run, f"mechanical_preemption:human_authority{suffix}", question)
        )

    # A correlated semantic failure is terminal and discards every proposal.
    # It deliberately precedes scope/route/Finding guards (11.5.2 P5B-C6).
    if result.outcome is Outcome.FAILED:
        return finish(_stop_for_human(run, "result_failed"))

    if result.scope_changed:
        return finish(
            _stop_for_human(
                replace(run, proposed_findings=_proposed_findings(result)),
                "mechanical_preemption:scope_changed",
            )
        )

    assert phase is not None
    if (
        phase.convergence_role is ConvergenceRole.EVALUATOR
        and result.requested_route == phase.escape_route
    ):
        return finish(
            _stop_for_human(
                run,
                f"mechanical_preemption:reserved_route:{result.requested_route}",
            )
        )
    if (
        phase.evidence_failure_route is not None
        and result.requested_route == phase.evidence_failure_route
    ):
        return finish(
            _stop_for_human(
                run,
                f"mechanical_preemption:reserved_route:{result.requested_route}",
            )
        )
    route = phase.routes.get(result.requested_route)
    if route is None:
        return finish(
            _stop_for_human(
                run,
                f"mechanical_preemption:unknown_route:{result.requested_route}",
            )
        )
    if result.outcome is Outcome.CHANGES_REQUIRED and phase.review is None:
        return finish(
            _stop_for_human(
                run, "mechanical_preemption:changes_required_requires_review"
            )
        )
    if phase.review and phase.review.authority is ReviewAuthority.ADVISORY:
        if route.effect is RouteEffect.COMPLETE:
            return finish(_stop_for_human(run, "advisory_review_cannot_accept_or_complete"))
        authority = FindingAuthority.AGENT
        permitted_operations: tuple[str, ...] = ()
    elif phase.review and phase.review.authority is ReviewAuthority.GATE:
        authority = FindingAuthority.GATE
        permitted_operations = phase.review.finding_authority
    else:
        authority = FindingAuthority.AGENT
        permitted_operations = ()

    try:
        _validate_convergence_records_before_apply(
            run,
            result,
            phase=phase,
            profile=profile,
            route=route,
        )
        updated, finding_delta_ids = _apply_finding_deltas(
            run,
            result.findings,
            hop_id=hop_id,
            authority=authority,
            permitted_gate_operations=permitted_operations,
            convergence_role=phase.convergence_role,
            result_schema_version=result.schema_version,
        )
        if phase.convergence_role is ConvergenceRole.EVALUATOR:
            _validate_assessments_after_apply(run, updated, result)
    except ReductionError as error:
        return finish(_stop_for_human(run, f"mechanical_preemption:invalid_finding_delta:{error}"))

    updated = _with_convergence_records(updated, hop_id, result)
    updated = replace(
        updated,
        hops=tuple(
            replace(hop, finding_delta_ids=finding_delta_ids)
            if hop.hop_id == hop_id
            else hop
            for hop in updated.hops
        ),
    )

    if result.outcome is Outcome.BLOCKED:
        reduction = _stop_for_human(updated, "result_blocked")
        return finish(_with_finding_delta_ids(reduction, hop_id, finding_delta_ids))

    route_key = result.requested_route
    if (
        not facts.required_evidence_failed
        and result.outcome is Outcome.COMPLETED
        and phase.review is not None
        and phase.review.authority is ReviewAuthority.GATE
        and phase.review.failed_evidence_route is not None
        and route_key == phase.review.failed_evidence_route
        and not any(
            finding.state is FindingState.OPEN and finding.blocking
            for finding in updated.findings
        )
    ):
        # C(iii): a gate review that found nothing to correct (``completed``,
        # no open blocking Finding) but requested exactly the phase's
        # ``failed_evidence_route`` is contradictory -- that route exists
        # only for a required-evidence *failure*, never as an ordinary
        # accept-or-correct choice. Reject outright (the smallest option):
        # this reducer never substitutes its own route choice for the
        # reviewer's, so it cannot silently normalise the request into the
        # accepting route without manufacturing a disposition the review
        # never made, and it cannot let the request stand without creating
        # exactly the silent hand-back-to-Worker defect this WorkItem fixes.
        reduction = _stop_for_human(
            updated,
            "mechanical_preemption:contradictory_route:outcome_completed_requests_failed_evidence_route",
        )
        return finish(_with_finding_delta_ids(reduction, hop_id, finding_delta_ids))
    if facts.required_evidence_failed:
        if phase.review is not None:
            failure_key = (
                phase.review.failed_evidence_route
                if phase.review.authority is ReviewAuthority.GATE
                else None
            )
        else:
            # Coordinator-reserved, review-less Worker routing (S-2): the
            # agent can neither see nor select this route (permitted_route_
            # keys and the prompt header exclude it; a forged selection is
            # preempted above), so only a trusted required-evidence failure
            # ever reaches it.
            failure_key = phase.evidence_failure_route
        failure_route = phase.routes.get(failure_key) if failure_key else None
        if (
            failure_route is None
            or failure_route.effect not in {RouteEffect.GOTO, RouteEffect.AWAIT_HUMAN}
        ):
            reduction = _stop_for_human(
                updated, "required_evidence_failed_without_route"
            )
            return finish(_with_finding_delta_ids(reduction, hop_id, finding_delta_ids))
        route_key = failure_key
        route = failure_route

    if (
        profile.schema_version == 3
        and profile.convergence is not None
        and phase.convergence_role is ConvergenceRole.EVALUATOR
        and result.outcome is Outcome.CHANGES_REQUIRED
        and result.requested_route == phase.normal_correction_route
        and route_key == result.requested_route
        and not facts.required_evidence_failed
    ):
        assert trusted_qualification_index is not None
        try:
            convergence_facts = derive_convergence_facts(
                updated,
                trusted_qualification_index,
                profile.convergence.qualified_cycle_limit,
            )
        except (ReductionError, ValueError) as error:
            reduction = _stop_for_human(
                updated,
                f"mechanical_preemption:invalid_qualification_input:{error}",
            )
            return finish(
                _with_finding_delta_ids(reduction, hop_id, finding_delta_ids)
            )
        triggering_ids = tuple(
            fact.finding_id
            for fact in convergence_facts
            if fact.goalpost_reached
        )
        if triggering_ids:
            escape_key = phase.escape_route
            escape = phase.routes.get(escape_key or "")
            if escape_key is None or escape is None:
                reduction = _stop_for_human(
                    updated, "mechanical_preemption:invalid_convergence_profile"
                )
                return finish(
                    _with_finding_delta_ids(reduction, hop_id, finding_delta_ids)
                )
            route_key = escape_key
            route = escape
            route_reason = "convergence_escape:" + ",".join(triggering_ids)

    if result.outcome is Outcome.CHANGES_REQUIRED and route.effect is RouteEffect.COMPLETE:
        reduction = _stop_for_human(updated, "changes_required_cannot_complete")
        return finish(_with_finding_delta_ids(reduction, hop_id, finding_delta_ids))

    invocation_needed = route.supervisor or route.effect is RouteEffect.GOTO
    if invocation_needed and updated.hop_used >= updated.hop_limit:
        reduction = finish(
            Reduction(
                run=replace(
                    updated,
                    status=RunStatus.AWAITING_HUMAN_BUDGET,
                    stop_reason="autonomous_hop_budget_exhausted",
                ),
                route_key=None,
                autonomous_route=False,
                supervisor_required=False,
            )
        )
        return _with_finding_delta_ids(reduction, hop_id, finding_delta_ids)
    if route.supervisor:
        reduction = finish(
            Reduction(
                run=replace(
                    updated,
                    status=RunStatus.AWAITING_SUPERVISOR,
                    stop_reason="supervisor_judgment_required",
                ),
                route_key=None,
                autonomous_route=False,
                supervisor_required=True,
            )
        )
        return _with_finding_delta_ids(reduction, hop_id, finding_delta_ids)
    reduction = finish(_apply_route(updated, route_key, route))
    return _with_finding_delta_ids(reduction, hop_id, finding_delta_ids)


def _with_finding_delta_ids(
    reduction: Reduction, hop_id: str, finding_delta_ids: tuple[str, ...]
) -> Reduction:
    updated_hops = tuple(
        replace(hop, finding_delta_ids=finding_delta_ids)
        if hop.hop_id == hop_id
        else hop
        for hop in reduction.run.hops
    )
    return replace(reduction, run=replace(reduction.run, hops=updated_hops))


def _with_convergence_records(run: Run, hop_id: str, result: ResultValue) -> Run:
    if not isinstance(result, RoutingResult) or result.schema_version != 2:
        return run
    return replace(
        run,
        hops=tuple(
            replace(
                hop,
                coverage_claims=result.coverage_claims,
                convergence_assessments=result.convergence_assessments,
                diagnosis=result.diagnosis,
                strategy_revision=result.strategy_revision,
                strategy_assessment=result.strategy_assessment,
            )
            if hop.hop_id == hop_id
            else hop
            for hop in run.hops
        ),
    )


def confirm_supervisor_route(run: Run, profile: WorkflowProfile, route_key: str) -> Reduction:
    """Confirm one already-authorized route; no Finding mutation is accepted here."""

    recorded_supervisor = bool(run.hops and run.hops[-1].attribution == "supervisor")
    if run.status is not RunStatus.AWAITING_SUPERVISOR or not recorded_supervisor:
        raise ReductionError("Run is not awaiting supervisor judgment")
    phase, error = _profile_phase(run, profile)
    if error:
        return _stop_for_human(run, f"mechanical_preemption:{error}")
    assert phase is not None
    route = phase.routes.get(route_key)
    if route is None or not route.supervisor:
        return _stop_for_human(run, f"supervisor selected unauthorized route:{route_key}")
    if route.effect is RouteEffect.GOTO and run.hop_used >= run.hop_limit:
        return Reduction(
            run=replace(
                run,
                status=RunStatus.AWAITING_HUMAN_BUDGET,
                stop_reason="autonomous_hop_budget_exhausted",
            ),
            route_key=None,
            autonomous_route=False,
            supervisor_required=False,
        )
    return _apply_route(run, route_key, route)


def authorize_prerequisite(run: Run, *, child_run_id: str) -> Run:
    if run.status is not RunStatus.AWAITING_HUMAN:
        raise ReductionError("prerequisite authorization requires an awaiting-human Run")
    prerequisite_reasons = {
        "prerequisite_requires_explicit_human_authorization",
        "mechanical_preemption:human_authority:prerequisite",
    }
    if run.stop_reason not in prerequisite_reasons:
        raise ReductionError("Run is not stopped for prerequisite authorization")
    return replace(
        run,
        status=RunStatus.SUSPENDED,
        child_run_id=child_run_id,
        suspension_head=run.current_head,
        stop_reason="suspended_for_prerequisite",
        human_question=None,
    )


def require_reconcile(
    run: Run,
    *,
    reason: str,
    current_head: str,
    reality_error: str | None = None,
) -> Run:
    """Use the same current-reality boundary for interruption and child return.

    ``reason="mechanical_recoverable"`` (A/B, WI-WFC-RECOVERY-ROUTING-001) is
    the one case that preserves rather than overwrites ``stop_reason`` and
    ``human_question``: its caller has already established (via
    ``recoverable_mechanical_stop_anomaly``) that the Run's own
    ``mechanical_preemption:`` text *is* the honest, precise diagnosis, and
    that no human question is open. It is reachable both from ``RUNNING``
    (A, the moment the mechanical anomaly is first observed) and from
    ``AWAITING_HUMAN`` (B, retroactively reclassifying an already-terminal
    Run stopped before this predicate existed -- never from any other
    status, so a genuine human-authority stop can never be reclassified this
    way).
    """

    if reason not in {
        INTERRUPTION_RECONCILE_REASON, "prerequisite_return", "mechanical_recoverable",
        HOP_COMPLETION_RECONCILE_REASON,
    }:
        raise ReductionError(f"unknown reconcile reason: {reason}")
    allowed_statuses = {
        INTERRUPTION_RECONCILE_REASON: {
            RunStatus.READY,
            RunStatus.RUNNING,
            RunStatus.AWAITING_SUPERVISOR,
        },
        "prerequisite_return": {RunStatus.SUSPENDED},
        "mechanical_recoverable": {RunStatus.RUNNING, RunStatus.AWAITING_HUMAN},
        # R-3: reachable only from the moment ``record_hop`` has charged the
        # accepted invocation, which is exactly ``RUNNING``. Never from a
        # terminal or human-authority status, so no decided Run can be
        # reclassified as a pending Hop.
        HOP_COMPLETION_RECONCILE_REASON: {RunStatus.RUNNING},
    }
    idempotent_reentry = (
        run.status is RunStatus.RECONCILE_REQUIRED and run.reconcile_reason == reason
    )
    if run.status not in allowed_statuses[reason] and not idempotent_reentry:
        raise ReductionError(
            f"{reason} reconciliation is invalid from Run status {run.status.value}"
        )
    anomalies = run.anomalies
    if reality_error:
        anomalies = (*anomalies, reality_error)
    anchor = run.suspension_head if reason == "prerequisite_return" else run.current_head
    stop_reason = (
        run.stop_reason if reason == "mechanical_recoverable"
        else EXPLICIT_RESUME_STOP_REASON
    )
    human_question = (
        None if reason == "mechanical_recoverable"
        else run.human_question
        or (
            HOP_COMPLETION_RECONCILE_QUESTION
            if reason == HOP_COMPLETION_RECONCILE_REASON
            else INTERRUPTION_RECONCILE_QUESTION
        )
    )
    return replace(
        run,
        current_head=current_head,
        status=RunStatus.RECONCILE_REQUIRED,
        reconcile_reason=reason,
        reconcile_anchor=anchor,
        stop_reason=stop_reason,
        human_question=human_question,
        anomalies=anomalies,
    )


def resume_after_reconcile(run: Run, profile: WorkflowProfile, *, current_head: str) -> Run:
    """Move a reconciled Run back to ``READY`` at its unchanged phase and Hop budget.

    ``mechanical_recoverable`` deliberately keeps its anomaly text: B
    preserves it in the Run record rather than requiring (or performing) any
    clearing, since it is historical diagnostic provenance of the recovered
    stop, not an unresolved blocker; every other reconcile reason keeps the
    pre-existing "anomalies must be resolved before resume" rule unchanged.
    """

    if run.status is not RunStatus.RECONCILE_REQUIRED:
        raise ReductionError("Run does not require reconciliation")
    _, error = _profile_phase(run, profile)
    if error:
        raise ReductionError(error)
    if run.anomalies and run.reconcile_reason != "mechanical_recoverable":
        raise ReductionError("reconcile anomalies must be resolved before resume")
    if current_head != run.current_head:
        raise ReductionError("current HEAD changed after reconciliation")
    if run.hop_used > run.hop_limit:
        raise ReductionError("Hop limit cannot be below used Hops")
    return replace(
        run,
        status=RunStatus.READY,
        stop_reason=None,
        human_question=None,
    )


def resume_after_dispatch_hold(
    run: Run, profile: WorkflowProfile, *, current_head: str,
) -> Run:
    """Return a Run stopped by a withdrawn dispatch hold to ``READY`` (P1).

    Pure and total, like its neighbours. The hold stop changed only
    ``status``, ``stop_reason`` and ``human_question``, so undoing exactly
    those three returns the Run it was before the hold -- same phase, same
    HEAD, same charged Hops, same Hop budget, and no ``reconcile_*`` field
    that the reconcile detour would have left behind. It authorizes nothing
    and charges nothing. The two live facts the predicate takes as
    parameters are asserted absent here: this function is only reachable for
    a hold already withdrawn, and the caller has just checked there is no
    marker.
    """

    stop_reason, refusal = diagnose_hold_recovery_eligibility(
        run, hold_present=False, dispatch_marker_present=False,
    )
    if stop_reason is None:
        raise ReductionError(refusal or "Run is not stopped for a dispatch hold")
    _, error = _profile_phase(run, profile)
    if error:
        raise ReductionError(error)
    if current_head != run.current_head:
        raise ReductionError("current HEAD changed after the dispatch hold")
    if run.hop_used > run.hop_limit:
        raise ReductionError("Hop limit cannot be below used Hops")
    return replace(run, status=RunStatus.READY, stop_reason=None, human_question=None)


def resume_after_evidence_diagnostic_context_stop(
    run: Run, profile: WorkflowProfile, *, current_head: str,
) -> Run:
    """Return a Run stopped for an evidence-diagnostic overflow to ``READY``.

    Pure and total, like ``resume_after_dispatch_hold``, and the same inverse:
    the dispatch frame's stop (``stop_continuation``) changed only ``status``,
    ``stop_reason`` and ``human_question``, so undoing exactly those three
    returns the Run the engine had at its dispatch boundary -- same phase, same
    HEAD, same charged Hops, same Hop budget, no ``reconcile_*`` field. It
    authorizes nothing, charges nothing and replays no Hop: the engine's next
    dispatch evaluates the same fit check on the Run it is handed, and either
    dispatches the Hop that did not start or records this stop again.
    """

    stop_reason, refusal = diagnose_evidence_diagnostic_context_recovery_eligibility(
        run, dispatch_marker_present=False,
    )
    if stop_reason is None:
        raise ReductionError(
            refusal or "Run is not stopped for an evidence-diagnostic context overflow"
        )
    _, error = _profile_phase(run, profile)
    if error:
        raise ReductionError(error)
    if current_head != run.current_head:
        raise ReductionError("current HEAD changed after the evidence-diagnostic context stop")
    if run.hop_used > run.hop_limit:
        raise ReductionError("Hop limit cannot be below used Hops")
    return replace(run, status=RunStatus.READY, stop_reason=None, human_question=None)


def resume_pending_hop(run: Run, profile: WorkflowProfile, *, current_head: str) -> Run:
    """Return a pending Hop's Run to ``RUNNING``, for that same Hop (R-3).

    ``RUNNING``, not ``READY``: the Hop is already charged and its accepted
    result is already stored, so what follows is that Hop's own reduction,
    and ``reduce_result`` requires exactly this state and exactly this
    correlated last Hop. A pending Hop therefore needs no free Hop budget --
    completing it invokes no agent and charges nothing new -- which is the
    one way this function differs from ``resume_after_reconcile`` beyond its
    target status.

    Pure and total, like its neighbour: every refusal is a ``ReductionError``
    before any effect, and nothing here reads or writes a route, a Finding or
    an evidence fact.
    """

    hop_id, refusal = diagnose_hop_completion_recovery_eligibility(run)
    if hop_id is None:
        raise ReductionError(
            refusal or "Run does not hold a pending Hop awaiting completion"
        )
    if not hop_completion_admitted(run, profile):
        raise ReductionError(
            f"phase {run.phase} does not declare the pending-Hop disposition"
        )
    _, error = _profile_phase(run, profile)
    if error:
        raise ReductionError(error)
    if current_head != run.current_head:
        raise ReductionError("current HEAD changed after reconciliation")
    if run.hop_used > run.hop_limit:
        raise ReductionError("Hop limit cannot be below used Hops")
    return replace(
        run,
        status=RunStatus.RUNNING,
        stop_reason=None,
        human_question=None,
    )


# --------------------------------------------------------------------------
# O8, WI-WFC-BETA2-O8-001: the explicit, recorded maintainer extension of a
# budget-stopped Run's effective Hop ceiling (decision D7a; see
# ``FTR-WFC-STOPPED-RUN-CONTINUATION-ECONOMY``'s Design section). Pure and
# total: every refusal is named here, before the boundary performs any
# effect, and the only state this reduction changes is ``hop_limit``,
# ``status``, ``stop_reason`` and the appended ``budget_extensions`` record.
# ``hop_used`` and ``hops`` are never read for anything but validation and
# never written -- used Hops are never reset or refunded (`WFC-AUTO-05`).
# Nothing here reads, writes, opens or closes a Finding (D7b).
# --------------------------------------------------------------------------

BUDGET_EXHAUSTED_STOP_REASON = "autonomous_hop_budget_exhausted"

# The per-call bound. Under ``robust@v1`` one correction cycle is three Hops
# (Worker correction, focused review, renewed broad review); four admits that
# cycle plus one further Worker Hop, which is the whole shape the record's
# friction entries 15 and 19 describe. More in one step is new work, and new
# work belongs in a Commission that is authored, previewed and reviewed as
# one.
BUDGET_EXTENSION_MAX_PER_CALL = 4

# The authority statement must be long enough to name an instruction rather
# than merely assert one.
BUDGET_EXTENSION_MIN_AUTHORITY_CHARACTERS = 40

# Spellings that are an *authorisation gesture*, not a statement of the
# maintainer's instruction. The realistic failure mode this closes is an
# agent reflexively reusing the launch ritual's ``--yes`` as if it were
# authority; it is deliberately not a defence against a deliberately
# fabricated sentence, which no CLI control can be (see the record's "What
# this cannot enforce, stated honestly").
BUDGET_EXTENSION_BARE_AUTHORITY_TOKENS = frozenset({
    "y", "n", "yes", "no", "ok", "okay", "sure", "go", "proceed", "continue",
    "approve", "approved", "authorise", "authorised", "authorize", "authorized",
    "confirm", "confirmed", "grant", "granted", "accept", "accepted",
    "permit", "permitted", "allow", "allowed", "maintainer", "operator",
    "human", "user", "me", "i", "it", "this", "that", "the", "and", "a",
    "extend", "extension", "budget", "hops", "hop", "more", "please",
})


def budget_extension_total_bound(run: Run) -> int:
    """The total number of Hops this Run's extensions may ever add.

    Half the ceiling admission itself judged, rounded up: an extension
    corrects the operator's own budget estimate, it does not re-commission.
    Computed from the Run's own record, so repeated small extensions cannot
    creep past it.
    """

    admitted = run.admitted_hop_limit
    return (admitted + 1) // 2


def normalized_authority_statement(authority: str) -> str:
    """Collapse whitespace; the stored statement itself stays verbatim."""

    return " ".join(authority.split())


def _authority_words(normalized: str) -> tuple[str, ...]:
    return tuple(
        word for word in (
            segment.strip("-_.,;:!?()[]{}\"'`*").casefold()
            for segment in normalized.split(" ")
        ) if word
    )


def refuse_degenerate_authority(authority: str) -> str | None:
    """Name the refusal for an empty or gesture-only authority statement.

    Returns ``None`` when the statement is admissible, else the reason.
    """

    normalized = normalized_authority_statement(authority)
    if not normalized:
        return "the recorded maintainer authority statement is empty"
    words = _authority_words(normalized)
    if words and set(words).issubset(BUDGET_EXTENSION_BARE_AUTHORITY_TOKENS):
        return (
            "the recorded maintainer authority statement is a bare authorisation "
            "token, not a statement of the maintainer's instruction"
        )
    if len(normalized) < BUDGET_EXTENSION_MIN_AUTHORITY_CHARACTERS:
        return (
            "the recorded maintainer authority statement is too short to name the "
            f"maintainer's instruction (minimum {BUDGET_EXTENSION_MIN_AUTHORITY_CHARACTERS} "
            f"characters, got {len(normalized)})"
        )
    return None


def diagnose_budget_extension_state(run: Run) -> str | None:
    """Name why this Run's *state* admits no budget extension, or ``None``.

    Separated from ``extend_hop_budget`` so a read-only surface (a preview,
    a report) can state the same refusal without constructing a grant.
    """

    if run.status is not RunStatus.AWAITING_HUMAN_BUDGET:
        return (
            "the Run is not stopped on an exhausted autonomous Hop budget: "
            f"{run.status.value}"
        )
    if run.stop_reason != BUDGET_EXHAUSTED_STOP_REASON:
        return (
            "the Run's stop reason is not an exhausted autonomous Hop budget: "
            f"{run.stop_reason}"
        )
    if run.hop_used < run.hop_limit:
        return (
            "the Run is not actually out of autonomous Hop budget: "
            f"{run.hop_used} of {run.hop_limit} Hops used"
        )
    if run.hop_used > run.hop_limit:
        return "the Run's used Hops exceed its own Hop ceiling"
    if run.semantic_stop is not None:
        return (
            "the Run carries a frozen semantic stop; it needs the human's answer, "
            "not more autonomous Hop budget"
        )
    return None


def diagnose_budget_extension_amount(
    run: Run, additional_hops: int, *, policy_max_autonomous_hops: int,
) -> str | None:
    """Name why this *amount* is out of bounds for this Run, or ``None``."""

    if isinstance(additional_hops, bool) or not isinstance(additional_hops, int):
        return "the requested extension must be a positive integer number of Hops"
    if additional_hops < 1:
        return (
            "the requested extension must be a positive integer number of Hops: "
            f"{additional_hops}"
        )
    if additional_hops > BUDGET_EXTENSION_MAX_PER_CALL:
        return (
            f"the requested extension of {additional_hops} Hops exceeds the per-call "
            f"bound of {BUDGET_EXTENSION_MAX_PER_CALL} Hops"
        )
    bound = budget_extension_total_bound(run)
    already = run.extended_hops
    if already + additional_hops > bound:
        return (
            f"the requested extension of {additional_hops} Hops exceeds this Run's total "
            f"extension bound of {bound} Hops ({already} already granted against an "
            f"admitted ceiling of {run.admitted_hop_limit})"
        )
    if policy_max_autonomous_hops < 1:
        return "the admitted repository policy declares no usable autonomous Hop ceiling"
    if run.hop_limit + additional_hops > policy_max_autonomous_hops:
        return (
            f"the resulting ceiling of {run.hop_limit + additional_hops} Hops exceeds the "
            f"admitted repository policy ceiling of {policy_max_autonomous_hops} Hops"
        )
    if run.hop_limit + additional_hops > COORDINATOR_HARD_MAX_AUTONOMOUS_HOPS:
        return (
            f"the resulting ceiling of {run.hop_limit + additional_hops} Hops exceeds the "
            f"Coordinator hard maximum of {COORDINATOR_HARD_MAX_AUTONOMOUS_HOPS} Hops"
        )
    return None


def extend_hop_budget(
    run: Run,
    *,
    additional_hops: int,
    authority: str,
    granted_at: str,
    policy_max_autonomous_hops: int,
) -> Run:
    """Raise a budget-stopped Run's effective ceiling by a recorded grant.

    The Run returns to ``READY`` at its unchanged phase, with its Findings,
    its pinned governing truth, its recorded Hops and its charged Hop count
    untouched -- only ``hop_limit`` rises, and only by the recorded amount.
    An open blocking Finding deliberately does *not* refuse: continuing the
    Run's own reviewed correction/review chain is the only thing that may
    dispose of it, and this reduction has no Finding authority whatsoever.
    """

    state_refusal = diagnose_budget_extension_state(run)
    if state_refusal is not None:
        raise ReductionError(state_refusal)
    amount_refusal = diagnose_budget_extension_amount(
        run, additional_hops, policy_max_autonomous_hops=policy_max_autonomous_hops,
    )
    if amount_refusal is not None:
        raise ReductionError(amount_refusal)
    authority_refusal = refuse_degenerate_authority(authority)
    if authority_refusal is not None:
        raise ReductionError(authority_refusal)
    if not isinstance(granted_at, str) or not granted_at.strip():
        raise ReductionError("a budget extension must record the time it was granted")

    extension = BudgetExtension(
        sequence=len(run.budget_extensions) + 1,
        granted_at=granted_at,
        additional_hops=additional_hops,
        hop_limit_before=run.hop_limit,
        hop_limit_after=run.hop_limit + additional_hops,
        hop_used_at_grant=run.hop_used,
        run_status_at_grant=run.status.value,
        stop_reason_at_grant=run.stop_reason or "",
        current_head_at_grant=run.current_head,
        authority=authority,
        authority_sha256=hashlib.sha256(authority.encode("utf-8")).hexdigest(),
    )
    return replace(
        run,
        status=RunStatus.READY,
        stop_reason=None,
        human_question=None,
        hop_limit=extension.hop_limit_after,
        budget_extensions=(*run.budget_extensions, extension),
    )


def permitted_route_keys(run: Run, profile: WorkflowProfile) -> tuple[str, ...]:
    """Derive finite choices; route authority is never read from Run state."""

    phase, error = _profile_phase(run, profile)
    if error or phase is None:
        return ()
    paused_or_terminal = {
        RunStatus.AWAITING_HUMAN,
        RunStatus.AWAITING_HUMAN_BUDGET,
        RunStatus.RECONCILE_REQUIRED,
        RunStatus.SUSPENDED,
        RunStatus.COMPLETED,
        RunStatus.STOPPED,
    }
    if run.status in paused_or_terminal:
        return ()
    if run.status is RunStatus.AWAITING_SUPERVISOR:
        return tuple(sorted(key for key, route in phase.routes.items() if route.supervisor))
    reserved: set[str] = set()
    if phase.convergence_role is ConvergenceRole.EVALUATOR and phase.escape_route is not None:
        reserved.add(phase.escape_route)
    if phase.evidence_failure_route is not None:
        reserved.add(phase.evidence_failure_route)
    return tuple(sorted(key for key in phase.routes if key not in reserved))
