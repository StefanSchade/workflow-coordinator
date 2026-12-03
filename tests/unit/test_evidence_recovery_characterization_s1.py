"""WI-WFC-EVIDENCE-RECOVERY-S1-001, extended slice S-1: characterize today's
actual evidence-interruption and -recovery behavior on the unchanged runtime.

Reads `docs/warm_storage/post-beta-planning/wfc-evidence-reducer-architecture-
plan.md` (the committed second-investigation revision, `9a52304`) as a
hypothesis, and pins what the unmodified product actually does. Each test
docstring below names the plan section it characterizes and whether the
observation matches or contradicts that section's prediction.

Five groups, in two execution layers:

* Group 1 (``run_one_hop``/``run_real_one_hop`` directly, real evidence
  subprocesses, no provider involved beyond a tiny fake worker script that
  writes one file): a clean evidence ``fail``, a real timeout and a real
  signal both classified ``error`` -- pins plan 2.1 item 5, 2.7, 9.1, 9.3.
* Group 2 (same layer, an in-process exception raised *while* the evidence
  runner is executing, after the trusted commit has landed): pins plan 2.5
  M1, 2.6, 9.5's "during an evidence command, inject raise" row.
* Group 3 (a real OS subprocess running the unmodified engine-side Hop
  code, killed with ``SIGKILL`` after its own trusted commit has landed and
  while a real evidence command is blocked): pins plan 2.5 M2, 2.4's W4
  window, L11, and 5.7/9.5's "complete_accepted"/"the library can
  reconcile such a marker" observation -- using the one real-process-kill
  technique already proven in this repository
  (``tests/unit/test_lifecycle_crash_matrix.py``'s ``_DRIVER_TEMPLATE``),
  adapted to the engine layer that actually owns the trusted commit and the
  evidence sequence.
* Group 4 (same layer, an in-process exception raised *after* a clean
  evidence ``pass`` but before the Hop is reduced or anything is written):
  pins plan 2.8 L7, 5.8 scenario 5 ("Evidence passed, then a crash before
  it was stored").
* Group 5 (the frontdoor ``wfc resume`` CLI, through the existing
  ``tests/fixtures/bp4/fake_engine.py`` fixture, used read-only exactly as
  the already-committed ``test_mechanical_recovery_lifecycle.py`` uses it):
  pins what ``wfc resume`` actually answers for the two stop-reason shapes
  Group 1 proves the reducer produces for a conclusive evidence failure
  versus an evidence error -- plan 9.1's last two bullets and section 12
  deliverable 3's "wfc resume answers refused_not_recoverable".

Scope and withheld authority (WI-WFC-EVIDENCE-RECOVERY-S1-001): this file is
new; no existing test or product code is touched; no Git mutation is made by
the tests themselves (the trusted commits they exercise are the product's
own, inside disposable throwaway repositories under ``tmp_path``).

Known limitation, reported rather than hidden: Group 5's refusal/no-op
behavior is pinned against the existing fake-engine fixture's synthetic
stop-reason text, not against a single end-to-end run in which the real,
installed ``wfc`` engine subprocess is launched by the production frontdoor
CLI and killed mid-evidence. Building the thread-synchronized machinery to
catch the real frontdoor-launched engine subprocess at that precise point
would be a materially larger undertaking than this bounded slice (it is not
exercised by any committed test today either); Group 3 instead drives the
real engine-side code that owns the trusted commit and the evidence sequence
directly, which is where the behavior in question actually lives.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.evidence import PRODUCTION_EVIDENCE_RUNNER, prepare_evidence_commands
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.cli import main as cli_main
from workflow_coordinator.model import EvidenceCommand
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.serialization import load_run
from workflow_coordinator.slice4 import register_checkout, run_real_one_hop
from tests.support import phase, profile, route, run_for

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
BP4_FIXTURES = REPO_ROOT / "tests" / "fixtures" / "bp4"
FAKE_PROVIDER = BP4_FIXTURES / "fake_provider.py"
FAKE_ENGINE = BP4_FIXTURES / "fake_engine.py"


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


def _components() -> dict[str, PromptComponent]:
    return {
        "worker": PromptComponent("worker", "worker.txt", "PIN", "worker"),
        "testing": PromptComponent("testing", "testing.txt", "PIN", "testing"),
    }


def _fake(tmp_path: Path, body: str) -> Path:
    executable = tmp_path / "fake-codex"
    executable.write_text("#!/usr/bin/env python3\n" + body)
    executable.chmod(0o755)
    return executable


def _worker_only_evidence_profile(evidence_names: tuple[str, ...] = ()):
    workflow = profile({"work": phase({"done": route("complete")})})
    return replace(workflow, phases={
        "work": replace(
            workflow.phases["work"], authorized_scope=("PROOF.md",), evidence=evidence_names,
        ),
    })


# A worker whose only authored action is to write the worktree content; the
# Coordinator's own ``trusted_commit`` (vertical.py P4, git_facts.py) makes
# the real ``git add``/``git commit`` from the declared CommitIntent -- the
# exact flow the plan calls the trusted commit, as opposed to a Worker-made
# commit merely claimed back (the separate path `observe_hop` verifies).
_COMMIT_SCRIPT = '''import json, pathlib, sys
args = sys.argv[1:]
repo = args[args.index("--cd") + 1]
output = pathlib.Path(args[args.index("--output-last-message") + 1])
pathlib.Path(repo, "PROOF.md").write_text("after\\n")
output.write_text(json.dumps({
    "schema_version": 1, "run_id": "RUN-1", "hop_id": "H001", "invocation_id": "INV-1",
    "result": {
        "schema_version": 1, "status": "completed", "requested_route": "done",
        "scope_changed": False, "requires_human": False, "escalation": None,
        "findings": [], "claimed_commits": [],
        "commit_intent": {"paths": ["PROOF.md"], "subject": "docs(workflow): WI-1 H001 fixture"},
        "evidence_refs": [], "summary": "done",
    },
}))
'''


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    subprocess.run(("git", "init", str(repo)), check=True, capture_output=True)
    for key, value in (("user.email", "fixture@example.invalid"), ("user.name", "Fixture")):
        subprocess.run(("git", "-C", str(repo), "config", key, value), check=True)
    (repo / "PROOF.md").write_text("before\n")
    subprocess.run(("git", "-C", str(repo), "add", "PROOF.md"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "docs: baseline"), check=True, capture_output=True)
    return repo


# --------------------------------------------------------------------------
# Group 1: fail vs. error (timeout, signal) at the Hop/reducer level, with
# real evidence subprocesses. Plan 2.1 item 5, 2.7, 9.1, 9.3.
# --------------------------------------------------------------------------

def test_evidence_clean_failure_stops_without_a_route_and_clears_the_marker(
    repository: Path, tmp_path: Path,
):
    """Plan 2.1 item 5 / 9.1: a clean non-zero exit is a conclusive ``fail``
    observation, not an exception. The Hop reduces normally through
    ``reduce_result`` (``reducer.py:2053-2067``): charged with the ordinary
    worker role, the trusted commit stands, and the dispatch marker is
    cleared. Because this phase has no review and no
    ``evidence_failure_route`` (that field does not exist on the unmodified
    `Phase`; this plan section's own kernel fact, S-2, has not landed), the
    Run stops ``awaiting_human`` with ``required_evidence_failed_without_
    route`` -- matches the plan.
    """

    state = tmp_path / "external"
    association = register_checkout(state, repository)
    executable = _fake(tmp_path, _COMMIT_SCRIPT)
    workflow = _worker_only_evidence_profile(("check",))
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    prepared = prepare_evidence_commands(
        ("check",), {"check": EvidenceCommand((sys.executable, "-c", "import sys; sys.exit(1)"), 10)},
        repository,
    )
    commands = {command.command_name: command for command in prepared}

    outcome = run_real_one_hop(
        run, workflow, repository, _components(), state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-1", timeout_seconds=2,
        model="explicit-test-model", reasoning_effort="high", executable=str(executable),
        evidence_runner=PRODUCTION_EVIDENCE_RUNNER, evidence_commands=commands,
    )

    run_root = state / "checkouts" / association.checkout_id
    assert outcome.vertical is not None, "a conclusive fail must not be a boundary exception"
    assert outcome.run.status.value == "awaiting_human"
    assert outcome.run.stop_reason == "required_evidence_failed_without_route"
    assert outcome.run.hops[-1].role == "worker"
    assert outcome.run.hops[-1].outcome == "completed"
    assert (repository / "PROOF.md").read_text() == "after\n"
    assert git(repository, "rev-parse", "HEAD") != head
    assert not (run_root / "dispatch.json").exists()


@pytest.mark.parametrize(
    "code,timeout_seconds,expected_reason",
    [
        pytest.param(
            "import time; time.sleep(30)", 1, "mechanical_preemption:timeout after 1s", id="timeout",
        ),
        pytest.param(
            "import os, signal; os.kill(os.getpid(), signal.SIGTERM)", 10,
            f"mechanical_preemption:terminated by signal {signal.SIGTERM}", id="signal",
        ),
    ],
)
def test_evidence_timeout_and_signal_are_both_classified_error_and_stop_terminally(
    repository: Path, tmp_path: Path, code: str, timeout_seconds: int, expected_reason: str,
):
    """Plan 2.7/9.1: a real timeout and a real signal are both ``error``
    observations (``evidence.py``'s own taxonomy), not exceptions, so they
    reduce exactly like the clean-failure case above: the Hop is charged
    normally (role ``worker``, outcome ``completed``), the trusted commit
    stands, and the marker is cleared -- but the stop is
    ``mechanical_preemption:<summary>`` (``reducer.py:1909-1933``), not
    ``required_evidence_failed_without_route``. The two real ``error``
    causes are, as the plan says, indistinguishable from one another by the
    Coordinator (both become the same prefix); this test only pins that
    they are terminal, not that they could be told apart.
    """

    state = tmp_path / "external"
    association = register_checkout(state, repository)
    executable = _fake(tmp_path, _COMMIT_SCRIPT)
    workflow = _worker_only_evidence_profile(("check",))
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    prepared = prepare_evidence_commands(
        ("check",), {"check": EvidenceCommand((sys.executable, "-c", code), timeout_seconds)}, repository,
    )
    commands = {command.command_name: command for command in prepared}

    outcome = run_real_one_hop(
        run, workflow, repository, _components(), state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-1", timeout_seconds=2,
        model="explicit-test-model", reasoning_effort="high", executable=str(executable),
        evidence_runner=PRODUCTION_EVIDENCE_RUNNER, evidence_commands=commands,
    )

    run_root = state / "checkouts" / association.checkout_id
    assert outcome.vertical is not None, "a real error observation must not be a boundary exception"
    assert outcome.run.status.value == "awaiting_human"
    assert outcome.run.stop_reason == expected_reason
    assert outcome.run.hops[-1].role == "worker"
    assert outcome.run.hops[-1].outcome == "completed"
    assert (repository / "PROOF.md").read_text() == "after\n"
    assert git(repository, "rev-parse", "HEAD") != head
    assert not (run_root / "dispatch.json").exists()


# --------------------------------------------------------------------------
# Group 2: an in-process exception while evidence is running, after the
# trusted commit landed (M1). Plan 2.5, 2.6, 9.5.
# --------------------------------------------------------------------------

def test_exception_during_evidence_after_trusted_commit_charges_an_uncertain_hop(
    repository: Path, tmp_path: Path,
):
    """Plan 2.5 M1 / 9.5's "during an evidence command, inject raise" row:
    unlike a real evidence ``error`` observation (Group 1 above), an
    in-process exception while the evidence runner is executing is caught
    by ``slice4.run_real_one_hop``'s outer ``except Exception:
    recover_uncertain(None)`` (``slice4.py:418-419``). The trusted commit
    has already landed (P4 precedes P6), so the commit is not discarded:
    the Hop is charged ``uncertain_dispatch``/``uncertain`` carrying that
    commit, the Run becomes ``reconcile_required``, and -- contrary to a
    naive reading of "the marker stays" -- the dispatch marker is *not*
    removed by this first reconciling call either (no ``unlink`` in
    ``slice4.py:278-297``). A second call (the engine-level equivalent of
    `wfc resume`, i.e. the next real dispatch attempt finding the same
    marker) finds the now-matching charged Hop and only then clears the
    marker (``slice4.py:239-246``) -- without ever invoking the provider or
    the evidence runner again.
    """

    state = tmp_path / "external"
    association = register_checkout(state, repository)
    executable = _fake(tmp_path, _COMMIT_SCRIPT)
    workflow = _worker_only_evidence_profile(("check",))
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    prepared = prepare_evidence_commands(
        ("check",), {"check": EvidenceCommand(("git", "--version"), 10)}, repository,
    )
    commands = {command.command_name: command for command in prepared}

    class _RaisingEvidenceRunner:
        def __init__(self) -> None:
            self.calls = 0

        def observe(self, command):
            self.calls += 1
            raise RuntimeError("simulated crash while an evidence command was running")

    runner = _RaisingEvidenceRunner()

    outcome = run_real_one_hop(
        run, workflow, repository, _components(), state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-1", timeout_seconds=2,
        model="explicit-test-model", reasoning_effort="high", executable=str(executable),
        evidence_runner=runner, evidence_commands=commands,
    )

    run_root = state / "checkouts" / association.checkout_id
    assert runner.calls == 1
    assert (repository / "PROOF.md").read_text() == "after\n"
    assert git(repository, "rev-parse", "HEAD") != head, "the trusted commit must survive the exception"
    assert outcome.vertical is None
    assert outcome.run.hop_used == 1
    assert outcome.run.hops[-1].role == "uncertain_dispatch"
    assert outcome.run.hops[-1].outcome == "uncertain"
    assert outcome.run.hops[-1].actual_commits
    assert outcome.run.status.value == "reconcile_required"
    assert (run_root / "dispatch.json").exists(), "the marker is not cleared by the first reconciling call"

    settled = run_real_one_hop(
        outcome.run, workflow, repository, _components(), state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-should-not-be-used", timeout_seconds=2,
        executable="/nonexistent/should-never-be-invoked",
    )
    assert settled.run == outcome.run
    assert not (run_root / "dispatch.json").exists()
    assert runner.calls == 1, "settling the charged Hop must not re-run evidence"


# --------------------------------------------------------------------------
# Group 3: a real engine-side OS process killed after its own trusted
# commit landed, while a real evidence command is still blocked (M2).
# Plan 2.4 (P4/P6), 2.5 M2/W4, L11, 5.7.
# --------------------------------------------------------------------------

_HOP_DRIVER_TEMPLATE = """
import sys
sys.path.insert(0, {repo_root!r})
sys.path.insert(0, {src!r})
from dataclasses import replace
from pathlib import Path
import subprocess

from tests.support import phase, profile, route, run_for
from workflow_coordinator.evidence import PRODUCTION_EVIDENCE_RUNNER, prepare_evidence_commands
from workflow_coordinator.model import EvidenceCommand
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.slice4 import register_checkout, run_real_one_hop

repository = Path({repository!r})
state = Path({state_root!r})
association = register_checkout(state, repository)
workflow = profile({{"work": phase({{"done": route("complete")}})}})
workflow = replace(workflow, phases={{
    "work": replace(workflow.phases["work"], authorized_scope=("PROOF.md",), evidence=("block",)),
}})
head = subprocess.run(
    ("git", "-C", str(repository), "rev-parse", "HEAD"),
    text=True, capture_output=True, check=True,
).stdout.strip()
run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
components = {{
    "worker": PromptComponent("worker", "worker.txt", "PIN", "worker"),
    "testing": PromptComponent("testing", "testing.txt", "PIN", "testing"),
}}
prepared = prepare_evidence_commands(
    ("block",),
    {{"block": EvidenceCommand((sys.executable, "-c", {evidence_code!r}), 30)}},
    repository,
)
commands = {{command.command_name: command for command in prepared}}
run_real_one_hop(
    run, workflow, repository, components, state_root=state, association=association,
    agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
    task_payload="fixture", invocation_id="INV-1", timeout_seconds=5,
    model="explicit-test-model", reasoning_effort="high", executable={executable!r},
    evidence_runner=PRODUCTION_EVIDENCE_RUNNER, evidence_commands=commands,
)
"""


def test_real_engine_process_death_during_evidence_after_trusted_commit(
    repository: Path, tmp_path: Path,
):
    """Plan 2.4 (P4 precedes P6), 2.5 M2 / the W4 row of its table, L11, and
    5.7's "the library can reconcile such a marker... but no production
    path calls it for a dead engine".

    A real, separate OS process runs the unmodified engine-side Hop code
    (``run_real_one_hop`` -> ``run_one_hop``) against a disposable
    repository: it makes its trusted commit, then starts a real evidence
    command that blocks. Once that evidence command's own sentinel proves
    it has started -- which can only happen after the trusted commit landed
    -- the engine process itself is killed with ``SIGKILL`` (a real process
    death, not a simulated exception). This pins:

    * the commit stands; nothing records the Hop as complete (no
      ``checkpoint.json``, no ``execution-evidence.json``); the dispatch
      marker and the pre-Hop ``run.json`` are exactly as P1 left them;
    * L11: the evidence child is not contained in the engine's own process
      group and survives the engine's death as a live orphan;
    * the engine *library* itself, called again directly (the lowest-level
      equivalent of the next dispatch attempt / `wfc resume`), reconciles
      the marker to a charged ``uncertain_dispatch`` Hop carrying the
      already-landed commit, in exactly the same two-call shape as Group 2 --
      without ever invoking the provider. The plan's own point stands
      alongside this: no *production* path takes this route for a dead
      engine, because the frontdoor classifies any Run with a live marker
      as ``interrupted`` before anything like this is ever invoked again
      (pinned separately in ``tests/unit/test_lifecycle_crash_matrix.py``).
    """

    state = tmp_path / "external"
    executable = _fake(tmp_path, _COMMIT_SCRIPT)
    sentinel = tmp_path / "evidence-started.pid"
    evidence_code = (
        "import os, pathlib, time\n"
        f"pathlib.Path({str(sentinel)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    driver = tmp_path / "driver.py"
    driver.write_text(
        _HOP_DRIVER_TEMPLATE.format(
            repo_root=str(REPO_ROOT), src=str(SRC_DIR), repository=str(repository),
            state_root=str(state), evidence_code=evidence_code, executable=str(executable),
        ),
        encoding="utf-8",
    )
    head = git(repository, "rev-parse", "HEAD")

    engine = subprocess.Popen(
        [sys.executable, str(driver)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    evidence_pid: int | None = None
    try:
        deadline = time.monotonic() + 20
        while not sentinel.exists() and time.monotonic() < deadline:
            if engine.poll() is not None:
                out, err = engine.communicate(timeout=5)
                pytest.fail(
                    "the engine driver exited before evidence started: "
                    f"returncode={engine.returncode} stdout={out!r} stderr={err!r}"
                )
            time.sleep(0.05)
        assert sentinel.exists(), "the evidence command never started before the deadline"
        evidence_pid = int(sentinel.read_text())

        # Evidence (P6) runs strictly after the trusted commit (P4), so by
        # the time the sentinel exists, the commit is already landed.
        assert git(repository, "rev-parse", "HEAD") != head

        os.kill(engine.pid, signal.SIGKILL)
        engine.wait(timeout=10)

        os.kill(evidence_pid, 0)  # L11: does not raise -- still alive, orphaned.

        association = register_checkout(state, repository)
        run_root = state / "checkouts" / association.checkout_id
        assert (run_root / "dispatch.json").exists()
        pre_hop_run = load_run(run_root / "run.json")
        assert pre_hop_run.hop_used == 0
        assert not (run_root / "checkpoint.json").exists()
        assert not (run_root / "execution-evidence.json").exists()
        assert git(repository, "rev-list", "--count", f"{head}..HEAD") == "1"

        workflow = _worker_only_evidence_profile(("block",))
        recovered = run_real_one_hop(
            pre_hop_run, workflow, repository, _components(), state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
            task_payload="fixture", invocation_id="INV-should-not-be-used", timeout_seconds=2,
            executable="/nonexistent/should-never-be-invoked",
        )
        assert recovered.vertical is None
        assert recovered.run.hop_used == 1
        assert recovered.run.hops[-1].role == "uncertain_dispatch"
        assert recovered.run.hops[-1].outcome == "uncertain"
        assert recovered.run.hops[-1].actual_commits
        assert recovered.run.status.value == "reconcile_required"
        assert (run_root / "dispatch.json").exists(), "not settled by the first reconciling call"

        settled = run_real_one_hop(
            recovered.run, workflow, repository, _components(), state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
            task_payload="fixture", invocation_id="INV-should-not-be-used-2", timeout_seconds=2,
            executable="/nonexistent/should-never-be-invoked",
        )
        assert settled.run == recovered.run
        assert not (run_root / "dispatch.json").exists()
    finally:
        if engine.poll() is None:
            engine.kill()
            engine.wait(timeout=10)
        if evidence_pid is not None:
            try:
                os.kill(evidence_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


# --------------------------------------------------------------------------
# Group 4: a passing evidence observation lost to a crash before anything
# durable is written (W5). Plan 2.8 L7, 5.8 scenario 5.
# --------------------------------------------------------------------------

def test_passing_evidence_observation_is_lost_when_the_crash_precedes_persistence(
    repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Plan 5.8 scenario 5, "Evidence passed, then a crash before it was
    stored": the evidence command genuinely runs and would pass, but an
    in-process exception immediately afterwards (here: ``vertical.
    observe_repository``, the first thing ``run_one_hop`` calls once
    evidence has returned, ``vertical.py:438``) is caught by the same
    outer ``except Exception`` as Group 2, so the Hop is charged
    ``uncertain_dispatch`` from Git facts alone. The pass is nowhere
    durable (no ``execution-evidence.json``), matching the plan's "lost;
    the Hop cannot be completed" -- and, as in Group 2, settling the
    charged Hop never re-runs the lost evidence.
    """

    state = tmp_path / "external"
    association = register_checkout(state, repository)
    executable = _fake(tmp_path, _COMMIT_SCRIPT)
    workflow = _worker_only_evidence_profile(("check",))
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)

    evidence_ran = tmp_path / "evidence-ran"
    prepared = prepare_evidence_commands(
        ("check",),
        {"check": EvidenceCommand(
            (sys.executable, "-c", f"import pathlib; pathlib.Path({str(evidence_ran)!r}).write_text('1')"), 10,
        )},
        repository,
    )
    commands = {command.command_name: command for command in prepared}

    import workflow_coordinator.vertical as vertical

    monkeypatch.setattr(
        vertical, "observe_repository",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("simulated crash after evidence passed, before persistence")
        ),
    )

    outcome = run_real_one_hop(
        run, workflow, repository, _components(), state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-1", timeout_seconds=2,
        model="explicit-test-model", reasoning_effort="high", executable=str(executable),
        evidence_runner=PRODUCTION_EVIDENCE_RUNNER, evidence_commands=commands,
    )

    run_root = state / "checkouts" / association.checkout_id
    assert evidence_ran.exists(), "the check genuinely ran and would have been a clean pass"
    assert outcome.vertical is None
    assert outcome.run.hops[-1].role == "uncertain_dispatch"
    assert outcome.run.hops[-1].outcome == "uncertain"
    assert not (run_root / "execution-evidence.json").exists(), "the pass is nowhere durable"
    assert (run_root / "dispatch.json").exists()

    evidence_ran.unlink()
    settled = run_real_one_hop(
        outcome.run, workflow, repository, _components(), state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-should-not-be-used", timeout_seconds=2,
        executable="/nonexistent/should-never-be-invoked",
    )
    assert not evidence_ran.exists(), "settling the charged Hop must not re-run the lost evidence"
    assert not (run_root / "dispatch.json").exists()
    assert settled.run == outcome.run


# --------------------------------------------------------------------------
# Group 5: what `wfc resume` actually answers for the two conclusive
# evidence stop shapes Group 1 proves the reducer produces. Reuses
# ``tests/fixtures/bp4/fake_engine.py`` read-only, exactly as the already-
# committed ``test_mechanical_recovery_lifecycle.py`` does. Plan 9.1, 12.3.
# --------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _restore_engine_command():
    original = L._ENGINE_COMMAND
    yield
    L._ENGINE_COMMAND = original


@pytest.fixture(autouse=True)
def _clear_fake_engine_env():
    yield
    for name in ("WFC_FAKE_ENGINE_MODE", "WFC_FAKE_ENGINE_MECHANICAL_STOP_REASON", "WFC_FAKE_ENGINE_RUN_ID"):
        os.environ.pop(name, None)


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home / "wfc"


@pytest.fixture
def consumer_repository(tmp_path: Path) -> Path:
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
        "init", "--repository", str(repo), "--scope-ceiling", "src",
        "--evidence-repository", str(tmp_path / "evidence-repo"),
    ]) == 0
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repo


def _write_consumer_request(repository: Path, path: Path) -> Path:
    head = git(repository, "rev-parse", "HEAD")
    data = {
        "schema_version": 1, "commission_id": "wfc-evidence-recovery-s1", "work_item_id": "WI-EVIDENCE-S1",
        "authority_source": "test authorizes this bounded lifecycle.", "program": {"id": "simple", "revision": "v1"},
        "task": {
            "title": "evidence recovery characterization", "body": "exercise evidence-caused stop recovery",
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


_CONSUMER_OVERRIDES = {"implement": {"adapter": "codex_cli", "model": "fixture-model", "reasoning": "medium"}}


def _run_mechanical_fake_engine(
    consumer_repository: Path, tmp_path: Path, *, stop_reason: str,
) -> L.LifecycleResult:
    os.environ["WFC_FAKE_ENGINE_MODE"] = "mechanical_awaiting_human"
    os.environ["WFC_FAKE_ENGINE_MECHANICAL_STOP_REASON"] = stop_reason
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    request_path = _write_consumer_request(consumer_repository, tmp_path / "request.yaml")
    inputs = L.RunInputs(
        repository=consumer_repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
        target_dir=None, overrides=_CONSUMER_OVERRIDES, executable=str(FAKE_PROVIDER),
        hop_timeout_seconds=60.0, confirm=lambda a, b: True,
    )
    return L.run_lifecycle(inputs)


def test_wfc_resume_refuses_an_evidence_error_mechanical_stop_by_name(
    consumer_repository: Path, tmp_path: Path, state_home: Path,
):
    """Plan 12 deliverable 3 / 9.1's "an evidence error or timeout still
    stops mechanically and is not routed": ``mechanical_preemption:`` is the
    exact prefix Group 1's real timeout/signal tests prove the reducer
    writes. Fed into the real frontdoor classification/resume path (via the
    existing fake-engine fixture, used exactly as the already-committed
    ``test_mechanical_recovery_lifecycle.py`` uses it for its own non-
    recoverable-anomaly case), `wfc resume` recognizes the prefix, finds the
    anomaly text is not in the small recoverable durable-artifact class, and
    refuses by name -- it does not silently reclassify or mutate anything.
    """

    result = _run_mechanical_fake_engine(
        consumer_repository, tmp_path, stop_reason="mechanical_preemption:timeout after 900s",
    )
    assert result.classification == "awaiting_human"

    recovered = L.resume_lifecycle(consumer_repository)
    assert recovered.classification == "refused_not_recoverable"
    assert "recoverable durable-artifact anomaly class" in recovered.message


def test_wfc_resume_treats_a_clean_evidence_failure_without_route_as_an_ordinary_human_stop(
    consumer_repository: Path, tmp_path: Path, state_home: Path,
):
    """Contrasts with the test above: ``required_evidence_failed_without_
    route`` (Group 1's clean-failure case) carries no ``mechanical_
    preemption:`` prefix, so it was never a candidate for the mechanical-
    recovery predicate at all (``reducer.diagnose_mechanical_recovery_
    eligibility`` returns ``(None, None)``, its documented scope gate).
    `wfc resume` therefore falls back to its older, unrelated behavior for
    an ordinary semantic ``awaiting_human`` stop: an explicit no-op, not a
    named refusal. The two conclusive evidence outcomes the reducer can
    produce are consequently resumed quite differently today, even though
    neither recovers the Run -- a distinction the plan does not itself
    draw out.
    """

    result = _run_mechanical_fake_engine(
        consumer_repository, tmp_path, stop_reason="required_evidence_failed_without_route",
    )
    assert result.classification == "awaiting_human"

    recovered = L.resume_lifecycle(consumer_repository)
    assert recovered.classification == "awaiting_human"
    assert recovered.message == "lifecycle already classified (no-op)"
