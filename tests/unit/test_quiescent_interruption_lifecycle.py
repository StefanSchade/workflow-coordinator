"""O10B, WI-WFC-BETA2-O10B-001: `wfc resume` for the proven-quiescent
post-dispatch interruption, and `wfc resume --preview`.

Reproduces, structurally, the stop shape the friction log records (an
invocation interrupted after its dispatch marker existed: one charged
``uncertain_dispatch`` Hop, ``reconcile_required``, the marker still in
place) and asserts the whole contract of the class: it recovers the
identical Run with the interrupted Hop still charged and never replayed, it
retires exactly the already-reconciled predecessor marker, every predicate
element violated one at a time refuses by name and changes nothing, the
preview changes nothing at all, the recovery is visible on
status/report/audit, and no other stop class's behaviour changes.

Uses the same fake-engine fixture pattern as
``test_mechanical_recovery_lifecycle.py``; the per-element violations are
driven by the fixture's own ``WFC_FAKE_ENGINE_INTERRUPTION_*`` variables so
the Run shape stays the one the fixture writes rather than a hand-edited one
wherever that is possible.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from io import StringIO
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.frontdoor import journal as J
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.audit import project_audit
from workflow_coordinator.frontdoor.cli import main as cli_main
from workflow_coordinator.frontdoor.report import build_report
from workflow_coordinator.persistence import write_run_snapshot
from workflow_coordinator.serialization import load_run

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bp4"
FAKE_PROVIDER = FIXTURES / "fake_provider.py"
FAKE_ENGINE = FIXTURES / "fake_engine.py"

pytestmark = [pytest.mark.ftr("FTR-WFC-ATOMIC-HOP-RECOVERY")]

_INTERRUPTION_ENVIRONMENT = (
    "WFC_FAKE_ENGINE_MODE", "WFC_FAKE_ENGINE_CONTINUE_MODE",
    "WFC_FAKE_ENGINE_RUN_ID", "WFC_FAKE_ENGINE_DIRTY_FILE",
    "WFC_FAKE_ENGINE_INTERRUPTION_HOP_ID", "WFC_FAKE_ENGINE_INTERRUPTION_COMMITS",
    "WFC_FAKE_ENGINE_INTERRUPTION_ANCHOR", "WFC_FAKE_ENGINE_INTERRUPTION_ROLE",
    "WFC_FAKE_ENGINE_INTERRUPTION_ANOMALIES", "WFC_FAKE_ENGINE_INTERRUPTION_NO_MARKER",
    "WFC_FAKE_ENGINE_INTERRUPTION_MARKER_HOP_ID",
    "WFC_FAKE_ENGINE_INTERRUPTION_RECONCILE_REASON",
    "WFC_FAKE_ENGINE_MECHANICAL_STOP_REASON",
)


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _restore_engine_command():
    original = L._ENGINE_COMMAND
    yield
    L._ENGINE_COMMAND = original


@pytest.fixture(autouse=True)
def _clear_fake_engine_env():
    yield
    for name in _INTERRUPTION_ENVIRONMENT:
        os.environ.pop(name, None)


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home / "wfc"


@pytest.fixture
def evidence_path(tmp_path: Path) -> Path:
    return tmp_path / "evidence"


@pytest.fixture
def repository(tmp_path: Path, evidence_path: Path) -> Path:
    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks" / "check.sh"
    check.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable consumer repository")

    assert cli_main([
        "init", "--repository", str(repo), "--scope-ceiling", "src", "--boundary", "direct",
        "--evidence-repository", str(evidence_path),
    ]) == 0
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repo


def _write_request(repository: Path, path: Path) -> Path:
    head = git(repository, "rev-parse", "HEAD")
    data = {
        "schema_version": 1, "commission_id": "wfc-interruption", "work_item_id": "WI-INTERRUPTION",
        "authority_source": "test authorizes this bounded lifecycle.",
        "program": {"id": "simple", "revision": "v1"},
        "task": {
            "title": "interruption task", "body": "exercise quiescent-interruption recovery",
            "acceptance": "task-check passes", "withheld_authority": "none beyond scope",
            "escalation_default": "stop on ambiguity",
        },
        "scope": ["src"], "personas": {"worker": "Bounded worker persona."},
        "evidence": {"argv": ["sh", "checks/check.sh"], "timeout_seconds": 60},
        "max_autonomous_hops": 3, "durable_artifacts": {},
        "guidance": {"path": "GUIDANCE.md", "source_commit": head},
    }
    path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


# Phase-keyed, like every execution input: simple@v1's one executing phase.
# Unchanged effective binding, so the recovered Run is still the identical Run.
_OVERRIDES = {"implement": {"adapter": "codex_cli", "model": "fixture-model", "reasoning": "medium"}}


def _interrupted_run(repository: Path, tmp_path: Path, **environment: str) -> L.LifecycleResult:
    """Drive the fake engine to the recorded post-dispatch interruption shape."""

    os.environ["WFC_FAKE_ENGINE_MODE"] = "interrupted_reconcile_required"
    for name, value in environment.items():
        os.environ[name] = value
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    request_path = _write_request(repository, tmp_path / "request.yaml")
    result = L.run_lifecycle(L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
        target_dir=None, overrides=_OVERRIDES, executable=str(FAKE_PROVIDER),
        hop_timeout_seconds=60.0, confirm=lambda a, b: True,
    ))
    assert result.classification == "reconcile_required", result.message
    return result


def _checkout_dir_and_journal(repository: Path) -> tuple[Path, J.Journal]:
    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    return checkout_dir, J.Journal(checkout_dir / "journal.jsonl")


def _run_json_path(result: L.LifecycleResult) -> Path:
    return Path(result.checkout_state_root) / "run.json"


def _marker_path(result: L.LifecycleResult) -> Path:
    return Path(result.checkout_state_root) / "dispatch.json"


# --------------------------------------------------------------------------
# The admitted class, end to end.
# --------------------------------------------------------------------------

def test_quiescent_interruption_recovers_the_identical_run(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(repository, tmp_path)
    run_before = load_run(_run_json_path(result))
    assert run_before.reconcile_reason == "interruption"
    assert run_before.hops[-1].role == "uncertain_dispatch"
    assert run_before.hop_used == 1
    assert _marker_path(result).is_file()

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    recovered = L.resume_lifecycle(repository)
    assert recovered.classification == "completed", recovered.message
    assert recovered.run_id == result.run_id  # the identical Run, never a new one.
    assert "quiescent_interruption" in recovered.message

    run_after = load_run(_run_json_path(result))
    # The interrupted Hop stays charged and is never replayed: it is still
    # the uncertain Hop, and the continuation took the *next* sequence.
    assert run_after.hops[0] == run_before.hops[-1]
    assert run_after.hop_used == 2
    assert run_after.hop_limit == run_before.hop_limit

    # The already-reconciled predecessor marker is retired, so the engine
    # cannot re-enter its stale-marker branch.
    assert not _marker_path(result).exists()

    _, journal = _checkout_dir_and_journal(repository)
    intent = journal.latest(("mechanical_recovery_intent",))
    assert intent is not None
    assert intent.data["recovery_class"] == "quiescent_interruption"
    assert intent.data["interrupted_hop_id"] == "H001"
    assert intent.data["anomaly"] is None
    assert intent.data["hop_used_at_resume"] == 1
    retired = journal.latest(("mechanical_recovery_marker_retired",))
    assert retired is not None and retired.data["interrupted_hop_id"] == "H001"
    assert journal.count("classified") == 2


def test_recovery_without_any_remaining_marker_is_still_admitted(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """Nothing to retire is not a refusal: the predicate reasons about the
    charged Hop, and a marker that is already gone carries nothing else."""

    _interrupted_run(repository, tmp_path, WFC_FAKE_ENGINE_INTERRUPTION_NO_MARKER="1")
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    recovered = L.resume_lifecycle(repository)
    assert recovered.classification == "completed", recovered.message
    _, journal = _checkout_dir_and_journal(repository)
    assert journal.latest(("mechanical_recovery_marker_retired",)) is None


def test_recovery_never_itself_accepts_the_run(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(repository, tmp_path)
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "awaiting_human_again"
    recovered = L.resume_lifecycle(repository)
    assert recovered.classification == "awaiting_human"
    assert load_run(_run_json_path(result)).stop_reason == "second_fixture_stop"


def test_a_resumed_run_that_spends_its_last_hop_stops_awaiting_human_budget(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """Composition with O8 in the other direction: recovery changes no budget
    rule, so a continuation that spends the ceiling stops on the honest budget
    stop, where `wfc extend-budget` -- and only it -- is the channel."""

    result = _interrupted_run(repository, tmp_path)
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "budget_exhausted_again"
    recovered = L.resume_lifecycle(repository)
    assert recovered.classification == "awaiting_human_budget", recovered.message

    run_after = load_run(_run_json_path(result))
    assert run_after.hop_used == run_after.hop_limit
    assert run_after.stop_reason == "autonomous_hop_budget_exhausted"
    # The interrupted Hop is still charged among them, never refunded.
    assert run_after.hops[0].role == "uncertain_dispatch"

    # `wfc resume` does not answer a budget stop -- neither recovery class
    # admits it -- and says so by no-opping, exactly as before this slice.
    again = L.resume_lifecycle(repository)
    assert again.classification == "awaiting_human_budget"
    assert again.message == "lifecycle already classified (no-op)"

    # The Run is not a dead end: it reaches O8's command, which answers with
    # its own named bound (here the admitted policy ceiling is already met).
    extension = L.extend_budget_lifecycle(
        repository, additional_hops=1,
        authority="Maintainer instruction of this test session: finish the residue.",
        preview=True, out=StringIO(),
    )
    assert extension.classification == "refused_budget_extension"
    assert "policy ceiling" in extension.message
    # Nothing was changed by either command; the charged history stands.
    assert load_run(_run_json_path(result)).hop_used == run_after.hop_used


def test_an_open_blocking_finding_does_not_block_the_recovery(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The record's Case A. Resume preserves the Finding untouched; only the
    independent reviewer ever disposes of one."""

    from workflow_coordinator.model import Finding, FindingState

    result = _interrupted_run(repository, tmp_path)
    run_path = _run_json_path(result)
    finding = Finding(
        finding_id="F001", invariant="fixture invariant", blocking=True,
        state=FindingState.OPEN, introduced_by_hop="H001", changed_by_hop="H001",
        evidence_refs=(), disposition="open",
    )
    write_run_snapshot(run_path, replace(load_run(run_path), findings=(finding,)))

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "awaiting_human_again"
    recovered = L.resume_lifecycle(repository)
    assert recovered.classification == "awaiting_human", recovered.message
    assert load_run(run_path).findings == (finding,)


# --------------------------------------------------------------------------
# `wfc resume --preview`: changes nothing at all.
# --------------------------------------------------------------------------

def test_preview_states_the_decision_and_changes_nothing(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(repository, tmp_path)
    run_path = _run_json_path(result)
    before_bytes = run_path.read_bytes()
    marker_bytes = _marker_path(result).read_bytes()
    checkout_dir, journal = _checkout_dir_and_journal(repository)
    before_records = len(journal.read_all())

    out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=out)
    assert preview.classification == L.RECOVERY_PREVIEW_CLASSIFICATION
    assert "would proceed for class quiescent_interruption" in preview.message
    text = out.getvalue()
    assert "RECOVERY PREVIEW (nothing was changed)" in text
    assert "recovery class    quiescent_interruption" in text
    assert "quiescent post-dispatch interruption at charged uncertain Hop H001" in text
    assert "retire the already-reconciled predecessor dispatch marker" in text
    assert "1 of 5 (charged; never refunded)" in text
    assert "live worktree     clean" in text

    assert run_path.read_bytes() == before_bytes
    assert _marker_path(result).read_bytes() == marker_bytes
    assert len(journal.read_all()) == before_records
    assert J.try_acquire_lock(checkout_dir) is not None  # no lock was held or left behind.


def test_preview_names_the_element_that_would_refuse(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(
        repository, tmp_path, WFC_FAKE_ENGINE_INTERRUPTION_ANOMALIES="dirty tracked state",
    )
    out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=out)
    assert preview.classification == L.RECOVERY_PREVIEW_CLASSIFICATION
    assert "would refuse" in preview.message
    text = out.getvalue()
    assert "would refuse      the interrupted invocation left recorded repository" in text
    assert "nothing at all; the Run keeps its stop and every charged Hop" in text
    assert load_run(_run_json_path(result)).status.value == "reconcile_required"


def test_preview_of_a_classification_that_admits_no_recovery(
    repository: Path, tmp_path: Path, state_home: Path,
):
    os.environ["WFC_FAKE_ENGINE_MODE"] = "completed_consistent"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    request_path = _write_request(repository, tmp_path / "request.yaml")
    assert L.run_lifecycle(L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
        target_dir=None, overrides=_OVERRIDES, executable=str(FAKE_PROVIDER),
        hop_timeout_seconds=60.0, confirm=lambda a, b: True,
    )).classification == "completed"

    out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=out)
    assert preview.classification == L.RECOVERY_PREVIEW_CLASSIFICATION
    assert "admits no same-Run recovery" in preview.message
    assert "none -- this classification admits no same-Run recovery" in out.getvalue()


def test_preview_exits_zero_through_the_cli(repository: Path, tmp_path: Path, state_home: Path):
    _interrupted_run(repository, tmp_path)
    assert cli_main(["resume", "--repository", str(repository), "--preview"]) == 0


# --------------------------------------------------------------------------
# Every predicate element violated one at a time: a named refusal that
# mutates nothing, including the marker.
# --------------------------------------------------------------------------

def _refuses(repository: Path, result: L.LifecycleResult, expected: str) -> None:
    run_path = _run_json_path(result)
    before_bytes = run_path.read_bytes()
    marker_before = (
        _marker_path(result).read_bytes() if _marker_path(result).exists() else None
    )
    _, journal = _checkout_dir_and_journal(repository)
    before_records = len(journal.read_all())

    refused = L.resume_lifecycle(repository)
    assert refused.classification == "refused_not_recoverable", refused.message
    assert expected in refused.message
    assert run_path.read_bytes() == before_bytes
    assert (
        _marker_path(result).read_bytes() if _marker_path(result).exists() else None
    ) == marker_before
    assert len(journal.read_all()) == before_records


def test_refuses_a_recorded_repository_anomaly(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """Friction entry 16's shape: the interruption left a dirty worktree, so
    the Coordinator's own post-interruption observation recorded it."""

    result = _interrupted_run(
        repository, tmp_path,
        WFC_FAKE_ENGINE_INTERRUPTION_ANOMALIES="dirty tracked state,non-ignored untracked state",
    )
    _refuses(repository, result, "left recorded repository anomalies: dirty tracked state")


def test_refuses_a_commit_left_by_the_interrupted_invocation(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(
        repository, tmp_path, WFC_FAKE_ENGINE_INTERRUPTION_COMMITS="c" * 40,
    )
    _refuses(repository, result, "left a commit at Hop H001")


def test_refuses_a_marker_carrying_a_staged_qualification_anchor(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """A published staged qualification attempt is refused from whichever of
    the Coordinator's two records still carries its anchor. A Front Door Run
    is schema 2 (``commissioning.py`` renders every profile at
    ``schema_version: 2``), whose Hop summaries do not persist the anchor at
    all, so here the *marker*'s anchor is the element that refuses; the
    Hop-level conjunct is exercised directly against the pure predicate in
    ``test_quiescent_interruption_reducer.py``."""

    result = _interrupted_run(
        repository, tmp_path, WFC_FAKE_ENGINE_INTERRUPTION_ANCHOR="f" * 64,
    )
    _refuses(repository, result, "does not correlate with the charged uncertain Hop H001")


def test_refuses_a_last_hop_that_is_not_the_charged_uncertain_hop(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(repository, tmp_path, WFC_FAKE_ENGINE_INTERRUPTION_ROLE="worker")
    _refuses(repository, result, "not the Coordinator's charged uncertain Hop")


def test_refuses_an_uncorrelated_predecessor_dispatch_marker(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """A marker that is not the one the charged Hop was dispatched under is
    refused, never silently retired."""

    result = _interrupted_run(
        repository, tmp_path, WFC_FAKE_ENGINE_INTERRUPTION_MARKER_HOP_ID="H009",
    )
    _refuses(repository, result, "does not correlate with the charged uncertain Hop H001")


def test_refuses_an_unreadable_predecessor_dispatch_marker(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(repository, tmp_path)
    _marker_path(result).write_text("{not json", encoding="utf-8")
    _refuses(repository, result, "predecessor dispatch marker is not readable")


def test_refuses_an_open_semantic_stop(repository: Path, tmp_path: Path, state_home: Path):
    from workflow_coordinator.model import SemanticStop

    result = _interrupted_run(repository, tmp_path)
    run_path = _run_json_path(result)
    write_run_snapshot(run_path, replace(
        load_run(run_path),
        semantic_stop=SemanticStop(kind="operational", question="Which test fails?", source_hop_id="H001"),
    ))
    _refuses(repository, result, "open semantic stop")


def test_refuses_a_human_question_of_its_own(repository: Path, tmp_path: Path, state_home: Path):
    result = _interrupted_run(repository, tmp_path)
    run_path = _run_json_path(result)
    write_run_snapshot(run_path, replace(load_run(run_path), human_question="Please decide."))
    _refuses(repository, result, "human question of its own")


def test_refuses_a_dirty_live_worktree(repository: Path, tmp_path: Path, state_home: Path):
    result = _interrupted_run(repository, tmp_path)
    (repository / "src" / "uncommitted.txt").write_text("dirty\n", encoding="utf-8")
    _refuses(repository, result, "worktree is not clean")


def test_refuses_a_moved_live_head(repository: Path, tmp_path: Path, state_home: Path):
    result = _interrupted_run(repository, tmp_path)
    (repository / "src" / "extra.txt").write_text("more\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: move HEAD after the interruption")
    _refuses(repository, result, "current HEAD differs from the Run's recorded end HEAD")


def test_refuses_when_no_hop_budget_remains(repository: Path, tmp_path: Path, state_home: Path):
    """Composition with the budget rules: the interruption's own charge can
    exhaust the ceiling, and then the recovery refuses before any mutation
    rather than erasing the honest stop."""

    result = _interrupted_run(repository, tmp_path)
    run_path = _run_json_path(result)
    run = load_run(run_path)
    write_run_snapshot(run_path, replace(run, hop_limit=run.hop_used))
    _refuses(repository, result, "no autonomous Hop budget remains for a continuation")


def test_refuses_a_changed_commission_identity(repository: Path, tmp_path: Path, state_home: Path):
    result = _interrupted_run(repository, tmp_path)
    checkout_dir, _ = _checkout_dir_and_journal(repository)
    request_path = checkout_dir / "commission" / "request.yaml"
    document = yaml.safe_load(request_path.read_text(encoding="utf-8"))
    document["task"]["title"] += " (tampered since authorization)"
    request_path.write_text(yaml.safe_dump(document, sort_keys=True), encoding="utf-8")
    _refuses(repository, result, "Commission or execution envelope identity changed")


def test_refuses_while_another_lifecycle_holds_the_lock(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(repository, tmp_path)
    checkout_dir, _ = _checkout_dir_and_journal(repository)
    lock = J.try_acquire_lock(checkout_dir)
    assert lock is not None
    try:
        _refuses(repository, result, "active lifecycle already running for this checkout")
    finally:
        J.release_lock(lock)

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    assert L.resume_lifecycle(repository).classification == "completed"


def test_launch_failure_rolls_back_the_run_and_restores_the_marker(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The continuation engine can pass both pre-mutation checks and still
    fail to spawn. The Run, its checkpoint *and* the retired marker are
    restored, so a later resume recovers the identical Run."""

    result = _interrupted_run(repository, tmp_path)
    run_path = _run_json_path(result)
    before_bytes = run_path.read_bytes()
    marker_bytes = _marker_path(result).read_bytes()
    _, journal = _checkout_dir_and_journal(repository)
    before_records = journal.read_all()

    broken_engine = tmp_path / "broken-wfc-engine"
    broken_engine.write_text("#!/nonexistent/interpreter-xyz\n", encoding="utf-8")
    broken_engine.chmod(0o755)
    L._ENGINE_COMMAND = (str(broken_engine),)

    with pytest.raises(L.LifecycleError) as excinfo:
        L.resume_lifecycle(repository)
    assert excinfo.value.classification == "refused_not_recoverable"

    assert run_path.read_bytes() == before_bytes
    assert _marker_path(result).read_bytes() == marker_bytes
    assert [r.kind for r in journal.read_all()[len(before_records):]] == [
        "mechanical_recovery_intent", "mechanical_recovery_resumed",
        "mechanical_recovery_marker_retired", "mechanical_recovery_launch_intent",
        "mechanical_recovery_launch_failed", "mechanical_recovery_rolled_back",
    ]
    # A rolled-back attempt performed no recovery, so no RECOVERY block is
    # reported for it; its journal records remain as the attempt's trace.
    assert L.status_lifecycle(repository).recovery_events == ()

    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    second = L.resume_lifecycle(repository)
    assert second.classification == "completed", second.message


# --------------------------------------------------------------------------
# Visibility: status, report and audit.
# --------------------------------------------------------------------------

def test_status_reports_the_recovery_event(repository: Path, tmp_path: Path, state_home: Path):
    _interrupted_run(repository, tmp_path)
    assert L.status_lifecycle(repository).recovery_events == ()

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    assert L.resume_lifecycle(repository).classification == "completed"

    status = L.status_lifecycle(repository)
    assert len(status.recovery_events) == 1
    event = status.recovery_events[0]
    assert event["recovery_class"] == "quiescent_interruption"
    assert event["interrupted_hop_id"] == "H001"
    assert event["from_status"] == "reconcile_required"
    assert cli_main(["status", "--repository", str(repository)]) == 0


def test_audit_and_report_name_the_path_that_exists(
    repository: Path, tmp_path: Path, state_home: Path, evidence_path: Path,
):
    """The archived Attempt records the reconcile reason, and `wfc report`
    uses it to name `wfc resume --preview` instead of asserting a
    conflicting state the predicate proves is absent."""

    _interrupted_run(repository, tmp_path)
    _, journal = _checkout_dir_and_journal(repository)
    archive = journal.latest(("ext.archive.result",))
    assert archive is not None
    destination = evidence_path / archive.data["destination_relative"]
    audit = json.loads((destination / "audit.json").read_text(encoding="utf-8"))
    assert audit["run"]["reconcile_reason"] == "interruption"
    assert audit["run"]["status"] == "reconcile_required"
    # Projected from the attempt directory itself, not only from the written file.
    assert project_audit(destination)["run"]["reconcile_reason"] == "interruption"

    report = build_report(audit)
    assert report["status"] == "reconcile_required"
    assert "wfc resume --preview" in report["next_action"]


# --------------------------------------------------------------------------
# Out of scope entirely: no change to any other stop class's behaviour.
# --------------------------------------------------------------------------

def test_a_prerequisite_return_reconcile_keeps_the_no_op_behaviour(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The other `reconcile_required` reason is deliberately untouched: the
    scope gate makes `wfc resume` fall through to its unchanged no-op."""

    result = _interrupted_run(
        repository, tmp_path,
        WFC_FAKE_ENGINE_INTERRUPTION_RECONCILE_REASON="prerequisite_return",
    )
    run_path = _run_json_path(result)
    before_bytes = run_path.read_bytes()

    second = L.resume_lifecycle(repository)
    assert second.classification == "reconcile_required"
    assert second.message == "lifecycle already classified (no-op)"
    assert run_path.read_bytes() == before_bytes
    _, journal = _checkout_dir_and_journal(repository)
    assert journal.latest(("mechanical_recovery_intent",)) is None


def test_an_interruption_shaped_run_without_the_reconcile_reason_is_out_of_scope(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _interrupted_run(repository, tmp_path)
    run_path = _run_json_path(result)
    write_run_snapshot(run_path, replace(load_run(run_path), reconcile_reason=None))

    second = L.resume_lifecycle(repository)
    assert second.classification == "reconcile_required"
    assert second.message == "lifecycle already classified (no-op)"


def test_an_ordinary_semantic_awaiting_human_keeps_the_no_op_behaviour(
    repository: Path, tmp_path: Path, state_home: Path,
):
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    request_path = _write_request(repository, tmp_path / "request.yaml")
    result = L.run_lifecycle(L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
        target_dir=None, overrides=_OVERRIDES, executable=str(FAKE_PROVIDER),
        hop_timeout_seconds=60.0, confirm=lambda a, b: True,
    ))
    assert result.classification == "awaiting_human"

    second = L.resume_lifecycle(repository)
    assert second.classification == "awaiting_human"
    assert second.message == "lifecycle already classified (no-op)"
    _, journal = _checkout_dir_and_journal(repository)
    assert journal.latest(("mechanical_recovery_intent",)) is None


# ==========================================================================
# FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, slice P1: the dispatch hold.
#
# The Run a hold leaves behind -- ``awaiting_human`` with
# ``stop_reason=dispatch_hold_requested`` and one reduced Hop -- is written
# here by the lifecycle harness's fake engine plus one pure edit of the
# question, exactly the three fields the real engine's stop sets (the engine's
# own stop is exercised in ``test_operator.py``). Everything under test is the
# Front Door's: ``wfc hold`` and the third recovery class of ``wfc resume``.
# ==========================================================================

import hashlib  # noqa: E402

from workflow_coordinator import dispatch_hold as DH  # noqa: E402
from workflow_coordinator.model import RunStatus  # noqa: E402
from workflow_coordinator.reducer import (  # noqa: E402
    DISPATCH_HOLD_QUESTION,
    DISPATCH_HOLD_STOP_REASON,
)

HOLD_FILE = DH.DISPATCH_HOLD_FILENAME


def _hold_args(repository: Path, *arguments: str) -> list[str]:
    return ["hold", "--repository", str(repository), *arguments]


def _launch(repository: Path, tmp_path: Path, mode: str, **environment: str) -> L.LifecycleResult:
    os.environ["WFC_FAKE_ENGINE_MODE"] = mode
    for name, value in environment.items():
        os.environ[name] = value
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    return L.run_lifecycle(L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH,
        request_path=_write_request(repository, tmp_path / "request.yaml"),
        target_dir=None, overrides=_OVERRIDES, executable=str(FAKE_PROVIDER),
        hop_timeout_seconds=60.0, confirm=lambda a, b: True,
    ))


def _held_run(repository: Path, tmp_path: Path) -> L.LifecycleResult:
    """The Run as the engine leaves it at a hold stop (one reduced Hop charged)."""

    result = _launch(
        repository, tmp_path, "mechanical_awaiting_human",
        WFC_FAKE_ENGINE_MECHANICAL_STOP_REASON=DISPATCH_HOLD_STOP_REASON,
    )
    assert result.classification == "awaiting_human", result.message
    run_path = _run_json_path(result)
    write_run_snapshot(run_path, replace(load_run(run_path), human_question=DISPATCH_HOLD_QUESTION))
    run = load_run(run_path)
    assert (run.status, run.stop_reason, run.hop_used) == (
        RunStatus.AWAITING_HUMAN, DISPATCH_HOLD_STOP_REASON, 1,
    )
    return result


def _hold_path(result: L.LifecycleResult) -> Path:
    return Path(result.checkout_state_root) / HOLD_FILE


def _facts(repository: Path, result: L.LifecycleResult) -> dict:
    """Everything a refusal or a release must leave exactly as it found it."""

    run_root = Path(result.checkout_state_root)
    _, journal = _checkout_dir_and_journal(repository)
    return {
        "files": sorted(path.name for path in run_root.iterdir()),
        "run": (run_root / "run.json").read_bytes(),
        "checkpoint": (
            (run_root / "checkpoint.json").read_bytes()
            if (run_root / "checkpoint.json").exists() else None
        ),
        "records": len(journal.read_all()),
    }


# -- wfc hold: place, refuse, release (AC-P1-7) ----------------------------

def test_wfc_hold_records_one_closed_document_and_changes_nothing_else(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    result = _held_run(repository, tmp_path)
    before = _facts(repository, result)

    assert cli_main(_hold_args(repository, "--reason", "  before the weekly window  ")) == 0
    assert "HOLD: recorded for Run" in capsys.readouterr().out

    after = _facts(repository, result)
    assert after["files"] == sorted([*before["files"], HOLD_FILE])
    assert (after["run"], after["checkpoint"], after["records"]) == (
        before["run"], before["checkpoint"], before["records"],
    ), "placing a hold touches neither the Run, its checkpoint nor the lifecycle journal"

    text = _hold_path(result).read_text(encoding="utf-8")
    record = json.loads(text)
    assert set(record) == {
        "schema_version", "run_id", "requested_at", "requested_by", "reason",
        "reason_provenance",
    }
    assert record["run_id"] == result.run_id and record["reason"] == "before the weekly window"
    assert record["requested_by"] == "wfc hold" and record["reason_provenance"] == "operator_supplied"
    assert text == DH.dispatch_hold_to_json(DH.DispatchHold(**record))
    # AC-P1-9: no path of this machine, and nothing a provider said.
    for private in (str(repository), str(tmp_path), str(state_home), result.checkout_state_root):
        assert private not in text


def test_wfc_hold_refuses_by_name_while_a_hold_is_already_recorded(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", "first")) == 0
    capsys.readouterr()
    recorded = _hold_path(result).read_bytes()
    before = _facts(repository, result)

    assert cli_main(_hold_args(repository, "--reason", "second")) == 2
    assert DH.REQUEST_REFUSAL_ALREADY_HELD in capsys.readouterr().err
    assert _hold_path(result).read_bytes() == recorded
    assert _facts(repository, result) == before


def test_wfc_hold_refuses_by_name_when_there_is_no_run(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    assert cli_main(_hold_args(repository, "--reason", "nothing to hold")) == 2
    assert DH.REQUEST_REFUSAL_NO_RUN in capsys.readouterr().err
    assert not state_home.exists(), "a refusal writes nothing, not even the state directory"
    assert cli_main(_hold_args(repository, "--release")) == 2
    assert DH.REQUEST_REFUSAL_NO_RUN in capsys.readouterr().err
    assert not state_home.exists()


def test_wfc_hold_refuses_by_name_for_a_terminal_run(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    result = _launch(repository, tmp_path, "completed_consistent")
    assert result.classification == "completed"
    before = _facts(repository, result)

    assert cli_main(_hold_args(repository, "--reason", "too late")) == 2
    assert DH.REQUEST_REFUSAL_TERMINAL in capsys.readouterr().err
    assert not _hold_path(result).exists()
    assert _facts(repository, result) == before


@pytest.mark.parametrize("reason", ["", "   ", "two\nlines", "x" * 501])
def test_wfc_hold_refuses_an_unusable_reason_and_records_nothing(
    repository: Path, tmp_path: Path, state_home: Path, capsys, reason: str,
):
    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", reason)) == 2
    assert "reason" in capsys.readouterr().err
    assert not _hold_path(result).exists()


def test_wfc_hold_needs_exactly_one_of_reason_and_release(
    repository: Path, tmp_path: Path, state_home: Path,
):
    with pytest.raises(SystemExit):
        cli_main(_hold_args(repository))
    with pytest.raises(SystemExit):
        cli_main(_hold_args(repository, "--reason", "x", "--release"))


_GIT_WRITING_VERBS = frozenset({
    "add", "am", "apply", "branch", "checkout", "cherry-pick", "clean", "clone", "commit",
    "commit-tree", "config", "fetch", "gc", "hash-object", "init", "merge", "mv", "notes",
    "pack-refs", "prune", "pull", "push", "rebase", "remote", "replace", "reset", "restore",
    "revert", "rm", "stash", "submodule", "switch", "symbolic-ref", "tag", "update-index",
    "update-ref", "worktree", "write-tree",
})
#: The read-only Git verbs the real command line legitimately runs. Two callers
#: contribute, and both are read-only by construction: the Front Door's checkout
#: identification (``git_facts.repository_identity`` and the journal's
#: ``_git_common_dir`` run ``rev-parse``), and ``cli.main``'s
#: ``implementation_identity()``, which -- when the installed package is a clean
#: Git checkout, as under the trusted ``test`` evidence -- proves the source
#: commit with ``rev-parse``, ``status --porcelain``, ``ls-tree`` and ``show``.
#: None of them is a hold's own doing, and none writes; the assertion below is
#: about *writing* Git, not about Git, so a verb outside both sets fails loudly
#: and must be classified rather than silently allowed.
_GIT_READ_ONLY_VERBS = frozenset({"rev-parse", "status", "ls-tree", "show"})


def _git_verb(argv) -> str | None:
    items = [str(item) for item in argv[1:]]
    index = 0
    while index < len(items):
        if items[index] in ("-C", "-c", "--git-dir", "--work-tree"):
            index += 2
        elif items[index].startswith("-"):
            index += 1
        else:
            return items[index]
    return None


def _tree_digest(root: Path) -> dict[str, str]:
    """Every path under ``root`` -- the working tree and ``.git`` alike -- with
    the digest of its bytes (a link by its target), so equality is byte-identity."""

    digest: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            digest[relative] = "link:" + os.readlink(path)
        elif path.is_dir():
            digest[relative] = "dir"
        else:
            digest[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest


def test_hold_writes_nothing_into_the_repository_and_performs_no_git_mutation(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    """AC-P1-7: ``wfc hold`` (both acts) writes nothing into the repository and
    performs no Git operation that writes -- refs, config, index, objects or
    worktree.

    The invariant is asserted twice, on purpose, and neither half is a
    verb-name list alone: the repository *and* ``.git`` trees are byte-identical
    before and after, and every Git command the command line caused is a
    read-only verb of the real path (``rev-parse``, which every Front Door
    command needs to find the checkout, plus the read-only source-commit proof
    of ``implementation_identity``) and none of the verbs that *write* refs,
    config, index, objects or worktree. A forbidden-verb set containing
    ``status`` would contradict the read-only ``git status`` the real code
    legitimately runs, so the forbidden set names the writing verbs only."""

    result = _held_run(repository, tmp_path)
    tree_before = _tree_digest(repository)

    # ``subprocess.run`` is built on ``Popen``, so one spy sees every process
    # either act causes, whichever way it was started.
    spawned: list[tuple[str, ...]] = []
    real_popen = subprocess.Popen

    def spy_popen(*args, **kwargs):
        argv = args[0] if args else kwargs.get("args")
        spawned.append(tuple(str(item) for item in argv))
        return real_popen(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "Popen", spy_popen)
        assert cli_main(_hold_args(repository, "--reason", "no Git here")) == 0
        assert cli_main(_hold_args(repository, "--release")) == 0

    git_calls = [argv for argv in spawned if Path(argv[0]).name == "git"]
    verbs = {_git_verb(call) for call in git_calls}
    assert "rev-parse" in verbs, "the spy saw no Git command at all, so it proves nothing"
    assert not verbs & _GIT_WRITING_VERBS, verbs
    assert verbs <= _GIT_READ_ONLY_VERBS, verbs
    assert spawned == git_calls, "neither act starts anything but Git: no engine, no provider"
    assert _tree_digest(repository) == tree_before
    assert _hold_path(result).exists() is False


def test_release_removes_only_the_record_and_never_resumes_or_starts_anything(
    repository: Path, tmp_path: Path, state_home: Path, capsys, monkeypatch: pytest.MonkeyPatch,
):
    """Decision D3a: releasing and resuming are two acts, so withdrawing a hold
    can never start a provider."""

    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", "pause")) == 0
    capsys.readouterr()
    before = _facts(repository, result)

    def must_not_launch(*args, **kwargs):
        raise AssertionError("a release started a continuation engine")

    monkeypatch.setattr(L, "_do_continuation_launch", must_not_launch)
    assert cli_main(_hold_args(repository, "--release")) == 0
    output = capsys.readouterr().out
    assert "Nothing was resumed" in output and "wfc resume" in output

    after = _facts(repository, result)
    assert after["files"] == [name for name in before["files"] if name != HOLD_FILE]
    assert (after["run"], after["checkpoint"], after["records"]) == (
        before["run"], before["checkpoint"], before["records"],
    )
    assert load_run(_run_json_path(result)).status is RunStatus.AWAITING_HUMAN

    assert cli_main(_hold_args(repository, "--release")) == 2
    assert DH.RELEASE_REFUSAL_NOT_HELD in capsys.readouterr().err


# -- wfc resume: the third recovery class (AC-P1-4, AC-P1-5) ----------------

def test_resume_on_a_still_held_run_refuses_by_name_and_changes_nothing(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    """AC-P1-5."""

    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", "still waiting")) == 0
    before = _facts(repository, result)
    recorded = _hold_path(result).read_bytes()

    refused = L.resume_lifecycle(repository)
    assert refused.classification == "refused_not_recoverable", refused.message
    assert "the dispatch hold is still recorded" in refused.message
    assert "wfc hold --release" in refused.message
    assert _facts(repository, result) == before
    assert _hold_path(result).read_bytes() == recorded

    capsys.readouterr()
    assert cli_main(["resume", "--repository", str(repository)]) == L.EXIT_CODES["refused_not_recoverable"]
    assert _facts(repository, result) == before
    _, journal = _checkout_dir_and_journal(repository)
    assert journal.latest(("mechanical_recovery_intent",)) is None


def test_resume_on_a_released_hold_continues_the_identical_run_at_its_unchanged_state(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    """AC-P1-4: same Run, same phase, same HEAD, same Hop budget -- through the
    existing continuation launch, with the Run the engine is handed being
    exactly the pre-hold Run (``ready``, no stop, no question)."""

    result = _held_run(repository, tmp_path)
    run_path = _run_json_path(result)
    held = load_run(run_path)
    assert cli_main(_hold_args(repository, "--reason", "pause")) == 0
    assert cli_main(_hold_args(repository, "--release")) == 0

    handed_to_engine: list = []
    real_launch = L._do_continuation_launch

    def observing_launch(*args, **kwargs):
        handed_to_engine.append(load_run(run_path))
        return real_launch(*args, **kwargs)

    monkeypatch.setattr(L, "_do_continuation_launch", observing_launch)
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    recovered = L.resume_lifecycle(repository)

    assert recovered.classification == "completed", recovered.message
    assert recovered.run_id == result.run_id
    assert "dispatch_hold" in recovered.message
    (at_launch,) = handed_to_engine
    assert at_launch == replace(
        held, status=RunStatus.READY, stop_reason=None, human_question=None,
    )
    assert (at_launch.reconcile_reason, at_launch.reconcile_anchor) == (None, None)

    after = load_run(run_path)
    assert after.hops[0] == held.hops[0], "the charged Hop is untouched"
    assert (after.phase, after.hop_limit, after.run_id) == (held.phase, held.hop_limit, held.run_id)
    assert not _hold_path(result).exists()

    _, journal = _checkout_dir_and_journal(repository)
    intent = journal.latest(("mechanical_recovery_intent",))
    assert intent is not None
    assert intent.data["recovery_class"] == "dispatch_hold"
    assert intent.data["from_status"] == "awaiting_human"
    assert intent.data["anomaly"] is None and intent.data["interrupted_hop_id"] is None
    assert intent.data["hop_used_at_resume"] == held.hop_used
    assert intent.data["hop_limit_at_resume"] == held.hop_limit
    assert journal.latest(("mechanical_recovery_marker_retired",)) is None
    status = L.status_lifecycle(repository)
    assert [event["recovery_class"] for event in status.recovery_events] == ["dispatch_hold"]


def test_a_failed_continuation_launch_restores_the_held_run_and_its_checkpoint(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _held_run(repository, tmp_path)
    run_path = _run_json_path(result)
    checkpoint_path = Path(result.checkout_state_root) / "checkpoint.json"
    checkpoint_path.write_text('{"state":{"dispatch_hold":{"state":"held"}}}\n', encoding="utf-8")
    before_run, before_checkpoint = run_path.read_bytes(), checkpoint_path.read_bytes()

    broken_engine = tmp_path / "broken-wfc-engine"
    broken_engine.write_text("#!/nonexistent/interpreter-xyz\n", encoding="utf-8")
    broken_engine.chmod(0o755)
    L._ENGINE_COMMAND = (str(broken_engine),)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.resume_lifecycle(repository)
    assert excinfo.value.classification == "refused_not_recoverable"

    assert run_path.read_bytes() == before_run
    assert checkpoint_path.read_bytes() == before_checkpoint, "the hold's own view is restored too"
    _, journal = _checkout_dir_and_journal(repository)
    assert journal.latest(("mechanical_recovery_rolled_back",)) is not None

    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    assert L.resume_lifecycle(repository).classification == "completed"


def test_a_malformed_record_keeps_the_run_held_until_it_is_released(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _held_run(repository, tmp_path)
    _hold_path(result).write_text("{", encoding="utf-8")
    before = _facts(repository, result)

    refused = L.resume_lifecycle(repository)
    assert refused.classification == "refused_not_recoverable"
    assert "still recorded" in refused.message
    assert _facts(repository, result) == before

    assert cli_main(_hold_args(repository, "--release")) == 0
    assert not _hold_path(result).exists()
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    assert L.resume_lifecycle(repository).classification == "completed"


@pytest.mark.parametrize(
    ("label", "edit", "named"),
    [
        ("question", lambda run: replace(run, human_question="Please decide."),
         "human question of its own"),
        ("anomaly", lambda run: replace(run, anomalies=("dirty tracked state",)),
         "recorded anomalies"),
    ],
)
def test_every_other_violated_conjunct_still_refuses_after_the_hold_is_released(
    repository: Path, tmp_path: Path, state_home: Path, label, edit, named,
):
    result = _held_run(repository, tmp_path)
    run_path = _run_json_path(result)
    write_run_snapshot(run_path, edit(load_run(run_path)))
    _refuses(repository, result, named)


def test_a_dispatch_marker_beside_a_hold_stop_refuses_by_name(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _held_run(repository, tmp_path)
    _marker_path(result).write_text("{}", encoding="utf-8")
    _refuses(repository, result, "a dispatch marker is present")


def test_a_hold_stop_whose_hop_budget_is_spent_refuses_before_any_mutation(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _held_run(repository, tmp_path)
    run_path = _run_json_path(result)
    run = load_run(run_path)
    write_run_snapshot(run_path, replace(run, hop_limit=run.hop_used))
    _refuses(repository, result, "no autonomous Hop budget remains for a continuation")


def test_preview_states_the_hold_decision_without_promising_a_marker_retirement(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", "pause")) == 0
    before = _facts(repository, result)

    held_out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=held_out)
    assert preview.classification == L.RECOVERY_PREVIEW_CLASSIFICATION
    assert "would refuse" in preview.message and "still recorded" in preview.message
    assert "recovery class    dispatch_hold" in held_out.getvalue()
    assert _facts(repository, result) == before

    assert cli_main(_hold_args(repository, "--release")) == 0
    released_out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=released_out)
    assert "would proceed for class dispatch_hold" in preview.message
    text = released_out.getvalue()
    assert "dispatch hold withdrawn" in text
    assert "move this identical Run back to `ready`" in text
    assert "retire the already-reconciled predecessor dispatch marker" not in text


# -- AC-P1-8: the two existing classes diagnose exactly as before ------------

def _diagnoses(run, *, marker: bool):
    return (
        L._diagnose_recovery(run, hold_present=False, dispatch_marker_present=marker),
        L._diagnose_recovery(run, hold_present=True, dispatch_marker_present=marker),
    )


def test_the_two_existing_predicates_diagnose_exactly_as_before_with_a_hold_present_or_absent(
    repository: Path, tmp_path: Path, state_home: Path,
):
    interrupted = _interrupted_run(repository, tmp_path)
    run = load_run(_run_json_path(interrupted))
    absent, present = _diagnoses(run, marker=True)
    assert absent == present
    assert absent.in_scope and absent.recovery_class == L.RECOVERY_CLASS_QUIESCENT_INTERRUPTION
    assert absent.interrupted_hop_id == "H001" and absent.refusal is None
    assert _diagnoses(run, marker=False)[0] == _diagnoses(run, marker=False)[1] == absent

    mechanical = tmp_path / "mechanical"
    mechanical.mkdir()
    flawed = replace(
        run, status=RunStatus.AWAITING_HUMAN, reconcile_reason=None, reconcile_anchor=None,
        stop_reason="mechanical_preemption:required durable artifact has no CommitIntent",
        human_question=None,
        hops=(replace(run.hops[0], role="independent_reviewer", outcome="completed",
                      stop_reason=None, attribution="agent"),),
    )
    absent, present = _diagnoses(flawed, marker=False)
    assert absent == present
    assert absent.in_scope and absent.recovery_class == L.RECOVERY_CLASS_DURABLE_ARTIFACT
    assert absent.anomaly == "required durable artifact has no CommitIntent"

    semantic = replace(flawed, stop_reason="second_fixture_stop")
    assert _diagnoses(semantic, marker=False) == (L._NOT_IN_SCOPE, L._NOT_IN_SCOPE)


def test_the_one_argument_form_still_diagnoses_the_older_classes(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """``_diagnose_recovery(run)`` is a pre-existing call form
    (``test_s5_ignored_state`` uses it) and keeps working: the two older
    predicates never read the hold facts."""

    interrupted = load_run(_run_json_path(_interrupted_run(repository, tmp_path)))
    one_argument = L._diagnose_recovery(interrupted)
    assert one_argument == L._diagnose_recovery(
        interrupted, hold_present=False, dispatch_marker_present=True,
    )
    assert one_argument.recovery_class == L.RECOVERY_CLASS_QUIESCENT_INTERRUPTION
    assert one_argument.interrupted_hop_id == "H001" and one_argument.refusal is None


def test_an_omitted_hold_fact_can_never_free_a_held_run(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The two hold facts default to the *refusing* answer, so a caller that
    leaves them out sees a held Run as refused, never as resumable."""

    held = load_run(_run_json_path(_held_run(repository, tmp_path)))
    omitted = L._diagnose_recovery(held)
    assert omitted.in_scope and omitted.proven is None
    assert omitted.recovery_class == L.RECOVERY_CLASS_DISPATCH_HOLD
    assert omitted.refusal is not None
    freed = L._diagnose_recovery(held, hold_present=False, dispatch_marker_present=False)
    assert freed.proven is not None and freed.refusal is None


def test_a_hold_record_beside_an_interrupted_run_does_not_change_its_recovery(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The interruption class recovers with a hold record present exactly as it
    does without one -- the record is only the dispatch-hold class's concern."""

    result = _interrupted_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", "pause")) == 0
    assert _hold_path(result).exists()

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    recovered = L.resume_lifecycle(repository)
    assert recovered.classification == "completed", recovered.message
    assert "quiescent_interruption" in recovered.message
    _, journal = _checkout_dir_and_journal(repository)
    intent = journal.latest(("mechanical_recovery_intent",))
    assert intent.data["recovery_class"] == "quiescent_interruption"
    assert intent.data["interrupted_hop_id"] == "H001" and intent.data["anomaly"] is None
    assert journal.latest(("mechanical_recovery_marker_retired",)) is not None


def test_an_ordinary_semantic_stop_keeps_its_no_op_with_a_hold_record_present(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _launch(repository, tmp_path, "awaiting_human")
    assert result.classification == "awaiting_human"
    assert cli_main(_hold_args(repository, "--reason", "pause")) == 0
    before = _facts(repository, result)

    second = L.resume_lifecycle(repository)
    assert second.classification == "awaiting_human"
    assert second.message == "lifecycle already classified (no-op)"
    assert _facts(repository, result) == before


# --------------------------------------------------------------------------
# P2 (AC-P2-1): the hold on the operator surface -- `wfc status` and
# `wfc resume --preview` name the hold, its operator-supplied reason and when
# it was observed. Projections only: every read below is asserted to write
# nothing (`_facts` plus the record's own bytes). `wfc report` is covered in
# ``test_report.py`` and the audit's decision in ``test_audit_projection.py``.
# --------------------------------------------------------------------------

HOLD_REASON = "five-hour window closes at 14:00"


def _status_output(repository: Path, capsys) -> str:
    capsys.readouterr()
    assert cli_main(["status", "--repository", str(repository)]) == 0
    return capsys.readouterr().out


def _preview_output(repository: Path) -> str:
    out = StringIO()
    L.resume_lifecycle(repository, preview=True, out=out)
    return out.getvalue()


def test_status_names_the_hold_its_reason_and_when_it_was_observed(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", HOLD_REASON)) == 0
    requested_at = json.loads(_hold_path(result).read_text(encoding="utf-8"))["requested_at"]
    before = _facts(repository, result)
    record = _hold_path(result).read_bytes()

    out = _status_output(repository, capsys)

    assert "DISPATCH HOLD: held\n" in out
    assert f"  requested at: {requested_at}\n" in out
    # The Run charged one Hop; the engine stopped at the boundary before Hop 2.
    assert (
        "  observed: the engine stopped the Run at the boundary before Hop 2; "
        "nothing was dispatched and no Hop was charged\n"
    ) in out
    assert f"  reason: {HOLD_REASON}  (operator-supplied text, never an authority)\n" in out
    assert "  next: `wfc hold --release`, then `wfc resume`" in out
    assert _facts(repository, result) == before
    assert _hold_path(result).read_bytes() == record


def test_status_shows_a_released_hold_as_still_stopped_until_resume(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", HOLD_REASON)) == 0
    assert cli_main(_hold_args(repository, "--release")) == 0
    before = _facts(repository, result)

    out = _status_output(repository, capsys)

    assert "DISPATCH HOLD: released; the Run stays stopped at the hold until `wfc resume`" in out
    assert "before Hop 2" in out
    assert "  next: `wfc resume`" in out
    assert HOLD_REASON not in out and "requested at" not in out
    assert _facts(repository, result) == before


def test_status_shows_a_hold_the_engine_has_not_met_yet_as_recorded(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    """A hold placed on a Run that is stopped for another reason is recorded
    and withholds nothing yet: status must not say the engine stopped at it."""

    result = _launch(repository, tmp_path, "mechanical_awaiting_human")
    assert cli_main(_hold_args(repository, "--reason", HOLD_REASON)) == 0

    out = _status_output(repository, capsys)

    assert "DISPATCH HOLD: recorded, not yet observed by the engine" in out
    assert "  observed: not yet; the engine stops the Run before the next Hop it would dispatch" in out
    assert f"  reason: {HOLD_REASON}" in out
    assert "  next: `wfc hold --release` withdraws it before the engine observes it" in out
    assert "stopped the Run at the boundary" not in out
    assert result.run_id in out


def test_status_names_nothing_for_a_run_without_a_hold(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    _launch(repository, tmp_path, "mechanical_awaiting_human")
    out = _status_output(repository, capsys)
    assert "awaiting_human" in out
    assert "DISPATCH HOLD" not in out and "hold" not in out.lower()


@pytest.mark.parametrize(
    ("label", "write", "refusal"),
    [
        ("malformed", lambda path, run_id: path.write_text("{", encoding="utf-8"),
         "dispatch_hold_malformed"),
        ("foreign",
         lambda path, run_id: path.write_text(DH.dispatch_hold_to_json(DH.DispatchHold(
             schema_version=1, run_id="RUN-someone-else", requested_at="2026-12-24T10:00:00Z",
             requested_by="wfc hold", reason="the other Run's private reason",
             reason_provenance="operator_supplied",
         )), encoding="utf-8"),
         "dispatch_hold_foreign_run"),
    ],
)
def test_status_and_preview_name_a_refused_record_and_never_echo_what_it_said(
    repository: Path, tmp_path: Path, state_home: Path, capsys, label, write, refusal,
):
    result = _held_run(repository, tmp_path)
    write(_hold_path(result), result.run_id)
    before = _facts(repository, result)

    out = _status_output(repository, capsys)
    assert f"DISPATCH HOLD: refused ({refusal}): " in out
    assert "it was not followed" in out
    assert "  next: `wfc hold --release`, then `wfc resume`" in out
    assert "private reason" not in out and "someone-else" not in out and "reason:" not in out

    preview = _preview_output(repository)
    assert f"  dispatch hold     refused ({refusal}): " in preview
    assert "private reason" not in preview and "someone-else" not in preview
    assert "hold reason" not in preview
    assert _facts(repository, result) == before


def test_status_prints_the_reason_on_one_safe_line(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    """The reason is operator text, and the record may have been edited since
    `wfc hold` validated it: no control character survives onto the terminal."""

    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", "first")) == 0
    record = json.loads(_hold_path(result).read_text(encoding="utf-8"))
    record["reason"] = "line one\nDISPATCH HOLD: forged\x1b[31m red"
    # Edited by hand after the fact; the strict reader refuses it as malformed.
    _hold_path(result).write_text(json.dumps(record), encoding="utf-8")
    out = _status_output(repository, capsys)
    assert "forged" not in out and "\x1b" not in out
    assert "DISPATCH HOLD: refused (dispatch_hold_malformed)" in out


def test_preview_names_the_hold_its_reason_and_when_it_was_observed(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", HOLD_REASON)) == 0
    requested_at = json.loads(_hold_path(result).read_text(encoding="utf-8"))["requested_at"]
    before = _facts(repository, result)

    text = _preview_output(repository)

    assert "  dispatch hold     held\n" in text
    assert f"  hold requested    {requested_at}\n" in text
    assert (
        "  hold observed     the engine stopped the Run at the boundary before Hop 2; "
        "nothing was dispatched and no Hop was charged\n"
    ) in text
    assert f"  hold reason       {HOLD_REASON}  (operator-supplied text, never an authority)\n" in text
    # The hold is named before the preview names its own decision.
    assert text.index("dispatch hold") < text.index("recovery class")
    assert "would refuse" in text
    assert _facts(repository, result) == before


def test_preview_of_a_released_hold_says_so_and_names_the_decision(
    repository: Path, tmp_path: Path, state_home: Path,
):
    _held_run(repository, tmp_path)
    assert cli_main(_hold_args(repository, "--reason", HOLD_REASON)) == 0
    assert cli_main(_hold_args(repository, "--release")) == 0
    text = _preview_output(repository)
    assert "  dispatch hold     released; the Run stays stopped at the hold until `wfc resume`\n" in text
    assert "hold reason" not in text and "hold requested" not in text
    assert "dispatch hold withdrawn" in text


def test_preview_of_a_run_without_a_hold_is_unchanged(
    repository: Path, tmp_path: Path, state_home: Path,
):
    _launch(repository, tmp_path, "mechanical_awaiting_human")
    assert "dispatch hold" not in _preview_output(repository)


def test_the_hold_facts_distinguish_a_hold_in_flight_a_terminal_run_and_an_unreadable_run(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _held_run(repository, tmp_path)
    root = Path(result.checkout_state_root)
    run = load_run(root / "run.json")
    assert cli_main(_hold_args(repository, "--reason", HOLD_REASON)) == 0

    held = L._dispatch_hold_facts(root, run)
    assert (held["state"], held["observed_before_hop"], held["reason"]) == ("held", 2, HOLD_REASON)

    # A Hop is in flight: the record is there, the engine has not met it.
    running = replace(run, status=RunStatus.RUNNING, stop_reason=None, human_question=None)
    in_flight = L._dispatch_hold_facts(root, running)
    assert (in_flight["state"], in_flight["observed_before_hop"]) == ("held", None)
    assert in_flight["terminal"] is False

    # A terminal Run: the record withholds nothing, and the wording says so.
    done = replace(run, status=RunStatus.COMPLETED, stop_reason=None, human_question=None)
    terminal = L._dispatch_hold_facts(root, done)
    assert terminal["terminal"] is True
    assert "withholds nothing" in L._dispatch_hold_description(terminal)["state"]

    # No Run to compare with: the record is still reported, never dropped.
    assert L._dispatch_hold_facts(root, None)["state"] == "held"
    assert L._recorded_dispatch_hold(root)["state"] == "held"
    assert L._recorded_dispatch_hold(None) is None
    assert L._recorded_dispatch_hold(str(root / "no-such-directory")) is None

    # Reading never wrote.
    assert _hold_path(result).read_bytes() == DH.dispatch_hold_to_json(
        DH.DispatchHold(**json.loads(_hold_path(result).read_text(encoding="utf-8")))
    ).encode("utf-8")


def test_the_registered_checkout_root_is_found_only_when_the_engine_registered_it(
    repository: Path, tmp_path: Path, state_home: Path,
):
    result = _held_run(repository, tmp_path)
    assert L._registered_checkout_root(result.state_root) == Path(result.checkout_state_root)
    assert L._registered_checkout_root(None) is None
    assert L._registered_checkout_root(str(tmp_path / "nothing-registered")) is None
