"""FTR-WFC-DETERMINISTIC-PACING, slice C1: the pacing decision's pure core.

The admissibility of the interval, the decision across the whole grid (interval
elapsed, not elapsed, exactly elapsed, absent, negative difference, absurd
difference, first dispatch of a Run), the signature-level property that no
provider-limit class, token figure or provider output can take part, and the
record's canonical text and strict parser. Nothing here starts an engine, a
provider or a lifecycle; the engine-level behaviour is in ``test_operator.py``
and the launch-level behaviour in ``test_pacing_lifecycle.py``.

The rule of the slice: no test calls the blocking sleep. The clock is a
parameter of the decision, so every case is a pair of numbers; the last test
of this module (and its twin in ``test_pacing_lifecycle.py``) reads the
module's own syntax tree to keep it that way.
"""

from __future__ import annotations

import ast
import inspect
import json
import math
from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from workflow_coordinator import pacing as P
from workflow_coordinator.serialization import ValidationError, pacing_record_from_json

pytestmark = pytest.mark.ftr("FTR-WFC-DETERMINISTIC-PACING")

T0 = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
INTERVAL = 120.0


def decide(*, interval=INTERVAL, previous=None, now_monotonic=0.0, now_utc=T0):
    return P.dispatch_residual_seconds(
        interval=interval, previous=previous, now_monotonic=now_monotonic, now_utc=now_utc,
    )


def in_process(started: float) -> P.PreviousDispatch:
    """A dispatch this very process observed: both clocks are known."""

    return P.PreviousDispatch(recorded_utc=T0, monotonic=started)


def across_restart(recorded: datetime = T0) -> P.PreviousDispatch:
    """A dispatch an earlier process recorded: only the UTC instant survives."""

    return P.PreviousDispatch(recorded_utc=recorded, monotonic=None)


# --------------------------------------------------------------------------
# The interval's admissibility (DP-7, AC-C1-6).
# --------------------------------------------------------------------------

@pytest.mark.parametrize("value", [0.001, 1, 120, 120.5, 3600, 3600.0])
def test_an_admissible_interval_is_not_refused(value):
    assert P.interval_refusal(value) is None


@pytest.mark.parametrize(
    ("value", "name"),
    [
        (0, P.REFUSAL_NOT_POSITIVE),
        (0.0, P.REFUSAL_NOT_POSITIVE),
        (-1, P.REFUSAL_NOT_POSITIVE),
        (-0.001, P.REFUSAL_NOT_POSITIVE),
        (math.nan, P.REFUSAL_NOT_FINITE),
        (math.inf, P.REFUSAL_NOT_FINITE),
        (-math.inf, P.REFUSAL_NOT_FINITE),
        (3600.001, P.REFUSAL_ABOVE_CAP),
        (3601, P.REFUSAL_ABOVE_CAP),
        (86400, P.REFUSAL_ABOVE_CAP),
        (True, P.REFUSAL_NOT_A_NUMBER),
        (False, P.REFUSAL_NOT_A_NUMBER),
        ("120", P.REFUSAL_NOT_A_NUMBER),
        ([120], P.REFUSAL_NOT_A_NUMBER),
        (None, P.REFUSAL_NOT_A_NUMBER),
    ],
)
def test_an_inadmissible_interval_is_refused_by_name(value, name):
    refusal = P.interval_refusal(value)
    assert refusal is not None and refusal.startswith(f"{name}: ")
    assert P.INTERVAL_CONFIG_KEY in refusal


def test_the_cap_is_3600_seconds_and_the_absurdity_bound_is_30_days():
    assert P.MAX_DISPATCH_INTERVAL_SECONDS == 3600.0
    assert P.ABSURD_DIFFERENCE_SECONDS == 30 * 24 * 3600.0


def test_the_pure_decision_refuses_to_decide_for_an_inadmissible_interval():
    for bad in (0, -5, math.nan, 3601):
        with pytest.raises(ValueError, match="pacing_interval_"):
            decide(interval=bad, previous=in_process(0.0))


# --------------------------------------------------------------------------
# The decision grid (AC-C1-2, AC-C1-3, AC-C1-4).
# --------------------------------------------------------------------------

def test_an_absent_interval_never_paces_whatever_the_facts_say():
    for previous in (None, in_process(0.0), across_restart(), in_process(10_000.0)):
        decision = decide(interval=None, previous=previous, now_monotonic=1.0)
        assert decision == P.NOT_PACED
        assert decision.residual_seconds == 0.0 and decision.decision == P.DECISION_NOT_PACED


def test_the_first_dispatch_of_a_run_has_nothing_to_wait_for():
    decision = decide(previous=None)
    assert decision == P.NO_PREVIOUS
    assert decision.decision == P.DECISION_NO_PREVIOUS
    assert decision.residual_seconds == 0.0 and decision.basis is None


def test_a_dispatch_inside_the_interval_waits_for_exactly_the_rest_of_it():
    decision = decide(previous=in_process(100.0), now_monotonic=130.0)
    assert decision.decision == P.DECISION_WAIT
    assert decision.residual_seconds == pytest.approx(90.0)
    assert decision.elapsed_seconds == pytest.approx(30.0)
    assert decision.basis == P.BASIS_MONOTONIC and decision.fail_open_reason is None


def test_a_dispatch_exactly_at_the_interval_does_not_wait():
    decision = decide(previous=in_process(100.0), now_monotonic=220.0)
    assert decision.decision == P.DECISION_ELAPSED
    assert decision.residual_seconds == 0.0 and decision.elapsed_seconds == 120.0


def test_a_dispatch_just_before_the_interval_waits_for_the_sliver_left():
    decision = decide(previous=in_process(100.0), now_monotonic=219.5)
    assert decision.decision == P.DECISION_WAIT
    assert decision.residual_seconds == pytest.approx(0.5)


def test_a_hop_longer_than_the_interval_causes_no_wait_and_a_zero_residual():
    """AC-C1-3: the previous Hop's own provider call, trusted commit and every
    evidence command lie inside the interval, so nothing is added to a Hop
    that already took longer."""

    decision = decide(previous=in_process(100.0), now_monotonic=100.0 + 5 * INTERVAL)
    assert decision.decision == P.DECISION_ELAPSED
    assert decision.residual_seconds == 0.0
    assert decision.elapsed_seconds == pytest.approx(5 * INTERVAL)


def test_a_dispatch_at_the_same_instant_waits_the_whole_interval():
    decision = decide(previous=in_process(100.0), now_monotonic=100.0)
    assert decision.decision == P.DECISION_WAIT and decision.residual_seconds == INTERVAL


def test_the_residual_is_never_negative_and_never_above_the_interval():
    for interval in (0.5, 1.0, 120.0, 3600.0):
        for elapsed in (0.0, 0.25, 0.5, 1.0, 59.0, 120.0, 3599.0, 3600.0, 7200.0):
            decision = decide(
                interval=interval, previous=in_process(10.0), now_monotonic=10.0 + elapsed,
            )
            assert 0.0 <= decision.residual_seconds <= interval, (interval, elapsed)
            assert (decision.residual_seconds > 0) == (decision.decision == P.DECISION_WAIT)


# --------------------------------------------------------------------------
# The clock rule (design, "The clock rule, stated precisely").
# --------------------------------------------------------------------------

def test_across_a_restart_only_the_recorded_utc_instant_is_available():
    """The across-restart branch, read from the recorded instant. A real
    restart cannot happen in the unit suite; its live qualification stays open
    (FTR slice C1, Qualification)."""

    decision = decide(previous=across_restart(T0), now_monotonic=987_654.0, now_utc=T0 + timedelta(seconds=45))
    assert decision.basis == P.BASIS_UTC
    assert decision.decision == P.DECISION_WAIT
    assert decision.residual_seconds == pytest.approx(75.0)
    assert decision.elapsed_seconds == pytest.approx(45.0)


def test_across_a_restart_an_elapsed_interval_does_not_wait():
    decision = decide(previous=across_restart(T0), now_utc=T0 + timedelta(seconds=INTERVAL + 1))
    assert decision.basis == P.BASIS_UTC and decision.decision == P.DECISION_ELAPSED
    assert decision.residual_seconds == 0.0


def test_within_a_process_the_monotonic_clock_decides_not_the_wall_clock():
    """A wall-clock step must not move an in-process decision: here the wall
    clock claims a day has passed, the monotonic clock says five seconds."""

    decision = decide(
        previous=in_process(100.0), now_monotonic=105.0, now_utc=T0 + timedelta(days=1),
    )
    assert decision.basis == P.BASIS_MONOTONIC
    assert decision.decision == P.DECISION_WAIT
    assert decision.residual_seconds == pytest.approx(INTERVAL - 5.0)
    # ... and the other way round: a wall clock stepped backwards is invisible.
    stepped_back = decide(
        previous=in_process(100.0), now_monotonic=105.0, now_utc=T0 - timedelta(days=1),
    )
    assert stepped_back == decision


def test_the_recorded_instant_is_timezone_normalised_before_it_is_compared():
    plus_two = timezone(timedelta(hours=2))
    previous = across_restart(datetime(2026, 12, 26, 12, 0, 0, tzinfo=plus_two))  # == T0
    decision = decide(previous=previous, now_utc=T0 + timedelta(seconds=20))
    assert decision.residual_seconds == pytest.approx(100.0)


@pytest.mark.parametrize("basis", ["monotonic", "utc"])
def test_a_negative_difference_fails_open_with_a_zero_residual(basis):
    """AC-C1-4, DP-6, decision D5(a)."""

    if basis == "monotonic":
        decision = decide(previous=in_process(500.0), now_monotonic=400.0)
        assert decision.elapsed_seconds == pytest.approx(-100.0)
    else:
        decision = decide(previous=across_restart(T0), now_utc=T0 - timedelta(seconds=100))
        assert decision.elapsed_seconds == pytest.approx(-100.0)
    assert decision.decision == P.DECISION_FAIL_OPEN
    assert decision.fail_open_reason == P.FAIL_OPEN_NEGATIVE
    assert decision.residual_seconds == 0.0 and decision.basis == basis


@pytest.mark.parametrize("basis", ["monotonic", "utc"])
def test_an_absurd_difference_fails_open_with_a_zero_residual(basis):
    over = P.ABSURD_DIFFERENCE_SECONDS + 1.0
    if basis == "monotonic":
        decision = decide(previous=in_process(0.0), now_monotonic=over)
    else:
        decision = decide(previous=across_restart(T0), now_utc=T0 + timedelta(seconds=over))
    assert decision.decision == P.DECISION_FAIL_OPEN
    assert decision.fail_open_reason == P.FAIL_OPEN_ABSURD
    assert decision.residual_seconds == 0.0 and decision.basis == basis


def test_a_difference_of_exactly_the_absurdity_bound_is_still_elapsed_time():
    decision = decide(previous=in_process(0.0), now_monotonic=P.ABSURD_DIFFERENCE_SECONDS)
    assert decision.decision == P.DECISION_ELAPSED


@pytest.mark.parametrize("reading", [math.inf, -math.inf, math.nan])
def test_a_non_finite_clock_reading_fails_open(reading):
    decision = decide(previous=in_process(10.0), now_monotonic=reading)
    assert decision.decision == P.DECISION_FAIL_OPEN
    assert decision.residual_seconds == 0.0
    assert decision.elapsed_seconds is None, "a non-finite number must never reach the record"


def test_a_fail_open_decision_never_waits_however_large_the_interval():
    for bad in (decide(previous=in_process(500.0), now_monotonic=1.0, interval=3600.0),
                decide(previous=in_process(0.0), now_monotonic=1e12, interval=3600.0)):
        assert bad.decision == P.DECISION_FAIL_OPEN and bad.residual_seconds == 0.0


def test_a_naive_now_is_refused_rather_than_guessed_at():
    with pytest.raises(ValueError, match="timezone"):
        decide(previous=across_restart(), now_utc=datetime(2026, 12, 26, 10, 0, 0))


def test_the_unusable_record_decision_is_a_fail_open_that_says_why():
    assert P.UNUSABLE_RECORD.decision == P.DECISION_FAIL_OPEN
    assert P.UNUSABLE_RECORD.fail_open_reason == P.FAIL_OPEN_UNUSABLE_RECORD
    assert P.UNUSABLE_RECORD.residual_seconds == 0.0


# --------------------------------------------------------------------------
# DP-2 / DP-5 / AC-C1-8: the decision's inputs, as a property of the signature.
# --------------------------------------------------------------------------

def test_the_decision_takes_the_interval_the_previous_dispatch_and_one_clock_reading_only():
    signature = inspect.signature(P.dispatch_residual_seconds)
    assert list(signature.parameters) == ["interval", "previous", "now_monotonic", "now_utc"]
    assert all(
        parameter.kind is inspect.Parameter.KEYWORD_ONLY for parameter in signature.parameters.values()
    )
    hints = {name: parameter.annotation for name, parameter in signature.parameters.items()}
    assert hints == {
        "interval": "float | None",
        "previous": "PreviousDispatch | None",
        "now_monotonic": "float",
        "now_utc": "datetime",
    }
    assert [field.name for field in fields(P.PreviousDispatch)] == ["recorded_utc", "monotonic"]
    assert {field.name: field.type for field in fields(P.PreviousDispatch)} == {
        "recorded_utc": "datetime", "monotonic": "float | None",
    }


def test_the_decision_has_no_access_to_a_clock_a_file_or_a_provider():
    """Pure by construction: the module imports only the standard library
    pieces it computes with, and neither reads a clock, opens a file nor names
    the provider-limit, token or adapter vocabulary."""

    source = inspect.getsource(P)
    tree = ast.parse(source)
    imported = {
        alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert imported <= {"__future__", "json", "math", "dataclasses", "datetime", "typing"}, imported
    called = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(tree) if isinstance(node, ast.Call)
    }
    assert not called & {"now", "utcnow", "monotonic", "time", "sleep", "open", "read_text", "write_text"}
    for word in ("token", "limit_class", "rate_limit", "quota", "usage", "adapter", "provider_output"):
        assert word not in {
            name.lower() for node in ast.walk(tree) if isinstance(node, ast.arg) for name in (node.arg,)
        }


def test_the_decision_is_unchanged_by_the_clock_of_the_machine_it_runs_on(monkeypatch):
    import time

    def refuse(*_args, **_kwargs):
        raise AssertionError("the pure decision read a clock")

    monkeypatch.setattr(time, "monotonic", refuse)
    monkeypatch.setattr(time, "time", refuse)
    monkeypatch.setattr(time, "sleep", refuse)
    assert decide(previous=in_process(0.0), now_monotonic=10.0).residual_seconds == pytest.approx(110.0)


# --------------------------------------------------------------------------
# The recorded instant and the record.
# --------------------------------------------------------------------------

def test_an_instant_round_trips_in_one_spelling():
    moment = datetime(2026, 12, 26, 10, 0, 1, 250000, tzinfo=timezone.utc)
    text = P.format_instant(moment)
    assert text == "2026-12-26T10:00:01.250000Z"
    assert P.parse_instant(text) == moment
    assert P.parse_instant("2026-12-26T10:00:01Z") == moment.replace(microsecond=0)
    assert P.format_instant(datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone(timedelta(hours=2)))) == (
        "2026-12-26T10:00:00.000000Z"
    )
    with pytest.raises(ValueError):
        P.format_instant(datetime(2026, 12, 26, 10, 0, 0))


def _record(**overrides) -> P.PacingRecord:
    decision = P.PacingDecision(
        P.DECISION_WAIT, 90.0, basis=P.BASIS_MONOTONIC, elapsed_seconds=30.0,
    )
    record = P.pacing_record_for(
        decision, run_id="RUN-1", interval=120.0, state=P.STATE_WAITING, dispatch_number=2,
        decided_at=T0 + timedelta(seconds=30), last_dispatch_at=T0,
    )
    return replace(record, **overrides)


def test_the_record_text_is_canonical_and_round_trips_through_the_strict_parser():
    record = _record()
    text = P.pacing_record_to_json(record)
    assert text.endswith("\n") and text.count("\n") == 1
    assert text == json.dumps(json.loads(text), sort_keys=True, separators=(",", ":")) + "\n"
    assert pacing_record_from_json(text) == record
    assert sorted(json.loads(text)) == sorted(field.name for field in fields(P.PacingRecord))
    assert len(text.encode()) < P.PACING_RECORD_MAX_BYTES // 4


def test_a_dispatched_record_of_every_recorded_decision_round_trips():
    for decision in (
        P.NO_PREVIOUS,
        P.PacingDecision(P.DECISION_ELAPSED, 0.0, basis=P.BASIS_UTC, elapsed_seconds=200.0),
        P.PacingDecision(P.DECISION_WAIT, 10.0, basis=P.BASIS_MONOTONIC, elapsed_seconds=110.0),
        P.PacingDecision(P.DECISION_FAIL_OPEN, 0.0, basis=P.BASIS_UTC,
                         fail_open_reason=P.FAIL_OPEN_NEGATIVE, elapsed_seconds=-3.0),
        P.UNUSABLE_RECORD,
    ):
        record = P.pacing_record_for(
            decision, run_id="RUN-1", interval=120.0, state=P.STATE_DISPATCHED,
            dispatch_number=1, decided_at=T0, last_dispatch_at=T0,
        )
        assert pacing_record_from_json(P.pacing_record_to_json(record)) == record


def _data(**overrides) -> dict:
    data = json.loads(P.pacing_record_to_json(_record()))
    data.update(overrides)
    return data


def _text(**overrides) -> str:
    return json.dumps(_data(**overrides))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        "[]",
        "not json",
        "null",
        _text(schema_version=2),
        _text(schema_version=True),
        _text(run_id=""),
        _text(run_id=7),
        _text(interval_seconds=0),
        _text(interval_seconds=3601),
        _text(interval_seconds="120"),
        _text(state="paused"),
        _text(decision="sleep"),
        _text(decision=P.DECISION_NOT_PACED),
        _text(residual_seconds=-1.0),
        _text(residual_seconds=121.0),
        _text(residual_seconds="90"),
        _text(basis="sundial"),
        _text(fail_open_reason="because"),
        _text(fail_open_reason=P.FAIL_OPEN_NEGATIVE),     # a wait that names a reason
        _text(decision=P.DECISION_ELAPSED),               # positive residual, not a wait
        _text(decision=P.DECISION_FAIL_OPEN),             # fail-open without a reason
        _text(decision=P.DECISION_ELAPSED, residual_seconds=0.0, state=P.STATE_WAITING),
        _text(dispatch_number=0),
        _text(dispatch_number=1.5),
        _text(decided_at="2026-12-26 10:00:00"),
        _text(decided_at="2026-12-26T10:00:00+00:00"),
        _text(last_dispatch_at="2026-13-45T10:00:00Z"),
        _text(last_dispatch_at=None),
        _text(elapsed_seconds="soon"),
        json.dumps({**_data(), "extra": 1}),
        json.dumps({key: value for key, value in _data().items() if key != "basis"}),
        '{"schema_version":1,"residual_seconds":NaN}',
    ],
)
def test_the_strict_parser_refuses_what_is_not_a_consistent_pacing_record(text):
    with pytest.raises(ValidationError):
        pacing_record_from_json(text)


def test_the_strict_parser_refuses_a_non_finite_elapsed_time_and_an_oversized_record():
    with pytest.raises(ValidationError):
        pacing_record_from_json(_text(elapsed_seconds=float("inf")))
    with pytest.raises(ValidationError, match="size bound"):
        pacing_record_from_json(" " * (P.PACING_RECORD_MAX_BYTES + 1) + _text())


# --------------------------------------------------------------------------
# The rule of the slice: no test sleeps.
# --------------------------------------------------------------------------

def sleeping_calls(path: Path) -> list[int]:
    """Line numbers of every call to something named ``sleep`` in ``path``."""

    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (getattr(node.func, "attr", None) == "sleep" or getattr(node.func, "id", None) == "sleep")
    ]


def test_no_test_of_this_slice_calls_sleep():
    tests = Path(__file__).resolve().parent
    for name in ("test_pacing.py", "test_pacing_lifecycle.py"):
        assert sleeping_calls(tests / name) == [], f"{name} must not call sleep: the clock is injected"
