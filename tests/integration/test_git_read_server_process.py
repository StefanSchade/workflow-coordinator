"""Process tests of the Git read sidecar (S2 of FTR-WFC-GIT-READ-MCP-SIDECAR).

TP-2 to TP-6 with the real sidecar process (``python -B -m
workflow_coordinator.git_read_server``), real temporary repositories, the
real Git and the real ``bwrap`` -- for every Git view of the sidecar and, in
TP-4 and TP-5, for the agent view, built by ``execution_boundary.build_argv``
exactly as an adapter builds it. The test process reads the sidecar's
``ready`` line and never reads its pipes again until the process has ended.
"""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import resource
import select
import signal
import stat
import subprocess
import sys
import time

import pytest

from tests.integration.test_git_read_bwrap import build_reference, grant_for, sleeping
from tests.unit.test_git_read_server import CLAUDE_INITIALIZE, Client, check_fields, connect, read_log, text_of
from workflow_coordinator import execution_boundary, git_read_server
from workflow_coordinator.execution_boundary import Mount, MountMode
from workflow_coordinator.git_read import LIMITS, TOOLS, GitReadGrant, text_size
from workflow_coordinator.git_read_server import (
    MAX_CONNECTIONS, READY_LINE, RELAY_INTERPRETER, SOCKET_NAME, encode_start, relay_argv, write_relay,
)


pytestmark = pytest.mark.ftr("FTR-WFC-GIT-READ-MCP-SIDECAR")

TIMEOUT = 30.0
SOURCE = Path(git_read_server.__file__).resolve().parents[1]

# The sidecar with one change after its start checks: the Git executable of
# its view is ``argv[1]``, a slow program, so a call can be caught mid-way.
SLOW_GIT_BOOTSTRAP = '''\
import dataclasses
import sys
from workflow_coordinator import git_read, git_read_server
original = git_read.start
def start(grant):
    reader = original(grant)
    reader.view = dataclasses.replace(reader.view, git=sys.argv[1])
    return reader
git_read.start = start
raise SystemExit(git_read_server.main())
'''

# A fake provider: runs its MCP server command (its arguments) with pipes,
# speaks to it like a provider and reports the answers; it also reports
# whether it can write into the channel.
FAKE_PROVIDER = r'''
import json
import os
import subprocess
import sys
channel = sys.argv[-1]
try:
    with open(os.path.join(channel, 'written-from-the-view'), 'w') as handle:
        handle.write('x')
    writable = True
except OSError:
    writable = False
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
              'params': {'name': 'read_file', 'arguments': {'path': 'README.md'}}}),
]
server.stdin.close()
print(json.dumps({'answers': answers, 'relay_exit': server.wait(timeout=20), 'channel_writable': writable}))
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
        client.connect('git-read.sock')
        client.close()
        return True
    except OSError:
        return False
print(json.dumps({'other_channel_exists': os.path.lexists(other),
                  'other_socket_exists': os.path.lexists(os.path.join(other, 'git-read.sock')),
                  'reaches_other': reaches(other), 'reaches_own': reaches(own)}))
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


class Sidecar:
    """The real sidecar process, started as the Coordinator will start it:
    the start line, then standard input kept open as the lifeline."""

    def __init__(self, grant: GitReadGrant, channel: Path, *, bootstrap: str | None = None,
                 arguments: tuple[str, ...] = ()) -> None:
        program = ['-c', bootstrap] if bootstrap else ['-m', 'workflow_coordinator.git_read_server']
        environment = dict(os.environ, PYTHONPATH=str(SOURCE), PYTHONDONTWRITEBYTECODE='1')
        self.process = subprocess.Popen([sys.executable, '-B', *program, *arguments], cwd=channel.parent,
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
def start_sidecar():
    started: list[Sidecar] = []

    def start(grant: GitReadGrant, channel: Path, **options) -> Sidecar:
        sidecar = Sidecar(grant, channel, **options)
        started.append(sidecar)
        return sidecar

    yield start
    for sidecar in started:
        sidecar.close()


def make_channel(root: Path, *names: str) -> Path:
    channel = root.joinpath('provider-channel', *(names or ('INV-test',)))
    channel.mkdir(parents=True)
    return channel


def long_channel(root: Path) -> Path:
    channel = make_channel(root, 'c' * 60, 'h' * 60, 'INV-test')
    assert len(str(channel / SOCKET_NAME).encode()) > 108
    return channel


def kinds(grant: GitReadGrant, path: Path | None = None) -> list[str]:
    lines = read_log(path or Path(grant.call_log))
    check_fields(lines, grant)
    return [line['kind'] for line in lines]


def slow_git(fixture: dict, token: str) -> Path:
    """A program in the common Git directory -- so inside the Git view --
    that sleeps instead of answering."""
    common = Path(fixture['repo']) / '.git'
    program = common / f'wfc-slow-git-{token}'
    program.write_text(f'#!/bin/sh\nexec /usr/bin/sleep {token}\n')
    program.chmod(0o755)
    return program


def wait_until(condition, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


class StdioClient:
    """A client speaking to an MCP server process over its standard input
    and output -- here the relay, as a provider does."""

    def __init__(self, process: subprocess.Popen) -> None:
        self.process = process
        self.lines = Lines(process.stdout.fileno())
        self.next_id = 0

    def request(self, method: str, params: object = None) -> dict:
        self.next_id += 1
        message: dict = {'jsonrpc': '2.0', 'id': self.next_id, 'method': method}
        if params is not None:
            message['params'] = params
        self.process.stdin.write(json.dumps(message).encode('utf-8') + b'\n')
        self.process.stdin.flush()
        answer = json.loads(self.lines.readline())
        assert answer['id'] == self.next_id
        return answer


# -- TP-2: lifecycle ----------------------------------------------------------

def test_ready_follows_listen_and_the_open_log_and_the_lifeline_end_exits(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    assert sidecar.ready == READY_LINE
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
    assert kinds(grant, opened) == ['connect', 'initialize', 'tools_listed', 'call', 'exit']
    assert sidecar.stderr() == b''
    assert not os.path.lexists(channel / SOCKET_NAME)  # removed on the graceful stop
    with pytest.raises(OSError):
        connect(channel)


def test_the_lifeline_end_during_a_call_exits_within_two_seconds(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    token = '3019'
    sidecar = start_sidecar(grant, channel, bootstrap=SLOW_GIT_BOOTSTRAP,
                            arguments=(str(slow_git(fixture, token)),))
    assert sidecar.ready == READY_LINE
    client = Client(channel)
    client.start()
    client.send({'jsonrpc': '2.0', 'id': 90, 'method': 'tools/call', 'params': {'name': 'log'}})
    marker = f'sleep\0{token}'.encode()
    assert wait_until(lambda: sleeping(marker))
    began = time.monotonic()
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    assert time.monotonic() - began < 2.0
    assert kinds(grant) == ['connect', 'initialize', 'tools_listed', 'exit']
    assert wait_until(lambda: not sleeping(marker), 5.0)
    assert not os.path.lexists(channel / SOCKET_NAME)


def test_sigkill_mid_call_leaves_no_process_behind(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    token = '3023'
    sidecar = start_sidecar(grant, channel, bootstrap=SLOW_GIT_BOOTSTRAP,
                            arguments=(str(slow_git(fixture, token)),))
    client = Client(channel)
    client.start()
    client.send({'jsonrpc': '2.0', 'id': 91, 'method': 'tools/call', 'params': {'name': 'log'}})
    marker = f'sleep\0{token}'.encode()
    assert wait_until(lambda: sleeping(marker))
    os.kill(sidecar.process.pid, signal.SIGKILL)
    assert sidecar.wait() == -signal.SIGKILL
    # bwrap --die-with-parent: the Git view and its process end with the sidecar
    assert wait_until(lambda: not sleeping(marker), 5.0)
    assert kinds(grant) == ['connect', 'initialize', 'tools_listed']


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


def test_a_refused_start_writes_one_fatal_line_and_no_ready(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = replace(grant_for(fixture), hop_base=fixture['baseline'])  # not the worktree's HEAD
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    assert sidecar.ready == b''
    assert sidecar.wait() == 1
    [line] = read_log(Path(grant.call_log))
    assert line['kind'] == 'fatal' and line['exception'] == 'GitReadStartRefused'
    assert line['message'].startswith('head_mismatch: ')
    assert os.listdir(channel) == []


# -- TP-3: the socket and the relay's relative connect --------------------------

def test_the_socket_is_0600_and_the_relay_connects_through_a_long_channel_path(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = long_channel(tmp_path)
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
        result = client.request('tools/call', {'name': 'read_file', 'arguments': {'path': 'README.md'}})['result']
        assert json.loads(text_of(result))['data']['content'] == 'hello\n'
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
    assert kinds(grant) == ['connect', 'initialize', 'tools_listed', 'call', 'exit']


# -- TP-4: the relay through the real agent view --------------------------------

@pytest.mark.parametrize('writable', [False, True], ids=['read-only channel (Claude)', 'writable channel (Codex)'])
def test_a_fake_provider_in_the_real_view_reaches_the_sidecar_through_the_relay(tmp_path, start_sidecar,
                                                                                writable):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = long_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    assert sidecar.ready == READY_LINE
    write_relay(str(channel))
    boundary = execution_boundary.validate(
        Path(fixture['repo']), [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_channel=channel, provider_channel_writable=writable)
    argv = execution_boundary.build_argv(
        boundary, [RELAY_INTERPRETER, '-I', '-S', '-B', '-c', FAKE_PROVIDER, *relay_argv(str(channel))])
    assert ['--bind' if writable else '--ro-bind', str(channel), str(channel)] == \
        argv[argv.index(str(channel)) - 1:argv.index(str(channel)) + 2]
    completed = subprocess.run(argv, capture_output=True, timeout=120, check=False)
    assert completed.returncode == 0, completed.stderr.decode(errors='replace')
    report = json.loads(completed.stdout)
    assert report['channel_writable'] is writable
    initialize, notification, listed, called = report['answers']
    assert notification is None
    assert initialize['result']['protocolVersion'] == '2025-11-25'
    assert [tool['name'] for tool in listed['result']['tools']] == list(TOOLS)
    assert called['result']['isError'] is False
    answer = json.loads(text_of(called['result']))
    assert answer['provenance']['revisions'] == {'revision': fixture['head']}
    assert answer['data']['content'] == 'hello\n'
    assert report['relay_exit'] == 0
    sidecar.end_lifeline()
    assert sidecar.wait() == 0
    lines = read_log(Path(grant.call_log))
    assert [line['kind'] for line in lines] == ['connect', 'initialize', 'tools_listed', 'call', 'exit']
    assert lines[1]['client_name'] == 'fake-provider'
    assert lines[2]['initialized_notification'] is True
    assert (lines[3]['tool'], lines[3]['outcome'], lines[3]['arguments']['revision']) == \
        ('read_file', 'ok', fixture['head'])


# -- TP-5: isolation --------------------------------------------------------------

def test_concurrent_invocations_have_distinct_sockets_and_views(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    first_grant = grant_for(fixture)
    other_state = tmp_path / 'other-run-state'
    other_state.mkdir()
    (other_state / 'git-read.jsonl').touch()
    second_grant = replace(first_grant, run_id='RUN-other', invocation_id='INV-other',
                           call_log=str(other_state / 'git-read.jsonl'))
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
    boundary = execution_boundary.validate(
        Path(fixture['repo']), [Mount(None, PurePosixPath('/tmp'), MountMode.SCRATCH)],
        provider_channel=first_channel, provider_channel_writable=True)
    argv = execution_boundary.build_argv(
        boundary, [RELAY_INTERPRETER, '-I', '-S', '-B', '-c', VIEW_PROBE, str(first_channel), str(second_channel)])
    completed = subprocess.run(argv, capture_output=True, timeout=120, check=False)
    assert completed.returncode == 0, completed.stderr.decode(errors='replace')
    assert json.loads(completed.stdout) == {'other_channel_exists': False, 'other_socket_exists': False,
                                            'reaches_other': False, 'reaches_own': True}
    for sidecar in (first, second):
        sidecar.end_lifeline()
        assert sidecar.wait() == 0
    assert kinds(first_grant) == ['connect', 'initialize', 'tools_listed', 'call', 'connect', 'exit']
    assert kinds(second_grant) == ['connect', 'initialize', 'tools_listed', 'call', 'exit']


def test_one_client_at_a_time_reconnection_and_the_connection_cap(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)
    first = Client(channel)
    first.start()
    first.call('read_file', {'path': 'README.md'})
    concurrent = Client(channel)
    assert concurrent.closed_by_server()  # a second concurrent connection is closed at once
    first.close()
    again = Client(channel)  # a provider's reconnection is served
    again.start()
    again.call('read_file', {'path': 'README.md'})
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
    assert [line['kind'] for line in lines][:8] == ['connect', 'initialize', 'tools_listed', 'call',
                                                    'connect', 'initialize', 'tools_listed', 'call']
    assert [line['sequence'] for line in lines if line['kind'] == 'call'] == [1, 2]
    assert [line['kind'] for line in lines].count('connect') == MAX_CONNECTIONS
    assert lines[-1] == {**lines[-1], 'kind': 'exit', 'calls': 2, 'refused_connections': 2}


# -- TP-6: the call log without a reader ------------------------------------------

def test_more_than_a_mebibyte_of_call_log_without_a_reader(tmp_path, start_sidecar):
    fixture = build_reference(tmp_path)
    grant = grant_for(fixture)
    channel = make_channel(tmp_path)
    sidecar = start_sidecar(grant, channel)  # its stdout and stderr are pipes nobody reads
    log = Path(grant.call_log)
    client = Client(channel)
    client.start()
    # 32 paths of 512 bytes, exactly the path-byte cap per call
    paths = [f'{index:02d}' + 'x' * 508 + '/p' for index in range(LIMITS.paths_per_call)]
    assert sum(len(path.encode()) for path in paths) == LIMITS.path_bytes_per_call
    digests = []
    while log.stat().st_size <= 1024 * 1024:
        result = client.call('log', {'paths': paths, 'max_count': 1})
        assert result['isError'] is False
        text = text_of(result)
        assert text_size(text) <= LIMITS.answer_chars
        digests.append(hashlib.sha256(text.encode('utf-8')).hexdigest())
        # the call's line is in the file by the time its answer has arrived
        last = read_log(log)[-1]
        assert (last['kind'], last['sequence'], last['answer_sha256']) == ('call', len(digests), digests[-1])
        assert len(json.dumps(last, ensure_ascii=False).encode()) < 20 * 1024
    assert len(digests) > 60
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
    for arguments in ({'path': 'README.md'}, {'path': 'src/app.py', 'line_count': 3}, {'path': 'missing'}):
        digests.append(hashlib.sha256(text_of(client.call('read_file', arguments)).encode('utf-8')).hexdigest())
    os.kill(sidecar.process.pid, signal.SIGKILL)
    assert sidecar.wait() == -signal.SIGKILL
    calls = [line for line in read_log(Path(grant.call_log)) if line['kind'] == 'call']
    assert [line['answer_sha256'] for line in calls] == digests
    assert [line['outcome'] for line in calls] == ['ok', 'ok', 'refused']
