"""Real `bwrap` views with a restricted view (slice CX1 of
FTR-WFC-CONTEXT-SCULPTING): the A2 cases 1, 2, 4, 5, 6, 8 and 9 of the
design's case table in a plain clone (directory-form `.git`) and a linked
worktree (file-form `.git`), one below a staged repository root, and the
unchanged carry-back, scope observation and trusted commit (TX-2, TX-3,
TX-5, TX-6). The fixture is the design's A2 example: ``docs/reviews`` with
three earlier reviews, a fourth one and a README.

Like the other boundary suites these need a host where `bwrap` can create a
user namespace; the authoring agent's own sandbox cannot, so the
Coordinator's task check is their authoritative execution.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
from dataclasses import replace
from pathlib import Path, PurePosixPath

import pytest

from workflow_coordinator.execution_boundary import (
    Mount, MountMode, build_argv, carry_back, discard_staging, requires_staging, stage, validate,
)
from workflow_coordinator.git_facts import TrustedCommitError, trusted_commit
from workflow_coordinator.model import CommitIntent

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host")

SCRATCH = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
MARKER = 'NON-VISIBLE-CONTENT'
EARLIER = ('review_001.adoc', 'review_002.adoc', 'review_003.adoc')
FORMS = ['clone', 'worktree']

# Shell prelude of every script: ``listing DIR`` prints ``LS:DIR:a,b,`` (the
# entries the view shows, ``ls -A``, byte order).
PRELUDE = '''set -eu
export LC_ALL=C
listing() { printf 'LS:%s:' "$1"; ls -A "$1" | tr '\\n' ','; echo; }
'''


def _git(repository, *args):
    return subprocess.run(
        ('git', '-C', str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


def _identity(repository):
    _git(repository, 'config', 'user.email', 'fixture@example.invalid')
    _git(repository, 'config', 'user.name', 'Fixture')


def _checkout(tmp_path: Path, form: str) -> tuple[Path, Path]:
    """The committed A2 example in a real checkout; returns (checkout, the
    Git administration directory it uses). Every non-visible file carries
    ``MARKER``; no visible one does."""
    origin = tmp_path / 'origin'
    subprocess.run(('git', 'init', '-q', str(origin)), check=True, capture_output=True)
    _identity(origin)
    reviews = origin / 'docs' / 'reviews'
    for directory in ('old', 'drafts'):
        (reviews / directory).mkdir(parents=True)
    for name in EARLIER:
        (reviews / name).write_text(f'{MARKER} earlier verdict in {name}\n')
    (reviews / 'review_004.adoc').write_text('fourth review\n')
    (reviews / 'README.adoc').write_text('how reviews are written\n')
    (reviews / 'old' / 'notes.adoc').write_text(f'{MARKER} old notes\n')
    (reviews / 'drafts' / 'd.adoc').write_text('draft\n')
    (origin / 'docs' / 'guide.adoc').write_text('guide\n')
    (origin / 'docs' / 'secret.adoc').write_text(f'{MARKER} secret\n')
    (origin / 'top.txt').write_text(f'{MARKER} top\n')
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


def _fingerprint(directory: Path) -> dict[str, tuple[int, int, str]]:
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


def _porcelain(checkout: Path) -> list[str]:
    return sorted(line.strip() for line in subprocess.run(
        ('git', '-C', str(checkout), 'status', '--porcelain', '--untracked-files=all'),
        check=True, text=True, capture_output=True).stdout.splitlines())


def _boundary(checkout: Path, *, writable=(), creatable=(), nv=(), vx=()):
    granted = [Mount(checkout / path, PurePosixPath(str(checkout / path)), MountMode.WRITABLE) for path in writable]
    return validate(checkout, [*granted, SCRATCH], creatable=[checkout / path for path in creatable],
                    non_visible=[checkout / path for path in nv], visible_exceptions=[checkout / path for path in vx])


def _run(boundary, script: str, staging_root: Path):
    """The launcher's sequence, observable: stage, run, carry back, discard
    (or only run, when nothing is staged)."""
    command = ['/bin/sh', '-c', script]
    if not requires_staging(boundary):
        return subprocess.run(build_argv(boundary, command), capture_output=True, check=False), ()
    staging_root.mkdir()
    staged = replace(boundary, staging_root=staging_root)
    staging = stage(staged)
    try:
        result = subprocess.run(build_argv(staged, command), capture_output=True, check=False)
        notes = carry_back(staging)
    finally:
        discard_staging(staging_root)
    return result, notes


def _listings(stdout: bytes) -> dict[str, list[list[str]]]:
    shown: dict[str, list[list[str]]] = {}
    for line in stdout.decode().splitlines():
        if line.startswith('LS:'):
            path, _, names = line[3:].rpartition(':')
            shown.setdefault(path, []).append([name for name in names.split(',') if name])
    return shown


def _discarded(notes, path: Path) -> bool:
    return any('discarded' in note and note.endswith(f': {path}') for note in notes)


def _unreachable(*paths: Path) -> str:
    """Shell lines: each path is neither present nor readable."""
    return '\n'.join(
        f'if [ -e {path} ] || cat {path} >/dev/null 2>&1; then echo "reachable: {path}" >&2; exit 30; fi'
        for path in paths)


def _not_found_by_search(searched: Path, checkout: Path, *names: str) -> str:
    """Shell lines: ``grep -r`` over ``searched`` finds no non-visible
    content, and ``find`` over the whole repository finds none of
    ``names``."""
    patterns = ' -o '.join(f'-name {name}' for name in names)
    return (
        f'[ -z "$(grep -rl -D skip {MARKER} {searched} 2>/dev/null)" ] || {{ echo grep-found >&2; exit 31; }}\n'
        f'[ -z "$(find {checkout} {patterns} 2>/dev/null)" ] || {{ echo find-found >&2; exit 32; }}'
    )


@pytest.mark.parametrize('form', FORMS)
def test_cases_4_and_5_a_non_visible_directory_and_file_without_write_grants(tmp_path, form):
    """Case 4 (``docs/reviews`` non-visible, its README a visible exception,
    no write grant there) and case 5 (``docs/secret.adoc`` non-visible in a
    visible directory). Inside the view: the non-visible files are absent
    from ``ls``, ``find`` and ``grep -r`` and cannot be opened; the
    non-visible directory lists only its exception, which is readable;
    nothing in either filtered directory can be written, created or
    removed. On the host nothing changed."""
    checkout, git_admin = _checkout(tmp_path, form)
    docs, reviews = checkout / 'docs', checkout / 'docs' / 'reviews'
    admin_before = _fingerprint(git_admin)
    boundary = _boundary(checkout, nv=('docs/reviews', 'docs/secret.adoc'), vx=('docs/reviews/README.adoc',))
    unreachable = _unreachable(*(reviews / name for name in (*EARLIER, 'review_004.adoc')),
                               reviews / 'old' / 'notes.adoc', docs / 'secret.adoc')
    # ``top.txt`` is visible here and carries the marker: search below docs.
    searched = _not_found_by_search(docs, checkout, '"review_00*"', 'notes.adoc', 'secret.adoc')
    script = PRELUDE + f'''
cd {checkout}
listing {docs}
listing {reviews}
[ "$(cat {reviews}/README.adoc)" = "how reviews are written" ]
[ "$(cat {docs}/guide.adoc)" = "guide" ]
{unreachable}
{searched}
[ "$(grep -rl -D skip "how reviews are written" {checkout})" = "{reviews}/README.adoc" ] || exit 13
if (printf x > {reviews}/new.adoc) 2>/dev/null; then exit 14; fi
if mkdir {reviews}/new 2>/dev/null; then exit 15; fi
if (printf x > {docs}/new.adoc) 2>/dev/null; then exit 16; fi
if (printf x > {docs}/secret.adoc) 2>/dev/null; then exit 17; fi
if rm -f {reviews}/README.adoc 2>/dev/null; then exit 18; fi
if (printf x > {reviews}/README.adoc) 2>/dev/null; then exit 19; fi
if cat {checkout}/.git/HEAD 2>/dev/null; then exit 20; fi
'''
    result, notes = _run(boundary, script, tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    assert notes == ()
    shown = _listings(result.stdout)
    assert shown[str(docs)] == [['guide.adoc', 'reviews']]
    assert shown[str(reviews)] == [['README.adoc']]
    assert _fingerprint(git_admin) == admin_before
    assert _porcelain(checkout) == []
    assert (docs / 'secret.adoc').read_text() == f'{MARKER} secret\n'


@pytest.mark.parametrize('form', FORMS)
def test_case_5_at_the_repository_root(tmp_path, form):
    """Case 5 at the repository root, which is then a read-only filtered
    directory itself: the non-visible root file is absent and cannot be
    created again, the rest of the root is readable, the working directory
    is the repository, and `.git` stays masked inside the filtered root."""
    checkout, git_admin = _checkout(tmp_path, form)
    admin_before = _fingerprint(git_admin)
    boundary = _boundary(checkout, nv=('top.txt',))
    unreachable = _unreachable(checkout / 'top.txt')
    script = PRELUDE + f'''
listing {checkout}
[ "$(pwd)" = "{checkout}" ]
{unreachable}
[ "$(cat docs/guide.adoc)" = "guide" ]
[ "$(cat docs/reviews/review_004.adoc)" = "fourth review" ]
if (printf x > top.txt) 2>/dev/null; then exit 11; fi
if (printf x > new-top.txt) 2>/dev/null; then exit 12; fi
if mkdir new-directory 2>/dev/null; then exit 13; fi
if rm -rf docs 2>/dev/null; then exit 14; fi
if cat .git/HEAD 2>/dev/null; then exit 15; fi
if (printf x > .git/HEAD) 2>/dev/null; then exit 16; fi
if git -C {checkout} rev-parse HEAD >/dev/null 2>&1; then exit 17; fi
'''
    result, notes = _run(boundary, script, tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    assert _listings(result.stdout)[str(checkout)] == [['.git', 'docs']]
    assert _fingerprint(git_admin) == admin_before
    assert _porcelain(checkout) == []


@pytest.mark.parametrize('form', FORMS)
def test_cases_1_2_and_8_writes_inside_a_non_visible_directory(tmp_path, form):
    """Cases 1, 2 and 8 in the staged view of the non-visible
    ``docs/reviews``: the existing ``review_004.adoc`` is replaced
    atomically and carried back; ``review_005.adoc`` and
    ``2026/r.adoc`` (a new sub-directory) are created in the repository;
    the earlier reviews and the old notes stay absent from ``ls``, ``find``
    and ``grep -r`` and cannot be opened; the README is readable and cannot
    be written or removed. TX-5: an entry the agent writes under the name of
    a hidden review exists only in the view, is named as discarded and
    never copied. TX-6: the trusted commit takes exactly the authorized
    files."""
    checkout, git_admin = _checkout(tmp_path, form)
    reviews = checkout / 'docs' / 'reviews'
    earlier_before = {name: (reviews / name).read_bytes() for name in EARLIER}
    admin_before = _fingerprint(git_admin)
    boundary = _boundary(
        checkout, writable=('docs/reviews/review_004.adoc',),
        creatable=('docs/reviews/review_005.adoc', 'docs/reviews/2026/r.adoc'),
        nv=('docs/reviews',), vx=('docs/reviews/README.adoc',))
    unreachable = _unreachable(*(reviews / name for name in EARLIER), reviews / 'old' / 'notes.adoc')
    searched = _not_found_by_search(reviews, checkout, '"review_00[123].adoc"', 'notes.adoc')
    script = PRELUDE + f'''
cd {reviews}
listing {reviews}
[ "$(cat README.adoc)" = "how reviews are written" ]
[ "$(cat review_004.adoc)" = "fourth review" ]
{unreachable}
{searched}
printf 'fourth review, updated\\n' > review_004.adoc.tmp
mv -f review_004.adoc.tmp review_004.adoc
printf 'fifth review\\n' > review_005.adoc
mkdir 2026
printf 'new year review\\n' > 2026/r.adoc
if rm -f README.adoc 2>/dev/null; then exit 11; fi
if (printf x > README.adoc) 2>/dev/null; then exit 12; fi
printf 'written under a hidden name\\n' > review_001.adoc
[ "$(cat review_001.adoc)" = "written under a hidden name" ]
listing {reviews}
'''
    result, notes = _run(boundary, script, tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    assert _listings(result.stdout)[str(reviews)] == [
        ['README.adoc', 'review_004.adoc'],
        ['2026', 'README.adoc', 'review_001.adoc', 'review_004.adoc', 'review_005.adoc'],
    ]
    assert (reviews / 'review_004.adoc').read_text() == 'fourth review, updated\n'
    assert (reviews / 'review_005.adoc').read_text() == 'fifth review\n'
    assert (reviews / '2026' / 'r.adoc').read_text() == 'new year review\n'
    assert {name: (reviews / name).read_bytes() for name in EARLIER} == earlier_before
    assert _discarded(notes, reviews / 'review_001.adoc'), notes
    assert not any('not carried back' in note or 'not created' in note for note in notes), notes
    assert len(notes) == 1, notes
    assert not (tmp_path / 'staging').exists()
    assert _fingerprint(git_admin) == admin_before
    assert _porcelain(checkout) == [
        '?? docs/reviews/2026/r.adoc', '?? docs/reviews/review_005.adoc', 'M docs/reviews/review_004.adoc']

    allowed = ('docs/reviews/review_004.adoc', 'docs/reviews/review_005.adoc', 'docs/reviews/2026/r.adoc')
    base = _git(checkout, 'rev-parse', 'HEAD')
    with pytest.raises(TrustedCommitError, match='outside authorized scope'):
        trusted_commit(
            checkout, expected_repository=checkout, base_head=base, allowed_paths=allowed,
            intent=CommitIntent((*allowed, 'docs/reviews/review_001.adoc'), 'docs(review): WI-1 H004 review'),
            work_item_id='WI-1', hop_id='H004', phase='broad_review', requested_route='accept',
        )
    committed = trusted_commit(
        checkout, expected_repository=checkout, base_head=base, allowed_paths=allowed,
        intent=CommitIntent(allowed, 'docs(review): WI-1 H004 review'), work_item_id='WI-1', hop_id='H004',
        phase='broad_review', requested_route='accept',
    )
    assert set(committed.delta.changed_paths) == set(allowed)
    assert _porcelain(checkout) == []


@pytest.mark.parametrize('form', FORMS)
def test_case_6_a_writable_directory_inside_a_non_visible_directory(tmp_path, form):
    """Case 6: ``docs/reviews/drafts`` is a writable directory grant inside
    the non-visible ``docs/reviews``. The non-visible directory lists only
    the grant; the grant is writable (a new file, an atomic replace) and
    its writes reach the repository; nothing else in the non-visible
    directory can be read, created or removed."""
    checkout, git_admin = _checkout(tmp_path, form)
    reviews = checkout / 'docs' / 'reviews'
    admin_before = _fingerprint(git_admin)
    boundary = _boundary(checkout, writable=('docs/reviews/drafts',), nv=('docs/reviews',))
    unreachable = _unreachable(*(reviews / name for name in (*EARLIER, 'review_004.adoc', 'README.adoc')),
                               reviews / 'old' / 'notes.adoc')
    searched = _not_found_by_search(reviews, checkout, '"review_00*"', 'README.adoc', 'notes.adoc')
    script = PRELUDE + f'''
listing {reviews}
listing {reviews}/drafts
printf 'new draft\\n' > {reviews}/drafts/new.adoc
printf 'draft, edited\\n' > {reviews}/drafts/d.adoc.tmp
mv -f {reviews}/drafts/d.adoc.tmp {reviews}/drafts/d.adoc
{unreachable}
{searched}
if (printf x > {reviews}/new.adoc) 2>/dev/null; then exit 11; fi
if mkdir {reviews}/new 2>/dev/null; then exit 12; fi
if rmdir {reviews}/drafts 2>/dev/null; then exit 13; fi
'''
    result, notes = _run(boundary, script, tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    shown = _listings(result.stdout)
    assert shown[str(reviews)] == [['drafts']]
    assert shown[str(reviews / 'drafts')] == [['d.adoc']]
    assert (reviews / 'drafts' / 'new.adoc').read_text() == 'new draft\n'
    assert (reviews / 'drafts' / 'd.adoc').read_text() == 'draft, edited\n'
    assert _fingerprint(git_admin) == admin_before
    assert _porcelain(checkout) == ['?? docs/reviews/drafts/new.adoc', 'M docs/reviews/drafts/d.adoc']


@pytest.mark.parametrize('form', FORMS)
def test_case_9_below_a_staged_repository_root(tmp_path, form):
    """Case 9 below a staged repository root (a creation grant whose
    nearest existing directory is the root), together with case 5 twice: a
    non-visible root file and a non-visible file in ``docs``. The
    non-visible ``docs/reviews`` is mounted on top of the staged root by
    depth and lists only its exception; the hidden files are absent from
    every search and cannot be opened; ``docs`` cannot be written; `.git`
    stays masked; the authorized file is created in the repository, and an
    entry written under the hidden root file's name is named as discarded
    (TX-5)."""
    checkout, git_admin = _checkout(tmp_path, form)
    docs, reviews = checkout / 'docs', checkout / 'docs' / 'reviews'
    admin_before = _fingerprint(git_admin)
    boundary = _boundary(checkout, creatable=('src/game/one.rs',),
                         nv=('docs/reviews', 'top.txt', 'docs/secret.adoc'), vx=('docs/reviews/README.adoc',))
    unreachable = _unreachable(checkout / 'top.txt', docs / 'secret.adoc',
                               *(reviews / name for name in (*EARLIER, 'review_004.adoc')))
    # Every file carrying the marker is non-visible here: search everything.
    searched = _not_found_by_search(checkout, checkout, '"review_00*"', 'notes.adoc', 'secret.adoc', 'top.txt')
    script = PRELUDE + f'''
cd {checkout}
listing {checkout}
listing {docs}
listing {reviews}
[ "$(cat {reviews}/README.adoc)" = "how reviews are written" ]
[ "$(cat {docs}/guide.adoc)" = "guide" ]
{unreachable}
{searched}
mkdir -p src/game
printf 'one\\n' > src/game/one.rs.tmp
mv src/game/one.rs.tmp src/game/one.rs
if (printf x > docs/new.adoc) 2>/dev/null; then exit 11; fi
if (printf x > docs/reviews/new.adoc) 2>/dev/null; then exit 12; fi
if mkdir docs/new 2>/dev/null; then exit 13; fi
if cat .git/HEAD 2>/dev/null; then exit 14; fi
if (printf x > .git/HEAD) 2>/dev/null; then exit 15; fi
if git -C {checkout} rev-parse HEAD >/dev/null 2>&1; then exit 16; fi
printf 'written under a hidden name\\n' > top.txt
'''
    result, notes = _run(boundary, script, tmp_path / 'staging')
    assert result.returncode == 0, result.stderr
    shown = _listings(result.stdout)
    assert shown[str(checkout)] == [['.git', 'docs']]
    assert shown[str(docs)] == [['guide.adoc', 'reviews']]
    assert shown[str(reviews)] == [['README.adoc']]
    assert (checkout / 'src' / 'game' / 'one.rs').read_text() == 'one\n'
    assert (checkout / 'top.txt').read_text() == f'{MARKER} top\n'
    assert _discarded(notes, checkout / 'top.txt'), notes
    assert not any('not created' in note for note in notes), notes
    assert len(notes) == 1, notes
    assert _fingerprint(git_admin) == admin_before
    assert _porcelain(checkout) == ['?? src/game/one.rs']


@pytest.mark.parametrize('form', FORMS)
def test_carry_back_scope_observation_and_trusted_commit_are_unchanged_by_the_view(tmp_path, form):
    """TX-6: one Hop with an existing-file grant and two creation grants
    (one below the staged repository root), run twice on equal checkouts --
    without the fields and with ``docs/secret.adoc`` and
    ``docs/reviews/old`` non-visible around the grants. The carry-back notes,
    the repository afterwards, its observed status and the trusted commit
    are the same; only the view differs."""
    outcomes = []
    for label, view in (('plain', {}), ('view', {'nv': ('docs/secret.adoc', 'docs/reviews/old')})):
        base = tmp_path / label
        base.mkdir()
        checkout, _ = _checkout(base, form)
        boundary = _boundary(checkout, writable=('docs/reviews/review_004.adoc',),
                             creatable=('docs/reviews/review_005.adoc', 'src/x.rs'), **view)
        script = f'''
set -eu
cd {checkout}
printf 'fourth, updated\\n' > docs/reviews/review_004.adoc.tmp
mv -f docs/reviews/review_004.adoc.tmp docs/reviews/review_004.adoc
printf 'fifth\\n' > docs/reviews/review_005.adoc
mkdir -p src
printf 'x\\n' > src/x.rs
printf stray > docs/reviews/stray.adoc
printf stray > src/stray.rs
if [ -e docs/secret.adoc ]; then echo secret=shown; else echo secret=absent; fi
if [ -e docs/reviews/old/notes.adoc ]; then echo old=shown; else echo old=absent; fi
'''
        result, notes = _run(boundary, script, base / 'staging')
        assert result.returncode == 0, result.stderr
        allowed = ('docs/reviews/review_004.adoc', 'docs/reviews/review_005.adoc', 'src/x.rs')
        status = _porcelain(checkout)
        committed = trusted_commit(
            checkout, expected_repository=checkout, base_head=_git(checkout, 'rev-parse', 'HEAD'),
            allowed_paths=allowed, intent=CommitIntent(allowed, 'feat(review): WI-1 H001 reviews'),
            work_item_id='WI-1', hop_id='H001', phase='implement', requested_route='done',
        )
        files = sorted(
            (path.relative_to(checkout).as_posix(), path.read_bytes())
            for path in checkout.rglob('*') if path.is_file() and '.git' not in path.relative_to(checkout).parts)
        outcomes.append({
            'stdout': result.stdout.decode(),
            'notes': sorted(note.replace(str(checkout), '<checkout>') for note in notes),
            'status': status,
            'committed': sorted(committed.delta.changed_paths),
            'files': files,
        })
    plain, restricted = outcomes
    assert plain['stdout'] == 'secret=shown\nold=shown\n'
    assert restricted['stdout'] == 'secret=absent\nold=absent\n'
    for key in ('notes', 'status', 'committed', 'files'):
        assert plain[key] == restricted[key], key
    assert plain['notes'] == sorted(
        'execution boundary: discarded an entry created inside the view that is not an authorized file '
        f'(not copied to the repository): <checkout>/{path}' for path in ('docs/reviews/stray.adoc', 'src/stray.rs'))
    assert plain['status'] == [
        '?? docs/reviews/review_005.adoc', '?? src/x.rs', 'M docs/reviews/review_004.adoc']
    assert plain['committed'] == sorted(allowed)
