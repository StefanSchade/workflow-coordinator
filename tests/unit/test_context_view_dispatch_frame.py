"""The effective view in the Coordinator's dispatch frame (CX2 of
FTR-WFC-CONTEXT-SCULPTING; TX-10, AC-CX2-4 and AC-CX2-6's dispatch half).

Deterministic: ``operator.run_serial_hops``'s production path with the
provider replaced by a recording fake and trusted evidence by a recording
runner, as ``test_git_read_dispatch_frame.py`` does. Shown by observation:
under ``bubblewrap`` each dispatch computes its phase's view from the pinned
profile and the checkout, the grant carries exactly the computed
``non_visible`` and ``visible_exceptions`` (and, under CS-ESC-1 (a), the
reviewer's new artifact as a creation grant), and ``context-view.json``
records every dispatch of the Run; no prompt carries a line of it; a
``direct`` Run, ``hidden`` with active ``git_read`` and an injected adapter
are refused before anything is dispatched; without the key nothing is
recorded and every grant is as before. The real view is
``tests/integration/test_context_view_dispatch.py``.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

import pytest

from tests.support import phase, prepared_evidence, profile, route
from tests.unit import test_git_read_dispatch_frame as frame_tests
from tests.unit.test_git_read_dispatch_frame import PERSONAS, _git, _Provider, _Runner
from workflow_coordinator import operator
from workflow_coordinator.frontdoor.archive import CHECKOUT_ALLOW
from workflow_coordinator.model import (
    CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, HIDDEN_PATH_READABLE_THROUGH_GIT_READ, ExecutionBinding, GitReadDeclaration,
    RepositoryPolicy, RunExecutionConfiguration, RunStatus, ViewDeclaration, ViewState, WorkItem, new_run,
)
from workflow_coordinator.operator import OperatorPreflightError, run_serial_hops
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.slice4 import checkout_state_root, register_checkout

pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

# The Git read frame tests' recording setup (provider, evidence, boundary
# preflight stubbed; the grant derived as usual), as a fixture here.
setup = frame_tests.setup

REASON = "earlier verdicts must not anchor this independent review"
A2 = (ViewDeclaration("docs/reviews", ViewState.HIDDEN, REASON),
      ViewDeclaration("docs/reviews/README.md", ViewState.VISIBLE))
REVIEW_SCOPE = ("docs/reviews/review_004.md", "docs/reviews/review_005.md")


def _run(env, *, boundary: str, prepare_view=(), verify_view=(), git_read=None, adapter=None):
    repository = env.repository
    reviews = repository / "docs" / "reviews"
    reviews.mkdir(parents=True, exist_ok=True)
    for name in ("review_001.md", "review_002.md", "review_003.md", "review_004.md", "README.md"):
        reviews.joinpath(name).write_text(f"{name}\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-q", "-m", "test: earlier reviews")
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "prepare": replace(phase({"verify": route("goto", "verify")}), authorized_scope=("PROOF.md",),
                           evidence=("tests",), context_view=tuple(prepare_view)),
        "verify": replace(phase({"done": route("complete")}, role="independent_reviewer"),
                          authorized_scope=REVIEW_SCOPE, evidence=("tests",), context_view=tuple(verify_view)),
    })
    item = WorkItem(2, "WI-CV", "fixture", "profile.yml", "repo", ("PROOF.md",), "prepare", 2, PERSONAS)
    policy = RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("PROOF.md", "docs"), 2,
                              ("edit", "commit"), {})
    run = new_run(item, workflow, policy, run_id="RUN-CV", baseline_head=baseline, boundary=boundary)
    state = env.tmp_path / "state"
    association = register_checkout(state, repository)
    components = {name: PromptComponent(name, name, baseline, name)
                  for name in ("worker", "independent_reviewer", "testing")}
    binding = ExecutionBinding("claude_cli", "fixture-model", "high")
    configuration = RunExecutionConfiguration(
        schema_version=2, bindings=MappingProxyType({}),
        phase_bindings=MappingProxyType({"prepare": binding, "verify": binding}),
        boundary=boundary, git_read=git_read,
    )
    final, _ = run_serial_hops(
        run, workflow, repository, components, state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), task_payload="task", governing={},
        timeout_seconds=5, personas=PERSONAS, executable="fake-provider-not-resolved",
        execution_configuration=None if adapter is not None else configuration, adapter=adapter,
        evidence_runner=_Runner(), evidence_commands=prepared_evidence(repository),
        durable_artifacts_by_phase={"verify": ("docs/reviews/review_005.md",)},
    )
    run_root = checkout_state_root(state, association)
    return final, run_root


def _records(run_root: Path) -> list[dict]:
    path = run_root / operator.CONTEXT_VIEW_RECORD
    return json.loads(path.read_text(encoding="utf-8"))["records"] if path.exists() else []


def test_under_bubblewrap_the_grant_holds_exactly_the_computed_view_and_every_dispatch_is_recorded(setup):
    final, run_root = _run(setup, boundary="bubblewrap", verify_view=A2)
    assert final.status is RunStatus.COMPLETED
    prepare, verify = setup.built
    worker, reviewer = setup.log
    # The phase without a declaration: the grant as before.
    assert prepare.non_visible_repository_paths == () and prepare.visible_exception_repository_paths == ()
    assert prepare.writable_repository_paths == ("PROOF.md",)
    # The reviewer: the earlier reviews removed, the README an exception, the
    # existing review a file grant and the new one a creation grant
    # (CS-ESC-1 (a)) -- not the directory grant today's mechanism derives.
    assert verify.non_visible_repository_paths == ("docs/reviews",)
    assert verify.visible_exception_repository_paths == ("docs/reviews/README.md",)
    assert verify.writable_repository_paths == ("docs/reviews/review_004.md",)
    assert verify.creatable_repository_paths == ("docs/reviews/review_005.md",)
    # One record per dispatch, keyed by its invocation.
    first, second = _records(run_root)
    assert first == {
        "run_id": "RUN-CV", "invocation_id": worker["invocation_id"], "boundary": "bubblewrap",
        "phase": "prepare", "declarations": [], "non_visible": [], "visible_exceptions": [], "absent": [],
        "durable_artifact_creation_grants": [],
    }
    assert second == {
        "run_id": "RUN-CV", "invocation_id": reviewer["invocation_id"], "boundary": "bubblewrap",
        "phase": "verify",
        "declarations": [{"path": "docs/reviews", "state": "hidden", "reason": REASON},
                         {"path": "docs/reviews/README.md", "state": "visible"}],
        "non_visible": ["docs/reviews"], "visible_exceptions": ["docs/reviews/README.md"], "absent": [],
        "durable_artifact_creation_grants": ["docs/reviews/review_005.md"],
    }
    assert operator.CONTEXT_VIEW_RECORD in CHECKOUT_ALLOW
    # No prompt line: neither the declaration nor its reason reaches a prompt.
    for entry in setup.log:
        assert "context_view" not in entry["prompt"] and REASON not in entry["prompt"]


@pytest.mark.parametrize("boundary", ["direct", "bubblewrap"])
def test_without_the_key_nothing_is_recorded_and_every_grant_is_as_before(setup, boundary):
    final, run_root = _run(setup, boundary=boundary)
    assert final.status is RunStatus.COMPLETED
    assert not (run_root / operator.CONTEXT_VIEW_RECORD).exists()
    for grant in setup.built:
        assert grant.non_visible_repository_paths == () and grant.visible_exception_repository_paths == ()
    if boundary == "bubblewrap":
        # Today's mechanism for the reviewer's absent artifact: its directory.
        assert setup.built[1].writable_repository_paths == ("docs/reviews",)
        assert setup.built[1].creatable_repository_paths == ()


def test_a_direct_run_with_a_declaration_is_refused_before_anything_is_dispatched(setup):
    with pytest.raises(OperatorPreflightError, match=(
            f"the context view is refused for phase prepare: {CONTEXT_VIEW_REQUIRES_BUBBLEWRAP}: "
            "context_view path docs/reviews for phase prepare")):
        _run(setup, boundary="direct", prepare_view=A2)
    assert setup.built == [] and setup.log == []


def test_hidden_with_active_git_read_is_refused_before_anything_is_dispatched(setup):
    with pytest.raises(OperatorPreflightError, match=(
            f"{HIDDEN_PATH_READABLE_THROUGH_GIT_READ}: context_view path docs/reviews for phase prepare")):
        _run(setup, boundary="bubblewrap", prepare_view=A2, git_read=GitReadDeclaration(("prepare",)))
    assert setup.built == [] and setup.log == [] and setup.scopes == []


def test_an_injected_adapter_is_refused_for_a_phase_with_a_declaration(setup):
    provider = _Provider(None, setup.repository, setup.log)
    with pytest.raises(OperatorPreflightError, match=f"{CONTEXT_VIEW_REQUIRES_BUBBLEWRAP}: a restricted view exists "
                                                     "only in the Coordinator's bubblewrap dispatch"):
        _run(setup, boundary="direct", prepare_view=A2, adapter=provider)
    assert setup.log == []
