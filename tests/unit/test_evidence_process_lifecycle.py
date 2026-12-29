"""WI-WFC-EVIDENCE-RECOVERY-R1-001/-003: real-subprocess regression coverage
for the evidence process group's own containment and death-coupled cleanup
(checkpoint P1/P2, `docs/warm_storage/post-beta-planning/evidence-recovery-
v2/persistence-checkpoint.adoc`, "Process liveness and descendant proof").

A full Hop driven through a real, separately killed engine process already
characterizes the end-to-end consequence in
`test_evidence_recovery_characterization_s1.py`'s Group 3. This file isolates
the mechanisms that test depends on, with real subprocesses throughout and no
mocking of `subprocess.Popen` for the evidence leader itself:

* `ProductionEvidenceRunner.observe`'s own group containment on a real
  timeout, including a descendant that ignores `SIGTERM`, and the partial
  stdout/stderr it drains rather than abandons (P1).
* `evidence_supervisor`'s death-coupling directly: a clean handoff leaves the
  group alone; losing the write end without the marker byte ends it,
  `SIGTERM` then `SIGKILL`, bounded and without hanging, even against a
  leader that itself ignores `SIGTERM` (P2).
* `observe` itself, driven from a real separate "engine" process, against an
  engine death by `SIGINT` -- the one checkpoint P2 signal whose default
  disposition runs Python code inside `observe`'s own blocking call, so it
  cannot be reduced to the watcher's death-coupling alone (P2).
* Supervisor setup itself failing closed (R-1-003): a watcher that fails to
  spawn, one that is reaped before confirming it is armed, and an interrupt
  landing during setup must all still end a real evidence group -- including
  a real `SIGTERM`-ignoring descendant -- rather than run the command
  believing checkpoint P2 covers it. This last group targets
  `evidence_supervisor.start`'s own internals and the `observe`/`start` seam
  with deterministic monkeypatching, deliberately, in place of racing a real
  signal against a sub-millisecond window; the evidence group each scenario
  must still end is always real.
"""

from __future__ import annotations

import base64
import contextlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from workflow_coordinator import evidence_supervisor
from workflow_coordinator.evidence import (
    PRODUCTION_EVIDENCE_RUNNER,
    acquire_evidence_liveness_lock,
    evidence_liveness_path,
    evidence_processes_provably_absent,
    prepare_evidence_commands,
    runner_with_liveness_descriptor,
)
from workflow_coordinator.model import EvidenceCommand


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_past_zombie_transition(pid: int) -> None:
    """Tolerate the kernel's own, unstoppable zombie-transition bookkeeping
    for a PID this test does not parent (and so cannot reap) after `observe`
    has already blocked on `communicate()` until that descendant's SIGKILL-
    triggered file-descriptor teardown produced EOF -- the signal itself is
    not in question at the call sites below, only its last, scheduling-
    dependent tail. A short bound tolerates that transient tail without
    tolerating a genuinely still-running descendant.
    """
    bound = time.monotonic() + 2
    while time.monotonic() < bound and _alive(pid):
        time.sleep(0.02)


# The child scripts below record their pid in a sentinel file that the test
# (or a driver) waits for with ``exists()`` and then reads. ``Path.write_text``
# creates (truncates) the file before it writes, so an ``exists()`` wait can
# see an empty file -- and, when the group is ended right then, an empty file
# stays empty for good. Publishing the file atomically (complete content under
# a temporary name in the same directory, then ``os.replace``) makes the name's
# existence imply its complete content. Every child script that writes a pid a
# reader later parses starts with this source.
_PUBLISH_SOURCE = (
    "def publish(path, text):\n"
    "    import os\n"
    "    with open(path + '.part', 'w') as part:\n"
    "        part.write(text)\n"
    "    os.replace(path + '.part', path)\n"
)


def test_a_published_sentinel_never_exists_before_its_content_is_complete(tmp_path, monkeypatch):
    target = tmp_path / "sentinel.pid"
    seen_at_replace: list[tuple[bool, str]] = []
    real_replace = os.replace

    def observing_replace(source, destination):
        seen_at_replace.append((Path(destination).exists(), Path(source).read_text()))
        real_replace(source, destination)

    monkeypatch.setattr(os, "replace", observing_replace)
    namespace: dict = {}
    exec(_PUBLISH_SOURCE, namespace)  # the module's own constant, not provider output
    namespace["publish"](str(target), "4711")

    # At the moment the name appears, the content under the temporary name is
    # already complete and the final name did not exist yet.
    assert seen_at_replace == [(False, "4711")]
    assert target.read_text() == "4711"
    assert not (tmp_path / "sentinel.pid.part").exists()


# ---------------------------------------------------------------------------
# P1: the runner's own group containment on a real timeout.
# ---------------------------------------------------------------------------


def test_timeout_ends_a_sigterm_ignoring_descendant_and_drains_partial_output(tmp_path):
    child_sentinel = tmp_path / "child.pid"
    child_script = tmp_path / "child.py"
    child_script.write_text(
        _PUBLISH_SOURCE
        + "import os, pathlib, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"publish({str(child_sentinel)!r}, str(os.getpid()))\n"
        "time.sleep(600)\n",
        encoding="utf-8",
    )
    code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {str(child_script)!r}])\n"
        "sys.stdout.buffer.write(b'partial-out'); sys.stdout.buffer.flush()\n"
        "sys.stderr.buffer.write(b'partial-err'); sys.stderr.buffer.flush()\n"
        "time.sleep(600)\n"
    )
    prepared = prepare_evidence_commands(
        ("slow",), {"slow": EvidenceCommand((sys.executable, "-c", code), 2)}, tmp_path,
    )[0]

    started = time.monotonic()
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    elapsed = time.monotonic() - started

    assert observation.status == "error" and observation.error_class == "timeout"
    # The whole group is signaled, not just the leader -- but that alone
    # must not make a bounded command hang indefinitely.
    assert elapsed < 20, "a SIGTERM-ignoring descendant must not hang the Observation"

    # The partial output the leader actually wrote is drained, not lost --
    # the fix for the checkpoint's missing proof E5 ("a timeout Observation
    # carrying no stream facts and no tail").
    assert observation.stdout_byte_count == len(b"partial-out")
    assert observation.stderr_byte_count == len(b"partial-err")
    assert observation.untrusted_diagnostic is not None
    assert base64.b64decode(observation.untrusted_diagnostic.stdout_tail_base64) == b"partial-out"
    assert base64.b64decode(observation.untrusted_diagnostic.stderr_tail_base64) == b"partial-err"

    # The descendant, which ignores SIGTERM, must be gone by the time the
    # Observation is returned: the escalation to SIGKILL actually ran, not
    # merely the harmless SIGTERM the leader alone would have obeyed.
    assert child_sentinel.exists(), "the descendant never started"
    child_pid = int(child_sentinel.read_text())
    _wait_past_zombie_transition(child_pid)
    assert not _alive(child_pid)


def test_timeout_does_not_hang_on_a_descendant_that_escaped_the_group_holding_the_pipe(tmp_path):
    """The signal table's own named blind spot (`persistence-checkpoint.adoc`,
    "Process liveness and descendant proof": "a descendant that started its
    own session") is not reachable by killing the evidence leader's process
    group, and it still holds the leader's inherited stdout/stderr pipe
    write ends open after the group is killed. The prior ``_terminate_and_
    drain`` ended its second, post-``SIGKILL`` drain with an unbounded
    ``communicate()``, which waits for an EOF that can only come from this
    descendant closing its end -- so ``observe()`` never returned (the per-
    command timeout the acceptance text requires be preserved was lost). The
    bounded fallback must return within the stated grace periods regardless,
    carrying whatever partial bytes the leader itself already wrote before
    being killed. This does not claim the escaped descendant is reaped --
    that remains the checkpoint's own K5 residue, which R-3 states to the
    human who resumes rather than closes.
    """

    child_sentinel = tmp_path / "escaped-child.pid"
    child_script = tmp_path / "escaped_child.py"
    child_script.write_text(
        _PUBLISH_SOURCE
        + "import os, pathlib, time\n"
        f"publish({str(child_sentinel)!r}, str(os.getpid()))\n"
        "time.sleep(600)\n",
        encoding="utf-8",
    )
    code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {str(child_script)!r}], start_new_session=True)\n"
        "sys.stdout.buffer.write(b'partial-out'); sys.stdout.buffer.flush()\n"
        "sys.stderr.buffer.write(b'partial-err'); sys.stderr.buffer.flush()\n"
        "time.sleep(600)\n"
    )
    prepared = prepare_evidence_commands(
        ("slow",), {"slow": EvidenceCommand((sys.executable, "-c", code), 2)}, tmp_path,
    )[0]

    started = time.monotonic()
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    elapsed = time.monotonic() - started

    assert observation.status == "error" and observation.error_class == "timeout"
    assert elapsed < 20, "a descendant that escaped the group must not hang the Observation"

    assert observation.stdout_byte_count == len(b"partial-out")
    assert observation.stderr_byte_count == len(b"partial-err")
    assert observation.untrusted_diagnostic is not None
    assert base64.b64decode(observation.untrusted_diagnostic.stdout_tail_base64) == b"partial-out"
    assert base64.b64decode(observation.untrusted_diagnostic.stderr_tail_base64) == b"partial-err"

    assert child_sentinel.exists(), "the escaped descendant never started"
    child_pid = int(child_sentinel.read_text())
    try:
        assert _alive(child_pid), (
            "the escaped descendant sits outside the evidence group and is not "
            "reachable by this cleanup -- the checkpoint's own named blind spot"
        )
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child_pid, signal.SIGKILL)


# ---------------------------------------------------------------------------
# P2: evidence_supervisor's death-coupling, directly and in isolation.
# ---------------------------------------------------------------------------


# Both supervisor tests below drive `evidence_supervisor` from inside a
# throwaway *driver* subprocess, exactly as
# ``test_evidence_recovery_characterization_s1.py``'s Group 3 drives the
# engine-side code it exercises: the mechanism under test spawns its own
# session-leader children and must be observed from a real, separate OS
# process tree, not from pytest's own process.
_SRC_DIR = str(Path(__file__).resolve().parents[2] / "src")

_SUPERVISOR_DRIVER_TEMPLATE = """
import os, pathlib, subprocess, sys, time
sys.path.insert(0, {src!r})
from workflow_coordinator import evidence_supervisor

leader_script = {leader_script!r}
pathlib.Path(leader_script).write_text({leader_script_text!r})
leader = subprocess.Popen([sys.executable, leader_script], start_new_session=True)
deadline = time.monotonic() + 10
while not pathlib.Path({leader_sentinel!r}).exists() and time.monotonic() < deadline:
    time.sleep(0.02)
pathlib.Path({leader_pid_file!r}).write_text(str(leader.pid))

supervisor = evidence_supervisor.start(leader.pid)
assert supervisor is not None
{body}
"""


def _sigterm_ignoring_leader_script(sentinel: Path) -> str:
    return (
        "import os, pathlib, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"pathlib.Path({str(sentinel)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(600)\n"
    )


def _wait_for_line(path: Path, *, deadline: float) -> str:
    while time.monotonic() < deadline:
        if path.exists():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
        time.sleep(0.02)
    raise TimeoutError(f"{path} never received its result line")


def test_supervisor_clean_handoff_leaves_the_group_running(tmp_path):
    leader_sentinel = tmp_path / "leader-started"
    leader_pid_file = tmp_path / "leader.pid"
    result_file = tmp_path / "result"
    driver = tmp_path / "driver_clean.py"
    driver.write_text(
        _SUPERVISOR_DRIVER_TEMPLATE.format(
            src=_SRC_DIR,
            leader_script=str(tmp_path / "leader.py"),
            leader_script_text=_sigterm_ignoring_leader_script(leader_sentinel),
            leader_sentinel=str(leader_sentinel),
            leader_pid_file=str(leader_pid_file),
            body=(
                "evidence_supervisor.stop(supervisor)\n"
                "time.sleep(evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS + 1)\n"
                "try:\n"
                "    os.kill(leader.pid, 0)\n"
                f"    pathlib.Path({str(result_file)!r}).write_text('alive')\n"
                "except ProcessLookupError:\n"
                f"    pathlib.Path({str(result_file)!r}).write_text('dead')\n"
            ),
        ),
        encoding="utf-8",
    )

    driver_process = subprocess.Popen([sys.executable, str(driver)])
    leader_pid: int | None = None
    try:
        driver_process.wait(timeout=20)
        leader_pid = int(_wait_for_line(leader_pid_file, deadline=time.monotonic() + 5))
        result = _wait_for_line(result_file, deadline=time.monotonic() + 5)

        # A clean handoff (the marker byte) must never act: the group is
        # still running well past the grace period the death path uses.
        assert result == "alive"
    finally:
        if leader_pid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(leader_pid, signal.SIGKILL)


def test_supervisor_ends_the_group_after_a_real_sigkill_of_its_own_process(tmp_path):
    """The write end closes without the marker byte only because the
    process holding it is really gone -- exactly how a real ``SIGKILL`` of
    the engine would leave it, since that signal runs no Python code at
    all. A driver that stays alive and merely ``os.close()``s its own write
    end while continuing to run is not an equivalent simulation of that: a
    live process remains the ancestor of the group either way, which this
    environment's own sandboxing distinguishes from a process that is
    actually dead. The engine's own real death is exactly what checkpoint
    P2 is about, so killing the driver for real, as
    ``test_evidence_recovery_characterization_s1.py``'s Group 3 already
    does for the full Hop, is the faithful proof, not a simplification.
    """

    leader_sentinel = tmp_path / "leader-started"
    leader_pid_file = tmp_path / "leader.pid"
    driver_started = tmp_path / "driver-started"
    driver = tmp_path / "driver_death.py"
    driver.write_text(
        _SUPERVISOR_DRIVER_TEMPLATE.format(
            src=_SRC_DIR,
            leader_script=str(tmp_path / "leader.py"),
            leader_script_text=_sigterm_ignoring_leader_script(leader_sentinel),
            leader_sentinel=str(leader_sentinel),
            leader_pid_file=str(leader_pid_file),
            body=(
                f"pathlib.Path({str(driver_started)!r}).write_text('1')\n"
                "time.sleep(600)\n"
            ),
        ),
        encoding="utf-8",
    )

    driver_process = subprocess.Popen([sys.executable, str(driver)])
    leader_pid: int | None = None
    try:
        deadline = time.monotonic() + 10
        while not driver_started.exists() and time.monotonic() < deadline:
            if driver_process.poll() is not None:
                break
            time.sleep(0.02)
        assert driver_started.exists(), "the driver never reached the supervised state"
        leader_pid = int(_wait_for_line(leader_pid_file, deadline=time.monotonic() + 5))

        os.kill(driver_process.pid, signal.SIGKILL)
        driver_process.wait(timeout=10)
        assert driver_process.returncode == -signal.SIGKILL, "the driver must really have died"

        start = time.monotonic()
        bound = start + evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS + 10
        while time.monotonic() < bound and _alive(leader_pid):
            time.sleep(0.02)
        elapsed = time.monotonic() - start

        assert not _alive(leader_pid), (
            "the watcher must end the group on its own, including a SIGTERM-ignoring leader"
        )
        assert elapsed < evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS + 10, "bounded, not hanging"
    finally:
        if driver_process.poll() is None:
            driver_process.kill()
            driver_process.wait(timeout=10)
        if leader_pid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(leader_pid, signal.SIGKILL)


def test_watcher_still_ends_the_group_when_both_engine_held_ends_are_already_closed(tmp_path):
    """The reproduced regression the renewed broad review's `B1` named: the
    watcher's readiness write used to be its unguarded first act, so an
    engine already gone before the watcher ever reaches that line -- both
    the main pipe's write end and the readiness pipe's read end closed,
    exactly what closes when a real engine `SIGKILL` lands during the
    handshake -- made the write raise `BrokenPipeError` and the watcher exit
    without ever arming on the main pipe, leaving the real evidence group
    running. This spawns the real, unmocked `_WATCH_SCRIPT` with both
    engine-held ends already closed before the watcher process even starts,
    which is the tightest, deterministic form of that race, and asserts the
    real leader is ended anyway.
    """

    leader_sentinel = tmp_path / "leader.pid"
    leader_script = tmp_path / "leader.py"
    leader_script.write_text(
        "import os, pathlib, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"pathlib.Path({str(leader_sentinel)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(600)\n",
        encoding="utf-8",
    )
    leader = subprocess.Popen([sys.executable, str(leader_script)], start_new_session=True)
    watcher: subprocess.Popen[bytes] | None = None
    try:
        deadline = time.monotonic() + 10
        while not leader_sentinel.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert leader_sentinel.exists(), "the leader never started"

        read_fd, write_fd = os.pipe()
        ack_read, ack_write = os.pipe()
        # Both ends the engine alone would have held are closed before the
        # watcher is even spawned -- the exact state a real engine `SIGKILL`
        # landing anywhere before the readiness write leaves behind.
        os.close(write_fd)
        os.close(ack_read)

        watcher = subprocess.Popen(
            (
                sys.executable, "-c", evidence_supervisor._WATCH_SCRIPT,
                str(leader.pid), str(read_fd),
                str(evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS),
                evidence_supervisor._DONE_BYTE.decode("ascii"), str(ack_write),
                evidence_supervisor._ACK_BYTE.decode("ascii"),
            ),
            pass_fds=(read_fd, ack_write),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        os.close(read_fd)
        os.close(ack_write)

        # `leader` is this test's own direct child (unlike the driver-spawned
        # leaders above), so a killed-but-unreaped leader is a zombie that
        # `os.kill(pid, 0)` still reports as alive; `Popen.poll()` reaps it
        # and reflects the real OS-level exit.
        start = time.monotonic()
        bound = start + evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS + 10
        while time.monotonic() < bound and leader.poll() is None:
            time.sleep(0.02)
        elapsed = time.monotonic() - start

        assert leader.poll() is not None, (
            "a watcher spawned with both engine-held ends already closed must still end "
            "the real group rather than abort on BrokenPipeError before ever arming"
        )
        assert elapsed < evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS + 10, "bounded, not hanging"

        watcher.wait(timeout=10)
        assert watcher.returncode == 0, "the watcher must exit cleanly after acting, not crash"
    finally:
        if watcher is not None and watcher.poll() is None:
            watcher.kill()
            watcher.wait(timeout=10)
        if leader.poll() is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(leader.pid, signal.SIGKILL)
            leader.wait(timeout=10)


# ---------------------------------------------------------------------------
# P2 extension: an engine death by SIGINT during `observe` itself.
# ---------------------------------------------------------------------------


# The first statement puts the engine's SIGINT handling in the state of an
# ordinarily started Python process, whatever disposition the test process
# passed down: an *ignored* SIGINT survives ``exec`` (a background job of a
# non-interactive shell, ``nohup``), and Python then installs no handler at
# all, so the signal would never raise ``KeyboardInterrupt`` inside
# ``observe`` -- the very path under test. Setting ``SIG_DFL`` would be wrong
# too: it would kill the engine without running any Python code. The
# interpreter's own ``default_int_handler`` is what a normal start installs.
# Doing this inside the driver (rather than ``preexec_fn``, which runs Python
# between ``fork`` and ``exec`` and is unsafe in a multi-threaded parent) keeps
# the parent untouched; the test sends SIGINT only after the evidence group
# has published its sentinels, long after this line ran.
_ENGINE_DRIVER_TEMPLATE = """
import signal
signal.signal(signal.SIGINT, signal.default_int_handler)

import sys
sys.path.insert(0, {src!r})
from pathlib import Path

from workflow_coordinator.evidence import PRODUCTION_EVIDENCE_RUNNER, prepare_evidence_commands
from workflow_coordinator.model import EvidenceCommand

prepared = prepare_evidence_commands(
    ("slow",),
    {{"slow": EvidenceCommand((sys.executable, "-c", {evidence_code!r}), 30)}},
    Path({repository!r}),
)[0]
PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
"""


def test_engine_sigint_during_observe_ends_the_evidence_group(tmp_path):
    """Checkpoint P2 names `SIGKILL`, `SIGTERM` *and* `SIGINT` as the engine-
    death signals after which no member of the evidence group may survive.
    `SIGINT` is the one of the three whose default disposition runs Python
    code: it raises `KeyboardInterrupt` inside `observe`'s own blocking
    `communicate()`, a `BaseException` that matches neither of `observe`'s
    `except` clauses, so it reaches `observe`'s own `finally` -- not only the
    separate watcher -- with the evidence leader and its own descendant
    still alive. A real, separate "engine" process runs `observe` directly
    (not through `evidence_supervisor` alone) and blocks in `communicate()`;
    a real `SIGINT` sent to it -- the ordinary consequence of an interactive
    Ctrl-C aimed at a long-running evidence command -- must still end the
    whole evidence group promptly, not leave it as a live orphan once the
    engine process itself exits via the uncaught `KeyboardInterrupt`.
    """

    leader_sentinel = tmp_path / "leader.pid"
    child_sentinel = tmp_path / "child.pid"
    child_script = tmp_path / "child.py"
    child_script.write_text(
        _PUBLISH_SOURCE
        + "import os, pathlib, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"publish({str(child_sentinel)!r}, str(os.getpid()))\n"
        "time.sleep(600)\n",
        encoding="utf-8",
    )
    evidence_code = (
        _PUBLISH_SOURCE
        + "import os, pathlib, subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {str(child_script)!r}])\n"
        f"publish({str(leader_sentinel)!r}, str(os.getpid()))\n"
        "time.sleep(600)\n"
    )
    driver = tmp_path / "engine_driver.py"
    driver.write_text(
        _ENGINE_DRIVER_TEMPLATE.format(
            src=_SRC_DIR, evidence_code=evidence_code, repository=str(tmp_path),
        ),
        encoding="utf-8",
    )

    engine = subprocess.Popen(
        [sys.executable, str(driver)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    leader_pid: int | None = None
    try:
        deadline = time.monotonic() + 20
        while not (leader_sentinel.exists() and child_sentinel.exists()):
            if engine.poll() is not None:
                out, err = engine.communicate(timeout=5)
                raise AssertionError(
                    "the engine driver exited before evidence started: "
                    f"returncode={engine.returncode} stdout={out!r} stderr={err!r}"
                )
            if time.monotonic() >= deadline:
                raise AssertionError("the evidence leader never started before the deadline")
            time.sleep(0.02)
        leader_pid = int(leader_sentinel.read_text())
        child_pid = int(child_sentinel.read_text())

        os.kill(engine.pid, signal.SIGINT)

        start = time.monotonic()
        bound = start + 10
        while time.monotonic() < bound and (_alive(leader_pid) or _alive(child_pid)):
            time.sleep(0.02)
        elapsed = time.monotonic() - start

        assert not _alive(leader_pid), (
            "an engine SIGINT must end the evidence leader too -- checkpoint P2 names "
            "SIGINT alongside SIGKILL/SIGTERM, and the KeyboardInterrupt it raises inside "
            "observe's communicate() is a BaseException neither of observe's own except "
            "clauses catches"
        )
        assert not _alive(child_pid), "the whole group must end, not only the leader"
        assert elapsed < 10, "bounded, not hanging"

        with contextlib.suppress(subprocess.TimeoutExpired):
            engine.wait(timeout=5)
    finally:
        if engine.poll() is None:
            engine.kill()
            engine.wait(timeout=10)
        if leader_pid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(leader_pid, signal.SIGKILL)


# ---------------------------------------------------------------------------
# P2 hardening: supervisor setup must fail closed, not degrade silently
# (WI-WFC-EVIDENCE-RECOVERY-R1-003). A failed or unconfirmed watcher must not
# leave the acceptance text's "dependable" P2 behavior resting on a
# supervisor nobody checked actually armed, and the preventable part of the
# arming window (an interrupt landing during setup itself) must still end the
# evidence group rather than orphan it.
# ---------------------------------------------------------------------------


def test_supervisor_start_returns_none_when_the_watcher_itself_fails_to_spawn(monkeypatch):
    """A resource-exhaustion-shaped failure (``Popen`` itself raising) is the
    pre-existing, already-handled case; this pins that it is still reported
    immediately, with no wait, rather than only after some future change adds
    one.
    """

    def denied(*args, **kwargs):
        raise OSError("resource exhaustion")

    monkeypatch.setattr(evidence_supervisor.subprocess, "Popen", denied)

    started = time.monotonic()
    supervisor = evidence_supervisor.start(os.getpid())
    elapsed = time.monotonic() - started

    assert supervisor is None
    assert elapsed < 5, "a setup failure must be reported immediately, not after any wait"


def test_supervisor_start_returns_none_and_reaps_a_watcher_that_dies_before_the_handshake(
    monkeypatch,
):
    """``Popen`` not raising only proves the watcher process exists, not that
    it ever ran. A watcher that is reaped before writing its readiness byte
    (here: it never even reaches the real watch script) must be told apart
    from an armed one, and must not itself be left behind unreaped.
    """

    spawned: list[subprocess.Popen[bytes]] = []
    real_popen = evidence_supervisor.subprocess.Popen

    def capturing_popen(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        spawned.append(process)
        return process

    monkeypatch.setattr(evidence_supervisor, "_WATCH_SCRIPT", "import sys; sys.exit(1)")
    monkeypatch.setattr(evidence_supervisor.subprocess, "Popen", capturing_popen)

    started = time.monotonic()
    supervisor = evidence_supervisor.start(os.getpid())
    elapsed = time.monotonic() - started

    assert supervisor is None
    # The watcher dying before it ever writes its ack byte closes the pipe
    # at both ends, so this must resolve as a prompt end-of-file, not wait
    # out the full readiness bound.
    assert elapsed < evidence_supervisor.WATCHER_READY_TIMEOUT_SECONDS + 5
    assert len(spawned) == 1
    spawned[0].wait(timeout=5)
    assert spawned[0].poll() is not None, (
        "a watcher that died before the handshake must still be reaped, not left as a zombie"
    )


def test_supervisor_start_fails_closed_when_readiness_select_raises_value_error(monkeypatch):
    """A resource-exhaustion shape distinct from ``Popen`` itself failing:
    enough descriptors already open that the acknowledgement descriptor sits
    at or beyond ``FD_SETSIZE`` makes ``select.select`` raise ``ValueError``,
    not ``OSError``. ``start`` must still fail closed and reap the watcher it
    already spawned rather than let the ``ValueError`` escape uncaught.
    """

    spawned: list[subprocess.Popen[bytes]] = []
    real_popen = evidence_supervisor.subprocess.Popen

    def capturing_popen(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        spawned.append(process)
        return process

    def raises_value_error(*args, **kwargs):
        raise ValueError("filedescriptor out of range in select()")

    monkeypatch.setattr(evidence_supervisor.subprocess, "Popen", capturing_popen)
    monkeypatch.setattr(evidence_supervisor.select, "select", raises_value_error)

    started = time.monotonic()
    supervisor = evidence_supervisor.start(os.getpid())
    elapsed = time.monotonic() - started

    assert supervisor is None
    assert elapsed < 5, "a readiness check that cannot even select() must fail immediately"
    assert len(spawned) == 1
    spawned[0].wait(timeout=5)
    assert spawned[0].poll() is not None, (
        "a watcher left unconfirmed by a ValueError from select() must still be reaped"
    )


def test_observe_fails_closed_and_ends_a_sigterm_ignoring_group_when_supervisor_setup_fails(
    tmp_path, monkeypatch
):
    """The acceptance risk this closes: a failed/unconfirmed supervisor must
    not let the evidence command run as though checkpoint P2 covers it.
    Instead ``observe`` ends the already-spawned group -- including a
    descendant that ignores ``SIGTERM`` -- through the same bounded
    ``SIGTERM``-then-``SIGKILL`` drain the timeout path already uses, and
    reports the command as not run rather than silently unprotected.
    """

    child_sentinel = tmp_path / "child.pid"
    child_script = tmp_path / "child.py"
    child_script.write_text(
        _PUBLISH_SOURCE
        + "import os, pathlib, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"publish({str(child_sentinel)!r}, str(os.getpid()))\n"
        "time.sleep(600)\n",
        encoding="utf-8",
    )
    code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {str(child_script)!r}])\n"
        "time.sleep(600)\n"
    )
    prepared = prepare_evidence_commands(
        ("slow",), {"slow": EvidenceCommand((sys.executable, "-c", code), 30)}, tmp_path,
    )[0]

    def fails_after_the_descendant_actually_started(pid):
        # Give the just-spawned leader a bounded chance to have really
        # spawned its own descendant before the supervisor is reported
        # failed, so the group being ended below is not merely a leader
        # killed before it got that far.
        deadline = time.monotonic() + 5
        while not child_sentinel.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        return None

    monkeypatch.setattr(evidence_supervisor, "start", fails_after_the_descendant_actually_started)

    started = time.monotonic()
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    elapsed = time.monotonic() - started

    assert observation.status == "error"
    assert observation.error_class == "supervisor_setup_failed"
    assert elapsed < 20, "failing closed must not wait for the command's own timeout"
    # The group was actually spawned, so the Observation carries its
    # informational timing, bounded by the caller's own measurement.
    assert observation.started_at is not None
    assert 0 <= observation.duration_seconds <= elapsed

    assert child_sentinel.exists(), "the descendant never started"
    child_pid = int(child_sentinel.read_text())
    _wait_past_zombie_transition(child_pid)
    assert not _alive(child_pid), (
        "a supervisor that cannot be confirmed armed must fail the command closed: the "
        "already-spawned group, including a SIGTERM-ignoring descendant, is ended rather "
        "than left running unprotected"
    )


_ARMING_INTERRUPT_DRIVER_TEMPLATE = """
import sys
import time
sys.path.insert(0, {src!r})
from pathlib import Path

from workflow_coordinator import evidence_supervisor
from workflow_coordinator.evidence import PRODUCTION_EVIDENCE_RUNNER, prepare_evidence_commands
from workflow_coordinator.model import EvidenceCommand


def interrupted(pid):
    # Give the just-spawned leader a bounded chance to have really
    # spawned its own descendant and recorded both pids before the
    # interrupt is injected, so the group ended below is not merely a
    # leader killed before it got that far.
    deadline = time.monotonic() + 5
    while (
        not (Path({leader_sentinel!r}).exists() and Path({child_sentinel!r}).exists())
        and time.monotonic() < deadline
    ):
        time.sleep(0.01)
    raise KeyboardInterrupt


evidence_supervisor.start = interrupted

prepared = prepare_evidence_commands(
    ("slow",),
    {{"slow": EvidenceCommand((sys.executable, "-c", {evidence_code!r}), 30)}},
    Path({repository!r}),
)[0]
PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
"""


def test_observe_ends_the_evidence_group_when_interrupted_during_supervisor_arming(tmp_path):
    """The renewed broad review's own named preventable gap: a signal landing
    while ``evidence_supervisor.start`` is running -- not only after it
    returns -- previously left the leader with neither a watcher nor a
    cleanup, because ``start`` was called outside the ``try`` whose
    ``finally`` ends the group. Reproduced the same way the review measured
    it: a real separate "engine" process patches `evidence_supervisor.start`
    to raise ``KeyboardInterrupt`` immediately -- what a real ``SIGINT``
    landing there does -- rather than racing a real signal against a window
    measured in fractions of a millisecond. The engine process itself still
    dies from the propagated, uncaught ``KeyboardInterrupt`` either way, so
    the evidence leader is a genuine orphan if it survives, exactly as in
    the real-signal `SIGINT` case above.
    """

    leader_sentinel = tmp_path / "leader.pid"
    child_sentinel = tmp_path / "child.pid"
    child_script = tmp_path / "child.py"
    child_script.write_text(
        _PUBLISH_SOURCE
        + "import os, pathlib, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"publish({str(child_sentinel)!r}, str(os.getpid()))\n"
        "time.sleep(600)\n",
        encoding="utf-8",
    )
    evidence_code = (
        _PUBLISH_SOURCE
        + "import os, pathlib, subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {str(child_script)!r}])\n"
        f"publish({str(leader_sentinel)!r}, str(os.getpid()))\n"
        "time.sleep(600)\n"
    )
    driver = tmp_path / "arming_interrupt_driver.py"
    driver.write_text(
        _ARMING_INTERRUPT_DRIVER_TEMPLATE.format(
            src=_SRC_DIR, evidence_code=evidence_code, repository=str(tmp_path),
            leader_sentinel=str(leader_sentinel), child_sentinel=str(child_sentinel),
        ),
        encoding="utf-8",
    )

    engine = subprocess.Popen(
        [sys.executable, str(driver)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    leader_pid: int | None = None
    try:
        deadline = time.monotonic() + 20
        while not (leader_sentinel.exists() and child_sentinel.exists()):
            if engine.poll() is not None:
                out, err = engine.communicate(timeout=5)
                raise AssertionError(
                    "the engine driver exited before the evidence group fully started: "
                    f"returncode={engine.returncode} stdout={out!r} stderr={err!r}"
                )
            if time.monotonic() >= deadline:
                raise AssertionError("the evidence leader never started before the deadline")
            time.sleep(0.02)
        leader_pid = int(leader_sentinel.read_text())
        child_pid = int(child_sentinel.read_text())

        start = time.monotonic()
        bound = start + 10
        while time.monotonic() < bound and (_alive(leader_pid) or _alive(child_pid)):
            time.sleep(0.02)
        elapsed = time.monotonic() - start

        assert not _alive(leader_pid), (
            "an interrupt landing during the watcher's own arming must still end the "
            "evidence group, not orphan it; the preventable part of this window is closed "
            "by initializing `supervisor = None` and calling `start` inside the same `try` "
            "whose `finally` ends the group"
        )
        assert not _alive(child_pid), "the whole group must end, not only the leader"
        assert elapsed < 10, "bounded, not hanging"

        with contextlib.suppress(subprocess.TimeoutExpired):
            engine.wait(timeout=5)
    finally:
        if engine.poll() is None:
            engine.kill()
            engine.wait(timeout=10)
        if leader_pid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(leader_pid, signal.SIGKILL)


# --------------------------------------------------------------------------
# R-3 (WI-WFC-EVIDENCE-RECOVERY-R3-001), checkpoint K5/P3: the evidence
# liveness lock -- the one positive "nothing of this Hop is alive" signal a
# recovery has, and the one blind spot it keeps.
#
# The signal needs no durable process identity, which is why it is not blind
# to a command that was spawned but never recorded (the process-group
# signal's own named blind spot). What it cannot see is a descendant that
# leaves the group *and* closes the inherited descriptor; that residue is
# stated in ``wfc resume --preview`` and in the R-3 dossier rather than
# tested away, and the fourth test below pins that it really is the residue
# rather than something broader.
# --------------------------------------------------------------------------

_PROBE_TEMPLATE = """
import sys
sys.path.insert(0, {src!r})
from pathlib import Path
from workflow_coordinator.evidence import (
    evidence_liveness_path, evidence_processes_provably_absent,
)

print(evidence_processes_provably_absent(evidence_liveness_path(Path({root!r}))))
"""


def _probe_from_another_process(root: Path) -> bool:
    """``flock`` is re-entrant on one descriptor inside one process, so the
    honest probe is from a separate process -- which is also the only case
    that matters, since a holder is always another process."""

    completed = subprocess.run(
        [sys.executable, "-c", _PROBE_TEMPLATE.format(src=_SRC_DIR, root=str(root))],
        text=True, capture_output=True,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip() == "True"


def test_an_unheld_liveness_lock_is_a_positive_absence_proof(tmp_path):
    path = evidence_liveness_path(tmp_path)

    # An absent file is an honest absence proof, and probing must not create
    # it: `wfc resume --preview` calls this and changes nothing at all.
    assert evidence_processes_provably_absent(path) is True
    assert not path.exists()

    lock = acquire_evidence_liveness_lock(path)
    assert lock is not None
    lock.release()
    # The engine's own acquisition creates it, empty: the file is not the
    # fact, its lock state is.
    assert path.is_file() and path.read_bytes() == b""
    assert evidence_processes_provably_absent(path) is True


def test_a_held_liveness_lock_is_never_read_as_absence(tmp_path):
    lock = acquire_evidence_liveness_lock(evidence_liveness_path(tmp_path))
    assert lock is not None
    try:
        assert _probe_from_another_process(tmp_path) is False
    finally:
        lock.release()

    assert _probe_from_another_process(tmp_path) is True


def _leak_command(tmp_path, sentinel: Path, *, close_fds: bool):
    """An evidence command whose grandchild leaves the process group and
    either keeps or closes every inherited descriptor."""

    script = tmp_path / f"leak-{close_fds}.py"
    script.write_text(
        "import pathlib, subprocess, sys\n"
        "child = subprocess.Popen(\n"
        "    [sys.executable, '-c', 'import time; time.sleep(600)'],\n"
        f"    start_new_session=True, close_fds={close_fds!r},\n"
        # The grandchild must not hold the command's own stdout/stderr pipes
        # open, or this command would end in a *timeout* rather than the
        # pass this test needs (which is the separate, already covered
        # escaped-descendant-holding-the-pipe case). Standard-stream
        # redirection does not touch the inherited liveness descriptor,
        # which is the only descriptor under test here.
        "    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,\n"
        "    stderr=subprocess.DEVNULL,\n"
        ")\n"
        f"pathlib.Path({str(sentinel)!r}).write_text(str(child.pid))\n",
        encoding="utf-8",
    )
    definitions = {"leaky": EvidenceCommand((sys.executable, str(script)), 30)}
    return prepare_evidence_commands(("leaky",), definitions, tmp_path)[0]


def test_an_evidence_commands_leaked_descendant_keeps_the_lock_held(tmp_path):
    """The whole mechanism, with real processes: a descendant that survives
    its evidence command keeps the Run's liveness lock held, so a recovery
    that would have to start a new attempt cannot prove absence."""

    sentinel = tmp_path / "leaked.pid"
    prepared = _leak_command(tmp_path, sentinel, close_fds=False)
    lock = acquire_evidence_liveness_lock(evidence_liveness_path(tmp_path))
    assert lock is not None
    leaked_pid = None
    try:
        observation = runner_with_liveness_descriptor(
            PRODUCTION_EVIDENCE_RUNNER, lock.descriptor,
        ).observe(prepared)
        assert observation.status == "pass", observation.summary
        leaked_pid = int(_wait_for_line(sentinel, deadline=time.monotonic() + 20))
        assert _alive(leaked_pid)
    finally:
        lock.release()

    try:
        # The engine that ran the command has released its own copy and the
        # leaked grandchild still holds the same open file description, so
        # "nothing is alive" is not provable.
        assert _probe_from_another_process(tmp_path) is False
    finally:
        if leaked_pid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(leaked_pid, signal.SIGKILL)
            _wait_past_zombie_transition(leaked_pid)

    assert _probe_from_another_process(tmp_path) is True


def test_the_stated_residue_is_a_descendant_that_also_closes_the_descriptor(tmp_path):
    """Checkpoint K5's residue, pinned as exactly that and no more: a
    descendant that both leaves the group and closes the inherited
    descriptor is invisible to this signal. The preview says so; this test
    is what keeps that statement true rather than merely cautious."""

    sentinel = tmp_path / "closed.pid"
    prepared = _leak_command(tmp_path, sentinel, close_fds=True)
    lock = acquire_evidence_liveness_lock(evidence_liveness_path(tmp_path))
    assert lock is not None
    leaked_pid = None
    try:
        observation = runner_with_liveness_descriptor(
            PRODUCTION_EVIDENCE_RUNNER, lock.descriptor,
        ).observe(prepared)
        assert observation.status == "pass", observation.summary
        leaked_pid = int(_wait_for_line(sentinel, deadline=time.monotonic() + 20))
    finally:
        lock.release()
    try:
        assert _alive(leaked_pid)
        assert _probe_from_another_process(tmp_path) is True
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.kill(leaked_pid, signal.SIGKILL)
        _wait_past_zombie_transition(leaked_pid)


def test_a_runner_without_a_descriptor_is_the_identical_unchanged_runner():
    """The baseline probe and every existing caller keep the module-level
    runner, which must still pass no descriptor at all."""

    assert PRODUCTION_EVIDENCE_RUNNER.liveness_descriptor is None
    assert runner_with_liveness_descriptor(PRODUCTION_EVIDENCE_RUNNER, None) is (
        PRODUCTION_EVIDENCE_RUNNER
    )
    armed = runner_with_liveness_descriptor(PRODUCTION_EVIDENCE_RUNNER, 7)
    assert armed is not PRODUCTION_EVIDENCE_RUNNER
    assert armed.liveness_descriptor == 7
    assert PRODUCTION_EVIDENCE_RUNNER.liveness_descriptor is None


def test_a_runner_that_cannot_hold_a_descriptor_is_returned_unchanged():
    """``EvidenceRunner`` is a two-line Protocol, so the hook is duck-typed:
    the fail-closed runner, the fakes and a consumer's own runner are
    untouched by this slice."""

    class Fake:
        def observe(self, command):  # pragma: no cover - never called here
            raise AssertionError("this runner must not be used")

    fake = Fake()
    assert runner_with_liveness_descriptor(fake, 7) is fake
