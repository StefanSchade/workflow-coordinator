"""Unit tests of the retrieval core (slice CX3 of FTR-WFC-CONTEXT-SCULPTING).

The tools run on real temporary repositories with the real Git, started
through the Git read core's runner with a fake ``bwrap`` that only reports a
child and runs the command after ``--`` unconfined; so everything except the
confinement itself runs without a user namespace. The real ``bwrap`` is
``tests/integration/test_retrieval_bwrap.py``.

TX-13 (tool data, ordering, paging, totals, determinism across two runs and
two processes), TX-14 (``not_served``, nothing hidden named), TX-15 (the
classes), TX-16 (answer and message caps, first-record refusal), the
snapshot refusals of TX-17 with reduced limits, G-0, the grant, the parsing
subset and the central limits.
"""

from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError, replace
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import unicodedata

import pytest

from workflow_coordinator import git_read, retrieval
from workflow_coordinator.retrieval import (
    LIMITS, RetrievalAnswer, RetrievalGrant, RetrievalRefusal, RetrievalStartRefused, ServedRoot, TOOLS,
)


pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

MODULE = Path(retrieval.__file__)
HIDDEN_MARK = 'HIDDEN-CONTENT-MARK'
VISIBLE_MARK = 'IN-VIEW-CONTENT-MARK'
OUTSIDE_MARK = 'OUTSIDE-ROOT-MARK'
HIDDEN_NAMES = ('docs/cold/reviews', 'secret-review', 'deep-review')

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


# -- fixtures ------------------------------------------------------------------

def host_environment() -> dict[str, str]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
    environment.update({
        'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C',
        'GIT_AUTHOR_NAME': 'Ada Author', 'GIT_AUTHOR_EMAIL': 'ada@example.org',
        'GIT_COMMITTER_NAME': 'Cy Committer', 'GIT_COMMITTER_EMAIL': 'cy@example.org',
        'GIT_AUTHOR_DATE': '2026-12-01T10:00:00+01:00', 'GIT_COMMITTER_DATE': '2026-12-01T10:00:00+01:00',
    })
    return environment


def git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(['git', *args], cwd=cwd, env=host_environment(), stdin=subprocess.DEVNULL,
                               capture_output=True, check=False)
    assert completed.returncode == 0, completed.stderr.decode(errors='replace')
    return completed.stdout.decode('utf-8').strip()


GUIDE = '''= The Guide
:toc:
// a comment line, not a heading

[[intro]]
== Introduction

The Straße is long.
See link:other.adoc[the other] and xref:notes.md#part[notes], or https://example.org/x.
link:https://example.org/y[a remote one] and link:{attr}/z.adoc[an attribute].

=== Details

detail line one
detail line two

[[second-part,Second]]
== Second part

STRASSE in capitals.
'''

NOTES = '''# Notes

Intro text with [a link](./guide.adoc) and ![an image](pic.png) and [remote](https://example.org).

## Part

part text

## Part

the same heading twice
'''


def write(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding='utf-8')


REFERENCE_FILES: dict[str, str | bytes] = {
    'README.md': f'# Readme\n\n{OUTSIDE_MARK}\n',
    'src/app.py': f'print("{OUTSIDE_MARK}")\n',
    'docs/cold/guide.adoc': GUIDE,
    'docs/cold/notes.md': NOTES,
    'docs/cold/B.adoc': '= Upper B\n\nbee\n',
    'docs/cold/a-b.txt': 'dash file\n',
    'docs/cold/a/z.txt': 'zed\n',
    'docs/cold/ü.md': '# Über\n\nGrüße\n',
    'docs/cold/data.bin': b'\0\1\2binary\0' * 10,
    'docs/cold/late-nul.txt': b'x' * 9_000 + b'\0tail\n',
    'docs/cold/latin1.txt': 'café\n'.encode('latin-1'),
    'docs/cold/crlf.txt': 'one\r\ntwo\r\n',
    'docs/cold/reviews/secret-review.adoc': f'= Secret\n\n{HIDDEN_MARK}\n',
    'docs/cold/reviews/nested/deep-review.adoc': f'= Deep\n\n{HIDDEN_MARK}\n',
    'docs/cold/visible/readme.adoc': f'= In view\n\n{VISIBLE_MARK}\n',
    'docs/other/x.adoc': '= Other\n\nThe Straße again.\n',
}

ROOTS = (
    ServedRoot('docs/cold', excluded_in_view=('docs/cold/visible',), excluded_hidden=('docs/cold/reviews',)),
    ServedRoot('docs/other'),
)


def build_repository(root: Path, files: dict[str, str | bytes], *, object_format: str = 'sha1',
                     symlinks: dict[str, str] | None = None, gitlinks: tuple[str, ...] = ()) -> Path:
    repo = root / 'repo'
    git(root, 'init', '-q', '-b', 'main', f'--object-format={object_format}', str(repo))
    for name, content in files.items():
        write(repo / name, content)
    for name, target in (symlinks or {}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).symlink_to(target)
    git(repo, 'add', '-A')
    git(repo, 'commit', '-q', '-m', 'fixture')
    for name in gitlinks:
        git(repo, 'update-index', '--add', '--cacheinfo', f'160000,{git(repo, "rev-parse", "HEAD")},{name}')
        git(repo, 'commit', '-q', '-m', 'gitlink')
    return repo


def reference(tmp_path: Path, **changes) -> Path:
    return build_repository(tmp_path, REFERENCE_FILES, symlinks={
        'docs/cold/link-in': 'guide.adoc', 'docs/cold/link-out': '../../src/app.py',
        'docs/cold/link-host': str(tmp_path / 'host-file')}, gitlinks=('docs/cold/vendor/lib',), **changes)


def install_fake_bwrap(tmp_path: Path, monkeypatch) -> Path:
    bwrap = tmp_path / 'fake-bwrap'
    bwrap.write_text(FAKE_BWRAP)
    bwrap.chmod(0o755)
    real = git_read._find_executable
    monkeypatch.setattr(git_read, '_find_executable', lambda name: str(bwrap) if name == 'bwrap' else real(name))
    return bwrap


def grant_for(repo: Path, roots=ROOTS, **changes) -> RetrievalGrant:
    log = repo.parent / 'retrieval.jsonl'
    log.touch()
    git_dir = os.path.realpath(git(repo, 'rev-parse', '--absolute-git-dir'))
    common = os.path.realpath(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
    values = dict(repository='reference', run_id='RUN-1', hop_id='H001', invocation_id='INV-1', phase='implement',
                  git_dir=git_dir, common_dir=common, hop_base=git(repo, 'rev-parse', 'HEAD'),
                  run_baseline=git(repo, 'rev-parse', 'HEAD'), call_log=str(log), roots=roots)
    values.update(changes)
    return RetrievalGrant(**values)


def started(tmp_path: Path, monkeypatch, repo: Path | None = None, **grant_changes) -> retrieval.Retriever:
    install_fake_bwrap(tmp_path, monkeypatch)
    repo = repo or reference(tmp_path)
    return retrieval.start(grant_for(repo, **grant_changes))


def answer(retriever, tool: str, **arguments) -> dict:
    result = retriever.call(tool, arguments)
    assert isinstance(result, RetrievalAnswer), (tool, arguments, result)
    assert git_read.text_size(result.text) <= LIMITS.answer_chars
    return json.loads(result.text)


def refusal(retriever, tool: str, **arguments) -> RetrievalRefusal:
    result = retriever.call(tool, arguments)
    assert isinstance(result, RetrievalRefusal), (tool, arguments, result)
    assert git_read.text_size(result.message) <= LIMITS.error_chars
    return result


def paged(retriever, tool: str, key: str, **arguments) -> list:
    records, offset = [], 0
    while offset is not None:
        data = answer(retriever, tool, offset=offset, **arguments)['data']
        assert data['offset'] == offset
        records += data[key]
        offset = data['next_offset']
    return records


# -- CS-MD-9: one central, typed definition ------------------------------------

def test_limits_are_one_frozen_typed_definition_with_the_designed_values():
    assert isinstance(LIMITS, retrieval.RetrievalLimits)
    with pytest.raises(FrozenInstanceError):
        LIMITS.answer_chars = 1  # type: ignore[misc]
    # the provider caps are the Git read sidecar's, unchanged
    assert (LIMITS.answer_chars, LIMITS.error_chars) == (git_read.LIMITS.answer_chars,
                                                         git_read.LIMITS.error_chars) == (32_000, 4_000)
    assert (LIMITS.calls_per_hop, LIMITS.answered_bytes_per_hop, LIMITS.request_line_bytes) == (
        1_000, 16 * 1024 * 1024, 64 * 1024)
    assert (LIMITS.query_chars, LIMITS.excerpt_chars, LIMITS.context_lines) == (200, 300, 2)
    assert (LIMITS.list_page, LIMITS.find_page, LIMITS.search_page, LIMITS.read_lines) == (250, 100, 100, 500)
    assert LIMITS.counted_total == 20_000
    assert (LIMITS.snapshot_entries, LIMITS.snapshot_text_bytes, LIMITS.document_bytes) == (
        40_000, 128 * 1024 * 1024, 2 * 1024 * 1024)
    assert (LIMITS.snapshot_seconds, LIMITS.request_seconds, LIMITS.snapshot_git_seconds) == (60.0, 30.0, 60.0)
    assert LIMITS.snapshot_git_output_bytes == 136 * 1024 * 1024
    # the Git read sidecar's own bounds stay its own
    assert (git_read.LIMITS.raw_output_bytes, git_read.LIMITS.wall_clock_seconds) == (1024 * 1024, 15.0)
    for name, annotation in retrieval.RetrievalLimits.__annotations__.items():
        assert annotation in ('int', 'float'), name


def _tree() -> ast.Module:
    return ast.parse(MODULE.read_text(encoding='utf-8'))


def test_limit_values_appear_nowhere_but_in_the_central_definition():
    tree = _tree()
    limits_call = next(node for node in ast.walk(tree) if isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == 'LIMITS' for t in node.targets))
    inside = {id(node) for node in ast.walk(limits_call)}
    values = {1_000, 200, 300, 250, 100, 500, 20_000, 40_000, 60, 30, 10_000_000, 64, 128, 136}
    stray = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and id(node) not in inside
             and type(node.value) in (int, float) and node.value in values]
    assert stray == []


def test_the_module_starts_no_process_reads_no_file_and_has_no_configuration_surface():
    tree = _tree()
    source = MODULE.read_text(encoding='utf-8')
    assert 'os.environ' not in source and 'getenv' not in source and 'argparse' not in source
    imports = set()
    internal = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports |= {alias.name.split('.')[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                internal |= {alias.name for alias in node.names}
            else:
                imports.add((node.module or '').split('.')[0])
    assert imports <= {'__future__', 'dataclasses', 'json', 're', 'time', 'unicodedata', 'typing', 'urllib'}
    assert internal == {'git_read'}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert not names & {'open', 'subprocess', 'os', 'Path', 'socket', 'threading'}
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and isinstance(node.func.value, ast.Name) and node.func.value.id == 'git_read']
    used = {call.func.attr for call in calls}
    assert used == {'run_confined_git', 'start', 'path_error', 'text_size', 'GitReadGrant'}


def test_exactly_the_six_designed_tools():
    assert TOOLS == ('context', 'list', 'find', 'search', 'outline', 'read')
    assert sorted(name[len('_tool_'):] for name in vars(retrieval.Retriever)
                  if name.startswith('_tool_')) == sorted(TOOLS)


# -- the grant -----------------------------------------------------------------

def plain_grant(**changes) -> RetrievalGrant:
    values = dict(repository='reference', run_id='RUN-1', hop_id='H001', invocation_id='INV-1', phase='implement',
                  git_dir='/srv/repo/.git', common_dir='/srv/repo/.git', hop_base='a' * 40, run_baseline='b' * 40,
                  call_log='/srv/run/retrieval.jsonl', roots=(ServedRoot('docs'),))
    values.update(changes)
    return RetrievalGrant(**values)


@pytest.mark.parametrize('field, value', [
    ('hop_base', 'HEAD'), ('run_baseline', 'a' * 39), ('git_dir', 'relative/.git'), ('call_log', '/srv/x\n'),
    ('run_id', ''), ('phase', 'a b'),
    ('roots', ()), ('roots', ('docs',)), ('roots', (ServedRoot('../docs'),)), ('roots', (ServedRoot('docs/'),)),
    ('roots', (ServedRoot('.git/objects'),)),
    ('roots', (ServedRoot('docs', excluded_hidden=('other/x',)),)),
    ('roots', (ServedRoot('docs', excluded_hidden=('docs',)),)),
    ('roots', (ServedRoot('docs', excluded_in_view=('docs/a',), excluded_hidden=('docs/a',)),)),
    ('roots', (ServedRoot('docs', excluded_in_view=('docs/a', 'docs/a')),)),
    ('roots', (ServedRoot('docs'), ServedRoot('docs'))),
    ('roots', (ServedRoot('docs'), ServedRoot('docs/inner'))),
    ('roots', (ServedRoot('docs', excluded_hidden=('docs/a',)), ServedRoot('docs/a'))),
    ('roots', (ServedRoot('docs', excluded_hidden=('docs/a',)), ServedRoot('docs/ab/c'))),
])
def test_a_malformed_grant_is_refused_by_name(field, value):
    with pytest.raises(RetrievalStartRefused) as refused:
        plain_grant(**{field: value})
    assert refused.value.code == retrieval.INVALID_GRANT


def test_the_grant_normalizes_its_roots_and_admits_a_root_inside_an_exclusion():
    grant = plain_grant(roots=(ServedRoot('docs/z'),
                               ServedRoot('docs/a', excluded_hidden=('docs/a/y', 'docs/a/x/1'),
                                          excluded_in_view=('docs/a/b',)),
                               ServedRoot('docs/a/x/1/open')))
    assert [root.path for root in grant.roots] == ['docs/a', 'docs/a/x/1/open', 'docs/z']
    assert grant.roots[0].excluded_hidden == ('docs/a/x/1', 'docs/a/y')
    assert grant.git_read_grant() == git_read.GitReadGrant(
        repository='reference', run_id='RUN-1', hop_id='H001', invocation_id='INV-1', phase='implement',
        git_dir='/srv/repo/.git', common_dir='/srv/repo/.git', hop_base='a' * 40, run_baseline='b' * 40,
        call_log='/srv/run/retrieval.jsonl')
    served = {path: grant.serves(path) for path in (
        'docs/a', 'docs/a/file', 'docs/a/b', 'docs/a/b/c', 'docs/a/bc', 'docs/a/x', 'docs/a/x/1', 'docs/a/x/1/f',
        'docs/a/x/1/open', 'docs/a/x/1/open/f', 'docs/a/y', 'docs/z', 'docs/zz', 'docs', 'other')}
    assert served == {
        'docs/a': True, 'docs/a/file': True, 'docs/a/b': False, 'docs/a/b/c': False, 'docs/a/bc': True,
        'docs/a/x': True, 'docs/a/x/1': False, 'docs/a/x/1/f': False, 'docs/a/x/1/open': True,
        'docs/a/x/1/open/f': True, 'docs/a/y': False, 'docs/z': True, 'docs/zz': False, 'docs': False,
        'other': False}


# -- the parsing subset --------------------------------------------------------

def test_the_outline_follows_the_k1_subset():
    outline = retrieval.parse_outline(GUIDE)
    assert outline.title == 'The Guide'
    assert [(h.level, h.text, h.anchor, h.line) for h in outline.headings] == [
        (1, 'The Guide', None, 1), (2, 'Introduction', 'intro', 6), (3, 'Details', None, 12),
        (2, 'Second part', 'second-part', 18)]
    assert [(link.target, link.line) for link in outline.links] == [
        ('other.adoc', 9), ('notes.md#part', 9), ('{attr}/z.adoc', 10)]
    markdown = retrieval.parse_outline(NOTES)
    assert markdown.title == 'Notes'
    assert [(h.level, h.text, h.line) for h in markdown.headings] == [(1, 'Notes', 1), (2, 'Part', 5), (2, 'Part', 9)]
    assert [link.target for link in markdown.links] == ['./guide.adoc']


def test_the_outline_skips_attribute_comment_and_conditional_lines_and_needs_a_space():
    text = ':name: = not a heading\n//== comment\nifdef::x[]\n==no space\n== Real ==\n#Not\n## Markdown ##\n'
    outline = retrieval.parse_outline(text)
    assert [(h.level, h.text, h.line) for h in outline.headings] == [(2, 'Real ==', 5), (2, 'Markdown', 7)]
    assert outline.title is None
    # an anchor separated from its heading by another line names nothing
    assert retrieval.parse_outline('[[a]]\ntext\n== H\n').headings[0].anchor is None


# The patterns the linear scan replaces, kept here as the oracle of what a
# heading and a link are: they backtrack super-linearly on crafted lines.
REFERENCE_HEADING = re.compile(r'^(={1,6}|#{1,6})\s+(.+?)\s*#*$')
REFERENCE_LINK = re.compile(
    r'(?:link|xref):([^\s\[]+)\[[^\]]*\]|(?<!!)\[[^\]\n]*\]\(([^\s)]+)(?:\s+"[^"\n]*")?\)')


def test_the_linear_heading_and_link_scan_agrees_with_the_reference_patterns():
    pieces = ['[', ']', '(', ')', '!', '"', ' ', '\n', '\t', '\u00a0', 'a', 'link:', 'xref:', 'l', ':', '=', '#']
    heading_pieces = ['=', '#', ' ', '\t', '\u2003', 'a', '#', '=']
    generator = random.Random(20261213)
    for _ in range(20_000):
        text = ''.join(generator.choice(pieces) for _ in range(generator.randint(0, 18)))
        expected = [(match.start(), match.group(1) or match.group(2)) for match in REFERENCE_LINK.finditer(text)]
        assert list(retrieval._links(text)) == expected, repr(text)
        line = ''.join(generator.choice(heading_pieces) for _ in range(generator.randint(0, 12))).strip()
        match = REFERENCE_HEADING.match(line)
        assert retrieval._heading(line) == (match and (len(match.group(1)), match.group(2))), repr(line)


CRAFTED_PARSE = r'''
from workflow_coordinator import retrieval
limit = retrieval.LIMITS.document_bytes
size = limit // 8
documents = [
    '= a' + ' ' * (limit - 4) + 'b', '## x' + '\t' * (limit - 6) + 'y#', '[' * size, '!' + '[' * (size - 1),
    'link:' * (size // 5), 'xref:a[' * (size // 7), '[' * (size // 2) + '](' + 'a' * (size // 2 - 2),
    '[](' * (size // 3), '[](a "' * (size // 6), '[x](a  "b\n' * (size // 10),
]
for document in documents:
    assert len(document.encode()) <= limit
    retrieval.parse_outline(document)
'''


def test_crafted_documents_parse_in_linear_time():
    # A heading line at the per-document limit and link floods of 256 KiB:
    # the backtracking patterns the scan replaces take minutes to hours on
    # each (one line of 80,000 '[' took 48 s), the scan well under a second.
    # The child is killed at half the snapshot bound.
    source = Path(retrieval.__file__).resolve().parents[1]
    environment = {**os.environ, 'PYTHONPATH': str(source), 'PYTHONDONTWRITEBYTECODE': '1'}
    child = subprocess.run([sys.executable, '-B', '-c', CRAFTED_PARSE], env=environment, capture_output=True,
                           text=True, check=False, timeout=LIMITS.snapshot_seconds / 2)
    assert child.returncode == 0, child.stderr


# -- G-0 and the snapshot ------------------------------------------------------

def test_the_start_runs_the_git_read_start_checks(tmp_path, monkeypatch):
    install_fake_bwrap(tmp_path, monkeypatch)
    repo = reference(tmp_path)
    grant = grant_for(repo)
    Path(grant.call_log).unlink()
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.start(grant)
    assert refused.value.code == git_read.CALL_LOG_UNAVAILABLE
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.start(grant_for(repo, hop_base=git(repo, 'rev-parse', 'HEAD~1')))
    assert refused.value.code == git_read.HEAD_MISMATCH
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.start('not a grant')  # type: ignore[arg-type]
    assert refused.value.code == retrieval.INVALID_GRANT


def test_every_git_process_of_the_snapshot_runs_through_the_confined_runner(tmp_path, monkeypatch):
    seen = []
    original = git_read.run_confined_git

    def run(view, args, **keywords):
        seen.append((tuple(args), keywords))
        return original(view, args, **keywords)

    monkeypatch.setattr(git_read, 'run_confined_git', run)
    retriever = started(tmp_path, monkeypatch)
    assert [args[:2] for args, _ in seen] == [('ls-tree', '-z'), ('ls-tree', '-r'), ('cat-file', '--batch')]
    for args, keywords in seen:
        assert keywords['raw_output_bytes'] == LIMITS.snapshot_git_output_bytes
        assert 0 < keywords['wall_clock_seconds'] <= LIMITS.snapshot_git_seconds
        assert '--end-of-options' in args or args[0] == 'cat-file'
    assert seen[2][1]['input_bytes'].decode().split() == sorted(
        {entry.object_id for entry in retriever.snapshot.entries if entry.kind in (retrieval.TEXT, retrieval.BINARY,
                                                                                  retrieval.UNDECODABLE,
                                                                                  retrieval.SYMLINK)})


def test_the_snapshot_holds_exactly_the_served_entries_with_their_classes(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    repo = tmp_path / 'repo'
    entries = {entry.path: entry for entry in retriever.snapshot.entries}
    assert list(entries) == sorted(entries, key=lambda path: path.encode())
    assert {path: entry.kind for path, entry in entries.items()} == {
        'docs/cold/B.adoc': 'text', 'docs/cold/a-b.txt': 'text', 'docs/cold/a/z.txt': 'text',
        'docs/cold/crlf.txt': 'text', 'docs/cold/data.bin': 'binary', 'docs/cold/guide.adoc': 'text',
        'docs/cold/late-nul.txt': 'text', 'docs/cold/latin1.txt': 'undecodable', 'docs/cold/link-host': 'symlink',
        'docs/cold/link-in': 'symlink', 'docs/cold/link-out': 'symlink', 'docs/cold/notes.md': 'text',
        'docs/cold/vendor/lib': 'submodule', 'docs/cold/ü.md': 'text', 'docs/other/x.adoc': 'text'}
    head = git(repo, 'rev-parse', 'HEAD')
    for path, entry in entries.items():
        assert entry.object_id == git(repo, 'rev-parse', f'{head}:{path}')
        if entry.kind != 'submodule':
            assert entry.size == int(git(repo, 'cat-file', '-s', f'{head}:{path}'))
    assert entries['docs/cold/guide.adoc'].text == GUIDE
    assert entries['docs/cold/link-in'].link_target == 'guide.adoc'
    assert entries['docs/cold/link-host'].link_target == str(tmp_path / 'host-file')
    assert [(root.path, root.object_type) for root in retriever.snapshot.roots] == [
        ('docs/cold', 'tree'), ('docs/other', 'tree')]
    assert retriever.snapshot.roots[0].object_id == git(repo, 'rev-parse', f'{head}:docs/cold')


def test_the_snapshot_reads_committed_objects_not_the_worktree(tmp_path, monkeypatch):
    install_fake_bwrap(tmp_path, monkeypatch)
    repo = reference(tmp_path)
    (repo / 'docs' / 'cold' / 'guide.adoc').write_text('= Changed in the worktree\n')
    (repo / 'docs' / 'cold' / 'untracked.adoc').write_text('= Untracked\n')
    (repo / '.gitignore').write_text('ignored.adoc\n')
    (repo / 'docs' / 'cold' / 'ignored.adoc').write_text('= Ignored\n')
    retriever = retrieval.start(grant_for(repo))
    entries = {entry.path: entry for entry in retriever.snapshot.entries}
    assert entries['docs/cold/guide.adoc'].text == GUIDE
    assert 'docs/cold/untracked.adoc' not in entries and 'docs/cold/ignored.adoc' not in entries


def test_a_root_may_be_a_file_and_a_nested_root_inside_an_exclusion_is_served(tmp_path, monkeypatch):
    roots = (ServedRoot('docs/cold', excluded_hidden=('docs/cold/reviews',)),
             ServedRoot('docs/cold/reviews/nested'), ServedRoot('README.md'))
    retriever = started(tmp_path, monkeypatch, roots=roots)
    paths = [entry.path for entry in retriever.snapshot.entries]
    assert 'docs/cold/reviews/nested/deep-review.adoc' in paths and 'README.md' in paths
    assert 'docs/cold/reviews/secret-review.adoc' not in paths
    assert {entry.root for entry in retriever.snapshot.entries if 'nested' in entry.path} == {
        'docs/cold/reviews/nested'}
    assert [(root.path, root.object_type) for root in retriever.snapshot.roots][0] == ('README.md', 'blob')


@pytest.mark.parametrize('root', ['docs/absent', 'docs/cold/link-in', 'docs/cold/vendor/lib',
                                  'docs/cold/link-in/x'])
def test_a_root_that_is_absent_or_not_a_directory_or_file_refuses_the_start(tmp_path, monkeypatch, root):
    with pytest.raises(RetrievalStartRefused) as refused:
        started(tmp_path, monkeypatch, roots=(ServedRoot(root),))
    assert refused.value.code == retrieval.INVALID_GRANT


@pytest.mark.parametrize('change, code', [
    ({'snapshot_entries': 14}, retrieval.SNAPSHOT_TOO_LARGE),
    ({'snapshot_text_bytes': 1_000}, retrieval.SNAPSHOT_TOO_LARGE),
    ({'snapshot_git_output_bytes': 2_000}, retrieval.SNAPSHOT_TOO_LARGE),
])
def test_the_snapshot_limits_refuse_by_name(tmp_path, monkeypatch, change, code):
    install_fake_bwrap(tmp_path, monkeypatch)
    repo = reference(tmp_path)
    grant = grant_for(repo)
    assert len(retrieval.start(grant).snapshot.entries) == 15
    monkeypatch.setattr(retrieval, 'LIMITS', replace(LIMITS, **change))
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.start(grant)
    assert refused.value.code == code
    assert git_read.text_size(refused.value.message) <= LIMITS.error_chars


def test_the_snapshot_entry_limit_is_inclusive(tmp_path, monkeypatch):
    install_fake_bwrap(tmp_path, monkeypatch)
    grant = grant_for(reference(tmp_path))
    monkeypatch.setattr(retrieval, 'LIMITS', replace(LIMITS, snapshot_entries=15))
    assert len(retrieval.start(grant).snapshot.entries) == 15


class SteppingClock:
    def __init__(self, step: float) -> None:
        self.now = 1_000.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def test_the_snapshot_time_limit_refuses_by_name(tmp_path, monkeypatch):
    install_fake_bwrap(tmp_path, monkeypatch)
    grant = grant_for(reference(tmp_path))
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.start(grant, clock=SteppingClock(LIMITS.snapshot_seconds / 2))
    assert refused.value.code == retrieval.SNAPSHOT_TIMEOUT


def test_the_snapshot_build_looks_at_the_clock_before_every_document(tmp_path, monkeypatch):
    install_fake_bwrap(tmp_path, monkeypatch)
    grant = grant_for(reference(tmp_path))
    now = [1_000.0]
    parsed = []
    original = retrieval.parse_outline

    def slow_parse(text):
        parsed.append(text)
        now[0] += LIMITS.snapshot_seconds + 1
        return original(text)

    monkeypatch.setattr(retrieval, 'parse_outline', slow_parse)
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.start(grant, clock=lambda: now[0])
    assert refused.value.code == retrieval.SNAPSHOT_TIMEOUT
    # the first document past the bound refuses the start; no further one is parsed
    assert len(parsed) == 1


def test_a_slow_snapshot_git_is_a_snapshot_timeout(tmp_path, monkeypatch):
    install_fake_bwrap(tmp_path, monkeypatch)
    grant = grant_for(reference(tmp_path))
    reader = git_read.start(grant.git_read_grant())
    slow = Path(grant.common_dir) / 'wfc-slow-git'
    slow.write_text('#!/bin/sh\nexec /usr/bin/sleep 3023\n')
    slow.chmod(0o755)
    monkeypatch.setattr(retrieval, 'LIMITS', replace(LIMITS, snapshot_git_seconds=0.5))
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.build_snapshot(replace(reader.view, git=str(slow)), grant)
    assert refused.value.code == retrieval.SNAPSHOT_TIMEOUT


# -- TX-15: classes ------------------------------------------------------------

def test_size_and_nul_boundaries_of_the_text_class(tmp_path, monkeypatch):
    limit = LIMITS.document_bytes
    files = {
        'docs/at-limit.txt': b'a' * (limit - 1) + b'\n',
        'docs/over-limit.txt': b'a' * limit + b'\n',
        'docs/nul-at-7999.txt': b'a' * 7_999 + b'\0',
        'docs/nul-at-8000.txt': b'a' * 8_000 + b'\0',
        'docs/bom.md': '﻿# Title\n'.encode(),
        'docs/cesu.txt': b'\xed\xa0\x80\n',
    }
    install_fake_bwrap(tmp_path, monkeypatch)
    repo = build_repository(tmp_path, files)
    retriever = retrieval.start(grant_for(repo, roots=(ServedRoot('docs'),)))
    kinds = {entry.path: entry.kind for entry in retriever.snapshot.entries}
    assert kinds == {'docs/at-limit.txt': 'text', 'docs/over-limit.txt': 'oversize', 'docs/nul-at-7999.txt': 'binary',
                     'docs/nul-at-8000.txt': 'text', 'docs/bom.md': 'text', 'docs/cesu.txt': 'undecodable'}
    assert retriever.snapshot.read_bytes == sum(len(content) for name, content in files.items()
                                                if name != 'docs/over-limit.txt')


def test_non_text_entries_are_listed_never_searched_or_read(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    listed = {entry['path']: entry for entry in paged(retriever, 'list', 'entries')}
    assert listed['docs/cold/link-out'] == {
        'path': 'docs/cold/link-out', 'blob': retriever._entries['docs/cold/link-out'].object_id, 'size': 16,
        'class': 'symlink', 'title': None, 'link_target': '../../src/app.py'}
    assert listed['docs/cold/vendor/lib'] == {
        'path': 'docs/cold/vendor/lib', 'commit': git(tmp_path / 'repo', 'rev-parse', 'HEAD~1'), 'size': None,
        'class': 'submodule', 'title': None}
    for path in ('docs/cold/data.bin', 'docs/cold/latin1.txt', 'docs/cold/link-in', 'docs/cold/link-out',
                 'docs/cold/link-host', 'docs/cold/vendor/lib'):
        for tool in ('read', 'outline'):
            assert refusal(retriever, tool, path=path).code == retrieval.NOT_A_TEXT_DOCUMENT
    assert refusal(retriever, 'read', path='docs/cold/vendor/lib/x').code == retrieval.NOT_FOUND
    assert answer(retriever, 'search', query='binary')['data']['hits'] == []
    assert answer(retriever, 'search', query=OUTSIDE_MARK)['data']['hits'] == []
    assert answer(retriever, 'search', query='caf')['data']['hits'] == []
    # the symlink is never followed: its link text is all an answer shows
    everything = json.dumps([answer(retriever, 'list'), answer(retriever, 'search', query='print')])
    assert OUTSIDE_MARK not in everything


# -- TX-13: tool data, ordering, paging, totals --------------------------------

def test_list_is_ordered_by_path_bytes_and_pages_completely(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    whole = answer(retriever, 'list')['data']
    assert whole['total'] == 15 and whole['total_capped'] is False and whole['next_offset'] is None
    paths = [entry['path'] for entry in whole['entries']]
    assert paths == sorted(paths, key=lambda path: path.encode())
    assert paths.index('docs/cold/B.adoc') < paths.index('docs/cold/a-b.txt') < paths.index('docs/cold/a/z.txt')
    assert paths[-2:] == ['docs/cold/ü.md', 'docs/other/x.adoc']
    assert paged(retriever, 'list', 'entries', limit=4) == whole['entries']
    page = answer(retriever, 'list', offset=4, limit=4)['data']
    assert page['next_offset'] == 8 and page['total'] == 15
    assert answer(retriever, 'list', offset=99)['data'] == {'offset': 99, 'entries': [], 'total': 15,
                                                            'total_capped': False, 'next_offset': None}
    sub = answer(retriever, 'list', path='docs/cold/a')['data']['entries']
    assert [entry['path'] for entry in sub] == ['docs/cold/a/z.txt']
    assert [entry['title'] for entry in whole['entries'] if entry['path'].endswith('guide.adoc')] == ['The Guide']


def test_find_matches_path_title_and_headings_case_folded(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    data = answer(retriever, 'find', query='GUIDE')['data']
    assert [(match['path'], match['matched']) for match in data['matches']] == [
        ('docs/cold/guide.adoc', ['path', 'title'])]
    details = answer(retriever, 'find', query='detail')['data']['matches']
    assert details == [{'path': 'docs/cold/guide.adoc', 'blob': retriever._entries['docs/cold/guide.adoc'].object_id,
                        'size': len(GUIDE.encode()), 'class': 'text', 'title': 'The Guide', 'matched': ['heading'],
                        'headings': [{'level': 3, 'text': 'Details', 'anchor': None, 'line': 12}]}]
    umlaut = answer(retriever, 'find', query='ÜBER')['data']['matches']
    assert [match['path'] for match in umlaut] == ['docs/cold/ü.md']
    every = paged(retriever, 'find', 'matches', query='/', limit=3)
    assert [match['path'] for match in every] == [entry.path for entry in retriever.snapshot.entries]
    scoped = answer(retriever, 'find', query='x', path='docs/other')['data']
    assert [match['path'] for match in scoped['matches']] == ['docs/other/x.adoc'] and scoped['total'] == 1


def host_hits(text: str, query: str, folded: bool) -> list[int]:
    lines = text.split('\n')
    if lines[-1] == '':
        lines.pop()
    needle = query.casefold() if folded else query
    return [index + 1 for index, line in enumerate(lines) if needle in (line.casefold() if folded else line)]


def test_search_is_literal_case_folded_or_sensitive_and_ordered_by_path_then_line(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    folded = answer(retriever, 'search', query='strasse')['data']
    expected = [(path, line) for path in ('docs/cold/guide.adoc', 'docs/other/x.adoc')
                for line in host_hits(REFERENCE_FILES[path], 'strasse', True)]
    assert [(hit['path'], hit['line']) for hit in folded['hits']] == expected == [
        ('docs/cold/guide.adoc', 8), ('docs/cold/guide.adoc', 20), ('docs/other/x.adoc', 3)]
    assert folded['total'] == 3 and folded['case_sensitive'] is False and folded['query'] == 'strasse'
    sensitive = answer(retriever, 'search', query='Straße', case_sensitive=True)['data']
    assert [(hit['path'], hit['line']) for hit in sensitive['hits']] == [
        ('docs/cold/guide.adoc', 8), ('docs/other/x.adoc', 3)]
    assert sensitive['hits'][0] == {'path': 'docs/cold/guide.adoc',
                                    'blob': retriever._entries['docs/cold/guide.adoc'].object_id, 'line': 8,
                                    'text': 'The Straße is long.', 'text_start': 0, 'line_length': 19}
    # literal: no pattern syntax
    assert answer(retriever, 'search', query='S.ra')['data']['hits'] == []
    assert answer(retriever, 'search', query='[[intro]]')['data']['total'] == 1
    context = answer(retriever, 'search', query='detail line two', context_lines=2)['data']['hits'][0]
    assert context['line'] == 15
    assert context['before'] == [{'line': 13, 'text': ''}, {'line': 14, 'text': 'detail line one'}]
    assert context['after'] == [{'line': 16, 'text': ''}, {'line': 17, 'text': '[[second-part,Second]]'}]
    crlf = answer(retriever, 'search', query='two', path='docs/cold/crlf.txt')['data']['hits']
    assert [(hit['line'], hit['text']) for hit in crlf] == [(2, 'two')]
    every = paged(retriever, 'search', 'hits', query='e', limit=7)
    assert [(hit['path'], hit['line']) for hit in every] == [
        (entry.path, line) for entry in retriever.snapshot.entries if entry.kind == 'text'
        for line in host_hits(entry.text, 'e', True)]


def test_outline_and_read_by_lines_and_by_section(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    blob = retriever._entries['docs/cold/guide.adoc'].object_id
    outline = answer(retriever, 'outline', path='docs/cold/guide.adoc')
    assert outline['provenance']['sources'] == [{'path': 'docs/cold/guide.adoc', 'blob': blob}]
    assert outline['data'] == {
        'path': 'docs/cold/guide.adoc', 'blob': blob, 'title': 'The Guide', 'offset': 0,
        'headings': [{'level': 1, 'text': 'The Guide', 'anchor': None, 'line': 1},
                     {'level': 2, 'text': 'Introduction', 'anchor': 'intro', 'line': 6},
                     {'level': 3, 'text': 'Details', 'anchor': None, 'line': 12},
                     {'level': 2, 'text': 'Second part', 'anchor': 'second-part', 'line': 18}],
        'links': [{'target': 'other.adoc', 'line': 9}, {'target': 'notes.md#part', 'line': 9},
                  {'target': '{attr}/z.adoc', 'line': 10}],
        'total_records': 7, 'next_offset': None}
    later = answer(retriever, 'outline', path='docs/cold/guide.adoc', offset=3)['data']
    assert [h['text'] for h in later['headings']] == ['Second part'] and len(later['links']) == 3
    plain = answer(retriever, 'outline', path='docs/cold/a-b.txt')['data']
    assert (plain['title'], plain['headings'], plain['links']) == (None, [], [])

    lines = GUIDE.split('\n')
    section = answer(retriever, 'read', path='docs/cold/guide.adoc', section='intro')['data']
    # to the line before the next heading of the same or a higher level
    assert section['section'] == {'level': 2, 'text': 'Introduction', 'anchor': 'intro', 'line': 6,
                                  'start_line': 6, 'end_line': 17}
    assert section['content'] == '\n'.join(lines[5:17]) + '\n' and section['next_start_line'] is None
    assert answer(retriever, 'read', path='docs/cold/guide.adoc', section='Introduction')['data'] == section
    details = answer(retriever, 'read', path='docs/cold/guide.adoc', section='Details', line_count=2)['data']
    assert (details['start_line'], details['line_count'], details['next_start_line']) == (12, 2, 14)
    rest = answer(retriever, 'read', path='docs/cold/guide.adoc', section='Details', start_line=14)['data']
    assert rest['content'] == '\n'.join(lines[13:17]) + '\n' and rest['next_start_line'] is None
    last = answer(retriever, 'read', path='docs/cold/guide.adoc', section='second-part')['data']
    assert last['section']['end_line'] == len(lines) - 1 and last['content'].endswith('capitals.\n')
    whole = answer(retriever, 'read', path='docs/cold/guide.adoc')['data']
    assert whole['content'] == GUIDE and whole['total_lines'] == len(lines) - 1
    window = answer(retriever, 'read', path='docs/cold/guide.adoc', start_line=2, line_count=3)['data']
    assert window['content'] == ':toc:\n// a comment line, not a heading\n\n' and window['next_start_line'] == 5
    assert answer(retriever, 'read', path='docs/cold/crlf.txt')['data']['content'] == 'one\r\ntwo\r\n'
    assert refusal(retriever, 'read', path='docs/cold/notes.md', section='Part').code == retrieval.AMBIGUOUS_SECTION
    assert refusal(retriever, 'read', path='docs/cold/guide.adoc', section='intr').code == retrieval.SECTION_NOT_FOUND
    assert refusal(retriever, 'read', path='docs/cold/a-b.txt', section='x').code == retrieval.SECTION_NOT_FOUND
    assert refusal(retriever, 'read', path='docs/cold/guide.adoc', section='intro',
                   start_line=2).code == retrieval.INVALID_ARGUMENTS
    assert refusal(retriever, 'read', path='docs/cold/guide.adoc', start_line=99).code == retrieval.INVALID_ARGUMENTS


def test_context_names_roots_in_view_exclusions_counts_and_limits(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    data = answer(retriever, 'context')
    repo = tmp_path / 'repo'
    head = git(repo, 'rev-parse', 'HEAD')
    assert data['provenance'] == {
        'repository': 'reference', 'invocation': 'RUN-1/H001/INV-1', 'object_format': 'sha1', 'commit': head,
        'roots': [{'path': 'docs/cold', 'object': git(repo, 'rev-parse', f'{head}:docs/cold')},
                  {'path': 'docs/other', 'object': git(repo, 'rev-parse', f'{head}:docs/other')}]}
    context = data['data']
    assert context['hop_base'] == head and context['tools'] == list(TOOLS)
    assert context['unicode_version'] == unicodedata.unidata_version
    assert context['limits'] == {name: getattr(LIMITS, name) for name in retrieval.RetrievalLimits.__annotations__}
    cold = context['roots'][0]
    assert cold['not_served_in_view'] == ['docs/cold/visible'] and cold['type'] == 'tree'
    assert cold['classes']['text'] == {'entries': 8, 'bytes': sum(
        entry.size for entry in retriever.snapshot.entries if entry.kind == 'text' and entry.root == 'docs/cold')}
    assert cold['classes']['submodule'] == {'entries': 1, 'bytes': 0}
    assert context['roots'][1]['not_served_in_view'] == []
    record = retriever.snapshot_record()
    assert record['entries'] == 15 and record['roots'][0]['classes'] == cold['classes']
    assert record['build_seconds'] >= 0 and record['peak_output_bytes'] > 0


# -- TX-14: not_served and nothing hidden --------------------------------------

NOT_SERVED_PATHS = ('README.md', 'src', 'src/app.py', 'docs', 'docs/cold/visible', 'docs/cold/visible/readme.adoc',
                    'docs/cold/visible/absent', 'docs/cold/reviews', 'docs/cold/reviews/secret-review.adoc',
                    'docs/cold/reviews/nested/deep-review.adoc', 'docs/cold/reviews/absent', 'docs/absent',
                    'docs/coldx', '.github/x')


def test_paths_outside_a_root_or_inside_an_exclusion_are_never_answered(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    messages = set()
    for path in NOT_SERVED_PATHS:
        for tool, arguments in (('list', {}), ('find', {'query': 'e'}), ('search', {'query': 'e'}), ('outline', {}),
                                ('read', {}), ('read', {'section': 'Secret'})):
            result = refusal(retriever, tool, path=path, **arguments)
            assert result.code == retrieval.NOT_SERVED, (tool, path)
            messages.add(result.message.replace(path, '<path>'))
    # one message for every such path: existing or not, in view or hidden
    assert messages == {'<path> is not served by this retrieval server'}
    assert refusal(retriever, 'read', path='docs/cold/absent.adoc').code == retrieval.NOT_FOUND


def test_no_answer_names_a_hidden_sub_path_or_carries_excluded_content(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    texts = []
    for tool, arguments in (('context', {}), ('list', {}), ('list', {'path': 'docs/cold'}),
                            ('find', {'query': 'review'}), ('find', {'query': 'secret'}), ('find', {'query': 'docs'}),
                            ('search', {'query': 'e', 'context_lines': 2})):
        result = retriever.call(tool, arguments)
        assert isinstance(result, RetrievalAnswer)
        texts.append(result.text)
    # a search answer repeats its query, so these are checked by their hits
    for mark in (HIDDEN_MARK, VISIBLE_MARK, OUTSIDE_MARK, 'secret-review'):
        data = answer(retriever, 'search', query=mark)['data']
        assert (data['hits'], data['total']) == ([], 0)
    assert answer(retriever, 'find', query='secret')['data']['matches'] == []
    for path in (entry.path for entry in retriever.snapshot.entries if entry.kind == 'text'):
        texts += [retriever.call('read', {'path': path}).text, retriever.call('outline', {'path': path}).text]
    joined = '\n'.join(texts)
    for name in HIDDEN_NAMES + (HIDDEN_MARK, VISIBLE_MARK, OUTSIDE_MARK):
        assert name not in joined, name
    assert 'docs/cold/visible' in texts[0]  # the in-view exclusion is named by context only


# -- TX-16: caps -----------------------------------------------------------------

def test_answers_stay_below_the_cap_and_a_first_record_beyond_it_is_refused(tmp_path, monkeypatch):
    long_line = 'w' * (LIMITS.answer_chars + 100)
    files = {f'docs/many/{"n" * 180}-{index:03d}.md': f'# T{index}\n' for index in range(250)}
    files.update({
        'docs/long.txt': ''.join(f'{index:05d} ' + 'x' * 200 + '\n' for index in range(500)),
        'docs/one-line.txt': long_line + '\nshort\n',
        'docs/wide.txt': 'a' * 5_000 + 'NEEDLE' + 'b' * 5_000 + '\n' + '\U0001F600' * 400 + 'NEEDLE\n',
    })
    install_fake_bwrap(tmp_path, monkeypatch)
    repo = build_repository(tmp_path, files)
    retriever = retrieval.start(grant_for(repo, roots=(ServedRoot('docs'),)))
    listing = answer(retriever, 'list', path='docs/many')
    assert listing['truncated'] is True and 0 < len(listing['data']['entries']) < 250
    assert listing['data']['next_offset'] == len(listing['data']['entries'])
    assert len(paged(retriever, 'list', 'entries', path='docs/many')) == 250
    text = answer(retriever, 'read', path='docs/long.txt')
    assert text['truncated'] is True and text['data']['content'].endswith('\n')
    assert text['data']['next_start_line'] == text['data']['line_count'] + 1
    assert refusal(retriever, 'read', path='docs/one-line.txt').code == retrieval.OUTPUT_TRUNCATED
    assert answer(retriever, 'read', path='docs/one-line.txt', start_line=2)['data']['content'] == 'short\n'
    hits = answer(retriever, 'search', query='needle', path='docs/wide.txt', context_lines=2)['data']['hits']
    assert [hit['line'] for hit in hits] == [1, 2]
    for hit in hits:
        assert len(hit['text']) == LIMITS.excerpt_chars and 'NEEDLE' in hit['text']
        assert hit['text'] == retriever._entries['docs/wide.txt'].text.split('\n')[hit['line'] - 1][
            hit['text_start']:hit['text_start'] + LIMITS.excerpt_chars]
        for line in hit['before'] + hit['after']:
            assert len(line['text']) <= LIMITS.excerpt_chars
    assert hits[0]['line_length'] == 10_006


def test_refusal_messages_are_bounded_in_every_measure(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    path = 'x/' + 'y' * 4_094
    assert git_read.path_error(path) is None
    result = refusal(retriever, 'read', path=path)
    assert result.code == retrieval.NOT_SERVED and result.message.endswith('[message truncated]')
    for message in ('x' * 10_000, '\U0001F600' * 3_000):
        assert git_read.text_size(retrieval._bounded_message(message)) <= LIMITS.error_chars
    assert git_read.text_size(RetrievalStartRefused('x', 'y' * 9_000).message) <= LIMITS.error_chars


@pytest.mark.parametrize('tool, arguments, code', [
    ('grep', {}, retrieval.INVALID_ARGUMENTS),
    ('context', {'x': 1}, retrieval.INVALID_ARGUMENTS),
    ('list', ['x'], retrieval.INVALID_ARGUMENTS),
    ('list', {'limit': 251}, retrieval.INVALID_ARGUMENTS),
    ('list', {'offset': -1}, retrieval.INVALID_ARGUMENTS),
    ('list', {'path': '../x'}, retrieval.INVALID_PATH),
    ('list', {'path': 'docs/'}, retrieval.INVALID_PATH),
    ('list', {'path': 'docs/.git/x'}, retrieval.INVALID_PATH),
    ('find', {}, retrieval.INVALID_ARGUMENTS),
    ('find', {'query': ''}, retrieval.INVALID_ARGUMENTS),
    ('find', {'query': 'q' * 201}, retrieval.INVALID_ARGUMENTS),
    ('find', {'query': 'a\nb'}, retrieval.INVALID_ARGUMENTS),
    ('find', {'query': '\ud800'}, retrieval.INVALID_ARGUMENTS),
    ('find', {'query': 'x', 'limit': 101}, retrieval.INVALID_ARGUMENTS),
    ('search', {'query': 'x', 'case_sensitive': 'yes'}, retrieval.INVALID_ARGUMENTS),
    ('search', {'query': 'x', 'context_lines': 3}, retrieval.INVALID_ARGUMENTS),
    ('search', {'query': 'x', 'regex': True}, retrieval.INVALID_ARGUMENTS),
    ('outline', {}, retrieval.INVALID_ARGUMENTS),
    ('read', {'path': 'docs/cold/guide.adoc', 'line_count': 501}, retrieval.INVALID_ARGUMENTS),
    ('read', {'path': 'docs/cold/guide.adoc', 'start_line': 0}, retrieval.INVALID_ARGUMENTS),
    ('read', {'path': 'docs/cold/guide.adoc', 'section': ''}, retrieval.INVALID_ARGUMENTS),
])
def test_invalid_calls_are_refused_by_name(tmp_path, monkeypatch, tool, arguments, code):
    retriever = started(tmp_path, monkeypatch)
    result = retriever.call(tool, arguments)
    assert isinstance(result, RetrievalRefusal) and result.code == code
    assert git_read.text_size(result.message) <= LIMITS.error_chars


def test_the_per_hop_budgets_refuse_by_name(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    monkeypatch.setattr(retrieval, 'LIMITS', replace(LIMITS, calls_per_hop=3))
    for _ in range(3):
        assert isinstance(retriever.call('context'), RetrievalAnswer)
    assert retriever.call('context').code == retrieval.BUDGET_EXHAUSTED
    assert retriever.call('read', {'path': '../x'}).code == retrieval.BUDGET_EXHAUSTED
    (tmp_path / 'second').mkdir()
    fresh = started(tmp_path / 'second', monkeypatch)
    monkeypatch.setattr(retrieval, 'LIMITS', replace(LIMITS, answered_bytes_per_hop=10))
    assert isinstance(fresh.call('context'), RetrievalAnswer)
    assert fresh.call('context').code == retrieval.BUDGET_EXHAUSTED and fresh.calls == 1


def test_totals_are_exact_below_the_cap_and_capped_above(tmp_path, monkeypatch):
    retriever = started(tmp_path, monkeypatch)
    monkeypatch.setattr(retrieval, 'LIMITS', replace(LIMITS, counted_total=4))
    listing = answer(retriever, 'list', limit=2)['data']
    assert (listing['total'], listing['total_capped'], listing['next_offset']) == (4, True, 2)
    hits = answer(retriever, 'search', query='e')['data']
    assert hits['total'] == 4 and hits['total_capped'] is True and len(hits['hits']) > 4
    few = answer(retriever, 'search', query='strasse')['data']
    assert (few['total'], few['total_capped']) == (3, False)


def test_the_compute_bound_ends_a_scan_explicitly(tmp_path, monkeypatch):
    install_fake_bwrap(tmp_path, monkeypatch)
    clock = SteppingClock(0.0)
    retriever = retrieval.start(grant_for(reference(tmp_path)), clock=clock)
    clock.step = LIMITS.request_seconds / 3
    first = answer(retriever, 'search', query='e')
    assert first['truncated'] is True and first['data']['total'] is None and first['data']['hits']
    assert first['data']['next_offset'] == len(first['data']['hits'])
    assert refusal(retriever, 'search', query='e', offset=500).code == retrieval.OUTPUT_TRUNCATED
    found = answer(retriever, 'find', query='docs')
    assert found['data']['total'] is not None  # entries are checked against the clock in blocks


# -- determinism ---------------------------------------------------------------

CALLS = [('context', {}), ('list', {}), ('list', {'limit': 3, 'offset': 2}), ('find', {'query': 'e'}),
         ('search', {'query': 'e', 'context_lines': 1}), ('search', {'query': 'STRASSE', 'case_sensitive': True}),
         ('outline', {'path': 'docs/cold/guide.adoc'}), ('read', {'path': 'docs/cold/guide.adoc', 'section': 'intro'}),
         ('read', {'path': 'docs/cold/absent'}), ('read', {'path': 'src/app.py'})]

CHILD = '''
import json, sys
from workflow_coordinator import git_read, retrieval
bwrap, grant = sys.argv[1], json.loads(sys.argv[2])
real = git_read._find_executable
git_read._find_executable = lambda name: bwrap if name == 'bwrap' else real(name)
grant['roots'] = tuple(retrieval.ServedRoot(r['path'], tuple(r['excluded_in_view']), tuple(r['excluded_hidden']))
                       for r in grant['roots'])
retriever = retrieval.start(retrieval.RetrievalGrant(**grant))
out = []
for tool, arguments in json.loads(sys.argv[3]):
    result = retriever.call(tool, arguments)
    out.append(result.text if isinstance(result, retrieval.RetrievalAnswer) else [result.code, result.message])
print(json.dumps(out))
'''


def results(retriever) -> list:
    out = []
    for tool, arguments in CALLS:
        result = retriever.call(tool, arguments)
        out.append(result.text if isinstance(result, RetrievalAnswer) else [result.code, result.message])
    return out


def test_answers_are_identical_across_two_runs_and_two_processes(tmp_path, monkeypatch):
    bwrap = install_fake_bwrap(tmp_path, monkeypatch)
    grant = grant_for(reference(tmp_path))
    first, second = results(retrieval.start(grant)), results(retrieval.start(grant))
    assert first == second
    payload = {name: getattr(grant, name) for name in RetrievalGrant.__annotations__ if name != 'roots'}
    payload['roots'] = [{'path': root.path, 'excluded_in_view': list(root.excluded_in_view),
                         'excluded_hidden': list(root.excluded_hidden)} for root in grant.roots]
    source = Path(retrieval.__file__).resolve().parents[1]
    for seed in ('1', '2'):
        environment = {**os.environ, 'PYTHONHASHSEED': seed, 'PYTHONPATH': str(source),
                       'PYTHONDONTWRITEBYTECODE': '1'}
        child = subprocess.run([sys.executable, '-B', '-c', CHILD, str(bwrap), json.dumps(payload),
                                json.dumps(CALLS)], env=environment, capture_output=True, text=True, check=False)
        assert child.returncode == 0, child.stderr
        assert json.loads(child.stdout) == first
