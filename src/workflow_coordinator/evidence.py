"""Policy-bound preparation and execution of A2 evidence commands."""

from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import json
import os
import signal
import stat
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Mapping, Protocol, Sequence

from . import evidence_supervisor
from .model import (
    COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS,
    EvidenceCommand,
    Observation,
    StatFingerprint,
    UntrustedDiagnosticCapture,
)


UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES = 16_384


ENVIRONMENT_POLICY = "coordinator-inherited-environment-v1"
CWD_POLICY = "canonical-repository-root-v1"


class EvidencePreparationError(ValueError):
    """A selected policy command could not be prepared during admission."""


class ExecutableResolutionError(OSError):
    """An authored executable cannot resolve to an executable regular file."""


@dataclass(frozen=True)
class EnvironmentSnapshot:
    values: Mapping[str, str]
    path_source: str
    path_digest: str


@dataclass(frozen=True)
class ExecutableResolution:
    invocation_path: str
    canonical_path: str
    stat_fingerprint: StatFingerprint


@dataclass(frozen=True)
class PreparedEvidenceCommand:
    command_name: str
    authored_argv: tuple[str, ...]
    argv_digest: str
    timeout_seconds: int
    repository: Path
    environment: EnvironmentSnapshot
    admission_resolution: ExecutableResolution


class EvidenceRunner(Protocol):
    """Execution-only seam; command authority was already admitted and prepared."""

    def observe(self, command: PreparedEvidenceCommand) -> Observation: ...


class FailClosedEvidenceRunner:
    """Default execution seam that grants no authority and executes nothing."""

    def observe(self, command: PreparedEvidenceCommand) -> Observation:
        raise RuntimeError("evidence runner was not explicitly supplied")


FAIL_CLOSED_EVIDENCE_RUNNER = FailClosedEvidenceRunner()


def authored_argv_digest(argv: Sequence[str]) -> str:
    encoded = json.dumps(
        list(argv), ensure_ascii=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def snapshot_environment(environ: Mapping[str, str] | None = None) -> EnvironmentSnapshot:
    values = dict(os.environ if environ is None else environ)
    if "PATH" in values:
        path_source = "inherited"
    else:
        values["PATH"] = os.defpath
        path_source = "os.defpath"
    path_digest = hashlib.sha256(
        values["PATH"].encode("utf-8", errors="surrogateescape")
    ).hexdigest()
    return EnvironmentSnapshot(MappingProxyType(values), path_source, path_digest)


def _fingerprint(path: str) -> StatFingerprint:
    facts = os.stat(path)
    if not stat.S_ISREG(facts.st_mode) or not os.access(path, os.X_OK):
        raise ExecutableResolutionError("selected executable is not an executable regular file")
    return StatFingerprint(
        st_dev=facts.st_dev,
        st_ino=facts.st_ino,
        st_mode=facts.st_mode,
        st_size=facts.st_size,
        st_mtime_ns=facts.st_mtime_ns,
    )


DISCOVERABLE_SIBLING_PROBE_LIMIT = 5


def _discoverable_path_siblings(
    authored_argv0: str,
    repository: Path,
    environment: EnvironmentSnapshot,
    *,
    limit: int = DISCOVERABLE_SIBLING_PROBE_LIMIT,
) -> tuple[str, ...]:
    """Bounded, read-only PATH probe for executable sibling names (e.g. ``python3``
    for ``python``). Informational only: never selects or substitutes a resolution.
    """

    if os.path.isabs(authored_argv0) or "/" in authored_argv0:
        return ()
    root = repository.resolve()
    siblings: list[str] = []
    seen: set[str] = set()
    for entry in environment.values["PATH"].split(os.pathsep):
        base = entry if os.path.isabs(entry) else os.path.join(root, entry)
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for name in names:
            if name == authored_argv0 or not name.startswith(authored_argv0) or name in seen:
                continue
            try:
                _fingerprint(os.path.join(base, name))
            except OSError:
                continue
            seen.add(name)
            siblings.append(name)
            if len(siblings) >= limit:
                return tuple(siblings)
    return tuple(siblings)


def resolve_executable(
    authored_argv0: str,
    repository: Path,
    environment: EnvironmentSnapshot,
) -> ExecutableResolution:
    """Resolve one POSIX executable with repository-root relative PATH semantics."""

    root = repository.resolve()
    candidates: list[str]
    if os.path.isabs(authored_argv0):
        candidates = [os.path.abspath(authored_argv0)]
    elif "/" in authored_argv0:
        candidates = [os.path.abspath(os.path.join(root, authored_argv0))]
    else:
        candidates = []
        # ``str.split`` deliberately maps PATH="" to one empty entry.
        for entry in environment.values["PATH"].split(os.pathsep):
            base = entry if os.path.isabs(entry) else os.path.join(root, entry)
            candidates.append(os.path.abspath(os.path.join(base, authored_argv0)))
    for candidate in candidates:
        try:
            fingerprint = _fingerprint(candidate)
        except (FileNotFoundError, NotADirectoryError, PermissionError, ExecutableResolutionError):
            continue
        return ExecutableResolution(
            invocation_path=candidate,
            canonical_path=os.path.realpath(candidate),
            stat_fingerprint=fingerprint,
        )
    siblings = _discoverable_path_siblings(authored_argv0, repository, environment)
    siblings_note = (
        f"discoverable PATH siblings (informational only, not selected): {', '.join(siblings)}"
        if siblings
        else "no discoverable PATH siblings"
    )
    raise ExecutableResolutionError(
        f"executable does not resolve to an executable regular file: {authored_argv0}"
        f"; {siblings_note}"
        "; supply a conforming environment by prepending its prepared bin/ directory to PATH"
    )


def prepare_evidence_commands(
    selected_names: Sequence[str],
    definitions: Mapping[str, EvidenceCommand],
    repository: Path,
    *,
    environ: Mapping[str, str] | None = None,
    environment: EnvironmentSnapshot | None = None,
) -> tuple[PreparedEvidenceCommand, ...]:
    """Snapshot the environment once and admission-resolve selected definitions."""

    if environ is not None and environment is not None:
        raise ValueError("supply either environ or a prepared environment snapshot")
    active_environment = environment or snapshot_environment(environ)
    prepared: list[PreparedEvidenceCommand] = []
    for name in selected_names:
        definition = definitions[name]
        if (
            isinstance(definition.timeout_seconds, bool)
            or not isinstance(definition.timeout_seconds, int)
            or not 1
            <= definition.timeout_seconds
            <= COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS
        ):
            raise EvidencePreparationError(
                f"evidence command {name}: timeout_seconds must be a non-boolean "
                f"integer in 1..{COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS}"
            )
        try:
            resolution = resolve_executable(definition.argv[0], repository, active_environment)
        except ExecutableResolutionError as error:
            raise EvidencePreparationError(f"evidence command {name}: {error}") from error
        prepared.append(
            PreparedEvidenceCommand(
                command_name=name,
                authored_argv=definition.argv,
                argv_digest=authored_argv_digest(definition.argv),
                timeout_seconds=definition.timeout_seconds,
                repository=repository.resolve(),
                environment=active_environment,
                admission_resolution=resolution,
            )
        )
    return tuple(prepared)


class EvidenceEnvironmentReferenceError(RuntimeError):
    """An evidence environment names an agent work area (I-6, I-9)."""


def refuse_work_area_references(
    environments: Sequence[Mapping[str, str]], work_area: Path,
) -> None:
    """Fail closed when any evidence environment value names ``work_area``.

    Gate integrity (FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION, I-6): the
    environment trusted evidence inherits must never point into an
    agent-writable area. A value naming the area's path or its unique name
    -- which also catches another spelling, such as a symlink to it --
    anywhere in the value is a reference; deliberately broad, since the name
    carries the invocation's own token."""
    needles = (str(work_area), work_area.name)
    for environment in environments:
        for name, value in environment.items():
            if any(needle in value for needle in needles):
                raise EvidenceEnvironmentReferenceError(
                    f"the evidence environment variable {name} references the agent work area "
                    f"{work_area.name}; trusted evidence must never inherit an agent-writable area"
                )


def _stream_facts(value: bytes) -> tuple[int, str, bool]:
    return len(value), hashlib.sha256(value).hexdigest(), bool(value)


def _diagnostic_tail(value: bytes) -> tuple[str, bool]:
    """Base64 the last ``UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES`` of ``value``."""

    truncated = len(value) > UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES
    tail = value[-UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES:]
    return base64.b64encode(tail).decode("ascii"), truncated


def _untrusted_diagnostic_capture(stdout: bytes, stderr: bytes) -> UntrustedDiagnosticCapture:
    stdout_tail_base64, stdout_tail_truncated = _diagnostic_tail(stdout)
    stderr_tail_base64, stderr_tail_truncated = _diagnostic_tail(stderr)
    return UntrustedDiagnosticCapture(
        stdout_tail_base64=stdout_tail_base64,
        stdout_tail_truncated=stdout_tail_truncated,
        stderr_tail_base64=stderr_tail_base64,
        stderr_tail_truncated=stderr_tail_truncated,
    )


def _observation(
    command: PreparedEvidenceCommand,
    *,
    status: str,
    executed_argv: tuple[str, ...],
    summary: str,
    resolution: ExecutableResolution | None,
    exit_code: int | None = None,
    signal: int | None = None,
    error_class: str | None = None,
    stdout: bytes | None = None,
    stderr: bytes | None = None,
    timing: _ProcessTiming | None = None,
) -> Observation:
    stdout_facts = (None, None, None) if stdout is None else _stream_facts(stdout)
    stderr_facts = (None, None, None) if stderr is None else _stream_facts(stderr)
    # Whenever real bytes were actually captured for a non-pass outcome --
    # whatever the status: a clean fail, a timeout or a signal that still
    # left a drainable pipe, or a communication failure drained after the
    # fact -- attach the bounded untrusted tail. Never for "pass", and never
    # fabricated when no stream was ever captured (stdout and stderr both
    # None, e.g. a resolution or spawn error).
    untrusted_diagnostic = (
        _untrusted_diagnostic_capture(stdout or b"", stderr or b"")
        if status != "pass" and (stdout is not None or stderr is not None)
        else None
    )
    return Observation(
        provider=command.command_name,
        status=status,
        command_name=command.command_name,
        command=executed_argv,
        summary=summary,
        artifact_ref=None,
        argv_digest=command.argv_digest,
        authored_argv0=command.authored_argv[0],
        timeout_seconds=command.timeout_seconds,
        cwd_policy=CWD_POLICY,
        invocation_path=None if resolution is None else resolution.invocation_path,
        canonical_path=None if resolution is None else resolution.canonical_path,
        stat_fingerprint=None if resolution is None else resolution.stat_fingerprint,
        environment_policy=ENVIRONMENT_POLICY,
        path_source=command.environment.path_source,
        path_digest=command.environment.path_digest,
        exit_code=exit_code,
        signal=signal,
        error_class=error_class,
        stdout_byte_count=stdout_facts[0],
        stdout_sha256=stdout_facts[1],
        stdout_body_omitted=stdout_facts[2],
        stderr_byte_count=stderr_facts[0],
        stderr_sha256=stderr_facts[1],
        stderr_body_omitted=stderr_facts[2],
        untrusted_diagnostic=untrusted_diagnostic,
        started_at=None if timing is None else timing.started_at,
        duration_seconds=None if timing is None else timing.elapsed_seconds(),
    )


class _ProcessTiming:
    """Wall-clock timing of one spawned evidence process (informational).

    The start is the UTC wall clock, the duration a monotonic difference, so
    a wall-clock step during the command cannot make it negative. Taken
    immediately before the spawn; read when the Observation is built, i.e.
    after the process has ended (and, on a non-clean end, been drained).
    """

    def __init__(self) -> None:
        self.started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        self._began = time.monotonic()

    def elapsed_seconds(self) -> float:
        return round(max(0.0, time.monotonic() - self._began), 6)


def _terminate_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGTERM)


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def _terminate_and_drain(process: subprocess.Popen[bytes]) -> tuple[bytes | None, bytes | None]:
    """End the whole process group (checkpoint P1: own session, own group;
    a timeout or a communication failure signals the whole group) and drain
    whatever stdout/stderr bytes are actually available -- never claiming
    the group is empty afterward, only that it was signaled.

    ``SIGTERM`` first, ``SIGKILL`` after a bounded grace period, exactly the
    escalation ``claude_adapter.py``/``codex_adapter.py`` already use for
    their own single-process case. ``Popen.communicate`` is used, not a bare
    ``wait``, so a descendant holding a pipe open does not deadlock this
    call and so output read before the first ``communicate`` call timed out
    is not lost.

    Both drain attempts are themselves bounded: a descendant that left the
    group for its own session (the signal table's own named blind spot --
    ``persistence-checkpoint.adoc``, "Process liveness and descendant
    proof") still holds the inherited stdout/stderr pipe write ends open
    even after ``SIGKILL`` of the group, so an unbounded ``communicate()``
    would wait for an EOF that never comes. If the second attempt also times
    out, this falls back to the pre-containment sequence -- a bounded
    ``wait`` for the leader itself (already signaled, so this does not wait
    on the pipe) followed by closing the pipes directly rather than reading
    them -- keeping whatever partial bytes either ``communicate()`` call
    already captured via ``TimeoutExpired.stdout``/``.stderr``.
    """

    _terminate_group(process.pid)
    stdout: bytes | None = None
    stderr: bytes | None = None
    try:
        return process.communicate(timeout=evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS)
    except subprocess.TimeoutExpired as expired:
        stdout, stderr = expired.stdout, expired.stderr
    except Exception:
        pass
    _kill_group(process.pid)
    try:
        return process.communicate(timeout=evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS)
    except subprocess.TimeoutExpired as expired:
        if expired.stdout is not None:
            stdout = expired.stdout
        if expired.stderr is not None:
            stderr = expired.stderr
    except Exception:
        pass
    with contextlib.suppress(Exception):
        process.wait(timeout=evidence_supervisor.GROUP_TERMINATION_GRACE_SECONDS)
    with contextlib.suppress(Exception):
        if process.stdout is not None:
            process.stdout.close()
    with contextlib.suppress(Exception):
        if process.stderr is not None:
            process.stderr.close()
    return stdout, stderr


# --------------------------------------------------------------------------
# Checkpoint K5/P3: the evidence liveness lock.
#
# One file per Run beside ``run.json``. The engine holds an exclusive
# ``flock`` on it for as long as it is running that Run's evidence, and
# passes the *descriptor* to every evidence command it spawns. A POSIX
# ``flock`` belongs to the open file description, which a child inherits, so
# the lock stays held while any process that kept that descriptor is alive --
# including an orphan whose engine has already died. Recovery therefore has
# one positive liveness signal that needs no durable process identity (and
# so cannot be blind to a command that was spawned but not yet recorded):
# if the lock can be taken, no process holding an inherited descriptor
# lives; if it cannot, one may.
#
# The residue K5 names is real and is not closed here: a descendant that
# both leaves the process group *and* closes the inherited descriptor is
# invisible to this signal, as it is to the group signal. It is stated in
# ``wfc resume --preview`` and in the R-3 dossier rather than papered over,
# and it is bounded by K6's repeatability contract and by the unchanged
# HEAD/worktree cleanliness checks.
#
# Nothing about the baseline probe or any other existing caller changes: the
# module-level ``PRODUCTION_EVIDENCE_RUNNER`` carries no descriptor and
# therefore spawns exactly the argv, environment and descriptor set it
# always did.
# --------------------------------------------------------------------------

EVIDENCE_LIVENESS_FILENAME = "evidence-liveness.lock"

#: Owner-only, like the Run snapshot beside it. The file has no content and
#: is never read, archived or published; only its lock state is a fact.
EVIDENCE_LIVENESS_CREATE_MODE = 0o600


def evidence_liveness_path(run_root: Path) -> Path:
    return run_root / EVIDENCE_LIVENESS_FILENAME


class EvidenceLivenessLock:
    """An acquired evidence liveness lock, and the descriptor to pass on."""

    def __init__(self, descriptor: int, path: Path):
        self.descriptor = descriptor
        self.path = path

    def release(self) -> None:
        """Close this engine's own descriptor, and *only* that.

        Deliberately not an explicit ``LOCK_UN``: the lock belongs to the
        open file description, which every inherited copy shares, so
        unlocking here would release it on behalf of a still-living evidence
        descendant too -- turning the signal into a guarantee it cannot
        make. Closing releases the lock exactly when the last descriptor
        referring to that description is gone, which is the fact a recovery
        needs. (It is the same property that makes handing evidence the
        *ownership* lock unsafe, which this product does not do.)
        """

        with contextlib.suppress(OSError):
            os.close(self.descriptor)


def acquire_evidence_liveness_lock(path: Path) -> EvidenceLivenessLock | None:
    """Take the lock without blocking, or report that something holds it.

    ``None`` means exactly one thing: a process holding an inherited
    descriptor of this file may still be alive. It never means "the lock
    does not exist" -- the file is created on demand -- and it is never
    upgraded to a blocking wait, because a caller's only safe reading of
    "someone may be alive" is to refuse rather than to wait for an unbounded
    period on a process it cannot name.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(
            path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, EVIDENCE_LIVENESS_CREATE_MODE
        )
    except OSError:
        return None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        with contextlib.suppress(OSError):
            os.close(descriptor)
        return None
    return EvidenceLivenessLock(descriptor, path)


def evidence_processes_provably_absent(path: Path) -> bool:
    """Probe the liveness signal without creating or changing anything.

    ``True`` is the proof P3 wants ("nothing that kept the descriptor is
    alive"); ``False`` is the conservative answer for both "something holds
    it" and "the signal could not be evaluated at all", which K5's own rule
    counts as alive.

    Deliberately does *not* create the file, unlike
    ``acquire_evidence_liveness_lock``: ``wfc resume --preview`` calls this
    and must leave the filesystem exactly as it found it. An absent file is
    an honest ``True`` -- no descriptor of it was ever handed to any
    command, so no command can be holding one -- and a file that appears
    between the two steps below yields the same answer.
    """

    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        # This descriptor is a *fresh* open file description that nothing
        # inherited, so closing it below releases only this probe's own
        # lock; no explicit unlock is needed, and none is performed (see
        # ``EvidenceLivenessLock.release``).
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    else:
        return True
    finally:
        with contextlib.suppress(OSError):
            os.close(descriptor)


class ProductionEvidenceRunner:
    """Execute an already-authorized prepared command without name authority.

    ``liveness_descriptor``, when given, is passed to every spawned command
    so the engine's evidence liveness lock (above) is held for as long as any
    descendant keeps it. It grants nothing: the descriptor refers to an empty
    Coordinator-owned file in the Run root, never to the ownership lock,
    which is deliberately never handed to evidence (an advisory lock belongs
    to the open file description, so any holder could release it for the
    engine too).
    """

    def __init__(self, *, liveness_descriptor: int | None = None):
        self.liveness_descriptor = liveness_descriptor

    def with_liveness_descriptor(self, descriptor: int | None) -> "ProductionEvidenceRunner":
        """A runner identical to this one but passing ``descriptor`` on.

        Returns a new instance rather than mutating this one: the module
        level ``PRODUCTION_EVIDENCE_RUNNER`` is shared by the baseline probe
        and every engine, and one Hop's liveness descriptor must never
        become another's.
        """

        return ProductionEvidenceRunner(liveness_descriptor=descriptor)

    def observe(self, command: PreparedEvidenceCommand) -> Observation:
        try:
            resolution = resolve_executable(
                command.authored_argv[0], command.repository, command.environment
            )
        except (OSError, ValueError) as error:
            return _observation(
                command,
                status="error",
                executed_argv=(),
                summary=f"resolution_error:{type(error).__name__}",
                resolution=None,
                error_class=f"resolution:{type(error).__name__}",
            )
        executed = (resolution.invocation_path, *command.authored_argv[1:])
        process: subprocess.Popen[bytes] | None = None
        # Optional timing facts; only an Observation of an actually spawned
        # process carries them (a spawn error below records none).
        timing = _ProcessTiming()
        try:
            process = subprocess.Popen(
                executed,
                shell=False,
                cwd=command.repository,
                stdin=subprocess.DEVNULL,
                env=command.environment.values,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                # Checkpoint P1: each evidence command leads its own session
                # and process group, so it is contained and killable as a
                # whole, and so it no longer shares the engine's own
                # foreground group (e.g. a terminal SIGINT). Alone, this
                # makes an engine SIGKILL *worse* (nothing left in the
                # engine's own group to receive a signal); P2 closes that
                # gap below.
                start_new_session=True,
                # Checkpoint K5/P3: the inherited liveness descriptor, when
                # this runner was given one. ``pass_fds`` implies
                # ``close_fds=True``, which is already the default, so a
                # runner without one spawns the identical descriptor set it
                # always did.
                pass_fds=(
                    () if self.liveness_descriptor is None
                    else (self.liveness_descriptor,)
                ),
            )
        except (OSError, ValueError) as error:
            return _observation(
                command,
                status="error",
                executed_argv=executed,
                summary=f"spawn_error:{type(error).__name__}",
                resolution=resolution,
                error_class=f"spawn:{type(error).__name__}",
            )
        supervisor: evidence_supervisor.GroupSupervisor | None = None
        try:
            # Checkpoint P2: a small, independent watcher that ends this
            # whole group if this engine process itself dies before reaching
            # `finally` below -- including by `SIGKILL`, which runs no
            # Python code at all. `start` is inside this `try`, with
            # `supervisor` already bound to `None` above it, so an interrupt
            # landing anywhere during setup -- not only afterward -- still
            # reaches `finally` with the group still alive and ends it there;
            # the arming window this closes is the one between spawning the
            # evidence process and the watcher actually confirming it is
            # armed, not the watcher's own existence after that point.
            #
            # `start` itself confirms the watcher is armed, not merely that
            # `Popen` did not raise, so a watcher that failed to start or
            # never got that far (resource exhaustion, an immediate crash)
            # is indistinguishable here from one that was never attempted:
            # this command must not run believing it is covered by checkpoint
            # P2 when it is not, so a missing supervisor fails the command
            # closed instead of degrading to unprotected P1-only execution.
            supervisor = evidence_supervisor.start(process.pid)
            if supervisor is None:
                stdout, stderr = _terminate_and_drain(process)
                return _observation(
                    command,
                    status="error",
                    executed_argv=executed,
                    summary="supervisor setup failed",
                    resolution=resolution,
                    error_class="supervisor_setup_failed",
                    stdout=stdout,
                    stderr=stderr,
                    timing=timing,
                )
            try:
                stdout, stderr = process.communicate(timeout=command.timeout_seconds)
            except subprocess.TimeoutExpired:
                stdout, stderr = _terminate_and_drain(process)
                return _observation(
                    command,
                    status="error",
                    executed_argv=executed,
                    summary=f"timeout after {command.timeout_seconds}s",
                    resolution=resolution,
                    error_class="timeout",
                    stdout=stdout,
                    stderr=stderr,
                    timing=timing,
                )
            except Exception as error:
                stdout, stderr = _terminate_and_drain(process)
                return _observation(
                    command,
                    status="error",
                    executed_argv=executed,
                    summary=f"communication_error:{type(error).__name__}",
                    resolution=resolution,
                    error_class=f"communication:{type(error).__name__}",
                    stdout=stdout,
                    stderr=stderr,
                    timing=timing,
                )
            returncode = process.returncode
            if returncode < 0:
                return _observation(
                    command,
                    status="error",
                    executed_argv=executed,
                    summary=f"terminated by signal {-returncode}",
                    resolution=resolution,
                    signal=-returncode,
                    error_class="signal",
                    stdout=stdout,
                    stderr=stderr,
                    timing=timing,
                )
            status = "pass" if returncode == 0 else "fail"
            return _observation(
                command,
                status=status,
                executed_argv=executed,
                summary=f"exit {returncode}",
                resolution=resolution,
                exit_code=returncode,
                stdout=stdout,
                stderr=stderr,
                timing=timing,
            )
        finally:
            # Checkpoint P2 also covers an engine death by ``SIGINT``: unlike
            # ``SIGKILL``/``SIGTERM``, ``SIGINT``'s default disposition runs
            # Python code (raises ``KeyboardInterrupt``), a ``BaseException``
            # that matches neither ``except`` clause above and so reaches
            # this ``finally`` with the evidence group still alive. Ending
            # the group here, before handing the watcher the clean-handoff
            # marker, closes that gap for every such exit -- not only
            # ``KeyboardInterrupt`` -- without weakening the watcher itself.
            if process.poll() is None:
                _kill_group(process.pid)
            evidence_supervisor.stop(supervisor)


PRODUCTION_EVIDENCE_RUNNER = ProductionEvidenceRunner()


def runner_with_liveness_descriptor(runner: EvidenceRunner, descriptor: int | None):
    """Arm ``runner`` with the engine's liveness descriptor where it can hold one.

    Duck-typed on purpose: only a runner that actually spawns a process can
    leak one, and ``EvidenceRunner`` is a two-line Protocol that must not
    grow a mandatory method for every caller (the fail-closed runner, the
    fakes, a consumer's own). A runner without the optional hook is returned
    unchanged, which is exactly today's behaviour.
    """

    arm = getattr(runner, "with_liveness_descriptor", None)
    if descriptor is None or arm is None:
        return runner
    return arm(descriptor)


def observe_required_evidence(
    names: Sequence[str],
    commands: Mapping[str, PreparedEvidenceCommand],
    runner: EvidenceRunner,
    *,
    on_observation: Callable[[int, Observation, str | None], None] | None = None,
) -> tuple[tuple[Observation, ...], tuple[str, ...]]:
    """Execute the declared evidence sequence in order, stopping at the first
    command that does not cleanly pass (fail-fast).

    Returns the observations actually produced -- a prefix of ``names`` -- and
    the validation errors of those observations.  A command after the first
    non-``pass`` is not executed and gets *no* Observation: the attempt's
    ``required_evidence`` plan still names the full sequence, so "planned but
    not reached" is the difference between plan and observations rather than a
    new status in the trusted A2 vocabulary (FTR-WFC-EVIDENCE-COMMAND-SEQUENCE,
    Design decision (d)).  Cheap gates are declared first, so the cheap signal
    arrives first and alone; how an observation is judged is unchanged.

    ``on_observation``, when given, is called with each Observation's
    one-based ordinal, the Observation and its own boundary-validation error
    -- after that command has returned and *before the next one is spawned*,
    which is the window a durable record of it has to fit in.  It judges
    nothing: the fail-fast decision below is taken from the Observation
    itself exactly as before, and an exception it raises propagates (no
    further command runs), which is how a failure to persist an Observation
    stops the sequence rather than being swallowed.
    """

    observations: list[Observation] = []
    errors: list[str] = []
    for ordinal, name in enumerate(names, start=1):
        expected = commands[name]
        observation = runner.observe(expected)
        observations.append(observation)
        error = observation_error(observation, expected=expected)
        if on_observation is not None:
            on_observation(ordinal, observation, error)
        if error is not None:
            errors.append(error)
            break
        if observation.status != "pass":
            break
    return tuple(observations), tuple(errors)


def observation_error(
    observation: Observation, *, expected: PreparedEvidenceCommand
) -> str | None:
    """Validate an execution-only runner return against its prepared authority."""

    if observation.provider != expected.command_name or observation.command_name != expected.command_name:
        return "malformed trusted evidence: provider/command_name identity mismatch"
    if observation.provider != observation.command_name:
        return "malformed trusted evidence: provider and command_name must be equal"
    if observation.status not in {"pass", "fail", "error", "not_run"}:
        return f"malformed trusted evidence status: {observation.status}"
    if not observation.summary:
        return "malformed trusted evidence: empty summary"
    if observation.argv_digest != expected.argv_digest:
        return "malformed trusted evidence: authored argv digest mismatch"
    if observation.authored_argv0 != expected.authored_argv[0]:
        return "malformed trusted evidence: authored argv[0] mismatch"
    if observation.timeout_seconds != expected.timeout_seconds:
        return "malformed trusted evidence: timeout mismatch"
    if not isinstance(observation.command, tuple) or any(
        not isinstance(item, str) for item in observation.command
    ):
        return "malformed trusted evidence: invalid command"
    if observation.command and not observation.command[0]:
        return "malformed trusted evidence: invalid command executable"
    if observation.command and observation.command[1:] != expected.authored_argv[1:]:
        return "malformed trusted evidence: executed argv tail mismatch"
    if observation.artifact_ref is not None and (
        not isinstance(observation.artifact_ref, str) or not observation.artifact_ref
    ):
        return "malformed trusted evidence: invalid artifact reference"
    if observation.status == "pass" and (
        observation.exit_code != 0 or observation.signal is not None
    ):
        return "malformed trusted evidence: pass outcome mismatch"
    if observation.status == "fail" and (
        isinstance(observation.exit_code, bool)
        or not isinstance(observation.exit_code, int)
        or observation.exit_code <= 0
        or observation.signal is not None
    ):
        return "malformed trusted evidence: fail outcome mismatch"
    if observation.status == "error" and not observation.error_class:
        return "malformed trusted evidence: error requires error_class"
    for stream, byte_count, sha256, body_omitted in (
        (
            "stdout",
            observation.stdout_byte_count,
            observation.stdout_sha256,
            observation.stdout_body_omitted,
        ),
        (
            "stderr",
            observation.stderr_byte_count,
            observation.stderr_sha256,
            observation.stderr_body_omitted,
        ),
    ):
        if byte_count is sha256 is body_omitted is None:
            if observation.status in {"pass", "fail"}:
                return f"malformed trusted evidence: incomplete or invalid {stream} facts"
            continue
        if (
            isinstance(byte_count, bool)
            or not isinstance(byte_count, int)
            or byte_count < 0
            or not isinstance(sha256, str)
            or len(sha256) != 64
            or any(character not in "0123456789abcdef" for character in sha256)
            or not isinstance(body_omitted, bool)
            or body_omitted != (byte_count > 0)
        ):
            return f"malformed trusted evidence: incomplete or invalid {stream} facts"
    return None


class EvidenceOutcome(str, Enum):
    """The five-value verdict vocabulary of the architecture plan's 5.5.

    R-3 adds it beside, not inside, ``EvidenceVerdict``: those two fields are
    the facts ``reduce_result`` consumes and their meaning must not move, so
    this classification is a separate derivation that no ``v1`` path reads.
    It is derived state -- recomputed from Observations (or from the Hop
    journal's record of them) whenever needed, never stored as truth.

    ``INCONCLUSIVE`` means the sequence did not deliver an answer: the first
    non-pass command returned an ``error`` (not started, timeout, signal,
    communication failure), or the sequence was cut short before every
    planned command had an Observation. ``INTEGRITY_ERROR`` means the
    Coordinator's own evidence machinery contradicts itself (a malformed
    Observation, or the ``not_run`` status no runner may produce); it is
    never ``INCONCLUSIVE`` and never resumable.
    """

    NOT_REQUIRED = "not_required"
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"
    INTEGRITY_ERROR = "integrity_error"


def evidence_outcome(
    statuses: Sequence[str],
    *,
    integrity_error: bool,
    planned_command_count: int,
) -> EvidenceOutcome:
    """Classify one attempt from primitives, purely and totally.

    Deliberately over the observed *statuses* rather than over Observations:
    the same attempt is classified twice in this product -- once from the
    Observations an attempt just produced, and once from the Hop journal's
    records of an attempt that an earlier process produced -- and two
    implementations of one closed vocabulary would be two things to keep
    agreeing. ``observed_evidence_outcome`` below is the Observation-side
    projection; ``hop_journal`` holds the record-side one.

    ``planned_command_count`` is the phase's declared sequence length, which
    is what distinguishes "every planned command passed" from "the sequence
    was interrupted after a passing prefix" -- the difference an
    ``INCONCLUSIVE`` attempt turns on and which the statuses alone cannot
    show.

    The order of the tests is the plan's: an integrity error outranks every
    other reading of the same attempt, then a clean ``fail`` (the check ran
    and said no), then a non-answer. Nothing here looks at an output tail, an
    exit code's value, a signal number or a summary's text.
    """

    if integrity_error or any(status == "not_run" for status in statuses):
        return EvidenceOutcome.INTEGRITY_ERROR
    if any(status == "fail" for status in statuses):
        return EvidenceOutcome.FAILED
    if any(status == "error" for status in statuses):
        return EvidenceOutcome.INCONCLUSIVE
    if len(statuses) < planned_command_count:
        # A passing prefix of a sequence that never finished: no command said
        # no, and the remaining gates were never asked.
        return EvidenceOutcome.INCONCLUSIVE
    if not planned_command_count:
        return EvidenceOutcome.NOT_REQUIRED
    return EvidenceOutcome.PASSED


def observed_evidence_outcome(
    observations: Sequence[Observation],
    observation_errors: Sequence[str],
    *,
    planned_command_count: int,
) -> EvidenceOutcome:
    """``evidence_outcome`` for an attempt this process just observed."""

    return evidence_outcome(
        tuple(item.status for item in observations),
        integrity_error=bool(observation_errors),
        planned_command_count=planned_command_count,
    )


@dataclass(frozen=True)
class EvidenceVerdict:
    """The two coordinator-owned evidence facts ``MechanicalFacts`` carries.

    This is the bounded R-1 slice of the architecture plan's ``evidence_
    verdict`` (section 5.5): it names today's derivation explicitly instead
    of leaving it inlined, and preserves its exact meaning and routing for
    every committed program. The fuller five-value verdict vocabulary is
    ``EvidenceOutcome`` above; it is deliberately not a field here, so that
    the facts the reducer consumes -- and the equality shape this type has
    published since R-1 -- stay exactly what they were. No route depends on
    either type.
    """

    required_evidence_error: str | None
    required_evidence_failed: bool


def evidence_verdict(
    observations: Sequence[Observation], observation_errors: Sequence[str]
) -> EvidenceVerdict:
    """Pure classification of a Hop's evidence Observations and boundary-
    validation errors into the two facts ``reduce_result`` already consumes.

    A boundary-validation error (a runner returning an Observation that does
    not match its prepared authority) always takes priority over a real
    ``error``/``not_run`` Observation's own summary, exactly as today. A
    clean ``fail`` is independent of either and is never upgraded to an
    error merely because one is also present.
    """

    required_error = next(
        (item.summary for item in observations if item.status in {"error", "not_run"}),
        None,
    )
    if observation_errors:
        required_error = observation_errors[0]
    required_failed = any(item.status == "fail" for item in observations)
    return EvidenceVerdict(
        required_evidence_error=required_error, required_evidence_failed=required_failed
    )
