"""The restricted view of the execution boundary (slice CX1 of
FTR-WFC-CONTEXT-SCULPTING): `validate`'s refusals, the argument vector of
staged views and filtered directories, and the carry-back's discard naming.

No `bwrap` process runs here; the real views are shown by
``tests/integration/test_context_view_bwrap.py``. The byte identity of every
vector without the new fields is pinned by the launch, system-view and
staging goldens (``test_launch_golden_baseline.py``), which this slice does
not change; the tests below add the field-level half (TX-1).
"""
from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path, PurePosixPath
from unittest.mock import patch

import pytest

from workflow_coordinator import execution_boundary
from workflow_coordinator.execution_boundary import (
    BoundaryConfigurationError, GIT_FILE_MASK_SOURCE, Mount, MountMode, build_argv, carry_back,
    discard_staging, requires_staging, stage, validate,
)
from workflow_coordinator.execution_launcher import BoundaryGrant, derive_boundary_grant, validate_grant
from workflow_coordinator.resource_plan import EnvironmentPlan, ResourcePlanError, resolve_resource_plan

SCRATCH = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)
REVIEWS = 'docs/reviews'
EARLIER = ('review_001.adoc', 'review_002.adoc', 'review_003.adoc')


def _repository(tmp_path: Path, *, git_file: bool = False) -> Path:
    """The A2 example of the design: ``docs/reviews`` with three earlier
    reviews, a fourth one, a README, a directory of old notes, a drafts
    directory and a sub-directory; beside it a guide, a secret file and a
    symlink; a file at the repository root."""
    repo = tmp_path / 'repo'
    reviews = repo / REVIEWS
    for directory in ('old', 'drafts', 'sub'):
        (reviews / directory).mkdir(parents=True)
    if git_file:
        (repo / '.git').write_text('gitdir: /elsewhere/.git/worktrees/x\n')
    else:
        (repo / '.git').mkdir()
    for name in (*EARLIER, 'review_004.adoc', 'README.adoc'):
        (reviews / name).write_text(f'{name}\n')
    (reviews / 'old' / 'notes.adoc').write_text('old notes\n')
    (reviews / 'drafts' / 'd.adoc').write_text('draft\n')
    (reviews / 'sub' / 'keep.adoc').write_text('keep\n')
    (repo / 'docs' / 'guide.adoc').write_text('guide\n')
    (repo / 'docs' / 'secret.adoc').write_text('secret\n')
    os.symlink('guide.adoc', repo / 'docs' / 'link.adoc')
    (repo / 'top.txt').write_text('top\n')
    return repo


def _boundary(repo: Path, *, writable=(), creatable=(), nv=(), vx=(), mounts=(), non_visible=None, **kwargs):
    """``nv`` and ``vx`` are repository-relative; ``non_visible`` passes
    values to `validate()` as they are."""
    granted = [Mount(repo / path, PurePosixPath(str(repo / path)), MountMode.WRITABLE) for path in writable]
    return validate(
        repo, [*granted, *mounts, SCRATCH], creatable=[repo / path for path in creatable],
        non_visible=[repo / path for path in nv] if non_visible is None else non_visible,
        visible_exceptions=[repo / path for path in vx], **kwargs)


def _staged(boundary, tmp_path: Path):
    """(boundary with its staging root, the staging) -- or (boundary, None)."""
    if not requires_staging(boundary):
        return boundary, None
    root = tmp_path / 'staging'
    root.mkdir()
    staged = replace(boundary, staging_root=root)
    return staged, stage(staged)


_ARITY = {'--bind': 3, '--ro-bind': 3, '--symlink': 3, '--tmpfs': 2, '--remount-ro': 2, '--size': 2}


def _view_ops(argv, repo: Path, staging_root: Path | None = None) -> list[tuple[str, ...]]:
    """The vector from the repository bind to ``--chdir`` as operations, with
    the repository shown as ``R`` and the staging root as ``S``."""
    start = next(index for index in range(len(argv) - 2)
                 if argv[index:index + 3] == ['--ro-bind', str(repo), str(repo)])
    end = argv.index('--chdir')
    ops, index = [], start
    while index < end:
        width = _ARITY[argv[index]]
        ops.append(tuple(argv[index:index + width]))
        index += width

    def short(value: str) -> str:
        if staging_root is not None and (value == str(staging_root) or value.startswith(f'{staging_root}/')):
            return 'S' + value[len(str(staging_root)):]
        if value == str(repo) or value.startswith(f'{repo}/'):
            return 'R' + value[len(str(repo)):]
        return value

    return [tuple(short(value) for value in op) for op in ops]


_GIT_MASK = [('--tmpfs', 'R/.git'), ('--remount-ro', 'R/.git')]
_PRIVATE_TMP = [('--size', str(execution_boundary.DEFAULT_TMP_SIZE_BYTES)), ('--tmpfs', '/tmp')]


def _bind(path: str) -> tuple[str, str, str]:
    return ('--ro-bind', f'R/{path}', f'R/{path}')


# -- TX-1: without the fields nothing changes ----------------------------------

@pytest.mark.parametrize('shape', [
    {}, {'writable': ('docs/reviews/review_004.adoc',)}, {'writable': ('docs/reviews/drafts',)},
    {'creatable': ('docs/reviews/new.adoc',)}, {'creatable': ('src/game/one.rs',)},
    {'writable': ('docs/reviews/review_004.adoc', 'docs/reviews/drafts'),
     'creatable': ('docs/new/a.adoc', 'src/x.rs')},
])
@pytest.mark.parametrize('git_file', [False, True])
def test_empty_fields_change_no_vector_no_staging_and_no_field(tmp_path: Path, shape, git_file):
    """TX-1, the field-level half: a boundary validated without the new
    arguments and one validated with both empty carry empty tuples and build
    the same vector; staging omits nothing, and no read-only filtered
    directory exists. The goldens pin that vector to today's bytes."""
    repo = _repository(tmp_path, git_file=git_file)
    implicit = _boundary(repo, **shape)
    explicit = _boundary(repo, nv=(), vx=(), **shape)
    assert implicit == explicit
    assert implicit.non_visible == () and implicit.visible_exceptions == ()
    plan = execution_boundary._view_plan(implicit)
    assert plan.readonly == () and plan.shown_hidden == frozenset()
    staged, staging = _staged(implicit, tmp_path)
    argv = build_argv(staged, ['/bin/true'])
    assert argv == build_argv(replace(explicit, staging_root=staged.staging_root), ['/bin/true'])
    remounted = [argv[index + 1] for index, arg in enumerate(argv) if arg == '--remount-ro']
    assert remounted == ([] if git_file else [f'{repo}/.git']) + ['/']
    tmpfs = [argv[index + 1] for index, arg in enumerate(argv) if arg == '--tmpfs']
    assert tmpfs == ([] if git_file else [f'{repo}/.git']) + ['/tmp']
    if staging is not None:
        assert staging.omitted == ()
        discard_staging(staging.root)


def test_the_grant_fields_default_to_empty_and_derive_boundary_grant_leaves_them_empty(tmp_path: Path):
    repo = _repository(tmp_path)
    assert BoundaryGrant(mode='bubblewrap', repository=repo).non_visible_repository_paths == ()
    assert BoundaryGrant(mode='bubblewrap', repository=repo).visible_exception_repository_paths == ()
    for mode in ('direct', 'bubblewrap'):
        grant = derive_boundary_grant(mode=mode, repository=repo, authorized_scope=('docs/reviews/review_004.adoc',))
        assert grant.non_visible_repository_paths == ()
        assert grant.visible_exception_repository_paths == ()


def test_validate_grant_passes_both_fields_to_the_boundary(tmp_path: Path):
    repo = _repository(tmp_path)
    grant = BoundaryGrant(
        mode='bubblewrap', repository=repo, writable_repository_paths=('docs/reviews/review_004.adoc',),
        non_visible_repository_paths=('docs/secret.adoc', REVIEWS),
        visible_exception_repository_paths=('docs/reviews/README.adoc',))
    validated = validate_grant(grant)
    assert validated.non_visible == (repo / REVIEWS, repo / 'docs' / 'secret.adoc')
    assert validated.visible_exceptions == (repo / 'docs' / 'reviews' / 'README.adoc',)
    with pytest.raises(BoundaryConfigurationError, match='non-visible path lies outside the repository'):
        validate_grant(replace(grant, non_visible_repository_paths=('/elsewhere',)))
    with pytest.raises(BoundaryConfigurationError, match='non-visible path is or lies inside a writable grant'):
        validate_grant(replace(grant, non_visible_repository_paths=('docs/reviews/review_004.adoc',)))


# -- TX-4: every refusal by name ----------------------------------------------

def _refusal_cases():
    return [
        ('dot-dot', lambda repo: {'nv': ('../elsewhere',)}, 'non-visible path must be an absolute repository path'),
        ('outside-absolute', lambda repo: {'non_visible_absolute': (repo.parent / 'elsewhere',)},
         'non-visible path lies outside the repository'),
        ('root', lambda repo: {'non_visible_absolute': (repo,)}, 'not be its root'),
        ('relative', lambda repo: {'non_visible_absolute': (Path('docs'),)},
         'non-visible path must be an absolute repository path'),
        ('not-a-path', lambda repo: {'non_visible_absolute': (42,)},
         'non-visible path must be an absolute repository path'),
        ('git-directory', lambda repo: {'nv': ('.git',)}, 'non-visible path passes through .git'),
        ('below-git', lambda repo: {'nv': ('.git/config',)}, 'non-visible path passes through .git'),
        ('nested-git', lambda repo: {'nv': ('docs/.git',)}, 'non-visible path passes through .git'),
        ('symlink', lambda repo: {'nv': ('docs/link.adoc',)}, 'non-visible path is or passes through a symlink'),
        ('through-symlink', lambda repo: {'nv': ('docs/alias/review_001.adoc',)},
         'non-visible path is or passes through a symlink'),
        ('absent', lambda repo: {'nv': ('docs/missing.adoc',)}, 'non-visible path does not exist'),
        ('fifo', lambda repo: {'nv': ('docs/pipe',)},
         'non-visible path is not an existing regular file or real directory'),
        ('below-a-file', lambda repo: {'nv': ('top.txt/x',)},
         'non-visible path is not an existing regular file or real directory'),
        ('equals-file-grant', lambda repo: {'writable': ('docs/reviews/review_004.adoc',),
                                            'nv': ('docs/reviews/review_004.adoc',)},
         'non-visible path is or lies inside a writable grant'),
        ('equals-directory-grant', lambda repo: {'writable': ('docs/reviews/drafts',), 'nv': ('docs/reviews/drafts',)},
         'non-visible path is or lies inside a writable grant'),
        ('inside-directory-grant', lambda repo: {'writable': ('docs/reviews',), 'nv': ('docs/reviews/old',)},
         'non-visible path is or lies inside a writable grant'),
        ('equals-creation-grant', lambda repo: {'creatable': ('docs/new.adoc',), 'nv': ('docs/new.adoc',)},
         'non-visible path is or lies inside a creation grant'),
        ('inside-creation-grant', lambda repo: {'creatable': ('docs/new',), 'nv': ('docs/new/x.adoc',)},
         'non-visible path is or lies inside a creation grant'),
        ('inside-read-only-mount', lambda repo: {'read_only': ('docs',), 'nv': (REVIEWS,)},
         'non-visible path overlaps another mount'),
        ('equals-read-only-mount', lambda repo: {'read_only': (REVIEWS,), 'nv': (REVIEWS,)},
         'non-visible path overlaps another mount'),
        ('contains-read-only-mount', lambda repo: {'read_only': ('docs/reviews/old',), 'nv': (REVIEWS,)},
         'non-visible path overlaps another mount'),
        ('exception-dot-dot', lambda repo: {'nv': (REVIEWS,), 'vx': ('../elsewhere',)},
         'visible exception must be an absolute repository path'),
        ('exception-git', lambda repo: {'nv': (REVIEWS,), 'vx': ('.git',)}, 'visible exception passes through .git'),
        ('exception-symlink', lambda repo: {'nv': ('docs',), 'vx': ('docs/link.adoc',)},
         'visible exception is or passes through a symlink'),
        ('exception-absent', lambda repo: {'nv': (REVIEWS,), 'vx': ('docs/reviews/missing.adoc',)},
         'visible exception does not exist'),
        ('exception-equals-file-grant', lambda repo: {
            'writable': ('docs/reviews/review_004.adoc',), 'nv': (REVIEWS,), 'vx': ('docs/reviews/review_004.adoc',)},
         'visible exception is or lies inside a writable grant'),
        ('exception-inside-directory-grant', lambda repo: {
            'writable': ('docs/reviews/drafts',), 'nv': (REVIEWS,), 'vx': ('docs/reviews/drafts/d.adoc',)},
         'visible exception is or lies inside a writable grant'),
        # Without a non-visible path: one around the exception would overlap
        # the mount itself and be refused first.
        ('exception-overlaps-read-only-mount', lambda repo: {
            'read_only': ('docs/reviews/sub',), 'vx': ('docs/reviews/sub/keep.adoc',)},
         'visible exception overlaps another mount'),
        ('exception-not-inside', lambda repo: {'nv': (REVIEWS,), 'vx': ('docs/guide.adoc',)},
         'visible exception does not lie inside a non-visible path'),
        ('exception-without-non-visible', lambda repo: {'vx': ('docs/guide.adoc',)},
         'visible exception does not lie inside a non-visible path'),
        ('exception-is-a-non-visible-path', lambda repo: {'nv': (REVIEWS,), 'vx': (REVIEWS,)},
         'restricted view names the same path twice'),
        ('duplicate-non-visible', lambda repo: {'nv': (REVIEWS, REVIEWS)}, 'restricted view names the same path twice'),
        ('duplicate-exception', lambda repo: {'nv': (REVIEWS,), 'vx': ('docs/reviews/README.adoc',) * 2},
         'restricted view names the same path twice'),
    ]


@pytest.mark.parametrize('name, arguments, message', _refusal_cases(), ids=[case[0] for case in _refusal_cases()])
def test_every_restricted_view_refusal_is_raised_by_validate_by_name(tmp_path: Path, name, arguments, message):
    """TX-4: each refusal of the plan's scope list, raised by `validate()`
    before anything is built or spawned."""
    repo = _repository(tmp_path)
    (repo.parent / 'elsewhere').mkdir()
    os.symlink('reviews', repo / 'docs' / 'alias')
    os.mkfifo(repo / 'docs' / 'pipe')
    spec = arguments(repo)
    mounts = [Mount(repo / path, PurePosixPath(str(repo / path)), MountMode.READ_ONLY)
              for path in spec.pop('read_only', ())]
    absolute = spec.pop('non_visible_absolute', None)
    if absolute is not None:
        spec['non_visible'] = absolute
    with patch('subprocess.run') as spawn, pytest.raises(BoundaryConfigurationError, match=message):
        _boundary(repo, mounts=mounts, **spec)
    spawn.assert_not_called()


def test_the_channel_and_every_host_path_cannot_reach_a_restricted_view_path(tmp_path: Path):
    """The channel and every other host path are outside the repository by
    `validate()`'s own earlier checks, so they cannot overlap a restricted
    view path; a channel inside the repository is refused before the view is
    examined. The private ``/tmp`` and the external scratch destination are
    in the set every view path is checked against."""
    repo = _repository(tmp_path)
    with pytest.raises(BoundaryConfigurationError, match='provider channel directory overlaps the repository'):
        _boundary(repo, nv=(REVIEWS,), provider_channel=repo / 'docs' / 'reviews' / 'old')
    channel = tmp_path / 'channel'
    channel.mkdir()
    external = tmp_path / 'external'
    external.mkdir()
    boundary = _boundary(repo, nv=(REVIEWS,), provider_channel=channel, external_scratch=external)
    assert boundary.non_visible == (repo / REVIEWS,)


def test_validate_accepts_nesting_and_write_grants_inside_and_sorts_both_fields(tmp_path: Path):
    """Accepted: a non-visible path that contains file, directory and
    creation grants (V-2), nested non-visible paths, a non-visible path
    inside a visible exception, and a non-visible path that is a creation
    grant's nearest existing directory. Both tuples are sorted."""
    repo = _repository(tmp_path)
    boundary = _boundary(
        repo, writable=('docs/reviews/review_004.adoc', 'docs/reviews/drafts'),
        creatable=('docs/reviews/review_005.adoc', 'docs/reviews/2026/r.adoc'),
        nv=('docs/reviews/old', 'docs/secret.adoc', 'docs', REVIEWS, 'docs/reviews/sub/keep.adoc'),
        vx=('docs/reviews/sub', 'docs/guide.adoc'))
    assert boundary.non_visible == tuple(repo / path for path in (
        'docs', REVIEWS, 'docs/reviews/old', 'docs/reviews/sub/keep.adoc', 'docs/secret.adoc'))
    assert boundary.visible_exceptions == (repo / 'docs' / 'guide.adoc', repo / 'docs' / 'reviews' / 'sub')


def test_execution_steps_revalidate_both_fields(tmp_path: Path):
    """`_revalidated` carries both fields: a hand-built boundary cannot bypass
    the refusals, and a non-visible path that vanished after validation is
    refused at `build_argv()` rather than silently dropped."""
    repo = _repository(tmp_path)
    boundary = _boundary(repo, nv=('docs/secret.adoc',))
    with pytest.raises(BoundaryConfigurationError, match='passes through .git'):
        build_argv(replace(boundary, non_visible=(repo / '.git',)), ['/bin/true'])
    with pytest.raises(BoundaryConfigurationError, match='does not lie inside a non-visible path'):
        build_argv(replace(boundary, visible_exceptions=(repo / 'top.txt',)), ['/bin/true'])
    (repo / 'docs' / 'secret.adoc').unlink()
    with pytest.raises(BoundaryConfigurationError, match='non-visible path does not exist'):
        build_argv(boundary, ['/bin/true'])


# -- the argument vector: filtered directories and their order ------------------

def test_cases_4_and_5_read_only_filtered_directories(tmp_path: Path):
    """Case 4 (a non-visible directory with a visible exception, no write
    grant there) and case 5 (one non-visible file in a visible directory):
    each a ``--tmpfs`` with read-only binds of the shown entries only, the
    non-visible directory's name kept by its own filtered directory, the
    ``--remount-ro`` after the mounts loop and before the root's."""
    repo = _repository(tmp_path)
    boundary = _boundary(repo, nv=(REVIEWS, 'docs/secret.adoc'), vx=('docs/reviews/README.adoc',))
    assert _view_ops(build_argv(boundary, ['/bin/true']), repo) == [
        ('--ro-bind', 'R', 'R'),
        ('--tmpfs', 'R/docs'),
        _bind('docs/guide.adoc'),
        ('--symlink', 'guide.adoc', 'R/docs/link.adoc'),
        ('--tmpfs', 'R/docs/reviews'),
        _bind('docs/reviews/README.adoc'),
        *_GIT_MASK, *_PRIVATE_TMP,
        ('--remount-ro', 'R/docs'), ('--remount-ro', 'R/docs/reviews'),
        ('--remount-ro', '/'),
    ]
    assert not requires_staging(boundary)


def test_cases_1_2_and_8_the_staged_view_binds_only_its_shown_entries(tmp_path: Path):
    """Cases 1, 2 and 8: an existing file grant, a creation grant and a
    creation grant in a new sub-directory, all inside the non-visible
    ``docs/reviews``: its staged view binds only the visible exception;
    every earlier review and every non-visible directory is not shown, and
    the staging records those names. No ``--tmpfs`` is added: the staged
    view is the filtered directory's writable form."""
    repo = _repository(tmp_path)
    boundary = _boundary(
        repo, writable=('docs/reviews/review_004.adoc',),
        creatable=('docs/reviews/review_005.adoc', 'docs/reviews/2026/r.adoc'),
        nv=(REVIEWS,), vx=('docs/reviews/README.adoc',))
    staged, staging = _staged(boundary, tmp_path)
    assert _view_ops(build_argv(staged, ['/bin/true']), repo, staged.staging_root) == [
        ('--ro-bind', 'R', 'R'),
        ('--bind', 'S/view-0', 'R/docs/reviews'),
        _bind('docs/reviews/README.adoc'),
        *_GIT_MASK, *_PRIVATE_TMP,
        ('--remount-ro', '/'),
    ]
    assert staging.omitted == ((repo / REVIEWS, ('drafts', 'old', *EARLIER, 'sub')),)
    assert sorted(path.name for path in (staged.staging_root / 'view-0').iterdir()) == ['review_004.adoc']
    discard_staging(staging.root)


def test_case_6_a_writable_directory_is_bound_on_top_of_its_filtered_directory(tmp_path: Path):
    repo = _repository(tmp_path)
    boundary = _boundary(repo, writable=('docs/reviews/drafts',), nv=(REVIEWS,))
    assert _view_ops(build_argv(boundary, ['/bin/true']), repo) == [
        ('--ro-bind', 'R', 'R'),
        ('--tmpfs', 'R/docs/reviews'),
        _bind('docs/reviews/drafts'),
        *_GIT_MASK,
        ('--bind', 'R/docs/reviews/drafts', 'R/docs/reviews/drafts'),
        *_PRIVATE_TMP,
        ('--remount-ro', 'R/docs/reviews'),
        ('--remount-ro', '/'),
    ]


@pytest.mark.parametrize('git_file', [False, True])
def test_case_9_and_a_staged_repository_root_with_a_non_visible_root_file(tmp_path: Path, git_file):
    """Case 9 below a staged repository root: the root's staged view omits
    the non-visible ``top.txt`` and does not bind ``docs`` (its own
    read-only filtered directory, which hides ``docs/secret.adoc``, provides
    it); the non-visible ``docs/reviews`` is mounted on top, by depth; the
    `.git` mask still follows every filtered directory."""
    repo = _repository(tmp_path, git_file=git_file)
    boundary = _boundary(repo, creatable=('src/game/one.rs',),
                         nv=(REVIEWS, 'top.txt', 'docs/secret.adoc'), vx=('docs/reviews/README.adoc',))
    staged, staging = _staged(boundary, tmp_path)
    mask = [('--ro-bind', GIT_FILE_MASK_SOURCE, 'R/.git')] if git_file else _GIT_MASK
    assert _view_ops(build_argv(staged, ['/bin/true']), repo, staged.staging_root) == [
        ('--ro-bind', 'R', 'R'),
        ('--bind', 'S/view-0', 'R'),
        ('--tmpfs', 'R/docs'),
        _bind('docs/guide.adoc'),
        ('--symlink', 'guide.adoc', 'R/docs/link.adoc'),
        ('--tmpfs', 'R/docs/reviews'),
        _bind('docs/reviews/README.adoc'),
        *mask, *_PRIVATE_TMP,
        ('--remount-ro', 'R/docs'), ('--remount-ro', 'R/docs/reviews'),
        ('--remount-ro', '/'),
    ]
    assert staging.omitted == ((repo, ('top.txt',)),)
    discard_staging(staging.root)


def test_staged_views_and_filtered_directories_form_one_depth_ordered_sequence(tmp_path: Path):
    """Staged views (the repository root, ``docs/reviews``) and read-only
    filtered directories (``docs``, ``docs/reviews/old``) interleave
    shallowest first; a staged view keeps its index among staged views; a
    non-visible directory inside a staged view is not bound there."""
    repo = _repository(tmp_path)
    boundary = _boundary(
        repo, writable=('docs/reviews/review_004.adoc',), creatable=('docs/reviews/review_005.adoc', 'src/x.rs'),
        nv=('docs/secret.adoc', 'docs/reviews/old'))
    staged, staging = _staged(boundary, tmp_path)
    assert _view_ops(build_argv(staged, ['/bin/true']), repo, staged.staging_root) == [
        ('--ro-bind', 'R', 'R'),
        ('--bind', 'S/view-0', 'R'),
        _bind('top.txt'),
        ('--tmpfs', 'R/docs'),
        _bind('docs/guide.adoc'),
        ('--symlink', 'guide.adoc', 'R/docs/link.adoc'),
        _bind('docs/reviews'),
        ('--bind', 'S/view-1', 'R/docs/reviews'),
        _bind('docs/reviews/README.adoc'),
        _bind('docs/reviews/drafts'),
        *(_bind(f'docs/reviews/{name}') for name in EARLIER),
        _bind('docs/reviews/sub'),
        ('--tmpfs', 'R/docs/reviews/old'),
        *_GIT_MASK, *_PRIVATE_TMP,
        ('--remount-ro', 'R/docs'), ('--remount-ro', 'R/docs/reviews/old'),
        ('--remount-ro', '/'),
    ]
    assert staging.omitted == ()
    discard_staging(staging.root)


def test_a_deep_exception_shows_only_the_way_to_it(tmp_path: Path):
    """Every non-visible directory between a non-visible root and a deeper
    exception is a read-only filtered directory showing only the way on."""
    repo = _repository(tmp_path)
    boundary = _boundary(repo, nv=('docs',), vx=('docs/reviews/sub/keep.adoc',))
    assert _view_ops(build_argv(boundary, ['/bin/true']), repo) == [
        ('--ro-bind', 'R', 'R'),
        ('--tmpfs', 'R/docs'), ('--tmpfs', 'R/docs/reviews'), ('--tmpfs', 'R/docs/reviews/sub'),
        _bind('docs/reviews/sub/keep.adoc'),
        *_GIT_MASK, *_PRIVATE_TMP,
        ('--remount-ro', 'R/docs'), ('--remount-ro', 'R/docs/reviews'), ('--remount-ro', 'R/docs/reviews/sub'),
        ('--remount-ro', '/'),
    ]


def test_nested_non_visible_paths_and_a_visible_region_inside_one(tmp_path: Path):
    """A non-visible path inside another one, with no exception between
    them, has no effect of its own (its name is not shown); one inside a
    visible exception is filtered again."""
    repo = _repository(tmp_path)
    redundant = _boundary(repo, nv=('docs', REVIEWS))
    assert _view_ops(build_argv(redundant, ['/bin/true']), repo) == [
        ('--ro-bind', 'R', 'R'), ('--tmpfs', 'R/docs'), *_GIT_MASK, *_PRIVATE_TMP,
        ('--remount-ro', 'R/docs'), ('--remount-ro', '/'),
    ]
    region = _boundary(repo, nv=('docs', 'docs/reviews/old'), vx=(REVIEWS,))
    assert _view_ops(build_argv(region, ['/bin/true']), repo) == [
        ('--ro-bind', 'R', 'R'), ('--tmpfs', 'R/docs'), _bind(REVIEWS), ('--tmpfs', 'R/docs/reviews/old'),
        *_GIT_MASK, *_PRIVATE_TMP,
        ('--remount-ro', 'R/docs'), ('--remount-ro', 'R/docs/reviews/old'), ('--remount-ro', '/'),
    ]


def test_a_non_visible_file_at_the_repository_root_filters_the_root_and_keeps_git_masked(tmp_path: Path):
    repo = _repository(tmp_path)
    boundary = _boundary(repo, nv=('top.txt',))
    assert _view_ops(build_argv(boundary, ['/bin/true']), repo) == [
        ('--ro-bind', 'R', 'R'), ('--tmpfs', 'R'), _bind('docs'),
        *_GIT_MASK, *_PRIVATE_TMP,
        ('--remount-ro', 'R'), ('--remount-ro', '/'),
    ]


# -- TX-5 and TX-6: carry-back ---------------------------------------------------

def test_an_entry_created_under_a_non_visible_name_is_named_as_discarded_and_never_copied(tmp_path: Path):
    """TX-5: in the staged view of the non-visible ``docs/reviews``, entries
    created under the names of hidden siblings -- a file, a directory -- are
    named as discarded, and the hidden originals are untouched. bwrap's mount
    point of a shown entry is not named. Without the view the same name is a
    real entry's mount point and is not named, as today."""
    repo = _repository(tmp_path)
    reviews = repo / REVIEWS
    before = {name: (reviews / name).read_bytes() for name in EARLIER}
    boundary = _boundary(repo, writable=('docs/reviews/review_004.adoc',), nv=(REVIEWS,),
                         vx=('docs/reviews/README.adoc',))
    staged, staging = _staged(boundary, tmp_path)
    view = staged.staging_root / 'view-0'
    (view / 'README.adoc').write_text('')  # bwrap's mount point of the shown exception
    (view / 'review_001.adoc').write_text('created inside the view\n')
    (view / 'old').mkdir()
    notes = carry_back(staging)
    discard_staging(staging.root)
    assert sorted(note for note in notes if 'discarded' in note) == [
        'execution boundary: discarded an entry created inside the view that is not an authorized file '
        f'(not copied to the repository): {reviews / name}' for name in ('old', 'review_001.adoc')]
    assert len(notes) == 2
    assert {name: (reviews / name).read_bytes() for name in EARLIER} == before
    assert sorted(path.name for path in (reviews / 'old').iterdir()) == ['notes.adoc']

    plain = _boundary(repo, writable=('docs/reviews/review_004.adoc',))
    root = tmp_path / 'staging-plain'
    root.mkdir()
    plain_staging = stage(replace(plain, staging_root=root))
    (root / 'view-0' / 'review_001.adoc').write_text('')
    assert carry_back(plain_staging) == ()
    discard_staging(root)


def test_the_mount_point_of_a_shown_non_visible_directory_is_not_named(tmp_path: Path):
    """Case 9's staged view: bwrap creates the mount point of the
    non-visible ``docs/reviews`` (its own filtered directory) inside the
    staged view of ``docs``; it keeps its name and is not discarded."""
    repo = _repository(tmp_path)
    boundary = _boundary(repo, creatable=('docs/new.adoc',), nv=(REVIEWS, 'docs/secret.adoc'))
    staged, staging = _staged(boundary, tmp_path)
    assert staging.omitted == ((repo / 'docs', ('secret.adoc',)),)
    view = staged.staging_root / 'view-0'
    for name in ('guide.adoc', 'reviews'):
        (view / name).mkdir() if name == 'reviews' else (view / name).write_text('')
    (view / 'secret.adoc').write_text('created inside the view\n')
    notes = carry_back(staging)
    discard_staging(staging.root)
    assert notes == (
        'execution boundary: discarded an entry created inside the view that is not an authorized file '
        f'(not copied to the repository): {repo / "docs" / "secret.adoc"}',)
    assert (repo / 'docs' / 'secret.adoc').read_text() == 'secret\n'


@pytest.mark.parametrize('git_file', [False, True])
def test_carry_back_of_file_and_creation_grants_is_unchanged_by_the_view(tmp_path: Path, git_file):
    """TX-6, the deterministic half: the same provider effects in the staged
    views carry back the same files with the same notes, with and without a
    restricted view around the grants."""
    outcomes = []
    for label, view in (('plain', {}), ('view', {'nv': (REVIEWS, 'top.txt'), 'vx': ('docs/reviews/README.adoc',)})):
        base = tmp_path / label
        base.mkdir()
        repo = _repository(base, git_file=git_file)
        boundary = _boundary(repo, writable=('docs/reviews/review_004.adoc',),
                             creatable=('docs/reviews/review_005.adoc', 'src/game/one.rs'), **view)
        staged, staging = _staged(boundary, base)
        views = dict(staging.views)
        reviews_view, root_view = views[repo / REVIEWS], views[repo]
        (reviews_view / 'review_004.adoc').write_text('edited\n')
        (reviews_view / 'review_005.adoc').write_text('created\n')
        (root_view / 'src' / 'game').mkdir(parents=True)
        (root_view / 'src' / 'game' / 'one.rs').write_text('one\n')
        (reviews_view / 'stray.adoc').write_text('stray\n')
        notes = carry_back(staging)
        discard_staging(staging.root)
        files = sorted(
            (path.relative_to(repo).as_posix(), path.read_bytes())
            for path in repo.rglob('*') if path.is_file() and '.git' not in path.relative_to(repo).parts)
        outcomes.append(([note.replace(str(repo), 'R') for note in notes], files))
    assert outcomes[0] == outcomes[1]
    notes, files = outcomes[0]
    assert notes == ['execution boundary: discarded an entry created inside the view that is not an '
                     'authorized file (not copied to the repository): R/docs/reviews/stray.adoc']
    assert ('docs/reviews/review_004.adoc', b'edited\n') in files
    assert ('docs/reviews/review_005.adoc', b'created\n') in files
    assert ('src/game/one.rs', b'one\n') in files


# -- resource plan: a direct grant carrying the view is refused -----------------

_ENVIRONMENT = EnvironmentPlan(passed_names=('PATH', 'HOME', 'USER', 'LANG'))


@pytest.mark.parametrize('field, carried', [
    ('non_visible_repository_paths', 'carries non-visible paths'),
    ('visible_exception_repository_paths', 'carries visible exceptions'),
])
def test_a_direct_grant_carrying_a_restricted_view_is_refused(field, carried):
    grant = BoundaryGrant(mode='direct', repository=Path('/work/repo'), **{field: ('docs/reviews',)})
    with pytest.raises(ResourcePlanError, match=f'a direct launch reads nothing from the grant, which {carried}'):
        resolve_resource_plan(adapter='codex_cli', grant=grant, environment=_ENVIRONMENT)


def test_a_bubblewrap_grant_carrying_a_restricted_view_describes_the_same_resources():
    plain = BoundaryGrant(mode='bubblewrap', repository=Path('/work/repo'), writable_repository_paths=('src',))
    restricted = replace(plain, non_visible_repository_paths=('docs/reviews',),
                         visible_exception_repository_paths=('docs/reviews/README.adoc',))
    assert resolve_resource_plan(adapter='codex_cli', grant=restricted, environment=_ENVIRONMENT) == \
        resolve_resource_plan(adapter='codex_cli', grant=plain, environment=_ENVIRONMENT)
    with pytest.raises(ResourcePlanError, match='non-visible path entry'):
        resolve_resource_plan(adapter='codex_cli', grant=replace(plain, non_visible_repository_paths=('/abs',)),
                              environment=_ENVIRONMENT)
    with pytest.raises(ResourcePlanError, match='visible exception must be a tuple'):
        resolve_resource_plan(adapter='codex_cli', grant=replace(plain, visible_exception_repository_paths=['x']),
                              environment=_ENVIRONMENT)
