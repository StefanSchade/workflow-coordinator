"""R-3, WI-WFC-EVIDENCE-RECOVERY-R3-001: the profile fact, the pending state
and the third pure recovery predicate.

Three layers, all pure and fast:

* *The profile fact* ``Phase.evidence_inconclusive`` -- the second optional
  key of profile schema 2 (plan 5.1): its closed value set, its default, the
  one shape it is refused on, and the fact that no profile compiled today
  emits it. These parser cases live here rather than in
  ``test_serialization.py`` because that module is outside this WorkItem's
  authorized scope; they are the same kind of assertion its own
  ``evidence_failure_route`` block makes for S-2's key.
* *The pending state* -- ``require_reconcile``'s new reason, the reduction
  that produces it, and what it does and does not touch.
* *The third predicate* ``diagnose_hop_completion_recovery_eligibility`` and
  ``resume_pending_hop``, over every Run shape, with every conjunct violated
  one at a time.

What is deliberately *not* here: anything that needs a journal, Git or a
process. The planner owns that (``test_hop_completion_planner.py``) and the
end-to-end behaviour is proven through the real engine
(``test_hop_completion_lifecycle.py``).
"""

from __future__ import annotations

from dataclasses import replace

import pytest
import yaml

from workflow_coordinator.model import EvidenceInconclusive, Hop, RunStatus, record_hop
from workflow_coordinator.reducer import (
    EXPLICIT_RESUME_STOP_REASON,
    HOP_COMPLETION_RECONCILE_QUESTION,
    HOP_COMPLETION_RECONCILE_REASON,
    INTERRUPTION_RECONCILE_REASON,
    ReductionError,
    diagnose_hop_completion_recovery_eligibility,
    diagnose_mechanical_recovery_eligibility,
    diagnose_quiescent_interruption_recovery_eligibility,
    hop_completion_admitted,
    require_reconcile,
    resume_after_reconcile,
    resume_pending_hop,
    stop_for_hop_completion_pending,
)
from workflow_coordinator.serialization import ValidationError, workflow_profile_from_yaml
from tests.support import phase, profile, route, run_for

BASE_HEAD = "head-0"
END_HEAD = "head-1"


# --------------------------------------------------------------------------
# The profile fact.
# --------------------------------------------------------------------------

def _profile_document(**phase_overrides) -> dict:
    implement = {
        "role": "worker",
        "components": {"role": ["worker"], "modifiers": [], "repository_policy": []},
        "durable_artifact": "none",
        "authorized_scope": ["src"],
        "authorized_actions": ["edit", "commit"],
        "human_gates": [],
        "evidence": ["tests"],
        "review": None,
        "routes": {"accept": {"effect": "complete"}},
    }
    implement.update(phase_overrides)
    return {
        "schema_version": 2, "profile_id": "fixture", "revision": "1",
        "phases": {"implement": implement},
    }


def _parse(document: dict):
    return workflow_profile_from_yaml(yaml.safe_dump(document))


def test_the_key_is_absent_by_default_and_means_stop():
    parsed = _parse(_profile_document())

    assert parsed.phases["implement"].evidence_inconclusive is EvidenceInconclusive.STOP


@pytest.mark.parametrize("value", ["stop", "reconcile"])
def test_the_closed_value_set_is_admitted_on_a_gated_phase(value):
    parsed = _parse(_profile_document(evidence_inconclusive=value))

    assert parsed.phases["implement"].evidence_inconclusive.value == value


def test_the_key_is_admitted_on_a_gate_review_phase_too():
    """Plan 5.1: admitted on any phase that has evidence, review or not --
    on a review phase is where its value is largest, because an evidence
    timeout no longer discards a completed review."""

    document = _profile_document(
        role="independent_reviewer",
        components={"role": ["reviewer"], "modifiers": [], "repository_policy": []},
        review={
            "purpose": "independent review", "breadth": "broad", "authority": "gate",
            "context": "fresh", "blocking_policy": "blocking_only",
            "trigger": "profile_selected", "exit": "declared_route",
            "finding_authority": ["resolve"], "failed_evidence_route": "correction",
        },
        routes={
            "accept": {"effect": "complete"},
            "correction": {"effect": "await_human", "question": "fix it"},
        },
        evidence_inconclusive="reconcile",
    )
    parsed = _parse(document)

    assert parsed.phases["implement"].evidence_inconclusive is EvidenceInconclusive.RECONCILE
    assert parsed.phases["implement"].review is not None


def test_the_key_is_refused_on_a_phase_without_evidence():
    with pytest.raises(ValidationError, match="requires declared evidence"):
        _parse(_profile_document(evidence=[], evidence_inconclusive="reconcile"))


def test_an_unknown_value_is_refused():
    with pytest.raises(ValidationError):
        _parse(_profile_document(evidence_inconclusive="retry"))


def test_v1_programs_keep_stop_and_robust_v2_declares_reconcile_on_every_phase():
    """``simple@v1`` and ``robust@v1`` keep ``stop`` unchanged (decision D17
    is what makes that enough; the D17 regression this guards). S-4,
    WI-WFC-EVIDENCE-RECOVERY-S4-002: ``robust@v2`` is the first and, today,
    only offered program that declares ``evidence_inconclusive: reconcile``,
    and it does so on every one of its phases."""

    from workflow_coordinator.commissioning import _consumer_program_template

    for program in (("simple", "v1"), ("robust", "v1")):
        template = _consumer_program_template(*program)
        for phase_data in template["phases"].values():
            assert "evidence_inconclusive" not in phase_data

    template = _consumer_program_template("robust", "v2")
    for phase_data in template["phases"].values():
        assert phase_data["evidence_inconclusive"] == "reconcile"


# --------------------------------------------------------------------------
# The admission gate every R-3 path consults first.
# --------------------------------------------------------------------------

def _reconcile_profile(*, inconclusive=EvidenceInconclusive.RECONCILE, schema_version=2):
    work = replace(
        phase({"done": route("complete")}),
        evidence=("tests",),
        evidence_inconclusive=inconclusive,
    )
    return profile({"work": work}, schema_version=schema_version)


def _charged(workflow=None, **hop_overrides):
    workflow = workflow or _reconcile_profile()
    run = replace(run_for(workflow, initial_phase="work"), current_head=BASE_HEAD)
    fields = {
        "hop_id": "H001", "sequence": 1, "phase": "work", "role": "worker",
        "context": "fresh", "started_at": "local", "ended_at": "local",
        "base_head": BASE_HEAD, "end_head": END_HEAD, "actual_commits": (END_HEAD,),
        "invocation_status": "accepted", "outcome": "completed",
        "finding_delta_ids": (), "evidence_refs": (), "applied_route": None,
        "stop_reason": None, "summary": "done", "attribution": "agent",
    }
    fields.update(hop_overrides)
    return workflow, record_hop(run, Hop(**fields))


def test_the_gate_requires_the_declaration_and_schema_two():
    workflow, charged = _charged()
    assert hop_completion_admitted(charged, workflow) is True

    stop_workflow = _reconcile_profile(inconclusive=EvidenceInconclusive.STOP)
    _, stop_charged = _charged(workflow=stop_workflow)
    assert hop_completion_admitted(stop_charged, stop_workflow) is False

    schema3 = _reconcile_profile(schema_version=3)
    run3 = replace(
        run_for(schema3, initial_phase="work", run_schema_version=3), current_head=BASE_HEAD,
    )
    assert hop_completion_admitted(run3, schema3) is False


def test_the_gate_is_false_for_a_phase_the_profile_does_not_hold():
    workflow, charged = _charged()
    assert hop_completion_admitted(replace(charged, phase="absent"), workflow) is False


# --------------------------------------------------------------------------
# The pending state.
# --------------------------------------------------------------------------

def test_the_pending_stop_charges_the_hop_and_reduces_nothing():
    _, charged = _charged()
    assert charged.status is RunStatus.RUNNING  # record_hop charged it.

    reduction = stop_for_hop_completion_pending(charged)

    pending = reduction.run
    assert pending.status is RunStatus.RECONCILE_REQUIRED
    assert pending.reconcile_reason == HOP_COMPLETION_RECONCILE_REASON
    assert pending.stop_reason == EXPLICIT_RESUME_STOP_REASON
    assert pending.human_question == HOP_COMPLETION_RECONCILE_QUESTION
    assert pending.reconcile_anchor == END_HEAD
    assert pending.current_head == END_HEAD
    # No route, no Finding, no anomaly, and the Hop keeps its id and charge.
    assert reduction.route_key is None
    assert reduction.autonomous_route is False
    assert reduction.supervisor_required is False
    assert pending.findings == ()
    assert pending.anomalies == ()
    assert pending.hop_used == 1
    assert pending.hops[-1].hop_id == "H001"
    assert pending.hops[-1].applied_route is None
    assert pending.hops[-1].stop_reason is None


@pytest.mark.parametrize(
    "status",
    [
        RunStatus.READY, RunStatus.AWAITING_HUMAN, RunStatus.AWAITING_HUMAN_BUDGET,
        RunStatus.AWAITING_SUPERVISOR, RunStatus.SUSPENDED, RunStatus.COMPLETED,
        RunStatus.STOPPED,
    ],
)
def test_the_pending_reason_is_reachable_only_from_running(status):
    """No decided or human-authority Run can be reclassified as a pending
    Hop: the reason is admitted from the one status ``record_hop`` leaves."""

    _, charged = _charged()
    with pytest.raises(ReductionError, match="is invalid from Run status"):
        require_reconcile(
            replace(charged, status=status),
            reason=HOP_COMPLETION_RECONCILE_REASON, current_head=END_HEAD,
        )


def test_re_entering_the_pending_reason_is_idempotent():
    _, charged = _charged()
    pending = stop_for_hop_completion_pending(charged).run

    again = require_reconcile(
        pending, reason=HOP_COMPLETION_RECONCILE_REASON, current_head=END_HEAD,
    )

    assert again == pending


def test_an_unknown_reconcile_reason_is_still_refused():
    _, charged = _charged()
    with pytest.raises(ReductionError, match="unknown reconcile reason"):
        require_reconcile(charged, reason="hop_completion", current_head=END_HEAD)


# --------------------------------------------------------------------------
# The third predicate, and its mutual exclusion from the other two.
# --------------------------------------------------------------------------

def _pending(**hop_overrides):
    workflow, charged = _charged(**hop_overrides)
    return workflow, stop_for_hop_completion_pending(charged).run


def test_the_predicate_admits_the_pending_shape_and_names_the_hop():
    _, pending = _pending()

    hop_id, refusal = diagnose_hop_completion_recovery_eligibility(pending)

    assert (hop_id, refusal) == ("H001", None)


def test_the_predicate_is_out_of_scope_for_every_other_run():
    workflow, charged = _charged()
    for run in (
        charged,
        replace(charged, status=RunStatus.READY),
        require_reconcile(charged, reason=INTERRUPTION_RECONCILE_REASON, current_head=END_HEAD),
    ):
        assert diagnose_hop_completion_recovery_eligibility(run) == (None, None)


def test_the_three_predicates_are_mutually_exclusive():
    """Each one's scope gate is the other two's silence, which is what keeps
    every non-admitted stop fail-closed."""

    _, pending = _pending()

    assert diagnose_hop_completion_recovery_eligibility(pending)[0] == "H001"
    assert diagnose_mechanical_recovery_eligibility(pending) == (None, None)
    assert diagnose_quiescent_interruption_recovery_eligibility(pending) == (None, None)


@pytest.mark.parametrize(
    "mutate,expected",
    [
        (lambda run: replace(run, stop_reason="something_else"), "not the pending-Hop reconcile reason"),
        (lambda run: replace(run, human_question="answer me"), "open human question of its own"),
        (lambda run: replace(run, anomalies=("dirty tracked state",)), "recorded repository anomalies"),
        (lambda run: replace(run, hops=()), "no recorded Hop outcome"),
        (lambda run: replace(run, current_head="moved"), "HEAD moved after the pending Hop"),
        (lambda run: replace(run, reconcile_anchor="moved"), "HEAD moved after the pending Hop"),
    ],
)
def test_every_run_side_conjunct_violated_one_at_a_time_refuses_by_name(mutate, expected):
    _, pending = _pending()

    hop_id, refusal = diagnose_hop_completion_recovery_eligibility(mutate(pending))

    assert hop_id is None
    assert expected in refusal


def test_a_semantic_stop_refuses():
    from workflow_coordinator.model import SemanticStop

    _, pending = _pending()
    stopped = replace(
        pending, semantic_stop=SemanticStop(kind="scope", question="?", source_hop_id="H001"),
    )

    assert "open semantic stop" in diagnose_hop_completion_recovery_eligibility(stopped)[1]


def test_an_uncertain_charge_in_the_pending_shape_refuses_rather_than_converting():
    """I4 again, from the Run side: a pending reason plus an uncertain
    charge is a state no path produces, and converting it is forbidden."""

    _, pending = _pending(role="uncertain_dispatch", outcome="uncertain", attribution="coordinator")

    hop_id, refusal = diagnose_hop_completion_recovery_eligibility(pending)

    assert hop_id is None
    assert "not an accepted agent invocation" in refusal


def test_an_already_reduced_hop_in_the_pending_shape_refuses():
    _, pending = _pending(applied_route="done")

    assert "already reduced" in diagnose_hop_completion_recovery_eligibility(pending)[1]


# --------------------------------------------------------------------------
# ``resume_pending_hop``: to ``running``, for that same Hop, charging nothing.
# --------------------------------------------------------------------------

def test_resume_returns_the_run_to_running_for_the_pending_hop():
    workflow, pending = _pending()

    resumed = resume_pending_hop(pending, workflow, current_head=END_HEAD)

    assert resumed.status is RunStatus.RUNNING
    assert resumed.stop_reason is None and resumed.human_question is None
    # Everything else is byte-identical: the charge, the Hop, the budget.
    assert replace(
        resumed, status=RunStatus.RECONCILE_REQUIRED,
        stop_reason=EXPLICIT_RESUME_STOP_REASON,
        human_question=HOP_COMPLETION_RECONCILE_QUESTION,
    ) == pending


def test_resume_needs_no_free_hop_budget():
    """Completing an accepted Hop invokes no agent and charges nothing new,
    so a Run at its ceiling is still resumable -- unlike the two classes
    that must dispatch a further Hop."""

    workflow, pending = _pending()
    at_ceiling = replace(pending, hop_limit=1)
    assert at_ceiling.hop_used == at_ceiling.hop_limit

    assert resume_pending_hop(at_ceiling, workflow, current_head=END_HEAD).status is RunStatus.RUNNING


def test_resume_refuses_a_moved_head():
    workflow, pending = _pending()

    with pytest.raises(ReductionError, match="current HEAD changed"):
        resume_pending_hop(pending, workflow, current_head="moved")


def test_resume_refuses_a_run_that_is_not_pending():
    workflow, charged = _charged()

    with pytest.raises(ReductionError):
        resume_pending_hop(charged, workflow, current_head=END_HEAD)


def test_resume_refuses_a_phase_that_no_longer_declares_the_disposition():
    _, pending = _pending()
    stop_workflow = _reconcile_profile(inconclusive=EvidenceInconclusive.STOP)

    with pytest.raises(ReductionError, match="does not declare the pending-Hop disposition"):
        resume_pending_hop(pending, stop_workflow, current_head=END_HEAD)


def test_the_pre_existing_resume_function_is_unchanged_and_no_path_reaches_it():
    """``resume_after_reconcile`` is deliberately *not* taught about this
    reason, and is deliberately not what completes a pending Hop.

    It is reason-agnostic by construction, so calling it on a pending Run
    would produce ``READY`` -- a Run that looks dispatchable with its Hop
    still unreduced. Two independent facts keep that unreachable rather than
    merely unlikely. The first is asserted here: no recovery class's
    predicate admits a pending Run, so this function's only caller never
    sees one. The second -- that the stranded state it *would* produce is
    itself refused by the planner rather than dispatching anything -- is
    asserted where the planner is tested
    (``test_hop_completion_planner.py``, "already charged but the Run does
    not record it as pending").
    """

    workflow, pending = _pending()

    assert diagnose_mechanical_recovery_eligibility(pending) == (None, None)
    assert diagnose_quiescent_interruption_recovery_eligibility(pending) == (None, None)

    stranded = resume_after_reconcile(pending, workflow, current_head=END_HEAD)
    assert stranded.status is RunStatus.READY  # pre-existing behaviour, unchanged.
    assert diagnose_hop_completion_recovery_eligibility(stranded) == (None, None)
