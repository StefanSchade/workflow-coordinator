"""The Git read core: typed, read-only Git tools over a Hop's authorized history.

S1 of FTR-WFC-GIT-READ-MCP-SIDECAR. This module holds every security-relevant
Git behaviour of the Git read capability and nothing else: the
`GitReadGrant` value, the revision and path grammars, the one controlled Git
execution function, the start checks, the eight tools and the central limits.
It has no MCP, socket, call-log writer, configuration or WFC wiring: the
sidecar (S2, ``git_read_server``) serves its tools, and the dispatch frame
(S3) starts the sidecar.

Trust model in brief (design: ``docs/warm_storage/post-beta-planning/
git-read-mcp-sidecar/architecture-and-design.adoc``, sections "Controlled Git
execution" and "Input grammars"):

* Every Git process is started by `_run_git`, the module's only use of
  `subprocess`, and always inside a fresh `bwrap` view: the generated
  read-only system view, the common Git directory bound read-only, no
  worktree, no network, a private empty ``/tmp`` that is Git's work tree,
  working directory and ``HOME``. There is no unconfined path: when the view
  cannot be started the call is refused as ``confinement_unavailable`` and no
  Git process has run (MD-9, fail closed).
* The environment is composed, never inherited; global and system
  configuration are excluded and every configuration key known to run a
  program is overridden on the command line.
* Arguments are closed grammars validated before any Git call. Revisions are
  resolved to full commit IDs that equal the Hop base or are its ancestors
  (MD-5) and are passed after ``--end-of-options``; paths are literal and
  passed after ``--``.
* Every answer carries provenance and is bounded (`LIMITS`); a refusal has a
  stable reason code and a bounded message.

The grant is a value (GR-3): this module never reads Run state.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path, PurePosixPath
import re
import selectors
import shutil
import signal
import stat
import subprocess
import threading
import time
from typing import Callable, Mapping, Sequence

from . import execution_boundary


# -- limits -------------------------------------------------------------------

@dataclass(frozen=True)
class GitReadLimits:
    """Every limit of the Git read capability (MD-13): fixed values, defined
    once here and used by the core, the sidecar (S2) and the integration (S3).
    There is deliberately no configuration interface; a change is a code
    change with its tests."""

    answer_chars: int
    """Serialized answer (the MCP text content), in UTF-16 code units, so the
    bound holds however a provider counts characters."""
    error_chars: int
    """Refusal message, same measure."""
    raw_output_bytes: int
    """Git standard output read per process; Git is killed on overflow."""
    stderr_bytes: int
    """Git standard error kept for a refusal message."""
    wall_clock_seconds: float
    """Per Git process; the process group is killed when it is exceeded."""
    calls_per_hop: int
    answered_bytes_per_hop: int
    """UTF-8 bytes of answers and refusal messages per Hop."""
    request_line_bytes: int
    """One MCP request line (enforced by the sidecar, S2)."""
    path_bytes: int
    """One path, UTF-8 bytes."""
    paths_per_call: int
    path_bytes_per_call: int
    log_page: int
    list_tree_page: int
    tag_page: int
    blame_lines: int
    read_file_lines: int
    diff_context_lines: int
    """Maximum unified-diff context lines of `diff` and `show_commit`."""
    max_offset: int
    """Upper bound of every offset, skip and start-line parameter."""


LIMITS = GitReadLimits(
    answer_chars=32_000,
    error_chars=4_000,
    raw_output_bytes=1024 * 1024,
    stderr_bytes=2_000,
    wall_clock_seconds=15.0,
    calls_per_hop=1_000,
    answered_bytes_per_hop=16 * 1024 * 1024,
    request_line_bytes=64 * 1024,
    path_bytes=4_096,
    paths_per_call=32,
    path_bytes_per_call=16 * 1024,
    log_page=50,
    list_tree_page=250,
    tag_page=250,
    blame_lines=200,
    read_file_lines=500,
    diff_context_lines=20,
    max_offset=10_000_000,
)

# First Git release with `--no-lazy-fetch` (MD-16: a prerequisite of the
# activated capability only).
MINIMUM_GIT_VERSION = (2, 45)


# -- tools, tokens and reason codes -------------------------------------------

REQUIRED_TOOLS = ('context', 'diff', 'log', 'show_commit', 'read_file', 'list_tree')
OPTIONAL_TOOLS = ('blame', 'list_tags')
TOOLS = REQUIRED_TOOLS + OPTIONAL_TOOLS  # MD-8: exactly these eight

HOP_BASE = 'HOP_BASE'
RUN_BASELINE = 'RUN_BASELINE'
TAG_PREFIX = 'tag:'

# Stable reason codes of a refused call.
INVALID_ARGUMENTS = 'invalid_arguments'
UNKNOWN_TOOL = 'unknown_tool'
INVALID_REVISION = 'invalid_revision'
UNRESOLVED_REVISION = 'unresolved_revision'
UNAUTHORIZED_REVISION = 'unauthorized_revision'
INVALID_PATH = 'invalid_path'
PATH_NOT_FOUND = 'path_not_found'
NOT_A_FILE = 'not_a_file'
NOT_A_DIRECTORY = 'not_a_directory'
SUBMODULE_REFUSED = 'submodule_refused'
LINE_OUT_OF_RANGE = 'line_out_of_range'
MISSING_OBJECT = 'missing_object'
OUTPUT_TRUNCATED = 'output_truncated'
TIMEOUT = 'timeout'
BUDGET_EXHAUSTED = 'budget_exhausted'
GIT_FAILED = 'git_failed'
CONFINEMENT_UNAVAILABLE = 'confinement_unavailable'

# Additional stable reason codes of a refused start.
INVALID_GRANT = 'invalid_grant'
GIT_UNAVAILABLE = 'git_unavailable'
GIT_TOO_OLD = 'git_too_old'
NO_LAZY_FETCH_UNSUPPORTED = 'no_lazy_fetch_unsupported'
ASSOCIATION_MISMATCH = 'association_mismatch'
HEAD_MISMATCH = 'head_mismatch'
ALTERNATES_PRESENT = 'alternates_present'
CALL_LOG_UNAVAILABLE = 'call_log_unavailable'


# -- the controlled Git execution ---------------------------------------------

# Where `bwrap` and `git` are looked up, independent of an inherited PATH.
_EXECUTABLE_SEARCH_PATH = '/usr/local/bin:/usr/bin:/bin'

# Inside the Git view: the private tmpfs that is Git's empty work tree, its
# working directory and HOME, and an index file name that never exists there.
_VIEW_TMP = '/tmp'
_ABSENT_INDEX = '/tmp/wfc-git-read-no-index'

# The complete environment of every Git process (and of its bwrap); nothing
# is inherited, and no other GIT_* variable is set.
_GIT_ENVIRONMENT: Mapping[str, str] = {
    'PATH': '/usr/bin:/bin',
    'HOME': _VIEW_TMP,
    'LC_ALL': 'C.UTF-8',
    'GIT_CONFIG_GLOBAL': '/dev/null',
    'GIT_CONFIG_NOSYSTEM': '1',
    'GIT_ATTR_NOSYSTEM': '1',
    'GIT_OPTIONAL_LOCKS': '0',
    'GIT_NO_LAZY_FETCH': '1',
    'GIT_NO_REPLACE_OBJECTS': '1',
    'GIT_LITERAL_PATHSPECS': '1',
    'GIT_TERMINAL_PROMPT': '0',
    'GIT_INDEX_FILE': _ABSENT_INDEX,
}

_GIT_GLOBAL_OPTIONS = (
    '--no-pager', '--no-optional-locks', '--no-lazy-fetch', '--no-replace-objects', '--literal-pathspecs',
)

# Command-line configuration outranks every configuration file. The first
# eight are the design's list; `log.follow`, `diff.submodule` and
# `i18n.logOutputEncoding` keep answers independent of repository settings
# that would follow renames, open a submodule's repository or re-encode.
_GIT_CONFIGURATION = (
    'core.fsmonitor=false',
    'core.untrackedCache=false',
    'core.hooksPath=/dev/null',
    'log.showSignature=false',
    'log.mailmap=false',
    'core.pager=cat',
    'color.ui=false',
    'core.quotePath=false',
    'log.follow=false',
    'diff.submodule=short',
    'i18n.logOutputEncoding=UTF-8',
)

# Fixed options of every diff-producing subcommand.
_DIFF_OPTIONS = ('--no-ext-diff', '--no-textconv', '--no-renames', '--no-color', '--submodule=short')


@dataclass(frozen=True)
class GitView:
    """What one confined Git process needs: the host executables and the Git
    directories the view binds (only `common_dir`; `git_dir` lies inside it)."""

    bwrap: str
    git: str
    git_dir: str
    common_dir: str


@dataclass(frozen=True)
class GitResult:
    returncode: int
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool


class _Refused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message)
        self.code = code
        self.message = message


def _confined_argv(view: GitView, status_fd: int, args: Sequence[str]) -> list[str]:
    """The complete argument vector of one confined Git process."""
    configuration: list[str] = []
    for item in _GIT_CONFIGURATION:
        configuration += ['-c', item]
    return [
        view.bwrap, '--die-with-parent', '--unshare-net', '--unshare-ipc',
        '--json-status-fd', str(status_fd),
        *execution_boundary.system_view_args(),
        '--ro-bind', view.common_dir, view.common_dir,
        '--tmpfs', _VIEW_TMP, '--remount-ro', '/', '--chdir', _VIEW_TMP, '--',
        view.git, f'--git-dir={view.git_dir}', f'--work-tree={_VIEW_TMP}', *_GIT_GLOBAL_OPTIONS,
        *configuration, *args,
    ]


def _kill_group(process: subprocess.Popen) -> None:
    # Called only before the process is reaped, so its process group ID
    # cannot have been reused.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _read_available(fd: int) -> bytes:
    os.set_blocking(fd, False)
    data = bytearray()
    while True:
        try:
            chunk = os.read(fd, 65536)
        except BlockingIOError:
            break
        if not chunk:
            break
        data += chunk
    return bytes(data)


def _feed(stream, data: bytes) -> None:
    """Write ``data`` to a process's standard input and close it (the helper
    thread of `_run_git`'s ``input_bytes``). A process that exits or is
    killed before reading everything closes the pipe; that ends the write."""
    try:
        stream.write(data)
    except OSError:
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def run_confined_git(view: GitView, args: Sequence[str], *, input_bytes: bytes | None = None,
                     raw_output_bytes: int | None = None,
                     wall_clock_seconds: float | None = None) -> GitResult:
    """The public entry point of the one confined Git runner (G-1 of
    FTR-WFC-CONTEXT-SCULPTING), for the retrieval core's snapshot.

    With every keyword at its default the call is exactly `_run_git(view,
    args)`: the same argument vector, environment, standard input
    (``/dev/null``) and bounds (`LIMITS`, read at call time). ``input_bytes``
    gives Git a pipe on standard input that a helper thread writes and
    closes; ``raw_output_bytes`` and ``wall_clock_seconds`` replace the two
    bounds for this one process. A refusal is raised as by `_run_git`."""
    return _run_git(view, args, input_bytes=input_bytes, raw_output_bytes=raw_output_bytes,
                    wall_clock_seconds=wall_clock_seconds)


def _run_git(view: GitView, args: Sequence[str], *, input_bytes: bytes | None = None,
             raw_output_bytes: int | None = None, wall_clock_seconds: float | None = None) -> GitResult:
    """Run one Git process inside its confined view; the only process start
    of this module.

    Standard output is read up to the raw-output limit and standard error up
    to its own bound; on overflow or at the wall-clock limit the process group
    is killed (with it the view's PID namespace and every process in it).
    bwrap's status descriptor tells whether the view was set up and its
    command started; if not, nothing ran and the call is refused as
    ``confinement_unavailable``. The keywords are those of
    `run_confined_git`; their defaults are today's behaviour."""
    limits = LIMITS
    raw_limit = limits.raw_output_bytes if raw_output_bytes is None else raw_output_bytes
    wall_clock = limits.wall_clock_seconds if wall_clock_seconds is None else wall_clock_seconds
    status_read, status_write = os.pipe()
    try:
        argv = _confined_argv(view, status_write, args)
        try:
            process = subprocess.Popen(
                argv, stdin=subprocess.DEVNULL if input_bytes is None else subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=dict(_GIT_ENVIRONMENT), pass_fds=(status_write,), start_new_session=True,
            )
        except OSError as error:
            os.close(status_read)
            raise _Refused(CONFINEMENT_UNAVAILABLE,
                           f"the confined Git view could not be started: {error.strerror or error}") from None
    finally:
        os.close(status_write)
    feeder = None
    if input_bytes is not None:
        feeder = threading.Thread(target=_feed, args=(process.stdin, bytes(input_bytes)), daemon=True)
        feeder.start()
    stdout = bytearray()
    stderr = bytearray()
    overflow = timed_out = False
    deadline = time.monotonic() + wall_clock
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, 'stdout')
            selector.register(process.stderr, selectors.EVENT_READ, 'stderr')
            while selector.get_map() and not overflow:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                for key, _ in selector.select(remaining):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    elif key.data == 'stdout':
                        room = raw_limit - len(stdout)
                        stdout += chunk[:room]
                        overflow = overflow or len(chunk) > room
                    else:
                        stderr += chunk[:max(0, limits.stderr_bytes - len(stderr))]
        if overflow or timed_out:
            _kill_group(process)
        else:
            try:
                process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_group(process)
    finally:
        if process.returncode is None:
            _kill_group(process)
        process.wait()
        if feeder is not None:
            feeder.join(max(0.0, deadline - time.monotonic()))
        process.stdout.close()
        process.stderr.close()
        status = _read_available(status_read)
        os.close(status_read)
    # Without a reported child, bwrap failed before starting anything; with
    # one, a setup failure inside the new namespaces (a bind source that is
    # gone, an executable missing in the view) still ends before Git runs,
    # and bwrap names itself in the diagnostic.
    if b'"child-pid"' not in status or (process.returncode != 0 and stderr.startswith(b'bwrap: ')):
        raise _Refused(CONFINEMENT_UNAVAILABLE,
                       'the confined Git view could not be started; no Git process ran: '
                       + _excerpt(bytes(stderr)))
    if timed_out:
        raise _Refused(TIMEOUT, f"git {args[0] if args else ''} exceeded "
                                f"{wall_clock:g} s and was stopped")
    return GitResult(process.returncode, bytes(stdout), bytes(stderr), overflow)


# -- the grant ----------------------------------------------------------------

class GitReadStartRefused(Exception):
    """The Git reader cannot start; `code` is stable, `message` bounded."""

    def __init__(self, code: str, message: str) -> None:
        message = _bounded_message(message)
        super().__init__(f'{code}: {message}')
        self.code = code
        self.message = message


_FULL_ID = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})')
_IDENTITY_TEXT = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}')


@dataclass(frozen=True)
class GitReadGrant:
    """What one invocation may read, computed by the Coordinator from its own
    state (S3) and handed over as values; this module never derives a grant
    fact itself (GR-3). The tool set and the limits are fixed (`TOOLS`,
    `LIMITS`) and therefore not part of the grant."""

    repository: str
    run_id: str
    hop_id: str
    invocation_id: str
    phase: str
    git_dir: str
    common_dir: str
    hop_base: str
    run_baseline: str
    call_log: str

    def __post_init__(self) -> None:
        for name in ('repository', 'run_id', 'hop_id', 'invocation_id', 'phase'):
            value = getattr(self, name)
            if not isinstance(value, str) or not _IDENTITY_TEXT.fullmatch(value):
                raise GitReadStartRefused(INVALID_GRANT, f"grant field {name} is not a bounded identifier")
        for name in ('git_dir', 'common_dir', 'call_log'):
            value = getattr(self, name)
            if (not isinstance(value, str) or not value.startswith('/') or '\0' in value or '\n' in value
                    or os.path.normpath(value) != value or value == '/'):
                raise GitReadStartRefused(INVALID_GRANT, f"grant field {name} is not a normalized absolute path")
        for name in ('hop_base', 'run_baseline'):
            value = getattr(self, name)
            if not isinstance(value, str) or not _FULL_ID.fullmatch(value):
                raise GitReadStartRefused(INVALID_GRANT, f"grant field {name} is not a full commit ID")


# -- grammars -----------------------------------------------------------------

_HEX = re.compile(r'[0-9a-f]{7,64}')
_TAG_FORBIDDEN = re.compile(r'[\x00-\x20\x7f~^:?*\[\\]')


def tag_name_error(name: object) -> str | None:
    """Why ``name`` is not an admitted tag name, or None. The rules are those
    of `git check-ref-format refs/tags/<name>`, applied without a process,
    and a length bound. Like a path, the name must encode as strict UTF-8,
    so no lone surrogate reaches the argument vector."""
    if not isinstance(name, str) or not name:
        return 'a tag name must be a nonempty string'
    try:
        size = len(name.encode('utf-8'))
    except UnicodeEncodeError:
        return 'a tag name must be valid UTF-8'
    if size > 255:
        return 'a tag name is longer than 255 bytes'
    if _TAG_FORBIDDEN.search(name) or '..' in name or '@{' in name or name == '@':
        return 'a tag name contains a character or sequence Git refuses in a reference'
    if name.endswith(('/', '.')):
        return 'a tag name must not end with / or .'
    for component in name.split('/'):
        if not component or component.startswith('.') or component.endswith('.lock'):
            return 'a tag name component is empty, starts with . or ends with .lock'
    return None


def revision_error(token: object) -> str | None:
    """Why ``token`` is not in the revision grammar, or None: `HOP_BASE`,
    `RUN_BASELINE`, 7 to 64 lowercase hexadecimal characters, or ``tag:``
    with an admitted tag name. Nothing else -- no reference name, no
    revision expression, no `WORKTREE` -- ever reaches Git."""
    if not isinstance(token, str):
        return 'a revision must be a string'
    if token in (HOP_BASE, RUN_BASELINE) or _HEX.fullmatch(token):
        return None
    if token.startswith(TAG_PREFIX):
        return tag_name_error(token[len(TAG_PREFIX):])
    return ('a revision must be HOP_BASE, RUN_BASELINE, 7 to 64 lowercase hexadecimal characters '
            'or tag:<name>')


def path_error(path: object) -> str | None:
    """Why ``path`` is not in the path grammar, or None: 1 to `path_bytes`
    bytes of UTF-8, relative, ``/``-separated, no empty, ``.`` or ``..``
    component, no component equal to ``.git`` in any case, no NUL or
    newline. It always reaches Git after ``--`` and literally."""
    if not isinstance(path, str):
        return 'a path must be a string'
    try:
        size = len(path.encode('utf-8'))
    except UnicodeEncodeError:
        return 'a path must be valid UTF-8'
    if not 1 <= size <= LIMITS.path_bytes:
        return f'a path must have 1 to {LIMITS.path_bytes} bytes'
    if '\0' in path or '\n' in path:
        return 'a path must not contain NUL or a newline'
    if path.startswith('/'):
        return 'a path must be relative'
    for component in path.split('/'):
        if component in ('', '.', '..'):
            return 'a path must not contain an empty, . or .. component'
        if component.casefold() == '.git':
            return 'a path must not name .git'
    return None


def paths_error(paths: object) -> str | None:
    """Why ``paths`` is not an admitted path list, or None."""
    if not isinstance(paths, (list, tuple)):
        return 'paths must be a list of strings'
    if len(paths) > LIMITS.paths_per_call:
        return f'at most {LIMITS.paths_per_call} paths per call'
    total = 0
    for path in paths:
        error = path_error(path)
        if error:
            return error
        total += len(path.encode('utf-8'))
    if total > LIMITS.path_bytes_per_call:
        return f'at most {LIMITS.path_bytes_per_call} bytes of paths per call'
    return None


# -- answers ------------------------------------------------------------------

@dataclass(frozen=True)
class GitReadAnswer:
    """A tool's answer: `text` is the serialized JSON object (provenance,
    `truncated`, data) within `LIMITS.answer_chars`, sent unchanged as the
    MCP text content (S2). `arguments` are the normalized arguments with
    every revision resolved to its full commit ID, for the call log."""

    tool: str
    text: str
    truncated: bool
    arguments: Mapping[str, object]


@dataclass(frozen=True)
class GitReadRefusal:
    """A refused call: a stable reason `code` and a `message` within
    `LIMITS.error_chars`; never an empty answer for something unauthorized."""

    tool: str
    code: str
    message: str
    arguments: Mapping[str, object]


GitReadResult = GitReadAnswer | GitReadRefusal


def text_size(text: str) -> int:
    """Size in UTF-16 code units: never smaller than the number of code
    points, so a bound in this measure holds for either way of counting."""
    return len(text.encode('utf-16-le', 'surrogatepass')) // 2


def _bounded_message(message: str) -> str:
    limit = LIMITS.error_chars
    if text_size(message) <= limit:
        return message
    suffix = ' [message truncated]'
    keep = limit - len(suffix)
    while text_size(message[:keep]) > keep:
        keep -= 1
    return message[:keep] + suffix


def _excerpt(stderr: bytes) -> str:
    return stderr.decode('utf-8', 'replace').strip()[:LIMITS.stderr_bytes] or '(no diagnostic)'


def _serialize(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _decode(value: bytes) -> str:
    return value.decode('utf-8', 'replace')


# -- the reader ---------------------------------------------------------------

_REQUIRED = object()


@dataclass(frozen=True)
class _Param:
    kind: str  # revision | path | tree_path | paths | int | bool | choice
    default: object = _REQUIRED
    minimum: int = 0
    maximum: int = 0
    choices: tuple[str, ...] = ()


def _parameters(tool: str) -> Mapping[str, _Param]:
    limits = LIMITS
    context = _Param('int', 3, 0, limits.diff_context_lines)
    table: dict[str, dict[str, _Param]] = {
        'context': {},
        'diff': {
            'from': _Param('revision'), 'to': _Param('revision'), 'paths': _Param('paths', ()),
            'format': _Param('choice', 'patch', choices=('patch', 'name_status', 'stat')),
            'context_lines': context,
        },
        'log': {
            'revision': _Param('revision', HOP_BASE), 'exclude': _Param('revision', None),
            'paths': _Param('paths', ()),
            'max_count': _Param('int', limits.log_page, 1, limits.log_page),
            'skip': _Param('int', 0, 0, limits.max_offset),
            'include_body': _Param('bool', False), 'include_paths': _Param('bool', False),
        },
        'show_commit': {
            'revision': _Param('revision'), 'paths': _Param('paths', ()),
            'include_patch': _Param('bool', False), 'context_lines': context,
        },
        'read_file': {
            'revision': _Param('revision', HOP_BASE), 'path': _Param('path'),
            'start_line': _Param('int', 1, 1, limits.max_offset),
            'line_count': _Param('int', limits.read_file_lines, 1, limits.read_file_lines),
        },
        'list_tree': {
            'revision': _Param('revision', HOP_BASE), 'path': _Param('tree_path', ''),
            'recursive': _Param('bool', False),
            'offset': _Param('int', 0, 0, limits.max_offset),
            'limit': _Param('int', limits.list_tree_page, 1, limits.list_tree_page),
        },
        'blame': {
            'revision': _Param('revision', HOP_BASE), 'path': _Param('path'),
            'start_line': _Param('int', 1, 1, limits.max_offset),
            'line_count': _Param('int', limits.blame_lines, 1, limits.blame_lines),
        },
        'list_tags': {
            'offset': _Param('int', 0, 0, limits.max_offset),
            'limit': _Param('int', limits.tag_page, 1, limits.tag_page),
        },
    }
    return table[tool]


def _validated(tool: str, arguments: object) -> dict[str, object]:
    """Typed, complete validation of a call's arguments before any Git call."""
    if not isinstance(arguments, Mapping):
        raise _Refused(INVALID_ARGUMENTS, 'arguments must be an object')
    spec = _parameters(tool)
    unknown = sorted(str(name) for name in arguments if name not in spec)
    if unknown:
        raise _Refused(INVALID_ARGUMENTS, f"unknown argument(s) for {tool}: {', '.join(unknown)}")
    values: dict[str, object] = {}
    for name, param in spec.items():
        if name not in arguments or (arguments[name] is None and param.default is None):
            if param.default is _REQUIRED:
                raise _Refused(INVALID_ARGUMENTS, f'{tool} requires the argument {name}')
            values[name] = list(param.default) if isinstance(param.default, tuple) else param.default
            continue
        value = arguments[name]
        if param.kind == 'revision':
            error = revision_error(value)
            if error:
                raise _Refused(INVALID_REVISION, f'{name}: {error}')
        elif param.kind == 'path':
            error = path_error(value)
            if error:
                raise _Refused(INVALID_PATH, f'{name}: {error}')
        elif param.kind == 'tree_path':
            error = None if value == '' else path_error(value)
            if error:
                raise _Refused(INVALID_PATH, f'{name}: {error}')
        elif param.kind == 'paths':
            error = paths_error(value)
            if error:
                raise _Refused(INVALID_PATH, f'{name}: {error}')
            value = list(value)
        elif param.kind == 'int':
            if (not isinstance(value, int) or isinstance(value, bool)
                    or not param.minimum <= value <= param.maximum):
                raise _Refused(INVALID_ARGUMENTS,
                               f'{name} must be an integer from {param.minimum} to {param.maximum}')
        elif param.kind == 'bool':
            if not isinstance(value, bool):
                raise _Refused(INVALID_ARGUMENTS, f'{name} must be true or false')
        elif param.kind == 'choice':
            if value not in param.choices:
                raise _Refused(INVALID_ARGUMENTS, f"{name} must be one of {', '.join(param.choices)}")
        values[name] = value
    return values


_COMMIT_FORMAT = '%H%x00%P%x00%an%x00%ae%x00%aI%x00%cn%x00%ce%x00%cI%x00%s%x00%b'
_COMMIT_FIELDS = 10
# The same record with an empty body, for metadata that does not show it.
_COMMIT_HEAD_FORMAT = _COMMIT_FORMAT.removesuffix('%b')
_TREE_FORMAT = '%(objectmode) %(objecttype) %(objectname)%x09%(path)'
_TREE_SIZE_FORMAT = '%(objectmode) %(objecttype) %(objectname) %(objectsize)%x09%(path)'
_TAG_FORMAT = '%(refname)%00%(objectname)%00%(objecttype)%00%(*objectname)%00%(*objecttype)'
_STATUS = re.compile(r'[A-Z]')
# Like Git's own heuristic: a NUL near the start makes a blob binary.
_BINARY_PROBE_CHARS = 8000


@dataclass(frozen=True)
class _Entry:
    mode: str
    type: str
    id: str
    path: str


class GitReader:
    """One started reader: the grant, the facts read at start, and the per-Hop
    budget. Create it with `start`; call tools with `call`."""

    def __init__(self, grant: GitReadGrant, view: GitView, *, git_version: str, object_format: str,
                 run_branch: str | None) -> None:
        self.grant = grant
        self.view = view
        self.git_version = git_version
        self.object_format = object_format
        self.run_branch = run_branch
        self.calls = 0
        self.answered_bytes = 0
        self._ancestry: dict[str, bool] = {grant.hop_base: True}

    # ---- dispatch ----

    def call(self, tool: str, arguments: Mapping[str, object] | None = None) -> GitReadResult:
        """Validate and answer one call, within the per-Hop budget. Never
        raises for any request content (GR-11)."""
        arguments = {} if arguments is None else arguments
        if self.calls >= LIMITS.calls_per_hop or self.answered_bytes >= LIMITS.answered_bytes_per_hop:
            return GitReadRefusal(tool if tool in TOOLS else '', BUDGET_EXHAUSTED,
                                  'the per-Hop budget of Git read calls or answered bytes is spent', {})
        self.calls += 1
        normalized: dict[str, object] = {}
        try:
            if tool not in TOOLS:
                raise _Refused(UNKNOWN_TOOL, 'unknown tool; the tools are ' + ', '.join(TOOLS))
            values = _validated(tool, arguments)
            normalized.update(values)
            result: GitReadResult = getattr(self, '_tool_' + tool)(values, normalized)
        except _Refused as refused:
            result = GitReadRefusal(tool if tool in TOOLS else '', refused.code,
                                    _bounded_message(refused.message), dict(normalized))
        self.answered_bytes += len((result.text if isinstance(result, GitReadAnswer) else result.message)
                                   .encode('utf-8', 'replace'))
        return result

    # ---- Git helpers ----

    def _git(self, *args: str) -> GitResult:
        return _run_git(self.view, args)

    def _checked(self, *args: str) -> GitResult:
        result = self._git(*args)
        if _failed(result):
            raise _failure(args[0], result)
        return result

    def _is_ancestor(self, commit: str) -> bool:
        if commit not in self._ancestry:
            result = self._git('merge-base', '--is-ancestor', '--end-of-options', commit, self.grant.hop_base)
            if result.returncode not in (0, 1):
                raise _failure('merge-base', result)
            self._ancestry[commit] = result.returncode == 0
        return self._ancestry[commit]

    def _resolve(self, token: str) -> str:
        """The full commit ID of an authorized revision token, or a refusal."""
        if token == HOP_BASE:
            return self.grant.hop_base
        if token == RUN_BASELINE:
            commit = self.grant.run_baseline
        elif token.startswith(TAG_PREFIX):
            commit = self._resolve_tag(token[len(TAG_PREFIX):])
        else:
            if len(token) > len(self.grant.hop_base):
                raise _Refused(INVALID_REVISION, f'{token} is longer than a {self.object_format} object ID')
            result = self._git('rev-parse', '--verify', '--quiet', '--end-of-options', token + '^{commit}')
            commit = _decode(result.stdout).strip()
            if result.returncode != 0 or not _FULL_ID.fullmatch(commit) or not commit.startswith(token):
                raise _Refused(UNRESOLVED_REVISION,
                               f'{token} does not name exactly one commit (unknown, ambiguous or not a commit)')
        if not self._is_ancestor(commit):
            raise _Refused(UNAUTHORIZED_REVISION,
                           f'{token} resolves to {commit}, which is neither the Hop base nor its ancestor')
        return commit

    def _tags(self, pattern: str) -> tuple[list[tuple[str, str, str]], bool]:
        """(tag name, object ID, peeled commit ID) of the tags under
        ``pattern`` whose target is a commit reachable from the Hop base, and
        whether the raw-output limit cut the listing; one Git process
        (`for-each-ref --merged`)."""
        result = self._checked('for-each-ref', f'--merged={self.grant.hop_base}', '--sort=refname',
                               f'--format={_TAG_FORMAT}', '--end-of-options', pattern)
        tags = []
        for line in _complete_lines(result, b'\n'):
            fields = _decode(line).split('\0')
            if len(fields) != 5 or not fields[0].startswith('refs/tags/'):
                continue
            name, target, kind, peeled, peeled_kind = fields
            commit = target if kind == 'commit' else peeled if peeled_kind == 'commit' else ''
            if _FULL_ID.fullmatch(commit):
                tags.append((name[len('refs/tags/'):], target, commit))
        return tags, result.stdout_truncated

    def _resolve_tag(self, name: str) -> str:
        tags, cut = self._tags('refs/tags/' + name)
        for tag, _target, commit in tags:
            if tag == name:
                return commit
        if cut:
            raise _Refused(OUTPUT_TRUNCATED, f'the tags under refs/tags/{name} exceed the first '
                                             f'{LIMITS.raw_output_bytes} bytes Git produced for them')
        raise _Refused(UNRESOLVED_REVISION,
                       f'no tag {name} points at a commit in the authorized history')

    def _entry(self, commit: str, path: str) -> _Entry | None:
        """The tree entry ``path`` of ``commit``, resolved inside the object
        database: a path through a symlink or a gitlink entry has none."""
        result = self._checked('ls-tree', '-z', '--full-tree', f'--format={_TREE_FORMAT}',
                               '--end-of-options', commit, '--', path)
        for record in _complete_lines(result, b'\0'):
            entry = _tree_entry(record, sized=False)
            if entry is not None and entry[0].path == path:
                return entry[0]
        return None

    def _file_entry(self, commit: str, path: str) -> _Entry:
        entry = self._entry(commit, path)
        if entry is None:
            raise _Refused(PATH_NOT_FOUND, f'{path} is not an entry of {commit}')
        if entry.type == 'commit':
            raise _Refused(SUBMODULE_REFUSED, f'{path} is a submodule (gitlink); its content is not readable')
        if entry.type != 'blob':
            raise _Refused(NOT_A_FILE, f'{path} is a directory in {commit}; use list_tree')
        return entry

    # ---- answers ----

    def _provenance(self, revisions: Mapping[str, str], paths: Sequence[str]) -> dict[str, object]:
        grant = self.grant
        return {
            'repository': grant.repository,
            'invocation': f'{grant.run_id}/{grant.hop_id}/{grant.invocation_id}',
            'object_format': self.object_format,
            'revisions': dict(revisions),
            'paths': list(paths),
        }

    def _answer(self, tool: str, normalized: Mapping[str, object], revisions: Mapping[str, str],
                paths: Sequence[str], build: Callable[[int], dict], total: int, *,
                truncated: bool = False) -> GitReadAnswer:
        """Serialize the answer with as many of its ``total`` records as fit the
        answer limit; ``build(n)`` returns the data with the first ``n``. An
        answer that cannot hold even its first record is refused: an empty
        page would repeat the request in its paging hint. That holds for both
        limits: ``truncated`` with no ``total`` record means the raw-output
        limit cut the Git output before the first requested record."""
        provenance = self._provenance(revisions, paths)
        if truncated and total == 0:
            raise _Refused(OUTPUT_TRUNCATED, 'the first requested record lies beyond the first '
                                             f'{LIMITS.raw_output_bytes} bytes Git produced for this '
                                             'request; narrow the request')

        def text(count: int) -> str:
            return _serialize({'provenance': provenance, 'truncated': truncated or count < total,
                               'data': build(count)})

        candidate = text(total)
        if text_size(candidate) <= LIMITS.answer_chars:
            return GitReadAnswer(tool, candidate, truncated, dict(normalized))
        if text_size(text(min(total, 1))) > LIMITS.answer_chars:
            raise _Refused(OUTPUT_TRUNCATED,
                           'a single record of this answer exceeds the answer limit; narrow the request')
        low, high = 1, total - 1  # total >= 2 here; the largest count that fits is in [low, high]
        while low < high:
            middle = (low + high + 1) // 2
            if text_size(text(middle)) <= LIMITS.answer_chars:
                low = middle
            else:
                high = middle - 1
        return GitReadAnswer(tool, text(low), True, dict(normalized))

    # ---- the eight tools ----

    def _tool_context(self, values: dict, normalized: dict) -> GitReadAnswer:
        grant = self.grant
        data = {
            'repository': grant.repository,
            'run': grant.run_id, 'hop': grant.hop_id, 'invocation': grant.invocation_id,
            'phase': grant.phase,
            'hop_base': grant.hop_base,
            'run_baseline': grant.run_baseline,
            'run_branch': self.run_branch,
            'object_format': self.object_format,
            'git_version': self.git_version,
            'authorized_history': 'the Hop base and every ancestor of it; no worktree or index state',
            'revision_tokens': [HOP_BASE, RUN_BASELINE, '<7 to 64 lowercase hex characters>', 'tag:<name>'],
            'tools': list(TOOLS),
            'limits': asdict(LIMITS),
        }
        revisions = {'hop_base': grant.hop_base, 'run_baseline': grant.run_baseline}
        return self._answer('context', normalized, revisions, [], lambda _count: data, 0)

    def _tool_diff(self, values: dict, normalized: dict) -> GitReadAnswer:
        old = self._resolve(values['from'])
        new = self._resolve(values['to'])
        normalized.update({'from': old, 'to': new})
        paths = values['paths']
        style = values['format']
        tail = ('--end-of-options', old, new, '--', *paths)
        revisions = {'from': old, 'to': new}
        if style == 'patch':
            result = self._checked('diff', *_DIFF_OPTIONS, '--full-index', f"--unified={values['context_lines']}",
                                   *tail)
            lines = _text_lines(result)
            return self._answer('diff', normalized, revisions, paths,
                                lambda n: {'format': 'patch', 'patch': ''.join(lines[:n]),
                                           'lines': n, 'complete': n == len(lines) and not result.stdout_truncated},
                                len(lines), truncated=result.stdout_truncated)
        if style == 'name_status':
            result = self._checked('diff', *_DIFF_OPTIONS, '--name-status', '-z', *tail)
            fields = [_decode(item) for item in _complete_lines(result, b'\0')]
            files = [{'status': fields[i], 'path': fields[i + 1]} for i in range(0, len(fields) - 1, 2)]
        else:
            result = self._checked('diff', *_DIFF_OPTIONS, '--numstat', '-z', *tail)
            files = []
            for item in _complete_lines(result, b'\0'):
                added, _, rest = _decode(item).partition('\t')
                deleted, _, path = rest.partition('\t')
                files.append({'path': path, 'added': int(added) if added.isdigit() else None,
                              'deleted': int(deleted) if deleted.isdigit() else None})
        return self._answer('diff', normalized, revisions, paths,
                            lambda n: {'format': style, 'files': files[:n]}, len(files),
                            truncated=result.stdout_truncated)

    def _tool_log(self, values: dict, normalized: dict) -> GitReadAnswer:
        tip = self._resolve(values['revision'])
        normalized['revision'] = tip
        revisions = {'revision': tip}
        excluded: list[str] = []
        if values['exclude'] is not None:
            lower = self._resolve(values['exclude'])
            normalized['exclude'] = lower
            revisions['exclude'] = lower
            excluded = ['^' + lower]
        page = values['max_count']
        with_paths = values['include_paths']
        args = ['log', '-z', '--no-mailmap', '--no-show-signature', f'--format={_COMMIT_FORMAT}',
                f'--max-count={page + 1}', f"--skip={values['skip']}"]
        if with_paths:
            args += ['--name-status', '--root', '--diff-merges=first-parent', *_DIFF_OPTIONS]
        result = self._checked(*args, '--end-of-options', tip, *excluded, '--', *values['paths'])
        commits = _parse_commits(result.stdout, with_paths=with_paths, include_body=values['include_body'])
        if result.stdout_truncated and commits:
            commits.pop()  # the last record may lack paths cut off by the raw limit
        more = len(commits) > page or result.stdout_truncated
        commits = commits[:page]
        skip = values['skip']
        return self._answer(
            'log', normalized, revisions, values['paths'],
            lambda n: {'commits': commits[:n],
                       'next_skip': skip + n if (more or n < len(commits)) else None},
            len(commits), truncated=result.stdout_truncated)

    def _tool_show_commit(self, values: dict, normalized: dict) -> GitReadAnswer:
        commit = self._resolve(values['revision'])
        normalized['revision'] = commit
        paths = values['paths']
        header = self._checked('show', '-s', '-z', '--no-mailmap', '--no-show-signature',
                               f'--format={_COMMIT_FORMAT}', '--end-of-options', commit)
        parsed = _parse_commits(header.stdout, with_paths=False, include_body=True)
        if len(parsed) != 1 or parsed[0]['id'] != commit:
            raise _Refused(GIT_FAILED, 'git show returned no commit record')
        record = parsed[0]
        changes = self._checked('show', '-z', '--format=', '--name-status', '--root',
                                '--diff-merges=first-parent', *_DIFF_OPTIONS, '--end-of-options', commit,
                                '--', *paths)
        fields = [_decode(item) for item in _complete_lines(changes, b'\0')]
        changed = [{'status': fields[i], 'path': fields[i + 1]} for i in range(0, len(fields) - 1, 2)]
        patch: list[str] = []
        raw_truncated = changes.stdout_truncated
        if values['include_patch']:
            result = self._checked('show', '--format=', '--patch', '--root', '--diff-merges=first-parent',
                                   *_DIFF_OPTIONS, '--full-index', f"--unified={values['context_lines']}",
                                   '--end-of-options', commit, '--', *paths)
            patch = _text_lines(result)
            raw_truncated = raw_truncated or result.stdout_truncated
        total = len(changed) + len(patch)

        def build(count: int) -> dict:
            shown = min(count, len(changed))
            data = {'commit': {**record, 'paths': changed[:shown]}, 'diff_base': 'first parent'}
            if values['include_patch']:
                data['patch'] = ''.join(patch[:max(0, count - len(changed))])
            return data

        return self._answer('show_commit', normalized, {'revision': commit}, paths, build, total,
                            truncated=raw_truncated)

    def _tool_read_file(self, values: dict, normalized: dict) -> GitReadAnswer:
        commit = self._resolve(values['revision'])
        normalized['revision'] = commit
        path = values['path']
        entry = self._file_entry(commit, path)
        size_result = self._git('cat-file', '-s', '--end-of-options', entry.id)
        if size_result.returncode != 0:
            raise _Refused(MISSING_OBJECT, f'the blob of {path} at {commit} is not in the object store '
                                           '(a partial clone does not fetch it): ' + _excerpt(size_result.stderr))
        size = int(_decode(size_result.stdout).strip() or 0)
        result = self._checked('cat-file', 'blob', '--end-of-options', entry.id)
        content = result.stdout
        base = {'path': path, 'blob': entry.id, 'mode': entry.mode, 'size': size}
        revisions = {'revision': commit}
        if entry.mode == '120000':
            data = {**base, 'type': 'symlink', 'link_target': _decode(content)}
            return self._answer('read_file', normalized, revisions, [path], lambda _n: data, 0)
        try:
            text: str | None = content.decode('utf-8')
        except UnicodeDecodeError as error:
            # A multi-byte character cut by the raw-output limit is not an
            # encoding error; anything else is not UTF-8 text.
            cut = result.stdout_truncated and error.start >= len(content) - 3
            text = content[:error.start].decode('utf-8') if cut else None
        if text is None or '\0' in text[:_BINARY_PROBE_CHARS]:
            data = {**base, 'type': 'file', 'binary': True}
            return self._answer('read_file', normalized, revisions, [path], lambda _n: data, 0)
        lines = text.splitlines(keepends=True)
        if result.stdout_truncated and lines and not lines[-1].endswith(('\n', '\r')):
            lines.pop()  # cut off by the raw limit
        start = values['start_line']
        if start > max(1, len(lines)):
            if result.stdout_truncated:
                raise _Refused(OUTPUT_TRUNCATED, f'line {start} lies beyond the first '
                                                 f'{LIMITS.raw_output_bytes} bytes this tool reads of a blob')
            raise _Refused(LINE_OUT_OF_RANGE, f'{path} has {len(lines)} lines at {commit}')
        selected = lines[start - 1:start - 1 + values['line_count']]
        complete = not result.stdout_truncated

        def build(count: int) -> dict:
            end = start - 1 + count
            more = end < len(lines) or not complete
            return {**base, 'type': 'file', 'binary': False, 'start_line': start,
                    'line_count': count, 'total_lines': len(lines) if complete else None,
                    'next_start_line': end + 1 if more else None, 'content': ''.join(selected[:count])}

        return self._answer('read_file', normalized, revisions, [path], build, len(selected),
                            truncated=result.stdout_truncated and start - 1 + len(selected) >= len(lines))

    def _tool_list_tree(self, values: dict, normalized: dict) -> GitReadAnswer:
        commit = self._resolve(values['revision'])
        normalized['revision'] = commit
        path = values['path']
        if path:
            entry = self._entry(commit, path)
            if entry is None:
                raise _Refused(PATH_NOT_FOUND, f'{path} is not an entry of {commit}')
            if entry.type == 'commit':
                raise _Refused(SUBMODULE_REFUSED, f'{path} is a submodule (gitlink); its content is not readable')
            if entry.type != 'tree':
                raise _Refused(NOT_A_DIRECTORY, f'{path} is not a directory in {commit}; use read_file')
        args = ['ls-tree', '-z', '--full-tree', f'--format={_TREE_SIZE_FORMAT}']
        if values['recursive']:
            args += ['-r', '-t']
        args += ['--end-of-options', commit]
        if path:
            args += ['--', path + '/']
        result = self._checked(*args)
        entries = []
        for record in _complete_lines(result, b'\0'):
            parsed = _tree_entry(record, sized=True)
            if parsed is not None:
                entry, size = parsed
                entries.append({'path': entry.path, 'mode': entry.mode, 'type': entry.type, 'id': entry.id,
                                'size': size})
        offset, limit = values['offset'], values['limit']
        page = entries[offset:offset + limit]
        complete = not result.stdout_truncated

        def build(count: int) -> dict:
            more = offset + count < len(entries) or not complete
            return {'path': path, 'recursive': values['recursive'], 'offset': offset, 'entries': page[:count],
                    'total_entries': len(entries) if complete else None,
                    'next_offset': offset + count if more else None}

        return self._answer('list_tree', normalized, {'revision': commit}, [path] if path else [], build,
                            len(page), truncated=result.stdout_truncated and offset + len(page) >= len(entries))

    def _tool_blame(self, values: dict, normalized: dict) -> GitReadAnswer:
        commit = self._resolve(values['revision'])
        normalized['revision'] = commit
        path = values['path']
        self._file_entry(commit, path)
        start, count = values['start_line'], values['line_count']
        # Git 2.47's blame misreads `--end-of-options <rev> -- <path>` (it
        # takes `--` for a revision), so the resolved full commit ID -- forty
        # or sixty-four hexadecimal characters, never an option -- precedes
        # `--` directly. `--no-ignore-revs-file` empties the configured
        # `blame.ignoreRevsFile` list before any file is opened; the empty
        # `--ignore-revs-file=` only discards revisions after Git has opened
        # every configured file, which is fatal for one outside the Git view.
        # Author data comes from `log --no-mailmap` below, because blame maps
        # authors through the mailmap.
        result = self._git('blame', '--porcelain', '--no-textconv', '--no-ignore-revs-file',
                           '-L', f'{start},+{count}', commit, '--', path)
        if _failed(result):
            if b'has only' in result.stderr:
                raise _Refused(LINE_OUT_OF_RANGE, f'{path} at {commit}: ' + _excerpt(result.stderr))
            raise _failure('blame', result)
        lines = _parse_blame(result.stdout)
        if result.stdout_truncated and lines:
            lines.pop()
        ids = list(dict.fromkeys(line['commit'] for line in lines))
        commits: dict[str, dict] = {}
        truncated = result.stdout_truncated
        if ids:
            info = self._checked('log', '--no-walk=unsorted', '-z', '--no-mailmap', '--no-show-signature',
                                 f'--format={_COMMIT_HEAD_FORMAT}', '--end-of-options', *ids)
            for record in _parse_commits(info.stdout, with_paths=False, include_body=False):
                commits[record['id']] = {'author': record['author'], 'subject': record['subject']}
            # A cut metadata listing leaves later commits without author and
            # subject (null); the answer then says it is truncated.
            truncated = truncated or info.stdout_truncated

        def build(n: int) -> dict:
            shown = lines[:n]
            return {'path': path, 'start_line': start, 'lines': shown,
                    'commits': {key: commits.get(key) for key in dict.fromkeys(line['commit'] for line in shown)}}

        return self._answer('blame', normalized, {'revision': commit}, [path], build, len(lines),
                            truncated=truncated)

    def _tool_list_tags(self, values: dict, normalized: dict) -> GitReadAnswer:
        listed, cut = self._tags('refs/tags')
        tags = [{'name': name, 'object': target, 'commit': commit} for name, target, commit in listed]
        offset, limit = values['offset'], values['limit']
        page = tags[offset:offset + limit]

        def build(count: int) -> dict:
            more = offset + count < len(tags) or cut
            return {'offset': offset, 'tags': page[:count], 'total_tags': None if cut else len(tags),
                    'next_offset': offset + count if more else None}

        return self._answer('list_tags', normalized, {'hop_base': self.grant.hop_base}, [], build, len(page),
                            truncated=cut and offset + len(page) >= len(tags))


# -- parsing ------------------------------------------------------------------

def _failed(result: GitResult) -> bool:
    # A process stopped for exceeding the raw-output limit exits non-zero by
    # design; its output is kept and marked truncated.
    return result.returncode != 0 and not result.stdout_truncated


def _failure(subcommand: str, result: GitResult) -> _Refused:
    stderr = result.stderr
    if (b'lazy fetching disabled' in stderr or b'promisor remote' in stderr
            or b'could not get object info' in stderr):
        return _Refused(MISSING_OBJECT, 'an object this answer needs is not in the object store '
                                        '(a partial clone does not fetch it): ' + _excerpt(stderr))
    return _Refused(GIT_FAILED, f'git {subcommand} failed (exit {result.returncode}): {_excerpt(stderr)}')


def _complete_lines(result: GitResult, separator: bytes) -> list[bytes]:
    """The separator-terminated records of the output; a record cut off by
    the raw-output limit is dropped."""
    items = result.stdout.split(separator)
    items.pop()  # after the last separator: empty, or an incomplete record
    return items


def _text_lines(result: GitResult) -> list[str]:
    lines = _decode(result.stdout).splitlines(keepends=True)
    if result.stdout_truncated and lines and not lines[-1].endswith('\n'):
        lines.pop()
    return lines


def _tree_entry(record: bytes, *, sized: bool) -> tuple[_Entry, int | None] | None:
    head, tab, path = record.partition(b'\t')
    fields = head.decode('ascii', 'replace').split(' ')
    if not tab or len(fields) != (4 if sized else 3):
        return None
    size = None
    if sized and fields[3].isdigit():
        size = int(fields[3])
    return _Entry(fields[0], fields[1], fields[2], _decode(path)), size


def _parse_commits(output: bytes, *, with_paths: bool, include_body: bool) -> list[dict]:
    """Commit records of ``log -z --format=_COMMIT_FORMAT`` output, with the
    ``--name-status -z`` entries when ``with_paths``. Incomplete trailing
    records are dropped."""
    tokens = output.split(b'\0')
    records: list[dict] = []
    index = 0
    while index + _COMMIT_FIELDS <= len(tokens):
        fields = [_decode(token) for token in tokens[index:index + _COMMIT_FIELDS]]
        if not _FULL_ID.fullmatch(fields[0]):
            break
        index += _COMMIT_FIELDS
        record: dict = {
            'id': fields[0],
            'parents': fields[1].split(),
            'author': {'name': fields[2], 'email': fields[3], 'date': fields[4]},
            'committer': {'name': fields[5], 'email': fields[6], 'date': fields[7]},
            'subject': fields[8],
        }
        if include_body:
            record['body'] = fields[9]
        if with_paths:
            changed = []
            if index < len(tokens) and tokens[index].startswith(b'\n'):
                tokens[index] = tokens[index][1:]
                while index + 1 < len(tokens) and _STATUS.fullmatch(_decode(tokens[index])):
                    changed.append({'status': _decode(tokens[index]), 'path': _decode(tokens[index + 1])})
                    index += 2
            record['paths'] = changed
        records.append(record)
    return records


_BLAME_HEADER = re.compile(rb'([0-9a-f]{40}|[0-9a-f]{64}) (\d+) (\d+)(?: \d+)?')


def _parse_blame(output: bytes) -> list[dict]:
    lines: list[dict] = []
    current: tuple[str, int, int] | None = None
    for line in output.split(b'\n'):
        if current is None:
            match = _BLAME_HEADER.fullmatch(line)
            if match:
                current = (match.group(1).decode('ascii'), int(match.group(2)), int(match.group(3)))
        elif line.startswith(b'\t'):
            commit, original, final = current
            lines.append({'line': final, 'commit': commit, 'original_line': original,
                          'content': _decode(line[1:])})
            current = None
    return lines


# -- start --------------------------------------------------------------------

def _find_executable(name: str) -> str | None:
    found = shutil.which(name, path=_EXECUTABLE_SEARCH_PATH)
    return os.path.realpath(found) if found else None


def _system_view_roots() -> tuple[PurePosixPath, ...]:
    """The generated system view's directory roots (``/usr`` and the ``/bin``
    family), where the Git executable must lie to exist inside the view."""
    return tuple(path for path in execution_boundary.generated_system_view_paths()
                 if str(path) not in ('/dev', '/proc', '/tmp') and not str(path).startswith('/etc/'))


def _inside(path: PurePosixPath, root: PurePosixPath) -> bool:
    return path == root or root in path.parents


def _start_view(grant: GitReadGrant) -> GitView:
    bwrap = _find_executable('bwrap')
    if bwrap is None:
        raise GitReadStartRefused(CONFINEMENT_UNAVAILABLE,
                                  f'bwrap is not found in {_EXECUTABLE_SEARCH_PATH}; Git reads run only confined')
    git = _find_executable('git')
    if git is None or not any(_inside(PurePosixPath(git), root) for root in _system_view_roots()):
        raise GitReadStartRefused(GIT_UNAVAILABLE,
                                  'git is not found in the generated system view '
                                  f'(searched {_EXECUTABLE_SEARCH_PATH})')
    git_dir, common_dir = PurePosixPath(grant.git_dir), PurePosixPath(grant.common_dir)
    for value in (grant.git_dir, grant.common_dir):
        if os.path.realpath(value) != value or not os.path.isdir(value):
            raise GitReadStartRefused(INVALID_GRANT, f'{value} is not an existing real directory')
    if not _inside(git_dir, common_dir):
        raise GitReadStartRefused(INVALID_GRANT, 'the Git directory does not lie inside the common Git directory')
    for generated in execution_boundary.generated_system_view_paths():
        if _inside(common_dir, generated) or _inside(generated, common_dir):
            raise GitReadStartRefused(INVALID_GRANT,
                                      f'the common Git directory overlaps the Git view\'s own {generated}')
    return GitView(bwrap=bwrap, git=git, git_dir=grant.git_dir, common_dir=grant.common_dir)


def _check_call_log(path: str) -> None:
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode):
            raise OSError('not a regular file')
        descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC)
        os.close(descriptor)
    except OSError as error:
        raise GitReadStartRefused(CALL_LOG_UNAVAILABLE,
                                  f'the call log {path} does not exist as an appendable regular file: {error}') \
            from None


def _check_alternates(common_dir: str) -> None:
    alternates = Path(common_dir) / 'objects' / 'info' / 'alternates'
    try:
        content = alternates.read_bytes()
    except FileNotFoundError:
        return
    except OSError as error:
        raise GitReadStartRefused(ALTERNATES_PRESENT, f'cannot read {alternates}: {error}') from None
    if content.strip():
        raise GitReadStartRefused(ALTERNATES_PRESENT,
                                  'the repository borrows objects through alternates, which the Git view '
                                  'does not contain')


def _start_git(view: GitView, *args: str) -> GitResult:
    try:
        return _run_git(view, args)
    except _Refused as refused:
        raise GitReadStartRefused(refused.code, refused.message) from None


def start(grant: GitReadGrant) -> GitReader:
    """Run the start checks and return a reader, or refuse by name
    (`GitReadStartRefused`). Every Git process of the checks runs confined."""
    if not isinstance(grant, GitReadGrant):
        raise GitReadStartRefused(INVALID_GRANT, 'a GitReadGrant is required')
    view = _start_view(grant)
    _check_call_log(grant.call_log)
    _check_alternates(grant.common_dir)
    # Every process passes `--no-lazy-fetch`, so this first one runs the
    # option itself rather than trusting the version number alone.
    version = _start_git(view, 'version')
    if version.returncode != 0:
        if b'no-lazy-fetch' in version.stderr:
            raise GitReadStartRefused(NO_LAZY_FETCH_UNSUPPORTED,
                                      'git does not accept --no-lazy-fetch: ' + _excerpt(version.stderr))
        raise GitReadStartRefused(GIT_FAILED, 'git version failed: ' + _excerpt(version.stderr))
    version_text = _decode(version.stdout).strip()
    match = re.match(r'git version (\d+)\.(\d+)', version_text)
    if match is None or (int(match.group(1)), int(match.group(2))) < MINIMUM_GIT_VERSION:
        raise GitReadStartRefused(GIT_TOO_OLD, f'{version_text[:100]!r} is older than '
                                               f'{".".join(map(str, MINIMUM_GIT_VERSION))}')
    facts = _start_git(view, 'rev-parse', '--absolute-git-dir', '--path-format=absolute', '--git-common-dir',
                       '--show-object-format')
    lines = _decode(facts.stdout).splitlines()
    if facts.returncode != 0 or len(lines) != 3:
        raise GitReadStartRefused(ASSOCIATION_MISMATCH, 'the grant\'s Git directory is not readable as a Git '
                                                        'directory: ' + _excerpt(facts.stderr))
    if (lines[0], lines[1]) != (grant.git_dir, grant.common_dir):
        raise GitReadStartRefused(ASSOCIATION_MISMATCH,
                                  'Git reports a different Git or common directory than the grant')
    object_format = lines[2]
    if object_format not in ('sha1', 'sha256') or len(grant.hop_base) != (40 if object_format == 'sha1' else 64) \
            or len(grant.run_baseline) != len(grant.hop_base):
        raise GitReadStartRefused(INVALID_GRANT, f'the grant\'s commit IDs do not match the {object_format} '
                                                 'object format')
    head = _start_git(view, 'rev-parse', '--verify', '--quiet', '--end-of-options', 'HEAD^{commit}')
    if head.returncode != 0 or _decode(head.stdout).strip() != grant.hop_base:
        raise GitReadStartRefused(HEAD_MISMATCH, 'the worktree\'s HEAD is not the Hop base')
    branch = _start_git(view, 'symbolic-ref', '--quiet', 'HEAD')
    reference = _decode(branch.stdout).strip()
    if branch.returncode == 0 and reference.startswith('refs/heads/'):
        run_branch: str | None = reference[len('refs/heads/'):]
    elif branch.returncode in (0, 1):
        run_branch = None  # detached
    else:
        raise GitReadStartRefused(GIT_FAILED, 'git symbolic-ref failed: ' + _excerpt(branch.stderr))
    return GitReader(grant, view, git_version=version_text[len('git version '):], object_format=object_format,
                     run_branch=run_branch)
