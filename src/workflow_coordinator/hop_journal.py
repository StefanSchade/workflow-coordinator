"""The framed append-only record log, and the per-Run Hop journal on it.

Two layers live here, in this order:

*The generic framed journal* (``Journal`` and its framing helpers). This code
was the Front Door's alone (``frontdoor/journal.py``) until the Hop journal
needed exactly the same guarantees. It is *moved* here rather than copied:
``frontdoor`` may import the core and never the reverse (the import-direction
invariant ``tests/architecture/test_bp1_identity.py`` enforces), so a shared
primitive has to live in the core, and a second framing implementation would
be a second set of crash-consistency bugs to find. ``frontdoor.journal``
re-exports every name it used to define, so the lifecycle journal's own
callers and tests are unaffected.

*The Hop journal* (``HopJournalWriter`` and its records). One append-only
file per Run, ``hop-journal.jsonl``, in the Run root beside ``run.json``. It
records the facts a Hop establishes *while it is in flight* and that nothing
durable holds today: the validated accepted result and the commit plan before
Git is mutated, the observed commit before evidence runs, and each evidence
Observation before the next command starts.

What this is *not*, and what may read it:

* It is not a second authority. ``run.json`` stays authoritative for
  everything reduced, ``dispatch.json`` for "this Hop was dispatched and is
  charged or owed", Git for repository content. No record here restates a
  reduced route, status or Finding, and no reader below treats a record as
  something ``run.json`` has already decided.
* Two functions here read it, and nothing else interprets these records.
  ``last_completed_evidence_observations`` (S-3, decision D8) projects a
  Hop's own last completed evidence attempt into its successor's prompt
  context -- name, status and summary, and, for a non-passing Observation
  that recorded one, the validated bounded untrusted output tail (HED slice
  1; the Coordinator's own prompt block is the one consumer, and only for a
  review-less Worker Hop). It decides nothing: the same context an
  uninterrupted Run already built from an in-process variable.
  ``plan_hop_recovery`` (R-3, below) reads one *interrupted* Hop's records
  together with the persisted Run, its dispatch marker, the profile and one
  live Git observation, and returns one plan of a closed set for ``wfc
  resume``. It decides whether that Hop can be completed; it performs
  nothing, writes nothing and runs no Git command. Unless the Run's own
  phase declares ``evidence_inconclusive: reconcile`` on a schema-2 Run and
  profile, every state returns one of the plans that mean "not this class's
  business", which leave today's handling exactly as it was (D17). The
  boundary that acts on a ``complete_accepted`` plan,
  ``slice4.complete_accepted_hop``, does reduce that Hop from the recorded
  accepted result -- and, where the records already hold an evidence
  attempt it may use, from that attempt -- after re-observing live Git and
  re-validating the recorded result against the phase's own selected
  contract and the marker's invocation identity. The maintainer decisions
  K4 to K6 that gated this consumption are answered in the R-3 dossier's
  ``decisions.adoc``, ratified by the maintainer on 2026-12-04. Both readers
  fail closed rather than guess when the journal cannot name the Hop they
  are asked about.
* It carries no verdict. "Evidence passed/failed", "permitted routes",
  "attempt count" and "pending" stay derived: a verdict stored beside the
  Observations it is derived from is a second truth that can disagree with
  the first.

Durability and ordering are the point, so both are explicit:

* Every record is one ``Journal.append``: the whole frame written (looping
  over short writes), ``fsync`` of the file, then of the directory, before
  the call returns. A record that cannot be written raises, and the caller
  lets the Hop fail closed rather than proceeding past a fact it failed to
  persist.
* The admitted order is fixed and checked, inside the same exclusive lock
  the append itself holds, against what is actually on disk: a record whose
  predecessor is missing, whose identity does not match this Hop, whose
  attempt or command ordinal is not the next one, or which belongs to
  another Run, is refused. This is write-time self-consistency, not
  recovery: it reconstructs nothing, skips and repeats no effect, and
  chooses no route.
* The durability claim is about *process death*: a killed or crashed engine
  leaves a prefix of this file, and the next reader sees exactly the records
  whose ``append`` returned, plus at most a torn tail that the framing
  identifies and drops. Power loss is *not* claimed as empirically proven
  (call order is testable, platform durability is not); and Git's own
  default ``core.fsync`` does not cover loose objects or refs, so a power
  loss can leave a ``commit_observed`` record naming a commit the repository
  no longer has. That state is an inconsistency a consumer must refuse, and
  ``plan_hop_recovery`` does refuse it -- live HEAD and the commits above the
  base are compared against the recorded ones before any plan to complete a
  Hop is returned. No Git durability policy is changed here.
"""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .evidence import UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES
from .model import CommitPlan, DispatchMarker, Observation, Run, RunStatus, WorkflowProfile
from .reducer import (
    AGENT_ATTRIBUTION,
    COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP,
    HOP_COMPLETION_RECONCILE_REASON,
    UNCERTAIN_DISPATCH_OUTCOME,
    UNCERTAIN_DISPATCH_ROLE,
    diagnose_hop_completion_recovery_eligibility,
    hop_completion_admitted,
)

# --------------------------------------------------------------------------
# The generic framed, append-only, fsync-durable record log.
#
# Moved here (behaviour, comments and all) from ``frontdoor/journal.py``, with
# its rationale, which is restated below rather than left behind in a module
# that no longer holds the code:
#
# The on-disk format is deliberately not "one JSON object per line": each
# record is framed with its own encoded byte length and a SHA-256 digest of
# those bytes, so a reader can tell a record that was *fully* written from one
# truncated mid-``write`` by a crash. Only the physically last record in the
# file may ever be torn; a torn last record is silently dropped, but any other
# framing or digest mismatch is reported as corruption and refuses the whole
# journal, since that cannot be explained by an ordinary crash.
#
# That "only the last record may be torn" invariant has to be actively
# maintained, not merely assumed: ``os.write`` is permitted by POSIX to write
# fewer bytes than it was given (a short count, including a legitimate zero,
# "no progress" count), and the file is opened ``O_APPEND`` so a later
# ``append`` always lands at the true end of the file -- immediately after
# whatever bytes, complete or not, physically ended up there. ``append``
# therefore (a) loops until every byte of its own frame has actually been
# written (surfacing, rather than swallowing, a write that cannot make
# progress) before it ever calls ``fsync``, so it never *itself* leaves a
# short-written, non-tail frame behind on an ordinary successful call, and
# (b) repairs a dangling torn tail left by a previous crash -- by truncating
# it away -- before composing a new frame, so a fresh record is never written
# directly after undigested garbage.
#
# Repair cannot assume it is the only writer. Not every caller of the
# lifecycle journal holds that checkout's exclusive ownership lock while it
# appends -- some append *because* the lock is held elsewhere (a refusal
# fact), others after already releasing it. Rather than try to detect a
# concurrent writer after the fact (a length check cannot tell "nothing
# changed" apart from "a same-length record was appended and removed again"),
# ``append`` holds a blocking, exclusive ``flock`` on the journal file itself
# for the entire read-repair-write critical section, on the one descriptor
# used for all three steps; every call to ``append`` takes the same lock, so
# two writers can never observe or mutate the file at the same time and the
# invariant is actually true, not merely checked, while repair runs.
# ``read_all`` takes the same file's lock too, shared rather than exclusive,
# for the whole of its own read; a shared lock still lets any number of
# readers run together, but it blocks until no ``append`` is inside its
# repair-then-write critical section, and it blocks a later ``append`` from
# starting until the read is done. Before this, a reader's read could straddle
# a repairing ``append`` -- the read is not guaranteed to be one ``os.read``
# either -- and come back a splice of the pre-repair and post-repair bytes, a
# state the file was never actually in. Should a torn-and-then-appended-past
# state still reach a reader (for instance a file produced before this
# discipline existed), ``read_all`` fails closed: it will not silently drop
# what looks like a torn prefix if a fully valid, digest-matching record is
# recoverable anywhere later in the same unparsed tail, since an ordinary
# crash can never produce durable, verifiable bytes *after* the point it cut
# a write short.
# --------------------------------------------------------------------------

_RECORD_HEADER_SEP = " "


class JournalError(RuntimeError):
    """The journal cannot be read or written safely."""


class JournalCorruptionError(JournalError):
    """A non-tail journal record failed its own length/digest check."""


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
        try:
            record = JournalRecord(
                kind=parsed["kind"], data=parsed["data"], seq=parsed["seq"],
                ts=parsed["ts"],
            )
        except (KeyError, TypeError) as error:
            # A payload whose digest matches but which is not a record: no
            # crash can produce it, yet "the journal cannot be read" is the
            # one answer a caller handles, and an unnamed ``KeyError``
            # escaping from here would reach callers that do not
            # (WI-WFC-EVIDENCE-RECOVERY-FIXES-002, feature review N9).
            raise JournalCorruptionError(
                f"journal corruption in {source}: record is missing {error}"
            ) from error
        records.append(record)
        offset = payload_end + 1
    if offset < length and _tail_hides_a_recoverable_record(raw, offset, length):
        raise JournalCorruptionError(
            f"journal corruption in {source}: a valid record follows an unreadable prefix "
            f"(cannot be an ordinary torn write)"
        )
    return _ScanResult(records=tuple(records), valid_length=offset)


# A precondition is called with the records already durable in the journal,
# inside ``append``'s own exclusive lock, and either returns ``None`` to let
# the append proceed, returns an existing record to report "this exact
# record is already durable, append nothing", or raises to refuse the write.
JournalPrecondition = Callable[["tuple[JournalRecord, ...]"], "JournalRecord | None"]


#: Creation mode of the lifecycle journal, unchanged since it was written.
#: A journal that carries agent-authored semantic content passes a narrower
#: one (see ``HopJournalWriter``); only the creating call decides, so an
#: existing file keeps whatever mode it already has.
DEFAULT_JOURNAL_MODE = 0o644


class Journal:
    """One append-only, fsync-durable record log for a single checkout."""

    def __init__(self, path: Path, *, create_mode: int = DEFAULT_JOURNAL_MODE):
        self.path = path
        self.create_mode = create_mode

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

    def append(
        self,
        kind: str,
        data: Mapping[str, Any] | None = None,
        *,
        precondition: JournalPrecondition | None = None,
    ) -> JournalRecord:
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

        ``precondition``, when given, is evaluated *inside* that same
        critical section, against the records actually durable at that
        moment (the ones ``_repair_torn_tail`` has just replayed anyway to
        number this record). A caller that validated the journal with a
        separate read first would be deciding on a state another writer
        could have changed; this leaves no such window. Raising from it
        writes nothing; returning a record from it writes nothing and
        reports that record instead, which is how an idempotent re-record
        of an identical fact stays a single durable record.
        """

        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(
            self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND, self.create_mode
        )
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            try:
                records = self._repair_torn_tail(descriptor)
                if precondition is not None:
                    already = precondition(records)
                    if already is not None:
                        return already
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


# --------------------------------------------------------------------------
# The Hop journal: records, identity and the one writer.
# --------------------------------------------------------------------------

HOP_JOURNAL_FILENAME = "hop-journal.jsonl"

#: Version of the *record payload* shape below. Deliberately separate from
#: the Run, marker and evidence-document schema versions: those name the
#: authoritative state this file never duplicates, and this file is not
#: allowed to make any of them move.
HOP_RECORD_SCHEMA_VERSION = 1

HOP_ACCEPTED = "hop_accepted"
COMMIT_OBSERVED = "commit_observed"
EVIDENCE_ATTEMPT_STARTED = "evidence_attempt_started"
EVIDENCE_COMMAND_OBSERVED = "evidence_command_observed"
EVIDENCE_ATTEMPT_COMPLETED = "evidence_attempt_completed"

#: Every kind this file may contain, in the one admitted order. Five kinds,
#: not the architecture plan's seven: ``hop_reduced`` would restate what
#: ``run.json`` already decides (a second truth, plus a cross-file digest
#: rule to keep them agreeing), and ``evidence_command_started`` would only
#: be needed by a liveness proof that had to reconstruct a running command
#: from durable records. R-3, the slice that acts on K5, needs none: it
#: proves liveness from the live system -- the evidence process group and
#: the per-Run liveness lock (``evidence.py``) -- so five kinds still
#: suffice. See ``r2-implementation.adoc`` and ``r3-implementation.adoc`` in
#: ``docs/warm_storage/post-beta-planning/evidence-recovery-v2/``.
HOP_RECORD_KINDS = (
    HOP_ACCEPTED,
    COMMIT_OBSERVED,
    EVIDENCE_ATTEMPT_STARTED,
    EVIDENCE_COMMAND_OBSERVED,
    EVIDENCE_ATTEMPT_COMPLETED,
)

#: An accepted result is agent-authored and this file has no other bound on
#: its size, so one is stated here. Over the limit, the canonical bytes are
#: left out and the record says so, with the digest and the byte count it
#: would have had: an omission a consumer can see and refuse, never a
#: silent truncation that would make the recorded digest a lie.
MAX_ACCEPTED_RESULT_BYTES = 256 * 1024

RESULT_OMITTED_TOO_LARGE = "exceeds_max_accepted_result_bytes"

#: The one ``hop_accepted.ignored_state.result`` word that lets trusted
#: evidence run for the Hop (D4, slice S5); ``"changed"`` and
#: ``"unchecked"`` are the refusals.
IGNORED_STATE_CHECK_PASSED = "unchanged"

#: This file carries the agent's own accepted result and the bounded
#: untrusted tails of its evidence commands, so it is created no more
#: readable than the Run snapshot beside it, which ``atomic_write_text``
#: publishes through ``tempfile.mkstemp`` and therefore owner-only. The
#: lifecycle journal's own mode is deliberately left alone.
HOP_JOURNAL_CREATE_MODE = 0o600

_IDENTITY_FIELDS = ("run_id", "hop_id", "sequence", "invocation_id")


class HopJournalError(JournalError):
    """The Hop journal would become inconsistent, so nothing was written.

    Raised for a refusal, never for a fact that was merely surprising: a
    missing predecessor record, an identity that is not this Hop's, a
    non-consecutive attempt or command ordinal, a record of another Run, an
    unknown record kind, or a completion record that disagrees with the
    Observations actually on disk.
    """


def hop_journal_path(run_root: Path) -> Path:
    """The one definition of the Hop journal's file name, in the Run root.

    Beside ``run.json`` and ``dispatch.json`` rather than under a new
    directory, so the archiver reaches it with one more depth-one
    allow-list entry (``frontdoor.archive.CHECKOUT_ALLOW``) and no new
    traversal rule.
    """

    return run_root / HOP_JOURNAL_FILENAME


@dataclass(frozen=True)
class HopIdentity:
    """The identity every record of one Hop carries, and is checked against.

    Exactly the marker's own identity fields (``model.DispatchMarker``), so
    "these records and that marker are the same Hop" is a field-by-field
    comparison rather than an inference.
    """

    run_id: str
    hop_id: str
    sequence: int
    invocation_id: str

    def as_data(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "hop_id": self.hop_id,
            "sequence": self.sequence,
            "invocation_id": self.invocation_id,
        }


def _identity_of(record: JournalRecord, *, source: Path) -> HopIdentity:
    data = record.data
    if record.kind not in HOP_RECORD_KINDS:
        raise HopJournalError(
            f"{source}: unknown Hop journal record kind {record.kind!r}"
        )
    if not isinstance(data, Mapping) or any(field not in data for field in _IDENTITY_FIELDS):
        raise HopJournalError(f"{source}: Hop journal record {record.seq} lacks its identity")
    if data.get("schema_version") != HOP_RECORD_SCHEMA_VERSION:
        raise HopJournalError(
            f"{source}: Hop journal record {record.seq} has unsupported schema version "
            f"{data.get('schema_version')!r}"
        )
    sequence = data["sequence"]
    if isinstance(sequence, bool) or not isinstance(sequence, int):
        raise HopJournalError(f"{source}: Hop journal record {record.seq} has a non-integer sequence")
    return HopIdentity(
        run_id=str(data["run_id"]),
        hop_id=str(data["hop_id"]),
        sequence=sequence,
        invocation_id=str(data["invocation_id"]),
    )


def read_hop_journal(path: Path) -> tuple[JournalRecord, ...]:
    """Every durable Hop record, or a refusal.

    Fails closed on corruption (through ``_scan``) and on any record whose
    kind, schema version or identity shape this module does not define. The
    one read every consumer of these records goes through: the
    restart-stable prompt context (``operator``), the engine's completion
    path (``slice4.complete_accepted_hop``), the Front Door's read-only
    recovery diagnosis (``frontdoor.lifecycle``), and tests. The writer
    checks the same shapes itself, on the records the append's own lock
    read (``_records_of_hop``). What a consumer may conclude from these
    records is bounded by this module's docstring, and one that cannot read
    the file refuses rather than treating it as empty.
    """

    records = Journal(path).read_all()
    for record in records:
        _identity_of(record, source=path)
    return records


@dataclass(frozen=True)
class JournalUntrustedDiagnostic:
    """The bounded untrusted output tail of one non-passing Observation, as the
    journal holds it (HED slice 1): the decoded bytes of the two tails the
    evidence runner captured (at most
    ``evidence.UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES`` each) and whether the
    capture cut each stream, beside the command's trusted identity.

    The bytes are untrusted command output. Nothing here parses, classifies or
    redacts them, and no decision of the Coordinator reads them; the one
    consumer is the prompt block of ``operator`` for a review-less Worker Hop.
    """

    command_name: str
    argv_digest: str
    stdout_tail: bytes
    stdout_tail_truncated: bool
    stderr_tail: bytes
    stderr_tail_truncated: bool


@dataclass(frozen=True)
class JournalEvidenceObservation:
    """The projection of one durable evidence Observation: name, status and
    summary (D8), and -- only when the record holds one and has validated it --
    the bounded untrusted output tail (HED slice 1). Read back from an
    ``evidence_command_observed`` record; every other field of the record's
    ``observation`` stays on disk, unprojected."""

    provider: str
    status: str
    summary: str
    untrusted_diagnostic: JournalUntrustedDiagnostic | None = None


def _untrusted_diagnostic_of(
    observation: Mapping[str, Any], *, record: JournalRecord, hop_id: str,
) -> JournalUntrustedDiagnostic | None:
    """The recorded capture of ``observation``, validated here and nowhere else.

    The two validators the capture meets elsewhere do not cover this read:
    ``serialization._untrusted_diagnostic`` runs only when
    ``execution-evidence.json`` is loaded and ``persistence.observation_from_data``
    coerces its inner fields and never decodes the base64. So this check is the
    projection's own, fail closed (03 section 5): a capture that is present but
    malformed -- not a mapping, a missing field, a non-string tail, a
    non-boolean flag, a tail that is not strict base64 or decodes to more than
    the capture limit, or no command identity beside it -- means the journal is
    not the journal the Coordinator believes it is, and is never read as "no
    block" or as an empty one. An absent or ``null`` capture is the normal case
    (a pass, a resolution or a spawn error) and yields ``None``.
    """

    capture = observation.get("untrusted_diagnostic")
    if capture is None:
        return None
    where = f"Hop journal evidence command record {record.seq} of {hop_id}"
    if not isinstance(capture, Mapping):
        raise HopJournalError(f"{where} holds a malformed untrusted_diagnostic")
    tails: dict[str, bytes] = {}
    flags: dict[str, bool] = {}
    for stream in ("stdout", "stderr"):
        encoded = capture.get(f"{stream}_tail_base64")
        flag = capture.get(f"{stream}_tail_truncated")
        if not isinstance(encoded, str):
            raise HopJournalError(
                f"{where} holds an untrusted_diagnostic without a text {stream}_tail_base64"
            )
        if not isinstance(flag, bool):
            raise HopJournalError(
                f"{where} holds an untrusted_diagnostic without a boolean {stream}_tail_truncated"
            )
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except ValueError as error:  # binascii.Error is a ValueError
            raise HopJournalError(
                f"{where} holds an untrusted_diagnostic whose {stream}_tail_base64 is not base64"
            ) from error
        if len(decoded) > UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES:
            raise HopJournalError(
                f"{where} holds an untrusted_diagnostic whose {stream} tail exceeds the capture limit"
            )
        tails[stream], flags[stream] = decoded, flag
    identity = {key: observation.get(key) for key in ("command_name", "argv_digest")}
    if not all(isinstance(value, str) for value in identity.values()):
        raise HopJournalError(
            f"{where} holds an untrusted_diagnostic beside no command_name and argv_digest"
        )
    return JournalUntrustedDiagnostic(
        command_name=identity["command_name"],
        argv_digest=identity["argv_digest"],
        stdout_tail=tails["stdout"],
        stdout_tail_truncated=flags["stdout"],
        stderr_tail=tails["stderr"],
        stderr_tail_truncated=flags["stderr"],
    )


def last_completed_evidence_observations(
    records: Sequence[JournalRecord],
    *,
    run_id: str,
    hop_id: str,
    hop_sequence: int,
) -> tuple[JournalEvidenceObservation, ...]:
    """The named Hop's last completed evidence attempt, projected per D8.

    ``records`` is expected to be the result of ``read_hop_journal`` (or an
    equivalent already shape/schema-validated read), restricted to none,
    one or more Hops of possibly more than one Run. This adds the
    cross-record consistency a Hop's own writer already enforces at write
    time (``_records_of_hop``) -- here re-checked at read time against the
    identity the *caller* independently knows from ``run.json`` -- and the
    attempt-level projection R-2 deliberately left unread.

    Raises ``HopJournalError``, fail closed rather than an empty result,
    when: no record names ``hop_id`` at all; a record naming ``hop_id``
    disagrees with ``run_id`` or ``hop_sequence``; the Hop's evidence never
    reached a completed attempt; or a completed attempt's observed count,
    command identity or projected fields disagree with the
    ``evidence_command_observed`` records actually durable for it. Of two or
    more completed attempts for the same Hop (not produced by any shipped
    engine path today, but a shape this function must still resolve rather
    than refuse -- plan section 5.4/8), the attempt with the highest ordinal
    is used.

    A Hop that never reached acceptance (an ``uncertain_dispatch`` charge)
    owns no record at all, by the writer's own O8 guarantee; such a Hop must
    not be passed here at all -- its caller already knows, from ``run.json``
    alone, that no evidence ever ran for it.
    """

    mine: list[JournalRecord] = []
    for record in records:
        data = record.data
        if data.get("hop_id") != hop_id:
            continue
        if data.get("run_id") != run_id or data.get("sequence") != hop_sequence:
            raise HopJournalError(
                f"Hop journal record for {hop_id} disagrees with the Run's own identity "
                f"(expected run_id={run_id!r}, sequence={hop_sequence!r}, "
                f"found run_id={data.get('run_id')!r}, sequence={data.get('sequence')!r})"
            )
        mine.append(record)
    if not mine:
        raise HopJournalError(f"Hop journal holds no durable record for Hop {hop_id}")
    completed = [record for record in mine if record.kind == EVIDENCE_ATTEMPT_COMPLETED]
    if not completed:
        raise HopJournalError(
            f"Hop journal holds no completed evidence attempt for Hop {hop_id}"
        )
    last = max(completed, key=_attempt_of)
    attempt = _attempt_of(last)
    observed = sorted(
        (
            record for record in mine
            if record.kind == EVIDENCE_COMMAND_OBSERVED and _attempt_of(record) == attempt
        ),
        key=_ordinal_of,
    )
    ordinals = tuple(_ordinal_of(record) for record in observed)
    if ordinals != tuple(range(1, len(observed) + 1)):
        raise HopJournalError(
            f"Hop journal evidence attempt {attempt} of {hop_id} does not durably hold a "
            f"dense 1..N command-ordinal sequence: {ordinals}"
        )
    expected = last.data.get("observed_command_count")
    if isinstance(expected, bool) or not isinstance(expected, int) or len(observed) != expected:
        raise HopJournalError(
            f"Hop journal evidence attempt {attempt} of {hop_id} reports {expected!r} "
            f"observations but {len(observed)} are durable"
        )
    projected: list[JournalEvidenceObservation] = []
    for record in observed:
        observation = record.data.get("observation")
        if not isinstance(observation, Mapping):
            raise HopJournalError(
                f"Hop journal evidence command record {record.seq} of {hop_id} lacks an "
                "observation"
            )
        try:
            projected.append(
                JournalEvidenceObservation(
                    provider=str(observation["provider"]),
                    status=str(observation["status"]),
                    summary=str(observation["summary"]),
                    untrusted_diagnostic=_untrusted_diagnostic_of(
                        observation, record=record, hop_id=hop_id,
                    ),
                )
            )
        except KeyError as error:
            raise HopJournalError(
                f"Hop journal evidence command record {record.seq} of {hop_id} lacks "
                f"observation field {error}"
            ) from error
    return tuple(projected)


def _records_of_hop(
    records: Sequence[JournalRecord], identity: HopIdentity, *, source: Path
) -> tuple[JournalRecord, ...]:
    """This Hop's records, after checking every record in the file.

    Checks all of them, not only this Hop's: a record of another Run, or of
    a later Hop than the one now writing, means this file is not the journal
    this Hop believes it is appending to, and the safe answer is to write
    nothing at all.
    """

    mine: list[JournalRecord] = []
    for record in records:
        other = _identity_of(record, source=source)
        if other.run_id != identity.run_id:
            raise HopJournalError(
                f"{source}: Hop journal holds a record of Run {other.run_id}, "
                f"not {identity.run_id}"
            )
        if other.hop_id == identity.hop_id:
            if other != identity:
                raise HopJournalError(
                    f"{source}: Hop journal record for {identity.hop_id} disagrees with this "
                    f"Hop's sequence/invocation identity"
                )
            mine.append(record)
        elif other.sequence > identity.sequence:
            raise HopJournalError(
                f"{source}: Hop journal already holds Hop {other.hop_id} (sequence "
                f"{other.sequence}), after this Hop's sequence {identity.sequence}"
            )
    return tuple(mine)


def _attempt_of(record: JournalRecord) -> int:
    value = record.data.get("attempt")
    if isinstance(value, bool) or not isinstance(value, int):
        raise HopJournalError(f"Hop journal record {record.seq} has a non-integer attempt ordinal")
    return value


def _ordinal_of(record: JournalRecord) -> int:
    value = record.data.get("ordinal")
    if isinstance(value, bool) or not isinstance(value, int):
        raise HopJournalError(f"Hop journal record {record.seq} has a non-integer command ordinal")
    return value


class HopJournalWriter:
    """The one writer of one Hop's records, bound to that Hop's identity.

    Construct it per Hop, from the Run root and the same identity the
    dispatch marker was written with; every method appends exactly one
    durable record and returns it. Each method fails closed: it raises
    ``HopJournalError`` (or the underlying ``JournalError``) and writes
    nothing rather than leave the journal disagreeing with itself, and the
    caller is expected to let that end the Hop rather than continue past an
    unrecorded fact.
    """

    def __init__(self, path: Path, *, identity: HopIdentity):
        self.path = path
        self.identity = identity
        self._journal = Journal(path, create_mode=HOP_JOURNAL_CREATE_MODE)

    # -- internals ------------------------------------------------------

    def _append(
        self,
        kind: str,
        fields: Mapping[str, Any],
        *,
        check: Callable[[tuple[JournalRecord, ...]], None],
    ) -> JournalRecord:
        data = {
            "schema_version": HOP_RECORD_SCHEMA_VERSION,
            **self.identity.as_data(),
            **fields,
        }

        def precondition(records: tuple[JournalRecord, ...]) -> JournalRecord | None:
            mine = _records_of_hop(records, self.identity, source=self.path)
            for record in mine:
                if record.kind == kind and dict(record.data) == data:
                    # The identical fact is already durable. Reporting it
                    # instead of appending a second copy is what makes a
                    # re-recorded fact idempotent rather than a journal that
                    # grows a duplicate every time a caller is re-entered --
                    # and it is checked before ``check`` so that an
                    # idempotent repeat is not refused as a conflicting
                    # second record of a once-per-Hop kind.
                    return record
            check(mine)
            return None

        try:
            return self._journal.append(kind, data, precondition=precondition)
        except OSError as error:
            # Every way this write can fail becomes one named class, so a
            # caller can fail the Hop closed on "the record is not durable"
            # without having to enumerate filesystem errors -- and so that a
            # broad ``except Exception`` elsewhere cannot mistake an
            # unwritten record for an ordinary boundary diagnostic and carry
            # on past it.
            raise HopJournalError(
                f"{self.path}: cannot write the {kind} record of "
                f"{self.identity.hop_id}: {type(error).__name__}: {error}"
            ) from error

    def _require_single(self, mine: tuple[JournalRecord, ...], kind: str) -> None:
        if not any(record.kind == kind for record in mine):
            raise HopJournalError(
                f"{self.path}: {self.identity.hop_id} has no durable {kind} record yet"
            )

    def _refuse_existing(self, mine: tuple[JournalRecord, ...], kind: str) -> None:
        if any(record.kind == kind for record in mine):
            raise HopJournalError(
                f"{self.path}: {self.identity.hop_id} already has a different {kind} record"
            )

    # -- the five records ----------------------------------------------

    def record_hop_accepted(
        self,
        *,
        base_head: str,
        phase: str,
        workflow_role: str,
        result_contract_kind: str,
        result_contract_version: int,
        canonical_result: str,
        returncode: int | None,
        timed_out: bool,
        commit_plan: CommitPlan | None,
        ignored_state: Mapping[str, Any] | None = None,
    ) -> JournalRecord:
        """Fact A (and B): the validated result, and the commit about to be made.

        ``ignored_state`` (D4, slice S5) is the bounded record that the
        Coordinator compared the Git-ignored entries inside this Hop's
        writable grants with its pre-dispatch snapshot: counts and one
        result word (`IGNORED_STATE_CHECK_PASSED` or not), never paths -- a
        refusal names its paths in ``commit_observed``'s ``anomalies``.
        Absent for a Hop with no writable repository grant, whose record is
        then exactly what it was before. A completion of this Hop
        (`plan_hop_recovery`) refuses unless the recorded check passed.

        Durable before the first mutating Git command of the Hop (J1/O3):
        ``git_facts.trusted_commit`` calls this through its
        ``before_mutation`` hook, after its own pre-staging checks have
        passed and before it stages anything, so the plan describes the
        content that is then committed. A Hop that makes no commit records
        the same fact with ``commit_plan`` null.

        ``canonical_result`` is the canonical form of the *validated*
        candidate envelope (``serialization.canonical_candidate_result``),
        so the recorded bytes are the bytes the acceptance decision was made
        on, and ``sha256`` below is by construction the identical value
        ``canonical_candidate_result_sha256`` publishes into the pre-route
        anchor and the evidence row -- one digest, not two that could
        disagree. Nothing here is a reduction: no route, outcome
        disposition or Finding state is stored.
        """

        encoded = canonical_result.encode("utf-8")
        oversized = len(encoded) > MAX_ACCEPTED_RESULT_BYTES
        accepted_result = {
            "canonical": None if oversized else canonical_result,
            "sha256": hashlib.sha256(encoded).hexdigest(),
            "byte_count": len(encoded),
            "omitted": RESULT_OMITTED_TOO_LARGE if oversized else None,
            "contract_kind": result_contract_kind,
            "contract_version": result_contract_version,
        }

        def check(mine: tuple[JournalRecord, ...]) -> None:
            self._refuse_existing(mine, HOP_ACCEPTED)
            if mine:
                raise HopJournalError(
                    f"{self.path}: {self.identity.hop_id} already has records before "
                    f"{HOP_ACCEPTED}"
                )

        return self._append(
            HOP_ACCEPTED,
            {
                "base_head": base_head,
                "phase": phase,
                "workflow_role": workflow_role,
                "accepted_result": accepted_result,
                "transport": {"returncode": returncode, "timed_out": timed_out},
                "commit_plan": None if commit_plan is None else commit_plan_to_data(commit_plan),
                **({} if ignored_state is None else {"ignored_state": dict(ignored_state)}),
            },
            check=check,
        )

    def record_commit_observed(
        self,
        *,
        base_head: str,
        end_head: str,
        actual_commits: tuple[str, ...],
        changed_paths: tuple[str, ...],
        commit_attempted: bool,
        trusted_commit_error: str | None,
        anomalies: tuple[str, ...],
    ) -> JournalRecord:
        """Fact C: which commit, if any, this Hop's acceptance produced.

        Durable before the first evidence command is spawned (J2/O4), so
        from then on the Hop's commit is identified by a recorded id rather
        than by comparing content. Every field comes from the Git
        observation the Coordinator already made through its own trusted
        path (``git_facts``); nothing here is computed specially for the
        journal, so no Git fact is invented for it.
        """

        def check(mine: tuple[JournalRecord, ...]) -> None:
            self._require_single(mine, HOP_ACCEPTED)
            self._refuse_existing(mine, COMMIT_OBSERVED)

        return self._append(
            COMMIT_OBSERVED,
            {
                "base_head": base_head,
                "end_head": end_head,
                "actual_commits": list(actual_commits),
                "changed_paths": list(changed_paths),
                "commit_attempted": commit_attempted,
                "trusted_commit_error": trusted_commit_error,
                "anomalies": list(anomalies),
            },
            check=check,
        )

    def record_evidence_attempt_started(
        self,
        *,
        attempt: int,
        head: str,
        trigger: str,
        plan: Sequence[Mapping[str, Any]],
    ) -> JournalRecord:
        """Fact D, opened: this attempt exists, on this HEAD, with this plan.

        Durable before the attempt's first spawn (O5), including for a phase
        that declares no evidence at all -- then the plan is empty and the
        completion record follows immediately, which is what makes "no
        evidence was required" distinguishable from "an attempt was
        interrupted before its first command".

        ``trigger`` decides one admission rule, and is the only reason this
        record carries it. An attempt whose predecessor has no completion
        record is *unknown* -- the process running it died, and nothing will
        ever complete that record (plan 5.7, I8). R-3 must still be able to
        open a new attempt over it, so a ``resume`` trigger is admitted
        there; an ``initial`` one is not, because no in-process path may
        start a second attempt over its own open one. What proves the dead
        attempt's commands are actually gone is not, and cannot be, this
        write-time check: it is the caller's P3 liveness proof plus the
        checkout's ownership lock (``slice4.complete_accepted_hop``).
        """

        def check(mine: tuple[JournalRecord, ...]) -> None:
            self._require_single(mine, COMMIT_OBSERVED)
            started = [record for record in mine if record.kind == EVIDENCE_ATTEMPT_STARTED]
            completed = [record for record in mine if record.kind == EVIDENCE_ATTEMPT_COMPLETED]
            if attempt != len(started) + 1:
                raise HopJournalError(
                    f"{self.path}: evidence attempt {attempt} is not the next attempt "
                    f"({len(started) + 1}) of {self.identity.hop_id}"
                )
            if len(completed) != len(started) and trigger != EVIDENCE_TRIGGER_RESUME:
                raise HopJournalError(
                    f"{self.path}: evidence attempt {len(started)} of "
                    f"{self.identity.hop_id} is not completed"
                )

        return self._append(
            EVIDENCE_ATTEMPT_STARTED,
            {
                "attempt": attempt,
                "head": head,
                "trigger": trigger,
                "plan": [dict(item) for item in plan],
            },
            check=check,
        )

    def record_evidence_command_observed(
        self,
        *,
        attempt: int,
        ordinal: int,
        observation: Observation,
        boundary_error: str | None,
    ) -> JournalRecord:
        """Fact D, per command: one Observation, before the next spawn.

        The Observation is stored exactly as the already-published bounded
        projection renders it (``persistence.observation_to_data``), so this
        file holds no stream body beyond the bounded untrusted tail that
        projection already carries, and no second rendering of an
        Observation can drift from the one the evidence document and the
        checkpoint use (J7). ``boundary_error`` is the Coordinator's own
        validation of the runner's return (``evidence.observation_error``),
        not a verdict about the evidence.
        """

        # Imported here, not at module import time, so the generic journal
        # above keeps its small import surface for ``frontdoor.journal``'s
        # callers -- the same reason ``frontdoor.journal.canonical_checkout``
        # imports ``git_facts`` inside the function.
        from .persistence import observation_to_data

        def check(mine: tuple[JournalRecord, ...]) -> None:
            started = [
                record for record in mine
                if record.kind == EVIDENCE_ATTEMPT_STARTED and _attempt_of(record) == attempt
            ]
            if not started:
                raise HopJournalError(
                    f"{self.path}: no durable start record for evidence attempt {attempt} "
                    f"of {self.identity.hop_id}"
                )
            if any(
                record.kind == EVIDENCE_ATTEMPT_COMPLETED and _attempt_of(record) == attempt
                for record in mine
            ):
                raise HopJournalError(
                    f"{self.path}: evidence attempt {attempt} of {self.identity.hop_id} "
                    f"is already completed"
                )
            observed = [
                record for record in mine
                if record.kind == EVIDENCE_COMMAND_OBSERVED and _attempt_of(record) == attempt
            ]
            if ordinal != len(observed) + 1:
                raise HopJournalError(
                    f"{self.path}: evidence command ordinal {ordinal} is not the next one "
                    f"({len(observed) + 1}) of attempt {attempt}"
                )

        return self._append(
            EVIDENCE_COMMAND_OBSERVED,
            {
                "attempt": attempt,
                "ordinal": ordinal,
                "command_name": observation.command_name,
                "observation": observation_to_data(observation),
                "boundary_error": boundary_error,
            },
            check=check,
        )

    def record_evidence_attempt_completed(
        self,
        *,
        attempt: int,
        planned_command_count: int,
        observed_command_count: int,
    ) -> JournalRecord:
        """Fact D, closed: the attempt's sequence ended.

        Carries counts, not a verdict: whether the evidence passed, failed
        or was inconclusive stays derived from the Observations themselves
        (``evidence.evidence_verdict``), so this file can never hold a
        verdict that disagrees with the Observations beside it.
        ``observed_command_count`` is checked against the Observations
        actually durable here, so a completion record that disagrees with
        them is refused instead of written.
        """

        def check(mine: tuple[JournalRecord, ...]) -> None:
            if not any(
                record.kind == EVIDENCE_ATTEMPT_STARTED and _attempt_of(record) == attempt
                for record in mine
            ):
                raise HopJournalError(
                    f"{self.path}: no durable start record for evidence attempt {attempt} "
                    f"of {self.identity.hop_id}"
                )
            if any(
                record.kind == EVIDENCE_ATTEMPT_COMPLETED and _attempt_of(record) == attempt
                for record in mine
            ):
                raise HopJournalError(
                    f"{self.path}: evidence attempt {attempt} of {self.identity.hop_id} "
                    f"is already completed"
                )
            durable = sum(
                1 for record in mine
                if record.kind == EVIDENCE_COMMAND_OBSERVED and _attempt_of(record) == attempt
            )
            if durable != observed_command_count:
                raise HopJournalError(
                    f"{self.path}: evidence attempt {attempt} of {self.identity.hop_id} "
                    f"reports {observed_command_count} observations but {durable} are durable"
                )

        return self._append(
            EVIDENCE_ATTEMPT_COMPLETED,
            {
                "attempt": attempt,
                "planned_command_count": planned_command_count,
                "observed_command_count": observed_command_count,
            },
            check=check,
        )


# --------------------------------------------------------------------------
# R-3, WI-WFC-EVIDENCE-RECOVERY-R3-001: the pure recovery planner.
#
# One function of the persisted Run, the dispatch marker, this Hop's durable
# records, one live Git observation and the profile, returning exactly one
# plan from a closed set (plan 5.7). Being pure, it can be tested over every
# prefix of the record sequence, over every Git state and over every Run
# shape, which is what makes "every doubt is a named refusal that mutates
# nothing" checkable rather than asserted.
#
# It decides; it never acts. No byte is written, no Git command is run and no
# evidence is repeated here. The boundary that acts on a plan
# (``slice4.complete_accepted_hop``) re-observes every live fact first.
#
# Two decisions of the checkpoint are implemented here as stated. Both were
# provisional Level-1 readings and are now ratified by the maintainer
# (2026-12-04, see ``docs/warm_storage/post-beta-planning/evidence-recovery-v2/
# decisions.adoc``):
#
# * **K4, no adoption.** Recovery acts only on a Git state that a record
#   names: ``commit_observed`` naming the end HEAD, or ``hop_accepted`` with
#   a null commit plan. The two windows in which a commit was prepared, or
#   even landed, without a record naming its outcome (G1 to G3 of the
#   checkpoint) end in a refusal and salvage. No adoption code exists, so no
#   adoption risk does.
# * **K6, documented restart safety.** A new attempt re-runs the phase's
#   whole declared sequence, with the argv digests and timeouts the
#   Commission admitted, on the HEAD a record names. An evidence command
#   need not be side-effect free, idempotent or deterministic; it must be
#   restart safe -- a re-run after interruption is permitted, and the
#   result it returns is attributable to the checked candidate. That
#   contract is its author's to meet; nothing here can detect a command
#   that does not, and no Commission field declares it (D20 unchanged).
# --------------------------------------------------------------------------

#: The closed plan set of plan 5.7. ``charge_uncertain`` and ``none`` are
#: "not this class's business": they name the paths that already exist and
#: must stay byte-identical, so a caller treats them as *out of scope* rather
#: than as an instruction.
PLAN_NONE = "none"
PLAN_FINISH_REDUCED = "finish_reduced"
PLAN_CHARGE_UNCERTAIN = "charge_uncertain"
PLAN_COMPLETE_ACCEPTED = "complete_accepted"
PLAN_REFUSE = "refuse"

HOP_RECOVERY_PLANS = (
    PLAN_NONE,
    PLAN_FINISH_REDUCED,
    PLAN_CHARGE_UNCERTAIN,
    PLAN_COMPLETE_ACCEPTED,
    PLAN_REFUSE,
)

#: Why one evidence attempt was started: the Hop's own first attempt, or an
#: explicitly resumed one. Recorded, never decided from: the attempt
#: allowance is counted from the records themselves (I12).
#:
#: (The misplaced comment that used to stand here described the Git lock file
#: names, which live with their own constant in ``git_facts``;
#: WI-WFC-EVIDENCE-RECOVERY-FIXES-002, feature review N9.)
EVIDENCE_TRIGGER_INITIAL = "initial"
EVIDENCE_TRIGGER_RESUME = "resume"


@dataclass(frozen=True)
class LiveGitState:
    """The live Git facts the planner compares against the records.

    Supplied by the boundary from its own trusted, read-only observation
    (``git_facts.observe_repository``/``observe_hop``/``git_lock_files``)
    immediately before the plan is acted on, never reconstructed from any
    record. ``clean`` folds in resolved submodules, exactly as every other
    pre-mutation cleanliness check in this product does.
    """

    head: str
    clean: bool
    commits_since_base: tuple[str, ...]
    lock_files: tuple[str, ...] = ()
    #: Whatever the boundary's own ``observe_hop`` classified about the range
    #: from the marker's base HEAD to live HEAD -- an unresolved base anchor,
    #: rewritten ancestry, a forbidden merge, a dirty or untracked worktree.
    #: Any of them makes every other Git fact here untrustworthy for a
    #: mutating decision, so the planner refuses on any.
    anomalies: tuple[str, ...] = ()


@dataclass(frozen=True)
class JournalAttempt:
    """One evidence attempt as the journal durably holds it."""

    attempt: int
    head: str
    trigger: str
    plan: tuple[Mapping[str, Any], ...]
    completed: bool
    planned_command_count: int
    observed_statuses: tuple[str, ...]
    integrity_error: bool

    @property
    def outcome(self) -> str | None:
        """The attempt's verdict, or ``None`` while it is *unknown*.

        An attempt without its completion record is neither a pass nor a
        fail (plan 5.7, I8): the process that was running it died, and what
        it would have observed next is not knowable from what it wrote.
        """

        if not self.completed:
            return None
        from .evidence import evidence_outcome

        return evidence_outcome(
            self.observed_statuses,
            integrity_error=self.integrity_error,
            planned_command_count=self.planned_command_count,
        ).value


@dataclass(frozen=True)
class HopJournalFacts:
    """Everything one Hop's records establish, shape-checked, nothing more."""

    identity: HopIdentity
    base_head: str
    phase: str
    workflow_role: str
    result_contract_kind: str
    result_contract_version: int
    accepted_result_canonical: str | None
    accepted_result_sha256: str
    accepted_result_omitted: str | None
    returncode: int | None
    timed_out: bool
    commit_plan: Mapping[str, Any] | None
    commit_observed: Mapping[str, Any] | None
    attempts: tuple[JournalAttempt, ...]
    #: ``hop_accepted``'s D4 record, absent for a Hop without a writable
    #: repository grant (and for every journal written before S5).
    ignored_state: Mapping[str, Any] | None = None

    @property
    def attempts_started(self) -> int:
        return len(self.attempts)

    @property
    def last_attempt(self) -> JournalAttempt | None:
        return self.attempts[-1] if self.attempts else None


def hop_records(records: Sequence[JournalRecord], *, hop_id: str) -> tuple[JournalRecord, ...]:
    """Every record naming ``hop_id``, in durable order. Reads nothing else."""

    return tuple(record for record in records if record.data.get("hop_id") == hop_id)


def hop_journal_facts(
    records: Sequence[JournalRecord], *, identity: HopIdentity
) -> HopJournalFacts | None:
    """Project one Hop's records, or ``None`` when it owns no record at all.

    Raises ``HopJournalError`` -- fail closed, never a partial answer -- when
    a record names this Hop but the set is not one coherent Hop: a mismatched
    identity, more than one once-per-Hop record, a missing ``hop_accepted``
    under later records, an accepted result whose bytes do not match the
    digest recorded with them, or an attempt whose command ordinals are not a
    dense ``1..N``.
    """

    mine = hop_records(records, hop_id=identity.hop_id)
    if not mine:
        return None
    for record in mine:
        other = HopIdentity(
            run_id=str(record.data.get("run_id")),
            hop_id=str(record.data.get("hop_id")),
            sequence=record.data.get("sequence"),
            invocation_id=str(record.data.get("invocation_id")),
        )
        if other != identity:
            raise HopJournalError(
                f"Hop journal record {record.seq} does not carry Hop {identity.hop_id}'s "
                "own run/sequence/invocation identity"
            )
    accepted = [record for record in mine if record.kind == HOP_ACCEPTED]
    if len(accepted) != 1:
        raise HopJournalError(
            f"Hop {identity.hop_id} has {len(accepted)} durable {HOP_ACCEPTED} records, not one"
        )
    observed = [record for record in mine if record.kind == COMMIT_OBSERVED]
    if len(observed) > 1:
        raise HopJournalError(
            f"Hop {identity.hop_id} has more than one durable {COMMIT_OBSERVED} record"
        )
    accepted_data = accepted[0].data
    result = accepted_data.get("accepted_result")
    if not isinstance(result, Mapping):
        raise HopJournalError(f"Hop {identity.hop_id}'s {HOP_ACCEPTED} record lacks its result")
    canonical = result.get("canonical")
    digest = str(result.get("sha256"))
    if canonical is not None and hashlib.sha256(str(canonical).encode("utf-8")).hexdigest() != digest:
        raise HopJournalError(
            f"Hop {identity.hop_id}'s recorded accepted result does not match its own digest"
        )
    transport = accepted_data.get("transport")
    if not isinstance(transport, Mapping):
        raise HopJournalError(f"Hop {identity.hop_id}'s {HOP_ACCEPTED} record lacks transport facts")
    attempts: list[JournalAttempt] = []
    for started in sorted(
        (record for record in mine if record.kind == EVIDENCE_ATTEMPT_STARTED), key=_attempt_of
    ):
        ordinal = _attempt_of(started)
        if ordinal != len(attempts) + 1:
            raise HopJournalError(
                f"Hop {identity.hop_id}'s evidence attempts are not a dense 1..N sequence"
            )
        commands = sorted(
            (
                record for record in mine
                if record.kind == EVIDENCE_COMMAND_OBSERVED and _attempt_of(record) == ordinal
            ),
            key=_ordinal_of,
        )
        if tuple(_ordinal_of(record) for record in commands) != tuple(
            range(1, len(commands) + 1)
        ):
            raise HopJournalError(
                f"Hop {identity.hop_id}'s evidence attempt {ordinal} does not durably hold a "
                "dense 1..N command-ordinal sequence"
            )
        completions = [
            record for record in mine
            if record.kind == EVIDENCE_ATTEMPT_COMPLETED and _attempt_of(record) == ordinal
        ]
        if len(completions) > 1:
            raise HopJournalError(
                f"Hop {identity.hop_id}'s evidence attempt {ordinal} is completed more than once"
            )
        statuses: list[str] = []
        integrity_error = False
        for record in commands:
            observation = record.data.get("observation")
            if not isinstance(observation, Mapping) or "status" not in observation:
                raise HopJournalError(
                    f"Hop journal evidence command record {record.seq} of {identity.hop_id} "
                    "lacks an observation status"
                )
            statuses.append(str(observation["status"]))
            if record.data.get("boundary_error") is not None:
                integrity_error = True
        planned = started.data.get("plan")
        if not isinstance(planned, Sequence) or isinstance(planned, (str, bytes)):
            raise HopJournalError(
                f"Hop {identity.hop_id}'s evidence attempt {ordinal} lacks its command plan"
            )
        planned_count = len(planned)
        if completions:
            recorded_planned = completions[0].data.get("planned_command_count")
            recorded_observed = completions[0].data.get("observed_command_count")
            if recorded_planned != planned_count or recorded_observed != len(commands):
                raise HopJournalError(
                    f"Hop {identity.hop_id}'s evidence attempt {ordinal} completion record "
                    "disagrees with the durable plan and observations"
                )
        attempts.append(
            JournalAttempt(
                attempt=ordinal,
                head=str(started.data.get("head")),
                trigger=str(started.data.get("trigger")),
                plan=tuple(dict(item) for item in planned),
                completed=bool(completions),
                planned_command_count=planned_count,
                observed_statuses=tuple(statuses),
                integrity_error=integrity_error,
            )
        )
    return HopJournalFacts(
        identity=identity,
        base_head=str(accepted_data.get("base_head")),
        phase=str(accepted_data.get("phase")),
        workflow_role=str(accepted_data.get("workflow_role")),
        result_contract_kind=str(result.get("contract_kind")),
        result_contract_version=result.get("contract_version"),
        accepted_result_canonical=None if canonical is None else str(canonical),
        accepted_result_sha256=digest,
        accepted_result_omitted=(
            None if result.get("omitted") is None else str(result.get("omitted"))
        ),
        returncode=transport.get("returncode"),
        timed_out=bool(transport.get("timed_out")),
        commit_plan=(
            None if accepted_data.get("commit_plan") is None
            else dict(accepted_data["commit_plan"])
        ),
        commit_observed=None if not observed else dict(observed[0].data),
        attempts=tuple(attempts),
        ignored_state=(
            None if not isinstance(accepted_data.get("ignored_state"), Mapping)
            else dict(accepted_data["ignored_state"])
        ),
    )


@dataclass(frozen=True)
class HopRecoveryPlan:
    """One plan from the closed set, with everything a caller needs to act.

    ``reason`` is set for, and only for, ``refuse``; ``proven`` for, and only
    for, ``complete_accepted`` -- the one statement the preview prints and
    the recovery intent records, so the human reads the same sentence the
    journal will keep.
    """

    plan: str
    reason: str | None = None
    proven: str | None = None
    hop_id: str | None = None
    facts: HopJournalFacts | None = None
    completing_head: str | None = None
    reusable_attempt: int | None = None
    reusable_outcome: str | None = None
    next_attempt: int | None = None
    attempts_started: int = 0
    attempt_cap: int = 0

    @property
    def in_scope(self) -> bool:
        """Whether R-3's own class was in play at all.

        ``none``, ``charge_uncertain`` and ``finish_reduced`` all name
        pre-existing paths (the last one is W6/W7, whose marker retirement
        for a dead engine is R-4's subject and not this slice's), so a caller
        must fall through to its own unchanged behaviour for them rather than
        report a refusal for a class that never applied.
        """

        return self.plan in {PLAN_COMPLETE_ACCEPTED, PLAN_REFUSE}


def _refuse(reason: str, **fields: Any) -> HopRecoveryPlan:
    return HopRecoveryPlan(plan=PLAN_REFUSE, reason=reason, **fields)


def plan_hop_recovery(
    run: Run,
    marker: DispatchMarker | None,
    records: Sequence[JournalRecord] | None,
    live: LiveGitState | None,
    profile: WorkflowProfile,
    *,
    journal_error: str | None = None,
    marker_error: str | None = None,
    attempt_cap: int = COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP,
) -> HopRecoveryPlan:
    """Return the one admitted plan for this Run, marker, journal and Git state.

    ``records`` is the already framing-validated read of the Run's Hop
    journal and ``journal_error`` the reason it could not be read;
    ``marker_error`` the reason the dispatch marker could not be read; and
    ``live`` is ``None`` when Git could not be observed. Every unknown is a
    refusal, not an assumption -- but only once this class is in scope at
    all, so a corrupt journal can never hijack another recovery class's Run.
    An unreadable *marker* is in scope only for a Run this class already
    owns (one the Coordinator left pending); anywhere else it keeps the
    pre-existing handling of a checkout whose marker cannot be read.
    """

    pending = (
        run.status is RunStatus.RECONCILE_REQUIRED
        and run.reconcile_reason == HOP_COMPLETION_RECONCILE_REASON
    )
    charged = {hop.hop_id: hop for hop in run.hops}

    # ---- scope ---------------------------------------------------------
    if not pending:
        if marker is None:
            return HopRecoveryPlan(plan=PLAN_NONE)
        hop = charged.get(marker.hop_id)
        if hop is not None:
            if (
                hop.role == UNCERTAIN_DISPATCH_ROLE
                or hop.outcome == UNCERTAIN_DISPATCH_OUTCOME
                or hop.attribution != AGENT_ATTRIBUTION
            ):
                # I4, and before the reduced test below: the Coordinator's
                # own uncertain charge carries a Hop-level stop reason of its
                # own, so testing "reduced" first would misname it. An
                # uncertain charge is never converted, whatever the journal
                # holds for that Hop id.
                return HopRecoveryPlan(plan=PLAN_CHARGE_UNCERTAIN, hop_id=hop.hop_id)
            if hop.applied_route is not None or hop.stop_reason is not None:
                # W6/W7: the Hop is reduced and only its marker, projections
                # and evidence row are outstanding. Naming it is this
                # planner's job; retiring it for a *dead* engine is R-4's,
                # and no caller here acts on this plan.
                return HopRecoveryPlan(
                    plan=PLAN_FINISH_REDUCED, hop_id=hop.hop_id,
                    proven=f"Hop {hop.hop_id} is already reduced in run.json",
                )
        if not hop_completion_admitted(run, profile):
            # D17: a program that does not declare the pending disposition
            # keeps today's handling of every one of these shapes.
            return HopRecoveryPlan(plan=PLAN_CHARGE_UNCERTAIN, hop_id=marker.hop_id)
        if journal_error is None and not hop_records(records or (), hop_id=marker.hop_id):
            # No record names this Hop at all: the invocation never reached
            # acceptance (O8), which is today's uncertain charge unchanged.
            return HopRecoveryPlan(plan=PLAN_CHARGE_UNCERTAIN, hop_id=marker.hop_id)

    # ---- in scope: every exit below is a refusal or the one plan --------
    if marker_error is not None:
        return _refuse(marker_error)
    if journal_error is not None:
        return _refuse(f"the Hop journal could not be read: {journal_error}")
    if marker is None:
        return _refuse("the pending Hop has no dispatch marker")
    if live is None:
        return _refuse("live Git state could not be observed")
    if marker.run_id != run.run_id:
        return _refuse(
            f"the dispatch marker belongs to Run {marker.run_id}, not {run.run_id}"
        )
    if not hop_completion_admitted(run, profile):
        return _refuse(
            f"phase {run.phase} does not declare the pending-Hop disposition for a "
            "schema-2 Run and profile"
        )
    if live.lock_files:
        return _refuse("a Git lock file is present: " + ", ".join(live.lock_files))
    if not live.clean:
        return _refuse("the worktree is not clean with resolved submodules")
    if live.anomalies:
        return _refuse("live Git state is anomalous: " + "; ".join(live.anomalies))

    try:
        facts = hop_journal_facts(
            records or (),
            identity=HopIdentity(
                run_id=marker.run_id,
                hop_id=marker.hop_id,
                sequence=marker.sequence,
                invocation_id=marker.invocation_id,
            ),
        )
    except HopJournalError as error:
        return _refuse(f"the Hop journal is inconsistent: {error}")
    if facts is None:
        return _refuse(
            f"the Hop journal holds no durable record of the marker's Hop {marker.hop_id}"
        )
    if facts.accepted_result_canonical is None:
        return _refuse(
            "the recorded accepted result's bytes are not available: "
            f"{facts.accepted_result_omitted or 'absent'}"
        )
    if facts.base_head != marker.base_head:
        return _refuse(
            f"the recorded base HEAD {facts.base_head} is not the marker's "
            f"{marker.base_head}"
        )
    if facts.phase != run.phase:
        return _refuse(
            f"the recorded phase {facts.phase} is not the Run's current phase {run.phase}"
        )
    if (
        facts.ignored_state is not None
        and facts.ignored_state.get("result") != IGNORED_STATE_CHECK_PASSED
    ):
        # D4 (slice S5): this Hop's agent wrote, or may have written,
        # Git-ignored state inside its writable grants. Completing it would
        # run trusted evidence over that state, which is exactly what the
        # refusal by name exists to prevent.
        return _refuse(
            "the Hop's check of Git-ignored state inside its writable grants did not pass "
            f"({facts.ignored_state.get('result')}); trusted evidence is never run for it"
        )

    hop_id = marker.hop_id
    hop = charged.get(hop_id)

    # ---- the Run-side shape -------------------------------------------
    if pending:
        charged_hop_id, refusal = diagnose_hop_completion_recovery_eligibility(run)
        if charged_hop_id is None:
            return _refuse(refusal or "the pending Run shape is not recognized")
        if charged_hop_id != hop_id:
            return _refuse(
                f"the pending Hop {charged_hop_id} is not the marker's Hop {hop_id}"
            )
        if hop is None or hop.sequence != marker.sequence or hop.base_head != marker.base_head:
            return _refuse(
                f"the charged Hop {hop_id} does not correlate with its dispatch marker"
            )
    else:
        if hop is not None:
            return _refuse(
                f"Hop {hop_id} is already charged but the Run does not record it as pending"
            )
        if run.status is not RunStatus.READY:
            return _refuse(
                "the accepted invocation is not charged and the Run is not at a "
                f"dispatch boundary: {run.status.value}"
            )
        if run.current_head != marker.base_head:
            return _refuse(
                f"the Run's recorded HEAD {run.current_head} is not the marker's base "
                f"{marker.base_head}"
            )
        if run.hop_used != marker.sequence - 1:
            return _refuse(
                f"the Run has {run.hop_used} charged Hops, not the {marker.sequence - 1} "
                "the marker's own sequence requires"
            )
        if run.hop_used >= run.hop_limit:
            return _refuse("no Hop budget remains to charge the accepted invocation")

    # ---- the commit (K4: only a state a record names) -------------------
    if facts.commit_observed is not None:
        recorded_head = str(facts.commit_observed.get("end_head"))
        recorded_commits = tuple(facts.commit_observed.get("actual_commits") or ())
        if live.head != recorded_head:
            return _refuse(
                f"live HEAD {live.head} is not the recorded end HEAD {recorded_head}; "
                "the Hop's observations and any external effect are bound to that commit"
            )
        if live.commits_since_base != recorded_commits:
            return _refuse(
                "the commits above the marker's base HEAD are not the recorded ones: "
                f"{', '.join(live.commits_since_base) or 'none'}"
            )
        completing_head = recorded_head
    elif facts.commit_plan is None:
        if live.head != marker.base_head or live.commits_since_base:
            return _refuse(
                f"no commit was owed, but live HEAD {live.head} is not the marker's base "
                f"HEAD {marker.base_head}"
            )
        completing_head = marker.base_head
    else:
        # K4, ratified: the prepared-but-unrecorded windows (G1 to G3 of
        # the checkpoint) end here, whatever Git now looks like. Completing
        # or adopting such a commit is specified but deliberately not
        # implemented, so no state no record names is ever acted on.
        return _refuse(
            "a commit was prepared but no commit_observed record names its outcome; "
            "recovery acts only on a Git state a record names (K4)"
        )
    if pending and hop is not None and hop.end_head != completing_head:
        return _refuse(
            f"the charged Hop ended at {hop.end_head}, not at the completing HEAD "
            f"{completing_head}"
        )

    # ---- the evidence (I8, I12) ----------------------------------------
    reusable_attempt: int | None = None
    reusable_outcome: str | None = None
    next_attempt: int | None = None
    allowance_spent = facts.attempts_started >= attempt_cap
    last = facts.last_attempt
    on_completing_head = last is not None and last.head == completing_head
    if last is not None and last.outcome == "integrity_error":
        return _refuse(
            f"evidence attempt {last.attempt} recorded an integrity error; the "
            "Coordinator's own evidence machinery contradicted itself and this class "
            "never resumes that"
        )
    if last is not None and last.outcome in {"passed", "failed", "not_required"}:
        if not on_completing_head:
            return _refuse(
                f"the one conclusive evidence attempt was recorded on HEAD {last.head}, "
                f"not on the completing HEAD {completing_head}"
            )
        # I8: a conclusive attempt is a durable fact; nothing runs again.
        reusable_attempt = last.attempt
        reusable_outcome = last.outcome
    elif allowance_spent:
        # I12: the allowance is counted from durable records, so this is the
        # state a crash between the last attempt's completion and the
        # reduction leaves. The plan's own rule applies -- "when the cap is
        # reached the Hop is reduced with ``required_evidence_error``, which
        # is today's terminal stop" -- so the recorded inconclusive attempt
        # is used to reduce it there. Refusing instead would leave the Hop
        # pending with no path left to finish it, which is a dead end, not
        # fail-closed. Nothing is repeated: no command runs and no further
        # attempt is opened.
        if last is None or not last.completed or not on_completing_head:
            return _refuse(
                f"the evidence attempt allowance of {attempt_cap} is spent "
                f"({facts.attempts_started} attempts are durably recorded) and no "
                "completed attempt on the completing HEAD remains to reduce from"
            )
        reusable_attempt = last.attempt
        reusable_outcome = last.outcome
    else:
        # An attempt without its completion record is *unknown* -- neither a
        # pass nor a fail -- and a completed inconclusive one did not answer:
        # either way the whole sequence runs again as one new attempt.
        next_attempt = facts.attempts_started + 1

    if reusable_attempt is not None and reusable_outcome == "inconclusive":
        proven = (
            f"accepted Hop {hop_id} with a verifying journaled result, its recorded "
            f"commit state at {completing_head}, and a spent attempt allowance "
            f"({facts.attempts_started} of {attempt_cap}): the recorded inconclusive "
            f"attempt {reusable_attempt} reduces to the unchanged mechanical stop"
        )
    elif reusable_attempt is not None:
        proven = (
            f"accepted Hop {hop_id} with a verifying journaled result, its recorded "
            f"commit state at {completing_head}, and a complete {reusable_outcome} "
            f"evidence attempt {reusable_attempt} on that same HEAD"
        )
    else:
        proven = (
            f"accepted Hop {hop_id} with a verifying journaled result and its recorded "
            f"commit state at {completing_head}; evidence attempt {next_attempt} of "
            f"{attempt_cap} would be run again on that HEAD"
        )
    return HopRecoveryPlan(
        plan=PLAN_COMPLETE_ACCEPTED,
        proven=proven,
        hop_id=hop_id,
        facts=facts,
        completing_head=completing_head,
        reusable_attempt=reusable_attempt,
        reusable_outcome=reusable_outcome,
        next_attempt=next_attempt,
        attempts_started=facts.attempts_started,
        attempt_cap=attempt_cap,
    )


def commit_plan_to_data(plan: CommitPlan) -> dict[str, Any]:
    """Project one commit plan as closed JSON data.

    Four fields, and the only thing any code decides from is the record's
    *presence*: a Hop with a plan but no ``commit_observed`` record is
    refused, never adopted (K4). ``subject``, ``message`` and ``paths`` name
    what was about to be committed, for the human who then salvages it;
    ``subject`` and ``message`` are the Coordinator-composed subject line and
    complete message (FTR-WFC-STRUCTURED-COMMIT-MESSAGES). A plan written
    before ``message`` existed has only the other three fields and is read
    and decided the same way, because nothing parses the plan.

    Schema rule for the reader (N4,
    WI-WFC-EVIDENCE-RECOVERY-FIXES-002): ``commit_plan`` is projected as an
    opaque mapping (``HopJournalFacts.commit_plan``) and never parsed, so a
    journal written in the earlier format -- whose ``paths`` were objects
    carrying a per-path state, mode, SHA-256 and byte count -- is read
    without error and decides exactly the same thing. The record kinds and
    ``HOP_RECORD_SCHEMA_VERSION`` are unchanged, because the set of records,
    their identity fields and every field a reader interprets are
    unchanged.
    """

    return {
        "subject": plan.subject,
        "base_head": plan.base_head,
        "paths": list(plan.paths),
        "message": plan.message,
    }


__all__ = [
    "COMMIT_OBSERVED",
    "EVIDENCE_TRIGGER_INITIAL",
    "EVIDENCE_TRIGGER_RESUME",
    "HOP_RECOVERY_PLANS",
    "IGNORED_STATE_CHECK_PASSED",
    "PLAN_CHARGE_UNCERTAIN",
    "PLAN_COMPLETE_ACCEPTED",
    "PLAN_FINISH_REDUCED",
    "PLAN_NONE",
    "PLAN_REFUSE",
    "HopJournalFacts",
    "HopRecoveryPlan",
    "JournalAttempt",
    "LiveGitState",
    "hop_journal_facts",
    "hop_records",
    "plan_hop_recovery",
    "DEFAULT_JOURNAL_MODE",
    "HOP_JOURNAL_CREATE_MODE",
    "EVIDENCE_ATTEMPT_COMPLETED",
    "EVIDENCE_ATTEMPT_STARTED",
    "EVIDENCE_COMMAND_OBSERVED",
    "HOP_ACCEPTED",
    "HOP_JOURNAL_FILENAME",
    "HOP_RECORD_KINDS",
    "HOP_RECORD_SCHEMA_VERSION",
    "MAX_ACCEPTED_RESULT_BYTES",
    "RESULT_OMITTED_TOO_LARGE",
    "HopIdentity",
    "HopJournalError",
    "HopJournalWriter",
    "Journal",
    "JournalCorruptionError",
    "JournalError",
    "JournalEvidenceObservation",
    "JournalRecord",
    "JournalUntrustedDiagnostic",
    "commit_plan_to_data",
    "hop_journal_path",
    "last_completed_evidence_observations",
    "read_hop_journal",
]
