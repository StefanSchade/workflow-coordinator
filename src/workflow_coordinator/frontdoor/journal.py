"""Durable, append-only lifecycle journal and the per-checkout ownership lock.

The journal is the only durable memory ``frontdoor.lifecycle`` has across
process death: every step it takes writes an "intent" record before the
step's real-world effect and a completion record after, so a later ``resume``
can tell exactly how far a previous, now-dead controller got.  Nothing here
decides workflow semantics; it only stores and replays facts.

Location: ``$XDG_STATE_HOME/wfc`` (fallback ``~/.local/state/wfc``), keyed by
a stable identity of the *canonical* checkout -- the resolved Git top-level
plus the resolved Git common directory -- so two different working-tree
paths that are actually the same checkout (for example reached through a
symlink) share one identity, while two distinct checkouts never collide.

The on-disk journal format is deliberately not "one JSON object per line":
each record is framed with its own encoded byte length and a SHA-256 digest
of those bytes, so a reader can tell a record that was *fully* written from
one truncated mid-``write`` by a crash.  Only the physically last record in
the file may ever be torn; a torn last record is silently dropped, but any
other framing or digest mismatch is reported as corruption and refuses the
whole journal, since that cannot be explained by an ordinary crash.

That "only the last record may be torn" invariant has to be actively
maintained, not merely assumed: ``os.write`` is permitted by POSIX to write
fewer bytes than it was given (a short count, including a legitimate zero,
"no progress" count), and this file is opened ``O_APPEND`` so a later
``append`` always lands at the true end of the file -- immediately after
whatever bytes, complete or not, physically ended up there. ``append``
therefore (a) loops until every byte of its own frame has actually been
written (surfacing, rather than swallowing, a write that cannot make
progress) before it ever calls ``fsync``, so it never *itself* leaves a
short-written, non-tail frame behind on an ordinary successful call, and
(b) repairs a dangling torn tail left by a previous crash -- by truncating
it away -- before composing a new frame, so a fresh record is never written
directly after undigested garbage. Not every caller that appends to this
journal holds the checkout's exclusive ownership lock -- some append
*because* the lock is held elsewhere (a refusal fact), others after already
releasing it -- so repair cannot assume it is the only writer. Rather than
try to detect a concurrent writer after the fact (a length check cannot
tell "nothing changed" apart from "a same-length record was appended and
removed again"), ``append`` holds a blocking, exclusive ``flock`` on the
journal file itself for the entire read-repair-write critical section, on
the one descriptor used for all three steps; every call to ``append`` takes
the same lock, so two writers can never observe or mutate the file at the
same time and the "only the last record may be torn" invariant is actually
true, not merely checked, while repair runs. ``read_all`` takes the same
file's lock too, shared rather than exclusive, for the whole of its own
read; a shared lock still lets any number of readers run together, but it
blocks until no ``append`` is inside its repair-then-write critical section,
and it blocks a later ``append`` from starting until the read is done. Before
this, a reader's read could straddle a repairing ``append`` -- the read is
not guaranteed to be one ``os.read`` either -- and come back a splice of the
pre-repair and post-repair bytes, a state the file was never actually in.
Should a torn-and-then-appended-past state still reach a reader (for
instance a file produced before this discipline existed), ``read_all`` fails
closed: it will not silently drop what looks like a torn prefix if a fully
valid, digest-matching record is recoverable anywhere later in the same
unparsed tail, since an ordinary crash can never produce durable, verifiable
bytes *after* the point it cut a write short.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

_RECORD_HEADER_SEP = " "


class JournalError(RuntimeError):
    """The journal cannot be read or written safely."""


class JournalCorruptionError(JournalError):
    """A non-tail journal record failed its own length/digest check."""


class JournalRootError(JournalError):
    """The configured journal root is not a safe location."""


def state_home() -> Path:
    configured = os.environ.get("XDG_STATE_HOME")
    base = Path(configured) if configured else Path.home() / ".local" / "state"
    return base / "wfc"


def _git_common_dir(repository: Path) -> Path:
    completed = subprocess.run(
        ("git", "-C", str(repository), "rev-parse", "--git-common-dir"),
        text=True, capture_output=True, check=True,
    )
    common = Path(completed.stdout.strip())
    return (repository / common).resolve() if not common.is_absolute() else common.resolve()


@dataclass(frozen=True)
class CanonicalCheckout:
    checkout_id: str
    toplevel: Path
    git_common_dir: Path


def checkout_identity(toplevel: Path, git_common_dir: Path) -> str:
    """The one definition of the canonical checkout digest.

    Extracted so that a caller which must reason about a checkout that does
    not exist yet (``frontdoor.prepare_checkout``, deciding whether a *target
    path* would reproduce a spent checkout identity) computes the identity
    from this same definition rather than a second copy of it.  Both
    arguments must already be resolved; ``canonical_checkout`` below is the
    only resolver.
    """

    return hashlib.sha256(f"{toplevel}\n{git_common_dir}".encode("utf-8")).hexdigest()


def canonical_checkout(repository: Path) -> CanonicalCheckout:
    """Identify ``repository`` by its resolved Git facts, not its given path.

    Hashing the resolved top-level *and* the resolved Git common directory
    (rather than either alone) means a symlinked working tree and a linked
    worktree both map to the one checkout identity their shared object store
    actually represents.
    """

    from ..git_facts import repository_identity

    toplevel = repository_identity(repository)
    common = _git_common_dir(toplevel)
    return CanonicalCheckout(
        checkout_id=checkout_identity(toplevel, common), toplevel=toplevel, git_common_dir=common,
    )


def _is_within_or_equal(candidate: Path, boundary: Path) -> bool:
    return candidate == boundary or boundary in candidate.parents


def _disjoint(a: Path, b: Path) -> bool:
    return not (_is_within_or_equal(a, b) or _is_within_or_equal(b, a))


def require_disjoint_journal_root(journal_root: Path, checkout: CanonicalCheckout) -> None:
    """Refuse a journal root that is, contains, or is contained by the repository."""

    resolved = journal_root.resolve()
    if not _disjoint(resolved, checkout.toplevel) or not _disjoint(resolved, checkout.git_common_dir):
        raise JournalRootError(
            f"journal root is not disjoint from the repository: {resolved}"
        )


def checkout_directory(checkout: CanonicalCheckout, *, root: Path | None = None) -> Path:
    base = root if root is not None else state_home()
    return base / "checkouts" / checkout.checkout_id


@dataclass(frozen=True)
class JournalRecord:
    kind: str
    data: Mapping[str, Any]
    seq: int
    ts: float


def _record_bytes(kind: str, data: Mapping[str, Any], *, seq: int, ts: float) -> bytes:
    payload = {"kind": kind, "seq": seq, "ts": ts, "data": dict(data)}
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _frame(payload: bytes) -> bytes:
    digest = hashlib.sha256(payload).hexdigest()
    header = f"{len(payload)}{_RECORD_HEADER_SEP}{digest}{_RECORD_HEADER_SEP}".encode("ascii")
    return header + payload + b"\n"


def _write_all(descriptor: int, data: bytes) -> None:
    """Write every byte of ``data``, never trusting a single ``os.write``.

    ``os.write`` may legitimately return fewer bytes than requested
    (including a zero "no progress" count that is not EOF, since this is a
    write, not a read). Looping until the full buffer is written is what
    turns that POSIX allowance into "the whole frame or a raised error" --
    without this, a short count would leave a non-tail record silently torn
    on disk with no caller-visible sign anything was wrong.
    """

    view = memoryview(data)
    written = 0
    total = len(view)
    while written < total:
        try:
            count = os.write(descriptor, view[written:])
        except InterruptedError:
            continue
        if count <= 0:
            raise JournalError(
                f"os.write made no progress while appending a journal record "
                f"({written} of {total} bytes written)"
            )
        written += count


def _read_all_from_fd(descriptor: int, size: int) -> bytes:
    """Read exactly ``size`` bytes from ``descriptor``, looping on a short read.

    ``os.read`` is permitted to return fewer bytes than requested for a
    regular file too (for example if interrupted); a single call is not
    guaranteed to return everything ``fstat`` reported.
    """

    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = os.read(descriptor, remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


@dataclass(frozen=True)
class _ScanResult:
    records: tuple[JournalRecord, ...]
    valid_length: int


def _is_valid_frame_at(raw: bytes, start: int, end: int) -> bool:
    """Whether a complete, digest-matching frame begins exactly at ``start``.

    Used only to prove a prefix is *not* an honest crash-torn tail: an
    ordinary crash can truncate a write, but it cannot also leave a later,
    fully valid, verifiable frame durably present after the point it cut
    the write short.
    """

    sep = _RECORD_HEADER_SEP.encode("ascii")
    first_space = raw.find(sep, start, end)
    if first_space == -1:
        return False
    second_space = raw.find(sep, first_space + 1, end)
    if second_space == -1:
        return False
    try:
        declared_len = int(raw[start:first_space].decode("ascii"))
    except ValueError:
        return False
    if declared_len < 0:
        return False
    digest_hex = raw[first_space + 1:second_space].decode("ascii", errors="replace")
    payload_start = second_space + 1
    payload_end = payload_start + declared_len
    if payload_end + 1 > end:
        return False
    if raw[payload_end:payload_end + 1] != b"\n":
        return False
    payload = raw[payload_start:payload_end]
    if hashlib.sha256(payload).hexdigest() != digest_hex:
        return False
    try:
        json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeError):
        return False
    return True


def _tail_hides_a_recoverable_record(raw: bytes, offset: int, length: int) -> bool:
    return any(_is_valid_frame_at(raw, start, length) for start in range(offset + 1, length))


def _scan(raw: bytes, *, source: Path) -> _ScanResult:
    """Replay every durable record, dropping only a genuinely torn tail.

    A crash can only ever shorten the file below what the record being
    appended would require (an incomplete header, or a complete header
    whose declared payload length and trailing newline are not fully
    present) -- that shape is indistinguishable from an ordinary torn
    write and is silently dropped, *provided* nothing recoverable sits
    later in that same unparsed tail (see ``_tail_hides_a_recoverable_record``).
    A record whose declared length and trailing newline *are* fully present
    but whose digest (or JSON) does not match cannot be produced by a crash
    during a single ``write()``; that is reported as corruption instead,
    wherever in the file it is.
    """

    records: list[JournalRecord] = []
    offset = 0
    length = len(raw)
    sep = _RECORD_HEADER_SEP.encode("ascii")
    while offset < length:
        first_space = raw.find(sep, offset)
        if first_space == -1:
            break  # torn: header itself was cut off before completion.
        second_space = raw.find(sep, first_space + 1)
        if second_space == -1:
            break  # torn: digest field was cut off before completion.
        try:
            declared_len = int(raw[offset:first_space].decode("ascii"))
        except ValueError as error:
            raise JournalCorruptionError(f"journal corruption in {source}: {error}") from error
        digest_hex = raw[first_space + 1:second_space].decode("ascii")
        payload_start = second_space + 1
        payload_end = payload_start + declared_len
        if payload_end + 1 > length:
            break  # torn: payload (and/or its trailing newline) was cut off.
        if raw[payload_end:payload_end + 1] != b"\n":
            raise JournalCorruptionError(f"journal corruption in {source}: missing record terminator")
        payload = raw[payload_start:payload_end]
        if hashlib.sha256(payload).hexdigest() != digest_hex:
            raise JournalCorruptionError(f"journal corruption in {source}: digest mismatch")
        try:
            parsed = json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeError) as error:
            raise JournalCorruptionError(f"journal corruption in {source}: {error}") from error
        records.append(JournalRecord(
            kind=parsed["kind"], data=parsed["data"], seq=parsed["seq"], ts=parsed["ts"],
        ))
        offset = payload_end + 1
    if offset < length and _tail_hides_a_recoverable_record(raw, offset, length):
        raise JournalCorruptionError(
            f"journal corruption in {source}: a valid record follows an unreadable prefix "
            f"(cannot be an ordinary torn write)"
        )
    return _ScanResult(records=tuple(records), valid_length=offset)


class Journal:
    """One append-only, fsync-durable record log for a single checkout."""

    def __init__(self, path: Path):
        self.path = path

    def _fsync_directory(self) -> None:
        directory = os.open(self.path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    def _repair_torn_tail(self, descriptor: int) -> tuple[JournalRecord, ...]:
        """Truncate away a dangling torn tail left by a previous crash, and
        return the valid records that remain.

        Must run, and the truncation (if any) must land on disk, before any
        new frame is composed: this journal is written ``O_APPEND``, so
        without this a new record would land directly after undigested
        garbage, and a reader could no longer tell "an honest crash tear"
        from "garbage that happens to precede a real record" (see
        ``_tail_hides_a_recoverable_record``). A genuinely corrupt (non-torn)
        journal is never repaired here -- ``_scan`` raises instead, and this
        propagates, refusing to write into a journal whose existing contents
        cannot be trusted.

        Called only from ``append``, on the descriptor on which ``append``
        already holds this journal's exclusive, blocking ``flock`` for the
        whole read-repair-write critical section: no other writer can be
        reading or mutating the file while this runs, so there is no window
        in which a concurrent append could land between the read and the
        truncate, and nothing here needs to re-check the file's size.
        """

        size = os.fstat(descriptor).st_size
        raw = _read_all_from_fd(descriptor, size)
        result = _scan(raw, source=self.path)
        if result.valid_length != len(raw):
            os.ftruncate(descriptor, result.valid_length)
            os.fsync(descriptor)
            self._fsync_directory()
        return result.records

    def append(self, kind: str, data: Mapping[str, Any] | None = None) -> JournalRecord:
        """Append one durable record, serialized against every other
        appender of this journal.

        Not every caller holds the checkout's exclusive ownership lock while
        it appends (``frontdoor.preservation`` appends a refusal fact
        precisely *while another process holds the lock*, and several
        post-launch append sites in ``frontdoor.lifecycle`` and
        ``frontdoor.postrun`` run after that lock has already been
        released), so this method cannot assume it is the only writer. It
        takes its own blocking, exclusive ``flock`` on the journal file for
        the entire repair-then-write critical section -- on one descriptor,
        opened once -- so two concurrent calls to ``append`` (in this or any
        other process) can never interleave: the second always waits for the
        first to finish, fsync included, before it can even read the file.
        """

        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                records = self._repair_torn_tail(descriptor)
                seq = len(records) + 1
                ts = time.time()
                payload = _record_bytes(kind, data or {}, seq=seq, ts=ts)
                frame = _frame(payload)
                _write_all(descriptor, frame)
                os.fsync(descriptor)
            finally:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)
        self._fsync_directory()
        return JournalRecord(kind=kind, data=data or {}, seq=seq, ts=ts)

    def read_all(self) -> tuple[JournalRecord, ...]:
        """Replay every durable record; see ``_scan`` for the precise rule
        distinguishing a silently-dropped torn tail from reported corruption.

        Takes a blocking, shared ``flock`` on the journal file for the
        duration of the read. Before this, nothing stopped a repairing
        ``append`` (which truncates a torn tail, then writes a new frame)
        from running *while* an unlocked reader's read of the file was still
        in flight; the read can take more than one ``os.read`` internally
        (CPython's buffered I/O sizes the read from an initial ``fstat``
        and loops if that undershoots), so a reader could observe some bytes
        from before the repair and some from after, a splice neither state
        of the file ever actually was. The shared lock closes that: it
        blocks until no ``append`` holds the file's exclusive lock, and an
        ``append`` that starts afterward blocks until this read (and every
        other concurrent shared-lock reader) releases, so the bytes read
        here are always a single, real on-disk state -- never a splice of
        two. A shared lock still lets any number of concurrent readers
        proceed together; only a writer excludes them. Nothing in ``append``
        calls back into ``read_all`` (it reads through its own already-held
        descriptor via ``_read_all_from_fd``), so this cannot deadlock
        against ``append``'s own exclusive lock.
        """

        try:
            descriptor = os.open(self.path, os.O_RDONLY)
        except FileNotFoundError:
            return ()
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH)
            try:
                size = os.fstat(descriptor).st_size
                raw = _read_all_from_fd(descriptor, size)
            finally:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)
        return _scan(raw, source=self.path).records

    def latest(self, kinds: tuple[str, ...] | None = None) -> JournalRecord | None:
        records = self.read_all()
        if kinds is None:
            return records[-1] if records else None
        for record in reversed(records):
            if record.kind in kinds:
                return record
        return None

    def count(self, kind: str) -> int:
        return sum(1 for record in self.read_all() if record.kind == kind)


@dataclass(frozen=True)
class LockHandle:
    """An open file descriptor holding the per-checkout exclusive ``flock``.

    Keep this object (and its fd) alive for as long as this process may be
    the sole authority over the checkout; closing it (``release_lock``) is
    the only way to give it up early. Passing ``handle.fd`` to a child via
    ``subprocess.Popen(..., pass_fds=(handle.fd,))`` lets that child keep the
    same lock held purely by holding the same open file description, even
    after this process exits without ever calling ``release_lock``.
    """

    fd: int
    path: Path


def journal_path(checkout_dir: Path) -> Path:
    """The one definition of a checkout's journal file name.

    ``frontdoor.lifecycle`` opens it for the checkout it operates on;
    ``frontdoor.prepare_checkout`` asks whether it already exists for the
    checkout identity a *target path* would have.  One definition, so the two
    can never look at different files.
    """

    return checkout_dir / "journal.jsonl"


def lock_path(checkout_dir: Path) -> Path:
    return checkout_dir / "lock"


def try_acquire_lock(checkout_dir: Path) -> LockHandle | None:
    """Attempt one non-blocking exclusive acquire; ``None`` if already held."""

    checkout_dir.mkdir(parents=True, exist_ok=True)
    path = lock_path(checkout_dir)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return LockHandle(fd=descriptor, path=path)


def release_lock(handle: LockHandle) -> None:
    try:
        fcntl.flock(handle.fd, fcntl.LOCK_UN)
    finally:
        os.close(handle.fd)


def query_lock_held(checkout_dir: Path) -> bool:
    """Report whether some process currently holds the ownership lock.

    This is ownership evidence only: not process supervision and not a
    quiescence proof. A held lock means a process launched by some lifecycle
    attempt on this checkout may still be running. A free lock means no such
    holder remains right now -- it does *not* prove an engine was never
    started; after any launch attempt of unknown outcome, the lifecycle
    refuses to launch again rather than trust a free lock alone (DG-3,
    2026-11-19). This is the one query BP4b's candidate-preservation slice
    is published to use.
    """

    handle = try_acquire_lock(checkout_dir)
    if handle is None:
        return True
    release_lock(handle)
    return False
