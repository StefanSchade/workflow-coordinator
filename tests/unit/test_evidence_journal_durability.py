"""Hardening regressions for the existing lifecycle journal's write durability.

These do not decide or test any R-2 Hop-journal record schema; they exercise
only the existing, already-published framing/append/read contract in
``frontdoor.journal``: that ``os.write`` may return a short (including zero)
count, that ``append`` must never leave such a short write mistaken for
success nor leave it as a non-tail record a later append could land after,
and that ``read_all`` must fail closed rather than silently drop a valid
record whenever the file shape cannot be explained by an ordinary crash.

Several of these synthesize a "torn write" the same way the pre-existing
``test_lifecycle_journal.py`` tests do: by writing exactly the bytes an
interrupted ``os.write`` would have left, since that is the one reliable,
reproducible way to pin down a specific byte-offset shape. One test
(``test_a_real_process_kill_mid_append_is_safely_recovered``) additionally
uses a real, separately-launched process that is actually ``SIGKILL``ed to
exercise genuine process death rather than only in-process byte surgery; it
does not simulate power loss (the bytes it wrote before being killed were
already ``fsync``ed, so the OS-level durability guarantee is not at issue --
only process-crash recovery is).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from workflow_coordinator.frontdoor import journal as J


# --------------------------------------------------------------------------
# Reproduction: a short write torn mid-header, with a later record appended
# after it, must never be silently dropped by a reader.
# --------------------------------------------------------------------------

@pytest.mark.parametrize("cut", [1, 2, 3, 10, 30])
def test_read_all_fails_closed_when_a_valid_record_follows_an_unreadable_prefix(
    tmp_path: Path, cut: int,
):
    """A record torn short of completion, with a later, fully valid, fsynced
    record appended right after it, can never be produced by an ordinary
    crash (a crash cannot resume the same process and append more durable
    data afterwards). ``read_all`` must refuse the whole journal rather than
    silently drop the real record that follows -- which is exactly what the
    unmodified implementation did for ``cut`` in ``{1, 2}``."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})

    payload = J._record_bytes("beta", {"y": 2}, seq=2, ts=time.time())
    frame = J._frame(payload)
    assert cut < len(frame)
    with open(path, "ab") as handle:
        handle.write(frame[:cut])
        handle.flush()
        os.fsync(handle.fileno())

    gamma_payload = J._record_bytes("gamma", {"z": 3}, seq=2, ts=time.time())
    with open(path, "ab") as handle:
        handle.write(J._frame(gamma_payload))
        handle.flush()
        os.fsync(handle.fileno())

    with pytest.raises(J.JournalCorruptionError):
        J.Journal(path).read_all()


def test_torn_payload_followed_by_a_real_append_fails_closed(tmp_path: Path):
    """Torn mid-*payload* (header complete, body cut short), not just a torn
    header, must be caught the same way once something real follows it."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})

    payload = J._record_bytes("beta", {"y": 2}, seq=2, ts=time.time())
    frame = J._frame(payload)
    header_end = frame.index(b" ", frame.index(b" ") + 1) + 1
    cut = header_end + 2  # a couple of bytes into the JSON payload.
    assert cut < len(frame)
    with open(path, "ab") as handle:
        handle.write(frame[:cut])
        handle.flush()
        os.fsync(handle.fileno())

    with open(path, "ab") as handle:
        handle.write(J._frame(J._record_bytes("gamma", {"z": 3}, seq=2, ts=time.time())))
        handle.flush()
        os.fsync(handle.fileno())

    with pytest.raises(J.JournalCorruptionError):
        J.Journal(path).read_all()


def test_torn_trailing_newline_followed_by_a_real_append_fails_closed(tmp_path: Path):
    """Header and payload both complete, only the trailing newline missing,
    with a real record appended right after: the byte where the newline
    should be is part of the next record, not a newline, so this must raise
    rather than be mistaken for a torn tail."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})

    frame = J._frame(J._record_bytes("beta", {"y": 2}, seq=2, ts=time.time()))
    assert frame.endswith(b"\n")
    with open(path, "ab") as handle:
        handle.write(frame[:-1])
        handle.flush()
        os.fsync(handle.fileno())

    with open(path, "ab") as handle:
        handle.write(J._frame(J._record_bytes("gamma", {"z": 3}, seq=2, ts=time.time())))
        handle.flush()
        os.fsync(handle.fileno())

    with pytest.raises(J.JournalCorruptionError):
        J.Journal(path).read_all()


def test_torn_tail_with_nothing_after_it_is_still_silently_dropped(tmp_path: Path):
    """Control case: when nothing valid follows the torn bytes, this remains
    an ordinary, silently-dropped torn tail (no regression vs. the existing
    ``test_lifecycle_journal.py`` coverage)."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})
    frame = J._frame(J._record_bytes("beta", {"y": 2}, seq=2, ts=time.time()))
    with open(path, "ab") as handle:
        handle.write(frame[:2])
        handle.flush()
        os.fsync(handle.fileno())

    records = J.Journal(path).read_all()
    assert [record.kind for record in records] == ["alpha"]


# --------------------------------------------------------------------------
# append(): short writes, zero-progress writes, and repair-before-write.
# --------------------------------------------------------------------------

def test_append_completes_a_short_os_write_rather_than_leaving_it_torn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """``os.write`` may hand back fewer bytes than asked for; ``append`` must
    keep writing the remainder rather than treating the short count as done."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)

    real_write = os.write
    counts: list[int] = []

    def flaky_write(fd: int, data) -> int:
        counts.append(len(data))
        if len(counts) <= 2:
            return real_write(fd, data[: min(5, len(data))])
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", flaky_write)
    j.append("alpha", {"x": 1})
    monkeypatch.undo()

    assert len(counts) > 1, "the flaky os.write must actually have been exercised"
    records = J.Journal(path).read_all()
    assert [(record.kind, record.data) for record in records] == [("alpha", {"x": 1})]


def test_append_raises_on_a_zero_progress_write_and_does_not_fabricate_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """A ``write()`` that returns ``0`` for a non-empty buffer is not EOF (this
    is a write); it is a stall. ``append`` must raise, not report the record
    as durably appended when no bytes of it ever reached the file."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {})
    before = path.read_bytes()

    monkeypatch.setattr(os, "write", lambda fd, data: 0)
    with pytest.raises(J.JournalError):
        j.append("beta", {})
    monkeypatch.undo()

    assert path.read_bytes() == before, "a failed append must not leave partial bytes claimed as success"
    assert [record.kind for record in J.Journal(path).read_all()] == ["alpha"]


def test_append_repairs_a_preexisting_torn_tail_before_writing_a_new_record(tmp_path: Path):
    """Simulate a previous crash that left a torn (non-final, by construction
    of this test) record on disk, then append through the normal API: the
    garbage must be truncated away first, so the new record never lands
    directly after it (which would reproduce the silent-loss shape above)."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})

    frame = J._frame(J._record_bytes("beta", {"y": 2}, seq=2, ts=time.time()))
    with open(path, "ab") as handle:
        handle.write(frame[:3])
        handle.flush()
        os.fsync(handle.fileno())
    size_with_garbage = path.stat().st_size

    j.append("gamma", {"z": 3})

    assert path.stat().st_size < size_with_garbage + len(frame)
    records = J.Journal(path).read_all()
    assert [(record.kind, record.seq) for record in records] == [("alpha", 1), ("gamma", 2)]


def test_repair_is_idempotent_across_repeated_recovery_attempts(tmp_path: Path):
    """Appending twice in a row after a torn tail must not re-truncate or
    otherwise disturb already-repaired, already-valid data."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {})
    frame = J._frame(J._record_bytes("beta", {}, seq=2, ts=time.time()))
    with open(path, "ab") as handle:
        handle.write(frame[:4])
        handle.flush()
        os.fsync(handle.fileno())

    j.append("gamma", {})
    after_first_repair = path.read_bytes()
    j.append("delta", {})

    assert path.read_bytes().startswith(after_first_repair)
    assert [record.kind for record in J.Journal(path).read_all()] == ["alpha", "gamma", "delta"]


def test_repair_refuses_to_truncate_when_the_file_grew_since_it_was_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Not every real caller of ``Journal.append`` holds the checkout's
    exclusive ownership lock while it appends: ``frontdoor.preservation``
    appends an ``ext.preservation.refused`` fact precisely *while another
    process holds the lock*, and several post-launch append sites in
    ``frontdoor.lifecycle``/``frontdoor.postrun`` run after the lock has
    already been released. So a second writer's complete, already-``fsync``ed
    append can legitimately land between ``_repair_torn_tail`` reading the
    file and truncating it. Reproduce that interleaving with a hook right
    after the read, and assert the size guard turns it into a raised
    ``JournalError`` with no ``os.ftruncate`` call at all -- never a silent
    truncation of the concurrent writer's durable record."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})

    torn = J._frame(J._record_bytes("beta", {"y": 2}, seq=2, ts=time.time()))[:4]
    with open(path, "ab") as handle:
        handle.write(torn)
        handle.flush()
        os.fsync(handle.fileno())
    before = path.read_bytes()

    concurrent_frame = J._frame(J._record_bytes("gamma", {"z": 3}, seq=2, ts=time.time()))
    real_read_all_from_fd = J._read_all_from_fd
    real_ftruncate = os.ftruncate
    truncate_calls: list[tuple[int, int]] = []

    def append_concurrently_right_after_the_read(descriptor: int, size: int) -> bytes:
        data = real_read_all_from_fd(descriptor, size)
        with open(path, "ab") as handle:
            handle.write(concurrent_frame)
            handle.flush()
            os.fsync(handle.fileno())
        return data

    def recording_ftruncate(fd: int, length: int):
        truncate_calls.append((fd, length))
        return real_ftruncate(fd, length)

    monkeypatch.setattr(J, "_read_all_from_fd", append_concurrently_right_after_the_read)
    monkeypatch.setattr(os, "ftruncate", recording_ftruncate)
    with pytest.raises(J.JournalError):
        j.append("delta", {})
    monkeypatch.undo()

    assert truncate_calls == [], "a file that grew since it was read must never be truncated"
    assert path.read_bytes() == before + concurrent_frame, (
        "the concurrent writer's durable, fsynced record must survive the refused repair"
    )


def test_append_refuses_to_write_past_genuine_corruption_rather_than_repairing_it(
    tmp_path: Path,
):
    """A non-torn, digest-mismatched record is corruption, not a crash tear.
    ``append`` must propagate that refusal rather than truncating a record
    that was never torn in the first place."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})
    raw = bytearray(path.read_bytes())
    first_space = raw.index(b" ")
    second_space = raw.index(b" ", first_space + 1)
    raw[second_space + 3] ^= 0xFF
    path.write_bytes(bytes(raw))
    before = path.read_bytes()

    with pytest.raises(J.JournalCorruptionError):
        j.append("beta", {})

    assert path.read_bytes() == before, "a refused append must not alter the untrusted journal"


def test_exception_mid_write_leaves_a_tail_a_later_append_still_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """If the underlying ``write()`` itself fails partway (for example a full
    disk), bytes already handed to the kernel before the failure may still be
    durable once ``fsync``ed; ``append`` must propagate the failure rather
    than claim success, and a later, successful append must still safely
    recover (repair, then append) without losing the earlier valid record."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})

    real_write = os.write
    state = {"calls": 0}

    def failing_write(fd: int, data):
        state["calls"] += 1
        if state["calls"] == 1:
            real_write(fd, data[:3])
            os.fsync(fd)
            raise OSError("simulated write failure after a partial write")
        return real_write(fd, data)

    monkeypatch.setattr(os, "write", failing_write)
    with pytest.raises(OSError):
        j.append("beta", {})
    monkeypatch.undo()

    assert [record.kind for record in J.Journal(path).read_all()] == ["alpha"]

    j.append("gamma", {})
    assert [record.kind for record in J.Journal(path).read_all()] == ["alpha", "gamma"]


# --------------------------------------------------------------------------
# write/flush/fsync/directory ordering.
# --------------------------------------------------------------------------

def test_append_orders_write_then_file_fsync_then_directory_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Track each fd's *role* (not its numeric value, which the OS is free to
    recycle once closed) by tagging it at ``os.open`` time, and assert the
    full sequence: write the frame, fsync the file, close the file, open and
    fsync the directory."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)

    real_open, real_write, real_fsync, real_close = os.open, os.write, os.fsync, os.close
    roles: dict[int, str] = {}
    events: list[tuple[str, str]] = []

    def recording_open(target, flags, mode=0o777):
        fd = real_open(target, flags, mode)
        roles[fd] = "directory" if Path(target) == path.parent else "file"
        events.append(("open", roles[fd]))
        return fd

    def recording_write(fd: int, data):
        events.append(("write", roles[fd]))
        return real_write(fd, data)

    def recording_fsync(fd: int):
        events.append(("fsync", roles[fd]))
        return real_fsync(fd)

    def recording_close(fd: int):
        events.append(("close", roles[fd]))
        return real_close(fd)

    monkeypatch.setattr(os, "open", recording_open)
    monkeypatch.setattr(os, "write", recording_write)
    monkeypatch.setattr(os, "fsync", recording_fsync)
    monkeypatch.setattr(os, "close", recording_close)
    j.append("alpha", {})
    monkeypatch.undo()

    assert events == [
        ("open", "file"),
        ("write", "file"),
        ("fsync", "file"),
        ("close", "file"),
        ("open", "directory"),
        ("fsync", "directory"),
        ("close", "directory"),
    ]


# --------------------------------------------------------------------------
# Real process interruption (not a power-loss simulation: bytes already
# fsynced before the kill are genuinely durable; only the writing process
# itself is actually killed).
# --------------------------------------------------------------------------

def test_a_real_process_kill_mid_append_is_safely_recovered(tmp_path: Path):
    path = tmp_path / "journal.jsonl"
    sentinel = tmp_path / "child.ready"
    child_script = f"""
import os, time
from pathlib import Path
from workflow_coordinator.frontdoor import journal as J

path = Path({str(path)!r})
j = J.Journal(path)
j.append("alpha", {{"x": 1}})

frame = J._frame(J._record_bytes("beta", {{"y": 2}}, seq=2, ts=time.time()))
descriptor = os.open(path, os.O_WRONLY | os.O_APPEND)
os.write(descriptor, frame[:5])
os.fsync(descriptor)
os.close(descriptor)

Path({str(sentinel)!r}).write_text("ready")
time.sleep(60)
"""
    child = subprocess.Popen([sys.executable, "-c", child_script])
    try:
        deadline = time.time() + 10
        while not sentinel.exists() and time.time() < deadline:
            time.sleep(0.05)
        assert sentinel.exists(), "child process never reached its torn-write checkpoint"
    finally:
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=10)

    # The real, killed process left exactly a torn non-final record on disk;
    # nothing valid follows it yet, so a reader drops it as an ordinary tear.
    assert [record.kind for record in J.Journal(path).read_all()] == ["alpha"]

    # A fresh writer (as ``resume_lifecycle`` would be, after re-acquiring the
    # checkout's exclusive lock) must repair and continue cleanly.
    J.Journal(path).append("gamma", {"z": 3})
    assert [record.kind for record in J.Journal(path).read_all()] == ["alpha", "gamma"]
