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

The module had two parts, and the transport and MCP framing -- the call-log
writer, the channel socket, line framing, JSON-RPC decoding and encoding, the
start line and the relay -- were plain functions free of Git, so that "a
later extraction is a move, not a rewrite". Slice GM-S1 of
FTR-WFC-MCP-SHARED-SIDECAR-REFACTORING made that move: they live in
`mcp_sidecar_common` and stay importable from here under their own names (the
re-export below), which is what every caller and test knows them by. What
remains here is the Git read service -- `GitReadServer`, the tool schemas,
the endpoint and `main` -- on them and on the core's `GitReader`. There is no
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
import threading
import time
from typing import Callable, Mapping

from . import git_read
from .implementation_identity import VERSION

# Re-exported, not reimplemented: the Git-free transport and MCP framing this
# module used to define now live in `mcp_sidecar_common`, so the sidecars
# share the one implementation (see this module's docstring). Every name
# earlier callers and tests imported from here stays importable from here;
# code that needs to *patch* one of them must patch it on
# ``workflow_coordinator.mcp_sidecar_common``, where the code that calls it
# lives.
from .mcp_sidecar_common import (  # noqa: F401
    CLIENT_TEXT_CHARS,
    EXIT_GRACE_SECONDS,
    FATAL_MESSAGE_CHARS,
    INVALID_PARAMS,
    INVALID_REQUEST,
    LATEST_PROTOCOL_VERSION,
    LOG_LOCK_WAIT_SECONDS,
    LOG_UNAVAILABLE,
    MAX_CONNECTIONS,
    METHOD_NOT_FOUND,
    NOT_INITIALIZED,
    PARSE_ERROR,
    PROTOCOL_VERSIONS,
    READY_LINE,
    RELAY_INTERPRETER,
    RELAY_NAME,
    RELAY_SOURCE,
    SOCKET_NAME,
    START_LINE_BYTES,
    CallLog,
    ChannelSocket,
    FrameTooLong,
    Incoming,
    SidecarEndpoint,
    StartLineError,
    bind_channel_socket,
    bounded_text,
    decode_message,
    encode_line,
    error_response,
    read_start_line,
    relay_argv,
    relay_source,
    response,
    take_line,
    valid_text,
    write_relay,
)


# -- fixed names -------------------------------------------------------------

SERVER_NAME = 'wfc_git'

_RECEIVE_BYTES = 65536


# -- the provider registration (S3) -------------------------------------------

PROVIDER_CALL_TIMEOUT_SECONDS = 20
"""The providers' own per-call timeout for the server (Claude's server entry
``timeout``, Codex's ``tool_timeout_sec`` and ``startup_timeout_sec``): the
backstop above the core's 15 s wall clock (MD-13; observed enforced, OP-2a,
OP-4b)."""


@dataclass(frozen=True)
class GitReadEndpoint(SidecarEndpoint):
    """What a provider adapter needs to register this invocation's sidecar:
    the server name, the relay command and the tools the provider allows.
    An adapter holding one applies every launch change of the capability; an
    adapter without one launches exactly as before (S3, GR-13, GR-19). Set
    by the dispatch frame for a phase where the capability is active only.

    The shape is `mcp_sidecar_common.SidecarEndpoint`; the Git read sidecar's
    own facts are these defaults. Its Codex startup timeout is its per-call
    timeout, as it has always been."""

    channel: str
    server: str = SERVER_NAME
    tools: tuple[str, ...] = git_read.TOOLS
    timeout_seconds: int = PROVIDER_CALL_TIMEOUT_SECONDS
    startup_timeout_seconds: int = PROVIDER_CALL_TIMEOUT_SECONDS

    relay_name = RELAY_NAME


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
            # Count first: the client's end of file must imply the counted refusal.
            self._refused_connections += 1
            connection.close()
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
