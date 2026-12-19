"""The minimal reference MCP server of slice GM-S2, as test-support code.

Design: ``docs/warm_storage/post-beta-planning/generic-mcp-integration/
generic-mcp-integration.adoc`` section "A minimal reference server for the
technical qualification"; slice
``implementation-slices.adoc#gm-s2``; owning record
``docs/backlog/FTR-WFC-MCP-REFERENCE-SERVER-AND-LIVE-QUALIFICATION.adoc``.
The interface it implements is the shared integration contract
``shared-integration-contract.adoc`` at draft ``1.0-draft.1``, whose
conformance cases CC-1 to CC-10 run against it in
``test_conformance_cases.py``.

What it is, and is not:

* *Test support, never a product.* It lives under ``tests/``, is in no
  package of the distribution (``pyproject.toml`` packages ``src/
  workflow_coordinator`` only), is started by no WFC code path and is
  contacted outside a test or the operator live qualification GM-L by
  nothing. It adds no runtime and no development dependency: standard
  library only.
* *Loopback only.* It binds ``127.0.0.1`` on an ephemeral port and opens no
  outbound connection of any kind. There is no client code in this module.
* *Three modules, one direction.* ``reference_contract`` holds the fixed
  values, ``reference_tools`` the tools, and this module the state and the
  transport. Each imports only from the one before it: the tools know
  nothing of HTTP, and the fixed values know nothing of either.
* *Deterministic.* Every failure mode is selected by a request argument, by
  the in-process fixture API (`ReferenceServerHandle.configure`) or by the
  loopback control endpoint -- never by timing chance, a random value or a
  race. Session identifiers and the server's own request identifiers are
  counters, not random strings.

The tools are the ones the slice lists: a fixed text; echo; an answer of a
requested size; a wait of a requested time; a failure of a requested class;
a tool that only a scoped credential may call; a change of the tool surface;
a session dropped after a requested number of calls; every call answered
with a requested failure class while the server stays connected; a received
correlation identifier recorded and the server's own request identifier
returned; reference strings; non-text content; the contract and server
version reported.

The HTTP shape follows what GM-S0 part B observed of real first-party-kit
servers (``gm-s0-part-b-record.adoc``), so that the bridge of GM-S3 meets
the same shape offline that it will meet live: streamable HTTP on one
endpoint, the answer in either the single-JSON or the single-message
event-stream form, an ``Mcp-Session-Id`` issued at ``initialize`` and
required afterwards, ``notifications/initialized`` answered 202 with an
empty body and never required, 401 for a missing or unknown token and 403
for a valid token without the permission, and an unknown tool answered as a
tool error rather than through the protocol error channel. Those facts are
counterexamples a conforming client must survive; they are not the contract.

The open contract values the slice assigns to this server (CQ-6) are the
constants of ``reference_contract``; the proposed contract change that would
fix them in the text is recorded in the owning backlog record, because this
slice may not change the contract.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from reference_contract import (
    CONTRACT,
    CONTRACT_MEMBER,
    CONTRACT_VERSION,
    CONTROL_ENDPOINT,
    CORRELATION_MEMBER,
    CORRELATION_PATTERN,
    DEFAULT_CONTROL_TOKEN,
    DEFAULT_PLANTED_VALUE,
    DEFAULT_READ_TOKEN,
    DEFAULT_SCOPED_TOKEN,
    ENDPOINT,
    INVALID_PARAMS,
    INVALID_REQUEST,
    MAX_CORRELATION_CHARACTERS,
    MAX_RECORDED_CALLS,
    MAX_REQUEST_BYTES,
    MAX_SERVICE_IDENTIFIER_CHARACTERS,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    PREFIXED_CONTRACT_MEMBER,
    PROTOCOL_VERSIONS,
    REQUEST_IDENTIFIER_MEMBER,
    SERVER_NAME,
    SERVER_VERSION,
)
from reference_tools import SURFACES, ToolError, surface


class HttpError(Exception):
    """An answer the transport carries rather than a tool result (SC-26)."""

    def __init__(self, status: int, message: str, headers: Mapping[str, str] = ()) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.headers = dict(headers)


# --------------------------------------------------------------------------
# Server state: everything a fixture or a request argument may change
# --------------------------------------------------------------------------


@dataclass
class _Mode:
    """The selectable behaviour. Every field is set explicitly, never by chance."""

    #: ``negotiate`` answers an event stream where the client's ``Accept``
    #: admits one (what a kit-built server does by default) and JSON
    #: otherwise; ``json`` and ``event_stream`` force one form.
    response_form: str = 'negotiate'
    #: Which surface ``tools/list`` shows in a *new* session (SC-10).
    surface_variant: str = 'default'
    #: Every later call answered with this reason code while the server
    #: stays connected (calls failed without loss).
    always_fail_reason: str | None = None
    #: Every later call answered with this HTTP status instead (SC-26).
    always_fail_status: int | None = None
    #: Calls a *new* session answers before it is dropped; ``None`` disables
    #: it. The ``drop_session`` tool sets the same plan on the running
    #: session, counted from the call that asked for it.
    drop_after_calls: int | None = None
    #: After the drop, refuse further connections as well.
    refuse_connections: bool = False
    #: Require ``MCP-Protocol-Version`` on every request after initialize.
    require_protocol_header: bool = False
    #: What the server reports as its contract and server version, so that a
    #: version mismatch can be tested (SC-33 to SC-36).
    contract_version: str = CONTRACT_VERSION
    server_version: str = SERVER_VERSION
    #: The value only the bridged tool can deliver, for the live
    #: qualification's planted-value scenario.
    planted_value: str = DEFAULT_PLANTED_VALUE

    FIELDS = (
        'response_form',
        'surface_variant',
        'always_fail_reason',
        'always_fail_status',
        'drop_after_calls',
        'refuse_connections',
        'require_protocol_header',
        'contract_version',
        'server_version',
        'planted_value',
    )


@dataclass
class _Session:
    identifier: str
    protocol_version: str
    surface_variant: str
    calls: int = 0
    #: The call number after which this session is dropped: calls up to and
    #: including it are answered, the next one is refused.
    drop_at_call: int | None = None
    dropped: bool = False


@dataclass
class _Call:
    """One ``tools/call`` as the handlers see it."""

    tool: str
    arguments: Mapping[str, Any]
    session: _Session
    correlation_identifier: str | None
    correlation_valid: bool
    request_identifier: str
    state: 'ReferenceState'


@dataclass
class ReferenceState:
    """The whole mutable state, behind one lock.

    `ThreadingHTTPServer` serves each connection in its own thread, so every
    read and write of the mode, the sessions and the records goes through
    `lock`. Nothing here depends on wall-clock timing.
    """

    mode: _Mode = field(default_factory=_Mode)
    lock: threading.RLock = field(default_factory=threading.RLock)
    sessions: dict[str, _Session] = field(default_factory=dict)
    records: list[dict] = field(default_factory=list)
    sequence: int = 0
    sessions_opened: int = 0
    refusing: bool = False

    def configure(self, **values: Any) -> None:
        unknown = sorted(set(values) - set(_Mode.FIELDS))
        if unknown:
            raise ValueError(f'unknown reference-server setting: {", ".join(unknown)}')
        with self.lock:
            for name, value in values.items():
                setattr(self.mode, name, value)
            if 'refuse_connections' in values and not values['refuse_connections']:
                self.refusing = False

    def snapshot(self) -> dict:
        with self.lock:
            return {name: getattr(self.mode, name) for name in _Mode.FIELDS}

    def open_session(self, protocol_version: str) -> _Session:
        with self.lock:
            self.sessions_opened += 1
            session = _Session(
                identifier=f'reference-session-{self.sessions_opened:04d}',
                protocol_version=protocol_version,
                surface_variant=self.mode.surface_variant,
                drop_at_call=self.mode.drop_after_calls,
            )
            self.sessions[session.identifier] = session
            return session

    def session(self, identifier: str) -> _Session | None:
        with self.lock:
            session = self.sessions.get(identifier)
            if session is None or session.dropped:
                return None
            return session

    def next_request_identifier(self, session: _Session) -> str:
        with self.lock:
            self.sequence += 1
            identifier = f'reference-request-{self.sequence:06d}-{session.identifier}'
            return identifier[:MAX_SERVICE_IDENTIFIER_CHARACTERS]

    def record(self, entry: Mapping[str, Any]) -> None:
        """Append the server's own audit entry: no answer content, no token."""
        with self.lock:
            self.records.append(dict(entry))
            del self.records[:-MAX_RECORDED_CALLS]

    def recorded(self) -> list[dict]:
        with self.lock:
            return [dict(entry) for entry in self.records]


# --------------------------------------------------------------------------
# The HTTP request handler
# --------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    """One MCP endpoint and one loopback control endpoint. Nothing else."""

    protocol_version = 'HTTP/1.1'
    server_version = f'{SERVER_NAME}/{SERVER_VERSION}'
    sys_version = ''

    # The server is test support: it writes no log line anywhere, so that a
    # test can assert that no token appears in any output.
    def log_message(self, format: str, *args: Any) -> None:
        return

    # -- helpers ---------------------------------------------------------

    @property
    def state(self) -> ReferenceState:
        return self.server.state  # type: ignore[attr-defined]

    @property
    def tokens(self) -> Mapping[str, tuple[str, ...]]:
        return self.server.tokens  # type: ignore[attr-defined]

    def _send(self, status: int, body: bytes, content_type: str,
              headers: Mapping[str, str] = ()) -> None:
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        for name, value in dict(headers).items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_json(self, status: int, payload: Mapping[str, Any],
                   headers: Mapping[str, str] = ()) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self._send(status, body, 'application/json', headers)

    def _send_message(self, payload: Mapping[str, Any], headers: Mapping[str, str] = ()) -> None:
        """Answer one JSON-RPC message in the form this instance is set to."""
        form = self.state.snapshot()['response_form']
        accept = self.headers.get('Accept', '')
        if form == 'negotiate':
            form = 'event_stream' if 'text/event-stream' in accept else 'json'
        if form == 'json':
            self._send_json(200, payload, headers)
            return
        data = json.dumps(payload, ensure_ascii=False)
        body = f'event: message\ndata: {data}\n\n'.encode('utf-8')
        self._send(200, body, 'text/event-stream', headers)

    def _error(self, request_id: Any, code: int, message: str,
               data: Mapping[str, Any] | None = None,
               headers: Mapping[str, str] = ()) -> None:
        error: dict[str, Any] = {'code': code, 'message': message}
        if data is not None:
            error['data'] = dict(data)
        self._send_message({'jsonrpc': '2.0', 'id': request_id, 'error': error}, headers)

    def _body(self) -> bytes:
        length = self.headers.get('Content-Length')
        if length is None:
            raise HttpError(411, 'a request needs a Content-Length')
        try:
            size = int(length)
        except ValueError as exc:
            raise HttpError(400, 'Content-Length is not a number') from exc
        if size < 0:
            raise HttpError(400, 'Content-Length is negative')
        if size > MAX_REQUEST_BYTES:
            # Read the body away in bounded steps and discard it, so that the
            # connection stays in step, and refuse it without parsing it.
            remaining = size
            while remaining > 0:
                chunk = self.rfile.read(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)
            raise HttpError(413, 'the request body is too large')
        return self.rfile.read(size)

    def _scopes(self) -> tuple[str, ...]:
        """The permissions of the presented credential (SC-12, SC-17)."""
        header = self.headers.get('Authorization', '')
        prefix = 'Bearer '
        if not header.startswith(prefix):
            raise HttpError(
                401,
                'a bearer token is required',
                {'WWW-Authenticate': 'Bearer error="invalid_token"'},
            )
        token = header[len(prefix):].strip()
        scopes = self.tokens.get(token)
        if scopes is None:
            raise HttpError(
                401,
                'the presented token is unknown',
                {'WWW-Authenticate': 'Bearer error="invalid_token"'},
            )
        return scopes

    # -- the MCP endpoint -------------------------------------------------

    def do_POST(self) -> None:
        try:
            if self.path.split('?')[0] == CONTROL_ENDPOINT:
                self._control()
                return
            if self.path.split('?')[0] != ENDPOINT:
                raise HttpError(404, 'no such endpoint')
            self._mcp()
        except HttpError as error:
            self._send_json(
                error.status,
                {'error': error.message, 'server': SERVER_NAME},
                error.headers,
            )

    def do_GET(self) -> None:
        try:
            if self.path.split('?')[0] == CONTROL_ENDPOINT:
                self._scopes_for_control()
                self._send_json(
                    200,
                    {'state': self.state.snapshot(), 'calls': self.state.recorded()},
                )
                return
            # No server-initiated stream exists (SC-1, SC-3): a GET for one
            # is refused rather than left open.
            raise HttpError(405, 'this server opens no server-initiated stream')
        except HttpError as error:
            self._send_json(error.status, {'error': error.message}, error.headers)

    def do_DELETE(self) -> None:
        try:
            if self.path.split('?')[0] != ENDPOINT:
                raise HttpError(404, 'no such endpoint')
            self._scopes()
            identifier = self.headers.get('Mcp-Session-Id')
            session = self.state.session(identifier) if identifier else None
            if session is not None:
                with self.state.lock:
                    session.dropped = True
            self._send(204, b'', 'application/json')
        except HttpError as error:
            self._send_json(error.status, {'error': error.message}, error.headers)

    def _mcp(self) -> None:
        # The body is read before the credential is checked, so that a
        # refused request leaves the connection in step for a client that
        # keeps it open. Its size is bounded either way.
        body = self._body()
        scopes = self._scopes()
        try:
            request = json.loads(body.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error(None, PARSE_ERROR, 'Parse error: the body is not UTF-8 JSON')
            return
        if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
            self._error(None, INVALID_REQUEST, 'Bad Request: not a JSON-RPC 2.0 request')
            return
        method = request.get('method')
        request_id = request.get('id')
        params = request.get('params') if isinstance(request.get('params'), dict) else {}
        if not isinstance(method, str):
            self._error(request_id, INVALID_REQUEST, 'Bad Request: no method')
            return
        if method.startswith('notifications/'):
            # A kit-built server answers the notification 202 with an empty
            # body, and requires none of them (GM-S0 part B, SC-3).
            self._send(202, b'', 'application/json')
            return
        if method == 'initialize':
            self._initialize(request_id, params)
            return
        session = self._session_for(request_id)
        if session is None:
            return
        if self.state.snapshot()['require_protocol_header'] and not self.headers.get(
            'MCP-Protocol-Version'
        ):
            self._error(request_id, INVALID_REQUEST, 'Bad Request: Missing protocol version')
            return
        if method == 'ping':
            self._send_message({'jsonrpc': '2.0', 'id': request_id, 'result': {}})
            return
        if method == 'tools/list':
            tools = [tool.listing() for tool in surface(session.surface_variant, scopes)]
            self._send_message({'jsonrpc': '2.0', 'id': request_id, 'result': {'tools': tools}})
            return
        if method == 'tools/call':
            self._tools_call(request_id, params, session, scopes)
            return
        # Protocol errors stay reserved for protocol faults (SC-24).
        self._error(request_id, METHOD_NOT_FOUND, f'Method not found: {method}')

    def _initialize(self, request_id: Any, params: Mapping[str, Any]) -> None:
        offered = params.get('protocolVersion')
        if not isinstance(offered, str):
            self._error(request_id, INVALID_PARAMS, 'initialize needs a string protocolVersion')
            return
        if offered not in PROTOCOL_VERSIONS:
            # No common version: refused, so the client can classify it as
            # incompatible (SC-2).
            self._error(
                request_id,
                INVALID_PARAMS,
                f'Unsupported protocol version: {offered}',
                {'supported': list(PROTOCOL_VERSIONS)},
            )
            return
        session = self.state.open_session(offered)
        snapshot = self.state.snapshot()
        contract = f'{CONTRACT}/{snapshot["contract_version"]}'
        result = {
            'protocolVersion': offered,
            'capabilities': {'tools': {}},
            'serverInfo': {
                'name': SERVER_NAME,
                'version': snapshot['server_version'],
                # SC-34 names a member ``contract``; CQ-3 asks for a
                # contract-prefixed name. Both are reported until a draft
                # settles the spelling (see the owning record's proposal).
                '_meta': {CONTRACT_MEMBER: contract, PREFIXED_CONTRACT_MEMBER: contract},
            },
        }
        self.state.record(
            {
                'event': 'initialize',
                'session': session.identifier,
                'protocol_version': offered,
                'surface_variant': session.surface_variant,
            }
        )
        self._send_message(
            {'jsonrpc': '2.0', 'id': request_id, 'result': result},
            {'Mcp-Session-Id': session.identifier},
        )

    def _session_for(self, request_id: Any) -> _Session | None:
        identifier = self.headers.get('Mcp-Session-Id')
        if not identifier:
            # The shape a kit-built server answers with (GM-S0 part B); a
            # client reads it as a lost session, not as a protocol fault.
            self._send_json(
                400,
                {
                    'jsonrpc': '2.0',
                    'id': request_id,
                    'error': {
                        'code': INVALID_REQUEST,
                        'message': 'Bad Request: Missing session ID',
                    },
                },
            )
            return None
        session = self.state.session(identifier)
        if session is None:
            self._send_json(
                404,
                {
                    'jsonrpc': '2.0',
                    'id': request_id,
                    'error': {'code': INVALID_REQUEST, 'message': 'Bad Request: Session not found'},
                },
            )
            return None
        return session

    def _correlation(self, params: Mapping[str, Any]) -> tuple[str | None, bool]:
        meta = params.get('_meta')
        if not isinstance(meta, Mapping):
            return None, True
        value = meta.get(CORRELATION_MEMBER)
        if value is None:
            return None, True
        if not isinstance(value, str):
            # SC-31: never refuse a call because of the identifier.
            return None, False
        valid = (
            len(value) <= MAX_CORRELATION_CHARACTERS and bool(CORRELATION_PATTERN.match(value))
        )
        return value, valid

    def _tools_call(self, request_id: Any, params: Mapping[str, Any], session: _Session,
                    scopes: Sequence[str]) -> None:
        name = params.get('name')
        arguments = params.get('arguments') if isinstance(params.get('arguments'), dict) else {}
        correlation, correlation_valid = self._correlation(params)
        request_identifier = self.state.next_request_identifier(session)
        snapshot = self.state.snapshot()
        with self.state.lock:
            session.calls += 1
            drop_at = session.drop_at_call
            drop_now = drop_at is not None and session.calls > drop_at
            if drop_now:
                session.dropped = True
                if snapshot['refuse_connections']:
                    self.state.refusing = True
        self.state.record(
            {
                'event': 'call',
                'session': session.identifier,
                'sequence': session.calls,
                'tool': name if isinstance(name, str) else None,
                'correlation_id': correlation,
                'correlation_valid': correlation_valid,
                'request_id': request_identifier,
                'dropped': drop_now,
            }
        )
        if drop_now:
            self._send_json(
                404,
                {
                    'jsonrpc': '2.0',
                    'id': request_id,
                    'error': {'code': INVALID_REQUEST, 'message': 'Bad Request: Session not found'},
                },
            )
            return
        clearing = isinstance(name, str) and name == 'always_fail' and bool(
            arguments.get('clear')
        )
        if snapshot['always_fail_status'] is not None and not clearing:
            self._send_json(
                snapshot['always_fail_status'],
                {'error': 'the service is failing as a whole', 'server': SERVER_NAME},
            )
            return
        if snapshot['always_fail_reason'] is not None and not clearing:
            self._send_tool_error(
                request_id,
                snapshot['always_fail_reason'],
                'every call fails while the server stays connected',
                request_identifier,
            )
            return
        if not isinstance(name, str):
            self._send_tool_error(
                request_id, 'invalid_arguments', 'a call needs a tool name', request_identifier
            )
            return
        # The surface of this session, before the scope filter: a tool the
        # credential may not call is refused by the transport with the
        # status for insufficient authorization (SC-17), not reported as
        # unknown.
        tool = next(
            (
                candidate
                for candidate in SURFACES[session.surface_variant]
                if candidate.name == name
            ),
            None,
        )
        if tool is None:
            # A kit-built server answers an unknown tool as a tool error,
            # not through the protocol error channel (GM-S0 part B).
            self._send_tool_error(
                request_id, 'not_found', f'unknown tool {name}', request_identifier
            )
            return
        if tool.scope is not None and tool.scope not in scopes:
            raise HttpError(
                403,
                'the presented token lacks the permission for this tool',
                {'WWW-Authenticate': 'Bearer error="insufficient_scope"'},
            )
        call = _Call(
            tool=tool.name,
            arguments=arguments,
            session=session,
            correlation_identifier=correlation,
            correlation_valid=correlation_valid,
            request_identifier=request_identifier,
            state=self.state,
        )
        try:
            result = dict(tool.handler(call))
        except ToolError as error:
            self._send_tool_error(
                request_id, error.reason_code, error.message, request_identifier
            )
            return
        result['_meta'] = {REQUEST_IDENTIFIER_MEMBER: request_identifier}
        self._send_message({'jsonrpc': '2.0', 'id': request_id, 'result': result})

    def _send_tool_error(self, request_id: Any, reason_code: str, message: str,
                         request_identifier: str) -> None:
        self._send_message(
            {
                'jsonrpc': '2.0',
                'id': request_id,
                'result': {
                    'content': [{'type': 'text', 'text': f'{reason_code}: {message}'}],
                    'isError': True,
                    '_meta': {REQUEST_IDENTIFIER_MEMBER: request_identifier},
                },
            }
        )

    # -- the control endpoint --------------------------------------------

    def _scopes_for_control(self) -> None:
        if 'control' not in self._scopes():
            raise HttpError(403, 'the control endpoint needs the control credential')

    def _control(self) -> None:
        """The out-of-process half of the fixture seam, loopback only.

        A test in the same process uses `ReferenceServerHandle.configure`;
        the operator live qualification GM-L runs the server as its own
        process and needs the same selection from outside. The endpoint is
        reachable only with the separate control credential and is never
        declared to any agent.
        """
        self._scopes_for_control()
        body = self._body()
        try:
            request = json.loads(body.decode('utf-8')) if body else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HttpError(400, 'the control body is not UTF-8 JSON') from exc
        if not isinstance(request, dict):
            raise HttpError(400, 'the control body must be an object')
        try:
            self.state.configure(**request)
        except ValueError as exc:
            raise HttpError(400, str(exc)) from exc
        self._send_json(200, {'state': self.state.snapshot()})


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address: tuple[str, int], state: ReferenceState,
                 tokens: Mapping[str, tuple[str, ...]]) -> None:
        self.state = state
        self.tokens = dict(tokens)
        super().__init__(address, _Handler)

    def verify_request(self, request: Any, client_address: Any) -> bool:
        # The deterministic "the service is gone" case: after a requested
        # drop with refuse_connections the server stops accepting, so the
        # client sees a reset rather than an answer. A fixture that wants a
        # refused connection instead stops the server.
        with self.state.lock:
            return not self.state.refusing


@dataclass
class ReferenceServerHandle:
    """A started server: its address, its credentials and its fixture seam."""

    server: _Server
    thread: threading.Thread
    state: ReferenceState
    read_token: str
    scoped_token: str
    control_token: str

    @property
    def host(self) -> str:
        return self.server.server_address[0]

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    @property
    def base_url(self) -> str:
        return f'http://{self.host}:{self.port}'

    @property
    def url(self) -> str:
        return f'{self.base_url}{ENDPOINT}'

    def configure(self, **values: Any) -> None:
        """Select a behaviour from the fixture, as a request argument would."""
        self.state.configure(**values)

    def recorded_calls(self) -> list[dict]:
        """The server's own audit record: no answer content, no token."""
        return self.state.recorded()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop serving and leave no socket and no thread behind."""
        self.server.shutdown()
        self.thread.join(timeout)
        self.server.server_close()
        if self.thread.is_alive():  # pragma: no cover - a stuck thread is a bug
            raise RuntimeError('the reference server thread did not stop')


def start_reference_server(
    *,
    host: str = '127.0.0.1',
    port: int = 0,
    read_token: str = DEFAULT_READ_TOKEN,
    scoped_token: str = DEFAULT_SCOPED_TOKEN,
    control_token: str = DEFAULT_CONTROL_TOKEN,
    **settings: Any,
) -> ReferenceServerHandle:
    """Start the server on the loopback interface and return its handle.

    `host` exists so that a test can assert the refusal below, not so that
    the server can be published: anything but a loopback address is refused.
    `port` 0 takes an ephemeral port, which is what every test uses.
    """
    if host not in ('127.0.0.1', '::1', 'localhost'):
        raise ValueError('the reference server binds the loopback interface only')
    state = ReferenceState()
    if settings:
        state.configure(**settings)
    tokens = {
        read_token: ('read',),
        scoped_token: ('read', 'scoped'),
        control_token: ('control',),
    }
    server = _Server((host, port), state, tokens)
    thread = threading.Thread(
        target=server.serve_forever, name='wfc-mcp-reference-server', daemon=True
    )
    thread.start()
    return ReferenceServerHandle(
        server=server,
        thread=thread,
        state=state,
        read_token=read_token,
        scoped_token=scoped_token,
        control_token=control_token,
    )


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - operator entry
    """Run the server until interrupted, for the operator qualification GM-L.

    Test code imports `start_reference_server`; this entry exists so that
    the same instrument can be started as its own process on the loopback
    interface, with its credentials given on the command line.
    """
    import argparse

    parser = argparse.ArgumentParser(description='the WFC reference MCP server (test support)')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--read-token', default=DEFAULT_READ_TOKEN)
    parser.add_argument('--scoped-token', default=DEFAULT_SCOPED_TOKEN)
    parser.add_argument('--control-token', default=DEFAULT_CONTROL_TOKEN)
    parser.add_argument('--planted-value', default=DEFAULT_PLANTED_VALUE)
    parser.add_argument(
        '--response-form', choices=('negotiate', 'json', 'event_stream'), default='negotiate'
    )
    arguments = parser.parse_args(list(argv) if argv is not None else None)
    handle = start_reference_server(
        port=arguments.port,
        read_token=arguments.read_token,
        scoped_token=arguments.scoped_token,
        control_token=arguments.control_token,
        planted_value=arguments.planted_value,
        response_form=arguments.response_form,
    )
    print(handle.url, flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        handle.stop()
    return 0


if __name__ == '__main__':  # pragma: no cover - operator entry
    raise SystemExit(main())
