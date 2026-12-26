"""Deterministic pacing: a configured minimum interval between two dispatches of one Run.

FTR-WFC-DETERMINISTIC-PACING, slice C1. This module is the deterministic core
of the capability and nothing else: the admissibility of the configured
interval, the value types of the recorded dispatch instant and of the
recorded decision, the record's canonical serialization, and the one pure
decision the engine applies at the dispatch boundary. It reads no file, reads
no clock, sleeps never and spawns nothing; the engine (``operator``) reads and
writes ``pacing.json``, takes the clock readings and waits, and
``serialization.pacing_record_from_json`` parses the record strictly.

The decision is a function of the configured interval, the previous dispatch
and one clock reading (DP-2). Its parameters admit no provider-limit
classification, token figure or provider output (DP-5): the signature is the
property, and a test asserts it. The interval is a configured constant for the
whole Run (DP-1); it authorizes nothing and is not part of the execution
envelope or its digest (DP-8).

The clock rule (design, "The clock rule, stated precisely"): within one engine
process the elapsed time is a ``time.monotonic()`` difference; across a
restart only the recorded UTC instant survives, so it is the difference of two
UTC readings; a difference that is negative, not finite or larger than
``ABSURD_DIFFERENCE_SECONDS`` means "the interval has elapsed" (DP-6).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

#: The record's one location: the Run's own state directory, beside ``run.json``.
PACING_FILENAME = "pacing.json"
PACING_SCHEMA_VERSION = 1
PACING_RECORD_MAX_BYTES = 4096

#: The cap on the interval (DP-7). An interval above it is a hold in disguise
#: and is refused at admission, by name; it is also what bounds a single wait.
MAX_DISPATCH_INTERVAL_SECONDS = 3600.0

#: A difference larger than this is treated as a clock fault, not as elapsed
#: time (DP-6): 30 days, the design's recommended bound.
ABSURD_DIFFERENCE_SECONDS = 30 * 24 * 60 * 60.0

#: The Consumer Config key and the ``wfc run`` flag that state the interval.
INTERVAL_CONFIG_KEY = "min_dispatch_interval_seconds"
INTERVAL_FLAG = "--min-dispatch-interval-seconds"

#: Named refusals of an inadmissible interval (DP-7). Each text starts with
#: its name, so a log line or a test can match it without the number.
REFUSAL_NOT_A_NUMBER = "pacing_interval_not_a_number"
REFUSAL_NOT_FINITE = "pacing_interval_not_finite"
REFUSAL_NOT_POSITIVE = "pacing_interval_not_positive"
REFUSAL_ABOVE_CAP = "pacing_interval_above_cap"

#: What the boundary decided. ``DECISION_NOT_PACED`` is the pure answer for an
#: absent interval and is never recorded; the other four are what
#: ``pacing.json`` carries.
DECISION_NOT_PACED = "not_paced"
DECISION_NO_PREVIOUS = "no_previous_dispatch"
DECISION_ELAPSED = "elapsed"
DECISION_WAIT = "wait"
DECISION_FAIL_OPEN = "fail_open"
RECORDED_DECISIONS = frozenset({
    DECISION_NO_PREVIOUS, DECISION_ELAPSED, DECISION_WAIT, DECISION_FAIL_OPEN,
})

#: Which clock the elapsed time came from (the clock rule's points 1 and 2).
BASIS_MONOTONIC = "monotonic"
BASIS_UTC = "utc"
BASES = frozenset({BASIS_MONOTONIC, BASIS_UTC})

#: Why a decision failed open. ``unusable_record`` is the engine's own case: a
#: ``pacing.json`` that exists but cannot be used as the previous dispatch.
FAIL_OPEN_NEGATIVE = "negative_difference"
FAIL_OPEN_ABSURD = "absurd_difference"
FAIL_OPEN_UNUSABLE_RECORD = "unusable_record"
FAIL_OPEN_REASONS = frozenset({FAIL_OPEN_NEGATIVE, FAIL_OPEN_ABSURD, FAIL_OPEN_UNUSABLE_RECORD})

#: The two moments the record is written at. ``waiting`` is written before any
#: wait begins (AC-C1-5); ``dispatched`` when the wait, if any, has ended.
STATE_WAITING = "waiting"
STATE_DISPATCHED = "dispatched"
STATES = frozenset({STATE_WAITING, STATE_DISPATCHED})

_INSTANT_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def interval_refusal(value: object) -> str | None:
    """Why ``value`` is not an admissible interval, by name, else ``None``.

    Admissible is a finite number of seconds above zero and at most
    ``MAX_DISPATCH_INTERVAL_SECONDS``. A boolean is not a number here.
    """

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return f"{REFUSAL_NOT_A_NUMBER}: {INTERVAL_CONFIG_KEY} must be a number of seconds"
    if not math.isfinite(value):
        return f"{REFUSAL_NOT_FINITE}: {INTERVAL_CONFIG_KEY} must be a finite number of seconds"
    if value <= 0:
        return f"{REFUSAL_NOT_POSITIVE}: {INTERVAL_CONFIG_KEY} must be greater than zero seconds"
    if value > MAX_DISPATCH_INTERVAL_SECONDS:
        return (
            f"{REFUSAL_ABOVE_CAP}: {INTERVAL_CONFIG_KEY} must be at most "
            f"{MAX_DISPATCH_INTERVAL_SECONDS:g} seconds"
        )
    return None


def format_instant(moment: datetime) -> str:
    """The one spelling of a recorded instant: UTC, microseconds, ``Z``."""

    if moment.tzinfo is None:
        raise ValueError("a recorded instant must carry a timezone")
    return moment.astimezone(timezone.utc).strftime(_INSTANT_FORMAT)


def parse_instant(text: str) -> datetime:
    """The aware UTC ``datetime`` of text ``format_instant`` (or a whole-second ``Z`` form) wrote."""

    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


@dataclass(frozen=True)
class PreviousDispatch:
    """The start of the previous dispatch of this Run, as the clock rule sees it.

    ``recorded_utc`` is the UTC instant read back from ``pacing.json``;
    ``monotonic`` is the ``time.monotonic()`` reading this very process took
    at that dispatch, and is ``None`` for a dispatch this process did not
    observe (a resumed, recovered or budget-extended Run).
    """

    recorded_utc: datetime
    monotonic: float | None = None


@dataclass(frozen=True)
class PacingDecision:
    """What the engine must do at the boundary; it decides nothing."""

    decision: str
    residual_seconds: float
    basis: str | None = None
    fail_open_reason: str | None = None
    #: The measured time since the previous dispatch began, when it was
    #: finite; recorded so a reader can see how a decision was reached.
    elapsed_seconds: float | None = None


NOT_PACED = PacingDecision(decision=DECISION_NOT_PACED, residual_seconds=0.0)
NO_PREVIOUS = PacingDecision(decision=DECISION_NO_PREVIOUS, residual_seconds=0.0)
UNUSABLE_RECORD = PacingDecision(
    decision=DECISION_FAIL_OPEN, residual_seconds=0.0, fail_open_reason=FAIL_OPEN_UNUSABLE_RECORD,
)


def dispatch_residual_seconds(
    *,
    interval: float | None,
    previous: PreviousDispatch | None,
    now_monotonic: float,
    now_utc: datetime,
) -> PacingDecision:
    """Decide how long the next dispatch must wait. Pure and total over its inputs.

    ``interval`` is the configured minimum time from the start of one dispatch
    to the start of the next (decision D4), or ``None`` for no pacing.
    ``previous`` is the previous dispatch of this Run, or ``None`` when there
    is none to pace against. ``now_monotonic`` and ``now_utc`` are the one
    clock reading of this boundary, taken by the caller: nothing here reads a
    clock, so every case is testable without waiting.

    The residual is never negative and never above the interval. A difference
    that is negative, not finite or above ``ABSURD_DIFFERENCE_SECONDS`` fails
    open: the residual is zero and the decision says why (DP-6). An interval
    that is not admissible raises ``ValueError``; admission refuses it long
    before this is reached.
    """

    if interval is None:
        return NOT_PACED
    refusal = interval_refusal(interval)
    if refusal is not None:
        raise ValueError(refusal)
    if now_utc.tzinfo is None:
        raise ValueError("now_utc must carry a timezone")
    if previous is None:
        return NO_PREVIOUS
    if previous.monotonic is not None:
        basis = BASIS_MONOTONIC
        elapsed = now_monotonic - previous.monotonic
    else:
        basis = BASIS_UTC
        elapsed = (now_utc - previous.recorded_utc).total_seconds()
    if not math.isfinite(elapsed):
        return PacingDecision(
            DECISION_FAIL_OPEN, 0.0, basis=basis, fail_open_reason=FAIL_OPEN_ABSURD,
        )
    if elapsed < 0:
        return PacingDecision(
            DECISION_FAIL_OPEN, 0.0, basis=basis, fail_open_reason=FAIL_OPEN_NEGATIVE,
            elapsed_seconds=elapsed,
        )
    if elapsed > ABSURD_DIFFERENCE_SECONDS:
        return PacingDecision(
            DECISION_FAIL_OPEN, 0.0, basis=basis, fail_open_reason=FAIL_OPEN_ABSURD,
            elapsed_seconds=elapsed,
        )
    if elapsed >= interval:
        return PacingDecision(DECISION_ELAPSED, 0.0, basis=basis, elapsed_seconds=elapsed)
    return PacingDecision(
        DECISION_WAIT, interval - elapsed, basis=basis, elapsed_seconds=elapsed,
    )


@dataclass(frozen=True)
class PacingRecord:
    """``pacing.json``, exactly as the engine wrote it.

    One record per Run, replaced at each boundary. ``last_dispatch_at`` is the
    start of the most recent dispatch that began; while ``state`` is
    ``waiting`` it is still the previous dispatch's instant, because the next
    one has not begun. ``dispatch_number`` is the number of the Hop the
    boundary precedes. A closed document: no path, no provider text.
    """

    schema_version: int
    run_id: str
    interval_seconds: float
    state: str
    decision: str
    residual_seconds: float
    basis: str | None
    fail_open_reason: str | None
    elapsed_seconds: float | None
    dispatch_number: int
    decided_at: str
    last_dispatch_at: str


def pacing_record_for(
    decision: PacingDecision, *, run_id: str, interval: float, state: str,
    dispatch_number: int, decided_at: datetime, last_dispatch_at: datetime,
) -> PacingRecord:
    """The record of one decision at one of its two moments."""

    return PacingRecord(
        schema_version=PACING_SCHEMA_VERSION,
        run_id=run_id,
        interval_seconds=float(interval),
        state=state,
        decision=decision.decision,
        residual_seconds=decision.residual_seconds,
        basis=decision.basis,
        fail_open_reason=decision.fail_open_reason,
        elapsed_seconds=decision.elapsed_seconds,
        dispatch_number=dispatch_number,
        decided_at=format_instant(decided_at),
        last_dispatch_at=format_instant(last_dispatch_at),
    )


def pacing_record_to_json(record: PacingRecord) -> str:
    """The canonical text of a record: sorted keys, compact, one newline.

    The same shape ``persistence.atomic_write_json`` gives every other
    Coordinator-written JSON leaf, so the record is byte-stable for a value.
    """

    data: dict[str, Any] = {
        "schema_version": record.schema_version,
        "run_id": record.run_id,
        "interval_seconds": record.interval_seconds,
        "state": record.state,
        "decision": record.decision,
        "residual_seconds": record.residual_seconds,
        "basis": record.basis,
        "fail_open_reason": record.fail_open_reason,
        "elapsed_seconds": record.elapsed_seconds,
        "dispatch_number": record.dispatch_number,
        "decided_at": record.decided_at,
        "last_dispatch_at": record.last_dispatch_at,
    }
    return json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"


def previous_dispatch_from_record(
    record: PacingRecord, *, monotonic: float | None,
) -> PreviousDispatch:
    """The previous dispatch a readable record stands for.

    ``monotonic`` is this process's own reading for that dispatch, or ``None``
    when the record was written by an earlier process.
    """

    return PreviousDispatch(recorded_utc=parse_instant(record.last_dispatch_at), monotonic=monotonic)
