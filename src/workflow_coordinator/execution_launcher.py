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
unconstructible boundary before a Run is admitted.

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
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Mapping, Sequence

from . import execution_boundary
from .execution_boundary import BoundaryConfigurationError, Mount, MountMode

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

    ``creatable_repository_paths`` are creation grants: repository files
    that do not exist yet and may be created exactly at that path (with any
    missing parent directories) through a staged view; no directory is
    granted for them (`execution_boundary.validate`, ``creatable``).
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
) -> BoundaryGrant:
    """The one function both construction sites (`operator.py`'s per-Hop
    dispatch frame and `slice4.run_real_one_hop`'s default construction)
    share, so a per-adapter copy cannot drift (<<a-carrier>>).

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
    """
    if mode not in BOUNDARY_MODES:
        raise BoundaryConfigurationError(f"unrecognised boundary mode: {mode!r}")
    creatable: tuple[str, ...] = ()
    if mode == BUBBLEWRAP:
        entries = classify_writable_scope(repository, authorized_scope, artifact_paths)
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
    )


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
