"""The authorization facts the Hop context carries (QW2 E1).

Deterministic: ``operator.run_serial_hops``'s production path with the
provider replaced by a recording fake, as ``test_context_view_dispatch_frame``
does, under both boundary modes. Pinned by observation:

* the Hop prompt carries one factual context item with the Hop base, the
  writable grant roots exactly as the Coordinator's ignored-state walk
  receives them, the declared durable-artifact paths and one sentence naming
  the ignored-state invariant and the post-evidence cleanliness requirement;
* the item is byte-identical in ``direct`` and ``bubblewrap`` (one expected
  text, matched in both modes);
* it reads as no authority: no permission wording, and it never projects the
  pre-dispatch fingerprint snapshot (which stays in Coordinator memory);
* a phase without a writable repository grant gets no item, and the
  reconstruction item every other capability extends is unchanged.
"""
from __future__ import annotations

import inspect
import re
from dataclasses import replace
from types import MappingProxyType

import pytest

from tests.support import phase, prepared_evidence, profile, route, run_for
from tests.unit import test_git_read_dispatch_frame as frame_tests
from tests.unit.test_git_read_dispatch_frame import PERSONAS, _git, _Runner
from workflow_coordinator import operator, vertical
from workflow_coordinator.model import (
    ExecutionBinding, RepositoryPolicy, RunExecutionConfiguration, RunStatus, WorkItem, new_run,
)
from workflow_coordinator.operator import run_serial_hops
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.slice4 import register_checkout

# The Git read frame tests' recording setup (provider, evidence and boundary
# preflight stubbed; the grant derived as usual), as a fixture here.
setup = frame_tests.setup

INVARIANT = (
    "The Coordinator refuses a Hop after which a Git-ignored path under writable_grant_roots "
    "was created, modified, deleted or type-changed since this Hop started, or after which the "
    "worktree is not clean once evidence has run, and this line restates those existing checks "
    "without adding any grant."
)
ARTIFACT = "docs/reviews/review_002.md"
# A new review artifact is granted as its nearest existing ancestor directory
# (`writable_repository_grant_roots`); the prepare phase's entries are as
# declared.
EXPECTED_ROOTS = {"prepare": "PROOF.md,src", "verify": "docs/reviews"}
EXPECTED_ARTIFACTS = {"prepare": "", "verify": ARTIFACT}

# Wording that would read as granting, widening or asking for something.
PERMISSION_WORDS = re.compile(
    r"\b(may|can|could|should|must|allow\w*|permit\w*|authori[sz]\w*|granted|grants|free|"
    r"please|you|your|feel)\b",
    re.IGNORECASE,
)
SNAPSHOT_WORDS = re.compile(r"fingerprint|snapshot|\bhash\b|inode|mtime|ctime|digest", re.IGNORECASE)


def _items(prompt: str) -> list[str]:
    """The ``[context]`` blocks of a prompt that open with the facts line."""
    return [
        block for block in prompt.split("\n\n")
        if block.startswith("[context]\nhop_authorization_facts=")
    ]


def _dispatch(env, monkeypatch: pytest.MonkeyPatch, *, boundary: str):
    repository = env.repository
    (repository / "src").mkdir()
    (repository / "src" / "lib.txt").write_text("lib\n")
    (repository / "docs" / "reviews").mkdir(parents=True)
    (repository / "docs" / "reviews" / "review_001.md").write_text("first\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-q", "-m", "test: layout")
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "prepare": replace(phase({"verify": route("goto", "verify")}), authorized_scope=("PROOF.md", "src"),
                           evidence=("tests",)),
        "verify": replace(phase({"done": route("complete")}, role="independent_reviewer"),
                          authorized_scope=(ARTIFACT,), evidence=("tests",)),
    })
    item = WorkItem(2, "WI-AF", "fixture", "profile.yml", "repo", ("PROOF.md",), "prepare", 2, PERSONAS)
    policy = RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("PROOF.md", "docs", "src"), 2,
                              ("edit", "commit"), {})
    run = new_run(item, workflow, policy, run_id="RUN-AF", baseline_head=baseline, boundary=boundary)
    state = env.tmp_path / "state"
    association = register_checkout(state, repository)
    components = {name: PromptComponent(name, name, baseline, name)
                  for name in ("worker", "independent_reviewer", "testing")}
    binding = ExecutionBinding("claude_cli", "fixture-model", "high")
    configuration = RunExecutionConfiguration(
        schema_version=2, bindings=MappingProxyType({}),
        phase_bindings=MappingProxyType({"prepare": binding, "verify": binding}),
        boundary=boundary,
    )
    walked: list[tuple[str, ...]] = []
    real_snapshot = vertical.snapshot_ignored_state

    def recording_snapshot(repository_path, grants, **kwargs):
        walked.append(tuple(grants))
        return real_snapshot(repository_path, grants, **kwargs)

    monkeypatch.setattr(vertical, "snapshot_ignored_state", recording_snapshot)
    final, _ = run_serial_hops(
        run, workflow, repository, components, state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), task_payload="task", governing={},
        timeout_seconds=5, personas=PERSONAS, executable="fake-provider-not-resolved",
        execution_configuration=configuration, evidence_runner=_Runner(),
        evidence_commands=prepared_evidence(repository),
        durable_artifacts_by_phase={"verify": (ARTIFACT,)},
    )
    return final, baseline, walked


def _expected_block(base: str, phase_key: str) -> str:
    return "\n".join((
        "[context]",
        "hop_authorization_facts=coordinator_derived",
        f"hop_base={base}",
        f"writable_grant_roots={EXPECTED_ROOTS[phase_key]}",
        f"declared_artifact_paths={EXPECTED_ARTIFACTS[phase_key]}",
        f"ignored_state_invariant={INVARIANT}",
    ))


@pytest.mark.parametrize("boundary", ["direct", "bubblewrap"])
def test_each_hop_carries_the_facts_the_ignored_state_walk_uses_in_both_boundary_modes(
        setup, monkeypatch, boundary):
    final, baseline, walked = _dispatch(setup, monkeypatch, boundary=boundary)
    assert final.status is RunStatus.COMPLETED
    assert len(setup.log) == 2
    for phase_key, entry in zip(("prepare", "verify"), setup.log):
        prompt = entry["prompt"]
        [block] = _items(prompt)
        header = dict(line.split("=", 1) for line in prompt.split("\n\n", 1)[0].splitlines()[1:])
        # The Hop base is the one the identity header and the reconstruction name.
        assert f"hop_base={header['base_head']}" in block.splitlines()
        assert f"current_head={header['base_head']}" in prompt.splitlines()
        assert block == _expected_block(header["base_head"], phase_key)
    # The first Hop's base is the Run baseline; the second is the commit the first made.
    assert _items(setup.log[0]["prompt"])[0].splitlines()[2] == f"hop_base={baseline}"
    # Exactly the grants the Coordinator's own ignored-state walk was given (the
    # same call, so the Worker reads the roots the check uses): the first Hop's
    # before the second Hop's, and nothing else.
    assert walked[0] == ("PROOF.md", "src") and walked[-1] == ("docs/reviews",)
    assert set(walked) == {("PROOF.md", "src"), ("docs/reviews",)}
    for grants, entry in ((walked[0], setup.log[0]), (walked[-1], setup.log[1])):
        assert f"writable_grant_roots={','.join(grants)}" in entry["prompt"].splitlines()


def test_the_item_reads_as_no_authority_and_projects_no_fingerprint(setup, monkeypatch):
    _dispatch(setup, monkeypatch, boundary="bubblewrap")
    for entry in setup.log:
        [block] = _items(entry["prompt"])
        text = block.split("ignored_state_invariant=", 1)[1]
        assert PERMISSION_WORDS.search(text) is None, PERMISSION_WORDS.search(text)
        assert PERMISSION_WORDS.search(block.split("ignored_state_invariant=", 1)[0].replace(
            "writable_grant_roots", "roots").replace("hop_authorization_facts", "facts")) is None
        assert SNAPSHOT_WORDS.search(block) is None, SNAPSHOT_WORDS.search(block)
        # One sentence, ending where the item ends.
        assert text == INVARIANT and text.count(". ") == 0 and text.endswith(".")


def test_the_reconstruction_item_and_the_operating_contract_are_unchanged(setup, monkeypatch):
    _dispatch(setup, monkeypatch, boundary="direct")
    for entry in setup.log:
        prompt = entry["prompt"]
        reconstruction = next(
            block for block in prompt.split("\n\n")
            if block.startswith("[context]\nprovenance=coordinator_derived"))
        for name in ("hop_authorization_facts", "writable_grant_roots", "declared_artifact_paths",
                     "ignored_state_invariant", "hop_base"):
            assert name not in reconstruction
        lines = reconstruction.splitlines()
        assert [line.split("=", 1)[0] for line in lines[1:5]] == [
            "provenance", "current_phase", "current_head", "durable_artifacts"]
        # Neither the permitted routes, the scope nor the actions of the header moved.
        header = prompt.split("\n\n", 1)[0]
        assert "authorized_scope=" in header and "authorized_actions=edit,commit" in header
    assert "ignored" not in load_agent_operating_contract().text.lower()


def test_a_phase_without_a_writable_grant_gets_no_item_and_the_reconstruction_is_as_before(tmp_path):
    repository = tmp_path / "repo"
    repository.mkdir()
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=())})
    run = replace(run_for(workflow), current_head="c" * 40)
    assert operator._authorization_facts_context(run, workflow, repository, ()) == ()
    assert operator._reconstructed_context(run, workflow, repository, (), ())[0].content == "\n".join((
        "provenance=coordinator_derived", f"current_phase={run.phase}",
        "current_head=" + "c" * 40, "durable_artifacts=",
    ))


def test_a_scope_the_boundary_cannot_normalize_gets_no_item(tmp_path):
    """The dispatch refuses such a scope by name itself; the context adds no
    second failure."""
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=("../outside",))})
    run = run_for(workflow)
    assert operator._authorization_facts_context(run, workflow, tmp_path, ()) == ()


def test_the_item_has_no_mode_input_and_reads_no_snapshot():
    """Identical in both modes by construction: nothing but the Run, the
    profile, the checkout and the declared artifacts goes in."""
    parameters = list(inspect.signature(operator._authorization_facts_context).parameters)
    assert parameters == ["run", "profile", "repository", "durable_artifacts"]
    body = inspect.getsource(operator._authorization_facts_context).split('"""', 2)[2]
    for forbidden in ("snapshot_ignored_state", "execution_configuration", ".boundary", "BUBBLEWRAP", "direct"):
        assert forbidden not in body, forbidden


def test_the_item_lives_in_the_operator_beside_the_other_context_lines_not_in_prompt_assembly():
    """E1's placement: every value is held where the other context lines are
    built; ``prompt.assemble_prompt`` receives no repository and no grant."""
    import workflow_coordinator.prompt as prompt_module

    assert "writable_grant_roots" not in inspect.getsource(prompt_module)
    assert "writable_grant_roots" in inspect.getsource(operator._authorization_facts_context)
