"""The retrieval sidecar: one process per provider invocation that serves the
retrieval core's six tools over the Git read sidecar's MCP subset on a Unix
socket in the invocation's provider channel.

Slice CX4a of FTR-WFC-CONTEXT-SCULPTING (design: ``docs/warm_storage/
post-beta-planning/cold-storage-retrieval/architecture-and-design.adoc``,
sections "The retrieval sidecar" -- tools, discovery, snapshot, call log --
and "Reuse of the Git sidecar's code, exactly"). The dispatch-frame scope
that starts it for an invocation (``_RetrievalScope``) and the provider
registration through `RetrievalEndpoint` are slice CX4b; until then nothing
in the product starts this module.

Process interface (the seam to CX4b), as the Git read sidecar's:

* Command line ``python -B -m workflow_coordinator.retrieval_server``, no
  arguments. The first standard-input line is the start record
  (`encode_start`): the `retrieval.RetrievalGrant` -- the call-log path and
  the served roots among its fields -- and the provider channel. Standard
  input then stays open as the *lifeline*; once the sidecar serves, its end
  of file stops it within 2 s with an ``exit`` line.
* The start opens the call log, runs the retrieval core's start (the Git read
  core's start checks, G-0, and the snapshot), writes one ``snapshot`` line,
  binds the socket and then writes exactly one ``ready`` line on standard
  output, which is closed at once. Standard error is never written. After
  ``ready`` the sidecar writes to no pipe.
* Every record goes to the Coordinator-created call log (``retrieval.jsonl``),
  opened once with ``O_WRONLY|O_APPEND|O_NOFOLLOW`` and without ``O_CREAT``:
  ``snapshot``, ``connect``, ``initialize``, ``tools_listed``, ``call`` (each
  before its answer), ``budget_exhausted``, ``exit``, ``fatal``. No line holds
  answer content (CS-MD-12). A write that fails refuses that call and every
  later one as ``log_unavailable`` (fail closed); the sidecar writes nothing
  after it.

The transport and MCP framing are imported from `git_read_server` as they
are (G-2 adds only name parameters there; since GM-S1 that module re-exports
them from `mcp_sidecar_common`, where they now live). The server class, the
tool schemas and the start record are parallel concrete code, not a shared
sidecar layer (CS-MD-7); the endpoint states this sidecar's own facts in the
one shape the adapters register (`mcp_sidecar_common.SidecarEndpoint`).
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

from . import git_read, git_read_server, retrieval
from .git_read_server import (
    CLIENT_TEXT_CHARS, EXIT_GRACE_SECONDS, FATAL_MESSAGE_CHARS, INVALID_PARAMS, INVALID_REQUEST,
    LATEST_PROTOCOL_VERSION, LOG_LOCK_WAIT_SECONDS, LOG_UNAVAILABLE, MAX_CONNECTIONS, METHOD_NOT_FOUND,
    NOT_INITIALIZED, PROTOCOL_VERSIONS, READY_LINE, CallLog, ChannelSocket, FrameTooLong, Incoming,
    SidecarEndpoint, StartLineError, bounded_text, decode_message, encode_line, error_response,
    read_start_line, response, take_line, valid_text,
)
from .implementation_identity import VERSION


# -- fixed names --------------------------------------------------------------

SOCKET_NAME = 'retrieval.sock'
"""The sidecar's socket in the provider channel, bound and connected by this
relative name, beside the Git read sidecar's ``git-read.sock``."""
RELAY_NAME = 'retrieval-relay.py'
SERVER_NAME = 'wfc_retrieval'
RELAY_SOURCE = git_read_server.relay_source(SOCKET_NAME)
"""The Git read sidecar's relay, connecting to `SOCKET_NAME` (G-2)."""
RELAY_INTERPRETER = git_read_server.RELAY_INTERPRETER
"""The system interpreter that runs the relay, the Git read sidecar's; named
here as well because this module's callers read it from here."""

_RECEIVE_BYTES = 65536


def bind_channel_socket(channel: str) -> ChannelSocket:
    """Bind and listen on `SOCKET_NAME` in ``channel`` (the Git read
    sidecar's binding, G-2)."""
    return git_read_server.bind_channel_socket(channel, SOCKET_NAME)


def write_relay(channel: str) -> str:
    """Write `RELAY_SOURCE` into ``channel`` as `RELAY_NAME` and return its
    path (the Git read sidecar's writer, G-2)."""
    return git_read_server.write_relay(channel, RELAY_NAME, RELAY_SOURCE)


def relay_argv(channel: str) -> list[str]:
    """The command a provider runs inside the view as this stdio MCP server."""
    return git_read_server.relay_argv(channel, RELAY_NAME)


# -- the provider registration (CX4b) -----------------------------------------

PROVIDER_CALL_TIMEOUT_SECONDS = 40
"""The providers' own per-call timeout for this server (Claude's server
entry ``timeout``, Codex's ``tool_timeout_sec``): above the core's 30 s
compute bound per request."""
PROVIDER_STARTUP_TIMEOUT_SECONDS = 20
"""Codex's ``startup_timeout_sec`` for this server; the snapshot is built
before the provider starts, so it does not count against it."""


@dataclass(frozen=True)
class RetrievalEndpoint(SidecarEndpoint):
    """What a provider adapter needs to register this invocation's retrieval
    sidecar: the server name, the relay command, the tools the provider
    allows and the provider-side timeouts. Set by the dispatch frame for a
    phase where retrieval is active only (CX4b).

    The shape is `mcp_sidecar_common.SidecarEndpoint`; this sidecar's own
    facts are these defaults and its own relay."""

    channel: str
    server: str = SERVER_NAME
    tools: tuple[str, ...] = retrieval.TOOLS
    timeout_seconds: int = PROVIDER_CALL_TIMEOUT_SECONDS
    startup_timeout_seconds: int = PROVIDER_STARTUP_TIMEOUT_SECONDS

    relay_name = RELAY_NAME


# == The retrieval service ====================================================

def _tool_descriptions() -> Mapping[str, str]:
    limits = retrieval.LIMITS
    return {
        'context': 'The technical facts of this grant: repository, Run, Hop, invocation and phase, the Hop base '
                   'as a full commit ID, the object format and the Git version, each served root with its object '
                   'ID and the sub-paths inside it that are not served because they are in the filesystem view, '
                   'entries and bytes per class, the Unicode version used for case folding, the tools and their '
                   'limits.',
        'list': 'Entries at or below a served path (default: every served root), sorted by path bytes: path, '
                'blob ID, size, class and the title of text documents. Paged: pass next_offset as offset.',
        'find': 'Metadata search: the entries whose path, title or section headings contain a literal query '
                f'of 1 to {limits.query_chars} characters, case-folded, optionally at or below one served path. '
                'Paged: pass next_offset as offset; the total is counted.',
        'search': f'Literal full-text search of 1 to {limits.query_chars} characters, case-folded or '
                  'case-sensitive, over the text entries at or below a served path (default: every served '
                  f'root); hits by path then line, each line at most {limits.excerpt_chars} characters with up '
                  f'to {limits.context_lines} context lines. Paged: pass next_offset as offset; the total is '
                  'counted.',
        'outline': 'One text document: its title, its headings (level, text, anchor, line) and its local links as '
                   'written (target, line). Continued: pass next_offset as offset.',
        'read': f'One text entry by line range (at most {limits.read_lines} lines per page) or by section (an '
                'anchor or an exact heading text, to the next heading of the same or a higher level). Paged: '
                'pass next_start_line as start_line.',
    }


_TOOL_DESCRIPTION_SUFFIX = (
    " This server serves committed repository content that is outside this Hop's filesystem view: the "
    'entries at the Hop base below the served roots that context lists, never the worktree or the index. An '
    'answer is one JSON object with provenance (repository, invocation, commit, served roots and, where it '
    'quotes text, the paths and blob IDs read), truncated and data; a refusal is a tool error with a stable '
    'reason code.'
)

_PARAMETER_DESCRIPTIONS: Mapping[str, str] = {
    'path': 'A literal path relative to the repository root, at or below a served root.',
    'query': 'The literal text, without a newline.',
    'section': 'The anchor or the exact text of one heading.',
    'case_sensitive': 'Match case exactly instead of case-folded.',
    'context_lines': 'Lines of context before and after each hit.',
    'offset': 'Records to skip (the previous page\'s next_offset).',
    'limit': 'Records per page.',
    'start_line': 'The first line, counted from 1 (the previous page\'s next_start_line).',
    'line_count': 'The number of lines.',
}


def _parameter_schema(name: str, parameter) -> dict:
    kind = parameter.kind
    schema: dict = {}
    if kind in ('path', 'query'):
        schema.update(type='string', minLength=1)
        if kind == 'query':
            schema['maxLength'] = retrieval.LIMITS.query_chars
    elif kind == 'int':
        schema.update(type='integer', minimum=parameter.minimum, maximum=parameter.maximum)
    elif kind == 'bool':
        schema['type'] = 'boolean'
    else:  # pragma: no cover - the core's parameter kinds are closed
        raise ValueError(f'unknown parameter kind {kind}')
    default = parameter.default
    if default is not retrieval._REQUIRED and default is not None:
        schema['default'] = default
    schema['description'] = _PARAMETER_DESCRIPTIONS[name]
    return schema


def tool_definitions() -> list[dict]:
    """The ``tools/list`` entries: the core's six tools with closed input
    schemas built from the core's own parameter table, so the schema and the
    validation cannot disagree. No tool carries any ``_meta``."""
    descriptions = _tool_descriptions()
    tools = []
    for tool in retrieval.TOOLS:
        parameters = retrieval._parameters(tool)
        schema: dict = {
            'type': 'object',
            'properties': {name: _parameter_schema(name, parameter) for name, parameter in parameters.items()},
            'additionalProperties': False,
        }
        required = [name for name, parameter in parameters.items() if parameter.default is retrieval._REQUIRED]
        if required:
            schema['required'] = required
        tools.append({'name': tool, 'description': descriptions[tool] + _TOOL_DESCRIPTION_SUFFIX,
                      'inputSchema': schema})
    return tools


def tool_error_text(code: str, message: str) -> str:
    """The text of a refused call: the reason code, then the message, within
    the error-text cap."""
    return bounded_text(valid_text(f'{code}: {message}'), retrieval.LIMITS.error_chars)


def _tool_result(text: str, is_error: bool) -> dict:
    return {'content': [{'type': 'text', 'text': text}], 'isError': is_error}


_LOG_UNAVAILABLE_TEXT = (LOG_UNAVAILABLE + ': the call log cannot be written, so no further call is answered '
                         'in this invocation')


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


@dataclass(frozen=True)
class _Content:
    """What a call answers and what its ``call`` line records about it."""

    text: str
    is_error: bool
    outcome: str
    code: str | None
    sources: list[dict]
    records: int


class RetrievalServer:
    """Serves one client at a time on the channel socket, sequentially, with
    the retriever's per-Hop budgets, recording to the call log before
    answering.

    `run` returns the exit status: 0 after the lifeline ended, 1 after an
    unexpected exception (recorded as one ``fatal`` line)."""

    def __init__(self, retriever: retrieval.Retriever, log: CallLog, channel_socket: ChannelSocket, *,
                 force_exit: Callable[[int], object] = os._exit) -> None:
        self._retriever = retriever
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
        limit = retrieval.LIMITS.request_line_bytes
        while self._connection is not None:
            try:
                line = take_line(session.buffer, limit)
            except FrameTooLong:
                self._send(selector, error_response(
                    None, INVALID_REQUEST, f'a request line exceeds {limit} bytes; the connection is closed'))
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
        result = self._retriever.call(params['name'], params.get('arguments'))
        duration_ms = round((time.monotonic() - began) * 1000)
        if isinstance(result, retrieval.RetrievalRefusal) and result.code == retrieval.BUDGET_EXHAUSTED:
            # One line when the budget is spent; later refusals are counted.
            self._refused_after_budget += 1
            if not self._budget_logged:
                if not self._log.write('budget_exhausted'):
                    return _tool_result(_LOG_UNAVAILABLE_TEXT, True)
                self._budget_logged = True
            return _tool_result(tool_error_text(result.code, result.message), True)
        content = self._content(result)
        encoded = content.text.encode('utf-8')
        with self._log.lock:
            logged = self._log.write_locked(
                'call', sequence=self._sequence + 1, tool=result.tool or None, arguments=dict(result.arguments),
                sources=content.sources, records=content.records, outcome=content.outcome, code=content.code,
                answered_bytes=len(encoded), answer_sha256=hashlib.sha256(encoded).hexdigest(),
                duration_ms=duration_ms)
            if logged:
                self._sequence += 1
        if not logged:
            return _tool_result(_LOG_UNAVAILABLE_TEXT, True)
        return _tool_result(content.text, content.is_error)

    @staticmethod
    def _content(result: retrieval.RetrievalResult) -> _Content:
        """The text sent for a core result and the metadata its ``call``
        line records: the (path, blob ID) pairs of the records it holds and
        their number -- never the answer itself. The caps are asserted on the
        text that is sent."""
        if isinstance(result, retrieval.RetrievalAnswer):
            text = valid_text(result.text)
            if git_read.text_size(text) <= retrieval.LIMITS.answer_chars:
                sources = [{'path': path, 'blob': blob} for path, blob in result.sources]
                return _Content(text, False, 'truncated' if result.truncated else 'ok', None, sources,
                                result.records)
            code = retrieval.OUTPUT_TRUNCATED
            message = f'the answer exceeds {retrieval.LIMITS.answer_chars} characters; narrow the request'
        else:
            code, message = result.code, result.message
        return _Content(tool_error_text(code, message), True, 'refused', code, [], 0)


# -- the start record ---------------------------------------------------------

_GRANT_FIELDS = tuple(item.name for item in fields(retrieval.RetrievalGrant))
_ROOT_FIELDS = tuple(item.name for item in fields(retrieval.ServedRoot))
_ROOT_LISTS = ('excluded_in_view', 'excluded_hidden')


@dataclass(frozen=True)
class SidecarStart:
    """The first standard-input line: what the Coordinator hands over."""

    grant: retrieval.RetrievalGrant
    channel: str


def log_identity(grant: retrieval.RetrievalGrant) -> dict[str, str]:
    """The invocation identity every call-log line of the sidecar carries."""
    return {'run': grant.run_id, 'hop': grant.hop_id, 'invocation': grant.invocation_id}


def _root_data(root: retrieval.ServedRoot) -> dict:
    return {'path': root.path, 'excluded_in_view': list(root.excluded_in_view),
            'excluded_hidden': list(root.excluded_hidden)}


def encode_start(grant: retrieval.RetrievalGrant, channel: str) -> bytes:
    """The start line the Coordinator writes (CX4b); `parse_start` reads it."""
    values = {name: getattr(grant, name) for name in _GRANT_FIELDS}
    values['roots'] = [_root_data(root) for root in grant.roots]
    return encode_line({'grant': values, 'channel': channel})


def _parsed_root(value: object) -> retrieval.ServedRoot:
    if not isinstance(value, dict) or set(value) != set(_ROOT_FIELDS):
        raise StartLineError('each served root must hold exactly the ServedRoot fields')
    for name in _ROOT_LISTS:
        if not isinstance(value[name], list):
            raise StartLineError(f'{name} of a served root must be a list')
    return retrieval.ServedRoot(value['path'], *(tuple(value[name]) for name in _ROOT_LISTS))


def parse_start(line: bytes) -> SidecarStart:
    """The start record, completely validated; `StartLineError` or
    `retrieval.RetrievalStartRefused` otherwise."""
    try:
        record = json.loads(line.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise StartLineError('the start line is not one JSON value in UTF-8') from None
    if not isinstance(record, dict) or set(record) != {'grant', 'channel'}:
        raise StartLineError('the start line must hold exactly grant and channel')
    values, channel = record['grant'], record['channel']
    if not isinstance(values, dict) or set(values) != set(_GRANT_FIELDS):
        raise StartLineError('the grant must hold exactly the RetrievalGrant fields')
    if not isinstance(values['roots'], list):
        raise StartLineError('the grant field roots must be a list')
    if (not isinstance(channel, str) or not channel.startswith('/') or channel == '/' or '\0' in channel
            or '\n' in channel or os.path.normpath(channel) != channel):
        raise StartLineError('the channel must be a normalized absolute path')
    roots = tuple(_parsed_root(item) for item in values['roots'])
    return SidecarStart(retrieval.RetrievalGrant(**{**values, 'roots': roots}), channel)


# -- the entry point ----------------------------------------------------------

def _to_devnull(fd: int) -> None:
    devnull = os.open(os.devnull, os.O_WRONLY | os.O_CLOEXEC)
    os.dup2(devnull, fd)
    os.close(devnull)


def main() -> int:
    """Start, serve until the lifeline ends, and return the exit status:
    0 graceful, 1 when the start failed or an unexpected exception ended the
    sidecar (with a ``fatal`` line whenever the call log could be opened and
    written)."""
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
        retriever = retrieval.start(start.grant)
        if not log.write('snapshot', **retriever.snapshot_record()):
            raise OSError('the call log cannot be written')
        channel_socket = bind_channel_socket(start.channel)
        try:
            os.write(1, READY_LINE)
            _to_devnull(1)
        except BaseException:
            channel_socket.remove()
            raise
    except Exception as error:
        refused = isinstance(error, retrieval.RetrievalStartRefused)
        message = f'{error.code}: {error.message}' if refused else str(error)
        log.write('fatal', exception=type(error).__name__,
                  message=bounded_text(valid_text(message), FATAL_MESSAGE_CHARS))
        return 1
    return RetrievalServer(retriever, log, channel_socket).run(0)


if __name__ == '__main__':
    raise SystemExit(main())
