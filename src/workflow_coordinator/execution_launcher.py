"""Provider-neutral launcher seam between a CLI adapter and the boundary.

One pure transformation (`prepare`, dispatching on `plan.grant.mode` alone),
two implementations of it (`prepare_direct`, `prepare_bubblewrap`), and the
Coordinator-side derivation of the value they consume (`derive_boundary_grant`).
Nothing here owns process handling: each adapter keeps its own
``subprocess.Popen`` call, stream wiring and kill sequence; this module only
computes the ``argv``/``cwd``/``environment`` it should use. Its one
filesystem effect is the staging of writable *file* grants and creation
grants (see `execution_boundary.stage`): `prepare_bubblewrap` creates the
private, Coordinator-owned staging directory, and the adapter calls `finish`
once the process has exited to carry the authorized files back (creating an
authorized new file and its missing parents) and remove it.

``prepare_direct`` reads nothing from the grant, so an adapter constructed
without one (``boundary=None``) behaves exactly as it does without this
module at all -- which is why an unrecognised mode is a refusal, never a
silent direct launch.

`classify_writable_scope` is the one reading of a phase's writable scope
against the checkout (existing file, existing directory, file to create,
absent declared durable artifact); `derive_boundary_grant` builds the grant
from it, and the Front Door uses it read-only to report and refuse an
unconstructible boundary before a Run is admitted. `effective_context_view`
reads a phase's declared ``context_view`` paths against the same checkout and
computes its effective view (`model.effective_view`, CX2 of
FTR-WFC-CONTEXT-SCULPTING), which `derive_boundary_grant` then applies.

`plan_artifact_directories`/`prepare_artifact_directories` are the trusted
pre-dispatch preparation of the *parent directories* of the executing
phase's own already-authorized durable artifact paths
(`WI-WFC-BETA2-RAD-001`,
`docs/backlog/BUG-WFC-CLAUDE-REVIEWER-NEW-ARTIFACT-DIRECTORY.adoc`). They
create directory structure only, never content, and grant nothing: the
Coordinator still decides and validates the paths, the provider still writes
the file itself, and the artifact's existence and its mutation in the trusted
commit stay independently verified. The Coordinator calls them before
`derive_boundary_grant`, so the derived grant sees the prepared
constellation -- which makes an absent artifact's directory grant narrower
(its own parent instead of a higher ancestor), never broader.

The per-invocation *work area* (slice S2 of
`docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc`,
<<target-work-areas>>, D3) is the second filesystem effect owned here:
`create_work_area` makes a fresh, exclusive, owner-only host-disk directory
for one invocation under `work_area_root`, `release_work_area` measures it
(bytes, entries, inode availability; a capped walk) and removes it without
following a symlink, and `sweep_work_areas` removes what an earlier,
interrupted process left behind -- only entries this mechanism created,
recognised by their lock file, and never one whose owner is still alive.
The Coordinator's dispatch frame (`operator.py`) owns the lifecycle; an
adapter used outside it provisions its own area through the same functions.
Budgets are configured limits that are measured and reported; nothing here
enforces a storage bound.

A *provider-state area* (slice S4) is the same mechanism under its own name
(`provider_state_area_name`): created, measured, removed and swept by the
functions above, carried on `BoundaryGrant.provider_state` and bound by the
boundary at its own fixed destination, never at ``/tmp/s``.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Mapping, Sequence

from . import execution_boundary
from .execution_boundary import BoundaryConfigurationError, Mount, MountMode
from .model import ContextView, ViewDeclaration, ViewPathFact, ViewPathKind, ViewWriteSet, effective_view

if TYPE_CHECKING:
    # `resource_plan` imports this module at run time; the annotation alone
    # needs the name.
    from .resource_plan import ResourcePlan

DIRECT = "direct"
BUBBLEWRAP = "bubblewrap"
BOUNDARY_MODES = (DIRECT, BUBBLEWRAP)


@dataclass(frozen=True)
class BoundaryGrant:
    """Coordinator-computed per invocation; the security content of this slice.

    ``writable_host_paths`` is reserved: Slice A authorizes no writable
    mount kind outside the repository beyond the external scratch root and
    the provider channel, both carried on their own dedicated fields, so
    this must stay empty here -- ``prepare_bubblewrap`` refuses otherwise.

    ``external_scratch`` is the invocation's work area (S2): set by the
    Coordinator's dispatch frame once it has created the area, in either
    mode, and bound at ``/tmp/s`` under ``bubblewrap``. ``None`` means the
    Coordinator provided none; an adapter used outside the dispatch frame
    then provisions its own through `create_work_area`.

    ``creatable_repository_paths`` are creation grants: repository files
    that do not exist yet and may be created exactly at that path (with any
    missing parent directories) through a staged view; no directory is
    granted for them (`execution_boundary.validate`, ``creatable``).

    ``provider_state`` is the invocation's provider-state area (S4), set
    only by the Coordinator's dispatch frame -- or an adapter outside it --
    for an adapter whose code declares provider state, and only under
    ``bubblewrap``: bound writable at
    `execution_boundary.PROVIDER_STATE_DESTINATION`. ``credential_placement``
    is that declaration's one placement, a plain file name inside the area at
    which the single ``readable_host_paths`` entry is bound read-only.

    ``readable_resource_paths`` are the invocation's consumer-declared
    development resources (S6), set only under ``bubblewrap`` by
    `derive_boundary_grant`: bound read-only at their own canonical paths,
    never writable.

    ``non_visible_repository_paths`` and
    ``visible_exception_repository_paths`` are the restricted view (CX1 of
    FTR-WFC-CONTEXT-SCULPTING), repository-relative: the paths removed from
    the view and the visible exceptions inside them
    (`execution_boundary.validate`, ``non_visible`` and
    ``visible_exceptions``). Empty by default; `derive_boundary_grant` fills
    them from the phase's effective view (CX2), under ``bubblewrap`` only.
    """

    mode: str
    repository: Path
    writable_repository_paths: tuple[str, ...] = ()
    creatable_repository_paths: tuple[str, ...] = ()
    readable_host_paths: tuple[Path, ...] = ()
    writable_host_paths: tuple[Path, ...] = ()
    # Explicit, operator-named provider-executable entries (<<m7>>/<<m8>>'s
    # fourth designated kind): each may itself be a symlink; see
    # `execution_boundary._resolve_host_symlink_chain`. Separate from
    # `readable_host_paths` (provider authentication), which stays
    # unrestricted by design (F3); this field carries the narrower,
    # fail-closed category instead. Visible and explicit by construction --
    # an operator wrote it -- and, since WI-WFC-PROVIDER-BOUNDARY-004, no
    # longer required for an ordinary installation: it names only a
    # nonstandard one the automatic derivation below does not cover.
    provider_executable_paths: tuple[Path, ...] = ()
    # Coordinator-derived provider-executable entries (WI-WFC-PROVIDER-
    # BOUNDARY-004): the already-selected provider's own resolved host path
    # (see `automatic_provider_executable_paths`), plus every safely-
    # determinable required resource that path's own final target fixes
    # (`execution_boundary.derive_required_provider_resources`) -- narrow by
    # construction, never an operator-named grant. Kept on its own field,
    # distinct from `provider_executable_paths`, so the two origins never
    # merge into one undifferentiated list before a caller can tell them
    # apart; `validate_grant` is the one place that combines them for
    # `execution_boundary.validate`.
    provider_executable_automatic_paths: tuple[Path, ...] = ()
    provider_channel: Path | None = None
    # True only for an adapter whose provider writes into the channel
    # (Codex); a Claude-shaped invocation's channel stays read-only.
    provider_channel_writable: bool = False
    external_scratch: Path | None = None
    tmp_size_bytes: int = execution_boundary.DEFAULT_TMP_SIZE_BYTES
    provider_state: Path | None = None
    credential_placement: str | None = None
    readable_resource_paths: tuple[Path, ...] = ()
    non_visible_repository_paths: tuple[str, ...] = ()
    visible_exception_repository_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class LaunchPlan:
    """The grant, plus what the adapter itself builds.

    ``status_fd`` is the write end of the adapter's own ``StartedSignal``
    pipe (below), already opened and not yet passed to any process. It is
    *not* part of ``BoundaryGrant``: a grant is Coordinator-computed,
    invocation-shaped policy, while the fd number only exists once the
    adapter itself opens the pipe, immediately before this plan is built.
    ``prepare_bubblewrap`` requires it; ``prepare_direct`` ignores it, since
    a direct launch has no bwrap process to prove started.

    ``resources`` is the invocation's `resource_plan.ResourcePlan`, a
    description of what this launch consists of. ``None`` by default and,
    in slice S1 of `FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION`, read by no
    ``prepare`` path: carrying a plan changes no argument, setting or
    environment.
    """

    grant: BoundaryGrant
    argv: tuple[str, ...]
    cwd: Path | None
    environment: Mapping[str, str] | None = None
    status_fd: int | None = None
    resources: ResourcePlan | None = None


@dataclass(frozen=True)
class PreparedLaunch:
    """What the adapter passes to ``Popen``.

    ``staging`` is set only for a bubblewrap launch with a writable file
    grant or a creation grant; the adapter must pass this value to
    ``finish`` after the process has exited (or failed to start)."""

    argv: tuple[str, ...]
    cwd: Path | None
    environment: Mapping[str, str] | None
    boundary: str
    staging: execution_boundary.Staging | None = None


def direct_grant(repository: Path) -> BoundaryGrant:
    """The carrier an adapter builds for itself when constructed with
    ``boundary=None``. ``prepare_direct`` reads nothing from it."""
    return BoundaryGrant(mode=DIRECT, repository=repository)


def automatic_provider_executable_paths(executable_path: Path | None) -> tuple[Path, ...]:
    """The Coordinator-derived provider-executable entries for one ordinary
    installation (<<m7>>/<<m8>>'s fourth designated kind, narrowed by
    WI-WFC-PROVIDER-BOUNDARY-004): the already-selected provider's own
    resolved host path, plus every safely-determinable required resource
    that path's own final target fixes
    (`execution_boundary.derive_required_provider_resources`) -- never
    anything beyond that, and never a general dependency resolver.

    ``executable_path`` is ``None`` when the provider resolves inside the
    generated system view already (nothing to add) or does not resolve at
    all (the boundary preflight names that separately); returns ``()`` in
    either case. Deliberately distinct from `BoundaryGrant`'s own
    `provider_executable_paths`, which carries only what an operator named
    explicitly for a nonstandard installation -- an ordinary one needs none
    of it.

    When the resolved entry itself already lies inside a derived npm
    package directory (an npm global install can put an executable PATH
    resolves to directly under ``node_modules``, with no separate `bin`
    symlink hop outside it), the entry is dropped from the returned set:
    the package directory's own directory grant already makes it reachable
    (a directory entry's whole subtree is bound read-only), and naming both
    would otherwise make `validate()`'s own guardrail against the *operator*
    naming two overlapping entries fire on this automatically-derived pair,
    which is a containment, not an accidental double grant."""
    if executable_path is None:
        return ()
    combined = {executable_path, *execution_boundary.derive_required_provider_resources((executable_path,))}
    kept = [path for path in combined if not any(other != path and other in path.parents for other in combined)]
    return tuple(sorted(kept))


def _canonical_relative_path(entry: str) -> bool:
    """The one reading of "canonical repository-relative path" (<<mounts>>):
    non-empty, relative, and without a ``..`` component. Shared by the scope
    normalization below and by the artifact-directory preparation, so the two
    cannot drift."""
    return bool(entry) and not PurePosixPath(entry).is_absolute() and '..' not in PurePosixPath(entry).parts


def _contained_in(entry: str, other: str) -> bool:
    """The one containment rule for canonical repository-relative paths: an
    entry is covered by another when it is that entry or lies below it."""
    return entry == other or entry.startswith(f"{other.rstrip('/')}/")


def normalized_writable_scope(authorized_scope: Sequence[str]) -> tuple[str, ...]:
    """Drop any entry contained in another, sort the remainder, and refuse a
    scope list that cannot be normalized to a disjoint set (N15).

    <<mounts>> states the precondition this relies on: every entry is a
    canonical relative path, with no globs and no ``..``. That precondition
    is what makes the containment-based drop below always terminate in a
    disjoint set -- for well-formed canonical relative paths, "nested inside
    another entry" is a true partial order, and the maximal elements of any
    finite partial order are always pairwise incomparable. A scope list
    cannot fail to normalize to a disjoint set *because of* containment; it
    can only fail to normalize at all, because an entry breaks the
    precondition itself (empty, absolute, or escaping through ``..``) and so
    cannot be reconciled into a repository-relative hierarchy in the first
    place. That is refused here, before any containment comparison.
    """
    deduplicated = sorted(set(authorized_scope))
    for entry in deduplicated:
        if not _canonical_relative_path(entry):
            raise BoundaryConfigurationError(
                f"authorized scope cannot be normalized to a disjoint set: {entry!r} is not a "
                "canonical repository-relative path"
            )
    kept: list[str] = [
        entry for entry in deduplicated
        if not any(
            entry != other and _contained_in(entry, other)
            for other in deduplicated
        )
    ]
    kept.sort()
    return tuple(kept)


class AbsentWritableScopeEntryError(BoundaryConfigurationError):
    """Named, fail-closed preflight refusal for a declared durable artifact
    that is absent and has no existing ancestor directory strictly inside the
    repository (F5; see
    `docs/backlog/FTR-WFC-EXECUTION-BOUNDARY-FILE-SCOPE-CREATION.adoc`).

    A phase's own absent durable artifact keeps its phase-bound semantics:
    its nearest existing ancestor directory is bound writable for that phase.
    That is never widened to the repository root, so with no such ancestor
    the boundary refuses by name, before any provider dispatch and before
    anything is created on the host. An absent entry that is *not* a
    declared durable artifact is no longer refused: it is a creation grant
    (`CREATE_FILE`).
    """


class UnsupportedScopeEntryError(BoundaryConfigurationError):
    """Named, fail-closed preflight refusal for a writable scope entry whose
    file-system constellation the boundary cannot grant exactly: it is or
    passes through a symlink, lies below an existing non-directory, is
    neither a regular file nor a directory, is a hardlinked file, names the
    Git administration, or does not exist yet while other scope entries lie
    below it (an absent entry is granted as one file to create, so it could
    never hold them)."""


EXISTING_FILE = "existing_file"
EXISTING_DIRECTORY = "existing_directory"
CREATE_FILE = "create_file"
DURABLE_ARTIFACT_DIRECTORY = "durable_artifact_directory"


@dataclass(frozen=True)
class ScopeEntry:
    """How one normalized writable scope entry is granted under the boundary.

    ``granted`` is the repository-relative path the grant names: the entry
    itself, except for `DURABLE_ARTIFACT_DIRECTORY`, where it is the
    artifact's nearest existing ancestor directory. ``missing_directories``
    counts, for `CREATE_FILE`, the parent directories that do not exist yet
    and that the Coordinator creates only together with the file."""

    entry: str
    kind: str
    granted: str
    missing_directories: int = 0

    def describe(self) -> str:
        if self.kind == EXISTING_FILE:
            return "existing file, writable through a private staged view, validated copy-back"
        if self.kind == EXISTING_DIRECTORY:
            return "existing directory, bound writable"
        if self.kind == CREATE_FILE:
            count = self.missing_directories
            parents = "" if not count else f" with {count} missing parent director{'y' if count == 1 else 'ies'}"
            return (f"file to create{parents}, through a private staged view, validated creation; "
                    "no directory write grant")
        return f"declared durable artifact, not present: its existing directory {self.granted} is bound writable"


def _classify_scope_entry(
    repository: Path, entry: str, artifact_paths: frozenset[str], every_entry: frozenset[str],
) -> ScopeEntry:
    """Walk one normalized entry down from the repository with ``lstat``,
    never following a symlink (<<mounts>>, "Not-yet-existing authorized
    targets")."""
    parts = PurePosixPath(entry).parts
    if '.git' in parts:
        raise UnsupportedScopeEntryError(
            f"authorized writable scope entry {entry!r} names the Git administration; the execution "
            "boundary never grants a write below .git")
    cursor = repository
    missing_from = len(parts)
    for index, name in enumerate(parts):
        candidate = cursor / name
        try:
            info = os.lstat(candidate)
        except FileNotFoundError:
            missing_from = index
            break
        except OSError as error:
            raise UnsupportedScopeEntryError(
                f"authorized writable scope entry {entry!r} cannot be inspected: {error}") from error
        shown = candidate.relative_to(repository).as_posix()
        if stat.S_ISLNK(info.st_mode):
            raise UnsupportedScopeEntryError(
                f"authorized writable scope entry {entry!r} is or passes through a symlink ({shown}); the "
                "execution boundary never follows a symlink for a write grant")
        if index == len(parts) - 1:
            if stat.S_ISREG(info.st_mode):
                if info.st_nlink != 1:
                    raise UnsupportedScopeEntryError(
                        f"authorized writable scope entry {entry!r} is a file with hardlink aliases")
                return ScopeEntry(entry, EXISTING_FILE, entry)
            if stat.S_ISDIR(info.st_mode):
                return ScopeEntry(entry, EXISTING_DIRECTORY, entry)
            raise UnsupportedScopeEntryError(
                f"authorized writable scope entry {entry!r} is neither a regular file nor a directory")
        if not stat.S_ISDIR(info.st_mode):
            raise UnsupportedScopeEntryError(
                f"authorized writable scope entry {entry!r} lies below {shown!r}, which is not a directory")
        cursor = candidate
    if entry in artifact_paths:
        if cursor == repository:
            raise AbsentWritableScopeEntryError(
                f"declared durable artifact {entry!r} has no existing ancestor directory inside the "
                "repository; create at least its parent directory in the repository before dispatching "
                "under the execution boundary."
            )
        return ScopeEntry(entry, DURABLE_ARTIFACT_DIRECTORY, cursor.relative_to(repository).as_posix())
    nested = sorted(other for other in every_entry if other.startswith(f"{entry}/"))
    if nested:
        raise UnsupportedScopeEntryError(
            f"authorized writable scope entry {entry!r} does not exist, but other scope entries lie below "
            f"it ({', '.join(nested)}); under the execution boundary an absent entry is authorized as one "
            "file to create, so create it as a directory in the repository before dispatching.")
    return ScopeEntry(entry, CREATE_FILE, entry, missing_directories=len(parts) - 1 - missing_from)


def classify_writable_scope(
    repository: Path, authorized_scope: Sequence[str], artifact_paths: Sequence[str] = (),
) -> tuple[ScopeEntry, ...]:
    """Classify every normalized writable scope entry of one phase against
    the checkout as it is now; read-only (``lstat`` only).

    * an existing regular file -- `EXISTING_FILE`;
    * an existing directory -- `EXISTING_DIRECTORY`;
    * an absent entry that is one of the phase's own declared durable
      artifacts (``artifact_paths``) -- `DURABLE_ARTIFACT_DIRECTORY`, its
      nearest existing ancestor strictly inside the repository, or
      `AbsentWritableScopeEntryError` when there is none;
    * any other absent entry -- `CREATE_FILE`: exactly that file may be
      created, with its missing parent directories, and nothing else; no
      ancestor directory is granted;
    * every other constellation -- `UnsupportedScopeEntryError`.
    """
    normalized = normalized_writable_scope(authorized_scope)
    every_entry = frozenset(authorized_scope)
    known_artifacts = frozenset(artifact_paths)
    return tuple(_classify_scope_entry(repository, entry, known_artifacts, every_entry) for entry in normalized)


def view_path_facts(repository: Path, paths: Sequence[str]) -> dict[str, ViewPathFact]:
    """What each declared ``context_view`` path is in the checkout (CX2 of
    FTR-WFC-CONTEXT-SCULPTING), read-only: walked down from the repository
    with ``lstat``, never following a symlink -- a regular file, a real
    directory, absent, or unsupported (a symlink on the way, or neither a
    regular file nor a directory). The same reading `execution_boundary`
    applies to a restricted view's paths."""
    facts: dict[str, ViewPathFact] = {}
    for path in paths:
        cursor = repository
        parts = PurePosixPath(path).parts
        fact = ViewPathFact(ViewPathKind.ABSENT)
        for index, name in enumerate(parts):
            cursor = cursor / name
            try:
                info = os.lstat(cursor)
            except FileNotFoundError:
                fact = ViewPathFact(ViewPathKind.ABSENT)
                break
            except OSError as error:
                fact = ViewPathFact(ViewPathKind.UNSUPPORTED, f"the path cannot be inspected: {error}")
                break
            shown = cursor.relative_to(repository).as_posix()
            if stat.S_ISLNK(info.st_mode):
                fact = ViewPathFact(ViewPathKind.UNSUPPORTED, f"the path is or passes through a symlink ({shown})")
                break
            if index == len(parts) - 1:
                if stat.S_ISDIR(info.st_mode):
                    fact = ViewPathFact(ViewPathKind.DIRECTORY)
                elif stat.S_ISREG(info.st_mode):
                    fact = ViewPathFact(ViewPathKind.FILE)
                else:
                    fact = ViewPathFact(
                        ViewPathKind.UNSUPPORTED, "the path is neither a regular file nor a directory")
            elif not stat.S_ISDIR(info.st_mode):
                fact = ViewPathFact(ViewPathKind.UNSUPPORTED, f"the path lies below {shown!r}, which is not a directory")
                break
        facts[path] = fact
    return facts


def view_write_set(entries: Sequence[ScopeEntry]) -> ViewWriteSet:
    """The classified write set as the effective view reads it."""
    return ViewWriteSet(
        files=tuple(entry.granted for entry in entries if entry.kind == EXISTING_FILE),
        directories=tuple(entry.granted for entry in entries if entry.kind == EXISTING_DIRECTORY),
        creations=tuple(entry.granted for entry in entries if entry.kind == CREATE_FILE),
        artifact_directories=tuple(
            (entry.entry, entry.granted) for entry in entries if entry.kind == DURABLE_ARTIFACT_DIRECTORY),
    )


def effective_context_view(
    *,
    phase: str,
    declarations: Sequence[ViewDeclaration],
    repository: Path,
    scope_entries: Sequence[ScopeEntry] | None,
    boundary: str,
    git_read_active: bool,
    admission: bool,
) -> ContextView:
    """`model.effective_view` for one phase against the checkout as it is
    now: reads the declared paths' facts (``lstat`` only) and takes the
    phase's classified writable scope (``scope_entries``, ``None`` where it is
    not classifiable at the current checkout; see `effective_view`). Without
    declarations nothing is read. Raises `model.ContextViewRefusal`."""
    if not declarations:
        return ContextView(phase)
    facts = (
        view_path_facts(repository, sorted({declaration.path for declaration in declarations}))
        if boundary == BUBBLEWRAP else {}
    )
    return effective_view(
        phase, tuple(declarations), path_facts=facts,
        write_set=None if scope_entries is None else view_write_set(scope_entries),
        boundary=boundary, git_read_active=git_read_active, admission=admission,
    )


def apply_context_view(entries: Sequence[ScopeEntry], view: ContextView | None) -> tuple[ScopeEntry, ...]:
    """The classified entries with the view's one grant-shape effect applied
    (CS-ESC-1 (a), decided 2026-12-13): each absent durable artifact named in
    ``view.artifact_creations`` becomes a creation grant for exactly that
    file instead of its directory grant. Every other entry is returned
    unchanged; a named artifact that is not classified as an absent durable
    artifact here is refused, since the view was computed for another
    constellation."""
    if view is None or not view.artifact_creations:
        return tuple(entries)
    pending = set(view.artifact_creations)
    applied: list[ScopeEntry] = []
    for entry in entries:
        if entry.kind == DURABLE_ARTIFACT_DIRECTORY and entry.entry in pending:
            pending.discard(entry.entry)
            missing = len(PurePosixPath(entry.entry).parts) - 1 - len(PurePosixPath(entry.granted).parts)
            applied.append(ScopeEntry(entry.entry, CREATE_FILE, entry.entry, missing_directories=missing))
        else:
            applied.append(entry)
    if pending:
        raise BoundaryConfigurationError(
            "the context view names durable artifacts that are not absent declared artifacts of this phase "
            f"at the current checkout: {', '.join(sorted(pending))}")
    return tuple(applied)


class ArtifactDirectoryPreparationError(BoundaryConfigurationError):
    """Named, fail-closed refusal from the trusted pre-dispatch preparation of
    a declared durable artifact's parent directories: the artifact path is not
    a canonical repository-relative path, is not covered by the executing
    phase's authorized scope, names the Git administration, leaves the
    repository, passes through a symlink or a non-directory, or a parent
    directory exists as something that is not a real directory."""


@dataclass(frozen=True)
class ArtifactDirectoryPlan:
    """The read-only decision for one absent declared durable artifact.

    ``anchor`` is the artifact's nearest existing ancestor directory,
    repository-relative (``""`` for the repository root itself).
    ``missing_directories`` are exactly that artifact's parent directories
    that do not exist, repository-relative and outermost first -- never the
    artifact's own path, which must stay creatable as a file.
    """

    artifact: str
    anchor: str
    missing_directories: tuple[str, ...]


def plan_artifact_directories(
    *,
    repository: Path,
    authorized_scope: Sequence[str],
    artifact_paths: Sequence[str],
) -> tuple[ArtifactDirectoryPlan, ...]:
    """Decide, read-only, which parent directories the executing phase's own
    declared durable artifacts still need; refuse every constellation that
    cannot be prepared exactly, by name, before anything is created.

    ``artifact_paths`` must be the executing phase's *own* declared durable
    artifacts: the union the first Hop projects for the prompt would make a
    Worker Hop prepare a reviewer's directories.

    An artifact that already exists -- a file, a symlink, a directory,
    anything -- yields no plan and is never inspected further, so an update of
    an existing review artifact is untouched. For an absent artifact the
    nearest existing ancestor is found by `execution_boundary._creatable_anchor`,
    the one existing ``lstat`` walk for exactly this question (never following
    a symlink, never below ``.git`` or a non-directory, never outside the
    repository); adding a second walk here is precisely what this must not do.
    """
    if not artifact_paths:
        # A phase with no declared durable artifact of its own -- every Worker
        # Hop -- has nothing to prepare and nothing to read.
        return ()
    scope = normalized_writable_scope(authorized_scope)
    plans: list[ArtifactDirectoryPlan] = []
    for artifact in sorted(set(artifact_paths)):
        if not _canonical_relative_path(artifact):
            raise ArtifactDirectoryPreparationError(
                f"declared durable artifact {artifact!r} is not a canonical repository-relative path; "
                "no parent directory is prepared for it"
            )
        if not any(_contained_in(artifact, entry) for entry in scope):
            raise ArtifactDirectoryPreparationError(
                f"declared durable artifact {artifact!r} is not covered by the executing phase's "
                "authorized scope; the preparation never widens the Commission scope"
            )
        target = repository / artifact
        try:
            os.lstat(target)
        except (FileNotFoundError, NotADirectoryError):
            # Not present; the ancestor walk below decides whether anything
            # can be prepared and names the reason when it cannot (a
            # not-a-directory ancestor is one of those reasons).
            pass
        except OSError as error:
            raise ArtifactDirectoryPreparationError(
                f"declared durable artifact {artifact!r} cannot be inspected: {error}"
            ) from error
        else:
            # Already present -- a file, a symlink, a directory, anything. The
            # preparation has nothing to do and touches nothing, so updating an
            # existing review artifact keeps working.
            continue
        try:
            anchor = execution_boundary._creatable_anchor(repository, target)
        except BoundaryConfigurationError as error:
            raise ArtifactDirectoryPreparationError(
                f"no parent directory can be prepared for the declared durable artifact "
                f"{artifact!r}: {error}"
            ) from error
        depth = len(anchor.parts) - len(repository.parts)
        parts = PurePosixPath(artifact).parts
        missing = tuple("/".join(parts[:index + 1]) for index in range(depth, len(parts) - 1))
        if missing:
            anchor_relative = "" if depth == 0 else anchor.relative_to(repository).as_posix()
            plans.append(ArtifactDirectoryPlan(artifact, anchor_relative, missing))
    return tuple(plans)


def _materialize_artifact_directories(repository: Path, plan: ArtifactDirectoryPlan) -> tuple[str, ...]:
    """Create one plan's missing directories, descending from its anchor with
    ``O_DIRECTORY | O_NOFOLLOW`` directory descriptors and ``dir_fd``-relative
    calls, so no component can be redirected through a symlink substituted
    between the plan and the creation. An already existing component must be a
    real directory and is left exactly as it is (idempotent retry)."""
    anchor = repository / plan.anchor if plan.anchor else repository
    created: list[str] = []
    try:
        descriptor = os.open(anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise ArtifactDirectoryPreparationError(
            f"the existing ancestor directory of the declared durable artifact {plan.artifact!r} "
            f"cannot be opened: {error}"
        ) from error
    try:
        for relative in plan.missing_directories:
            name = relative.rsplit("/", 1)[-1]
            try:
                os.mkdir(name, 0o755, dir_fd=descriptor)
            except FileExistsError:
                info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                    raise ArtifactDirectoryPreparationError(
                        f"the parent directory {relative!r} of the declared durable artifact "
                        f"{plan.artifact!r} exists and is not a real directory"
                    ) from None
            except OSError as error:
                raise ArtifactDirectoryPreparationError(
                    f"the parent directory {relative!r} of the declared durable artifact "
                    f"{plan.artifact!r} could not be created: {error}"
                ) from error
            else:
                created.append(relative)
            try:
                descendant = os.open(
                    name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor,
                )
            except OSError as error:
                raise ArtifactDirectoryPreparationError(
                    f"the prepared parent directory {relative!r} of the declared durable artifact "
                    f"{plan.artifact!r} is not a traversable real directory: {error}"
                ) from error
            os.close(descriptor)
            descriptor = descendant
    finally:
        os.close(descriptor)
    return tuple(created)


def prepare_artifact_directories(
    *,
    repository: Path,
    authorized_scope: Sequence[str],
    artifact_paths: Sequence[str],
) -> tuple[str, ...]:
    """Materialise the missing parent directories of the executing phase's own
    already-authorized durable artifact paths, and nothing else.

    Why this exists: Claude Code's headless permission layer can deny a
    compound shell write that contains ``mkdir``, and a reviewer may then
    report the artifact as written anyway. WFC therefore prepares ONLY the
    authorized parent directories in a trusted way, before the provider runs.
    This grants the agent no write right and no directory write grant, and
    creates no content; existence and mutation of the artifact itself stay
    independently verified by the Coordinator. See `WI-WFC-BETA2-RAD-001` and
    `docs/backlog/BUG-WFC-CLAUDE-REVIEWER-NEW-ARTIFACT-DIRECTORY.adoc`;
    indicative external context: anthropics/claude-code issues 76867 and
    25441.

    Returns the repository-relative directories this call created, outermost
    first. The whole read-only plan is built first, so an unpreparable
    constellation is refused before any directory exists on the host; nothing
    but empty directories is ever left behind.
    """
    created: list[str] = []
    for plan in plan_artifact_directories(
        repository=repository, authorized_scope=authorized_scope, artifact_paths=artifact_paths,
    ):
        created.extend(_materialize_artifact_directories(repository, plan))
    return tuple(created)


def derive_boundary_grant(
    *,
    mode: str,
    repository: Path,
    authorized_scope: Sequence[str],
    artifact_paths: Sequence[str] = (),
    provider_channel: Path | None = None,
    provider_channel_writable: bool = False,
    authentication_path: Path | None = None,
    provider_executable_paths: Sequence[Path] = (),
    automatic_provider_executable: Path | None = None,
    external_scratch: Path | None = None,
    tmp_size_bytes: int = execution_boundary.DEFAULT_TMP_SIZE_BYTES,
    readable_resource_paths: Sequence[Path] = (),
    context_view: ContextView | None = None,
) -> BoundaryGrant:
    """The one grant derivation, so a per-adapter copy cannot drift
    (<<a-carrier>>). `operator.py`'s per-Hop dispatch frame derives the grant
    here; `slice4.run_real_one_hop`'s default construction derives none and
    only passes on the grant its caller gives it.

    ``artifact_paths`` names the executing phase's own declared durable
    artifacts -- the only absent entries resolved to an existing ancestor
    directory. Every other absent entry becomes a creation grant
    (``creatable_repository_paths``) for exactly that file -- never a
    pre-created directory and never a grant on an ancestor the Commission
    never named; a creation grant already inside a writable directory grant
    is dropped, since that directory grant covers it. Unsupported
    constellations are refused by name (`classify_writable_scope`).

    ``automatic_provider_executable`` (WI-WFC-PROVIDER-BOUNDARY-004) is the
    caller's already-resolved primary provider executable (``None`` when it
    needs no provider-executable grant at all, e.g. already view-visible);
    it seeds `automatic_provider_executable_paths`, kept on the grant's own
    `provider_executable_automatic_paths` field, separate from the explicit
    ``provider_executable_paths`` an operator named for a nonstandard case.

    ``readable_resource_paths`` are the executing phase's resolved
    development resources (S6); carried under ``bubblewrap`` only, since a
    direct launch builds no view.

    ``context_view`` is the phase's effective view (CX2 of
    FTR-WFC-CONTEXT-SCULPTING, `effective_context_view` computed for this
    checkout and these ``artifact_paths``): it fills
    ``non_visible_repository_paths`` and
    ``visible_exception_repository_paths`` and, as decided for CS-ESC-1 (a),
    grants each absent durable artifact it names as a creation grant instead
    of its directory grant (`apply_context_view`). Nothing else of the grant
    changes; ``None`` or an empty view leaves the grant exactly as without
    it. A restricted view is refused for a ``direct`` grant.
    """
    if mode not in BOUNDARY_MODES:
        raise BoundaryConfigurationError(f"unrecognised boundary mode: {mode!r}")
    if context_view is not None and mode != BUBBLEWRAP and (
            context_view.non_visible or context_view.visible_exceptions or context_view.artifact_creations):
        raise BoundaryConfigurationError("a restricted view (context_view) requires boundary: bubblewrap")
    creatable: tuple[str, ...] = ()
    if mode == BUBBLEWRAP:
        entries = apply_context_view(
            classify_writable_scope(repository, authorized_scope, artifact_paths), context_view)
        normalized = normalized_writable_scope({entry.granted for entry in entries if entry.kind != CREATE_FILE})
        creatable = tuple(sorted(
            entry.entry for entry in entries
            if entry.kind == CREATE_FILE
            and not any(entry.entry.startswith(f"{granted}/") for granted in normalized)
        ))
    else:
        normalized = ()
    readable_host_paths = (authentication_path,) if authentication_path is not None else ()
    return BoundaryGrant(
        mode=mode,
        repository=repository,
        writable_repository_paths=normalized,
        creatable_repository_paths=creatable,
        readable_host_paths=readable_host_paths,
        provider_executable_paths=tuple(provider_executable_paths) if mode == BUBBLEWRAP else (),
        provider_executable_automatic_paths=(
            automatic_provider_executable_paths(automatic_provider_executable) if mode == BUBBLEWRAP else ()
        ),
        provider_channel=provider_channel if mode == BUBBLEWRAP else None,
        provider_channel_writable=provider_channel_writable,
        external_scratch=external_scratch,
        tmp_size_bytes=tmp_size_bytes,
        readable_resource_paths=(
            tuple(Path(str(path)) for path in readable_resource_paths) if mode == BUBBLEWRAP else ()),
        non_visible_repository_paths=(
            context_view.non_visible if context_view is not None and mode == BUBBLEWRAP else ()),
        visible_exception_repository_paths=(
            context_view.visible_exceptions if context_view is not None and mode == BUBBLEWRAP else ()),
    )


def writable_repository_grant_roots(
    repository: Path, authorized_scope: Sequence[str], artifact_paths: Sequence[str] = (),
) -> tuple[str, ...]:
    """The repository-relative roots an agent of this phase may write: the
    directory and file grants plus the creation grants, read exactly as
    `derive_boundary_grant` reads them under ``bubblewrap`` (an absent
    declared durable artifact is its granted ancestor directory). Used by the
    Coordinator's D4 ignored-state check (slice S5), in both modes: under
    ``direct`` the provider is not confined, and the phase's scope is still
    what it is authorized to write.

    A scope constellation the boundary would refuse (a symlinked or
    hardlinked entry; possible only under ``direct``, where nothing refused
    it) falls back to the normalized scope entries themselves, so the check
    never adds a refusal of its own here. An empty scope yields no root, and
    then nothing is computed at all.
    """
    if not authorized_scope:
        return ()
    try:
        entries = classify_writable_scope(repository, authorized_scope, artifact_paths)
    except BoundaryConfigurationError:
        return normalized_writable_scope(authorized_scope)
    return normalized_writable_scope({entry.granted for entry in entries})


def prepare(plan: LaunchPlan) -> PreparedLaunch:
    """The single entry point both adapters call. Dispatches on
    ``plan.grant.mode`` alone; an unrecognised mode is a refusal, never a
    direct launch."""
    if plan.grant.mode == DIRECT:
        return prepare_direct(plan)
    if plan.grant.mode == BUBBLEWRAP:
        return prepare_bubblewrap(plan)
    raise BoundaryConfigurationError(f"unrecognised boundary mode: {plan.grant.mode!r}")


def prepare_direct(plan: LaunchPlan) -> PreparedLaunch:
    """An unisolated invocation: byte-identical to today's. Reads nothing
    from the grant."""
    return PreparedLaunch(tuple(plan.argv), plan.cwd, plan.environment, DIRECT)


@dataclass(frozen=True)
class StartedSignal:
    """A Coordinator-owned, unidirectional pipe proving a `bwrap`-launched
    provider actually exec'd -- the trusted replacement for the former
    agent-writable marker file (F1).

    The Coordinator (never the confined process) opens this pipe with
    ``open_started_signal()`` before launch, hands the *write* end to `bwrap`
    itself via ``--json-status-fd`` (never to the sandboxed provider, and
    never inherited by it: `bwrap` does not pass the fd on when it execs the
    wrapped command), and reads the *read* end back with
    ``provider_started()`` after the process has exited. Because the write
    end is never reachable inside the view, the confined agent can neither
    write to it (there is nothing to unlink or forge) nor withdraw it.

    Semantics of what is read back (`bwrap` 0.11.0, observed): `bwrap`
    writes one JSON document per status change. A ``child-pid`` document is
    written as soon as `bwrap` forks, *before* it knows whether `exec`-ing
    the wrapped command will even succeed -- so its presence alone proves
    nothing about whether the provider started. An ``exit-code`` document is
    written only once the wrapped command has actually been exec'd *and* has
    exited; its presence is therefore the proof this slice relies on.
    ``provider_started()`` returns whether an ``exit-code`` document was
    observed. The pipe is deliberately never consulted when the adapter's
    own timeout/kill sequence fired (``timed_out``): a `bwrap` killed by
    ``SIGKILL`` before it can write anything, or a provider killed by the
    forwarded ``SIGTERM``, both leave the classification question moot --
    the adapter already has a definite, differently-labelled outcome
    (``timed_out=True``) for that case, and must report it as the timeout it
    is rather than reclassify it as "not started" from an absent document
    that a kill, not a setup failure, explains.
    """

    read_fd: int
    write_fd: int


def open_started_signal() -> StartedSignal:
    """Open the pipe. The caller passes ``write_fd`` to the `bwrap` process
    alone (``pass_fds=(write_fd,)``) and must close its own copy immediately
    after spawning (``close_started_signal_write_end``), so that the pipe's
    write end is held open by nothing but `bwrap` itself and reading EOFs
    reliably once `bwrap` has exited -- never blocking, because by the time
    ``provider_started`` is called the process has already been waited on."""
    read_fd, write_fd = os.pipe()
    return StartedSignal(read_fd, write_fd)


def close_started_signal_write_end(signal: StartedSignal) -> None:
    os.close(signal.write_fd)


_STATUS_FD_MAX_BYTES = 65_536


def provider_started(signal: StartedSignal) -> bool:
    """Drain every JSON document `bwrap` wrote to the status pipe and
    return whether an ``exit-code`` document was among them.

    Must be called only after the `bwrap` process has already been waited
    on (so its copy of the write end, the only one besides the Coordinator's
    own already-closed copy, is gone and the kernel reports EOF): the read
    below is therefore bounded both by that EOF and by a fixed byte cap,
    never by an open-ended blocking wait on a live process.
    """
    chunks = []
    total = 0
    while total < _STATUS_FD_MAX_BYTES:
        chunk = os.read(signal.read_fd, 4096)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    raw = b"".join(chunks).decode("utf-8", errors="replace")
    decoder = json.JSONDecoder()
    index = 0
    length = len(raw)
    started = False
    while index < length:
        while index < length and raw[index].isspace():
            index += 1
        if index >= length:
            break
        try:
            document, index = decoder.raw_decode(raw, index)
        except ValueError:
            break
        if isinstance(document, dict) and "exit-code" in document:
            started = True
    return started


def validate_grant(
    grant: BoundaryGrant, *, staging_root: Path | None = None,
) -> execution_boundary.ValidatedBoundary:
    """Validate a bubblewrap grant's mount set, without building argv.

    Shared by the Coordinator's own preflight (run after
    ``derive_boundary_grant``, which already guarantees that every surviving
    writable entry exists and every creation grant does not, and before any
    provider dispatch) and by
    ``prepare_bubblewrap`` below, so the two cannot drift. Raises
    ``BoundaryConfigurationError`` -- never called for a direct-mode grant.
    ``staging_root`` is supplied only by ``prepare_bubblewrap``.
    """
    if grant.writable_host_paths:
        raise BoundaryConfigurationError(
            "no writable host mount kind beyond the external scratch root and the provider "
            "channel is authorized in Slice A"
        )
    repository = grant.repository
    mounts: list[Mount] = [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)]
    for relative in grant.writable_repository_paths:
        source = repository / relative
        mounts.append(Mount(source, PurePosixPath(str(source)), MountMode.WRITABLE))
    return execution_boundary.validate(
        repository, mounts,
        external_scratch=grant.external_scratch,
        provider_channel=grant.provider_channel,
        provider_channel_writable=grant.provider_channel_writable,
        readable_host_paths=grant.readable_host_paths,
        tmp_size_bytes=grant.tmp_size_bytes,
        staging_root=staging_root,
        creatable=tuple(repository / relative for relative in grant.creatable_repository_paths),
        # The automatic and explicit origins are distinct on the grant
        # (`BoundaryGrant.provider_executable_automatic_paths` versus
        # `provider_executable_paths`) but validated identically here: every
        # guardrail of this category applies the same way regardless of why
        # an entry is present. Deduplicated in case an operator explicitly
        # named exactly what was already derived automatically.
        provider_executable_paths=tuple(dict.fromkeys(
            (*grant.provider_executable_automatic_paths, *grant.provider_executable_paths)
        )),
        provider_state=grant.provider_state,
        credential_placement=grant.credential_placement,
        readable_resource_paths=grant.readable_resource_paths,
        non_visible=tuple(repository / relative for relative in grant.non_visible_repository_paths),
        visible_exceptions=tuple(repository / relative for relative in grant.visible_exception_repository_paths),
    )


def prepare_bubblewrap(plan: LaunchPlan) -> PreparedLaunch:
    grant = plan.grant
    validated = validate_grant(grant)
    if plan.status_fd is None:
        raise BoundaryConfigurationError(
            "a bubblewrap launch requires a started-signal status descriptor (LaunchPlan.status_fd); "
            "the confined agent must never be the only proof that a provider started"
        )
    if not execution_boundary.requires_staging(validated):
        argv = execution_boundary.build_argv(validated, tuple(plan.argv), status_fd=plan.status_fd)
        return PreparedLaunch(tuple(argv), None, plan.environment, BUBBLEWRAP)
    # A writable file or creation grant: a fresh, private (0700) staging directory in the
    # Coordinator's own temporary directory, never inside the repository
    # (validate() refuses any overlap by name). Resolved, like the external
    # scratch, because the temporary directory may be reached via a symlink.
    root = Path(tempfile.mkdtemp(prefix=execution_boundary.STAGING_PREFIX)).resolve()
    try:
        validated = validate_grant(grant, staging_root=root)
        staging = execution_boundary.stage(validated)
        argv = execution_boundary.build_argv(validated, tuple(plan.argv), status_fd=plan.status_fd)
    except BaseException:
        execution_boundary.discard_staging(root)
        raise
    return PreparedLaunch(tuple(argv), None, plan.environment, BUBBLEWRAP, staging)


def finish(prepared: PreparedLaunch | None) -> tuple[str, ...]:
    """Call exactly once, after the launched process has exited (or never
    started): carry authorized staged files back into the repository and
    remove the staging directory. Returns untrusted operational notes for the
    outcome's diagnostics; a direct or unstaged launch returns ``()``."""
    if prepared is None or prepared.staging is None:
        return ()
    try:
        return execution_boundary.carry_back(prepared.staging)
    finally:
        execution_boundary.discard_staging(prepared.staging.root)


def discard(prepared: PreparedLaunch | None) -> None:
    """Call instead of `finish` for a launch whose writes are never wanted
    -- the pre-dispatch authentication probe through the provider's own
    view: the staging directory is removed and nothing is carried back."""
    if prepared is not None and prepared.staging is not None:
        execution_boundary.discard_staging(prepared.staging.root)


# -- Per-invocation work areas (FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION, S2) --
#
# Under ``bubblewrap`` the area is bound at the existing external-scratch
# destination, `execution_boundary.EXTERNAL_SCRATCH_DESTINATION` (``/tmp/s``),
# for both adapters.

# The root is the existing Claude scratch location (FD-08): the Coordinator's
# own TMPDIR, which `wfc prepare-checkout` makes the checkout's private
# ``scratch/tmp``. A root that resolves to the short ``/tmp`` root the Claude
# adapter's ``TMPDIR`` symlinks live in is replaced by this fallback, so a
# symlink and its target never coincide.
WORK_AREA_SHORT_ROOT = Path("/tmp")
WORK_AREA_FALLBACK_ROOT = Path.home() / ".wfc-claude-scratch"

# One name prefix per adapter kind; Claude's is the historical scratch name.
# A provider-state area (S4) is the same mechanism under its own name,
# ``<prefix>-state-<token>``, so the sweep recognises and removes it too.
WORK_AREA_PREFIXES: Mapping[str, str] = {"claude_cli": "wfc-claude", "codex_cli": "wfc-codex"}
PROVIDER_STATE_NAME_INFIX = "state"
WORK_AREA_LOCK_SUFFIX = ".lock"
_WORK_AREA_NAME = re.compile(r"(?:wfc-claude|wfc-codex)(?:-state)?-[0-9a-f]{16}")

# Defaults of the configured budgets, which are measured and reported, never
# enforced; the operator overrides them with WFC_WORK_AREA_MAX_BYTES and
# WFC_WORK_AREA_MAX_FILES. The scan limit caps the entries one diagnostic walk
# examines; the sweep limit caps the root entries one sweep examines.
DEFAULT_WORK_AREA_MAX_BYTES = 4 * 1024 * 1024 * 1024
DEFAULT_WORK_AREA_MAX_FILES = 250_000
WORK_AREA_SCAN_LIMIT = 1_000_000
WORK_AREA_SWEEP_LIMIT = 100_000


class WorkAreaError(OSError):
    """Named refusal: a work area cannot be created exclusively and safely."""


class WorkAreaCleanupError(RuntimeError):
    """A work area could not be removed. Never ignored: the caller stops
    before trusted evidence, and the lock file is kept so that a later sweep
    retries. ``report`` carries what was measured, when anything was."""

    def __init__(self, message: str, report: WorkAreaReport | None = None):
        super().__init__(message)
        self.report = report


def work_area_root(
    environ: Mapping[str, str] | None = None, *,
    short_root: Path = WORK_AREA_SHORT_ROOT, fallback: Path = WORK_AREA_FALLBACK_ROOT,
) -> Path:
    """The first nonempty ``TMPDIR``/``TMP``/``TEMP`` of ``environ`` (the
    process environment by default), else the platform default; ``fallback``
    when that resolves to ``short_root``. Neither resolved nor created."""
    values = os.environ if environ is None else environ
    for name in ("TMPDIR", "TMP", "TEMP"):
        value = values.get(name)
        if value:
            root = Path(value)
            break
    else:
        root = Path(tempfile.gettempdir())
    if root.resolve() == short_root.resolve():
        return fallback
    return root


def work_area_token(run_id: str, hop_id: str, invocation_id: str) -> str:
    """The 16-hex invocation token of every per-invocation scratch name."""
    return hashlib.sha256(f"{run_id}/{hop_id}/{invocation_id}".encode()).hexdigest()[:16]


def work_area_name(adapter: str, run_id: str, hop_id: str, invocation_id: str) -> str:
    """The area's directory name; unique, since every invocation id is fresh."""
    try:
        prefix = WORK_AREA_PREFIXES[adapter]
    except KeyError:
        raise WorkAreaError(f"no work area is defined for adapter kind {adapter!r}") from None
    return f"{prefix}-{work_area_token(run_id, hop_id, invocation_id)}"


def provider_state_area_name(adapter: str, run_id: str, hop_id: str, invocation_id: str) -> str:
    """The invocation's provider-state area name (S4), distinct from its work
    area's in the same root; created, measured, removed and swept by the same
    functions."""
    try:
        prefix = WORK_AREA_PREFIXES[adapter]
    except KeyError:
        raise WorkAreaError(f"no provider-state area is defined for adapter kind {adapter!r}") from None
    return f"{prefix}-{PROVIDER_STATE_NAME_INFIX}-{work_area_token(run_id, hop_id, invocation_id)}"


@dataclass(frozen=True)
class WorkAreaBudget:
    """Configured limits that are measured and reported, never enforced."""

    max_bytes: int = DEFAULT_WORK_AREA_MAX_BYTES
    max_files: int = DEFAULT_WORK_AREA_MAX_FILES

    def __post_init__(self) -> None:
        for name in ("max_bytes", "max_files"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"work area budget {name} must be a positive integer")


@dataclass
class WorkArea:
    """One created area. ``lock_descriptor`` holds an exclusive ``flock`` on
    the sibling lock file for the area's whole life; a sweep never removes an
    area whose lock is held. ``None`` once released."""

    root: Path
    name: str
    lock_descriptor: int | None = field(default=None, repr=False)

    @property
    def path(self) -> Path:
        return self.root / self.name

    @property
    def lock_path(self) -> Path:
        return self.root / f"{self.name}{WORK_AREA_LOCK_SUFFIX}"


@dataclass(frozen=True)
class WorkAreaUsage:
    """What one capped walk saw. ``complete`` is false when the walk reached
    ``scan_limit`` or could not read a directory; the figures are then lower
    bounds. Filesystem figures are ``None`` when ``statvfs`` failed."""

    bytes: int
    files: int
    complete: bool
    scan_limit: int
    filesystem_bytes_available: int | None
    filesystem_inodes_available: int | None
    filesystem_inodes_total: int | None


@dataclass(frozen=True)
class WorkAreaReport:
    """Diagnostics of one released area. ``exceeded`` names the budgets the
    measured figures are above: reported, nothing was prevented."""

    name: str
    usage: WorkAreaUsage | None
    budget: WorkAreaBudget | None
    exceeded: tuple[str, ...]
    removed: bool
    error: str | None = None

    def to_data(self) -> dict[str, object]:
        usage = self.usage
        return {
            "name": self.name,
            "removed": self.removed,
            "error": self.error,
            "bytes": None if usage is None else usage.bytes,
            "files": None if usage is None else usage.files,
            "walk_complete": None if usage is None else usage.complete,
            "walk_limit": None if usage is None else usage.scan_limit,
            "filesystem": None if usage is None else {
                "bytes_available": usage.filesystem_bytes_available,
                "inodes_available": usage.filesystem_inodes_available,
                "inodes_total": usage.filesystem_inodes_total,
            },
            "budget": None if self.budget is None else {
                "max_bytes": self.budget.max_bytes, "max_files": self.budget.max_files,
            },
            "budget_exceeded": list(self.exceeded),
            "budget_enforced": False,
        }

    def summary_line(self, label: str = "work area") -> str:
        """The one operator-visible diagnostics line of this area;
        ``label`` names its kind (``provider-state area`` for S4's)."""
        usage = self.usage
        if usage is None:
            measured = "not measured"
        else:
            bound = "" if usage.complete else "at least "
            measured = f"{bound}{usage.bytes} bytes in {bound}{usage.files} files"
            if not usage.complete:
                measured += f" (walk incomplete, limit {usage.scan_limit} entries)"
            available = ", ".join(
                f"{value} {label}" for value, label in (
                    (usage.filesystem_bytes_available, "bytes available"),
                    (usage.filesystem_inodes_available, "inodes available"),
                    (usage.filesystem_inodes_total, "inodes total"),
                ) if value is not None
            )
            measured += f"; filesystem {available or 'not measured'}"
        budget = ""
        if self.budget is not None:
            state = f"exceeded ({', '.join(self.exceeded)})" if self.exceeded else "within"
            budget = (f"; budget {self.budget.max_bytes} bytes / {self.budget.max_files} files "
                      f"{state}, reported, not enforced")
        removal = "removed" if self.removed else f"NOT removed: {self.error}"
        return f"{label} {self.name}: {measured}{budget}; {removal}"


def _owned_directory_root(root: Path) -> Path:
    """Create ``root`` owner-only when missing; refuse one that is not a
    real directory, or that is world-writable without the sticky bit, where
    any user could replace an area. (A group-writable root is the ordinary
    result of a user-private-group umask and is accepted.)"""
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    resolved = root.resolve()
    info = os.lstat(resolved)
    if not stat.S_ISDIR(info.st_mode):
        raise WorkAreaError(f"work area root is not a directory: {resolved}")
    if info.st_mode & stat.S_IWOTH and not info.st_mode & stat.S_ISVTX:
        raise WorkAreaError(f"work area root is world-writable and not sticky: {resolved}")
    return resolved


def _take_lock(path: Path, *, create: bool) -> tuple[int, bool]:
    """Open (creating when asked) and exclusively ``flock`` one lock file
    without blocking; returns the descriptor and whether this call created
    the file."""
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC
    created = False
    if create:
        try:
            descriptor = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
            created = True
        except FileExistsError:
            descriptor = os.open(path, flags)
    else:
        descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise WorkAreaError(f"work area lock is not a regular file owned by this user: {path}")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise WorkAreaError(f"work area lock is held by a live process: {path}") from None
        current = os.lstat(path)
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise WorkAreaError(f"work area lock was replaced while it was taken: {path}")
    except BaseException:
        if created:
            os.unlink(path)
        os.close(descriptor)
        raise
    return descriptor, created


def create_work_area(root: Path, name: str) -> WorkArea:
    """Create one fresh, empty, owner-only (0700) area ``root/name``.

    Exclusive: the lock is taken first and the directory is made with a plain
    ``mkdir``, so an existing entry of that name -- a leftover, a foreign
    directory, a symlink -- is refused, never reused or adopted."""
    if not _WORK_AREA_NAME.fullmatch(name):
        raise WorkAreaError(f"not a work area name: {name!r}")
    area = WorkArea(_owned_directory_root(Path(root)), name)
    descriptor, created = _take_lock(area.lock_path, create=True)
    made = False
    try:
        try:
            os.mkdir(area.path, 0o700)
        except FileExistsError:
            raise WorkAreaError(f"work area already exists and is never reused: {area.path}") from None
        made = True
        os.chmod(area.path, 0o700)
        info = os.lstat(area.path)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or os.listdir(area.path):
            raise WorkAreaError(f"work area is not a fresh owner-only directory: {area.path}")
    except BaseException:
        # A directory this call made keeps its lock file, so the sweep can
        # still recognise and remove it; otherwise no lock file of ours stays.
        if created and not made:
            os.unlink(area.lock_path)
        os.close(descriptor)
        raise
    area.lock_descriptor = descriptor
    return area


def _filesystem_figures(root: Path) -> tuple[int | None, int | None, int | None]:
    try:
        facts = os.statvfs(root)
    except OSError:
        return None, None, None
    return facts.f_bavail * facts.f_frsize, facts.f_favail, facts.f_files


def measure_work_area(
    path: Path, root: Path, *, scan_limit: int = WORK_AREA_SCAN_LIMIT,
) -> WorkAreaUsage:
    """Bytes (apparent size of every non-directory entry) and files (entries
    of every kind, each an inode) below ``path``, examining at most
    ``scan_limit`` entries and never following a symlink; plus the bytes
    and inodes available on ``root``'s filesystem."""
    total_bytes = files = 0
    complete = True
    pending = [str(path)]
    while pending and complete:
        directory = pending.pop()
        try:
            with os.scandir(directory) as listing:
                for entry in listing:
                    if files >= scan_limit:
                        complete = False
                        break
                    files += 1
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(entry.path)
                    else:
                        total_bytes += info.st_size
        except OSError:
            complete = False
    return WorkAreaUsage(total_bytes, files, complete, scan_limit, *_filesystem_figures(root))


def _require_removable(path: Path, root: Path) -> bool:
    """Whether ``path`` still exists; refuse one that is not an owned real
    directory resolving directly inside ``root``."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise WorkAreaCleanupError(f"work area is not a real directory, refusing to remove it: {path}")
    if info.st_uid != os.geteuid():
        raise WorkAreaCleanupError(f"work area is not owned by this user, refusing to remove it: {path}")
    if Path(os.path.realpath(path)).parent != Path(os.path.realpath(root)):
        raise WorkAreaCleanupError(f"work area resolves outside its root, refusing to remove it: {path}")
    return True


def _open_directory(name: str, parent: int | None) -> int:
    """Open a directory without following a symlink. An owned directory the
    agent made unreadable or unwritable is made owner-rwx first."""
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode):
        raise NotADirectoryError(name)
    if info.st_mode & 0o700 != 0o700 and info.st_uid == os.geteuid():
        # Linux has no symlink-safe chmod relative to a descriptor; the lstat
        # above is the check. Under the boundary no agent process outlives
        # the provider to race it.
        os.chmod(name, stat.S_IMODE(info.st_mode) | 0o700, dir_fd=parent)
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)


def _remove_tree(path: Path) -> None:
    """Remove ``path`` and everything below it with descriptor-relative
    calls: a symlink is unlinked, never followed."""

    def listing(descriptor: int) -> list[tuple[str, bool]]:
        with os.scandir(descriptor) as entries:
            return [(entry.name, entry.is_dir(follow_symlinks=False)) for entry in entries]

    # Each frame: the directory's descriptor, its name in the parent, and the
    # entries still to remove.
    stack: list[tuple[int, str, list[tuple[str, bool]]]] = []
    try:
        top = _open_directory(str(path), None)
        stack.append((top, str(path), []))
        stack[-1][2].extend(listing(top))
        while stack:
            descriptor, _, pending = stack[-1]
            if pending:
                name, is_directory = pending.pop()
                if is_directory:
                    child = _open_directory(name, descriptor)
                    stack.append((child, name, []))
                    stack[-1][2].extend(listing(child))
                else:
                    os.unlink(name, dir_fd=descriptor)
                continue
            _, name, _ = stack.pop()
            os.close(descriptor)
            if stack:
                os.rmdir(name, dir_fd=stack[-1][0])
    finally:
        for descriptor, _, _ in stack:
            os.close(descriptor)
    os.rmdir(path)


def _unlock(area: WorkArea, *, remove_lock_file: bool) -> None:
    if remove_lock_file:
        try:
            os.unlink(area.lock_path)
        except FileNotFoundError:
            pass
    if area.lock_descriptor is not None:
        os.close(area.lock_descriptor)
        area.lock_descriptor = None


def release_work_area(
    area: WorkArea, budget: WorkAreaBudget | None = None, *, scan_limit: int | None = None,
) -> WorkAreaReport:
    """Measure (when a ``budget`` is given) and remove ``area``, then release
    its lock. Diagnostics are taken here, once; an exceeded budget is reported
    in the returned report and changes nothing else.

    Raises `WorkAreaCleanupError` when the area cannot be removed safely --
    a symlink or foreign directory in its place, a permission failure --
    keeping the lock file for a later sweep."""
    usage = None
    try:
        present = _require_removable(area.path, area.root)
        if present and budget is not None:
            if scan_limit is None:
                # One past the file budget, so a files overrun is always seen.
                scan_limit = max(WORK_AREA_SCAN_LIMIT, budget.max_files + 1)
            usage = measure_work_area(area.path, area.root, scan_limit=scan_limit)
        if present:
            _remove_tree(area.path)
        if os.path.lexists(area.path):
            raise WorkAreaCleanupError(f"work area still exists after its removal: {area.path}")
    except (OSError, WorkAreaCleanupError) as error:
        _unlock(area, remove_lock_file=False)
        message = str(error) if isinstance(error, WorkAreaCleanupError) else (
            f"work area {area.path} could not be removed: {error}")
        raise WorkAreaCleanupError(
            message, _report(area.name, usage, budget, removed=False, error=message)) from error
    _unlock(area, remove_lock_file=True)
    return _report(area.name, usage, budget, removed=True)


def _report(
    name: str, usage: WorkAreaUsage | None, budget: WorkAreaBudget | None, *, removed: bool,
    error: str | None = None,
) -> WorkAreaReport:
    exceeded: tuple[str, ...] = ()
    if usage is not None and budget is not None:
        exceeded = tuple(label for label, value, limit in (
            ("bytes", usage.bytes, budget.max_bytes), ("files", usage.files, budget.max_files),
        ) if value > limit)
    return WorkAreaReport(name, usage, budget, exceeded, removed, error)


def sweep_work_areas(root: Path, *, limit: int = WORK_AREA_SWEEP_LIMIT) -> tuple[str, ...]:
    """Remove the areas an interrupted earlier process left in ``root``.

    Only an entry this mechanism created is a candidate: a regular lock file
    owned by this user named like a work area, whose ``flock`` nobody holds.
    Everything else in the shared root -- a foreign directory of the same
    name pattern without its lock, another user's file, a live invocation's
    area -- is left untouched. At most ``limit`` root entries are examined.
    Returns the removed area names; raises `WorkAreaCleanupError` for an area
    that cannot be removed safely."""
    try:
        resolved = Path(root).resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError):
        return ()
    candidates: list[str] = []
    with os.scandir(resolved) as entries:
        for index, entry in enumerate(entries):
            if index >= limit:
                break
            name = entry.name
            if not name.endswith(WORK_AREA_LOCK_SUFFIX):
                continue
            stem = name[: -len(WORK_AREA_LOCK_SUFFIX)]
            if _WORK_AREA_NAME.fullmatch(stem) and entry.is_file(follow_symlinks=False):
                candidates.append(stem)
    removed: list[str] = []
    for stem in sorted(candidates):
        area = WorkArea(resolved, stem)
        try:
            area.lock_descriptor, _ = _take_lock(area.lock_path, create=False)
        except OSError:
            # Held by a live invocation, gone meanwhile, a symlink, or not
            # this user's: not this sweep's to touch.
            continue
        try:
            if _require_removable(area.path, resolved):
                _remove_tree(area.path)
        except (OSError, WorkAreaCleanupError) as error:
            _unlock(area, remove_lock_file=False)
            raise WorkAreaCleanupError(
                f"a leftover work area could not be removed: {area.path}: {error}") from error
        _unlock(area, remove_lock_file=True)
        removed.append(stem)
    return tuple(removed)


def refuse_work_area_placement(
    area: Path, *, protected: Mapping[str, Path], coordinator_tmp: Path | None = None,
) -> None:
    """Refuse an area that overlaps (equals, contains or lies inside) one of
    the ``protected`` locations -- the repository, the Run state, the provider
    channel, a credential -- or that is or contains the Coordinator's own
    temporary directory, which the gates inherit. Paths are compared as
    given; the caller resolves them."""
    for label, location in protected.items():
        if area == location or location in area.parents or area in location.parents:
            raise WorkAreaError(f"work area {area} overlaps the {label} {location}")
    if coordinator_tmp is not None and (area == coordinator_tmp or area in coordinator_tmp.parents):
        raise WorkAreaError(
            f"work area {area} is or contains the Coordinator temporary directory {coordinator_tmp}")


# -- Development resources (FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION, S6) -----

# `wfc prepare-checkout` writes the launch-environment file into the
# checkout's scratch directory, beside the `tmp/` that becomes TMPDIR
# (`frontdoor.prepare_checkout.ENV_FILE_NAME`/`SCRATCH_TMPDIR_NAME`).
LAUNCH_ENVIRONMENT_FILE_NAME = "launch-env.sh"
CHECKOUT_TMPDIR_NAME = "tmp"


def _real(path: Path | str) -> Path:
    return Path(os.path.realpath(path))


def development_resource_locations(
    *, repository: Path, run_state: Path, provider_channel: Path | None = None,
    authentication_path: Path | None = None, environ: Mapping[str, str] | None = None,
) -> tuple[dict[str, Path], dict[str, Path]]:
    """The I-2 locations a development resource must not overlap, as
    ``(protected, enclosing)`` for `execution_boundary.check_readable_resources`.

    Protected: the repository, the Run state, the provider channel and the
    credential when given, the Coordinator's own ``TMPDIR`` (the gates'
    temporary files, the staging root and the Claude scratch root live
    there), every work-area root (the current one and the fallback), and the
    prepared launch-environment file where its location is known -- beside
    a ``TMPDIR`` named ``tmp``, or in the checkout's default sibling scratch
    directory. Enclosing: that scratch directory, whose subdirectories stay
    admissible. Reads the process
    environment and the file system; decides nothing itself."""
    coordinator_tmp = _real(tempfile.gettempdir())
    area_root = _real(work_area_root(environ))
    protected: dict[str, Path] = {
        "repository": _real(repository),
        "Run state": _real(run_state),
        "Coordinator TMPDIR (gate temporaries, staging and Claude scratch root)": coordinator_tmp,
        "work-area root": area_root,
        "work-area fallback root": _real(WORK_AREA_FALLBACK_ROOT),
    }
    if provider_channel is not None:
        protected["provider channel"] = _real(provider_channel)
    if authentication_path is not None:
        protected["credential (WFC_BOUNDARY_AUTHENTICATION_PATH)"] = _real(authentication_path)
    enclosing: dict[str, Path] = {}
    candidates = [tmp.parent for tmp in (coordinator_tmp, area_root) if tmp.name == CHECKOUT_TMPDIR_NAME]
    repository_real = _real(repository)
    candidates.append(repository_real.parent / f"{repository_real.name}-scratch")
    for index, scratch in enumerate(dict.fromkeys(candidates)):
        launch_file = scratch / LAUNCH_ENVIRONMENT_FILE_NAME
        if os.path.lexists(launch_file):
            suffix = "" if index == 0 else f" {index + 1}"
            protected[f"prepared launch-environment file{suffix}"] = launch_file
            enclosing[f"checkout scratch directory{suffix}"] = scratch
    return protected, enclosing


def check_development_resources(
    resources: Sequence[tuple[str, Path]], *, repository: Path, run_state: Path,
    provider_channel: Path | None = None, authentication_path: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[Path, dict[str, object]]:
    """Check resolved development resources against the whole I-2 list
    before any dispatch, in either boundary mode; returns their identity
    facts. Raises `BoundaryConfigurationError` naming the resource."""
    protected, enclosing = development_resource_locations(
        repository=repository, run_state=run_state, provider_channel=provider_channel,
        authentication_path=authentication_path, environ=environ)
    return execution_boundary.check_readable_resources(resources, protected=protected, enclosing=enclosing)
