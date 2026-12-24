"""Unit tests of the Git read sidecar's protocol and call log (S2 of
FTR-WFC-GIT-READ-MCP-SIDECAR).

TP-1 with a scripted client over the real channel socket, served in-process
by `GitReadServer` around a real `GitReader` whose Git processes are
simulated (no user namespace needed), plus the call-log fields, bounds and
failure behaviour (AC-S2-6, AC-S2-7), the lifeline, the connection rules,
the answer and error caps (AC-S2-9), the start line and the relay source.
The process-level tests TP-2 to TP-6 with the real sidecar process, the real
Git and the real ``bwrap`` are in
``tests/integration/test_git_read_server_process.py``.
"""

from __future__ import annotations

import ast
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import threading
import time
from types import SimpleNamespace

import pytest

from workflow_coordinator import git_read
from workflow_coordinator.git_read import (
    GitReadAnswer, GitReadGrant, GitReadRefusal, GitReader, GitResult, GitReadStartRefused, GitView, LIMITS, TOOLS,
    text_size,
)
from workflow_coordinator.implementation_identity import VERSION
from workflow_coordinator.git_read_server import (
    CLIENT_TEXT_CHARS, FATAL_MESSAGE_CHARS, INVALID_PARAMS, INVALID_REQUEST, LATEST_PROTOCOL_VERSION,
    MAX_CONNECTIONS, METHOD_NOT_FOUND, NOT_INITIALIZED, PARSE_ERROR, RELAY_INTERPRETER, RELAY_NAME, RELAY_SOURCE,
    SERVER_NAME, SOCKET_NAME, CallLog, GitReadServer, StartLineError, bind_channel_socket, encode_start, log_identity,
    parse_start, read_start_line, relay_argv, tool_definitions, write_relay,
)


pytestmark = pytest.mark.ftr("FTR-WFC-GIT-READ-MCP-SIDECAR")

HOP = 'a' * 40
BASE = 'b' * 40
BLOB = 'c' * 40
CONTENT = b'WFC-FILE-CONTENT-4711\n'
TIMEOUT = 10.0

# Exactly the fields of each call-log kind (design, call-log section; AC-S2-6).
IDENTITY = {'kind', 'run', 'hop', 'invocation'}
FIELDS = {
    'connect': set(),
    'initialize': {'offered_version', 'answered_version', 'client_name', 'client_version'},
    'tools_listed': {'tools', 'initialized_notification'},
    'call': {'sequence', 'tool', 'arguments', 'outcome', 'code', 'answered_bytes', 'answer_sha256', 'duration_ms'},
    'budget_exhausted': set(),
    'exit': {'calls', 'refused_after_budget', 'refused_connections'},
    'fatal': {'exception', 'message'},
}

# `initialize` params shaped as the clients' requests of probe OP-5.
CLAUDE_INITIALIZE = {'protocolVersion': '2025-11-25',
                     'capabilities': {'roots': {'listChanged': True}, 'elicitation': {'form': {}, 'url': {}}},
                     'clientInfo': {'name': 'claude-code', 'version': '2.1.322'}}
CODEX_INITIALIZE = {'protocolVersion': '2025-06-18',
                    'capabilities': {'experimental': {'codex/auth-change': {}}, 'elicitation': {}},
                    'clientInfo': {'name': 'codex-mcp-client', 'version': '0.172.0'}}


# -- fixtures -----------------------------------------------------------------

def make_grant(tmp_path: Path) -> GitReadGrant:
    common = tmp_path / 'repo.git'
    common.mkdir(exist_ok=True)
    log = tmp_path / 'run-state' / 'git-read.jsonl'
    log.parent.mkdir(exist_ok=True)
    log.touch()
    return GitReadGrant(repository='reference', run_id='RUN-1', hop_id='H001', invocation_id='INV-1',
                        phase='implement', git_dir=str(common), common_dir=str(common), hop_base=HOP,
                        run_baseline=BASE, call_log=str(log))


def simulated_git(args: tuple[str, ...]) -> GitResult:
    """Git's answers for a repository with one file, README.md."""
    if args[0] == 'ls-tree':
        return GitResult(0, f'100644 blob {BLOB}\tREADME.md\0'.encode(), b'', False)
    if args[:2] == ('cat-file', '-s'):
        return GitResult(0, f'{len(CONTENT)}\n'.encode(), b'', False)
    if args[:2] == ('cat-file', 'blob'):
        return GitResult(0, CONTENT, b'', False)
    if args[0] == 'log':
        return GitResult(0, b'', b'', False)
    raise AssertionError(f'unexpected Git call {args}')


def make_reader(tmp_path: Path, monkeypatch) -> GitReader:
    """A real reader whose Git processes are answered by `simulated_git`."""
    monkeypatch.setattr(git_read, '_run_git', lambda view, args: simulated_git(tuple(args)))
    grant = make_grant(tmp_path)
    return GitReader(grant, GitView('/absent/bwrap', '/absent/git', grant.git_dir, grant.common_dir),
                     git_version='2.47.3', object_format='sha1', run_branch='main')


class StubReader:
    """A reader that answers every call with ``produce(tool, arguments)``."""

    def __init__(self, grant: GitReadGrant, produce) -> None:
        self.grant = grant
        self.produce = produce
        self.calls = 0

    def call(self, tool, arguments=None):
        self.calls += 1
        return self.produce(tool, arguments)


def connect(channel: Path) -> socket.socket:
    """A client socket connected through the channel's directory descriptor,
    so the channel path's length does not matter here."""
    fd = os.open(channel, os.O_RDONLY | os.O_DIRECTORY)
    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(TIMEOUT)
        client.connect(f'/proc/self/fd/{fd}/{SOCKET_NAME}')
    finally:
        os.close(fd)
    return client


class Client:
    """A scripted MCP client. Every message it receives must be a response:
    the server never sends a request or a notification."""

    def __init__(self, channel: Path) -> None:
        self.socket = connect(channel)
        self.buffer = b''
        self.next_id = 0
        self.received: list[dict] = []

    def send_raw(self, data: bytes) -> None:
        self.socket.sendall(data)

    def send(self, message: dict) -> None:
        self.send_raw(json.dumps(message).encode('utf-8') + b'\n')

    def receive(self) -> dict | None:
        while b'\n' not in self.buffer:
            try:
                chunk = self.socket.recv(65536)
            except ConnectionResetError:
                chunk = b''
            if not chunk:
                assert not self.buffer, self.buffer
                return None
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b'\n', 1)
        message = json.loads(line)
        assert 'method' not in message and 'id' in message, message
        assert ('result' in message) != ('error' in message), message
        self.received.append(message)
        return message

    def request(self, method: str, params: object = None) -> dict:
        self.next_id += 1
        message: dict = {'jsonrpc': '2.0', 'id': self.next_id, 'method': method}
        if params is not None:
            message['params'] = params
        self.send(message)
        answer = self.receive()
        assert answer is not None and answer['id'] == self.next_id, answer
        return answer

    def notify(self, method: str) -> None:
        self.send({'jsonrpc': '2.0', 'method': method})

    def initialize(self, params: dict = CLAUDE_INITIALIZE) -> dict:
        return self.request('initialize', params)

    def start(self) -> None:
        self.initialize()
        self.notify('notifications/initialized')
        assert 'result' in self.request('tools/list')

    def call(self, tool: str, arguments: object = None) -> dict:
        params: dict = {'name': tool}
        if arguments is not None:
            params['arguments'] = arguments
        answer = self.request('tools/call', params)
        assert set(answer['result']) == {'content', 'isError'}, answer
        [content] = answer['result']['content']
        assert content['type'] == 'text'
        return answer['result']

    def closed_by_server(self) -> bool:
        return self.receive() is None

    def close(self) -> None:
        self.socket.close()


def text_of(result: dict) -> str:
    return result['content'][0]['text']


def read_log(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def check_fields(lines: list[dict], grant: GitReadGrant) -> None:
    for line in lines:
        assert set(line) == IDENTITY | FIELDS[line['kind']], line
        assert (line['run'], line['hop'], line['invocation']) == (grant.run_id, grant.hop_id, grant.invocation_id)


class Harness:
    """A server on a real channel socket, run in a thread like the sidecar's
    main loop, with a pipe as its lifeline."""

    def __init__(self, tmp_path: Path, reader, channel: Path | None = None) -> None:
        self.grant = reader.grant
        self.reader = reader
        self.channel = channel or tmp_path / 'channel'
        self.channel.mkdir(parents=True, exist_ok=True)
        self.log_path = Path(self.grant.call_log)
        self.log_fd = CallLog.open(str(self.log_path))
        self.forced: list[int] = []
        self.server = GitReadServer(reader, CallLog(self.log_fd, log_identity(self.grant)),
                                    bind_channel_socket(str(self.channel)), force_exit=self.forced.append)
        self.lifeline_read, self.lifeline_write = os.pipe()
        self.status: int | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        self.status = self.server.run(self.lifeline_read)

    def client(self) -> Client:
        return Client(self.channel)

    def end_lifeline(self) -> None:
        if self.lifeline_write is not None:
            os.close(self.lifeline_write)
            self.lifeline_write = None

    def stop(self) -> int | None:
        self.end_lifeline()
        self.thread.join(TIMEOUT)
        assert not self.thread.is_alive()
        return self.status

    def close(self) -> None:
        self.stop()
        os.close(self.lifeline_read)
        os.close(self.log_fd)

    def lines(self) -> list[dict]:
        lines = read_log(self.log_path)
        check_fields(lines, self.grant)
        return lines

    def kinds(self) -> list[str]:
        return [line['kind'] for line in self.lines()]


@pytest.fixture
def serve(tmp_path):
    started: list[Harness] = []

    def start(reader, channel: Path | None = None) -> Harness:
        harness = Harness(tmp_path, reader, channel)
        started.append(harness)
        return harness

    yield start
    for harness in started:
        harness.close()


# -- TP-1: initialize ---------------------------------------------------------

@pytest.mark.parametrize('params, answered', [
    (CLAUDE_INITIALIZE, '2025-11-25'),
    (CODEX_INITIALIZE, '2025-06-18'),
    ({**CLAUDE_INITIALIZE, 'protocolVersion': '2099-01-01'}, LATEST_PROTOCOL_VERSION),
])
def test_initialize_answers_the_offered_version_and_records_it(tmp_path, monkeypatch, serve, params, answered):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    answer = client.initialize(params)
    assert answer['result'] == {'protocolVersion': answered, 'capabilities': {'tools': {}},
                                'serverInfo': {'name': SERVER_NAME, 'version': VERSION}}
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'exit']
    assert lines[1]['offered_version'] == params['protocolVersion']
    assert lines[1]['answered_version'] == answered
    assert (lines[1]['client_name'], lines[1]['client_version']) == (params['clientInfo']['name'],
                                                                     params['clientInfo']['version'])


def test_a_client_that_disconnects_after_initialize_leaves_no_tools_listed_line(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    client.initialize()
    client.notify('notifications/initialized')
    client.close()
    assert harness.stop() == 0
    assert harness.kinds() == ['connect', 'initialize', 'exit']


def test_requests_before_the_initialize_answer_are_refused_and_record_nothing(tmp_path, monkeypatch, serve):
    reader = make_reader(tmp_path, monkeypatch)
    harness = serve(reader)
    client = harness.client()
    client.notify('notifications/initialized')  # before initialize: not recorded either
    for method, params in (('tools/list', None), ('tools/call', {'name': 'context'})):
        assert client.request(method, params)['error']['code'] == NOT_INITIALIZED
    assert client.request('initialize', {'clientInfo': {}})['error']['code'] == INVALID_PARAMS
    assert client.request('tools/list')['error']['code'] == NOT_INITIALIZED  # still not initialized
    assert client.request('ping')['result'] == {}
    client.initialize()
    listed = client.request('tools/list')
    assert [tool['name'] for tool in listed['result']['tools']] == list(TOOLS)
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'tools_listed', 'exit']
    assert lines[2]['initialized_notification'] is False
    assert reader.calls == 0


@pytest.mark.parametrize('notified', [True, False])
def test_the_first_tools_list_per_connection_writes_one_tools_listed_line(tmp_path, monkeypatch, serve, notified):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    client.initialize()
    if notified:
        client.notify('notifications/initialized')
    first = client.request('tools/list')
    second = client.request('tools/list', {'cursor': 'ignored'})
    assert first['result'] == second['result']
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'tools_listed', 'exit']
    assert lines[2]['tools'] == len(TOOLS) == 8
    assert lines[2]['initialized_notification'] is notified


# -- TP-1: tools/list ---------------------------------------------------------

def test_the_tool_schemas_are_closed_and_match_the_core_validation():
    tools = tool_definitions()
    assert [tool['name'] for tool in tools] == list(TOOLS)
    serialized = json.dumps(tools)
    assert 'maxResultSizeChars' not in serialized and '_meta' not in serialized
    for tool in tools:
        assert set(tool) == {'name', 'description', 'inputSchema'}
        assert 'HOP_BASE' in tool['description'] and 'provenance' in tool['description']
        schema = tool['inputSchema']
        assert schema['type'] == 'object' and schema['additionalProperties'] is False
        parameters = git_read._parameters(tool['name'])
        assert list(schema['properties']) == list(parameters)
        assert schema.get('required', []) == [name for name, parameter in parameters.items()
                                              if parameter.default is git_read._REQUIRED]
        for name, parameter in parameters.items():
            property_schema = schema['properties'][name]
            assert property_schema['description']
            expected_type = {'revision': 'string', 'path': 'string', 'tree_path': 'string', 'choice': 'string',
                             'paths': 'array', 'int': 'integer', 'bool': 'boolean'}[parameter.kind]
            assert property_schema['type'] == expected_type
            if parameter.kind == 'int':
                assert (property_schema['minimum'], property_schema['maximum']) == (parameter.minimum,
                                                                                    parameter.maximum)
            if parameter.kind == 'choice':
                assert property_schema['enum'] == list(parameter.choices)
            if parameter.kind == 'paths':
                assert property_schema['maxItems'] == LIMITS.paths_per_call


# -- TP-1: tools/call ---------------------------------------------------------

def test_a_successful_call_is_answered_with_its_text_and_recorded_before(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    client.start()
    result = client.call('read_file', {'path': 'README.md'})
    assert result['isError'] is False
    text = text_of(result)
    answer = json.loads(text)
    assert answer['provenance']['revisions'] == {'revision': HOP}
    assert answer['data']['content'] == CONTENT.decode()
    context = client.call('context')
    assert json.loads(text_of(context))['data']['hop_base'] == HOP
    assert harness.stop() == 0
    lines = harness.lines()
    calls = [line for line in lines if line['kind'] == 'call']
    encoded = text.encode('utf-8')
    assert calls[0] == {**calls[0], 'sequence': 1, 'tool': 'read_file', 'outcome': 'ok', 'code': None,
                        'answered_bytes': len(encoded), 'answer_sha256': hashlib.sha256(encoded).hexdigest()}
    assert calls[0]['arguments'] == {'revision': HOP, 'path': 'README.md', 'start_line': 1,
                                     'line_count': LIMITS.read_file_lines}
    assert isinstance(calls[0]['duration_ms'], int) and calls[0]['duration_ms'] >= 0
    assert (calls[1]['sequence'], calls[1]['tool']) == (2, 'context')
    assert lines[-1] == {**lines[-1], 'kind': 'exit', 'calls': 2, 'refused_after_budget': 0, 'refused_connections': 0}
    # metadata only: no answer content in the call log (MD-12)
    assert CONTENT.strip() not in harness.log_path.read_bytes()


def test_refused_calls_are_tool_errors_with_their_code_and_are_recorded(tmp_path, monkeypatch, serve):
    reader = make_reader(tmp_path, monkeypatch)
    harness = serve(reader)
    client = harness.client()
    client.start()
    cases = [('read_file', {'revision': 'main', 'path': 'README.md'}, git_read.INVALID_REVISION, 'read_file'),
             ('read_file', {'path': '../escape'}, git_read.INVALID_PATH, 'read_file'),
             ('log', {'unknown': 1}, git_read.INVALID_ARGUMENTS, 'log'),
             ('log', 'not an object', git_read.INVALID_ARGUMENTS, 'log'),
             ('status', {}, git_read.UNKNOWN_TOOL, None)]
    for tool, arguments, code, logged_tool in cases:
        result = client.call(tool, arguments)
        assert result['isError'] is True
        assert text_of(result).startswith(f'{code}: '), text_of(result)
        assert text_size(text_of(result)) <= LIMITS.error_chars
    assert harness.stop() == 0
    calls = [line for line in harness.lines() if line['kind'] == 'call']
    assert [(line['tool'], line['outcome'], line['code']) for line in calls] == [
        (logged_tool, 'refused', code) for _tool, _arguments, code, logged_tool in cases]
    assert [line['sequence'] for line in calls] == [1, 2, 3, 4, 5]
    assert all(line['arguments'] == {} for line in calls)  # nothing unvalidated is recorded
    assert reader.calls == 5


def test_ping_unknown_methods_and_notifications(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    client.start()
    assert client.request('ping')['result'] == {}
    for method in ('server/discover', 'resources/list', 'sampling/createMessage'):
        assert client.request(method)['error']['code'] == METHOD_NOT_FOUND
    client.notify('notifications/cancelled')
    client.notify('notifications/unknown')
    assert client.request('ping')['result'] == {}  # the notifications were not answered
    assert harness.stop() == 0
    assert harness.kinds() == ['connect', 'initialize', 'tools_listed', 'exit']


# -- TP-1: malformed, oversized and out-of-order frames (AC-S2-2) -------------

def test_malformed_frames_are_answered_or_dropped_without_changing_state(tmp_path, monkeypatch, serve):
    reader = make_reader(tmp_path, monkeypatch)
    harness = serve(reader)
    client = harness.client()
    answered = [
        (b'{not json', PARSE_ERROR, None),
        (b'\xff\xfe{}', PARSE_ERROR, None),
        (b'[' * 30_000 + b']' * 30_000, PARSE_ERROR, None),
        (b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]', INVALID_REQUEST, None),
        (b'42', INVALID_REQUEST, None),
        (b'{"id":5,"method":"ping"}', INVALID_REQUEST, 5),
        (b'{"jsonrpc":"1.0","id":"x","method":"ping"}', INVALID_REQUEST, 'x'),
        (b'{"jsonrpc":"2.0","id":true,"method":"ping"}', INVALID_REQUEST, None),
        (b'{"jsonrpc":"2.0","id":1.5,"method":"ping"}', INVALID_REQUEST, None),
        (b'{"jsonrpc":"2.0","id":null,"method":"ping"}', INVALID_REQUEST, None),
        (b'{"jsonrpc":"2.0","id":7,"method":5}', INVALID_REQUEST, 7),
        (b'{"jsonrpc":"2.0","id":8}', INVALID_REQUEST, 8),
        (b'{"jsonrpc":"2.0","id":9,"method":"tools/call","params":{"name":"context"}}', NOT_INITIALIZED, 9),
        (b'{"jsonrpc":"2.0","id":10,"method":"initialize","params":[]}', INVALID_PARAMS, 10),
    ]
    for line, code, identifier in answered:
        client.send_raw(line + b'\n')
        answer = client.receive()
        assert answer['error']['code'] == code and answer['id'] == identifier, (line[:60], answer)
    dropped = [b'', b'   ', b'{"jsonrpc":"2.0","id":11,"result":{}}', b'{"jsonrpc":"2.0","id":12,"error":{}}',
               b'{"jsonrpc":"2.0","method":"notifications/initialized"}']
    for line in dropped:
        client.send_raw(line + b'\n')
    assert client.request('ping')['result'] == {}
    assert harness.kinds() == ['connect']  # no state was recorded by any of it
    client.initialize()
    for params in (None, [], {'arguments': {}}, {'name': 5}):
        assert client.request('tools/call', params)['error']['code'] == INVALID_PARAMS
    assert client.request('tools/list', 5)['error']['code'] == INVALID_PARAMS
    assert client.request('initialize', CODEX_INITIALIZE)['error']['code'] == INVALID_REQUEST  # once per connection
    assert reader.calls == 0
    client.notify('notifications/initialized')
    client.request('tools/list')
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'tools_listed', 'exit']
    assert lines[1]['offered_version'] == CLAUDE_INITIALIZE['protocolVersion']
    assert lines[2]['initialized_notification'] is True


def test_an_over_long_line_is_answered_and_closes_the_connection(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    limit = LIMITS.request_line_bytes
    client = harness.client()
    ping = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
    client.send_raw(ping + b' ' * (limit - len(ping)) + b'\n')  # exactly at the limit: served
    assert client.receive()['result'] == {}
    client.send_raw(b'x' * (limit + 1))  # over it, before any newline
    answer = client.receive()
    assert answer['error']['code'] == INVALID_REQUEST and answer['id'] is None
    assert str(limit) in answer['error']['message']
    assert client.closed_by_server()
    again = harness.client()  # the server goes on serving
    again.start()
    assert again.call('context')['isError'] is False
    assert harness.stop() == 0
    assert harness.kinds() == ['connect', 'connect', 'initialize', 'tools_listed', 'call', 'exit']


def test_a_client_disconnecting_mid_call_neither_crashes_nor_loses_the_record(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    client.start()
    client.send({'jsonrpc': '2.0', 'id': 99, 'method': 'tools/call', 'params': {'name': 'context'}})
    client.close()
    again = harness.client()
    again.start()
    assert again.call('context')['isError'] is False
    assert harness.stop() == 0
    calls = [line for line in harness.lines() if line['kind'] == 'call']
    assert [line['sequence'] for line in calls] == [1, 2]


def test_a_request_id_that_is_not_valid_unicode_is_echoed_without_failing(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    client.send_raw(b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n')
    answer = client.receive()
    assert answer['id'] == '\ud800' and answer['result'] == {}
    assert harness.stop() == 0


# -- the answer and error caps (AC-S2-9) ---------------------------------------

def test_answers_and_error_texts_stay_within_their_caps(tmp_path, serve):
    grant = make_grant(tmp_path)
    at_cap = '"' + '\U0001F600' * ((LIMITS.answer_chars - 2) // 2) + '"'
    assert text_size(at_cap) == LIMITS.answer_chars
    long_message = '€' * LIMITS.error_chars
    results = {
        'at_cap': GitReadAnswer('context', at_cap, False, {}),
        'over_cap': GitReadAnswer('context', at_cap[:-1] + 'xx', False, {}),
        'long_refusal': GitReadRefusal('log', git_read.GIT_FAILED, long_message, {}),
        'timeout': GitReadRefusal('log', git_read.TIMEOUT, 'git log exceeded 15 s', {}),
        'surrogate': GitReadRefusal('log', git_read.INVALID_ARGUMENTS, 'unknown argument(s) for log: \ud800', {}),
    }
    reader = StubReader(grant, lambda tool, arguments: results[arguments['case']])
    harness = serve(reader)
    client = harness.client()
    client.start()
    answers = {case: client.call('context', {'case': case}) for case in results}
    assert text_of(answers['at_cap']) == at_cap and answers['at_cap']['isError'] is False
    for case in ('over_cap', 'long_refusal', 'timeout', 'surrogate'):
        assert answers[case]['isError'] is True
        assert text_size(text_of(answers[case])) <= LIMITS.error_chars
    assert text_of(answers['over_cap']).startswith('output_truncated: ')
    assert text_of(answers['long_refusal']).startswith('git_failed: ')
    assert text_of(answers['surrogate']).endswith('log: ?')
    assert harness.stop() == 0
    calls = {line['sequence']: line for line in harness.lines() if line['kind'] == 'call'}
    assert [(calls[n]['outcome'], calls[n]['code']) for n in range(1, 6)] == [
        ('ok', None), ('refused', 'output_truncated'), ('error', 'git_failed'), ('timeout', 'timeout'),
        ('refused', 'invalid_arguments')]
    for number, case in enumerate(results, start=1):
        encoded = text_of(answers[case]).encode('utf-8')
        assert calls[number]['answer_sha256'] == hashlib.sha256(encoded).hexdigest()
        assert calls[number]['answered_bytes'] == len(encoded)


# -- the per-Hop budget --------------------------------------------------------

def test_the_spent_budget_is_recorded_once_and_later_refusals_are_counted(tmp_path, monkeypatch, serve):
    monkeypatch.setattr(git_read, 'LIMITS', replace(LIMITS, calls_per_hop=2))
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    client.start()
    results = [client.call('context') for _ in range(4)]
    assert [result['isError'] for result in results] == [False, False, True, True]
    assert text_of(results[2]).startswith('budget_exhausted: ')
    client.close()
    again = harness.client()  # the budget is per Hop, not per connection
    again.start()
    assert text_of(again.call('context')).startswith('budget_exhausted: ')
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'tools_listed', 'call', 'call',
                                                'budget_exhausted', 'connect', 'initialize', 'tools_listed', 'exit']
    assert lines[-1] == {**lines[-1], 'calls': 2, 'refused_after_budget': 3}


# -- the call log: bounds and failure (AC-S2-6, AC-S2-7) ----------------------

def test_a_call_line_is_bounded_by_the_path_byte_cap(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    big_client = {'protocolVersion': '2025-11-25', 'clientInfo': {'name': 'n' * 20_000, 'version': 'ü' * 5_000}}
    client.initialize(big_client)
    client.request('tools/list')
    # 32 paths of 512 bytes of UTF-8 each, exactly the path-byte cap per call
    paths = [f'{index:02d}' + 'ü' * 254 + '/p' for index in range(LIMITS.paths_per_call)]
    assert sum(len(path.encode()) for path in paths) == LIMITS.path_bytes_per_call
    result = client.call('log', {'paths': paths})
    assert result['isError'] is False
    assert harness.stop() == 0
    raw = harness.log_path.read_bytes().splitlines()
    lines = harness.lines()
    initialize = lines[1]
    assert len(initialize['client_name']) <= CLIENT_TEXT_CHARS and len(initialize['client_version']) <= CLIENT_TEXT_CHARS
    [call_line] = [raw[index] for index, line in enumerate(lines) if line['kind'] == 'call']
    assert json.loads(call_line)['arguments']['paths'] == paths
    assert len(call_line) < 20 * 1024
    assert max(len(line) for line in raw) == len(call_line)


def test_a_failed_log_write_refuses_that_and_every_later_call(tmp_path, monkeypatch, serve):
    reader = make_reader(tmp_path, monkeypatch)
    harness = serve(reader)
    client = harness.client()
    client.start()
    assert client.call('context')['isError'] is False
    # Act on the already open descriptor: a read-only one in its place makes
    # every write fail (changing the file's permissions would not).
    read_only = os.open(os.devnull, os.O_RDONLY)
    os.dup2(read_only, harness.log_fd)
    os.close(read_only)
    failed = client.call('context')
    assert failed['isError'] is True and text_of(failed).startswith('log_unavailable: ')
    assert reader.calls == 2  # this call ran, but its answer never left
    later = client.call('read_file', {'path': 'README.md'})
    assert text_of(later).startswith('log_unavailable: ')
    assert reader.calls == 2  # later calls are refused without running
    assert 'result' in client.request('tools/list')
    assert harness.stop() == 0
    assert harness.kinds() == ['connect', 'initialize', 'tools_listed', 'call']  # nothing after the failure


# -- lifeline and fatal --------------------------------------------------------

def test_the_lifeline_end_stops_the_server_with_an_exit_line(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    client = harness.client()
    client.start()
    client.call('context')
    socket_path = harness.channel / SOCKET_NAME
    assert stat.S_ISSOCK(socket_path.lstat().st_mode)
    began = time.monotonic()
    assert harness.stop() == 0
    assert time.monotonic() - began < 2.0
    assert harness.forced == []
    assert harness.lines()[-1] == {**harness.lines()[-1], 'kind': 'exit', 'calls': 1}
    assert not os.path.lexists(socket_path)
    with pytest.raises(OSError):
        connect(harness.channel)


def test_the_lifeline_end_during_a_call_ends_the_process_within_two_seconds(tmp_path, serve):
    entered, release = threading.Event(), threading.Event()

    def blocking(tool, arguments):
        entered.set()
        release.wait(TIMEOUT)
        return GitReadAnswer('context', '{}', False, {})

    harness = serve(StubReader(make_grant(tmp_path), blocking))
    client = harness.client()
    client.start()
    client.send({'jsonrpc': '2.0', 'id': 50, 'method': 'tools/call', 'params': {'name': 'context'}})
    assert entered.wait(TIMEOUT)
    began = time.monotonic()
    harness.end_lifeline()
    while not harness.forced and time.monotonic() - began < TIMEOUT:
        time.sleep(0.01)
    assert harness.forced == [0] and time.monotonic() - began < 2.0
    assert harness.kinds()[-1] == 'exit'
    release.set()
    assert harness.stop() == 0
    assert harness.kinds() == ['connect', 'initialize', 'tools_listed', 'exit']  # nothing after exit


def test_an_unexpected_exception_ends_the_server_with_one_bounded_fatal_line(tmp_path, serve):
    def failing(tool, arguments):
        raise RuntimeError('boom ' * 2_000)

    harness = serve(StubReader(make_grant(tmp_path), failing))
    client = harness.client()
    client.start()
    client.send({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'context'}})
    assert client.closed_by_server()
    harness.thread.join(TIMEOUT)
    assert harness.status == 1
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'tools_listed', 'fatal']
    assert lines[-1]['exception'] == 'RuntimeError'
    assert text_size(lines[-1]['message']) <= FATAL_MESSAGE_CHARS
    assert not os.path.lexists(harness.channel / SOCKET_NAME)
    assert harness.stop() == 1
    assert harness.kinds()[-1] == 'fatal'  # the lifeline's end adds no exit line


# -- connections (TP-5's rules, in-process) -----------------------------------

def test_one_client_at_a_time_reconnection_and_the_connection_cap(tmp_path, monkeypatch, serve):
    harness = serve(make_reader(tmp_path, monkeypatch))
    first = harness.client()
    first.start()
    first.call('context')
    concurrent = harness.client()
    assert concurrent.closed_by_server()  # closed at once while the first is open
    assert first.call('context')['isError'] is False  # the first is unaffected
    first.close()
    second = harness.client()  # a provider's reconnection is served
    second.start()
    assert second.call('context')['isError'] is False
    second.close()
    for _ in range(MAX_CONNECTIONS - 2):
        client = harness.client()
        assert client.request('ping')['result'] == {}
        client.close()
    ninth = harness.client()
    assert ninth.closed_by_server()
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines].count('connect') == MAX_CONNECTIONS
    assert [line['kind'] for line in lines][:9] == ['connect', 'initialize', 'tools_listed', 'call', 'call',
                                                    'connect', 'initialize', 'tools_listed', 'call']
    assert [line['sequence'] for line in lines if line['kind'] == 'call'] == [1, 2, 3]
    assert lines[-1] == {**lines[-1], 'kind': 'exit', 'calls': 3, 'refused_connections': 2}


class RefusedConnection:
    """The accepted socket of a connection the server must refuse. It records
    the server's refusal count at the moment `close` is called: the client sees
    its end of file only after that call, so a count taken here is the count
    every observer of that end of file can rely on."""

    def __init__(self, refusals) -> None:
        self.refusals = refusals
        self.counted_when_closed: int | None = None

    def close(self) -> None:
        self.counted_when_closed = self.refusals()


@pytest.mark.parametrize('reason', ['a_connection_is_open', 'the_connection_cap_is_spent'])
def test_a_refused_connection_is_counted_before_it_is_closed(reason):
    # `_accept` is driven directly, without a thread or a client, so the order
    # of the two steps is observed instead of raced: the end of file a client
    # sees must imply the counted refusal (the terminal `exit` line is written
    # as soon as the lifeline ends, and a count taken after the close can be
    # missed by it).
    refused = RefusedConnection(lambda: server._refused_connections)
    listener = SimpleNamespace(accept=lambda: (refused, None))
    server = GitReadServer(None, None, SimpleNamespace(listener=listener))  # a refusal touches neither
    if reason == 'a_connection_is_open':
        server._connection = object()
    else:
        server._accepted = MAX_CONNECTIONS
    server._accept(None)  # a refusal never uses the selector
    assert refused.counted_when_closed == 1
    assert server._refused_connections == 1


# -- the channel socket ---------------------------------------------------------

def test_the_socket_is_bound_relative_to_a_long_channel_with_mode_0600(tmp_path):
    channel = tmp_path / ('c' * 100) / ('h' * 100)
    channel.mkdir(parents=True)
    assert len(str(channel / SOCKET_NAME).encode()) > 108
    cwd = os.getcwd()
    bound = bind_channel_socket(str(channel))
    try:
        assert os.getcwd() == cwd
        info = (channel / SOCKET_NAME).lstat()
        assert stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
        with pytest.raises(OSError):
            bind_channel_socket(str(channel))  # an existing name is never reused
        client = connect(channel)
        client.close()
    finally:
        bound.listener.close()
        bound.remove()
        os.close(bound.channel_fd)
    assert not os.path.lexists(channel / SOCKET_NAME)


def test_removal_leaves_a_name_that_is_no_longer_the_sockets(tmp_path):
    channel = tmp_path / 'channel'
    channel.mkdir()
    bound = bind_channel_socket(str(channel))
    try:
        os.unlink(channel / SOCKET_NAME)
        (channel / SOCKET_NAME).write_text('an agent put this here')
        bound.remove()
        assert (channel / SOCKET_NAME).read_text() == 'an agent put this here'
    finally:
        bound.listener.close()
        os.close(bound.channel_fd)


# -- the start line -------------------------------------------------------------

def test_the_start_line_round_trips_and_is_validated_completely(tmp_path):
    grant = make_grant(tmp_path)
    channel = str(tmp_path / 'channel')
    line = encode_start(grant, channel)
    assert line.endswith(b'\n') and line.count(b'\n') == 1
    start = parse_start(line[:-1])
    assert (start.grant, start.channel) == (grant, channel)
    record = json.loads(line)
    bad = [b'not json', b'[]', json.dumps({'grant': record['grant']}).encode(),
           json.dumps({**record, 'extra': 1}).encode(),
           json.dumps({**record, 'grant': {**record['grant'], 'extra': 1}}).encode(),
           json.dumps({**record, 'channel': 'relative/channel'}).encode(),
           json.dumps({**record, 'channel': channel + '/../x'}).encode(),
           json.dumps({**record, 'channel': '/'}).encode()]
    for value in bad:
        with pytest.raises(StartLineError):
            parse_start(value)
    with pytest.raises(GitReadStartRefused):
        parse_start(json.dumps({**record, 'grant': {**record['grant'], 'hop_base': 'HEAD'}}).encode())


def test_the_start_line_is_read_without_a_buffer_and_bounded():
    read, write = os.pipe()
    os.write(write, b'{"first": 1}\nmore lifeline bytes')
    assert read_start_line(read) == b'{"first": 1}'
    os.close(write)
    os.close(read)
    read, write = os.pipe()
    os.write(write, b'no newline')
    os.close(write)
    with pytest.raises(StartLineError):
        read_start_line(read)
    os.close(read)
    read, write = os.pipe()

    def feed() -> None:
        try:
            os.write(write, b'x' * (70 * 1024))
        except BrokenPipeError:
            pass
        finally:
            os.close(write)

    writer = threading.Thread(target=feed)
    writer.start()
    with pytest.raises(StartLineError):
        read_start_line(read)
    os.close(read)
    writer.join(TIMEOUT)


# -- the relay ------------------------------------------------------------------

def test_the_relay_is_standard_library_python_3_6_and_written_once(tmp_path):
    tree = ast.parse(RELAY_SOURCE, feature_version=(3, 6))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert imported == {'os', 'socket', 'sys', 'threading'}
    assert not any(isinstance(node, ast.ImportFrom) for node in ast.walk(tree))
    assert repr(SOCKET_NAME) in RELAY_SOURCE
    channel = tmp_path / 'channel'
    channel.mkdir()
    path = write_relay(str(channel))
    assert path == str(channel / RELAY_NAME)
    assert (channel / RELAY_NAME).read_text() == RELAY_SOURCE
    assert stat.S_IMODE((channel / RELAY_NAME).stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        write_relay(str(channel))
    assert relay_argv(str(channel)) == [RELAY_INTERPRETER, '-I', '-S', '-B', path, str(channel)]
