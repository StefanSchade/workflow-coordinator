"""Process tests of the retrieval sidecar (slice CX4a of
FTR-WFC-CONTEXT-SCULPTING).

The Git read sidecar's TP-2 to TP-6 for ``wfc_retrieval`` (AC-CX4-1, TX-20)
and the relay through a real view (AC-CX4-2, TX-21), with the real sidecar
process (``python -B -m workflow_coordinator.retrieval_server``), real
temporary repositories, the real Git and the real ``bwrap`` -- for the
sidecar's Git view and, for the relay, for the agent view built by
``execution_boundary.build_argv`` exactly as an adapter builds it, with the
served root removed from that view (``non_visible``). A fake provider runs
the relay alone and beside the Git read sidecar's relay in one view. What
needs the operator and adapter wiring -- the dispatch-frame scope, the
``start`` and ``stop`` lines, the provider registration -- is slice CX4b.

The test process reads the sidecar's ``ready`` line and never reads its
pipes again until the process has ended. Like the other real-``bwrap``
suites these need a host where ``bwrap`` can create a user namespace; the
Coordinator's task check is their authoritative execution.
"""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import resource
import shutil
import signal
import stat
import subprocess
import sys
import time

import pytest

from tests.integration.test_git_read_bwrap import build_reference, commit_all, git, sleeping
from tests.integration.test_git_read_bwrap import grant_for as git_grant_for
from tests.integration.test_git_read_server_process import (
    Lines, Sidecar as GitSidecar, StdioClient, long_channel, make_channel, slow_git, wait_until,
)
from tests.integration.test_retrieval_bwrap import grant_for as retrieval_grant_for
from tests.unit import test_git_read_server as git_server_tests
from tests.unit.test_git_read_server import CLAUDE_INITIALIZE, read_log, text_of
from tests.unit.test_retrieval_server import Client, check_fields, connect, digest
from workflow_coordinator import execution_boundary, git_read, git_read_server, retrieval_server
from workflow_coordinator.execution_boundary import Mount, MountMode
from workflow_coordinator.retrieval import LIMITS, TOOLS, RetrievalGrant, ServedRoot
from workflow_coordinator.retrieval_server import (
    MAX_CONNECTIONS, READY_LINE, RELAY_INTERPRETER, SOCKET_NAME, encode_start, relay_argv, write_relay,
)


pytestmark = [
    pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING"),
    pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host"),
]

TIMEOUT = 30.0
SOURCE = Path(retrieval_server.__file__).resolve().parents[1]
ROOTS = (ServedRoot('docs'),)
SCRATCH = Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)

# The sidecar with one change after its start checks: the Git executable of
# its view is ``argv[1]``, a slow program, so the snapshot build can be
# caught mid-way.
SLOW_SNAPSHOT_BOOTSTRAP = '''\
import dataclasses
import sys
from workflow_coordinator import git_read, retrieval_server
original = git_read.start
def start(grant):
    reader = original(grant)
    reader.view = dataclasses.replace(reader.view, git=sys.argv[1])
    return reader
git_read.start = start
raise SystemExit(retrieval_server.main())
'''

# The sidecar with one change: the context tool marks ``argv[1]`` and then
# sleeps, so a call can be caught mid-way.
SLOW_CALL_BOOTSTRAP = '''\
import sys
import time
from workflow_coordinator import retrieval, retrieval_server
def slow(self, values, normalized):
    open(sys.argv[1], 'w').close()
    time.sleep(60)
    raise AssertionError('not reached')
retrieval.Retriever._tool_context = slow
raise SystemExit(retrieval_server.main())
'''

# A fake provider: starts every MCP server command of its specification with
# pipes -- several at once, as a provider starts its configured servers --
# speaks to each like a provider, and reports the answers, whether it can
# write into the channel and what its own view shows of a probed directory.
FAKE_PROVIDER = r'''
import json
import os
import subprocess
import sys
spec = json.loads(sys.argv[1])
try:
    with open(os.path.join(spec['channel'], 'written-from-the-view'), 'w') as handle:
        handle.write('x')
    writable = True
except OSError:
    writable = False
probe = spec['probe']
view = {'listing': sorted(os.listdir(probe)) if os.path.isdir(probe) else None,
        'file_exists': os.path.lexists(os.path.join(probe, spec['probe_file']))}
servers = {}
for name in sorted(spec['servers']):
    servers[name] = subprocess.Popen(spec['servers'][name]['argv'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
def exchange(server, message):
    server.stdin.write(json.dumps(message).encode('utf-8') + b'\n')
    server.stdin.flush()
    return json.loads(server.stdout.readline().decode('utf-8')) if 'id' in message else None
answers = {}
for name in sorted(servers):
    server = servers[name]
    answers[name] = [
        exchange(server, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                          'params': {'protocolVersion': '2025-11-25', 'capabilities': {},
                                     'clientInfo': {'name': 'fake-provider', 'version': '1'}}}),
        exchange(server, {'jsonrpc': '2.0', 'method': 'notifications/initialized'}),
        exchange(server, {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}),
        exchange(server, {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call',
                          'params': spec['servers'][name]['call']}),
    ]
exits = {}
for name in sorted(servers):
    servers[name].stdin.close()
    exits[name] = servers[name].wait(timeout=20)
print(json.dumps({'answers': answers, 'relay_exits': exits, 'channel_writable': writable, 'view': view}))
'''

# Run inside one invocation's view: can it see another invocation's channel
# and socket, and reach its own?
VIEW_PROBE = r'''
import json
import os
import socket
import sys
own, other = sys.argv[1], sys.argv[2]
def reaches(channel):
    try:
        os.chdir(channel)
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect('retrieval.sock')
        client.close()
        return True
    except OSError:
        return False
print(json.dumps({'other_channel_exists': os.path.lexists(other),
                  'other_socket_exists': os.path.lexists(os.path.join(other, 'retrieval.sock')),
                  'reaches_other': reaches(other), 'reaches_own': reaches(own)}))
'''


class Sidecar:
    """The real retrieval sidecar process, started as the Coordinator will
    start it: the start line, then standard input kept open as the
    lifeline."""

    def __init__(self, grant: RetrievalGrant, channel: Path, *, bootstrap: str | None = None,
                 arguments: tuple[str, ...] = (), wait_ready: bool = True) -> None:
        program = ['-c', bootstrap] if bootstrap else ['-m', 'workflow_coordinator.retrieval_server']
        environment = dict(os.environ, PYTHONPATH=str(SOURCE), PYTHONDONTWRITEBYTECODE='1')
        self.process = subprocess.Popen([sys.executable, '-B', *program, *arguments], cwd=channel.parent,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        env=environment, start_new_session=True)
        self.process.stdin.write(encode_start(grant, str(channel)))
        self.process.stdin.flush()
        self.stdout = Lines(self.process.stdout.fileno())
        # the snapshot is built before `ready`: up to its limit plus a margin
        self.ready = self.stdout.readline(LIMITS.snapshot_seconds + 15) if wait_ready else None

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
def start_sidecar():
    started: list = []

    def start(grant, channel: Path, *, git_sidecar: bool = False, **options):
        sidecar = GitSidecar(grant, channel, **options) if git_sidecar else Sidecar(grant, channel, **options)
        started.append(sidecar)
        return sidecar

    yield start
    for sidecar in started:
        sidecar.close()


def grant_for(fixture: dict, roots=ROOTS) -> RetrievalGrant:
    return retrieval_grant_for(fixture, roots=roots)


def kinds(grant: RetrievalGrant, path: Path | None = None) -> list[str]:
    lines = read_log(path or Path(grant.call_log))
    check_fields(lines, grant)
    return [line['kind'] for line in lines]


def blob(fixture: dict, path: str) -> str:
    return git(fixture['checkout'], 'rev-parse', f"{fixture['head']}:{path}")


# -- TP-2: lifecycle ----------------------------------------------------------

def test_ready_follows_the_snapshot_line_listen_and_the_open_log_and_the_lifeline_end_exits(tmp_path,
                                                                                         start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    assert sidecar.ready == READY_LINE
    assert kinds(grant) == ['snapshot']
    # The call log was opened before `ready`: a file put in its place now
    # receives nothing, the opened one receives every line.
    log = Path(grant.call_log)
    opened = log.with_name('opened-before-ready.jsonl')
    log.rename(opened)
    log.touch()
    client = Client(channel)  # listening at `ready`
    client.start()
    assert client.call('context')['isError'] is False
    client.close()
    assert sidecar.stdout.readline(timeout=5) == b''  # standard output is closed after `ready`
    assert sidecar.process.poll() is None
    began = time.monotonic()
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    assert time.monotonic() - began < 2.0
    assert log.read_bytes() == b''
    assert kinds(grant, opened) == ['snapshot', 'connect', 'initialize', 'tools_listed', 'call', 'exit']
    assert sidecar.stderr() == b''
    assert not os.path.lexists(channel / SOCKET_NAME)  # removed on the graceful stop
    with pytest.raises(OSError):
        connect(channel)


def test_the_lifeline_end_during_a_call_exits_within_two_seconds(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    marker = tmp_path / 'in-the-call'
    sidecar = start_sidecar(grant, channel, bootstrap=SLOW_CALL_BOOTSTRAP, arguments=(str(marker),))
    assert sidecar.ready == READY_LINE
    client = Client(channel)
    client.start()
    client.send({'jsonrpc': '2.0', 'id': 90, 'method': 'tools/call', 'params': {'name': 'context'}})
    assert wait_until(marker.exists)
    began = time.monotonic()
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    assert time.monotonic() - began < 2.0
    assert kinds(grant) == ['snapshot', 'connect', 'initialize', 'tools_listed', 'exit']
    assert not os.path.lexists(channel / SOCKET_NAME)


def test_sigkill_mid_call_and_mid_snapshot_leaves_no_process_behind(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    marker = tmp_path / 'in-the-call'
    sidecar = start_sidecar(grant, channel, bootstrap=SLOW_CALL_BOOTSTRAP, arguments=(str(marker),))
    client = Client(channel)
    client.start()
    client.send({'jsonrpc': '2.0', 'id': 91, 'method': 'tools/call', 'params': {'name': 'context'}})
    assert wait_until(marker.exists)
    os.kill(sidecar.process.pid, signal.SIGKILL)
    assert sidecar.wait() == -signal.SIGKILL
    assert kinds(grant) == ['snapshot', 'connect', 'initialize', 'tools_listed']
    # mid-snapshot: bwrap --die-with-parent ends the snapshot's Git process
    # and its view with the sidecar
    other = make_channel(tmp_path, 'INV-snapshot')
    other_grant = replace(grant, invocation_id='INV-snapshot')
    token = '3037'
    building = start_sidecar(other_grant, other, bootstrap=SLOW_SNAPSHOT_BOOTSTRAP,
                             arguments=(str(slow_git(fixture, token)),), wait_ready=False)
    marker_bytes = f'sleep\0{token}'.encode()
    assert wait_until(lambda: sleeping(marker_bytes))
    os.kill(building.process.pid, signal.SIGKILL)
    assert building.wait() == -signal.SIGKILL
    assert wait_until(lambda: not sleeping(marker_bytes), 5.0)
    assert [line['invocation'] for line in read_log(Path(grant.call_log))].count('INV-snapshot') == 0
    assert os.listdir(other) == []


def test_a_missing_call_log_refuses_the_start(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    Path(grant.call_log).unlink()
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    assert sidecar.ready == b''
    assert sidecar.wait() == 1
    assert not os.path.lexists(grant.call_log)  # never created by the sidecar
    assert os.listdir(channel) == []
    assert sidecar.stderr() == b''


@pytest.mark.parametrize('case, code', [('hop_base_not_head', 'head_mismatch'), ('root_absent', 'invalid_grant')])
def test_a_refused_start_writes_one_fatal_line_and_no_ready(tmp_path, start_sidecar, case, code):
    fixture = build_reference(tmp_path)
    changes = {'hop_base_not_head': {'hop_base': fixture['baseline']},  # not the worktree's HEAD
               'root_absent': {'roots': (ServedRoot('docs/absent'),)}}
    grant = replace(grant_for(fixture), **changes[case])
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    assert sidecar.ready == b''
    assert sidecar.wait() == 1
    [line] = read_log(Path(grant.call_log))
    assert line['kind'] == 'fatal' and line['exception'] == 'RetrievalStartRefused'
    assert line['message'].startswith(f'{code}: ')
    assert os.listdir(channel) == []
    assert sidecar.stderr() == b''


# -- TP-3: the socket and the relay's relative connect --------------------------

def test_the_socket_is_0600_and_the_relay_connects_through_a_long_channel_path(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = long_channel(tmp_path)
    assert len(str(channel / SOCKET_NAME).encode()) > 108
    sidecar = start_sidecar(grant, channel)
    assert sidecar.ready == READY_LINE
    info = (channel / SOCKET_NAME).lstat()
    assert stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
    assert info.st_uid == os.getuid()
    write_relay(str(channel))
    relay = subprocess.Popen(relay_argv(str(channel)), cwd=tmp_path, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE)
    try:
        client = StdioClient(relay)
        assert client.request('initialize', CLAUDE_INITIALIZE)['result']['protocolVersion'] == '2025-11-25'
        assert [tool['name'] for tool in client.request('tools/list')['result']['tools']] == list(TOOLS)
        result = client.request('tools/call', {'name': 'read', 'arguments': {'path': 'docs/guide.md'}})['result']
        assert json.loads(text_of(result))['data']['content'] == '# Guide\n\nfirst\n'
        relay.stdin.close()
        assert relay.wait(TIMEOUT) == 0  # the relay ends when its input ends
    finally:
        if relay.poll() is None:
            relay.kill()
            relay.wait()
        relay.stdout.close()
        relay.stderr.close()
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    assert kinds(grant) == ['snapshot', 'connect', 'initialize', 'tools_listed', 'call', 'exit']


# -- TP-4, TX-21: the relay through the real agent view --------------------------

def run_fake_provider(fixture: dict, channel: Path, writable: bool, servers: dict) -> dict:
    """The fake provider inside an agent view built as an adapter builds it,
    with ``docs`` -- the served root -- removed from the view."""
    repo = Path(fixture['repo'])
    boundary = execution_boundary.validate(repo, [SCRATCH], provider_channel=channel,
                                           provider_channel_writable=writable, non_visible=[repo / 'docs'])
    spec = {'channel': str(channel), 'probe': str(repo / 'docs'), 'probe_file': 'guide.md', 'servers': servers}
    argv = execution_boundary.build_argv(
        boundary, [RELAY_INTERPRETER, '-I', '-S', '-B', '-c', FAKE_PROVIDER, json.dumps(spec)])
    assert ['--bind' if writable else '--ro-bind', str(channel), str(channel)] == \
        argv[argv.index(str(channel)) - 1:argv.index(str(channel)) + 2]
    completed = subprocess.run(argv, capture_output=True, timeout=120, check=False)
    assert completed.returncode == 0, completed.stderr.decode(errors='replace')
    report = json.loads(completed.stdout)
    assert report['channel_writable'] is writable
    # the served root is out of the agent's own view: an empty directory
    assert report['view'] == {'listing': [], 'file_exists': False}
    return report


RETRIEVAL_CALL = {'name': 'read', 'arguments': {'path': 'docs/guide.md'}}
GIT_CALL = {'name': 'read_file', 'arguments': {'path': 'README.md'}}


def check_retrieval_answers(answers: list, fixture: dict) -> None:
    initialize, notification, listed, called = answers
    assert notification is None
    assert initialize['result']['protocolVersion'] == '2025-11-25'
    assert initialize['result']['serverInfo']['name'] == 'wfc_retrieval'
    assert [tool['name'] for tool in listed['result']['tools']] == list(TOOLS)
    assert called['result']['isError'] is False
    answer = json.loads(text_of(called['result']))
    assert answer['provenance']['commit'] == fixture['head']
    assert answer['provenance']['sources'] == [{'path': 'docs/guide.md', 'blob': blob(fixture, 'docs/guide.md')}]
    assert answer['data']['content'] == '# Guide\n\nfirst\n'


def check_retrieval_log(grant: RetrievalGrant, fixture: dict) -> None:
    lines = read_log(Path(grant.call_log))
    check_fields(lines, grant)
    assert [line['kind'] for line in lines] == ['snapshot', 'connect', 'initialize', 'tools_listed', 'call', 'exit']
    assert lines[2]['client_name'] == 'fake-provider'
    assert lines[3] == {**lines[3], 'tools': len(TOOLS), 'initialized_notification': True}
    assert (lines[4]['tool'], lines[4]['outcome'], lines[4]['arguments']['path']) == ('read', 'ok', 'docs/guide.md')
    assert lines[4]['sources'] == [{'path': 'docs/guide.md', 'blob': blob(fixture, 'docs/guide.md')}]
    assert b'first' not in Path(grant.call_log).read_bytes()  # no answer content


@pytest.mark.parametrize('writable', [False, True], ids=['read-only channel (Claude)', 'writable channel (Codex)'])
def test_a_fake_provider_in_the_real_view_reaches_the_sidecar_through_the_relay(tmp_path, start_sidecar,
                                                                                writable):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = long_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    assert sidecar.ready == READY_LINE
    write_relay(str(channel))
    report = run_fake_provider(fixture, channel, writable,
                               {'wfc_retrieval': {'argv': relay_argv(str(channel)), 'call': RETRIEVAL_CALL}})
    check_retrieval_answers(report['answers']['wfc_retrieval'], fixture)
    assert report['relay_exits'] == {'wfc_retrieval': 0}
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    check_retrieval_log(grant, fixture)


@pytest.mark.parametrize('writable', [False, True], ids=['read-only channel (Claude)', 'writable channel (Codex)'])
def test_a_fake_provider_reaches_both_sidecars_through_two_relays_in_one_view(tmp_path, start_sidecar, writable):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    git_grant = git_grant_for(fixture)
    assert Path(grant.call_log).parent == Path(git_grant.call_log).parent  # one Run root, two call logs
    channel = long_channel(tmp_path)
    git_sidecar = start_sidecar(git_grant, channel, git_sidecar=True)
    sidecar = start_sidecar(grant, channel)
    assert git_sidecar.ready == sidecar.ready == READY_LINE
    assert {'git-read.sock', 'retrieval.sock'} <= set(os.listdir(channel))
    git_read_server.write_relay(str(channel))
    write_relay(str(channel))
    report = run_fake_provider(fixture, channel, writable, {
        'wfc_git': {'argv': git_read_server.relay_argv(str(channel)), 'call': GIT_CALL},
        'wfc_retrieval': {'argv': relay_argv(str(channel)), 'call': RETRIEVAL_CALL},
    })
    check_retrieval_answers(report['answers']['wfc_retrieval'], fixture)
    initialize, notification, listed, called = report['answers']['wfc_git']
    assert initialize['result']['serverInfo']['name'] == 'wfc_git' and notification is None
    assert [tool['name'] for tool in listed['result']['tools']] == list(git_read.TOOLS)
    assert json.loads(text_of(called['result']))['data']['content'] == 'hello\n'
    assert report['relay_exits'] == {'wfc_git': 0, 'wfc_retrieval': 0}
    for running in (git_sidecar, sidecar):
        running.end_lifeline()
        assert running.wait() == 0
    check_retrieval_log(grant, fixture)
    git_lines = read_log(Path(git_grant.call_log))
    git_server_tests.check_fields(git_lines, git_grant)
    assert [line['kind'] for line in git_lines] == ['connect', 'initialize', 'tools_listed', 'call', 'exit']
    assert (git_lines[3]['tool'], git_lines[3]['outcome']) == ('read_file', 'ok')


# -- TP-5: isolation --------------------------------------------------------------

def test_concurrent_invocations_have_distinct_sockets_and_views(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    first_grant = grant_for(fixture)
    other_state = tmp_path / 'other-run-state'
    other_state.mkdir()
    (other_state / 'retrieval.jsonl').touch()
    second_grant = replace(first_grant, run_id='RUN-other', invocation_id='INV-other',
                           call_log=str(other_state / 'retrieval.jsonl'))
    first_channel = make_channel(tmp_path, 'INV-test')
    second_channel = make_channel(tmp_path, 'INV-other')
    first = start_sidecar(first_grant, first_channel)
    second = start_sidecar(second_grant, second_channel)
    assert first.ready == second.ready == READY_LINE
    first_socket, second_socket = ((channel / SOCKET_NAME).lstat() for channel in (first_channel, second_channel))
    assert (first_socket.st_dev, first_socket.st_ino) != (second_socket.st_dev, second_socket.st_ino)
    for channel, grant in ((first_channel, first_grant), (second_channel, second_grant)):
        client = Client(channel)
        client.start()
        provenance = json.loads(text_of(client.call('context')))['provenance']
        assert provenance['invocation'] == f'{grant.run_id}/{grant.hop_id}/{grant.invocation_id}'
        client.close()
    boundary = execution_boundary.validate(Path(fixture['repo']), [SCRATCH], provider_channel=first_channel,
                                           provider_channel_writable=True)
    argv = execution_boundary.build_argv(
        boundary, [RELAY_INTERPRETER, '-I', '-S', '-B', '-c', VIEW_PROBE, str(first_channel), str(second_channel)])
    completed = subprocess.run(argv, capture_output=True, timeout=120, check=False)
    assert completed.returncode == 0, completed.stderr.decode(errors='replace')
    assert json.loads(completed.stdout) == {'other_channel_exists': False, 'other_socket_exists': False,
                                            'reaches_other': False, 'reaches_own': True}
    for sidecar in (first, second):
        sidecar.end_lifeline()
        assert sidecar.wait() == 0
    assert kinds(first_grant) == ['snapshot', 'connect', 'initialize', 'tools_listed', 'call', 'connect', 'exit']
    assert kinds(second_grant) == ['snapshot', 'connect', 'initialize', 'tools_listed', 'call', 'exit']


def test_one_client_at_a_time_reconnection_and_the_connection_cap(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    first = Client(channel)
    first.start()
    first.call('read', {'path': 'docs/guide.md'})
    concurrent = Client(channel)
    assert concurrent.closed_by_server()  # a second concurrent connection is closed at once
    first.close()
    again = Client(channel)  # a provider's reconnection is served
    again.start()
    again.call('read', {'path': 'docs/guide.md'})
    again.close()
    for _ in range(MAX_CONNECTIONS - 2):
        client = Client(channel)
        assert client.request('ping')['result'] == {}
        client.close()
    ninth = Client(channel)
    assert ninth.closed_by_server()
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    lines = read_log(Path(grant.call_log))
    assert [line['kind'] for line in lines][:9] == ['snapshot', 'connect', 'initialize', 'tools_listed', 'call',
                                                    'connect', 'initialize', 'tools_listed', 'call']
    assert [line['sequence'] for line in lines if line['kind'] == 'call'] == [1, 2]
    assert [line['kind'] for line in lines].count('connect') == MAX_CONNECTIONS
    assert lines[-1] == {**lines[-1], 'kind': 'exit', 'calls': 2, 'refused_connections': 2}


# -- TP-6: the call log without a reader ------------------------------------------

def test_more_than_a_mebibyte_of_call_log_without_a_reader(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    many = Path(fixture['repo']) / 'docs' / 'many'
    many.mkdir()
    for index in range(300):
        (many / (f'{index:03d}-' + 'n' * 200 + '.txt')).write_text(f'{index}\n')
    fixture = {**fixture, 'head': commit_all(Path(fixture['repo']), 'docs: many long names')}
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)  # its stdout and stderr are pipes nobody reads
    assert sidecar.ready == READY_LINE
    log = Path(grant.call_log)
    client = Client(channel)
    client.start()
    digests = []
    while log.stat().st_size <= 1024 * 1024:
        # a page of long names: as many entries as fit the answer, each one
        # a source of the call line
        result = client.call('list', {'path': 'docs/many'})
        assert result['isError'] is False
        text = text_of(result)
        assert git_read.text_size(text) <= LIMITS.answer_chars
        digests.append(digest(text))
        # the call's line is in the file by the time its answer has arrived
        last = read_log(log)[-1]
        assert (last['kind'], last['sequence'], last['answer_sha256']) == ('call', len(digests), digests[-1])
        assert last['outcome'] == 'truncated' and last['records'] == len(json.loads(text)['data']['entries'])
        assert len(log.read_bytes().splitlines()[-1]) < last['answered_bytes'] + 1024
    assert len(digests) > 20
    calls = [line for line in read_log(log) if line['kind'] == 'call']
    assert [line['answer_sha256'] for line in calls] == digests
    assert [line['sequence'] for line in calls] == list(range(1, len(digests) + 1))
    client.close()
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    assert sidecar.stderr() == b''
    assert kinds(grant)[-1] == 'exit'


def test_a_failed_log_write_refuses_that_and_every_later_call(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    log = Path(grant.call_log)
    client = Client(channel)
    client.start()
    # A file-size limit acts on the already open descriptor; the sidecar
    # ignores SIGXFSZ, so the write that crosses it fails (short or EFBIG).
    limit = log.stat().st_size + 1_500
    resource.prlimit(sidecar.process.pid, resource.RLIMIT_FSIZE, (limit, limit))
    results = [client.call('context') for _ in range(15)]
    refused = [text_of(result).startswith('log_unavailable: ') for result in results]
    first_refused = refused.index(True)
    assert first_refused >= 1 and all(refused[first_refused:])
    assert not any(result['isError'] for result in results[:first_refused])
    content = log.read_bytes()
    complete = content[:content.rfind(b'\n') + 1]
    assert len(content) <= limit
    calls = [json.loads(line) for line in complete.splitlines() if json.loads(line)['kind'] == 'call']
    assert [line['answer_sha256'] for line in calls] == [
        hashlib.sha256(text_of(result).encode('utf-8')).hexdigest() for result in results[:first_refused]]
    client.close()
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    assert log.read_bytes() == content  # nothing written after the failure, no exit line either
    assert sidecar.stderr() == b''


def test_every_answered_call_survives_sigkill(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    client = Client(channel)
    client.start()
    digests = []
    for tool, arguments in (('read', {'path': 'docs/guide.md'}), ('list', {'path': 'docs'}),
                            ('search', {'query': 'first'}), ('read', {'path': 'docs/missing'})):
        digests.append(digest(text_of(client.call(tool, arguments))))
    os.kill(sidecar.process.pid, signal.SIGKILL)
    assert sidecar.wait() == -signal.SIGKILL
    calls = [line for line in read_log(Path(grant.call_log)) if line['kind'] == 'call']
    assert [line['answer_sha256'] for line in calls] == digests
    assert [line['outcome'] for line in calls] == ['ok', 'ok', 'ok', 'refused']
    assert calls[2]['arguments']['query'] == 'first'
