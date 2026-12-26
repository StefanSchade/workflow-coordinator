"""The dispatch hold: a durable, withdrawable request that no further Hop be dispatched.

FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, slice P1. This module is the whole
deterministic core of the capability and nothing else: the hold record value,
its canonical serialization, the pure decision the engine applies at the one
dispatch boundary, and the pure refusals of a request that cannot be placed.
It reads no file, spawns nothing and consults no clock; the engine reads the
record (``persistence.read_dispatch_hold``) and applies the decision, and
``frontdoor.hold`` writes and withdraws the record.

What a hold may never do is stated by the invariants of the record, not by
reassurance: it authorizes nothing (it can only withhold), it is observed only
where no Hop exists, it changes no ``run.json`` field except ``status``,
``stop_reason`` and ``human_question``, and a record that cannot be read or
that names another Run refuses the dispatch by name instead of letting it
through. The operator's ``--reason`` is recorded as operator-supplied text and
is never an authority and never part of the Run record.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .model import Run, RunStatus
from .reducer import DISPATCH_HOLD_QUESTION, DISPATCH_HOLD_STOP_REASON

#: The hold's one location: the Run's own state directory, beside ``run.json``.
#: Never inside the repository and never inside any boundary grant.
DISPATCH_HOLD_FILENAME = "dispatch-hold.json"
DISPATCH_HOLD_SCHEMA_VERSION = 1

#: Closed provenance values: who wrote the record and what its reason text is.
HOLD_REQUESTED_BY = "wfc hold"
HOLD_REASON_PROVENANCE = "operator_supplied"

#: Bounds that keep the record small and printable. The cap on the file is far
#: above any valid record, so only a corrupted or hostile file reaches it.
HOLD_REASON_MAX_CHARACTERS = 500
HOLD_RECORD_MAX_BYTES = 4096

#: The named refusals of a hold record that cannot be trusted. Each is a stop
#: with the dispatch-hold stop reason (the Run is resumable once the record is
#: withdrawn) whose question names the refusal.
REFUSAL_UNREADABLE = "dispatch_hold_unreadable"
REFUSAL_MALFORMED = "dispatch_hold_malformed"
REFUSAL_FOREIGN = "dispatch_hold_foreign_run"

_REFUSAL_DETAIL = {
    REFUSAL_UNREADABLE: "the hold record exists but could not be read",
    REFUSAL_MALFORMED: "the hold record is malformed, truncated or not a hold record",
    REFUSAL_FOREIGN: "the hold record names a different Run than this one",
}

#: ``wfc hold`` refusals, named once so the command and its tests agree.
REQUEST_REFUSAL_NO_RUN = "there is no Run recorded for this checkout"
REQUEST_REFUSAL_TERMINAL = "the Run is already terminal; a hold has nothing left to withhold"
REQUEST_REFUSAL_ALREADY_HELD = "a dispatch hold is already recorded for this checkout"
RELEASE_REFUSAL_NOT_HELD = "no dispatch hold is recorded for this checkout"

#: Statuses with nothing left to withhold. Every other status can still be
#: continued, so a hold placed on it takes effect at the next boundary.
TERMINAL_STATUSES = frozenset({RunStatus.COMPLETED, RunStatus.STOPPED})

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_TIMESTAMP_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


@dataclass(frozen=True)
class DispatchHold:
    """One recorded hold, exactly as ``wfc hold`` wrote it."""

    schema_version: int
    run_id: str
    requested_at: str
    requested_by: str
    reason: str
    reason_provenance: str


@dataclass(frozen=True)
class HoldRefusal:
    """A hold record present on disk that cannot be trusted.

    ``detail`` is fixed text chosen by ``name``; nothing read from the file is
    ever copied into it, because the file's bytes are not trusted.
    """

    name: str

    @property
    def detail(self) -> str:
        return _REFUSAL_DETAIL[self.name]


@dataclass(frozen=True)
class HoldDecision:
    """What the engine must do at the dispatch boundary; it decides nothing."""

    withheld: bool
    stop_reason: str | None = None
    question: str | None = None
    #: The refusal's name when the record could not be trusted, else ``None``.
    refusal: str | None = None
    #: The readable record the decision rests on, when there is one.
    hold: DispatchHold | None = None


NOT_HELD = HoldDecision(withheld=False)


def hold_reason_error(reason: object) -> str | None:
    """Why ``reason`` is not an acceptable operator reason, else ``None``."""

    if not isinstance(reason, str) or not reason.strip():
        return "the reason must be a non-empty string"
    if reason != reason.strip():
        return "the reason must not start or end with whitespace"
    if len(reason) > HOLD_REASON_MAX_CHARACTERS:
        return f"the reason must be at most {HOLD_REASON_MAX_CHARACTERS} characters"
    if not reason.isprintable():
        return "the reason must be one line of printable text"
    return None


def hold_timestamp_error(value: object) -> str | None:
    """Why ``value`` is not a UTC instant of the recorded shape, else ``None``."""

    if not isinstance(value, str) or _TIMESTAMP_PATTERN.fullmatch(value) is None:
        return "the instant must be a UTC time of the form YYYY-MM-DDTHH:MM:SSZ"
    try:
        datetime.strptime(value, _TIMESTAMP_FORMAT)
    except ValueError:
        return "the instant is not a real calendar time"
    return None


def format_hold_timestamp(moment: datetime) -> str:
    """The one spelling of the instant a hold records (UTC, whole seconds)."""

    return moment.strftime(_TIMESTAMP_FORMAT)


def dispatch_hold_to_json(hold: DispatchHold) -> str:
    """The canonical text of a hold record: sorted keys, compact, one newline.

    The same shape ``persistence.atomic_write_json`` gives every other
    Coordinator-written JSON leaf, so the record is byte-stable for a value.
    """

    data: dict[str, Any] = {
        "schema_version": hold.schema_version,
        "run_id": hold.run_id,
        "requested_at": hold.requested_at,
        "requested_by": hold.requested_by,
        "reason": hold.reason,
        "reason_provenance": hold.reason_provenance,
    }
    return json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n"


def hold_withholds_dispatch(
    record: DispatchHold | HoldRefusal | None, *, run: Run,
) -> HoldDecision:
    """Decide whether the next Hop of ``run`` must be withheld.

    Pure and total. ``record`` is what the engine found at the hold's one
    location: nothing (``None``), a readable record, or a refusal because
    something is there that cannot be trusted. The decision can only withhold
    (AP4: a hold never authorizes); the absence of a record is the one input
    that lets the dispatch proceed, so every other input -- including every
    unreadable or foreign one -- withholds, because the cost of a wrong stop
    is one ``wfc resume`` and the cost of a wrong dispatch is a provider call
    and a charged Hop.
    """

    if record is None:
        return NOT_HELD
    if isinstance(record, HoldRefusal):
        return _refused(record.name)
    if record.run_id != run.run_id:
        return _refused(REFUSAL_FOREIGN)
    return HoldDecision(
        withheld=True, stop_reason=DISPATCH_HOLD_STOP_REASON,
        question=DISPATCH_HOLD_QUESTION, hold=record,
    )


def _refused(name: str) -> HoldDecision:
    refusal = HoldRefusal(name)
    return HoldDecision(
        withheld=True, stop_reason=DISPATCH_HOLD_STOP_REASON,
        question=(
            f"{DISPATCH_HOLD_QUESTION} The hold record cannot be trusted and was not "
            f"followed ({name}): {refusal.detail}. Check it, remove it with "
            "`wfc hold --release`, and place a fresh hold if one is still wanted."
        ),
        refusal=name,
    )


def hold_request_refusal(run: Run | None, *, hold_present: bool) -> str | None:
    """Why ``wfc hold`` must not place a hold now, by name, else ``None``."""

    if run is None:
        return REQUEST_REFUSAL_NO_RUN
    if run.status in TERMINAL_STATUSES:
        return REQUEST_REFUSAL_TERMINAL
    if hold_present:
        return REQUEST_REFUSAL_ALREADY_HELD
    return None


def hold_release_refusal(*, hold_present: bool) -> str | None:
    """Why ``wfc hold --release`` has nothing to withdraw, by name, else ``None``."""

    return None if hold_present else RELEASE_REFUSAL_NOT_HELD


def dispatch_hold_projection(decision: HoldDecision, *, run: Run) -> dict[str, Any]:
    """The checkpoint's view of a withholding decision, as plain data.

    Carries what ``wfc status`` needs without opening a second file: the
    operator's text with its provenance when the record was readable, or the
    refusal's name when it was not, and the boundary at which it was observed.
    Contains no path and no provider text.
    """

    boundary = {"observed_before_hop": run.hop_used + 1, "phase": run.phase}
    if decision.hold is None:
        return {"state": "refused", "refusal": decision.refusal, **boundary}
    hold = decision.hold
    return {
        "state": "held",
        "requested_at": hold.requested_at,
        "requested_by": hold.requested_by,
        "reason": hold.reason,
        "reason_provenance": hold.reason_provenance,
        **boundary,
    }
