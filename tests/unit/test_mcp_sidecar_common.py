"""Unit tests of the mechanics WFC's MCP sidecars share (slice GM-S1 of
FTR-WFC-MCP-SHARED-SIDECAR-REFACTORING, path G-b in its narrowest form).

GM-S1 moves code and changes no semantics, so what it has to pin is that the
mechanics it extracted are the same ones and are used in the same order:

* the one dispatch-frame lifecycle, `operator._SidecarScope`, with the order
  of its steps -- the ``start`` record, the process, the start line, the wait
  for ``ready``, the relay in the channel before the provider runs, the
  adapter, the lifeline closed, the wait, the socket name removed, the
  read-back and the ``stop`` record with the start verification -- pinned for
  both existing parameterizations, Git read and retrieval, against a fake
  sidecar process and a fake provider;
* the two `operator._SidecarDescription` values: exactly the module,
  environment, waits, call log, socket name, named error and refusal class
  each capability had before the extraction;
* the transport and MCP framing: one implementation in `mcp_sidecar_common`,
  re-exported under the names `git_read_server` and `retrieval_server` have
  always offered;
* the endpoints: one sequence per adapter, Git read first, with the
  provider registration written once for it.

What each capability *means* -- its grant, tools, backends, limits, call-log
contents, context lines and failure policy (MD-11, CS-MD-11) -- is pinned
where it always was: ``test_git_read_server.py``, ``test_retrieval_server.py``,
the launch goldens in ``test_git_read_integration.py`` and
``test_retrieval_integration.py``, and the dispatch tests
``tests/integration/test_git_read_dispatch.py`` and
``test_retrieval_dispatch.py``. None of them is touched by this slice, and
the grant derivation of each scope stays theirs: the lifecycle tests here
hand the scope its grant and pin what the lifecycle does with it.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from workflow_coordinator import git_read, git_read_server, mcp_sidecar_common, operator, retrieval
from workflow_coordinator import retrieval_server
from workflow_coordinator.adapter import AgentExecutionOutcome, ExecutionResultValidationError
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.git_read_server import GitReadEndpoint
from workflow_coordinator.retrieval_server import RetrievalEndpoint

pytestmark = pytest.mark.ftr('FTR-WFC-MCP-SHARED-SIDECAR-REFACTORING')

# The two parameterizations whose lifecycle is the shared one step for step.
# Since GM-S4b there is a third, the generic MCP bridge
# (``operator._McpBridgeScope``): it shares these mechanics but starts its
# process at the *probe*, before the prompt exists, and therefore owns its
# ``execute``, read-back, stop record and socket removal. What it does with
# them is pinned in ``test_mcp_service_dispatch.py``; nothing here is a
# registry or a plugin type either way.
SIDECARS = ('git_read', 'retrieval')

HOP_BASE = 'a' * 40
RUN_BASELINE = 'b' * 40
INVOCATION = 'INV-GMS1'


# -- the two descriptions -------------------------------------------------------

def test_the_git_read_description_is_exactly_the_capability_it_had():
    sidecar = operator._GIT_READ_SIDECAR
    assert (sidecar.name, sidecar.tools, sidecar.capability) == (
        'git_read', 'Git read', 'the Git read capability')
    assert sidecar.log_name == operator.GIT_READ_LOG == 'git-read.jsonl'
    assert sidecar.module == 'workflow_coordinator.git_read_server'
    assert sidecar.environment() is operator._GIT_READ_SIDECAR_ENVIRONMENT
    assert sidecar.environment() == {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8',
                                     'PYTHONDONTWRITEBYTECODE': '1'}
    assert (sidecar.ready_seconds, sidecar.stop_seconds) == (10.0, 3.0)
    assert sidecar.not_initialized == operator.GIT_READ_NOT_INITIALIZED == 'git_read_not_initialized'
    assert sidecar.setup_error is operator.GitReadSetupError
    assert sidecar.socket_name == git_read_server.SOCKET_NAME == 'git-read.sock'
    assert sidecar.encode_start is git_read_server.encode_start
    assert sidecar.log_identity is git_read_server.log_identity
    assert sidecar.write_relay is git_read_server.write_relay


def test_the_retrieval_description_is_exactly_the_capability_it_had():
    sidecar = operator._RETRIEVAL_SIDECAR
    assert (sidecar.name, sidecar.tools, sidecar.capability) == (
        'retrieval', 'retrieval', 'the retrieval capability')
    assert sidecar.log_name == operator.RETRIEVAL_LOG == 'retrieval.jsonl'
    assert sidecar.module == 'workflow_coordinator.retrieval_server'
    assert sidecar.environment() is operator._RETRIEVAL_SIDECAR_ENVIRONMENT
    assert sidecar.environment() == {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8',
                                     'PYTHONDONTWRITEBYTECODE': '1'}
    # The snapshot is built before ``ready``: its limit plus 15 s.
    assert sidecar.ready_seconds == retrieval.LIMITS.snapshot_seconds + 15.0 == 75.0
    assert sidecar.stop_seconds == 3.0
    assert sidecar.not_initialized == operator.RETRIEVAL_NOT_INITIALIZED == 'retrieval_not_initialized'
    assert sidecar.setup_error is operator.RetrievalSetupError
    assert sidecar.socket_name == retrieval_server.SOCKET_NAME == 'retrieval.sock'
    assert sidecar.encode_start is retrieval_server.encode_start
    assert sidecar.log_identity is retrieval_server.log_identity
    assert sidecar.write_relay is retrieval_server.write_relay


# The lifecycle, written once: no scope defines a step of it again.
LIFECYCLE = ('_check_request', '_revalidated_checkout', '_append', '_start_sidecar', '_refuse_unready',
             '_stop', '_remove_socket', '_read_back', '_finish', 'execute')


def test_both_scopes_share_one_lifecycle_and_add_only_their_own_grant_and_start_record():
    for scope in (operator._GitReadScope, operator._RetrievalScope):
        assert issubclass(scope, operator._SidecarScope)
        assert isinstance(scope.sidecar, operator._SidecarDescription)
        assert {'_grant', '_start_record'} <= set(vars(scope))
        for name in LIFECYCLE:
            assert name not in vars(scope), f'{scope.__name__} defines {name} again'
            assert name in vars(operator._SidecarScope)
    assert operator._GitReadScope.sidecar is operator._GIT_READ_SIDECAR
    assert operator._RetrievalScope.sidecar is operator._RETRIEVAL_SIDECAR


# -- the lifecycle, for both parameterizations ----------------------------------

class _Pipe:
    """The sidecar's standard input or output as the scope uses it: written
    to, flushed and closed, each recorded."""

    def __init__(self, events: list, name: str) -> None:
        self._events = events
        self._name = name
        self.written = b''

    def write(self, data: bytes) -> int:
        self.written += data
        self._events.append(f'{self._name}:write')
        return len(data)

    def flush(self) -> None:
        self._events.append(f'{self._name}:flush')

    def close(self) -> None:
        self._events.append(f'{self._name}:close')

    def fileno(self) -> int:
        return 0


class _Process:
    """A started sidecar, for the scope alone: it serves nothing and writes no
    call-log line (the fake provider below writes the lines a served sidecar
    would have written)."""

    pid = -1

    def __init__(self, events: list, argv, *, cwd, stdin, stdout, stderr, env, start_new_session) -> None:
        self.argv = tuple(argv)
        self.cwd = cwd
        self.env = dict(env)
        self.start_new_session = start_new_session
        self.pipes = (stdin, stdout, stderr)
        self._events = events
        self.stdin = _Pipe(events, 'stdin')
        self.stdout = _Pipe(events, 'stdout')
        self.returncode = None
        self.waits: list[float | None] = []
        events.append('process')

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waits.append(timeout)
        self._events.append('wait')
        self.returncode = 0
        return 0


def _subprocess(events: list, started: list):
    """`operator.subprocess` with a fake `Popen`; the names the scope uses of
    it keep the real ones."""
    def popen(argv, **keywords):
        process = _Process(events, argv, **keywords)
        started.append(process)
        return process

    return SimpleNamespace(Popen=popen, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL,
                           TimeoutExpired=subprocess.TimeoutExpired)


class _Provider:
    """The provider adapter the scope wraps: it records what it finds in the
    channel and appends the call-log lines a served sidecar would have
    written, so the scope's read-back and start verification see them."""

    def __init__(self, events: list, channel: Path, log_path: Path, *, kinds=(), raises=None) -> None:
        self._events = events
        self._channel = channel
        self._log_path = log_path
        self._kinds = kinds
        self._raises = raises
        self.seen: list[dict] = []

    def execute(self, request):
        self.seen.append({name: (self._channel / name).exists()
                          for name in ('git-read-relay.py', 'retrieval-relay.py')})
        for kind in self._kinds:
            _append(self._log_path, {'kind': kind, 'run': 'RUN-GMS1', 'hop': 'H001', 'invocation': INVOCATION})
        self._events.append('adapter')
        if self._raises is not None:
            raise self._raises
        return AgentExecutionOutcome(
            candidate_result=None, stdout='', stderr='', returncode=0, timed_out=False,
            diagnostics=('fake diagnostic',),
        )


def _append(path: Path, record: dict) -> None:
    with open(path, 'ab') as handle:
        handle.write(mcp_sidecar_common.encode_line(record))


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def _kinds(path: Path) -> list[str]:
    return [line['kind'] for line in _lines(path)]


def _grant_for(name: str, log_path: Path):
    facts = dict(repository='repo', run_id='RUN-GMS1', hop_id='H001', invocation_id=INVOCATION,
                 phase='implement', git_dir='/repo/.git', common_dir='/repo/.git', hop_base=HOP_BASE,
                 run_baseline=RUN_BASELINE, call_log=str(log_path))
    if name == 'git_read':
        return git_read.GitReadGrant(**facts)
    return retrieval.RetrievalGrant(**facts, roots=(retrieval.ServedRoot('docs'),))


def _frame(name: str, tmp_path: Path, monkeypatch, *, kinds=(), raises=None, ready=True):
    """One invocation's scope of ``name``, with a fake sidecar process and a
    fake provider; the grant is handed to it (each scope's own derivation is
    pinned by its own tests). Returns the scope, the recorded events, the
    started processes and the provider."""
    run_root = tmp_path / 'run'
    channel = tmp_path / 'channel'
    run_root.mkdir()
    channel.mkdir()
    events: list[str] = []
    started: list[_Process] = []

    def read_ready_line(fd: int, timeout: float) -> bool:
        events.append(f'ready:{timeout:g}')
        return ready

    monkeypatch.setattr(operator, 'subprocess', _subprocess(events, started))
    monkeypatch.setattr(operator, '_read_ready_line', read_ready_line)
    sidecar = operator._GIT_READ_SIDECAR if name == 'git_read' else operator._RETRIEVAL_SIDECAR
    log_path = run_root / sidecar.log_name
    provider = _Provider(events, channel, log_path, kinds=kinds, raises=raises)
    facts = dict(adapter_kind='claude_cli', phase='implement', run=SimpleNamespace(run_id='RUN-GMS1'),
                 association=object(), state_root=tmp_path / 'state', repository=tmp_path / 'repo',
                 run_root=run_root, channel=channel)
    if name == 'git_read':
        scope = operator._GitReadScope(provider, **facts)
    else:
        scope = operator._RetrievalScope(
            provider, view=SimpleNamespace(phase='implement', retrieval_active=True, declarations=(),
                                          retrievable=()),
            **facts)
    grant = _grant_for(name, log_path)
    scope._grant = lambda request: (grant, '2.43.0')
    # The sidecar's socket name in the channel, bound as the sidecar binds it
    # (by the relative name, whatever the channel path's length) and left
    # behind as a stopped sidecar leaves it, for the scope to remove.
    bound = mcp_sidecar_common.bind_channel_socket(str(channel), sidecar.socket_name)
    bound.listener.close()
    os.close(bound.channel_fd)
    return scope, events, started, provider


def _request():
    return SimpleNamespace(invocation=SimpleNamespace(run_id='RUN-GMS1', hop_id='H001',
                                                      invocation_id=INVOCATION))


@pytest.mark.parametrize('name', SIDECARS)
def test_the_shared_lifecycle_runs_its_steps_in_one_order(name, tmp_path, monkeypatch):
    scope, events, started, provider = _frame(
        name, tmp_path, monkeypatch, kinds=('connect', 'initialize', 'tools_listed', 'call', 'exit'))
    sidecar = scope.sidecar
    outcome = scope.execute(_request())

    # The order: the start line is in the log before the process exists; the
    # process gets the grant on its standard input and nothing else is read of
    # it after ``ready``; the relay reaches the channel before the adapter
    # runs; the lifeline is closed before the wait, and the stop line is
    # appended last.
    assert events == ['process', 'stdin:write', 'stdin:flush', f'ready:{sidecar.ready_seconds:g}',
                      'stdout:close', 'adapter', 'stdin:close', 'wait']
    log_path = scope.log_path
    assert _kinds(log_path) == ['start', 'connect', 'initialize', 'tools_listed', 'call', 'exit', 'stop']

    [process] = started
    assert process.argv == (operator.sys.executable, '-B', '-m', sidecar.module)
    assert process.env == dict(sidecar.environment()) and process.start_new_session is True
    assert process.cwd == scope.run_root
    assert process.pipes == (subprocess.PIPE, subprocess.PIPE, subprocess.DEVNULL)
    assert process.stdin.written == sidecar.encode_start(
        _grant_for(name, log_path), str(scope.channel))
    assert process.waits == [sidecar.stop_seconds]

    # The relay was in the channel when the provider ran, and the socket name
    # is gone afterwards.
    relay = 'git-read-relay.py' if name == 'git_read' else 'retrieval-relay.py'
    assert provider.seen == [{'git-read-relay.py': name == 'git_read',
                              'retrieval-relay.py': name == 'retrieval'}]
    assert (scope.channel / relay).is_file()
    assert not os.path.lexists(scope.channel / sidecar.socket_name)

    # The stop record and the diagnostic line: the read-back's counts and the
    # confirmed start verification.
    stop = _lines(log_path)[-1]
    assert stop == {'kind': 'stop', 'run': 'RUN-GMS1', 'hop': 'H001', 'invocation': INVOCATION,
                    'stopped': 'graceful', 'exit_status': 0, 'connect': 1, 'initialize': 1,
                    'tools_listed': 1, 'calls': 1, 'verification': 'confirmed'}
    assert outcome.diagnostics == ('fake diagnostic', (
        f'{sidecar.name} sidecar graceful (exit status 0): 1 connect, 1 initialize, 1 tools_listed, '
        '1 call line(s); start verification: confirmed; sidecar record: exit'))


@pytest.mark.parametrize('name', SIDECARS)
def test_a_provider_that_listed_no_tool_ends_the_hop_named_after_the_stop_record(name, tmp_path, monkeypatch):
    scope, events, _, _ = _frame(name, tmp_path, monkeypatch, kinds=('connect', 'initialize', 'exit'))
    sidecar = scope.sidecar
    with pytest.raises(ExecutionResultValidationError) as caught:
        scope.execute(_request())
    assert str(caught.value).startswith(
        f'{sidecar.not_initialized}: the provider exited 0 without having listed the {sidecar.tools} tools '
        '(no tools_listed line in the call log)')
    # The stop line is written before the Hop is ended, and it carries the
    # named verification.
    stop = _lines(scope.log_path)[-1]
    assert (stop['kind'], stop['verification'], stop['tools_listed']) == ('stop', sidecar.not_initialized, 0)
    assert caught.value.outcome.diagnostics[-1].endswith(
        f'start verification: {sidecar.not_initialized}; sidecar record: exit')
    assert events[-1] == 'wait'


@pytest.mark.parametrize('name', SIDECARS)
def test_an_adapter_that_raised_is_recorded_as_such_and_its_exception_decides(name, tmp_path, monkeypatch):
    raised = RuntimeError('the provider failed')
    scope, _, _, _ = _frame(name, tmp_path, monkeypatch, kinds=('connect',), raises=raised)
    with pytest.raises(RuntimeError) as caught:
        scope.execute(_request())
    assert caught.value is raised
    stop = _lines(scope.log_path)[-1]
    assert (stop['kind'], stop['verification']) == ('stop', 'adapter_raised')


@pytest.mark.parametrize('name', SIDECARS)
def test_a_sidecar_that_never_became_ready_refuses_the_dispatch_as_not_started(name, tmp_path, monkeypatch):
    scope, events, _, provider = _frame(name, tmp_path, monkeypatch, ready=False)
    sidecar = scope.sidecar
    with pytest.raises(sidecar.setup_error) as caught:
        scope.execute(_request())
    assert str(caught.value) == (
        f'{sidecar.name}: the sidecar did not become ready within {sidecar.ready_seconds:g} s (graceful)')
    # The provider never ran, no relay was written, and the socket name was
    # removed with the sidecar; the stop line names the start that failed.
    assert 'adapter' not in events and provider.seen == []
    assert os.listdir(scope.channel) == []
    assert _kinds(scope.log_path) == ['start', 'stop']
    assert _lines(scope.log_path)[-1] == {
        'kind': 'stop', 'run': 'RUN-GMS1', 'hop': 'H001', 'invocation': INVOCATION, 'stopped': 'graceful',
        'exit_status': 0, 'verification': 'not_started'}


@pytest.mark.parametrize('name', SIDECARS)
def test_the_start_record_is_the_capabilitys_own_and_opens_this_invocations_lines(name, tmp_path, monkeypatch):
    scope, _, _, _ = _frame(name, tmp_path, monkeypatch, kinds=('tools_listed',))
    scope.execute(_request())
    start = _lines(scope.log_path)[0]
    assert start['kind'] == 'start'
    assert (start['run'], start['hop'], start['invocation']) == ('RUN-GMS1', 'H001', INVOCATION)
    assert (start['phase'], start['adapter'], start['git_version']) == ('implement', 'claude_cli', '2.43.0')
    assert start['claude_profile'] == 'git_read'  # the one MD-10 (a) variant, for both capabilities
    expected = list(git_read.TOOLS) if name == 'git_read' else list(retrieval.TOOLS)
    assert start['tools'] == expected
    # What only one capability records stays only there.
    assert ('run_baseline' in start, 'roots' in start) == (name == 'git_read', name == 'retrieval')


@pytest.mark.parametrize('name', SIDECARS)
def test_the_environment_is_read_from_its_constant_when_the_process_starts(name, tmp_path, monkeypatch):
    """The dispatch integration tests substitute the sidecar's environment on
    the module constant -- ``operator._GIT_READ_SIDECAR_ENVIRONMENT`` and its
    retrieval twin -- so the sidecar imports the checkout's source; the shared
    lifecycle therefore reads the constant when it starts the process instead
    of capturing it, and that constant stays the one place the environment is
    stated."""
    constant = f'_{name.upper()}_SIDECAR_ENVIRONMENT'
    scope, _, started, _ = _frame(name, tmp_path, monkeypatch, kinds=('tools_listed',))
    substituted = dict(getattr(operator, constant), PYTHONPATH='/planted/src')
    monkeypatch.setattr(operator, constant, substituted)
    scope.execute(_request())
    [process] = started
    assert process.env == substituted and process.env['PYTHONPATH'] == '/planted/src'


@pytest.mark.parametrize('name', SIDECARS)
def test_a_call_log_that_cannot_be_created_refuses_before_any_process(name, tmp_path, monkeypatch):
    scope, events, started, _ = _frame(name, tmp_path, monkeypatch)
    scope.log_path.mkdir()  # not a regular file
    sidecar = scope.sidecar
    with pytest.raises(sidecar.setup_error) as caught:
        scope.execute(_request())
    assert str(caught.value).startswith(
        f'{sidecar.name}: the call log {sidecar.log_name} cannot be created or its start line written:')
    assert events == [] and started == []


# -- the transport and MCP framing: one implementation --------------------------

SHARED = ('SOCKET_NAME', 'RELAY_NAME', 'RELAY_INTERPRETER', 'RELAY_SOURCE', 'PROTOCOL_VERSIONS',
          'LATEST_PROTOCOL_VERSION', 'MAX_CONNECTIONS', 'CLIENT_TEXT_CHARS', 'FATAL_MESSAGE_CHARS',
          'START_LINE_BYTES', 'LOG_LOCK_WAIT_SECONDS', 'EXIT_GRACE_SECONDS', 'READY_LINE', 'LOG_UNAVAILABLE',
          'PARSE_ERROR', 'INVALID_REQUEST', 'METHOD_NOT_FOUND', 'INVALID_PARAMS', 'NOT_INITIALIZED',
          'bounded_text', 'valid_text', 'encode_line', 'CallLog', 'ChannelSocket', 'bind_channel_socket',
          'FrameTooLong', 'take_line', 'Incoming', 'decode_message', 'response', 'error_response',
          'StartLineError', 'read_start_line', 'relay_source', 'write_relay', 'relay_argv')


def test_the_git_read_sidecar_offers_the_shared_framing_under_its_own_names():
    """The extraction is a move: every name `git_read_server` offered before
    GM-S1 is the object `mcp_sidecar_common` defines, so a caller that
    imports it from either module gets the same mechanics."""
    for name in SHARED:
        assert getattr(git_read_server, name) is getattr(mcp_sidecar_common, name), name


def test_the_shared_defaults_are_the_first_sidecars_names_byte_for_byte():
    """The default channel-socket and relay names stayed the Git read
    sidecar's, so no generated relay, bound socket or signature changed."""
    assert mcp_sidecar_common.SOCKET_NAME == 'git-read.sock'
    assert mcp_sidecar_common.RELAY_NAME == 'git-read-relay.py'
    assert mcp_sidecar_common.RELAY_SOURCE == mcp_sidecar_common.relay_source('git-read.sock')
    assert mcp_sidecar_common.ChannelSocket.__dataclass_fields__['name'].default == 'git-read.sock'
    assert retrieval_server.RELAY_SOURCE == mcp_sidecar_common.relay_source('retrieval.sock')
    assert retrieval_server.RELAY_SOURCE != mcp_sidecar_common.RELAY_SOURCE


# -- the endpoints: one sequence, one registration ------------------------------

def test_both_endpoints_are_the_one_registration_shape_with_their_own_facts():
    channel = '/state/run/provider-channel/INV-1'
    git, cold = GitReadEndpoint(channel), RetrievalEndpoint(channel)
    for endpoint in (git, cold):
        assert isinstance(endpoint, mcp_sidecar_common.SidecarEndpoint)
        assert endpoint.command == mcp_sidecar_common.RELAY_INTERPRETER
        assert endpoint.args == tuple(mcp_sidecar_common.relay_argv(channel, endpoint.relay_name)[1:])
        assert endpoint.tool_names() == tuple(f'mcp__{endpoint.server}__{tool}' for tool in endpoint.tools)
    # Neither is the other, so an adapter still refuses a swapped endpoint.
    assert not isinstance(git, RetrievalEndpoint) and not isinstance(cold, GitReadEndpoint)
    assert (git.server, git.timeout_seconds, git.startup_timeout_seconds) == ('wfc_git', 20, 20)
    assert (cold.server, cold.timeout_seconds, cold.startup_timeout_seconds) == ('wfc_retrieval', 40, 20)
    assert (git.relay_name, cold.relay_name) == ('git-read-relay.py', 'retrieval-relay.py')


def test_each_adapter_holds_one_sequence_of_endpoints_git_read_first(tmp_path):
    channel = str(tmp_path / 'channel')
    git, cold = GitReadEndpoint(channel), RetrievalEndpoint(channel)
    claude = ClaudeCliAdapter(tmp_path, model='m', reasoning_effort='high', extra_environment_names=())
    codex = CodexCliAdapter(tmp_path, model='m', reasoning_effort='high')
    assert claude.endpoints == () and codex.endpoints == ()
    for plain in (claude, codex):
        assert replace(plain, git_read=git, retrieval=cold).endpoints == (git, cold)
        assert replace(plain, git_read=git).endpoints == (git,)
        assert replace(plain, retrieval=cold).endpoints == (cold,)


def test_the_codex_registration_is_written_once_for_the_sequence(tmp_path):
    """The blocks of the held endpoints, in their order: the Git read block
    unchanged and the retrieval block after it (CS-MD-10)."""
    channel = str(tmp_path / 'channel')
    for git in (None, GitReadEndpoint(channel)):
        for cold in (None, RetrievalEndpoint(channel)):
            adapter = CodexCliAdapter(tmp_path, model='m', reasoning_effort='high', git_read=git,
                                      retrieval=cold)
            assert adapter.mcp_arguments() == adapter.git_read_arguments() + adapter.retrieval_arguments()
            assert len(adapter.mcp_arguments()) == 12 * len(adapter.endpoints)
