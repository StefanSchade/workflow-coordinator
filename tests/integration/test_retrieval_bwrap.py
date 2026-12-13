"""Integration tests of the retrieval core with real temporary repositories,
the real Git and the real ``bwrap`` (slice CX3 of FTR-WFC-CONTEXT-SCULPTING).

TX-12 (the snapshot equals the host's ``git ls-tree -r -l`` of the served
roots at the Hop base minus the excluded sub-paths, with the classes), the
confined half of TX-13 to TX-16, TX-17 (fixtures at 40,000 entries and at
128 MiB of text build within the limits, their build time is reported, one
more refuses by name) and TX-18 (hostile repository configuration changes no
answer and runs no program; ``sha256`` repositories and linked worktrees).

The fixtures are the Git read suite's: its reference repository and its
hostile programs placed inside the common Git directory, which the Git view
binds, so a program Git were to start would exist in the view and print its
marker into Git's output. Like the other real-``bwrap`` suites these need a
host where ``bwrap`` can create a user namespace; the authoring agent's own
sandbox cannot, so the Coordinator's task check is their authoritative
execution.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from workflow_coordinator import execution_boundary, git_read, retrieval
from workflow_coordinator.retrieval import LIMITS, RetrievalAnswer, RetrievalGrant, RetrievalStartRefused, ServedRoot
from tests.integration.test_git_read_bwrap import (
    HOSTILE_KINDS, MARK, add_linked_worktree, build_reference, commit_all, git, git_bytes, hostile_program,
    host_environment, make_hostile,
)
from tests.unit.test_retrieval_core import CALLS, CHILD


pytestmark = [
    pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING"),
    pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host"),
]

# The reference repository's served roots: two directories with an in-view
# and a hidden exclusion, a gitlink's directory, and two file roots whose
# names a pathspec would otherwise read as magic or as an option.
ROOTS = (
    ServedRoot('docs', excluded_in_view=('docs/side.md',), excluded_hidden=('docs/ü-notes.md',)),
    ServedRoot('src'),
    ServedRoot('vendor'),
    ServedRoot(':(glob)*.md'),
    ServedRoot('-n.txt'),
)
HIDDEN_TEXT = 'Grüße'


def grant_for(fixture: dict, roots=ROOTS, name: str = 'reference') -> RetrievalGrant:
    checkout = fixture['checkout']
    run_root = fixture['root'] / 'run-state'
    run_root.mkdir(exist_ok=True)
    log = run_root / 'retrieval.jsonl'
    log.touch()
    return RetrievalGrant(
        repository=name, run_id='RUN-test', hop_id='H002', invocation_id='INV-test', phase='implement',
        git_dir=os.path.realpath(git(checkout, 'rev-parse', '--absolute-git-dir')),
        common_dir=os.path.realpath(git(checkout, 'rev-parse', '--path-format=absolute', '--git-common-dir')),
        hop_base=git(checkout, 'rev-parse', 'HEAD'), run_baseline=fixture['baseline'], call_log=str(log),
        roots=roots)


class Recorder:
    """Records every argument vector and every result of the confined
    runner during a snapshot build."""

    def __init__(self, monkeypatch) -> None:
        self.argv: list[list[str]] = []
        self.calls: list[tuple[str, ...]] = []
        self.output = bytearray()
        original_argv, original_run = git_read._confined_argv, git_read.run_confined_git

        def confined_argv(view, status_fd, args):
            argv = original_argv(view, status_fd, args)
            self.argv.append(argv)
            return argv

        def run(view, args, **keywords):
            self.calls.append(tuple(args))
            result = original_run(view, args, **keywords)
            self.output += result.stdout + result.stderr
            return result

        monkeypatch.setattr(git_read, '_confined_argv', confined_argv)
        monkeypatch.setattr(git_read, 'run_confined_git', run)


def answer(retriever, tool: str, **arguments) -> dict:
    result = retriever.call(tool, arguments)
    assert isinstance(result, RetrievalAnswer), (tool, arguments, result)
    assert git_read.text_size(result.text) <= LIMITS.answer_chars
    return json.loads(result.text)


def matrix(retriever) -> list[str]:
    out = []
    for tool, arguments in (('context', {}), ('list', {}), ('find', {'query': 'md'}), ('search', {'query': 'e'}),
                            ('search', {'query': 'LINE', 'case_sensitive': True}),
                            ('outline', {'path': 'docs/guide.md'}), ('read', {'path': 'src/app.py'}),
                            ('read', {'path': 'docs/guide.md', 'section': 'Guide'}), ('read', {'path': 'docs/side.md'}),
                            ('read', {'path': 'README.md'})):
        result = retriever.call(tool, arguments)
        out.append(result.text if isinstance(result, RetrievalAnswer) else f'{result.code}: {result.message}')
    return out


def host_listing(checkout: Path, roots) -> list[tuple]:
    """The host's ``git ls-tree -r -l`` of the roots at HEAD, minus the
    excluded sub-paths, ordered by path bytes."""
    output = git_bytes(checkout, '-c', 'core.quotePath=false', '--literal-pathspecs', 'ls-tree', '-r', '-l', '-z',
                       'HEAD', '--', *(root.path for root in roots))
    entries = []
    for record in output.split(b'\0')[:-1]:
        head, path = record.split(b'\t', 1)
        mode, kind, oid, size = head.decode().split()
        name = path.decode()
        root = next(root for root in roots if name == root.path or name.startswith(root.path + '/'))
        if any(name == item or name.startswith(item + '/') for item in root.exclusions):
            continue
        entries.append((path, name, mode, kind, oid, None if size == '-' else int(size)))
    return [entry[1:] for entry in sorted(entries)]


def snapshot_listing(retriever) -> list[tuple]:
    return [(entry.path, entry.mode, 'commit' if entry.kind == 'submodule' else 'blob', entry.object_id, entry.size)
            for entry in retriever.snapshot.entries]


# -- TX-12, TX-18: the snapshot equals the host's tree listing ---------------

@pytest.mark.parametrize('kind', ['reference', 'linked_worktree', 'sha256'])
def test_the_snapshot_equals_the_hosts_tree_listing_of_the_served_roots(tmp_path, monkeypatch, kind):
    reference = build_reference(tmp_path, object_format='sha256' if kind == 'sha256' else 'sha1')
    fixture = add_linked_worktree(reference) if kind == 'linked_worktree' else reference
    # the linked worktree's branch starts before the gitlink and the side branch
    roots = tuple(root for root in ROOTS if kind != 'linked_worktree' or root.path != 'vendor')
    grant = grant_for(fixture, roots=roots)
    recorder = Recorder(monkeypatch)
    retriever = retrieval.start(grant)
    checkout = fixture['checkout']
    expected = host_listing(checkout, grant.roots)
    assert snapshot_listing(retriever) == expected and expected
    assert 'docs/side.md' not in {entry[0] for entry in expected}
    kinds = {entry.path: entry.kind for entry in retriever.snapshot.entries}
    assert kinds.get('vendor/lib', 'submodule') == 'submodule'
    assert kinds[':(glob)*.md'] == 'text' and kinds['-n.txt'] == 'text'
    assert kinds['docs/guide.md'] == 'text' and kinds['src/app.py'] == 'text'
    head = git(checkout, 'rev-parse', 'HEAD')
    for root in retriever.snapshot.roots:
        assert root.object_id == git(checkout, 'rev-parse', f'{head}:{root.path}')
    for entry in retriever.snapshot.entries:
        if entry.kind == 'text':
            assert entry.text == git_bytes(checkout, 'cat-file', 'blob', entry.object_id).decode()
    context = answer(retriever, 'context')['data']
    assert context['object_format'] == ('sha256' if kind == 'sha256' else 'sha1')
    assert len(context['hop_base']) == (64 if kind == 'sha256' else 40)
    # every snapshot process ran confined: the generated system view and the
    # common Git directory, nothing of the checkout
    system = execution_boundary.system_view_args()
    assert [call[:2] for call in recorder.calls] == [('ls-tree', '-z'), ('ls-tree', '-r'), ('cat-file', '--batch')]
    assert recorder.argv
    for argv in recorder.argv:
        assert argv[6:6 + len(system)] == system
        tail = argv[6 + len(system):]
        binds = [tail[i + 1] for i in range(len(tail) - 2) if tail[i] in ('--bind', '--ro-bind', '--bind-try')]
        assert binds == [grant.common_dir]
        assert str(checkout) not in argv


def test_the_snapshot_never_reads_the_worktree(tmp_path):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    (repo / 'docs' / 'guide.md').write_text('# Changed in the worktree only\n')
    (repo / 'docs' / 'untracked.md').write_text('# Untracked\n')
    retriever = retrieval.start(grant_for(fixture))
    entries = {entry.path: entry for entry in retriever.snapshot.entries}
    assert entries['docs/guide.md'].text == '# Guide\n\nfirst\n' and 'docs/untracked.md' not in entries


def test_symlinks_are_listed_with_their_link_text_and_never_followed(tmp_path):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    (repo / 'docs' / 'escape').symlink_to(fixture['secret'])
    (repo / 'docs' / 'srclink').symlink_to('../src')
    commit_all(repo, 'chore: symlinks below a served root')
    retriever = retrieval.start(grant_for(fixture))
    listed = {entry['path']: entry for entry in answer(retriever, 'list', path='docs')['data']['entries']}
    assert listed['docs/escape']['class'] == 'symlink'
    assert listed['docs/escape']['link_target'] == str(fixture['secret'])
    assert listed['docs/srclink']['link_target'] == '../src'
    for path in ('docs/escape', 'docs/srclink'):
        assert retriever.call('read', {'path': path}).code == retrieval.NOT_A_TEXT_DOCUMENT
    assert retriever.call('read', {'path': 'docs/srclink/app.py'}).code == retrieval.NOT_FOUND
    everything = '\n'.join(matrix(retriever))
    assert 'HOST SECRET' not in everything
    for root in ('escape', 'srclink'):
        with pytest.raises(RetrievalStartRefused) as refused:
            retrieval.start(grant_for(fixture, roots=(ServedRoot(root),)))
        assert refused.value.code == retrieval.INVALID_GRANT


# -- TX-13, TX-14, TX-16 under confinement -----------------------------------

def test_answers_are_bounded_deterministic_and_never_name_the_hidden_path(tmp_path):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    first, second = matrix(retrieval.start(grant)), matrix(retrieval.start(grant))
    assert first == second
    joined = '\n'.join(first)
    assert HIDDEN_TEXT not in joined and 'notes.md' not in joined
    retriever = retrieval.start(grant)
    for path, code in (('docs/ü-notes.md', retrieval.NOT_SERVED), ('docs/side.md', retrieval.NOT_SERVED),
                       ('README.md', retrieval.NOT_SERVED), ('escape', retrieval.NOT_SERVED),
                       ('docs/absent', retrieval.NOT_FOUND)):
        assert retriever.call('read', {'path': path}).code == code, path
    for path in ('docs/ü-notes.md', 'docs/side.md', 'README.md', 'escape', 'other.txt'):
        assert retriever.call('list', {'path': path}).code == retrieval.NOT_SERVED, path
    assert answer(retriever, 'search', query=HIDDEN_TEXT)['data']['hits'] == []


def test_answers_are_identical_in_another_process(tmp_path):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    (repo / 'docs' / 'cold').mkdir()
    (repo / 'docs' / 'cold' / 'guide.adoc').write_text('= The Guide\n\n[[intro]]\n== Introduction\n\nStraße e\n')
    commit_all(repo, 'docs: a guide for the call list')
    grant = grant_for(fixture, roots=(ServedRoot('docs'),))
    retriever = retrieval.start(grant)
    here = [result.text if isinstance(result, RetrievalAnswer) else [result.code, result.message]
            for result in (retriever.call(tool, arguments) for tool, arguments in CALLS)]
    payload = {name: getattr(grant, name) for name in RetrievalGrant.__annotations__ if name != 'roots'}
    payload['roots'] = [{'path': root.path, 'excluded_in_view': list(root.excluded_in_view),
                         'excluded_hidden': list(root.excluded_hidden)} for root in grant.roots]
    bwrap = git_read._find_executable('bwrap')
    source = Path(retrieval.__file__).resolve().parents[1]
    environment = {**os.environ, 'PYTHONHASHSEED': '7', 'PYTHONPATH': str(source), 'PYTHONDONTWRITEBYTECODE': '1'}
    child = subprocess.run([sys.executable, '-B', '-c', CHILD, bwrap, json.dumps(payload), json.dumps(CALLS)],
                           env=environment, capture_output=True, text=True, check=False)
    assert child.returncode == 0, child.stderr
    assert json.loads(child.stdout) == here


# -- TX-17: the snapshot at its limits ---------------------------------------

def fast_import(repo: Path, chunks) -> None:
    process = subprocess.Popen(['git', 'fast-import', '--quiet'], cwd=repo, env=host_environment(),
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    for chunk in chunks:
        process.stdin.write(chunk)
    process.stdin.close()
    assert process.wait() == 0, process.stderr.read().decode(errors='replace')
    process.stderr.close()


def blob(path: str, content: bytes) -> bytes:
    return b'M 100644 inline ' + path.encode() + b'\ndata ' + str(len(content)).encode() + b'\n' + content + b'\n'


def commit(parent: str | None, message: str, files) -> list[bytes]:
    head = (b'commit refs/heads/main\ncommitter A <a@example.org> 1700000000 +0000\ndata '
            + str(len(message)).encode() + b'\n' + message.encode() + b'\n')
    return [head + (f'from {parent}\n'.encode() if parent else b''), *(blob(p, c) for p, c in files), b'\n']


def report(capsys, label: str, retriever, seconds: float) -> None:
    record = retriever.snapshot_record()
    with capsys.disabled():
        print(f'\n[CX3 TX-17] {label}: {record["entries"]} entries, {record["read_bytes"]} bytes read, '
              f'snapshot build {record["build_seconds"]:.2f} s (start with checks {seconds:.2f} s), '
              f'peak Git output {record["peak_output_bytes"]} bytes')


def test_a_snapshot_at_the_entry_limit_builds_and_one_more_entry_refuses(tmp_path, capsys):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    count = LIMITS.snapshot_entries
    files = ((f'big/d{index // 1000:03d}/f{index:05d}.txt', b'%d\n' % index) for index in range(count))
    fast_import(repo, commit(fixture['head'], 'chore: entries at the limit', files))
    grant = grant_for({**fixture, 'head': git(repo, 'rev-parse', 'HEAD')}, roots=(ServedRoot('big'),))
    began = time.monotonic()
    retriever = retrieval.start(grant)
    report(capsys, 'entries at the limit', retriever, time.monotonic() - began)
    assert len(retriever.snapshot.entries) == count
    assert retriever.snapshot.build_seconds < LIMITS.snapshot_seconds
    listing = answer(retriever, 'list', path='big')['data']
    assert listing['total'] == LIMITS.counted_total and listing['total_capped'] is True
    fast_import(repo, commit(git(repo, 'rev-parse', 'HEAD'), 'chore: one entry more',
                             [('big/one-more.txt', b'x\n')]))
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.start(grant_for({**fixture, 'head': git(repo, 'rev-parse', 'HEAD')}, roots=(ServedRoot('big'),)))
    assert refused.value.code == retrieval.SNAPSHOT_TOO_LARGE


def document(index: int, size: int) -> bytes:
    """An AsciiDoc text of exactly ``size`` bytes, distinct per ``index``,
    with a heading every 50 lines and a link every 10."""
    lines = [f'= Document {index}\n']
    number = 0
    total = len(lines[0])
    while total < size:
        number += 1
        line = (f'== Section {index}-{number}\n' if number % 50 == 0
                else f'{index:03d}-{number:06d} ' + 'text ' * 20
                + ('link:other.adoc[x]\n' if number % 10 == 5 else '\n'))
        lines.append(line)
        total += len(line)
    data = ''.join(lines).encode()
    return data[:size - 1] + b'\n'


def test_a_snapshot_at_the_text_limit_builds_and_one_more_byte_refuses(tmp_path, capsys):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    size = LIMITS.document_bytes
    count = LIMITS.snapshot_text_bytes // size
    assert count * size == LIMITS.snapshot_text_bytes
    files = ((f'text/doc-{index:03d}.adoc', document(index, size)) for index in range(count))
    fast_import(repo, commit(fixture['head'], 'docs: text at the limit', files))
    grant = grant_for({**fixture, 'head': git(repo, 'rev-parse', 'HEAD')}, roots=(ServedRoot('text'),))
    began = time.monotonic()
    retriever = retrieval.start(grant)
    report(capsys, 'text at the limit', retriever, time.monotonic() - began)
    assert retriever.snapshot.read_bytes == LIMITS.snapshot_text_bytes
    assert {entry.kind for entry in retriever.snapshot.entries} == {'text'}
    assert retriever.snapshot.build_seconds < LIMITS.snapshot_seconds
    began = time.monotonic()
    found = answer(retriever, 'search', query='SECTION 63-17000')['data']
    scan = time.monotonic() - began
    with capsys.disabled():
        print(f'[CX3 TX-17] case-folded search over {LIMITS.snapshot_text_bytes} bytes: {scan:.2f} s')
    assert found['total'] == 1 and found['hits'][0]['path'] == 'text/doc-063.adoc'
    assert scan < LIMITS.request_seconds
    section = answer(retriever, 'read', path='text/doc-063.adoc', section='Section 63-17000')['data']
    assert section['content'].startswith('== Section 63-17000\n') and section['line_count'] == 50
    fast_import(repo, commit(git(repo, 'rev-parse', 'HEAD'), 'docs: one byte more',
                             [('text/one-more.txt', b'\n')]))
    with pytest.raises(RetrievalStartRefused) as refused:
        retrieval.start(grant_for({**fixture, 'head': git(repo, 'rev-parse', 'HEAD')}, roots=(ServedRoot('text'),)))
    assert refused.value.code == retrieval.SNAPSHOT_TOO_LARGE


# -- TX-18: hostile configuration --------------------------------------------

@pytest.mark.parametrize('kind', HOSTILE_KINDS)
def test_hostile_configuration_runs_no_program(tmp_path, monkeypatch, kind):
    fixture = build_reference(tmp_path)
    markers = make_hostile(fixture, kind)
    recorder = Recorder(monkeypatch)
    retriever = retrieval.start(grant_for({**fixture, 'head': git(fixture['repo'], 'rev-parse', 'HEAD')}))
    texts = matrix(retriever)
    assert MARK.encode() not in recorder.output and MARK not in '\n'.join(texts)
    assert [marker for marker in markers if marker.exists()] == []


def test_attributes_filters_and_mailmap_change_no_answer(tmp_path, monkeypatch):
    fixture = build_reference(tmp_path)
    repo = fixture['repo']
    before = matrix(retrieval.start(grant_for(fixture)))
    program, marker = hostile_program(fixture, 'filter')
    (repo / '.gitattributes').write_text('* filter=hostile diff=hostile text eol=crlf\n')
    (repo / '.mailmap').write_text('Mapped Name <mapped@example.org> Ada Author <ada@example.org>\n')
    for key in ('clean', 'smudge', 'process'):
        git(repo, 'config', f'filter.hostile.{key}', str(program))
    git(repo, 'config', 'filter.hostile.required', 'true')
    git(repo, 'config', 'diff.hostile.textconv', str(program))
    git(repo, 'config', 'core.attributesFile', str(repo / '.gitattributes'))
    recorder = Recorder(monkeypatch)
    after = matrix(retrieval.start(grant_for(fixture)))
    assert after == before
    assert MARK.encode() not in recorder.output and not marker.exists()
