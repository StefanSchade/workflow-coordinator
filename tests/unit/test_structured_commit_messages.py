"""Coordinator-composed commit messages (FTR-WFC-STRUCTURED-COMMIT-MESSAGES).

The agent supplies only the semantic subject (``CommitIntent.subject``); the
Coordinator appends the identity suffix when the subject lacks it and writes
one trailer block from its own data. Covered here with real Git: the pure
composition, legacy subjects, trailer forgery (including odd characters),
both trusted commit paths, the plan/observation equality, the Coordinator
commits' adoption and the history readers that parse ``git log`` output.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

import workflow_coordinator.git_facts as git_facts
from workflow_coordinator import proof_harness
from workflow_coordinator.adapter import AgentExecutionOutcome
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.git_facts import (
    COMMIT_KIND_TRAILER_KEY,
    HOP_COMMIT_TRAILER_KEYS,
    CommitMessage,
    NewPathCommitIntent,
    TrustedCommitError,
    bounded_path_commit,
    compose_coordinator_commit_message,
    compose_hop_commit_message,
    identity_suffix,
    trusted_commit,
)
from workflow_coordinator.model import CommitIntent
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.vertical import run_one_hop
from tests.support import phase, profile, route, run_for


pytestmark = pytest.mark.ftr("FTR-WFC-STRUCTURED-COMMIT-MESSAGES")

TRAILERS = (
    "WFC-Work-Item: WI-1\nWFC-Hop: H001\nWFC-Phase: work\nWFC-Requested-Route: done"
)

#: Text that would add, end or continue a trailer line if it reached the
#: message as more than one line: CR/LF in every form, the other C0/C1
#: controls Git or a reader might treat specially, the Unicode line and
#: paragraph separators, NUL, and a lone surrogate that cannot be encoded.
LINE_BREAKING = (
    "\n", "\r", "\r\n", "\n\n", "\x0b", "\x0c", "\x1c", "\x1e", "\x85",
    "\u2028", "\u2029", "\x00", "\x1b", "\x7f", "\ud800",
)


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


def trailer_values(repository: Path, commit: str, key: str) -> list[str]:
    return git(
        repository, "show", "-s", f"--format=%(trailers:key={key},valueonly)", commit,
    ).splitlines()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    subprocess.run(("git", "init", str(repo)), check=True, capture_output=True)
    for key, value in (("user.email", "fixture@example.invalid"), ("user.name", "Fixture")):
        subprocess.run(("git", "-C", str(repo), "config", key, value), check=True)
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("before\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "test: baseline")
    return repo


def hop_commit(repository: Path, subject: str, **overrides):
    """One real ``trusted_commit`` of ``src/a.py`` with the given subject."""

    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "a.py").write_text("after\n", encoding="utf-8")
    arguments = {
        "work_item_id": "WI-1", "hop_id": "H001", "phase": "work", "requested_route": "done",
        **overrides,
    }
    return base, trusted_commit(
        repository, expected_repository=repository, base_head=base, allowed_paths=("src",),
        intent=CommitIntent(("src/a.py",), subject), **arguments,
    )


# --------------------------------------------------------------------------
# The pure composition.
# --------------------------------------------------------------------------

def compose(subject: str, **overrides) -> CommitMessage:
    arguments = {
        "work_item_id": "WI-1", "hop_id": "H001", "phase": "work", "requested_route": "done",
        **overrides,
    }
    return compose_hop_commit_message(subject, **arguments)


@pytest.mark.parametrize(
    "subject",
    [
        "feat(workflow): WI-1 H001 add the thing",
        "feat(workflow): add the thing [WI-1/H001]",
        "fix: add the thing (WI-1, H001)",
        "feat(WI-1/H001): add the thing",
    ],
)
def test_a_legacy_subject_naming_both_identities_is_kept_unchanged(subject: str):
    message = compose(subject)

    assert message.subject == subject
    assert message.text == f"{subject}\n\n{TRAILERS}"


@pytest.mark.parametrize(
    "subject",
    [
        "feat(workflow): add the thing",
        "feat(workflow): WI-1 add the thing",  # Hop token missing
        "feat(workflow): H001 add the thing",  # WorkItem token missing
        "feat(workflow): WI-100 H0012 collision",  # neither is a bounded token
        "feat!: breaking change",
    ],
)
def test_any_other_subject_gets_the_fixed_identity_suffix(subject: str):
    message = compose(subject)

    assert message.subject == f"{subject} [WI-1/H001]"
    assert message.text == f"{subject} [WI-1/H001]\n\n{TRAILERS}"
    assert git_facts.commit_subject_error(message.subject, work_item_id="WI-1", hop_id="H001") is None


def test_the_trailers_are_the_four_coordinator_keys_in_order_with_the_requested_route():
    message = compose(
        "docs: x", work_item_id="WI-STRUCTURED-COMMIT-002", hop_id="H007",
        phase="broad_review", requested_route="changes_required",
    )

    assert identity_suffix(work_item_id="WI-STRUCTURED-COMMIT-002", hop_id="H007") == (
        "[WI-STRUCTURED-COMMIT-002/H007]"
    )
    assert tuple(key for key, _ in message.trailers) == HOP_COMMIT_TRAILER_KEYS == (
        "WFC-Work-Item", "WFC-Hop", "WFC-Phase", "WFC-Requested-Route",
    )
    assert dict(message.trailers) == {
        "WFC-Work-Item": "WI-STRUCTURED-COMMIT-002",
        "WFC-Hop": "H007",
        "WFC-Phase": "broad_review",
        "WFC-Requested-Route": "changes_required",
    }
    # Only the requested route exists at commit time; nothing names an
    # applied route.
    assert "applied" not in message.text.lower()


@pytest.mark.parametrize(
    "subject, error",
    [
        ("", "must be one non-empty line"),
        (" feat: leading space", "must be one non-empty line"),
        ("feat: trailing space ", "must be one non-empty line"),
        ("Feat: not lowercase", "not Conventional-Commit-compatible"),
        ("WFC-Hop: H999", "not Conventional-Commit-compatible"),
        ("no colon at all", "not Conventional-Commit-compatible"),
    ],
)
def test_subject_shape_validation_remains(subject: str, error: str):
    with pytest.raises(TrustedCommitError, match=error):
        compose(subject)


@pytest.mark.parametrize("character", LINE_BREAKING, ids=lambda c: f"U+{ord(c[0]):04X}x{len(c)}")
def test_no_line_breaking_or_odd_character_can_carry_a_trailer_into_the_message(character: str):
    forged = f"feat: change{character}WFC-Hop: H999"

    with pytest.raises(TrustedCommitError, match="commit subject"):
        compose(forged)


@pytest.mark.parametrize("character", LINE_BREAKING, ids=lambda c: f"U+{ord(c[0]):04X}x{len(c)}")
def test_no_trailer_value_can_carry_a_second_trailer(character: str):
    """``requested_route`` is the one agent-chosen trailer value; every value
    is checked the same way, so none can end its line and start another."""

    with pytest.raises(TrustedCommitError, match="WFC-Requested-Route trailer value"):
        compose("feat: change", requested_route=f"done{character}WFC-Hop: H999")
    with pytest.raises(TrustedCommitError, match="WFC-Phase trailer value"):
        compose("feat: change", phase=f"work{character}WFC-Hop: H999")


@pytest.mark.parametrize("value", ["", " done", "done "])
def test_an_empty_or_padded_trailer_value_is_refused(value: str):
    with pytest.raises(TrustedCommitError, match="WFC-Requested-Route trailer value"):
        compose("feat: change", requested_route=value)


def test_the_coordinator_message_keeps_its_subject_and_adds_only_the_kind():
    subject = "feat(commission): commission c-1 for WI-1"

    assert compose_coordinator_commit_message(
        subject, work_item_id="WI-1", hop_id="c-1", commit_kind=None,
    ).text == subject
    assert compose_coordinator_commit_message(
        subject, work_item_id="WI-1", hop_id="c-1", commit_kind="commission",
    ).text == f"{subject}\n\n{COMMIT_KIND_TRAILER_KEY}: commission"
    # No identity suffix for Coordinator commits: the unchanged validation
    # still refuses a subject without the identity.
    with pytest.raises(TrustedCommitError, match="lacks WorkItem/Hop identity"):
        compose_coordinator_commit_message(
            "feat(commission): no identity", work_item_id="WI-1", hop_id="c-1", commit_kind=None,
        )
    with pytest.raises(TrustedCommitError, match="WFC-Commit-Kind trailer value"):
        compose_coordinator_commit_message(
            subject, work_item_id="WI-1", hop_id="c-1", commit_kind="commission\nWFC-Hop: H999",
        )


# --------------------------------------------------------------------------
# trusted_commit (the Hop path), with real Git.
# --------------------------------------------------------------------------

def test_a_hop_commit_carries_the_composed_subject_and_the_four_trailers(repository: Path):
    _, committed = hop_commit(repository, "feat(workflow): coordinator composed")
    head = committed.commit

    assert git(repository, "show", "-s", "--format=%s", head) == (
        "feat(workflow): coordinator composed [WI-1/H001]"
    )
    # ``git log --oneline`` still shows the WorkItem and the Hop.
    assert git(repository, "log", "--oneline", "-1").split(" ", 1)[1] == (
        "feat(workflow): coordinator composed [WI-1/H001]"
    )
    assert git(repository, "show", "-s", "--format=%B", head) == (
        f"feat(workflow): coordinator composed [WI-1/H001]\n\n{TRAILERS}"
    )
    assert git(repository, "show", "-s", "--format=%(trailers:only,unfold)", head) == TRAILERS
    assert trailer_values(repository, head, "WFC-Requested-Route") == ["done"]


def test_a_legacy_hop_subject_is_committed_unchanged_and_gains_the_trailers(repository: Path):
    _, committed = hop_commit(repository, "fix(workflow): WI-1 H001 legacy shape")

    assert git(repository, "show", "-s", "--format=%B", committed.commit) == (
        f"fix(workflow): WI-1 H001 legacy shape\n\n{TRAILERS}"
    )


@pytest.mark.parametrize(
    "subject",
    [
        "fix: change WFC-Hop: H999",
        "wfc-hop: H999",  # passes the Conventional shape; still only a subject
        "fix(workflow): WI-1 H001 note WFC-Work-Item: WI-EVIL",
    ],
)
def test_trailer_shaped_text_in_the_subject_never_becomes_a_trailer(repository: Path, subject: str):
    """Git never reads the first paragraph as trailers, and the subject is
    one line, so the only trailer block is the Coordinator's."""

    _, committed = hop_commit(repository, subject)
    head = committed.commit

    assert trailer_values(repository, head, "WFC-Hop") == ["H001"]
    assert trailer_values(repository, head, "WFC-Work-Item") == ["WI-1"]
    assert git(repository, "show", "-s", "--format=%(trailers:only,unfold)", head) == TRAILERS


@pytest.mark.parametrize(
    "overrides",
    [
        {"intent_subject": "feat: change\n\nWFC-Hop: H999"},
        {"intent_subject": "feat: change WFC-Hop: H999"},
        {"requested_route": "done\nWFC-Hop: H999"},
        {"requested_route": "done\r\nWFC-Applied-Route: complete"},
    ],
)
def test_a_forgery_attempt_is_refused_before_anything_is_staged(repository: Path, overrides: dict):
    overrides = dict(overrides)
    subject = overrides.pop("intent_subject", "feat: change")
    base = git(repository, "rev-parse", "HEAD")

    with pytest.raises(TrustedCommitError):
        hop_commit(repository, subject, **overrides)

    assert git(repository, "rev-parse", "HEAD") == base
    assert git(repository, "diff", "--cached", "--name-only") == ""
    assert git(repository, "status", "--porcelain") == "M src/a.py"


def test_the_plan_names_exactly_the_message_that_lands(repository: Path):
    plans = []
    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "a.py").write_text("after\n", encoding="utf-8")

    committed = trusted_commit(
        repository, expected_repository=repository, base_head=base, allowed_paths=("src",),
        intent=CommitIntent(("src/a.py",), "feat: planned"), work_item_id="WI-1", hop_id="H001",
        phase="work", requested_route="done", before_mutation=plans.append,
    )

    assert len(plans) == 1
    assert plans[0].subject == "feat: planned [WI-1/H001]"
    assert plans[0].message == git(repository, "show", "-s", "--format=%B", committed.commit)


def test_a_repository_message_cleanup_cannot_rewrite_the_composed_message(repository: Path):
    """``--cleanup=verbatim``: a repository whose cleanup would strip every
    line starting with ``W`` as a comment still gets the composed message."""

    git(repository, "config", "commit.cleanup", "strip")
    git(repository, "config", "core.commentChar", "W")

    _, committed = hop_commit(repository, "feat: kept")

    assert git(repository, "show", "-s", "--format=%B", committed.commit) == (
        f"feat: kept [WI-1/H001]\n\n{TRAILERS}"
    )


def test_an_observed_message_other_than_the_composed_one_is_refused(
    repository: Path, monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(git_facts, "_observed_message", lambda identity, commit: "feat: other")

    with pytest.raises(TrustedCommitError, match="post-commit observation does not match"):
        hop_commit(repository, "feat: observed")


# --------------------------------------------------------------------------
# bounded_path_commit (the Coordinator path), with real Git.
# --------------------------------------------------------------------------

def coordinator_commit(repository: Path, subject: str, **overrides):
    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "new.py").write_text("new\n", encoding="utf-8")
    arguments = {"work_item_id": "WI-1", "hop_id": "c-1", **overrides}
    return base, bounded_path_commit(
        repository, expected_repository=repository, base_head=base, allowed_paths=("src",),
        intent=NewPathCommitIntent(("src/new.py",), subject), **arguments,
    )


def test_a_coordinator_commit_without_a_kind_is_the_bare_subject_as_before(repository: Path):
    _, committed = coordinator_commit(repository, "feat(commission): commission c-1 for WI-1")

    assert git(repository, "show", "-s", "--format=%B", committed.commit) == (
        "feat(commission): commission c-1 for WI-1"
    )


def test_a_coordinator_commit_with_a_kind_keeps_its_subject_and_adds_one_trailer(repository: Path):
    _, committed = coordinator_commit(
        repository, "feat(commission): commission c-1 for WI-1", commit_kind="commission",
    )

    assert git(repository, "show", "-s", "--format=%s", committed.commit) == (
        "feat(commission): commission c-1 for WI-1"
    )
    assert git(repository, "show", "-s", "--format=%(trailers:only,unfold)", committed.commit) == (
        "WFC-Commit-Kind: commission"
    )


def test_the_coordinator_path_shares_the_observation_check(
    repository: Path, monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(git_facts, "_observed_message", lambda identity, commit: "feat: other")

    with pytest.raises(TrustedCommitError, match="post-commit observation does not match"):
        coordinator_commit(
            repository, "feat(commission): commission c-1 for WI-1", commit_kind="commission",
        )


@pytest.mark.parametrize("trailered", (False, True), ids=("before-this-change", "with-kind-trailer"))
def test_a_commission_commit_is_adopted_by_exact_subject_with_or_without_the_trailer(
    repository: Path, trailered: bool,
):
    """The Commission retry adopts by subject, paths and contents. A commit
    made before this change (bare subject) and one made now (subject plus
    ``WFC-Commit-Kind``) are both adopted; a different subject is not."""

    subject = "feat(commission): commission c-1 for WI-1"
    base = git(repository, "rev-parse", "HEAD")
    if trailered:
        _, committed = coordinator_commit(
            repository, subject, commit_kind=L.COMMISSION_COMMIT_KIND,
        )
        head = committed.commit
    else:
        (repository / "src" / "new.py").write_text("new\n", encoding="utf-8")
        git(repository, "add", "src/new.py")
        git(repository, "commit", "-m", subject)
        head = git(repository, "rev-parse", "HEAD")

    texts = {"src/new.py": "new\n"}
    assert L._try_adopt_commit(repository, base, ("src/new.py",), subject, texts) == head
    assert L._try_adopt_commit(repository, base, ("src/new.py",), f"{subject} [x]", texts) is None


# --------------------------------------------------------------------------
# The vertical Hop: end to end, and the readers of history.
# --------------------------------------------------------------------------

class WorktreeOnlyAdapter:
    def __init__(self, subject: str, requested_route: str = "done") -> None:
        self.subject = subject
        self.requested_route = requested_route

    def execute(self, request) -> AgentExecutionOutcome:
        (request.repository / "src" / "a.py").write_text("after\n", encoding="utf-8")
        result = {
            "schema_version": 1, "status": "completed", "requested_route": self.requested_route,
            "scope_changed": False, "requires_human": False, "escalation": None,
            "findings": [], "claimed_commits": [],
            "commit_intent": {"paths": ["src/a.py"], "subject": self.subject},
            "evidence_refs": [], "summary": "worker completed worktree mutation",
        }
        output = json.dumps({
            "schema_version": 1, "run_id": "RUN-1", "hop_id": "H001", "invocation_id": "INV-1",
            "result": result,
        })
        return AgentExecutionOutcome(output, 0, False, "", "")


def vertical_run(repository: Path, adapter: WorktreeOnlyAdapter):
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=("src",), evidence=())})
    base = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=base, baseline_head=base)
    components = {
        "worker": PromptComponent("worker", "worker.txt", "PIN", "worker"),
        "testing": PromptComponent("testing", "testing.txt", "PIN", "testing"),
    }
    return run_one_hop(
        run, workflow, repository, adapter, components,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona",
        task_payload="fixture", invocation_id="INV-1",
    )


@pytest.mark.parametrize(
    "subject, committed_subject",
    [
        ("feat(workflow): semantic only", "feat(workflow): semantic only [WI-1/H001]"),
        ("feat(workflow): WI-1 H001 legacy", "feat(workflow): WI-1 H001 legacy"),
    ],
)
def test_a_hop_completes_with_the_composed_commit_and_no_subject_anomaly(
    repository: Path, subject: str, committed_subject: str,
):
    completed = vertical_run(repository, WorktreeOnlyAdapter(subject))
    head = git(repository, "rev-parse", "HEAD")

    assert completed.reduction.run.status.value == "completed"
    assert completed.reduction.run.hops[0].actual_commits == (head,)
    assert not any("WFC-GIT-08" in anomaly for anomaly in completed.reduction.run.anomalies)
    assert git(repository, "show", "-s", "--format=%B", head) == f"{committed_subject}\n\n{TRAILERS}"


def test_the_requested_route_trailer_is_the_request_not_the_applied_route(repository: Path):
    """An unknown requested route is still committed as *requested*; routing
    afterwards preempts it, and the commit never claims what was applied."""

    stopped = vertical_run(repository, WorktreeOnlyAdapter("feat: route", requested_route="elsewhere"))
    head = git(repository, "rev-parse", "HEAD")

    assert "unknown_route:elsewhere" in (stopped.reduction.run.stop_reason or "")
    assert stopped.reduction.run.hops[0].actual_commits == (head,)
    assert trailer_values(repository, head, "WFC-Requested-Route") == ["elsewhere"]
    assert "Applied" not in git(repository, "show", "-s", "--format=%B", head)


def test_the_proof_harness_history_reader_still_reads_subjects_with_trailers(repository: Path):
    initial = git(repository, "rev-parse", "HEAD")
    (repository / "PROOF.md").write_text("marker\n", encoding="utf-8")
    trusted_commit(
        repository, expected_repository=repository, base_head=initial, allowed_paths=("PROOF.md",),
        intent=CommitIntent(("PROOF.md",), "docs(workflow): mark"), work_item_id="WI-1",
        hop_id="H001", phase="work", requested_route="done",
    )

    facts = proof_harness._git_facts(repository, initial)

    assert facts["actual_commit_subjects"] == ["docs(workflow): mark [WI-1/H001]"]
    assert facts["changed_paths"] == ["PROOF.md"]


def test_the_documentation_catalog_reads_the_suffix_and_ignores_the_trailers():
    """``scripts/wfc_doc_catalog.py`` parses ``git log`` subjects and bodies.
    The suffix yields the WorkItem with its Hop (classified as the catalog's
    existing ``split`` form; the catalog recognises the suffix as the last
    token of the subject but gives it no form name of its own), and a Hop
    commit whose trailers name the WorkItem is not mistaken for a body-only
    mention."""

    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "wfc_doc_catalog_structured", Path(__file__).resolve().parents[2] / "scripts/wfc_doc_catalog.py"
    )
    catalog = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(catalog)
    message = compose(
        "docs(review): record broad review", work_item_id="WI-STRUCTURED-COMMIT-002", hop_id="H002",
    )

    assert [
        (t["work_item"], t["hop"], t["form"]) for t in catalog.subject_tokens(message.subject)
    ] == [
        ("WI-STRUCTURED-COMMIT-002", "H002", "split"),
    ]
    # A second Hop-shaped token in the semantic text does not take the Hop
    # away from the suffix.
    second_hop = compose(
        "fix: handle the H123 case", work_item_id="WI-STRUCTURED-COMMIT-002", hop_id="H002",
    )
    assert second_hop.subject == "fix: handle the H123 case [WI-STRUCTURED-COMMIT-002/H002]"
    assert catalog.subject_tokens(second_hop.subject) == [
        {"work_item": "WI-STRUCTURED-COMMIT-002", "hop": "H002", "form": "split"},
    ]
    commit = {"sha": "a" * 40, "subject": message.subject, "body": message.text.split("\n\n", 1)[1]}
    assert catalog.body_mentions([commit], "WI-STRUCTURED-COMMIT-002") == []
