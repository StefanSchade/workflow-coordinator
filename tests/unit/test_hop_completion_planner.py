"""R-3, WI-WFC-EVIDENCE-RECOVERY-R3-001: the pure recovery planner.

``hop_journal.plan_hop_recovery`` is a function of the persisted Run, the
dispatch marker, this Hop's durable records, one live Git observation and the
profile. Being pure, it can be tested over every prefix of the record
sequence, every Git state and every Run shape -- which is how "every doubt
is a named refusal that mutates nothing" becomes checkable rather than
asserted. These tests write *real* records through the real
``HopJournalWriter`` (so the framing, order and identity rules are the
product's own) and then plan over them.

Covered here, by window of plan 5.7:

* **W1** no ``hop_accepted`` at all -> ``charge_uncertain``, today's path.
* **W2/W3** a commit prepared, or landed, with no ``commit_observed`` record
  -> refuse (K4, provisional: recovery acts only on a Git state a record
  names; no adoption code exists).
* **W4** an attempt without its completion record -> *unknown*, neither
  pass nor fail; the whole sequence is re-run as a new attempt.
* **W5** a complete attempt on the completing HEAD -> used as recorded.
* **W6/W7** the Hop is already reduced -> ``finish_reduced``, which this
  class deliberately does not act on (that is R-4).

and, as refusals: a corrupt or torn-past journal, a journal naming another
Run or another invocation of the same Hop id, a result whose bytes do not
match their recorded digest, an oversized omitted result, a moved HEAD, a
dirty worktree, a stale Git lock file, an anomalous range, an uncertain
charge that must never be converted (I4), a profile that does not declare
the disposition (D17), and a spent attempt allowance (I12).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from workflow_coordinator import hop_journal
from workflow_coordinator.evidence import EvidenceOutcome, evidence_outcome
from workflow_coordinator.hop_journal import (
    PLAN_CHARGE_UNCERTAIN,
    PLAN_COMPLETE_ACCEPTED,
    PLAN_FINISH_REDUCED,
    PLAN_NONE,
    PLAN_REFUSE,
    HopIdentity,
    HopJournalWriter,
    LiveGitState,
    hop_journal_facts,
    hop_journal_path,
    plan_hop_recovery,
    read_hop_journal,
)
from workflow_coordinator.model import (
    DispatchMarker, EvidenceInconclusive, Hop, RunStatus, record_hop,
)
from workflow_coordinator.reducer import (
    COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP,
    HOP_COMPLETION_RECONCILE_REASON,
    require_reconcile,
)
from workflow_coordinator.serialization import canonical_candidate_result
from tests.support import phase, prepared_evidence, profile, route, run_for, simulated_observation

BASE_HEAD = "a" * 40
END_HEAD = "b" * 40
IDENTITY = HopIdentity(run_id="RUN-1", hop_id="H001", sequence=1, invocation_id="INV-1")

_RESULT_ENVELOPE = {
    "schema_version": 1,
    "run_id": "RUN-1",
    "hop_id": "H001",
    "invocation_id": "INV-1",
    "result": {
        "schema_version": 1, "outcome": "completed", "requested_route": "done",
        "scope_changed": False, "requires_human": False, "escalation": None,
        "findings": [], "claimed_commits": [], "commit_intent": None,
        "evidence_refs": [], "summary": "done",
    },
}
CANONICAL_RESULT = canonical_candidate_result(json.dumps(_RESULT_ENVELOPE))

_COMMIT_PLAN_DATA = {
    "subject": "feat: WI-1 H001 do the thing",
    "base_head": BASE_HEAD,
    "paths": ["repo/file.txt"],
    "message": (
        "feat: WI-1 H001 do the thing\n\n"
        "WFC-Work-Item: WI-1\nWFC-Hop: H001\nWFC-Phase: work\nWFC-Requested-Route: done"
    ),
}
# A plan recorded before FTR-WFC-STRUCTURED-COMMIT-MESSAGES: no ``message``.
_LEGACY_COMMIT_PLAN_DATA = {
    key: value for key, value in _COMMIT_PLAN_DATA.items() if key != "message"
}


# --------------------------------------------------------------------------
# Fixtures: one reconcile-declaring profile, one marker, real records.
# --------------------------------------------------------------------------

def reconcile_profile(*, inconclusive=EvidenceInconclusive.RECONCILE, schema_version: int = 2):
    work = replace(
        phase({"done": route("complete")}),
        evidence=("tests",),
        evidence_inconclusive=inconclusive,
    )
    return profile({"work": work}, schema_version=schema_version)


def pending_shapes(**overrides):
    """The two admitted Run shapes: pre-Hop (``READY``) and charged pending."""

    workflow = overrides.pop("workflow", reconcile_profile())
    run = replace(run_for(workflow, initial_phase="work"), current_head=BASE_HEAD)
    hop = Hop(
        "H001", 1, "work", "worker", "fresh", "local", "local", BASE_HEAD, END_HEAD,
        (END_HEAD,), "accepted", "completed", (), (), None, None, "done", "agent",
        None, None, None,
    )
    charged = require_reconcile(
        record_hop(run, hop),
        reason=HOP_COMPLETION_RECONCILE_REASON,
        current_head=END_HEAD,
    )
    return workflow, run, charged


def marker(**overrides) -> DispatchMarker:
    fields = {
        "schema_version": 1, "run_id": "RUN-1", "hop_id": "H001", "sequence": 1,
        "invocation_id": "INV-1", "base_head": BASE_HEAD, "attempt": 1,
        "pre_route_anchor_sha256": None,
    }
    fields.update(overrides)
    return DispatchMarker(*[
        fields[name] for name in (
            "schema_version", "run_id", "hop_id", "sequence", "invocation_id",
            "base_head", "attempt", "pre_route_anchor_sha256",
        )
    ])


def writer(root: Path, identity: HopIdentity = IDENTITY) -> HopJournalWriter:
    return HopJournalWriter(hop_journal_path(root), identity=identity)


def records_for(
    root: Path,
    *,
    commit: bool = True,
    commit_plan=_COMMIT_PLAN_DATA,
    attempts: tuple[tuple[str, bool], ...] = (),
    canonical: str = CANONICAL_RESULT,
    identity: HopIdentity = IDENTITY,
    end_head: str = END_HEAD,
    anomalies: tuple[str, ...] = (),
    trusted_commit_error: str | None = None,
    ignored_state=None,
):
    """Write one Hop's real records; ``attempts`` is (status, completed) per
    attempt, where ``status`` is the one observed command's status."""

    from workflow_coordinator.model import CommitPlan

    hop_writer = writer(root, identity)
    plan = None
    if commit_plan is not None:
        plan = CommitPlan(
            subject=commit_plan["subject"],
            base_head=commit_plan["base_head"],
            paths=tuple(commit_plan["paths"]),
            message=commit_plan["message"],
        )
    hop_writer.record_hop_accepted(
        base_head=BASE_HEAD, phase="work", workflow_role="worker",
        result_contract_kind="generic-routing-result", result_contract_version=1,
        canonical_result=canonical, returncode=0, timed_out=False, commit_plan=plan,
        ignored_state=ignored_state,
    )
    if commit:
        hop_writer.record_commit_observed(
            base_head=BASE_HEAD, end_head=end_head,
            actual_commits=(end_head,) if end_head != BASE_HEAD else (),
            changed_paths=("repo/file.txt",), commit_attempted=plan is not None,
            trusted_commit_error=trusted_commit_error, anomalies=anomalies,
        )
    commands = prepared_evidence(Path.cwd(), ("tests",))
    prepared = commands["tests"]
    for ordinal, (status, completed) in enumerate(attempts, start=1):
        hop_writer.record_evidence_attempt_started(
            attempt=ordinal, head=end_head, trigger="initial" if ordinal == 1 else "resume",
            plan=[{
                "command_name": prepared.command_name,
                "argv_digest": prepared.argv_digest,
                "timeout_seconds": prepared.timeout_seconds,
            }],
        )
        observed = 0
        if status is not None:
            hop_writer.record_evidence_command_observed(
                attempt=ordinal, ordinal=1,
                observation=simulated_observation(prepared, status=status),
                boundary_error=None,
            )
            observed = 1
        if completed:
            hop_writer.record_evidence_attempt_completed(
                attempt=ordinal, planned_command_count=1, observed_command_count=observed,
            )
    return read_hop_journal(hop_journal_path(root))


def live(**overrides) -> LiveGitState:
    fields = {
        "head": END_HEAD, "clean": True, "commits_since_base": (END_HEAD,),
        "lock_files": (), "anomalies": (),
    }
    fields.update(overrides)
    return LiveGitState(**fields)


def plan_for(root: Path, *, pending: bool = True, **kwargs):
    workflow, ready, charged = pending_shapes(workflow=kwargs.pop("workflow", reconcile_profile()))
    records = kwargs.pop("records", None)
    if records is None:
        records = records_for(root, **kwargs.pop("records_kwargs", {}))
    return plan_hop_recovery(
        charged if pending else ready,
        kwargs.pop("marker", marker()),
        records,
        kwargs.pop("live", live()),
        workflow,
        **kwargs,
    )


# --------------------------------------------------------------------------
# The admitted plan, in both Run shapes.
# --------------------------------------------------------------------------

def test_a_charged_pending_hop_with_an_interrupted_attempt_is_completable(tmp_path: Path):
    result = plan_for(
        tmp_path, records_kwargs={"attempts": (("error", True),)},
    )

    assert result.plan == PLAN_COMPLETE_ACCEPTED
    assert result.in_scope
    assert result.hop_id == "H001"
    assert result.completing_head == END_HEAD
    assert result.reusable_attempt is None
    assert result.next_attempt == 2
    assert result.attempt_cap == COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP
    assert "evidence attempt 2 of 3" in result.proven


def test_an_uncharged_accepted_hop_at_the_dispatch_boundary_is_completable(tmp_path: Path):
    """W2 to W5 with the engine dead before it could charge the Hop: the
    records plus the marker are enough, and the planner says so."""

    result = plan_for(
        tmp_path, pending=False, records_kwargs={"attempts": (("error", True),)},
    )

    assert result.plan == PLAN_COMPLETE_ACCEPTED
    assert result.hop_id == "H001"
    assert result.completing_head == END_HEAD


def test_a_hop_whose_passed_ignored_state_check_is_recorded_stays_completable(tmp_path: Path):
    """D4 (S5): a recorded, passed ignored-state check changes nothing."""

    result = plan_for(
        tmp_path, records_kwargs={
            "attempts": (("error", True),),
            "ignored_state": {"grants": 1, "entries": 3, "result": "unchanged", "changed": 0},
        },
    )

    assert result.plan == PLAN_COMPLETE_ACCEPTED


@pytest.mark.parametrize("check", ("changed", "unchecked"))
@pytest.mark.parametrize("commit", (True, False), ids=("commit-observed", "before-commit-observed"))
def test_a_hop_whose_ignored_state_check_did_not_pass_is_never_completed(
    tmp_path: Path, check: str, commit: bool,
):
    """D4 (S5): completing the Hop would run trusted evidence over the
    agent-written ignored state, so the planner refuses by name -- also in
    the window before ``commit_observed`` is durable."""

    records_kwargs = {
        "attempts": (), "commit": commit,
        "ignored_state": {"grants": 1, "result": check},
    }
    if not commit:
        records_kwargs["commit_plan"] = None
    result = plan_for(tmp_path, records_kwargs=records_kwargs)

    assert result.plan == PLAN_REFUSE
    assert result.reason == (
        "the Hop's check of Git-ignored state inside its writable grants did not pass "
        f"({check}); trusted evidence is never run for it"
    )


def test_a_complete_passing_attempt_on_the_completing_head_is_used_as_recorded(
    tmp_path: Path,
):
    """W5: the pass existed and is durable, so nothing is run again."""

    result = plan_for(tmp_path, records_kwargs={"attempts": (("pass", True),)})

    assert result.plan == PLAN_COMPLETE_ACCEPTED
    assert result.reusable_attempt == 1
    assert result.reusable_outcome == EvidenceOutcome.PASSED.value
    assert result.next_attempt is None
    assert "complete passed evidence attempt 1" in result.proven


def test_a_complete_failing_attempt_is_equally_conclusive_and_is_not_rerun(
    tmp_path: Path,
):
    result = plan_for(tmp_path, records_kwargs={"attempts": (("fail", True),)})

    assert result.plan == PLAN_COMPLETE_ACCEPTED
    assert result.reusable_outcome == EvidenceOutcome.FAILED.value
    assert result.next_attempt is None


def test_an_attempt_without_its_completion_record_is_unknown_and_rerun(tmp_path: Path):
    """W4: neither a pass nor a fail. The *whole* sequence runs again as a
    new attempt; results are never mixed across attempts."""

    records = records_for(tmp_path, attempts=((None, False),))
    facts = hop_journal_facts(records, identity=IDENTITY)

    assert facts.last_attempt.completed is False
    assert facts.last_attempt.outcome is None
    result = plan_for(tmp_path, records=records)
    assert result.plan == PLAN_COMPLETE_ACCEPTED
    assert result.reusable_attempt is None
    assert result.next_attempt == 2


def test_a_hop_with_no_commit_plan_completes_at_the_unchanged_base_head(tmp_path: Path):
    """G0: no commit was owed, so the completing HEAD is the marker's base."""

    records = records_for(tmp_path, commit_plan=None, end_head=BASE_HEAD,
                          attempts=(("error", True),))
    workflow, ready, _ = pending_shapes()
    result = plan_hop_recovery(
        ready, marker(), records,
        live(head=BASE_HEAD, commits_since_base=()), workflow,
    )

    assert result.plan == PLAN_COMPLETE_ACCEPTED
    assert result.completing_head == BASE_HEAD


# --------------------------------------------------------------------------
# Out of scope: the paths that already exist and must not change (D17, I4).
# --------------------------------------------------------------------------

def test_no_marker_and_no_pending_hop_is_nothing_to_recover(tmp_path: Path):
    workflow, ready, _ = pending_shapes()
    result = plan_hop_recovery(ready, None, (), live(), workflow)

    assert result.plan == PLAN_NONE
    assert not result.in_scope


def test_a_marker_whose_hop_owns_no_record_is_todays_uncertain_charge(tmp_path: Path):
    """W1: the invocation never reached acceptance, so O8 left no record and
    this is the unchanged ``recover_uncertain_dispatch`` path."""

    workflow, ready, _ = pending_shapes()
    result = plan_hop_recovery(ready, marker(), (), live(), workflow)

    assert result.plan == PLAN_CHARGE_UNCERTAIN
    assert not result.in_scope
    assert result.reason is None


def test_a_profile_without_the_declaration_keeps_todays_handling(tmp_path: Path):
    """D17: a ``v1`` program interrupted after acceptance is handled exactly
    as today, even though its journal exists."""

    records = records_for(tmp_path, attempts=(("error", True),))
    workflow = reconcile_profile(inconclusive=EvidenceInconclusive.STOP)
    _, ready, _ = pending_shapes(workflow=workflow)
    result = plan_hop_recovery(ready, marker(), records, live(), workflow)

    assert result.plan == PLAN_CHARGE_UNCERTAIN
    assert not result.in_scope


def test_an_already_charged_uncertain_hop_is_never_converted(tmp_path: Path):
    """I4. The journal may well hold that Hop's records -- a Hop can fail
    after ``hop_accepted`` -- and they still do not make it completable."""

    records = records_for(tmp_path, attempts=(("error", True),))
    workflow, ready, _ = pending_shapes()
    uncertain = Hop(
        "H001", 1, "work", "uncertain_dispatch", "fresh", "local", "local",
        BASE_HEAD, BASE_HEAD, (), "uncertain", "uncertain", (), (), None,
        "interrupted_after_dispatch_marker", "charged", "coordinator", None, None, None,
    )
    charged_uncertain = record_hop(ready, uncertain)
    result = plan_hop_recovery(charged_uncertain, marker(), records, live(), workflow)

    assert result.plan == PLAN_CHARGE_UNCERTAIN
    assert not result.in_scope


def test_an_already_reduced_hop_is_finish_reduced_and_not_acted_on(tmp_path: Path):
    """W6/W7. Named, so a reader sees the state; not in scope, because
    retiring a reduced Hop's marker for a dead engine is R-4's subject."""

    records = records_for(tmp_path, attempts=(("pass", True),))
    workflow, ready, _ = pending_shapes()
    reduced = replace(
        record_hop(
            ready,
            Hop("H001", 1, "work", "worker", "fresh", "local", "local", BASE_HEAD,
                END_HEAD, (END_HEAD,), "accepted", "completed", (), (), "done", None,
                "done", "agent", None, None, None),
        ),
        status=RunStatus.READY,
    )
    result = plan_hop_recovery(reduced, marker(), records, live(), workflow)

    assert result.plan == PLAN_FINISH_REDUCED
    assert not result.in_scope


def test_a_schema_three_run_is_never_left_completable(tmp_path: Path):
    """The staged qualification attempt a schema-3 Hop publishes is not
    reconstructed by R-3, so such a phase must keep the unchanged stop
    rather than becoming a pending Hop nothing can finish."""

    records = records_for(tmp_path, attempts=(("error", True),))
    workflow = reconcile_profile(schema_version=3)
    run = replace(
        run_for(workflow, initial_phase="work", run_schema_version=3),
        current_head=BASE_HEAD,
    )
    result = plan_hop_recovery(run, marker(), records, live(), workflow)

    assert result.plan == PLAN_CHARGE_UNCERTAIN
    assert not result.in_scope


# --------------------------------------------------------------------------
# Refusals. Each names its own reason and nothing else.
# --------------------------------------------------------------------------

def _refusal(tmp_path: Path, **kwargs) -> str:
    result = plan_for(tmp_path, **kwargs)
    assert result.plan == PLAN_REFUSE, result
    assert result.in_scope
    assert result.proven is None and result.facts is None
    return result.reason


def test_an_unreadable_journal_is_refused_by_name(tmp_path: Path):
    reason = _refusal(
        tmp_path, records=None, journal_error="JournalCorruptionError: digest mismatch",
        records_kwargs={},
    )
    assert "the Hop journal could not be read" in reason
    assert "digest mismatch" in reason


def test_a_journal_holding_another_runs_record_for_this_hop_is_refused(tmp_path: Path):
    records = records_for(
        tmp_path,
        identity=HopIdentity(run_id="RUN-2", hop_id="H001", sequence=1, invocation_id="INV-1"),
        attempts=(("error", True),),
    )
    reason = _refusal(tmp_path, records=records)
    assert "own run/sequence/invocation identity" in reason


def test_a_second_invocation_of_the_same_hop_id_is_refused(tmp_path: Path):
    records = records_for(
        tmp_path,
        identity=HopIdentity(run_id="RUN-1", hop_id="H001", sequence=1, invocation_id="INV-OTHER"),
        attempts=(("error", True),),
    )
    reason = _refusal(tmp_path, records=records)
    assert "identity" in reason


def test_a_result_whose_bytes_do_not_match_their_digest_is_refused(tmp_path: Path):
    records = records_for(tmp_path, attempts=(("error", True),))
    tampered = []
    for record in records:
        if record.kind == "hop_accepted":
            data = dict(record.data)
            result = dict(data["accepted_result"])
            result["canonical"] = result["canonical"].replace("done", "undone")
            data["accepted_result"] = result
            record = replace(record, data=data)
        tampered.append(record)
    reason = _refusal(tmp_path, records=tuple(tampered))
    assert "does not match its own digest" in reason


def test_an_omitted_oversized_result_is_refused(tmp_path: Path):
    records = records_for(tmp_path, attempts=(("error", True),))
    stripped = []
    for record in records:
        if record.kind == "hop_accepted":
            data = dict(record.data)
            result = dict(data["accepted_result"])
            result["canonical"] = None
            result["omitted"] = "exceeds_max_accepted_result_bytes"
            data["accepted_result"] = result
            record = replace(record, data=data)
        stripped.append(record)
    reason = _refusal(tmp_path, records=tuple(stripped))
    assert "bytes are not available" in reason


def test_a_moved_head_is_refused_because_observations_are_bound_to_the_commit(
    tmp_path: Path,
):
    reason = _refusal(
        tmp_path, records_kwargs={"attempts": (("error", True),)},
        live=live(head="d" * 40),
    )
    assert "is not the recorded end HEAD" in reason


def test_a_dirty_worktree_is_refused(tmp_path: Path):
    reason = _refusal(
        tmp_path, records_kwargs={"attempts": (("error", True),)}, live=live(clean=False),
    )
    assert "not clean with resolved submodules" in reason


def test_a_stale_git_lock_file_is_refused(tmp_path: Path):
    reason = _refusal(
        tmp_path, records_kwargs={"attempts": (("error", True),)},
        live=live(lock_files=("index.lock",)),
    )
    assert "a Git lock file is present: index.lock" in reason


def test_an_anomalous_live_range_is_refused(tmp_path: Path):
    reason = _refusal(
        tmp_path, records_kwargs={"attempts": (("error", True),)},
        live=live(anomalies=("divergent or rewritten ancestry",)),
    )
    assert "live Git state is anomalous" in reason


def test_unobservable_git_is_refused_rather_than_assumed(tmp_path: Path):
    reason = _refusal(
        tmp_path, records_kwargs={"attempts": (("error", True),)}, live=None,
    )
    assert "live Git state could not be observed" in reason


def test_a_prepared_commit_with_no_commit_observed_record_is_refused(tmp_path: Path):
    """W2/W3 and K4, provisional: the adoption windows end in a refusal and
    salvage. This holds whatever Git now shows -- including a commit that
    exactly matches the plan."""

    records = records_for(tmp_path, commit=False, attempts=())
    workflow, ready, _ = pending_shapes()
    for state in (
        live(head=BASE_HEAD, commits_since_base=()),  # nothing committed yet (W2)
        live(),                                       # the commit landed (W3)
    ):
        result = plan_hop_recovery(ready, marker(), records, state, workflow)
        assert result.plan == PLAN_REFUSE
        assert "no commit_observed record names its outcome" in result.reason
        assert "(K4)" in result.reason


@pytest.mark.parametrize("commit", (True, False), ids=("commit-observed", "before-commit-observed"))
def test_a_plan_recorded_before_the_composed_message_decides_exactly_the_same(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, commit: bool,
):
    """FTR-WFC-STRUCTURED-COMMIT-MESSAGES: existing journals need no
    migration. A plan written before ``message`` existed is read as recorded
    and the planner decides from it exactly what it decides from a current
    plan -- completion after ``commit_observed``, the K4 refusal before it --
    because no recovery path reads, parses or compares a plan's subject or
    message."""

    records_kwargs = {"attempts": (("error", True),) if commit else (), "commit": commit}
    current_root = tmp_path / "current"
    current_root.mkdir()
    current = plan_for(current_root, records_kwargs=records_kwargs)

    legacy_root = tmp_path / "legacy"
    legacy_root.mkdir()
    # Real writer, real framing; only the projection of this one payload
    # field is replaced, which is what produces genuinely old bytes on disk.
    monkeypatch.setattr(hop_journal, "commit_plan_to_data", lambda plan: dict(_LEGACY_COMMIT_PLAN_DATA))
    legacy_records = records_for(legacy_root, **records_kwargs)
    monkeypatch.undo()
    facts = hop_journal_facts(legacy_records, identity=IDENTITY)
    assert facts is not None and facts.commit_plan == _LEGACY_COMMIT_PLAN_DATA
    legacy = plan_for(legacy_root, records=legacy_records)

    assert current.plan == (PLAN_COMPLETE_ACCEPTED if commit else PLAN_REFUSE)
    if not commit:
        assert "(K4)" in current.reason
    assert (legacy.plan, legacy.reason, legacy.completing_head, legacy.next_attempt) == (
        current.plan, current.reason, current.completing_head, current.next_attempt,
    )


def test_no_hop_recovery_path_reads_a_commit_subject_or_message():
    """FTR-WFC-STRUCTURED-COMMIT-MESSAGES: Hop recovery compares no commit
    subject it did not compose -- it compares none at all. The planner and
    the facts projection never name a plan's ``subject`` or ``message`` and
    never ask Git for one (``--format``), so a composed message cannot change
    a recovery decision."""

    import inspect

    for function in (plan_hop_recovery, hop_journal_facts):
        source = inspect.getsource(function)
        for needle in ('"subject"', "'subject'", ".subject", '"message"', ".message", "--format"):
            assert needle not in source, (function.__name__, needle)


def test_a_marker_of_another_run_is_refused(tmp_path: Path):
    reason = _refusal(
        tmp_path, records_kwargs={"attempts": (("error", True),)},
        marker=marker(run_id="RUN-OTHER"),
    )
    assert "belongs to Run RUN-OTHER" in reason


def test_a_pending_run_without_its_marker_is_refused(tmp_path: Path):
    reason = _refusal(
        tmp_path, records_kwargs={"attempts": (("error", True),)}, marker=None,
    )
    assert "no dispatch marker" in reason


def test_an_unreadable_marker_is_refused_for_a_pending_run_and_ignored_elsewhere(
    tmp_path: Path,
):
    """A doubt this class owns, and only where it owns it: a Run the
    Coordinator left pending must not be acted on with an unreadable marker,
    while a checkout this class does not own keeps whatever handling it had
    before (the marker is read, and refused, by the paths that own it)."""

    records = records_for(tmp_path, attempts=(("error", True),))
    workflow, ready, charged = pending_shapes()
    error = "the dispatch marker is not readable: boom"

    pending_plan = plan_hop_recovery(
        charged, None, records, live(), workflow, marker_error=error,
    )
    assert pending_plan.plan == PLAN_REFUSE
    assert pending_plan.reason == error

    ready_plan = plan_hop_recovery(
        ready, None, records, live(), workflow, marker_error=error,
    )
    assert ready_plan.plan == PLAN_NONE
    assert not ready_plan.in_scope


def test_an_integrity_error_attempt_is_never_resumed(tmp_path: Path):
    """``integrity_error`` is the Coordinator's own machinery contradicting
    itself; plan 5.5 makes it a stop that this class never resumes."""

    records = records_for(tmp_path, attempts=(("not_run", True),))
    reason = _refusal(tmp_path, records=records)
    assert "integrity error" in reason


def test_a_spent_allowance_with_a_completed_attempt_reduces_rather_than_refusing(
    tmp_path: Path,
):
    """I12 and the plan's own rule: the count comes from durable
    ``evidence_attempt_started`` records, so no crash can reset it -- and
    when it is spent, the Hop is *reduced* with ``required_evidence_error``
    (today's terminal stop) from the recorded attempt, never asked again.

    Refusing here instead would leave a Hop pending with no path left to
    finish it, which is a dead end rather than fail-closed. Nothing is
    repeated: no command runs and no further attempt is opened.
    """

    records = records_for(
        tmp_path,
        attempts=tuple(("error", True) for _ in range(COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP)),
    )
    result = plan_for(tmp_path, records=records)

    assert result.plan == PLAN_COMPLETE_ACCEPTED
    assert result.next_attempt is None  # nothing would be run again.
    assert result.reusable_attempt == COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP
    assert result.reusable_outcome == EvidenceOutcome.INCONCLUSIVE.value
    assert "spent attempt allowance" in result.proven
    assert "reduces to the unchanged mechanical stop" in result.proven


def test_a_spent_allowance_with_nothing_to_reduce_from_is_refused_by_name(tmp_path: Path):
    """The other half: the allowance is spent *and* the last attempt is
    still open (its process died mid-sequence), so there is no completed
    attempt to reduce from and no attempt left to spend."""

    attempts = tuple(
        ("error", True) for _ in range(COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP - 1)
    ) + ((None, False),)
    records = records_for(tmp_path, attempts=attempts)
    reason = _refusal(tmp_path, records=records)

    assert f"allowance of {COORDINATOR_MAX_EVIDENCE_ATTEMPTS_PER_HOP} is spent" in reason
    assert "no completed attempt on the completing HEAD remains to reduce from" in reason


def test_a_conclusive_attempt_on_another_head_is_refused(tmp_path: Path):
    records = records_for(tmp_path, end_head=END_HEAD, attempts=(("pass", True),))
    other = []
    for record in records:
        if record.kind == "evidence_attempt_started":
            data = dict(record.data)
            data["head"] = "e" * 40
            record = replace(record, data=data)
        other.append(record)
    reason = _refusal(tmp_path, records=tuple(other))
    assert "not on the completing HEAD" in reason


def test_a_pre_hop_run_whose_head_is_not_the_markers_base_is_refused(tmp_path: Path):
    workflow, ready, _ = pending_shapes()
    records = records_for(tmp_path, attempts=(("error", True),))
    result = plan_hop_recovery(
        replace(ready, current_head="f" * 40), marker(), records, live(), workflow,
    )

    assert result.plan == PLAN_REFUSE
    assert "is not the marker's base" in result.reason


def test_a_pre_hop_run_with_the_wrong_charge_count_is_refused(tmp_path: Path):
    workflow, ready, _ = pending_shapes()
    records = records_for(tmp_path, attempts=(("error", True),))
    result = plan_hop_recovery(
        replace(ready, hop_used=1, hop_limit=5), marker(sequence=1), records, live(), workflow,
    )

    assert result.plan == PLAN_REFUSE
    assert "charged Hops" in result.reason


def test_a_charged_hop_the_run_does_not_record_as_pending_is_refused(tmp_path: Path):
    """The one state a careless resume could produce: the Hop charged and
    unreduced, but the Run at a dispatch boundary. Nothing may be dispatched
    and nothing may be completed from it without a human looking."""

    workflow, ready, charged = pending_shapes()
    records = records_for(tmp_path, attempts=(("error", True),))
    stranded = replace(charged, status=RunStatus.READY, stop_reason=None, human_question=None)
    result = plan_hop_recovery(stranded, marker(), records, live(), workflow)

    assert result.plan == PLAN_REFUSE
    assert "already charged but the Run does not record it as pending" in result.reason


def test_no_hop_budget_for_the_accepted_invocation_is_refused(tmp_path: Path):
    workflow, ready, _ = pending_shapes()
    records = records_for(tmp_path, attempts=(("error", True),))
    result = plan_hop_recovery(
        replace(ready, hop_limit=0), marker(), records, live(), workflow,
    )

    assert result.plan == PLAN_REFUSE
    assert "no Hop budget remains" in result.reason


def test_every_prefix_of_the_record_sequence_plans_safely(tmp_path: Path):
    """The property the plan's own "being pure, the planner can be tested
    over every prefix" asks for -- and the shape a torn last record leaves,
    since a dropped tail *is* a prefix.

    For every prefix: the plan is one of the closed set; it is
    ``complete_accepted`` only where a record names the Git state and the
    accepted result is there; and it never reports a refusal with a
    completing HEAD or a proven statement attached.
    """

    records = records_for(tmp_path, attempts=(("error", True),))
    workflow, ready, charged = pending_shapes()
    seen = set()
    for length in range(len(records) + 1):
        prefix = records[:length]
        for run in (ready, charged):
            result = plan_hop_recovery(run, marker(), prefix, live(), workflow)
            assert result.plan in {
                PLAN_NONE, PLAN_FINISH_REDUCED, PLAN_CHARGE_UNCERTAIN,
                PLAN_COMPLETE_ACCEPTED, PLAN_REFUSE,
            }
            seen.add((length, run.status.value, result.plan))
            if result.plan == PLAN_COMPLETE_ACCEPTED:
                # Only a prefix that already contains `commit_observed` can
                # ever be completable, because the commit state must be one
                # a record names (K4).
                assert any(record.kind == "commit_observed" for record in prefix)
                assert result.completing_head == END_HEAD
                assert result.facts is not None
            else:
                assert result.completing_head is None
            if result.plan == PLAN_REFUSE:
                assert result.reason and result.proven is None

    # The two stages that matter are actually exercised: a prefix with only
    # the acceptance record refuses (the commit is unnamed), and the full
    # sequence completes.
    assert (1, "ready", PLAN_REFUSE) in seen
    assert (len(records), "reconcile_required", PLAN_COMPLETE_ACCEPTED) in seen


# --------------------------------------------------------------------------
# The classification itself: one vocabulary, two readers.
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "statuses,integrity,planned,expected",
    [
        ((), False, 0, EvidenceOutcome.NOT_REQUIRED),
        (("pass",), False, 1, EvidenceOutcome.PASSED),
        (("pass", "pass"), False, 2, EvidenceOutcome.PASSED),
        (("pass",), False, 2, EvidenceOutcome.INCONCLUSIVE),
        (("fail",), False, 1, EvidenceOutcome.FAILED),
        (("error",), False, 1, EvidenceOutcome.INCONCLUSIVE),
        (("not_run",), False, 1, EvidenceOutcome.INTEGRITY_ERROR),
        (("pass",), True, 1, EvidenceOutcome.INTEGRITY_ERROR),
        (("fail",), True, 1, EvidenceOutcome.INTEGRITY_ERROR),
        ((), False, 1, EvidenceOutcome.INCONCLUSIVE),
    ],
)
def test_the_verdict_vocabulary_over_every_shape(statuses, integrity, planned, expected):
    assert evidence_outcome(
        statuses, integrity_error=integrity, planned_command_count=planned
    ) is expected


def test_the_journal_side_and_observation_side_classifications_agree(tmp_path: Path):
    """One implementation, two projections: a recorded attempt and the live
    Observations of the same attempt must classify identically."""

    from workflow_coordinator.evidence import observed_evidence_outcome

    commands = prepared_evidence(tmp_path, ("tests",))
    for status in ("pass", "fail", "error", "not_run"):
        observations = (simulated_observation(commands["tests"], status=status),)
        records = records_for(
            tmp_path / status, attempts=((status, True),),
        )
        facts = hop_journal_facts(records, identity=IDENTITY)
        assert facts.last_attempt.outcome == observed_evidence_outcome(
            observations, (), planned_command_count=1,
        ).value


def test_a_boundary_validation_error_recorded_with_an_observation_is_an_integrity_error(
    tmp_path: Path,
):
    records = records_for(tmp_path, attempts=(("pass", True),))
    flagged = []
    for record in records:
        if record.kind == "evidence_command_observed":
            data = dict(record.data)
            data["boundary_error"] = "malformed trusted evidence: timeout mismatch"
            record = replace(record, data=data)
        flagged.append(record)
    facts = hop_journal_facts(tuple(flagged), identity=IDENTITY)

    assert facts.last_attempt.integrity_error is True
    assert facts.last_attempt.outcome == EvidenceOutcome.INTEGRITY_ERROR.value


def test_hop_journal_facts_is_none_for_a_hop_that_owns_no_record(tmp_path: Path):
    records = records_for(tmp_path, attempts=(("pass", True),))
    other = HopIdentity(run_id="RUN-1", hop_id="H002", sequence=2, invocation_id="INV-2")

    assert hop_journal_facts(records, identity=other) is None
