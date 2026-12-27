"""Real-Git acceptance fixtures for coordinator Slice 2."""

from __future__ import annotations

import subprocess
import os
from dataclasses import replace
from pathlib import Path

import pytest

from workflow_coordinator.evidence import (
    PRODUCTION_EVIDENCE_RUNNER,
    prepare_evidence_commands,
)
from workflow_coordinator.git_facts import (
    GitPreflightError,
    TrustedCommitError,
    observe_hop,
    observe_repository,
    preflight_hop,
    preflight_state_root,
    salvage_inventory,
    trusted_commit,
)
from workflow_coordinator.model import CommitIntent, DispatchMarker, EvidenceCommand, RunStatus
from workflow_coordinator.persistence import recover_uncertain_dispatch
from workflow_coordinator.reducer import resume_after_reconcile
from tests.support import phase, profile, route, run_for

pytestmark = pytest.mark.ftr("FTR-AGENT-WORKFLOW-COORDINATOR-P5")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repo), *args), check=True, text=True, capture_output=True
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "fixture"
    git(tmp_path, "init", str(repo))
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "config", "user.name", "Fixture")
    (repo / "src").mkdir()
    (repo / "src" / "base.txt").write_text("base\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "test: baseline")
    return repo


def commit(repo: Path, path: str, content: str) -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(repo, "add", path)
    git(repo, "commit", "-m", f"test: {path}")
    return git(repo, "rev-parse", "HEAD")


def test_preflight_requires_clean_expected_repository_and_head(repository: Path):
    facts = observe_repository(repository)
    assert preflight_hop(repository, expected_repository=repository, expected_head=facts.head) == facts
    (repository / "src" / "base.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(GitPreflightError, match="dirty tracked state"):
        preflight_hop(repository, expected_repository=repository, expected_head=facts.head)
    assert (repository / "src" / "base.txt").read_text(encoding="utf-8") == "dirty\n"


def test_preflight_rejects_nonignored_untracked_without_cleaning(repository: Path):
    head = observe_repository(repository).head
    (repository / "loose.txt").write_text("keep me\n", encoding="utf-8")
    with pytest.raises(GitPreflightError, match="non-ignored untracked state"):
        preflight_hop(repository, expected_repository=repository, expected_head=head)
    assert (repository / "loose.txt").exists()


def test_salvage_observation_does_not_refresh_or_mutate_git_index(repository: Path):
    import hashlib
    import os

    base = observe_repository(repository).head
    target = repository / "src" / "base.txt"
    os.utime(target, None)
    before = hashlib.sha256((repository / ".git" / "index").read_bytes()).hexdigest()
    assert salvage_inventory(repository, base_head=base, allowed_paths=("src",)) == ()
    after = hashlib.sha256((repository / ".git" / "index").read_bytes()).hexdigest()
    assert after == before


def test_salvage_refuses_a_changed_tracked_symlink_that_escapes_checkout(repository: Path):
    base = observe_repository(repository).head
    target = repository / "src" / "base.txt"
    target.unlink()
    target.symlink_to("/etc/passwd")
    with pytest.raises(GitPreflightError, match="path is unsafe|path is not a regular"):
        salvage_inventory(repository, base_head=base, allowed_paths=("src",))


def test_salvage_refuses_a_fifo_that_git_omits_from_untracked_inventory(repository: Path):
    source = repository / "src"
    base = observe_repository(repository).head
    fifo = source / "candidate.fifo"
    os.mkfifo(fifo)
    with pytest.raises(GitPreflightError, match="not a regular"):
        salvage_inventory(repository, base_head=base, allowed_paths=("src",))


def test_salvage_marks_binary_tracked_diff_as_non_renderable_binary(repository: Path):
    base = observe_repository(repository).head
    (repository / "src" / "base.txt").write_bytes(b"\x00binary candidate\xff")
    objects = salvage_inventory(repository, base_head=base, allowed_paths=("src",))
    assert len(objects) == 1
    assert objects[0].kind == "tracked_diff"
    assert objects[0].content_kind == "binary"


def test_salvage_enforces_positive_object_and_aggregate_byte_limits(repository: Path):
    base = observe_repository(repository).head
    (repository / "src" / "one.txt").write_text("one\n", encoding="utf-8")
    (repository / "src" / "two.txt").write_text("two\n", encoding="utf-8")
    with pytest.raises(GitPreflightError, match="object count"):
        salvage_inventory(repository, base_head=base, allowed_paths=("src",), max_objects=1)
    with pytest.raises(GitPreflightError, match="total bytes"):
        salvage_inventory(
            repository, base_head=base, allowed_paths=("src",), max_total_bytes=7,
        )
    with pytest.raises(GitPreflightError, match="limits must be positive"):
        salvage_inventory(repository, base_head=base, allowed_paths=("src",), max_total_bytes=0)


def test_state_root_requires_tracked_ignore_not_local_exclude(repository: Path):
    (repository / ".gitignore").write_text(".workflow-state/\n", encoding="utf-8")
    git(repository, "add", ".gitignore")
    git(repository, "commit", "-m", "test: ignore coordinator state")
    preflight_state_root(repository, Path(".workflow-state"))


@pytest.mark.parametrize("staged", [False, True])
def test_state_root_rejects_uncommitted_tracked_ignore_authority(repository: Path, staged: bool):
    (repository / ".gitignore").write_text("other-state/\n", encoding="utf-8")
    git(repository, "add", ".gitignore")
    git(repository, "commit", "-m", "test: unrelated ignored root")
    (repository / ".gitignore").write_text(".workflow-state/\n", encoding="utf-8")
    if staged:
        git(repository, "add", ".gitignore")
    with pytest.raises(GitPreflightError, match="must be committed and clean"):
        preflight_state_root(repository, Path(".workflow-state"))
    assert not (repository / ".workflow-state").exists()


@pytest.mark.parametrize("local_exclude", [False, True])
def test_state_root_unignored_or_local_only_fails_before_write(repository: Path, local_exclude: bool):
    if local_exclude:
        (repository / ".git" / "info" / "exclude").write_text(
            ".workflow-state/\n", encoding="utf-8"
        )
    with pytest.raises(GitPreflightError, match="tracked repository .gitignore rule"):
        preflight_state_root(repository, Path(".workflow-state"))
    assert not (repository / ".workflow-state").exists()


def test_observation_proves_zero_one_and_many_commits(repository: Path):
    base = observe_repository(repository).head
    zero = observe_hop(repository, base_head=base, allowed_paths=("src",))
    assert zero.base_head == zero.end_head and zero.actual_commits == ()
    one_head = commit(repository, "src/one.txt", "one\n")
    one = observe_hop(repository, base_head=base, allowed_paths=("src",))
    assert one.actual_commits == (one_head,)
    two_head = commit(repository, "src/two.txt", "two\n")
    many = observe_hop(repository, base_head=base, allowed_paths=("src",))
    assert many.actual_commits == (one_head, two_head)


def test_actual_commits_override_correct_omitted_and_invented_claims(repository: Path):
    base = observe_repository(repository).head
    actual = commit(repository, "src/change.txt", "change\n")
    correct = observe_hop(repository, base_head=base, claimed_commits=(actual,), allowed_paths=("src",))
    omitted = observe_hop(repository, base_head=base, claimed_commits=(), allowed_paths=("src",))
    invented = observe_hop(repository, base_head=base, claimed_commits=("deadbeef",), allowed_paths=("src",))
    assert correct.claim_mismatch is False
    assert omitted.claim_mismatch is True and omitted.actual_commits == (actual,)
    assert invented.claim_mismatch is True and invented.actual_commits == (actual,)


def test_hidden_scope_policy_and_safety_anomalies_are_git_facts(repository: Path):
    base = observe_repository(repository).head
    commit(repository, "secret/policy.yaml", "changed\n")
    delta = observe_hop(
        repository,
        base_head=base,
        claimed_commits=(),
        allowed_paths=("src",),
        pinned_paths=("secret/policy.yaml",),
        max_commits=0,
    )
    assert delta.claim_mismatch is True
    assert "out-of-scope changed path: secret/policy.yaml" in delta.anomalies
    assert "pinned policy/profile mutation: secret/policy.yaml" in delta.anomalies
    assert "commit safety-cap breach" in delta.anomalies


def test_divergence_and_forbidden_merge_are_detected(repository: Path):
    base = observe_repository(repository).head
    git(repository, "checkout", "-b", "other")
    commit(repository, "src/other.txt", "other\n")
    git(repository, "checkout", "-")
    commit(repository, "src/main.txt", "main\n")
    git(repository, "merge", "--no-ff", "other", "-m", "test: merge")
    merged = observe_hop(repository, base_head=base, allowed_paths=("src",))
    assert "forbidden merge commit" in merged.anomalies
    git(repository, "checkout", "other")
    divergent = observe_hop(repository, base_head=merged.end_head)
    assert "divergent or rewritten ancestry" in divergent.anomalies


@pytest.mark.parametrize("base", ["not-a-real-object", "blob"])
def test_invalid_base_anchor_is_not_reported_as_divergence(repository: Path, base: str):
    if base == "blob":
        base = subprocess.run(
            ("git", "-C", str(repository), "hash-object", "-w", "--stdin"),
            input="not a commit\n",
            text=True,
            check=True,
            capture_output=True,
        ).stdout.strip()
    delta = observe_hop(repository, base_head=base)
    assert "unresolved base anchor" in delta.anomalies
    assert "divergent or rewritten ancestry" not in delta.anomalies


def test_postcondition_requires_clean_final_state(repository: Path):
    base = observe_repository(repository).head
    commit(repository, "src/committed.txt", "ok\n")
    (repository / "src" / "committed.txt").write_text("dirty\n", encoding="utf-8")
    delta = observe_hop(repository, base_head=base, allowed_paths=("src",))
    assert "dirty tracked state" in delta.anomalies


def test_policy_bound_evidence_covers_pass_fail_and_runtime_resolution_error(repository: Path):
    definitions = {
        "git_version": EvidenceCommand(("git", "--version"), 10),
        "diff_hygiene": EvidenceCommand(("git", "diff", "--check"), 10),
    }
    prepared = {
        command.command_name: command
        for command in prepare_evidence_commands(
            ("git_version", "diff_hygiene"), definitions, repository
        )
    }
    passed = PRODUCTION_EVIDENCE_RUNNER.observe(prepared["git_version"])
    assert passed.status == "pass"
    assert passed.command[1:] == ("--version",)
    assert passed.argv_digest
    (repository / "src" / "base.txt").write_text("line   \n", encoding="utf-8")
    failed = PRODUCTION_EVIDENCE_RUNNER.observe(prepared["diff_hygiene"])
    assert failed.status == "fail"

    executable = repository / "temporary-check"
    executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    executable.chmod(0o755)
    temporary = prepare_evidence_commands(
        ("temporary",),
        {"temporary": EvidenceCommand(("./temporary-check",), 10)},
        repository,
    )[0]
    executable.unlink()
    errored = PRODUCTION_EVIDENCE_RUNNER.observe(temporary)
    assert errored.status == "error"
    assert errored.error_class == "resolution:ExecutableResolutionError"


def test_marker_recovery_preserves_actual_commits_requires_resume_and_charges_once(repository: Path):
    workflow = profile({"work": phase({"done": route("complete")})})
    run = run_for(workflow, budget=2)
    base = observe_repository(repository).head
    run = replace(run, current_head=base, baseline_head=base)
    marker = DispatchMarker(1, run.run_id, "H001", 1, "INV-1", base, 1)
    actual = commit(repository, "src/provider.txt", "provider did work\n")
    facts = observe_hop(repository, base_head=base, allowed_paths=("src",))
    reconciled = recover_uncertain_dispatch(
        run, marker, current_head=facts.end_head, actual_commits=facts.actual_commits
    )
    repeated = recover_uncertain_dispatch(reconciled, marker, current_head=actual)
    assert reconciled.status is RunStatus.RECONCILE_REQUIRED and reconciled.hop_used == 1
    assert reconciled.hops[0].actual_commits == (actual,)
    assert repeated.hop_used == 1 and repeated.current_head == actual
    assert resume_after_reconcile(repeated, workflow, current_head=actual).status is RunStatus.READY


def test_marker_without_mutation_is_charged_once_and_marker_absence_is_free(repository: Path):
    workflow = profile({"work": phase({"done": route("complete")})})
    run = run_for(workflow, budget=2)
    head = observe_repository(repository).head
    run = replace(run, current_head=head, baseline_head=head)
    assert recover_uncertain_dispatch(run, None, current_head=head) == run
    marker = DispatchMarker(1, run.run_id, "H001", 1, "INV-1", head, 1)
    recovered = recover_uncertain_dispatch(run, marker, current_head=head)
    assert recovered.hop_used == 1 and recovered.hops[0].actual_commits == ()

@pytest.mark.parametrize("renames", ["true", "false", "copies"])
@pytest.mark.parametrize("inside", [False, True])
@pytest.mark.parametrize("move", [True, False])
def test_range_observation_includes_both_rename_leaves(repository: Path, renames: str, inside: bool, move: bool):
    git(repository, "config", "diff.renames", renames)
    source = "src/base.txt" if inside else "outside.txt"
    content = "".join(f"line {i}\n" for i in range(30))
    (repository / source).write_text(content, encoding="utf-8")
    git(repository, "add", source)
    git(repository, "commit", "-m", "test: source content")
    base = git(repository, "rev-parse", "HEAD")
    if move:
        git(repository, "mv", source, "src/new.txt")
    else:
        (repository / source).unlink()
        (repository / "src/new.txt").write_text(content + "extra\n", encoding="utf-8")
        git(repository, "add", "-A")
    git(repository, "commit", "-m", "test: move content")
    delta = observe_hop(repository, base_head=base, allowed_paths=("src",))
    assert set(delta.changed_paths) == {source, "src/new.txt"}
    assert (f"out-of-scope changed path: {source}" in delta.anomalies) is not inside


@pytest.mark.parametrize("renames", ["true", "false", "copies"])
def test_salvage_staged_rename_checks_source_and_captures_both_leaves(repository: Path, renames: str):
    git(repository, "config", "diff.renames", renames)
    (repository / "outside.txt").write_text("base\n", encoding="utf-8")
    git(repository, "add", "outside.txt")
    git(repository, "commit", "-m", "test: source")
    base = git(repository, "rev-parse", "HEAD")
    git(repository, "mv", "outside.txt", "src/new.txt")
    with pytest.raises(GitPreflightError, match="outside.txt"):
        salvage_inventory(repository, base_head=base, allowed_paths=("src",))
    objects = salvage_inventory(repository, base_head=base, allowed_paths=("src", "outside.txt"))
    assert len(objects) == 1
    assert b"a/outside.txt" in objects[0].content and b"b/src/new.txt" in objects[0].content

@pytest.mark.parametrize("renames", ["true", "false", "copies"])
def test_operator_reports_both_range_leaves(repository: Path, renames: str):
    from workflow_coordinator.model import Hop
    from workflow_coordinator.operator import _reconstructed_context, _summary

    git(repository, "config", "diff.renames", renames)
    base = git(repository, "rev-parse", "HEAD")
    git(repository, "mv", "src/base.txt", "src/new.txt")
    git(repository, "commit", "-m", "test: move")
    head = git(repository, "rev-parse", "HEAD")
    workflow = profile({"work": phase({"done": route("complete")})})
    hop = Hop("H001", 1, "work", "worker", "fresh", "start", "end", base, head, (head,), "completed", "completed", (), (), "done", None, "done", "agent")
    run = replace(run_for(workflow), baseline_head=base, current_head=head, hops=(hop,))
    summary = _summary(repository, run, None)
    assert set(summary["changed_paths"]) == {"src/base.txt", "src/new.txt"}
    assert set(summary["hops"][0]["changed_paths"]) == {"src/base.txt", "src/new.txt"}
    context = _reconstructed_context(run, workflow, repository, (), ())[0].content
    assert "prior_changed_paths=src/base.txt,src/new.txt" in context


# B5-C2: a directory-shaped CommitIntent path is named in trusted_commit's refusal.
# The check is keyed on the intent paths Git does not report as changed
# ("missing"), so it can only change the text of a refusal that already happens.

_DIRECTORY_DIAGNOSTIC = "commit intent path is a directory, not a leaf file"


def _commit_intent(repository: Path, base: str, paths: tuple[str, ...], *, allowed=("src",), before_mutation=None):
    return trusted_commit(
        repository, expected_repository=repository, base_head=base, allowed_paths=allowed,
        intent=CommitIntent(paths, "fix: WI-1 H001 intent paths"),
        work_item_id="WI-1", hop_id="H001", phase="work", requested_route="done",
        before_mutation=before_mutation,
    )


def _assert_refused_untouched(repository: Path, base: str, mutation_calls: list) -> None:
    assert git(repository, "rev-parse", "HEAD") == base
    assert git(repository, "diff", "--cached", "--name-only") == ""
    assert mutation_calls == []


def test_directory_intent_path_with_changed_leaves_beneath_is_named_not_the_leaves(repository: Path):
    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "newdir").mkdir()
    (repository / "src" / "newdir" / "a.txt").write_text("a\n", encoding="utf-8")
    (repository / "src" / "newdir" / "b.txt").write_text("b\n", encoding="utf-8")
    calls: list = []
    with pytest.raises(TrustedCommitError) as refused:
        _commit_intent(repository, base, ("src/newdir",), before_mutation=calls.append)
    assert str(refused.value) == f"{_DIRECTORY_DIAGNOSTIC}: src/newdir"
    assert "unexpected dirty path" not in str(refused.value)
    assert "src/newdir/a.txt" not in str(refused.value)
    _assert_refused_untouched(repository, base, calls)
    assert (repository / "src" / "newdir" / "a.txt").exists()


def test_directory_intent_text_matches_the_bounded_path_commit_diagnostic(repository: Path):
    from workflow_coordinator.git_facts import NewPathCommitIntent, bounded_path_commit

    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "newdir").mkdir()
    (repository / "src" / "newdir" / "a.txt").write_text("a\n", encoding="utf-8")
    with pytest.raises(TrustedCommitError) as bounded:
        bounded_path_commit(
            repository, expected_repository=repository, base_head=base, allowed_paths=("src",),
            intent=NewPathCommitIntent(("src/newdir",), "feat: WI-1 H001 add directory"),
            work_item_id="WI-1", hop_id="H001",
        )
    with pytest.raises(TrustedCommitError) as trusted:
        _commit_intent(repository, base, ("src/newdir",))
    assert str(trusted.value) == str(bounded.value)


@pytest.mark.parametrize("shape", ["empty_new_directory", "existing_unchanged_directory"])
def test_directory_intent_path_with_nothing_beneath_is_named_not_generic_missing(repository: Path, shape: str):
    base = git(repository, "rev-parse", "HEAD")
    if shape == "empty_new_directory":
        (repository / "src" / "emptydir").mkdir()
        path = "src/emptydir"
    else:
        path = "src"
    calls: list = []
    with pytest.raises(TrustedCommitError) as refused:
        _commit_intent(repository, base, (path,), before_mutation=calls.append)
    assert str(refused.value) == f"{_DIRECTORY_DIAGNOSTIC}: {path}"
    assert "no worktree mutation" not in str(refused.value)
    _assert_refused_untouched(repository, base, calls)


def test_every_directory_among_the_missing_paths_is_named_in_sorted_order(repository: Path):
    base = git(repository, "rev-parse", "HEAD")
    for name in ("b_dir", "a_dir"):
        (repository / "src" / name).mkdir()
        (repository / "src" / name / "x.txt").write_text("x\n", encoding="utf-8")
    with pytest.raises(TrustedCommitError) as refused:
        _commit_intent(repository, base, ("src/b_dir", "src/a_dir"))
    assert str(refused.value) == (
        f"{_DIRECTORY_DIAGNOSTIC}: src/a_dir; {_DIRECTORY_DIAGNOSTIC}: src/b_dir"
    )


def test_a_non_directory_missing_path_is_not_named_when_a_directory_is_present(repository: Path):
    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "newdir").mkdir()
    (repository / "src" / "newdir" / "a.txt").write_text("a\n", encoding="utf-8")
    with pytest.raises(TrustedCommitError) as refused:
        _commit_intent(repository, base, ("src/absent.txt", "src/newdir"))
    assert str(refused.value) == f"{_DIRECTORY_DIAGNOSTIC}: src/newdir"
    assert git(repository, "rev-parse", "HEAD") == base


def test_a_deletion_named_in_the_intent_still_commits(repository: Path):
    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "base.txt").unlink()
    committed = _commit_intent(repository, base, ("src/base.txt",))
    assert committed.commit == git(repository, "rev-parse", "HEAD") != base
    assert committed.delta.changed_paths == ("src/base.txt",)
    assert git(repository, "status", "--porcelain") == ""


def test_a_tracked_file_replaced_by_a_directory_still_commits_when_the_intent_names_both(repository: Path):
    # The file is reported by Git as a deletion, so it is not "missing"; a check
    # keyed on every validated intent path would refuse this commit.
    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "base.txt").unlink()
    (repository / "src" / "base.txt").mkdir()
    (repository / "src" / "base.txt" / "inner.txt").write_text("inner\n", encoding="utf-8")
    committed = _commit_intent(repository, base, ("src/base.txt", "src/base.txt/inner.txt"))
    assert committed.commit == git(repository, "rev-parse", "HEAD") != base
    assert set(committed.delta.changed_paths) == {"src/base.txt", "src/base.txt/inner.txt"}
    assert git(repository, "show", "HEAD:src/base.txt/inner.txt") == "inner"
    assert git(repository, "status", "--porcelain") == ""


def test_a_leaf_exact_intent_commits_unchanged(repository: Path):
    base = git(repository, "rev-parse", "HEAD")
    (repository / "src" / "new.txt").write_text("new\n", encoding="utf-8")
    (repository / "src" / "base.txt").write_text("changed\n", encoding="utf-8")
    calls: list = []
    committed = _commit_intent(
        repository, base, ("src/base.txt", "src/new.txt"), before_mutation=calls.append,
    )
    assert committed.commit == git(repository, "rev-parse", "HEAD") != base
    assert set(committed.delta.changed_paths) == {"src/base.txt", "src/new.txt"}
    assert len(calls) == 1
    assert git(repository, "status", "--porcelain") == ""


def test_an_out_of_scope_directory_is_refused_for_scope_before_the_directory_diagnostic(repository: Path):
    base = git(repository, "rev-parse", "HEAD")
    (repository / "docs" / "newdir").mkdir(parents=True)
    (repository / "docs" / "newdir" / "a.txt").write_text("a\n", encoding="utf-8")
    with pytest.raises(TrustedCommitError, match="outside authorized scope: docs/newdir") as refused:
        _commit_intent(repository, base, ("docs/newdir",), allowed=("src",))
    assert _DIRECTORY_DIAGNOSTIC not in str(refused.value)
    assert git(repository, "rev-parse", "HEAD") == base


@pytest.mark.parametrize("shape", ["absent_path", "parent_is_a_file"])
def test_a_missing_path_that_is_not_a_directory_keeps_the_generic_refusal(repository: Path, shape: str):
    base = git(repository, "rev-parse", "HEAD")
    path = "src/absent.txt" if shape == "absent_path" else "src/base.txt/inner.txt"
    calls: list = []
    with pytest.raises(TrustedCommitError) as refused:
        _commit_intent(repository, base, (path,), before_mutation=calls.append)
    assert str(refused.value) == f"commit intent path has no worktree mutation: {path}"
    _assert_refused_untouched(repository, base, calls)
