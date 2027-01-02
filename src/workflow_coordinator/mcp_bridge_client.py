"""The generic MCP bridge's client toward a declared external service: the
profile of the shared integration contract, over HTTP, on the standard library.

Slice GM-S3 of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION (design:
``docs/warm_storage/post-beta-planning/generic-mcp-integration/
generic-mcp-integration.adoc``, sections "The proposed bridge", "The MCP
profile" and "Timeouts and error classification"; the interface is
``shared-integration-contract.adoc`` at draft ``1.0-draft.1``; the slice's own
design note is ``gm-s3-design-note.adoc``). The security, authorization and
evidence requirements it serves are owned by
FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE.

*Reached only through the bridge.* The bridge core `mcp_bridge` imports this
module and nothing else in the package does; the bridge is reachable from
the dispatch frame and the two provider adapters, and the dispatch-frame
scope ``operator._McpBridgeScope`` starts the bridge process (slice GM-S4b).
This module is the client half only; the policy -- the bounds, the error
classes, the call log and the six availability facts -- is `mcp_bridge`, and
the dispatch-frame scope, the declaration and the provider-side registration
live outside this module.

What it is, and what it is not:

* *C1, the standard-library client* (KS-MD-17, confirmed by probe EX-8: the
  profile's four methods, the error cases and the token header were 32
  standard-library lines against both first-party kit versions). No runtime
  dependency is added; the Runtime's one dependency stays PyYAML.
* *The profile and nothing else* (SC-3): ``initialize``,
  ``notifications/initialized``, ``ping``, ``tools/list``, ``tools/call``. No
  resources, prompts, sampling, elicitation, roots or server notifications; no
  server-initiated stream is opened or read.
* *One request, one answer.* Each exchange opens its own connection, sends one
  JSON-RPC request, reads at most a bounded body and closes the connection.
  Nothing is retried here, nothing is cached, no thread is kept and no answer
  is interpreted: the caller gets the text and the facts, never a decision.
* *Not the classifier of WFC's own bounds.* This module maps what the
  *transport and the service* say onto the four upstream classes of the
  contract's failure table (`SERVICE_UNAVAILABLE`, `SERVICE_TIMEOUT`,
  `SERVICE_UNAUTHORIZED`, `SERVICE_INCOMPATIBLE`); the WFC-side classes
  (``tool_not_authorized``, ``budget_exhausted``, ``output_truncated``,
  ``invalid_arguments``, ``log_unavailable``) are the bridge's, because only
  the bridge knows the surface, the budgets and the log.

What the shape of a real service forced into it, each item observed by EX-8 of
a server built with the first-party kit (the GM-S0 part B record) and offered
again by the reference server of GM-S2, so that this client meets the same
shape offline that it will meet live:

* both answer forms -- ``application/json`` and a single-message
  ``text/event-stream``, which is what a kit-built server answers by default;
* the ``Mcp-Session-Id`` of ``initialize``, sent on every later request, and
  the ``MCP-Protocol-Version`` header;
* HTTP 202 with an empty body as the answer to the notification, which no
  service may require;
* an empty server version tolerated and recorded as unknown;
* a tool error and a JSON-RPC error both possible for the same mistake -- an
  unknown tool arrived as a tool error -- so the protocol error channel is
  never relied on;
* ``400 Bad Request: Missing session ID`` and a 404 for an unknown session
  read as a *lost session*, not as a protocol fault.

*No text of the service ever becomes a diagnostic.* A failure's detail is
composed from this module's own words and the HTTP status alone; a response
body is never copied into an exception, a diagnostic or anything the bridge
logs. Only a tool result's text is passed on -- to the agent, bounded by the
bridge, and never into the call log (MS-2, SC-13: the guarantee holds however
the service behaves).
"""

from __future__ import annotations

from dataclasses import dataclass
import http.client
import json
import socket
import ssl
from typing import Any, Mapping, Sequence
from urllib.parse import urlsplit

from .mcp_sidecar_common import (
    LATEST_PROTOCOL_VERSION,
    PROTOCOL_VERSIONS,
    bounded_text,
    valid_text,
)


# -- the contract's names ----------------------------------------------------

CONTRACT = 'wfc-mcp-service-contract'
"""The contract whose profile this client speaks (SC-33 names its versions)."""

CORRELATION_MEMBER = f'{CONTRACT}/correlation-id'
"""SC-30, settled by the GM-S0 contract review (GM-Q-4): the correlation
identifier travels in ``params._meta`` of ``tools/call``, under a member
prefixed with the contract's name, and nowhere else."""
REQUEST_IDENTIFIER_MEMBER = f'{CONTRACT}/request-id'
"""SC-29: the service's own request identifier in the result's metadata."""
CONTRACT_MEMBER = 'contract'
"""SC-34: the contract version in the server's metadata. The rule names this
spelling and CQ-3 asks for contract-prefixed names; the client reads the
prefixed spelling first and falls back to this one."""
PREFIXED_CONTRACT_MEMBER = f'{CONTRACT}/{CONTRACT_MEMBER}'

#: The protocol versions contract version 1 covers (SC-2). They are exactly
#: the versions the providers offered to WFC's existing sidecars, which is
#: where the contract took them from, so the one constant of
#: `mcp_sidecar_common` serves both directions. Widening that tuple would
#: widen what this client offers upstream, which SC-2 reserves to a minor
#: revision of the contract; a test pins the present value for that reason.
NEGOTIATION_ORDER: tuple[str, ...] = (LATEST_PROTOCOL_VERSION,) + tuple(
    version for version in PROTOCOL_VERSIONS if version != LATEST_PROTOCOL_VERSION
)

ACCEPT = 'application/json, text/event-stream'
JSON_CONTENT_TYPE = 'application/json'
EVENT_STREAM_CONTENT_TYPE = 'text/event-stream'
SESSION_HEADER = 'Mcp-Session-Id'
PROTOCOL_HEADER = 'MCP-Protocol-Version'
AUTHORIZATION_HEADER = 'Authorization'

#: Bounds of what this client keeps from a service's self-description. They
#: bound *records*, not the profile: a longer value is cut, never refused.
IDENTITY_TEXT_CHARACTERS = 200
SERVICE_IDENTIFIER_CHARACTERS = 128
"""SC-29, with the figure GM-S2 fixed for CQ-6."""
UNKNOWN = 'unknown'
"""What an absent or empty member of the service's self-description is
recorded as, rather than treated as incompatibility (SC-8; a kit-built server
returned an empty version)."""


# -- the four upstream classes of the contract's failure table ---------------

SERVICE_UNAVAILABLE = 'service_unavailable'
"""Connection refused or reset, name not resolvable, a start timeout, a
server-error status, a dropped session. Not an authorization error and not a
violation of a security invariant."""
SERVICE_TIMEOUT = 'service_timeout'
"""One call exceeded its per-call time (SC-22)."""
SERVICE_UNAUTHORIZED = 'service_unauthorized'
"""The service rejected the credential (SC-17). A configuration problem of the
operator's credential, never a WFC authorization decision, never retried."""
SERVICE_INCOMPATIBLE = 'service_incompatible'
"""No common protocol version, an answer the profile does not carry, a
protocol fault of either side, an endpoint that is not the declared one:
waiting does not help."""

UPSTREAM_CLASSES: tuple[str, ...] = (
    SERVICE_UNAVAILABLE,
    SERVICE_TIMEOUT,
    SERVICE_UNAUTHORIZED,
    SERVICE_INCOMPATIBLE,
)


class UpstreamFailure(Exception):
    """One exchange with the service failed, in exactly one upstream class.

    `detail` is this module's own words and the HTTP status; no part of a
    response body ever reaches it. `session_lost` marks the one failure that
    is evidence of a *loss* of the service during the Hop rather than of one
    failed call: the session the client held is gone.
    """

    def __init__(self, code: str, detail: str, *, session_lost: bool = False) -> None:
        super().__init__(f'{code}: {detail}')
        self.code = code
        self.detail = detail
        self.session_lost = session_lost


class AnswerTooLarge(Exception):
    """The service's response body exceeded the hard stop the bridge set.

    Not an upstream class: the bridge treats it as its own oversized answer
    (``output_truncated``), because the bound is WFC's, not the service's.
    """

    def __init__(self, limit: int) -> None:
        super().__init__(f'the response body exceeds {limit} bytes')
        self.limit = limit


# -- what one exchange and one answer are ------------------------------------


@dataclass(frozen=True)
class ServiceIdentity:
    """What ``initialize`` reported, bounded and recorded, never acted upon."""

    server_name: str
    server_version: str
    protocol_version: str
    contract_version: str | None


@dataclass(frozen=True)
class UpstreamTool:
    """One entry of ``tools/list``, as received (SC-9); untrusted data."""

    name: str
    description: str
    input_schema: Mapping[str, Any]


@dataclass(frozen=True)
class UpstreamAnswer:
    """One answered ``tools/call``: its text, whether the service marked it an
    error, the service's own request identifier if it supplied one, and the
    bytes read for it."""

    text: str
    is_error: bool
    request_identifier: str | None
    body_bytes: int


def parse_message(content_type: str, body: str) -> dict[str, Any] | None:
    """One JSON-RPC message out of either answer form, or None for no body.

    The event-stream form must carry exactly one ``event: message``: this
    client reads one answer to one request and never a stream (SC-1).
    """
    if not body:
        return None
    if content_type.startswith(EVENT_STREAM_CONTENT_TYPE):
        messages = []
        for block in body.split('\n\n'):
            event = 'message'
            data = []
            for line in block.splitlines():
                if line.startswith('event:'):
                    event = line.split(':', 1)[1].strip()
                elif line.startswith('data:'):
                    data.append(line.split(':', 1)[1].strip())
            if event == 'message' and data:
                messages.append('\n'.join(data))
        if len(messages) != 1:
            raise UpstreamFailure(
                SERVICE_INCOMPATIBLE,
                f'the answer carries {len(messages)} event-stream messages, not one',
            )
        text = messages[0]
    else:
        text = body
    try:
        message = json.loads(text)
    except (ValueError, RecursionError):
        raise UpstreamFailure(
            SERVICE_INCOMPATIBLE, 'the answer is not one JSON-RPC message'
        ) from None
    if not isinstance(message, dict):
        raise UpstreamFailure(SERVICE_INCOMPATIBLE, 'the answer is not a JSON object')
    return message


class Credential:
    """The bearer token of one declared service, held in memory only.

    It is handed to the bridge by the dispatch-frame scope that a later slice
    writes (MS-1: a reference under one reserved prefix names a token file,
    which that scope admits by its metadata and reads once); this module never
    reads a file, an environment variable or a configuration. The token leaves
    only as the authorization header of a request to the declared endpoint: it
    is in no record, no diagnostic, no exception and no representation of any
    object here, which is why this is a plain class with a withholding
    `__repr__` rather than a dataclass (MS-2, SC-13).
    """

    __slots__ = ('_token',)

    WITHHELD = '<credential withheld>'

    def __init__(self, token: str) -> None:
        if not token or token.strip() != token or not token.isprintable():
            # The complaint names no part of the value.
            raise ValueError('a service credential must be one printable token without spacing')
        self._token = token

    def header_value(self) -> str:
        """The authorization header's value, built where it is sent."""
        return f'Bearer {self._token}'

    def __repr__(self) -> str:
        return self.WITHHELD

    __str__ = __repr__


class ServiceClient:
    """One client against one declared service address.

    It holds at most one session at a time and makes exactly the exchanges its
    caller asks for: `open_session`, `list_tools`, `call` and `ping`. `close`
    makes *no* closing contact (GM-Q-3, decided 2026-12-17: no ``ping`` at
    stop); it forgets the session, and a loss nothing observed stays
    unobserved rather than invented.

    Every bound is the caller's: the two timeouts and the hard stop on a
    response body are given at construction, because the bridge is the one
    place where WFC's published figures live.
    """

    def __init__(
        self,
        address: str,
        credential: Credential | None,
        *,
        start_seconds: float,
        call_seconds: float,
        response_body_bytes: int,
        protocol_versions: Sequence[str] = NEGOTIATION_ORDER,
    ) -> None:
        parts = urlsplit(address)
        if parts.scheme not in ('http', 'https') or not parts.hostname:
            raise ValueError('a service address must be an http or https URL with a host')
        self.address = address
        self.scheme = parts.scheme
        self.host = parts.hostname
        self.port = parts.port or (443 if parts.scheme == 'https' else 80)
        self.path = parts.path or '/'
        self._credential = credential
        self._start_seconds = start_seconds
        self._call_seconds = call_seconds
        self._response_body_bytes = response_body_bytes
        self._protocol_versions = tuple(protocol_versions)
        self.session_id: str | None = None
        self.protocol_version: str | None = None
        self.identity: ServiceIdentity | None = None
        self._identifier = 0

    # -- the transport --------------------------------------------------

    def _headers(self, *, session: bool) -> dict[str, str]:
        headers = {
            'Content-Type': JSON_CONTENT_TYPE,
            'Accept': ACCEPT,
            'Connection': 'close',
        }
        if self._credential is not None:
            headers[AUTHORIZATION_HEADER] = self._credential.header_value()
        if session and self.session_id is not None:
            headers[SESSION_HEADER] = self.session_id
        if session and self.protocol_version is not None:
            headers[PROTOCOL_HEADER] = self.protocol_version
        return headers

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        if self.scheme == 'https':
            # CQ-5: transport encryption is the service operator's decision;
            # the client supports it with the platform's default trust.
            return http.client.HTTPSConnection(
                self.host, self.port, timeout=timeout, context=ssl.create_default_context()
            )
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def _exchange(
        self,
        method: str,
        params: Mapping[str, Any] | None,
        *,
        notification: bool = False,
        session: bool = True,
        timeout: float,
        timeout_code: str,
    ) -> tuple[int, dict[str, str], dict[str, Any] | None, int]:
        """Post one request and read one answer: (status, headers, message,
        bytes). Every transport fault becomes an `UpstreamFailure` here, so no
        caller sees an `OSError`."""
        payload: dict[str, Any] = {'jsonrpc': '2.0', 'method': method}
        if not notification:
            self._identifier += 1
            payload['id'] = self._identifier
        if params is not None:
            payload['params'] = dict(params)
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers = self._headers(session=session)
        headers['Content-Length'] = str(len(body))
        connection = self._connection(timeout)
        try:
            connection.request('POST', self.path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read(self._response_body_bytes + 1)
            if len(raw) > self._response_body_bytes:
                raise AnswerTooLarge(self._response_body_bytes)
            answer_headers = {name.lower(): value for name, value in response.getheaders()}
            # Only an answer is read as a message. For every other status the
            # status itself classifies the failure (`_classify_status`), so a
            # refusal's body -- which a service may write in any form -- can
            # neither mask it nor reach a record.
            message = None
            if 200 <= response.status < 300:
                message = parse_message(
                    answer_headers.get('content-type', ''), raw.decode('utf-8', errors='replace')
                )
            return response.status, answer_headers, message, len(raw)
        except (socket.timeout, TimeoutError):
            raise UpstreamFailure(
                timeout_code, f'the service did not answer {method} within {timeout:g} s'
            ) from None
        except (OSError, http.client.HTTPException) as error:
            # Refused, reset, unresolvable, or an answer that is not HTTP: the
            # kind of the fault is named, its text is not carried.
            raise UpstreamFailure(
                SERVICE_UNAVAILABLE,
                f'the service could not be reached for {method} ({type(error).__name__})',
            ) from None
        finally:
            connection.close()

    def _classify_status(self, status: int, method: str) -> None:
        """Raise for a status that is not an answer (SC-17, SC-26)."""
        if status == 200 or (200 <= status < 300 and method.startswith('notifications/')):
            return
        if status in (401, 403):
            raise UpstreamFailure(
                SERVICE_UNAUTHORIZED,
                f'the service rejected the credential with HTTP {status}',
            )
        if 500 <= status <= 599:
            raise UpstreamFailure(
                SERVICE_UNAVAILABLE, f'the service answered HTTP {status}'
            )
        if status in (400, 404) and self.session_id is not None:
            # The shape a kit-built server answers for a missing or unknown
            # session: a loss, not a protocol fault (GM-S0 part B).
            raise UpstreamFailure(
                SERVICE_UNAVAILABLE,
                f'the session this client held is gone (HTTP {status})',
                session_lost=True,
            )
        raise UpstreamFailure(
            SERVICE_INCOMPATIBLE,
            f'the declared endpoint answered {method} with HTTP {status}',
        )

    def _result(self, status: int, message: dict[str, Any] | None, method: str) -> dict[str, Any]:
        self._classify_status(status, method)
        if message is None:
            raise UpstreamFailure(
                SERVICE_INCOMPATIBLE, f'the service answered {method} with no message'
            )
        if 'error' in message:
            # A protocol error for something the profile allows: the service
            # does not speak the profile the declaration assumes.
            raise UpstreamFailure(
                SERVICE_INCOMPATIBLE,
                f'the service answered {method} through the protocol error channel',
            )
        result = message.get('result')
        if not isinstance(result, dict):
            raise UpstreamFailure(
                SERVICE_INCOMPATIBLE, f'the answer to {method} carries no result object'
            )
        return result

    # -- the profile's methods --------------------------------------------

    def open_session(self) -> ServiceIdentity:
        """Initialize, notify, and keep the session: the whole session start.

        The versions are offered newest first and the first accepted one is
        taken; a service that accepts none is *incompatible* (SC-2). A timeout
        here is the start timeout and therefore *unavailable*, as the
        contract's table says, not `SERVICE_TIMEOUT`.
        """
        refused: list[str] = []
        for version in self._protocol_versions:
            self.session_id = None
            self.protocol_version = None
            status, headers, message, _ = self._exchange(
                'initialize',
                {
                    'protocolVersion': version,
                    'capabilities': {},
                    'clientInfo': {'name': 'wfc-mcp-bridge', 'version': '1'},
                },
                session=False,
                timeout=self._start_seconds,
                timeout_code=SERVICE_UNAVAILABLE,
            )
            if status == 400 or (status == 200 and isinstance(message, dict) and 'error' in message):
                # The two shapes a refusal of the offered version can take: a
                # JSON-RPC error with an answer status, or a bad-request
                # status. Either way the next version is offered, and a
                # service that accepts none ends as incompatible below.
                refused.append(version)
                continue
            result = self._result(status, message, 'initialize')
            answered = result.get('protocolVersion')
            if not isinstance(answered, str) or answered not in self._protocol_versions:
                raise UpstreamFailure(
                    SERVICE_INCOMPATIBLE,
                    'the service answered initialize with a protocol version this client '
                    'does not support',
                )
            self.protocol_version = answered
            self.session_id = headers.get(SESSION_HEADER.lower())
            self.identity = self._identity(result, answered)
            # SC-3: the client sends the notification; a service that answers
            # it with any 2xx and an empty body is conforming, and none may
            # require it. A transport fault here is a failed start.
            status, _, _, _ = self._exchange(
                'notifications/initialized',
                {},
                notification=True,
                timeout=self._start_seconds,
                timeout_code=SERVICE_UNAVAILABLE,
            )
            self._classify_status(status, 'notifications/initialized')
            return self.identity
        raise UpstreamFailure(
            SERVICE_INCOMPATIBLE,
            f'the service shares none of the {len(refused)} protocol version(s) this client '
            'offers',
        )

    def _identity(self, result: Mapping[str, Any], protocol_version: str) -> ServiceIdentity:
        info = result.get('serverInfo')
        info = info if isinstance(info, Mapping) else {}
        meta = info.get('_meta')
        meta = meta if isinstance(meta, Mapping) else {}
        reported = meta.get(PREFIXED_CONTRACT_MEMBER)
        if not isinstance(reported, str):
            reported = meta.get(CONTRACT_MEMBER)
        return ServiceIdentity(
            server_name=self._text(info.get('name')) or UNKNOWN,
            server_version=self._text(info.get('version')) or UNKNOWN,
            protocol_version=protocol_version,
            contract_version=self._text(reported) if isinstance(reported, str) else None,
        )

    @staticmethod
    def _text(value: object, limit: int = IDENTITY_TEXT_CHARACTERS) -> str:
        """A string a service supplied, made loggable: valid UTF-8, bounded,
        and nothing else -- it is recorded, never acted upon (SC-11)."""
        if not isinstance(value, str):
            return ''
        return bounded_text(valid_text(value), limit)

    def ping(self) -> None:
        """One ``ping``. The bridge makes no closing contact (GM-Q-3); this
        exists because the profile names the method and a caller that wants to
        check a session it already holds has no other way to."""
        status, _, message, _ = self._exchange(
            'ping', {}, timeout=self._call_seconds, timeout_code=SERVICE_TIMEOUT
        )
        self._result(status, message, 'ping')

    def list_tools(self) -> tuple[UpstreamTool, ...]:
        """The service's tool surface for the presented credential (SC-9).

        Returned as received and in the order received; the bounding, the
        intersection with the operator's allow-list, the freezing and the
        digest are the bridge's.
        """
        status, _, message, _ = self._exchange(
            'tools/list', {}, timeout=self._start_seconds, timeout_code=SERVICE_UNAVAILABLE
        )
        result = self._result(status, message, 'tools/list')
        listed = result.get('tools')
        if not isinstance(listed, list):
            raise UpstreamFailure(
                SERVICE_INCOMPATIBLE, 'the answer to tools/list carries no tool list'
            )
        tools = []
        for entry in listed:
            if not isinstance(entry, Mapping):
                raise UpstreamFailure(
                    SERVICE_INCOMPATIBLE, 'a tool entry is not an object'
                )
            name = entry.get('name')
            schema = entry.get('inputSchema')
            if not isinstance(name, str) or not name:
                raise UpstreamFailure(
                    SERVICE_INCOMPATIBLE, 'a tool entry carries no name'
                )
            tools.append(
                UpstreamTool(
                    name=name,
                    description=entry.get('description') if isinstance(
                        entry.get('description'), str
                    ) else '',
                    input_schema=dict(schema) if isinstance(schema, Mapping) else {},
                )
            )
        return tuple(tools)

    def call(
        self,
        name: str,
        arguments: Mapping[str, Any] | None,
        *,
        correlation_identifier: str | None = None,
        timeout: float | None = None,
    ) -> UpstreamAnswer:
        """One ``tools/call``, forwarded as it came, within the per-call time.

        Arguments and text pass through unchanged: this client does not
        interpret, rewrite, summarize or cache, and it validates arguments
        against no schema. A result that carries no text content at all is
        *incompatible on that call* (SC-4); a result the service marked as an
        error is an answer, returned with its text for the bridge to bound,
        classify and pass to the agent.
        """
        params: dict[str, Any] = {'name': name, 'arguments': dict(arguments or {})}
        if correlation_identifier is not None:
            params['_meta'] = {CORRELATION_MEMBER: correlation_identifier}
        status, _, message, read = self._exchange(
            'tools/call',
            params,
            timeout=self._call_seconds if timeout is None else timeout,
            timeout_code=SERVICE_TIMEOUT,
        )
        result = self._result(status, message, 'tools/call')
        content = result.get('content')
        parts = [
            item.get('text')
            for item in (content if isinstance(content, list) else [])
            if isinstance(item, Mapping) and item.get('type') == 'text'
            and isinstance(item.get('text'), str)
        ]
        if not parts:
            raise UpstreamFailure(
                SERVICE_INCOMPATIBLE,
                'the result carries no text content, and this client carries no other form',
            )
        meta = result.get('_meta')
        meta = meta if isinstance(meta, Mapping) else {}
        identifier = meta.get(REQUEST_IDENTIFIER_MEMBER)
        return UpstreamAnswer(
            text=''.join(parts),
            is_error=bool(result.get('isError')),
            request_identifier=(
                self._text(identifier, SERVICE_IDENTIFIER_CHARACTERS)
                if isinstance(identifier, str) and identifier
                else None
            ),
            body_bytes=read,
        )

    def close(self) -> None:
        """Forget the session. No request is made (GM-Q-3)."""
        self.session_id = None
        self.protocol_version = None
