#!/usr/bin/env python3
"""Baseline measurement for the hop-evidence-diagnostics package (slice 2).

Reads an archive root of recorded Runs and prints aggregate counts for the
three baseline metrics defined in
``docs/warm_storage/post-beta-planning/hop-evidence-diagnostics/
07-baseline-metric-definitions.adoc`` (reaction length, budget exhaustion with a
red gate, same-bytes status groups). That document is the definition; this file
follows it, and where they differ this file is the defect.

Read-only by construction:

* Every archive file is opened ``O_RDONLY | O_NOFOLLOW`` after an ``lstat`` check
  that it is a regular file; a symbolic link or a non-regular file is counted as
  unreadable and never opened. Directory walking does not follow links.
* Nothing is created, renamed or written under the archive root. The one lock
  taken is the shared advisory ``flock`` that ``hop_journal`` places on a journal
  while reading it, which writes nothing (it would wait for a live appender, and
  an archive has none). The report goes to standard output, or to one new file at a path the caller names
  *outside* the archive root (created exclusively, never overwritten).
* The report holds counts, shares and groupings by opaque index only. No Run
  text, task text, summary, diagnostic, hash, id, model name or path is read into
  the report; the only strings written are fixed reason codes and keys.

The layouts read are the ones ``src/workflow_coordinator`` writes today: the
Run snapshot through ``serialization.run_from_json`` and the Hop journal through
``hop_journal.read_hop_journal`` and ``hop_journal.hop_journal_facts``. This is
the one place those layouts are defined; nothing here re-implements them.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

try:
    from workflow_coordinator.hop_journal import (
        EVIDENCE_COMMAND_OBSERVED,
        HOP_JOURNAL_FILENAME,
        HopIdentity,
        HopJournalError,
        JournalError,
        hop_journal_facts,
        read_hop_journal,
    )
    from workflow_coordinator.reducer import BUDGET_EXHAUSTED_STOP_REASON
    from workflow_coordinator.serialization import run_from_json
except ImportError as error:  # pragma: no cover - environment, not behaviour
    raise SystemExit(
        "wfc_hed_baseline needs the workflow_coordinator package of this checkout "
        f"to be importable ({error})"
    ) from error

DEFINITIONS = "07-baseline-metric-definitions"
REPORT_SCHEMA_VERSION = 1

#: 04 section 8.3, "Population before any claim". Not tuned here.
MIN_RUNS = 10
MIN_COMMISSIONS = 3
MIN_MODELS = 2

RUN_FILENAME = "run.json"
EXECUTION_EVIDENCE_FILENAME = "execution-evidence.json"
CHECKOUTS_DIRNAME = "checkouts"

OUT_OF_SCOPE_METRICS = ("naming", "diff_relevance")

# Run classification reasons (07, "Run classification and exclusion").
REASON_RUN_JSON_MISSING = "run_json_missing"
REASON_RUN_JSON_UNPARSABLE = "run_json_unparsable"
REASON_JOURNAL_UNPARSABLE = "hop_journal_unparsable"
REASON_JOURNAL_INCONSISTENT = "hop_journal_inconsistent"
REASON_JOURNAL_HOP_NOT_IN_RUN = "journal_hop_not_in_run_json"
REASON_UNSAFE_PATH = "unsafe_path"
UNREADABLE_REASONS = (
    REASON_RUN_JSON_MISSING,
    REASON_RUN_JSON_UNPARSABLE,
    REASON_JOURNAL_UNPARSABLE,
    REASON_JOURNAL_INCONSISTENT,
    REASON_JOURNAL_HOP_NOT_IN_RUN,
    REASON_UNSAFE_PATH,
)

SITUATIONS = ("rerun_within_one_hop", "non_committing_hops", "multi_hop_other")
PAIRS = ("error_then_other", "fail_then_pass", "pass_then_fail", "other_pair")

CLOSED_BY_COMMIT = "closed_by_commit"
CLOSED_BY_STOP = "closed_by_stop"

MODEL_UNUSABLE_REASONS = ("absent", "unparsable", "no_model")


class Unreadable(Exception):
    """A Run whose files cannot be used; carries only a fixed reason code."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# --------------------------------------------------------------------------
# Safe, read-only file access.
# --------------------------------------------------------------------------


def _read_regular_file(path: Path) -> bytes:
    """The bytes of a regular, non-link file, opened for reading only.

    ``FileNotFoundError`` is left to the caller; a link or a non-regular file
    raises ``Unreadable(unsafe_path)`` without being opened.
    """

    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise Unreadable(REASON_UNSAFE_PATH)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        # ELOOP is what O_NOFOLLOW reports for a link swapped in after lstat.
        raise Unreadable(REASON_UNSAFE_PATH) from error
    try:
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(descriptor)
    return b"".join(chunks)


def _exists(path: Path) -> bool:
    """Whether anything is at ``path``, link or not, without following it."""

    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    return True


def _ensure_regular(path: Path) -> None:
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise Unreadable(REASON_UNSAFE_PATH)


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


# --------------------------------------------------------------------------
# One Run.
# --------------------------------------------------------------------------


@dataclass
class RunAnalysis:
    """Everything the report needs from one measured Run; no Run text."""

    commission: str
    models: tuple[str, ...]
    model_unusable: str | None
    hop_count: int
    non_pass_observation: bool
    red_hop_sequences: tuple[int, ...]
    reaction: tuple[str, int] | None
    stopped_budget_exhausted: bool
    #: ``True``/``False``: the last completed attempt is / is not red;
    #: ``None``: the Run has no completed attempt at any Hop.
    last_attempt_red: bool | None
    groups_total: int
    mixed_groups: tuple[tuple[str, tuple[str, ...]], ...]


@dataclass
class Candidate:
    """The outcome of reading one candidate directory."""

    classification: str  # measured | no_hop_journal | unreadable
    reason: str | None = None
    run_id: str | None = None
    rank: tuple[int, int, str] = (0, 0, "")
    analysis: RunAnalysis | None = None


def _model_facts(checkout: Path) -> tuple[tuple[str, ...], str | None]:
    """The models named by ``execution-evidence.json``, or why there are none.

    Used for grouping only, so a missing or unusable file never makes a Run
    unreadable; it is counted under a reason instead. Model names stay in memory
    and are replaced by an opaque index before anything is written.
    """

    path = checkout / EXECUTION_EVIDENCE_FILENAME
    if not _exists(path):
        return (), "absent"
    try:
        document = json.loads(_read_regular_file(path).decode("utf-8"))
    except (Unreadable, OSError, ValueError):
        return (), "unparsable"
    attempts = document.get("attempts") if isinstance(document, dict) else None
    if not isinstance(attempts, list):
        return (), "unparsable"
    models = sorted(
        {
            item["model"]
            for item in attempts
            if isinstance(item, dict) and isinstance(item.get("model"), str) and item["model"]
        }
    )
    if not models:
        return (), "no_model"
    return tuple(models), None


def _classify_group(
    observations: Sequence[tuple[int, str]], committed: dict[int, bool]
) -> tuple[str, tuple[str, ...]] | None:
    """(situation, pairs) of one same-bytes group, or ``None`` if not mixed."""

    statuses = [status for _, status in observations]
    if len(set(statuses)) < 2:
        return None
    sequences = sorted({sequence for sequence, _ in observations})
    if len(sequences) == 1:
        situation = "rerun_within_one_hop"
    elif all(not committed.get(sequence, False) for sequence in sequences[1:]):
        situation = "non_committing_hops"
    else:
        situation = "multi_hop_other"
    seen: set[str] = set()
    pairs: set[str] = set()
    for status in statuses:
        if status != "error" and "error" in seen:
            pairs.add("error_then_other")
        if status == "pass" and "fail" in seen:
            pairs.add("fail_then_pass")
        if status == "fail" and "pass" in seen:
            pairs.add("pass_then_fail")
        seen.add(status)
    if not pairs:
        pairs.add("other_pair")
    return situation, tuple(sorted(pairs))


def _reaction(sequences: Sequence[int], committed: dict[int, bool], first_red: int):
    """(closure, length) of M1 for the first red-gate Hop ``first_red``."""

    later = [sequence for sequence in sequences if sequence > first_red]
    for position, sequence in enumerate(later, start=1):
        if committed.get(sequence, False):
            return CLOSED_BY_COMMIT, position
    return CLOSED_BY_STOP, len(later)


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _analyse(run: Any, records: Sequence[Any], checkout: Path) -> RunAnalysis:
    hops = sorted(run.hops, key=lambda hop: hop.sequence)
    by_id = {hop.hop_id: hop for hop in hops}
    sequences = [hop.sequence for hop in hops]
    committed = {hop.sequence: bool(hop.actual_commits) for hop in hops}

    hop_ids: list[str] = []
    for record in records:
        hop_id = record.data.get("hop_id")
        if hop_id not in by_id:
            raise Unreadable(REASON_JOURNAL_HOP_NOT_IN_RUN)
        if hop_id not in hop_ids:
            hop_ids.append(hop_id)

    red_hops: list[int] = []
    non_pass_observation = False
    last_completed: tuple[int, int, bool] | None = None  # (hop seq, attempt, red)
    keyed: dict[tuple[str, str, str], list[tuple[tuple[int, int, int], int, str]]] = {}

    for hop_id in hop_ids:
        hop = by_id[hop_id]
        first = next(record for record in records if record.data.get("hop_id") == hop_id)
        identity = HopIdentity(
            run_id=str(first.data.get("run_id")),
            hop_id=hop_id,
            sequence=first.data.get("sequence"),
            invocation_id=str(first.data.get("invocation_id")),
        )
        if identity.run_id != run.run_id or identity.sequence != hop.sequence:
            raise Unreadable(REASON_JOURNAL_INCONSISTENT)
        try:
            facts = hop_journal_facts(records, identity=identity)
        except (HopJournalError, KeyError, TypeError, ValueError) as error:
            raise Unreadable(REASON_JOURNAL_INCONSISTENT) from error
        if facts is None:
            raise Unreadable(REASON_JOURNAL_INCONSISTENT)
        attempts = {attempt.attempt: attempt for attempt in facts.attempts}

        red_attempts: dict[int, bool] = {}
        for record in records:
            if record.data.get("hop_id") != hop_id or record.kind != EVIDENCE_COMMAND_OBSERVED:
                continue
            attempt_number = _as_int(record.data.get("attempt"))
            ordinal = _as_int(record.data.get("ordinal"))
            observation = record.data.get("observation")
            if attempt_number not in attempts or ordinal is None:
                raise Unreadable(REASON_JOURNAL_INCONSISTENT)
            if not isinstance(observation, dict):
                raise Unreadable(REASON_JOURNAL_INCONSISTENT)
            status = observation.get("status")
            name = observation.get("command_name")
            digest = observation.get("argv_digest")
            if not all(isinstance(item, str) and item for item in (status, name, digest)):
                raise Unreadable(REASON_JOURNAL_INCONSISTENT)
            if status != "pass":
                non_pass_observation = True
                red_attempts[attempt_number] = True
            keyed.setdefault((hop.end_head, name, digest), []).append(
                ((hop.sequence, attempt_number, ordinal), hop.sequence, status)
            )

        completed = [attempt for attempt in facts.attempts if attempt.completed]
        if completed:
            final = max(completed, key=lambda attempt: attempt.attempt)
            final_red = red_attempts.get(final.attempt, False)
            if final_red:
                red_hops.append(hop.sequence)
            if last_completed is None or hop.sequence > last_completed[0]:
                last_completed = (hop.sequence, final.attempt, final_red)

    red_hops.sort()
    reaction = _reaction(sequences, committed, red_hops[0]) if red_hops else None

    mixed: list[tuple[str, tuple[str, ...]]] = []
    for observations in keyed.values():
        ordered = [(sequence, status) for _, sequence, status in sorted(observations)]
        classified = _classify_group(ordered, committed)
        if classified is not None:
            mixed.append(classified)

    models, unusable = _model_facts(checkout)
    return RunAnalysis(
        commission=run.work_item_id,
        models=models,
        model_unusable=unusable,
        hop_count=len(hops),
        non_pass_observation=non_pass_observation,
        red_hop_sequences=tuple(red_hops),
        reaction=reaction,
        stopped_budget_exhausted=run.stop_reason == BUDGET_EXHAUSTED_STOP_REASON,
        last_attempt_red=None if last_completed is None else last_completed[2],
        groups_total=len(keyed),
        mixed_groups=tuple(mixed),
    )


def read_candidate(checkout: Path, relative: str) -> Candidate:
    """Read one candidate directory into exactly one classification."""

    run_path = checkout / RUN_FILENAME
    journal_path = checkout / HOP_JOURNAL_FILENAME
    journal_present = _exists(journal_path)
    try:
        if not _exists(run_path):
            raise Unreadable(REASON_RUN_JSON_MISSING)
        raw = _read_regular_file(run_path)
        try:
            run = run_from_json(raw.decode("utf-8"))
        except Exception as error:  # any refusal to parse makes the Run unreadable
            raise Unreadable(REASON_RUN_JSON_UNPARSABLE) from error
        if not journal_present:
            return Candidate(
                classification="no_hop_journal",
                run_id=run.run_id,
                rank=(run.hop_used, 0, relative),
            )
        _ensure_regular(journal_path)
        try:
            records = read_hop_journal(journal_path)
        except (JournalError, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise Unreadable(REASON_JOURNAL_UNPARSABLE) from error
        analysis = _analyse(run, records, checkout)
        return Candidate(
            classification="measured",
            run_id=run.run_id,
            rank=(run.hop_used, len(records), relative),
            analysis=analysis,
        )
    except Unreadable as error:
        return Candidate(classification="unreadable", reason=error.reason)
    except OSError:
        return Candidate(classification="unreadable", reason=REASON_UNSAFE_PATH)


# --------------------------------------------------------------------------
# The archive walk.
# --------------------------------------------------------------------------


def find_candidates(root: Path) -> tuple[list[tuple[Path, str]], int, int]:
    """(candidate directories, symbolic links in a candidate position, other dirs).

    A candidate is a direct child of a directory named ``checkouts`` that holds
    a ``run.json`` or a ``hop-journal.jsonl``. Links are never followed: a
    symbolic link in a candidate position is counted, not entered. The walk does
    not descend below a ``checkouts`` directory, so nothing inside a Run
    directory other than the three files named above is ever touched.
    """

    found: list[tuple[Path, str]] = []
    linked = 0
    other = 0
    for directory, subdirectories, files in os.walk(root, followlinks=False):
        subdirectories.sort()
        if os.path.basename(directory) != CHECKOUTS_DIRNAME:
            continue
        linked += sum(1 for name in files if (Path(directory) / name).is_symlink())
        for name in subdirectories:
            child = Path(directory) / name
            if child.is_symlink():
                linked += 1
            elif _exists(child / RUN_FILENAME) or _exists(child / HOP_JOURNAL_FILENAME):
                found.append((child, child.relative_to(root).as_posix()))
            else:
                other += 1
        subdirectories[:] = []
    return found, linked, other


# --------------------------------------------------------------------------
# Aggregation.
# --------------------------------------------------------------------------


def _share(count: int, of: int) -> dict[str, Any]:
    return {"count": count, "of": of, "share": None if of == 0 else round(count / of, 4)}


def _distribution(lengths: Iterable[int]) -> dict[str, Any]:
    ordered = sorted(lengths)
    histogram: dict[str, int] = {}
    for length in ordered:
        histogram[str(length)] = histogram.get(str(length), 0) + 1
    if not ordered:
        return {"runs": 0, "sum": 0, "min": None, "median": None, "max": None, "histogram": {}}
    return {
        "runs": len(ordered),
        "sum": sum(ordered),
        "min": ordered[0],
        "median": ordered[(len(ordered) - 1) // 2],
        "max": ordered[-1],
        "histogram": histogram,
    }


def _qualification(analyses: Sequence[RunAnalysis]) -> dict[str, Any]:
    commissions = {item.commission for item in analyses}
    models = {model for item in analyses for model in item.models}
    met = (
        len(analyses) >= MIN_RUNS
        and len(commissions) >= MIN_COMMISSIONS
        and len(models) >= MIN_MODELS
    )
    return {
        "runs": len(analyses),
        "distinct_commissions": len(commissions),
        "distinct_models": len(models),
        "threshold": {
            "min_runs": MIN_RUNS,
            "min_commissions": MIN_COMMISSIONS,
            "min_models": MIN_MODELS,
        },
        "threshold_met": met,
    }


def _statement(qualification: dict[str, Any]) -> str:
    if qualification["threshold_met"]:
        return (
            "The population meets the 04 section 8.3 threshold (at least "
            f"{MIN_RUNS} Runs, {MIN_COMMISSIONS} Commissions, {MIN_MODELS} models). "
            "That makes it large enough to be examined; it is not a benefit claim "
            "and not a result."
        )
    return (
        "The population is below the 04 section 8.3 threshold (at least "
        f"{MIN_RUNS} Runs, {MIN_COMMISSIONS} Commissions, {MIN_MODELS} models): "
        '"shipped, not qualified" applies.'
    )


def _group_block(items: Sequence[RunAnalysis]) -> dict[str, Any]:
    reactions = [item.reaction for item in items if item.reaction is not None]
    return {
        "runs_measured": len(items),
        "non_pass_observation_runs": sum(1 for item in items if item.non_pass_observation),
        "red_gate_runs": sum(1 for item in items if item.red_hop_sequences),
        CLOSED_BY_COMMIT: sum(1 for kind, _ in reactions if kind == CLOSED_BY_COMMIT),
        CLOSED_BY_STOP: sum(1 for kind, _ in reactions if kind == CLOSED_BY_STOP),
        "budget_exhausted_with_red_last_attempt": sum(
            1 for item in items if item.stopped_budget_exhausted and item.last_attempt_red is True
        ),
        "mixed_groups": sum(len(item.mixed_groups) for item in items),
        "pass_then_fail_groups": sum(
            1 for item in items for _, pairs in item.mixed_groups if "pass_then_fail" in pairs
        ),
    }


def _opaque_index(values: Iterable[str], prefix: str) -> dict[str, str]:
    return {value: f"{prefix}{number}" for number, value in enumerate(sorted(set(values)))}


def build_report(
    candidates: Sequence[Candidate], *, non_run_dirs: int, linked: int
) -> dict[str, Any]:
    unreadable = {reason: 0 for reason in UNREADABLE_REASONS}
    usable: list[Candidate] = []
    for candidate in candidates:
        if candidate.classification == "unreadable":
            unreadable[candidate.reason or REASON_UNSAFE_PATH] += 1
        else:
            usable.append(candidate)
    unreadable[REASON_UNSAFE_PATH] += linked

    # One Run per run_id: keep the snapshot with the most used Hops.
    kept: dict[str, Candidate] = {}
    duplicates = 0
    for candidate in sorted(usable, key=lambda item: item.rank):
        previous = kept.get(candidate.run_id or "")
        if previous is not None:
            duplicates += 1
        kept[candidate.run_id or ""] = candidate
    # ``sorted`` ascends, so the later (higher-ranked) candidate replaced the
    # earlier one above; ``duplicates`` counted each replaced one.
    no_journal = sum(1 for item in kept.values() if item.classification == "no_hop_journal")
    measured = [item.analysis for item in kept.values() if item.analysis is not None]

    non_pass = [item for item in measured if item.non_pass_observation]
    red = [item for item in measured if item.red_hop_sequences]
    commission_index = _opaque_index((item.commission for item in measured), "c")
    model_index = _opaque_index((model for item in measured for model in item.models), "m")

    # M1 -------------------------------------------------------------------
    reactions = [item.reaction for item in red if item.reaction is not None]
    by_commit = [length for kind, length in reactions if kind == CLOSED_BY_COMMIT]
    by_stop = [length for kind, length in reactions if kind == CLOSED_BY_STOP]

    # M2 -------------------------------------------------------------------
    exhausted = [item for item in measured if item.stopped_budget_exhausted]
    exhausted_known = [item for item in exhausted if item.last_attempt_red is not None]
    exhausted_red = [item for item in exhausted_known if item.last_attempt_red]

    # M3 -------------------------------------------------------------------
    table = {situation: {pair: 0 for pair in PAIRS} for situation in SITUATIONS}
    situation_counts = {situation: 0 for situation in SITUATIONS}
    pair_counts = {pair: 0 for pair in PAIRS}
    mixed_total = 0
    for item in measured:
        for situation, pairs in item.mixed_groups:
            mixed_total += 1
            situation_counts[situation] += 1
            for pair in pairs:
                pair_counts[pair] += 1
                table[situation][pair] += 1
    groups_total = sum(item.groups_total for item in measured)

    qualification_all = _qualification(non_pass)
    qualification_red = _qualification(red)

    unusable_models = {reason: 0 for reason in MODEL_UNUSABLE_REASONS}
    for item in measured:
        if item.model_unusable is not None:
            unusable_models[item.model_unusable] += 1

    pass_then_fail = pair_counts["pass_then_fail"]
    group_commissions = {
        index: _group_block([item for item in measured if item.commission == value])
        for value, index in commission_index.items()
    }
    group_models = {
        index: _group_block([item for item in measured if value in item.models])
        for value, index in model_index.items()
    }

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "definitions": {
            "document": DEFINITIONS,
            "out_of_scope_metrics": list(OUT_OF_SCOPE_METRICS),
        },
        "population": {
            "candidates_found": len(candidates) + linked,
            "non_run_checkout_dirs": non_run_dirs,
            "runs_read": len(kept),
            "runs_measured": len(measured),
            "runs_without_hop_journal": no_journal,
            "duplicate_run_id_excluded": duplicates,
            "unreadable_total": sum(unreadable.values()),
            "unreadable_by_reason": unreadable,
            "runs_with_non_pass_observation": len(non_pass),
            "runs_with_red_gate": len(red),
            "runs_with_unusable_model_by_reason": unusable_models,
            "qualification": {
                "non_pass_observation_runs": qualification_all,
                "red_gate_runs": qualification_red,
                "statement": _statement(qualification_all),
                "statement_for_red_gate_runs": _statement(qualification_red),
            },
        },
        "metrics": {
            "reaction_length": {
                "population": "measured Runs with at least one Hop whose last completed "
                "evidence attempt holds a non-pass observation",
                "runs": len(reactions),
                CLOSED_BY_COMMIT: _distribution(by_commit),
                CLOSED_BY_STOP: _distribution(by_stop),
                "exclusions": {},
            },
            "budget_exhaustion_with_red_gate": {
                "stopped_budget_exhausted": len(exhausted),
                "with_red_last_completed_attempt": len(exhausted_red),
                "share_of_measured_runs": _share(len(exhausted_red), len(measured)),
                "share_of_non_pass_observation_runs": _share(len(exhausted_red), len(non_pass)),
                "share_of_budget_exhausted_runs": _share(len(exhausted_red), len(exhausted_known)),
                "exclusions": {
                    "no_completed_evidence_attempt": len(exhausted) - len(exhausted_known)
                },
            },
            "same_bytes_status_groups": {
                "groups_total": groups_total,
                "groups_mixed": mixed_total,
                "runs_with_a_mixed_group": sum(1 for item in measured if item.mixed_groups),
                "by_situation": situation_counts,
                "by_pair": pair_counts,
                "situation_by_pair": table,
                "pass_then_fail_note": (
                    "No group holds a pass followed by a fail: the nondeterminism marker "
                    "of 02 question 6, as defined, has nothing to say on this population."
                    if pass_then_fail == 0
                    else None
                ),
                "exclusions": {},
            },
        },
        "groups": {
            "commissions": group_commissions,
            "models": group_models,
            "models_overlap": True,
        },
    }


# --------------------------------------------------------------------------
# Entry point.
# --------------------------------------------------------------------------


def measure(root: Path) -> dict[str, Any]:
    """The report for the archive at ``root``. Reads only."""

    found, linked, non_run = find_candidates(root)
    candidates = [read_candidate(path, relative) for path, relative in found]
    return build_report(candidates, non_run_dirs=non_run, linked=linked)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only baseline measurement over an archive root (hop-evidence-diagnostics "
            "slice 2). Prints aggregate counts as JSON."
        )
    )
    parser.add_argument("archive_root", type=Path, help="archive root to read; never written to")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="write the report to this new file, which must be outside the archive root",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    root = args.archive_root.resolve()
    if not root.is_dir():
        print(f"error: archive root is not a directory: {args.archive_root}", file=sys.stderr)
        return 2
    out_path: Path | None = None
    if args.out is not None:
        parent = args.out.resolve().parent
        out_path = parent / args.out.name
        if _is_inside(out_path, root) or out_path == root:
            print("error: --out must be outside the archive root", file=sys.stderr)
            return 2
        if not parent.is_dir() or _exists(out_path):
            print("error: --out must name a new file in an existing directory", file=sys.stderr)
            return 2
    report = measure(root)
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if out_path is None:
        sys.stdout.write(text)
        return 0
    descriptor = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
