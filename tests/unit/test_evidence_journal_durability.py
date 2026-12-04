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
import threading
import time
from pathlib import Path

import pytest

from workflow_coordinator import hop_journal as core_journal
from workflow_coordinator.frontdoor import journal as J

# ``J`` stays the entry point under test -- it is the lifecycle journal's own
# module and re-exports every name used here -- but the framing/append code
# itself now lives in the core (``workflow_coordinator.hop_journal``), so the
# Hop journal can share this one hardened implementation rather than carry a
# second copy of it. The three tests below that have to *patch* an internal
# helper to stall a real call mid-critical-section therefore patch it on
# ``core_journal``, where the calling code resolves it; patching it on ``J``
# would bind a name nothing calls and the stall would never happen. What each
# test asserts is unchanged.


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
    directly after it (which would reproduce the silent-loss shape above).

    The exact final size is checked against the *actual* new frame
    (reconstructed from the ``JournalRecord`` ``append`` returns, so it uses
    the real ``seq``/``ts`` that were actually written) rather than against
    some other, unrelated record's frame: comparing to an unrelated frame
    was the prior version of this test, and it was intermittently flaky,
    because ``json.dumps`` renders a ``float`` timestamp with Python's
    shortest-round-trip ``repr``, whose length varies by a few characters
    from one call to ``time.time()`` to the next. That made the garbage-sized
    margin this test compared against occasionally too small by sheer
    timestamp-length coincidence, independent of whether the repair was
    correct. See ``docs/warm_storage/post-beta-planning/evidence-recovery-v2/
    journal-read-broad-review.adoc`` for the reproduced failure rate."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    alpha_record = j.append("alpha", {"x": 1})
    alpha_frame_length = len(J._frame(J._record_bytes(
        alpha_record.kind, alpha_record.data, seq=alpha_record.seq, ts=alpha_record.ts,
    )))

    frame = J._frame(J._record_bytes("beta", {"y": 2}, seq=2, ts=time.time()))
    with open(path, "ab") as handle:
        handle.write(frame[:3])
        handle.flush()
        os.fsync(handle.fileno())

    gamma_record = j.append("gamma", {"z": 3})
    gamma_frame_length = len(J._frame(J._record_bytes(
        gamma_record.kind, gamma_record.data, seq=gamma_record.seq, ts=gamma_record.ts,
    )))

    assert path.stat().st_size == alpha_frame_length + gamma_frame_length, (
        "the torn 3-byte garbage must be fully truncated away, leaving exactly "
        "the alpha and gamma frames and nothing else"
    )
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


def test_second_appender_genuinely_blocks_until_the_first_releases_the_journal_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Not every real caller of ``Journal.append`` holds the checkout's
    exclusive ownership lock while it appends: ``frontdoor.preservation``
    appends an ``ext.preservation.refused`` fact precisely *while another
    process holds the lock*, and several post-launch append sites in
    ``frontdoor.lifecycle``/``frontdoor.postrun`` run after the lock has
    already been released. ``append`` must not rely on detecting a
    concurrent writer after the fact (a length-only check cannot tell "a
    same-length record was appended and removed again" from "nothing
    happened"); it must make the interleaving impossible by holding its own
    blocking, exclusive ``flock`` on the journal file for the whole
    repair-then-write critical section. Prove that directly: hold one
    appender inside that critical section, confirm a second, concurrent
    appender has not merely "happened" not to race it but is actually
    blocked unable to proceed, then release the first and confirm the
    second completes only afterwards, with both records intact."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {})

    entered = threading.Event()
    release = threading.Event()
    real_record_bytes = J._record_bytes

    def slow_record_bytes(kind, data, *, seq, ts):
        if kind == "slow":
            entered.set()
            release.wait(timeout=5.0)
        return real_record_bytes(kind, data, seq=seq, ts=ts)

    monkeypatch.setattr(core_journal, "_record_bytes", slow_record_bytes)

    order: list[str] = []
    order_lock = threading.Lock()

    def append_slow():
        j.append("slow", {})
        with order_lock:
            order.append("slow")

    first = threading.Thread(target=append_slow)
    first.start()
    assert entered.wait(timeout=5.0), "the slow appender never reached its critical section"

    second_started = threading.Event()

    def append_fast():
        second_started.set()
        j.append("fast", {})
        with order_lock:
            order.append("fast")

    second = threading.Thread(target=append_fast)
    second.start()
    assert second_started.wait(timeout=5.0)
    time.sleep(0.2)
    with order_lock:
        assert order == [], (
            "a second appender completed while the first still held the journal lock"
        )

    release.set()
    first.join(timeout=5.0)
    second.join(timeout=5.0)
    monkeypatch.undo()

    assert order == ["slow", "fast"]
    records = J.Journal(path).read_all()
    assert [(record.kind, record.seq) for record in records] == [
        ("alpha", 1), ("slow", 2), ("fast", 3),
    ]


# --------------------------------------------------------------------------
# read_all() versus a concurrent repairing append: before the fix, an
# unlocked read_all could straddle a repairing append's truncate-then-write
# and observe a splice of the pre-repair and post-repair bytes -- a state
# the file was never actually in -- which could raise a spurious
# JournalCorruptionError on a perfectly healthy journal (N9 in
# journal-broad-review.adoc). read_all now takes the same file's lock,
# shared rather than exclusive, for the whole of its own read.
# --------------------------------------------------------------------------

def test_append_genuinely_blocks_until_a_concurrent_read_all_releases_its_shared_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Prove the serialization directly, not merely the absence of symptoms:
    hold ``read_all`` inside its locked read, confirm a concurrent repairing
    ``append`` genuinely cannot proceed meanwhile, then release and confirm
    the append completes correctly afterward."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {})
    tail_frame = J._frame(J._record_bytes("torn", {}, seq=2, ts=time.time()))
    with open(path, "ab") as handle:
        handle.write(tail_frame[: len(tail_frame) - 7])
        handle.flush()
        os.fsync(handle.fileno())

    real_read_all_from_fd = J._read_all_from_fd
    reader_locked = threading.Event()
    release_reader = threading.Event()
    reader_thread = threading.Thread(target=j.read_all)

    def slow_read_all_from_fd(descriptor, size):
        # _repair_torn_tail (inside a concurrent append) reads through this
        # same module global. Stalling every caller on release_reader would
        # make the appender wait on this hook instead of on the real flock,
        # so the 0.2 s assertion below would hold even with the lock
        # deleted. Only the reader thread may be parked here.
        if threading.get_ident() != reader_thread.ident:
            return real_read_all_from_fd(descriptor, size)
        reader_locked.set()
        release_reader.wait(timeout=5.0)
        return real_read_all_from_fd(descriptor, size)

    monkeypatch.setattr(core_journal, "_read_all_from_fd", slow_read_all_from_fd)

    appended = threading.Event()

    def repair_append():
        j.append("gamma", {})
        appended.set()

    reader_thread.start()
    assert reader_locked.wait(timeout=5.0), "the reader never reached its held-lock window"

    appender_thread = threading.Thread(target=repair_append)
    appender_thread.start()
    time.sleep(0.2)
    assert not appended.is_set(), (
        "a repairing append completed while read_all still held the shared lock"
    )

    release_reader.set()
    reader_thread.join(timeout=5.0)
    appender_thread.join(timeout=5.0)
    monkeypatch.undo()

    assert appended.is_set()
    records = J.Journal(path).read_all()
    assert [(record.kind, record.seq) for record in records] == [("alpha", 1), ("gamma", 2)]


def test_read_all_genuinely_blocks_until_a_concurrent_append_releases_its_exclusive_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """The reverse direction: a ``read_all`` that starts while an ``append``
    holds the file's exclusive lock for its repair-then-write critical
    section must wait for it, not race it."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {})

    real_record_bytes = J._record_bytes
    appender_locked = threading.Event()
    release_appender = threading.Event()

    def slow_record_bytes(kind, data, *, seq, ts):
        if kind == "slow":
            appender_locked.set()
            release_appender.wait(timeout=5.0)
        return real_record_bytes(kind, data, seq=seq, ts=ts)

    monkeypatch.setattr(core_journal, "_record_bytes", slow_record_bytes)

    appender_thread = threading.Thread(target=lambda: j.append("slow", {}))
    appender_thread.start()
    assert appender_locked.wait(timeout=5.0), "the appender never reached its held-lock window"

    read_done = threading.Event()
    result: dict[str, list[tuple[str, int]]] = {}

    def do_read():
        result["records"] = [(record.kind, record.seq) for record in j.read_all()]
        read_done.set()

    reader_thread = threading.Thread(target=do_read)
    reader_thread.start()
    time.sleep(0.2)
    assert not read_done.is_set(), (
        "read_all completed while append still held its exclusive lock"
    )

    release_appender.set()
    appender_thread.join(timeout=5.0)
    reader_thread.join(timeout=5.0)
    monkeypatch.undo()

    assert read_done.is_set()
    assert result["records"] == [("alpha", 1), ("slow", 2)]


def test_concurrent_readers_never_observe_a_spliced_torn_tail_repair(tmp_path: Path):
    """Stress the actual public API: many real concurrent ``read_all`` calls
    racing a single repairing ``append`` must never raise
    ``JournalCorruptionError`` on what is, on disk, always either the
    pre-repair or the post-repair healthy state -- never a splice of the
    two -- across many attempts."""

    for attempt in range(25):
        path = tmp_path / f"journal-{attempt}.jsonl"
        j = J.Journal(path)
        j.append("alpha", {})
        tail_frame = J._frame(J._record_bytes("torn", {}, seq=2, ts=time.time()))
        with open(path, "ab") as handle:
            handle.write(tail_frame[: len(tail_frame) - 7])
            handle.flush()
            os.fsync(handle.fileno())

        errors: list[BaseException] = []
        errors_lock = threading.Lock()

        def reader() -> None:
            try:
                for _ in range(10):
                    J.Journal(path).read_all()
            except BaseException as error:  # noqa: BLE001 - surfaced via the assertion below
                with errors_lock:
                    errors.append(error)

        def appender() -> None:
            try:
                j.append("gamma", {})
            except BaseException as error:  # noqa: BLE001
                with errors_lock:
                    errors.append(error)

        threads = [threading.Thread(target=reader) for _ in range(3)]
        threads.append(threading.Thread(target=appender))
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5.0)

        assert errors == [], f"attempt {attempt}: {errors}"
        records = J.Journal(path).read_all()
        assert [(record.kind, record.seq) for record in records] == [("alpha", 1), ("gamma", 2)]


def test_read_all_releases_its_lock_after_a_corruption_refusal(tmp_path: Path):
    """A ``read_all`` that fails closed on genuine corruption must still
    release its shared lock -- otherwise one corrupt-looking read could
    permanently stall every future ``append`` of the same journal."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {"x": 1})
    raw = bytearray(path.read_bytes())
    first_space = raw.index(b" ")
    second_space = raw.index(b" ", first_space + 1)
    raw[second_space + 3] ^= 0xFF
    path.write_bytes(bytes(raw))

    with pytest.raises(J.JournalCorruptionError):
        J.Journal(path).read_all()

    # A fresh append must not be blocked by a lock the failed read neglected
    # to release; it is still refused, but by the same corruption check, not
    # by a stuck lock -- confirmed by bounding the attempt with a timeout.
    done = threading.Event()

    def try_append() -> None:
        try:
            j.append("beta", {})
        except J.JournalCorruptionError:
            pass
        finally:
            done.set()

    thread = threading.Thread(target=try_append)
    thread.start()
    assert done.wait(timeout=5.0), "append never returned -- the failed read's lock was never released"
    thread.join(timeout=5.0)


def test_a_real_concurrent_process_repairing_and_appending_is_never_seen_as_corrupt_by_a_reader(
    tmp_path: Path,
):
    """Real multi-process concurrency, not only threads (the deployment
    shape: separate processes, separate open file descriptions). A
    separate, independently-launched process repairs a torn tail and
    appends while this process busy-polls ``read_all``; the reader must
    never raise ``JournalCorruptionError`` on what is, on disk, always a
    genuinely healthy state, and the appending process must not be made to
    wait on the reader indefinitely."""

    path = tmp_path / "journal.jsonl"
    j = J.Journal(path)
    j.append("alpha", {})
    tail_frame = J._frame(J._record_bytes("torn", {}, seq=2, ts=time.time()))
    with open(path, "ab") as handle:
        handle.write(tail_frame[: len(tail_frame) - 7])
        handle.flush()
        os.fsync(handle.fileno())

    child_script = f"""
import sys, time
sys.path.insert(0, {str(Path("src").resolve())!r})
from pathlib import Path
from workflow_coordinator.frontdoor import journal as J

time.sleep(0.2)
J.Journal(Path({str(path)!r})).append("gamma", {{}})
"""
    child = subprocess.Popen([sys.executable, "-c", child_script])
    try:
        seen_counts: set[int] = set()
        deadline = time.time() + 10
        while child.poll() is None and time.time() < deadline:
            records = J.Journal(path).read_all()  # must never raise
            seen_counts.add(len(records))
        child.wait(timeout=10)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)

    assert child.returncode == 0, "the appending child process did not exit cleanly"
    assert seen_counts <= {1, 2}, f"an impossible record count was observed: {seen_counts}"
    records = J.Journal(path).read_all()
    assert [(record.kind, record.seq) for record in records] == [("alpha", 1), ("gamma", 2)]


def test_concurrent_appenders_never_lose_a_record_across_a_repaired_torn_tail(
    tmp_path: Path,
):
    """The destructive shape this guards against: one appender finds a
    crash-torn tail and must repair (truncate) it before writing, while a
    second, independent appender is trying to write at the same moment. A
    length-only recheck of the file's size cannot always tell these two
    writers apart -- if the second writer's complete frame happens to be
    exactly as long as the torn tail the first is repairing away, the
    file's length before and after the second writer's append is
    identical, so a guard that only compares lengths would see nothing
    wrong and truncate the second writer's durable record away. Blocking
    serialization makes the actual lengths irrelevant: run many real,
    concurrent, two-thread attempts (whatever lengths they happen to
    produce) and require every one to keep both complete, already-fsynced
    records."""

    for attempt in range(25):
        path = tmp_path / f"journal-{attempt}.jsonl"
        j = J.Journal(path)
        j.append("alpha", {})

        tail_frame = J._frame(J._record_bytes("torn", {}, seq=2, ts=time.time()))
        torn = tail_frame[: len(tail_frame) - 7]
        with open(path, "ab") as handle:
            handle.write(torn)
            handle.flush()
            os.fsync(handle.fileno())

        outcomes: dict[str, Exception | None] = {}

        def run(label: str, kind: str) -> None:
            try:
                j.append(kind, {})
            except Exception as error:
                outcomes[label] = error
            else:
                outcomes[label] = None

        first = threading.Thread(target=run, args=("A", "beta"))
        second = threading.Thread(target=run, args=("B", "gamma"))
        first.start()
        second.start()
        first.join(timeout=5.0)
        second.join(timeout=5.0)

        assert outcomes == {"A": None, "B": None}, outcomes
        records = J.Journal(path).read_all()
        kinds = [record.kind for record in records]
        assert kinds[0] == "alpha"
        assert set(kinds[1:]) == {"beta", "gamma"}, (
            f"attempt {attempt}: a concurrent appender's durable record was lost: {kinds}"
        )
        assert len(records) == 3
        assert [record.seq for record in records] == [1, 2, 3]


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
