"""``wfc hold``: place or withdraw a dispatch hold on this checkout's Run.

FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, slice P1. A hold is a durable,
withdrawable request that no further Hop of the Run be dispatched. This
command only writes and removes that one record, in the Run's own state
directory; the engine reads it at the dispatch boundary and the pure decision
in ``workflow_coordinator.dispatch_hold`` applies it. So this module:

* performs no Git mutation and writes nothing into the repository -- the only
  Git it ever causes is the read-only identification of the checkout that every
  Front Door command makes, and its only write is the record itself;
* never touches the Run: not ``run.json``, not the checkpoint, not the journal,
  not the ownership lock. A hold written while a Hop is in flight therefore
  cannot reach that Hop; it is read at the next boundary (AC-P1-3);
* never resumes. ``--release`` removes the record and nothing else, so
  withdrawing a hold can never start a provider (decision D3a). Continuing is
  ``wfc resume``, a separate act.

The operator's ``--reason`` is recorded as operator-supplied text with its
provenance, never as an authority: a hold can only withhold.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..dispatch_hold import (
    DISPATCH_HOLD_FILENAME,
    DISPATCH_HOLD_SCHEMA_VERSION,
    HOLD_REASON_PROVENANCE,
    HOLD_REQUESTED_BY,
    REQUEST_REFUSAL_ALREADY_HELD,
    REQUEST_REFUSAL_NO_RUN,
    RELEASE_REFUSAL_NOT_HELD,
    DispatchHold,
    format_hold_timestamp,
    hold_release_refusal,
    hold_reason_error,
    hold_request_refusal,
)
from ..git_facts import GitPreflightError, repository_identity
from ..model import Run
from ..persistence import create_dispatch_hold
from ..serialization import ValidationError, load_run
from .journal import (
    Journal,
    JournalError,
    canonical_checkout,
    checkout_directory,
    journal_path,
    require_disjoint_journal_root,
    state_home,
)

#: A refusal, like every other Front Door argument or precondition error, is
#: reported on stderr with this exit code; it changes nothing.
EXIT_REFUSED = 2

_CHECKOUT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")

REFUSAL_RUN_UNREADABLE = "the Run record for this checkout could not be read"
REFUSAL_CANNOT_RECORD = "the hold could not be recorded"
REFUSAL_CANNOT_REMOVE = "the hold record could not be removed"


class HoldRefused(RuntimeError):
    """A named refusal; nothing was changed."""


def locate_run_root(repository: Path) -> Path | None:
    """The state directory of this checkout's Run, or ``None`` if it has none.

    Found the way every lifecycle command finds it: the checkout's own journal
    names the engine state root its last launch prepared, and that root's
    association names the checkout directory the engine writes ``run.json``
    into. A checkout that was never launched, or whose engine never registered
    itself, has no Run. Read-only; the journal is only read.
    """

    checkout = canonical_checkout(repository)
    root = state_home()
    require_disjoint_journal_root(root, checkout)
    journal = Journal(journal_path(checkout_directory(checkout, root=root)))
    prelaunch = journal.latest(("prelaunch_passed",))
    if prelaunch is None:
        return None
    engine_state_root = Path(str(prelaunch.data.get("engine_state_root", "")))
    try:
        association = json.loads(
            (engine_state_root / "checkout-association.json").read_text(encoding="utf-8")
        )
        checkout_id = association["checkout_id"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(checkout_id, str) or _CHECKOUT_ID.fullmatch(checkout_id) is None:
        return None
    return engine_state_root / "checkouts" / checkout_id


def _load_run(run_root: Path | None) -> Run | None:
    if run_root is None or not (run_root / "run.json").is_file():
        return None
    try:
        return load_run(run_root / "run.json")
    except (OSError, ValidationError, ValueError) as error:
        raise HoldRefused(REFUSAL_RUN_UNREADABLE) from error


def place_hold(
    repository: Path, reason: str, *, clock: Callable[[], datetime] | None = None,
) -> DispatchHold:
    """Record a dispatch hold on this checkout's Run, or refuse by name."""

    reason = reason.strip()
    problem = hold_reason_error(reason)
    if problem is not None:
        raise HoldRefused(problem)
    run_root = locate_run_root(repository)
    run = _load_run(run_root)
    hold_path = None if run_root is None else run_root / DISPATCH_HOLD_FILENAME
    refusal = hold_request_refusal(
        run, hold_present=hold_path is not None and os.path.lexists(hold_path),
    )
    if refusal is not None:
        raise HoldRefused(refusal)
    assert run is not None and hold_path is not None
    moment = (clock or (lambda: datetime.now(timezone.utc)))()
    hold = DispatchHold(
        schema_version=DISPATCH_HOLD_SCHEMA_VERSION,
        run_id=run.run_id,
        requested_at=format_hold_timestamp(moment),
        requested_by=HOLD_REQUESTED_BY,
        reason=reason,
        reason_provenance=HOLD_REASON_PROVENANCE,
    )
    try:
        create_dispatch_hold(hold_path, hold)
    except FileExistsError as error:
        raise HoldRefused(REQUEST_REFUSAL_ALREADY_HELD) from error
    except OSError as error:
        raise HoldRefused(REFUSAL_CANNOT_RECORD) from error
    return hold


def release_hold(repository: Path) -> None:
    """Withdraw the recorded hold, or refuse by name. Never resumes.

    Removes whatever is at the hold's location -- including a record the
    engine refused as malformed or foreign, which is how such a stop is
    cleared -- and touches nothing else.
    """

    run_root = locate_run_root(repository)
    if run_root is None:
        raise HoldRefused(REQUEST_REFUSAL_NO_RUN)
    hold_path = run_root / DISPATCH_HOLD_FILENAME
    refusal = hold_release_refusal(hold_present=os.path.lexists(hold_path))
    if refusal is not None:
        raise HoldRefused(refusal)
    try:
        hold_path.unlink()
    except FileNotFoundError:
        raise HoldRefused(RELEASE_REFUSAL_NOT_HELD) from None
    except OSError as error:
        raise HoldRefused(REFUSAL_CANNOT_REMOVE) from error


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="wfc hold",
        description=(
            "Ask that no further Hop of this checkout's Run be dispatched, or withdraw that "
            "request. A hold is observed only at the boundary between two Hops: a Hop in "
            "flight is never touched, nothing is charged and no provider is called when the "
            "Run stops at it. It changes no authority and no scope; it can only withhold. "
            "Withdrawing it does not resume the Run -- continue with `wfc resume`."
        ),
    )
    parser.add_argument("--repository", default=".")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--reason", metavar="TEXT",
        help=(
            "record a hold, with this operator-supplied text (one line, at most 500 "
            "characters); refused when there is no Run, the Run is terminal, or a hold is "
            "already recorded"
        ),
    )
    group.add_argument(
        "--release", action="store_true",
        help="withdraw the recorded hold; does not resume the Run",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        repository = repository_identity(Path(args.repository))
        if args.release:
            release_hold(repository)
            print(
                "HOLD: withdrawn. Nothing was resumed and no provider was started; "
                "continue the Run with `wfc resume`."
            )
        else:
            hold = place_hold(repository, args.reason)
            print(f"HOLD: recorded for Run {hold.run_id} at {hold.requested_at}.")
            print(
                "No further Hop will be dispatched once the Hop in flight (if any) has "
                "finished; `wfc hold --release` withdraws it and `wfc resume` continues."
            )
    except HoldRefused as error:
        print(f"wfc hold: refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    except (GitPreflightError, JournalError, OSError, ValueError) as error:
        print(f"wfc hold: {error}", file=sys.stderr)
        return EXIT_REFUSED
    return 0
