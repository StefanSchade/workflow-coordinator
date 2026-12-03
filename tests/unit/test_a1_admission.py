"""Pure bounded tests for carve-out A1 cross-document admission."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from workflow_coordinator.model import (
    EvidenceCommand,
    RepositoryPolicy,
    ResultContractKind,
    WorkItem,
    WorkflowRole,
    select_result_contract,
)
from workflow_coordinator.operator import (
    OperatorPreflightError,
    _admit_a1,
    _admit_evidence_disposition,
)
from workflow_coordinator.serialization import workflow_profile_from_yaml
from tests.support import phase, profile, route, run_for

pytestmark = pytest.mark.ftr("FTR-AGENT-WORKFLOW-COORDINATOR-P5")


def work_item(scope=("src/pkg/file.py",), *, hops=2):
    return WorkItem(
        2,
        "WI-A1",
        "fixture",
        "docs/ai_info/workflow/profile.yml",
        "repo",
        scope,
        "work",
        hops,
        {WorkflowRole.WORKER: "fixture worker"},
    )


def workflow(scope=("src/pkg/file.py",)):
    selected = replace(
        phase({"done": route("complete")}),
        authorized_scope=scope,
        evidence=(),
    )
    return profile({"work": selected})


def policy(
    *,
    governance=("docs/ai_info",),
    ceiling=("src/pkg",),
    hops=2,
):
    return RepositoryPolicy(
        3,
        "policy-a1",
        "r2",
        ("repo",),
        governance,
        ceiling,
        hops,
        ("edit", "commit"),
        {"tests": EvidenceCommand(("git", "--version"), 10)},
    )


def test_a1_admits_multiple_governing_files_exact_ceilings_and_equal_hops():
    _admit_a1(
        work_item(),
        workflow(),
        policy(ceiling=("src/pkg/file.py",)),
        (
            "docs/ai_info/workflow/work.yml",
            "docs/ai_info/workflow/profile.yml",
            "docs/ai_info/workflow/policy.yml",
            "docs/ai_info/workflow/components.yml",
            "docs/ai_info/workflow/task.txt",
            "docs/ai_info/components/worker.txt",
        ),
    )


def test_evidence_disposition_admission_requires_an_explicit_gate_disposition():
    worker_with_evidence = replace(workflow().phases["work"], evidence=("tests",))
    with pytest.raises(OperatorPreflightError, match="no evidence_failure_route"):
        _admit_evidence_disposition(profile({"work": worker_with_evidence}))

    advisory = phase({"accept": route("complete")}, role="independent_reviewer", review="advisory")
    advisory_with_evidence = replace(advisory, evidence=("tests",))
    with pytest.raises(OperatorPreflightError, match="not a gate review"):
        _admit_evidence_disposition(profile({"work": advisory_with_evidence}))

    gate = phase({"accept": route("complete"), "correct": route("goto", "work")}, role="independent_reviewer", review="gate")
    gate_with_evidence = replace(gate, evidence=("tests",))
    with pytest.raises(OperatorPreflightError, match="no failed_evidence_route"):
        _admit_evidence_disposition(profile({"work": gate_with_evidence}))

    for disposition in ("correct", "ask"):
        routes = {"accept": route("complete"), "correct": route("goto", "work")}
        if disposition == "ask":
            from workflow_coordinator.model import Route, RouteEffect
            routes["ask"] = Route(RouteEffect.AWAIT_HUMAN, question="Choose next action.")
        selected = replace(
            gate_with_evidence,
            routes=routes,
            review=replace(gate_with_evidence.review, failed_evidence_route=disposition),
        )
        _admit_evidence_disposition(profile({"work": selected}))

    _admit_evidence_disposition(workflow())


def test_evidence_disposition_admission_admits_the_reviewless_worker_evidence_failure_route_shape():
    worker_with_route = replace(
        workflow().phases["work"],
        evidence=("tests",),
        routes={"done": route("complete"), "repair": route("goto", "work")},
        evidence_failure_route="repair",
    )
    _admit_evidence_disposition(profile({"work": worker_with_route}))


@pytest.mark.historical_governance
def test_evidence_disposition_admission_accepts_the_successful_p2_profile():
    profile_path = (
        Path(__file__).parents[2]
        / "governance/self-development/projected-result-contracts-p2-integration-completion-profile.yaml"
    )
    _admit_evidence_disposition(workflow_profile_from_yaml(profile_path.read_text()))


def test_closed_terminal_worker_shape_is_the_only_reviewless_evidence_exception():
    selected = replace(
        phase({"accept": route("complete")}),
        modifier_components=("simple-self-check",),
        repository_policy_components=(),
        evidence=("task-check",),
    )
    admitted = profile({"implement": selected})

    _admit_evidence_disposition(admitted)
    assert select_result_contract(admitted, selected, run_for(admitted)) is ResultContractKind.GENERIC_ROUTING_RESULT

    # The shape is identified structurally, never by the declared evidence
    # command names or their number: an ordered evidence sequence is the
    # Commission's own declaration (FTR-WFC-EVIDENCE-COMMAND-SEQUENCE, Design
    # decision (a)). Both of these are the same admitted shape as `selected`.
    for named in (
        replace(selected, evidence=("other",)),
        replace(selected, evidence=("lint", "format-check", "task-check")),
    ):
        same_shape = profile({"implement": named})
        _admit_evidence_disposition(same_shape)
        assert select_result_contract(same_shape, named, run_for(same_shape)) is ResultContractKind.GENERIC_ROUTING_RESULT

    invalid = (
        replace(selected, routes={"accept": route("goto", "implement")}),
        replace(selected, routes={"accept": route("complete", supervisor=True)}),
        replace(selected, routes={"accept": route("await_human")}),
        replace(selected, routes={"accept": route("complete"), "again": route("complete")}),
        replace(selected, modifier_components=()),
        replace(selected, routes={"stop": route("complete")}),
    )
    for candidate in invalid:
        rejected = profile({"implement": candidate})
        with pytest.raises(OperatorPreflightError, match="no evidence_failure_route"):
            _admit_evidence_disposition(rejected)
        assert select_result_contract(rejected, candidate, run_for(rejected)) is ResultContractKind.WORK_RESULT

    # What the exact ``("task-check",)`` tuple also carried, and what the
    # structural predicate keeps: an *ungated* single-phase self-check Worker
    # is not this shape. Admission tolerates it (it requires nothing of a
    # phase without evidence), but it runs under the Worker result contract.
    ungated = replace(selected, evidence=())
    ungated_profile = profile({"implement": ungated})
    _admit_evidence_disposition(ungated_profile)
    assert select_result_contract(ungated_profile, ungated, run_for(ungated_profile)) is ResultContractKind.WORK_RESULT

    extra_phase = profile({"implement": selected, "other": replace(selected, evidence=())})
    with pytest.raises(OperatorPreflightError, match="no evidence_failure_route"):
        _admit_evidence_disposition(extra_phase)


@pytest.mark.parametrize(
    ("phase_scope", "work_scope", "ceiling"),
    [
        (("src/pkg/file.py",), ("src/pkg/file.py",), ("src/pkg",)),
        (("docs/ai_info_extra/x",), ("docs/ai_info_extra/x",), ("docs/ai_info_extra",)),
        ((), (), ("src/read-only-boundary",)),
    ],
    ids=["sibling-phase", "sibling-prefix", "read-only-empty-scope"],
)
def test_a1_admits_sibling_and_read_only_topologies(phase_scope, work_scope, ceiling):
    _admit_a1(
        work_item(work_scope),
        workflow(phase_scope),
        policy(ceiling=ceiling),
        ("docs/ai_info/work.yml",),
    )


def test_a1_admits_nonexistent_governance_path_lexically():
    _admit_a1(
        work_item(),
        workflow(),
        policy(governance=("future/governance",)),
        ("future/governance/not-created-yet.txt",),
    )


def test_a1_rejects_governing_input_outside_every_governance_path():
    with pytest.raises(OperatorPreflightError, match="outside repository policy"):
        _admit_a1(work_item(), workflow(), policy(), ("outside/task.txt",))


@pytest.mark.parametrize(
    "phase_scope",
    [
        ("docs/ai_info",),
        ("docs",),
        ("docs/ai_info/workflows",),
    ],
    ids=["equal", "phase-ancestor", "phase-descendant"],
)
def test_a1_rejects_symmetric_phase_governance_overlap(phase_scope):
    with pytest.raises(OperatorPreflightError, match="authorized_scope overlaps"):
        _admit_a1(
            work_item(phase_scope),
            workflow(phase_scope),
            policy(ceiling=("docs",)),
            ("docs/ai_info/work.yml",),
        )


@pytest.mark.parametrize("scope", [("tests/file.py",), ("src",)])
def test_a1_rejects_work_item_outside_or_wider_than_ceiling(scope):
    with pytest.raises(OperatorPreflightError, match="work_item_scope_ceiling"):
        _admit_a1(
            work_item(scope),
            workflow(()),
            policy(ceiling=("src/pkg",)),
            ("docs/ai_info/work.yml",),
        )


def test_a1_rejects_work_item_hops_above_policy_ceiling():
    with pytest.raises(OperatorPreflightError, match="exceeds repository policy maximum"):
        _admit_a1(
            work_item(hops=3),
            workflow(),
            policy(hops=2),
            ("docs/ai_info/work.yml",),
        )


@pytest.mark.parametrize("operand", ["work-item", "phase", "governing"])
def test_a1_rejects_repository_root_for_every_operator_operand(operand):
    item = work_item((".",) if operand == "work-item" else ())
    selected_profile = workflow((".",) if operand == "phase" else ())
    governing = (".",) if operand == "governing" else ("docs/ai_info/work.yml",)
    with pytest.raises(OperatorPreflightError, match="malformed A1 paths"):
        _admit_a1(item, selected_profile, policy(), governing)
