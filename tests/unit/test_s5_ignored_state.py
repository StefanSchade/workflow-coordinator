"""S5 / D4: agent-written Git-ignored state inside writable grants is refused by name.

Layer 1 of `docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc`
(<<qualification>>, AC-6 for I-6): deterministic Git fixtures, no provider.
The Coordinator fingerprints the Git-ignored entries inside a Hop's writable
repository grants before the provider is dispatched and again before trusted
evidence; any difference stops the Run before the first evidence command,
through the existing ``mechanical_preemption:`` human stop that ``wfc
resume`` refuses. State present before dispatch and left alone -- whatever
checkout preparation provided -- is never refused, and nothing is purged.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from workflow_coordinator import git_facts
from workflow_coordinator import vertical
from workflow_coordinator.adapter import (
    AgentExecutionOutcome,
    ExecutionNotStartedError,
    ExecutionResultValidationError,
)
from workflow_coordinator.execution_launcher import (
    derive_boundary_grant,
    writable_repository_grant_roots,
)
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.git_facts import (
    IGNORED_STATE_DIAGNOSTIC_MAX_PATHS,
    IgnoredStateCheckError,
    ignored_state_anomaly,
    ignored_state_changes,
    snapshot_ignored_state,
)
from workflow_coordinator.hop_journal import (
    COMMIT_OBSERVED,
    EVIDENCE_ATTEMPT_STARTED,
    HOP_ACCEPTED,
    IGNORED_STATE_CHECK_PASSED,
    HopIdentity,
    HopJournalWriter,
    read_hop_journal,
)
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.reducer import (
    diagnose_mechanical_recovery_eligibility,
    diagnose_quiescent_interruption_recovery_eligibility,
)
from workflow_coordinator.slice4 import register_checkout, run_real_one_hop
from workflow_coordinator.vertical import IgnoredStateRejection, run_one_hop
from tests.support import phase, prepared_evidence, profile, route, run_for, simulated_observation

pytestmark = pytest.mark.ftr("FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION")

IGNORE_RULES = "__pycache__/\n*.log\n/target/\ncache/\n"
PREPARED_PYC = b"\x00prepared bytecode\x00"


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A committed repository plus untracked, ignored state that stands for
    what authorized checkout preparation leaves before the first Hop: a
    bytecode cache, a nested cache tree, an ignored file and symlink inside
    the ``src`` grant, and a build tree outside every grant."""

    repo = tmp_path / "repo"
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "config", "user.name", "Fixture")
    (repo / ".gitignore").write_text(IGNORE_RULES, encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("print('app')\n", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.md").write_text("guide\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "test: baseline")
    (repo / "src" / "pkg" / "__pycache__").mkdir(parents=True)
    (repo / "src" / "pkg" / "__pycache__" / "app.cpython-313.pyc").write_bytes(PREPARED_PYC)
    (repo / "src" / "cache" / "deep").mkdir(parents=True)
    (repo / "src" / "cache" / "store.bin").write_bytes(b"\x01" * 4096)
    (repo / "src" / "cache" / "deep" / "index.log").write_text("indexed\n", encoding="utf-8")
    (repo / "src" / "tool.log").write_text("prepared\n", encoding="utf-8")
    os.symlink("tool.log", repo / "src" / "current.log")
    (repo / "target" / "debug").mkdir(parents=True)
    (repo / "target" / "debug" / "build.log").write_text("built\n", encoding="utf-8")
    assert git(repo, "status", "--porcelain") == ""
    return repo


def observed(repository: Path, grants: tuple[str, ...], mutate) -> tuple[tuple[str, str, str], ...]:
    before = snapshot_ignored_state(repository, grants)
    mutate(repository)
    after = snapshot_ignored_state(repository, grants)
    return tuple(
        (change.kind, change.path, change.grant)
        for change in ignored_state_changes(repository, before, after)
    )


def _rewrite_same_size_keep_mtime(repository: Path) -> None:
    target = repository / "src" / "tool.log"
    info = target.stat()
    target.write_text("PREPARED\n", encoding="utf-8")
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))


def _replace_with_directory(repository: Path) -> None:
    (repository / "src" / "tool.log").unlink()
    (repository / "src" / "tool.log").mkdir()


def _replace_with_symlink(repository: Path) -> None:
    (repository / "src" / "tool.log").unlink()
    os.symlink("app.py", repository / "src" / "tool.log")


def _retarget_symlink(repository: Path) -> None:
    (repository / "src" / "current.log").unlink()
    os.symlink("app.py", repository / "src" / "current.log")


@pytest.mark.parametrize(
    ("mutate", "expected"),
    (
        pytest.param(
            lambda repo: (repo / "src" / "planted.log").write_text("x", encoding="utf-8"),
            (("created", "src/planted.log", "src"),),
            id="created-file",
        ),
        pytest.param(
            lambda repo: (repo / "src" / "pkg" / "__pycache__" / "util.cpython-313.pyc").write_bytes(b"pyc"),
            (("created", "src/pkg/__pycache__/util.cpython-313.pyc", "src"),),
            id="created-bytecode-cache",
        ),
        pytest.param(
            lambda repo: (repo / "src" / "new" / "cache").mkdir(parents=True),
            (("created", "src/new/cache", "src"),),
            id="created-directory",
        ),
        pytest.param(
            _rewrite_same_size_keep_mtime,
            (("modified", "src/tool.log", "src"),),
            id="modified-same-size-same-mtime",
        ),
        pytest.param(
            lambda repo: (repo / "src" / "cache" / "deep" / "index.log").write_text("poison\n", encoding="utf-8"),
            (("modified", "src/cache/deep/index.log", "src"),),
            id="modified-nested-cache",
        ),
        pytest.param(
            lambda repo: (repo / "src" / "cache" / "store.bin").chmod(0o755),
            (("modified", "src/cache/store.bin", "src"),),
            id="modified-mode",
        ),
        pytest.param(
            lambda repo: (repo / "src" / "tool.log").unlink(),
            (("deleted", "src/tool.log", "src"),),
            id="deleted",
        ),
        pytest.param(
            _replace_with_directory,
            (("type changed", "src/tool.log", "src"),),
            id="file-to-directory",
        ),
        pytest.param(
            _replace_with_symlink,
            (("type changed", "src/tool.log", "src"),),
            id="file-to-symlink",
        ),
        pytest.param(
            _retarget_symlink,
            (("modified", "src/current.log", "src"),),
            id="symlink-retargeted",
        ),
    ),
)
def test_agent_written_ignored_state_inside_a_grant_is_named_with_its_kind(
    repository: Path, mutate, expected,
):
    assert observed(repository, ("src",), mutate) == expected


# WI-CCW-001 (BUG-WFC-AGENT-WRITTEN-IGNORED-STATE): the Claude adapter now sets
# CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1, so the CLI's `.claude/.cc-writes`
# no longer follows a `cd` into a grant. The check itself is unchanged: it
# knows no provider path, and a `.claude` tree written inside a grant is still
# refused like any other ignored state.

@pytest.fixture
def claude_ignoring_repository(repository: Path) -> Path:
    """``repository`` whose own ``.gitignore`` also ignores ``.claude/`` (as
    the consumer of the inventory's control Run did), with an ignored
    ``docs/.claude/prepared.json`` left by preparation."""
    with (repository / ".gitignore").open("a", encoding="utf-8") as handle:
        handle.write(".claude/\n")
    git(repository, "add", ".gitignore")
    git(repository, "commit", "-q", "-m", "test: ignore .claude")
    (repository / "docs" / ".claude").mkdir()
    (repository / "docs" / ".claude" / "prepared.json").write_text("{}\n", encoding="utf-8")
    assert git(repository, "status", "--porcelain") == ""
    return repository


def _claude_file(repo: Path) -> None:
    (repo / "src" / ".claude").mkdir()
    (repo / "src" / ".claude" / "settings.local.json").write_text("{}", encoding="utf-8")


def _claude_staging(repo: Path) -> None:
    (repo / "src" / ".claude" / "staging").mkdir(parents=True)
    (repo / "src" / ".claude" / "staging" / "w.tmp").write_text("x", encoding="utf-8")


def _claude_symlink(repo: Path) -> None:
    (repo / "src" / ".claude").mkdir()
    os.symlink("../app.py", repo / "src" / ".claude" / "link")


@pytest.mark.parametrize(
    ("mutate", "expected"),
    (
        pytest.param(
            lambda repo: (repo / "src" / ".claude" / ".cc-writes").mkdir(mode=0o700, parents=True),
            (("created", "src/.claude", "src"), ("created", "src/.claude/.cc-writes", "src")),
            id="created-cc-writes",
        ),
        pytest.param(
            _claude_staging,
            (("created", "src/.claude", "src"), ("created", "src/.claude/staging", "src"),
             ("created", "src/.claude/staging/w.tmp", "src")),
            id="created-non-empty-claude-directory",
        ),
        pytest.param(
            _claude_file,
            (("created", "src/.claude", "src"), ("created", "src/.claude/settings.local.json", "src")),
            id="created-claude-file",
        ),
        pytest.param(
            lambda repo: (repo / "docs" / ".claude" / "prepared.json").write_text('{"x": 1}\n', encoding="utf-8"),
            (("modified", "docs/.claude/prepared.json", "docs"),),
            id="modified-prepared-claude-file",
        ),
        pytest.param(
            _claude_symlink,
            (("created", "src/.claude", "src"), ("created", "src/.claude/link", "src")),
            id="created-claude-symlink",
        ),
        pytest.param(
            lambda repo: os.symlink("app.py", repo / "src" / "new.log"),
            (("created", "src/new.log", "src"),),
            id="created-symlink",
        ),
    ),
)
def test_provider_written_claude_state_inside_a_grant_is_still_refused(
    claude_ignoring_repository: Path, mutate, expected,
):
    assert observed(claude_ignoring_repository, ("src", "docs"), mutate) == expected


def test_a_large_file_is_compared_by_metadata_beyond_the_content_bound(
    repository: Path, monkeypatch: pytest.MonkeyPatch,
):
    # Above the bound no content is hashed; ctime and the inode still expose
    # a same-size rewrite whose mtime was put back.
    monkeypatch.setattr(git_facts, "IGNORED_STATE_CONTENT_HASH_MAX_BYTES", 16)
    store = repository / "src" / "cache" / "store.bin"
    before = snapshot_ignored_state(repository, ("src",))
    fingerprint = dict((path, fp) for path, _, fp in before.entries)["src/cache/store.bin"]
    assert fingerprint[0] == "file" and fingerprint[-1] is None
    info = store.stat()
    store.write_bytes(b"\x02" * 4096)
    os.utime(store, ns=(info.st_atime_ns, info.st_mtime_ns))
    after = snapshot_ignored_state(repository, ("src",))
    assert [
        (change.kind, change.path) for change in ignored_state_changes(repository, before, after)
    ] == [("modified", "src/cache/store.bin")]


def test_unchanged_preparation_state_that_the_agent_only_reads_is_not_refused(repository: Path):
    def read_everything(repo: Path) -> None:
        for directory, names, files in os.walk(repo / "src"):
            os.listdir(directory)
            for name in files:
                path = Path(directory) / name
                if path.is_file():
                    path.read_bytes()
        os.readlink(repo / "src" / "current.log")

    before = snapshot_ignored_state(repository, ("src",))
    assert {path for path, _, _ in before.entries} == {
        "src/cache", "src/cache/deep", "src/cache/deep/index.log", "src/cache/store.bin",
        "src/current.log", "src/pkg/__pycache__", "src/pkg/__pycache__/app.cpython-313.pyc",
        "src/tool.log",
    }
    read_everything(repository)
    assert ignored_state_changes(
        repository, before, snapshot_ignored_state(repository, ("src",))
    ) == ()


def test_ignored_state_outside_every_grant_is_never_examined(repository: Path):
    target = repository / "target"
    before = snapshot_ignored_state(repository, ("src", "docs"))
    assert not any(path.startswith("target") for path, _, _ in before.entries)
    (target / "debug" / "build.log").write_text("poisoned outside the grant\n", encoding="utf-8")
    (target / "planted.log").write_text("x", encoding="utf-8")
    if os.geteuid() != 0:
        # Unreadable: any attempt to walk it would fail closed instead.
        target.chmod(0)
    try:
        after = snapshot_ignored_state(repository, ("src", "docs"))
    finally:
        target.chmod(0o755)
    assert ignored_state_changes(repository, before, after) == ()


def test_a_grant_below_an_ignored_directory_is_walked_only_at_the_grant(repository: Path):
    (repository / "target" / "release").mkdir()
    (repository / "target" / "release" / "other.log").write_text("x", encoding="utf-8")
    snapshot = snapshot_ignored_state(repository, ("target/debug",))
    assert [path for path, _, _ in snapshot.entries] == ["target/debug", "target/debug/build.log"]
    assert observed(
        repository, ("target/debug",),
        lambda repo: (repo / "target" / "release" / "other.log").write_text("y", encoding="utf-8"),
    ) == ()


def test_file_and_creation_grants_cover_exactly_their_own_path(repository: Path):
    def mutate(repo: Path) -> None:
        (repo / "notes").mkdir()
        (repo / "notes" / "new.log").write_text("created at the creation grant\n", encoding="utf-8")
        (repo / "notes" / "beside.log").write_text("outside every grant\n", encoding="utf-8")
        (repo / "src" / "tool.log").write_text("changed file grant\n", encoding="utf-8")
        (repo / "src" / "other.log").write_text("outside every grant\n", encoding="utf-8")

    assert observed(repository, ("notes/new.log", "src/tool.log"), mutate) == (
        ("created", "notes/new.log", "notes/new.log"),
        ("modified", "src/tool.log", "src/tool.log"),
    )


def test_a_symlink_is_recorded_by_its_target_and_never_followed(repository: Path, tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.log").write_text("outside the repository\n", encoding="utf-8")

    def mutate(repo: Path) -> None:
        os.symlink(outside, repo / "src" / "escape.log")
        (outside / "secret.log").write_text("changed outside\n", encoding="utf-8")

    assert observed(repository, ("src",), mutate) == (("created", "src/escape.log", "src"),)
    entries = snapshot_ignored_state(repository, ("src",)).entries
    assert ("src/escape.log", "src", ("symlink", str(outside))) in entries
    assert not any(path.startswith("src/escape.log/") for path, _, _ in entries)


def test_a_grant_beyond_a_symlinked_directory_is_not_followed_and_adds_no_refusal(
    repository: Path, tmp_path: Path,
):
    # Possible only under `direct`, where nothing refused such a scope entry:
    # the content lies outside the repository tree and is never walked.
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "x.log").write_text("outside\n", encoding="utf-8")
    os.symlink(outside, repository / "linked")
    snapshot = snapshot_ignored_state(repository, ("linked/x.log", "src"))
    assert not any(path.startswith("linked") for path, _, _ in snapshot.entries)
    assert any(path == "src/tool.log" for path, _, _ in snapshot.entries)


def test_a_previously_ignored_path_that_is_no_longer_ignored_is_left_to_the_worktree_observation(
    repository: Path,
):
    # Un-ignoring keeps the file: it is now an untracked, non-ignored path,
    # which the existing worktree observation reports; it was not deleted.
    def mutate(repo: Path) -> None:
        (repo / ".gitignore").write_text(IGNORE_RULES.replace("*.log\n", ""), encoding="utf-8")

    assert observed(repository, ("src",), mutate) == ()
    assert "?? src/tool.log" in git(repository, "status", "--porcelain", "--untracked-files=all")


def test_cap_exhaustion_fails_closed_by_name(repository: Path):
    with pytest.raises(IgnoredStateCheckError, match=r"more than 3 Git-ignored entries .*refused rather than skipped"):
        snapshot_ignored_state(repository, ("src",), max_entries=3)


def test_the_diagnostic_names_paths_and_grant_and_is_bounded_with_a_count(repository: Path):
    total = IGNORED_STATE_DIAGNOSTIC_MAX_PATHS + 5

    def mutate(repo: Path) -> None:
        for index in range(total):
            (repo / "src" / f"planted-{index:02d}.log").write_text("x", encoding="utf-8")

    before = snapshot_ignored_state(repository, ("src",))
    mutate(repository)
    changes = ignored_state_changes(repository, before, snapshot_ignored_state(repository, ("src",)))
    anomaly = ignored_state_anomaly(changes)
    assert anomaly is not None
    assert anomaly.startswith(
        f"agent-written Git-ignored state inside writable repository grants ({total} paths), "
        "refused before trusted evidence: created src/planted-00.log (grant src); "
    )
    assert anomaly.count("created ") == IGNORED_STATE_DIAGNOSTIC_MAX_PATHS
    assert anomaly.endswith("; and 5 more not listed")
    assert ignored_state_anomaly(()) is None


def test_a_crafted_path_name_cannot_break_the_diagnostic_line(repository: Path):
    name = "evil;\nname.log"
    assert observed(
        repository, ("src",), lambda repo: (repo / "src" / name).write_text("x", encoding="utf-8"),
    ) == (("created", f"src/{name}", "src"),)
    before = snapshot_ignored_state(repository, ("src",))
    (repository / "src" / name).unlink()
    anomaly = ignored_state_anomaly(
        ignored_state_changes(repository, before, snapshot_ignored_state(repository, ("src",)))
    )
    assert anomaly is not None and "\n" not in anomaly
    assert json.dumps(f"src/{name}") in anomaly


def test_no_grant_computes_nothing(repository: Path, monkeypatch: pytest.MonkeyPatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("no Git call for a Hop without a writable grant")

    monkeypatch.setattr(git_facts, "_run_git_raw", forbidden)
    assert snapshot_ignored_state(repository, ()) == git_facts.IgnoredStateSnapshot((), ())
    assert writable_repository_grant_roots(repository, ()) == ()


def test_grant_roots_are_the_launcher_grants(repository: Path):
    assert writable_repository_grant_roots(
        repository, ("src", "src/app.py", "docs/new.md")
    ) == ("docs/new.md", "src")
    # An absent declared durable artifact is granted as its existing
    # ancestor directory, exactly as `derive_boundary_grant` binds it.
    assert writable_repository_grant_roots(
        repository, ("docs/reviews/r.md",), ("docs/reviews/r.md",)
    ) == ("docs",)
    scope = ("src", "docs/guide.md", "notes/new.log", "docs/reviews/r.md")
    artifacts = ("docs/reviews/r.md",)
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=repository, authorized_scope=scope, artifact_paths=artifacts,
    )
    assert writable_repository_grant_roots(repository, scope, artifacts) == tuple(sorted(
        (*grant.writable_repository_paths, *grant.creatable_repository_paths)
    ))


# ---------------------------------------------------------------------------
# The Hop: refusal before trusted evidence through the existing stop route.
# ---------------------------------------------------------------------------

ENVELOPE = json.dumps({
    "schema_version": 1, "run_id": "RUN-1", "hop_id": "H001", "invocation_id": "INV-1",
    "result": {
        "schema_version": 1, "status": "completed", "requested_route": "done",
        "scope_changed": False, "requires_human": False, "escalation": None,
        "findings": [], "claimed_commits": [], "commit_intent": None,
        "evidence_refs": [], "summary": "done",
    },
})


class Agent:
    """A fake provider that changes the checkout, then answers."""

    def __init__(self, mutate=None):
        self.mutate = mutate
        self.calls = 0

    def execute(self, request):
        self.calls += 1
        if self.mutate is not None:
            self.mutate(request.repository)
        return AgentExecutionOutcome(ENVELOPE, 0, False, "", "")


class RecordingRunner:
    def __init__(self):
        self.calls: list[str] = []

    def observe(self, command):
        self.calls.append(command.command_name)
        return simulated_observation(command)


def _hop(repository: Path, agent: Agent, *, scope=("src",), journal: Path | None = None):
    workflow = profile({
        "work": replace(
            phase({"done": route("complete")}), evidence=("task-check",), authorized_scope=scope,
        ),
    })
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    runner = RecordingRunner()
    hop_journal = (
        None if journal is None
        else HopJournalWriter(journal, identity=HopIdentity("RUN-1", "H001", 1, "INV-1"))
    )
    result = run_one_hop(
        run, workflow, repository, agent,
        {name: PromptComponent(name, f"docs/{name}.txt", "PIN", "x") for name in ("worker", "testing")},
        agent_operating_contract=load_agent_operating_contract(),
        persona="fixture worker", task_payload="tiny", invocation_id="INV-1",
        evidence_runner=runner,
        evidence_commands=prepared_evidence(repository, ("task-check",)),
        hop_journal=hop_journal,
    )
    return result, runner


PLANTED = (
    "agent-written Git-ignored state inside writable repository grants (1 path), "
    "refused before trusted evidence: created src/planted.log (grant src)"
)


def test_planted_ignored_state_stops_before_evidence_through_the_existing_mechanical_stop(
    repository: Path,
):
    agent = Agent(lambda repo: (repo / "src" / "planted.log").write_text("x", encoding="utf-8"))
    result, runner = _hop(repository, agent)

    assert agent.calls == 1
    assert runner.calls == []
    assert result.observations == ()
    # The plan is still named, so "planned and never reached" stays visible.
    assert [item.command_name for item in result.required_evidence] == ["task-check"]
    stopped = result.reduction.run
    assert stopped.status.value == "awaiting_human"
    assert stopped.stop_reason == f"mechanical_preemption:{PLANTED}"
    assert stopped.anomalies == (PLANTED,)
    assert stopped.hops[-1].stop_reason == f"mechanical_preemption:{PLANTED}"
    # No purge: the planted file is still there for the operator to inspect.
    assert (repository / "src" / "planted.log").read_text(encoding="utf-8") == "x"
    # The resume classification is the dirty-worktree one: refused by name.
    assert diagnose_mechanical_recovery_eligibility(stopped) == (
        None, f"the stop reason is not the recoverable durable-artifact anomaly class: {PLANTED}",
    )
    diagnosis = lifecycle._diagnose_recovery(stopped)
    assert diagnosis.in_scope and diagnosis.proven is None
    assert diagnosis.refusal == (
        f"the stop reason is not the recoverable durable-artifact anomaly class: {PLANTED}"
    )


CC_WRITES = (
    "agent-written Git-ignored state inside writable repository grants (2 paths), "
    "refused before trusted evidence: created src/.claude (grant src); "
    "created src/.claude/.cc-writes (grant src)"
)


def test_a_provider_written_cc_writes_directory_still_stops_before_evidence(
    claude_ignoring_repository: Path, monkeypatch: pytest.MonkeyPatch,
):
    """WI-CCW-001: the inventory's control stop, unchanged, whatever the
    Coordinator's own environment holds; nothing is cleaned up."""
    monkeypatch.setenv("CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR", "1")
    agent = Agent(lambda repo: (repo / "src" / ".claude" / ".cc-writes").mkdir(mode=0o700, parents=True))
    result, runner = _hop(claude_ignoring_repository, agent)

    assert agent.calls == 1
    assert runner.calls == []
    stopped = result.reduction.run
    assert stopped.status.value == "awaiting_human"
    assert stopped.stop_reason == f"mechanical_preemption:{CC_WRITES}"
    assert stopped.anomalies == (CC_WRITES,)
    assert (claude_ignoring_repository / "src" / ".claude" / ".cc-writes").is_dir()


def test_a_hop_that_writes_no_ignored_state_runs_evidence_and_completes(repository: Path):
    def work(repo: Path) -> None:
        # The agent reads the prepared ignored state and runs a gate-like
        # command that writes nothing ignored.
        (repo / "src" / "pkg" / "__pycache__" / "app.cpython-313.pyc").read_bytes()
        (repo / "src" / "cache" / "store.bin").read_bytes()

    result, runner = _hop(repository, Agent(work))

    assert runner.calls == ["task-check"]
    assert result.reduction.run.status.value == "completed"
    assert result.reduction.run.anomalies == ()


def test_a_hop_without_a_writable_grant_is_not_examined(
    repository: Path, monkeypatch: pytest.MonkeyPatch,
):
    def forbidden(*args, **kwargs):
        raise AssertionError("no ignored-state snapshot for a read-only Hop")

    monkeypatch.setattr(vertical, "snapshot_ignored_state", forbidden)
    agent = Agent(lambda repo: (repo / "src" / "planted.log").write_text("x", encoding="utf-8"))
    result, runner = _hop(repository, agent, scope=())

    assert runner.calls == ["task-check"]
    assert result.reduction.run.status.value == "completed"


def test_a_snapshot_that_cannot_be_taken_refuses_the_dispatch_as_not_started(
    repository: Path, monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(git_facts, "IGNORED_STATE_MAX_ENTRIES", 2)
    agent = Agent()
    with pytest.raises(
        ExecutionNotStartedError,
        match=r"^Git-ignored state inside writable repository grants could not be checked before dispatch: more than 2",
    ):
        _hop(repository, agent)
    assert agent.calls == 0


def test_a_comparison_that_cannot_complete_stops_before_evidence(
    repository: Path, monkeypatch: pytest.MonkeyPatch,
):
    def flood(repo: Path) -> None:
        monkeypatch.setattr(git_facts, "IGNORED_STATE_MAX_ENTRIES", 9)
        for index in range(3):
            (repo / "src" / f"flood-{index}.log").write_text("x", encoding="utf-8")

    result, runner = _hop(repository, Agent(flood))

    assert runner.calls == []
    stopped = result.reduction.run
    assert stopped.status.value == "awaiting_human"
    assert stopped.stop_reason.startswith(
        "mechanical_preemption:Git-ignored state inside writable repository grants could not be "
        "checked, refused before trusted evidence: more than 9 Git-ignored entries"
    )
    assert diagnose_mechanical_recovery_eligibility(stopped)[0] is None


def _record(records, kind: str):
    return next(record.data for record in records if record.kind == kind)


def test_the_journal_records_that_the_check_ran_and_no_attempt_after_a_refusal(
    repository: Path, tmp_path: Path,
):
    clean_journal = tmp_path / "clean" / "hop-journal"
    clean_journal.parent.mkdir()
    _hop(repository, Agent(), journal=clean_journal)
    records = read_hop_journal(clean_journal)
    assert _record(records, HOP_ACCEPTED)["ignored_state"] == {
        "grants": 1, "entries": 8, "result": IGNORED_STATE_CHECK_PASSED, "changed": 0,
    }
    assert _record(records, COMMIT_OBSERVED)["anomalies"] == []
    assert any(record.kind == EVIDENCE_ATTEMPT_STARTED for record in records)

    refused_journal = tmp_path / "refused" / "hop-journal"
    refused_journal.parent.mkdir()
    _hop(
        repository,
        Agent(lambda repo: (repo / "src" / "planted.log").write_text("x", encoding="utf-8")),
        journal=refused_journal,
    )
    records = read_hop_journal(refused_journal)
    assert _record(records, HOP_ACCEPTED)["ignored_state"] == {
        "grants": 1, "entries": 9, "result": "changed", "changed": 1,
    }
    assert _record(records, COMMIT_OBSERVED)["anomalies"] == [PLANTED]
    assert not any(record.kind == EVIDENCE_ATTEMPT_STARTED for record in records)


def test_a_read_only_hop_journal_record_is_unchanged(repository: Path, tmp_path: Path):
    journal = tmp_path / "hop-journal"
    _hop(repository, Agent(), scope=(), journal=journal)
    assert "ignored_state" not in _record(read_hop_journal(journal), HOP_ACCEPTED)


class MalformedAgent(Agent):
    """Plants (or not), then answers with something that is not a result."""

    def execute(self, request):
        self.calls += 1
        if self.mutate is not None:
            self.mutate(request.repository)
        return AgentExecutionOutcome("not a result", 0, False, "", "")


def _engine_hop(repository: Path, tmp_path: Path, agent: Agent):
    state = tmp_path / "state"
    association = register_checkout(state, repository)
    workflow = profile({
        "work": replace(
            phase({"done": route("complete")}), evidence=("task-check",), authorized_scope=("src",),
        ),
    })
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=2), current_head=head, baseline_head=head)
    return run_real_one_hop(
        run, workflow, repository,
        {name: PromptComponent(name, f"docs/{name}.txt", "PIN", "x") for name in ("worker", "testing")},
        state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), persona="fixture worker",
        task_payload="tiny", invocation_id="INV-1", timeout_seconds=5,
        model="fixture-model", reasoning_effort="high", executable="unused", adapter=agent,
        evidence_runner=RecordingRunner(),
        evidence_commands=prepared_evidence(repository, ("task-check",)),
    )


def test_a_rejected_result_carries_the_refusal_only_when_ignored_state_was_written(
    repository: Path,
):
    with pytest.raises(IgnoredStateRejection) as raised:
        _hop(repository, MalformedAgent(
            lambda repo: (repo / "src" / "planted.log").write_text("x", encoding="utf-8"),
        ))
    assert raised.value.repository_anomalies == (PLANTED,)
    (repository / "src" / "planted.log").unlink()

    with pytest.raises(ExecutionResultValidationError) as plain:
        _hop(repository, MalformedAgent())
    assert not isinstance(plain.value, IgnoredStateRejection)


def test_a_rejected_result_that_planted_ignored_state_cannot_be_resumed_into_a_new_baseline(
    repository: Path, tmp_path: Path,
):
    # The agent plants, then returns garbage: the dispatch is charged as
    # uncertain as always, and the D4 refusal is recorded on the Run, so the
    # quiescent-interruption resume refuses by its existing anomaly element
    # instead of dispatching a Hop whose snapshot would adopt the plant.
    planted = _engine_hop(
        repository, tmp_path,
        MalformedAgent(lambda repo: (repo / "src" / "planted.log").write_text("x", encoding="utf-8")),
    )
    assert planted.vertical is None
    assert planted.run.status.value == "reconcile_required"
    assert planted.run.anomalies == (PLANTED,)
    assert diagnose_quiescent_interruption_recovery_eligibility(planted.run) == (
        None, f"the interrupted invocation left recorded repository anomalies: {PLANTED}",
    )


def test_a_rejected_result_without_ignored_writes_is_charged_exactly_as_before(
    repository: Path, tmp_path: Path,
):
    plain = _engine_hop(repository, tmp_path, MalformedAgent())
    assert plain.vertical is None
    assert plain.run.status.value == "reconcile_required"
    assert plain.run.anomalies == ()
    assert diagnose_quiescent_interruption_recovery_eligibility(plain.run)[1] is None
