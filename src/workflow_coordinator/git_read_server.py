"""The Git read sidecar: one process per provider invocation that serves the
Git read core's tools over a minimal MCP subset on a Unix socket in the
invocation's provider channel.

S2 of FTR-WFC-GIT-READ-MCP-SIDECAR (design: ``docs/warm_storage/
post-beta-planning/git-read-mcp-sidecar/architecture-and-design.adoc``,
sections "Lifecycle in the dispatch frame", "The MCP subset the sidecar
speaks" and "Provenance, Evidence and the call log"). The dispatch frame's
``operator._GitReadScope`` (S3) starts it for each provider invocation of a
phase where the capability is active, and the provider adapters register it
through `GitReadEndpoint`.

Process interface (the seam to S3):

* Command line ``python -B -m workflow_coordinator.git_read_server``, no
  arguments. The first standard-input line is the start record
  (`encode_start`): the grant, including the call-log path, and the provider
  channel. Standard input then stays open as the *lifeline*; its end of file
  stops the sidecar within 2 s with an ``exit`` line.
* Exactly one ``ready`` line leaves on standard output, once the socket
  listens and the call log is open; standard output is then closed. Standard
  error is never written. After ``ready`` the sidecar writes to no pipe.
* Every record goes to the Coordinator-created call log, opened once with
  ``O_WRONLY|O_APPEND|O_NOFOLLOW`` and without ``O_CREAT``: ``connect``,
  ``initialize``, ``tools_listed``, ``call`` (each before its answer),
  ``budget_exhausted``, ``exit``, ``fatal``. A write that fails refuses that
  call and every later one as ``log_unavailable`` (fail closed); the sidecar
  writes nothing after it.

The module has two parts. The transport and MCP framing -- the call-log
writer, the channel socket, line framing, JSON-RPC decoding and encoding, the
start line and the relay -- are plain functions free of Git: a later
extraction is a move, not a rewrite. The Git read service (`GitReadServer`,
the tool schemas, `main`) uses them and the core's `GitReader`. There is no
registry, plugin type or generic service layer (MD-15).
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
import hashlib
import json
import os
import selectors
import signal
import socket
import stat
import threading
import time
from typing import Callable, Mapping

from . import git_read
from .implementation_identity import VERSION


# -- fixed names and protocol facts ------------------------------------------

SOCKET_NAME = 'git-read.sock'
"""The sidecar's socket in the provider channel, bound and connected by this
relative name so the 108-byte ``sun_path`` limit never applies."""
RELAY_NAME = 'git-read-relay.py'
RELAY_INTERPRETER = '/usr/bin/python3'
"""The system interpreter of the generated system view that runs the relay."""
SERVER_NAME = 'wfc_git'

PROTOCOL_VERSIONS = ('2025-06-18', '2025-11-25')
"""Exactly the versions the providers offered in probe OP-5 (Codex, Claude)."""
LATEST_PROTOCOL_VERSION = '2025-11-25'

MAX_CONNECTIONS = 8
"""Accepted connections per invocation; a later one is closed and counted."""
CLIENT_TEXT_CHARS = 200
"""Bound of each client-supplied text in an ``initialize`` line."""
FATAL_MESSAGE_CHARS = 1_000
"""Bound of the message in a ``fatal`` line."""
START_LINE_BYTES = 64 * 1024
"""Bound of the start line on standard input."""

# Lifeline end of file to process exit stays below 2 s: the ``exit`` line
# waits at most this long for the call-log lock, the serving loop at most
# EXIT_GRACE_SECONDS to return before the process exits regardless (a Git
# process in its view dies with the sidecar, bwrap --die-with-parent).
LOG_LOCK_WAIT_SECONDS = 0.5
EXIT_GRACE_SECONDS = 1.0

READY_LINE = b'ready\n'
LOG_UNAVAILABLE = 'log_unavailable'
"""Reason code of a call refused because the call log cannot be written."""

# JSON-RPC error codes. NOT_INITIALIZED is in the range JSON-RPC leaves to
# implementations.
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
NOT_INITIALIZED = -32002

_RECEIVE_BYTES = 65536


# == Transport and MCP framing (no Git) ======================================

def bounded_text(text: str, limit: int) -> str:
    """``text`` cut to at most ``limit`` UTF-16 code units (never fewer than
    code points, so the bound holds however a client counts), marked when
    cut."""
    def size(value: str) -> int:
        return len(value.encode('utf-16-le', 'surrogatepass')) // 2

    if size(text) <= limit:
        return text
    suffix = ' [truncated]'
    keep = max(0, limit - len(suffix))
    while size(text[:keep]) > keep:
        keep -= 1
    return text[:keep] + suffix


def valid_text(text: str) -> str:
    """``text`` with every lone surrogate replaced, so it encodes as UTF-8
    and any client can parse it; the length is unchanged."""
    return text.encode('utf-8', 'replace').decode('utf-8')


def encode_line(value: object) -> bytes:
    """One JSON value as one UTF-8 line. A lone surrogate in a client-supplied
    string (an echoed request ID) falls back to ASCII escapes instead of
    failing."""
    try:
        return (json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    except UnicodeEncodeError:
        return (json.dumps(value, ensure_ascii=True, separators=(',', ':')) + '\n').encode('ascii')


class CallLog:
    """The append-only writer of the Coordinator-created call log.

    Each record is one line written with one ``write``; nothing is buffered,
    so a line is in the file before the caller continues. A failed or short
    write makes the log unavailable for good: the caller then refuses every
    call, and nothing more is written (a short write can leave an incomplete
    last line without a newline). After `close` nothing is written either."""

    def __init__(self, fd: int, identity: Mapping[str, str]) -> None:
        self._fd = fd
        self._identity = dict(identity)
        self.lock = threading.Lock()
        self.available = True
        self.closed = False

    @staticmethod
    def open(path: str) -> int:
        """The descriptor of the existing regular file ``path``, opened once
        for appending, never created and never through a symlink."""
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise OSError(f'the call log {path} is not a regular file')
        return fd

    def write(self, kind: str, **values: object) -> bool:
        with self.lock:
            return self.write_locked(kind, **values)

    def write_locked(self, kind: str, **values: object) -> bool:
        """`write` for a caller that holds `lock`."""
        if self.closed or not self.available:
            return False
        line = encode_line({'kind': kind, **self._identity, **values})
        try:
            written = os.write(self._fd, line)
        except OSError:
            written = -1
        if written != len(line):
            self.available = False
            return False
        return True


@dataclass
class ChannelSocket:
    """The listening socket in the provider channel and what removing its
    name safely needs: the channel's directory descriptor, the socket file's
    identity and its name in the channel."""

    listener: socket.socket
    channel_fd: int
    identity: tuple[int, int]
    name: str = SOCKET_NAME

    def remove(self) -> None:
        """Unlink the socket name if it is still this socket's; anything an
        agent put in its place in a writable channel stays."""
        try:
            info = os.stat(self.name, dir_fd=self.channel_fd, follow_symlinks=False)
            if (info.st_dev, info.st_ino) == self.identity:
                os.unlink(self.name, dir_fd=self.channel_fd)
        except OSError:
            pass


def bind_channel_socket(channel: str, name: str = SOCKET_NAME) -> ChannelSocket:
    """Bind and listen on ``name`` (default `SOCKET_NAME`) in ``channel``,
    mode ``0600``, by the relative name from inside the channel, whatever
    the channel path's length. The working directory is restored afterwards.
    An existing name refuses (the channel is per invocation and never
    reused)."""
    channel_fd = os.open(channel, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        previous = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        mask = os.umask(0o177)
        try:
            os.fchdir(channel_fd)
            listener.bind(name)
        finally:
            os.umask(mask)
            os.fchdir(previous)
            os.close(previous)
        info = os.stat(name, dir_fd=channel_fd, follow_symlinks=False)
        if not stat.S_ISSOCK(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
            raise OSError(f'the socket {name} in the channel is not a mode 0600 socket')
        listener.listen(MAX_CONNECTIONS)
        listener.setblocking(False)
    except BaseException:
        listener.close()
        os.close(channel_fd)
        raise
    return ChannelSocket(listener, channel_fd, (info.st_dev, info.st_ino), name)


class FrameTooLong(Exception):
    """A request line exceeds the request-line limit."""


def take_line(buffer: bytearray, limit: int) -> bytes | None:
    """Remove and return the first complete line of ``buffer`` without its
    newline, or None while it is incomplete. A line of more than ``limit``
    bytes raises `FrameTooLong` as soon as that is certain."""
    end = buffer.find(b'\n')
    if end < 0:
        if len(buffer) > limit:
            raise FrameTooLong
        return None
    if end > limit:
        raise FrameTooLong
    line = bytes(buffer[:end])
    del buffer[:end + 1]
    return line


@dataclass(frozen=True)
class Incoming:
    """One decoded JSON-RPC line: a ``request`` (with ``id``), a
    ``notification``, an ``ignored`` line (blank, or a client's response --
    the server sends no requests) or an ``invalid`` one with its error."""

    kind: str
    id: object = None
    method: str = ''
    params: object = None
    error: tuple[int, str] | None = None


def decode_message(line: bytes) -> Incoming:
    """Decode one line strictly: UTF-8, one JSON object, ``jsonrpc`` "2.0",
    a string method, an ID that is a string or an integer. No batches."""
    if not line.strip():
        return Incoming('ignored')
    try:
        message = json.loads(line.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return Incoming('invalid', error=(PARSE_ERROR, 'parse error: a line must be one JSON value in UTF-8'))
    if isinstance(message, list):
        return Incoming('invalid', error=(INVALID_REQUEST, 'batches are not supported'))
    if not isinstance(message, dict):
        return Incoming('invalid', error=(INVALID_REQUEST, 'a message must be a JSON object'))
    has_id = 'id' in message
    identifier = message.get('id')
    valid_id = has_id and isinstance(identifier, (str, int)) and not isinstance(identifier, bool)
    reply_id = identifier if valid_id else None
    if message.get('jsonrpc') != '2.0':
        return Incoming('invalid', id=reply_id, error=(INVALID_REQUEST, 'jsonrpc must be "2.0"'))
    if 'method' not in message:
        if has_id and ('result' in message or 'error' in message):
            return Incoming('ignored')
        return Incoming('invalid', id=reply_id, error=(INVALID_REQUEST, 'a request needs a method'))
    method = message['method']
    if not isinstance(method, str):
        return Incoming('invalid', id=reply_id, error=(INVALID_REQUEST, 'method must be a string'))
    if not has_id:
        return Incoming('notification', method=method, params=message.get('params'))
    if not valid_id:
        return Incoming('invalid', error=(INVALID_REQUEST, 'id must be a string or an integer'))
    return Incoming('request', id=identifier, method=method, params=message.get('params'))


def response(identifier: object, result: object) -> bytes:
    return encode_line({'jsonrpc': '2.0', 'id': identifier, 'result': result})


def error_response(identifier: object, code: int, message: str) -> bytes:
    return encode_line({'jsonrpc': '2.0', 'id': identifier, 'error': {'code': code, 'message': message}})


class StartLineError(Exception):
    """The start line is missing, too long or malformed."""


def read_start_line(fd: int) -> bytes:
    """The first line of ``fd`` (at most `START_LINE_BYTES`), read without a
    buffer; anything after it is left to the lifeline reader."""
    data = bytearray()
    while True:
        end = data.find(b'\n')
        if end >= 0:
            return bytes(data[:end])
        if len(data) > START_LINE_BYTES:
            raise StartLineError('the start line is too long')
        chunk = os.read(fd, 4096)
        if not chunk:
            raise StartLineError('standard input ended before the start line')
        data += chunk


# The relay runs inside the agent's view under the system interpreter
# (`relay_argv`): Python 3.6 or later, standard library only, isolated mode
# (no script directory, environment or site packages on its path). It copies
# bytes and holds no authority; an agent that kills it only loses its own
# access. `relay_source` substitutes the socket name it connects to.
_RELAY_TEMPLATE = '''\
"""WFC Git read relay: copies bytes between standard input and output and
the Git read sidecar's socket in the provider channel given as the only
argument. It parses nothing. Written by workflow_coordinator.git_read_server."""
import os
import socket
import sys
import threading


def copy_in(connection):
    try:
        while True:
            data = os.read(0, 65536)
            if not data:
                break
            connection.sendall(data)
    except OSError:
        pass
    try:
        connection.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def main():
    if len(sys.argv) != 2:
        return 2
    try:
        os.chdir(sys.argv[1])
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.connect(@SOCKET_NAME@)
    except OSError:
        return 1
    thread = threading.Thread(target=copy_in, args=(connection,))
    thread.daemon = True
    thread.start()
    try:
        while True:
            data = connection.recv(65536)
            if not data:
                return 0
            view = memoryview(data)
            while view:
                view = view[os.write(1, view):]
    except OSError:
        return 1


if __name__ == '__main__':
    sys.exit(main())
'''


def relay_source(socket_name: str) -> str:
    """The relay's source, connecting to ``socket_name`` in the channel."""
    return _RELAY_TEMPLATE.replace('@SOCKET_NAME@', repr(socket_name))


RELAY_SOURCE = relay_source(SOCKET_NAME)


def write_relay(channel: str, name: str = RELAY_NAME, source: str = RELAY_SOURCE) -> str:
    """Write ``source`` (default `RELAY_SOURCE`) into ``channel`` as ``name``
    (default `RELAY_NAME`; mode ``0600``, a new file, never through a
    symlink) and return its path."""
    channel_fd = os.open(channel, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600,
                     dir_fd=channel_fd)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(source.encode('utf-8'))
    finally:
        os.close(channel_fd)
    return os.path.join(channel, name)


def relay_argv(channel: str, name: str = RELAY_NAME) -> list[str]:
    """The command a provider runs inside the view as its stdio MCP server:
    the relay ``name`` (default `RELAY_NAME`) in ``channel``."""
    return [RELAY_INTERPRETER, '-I', '-S', '-B', os.path.join(channel, name), channel]


# -- the provider registration (S3) -------------------------------------------

PROVIDER_CALL_TIMEOUT_SECONDS = 20
"""The providers' own per-call timeout for the server (Claude's server entry
``timeout``, Codex's ``tool_timeout_sec`` and ``startup_timeout_sec``): the
backstop above the core's 15 s wall clock (MD-13; observed enforced, OP-2a,
OP-4b)."""


@dataclass(frozen=True)
class GitReadEndpoint:
    """What a provider adapter needs to register this invocation's sidecar:
    the server name, the relay command and the tools the provider allows.
    An adapter holding one applies every launch change of the capability; an
    adapter without one launches exactly as before (S3, GR-13, GR-19). Set
    by the dispatch frame for a phase where the capability is active only."""

    channel: str
    server: str = SERVER_NAME
    tools: tuple[str, ...] = git_read.TOOLS
    timeout_seconds: int = PROVIDER_CALL_TIMEOUT_SECONDS

    @property
    def command(self) -> str:
        return RELAY_INTERPRETER

    @property
    def args(self) -> tuple[str, ...]:
        return tuple(relay_argv(self.channel)[1:])

    def tool_names(self) -> tuple[str, ...]:
        """The provider-side tool names (``mcp__<server>__<tool>``), the
        allow-list of Claude; a second gate, never the enforcement (T14)."""
        return tuple(f'mcp__{self.server}__{tool}' for tool in self.tools)


# == The Git read service =====================================================

_TOOL_DESCRIPTIONS: Mapping[str, str] = {
    'context': 'The facts of this grant: repository, Run, Hop, invocation and phase, the Hop base and the Run '
               'baseline as full commit IDs, the Run branch, the object format, the Git version, the tools '
               'and their limits.',
    'diff': 'The difference between two authorized revisions (from, to) as a unified patch, name_status or '
            'stat, optionally for literal paths; renames are not detected.',
    'log': 'Commits reachable from revision, optionally excluding those reachable from exclude and limited '
           'to literal paths: full ID, parents, author, committer, subject, optionally body and changed '
           'paths. Paged: pass next_skip as skip.',
    'show_commit': 'One authorized commit: metadata, body, the paths changed against its first parent and, '
                   'with include_patch, the patch.',
    'read_file': 'The content of a file at an authorized revision by line range, with blob ID, mode and '
                 'size; binary content is reported as such, a symlink as its link text, a submodule is '
                 'refused. Paged: pass next_start_line as start_line.',
    'list_tree': "Entries (path, mode, type, ID, size) of a directory at an authorized revision (path '' "
                 'is the root), optionally recursive. Paged: pass next_offset as offset.',
    'blame': 'The commit and original line number of each line in a line range of a file at an authorized '
             'revision, with author and subject per commit.',
    'list_tags': 'Tags whose target commit is in the authorized history, with the tag object ID and the '
                 'commit ID. Paged: pass next_offset as offset.',
}

_TOOL_DESCRIPTION_SUFFIX = (
    ' Revisions are HOP_BASE, RUN_BASELINE, 7 to 64 lowercase hexadecimal characters of a commit ID, or '
    'tag:<name>; only the Hop base and its ancestors are readable, never the worktree or the index. An '
    'answer is one JSON object with provenance (repository, invocation, resolved full commit IDs, paths), '
    'truncated and data; a refusal is a tool error with a stable reason code.'
)

_PARAMETER_DESCRIPTIONS: Mapping[str, str] = {
    'from': 'The older revision.',
    'to': 'The newer revision.',
    'revision': 'The revision.',
    'exclude': 'Leave out commits reachable from this revision.',
    'path': 'A literal path relative to the repository root.',
    'paths': 'Literal paths relative to the repository root (no pattern matching).',
    'format': 'The form of the difference.',
    'context_lines': 'Unified-diff context lines.',
    'max_count': 'Commits per page.',
    'skip': 'Commits to skip (the previous page\'s next_skip).',
    'include_body': 'Include each commit message body.',
    'include_paths': 'Include the changed paths of each commit.',
    'include_patch': 'Include the patch against the first parent.',
    'start_line': 'The first line, counted from 1.',
    'line_count': 'The number of lines.',
    'recursive': 'List the whole subtree.',
    'offset': 'Entries to skip (the previous page\'s next_offset).',
    'limit': 'Entries per page.',
}


def _parameter_schema(name: str, parameter) -> dict:
    limits = git_read.LIMITS
    kind = parameter.kind
    schema: dict = {}
    if kind in ('revision', 'path', 'tree_path', 'choice'):
        schema['type'] = 'string'
    elif kind == 'paths':
        schema.update(type='array', items={'type': 'string'}, maxItems=limits.paths_per_call)
    elif kind == 'int':
        schema.update(type='integer', minimum=parameter.minimum, maximum=parameter.maximum)
    elif kind == 'bool':
        schema['type'] = 'boolean'
    else:  # pragma: no cover - the core's parameter kinds are closed
        raise ValueError(f'unknown parameter kind {kind}')
    if kind == 'choice':
        schema['enum'] = list(parameter.choices)
    if kind == 'path':
        schema['minLength'] = 1
    default = parameter.default
    if default is not git_read._REQUIRED and default is not None:
        schema['default'] = list(default) if isinstance(default, tuple) else default
    schema['description'] = _PARAMETER_DESCRIPTIONS[name]
    return schema


def tool_definitions() -> list[dict]:
    """The ``tools/list`` entries: the core's eight tools with closed input
    schemas built from the core's own parameter table, so the schema and the
    validation cannot disagree. No tool carries
    ``_meta["anthropic/maxResultSizeChars"]`` or any other ``_meta`` (GR-18)."""
    tools = []
    for tool in git_read.TOOLS:
        parameters = git_read._parameters(tool)
        schema: dict = {
            'type': 'object',
            'properties': {name: _parameter_schema(name, parameter) for name, parameter in parameters.items()},
            'additionalProperties': False,
        }
        required = [name for name, parameter in parameters.items() if parameter.default is git_read._REQUIRED]
        if required:
            schema['required'] = required
        tools.append({'name': tool, 'description': _TOOL_DESCRIPTIONS[tool] + _TOOL_DESCRIPTION_SUFFIX,
                      'inputSchema': schema})
    return tools


def tool_error_text(code: str, message: str) -> str:
    """The text of a refused call: the reason code, then the message, within
    the error-text cap (GR-18)."""
    return bounded_text(valid_text(f'{code}: {message}'), git_read.LIMITS.error_chars)


def _tool_result(text: str, is_error: bool) -> dict:
    return {'content': [{'type': 'text', 'text': text}], 'isError': is_error}


_LOG_UNAVAILABLE_TEXT = (LOG_UNAVAILABLE + ': the call log cannot be written, so no further call is answered '
                         'in this invocation')

# Refusal codes that are failures rather than refusals of the request.
_ERROR_CODES = frozenset({git_read.GIT_FAILED, git_read.CONFINEMENT_UNAVAILABLE})


class _RequestError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(code, message)
        self.code = code
        self.message = message


@dataclass
class _Session:
    """What one connection has done; a new connection starts afresh."""

    initialized: bool = False
    notified: bool = False
    listed: bool = False
    buffer: bytearray = field(default_factory=bytearray)


class GitReadServer:
    """Serves one client at a time on the channel socket, sequentially, with
    the reader's per-Hop budgets, recording to the call log before answering.

    `run` returns the exit status: 0 after the lifeline ended, 1 after an
    unexpected exception (recorded as one ``fatal`` line)."""

    def __init__(self, reader: git_read.GitReader, log: CallLog, channel_socket: ChannelSocket, *,
                 force_exit: Callable[[int], object] = os._exit) -> None:
        self._reader = reader
        self._log = log
        self._socket = channel_socket
        self._force_exit = force_exit
        self._connection: socket.socket | None = None
        self._session = _Session()
        self._accepted = 0
        self._refused_connections = 0
        self._sequence = 0
        self._budget_logged = False
        self._refused_after_budget = 0
        self._stop_lock = threading.Lock()
        self._returned = threading.Event()

    # ---- lifecycle ----

    def run(self, lifeline_fd: int) -> int:
        wake_read, wake_write = os.pipe()
        threading.Thread(target=self._watch_lifeline, args=(lifeline_fd, wake_write), daemon=True).start()
        try:
            self._serve(wake_read)
            status = 0
        except Exception as error:  # every unexpected failure ends as one bounded fatal line
            self._stop('fatal', exception=type(error).__name__,
                       message=bounded_text(valid_text(str(error)), FATAL_MESSAGE_CHARS))
            status = 1
        finally:
            self._returned.set()
            if self._connection is not None:
                self._connection.close()
            self._socket.listener.close()
            os.close(wake_read)
        return status

    def _watch_lifeline(self, lifeline_fd: int, wake_fd: int) -> None:
        """Wait for the lifeline's end of file, record ``exit``, wake the
        serving loop and, should it be inside a call, end the process after
        `EXIT_GRACE_SECONDS`."""
        while True:
            try:
                if not os.read(lifeline_fd, 4096):
                    break
            except OSError:
                break
        self._stop('exit')
        try:
            os.write(wake_fd, b'x')
        except OSError:
            pass  # the serving loop has already returned
        finally:
            os.close(wake_fd)
        if not self._returned.wait(EXIT_GRACE_SECONDS):
            self._force_exit(0)

    def _stop(self, kind: str, **values: object) -> None:
        """Write the one terminal line (``exit`` with the counts, or ``fatal``
        with ``values``), close the log and remove the socket name; the first
        caller wins. Under the log lock the count of ``call`` lines is exact."""
        if not self._stop_lock.acquire(blocking=False):
            return
        acquired = self._log.lock.acquire(timeout=LOG_LOCK_WAIT_SECONDS)
        try:
            if acquired:
                if kind == 'exit':
                    values = {'calls': self._sequence, 'refused_after_budget': self._refused_after_budget,
                              'refused_connections': self._refused_connections}
                self._log.write_locked(kind, **values)
            self._log.closed = True
        finally:
            if acquired:
                self._log.lock.release()
        self._socket.remove()

    # ---- connections ----

    def _serve(self, wake_fd: int) -> None:
        # Within one wake-up the open connection goes first: a client that
        # closed and reconnected (a provider's reconnection) has its end of
        # file handled before its new connection is accepted.
        order = {'wake': 0, 'connection': 1, 'listener': 2}
        with selectors.DefaultSelector() as selector:
            selector.register(wake_fd, selectors.EVENT_READ, 'wake')
            selector.register(self._socket.listener, selectors.EVENT_READ, 'listener')
            while True:
                for key, _ in sorted(selector.select(), key=lambda item: order[item[0].data]):
                    if key.data == 'wake':
                        return
                    if key.data == 'listener':
                        self._accept(selector)
                    elif self._connection is not None:
                        self._receive(selector)

    def _accept(self, selector: selectors.BaseSelector) -> None:
        try:
            connection, _ = self._socket.listener.accept()
        except (BlockingIOError, InterruptedError, ConnectionAbortedError):
            return
        if self._connection is not None or self._accepted >= MAX_CONNECTIONS:
            connection.close()
            self._refused_connections += 1
            return
        connection.setblocking(True)
        self._accepted += 1
        self._connection = connection
        self._session = _Session()
        self._log.write('connect')
        selector.register(connection, selectors.EVENT_READ, 'connection')

    def _close(self, selector: selectors.BaseSelector) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            selector.unregister(connection)
            connection.close()

    def _send(self, selector: selectors.BaseSelector, data: bytes) -> bool:
        try:
            self._connection.sendall(data)
            return True
        except OSError:
            self._close(selector)
            return False

    def _receive(self, selector: selectors.BaseSelector) -> None:
        try:
            data = self._connection.recv(_RECEIVE_BYTES)
        except OSError:
            data = b''
        if not data:
            self._close(selector)
            return
        session = self._session
        session.buffer += data
        while self._connection is not None:
            try:
                line = take_line(session.buffer, git_read.LIMITS.request_line_bytes)
            except FrameTooLong:
                self._send(selector, error_response(
                    None, INVALID_REQUEST,
                    f'a request line exceeds {git_read.LIMITS.request_line_bytes} bytes; the connection is closed'))
                self._close(selector)
                return
            if line is None:
                return
            answer = self._handle(decode_message(line))
            if answer is not None and not self._send(selector, answer):
                return

    # ---- MCP methods ----

    def _handle(self, incoming: Incoming) -> bytes | None:
        if incoming.kind == 'ignored':
            return None
        if incoming.kind == 'invalid':
            return error_response(incoming.id, *incoming.error)
        if incoming.kind == 'notification':
            if incoming.method == 'notifications/initialized' and self._session.initialized:
                self._session.notified = True
            return None  # any other notification is ignored
        try:
            if incoming.method == 'initialize':
                result = self._initialize(incoming.params)
            elif incoming.method == 'ping':
                result = {}
            elif incoming.method == 'tools/list':
                result = self._list_tools(incoming.params)
            elif incoming.method == 'tools/call':
                result = self._call_tool(incoming.params)
            else:
                raise _RequestError(METHOD_NOT_FOUND, 'method not found')
        except _RequestError as error:
            return error_response(incoming.id, error.code, error.message)
        return response(incoming.id, result)

    def _initialize(self, params: object) -> dict:
        if self._session.initialized:
            raise _RequestError(INVALID_REQUEST, 'initialize was already answered on this connection')
        if not isinstance(params, dict) or not isinstance(params.get('protocolVersion'), str):
            raise _RequestError(INVALID_PARAMS, 'initialize needs params with a string protocolVersion')
        offered = params['protocolVersion']
        answered = offered if offered in PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
        client = params.get('clientInfo')
        client = client if isinstance(client, dict) else {}

        def client_text(name: str) -> str | None:
            value = client.get(name)
            return bounded_text(valid_text(value), CLIENT_TEXT_CHARS) if isinstance(value, str) else None

        self._log.write('initialize', offered_version=bounded_text(valid_text(offered), CLIENT_TEXT_CHARS),
                        answered_version=answered, client_name=client_text('name'),
                        client_version=client_text('version'))
        self._session.initialized = True
        return {'protocolVersion': answered, 'capabilities': {'tools': {}},
                'serverInfo': {'name': SERVER_NAME, 'version': VERSION}}

    def _list_tools(self, params: object) -> dict:
        if not self._session.initialized:
            raise _RequestError(NOT_INITIALIZED, 'the server has not answered initialize on this connection')
        if params is not None and not isinstance(params, dict):
            raise _RequestError(INVALID_PARAMS, 'tools/list params must be an object')
        tools = tool_definitions()
        if not self._session.listed:
            self._session.listed = True
            self._log.write('tools_listed', tools=len(tools), initialized_notification=self._session.notified)
        return {'tools': tools}

    def _call_tool(self, params: object) -> dict:
        if not self._session.initialized:
            raise _RequestError(NOT_INITIALIZED, 'the server has not answered initialize on this connection')
        if not isinstance(params, dict) or not isinstance(params.get('name'), str):
            raise _RequestError(INVALID_PARAMS, 'tools/call needs params with a string name')
        if not self._log.available or self._log.closed:
            return _tool_result(_LOG_UNAVAILABLE_TEXT, True)
        began = time.monotonic()
        result = self._reader.call(params['name'], params.get('arguments'))
        duration_ms = round((time.monotonic() - began) * 1000)
        if isinstance(result, git_read.GitReadRefusal) and result.code == git_read.BUDGET_EXHAUSTED:
            # One line when the budget is spent; later refusals are counted.
            self._refused_after_budget += 1
            if not self._budget_logged:
                if not self._log.write('budget_exhausted'):
                    return _tool_result(_LOG_UNAVAILABLE_TEXT, True)
                self._budget_logged = True
            return _tool_result(tool_error_text(result.code, result.message), True)
        text, is_error, outcome, code = self._content(result)
        encoded = text.encode('utf-8')
        with self._log.lock:
            logged = self._log.write_locked(
                'call', sequence=self._sequence + 1, tool=result.tool or None, arguments=dict(result.arguments),
                outcome=outcome, code=code, answered_bytes=len(encoded),
                answer_sha256=hashlib.sha256(encoded).hexdigest(), duration_ms=duration_ms)
            if logged:
                self._sequence += 1
        if not logged:
            return _tool_result(_LOG_UNAVAILABLE_TEXT, True)
        return _tool_result(text, is_error)

    @staticmethod
    def _content(result: git_read.GitReadResult) -> tuple[str, bool, str, str | None]:
        """(text, isError, outcome, code) of a core result; the caps are
        asserted on the text that is sent (GR-18)."""
        if isinstance(result, git_read.GitReadAnswer):
            text = valid_text(result.text)
            if git_read.text_size(text) <= git_read.LIMITS.answer_chars:
                return text, False, 'truncated' if result.truncated else 'ok', None
            code = git_read.OUTPUT_TRUNCATED
            message = f'the answer exceeds {git_read.LIMITS.answer_chars} characters; narrow the request'
        else:
            code, message = result.code, result.message
        outcome = ('timeout' if code == git_read.TIMEOUT else 'error' if code in _ERROR_CODES else 'refused')
        return tool_error_text(code, message), True, outcome, code


# -- the start record ---------------------------------------------------------

_GRANT_FIELDS = tuple(item.name for item in fields(git_read.GitReadGrant))


@dataclass(frozen=True)
class SidecarStart:
    """The first standard-input line: what the Coordinator hands over."""

    grant: git_read.GitReadGrant
    channel: str


def log_identity(grant: git_read.GitReadGrant) -> dict[str, str]:
    """The invocation identity every call-log line of the sidecar carries."""
    return {'run': grant.run_id, 'hop': grant.hop_id, 'invocation': grant.invocation_id}


def encode_start(grant: git_read.GitReadGrant, channel: str) -> bytes:
    """The start line the Coordinator writes (S3); `parse_start` reads it."""
    return encode_line({'grant': {name: getattr(grant, name) for name in _GRANT_FIELDS}, 'channel': channel})


def parse_start(line: bytes) -> SidecarStart:
    """The start record, completely validated; `StartLineError` or
    `git_read.GitReadStartRefused` otherwise."""
    try:
        record = json.loads(line.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise StartLineError('the start line is not one JSON value in UTF-8') from None
    if not isinstance(record, dict) or set(record) != {'grant', 'channel'}:
        raise StartLineError('the start line must hold exactly grant and channel')
    values, channel = record['grant'], record['channel']
    if not isinstance(values, dict) or set(values) != set(_GRANT_FIELDS):
        raise StartLineError('the grant must hold exactly the GitReadGrant fields')
    if (not isinstance(channel, str) or not channel.startswith('/') or channel == '/' or '\0' in channel
            or '\n' in channel or os.path.normpath(channel) != channel):
        raise StartLineError('the channel must be a normalized absolute path')
    return SidecarStart(git_read.GitReadGrant(**values), channel)


# -- the entry point ----------------------------------------------------------

def _to_devnull(fd: int) -> None:
    devnull = os.open(os.devnull, os.O_WRONLY | os.O_CLOEXEC)
    os.dup2(devnull, fd)
    os.close(devnull)


def main() -> int:
    """Start, serve until the lifeline ends, and return the exit status:
    0 graceful, 1 when the start failed or an unexpected exception ended the
    sidecar (with a ``fatal`` line whenever the call log could be opened)."""
    # A file-size limit makes a log write fail with EFBIG instead of killing
    # the process, so it is refused log_unavailable like any failed write.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    _to_devnull(2)
    try:
        start = parse_start(read_start_line(0))
        log = CallLog(CallLog.open(start.grant.call_log), log_identity(start.grant))
    except Exception:
        return 1  # nothing to record into
    try:
        reader = git_read.start(start.grant)
        channel_socket = bind_channel_socket(start.channel)
        try:
            os.write(1, READY_LINE)
            _to_devnull(1)
        except BaseException:
            channel_socket.remove()
            raise
    except Exception as error:
        message = f'{error.code}: {error.message}' if isinstance(error, git_read.GitReadStartRefused) else str(error)
        log.write('fatal', exception=type(error).__name__,
                  message=bounded_text(valid_text(message), FATAL_MESSAGE_CHARS))
        return 1
    return GitReadServer(reader, log, channel_socket).run(0)


if __name__ == '__main__':
    raise SystemExit(main())
