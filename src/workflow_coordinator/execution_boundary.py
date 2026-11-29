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
See ``docs/operator_manual/ch07_diagnostics/02_failure_modes.adoc`` and
``docs/warm_storage/post-beta-planning/wfc_bdy_report.adoc``.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
import errno
import hashlib
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile
from typing import Sequence


class BoundaryConfigurationError(ValueError):
    """The requested boundary cannot be represented safely."""


class MountMode(Enum):
    READ_ONLY = "read-only"
    WRITABLE = "writable"
    SCRATCH = "scratch"
    EXTERNAL_SCRATCH = "external-scratch"


# Fixed, short destination for the one caller-designated external scratch
# bind; nested inside the private /tmp tmpfs so it never substitutes for it.
EXTERNAL_SCRATCH_DESTINATION = PurePosixPath('/tmp/s')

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
})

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
    # build_argv() whenever a writable mount is a regular file (see stage()).
    staging_root: Path | None = None


@dataclass(frozen=True)
class StagedFile:
    """One authorized repository file and its staged copy."""

    source: Path
    staged: Path
    sha256: str
    # (st_dev, st_ino, st_size, st_mtime_ns) of ``source`` when it was staged.
    identity: tuple[int, int, int, int]


@dataclass(frozen=True)
class Staging:
    """What ``stage()`` created; consumed by ``carry_back()``."""

    root: Path
    # (real repository directory, staged directory shown in its place)
    views: tuple[tuple[Path, Path], ...]
    files: tuple[StagedFile, ...]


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

    resolved_staging_root: Path | None = None
    if staging_root is not None:
        if Path(staging_root).is_symlink():
            raise BoundaryConfigurationError("staging root must not be a symlink")
        resolved_staging_root = _check_outside_source(staging_root, kind="staging root")
        if not resolved_staging_root.is_dir():
            raise BoundaryConfigurationError("staging root must be a directory")
        for other, kind in ((resolved_external_scratch, "external scratch root"),
                            (resolved_provider_channel, "provider channel directory"),
                            *((path, "provider authentication path") for path in resolved_readable_host_paths)):
            if other is not None:
                _check_no_overlap(resolved_staging_root, other, f"staging root overlaps the {kind}")

    return ValidatedBoundary(
        repository, tuple(checked), executable, resolved_external_scratch,
        resolved_provider_channel, bool(provider_channel_writable),
        tuple(resolved_readable_host_paths), tmp_size_bytes, resolved_staging_root,
    )


def _revalidated(boundary: ValidatedBoundary) -> ValidatedBoundary:
    """Revalidate at an execution step; callers cannot bypass validation by
    directly constructing the public dataclass."""
    return validate(
        boundary.repository, boundary.mounts, binary=boundary.binary,
        external_scratch=boundary.external_scratch,
        provider_channel=boundary.provider_channel,
        provider_channel_writable=boundary.provider_channel_writable,
        readable_host_paths=boundary.readable_host_paths,
        tmp_size_bytes=boundary.tmp_size_bytes,
        staging_root=boundary.staging_root,
    )


def _staged_views(boundary: ValidatedBoundary) -> tuple[tuple[Path, tuple[Path, ...]], ...]:
    """Writable regular-file grants grouped by their directory, shallowest
    directory first (so a deeper view is mounted on top of a shallower one)."""
    groups: dict[Path, list[Path]] = {}
    for mount in boundary.mounts:
        if mount.mode is MountMode.WRITABLE and mount.source is not None and mount.source.is_file():
            groups.setdefault(mount.source.parent, []).append(mount.source)
    ordered = sorted(groups, key=lambda directory: (len(directory.parts), str(directory)))
    return tuple((directory, tuple(sorted(groups[directory]))) for directory in ordered)


def _staged_view_path(staging_root: Path, index: int) -> Path:
    return staging_root / f"view-{index}"


def requires_staging(boundary: ValidatedBoundary) -> bool:
    """Whether any writable grant is a regular file (see the module docstring)."""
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
    one staged directory per directory holding writable file grants, each
    containing a copy of exactly those files. Call before ``build_argv()``;
    nothing in the repository is changed."""
    boundary = _revalidated(boundary)
    root = boundary.staging_root
    if root is None:
        raise BoundaryConfigurationError("writable file grants require a staging root")
    with os.scandir(root) as entries:
        if any(True for _ in entries):
            raise BoundaryConfigurationError(f"staging root must be empty: {root}")
    views: list[tuple[Path, Path]] = []
    files: list[StagedFile] = []
    for index, (directory, sources) in enumerate(_staged_views(boundary)):
        target = _staged_view_path(root, index)
        target.mkdir(mode=0o700)
        os.chmod(target, stat.S_IMODE(directory.stat().st_mode) | stat.S_IRWXU)
        for source in sources:
            staged = target / source.name
            digest, info = _copy_into_new_file(source, staged)
            if _file_identity(os.lstat(source)) != _file_identity(info):
                raise BoundaryConfigurationError(f"writable file grant changed while it was staged: {source}")
            files.append(StagedFile(source, staged, digest, _file_identity(info)))
        views.append((directory, target))
    return Staging(root, tuple(views), tuple(files))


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


def carry_back(staging: Staging) -> tuple[str, ...]:
    """After the confined process has exited: copy each authorized file's
    staged result back into the repository when it changed and is still a
    single-link regular file, and the repository file itself is unchanged
    since staging. Never raises; returns bounded, human-readable notes on
    everything that was refused or discarded (untrusted operational
    diagnostics, never evidence)."""
    notes: list[str] = []
    for item in staging.files:
        try:
            digest, refusal = _staged_result_digest(item.staged)
            if refusal is None and digest != item.sha256:
                refusal = _copy_back(item)
        except OSError as error:
            refusal = f"cannot be read back ({error.strerror})"
        if refusal is not None:
            notes.append(f"execution boundary: authorized file not carried back, staged copy {refusal}: {item.source}")
    for directory, staged in staging.views:
        try:
            real_names = set(os.listdir(directory))
            staged_names = set(os.listdir(staged))
        except OSError as error:
            notes.append(f"execution boundary: cannot inspect staged view of {directory} ({error.strerror})")
            continue
        for name in sorted(staged_names - real_names):
            notes.append(
                "execution boundary: discarded an entry created inside the view that is not an "
                f"authorized file (not copied to the repository): {directory / name}"
            )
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
            "a writable file grant requires a staging root (stage() before build_argv()); "
            "a file bind mount would refuse the provider's atomic replace"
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
    # the host. The real directory itself is never bound writable.
    for index, (directory, sources) in enumerate(staged_views):
        staged = _staged_view_path(boundary.staging_root, index)
        authorized = {source.name for source in sources}
        if not all((staged / name).is_file() and not (staged / name).is_symlink() for name in authorized):
            raise BoundaryConfigurationError(f"writable file grants of {directory} are not staged")
        args += ['--bind', str(staged), str(directory)]
        try:
            with os.scandir(directory) as entries:
                siblings = sorted((entry.name, entry.is_symlink()) for entry in entries)
        except OSError as exc:
            raise BoundaryConfigurationError(f"cannot list the directory of a writable file grant: {directory}") from exc
        for name, is_symlink in siblings:
            if name in authorized or (directory == boundary.repository and name == '.git'):
                continue  # .git is masked below, never bound from the repository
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
    if boundary.provider_channel is not None:
        channel = str(boundary.provider_channel)
        args += ['--bind' if boundary.provider_channel_writable else '--ro-bind', channel, channel]
    for path in boundary.readable_host_paths:
        args += ['--ro-bind', str(path), str(path)]
    # Appended after the mounts loop so this bind always lands strictly after
    # the private /tmp tmpfs mount, regardless of that mount's position above.
    if boundary.external_scratch is not None:
        args += ['--bind', str(boundary.external_scratch), str(EXTERNAL_SCRATCH_DESTINATION)]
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
    is a regular file and the caller supplied no staging root, a private one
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
