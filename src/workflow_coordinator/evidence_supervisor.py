"""Coordinator-owned death-coupled cleanup for one evidence command's process
group (checkpoint P2: ``docs/warm_storage/post-beta-planning/evidence-recovery-
v2/persistence-checkpoint.adoc``, "Process liveness and descendant proof").

``ProductionEvidenceRunner`` already runs each evidence command in its own
session and process group (P1) and ends that group on timeout or a
communication failure. Alone, the new session makes things *worse* on engine
death: a parent-death signal reaches only the direct child, and a detached
group no longer shares the engine's own group either, so nothing sends it any
signal at all if the engine itself is killed. This module closes that gap with
a small, independent watcher process -- itself detached from the evidence
group it may have to kill -- that holds the read end of a pipe whose write end
only the engine keeps open. If the engine exits normally it writes one marker
byte and closes the pipe (``stop``); the watcher sees the byte and exits
without acting. If the engine dies by any means that closes its file
descriptors -- including ``SIGKILL``, which runs no Python code at all -- the
watcher sees end-of-file with no marker byte and, fail-safe, signals the whole
evidence group: ``SIGTERM`` first, then ``SIGKILL`` after a bounded grace
period.

This proves only that no process which stayed in the evidence leader's process
group is alive afterward. A descendant that escaped into its own session, or
one spawned after the watcher already observed an exit, is not covered -- the
checkpoint's own residue, left for R-3 (K5). No process identity is made
durable and the watcher is handed no authority beyond signaling one process
group id; the WFC ownership lock is never passed to it or to evidence.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from dataclasses import dataclass

GROUP_TERMINATION_GRACE_SECONDS = 3

_DONE_BYTE = b"D"

# Standalone, dependency-free: this is spawned with ``python -c``, so it
# cannot ``import`` any part of this package.
_WATCH_SCRIPT = """
import os, signal, sys, time

pgid = int(sys.argv[1])
fd = int(sys.argv[2])
grace = float(sys.argv[3])
done = sys.argv[4].encode("ascii")


def _kill(sig):
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


marker = os.read(fd, 1)
if marker != done:
    _kill(signal.SIGTERM)
    time.sleep(grace)
    _kill(signal.SIGKILL)
os._exit(0)
"""


@dataclass
class GroupSupervisor:
    process: subprocess.Popen[bytes]
    write_fd: int


def start(pgid: int) -> GroupSupervisor | None:
    """Best-effort start of the watcher for process group ``pgid``.

    This is additive hardening over P1, not an admission gate: a transient
    failure to create the pipe or spawn the watcher must not refuse to run
    evidence that would otherwise run correctly, so failure here returns
    ``None`` rather than raising.
    """

    try:
        read_fd, write_fd = os.pipe()
    except OSError:
        return None
    try:
        process = subprocess.Popen(
            (
                sys.executable, "-c", _WATCH_SCRIPT,
                str(pgid), str(read_fd), str(GROUP_TERMINATION_GRACE_SECONDS),
                _DONE_BYTE.decode("ascii"),
            ),
            pass_fds=(read_fd,),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        os.close(read_fd)
        os.close(write_fd)
        return None
    finally:
        with contextlib.suppress(OSError):
            os.close(read_fd)
    return GroupSupervisor(process, write_fd)


def stop(supervisor: GroupSupervisor | None) -> None:
    """Signal a clean handoff and reap the watcher.

    Always safe to call, including after the caller already killed the
    supervised group itself: a watcher that has already acted exits on its
    own, and writing or closing the pipe to it then is a no-op.
    """

    if supervisor is None:
        return
    with contextlib.suppress(OSError):
        os.write(supervisor.write_fd, _DONE_BYTE)
    with contextlib.suppress(OSError):
        os.close(supervisor.write_fd)
    try:
        supervisor.process.wait(timeout=GROUP_TERMINATION_GRACE_SECONDS + 2)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            supervisor.process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            supervisor.process.wait(timeout=2)
