import errno
import os
from dataclasses import replace
from pathlib import Path, PurePosixPath
from unittest.mock import patch

import pytest

from workflow_coordinator import execution_boundary as execution_boundary_module
from workflow_coordinator.execution_boundary import (
    BoundaryConfigurationError, EXTERNAL_SCRATCH_DESTINATION, GIT_FILE_MASK_SOURCE, PROBE_COMMAND, Mount,
    MountMode, build_argv, carry_back, derive_required_provider_resources, discard_staging,
    probe_system_view_argv, provider_executable_targets, run, stage, validate,
)


def test_file_grant_is_exact_and_invalid_config_never_spawns(tmp_path: Path):
    """Changed deliberately with BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE:
    this asserted ``--bind file file``, a file bind mount that refuses the
    provider's atomic replace. The grant is still exactly the file: its
    directory (here the repository root) is shown as the staged view, the
    file itself is never bound, neither directory is bound writable from the
    repository, and every neighbour -- but never `.git` -- is bound read-only."""
    (tmp_path / '.git').mkdir()
    file = tmp_path / 'file'
    file.write_text('data')
    (tmp_path / 'neighbour').write_text('n')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    grant = Mount(file, PurePosixPath(str(file)), MountMode.WRITABLE)
    boundary = validate(tmp_path, [grant, scratch])
    with pytest.raises(BoundaryConfigurationError, match='staging root'):
        build_argv(boundary, ['/usr/bin/cat', str(file)])
    staging_root = tmp_path.parent / f'{tmp_path.name}-staging'
    staging_root.mkdir()
    staged = replace(boundary, staging_root=staging_root)
    stage(staged)
    argv = build_argv(staged, ['/usr/bin/cat', str(file)])
    binds = [argv[i:i + 3] for i, arg in enumerate(argv) if arg == '--bind']
    assert binds == [['--bind', str(staging_root / 'view-0'), str(tmp_path)]]
    assert ['--ro-bind', str(tmp_path / 'neighbour'), str(tmp_path / 'neighbour')] == \
        argv[argv.index(str(tmp_path / 'neighbour')) - 1:argv.index(str(tmp_path / 'neighbour')) + 2]
    assert str(tmp_path / '.git') not in [argv[i + 1] for i, arg in enumerate(argv) if arg == '--ro-bind']
    assert argv.index('--tmpfs', argv.index(binds[0][1])) == argv.index(f'{tmp_path}/.git') - 1
    link = tmp_path / 'link'
    link.symlink_to(file)
    bad = [
        Mount(link, PurePosixPath(str(link)), MountMode.WRITABLE),
        Mount(Path('relative'), PurePosixPath(str(file)), MountMode.WRITABLE),
        Mount(tmp_path / '.git', PurePosixPath(str(tmp_path / '.git')), MountMode.WRITABLE),
        Mount(file, PurePosixPath(str(tmp_path / 'missing' / 'file')), MountMode.WRITABLE),
        Mount(file, PurePosixPath('/repo/file'), MountMode.WRITABLE),  # the retired /repo convention
    ]
    with patch('subprocess.run') as spawn:
        for item in bad:
            with pytest.raises(BoundaryConfigurationError):
                validate(tmp_path, [item, scratch])
        with pytest.raises(BoundaryConfigurationError, match='bwrap'):
            validate(tmp_path, [scratch], binary=str(tmp_path / 'missing'))
        with pytest.raises(BoundaryConfigurationError):
            run(boundary, [])
        spawn.assert_not_called()


def test_git_file_shaped_worktree_is_accepted(tmp_path: Path):
    """A linked Git worktree's `.git` is a regular file; validate() accepts it
    and build_argv() masks it with a read-only bind of /dev/null.

    Changed deliberately with BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE:
    this asserted the former FD-backed ``--ro-bind-data`` mask behind a
    wrapping ``/bin/sh``; that mask's source is a file bwrap deletes, so a
    nested sandbox cannot bind the masked path again. No wrapper, no
    data-backed mount and no reserved descriptor remain."""
    (tmp_path / '.git').write_text('gitdir: /elsewhere/.git/worktrees/x\n')
    boundary = validate(tmp_path, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    argv = build_argv(boundary, ['/bin/true'])
    assert argv[0] == boundary.binary
    assert '/bin/sh' not in argv
    assert not any(arg.endswith('-data') for arg in argv if arg.startswith('--'))
    index = argv.index(f"{tmp_path}/.git")
    assert argv[index - 2:index + 1] == ['--ro-bind', GIT_FILE_MASK_SOURCE, f"{tmp_path}/.git"]
    assert GIT_FILE_MASK_SOURCE == '/dev/null'
    # Descriptor 9 is no longer reserved by a wrapper, so it is an ordinary
    # status descriptor now.
    argv = build_argv(boundary, ['/bin/true'], status_fd=9)
    assert argv[argv.index('--json-status-fd') + 1] == '9'


def _staged_fixture(tmp_path: Path):
    repo = tmp_path / 'repo'
    (repo / 'docs' / 'reviews').mkdir(parents=True)
    (repo / '.git').mkdir()
    artifact = repo / 'docs' / 'reviews' / 'broad.adoc'
    artifact.write_text('first\n')
    (repo / 'docs' / 'reviews' / 'focused.adoc').write_text('neighbour\n')
    boundary = validate(repo, [Mount(artifact, PurePosixPath(str(artifact)), MountMode.WRITABLE),
                               Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    root = tmp_path / 'staging'
    root.mkdir()
    staged = replace(boundary, staging_root=root)
    return repo, artifact, staged, stage(staged)


def test_stage_copies_only_the_authorized_file_and_changes_nothing_in_the_repository(tmp_path: Path):
    repo, artifact, staged, staging = _staged_fixture(tmp_path)
    before = artifact.stat()
    view = tmp_path / 'staging' / 'view-0'
    assert staging.views == ((artifact.parent, view),)
    assert sorted(p.name for p in view.iterdir()) == ['broad.adoc']
    assert (view / 'broad.adoc').read_text() == 'first\n'
    assert (view / 'broad.adoc').stat().st_ino != before.st_ino
    assert artifact.stat().st_mtime_ns == before.st_mtime_ns
    assert sorted(p.name for p in artifact.parent.iterdir()) == ['broad.adoc', 'focused.adoc']
    with pytest.raises(BoundaryConfigurationError, match='must be empty'):
        stage(staged)


def test_carry_back_writes_a_changed_staged_file_in_place_and_skips_an_unchanged_one(tmp_path: Path):
    repo, artifact, _, staging = _staged_fixture(tmp_path)
    inode, mtime = artifact.stat().st_ino, artifact.stat().st_mtime_ns
    assert carry_back(staging) == ()
    assert artifact.stat().st_mtime_ns == mtime
    staged_file = staging.files[0].staged
    replacement = staged_file.with_name('broad.adoc.tmp.1.2')
    replacement.write_text('second\n')
    os.replace(replacement, staged_file)
    assert carry_back(staging) == ()
    assert artifact.read_text() == 'second\n'
    assert artifact.stat().st_ino == inode


@pytest.mark.parametrize('change', ['removed', 'symlink', 'hardlink', 'fifo', 'host-changed'])
def test_carry_back_refuses_anything_but_an_unaliased_regular_file_over_an_unchanged_original(
    tmp_path: Path, change: str,
):
    repo, artifact, _, staging = _staged_fixture(tmp_path)
    staged_file = staging.files[0].staged
    neighbour = repo / 'docs' / 'reviews' / 'focused.adoc'
    if change == 'removed':
        staged_file.unlink()
    elif change == 'symlink':
        staged_file.unlink()
        staged_file.symlink_to(neighbour)
    elif change == 'hardlink':
        staged_file.write_text('second\n')
        os.link(staged_file, staged_file.with_name('alias'))
    elif change == 'fifo':
        staged_file.unlink()
        os.mkfifo(staged_file)
    else:
        staged_file.write_text('second\n')
        artifact.write_text('changed on the host\n')
    notes = carry_back(staging)
    assert any('not carried back' in note and note.endswith(str(artifact)) for note in notes), notes
    assert artifact.read_text() == ('changed on the host\n' if change == 'host-changed' else 'first\n')
    assert neighbour.read_text() == 'neighbour\n'


def test_carry_back_names_and_discards_entries_created_in_the_view(tmp_path: Path):
    repo, artifact, _, staging = _staged_fixture(tmp_path)
    view = staging.views[0][1]
    (view / 'focused.adoc').write_text('')  # bwrap's empty mount point for the neighbour
    (view / 'unauthorized.adoc').write_text('new\n')
    (view / 'made-dir').mkdir()
    (view / 'made-dir' / 'deep').write_text('x')
    (view / 'made-dir').chmod(0)
    notes = carry_back(staging)
    assert [note.rsplit(': ', 1)[1] for note in notes] == [
        str(artifact.parent / 'made-dir'), str(artifact.parent / 'unauthorized.adoc')]
    assert not (artifact.parent / 'unauthorized.adoc').exists()
    assert (repo / 'docs' / 'reviews' / 'focused.adoc').read_text() == 'neighbour\n'
    discard_staging(staging.root)
    assert not staging.root.exists()


# -- Creation grants (FTR-WFC-EXECUTION-BOUNDARY-FILE-SCOPE-CREATION) --------
#
# Host-side halves: validation, staging and the validated creation at
# carry-back. The confined process is simulated by writing into the staged
# view; what the confined process can and cannot do under real `bwrap` is
# proven in tests/integration/test_execution_boundary_bwrap.py.

_SCRATCH = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)


def _creation_fixture(tmp_path: Path, *relative: str):
    repo = tmp_path / 'repo'
    (repo / 'src').mkdir(parents=True)
    (repo / '.git').mkdir()
    (repo / 'src' / 'neighbour.rs').write_text('neighbour\n')
    boundary = validate(repo, [_SCRATCH], creatable=[repo / item for item in relative])
    root = tmp_path / 'staging'
    root.mkdir()
    staged = replace(boundary, staging_root=root)
    return repo, staged, stage(staged)


def test_creation_grant_is_validated_against_every_unsupported_constellation(tmp_path: Path):
    repo = tmp_path / 'repo'
    (repo / 'src').mkdir(parents=True)
    (repo / '.git').mkdir()
    (repo / 'src' / 'file.rs').write_text('f')
    (repo / 'src' / 'dangling.rs').symlink_to(tmp_path / 'missing')
    (repo / 'linked').symlink_to(tmp_path, target_is_directory=True)
    (repo / 'writable').mkdir()
    writable = Mount(repo / 'writable', PurePosixPath(str(repo / 'writable')), MountMode.WRITABLE)
    refused = {
        'existing target': ([_SCRATCH], [repo / 'src' / 'file.rs']),
        'dangling symlink target': ([_SCRATCH], [repo / 'src' / 'dangling.rs']),
        'below a symlink': ([_SCRATCH], [repo / 'linked' / 'escape.rs']),
        'below a file': ([_SCRATCH], [repo / 'src' / 'file.rs' / 'x.rs']),
        'under .git': ([_SCRATCH], [repo / '.git' / 'hooks' / 'pre-commit']),
        'outside the repository': ([_SCRATCH], [tmp_path / 'outside.rs']),
        'traversal': ([_SCRATCH], [repo / 'src' / '..' / '..' / 'outside.rs']),
        'relative': ([_SCRATCH], [Path('src/new.rs')]),
        'the repository itself': ([_SCRATCH], [repo]),
        'inside a writable directory grant': ([writable, _SCRATCH], [repo / 'writable' / 'new.rs']),
        'nested creation grants': ([_SCRATCH], [repo / 'gen', repo / 'gen' / 'x.rs']),
    }
    with patch('subprocess.run') as spawn:
        for name, (mounts, creatable) in refused.items():
            with pytest.raises(BoundaryConfigurationError):
                validate(repo, mounts, creatable=creatable)
                pytest.fail(name)
        spawn.assert_not_called()
    assert not (tmp_path / 'outside.rs').exists() and not (repo / 'gen').exists()
    boundary = validate(repo, [_SCRATCH], creatable=[repo / 'src' / 'game' / 'levels' / 'one.rs', repo / 'top.txt'])
    assert [(item.target, item.anchor) for item in boundary.creatable] == [
        (repo / 'src' / 'game' / 'levels' / 'one.rs', repo / 'src'), (repo / 'top.txt', repo)]


def test_creation_grant_binds_no_repository_directory_writable_and_needs_a_staging_root(tmp_path: Path):
    repo, staged, staging = _creation_fixture(tmp_path, 'src/game/mod.rs', 'docs/records/CB-01.adoc')
    with pytest.raises(BoundaryConfigurationError, match='staging root'):
        build_argv(replace(staged, staging_root=None), ['/bin/true'])
    argv = build_argv(staged, ['/bin/true'])
    binds = [argv[i:i + 3] for i, arg in enumerate(argv) if arg == '--bind']
    # Only staged views (repository root for docs/..., src for src/game/...),
    # shallowest first -- never a repository directory as its own source.
    assert binds == [['--bind', str(tmp_path / 'staging' / 'view-0'), str(repo)],
                     ['--bind', str(tmp_path / 'staging' / 'view-1'), str(repo / 'src')]]
    assert dict(staging.views) == {repo: tmp_path / 'staging' / 'view-0', repo / 'src': tmp_path / 'staging' / 'view-1'}
    neighbour = str(repo / 'src' / 'neighbour.rs')
    assert argv[argv.index(neighbour) - 1:argv.index(neighbour) + 2] == ['--ro-bind', neighbour, neighbour]
    assert str(repo / '.git') not in [argv[i + 1] for i, arg in enumerate(argv) if arg in ('--bind', '--ro-bind')]
    assert argv.index(f'{repo}/.git') > argv.index(str(repo / 'src'))
    assert sorted(p.name for p in repo.rglob('*')) == ['.git', 'neighbour.rs', 'src']


def test_creation_grant_is_refused_when_its_nearest_existing_directory_changes_before_launch(tmp_path: Path):
    """A missing parent that appears on the host between staging and argv
    construction would put the file in another view than the staged one:
    refused, never re-staged silently."""
    repo, staged, _ = _creation_fixture(tmp_path, 'src/game/mod.rs')
    (repo / 'src' / 'game').mkdir()
    with pytest.raises(BoundaryConfigurationError, match='changed while the boundary was prepared'):
        build_argv(staged, ['/bin/true'])


def test_carry_back_creates_authorized_files_with_their_missing_parents_and_nothing_else(tmp_path: Path):
    repo, _, staging = _creation_fixture(
        tmp_path, 'src/lib.rs', 'src/game/mod.rs', 'src/game/levels/one.rs', 'docs/records/CB-01.adoc',
        'src/untouched.rs')
    views = dict(staging.views)
    root_view, src_view = views[repo], views[repo / 'src']
    (root_view / 'docs' / 'records').mkdir(parents=True)
    (root_view / 'docs' / 'records' / 'CB-01.adoc').write_text('record\n')
    (root_view / 'docs' / 'stray.adoc').write_text('stray\n')
    (root_view / 'new-top.txt').write_text('stray\n')
    (src_view / 'neighbour.rs').write_text('')  # bwrap's mount point for the read-only neighbour
    (src_view / 'lib.rs').write_text('lib\n')
    (src_view / 'game' / 'levels').mkdir(parents=True)
    temporary = src_view / 'game' / 'mod.rs.tmp.1'
    temporary.write_text('mod\n')
    os.replace(temporary, src_view / 'game' / 'mod.rs')
    (src_view / 'game' / 'levels' / 'one.rs').write_text('one\n')
    (src_view / 'game' / 'levels' / 'one.rs').chmod(0o4755)
    (src_view / 'game' / 'abandoned.tmp').write_text('t')
    (src_view / 'game' / 'levels' / 'two.rs').write_text('two\n')
    notes = carry_back(staging)
    assert (repo / 'src' / 'lib.rs').read_text() == 'lib\n'
    assert (repo / 'src' / 'game' / 'mod.rs').read_text() == 'mod\n'
    assert (repo / 'src' / 'game' / 'levels' / 'one.rs').read_text() == 'one\n'
    assert (repo / 'docs' / 'records' / 'CB-01.adoc').read_text() == 'record\n'
    mode = (repo / 'src' / 'game' / 'levels' / 'one.rs').stat().st_mode
    assert mode & 0o100 and not mode & 0o7000  # executable kept, setuid dropped
    assert not (repo / 'src' / 'lib.rs').stat().st_mode & 0o111
    assert (repo / 'src' / 'neighbour.rs').read_text() == 'neighbour\n'
    assert sorted(p.relative_to(repo).as_posix() for p in repo.rglob('*') if '.git' not in p.parts) == [
        'docs', 'docs/records', 'docs/records/CB-01.adoc', 'src', 'src/game', 'src/game/levels',
        'src/game/levels/one.rs', 'src/game/mod.rs', 'src/lib.rs', 'src/neighbour.rs']
    assert [note.rsplit(': ', 1)[1] for note in notes] == [
        str(repo / 'docs' / 'stray.adoc'), str(repo / 'new-top.txt'),
        str(repo / 'src' / 'game' / 'abandoned.tmp'), str(repo / 'src' / 'game' / 'levels' / 'two.rs')]
    assert all('discarded' in note for note in notes)


@pytest.mark.parametrize('change', [
    'directory-at-target', 'symlink-at-target', 'symlink-parent', 'file-parent', 'hardlink', 'fifo',
    'appeared-on-host', 'parent-became-a-file-on-host', 'anchor-replaced-on-host', 'write-fails',
])
def test_carry_back_refuses_an_unsafe_creation_and_leaves_the_repository_as_it_was(tmp_path: Path, change: str):
    """Type changes, symlink and hardlink escapes, special files, races with
    the host and a failing write: nothing unauthorized reaches the
    repository, an existing host entry is never overwritten, the Coordinator
    removes only what it created itself, and a note names the file."""
    repo, _, staging = _creation_fixture(tmp_path, 'src/game/mod.rs')
    view = dict(staging.views)[repo / 'src']
    target = repo / 'src' / 'game' / 'mod.rs'
    outside = tmp_path / 'outside'
    outside.mkdir()
    if change == 'directory-at-target':
        (view / 'game' / 'mod.rs').mkdir(parents=True)
    elif change == 'symlink-at-target':
        (view / 'game').mkdir()
        (view / 'game' / 'mod.rs').symlink_to(repo / 'src' / 'neighbour.rs')
    elif change == 'symlink-parent':
        (outside / 'mod.rs').write_text('escaped\n')
        (view / 'game').symlink_to(outside, target_is_directory=True)
    elif change == 'file-parent':
        (view / 'game').write_text('a file where a directory belongs\n')
    elif change == 'hardlink':
        (view / 'game').mkdir()
        (view / 'game' / 'mod.rs').write_text('mod\n')
        os.link(view / 'game' / 'mod.rs', view / 'alias.rs')
    elif change == 'fifo':
        (view / 'game').mkdir()
        os.mkfifo(view / 'game' / 'mod.rs')
    else:
        (view / 'game').mkdir()
        (view / 'game' / 'mod.rs').write_text('mod\n')
    host_before = None
    if change == 'appeared-on-host':
        (repo / 'src' / 'game').mkdir()
        target.write_text('written on the host meanwhile\n')
        host_before = target.read_text()
    elif change == 'parent-became-a-file-on-host':
        (repo / 'src' / 'game').write_text('a file on the host\n')
    elif change == 'anchor-replaced-on-host':
        (repo / 'src').rename(tmp_path / 'moved-src')
        (repo / 'src').mkdir()
    if change == 'write-fails':
        from workflow_coordinator import execution_boundary
        with patch.object(execution_boundary.os, 'write', side_effect=OSError(errno.ENOSPC, 'No space left')):
            notes = carry_back(staging)
    else:
        notes = carry_back(staging)
    assert any('not created in the repository' in note and note.endswith(str(target)) for note in notes), notes
    if change == 'appeared-on-host':
        assert target.read_text() == host_before
    elif change == 'parent-became-a-file-on-host':
        assert (repo / 'src' / 'game').read_text() == 'a file on the host\n'
    else:
        assert not (repo / 'src' / 'game').exists()
    assert (outside / 'mod.rs').exists() == (change == 'symlink-parent')
    assert not (repo / 'src' / 'alias.rs').exists()
    if change != 'anchor-replaced-on-host':
        assert (repo / 'src' / 'neighbour.rs').read_text() == 'neighbour\n'


def test_carry_back_leaves_an_uncreated_authorized_file_absent_without_a_note(tmp_path: Path):
    repo, _, staging = _creation_fixture(tmp_path, 'src/game/mod.rs', 'docs/new.adoc')
    assert carry_back(staging) == ()
    assert sorted(p.name for p in repo.iterdir()) == ['.git', 'src']
    assert sorted(p.name for p in (repo / 'src').iterdir()) == ['neighbour.rs']


def test_staging_root_must_be_a_disjoint_real_directory(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    inside = repo / 'staging'
    inside.mkdir()
    external = tmp_path / 'external'
    (external / 'nested').mkdir(parents=True)
    real = tmp_path / 'real-staging'
    real.mkdir()
    link = tmp_path / 'link-staging'
    link.symlink_to(real)
    with pytest.raises(BoundaryConfigurationError, match='repository'):
        validate(repo, [scratch], staging_root=inside)
    with pytest.raises(BoundaryConfigurationError, match='external scratch'):
        validate(repo, [scratch], external_scratch=external, staging_root=external / 'nested')
    with pytest.raises(BoundaryConfigurationError, match='symlink'):
        validate(repo, [scratch], staging_root=link)
    with pytest.raises(BoundaryConfigurationError):
        validate(repo, [scratch], staging_root=tmp_path / 'missing')
    assert validate(repo, [scratch], staging_root=real).staging_root == real


def test_staged_views_nest_shallowest_first_and_keep_symlinks_as_symlinks(tmp_path: Path):
    repo = tmp_path / 'repo'
    (repo / 'docs' / 'reviews').mkdir(parents=True)
    (repo / '.git').mkdir()
    shallow, deep = repo / 'docs' / 'index.adoc', repo / 'docs' / 'reviews' / 'broad.adoc'
    shallow.write_text('i')
    deep.write_text('b')
    (repo / 'docs' / 'reviews' / 'link.adoc').symlink_to('../index.adoc')
    boundary = validate(repo, [Mount(deep, PurePosixPath(str(deep)), MountMode.WRITABLE),
                               Mount(shallow, PurePosixPath(str(shallow)), MountMode.WRITABLE),
                               Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    root = tmp_path / 'staging'
    root.mkdir()
    staged = replace(boundary, staging_root=root)
    stage(staged)
    argv = build_argv(staged, ['/bin/true'])
    assert argv.index(str(repo / 'docs')) < argv.index(str(repo / 'docs' / 'reviews'))
    assert argv[argv.index(str(repo / 'docs')) - 2:argv.index(str(repo / 'docs')) + 1] == [
        '--bind', str(root / 'view-0'), str(repo / 'docs')]
    link = str(repo / 'docs' / 'reviews' / 'link.adoc')
    assert argv[argv.index(link) - 2:argv.index(link) + 1] == ['--symlink', '../index.adoc', link]
    assert str(repo / 'docs' / 'reviews' / 'broad.adoc') not in argv
    assert str(repo / 'docs' / 'index.adoc') not in argv


def test_probe_uses_exactly_the_launch_system_view(tmp_path: Path):
    """Defect C: the probe is the launch's own generated system view (shared
    construction, not a copy) around `/bin/true`, with no extra namespace
    flag of its own."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    launch = build_argv(boundary, ['/bin/true'])
    probe = probe_system_view_argv(boundary.binary)
    assert probe[:2] == [boundary.binary, '--die-with-parent']
    assert probe[-4:] == ['--remount-ro', '/', '--', PROBE_COMMAND]
    view = probe[2:-4]
    assert launch[2:2 + len(view)] == view
    assert '--unshare-user' not in probe
    assert ['--ro-bind', '/usr', '/usr'] == view[view.index('/usr') - 1:view.index('/usr') + 2]


def test_git_symlink_is_rejected(tmp_path: Path):
    real_git = tmp_path.parent / 'real-git'
    real_git.mkdir()
    (tmp_path / '.git').symlink_to(real_git)
    with pytest.raises(BoundaryConfigurationError, match='.git'):
        validate(tmp_path, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])


def test_overlapping_destinations_rejected(tmp_path: Path):
    (tmp_path / '.git').mkdir()
    directory = tmp_path / 'dir'
    directory.mkdir()
    (directory / 'file').touch()
    with pytest.raises(BoundaryConfigurationError, match='overlapping'):
        validate(tmp_path, [Mount(directory, PurePosixPath(str(directory)), MountMode.WRITABLE),
                            Mount(directory / 'file', PurePosixPath(str(directory / 'file')), MountMode.WRITABLE),
                            Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])


def test_unreadable_writable_tree_fails_closed(tmp_path: Path):
    (tmp_path / '.git').mkdir()
    directory = tmp_path / 'dir'
    directory.mkdir()
    mounts = [Mount(directory, PurePosixPath(str(directory)), MountMode.WRITABLE),
              Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)]
    boundary = validate(tmp_path, mounts)
    with patch('workflow_coordinator.execution_boundary.os.scandir', side_effect=PermissionError('denied')):
        with patch('subprocess.run') as spawn:
            with pytest.raises(BoundaryConfigurationError, match='cannot inspect writable source'):
                run(boundary, ['/bin/true'])
            spawn.assert_not_called()


def test_hardlinked_fifo_in_writable_tree_is_rejected(tmp_path: Path):
    (tmp_path / '.git').mkdir()
    directory = tmp_path / 'dir'
    directory.mkdir()
    fifo = tmp_path / 'fifo'
    os.mkfifo(fifo)
    os.link(fifo, directory / 'alias')
    mounts = [Mount(directory, PurePosixPath(str(directory)), MountMode.WRITABLE),
              Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)]
    with pytest.raises(BoundaryConfigurationError, match='hardlink aliases'):
        validate(tmp_path, mounts)


def test_tmp_scratch_size_cap_is_generated(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)], tmp_size_bytes=123456)
    argv = build_argv(boundary, ['/bin/true'])
    index = next(i for i in range(len(argv) - 1) if argv[i] == '--tmpfs' and argv[i + 1] == '/tmp')
    assert argv[index - 2:index + 2] == ['--size', '123456', '--tmpfs', '/tmp']


def test_sandbox_root_is_remounted_read_only_after_all_mounts(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    argv = build_argv(boundary, ['/bin/true'])
    chdir_index = argv.index('--chdir')
    root_remount_indexes = [i for i, arg in enumerate(argv) if arg == '--remount-ro' and argv[i + 1] == '/']
    assert len(root_remount_indexes) == 1
    assert root_remount_indexes[0] < chdir_index


def test_proc_and_pid_namespace_flags_present_without_as_pid_1(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    argv = build_argv(boundary, ['/bin/true'])
    assert '--unshare-pid' in argv
    assert '--new-session' in argv
    assert '--as-pid-1' not in argv
    index = argv.index('--proc')
    assert argv[index:index + 2] == ['--proc', '/proc']


def test_generated_etc_entries_are_bound_read_only_when_present(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    argv = build_argv(boundary, ['/bin/true'])
    for etc_path in ('/etc/resolv.conf', '/etc/hosts', '/etc/nsswitch.conf', '/etc/ssl/certs', '/etc/passwd'):
        if os.path.exists(etc_path):
            index = argv.index(etc_path)
            assert argv[index - 1] == '--ro-bind'
            assert argv[index + 1] == etc_path


def test_external_scratch_is_validated_and_mounted_after_private_tmp(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    external_root = tmp_path / 'external'
    external_root.mkdir()
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], external_scratch=external_root)
    assert boundary.external_scratch == external_root
    argv = build_argv(boundary, ['/bin/true'])
    tmpfs_index = argv.index('/tmp', argv.index('--tmpfs')) - 1
    assert argv[tmpfs_index:tmpfs_index + 2] == ['--tmpfs', '/tmp']
    bind_index = argv.index(str(external_root))
    assert argv[bind_index - 1] == '--bind'
    assert argv[bind_index + 1] == str(EXTERNAL_SCRATCH_DESTINATION)
    assert bind_index > tmpfs_index


def test_external_scratch_absent_by_default(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    assert boundary.external_scratch is None
    argv = build_argv(boundary, ['/bin/true'])
    assert str(EXTERNAL_SCRATCH_DESTINATION) not in argv


def test_external_scratch_invalid_configurations_never_spawn(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    external_root = tmp_path / 'external'
    external_root.mkdir()
    nested_in_repo = repo / 'nested'
    nested_in_repo.mkdir()
    forbidden_file = tmp_path / 'forbidden-file'
    forbidden_file.write_text('not a directory')
    link_root = tmp_path / 'external-link'
    link_root.symlink_to(external_root)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    system_root = next((Path(p) for p in ('/usr', '/bin', '/sbin', '/lib', '/lib64') if os.path.exists(p)), None)
    bad_external_scratch = [
        nested_in_repo,  # overlaps the repository
        forbidden_file,  # not a directory
        link_root,  # not a real (non-symlink) path
        tmp_path / 'missing',  # does not exist
        Path('relative-external'),  # not absolute
    ] + ([system_root] if system_root is not None else [])
    with patch('subprocess.run') as spawn:
        for bad in bad_external_scratch:
            with pytest.raises(BoundaryConfigurationError):
                validate(repo, [scratch], external_scratch=bad)
        spawn.assert_not_called()


def test_external_scratch_arbitrary_host_path_cannot_be_substituted(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    external_root = tmp_path / 'external'
    external_root.mkdir()
    unauthorized = tmp_path / 'unauthorized'
    unauthorized.mkdir()
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    substitute = Mount(unauthorized, EXTERNAL_SCRATCH_DESTINATION, MountMode.EXTERNAL_SCRATCH)
    with patch('subprocess.run') as spawn:
        with pytest.raises(BoundaryConfigurationError, match='external_scratch parameter'):
            validate(repo, [scratch, substitute])
        # Even alongside a legitimately authorized external_scratch, a directly
        # constructed EXTERNAL_SCRATCH mount must still be rejected: the
        # dedicated parameter is the only authorized channel, never an entry
        # in the ordinary mounts sequence.
        with pytest.raises(BoundaryConfigurationError, match='external_scratch parameter'):
            validate(repo, [scratch, substitute], external_scratch=external_root)
        # Two directly constructed EXTERNAL_SCRATCH mounts (an attempt at more
        # than one external scratch bind) are rejected the same way.
        second_substitute = Mount(external_root, EXTERNAL_SCRATCH_DESTINATION, MountMode.EXTERNAL_SCRATCH)
        with pytest.raises(BoundaryConfigurationError, match='external_scratch parameter'):
            validate(repo, [scratch, substitute, second_substitute])
        spawn.assert_not_called()


def test_external_scratch_hardlink_alias_is_rejected(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    external_root = tmp_path / 'external'
    external_root.mkdir()
    fifo = tmp_path / 'external-fifo'
    os.mkfifo(fifo)
    os.link(fifo, external_root / 'alias')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='hardlink aliases'):
        validate(repo, [scratch], external_scratch=external_root)


def test_external_scratch_root_symlink_is_rejected_before_any_access(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    forbidden = tmp_path / 'forbidden'
    forbidden.mkdir()
    secret = forbidden / 'secret'
    secret.write_text('host secret')
    root_link = tmp_path / 'external-link'
    root_link.symlink_to(forbidden)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with patch('subprocess.run') as spawn:
        with pytest.raises(BoundaryConfigurationError):
            validate(repo, [scratch], external_scratch=root_link)
        spawn.assert_not_called()
    assert secret.read_text() == 'host secret'


def test_provider_channel_is_bound_read_only_for_claude_and_read_write_for_codex(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    channel = tmp_path / 'channel'
    channel.mkdir()
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)

    read_only = validate(repo, [scratch], provider_channel=channel)
    argv = build_argv(read_only, ['/bin/true'])
    index = argv.index(str(channel))
    assert argv[index - 1] == '--ro-bind'

    writable = validate(repo, [scratch], provider_channel=channel, provider_channel_writable=True)
    argv = build_argv(writable, ['/bin/true'])
    index = argv.index(str(channel))
    assert argv[index - 1] == '--bind'


def test_provider_channel_must_not_be_the_run_state_directory(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    run_root = tmp_path / 'run-root'
    run_root.mkdir()
    (run_root / 'run.json').write_text('{}')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='Run state directory'):
        validate(repo, [scratch], provider_channel=run_root)


def test_provider_channel_must_be_disjoint_and_a_directory(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    inside_repo = repo / 'channel'
    inside_repo.mkdir()
    not_a_directory = tmp_path / 'channel-file'
    not_a_directory.write_text('x')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    for bad in (inside_repo, not_a_directory, tmp_path / 'missing'):
        with pytest.raises(BoundaryConfigurationError):
            validate(repo, [scratch], provider_channel=bad)


def test_provider_channel_writable_grant_runs_hardlink_walk(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    channel = tmp_path / 'channel'
    channel.mkdir()
    fifo = tmp_path / 'channel-fifo'
    os.mkfifo(fifo)
    os.link(fifo, channel / 'alias')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='hardlink aliases'):
        validate(repo, [scratch], provider_channel=channel, provider_channel_writable=True)


def test_readable_host_paths_are_bound_read_only(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    auth = tmp_path / 'auth-token'
    auth.write_text('token')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], readable_host_paths=(auth,))
    argv = build_argv(boundary, ['/bin/true'])
    index = argv.index(str(auth))
    assert argv[index - 1] == '--ro-bind'
    assert argv[index + 1] == str(auth)


def test_readable_host_path_requires_an_existing_absolute_path(tmp_path: Path):
    """States exactly what this check proves: a nonexistent path and a
    relative path are refused. It does *not* prove narrowness -- an
    arbitrary *existing*, disjoint host path is accepted by design; see
    ``test_readable_host_path_accepts_any_existing_disjoint_host_path``
    below and F3's disposition (the operator's own responsibility, not a
    technically enforced invariant)."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    for bad in (tmp_path / 'missing', Path('relative-auth')):
        with pytest.raises(BoundaryConfigurationError):
            validate(repo, [scratch], readable_host_paths=(bad,))


def test_readable_host_path_accepts_any_existing_disjoint_host_path(tmp_path: Path):
    """F3 (maintainer disposition, 2026-11-26): the choice of the
    authentication mount is the operator's own responsibility; WFC enforces
    the boundary the operator set against the agent, and does not protect
    the operator from the operator's own authorization decisions. No
    narrowing check exists or is added -- a whole directory (not just a
    single file) is accepted exactly like a single file, as long as it is
    absolute, canonical, existing and disjoint from every other mount. This
    is accepted behaviour, not a defect; see
    `docs/operator_manual/ch01_orientation/02_boundaries.adoc` for the
    operator-facing statement that this is an explicit extension of the
    read authority, and the contract's `<<outside-sources>>` section for
    why no further restriction is authorized here."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    whole_directory = tmp_path / 'a-whole-credential-directory'
    whole_directory.mkdir()
    (whole_directory / 'id_ed25519').write_text('not a real key')
    (whole_directory / 'unrelated-project').mkdir()
    boundary = validate(repo, [scratch], readable_host_paths=(whole_directory,))
    assert boundary.readable_host_paths == (whole_directory,)
    argv = build_argv(boundary, ['/bin/true'])
    index = argv.index(str(whole_directory))
    assert argv[index - 1] == '--ro-bind'


def test_designated_external_mounts_cannot_overlap_the_generated_system_view(tmp_path: Path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    # /etc is the parent of generated-view entries (/etc/passwd etc.) but not
    # one of the system roots, so this exercises the generated-system-view
    # check specifically rather than the earlier system-mount overlap check.
    assert os.path.isdir('/etc')
    with pytest.raises(BoundaryConfigurationError, match='generated system view'):
        validate(repo, [scratch], provider_channel=Path('/etc'))


def test_undesignated_mount_with_outside_repository_source_is_refused(tmp_path: Path):
    """N16's companion assertion: the three designated external-mount
    parameters (external scratch, provider channel, provider authentication)
    are each separately validated, never a general relaxation of
    ``source.relative_to(repository)``. An arbitrary host path offered
    through a plain, undesignated ``Mount`` -- the fourth, unenumerated
    route -- is still refused by that unchanged generic rule, and the
    attempted source is left untouched."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    outside = tmp_path / 'outside-host-path'
    outside.write_text('data')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='inside repository'):
        validate(repo, [scratch, Mount(outside, PurePosixPath(str(outside)), MountMode.WRITABLE)])
    assert outside.read_text() == 'data'


# --------------------------------------------------------------------------
# Provider-executable grant (<<m7>>/<<m8>>'s fourth designated kind,
# WI-WFC-PROVIDER-BOUNDARY-003): an explicitly operator-selected ordinary
# host installation of a provider CLI, outside the generated system view and
# outside the repository, exposed narrowly and read-only.
# --------------------------------------------------------------------------

def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    return repo


def test_provider_executable_plain_file_is_bound_read_only_at_its_own_path(tmp_path: Path):
    repo = _repo(tmp_path)
    binary = tmp_path / 'install' / 'bin' / 'codex'
    binary.parent.mkdir(parents=True)
    binary.write_text('#!/bin/sh\necho codex\n')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(binary,))
    assert boundary.provider_executable_paths == (binary,)
    argv = build_argv(boundary, ['/bin/true'])
    index = argv.index(str(binary))
    assert argv[index - 1] == '--ro-bind'
    assert argv[index + 1] == str(binary)


def test_provider_executable_directory_entry_is_bound_read_only(tmp_path: Path):
    repo = _repo(tmp_path)
    package = tmp_path / 'install' / 'lib' / 'node_modules' / 'codex-cli'
    package.mkdir(parents=True)
    (package / 'cli.js').write_text('// entry\n')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(package,))
    argv = build_argv(boundary, ['/bin/true'])
    index = argv.index(str(package))
    assert argv[index - 1] == '--ro-bind'


def test_provider_executable_symlink_chain_is_recreated_and_only_the_final_target_bound(tmp_path: Path):
    """A `npm`/version-manager-shaped install: the named entry is a symlink
    (as an `nvm`-style ``bin/codex`` entry would be) to the real package
    file elsewhere. Only the final, non-symlink file is actually bound;
    the symlink hop is recreated with ``--symlink``, never followed on the
    host beyond this one controlled walk."""
    repo = _repo(tmp_path)
    real = tmp_path / 'install' / 'lib' / 'node_modules' / 'codex-cli' / 'cli.js'
    real.parent.mkdir(parents=True)
    real.write_text('// entry\n')
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    relative_target = os.path.relpath(real, entry.parent)
    entry.symlink_to(relative_target)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(entry,))
    assert boundary.provider_executable_paths == (entry,)
    argv = build_argv(boundary, ['/bin/true'])
    symlink_index = argv.index(str(entry))
    assert argv[symlink_index - 2] == '--symlink'
    assert argv[symlink_index - 1] == relative_target
    bind_index = argv.index(str(real))
    assert argv[bind_index - 1] == '--ro-bind'
    assert argv[bind_index + 1] == str(real)


def test_provider_executable_targets_reports_every_hop_and_the_final_target(tmp_path: Path):
    real = tmp_path / 'install' / 'lib' / 'cli.js'
    real.parent.mkdir(parents=True)
    real.write_text('// entry\n')
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)
    assert provider_executable_targets((entry,)) == frozenset({entry, real})


def test_provider_executable_path_must_be_absolute(tmp_path: Path):
    repo = _repo(tmp_path)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='must be absolute'):
        validate(repo, [scratch], provider_executable_paths=(Path('relative-codex'),))


def test_provider_executable_path_requires_an_existing_path(tmp_path: Path):
    repo = _repo(tmp_path)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='cannot be inspected'):
        validate(repo, [scratch], provider_executable_paths=(tmp_path / 'missing-codex',))


def test_provider_executable_circular_symlink_is_rejected(tmp_path: Path):
    repo = _repo(tmp_path)
    a = tmp_path / 'a'
    b = tmp_path / 'b'
    a.symlink_to(b)
    b.symlink_to(a)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='circular symlink'):
        validate(repo, [scratch], provider_executable_paths=(a,))


def test_provider_executable_symlink_chain_longer_than_the_bound_is_rejected(tmp_path: Path):
    repo = _repo(tmp_path)
    final = tmp_path / 'final'
    final.write_text('data')
    current = final
    # One hop more than the module's own bound, so the walk must refuse by
    # name instead of eventually succeeding.
    for index in range(41):
        link = tmp_path / f'hop-{index}'
        link.symlink_to(current)
        current = link
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='more than .* symlink hops'):
        validate(repo, [scratch], provider_executable_paths=(current,))


def test_provider_executable_path_cannot_be_the_whole_home_directory_or_dot_local(tmp_path: Path, monkeypatch):
    repo = _repo(tmp_path)
    home = tmp_path / 'home'
    home.mkdir()
    (home / '.local').mkdir()
    monkeypatch.setattr(Path, 'home', lambda: home)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='whole home directory'):
        validate(repo, [scratch], provider_executable_paths=(home,))
    with pytest.raises(BoundaryConfigurationError, match='whole home directory'):
        validate(repo, [scratch], provider_executable_paths=(home / '.local',))


def test_provider_executable_narrow_subdirectory_of_home_is_accepted(tmp_path: Path, monkeypatch):
    """The never-broad guardrail refuses exactly the whole home directory and
    exactly ``~/.local``, not every path beneath them: a narrow,
    explicitly-named install tree inside either is accepted, matching the
    realistic version-manager install shape this category exists for."""
    repo = _repo(tmp_path)
    home = tmp_path / 'home'
    install = home / '.local' / 'share' / 'codex' / 'bin' / 'codex'
    install.parent.mkdir(parents=True)
    install.write_text('data')
    monkeypatch.setattr(Path, 'home', lambda: home)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(install,))
    assert boundary.provider_executable_paths == (install,)


@pytest.mark.parametrize('reserved', ('.claude', '.codex'))
def test_provider_executable_path_cannot_pass_through_a_reserved_provider_config_name(tmp_path: Path, reserved):
    repo = _repo(tmp_path)
    install = tmp_path / reserved / 'bin' / 'codex'
    install.parent.mkdir(parents=True)
    install.write_text('data')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='provider configuration directory'):
        validate(repo, [scratch], provider_executable_paths=(install,))


def test_provider_executable_path_cannot_overlap_the_provider_channel(tmp_path: Path):
    repo = _repo(tmp_path)
    channel = tmp_path / 'channel'
    channel.mkdir()
    install = channel / 'codex'
    install.write_text('data')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='provider channel directory'):
        validate(repo, [scratch], provider_channel=channel, provider_executable_paths=(install,))


def test_provider_executable_path_cannot_overlap_the_provider_authentication_path(tmp_path: Path):
    repo = _repo(tmp_path)
    auth = tmp_path / 'auth'
    auth.write_text('token')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='provider authentication path'):
        validate(repo, [scratch], readable_host_paths=(auth,), provider_executable_paths=(auth,))


def test_provider_executable_paths_may_nest_one_inside_another(tmp_path: Path):
    """Changed deliberately with WI-WFC-PROVIDER-BOUNDARY-004 (was
    ``..._cannot_overlap_one_another``): H002's own non-blocking suggestion
    ("permitting a hop or final target nested inside another named
    directory entry would make the primary target shape directly
    expressible") is now the behavior -- naming a package directory
    alongside a file inside it is containment, not an accidental double
    grant: the directory entry's whole subtree is already reachable by
    design (ch01's "for a directory, everything under it"), and this is
    exactly the shape `derive_required_provider_resources` derives
    automatically for a version-manager `bin` entry resolving into an npm
    package. No longer refused; both are accepted and both appear in the
    validated boundary."""
    repo = _repo(tmp_path)
    install_dir = tmp_path / 'install'
    install_dir.mkdir()
    binary = install_dir / 'codex'
    binary.write_text('data')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(install_dir, binary))
    assert boundary.provider_executable_paths == tuple(sorted((install_dir, binary), key=str))


def test_provider_executable_paths_cannot_name_the_same_path_twice(tmp_path: Path):
    """What the relaxation above does not permit: a literal duplicate --
    the same path named twice -- is still refused by name, as a meaningless
    repetition rather than a legitimate containment."""
    repo = _repo(tmp_path)
    binary = tmp_path / 'install' / 'codex'
    binary.parent.mkdir(parents=True)
    binary.write_text('data')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='name the same path twice'):
        validate(repo, [scratch], provider_executable_paths=(binary, binary))


def test_provider_executable_destination_cannot_overlap_the_generated_system_view(tmp_path: Path):
    repo = _repo(tmp_path)
    assert os.path.isdir('/etc')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='generated system view'):
        validate(repo, [scratch], provider_executable_paths=(Path('/etc/passwd'),))


def test_provider_executable_path_cannot_be_inside_the_repository(tmp_path: Path):
    repo = _repo(tmp_path)
    inside = repo / 'codex'
    inside.write_text('data')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='overlaps the repository'):
        validate(repo, [scratch], provider_executable_paths=(inside,))


def test_provider_executable_path_rejects_a_fifo(tmp_path: Path):
    repo = _repo(tmp_path)
    fifo = tmp_path / 'codex-fifo'
    os.mkfifo(fifo)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='neither a regular file nor a directory'):
        validate(repo, [scratch], provider_executable_paths=(fifo,))


# -- WI-WFC-PROVIDER-BOUNDARY-003 H003 (F001) --------------------------------
#
# Every guardrail above (the reserved-provider-config-name check, the whole-
# home/``~/.local`` check, the repository-overlap check) is applied to a
# path's literal string, while bwrap resolves that same string through the
# host kernel. A symlinked *directory component* -- never the entry's own
# final component, which legitimately may be a symlink -- lets the literal
# string diverge from the inode actually bound, defeating each guardrail in
# turn. These reproduce each bypass and confirm it is now refused by name.

def test_provider_executable_path_cannot_alias_a_reserved_provider_config_name_via_a_symlinked_directory(
    tmp_path: Path,
):
    repo = _repo(tmp_path)
    real_config = tmp_path / '.claude' / 'local'
    real_config.mkdir(parents=True)
    (real_config / 'cli.js').write_text('// entry\n')
    install = tmp_path / 'install'
    install.mkdir()
    (install / 'lib').symlink_to(real_config)
    entry = install / 'bin' / 'claude'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(os.path.relpath(install / 'lib' / 'cli.js', entry.parent))
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='symlinked directory component'):
        validate(repo, [scratch], provider_executable_paths=(entry,))


def test_provider_executable_path_cannot_alias_the_whole_home_directory_via_a_symlinked_directory(
    tmp_path: Path, monkeypatch,
):
    repo = _repo(tmp_path)
    home = tmp_path / 'home'
    (home / '.local').mkdir(parents=True)
    monkeypatch.setattr(Path, 'home', lambda: home)
    install = tmp_path / 'install'
    install.mkdir()
    (install / 'h').symlink_to(home)
    entry = install / 'h' / '.local'
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='symlinked directory component'):
        validate(repo, [scratch], provider_executable_paths=(entry,))


def test_provider_executable_path_cannot_alias_the_repository_via_a_symlinked_directory(tmp_path: Path):
    repo = _repo(tmp_path)
    install = tmp_path / 'install'
    install.mkdir()
    (install / 'r').symlink_to(repo)
    entry = install / 'r' / '.git'
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='symlinked directory component'):
        validate(repo, [scratch], provider_executable_paths=(entry,))


def test_provider_executable_symlinked_final_component_still_accepted(tmp_path: Path):
    """Control: the canonical-directory-component guardrail (F001) refuses
    only a symlinked *directory* component. The entry's own final component
    may legitimately be a symlink -- the version-manager shape
    ``test_provider_executable_symlink_chain_is_recreated_and_only_the_final_target_bound``
    already covers -- and is unaffected."""
    repo = _repo(tmp_path)
    real = tmp_path / 'install' / 'lib' / 'cli.js'
    real.parent.mkdir(parents=True)
    real.write_text('// entry\n')
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(entry,))
    assert boundary.provider_executable_paths == (entry,)


# -- WI-WFC-PROVIDER-BOUNDARY-004 --------------------------------------------
#
# The HOME-symlink bypass H005 recorded as a non-blocking observation
# (`_check_provider_executable_not_broad` compared against the literal,
# possibly-symlinked ``$HOME`` rather than its own canonical form), and the
# narrow automatic derivation of a provider executable's own additionally
# required host resources (a scripted entry's shebang interpreter, an npm
# package's enclosing directory) that lets an ordinary installation work
# without any operator-named `WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS` entry.

def test_provider_executable_path_cannot_alias_the_whole_home_directory_via_a_symlinked_home(
    tmp_path: Path, monkeypatch,
):
    """WI-WFC-PROVIDER-BOUNDARY-003 H005's non-blocking observation, fixed
    here: on a host where ``$HOME`` is itself reached through a symlink,
    naming the *canonical* ``~/.local`` directly -- never through the
    symlinked directory component itself, which
    ``test_provider_executable_path_cannot_alias_the_whole_home_directory_via_a_symlinked_directory``
    already refuses -- used to bypass the whole-home-directory guardrail
    entirely, because it compared against the literal, unresolved
    ``Path.home()`` rather than its own canonical form. It is the same inode
    as the literal ``$HOME`` and must be refused the same way."""
    repo = _repo(tmp_path)
    real_home = tmp_path / 'export' / 'home' / 'u'
    real_home.mkdir(parents=True)
    (real_home / '.local').mkdir()
    linked_home = tmp_path / 'home' / 'u'
    linked_home.parent.mkdir(parents=True)
    linked_home.symlink_to(real_home)
    monkeypatch.setattr(Path, 'home', lambda: linked_home)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    with pytest.raises(BoundaryConfigurationError, match='whole home directory'):
        validate(repo, [scratch], provider_executable_paths=(real_home,))
    with pytest.raises(BoundaryConfigurationError, match='whole home directory'):
        validate(repo, [scratch], provider_executable_paths=(real_home / '.local',))


# -- WI-WFC-PROVIDER-BOUNDARY-005 --------------------------------------------
#
# The H009 broad review's own named coverage gap (WI-WFC-PROVIDER-BOUNDARY-004):
# no committed regression repointed a provider-executable symlink between
# validation and launch. ``validate()`` and ``build_argv()`` never share a
# cached chain resolution -- ``build_argv()`` (through ``_revalidated``) walks
# the entry's symlink chain fresh, immediately before building the mount
# arguments -- so a host-side repoint between the two is re-checked, never
# assumed. These cases pin that property at the argv-construction level
# (`tests/integration/test_execution_boundary_bwrap.py` pins the same property
# through a real kernel `exec`).

def test_provider_executable_symlink_retargeted_between_validate_and_build_argv_binds_the_current_target(
    tmp_path: Path,
):
    """A legitimate automatic provider update landing between preparation
    and execution: the entry is repointed at a different, equally
    admissible target after ``validate()`` has already run. ``build_argv()``
    binds whatever the entry currently resolves to -- the newly checked
    target -- never the stale one ``validate()`` saw."""
    repo = _repo(tmp_path)
    first = tmp_path / 'install' / 'v1' / 'codex'
    first.parent.mkdir(parents=True)
    first.write_text('data')
    second = tmp_path / 'install' / 'v2' / 'codex'
    second.parent.mkdir(parents=True)
    second.write_text('data')
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(first)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(entry,))
    assert boundary.provider_executable_paths == (entry,)

    entry.unlink()
    entry.symlink_to(second)

    argv = build_argv(boundary, ['/bin/true'])
    bind_triples = [argv[i:i + 3] for i, token in enumerate(argv) if token == '--ro-bind']
    assert ['--ro-bind', str(second), str(second)] in bind_triples
    assert str(first) not in argv


def test_provider_executable_symlink_retargeted_to_a_refused_location_fails_closed_at_build_argv(
    tmp_path: Path,
):
    """The fail-closed half of the same property: a repoint that lands
    somewhere ``validate()`` has always refused -- here, inside the
    repository -- is refused again at ``build_argv()``, exactly as if the
    operator had named it directly. ``validate()``'s earlier pass on the
    original target carries no weight: nothing unchecked is ever bound."""
    repo = _repo(tmp_path)
    real = tmp_path / 'install' / 'codex-real'
    real.parent.mkdir(parents=True)
    real.write_text('data')
    forbidden = repo / 'forbidden-codex'
    forbidden.write_text('data')
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(entry,))

    entry.unlink()
    entry.symlink_to(forbidden)

    with pytest.raises(BoundaryConfigurationError, match='overlaps the repository'):
        build_argv(boundary, ['/bin/true'])


def test_provider_executable_same_path_content_replacement_is_bound_by_path_not_by_content(
    tmp_path: Path,
):
    """Content identity is deliberately not this layer's job (the module
    docstring; the Front Door's own ``executable_sha256`` pin,
    `frontdoor.lifecycle._verify_identities_unchanged`, is the one check
    that catches an in-place content swap -- see
    ``test_resolved_executable_through_a_symlink_entry_pins_the_dereferenced_target_not_the_entry``
    and ``test_executable_changed_after_authorization_refuses_before_any_effect``
    in ``tests/unit/test_lifecycle_controller.py``). This layer binds and
    executes whatever currently sits at the authorized *path*: an in-place
    rewrite between ``validate()`` and ``build_argv()``, no symlink
    involved, is not refused here and is not silently special-cased either
    -- it is the documented boundary between the two layers, pinned so a
    future change cannot narrow either layer's responsibility unnoticed."""
    repo = _repo(tmp_path)
    binary = tmp_path / 'install' / 'codex'
    binary.parent.mkdir(parents=True)
    binary.write_text('original')
    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(binary,))

    binary.write_text('replaced')

    argv = build_argv(boundary, ['/bin/true'])
    bind_index = argv.index(str(binary))
    assert argv[bind_index - 1] == '--ro-bind'
    assert binary.read_text() == 'replaced'


def test_derive_required_provider_resources_resolves_an_absolute_shebang_interpreter(tmp_path: Path):
    """The accepted D9 residual WI-WFC-PROVIDER-BOUNDARY-003 recorded (a
    scripted launcher's interpreter is never auto-discovered) is narrowed
    here: an absolute shebang interpreter outside the generated system view
    is a safely-determinable required resource, named exactly as
    ``execve(2)`` itself would resolve it -- never followed beyond that one
    fact."""
    interpreter = tmp_path / 'opt' / 'runtime' / 'bin' / 'interpreter'
    interpreter.parent.mkdir(parents=True)
    interpreter.write_text('fake interpreter')
    interpreter.chmod(0o755)
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.write_text(f'#!{interpreter}\nprint("unreachable")\n')
    entry.chmod(0o755)
    assert derive_required_provider_resources((entry,)) == (interpreter,)


def test_derive_required_provider_resources_resolves_an_env_indirected_interpreter(tmp_path: Path, monkeypatch):
    """The ``#!/usr/bin/env NAME`` form (the real Codex/npm shape this
    Commission's task names: a Node-based package launcher) is resolved by
    name on the Coordinator's own ``PATH`` -- never the confined process's --
    exactly as ``env`` itself would resolve it."""
    interpreter = tmp_path / 'nvm' / 'versions' / 'node' / 'v22.23.2' / 'bin' / 'node'
    interpreter.parent.mkdir(parents=True)
    interpreter.write_text('fake node')
    interpreter.chmod(0o755)
    monkeypatch.setattr(
        execution_boundary_module.shutil, 'which',
        lambda name: str(interpreter) if name == 'node' else None,
    )
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.write_text('#!/usr/bin/env node\nconsole.log("unreachable")\n')
    entry.chmod(0o755)
    assert derive_required_provider_resources((entry,)) == (interpreter,)


def test_derive_required_provider_resources_skips_a_view_visible_interpreter(tmp_path: Path, monkeypatch):
    """An interpreter that already resolves inside the generated system view
    (the real, common case for ``python3``/``sh`` and often ``node`` too)
    needs no provider-executable grant at all -- `validate()` would refuse
    naming one there as overlapping the generated system view -- so it is
    never returned as a candidate."""
    monkeypatch.setattr(
        execution_boundary_module.shutil, 'which',
        lambda name: '/usr/bin/node' if name == 'node' else None,
    )
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.write_text('#!/usr/bin/env node\nconsole.log("unreachable")\n')
    entry.chmod(0o755)
    assert derive_required_provider_resources((entry,)) == ()


def test_derive_required_provider_resources_skips_an_interpreter_reachable_only_via_a_bin_symlink_alias(
    tmp_path: Path, monkeypatch,
):
    """On a merged-``/usr`` host ``/bin`` is itself a symlink to ``/usr/bin``,
    and `_system_view_args` recreates that symlink rather than a second
    bind; a literal ``/bin/sh`` interpreter token is therefore already
    reachable because its own realpath lies under the ``/usr`` bind, not
    because ``/bin`` is separately one of the generated roots -- comparing
    the literal candidate against the roots' own realpath would miss this."""
    monkeypatch.setattr(execution_boundary_module.shutil, 'which', lambda name: '/bin/sh' if name == 'sh' else None)
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.write_text('#!/usr/bin/env sh\necho unreachable\n')
    entry.chmod(0o755)
    assert derive_required_provider_resources((entry,)) == ()


def test_derive_required_provider_resources_skips_an_unresolvable_interpreter(tmp_path: Path):
    """A shebang interpreter that cannot be resolved on this host at all
    (the accepted D9 residual: the operator did not also authorize it) is
    silently skipped here, not raised -- `validate()`'s own guardrails never
    see a nonexistent candidate, and the launch still fails closed inside
    the sandbox exactly as before, now for a genuinely unresolvable case."""
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.write_text('#!/opt/does-not-exist/bin/missing-interpreter\nprint("unreachable")\n')
    entry.chmod(0o755)
    assert derive_required_provider_resources((entry,)) == ()


def test_derive_required_provider_resources_is_empty_for_a_plain_native_binary(tmp_path: Path):
    """The other real installation shape this Commission's task names: a
    native, versioned executable with no shebang and no ``node_modules``
    path component needs no additional derived resource at all -- its own
    symlink chain (already handled by `validate()`/`build_argv()` directly)
    is everything an ordinary Claude-shaped install needs."""
    entry = tmp_path / 'install' / 'bin' / 'claude'
    entry.parent.mkdir(parents=True)
    entry.write_bytes(b'\x7fELF fake native binary data')
    entry.chmod(0o755)
    assert derive_required_provider_resources((entry,)) == ()


def test_derive_required_provider_resources_finds_the_enclosing_npm_package_directory(tmp_path: Path):
    """npm's own fixed install-layout convention, including the scoped
    form: the enclosing package directory -- never anything that package
    itself ``require()``s -- is a safely-determinable required resource for
    an entry resolving inside it."""
    package = tmp_path / 'install' / 'lib' / 'node_modules' / '@openai' / 'codex-cli'
    (package / 'bin').mkdir(parents=True)
    entry = package / 'bin' / 'cli.js'
    entry.write_text('// entry\n')
    assert derive_required_provider_resources((entry,)) == (package,)


def test_derive_required_provider_resources_does_not_derive_above_the_package_root_itself(tmp_path: Path):
    """Naming the package root itself (or anything above it) derives
    nothing further -- the rule only ever narrows to the one package the
    entry already lies inside, never widens past it."""
    package = tmp_path / 'install' / 'lib' / 'node_modules' / 'codex-cli'
    package.mkdir(parents=True)
    assert derive_required_provider_resources((package,)) == ()
    above = package.parent
    assert derive_required_provider_resources((above,)) == ()


def test_derive_required_provider_resources_combines_interpreter_and_package_root(tmp_path: Path, monkeypatch):
    """The realistic Node-based package launcher shape: both derived facts
    at once, for the one entry naming the version-manager-shaped ``bin``
    symlink into the package."""
    interpreter = tmp_path / 'nvm' / 'versions' / 'node' / 'v22.23.2' / 'bin' / 'node'
    interpreter.parent.mkdir(parents=True)
    interpreter.write_text('fake node')
    interpreter.chmod(0o755)
    monkeypatch.setattr(
        execution_boundary_module.shutil, 'which',
        lambda name: str(interpreter) if name == 'node' else None,
    )
    package = tmp_path / 'install' / 'lib' / 'node_modules' / 'codex-cli'
    package.mkdir(parents=True)
    real = package / 'bin' / 'codex.js'
    real.parent.mkdir()
    real.write_text('#!/usr/bin/env node\nconsole.log("unreachable")\n')
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)
    assert derive_required_provider_resources((entry,)) == tuple(sorted((interpreter, package)))
