"""The bridge's provider-facing half (slice GM-S4b of
FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION; the security, authorization
and evidence criteria are owned by
FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE).

Everything here runs offline against the reference MCP server of GM-S2 on an
ephemeral loopback port, with real channel sockets, as the Git read sidecar's
own server tests do. What it pins:

* the probe at start binds one socket per *available* service and none for
  the other outcomes, and records each outcome (the availability matrix's
  input; the matrix itself is ``test_mcp_service_dispatch.py``);
* the MCP subset toward the provider -- ``initialize``, ``ping``,
  ``tools/list`` from the *frozen* surface, ``tools/call`` through the core --
  and its records, which keep the provider's direction (``connect``,
  ``provider_initialize``, ``provider_tools_listed``) apart from the bridge's
  own toward the service (``initialize``, ``tools_listed``);
* one process for all declared services (KS-Q-9): two services interleave in
  one log, each line naming its service, and neither refers to the other;
* the fail-closed rules the existing sidecars have: a call is logged before
  it is answered, a log that cannot be written answers nothing more, an
  oversized request line closes the connection, and a tool outside the frozen
  surface is refused before the service sees it;
* the start record's parse, and that no credential token reaches the log, a
  diagnostic, an error text or any representation (MS-2).

The core's own behaviour -- the classes, the bounds, the six facts -- is
pinned in ``test_mcp_bridge.py`` and is not repeated here. The real process
and its relay are ``tests/integration/test_mcp_bridge_process.py``.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from workflow_coordinator import mcp_bridge
from workflow_coordinator.implementation_identity import VERSION
from workflow_coordinator.mcp_bridge import (
    LIMITS,
    BridgeGrant,
    BridgeServer,
    Credential,
    ServiceBridge,
    ServiceDeclaration,
    ServiceStart,
    StartOutcome,
    encode_start,
    log_identity,
    parse_start,
    probe_services,
)
from workflow_coordinator.mcp_sidecar_common import (
    INVALID_REQUEST,
    LATEST_PROTOCOL_VERSION,
    LOG_UNAVAILABLE,
    METHOD_NOT_FOUND,
    NOT_INITIALIZED,
    CallLog,
    StartLineError,
)

# The reference server of GM-S2 is test support beside this directory and has
# no package of its own; the cases of its own directory reach it by name, and
# so does this file (as ``test_mcp_bridge.py`` does).
REFERENCE_DIRECTORY = Path(__file__).resolve().parents[1] / 'mcp_reference_server'
if str(REFERENCE_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(REFERENCE_DIRECTORY))

from reference_contract import UNKNOWN_TOKEN  # noqa: E402
from reference_server import ReferenceServerHandle, start_reference_server  # noqa: E402

pytestmark = pytest.mark.ftr('FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION')

TIMEOUT = 30.0

#: The tools this test declares. They are the reference server's, named here
#: and nowhere in the product (GM-R14).
ALLOWED = ('fixed_text', 'echo', 'fail', 'sized_answer')

CLAUDE_INITIALIZE = {'protocolVersion': '2025-11-25',
                     'capabilities': {'roots': {'listChanged': True}},
                     'clientInfo': {'name': 'claude-code', 'version': '2.1.322'}}
CODEX_INITIALIZE = {'protocolVersion': '2025-06-18',
                    'capabilities': {'experimental': {'codex/auth-change': {}}},
                    'clientInfo': {'name': 'codex-mcp-client', 'version': '0.172.0'}}


@pytest.fixture
def service() -> Iterator[ReferenceServerHandle]:
    """One reference server per test, on an ephemeral loopback port, stopped
    again whatever the test does."""
    handle = start_reference_server()
    try:
        assert handle.host == '127.0.0.1'
        yield handle
    finally:
        handle.stop()


class _FailingCallLog(CallLog):
    """A call log whose ``call`` line cannot be written, exactly as a real
    failed or short write leaves it: unavailable for good."""

    def write_locked(self, kind: str, **values: object) -> bool:
        if kind == 'call':
            self.available = False
            return False
        return super().write_locked(kind, **values)


class Client:
    """A scripted MCP client on one service's socket in the channel. Every
    message it receives must be a response: the server sends no request."""

    def __init__(self, channel: Path, service: str) -> None:
        fd = os.open(channel, os.O_RDONLY | os.O_DIRECTORY)
        try:
            self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.socket.settimeout(TIMEOUT)
            self.socket.connect(f'/proc/self/fd/{fd}/{mcp_bridge.socket_name(service)}')
        finally:
            os.close(fd)
        self.buffer = b''
        self.next_id = 0

    def send_raw(self, data: bytes) -> None:
        self.socket.sendall(data)

    def send(self, message: dict) -> None:
        self.send_raw(json.dumps(message).encode('utf-8') + b'\n')

    def receive(self) -> dict | None:
        while b'\n' not in self.buffer:
            chunk = self.socket.recv(65536)
            if not chunk:
                return None
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b'\n')
        return json.loads(line)

    def request(self, method: str, params: object = None) -> dict:
        self.next_id += 1
        message: dict[str, Any] = {'jsonrpc': '2.0', 'id': self.next_id, 'method': method}
        if params is not None:
            message['params'] = params
        self.send(message)
        answer = self.receive()
        assert answer is not None, f'{method} was not answered'
        return answer

    def notify(self, method: str) -> None:
        self.send({'jsonrpc': '2.0', 'method': method})

    def initialize(self, params: dict = CLAUDE_INITIALIZE) -> dict:
        return self.request('initialize', params)

    def start(self) -> list[str]:
        self.initialize()
        self.notify('notifications/initialized')
        answer = self.request('tools/list')
        return [tool['name'] for tool in answer['result']['tools']]

    def call(self, tool: str, arguments: object = None) -> dict:
        params: dict[str, Any] = {'name': tool}
        if arguments is not None:
            params['arguments'] = arguments
        answer = self.request('tools/call', params)
        assert set(answer['result']) == {'content', 'isError'}, answer
        return answer['result']

    def closed_by_server(self) -> bool:
        self.socket.settimeout(TIMEOUT)
        try:
            return self.socket.recv(65536) == b''
        except OSError:
            return True

    def close(self) -> None:
        self.socket.close()


class Harness:
    """The bridge's probe and server on real channel sockets, run in a thread
    like the process's main loop, with a pipe as its lifeline."""

    def __init__(self, tmp_path: Path, grant: BridgeGrant, *, log_class: type[CallLog] = CallLog,
                 channel: Path | None = None) -> None:
        self.grant = grant
        self.channel = channel or tmp_path / 'channel'
        self.channel.mkdir(parents=True, exist_ok=True)
        self.log_path = Path(grant.call_log)
        self.log_fd = CallLog.open(str(self.log_path))
        self.log = log_class(self.log_fd, log_identity(grant))
        self.served, self.probed = probe_services(grant, str(self.channel), self.log)
        self.forced: list[int] = []
        self.server = BridgeServer(self.served, self.probed, self.log, force_exit=self.forced.append)
        self.lifeline_read, self.lifeline_write = os.pipe()
        self.status: int | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        self.status = self.server.run(self.lifeline_read)

    @property
    def delivered(self) -> list[str]:
        return [item.name for item in self.served]

    def client(self, service: str) -> Client:
        return Client(self.channel, service)

    def stop(self) -> int | None:
        if self.lifeline_write is not None:
            os.close(self.lifeline_write)
            self.lifeline_write = None
        self.thread.join(TIMEOUT)
        assert not self.thread.is_alive()
        return self.status

    def close(self) -> None:
        self.stop()
        os.close(self.lifeline_read)
        try:
            os.close(self.log_fd)
        except OSError:
            pass

    def lines(self, kind: str | None = None) -> list[dict]:
        records = [json.loads(line) for line in self.log_path.read_bytes().splitlines() if line.strip()]
        for record in records:
            assert (record['run'], record['hop'], record['invocation']) == (
                self.grant.run_id, self.grant.hop_id, self.grant.invocation_id)
        return [record for record in records if kind is None or record['kind'] == kind]

    def kinds(self) -> list[str]:
        return [record['kind'] for record in self.lines()]

    def text(self) -> str:
        return self.log_path.read_text(encoding='utf-8')


def declaration_for(handle: ReferenceServerHandle, name: str = 'reference', **changes: Any
                    ) -> ServiceDeclaration:
    values: dict[str, Any] = {'name': name, 'address': handle.url, 'tools': ALLOWED}
    values.update(changes)
    return ServiceDeclaration(**values)


def grant_for(tmp_path: Path, *services: ServiceStart) -> BridgeGrant:
    log = tmp_path / 'run-state' / 'mcp-bridge.jsonl'
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch()
    return BridgeGrant(run_id='RUN-1', hop_id='H001', invocation_id='INV-1', phase='implement',
                       call_log=str(log), services=services)


def one_service(tmp_path: Path, handle: ReferenceServerHandle, *, token: str | None = None,
                **changes: Any) -> BridgeGrant:
    return grant_for(tmp_path, ServiceStart(
        declaration_for(handle, **changes), handle.read_token if token is None else token))


@pytest.fixture
def serve(tmp_path):
    started: list[Harness] = []

    def start(grant: BridgeGrant, **kwargs: Any) -> Harness:
        harness = Harness(tmp_path, grant, **kwargs)
        started.append(harness)
        return harness

    yield start
    for harness in started:
        harness.close()


# -- the probe: one socket per available service ------------------------------


def test_the_probe_binds_one_socket_for_an_available_service_and_records_it(tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service))
    assert harness.delivered == ['reference']
    socket_path = harness.channel / mcp_bridge.socket_name('reference')
    assert socket_path.is_socket()
    assert oct(socket_path.stat().st_mode & 0o777) == '0o600'
    [upstream] = harness.lines('upstream')
    assert upstream['outcome'] == StartOutcome.AVAILABLE
    assert upstream['tools'] == list(ALLOWED)
    assert harness.stop() == 0


@pytest.mark.parametrize('outcome', [StartOutcome.UNAVAILABLE, StartOutcome.UNAUTHORIZED,
                                     StartOutcome.INCOMPATIBLE])
def test_a_service_the_probe_did_not_deliver_gets_no_socket(tmp_path, serve, service, outcome):
    """Not delivered means not reachable: no socket, no relay, no
    registration. The outcome is recorded for the Coordinator's matrix."""
    if outcome == StartOutcome.UNAVAILABLE:
        grant = one_service(tmp_path, service)
        service.stop()
    elif outcome == StartOutcome.UNAUTHORIZED:
        grant = one_service(tmp_path, service, token=UNKNOWN_TOKEN)
    else:
        grant = one_service(tmp_path, service, tools=(*ALLOWED, 'no_such_tool'))
    harness = serve(grant)
    assert harness.delivered == []
    assert not (harness.channel / mcp_bridge.socket_name('reference')).exists()
    assert list(harness.channel.iterdir()) == []
    [upstream] = harness.lines('upstream')
    assert upstream['outcome'] == outcome
    assert harness.stop() == 0
    # Its facts are still recorded, with zero calls.
    [facts] = harness.lines('service_stop')
    assert (facts['probe_outcome'], facts['calls'], facts['loss']) == (outcome, 0, 'not observed')


# -- the MCP subset toward the provider ----------------------------------------


@pytest.mark.parametrize('params, answered', [
    (CLAUDE_INITIALIZE, '2025-11-25'),
    (CODEX_INITIALIZE, '2025-06-18'),
    ({**CLAUDE_INITIALIZE, 'protocolVersion': '2099-01-01'}, LATEST_PROTOCOL_VERSION),
])
def test_initialize_answers_the_offered_version_and_records_the_provider_direction(
        tmp_path, serve, service, params, answered):
    harness = serve(one_service(tmp_path, service))
    client = harness.client('reference')
    answer = client.initialize(params)
    assert answer['result'] == {'protocolVersion': answered, 'capabilities': {'tools': {}},
                                'serverInfo': {'name': 'reference', 'version': VERSION}}
    assert harness.stop() == 0
    [line] = harness.lines('provider_initialize')
    assert line['service'] == 'reference'
    assert (line['offered_version'], line['answered_version']) == (params['protocolVersion'], answered)
    assert (line['client_name'], line['client_version']) == (params['clientInfo']['name'],
                                                             params['clientInfo']['version'])
    # The bridge's own initialize toward the service stays its own kind.
    assert [record['kind'] for record in harness.lines() if 'initialize' in record['kind']] == [
        'initialize', 'provider_initialize']


def test_tools_list_answers_the_frozen_surface_and_is_recorded_once(tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service))
    client = harness.client('reference')
    assert client.start() == list(ALLOWED)
    definitions = client.request('tools/list')['result']['tools']
    assert [tool['name'] for tool in definitions] == list(ALLOWED)
    for tool in definitions:
        assert set(tool) == {'name', 'description', 'inputSchema'}
        assert tool['description'] and isinstance(tool['inputSchema'], dict)
    assert harness.stop() == 0
    [listed] = harness.lines('provider_tools_listed')
    assert (listed['service'], listed['tools'], listed['initialized_notification']) == (
        'reference', len(ALLOWED), True)


def test_a_call_passes_through_the_core_and_its_line_is_in_the_file(tmp_path, serve, service):
    """The answer reached the client, so the line the core writes before it is
    already in the file (the fail-closed order itself is pinned in
    ``test_mcp_bridge.py``)."""
    harness = serve(one_service(tmp_path, service))
    client = harness.client('reference')
    client.start()
    answer = client.call('echo', {'text': 'bridged'})
    assert answer['isError'] is False
    assert 'bridged' in answer['content'][0]['text']
    [call] = harness.lines('call')
    assert (call['service'], call['tool'], call['outcome']) == ('reference', 'echo', 'ok')
    assert call['answer_sha256'] and call['arguments_sha256']
    assert harness.stop() == 0


def test_a_tool_outside_the_frozen_surface_is_refused_before_the_service_sees_it(
        tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service))
    client = harness.client('reference')
    client.start()
    answer = client.call('references')
    assert answer['isError'] is True
    assert answer['content'][0]['text'].startswith(f'{mcp_bridge.TOOL_NOT_AUTHORIZED}:')
    # The service's own audit record holds the probe's ``initialize`` and no
    # call at all: WFC refused this one, so the service never saw it.
    assert [entry for entry in service.recorded_calls() if entry['event'] == 'call'] == []
    assert harness.stop() == 0
    [call] = harness.lines('call')
    assert call['outcome'] == mcp_bridge.TOOL_NOT_AUTHORIZED


def test_ping_is_answered_and_an_unknown_method_is_not(tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service))
    client = harness.client('reference')
    client.initialize()
    assert client.request('ping')['result'] == {}
    assert client.request('resources/list')['error']['code'] == METHOD_NOT_FOUND
    assert harness.stop() == 0


def test_tools_list_and_call_need_initialize_on_this_connection(tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service))
    client = harness.client('reference')
    assert client.request('tools/list')['error']['code'] == NOT_INITIALIZED
    assert client.request('tools/call', {'name': 'echo'})['error']['code'] == NOT_INITIALIZED
    assert harness.stop() == 0
    assert 'call' not in harness.kinds()


def test_an_oversized_request_line_closes_the_connection(tmp_path, serve, service):
    """The request bound of `LIMITS` (SC-21), as the existing sidecars apply
    theirs: the line at the bound is served, the one above it is answered once
    and the connection is closed, and the server goes on serving."""
    harness = serve(one_service(tmp_path, service))
    limit = LIMITS.request_bytes
    client = harness.client('reference')
    ping = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
    client.send_raw(ping + b' ' * (limit - len(ping)) + b'\n')  # exactly at the bound: served
    assert client.receive()['result'] == {}
    client.send_raw(b'x' * (limit + 1))  # over it, before any newline
    answer = client.receive()
    assert answer['error']['code'] == INVALID_REQUEST and answer['id'] is None
    assert str(limit) in answer['error']['message']
    assert client.closed_by_server()
    again = harness.client('reference')  # the server goes on serving
    assert again.start() == list(ALLOWED)
    assert harness.stop() == 0


# -- one process, several services ----------------------------------------------


def test_two_services_interleave_in_one_log_and_neither_refers_to_the_other(tmp_path, serve, service):
    grant = grant_for(
        tmp_path,
        ServiceStart(declaration_for(service, 'first'), service.read_token),
        ServiceStart(declaration_for(service, 'second', tools=('fixed_text',)), service.read_token),
    )
    harness = serve(grant)
    assert harness.delivered == ['first', 'second']
    first, second = harness.client('first'), harness.client('second')
    assert first.start() == list(ALLOWED)
    assert second.start() == ['fixed_text']
    first.call('fixed_text')
    second.call('fixed_text')
    assert harness.stop() == 0
    calls = harness.lines('call')
    assert [call['service'] for call in calls] == ['first', 'second']
    assert {record['service'] for record in harness.lines('service_stop')} == {'first', 'second'}
    for record in harness.lines():
        if record['kind'] not in ('exit', 'fatal'):
            assert record['service'] in ('first', 'second')
    [exit_line] = harness.lines('exit')
    assert (exit_line['services'], exit_line['delivered'], exit_line['calls']) == (2, 2, 2)


def test_a_second_connection_to_one_service_is_refused_while_the_first_is_open(
        tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service))
    first = harness.client('reference')
    first.start()
    second = harness.client('reference')
    assert second.closed_by_server()
    assert harness.stop() == 0


# -- fail closed ------------------------------------------------------------------


def test_a_call_whose_line_cannot_be_written_is_not_answered_and_nothing_follows(
        tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service), log_class=_FailingCallLog)
    client = harness.client('reference')
    client.start()
    first = client.call('echo', {'text': 'one'})
    assert first['isError'] is True
    assert first['content'][0]['text'].startswith(f'{LOG_UNAVAILABLE}:')
    second = client.call('echo', {'text': 'two'})
    assert second['content'][0]['text'].startswith(f'{LOG_UNAVAILABLE}:')
    assert harness.stop() == 0
    assert 'call' not in harness.kinds()


# -- the start record and the credential -------------------------------------------


def test_the_start_record_round_trips_and_carries_the_token_nowhere_else(tmp_path, service):
    grant = one_service(tmp_path, service)
    line = encode_start(grant, '/state/provider-channel/INV-1')
    parsed = parse_start(line.strip())
    assert parsed.channel == '/state/provider-channel/INV-1'
    assert parsed.grant == grant
    assert service.read_token in line.decode('utf-8')
    # The token is in the line to the process and in no representation of it.
    for text in (repr(parsed.grant), repr(parsed.grant.services[0]), str(parsed.grant.services[0]),
                 repr(Credential(service.read_token))):
        assert service.read_token not in text
    assert Credential.WITHHELD in repr(parsed.grant.services[0])


@pytest.mark.parametrize('line', [
    b'not json',
    b'[]',
    b'{"grant": {}}',
    b'{"grant": {"run_id": "R", "hop_id": "H", "invocation_id": "I", "phase": "p", '
    b'"call_log": "/l", "services": []}, "channel": "/c"}',
    b'{"grant": {"run_id": "", "hop_id": "H", "invocation_id": "I", "phase": "p", '
    b'"call_log": "/l", "services": [1]}, "channel": "/c"}',
])
def test_a_malformed_start_line_is_refused_by_name(line):
    with pytest.raises(StartLineError):
        parse_start(line)


def test_a_start_line_whose_channel_is_not_absolute_and_normalized_is_refused(tmp_path, service):
    grant = one_service(tmp_path, service)
    for channel in ('channel', '/', '/a/../b', '/a/'):
        with pytest.raises(StartLineError):
            parse_start(encode_start(grant, channel).strip())


def test_a_start_line_without_a_token_is_refused_without_naming_a_value(tmp_path, service):
    grant = one_service(tmp_path, service)
    record = json.loads(encode_start(grant, '/c'))
    record['grant']['services'][0]['token'] = ''
    with pytest.raises(StartLineError) as refusal:
        parse_start(json.dumps(record).encode('utf-8'))
    assert 'token' in str(refusal.value)
    record['grant']['services'][0]['token'] = 'x' * (mcp_bridge.TOKEN_CHARACTERS + 1)
    with pytest.raises(StartLineError):
        parse_start(json.dumps(record).encode('utf-8'))


def test_no_token_reaches_the_log_of_a_served_invocation(tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service))
    client = harness.client('reference')
    client.start()
    client.call('echo', {'text': 'bridged'})
    assert harness.stop() == 0
    text = harness.text()
    for secret in (service.read_token, service.scoped_token, service.control_token):
        assert secret not in text


# -- the shape the provider adapters register --------------------------------------


def test_the_endpoint_of_a_service_is_its_relay_its_tools_and_its_timeouts(service):
    declaration = declaration_for(service, call_seconds=45.0)
    endpoint = mcp_bridge.BridgeEndpoint.of('/channel/INV-1', declaration)
    assert endpoint.server == 'reference'
    assert endpoint.tools == ALLOWED
    assert endpoint.relay_name == 'mcp-reference-relay.py'
    assert endpoint.args == ('-I', '-S', '-B', '/channel/INV-1/mcp-reference-relay.py', '/channel/INV-1')
    assert endpoint.tool_names() == tuple(f'mcp__reference__{tool}' for tool in ALLOWED)
    # The provider's timeout lies above the bridge's own per-call time.
    assert endpoint.timeout_seconds == endpoint.startup_timeout_seconds == 55
    assert endpoint.timeout_seconds > declaration.call_seconds


def test_each_service_has_its_own_socket_and_relay_name():
    assert mcp_bridge.socket_name('first') != mcp_bridge.socket_name('second')
    assert mcp_bridge.relay_name('first') != mcp_bridge.relay_name('second')
    assert mcp_bridge.socket_name('first').endswith('.sock')


def test_a_relay_connects_to_its_own_services_socket(tmp_path):
    channel = tmp_path / 'channel'
    channel.mkdir()
    path = Path(mcp_bridge.write_service_relay(str(channel), 'reference'))
    source = path.read_text(encoding='utf-8')
    assert path.name == mcp_bridge.relay_name('reference')
    assert oct(path.stat().st_mode & 0o777) == '0o600'
    assert repr(mcp_bridge.socket_name('reference')) in source
    # The relay parses nothing and holds no authority: it is the shared one.
    assert 'json' not in source


def test_the_bridge_binds_its_sockets_in_the_channel_by_relative_name(tmp_path, serve, service):
    """The 108-byte ``sun_path`` bound never applies: a channel path longer
    than it still serves."""
    deep = tmp_path / ('d' * 60) / ('e' * 60) / 'INV-1'
    deep.mkdir(parents=True)
    assert len(str(deep)) > 108
    harness = serve(one_service(tmp_path, service), channel=deep)
    client = harness.client('reference')
    assert client.start() == list(ALLOWED)
    assert harness.stop() == 0


def test_the_sockets_are_removed_when_the_bridge_stops(tmp_path, serve, service):
    harness = serve(one_service(tmp_path, service))
    socket_path = harness.channel / mcp_bridge.socket_name('reference')
    assert socket_path.is_socket()
    assert harness.stop() == 0
    assert not socket_path.exists()


def test_a_bridge_without_a_single_delivered_service_still_records_its_facts(
        tmp_path, serve, service):
    service.stop()
    harness = serve(one_service(tmp_path, service))
    assert harness.delivered == []
    assert harness.stop() == 0
    assert harness.kinds() == ['upstream', 'service_stop', 'exit']
    [exit_line] = harness.lines('exit')
    assert (exit_line['services'], exit_line['delivered'], exit_line['calls']) == (1, 0, 0)


def test_the_provider_facing_half_names_no_service_and_no_tool(tmp_path, service):
    """GM-R14: it holds the frozen surface and hands every call to the core;
    no service name, no tool name and no branch on either is in the module."""
    source = Path(mcp_bridge.__file__).read_text(encoding='utf-8')
    for name in (*ALLOWED, 'knowledge_service'):
        assert f"'{name}'" not in source, name
    bridge = ServiceBridge(declaration_for(service), Credential(service.read_token),
                           CallLog(os.open(os.devnull, os.O_WRONLY | os.O_CLOEXEC), {}))
    assert bridge.declaration.tools == ALLOWED
