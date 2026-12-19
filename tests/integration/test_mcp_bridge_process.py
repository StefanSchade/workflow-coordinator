"""The real bridge process of GM-S4b, against the real reference server.

``python -B -m workflow_coordinator.mcp_bridge``, started exactly as the
dispatch-frame scope starts it -- the start record on standard input, standard
input then the lifeline, one ``ready`` line on standard output, standard error
never written -- with the reference MCP server of GM-S2 on an ephemeral
loopback port behind it and a *provider* speaking through the generated relay,
as the two existing sidecars' process tests do for theirs.

What it pins, beyond the in-process tests of ``test_mcp_bridge_server.py``:

* the process interface: ready after the probe, the exit status, the
  lifeline's end of file stopping it, and nothing written to standard error;
* the relay in the channel as the provider's stdio server: the provider
  reaches the service's socket through it, lists the frozen tools and calls
  one, and the relay exits with the process;
* one process for several services, each with its own socket and relay;
* a probe that delivers nothing binds nothing and still records its facts;
* no credential token, and no path of one, in the call log or in any output.
"""

from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from workflow_coordinator import mcp_bridge
from workflow_coordinator.mcp_bridge import (
    BridgeEndpoint,
    BridgeGrant,
    ServiceDeclaration,
    ServiceStart,
    encode_start,
    socket_name,
    write_service_relay,
)

REFERENCE_DIRECTORY = Path(__file__).resolve().parents[1] / 'mcp_reference_server'
if str(REFERENCE_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(REFERENCE_DIRECTORY))

from reference_server import ReferenceServerHandle, start_reference_server  # noqa: E402

pytestmark = pytest.mark.ftr('FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION')

TIMEOUT = 30.0
SOURCE = Path(mcp_bridge.__file__).resolve().parents[1]
ALLOWED = ('fixed_text', 'echo')

# A fake provider: runs its MCP server command (its arguments) with pipes,
# speaks to it like a provider and reports the answers.
FAKE_PROVIDER = r'''
import json
import subprocess
import sys
server = subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def exchange(message):
    server.stdin.write(json.dumps(message).encode('utf-8') + b'\n')
    server.stdin.flush()
    return json.loads(server.stdout.readline()) if 'id' in message else None
answers = [
    exchange({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
              'params': {'protocolVersion': '2025-11-25', 'capabilities': {},
                         'clientInfo': {'name': 'fake-provider', 'version': '1'}}}),
    exchange({'jsonrpc': '2.0', 'method': 'notifications/initialized'}),
    exchange({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}),
    exchange({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
              'params': {'name': 'echo', 'arguments': {'text': 'through the relay'}}}),
]
server.stdin.close()
print(json.dumps({'answers': answers, 'relay_exit': server.wait(timeout=20)}))
'''


class Lines:
    """Lines from a pipe, each read within a deadline."""

    def __init__(self, fd: int) -> None:
        self.fd = fd
        self.buffer = b''

    def readline(self, timeout: float = TIMEOUT) -> bytes:
        deadline = time.monotonic() + timeout
        while b'\n' not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('no line within the deadline')
            if select.select([self.fd], [], [], remaining)[0]:
                chunk = os.read(self.fd, 65536)
                if not chunk:
                    line, self.buffer = self.buffer, b''
                    return line
                self.buffer += chunk
        line, self.buffer = self.buffer.split(b'\n', 1)
        return line + b'\n'


class Bridge:
    """The real bridge process, started as the dispatch-frame scope starts
    it: the start line, then standard input kept open as the lifeline."""

    def __init__(self, grant: BridgeGrant, channel: Path) -> None:
        environment = dict(os.environ, PYTHONPATH=str(SOURCE), PYTHONDONTWRITEBYTECODE='1')
        self.process = subprocess.Popen(
            [sys.executable, '-B', '-m', 'workflow_coordinator.mcp_bridge'], cwd=channel.parent,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=environment, start_new_session=True)
        self.process.stdin.write(encode_start(grant, str(channel)))
        self.process.stdin.flush()
        self.stdout = Lines(self.process.stdout.fileno())
        self.ready = self.stdout.readline()

    def end_lifeline(self) -> None:
        self.process.stdin.close()

    def wait(self, timeout: float = TIMEOUT) -> int:
        return self.process.wait(timeout)

    def stderr(self) -> bytes:
        assert self.process.poll() is not None
        return self.process.stderr.read()

    def close(self) -> None:
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(TIMEOUT)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            stream.close()


@pytest.fixture
def service():
    handle = start_reference_server()
    try:
        yield handle
    finally:
        handle.stop()


@pytest.fixture
def start_bridge():
    started: list[Bridge] = []

    def start(grant: BridgeGrant, channel: Path) -> Bridge:
        bridge = Bridge(grant, channel)
        started.append(bridge)
        return bridge

    yield start
    for bridge in started:
        bridge.close()


def make_channel(root: Path) -> Path:
    channel = root / 'provider-channel' / 'INV-test'
    channel.mkdir(parents=True)
    return channel


def make_grant(root: Path, handle: ReferenceServerHandle, *, names=('reference',),
               tools=ALLOWED, token: str | None = None) -> BridgeGrant:
    log = root / 'mcp-bridge.jsonl'
    log.touch()
    return BridgeGrant(
        run_id='RUN-1', hop_id='H001', invocation_id='INV-test', phase='implement',
        call_log=str(log),
        services=tuple(
            ServiceStart(ServiceDeclaration(name=name, address=handle.url, tools=tools),
                         handle.read_token if token is None else token)
            for name in names))


def read_log(root: Path) -> list[dict]:
    return [json.loads(line) for line in (root / 'mcp-bridge.jsonl').read_bytes().splitlines()
            if line.strip()]


def fake_provider(root: Path) -> Path:
    path = root / 'fake-provider.py'
    path.write_text(FAKE_PROVIDER, encoding='utf-8')
    return path


def provider_argv(root: Path, channel: Path, service: str = 'reference') -> list[str]:
    """The fake provider, given exactly the stdio server command a provider
    adapter registers for this service (`BridgeEndpoint`)."""
    write_service_relay(str(channel), service)
    endpoint = BridgeEndpoint.of(str(channel), ServiceDeclaration(
        name=service, address='http://unused.invalid/mcp', tools=ALLOWED))
    return [sys.executable, '-B', str(fake_provider(root)), endpoint.command, *endpoint.args]


def test_the_process_is_ready_after_the_probe_and_stops_with_its_lifeline(
        tmp_path, service, start_bridge):
    channel = make_channel(tmp_path)
    grant = make_grant(tmp_path, service)
    bridge = start_bridge(grant, channel)
    assert bridge.ready == b'ready\n'
    assert (channel / socket_name('reference')).is_socket()
    bridge.end_lifeline()
    assert bridge.wait() == 0
    assert bridge.stderr() == b''
    assert not (channel / socket_name('reference')).exists()
    kinds = [record['kind'] for record in read_log(tmp_path)]
    assert kinds == ['initialize', 'tools_listed', 'upstream', 'service_stop', 'exit']


def test_a_provider_reaches_the_service_through_the_relay(tmp_path, service, start_bridge):
    channel = make_channel(tmp_path)
    grant = make_grant(tmp_path, service)
    bridge = start_bridge(grant, channel)
    assert bridge.ready == b'ready\n'
    completed = subprocess.run(
        provider_argv(tmp_path, channel), capture_output=True, text=True, timeout=TIMEOUT, check=True)
    reported = json.loads(completed.stdout)
    initialize, _, listed, called = reported['answers']
    assert initialize['result']['serverInfo']['name'] == 'reference'
    assert [tool['name'] for tool in listed['result']['tools']] == list(ALLOWED)
    assert called['result']['isError'] is False
    assert 'through the relay' in called['result']['content'][0]['text']
    bridge.end_lifeline()
    assert bridge.wait() == 0
    assert reported['relay_exit'] == 0
    records = read_log(tmp_path)
    kinds = [record['kind'] for record in records]
    assert kinds == ['initialize', 'tools_listed', 'upstream', 'connect', 'provider_initialize',
                     'provider_tools_listed', 'call', 'service_stop', 'exit']
    [call] = [record for record in records if record['kind'] == 'call']
    assert (call['service'], call['tool'], call['outcome']) == ('reference', 'echo', 'ok')
    assert 'arguments' not in call  # the digest alone, by the operator's setting
    [facts] = [record for record in records if record['kind'] == 'service_stop']
    assert (facts['calls'], facts['loss']) == (1, 'not observed')


def test_two_services_each_get_their_own_socket_and_relay(tmp_path, service, start_bridge):
    channel = make_channel(tmp_path)
    grant = make_grant(tmp_path, service, names=('first', 'second'))
    bridge = start_bridge(grant, channel)
    assert bridge.ready == b'ready\n'
    for name in ('first', 'second'):
        assert (channel / socket_name(name)).is_socket()
        write_service_relay(str(channel), name)
    assert sorted(path.name for path in channel.iterdir()) == [
        'mcp-first-relay.py', 'mcp-first.sock', 'mcp-second-relay.py', 'mcp-second.sock']
    bridge.end_lifeline()
    assert bridge.wait() == 0
    [exit_line] = [record for record in read_log(tmp_path) if record['kind'] == 'exit']
    assert (exit_line['services'], exit_line['delivered']) == (2, 2)


def test_a_probe_that_delivers_nothing_binds_nothing_and_records_its_facts(
        tmp_path, service, start_bridge):
    channel = make_channel(tmp_path)
    grant = make_grant(tmp_path, service)
    service.stop()
    bridge = start_bridge(grant, channel)
    assert bridge.ready == b'ready\n'
    assert list(channel.iterdir()) == []
    bridge.end_lifeline()
    assert bridge.wait() == 0
    records = read_log(tmp_path)
    [upstream] = [record for record in records if record['kind'] == 'upstream']
    assert upstream['outcome'] == 'unavailable'
    assert [record['kind'] for record in records] == ['upstream', 'service_stop', 'exit']


def test_a_start_line_the_process_cannot_parse_records_nothing_and_fails(
        tmp_path, service, start_bridge):
    channel = make_channel(tmp_path)
    (tmp_path / 'mcp-bridge.jsonl').touch()
    environment = dict(os.environ, PYTHONPATH=str(SOURCE), PYTHONDONTWRITEBYTECODE='1')
    completed = subprocess.run(
        [sys.executable, '-B', '-m', 'workflow_coordinator.mcp_bridge'], input=b'not a start line\n',
        capture_output=True, cwd=str(channel.parent), env=environment, timeout=TIMEOUT)
    assert completed.returncode == 1
    assert completed.stdout == b'' and completed.stderr == b''
    assert (tmp_path / 'mcp-bridge.jsonl').read_bytes() == b''


def test_no_token_and_no_path_reach_the_log_or_any_output(tmp_path, service, start_bridge):
    channel = make_channel(tmp_path)
    grant = make_grant(tmp_path, service)
    bridge = start_bridge(grant, channel)
    assert bridge.ready == b'ready\n'
    completed = subprocess.run(
        provider_argv(tmp_path, channel), capture_output=True, text=True, timeout=TIMEOUT, check=True)
    bridge.end_lifeline()
    assert bridge.wait() == 0
    text = (tmp_path / 'mcp-bridge.jsonl').read_text(encoding='utf-8')
    for secret in (service.read_token, service.scoped_token, service.control_token):
        assert secret not in text
        assert secret not in completed.stdout and secret not in completed.stderr
        assert secret not in bridge.stderr().decode('utf-8', errors='replace')
