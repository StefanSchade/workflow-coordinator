"""R-3, WI-WFC-EVIDENCE-RECOVERY-R3-001: `wfc resume` completes one
interrupted accepted Hop, exactly once -- end to end, through the real
engine.

This is the slice's acceptance proof, and it is deliberately the *least*
simulated test in the file set: every scenario drives
``frontdoor.lifecycle.run_lifecycle``/``resume_lifecycle`` with the real
engine re-entered as a real subprocess (``tests/fixtures/bp9/wfc_entry.py``,
the same ``cli:main`` body the installed console script points at), the real
reducer, the real Hop journal, real Git and a real shell evidence command.
Only the provider is a fixture (``tests/fixtures/bp9/scripted_provider.py``,
unchanged), and the number of times it was actually invoked is itself an
assertion -- that is how "no second agent invocation" is proven rather than
asserted.

What makes a ``reconcile`` phase available at all: no program WFC offers
declares ``evidence_inconclusive``, by design (S-4 is where ``robust@v2``
would). These tests therefore patch the *compiler's own* ``simple@v1``
literal for the duration of one test, so the profile that is compiled,
materialized, committed, re-verified by the Front Door and read by the
engine is one consistent hand-built program. Nothing in the product is
patched.

The evidence command is a committed shell script driven by a behaviour plan
file outside the repository: one line per invocation (``pass``, ``fail``,
``signal``, ``hang``, ``escape``), so a test can decide what the baseline
probe, the Hop's own attempt and each resumed attempt do, and can count the
invocations exactly.

Stated limits, so nothing here is read as more than it is:

* No power loss is simulated. The kill tests end a real process with
  ``SIGKILL``; whether an ``fsync`` survives a power cut is a platform
  property this suite cannot observe (checkpoint A2/A3, unchanged by R-3).
* The liveness residue is *shown*, not closed: the "escape" scenario below
  proves the liveness lock catches a descendant that leaves its process
  group while keeping the inherited descriptor, which is exactly the case
  the process-group signal alone would miss. A descendant that also closes
  the descriptor is invisible to both, which is checkpoint K5's stated
  residue and is reported in the preview rather than tested away.
* Two windows are microseconds wide and cannot be hit by killing a process:
  a crash *between* an attempt's completion record and the reduction. Those
  two tests produce that window by appending the completed attempt through
  the real ``HopJournalWriter`` with the real marker identity -- exactly
  what the engine writes -- and each says so in its own docstring. The
  pending state they start from, and the resume they exercise, are real.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from io import StringIO
from pathlib import Path

import pytest
import yaml

from workflow_coordinator import commissioning
from workflow_coordinator.evidence import (
    acquire_evidence_liveness_lock,
    evidence_liveness_path,
    prepare_evidence_commands,
)
from workflow_coordinator.frontdoor import journal as J
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.audit import project_audit
from workflow_coordinator.frontdoor.cli import main as cli_main
from workflow_coordinator.frontdoor.report import build_report
from workflow_coordinator.hop_journal import (
    EVIDENCE_ATTEMPT_COMPLETED,
    EVIDENCE_ATTEMPT_STARTED,
    HOP_ACCEPTED,
    HopIdentity,
    HopJournalWriter,
    hop_journal_path,
    read_hop_journal,
)
from workflow_coordinator.model import EvidenceCommand
from workflow_coordinator.persistence import load_dispatch_marker
from workflow_coordinator.reducer import (
    EVIDENCE_PROCESS_ALIVE_STOP_REASON,
    HOP_COMPLETION_RECONCILE_REASON,
)
from workflow_coordinator.serialization import load_run
from workflow_coordinator.slice4 import (
    HopCompletionRefused,
    complete_accepted_hop,
    validate_checkout,
)
from tests.support import scripted_provider_wrapper, simulated_observation

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
WFC_ENTRY = FIXTURES / "bp9" / "wfc_entry.py"
SCRIPTED_PROVIDER = FIXTURES / "bp9" / "scripted_provider.py"

_OVERRIDES = {"implement": {"adapter": "codex_cli", "model": "fixture-model", "reasoning": "medium"}}


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _restore_engine_command():
    original = L._ENGINE_COMMAND
    yield
    L._ENGINE_COMMAND = original


def _provider(tmp_path: Path) -> Path:
    """The executable every Run here launches. It names the script the last
    `_write_script`/`_write_review_script` wrote: the Codex provider receives
    WFC's composed environment, never the launch environment."""
    return tmp_path / "scripted-provider"


def _use_script(tmp_path: Path, script: Path) -> None:
    scripted_provider_wrapper(SCRIPTED_PROVIDER, "WFC_BP9_SCRIPT", script, wrapper=_provider(tmp_path))


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home / "wfc"


@pytest.fixture
def evidence_path(tmp_path: Path) -> Path:
    return tmp_path / "evidence"


@pytest.fixture
def behaviour(tmp_path: Path) -> Path:
    """The evidence command's behaviour plan: one line per invocation."""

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
def reconcile_program(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compile ``simple@v1``'s one Worker phase with ``evidence_inconclusive:
    reconcile``.

    Patched in the *compiler*, so the profile the Front Door compiles, the
    bytes it commits, the digest it re-verifies on resume and the file the
    engine subprocess reads are one and the same program. The shipped
    literal is untouched on disk; this is the "hand-built profile" the
    Commission asks R-3 to be proven with.
    """

    original = commissioning._simple_template

    def patched():
        template = original()
        template["phases"]["implement"]["evidence_inconclusive"] = "reconcile"
        return template

    monkeypatch.setattr(commissioning, "_simple_template", patched)


@pytest.fixture
def repairing_reconcile_program(monkeypatch: pytest.MonkeyPatch) -> None:
    """``reconcile_program``, plus a reserved self-loop for a failed gate.

    The one program shape in which a *second* dispatch follows a Hop whose
    evidence command exited with a verdict -- which is what the N1 scenario
    needs: the leftover process of the first Hop's evidence is still holding
    the Run's liveness descriptor when the repair Hop is dispatched.
    """

    original = commissioning._simple_template

    def patched():
        template = original()
        phase = template["phases"]["implement"]
        phase["evidence_inconclusive"] = "reconcile"
        phase["evidence_failure_route"] = "evidence_repair"
        phase["routes"]["evidence_repair"] = {"effect": "goto", "target": "implement"}
        return template

    monkeypatch.setattr(commissioning, "_simple_template", patched)


@pytest.fixture
def repository(
    tmp_path: Path, evidence_path: Path, behaviour: Path, counter: Path, sentinel: Path,
) -> Path:
    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks" / "check.sh"
    # One invocation, one planned behaviour. ``signal`` kills the command
    # itself (an `error` Observation, which is the inconclusive verdict);
    # ``hang`` blocks so the engine can be killed during evidence;
    # ``escape`` additionally leaves a descendant that leaves the process
    # group while keeping every inherited descriptor.
    check.write_text(
        "#!/bin/sh\n"
        f'COUNTER="{counter}"\n'
        f'PLAN="{behaviour}"\n'
        f'SENTINEL="{sentinel}"\n'
        # Exported so the ``escape`` branch's own new-session shell can see
        # it: that command is single-quoted on purpose, so this shell must
        # not be the one expanding it.
        "export SENTINEL\n"
        'N=$(cat "$COUNTER" 2>/dev/null || echo 0)\n'
        "N=$((N+1))\n"
        'printf "%s" "$N" > "$COUNTER"\n'
        'STEP=$(sed -n "${N}p" "$PLAN")\n'
        'case "$STEP" in\n'
        "  fail) exit 7 ;;\n"
        "  signal) kill -9 $$ ;;\n"
        '  hang) printf "%s" "$$" > "$SENTINEL"; sleep 600 ;;\n'
        '  escape) setsid sh -c \'printf "%s" "$$" > "$SENTINEL"; sleep 600\' &\n'
        '        while [ ! -s "$SENTINEL" ]; do sleep 0.05; done\n'
        "        sleep 600 ;;\n"
        # ``leak`` is ``escape``'s normally exiting sibling (feature review
        # N1): the command itself fails -- so the profile's own
        # evidence-failure route dispatches a further Hop -- but it leaves a
        # descendant behind that kept the inherited liveness descriptor. The
        # descendant's standard streams go to /dev/null so this command's
        # own pipes close when it exits, which is what makes it a *verdict*
        # rather than a timeout.
        '  leak) setsid sh -c \'printf "%s" "$$" > "$SENTINEL"; exec sleep 600\' \\\n'
        "        </dev/null >/dev/null 2>&1 &\n"
        '        while [ ! -s "$SENTINEL" ]; do sleep 0.05; done\n'
        "        exit 7 ;;\n"
        "  *) exit 0 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable consumer repository")

    (repo / "docs" / "reviews").mkdir(parents=True)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "--allow-empty", "-m", "chore: seed review artifact directory")

    assert cli_main([
        "init", "--repository", str(repo), "--scope-ceiling", "src", "--boundary", "direct",
        "--scope-ceiling", "docs", "--evidence-repository", str(evidence_path),
    ]) == 0
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repo


def _write_request(repository: Path, path: Path) -> Path:
    head = git(repository, "rev-parse", "HEAD")
    data = {
        "schema_version": 1, "commission_id": "wfc-hop-completion",
        "work_item_id": "WI-HOP-COMPLETION",
        "authority_source": "test authorizes this bounded lifecycle.",
        "program": {"id": "simple", "revision": "v1"},
        "task": {
            "title": "hop completion task", "body": "exercise bounded Hop-completion recovery",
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


def _write_script(tmp_path: Path, *, commit: bool = True) -> Path:
    """One scripted provider step: the Worker edits a file in scope and asks
    the Coordinator to commit it, then requests ``simple@v1``'s one route."""

    step = {
        "expect_phase": "implement",
        "write": {"src/app.txt": "hello from the worker\n"},
        "result": {
            "schema_version": 1,
            "disposition": "completed",
            "requested_route": "accept",
            "scope_changed": False,
            "requires_human": False,
            "escalation": None,
            "findings": [],
            "claimed_commits": [],
            "evidence_refs": [],
            "summary": "worker edited src/app.txt; the task-check governs completion.",
        },
    }
    if commit:
        step["result"]["commit_intent"] = {
            "paths": ["src/app.txt"], "type": "feat",
            "description": "edit the application text",
        }
    script = tmp_path / "provider-script.json"
    script.write_text(json.dumps([step]), encoding="utf-8")
    script.with_name(script.name + ".cursor").unlink(missing_ok=True)
    _use_script(tmp_path, script)
    return script


def _run(repository: Path, tmp_path: Path) -> L.LifecycleResult:
    L._ENGINE_COMMAND = (sys.executable, str(WFC_ENTRY))
    request_path = _write_request(repository, tmp_path / "request.yaml")
    return L.run_lifecycle(L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
        target_dir=None, overrides=_OVERRIDES, executable=str(_provider(tmp_path)),
        hop_timeout_seconds=120.0, confirm=lambda a, b: True,
    ))


def _provider_invocations(script: Path) -> int:
    cursor = script.with_name(script.name + ".cursor")
    return int(cursor.read_text(encoding="utf-8")) if cursor.is_file() else 0


def _evidence_invocations(counter: Path) -> int:
    return int(counter.read_text(encoding="utf-8")) if counter.is_file() else 0


def _run_json(result: L.LifecycleResult) -> Path:
    return Path(result.checkout_state_root) / "run.json"


def _marker(result: L.LifecycleResult) -> Path:
    return Path(result.checkout_state_root) / "dispatch.json"


def _journal_kinds(result: L.LifecycleResult) -> list[str]:
    records = read_hop_journal(hop_journal_path(Path(result.checkout_state_root)))
    return [record.kind for record in records]


def _checkout_journal(repository: Path) -> tuple[Path, J.Journal]:
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    return checkout_dir, J.Journal(checkout_dir / "journal.jsonl")


# --------------------------------------------------------------------------
# The pending stop, and completing it exactly once.
# --------------------------------------------------------------------------

def _pending_run(repository: Path, tmp_path: Path, behaviour: Path) -> tuple[L.LifecycleResult, Path]:
    """Drive one real Hop whose evidence is killed: the Hop goes pending."""

    behaviour.write_text("pass\nsignal\npass\n", encoding="utf-8")
    script = _write_script(tmp_path)
    result = _run(repository, tmp_path)
    assert result.classification == "reconcile_required", result.message
    return result, script


def test_an_inconclusive_gate_leaves_the_hop_charged_pending_and_unreduced(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path,
):
    result, script = _pending_run(repository, tmp_path, behaviour)

    run = load_run(_run_json(result))
    assert run.reconcile_reason == HOP_COMPLETION_RECONCILE_REASON
    assert run.stop_reason == "reconcile_requires_explicit_resume"
    assert run.hop_used == 1
    hop = run.hops[-1]
    # Charged, accepted, and deliberately not reduced: no route, no stop
    # reason of its own, no Finding delta.
    assert hop.hop_id == "H001"
    assert hop.applied_route is None and hop.stop_reason is None
    assert hop.finding_delta_ids == ()
    assert hop.attribution == "agent"
    # The marker stays: it is what correlates this Run with the journal's Hop.
    assert _marker(result).is_file()
    # The Worker's commit landed once and the Hop's end HEAD is that commit.
    assert hop.end_head == git(repository, "rev-parse", "HEAD")
    assert len(hop.actual_commits) == 1
    # The journal holds the accepted result and the one interrupted attempt.
    assert _journal_kinds(result).count(HOP_ACCEPTED) == 1
    assert _journal_kinds(result).count(EVIDENCE_ATTEMPT_STARTED) == 1
    assert _provider_invocations(script) == 1
    assert _evidence_invocations(counter) == 2  # the baseline probe, then the Hop


def test_resume_completes_the_pending_hop_exactly_once(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path,
):
    """The acceptance criterion: one `wfc resume`, one further evidence
    attempt, no second provider call, no second commit, no second charge, one
    reduction."""

    result, script = _pending_run(repository, tmp_path, behaviour)
    head_before = git(repository, "rev-parse", "HEAD")
    commits_before = git(repository, "rev-list", "--count", "HEAD")

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "completed", resumed.message
    assert resumed.run_id == result.run_id  # the identical Run.
    assert "hop_completion" in resumed.message
    run = load_run(_run_json(result))
    assert run.status.value == "completed"
    assert run.hop_used == 1  # the completion charged nothing.
    assert run.hops[-1].applied_route == "accept"
    assert not _marker(result).exists()  # retired, after the reduction.
    # No second commit, and the Hop's commit is still the only one.
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert git(repository, "rev-list", "--count", "HEAD") == commits_before
    # No second agent invocation, and exactly one further evidence attempt.
    assert _provider_invocations(script) == 1
    assert _evidence_invocations(counter) == 3
    kinds = _journal_kinds(result)
    assert kinds.count(HOP_ACCEPTED) == 1
    assert kinds.count(EVIDENCE_ATTEMPT_STARTED) == 2
    assert kinds.count(EVIDENCE_ATTEMPT_COMPLETED) == 2
    records = read_hop_journal(hop_journal_path(Path(result.checkout_state_root)))
    triggers = [
        record.data["trigger"] for record in records
        if record.kind == EVIDENCE_ATTEMPT_STARTED
    ]
    assert triggers == ["initial", "resume"]
    # The recovery is recorded as its own class, with what it proved.
    _, journal = _checkout_journal(repository)
    intent = journal.latest(("mechanical_recovery_intent",))
    assert intent is not None
    assert intent.data["recovery_class"] == "hop_completion"
    assert intent.data["interrupted_hop_id"] == "H001"
    assert intent.data["hop_used_at_resume"] == 1
    assert "evidence attempt 2 of 3" in intent.data["proven"]


def test_a_resumed_hop_whose_evidence_now_fails_takes_the_v1_failure_path(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path,
):
    """The disposition is the profile's, not the recovery's: ``simple@v1``
    declares no failure route, so a conclusive ``fail`` on the resumed
    attempt stops exactly as it does without any interruption."""

    behaviour.write_text("pass\nsignal\nfail\n", encoding="utf-8")
    _write_script(tmp_path)
    result = _run(repository, tmp_path)
    assert result.classification == "reconcile_required"

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "awaiting_human", resumed.message
    run = load_run(_run_json(result))
    assert run.stop_reason == "required_evidence_failed_without_route"
    assert run.hop_used == 1
    assert not _marker(result).exists()


def test_the_attempt_cap_ends_in_the_unchanged_mechanical_stop_and_then_refuses(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path,
):
    """Bounded retries, from durable records: three attempts in all, then
    today's terminal mechanical stop -- and a further `wfc resume` refuses by
    name instead of trying a fourth."""

    behaviour.write_text("pass\nsignal\nsignal\nsignal\n", encoding="utf-8")
    _write_script(tmp_path)
    result = _run(repository, tmp_path)
    assert result.classification == "reconcile_required"

    second = L.resume_lifecycle(repository)
    assert second.classification == "reconcile_required", second.message
    assert load_run(_run_json(result)).reconcile_reason == HOP_COMPLETION_RECONCILE_REASON

    third = L.resume_lifecycle(repository)
    assert third.classification == "awaiting_human", third.message
    run = load_run(_run_json(result))
    assert run.stop_reason.startswith("mechanical_preemption:")
    assert "terminated by signal 9" in run.stop_reason
    assert run.hop_used == 1
    assert _evidence_invocations(counter) == 4  # probe plus three attempts.
    assert _journal_kinds(result).count(EVIDENCE_ATTEMPT_STARTED) == 3

    # Past the terminal stop, the class refuses rather than spending a fourth.
    fourth = L.resume_lifecycle(repository)
    assert fourth.classification in {"refused_not_recoverable", "awaiting_human"}
    assert _evidence_invocations(counter) == 4


def test_preview_states_the_decision_and_the_residue_and_changes_nothing(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path,
):
    result, _ = _pending_run(repository, tmp_path, behaviour)
    run_path = _run_json(result)
    before_run = run_path.read_bytes()
    before_marker = _marker(result).read_bytes()
    journal_file = hop_journal_path(Path(result.checkout_state_root))
    before_journal = journal_file.read_bytes()
    checkout_dir, journal = _checkout_journal(repository)
    before_records = len(journal.read_all())
    before_head = git(repository, "rev-parse", "HEAD")

    out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=out)

    assert preview.classification == L.RECOVERY_PREVIEW_CLASSIFICATION
    assert "would proceed for class hop_completion" in preview.message
    text = out.getvalue()
    assert "RECOVERY PREVIEW (nothing was changed)" in text
    assert "recovery class    hop_completion" in text
    assert "accepted hop      H001" in text
    assert "completing head   " in text
    assert "attempt 2 of 3 would run the whole declared sequence again" in text
    assert "last attempt      1 recorded inconclusive" in text
    assert "liveness residue" in text
    assert "closed the inherited liveness descriptor" in text
    assert "complete this already-charged Hop exactly once" in text

    assert run_path.read_bytes() == before_run
    assert _marker(result).read_bytes() == before_marker
    assert journal_file.read_bytes() == before_journal
    assert len(journal.read_all()) == before_records
    assert git(repository, "rev-parse", "HEAD") == before_head
    assert _evidence_invocations(counter) == 2  # the preview ran no command.
    assert J.try_acquire_lock(checkout_dir) is not None  # no lock was left behind.


def test_repeated_resume_is_idempotent_after_the_hop_completed(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path,
):
    result, script = _pending_run(repository, tmp_path, behaviour)
    assert L.resume_lifecycle(repository).classification == "completed"
    run_bytes = _run_json(result).read_bytes()

    again = L.resume_lifecycle(repository)

    assert again.classification == "completed"
    assert again.message == "lifecycle already classified (no-op)"
    assert _run_json(result).read_bytes() == run_bytes
    assert _provider_invocations(script) == 1
    assert _evidence_invocations(counter) == 3


# --------------------------------------------------------------------------
# A genuine engine kill during evidence, then `wfc resume` -- the end-to-end
# proof the checkpoint lists as missing (E1).
# --------------------------------------------------------------------------

_DRIVER_TEMPLATE = """
import sys
sys.path.insert(0, {src!r})
from pathlib import Path
from workflow_coordinator import commissioning
from workflow_coordinator.frontdoor import lifecycle as L

{patch}
L._ENGINE_COMMAND = (sys.executable, {entry!r})
inputs = L.RunInputs(
    repository=Path({repository!r}), config_path=".wfc/config.yaml",
    request_path=Path({request!r}), target_dir=None,
    overrides={overrides!r},
    executable={executable!r}, hop_timeout_seconds=600.0, confirm=lambda a, b: True,
)
print("DRIVER RESULT:", L.run_lifecycle(inputs).classification)
"""

#: The driver subprocess compiles the Commission itself, so it needs the same
#: literal patch its in-process fixture applies. One per program under test.
_SIMPLE_RECONCILE_PATCH = """_original = commissioning._simple_template


def _patched():
    template = _original()
    template["phases"]["implement"]["evidence_inconclusive"] = "reconcile"
    return template


commissioning._simple_template = _patched
"""

_ROBUST_REVIEW_RECONCILE_PATCH = """_original = commissioning._robust_template


def _patched():
    template = _original()
    template["phases"]["broad_review"]["evidence_inconclusive"] = "reconcile"
    return template


commissioning._robust_template = _patched
"""

_REVIEW_OVERRIDES = {
    phase: {"adapter": "codex_cli", "model": "m", "reasoning": "medium"}
    for phase in ("implement", "broad_review", "correct", "focused_review")
}


def _start_driver(
    repository: Path, tmp_path: Path, *,
    patch: str = _SIMPLE_RECONCILE_PATCH,
    overrides: dict = _OVERRIDES,
    request: Path | None = None,
) -> subprocess.Popen:
    # The resume that follows runs in *this* process, so it needs the same
    # in-repository engine entry point the driver subprocess uses.
    L._ENGINE_COMMAND = (sys.executable, str(WFC_ENTRY))
    driver = tmp_path / "driver.py"
    driver.write_text(
        _DRIVER_TEMPLATE.format(
            src=str(Path(__file__).resolve().parents[2] / "src"),
            entry=str(WFC_ENTRY), repository=str(repository),
            request=str(
                request
                if request is not None
                else _write_request(repository, tmp_path / "request.yaml")
            ),
            executable=str(_provider(tmp_path)),
            patch=patch, overrides=overrides,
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


def _kill_group_and_reap(pid: int) -> None:
    """End a ``setsid`` descendant *and* its own children.

    ``sh -c`` may run its last command as a child rather than exec it, and
    that child inherits the same descriptors; ending only the session leader
    would leave the inherited liveness descriptor open in it. Because
    ``setsid`` made the leader its own group, one ``killpg`` covers both.
    """

    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    _kill_and_reap(pid)


def _kill_the_engine(repository: Path, driver: subprocess.Popen) -> None:
    """End the real, Front-Door-launched engine process with ``SIGKILL`` and
    let its own controller observe the death, exactly as a host that killed
    WFC would (plan 5.8, scenario 4)."""

    checkout_dir, journal = _checkout_journal(repository)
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


def test_a_real_engine_kill_during_evidence_is_completed_by_resume(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path, sentinel: Path,
):
    """E1, end to end: the engine is killed while its evidence command
    blocks, before it could charge or stop anything. ``wfc resume``
    normalizes the charge from the journal and completes the Hop once."""

    behaviour.write_text("pass\nhang\npass\n", encoding="utf-8")
    script = _write_script(tmp_path)
    driver = _start_driver(repository, tmp_path)
    try:
        evidence_pid = int(_await_file(sentinel))
        _kill_the_engine(repository, driver)
    finally:
        if driver.poll() is None:
            driver.kill()
    # P2: the evidence command does not survive its engine.
    deadline = time.time() + 20
    while _alive(evidence_pid) and time.time() < deadline:
        time.sleep(0.05)
    assert not _alive(evidence_pid), "the orphaned evidence command survived the engine"

    status = L.status_lifecycle(repository)
    assert status.classification == "interrupted"
    run_root = Path(status.checkout_state_root)
    # Nothing was charged and nothing was reduced: the Run is still the
    # pre-Hop snapshot, with the marker and the journal beside it.
    before = load_run(run_root / "run.json")
    assert before.hop_used == 0 and before.status.value == "ready"
    assert (run_root / "dispatch.json").is_file()
    kinds = [record.kind for record in read_hop_journal(hop_journal_path(run_root))]
    assert kinds.count(HOP_ACCEPTED) == 1
    assert kinds.count(EVIDENCE_ATTEMPT_STARTED) == 1
    assert kinds.count(EVIDENCE_ATTEMPT_COMPLETED) == 0  # the attempt is *unknown*.

    # The preview states this shape too -- admitted from `interrupted`, with
    # the commit the records name as the completing HEAD -- and changes
    # nothing (the Run is still uncharged below).
    out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=out)
    assert "would proceed for class hop_completion" in preview.message
    text = out.getvalue()
    assert "classification    interrupted" in text
    assert "accepted hop      H001" in text
    assert f"completing head   {git(repository, 'rev-parse', 'HEAD')}" in text
    assert "attempt 2 of 3 would run the whole declared sequence again" in text
    assert "last attempt      1 recorded no verdict (interrupted)" in text
    assert load_run(run_root / "run.json").hop_used == 0

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "completed", resumed.message
    assert "hop_completion" in resumed.message
    run = load_run(run_root / "run.json")
    assert run.hop_used == 1  # charged exactly once, by the recovery.
    assert run.hops[-1].hop_id == "H001"
    assert run.hops[-1].applied_route == "accept"
    assert not (run_root / "dispatch.json").exists()
    assert _provider_invocations(script) == 1  # no second agent invocation.
    assert _evidence_invocations(counter) == 3
    # Exactly one commit above the Commission commit: the Hop's own, made
    # before the kill and neither repeated nor adopted by the recovery.
    assert run.hops[-1].actual_commits == (git(repository, "rev-parse", "HEAD"),)
    assert git(repository, "rev-list", "--count", f"{run.hops[-1].base_head}..HEAD") == "1"


def test_an_evidence_descendant_that_escaped_its_group_refuses_the_resume(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path, sentinel: Path,
):
    """Checkpoint P3 and K5: a descendant that left its evidence command's
    process group -- which the group signal alone cannot catch -- still
    holds the inherited liveness descriptor, so the resume refuses by name
    and changes nothing. Once it is gone, the same resume completes.

    This is the complement of the residue the preview states: what is left
    uncovered is a descendant that *also* closes the descriptor.
    """

    behaviour.write_text("pass\nescape\npass\n", encoding="utf-8")
    script = _write_script(tmp_path)
    driver = _start_driver(repository, tmp_path)
    escaped = None
    try:
        escaped = int(_await_file(sentinel))
        _kill_the_engine(repository, driver)
        assert _alive(escaped), "the escaping descendant was expected to survive"

        refused = L.resume_lifecycle(repository)

        assert refused.classification == "refused_not_recoverable", refused.message
        assert "may still be alive" in refused.message
        run_root = Path(L.status_lifecycle(repository).checkout_state_root)
        assert (run_root / "dispatch.json").is_file()
        assert load_run(run_root / "run.json").hop_used == 0
        assert _evidence_invocations(counter) == 2  # no attempt was started.
    finally:
        if driver.poll() is None:
            driver.kill()
        if escaped is not None:
            _kill_group_and_reap(escaped)

    completed = L.resume_lifecycle(repository)

    assert completed.classification == "completed", completed.message
    assert _provider_invocations(script) == 1
    assert _evidence_invocations(counter) == 3


def test_a_refused_completion_of_an_uncharged_hop_writes_nothing_at_all(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path, sentinel: Path,
):
    """N2 (WI-WFC-EVIDENCE-RECOVERY-FIXES-002): the promise "every refusal
    precedes the first write" now holds for the *uncharged* shape too.

    The state is the real one a killed engine leaves. The completion is
    then called directly, with this Run's own profile and prepared command
    and with the liveness lock held, so the refusal under test is the one
    that used to come *after* the normalized pending Run had already been
    written. Every file of the Run must still be byte-identical.
    """

    behaviour.write_text("pass\nhang\npass\n", encoding="utf-8")
    script = _write_script(tmp_path)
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

    status = L.status_lifecycle(repository)
    state_root = Path(status.state_root)
    run_root = Path(status.checkout_state_root)
    run = load_run(run_root / "run.json")
    assert run.hop_used == 0 and run.status.value == "ready"  # uncharged.
    before = {
        path: path.read_bytes()
        for path in (
            run_root / "run.json",
            run_root / "dispatch.json",
            hop_journal_path(run_root),
        )
    }
    # The killed engine never wrote a checkpoint for this Hop; a refused
    # completion must not write one either.
    checkpoint_existed = (run_root / "checkpoint.json").exists()
    checkout_dir, journal = _checkout_journal(repository)
    authorized = journal.latest(("authorized",))
    assert authorized is not None
    profile = L._governing_profile(repository, checkout_dir, authorized)
    assert profile is not None
    prepared = prepare_evidence_commands(
        ("task-check",),
        {"task-check": EvidenceCommand(("sh", "checks/check.sh"), 60)},
        repository,
    )
    lock = acquire_evidence_liveness_lock(evidence_liveness_path(run_root))
    assert lock is not None
    try:
        with pytest.raises(HopCompletionRefused) as refusal:
            complete_accepted_hop(
                run, profile, repository, state_root=state_root,
                association=validate_checkout(state_root, repository),
                evidence_commands={prepared[0].command_name: prepared[0]},
            )
    finally:
        lock.release()

    assert "may still be alive" in str(refusal.value)
    for path, content in before.items():
        assert path.read_bytes() == content, path.name
    assert (run_root / "checkpoint.json").exists() is checkpoint_existed
    assert _evidence_invocations(counter) == 2  # no attempt was started.
    assert _provider_invocations(script) == 1


# --------------------------------------------------------------------------
# Refusals through the real `wfc resume`, and `v1` non-interference.
# --------------------------------------------------------------------------

def test_a_corrupt_journal_record_refuses_the_resume_and_changes_nothing(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path,
):
    result, _ = _pending_run(repository, tmp_path, behaviour)
    journal_file = hop_journal_path(Path(result.checkout_state_root))
    raw = bytearray(journal_file.read_bytes())
    # Flip one byte inside the *first* record's payload: a digest mismatch
    # that no ordinary crash can produce, so the whole file is refused.
    offset = raw.index(b'"base_head"')
    raw[offset + 3] = raw[offset + 3] ^ 0x01
    journal_file.write_bytes(bytes(raw))
    run_bytes = _run_json(result).read_bytes()
    marker_bytes = _marker(result).read_bytes()

    refused = L.resume_lifecycle(repository)

    assert refused.classification == "refused_not_recoverable", refused.message
    assert "the Hop journal could not be read" in refused.message
    assert _run_json(result).read_bytes() == run_bytes
    assert _marker(result).read_bytes() == marker_bytes
    assert _evidence_invocations(counter) == 2


def test_a_changed_implementation_identity_refuses_before_any_mutation(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, monkeypatch: pytest.MonkeyPatch,
):
    result, _ = _pending_run(repository, tmp_path, behaviour)
    run_bytes = _run_json(result).read_bytes()
    _, journal = _checkout_journal(repository)
    before_records = len(journal.read_all())

    monkeypatch.setattr(
        "workflow_coordinator.frontdoor.lifecycle.implementation_identity",
        lambda: "0" * 64,
    )
    refused = L.resume_lifecycle(repository)

    assert refused.classification == "refused_not_recoverable", refused.message
    assert "implementation identity" in refused.message
    assert _run_json(result).read_bytes() == run_bytes
    assert len(journal.read_all()) == before_records  # not even an intent.


def test_a_v1_program_is_untouched_by_this_slice(
    repository: Path, tmp_path: Path, state_home: Path, behaviour: Path, counter: Path,
):
    """D17 and I6: without the declaration, a Hop whose evidence is killed
    reaches exactly today's terminal mechanical stop -- no pending state, no
    new recovery class, and `wfc resume` no-ops as it always did."""

    behaviour.write_text("pass\nsignal\npass\n", encoding="utf-8")
    script = _write_script(tmp_path)
    result = _run(repository, tmp_path)

    assert result.classification == "awaiting_human", result.message
    run = load_run(_run_json(result))
    assert run.reconcile_reason is None
    assert run.stop_reason.startswith("mechanical_preemption:")
    assert "terminated by signal 9" in run.stop_reason
    assert run.hop_used == 1
    assert not _marker(result).exists()

    # `wfc resume` behaves exactly as it did before this slice: the
    # *pre-existing* durable-artifact predicate is the one in play (the stop
    # carries its `mechanical_preemption:` prefix) and it refuses by name,
    # for its own unchanged reason. R-3's class is never consulted.
    again = L.resume_lifecycle(repository)
    assert again.classification == "refused_not_recoverable"
    assert "not the recoverable durable-artifact anomaly class" in again.message
    assert "hop_completion" not in again.message
    assert _evidence_invocations(counter) == 2  # no attempt was repeated.
    assert _provider_invocations(script) == 1

    out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=out)
    assert "recovery would refuse" in preview.message
    text = out.getvalue()
    assert "recovery class    durable_artifact_anomaly" in text
    assert "hop_completion" not in text
    assert "liveness residue" not in text
    # The journal was still written for this `v1` Run (R-2 writes it for
    # every Run) and still decided nothing: no pending state, no second
    # attempt, and the marker retired at the Hop's own reduction.
    journal_file = hop_journal_path(Path(result.checkout_state_root))
    assert journal_file.is_file()
    kinds = [record.kind for record in read_hop_journal(journal_file)]
    assert kinds.count(EVIDENCE_ATTEMPT_STARTED) == 1


# --------------------------------------------------------------------------
# A gate *review* Hop: the value the plan says is largest here, because an
# evidence timeout no longer discards a completed review (plan 5.3/9.4).
# --------------------------------------------------------------------------

@pytest.fixture
def reconcile_review_program(monkeypatch: pytest.MonkeyPatch) -> None:
    """``robust@v1``'s gate review phase, declaring ``reconcile``.

    Patched in the compiler for the same reason as the Worker variant above:
    one consistent hand-built program, compiled, committed, re-verified and
    read by the engine. ``implement`` is left ungated exactly as the shipped
    literal has it, so the key sits only where evidence actually exists.
    """

    original = commissioning._robust_template

    def patched():
        template = original()
        template["phases"]["broad_review"]["evidence_inconclusive"] = "reconcile"
        return template

    monkeypatch.setattr(commissioning, "_robust_template", patched)


def _write_review_script(tmp_path: Path) -> Path:
    """The two scripted provider steps the gate-review scenarios share:
    the Worker's change, then a reviewer that commits its artifact and
    returns a blocking Finding with the ``correction`` route."""

    script_steps = [
        {
            "expect_phase": "implement",
            "write": {"src/app.txt": "worker change\n"},
            "result": {
                "schema_version": 1, "disposition": "completed",
                "requested_route": "broad_review", "scope_changed": False,
                "requires_human": False, "escalation": None, "findings": [],
                "claimed_commits": [], "evidence_refs": [],
                "summary": "worker change for the review to judge",
                "commit_intent": {
                    "paths": ["src/app.txt"], "type": "feat",
                    "description": "change the application text",
                },
            },
        },
        {
            "expect_phase": "broad_review",
            "write": {"docs/reviews/broad.md": "Found a blocking problem.\n"},
            "result": {
                "schema_version": 1, "disposition": "changes_required",
                "requested_route": "correction", "scope_changed": False,
                "requires_human": False, "escalation": None,
                "findings": [{
                    "finding_id": None, "invariant": "app.txt must greet properly",
                    "blocking": True, "proposed_state": "open",
                    "evidence_refs": ["docs/reviews/broad.md"],
                    "successor_ref": None, "new_material_evidence": True,
                }],
                "claimed_commits": [], "evidence_refs": [],
                "summary": "found a blocking issue",
                "commit_intent": {
                    "paths": ["docs/reviews/broad.md"], "type": "docs",
                    "description": "record the broad review",
                },
            },
        },
    ]
    script = tmp_path / "review-script.json"
    script.write_text(json.dumps(script_steps), encoding="utf-8")
    script.with_name(script.name + ".cursor").unlink(missing_ok=True)
    _use_script(tmp_path, script)
    return script


def _write_review_request(repository: Path, path: Path) -> Path:
    head = git(repository, "rev-parse", "HEAD")
    data = {
        "schema_version": 1, "commission_id": "wfc-hop-completion-review",
        "work_item_id": "WI-HOP-COMPLETION-REVIEW",
        "authority_source": "test authorizes this bounded lifecycle.",
        "program": {"id": "robust", "revision": "v1"},
        "task": {
            "title": "review completion task",
            "body": "exercise Hop-completion recovery on a gate review Hop",
            "acceptance": "task-check passes", "withheld_authority": "none beyond scope",
            "escalation_default": "stop on ambiguity",
        },
        "scope": ["src", "docs"],
        "personas": {
            "worker": "Bounded worker persona.",
            "independent_reviewer": "Independent reviewer persona.",
        },
        "evidence": {"argv": ["sh", "checks/check.sh"], "timeout_seconds": 60},
        # Two Hops exactly: the Worker's and the reviewer's. The reviewer's
        # own requested route then needs a third, which the budget refuses --
        # the honest budget stop, with the Finding already applied.
        "max_autonomous_hops": 2, "durable_artifacts": {
            "broad_review": ["docs/reviews/broad.md"],
            "focused_review": ["docs/reviews/focused.md"],
        },
        "guidance": {"path": "GUIDANCE.md", "source_commit": head},
    }
    path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


def test_a_resumed_gate_review_applies_its_own_stored_verdict_and_findings(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_review_program: None,
    behaviour: Path, counter: Path,
):
    """The reviewer ran, committed its artifact and returned a verdict; only
    its gate was killed. Completing the Hop applies *that* verdict and *its*
    Finding deltas, with no reviewer invocation -- and the route it asked for
    then stops on the budget, with the Finding kept."""

    # The probe, then the review Hop's killed gate, then the resumed attempt.
    # (``implement`` declares no evidence, so it runs no command.)
    behaviour.write_text("pass\nsignal\npass\n", encoding="utf-8")
    script = _write_review_script(tmp_path)

    L._ENGINE_COMMAND = (sys.executable, str(WFC_ENTRY))
    result = L.run_lifecycle(L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH,
        request_path=_write_review_request(repository, tmp_path / "request.yaml"),
        target_dir=None, overrides=_REVIEW_OVERRIDES,
        executable=str(_provider(tmp_path)), hop_timeout_seconds=120.0,
        confirm=lambda a, b: True,
    ))

    assert result.classification == "reconcile_required", result.message
    pending = load_run(_run_json(result))
    assert pending.reconcile_reason == HOP_COMPLETION_RECONCILE_REASON
    assert pending.hop_used == 2
    assert pending.hops[-1].role == "independent_reviewer"
    # Not yet reduced, so the reviewer's Finding is not applied yet either.
    assert pending.findings == ()
    assert _provider_invocations(script) == 2

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "awaiting_human_budget", resumed.message
    run = load_run(_run_json(result))
    # The reviewer's own verdict and Finding delta, applied from the stored
    # result by the unchanged reducer -- with no third provider call.
    assert _provider_invocations(script) == 2
    assert len(run.findings) == 1
    finding = run.findings[0]
    assert finding.invariant == "app.txt must greet properly"
    assert finding.blocking is True
    assert finding.state.value == "open"
    assert finding.introduced_by_hop == "H002"
    assert run.hops[-1].finding_delta_ids == (finding.finding_id,)
    # The route it asked for needs a Hop and none is left: the honest budget
    # stop, with the route unapplied and every charged Hop kept.
    assert run.stop_reason == "autonomous_hop_budget_exhausted"
    assert run.hops[-1].applied_route is None
    # (A schema-2 Run does not persist `requested_route`; that is unchanged.)
    assert run.hop_used == run.hop_limit == 2
    assert not _marker(result).exists()
    assert _evidence_invocations(counter) == 3


def test_a_real_engine_kill_during_a_gate_reviews_evidence_is_completed_by_resume(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_review_program: None,
    behaviour: Path, counter: Path, sentinel: Path,
):
    """B1 (WI-WFC-EVIDENCE-RECOVERY-FIXES-002) at this layer: the same gate
    review Hop, but ended by a real ``SIGKILL`` of the engine rather than by
    a signalled check -- so the Hop is *not* charged, the Run still records
    the pre-Hop HEAD and live HEAD is the review's own commit.

    Before the fix the continuation entered the dispatch loop for exactly
    this state and failed its inter-Hop HEAD validation, which discarded a
    completed independent review with its Finding into an unrecoverable
    human stop.
    """

    # The probe, then the review Hop's gate, which blocks until the engine
    # is killed, then the one resumed attempt.
    behaviour.write_text("pass\nhang\npass\n", encoding="utf-8")
    script = _write_review_script(tmp_path)
    driver = _start_driver(
        repository, tmp_path,
        patch=_ROBUST_REVIEW_RECONCILE_PATCH, overrides=_REVIEW_OVERRIDES,
        request=_write_review_request(repository, tmp_path / "request.yaml"),
    )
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
    assert before.hop_used == 1 and before.status.value == "ready"
    assert before.phase == "broad_review"
    assert before.current_head != git(repository, "rev-parse", "HEAD")
    assert before.findings == ()  # the reviewer's Finding is not applied yet.
    assert (run_root / "dispatch.json").is_file()

    resumed = L.resume_lifecycle(repository)

    # The reviewer's stored verdict, Finding and route are applied by the
    # unchanged reducer; the route it asked for needs a third Hop, which the
    # budget of two refuses -- the honest stop, not a lost review.
    assert resumed.classification == "awaiting_human_budget", resumed.message
    assert "hop_completion" in resumed.message
    run = load_run(run_root / "run.json")
    assert run.hop_used == 2
    assert run.hops[-1].hop_id == "H002"
    assert run.hops[-1].role == "independent_reviewer"
    assert len(run.findings) == 1
    assert run.findings[0].invariant == "app.txt must greet properly"
    assert run.hops[-1].finding_delta_ids == (run.findings[0].finding_id,)
    assert run.stop_reason == "autonomous_hop_budget_exhausted"
    assert not (run_root / "dispatch.json").exists()
    assert _provider_invocations(script) == 2  # no second reviewer invocation.
    assert _evidence_invocations(counter) == 3
    # The review's own commit stands, neither repeated nor adopted.
    assert run.hops[-1].actual_commits == (git(repository, "rev-parse", "HEAD"),)


def test_a_recorded_complete_attempt_is_used_as_recorded_and_runs_nothing(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path,
):
    """W5 of plan 5.7: a complete attempt on the completing HEAD is a
    durable fact and is used as recorded -- the evidence run count does not
    move and the Hop reduces once.

    The only simulated part, stated plainly: the engine cannot be made to
    die in the microseconds between an attempt's completion record and the
    reduction, so that one window is produced by appending a second,
    *complete and passing* attempt through the real ``HopJournalWriter``
    with the real marker identity -- which is exactly what the engine would
    have written before dying. Everything else is the product: the pending
    state came from a real killed gate, and the resume is the real
    `wfc resume`.
    """

    result, script = _pending_run(repository, tmp_path, behaviour)
    run_root = Path(result.checkout_state_root)
    marker = load_dispatch_marker(run_root / "dispatch.json")
    writer = HopJournalWriter(
        hop_journal_path(run_root),
        identity=HopIdentity(
            run_id=marker.run_id, hop_id=marker.hop_id, sequence=marker.sequence,
            invocation_id=marker.invocation_id,
        ),
    )
    head = git(repository, "rev-parse", "HEAD")
    commands = prepare_evidence_commands(
        ("task-check",),
        {"task-check": EvidenceCommand(("sh", "checks/check.sh"), 60)},
        repository,
    )
    writer.record_evidence_attempt_started(
        attempt=2, head=head, trigger="resume",
        plan=[{
            "command_name": commands[0].command_name,
            "argv_digest": commands[0].argv_digest,
            "timeout_seconds": commands[0].timeout_seconds,
        }],
    )
    writer.record_evidence_command_observed(
        attempt=2, ordinal=1,
        observation=simulated_observation(commands[0]), boundary_error=None,
    )
    writer.record_evidence_attempt_completed(
        attempt=2, planned_command_count=1, observed_command_count=1,
    )
    before = _evidence_invocations(counter)

    out = StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=out)
    assert "would proceed for class hop_completion" in preview.message
    assert "attempt 2 is complete and passed on that HEAD" in out.getvalue()
    assert "no command would run again" in out.getvalue()

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "completed", resumed.message
    run = load_run(_run_json(result))
    assert run.hops[-1].applied_route == "accept"
    assert run.hop_used == 1
    assert _evidence_invocations(counter) == before  # nothing ran again.
    assert _provider_invocations(script) == 1
    row = [
        item for item in json.loads(
            (run_root / "execution-evidence.json").read_text(encoding="utf-8")
        )["attempts"] if item["hop_id"] == "H001"
    ][0]
    assert row["evidence_attempt"] == 2
    assert row["evidence_attempt_reused"] is True
    assert row["evidence_outcome"] == "passed"


def test_a_spent_allowance_is_reduced_to_the_terminal_stop_not_left_pending(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, counter: Path,
):
    """The window a crash between the last attempt's completion record and
    the reduction leaves: the allowance is spent and the Hop is still
    pending. It must reduce to the unchanged terminal mechanical stop from
    the recorded attempt -- not refuse, which would leave the Hop with no
    path left to finish it, and not ask again, which the allowance forbids.

    The two further completed attempts are appended through the real
    ``HopJournalWriter`` with the real marker identity, which is exactly
    what the engine writes; that is the only simulated part, and it is what
    makes a sub-millisecond crash window testable at all.
    """

    result, script = _pending_run(repository, tmp_path, behaviour)
    run_root = Path(result.checkout_state_root)
    marker = load_dispatch_marker(run_root / "dispatch.json")
    writer = HopJournalWriter(
        hop_journal_path(run_root),
        identity=HopIdentity(
            run_id=marker.run_id, hop_id=marker.hop_id, sequence=marker.sequence,
            invocation_id=marker.invocation_id,
        ),
    )
    head = git(repository, "rev-parse", "HEAD")
    commands = prepare_evidence_commands(
        ("task-check",),
        {"task-check": EvidenceCommand(("sh", "checks/check.sh"), 60)},
        repository,
    )
    plan = [{
        "command_name": commands[0].command_name,
        "argv_digest": commands[0].argv_digest,
        "timeout_seconds": commands[0].timeout_seconds,
    }]
    for attempt in (2, 3):
        writer.record_evidence_attempt_started(
            attempt=attempt, head=head, trigger="resume", plan=plan,
        )
        writer.record_evidence_command_observed(
            attempt=attempt, ordinal=1,
            observation=simulated_observation(
                commands[0], status="error", summary="terminated by signal 9",
            ),
            boundary_error=None,
        )
        writer.record_evidence_attempt_completed(
            attempt=attempt, planned_command_count=1, observed_command_count=1,
        )
    before = _evidence_invocations(counter)

    out = StringIO()
    L.resume_lifecycle(repository, preview=True, out=out)
    assert "attempt 3 is complete and inconclusive on that HEAD" in out.getvalue()
    assert "allowance         spent (3 of 3)" in out.getvalue()

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "awaiting_human", resumed.message
    run = load_run(_run_json(result))
    assert run.stop_reason == "mechanical_preemption:terminated by signal 9"
    assert run.hop_used == 1
    assert run.hops[-1].applied_route is None
    assert not _marker(result).exists()
    assert _evidence_invocations(counter) == before  # nothing ran again.
    assert _provider_invocations(script) == 1


def test_the_pending_stop_is_visible_on_the_audit_and_names_its_own_next_action(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path, evidence_path: Path,
):
    """A stop a human must act on has to be readable where a human looks:
    the audit's closed reconcile-reason enum carries the new value, and the
    report names `wfc resume --preview` for it instead of the fixed table's
    generic "reconcile the conflicting state" line, which would be wrong in
    both halves here."""

    _pending_run(repository, tmp_path, behaviour)
    _, journal = _checkout_journal(repository)
    archive = journal.latest(("ext.archive.result",))
    assert archive is not None
    destination = evidence_path / archive.data["destination_relative"]
    audit = json.loads((destination / "audit.json").read_text(encoding="utf-8"))

    assert audit["run"]["status"] == "reconcile_required"
    assert audit["run"]["reconcile_reason"] == HOP_COMPLETION_RECONCILE_REASON
    # Projected from the attempt directory itself, not only from the file.
    assert project_audit(destination)["run"]["reconcile_reason"] == (
        HOP_COMPLETION_RECONCILE_REASON
    )
    # The Hop journal reached the Evidence repository with the Run, and the
    # liveness lock did not (it is no part of the record, only of the
    # moment).
    archived = sorted(path.name for path in destination.rglob("*") if path.is_file())
    assert "hop-journal.jsonl" in archived
    assert "evidence-liveness.lock" not in archived

    report = build_report(audit)
    assert report["status"] == "reconcile_required"
    assert "wfc resume --preview" in report["next_action"]
    assert "pending Hop" in report["next_action"]
    assert "no further agent invocation, commit or charged Hop" in report["next_action"]


def test_the_pending_hops_evidence_row_reaches_the_evidence_document(
    repository: Path, tmp_path: Path, state_home: Path, reconcile_program: None,
    behaviour: Path,
):
    """A completed Hop must not look ungated in the audit: its own evidence
    row is republished from the journal's facts, marked as resumed."""

    result, _ = _pending_run(repository, tmp_path, behaviour)
    assert L.resume_lifecycle(repository).classification == "completed"

    document = json.loads(
        (Path(result.checkout_state_root) / "execution-evidence.json").read_text(
            encoding="utf-8"
        )
    )
    rows = [row for row in document["attempts"] if row["hop_id"] == "H001"]
    assert len(rows) == 1
    row = rows[0]
    assert row["context"] == "resumed"
    assert row["evidence_attempt"] == 2
    assert row["evidence_attempt_reused"] is False
    assert row["evidence_outcome"] == "passed"
    assert row["hop_completion_pending"] is False
    assert [item["command_name"] for item in row["required_evidence"]] == ["task-check"]
    assert [item["status"] for item in row["trusted_observations"]] == ["pass"]


# --------------------------------------------------------------------------
# N1 (WI-WFC-EVIDENCE-RECOVERY-FIXES-002): a process an evidence command
# left behind holds this Run's liveness descriptor at the next dispatch.
# Inside K5's accepted limit -- WFC kills nothing beyond its own groups and
# promises nothing about descendants -- but it must be a recorded human stop
# with a named reason, not an operator error that leaves the Run
# unexplained.
# --------------------------------------------------------------------------

def test_the_repair_hop_after_a_resumed_pending_hop_is_handed_the_resumed_attempt_not_the_error(
    repository: Path, tmp_path: Path, state_home: Path,
    repairing_reconcile_program: None, behaviour: Path, counter: Path,
):
    """HED slice 1, case E1 of 01 section G.2, through a real engine and a real
    ``wfc resume``: the Hop's first attempt is an ``error`` (its command was
    killed), ``wfc resume`` completes the pending Hop with a *second* attempt
    that fails, the failure route dispatches the repair Hop -- and the journal
    the repair Hop's block is built from names the second attempt, so the block
    carries its status and summary and nothing of the ``error``."""

    from workflow_coordinator.hop_journal import last_completed_evidence_observations
    from workflow_coordinator.operator import untrusted_evidence_diagnostic_content

    # probe(1)=pass; Hop 1's evidence (2)=signal (an `error`); the resumed
    # attempt (3)=fail; the repair Hop's evidence (4)=pass.
    behaviour.write_text("pass\nsignal\nfail\npass\n", encoding="utf-8")
    steps = []
    for content in ("hello from the worker\n", "hello from the repair\n"):
        step = json.loads(_write_script(tmp_path).read_text(encoding="utf-8"))[0]
        step["write"] = {"src/app.txt": content}
        steps.append(step)
    script = tmp_path / "provider-script.json"
    script.write_text(json.dumps(steps), encoding="utf-8")
    script.with_name(script.name + ".cursor").unlink(missing_ok=True)
    _use_script(tmp_path, script)
    pending = _run(repository, tmp_path)
    assert pending.classification == "reconcile_required", pending.message

    resumed = L.resume_lifecycle(repository)

    assert resumed.classification == "completed", resumed.message
    run = load_run(_run_json(pending))
    assert [hop.hop_id for hop in run.hops] == ["H001", "H002"]
    assert run.hops[0].applied_route == "evidence_repair"
    assert _provider_invocations(script) == 2  # the repair Hop was dispatched exactly once.
    records = read_hop_journal(hop_journal_path(Path(pending.checkout_state_root)))
    first_hop = [
        record for record in records
        if record.data.get("hop_id") == "H001" and record.kind == EVIDENCE_ATTEMPT_COMPLETED
    ]
    assert len(first_hop) == 2  # the interrupted attempt and the resumed one.
    [observation] = last_completed_evidence_observations(
        records, run_id=run.run_id, hop_id="H001", hop_sequence=1,
    )
    assert (observation.status, observation.summary) == ("fail", "exit 7")
    block = untrusted_evidence_diagnostic_content(
        observation, source_hop="H001", invocation_id="INV-" + "0" * 32, applied_bound=8192,
    )
    assert "\nstatus=fail\n" in block and '\nsummary="exit 7"\n' in block and "status=error" not in block


def test_a_process_left_behind_by_evidence_stops_the_next_dispatch_by_name(
    repository: Path, tmp_path: Path, state_home: Path,
    repairing_reconcile_program: None, behaviour: Path, counter: Path, sentinel: Path,
):
    """The real mechanism, with real processes: the first Hop's evidence
    command fails *and* leaves a descendant that kept the inherited liveness
    descriptor. The repair Hop its own failure route dispatches therefore
    cannot take the lock, so no provider is invoked and the Run stops with
    `evidence_process_may_still_be_alive` and an actionable question."""

    # probe(1)=pass, implement Hop 1 evidence(2)=leak (fails, and leaves a
    # descendant holding the descriptor) -> the repair Hop is dispatched and
    # refused before any provider call.
    behaviour.write_text("pass\nleak\n", encoding="utf-8")
    script = _write_script(tmp_path)
    leaked = None
    try:
        result = _run(repository, tmp_path)
        leaked = int(_await_file(sentinel))
        assert _alive(leaked), "the leftover evidence descendant was expected to survive"

        assert result.classification == "awaiting_human", result.message
        run = load_run(_run_json(result))
        assert run.status.value == "awaiting_human"
        assert run.stop_reason == EVIDENCE_PROCESS_ALIVE_STOP_REASON
        # Actionable, and honest about whose responsibility it is.
        assert "must leave no process behind" in run.human_question
        assert "identify and end that process" in run.human_question
        assert "liveness lock is held" in run.human_question
        # The first Hop is charged and routed to its repair; the repair Hop
        # itself was never dispatched: one provider call, two evidence runs.
        assert run.hop_used == 1
        assert run.hops[-1].applied_route == "evidence_repair"
        assert _provider_invocations(script) == 1
        assert _evidence_invocations(counter) == 2
        # No marker is left behind for a dispatch that did not happen.
        assert not _marker(result).exists()
        # The stop is where a human looks: the Front Door's own record.
        _, journal = _checkout_journal(repository)
        classified = journal.latest(("classified",))
        assert classified is not None
        assert classified.data["classification"] == "awaiting_human"
        assert classified.data["run_status"] == "awaiting_human"
    finally:
        if leaked is not None:
            _kill_group_and_reap(leaked)
