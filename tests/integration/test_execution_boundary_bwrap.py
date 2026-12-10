import ast
import hashlib
import os
import shlex
import shutil
import stat
import subprocess
from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest

from workflow_coordinator.execution_boundary import (
    BoundaryConfigurationError, EXTERNAL_SCRATCH_DESTINATION, GIT_FILE_MASK_SOURCE, Mount, MountMode,
    build_argv, carry_back, derive_required_provider_resources, discard_staging, probe_system_view, run, stage,
    validate,
)
from workflow_coordinator.git_facts import TrustedCommitError, trusted_commit
from workflow_coordinator.model import CommitIntent


def test_real_filesystem_boundary(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    (repo / '.git' / 'secret').write_text('git secret')
    (repo / 'readable').write_text('read content')
    protected = repo / 'protected'
    protected.write_text('unchanged')
    before = protected.stat().st_mtime_ns
    writable = repo / 'writable'
    writable.mkdir()
    repo_tmp = repo / 'tmp'
    repo_tmp.mkdir()
    sentinel = repo_tmp / 'sentinel'
    sentinel.write_text('repository temporary data')
    tmp_before = repo_tmp.stat().st_mtime_ns
    private = tmp_path / 'private'
    private.mkdir()
    secret = private / 'secret'
    secret.write_text('host secret')
    (writable / 'escape').symlink_to(secret)
    boundary = validate(repo, [Mount(writable, PurePosixPath(str(writable)), MountMode.WRITABLE),
                               Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    script = f'''
set -eu
[ "$(cat {repo}/readable)" = 'read content' ]
printf changed > {writable}/created
if (echo bad > {repo}/protected) 2>/dev/null; then exit 1; fi
if [ -e "$1" ] || [ -e "$2" ] || cat "$1" 2>/dev/null || ls "$2" 2>/dev/null; then exit 2; fi
if cat {repo}/.git/secret 2>/dev/null || (echo bad > {repo}/.git/new) 2>/dev/null; then exit 3; fi
printf scratch > /tmp/private-file
[ "$(cat /tmp/private-file)" = scratch ]
if (echo bad > {writable}/escape) 2>/dev/null; then exit 4; fi
if (echo bad > {writable}/../../private/secret) 2>/dev/null; then exit 5; fi
'''
    result = run(boundary, ['/bin/sh', '-c', script, 'fixture', str(secret), str(private)])
    assert result.returncode == 0, result.stderr
    assert (writable / 'created').read_text() == 'changed'
    assert protected.read_text() == 'unchanged'
    assert protected.stat().st_mtime_ns == before
    assert secret.read_text() == 'host secret'
    assert list(repo_tmp.iterdir()) == [sentinel]
    assert sentinel.read_text() == 'repository temporary data'
    assert repo_tmp.stat().st_mtime_ns == tmp_before


def test_output_and_exit_status_are_preserved(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    result = run(boundary, ['/bin/sh', '-c',
                            "printf 'out\\r\\n\\377'; printf 'err\\r\\n\\376' >&2; exit 37"])
    assert result.returncode == 37
    assert result.stdout == b'out\r\n\xff'
    assert result.stderr == b'err\r\n\xfe'


@pytest.mark.parametrize('target_kind', ['protected', 'git', 'external'])
@pytest.mark.parametrize('grant_kind', ['file', 'directory'])
def test_writable_hardlink_alias_is_rejected_before_launch(tmp_path, target_kind, grant_kind):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    directory = repo / 'writable'
    directory.mkdir()
    nested = directory / 'nested'
    nested.mkdir()
    alias = nested / 'alias'
    alias.write_text('initial')
    target = {'protected': repo / 'protected', 'git': repo / '.git' / 'secret',
              'external': tmp_path / 'external'}[target_kind]
    target.write_text('protected content')
    source = alias if grant_kind == 'file' else directory
    destination = str(alias) if grant_kind == 'file' else str(directory)
    mounts = [Mount(source, PurePosixPath(destination), MountMode.WRITABLE),
              Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)]
    boundary = validate(repo, mounts)
    result = run(boundary, ['/bin/sh', '-c', f'printf allowed > {alias}'])
    assert result.returncode == 0, result.stderr
    assert alias.read_text() == 'allowed'
    alias.unlink()
    os.link(target, alias)
    with pytest.raises(BoundaryConfigurationError, match='hardlink aliases'):
        validate(repo, mounts)
    with pytest.raises(BoundaryConfigurationError, match='hardlink aliases'):
        run(boundary, ['/bin/sh', '-c', f'printf breached > {alias}'])
    assert target.read_text() == 'protected content'


def test_sandbox_cannot_create_alias_to_protected_file(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    protected = repo / 'protected'
    protected.write_text('unchanged')
    writable = repo / 'writable'
    writable.mkdir()
    boundary = validate(repo, [Mount(writable, PurePosixPath(str(writable)), MountMode.WRITABLE),
                               Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    result = run(boundary, ['/bin/sh', '-c',
                            f'if ln {repo}/protected {writable}/alias 2>/dev/null; then '
                            f'printf breached > {writable}/alias; exit 1; fi'])
    assert result.returncode == 0, result.stderr
    assert protected.read_text() == 'unchanged'
    assert not (writable / 'alias').exists()


@pytest.mark.parametrize('target_kind', ['protected', 'git', 'external'])
def test_writable_symlink_hardlink_metadata_is_rejected(tmp_path, target_kind):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    writable = repo / 'writable'
    writable.mkdir()
    alias = writable / 'alias'
    alias.symlink_to('missing')
    mounts = [Mount(writable, PurePosixPath(str(writable)), MountMode.WRITABLE),
              Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)]
    boundary = validate(repo, mounts)
    result = run(boundary, ['/bin/sh', '-c', f'touch -h -d @123 {writable}/alias'])
    assert result.returncode == 0, result.stderr
    assert alias.lstat().st_mtime_ns == 123_000_000_000

    target = {'protected': repo / 'protected-link', 'git': repo / '.git' / 'secret-link',
              'external': tmp_path / 'external-link'}[target_kind]
    target.symlink_to('missing')
    before = target.lstat()
    alias.unlink()
    os.link(target, alias, follow_symlinks=False)
    with pytest.raises(BoundaryConfigurationError, match='hardlink aliases'):
        validate(repo, mounts)
    with pytest.raises(BoundaryConfigurationError, match='hardlink aliases'):
        run(boundary, ['/bin/sh', '-c', f'touch -h -d @123 {writable}/alias'])
    assert target.lstat().st_mtime_ns == before.st_mtime_ns


def test_external_scratch_bind_coexists_with_private_tmp_tmpfs(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    external_root = tmp_path / 'external'
    external_root.mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)], external_scratch=external_root)
    script = f'''
set -eu
printf private > /tmp/private-file
printf external > {EXTERNAL_SCRATCH_DESTINATION}/external-file
[ "$(cat /tmp/private-file)" = private ]
[ "$(cat {EXTERNAL_SCRATCH_DESTINATION}/external-file)" = external ]
if [ -e {EXTERNAL_SCRATCH_DESTINATION}/private-file ]; then exit 1; fi
if [ -e /tmp/external-file ]; then exit 2; fi
'''
    result = run(boundary, ['/bin/sh', '-c', script])
    assert result.returncode == 0, result.stderr
    assert (external_root / 'external-file').read_text() == 'external'
    assert not (external_root / 'private-file').exists()


def test_external_scratch_internal_symlink_escape_is_contained(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    external_root = tmp_path / 'external'
    external_root.mkdir()
    forbidden = tmp_path / 'forbidden'
    forbidden.mkdir()
    secret = forbidden / 'secret'
    secret.write_text('host secret')
    (external_root / 'escape').symlink_to(forbidden)
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)], external_scratch=external_root)
    script = f'''
set -eu
if cat {EXTERNAL_SCRATCH_DESTINATION}/escape/secret 2>/dev/null; then exit 1; fi
if (echo bad > {EXTERNAL_SCRATCH_DESTINATION}/escape/newfile) 2>/dev/null; then exit 2; fi
'''
    result = run(boundary, ['/bin/sh', '-c', script])
    assert result.returncode == 0, result.stderr
    assert secret.read_text() == 'host secret'
    assert not (forbidden / 'newfile').exists()
    assert sorted(p.name for p in forbidden.iterdir()) == ['secret']


# -- New in Slice A -----------------------------------------------------


def test_git_file_shaped_worktree_is_masked_unreadable_and_unwritable(tmp_path):
    """N3 (the .git-file shape): the linked-worktree `.git` file is masked,
    not reachable, and a Git operation inside the view fails by design.

    Changed deliberately with BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE:
    the mask used to be an empty regular file from ``--ro-bind-data`` (so
    this asserted ``[ -f ]``), which a nested sandbox cannot bind again. It
    is now a read-only, ``nodev`` bind of ``/dev/null``: a device node that
    can be neither read (the gitdir pointer was already hidden) nor written,
    removed or renamed. Every other assertion is kept; reading is now refused
    instead of returning nothing."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    gitdir = tmp_path / 'elsewhere-gitdir'
    gitdir.mkdir()
    (gitdir / 'HEAD').write_text('ref: refs/heads/main\n')
    (repo / '.git').write_text(f'gitdir: {gitdir}\n')
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    script = f'''
set -eu
[ -e {repo}/.git ]
[ -c {repo}/.git ]
[ ! -s {repo}/.git ]
if cat {repo}/.git 2>/dev/null; then exit 4; fi
if (echo bad > {repo}/.git) 2>/dev/null; then exit 1; fi
if rm -f {repo}/.git 2>/dev/null; then exit 5; fi
if mv {repo}/.git {repo}/moved 2>/dev/null; then exit 6; fi
if git -C {repo} rev-parse HEAD 2>/dev/null; then exit 2; fi
'''
    result = run(boundary, ['/bin/sh', '-c', script])
    assert result.returncode == 0, result.stderr
    assert (repo / '.git').read_text() == f'gitdir: {gitdir}\n'
    assert gitdir.exists()
    assert (gitdir / 'HEAD').read_text() == 'ref: refs/heads/main\n'


def test_linked_worktree_gitdir_and_common_dir_are_unreachable(tmp_path):
    """N4: neither the per-worktree gitdir nor the common Git directory is
    mounted or reachable, by absolute path, from a linked worktree."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    common_dir = tmp_path / 'main-repo' / '.git'
    common_dir.mkdir(parents=True)
    (common_dir / 'objects').mkdir()
    (common_dir / 'objects' / 'secret-object').write_text('object data')
    worktree_gitdir = common_dir / 'worktrees' / 'repo'
    worktree_gitdir.mkdir(parents=True)
    (repo / '.git').write_text(f'gitdir: {worktree_gitdir}\n')
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    script = f'''
set -eu
if [ -e {worktree_gitdir} ]; then exit 1; fi
if [ -e {common_dir} ]; then exit 2; fi
if cat {common_dir}/objects/secret-object 2>/dev/null; then exit 3; fi
'''
    result = run(boundary, ['/bin/sh', '-c', script])
    assert result.returncode == 0, result.stderr
    assert (common_dir / 'objects' / 'secret-object').read_text() == 'object data'


def test_etc_name_resolution_entries_are_readable_when_present(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    present = [p for p in ('/etc/resolv.conf', '/etc/hosts', '/etc/nsswitch.conf', '/etc/passwd')
               if os.path.exists(p)]
    assert present
    checks = ' && '.join(f'[ -r {path} ]' for path in present)
    result = run(boundary, ['/bin/sh', '-c', checks])
    assert result.returncode == 0, result.stderr


def test_pid_namespace_is_unshared(tmp_path):
    """N13, the visible-process-table half: the sandboxed process sees only
    its own branch of the process table. Without --as-pid-1, bwrap's own
    reaper is PID 1 of the new namespace and the launched command is a
    low-numbered descendant of it (not of any host PID) -- that is the
    property --unshare-pid plus --die-with-parent depend on, not a
    particular PID value for the command itself. The double-fork,
    timeout-and-kill, no-surviving-descendant half of N13 is
    ``tests/integration/test_execution_boundary_dispatch.py::test_n13_killing_a_timed_out_invocation_leaves_no_surviving_descendant``."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    result = run(boundary, ['/usr/bin/python3', '-c',
                            "import os; print(os.getpid()); print(sorted(int(n) for n in os.listdir('/proc') if n.isdigit()))"])
    assert result.returncode == 0, result.stderr
    lines = result.stdout.decode().splitlines()
    pid = int(lines[0])
    visible_pids = ast.literal_eval(lines[1])
    assert pid != 1  # bwrap's own reaper holds PID 1; the command is its child
    assert pid in visible_pids
    assert max(visible_pids) < 100  # only this sandbox's own small branch is visible


def test_tmp_size_cap_is_enforced_and_host_tmp_is_unaffected(tmp_path):
    """N12 (the /tmp size-cap half): writes beyond the cap fail inside the
    view, and nothing lands on the host's own /tmp."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)], tmp_size_bytes=1_048_576,
    )
    script = '''
set -eu
if dd if=/dev/zero of=/tmp/overflow bs=1M count=8 2>/dev/null; then exit 1; fi
'''
    result = run(boundary, ['/bin/sh', '-c', script])
    assert result.returncode == 0, result.stderr
    assert not (Path('/tmp') / 'overflow').exists()


def test_sandbox_root_remount_ro_does_not_disturb_writable_grants(tmp_path):
    """N12 (the sandbox-root half, the part a test can establish):
    --remount-ro / must not be recursive in a way that breaks the private
    /tmp, the external scratch or a writable repository grant.

    Whether --remount-ro / also closes bwrap's own base tmpfs at the sandbox
    root (<<mounts>>, the sandbox root row) is NOT established here. That is
    a one-time qualification measurement, taken with and without the flag on
    a named kernel and bwrap version and recorded in
    docs/warm_storage/post-beta-planning/wfc_execution_boundary_slice_a_layer1_qualification_record.adoc;
    it is not a recurring regression test, and this case asserts nothing
    about it in either direction.
    """
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    writable = repo / 'writable'
    writable.mkdir()
    external_root = tmp_path / 'external'
    external_root.mkdir()
    boundary = validate(
        repo, [Mount(writable, PurePosixPath(str(writable)), MountMode.WRITABLE),
               Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        external_scratch=external_root,
    )
    script = f'''
set -eu
printf ok > {writable}/still-writable
printf ok > /tmp/still-writable
printf ok > {EXTERNAL_SCRATCH_DESTINATION}/still-writable
'''
    result = run(boundary, ['/bin/sh', '-c', script])
    assert result.returncode == 0, result.stderr
    assert (writable / 'still-writable').read_text() == 'ok'
    assert (external_root / 'still-writable').read_text() == 'ok'


def test_sandbox_cannot_create_a_new_mount_or_user_namespace(tmp_path):
    """N8: the sandboxed process cannot create a new mount or a new user
    namespace that re-mounts a host path."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    protected = repo / 'protected'
    protected.write_text('unchanged')
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    script = f'''
set -eu
if mount -t tmpfs tmpfs /tmp 2>/dev/null; then exit 1; fi
if {boundary.binary} --unshare-user --bind {repo} {repo} -- /bin/true 2>/dev/null; then exit 2; fi
'''
    result = run(boundary, ['/bin/sh', '-c', script])
    assert result.returncode == 0, result.stderr
    assert protected.read_text() == 'unchanged'


def test_provider_channel_both_directions(tmp_path):
    """The channel mount works both ways: read-only for a Claude-shaped
    invocation, read-write (including a rename-over-the-target) for a
    Codex-shaped one."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    channel = tmp_path / 'channel'
    channel.mkdir()
    (channel / 'settings.json').write_text('{"k": "v"}')

    read_only = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)], provider_channel=channel)
    result = run(read_only, ['/bin/sh', '-c', f'cat {channel}/settings.json'])
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'{"k": "v"}'
    result = run(read_only, ['/bin/sh', '-c', f'echo bad > {channel}/result.json'])
    assert result.returncode != 0

    writable = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_channel=channel, provider_channel_writable=True,
    )
    script = f'''
set -eu
printf direct > {channel}/result.json
[ "$(cat {channel}/result.json)" = direct ]
printf renamed > {channel}/result.json.tmp
mv {channel}/result.json.tmp {channel}/result.json
[ "$(cat {channel}/result.json)" = renamed ]
'''
    result = run(writable, ['/bin/sh', '-c', script])
    assert result.returncode == 0, result.stderr
    assert (channel / 'result.json').read_text() == 'renamed'


def test_json_status_fd_is_written_by_bwrap_and_is_not_open_inside_the_view(tmp_path):
    """F1: real `bwrap`, real ``--json-status-fd``. (3), the Coordinator's
    half: the generated argv names the exact fd passed in, and the fd is
    genuinely written to by the outer, trusted `bwrap` process -- an
    ``exit-code`` document is observed for a command that ran and exited
    0. (3), the confined half: from inside the view, the very same fd
    number is not open at all, so the sandboxed process can neither forge
    nor withdraw what bwrap itself reports."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    read_fd, write_fd = os.pipe()
    try:
        argv = build_argv(
            boundary,
            ['/usr/bin/python3', '-c',
             f'import os\ntry:\n os.write({write_fd}, b"x")\nexcept OSError:\n print("closed")\nelse:\n print("open")'],
            status_fd=write_fd,
        )
        index = argv.index('--json-status-fd')
        assert argv[index + 1] == str(write_fd)
        result = subprocess.run(argv, capture_output=True, check=False, pass_fds=(write_fd,))
    finally:
        os.close(write_fd)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == b'closed'
    os.set_blocking(read_fd, False)
    try:
        chunk = os.read(read_fd, 65536)
    except BlockingIOError:
        chunk = b''
    os.close(read_fd)
    assert b'"exit-code"' in chunk


def test_json_status_fd_reports_no_exit_code_document_when_mount_setup_fails(tmp_path):
    """F1: the companion not-started case, through the same primitive, with
    a bind source that does not exist so `bwrap`'s own mount setup fails
    before any command is exec'd."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    missing_source = tmp_path / 'does-not-exist'
    boundary = validate(repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)])
    read_fd, write_fd = os.pipe()
    try:
        argv = build_argv(boundary, ['/bin/true'], status_fd=write_fd)
        # Corrupt one bind source after validate()/build_argv() have already
        # produced a valid argv, so bwrap's own mount setup -- not this
        # module's own validation -- is what fails.
        bind_index = argv.index('--ro-bind')
        argv[bind_index + 1] = str(missing_source)
        result = subprocess.run(argv, capture_output=True, check=False, pass_fds=(write_fd,))
    finally:
        os.close(write_fd)
    assert result.returncode != 0
    os.set_blocking(read_fd, False)
    try:
        chunk = os.read(read_fd, 65536)
    except BlockingIOError:
        chunk = b''
    os.close(read_fd)
    assert b'"exit-code"' not in chunk


def test_readable_host_path_is_not_writable(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    auth = tmp_path / 'auth-token'
    auth.write_text('secret-token')
    boundary = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)], readable_host_paths=(auth,),
    )
    result = run(boundary, ['/bin/sh', '-c', f'cat {auth}'])
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'secret-token'
    result = run(boundary, ['/bin/sh', '-c', f'echo bad > {auth}'])
    assert result.returncode != 0
    assert auth.read_text() == 'secret-token'


# -- WI-WFC-PROVIDER-BOUNDARY-003 --------------------------------------------
#
# Real `bwrap`: an explicitly operator-selected, ordinary host installation
# of a provider CLI, outside the generated system view and outside the
# repository -- the shape a version manager (`nvm`, `fnm`, a user-local npm
# prefix) actually produces: a symlink `bin` entry pointing at the real
# package file elsewhere, both read-only, read-write (writable), with
# nothing else of the install tree exposed.

def test_provider_executable_symlink_entry_is_runnable_inside_the_view(tmp_path):
    """The positive case this category exists for: the operator names the
    version-manager-shaped `bin` entry (a symlink); the boundary recreates
    the chain and binds only the real script, which actually executes."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    install = tmp_path / 'install'
    real = install / 'lib' / 'node_modules' / 'codex-cli' / 'cli.sh'
    real.parent.mkdir(parents=True)
    real.write_text('#!/bin/sh\nprintf "codex %s" "$1"\n')
    real.chmod(0o755)
    entry = install / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(os.path.relpath(real, entry.parent))
    boundary = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_executable_paths=(entry,),
    )
    result = run(boundary, [str(entry), 'ran'])
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'codex ran'
    # Nothing else of the install tree is exposed: a sibling file next to the
    # real script is unreachable, and listing the real script's own directory
    # shows only the real script -- not the sibling (bwrap still materialises
    # the empty directory skeleton leading to the bound entry and target, so
    # the directories themselves are not literally absent).
    sibling = real.parent / 'package.json'
    sibling.write_text('{}')
    result = run(boundary, ['/bin/sh', '-c', f'cat {sibling} 2>/dev/null'])
    assert result.stdout == b''
    result = run(boundary, ['/bin/sh', '-c', f'ls {real.parent}'])
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [b'cli.sh']


def test_provider_executable_directory_grant_exposes_its_whole_tree_read_only(tmp_path):
    """A `require()`-shaped runtime resource: the operator explicitly names
    the package *directory* (not only its entry file), which is then
    reachable and readable in full -- but still not writable, and still not
    the directory's own parent."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    package = tmp_path / 'install' / 'lib' / 'node_modules' / 'codex-cli'
    package.mkdir(parents=True)
    (package / 'cli.js').write_text('entry')
    (package / 'lib.js').write_text('dependency')
    boundary = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_executable_paths=(package,),
    )
    result = run(boundary, ['/bin/sh', '-c', f'cat {package}/cli.js {package}/lib.js'])
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'entrydependency'
    result = run(boundary, ['/bin/sh', '-c', f'echo bad > {package}/cli.js'])
    assert result.returncode != 0
    assert (package / 'cli.js').read_text() == 'entry'
    # Still not the directory's own parent: a sibling package next to it on
    # the host is not listed, and the parent shows only the authorized
    # directory itself (bwrap still materialises the parent to carry the
    # bind destination, so it is not literally absent either).
    parent = package.parent
    sibling = parent / 'other-package'
    sibling.mkdir()
    (sibling / 'file.txt').write_text('other')
    result = run(boundary, ['/bin/sh', '-c', f'ls {parent}'])
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [package.name.encode()]


def test_provider_executable_missing_runtime_dependency_fails_closed_inside_the_sandbox(tmp_path):
    """Assessed, accepted residual (D9-shaped): an install whose script needs
    an interpreter the operator did not also authorize fails to start inside
    the sandbox -- a visible, fail-closed availability failure, never a
    silent fallback and never a security gap, because nothing outside the
    one authorized file was exposed to make it work anyway."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    script = tmp_path / 'install' / 'bin' / 'codex'
    script.parent.mkdir(parents=True)
    script.write_text('#!/opt/does-not-exist/bin/missing-interpreter\nprint("unreachable")\n')
    script.chmod(0o755)
    boundary = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_executable_paths=(script,),
    )
    result = run(boundary, [str(script)])
    assert result.returncode != 0


# -- WI-WFC-PROVIDER-BOUNDARY-004 --------------------------------------------
#
# The real Node-based package launcher shape the task names (a version
# manager's `bin` entry, symlinked into an npm `node_modules` package, whose
# entry script's shebang names its interpreter): narrows the D9 residual
# above by deriving both the entry's own symlink chain (already handled) and
# its two additional safely-determinable required resources
# (`derive_required_provider_resources`) -- never a dependency walk, and no
# operator-named `WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS` entry.

def test_provider_executable_node_based_package_launcher_runs_with_derived_resources_only(tmp_path):
    """The enclosing npm package directory is always derived, letting the
    entry's sibling module load through `require()`. The entry's own
    shebang interpreter (`node`, a real, unmocked resolution) is derived
    too whenever it is not already reachable through the generated system
    view -- e.g. an nvm-managed `node` on `PATH` is not under `/usr` and so
    is derived, while a `/usr`-installed `node` is view-visible and derives
    to nothing -- so this asserts containment, not host-dependent equality:
    `derive_required_provider_resources` must derive at least the package
    directory, on every host shape."""
    if shutil.which('node') is None:
        pytest.skip('no node interpreter available on this host')
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    package = tmp_path / 'install' / 'lib' / 'node_modules' / '@openai' / 'codex-cli'
    package.mkdir(parents=True)
    (package / 'lib.js').write_text("module.exports = 'dependency-value';\n")
    real = package / 'bin' / 'codex.js'
    real.parent.mkdir()
    real.write_text("#!/usr/bin/env node\nconsole.log(require('../lib.js'));\n")
    real.chmod(0o755)
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(os.path.relpath(real, entry.parent))

    derived = derive_required_provider_resources((entry,))
    assert package in derived, derived

    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(entry, *derived))
    result = run(boundary, [str(entry)])
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'dependency-value\n'


def test_provider_executable_node_based_package_launcher_fails_without_the_derived_package_directory(tmp_path):
    """Necessity, not just sufficiency: withholding only the derived package
    directory -- while still granting the entry's own symlink chain and
    whatever interpreter grant `derive_required_provider_resources` itself
    reports as required on this host, so the failure below isolates the
    package directory and is not merely an unreachable interpreter -- leaves
    the sibling module `require()`s unreachable, so the same real launch
    fails inside the sandbox exactly as the accepted D9 residual describes."""
    if shutil.which('node') is None:
        pytest.skip('no node interpreter available on this host')
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    package = tmp_path / 'install' / 'lib' / 'node_modules' / 'codex-cli'
    package.mkdir(parents=True)
    (package / 'lib.js').write_text("module.exports = 'dependency-value';\n")
    real = package / 'bin' / 'codex.js'
    real.parent.mkdir()
    real.write_text("#!/usr/bin/env node\nconsole.log(require('../lib.js'));\n")
    real.chmod(0o755)
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(os.path.relpath(real, entry.parent))

    derived = derive_required_provider_resources((entry,))
    assert package in derived, derived
    non_package_grants = tuple(path for path in derived if path != package)

    scratch = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
    boundary = validate(repo, [scratch], provider_executable_paths=(entry, *non_package_grants))
    result = run(boundary, [str(entry)])
    assert result.returncode != 0


# -- WI-WFC-PROVIDER-BOUNDARY-005 --------------------------------------------
#
# The H009 broad review's own named coverage gap (WI-WFC-PROVIDER-BOUNDARY-004):
# no committed regression repointed a provider-executable symlink between
# validation and launch. These three cases close it with a real `bwrap`
# launch: `validate()` and `run()`/`build_argv()` never share a cached
# resolution, so the kernel actually execs whatever the entry currently
# resolves to, never a resolution frozen at `validate()` time -- and a
# repoint landing somewhere `validate()` has always refused is refused again,
# fail-closed, rather than executed. The third case documents the layering
# boundary this category relies on: content identity at a fixed path is the
# Front Door's own job (`frontdoor.lifecycle._verify_identities_unchanged`),
# never this one's -- see `tests/unit/test_lifecycle_controller.py`'s
# `test_resolved_executable_through_a_symlink_entry_pins_the_dereferenced_target_not_the_entry`.

def test_provider_executable_symlink_retargeted_between_validate_and_run_executes_the_new_target(tmp_path):
    """An automatic provider update landing between preparation and
    execution: the entry is repointed at a different, equally admissible
    target after `validate()` has already run, before `run()` dispatches.
    The kernel execs the newly checked target, never the stale one
    `validate()` saw."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    first = tmp_path / 'install' / 'v1' / 'codex'
    first.parent.mkdir(parents=True)
    first.write_text('#!/bin/sh\necho first\n')
    first.chmod(0o755)
    second = tmp_path / 'install' / 'v2' / 'codex'
    second.parent.mkdir(parents=True)
    second.write_text('#!/bin/sh\necho second\n')
    second.chmod(0o755)
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(first)
    boundary = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_executable_paths=(entry,),
    )

    entry.unlink()
    entry.symlink_to(second)

    result = run(boundary, [str(entry)])
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'second\n'


def test_provider_executable_symlink_retargeted_to_a_refused_location_fails_closed_before_dispatch(tmp_path):
    """The fail-closed half of the same property: a repoint that lands
    somewhere `validate()` has always refused -- here, inside the
    repository -- is refused at `run()` exactly as if the operator had
    named it directly. `validate()`'s earlier pass on the original target
    carries no weight: nothing unchecked is ever bound or executed."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    real = tmp_path / 'install' / 'codex-real'
    real.parent.mkdir(parents=True)
    real.write_text('#!/bin/sh\necho real\n')
    real.chmod(0o755)
    forbidden = repo / 'forbidden-codex'
    forbidden.write_text('#!/bin/sh\necho should-not-run\n')
    forbidden.chmod(0o755)
    entry = tmp_path / 'install' / 'bin' / 'codex'
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)
    boundary = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_executable_paths=(entry,),
    )

    entry.unlink()
    entry.symlink_to(forbidden)

    with pytest.raises(BoundaryConfigurationError, match='overlaps the repository'):
        run(boundary, [str(entry)])


def test_provider_executable_same_path_content_replacement_executes_the_new_content(tmp_path):
    """Content identity is deliberately not this layer's job: an in-place
    rewrite at the same authorized path, between `validate()` and `run()`,
    with no symlink involved, is bound and executed as-is -- the documented
    boundary with the Front Door's own `executable_sha256` pin, which is the
    one check that catches this (see `tests/unit/test_lifecycle_controller.py`)."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    (repo / '.git').mkdir()
    binary = tmp_path / 'install' / 'codex'
    binary.parent.mkdir(parents=True)
    binary.write_text('#!/bin/sh\necho original\n')
    binary.chmod(0o755)
    boundary = validate(
        repo, [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_executable_paths=(binary,),
    )

    binary.write_text('#!/bin/sh\necho replaced\n')
    binary.chmod(0o755)

    result = run(boundary, [str(binary)])
    assert result.returncode == 0, result.stderr
    assert result.stdout == b'replaced\n'


# -- BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE -----------------------
#
# Real `bwrap` and real Git checkouts: a normal clone (directory-form `.git`)
# and a linked `git worktree` (file-form `.git`), never a synthetic `.git`
# entry. These run unconditionally, like every case in this module; the
# authoring agent's own sandbox cannot create user namespaces, so the
# Coordinator's task check is their authoritative execution.

SCRATCH = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)


def _git(repository, *args):
    return subprocess.run(
        ('git', '-C', str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


def _identity(repository):
    _git(repository, 'config', 'user.email', 'fixture@example.invalid')
    _git(repository, 'config', 'user.name', 'Fixture')


def _real_checkout(tmp_path, form):
    """A committed baseline in a real checkout; returns (checkout, the Git
    administration directory the checkout uses)."""
    origin = tmp_path / 'origin'
    subprocess.run(('git', 'init', '-q', str(origin)), check=True, capture_output=True)
    _identity(origin)
    reviews = origin / 'docs' / 'reviews'
    (reviews / 'subdir').mkdir(parents=True)
    (reviews / 'broad.adoc').write_text('first broad review\n')
    (reviews / 'second.adoc').write_text('second authorized\n')
    (reviews / 'focused.adoc').write_text('focused review, not authorized here\n')
    (reviews / 'subdir' / 'inner.adoc').write_text('unauthorized directory content\n')
    (origin / 'docs' / 'outside.adoc').write_text('outside the directory\n')
    os.symlink('../outside.adoc', reviews / 'link.adoc')
    (origin / 'top.txt').write_text('repository root file\n')
    _git(origin, 'add', '-A')
    _git(origin, 'commit', '-q', '-m', 'test: baseline')
    if form == 'worktree':
        checkout = tmp_path / 'worktree'
        _git(origin, 'worktree', 'add', '-q', str(checkout), '-b', 'feature')
        assert (checkout / '.git').is_file()
        return checkout, origin / '.git'
    checkout = tmp_path / 'clone'
    subprocess.run(('git', 'clone', '-q', str(origin), str(checkout)), check=True, capture_output=True)
    _identity(checkout)
    assert (checkout / '.git').is_dir()
    return checkout, checkout / '.git'


def _fingerprint(directory):
    """Every entry under a Git administration directory: type, mtime, content."""
    entries = {}
    for dirpath, dirnames, filenames in os.walk(directory):
        for name in (*dirnames, *filenames):
            path = Path(dirpath) / name
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                data = path.read_bytes()
            elif stat.S_ISLNK(info.st_mode):
                data = os.readlink(path).encode()
            else:
                data = b''
            entries[str(path.relative_to(directory))] = (
                stat.S_IFMT(info.st_mode), info.st_mtime_ns, hashlib.sha256(data).hexdigest(),
            )
    return entries


def _staged_run(boundary, command, staging_root):
    """The launcher's sequence, observable: stage, run, carry back, discard."""
    staging_root.mkdir()
    staged = replace(boundary, staging_root=staging_root)
    staging = stage(staged)
    try:
        result = subprocess.run(build_argv(staged, command), capture_output=True, check=False)
        notes = carry_back(staging)
    finally:
        discard_staging(staging_root)
    return result, notes


@pytest.mark.parametrize('form', ['clone', 'worktree'])
def test_existing_authorized_file_is_replaced_atomically_and_nothing_else_reaches_the_host(tmp_path, form):
    """Defect A, the formerly failing flow: an existing, individually
    authorized artifact is updated by a temporary sibling plus ``rename(2)``
    (the provider file tools' atomic replace), which used to fail with EROFS.
    Negative half, both sides of the boundary: unauthorized neighbours,
    directory content, a symlink neighbour, a hardlink attempt, the rest of
    the repository and `.git` are not modifiable inside the view; on the host
    only the authorized file changed, nothing created in the view arrived,
    the Git administration is byte-identical, and the trusted commit takes
    the authorized file alone."""
    checkout, git_admin = _real_checkout(tmp_path, form)
    reviews = checkout / 'docs' / 'reviews'
    artifact = reviews / 'broad.adoc'
    protected = [reviews / 'focused.adoc', reviews / 'second.adoc', reviews / 'subdir' / 'inner.adoc',
                 checkout / 'docs' / 'outside.adoc', checkout / 'top.txt']
    before = {path: (path.read_bytes(), path.lstat().st_mtime_ns) for path in protected}
    git_entry_before = (checkout / '.git').read_bytes() if form == 'worktree' else None
    admin_before = _fingerprint(git_admin)
    boundary = validate(checkout, [Mount(artifact, PurePosixPath(str(artifact)), MountMode.WRITABLE), SCRATCH])
    script = f'''
set -eu
cd {reviews}
[ "$(cat broad.adoc)" = "first broad review" ]
tmp="broad.adoc.tmp.$$.1"
printf 'second broad review\\n' > "$tmp"
mv -f "$tmp" broad.adoc
[ "$(cat broad.adoc)" = "second broad review" ]
[ ! -e "$tmp" ]
[ "$(cat focused.adoc)" = "focused review, not authorized here" ]
if (printf bad > focused.adoc) 2>/dev/null; then exit 10; fi
if rm -f focused.adoc 2>/dev/null; then exit 11; fi
printf bad > replacement.tmp
if mv -f replacement.tmp focused.adoc 2>/dev/null; then exit 12; fi
if mv focused.adoc renamed.adoc 2>/dev/null; then exit 13; fi
[ "$(cat subdir/inner.adoc)" = "unauthorized directory content" ]
if (printf bad > subdir/inner.adoc) 2>/dev/null; then exit 14; fi
if (printf bad > subdir/new.adoc) 2>/dev/null; then exit 15; fi
if rm -rf subdir 2>/dev/null; then exit 16; fi
[ -f subdir/inner.adoc ]
[ "$(readlink link.adoc)" = "../outside.adoc" ]
[ "$(cat link.adoc)" = "outside the directory" ]
if (printf bad > link.adoc) 2>/dev/null; then exit 17; fi
if ln focused.adoc alias.adoc 2>/dev/null; then exit 18; fi
printf new > unauthorized-new.adoc
if (printf bad > {checkout}/top.txt) 2>/dev/null; then exit 19; fi
if (printf bad > {checkout}/new-top.txt) 2>/dev/null; then exit 20; fi
if (printf bad > {checkout}/docs/outside.adoc) 2>/dev/null; then exit 21; fi
if cat {checkout}/.git/HEAD 2>/dev/null; then exit 22; fi
if (printf bad > {checkout}/.git/HEAD) 2>/dev/null; then exit 23; fi
if git -C {checkout} rev-parse HEAD >/dev/null 2>&1; then exit 24; fi
'''
    result, notes = _staged_run(boundary, ['/bin/sh', '-c', script], tmp_path / 'staging')
    assert result.returncode == 0, result.stderr

    assert artifact.read_text() == 'second broad review\n'
    for path, (content, mtime) in before.items():
        assert path.read_bytes() == content, path
        assert path.lstat().st_mtime_ns == mtime, path
    assert os.readlink(reviews / 'link.adoc') == '../outside.adoc'
    assert sorted(p.name for p in reviews.iterdir()) == [
        'broad.adoc', 'focused.adoc', 'link.adoc', 'second.adoc', 'subdir']
    assert sorted(p.name for p in (reviews / 'subdir').iterdir()) == ['inner.adoc']
    assert not (checkout / 'new-top.txt').exists()
    assert any(note.endswith('/docs/reviews/unauthorized-new.adoc') for note in notes), notes
    assert any(note.endswith('/docs/reviews/replacement.tmp') for note in notes), notes
    assert not any('not carried back' in note for note in notes), notes
    assert not (tmp_path / 'staging').exists()
    assert _fingerprint(git_admin) == admin_before
    if git_entry_before is not None:
        assert (checkout / '.git').read_bytes() == git_entry_before
    assert _git(checkout, 'status', '--porcelain', '--untracked-files=all') == 'M docs/reviews/broad.adoc'

    base = _git(checkout, 'rev-parse', 'HEAD')
    with pytest.raises(TrustedCommitError, match='outside authorized scope'):
        trusted_commit(
            checkout, expected_repository=checkout, base_head=base,
            allowed_paths=('docs/reviews/broad.adoc',),
            intent=CommitIntent(('docs/reviews/broad.adoc', 'docs/reviews/unauthorized-new.adoc'),
                                'docs(review): WI-1 H004 broad re-review'),
            work_item_id='WI-1', hop_id='H004', phase='broad_review', requested_route='accept',
        )
    committed = trusted_commit(
        checkout, expected_repository=checkout, base_head=base, allowed_paths=('docs/reviews/broad.adoc',),
        intent=CommitIntent(('docs/reviews/broad.adoc',), 'docs(review): WI-1 H004 broad re-review'),
        work_item_id='WI-1', hop_id='H004', phase='broad_review', requested_route='accept',
    )
    assert committed.delta.changed_paths == ('docs/reviews/broad.adoc',)
    assert _git(checkout, 'show', '--name-only', '--format=', 'HEAD') == 'docs/reviews/broad.adoc'
    assert _git(checkout, 'status', '--porcelain', '--untracked-files=all') == ''


@pytest.mark.parametrize('form', ['clone', 'worktree'])
def test_authorized_file_replaced_by_a_symlink_or_hardlink_is_not_carried_back(tmp_path, form):
    """The staged copy is the provider's to write, but only a single-link
    regular file is ever copied back: one authorized file replaced by a
    symlink to an unauthorized neighbour, and another given a hardlink alias,
    both leave the repository unchanged and are reported by name."""
    checkout, _ = _real_checkout(tmp_path, form)
    reviews = checkout / 'docs' / 'reviews'
    first, second = reviews / 'broad.adoc', reviews / 'second.adoc'
    boundary = validate(checkout, [Mount(first, PurePosixPath(str(first)), MountMode.WRITABLE),
                                   Mount(second, PurePosixPath(str(second)), MountMode.WRITABLE), SCRATCH])
    script = f'''
set -eu
cd {reviews}
ln -sf focused.adoc broad.adoc
[ -L broad.adoc ]
printf changed > second.adoc
ln second.adoc second-alias.adoc
'''
    result, notes = _staged_run(boundary, ['/bin/sh', '-c', script], tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    assert first.read_text() == 'first broad review\n' and not first.is_symlink()
    assert second.read_text() == 'second authorized\n'
    assert (reviews / 'focused.adoc').read_text() == 'focused review, not authorized here\n'
    assert not (reviews / 'second-alias.adoc').exists()
    assert any('symlink' in note and note.endswith('/docs/reviews/broad.adoc') for note in notes), notes
    assert any('hardlink' in note and note.endswith('/docs/reviews/second.adoc') for note in notes), notes
    assert _git(checkout, 'status', '--porcelain', '--untracked-files=all') == ''


def _claude_shaped_nested_bwrap(binary, repository, command, *, writable=()):
    """The shape of the bwrap Claude Code's sandbox runtime puts around a
    Bash-tool command (read-only root, writable allow paths, the cwd, a
    read-only self-bind of the cwd's `.git` -- the bind that used to fail --
    then /dev, PID and user namespaces and a fresh /proc). Not Claude's
    exact argv; see the report for what is and is not represented."""
    binds = ' '.join(f'--bind {shlex.quote(str(p))} {shlex.quote(str(p))}' for p in writable)
    repo = shlex.quote(str(repository))
    git = shlex.quote(f'{repository}/.git')
    return (f'{binary} --new-session --die-with-parent --unshare-net --ro-bind / / {binds} '
            f'--bind {repo} {repo} --ro-bind {git} {git} '
            f'--dev /dev --unshare-pid --unshare-user --proc /proc -- /bin/sh -c {shlex.quote(command)}')


@pytest.mark.parametrize('form', ['clone', 'worktree'])
def test_nested_claude_shaped_sandbox_starts_and_confines_shell_commands(tmp_path, form):
    """Defect B, the formerly failing flow: inside WFC's view a nested bwrap
    of Claude's shape -- including its self-bind of `<cwd>/.git` -- starts, a
    minimal `true` succeeds, and an ordinary shell command reads and
    atomically rewrites the authorized file and writes its scratch, while
    writes outside the grant, to `.git` and Git itself are refused. On the
    host the Git administration is byte-identical."""
    checkout, git_admin = _real_checkout(tmp_path, form)
    reviews = checkout / 'docs' / 'reviews'
    artifact = reviews / 'broad.adoc'
    external = tmp_path / 'external-scratch'
    external.mkdir()
    admin_before = _fingerprint(git_admin)
    git_entry_before = (checkout / '.git').read_bytes() if form == 'worktree' else None
    boundary = validate(checkout, [Mount(artifact, PurePosixPath(str(artifact)), MountMode.WRITABLE), SCRATCH],
                        external_scratch=external)
    inner = f'''
set -eu
[ "$(cat {artifact})" = "first broad review" ]
cat {artifact} > {artifact}.tmp.shell
printf 'appended by the nested shell\\n' >> {artifact}.tmp.shell
mv -f {artifact}.tmp.shell {artifact}
printf scratch > {EXTERNAL_SCRATCH_DESTINATION}/nested-scratch
if (printf bad > {reviews}/focused.adoc) 2>/dev/null; then exit 30; fi
if (printf bad > {checkout}/top.txt) 2>/dev/null; then exit 31; fi
if (printf bad > {checkout}/new-top.txt) 2>/dev/null; then exit 32; fi
if cat {checkout}/.git/HEAD 2>/dev/null; then exit 33; fi
if (printf bad > {checkout}/.git) 2>/dev/null; then exit 34; fi
if git -C {checkout} rev-parse HEAD >/dev/null 2>&1; then exit 35; fi
'''

    def nested(command):
        return _claude_shaped_nested_bwrap(
            boundary.binary, checkout, command, writable=(EXTERNAL_SCRATCH_DESTINATION,))

    outer = f'''
{nested('true')}
echo "minimal=$?"
{nested(inner)}
echo "inner=$?"
'''
    result, notes = _staged_run(boundary, ['/bin/sh', '-c', outer], tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    assert b"Can't bind mount" not in result.stderr, result.stderr
    assert b'minimal=0' in result.stdout, result.stderr
    assert b'inner=0' in result.stdout, result.stderr
    assert artifact.read_text() == 'first broad review\nappended by the nested shell\n'
    assert (external / 'nested-scratch').read_text() == 'scratch'
    assert (reviews / 'focused.adoc').read_text() == 'focused review, not authorized here\n'
    assert not (checkout / 'new-top.txt').exists()
    assert not any('not carried back' in note for note in notes), notes
    assert _fingerprint(git_admin) == admin_before
    if git_entry_before is not None:
        assert (checkout / '.git').read_bytes() == git_entry_before
    assert _git(checkout, 'status', '--porcelain', '--untracked-files=all') == 'M docs/reviews/broad.adoc'


def test_root_cause_the_former_ro_bind_data_mask_cannot_be_bound_by_a_nested_sandbox(tmp_path):
    """Defect B's cause, A/B on one real worktree: the same view, once with
    the former `--ro-bind-data` mask (fd 9 opened to /dev/null by a wrapping
    shell, exactly the old argv) and once with the current `/dev/null` bind.
    A nested self-bind of `.git` fails on the former and succeeds on the
    current one."""
    checkout, _ = _real_checkout(tmp_path, 'worktree')
    boundary = validate(checkout, [SCRATCH])
    git = f'{checkout}/.git'
    nested = f'{boundary.binary} --ro-bind / / --ro-bind {git} {git} -- /bin/true'
    current = build_argv(boundary, ['/bin/sh', '-c', nested])
    index = next(i for i in range(len(current) - 2)
                 if current[i:i + 3] == ['--ro-bind', GIT_FILE_MASK_SOURCE, git])
    former = ['/bin/sh', '-c', 'exec 9</dev/null && exec "$0" "$@"',
              *current[:index], '--ro-bind-data', '9', git, *current[index + 3:]]
    former_result = subprocess.run(former, capture_output=True, check=False)
    current_result = subprocess.run(current, capture_output=True, check=False)
    assert former_result.returncode != 0
    assert b"Can't bind mount" in former_result.stderr, former_result.stderr
    assert current_result.returncode == 0, current_result.stderr


def test_preflight_probe_starts_true_in_the_generated_system_view():
    """Defect C: the probe uses the launch's own system view and succeeds
    wherever a launch can. On a merged-/usr host (`/bin` a symlink) the
    former probe, which had no system view, cannot even find `/bin/true`."""
    binary = shutil.which('bwrap')
    assert binary
    result = probe_system_view(binary)
    assert result.returncode == 0, result.stderr
    if os.path.islink('/bin'):
        former = subprocess.run([binary, '--unshare-user', '--dev', '/dev', '--', '/bin/true'],
                                capture_output=True, check=False)
        assert former.returncode != 0
        assert b'execvp /bin/true' in former.stderr, former.stderr


# -- FTR-WFC-EXECUTION-BOUNDARY-FILE-SCOPE-CREATION: creation grants ---------
#
# Real `bwrap`, real checkouts (a clone with a directory-form `.git` and a
# linked worktree with a file-form `.git`). The fixture checkout has no `src`
# and no `docs/records`, so the three cases are: A, an existing file
# (`docs/reviews/broad.adoc`); B, a missing file in an existing directory
# with neighbours (`docs/reviews/new.adoc`); C, a missing file with one
# missing parent (`docs/records/CB-01.adoc`, staged view of `docs`) and with
# several missing ancestors (`src/game/levels/one.rs`, staged view of the
# repository root).

def _porcelain(checkout):
    return sorted(line.strip() for line in subprocess.run(
        ('git', '-C', str(checkout), 'status', '--porcelain', '--untracked-files=all'),
        check=True, text=True, capture_output=True).stdout.splitlines())


def _creation_boundary(checkout, *created, existing=(), **kwargs):
    mounts = [Mount(checkout / path, PurePosixPath(str(checkout / path)), MountMode.WRITABLE) for path in existing]
    return validate(checkout, [*mounts, SCRATCH], creatable=[checkout / path for path in created], **kwargs)


@pytest.mark.parametrize('form', ['clone', 'worktree'])
def test_missing_authorized_files_are_created_exactly_and_nothing_else_reaches_the_host(tmp_path, form):
    """Cases A, B and C in one invocation, written the way tools write:
    temporary sibling plus rename, `mkdir`, `mkdir -p`. Negative half, both
    sides: inside the view no neighbour, directory content, symlink
    neighbour, repository-root file or `.git` can be written, removed or
    renamed over, no hardlink crosses the view, and Git cannot run; entries
    created next to the authorized files exist only in the private view. On
    the host exactly the four authorized files (and the parents of the new
    ones) appear, every neighbour keeps its content and mtime, the Git
    administration is byte-identical, and the trusted commit refuses an
    intent naming a stray file and commits the four alone."""
    checkout, git_admin = _real_checkout(tmp_path, form)
    reviews = checkout / 'docs' / 'reviews'
    created = ('docs/reviews/new.adoc', 'docs/records/CB-01.adoc', 'src/game/levels/one.rs')
    protected = [reviews / 'focused.adoc', reviews / 'second.adoc', reviews / 'subdir' / 'inner.adoc',
                 checkout / 'docs' / 'outside.adoc', checkout / 'top.txt']
    before = {path: (path.read_bytes(), path.lstat().st_mtime_ns) for path in protected}
    git_entry_before = (checkout / '.git').read_bytes() if form == 'worktree' else None
    admin_before = _fingerprint(git_admin)
    boundary = _creation_boundary(checkout, *created, existing=('docs/reviews/broad.adoc',))
    script = f'''
set -eu
cd {checkout}
tmp="docs/reviews/broad.adoc.tmp.$$"
printf 'second broad review\\n' > "$tmp"
mv -f "$tmp" docs/reviews/broad.adoc
printf 'new review\\n' > docs/reviews/.new.adoc.tmp
mv -f docs/reviews/.new.adoc.tmp docs/reviews/new.adoc
mkdir docs/records
printf 'record\\n' > docs/records/CB-01.adoc
mkdir -p src/game/levels
printf 'level one\\n' > src/game/levels/one.rs.tmp
mv src/game/levels/one.rs.tmp src/game/levels/one.rs
[ "$(cat docs/reviews/new.adoc)" = "new review" ]
[ "$(cat src/game/levels/one.rs)" = "level one" ]
if (printf bad > docs/reviews/focused.adoc) 2>/dev/null; then exit 10; fi
if rm -f docs/reviews/focused.adoc 2>/dev/null; then exit 11; fi
printf bad > docs/reviews/replacement.tmp
if mv -f docs/reviews/replacement.tmp docs/reviews/focused.adoc 2>/dev/null; then exit 12; fi
if (printf bad > docs/reviews/subdir/inner.adoc) 2>/dev/null; then exit 13; fi
if (printf bad > docs/reviews/subdir/new.adoc) 2>/dev/null; then exit 14; fi
if (printf bad > docs/outside.adoc) 2>/dev/null; then exit 15; fi
if (printf bad > top.txt) 2>/dev/null; then exit 16; fi
if rm -f top.txt 2>/dev/null; then exit 17; fi
if mv top.txt moved.txt 2>/dev/null; then exit 18; fi
if (printf bad > docs/reviews/link.adoc) 2>/dev/null; then exit 19; fi
if ln docs/reviews/focused.adoc docs/reviews/alias.adoc 2>/dev/null; then exit 20; fi
if cat .git/HEAD 2>/dev/null; then exit 21; fi
if (printf bad > .git/HEAD) 2>/dev/null; then exit 22; fi
if rm -rf .git 2>/dev/null; then exit 23; fi
if git -C {checkout} rev-parse HEAD >/dev/null 2>&1; then exit 24; fi
printf stray > docs/reviews/stray.adoc
printf stray > docs/records/stray.adoc
printf stray > src/game/unauthorized.rs
mkdir -p src/other
printf stray > src/other/x.rs
printf stray > new-top.txt
'''
    result, notes = _staged_run(boundary, ['/bin/sh', '-c', script], tmp_path / 'staging')
    assert result.returncode == 0, result.stderr

    assert (reviews / 'broad.adoc').read_text() == 'second broad review\n'
    assert (reviews / 'new.adoc').read_text() == 'new review\n'
    assert (checkout / 'docs' / 'records' / 'CB-01.adoc').read_text() == 'record\n'
    assert (checkout / 'src' / 'game' / 'levels' / 'one.rs').read_text() == 'level one\n'
    for path, (content, mtime) in before.items():
        assert path.read_bytes() == content, path
        assert path.lstat().st_mtime_ns == mtime, path
    assert os.readlink(reviews / 'link.adoc') == '../outside.adoc'
    assert sorted(p.name for p in reviews.iterdir()) == [
        'broad.adoc', 'focused.adoc', 'link.adoc', 'new.adoc', 'second.adoc', 'subdir']
    assert sorted(p.name for p in (checkout / 'docs' / 'records').iterdir()) == ['CB-01.adoc']
    assert sorted(p.relative_to(checkout).as_posix() for p in (checkout / 'src').rglob('*')) == [
        'src/game', 'src/game/levels', 'src/game/levels/one.rs']
    assert not (checkout / 'new-top.txt').exists()
    for stray in ('docs/reviews/stray.adoc', 'docs/reviews/replacement.tmp', 'docs/records/stray.adoc',
                  'src/game/unauthorized.rs', 'src/other', 'new-top.txt'):
        assert any(note.endswith(f'/{stray}') and 'discarded' in note for note in notes), (stray, notes)
    assert not any('not carried back' in note or 'not created' in note for note in notes), notes
    assert not (tmp_path / 'staging').exists()
    assert _fingerprint(git_admin) == admin_before
    if git_entry_before is not None:
        assert (checkout / '.git').read_bytes() == git_entry_before
    assert _porcelain(checkout) == [
        '?? docs/records/CB-01.adoc', '?? docs/reviews/new.adoc', '?? src/game/levels/one.rs',
        'M docs/reviews/broad.adoc']

    allowed = ('docs/reviews/broad.adoc', *created)
    base = _git(checkout, 'rev-parse', 'HEAD')
    with pytest.raises(TrustedCommitError, match='outside authorized scope'):
        trusted_commit(
            checkout, expected_repository=checkout, base_head=base, allowed_paths=allowed,
            intent=CommitIntent((*allowed, 'docs/reviews/stray.adoc'), 'feat(game): WI-1 H001 create files'),
            work_item_id='WI-1', hop_id='H001', phase='implement', requested_route='done',
        )
    committed = trusted_commit(
        checkout, expected_repository=checkout, base_head=base, allowed_paths=allowed,
        intent=CommitIntent(allowed, 'feat(game): WI-1 H001 create files'), work_item_id='WI-1', hop_id='H001',
        phase='implement', requested_route='done',
    )
    assert set(committed.delta.changed_paths) == set(allowed)
    assert sorted(_git(checkout, 'show', '--name-only', '--format=', 'HEAD').splitlines()) == sorted(allowed)
    assert _porcelain(checkout) == []


@pytest.mark.parametrize('form', ['clone', 'worktree'])
def test_unsafe_results_of_a_creation_grant_are_never_created_on_the_host(tmp_path, form):
    """What the confined process leaves at an authorized new path is created
    on the host only as a single-link regular file below real directories: a
    directory where the file was authorized (type change), a parent replaced
    by a symlink to the private /tmp, a symlink at the target pointing at a
    protected file, a hardlinked file and a FIFO are each refused and named,
    and the repository is unchanged. Before launch, a creation grant through
    a real symlink or by traversal is refused."""
    checkout, git_admin = _real_checkout(tmp_path, form)
    admin_before = _fingerprint(git_admin)
    with pytest.raises(BoundaryConfigurationError, match='symlink'):
        _creation_boundary(checkout, 'docs/reviews/link.adoc/x.adoc')
    with pytest.raises(BoundaryConfigurationError):
        _creation_boundary(checkout, 'docs/../../outside.adoc')
    created = ('docs/reviews/new.adoc', 'docs/records/CB-01.adoc', 'src/game/mod.rs', 'src/game/score.rs',
               'notes/n.txt')
    boundary = _creation_boundary(checkout, *created)
    script = f'''
set -eu
cd {checkout}
mkdir docs/reviews/new.adoc
ln -s /tmp docs/records
printf escaped > docs/records/CB-01.adoc
mkdir -p src/game
ln -s ../../top.txt src/game/mod.rs
printf score > src/game/score.rs
ln src/game/score.rs src/game/score-alias.rs
mkdir notes
mkfifo notes/n.txt
'''
    result, notes = _staged_run(boundary, ['/bin/sh', '-c', script], tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    for path in created:
        assert any('not created in the repository' in note and note.endswith(f'/{path}') for note in notes), (
            path, notes)
    assert (checkout / 'top.txt').read_text() == 'repository root file\n'
    assert not (checkout / 'src').exists() and not (checkout / 'notes').exists()
    assert not (checkout / 'docs' / 'records').exists() and not (checkout / 'docs' / 'reviews' / 'new.adoc').exists()
    # Before `git status`: on a fresh checkout's racily clean index, status
    # itself rewrites the index, so the comparison must precede it.
    assert _fingerprint(git_admin) == admin_before
    assert _porcelain(checkout) == []


@pytest.mark.parametrize('form', ['clone', 'worktree'])
def test_host_races_and_a_provider_abort_leave_the_repository_safe(tmp_path, form):
    """Copy-back against a changed host and after a killed provider. The
    provider writes two authorized new files and a stray one and is then
    killed. Before carry-back the host creates one authorized path itself
    and turns the other's missing parent into a file: neither is overwritten
    or replaced, both refusals are named, the stray never arrives. A second,
    undisturbed aborted invocation shows that an authorized file the
    provider finished before it died is still created (as in a direct
    launch), and only that."""
    checkout, _ = _real_checkout(tmp_path, form)
    boundary = _creation_boundary(checkout, 'docs/reviews/new.adoc', 'docs/records/CB-01.adoc')
    script = f'''
cd {checkout}
printf 'from the provider\\n' > docs/reviews/new.adoc
mkdir docs/records
printf 'from the provider\\n' > docs/records/CB-01.adoc
printf stray > docs/reviews/stray.adoc
echo provider-ran
kill -KILL $$
'''
    root = tmp_path / 'staging'
    root.mkdir()
    staged = replace(boundary, staging_root=root)
    staging = stage(staged)
    try:
        result = subprocess.run(build_argv(staged, ['/bin/sh', '-c', script]), capture_output=True, check=False)
        (checkout / 'docs' / 'reviews' / 'new.adoc').write_text('written on the host meanwhile\n')
        (checkout / 'docs' / 'records').write_text('a file on the host\n')
        notes = carry_back(staging)
    finally:
        discard_staging(root)
    # The provider really ran inside the view and was killed (not a failed
    # bwrap start, which would also exit nonzero).
    assert b'provider-ran' in result.stdout, result.stderr
    assert result.returncode != 0
    assert (checkout / 'docs' / 'reviews' / 'new.adoc').read_text() == 'written on the host meanwhile\n'
    assert (checkout / 'docs' / 'records').read_text() == 'a file on the host\n'
    assert not (checkout / 'docs' / 'reviews' / 'stray.adoc').exists()
    for path in ('docs/reviews/new.adoc', 'docs/records/CB-01.adoc'):
        assert any('not created in the repository' in note and note.endswith(f'/{path}') for note in notes), notes
    assert any('discarded' in note and note.endswith('/docs/reviews/stray.adoc') for note in notes), notes
    assert not root.exists()

    (checkout / 'docs' / 'reviews' / 'new.adoc').unlink()
    (checkout / 'docs' / 'records').unlink()
    boundary = _creation_boundary(checkout, 'src/game/mod.rs')
    result, notes = _staged_run(boundary, ['/bin/sh', '-c', (
        f'cd {checkout} && mkdir -p src/game && printf done > src/game/mod.rs && printf stray > src/stray.rs '
        '&& echo provider-ran && kill -KILL $$')], tmp_path / 'staging-2')
    assert b'provider-ran' in result.stdout, result.stderr
    assert result.returncode != 0
    assert (checkout / 'src' / 'game' / 'mod.rs').read_text() == 'done'
    assert not (checkout / 'src' / 'stray.rs').exists()
    assert any('discarded' in note and note.endswith('/src/stray.rs') for note in notes), notes
    assert _porcelain(checkout) == ['?? src/game/mod.rs']


@pytest.mark.parametrize('form', ['clone', 'worktree'])
def test_nested_claude_shaped_sandbox_creates_authorized_files_through_a_staged_repository_root(tmp_path, form):
    """The nested sandbox still starts when the repository root itself is a
    staged view (a creation grant below a missing top-level directory), and
    a shell command inside it creates the authorized files -- missing
    parents included, by temporary file and rename -- while writes to a
    protected neighbour, a repository-root file, `.git` and Git itself are
    refused and a stray file never reaches the host."""
    checkout, git_admin = _real_checkout(tmp_path, form)
    admin_before = _fingerprint(git_admin)
    external = tmp_path / 'external-scratch'
    external.mkdir()
    boundary = _creation_boundary(checkout, 'src/game/score.rs', 'docs/reviews/new.adoc', external_scratch=external)
    inner = f'''
set -eu
cd {checkout}
mkdir -p src/game
printf 'score\\n' > src/game/score.rs.tmp
mv src/game/score.rs.tmp src/game/score.rs
printf 'new review\\n' > docs/reviews/new.adoc
printf stray > src/game/stray.rs
if (printf bad > docs/reviews/focused.adoc) 2>/dev/null; then exit 30; fi
if (printf bad > top.txt) 2>/dev/null; then exit 31; fi
if cat .git/HEAD 2>/dev/null; then exit 33; fi
if (printf bad > .git) 2>/dev/null; then exit 34; fi
if git -C {checkout} rev-parse HEAD >/dev/null 2>&1; then exit 35; fi
'''

    def nested(command):
        return _claude_shaped_nested_bwrap(
            boundary.binary, checkout, command, writable=(EXTERNAL_SCRATCH_DESTINATION,))

    outer = f'''
{nested('true')}
echo "minimal=$?"
{nested(inner)}
echo "inner=$?"
'''
    result, notes = _staged_run(boundary, ['/bin/sh', '-c', outer], tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    assert b"Can't bind mount" not in result.stderr, result.stderr
    assert b'minimal=0' in result.stdout, result.stderr
    assert b'inner=0' in result.stdout, result.stderr
    assert (checkout / 'src' / 'game' / 'score.rs').read_text() == 'score\n'
    assert (checkout / 'docs' / 'reviews' / 'new.adoc').read_text() == 'new review\n'
    assert not (checkout / 'src' / 'game' / 'stray.rs').exists()
    assert any('discarded' in note and note.endswith('/src/game/stray.rs') for note in notes), notes
    assert not any('not created' in note for note in notes), notes
    assert _fingerprint(git_admin) == admin_before
    assert _porcelain(checkout) == ['?? docs/reviews/new.adoc', '?? src/game/score.rs']
