"""G-1 of FTR-WFC-CONTEXT-SCULPTING (slice CX3, TX-19): the public entry
point of the one confined Git runner, ``git_read.run_confined_git``, and the
pin of ``_run_git``'s argument vector, environment, standard input and
bounds to the values they had before G-1.

The expected argument vector and environment are written out literally
here, so a change to either -- through `_run_git` or through the new entry
point -- fails this file even where the existing Git read tests would still
pass. The process tests use fake executables (a ``bwrap`` that only reports
a child and runs the command after ``--``), so none of this needs a user
namespace; the real confinement is shown by
``tests/integration/test_git_read_bwrap.py`` and
``tests/integration/test_retrieval_bwrap.py``.
"""

from __future__ import annotations

from dataclasses import replace
import errno
import subprocess
import time
from pathlib import Path

import pytest

from workflow_coordinator import execution_boundary, git_read
from workflow_coordinator.git_read import GitView, LIMITS


pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

VIEW = GitView('/usr/bin/bwrap', '/usr/bin/git', '/srv/repo/.git/worktrees/w', '/srv/repo/.git')
ARGS = ['ls-tree', '-r', '-z', '--end-of-options', 'a' * 40, '--', 'docs']

# The environment of every confined Git process before G-1, written out.
TODAY_ENVIRONMENT = {
    'PATH': '/usr/bin:/bin',
    'HOME': '/tmp',
    'LC_ALL': 'C.UTF-8',
    'GIT_CONFIG_GLOBAL': '/dev/null',
    'GIT_CONFIG_NOSYSTEM': '1',
    'GIT_ATTR_NOSYSTEM': '1',
    'GIT_OPTIONAL_LOCKS': '0',
    'GIT_NO_LAZY_FETCH': '1',
    'GIT_NO_REPLACE_OBJECTS': '1',
    'GIT_LITERAL_PATHSPECS': '1',
    'GIT_TERMINAL_PROMPT': '0',
    'GIT_INDEX_FILE': '/tmp/wfc-git-read-no-index',
}

# Everything after the generated system view, before G-1, written out.
TODAY_TAIL = [
    '--ro-bind', '/srv/repo/.git', '/srv/repo/.git', '--tmpfs', '/tmp', '--remount-ro', '/', '--chdir', '/tmp',
    '--',
    '/usr/bin/git', '--git-dir=/srv/repo/.git/worktrees/w', '--work-tree=/tmp',
    '--no-pager', '--no-optional-locks', '--no-lazy-fetch', '--no-replace-objects', '--literal-pathspecs',
    '-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false', '-c', 'core.hooksPath=/dev/null',
    '-c', 'log.showSignature=false', '-c', 'log.mailmap=false', '-c', 'core.pager=cat', '-c', 'color.ui=false',
    '-c', 'core.quotePath=false', '-c', 'log.follow=false', '-c', 'diff.submodule=short',
    '-c', 'i18n.logOutputEncoding=UTF-8',
]


def today_argv(status_fd: str, args: list[str]) -> list[str]:
    return ['/usr/bin/bwrap', '--die-with-parent', '--unshare-net', '--unshare-ipc', '--json-status-fd', status_fd,
            *execution_boundary.system_view_args(), *TODAY_TAIL, *args]


def record_popen(monkeypatch) -> list:
    """Replace `subprocess.Popen` with a recorder that refuses to start
    anything; the runner then refuses `confinement_unavailable`."""
    calls: list = []

    def popen(argv, **kwargs):
        calls.append((list(argv), dict(kwargs)))
        raise OSError(errno.ENOENT, 'recorded, not started')

    monkeypatch.setattr(git_read.subprocess, 'Popen', popen)
    return calls


def recorded(monkeypatch, run) -> tuple[list[str], dict]:
    calls = record_popen(monkeypatch)
    with pytest.raises(git_read._Refused) as refused:
        run()
    assert refused.value.code == git_read.CONFINEMENT_UNAVAILABLE
    [(argv, kwargs)] = calls
    return argv, kwargs


def test_the_private_runner_starts_git_exactly_as_before(monkeypatch):
    argv, kwargs = recorded(monkeypatch, lambda: git_read._run_git(VIEW, ARGS))
    status_fd = argv[5]
    assert argv == today_argv(status_fd, ARGS)
    assert kwargs == {'stdin': subprocess.DEVNULL, 'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE,
                      'env': TODAY_ENVIRONMENT, 'pass_fds': (int(status_fd),), 'start_new_session': True}


def test_the_public_entry_point_with_its_defaults_is_the_private_runner(monkeypatch):
    private_argv, private = recorded(monkeypatch, lambda: git_read._run_git(VIEW, ARGS))
    public_argv, public = recorded(monkeypatch, lambda: git_read.run_confined_git(VIEW, ARGS))
    explicit_argv, explicit = recorded(monkeypatch, lambda: git_read.run_confined_git(
        VIEW, ARGS, input_bytes=None, raw_output_bytes=None, wall_clock_seconds=None))
    for argv, kwargs in ((public_argv, public), (explicit_argv, explicit)):
        assert argv[:5] + argv[6:] == private_argv[:5] + private_argv[6:]
        assert {**kwargs, 'pass_fds': None} == {**private, 'pass_fds': None}
        assert kwargs['pass_fds'] == (int(argv[5]),)


def test_input_bytes_change_only_standard_input(monkeypatch):
    _, private = recorded(monkeypatch, lambda: git_read._run_git(VIEW, ARGS))
    argv, kwargs = recorded(monkeypatch, lambda: git_read.run_confined_git(VIEW, ['cat-file', '--batch'],
                                                                           input_bytes=b'x\n'))
    assert argv == today_argv(argv[5], ['cat-file', '--batch'])
    assert kwargs['stdin'] == subprocess.PIPE
    assert {**kwargs, 'stdin': None, 'pass_fds': None} == {**private, 'stdin': None, 'pass_fds': None}


def test_the_bound_parameters_do_not_change_the_vector_or_the_environment(monkeypatch):
    argv, kwargs = recorded(monkeypatch, lambda: git_read.run_confined_git(
        VIEW, ARGS, raw_output_bytes=7, wall_clock_seconds=0.25))
    assert argv == today_argv(argv[5], ARGS)
    assert kwargs['stdin'] == subprocess.DEVNULL and kwargs['env'] == TODAY_ENVIRONMENT


def test_the_module_environment_and_bounds_are_todays():
    assert dict(git_read._GIT_ENVIRONMENT) == TODAY_ENVIRONMENT
    assert git_read._confined_argv(VIEW, 9, ARGS) == today_argv('9', ARGS)
    assert (LIMITS.raw_output_bytes, LIMITS.stderr_bytes, LIMITS.wall_clock_seconds) == (1024 * 1024, 2_000, 15.0)


# -- the bounds with real processes ------------------------------------------

FAKE_BWRAP = r'''#!/usr/bin/python3 -I
import os, sys
args = sys.argv[1:]
status = int(args[args.index('--json-status-fd') + 1])
command = args[args.index('--') + 1:]
pid = os.fork()
if pid == 0:
    os.execv(command[0], command)
os.write(status, b'{ "child-pid": %d }\n' % pid)
_, code = os.waitpid(pid, 0)
sys.exit(os.waitstatus_to_exitcode(code) & 0xFF)
'''


def fake_view(tmp_path: Path, git_body: str) -> GitView:
    bwrap = tmp_path / 'bwrap'
    bwrap.write_text(FAKE_BWRAP)
    bwrap.chmod(0o755)
    git = tmp_path / 'git'
    git.write_text('#!/bin/sh\n' + git_body)
    git.chmod(0o755)
    return GitView(str(bwrap), str(git), str(tmp_path), str(tmp_path))


RUNNERS = {
    'private': lambda view, args, **keywords: git_read._run_git(view, args, **keywords),
    'public': lambda view, args, **keywords: git_read.run_confined_git(view, args, **keywords),
}


@pytest.mark.parametrize('runner', sorted(RUNNERS))
def test_the_default_standard_input_is_dev_null(tmp_path, runner):
    view = fake_view(tmp_path, 'readlink /proc/self/fd/0\n')
    result = RUNNERS[runner](view, ['version'])
    assert result.stdout == b'/dev/null\n' and result.returncode == 0


@pytest.mark.parametrize('runner', sorted(RUNNERS))
def test_the_default_raw_output_and_error_bounds_are_todays(tmp_path, runner):
    view = fake_view(tmp_path, 'head -c 100000 /dev/zero | tr "\\0" e >&2\nexec /usr/bin/yes 0123456789\n')
    result = RUNNERS[runner](view, ['version'])
    assert result.stdout_truncated and len(result.stdout) == LIMITS.raw_output_bytes == 1024 * 1024
    assert len(result.stderr) == LIMITS.stderr_bytes


@pytest.mark.parametrize('runner', sorted(RUNNERS))
def test_the_default_wall_clock_is_read_from_the_limits_at_call_time(tmp_path, monkeypatch, runner):
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, wall_clock_seconds=0.5))
    view = fake_view(tmp_path, 'exec /usr/bin/sleep 3017\n')
    began = time.monotonic()
    with pytest.raises(git_read._Refused) as refused:
        RUNNERS[runner](view, ['version'])
    assert refused.value.code == git_read.TIMEOUT and '0.5 s' in refused.value.message
    assert time.monotonic() - began < 10


def test_explicit_bounds_apply_to_one_process_only(tmp_path):
    view = fake_view(tmp_path, 'exec /usr/bin/yes 0123456789\n')
    small = git_read.run_confined_git(view, ['version'], raw_output_bytes=100)
    assert small.stdout_truncated and small.stdout == (b'0123456789\n' * 10)[:100]
    assert len(git_read.run_confined_git(view, ['version']).stdout) == LIMITS.raw_output_bytes
    slow = fake_view(tmp_path, 'exec /usr/bin/sleep 3019\n')
    with pytest.raises(git_read._Refused) as refused:
        git_read.run_confined_git(slow, ['version'], wall_clock_seconds=0.5)
    assert refused.value.code == git_read.TIMEOUT and LIMITS.wall_clock_seconds == 15.0


def test_input_bytes_reach_standard_input_without_a_deadlock(tmp_path):
    view = fake_view(tmp_path, 'exec /bin/cat\n')
    data = b''.join(b'%08d object line\n' % index for index in range(200_000))  # about 3.4 MiB
    result = git_read.run_confined_git(view, ['cat-file', '--batch'], input_bytes=data,
                                       raw_output_bytes=8 * 1024 * 1024)
    assert result.returncode == 0 and not result.stdout_truncated and result.stdout == data


def test_a_process_that_reads_no_input_still_ends(tmp_path):
    view = fake_view(tmp_path, 'echo done\nexit 0\n')
    began = time.monotonic()
    result = git_read.run_confined_git(view, ['version'], input_bytes=b'x' * (4 * 1024 * 1024))
    assert result.stdout == b'done\n' and result.returncode == 0
    assert time.monotonic() - began < 10
