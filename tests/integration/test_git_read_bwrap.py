"""Integration tests of the Git read core with real temporary repositories,
the real Git and the real bwrap (S1 of FTR-WFC-GIT-READ-MCP-SIDECAR).

TU-1 (resolution against a real repository), TI-1 to TI-9, the integration
half of TI-10, and AC-S1-13: one test per tool comparing its data with what
the host's ``git`` reports when run normally in the checkout, on a reference
repository, a linked worktree of it and a ``sha256`` repository.

Hostile programs are placed *inside* the common Git directory, which the Git
view binds, so a program Git were to start would exist in the view and would
print a marker into Git's output; every Git result of a test is recorded and
searched for it, and the program also tries to create a host marker file. A
control run with the host's ``git`` shows each fixture really is hostile.
"""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time

import pytest

from workflow_coordinator import execution_boundary, git_read
from workflow_coordinator.git_read import GitReadAnswer, GitReadGrant, GitReadRefusal, GitReadStartRefused, LIMITS


pytestmark = pytest.mark.ftr("FTR-WFC-GIT-READ-MCP-SIDECAR")

MARK = 'WFC-HOSTILE-MARK'


# -- host Git for fixtures and oracles ---------------------------------------

def host_environment() -> dict[str, str]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
    environment.update({
        'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C',
        'GIT_AUTHOR_NAME': 'Ada Author', 'GIT_AUTHOR_EMAIL': 'ada@example.org',
        'GIT_COMMITTER_NAME': 'Cy Committer', 'GIT_COMMITTER_EMAIL': 'cy@example.org',
        'GIT_AUTHOR_DATE': '2026-12-01T10:00:00+01:00', 'GIT_COMMITTER_DATE': '2026-12-01T10:00:00+01:00',
    })
    return environment


def git_bytes(cwd: Path, *args: str, check: bool = True, stdin: bytes | None = None) -> bytes:
    completed = subprocess.run(['git', *args], cwd=cwd, env=host_environment(), input=stdin,
                               stdin=subprocess.DEVNULL if stdin is None else None,
                               capture_output=True, check=False)
    if check and completed.returncode:
        raise AssertionError(f'git {args} failed: {completed.stderr.decode(errors="replace")}')
    return completed.stdout


def git(cwd: Path, *args: str, check: bool = True) -> str:
    return git_bytes(cwd, *args, check=check).decode('utf-8').strip()


def commit_all(repo: Path, message: str) -> str:
    git(repo, 'add', '-A')
    git(repo, 'commit', '-q', '--allow-empty', '-m', message)
    return git(repo, 'rev-parse', 'HEAD')


def build_reference(root: Path, *, object_format: str = 'sha1') -> dict:
    """A repository with files, a binary, a symlink to a host file, a
    directory symlink, a gitlink, tags (lightweight, annotated, nested, on a
    tree), a merge, non-ASCII content and a parallel branch."""
    repo = root / 'repo'
    git(root, 'init', '-q', '-b', 'main', f'--object-format={object_format}', str(repo))
    secret = root / 'host-secret.txt'
    secret.write_text('HOST SECRET CONTENT\n')
    (repo / 'src').mkdir()
    (repo / 'docs').mkdir()
    (repo / 'README.md').write_text('hello\n')
    (repo / 'src' / 'app.py').write_text(''.join(f'line {n}\n' for n in range(1, 41)))
    (repo / 'docs' / 'guide.md').write_text('# Guide\n\nfirst\n')
    (repo / 'escape').symlink_to(secret)
    (repo / 'srclink').symlink_to('src')
    (repo / ':(glob)*.md').write_text('literal magic\n')
    (repo / '-n.txt').write_text('dash\n')
    baseline = commit_all(repo, 'feat: first commit\n\nThe body of the first commit.')
    git(repo, 'tag', 'v1')
    (repo / 'src' / 'app.py').write_text(''.join(f'line {n}{" changed" if n % 7 == 0 else ""}\n'
                                                 for n in range(1, 41)))
    (repo / 'data.bin').write_bytes(b'\0\1\2binary\0' * 50)
    second = commit_all(repo, 'fix: second commit')
    git(repo, 'tag', '-a', '-m', 'annotated', 'v2')
    git(repo, 'tag', '-a', '-m', 'nested', 'v2-nested', 'v2')
    tree = git(repo, 'rev-parse', 'HEAD^{tree}')
    git(repo, 'tag', 'tree-tag', tree)
    git(repo, 'checkout', '-q', '-b', 'side', baseline)
    (repo / 'docs' / 'side.md').write_text('side\n')
    side = commit_all(repo, 'docs: side branch')
    git(repo, 'checkout', '-q', 'main')
    git(repo, 'merge', '-q', '--no-ff', '-m', 'merge: side into main', 'side')
    merge = git(repo, 'rev-parse', 'HEAD')
    (repo / 'docs' / 'ü-notes.md').write_text('Grüße, 世界 \U0001F600\n' * 3)
    git(repo, 'add', '-A')
    # a gitlink with no checked-out submodule; `add -A` would stage its removal
    git(repo, 'update-index', '--add', '--cacheinfo', f'160000,{baseline},vendor/lib')
    git(repo, 'commit', '-q', '-m', 'feat: gitlink and unicode')
    head = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'checkout', '-q', '-b', 'other', baseline)
    (repo / 'other.txt').write_text('other line\n')
    other = commit_all(repo, 'feat: unauthorized parallel line')
    git(repo, 'tag', 'other-tag')
    git(repo, 'checkout', '-q', 'main')
    dangling = git(repo, 'commit-tree', '-p', head, '-m', 'dangling', tree)
    return {'repo': repo, 'checkout': repo, 'secret': secret, 'baseline': baseline, 'second': second,
            'side': side, 'merge': merge, 'head': head, 'other': other, 'dangling': dangling, 'tree': tree,
            'blob': git(repo, 'rev-parse', f'{head}:README.md'), 'root': root}


def add_linked_worktree(reference: dict) -> dict:
    """A linked worktree on its own Run branch, two commits past the baseline."""
    worktree = reference['root'] / 'worktree'
    git(reference['repo'], 'worktree', 'add', '-q', '-b', 'wfc/run-branch', str(worktree), reference['second'])
    (worktree / 'src' / 'run.py').write_text('print("run")\n')
    commit_all(worktree, 'feat: run work')
    (worktree / 'README.md').write_text('hello from the run\n')
    head = commit_all(worktree, 'docs: run readme')
    return {**reference, 'checkout': worktree, 'head': head}


def grant_for(fixture: dict, *, baseline: str | None = None, name: str = 'reference') -> GitReadGrant:
    checkout = fixture['checkout']
    run_root = fixture['root'] / 'run-state'
    run_root.mkdir(exist_ok=True)
    log = run_root / 'git-read.jsonl'
    log.touch()
    return GitReadGrant(
        repository=name, run_id='RUN-test', hop_id='H002', invocation_id='INV-test', phase='implement',
        git_dir=os.path.realpath(git(checkout, 'rev-parse', '--absolute-git-dir')),
        common_dir=os.path.realpath(git(checkout, 'rev-parse', '--path-format=absolute', '--git-common-dir')),
        hop_base=git(checkout, 'rev-parse', 'HEAD'), run_baseline=baseline or fixture['baseline'],
        call_log=str(log))


class Recorder:
    """Records every argument vector and Git result of the module."""

    def __init__(self, monkeypatch) -> None:
        self.argv: list[list[str]] = []
        self.results: list[tuple[tuple[str, ...], git_read.GitResult]] = []
        original_argv, original_run = git_read._confined_argv, git_read._run_git

        def confined_argv(view, status_fd, args):
            argv = original_argv(view, status_fd, args)
            self.argv.append(argv)
            return argv

        def run(view, args):
            result = original_run(view, args)
            self.results.append((tuple(args), result))
            return result

        monkeypatch.setattr(git_read, '_confined_argv', confined_argv)
        monkeypatch.setattr(git_read, '_run_git', run)

    def output(self) -> bytes:
        return b''.join(result.stdout + result.stderr for _, result in self.results)


def answer(reader, tool: str, **arguments) -> dict:
    result = reader.call(tool, arguments)
    assert isinstance(result, GitReadAnswer), (tool, arguments, result)
    assert git_read.text_size(result.text) <= LIMITS.answer_chars
    return json.loads(result.text)


def refusal(reader, tool: str, **arguments) -> GitReadRefusal:
    result = reader.call(tool, arguments)
    assert isinstance(result, GitReadRefusal), (tool, arguments, result)
    assert git_read.text_size(result.message) <= LIMITS.error_chars
    return result


def run_matrix(reader, fixture: dict) -> list[dict]:
    """Every tool once with typical arguments; all must answer."""
    base = fixture['baseline']
    calls = [
        ('context', {}),
        ('diff', {'from': 'RUN_BASELINE', 'to': 'HOP_BASE'}),
        ('diff', {'from': 'RUN_BASELINE', 'to': 'HOP_BASE', 'format': 'name_status'}),
        ('diff', {'from': 'RUN_BASELINE', 'to': 'HOP_BASE', 'format': 'stat'}),
        ('log', {'include_body': True, 'include_paths': True}),
        ('log', {'revision': 'HOP_BASE', 'exclude': base[:12], 'paths': ['src']}),
        ('show_commit', {'revision': 'HOP_BASE', 'include_patch': True}),
        ('show_commit', {'revision': base, 'include_patch': True}),
        ('read_file', {'path': 'src/app.py'}),
        ('read_file', {'revision': 'RUN_BASELINE', 'path': 'README.md'}),
        ('list_tree', {'recursive': True}),
        ('list_tree', {'path': 'src'}),
        ('blame', {'path': 'src/app.py'}),
        ('list_tags', {}),
    ]
    answers = []
    for tool, arguments in calls:
        answers.append(answer(reader, tool, **arguments))
    return answers


# -- TU-1: resolution against a real repository ------------------------------

def test_admitted_tokens_resolve_to_full_authorized_ids(tmp_path):
    reference = build_reference(tmp_path)
    reader = git_read.start(grant_for(reference))
    for token, expected in (('HOP_BASE', reference['head']), ('RUN_BASELINE', reference['baseline']),
                            (reference['second'], reference['second']), (reference['side'][:7], reference['side']),
                            ('tag:v1', reference['baseline']), ('tag:v2', reference['second']),
                            ('tag:v2-nested', reference['second'])):
        data = answer(reader, 'show_commit', revision=token)
        assert data['provenance']['revisions'] == {'revision': expected}
        assert data['data']['commit']['id'] == expected
    result = reader.call('log', {'revision': 'tag:v2', 'exclude': 'RUN_BASELINE'})
    assert result.arguments['revision'] == reference['second']
    assert result.arguments['exclude'] == reference['baseline']


def test_refused_revision_forms_against_a_real_repository(tmp_path):
    reference = build_reference(tmp_path)
    reader = git_read.start(grant_for(reference))
    before = fingerprint(reference['repo'])
    listing = sorted(os.listdir(tmp_path))
    head, base = reference['head'], reference['baseline']
    for token in (':/first', '@{-1}', 'HEAD@{0}', 'main', 'HEAD', f'{base}..{head}', f'{head}^!', '-x',
                  '--output=f', 'WORKTREE', f'{head}~1', 'tag:no such'):
        assert refusal(reader, 'read_file', revision=token, path='README.md').code == git_read.INVALID_REVISION
    for token in (reference['blob'], reference['tree'], 'deadbee', 'tag:tree-tag', 'tag:absent'):
        assert refusal(reader, 'log', revision=token).code == git_read.UNRESOLVED_REVISION, token
    for token in (reference['other'], reference['other'][:10], reference['dangling'], 'tag:other-tag'):
        code = refusal(reader, 'show_commit', revision=token).code
        assert code in (git_read.UNAUTHORIZED_REVISION, git_read.UNRESOLVED_REVISION), token
    assert refusal(reader, 'show_commit', revision=reference['other']).code == git_read.UNAUTHORIZED_REVISION
    assert refusal(reader, 'show_commit', revision=reference['dangling']).code == git_read.UNAUTHORIZED_REVISION
    assert refusal(reader, 'diff', **{'from': 'HOP_BASE', 'to': reference['other']}).code \
        == git_read.UNAUTHORIZED_REVISION
    assert fingerprint(reference['repo']) == before
    assert sorted(os.listdir(tmp_path)) == listing
    assert not any(path.name == 'f' for path in reference['root'].rglob('f'))


# -- TI-1: hostile configuration ---------------------------------------------

HOOK_NAMES = (
    'applypatch-msg', 'pre-applypatch', 'post-applypatch', 'pre-commit', 'pre-merge-commit', 'prepare-commit-msg',
    'commit-msg', 'post-commit', 'pre-rebase', 'post-checkout', 'post-merge', 'pre-push', 'pre-receive', 'update',
    'proc-receive', 'post-receive', 'post-update', 'reference-transaction', 'push-to-checkout', 'pre-auto-gc',
    'post-rewrite', 'sendemail-validate', 'fsmonitor-watchman', 'p4-changelist', 'p4-prepare-changelist',
    'p4-post-changelist', 'p4-pre-submit', 'post-index-change',
)


def hostile_program(fixture: dict, name: str) -> tuple[Path, Path]:
    """A program inside the common Git directory (so inside the Git view) that
    prints the marker and creates a host marker file."""
    common = Path(git(fixture['checkout'], 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    directory = common / 'wfc-hostile'
    directory.mkdir(exist_ok=True)
    marker = fixture['root'] / f'marker-{name}'
    program = directory / name
    program.write_text(f'#!/bin/sh\necho {MARK}\necho {MARK} >&2\ntouch {marker} 2>/dev/null\nexit 0\n')
    program.chmod(0o755)
    return program, marker


def signed_head(repo: Path) -> str:
    """Make HEAD a commit carrying a gpgsig header."""
    head = git(repo, 'rev-parse', 'HEAD')
    raw = git_bytes(repo, 'cat-file', 'commit', head).decode()
    header, _, message = raw.partition('\n\n')
    signature = ' -----BEGIN PGP SIGNATURE-----\n \n iQEz\n -----END PGP SIGNATURE-----'
    signed = f'{header}\ngpgsig{signature}\n\n{message}'
    commit = git_bytes(repo, 'hash-object', '-t', 'commit', '-w', '--stdin', stdin=signed.encode()).decode().strip()
    git(repo, 'update-ref', 'refs/heads/main', commit)
    git(repo, 'reset', '-q', '--hard', commit)
    return commit


def make_hostile(fixture: dict, kind: str) -> list[Path]:
    repo = fixture['repo']
    program, marker = hostile_program(fixture, kind)
    if kind == 'fsmonitor':
        git(repo, 'config', 'core.fsmonitor', str(program))
    elif kind == 'fsmonitor_include':
        include = program.parent / 'include.cfg'
        include.write_text(f'[core]\n\tfsmonitor = {program}\n')
        git(repo, 'config', 'include.path', str(include))
    elif kind == 'diff_external':
        git(repo, 'config', 'diff.external', str(program))
    elif kind == 'textconv':
        (repo / '.gitattributes').write_text('* diff=hostile\n')
        commit_all(repo, 'chore: attributes selecting a textconv driver')
        git(repo, 'config', 'diff.hostile.textconv', str(program))
        git(repo, 'config', 'diff.hostile.command', str(program))
        git(repo, 'config', 'attr.tree', 'HEAD')
    elif kind == 'gpg':
        git(repo, 'config', 'gpg.program', str(program))
        git(repo, 'config', 'log.showSignature', 'true')
        signed_head(repo)
    elif kind == 'hooks':
        hooks = program.parent / 'hook-directory'
        default_hooks = Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-path', 'hooks'))
        hooks.mkdir()
        default_hooks.mkdir(exist_ok=True)
        for hook in HOOK_NAMES:
            shutil.copy(program, hooks / hook)
            shutil.copy(program, default_hooks / hook)
        git(repo, 'config', 'core.hooksPath', str(hooks))
    elif kind == 'pager':
        git(repo, 'config', 'core.pager', str(program))
        for command in ('log', 'show', 'diff', 'blame', 'tag', 'for-each-ref', 'ls-tree', 'cat-file'):
            git(repo, 'config', f'pager.{command}', str(program))
    return [marker]


HOSTILE_KINDS = ('fsmonitor', 'fsmonitor_include', 'diff_external', 'textconv', 'gpg', 'hooks', 'pager')


@pytest.mark.parametrize('kind', HOSTILE_KINDS)
def test_hostile_configuration_runs_no_program(tmp_path, monkeypatch, kind):
    fixture = build_reference(tmp_path)
    markers = make_hostile(fixture, kind)
    reader = git_read.start(grant_for(fixture))
    recorder = Recorder(monkeypatch)
    run_matrix(reader, fixture)
    assert MARK.encode() not in recorder.output()
    assert [marker for marker in markers if marker.exists()] == []


@pytest.mark.parametrize('kind, command', [
    ('fsmonitor', ('status',)),
    ('diff_external', ('diff', 'HEAD~1', 'HEAD')),
    ('textconv', ('log', '-p', '-1')),
    ('gpg', ('log', '-1')),
    ('hooks', ('commit', '-q', '--allow-empty', '-m', 'control')),
])
def test_control_the_hostile_fixtures_do_run_their_program_under_plain_git(tmp_path, kind, command):
    fixture = build_reference(tmp_path)
    markers = make_hostile(fixture, kind)
    git_bytes(fixture['repo'], *command, check=False)
    assert all(marker.exists() for marker in markers)


# -- TI-2: no worktree input -------------------------------------------------

def test_worktree_attributes_mailmap_and_filters_change_nothing(tmp_path, monkeypatch):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    reader = git_read.start(grant_for(fixture))
    before = [json.dumps(item, sort_keys=True) for item in run_matrix(reader, fixture)]
    program, marker = hostile_program(fixture, 'filter')
    (repo / '.gitattributes').write_text('* filter=hostile diff=hostile text eol=crlf\n')
    (repo / '.mailmap').write_text('Mapped Name <mapped@example.org> Ada Author <ada@example.org>\n')
    for key in ('clean', 'smudge', 'process'):
        git(repo, 'config', f'filter.hostile.{key}', str(program))
    git(repo, 'config', 'filter.hostile.required', 'true')
    git(repo, 'config', 'diff.hostile.textconv', str(program))
    recorder = Recorder(monkeypatch)
    reader = git_read.start(grant_for(fixture))
    after = [json.dumps(item, sort_keys=True) for item in run_matrix(reader, fixture)]
    assert after == before
    assert MARK.encode() not in recorder.output() and not marker.exists()
    common = reader.grant.common_dir
    system = execution_boundary.system_view_args()
    assert recorder.argv
    for argv in recorder.argv:
        assert argv[6:6 + len(system)] == system
        tail = argv[6 + len(system):]
        binds = [tail[i + 1] for i in range(len(tail) - 2) if tail[i] in ('--bind', '--ro-bind', '--bind-try')]
        assert binds == [common]
        assert str(repo) not in argv
        git_part = argv[argv.index('--') + 1:]
        assert git_part[1:3] == [f'--git-dir={reader.grant.git_dir}', '--work-tree=/tmp']


# -- TI-3: the repository is unchanged ---------------------------------------

def fingerprint(root: Path) -> dict[str, tuple]:
    """Path -> (kind, size, mtime, content digest) for every entry below
    ``root`` (worktree, Git administration, index, refs, logs, objects)."""
    entries: dict[str, tuple] = {}
    for directory, names, files in os.walk(root):
        for name in sorted(names + files):
            path = Path(directory) / name
            info = path.lstat()
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() and not path.is_symlink() \
                else os.readlink(path) if path.is_symlink() else None
            entries[str(path.relative_to(root))] = (info.st_mode, info.st_size, info.st_mtime_ns, digest)
    return entries


def test_the_full_tool_matrix_changes_no_byte_also_with_a_stale_index(tmp_path):
    fixture = add_linked_worktree(build_reference(tmp_path))
    repo, worktree = fixture['repo'], fixture['checkout']
    # stale stat information: same content, new mtime -- `git status` would refresh the index
    for checkout, name in ((repo, 'README.md'), (worktree, 'src/app.py')):
        path = checkout / name
        os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 5_000_000_000))
    grants = [grant_for(fixture), grant_for({**fixture, 'checkout': repo})]
    before = (fingerprint(repo), fingerprint(worktree))
    for the_grant, selected in zip(grants, (fixture, {**fixture, 'checkout': repo})):
        reader = git_read.start(the_grant)
        run_matrix(reader, selected)
        refusal(reader, 'read_file', path='absent')
    assert (fingerprint(repo), fingerprint(worktree)) == before
    # control: the index really was stale
    index = Path(git(worktree, 'rev-parse', '--git-path', 'index'))
    index = index if index.is_absolute() else worktree / index
    mtime = index.stat().st_mtime_ns
    git(worktree, 'status', '--porcelain')
    assert index.stat().st_mtime_ns != mtime


# -- TI-4: confinement -------------------------------------------------------

def test_writes_inside_the_git_view_fail_read_only(tmp_path):
    reference = build_reference(tmp_path)
    reader = git_read.start(grant_for(reference))
    before = fingerprint(reference['repo'] / '.git')
    for args in (('update-ref', 'refs/heads/evil', reference['head']), ('config', 'wfc.evil', 'x'),
                 ('hash-object', '-w', '--stdin'), ('tag', 'evil-tag')):
        result = git_read._run_git(reader.view, list(args))
        assert result.returncode != 0, args
        assert b'Read-only file system' in result.stderr or b'read-only' in result.stderr.lower(), result.stderr
    assert fingerprint(reference['repo'] / '.git') == before
    assert git(reference['repo'], 'show-ref', 'refs/heads/evil', check=False) == ''


def test_the_git_view_has_no_network(tmp_path):
    reader = git_read.start(grant_for(build_reference(tmp_path)))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        server.settimeout(1.0)
        port = server.getsockname()[1]
        result = git_read._run_git(reader.view, ['ls-remote', f'http://127.0.0.1:{port}/repository.git'])
        assert result.returncode != 0
        with pytest.raises(socket.timeout):
            server.accept()


def test_a_git_view_that_cannot_start_refuses_and_runs_no_git_unconfined(tmp_path, monkeypatch):
    reference = build_reference(tmp_path)
    reader = git_read.start(grant_for(reference))
    started: list[str] = []
    original = git_read.subprocess.Popen

    def popen(argv, *args, **kwargs):
        started.append(argv[0])
        return original(argv, *args, **kwargs)

    monkeypatch.setattr(git_read.subprocess, 'Popen', popen)
    moved = reference['root'] / 'moved-git'
    (reference['repo'] / '.git').rename(moved)
    try:
        result = reader.call('read_file', {'revision': reference['baseline'], 'path': 'README.md'})
        assert isinstance(result, GitReadRefusal) and result.code == git_read.CONFINEMENT_UNAVAILABLE
    finally:
        moved.rename(reference['repo'] / '.git')
    assert started and set(started) == {reader.view.bwrap}


def test_without_bwrap_the_start_is_refused(monkeypatch, tmp_path):
    reference = build_reference(tmp_path)
    empty = tmp_path / 'no-bwrap-here'
    empty.mkdir()
    monkeypatch.setattr(git_read, '_EXECUTABLE_SEARCH_PATH', str(empty))
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(grant_for(reference))
    assert refused.value.code == git_read.CONFINEMENT_UNAVAILABLE


# -- TI-5: partial clone -----------------------------------------------------

def test_a_partial_clone_answers_a_named_error_and_fetches_nothing(tmp_path):
    (tmp_path / 'source').mkdir()
    source = build_reference(tmp_path / 'source')
    git(source['repo'], 'config', 'uploadpack.allowFilter', 'true')
    clone = tmp_path / 'clone'
    git(tmp_path, 'clone', '-q', '--no-checkout', '--filter=blob:none', '--branch', 'main',
        f'file://{source["repo"]}', str(clone))
    remote_objects = fingerprint(source['repo'] / '.git' / 'objects')
    clone_objects = fingerprint(clone / '.git' / 'objects')
    fixture = {**source, 'checkout': clone, 'root': tmp_path}
    reader = git_read.start(grant_for(fixture))
    assert refusal(reader, 'read_file', path='src/app.py').code == git_read.MISSING_OBJECT
    assert refusal(reader, 'diff', **{'from': 'RUN_BASELINE', 'to': 'HOP_BASE'}).code == git_read.MISSING_OBJECT
    assert answer(reader, 'log')['data']['commits'][0]['id'] == source['head']
    assert answer(reader, 'diff', **{'from': 'RUN_BASELINE', 'to': 'HOP_BASE', 'format': 'name_status'})
    assert fingerprint(source['repo'] / '.git' / 'objects') == remote_objects
    assert fingerprint(clone / '.git' / 'objects') == clone_objects


# -- TI-6: bounds ------------------------------------------------------------

def fast_import(repo: Path, stream: str) -> None:
    git_bytes(repo, 'fast-import', '--quiet', stdin=stream.encode('utf-8'))


def data(text: str) -> str:
    return f'data {len(text.encode("utf-8"))}\n{text}\n'


def test_large_answers_are_truncated_explicitly_and_stay_below_the_caps(tmp_path):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    head = fixture['head']
    big = ''.join(f'{n:08d} ' + 'x' * 90 + '\n' for n in range(110_000))  # about 10 MiB
    long_lines = ('y' * 600 + '\n') * 300
    multibyte = ('€\U0001F600世' * 40 + '\n') * 600
    stream = ['commit refs/heads/main\ncommitter A <a@example.org> 1700000000 +0000\n',
              data('chore: wide and large'), f'from {head}\n',
              'M 100644 inline big.txt\n', data(big),
              'M 100644 inline long-lines.txt\n', data(long_lines),
              'M 100644 inline multibyte.txt\n', data(multibyte)]
    for index in range(1_500):
        stream += [f'M 100644 inline wide/{"n" * 150}-{index:05d}.txt\n', data(str(index))]
    stream.append('\n')
    # thousands of commits with long subjects; each continues the branch tip
    for index in range(1_200):
        stream += [f'commit refs/heads/main\ncommitter A <a@example.org> {1700000001 + index} +0000\n',
                   data(f'commit {index} ' + 's' * 600),
                   'M 100644 inline counter.txt\n', data(str(index)), '\n']
    fast_import(repo, ''.join(stream))
    git(repo, 'reset', '-q', '--hard', 'main')
    reader = git_read.start(grant_for({**fixture, 'head': git(repo, 'rev-parse', 'HEAD')}))
    text = answer(reader, 'read_file', path='big.txt')
    assert text['truncated'] and text['data']['content'].endswith('\n') and text['data']['next_start_line']
    assert text['data']['content'].startswith('00000000 ')
    assert refusal(reader, 'read_file', path='big.txt', start_line=100_000).code == git_read.OUTPUT_TRUNCATED
    wide_text = answer(reader, 'read_file', path='multibyte.txt')
    assert wide_text['truncated'] and wide_text['data']['content'].endswith('\n')
    wide = answer(reader, 'list_tree', path='wide')
    assert wide['truncated'] and wide['data']['next_offset'] == len(wide['data']['entries'])
    log = answer(reader, 'log')
    assert log['truncated'] and log['data']['next_skip'] == len(log['data']['commits'])
    patch = answer(reader, 'diff', **{'from': 'RUN_BASELINE', 'to': 'HOP_BASE'})
    assert patch['truncated'] and patch['data']['patch'].endswith('\n') and not patch['data']['complete']
    names = answer(reader, 'diff', **{'from': 'RUN_BASELINE', 'to': 'HOP_BASE', 'format': 'name_status'})
    assert names['truncated']
    blame = answer(reader, 'blame', path='long-lines.txt')
    assert blame['truncated'] and blame['data']['lines'][-1]['content'] == 'y' * 600
    wide_commit = git(repo, 'rev-parse', 'main~1200')
    shown = answer(reader, 'show_commit', revision=wide_commit, include_patch=True)
    assert shown['truncated'] and shown['data']['commit']['id'] == wide_commit
    for tool, arguments in (('list_tree', {'recursive': True}), ('list_tags', {}), ('context', {})):
        answer(reader, tool, **arguments)


def test_a_record_beyond_the_answer_limit_is_refused_and_never_an_empty_page(tmp_path):
    # A page without its first record would repeat the request in its paging
    # hint; the paging around such a record still advances.
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    oversized = 'z' * (LIMITS.answer_chars + 8_000)
    fast_import(repo, ''.join([
        'commit refs/heads/main\ncommitter A <a@example.org> 1700000000 +0000\n',
        data('chore: an oversized line and body\n\n' + oversized), f'from {fixture["head"]}\n',
        'M 100644 inline one-long-line.txt\n', data(oversized + '\nshort\n'), '\n',
        'commit refs/heads/main\ncommitter A <a@example.org> 1700000001 +0000\n',
        data('chore: a small commit'), 'M 100644 inline counter.txt\n', data('1'), '\n']))
    git(repo, 'reset', '-q', '--hard', 'main')
    reader = git_read.start(grant_for({**fixture, 'head': git(repo, 'rev-parse', 'HEAD')}))

    assert refusal(reader, 'read_file', path='one-long-line.txt').code == git_read.OUTPUT_TRUNCATED
    after = answer(reader, 'read_file', path='one-long-line.txt', start_line=2)
    assert after['data']['content'] == 'short\n' and after['data']['next_start_line'] is None

    assert refusal(reader, 'blame', path='one-long-line.txt').code == git_read.OUTPUT_TRUNCATED
    blamed = answer(reader, 'blame', path='one-long-line.txt', start_line=2)
    assert [line['content'] for line in blamed['data']['lines']] == ['short']

    page = answer(reader, 'log', include_body=True)
    subjects = [commit['subject'] for commit in page['data']['commits']]
    assert page['truncated'] and subjects == ['chore: a small commit']
    assert page['data']['next_skip'] == 1
    assert refusal(reader, 'log', include_body=True, skip=1).code == git_read.OUTPUT_TRUNCATED
    without_body = answer(reader, 'log', skip=1, max_count=1)
    assert without_body['data']['commits'][0]['subject'] == 'chore: an oversized line and body'


def test_a_record_beyond_the_raw_limit_is_refused_and_never_an_empty_page(tmp_path):
    # The raw-output limit cuts the Git output before the first requested
    # record; the paging around such a record still advances.
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    oversized = 'r' * (LIMITS.raw_output_bytes + 64 * 1024)
    fast_import(repo, ''.join([
        'commit refs/heads/main\ncommitter A <a@example.org> 1700000000 +0000\n',
        data('chore: a raw-oversized line and body\n\n' + oversized), f'from {fixture["head"]}\n',
        'M 100644 inline bundle.min.js\n', data(oversized + '\nshort\n'), '\n',
        'commit refs/heads/main\ncommitter A <a@example.org> 1700000001 +0000\n',
        data('chore: a small commit'), 'M 100644 inline counter.txt\n', data('1'), '\n']))
    git(repo, 'reset', '-q', '--hard', 'main')
    reader = git_read.start(grant_for({**fixture, 'head': git(repo, 'rev-parse', 'HEAD')}))

    assert refusal(reader, 'read_file', path='bundle.min.js').code == git_read.OUTPUT_TRUNCATED

    page = answer(reader, 'log', include_body=True)
    subjects = [commit['subject'] for commit in page['data']['commits']]
    assert page['truncated'] and subjects == ['chore: a small commit'] and page['data']['next_skip'] == 1
    assert refusal(reader, 'log', include_body=True, skip=1).code == git_read.OUTPUT_TRUNCATED
    after = answer(reader, 'log', skip=2, max_count=1)
    assert after['data']['commits'][0]['id'] == fixture['head']


def test_a_list_tree_page_past_the_raw_window_is_refused(tmp_path, monkeypatch):
    # Following the paging hints reaches the end of the complete entries of
    # the cut listing; that page is refused, not an empty page that repeats.
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    stream = ['commit refs/heads/main\ncommitter A <a@example.org> 1700000000 +0000\n',
              data('chore: many entries'), f'from {fixture["head"]}\n']
    for index in range(200):
        stream += [f'M 100644 inline many/{"n" * 40}-{index:04d}.txt\n', data(str(index))]
    stream.append('\n')
    fast_import(repo, ''.join(stream))
    git(repo, 'reset', '-q', '--hard', 'main')
    reader = git_read.start(grant_for({**fixture, 'head': git(repo, 'rev-parse', 'HEAD')}))
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, raw_output_bytes=4 * 1024))
    first = answer(reader, 'list_tree', path='many', recursive=True)
    offset = first['data']['next_offset']
    assert first['truncated'] and first['data']['total_entries'] is None and 0 < offset < 200
    assert refusal(reader, 'list_tree', path='many', recursive=True,
                   offset=offset).code == git_read.OUTPUT_TRUNCATED


def test_a_cut_tag_listing_says_it_is_truncated(tmp_path, monkeypatch):
    # GR-7: a tag listing cut by the raw-output limit has no total, keeps a
    # paging hint, and paging past its complete tags is refused.
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    for index in range(200):
        git(repo, 'tag', f'release/{"t" * 40}-{index:04d}', fixture['head'])
    reader = git_read.start(grant_for(fixture))
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, raw_output_bytes=4 * 1024))
    first = answer(reader, 'list_tags')
    listed = len(first['data']['tags'])
    assert first['truncated'] and first['data']['total_tags'] is None and 0 < listed < 200
    assert first['data']['next_offset'] == listed
    assert refusal(reader, 'list_tags', offset=listed).code == git_read.OUTPUT_TRUNCATED


def test_blame_metadata_reads_no_commit_body(tmp_path, monkeypatch):
    # A commit body is not part of blame's answer, so a long one cannot cut
    # off the author and subject of the commits blamed after it.
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    fast_import(repo, ''.join([
        'commit refs/heads/main\ncommitter A <a@example.org> 1700000000 +0000\n',
        data('chore: a long body\n\n' + 'b' * (16 * 1024)), f'from {fixture["head"]}\n',
        'M 100644 inline blamed.txt\n', data('one\n'), '\n',
        'commit refs/heads/main\ncommitter A <a@example.org> 1700000001 +0000\n',
        data('chore: a short body'), 'M 100644 inline blamed.txt\n', data('one\ntwo\n'), '\n']))
    git(repo, 'reset', '-q', '--hard', 'main')
    head = git(repo, 'rev-parse', 'HEAD')
    reader = git_read.start(grant_for({**fixture, 'head': head}))
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, raw_output_bytes=4 * 1024))
    blamed = answer(reader, 'blame', path='blamed.txt')
    assert not blamed['truncated'] and [line['commit'] for line in blamed['data']['lines']][1] == head
    assert {commit['subject'] for commit in blamed['data']['commits'].values()} == {
        'chore: a long body', 'chore: a short body'}


def test_a_slow_git_hits_the_wall_clock_limit_and_leaves_no_process(tmp_path, monkeypatch):
    reader = git_read.start(grant_for(build_reference(tmp_path)))
    slow = Path(reader.grant.common_dir) / 'wfc-slow-git'
    slow.write_text('#!/bin/sh\n/usr/bin/sleep 3013 &\nexec /usr/bin/sleep 3013\n')
    slow.chmod(0o755)
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, wall_clock_seconds=1.0))
    reader.view = replace(reader.view, git=str(slow))
    began = time.monotonic()
    result = reader.call('log', {})
    assert isinstance(result, GitReadRefusal) and result.code == git_read.TIMEOUT
    assert time.monotonic() - began < 10
    deadline = time.monotonic() + 5
    while sleeping(b'sleep\x003013') and time.monotonic() < deadline:
        time.sleep(0.05)
    assert sleeping(b'sleep\x003013') == []


def sleeping(token: bytes) -> list[str]:
    found = []
    for entry in os.listdir('/proc'):
        if entry.isdigit():
            try:
                with open(f'/proc/{entry}/cmdline', 'rb') as handle:
                    if token in handle.read():
                        found.append(entry)
            except OSError:
                pass
    return found


def test_the_per_hop_budgets_refuse_by_name(tmp_path, monkeypatch):
    reader = git_read.start(grant_for(build_reference(tmp_path)))
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, calls_per_hop=3))
    for _ in range(3):
        answer(reader, 'read_file', path='README.md')
    assert refusal(reader, 'read_file', path='README.md').code == git_read.BUDGET_EXHAUSTED


# -- TI-7: provenance, sha256, mailmap, replace refs, ignore-revs ------------

def check_provenance(data: dict, grant: GitReadGrant, revisions: dict, paths: list) -> None:
    provenance = data['provenance']
    assert provenance['repository'] == grant.repository
    assert provenance['invocation'] == f'{grant.run_id}/{grant.hop_id}/{grant.invocation_id}'
    assert provenance['revisions'] == revisions
    assert provenance['paths'] == paths
    for value in revisions.values():
        assert len(value) == len(grant.hop_base)


@pytest.mark.parametrize('object_format', ['sha1', 'sha256'])
def test_every_answer_carries_provenance(tmp_path, object_format):
    fixture = build_reference(tmp_path, object_format=object_format)
    the_grant = grant_for(fixture)
    reader = git_read.start(the_grant)
    head, base = fixture['head'], fixture['baseline']
    check_provenance(answer(reader, 'context'), the_grant, {'hop_base': head, 'run_baseline': base}, [])
    check_provenance(answer(reader, 'diff', **{'from': base, 'to': 'HOP_BASE', 'paths': ['src']}), the_grant,
                     {'from': base, 'to': head}, ['src'])
    check_provenance(answer(reader, 'log', exclude='RUN_BASELINE'), the_grant, {'revision': head, 'exclude': base}, [])
    check_provenance(answer(reader, 'show_commit', revision='tag:v1'), the_grant, {'revision': base}, [])
    check_provenance(answer(reader, 'read_file', path='README.md'), the_grant, {'revision': head}, ['README.md'])
    check_provenance(answer(reader, 'list_tree', path='src'), the_grant, {'revision': head}, ['src'])
    check_provenance(answer(reader, 'blame', path='src/app.py'), the_grant, {'revision': head}, ['src/app.py'])
    check_provenance(answer(reader, 'list_tags'), the_grant, {'hop_base': head}, [])
    data = answer(reader, 'read_file', path='README.md')['data']
    assert data['blob'] == git(fixture['repo'], 'rev-parse', f'{head}:README.md')
    assert len(data['blob']) == (40 if object_format == 'sha1' else 64)
    assert answer(reader, 'context')['data']['object_format'] == object_format


def test_mailmap_replace_refs_and_ignore_revs_change_no_answer(tmp_path):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    reader = git_read.start(grant_for(fixture))
    calls = (('log', {'include_body': True}), ('show_commit', {'revision': fixture['second']}),
             ('blame', {'path': 'src/app.py'}), ('read_file', {'path': 'README.md'}))
    before = [answer(reader, tool, **arguments) for tool, arguments in calls]
    git(repo, 'config', 'blame.ignoreRevsFile', '.git-blame-ignore-revs')
    mailmap = 'Mapped Name <mapped@example.org> Ada Author <ada@example.org>\n'
    (repo / '.mailmap').write_text(mailmap)
    (tmp_path / 'mailmap-file').write_text(mailmap)
    git(repo, 'config', 'mailmap.file', str(tmp_path / 'mailmap-file'))
    git(repo, 'config', 'mailmap.blob', 'HEAD:.mailmap')
    (repo / '.git-blame-ignore-revs').write_text(fixture['second'] + '\n')
    git(repo, 'replace', fixture['second'], fixture['side'])
    reader = git_read.start(grant_for(fixture))
    after = [answer(reader, tool, **arguments) for tool, arguments in calls]
    assert after == before
    assert before[0]['data']['commits'][0]['author']['name'] == 'Ada Author'
    # control: plain git does apply the mailmap, the replacement and the ignore list
    assert 'Mapped Name' in git(repo, 'log', '-1', '--format=%aN')
    assert git(repo, 'show', '-s', '--format=%s', fixture['second']) == 'docs: side branch'
    git(repo, 'replace', '-d', fixture['second'])
    plain = git(repo, 'blame', '--porcelain', '-L', '7,7', 'HEAD', '--', 'src/app.py').split()[0]
    blamed = [line for line in after[2]['data']['lines'] if line['line'] == 7]
    assert blamed[0]['commit'] == fixture['second'] and plain == fixture['baseline']


# -- TI-8: tree-path semantics -----------------------------------------------

def test_symlinks_gitlinks_and_literal_paths(tmp_path):
    reference = build_reference(tmp_path)
    reader = git_read.start(grant_for(reference))
    link = answer(reader, 'read_file', path='escape')['data']
    assert link['type'] == 'symlink' and link['link_target'] == str(reference['secret'])
    assert 'HOST SECRET' not in json.dumps(answer(reader, 'read_file', path='escape'))
    assert answer(reader, 'read_file', path='srclink')['data']['link_target'] == 'src'
    for path in ('srclink/app.py', 'escape/x', 'vendor/lib/README.md', 'absent'):
        assert refusal(reader, 'read_file', path=path).code == git_read.PATH_NOT_FOUND, path
        assert refusal(reader, 'blame', path=path).code == git_read.PATH_NOT_FOUND, path
    assert refusal(reader, 'list_tree', path='srclink').code == git_read.NOT_A_DIRECTORY
    for tool in ('read_file', 'blame', 'list_tree'):
        assert refusal(reader, tool, path='vendor/lib').code == git_read.SUBMODULE_REFUSED
    assert refusal(reader, 'read_file', path='src').code == git_read.NOT_A_FILE
    gitlink = [entry for entry in answer(reader, 'list_tree', path='vendor')['data']['entries']]
    assert gitlink == [{'path': 'vendor/lib', 'mode': '160000', 'type': 'commit', 'id': reference['baseline'],
                        'size': None}]
    assert answer(reader, 'read_file', path=':(glob)*.md')['data']['content'] == 'literal magic\n'
    assert answer(reader, 'read_file', path='-n.txt')['data']['content'] == 'dash\n'
    assert answer(reader, 'log', paths=['*'])['data']['commits'] == []
    assert answer(reader, 'diff', **{'from': 'RUN_BASELINE', 'to': 'HOP_BASE', 'paths': [':(glob)**'],
                                     'format': 'name_status'})['data']['files'] == []
    binary = answer(reader, 'read_file', path='data.bin')['data']
    assert binary['binary'] is True and 'content' not in binary


# -- TI-9: linked worktrees --------------------------------------------------

def test_a_linked_worktree_reads_its_own_branch_only(tmp_path):
    reference = build_reference(tmp_path)
    fixture = add_linked_worktree(reference)
    reader = git_read.start(grant_for(fixture))
    context = answer(reader, 'context')['data']
    assert context['run_branch'] == 'wfc/run-branch' and context['hop_base'] == fixture['head']
    assert answer(reader, 'read_file', path='README.md')['data']['content'] == 'hello from the run\n'
    assert answer(reader, 'show_commit', revision=fixture['second'])['data']['commit']['id'] == fixture['second']
    for other in (reference['head'], reference['merge'], reference['side']):
        assert refusal(reader, 'show_commit', revision=other).code == git_read.UNAUTHORIZED_REVISION
    # neither the main checkout's nor the worktree's own files are in the Git view
    for path in (reference['repo'] / 'README.md', fixture['checkout'] / 'README.md'):
        result = git_read._run_git(reader.view, ['hash-object', '--no-filters', '--end-of-options', str(path)])
        assert result.returncode != 0, path
    visible = git_read._run_git(reader.view, ['hash-object', '--no-filters', '--end-of-options',
                                              str(Path(reader.grant.common_dir) / 'HEAD')])
    assert visible.returncode == 0


# -- TI-10, integration part: start checks against real repositories ---------

def test_start_checks_against_real_repositories(tmp_path):
    reference = build_reference(tmp_path)
    reader = git_read.start(grant_for(reference))
    assert reader.object_format == 'sha1' and reader.run_branch == 'main'
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(replace(grant_for(reference), hop_base=reference['baseline']))
    assert refused.value.code == git_read.HEAD_MISMATCH
    alternates = reference['repo'] / '.git' / 'objects' / 'info' / 'alternates'
    alternates.write_text(str(reference['root'] / 'elsewhere') + '\n')
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(grant_for(reference))
    assert refused.value.code == git_read.ALTERNATES_PRESENT
    alternates.unlink()
    fixture = add_linked_worktree(reference)
    the_grant = grant_for(fixture)
    commondir = Path(the_grant.git_dir) / 'commondir'
    commondir.write_text(str(reference['root'] / 'elsewhere.git') + '\n')
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.ASSOCIATION_MISMATCH
    commondir.write_text('../..\n')
    Path(the_grant.call_log).unlink()
    with pytest.raises(GitReadStartRefused) as refused:
        git_read.start(the_grant)
    assert refused.value.code == git_read.CALL_LOG_UNAVAILABLE


# -- AC-S1-13: functional equality with the host's git ------------------------

REPOSITORY_KINDS = ('reference', 'linked_worktree', 'sha256')


def equality_fixture(tmp_path: Path, kind: str) -> dict:
    if kind == 'sha256':
        return build_reference(tmp_path, object_format='sha256')
    reference = build_reference(tmp_path)
    return add_linked_worktree(reference) if kind == 'linked_worktree' else reference


def host_commits(checkout: Path, *revisions: str, paths: tuple[str, ...] = ()) -> list[dict]:
    fields = ('%H', '%P', '%an', '%ae', '%aI', '%cn', '%ce', '%cI', '%s', '%b')
    output = git_bytes(checkout, 'log', '-z', '--format=' + '%x1f'.join(fields), *revisions, '--', *paths)
    commits = []
    for record in output.decode().split('\0'):
        if not record:
            continue
        values = record.split('\x1f')
        commits.append({'id': values[0], 'parents': values[1].split(),
                        'author': {'name': values[2], 'email': values[3], 'date': values[4]},
                        'committer': {'name': values[5], 'email': values[6], 'date': values[7]},
                        'subject': values[8], 'body': values[9]})
    return commits


def host_changes(checkout: Path, commit: str) -> list[dict]:
    parents = git(checkout, 'rev-parse', f'{commit}^@').split()
    base = parents[0] if parents else git(checkout, 'hash-object', '-t', 'tree', '/dev/null')
    output = git_bytes(checkout, 'diff', '--name-status', '-z', '--no-renames', base, commit)
    items = output.decode().split('\0')[:-1]
    return [{'status': items[i], 'path': items[i + 1]} for i in range(0, len(items), 2)]


@pytest.mark.parametrize('kind', REPOSITORY_KINDS)
def test_equality_context(tmp_path, kind):
    fixture = equality_fixture(tmp_path, kind)
    checkout = fixture['checkout']
    data = answer(git_read.start(grant_for(fixture)), 'context')['data']
    assert data['hop_base'] == git(checkout, 'rev-parse', 'HEAD')
    assert data['run_branch'] == git(checkout, 'symbolic-ref', '--short', 'HEAD')
    assert data['object_format'] == git(checkout, 'rev-parse', '--show-object-format')


@pytest.mark.parametrize('kind', REPOSITORY_KINDS)
def test_equality_diff(tmp_path, kind):
    fixture = equality_fixture(tmp_path, kind)
    checkout, base, head = fixture['checkout'], fixture['baseline'], git(fixture['checkout'], 'rev-parse', 'HEAD')
    reader = git_read.start(grant_for(fixture))
    patch = answer(reader, 'diff', **{'from': 'RUN_BASELINE', 'to': 'HOP_BASE', 'context_lines': 5})['data']
    # The core shows paths unquoted (core.quotePath=false), so the oracle does too.
    assert patch['patch'] == git_bytes(checkout, '-c', 'core.quotePath=false', 'diff', '--no-color', '--full-index',
                                       '--no-renames', '-U5', base, head).decode('utf-8', 'replace')
    names = answer(reader, 'diff', **{'from': 'RUN_BASELINE', 'to': 'HOP_BASE', 'format': 'name_status'})['data']
    expected = git_bytes(checkout, 'diff', '--name-status', '-z', '--no-renames', base, head).decode().split('\0')[:-1]
    assert names['files'] == [{'status': expected[i], 'path': expected[i + 1]} for i in range(0, len(expected), 2)]
    stat = answer(reader, 'diff', **{'from': 'RUN_BASELINE', 'to': 'HOP_BASE', 'format': 'stat',
                                     'paths': ['src', 'data.bin']})['data']
    numstat = git(checkout, 'diff', '--numstat', '--no-renames', base, head, '--', 'src', 'data.bin').splitlines()
    assert [(f['added'], f['deleted'], f['path']) for f in stat['files']] == [
        (None if a == '-' else int(a), None if d == '-' else int(d), p)
        for a, d, p in (line.split('\t') for line in numstat)]


@pytest.mark.parametrize('kind', REPOSITORY_KINDS)
def test_equality_log(tmp_path, kind):
    fixture = equality_fixture(tmp_path, kind)
    checkout = fixture['checkout']
    reader = git_read.start(grant_for(fixture))
    data = answer(reader, 'log', include_body=True, include_paths=True)['data']
    expected = host_commits(checkout, 'HEAD')
    for commit in expected:
        commit['paths'] = host_changes(checkout, commit['id'])
    assert data['commits'] == expected
    assert data['next_skip'] is None
    paged = answer(reader, 'log', max_count=2, skip=1, paths=['src'], exclude='RUN_BASELINE')['data']
    assert [c['id'] for c in paged['commits']] == [c['id'] for c in
                                                   host_commits(checkout, 'HEAD', f'^{fixture["baseline"]}',
                                                                paths=('src',))][1:3]


@pytest.mark.parametrize('kind', REPOSITORY_KINDS)
def test_equality_show_commit(tmp_path, kind):
    fixture = equality_fixture(tmp_path, kind)
    checkout = fixture['checkout']
    reader = git_read.start(grant_for(fixture))
    for commit in (git(checkout, 'rev-parse', 'HEAD'), fixture['baseline'], fixture['second'],
                   *([fixture['merge']] if kind != 'linked_worktree' else [])):
        data = answer(reader, 'show_commit', revision=commit, include_patch=True)['data']
        [expected] = host_commits(checkout, '--no-walk', commit)
        assert data['commit'] == {**expected, 'paths': host_changes(checkout, commit)}
        assert data['patch'] == git_bytes(checkout, '-c', 'core.quotePath=false', 'show', '--format=', '--patch',
                                          '--no-color', '--full-index', '--no-renames', '--diff-merges=first-parent',
                                          commit).decode('utf-8', 'replace')


@pytest.mark.parametrize('kind', REPOSITORY_KINDS)
def test_equality_read_file(tmp_path, kind):
    fixture = equality_fixture(tmp_path, kind)
    checkout = fixture['checkout']
    reader = git_read.start(grant_for(fixture))
    for revision, path in (('HOP_BASE', 'README.md'), ('RUN_BASELINE', 'src/app.py'), ('HOP_BASE', 'src/app.py'),
                           ('HOP_BASE', 'escape'), (fixture['second'], 'docs/guide.md')):
        commit = git(checkout, 'rev-parse', 'HEAD' if revision == 'HOP_BASE' else
                     fixture['baseline'] if revision == 'RUN_BASELINE' else revision)
        data = answer(reader, 'read_file', revision=revision, path=path)['data']
        content = git_bytes(checkout, 'cat-file', '-p', f'{commit}:{path}').decode()
        assert data['blob'] == git(checkout, 'rev-parse', f'{commit}:{path}')
        assert data['size'] == int(git(checkout, 'cat-file', '-s', f'{commit}:{path}'))
        assert data.get('content', data.get('link_target')) == content
    if kind == 'reference':
        window = answer(reader, 'read_file', path='src/app.py', start_line=7, line_count=3)['data']
        assert window['content'] == ''.join(git_bytes(checkout, 'show', 'HEAD:src/app.py').decode()
                                            .splitlines(keepends=True)[6:9])
        assert window['next_start_line'] == 10 and window['total_lines'] == 40


@pytest.mark.parametrize('kind', REPOSITORY_KINDS)
def test_equality_list_tree(tmp_path, kind):
    fixture = equality_fixture(tmp_path, kind)
    checkout = fixture['checkout']
    reader = git_read.start(grant_for(fixture))

    def host(*args: str) -> list[dict]:
        entries = []
        for record in git_bytes(checkout, 'ls-tree', '-z', '-l', *args).decode().split('\0')[:-1]:
            head, path = record.split('\t', 1)
            mode, kind_, oid, size = head.split()
            entries.append({'path': path, 'mode': mode, 'type': kind_, 'id': oid,
                            'size': None if size == '-' else int(size)})
        return entries

    assert answer(reader, 'list_tree')['data']['entries'] == host('HEAD')
    assert answer(reader, 'list_tree', recursive=True)['data']['entries'] == host('-r', '-t', 'HEAD')
    assert answer(reader, 'list_tree', path='src')['data']['entries'] == host('HEAD', '--', 'src/')
    page = answer(reader, 'list_tree', recursive=True, offset=2, limit=3)['data']
    assert page['entries'] == host('-r', '-t', 'HEAD')[2:5] and page['next_offset'] == 5


def host_blame(checkout: Path, commit: str, path: str, start: int, count: int) -> list[dict]:
    output = git_bytes(checkout, 'blame', '--porcelain', '-L', f'{start},+{count}', commit, '--', path)
    lines, current = [], None
    for line in output.decode().split('\n'):
        if current is None and line[:1] not in ('', '\t') and len(line.split(' ')[0]) in (40, 64):
            parts = line.split(' ')
            current = (parts[0], int(parts[1]), int(parts[2]))
        elif line.startswith('\t') and current:
            lines.append({'line': current[2], 'commit': current[0], 'original_line': current[1], 'content': line[1:]})
            current = None
    return lines


@pytest.mark.parametrize('kind', REPOSITORY_KINDS)
def test_equality_blame(tmp_path, kind):
    fixture = equality_fixture(tmp_path, kind)
    checkout = fixture['checkout']
    head = git(checkout, 'rev-parse', 'HEAD')
    reader = git_read.start(grant_for(fixture))
    data = answer(reader, 'blame', path='src/app.py', start_line=5, line_count=20)['data']
    assert data['lines'] == host_blame(checkout, head, 'src/app.py', 5, 20)
    for commit, info in data['commits'].items():
        [expected] = host_commits(checkout, '--no-walk', commit)
        assert info == {'author': expected['author'], 'subject': expected['subject']}
    assert refusal(reader, 'blame', path='src/app.py', start_line=41).code == git_read.LINE_OUT_OF_RANGE


@pytest.mark.parametrize('kind', REPOSITORY_KINDS)
def test_equality_list_tags(tmp_path, kind):
    fixture = equality_fixture(tmp_path, kind)
    checkout = fixture['checkout']
    reader = git_read.start(grant_for(fixture))
    data = answer(reader, 'list_tags')['data']
    names = git(checkout, 'tag', '--merged', 'HEAD', '--sort=refname').splitlines()
    expected = [{'name': name, 'object': git(checkout, 'rev-parse', f'refs/tags/{name}'),
                 'commit': git(checkout, 'rev-parse', f'refs/tags/{name}^{{commit}}')}
                for name in names if git(checkout, 'cat-file', '-t', f'refs/tags/{name}^{{}}') == 'commit']
    assert data['tags'] == expected
    assert {tag['name'] for tag in data['tags']} >= {'v1', 'v2', 'v2-nested'}
    assert not {'tree-tag', 'other-tag'} & {tag['name'] for tag in data['tags']}
