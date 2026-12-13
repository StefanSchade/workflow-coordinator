"""The A2 example of CS-MD-5 end to end through a real `bwrap` view (CX2 of
FTR-WFC-CONTEXT-SCULPTING, AC-CX2-5, TX-11), with CS-ESC-1 (a), decided
2026-12-13.

A reviewer phase declares ``docs/reviews`` hidden and its README visible; it
updates the existing ``review_004.md`` and writes its new durable artifact
``review_005.md``. Exactly what ``operator.py``'s dispatch frame does, in its
order -- artifact directory preparation, the effective view, the grant --
then a Claude-shaped fake provider through the real adapter, launcher,
`bwrap`, vertical Hop and trusted commit (the fake of
``test_execution_boundary_dispatch.py``). Inside the view the earlier reviews
are absent from ``ls``, ``find`` and ``grep -r`` and cannot be read; the
README is readable; the edited review is carried back and the new review is
created by carry-back as a creation grant -- never through a directory grant
-- and both land in the trusted commit, nothing else.

Like the other boundary suites this needs a host where `bwrap` can create a
user namespace; the authoring agent's own sandbox cannot, so the
Coordinator's task check is its authoritative execution.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import replace

import pytest

from tests.integration.test_execution_boundary_dispatch import (
    _CLAUDE_SHAPED_FAKE, _auth, _channel, _commit_all, _components, _git, _init_repo,
)
from tests.support import phase, profile, route, run_for
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.execution_launcher import (
    classify_writable_scope, derive_boundary_grant, effective_context_view, prepare_artifact_directories,
)
from workflow_coordinator.model import DurableArtifact, ViewDeclaration, ViewState
from workflow_coordinator.prompt import load_agent_operating_contract
from workflow_coordinator.slice4 import register_checkout, run_real_one_hop

pytestmark = [
    pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING"),
    pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host"),
]

MARKER = "EARLIER-VERDICT"
EARLIER = ("review_001.md", "review_002.md", "review_003.md")
EXISTING, NEW = "docs/reviews/review_004.md", "docs/reviews/review_005.md"
DECLARED = (
    ViewDeclaration("docs/reviews", ViewState.HIDDEN, "earlier verdicts must not anchor this independent review"),
    ViewDeclaration("docs/reviews/README.md", ViewState.VISIBLE),
)


def test_the_a2_example_hides_earlier_reviews_and_carries_back_the_edit_and_the_new_review(tmp_path):
    repository = tmp_path / "repo"
    _init_repo(repository)
    reviews = repository / "docs" / "reviews"
    reviews.mkdir(parents=True)
    for name in EARLIER:
        (reviews / name).write_text(f"{MARKER} in {name}\n")
    (reviews / "review_004.md").write_text("fourth review\n")
    (reviews / "README.md").write_text("how reviews are written\n")
    (repository / "docs" / "guide.md").write_text("guide\n")
    head = _commit_all(repository, "test: baseline with earlier reviews")

    scope = (EXISTING, NEW)
    # Exactly what operator.py's dispatch frame does, in its order.
    assert prepare_artifact_directories(repository=repository, authorized_scope=scope, artifact_paths=scope) == ()
    view = effective_context_view(
        phase="review", declarations=DECLARED, repository=repository,
        scope_entries=classify_writable_scope(repository, scope, scope), boundary="bubblewrap",
        git_read_active=False, admission=False,
    )
    assert view.non_visible == ("docs/reviews",)
    assert view.visible_exceptions == ("docs/reviews/README.md",)
    assert view.artifact_creations == (NEW,)
    channel = _channel(tmp_path, "cv-channel")
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=repository, authorized_scope=scope, artifact_paths=scope,
        provider_channel=channel, provider_channel_writable=False, authentication_path=_auth(tmp_path),
        context_view=view,
    )
    # CS-ESC-1 (a): the existing review a file grant, the new one a creation
    # grant -- no directory write grant on the masked directory.
    assert grant.writable_repository_paths == (EXISTING,)
    assert grant.creatable_repository_paths == (NEW,)

    root = str(repository)
    shell = {
        "listing": f'test "$(ls -A {root}/docs/reviews | tr "\\n" " ")" = "README.md review_004.md review_005.md "',
        "earlier_absent": " && ".join(f"! test -e {root}/docs/reviews/{name}" for name in EARLIER),
        "earlier_unreadable": f"! cat {root}/docs/reviews/review_001.md",
        "find": f'test -z "$(find {root} -name "review_00[123].md")"',
        "grep": f"! grep -rq {MARKER} {root}",
        "readme_readable": f"grep -q 'how reviews are written' {root}/docs/reviews/README.md",
        "sibling_readable": f"grep -q guide {root}/docs/guide.md",
    }
    plan = {"writes": {EXISTING: "fourth review, updated\n", NEW: "the new review\n"},
            "forbidden": ["docs/guide.md"], "create": [], "shell": shell,
            "result": {"schema_version": 1, "verdict": "accept", "requested_route": "accept",
                       "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                       "claimed_commits": [],
                       "commit_intent": {"paths": [EXISTING, NEW], "subject": "docs(review): WI-1 H001 review"},
                       "evidence_refs": [], "summary": ""}}
    fake = channel / "fake-claude.py"
    fake.write_text(_CLAUDE_SHAPED_FAKE % json.dumps(plan))
    fake.chmod(0o755)

    workflow = profile({"review": replace(
        phase({"accept": route("complete")}, role="independent_reviewer", review="gate"),
        authorized_scope=scope, durable_artifact=DurableArtifact.REQUIRED, context_view=DECLARED,
    )})
    state = tmp_path / "state"
    association = register_checkout(state, repository)
    adapter = ClaudeCliAdapter(channel, model="m", reasoning_effort="high", executable=str(fake), boundary=grant)
    hop = run_real_one_hop(
        replace(run_for(workflow, budget=1), current_head=head, baseline_head=head),
        workflow, repository, _components(),
        agent_operating_contract=load_agent_operating_contract(),
        state_root=state, association=association, task_payload="fixture", invocation_id="INV-1",
        persona="fixture persona", timeout_seconds=60, executable=str(fake), adapter=adapter,
        durable_artifacts=scope,
    )
    assert hop.reduction.run.status.value == "completed", (hop.run.stop_reason, hop.outcome and hop.outcome.stderr)
    observed = json.loads(json.loads(hop.outcome.stdout)["structured_output"]["result"]["summary"])
    for name in shell:
        assert observed["shell"][name][0] == 0, (name, observed["shell"][name])
    assert observed["forbidden"]["docs/guide.md"] == "EROFS", observed
    # Carried back: the edit and the new review; nothing else changed.
    assert (repository / EXISTING).read_text() == "fourth review, updated\n"
    assert (repository / NEW).read_text() == "the new review\n"
    for name in EARLIER:
        assert (reviews / name).read_text() == f"{MARKER} in {name}\n"
    assert (reviews / "README.md").read_text() == "how reviews are written\n"
    assert (repository / "docs" / "guide.md").read_text() == "guide\n"
    assert len(hop.run.hops[-1].actual_commits) == 1
    assert sorted(_git(repository, "show", "--name-only", "--format=", "HEAD").splitlines()) == [EXISTING, NEW]
    assert _git(repository, "status", "--porcelain", "--untracked-files=all") == ""
