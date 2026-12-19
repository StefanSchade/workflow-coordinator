"""A minimal standard-library MCP client, for the conformance cases only.

This is *not* WFC's bridge. The bridge -- its bounds, its error classes, its
call log, its credential handling and its six availability facts -- is slice
GM-S3 and lives in the product under ``src/``; this module is the small
harness the conformance cases need to speak to a server at all, and it is
deliberately ignorant of everything the contract puts on the client side. It
exists in this directory so that the cases of
``shared-integration-contract.adoc#conformance`` can be run by any service
in its own repository, without WFC (SC-38): the only things it needs are a
loopback address and a bearer token.

What it carries, and why -- each item is a fact GM-S0 part B observed of a
real first-party-kit server, so the cases exercise the same shape:

* both answer forms, ``application/json`` and a single-message
  ``text/event-stream``;
* the ``Mcp-Session-Id`` of ``initialize``, sent on every later request,
  and the ``MCP-Protocol-Version`` header;
* HTTP 202 with an empty body as the answer to a notification;
* the raw status, headers and body of every exchange, so that a case can
  assert what is *not* in them.

Every request has a bounded timeout and the client opens one connection per
exchange, which it closes; nothing here retries, waits on a stream or keeps
a thread.
"""

from __future__ import annotations

import http.client
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

DEFAULT_TIMEOUT_SECONDS = 5.0
JSON_ONLY = 'application/json'
BOTH_FORMS = 'application/json, text/event-stream'


class ClientError(Exception):
    """The answer was not one this harness can read at all."""


@dataclass
class Exchange:
    """One request and its answer, as the cases see it."""

    status: int
    headers: dict[str, str]
    body: str
    message: dict[str, Any] | None = None

    @property
    def content_type(self) -> str:
        return self.headers.get('content-type', '')

    @property
    def result(self) -> dict[str, Any]:
        if self.message is None or 'result' not in self.message:
            raise ClientError(f'no result in the answer: status {self.status}, body {self.body!r}')
        return self.message['result']

    @property
    def error(self) -> dict[str, Any]:
        if self.message is None or 'error' not in self.message:
            raise ClientError(f'no error in the answer: status {self.status}, body {self.body!r}')
        return self.message['error']

    @property
    def is_tool_error(self) -> bool:
        return bool(self.result.get('isError'))

    def text(self) -> str:
        """The text content of a tool result, joined (SC-4)."""
        parts = [
            item.get('text', '')
            for item in self.result.get('content', [])
            if isinstance(item, Mapping) and item.get('type') == 'text'
        ]
        if not parts:
            raise ClientError('the result carries no text content')
        return ''.join(parts)


def parse_message(content_type: str, body: str) -> dict[str, Any] | None:
    """Read one JSON-RPC message from either answer form."""
    if not body:
        return None
    if content_type.startswith('text/event-stream'):
        messages = []
        for block in body.split('\n\n'):
            lines = [line for line in block.splitlines() if line]
            if not lines:
                continue
            event = 'message'
            data = []
            for line in lines:
                if line.startswith('event:'):
                    event = line.split(':', 1)[1].strip()
                elif line.startswith('data:'):
                    data.append(line.split(':', 1)[1].strip())
            if event == 'message' and data:
                messages.append(json.loads('\n'.join(data)))
        if len(messages) != 1:
            raise ClientError(f'expected exactly one event-stream message, got {len(messages)}')
        return messages[0]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return None


@dataclass
class McpClient:
    """One client against one server address, holding one session at a time."""

    url: str
    token: str | None
    accept: str = BOTH_FORMS
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    session_id: str | None = None
    protocol_version: str | None = None
    server_info: dict[str, Any] = field(default_factory=dict)
    _identifier: int = 0

    # -- the transport ----------------------------------------------------

    def request(self, method: str, params: Mapping[str, Any] | None = None, *,
                notification: bool = False, token: str | None = ...,  # type: ignore[assignment]
                session_id: str | None = ..., accept: str | None = None,  # type: ignore[assignment]
                protocol_header: bool = True) -> Exchange:
        """Post one JSON-RPC request and read exactly one answer.

        `token` and `session_id` default to the client's own and are given
        explicitly only by the cases that need a wrong or absent one.
        """
        payload: dict[str, Any] = {'jsonrpc': '2.0', 'method': method}
        if not notification:
            self._identifier += 1
            payload['id'] = self._identifier
        if params is not None:
            payload['params'] = dict(params)
        body = json.dumps(payload).encode('utf-8')
        headers = {
            'Content-Type': 'application/json',
            'Content-Length': str(len(body)),
            'Accept': accept or self.accept,
        }
        effective_token = self.token if token is ... else token
        if effective_token is not None:
            headers['Authorization'] = f'Bearer {effective_token}'
        effective_session = self.session_id if session_id is ... else session_id
        if effective_session is not None:
            headers['Mcp-Session-Id'] = effective_session
        if protocol_header and self.protocol_version:
            headers['MCP-Protocol-Version'] = self.protocol_version
        return self._post(self.url, body, headers)

    def _post(self, url: str, body: bytes, headers: Mapping[str, str]) -> Exchange:
        parts = urlsplit(url)
        connection = http.client.HTTPConnection(
            parts.hostname or '127.0.0.1', parts.port, timeout=self.timeout
        )
        try:
            connection.request('POST', parts.path or '/', body=body, headers=dict(headers))
            response = connection.getresponse()
            raw = response.read()
            answer_headers = {key.lower(): value for key, value in response.getheaders()}
            text = raw.decode('utf-8', errors='replace')
            return Exchange(
                status=response.status,
                headers=answer_headers,
                body=text,
                message=parse_message(answer_headers.get('content-type', ''), text),
            )
        finally:
            connection.close()

    def get(self, path: str | None = None,
            token: str | None = ...) -> Exchange:  # type: ignore[assignment]
        """A plain GET, for the case that asks whether a stream can be opened."""
        parts = urlsplit(self.url)
        connection = http.client.HTTPConnection(
            parts.hostname or '127.0.0.1', parts.port, timeout=self.timeout
        )
        headers = {'Accept': self.accept}
        effective_token = self.token if token is ... else token
        if effective_token is not None:
            headers['Authorization'] = f'Bearer {effective_token}'
        try:
            connection.request('GET', path or parts.path or '/', headers=headers)
            response = connection.getresponse()
            raw = response.read()
            answer_headers = {key.lower(): value for key, value in response.getheaders()}
            text = raw.decode('utf-8', errors='replace')
            return Exchange(
                status=response.status,
                headers=answer_headers,
                body=text,
                message=parse_message(answer_headers.get('content-type', ''), text),
            )
        finally:
            connection.close()

    # -- the profile's four methods ---------------------------------------

    def initialize(self, protocol_version: str, *, client_name: str = 'wfc-conformance-harness',
                   **kwargs: Any) -> Exchange:
        exchange = self.request(
            'initialize',
            {
                'protocolVersion': protocol_version,
                'capabilities': {},
                'clientInfo': {'name': client_name, 'version': '0'},
            },
            session_id=None,
            protocol_header=False,
            **kwargs,
        )
        if exchange.status == 200 and exchange.message and 'result' in exchange.message:
            self.session_id = exchange.headers.get('mcp-session-id')
            self.protocol_version = exchange.result.get('protocolVersion')
            self.server_info = dict(exchange.result.get('serverInfo', {}))
        return exchange

    def initialized(self) -> Exchange:
        return self.request('notifications/initialized', {}, notification=True)

    def ping(self) -> Exchange:
        return self.request('ping', {})

    def tools_list(self, **kwargs: Any) -> Exchange:
        return self.request('tools/list', {}, **kwargs)

    def tools_call(self, name: str, arguments: Mapping[str, Any] | None = None, *,
                   meta: Mapping[str, Any] | None = None, **kwargs: Any) -> Exchange:
        params: dict[str, Any] = {'name': name, 'arguments': dict(arguments or {})}
        if meta is not None:
            params['_meta'] = dict(meta)
        return self.request('tools/call', params, **kwargs)

    def delete_session(self) -> Exchange:
        parts = urlsplit(self.url)
        connection = http.client.HTTPConnection(
            parts.hostname or '127.0.0.1', parts.port, timeout=self.timeout
        )
        headers = {'Accept': self.accept}
        if self.token is not None:
            headers['Authorization'] = f'Bearer {self.token}'
        if self.session_id is not None:
            headers['Mcp-Session-Id'] = self.session_id
        try:
            connection.request('DELETE', parts.path or '/', headers=headers)
            response = connection.getresponse()
            raw = response.read()
            return Exchange(
                status=response.status,
                headers={key.lower(): value for key, value in response.getheaders()},
                body=raw.decode('utf-8', errors='replace'),
            )
        finally:
            connection.close()

    def open_session(self, protocol_version: str) -> Exchange:
        """Initialize and send the notification: the whole start of a session."""
        exchange = self.initialize(protocol_version)
        self.initialized()
        return exchange
