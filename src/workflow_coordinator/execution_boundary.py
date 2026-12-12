"""Opt-in Linux filesystem boundary; callers supply already-authorized grants.

This is not an authority resolver or a replacement for post-hop scope checks.
Sources must remain stable between validation and execution; do not use with a
hostile actor concurrently changing the mount tree.

A writable grant that is an existing regular *file* is never bound itself: a
file bind mount cannot be replaced by ``rename(2)``, so the atomic replace
(temporary sibling, then rename) that provider file tools use would fail with
``EROFS``/``EBUSY``. Instead its directory is shown as a private, staged view
(``stage()`` before launch, ``carry_back()`` after exit): a Coordinator-owned
staging directory holding a copy of each authorized file, with every other
entry of the real directory bound read-only (symlinks recreated) on top of
it. Only the authorized files are copied back, after validation; anything
else created in the view stays in the staging directory and is discarded.

A *creation grant* (``validate(creatable=...)``) authorizes exactly one
repository file that does not exist yet. It uses the same staged view, of
the file's nearest existing ancestor directory: the confined process can
create the missing parent directories and the file there, privately. After
exit, ``carry_back()`` creates the missing parent directories and the file in
the repository itself -- only for the authorized path, only if the staged
result is a single-link regular file below real directories, and never over
an entry that appeared in the repository meanwhile (``O_EXCL``). No
repository directory is ever bound writable for a creation grant.

A *provider-state area* (``validate(provider_state=...)``) is a
Coordinator-created, empty host directory bound writable at the fixed
``PROVIDER_STATE_DESTINATION``. At most one *credential placement*
(``credential_placement=``, one plain file name) binds the single, already
granted authentication path read-only inside it. This module knows no
provider: which provider declares such an area, and the variable that names
it, are the adapter's declaration (``resource_plan.ProviderStateDeclaration``).

A *restricted view* (``validate(non_visible=..., visible_exceptions=...)``,
slice CX1 of FTR-WFC-CONTEXT-SCULPTING) removes repository paths from the
view without changing any write grant. A non-visible file's name is absent;
a non-visible directory stays as a read-only directory that lists only the
paths leading to its exceptions -- the declared visible exceptions and the
write and creation grants inside it, each at exactly its own extent. Every
directory that must show only some of its entries is a *filtered
directory*: a staged view whose non-visible entries are not bound, or, for
a directory that is not staged, a ``--tmpfs`` holding read-only binds of
its shown entries, closed by ``--remount-ro``. With both tuples empty the
argument vector is byte for byte the one without them.

A *development resource* (``validate(readable_resource_paths=...)``, slice S6
of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION) is a consumer-declared toolchain
or dependency store, bound read-only at its own canonical path
(path-identity mounting) and never writable. `check_readable_resources` is
the file-system half of its admissibility in both boundary modes (I-2):
existing, absolute, canonical, never ``/``, the home directory itself,
``~/.local`` or a provider-configuration directory, disjoint from the
generated system view, from every location the caller protects and from
every other resource. This module knows no class or tool: the declaration
and its resolution are ``resource_plan``'s.
See ``docs/operator_manual/ch07_diagnostics/02_failure_modes.adoc``,
``docs/warm_storage/post-beta-planning/wfc_bdy_report.adoc`` and
``docs/warm_storage/post-beta-planning/wfc_fnc_report.adoc``.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import errno
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
from typing import Mapping, Sequence


class BoundaryConfigurationError(ValueError):
    """The requested boundary cannot be represented safely."""


class MountMode(Enum):
    READ_ONLY = "read-only"
    WRITABLE = "writable"
    SCRATCH = "scratch"
    EXTERNAL_SCRATCH = "external-scratch"


# Fixed, short destination for the one caller-designated external scratch
# bind -- the invocation's work area, for both adapters (S2 of
# FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION); nested inside the private /tmp
# tmpfs so it never substitutes for it.
EXTERNAL_SCRATCH_DESTINATION = PurePosixPath('/tmp/s')

# Fixed destination of the invocation's provider-state area (S4 of
# FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION): a second Coordinator-created,
# host-disk work area, writable, for the provider's own state (an
# adapter-declared environment variable names it). Deliberately outside the
# private /tmp: a provider may refuse to place executable helpers under a
# temporary directory (the Codex bug record's variant B), and the area is not
# a temporary location of the agent's tools. Outside every generated
# system-view root; `validate()` refuses an overlap with any other destination.
PROVIDER_STATE_DESTINATION = PurePosixPath('/wfc/provider-state')

# The one admitted shape of a credential placement: a single plain file name
# inside the provider-state area (no separator, no leading dot, so never `.`,
# `..` or a hidden entry). See `credential_placement_name`.
_CREDENTIAL_PLACEMENT_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9._-]{0,127}')

# Default private /tmp tmpfs size cap (256 MiB); see the Operator Manual.
# A bound is Slice A's answer to scratch abuse at this one location: an agent
# filling the private tmpfs exhausts a bounded allocation, not the host's own
# /tmp. It is not the whole answer -- bwrap's own base/root tmpfs is a second
# in-view target, which --remount-ro / (below) addresses separately.
DEFAULT_TMP_SIZE_BYTES = 256 * 1024 * 1024

# Narrow, generated (never caller-supplied) read-only /etc view: name
# resolution, TLS trust and user lookup. Each is bound only if present on the
# host. Classification: generated system-view entries (outside-sources);
# fixed, identical for every invocation, never a Mount value.
GENERATED_ETC_READONLY: tuple[str, ...] = (
    '/etc/resolv.conf', '/etc/hosts', '/etc/nsswitch.conf', '/etc/ssl/certs', '/etc/passwd',
)

# The Coordinator's own Run-state/audit file names; a provider channel
# directory must contain none of them, so a Run state directory passed by
# mistake as the channel is refused rather than mounted.
RUN_STATE_FILE_NAMES = frozenset({
    'run.json', 'checkpoint.json', 'dispatch.json', 'execution-evidence.json', 'usage.json',
    'work-areas.json', 'development-resources.json',
})

# Upper bound on the symlink chain a provider-executable path is followed
# through (<<m7>>/<<m8>>'s fourth designated kind): a controlled, bounded
# resolution done by this module itself, never ``Path.resolve()``, so a
# cycle or an absurd chain is refused by name instead of hanging or silently
# adopting whatever the host eventually resolves to.
_MAX_PROVIDER_EXECUTABLE_SYMLINK_HOPS = 40

# Directory/file names this module never exposes through the
# provider-executable mount category, regardless of what an operator names:
# these are provider *configuration* locations (credentials, settings), and
# authentication is a separate, explicit decision (`readable_host_paths`),
# never this one.
RESERVED_PROVIDER_CONFIG_NAMES: frozenset[str] = frozenset({'.claude', '.codex'})

# Read-only source masking a file-form `.git` (a linked worktree's or a
# submodule's gitdir pointer). It is a live host inode, so a nested sandbox
# -- Claude Code's own bwrap binds `<cwd>/.git` onto itself -- can bind the
# masked path again; the former `--ro-bind-data` mask was backed by a file
# bwrap deletes, which a nested bind cannot use (ENOENT). bwrap's --ro-bind
# adds `nodev`, so the mask can be neither opened nor replaced in the view.
GIT_FILE_MASK_SOURCE = '/dev/null'

# Prefix of the Coordinator-owned, per-invocation staging directory that
# carries the private view of a directory holding authorized writable files.
STAGING_PREFIX = 'wfc-boundary-staging-'

# Upper bound on the staging notes reported per invocation; see carry_back().
_MAX_STAGING_NOTES = 20


@dataclass(frozen=True)
class Mount:
    source: Path | None
    destination: PurePosixPath
    mode: MountMode


@dataclass(frozen=True)
class CreatableFile:
    """A creation grant: one not-yet-existing repository file (``target``)
    and its nearest existing ancestor directory (``anchor``), whose staged
    view is where the confined process creates it."""

    target: Path
    anchor: Path


@dataclass(frozen=True)
class ValidatedBoundary:
    repository: Path
    mounts: tuple[Mount, ...]
    binary: str
    external_scratch: Path | None = None
    provider_channel: Path | None = None
    provider_channel_writable: bool = False
    readable_host_paths: tuple[Path, ...] = ()
    tmp_size_bytes: int = DEFAULT_TMP_SIZE_BYTES
    # Coordinator-owned directory outside the repository; required by
    # build_argv() whenever a writable mount is a regular file or a creation
    # grant is present (see stage()).
    staging_root: Path | None = None
    creatable: tuple[CreatableFile, ...] = ()
    # The operator-selected provider-executable entries (<<m7>>/<<m8>>'s
    # fourth designated kind): each may itself be a symlink; build_argv()
    # recreates its whole chain and binds only the final file or directory
    # read-only. See _resolve_host_symlink_chain().
    provider_executable_paths: tuple[Path, ...] = ()
    # The invocation's provider-state area, bound writable at
    # PROVIDER_STATE_DESTINATION, and the one credential placement inside it
    # (a file name; the single readable host path bound read-only there).
    provider_state: Path | None = None
    credential_placement: str | None = None
    # Consumer-declared development resources (S6), each bound read-only at
    # its own canonical path.
    readable_resource_paths: tuple[Path, ...] = ()
    # The restricted view (CX1): absolute repository paths removed from the
    # view, and the visible exceptions declared inside them, each a sorted
    # tuple. Write exceptions are not carried here: they are the writable
    # mounts and creation grants above. See `_view_plan`.
    non_visible: tuple[Path, ...] = ()
    visible_exceptions: tuple[Path, ...] = ()


@dataclass(frozen=True)
class StagedFile:
    """One authorized repository file and its staged copy."""

    source: Path
    staged: Path
    sha256: str
    # (st_dev, st_ino, st_size, st_mtime_ns) of ``source`` when it was staged.
    identity: tuple[int, int, int, int]


@dataclass(frozen=True)
class StagedCreation:
    """One creation grant and the staged view it is created in."""

    repository: Path
    target: Path
    anchor: Path
    # (st_dev, st_ino) of ``anchor`` when it was staged.
    anchor_identity: tuple[int, int]
    view: Path


@dataclass(frozen=True)
class Staging:
    """What ``stage()`` created; consumed by ``carry_back()``."""

    root: Path
    # (real repository directory, staged directory shown in its place)
    views: tuple[tuple[Path, Path], ...]
    files: tuple[StagedFile, ...]
    created: tuple[StagedCreation, ...] = ()
    # (real repository directory, names of its entries the staged view does
    # not show) per staged view of a restricted view (CX1); carry_back()
    # treats these names as absent from the real directory.
    omitted: tuple[tuple[Path, tuple[str, ...]], ...] = ()


def _real_path(path: Path) -> Path:
    if not path.is_absolute() or path != path.resolve(strict=False):
        raise BoundaryConfigurationError(f"source must be an absolute real path: {path}")
    if not path.exists():
        raise BoundaryConfigurationError(f"source does not exist: {path}")
    return path


def _check_writable_aliases(source: Path) -> None:
    """Reject non-directory inodes reachable through another name.

    Do not follow symlinks: their targets are resolved inside the sandbox.
    As with mount validation generally, the source tree must remain stable.
    """
    try:
        pending = [source]
        while pending:
            path = pending.pop()
            info = path.lstat()
            # Directory link counts include their subdirectories. Linux does
            # not permit ordinary users to create hardlinks to directories.
            # Every other inode type, including symlinks and special files,
            # can have metadata changed through a writable hardlink alias.
            if not stat.S_ISDIR(info.st_mode) and info.st_nlink != 1:
                raise BoundaryConfigurationError(f"writable entry has hardlink aliases: {path}")
            if stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as entries:
                    pending.extend(Path(entry.path) for entry in entries)
    except OSError as exc:
        raise BoundaryConfigurationError(f"cannot inspect writable source: {source}") from exc


def _check_no_overlap(path: Path, other: Path, message: str) -> None:
    if path == other or path in other.parents or other in path.parents:
        raise BoundaryConfigurationError(message)


def _system_roots() -> tuple[Path, ...]:
    return tuple(Path(p).resolve() for p in ("/usr", "/bin", "/sbin", "/lib", "/lib64") if os.path.exists(p))


def _generated_system_view_paths(system_roots: Sequence[Path]) -> tuple[PurePosixPath, ...]:
    """Fixed absolute destinations the generated view occupies unconditionally."""
    generated = [PurePosixPath(str(root)) for root in system_roots]
    generated += [PurePosixPath(p) for p in GENERATED_ETC_READONLY if os.path.exists(p)]
    generated += [PurePosixPath('/dev'), PurePosixPath('/proc'), PurePosixPath('/tmp')]
    return tuple(generated)


def _check_not_in_generated_system_view(dest: PurePosixPath, system_roots: Sequence[Path], *, context: str) -> None:
    for generated in _generated_system_view_paths(system_roots):
        if dest == generated or dest in generated.parents or generated in dest.parents:
            raise BoundaryConfigurationError(f"{context} destination overlaps the generated system view: {dest}")


def _creatable_anchor(repository: Path, target: Path) -> Path:
    """The nearest existing ancestor directory of a creation grant, walked
    down from the repository with ``lstat`` (never following a symlink).

    Refuses every constellation in which exactly this file could not be
    created: a target outside the repository, under `.git`, already present
    (any type, including a dangling symlink), or below an existing symlink or
    non-directory."""
    if not isinstance(target, Path) or not target.is_absolute() or '..' in target.parts:
        raise BoundaryConfigurationError(f"creation grant must be an absolute repository path: {target}")
    try:
        relative = target.relative_to(repository)
    except ValueError as exc:
        raise BoundaryConfigurationError(f"creation grant must be inside the repository: {target}") from exc
    if not relative.parts or '.git' in relative.parts:
        raise BoundaryConfigurationError(f"creation grant must name a non-.git repository file: {target}")
    anchor = repository
    for index, name in enumerate(relative.parts):
        candidate = anchor / name
        try:
            info = os.lstat(candidate)
        except FileNotFoundError:
            return anchor
        except OSError as exc:
            raise BoundaryConfigurationError(f"cannot inspect creation grant path: {candidate}") from exc
        if index == len(relative.parts) - 1:
            raise BoundaryConfigurationError(f"creation grant target already exists: {target}")
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise BoundaryConfigurationError(
                f"creation grant lies below a symlink or non-directory: {candidate}")
        anchor = candidate
    raise BoundaryConfigurationError(f"creation grant target already exists: {target}")  # pragma: no cover


def _view_path(repository: Path, candidate: object, *, what: str) -> Path:
    """One path of the restricted view (``what`` names its field), checked
    lexically: refuses by name a path that is not absolute or contains
    ``..``, lies outside the repository or is the repository itself, or
    passes through `.git`. See `_check_view_path_exists` for the rest."""
    if not isinstance(candidate, (str, PurePosixPath)):
        raise BoundaryConfigurationError(f"{what} must be an absolute repository path: {candidate!r}")
    path = Path(candidate)
    if not path.is_absolute() or '..' in path.parts:
        raise BoundaryConfigurationError(f"{what} must be an absolute repository path: {path}")
    try:
        relative = path.relative_to(repository)
    except ValueError as exc:
        raise BoundaryConfigurationError(f"{what} lies outside the repository: {path}") from exc
    if not relative.parts:
        raise BoundaryConfigurationError(f"{what} must lie inside the repository, not be its root: {path}")
    if '.git' in relative.parts:
        raise BoundaryConfigurationError(f"{what} passes through .git: {path}")
    return path


def _check_view_path_exists(repository: Path, path: Path, *, what: str) -> None:
    """Walk one lexically checked restricted-view path down from the
    repository with ``lstat``, never following a symlink: refuses by name a
    path that is or passes through a symlink, does not exist, or is not an
    existing regular file or real directory."""
    relative = path.relative_to(repository)
    current = repository
    for index, name in enumerate(relative.parts):
        current = current / name
        try:
            info = os.lstat(current)
        except FileNotFoundError as exc:
            raise BoundaryConfigurationError(f"{what} does not exist: {path}") from exc
        except OSError as exc:
            raise BoundaryConfigurationError(f"{what} cannot be inspected: {path}") from exc
        if stat.S_ISLNK(info.st_mode):
            raise BoundaryConfigurationError(f"{what} is or passes through a symlink ({current}): {path}")
        last = index == len(relative.parts) - 1
        if not stat.S_ISDIR(info.st_mode) and not (last and stat.S_ISREG(info.st_mode)):
            raise BoundaryConfigurationError(
                f"{what} is not an existing regular file or real directory ({current}): {path}")


def _resolve_host_symlink_chain(
    entry: Path, *, max_hops: int = _MAX_PROVIDER_EXECUTABLE_SYMLINK_HOPS,
) -> tuple[tuple[tuple[Path, str], ...], Path]:
    """Walk ``entry`` through its own symlink chain, one host ``lstat``/
    ``readlink`` at a time -- the controlled alternative to ``Path.resolve()``,
    which this module never calls on an operator-supplied provider-executable
    path. Returns every hop walked, in order (each hop's own absolute path
    and its literal, unfollowed target string -- what build_argv() recreates
    with ``--symlink``), and the final non-symlink path, which must be a
    regular file or a directory. Refuses a cycle or a chain longer than
    ``max_hops`` rather than hang or silently adopt an unbounded resolution.
    """
    if not entry.is_absolute():
        raise BoundaryConfigurationError(f"provider executable path must be absolute: {entry}")
    hops: list[tuple[Path, str]] = []
    visited: set[Path] = set()
    current = entry
    for _ in range(max_hops):
        try:
            info = current.lstat()
        except OSError as exc:
            raise BoundaryConfigurationError(f"provider executable path cannot be inspected: {current}") from exc
        if not stat.S_ISLNK(info.st_mode):
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise BoundaryConfigurationError(
                    f"provider executable path is neither a regular file nor a directory: {current}")
            return tuple(hops), current
        if current in visited:
            raise BoundaryConfigurationError(f"provider executable path has a circular symlink: {entry}")
        visited.add(current)
        raw_target = os.readlink(current)
        target = PurePosixPath(raw_target)
        next_path = Path(target) if target.is_absolute() else current.parent / target
        hops.append((current, raw_target))
        current = Path(os.path.normpath(str(next_path)))
    raise BoundaryConfigurationError(
        f"provider executable path has more than {max_hops} symlink hops: {entry}")


def _check_canonical_directory_components(path: Path) -> None:
    """Refuse a provider-executable path whose directory lies behind a
    symlinked directory component (F001, WI-WFC-PROVIDER-BOUNDARY-003 H003).

    Every other guardrail in this category -- the repository/system/mount
    overlap checks and ``_check_provider_executable_not_broad`` -- is applied
    to ``path`` as a literal string, while ``build_argv()`` hands that same
    string to bwrap, which resolves it through the host kernel. If a
    directory component of ``path`` is itself a symlink, the literal string
    and the inode bwrap actually binds can diverge (a symlinked directory can
    alias ``~/.local``, a reserved provider-configuration name, the
    repository, or another mount). ``_resolve_host_symlink_chain`` only walks
    each hop's own *last* component, so it does not catch this; this check
    does, by requiring every directory component to already be its own
    canonical form. The final component of ``path`` itself is deliberately
    excluded: it may legitimately be a symlink (that is the chain
    ``_resolve_host_symlink_chain`` walks and ``build_argv()`` recreates)."""
    parent = path.parent
    if Path(os.path.realpath(str(parent))) != parent:
        raise BoundaryConfigurationError(
            f"provider executable path has a symlinked directory component: {path}")


def _check_provider_executable_not_broad(path: Path) -> None:
    """Fail-closed guardrails specific to the provider-executable category
    (never required of ``readable_host_paths``, whose breadth is the
    operator's own responsibility, F3): refuse the whole home directory or
    the whole ``~/.local`` named outright, and refuse any path passing
    through a reserved provider *configuration* directory name. A narrower
    path inside either location -- the actual install tree -- is unaffected.

    ``home`` is ``Path.home()``'s own canonical form (WI-WFC-PROVIDER-
    BOUNDARY-003 H005 non-blocking observation): every involved path this
    category checks is already canonical by the time it reaches here
    (``_check_canonical_directory_components`` runs first), so comparing it
    against the literal, possibly-symlinked ``$HOME`` would let an operator
    reach the same inode by naming its canonical form directly -- on a host
    where ``$HOME`` itself is reached through a symlink, that canonical form
    is a different string, and the literal comparison below would silently
    miss it."""
    home = Path(os.path.realpath(Path.home()))
    if path in (home, home / '.local'):
        raise BoundaryConfigurationError(
            f"provider executable path must not be the whole home directory or ~/.local: {path}")
    if set(path.parts) & RESERVED_PROVIDER_CONFIG_NAMES:
        raise BoundaryConfigurationError(
            f"provider executable path must not pass through a provider configuration directory: {path}")


def credential_placement_name(value: object) -> str:
    """``value`` if it is an admissible credential placement: one plain file
    name (``[A-Za-z0-9_][A-Za-z0-9._-]*``, at most 128 characters) that the
    boundary joins to the provider-state area. Anything else -- a path with a
    separator, ``.``/``..``, a hidden name, an absolute path, a sequence of
    several placements -- is a `BoundaryConfigurationError`, so the placement
    can never name a destination outside the area."""
    if not isinstance(value, str) or not _CREDENTIAL_PLACEMENT_NAME.fullmatch(value):
        raise BoundaryConfigurationError(
            f"a credential placement is one plain file name inside the provider-state area, not {value!r}")
    return value


def _check_channel_not_run_state(channel: Path) -> None:
    try:
        with os.scandir(channel) as entries:
            names = {entry.name for entry in entries}
    except OSError as exc:
        raise BoundaryConfigurationError(f"cannot inspect provider channel directory: {channel}") from exc
    present = names & RUN_STATE_FILE_NAMES
    if present:
        raise BoundaryConfigurationError(
            "provider channel directory must not be the Coordinator's Run state directory "
            f"(contains: {', '.join(sorted(present))})"
        )


def generated_system_view_paths() -> tuple[PurePosixPath, ...]:
    """The host paths the generated system view occupies on this host: the
    system roots, the generated ``/etc`` entries, ``/dev``, ``/proc`` and the
    private ``/tmp``."""
    return _generated_system_view_paths(_system_roots())


def _check_readable_resource_shape(path: Path, label: str) -> Path:
    """An existing, absolute, canonical regular file or directory that is not
    ``/``, the home directory, ``~/.local`` or below a provider-configuration
    directory (I-2). Canonical means no symlink anywhere on the path, so the
    string checked is the inode bound."""
    if not isinstance(path, Path) or not path.is_absolute():
        raise BoundaryConfigurationError(f"development resource {label} must be an absolute path: {path}")
    if not path.exists():
        raise BoundaryConfigurationError(f"development resource {label} does not exist: {path}")
    canonical = Path(os.path.realpath(path))
    if canonical != path:
        raise BoundaryConfigurationError(
            f"development resource {label} is not canonical: {path} resolves to {canonical}; "
            "name the canonical path in the launch environment")
    if not (path.is_dir() or path.is_file()):
        raise BoundaryConfigurationError(
            f"development resource {label} is neither a regular file nor a directory: {path}")
    home = Path(os.path.realpath(Path.home()))
    if path in (Path('/'), home, home / '.local'):
        raise BoundaryConfigurationError(
            f"development resource {label} must not be /, the whole home directory or ~/.local: {path}")
    if set(path.parts) & RESERVED_PROVIDER_CONFIG_NAMES:
        raise BoundaryConfigurationError(
            f"development resource {label} must not pass through a provider configuration directory: {path}")
    return path


def check_readable_resources(
    resources: Sequence[tuple[str, Path]], *,
    protected: Mapping[str, Path] | None = None,
    enclosing: Mapping[str, Path] | None = None,
) -> dict[Path, dict[str, object]]:
    """The file-system half of a development resource's admissibility (I-2),
    in both boundary modes, before any dispatch.

    ``resources`` are ``(name, path)`` pairs. Each must pass
    `_check_readable_resource_shape`, must not overlap (equal, contain or lie
    inside) the generated system view, any ``protected`` location (label to
    canonical path) or another resource, and must not be or contain any
    ``enclosing`` location -- one whose subdirectories stay admissible (the
    checkout scratch directory: a subdirectory of it is, the whole directory
    is not).
    Returns each path's identity facts (kind, device, inode, mode) for the
    invocation record; raises `BoundaryConfigurationError` naming the
    resource and the location."""
    identities: dict[Path, dict[str, object]] = {}
    checked: list[tuple[str, Path]] = []
    generated = generated_system_view_paths()
    for name, candidate in resources:
        path = _check_readable_resource_shape(Path(candidate), name)
        pure = PurePosixPath(str(path))
        for view in generated:
            if pure == view or pure in view.parents or view in pure.parents:
                raise BoundaryConfigurationError(
                    f"development resource {name} ({path}) overlaps the generated system view ({view})")
        for label, location in (enclosing or {}).items():
            location = Path(location)
            if path == location or path in location.parents:
                raise BoundaryConfigurationError(
                    f"development resource {name} ({path}) is or contains the {label} ({location}); "
                    "declare the subdirectory that holds the resource instead")
        for label, location in (protected or {}).items():
            _check_no_overlap(path, Path(location),
                              f"development resource {name} ({path}) overlaps the {label} ({location})")
        for other_name, other in checked:
            _check_no_overlap(path, other, f"development resources {other_name} and {name} overlap: {path}")
        checked.append((name, path))
        info = os.stat(path)
        identities[path] = {
            "kind": "directory" if stat.S_ISDIR(info.st_mode) else "file",
            "device": info.st_dev, "inode": info.st_ino, "mode": oct(stat.S_IMODE(info.st_mode)),
        }
    return identities


def validate(
    repository: Path,
    mounts: Sequence[Mount],
    *,
    binary: str = "bwrap",
    external_scratch: Path | None = None,
    provider_channel: Path | None = None,
    provider_channel_writable: bool = False,
    readable_host_paths: Sequence[Path] = (),
    tmp_size_bytes: int = DEFAULT_TMP_SIZE_BYTES,
    staging_root: Path | None = None,
    creatable: Sequence[Path] = (),
    provider_executable_paths: Sequence[Path] = (),
    provider_state: Path | None = None,
    credential_placement: str | None = None,
    readable_resource_paths: Sequence[Path] = (),
    non_visible: Sequence[Path] = (),
    visible_exceptions: Sequence[Path] = (),
) -> ValidatedBoundary:
    executable = shutil.which(binary)
    if not executable or not os.path.isfile(executable) or not os.access(executable, os.X_OK):
        raise BoundaryConfigurationError(f"bwrap is missing or not executable: {binary}")
    if not isinstance(tmp_size_bytes, int) or isinstance(tmp_size_bytes, bool) or tmp_size_bytes <= 0:
        raise BoundaryConfigurationError("tmp_size_bytes must be a positive integer")
    repository = _real_path(Path(repository))
    system_roots = _system_roots()
    if any(repository == root or repository in root.parents or root in repository.parents for root in system_roots):
        raise BoundaryConfigurationError("repository overlaps a system mount")
    git_entry = repository / ".git"
    if not repository.is_dir() or git_entry.is_symlink() or not (git_entry.is_dir() or git_entry.is_file()):
        raise BoundaryConfigurationError("repository must contain a real .git directory or file")
    if git_entry.is_file():
        try:
            mask_is_device = stat.S_ISCHR(os.stat(GIT_FILE_MASK_SOURCE).st_mode)
        except OSError:
            mask_is_device = False
        if not mask_is_device:
            raise BoundaryConfigurationError(
                f"a file-form .git is masked with {GIT_FILE_MASK_SOURCE}, which is not a character device here"
            )
    checked = []
    destinations: list[PurePosixPath] = []
    for mount in mounts:
        if not isinstance(mount, Mount) or not isinstance(mount.mode, MountMode) or not isinstance(mount.destination, PurePosixPath):
            raise BoundaryConfigurationError("invalid mount specification")
        if mount.mode is MountMode.EXTERNAL_SCRATCH:
            raise BoundaryConfigurationError(
                "external scratch mounts must be requested via the external_scratch parameter, not constructed directly")
        dest = mount.destination
        if not dest.is_absolute() or '..' in dest.parts or str(dest) == '/':
            raise BoundaryConfigurationError(f"invalid destination: {dest}")
        if any(dest == other or dest in other.parents or other in dest.parents for other in destinations):
            raise BoundaryConfigurationError(f"overlapping destinations: {dest}")
        destinations.append(dest)
        if mount.mode is MountMode.SCRATCH:
            if mount.source is not None or dest != PurePosixPath('/tmp'):
                raise BoundaryConfigurationError("scratch must be private tmpfs at /tmp")
        else:
            if mount.source is None:
                raise BoundaryConfigurationError("bind source required")
            source = _real_path(Path(mount.source))
            try:
                relative = source.relative_to(repository)
            except ValueError as exc:
                raise BoundaryConfigurationError("bind sources must be inside repository") from exc
            if not relative.parts or '.git' in relative.parts or dest != PurePosixPath(str(source)):
                raise BoundaryConfigurationError(
                    "bind must map an existing non-.git repository subpath to its own path (path-identity mounting)"
                )
            if not (source.is_file() or source.is_dir()):
                raise BoundaryConfigurationError("only regular files and directories are supported")
            if mount.mode is MountMode.WRITABLE:
                _check_writable_aliases(source)
            checked.append(Mount(source, dest, mount.mode))
            continue
        checked.append(mount)
    if sum(m.mode is MountMode.SCRATCH for m in checked) != 1:
        raise BoundaryConfigurationError("exactly one private scratch mount is required")

    # Creation grants are not mounts: each is shown through the staged view of
    # its nearest existing ancestor directory (see stage()). Each must be
    # disjoint from every mount destination and from every other creation
    # grant -- one nested in another could never be a file.
    resolved_creatable: list[CreatableFile] = []
    for candidate in creatable:
        target = Path(candidate)
        anchor = _creatable_anchor(repository, target)
        dest = PurePosixPath(str(target))
        if any(dest == other or dest in other.parents or other in dest.parents for other in destinations):
            raise BoundaryConfigurationError(f"creation grant overlaps another mount: {target}")
        for other in resolved_creatable:
            _check_no_overlap(target, other.target, f"creation grants overlap one another: {target}")
        resolved_creatable.append(CreatableFile(target, anchor))

    def _check_outside_source(source: Path, *, kind: str) -> Path:
        resolved = _real_path(Path(source))
        _check_no_overlap(resolved, repository, f"{kind} overlaps the repository")
        for root in system_roots:
            _check_no_overlap(resolved, root, f"{kind} overlaps a system mount")
        for mount in checked:
            if mount.source is not None:
                _check_no_overlap(resolved, mount.source, f"{kind} overlaps another mount's source")
        return resolved

    resolved_external_scratch: Path | None = None
    if external_scratch is not None:
        resolved_external_scratch = _check_outside_source(external_scratch, kind="external scratch root")
        if not resolved_external_scratch.is_dir():
            raise BoundaryConfigurationError("external scratch root must be a directory")
        for other_dest in destinations:
            if other_dest == PurePosixPath('/tmp'):
                continue  # the external scratch bind is deliberately nested inside the private tmpfs
            if (EXTERNAL_SCRATCH_DESTINATION == other_dest or EXTERNAL_SCRATCH_DESTINATION in other_dest.parents
                    or other_dest in EXTERNAL_SCRATCH_DESTINATION.parents):
                raise BoundaryConfigurationError(f"external scratch destination overlaps another mount: {other_dest}")
        _check_writable_aliases(resolved_external_scratch)

    resolved_provider_channel: Path | None = None
    if provider_channel is not None:
        resolved_provider_channel = _check_outside_source(provider_channel, kind="provider channel directory")
        if not resolved_provider_channel.is_dir():
            raise BoundaryConfigurationError("provider channel directory must be a directory")
        if resolved_external_scratch is not None:
            _check_no_overlap(resolved_provider_channel, resolved_external_scratch,
                               "provider channel directory overlaps the external scratch root")
        _check_channel_not_run_state(resolved_provider_channel)
        channel_dest = PurePosixPath(str(resolved_provider_channel))
        if any(channel_dest == other or channel_dest in other.parents or other in channel_dest.parents
               for other in destinations):
            raise BoundaryConfigurationError(f"provider channel destination overlaps another mount: {channel_dest}")
        if channel_dest == EXTERNAL_SCRATCH_DESTINATION or channel_dest in EXTERNAL_SCRATCH_DESTINATION.parents \
                or EXTERNAL_SCRATCH_DESTINATION in channel_dest.parents:
            raise BoundaryConfigurationError("provider channel destination overlaps the external scratch bind")
        _check_not_in_generated_system_view(channel_dest, system_roots, context="provider channel")
        destinations.append(channel_dest)
        if provider_channel_writable:
            _check_writable_aliases(resolved_provider_channel)

    resolved_readable_host_paths: list[Path] = []
    for candidate in readable_host_paths:
        resolved = _check_outside_source(candidate, kind="provider authentication path")
        if not (resolved.is_file() or resolved.is_dir()):
            raise BoundaryConfigurationError("provider authentication path must be a regular file or directory")
        if resolved_provider_channel is not None:
            _check_no_overlap(resolved, resolved_provider_channel,
                               "provider authentication path overlaps the provider channel directory")
        if resolved_external_scratch is not None:
            _check_no_overlap(resolved, resolved_external_scratch,
                               "provider authentication path overlaps the external scratch root")
        for already in resolved_readable_host_paths:
            _check_no_overlap(resolved, already, "provider authentication paths overlap one another")
        dest = PurePosixPath(str(resolved))
        if any(dest == other or dest in other.parents or other in dest.parents for other in destinations):
            raise BoundaryConfigurationError(f"provider authentication destination overlaps another mount: {dest}")
        _check_not_in_generated_system_view(dest, system_roots, context="provider authentication path")
        destinations.append(dest)
        resolved_readable_host_paths.append(resolved)

    # Provider-executable grant (<<m7>>/<<m8>>'s fourth designated kind,
    # extended by WI-WFC-PROVIDER-BOUNDARY-003 and again by this Commission,
    # which adds `derive_required_provider_resources` so the launcher can
    # name a safely-determinable shebang interpreter or npm package
    # directory alongside an entry, without this function knowing the
    # difference): unlike every mount above, an entry here may itself be a
    # symlink -- the one place this module performs its own controlled
    # resolution rather than requiring an already-canonical real path. Every
    # path the chain actually touches (the entry, each hop, and the final
    # target) is checked exactly like an external mount source:
    # outside the repository, outside the system roots, outside every other
    # mount and designated path, outside the generated system view, and
    # additionally never the whole home directory, ``~/.local``, or a
    # reserved provider-configuration name -- narrower than
    # ``readable_host_paths`` by design (F3 does not apply here). Every one of
    # those checks is applied to the path as a literal string, so each must
    # also have a canonical (non-symlinked) directory component
    # (``_check_canonical_directory_components``): otherwise the literal
    # string these checks see and the inode bwrap actually resolves and binds
    # could diverge (F001, WI-WFC-PROVIDER-BOUNDARY-003 H003).
    resolved_provider_executable_paths: list[Path] = []
    _provider_executable_involved: list[Path] = []
    _provider_executable_destinations: set[PurePosixPath] = set()
    for candidate in provider_executable_paths:
        entry = Path(candidate)
        hops, final = _resolve_host_symlink_chain(entry)
        involved: list[Path] = []
        seen_in_entry: set[Path] = set()
        for path in (entry, *(hop for hop, _ in hops), final):
            if path not in seen_in_entry:
                seen_in_entry.add(path)
                involved.append(path)
        for path in involved:
            _check_canonical_directory_components(path)
            _check_provider_executable_not_broad(path)
            _check_no_overlap(path, repository, "provider executable path overlaps the repository")
            for root in system_roots:
                _check_no_overlap(path, root, "provider executable path overlaps a system mount")
            for mount in checked:
                if mount.source is not None:
                    _check_no_overlap(path, mount.source, "provider executable path overlaps another mount's source")
            if resolved_external_scratch is not None:
                _check_no_overlap(path, resolved_external_scratch,
                                   "provider executable path overlaps the external scratch root")
            if resolved_provider_channel is not None:
                _check_no_overlap(path, resolved_provider_channel,
                                   "provider executable path overlaps the provider channel directory")
            for already in resolved_readable_host_paths:
                _check_no_overlap(path, already, "provider executable path overlaps the provider authentication path")
            # Two entries of this one category may legitimately nest -- a
            # directory entry's whole subtree, including another entry's
            # own resolved hop or final target, is already reachable by
            # design (ch01's "for a directory, everything under it"); an
            # operator naming a package directory alongside the version-
            # manager `bin` entry that resolves inside it (H002's own
            # non-blocking suggestion, and exactly the shape
            # `derive_required_provider_resources` now derives
            # automatically) is containment, not an accidental double
            # grant. Only a literal duplicate -- the same path named twice
            # -- is refused, as a meaningless repetition.
            if path in _provider_executable_involved:
                raise BoundaryConfigurationError(f"provider executable paths name the same path twice: {path}")
            dest = PurePosixPath(str(path))
            if any(
                (dest == other or dest in other.parents or other in dest.parents)
                for other in destinations
                if other not in _provider_executable_destinations
            ):
                raise BoundaryConfigurationError(f"provider executable destination overlaps another mount: {dest}")
            _check_not_in_generated_system_view(dest, system_roots, context="provider executable path")
            destinations.append(dest)
            _provider_executable_involved.append(path)
            _provider_executable_destinations.add(dest)
        resolved_provider_executable_paths.append(entry)

    # Development resources (S6): read-only at their own canonical path, never
    # a symlink anywhere on the path (so the string checked is the inode
    # bound), and disjoint from the repository, the system roots, every mount
    # source and designated path above, the generated system view (the
    # private /tmp included) and one another. A symlink *inside* a resource
    # is not followed here: inside the view it resolves against the view.
    resolved_resource_paths: list[Path] = []
    for candidate in readable_resource_paths:
        resolved = _check_readable_resource_shape(Path(candidate), "path")
        _check_outside_source(resolved, kind="development resource")
        for other, kind in ((resolved_external_scratch, "external scratch root"),
                            (resolved_provider_channel, "provider channel directory"),
                            *((path, "provider authentication path") for path in resolved_readable_host_paths),
                            *((path, "provider executable path") for path in _provider_executable_involved),
                            *((path, "development resource") for path in resolved_resource_paths)):
            if other is not None:
                _check_no_overlap(resolved, other, f"development resource {resolved} overlaps the {kind}")
        dest = PurePosixPath(str(resolved))
        if any(dest == other or dest in other.parents or other in dest.parents for other in destinations):
            raise BoundaryConfigurationError(f"development resource destination overlaps another mount: {dest}")
        _check_not_in_generated_system_view(dest, system_roots, context="development resource")
        destinations.append(dest)
        resolved_resource_paths.append(resolved)

    # Provider-state area (S4 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION): a
    # Coordinator-created, fresh, owned host directory, bound writable at the
    # fixed PROVIDER_STATE_DESTINATION and validated like the external
    # scratch: a real directory outside the repository, the system roots and
    # every other mount, disjoint from the external scratch, the channel, the
    # authentication path and every provider-executable path, without
    # hardlink aliases, and empty (never reused).
    resolved_provider_state: Path | None = None
    if provider_state is not None:
        if Path(provider_state).is_symlink():
            raise BoundaryConfigurationError("provider state area must not be a symlink")
        resolved_provider_state = _check_outside_source(provider_state, kind="provider state area")
        if not resolved_provider_state.is_dir():
            raise BoundaryConfigurationError("provider state area must be a directory")
        for other, kind in ((resolved_external_scratch, "external scratch root"),
                            (resolved_provider_channel, "provider channel directory"),
                            *((path, "provider authentication path") for path in resolved_readable_host_paths),
                            *((path, "provider executable path") for path in _provider_executable_involved),
                            *((path, "development resource") for path in resolved_resource_paths)):
            if other is not None:
                _check_no_overlap(resolved_provider_state, other, f"provider state area overlaps the {kind}")
        _check_writable_aliases(resolved_provider_state)
        with os.scandir(resolved_provider_state) as entries:
            if any(True for _ in entries):
                raise BoundaryConfigurationError(
                    "provider state area must be empty when the view is built (never reused): "
                    f"{resolved_provider_state}")
        state_dest = PROVIDER_STATE_DESTINATION
        if any(state_dest == other or state_dest in other.parents or other in state_dest.parents
               for other in destinations):
            raise BoundaryConfigurationError("provider state destination overlaps another mount")
        if state_dest == PurePosixPath(str(repository)) or PurePosixPath(str(repository)) in state_dest.parents \
                or state_dest in PurePosixPath(str(repository)).parents:
            raise BoundaryConfigurationError("provider state destination overlaps the repository")
        _check_not_in_generated_system_view(state_dest, system_roots, context="provider state")
        destinations.append(state_dest)
    # The one credential placement: the single, already-granted
    # authentication path (a regular file), bound read-only at one plain file
    # name inside the provider-state area. Never copied, never writable, never
    # a second placement, never without the area it lies in.
    if credential_placement is not None:
        name = credential_placement_name(credential_placement)
        if resolved_provider_state is None:
            raise BoundaryConfigurationError("a credential placement requires a provider state area")
        if len(resolved_readable_host_paths) != 1:
            raise BoundaryConfigurationError(
                "a credential placement places exactly one provider authentication path; "
                f"{len(resolved_readable_host_paths)} configured (WFC_BOUNDARY_AUTHENTICATION_PATH)")
        if not resolved_readable_host_paths[0].is_file():
            raise BoundaryConfigurationError(
                "a credential placement places a regular file; the provider authentication path is not one: "
                f"{resolved_readable_host_paths[0]}")
        if os.path.lexists(resolved_provider_state / name):
            raise BoundaryConfigurationError(  # pragma: no cover -- the area is empty (checked above)
                f"the credential placement {name} already exists in the provider state area")
        credential_placement = name

    resolved_staging_root: Path | None = None
    if staging_root is not None:
        if Path(staging_root).is_symlink():
            raise BoundaryConfigurationError("staging root must not be a symlink")
        resolved_staging_root = _check_outside_source(staging_root, kind="staging root")
        if not resolved_staging_root.is_dir():
            raise BoundaryConfigurationError("staging root must be a directory")
        for other, kind in ((resolved_external_scratch, "external scratch root"),
                            (resolved_provider_channel, "provider channel directory"),
                            *((path, "provider authentication path") for path in resolved_readable_host_paths),
                            *((path, "provider executable path") for path in _provider_executable_involved),
                            (resolved_provider_state, "provider state area"),
                            *((path, "development resource") for path in resolved_resource_paths)):
            if other is not None:
                _check_no_overlap(resolved_staging_root, other, f"staging root overlaps the {kind}")

    # The restricted view (CX1). It narrows the view only and never touches a
    # write grant: a non-visible path may contain writable mounts and creation
    # grants (they stay visible at exactly their extent) but may not equal or
    # lie inside one (V-3 of the Context Sculpting design), and a visible
    # exception may not name a writable path either -- the boundary derives
    # write exceptions from the grants themselves. Every other destination
    # (a read-only or scratch mount, the channel, every host path) must be
    # disjoint from both, so nothing bound later re-exposes a removed path.
    resolved_non_visible: list[Path] = []
    resolved_visible_exceptions: list[Path] = []
    named: set[Path] = set()
    writable_sources = [mount.source for mount in checked
                        if mount.mode is MountMode.WRITABLE and mount.source is not None]
    writable_destinations = {PurePosixPath(str(source)) for source in writable_sources}
    other_destinations = [dest for dest in destinations if dest not in writable_destinations]
    if resolved_external_scratch is not None:
        other_destinations.append(EXTERNAL_SCRATCH_DESTINATION)
    for field, candidates, resolved in (
            ("non-visible path", non_visible, resolved_non_visible),
            ("visible exception", visible_exceptions, resolved_visible_exceptions)):
        for candidate in candidates:
            path = _view_path(repository, candidate, what=field)
            if path in named:
                raise BoundaryConfigurationError(f"restricted view names the same path twice: {path}")
            named.add(path)
            for source in writable_sources:
                if path == source or source in path.parents:
                    raise BoundaryConfigurationError(f"{field} is or lies inside a writable grant ({source}): {path}")
            for item in resolved_creatable:
                if path == item.target or item.target in path.parents:
                    raise BoundaryConfigurationError(
                        f"{field} is or lies inside a creation grant ({item.target}): {path}")
            if resolved_provider_channel is not None:
                _check_no_overlap(path, resolved_provider_channel,
                                   f"{field} overlaps the provider channel directory: {path}")
            dest = PurePosixPath(str(path))
            for other in other_destinations:
                if dest == other or dest in other.parents or other in dest.parents:
                    raise BoundaryConfigurationError(f"{field} overlaps another mount ({other}): {path}")
            _check_view_path_exists(repository, path, what=field)
            resolved.append(path)
    for path in resolved_visible_exceptions:
        if not any(root in path.parents for root in resolved_non_visible):
            raise BoundaryConfigurationError(f"visible exception does not lie inside a non-visible path: {path}")

    return ValidatedBoundary(
        repository, tuple(checked), executable, resolved_external_scratch,
        resolved_provider_channel, bool(provider_channel_writable),
        tuple(resolved_readable_host_paths), tmp_size_bytes, resolved_staging_root,
        tuple(sorted(resolved_creatable, key=lambda item: str(item.target))),
        tuple(sorted(resolved_provider_executable_paths, key=str)),
        resolved_provider_state, credential_placement,
        tuple(sorted(resolved_resource_paths, key=str)),
        tuple(sorted(resolved_non_visible, key=str)),
        tuple(sorted(resolved_visible_exceptions, key=str)),
    )


def _revalidated(boundary: ValidatedBoundary) -> ValidatedBoundary:
    """Revalidate at an execution step; callers cannot bypass validation by
    directly constructing the public dataclass. A creation grant whose
    nearest existing ancestor changed since validation (a parent directory
    appeared or vanished on the host) is refused rather than re-staged."""
    revalidated = validate(
        boundary.repository, boundary.mounts, binary=boundary.binary,
        external_scratch=boundary.external_scratch,
        provider_channel=boundary.provider_channel,
        provider_channel_writable=boundary.provider_channel_writable,
        readable_host_paths=boundary.readable_host_paths,
        tmp_size_bytes=boundary.tmp_size_bytes,
        staging_root=boundary.staging_root,
        creatable=tuple(item.target for item in boundary.creatable),
        provider_executable_paths=boundary.provider_executable_paths,
        provider_state=boundary.provider_state,
        credential_placement=boundary.credential_placement,
        readable_resource_paths=boundary.readable_resource_paths,
        non_visible=boundary.non_visible,
        visible_exceptions=boundary.visible_exceptions,
    )
    if revalidated.creatable != tuple(sorted(boundary.creatable, key=lambda item: str(item.target))):
        raise BoundaryConfigurationError(
            "the nearest existing directory of a creation grant changed while the boundary was prepared")
    return revalidated


def _staged_views(
    boundary: ValidatedBoundary,
) -> tuple[tuple[Path, tuple[Path, ...], tuple[CreatableFile, ...]], ...]:
    """(directory, its writable regular-file grants, the creation grants
    anchored there) per staged directory, shallowest directory first (so a
    deeper view is mounted on top of a shallower one)."""
    files: dict[Path, list[Path]] = {}
    created: dict[Path, list[CreatableFile]] = {}
    for mount in boundary.mounts:
        if mount.mode is MountMode.WRITABLE and mount.source is not None and mount.source.is_file():
            files.setdefault(mount.source.parent, []).append(mount.source)
    for item in boundary.creatable:
        created.setdefault(item.anchor, []).append(item)
    ordered = sorted(set(files) | set(created), key=lambda directory: (len(directory.parts), str(directory)))
    return tuple(
        (directory, tuple(sorted(files.get(directory, ()))),
         tuple(sorted(created.get(directory, ()), key=lambda item: str(item.target))))
        for directory in ordered
    )


def _staged_view_path(staging_root: Path, index: int) -> Path:
    return staging_root / f"view-{index}"


@dataclass(frozen=True)
class _ViewPlan:
    """The restricted view (CX1) as the view construction needs it.

    ``marks`` maps every path whose state is set explicitly to whether it is
    visible: each non-visible path to False; each visible exception, writable
    mount source and creation target to True (write grants are exact visible
    exceptions). Every other path takes the state of its nearest marked
    ancestor and is visible without one. ``shown_hidden`` are the
    non-visible directories the view still shows -- a non-visible path
    whose parent is visible (its name stays), and every non-visible
    directory on the way to something visible inside it. Each of them, and
    the parent of every non-visible file whose parent is visible, is a
    filtered directory; ``readonly`` are those that are not staged views,
    shallowest first (each becomes a ``--tmpfs``)."""

    repository: Path
    marks: Mapping[Path, bool]
    shown_hidden: frozenset[Path]
    readonly: tuple[Path, ...]

    def visible(self, path: Path) -> bool:
        for candidate in (path, *path.parents):
            state = self.marks.get(candidate)
            if state is not None:
                return state
            if candidate == self.repository:
                break
        return True

    def shown_entries(
        self, directory: Path, entries: Sequence[tuple[str, bool]], skip: frozenset[str],
    ) -> tuple[list[tuple[str, bool]], list[str]]:
        """(entries to bind from the real directory, names not shown) of a
        filtered directory or staged view. A visible entry is bound, unless
        it is a read-only filtered directory itself; a shown non-visible
        directory is not bound either. Either is provided by its own
        filtered directory or staged view, mounted later, whose mount point
        keeps its name. Every other non-visible entry is not shown at all.
        Without a restricted view every entry not in ``skip`` is bound, in
        the given order."""
        bound: list[tuple[str, bool]] = []
        omitted: list[str] = []
        for name, is_symlink in entries:
            if name in skip:
                continue
            path = directory / name
            if self.visible(path):
                if path not in self.readonly:
                    bound.append((name, is_symlink))
            elif not is_symlink and path in self.shown_hidden:
                continue
            else:
                omitted.append(name)
        return bound, omitted


def _view_plan(boundary: ValidatedBoundary) -> _ViewPlan:
    repository = boundary.repository
    if not boundary.non_visible:
        return _ViewPlan(repository, {}, frozenset(), ())
    marks: dict[Path, bool] = {path: False for path in boundary.non_visible}
    writable = [mount.source for mount in boundary.mounts
                if mount.mode is MountMode.WRITABLE and mount.source is not None]
    for path in (*boundary.visible_exceptions, *writable, *(item.target for item in boundary.creatable)):
        marks[path] = True
    plan = _ViewPlan(repository, marks, frozenset(), ())
    shown_hidden: set[Path] = set()
    filtered: set[Path] = set()
    for path in boundary.non_visible:
        if not plan.visible(path.parent):
            continue  # inside another non-visible path: no effect of its own
        if stat.S_ISDIR(os.lstat(path).st_mode):
            shown_hidden.add(path)
        else:
            filtered.add(path.parent)
    # Every non-visible directory on the way to something visible.
    ways = [*(path.parents for path in (*boundary.visible_exceptions, *writable)),
            *((item.anchor, *item.anchor.parents) for item in boundary.creatable)]
    for ancestors in ways:
        for ancestor in ancestors:
            if ancestor == repository:
                break
            if not plan.visible(ancestor):
                shown_hidden.add(ancestor)
    staged = {directory for directory, _, _ in _staged_views(boundary)}
    readonly = sorted((shown_hidden | filtered) - staged,
                      key=lambda directory: (len(directory.parts), str(directory)))
    return _ViewPlan(repository, marks, frozenset(shown_hidden), tuple(readonly))


def _directory_entries(directory: Path, what: str) -> list[tuple[str, bool]]:
    try:
        with os.scandir(directory) as entries:
            return sorted((entry.name, entry.is_symlink()) for entry in entries)
    except OSError as exc:
        raise BoundaryConfigurationError(f"cannot list the {what}: {directory}") from exc


def _root_skip(boundary: ValidatedBoundary, directory: Path) -> frozenset[str]:
    # .git is masked by build_argv(), never bound from the repository.
    return frozenset({'.git'}) if directory == boundary.repository else frozenset()


def provider_executable_targets(entries: Sequence[Path]) -> frozenset[Path]:
    """Every host path a provider-executable grant makes reachable, at its
    own path, inside a launch: each entry itself, every symlink hop it
    chains through, and the final, non-symlink target. Lets a caller check
    whether one specific resolved executable path is covered by the grant
    without re-implementing `_resolve_host_symlink_chain`. Raises exactly
    what `validate()` would raise for the same entries; it does not itself
    narrow or widen what `validate()` accepts."""
    reachable: set[Path] = set()
    for entry in entries:
        hops, final = _resolve_host_symlink_chain(entry)
        reachable.add(entry)
        reachable.update(hop for hop, _ in hops)
        reachable.add(final)
    return frozenset(reachable)


# Bounded read of a provider-executable entry's possible shebang line,
# matching the kernel's own binfmt_script limit in spirit (a fixed, small
# prefix, never the whole file and never more than one line).
_SHEBANG_HEADER_MAX_BYTES = 512

# npm's own fixed install-layout convention: a package directory is named
# either ``node_modules/<name>`` or, scoped, ``node_modules/@scope/<name>``.
_NODE_MODULES_SEGMENT = 'node_modules'


def _shebang_interpreter_token(path: Path) -> str | None:
    """The literal interpreter token of ``path``'s shebang line, read
    exactly as ``execve(2)`` itself would see it (a bounded prefix, first
    line only) -- ``None`` when ``path`` does not start with ``#!`` or
    cannot be read. For the ``env`` indirection form
    (``#!/usr/bin/env NAME``) returns ``NAME``, so the caller resolves it
    the same way ``env`` would."""
    try:
        with open(path, 'rb') as handle:
            header = handle.read(_SHEBANG_HEADER_MAX_BYTES)
    except OSError:
        return None
    if not header.startswith(b'#!'):
        return None
    line = header.split(b'\n', 1)[0][2:]
    tokens = line.split()
    if not tokens:
        return None
    first = tokens[0].decode('utf-8', 'surrogateescape')
    if os.path.basename(first) == 'env' and len(tokens) > 1:
        return tokens[1].decode('utf-8', 'surrogateescape')
    return first


def _resolve_shebang_interpreter(token: str) -> Path | None:
    """Resolve one shebang interpreter token to an absolute host path,
    exactly as the kernel (an absolute token) or ``env`` (a bare name,
    searched on the Coordinator's own ``PATH`` -- never the confined
    process's) would -- ``None`` when it cannot be resolved on this host."""
    if not token:
        return None
    if '/' in token:
        candidate = Path(token)
        return candidate if candidate.is_absolute() and candidate.exists() else None
    found = shutil.which(token)
    return Path(found) if found else None


def _npm_package_root(path: Path) -> Path | None:
    """The npm package directory enclosing ``path``, by npm's own fixed
    install-layout convention -- a single pattern match on ``path``'s own
    components, never a dependency walk: it can only ever name the one
    package ``path`` already lies inside, never anything that package
    itself requires. ``None`` when ``path`` does not lie inside a
    ``node_modules`` directory, or is itself the package root or above."""
    parts = path.parts
    for index, part in enumerate(parts):
        if part != _NODE_MODULES_SEGMENT:
            continue
        name_index = index + 1
        if name_index >= len(parts):
            continue
        if parts[name_index].startswith('@') and name_index + 1 < len(parts):
            name_index += 1
        if name_index >= len(parts) - 1:
            continue  # path IS the package root (or above it); nothing further to derive
        return Path(*parts[:name_index + 1])
    return None


def derive_required_provider_resources(entries: Sequence[Path]) -> tuple[Path, ...]:
    """Every additional host path the given provider-executable entries need
    beyond their own symlink chain, derived only from facts the final
    (non-symlink) target of each chain already fixes -- never a general
    dependency resolver, never HOME or a credential location:

    * its shebang interpreter (the accepted D9 residual WI-WFC-PROVIDER-
      BOUNDARY-003 recorded: a scripted launcher otherwise fails closed
      inside the sandbox because its interpreter is unreachable), resolved
      exactly as ``execve(2)``/``env`` would resolve it on this host;
    * when its path lies inside an ``npm`` ``node_modules`` directory, the
      enclosing package directory, by npm's own fixed layout convention --
      so a package's own sibling resources (its ``package.json``, bundled
      native binaries) are reachable, without following what that package
      itself ``require()``s.

    A candidate already reachable through the generated system view (the
    whole-``/usr``/``/bin``/``/sbin``/``/lib``/``/lib64`` binds
    `_system_view_args` always adds) is never returned: it needs no
    provider-executable grant, and `validate()` itself refuses naming one
    there as overlapping the generated system view.

    Every path returned is otherwise unvalidated; `validate()` applies
    every other guardrail of this category to it exactly as it does to an
    operator-named entry -- this function only names candidates, never
    authorizes them. Raises exactly what `_resolve_host_symlink_chain`
    raises for an entry that cannot itself be resolved."""
    system_roots = _system_roots()

    def _view_visible(path: Path) -> bool:
        # Compared by its own realpath, not the literal candidate: on a
        # merged-/usr host `/bin` (among the roots) is itself a symlink to
        # `/usr/bin`, which `_system_view_args` recreates as a symlink
        # rather than a second bind, so a literal `/bin/sh` candidate is
        # reachable precisely because its realpath already lies under the
        # `/usr` bind -- not because `/bin` is separately one of the roots.
        resolved = Path(os.path.realpath(path))
        return any(resolved == root or root in resolved.parents for root in system_roots)

    derived: set[Path] = set()
    for entry in entries:
        _, final = _resolve_host_symlink_chain(entry)
        if final.is_file():
            token = _shebang_interpreter_token(final)
            if token:
                interpreter = _resolve_shebang_interpreter(token)
                if interpreter is not None and not _view_visible(interpreter):
                    derived.add(interpreter)
        package_root = _npm_package_root(final)
        if package_root is not None and not _view_visible(package_root):
            derived.add(package_root)
    return tuple(sorted(derived))


def requires_staging(boundary: ValidatedBoundary) -> bool:
    """Whether any writable grant is a regular file or a creation grant (see
    the module docstring)."""
    return bool(_staged_views(boundary))


def _file_identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _copy_into_new_file(source: Path, target: Path) -> tuple[str, os.stat_result]:
    """Copy one regular, single-link file into a new file; returns the
    content digest and the source's stat as read through the open descriptor."""
    digest = hashlib.sha256()
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        info = os.fstat(source_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise BoundaryConfigurationError(f"writable file grant is not a single-link regular file: {source}")
        target_fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            while chunk := os.read(source_fd, 1 << 20):
                digest.update(chunk)
                view = memoryview(chunk)
                while view:
                    view = view[os.write(target_fd, view):]
            os.fchmod(target_fd, stat.S_IMODE(info.st_mode))
        finally:
            os.close(target_fd)
    finally:
        os.close(source_fd)
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=False)
    return digest.hexdigest(), info


def stage(boundary: ValidatedBoundary) -> Staging:
    """Populate ``boundary.staging_root`` (an existing, empty directory) with
    one staged directory per directory holding writable file grants or
    anchoring creation grants, each containing a copy of exactly those
    existing files (a creation grant's file and missing parents are absent
    until the confined process creates them). Call before ``build_argv()``;
    nothing in the repository is changed."""
    boundary = _revalidated(boundary)
    root = boundary.staging_root
    if root is None:
        raise BoundaryConfigurationError("writable file and creation grants require a staging root")
    with os.scandir(root) as entries:
        if any(True for _ in entries):
            raise BoundaryConfigurationError(f"staging root must be empty: {root}")
    views: list[tuple[Path, Path]] = []
    files: list[StagedFile] = []
    created: list[StagedCreation] = []
    omitted: list[tuple[Path, tuple[str, ...]]] = []
    view = _view_plan(boundary)
    for index, (directory, sources, creations) in enumerate(_staged_views(boundary)):
        target = _staged_view_path(root, index)
        target.mkdir(mode=0o700)
        directory_info = os.lstat(directory)
        if not stat.S_ISDIR(directory_info.st_mode):
            raise BoundaryConfigurationError(f"staged directory is not a directory: {directory}")
        os.chmod(target, stat.S_IMODE(directory_info.st_mode) | stat.S_IRWXU)
        for source in sources:
            staged = target / source.name
            digest, info = _copy_into_new_file(source, staged)
            if _file_identity(os.lstat(source)) != _file_identity(info):
                raise BoundaryConfigurationError(f"writable file grant changed while it was staged: {source}")
            files.append(StagedFile(source, staged, digest, _file_identity(info)))
        for item in creations:
            created.append(StagedCreation(
                boundary.repository, item.target, directory,
                (directory_info.st_dev, directory_info.st_ino), target,
            ))
        views.append((directory, target))
        if boundary.non_visible:
            _, names = view.shown_entries(
                directory, _directory_entries(directory, "directory of a writable file grant"),
                frozenset(source.name for source in sources) | _root_skip(boundary, directory))
            if names:
                omitted.append((directory, tuple(names)))
    return Staging(root, tuple(views), tuple(files), tuple(created), tuple(omitted))


def _staged_result_digest(staged: Path) -> tuple[str | None, str | None]:
    """(digest, refusal) of a staged file as the provider left it."""
    try:
        fd = os.open(staged, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None, "was removed inside the view"
    except OSError as error:
        if error.errno == errno.ELOOP:
            return None, "was replaced by a symlink inside the view"
        return None, f"cannot be read back ({error.strerror})"
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None, "was replaced by a non-regular file inside the view"
        if info.st_nlink != 1:
            return None, "has hardlink aliases inside the view"
        digest = hashlib.sha256()
        while chunk := os.read(fd, 1 << 20):
            digest.update(chunk)
        return digest.hexdigest(), None
    finally:
        os.close(fd)


def _copy_back(item: StagedFile) -> str | None:
    """Write the staged content into the unchanged repository file in place
    (same inode, mode and name); returns a refusal note or None."""
    try:
        current = os.lstat(item.source)
    except OSError:
        return "repository file disappeared during the invocation"
    if (not stat.S_ISREG(current.st_mode) or current.st_nlink != 1
            or _file_identity(current) != item.identity):
        return "repository file changed on the host during the invocation"
    try:
        source_fd = os.open(item.staged, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as error:
        return f"staged file cannot be read back ({error.strerror})"
    try:
        target_fd = os.open(item.source, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            while chunk := os.read(source_fd, 1 << 20):
                view = memoryview(chunk)
                while view:
                    view = view[os.write(target_fd, view):]
        finally:
            os.close(target_fd)
    except OSError as error:
        return f"repository file could not be written ({error.strerror})"
    finally:
        os.close(source_fd)
    return None


_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_staged_creation(item: StagedCreation) -> tuple[int | None, str | None]:
    """(descriptor, refusal) of a creation grant's file as the provider left
    it in the staged view; ``(None, None)`` when it was not created. Walks
    the staged parents without following symlinks."""
    parts = item.target.relative_to(item.anchor).parts
    directory_fd = os.open(item.view, _DIRECTORY_FLAGS)
    try:
        for name in parts[:-1]:
            try:
                next_fd = os.open(name, _DIRECTORY_FLAGS, dir_fd=directory_fd)
            except FileNotFoundError:
                return None, None
            except OSError as error:
                if error.errno in (errno.ELOOP, errno.ENOTDIR):
                    return None, f"staged parent {name!r} was created as a symlink or non-directory inside the view"
                return None, f"staged parent {name!r} cannot be read back ({error.strerror})"
            os.close(directory_fd)
            directory_fd = next_fd
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=directory_fd)
        except FileNotFoundError:
            return None, None
        except OSError as error:
            if error.errno == errno.ELOOP:
                return None, "was created as a symlink inside the view"
            return None, f"cannot be read back ({error.strerror})"
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            os.close(fd)
            if not stat.S_ISREG(info.st_mode):
                return None, ("was created as a non-regular file (for example a directory) inside the view; "
                              "an absent scope entry authorizes exactly one regular file")
            return None, "has hardlink aliases inside the view"
        return fd, None
    finally:
        os.close(directory_fd)


def _create_in_repository(item: StagedCreation, source_fd: int) -> str | None:
    """Create the missing parent directories and the authorized file in the
    repository, walking from the repository root without following symlinks,
    and copy the staged content into it. Never replaces an existing entry
    (``O_EXCL``); on any failure removes what it created itself (the file,
    then its own still-empty new directories). Returns a refusal note or
    None. The new file's mode is what an ordinary ``open()`` gives under the
    Coordinator's umask, executable only if the staged file was executable
    by its owner (the one mode bit Git records); every other staged mode bit
    (setuid, setgid, sticky, group/other) is dropped."""
    mode = 0o777 if os.fstat(source_fd).st_mode & stat.S_IXUSR else 0o666
    anchor_parts = item.anchor.relative_to(item.repository).parts
    parts = item.target.relative_to(item.anchor).parts
    opened: list[int] = []
    made: list[tuple[int, str]] = []

    def rollback() -> None:
        for parent_fd, name in reversed(made):
            try:
                os.rmdir(name, dir_fd=parent_fd)
            except OSError:
                pass

    try:
        try:
            opened.append(os.open(item.repository, _DIRECTORY_FLAGS))
            for name in anchor_parts:
                opened.append(os.open(name, _DIRECTORY_FLAGS, dir_fd=opened[-1]))
            current = os.fstat(opened[-1])
        except OSError:
            return "repository directory disappeared or was replaced during the invocation"
        if (current.st_dev, current.st_ino) != item.anchor_identity:
            return "repository directory changed on the host during the invocation"
        for name in parts[:-1]:
            try:
                os.mkdir(name, 0o777, dir_fd=opened[-1])
                made.append((opened[-1], name))
            except FileExistsError:
                pass
            except OSError as error:
                rollback()
                return f"parent directory {name!r} could not be created ({error.strerror})"
            try:
                opened.append(os.open(name, _DIRECTORY_FLAGS, dir_fd=opened[-1]))
            except OSError:
                rollback()
                return f"a non-directory appeared at parent {name!r} on the host during the invocation"
        try:
            target_fd = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                                mode, dir_fd=opened[-1])
        except FileExistsError:
            rollback()
            return "the repository path appeared on the host during the invocation and was not overwritten"
        except OSError as error:
            rollback()
            return f"repository file could not be created ({error.strerror})"
        try:
            while chunk := os.read(source_fd, 1 << 20):
                view = memoryview(chunk)
                while view:
                    view = view[os.write(target_fd, view):]
        except OSError as error:
            os.close(target_fd)
            try:
                os.unlink(parts[-1], dir_fd=opened[-1])
            except OSError:
                pass
            rollback()
            return f"repository file could not be written ({error.strerror})"
        os.close(target_fd)
        return None
    finally:
        for fd in opened:
            os.close(fd)


def _carry_back_creation(item: StagedCreation) -> str | None:
    source_fd, refusal = _open_staged_creation(item)
    if source_fd is None:
        return refusal
    try:
        return _create_in_repository(item, source_fd)
    finally:
        os.close(source_fd)


def _discarded(directory: Path, staged: Path, authorized: Sequence[tuple[str, ...]], *, top: bool,
               notes: list[str], absent: frozenset[str] = frozenset()) -> None:
    """Name every entry of a staged directory that is neither present in the
    real directory (``top`` only: bwrap's mount points for the real entries),
    nor an authorized created file, nor a staged parent of one. Looks into
    such staged parents without following symlinks. ``absent`` are real
    names the staged view did not show (a restricted view's non-visible
    entries): an entry created under one of them is named too."""
    try:
        real_names = set(os.listdir(directory)) - absent if top else set()
        staged_names = set(os.listdir(staged))
    except OSError as error:
        notes.append(f"execution boundary: cannot inspect staged view of {directory} ({error.strerror})")
        return
    for name in sorted(staged_names - real_names):
        below = [parts[1:] for parts in authorized if parts[0] == name]
        if not below:
            notes.append(
                "execution boundary: discarded an entry created inside the view that is not an "
                f"authorized file (not copied to the repository): {directory / name}"
            )
        elif all(below) and (staged / name).is_dir() and not (staged / name).is_symlink():
            _discarded(directory / name, staged / name, below, top=False, notes=notes)


def carry_back(staging: Staging) -> tuple[str, ...]:
    """After the confined process has exited: copy each authorized file's
    staged result back into the repository when it changed and is still a
    single-link regular file, and the repository file itself is unchanged
    since staging; create each creation grant's file (and its missing parent
    directories) when the staged result is a single-link regular file below
    real directories, its existing repository ancestor is unchanged and the
    repository path is still free. Never raises; returns bounded,
    human-readable notes on everything that was refused or discarded
    (untrusted operational diagnostics, never evidence)."""
    notes: list[str] = []
    discarded: list[str] = []
    # Before any creation, so a directory created below for an authorized
    # file is still recognised as created inside the view.
    omitted = dict(staging.omitted)
    for directory, staged in staging.views:
        authorized = [item.target.relative_to(directory).parts for item in staging.created if item.anchor == directory]
        _discarded(directory, staged, authorized, top=True, notes=discarded,
                   absent=frozenset(omitted.get(directory, ())))
    for item in staging.files:
        try:
            digest, refusal = _staged_result_digest(item.staged)
            if refusal is None and digest != item.sha256:
                refusal = _copy_back(item)
        except OSError as error:
            refusal = f"cannot be read back ({error.strerror})"
        if refusal is not None:
            notes.append(f"execution boundary: authorized file not carried back, staged copy {refusal}: {item.source}")
    for creation in staging.created:
        try:
            refusal = _carry_back_creation(creation)
        except OSError as error:
            refusal = f"cannot be read back ({error.strerror})"
        if refusal is not None:
            notes.append(
                f"execution boundary: authorized new file not created in the repository ({refusal}): "
                f"{creation.target}")
    notes.extend(discarded)
    if len(notes) > _MAX_STAGING_NOTES:
        notes = [*notes[:_MAX_STAGING_NOTES], f"execution boundary: {len(notes) - _MAX_STAGING_NOTES} more notes omitted"]
    return tuple(notes)


def discard_staging(root: Path) -> None:
    """Remove a staging root and everything in it, without following
    symlinks; never raises. Safe after exit: the view's mounts live only in
    the confined mount namespace, so the host directory holds nothing but
    the staged copies, bwrap's empty mount points and what the provider
    created there."""
    try:
        shutil.rmtree(root)
        return
    except FileNotFoundError:
        return
    except OSError:
        pass
    # The provider may have removed owner permissions on directories it
    # could write; restore them (never following symlinks) and retry once.
    try:
        os.chmod(root, stat.S_IRWXU)
        for dirpath, dirnames, _ in os.walk(root):
            for name in dirnames:
                path = os.path.join(dirpath, name)
                if not os.path.islink(path):
                    os.chmod(path, stat.S_IRWXU)
    except OSError:
        pass
    shutil.rmtree(root, ignore_errors=True)


def _system_view_args() -> list[str]:
    """The generated, read-only system view every invocation gets: devices,
    a fresh /proc in its own PID namespace, /usr and the /bin family, and the
    narrow /etc entries. Shared by build_argv() and probe_system_view()."""
    args = ['--dev', '/dev', '--proc', '/proc', '--unshare-pid', '--new-session',
            '--ro-bind', '/usr', '/usr']
    for path in ('/bin', '/sbin', '/lib', '/lib64'):
        if os.path.islink(path):
            args += ['--symlink', os.readlink(path), path]
        elif os.path.exists(path):
            args += ['--ro-bind', path, path]
    for path in GENERATED_ETC_READONLY:
        if os.path.exists(path):
            args += ['--ro-bind', path, path]
    return args


def system_view_args() -> list[str]:
    """The public variant of `_system_view_args`: the same generated system
    view, for a caller outside this module that builds its own confined view
    -- the Git read core's per-call Git view (`git_read.py`, S1 of
    FTR-WFC-GIT-READ-MCP-SIDECAR). It returns exactly the private helper's
    list, so `build_argv` and the probe, which keep calling the private
    helper, are unchanged."""
    return _system_view_args()


# Started inside the generated system view by the boundary preflight probe.
PROBE_COMMAND = '/bin/true'


def probe_system_view_argv(binary: str) -> list[str]:
    """The preflight probe: start ``PROBE_COMMAND`` in exactly the system view
    a real launch uses (bwrap creates the user namespace an unprivileged
    launch needs), so a host where the probe passes can at least construct
    that view."""
    return [binary, '--die-with-parent', *_system_view_args(), '--remount-ro', '/', '--', PROBE_COMMAND]


def probe_system_view(binary: str, *, timeout_seconds: float = 60.0) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(probe_system_view_argv(binary), capture_output=True, check=False, timeout=timeout_seconds)


def build_argv(boundary: ValidatedBoundary, command: Sequence[str], *, status_fd: int | None = None) -> list[str]:
    boundary = _revalidated(boundary)
    if not command or not command[0] or any(not isinstance(arg, str) for arg in command):
        raise BoundaryConfigurationError("command must contain a nonempty executable and string arguments")
    if status_fd is not None and (not isinstance(status_fd, int) or isinstance(status_fd, bool) or status_fd < 0):
        raise BoundaryConfigurationError("status_fd must be a non-negative integer file descriptor")
    staged_views = _staged_views(boundary)
    if staged_views and boundary.staging_root is None:
        raise BoundaryConfigurationError(
            "a writable file or creation grant requires a staging root (stage() before build_argv()); "
            "a file bind mount would refuse the provider's atomic replace, and a missing file cannot be bound"
        )
    args = ['--die-with-parent']
    if status_fd is not None:
        # bwrap writes JSON status documents to this fd from the outer,
        # trusted bwrap process itself; see execution_launcher.StartedSignal.
        args += ['--json-status-fd', str(status_fd)]
    args += _system_view_args()
    repository = str(boundary.repository)
    args += ['--ro-bind', repository, repository]
    # Staged views (see stage()): the directory of each writable file grant
    # is shown as its staging directory, writable, so a temporary sibling and
    # a rename onto the (unmounted) staged copy work. Every other entry of the
    # real directory is bound read-only on top -- a mount point, so it can be
    # neither written, removed nor renamed over -- and symlinks are recreated
    # as symlinks (resolved inside the view, as before), never followed on
    # the host. The real directory itself is never bound writable. A
    # creation grant adds nothing here: its file and missing parents do not
    # exist in the real directory, so the confined process can create them
    # only in the staged view, and only carry_back() puts the authorized file
    # into the repository.
    #
    # A restricted view (CX1) adds read-only filtered directories: each a
    # --tmpfs over the directory with its shown entries bound read-only on
    # top, closed by --remount-ro after the mounts loop. Staged views and
    # read-only filtered directories form one sequence, shallowest first, so
    # a deeper one is mounted on top of a shallower one; a staged view binds
    # only its shown entries (`_ViewPlan.shown_entries`). Without a restricted
    # view there is no filtered directory and every entry is shown.
    view = _view_plan(boundary)
    readonly_filtered = view.readonly
    layers: list[tuple[Path, int | None]] = sorted(
        [*((directory, index) for index, (directory, _, _) in enumerate(staged_views)),
         *((directory, None) for directory in readonly_filtered)],
        key=lambda layer: (len(layer[0].parts), str(layer[0])))
    for directory, index in layers:
        if index is None:
            args += ['--tmpfs', str(directory)]
            entries = _directory_entries(directory, "filtered directory")
            skip = _root_skip(boundary, directory)
        else:
            sources = staged_views[index][1]
            staged = _staged_view_path(boundary.staging_root, index)
            authorized = {source.name for source in sources}
            if not staged.is_dir() or staged.is_symlink() or not all(
                    (staged / name).is_file() and not (staged / name).is_symlink() for name in authorized):
                raise BoundaryConfigurationError(f"writable file or creation grants of {directory} are not staged")
            args += ['--bind', str(staged), str(directory)]
            entries = _directory_entries(directory, "directory of a writable file grant")
            skip = frozenset(authorized) | _root_skip(boundary, directory)
        for name, is_symlink in view.shown_entries(directory, entries, skip)[0]:
            path = str(directory / name)
            if is_symlink:
                args += ['--symlink', os.readlink(path), path]
            else:
                args += ['--ro-bind', path, path]
    # After the staged views, so a staged repository root is masked too.
    git_dest = f"{repository}/.git"
    if (boundary.repository / '.git').is_file():
        args += ['--ro-bind', GIT_FILE_MASK_SOURCE, git_dest]
    else:
        args += ['--tmpfs', git_dest, '--remount-ro', git_dest]
    for mount in boundary.mounts:
        if mount.mode is MountMode.SCRATCH:
            args += ['--size', str(boundary.tmp_size_bytes), '--tmpfs', str(mount.destination)]
        elif mount.mode is MountMode.WRITABLE and mount.source.is_file():
            continue  # shown through its staged view above
        else:
            args += ['--bind' if mount.mode is MountMode.WRITABLE else '--ro-bind', str(mount.source), str(mount.destination)]
    # After everything bound inside them (a writable directory grant inside
    # a non-visible directory included); --remount-ro is non-recursive.
    for directory in readonly_filtered:
        args += ['--remount-ro', str(directory)]
    if boundary.provider_channel is not None:
        channel = str(boundary.provider_channel)
        args += ['--bind' if boundary.provider_channel_writable else '--ro-bind', channel, channel]
    for path in boundary.readable_host_paths:
        args += ['--ro-bind', str(path), str(path)]
    # Development resources (S6): read-only at their own canonical path.
    for path in boundary.readable_resource_paths:
        args += ['--ro-bind', str(path), str(path)]
    # Provider-executable grant: each entry's own symlink chain (walked
    # fresh here, exactly as validate() already walked and checked it) is
    # recreated hop by hop with --symlink -- never followed on the host
    # beyond that walk -- and only the final, non-symlink file or directory
    # is actually bound, read-only, at its own real path.
    provider_executable_mounts: dict[str, tuple[str, str]] = {}
    for entry in boundary.provider_executable_paths:
        hops, final = _resolve_host_symlink_chain(entry)
        for hop_path, raw_target in hops:
            provider_executable_mounts[str(hop_path)] = ('--symlink', raw_target)
        provider_executable_mounts[str(final)] = ('--ro-bind', str(final))
    for dest in sorted(provider_executable_mounts):
        flag, source = provider_executable_mounts[dest]
        args += [flag, source, dest]
    # Appended after the mounts loop so this bind always lands strictly after
    # the private /tmp tmpfs mount, regardless of that mount's position above.
    if boundary.external_scratch is not None:
        args += ['--bind', str(boundary.external_scratch), str(EXTERNAL_SCRATCH_DESTINATION)]
    # The provider-state area, then the credential placement inside it (after
    # the area, so the read-only bind lands on top of it). bwrap creates the
    # placement's mount point as an empty file in the area; the credential's
    # content is never copied there, and the read-only bind cannot be
    # written, removed or renamed over inside the view.
    if boundary.provider_state is not None:
        args += ['--bind', str(boundary.provider_state), str(PROVIDER_STATE_DESTINATION)]
        if boundary.credential_placement is not None:
            [credential] = boundary.readable_host_paths
            args += ['--ro-bind', str(credential), str(PROVIDER_STATE_DESTINATION / boundary.credential_placement)]
    # Close the sandbox root and every directory bwrap materialised to carry
    # a bind destination; --remount-ro is documented non-recursive, so this
    # must not, and per measurement must not, disturb the writable grants,
    # the private /tmp or the external scratch bound above.
    args += ['--remount-ro', '/']
    args += ['--chdir', repository, '--', *command]
    return [boundary.binary, *args]


def run(
    boundary: ValidatedBoundary, command: Sequence[str], *, status_fd: int | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run only through bwrap, returning its status and unmodified output bytes.

    ``status_fd``, when given, is passed through to the spawned process (so
    bwrap itself, not a descendant, can write to it). When a writable grant
    is a regular file or a creation grant is present and the caller supplied
    no staging root, a private one
    is created, carried back after exit and removed (staging notes are not
    returned here; use stage()/carry_back() directly to observe them).
    """
    pass_fds = (status_fd,) if status_fd is not None else ()
    boundary = _revalidated(boundary)
    if boundary.staging_root is not None or not requires_staging(boundary):
        argv = build_argv(boundary, command, status_fd=status_fd)
        return subprocess.run(argv, capture_output=True, check=False, pass_fds=pass_fds)
    root = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX)).resolve()
    try:
        staged_boundary = _revalidated(replace(boundary, staging_root=root))
        staging = stage(staged_boundary)
        argv = build_argv(staged_boundary, command, status_fd=status_fd)
        result = subprocess.run(argv, capture_output=True, check=False, pass_fds=pass_fds)
        carry_back(staging)
        return result
    finally:
        discard_staging(root)
