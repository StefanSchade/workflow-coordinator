"""Unit tests of the retrieval sidecar's protocol and call log (slice CX4a of
FTR-WFC-CONTEXT-SCULPTING).

The Git read sidecar's TP-1 for ``wfc_retrieval``: a scripted client over the
real channel socket, served in-process by `RetrievalServer` around a real
`retrieval.Retriever` on a real temporary repository, whose Git processes run
through the confined runner with a fake ``bwrap`` that only reports a child
(as in ``test_retrieval_core.py``), so no user namespace is needed. Beside it:
the closed tool schemas and their discovery wording, the call-log kinds and
fields -- metadata and provenance, never answer content (CS-MD-12) -- and
their bounds, the failed log write, the lifeline, the connection rules, the
answer and error caps, the start line, the relay, the endpoint, the module's
imports, and `main` as a process with the fake ``bwrap`` (the ``snapshot``
line before ``ready``, the lifeline, refused starts). The process tests with
the real ``bwrap`` (TP-2 to TP-6) and the relay through a real view (TX-21)
are in ``tests/integration/test_retrieval_server_process.py``.
"""

from __future__ import annotations

import ast
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from tests.unit import test_git_read_server as git_server_tests
from tests.unit.test_git_read_server import CLAUDE_INITIALIZE, CODEX_INITIALIZE, read_log, text_of
from tests.unit.test_retrieval_core import (
    GUIDE, build_repository, grant_for, install_fake_bwrap, plain_grant, reference,
)
from workflow_coordinator import git_read_server, retrieval, retrieval_server
from workflow_coordinator.git_read import text_size
from workflow_coordinator.git_read_server import (
    CLIENT_TEXT_CHARS, FATAL_MESSAGE_CHARS, INVALID_PARAMS, INVALID_REQUEST, LATEST_PROTOCOL_VERSION,
    MAX_CONNECTIONS, METHOD_NOT_FOUND, NOT_INITIALIZED, PARSE_ERROR, READY_LINE, RELAY_INTERPRETER, CallLog,
    StartLineError,
)
from workflow_coordinator.implementation_identity import VERSION
from workflow_coordinator.retrieval import (
    LIMITS, TOOLS, RetrievalAnswer, RetrievalGrant, RetrievalRefusal, RetrievalStartRefused, ServedRoot,
)
from workflow_coordinator.retrieval_server import (
    PROVIDER_CALL_TIMEOUT_SECONDS, PROVIDER_STARTUP_TIMEOUT_SECONDS, RELAY_NAME, RELAY_SOURCE, SERVER_NAME,
    SOCKET_NAME, RetrievalEndpoint, RetrievalServer, bind_channel_socket, encode_start, log_identity,
    parse_start, relay_argv, tool_definitions, write_relay,
)


pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

TIMEOUT = 10.0
SOURCE = Path(retrieval_server.__file__).resolve().parents[1]
GUIDE_PATH = 'docs/cold/guide.adoc'

# Exactly the fields of each kind the sidecar writes (design, call-log section;
# AC-CX4-6). ``start`` and ``stop`` are the Coordinator's (CX4b).
IDENTITY = {'kind', 'run', 'hop', 'invocation'}
FIELDS = {
    'snapshot': {'roots', 'entries', 'text_bytes', 'read_bytes', 'peak_output_bytes', 'build_seconds',
                 'unicode_version'},
    'connect': set(),
    'initialize': {'offered_version', 'answered_version', 'client_name', 'client_version'},
    'tools_listed': {'tools', 'initialized_notification'},
    'call': {'sequence', 'tool', 'arguments', 'sources', 'records', 'outcome', 'code', 'answered_bytes',
             'answer_sha256', 'duration_ms'},
    'budget_exhausted': set(),
    'exit': {'calls', 'refused_after_budget', 'refused_connections'},
    'fatal': {'exception', 'message'},
}

# The closed input schemas of the design's six tools, without descriptions.
_PATH = {'type': 'string', 'minLength': 1}
_TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 200}
_OFFSET = {'type': 'integer', 'minimum': 0, 'maximum': 10_000_000, 'default': 0}
SCHEMAS = {
    'context': ({}, []),
    'list': ({'path': _PATH, 'offset': _OFFSET,
              'limit': {'type': 'integer', 'minimum': 1, 'maximum': 250, 'default': 250}}, []),
    'find': ({'query': _TEXT, 'path': _PATH, 'offset': _OFFSET,
              'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'default': 100}}, ['query']),
    'search': ({'query': _TEXT, 'path': _PATH, 'case_sensitive': {'type': 'boolean', 'default': False},
                'context_lines': {'type': 'integer', 'minimum': 0, 'maximum': 2, 'default': 0}, 'offset': _OFFSET,
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100, 'default': 100}}, ['query']),
    'outline': ({'path': _PATH, 'offset': _OFFSET}, ['path']),
    'read': ({'path': _PATH, 'section': _TEXT, 'start_line': {'type': 'integer', 'minimum': 1, 'maximum': 10_000_000},
              'line_count': {'type': 'integer', 'minimum': 1, 'maximum': 500, 'default': 500}}, ['path']),
}


# -- fixtures -----------------------------------------------------------------

def connect(channel: Path) -> socket.socket:
    """A client socket connected to `SOCKET_NAME` through the channel's
    directory descriptor, so the channel path's length does not matter."""
    fd = os.open(channel, os.O_RDONLY | os.O_DIRECTORY)
    try:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(TIMEOUT)
        client.connect(f'/proc/self/fd/{fd}/{SOCKET_NAME}')
    finally:
        os.close(fd)
    return client


class Client(git_server_tests.Client):
    """The Git read sidecar tests' scripted client, connected to this
    sidecar's socket. Every message it receives must be a response."""

    def __init__(self, channel: Path) -> None:
        self.socket = connect(channel)
        self.buffer = b''
        self.next_id = 0
        self.received: list[dict] = []


def check_fields(lines: list[dict], grant: RetrievalGrant) -> None:
    for line in lines:
        assert set(line) == IDENTITY | FIELDS[line['kind']], line
        assert (line['run'], line['hop'], line['invocation']) == (grant.run_id, grant.hop_id, grant.invocation_id)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def blob_of(retriever: retrieval.Retriever, path: str) -> str:
    return next(entry.object_id for entry in retriever.snapshot.entries if entry.path == path)


class StubRetriever:
    """A retriever that answers every call with ``produce(tool, arguments)``."""

    def __init__(self, grant: RetrievalGrant, produce) -> None:
        self.grant = grant
        self.produce = produce
        self.calls = 0

    def call(self, tool, arguments=None):
        self.calls += 1
        return self.produce(tool, arguments)


def stub_grant(tmp_path: Path) -> RetrievalGrant:
    log = tmp_path / 'run-state' / 'retrieval.jsonl'
    log.parent.mkdir(exist_ok=True)
    log.touch()
    return plain_grant(call_log=str(log))


class Harness:
    """A server on a real channel socket, run in a thread like the sidecar's
    main loop, with a pipe as its lifeline."""

    def __init__(self, tmp_path: Path, retriever, channel: Path | None = None) -> None:
        self.grant = retriever.grant
        self.retriever = retriever
        self.channel = channel or tmp_path / 'channel'
        self.channel.mkdir(parents=True, exist_ok=True)
        self.log_path = Path(self.grant.call_log)
        self.log_fd = CallLog.open(str(self.log_path))
        self.forced: list[int] = []
        self.server = RetrievalServer(retriever, CallLog(self.log_fd, log_identity(self.grant)),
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

    def start(retriever, channel: Path | None = None) -> Harness:
        harness = Harness(tmp_path, retriever, channel)
        started.append(harness)
        return harness

    yield start
    for harness in started:
        harness.close()


@pytest.fixture
def retriever(tmp_path, monkeypatch) -> retrieval.Retriever:
    """A real retriever on the core tests' reference repository: served roots
    ``docs/cold`` (with ``docs/cold/visible`` in view and ``docs/cold/reviews``
    hidden) and ``docs/other``."""
    install_fake_bwrap(tmp_path, monkeypatch)
    return retrieval.start(grant_for(reference(tmp_path)))


# -- TP-1: initialize -----------------------------------------------------------

@pytest.mark.parametrize('params, answered', [
    (CLAUDE_INITIALIZE, '2025-11-25'),
    (CODEX_INITIALIZE, '2025-06-18'),
    ({**CLAUDE_INITIALIZE, 'protocolVersion': '2099-01-01'}, LATEST_PROTOCOL_VERSION),
])
def test_initialize_answers_the_offered_version_and_records_it(retriever, serve, params, answered):
    harness = serve(retriever)
    client = harness.client()
    answer = client.initialize(params)
    assert answer['result'] == {'protocolVersion': answered, 'capabilities': {'tools': {}},
                                'serverInfo': {'name': 'wfc_retrieval', 'version': VERSION}}
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'exit']
    assert lines[1]['offered_version'] == params['protocolVersion']
    assert lines[1]['answered_version'] == answered
    assert (lines[1]['client_name'], lines[1]['client_version']) == (params['clientInfo']['name'],
                                                                     params['clientInfo']['version'])


def test_a_client_that_disconnects_after_initialize_leaves_no_tools_listed_line(retriever, serve):
    harness = serve(retriever)
    client = harness.client()
    client.initialize()
    client.notify('notifications/initialized')
    client.close()
    assert harness.stop() == 0
    assert harness.kinds() == ['connect', 'initialize', 'exit']


def test_requests_before_the_initialize_answer_are_refused_and_record_nothing(tmp_path, serve):
    stub = StubRetriever(stub_grant(tmp_path), lambda tool, arguments: pytest.fail('no call may run'))
    harness = serve(stub)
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
    assert stub.calls == 0


@pytest.mark.parametrize('notified', [True, False])
def test_the_first_tools_list_per_connection_writes_one_tools_listed_line(retriever, serve, notified):
    harness = serve(retriever)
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
    assert lines[2]['tools'] == len(TOOLS) == 6
    assert lines[2]['initialized_notification'] is notified


# -- TP-1: tools/list -----------------------------------------------------------

def test_the_tool_schemas_are_exactly_the_designed_closed_schemas():
    tools = tool_definitions()
    assert [tool['name'] for tool in tools] == list(TOOLS) == ['context', 'list', 'find', 'search', 'outline',
                                                               'read']
    for tool in tools:
        assert set(tool) == {'name', 'description', 'inputSchema'}
        schema = tool['inputSchema']
        properties, required = SCHEMAS[tool['name']]
        assert schema['type'] == 'object' and schema['additionalProperties'] is False
        assert set(schema) == {'type', 'properties', 'additionalProperties'} | ({'required'} if required else set())
        assert schema.get('required', []) == required
        assert {name: {key: value for key, value in item.items() if key != 'description'}
                for name, item in schema['properties'].items()} == properties
        assert all(item['description'] for item in schema['properties'].values())


def test_the_tool_schemas_are_built_from_the_core_validation_table():
    for tool in tool_definitions():
        parameters = retrieval._parameters(tool['name'])
        schema = tool['inputSchema']
        assert list(schema['properties']) == list(parameters)
        assert schema.get('required', []) == [name for name, parameter in parameters.items()
                                              if parameter.default is retrieval._REQUIRED]
        for name, parameter in parameters.items():
            item = schema['properties'][name]
            if parameter.kind == 'int':
                assert (item['minimum'], item['maximum']) == (parameter.minimum, parameter.maximum)
            if parameter.kind == 'query':
                assert item['maxLength'] == LIMITS.query_chars


def test_the_tool_descriptions_state_what_is_served_and_nothing_else():
    serialized = json.dumps(tool_definitions())
    assert 'maxResultSizeChars' not in serialized and '_meta' not in serialized
    for tool in tool_definitions():
        description = tool['description']
        # discovery without steering (CS-MD-4): what the server serves, and
        # that context lists the served roots
        assert "serves committed repository content that is outside this Hop's filesystem view" in description
        assert 'served roots that context lists' in description
        assert 'never the worktree or the index' in description
        assert 'provenance' in description
    text = serialized.lower()
    for word in ('confidential', 'secret', 'inaccessible', 'hidden', 'should', 'please', 'relevant'):
        assert word not in text, word


# -- TP-1: tools/call -----------------------------------------------------------

def test_a_successful_call_is_answered_and_recorded_before_with_metadata_only(retriever, serve):
    harness = serve(retriever)
    client = harness.client()
    client.start()
    blob = blob_of(retriever, GUIDE_PATH)
    result = client.call('read', {'path': GUIDE_PATH})
    assert result['isError'] is False
    text = text_of(result)
    answer = json.loads(text)
    assert answer['provenance']['sources'] == [{'path': GUIDE_PATH, 'blob': blob}]
    assert answer['data']['content'] == GUIDE
    # the call's line is in the file by the time its answer has arrived
    last = read_log(harness.log_path)[-1]
    assert (last['kind'], last['sequence'], last['answer_sha256']) == ('call', 1, digest(text))
    searched = client.call('search', {'query': 'detail line'})
    hits = json.loads(text_of(searched))['data']['hits']
    assert [(hit['path'], hit['text']) for hit in hits] == [(GUIDE_PATH, 'detail line one'),
                                                            (GUIDE_PATH, 'detail line two')]
    context = client.call('context')
    assert json.loads(text_of(context))['data']['hop_base'] == retriever.grant.hop_base
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'tools_listed', 'call', 'call', 'call',
                                                'exit']
    read_line, search_line, context_line = lines[3:6]
    assert read_line == {**read_line, 'sequence': 1, 'tool': 'read', 'sources': [{'path': GUIDE_PATH, 'blob': blob}],
                         'records': GUIDE.count('\n'), 'outcome': 'ok', 'code': None,
                         'answered_bytes': len(text.encode('utf-8')), 'answer_sha256': digest(text)}
    assert read_line['arguments'] == {'path': GUIDE_PATH, 'section': None, 'start_line': 1,
                                      'line_count': LIMITS.read_lines}
    assert isinstance(read_line['duration_ms'], int) and read_line['duration_ms'] >= 0
    # the search term is recorded with the normalized arguments
    assert search_line == {**search_line, 'sequence': 2, 'tool': 'search', 'records': 2,
                           'sources': [{'path': GUIDE_PATH, 'blob': blob}], 'outcome': 'ok',
                           'answer_sha256': digest(text_of(searched))}
    assert search_line['arguments'] == {'query': 'detail line', 'path': None, 'case_sensitive': False,
                                        'context_lines': 0, 'offset': 0, 'limit': LIMITS.search_page}
    assert context_line == {**context_line, 'sequence': 3, 'tool': 'context', 'arguments': {}, 'sources': [],
                            'records': 0, 'outcome': 'ok'}
    assert lines[-1] == {**lines[-1], 'kind': 'exit', 'calls': 3, 'refused_after_budget': 0,
                         'refused_connections': 0}
    # metadata only: no answer content in the call log (CS-MD-12)
    log = harness.log_path.read_bytes()
    for content in ('The Straße is long', 'detail line one', 'detail line two', 'STRASSE in capitals',
                    '= The Guide'):
        assert content.encode('utf-8') not in log, content


def test_a_page_records_the_entries_it_holds(retriever, serve):
    harness = serve(retriever)
    client = harness.client()
    client.start()
    result = client.call('list', {'path': 'docs/cold', 'limit': 2})
    data = json.loads(text_of(result))
    assert data['truncated'] is False and data['data']['next_offset'] == 2 and len(data['data']['entries']) == 2
    assert harness.stop() == 0
    [line] = [line for line in harness.lines() if line['kind'] == 'call']
    assert (line['outcome'], line['code'], line['records']) == ('ok', None, 2)
    assert line['sources'] == [{'path': entry['path'], 'blob': entry['blob']} for entry in data['data']['entries']]


def test_refused_calls_are_tool_errors_with_their_code_and_are_recorded(retriever, serve):
    harness = serve(retriever)
    client = harness.client()
    client.start()
    unvalidated: dict = {}
    cases = [
        ('read', {'path': '../escape'}, retrieval.INVALID_PATH, 'read', unvalidated),
        ('list', {'unknown': 1}, retrieval.INVALID_ARGUMENTS, 'list', unvalidated),
        ('list', 'not an object', retrieval.INVALID_ARGUMENTS, 'list', unvalidated),
        ('status', {}, retrieval.INVALID_ARGUMENTS, None, unvalidated),
        ('find', {'query': 'x' * (LIMITS.query_chars + 1)}, retrieval.INVALID_ARGUMENTS, 'find', unvalidated),
        ('read', {'path': 'README.md'}, retrieval.NOT_SERVED, 'read',
         {'path': 'README.md', 'section': None, 'start_line': None, 'line_count': LIMITS.read_lines}),
        ('list', {'path': 'docs/cold/reviews'}, retrieval.NOT_SERVED, 'list',
         {'path': 'docs/cold/reviews', 'offset': 0, 'limit': LIMITS.list_page}),
        ('read', {'path': GUIDE_PATH, 'section': 'absent'}, retrieval.SECTION_NOT_FOUND, 'read',
         {'path': GUIDE_PATH, 'section': 'absent', 'start_line': None, 'line_count': LIMITS.read_lines}),
    ]
    for tool, arguments, code, _logged_tool, _logged in cases:
        result = client.call(tool, arguments)
        assert result['isError'] is True
        assert text_of(result).startswith(f'{code}: '), text_of(result)
        assert text_size(text_of(result)) <= LIMITS.error_chars
    assert harness.stop() == 0
    calls = [line for line in harness.lines() if line['kind'] == 'call']
    assert [(line['tool'], line['outcome'], line['code'], line['arguments']) for line in calls] == [
        (logged_tool, 'refused', code, logged) for _tool, _arguments, code, logged_tool, logged in cases]
    assert all((line['sources'], line['records']) == ([], 0) for line in calls)
    assert [line['sequence'] for line in calls] == list(range(1, len(cases) + 1))
    assert b'secret-review' not in harness.log_path.read_bytes()


def test_ping_unknown_methods_and_notifications(retriever, serve):
    harness = serve(retriever)
    client = harness.client()
    client.start()
    assert client.request('ping')['result'] == {}
    for method in ('server/discover', 'resources/list', 'prompts/list', 'sampling/createMessage'):
        assert client.request(method)['error']['code'] == METHOD_NOT_FOUND
    client.notify('notifications/cancelled')
    client.notify('notifications/unknown')
    assert client.request('ping')['result'] == {}  # the notifications were not answered
    assert harness.stop() == 0
    assert harness.kinds() == ['connect', 'initialize', 'tools_listed', 'exit']


# -- TP-1: malformed, oversized and out-of-order frames ------------------------

def test_malformed_frames_are_answered_or_dropped_without_changing_state(tmp_path, serve):
    stub = StubRetriever(stub_grant(tmp_path), lambda tool, arguments: pytest.fail('no call may run'))
    harness = serve(stub)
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
    for line in (b'', b'   ', b'{"jsonrpc":"2.0","id":11,"result":{}}', b'{"jsonrpc":"2.0","id":12,"error":{}}',
                 b'{"jsonrpc":"2.0","method":"notifications/initialized"}'):
        client.send_raw(line + b'\n')
    assert client.request('ping')['result'] == {}
    assert harness.kinds() == ['connect']  # no state was recorded by any of it
    client.initialize()
    for params in (None, [], {'arguments': {}}, {'name': 5}):
        assert client.request('tools/call', params)['error']['code'] == INVALID_PARAMS
    assert client.request('tools/list', 5)['error']['code'] == INVALID_PARAMS
    assert client.request('initialize', CODEX_INITIALIZE)['error']['code'] == INVALID_REQUEST  # once per connection
    assert stub.calls == 0
    client.notify('notifications/initialized')
    client.request('tools/list')
    assert harness.stop() == 0
    lines = harness.lines()
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'tools_listed', 'exit']
    assert lines[2]['initialized_notification'] is True


def test_an_over_long_line_is_answered_and_closes_the_connection(retriever, serve):
    harness = serve(retriever)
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


def test_a_client_disconnecting_mid_call_neither_crashes_nor_loses_the_record(retriever, serve):
    harness = serve(retriever)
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


# -- the answer and error caps --------------------------------------------------

def test_answers_and_error_texts_stay_within_their_caps(tmp_path, serve):
    at_cap = '"' + '\U0001F600' * ((LIMITS.answer_chars - 2) // 2) + '"'
    assert text_size(at_cap) == LIMITS.answer_chars
    long_message = '€' * LIMITS.error_chars
    source = (('docs/a.adoc', 'c' * 40),)
    results = {
        'at_cap': RetrievalAnswer('context', at_cap, False, {}, (), 0),
        'over_cap': RetrievalAnswer('read', at_cap[:-1] + 'xx', False, {'path': 'docs/a.adoc'}, source, 1),
        'long_refusal': RetrievalRefusal('read', retrieval.NOT_FOUND, long_message, {}),
        'surrogate': RetrievalRefusal('list', retrieval.INVALID_ARGUMENTS, 'unknown argument(s) for list: \ud800', {}),
        'truncated': RetrievalAnswer('search', '{"truncated":true}', True, {'query': 'q'}, source, 3),
    }
    harness = serve(StubRetriever(stub_grant(tmp_path), lambda tool, arguments: results[arguments['case']]))
    client = harness.client()
    client.start()
    answers = {case: client.call('context', {'case': case}) for case in results}
    assert text_of(answers['at_cap']) == at_cap and answers['at_cap']['isError'] is False
    assert text_of(answers['truncated']) == '{"truncated":true}' and answers['truncated']['isError'] is False
    for case in ('over_cap', 'long_refusal', 'surrogate'):
        assert answers[case]['isError'] is True
        assert text_size(text_of(answers[case])) <= LIMITS.error_chars
    assert text_of(answers['over_cap']).startswith('output_truncated: ')
    assert text_of(answers['long_refusal']).startswith('not_found: ')
    assert text_of(answers['surrogate']).endswith('list: ?')
    assert harness.stop() == 0
    calls = {line['sequence']: line for line in harness.lines() if line['kind'] == 'call'}
    assert [(calls[n]['outcome'], calls[n]['code'], calls[n]['sources'], calls[n]['records'])
            for n in range(1, 6)] == [
        ('ok', None, [], 0), ('refused', 'output_truncated', [], 0), ('refused', 'not_found', [], 0),
        ('refused', 'invalid_arguments', [], 0), ('truncated', None, [{'path': 'docs/a.adoc', 'blob': 'c' * 40}], 3)]
    for number, case in enumerate(results, start=1):
        encoded = text_of(answers[case]).encode('utf-8')
        assert calls[number]['answer_sha256'] == hashlib.sha256(encoded).hexdigest()
        assert calls[number]['answered_bytes'] == len(encoded)


# -- the per-Hop budget ---------------------------------------------------------

def test_the_spent_budget_is_recorded_once_and_later_refusals_are_counted(retriever, serve, monkeypatch):
    monkeypatch.setattr(retrieval, 'LIMITS', replace(LIMITS, calls_per_hop=2))
    harness = serve(retriever)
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


# -- the call log: bounds and failure -------------------------------------------

def test_a_call_line_is_bounded_by_its_answer_and_its_arguments(tmp_path, monkeypatch, serve):
    install_fake_bwrap(tmp_path, monkeypatch)
    names = [f'docs/cold/{index:03d}-' + 'n' * 200 + '.txt' for index in range(300)]
    repo = build_repository(tmp_path, {name: f'{index}\n' for index, name in enumerate(names)})
    harness = serve(retrieval.start(grant_for(repo, roots=(ServedRoot('docs/cold'),))))
    client = harness.client()
    big_client = {'protocolVersion': '2025-11-25', 'clientInfo': {'name': 'n' * 20_000, 'version': 'ü' * 5_000}}
    client.initialize(big_client)
    client.request('tools/list')
    listed = json.loads(text_of(client.call('list')))
    assert listed['truncated'] is True and listed['data']['entries']  # as many as fit the answer
    query = 'ü' * LIMITS.query_chars
    assert client.call('search', {'query': query})['isError'] is False
    assert harness.stop() == 0
    raw = harness.log_path.read_bytes().splitlines()
    lines = harness.lines()
    initialize = lines[1]
    assert len(initialize['client_name']) <= CLIENT_TEXT_CHARS and len(initialize['client_version']) <= CLIENT_TEXT_CHARS
    list_line, search_line = lines[3], lines[4]
    entries = listed['data']['entries']
    assert (list_line['outcome'], list_line['records']) == ('truncated', len(entries))
    assert list_line['sources'] == [{'path': entry['path'], 'blob': entry['blob']} for entry in entries]
    # the sources are a part of what the answer names, so the line is
    # bounded by the answer (at most the answer cap) and the arguments
    assert len(raw[3]) < list_line['answered_bytes'] + 1024
    assert search_line['arguments']['query'] == query
    assert len(raw[4]) < 2 * 1024


def test_a_failed_log_write_refuses_that_and_every_later_call(retriever, serve):
    harness = serve(retriever)
    client = harness.client()
    client.start()
    assert client.call('context')['isError'] is False
    assert retriever.calls == 1
    # Act on the already open descriptor: a read-only one in its place makes
    # every write fail (changing the file's permissions would not).
    read_only = os.open(os.devnull, os.O_RDONLY)
    os.dup2(read_only, harness.log_fd)
    os.close(read_only)
    failed = client.call('read', {'path': GUIDE_PATH})
    assert failed['isError'] is True and text_of(failed).startswith('log_unavailable: ')
    assert retriever.calls == 2  # this call ran, but its answer never left
    later = client.call('read', {'path': GUIDE_PATH})
    assert text_of(later).startswith('log_unavailable: ')
    assert retriever.calls == 2  # later calls are refused without running
    assert 'result' in client.request('tools/list')
    assert harness.stop() == 0
    assert harness.kinds() == ['connect', 'initialize', 'tools_listed', 'call']  # nothing after the failure


# -- lifeline and fatal ---------------------------------------------------------

def test_the_lifeline_end_stops_the_server_with_an_exit_line(retriever, serve):
    harness = serve(retriever)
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
        return RetrievalAnswer('context', '{}', False, {}, (), 0)

    harness = serve(StubRetriever(stub_grant(tmp_path), blocking))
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

    harness = serve(StubRetriever(stub_grant(tmp_path), failing))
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


# -- connections ----------------------------------------------------------------

def test_one_client_at_a_time_reconnection_and_the_connection_cap(retriever, serve):
    harness = serve(retriever)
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
    assert MAX_CONNECTIONS == 8
    assert [line['kind'] for line in lines].count('connect') == MAX_CONNECTIONS
    assert [line['kind'] for line in lines][:9] == ['connect', 'initialize', 'tools_listed', 'call', 'call',
                                                    'connect', 'initialize', 'tools_listed', 'call']
    assert [line['sequence'] for line in lines if line['kind'] == 'call'] == [1, 2, 3]
    assert lines[-1] == {**lines[-1], 'kind': 'exit', 'calls': 3, 'refused_connections': 2}


@pytest.mark.parametrize('reason', ['a_connection_is_open', 'the_connection_cap_is_spent'])
def test_a_refused_connection_is_counted_before_it_is_closed(reason):
    # The same ordering pin as the Git read sidecar's: `_accept` is driven
    # directly, so the order of count and close is observed, not raced.
    refused = git_server_tests.RefusedConnection(lambda: server._refused_connections)
    listener = SimpleNamespace(accept=lambda: (refused, None))
    server = RetrievalServer(None, None, SimpleNamespace(listener=listener))  # a refusal touches neither
    if reason == 'a_connection_is_open':
        server._connection = object()
    else:
        server._accepted = MAX_CONNECTIONS
    server._accept(None)  # a refusal never uses the selector
    assert refused.counted_when_closed == 1
    assert server._refused_connections == 1


# -- the channel socket, the relay and the endpoint -----------------------------

def test_the_socket_has_its_own_name_beside_the_git_read_socket(tmp_path):
    channel = tmp_path / ('c' * 100) / ('h' * 100)
    channel.mkdir(parents=True)
    assert len(str(channel / SOCKET_NAME).encode()) > 108
    git_socket = git_read_server.bind_channel_socket(str(channel))
    bound = bind_channel_socket(str(channel))
    try:
        assert (SOCKET_NAME, bound.name) == ('retrieval.sock', 'retrieval.sock')
        info = (channel / SOCKET_NAME).lstat()
        assert stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
        with pytest.raises(OSError):
            bind_channel_socket(str(channel))  # an existing name is never reused
        connect(channel).close()
        bound.remove()
        assert sorted(os.listdir(channel)) == ['git-read.sock']  # the Git read socket stays
    finally:
        for item in (bound, git_socket):
            item.listener.close()
            item.remove()
            os.close(item.channel_fd)
    assert os.listdir(channel) == []


def test_the_relay_is_the_git_read_relay_for_this_socket_and_written_once(tmp_path):
    assert RELAY_SOURCE == git_read_server.RELAY_SOURCE.replace("connect('git-read.sock')",
                                                                "connect('retrieval.sock')")
    tree = ast.parse(RELAY_SOURCE, feature_version=(3, 6))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert imported == {'os', 'socket', 'sys', 'threading'}
    channel = tmp_path / 'channel'
    channel.mkdir()
    git_read_server.write_relay(str(channel))
    path = write_relay(str(channel))
    assert path == str(channel / RELAY_NAME) == str(channel / 'retrieval-relay.py')
    assert (channel / RELAY_NAME).read_text() == RELAY_SOURCE
    assert (channel / 'git-read-relay.py').read_text() == git_read_server.RELAY_SOURCE
    assert stat.S_IMODE((channel / RELAY_NAME).stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        write_relay(str(channel))
    assert relay_argv(str(channel)) == [RELAY_INTERPRETER, '-I', '-S', '-B', path, str(channel)]


def test_the_endpoint_names_the_server_relay_tools_and_timeouts():
    channel = '/run/provider-channel/INV-1'
    endpoint = RetrievalEndpoint(channel)
    assert (endpoint.server, endpoint.tools) == (SERVER_NAME, TOOLS) == ('wfc_retrieval', TOOLS)
    assert (endpoint.command, *endpoint.args) == tuple(relay_argv(channel))
    assert endpoint.args == ('-I', '-S', '-B', f'{channel}/retrieval-relay.py', channel)
    assert endpoint.tool_names() == tuple(f'mcp__wfc_retrieval__{tool}' for tool in TOOLS)
    # the design's provider timeouts: 40 s per call above the 30 s compute
    # bound, 20 s Codex startup (the snapshot is built before the provider)
    assert (endpoint.timeout_seconds, endpoint.startup_timeout_seconds) == (40, 20)
    assert (PROVIDER_CALL_TIMEOUT_SECONDS, PROVIDER_STARTUP_TIMEOUT_SECONDS) == (40, 20)
    assert PROVIDER_CALL_TIMEOUT_SECONDS > LIMITS.request_seconds


# -- the start line -------------------------------------------------------------

def test_the_start_line_round_trips_and_is_validated_completely(tmp_path):
    log = tmp_path / 'retrieval.jsonl'
    grant = plain_grant(call_log=str(log), roots=(
        ServedRoot('src'), ServedRoot('docs', excluded_in_view=('docs/a',), excluded_hidden=('docs/b',))))
    channel = str(tmp_path / 'channel')
    line = encode_start(grant, channel)
    assert line.endswith(b'\n') and line.count(b'\n') == 1
    start = parse_start(line[:-1])
    assert (start.grant, start.channel) == (grant, channel)
    record = json.loads(line)
    assert record['grant']['roots'] == [
        {'path': 'docs', 'excluded_in_view': ['docs/a'], 'excluded_hidden': ['docs/b']},
        {'path': 'src', 'excluded_in_view': [], 'excluded_hidden': []}]
    values, roots = record['grant'], record['grant']['roots']

    def with_grant(**changes) -> bytes:
        return json.dumps({**record, 'grant': {**values, **changes}}).encode()

    bad = [b'not json', b'[]', json.dumps({'grant': values}).encode(), json.dumps({**record, 'extra': 1}).encode(),
           with_grant(extra=1), json.dumps({**record, 'grant': {k: v for k, v in values.items() if k != 'phase'}}).encode(),
           with_grant(roots={'path': 'docs'}), with_grant(roots=['docs']),
           with_grant(roots=[{'path': 'docs', 'excluded_in_view': []}]),
           with_grant(roots=[{**roots[0], 'reason': 'not carried'}]),
           with_grant(roots=[{**roots[0], 'excluded_hidden': 'docs/b'}]),
           json.dumps({**record, 'channel': 'relative/channel'}).encode(),
           json.dumps({**record, 'channel': channel + '/../x'}).encode(),
           json.dumps({**record, 'channel': '/'}).encode()]
    for value in bad:
        with pytest.raises(StartLineError):
            parse_start(value)
    for refused in (with_grant(hop_base='HEAD'), with_grant(roots=[]),
                    with_grant(roots=[{**roots[0], 'path': '../docs'}]),
                    with_grant(roots=[{**roots[0], 'excluded_hidden': ['src/b']}])):
        with pytest.raises(RetrievalStartRefused) as raised:
            parse_start(refused)
        assert raised.value.code == retrieval.INVALID_GRANT


# -- the module -----------------------------------------------------------------

FRAMING = ('bounded_text', 'valid_text', 'encode_line', 'CallLog', 'ChannelSocket', 'FrameTooLong', 'take_line',
           'Incoming', 'decode_message', 'response', 'error_response', 'StartLineError', 'read_start_line')


def test_the_module_imports_the_git_free_framing_and_no_wfc_wiring():
    path = Path(retrieval_server.__file__)
    tree = ast.parse(path.read_text(encoding='utf-8'))
    internal: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            internal |= {node.module} if node.module else {alias.name for alias in node.names}
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or '']
            for name in names:
                assert name.split('.')[0] in sys.stdlib_module_names, name
    assert internal == {'git_read', 'git_read_server', 'retrieval', 'implementation_identity'}
    defined = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
    assert not defined & set(FRAMING)  # imported, not copied
    for name in FRAMING:
        assert getattr(retrieval_server, name) is getattr(git_read_server, name)
    source = path.read_text(encoding='utf-8')
    assert 'os.environ' not in source and 'getenv' not in source


# -- main, as a process, with the fake bwrap -----------------------------------

# The sidecar's entry point with the fake ``bwrap`` of the core tests: its Git
# processes run unconfined, everything else is the real `main`.
MAIN_WITH_FAKE_BWRAP = '''
import sys
from workflow_coordinator import git_read, retrieval_server
bwrap = sys.argv[1]
real = git_read._find_executable
git_read._find_executable = lambda name: bwrap if name == 'bwrap' else real(name)
raise SystemExit(retrieval_server.main())
'''


def readline(fd: int, timeout: float = 30.0) -> bytes:
    """One line from a pipe within a deadline, read byte by byte, so nothing
    after it is consumed; at end of file, what there is."""
    data = b''
    deadline = time.monotonic() + timeout
    while not data.endswith(b'\n'):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('no line within the deadline')
        if not select.select([fd], [], [], remaining)[0]:
            continue
        chunk = os.read(fd, 1)
        if not chunk:
            break
        data += chunk
    return data


class MainProcess:
    def __init__(self, bwrap: Path, start_line: bytes, channel: Path) -> None:
        environment = dict(os.environ, PYTHONPATH=str(SOURCE), PYTHONDONTWRITEBYTECODE='1')
        self.process = subprocess.Popen([sys.executable, '-B', '-c', MAIN_WITH_FAKE_BWRAP, str(bwrap)],
                                        cwd=channel.parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, env=environment, start_new_session=True)
        self.process.stdin.write(start_line)
        self.process.stdin.flush()
        self.ready = readline(self.process.stdout.fileno())

    def close(self) -> None:
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(TIMEOUT)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            stream.close()


@pytest.fixture
def run_main(tmp_path, monkeypatch):
    bwrap = install_fake_bwrap(tmp_path, monkeypatch)
    started: list[MainProcess] = []

    def start(start_line: bytes, channel: Path) -> MainProcess:
        process = MainProcess(bwrap, start_line, channel)
        started.append(process)
        return process

    yield start
    for process in started:
        process.close()


def make_channel(tmp_path: Path) -> Path:
    channel = tmp_path / 'provider-channel' / 'INV-1'
    channel.mkdir(parents=True)
    return channel


def test_main_writes_the_snapshot_line_before_ready_and_serves_until_the_lifeline_ends(tmp_path, run_main):
    grant = grant_for(reference(tmp_path))
    channel = make_channel(tmp_path)
    process = run_main(encode_start(grant, str(channel)), channel)
    assert process.ready == READY_LINE
    # at `ready` the snapshot line is written and the socket listens
    [snapshot] = read_log(Path(grant.call_log))
    check_fields([snapshot], grant)
    expected = json.loads(json.dumps(retrieval.start(grant).snapshot_record()))
    assert {key: value for key, value in snapshot.items() if key not in IDENTITY | {'build_seconds'}} == {
        key: value for key, value in expected.items() if key != 'build_seconds'}
    assert [root['path'] for root in snapshot['roots']] == ['docs/cold', 'docs/other']
    client = Client(channel)
    client.start()
    result = client.call('read', {'path': GUIDE_PATH})
    assert json.loads(text_of(result))['data']['content'] == GUIDE
    assert read_log(Path(grant.call_log))[-1]['answer_sha256'] == digest(text_of(result))  # before the answer
    client.close()
    assert readline(process.process.stdout.fileno(), 5.0) == b''  # standard output is closed after `ready`
    assert process.process.poll() is None
    began = time.monotonic()
    process.process.stdin.close()  # the lifeline ends
    assert process.process.wait(TIMEOUT) == 0
    assert time.monotonic() - began < 2.0
    lines = read_log(Path(grant.call_log))
    check_fields(lines, grant)
    assert [line['kind'] for line in lines] == ['snapshot', 'connect', 'initialize', 'tools_listed', 'call', 'exit']
    assert process.process.stderr.read() == b''
    assert not os.path.lexists(channel / SOCKET_NAME)
    log = Path(grant.call_log).read_bytes()
    for absent in (b'reviews', b'HIDDEN-CONTENT-MARK', b'docs/cold/visible',
                   'The Straße'.encode('utf-8')):
        assert absent not in log, absent


def test_main_refuses_a_start_with_one_fatal_line_and_no_ready(tmp_path, run_main):
    repo = reference(tmp_path)
    grant = grant_for(repo, roots=(ServedRoot('docs/absent'),))
    channel = make_channel(tmp_path)
    process = run_main(encode_start(grant, str(channel)), channel)
    assert process.ready == b''
    assert process.process.wait(TIMEOUT) == 1
    [line] = read_log(Path(grant.call_log))
    check_fields([line], grant)
    assert line['exception'] == 'RetrievalStartRefused'
    assert line['message'].startswith('invalid_grant: ')
    assert os.listdir(channel) == []
    assert process.process.stderr.read() == b''


def test_main_without_a_call_log_or_a_valid_start_line_writes_nothing(tmp_path, run_main):
    repo = reference(tmp_path)
    grant = grant_for(repo)
    Path(grant.call_log).unlink()
    channel = make_channel(tmp_path)
    process = run_main(encode_start(grant, str(channel)), channel)
    assert process.ready == b''
    assert process.process.wait(TIMEOUT) == 1
    assert not os.path.lexists(grant.call_log)  # never created by the sidecar
    Path(grant.call_log).touch()
    malformed = run_main(b'{"grant": {}, "channel": "/x"}\n', channel)
    assert malformed.ready == b''
    assert malformed.process.wait(TIMEOUT) == 1
    assert Path(grant.call_log).read_bytes() == b''
    assert os.listdir(channel) == []
    assert process.process.stderr.read() == b'' and malformed.process.stderr.read() == b''
