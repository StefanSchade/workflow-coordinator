"""Synthetic-archive coverage for ``scripts/wfc_hed_baseline.py`` (HED slice 2).

Every archive here is built in ``tmp_path`` from the product's own writers
(``serialization.run_to_json``, ``hop_journal.HopJournalWriter``), so the layouts
the script reads are the ones ``src/`` writes. No test reads a real archive or
depends on this checkout's state. The definitions under test are those of
``docs/warm_storage/post-beta-planning/hop-evidence-diagnostics/
07-baseline-metric-definitions.adoc``.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import stat
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from tests.support import charge_hop, phase, profile, route, run_for
from workflow_coordinator.hop_journal import (
    HopIdentity,
    HopJournalWriter,
    hop_journal_path,
)
from workflow_coordinator.model import (
    Observation,
    RunStatus,
    UntrustedDiagnosticCapture,
)
from workflow_coordinator.reducer import BUDGET_EXHAUSTED_STOP_REASON
from workflow_coordinator.serialization import run_to_json

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location(
        "wfc_hed_baseline", ROOT / "scripts" / "wfc_hed_baseline.py"
    )
    module = importlib.util.module_from_spec(spec)
    # ``dataclass`` resolves its own module through ``sys.modules``.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


baseline = _load()

SENTINEL_SUMMARY = "SENTINEL-SUMMARY-TEXT"
SENTINEL_REF = "SENTINEL-EVIDENCE-REF"
SENTINEL_TAIL = "SENTINEL-DIAGNOSTIC-TAIL"
SENTINEL_COMMISSION = "WI-SENTINEL-COMMISSION"
SENTINEL_MODEL = "sentinel-model-name"


# --------------------------------------------------------------------------
# Synthetic archive builder.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Attempt:
    """One evidence attempt: (command_name, argv_digest, status) per command."""

    commands: tuple[tuple[str, str, str], ...]
    completed: bool = True


@dataclass(frozen=True)
class HopSpec:
    commits: bool = True
    attempts: tuple[Attempt, ...] = ()


def red(*, name: str = "check", digest: str = "d1") -> Attempt:
    return Attempt(((name, digest, "fail"),))


def green(*, name: str = "check", digest: str = "d1") -> Attempt:
    return Attempt(((name, digest, "pass"),))


def attempt(status: str, *, name: str = "check", digest: str = "d1", completed: bool = True):
    return Attempt(((name, digest, status),), completed=completed)


def _observation(status: str, name: str, digest: str) -> Observation:
    empty = "0" * 64
    return Observation(
        provider=name,
        status=status,
        command_name=name,
        command=("tool", "arg"),
        summary=SENTINEL_SUMMARY,
        artifact_ref=None,
        argv_digest=digest,
        authored_argv0="tool",
        timeout_seconds=10,
        cwd_policy="canonical-repository-root-v1",
        invocation_path="/usr/bin/tool",
        canonical_path="/usr/bin/tool",
        stat_fingerprint=None,
        environment_policy="coordinator-inherited-environment-v1",
        path_source="inherited",
        path_digest=empty,
        exit_code=0 if status == "pass" else 1,
        signal=None,
        error_class=None if status in {"pass", "fail"} else status,
        stdout_byte_count=0,
        stdout_sha256=empty,
        stdout_body_omitted=False,
        stderr_byte_count=0,
        stderr_sha256=empty,
        stderr_body_omitted=False,
        untrusted_diagnostic=(
            None
            if status == "pass"
            else UntrustedDiagnosticCapture(
                stdout_tail_base64=base64.b64encode(SENTINEL_TAIL.encode()).decode(),
                stdout_tail_truncated=False,
                stderr_tail_base64="",
                stderr_tail_truncated=False,
            )
        ),
    )


def _write_journal(checkout: Path, run, specs: tuple[HopSpec, ...]) -> None:
    for number, spec in enumerate(specs, start=1):
        hop = run.hops[number - 1]
        writer = HopJournalWriter(
            hop_journal_path(checkout),
            identity=HopIdentity(
                run_id=run.run_id,
                hop_id=hop.hop_id,
                sequence=hop.sequence,
                invocation_id=f"INV-{number}",
            ),
        )
        writer.record_hop_accepted(
            base_head=hop.base_head,
            phase="work",
            workflow_role="worker",
            result_contract_kind="work-result",
            result_contract_version=1,
            canonical_result="{}",
            returncode=0,
            timed_out=False,
            commit_plan=None,
        )
        writer.record_commit_observed(
            base_head=hop.base_head,
            end_head=hop.end_head,
            actual_commits=hop.actual_commits,
            changed_paths=("SENTINEL-PATH.txt",) if hop.actual_commits else (),
            commit_attempted=bool(hop.actual_commits),
            trusted_commit_error=None,
            anomalies=(),
        )
        for index, item in enumerate(spec.attempts, start=1):
            writer.record_evidence_attempt_started(
                attempt=index,
                head=hop.end_head,
                trigger="initial" if index == 1 else "resume",
                plan=[
                    {"command_name": name, "argv_digest": digest, "timeout_seconds": 10}
                    for name, digest, _ in item.commands
                ],
            )
            for ordinal, (name, digest, status) in enumerate(item.commands, start=1):
                writer.record_evidence_command_observed(
                    attempt=index,
                    ordinal=ordinal,
                    observation=_observation(status, name, digest),
                    boundary_error=None,
                )
            if item.completed:
                writer.record_evidence_attempt_completed(
                    attempt=index,
                    planned_command_count=len(item.commands),
                    observed_command_count=len(item.commands),
                )


def build_run(
    archive: Path,
    name: str,
    hops: tuple[HopSpec, ...],
    *,
    run_id: str | None = None,
    commission: str = "WI-1",
    models: tuple[str, ...] = ("model-a",),
    stop_reason: str | None = None,
    journal: bool = True,
) -> Path:
    """One Run laid out as the archiver does: ``<attempt>/run/checkouts/<name>/``."""

    workflow = profile({"work": phase({"done": route("complete")})})
    run = run_for(workflow, budget=max(len(hops), 1) + 5)
    run = replace(run, run_id=run_id or f"RUN-{name}", work_item_id=commission)
    for spec in hops:
        end = f"head-{run.hop_used + 1}" if spec.commits else run.current_head
        run, _ = charge_hop(run, end_head=end)
        marked = replace(run.hops[-1], summary=SENTINEL_SUMMARY, evidence_refs=(SENTINEL_REF,))
        # ``record_hop`` leaves the Run RUNNING; the next charge needs READY.
        run = replace(run, hops=(*run.hops[:-1], marked), status=RunStatus.READY)
    if stop_reason is not None:
        run = replace(run, status=RunStatus.STOPPED, stop_reason=stop_reason)
    checkout = archive / name / "run" / "checkouts" / "checkout-0"
    checkout.mkdir(parents=True)
    (checkout / "run.json").write_text(run_to_json(run), encoding="utf-8")
    if journal:
        _write_journal(checkout, run, hops)
    attempts = [{"hop_id": hop.hop_id, "model": model} for hop in run.hops for model in models]
    (checkout / "execution-evidence.json").write_text(
        json.dumps({"schema_version": 3, "attempts": attempts}), encoding="utf-8"
    )
    return checkout


def measure(archive: Path) -> dict:
    return baseline.measure(archive)


def _tree(root: Path) -> dict[str, tuple]:
    """Every entry under ``root`` with its type, mode, mtime and bytes."""

    snapshot: dict[str, tuple] = {}
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        content = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
        snapshot[path.relative_to(root).as_posix()] = (
            stat.S_IFMT(info.st_mode),
            stat.S_IMODE(info.st_mode),
            info.st_mtime_ns,
            content,
        )
    return snapshot


# --------------------------------------------------------------------------
# M1 -- reaction length
# --------------------------------------------------------------------------


def test_a_red_gate_followed_by_a_fix_closes_by_commit_after_one_hop(tmp_path: Path):
    build_run(tmp_path, "r1", (HopSpec(attempts=(red(),)), HopSpec(attempts=(green(),))))

    report = measure(tmp_path)

    population = report["population"]
    assert population["runs_measured"] == 1
    assert population["runs_with_non_pass_observation"] == 1
    assert population["runs_with_red_gate"] == 1
    reaction = report["metrics"]["reaction_length"]
    assert reaction["runs"] == 1
    assert reaction["closed_by_commit"]["histogram"] == {"1": 1}
    assert reaction["closed_by_commit"]["sum"] == 1
    assert reaction["closed_by_stop"]["runs"] == 0


def test_the_reaction_counts_every_hop_up_to_the_first_commit(tmp_path: Path):
    build_run(
        tmp_path,
        "r1",
        (
            HopSpec(attempts=(red(),)),
            HopSpec(commits=False, attempts=(red(),)),
            HopSpec(commits=False, attempts=(red(),)),
            HopSpec(attempts=(green(),)),
        ),
    )

    reaction = measure(tmp_path)["metrics"]["reaction_length"]

    assert reaction["closed_by_commit"]["histogram"] == {"3": 1}
    assert reaction["closed_by_stop"]["runs"] == 0


def test_a_run_that_stops_in_the_red_is_closed_by_stop_with_the_hops_after_the_gate(
    tmp_path: Path,
):
    build_run(
        tmp_path,
        "stopped",
        (
            HopSpec(attempts=(red(),)),
            HopSpec(commits=False, attempts=(red(),)),
            HopSpec(commits=False, attempts=(red(),)),
        ),
    )
    build_run(tmp_path, "last-hop-red", (HopSpec(attempts=(green(),)), HopSpec(attempts=(red(),))))

    reaction = measure(tmp_path)["metrics"]["reaction_length"]

    assert reaction["closed_by_commit"]["runs"] == 0
    assert reaction["closed_by_stop"]["runs"] == 2
    assert reaction["closed_by_stop"]["histogram"] == {"0": 1, "2": 1}
    assert reaction["closed_by_stop"]["min"] == 0
    assert reaction["closed_by_stop"]["max"] == 2


def test_a_red_attempt_superseded_inside_its_hop_is_not_a_red_gate(tmp_path: Path):
    build_run(tmp_path, "r1", (HopSpec(attempts=(red(), green())), HopSpec()))

    population = measure(tmp_path)["population"]

    assert population["runs_with_non_pass_observation"] == 1
    assert population["runs_with_red_gate"] == 0


def test_an_unfinished_later_attempt_does_not_replace_the_last_completed_one(tmp_path: Path):
    build_run(
        tmp_path,
        "r1",
        (HopSpec(attempts=(red(), attempt("pass", completed=False))), HopSpec()),
    )

    population = measure(tmp_path)["population"]

    assert population["runs_with_red_gate"] == 1


def test_only_the_first_red_gate_starts_the_reaction(tmp_path: Path):
    build_run(
        tmp_path,
        "r1",
        (
            HopSpec(attempts=(red(),)),
            HopSpec(attempts=(red(),)),
            HopSpec(attempts=(red(),)),
        ),
    )

    reaction = measure(tmp_path)["metrics"]["reaction_length"]

    assert reaction["runs"] == 1
    assert reaction["closed_by_commit"]["histogram"] == {"1": 1}


def test_a_passing_prefix_of_a_longer_plan_holds_no_non_pass_observation(tmp_path: Path):
    build_run(tmp_path, "r1", (HopSpec(attempts=(green(),)),))

    population = measure(tmp_path)["population"]

    assert population["runs_with_non_pass_observation"] == 0
    assert population["runs_with_red_gate"] == 0


# --------------------------------------------------------------------------
# M2 -- budget exhaustion with a red gate
# --------------------------------------------------------------------------


def test_exhaustion_with_a_red_last_attempt_is_counted(tmp_path: Path):
    build_run(
        tmp_path,
        "red-last",
        (HopSpec(attempts=(green(),)), HopSpec(attempts=(red(),))),
        stop_reason=BUDGET_EXHAUSTED_STOP_REASON,
    )

    budget = measure(tmp_path)["metrics"]["budget_exhaustion_with_red_gate"]

    assert budget["stopped_budget_exhausted"] == 1
    assert budget["with_red_last_completed_attempt"] == 1
    assert budget["share_of_measured_runs"] == {"count": 1, "of": 1, "share": 1.0}
    assert budget["share_of_budget_exhausted_runs"] == {"count": 1, "of": 1, "share": 1.0}


def test_exhaustion_after_a_green_last_attempt_and_a_red_run_that_stopped_otherwise_do_not_count(
    tmp_path: Path,
):
    build_run(
        tmp_path,
        "green-last",
        (HopSpec(attempts=(red(),)), HopSpec(attempts=(green(),))),
        stop_reason=BUDGET_EXHAUSTED_STOP_REASON,
    )
    build_run(
        tmp_path,
        "red-other-stop",
        (HopSpec(attempts=(red(),)),),
        stop_reason="some_other_stop",
    )

    budget = measure(tmp_path)["metrics"]["budget_exhaustion_with_red_gate"]

    assert budget["stopped_budget_exhausted"] == 1
    assert budget["with_red_last_completed_attempt"] == 0
    assert budget["share_of_measured_runs"]["of"] == 2
    assert budget["share_of_measured_runs"]["share"] == 0.0


def test_the_last_completed_attempt_is_the_last_hop_that_has_one(tmp_path: Path):
    # The last Hop owes no evidence, so the last completed attempt is the red
    # one of the Hop before it.
    build_run(
        tmp_path,
        "r1",
        (HopSpec(attempts=(red(),)), HopSpec(commits=False)),
        stop_reason=BUDGET_EXHAUSTED_STOP_REASON,
    )

    budget = measure(tmp_path)["metrics"]["budget_exhaustion_with_red_gate"]

    assert budget["with_red_last_completed_attempt"] == 1


def test_exhaustion_without_any_completed_attempt_is_excluded_and_counted(tmp_path: Path):
    build_run(
        tmp_path,
        "r1",
        (HopSpec(attempts=(attempt("fail", completed=False),)),),
        stop_reason=BUDGET_EXHAUSTED_STOP_REASON,
    )

    budget = measure(tmp_path)["metrics"]["budget_exhaustion_with_red_gate"]

    assert budget["stopped_budget_exhausted"] == 1
    assert budget["with_red_last_completed_attempt"] == 0
    assert budget["exclusions"] == {"no_completed_evidence_attempt": 1}
    assert budget["share_of_budget_exhausted_runs"] == {"count": 0, "of": 0, "share": None}


# --------------------------------------------------------------------------
# M3 -- same-bytes status groups
# --------------------------------------------------------------------------

PAIR_CASES = [
    # (first status, later status, expected pair row)
    ("error", "fail", "error_then_other"),
    ("error", "pass", "error_then_other"),
    ("fail", "pass", "fail_then_pass"),
    ("pass", "fail", "pass_then_fail"),
    ("pass", "error", "other_pair"),
    ("fail", "error", "other_pair"),
]


@pytest.mark.parametrize(("first", "later", "pair"), PAIR_CASES)
def test_a_rerun_within_one_hop_is_a_mixed_group_of_the_matching_pair(
    tmp_path: Path, first: str, later: str, pair: str
):
    build_run(tmp_path, "r1", (HopSpec(attempts=(attempt(first), attempt(later))),))

    groups = measure(tmp_path)["metrics"]["same_bytes_status_groups"]

    assert groups["groups_total"] == 1
    assert groups["groups_mixed"] == 1
    assert groups["runs_with_a_mixed_group"] == 1
    assert groups["by_situation"] == {
        "rerun_within_one_hop": 1,
        "non_committing_hops": 0,
        "multi_hop_other": 0,
    }
    assert {key: value for key, value in groups["by_pair"].items() if value} == {pair: 1}
    assert groups["situation_by_pair"]["rerun_within_one_hop"][pair] == 1


@pytest.mark.parametrize(("first", "later", "pair"), PAIR_CASES)
def test_hops_that_commit_nothing_share_a_key_and_form_a_mixed_group(
    tmp_path: Path, first: str, later: str, pair: str
):
    build_run(
        tmp_path,
        "r1",
        (
            HopSpec(attempts=(attempt(first),)),
            HopSpec(commits=False, attempts=(attempt(later),)),
        ),
    )

    groups = measure(tmp_path)["metrics"]["same_bytes_status_groups"]

    assert groups["groups_mixed"] == 1
    assert groups["by_situation"]["non_committing_hops"] == 1
    assert groups["situation_by_pair"]["non_committing_hops"][pair] == 1


def test_a_committing_hop_moves_end_head_so_it_forms_no_group_with_its_predecessor(
    tmp_path: Path,
):
    build_run(
        tmp_path,
        "r1",
        (HopSpec(attempts=(attempt("pass"),)), HopSpec(attempts=(attempt("fail"),))),
    )

    groups = measure(tmp_path)["metrics"]["same_bytes_status_groups"]

    assert groups["groups_total"] == 2
    assert groups["groups_mixed"] == 0


def test_the_same_status_twice_and_different_commands_are_not_mixed(tmp_path: Path):
    build_run(
        tmp_path,
        "r1",
        (
            HopSpec(
                attempts=(
                    Attempt((("check", "d1", "fail"), ("lint", "d2", "pass"))),
                    Attempt((("check", "d1", "fail"), ("lint", "d2", "pass"))),
                )
            ),
            HopSpec(commits=False, attempts=(Attempt((("check", "d9", "pass"),)),)),
        ),
    )

    groups = measure(tmp_path)["metrics"]["same_bytes_status_groups"]

    # (head, check, d1), (head, lint, d2) and, on the same head, (head, check, d9).
    assert groups["groups_total"] == 3
    assert groups["groups_mixed"] == 0


def test_a_group_may_fit_several_pairs_and_the_note_for_zero_pass_then_fail_is_conditional(
    tmp_path: Path,
):
    build_run(
        tmp_path,
        "r1",
        (HopSpec(attempts=(attempt("fail"), attempt("pass"), attempt("fail"))),),
    )
    with_pair = measure(tmp_path)["metrics"]["same_bytes_status_groups"]

    assert with_pair["groups_mixed"] == 1
    assert with_pair["by_pair"]["fail_then_pass"] == 1
    assert with_pair["by_pair"]["pass_then_fail"] == 1
    assert with_pair["pass_then_fail_note"] is None

    other = tmp_path / "other"
    other.mkdir()
    build_run(other, "r1", (HopSpec(attempts=(attempt("fail"), attempt("pass"))),))
    without = measure(other)["metrics"]["same_bytes_status_groups"]

    assert without["by_pair"]["pass_then_fail"] == 0
    assert "nothing to say" in without["pass_then_fail_note"]


def test_group_classification_separates_a_later_commit_from_a_non_committing_hop():
    observations = [(1, "pass"), (2, "fail")]

    assert baseline._classify_group(observations, {1: True, 2: False}) == (
        "non_committing_hops",
        ("pass_then_fail",),
    )
    assert baseline._classify_group(observations, {1: True, 2: True}) == (
        "multi_hop_other",
        ("pass_then_fail",),
    )
    assert baseline._classify_group([(1, "fail"), (1, "fail")], {1: True}) is None


def test_groups_are_formed_inside_one_run_only(tmp_path: Path):
    # The same end_head names ("head-1"), command and digest appear in two Runs.
    build_run(tmp_path, "a", (HopSpec(attempts=(attempt("pass"),)),))
    build_run(tmp_path, "b", (HopSpec(attempts=(attempt("fail"),)),))

    groups = measure(tmp_path)["metrics"]["same_bytes_status_groups"]

    assert groups["groups_total"] == 2
    assert groups["groups_mixed"] == 0


# --------------------------------------------------------------------------
# Unreadable Runs and Run classification
# --------------------------------------------------------------------------


def _healthy(archive: Path, name: str = "ok") -> Path:
    return build_run(archive, name, (HopSpec(attempts=(red(),)), HopSpec()))


def test_a_run_whose_files_do_not_parse_is_unreadable_with_its_reason(tmp_path: Path):
    archive = tmp_path / "archive"
    _healthy(archive)

    corrupt_journal = _healthy(archive, "corrupt-journal")
    path = corrupt_journal / "hop-journal.jsonl"
    data = bytearray(path.read_bytes())
    data[100] ^= 0x01
    path.write_bytes(bytes(data))

    bad_run = _healthy(archive, "bad-run-json")
    (bad_run / "run.json").write_text("{not json", encoding="utf-8")

    no_run = _healthy(archive, "no-run-json")
    (no_run / "run.json").unlink()

    # A journal of another Run (same Hop ids, different Run id) beside this run.json.
    foreign = _healthy(archive, "foreign-run")
    other = build_run(tmp_path / "scratch", "x", (HopSpec(), HopSpec(attempts=(red(),))))
    (foreign / "hop-journal.jsonl").write_bytes((other / "hop-journal.jsonl").read_bytes())

    population = measure(archive)["population"]

    assert population["runs_measured"] == 1
    assert population["unreadable_by_reason"] == {
        "run_json_missing": 1,
        "run_json_unparsable": 1,
        "hop_journal_unparsable": 1,
        "hop_journal_inconsistent": 1,
        "journal_hop_not_in_run_json": 0,
        "unsafe_path": 0,
    }
    assert population["unreadable_total"] == 4
    assert population["candidates_found"] == 5


def test_a_journal_naming_a_hop_the_run_does_not_hold_is_unreadable(tmp_path: Path):
    archive = tmp_path / "archive"
    shorter = _healthy(archive)
    run_id = json.loads((shorter / "run.json").read_text(encoding="utf-8"))["run_id"]
    # The journal of a three-Hop Run of the same id beside a run.json of two Hops.
    longer = build_run(tmp_path / "scratch", "y", (HopSpec(), HopSpec(), HopSpec()), run_id=run_id)
    (shorter / "hop-journal.jsonl").write_bytes((longer / "hop-journal.jsonl").read_bytes())

    population = measure(archive)["population"]

    assert population["unreadable_by_reason"]["journal_hop_not_in_run_json"] == 1
    assert population["runs_measured"] == 0


def test_a_symbolic_link_is_never_followed_and_is_counted_unsafe(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    real = _healthy(outside, "real")
    archive = tmp_path / "archive"
    linked_file = _healthy(archive, "linked-file")
    (linked_file / "run.json").unlink()
    (linked_file / "run.json").symlink_to(real / "run.json")
    linked_dir_parent = archive / "linked-dir" / "run" / "checkouts"
    linked_dir_parent.mkdir(parents=True)
    (linked_dir_parent / "checkout-0").symlink_to(real, target_is_directory=True)

    population = measure(archive)["population"]

    assert population["unreadable_by_reason"]["unsafe_path"] == 2
    assert population["runs_measured"] == 0
    assert population["candidates_found"] == 2


def test_a_run_without_a_journal_is_read_but_excluded_from_every_metric(tmp_path: Path):
    build_run(tmp_path, "old", (HopSpec(), HopSpec()), journal=False)
    _healthy(tmp_path)

    report = measure(tmp_path)

    population = report["population"]
    assert population["runs_read"] == 2
    assert population["runs_without_hop_journal"] == 1
    assert population["runs_measured"] == 1
    assert population["unreadable_total"] == 0


def test_a_checkout_directory_with_neither_file_is_counted_and_is_not_a_run(tmp_path: Path):
    _healthy(tmp_path)
    (tmp_path / "x" / "run" / "checkouts" / "empty").mkdir(parents=True)

    population = measure(tmp_path)["population"]

    assert population["non_run_checkout_dirs"] == 1
    assert population["candidates_found"] == 1


def test_one_run_archived_twice_is_counted_once_with_the_longer_snapshot_kept(tmp_path: Path):
    build_run(tmp_path, "early", (HopSpec(attempts=(red(),)),), run_id="RUN-SAME")
    build_run(
        tmp_path,
        "late",
        (HopSpec(attempts=(red(),)), HopSpec(attempts=(green(),))),
        run_id="RUN-SAME",
    )

    report = measure(tmp_path)

    assert report["population"]["runs_measured"] == 1
    assert report["population"]["duplicate_run_id_excluded"] == 1
    assert report["metrics"]["reaction_length"]["closed_by_commit"]["histogram"] == {"1": 1}


# --------------------------------------------------------------------------
# Population statement and threshold
# --------------------------------------------------------------------------


def _red_population(archive: Path, *, runs: int, commissions: int, models: int) -> None:
    for number in range(runs):
        build_run(
            archive,
            f"r{number}",
            (HopSpec(attempts=(red(),)), HopSpec(attempts=(green(),))),
            commission=f"WI-{number % commissions}",
            models=tuple(f"model-{(number + step) % models}" for step in range(models)),
        )


def test_the_threshold_is_met_exactly_at_ten_runs_three_commissions_two_models(
    tmp_path: Path,
):
    _red_population(tmp_path, runs=10, commissions=3, models=2)

    qualification = measure(tmp_path)["population"]["qualification"]

    block = qualification["non_pass_observation_runs"]
    assert (block["runs"], block["distinct_commissions"], block["distinct_models"]) == (10, 3, 2)
    assert block["threshold_met"] is True
    assert qualification["red_gate_runs"]["threshold_met"] is True
    assert "not a benefit claim" in qualification["statement"]
    assert "shipped, not qualified" not in qualification["statement"]


@pytest.mark.parametrize(
    ("runs", "commissions", "models"),
    [(9, 3, 2), (10, 2, 2), (10, 3, 1), (0, 1, 1)],
)
def test_below_any_part_of_the_threshold_shipped_not_qualified_applies(
    tmp_path: Path, runs: int, commissions: int, models: int
):
    _red_population(tmp_path, runs=runs, commissions=commissions, models=models)

    qualification = measure(tmp_path)["population"]["qualification"]

    assert qualification["non_pass_observation_runs"]["threshold_met"] is False
    assert '"shipped, not qualified" applies' in qualification["statement"]
    assert qualification["non_pass_observation_runs"]["threshold"] == {
        "min_runs": 10,
        "min_commissions": 3,
        "min_models": 2,
    }


def test_runs_without_a_non_pass_observation_do_not_count_toward_the_threshold(
    tmp_path: Path,
):
    _red_population(tmp_path, runs=9, commissions=3, models=2)
    for number in range(5):
        build_run(tmp_path, f"green{number}", (HopSpec(attempts=(green(),)),))

    population = measure(tmp_path)["population"]

    assert population["runs_measured"] == 14
    assert population["runs_with_non_pass_observation"] == 9
    assert population["qualification"]["non_pass_observation_runs"]["threshold_met"] is False


def test_a_run_with_an_unusable_model_file_is_counted_by_reason_and_stays_measured(
    tmp_path: Path,
):
    absent = _healthy(tmp_path, "absent")
    (absent / "execution-evidence.json").unlink()
    broken = _healthy(tmp_path, "broken")
    (broken / "execution-evidence.json").write_text("not json", encoding="utf-8")
    nameless = _healthy(tmp_path, "nameless")
    (nameless / "execution-evidence.json").write_text('{"attempts": []}', encoding="utf-8")

    population = measure(tmp_path)["population"]

    assert population["runs_measured"] == 3
    assert population["runs_with_unusable_model_by_reason"] == {
        "absent": 1,
        "unparsable": 1,
        "no_model": 1,
    }
    assert population["qualification"]["non_pass_observation_runs"]["distinct_models"] == 0


# --------------------------------------------------------------------------
# Groupings by opaque index
# --------------------------------------------------------------------------


def test_commissions_and_models_are_reported_by_opaque_index_only(tmp_path: Path):
    build_run(
        tmp_path,
        "a",
        (HopSpec(attempts=(red(),)), HopSpec()),
        commission=SENTINEL_COMMISSION,
        models=(SENTINEL_MODEL, "second-model"),
    )
    build_run(
        tmp_path,
        "b",
        (HopSpec(attempts=(green(),)),),
        commission="WI-OTHER",
        models=("second-model",),
    )

    report = measure(tmp_path)

    commissions = report["groups"]["commissions"]
    models = report["groups"]["models"]
    assert sorted(commissions) == ["c0", "c1"]
    assert sorted(models) == ["m0", "m1"]
    assert report["groups"]["models_overlap"] is True
    assert sum(block["runs_measured"] for block in commissions.values()) == 2
    # The Run with two models is counted under each, so the model groups overlap.
    assert sum(block["runs_measured"] for block in models.values()) == 3
    assert sum(block["red_gate_runs"] for block in commissions.values()) == 1
    assert sum(block["red_gate_runs"] for block in models.values()) == 2
    text = json.dumps(report)
    for name in (SENTINEL_COMMISSION, SENTINEL_MODEL, "second-model", "WI-OTHER"):
        assert name not in text


def test_the_report_holds_no_run_text_path_or_identifier(tmp_path: Path):
    archive = tmp_path / "archive-with-a-distinctive-name"
    build_run(
        archive,
        "r1",
        (
            HopSpec(attempts=(red(name="SENTINEL-CMD", digest="SENTINEL-DIGEST"), green())),
            HopSpec(commits=False, attempts=(red(name="SENTINEL-CMD", digest="SENTINEL-DIGEST"),)),
        ),
        commission=SENTINEL_COMMISSION,
        models=(SENTINEL_MODEL,),
        run_id="RUN-SENTINEL-RUN-ID",
    )

    text = json.dumps(measure(archive))

    for forbidden in (
        SENTINEL_SUMMARY,
        SENTINEL_REF,
        SENTINEL_TAIL,
        base64.b64encode(SENTINEL_TAIL.encode()).decode(),
        SENTINEL_COMMISSION,
        SENTINEL_MODEL,
        "RUN-SENTINEL-RUN-ID",
        "SENTINEL-PATH",
        "archive-with-a-distinctive-name",
        "checkout-0",
        str(tmp_path),
        "head-1",
        "SENTINEL-CMD",
        "SENTINEL-DIGEST",
    ):
        assert forbidden not in text


def test_the_report_names_the_out_of_scope_metrics(tmp_path: Path):
    report = measure(tmp_path)

    assert report["definitions"]["out_of_scope_metrics"] == ["naming", "diff_relevance"]
    assert report["population"]["candidates_found"] == 0
    assert report["population"]["runs_read"] == 0


# --------------------------------------------------------------------------
# Read-only guarantee
# --------------------------------------------------------------------------


def _archive_for_read_only_tests(base: Path) -> Path:
    archive = base / "archive"
    _healthy(archive, "one")
    build_run(
        archive,
        "two",
        (HopSpec(attempts=(attempt("pass"),)), HopSpec(commits=False, attempts=(attempt("fail"),))),
    )
    broken = _healthy(archive, "three")
    data = bytearray((broken / "hop-journal.jsonl").read_bytes())
    data[100] ^= 0x01
    (broken / "hop-journal.jsonl").write_bytes(bytes(data))
    (archive / "stray-file.txt").write_text("not a run", encoding="utf-8")
    return archive


def test_the_archive_tree_is_byte_and_metadata_identical_after_a_run(tmp_path: Path, capsys):
    archive = _archive_for_read_only_tests(tmp_path)
    before = _tree(archive)

    assert baseline.main([str(archive)]) == 0

    assert _tree(archive) == before
    assert json.loads(capsys.readouterr().out)["population"]["runs_measured"] == 2


def test_a_write_protected_archive_is_measured_without_a_write_attempt(tmp_path: Path):
    archive = _archive_for_read_only_tests(tmp_path)
    paths = sorted(archive.rglob("*"), reverse=True)
    for path in paths:
        path.chmod(0o555 if path.is_dir() else 0o444)
    archive.chmod(0o555)
    try:
        report = measure(archive)
    finally:
        archive.chmod(0o755)
        for path in reversed(paths):
            path.chmod(0o755 if path.is_dir() else 0o644)

    assert report["population"]["runs_measured"] == 2


def test_no_archive_file_is_opened_for_writing_and_nothing_is_mutated(tmp_path: Path, monkeypatch):
    archive = _archive_for_read_only_tests(tmp_path)
    root = archive.resolve()
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    seen: list[str] = []
    real_open = os.open

    def spy(path, flags, *args, **kwargs):
        if Path(os.fsdecode(path)).resolve().is_relative_to(root):
            assert flags & write_flags == 0, f"opened for writing: {flags}"
            seen.append(os.fsdecode(path))
        return real_open(path, flags, *args, **kwargs)

    mutations = (
        "mkdir",
        "rmdir",
        "unlink",
        "remove",
        "rename",
        "replace",
        "chmod",
        "utime",
        "truncate",
    )
    for name in mutations:

        def refuse(*args, _name=name, **kwargs):
            raise AssertionError(f"os.{_name} called during a read-only measurement")

        monkeypatch.setattr(os, name, refuse)
    monkeypatch.setattr(os, "open", spy)

    try:
        measure(archive)
    finally:
        monkeypatch.undo()

    assert seen, "the spy saw no archive file being opened"


def test_the_report_is_written_only_to_a_new_path_outside_the_archive_root(tmp_path: Path, capsys):
    archive = _archive_for_read_only_tests(tmp_path)
    before = _tree(archive)
    elsewhere = tmp_path / "reports"
    elsewhere.mkdir()

    assert baseline.main([str(archive), "--out", str(elsewhere / "report.json")]) == 0
    assert capsys.readouterr().out == ""
    written = json.loads((elsewhere / "report.json").read_text(encoding="utf-8"))
    assert written["population"]["runs_measured"] == 2
    assert _tree(archive) == before

    # Refuses to overwrite, and refuses any path at or under the archive root.
    assert baseline.main([str(archive), "--out", str(elsewhere / "report.json")]) == 2
    assert baseline.main([str(archive), "--out", str(archive / "report.json")]) == 2
    assert baseline.main([str(archive), "--out", str(archive / "run" / "new.json")]) == 2
    assert baseline.main([str(archive), "--out", str(archive)]) == 2
    assert baseline.main([str(archive), "--out", str(elsewhere / "missing-dir" / "r.json")]) == 2
    assert _tree(archive) == before
    assert not (archive / "report.json").exists()


def test_an_archive_root_that_is_not_a_directory_is_refused(tmp_path: Path, capsys):
    assert baseline.main([str(tmp_path / "nowhere")]) == 2
    assert "not a directory" in capsys.readouterr().err
