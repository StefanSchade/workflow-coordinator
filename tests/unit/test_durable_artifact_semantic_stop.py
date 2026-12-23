"""QW3: a semantic stop is not preempted by the durable-artifact rule it forbids.

``docs/backlog/BUG-WFC-DURABLE-ARTIFACT-SEMANTIC-STOP-CONTRADICTION.adoc``
records the contradiction. For a ``durable_artifact: required`` phase the Hop
prompt tells the agent that a ``requires_human``, ``escalation`` or
``scope_changed`` disposition *must not* supply a CommitIntent
(``permitted_intent`` in ``vertical.run_one_hop`` refuses it), while the
post-acceptance check demanded one: the agent that complied was stopped with
``mechanical_preemption:required durable artifact has no CommitIntent`` and the
semantic stop it had raised was demoted to a side field. The Findings it
returned were never applied, so the Run reported none.

The remedy these tests pin has two parts:

* C1 -- the missing-CommitIntent anomaly yields to exactly the dispositions
  ``permitted_intent`` refuses, so the Run stops with its own reason;
* C2 -- the Findings the stopped result proposed are recorded on the Run as
  *observation only* (``Run.proposed_findings``), never as ledger state.

Everything here is offline: the agent is a fixture adapter, no provider runs.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from workflow_coordinator.adapter import AgentExecutionOutcome
from workflow_coordinator.frontdoor import audit as audit_module
from workflow_coordinator.frontdoor import lifecycle as lifecycle_module
from workflow_coordinator.frontdoor.report import build_report, render_report_text
from workflow_coordinator.model import (
    DurableArtifact,
    Finding,
    FindingState,
    ProposedFinding,
    RunStatus,
)
from workflow_coordinator import model
from workflow_coordinator.persistence import checkpoint_projection, write_run_snapshot
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.serialization import ValidationError, load_run, run_from_json, run_to_json
from workflow_coordinator.vertical import run_one_hop
from tests.fixtures.bp6 import archive_builder
from tests.support import phase, profile, route, run_for
# The recorded-checkout harness of the mechanical-recovery lifecycle suite,
# reused for ``wfc status`` (fixtures are looked up by name).
from tests.unit.test_mechanical_recovery_lifecycle import _clear_fake_engine_env, _restore_engine_command, _run_json_path, _run_with_fake_engine, evidence_path, repository as consumer_repository, state_home  # noqa: F401

pytestmark = pytest.mark.ftr("FTR-AGENT-WORKFLOW-COORDINATOR-P5")

ANOMALY = "required durable artifact has no CommitIntent"
ARTIFACT = "review/report.md"

# The three blocking Findings of the historical case (RW1-H002): the escalated
# Broad Review returned each with ``blocking: true`` / ``proposed_state: open``.
HISTORICAL_FINDINGS = [
    {
        "finding_id": None,
        "invariant": f"Historical invariant number {number} must hold.",
        "blocking": True,
        "proposed_state": "open",
        "evidence_refs": [f"observation-{number}"],
    }
    for number in (1, 2, 3)
]
ESCALATION = {"kind": "prerequisite", "question": "Which baseline is authoritative?"}


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(("git", "init", str(repo)), check=True, capture_output=True)
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "config", "user.name", "Fixture")
    (repo / "payload.txt").write_text("baseline\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "test: baseline")
    return repo


def gate_review(*, durable: DurableArtifact = DurableArtifact.REQUIRED):
    return profile({
        "review": replace(
            phase(
                {"correct": route("goto", "correct"), "accept": route("complete")},
                review="gate",
            ),
            authorized_scope=(ARTIFACT,),
            durable_artifact=durable,
            evidence=(),
        ),
        "correct": replace(
            phase({"done": route("complete")}), authorized_scope=("payload.txt",),
        ),
    })


class ResultAdapter:
    """Return one fixed structured result, projected onto the phase's contract."""

    def __init__(self, result_value: dict, mutate=None):
        self.result_value = result_value
        self.mutate = mutate

    def execute(self, request):
        if self.mutate:
            self.mutate(request.repository)
        value = dict(self.result_value)
        outcome = value.pop("outcome")
        kind = request.result_contract_kind.value
        if kind == "work-result":
            value["status"] = outcome
        elif kind == "review-verdict":
            value["verdict"] = "accept" if outcome == "completed" else outcome
        else:
            value["outcome"] = outcome
        envelope = {
            "schema_version": 1,
            "run_id": request.invocation.run_id,
            "hop_id": request.invocation.hop_id,
            "invocation_id": request.invocation.invocation_id,
            "result": value,
        }
        return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")


def result_value(
    *,
    outcome="changes_required",
    route_key="correct",
    requires_human=False,
    escalation=None,
    scope_changed=False,
    findings=(),
    commit_intent=None,
):
    return {
        "schema_version": 1,
        "outcome": outcome,
        "requested_route": route_key,
        "scope_changed": scope_changed,
        "requires_human": requires_human,
        "escalation": escalation,
        "findings": list(findings),
        "claimed_commits": [],
        "commit_intent": commit_intent,
        "evidence_refs": [],
        "summary": "fixture",
    }


def seeded_run(workflow, baseline: str):
    """A Run whose authoritative ledger already holds one open blocking Finding."""

    ledger = (
        Finding(
            finding_id="F001",
            invariant="A previously accepted invariant.",
            blocking=True,
            state=FindingState.OPEN,
            introduced_by_hop="H000",
            changed_by_hop="H000",
            evidence_refs=("earlier",),
            disposition="open",
        ),
    )
    return replace(run_for(workflow, budget=3), current_head=baseline, findings=ledger)


def run_hop(repository: Path, adapter, *, workflow=None, durable=(ARTIFACT,)):
    workflow = workflow or gate_review()
    baseline = git(repository, "rev-parse", "HEAD")
    run = seeded_run(workflow, baseline)
    vertical = run_one_hop(
        run, workflow, repository, adapter,
        {"worker": PromptComponent("worker", "worker", baseline, "worker"),
         "testing": PromptComponent("testing", "testing", baseline, "testing")},
        agent_operating_contract=load_agent_operating_contract(),
        persona="fixture persona", task_payload="task", invocation_id="INV-1",
        durable_artifacts=durable,
    )
    return run, vertical


def test_historical_gate_review_escalation_stops_with_its_own_reason(repository):
    """RW1-H002: gate review, durable required, escalation, three blockers, no intent."""

    before, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION, findings=HISTORICAL_FINDINGS,
    )))
    stopped = vertical.reduction.run

    assert stopped.status is RunStatus.AWAITING_HUMAN
    assert stopped.stop_reason == "mechanical_preemption:human_authority:prerequisite"
    assert stopped.human_question == ESCALATION["question"]
    assert stopped.semantic_stop is not None
    assert stopped.semantic_stop.kind == "prerequisite"
    assert stopped.semantic_stop.question == ESCALATION["question"]
    assert stopped.semantic_stop.source_hop_id == "H001"
    assert ANOMALY not in stopped.anomalies
    assert stopped.anomalies == ()
    # The Hop is charged and recorded exactly once; nothing was committed.
    assert stopped.hop_used == len(stopped.hops) == 1
    assert stopped.hops[0].actual_commits == ()

    # C2: the three blockers are visible as observation ...
    assert [item.blocking for item in stopped.proposed_findings] == [True, True, True]
    assert [item.invariant for item in stopped.proposed_findings] == [
        item["invariant"] for item in HISTORICAL_FINDINGS
    ]
    assert [item.evidence_refs for item in stopped.proposed_findings] == [
        ("observation-1",), ("observation-2",), ("observation-3",),
    ]
    # ... and the authoritative ledger is untouched: no Finding ID was allocated
    # and no Finding delta was recorded for the Hop.
    assert stopped.findings == before.findings
    assert stopped.hops[0].finding_delta_ids == ()


@pytest.mark.parametrize("outcome, route_key", [
    ("completed", "accept"),
    ("changes_required", "correct"),
])
@pytest.mark.parametrize("disposition, reason, has_semantic_stop", [
    ({"requires_human": True}, "mechanical_preemption:human_authority", True),
    ({"escalation": ESCALATION}, "mechanical_preemption:human_authority:prerequisite", True),
    ({"scope_changed": True}, "mechanical_preemption:scope_changed", False),
])
def test_each_forbidding_disposition_stops_with_its_own_reason_not_the_anomaly(
    repository, outcome, route_key, disposition, reason, has_semantic_stop,
):
    before, vertical = run_hop(repository, ResultAdapter(result_value(
        outcome=outcome, route_key=route_key, findings=HISTORICAL_FINDINGS, **disposition,
    )))
    stopped = vertical.reduction.run

    assert stopped.status is RunStatus.AWAITING_HUMAN
    assert stopped.stop_reason == reason
    assert ANOMALY not in " ".join(stopped.anomalies)
    assert stopped.anomalies == ()
    assert (stopped.semantic_stop is not None) is has_semantic_stop
    if has_semantic_stop:
        assert stopped.semantic_stop.source_hop_id == "H001"
    # The proposed Findings are recorded as observation only.
    assert len(stopped.proposed_findings) == 3
    assert all(isinstance(item, model.ProposedFinding) for item in stopped.proposed_findings)
    assert all(item.blocking for item in stopped.proposed_findings)
    # The ledger is byte-identical to what it was before the Hop.
    assert stopped.findings == before.findings
    assert [finding.finding_id for finding in stopped.findings] == ["F001"]
    assert stopped.hops[0].finding_delta_ids == ()


def test_semantic_stop_keeps_its_pre_existing_recovery_classification(repository):
    """The stop is the ordinary open semantic stop: nothing here is auto-recoverable."""

    from workflow_coordinator.reducer import diagnose_mechanical_recovery_eligibility

    _, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION, findings=HISTORICAL_FINDINGS,
    )))
    anomaly, refusal = diagnose_mechanical_recovery_eligibility(vertical.reduction.run)
    assert anomaly is None
    assert refusal == "the Run has an open semantic stop"


@pytest.mark.parametrize("outcome, route_key", [
    ("completed", "accept"),
    ("changes_required", "correct"),
])
def test_class_b_omission_without_any_flag_still_stops_with_the_anomaly(
    repository, outcome, route_key,
):
    """Intent was admissible and the agent supplied none: still the anomaly."""

    _, vertical = run_hop(repository, ResultAdapter(result_value(
        outcome=outcome, route_key=route_key, findings=HISTORICAL_FINDINGS,
    )))
    stopped = vertical.reduction.run

    assert stopped.status is RunStatus.AWAITING_HUMAN
    assert ANOMALY in stopped.stop_reason
    assert ANOMALY in stopped.anomalies
    assert stopped.semantic_stop is None
    # Nothing was escalated, so nothing is recorded as a proposal.
    assert stopped.proposed_findings == ()


@pytest.mark.parametrize("disposition", [
    {"requires_human": True},
    {"escalation": ESCALATION},
    {"scope_changed": True},
])
def test_horn_two_a_commit_intent_with_a_forbidding_disposition_is_still_refused(
    repository, disposition,
):
    intent = {"paths": [ARTIFACT], "subject": "docs(workflow): review artifact"}
    _, vertical = run_hop(repository, ResultAdapter(
        result_value(commit_intent=intent, **disposition),
        mutate=lambda repo: (repo / "review").mkdir(exist_ok=True) or (repo / ARTIFACT).write_text("report\n"),
    ))
    stopped = vertical.reduction.run

    assert stopped.status is RunStatus.AWAITING_HUMAN
    assert "commit intent is not permitted for this result disposition" in (stopped.stop_reason or "")
    assert stopped.hops[0].actual_commits == ()


def test_the_other_durable_artifact_anomalies_are_not_weakened(repository):
    """A phase with no declared path is still a configuration anomaly under escalation."""

    _, vertical = run_hop(
        repository,
        ResultAdapter(result_value(requires_human=True, escalation=ESCALATION)),
        durable=(),
    )
    stopped = vertical.reduction.run
    assert "required durable artifact has no declared path" in stopped.anomalies
    assert "required durable artifact has no declared path" in (stopped.stop_reason or "")

    # And a non-required phase is unaffected by the predicate altogether.
    _, vertical = run_hop(
        repository,
        ResultAdapter(result_value(requires_human=True, escalation=ESCALATION)),
        workflow=gate_review(durable=DurableArtifact.NONE),
        durable=(),
    )
    assert vertical.reduction.run.stop_reason == "mechanical_preemption:human_authority:prerequisite"


def test_a_stop_without_proposed_findings_serializes_byte_identically(repository):
    """C2 adds no key and no byte to a Run that proposed nothing."""

    _, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION, findings=(),
    )))
    stopped = vertical.reduction.run
    assert stopped.proposed_findings == ()
    text = run_to_json(stopped)
    assert "proposed_findings" not in json.loads(text)
    # (A schema-2 Run does not persist ``requested_route``, so whole-Run
    # equality is not the property; the bytes are.)
    assert run_from_json(text).proposed_findings == ()
    assert run_to_json(run_from_json(text)) == text


def test_proposed_findings_round_trip_and_are_closed_on_the_wire(repository):
    _, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION, findings=HISTORICAL_FINDINGS,
    )))
    stopped = vertical.reduction.run
    text = run_to_json(stopped)
    document = json.loads(text)
    assert document["proposed_findings"] == [
        {"invariant": item["invariant"], "blocking": True, "evidence_refs": item["evidence_refs"]}
        for item in HISTORICAL_FINDINGS
    ]
    # Observation only: no ledger key (an ID, a state) leaks into the entries.
    assert all(set(entry) == {"invariant", "blocking", "evidence_refs"}
               for entry in document["proposed_findings"])
    assert run_from_json(text).proposed_findings == stopped.proposed_findings
    assert run_to_json(run_from_json(text)) == text

    for broken in (
        {"invariant": "x", "blocking": True, "evidence_refs": [], "finding_id": "F009"},
        {"invariant": "x", "blocking": "yes", "evidence_refs": []},
        {"invariant": "", "blocking": True, "evidence_refs": []},
        {"invariant": "x", "blocking": True},
    ):
        corrupted = dict(document, proposed_findings=[broken])
        with pytest.raises(ValidationError):
            run_from_json(json.dumps(corrupted))

    # A version-1 Run has no observation field at all.
    v1 = dict(document, schema_version=1)
    v1.pop("semantic_stop")
    v1.pop("successor_provenance")
    with pytest.raises(ValidationError):
        run_from_json(json.dumps(v1))


def test_checkpoint_projects_proposed_findings_only_when_there_are_some(repository):
    _, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION, findings=HISTORICAL_FINDINGS,
    )))
    profile_ = gate_review()
    state = checkpoint_projection(vertical.reduction.run, profile_)["state"]
    assert [entry["blocking"] for entry in state["proposed_findings"]] == [True, True, True]

    _, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION,
    )))
    assert "proposed_findings" not in checkpoint_projection(vertical.reduction.run, profile_)["state"]


def audit_for(run_document: dict) -> dict:
    """The audit mapping ``build_report`` consumes, for an awaiting-human Run."""

    return {
        "schema": "wfc.audit/1",
        "attempt_id": "attempt",
        "run": {
            "run_id": run_document["run_id"],
            "work_item_id": run_document["work_item_id"],
            "status": run_document["status"],
            "stop_reason": run_document["stop_reason"],
            "hops_used": run_document["hop_used"],
            "hop_limit": run_document["hop_limit"],
            "human_question_present": run_document["human_question"] is not None,
            "semantic_stop_present": run_document.get("semantic_stop") is not None,
        },
        "governance": None,
        "hops": [],
        "findings": [],
        "limits": [],
        "proposed_findings": run_document.get("proposed_findings", []),
    }


def test_the_operator_report_never_reads_none_open_while_blockers_were_proposed(repository):
    _, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION, findings=HISTORICAL_FINDINGS,
    )))
    document = json.loads(run_to_json(vertical.reduction.run))

    report = build_report(audit_for(document))
    assert report["findings_open_blocking"] == []
    assert len(report["findings_proposed"]) == 3
    text = render_report_text(report)
    assert "findings    none open" not in text
    assert "proposed (observation only, not ledger state)" in text
    assert "blocking: Historical invariant number 1 must hold." in text
    assert "stop reason mechanical_preemption:human_authority:prerequisite" in text


def test_the_operator_report_is_unchanged_without_proposed_findings(repository):
    _, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION,
    )))
    document = json.loads(run_to_json(vertical.reduction.run))
    audit = audit_for(document)
    audit.pop("proposed_findings")

    report = build_report(audit)
    assert "findings_proposed" not in report
    text = render_report_text(report)
    assert "findings    none open" in text
    assert "proposed" not in text


# ---------------------------------------------------------------------------
# F001 of the broad review: the producer side of the report and status seam.
#
# ``build_report`` reads the top-level ``proposed_findings`` key of the closed
# ``wfc.audit/1`` projection; the two report tests above hand-build an audit
# that carries it. The tests below drive the *real* producer, ``project_audit``,
# from a Run document the reducer wrote, and ``wfc status`` from a real
# checkout, so the seam is pinned on both sides.
# ---------------------------------------------------------------------------


def attempt_carrying(tmp_path: Path, document: dict) -> Path:
    """An archived attempt whose ``run.json`` also carries the Run's proposals."""

    attempt_dir = archive_builder.build_attempt(
        tmp_path, status="awaiting_human", stop_reason=document["stop_reason"],
        human_question=document["human_question"], semantic_stop=document["semantic_stop"],
    )
    [run_path] = attempt_dir.glob("run/checkouts/*/run.json")
    run_document = json.loads(run_path.read_text(encoding="utf-8"))
    if "proposed_findings" in document:
        run_document["proposed_findings"] = document["proposed_findings"]
    run_path.write_text(json.dumps(run_document), encoding="utf-8")
    return attempt_dir


def stopped_document(repository: Path, *, findings=HISTORICAL_FINDINGS) -> dict:
    _, vertical = run_hop(repository, ResultAdapter(result_value(
        requires_human=True, escalation=ESCALATION, findings=findings,
    )))
    return json.loads(run_to_json(vertical.reduction.run))


def test_the_audit_projection_carries_the_proposed_findings_by_explicit_key(repository, tmp_path):
    document = stopped_document(repository)
    audit = audit_module.project_audit(attempt_carrying(tmp_path, document))

    assert audit["proposed_findings"] == [
        {"invariant": item["invariant"], "blocking": True, "evidence_refs": item["evidence_refs"]}
        for item in HISTORICAL_FINDINGS
    ]
    # Observation only: no ledger identity or state crosses into the audit.
    assert all(
        set(entry) == {"invariant", "blocking", "evidence_refs"} for entry in audit["proposed_findings"]
    )
    assert audit["findings"] == []
    assert "proposed_findings" in audit_module._TOP_KEYS


def test_the_real_audit_makes_the_report_and_never_reads_none_open(repository, tmp_path):
    """The seam end to end: Run document -> project_audit -> build_report -> text."""

    document = stopped_document(repository)
    audit = audit_module.project_audit(attempt_carrying(tmp_path, document))

    report = build_report(audit)
    assert report["findings_open_blocking"] == []
    assert [item["blocking"] for item in report["findings_proposed"]] == [True, True, True]
    text = render_report_text(report)
    assert "findings    none open" not in text
    assert "proposed (observation only, not ledger state): 3, 3 blocking" in text
    assert "blocking: Historical invariant number 2 must hold." in text


def test_an_audit_without_proposed_findings_has_no_such_key_and_is_byte_identical(repository, tmp_path):
    document = stopped_document(repository, findings=())
    assert "proposed_findings" not in document

    absent = audit_module.project_audit(attempt_carrying(tmp_path / "absent", document))
    assert "proposed_findings" not in absent

    # An explicitly empty list in the source document projects to the same bytes.
    explicit = audit_module.project_audit(
        attempt_carrying(tmp_path / "empty", dict(document, proposed_findings=[]))
    )
    assert audit_module.render_audit_json(explicit) == audit_module.render_audit_json(absent)


def test_the_projection_is_default_deny_on_malformed_proposals(repository, tmp_path):
    document = stopped_document(repository)
    document["proposed_findings"] = [
        {"invariant": "Kept.", "blocking": True, "evidence_refs": ["ref", 7],
         "finding_id": "F099", "state": "open"},
        {"invariant": 3, "blocking": True, "evidence_refs": []},
        "not a mapping",
        {"invariant": "Not a bool.", "blocking": "yes", "evidence_refs": []},
    ]
    audit = audit_module.project_audit(attempt_carrying(tmp_path, document))

    assert audit["proposed_findings"] == [
        {"invariant": "Kept.", "blocking": True, "evidence_refs": ["ref"]},
        {"invariant": "Not a bool.", "blocking": False, "evidence_refs": []},
    ]


def test_free_text_the_privacy_guard_would_refuse_is_withheld_not_an_archive_refusal(repository, tmp_path):
    """An agent's sentence must never decide whether a Run can be archived."""

    document = stopped_document(repository)
    document["proposed_findings"] = [{
        "invariant": "See https://example.invalid/private/thing for the claim.",
        "blocking": True,
        "evidence_refs": ["git@example.invalid:owner/repo.git", "docs/ok.adoc:3"],
    }]
    audit = audit_module.project_audit(attempt_carrying(tmp_path / "remote", document))

    [entry] = audit["proposed_findings"]
    assert entry["blocking"] is True
    assert "example.invalid" not in json.dumps(audit)
    assert entry["evidence_refs"][-1] == "docs/ok.adoc:3"

    # A caller-supplied private string is withheld the same way.
    document["proposed_findings"] = [
        {"invariant": "Secret-token-xyz leaked.", "blocking": False, "evidence_refs": []},
    ]
    audit = audit_module.project_audit(
        attempt_carrying(tmp_path / "private", document), private_strings=("Secret-token-xyz",),
    )
    assert "Secret-token-xyz" not in json.dumps(audit)
    assert audit["proposed_findings"][0]["blocking"] is False


# --- ``wfc status`` ---------------------------------------------------------


@pytest.fixture
def stopped_checkout(consumer_repository, tmp_path, state_home):  # noqa: F811 -- pytest fixture parameters
    """A classified checkout whose Run stopped and recorded the given proposals."""

    def build(proposals: tuple[ProposedFinding, ...]):
        result = _run_with_fake_engine(consumer_repository, tmp_path, "mechanical_awaiting_human")
        run_path = _run_json_path(result)
        write_run_snapshot(run_path, replace(load_run(run_path), proposed_findings=proposals))
        return consumer_repository

    return build


def status_output(repository: Path, capsys) -> str:
    capsys.readouterr()
    assert lifecycle_module.cmd_status(["--repository", str(repository)]) == 0
    return capsys.readouterr().out


def test_wfc_status_prints_the_proposed_findings_count_and_blocking_flags(stopped_checkout, capsys):
    repository = stopped_checkout((
        ProposedFinding("First blocker must hold.", True, ("ref-1",)),
        ProposedFinding("A note, not blocking.", False, ()),
        ProposedFinding("Second blocker must hold.", True, ("ref-2", "ref-3")),
    ))
    out = status_output(repository, capsys)

    assert "PROPOSED FINDINGS (observation only, not ledger state): 3, 2 blocking" in out
    assert "blocking: First blocker must hold." in out
    assert "non-blocking: A note, not blocking." in out
    assert "blocking: Second blocker must hold." in out


def test_wfc_status_is_unchanged_for_a_run_without_proposed_findings(stopped_checkout, capsys):
    out = status_output(stopped_checkout(()), capsys)
    assert "PROPOSED FINDINGS" not in out
    assert "proposed" not in out.lower()


def test_wfc_status_never_prints_a_control_character_from_agent_text(stopped_checkout, capsys):
    repository = stopped_checkout((ProposedFinding("Line one\nFAKE: forged\x1b[31m line", True, ()),))
    out = status_output(repository, capsys)

    assert "\x1b" not in out
    assert "\nFAKE: forged" not in out
    assert "Line one FAKE: forged" in out
