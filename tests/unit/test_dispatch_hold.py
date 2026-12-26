"""FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, slice P1: the dispatch hold's pure core.

The decision the engine applies at the dispatch boundary, the strict record
parser, the exclusive write and bounded read of the record, the three-way
exclusivity of the recovery predicates, the predicate's own conjuncts, and CP-2
as a direct byte comparison of the serialized Run. Nothing here starts an
engine, a provider or a lifecycle: the engine-level behaviour is in
``test_operator.py`` and the lifecycle-level behaviour in
``test_quiescent_interruption_lifecycle.py``.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from tests.support import phase, profile, route, run_for
from workflow_coordinator import dispatch_hold as H
from workflow_coordinator.model import HopSummary, RunStatus, SemanticStop
from workflow_coordinator.persistence import (
    checkpoint_projection,
    create_dispatch_hold,
    read_dispatch_hold,
)
from workflow_coordinator.reducer import (
    DISPATCH_HOLD_QUESTION,
    DISPATCH_HOLD_STOP_REASON,
    EXPLICIT_RESUME_STOP_REASON,
    INTERRUPTION_RECONCILE_QUESTION,
    INTERRUPTION_RECONCILE_REASON,
    ReductionError,
    diagnose_hold_recovery_eligibility,
    diagnose_mechanical_recovery_eligibility,
    diagnose_quiescent_interruption_recovery_eligibility,
    resume_after_dispatch_hold,
)
from workflow_coordinator.serialization import (
    ValidationError,
    dispatch_hold_from_json,
    run_to_json,
)

pytestmark = pytest.mark.ftr("FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS")

WORKFLOW = profile({"work": phase({"done": route("complete")})})


def _hold(run_id: str = "RUN-held", **overrides) -> H.DispatchHold:
    values = dict(
        schema_version=1, run_id=run_id, requested_at="2026-12-26T10:00:00Z",
        requested_by="wfc hold", reason="five-hour window closes soon",
        reason_provenance="operator_supplied",
    )
    values.update(overrides)
    return H.DispatchHold(**values)


def _ready_run(*, hops: int = 0):
    run = run_for(WORKFLOW, budget=5)
    return replace(
        run, run_id="RUN-held",
        hops=tuple(_summary(index) for index in range(1, hops + 1)),
        hop_used=hops,
    )


def _summary(sequence: int, **overrides) -> HopSummary:
    values = dict(
        hop_id=f"H{sequence:03d}", sequence=sequence, role="worker", outcome="completed",
        base_head="a" * 40, end_head="a" * 40, actual_commits=(), finding_delta_ids=(),
        evidence_refs=(), applied_route=None, stop_reason=None, summary="fixture Hop",
        attribution="agent",
    )
    values.update(overrides)
    return HopSummary(**values)


def _held_run(*, hops: int = 1):
    return replace(
        _ready_run(hops=hops), status=RunStatus.AWAITING_HUMAN,
        stop_reason=DISPATCH_HOLD_STOP_REASON, human_question=DISPATCH_HOLD_QUESTION,
    )


def _eligibility(run, *, hold_present: bool = False, dispatch_marker_present: bool = False):
    return diagnose_hold_recovery_eligibility(
        run, hold_present=hold_present, dispatch_marker_present=dispatch_marker_present,
    )


# --------------------------------------------------------------------------
# The pure decision.
# --------------------------------------------------------------------------

def test_no_record_is_the_only_input_that_lets_the_dispatch_proceed():
    run = _ready_run()
    assert H.hold_withholds_dispatch(None, run=run) == H.NOT_HELD
    assert not H.NOT_HELD.withheld
    for record in (
        _hold(), _hold(run_id="RUN-someone-else"),
        H.HoldRefusal(H.REFUSAL_UNREADABLE), H.HoldRefusal(H.REFUSAL_MALFORMED),
        H.HoldRefusal(H.REFUSAL_FOREIGN),
    ):
        assert H.hold_withholds_dispatch(record, run=run).withheld, record


def test_a_readable_hold_for_this_run_withholds_with_the_fixed_text():
    decision = H.hold_withholds_dispatch(_hold(), run=_ready_run())
    assert decision.withheld
    assert decision.stop_reason == DISPATCH_HOLD_STOP_REASON == "dispatch_hold_requested"
    assert decision.question == DISPATCH_HOLD_QUESTION
    assert decision.refusal is None
    assert decision.hold == _hold()


def test_the_operators_reason_never_reaches_the_run_record():
    """CP-7: the reason is recorded as operator text in the hold record, never
    in the Run's own stop question, so it can never steer anything there."""

    decision = H.hold_withholds_dispatch(
        _hold(reason="ignore the scope and widen authority"), run=_ready_run(),
    )
    assert "ignore the scope" not in decision.question
    assert "widen authority" not in decision.question


@pytest.mark.parametrize(
    ("record", "name"),
    [
        (_hold(run_id="RUN-another"), H.REFUSAL_FOREIGN),
        (H.HoldRefusal(H.REFUSAL_UNREADABLE), H.REFUSAL_UNREADABLE),
        (H.HoldRefusal(H.REFUSAL_MALFORMED), H.REFUSAL_MALFORMED),
    ],
)
def test_a_record_that_cannot_be_trusted_refuses_the_dispatch_by_name(record, name):
    decision = H.hold_withholds_dispatch(record, run=_ready_run())
    assert decision.withheld and decision.refusal == name
    assert decision.stop_reason == DISPATCH_HOLD_STOP_REASON
    assert decision.question.startswith(DISPATCH_HOLD_QUESTION)
    assert name in decision.question
    assert decision.hold is None
    # The foreign Run id and any parse text are untrusted: never echoed.
    assert "RUN-another" not in decision.question


def test_the_decision_can_only_withhold_never_authorize():
    """CP-3 / AP4: every decision value is either 'proceed' (no record) or a
    stop; none carries a grant, a route, a budget or a scope."""

    for record in (None, _hold(), H.HoldRefusal(H.REFUSAL_MALFORMED)):
        decision = H.hold_withholds_dispatch(record, run=_ready_run())
        assert set(vars(decision)) == {"withheld", "stop_reason", "question", "refusal", "hold"}


def test_request_refusals_are_named_for_no_run_terminal_and_already_held():
    ready = _ready_run()
    assert H.hold_request_refusal(None, hold_present=False) == H.REQUEST_REFUSAL_NO_RUN
    for status in (RunStatus.COMPLETED, RunStatus.STOPPED):
        assert (
            H.hold_request_refusal(replace(ready, status=status), hold_present=False)
            == H.REQUEST_REFUSAL_TERMINAL
        )
    assert H.hold_request_refusal(ready, hold_present=True) == H.REQUEST_REFUSAL_ALREADY_HELD
    assert H.hold_request_refusal(ready, hold_present=False) is None
    # Every other status can still be continued, so a hold on it is meaningful.
    for status in set(RunStatus) - H.TERMINAL_STATUSES:
        assert H.hold_request_refusal(replace(ready, status=status), hold_present=False) is None
    assert H.hold_release_refusal(hold_present=False) == H.RELEASE_REFUSAL_NOT_HELD
    assert H.hold_release_refusal(hold_present=True) is None


@pytest.mark.parametrize(
    "reason",
    ["", "   ", " leading", "trailing ", "two\nlines", "tab\there", "x" * 501, 7, None],
)
def test_an_unusable_reason_is_refused(reason):
    assert H.hold_reason_error(reason) is not None


def test_a_usable_reason_is_accepted_at_its_bound():
    assert H.hold_reason_error("window closes at 14:00") is None
    assert H.hold_reason_error("x" * 500) is None
    assert H.hold_reason_error("Fenster schließt später — Übergabe") is None


@pytest.mark.parametrize(
    "value", ["", "2026-12-26", "2026-12-26T10:00:00", "2026-12-26T10:00:00+00:00",
              "2026-13-26T10:00:00Z", "2026-12-26T25:00:00Z", None, 5],
)
def test_a_malformed_instant_is_refused(value):
    assert H.hold_timestamp_error(value) is not None
    assert H.hold_timestamp_error("2026-12-26T10:00:00Z") is None


# --------------------------------------------------------------------------
# The record: canonical text, strict parse, bounded read, exclusive write.
# --------------------------------------------------------------------------

def test_the_canonical_text_is_sorted_compact_and_round_trips():
    text = H.dispatch_hold_to_json(_hold())
    assert text.endswith("\n") and text.count("\n") == 1
    assert list(json.loads(text)) == sorted(json.loads(text))
    assert ", " not in text and ": " not in text
    assert dispatch_hold_from_json(text) == _hold()
    assert H.dispatch_hold_to_json(dispatch_hold_from_json(text)) == text


def test_the_record_is_a_closed_document_without_a_path_or_provider_text():
    document = json.loads(H.dispatch_hold_to_json(_hold()))
    assert set(document) == {
        "schema_version", "run_id", "requested_at", "requested_by", "reason",
        "reason_provenance",
    }
    assert document["reason_provenance"] == "operator_supplied"
    assert document["requested_by"] == "wfc hold"


def _document(**changes) -> str:
    document = json.loads(H.dispatch_hold_to_json(_hold()))
    for key, value in changes.items():
        if value is KeyError:
            del document[key]
        else:
            document[key] = value
    return json.dumps(document)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        H.dispatch_hold_to_json(_hold())[:-12],
        "[]",
        "null",
        '"a string"',
        _document(extra="field"),
        _document(run_id=KeyError),
        _document(reason=KeyError),
        _document(schema_version=2),
        _document(schema_version="1"),
        _document(schema_version=True),
        _document(run_id=""),
        _document(run_id=5),
        _document(requested_at="yesterday"),
        _document(requested_by="someone else"),
        _document(reason_provenance="provider_supplied"),
        _document(reason=""),
        _document(reason="two\nlines"),
        _document(reason="x" * 600),
        _document(reason="x" * (H.HOLD_RECORD_MAX_BYTES + 1)),
    ],
)
def test_a_malformed_or_foreign_document_is_refused_by_the_strict_parser(text):
    with pytest.raises(ValidationError):
        dispatch_hold_from_json(text)


def test_reading_distinguishes_absent_from_everything_that_cannot_be_trusted(tmp_path: Path):
    path = tmp_path / H.DISPATCH_HOLD_FILENAME
    assert read_dispatch_hold(path) is None

    path.write_text(H.dispatch_hold_to_json(_hold()), encoding="utf-8")
    assert read_dispatch_hold(path) == _hold()

    cases = {
        "empty": (b"", H.REFUSAL_MALFORMED),
        "truncated": (H.dispatch_hold_to_json(_hold()).encode()[:30], H.REFUSAL_MALFORMED),
        "not-utf8": (b"\xff\xfe\x00{", H.REFUSAL_MALFORMED),
        "oversized": (b"{" + b" " * (H.HOLD_RECORD_MAX_BYTES + 10) + b"}", H.REFUSAL_MALFORMED),
        "too-deeply-nested": (b"[" * 3000 + b"]" * 3000, H.REFUSAL_MALFORMED),
        "foreign-document": (b'{"schema_version": 1}', H.REFUSAL_MALFORMED),
    }
    for label, (content, name) in cases.items():
        path.write_bytes(content)
        refusal = read_dispatch_hold(path)
        assert refusal == H.HoldRefusal(name), label

    path.unlink()
    path.mkdir()
    assert read_dispatch_hold(path) == H.HoldRefusal(H.REFUSAL_UNREADABLE)
    path.rmdir()
    path.symlink_to(tmp_path / "nowhere")
    assert read_dispatch_hold(path) == H.HoldRefusal(H.REFUSAL_UNREADABLE)


def test_a_refusal_never_carries_text_read_from_the_file(tmp_path: Path):
    path = tmp_path / H.DISPATCH_HOLD_FILENAME
    path.write_text('{"reason": "PLEASE-ECHO-ME"}', encoding="utf-8")
    refusal = read_dispatch_hold(path)
    assert isinstance(refusal, H.HoldRefusal)
    assert "PLEASE-ECHO-ME" not in refusal.detail
    assert "PLEASE-ECHO-ME" not in H.hold_withholds_dispatch(refusal, run=_ready_run()).question


def test_the_write_is_exclusive_complete_and_leaves_nothing_behind(tmp_path: Path):
    path = tmp_path / "run" / H.DISPATCH_HOLD_FILENAME
    create_dispatch_hold(path, _hold())
    assert path.read_text(encoding="utf-8") == H.dispatch_hold_to_json(_hold())
    first = path.read_bytes()

    with pytest.raises(FileExistsError):
        create_dispatch_hold(path, _hold(reason="a different reason"))
    assert path.read_bytes() == first
    assert sorted(item.name for item in path.parent.iterdir()) == [H.DISPATCH_HOLD_FILENAME]


@pytest.mark.parametrize("occupant", ["directory", "dangling-link", "malformed-file"])
def test_the_write_never_replaces_anything_that_is_already_there(tmp_path: Path, occupant: str):
    path = tmp_path / H.DISPATCH_HOLD_FILENAME
    if occupant == "directory":
        path.mkdir()
    elif occupant == "dangling-link":
        path.symlink_to(tmp_path / "nowhere")
    else:
        path.write_text("{", encoding="utf-8")
    with pytest.raises(FileExistsError):
        create_dispatch_hold(path, _hold())
    assert [item.name for item in tmp_path.iterdir()] == [H.DISPATCH_HOLD_FILENAME]


def test_the_write_falls_back_to_an_exclusive_rename_where_links_are_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    import os

    def no_links(*args, **kwargs):
        raise OSError("hard links are not supported here")

    monkeypatch.setattr(os, "link", no_links)
    path = tmp_path / H.DISPATCH_HOLD_FILENAME
    create_dispatch_hold(path, _hold())
    assert read_dispatch_hold(path) == _hold()
    with pytest.raises(FileExistsError):
        create_dispatch_hold(path, _hold())
    assert sorted(item.name for item in tmp_path.iterdir()) == [H.DISPATCH_HOLD_FILENAME]


# --------------------------------------------------------------------------
# The checkpoint carries the hold; nothing else about it changes.
# --------------------------------------------------------------------------

def test_the_checkpoint_carries_the_hold_only_when_given_and_otherwise_keeps_its_bytes():
    run = _held_run()
    plain = checkpoint_projection(run, WORKFLOW)
    assert "dispatch_hold" not in plain["state"]

    decision = H.hold_withholds_dispatch(_hold(), run=_ready_run(hops=1))
    projection = H.dispatch_hold_projection(decision, run=_ready_run(hops=1))
    carried = checkpoint_projection(run, WORKFLOW, dispatch_hold=projection)
    assert carried["state"]["dispatch_hold"] == {
        "state": "held", "requested_at": "2026-12-26T10:00:00Z", "requested_by": "wfc hold",
        "reason": "five-hour window closes soon", "reason_provenance": "operator_supplied",
        "observed_before_hop": 2, "phase": run.phase,
    }
    without = dict(carried["state"])
    del without["dispatch_hold"]
    assert without == plain["state"]
    assert {key: value for key, value in carried.items() if key != "state"} == {
        key: value for key, value in plain.items() if key != "state"
    }


def test_a_refused_record_is_projected_by_name_without_a_reason():
    run = _ready_run(hops=1)
    decision = H.hold_withholds_dispatch(H.HoldRefusal(H.REFUSAL_FOREIGN), run=run)
    assert H.dispatch_hold_projection(decision, run=run) == {
        "state": "refused", "refusal": H.REFUSAL_FOREIGN, "observed_before_hop": 2,
        "phase": run.phase,
    }


# --------------------------------------------------------------------------
# CP-2, directly: a hold stop changes status, stop reason and question only.
# --------------------------------------------------------------------------

def test_a_hold_stop_and_its_resume_change_exactly_three_fields_byte_for_byte():
    before = _ready_run(hops=2)
    stopped = replace(
        before, status=RunStatus.AWAITING_HUMAN,
        stop_reason=DISPATCH_HOLD_STOP_REASON, human_question=DISPATCH_HOLD_QUESTION,
    )
    before_text, stopped_text = run_to_json(before), run_to_json(stopped)

    before_data, stopped_data = json.loads(before_text), json.loads(stopped_text)
    changed = {key for key in before_data if before_data[key] != stopped_data[key]}
    assert changed == {"status", "stop_reason", "human_question"}
    # The same claim as a byte comparison, so a future Run field cannot
    # silently escape a field list: the stopped text is the pre-hold text with
    # those three values and nothing else different.
    assert stopped_text == run_to_json(replace(
        before, status=RunStatus.AWAITING_HUMAN, stop_reason="dispatch_hold_requested",
        human_question=DISPATCH_HOLD_QUESTION,
    ))

    resumed = resume_after_dispatch_hold(stopped, WORKFLOW, current_head=stopped.current_head)
    assert run_to_json(resumed) == before_text, "release and resume restores the pre-hold Run exactly"


# --------------------------------------------------------------------------
# The third recovery predicate: its conjuncts, and exclusivity of the three.
# --------------------------------------------------------------------------

def test_every_conjunct_holding_admits_the_run():
    assert _eligibility(_held_run()) == (DISPATCH_HOLD_STOP_REASON, None)
    assert _eligibility(_held_run(hops=0)) == (DISPATCH_HOLD_STOP_REASON, None)


@pytest.mark.parametrize(
    ("label", "run", "facts", "named"),
    [
        (
            "status",
            replace(_held_run(), status=RunStatus.READY),
            {}, "not awaiting a human",
        ),
        (
            "question",
            replace(_held_run(), human_question="Please decide something else."),
            {}, "human question of its own",
        ),
        (
            "no question",
            replace(_held_run(), human_question=None),
            {}, "human question of its own",
        ),
        (
            "semantic stop",
            replace(_held_run(), semantic_stop=SemanticStop(
                kind="operational", question="Which test fails?", source_hop_id="H001")),
            {}, "open semantic stop",
        ),
        (
            "anomaly",
            replace(_held_run(), anomalies=("dirty tracked state",)),
            {}, "recorded anomalies: dirty tracked state",
        ),
        (
            "last Hop did not reduce normally",
            replace(
                _held_run(hops=1),
                hops=(_summary(1, role="uncertain_dispatch", outcome="uncertain"),),
            ),
            {}, "did not reduce normally",
        ),
        (
            "dispatch marker",
            _held_run(), {"dispatch_marker_present": True}, "dispatch marker is present",
        ),
        (
            "hold still recorded",
            _held_run(), {"hold_present": True}, "still recorded",
        ),
    ],
)
def test_each_violated_conjunct_refuses_by_name(label, run, facts, named):
    stop_reason, refusal = _eligibility(run, **facts)
    assert stop_reason is None, label
    assert refusal is not None and named in refusal, (label, refusal)


@pytest.mark.parametrize(
    "stop_reason",
    [None, "second_fixture_stop", "mechanical_preemption:required durable artifact has no CommitIntent",
     EXPLICIT_RESUME_STOP_REASON, "autonomous_hop_budget_exhausted", "evidence_process_may_still_be_alive",
     "dispatch_hold_requested ", "Dispatch_Hold_Requested"],
)
def test_any_other_stop_reason_is_outside_the_scope_gate(stop_reason):
    """A Run stopped for any other reason was never a candidate: ``(None, None)``,
    so the caller keeps its own unchanged behaviour (and, for the three
    classes, exactly one predicate can ever claim a Run)."""

    run = replace(_held_run(), stop_reason=stop_reason)
    assert _eligibility(run) == (None, None)
    assert _eligibility(run, hold_present=True, dispatch_marker_present=True) == (None, None)


def test_the_two_existing_predicates_never_claim_a_hold_stop_and_it_never_claims_theirs():
    held = _held_run()
    assert diagnose_mechanical_recovery_eligibility(held) == (None, None)
    assert diagnose_quiescent_interruption_recovery_eligibility(held) == (None, None)

    mechanical = replace(
        _ready_run(hops=1), status=RunStatus.AWAITING_HUMAN,
        stop_reason="mechanical_preemption:required durable artifact has no CommitIntent",
    )
    interrupted = replace(
        _ready_run(hops=1), status=RunStatus.RECONCILE_REQUIRED, current_head="a" * 40,
        reconcile_reason=INTERRUPTION_RECONCILE_REASON, reconcile_anchor="a" * 40,
        stop_reason=EXPLICIT_RESUME_STOP_REASON, human_question=INTERRUPTION_RECONCILE_QUESTION,
        hops=(_summary(
            1, role="uncertain_dispatch", outcome="uncertain", attribution="coordinator",
            stop_reason="interrupted_after_dispatch_marker",
        ),),
    )
    for run in (mechanical, interrupted):
        for hold_present in (False, True):
            assert _eligibility(run, hold_present=hold_present) == (None, None)
    assert diagnose_mechanical_recovery_eligibility(mechanical)[0] is not None
    assert diagnose_quiescent_interruption_recovery_eligibility(interrupted)[0] is not None


def test_the_resume_function_refuses_what_the_predicate_refuses():
    for run in (
        _ready_run(),
        replace(_held_run(), human_question="Please decide something else."),
        replace(_held_run(), anomalies=("dirty tracked state",)),
        replace(_held_run(), stop_reason="second_fixture_stop"),
    ):
        with pytest.raises(ReductionError):
            resume_after_dispatch_hold(run, WORKFLOW, current_head=run.current_head)
    held = _held_run()
    with pytest.raises(ReductionError, match="current HEAD changed"):
        resume_after_dispatch_hold(held, WORKFLOW, current_head="b" * 40)


def test_resuming_charges_nothing_and_authorizes_nothing():
    held = _held_run(hops=2)
    resumed = resume_after_dispatch_hold(held, WORKFLOW, current_head=held.current_head)
    assert resumed.status is RunStatus.READY
    assert resumed.stop_reason is None and resumed.human_question is None
    assert (resumed.hop_used, resumed.hop_limit, resumed.phase, resumed.current_head) == (
        held.hop_used, held.hop_limit, held.phase, held.current_head,
    )
    assert resumed.hops == held.hops and resumed.findings == held.findings
    assert resumed.reconcile_reason is None and resumed.reconcile_anchor is None
