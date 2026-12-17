#!/usr/bin/env python3
"""Run an ordered list of ``make`` gates and append their wall-clock timing.

Usage::

    python3 scripts/wfc_gate_timing.py --output build/gate-timing.jsonl \\
        [--run-ref REF] lint test docs-render

Each gate runs exactly as ``make <gate>`` in the current directory (or
``--directory``), one after the other, with the inherited environment and
the terminal's own stdout/stderr: nothing about a gate's command or its
semantics changes, and its output is neither captured nor judged. Every gate
runs, even after one fails, so one pass yields one complete timing record.

After each gate one JSON line is appended to ``--output`` (flushed at once,
so an interrupted pass keeps what it measured), and after the last gate one
summary line. The record shape (``schema_version`` 1) is described in
``docs/technical_model/ch02_current_mechanics/03_reduction_git_evidence.adoc``:

* gate line: ``record`` = ``"gate"``, ``gate``, ``started_at`` (UTC
  ISO-8601), ``duration_seconds`` (wall clock), ``exit_code``, ``commit``
  (``git rev-parse HEAD`` before the first gate, ``null`` if unreadable) and
  ``run_ref`` (``--run-ref`` or ``null``);
* summary line: ``record`` = ``"summary"``, ``gates`` (the ordered names),
  ``started_at``, ``duration_seconds`` of the whole pass, ``exit_code`` (the
  first non-zero gate exit code, else 0), ``commit`` and ``run_ref``.

The exit status is that first non-zero gate exit code, else 0. A gate ended
by signal N is recorded as ``-N`` (``subprocess`` convention) and exits
``128 + N``; a ``make`` that cannot be started at all is recorded as 127.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

SCHEMA_VERSION = 1
MAKE_NOT_STARTED = 127


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def checked_commit(cwd: Path | None) -> str | None:
    """``git rev-parse HEAD`` of the checked tree, or ``None`` if unreadable."""

    try:
        completed = subprocess.run(
            ("git", "rev-parse", "HEAD"),
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    commit = completed.stdout.strip()
    return commit if completed.returncode == 0 and commit else None


def run_make_gate(make: str, gate: str, cwd: Path | None) -> int:
    """Run ``make <gate>`` unchanged and return its exit code."""

    try:
        return subprocess.run((make, gate), cwd=cwd, check=False).returncode
    except OSError:
        return MAKE_NOT_STARTED


def validate_gate(gate: str) -> str:
    """Accept a plain make target only; an option or assignment is not a gate."""

    if not gate or gate.startswith("-") or "=" in gate or any(c.isspace() for c in gate):
        raise argparse.ArgumentTypeError(f"not a plain make gate name: {gate!r}")
    return gate


def process_exit_status(exit_code: int) -> int:
    return 128 - exit_code if exit_code < 0 else exit_code


def run_gates(
    gates: Sequence[str],
    output: Path,
    *,
    run_ref: str | None = None,
    make: str = "make",
    cwd: Path | None = None,
    run_gate: Callable[[str, str, Path | None], int] = run_make_gate,
    read_commit: Callable[[Path | None], str | None] = checked_commit,
    wall_clock: Callable[[], str] = utc_now,
    monotonic: Callable[[], float] = time.monotonic,
) -> int:
    """Run every gate in order, append one line each plus a summary line,
    and return the first non-zero exit code (0 if all passed)."""

    if not gates:
        raise ValueError("at least one gate is required")
    for gate in gates:
        validate_gate(gate)
    commit = read_commit(cwd)
    output.parent.mkdir(parents=True, exist_ok=True)
    pass_started_at = wall_clock()
    pass_began = monotonic()
    first_failure = 0
    with output.open("a", encoding="utf-8") as sink:

        def append(record: dict) -> None:
            sink.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
            sink.flush()

        for gate in gates:
            started_at = wall_clock()
            began = monotonic()
            exit_code = run_gate(make, gate, cwd)
            duration = round(max(0.0, monotonic() - began), 6)
            if exit_code != 0 and first_failure == 0:
                first_failure = exit_code
            append(
                {
                    "schema_version": SCHEMA_VERSION,
                    "record": "gate",
                    "gate": gate,
                    "started_at": started_at,
                    "duration_seconds": duration,
                    "exit_code": exit_code,
                    "commit": commit,
                    "run_ref": run_ref,
                }
            )
        append(
            {
                "schema_version": SCHEMA_VERSION,
                "record": "summary",
                "gates": list(gates),
                "started_at": pass_started_at,
                "duration_seconds": round(max(0.0, monotonic() - pass_began), 6),
                "exit_code": first_failure,
                "commit": commit,
                "run_ref": run_ref,
            }
        )
    return first_failure


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run make gates in order and append their wall-clock timing as JSON lines."
    )
    parser.add_argument("--output", required=True, type=Path, help="JSONL file to append to")
    parser.add_argument("--run-ref", default=None, help="optional reference of this pass")
    parser.add_argument("--make", default="make", help="make executable (default: make)")
    parser.add_argument("--directory", type=Path, default=None, help="directory to run in")
    parser.add_argument("gates", nargs="+", type=validate_gate, help="make gates, in order")
    args = parser.parse_args(argv)
    exit_code = run_gates(
        args.gates,
        args.output,
        run_ref=args.run_ref,
        make=args.make,
        cwd=args.directory,
    )
    return process_exit_status(exit_code)


if __name__ == "__main__":
    sys.exit(main())
