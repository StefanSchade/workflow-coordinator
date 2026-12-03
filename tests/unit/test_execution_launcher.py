import os
import tempfile
from pathlib import Path

import pytest

from workflow_coordinator.execution_boundary import BoundaryConfigurationError
from workflow_coordinator.execution_launcher import (
    CREATE_FILE, DURABLE_ARTIFACT_DIRECTORY, EXISTING_DIRECTORY, EXISTING_FILE,
    AbsentWritableScopeEntryError, BoundaryGrant, LaunchPlan, StartedSignal, UnsupportedScopeEntryError,
    automatic_provider_executable_paths, classify_writable_scope, close_started_signal_write_end,
    derive_boundary_grant, direct_grant, finish, normalized_writable_scope, open_started_signal, prepare,
    prepare_bubblewrap, prepare_direct, provider_started, validate_grant,
)


def test_prepare_direct_is_byte_identical_to_the_plan(tmp_path: Path):
    grant = direct_grant(tmp_path)
    plan = LaunchPlan(grant, ("claude", "-p", "hello"), tmp_path, {"PATH": "/usr/bin"})
    prepared = prepare(plan)
    assert prepared.argv == plan.argv
    assert prepared.cwd == plan.cwd
    assert prepared.environment == plan.environment
    assert prepared.boundary == "direct"
    assert prepare_direct(plan) == prepared


def test_prepare_direct_reads_nothing_from_the_grant(tmp_path: Path):
    """An adapter constructed without a boundary behaves exactly as it does
    today, regardless of what a direct-mode grant happens to carry."""
    from workflow_coordinator.execution_launcher import PreparedLaunch

    grant = BoundaryGrant(mode="direct", repository=tmp_path, writable_repository_paths=("src",))
    plan = LaunchPlan(grant, ("codex",), None, None)
    assert prepare(plan) == PreparedLaunch(("codex",), None, None, "direct")


def test_unrecognised_mode_is_a_refusal_never_a_direct_launch(tmp_path: Path):
    grant = BoundaryGrant(mode="chroot", repository=tmp_path)
    plan = LaunchPlan(grant, ("claude",), tmp_path, None)
    with pytest.raises(BoundaryConfigurationError, match="unrecognised boundary mode"):
        prepare(plan)


def test_normalized_writable_scope_drops_contained_entries():
    assert normalized_writable_scope(["src", "src/pkg", "tests", "tests/unit/x.py"]) == ("src", "tests")


def test_normalized_writable_scope_deduplicates_and_sorts():
    assert normalized_writable_scope(["b", "a", "a"]) == ("a", "b")


def test_normalized_writable_scope_identity_for_already_disjoint_entries():
    assert normalized_writable_scope(["docs/a.adoc", "docs/b.adoc", "src"]) == ("docs/a.adoc", "docs/b.adoc", "src")


@pytest.mark.parametrize("malformed", ["/etc/passwd", "..", "../etc", "a/../b", "a/..", ""])
def test_normalized_writable_scope_refuses_a_list_that_cannot_be_normalized(malformed: str):
    """N15: an entry that is not a canonical repository-relative path (an
    absolute path, an empty entry, or one escaping through ``..``) cannot be
    reconciled into a disjoint repository-relative set at all, and is
    refused before dispatch -- never silently compared against the rest."""
    with pytest.raises(BoundaryConfigurationError, match="cannot be normalized to a disjoint set"):
        normalized_writable_scope(["src", malformed])


def test_derive_boundary_grant_rejects_unknown_mode(tmp_path: Path):
    with pytest.raises(BoundaryConfigurationError, match="unrecognised boundary mode"):
        derive_boundary_grant(mode="chroot", repository=tmp_path, authorized_scope=())


def test_derive_boundary_grant_direct_mode_carries_no_scope_or_channel(tmp_path: Path):
    grant = derive_boundary_grant(
        mode="direct", repository=tmp_path, authorized_scope=("src", "tests"),
        provider_channel=tmp_path / "channel",
    )
    assert grant.mode == "direct"
    assert grant.writable_repository_paths == ()
    assert grant.provider_channel is None


def test_derive_boundary_grant_direct_mode_carries_no_provider_executable_paths(tmp_path: Path):
    grant = derive_boundary_grant(
        mode="direct", repository=tmp_path, authorized_scope=(),
        provider_executable_paths=(tmp_path / "install" / "bin" / "codex",),
    )
    assert grant.provider_executable_paths == ()


def test_derive_boundary_grant_resolves_a_not_yet_existing_artifact_to_its_existing_parent(tmp_path: Path):
    """The realistic reviewer-artifact shape: the artifact file does not yet
    exist, but the directory holding it (and other records) already does.
    Known file-shaped only because it is named in ``artifact_paths`` (the
    executing phase's own declared durable artifacts); the grant must be
    that existing directory, with nothing pre-created -- pre-creating a
    directory at the artifact's own path would block the agent from ever
    writing the artifact as a file."""
    (tmp_path / "docs" / "warm_storage").mkdir(parents=True)
    (tmp_path / "docs" / "warm_storage" / "other_record.adoc").write_text("x")
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=tmp_path,
        authorized_scope=("docs/warm_storage/new_review.adoc",),
        artifact_paths=("docs/warm_storage/new_review.adoc",),
    )
    assert grant.writable_repository_paths == ("docs/warm_storage",)


def test_derive_boundary_grant_makes_an_absent_non_artifact_entry_a_creation_grant_for_exactly_that_file(
    tmp_path: Path,
):
    """Changed deliberately with FTR-WFC-EXECUTION-BOUNDARY-FILE-SCOPE-CREATION
    (was ``..._refuses_an_absent_non_artifact_entry_even_with_an_existing_ancestor``):
    the interim F5 refusal is replaced by a creation grant. Still never a
    pre-created directory and never a grant on the existing ancestor: the
    writable set stays empty, the grant names exactly the file, and nothing
    is created on the host."""
    (tmp_path / "docs" / "warm_storage").mkdir(parents=True)
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=tmp_path, authorized_scope=("docs/warm_storage/new_chapter",),
    )
    assert grant.writable_repository_paths == ()
    assert grant.creatable_repository_paths == ("docs/warm_storage/new_chapter",)
    assert list((tmp_path / "docs" / "warm_storage").iterdir()) == []


def test_derive_boundary_grant_makes_an_absent_entry_with_missing_ancestors_a_creation_grant(tmp_path: Path):
    """Changed deliberately (was ``..._refuses_an_absent_entry_with_no_existing_ancestor_either``):
    missing parent directories are no reason to refuse and no reason to
    grant anything wider; none of them is created before the Hop."""
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=tmp_path, authorized_scope=("brand-new/nested/dir",),
    )
    assert grant.writable_repository_paths == ()
    assert grant.creatable_repository_paths == ("brand-new/nested/dir",)
    assert list(tmp_path.iterdir()) == []


def test_derive_boundary_grant_grants_an_existing_entry_directly(tmp_path: Path):
    (tmp_path / "src").mkdir()
    grant = derive_boundary_grant(mode="bubblewrap", repository=tmp_path, authorized_scope=("src",))
    assert grant.writable_repository_paths == ("src",)


def test_derive_boundary_grant_never_overgrants_to_the_repository_root(tmp_path: Path):
    """A brand-new top-level entry (whose only existing ancestor is the
    repository root itself) is never resolved to granting the whole
    repository and never silently pre-created. Changed deliberately with the
    file-scope creation: it was refused; it is now a creation grant for
    exactly that file, with an empty writable directory set."""
    grant = derive_boundary_grant(mode="bubblewrap", repository=tmp_path, authorized_scope=("new-top-level.txt",))
    assert grant.writable_repository_paths == ()
    assert grant.creatable_repository_paths == ("new-top-level.txt",)
    assert not (tmp_path / "new-top-level.txt").exists()


def test_classify_writable_scope_distinguishes_the_four_shapes(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "existing.rs").write_text("e")
    (tmp_path / "docs" / "reviews").mkdir(parents=True)
    entries = classify_writable_scope(
        tmp_path,
        ("src/existing.rs", "src", "src/game/mod.rs", "docs/records/sub/CB-01.adoc", "docs/reviews/broad.adoc",
         "docs/reviews/new.adoc"),
        ("docs/reviews/broad.adoc",),
    )
    shapes = {entry.entry: (entry.kind, entry.granted, entry.missing_directories) for entry in entries}
    # "src" contains the other src entries, so normalization keeps only it.
    assert shapes == {
        "src": (EXISTING_DIRECTORY, "src", 0),
        "docs/records/sub/CB-01.adoc": (CREATE_FILE, "docs/records/sub/CB-01.adoc", 2),
        "docs/reviews/broad.adoc": (DURABLE_ARTIFACT_DIRECTORY, "docs/reviews", 0),
        "docs/reviews/new.adoc": (CREATE_FILE, "docs/reviews/new.adoc", 0),
    }
    entries = classify_writable_scope(tmp_path, ("src/existing.rs", "src/game/mod.rs"))
    assert [(entry.kind, entry.missing_directories) for entry in entries] == [(EXISTING_FILE, 0), (CREATE_FILE, 1)]
    assert "1 missing parent directory" in entries[1].describe()
    assert "no directory write grant" in entries[1].describe()


def test_derive_boundary_grant_drops_a_creation_grant_covered_by_a_durable_artifact_directory(tmp_path: Path):
    """A phase's absent durable artifact keeps its phase-bound directory
    grant; a second absent entry in that directory needs no creation grant
    of its own, and none is added."""
    (tmp_path / "docs" / "reviews").mkdir(parents=True)
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=tmp_path,
        authorized_scope=("docs/reviews/broad.adoc", "docs/reviews/notes.adoc", "src/new.rs"),
        artifact_paths=("docs/reviews/broad.adoc",),
    )
    assert grant.writable_repository_paths == ("docs/reviews",)
    assert grant.creatable_repository_paths == ("src/new.rs",)


@pytest.mark.parametrize("constellation", [
    "symlink-ancestor", "symlink-target", "dangling-symlink-target", "below-a-file", "fifo", "hardlinked-file",
    "git-administration", "absent-entry-holding-other-entries",
])
def test_derive_boundary_grant_refuses_an_unsupported_constellation_by_name(tmp_path: Path, constellation: str):
    """The refusal that remains: every constellation the boundary cannot
    grant exactly is refused by name before anything is created, and never
    widened, followed or pre-created."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.rs").write_text("a")
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    scope = {
        "symlink-ancestor": ("linked/new.rs",),
        "symlink-target": ("src/link.rs",),
        "dangling-symlink-target": ("src/dangling.rs",),
        "below-a-file": ("src/a.rs/new.rs",),
        "fifo": ("src/pipe",),
        "hardlinked-file": ("src/a.rs",),
        "git-administration": (".git/hooks/pre-commit",),
        "absent-entry-holding-other-entries": ("gen", "gen/x.rs"),
    }[constellation]
    if constellation == "symlink-ancestor":
        (tmp_path / "linked").symlink_to(outside, target_is_directory=True)
    elif constellation == "symlink-target":
        (tmp_path / "src" / "link.rs").symlink_to(tmp_path / "src" / "a.rs")
    elif constellation == "dangling-symlink-target":
        (tmp_path / "src" / "dangling.rs").symlink_to(outside / "missing.rs")
    elif constellation == "fifo":
        os.mkfifo(tmp_path / "src" / "pipe")
    elif constellation == "hardlinked-file":
        os.link(tmp_path / "src" / "a.rs", outside / "alias.rs")
    before = sorted(str(p) for p in (*tmp_path.rglob("*"), *outside.rglob("*")))
    with pytest.raises(UnsupportedScopeEntryError, match=scope[0].replace(".", r"\.")):
        derive_boundary_grant(mode="bubblewrap", repository=tmp_path, authorized_scope=scope)
    assert sorted(str(p) for p in (*tmp_path.rglob("*"), *outside.rglob("*"))) == before


def test_derive_boundary_grant_refuses_a_declared_artifact_with_no_existing_ancestor_at_all(tmp_path: Path):
    """The degenerate case of the artifact-resolution rule: when not even
    the artifact's own repository-root ancestor exists, the Opus review's
    F5 detail flagged the old behaviour as pre-creating the artifact's own
    path as a directory too -- now refused by the same named error rather
    than silently widened to the repository root."""
    with pytest.raises(AbsentWritableScopeEntryError, match="no existing ancestor"):
        derive_boundary_grant(
            mode="bubblewrap", repository=tmp_path,
            authorized_scope=("brand-new/nested/review.adoc",),
            artifact_paths=("brand-new/nested/review.adoc",),
        )


def test_derive_boundary_grant_bubblewrap_mode_normalizes_scope_and_auth(tmp_path: Path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    auth = tmp_path / "auth"
    channel = tmp_path / "channel"
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=tmp_path, authorized_scope=("src", "src/pkg", "tests"),
        provider_channel=channel, provider_channel_writable=True, authentication_path=auth,
    )
    assert grant.writable_repository_paths == ("src", "tests")
    assert grant.provider_channel == channel
    assert grant.provider_channel_writable is True
    assert grant.readable_host_paths == (auth,)


def test_derive_boundary_grant_bubblewrap_mode_carries_provider_executable_paths(tmp_path: Path):
    install = tmp_path / "install" / "bin" / "codex"
    install.parent.mkdir(parents=True)
    install.write_text("data")
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=tmp_path, authorized_scope=(),
        provider_executable_paths=(install,),
    )
    assert grant.provider_executable_paths == (install,)


def test_validate_grant_passes_provider_executable_paths_through_to_the_boundary(tmp_path: Path):
    (tmp_path / '.git').mkdir()
    install = tmp_path.parent / "install" / "codex"
    install.parent.mkdir(parents=True)
    install.write_text("data")
    grant = BoundaryGrant(
        mode="bubblewrap", repository=tmp_path, provider_executable_paths=(install,),
    )
    boundary = validate_grant(grant)
    assert boundary.provider_executable_paths == (install,)


# -- WI-WFC-PROVIDER-BOUNDARY-004: narrow automatic derivation, distinct from --
# -- the explicit, operator-named `provider_executable_paths` above. ---------

def test_automatic_provider_executable_paths_is_empty_for_none():
    """`None` means the caller already decided no grant is needed (an
    already view-visible provider, or one that did not resolve at all,
    which the boundary preflight names separately)."""
    assert automatic_provider_executable_paths(None) == ()


def test_automatic_provider_executable_paths_includes_the_entry_itself(tmp_path: Path):
    install = tmp_path / "install" / "bin" / "claude"
    install.parent.mkdir(parents=True)
    install.write_bytes(b"\x7fELF fake native binary")
    install.chmod(0o755)
    assert automatic_provider_executable_paths(install) == (install,)


def test_automatic_provider_executable_paths_adds_a_derived_npm_package_root(tmp_path: Path):
    """The Node-based package launcher shape this Commission's task names,
    reached through a separate `bin` symlink hop outside the package: the
    automatic entry alone would leave sibling package resources
    unreachable; the derived package root closes that."""
    package = tmp_path / "install" / "lib" / "node_modules" / "codex-cli"
    real = package / "bin" / "cli.js"
    real.parent.mkdir(parents=True)
    real.write_text("// entry\n")
    entry = tmp_path / "install" / "bin" / "codex"
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)
    assert automatic_provider_executable_paths(entry) == tuple(sorted((entry, package)))


def test_automatic_provider_executable_paths_drops_an_entry_already_covered_by_its_derived_package_root(
    tmp_path: Path,
):
    """The npm-global-install shape with no separate `bin` symlink hop: the
    resolved entry itself lies directly inside the derived package
    directory. Naming both would make `validate()`'s own guardrail against
    two *operator*-named overlapping entries fire on this automatically-
    derived, purely-containing pair -- so the entry is dropped and the
    package directory's own grant (whose whole subtree is already reachable)
    covers it instead."""
    package = tmp_path / "install" / "lib" / "node_modules" / "codex-cli"
    package.mkdir(parents=True)
    entry = package / "cli.js"
    entry.write_text("// entry\n")
    assert automatic_provider_executable_paths(entry) == (package,)


def test_derive_boundary_grant_bubblewrap_mode_derives_automatic_provider_executable_paths(tmp_path: Path):
    """Distinct from the explicit `provider_executable_paths` field: an
    automatically-selected provider needs no operator-named entry at all."""
    install = tmp_path / "install" / "bin" / "codex"
    install.parent.mkdir(parents=True)
    install.write_text("data")
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=tmp_path, authorized_scope=(),
        automatic_provider_executable=install,
    )
    assert grant.provider_executable_automatic_paths == (install,)
    assert grant.provider_executable_paths == ()


def test_derive_boundary_grant_direct_mode_carries_no_automatic_provider_executable_paths(tmp_path: Path):
    install = tmp_path / "install" / "bin" / "codex"
    install.parent.mkdir(parents=True)
    install.write_text("data")
    grant = derive_boundary_grant(
        mode="direct", repository=tmp_path, authorized_scope=(),
        automatic_provider_executable=install,
    )
    assert grant.provider_executable_automatic_paths == ()


def test_validate_grant_combines_automatic_and_explicit_provider_executable_paths(tmp_path: Path):
    (tmp_path / '.git').mkdir()
    automatic = tmp_path.parent / "automatic" / "claude"
    automatic.parent.mkdir(parents=True)
    automatic.write_text("data")
    explicit = tmp_path.parent / "explicit" / "codex"
    explicit.parent.mkdir(parents=True)
    explicit.write_text("data")
    grant = BoundaryGrant(
        mode="bubblewrap", repository=tmp_path,
        provider_executable_automatic_paths=(automatic,), provider_executable_paths=(explicit,),
    )
    boundary = validate_grant(grant)
    assert set(boundary.provider_executable_paths) == {automatic, explicit}


def test_prepare_bubblewrap_refuses_a_populated_writable_host_paths(tmp_path: Path):
    (tmp_path / '.git').mkdir()
    grant = BoundaryGrant(mode="bubblewrap", repository=tmp_path, writable_host_paths=(tmp_path / "x",))
    plan = LaunchPlan(grant, ("true",), None, None)
    with pytest.raises(BoundaryConfigurationError, match="no writable host mount kind"):
        prepare_bubblewrap(plan)


def test_prepare_bubblewrap_builds_argv_through_the_primitive(tmp_path: Path):
    (tmp_path / '.git').mkdir()
    (tmp_path / 'src').mkdir()
    grant = BoundaryGrant(mode="bubblewrap", repository=tmp_path, writable_repository_paths=("src",))
    read_fd, write_fd = os.pipe()
    try:
        plan = LaunchPlan(grant, ("/bin/true",), None, {"PATH": "/usr/bin"}, status_fd=write_fd)
        prepared = prepare(plan)
    finally:
        os.close(read_fd)
        os.close(write_fd)
    assert prepared.boundary == "bubblewrap"
    assert prepared.cwd is None
    assert prepared.environment == {"PATH": "/usr/bin"}
    assert prepared.argv[-2:] == ("--", "/bin/true")
    assert str(tmp_path / 'src') in prepared.argv


def test_prepare_bubblewrap_requires_a_status_descriptor(tmp_path: Path):
    """F1: a bubblewrap launch with no started-signal pipe is refused before
    any process starts -- the confined agent must never be the only proof
    that a provider started, so the launcher does not silently proceed
    without a trusted signal."""
    (tmp_path / '.git').mkdir()
    grant = BoundaryGrant(mode="bubblewrap", repository=tmp_path)
    plan = LaunchPlan(grant, ("/bin/true",), None, None)
    with pytest.raises(BoundaryConfigurationError, match="started-signal status descriptor"):
        prepare_bubblewrap(plan)


def test_prepare_bubblewrap_emits_json_status_fd_and_no_marker_wrapper(tmp_path: Path):
    """F1: the command argv is the plan's own argv, unwrapped -- no
    ``.wfc-boundary-started`` marker file and no ``/bin/sh`` touch-first
    wrapper; the trusted signal is `bwrap`'s own ``--json-status-fd``."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    grant = BoundaryGrant(mode="bubblewrap", repository=repo)
    read_fd, write_fd = os.pipe()
    try:
        plan = LaunchPlan(grant, ("/bin/true",), None, None, status_fd=write_fd)
        prepared = prepare(plan)
    finally:
        os.close(read_fd)
        os.close(write_fd)
    assert prepared.argv[-2:] == ("--", "/bin/true")
    index = prepared.argv.index("--json-status-fd")
    assert prepared.argv[index + 1] == str(write_fd)
    assert ".wfc-boundary-started" not in " ".join(prepared.argv)
    assert "sh" not in prepared.argv[-3:-1]


def test_open_started_signal_round_trips_through_the_pipe():
    signal = open_started_signal()
    try:
        os.write(signal.write_fd, b'{"child-pid": 1}{"exit-code": 0}')
        close_started_signal_write_end(signal)
        assert provider_started(signal) is True
    finally:
        os.close(signal.read_fd)


def test_provider_started_false_when_only_a_child_pid_document_arrives():
    """bwrap writes `child-pid` as soon as it forks, before it knows whether
    exec-ing the wrapped command will even succeed; its presence alone must
    never be read as proof the provider started."""
    read_fd, write_fd = os.pipe()
    os.write(write_fd, b'{"child-pid": 123}')
    os.close(write_fd)
    signal = StartedSignal(read_fd, write_fd)
    try:
        assert provider_started(signal) is False
    finally:
        os.close(read_fd)


def test_provider_started_false_when_the_pipe_is_empty():
    read_fd, write_fd = os.pipe()
    os.close(write_fd)
    signal = StartedSignal(read_fd, write_fd)
    try:
        assert provider_started(signal) is False
    finally:
        os.close(read_fd)


def test_provider_started_true_for_a_nonzero_exit_code_document():
    """A command that ran and exited nonzero is still a started provider
    (<<enablement>>, error classification): the exit-code value itself does
    not matter, only that the document exists at all."""
    read_fd, write_fd = os.pipe()
    os.write(write_fd, b'{"child-pid": 1}{"exit-code": 3}')
    os.close(write_fd)
    signal = StartedSignal(read_fd, write_fd)
    try:
        assert provider_started(signal) is True
    finally:
        os.close(read_fd)


def test_prepare_bubblewrap_stages_an_existing_file_grant_and_finish_carries_it_back(tmp_path: Path):
    """BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE: an existing file
    grant (a repeated review's artifact) gets a private staging directory
    outside the repository; ``finish`` carries a changed copy back, names an
    unauthorized new entry, and removes the staging directory."""
    repo = tmp_path / 'repo'
    (repo / 'docs' / 'reviews').mkdir(parents=True)
    (repo / '.git').mkdir()
    artifact = repo / 'docs' / 'reviews' / 'broad.adoc'
    artifact.write_text('first\n')
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=repo, authorized_scope=("docs/reviews/broad.adoc",),
        artifact_paths=("docs/reviews/broad.adoc",),
    )
    assert grant.writable_repository_paths == ("docs/reviews/broad.adoc",)
    read_fd, write_fd = os.pipe()
    try:
        prepared = prepare(LaunchPlan(grant, ("/bin/true",), None, None, status_fd=write_fd))
    finally:
        os.close(read_fd)
        os.close(write_fd)
    staging = prepared.staging
    assert staging is not None and staging.root.is_dir()
    assert staging.root.name.startswith("wfc-boundary-staging-")
    assert repo not in staging.root.parents
    assert (staging.root.stat().st_mode & 0o777) == 0o700
    view = staging.views[0][1]
    assert ("--bind", str(view), str(artifact.parent)) in {
        prepared.argv[i:i + 3] for i in range(len(prepared.argv) - 2)}
    staged = staging.files[0].staged
    staged.write_text('second\n')
    (view / 'unauthorized.adoc').write_text('x')
    notes = finish(prepared)
    assert artifact.read_text() == 'second\n'
    assert not (artifact.parent / 'unauthorized.adoc').exists()
    assert len(notes) == 1 and notes[0].endswith(str(artifact.parent / 'unauthorized.adoc'))
    assert not staging.root.exists()
    assert finish(None) == ()


def test_prepare_bubblewrap_stages_a_creation_grant_and_finish_creates_only_the_authorized_file(tmp_path: Path):
    """FTR-WFC-EXECUTION-BOUNDARY-FILE-SCOPE-CREATION, launcher seam: a
    creation grant whose parent directory is missing stages the nearest
    existing ancestor (no writable bind of any repository directory);
    ``finish`` creates the parent and the file, nothing else, and removes
    the staging directory. The confined process is simulated by writing into
    the staged view; the real-`bwrap` effect is proven in
    ``tests/integration/test_execution_boundary_bwrap.py``."""
    repo = tmp_path / 'repo'
    (repo / 'src').mkdir(parents=True)
    (repo / '.git').mkdir()
    (repo / 'src' / 'neighbour.rs').write_text('neighbour\n')
    grant = derive_boundary_grant(mode="bubblewrap", repository=repo, authorized_scope=("src/game/score.rs",))
    assert grant.writable_repository_paths == ()
    assert grant.creatable_repository_paths == ("src/game/score.rs",)
    read_fd, write_fd = os.pipe()
    try:
        prepared = prepare(LaunchPlan(grant, ("/bin/true",), None, None, status_fd=write_fd))
    finally:
        os.close(read_fd)
        os.close(write_fd)
    staging = prepared.staging
    assert staging is not None and repo not in staging.root.parents
    assert staging.files == () and [item.target for item in staging.created] == [repo / 'src' / 'game' / 'score.rs']
    view = dict(staging.views)[repo / 'src']
    binds = [prepared.argv[i:i + 3] for i, arg in enumerate(prepared.argv) if arg == '--bind']
    assert binds == [('--bind', str(view), str(repo / 'src'))]
    assert not (repo / 'src' / 'game').exists()
    (view / 'game').mkdir()
    (view / 'game' / 'score.rs.tmp').write_text('score\n')
    os.replace(view / 'game' / 'score.rs.tmp', view / 'game' / 'score.rs')
    (view / 'game' / 'unauthorized.rs').write_text('x')
    notes = finish(prepared)
    assert (repo / 'src' / 'game' / 'score.rs').read_text() == 'score\n'
    assert sorted(p.name for p in (repo / 'src').iterdir()) == ['game', 'neighbour.rs']
    assert sorted(p.name for p in (repo / 'src' / 'game').iterdir()) == ['score.rs']
    assert len(notes) == 1 and notes[0].endswith(str(repo / 'src' / 'game' / 'unauthorized.rs'))
    assert not staging.root.exists()


def test_prepare_bubblewrap_without_a_file_grant_creates_no_staging(tmp_path: Path):
    (tmp_path / '.git').mkdir()
    (tmp_path / 'src').mkdir()
    grant = BoundaryGrant(mode="bubblewrap", repository=tmp_path, writable_repository_paths=("src",))
    read_fd, write_fd = os.pipe()
    try:
        prepared = prepare(LaunchPlan(grant, ("/bin/true",), None, None, status_fd=write_fd))
    finally:
        os.close(read_fd)
        os.close(write_fd)
    assert prepared.staging is None
    assert finish(prepared) == ()


def test_prepare_bubblewrap_refuses_a_staging_location_inside_the_repository(tmp_path: Path, monkeypatch):
    """The staging directory is created in the Coordinator's temporary
    directory; if that lies inside the repository the launch is refused by
    name and nothing is left behind."""
    repo = tmp_path / 'repo'
    (repo / 'docs').mkdir(parents=True)
    (repo / '.git').mkdir()
    (repo / 'docs' / 'a.adoc').write_text('a')
    inside = repo / 'tmp'
    inside.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(inside))
    grant = BoundaryGrant(mode="bubblewrap", repository=repo, writable_repository_paths=("docs/a.adoc",))
    read_fd, write_fd = os.pipe()
    try:
        with pytest.raises(BoundaryConfigurationError, match="staging root overlaps the repository"):
            prepare(LaunchPlan(grant, ("/bin/true",), None, None, status_fd=write_fd))
    finally:
        os.close(read_fd)
        os.close(write_fd)
    assert list(inside.iterdir()) == []


def test_prepare_bubblewrap_with_an_invalid_grant_refuses_before_any_process(tmp_path: Path):
    """No real .git here: validate() refuses, and no subprocess is ever built."""
    grant = BoundaryGrant(mode="bubblewrap", repository=tmp_path)
    plan = LaunchPlan(grant, ("/bin/true",), None, None)
    with pytest.raises(BoundaryConfigurationError):
        prepare(plan)
