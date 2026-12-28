"""BP6a: the consolidated ``wfc report``, built purely from an audit projection."""

from __future__ import annotations

import json

import pytest

from tests import support as tests_support
from tests.fixtures.bp6 import archive_builder as ab
from tests.unit.test_audit_projection import (
    HOLD_REASON,
    HOLD_REQUESTED_AT,
    HOLD_STOP,
    place_archived_hold,
)
from workflow_coordinator import reducer
from workflow_coordinator.frontdoor import audit as au, report as rp
from workflow_coordinator.frontdoor.cli import main as cli_main
from workflow_coordinator.model import MechanicalFacts


def _audit_for(tmp_path, **kwargs):
    attempt_dir = ab.build_attempt(tmp_path, **kwargs)
    return au.project_audit(attempt_dir)


class TestCompletedReport:
    def test_completed_run_reports_success_with_program_and_hop_budget(self, tmp_path):
        audit = _audit_for(tmp_path)
        report = rp.build_report(audit)
        assert report["status"] == "completed"
        assert report["status_known"] is True
        assert report["program"] == "robust@1"
        assert report["hops_used"] == 2
        assert report["hop_limit"] == 8
        assert report["next_action"] is None
        assert report["commits"] == ["1" * 40, "2" * 40]

    def test_text_render_contains_outcome_program_budget_commits_and_evidence(self, tmp_path):
        audit = _audit_for(tmp_path)
        text = rp.render_report_text(rp.build_report(audit))
        assert "outcome" in text and "completed" in text
        assert "robust@1" in text
        assert "2 of 8 hops" in text
        assert "1" * 40 in text
        assert "evidence" in text and "task-check" in text
        assert "findings    none open" in text
        assert "not done    nothing was pushed" in text

    def test_text_render_names_each_gate_of_an_ordered_sequence(self, tmp_path):
        """O7: `wfc report` shows which command passed, failed, or never ran."""

        hops = [ab.HopSpec(
            hop_id="H001", sequence=1,
            observations=(
                ab.ObservationSpec(command_name="lint", status="fail", exit_code=1, argv_digest="d" * 64),
            ),
            required_evidence=(("lint", "d" * 64), ("task-check", "a" * 64)),
        )]
        text = rp.render_report_text(rp.build_report(_audit_for(tmp_path, hops=hops, hop_used=1)))
        assert "evidence    lint  fail  exit 1  (H001)" in text
        assert "evidence    task-check  not_executed  (H001)" in text

    def test_json_render_carries_the_same_content_as_the_dict(self, tmp_path):
        audit = _audit_for(tmp_path)
        report = rp.build_report(audit)
        assert json.loads(rp.render_report_json(report)) == report


class TestFindingBearingReport:
    def test_open_blocking_findings_are_listed_by_identifier(self, tmp_path):
        findings = [
            ab.FindingSpec(finding_id="F001", state="open", blocking=True),
            ab.FindingSpec(finding_id="F002", state="open", blocking=False),
            ab.FindingSpec(finding_id="F003", state="resolved", blocking=True),
        ]
        audit = _audit_for(tmp_path, findings=findings)
        report = rp.build_report(audit)
        assert report["findings_open_blocking"] == ["F001"]
        text = rp.render_report_text(report)
        assert "F001" in text
        assert "F002" not in text
        assert "F003" not in text


class TestStopStatusesNeverReportedAsSuccess:
    @pytest.mark.parametrize("status,stop_reason", [
        ("awaiting_human", "human_question_pending"),
        ("awaiting_human_budget", "hop_budget_exhausted"),
        ("reconcile_required", "convergence_conflict"),
        ("stopped", "max_hops_reached"),
    ])
    def test_stop_status_reports_status_stop_reason_and_the_fixed_next_choice_line(self, tmp_path, status, stop_reason):
        # An "awaiting_human" Attempt with a recorded human question is the
        # shape the fixed table's text actually describes (WI-WFC-RECOVERY-
        # ROUTING-001); the no-question shape has its own dedicated test
        # below, since promising to "answer the open question" when none
        # exists is exactly the incident this WorkItem fixes.
        extra = {"human_question": "Which branch should be authoritative?"} if status == "awaiting_human" else {}
        audit = _audit_for(tmp_path, status=status, stop_reason=stop_reason, **extra)
        report = rp.build_report(audit)
        assert report["status"] == status
        assert report["status"] != "completed"
        assert report["stop_reason"] == stop_reason
        assert report["next_action"] == rp._NEXT_HUMAN_CHOICE[status]
        text = rp.render_report_text(report)
        assert status in text
        assert stop_reason in text
        assert "completed" not in text.split("\n")[2]  # the outcome line itself

    def test_interruption_reconcile_names_the_resume_path_that_exists(self, tmp_path):
        """O10B: a `reconcile_required` Run reconciled after a post-dispatch
        interruption has a real recovery path, so the generic "reconcile the
        Run's conflicting state" line is replaced by one naming
        `wfc resume --preview`. The audit's own closed-enum
        ``reconcile_reason`` is the only trigger."""

        audit = _audit_for(
            tmp_path, status="reconcile_required",
            stop_reason="reconcile_requires_explicit_resume",
        )
        audit["run"]["reconcile_reason"] = "interruption"
        report = rp.build_report(audit)
        assert report["next_action"] != rp._NEXT_HUMAN_CHOICE["reconcile_required"]
        assert "wfc resume --preview" in report["next_action"]
        assert "already charged and is never replayed" in report["next_action"]

    @pytest.mark.parametrize("reason", [None, "prerequisite_return", "mechanical_recoverable"])
    def test_every_other_reconcile_reason_keeps_the_generic_fail_closed_line(self, tmp_path, reason):
        audit = _audit_for(
            tmp_path, status="reconcile_required", stop_reason="convergence_conflict",
        )
        audit["run"]["reconcile_reason"] = reason
        report = rp.build_report(audit)
        assert report["next_action"] == rp._NEXT_HUMAN_CHOICE["reconcile_required"]

    def test_awaiting_human_without_a_recorded_question_never_promises_one(self, tmp_path):
        """A mechanical (not semantic) awaiting_human stop names only a real path."""

        audit = _audit_for(
            tmp_path, status="awaiting_human",
            stop_reason="mechanical_preemption:required durable artifact has no CommitIntent",
        )
        report = rp.build_report(audit)
        assert report["next_action"] != rp._NEXT_HUMAN_CHOICE["awaiting_human"]
        assert "answer the open question" not in report["next_action"]
        assert "wfc resume" in report["next_action"]

    def test_awaiting_human_without_a_recorded_question_and_not_mechanical_promises_neither_a_question_nor_a_recovery(self, tmp_path):
        """A question-less awaiting_human stop that is NOT a recoverable mechanical
        one (e.g. an open blocking Finding) must not promise `wfc resume` either --
        its own eligibility check requires the `mechanical_preemption:` prefix, so
        for this shape it silently no-ops rather than recovering or refusing by
        name. Naming it here would repeat the incident under a different trigger."""

        audit = _audit_for(
            tmp_path, status="awaiting_human",
            stop_reason="completion_blocked_by_open_blocking_findings",
        )
        report = rp.build_report(audit)
        assert report["next_action"] != rp._NEXT_HUMAN_CHOICE["awaiting_human"]
        assert "answer the open question" not in report["next_action"]
        assert "wfc resume" not in report["next_action"]

    def test_reconcile_required_from_a_mechanical_stop_names_wfc_resume_not_manual_reconciliation(self, tmp_path):
        """A recoverable mechanical stop classified reconcile_required (Part A) is given
        the same honest `wfc resume` text as the awaiting_human shape, not the fixed
        table's "a human must reconcile the Run's conflicting state" line, which asserts
        a conflicting state the recovery predicate guarantees is absent."""

        audit = _audit_for(
            tmp_path, status="reconcile_required",
            stop_reason="mechanical_preemption:required durable artifact has no CommitIntent",
        )
        report = rp.build_report(audit)
        assert report["next_action"] != rp._NEXT_HUMAN_CHOICE["reconcile_required"]
        assert "reconcile the Run's conflicting state" not in report["next_action"]
        assert "wfc resume" in report["next_action"]

    # -- B5-C3: an ineligible mechanical stop names the fact, not `wfc resume` --

    def test_the_recoverable_anomaly_set_is_the_reducers_own_and_not_a_copy(self):
        """A text added to the reducer's set reaches the report without an edit
        here only if the report holds that very object."""

        assert rp.RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES is reducer.RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES

    @pytest.mark.parametrize("status", ["awaiting_human", "reconcile_required"])
    @pytest.mark.parametrize("anomaly", sorted(reducer.RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES))
    def test_every_recoverable_anomaly_keeps_the_resume_text_unchanged(self, tmp_path, status, anomaly):
        audit = _audit_for(tmp_path, status=status, stop_reason=f"mechanical_preemption:{anomaly}")
        assert rp.build_report(audit)["next_action"] == rp._MECHANICAL_RECOVERY_NEXT_ACTION

    def test_the_resume_text_for_a_recoverable_anomaly_is_the_text_it_always_was(self):
        assert rp._MECHANICAL_RECOVERY_NEXT_ACTION == (
            "a human must inspect the recorded mechanical stop facts; "
            "run `wfc resume`, which recovers it automatically if it is "
            "eligible, or refuses with a named reason if it is not"
        )

    @pytest.mark.parametrize("status", ["awaiting_human", "reconcile_required"])
    def test_an_anomaly_outside_the_recoverable_class_is_named_as_ineligible(self, tmp_path, status):
        stop_reason = "mechanical_preemption:trusted_commit:commit intent path has no worktree mutation: docs/kurs"
        audit = _audit_for(tmp_path, status=status, stop_reason=stop_reason)
        report = rp.build_report(audit)
        assert report["next_action"] == rp._INELIGIBLE_MECHANICAL_NEXT_ACTION
        assert report["next_action"] != rp._MECHANICAL_RECOVERY_NEXT_ACTION
        assert "does not recover it and refuses it by name" in report["next_action"]
        assert "answer the open question" not in report["next_action"]
        assert report["stop_reason"] == stop_reason
        assert report["next_action"] in rp.render_report_text(report)

    @pytest.mark.parametrize("status", ["awaiting_human", "reconcile_required"])
    @pytest.mark.parametrize("member", sorted(reducer.RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES))
    def test_a_concatenation_with_a_recoverable_clause_is_not_a_member(self, tmp_path, status, member):
        """The whole text decides, as in `reducer._is_recoverable_mechanical_repository_anomaly`:
        one recoverable clause among others is not a recoverable anomaly."""

        audit = _audit_for(tmp_path, status=status, stop_reason=f"mechanical_preemption:dirty tracked state; {member}")
        assert rp.build_report(audit)["next_action"] == rp._INELIGIBLE_MECHANICAL_NEXT_ACTION

    @pytest.mark.parametrize("anomaly", [
        *sorted(reducer.RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES),
        f"dirty tracked state; {next(iter(sorted(reducer.RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES)))}",
        "trusted_commit:commit intent path has no worktree mutation: docs/kurs",
        "WFC-GIT-08 commit subject lacks WorkItem/Hop identity: oops",
        "evidence command timed out",
        "human_authority",
    ])
    def test_the_report_and_the_eligibility_predicate_agree_about_the_anomaly_text(self, tmp_path, anomaly):
        """For a Run with no other blocker, the reducer's own predicate names the
        anomaly eligible exactly when the report keeps the `wfc resume` text."""

        workflow = tests_support.profile({
            "review": tests_support.phase(
                {"accept": tests_support.route("complete")},
                role="independent_reviewer", review="gate",
            ),
        })
        run, hop_id = tests_support.charge_hop(tests_support.run_for(workflow))
        stopped = reducer.reduce_result(
            run, tests_support.result("accept"), workflow, hop_id=hop_id,
            facts=MechanicalFacts(repository_anomaly=anomaly),
        ).run
        eligible, _ = reducer.diagnose_mechanical_recovery_eligibility(stopped)
        audit = _audit_for(tmp_path, status=stopped.status.value, stop_reason=stopped.stop_reason)
        expected = rp._MECHANICAL_RECOVERY_NEXT_ACTION if eligible is not None else rp._INELIGIBLE_MECHANICAL_NEXT_ACTION
        assert rp.build_report(audit)["next_action"] == expected
        assert (eligible is not None) == (anomaly in reducer.RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES)

    @pytest.mark.parametrize("stop_reason", [
        "completion_blocked_by_open_blocking_findings",
        "convergence_conflict",
        "reconcile_requires_explicit_resume",
        "",
    ])
    def test_a_stop_without_the_mechanical_prefix_never_gets_the_ineligible_text(self, tmp_path, stop_reason):
        for status in ("awaiting_human", "reconcile_required"):
            audit = _audit_for(tmp_path / status, status=status, stop_reason=stop_reason)
            assert rp.build_report(audit)["next_action"] != rp._INELIGIBLE_MECHANICAL_NEXT_ACTION

    def test_a_mechanical_stop_with_an_open_question_keeps_the_fixed_table_line(self, tmp_path):
        """The branch is the question-less and reconcile shapes only: a recorded
        question keeps the answer-the-question line, whatever the anomaly text."""

        audit = _audit_for(
            tmp_path, status="awaiting_human",
            stop_reason="mechanical_preemption:human_authority:scope",
            human_question="Which scope is authorized?",
        )
        assert rp.build_report(audit)["next_action"] == rp._NEXT_HUMAN_CHOICE["awaiting_human"]

    def test_reconcile_required_from_a_non_mechanical_stop_keeps_the_fixed_reconciliation_text(self, tmp_path):
        """An ordinary convergence conflict (not a recoverable mechanical stop) is
        unaffected: `wfc resume` does not apply to it, so the fixed table's text stands."""

        audit = _audit_for(
            tmp_path, status="reconcile_required", stop_reason="convergence_conflict",
        )
        report = rp.build_report(audit)
        assert report["next_action"] == rp._NEXT_HUMAN_CHOICE["reconcile_required"]

    @pytest.mark.parametrize("classification", ["interrupted", "uncertain_launch"])
    def test_lifecycle_supplied_classification_drives_the_report_status(self, tmp_path, classification):
        attempt_dir = ab.build_attempt(tmp_path)
        audit = au.project_audit(attempt_dir, lifecycle={"classification": classification})
        report = rp.build_report(audit)
        assert report["status"] == classification
        assert report["status"] != "completed"
        assert report["next_action"] == rp._NEXT_HUMAN_CHOICE[classification]

    def test_unknown_status_is_reported_as_unknown_never_as_success(self, tmp_path):
        audit = _audit_for(tmp_path)
        audit = dict(audit)
        audit["run"] = dict(audit["run"])
        audit["run"]["status"] = "some_future_status_this_report_has_never_seen"
        report = rp.build_report(audit)
        assert report["status"] == "unknown"
        assert report["status_known"] is False
        assert report["next_action"] == rp._UNKNOWN_NEXT_ACTION
        text = rp.render_report_text(report)
        assert "unknown" in text
        assert "not reported as success" in text


class TestUsageReport:
    """WI-WFC-TOKEN-USAGE-S1-001: ``wfc report`` surfaces the Run's usage
    honestly -- totals with their lower-bound marker, per-role lines and
    coverage -- and the no-usage wording/behavior is unchanged."""

    def test_no_usage_recorded_keeps_prior_wording_and_adds_no_usage_section(self, tmp_path):
        audit = _audit_for(tmp_path)
        report = rp.build_report(audit)
        assert report["usage"] is None
        text = rp.render_report_text(report)
        assert not any(line.startswith("usage ") for line in text.splitlines())
        assert "not done    nothing was pushed" in text
        assert "usage_not_reported" in text

    def test_a_persisted_but_wholly_unreported_record_keeps_prior_wording(self, tmp_path):
        """A persisted record exists (e.g. a provider that printed nothing),
        but its own coverage is "none": nothing was actually reported, so the
        report's wording and behavior stay exactly as before this change."""
        hops = [
            ab.HopSpec(
                hop_id="H001", sequence=1, role="worker",
                usage=ab.usage_record(coverage="none", input_tokens=None, output_tokens=None),
            ),
        ]
        audit = _audit_for(tmp_path, hops=hops, hop_used=1)
        report = rp.build_report(audit)
        assert report["usage"] is None
        text = rp.render_report_text(report)
        assert not any(line.startswith("usage ") for line in text.splitlines())
        assert "usage_not_reported" in text

    def test_a_recorded_usage_section_is_carried_into_the_report(self, tmp_path):
        hops = [
            ab.HopSpec(hop_id="H001", sequence=1, role="worker",
                       usage=ab.usage_record(role="worker", input_tokens=2, output_tokens=4)),
        ]
        audit = _audit_for(tmp_path, hops=hops, hop_used=1)
        report = rp.build_report(audit)
        assert report["usage"]["totals"]["input_tokens"] == {"value": 2, "lower_bound": False}
        assert report["usage"]["coverage_counts"] == {"complete": 1, "partial": 0, "none": 0}
        text = rp.render_report_text(report)
        assert "usage       coverage complete=1 partial=0 none=0" in text
        assert "usage total input=2 output=4" in text
        assert "usage role  worker  input=2 output=4" in text

    def test_a_partial_total_carries_the_lower_bound_marker_in_text(self, tmp_path):
        hops = [
            ab.HopSpec(hop_id="H001", sequence=1, role="worker",
                       usage=ab.usage_record(role="worker", input_tokens=10, output_tokens=None)),
            ab.HopSpec(hop_id="H002", sequence=2, role="worker",
                       usage=ab.usage_record(role="worker", input_tokens=None, output_tokens=7)),
        ]
        audit = _audit_for(tmp_path, hops=hops, hop_used=2)
        report = rp.build_report(audit)
        text = rp.render_report_text(report)
        assert "input=10+" in text
        assert "output=7+" in text

    def test_json_render_carries_the_usage_section(self, tmp_path):
        hops = [ab.HopSpec(hop_id="H001", sequence=1, role="worker", usage=ab.usage_record())]
        audit = _audit_for(tmp_path, hops=hops, hop_used=1)
        report = rp.build_report(audit)
        assert json.loads(rp.render_report_json(report)) == report


class TestReportInterpretsOnlyPersistedFacts:
    def test_no_archive_reference_without_one_supplied(self, tmp_path):
        audit = _audit_for(tmp_path)
        report = rp.build_report(audit)
        assert report["archive_ref"] is None
        assert "archive" not in rp.render_report_text(report)

    def test_archive_reference_appears_only_when_supplied(self, tmp_path):
        audit = _audit_for(tmp_path)
        report = rp.build_report(audit, archive_ref="evidence @ deadbeef archive/x/audit.json")
        assert report["archive_ref"] == "evidence @ deadbeef archive/x/audit.json"
        assert "archive" in rp.render_report_text(report)

    def test_limits_are_surfaced_as_an_explicit_not_done_line(self, tmp_path):
        attempt_dir = ab.build_attempt(tmp_path, include_execution_evidence=False)
        audit = au.project_audit(attempt_dir)
        report = rp.build_report(audit)
        assert any("trusted_evidence_not_recorded" in item for item in report["not_done"])


class TestEvidenceDiagnosticContextReport:
    """HED slice 1, D-HED-4 part 3: the stop the engine records when the bounded
    untrusted evidence output of the last failed gate does not fit the next
    Hop's prompt context budget. `wfc report` names what recovery applies --
    and does not render the projected block (the opt-in report projection is a
    later slice, D-HED-8)."""

    STOP = {
        "status": "awaiting_human",
        "stop_reason": reducer.EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON,
        "human_question": reducer.EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_QUESTION + " Observed: fixture.",
    }

    def _report(self, tmp_path, **overrides):
        return rp.build_report(au.project_audit(ab.build_attempt(tmp_path, **{**self.STOP, **overrides})))

    def test_the_next_action_says_what_resume_does_and_what_it_cannot_reach(self, tmp_path):
        report = self._report(tmp_path)
        assert report["status"] == "awaiting_human"
        assert report["stop_reason"] == "evidence_diagnostic_context_does_not_fit"
        action = report["next_action"]
        assert action == rp._EVIDENCE_DIAGNOSTIC_CONTEXT_NEXT_ACTION
        assert action != rp._NEXT_HUMAN_CHOICE["awaiting_human"], "not the generic 'answer the question'"
        assert "no Hop was dispatched, charged or replayed and no provider was called" in action
        assert action.index("`wfc resume --preview`") < action.index("`wfc resume`,")
        assert "evaluate the same fit check again" in action
        assert "stops again with this same reason" in action
        # What resume refuses is said, so that no recovery of an unreachable cause is promised.
        assert "refuses a changed Commission, HEAD or worktree" in action
        assert "successor Run" in action
        assert "next        " + action in rp.render_report_text(report)

    def test_only_this_stop_reason_gets_this_next_action(self, tmp_path):
        other = rp.build_report(au.project_audit(ab.build_attempt(
            tmp_path, status="awaiting_human", stop_reason="fixture-stop-reason",
            human_question="Please decide.",
        )))
        assert other["next_action"] == rp._NEXT_HUMAN_CHOICE["awaiting_human"]
        assert "evidence_diagnostic" not in rp.render_report_text(other)
        # The stop reason with another status is not this stop.
        reported = self._report(tmp_path / "other-status", status="stopped", human_question=None)
        assert reported["next_action"] != rp._EVIDENCE_DIAGNOSTIC_CONTEXT_NEXT_ACTION

    def test_the_report_neither_renders_nor_carries_the_projected_block(self, tmp_path):
        report = self._report(tmp_path)
        rendered = rp.render_report_text(report) + rp.render_report_json(report)
        for needle in (
            "untrusted_evidence_diagnostic", "BEGIN-UNTRUSTED-OUTPUT", "END-UNTRUSTED-OUTPUT",
            "trust_class=untrusted_command_output", "instruction_authority",
        ):
            assert needle not in rendered, needle
        assert "stop reason evidence_diagnostic_context_does_not_fit" in rp.render_report_text(report)

    def test_the_text_never_names_a_resume_line_that_does_not_apply(self, tmp_path):
        """The generic line for a stop with no recovery names `wfc resume` as a
        no-op; this stop's resume is real, so the line is the specific one and
        the no-recovery wording is absent."""

        text = rp.render_report_text(self._report(tmp_path))
        assert rp._NO_RECOVERY_NEXT_ACTION not in text
        assert rp._INELIGIBLE_MECHANICAL_NEXT_ACTION not in text
        assert text.count("`wfc resume`") >= 1 and "no automated recovery exists" not in text


class TestDispatchHoldReport:
    """FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, P2 (AC-P2-1): `wfc report` names the
    hold, its operator-supplied reason and when it was observed. The reason is
    read from the archived raw record, never from the audit."""

    @staticmethod
    def _held(tmp_path, **hold):
        attempt_dir = ab.build_attempt(tmp_path, **HOLD_STOP)
        place_archived_hold(attempt_dir, **hold)
        return attempt_dir

    def test_the_report_names_the_hold_its_reason_and_when_it_was_observed(self, tmp_path):
        attempt_dir = self._held(tmp_path)
        report = rp.build_report(
            au.project_audit(attempt_dir), hold_record=au.read_archived_dispatch_hold(attempt_dir),
        )
        assert report["dispatch_hold"] == {
            "state": "held", "refusal": None, "requested_at": HOLD_REQUESTED_AT,
            "observed_before_hop": 3, "reason_class": "operator_supplied",
            "reason": HOLD_REASON, "reason_source": "archived hold record",
        }
        text = rp.render_report_text(report)
        assert (
            f"hold        held  requested {HOLD_REQUESTED_AT}  observed at the boundary before "
            "Hop 3; nothing was dispatched and no Hop was charged"
        ) in text
        assert f"hold reason {HOLD_REASON}  (operator-supplied text, never an authority)" in text
        assert "stop reason dispatch_hold_requested" in text

    def test_without_the_raw_record_the_report_says_the_audit_does_not_carry_the_reason(self, tmp_path):
        report = rp.build_report(au.project_audit(self._held(tmp_path)))
        assert report["dispatch_hold"]["reason"] is None
        assert report["dispatch_hold"]["reason_source"] == "not carried by the audit"
        text = rp.render_report_text(report)
        assert "hold reason not carried by the audit" in text
        assert HOLD_REASON not in text and HOLD_REASON not in json.dumps(report)
        assert f"requested {HOLD_REQUESTED_AT}" in text and "before Hop 3" in text

    def test_the_next_action_names_the_two_explicit_acts_and_not_a_question_or_a_failure(self, tmp_path):
        report = rp.build_report(au.project_audit(self._held(tmp_path)))
        assert report["status"] == "awaiting_human"
        action = report["next_action"]
        assert action == rp._HOLD_NEXT_ACTION
        assert action.index("`wfc hold --release`") < action.index("`wfc resume`")
        assert "nothing went wrong" in action
        assert action != rp._NEXT_HUMAN_CHOICE["awaiting_human"]
        assert "next        " + action in rp.render_report_text(report)

    def test_only_the_hold_stop_reason_gets_the_hold_next_action(self, tmp_path):
        other = ab.build_attempt(
            tmp_path, status="awaiting_human", stop_reason="fixture-stop-reason",
            human_question="Please decide.",
        )
        report = rp.build_report(au.project_audit(other))
        assert report["next_action"] == rp._NEXT_HUMAN_CHOICE["awaiting_human"]
        assert "dispatch_hold" not in report
        assert "hold" not in rp.render_report_text(report).replace("holds", "")

    def test_a_run_with_no_hold_record_keeps_its_exact_report_keys(self, tmp_path):
        report = rp.build_report(_audit_for(tmp_path))
        assert "dispatch_hold" not in report

    def test_a_hold_not_yet_observed_is_shown_as_recorded(self, tmp_path):
        attempt_dir = ab.build_attempt(tmp_path, status="awaiting_human", stop_reason="fixture-stop")
        place_archived_hold(attempt_dir)
        text = rp.render_report_text(rp.build_report(
            au.project_audit(attempt_dir), hold_record=au.read_archived_dispatch_hold(attempt_dir),
        ))
        assert f"hold        recorded  requested {HOLD_REQUESTED_AT}  not yet observed by the engine" in text
        assert f"hold reason {HOLD_REASON}" in text

    @pytest.mark.parametrize(
        ("hold", "name"),
        [
            ({"raw": "{"}, "dispatch_hold_malformed"),
            ({"run_id": "RUN-someone-else", "reason": "the other Run's private reason"},
             "dispatch_hold_foreign_run"),
        ],
    )
    def test_a_hold_record_that_cannot_be_trusted_is_named_and_its_text_is_never_shown(
        self, tmp_path, hold, name,
    ):
        attempt_dir = self._held(tmp_path, **hold)
        report = rp.build_report(
            au.project_audit(attempt_dir), hold_record=au.read_archived_dispatch_hold(attempt_dir),
        )
        assert report["dispatch_hold"]["state"] == "refused"
        assert report["dispatch_hold"]["refusal"] == name
        assert report["dispatch_hold"]["reason"] is None
        text = rp.render_report_text(report)
        assert f"hold        refused ({name}):" in text
        assert "hold reason" not in text
        assert "private reason" not in text and "someone-else" not in text
        assert report["next_action"] == rp._HOLD_NEXT_ACTION

    def test_a_raw_record_that_is_not_the_one_the_audit_describes_gives_no_reason(self, tmp_path):
        attempt_dir = self._held(tmp_path)
        audit = au.project_audit(attempt_dir)
        # The same Run but another instant (a stray or stale sibling file) ...
        stale = au.read_archived_dispatch_hold(self._held(tmp_path / "other", requested_at="2027-05-05T05:05:05Z"))
        assert rp.build_report(audit, hold_record=stale)["dispatch_hold"]["reason"] is None
        # ... and a record of another Run.
        foreign = au.read_archived_dispatch_hold(
            self._held(tmp_path / "third", run_id="RUN-someone-else", reason="foreign text"),
        )
        assert rp.build_report(audit, hold_record=foreign)["dispatch_hold"]["reason"] is None

    def test_a_forged_audit_cannot_put_unrecognized_vocabulary_into_the_report(self, tmp_path):
        audit = json.loads(json.dumps(au.project_audit(self._held(tmp_path))))
        audit["dispatch_hold"].update({
            "requested_at": "not a time", "observed_before_hop": True, "reason_class": "something else",
        })
        assert rp.build_report(audit)["dispatch_hold"] == {
            "state": "held", "refusal": None, "requested_at": None, "observed_before_hop": None,
            "reason_class": None, "reason": None, "reason_source": "not carried by the audit",
        }
        audit["dispatch_hold"]["state"] = "something else"
        assert "dispatch_hold" not in rp.build_report(audit)

    def test_the_cli_reads_the_reason_from_an_attempt_directory_and_from_the_audit_beside_its_manifest(
        self, tmp_path, capsys,
    ):
        attempt_dir = self._held(tmp_path)
        assert cli_main(["report", str(attempt_dir)]) == 0
        from_directory = capsys.readouterr().out
        assert HOLD_REASON in from_directory and "before Hop 3" in from_directory

        written = au.write_audit(attempt_dir)
        assert HOLD_REASON not in written.read_text(encoding="utf-8")
        assert cli_main(["report", str(written)]) == 0
        from_audit = capsys.readouterr().out
        assert HOLD_REASON in from_audit

        assert cli_main(["report", str(written), "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["dispatch_hold"]["reason"] == HOLD_REASON
        assert payload["dispatch_hold"]["reason_source"] == "archived hold record"

    def test_the_cli_says_the_reason_is_not_carried_when_only_a_bare_audit_json_is_given(
        self, tmp_path, capsys,
    ):
        attempt_dir = self._held(tmp_path)
        written = au.write_audit(attempt_dir)
        bare = tmp_path / "elsewhere" / "audit.json"
        bare.parent.mkdir()
        bare.write_bytes(written.read_bytes())
        assert cli_main(["report", str(bare)]) == 0
        out = capsys.readouterr().out
        assert HOLD_REASON not in out
        assert "hold reason not carried by the audit" in out
        assert f"requested {HOLD_REQUESTED_AT}" in out

    def test_reporting_writes_nothing(self, tmp_path, capsys):
        attempt_dir = self._held(tmp_path)
        before = {path: path.read_bytes() for path in attempt_dir.rglob("*") if path.is_file()}
        assert cli_main(["report", str(attempt_dir)]) == 0
        assert {path: path.read_bytes() for path in attempt_dir.rglob("*") if path.is_file()} == before


class TestCliDispatchAndExitCodes:
    def test_report_reads_an_attempt_directory_directly(self, tmp_path, capsys):
        attempt_dir = ab.build_attempt(tmp_path)
        code = cli_main(["report", str(attempt_dir)])
        assert code == 0
        out = capsys.readouterr().out
        assert "WFC RUN" in out

    def test_report_reads_an_already_written_audit_json(self, tmp_path, capsys):
        attempt_dir = ab.build_attempt(tmp_path)
        au.write_audit(attempt_dir)
        code = cli_main(["report", str(attempt_dir / "audit.json")])
        assert code == 0
        out = capsys.readouterr().out
        assert "WFC RUN" in out

    def test_report_json_flag_emits_parseable_json(self, tmp_path, capsys):
        attempt_dir = ab.build_attempt(tmp_path)
        code = cli_main(["report", str(attempt_dir), "--json"])
        assert code == 0
        out = capsys.readouterr().out
        payload = json.loads(out)
        assert payload["schema"] == "wfc.report/1"

    def test_report_on_a_non_attempt_path_exits_2(self, tmp_path, capsys):
        missing = tmp_path / "not-an-attempt"
        code = cli_main(["report", str(missing)])
        assert code == 2

    def test_audit_then_report_round_trip_through_the_cli(self, tmp_path, capsys):
        attempt_dir = ab.build_attempt(tmp_path)
        assert cli_main(["audit", str(attempt_dir)]) == 0
        capsys.readouterr()
        assert cli_main(["report", str(attempt_dir)]) == 0
        out = capsys.readouterr().out
        assert "completed" in out

    def test_existing_dispatch_is_unchanged(self, tmp_path, capsys):
        code = cli_main(["--version", "--json"])
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert "version" in payload
