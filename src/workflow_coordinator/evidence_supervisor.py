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

``start`` does not merely spawn the watcher; it waits, bounded by
``WATCHER_READY_TIMEOUT_SECONDS``, for the watcher's own one-byte
acknowledgement that it is alive and about to arm on the main pipe. A
``Popen`` call that does not raise only proves the watcher process exists, not
that it ever ran -- it can be reaped before executing a line of Python
(resource exhaustion, an OOM kill, a broken interpreter) with no observable
difference to the caller. Without the acknowledgement, ``start`` treats the
attempt as failed (returns ``None``) and reaps whatever it spawned, exactly as
it already does for a pipe or ``Popen`` failure; this is what lets
``evidence.py`` fail closed on a supervisor it cannot confirm is armed rather
than silently running unprotected. The acknowledgement itself is advisory for
the watcher, not a precondition for arming: a failed readiness write or close
is suppressed and the watcher arms on the main pipe regardless, so an engine
death during the watcher's own interpreter startup or the acknowledgement's
round trip is covered exactly as it was before this handshake existed. One
race remains irreducible without a new trust boundary around process creation
itself: between the evidence leader's own ``Popen`` returning and the watcher
process actually being forked and exec'd, an engine ``SIGKILL`` is unwatched
by design (the watcher does not yet exist to hold the read descriptor), and a
``KeyboardInterrupt`` landing inside CPython's own fork/exec machinery before
``Popen`` assigns its result can leave a forked-but-unassigned watcher
candidate process with no Python handle to reap -- though that candidate
still holds the read descriptor and still ends the group on its own. Both are
bounded in width (same order as `Popen` itself) and neither is masked or
claimed closed here.

This proves only that no process which stayed in the evidence leader's process
group is alive afterward. A descendant that escaped into its own session, or
one spawned after the watcher already observed an exit, is not covered -- the
checkpoint's own K5 residue, which R-3 states to the human who resumes
(``wfc resume --preview``) rather than closes. No process identity is made
durable and the watcher is handed no authority beyond signaling one process
group id; the WFC ownership lock is never passed to it or to evidence.
"""

from __future__ import annotations

import contextlib
import os
import select
import subprocess
import sys
from dataclasses import dataclass

GROUP_TERMINATION_GRACE_SECONDS = 3

# Bounded wait for the watcher's own readiness acknowledgement. The watcher's
# first act after `Popen` is to write this byte, so the ordinary case returns
# almost immediately; this bound only matters when the watcher never gets
# that far (resource exhaustion, an immediate crash), and it is what lets a
# missing watcher be told apart from a merely slow one.
WATCHER_READY_TIMEOUT_SECONDS = 2.0

_DONE_BYTE = b"D"
_ACK_BYTE = b"R"

# Standalone, dependency-free: this is spawned with ``python -c``, so it
# cannot ``import`` any part of this package.
_WATCH_SCRIPT = """
import os, signal, sys, time

pgid = int(sys.argv[1])
fd = int(sys.argv[2])
grace = float(sys.argv[3])
done = sys.argv[4].encode("ascii")
ack_fd = int(sys.argv[5])
ack = sys.argv[6].encode("ascii")


def _kill(sig):
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


# Advisory only: an engine already dead before this point has also closed
# its read end of this pipe, and arming on the main pipe below must still
# happen regardless of whether the engine ever saw this acknowledgement.
try:
    os.write(ack_fd, ack)
except OSError:
    pass
try:
    os.close(ack_fd)
except OSError:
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


def _watcher_is_ready(ack_read: int) -> bool:
    """Block up to ``WATCHER_READY_TIMEOUT_SECONDS`` for the watcher's own
    acknowledgement byte. A timeout, an early end-of-file (the watcher died
    or was reaped before writing), and a read error are all "not ready" --
    none of them tell a caller whether the group is actually watched, so
    none of them may be treated as success.

    ``select.select`` raises ``ValueError`` rather than ``OSError`` when a
    descriptor is at or beyond ``FD_SETSIZE`` -- a resource-exhaustion shape
    (many descriptors already open) that must still fail closed, not raise
    out of ``start``.
    """

    try:
        ready, _, _ = select.select([ack_read], [], [], WATCHER_READY_TIMEOUT_SECONDS)
        if not ready:
            return False
        return os.read(ack_read, 1) == _ACK_BYTE
    except (OSError, ValueError):
        return False


def _abandon(process: subprocess.Popen[bytes]) -> None:
    """Best-effort reap of a watcher that never confirmed it is armed. There
    is no live, confirmed watcher to hand ownership of ``process`` to, so
    this is the only place left that can reap it.
    """

    with contextlib.suppress(OSError):
        process.kill()
    with contextlib.suppress(Exception):
        process.wait(timeout=GROUP_TERMINATION_GRACE_SECONDS)


def start(pgid: int) -> GroupSupervisor | None:
    """Start the watcher for process group ``pgid`` and confirm it is armed.

    Returns ``None`` on any failure to create the pipes, spawn the watcher,
    or receive its readiness acknowledgement in time -- a pipe/spawn failure
    is the pre-existing resource-exhaustion case; a missing acknowledgement
    additionally catches a watcher that was spawned but never ran. Every
    failure path reaps whatever was actually created before returning, so no
    caller is ever handed a supervisor that cannot be trusted to be armed.
    The caller decides what "no supervisor" means for the evidence command
    itself; this module does not assume best-effort degradation.
    """

    try:
        read_fd, write_fd = os.pipe()
    except OSError:
        return None
    try:
        ack_read, ack_write = os.pipe()
    except OSError:
        os.close(read_fd)
        os.close(write_fd)
        return None

    process: subprocess.Popen[bytes] | None = None
    supervisor: GroupSupervisor | None = None
    ack_write_open = True
    try:
        try:
            process = subprocess.Popen(
                (
                    sys.executable, "-c", _WATCH_SCRIPT,
                    str(pgid), str(read_fd), str(GROUP_TERMINATION_GRACE_SECONDS),
                    _DONE_BYTE.decode("ascii"), str(ack_write), _ACK_BYTE.decode("ascii"),
                ),
                pass_fds=(read_fd, ack_write),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return None
        with contextlib.suppress(OSError):
            os.close(ack_write)
        ack_write_open = False
        if _watcher_is_ready(ack_read):
            supervisor = GroupSupervisor(process, write_fd)
        return supervisor
    finally:
        with contextlib.suppress(OSError):
            os.close(read_fd)
        with contextlib.suppress(OSError):
            os.close(ack_read)
        if ack_write_open:
            with contextlib.suppress(OSError):
                os.close(ack_write)
        if supervisor is None:
            with contextlib.suppress(OSError):
                os.close(write_fd)
            if process is not None:
                _abandon(process)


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
