"""WI-WFC-EVIDENCE-RECOVERY-S4-002: `robust@v2` end to end, through the real
Front Door, with the real engine and a real shell evidence command.

Only the provider is a fixture (``tests/fixtures/bp9/scripted_provider.py``,
unchanged); everything else -- the Front Door compiler, the reducer, the
Hop journal, Git and the evidence command -- is the real product, exactly as
``tests/integration/test_beta_e2e_fake_provider.py`` and
``tests/unit/test_hop_completion_lifecycle.py`` already drive it. Unlike
those two files, no literal is patched here: the profile compiled,
committed, re-verified and read by the engine is the shipped ``robust@v2``
literal (``commissioning._robust_v2_template``).

Four scenarios, each the acceptance criterion it is named for:

(a) a failing Worker-side gate enters the reserved ``evidence_repair``
    self-loop and, once the Worker's repair makes the check pass, continues
    to the independent review and completes;
(b) a Worker-side gate that never passes consumes its budget and ends in
    the honest ``awaiting_human_budget`` stop, never ``completed``;
(c) an inconclusive Worker-side evidence verdict (a signalled check, not a
    process kill) leaves the Hop pending; one explicit ``wfc resume``
    completes it with no second provider call, commit or charge, and the
    Run then continues normally into the review phase;
(d) a real engine kill while Worker evidence blocks, recovered by
    ``wfc resume`` exactly once -- the same real-process-kill technique
    ``test_hop_completion_lifecycle.py`` already proves, now against the
    shipped program rather than a hand-patched one.

No real provider call is made anywhere in this file.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.cli import main as cli_main
from workflow_coordinator.hop_journal import (
    EVIDENCE_ATTEMPT_COMPLETED,
    EVIDENCE_ATTEMPT_STARTED,
    hop_journal_path,
    read_hop_journal,
)
from workflow_coordinator.reducer import BUDGET_EXHAUSTED_STOP_REASON, HOP_COMPLETION_RECONCILE_REASON
from workflow_coordinator.serialization import load_run

from tests.support import scripted_provider_wrapper

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bp9"
WFC_ENTRY = FIXTURES / "wfc_entry.py"
SCRIPTED_PROVIDER = FIXTURES / "scripted_provider.py"

_RUN_WIDE_EXECUTION = {"adapter": "codex_cli", "model": "fixture-model", "reasoning": "medium"}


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
def _in_process_engine():
    L._ENGINE_COMMAND = (sys.executable, str(WFC_ENTRY))


@pytest.fixture
def throwaway_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    return home


@pytest.fixture
def behaviour(tmp_path: Path) -> Path:
    """The evidence command's behaviour plan: one line per invocation, in
    order -- the baseline probe is always the first."""

    path = tmp_path / "evidence-behaviour.txt"
    path.write_text("pass\n", encoding="utf-8")
    return path


@pytest.fixture
def counter(tmp_path: Path) -> Path:
    return tmp_path / "evidence-invocations.txt"


@pytest.fixture
def sentinel(tmp_path: Path) -> Path:
    return tmp_path / "evidence-sentinel.txt"


@pytest.fixture
def evidence_path(tmp_path: Path) -> Path:
    return tmp_path / "evidence-repo"


@pytest.fixture
def repository(
    tmp_path: Path, evidence_path: Path, behaviour: Path, counter: Path, sentinel: Path,
) -> Path:
    """A disposable consumer repository whose evidence command is driven by
    ``behaviour``, identical in mechanism to
    ``test_hop_completion_lifecycle.py``'s fixture of the same shape."""

    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks" / "check.sh"
    check.write_text(
        "#!/bin/sh\n"
        f'COUNTER="{counter}"\n'
        f'PLAN="{behaviour}"\n'
        f'SENTINEL="{sentinel}"\n'
        "export SENTINEL\n"
        'N=$(cat "$COUNTER" 2>/dev/null || echo 0)\n'
        "N=$((N+1))\n"
        'printf "%s" "$N" > "$COUNTER"\n'
        'STEP=$(sed -n "${N}p" "$PLAN")\n'
        'case "$STEP" in\n'
        "  fail) exit 7 ;;\n"
        "  signal) kill -9 $$ ;;\n"
        '  hang) printf "%s" "$$" > "$SENTINEL"; sleep 600 ;;\n'
        "  *) exit 0 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("hello\n", encoding="utf-8")
    (repo / "docs" / "reviews").mkdir(parents=True)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable consumer repository")

    assert cli_main([
        "init", "--repository", str(repo), "--scope-ceiling", "src",
        "--scope-ceiling", "docs", "--evidence-repository", str(evidence_path), "--boundary", "direct",
    ]) == 0
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repo


def _write_request(repository: Path, path: Path, *, max_autonomous_hops: int = 5) -> Path:
    head = git(repository, "rev-parse", "HEAD")
    data = {
        "schema_version": 1, "commission_id": "wfc-robust-v2-e2e", "work_item_id": "WI-ROBUST-V2-E2E",
        "authority_source": "test authorizes this bounded lifecycle.",
        "program": {"id": "robust", "revision": "v2"},
        "task": {
            "title": "robust@v2 e2e", "body": "exercise the robust@v2 self-loop, budget, pending and recovery paths",
            "acceptance": "task-check passes", "withheld_authority": "none beyond scope",
            "escalation_default": "stop on ambiguity",
        },
        "scope": ["src", "docs"],
        "personas": {"worker": "Bounded worker persona.", "independent_reviewer": "Independent reviewer persona."},
        "evidence": {"argv": ["sh", "checks/check.sh"], "timeout_seconds": 60},
        "max_autonomous_hops": max_autonomous_hops,
        "durable_artifacts": {"broad_review": ["docs/reviews/broad.md"], "focused_review": ["docs/reviews/focused.md"]},
        "guidance": {"path": "GUIDANCE.md", "source_commit": head},
    }
    path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


def _write_script(tmp_path: Path, steps: list[dict], *, name: str = "script.json") -> Path:
    script_path = tmp_path / name
    script_path.write_text(json.dumps(steps), encoding="utf-8")
    script_path.with_name(script_path.name + ".cursor").unlink(missing_ok=True)
    return script_path


def _provider(tmp_path: Path) -> Path:
    """The executable for the default script: the Codex provider receives
    WFC's composed environment, so the wrapper names the script."""
    return scripted_provider_wrapper(SCRIPTED_PROVIDER, "WFC_BP9_SCRIPT", tmp_path / "script.json")


def _run(repository: Path, tmp_path: Path, *, max_autonomous_hops: int = 5) -> L.LifecycleResult:
    request_path = _write_request(repository, tmp_path / "request.yaml", max_autonomous_hops=max_autonomous_hops)
    return L.run_lifecycle(L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
        target_dir=None, overrides={}, executable=str(_provider(tmp_path)),
        hop_timeout_seconds=120.0, confirm=lambda a, b: True, execution_defaults=_RUN_WIDE_EXECUTION,
    ))


def _provider_invocations(script: Path) -> int:
    cursor = script.with_name(script.name + ".cursor")
    return int(cursor.read_text(encoding="utf-8")) if cursor.is_file() else 0


def _evidence_invocations(counter: Path) -> int:
    return int(counter.read_text(encoding="utf-8")) if counter.is_file() else 0


def _run_json(result: L.LifecycleResult) -> Path:
    return Path(result.checkout_state_root) / "run.json"


_IMPLEMENT_FIX_STEP = {
    "expect_phase": "implement", "write": {"src/app.txt": "hello, fixed\n"},
    "result": {
        "schema_version": 1, "disposition": "completed", "requested_route": "broad_review",
        "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
        "claimed_commits": [], "evidence_refs": [], "summary": "worker change for the Worker-side gate",
        "commit_intent": {"paths": ["src/app.txt"], "type": "fix", "description": "fix the worker-side check"},
    },
}

_BROAD_REVIEW_ACCEPT_STEP = {
    "expect_phase": "broad_review", "write": {"docs/reviews/broad.md": "Reviewed and accepted.\n"},
    "result": {
        "schema_version": 1, "disposition": "accept", "requested_route": "accept",
        "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
        "claimed_commits": [], "evidence_refs": [], "summary": "independent review accepts",
        "commit_intent": {"paths": ["docs/reviews/broad.md"], "type": "docs", "description": "record broad review"},
    },
}


# ==========================================================================
# (a) A failing Worker-side gate enters the reserved repair self-loop, then
# passes and the Run continues to the independent review and completes.
# ==========================================================================

def test_worker_gate_failure_enters_the_repair_self_loop_then_completes(
    repository: Path, tmp_path: Path, throwaway_home: Path, behaviour: Path, counter: Path,
):
    # probe(1)=pass, implement Hop 1 evidence(2)=fail -> evidence_repair,
    # implement Hop 2 (the repair) evidence(3)=pass -> broad_review,
    # broad_review evidence(4)=pass -> accept.
    behaviour.write_text("pass\nfail\npass\npass\n", encoding="utf-8")
    script = _write_script(tmp_path, [
        {
            "expect_phase": "implement", "write": {"src/app.txt": "hello, broken\n"},
            "result": {
                "schema_version": 1, "disposition": "completed", "requested_route": "broad_review",
                "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                "claimed_commits": [], "evidence_refs": [], "summary": "first attempt, the check still fails",
                "commit_intent": {"paths": ["src/app.txt"], "type": "feat", "description": "initial change"},
            },
        },
        _IMPLEMENT_FIX_STEP,
        _BROAD_REVIEW_ACCEPT_STEP,
    ])

    result = _run(repository, tmp_path)

    assert result.classification == "completed", result.message
    run = load_run(_run_json(result))
    assert run.hop_used == 3  # the failed attempt, the repair, and the review -- no fourth Hop.
    assert run.hops[0].applied_route == "evidence_repair"
    assert run.hops[1].applied_route == "broad_review"
    assert run.hops[2].applied_route == "accept"
    # The repair route is Coordinator-reserved: the agent requested
    # "broad_review" both times; the mechanical substitution, not the
    # agent, chose "evidence_repair" for the first Hop.
    assert _provider_invocations(script) == 3
    assert _evidence_invocations(counter) == 4


# ==========================================================================
# (b) A persistent Worker-side gate failure ends in the honest budget stop.
# ==========================================================================

def test_persistent_worker_gate_failure_ends_in_the_hop_budget_stop(
    repository: Path, tmp_path: Path, throwaway_home: Path, behaviour: Path, counter: Path,
):
    # probe(1)=pass, then every implement attempt fails; with a one-Hop
    # budget the first failure already has nowhere left to repair into.
    behaviour.write_text("pass\nfail\n", encoding="utf-8")
    script = _write_script(tmp_path, [
        {
            "expect_phase": "implement", "write": {"src/app.txt": "still broken\n"},
            "result": {
                "schema_version": 1, "disposition": "completed", "requested_route": "broad_review",
                "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                "claimed_commits": [], "evidence_refs": [], "summary": "cannot fix it within budget",
                "commit_intent": {"paths": ["src/app.txt"], "type": "feat", "description": "attempt"},
            },
        },
    ])

    result = _run(repository, tmp_path, max_autonomous_hops=1)

    assert result.classification == "awaiting_human_budget"
    assert result.classification != "completed"
    run = load_run(_run_json(result))
    assert run.hop_used == 1
    assert run.stop_reason == BUDGET_EXHAUSTED_STOP_REASON
    assert _provider_invocations(script) == 1  # no repair Hop was ever dispatched.
    assert _evidence_invocations(counter) == 2  # probe, plus the one failing attempt.


# ==========================================================================
# (c) Inconclusive Worker-side evidence (a signalled check, no process
# kill) leaves the Hop pending; one `wfc resume` completes it with no
# second provider call, then the Run continues normally.
# ==========================================================================

def test_inconclusive_worker_evidence_is_recovered_by_resume_then_continues(
    repository: Path, tmp_path: Path, throwaway_home: Path, behaviour: Path, counter: Path,
):
    # probe(1)=pass, implement Hop evidence(2)=signal -> pending,
    # resume's attempt(3)=pass -> broad_review, broad_review evidence(4)=pass -> accept.
    behaviour.write_text("pass\nsignal\npass\npass\n", encoding="utf-8")
    script = _write_script(tmp_path, [_IMPLEMENT_FIX_STEP, _BROAD_REVIEW_ACCEPT_STEP])

    result = _run(repository, tmp_path)
    assert result.classification == "reconcile_required", result.message
    run = load_run(_run_json(result))
    assert run.reconcile_reason == HOP_COMPLETION_RECONCILE_REASON
    assert run.hop_used == 1
    assert run.hops[-1].applied_route is None  # charged, not yet reduced.
    head_before = git(repository, "rev-parse", "HEAD")
    commits_before = git(repository, "rev-list", "--count", "HEAD")
    assert _provider_invocations(script) == 1

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "completed", resumed.message
    assert "hop_completion" in resumed.message
    # No second provider call, no second commit, no second charge for the
    # recovered Hop.
    assert _provider_invocations(script) == 2  # the recovered Hop (1) plus the new broad_review Hop (2).
    assert git(repository, "rev-parse", "HEAD") != head_before  # the review's own commit landed.
    assert int(git(repository, "rev-list", "--count", "HEAD")) == int(commits_before) + 1
    run = load_run(_run_json(result))
    assert run.hop_used == 2
    assert run.hops[0].applied_route == "broad_review"  # the recovered Hop kept its own charge, not a new one.
    assert run.hops[1].applied_route == "accept"
    assert _evidence_invocations(counter) == 4
    kinds = [record.kind for record in read_hop_journal(hop_journal_path(Path(result.checkout_state_root)))]
    # Three pairs: the interrupted implement attempt, the resumed implement
    # attempt, and the continuing broad_review Hop's own attempt. The probe
    # is not an "attempt" in this journal sense.
    assert kinds.count(EVIDENCE_ATTEMPT_STARTED) == 3
    assert kinds.count(EVIDENCE_ATTEMPT_COMPLETED) == 3


# ==========================================================================
# (d) A real engine kill while Worker evidence blocks, recovered by one
# `wfc resume` -- the same real-process-kill technique
# `test_hop_completion_lifecycle.py` proves, now against the shipped
# `robust@v2` literal rather than a hand-patched program.
# ==========================================================================

_DRIVER_TEMPLATE = """
import sys
sys.path.insert(0, {src!r})
from pathlib import Path
from workflow_coordinator.frontdoor import lifecycle as L

L._ENGINE_COMMAND = (sys.executable, {entry!r})
inputs = L.RunInputs(
    repository=Path({repository!r}), config_path=".wfc/config.yaml",
    request_path=Path({request!r}), target_dir=None, overrides={{}},
    executable={executable!r}, hop_timeout_seconds=600.0, confirm=lambda a, b: True,
    execution_defaults={execution_defaults!r},
)
print("DRIVER RESULT:", L.run_lifecycle(inputs).classification)
"""


def _start_driver(repository: Path, tmp_path: Path) -> subprocess.Popen:
    L._ENGINE_COMMAND = (sys.executable, str(WFC_ENTRY))
    driver = tmp_path / "driver.py"
    driver.write_text(
        _DRIVER_TEMPLATE.format(
            src=str(Path(__file__).resolve().parents[2] / "src"),
            entry=str(WFC_ENTRY), repository=str(repository),
            request=str(_write_request(repository, tmp_path / "request.yaml")),
            executable=str(_provider(tmp_path)), execution_defaults=_RUN_WIDE_EXECUTION,
        ),
        encoding="utf-8",
    )
    return subprocess.Popen(
        [sys.executable, str(driver)], env={**os.environ},
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


def _await_file(path: Path, *, timeout: float = 60.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.is_file() and path.read_text(encoding="utf-8").strip():
            return path.read_text(encoding="utf-8").strip()
        time.sleep(0.05)
    raise AssertionError(f"{path} never appeared")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_and_reap(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    deadline = time.time() + 10
    while _alive(pid) and time.time() < deadline:
        time.sleep(0.05)


def _kill_the_engine(repository: Path, driver: subprocess.Popen) -> None:
    from workflow_coordinator.frontdoor import journal as J

    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    deadline = time.time() + 60
    spawned = None
    while spawned is None and time.time() < deadline:
        spawned = journal.latest(("launch_spawned",))
        if spawned is None:
            time.sleep(0.05)
    assert spawned is not None, "the engine was never spawned"
    _kill_and_reap(int(spawned.data["pid"]))
    stdout, stderr = driver.communicate(timeout=120)
    assert "DRIVER RESULT: interrupted" in stdout, (stdout, stderr)
    deadline = time.time() + 20
    while J.query_lock_held(checkout_dir) and time.time() < deadline:
        time.sleep(0.05)
    assert not J.query_lock_held(checkout_dir)


def test_a_real_engine_kill_during_worker_evidence_is_completed_by_resume(
    repository: Path, tmp_path: Path, throwaway_home: Path, behaviour: Path, counter: Path, sentinel: Path,
):
    # probe(1)=pass, implement Hop evidence(2)=hang (the engine is killed
    # while it blocks), resume's attempt(3)=pass -> broad_review,
    # broad_review evidence(4)=pass -> accept.
    behaviour.write_text("pass\nhang\npass\npass\n", encoding="utf-8")
    script = _write_script(tmp_path, [_IMPLEMENT_FIX_STEP, _BROAD_REVIEW_ACCEPT_STEP])
    driver = _start_driver(repository, tmp_path)
    try:
        evidence_pid = int(_await_file(sentinel))
        _kill_the_engine(repository, driver)
    finally:
        if driver.poll() is None:
            driver.kill()
    deadline = time.time() + 20
    while _alive(evidence_pid) and time.time() < deadline:
        time.sleep(0.05)
    assert not _alive(evidence_pid), "the orphaned evidence command survived the engine"

    status = L.status_lifecycle(repository)
    assert status.classification == "interrupted"
    run_root = Path(status.checkout_state_root)
    before = load_run(run_root / "run.json")
    assert before.hop_used == 0 and before.status.value == "ready"
    assert (run_root / "dispatch.json").is_file()

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "completed", resumed.message
    assert "hop_completion" in resumed.message
    run = load_run(run_root / "run.json")
    assert run.hop_used == 2  # the recovered Hop, charged exactly once, plus the new review Hop.
    assert run.hops[0].applied_route == "broad_review"
    assert run.hops[1].applied_route == "accept"
    assert not (run_root / "dispatch.json").exists()
    assert _provider_invocations(script) == 2  # no second invocation for the recovered Hop.
    assert _evidence_invocations(counter) == 4


# ==========================================================================
# (e) and (f): the same real kill, but for a Hop that is *not* the Run's
# first -- the independent review Hop and the reserved repair Hop, the two
# cases plan 5.3 names as the recovery's largest value. Both reproduce
# feature review B1: before the fix the continuation entered the dispatch
# loop for the uncharged accepted Hop, failed its inter-Hop HEAD validation
# against the Run's pre-Hop `current_head` and wrote an unrecoverable
# `AWAITING_HUMAN`.
# ==========================================================================

def _kill_during_evidence(
    repository: Path, tmp_path: Path, sentinel: Path, steps: list[dict],
) -> tuple[Path, Path]:
    """Drive the real Run until the planned ``hang`` blocks, then SIGKILL the
    engine and prove the evidence command did not survive it."""

    script = _write_script(tmp_path, steps)
    driver = _start_driver(repository, tmp_path)
    try:
        evidence_pid = int(_await_file(sentinel))
        _kill_the_engine(repository, driver)
    finally:
        if driver.poll() is None:
            driver.kill()
    deadline = time.time() + 20
    while _alive(evidence_pid) and time.time() < deadline:
        time.sleep(0.05)
    assert not _alive(evidence_pid), "the orphaned evidence command survived the engine"
    status = L.status_lifecycle(repository)
    assert status.classification == "interrupted"
    return script, Path(status.checkout_state_root)


def test_a_real_engine_kill_during_review_evidence_is_completed_by_resume(
    repository: Path, tmp_path: Path, throwaway_home: Path, behaviour: Path, counter: Path, sentinel: Path,
):
    """B1: the killed Hop is the second Hop and it committed its review
    artifact, so live HEAD is ahead of the Run's recorded HEAD. One
    `wfc resume` completes that Hop and the Run reaches ``completed``."""

    # probe(1)=pass, implement Hop 1 evidence(2)=pass -> broad_review,
    # broad_review Hop 2 evidence(3)=hang (the engine is killed while it
    # blocks), resume's attempt(4)=pass -> accept.
    behaviour.write_text("pass\npass\nhang\npass\n", encoding="utf-8")
    script, run_root = _kill_during_evidence(
        repository, tmp_path, sentinel, [_IMPLEMENT_FIX_STEP, _BROAD_REVIEW_ACCEPT_STEP],
    )
    before = load_run(run_root / "run.json")
    # The Run is one charged Hop old, at a dispatch boundary, and its
    # recorded HEAD is the killed Hop's *base*, not the commit it made.
    assert before.hop_used == 1 and before.status.value == "ready"
    assert before.phase == "broad_review"
    assert before.current_head != git(repository, "rev-parse", "HEAD")
    assert (run_root / "dispatch.json").is_file()
    # What the preview promises is what the resume must then do.
    preview = L.resume_lifecycle(repository, preview=True)
    assert "would proceed for class hop_completion" in preview.message
    assert load_run(run_root / "run.json").hop_used == 1

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "completed", resumed.message
    assert "hop_completion" in resumed.message
    run = load_run(run_root / "run.json")
    assert run.hop_used == 2  # the recovered review Hop, charged exactly once.
    assert run.hops[0].applied_route == "broad_review"
    assert run.hops[1].applied_route == "accept"
    assert run.hops[1].hop_id == "H002"
    assert not (run_root / "dispatch.json").exists()
    assert _provider_invocations(script) == 2  # no second invocation for the recovered Hop.
    assert _evidence_invocations(counter) == 4
    # Completing a Hop invokes no provider, so it prepares nothing for one:
    # exactly one provider channel directory per real invocation, none for
    # the completion (which the dispatch loop's own preparation would have
    # created before the fix).
    channels = sorted(path.name for path in (run_root / "provider-channel").iterdir())
    assert len(channels) == 2, channels
    # The review Hop's own commit is the Run's end state: neither repeated
    # nor adopted, and no commit was made by the recovery.
    assert run.hops[1].actual_commits == (git(repository, "rev-parse", "HEAD"),)
    assert git(repository, "rev-list", "--count", f"{run.hops[1].base_head}..HEAD") == "1"


def test_a_real_engine_kill_during_repair_evidence_is_completed_by_resume(
    repository: Path, tmp_path: Path, throwaway_home: Path, behaviour: Path, counter: Path, sentinel: Path,
):
    """B1 for the reserved repair Hop: the killed Hop is the repair the
    failed Worker-side gate routed into, and the Run continues from the
    recovered Hop's own reduction into the independent review."""

    # probe(1)=pass, implement Hop 1 evidence(2)=fail -> evidence_repair,
    # implement Hop 2 (the repair) evidence(3)=hang (killed), resume's
    # attempt(4)=pass -> broad_review, broad_review Hop 3 evidence(5)=pass
    # -> accept.
    behaviour.write_text("pass\nfail\nhang\npass\npass\n", encoding="utf-8")
    script, run_root = _kill_during_evidence(
        repository, tmp_path, sentinel,
        [
            {
                "expect_phase": "implement", "write": {"src/app.txt": "hello, broken\n"},
                "result": {
                    "schema_version": 1, "disposition": "completed", "requested_route": "broad_review",
                    "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                    "claimed_commits": [], "evidence_refs": [], "summary": "first attempt, the check still fails",
                    "commit_intent": {"paths": ["src/app.txt"], "type": "feat", "description": "initial change"},
                },
            },
            _IMPLEMENT_FIX_STEP,
            _BROAD_REVIEW_ACCEPT_STEP,
        ],
    )
    before = load_run(run_root / "run.json")
    assert before.hop_used == 1 and before.status.value == "ready"
    assert before.hops[0].applied_route == "evidence_repair"
    assert before.phase == "implement"
    assert before.current_head != git(repository, "rev-parse", "HEAD")

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "completed", resumed.message
    assert "hop_completion" in resumed.message
    run = load_run(run_root / "run.json")
    assert run.hop_used == 3  # the failed gate, the recovered repair, the review.
    assert run.hops[1].hop_id == "H002"
    assert run.hops[1].applied_route == "broad_review"
    assert run.hops[2].applied_route == "accept"
    assert not (run_root / "dispatch.json").exists()
    assert _provider_invocations(script) == 3  # no second invocation for the recovered Hop.
    assert _evidence_invocations(counter) == 5
