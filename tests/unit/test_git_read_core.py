"""Unit tests of the Git read core (S1 of FTR-WFC-GIT-READ-MCP-SIDECAR).

TU-1 (the grammar half; the resolution half needs a real repository and lives
in ``tests/integration/test_git_read_bwrap.py``), TU-2, TI-10, the central
limits (MD-13), the answer and refusal bounds (GR-18), the argument
validation (GR-11) and the mechanics of the one execution function -- its
argument vector and environment, fail-closed refusal, raw-output and
wall-clock bounds -- with fake executables, so none of this needs a user
namespace.
"""

from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError, replace
import json
import os
from pathlib import Path
import subprocess
import time

import pytest

from workflow_coordinator import execution_boundary, git_read
from workflow_coordinator.git_read import (
    GitReadAnswer, GitReadGrant, GitReadRefusal, GitReadStartRefused, GitReader, GitResult, GitView, LIMITS,
    TOOLS, path_error, paths_error, revision_error, tag_name_error, text_size,
)


pytestmark = pytest.mark.ftr("FTR-WFC-GIT-READ-MCP-SIDECAR")

MODULE = Path(git_read.__file__)
HOP = 'a' * 40
BASE = 'b' * 40


def grant(tmp_path: Path, **changes) -> GitReadGrant:
    common = tmp_path / 'repo.git'
    (common / 'objects' / 'info').mkdir(parents=True, exist_ok=True)
    log = tmp_path / 'git-read.jsonl'
    log.touch()
    values = dict(repository='reference', run_id='RUN-1', hop_id='H001', invocation_id='INV-1', phase='implement',
                  git_dir=str(common), common_dir=str(common), hop_base=HOP, run_baseline=BASE, call_log=str(log))
    values.update(changes)
    return GitReadGrant(**values)


def fake_reader(tmp_path: Path, monkeypatch, responder=None) -> tuple[GitReader, list]:
    """A reader whose Git processes are answered by ``responder(args)``; with
    no responder any Git call fails the test."""
    calls: list = []

    def run(view, args):
        calls.append(tuple(args))
        if responder is None:
            raise AssertionError(f'unexpected Git call {args}')
        return responder(tuple(args))

    monkeypatch.setattr(git_read, '_run_git', run)
    the_grant = grant(tmp_path)
    view = GitView('/usr/bin/bwrap', '/usr/bin/git', the_grant.git_dir, the_grant.common_dir)
    return GitReader(the_grant, view, git_version='2.47.3', object_format='sha1', run_branch='main'), calls


def ok(stdout: bytes = b'', returncode: int = 0, stderr: bytes = b'') -> GitResult:
    return GitResult(returncode, stdout, stderr, False)


# -- MD-13: one central, typed definition ------------------------------------

def test_limits_are_one_frozen_typed_definition_with_the_decided_values():
    assert isinstance(LIMITS, git_read.GitReadLimits)
    with pytest.raises(FrozenInstanceError):
        LIMITS.answer_chars = 1  # type: ignore[misc]
    assert (LIMITS.answer_chars, LIMITS.error_chars) == (32_000, 4_000)
    assert LIMITS.raw_output_bytes == 1024 * 1024 and LIMITS.wall_clock_seconds == 15.0
    assert (LIMITS.calls_per_hop, LIMITS.answered_bytes_per_hop) == (1_000, 16 * 1024 * 1024)
    assert LIMITS.request_line_bytes == 64 * 1024
    assert (LIMITS.path_bytes, LIMITS.paths_per_call, LIMITS.path_bytes_per_call) == (4_096, 32, 16 * 1024)
    assert (LIMITS.log_page, LIMITS.list_tree_page, LIMITS.blame_lines, LIMITS.read_file_lines) == (50, 250, 200, 500)
    for name, annotation in git_read.GitReadLimits.__annotations__.items():
        assert annotation in ('int', 'float'), name


def _tree() -> ast.Module:
    return ast.parse(MODULE.read_text(encoding='utf-8'))


def test_limit_values_appear_nowhere_but_in_the_central_definition():
    tree = _tree()
    limits_call = next(node for node in ast.walk(tree) if isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == 'LIMITS' for t in node.targets))
    inside = {id(node) for node in ast.walk(limits_call)}
    values = {32_000, 4_000, 2_000, 1_000, 15, 15.0, 4_096, 1024, 50, 250, 200, 500, 20, 10_000_000}
    stray = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and id(node) not in inside
             and type(node.value) in (int, float) and node.value in values]
    assert stray == []


def test_no_configuration_surface():
    source = MODULE.read_text(encoding='utf-8')
    assert 'os.environ' not in source and 'getenv' not in source
    assert 'argparse' not in source


# -- one execution path ------------------------------------------------------

def test_the_module_starts_processes_in_exactly_one_place():
    tree = _tree()
    calls = []
    for function in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
        for node in ast.walk(function):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) \
                    or not isinstance(node.func.value, ast.Name):
                continue
            owner, name = node.func.value.id, node.func.attr
            if owner == 'subprocess' or (owner == 'os' and (
                    name in ('system', 'popen', 'fork', 'forkpty', 'posix_spawn', 'posix_spawnp')
                    or name.startswith(('exec', 'spawn')))):
                calls.append((function.name, f'{owner}.{name}'))
    assert calls == [('_run_git', 'subprocess.Popen')]
    # every other mention of subprocess is a constant, an exception or a type
    mentions = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name) and node.value.id == 'subprocess'}
    assert mentions == {'Popen', 'PIPE', 'DEVNULL', 'TimeoutExpired'}
    imports = {alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
               for alias in node.names}
    assert not imports & {'pty', 'multiprocessing', 'socket', 'asyncio'}


def test_confined_argument_vector_and_environment(tmp_path):
    view = GitView('/usr/bin/bwrap', '/usr/bin/git', '/srv/repo/.git/worktrees/w', '/srv/repo/.git')
    argv = git_read._confined_argv(view, 7, ['log', '--end-of-options', HOP, '--', 'a'])
    system = execution_boundary.system_view_args()
    assert argv[:6] == ['/usr/bin/bwrap', '--die-with-parent', '--unshare-net', '--unshare-ipc', '--json-status-fd', '7']
    assert argv[6:6 + len(system)] == system
    rest = argv[6 + len(system):]
    assert rest[:10] == ['--ro-bind', '/srv/repo/.git', '/srv/repo/.git', '--tmpfs', '/tmp', '--remount-ro', '/',
                         '--chdir', '/tmp', '--']
    git = rest[10:]
    assert git[:3] == ['/usr/bin/git', '--git-dir=/srv/repo/.git/worktrees/w', '--work-tree=/tmp']
    assert git[3:8] == ['--no-pager', '--no-optional-locks', '--no-lazy-fetch', '--no-replace-objects',
                        '--literal-pathspecs']
    overrides = [git[i + 1] for i in range(len(git) - 1) if git[i] == '-c']
    for item in ('core.fsmonitor=false', 'core.untrackedCache=false', 'core.hooksPath=/dev/null',
                 'log.showSignature=false', 'log.mailmap=false', 'core.pager=cat', 'color.ui=false',
                 'core.quotePath=false'):
        assert item in overrides
    assert git[-4:] == ['log', '--end-of-options', HOP, '--', 'a'][-4:]
    # the common Git directory is the only bind besides the generated system view
    binds = [rest[i + 1] for i in range(len(rest) - 2) if rest[i] in ('--bind', '--ro-bind', '--bind-try')]
    assert binds == ['/srv/repo/.git']
    environment = dict(git_read._GIT_ENVIRONMENT)
    assert environment['GIT_INDEX_FILE'].startswith('/tmp/')
    assert environment['HOME'] == '/tmp'
    assert environment['GIT_CONFIG_GLOBAL'] == '/dev/null' and environment['GIT_CONFIG_NOSYSTEM'] == '1'
    assert {name for name in environment if name.startswith('GIT_')} == {
        'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM', 'GIT_ATTR_NOSYSTEM', 'GIT_OPTIONAL_LOCKS', 'GIT_NO_LAZY_FETCH',
        'GIT_NO_REPLACE_OBJECTS', 'GIT_LITERAL_PATHSPECS', 'GIT_TERMINAL_PROMPT', 'GIT_INDEX_FILE'}


def _script(path: Path, body: str) -> str:
    path.write_text('#!/bin/sh\n' + body)
    path.chmod(0o755)
    return str(path)


# A fake bwrap that reports a child like the real one and runs the command
# after `--` with no confinement: it exercises only the execution function's
# own bookkeeping (status descriptor, bounds, process group).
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


def _fake_view(tmp_path: Path, git_body: str) -> GitView:
    bwrap = tmp_path / 'bwrap'
    bwrap.write_text(FAKE_BWRAP)
    bwrap.chmod(0o755)
    git = _script(tmp_path / 'git', git_body)
    return GitView(str(bwrap), git, str(tmp_path), str(tmp_path))


def test_a_view_that_cannot_start_refuses_by_name_and_runs_nothing(tmp_path):
    marker = tmp_path / 'ran'
    bwrap = _script(tmp_path / 'bwrap', 'echo "bwrap: No permissions to create new namespace" >&2\nexit 1\n')
    git = _script(tmp_path / 'git', f'touch {marker}\n')
    with pytest.raises(git_read._Refused) as refused:
        git_read._run_git(GitView(bwrap, git, str(tmp_path), str(tmp_path)), ['version'])
    assert refused.value.code == git_read.CONFINEMENT_UNAVAILABLE
    assert 'No permissions' in refused.value.message
    assert not marker.exists()


def test_a_setup_failure_inside_the_namespaces_is_a_confinement_refusal(tmp_path):
    bwrap = tmp_path / 'bwrap'
    bwrap.write_text(FAKE_BWRAP.replace("os.execv(command[0], command)",
                                        "os.write(2, b\"bwrap: Can't find source path /x\\n\"); os._exit(1)"))
    bwrap.chmod(0o755)
    with pytest.raises(git_read._Refused) as refused:
        git_read._run_git(GitView(str(bwrap), '/bin/true', str(tmp_path), str(tmp_path)), ['version'])
    assert refused.value.code == git_read.CONFINEMENT_UNAVAILABLE


def test_a_missing_bwrap_executable_refuses_by_name(tmp_path):
    with pytest.raises(git_read._Refused) as refused:
        git_read._run_git(GitView(str(tmp_path / 'absent'), '/bin/true', str(tmp_path), str(tmp_path)), ['version'])
    assert refused.value.code == git_read.CONFINEMENT_UNAVAILABLE


def test_output_beyond_the_raw_limit_is_cut_and_marked(tmp_path, monkeypatch):
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, raw_output_bytes=1000))
    view = _fake_view(tmp_path, 'exec /usr/bin/yes 0123456789\n')
    result = git_read._run_git(view, ['version'])
    assert result.stdout_truncated and len(result.stdout) == 1000
    assert result.stdout.startswith(b'0123456789\n')


def _alive(token: bytes) -> list[str]:
    alive = []
    for entry in os.listdir('/proc'):
        if entry.isdigit():
            try:
                with open(f'/proc/{entry}/cmdline', 'rb') as handle:
                    if token in handle.read():
                        alive.append(entry)
            except OSError:
                pass
    return alive


def test_the_wall_clock_limit_kills_the_whole_process_group(tmp_path, monkeypatch):
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, wall_clock_seconds=0.5))
    view = _fake_view(tmp_path, '/usr/bin/sleep 3011 &\nexec /usr/bin/sleep 3011\n')
    began = time.monotonic()
    with pytest.raises(git_read._Refused) as refused:
        git_read._run_git(view, ['version'])
    assert refused.value.code == git_read.TIMEOUT
    assert time.monotonic() - began < 10
    deadline = time.monotonic() + 5
    while _alive(b'sleep\x003011') and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _alive(b'sleep\x003011') == []


def test_standard_error_is_bounded_and_the_exit_status_kept(tmp_path):
    view = _fake_view(tmp_path, 'head -c 100000 /dev/zero | tr "\\0" e >&2\nexit 3\n')
    result = git_read._run_git(view, ['version'])
    assert result.returncode == 3 and len(result.stderr) == LIMITS.stderr_bytes


# -- grant -------------------------------------------------------------------

@pytest.mark.parametrize('field, value', [
    ('hop_base', 'HEAD'), ('hop_base', 'a' * 39), ('run_baseline', 'A' * 40), ('git_dir', 'relative/.git'),
    ('common_dir', '/srv/../etc'), ('call_log', '/srv/x\n'), ('run_id', ''), ('phase', 'a b'), ('repository', None),
])
def test_a_malformed_grant_value_is_refused_by_name(tmp_path, field, value):
    with pytest.raises(GitReadStartRefused) as refused:
        grant(tmp_path, **{field: value})
    assert refused.value.code == git_read.INVALID_GRANT


# -- TU-1: the revision grammar ----------------------------------------------

@pytest.mark.parametrize('token', [
    'HOP_BASE', 'RUN_BASELINE', 'abcdef0', 'a' * 40, 'a' * 64, 'tag:v1.0', 'tag:release/2026-12', 'tag:a+b',
])
def test_admitted_revision_tokens(token):
    assert revision_error(token) is None


@pytest.mark.parametrize('token', [
    ':/x', '@{-1}', 'HEAD@{0}', 'HEAD', 'main', 'refs/heads/main', f'{"a" * 40}..{"b" * 40}', f'{"a" * 40}^!',
    'a' * 40 + '^', 'a' * 40 + '~1', 'a' * 40 + ':path', '-x', '--output=f', 'WORKTREE', 'abcdef', 'ABCDEF0',
    'a' * 65, 'tag:', 'tag:a..b', 'tag:a b', 'tag:a:b', 'tag:*', 'tag:.hidden', 'tag:x.lock', 'tag:x/',
    'tag:@', 'tag:a@{1}', 'tag:a\\b', '', None, 7, ['HOP_BASE'],
])
def test_refused_revision_forms(token):
    assert revision_error(token) is not None


@pytest.mark.parametrize('name', [
    'v1', 'v1.0', 'release/x', 'a+b', 'ü', 'a,b', '-', 'a..b', 'a b', '.x', 'x.lock', 'x/', 'x.', '@', 'a@{b',
    'a//b', 'a\\b', 'a~1', 'a^', 'a:b', 'a?', 'a*', 'a[b', '\t',
])
def test_tag_grammar_never_admits_what_git_refuses(name):
    git = subprocess.run(['git', 'check-ref-format', f'refs/tags/{name}'], capture_output=True)
    if tag_name_error(name) is None:
        assert git.returncode == 0, name


def test_refused_revision_forms_reach_no_git_and_create_no_file(tmp_path, monkeypatch):
    reader, calls = fake_reader(tmp_path, monkeypatch)
    before = sorted(os.listdir(tmp_path)) + sorted(os.listdir(Path.cwd()))
    for token in (':/x', '@{-1}', '--output=f', '-x', 'WORKTREE', 'main', f'{HOP}..{BASE}'):
        for tool, arguments in (('log', {'revision': token}), ('read_file', {'revision': token, 'path': 'a'}),
                                ('diff', {'from': 'HOP_BASE', 'to': token})):
            result = reader.call(tool, arguments)
            assert isinstance(result, GitReadRefusal) and result.code == git_read.INVALID_REVISION, (tool, token)
    assert calls == []
    assert sorted(os.listdir(tmp_path)) + sorted(os.listdir(Path.cwd())) == before


@pytest.mark.parametrize('name', ['\ud800', 'v1\udfff', '\udc80', 'a/\udcff'])
def test_a_tag_name_with_a_lone_surrogate_is_refused_before_any_git_call(tmp_path, monkeypatch, name):
    # JSON decodes "\ud800" to a lone surrogate; the argument vector cannot
    # carry most of them (and would turn U+DC80-U+DCFF into non-UTF-8 bytes),
    # so the grammar refuses every one and `call` answers a refusal (GR-11).
    token = git_read.TAG_PREFIX + name
    assert tag_name_error(name) is not None and revision_error(token) is not None
    reader, calls = fake_reader(tmp_path, monkeypatch)
    for tool, arguments in (('log', {'revision': token}), ('log', {'exclude': token}),
                            ('diff', {'from': token, 'to': 'HOP_BASE'}), ('diff', {'from': 'HOP_BASE', 'to': token}),
                            ('read_file', {'revision': token, 'path': 'a'})):
        result = reader.call(tool, arguments)
        assert isinstance(result, GitReadRefusal) and result.code == git_read.INVALID_REVISION, (tool, arguments)
        assert 'valid UTF-8' in result.message
    assert calls == []


def test_an_ambiguous_or_unknown_abbreviation_is_refused(tmp_path, monkeypatch):
    def respond(args):
        assert args[:4] == ('rev-parse', '--verify', '--quiet', '--end-of-options')
        return ok(b'', 1)

    reader, _ = fake_reader(tmp_path, monkeypatch, respond)
    result = reader.call('log', {'revision': 'abcdef0'})
    assert result.code == git_read.UNRESOLVED_REVISION


def test_an_abbreviation_that_resolves_to_another_object_is_refused(tmp_path, monkeypatch):
    # A reference named like the abbreviation wins in Git's resolution; the
    # result must start with the given hexadecimal digits.
    reader, _ = fake_reader(tmp_path, monkeypatch, lambda args: ok(('c' * 40 + '\n').encode()))
    assert reader.call('log', {'revision': 'abcdef0'}).code == git_read.UNRESOLVED_REVISION


def test_a_revision_longer_than_the_object_format_is_refused(tmp_path, monkeypatch):
    reader, calls = fake_reader(tmp_path, monkeypatch)
    assert reader.call('log', {'revision': 'a' * 64}).code == git_read.INVALID_REVISION
    assert calls == []


# -- TU-2: the path grammar --------------------------------------------------

@pytest.mark.parametrize('path', [
    'a', 'src/app.py', ':(glob)*', '*', '-n', 'a b/ü.txt', 'x' * 4096, 'ü' * 2048, '.github/x', 'a/.gitignore',
    'a\\b', '.gitmodules',
])
def test_admitted_paths(path):
    assert path_error(path) is None


@pytest.mark.parametrize('path', [
    '', '/etc/passwd', '/', '..', '../x', 'a/../b', '.', './a', 'a/./b', 'a//b', 'a/', '.git', '.GIT', 'a/.Git/b',
    'a/.git', 'a\0b', 'a\nb', 'x' * 4097, 'ü' * 2049, '\udc80', None, 1, ['a'],
])
def test_refused_paths(path):
    assert path_error(path) is not None


def test_path_list_bounds():
    assert paths_error(['a'] * 32) is None
    assert paths_error(['a'] * 33) is not None
    assert paths_error(['x' * 4096] * 4) is None
    assert paths_error(['x' * 4096] * 4 + ['y']) is not None
    assert paths_error('a') is not None and paths_error([1]) is not None


def test_refused_paths_reach_no_git(tmp_path, monkeypatch):
    reader, calls = fake_reader(tmp_path, monkeypatch)
    for tool, arguments in (('read_file', {'path': '../x'}), ('blame', {'path': '.git/config'}),
                            ('list_tree', {'path': '/etc'}), ('log', {'paths': ['a'] * 33}),
                            ('diff', {'from': 'HOP_BASE', 'to': 'HOP_BASE', 'paths': ['a\nb']}),
                            ('show_commit', {'revision': 'HOP_BASE', 'paths': ['x' * 4096] * 5})):
        result = reader.call(tool, arguments)
        assert isinstance(result, GitReadRefusal) and result.code == git_read.INVALID_PATH, tool
    assert calls == []


# -- GR-11: argument validation ---------------------------------------------

@pytest.mark.parametrize('tool, arguments, code', [
    ('status', {}, git_read.UNKNOWN_TOOL),
    ('grep', {}, git_read.UNKNOWN_TOOL),
    ('context', {'x': 1}, git_read.INVALID_ARGUMENTS),
    ('context', ['x'], git_read.INVALID_ARGUMENTS),
    ('diff', {'from': 'HOP_BASE'}, git_read.INVALID_ARGUMENTS),
    ('diff', {'from': 'HOP_BASE', 'to': 'HOP_BASE', 'format': 'raw'}, git_read.INVALID_ARGUMENTS),
    ('diff', {'from': 'HOP_BASE', 'to': 'HOP_BASE', 'context_lines': 21}, git_read.INVALID_ARGUMENTS),
    ('log', {'max_count': 51}, git_read.INVALID_ARGUMENTS),
    ('log', {'max_count': True}, git_read.INVALID_ARGUMENTS),
    ('log', {'max_count': 0}, git_read.INVALID_ARGUMENTS),
    ('log', {'skip': -1}, git_read.INVALID_ARGUMENTS),
    ('log', {'include_body': 1}, git_read.INVALID_ARGUMENTS),
    ('log', {'output': 'f'}, git_read.INVALID_ARGUMENTS),
    ('show_commit', {}, git_read.INVALID_ARGUMENTS),
    ('read_file', {}, git_read.INVALID_ARGUMENTS),
    ('read_file', {'path': 'a', 'line_count': 501}, git_read.INVALID_ARGUMENTS),
    ('read_file', {'path': 'a', 'start_line': 0}, git_read.INVALID_ARGUMENTS),
    ('list_tree', {'limit': 251}, git_read.INVALID_ARGUMENTS),
    ('blame', {'path': 'a', 'line_count': 201}, git_read.INVALID_ARGUMENTS),
    ('list_tags', {'limit': 0}, git_read.INVALID_ARGUMENTS),
])
def test_invalid_calls_are_refused_before_any_git(tmp_path, monkeypatch, tool, arguments, code):
    reader, calls = fake_reader(tmp_path, monkeypatch)
    result = reader.call(tool, arguments)
    assert isinstance(result, GitReadRefusal) and result.code == code
    assert calls == []
    assert text_size(result.message) <= LIMITS.error_chars


def test_exactly_the_eight_designed_tools():
    assert TOOLS == ('context', 'diff', 'log', 'show_commit', 'read_file', 'list_tree', 'blame', 'list_tags')
    assert sorted(name[len('_tool_'):] for name in vars(GitReader) if name.startswith('_tool_')) == sorted(TOOLS)


# -- GR-18 and GR-7: bounded answers, messages and budgets -------------------

def test_refusal_messages_are_bounded_in_every_measure():
    for message in ('x' * 10_000, '\U0001F600' * 3_000, 'ü' * 5_000):
        bounded = git_read._bounded_message(message)
        assert text_size(bounded) <= LIMITS.error_chars and len(bounded) <= LIMITS.error_chars
    assert git_read._bounded_message('short') == 'short'
    assert GitReadStartRefused('x', 'y' * 9_000).message == git_read._bounded_message('y' * 9_000)


def test_answers_are_cut_at_a_record_boundary_below_the_limit(tmp_path, monkeypatch):
    reader, _ = fake_reader(tmp_path, monkeypatch)
    records = [{'n': index, 'text': '\U0001F600ü' * 37} for index in range(5_000)]
    answer = reader._answer('log', {}, {'revision': HOP}, [], lambda n: {'records': records[:n]}, len(records))
    assert isinstance(answer, GitReadAnswer) and answer.truncated
    assert text_size(answer.text) <= LIMITS.answer_chars
    data = json.loads(answer.text)
    assert data['truncated'] is True
    shown = data['data']['records']
    assert shown == records[:len(shown)] and 0 < len(shown) < len(records)
    # one more record would not have fitted
    longer = json.dumps({'provenance': data['provenance'], 'truncated': True,
                         'data': {'records': records[:len(shown) + 1]}}, ensure_ascii=False, separators=(',', ':'))
    assert text_size(longer) > LIMITS.answer_chars


def test_a_single_record_beyond_the_limit_is_a_named_refusal(tmp_path, monkeypatch):
    reader, _ = fake_reader(tmp_path, monkeypatch)
    with pytest.raises(git_read._Refused) as refused:
        reader._answer('log', {}, {}, [], lambda n: {'x': 'y' * 40_000}, 0)
    assert refused.value.code == git_read.OUTPUT_TRUNCATED


@pytest.mark.parametrize('count', [1, 3])
def test_a_first_record_beyond_the_limit_is_refused_not_an_empty_page(tmp_path, monkeypatch, count):
    # An empty page would carry a paging hint that repeats the request.
    reader, _ = fake_reader(tmp_path, monkeypatch)
    records = ['y' * 40_000] + ['short'] * (count - 1)
    with pytest.raises(git_read._Refused) as refused:
        reader._answer('read_file', {}, {'revision': HOP}, ['a.txt'],
                       lambda n: {'records': records[:n], 'next': n}, len(records))
    assert refused.value.code == git_read.OUTPUT_TRUNCATED


def test_a_later_record_beyond_the_limit_ends_a_page_that_advances(tmp_path, monkeypatch):
    reader, _ = fake_reader(tmp_path, monkeypatch)
    records = ['short', 'y' * 40_000, 'short']
    answer = reader._answer('read_file', {}, {'revision': HOP}, ['a.txt'],
                            lambda n: {'records': records[:n], 'next': n}, len(records))
    data = json.loads(answer.text)
    assert answer.truncated and data['data'] == {'records': ['short'], 'next': 1}


def test_a_raw_cut_before_the_first_record_is_refused_not_an_empty_page(tmp_path, monkeypatch):
    # The raw-output limit cut the Git output before the first requested
    # record: an empty page would repeat the request in its paging hint.
    reader, _ = fake_reader(tmp_path, monkeypatch)
    with pytest.raises(git_read._Refused) as refused:
        reader._answer('read_file', {}, {'revision': HOP}, ['a.txt'],
                       lambda n: {'records': [], 'next': 1}, 0, truncated=True)
    assert refused.value.code == git_read.OUTPUT_TRUNCATED
    assert text_size(refused.value.message) <= LIMITS.error_chars


def cut(stdout: bytes) -> GitResult:
    """A Git process stopped at the raw-output limit: non-zero, output kept."""
    return GitResult(-9, stdout, b'', True)


def tag_record(name: str) -> bytes:
    return f'refs/tags/{name}\0{"c" * 40}\0commit\0\0\n'.encode()


def test_a_cut_tag_listing_is_marked_truncated_with_no_total(tmp_path, monkeypatch):
    # GR-7: the tags beyond the raw-output limit are missing, so the listing
    # must not present itself as complete; paging past it is refused.
    listing = tag_record('v1') + tag_record('v2') + tag_record('v3') + b'refs/tags/v4\0' + b'c' * 10
    reader, _ = fake_reader(tmp_path, monkeypatch, lambda args: cut(listing))
    whole = json.loads(reader.call('list_tags').text)
    assert whole['truncated'] is True
    assert [tag['name'] for tag in whole['data']['tags']] == ['v1', 'v2', 'v3']
    assert whole['data']['total_tags'] is None and whole['data']['next_offset'] == 3
    first = json.loads(reader.call('list_tags', {'limit': 2}).text)
    assert first['data']['total_tags'] is None and first['data']['next_offset'] == 2
    refused = reader.call('list_tags', {'offset': 3})
    assert isinstance(refused, GitReadRefusal) and refused.code == git_read.OUTPUT_TRUNCATED


def test_a_complete_tag_listing_has_its_total_and_ends(tmp_path, monkeypatch):
    reader, _ = fake_reader(tmp_path, monkeypatch, lambda args: ok(tag_record('v1') + tag_record('v2')))
    data = json.loads(reader.call('list_tags').text)
    assert data['truncated'] is False and data['data']['total_tags'] == 2 and data['data']['next_offset'] is None


def test_a_tag_missing_from_a_cut_listing_is_not_called_unresolved(tmp_path, monkeypatch):
    reader, _ = fake_reader(tmp_path, monkeypatch, lambda args: cut(tag_record('v1/a') + b'refs/tags/v1/b'))
    refused = reader.call('read_file', {'revision': 'tag:v1', 'path': 'a.txt'})
    assert isinstance(refused, GitReadRefusal) and refused.code == git_read.OUTPUT_TRUNCATED


def test_blame_whose_commit_metadata_was_cut_is_marked_truncated(tmp_path, monkeypatch):
    first, second = 'd' * 40, 'e' * 40
    porcelain = (f'{first} 1 1 1\nauthor A\nfilename a.txt\n\tone\n'
                 f'{second} 2 2 1\nauthor B\nfilename a.txt\n\ttwo\n').encode()
    metadata = (f'{first}\0\0A\0a@example.org\0d\0A\0a@example.org\0d\0first\0\0'
                f'{second}\0\0B').encode()
    seen = []

    def respond(args):
        seen.append(args)
        if args[0] == 'ls-tree':
            return ok(f'100644 blob {"f" * 40}\ta.txt\0'.encode())
        return ok(porcelain) if args[0] == 'blame' else cut(metadata)

    reader, _ = fake_reader(tmp_path, monkeypatch, respond)
    data = json.loads(reader.call('blame', {'path': 'a.txt'}).text)
    assert data['truncated'] is True and [line['content'] for line in data['data']['lines']] == ['one', 'two']
    assert data['data']['commits'][first]['subject'] == 'first' and data['data']['commits'][second] is None
    # The metadata reads no body: only author and subject are shown.
    log = next(args for args in seen if args[0] == 'log')
    assert not any('%b' in arg for arg in log)


def test_a_complete_answer_without_records_is_still_answered(tmp_path, monkeypatch):
    reader, _ = fake_reader(tmp_path, monkeypatch)
    answer = reader._answer('read_file', {}, {'revision': HOP}, ['a.txt'],
                            lambda n: {'records': [], 'next': None}, 0)
    assert not answer.truncated and json.loads(answer.text)['data'] == {'records': [], 'next': None}


def test_the_per_hop_call_budget_refuses_by_name(tmp_path, monkeypatch):
    reader, _ = fake_reader(tmp_path, monkeypatch)
    for _ in range(LIMITS.calls_per_hop):
        assert isinstance(reader.call('context'), GitReadAnswer)
    refused = reader.call('context')
    assert isinstance(refused, GitReadRefusal) and refused.code == git_read.BUDGET_EXHAUSTED
    assert reader.call('read_file', {'path': '../x'}).code == git_read.BUDGET_EXHAUSTED


def test_the_per_hop_byte_budget_refuses_by_name(tmp_path, monkeypatch):
    reader, _ = fake_reader(tmp_path, monkeypatch)
    first = reader.call('context')
    size = len(first.text.encode('utf-8'))
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, answered_bytes_per_hop=size + 1))
    second = reader.call('context')  # still below the budget before it is answered
    assert isinstance(second, GitReadAnswer)
    assert reader.answered_bytes == size + len(second.text.encode('utf-8')) > size + 1
    refused = reader.call('context')
    assert isinstance(refused, GitReadRefusal) and refused.code == git_read.BUDGET_EXHAUSTED
    assert reader.calls == 2


def test_context_answer_has_provenance_and_no_git(tmp_path, monkeypatch):
    reader, calls = fake_reader(tmp_path, monkeypatch)
    answer = reader.call('context')
    data = json.loads(answer.text)
    assert data['provenance'] == {'repository': 'reference', 'invocation': 'RUN-1/H001/INV-1',
                                  'object_format': 'sha1', 'revisions': {'hop_base': HOP, 'run_baseline': BASE},
                                  'paths': []}
    assert data['data']['tools'] == list(TOOLS) and data['data']['limits']['answer_chars'] == 32_000
    assert calls == []


# -- TI-10: start checks -----------------------------------------------------

def _start_fakes(monkeypatch, the_grant, **answers):
    """Start with fake executables and a fake Git; ``answers`` override the
    healthy reply per first argument."""
    monkeypatch.setattr(git_read, '_find_executable',
                        lambda name: {'bwrap': '/usr/bin/bwrap', 'git': '/usr/bin/git'}[name])
    seen: list = []
    healthy = {
        'version': ok(b'git version 2.47.3\n'),
        'rev-parse-facts': ok(f'{the_grant.git_dir}\n{the_grant.common_dir}\nsha1\n'.encode()),
        'rev-parse-head': ok(f'{the_grant.hop_base}\n'.encode()),
        'symbolic-ref': ok(b'refs/heads/wfc/run\n'),
    }
    healthy.update(answers)

    def run(view, args):
        seen.append(tuple(args))
        key = args[0]
        if key == 'rev-parse':
            key = 'rev-parse-facts' if '--absolute-git-dir' in args else 'rev-parse-head'
        return healthy[key]

    monkeypatch.setattr(git_read, '_run_git', run)
    return seen


def test_a_healthy_start_runs_the_lazy_fetch_option_and_reads_the_facts(tmp_path, monkeypatch):
    the_grant = grant(tmp_path)
    seen = _start_fakes(monkeypatch, the_grant)
    reader = git_read.start(the_grant)
    assert seen[0] == ('version',)
    argv = git_read._confined_argv(reader.view, 3, ['version'])
    assert argv.index('--no-lazy-fetch') < argv.index('version')
    assert (reader.git_version, reader.object_format, reader.run_branch) == ('2.47.3', 'sha1', 'wfc/run')


@pytest.mark.parametrize('answers, code', [
    ({'version': ok(b'git version 2.44.2\n')}, git_read.GIT_TOO_OLD),
    ({'version': ok(b'git version 1.99\n')}, git_read.GIT_TOO_OLD),
    ({'version': ok(b'not git\n')}, git_read.GIT_TOO_OLD),
    ({'version': ok(b'', 129, b'unknown option: --no-lazy-fetch\nusage: git ...')}, git_read.NO_LAZY_FETCH_UNSUPPORTED),
    ({'rev-parse-facts': ok(b'/elsewhere/.git\n/elsewhere/.git\nsha1\n')}, git_read.ASSOCIATION_MISMATCH),
    ({'rev-parse-facts': ok(b'', 128, b'fatal: not a git repository')}, git_read.ASSOCIATION_MISMATCH),
    ({'rev-parse-head': ok(('c' * 40 + '\n').encode())}, git_read.HEAD_MISMATCH),
    ({'rev-parse-head': ok(b'', 1)}, git_read.HEAD_MISMATCH),
])
def test_each_failed_start_check_refuses_by_name(tmp_path, monkeypatch, answers, code):
    the_grant = grant(tmp_path)
    _start_fakes(monkeypatch, the_grant, **answers)
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == code


def test_object_format_mismatch_refuses(tmp_path, monkeypatch):
    the_grant = grant(tmp_path)
    _start_fakes(monkeypatch, the_grant,
                 **{'rev-parse-facts': ok(f'{the_grant.git_dir}\n{the_grant.common_dir}\nsha256\n'.encode())})
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.INVALID_GRANT


def test_alternates_refuse_the_start(tmp_path, monkeypatch):
    the_grant = grant(tmp_path)
    seen = _start_fakes(monkeypatch, the_grant)
    (Path(the_grant.common_dir) / 'objects' / 'info' / 'alternates').write_text('/elsewhere/objects\n')
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.ALTERNATES_PRESENT and seen == []


@pytest.mark.parametrize('shape', ['missing', 'symlink', 'directory', 'read-only'])
def test_a_missing_or_unusable_call_log_refuses_the_start(tmp_path, monkeypatch, shape):
    the_grant = grant(tmp_path)
    log = Path(the_grant.call_log)
    log.unlink()
    if shape == 'symlink':
        (tmp_path / 'real.jsonl').touch()
        log.symlink_to(tmp_path / 'real.jsonl')
    elif shape == 'directory':
        log.mkdir()
    elif shape == 'read-only':
        log.touch()
        log.chmod(0o400)
    seen = _start_fakes(monkeypatch, the_grant)
    if shape == 'read-only' and os.access(log, os.W_OK):
        pytest.skip('the test runs with a privilege that ignores file modes')
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.CALL_LOG_UNAVAILABLE and seen == []
    assert not (shape == 'missing' and log.exists())


def test_missing_executables_refuse_the_start(tmp_path, monkeypatch):
    the_grant = grant(tmp_path)
    monkeypatch.setattr(git_read, '_EXECUTABLE_SEARCH_PATH', str(tmp_path / 'empty-bin'))
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.CONFINEMENT_UNAVAILABLE
    monkeypatch.setattr(git_read, '_find_executable', lambda name: '/usr/bin/bwrap' if name == 'bwrap' else None)
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.GIT_UNAVAILABLE


def test_a_git_outside_the_generated_system_view_refuses_the_start(tmp_path, monkeypatch):
    the_grant = grant(tmp_path)
    monkeypatch.setattr(git_read, '_find_executable',
                        lambda name: '/usr/bin/bwrap' if name == 'bwrap' else str(tmp_path / 'git'))
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.GIT_UNAVAILABLE


@pytest.mark.parametrize('git_dir, common_dir', [
    ('/usr/lib', '/usr'), ('/proc/self', '/proc'),
])
def test_git_directories_overlapping_the_git_view_refuse_the_start(tmp_path, monkeypatch, git_dir, common_dir):
    the_grant = grant(tmp_path, git_dir=git_dir, common_dir=common_dir)
    _start_fakes(monkeypatch, the_grant)
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.INVALID_GRANT


def test_a_git_directory_outside_the_common_directory_refuses_the_start(tmp_path, monkeypatch):
    other = tmp_path / 'other.git'
    other.mkdir()
    the_grant = grant(tmp_path, git_dir=str(other))
    _start_fakes(monkeypatch, the_grant)
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.INVALID_GRANT
