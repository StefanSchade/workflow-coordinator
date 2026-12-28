"""WI-WFC-EVIDENCE-RECOVERY-R2-001: the Hop journal's write side.

Three layers, each proving a different kind of claim:

* *The record contract* (``HopJournalRecordTests`` onward, pure and fast):
  what one record contains, which orders are admitted, which are refused
  with nothing written, and that an identical re-record stays one record.
  The framing underneath is the already-hardened one, so this file does not
  re-prove short writes, torn tails or locking (``test_evidence_journal_
  durability.py`` owns those); it proves that the Hop journal *inherits*
  them -- a corrupt record refuses the whole file, a torn tail is repaired
  before the next record, and a record is durable (``fsync``) before the
  call that wrote it returns.
* *The engine Hop* (``run_real_one_hop``, the one entry point every Run
  passes through, driven exactly as ``test_evidence_recovery_
  characterization_s1.py`` drives it with a tiny fake provider executable):
  which records a real Hop actually produces, in which order, with the real
  commit and the real Observations, and that nothing else about the Hop
  changed.
* *Interruption at each boundary*: an in-process ``BaseException`` (which
  ``slice4``'s ``except Exception`` deliberately does not catch) raised
  before acceptance, between the write-ahead record and the commit, during
  the first evidence command and between two commands, plus one real,
  separately launched engine process actually ``SIGKILL``ed while an
  evidence command blocks.

What is *not* claimed here, stated rather than implied:

* No power-loss behaviour is tested. Every test below kills a process or
  raises; the bytes already written were ``fsync``ed, so only process-death
  recovery is at issue. Whether an ``fsync`` survives a power cut is a
  platform property this suite cannot observe, and Git's own default
  ``core.fsync`` does not cover loose objects or refs, so a power cut can
  still leave a ``commit_observed`` record naming a commit the repository
  lost -- an inconsistency a *consumer* must refuse. That refusal is R-3's,
  and ``test_hop_completion_planner.py`` owns it; no test here depends on
  it.
* Nothing here reads the journal to make a decision. This file proves the
  *write* side: which records a Hop makes durable, in which order, and
  which are refused with nothing written. The product's two readers --
  ``last_completed_evidence_observations`` for a repair Hop's
  restart-stable context and ``plan_hop_recovery`` for bounded
  Hop-completion recovery -- and the recovery, attempt reuse and repeated
  evidence built on them are proven by ``test_s3_restart_context.py`` and
  the ``test_hop_completion_*`` modules.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from workflow_coordinator.adapter import AgentExecutionOutcome
from workflow_coordinator.evidence import PRODUCTION_EVIDENCE_RUNNER, prepare_evidence_commands
from workflow_coordinator.frontdoor import archive
from workflow_coordinator.git_facts import (
    commit_plan_for_intent,
    compose_hop_commit_message,
    trusted_commit,
)
from workflow_coordinator import hop_journal
from workflow_coordinator.hop_journal import (
    COMMIT_OBSERVED,
    EVIDENCE_ATTEMPT_COMPLETED,
    EVIDENCE_ATTEMPT_STARTED,
    EVIDENCE_COMMAND_OBSERVED,
    HOP_ACCEPTED,
    HOP_RECORD_KINDS,
    HOP_RECORD_SCHEMA_VERSION,
    MAX_ACCEPTED_RESULT_BYTES,
    RESULT_OMITTED_TOO_LARGE,
    HopIdentity,
    HopJournalError,
    HopJournalWriter,
    Journal,
    JournalCorruptionError,
    JournalEvidenceObservation,
    JournalUntrustedDiagnostic,
    hop_journal_facts,
    hop_journal_path,
    last_completed_evidence_observations,
    read_hop_journal,
)
from workflow_coordinator.model import (
    CommitIntent, CommitPlan, EvidenceCommand, UntrustedDiagnosticCapture,
)
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.serialization import (
    canonical_candidate_result,
    canonical_candidate_result_sha256,
    load_run,
    run_to_json,
)
from workflow_coordinator.slice4 import register_checkout, run_real_one_hop
from workflow_coordinator.vertical import run_one_hop
from tests.support import phase, prepared_evidence, profile, route, run_for, simulated_observation

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"

IDENTITY = HopIdentity(run_id="RUN-1", hop_id="H001", sequence=1, invocation_id="INV-1")
BASE_HEAD = "a" * 40

_RESULT_ENVELOPE = {
    "schema_version": 1,
    "run_id": "RUN-1",
    "hop_id": "H001",
    "invocation_id": "INV-1",
    "result": {
        "schema_version": 1, "status": "completed", "requested_route": "done",
        "scope_changed": False, "requires_human": False, "escalation": None,
        "findings": [], "claimed_commits": [], "commit_intent": None,
        "evidence_refs": [], "summary": "done",
    },
}
CANONICAL_RESULT = canonical_candidate_result(json.dumps(_RESULT_ENVELOPE))


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


def writer(root: Path, identity: HopIdentity = IDENTITY) -> HopJournalWriter:
    return HopJournalWriter(hop_journal_path(root), identity=identity)


def accept(
    hop_writer: HopJournalWriter,
    *,
    commit_plan=None,
    canonical_result: str = CANONICAL_RESULT,
    base_head: str = BASE_HEAD,
    result_contract_kind: str = "generic-routing-result",
):
    return hop_writer.record_hop_accepted(
        base_head=base_head,
        phase="work",
        workflow_role="worker",
        result_contract_kind=result_contract_kind,
        result_contract_version=1,
        canonical_result=canonical_result,
        returncode=0,
        timed_out=False,
        commit_plan=commit_plan,
    )


def observe_commit(hop_writer: HopJournalWriter, *, end_head: str = "b" * 40):
    return hop_writer.record_commit_observed(
        base_head=BASE_HEAD,
        end_head=end_head,
        actual_commits=(end_head,),
        changed_paths=("PROOF.md",),
        commit_attempted=True,
        trusted_commit_error=None,
        anomalies=(),
    )


def kinds(root: Path) -> list[str]:
    return [record.kind for record in read_hop_journal(hop_journal_path(root))]


def records_by_kind(root: Path, kind: str) -> list[dict]:
    return [
        dict(record.data)
        for record in read_hop_journal(hop_journal_path(root))
        if record.kind == kind
    ]


# --------------------------------------------------------------------------
# The record contract: content, identity, admitted order, idempotency.
# --------------------------------------------------------------------------

def test_one_accepted_record_carries_the_identity_the_marker_was_written_with(tmp_path: Path):
    """Every record repeats the dispatch marker's own four identity fields,
    so "these records and that marker are the same Hop" is a comparison and
    not an inference, and carries its own payload schema version so a later
    reader never guesses the shape."""

    record = accept(writer(tmp_path))

    assert record.kind == HOP_ACCEPTED
    assert record.seq == 1
    data = dict(record.data)
    assert data["schema_version"] == HOP_RECORD_SCHEMA_VERSION
    assert (data["run_id"], data["hop_id"], data["sequence"], data["invocation_id"]) == (
        "RUN-1", "H001", 1, "INV-1",
    )
    assert data["base_head"] == BASE_HEAD
    assert data["commit_plan"] is None
    assert read_hop_journal(hop_journal_path(tmp_path))[0].data == record.data


def test_the_accepted_result_is_stored_under_the_digest_the_rest_of_the_product_publishes(
    tmp_path: Path,
):
    """The stored bytes are the canonical validated envelope, and the stored
    digest is by construction the same value ``canonical_candidate_result_
    sha256`` puts into the pre-route anchor and the evidence row -- one
    digest for one result, not two that could disagree."""

    accept(writer(tmp_path))

    stored = records_by_kind(tmp_path, HOP_ACCEPTED)[0]["accepted_result"]
    assert stored["canonical"] == CANONICAL_RESULT
    assert stored["sha256"] == canonical_candidate_result_sha256(json.dumps(_RESULT_ENVELOPE))
    assert stored["byte_count"] == len(CANONICAL_RESULT.encode("utf-8"))
    assert stored["omitted"] is None
    assert json.loads(stored["canonical"])["result"]["summary"] == "done"


def test_an_oversized_result_is_recorded_as_omitted_rather_than_truncated(tmp_path: Path):
    """The result is agent-authored and otherwise unbounded, so the record
    has a stated limit. Over it, the bytes are left out and the record says
    so, keeping the digest and byte count honest: a reader can see that the
    result is unavailable and refuse, where a silent truncation would make
    the recorded digest a lie about the recorded bytes."""

    envelope = dict(_RESULT_ENVELOPE)
    envelope["result"] = {**_RESULT_ENVELOPE["result"], "summary": "x" * MAX_ACCEPTED_RESULT_BYTES}
    oversized = canonical_candidate_result(json.dumps(envelope))
    assert len(oversized.encode("utf-8")) > MAX_ACCEPTED_RESULT_BYTES

    accept(writer(tmp_path), canonical_result=oversized)

    stored = records_by_kind(tmp_path, HOP_ACCEPTED)[0]["accepted_result"]
    assert stored["canonical"] is None
    assert stored["omitted"] == RESULT_OMITTED_TOO_LARGE
    assert stored["byte_count"] == len(oversized.encode("utf-8"))
    assert stored["sha256"] == hashlib.sha256(oversized.encode("utf-8")).hexdigest()
    assert "x" * 64 not in hop_journal_path(tmp_path).read_text(encoding="utf-8")


def test_the_five_records_of_a_hop_are_appended_in_their_one_admitted_order(tmp_path: Path):
    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))

    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(
        attempt=1, head="b" * 40, trigger="initial",
        plan=[{"command_name": "check", "argv_digest": "d", "timeout_seconds": 10}],
    )
    hop_writer.record_evidence_command_observed(
        attempt=1, ordinal=1,
        observation=simulated_observation(commands["check"]), boundary_error=None,
    )
    hop_writer.record_evidence_attempt_completed(
        attempt=1, planned_command_count=1, observed_command_count=1,
    )

    assert kinds(tmp_path) == list(HOP_RECORD_KINDS)
    assert [record.seq for record in read_hop_journal(hop_journal_path(tmp_path))] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    "premature",
    [
        pytest.param("commit", id="commit_observed_without_hop_accepted"),
        pytest.param("attempt", id="attempt_started_without_commit_observed"),
        pytest.param("observation", id="command_observed_without_an_attempt"),
        pytest.param("completion", id="attempt_completed_without_an_attempt"),
    ],
)
def test_a_record_whose_predecessor_is_not_durable_is_refused_and_writes_nothing(
    tmp_path: Path, premature: str,
):
    """Write-ahead ordering is the whole value of this file: a
    ``commit_observed`` with no durable ``hop_accepted`` before it would
    claim a commit for a result nobody can show. Each such record is
    refused, and -- because the check runs inside the same exclusive lock as
    the append -- the file is left exactly as it was, not partially
    extended."""

    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    if premature in {"observation", "completion"}:
        accept(hop_writer)
        observe_commit(hop_writer)
    before = kinds(tmp_path)

    with pytest.raises(HopJournalError):
        if premature == "commit":
            observe_commit(hop_writer)
        elif premature == "attempt":
            hop_writer.record_evidence_attempt_started(
                attempt=1, head="b" * 40, trigger="initial", plan=[],
            )
        elif premature == "observation":
            hop_writer.record_evidence_command_observed(
                attempt=1, ordinal=1,
                observation=simulated_observation(commands["check"]), boundary_error=None,
            )
        else:
            hop_writer.record_evidence_attempt_completed(
                attempt=1, planned_command_count=0, observed_command_count=0,
            )

    assert kinds(tmp_path) == before


def test_an_out_of_sequence_command_ordinal_is_refused(tmp_path: Path):
    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(
        attempt=1, head="b" * 40, trigger="initial", plan=[],
    )

    with pytest.raises(HopJournalError, match="not the next one"):
        hop_writer.record_evidence_command_observed(
            attempt=1, ordinal=2,
            observation=simulated_observation(commands["check"]), boundary_error=None,
        )

    assert EVIDENCE_COMMAND_OBSERVED not in kinds(tmp_path)


def test_a_completion_record_that_disagrees_with_the_durable_observations_is_refused(
    tmp_path: Path,
):
    """The counts in the completion record are checked against the
    Observations actually on disk. A completion claiming two Observations
    where one is durable would make the attempt look complete to a later
    reader while an Observation is missing -- the exact shape that must
    never be writable."""

    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(
        attempt=1, head="b" * 40, trigger="initial", plan=[],
    )
    hop_writer.record_evidence_command_observed(
        attempt=1, ordinal=1,
        observation=simulated_observation(commands["check"]), boundary_error=None,
    )

    with pytest.raises(HopJournalError, match="but 1 are durable"):
        hop_writer.record_evidence_attempt_completed(
            attempt=1, planned_command_count=2, observed_command_count=2,
        )

    assert EVIDENCE_ATTEMPT_COMPLETED not in kinds(tmp_path)


def test_a_second_initial_attempt_before_the_first_is_completed_is_refused(tmp_path: Path):
    """No in-process path may start a second attempt over its own open one,
    and the ordinal rule keeps the attempt count (which R-3's cap counts)
    impossible to inflate by accident.

    R-3 narrowed this rule rather than removing it: an attempt left *open*
    by a dead process is never completed, so a ``resume``-triggered attempt
    is admitted over it (see ``test_hop_completion_planner.py`` and
    ``test_hop_completion_lifecycle.py``, where that is what completes an
    interrupted Hop); an ``initial`` one still is not. The ordinal rule
    itself is unchanged for both.
    """

    hop_writer = writer(tmp_path)
    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(
        attempt=1, head="b" * 40, trigger="initial", plan=[],
    )

    with pytest.raises(HopJournalError, match="is not completed"):
        hop_writer.record_evidence_attempt_started(
            attempt=2, head="b" * 40, trigger="initial", plan=[],
        )
    with pytest.raises(HopJournalError, match="not the next attempt"):
        hop_writer.record_evidence_attempt_started(
            attempt=3, head="b" * 40, trigger="initial", plan=[],
        )
    # ...and a resumed attempt must still be out of order to be refused.
    with pytest.raises(HopJournalError, match="not the next attempt"):
        hop_writer.record_evidence_attempt_started(
            attempt=3, head="b" * 40, trigger="resume", plan=[],
        )

    assert kinds(tmp_path).count(EVIDENCE_ATTEMPT_STARTED) == 1

    hop_writer.record_evidence_attempt_started(
        attempt=2, head="b" * 40, trigger="resume", plan=[],
    )

    assert kinds(tmp_path).count(EVIDENCE_ATTEMPT_STARTED) == 2


def test_a_record_of_another_run_in_the_same_file_is_refused(tmp_path: Path):
    """One Run per Run root is the invariant; a foreign Run's record means
    this file is not the journal this Hop believes it is appending to, and
    the safe answer is to write nothing rather than to mix two Runs."""

    accept(writer(tmp_path, replace(IDENTITY, run_id="RUN-OTHER")))

    with pytest.raises(HopJournalError, match="record of Run RUN-OTHER"):
        accept(writer(tmp_path))

    assert len(kinds(tmp_path)) == 1


def test_a_second_invocation_of_the_same_hop_id_is_refused(tmp_path: Path):
    """A Hop id is charged once and never re-dispatched. A record for
    ``H001`` under a different ``invocation_id`` would be a second
    invocation of a charged Hop, so it is refused here too rather than
    silently appended beside the first."""

    accept(writer(tmp_path))

    with pytest.raises(HopJournalError, match="disagrees with this Hop"):
        accept(writer(tmp_path, replace(IDENTITY, invocation_id="INV-2")))

    assert len(kinds(tmp_path)) == 1


def test_a_hop_whose_sequence_precedes_an_already_recorded_hop_is_refused(tmp_path: Path):
    """Hops of one Run are recorded in their own order. A record for an
    earlier sequence arriving after a later one cannot be produced by the
    engine, and admitting it would make "the last Hop in this file" stop
    meaning the latest Hop."""

    accept(writer(tmp_path, HopIdentity("RUN-1", "H002", 2, "INV-2")))

    with pytest.raises(HopJournalError, match="after this Hop's sequence"):
        accept(writer(tmp_path))

    assert records_by_kind(tmp_path, HOP_ACCEPTED)[0]["hop_id"] == "H002"


def test_several_hops_of_one_run_share_the_journal_in_order(tmp_path: Path):
    first = writer(tmp_path)
    accept(first)
    observe_commit(first)
    first.record_evidence_attempt_started(attempt=1, head="b" * 40, trigger="initial", plan=[])
    first.record_evidence_attempt_completed(
        attempt=1, planned_command_count=0, observed_command_count=0,
    )

    second = writer(tmp_path, HopIdentity("RUN-1", "H002", 2, "INV-2"))
    accept(second, base_head="b" * 40)
    observe_commit(second, end_head="c" * 40)

    assert [
        (record.kind, record.data["hop_id"])
        for record in read_hop_journal(hop_journal_path(tmp_path))
    ] == [
        (HOP_ACCEPTED, "H001"),
        (COMMIT_OBSERVED, "H001"),
        (EVIDENCE_ATTEMPT_STARTED, "H001"),
        (EVIDENCE_ATTEMPT_COMPLETED, "H001"),
        (HOP_ACCEPTED, "H002"),
        (COMMIT_OBSERVED, "H002"),
    ]


def test_re_recording_the_identical_fact_stays_one_durable_record(tmp_path: Path):
    """Idempotency by equality, the same rule the evidence document already
    uses: a caller re-entered with the same fact adds no second copy and
    gets the durable record back, so a retry cannot grow the journal."""

    hop_writer = writer(tmp_path)
    first = accept(hop_writer)
    again = accept(hop_writer)

    assert again.seq == first.seq
    assert again.ts == first.ts
    assert kinds(tmp_path) == [HOP_ACCEPTED]


def test_a_conflicting_second_record_of_a_once_per_hop_kind_is_refused(tmp_path: Path):
    hop_writer = writer(tmp_path)
    accept(hop_writer)

    with pytest.raises(HopJournalError, match="already has a different"):
        accept(hop_writer, base_head="f" * 40)

    assert records_by_kind(tmp_path, HOP_ACCEPTED)[0]["base_head"] == BASE_HEAD


@pytest.mark.parametrize(
    "kind,data,expected",
    [
        pytest.param(
            "ext.something.else",
            {"schema_version": 1, "run_id": "RUN-1", "hop_id": "H001",
             "sequence": 1, "invocation_id": "INV-1"},
            "unknown Hop journal record kind",
            id="unknown_kind",
        ),
        pytest.param(
            HOP_ACCEPTED,
            {"schema_version": 99, "run_id": "RUN-1", "hop_id": "H001",
             "sequence": 1, "invocation_id": "INV-1"},
            "unsupported schema version",
            id="unsupported_schema_version",
        ),
        pytest.param(
            HOP_ACCEPTED,
            {"schema_version": 1, "run_id": "RUN-1", "hop_id": "H001"},
            "lacks its identity",
            id="missing_identity",
        ),
    ],
)
def test_a_record_this_module_does_not_define_refuses_the_file(
    tmp_path: Path, kind: str, data: dict, expected: str,
):
    """Fail closed on anything unrecognized, not only on bad bytes. A record
    of another kind, another payload version or an incomplete identity means
    the file is not what this module defines, so neither a read nor a
    further write may proceed on a guess."""

    Journal(hop_journal_path(tmp_path)).append(kind, data)

    with pytest.raises(HopJournalError, match=expected):
        read_hop_journal(hop_journal_path(tmp_path))
    with pytest.raises(HopJournalError, match=expected):
        accept(writer(tmp_path))


def test_no_record_carries_a_verdict_route_or_finding(tmp_path: Path):
    """The guard against this file becoming a second authority. Verdict,
    route, status and Finding state stay derived from ``run.json`` and the
    Observations; a copy of any of them here could disagree with the one
    that decides."""

    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(
        attempt=1, head="b" * 40, trigger="initial", plan=[],
    )
    hop_writer.record_evidence_command_observed(
        attempt=1, ordinal=1,
        observation=simulated_observation(commands["check"]), boundary_error=None,
    )
    hop_writer.record_evidence_attempt_completed(
        attempt=1, planned_command_count=1, observed_command_count=1,
    )

    forbidden = {
        "verdict", "required_evidence_failed", "required_evidence_error",
        "applied_route", "requested_route", "route_reason", "stop_reason",
        "findings", "finding_delta_ids", "run_status", "reconcile_reason",
    }
    for record in read_hop_journal(hop_journal_path(tmp_path)):
        assert not forbidden & set(record.data), record.kind


# --------------------------------------------------------------------------
# What the Hop journal inherits from the hardened framing it reuses.
# --------------------------------------------------------------------------

def test_a_corrupt_record_refuses_both_the_next_write_and_every_read(tmp_path: Path):
    """Corruption is never dropped silently. A record whose bytes are fully
    present but whose digest does not match cannot be explained by a torn
    write, so the whole file is refused -- for reading *and* for appending,
    which is what stops a Hop from writing new facts into a file whose
    existing contents cannot be trusted."""

    path = hop_journal_path(tmp_path)
    hop_writer = writer(tmp_path)
    accept(hop_writer)
    raw = path.read_bytes()
    path.write_bytes(raw.replace(b'"base_head":"' + BASE_HEAD.encode(), b'"base_head":"' + b"z" * 40))
    assert len(path.read_bytes()) == len(raw)

    with pytest.raises(JournalCorruptionError):
        read_hop_journal(path)
    with pytest.raises(JournalCorruptionError):
        observe_commit(hop_writer)


def test_a_torn_tail_is_repaired_and_the_next_record_lands_after_the_last_complete_one(
    tmp_path: Path,
):
    """Exactly the crash shape a killed engine leaves: a partially written
    final frame. The next append cuts it back to the end of the last
    complete record -- never removing or rewriting a complete one -- so the
    journal reads cleanly and the new record is the one that follows."""

    path = hop_journal_path(tmp_path)
    hop_writer = writer(tmp_path)
    accept(hop_writer)
    complete = path.read_bytes()
    with path.open("ab") as handle:
        handle.write(b"4096 " + b"0" * 64 + b" {\"kind\"")

    observe_commit(hop_writer)

    assert kinds(tmp_path) == [HOP_ACCEPTED, COMMIT_OBSERVED]
    assert path.read_bytes().startswith(complete)


def test_each_record_is_fsynced_before_its_write_call_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """The ordering claim this slice actually makes: the bytes of a record
    reach the file *and* are ``fsync``ed, file then directory, before the
    call that wrote them returns -- so a process that dies after a record
    was written leaves that record behind. It is call order, measured here;
    whether an ``fsync`` survives a power cut is not observable from a test
    and is not claimed."""

    calls: list[str] = []
    real_write, real_fsync = os.write, os.fsync

    def recording_write(fd, data):
        calls.append("write")
        return real_write(fd, data)

    def recording_fsync(fd):
        calls.append("fsync")
        return real_fsync(fd)

    monkeypatch.setattr(os, "write", recording_write)
    monkeypatch.setattr(os, "fsync", recording_fsync)
    accept(writer(tmp_path))
    monkeypatch.undo()

    assert calls == ["write", "fsync", "fsync"], calls


# --------------------------------------------------------------------------
# S-3's one new read: a Hop's last completed evidence attempt, projected per
# D8 (name, status and summary only). Still not a decision -- the function
# below never chooses a route or a verdict -- but the first thing in this
# module that reads these records for anything other than its own
# write-time self-consistency check (R-2's own precondition).
# --------------------------------------------------------------------------

def _complete_one_attempt(
    hop_writer: HopJournalWriter, commands, *, attempt: int, status: str, summary: str, trigger: str = "initial",
):
    hop_writer.record_evidence_attempt_started(
        attempt=attempt, head="b" * 40, trigger=trigger,
        plan=[{"command_name": "check", "argv_digest": "d", "timeout_seconds": 10}],
    )
    hop_writer.record_evidence_command_observed(
        attempt=attempt, ordinal=1,
        observation=simulated_observation(commands["check"], status=status, summary=summary),
        boundary_error=None,
    )
    hop_writer.record_evidence_attempt_completed(
        attempt=attempt, planned_command_count=1, observed_command_count=1,
    )


def test_last_completed_evidence_observations_projects_name_status_and_summary_without_a_capture(
    tmp_path: Path,
):
    """D8: a reader gets the command's name, status and summary -- and, for an
    Observation that recorded no bounded untrusted tail, nothing else: no other
    field of the durable record is projected."""

    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    accept(hop_writer)
    observe_commit(hop_writer)
    _complete_one_attempt(hop_writer, commands, attempt=1, status="fail", summary="it failed")

    records = read_hop_journal(hop_journal_path(tmp_path))
    projected = last_completed_evidence_observations(
        records, run_id=IDENTITY.run_id, hop_id=IDENTITY.hop_id, hop_sequence=IDENTITY.sequence,
    )

    assert projected == (JournalEvidenceObservation(provider="check", status="fail", summary="it failed"),)
    assert projected[0].untrusted_diagnostic is None
    # HED slice 1 added exactly one field, the validated capture; the rest of
    # the Observation (paths, fingerprints, digests, timings) stays on disk.
    assert set(JournalEvidenceObservation.__dataclass_fields__) == {
        "provider", "status", "summary", "untrusted_diagnostic",
    }
    assert set(JournalUntrustedDiagnostic.__dataclass_fields__) == {
        "command_name", "argv_digest", "stdout_tail", "stdout_tail_truncated",
        "stderr_tail", "stderr_tail_truncated",
    }


def test_last_completed_evidence_observations_projects_a_recorded_capture_decoded_and_validated(
    tmp_path: Path,
):
    """HED slice 1, the producer side of the seam: the recorded bounded tail
    comes back as decoded bytes with the cut flags and the command's identity,
    and only for the Observation that recorded one."""

    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(
        attempt=1, head="b" * 40, trigger="initial",
        plan=[{"command_name": "check", "argv_digest": "d", "timeout_seconds": 10}],
    )
    capture = UntrustedDiagnosticCapture(
        stdout_tail_base64=base64.b64encode(b"out\xff\n").decode(), stdout_tail_truncated=True,
        stderr_tail_base64=base64.b64encode(b"err\n").decode(), stderr_tail_truncated=False,
    )
    hop_writer.record_evidence_command_observed(
        attempt=1, ordinal=1,
        observation=replace(
            simulated_observation(commands["check"], status="fail", summary="it failed"),
            untrusted_diagnostic=capture,
        ),
        boundary_error=None,
    )
    hop_writer.record_evidence_attempt_completed(attempt=1, planned_command_count=1, observed_command_count=1)

    [projected] = last_completed_evidence_observations(
        read_hop_journal(hop_journal_path(tmp_path)),
        run_id=IDENTITY.run_id, hop_id=IDENTITY.hop_id, hop_sequence=IDENTITY.sequence,
    )

    assert projected.untrusted_diagnostic == JournalUntrustedDiagnostic(
        command_name="check", argv_digest=commands["check"].argv_digest,
        stdout_tail=b"out\xff\n", stdout_tail_truncated=True,
        stderr_tail=b"err\n", stderr_tail_truncated=False,
    )
    assert (projected.provider, projected.status, projected.summary) == ("check", "fail", "it failed")


@pytest.mark.parametrize(
    ("capture", "message"),
    [
        pytest.param(UntrustedDiagnosticCapture("!!not-base64!!", False, "", False), "not base64",
                     id="tail-that-is-not-base64"),
        pytest.param(UntrustedDiagnosticCapture("", "yes", "", False), "boolean",
                     id="flag-that-is-not-a-boolean"),
        pytest.param(UntrustedDiagnosticCapture(42, False, "", False), "text stdout_tail_base64",
                     id="tail-that-is-not-a-string"),
    ],
)
def test_last_completed_evidence_observations_refuses_a_malformed_capture_that_persistence_accepts(
    tmp_path: Path, capture: UntrustedDiagnosticCapture, message: str,
):
    """The check is the projection's own (03 section 5): the record below is
    one ``persistence.observation_from_data`` reads back without complaint,
    because that reader coerces its fields and never decodes the base64. No
    other validator stands between such a record and a prompt, so the
    projection refuses it, rather than reading it as an empty or absent block."""

    from workflow_coordinator.persistence import observation_from_data

    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(
        attempt=1, head="b" * 40, trigger="initial",
        plan=[{"command_name": "check", "argv_digest": "d", "timeout_seconds": 10}],
    )
    hop_writer.record_evidence_command_observed(
        attempt=1, ordinal=1,
        observation=replace(
            simulated_observation(commands["check"], status="fail"), untrusted_diagnostic=capture,
        ),
        boundary_error=None,
    )
    hop_writer.record_evidence_attempt_completed(attempt=1, planned_command_count=1, observed_command_count=1)

    records = read_hop_journal(hop_journal_path(tmp_path))
    recorded = next(r.data["observation"] for r in records if r.kind == "evidence_command_observed")
    assert observation_from_data(recorded).untrusted_diagnostic is not None
    with pytest.raises(HopJournalError, match=message):
        last_completed_evidence_observations(
            records, run_id=IDENTITY.run_id, hop_id=IDENTITY.hop_id, hop_sequence=IDENTITY.sequence,
        )


def test_last_completed_evidence_observations_is_empty_for_a_phase_that_owed_no_evidence(
    tmp_path: Path,
):
    hop_writer = writer(tmp_path)
    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(attempt=1, head="b" * 40, trigger="initial", plan=[])
    hop_writer.record_evidence_attempt_completed(attempt=1, planned_command_count=0, observed_command_count=0)

    records = read_hop_journal(hop_journal_path(tmp_path))
    assert last_completed_evidence_observations(
        records, run_id=IDENTITY.run_id, hop_id=IDENTITY.hop_id, hop_sequence=IDENTITY.sequence,
    ) == ()


def test_last_completed_evidence_observations_uses_the_highest_numbered_completed_attempt(
    tmp_path: Path,
):
    """Plan section 5.4/8: "the journal's last completed evidence attempt".
    No shipped engine path writes a second attempt today (R-2's D-3), but the
    read side must still resolve this shape rather than refuse it, since a
    later consumer (R-3) is exactly what would produce it."""

    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    accept(hop_writer)
    observe_commit(hop_writer)
    _complete_one_attempt(hop_writer, commands, attempt=1, status="fail", summary="first attempt")
    _complete_one_attempt(hop_writer, commands, attempt=2, status="pass", summary="second attempt", trigger="resumed")

    records = read_hop_journal(hop_journal_path(tmp_path))
    projected = last_completed_evidence_observations(
        records, run_id=IDENTITY.run_id, hop_id=IDENTITY.hop_id, hop_sequence=IDENTITY.sequence,
    )

    assert projected == (JournalEvidenceObservation(provider="check", status="pass", summary="second attempt"),)


def test_last_completed_evidence_observations_refuses_an_attempt_that_never_completed(
    tmp_path: Path,
):
    """The shape a torn or truncated journal leaves behind: the attempt was
    opened and a command was observed, but the completion record -- the one
    fact this function requires -- is not durable. Fail closed rather than
    guess that the attempt would have passed or failed."""

    hop_writer = writer(tmp_path)
    commands = prepared_evidence(tmp_path, ("check",))
    accept(hop_writer)
    observe_commit(hop_writer)
    hop_writer.record_evidence_attempt_started(
        attempt=1, head="b" * 40, trigger="initial",
        plan=[{"command_name": "check", "argv_digest": "d", "timeout_seconds": 10}],
    )
    hop_writer.record_evidence_command_observed(
        attempt=1, ordinal=1,
        observation=simulated_observation(commands["check"], status="pass"), boundary_error=None,
    )

    records = read_hop_journal(hop_journal_path(tmp_path))
    with pytest.raises(HopJournalError, match="no completed evidence attempt"):
        last_completed_evidence_observations(
            records, run_id=IDENTITY.run_id, hop_id=IDENTITY.hop_id, hop_sequence=IDENTITY.sequence,
        )


def test_last_completed_evidence_observations_refuses_a_journal_with_no_record_of_the_hop(
    tmp_path: Path,
):
    hop_writer = writer(tmp_path, identity=replace(IDENTITY, hop_id="H999"))
    accept(hop_writer)

    records = read_hop_journal(hop_journal_path(tmp_path))
    with pytest.raises(HopJournalError, match="no durable record for Hop H001"):
        last_completed_evidence_observations(
            records, run_id=IDENTITY.run_id, hop_id="H001", hop_sequence=IDENTITY.sequence,
        )


@pytest.mark.parametrize(
    ("run_id", "sequence"),
    [
        pytest.param("RUN-FORGED", IDENTITY.sequence, id="wrong-run-id"),
        pytest.param(IDENTITY.run_id, IDENTITY.sequence + 1, id="wrong-sequence"),
    ],
)
def test_last_completed_evidence_observations_refuses_a_mismatching_identity(
    tmp_path: Path, run_id: str, sequence: int,
):
    """A caller who already knows this Hop's run_id and sequence from
    ``run.json`` gets a loud refusal, not a silently empty context, when the
    journal's own record for the same ``hop_id`` disagrees with either."""

    hop_writer = writer(tmp_path)
    accept(hop_writer)

    records = read_hop_journal(hop_journal_path(tmp_path))
    with pytest.raises(HopJournalError, match="disagrees with the Run's own identity"):
        last_completed_evidence_observations(
            records, run_id=run_id, hop_id=IDENTITY.hop_id, hop_sequence=sequence,
        )


# --------------------------------------------------------------------------
# A real engine Hop: which records it produces, and what it leaves alone.
# --------------------------------------------------------------------------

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


def _evidence_profile(evidence_names: tuple[str, ...] = ()):
    workflow = profile({"work": phase({"done": route("complete")})})
    return replace(workflow, phases={
        "work": replace(
            workflow.phases["work"], authorized_scope=("PROOF.md",), evidence=evidence_names,
        ),
    })


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    subprocess.run(("git", "init", str(repo)), check=True, capture_output=True)
    for key, value in (("user.email", "fixture@example.invalid"), ("user.name", "Fixture")):
        subprocess.run(("git", "-C", str(repo), "config", key, value), check=True)
    (repo / "PROOF.md").write_text("before\n")
    subprocess.run(("git", "-C", str(repo), "add", "PROOF.md"), check=True)
    subprocess.run(
        ("git", "-C", str(repo), "commit", "-m", "docs: baseline"), check=True, capture_output=True,
    )
    return repo


def _run_engine_hop(
    repository: Path,
    tmp_path: Path,
    *,
    evidence: tuple[str, ...] = (),
    commands=None,
    evidence_runner=PRODUCTION_EVIDENCE_RUNNER,
    adapter=None,
    state_name: str = "external",
):
    state = tmp_path / state_name
    association = register_checkout(state, repository)
    workflow = _evidence_profile(evidence)
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    outcome = run_real_one_hop(
        run, workflow, repository, _components(), state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-1", timeout_seconds=5,
        model="explicit-test-model", reasoning_effort="high",
        executable=str(_fake(tmp_path, _COMMIT_SCRIPT)),
        adapter=adapter,
        evidence_runner=evidence_runner, evidence_commands=commands,
    )
    return outcome, state / "checkouts" / association.checkout_id, head


def test_a_clean_engine_hop_records_the_five_facts_with_the_real_commit_and_observation(
    repository: Path, tmp_path: Path,
):
    """The end-to-end shape. One passing evidence command, one trusted
    commit: the journal holds the accepted result and the commit plan, the
    commit that actually landed, the attempt, the Observation and the
    completion -- in that order, each bound to this Hop's identity."""

    prepared = prepare_evidence_commands(
        ("check",), {"check": EvidenceCommand((sys.executable, "-c", "import sys; sys.exit(0)"), 10)},
        repository,
    )
    outcome, run_root, head = _run_engine_hop(
        repository, tmp_path, evidence=("check",),
        commands={command.command_name: command for command in prepared},
    )

    assert outcome.run.status.value == "completed"
    assert kinds(run_root) == list(HOP_RECORD_KINDS)

    accepted = records_by_kind(run_root, HOP_ACCEPTED)[0]
    assert accepted["base_head"] == head
    assert accepted["phase"] == "work"
    assert accepted["workflow_role"] == "worker"
    assert accepted["transport"] == {"returncode": 0, "timed_out": False}
    assert accepted["accepted_result"]["contract_kind"] == "work-result"
    assert accepted["accepted_result"]["contract_version"] == 1
    assert json.loads(accepted["accepted_result"]["canonical"])["result"]["commit_intent"] == {
        "paths": ["PROOF.md"], "subject": "docs(workflow): WI-1 H001 fixture",
    }

    plan = accepted["commit_plan"]
    composed_message = (
        "docs(workflow): WI-1 H001 fixture\n\n"
        "WFC-Work-Item: WI-1\nWFC-Hop: H001\nWFC-Phase: work\nWFC-Requested-Route: done"
    )
    assert plan == {
        "subject": "docs(workflow): WI-1 H001 fixture",
        "base_head": head,
        "paths": ["PROOF.md"],
        "message": composed_message,
    }

    observed = records_by_kind(run_root, COMMIT_OBSERVED)[0]
    new_head = git(repository, "rev-parse", "HEAD")
    assert new_head != head
    # The plan names exactly the message that then landed.
    assert git(repository, "show", "-s", "--format=%B", new_head) == composed_message
    assert observed["end_head"] == new_head
    assert observed["actual_commits"] == [new_head]
    assert observed["changed_paths"] == ["PROOF.md"]
    assert observed["trusted_commit_error"] is None
    assert observed["anomalies"] == []

    attempt = records_by_kind(run_root, EVIDENCE_ATTEMPT_STARTED)[0]
    assert attempt == {
        "schema_version": HOP_RECORD_SCHEMA_VERSION,
        "run_id": "RUN-1", "hop_id": "H001", "sequence": 1, "invocation_id": "INV-1",
        "attempt": 1, "head": new_head, "trigger": "initial",
        "plan": [{
            "command_name": "check",
            "argv_digest": prepared[0].argv_digest,
            "timeout_seconds": 10,
        }],
    }

    command_record = records_by_kind(run_root, EVIDENCE_COMMAND_OBSERVED)[0]
    assert command_record["command_name"] == "check"
    assert command_record["boundary_error"] is None
    assert command_record["observation"]["status"] == "pass"
    checkpoint = json.loads((run_root / "checkpoint.json").read_text(encoding="utf-8"))
    assert command_record["observation"] == checkpoint["evidence"][0]

    completion = records_by_kind(run_root, EVIDENCE_ATTEMPT_COMPLETED)[0]
    assert (completion["planned_command_count"], completion["observed_command_count"]) == (1, 1)


def test_the_recorded_commit_plan_names_the_prepared_commit_and_nothing_more(
    repository: Path, tmp_path: Path,
):
    """N4 (WI-WFC-EVIDENCE-RECOVERY-FIXES-002): the plan is a write-ahead
    record that *a* commit was prepared, with the subject and the paths that
    name it for a human who has to salvage one. It is deliberately no
    content identity: K4 refuses a commit no ``commit_observed`` record
    names rather than adopting it, so nothing ever compared a per-path
    digest with anything -- and computing one re-read every committed file
    before every commit of every program."""

    _, run_root, head = _run_engine_hop(repository, tmp_path)

    plan = records_by_kind(run_root, HOP_ACCEPTED)[0]["commit_plan"]
    assert sorted(plan) == ["base_head", "message", "paths", "subject"]
    assert plan["base_head"] == head
    assert plan["paths"] == ["PROOF.md"]


def test_the_pre_mutation_hook_runs_before_the_first_git_write_and_can_still_stop_it(
    repository: Path, tmp_path: Path,
):
    """J1/O3 at the seam itself: the hook is called with the plan while HEAD
    is still the base, the index is still empty and the mutation is still
    entirely preventable -- and raising from it leaves the repository
    byte-for-byte as it was. Without that ordering, "the accepted result is
    durable before Git is mutated" would be unprovable, because the record
    would be written beside a commit that already exists."""

    (repository / "PROOF.md").write_text("after\n", encoding="utf-8")
    head = git(repository, "rev-parse", "HEAD")
    seen = []

    def refuse(plan):
        seen.append(plan)
        assert git(repository, "rev-parse", "HEAD") == head
        assert git(repository, "diff", "--cached", "--name-only") == ""
        raise HopJournalError("refusing before any Git write")

    with pytest.raises(HopJournalError):
        trusted_commit(
            repository,
            expected_repository=repository,
            base_head=head,
            allowed_paths=("PROOF.md",),
            intent=CommitIntent(("PROOF.md",), "docs(workflow): fixture"),
            work_item_id="WI-1",
            hop_id="H001",
            phase="work",
            requested_route="done",
            before_mutation=refuse,
        )

    assert len(seen) == 1
    assert seen[0].paths == ("PROOF.md",)
    # The plan names the composed commit, not the agent's semantic subject.
    assert seen[0].subject == "docs(workflow): fixture [WI-1/H001]"
    assert seen[0].message == (
        "docs(workflow): fixture [WI-1/H001]\n\n"
        "WFC-Work-Item: WI-1\nWFC-Hop: H001\nWFC-Phase: work\nWFC-Requested-Route: done"
    )
    assert git(repository, "rev-parse", "HEAD") == head
    assert git(repository, "diff", "--cached", "--name-only") == ""
    # Still exactly the unstaged worktree modification it was, nothing more.
    assert git(repository, "status", "--porcelain") == "M PROOF.md"


def test_the_plan_names_every_prepared_path_without_reading_the_worktree(
    repository: Path, tmp_path: Path,
):
    """N4: describing the plan must never be the reason an otherwise valid
    commit fails, and after the reduction it cannot be -- a deleted path, a
    directory and a symlink are simply named, with no ``lstat``, no read and
    no digest of anything. The staging that follows applies its own
    unchanged checks (and its own diagnostic)."""

    (repository / "PROOF.md").unlink()
    (repository / "a-directory").mkdir()
    (repository / "link").symlink_to("a-directory")
    paths = ("PROOF.md", "a-directory", "link")
    message = compose_hop_commit_message(
        "docs(workflow): WI-1 H001 fixture",
        work_item_id="WI-1", hop_id="H001", phase="work", requested_route="done",
    )
    plan = commit_plan_for_intent(
        message=message,
        paths=paths,
        base_head=git(repository, "rev-parse", "HEAD"),
    )

    assert plan.paths == paths
    assert plan.subject == "docs(workflow): WI-1 H001 fixture"
    assert plan.message == message.text


def test_a_journal_in_the_earlier_commit_plan_format_still_reads_and_decides_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """N4's compatibility rule, as a test rather than a promise: a Hop
    journal written before the reduction carries ``paths`` as objects with a
    per-path state, mode, SHA-256 and byte count. The reader projects
    ``commit_plan`` as an opaque mapping and nothing parses it, so such a
    record is read without error and decides exactly what it decided before
    -- that a commit was prepared."""

    legacy = {
        "subject": "docs(workflow): WI-1 H001 fixture",
        "base_head": BASE_HEAD,
        "paths": [{
            "path": "PROOF.md", "state": "present", "mode": "100644",
            "content_sha256": "c" * 64, "byte_count": 6,
        }],
    }
    # Written through the real writer, with the real framing and digests:
    # the only replaced part is the projection of this one payload field,
    # which is what produces genuinely old bytes on disk.
    monkeypatch.setattr(hop_journal, "commit_plan_to_data", lambda plan: legacy)
    accept(
        writer(tmp_path),
        commit_plan=CommitPlan(
            subject="docs(workflow): WI-1 H001 fixture",
            base_head=BASE_HEAD,
            paths=("PROOF.md",),
            message="docs(workflow): WI-1 H001 fixture",
        ),
    )
    monkeypatch.undo()

    records = read_hop_journal(hop_journal_path(tmp_path))
    facts = hop_journal_facts(records, identity=IDENTITY)

    assert facts is not None
    assert facts.commit_plan == legacy  # read as recorded, never parsed.
    assert records_by_kind(tmp_path, HOP_ACCEPTED)[0]["commit_plan"] == legacy


def test_a_hop_that_mutates_no_git_still_records_its_accepted_result(
    repository: Path, tmp_path: Path,
):
    """Fact A is owed by every accepted Hop, not only a committing one:
    without it, a Hop interrupted after acceptance would be
    indistinguishable from one interrupted before it. ``commit_plan`` is
    null because no commit was ever owed or prepared."""

    class NoCommitAdapter:
        def execute(self, request):
            envelope = {
                "schema_version": 1, "run_id": request.invocation.run_id,
                "hop_id": request.invocation.hop_id,
                "invocation_id": request.invocation.invocation_id,
                "result": {
                    "schema_version": 1, "status": "completed", "requested_route": "done",
                    "scope_changed": False, "requires_human": False, "escalation": None,
                    "findings": [], "claimed_commits": [], "commit_intent": None,
                    "evidence_refs": [], "summary": "done",
                },
            }
            return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")

    outcome, run_root, head = _run_engine_hop(
        repository, tmp_path, adapter=NoCommitAdapter(),
    )

    assert outcome.run.status.value == "completed"
    assert git(repository, "rev-parse", "HEAD") == head
    accepted = records_by_kind(run_root, HOP_ACCEPTED)[0]
    assert accepted["commit_plan"] is None
    observed = records_by_kind(run_root, COMMIT_OBSERVED)[0]
    assert (observed["end_head"], observed["actual_commits"]) == (head, [])
    assert observed["commit_attempted"] is False


def test_a_phase_that_owes_no_evidence_records_an_empty_attempt(
    repository: Path, tmp_path: Path,
):
    _, run_root, _ = _run_engine_hop(repository, tmp_path)

    attempt = records_by_kind(run_root, EVIDENCE_ATTEMPT_STARTED)[0]
    completion = records_by_kind(run_root, EVIDENCE_ATTEMPT_COMPLETED)[0]
    assert attempt["plan"] == []
    assert (completion["planned_command_count"], completion["observed_command_count"]) == (0, 0)
    assert EVIDENCE_COMMAND_OBSERVED not in kinds(run_root)


def test_a_fail_fast_sequence_records_only_the_commands_that_actually_ran(
    repository: Path, tmp_path: Path,
):
    """The journal keeps the plan/observation difference the evidence
    document already keeps: two commands planned, the first a clean
    ``fail``, so one Observation is durable and the completion record says
    one of two -- "planned but never reached" stays a difference, not a
    fabricated status."""

    prepared = prepare_evidence_commands(
        ("first", "second"),
        {
            "first": EvidenceCommand((sys.executable, "-c", "import sys; sys.exit(1)"), 10),
            "second": EvidenceCommand((sys.executable, "-c", "import sys; sys.exit(0)"), 10),
        },
        repository,
    )
    outcome, run_root, _ = _run_engine_hop(
        repository, tmp_path, evidence=("first", "second"),
        commands={command.command_name: command for command in prepared},
    )

    assert outcome.run.stop_reason == "required_evidence_failed_without_route"
    observed = records_by_kind(run_root, EVIDENCE_COMMAND_OBSERVED)
    assert [record["command_name"] for record in observed] == ["first"]
    assert observed[0]["observation"]["status"] == "fail"
    completion = records_by_kind(run_root, EVIDENCE_ATTEMPT_COMPLETED)[0]
    assert (completion["planned_command_count"], completion["observed_command_count"]) == (2, 1)


def test_the_journal_changes_no_reduced_state_at_all(repository: Path, tmp_path: Path):
    """The ``v1`` compatibility claim, measured rather than argued: the same
    Hop, on the same repository, reduced once without a journal and once
    with one, produces byte-identical ``run.json`` content. A Hop that makes
    no commit is used precisely so that *nothing* differs between the two
    executions except the journal itself."""

    class NoCommitAdapter:
        def execute(self, request):
            envelope = {
                "schema_version": 1, "run_id": request.invocation.run_id,
                "hop_id": request.invocation.hop_id,
                "invocation_id": request.invocation.invocation_id,
                "result": {
                    "schema_version": 1, "status": "completed", "requested_route": "done",
                    "scope_changed": False, "requires_human": False, "escalation": None,
                    "findings": [], "claimed_commits": [], "commit_intent": None,
                    "evidence_refs": [], "summary": "done",
                },
            }
            return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")

    workflow = _evidence_profile(("check",))
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    commands = prepared_evidence(repository, ("check",))

    class PassingRunner:
        def observe(self, command):
            return simulated_observation(command)

    def execute(hop_journal):
        return run_one_hop(
            run, workflow, repository, NoCommitAdapter(), _components(),
            agent_operating_contract=load_agent_operating_contract(),
            persona="fixture persona", task_payload="fixture", invocation_id="INV-1",
            evidence_runner=PassingRunner(), evidence_commands=commands,
            hop_journal=hop_journal,
        )

    without = execute(None)
    with_journal = execute(writer(tmp_path / "journalled"))

    assert not hop_journal_path(tmp_path).exists()
    assert kinds(tmp_path / "journalled") == [
        HOP_ACCEPTED, COMMIT_OBSERVED, EVIDENCE_ATTEMPT_STARTED,
        EVIDENCE_COMMAND_OBSERVED, EVIDENCE_ATTEMPT_COMPLETED,
    ]
    assert run_to_json(with_journal.reduction.run) == run_to_json(without.reduction.run)
    assert with_journal.checkpoint == without.checkpoint
    assert with_journal.observations == without.observations


def test_the_run_root_gains_exactly_one_file_and_no_existing_one_mentions_it(
    repository: Path, tmp_path: Path,
):
    """The additive claim for the engine frame: the Hop journal is one new
    leaf beside the existing state, and no existing artifact gains a
    reference to it -- so a reader of ``run.json``, the marker or the
    checkpoint sees exactly what it saw before, and the checkpoint's own
    binding to the Run snapshot is still valid.

    R-3 adds the second (and only other) new leaf of this Run root: the
    empty evidence liveness lock file, whose *lock state* is a fact and
    whose contents are nothing. It is asserted by exact name here, and
    separately asserted to be empty, never archived and not mentioned by any
    existing artifact either, so "the Run root gains exactly these files"
    stays an exact claim rather than becoming a loose one.
    """

    _, run_root, _ = _run_engine_hop(repository, tmp_path)

    present = sorted(path.name for path in run_root.iterdir() if path.is_file())
    assert present == [
        "checkpoint.json", "evidence-liveness.lock", "hop-journal.jsonl", "run.json",
    ]
    assert (run_root / "evidence-liveness.lock").read_bytes() == b""
    assert "evidence-liveness.lock" not in archive.CHECKOUT_ALLOW
    run_text = (run_root / "run.json").read_text(encoding="utf-8")
    checkpoint_text = (run_root / "checkpoint.json").read_text(encoding="utf-8")
    for text in (run_text, checkpoint_text):
        assert "hop-journal" not in text
        assert "hop_journal" not in text
        assert "evidence-liveness" not in text
    assert load_run(run_root / "run.json").schema_version == 2
    checkpoint = json.loads(checkpoint_text)
    assert checkpoint["identity"]["run_json_sha256"] == hashlib.sha256(
        run_text.encode("utf-8")
    ).hexdigest()


def test_the_journal_is_created_no_more_readable_than_the_run_snapshot(
    repository: Path, tmp_path: Path,
):
    """It now holds the agent's own accepted result and the bounded untrusted
    tails of its evidence commands, so it must not sit in the state root more
    widely readable than ``run.json``, which ``atomic_write_text`` publishes
    owner-only."""

    _, run_root, _ = _run_engine_hop(repository, tmp_path)

    journal_mode = hop_journal_path(run_root).stat().st_mode & 0o777
    run_mode = (run_root / "run.json").stat().st_mode & 0o777
    assert journal_mode == run_mode == 0o600


def test_the_journal_is_outside_the_consumer_repository_and_adds_no_commit_to_it(
    repository: Path, tmp_path: Path,
):
    """J7's second half: the records live in Coordinator state only. The
    consumer repository gains the Hop's own one commit and nothing else,
    and its worktree stays clean -- no bookkeeping commit, no stray file."""

    _, run_root, head = _run_engine_hop(repository, tmp_path)

    journal = hop_journal_path(run_root)
    assert journal.is_file()
    assert repository.resolve() not in journal.resolve().parents
    assert git(repository, "rev-list", "--count", f"{head}..HEAD") == "1"
    assert git(repository, "status", "--porcelain") == ""


# --------------------------------------------------------------------------
# Interruption at each persistence boundary.
# --------------------------------------------------------------------------

class EngineCrash(BaseException):
    """A process-death stand-in that ``slice4``'s ``except Exception`` cannot
    catch, so it leaves the on-disk state exactly where the crash point is."""


class CrashingRunner:
    """Pass the first ``crash_at - 1`` commands, then crash."""

    def __init__(self, crash_at: int):
        self.crash_at = crash_at
        self.calls = 0

    def observe(self, command):
        self.calls += 1
        if self.calls == self.crash_at:
            raise EngineCrash(f"crash at evidence command {self.calls}")
        return simulated_observation(command)


def test_nothing_is_recorded_for_a_hop_that_never_reached_acceptance(
    repository: Path, tmp_path: Path,
):
    """O8: a refusal writes nothing. An invocation whose result does not
    validate is not an accepted Hop, so no file is created at all -- the
    journal never holds an unvalidated, agent-authored result."""

    class MalformedAdapter:
        def execute(self, request):
            return AgentExecutionOutcome('{"schema_version": 1}', 0, False, "", "")

    outcome, run_root, head = _run_engine_hop(
        repository, tmp_path, adapter=MalformedAdapter(),
    )

    assert outcome.vertical is None
    assert outcome.run.hops[-1].role == "uncertain_dispatch"
    assert not hop_journal_path(run_root).exists()


def test_a_crash_between_the_write_ahead_record_and_the_commit_leaves_the_plan_durable(
    repository: Path, tmp_path: Path,
):
    """The W2 window, and the point of J1. The engine dies after the accepted
    result and the commit plan are durable but before the commit exists: the
    repository is untouched, HEAD is the base, the worktree still holds the
    validated content -- and the journal can say, by content identity, that
    *this* worktree is the one that was validated for *that* subject. Before
    this slice nothing on disk could say any of it.

    The crash is injected at the boundary, after the real writer has written
    the real record, in the same way ``CrashingRunner`` injects one into the
    evidence sequence -- the record itself is not faked."""

    class CrashAfterAccepted(HopJournalWriter):
        def record_hop_accepted(self, **fields):
            record = super().record_hop_accepted(**fields)
            raise EngineCrash(f"crash after {record.kind}")

    class CommittingAdapter:
        def execute(self, request):
            (repository / "PROOF.md").write_text("after\n", encoding="utf-8")
            envelope = {
                "schema_version": 1, "run_id": request.invocation.run_id,
                "hop_id": request.invocation.hop_id,
                "invocation_id": request.invocation.invocation_id,
                "result": {
                    "schema_version": 1, "status": "completed", "requested_route": "done",
                    "scope_changed": False, "requires_human": False, "escalation": None,
                    "findings": [], "claimed_commits": [],
                    "commit_intent": {
                        "paths": ["PROOF.md"],
                        "subject": "docs(workflow): WI-1 H001 fixture",
                    },
                    "evidence_refs": [], "summary": "done",
                },
            }
            return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")

    workflow = _evidence_profile()
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)

    with pytest.raises(EngineCrash):
        run_one_hop(
            run, workflow, repository, CommittingAdapter(), _components(),
            agent_operating_contract=load_agent_operating_contract(),
            persona="fixture persona", task_payload="fixture", invocation_id="INV-1",
            hop_journal=CrashAfterAccepted(
                hop_journal_path(tmp_path), identity=IDENTITY,
            ),
        )

    assert kinds(tmp_path) == [HOP_ACCEPTED]
    plan = records_by_kind(tmp_path, HOP_ACCEPTED)[0]["commit_plan"]
    assert plan["base_head"] == head
    assert plan["subject"] == "docs(workflow): WI-1 H001 fixture"
    assert plan["paths"] == ["PROOF.md"]
    assert git(repository, "rev-parse", "HEAD") == head
    assert git(repository, "status", "--porcelain") == "M PROOF.md"


def test_a_crash_during_the_first_evidence_command_leaves_the_commit_and_the_attempt_durable(
    repository: Path, tmp_path: Path,
):
    """The W4 window, which nothing durable covered before this slice: the
    commit landed, evidence was running, and the engine died. ``run.json``
    is still the pre-Hop snapshot and the marker is still there -- unchanged
    behaviour -- but the accepted result, the commit plan, the commit id and
    the open attempt are now all durable, which is exactly the set of facts
    a later recovery slice would need."""

    commands = prepared_evidence(repository, ("check",))
    runner = CrashingRunner(crash_at=1)
    state = tmp_path / "external"
    association = register_checkout(state, repository)
    workflow = _evidence_profile(("check",))
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)

    with pytest.raises(EngineCrash):
        run_real_one_hop(
            run, workflow, repository, _components(), state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
            task_payload="fixture", invocation_id="INV-1", timeout_seconds=5,
            model="explicit-test-model", reasoning_effort="high",
            executable=str(_fake(tmp_path, _COMMIT_SCRIPT)),
            evidence_runner=runner, evidence_commands=commands,
        )

    run_root = state / "checkouts" / association.checkout_id
    new_head = git(repository, "rev-parse", "HEAD")
    assert new_head != head, "the trusted commit must already have landed"
    assert (run_root / "dispatch.json").exists()
    assert load_run(run_root / "run.json").hops == ()
    assert not (run_root / "checkpoint.json").exists()

    assert kinds(run_root) == [HOP_ACCEPTED, COMMIT_OBSERVED, EVIDENCE_ATTEMPT_STARTED]
    assert records_by_kind(run_root, HOP_ACCEPTED)[0]["commit_plan"]["paths"] == [
        "PROOF.md"
    ]
    assert records_by_kind(run_root, COMMIT_OBSERVED)[0]["actual_commits"] == [new_head]
    marker = json.loads((run_root / "dispatch.json").read_text(encoding="utf-8"))
    for field in ("run_id", "hop_id", "sequence", "invocation_id"):
        assert marker[field] == records_by_kind(run_root, HOP_ACCEPTED)[0][field]


def test_a_crash_between_two_evidence_commands_keeps_the_first_observation_durable(
    repository: Path, tmp_path: Path,
):
    """O5's per-command half: each Observation is durable before the next
    command is spawned, so a crash in the second command cannot lose the
    first one's result. The attempt stays open -- no completion record --
    which is what makes "interrupted mid-attempt" readable as such."""

    commands = prepared_evidence(repository, ("first", "second"))
    runner = CrashingRunner(crash_at=2)
    state = tmp_path / "external"
    association = register_checkout(state, repository)
    workflow = _evidence_profile(("first", "second"))
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)

    with pytest.raises(EngineCrash):
        run_real_one_hop(
            run, workflow, repository, _components(), state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
            task_payload="fixture", invocation_id="INV-1", timeout_seconds=5,
            model="explicit-test-model", reasoning_effort="high",
            executable=str(_fake(tmp_path, _COMMIT_SCRIPT)),
            evidence_runner=runner, evidence_commands=commands,
        )

    run_root = state / "checkouts" / association.checkout_id
    assert runner.calls == 2
    assert kinds(run_root) == [
        HOP_ACCEPTED, COMMIT_OBSERVED, EVIDENCE_ATTEMPT_STARTED, EVIDENCE_COMMAND_OBSERVED,
    ]
    observed = records_by_kind(run_root, EVIDENCE_COMMAND_OBSERVED)[0]
    assert (observed["command_name"], observed["ordinal"]) == ("first", 1)
    assert observed["observation"]["status"] == "pass"


def test_a_failed_record_write_ends_the_hop_rather_than_continuing_past_it(
    repository: Path, tmp_path: Path,
):
    """Fail-closed, with a real I/O failure rather than a patched product: a
    directory where the journal file belongs makes every append fail. The
    Hop must not continue past a fact it could not persist -- it ends as the
    conservatively charged ``uncertain_dispatch`` any other boundary failure
    at that point produces, and no Git mutation happens, because the failing
    record is the one that must be durable *before* the commit."""

    state = tmp_path / "external"
    association = register_checkout(state, repository)
    run_root = state / "checkouts" / association.checkout_id
    hop_journal_path(run_root).mkdir(parents=True)
    workflow = _evidence_profile()
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)

    outcome = run_real_one_hop(
        run, workflow, repository, _components(), state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-1", timeout_seconds=5,
        model="explicit-test-model", reasoning_effort="high",
        executable=str(_fake(tmp_path, _COMMIT_SCRIPT)),
    )

    assert outcome.vertical is None
    assert outcome.run.hops[-1].role == "uncertain_dispatch"
    assert git(repository, "rev-parse", "HEAD") == head, "no commit may be made unrecorded"


def test_a_refused_write_ahead_record_is_not_demoted_to_a_commit_diagnostic(
    repository: Path, tmp_path: Path,
):
    """Why the clause around ``trusted_commit`` names the journal's own
    error class. That call site deliberately turns an unexpected exception
    into a ``trusted_commit`` *diagnostic* and lets the Hop reduce with a
    repository anomaly; a write-ahead record that was refused must not take
    that route, because the Hop would then run on with its most important
    fact unrecorded.

    The inconsistency used here is the one that makes the difference
    visible: a journal that already holds an ``hop_accepted`` record for
    this exact Hop with *no* commit plan. The pre-mutation record (which has
    a plan) is therefore refused as a conflicting second record of a
    once-per-Hop kind, while the no-commit fallback further down would find
    its own identical record already durable and return quietly. Without the
    clause the Hop reduces; with it the Hop ends and the caller charges it
    conservatively."""

    class CommittingAdapter:
        def execute(self, request):
            (repository / "PROOF.md").write_text("after\n", encoding="utf-8")
            envelope = {
                "schema_version": 1, "run_id": request.invocation.run_id,
                "hop_id": request.invocation.hop_id,
                "invocation_id": request.invocation.invocation_id,
                "result": {
                    "schema_version": 1, "status": "completed", "requested_route": "done",
                    "scope_changed": False, "requires_human": False, "escalation": None,
                    "findings": [], "claimed_commits": [],
                    "commit_intent": {
                        "paths": ["PROOF.md"],
                        "subject": "docs(workflow): WI-1 H001 fixture",
                    },
                    "evidence_refs": [], "summary": "done",
                },
            }
            return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")

    seeded = tmp_path / "seeded"
    workflow = _evidence_profile()
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    accept(
        writer(seeded),
        base_head=head,
        # The fixture phase's own selected contract, so this seeded record is
        # byte-identical to the one the no-commit fallback would write and is
        # therefore idempotent for it -- which is what isolates the
        # pre-mutation record as the only refused write.
        result_contract_kind="work-result",
        canonical_result=canonical_candidate_result(json.dumps({
            "schema_version": 1, "run_id": "RUN-1", "hop_id": "H001",
            "invocation_id": "INV-1",
            "result": {
                "schema_version": 1, "status": "completed", "requested_route": "done",
                "scope_changed": False, "requires_human": False, "escalation": None,
                "findings": [], "claimed_commits": [],
                "commit_intent": {
                    "paths": ["PROOF.md"], "subject": "docs(workflow): WI-1 H001 fixture",
                },
                "evidence_refs": [], "summary": "done",
            },
        })),
    )

    with pytest.raises(HopJournalError, match="already has a different hop_accepted"):
        run_one_hop(
            run, workflow, repository, CommittingAdapter(), _components(),
            agent_operating_contract=load_agent_operating_contract(),
            persona="fixture persona", task_payload="fixture", invocation_id="INV-1",
            hop_journal=writer(seeded),
        )

    assert git(repository, "rev-parse", "HEAD") == head
    assert kinds(seeded) == [HOP_ACCEPTED]
    assert records_by_kind(seeded, HOP_ACCEPTED)[0]["commit_plan"] is None


# --------------------------------------------------------------------------
# A real engine process, really killed, mid-evidence.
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


def test_a_real_sigkill_mid_evidence_leaves_a_clean_readable_prefix_of_records(
    repository: Path, tmp_path: Path,
):
    """Process death for real, not a raised exception: a separate OS process
    runs the unmodified engine Hop, makes its trusted commit, starts an
    evidence command that blocks, and is then ``SIGKILL``ed -- a death it
    cannot intercept, with no unwinding and no flushing of anything the
    engine had not already ``fsync``ed.

    What must hold afterwards: the journal reads *cleanly* (the records
    whose ``append`` returned are all there, in order, and whatever the
    kill may have cut short is a droppable torn tail, not corruption), it
    names the commit that really landed, and it does not claim the attempt
    completed. This is the durability claim this slice makes -- process
    death. It is *not* a power-loss test: every byte asserted below was
    ``fsync``ed before the kill, so the platform's power-cut behaviour is
    not exercised and is not claimed.
    """

    state = tmp_path / "external"
    executable = _fake(tmp_path, _COMMIT_SCRIPT)
    sentinel = tmp_path / "evidence-started.pid"
    evidence_code = (
        "import os, pathlib, time\n"
        f"pathlib.Path({str(sentinel)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(600)\n"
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
    try:
        deadline = time.monotonic() + 30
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

        os.kill(engine.pid, signal.SIGKILL)
        engine.wait(timeout=20)
        assert engine.returncode == -signal.SIGKILL, "the engine must really have died"
    finally:
        if engine.poll() is None:  # pragma: no cover - only on an assertion above
            engine.kill()
            engine.wait(timeout=10)

    cleanup_deadline = time.monotonic() + 20
    while time.monotonic() < cleanup_deadline:
        try:
            os.kill(evidence_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)

    association = register_checkout(state, repository)
    run_root = state / "checkouts" / association.checkout_id
    new_head = git(repository, "rev-parse", "HEAD")
    assert new_head != head
    assert (run_root / "dispatch.json").exists()
    assert load_run(run_root / "run.json").hops == ()

    # Read twice: the first read must not have to repair anything to
    # succeed, and reading is side-effect free.
    first = kinds(run_root)
    assert first == [HOP_ACCEPTED, COMMIT_OBSERVED, EVIDENCE_ATTEMPT_STARTED]
    assert kinds(run_root) == first
    assert records_by_kind(run_root, COMMIT_OBSERVED)[0]["end_head"] == new_head
    assert records_by_kind(run_root, HOP_ACCEPTED)[0]["base_head"] == head
    assert EVIDENCE_ATTEMPT_COMPLETED not in first


def test_a_journal_left_by_a_killed_engine_can_be_appended_to_without_losing_a_record(
    tmp_path: Path,
):
    """The other half of process-death recovery, provable without a kill:
    whatever prefix a dead engine left, a later writer continues after the
    last complete record and the earlier ones stay readable and unchanged.
    (The real-kill test above proves the prefix is clean; this proves
    appending to such a prefix is safe, including after a torn tail.)"""

    path = hop_journal_path(tmp_path)
    first = writer(tmp_path)
    accept(first)
    observe_commit(first)
    first.record_evidence_attempt_started(attempt=1, head="b" * 40, trigger="initial", plan=[])
    prefix = path.read_bytes()
    with path.open("ab") as handle:  # a torn fourth frame
        handle.write(b"120 " + b"1" * 64 + b" {\"kind\":\"evid")

    first.record_evidence_attempt_completed(
        attempt=1, planned_command_count=0, observed_command_count=0,
    )

    assert kinds(tmp_path) == [
        HOP_ACCEPTED, COMMIT_OBSERVED, EVIDENCE_ATTEMPT_STARTED, EVIDENCE_ATTEMPT_COMPLETED,
    ]
    assert path.read_bytes().startswith(prefix)
    assert Journal(path).read_all()[-1].seq == 4
