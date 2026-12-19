"""The dispatch of declared external MCP services (slice GM-S4b of
FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION).

This file is the slice's acceptance list, point by point, in the Coordinator:

* *launches without a bridged service are byte-identical*, for both
  providers, against the unchanged launch goldens -- and the registration of
  a delivered service, one stdio server per service beside the existing WFC
  endpoints, with its tools as ``mcp__<service>__<tool>``;
* *every row of the availability matrix*, for an optional and for a required
  service: available is delivered; unavailable is a Hop without the service
  when it is optional and a not-started refusal when the Commission requires
  it; unauthorized and incompatible are not-started refusals either way;
* *a required service that is delivered and never called gives a normal
  outcome with no diagnostic* (GM-R15, broad review H006 observation N5);
* *calls failed* and *service lost* give the decided records and diagnostics
  and never a stop (GM-Q-1 R3);
* *the context lines name no requirement* and contain no request to use a
  service (GM-R15, CS-MD-4);
* ``direct`` *inert and shown*, and *the call log kept by* ``wfc archive``;
* the not-started refusals' place among the recovery classes (KS-Q-7): none
  -- no Hop is charged and the Run is unchanged;
* no secret value in any record, diagnostic or refusal (MS-2), searched here
  as well as in the bridge's own tests.

Deterministic and offline: no provider, no bridge process and no service. The
bridge process is replaced by a stand-in that writes the probe lines the real
one writes; the real process against the reference server is
``test_mcp_bridge_server.py`` and
``tests/integration/test_mcp_bridge_process.py``, and the frame's wiring is
``test_mcp_service_dispatch_frame.py``.
"""

from __future__ import annotations

import json
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

from tests.unit import test_launch_golden_baseline as golden
from tests.unit.test_git_read_integration import _context_run
from workflow_coordinator import mcp_bridge, operator
from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    AgentExecutionOutcome,
    AgentExecutionRequest,
    ExecutionResultValidationError,
    Invocation,
)
from workflow_coordinator.claude_adapter import GIT_READ_MCP_CONFIG, WFC_MCP_CONFIG, ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.frontdoor.archive import CHECKOUT_ALLOW, _plan_run_files, collect_run_files
from workflow_coordinator.git_read_server import GitReadEndpoint
from workflow_coordinator.mcp_bridge import LIMITS, BridgeEndpoint, ServiceDeclaration, StartOutcome
from workflow_coordinator.model import (
    MCP_CALL_TIMEOUT_MAXIMUM_SECONDS,
    MCP_CREDENTIAL_FILE_REFUSED,
    MCP_CREDENTIAL_REFERENCE_ABSENT,
    ExecutionBinding,
    McpServiceDeclaration,
    RunExecutionConfiguration,
)
from workflow_coordinator.operator import McpBridgeSetupError, McpServiceContext, McpServiceDispatch
from workflow_coordinator.resource_plan import BASE_ENVIRONMENT_NAMES, CLAUDE_GIT_READ_PROFILE

pytestmark = pytest.mark.ftr('FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION')

SERVICE = 'reference'
TOOLS = ('fixed_text', 'echo')
TOOL_NAMES = tuple(f'mcp__{SERVICE}__{tool}' for tool in TOOLS)
CREDENTIAL = 'WFC_MCP_REFERENCE'
TOKEN = 'reference-token-value'


def declaration(name: str = SERVICE, **changes) -> McpServiceDeclaration:
    values = dict(name=name, address='http://service.homelab.invalid:8080/mcp', transport='http',
                  tools=TOOLS, credential=CREDENTIAL)
    values.update(changes)
    return McpServiceDeclaration(**values)


def configuration(*, boundary: str = 'bubblewrap', services=(SERVICE,), phases=None
                  ) -> RunExecutionConfiguration:
    binding = ExecutionBinding('claude_cli', 'fixture-model', 'high')
    return RunExecutionConfiguration(
        schema_version=2, bindings=MappingProxyType({}),
        phase_bindings=MappingProxyType({'implement': binding, 'review': binding}),
        boundary=boundary,
        mcp_services=tuple(declaration(name, phases=phases) for name in services),
    )


# -- activation: declared, authorized, and under bubblewrap only ---------------


def test_an_authorized_phase_under_bubblewrap_is_given_the_declared_service():
    assert configuration().mcp_services_for('implement') == (declaration(),)


def test_a_phase_outside_the_operators_authorization_is_given_nothing():
    pinned = configuration(phases=('review',))
    assert pinned.mcp_services_for('implement') == ()
    assert pinned.mcp_services_for('review') == (declaration(phases=('review',)),)


@pytest.mark.parametrize('boundary', ['direct'])
def test_under_direct_the_declaration_stays_inert(boundary):
    """MS-11: active under ``bubblewrap`` only. The declaration is still
    pinned and shown -- the plan display's own test below -- and nothing is
    started, registered or stated."""
    assert configuration(boundary=boundary).mcp_services_for('implement') == ()


def test_an_undeclared_run_is_given_nothing():
    assert RunExecutionConfiguration(
        schema_version=2, bindings=MappingProxyType({}), boundary='bubblewrap',
    ).mcp_services_for('implement') == ()


# -- the launch: byte-identical without, one server per delivered service with --


def _endpoint(root: Path, name: str = SERVICE, **changes) -> BridgeEndpoint:
    return BridgeEndpoint.of(str(root / 'channel'), ServiceDeclaration(
        name=name, address='http://service.homelab.invalid:8080/mcp', tools=TOOLS, **changes))


def _capture(case: str, root: Path, monkeypatch: pytest.MonkeyPatch, *, services=(), git_read=False):
    """The golden test's own capture, the adapters constructed holding this
    invocation's endpoints."""
    endpoints = {'mcp_services': services,
                 'git_read': GitReadEndpoint(str(root / 'channel')) if git_read else None}
    monkeypatch.setattr(golden, 'ClaudeCliAdapter', partial(ClaudeCliAdapter, **endpoints))
    monkeypatch.setattr(golden, 'CodexCliAdapter', partial(CodexCliAdapter, **endpoints))
    return golden.capture_adapter(case, root, monkeypatch)


@pytest.mark.parametrize('case', golden.ADAPTER_CASES)
def test_without_a_bridged_service_every_launch_is_the_golden(case, tmp_path, monkeypatch):
    """GM-R13, the slice's first acceptance point: declaring nothing, and
    delivering nothing, changes nothing."""
    captured = _capture(case, tmp_path, monkeypatch, services=())
    assert captured == golden._adapter_golden(case)
    assert not (tmp_path / 'channel' / WFC_MCP_CONFIG).exists()
    assert not (tmp_path / 'channel' / GIT_READ_MCP_CONFIG).exists()


def _relay_args(channel: str, relay: str) -> list[str]:
    return ['-I', '-S', '-B', f'{channel}/{relay}', channel]


@pytest.mark.parametrize('case', ['claude_cli/direct', 'claude_cli/bubblewrap'])
def test_a_claude_launch_with_a_bridged_service_registers_one_more_stdio_server(
        case, tmp_path, monkeypatch):
    expected = golden._adapter_golden(case)
    captured = _capture(case, tmp_path, monkeypatch, services=(_endpoint(tmp_path),))
    argv = list(expected['argv'])
    argv[argv.index('--safe-mode')] = '--disable-slash-commands'
    at = argv.index('--strict-mcp-config') + 1
    argv[at:at] = [f'--mcp-config=<root>/channel/{WFC_MCP_CONFIG}',
                   '--allowedTools=' + ','.join(TOOL_NAMES)]
    assert captured['argv'] == argv
    settings = json.loads(json.dumps(expected['settings']))
    settings['permissions']['allow'] += list(TOOL_NAMES)
    assert captured['settings'] == settings
    # The one MD-10 (a) variant, as for the two WFC endpoints: no new variant.
    environment = dict(expected['environment'])
    environment.update(CLAUDE_GIT_READ_PROFILE)
    assert captured['environment'] == environment
    base = [name for name in expected['environment'] if name in BASE_ENVIRONMENT_NAMES]
    rest = [name for name in expected['environment'] if name not in BASE_ENVIRONMENT_NAMES]
    assert list(captured['environment']) == [*base, *(name for name, _ in CLAUDE_GIT_READ_PROFILE), *rest]
    assert (captured['cwd'], captured['pass_fds']) == (expected['cwd'], expected['pass_fds'])
    channel = str(tmp_path / 'channel')
    configuration_file = json.loads((tmp_path / 'channel' / WFC_MCP_CONFIG).read_text())
    assert configuration_file == {'mcpServers': {SERVICE: {
        'type': 'stdio', 'command': '/usr/bin/python3',
        'args': _relay_args(channel, mcp_bridge.relay_name(SERVICE)), 'timeout': 40000}}}
    assert not (tmp_path / 'channel' / GIT_READ_MCP_CONFIG).exists()


@pytest.mark.parametrize('case', ['claude_cli/direct', 'claude_cli/bubblewrap'])
def test_a_claude_launch_puts_the_wfc_endpoints_first_and_the_services_after_them(
        case, tmp_path, monkeypatch):
    captured = _capture(case, tmp_path, monkeypatch, git_read=True,
                        services=(_endpoint(tmp_path), _endpoint(tmp_path, 'second')))
    [allowed] = [item for item in captured['argv'] if item.startswith('--allowedTools=')]
    tools = allowed.partition('=')[2].split(',')
    assert [name for name in tools if name.startswith('mcp__wfc_git__')]
    assert tools[-4:] == [*TOOL_NAMES, 'mcp__second__fixed_text', 'mcp__second__echo']
    # Every endpoint is one entry of the one shared file. Its *key* order is
    # not the registration order: `persistence.atomic_write_json` writes every
    # Coordinator-owned JSON file with sorted keys, so the order the provider
    # is given is the one pinned above, on the command line.
    servers = json.loads((tmp_path / 'channel' / WFC_MCP_CONFIG).read_text())['mcpServers']
    assert sorted(servers) == sorted(['wfc_git', SERVICE, 'second'])


def _codex_block(server: str, relay: str, tools, startup: int, call: int) -> list[str]:
    channel = '<root>/channel'
    return [
        '-c', f'mcp_servers.{server}.command="/usr/bin/python3"',
        '-c', f'mcp_servers.{server}.args=["-I","-S","-B","{channel}/{relay}","{channel}"]',
        '-c', f'mcp_servers.{server}.enabled_tools=[' + ','.join(f'"{tool}"' for tool in tools) + ']',
        '-c', f'mcp_servers.{server}.required=true',
        '-c', f'mcp_servers.{server}.startup_timeout_sec={startup}',
        '-c', f'mcp_servers.{server}.tool_timeout_sec={call}',
    ]


@pytest.mark.parametrize('case', ['codex_cli/direct', 'codex_cli/bubblewrap'])
@pytest.mark.parametrize('git_read', [False, True])
def test_a_codex_launch_appends_the_service_block_after_the_unchanged_blocks(
        case, git_read, tmp_path, monkeypatch):
    expected = golden._adapter_golden(case)
    captured = _capture(case, tmp_path, monkeypatch, git_read=git_read,
                        services=(_endpoint(tmp_path),))
    argv = list(expected['argv'])
    at = argv.index('sandbox_workspace_write.network_access=true') + 1
    blocks = _codex_block('wfc_git', 'git-read-relay.py',
                          ('context', 'diff', 'log', 'show_commit', 'read_file', 'list_tree', 'blame',
                           'list_tags'), 20, 20) if git_read else []
    blocks += _codex_block(SERVICE, mcp_bridge.relay_name(SERVICE), TOOLS, 40, 40)
    argv[at:at] = blocks
    assert captured['argv'] == argv
    assert {key: value for key, value in captured.items() if key != 'argv'} == {
        key: value for key, value in expected.items() if key != 'argv'}


def test_the_codex_service_block_is_correct_toml(tmp_path):
    tomllib = pytest.importorskip('tomllib')
    channel = '/state/run root/provider-channel/INV-1'
    adapter = CodexCliAdapter(Path('/results'), model='m', reasoning_effort='high',
                              mcp_services=(BridgeEndpoint.of(channel, ServiceDeclaration(
                                  name=SERVICE, address='http://s.invalid/mcp', tools=TOOLS,
                                  call_seconds=90.0)),))
    assert adapter.git_read_arguments() == ()
    arguments = adapter.mcp_service_arguments()
    assert arguments == adapter.mcp_arguments()
    assert arguments[0::2] == ('-c',) * 6
    parsed = {}
    for item in arguments[1::2]:
        key, _, value = item.partition('=')
        parsed[key] = tomllib.loads(f'value = {value}')['value']
    assert parsed == {
        f'mcp_servers.{SERVICE}.command': '/usr/bin/python3',
        f'mcp_servers.{SERVICE}.args': ['-I', '-S', '-B',
                                        f'{channel}/{mcp_bridge.relay_name(SERVICE)}', channel],
        f'mcp_servers.{SERVICE}.enabled_tools': list(TOOLS),
        f'mcp_servers.{SERVICE}.required': True,
        f'mcp_servers.{SERVICE}.startup_timeout_sec': 100,
        f'mcp_servers.{SERVICE}.tool_timeout_sec': 100,
    }


def test_the_endpoints_are_type_checked_and_named_once(tmp_path):
    endpoint = _endpoint(tmp_path)
    for build in (partial(ClaudeCliAdapter, Path('/r'), model='m', reasoning_effort='high',
                          extra_environment_names=()),
                  partial(CodexCliAdapter, Path('/r'), model='m', reasoning_effort='high')):
        with pytest.raises(ValueError, match='BridgeEndpoint'):
            build(mcp_services=(GitReadEndpoint(str(tmp_path)),))
        with pytest.raises(ValueError, match='BridgeEndpoint'):
            build(mcp_services=[endpoint])
        with pytest.raises(ValueError, match='each service once'):
            build(mcp_services=(endpoint, endpoint))


def test_a_held_endpoint_leaves_the_authentication_probe_unchanged(tmp_path):
    plain = ClaudeCliAdapter(tmp_path, model='m', reasoning_effort='high', extra_environment_names=())
    held = replace(plain, mcp_services=(_endpoint(tmp_path),))
    settings = tmp_path / 'claude-closed-settings.json'
    assert held.authentication_argv(settings) == plain.authentication_argv(settings)


# -- the context lines (GM-R15) --------------------------------------------------


def test_a_delivered_service_adds_one_factual_line_with_its_tools():
    run, workflow = _context_run()
    plain = operator._reconstructed_context(run, workflow, Path('/unused'), (), ())
    active = operator._reconstructed_context(
        run, workflow, Path('/unused'), (), (),
        mcp_services=(McpServiceContext(SERVICE, 'available', TOOLS),))
    plain_lines, active_lines = plain[0].content.split('\n'), active[0].content.split('\n')
    assert active_lines == [*plain_lines[:4],
                            f'mcp_service={SERVICE}|state=available|tools=fixed_text,echo',
                            *plain_lines[4:]]
    assert active[0].reference == plain[0].reference


def test_an_undelivered_service_is_stated_without_a_tool():
    lines = operator.mcp_service_context_lines((McpServiceContext(SERVICE, 'unavailable'),))
    assert lines == [f'mcp_service={SERVICE}|state=unavailable']


def test_the_context_lines_name_no_requirement_and_ask_for_nothing():
    """GM-R15 and CS-MD-4: "required" is a start precondition the Coordinator
    has already checked; repeated to the agent it would read as an
    instruction. Nothing here asks the agent to use or to avoid a service."""
    lines = operator.mcp_service_context_lines(
        (McpServiceContext(SERVICE, 'available', TOOLS), McpServiceContext('second', 'unavailable')))
    text = '\n'.join(lines).lower()
    for word in ('require', 'required', 'must', 'should', 'use the', 'consult', 'prefer', 'optional'):
        assert word not in text, word
    assert len(lines) == 2


def test_without_a_declared_service_the_context_is_byte_identical():
    run, workflow = _context_run()
    plain = operator._reconstructed_context(run, workflow, Path('/unused'), (), ())
    assert operator._reconstructed_context(
        run, workflow, Path('/unused'), (), (), mcp_services=(), prior_mcp_services=()) == plain
    assert 'mcp_service' not in plain[0].content


# -- the availability matrix -------------------------------------------------------


class _Process:
    """Stands in for the bridge process; `_stop` is replaced beside it."""

    returncode = 0

    def poll(self):
        return 0


def _token_file(root: Path) -> Path:
    path = root / 'token'
    path.write_text(TOKEN, encoding='utf-8')
    path.chmod(0o600)
    return path


def build_scope(root: Path, *, outcomes, declared=None, required=(), environ=None, adapter=None):
    """A bridge scope whose process is a stand-in: `_start_sidecar` writes the
    ``upstream`` lines the real probe writes, and an adapter stand-in writes
    the provider's ``provider_tools_listed`` line and each service's
    ``service_stop`` facts, as the real process does."""

    root = root.resolve()
    repository = root / 'repo'
    (repository / '.git').mkdir(parents=True, exist_ok=True)
    run_root = root / 'run-state'
    run_root.mkdir(exist_ok=True)
    channel = root / 'channel'
    channel.mkdir(exist_ok=True)
    services = tuple(declaration(name) for name in (declared if declared is not None else outcomes))
    scope = operator._McpBridgeScope(
        adapter, adapter_kind='claude_cli', phase='implement',
        run=SimpleNamespace(run_id='RUN-gms4b', current_head='a' * 40, baseline_head='a' * 40,
                            repository='repo', hop_used=0),
        association=SimpleNamespace(git_dir=str(repository / '.git'),
                                    common_dir=str(repository / '.git')),
        state_root=root / 'state', repository=repository, run_root=run_root, channel=channel,
        services=services, required=required,
        environ={CREDENTIAL: str(_token_file(root))} if environ is None else environ,
    )

    def start_sidecar(grant, offset):
        for name, outcome in outcomes.items():
            scope._append({'kind': 'upstream', **mcp_bridge.log_identity(grant), 'service': name,
                           'outcome': outcome})
        return _Process()

    scope._start_sidecar = start_sidecar
    scope._stop = lambda process: ('graceful', 0)
    scope.sidecar = replace(scope.sidecar, write_relay=lambda channel: '')
    return scope


def _service_facts(name: str = SERVICE, **changes) -> dict:
    facts = {'service': name, 'calls': 0, 'calls_by_class': {'ok': 0}, 'loss': 'not observed',
             'loss_basis': None, 'later_success_after_loss': None,
             'availability_failure_unrecovered': False, 'probe_outcome': 'available'}
    facts.update(changes)
    return facts


class _Adapter:
    """A provider stand-in that writes what the real process would have
    written while the provider ran, and returns a clean outcome."""

    def __init__(self, scope, *, facts=(), listed=(SERVICE,), returncode: int = 0) -> None:
        self.scope = scope
        self.facts = facts
        self.listed = listed
        self.returncode = returncode
        self.requests: list[str] = []

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        self.requests.append(request.invocation.invocation_id)
        identity = {'run': 'RUN-gms4b', 'hop': 'H001', 'invocation': request.invocation.invocation_id}
        for name in self.listed:
            self.scope._append({'kind': 'provider_tools_listed', **identity, 'service': name, 'tools': 2})
        for facts in self.facts:
            self.scope._append({'kind': 'service_stop', **identity, **facts})
        return AgentExecutionOutcome('{}', self.returncode, False, '', '')


def _request(repository: Path, invocation_id: str = 'INV-1') -> AgentExecutionRequest:
    return AgentExecutionRequest(
        Invocation('RUN-gms4b', 'H001', invocation_id), 'prompt', repository,
        ROUTING_RESULT_ENVELOPE_CONTRACT, 5.0, permitted_routes=('done',),
    )


@pytest.mark.parametrize('required', [False, True])
def test_available_is_delivered_for_an_optional_and_for_a_required_service(tmp_path, required):
    """The matrix's first row: "the same" means exactly the same."""
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE},
                        required=(SERVICE,) if required else ())
    dispatch = scope.probe(invocation_id='INV-1', hop_id='H001')
    assert [service.name for service in dispatch.delivered] == [SERVICE]
    assert dispatch.unavailable == ()
    assert dispatch.context() == (McpServiceContext(SERVICE, 'available', TOOLS),)
    [probe] = [line for line in _lines(scope) if line['kind'] == 'probe']
    assert probe['delivered'] == [SERVICE] and probe['refused'] is False


def test_unavailable_and_optional_runs_the_hop_without_the_service(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.UNAVAILABLE})
    dispatch = scope.probe(invocation_id='INV-1', hop_id='H001')
    assert dispatch.delivered == () and dispatch.unavailable == (SERVICE,)
    assert dispatch.context() == (McpServiceContext(SERVICE, 'unavailable'),)
    [probe] = [line for line in _lines(scope) if line['kind'] == 'probe']
    assert (probe['without'], probe['refused']) == ([SERVICE], False)


@pytest.mark.parametrize(('outcome', 'required', 'code'), [
    (StartOutcome.UNAVAILABLE, True, mcp_bridge.SERVICE_UNAVAILABLE),
    (StartOutcome.UNAUTHORIZED, False, mcp_bridge.SERVICE_UNAUTHORIZED),
    (StartOutcome.UNAUTHORIZED, True, mcp_bridge.SERVICE_UNAUTHORIZED),
    (StartOutcome.INCOMPATIBLE, False, mcp_bridge.SERVICE_INCOMPATIBLE),
    (StartOutcome.INCOMPATIBLE, True, mcp_bridge.SERVICE_INCOMPATIBLE),
])
def test_the_not_started_refusals_of_the_matrix(tmp_path, outcome, required, code):
    scope = build_scope(tmp_path, outcomes={SERVICE: outcome},
                        required=(SERVICE,) if required else ())
    with pytest.raises(McpBridgeSetupError) as refusal:
        scope.probe(invocation_id='INV-1', hop_id='H001')
    assert code in str(refusal.value)
    assert 'not started' in str(refusal.value)
    lines = _lines(scope)
    assert [line['kind'] for line in lines] == ['start', 'upstream', 'probe', 'stop']
    assert lines[2]['refused'] is True
    assert lines[3]['verification'] == 'not_started'


def test_an_unrecorded_probe_outcome_refuses_rather_than_guessing(tmp_path):
    """Fail closed: no Hop runs on an unknown state."""
    scope = build_scope(tmp_path, outcomes={}, declared=(SERVICE,))
    with pytest.raises(McpBridgeSetupError, match='no probe outcome'):
        scope.probe(invocation_id='INV-1', hop_id='H001')


def test_one_unavailable_optional_service_beside_a_delivered_one(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE,
                                            'second': StartOutcome.UNAVAILABLE})
    dispatch = scope.probe(invocation_id='INV-1', hop_id='H001')
    assert [service.name for service in dispatch.delivered] == [SERVICE]
    assert dispatch.unavailable == ('second',)
    assert [item.state for item in dispatch.context()] == ['available', 'unavailable']


def test_a_refused_dispatch_names_every_refused_service(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.INCOMPATIBLE,
                                            'second': StartOutcome.UNAUTHORIZED})
    with pytest.raises(McpBridgeSetupError) as refusal:
        scope.probe(invocation_id='INV-1', hop_id='H001')
    assert SERVICE in str(refusal.value) and 'second' in str(refusal.value)


def test_a_probe_happens_once_per_invocation(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE})
    scope.probe(invocation_id='INV-1', hop_id='H001')
    with pytest.raises(McpBridgeSetupError, match='probed already'):
        scope.probe(invocation_id='INV-1', hop_id='H001')


def test_a_scope_without_a_declared_service_is_a_programming_error(tmp_path):
    with pytest.raises(McpBridgeSetupError):
        build_scope(tmp_path, outcomes={}, declared=())


# -- what follows a successful start: records, diagnostics, never a stop ----------


def _lines(scope, kind: str | None = None) -> list[dict]:
    path = Path(scope.log_path)
    records = [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]
    return [record for record in records if kind is None or record['kind'] == kind]


def _run_hop(tmp_path, *, required=(), facts=(), listed=(SERVICE,), returncode: int = 0,
             outcomes=None):
    scope = build_scope(tmp_path, outcomes=outcomes or {SERVICE: StartOutcome.AVAILABLE},
                        required=required)
    scope.probe(invocation_id='INV-1', hop_id='H001')
    adapter = _Adapter(scope, facts=facts, listed=listed, returncode=returncode)
    scope.around(adapter)
    outcome = scope.execute(_request(tmp_path.resolve() / 'repo'))
    return scope, outcome


def test_a_required_service_delivered_and_never_called_is_a_normal_outcome(tmp_path):
    """The slice's third acceptance point (GM-R15; broad review H006, N5): no
    rule derives anything from the call count, and no diagnostic is named."""
    scope, outcome = _run_hop(tmp_path, required=(SERVICE,), facts=(_service_facts(),))
    named = [line for line in outcome.diagnostics
             if line.startswith((mcp_bridge.SERVICE_CALLS_FAILED, mcp_bridge.SERVICE_LOST))]
    assert named == []
    assert any('0 call(s)' in line for line in outcome.diagnostics)
    [stop] = _lines(scope, 'stop')
    assert stop['verification'] == 'confirmed'
    assert stop['diagnostics'] == []
    assert stop['services'] == [{'service': SERVICE, 'requirement': 'required',
                                 'probe_outcome': 'available', 'calls': 0, 'calls_by_class': {},
                                 'loss': 'not observed', 'loss_basis': None,
                                 'later_success_after_loss': None}]


def test_calls_that_failed_without_a_loss_are_counted_and_carry_no_diagnostic(tmp_path):
    """GM-Q-1 R3: a failed call of a non-availability class says nothing about
    availability."""
    facts = _service_facts(calls=2, calls_by_class={'ok': 1, 'service_error': 1})
    scope, outcome = _run_hop(tmp_path, required=(SERVICE,), facts=(facts,))
    assert not [line for line in outcome.diagnostics
                if line.startswith((mcp_bridge.SERVICE_CALLS_FAILED, mcp_bridge.SERVICE_LOST))]
    assert any('service_error=1' in line for line in outcome.diagnostics)
    [stop] = _lines(scope, 'stop')
    assert stop['services'][0]['calls_by_class'] == {'ok': 1, 'service_error': 1}


@pytest.mark.parametrize('required', [False, True])
def test_a_loss_is_recorded_with_its_basis_and_diagnosed_for_either_requirement(tmp_path, required):
    facts = _service_facts(
        calls=3, calls_by_class={'ok': 1, 'service_unavailable': 2}, loss='observed',
        loss_basis={'sequence': 3, 'code': 'service_unavailable', 'session_dropped': False},
        later_success_after_loss=False, availability_failure_unrecovered=True)
    scope, outcome = _run_hop(tmp_path, required=(SERVICE,) if required else (), facts=(facts,))
    named = [line.split(':', 1)[0] for line in outcome.diagnostics
             if line.startswith((mcp_bridge.SERVICE_CALLS_FAILED, mcp_bridge.SERVICE_LOST))]
    assert named == ([mcp_bridge.SERVICE_CALLS_FAILED, mcp_bridge.SERVICE_LOST] if required
                     else [mcp_bridge.SERVICE_LOST])
    [stop] = _lines(scope, 'stop')
    assert stop['diagnostics'] == named
    assert stop['services'][0]['loss_basis'] == facts['loss_basis']
    # Never a stop: the outcome is the provider's own, unchanged but for the
    # diagnostics, and no exception was raised.
    assert outcome.returncode == 0


def test_a_loss_with_a_later_success_is_recorded_without_the_calls_failed_diagnostic(tmp_path):
    facts = _service_facts(
        calls=3, calls_by_class={'ok': 1, 'service_unavailable': 1}, loss='observed',
        loss_basis={'sequence': 2, 'code': 'service_unavailable', 'session_dropped': True},
        later_success_after_loss=True)
    _, outcome = _run_hop(tmp_path, required=(SERVICE,), facts=(facts,))
    named = [line.split(':', 1)[0] for line in outcome.diagnostics
             if line.startswith((mcp_bridge.SERVICE_CALLS_FAILED, mcp_bridge.SERVICE_LOST))]
    assert named == [mcp_bridge.SERVICE_LOST]
    assert any('a later call succeeded: true' in line for line in outcome.diagnostics)


def test_calls_failed_after_a_recovered_drop_are_diagnosed_apart_from_the_loss(tmp_path):
    """The three situations stay apart (GM-Q-1 R3): the loss basis is an early
    session drop that recovered, so a later success stands against *that*
    basis, and availability failures that followed the last success still carry
    the calls-failed diagnostic for a required service."""
    facts = _service_facts(
        calls=4, calls_by_class={'ok': 1, 'service_unavailable': 1, 'service_timeout': 2},
        loss='observed',
        loss_basis={'sequence': 1, 'code': 'service_unavailable', 'session_dropped': True},
        later_success_after_loss=True, availability_failure_unrecovered=True)
    scope, outcome = _run_hop(tmp_path, required=(SERVICE,), facts=(facts,))
    named = [line.split(':', 1)[0] for line in outcome.diagnostics
             if line.startswith((mcp_bridge.SERVICE_CALLS_FAILED, mcp_bridge.SERVICE_LOST))]
    assert named == [mcp_bridge.SERVICE_CALLS_FAILED, mcp_bridge.SERVICE_LOST]
    [stop] = _lines(scope, 'stop')
    assert stop['diagnostics'] == named
    assert outcome.returncode == 0


def test_a_delivered_service_whose_tools_the_provider_never_listed_ends_the_hop(tmp_path):
    """The start verification of the two existing sidecars, for a delivered
    service: its tools were promised to the model, and a clean exit without a
    single tool list means the Hop ran without the declared capability."""
    with pytest.raises(ExecutionResultValidationError) as refusal:
        _run_hop(tmp_path, facts=(_service_facts(),), listed=())
    assert operator.MCP_BRIDGE_NOT_INITIALIZED in str(refusal.value)
    assert SERVICE in str(refusal.value)


def test_a_hop_without_a_delivered_service_is_verified_as_such(tmp_path):
    """Nothing was registered, so there is nothing the provider could have
    listed: the Hop ran without the optional service, which the records
    show."""
    scope, outcome = _run_hop(tmp_path, outcomes={SERVICE: StartOutcome.UNAVAILABLE},
                              facts=(_service_facts(probe_outcome='unavailable'),), listed=())
    [stop] = _lines(scope, 'stop')
    assert stop['verification'] == 'no_service_delivered'


def test_an_adapter_that_raised_stops_and_records_the_bridge_first(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE})
    scope.probe(invocation_id='INV-1', hop_id='H001')

    class _Raising:
        def execute(self, request):
            raise RuntimeError('the provider failed')

    scope.around(_Raising())
    with pytest.raises(RuntimeError, match='the provider failed'):
        scope.execute(_request(tmp_path.resolve() / 'repo'))
    [stop] = _lines(scope, 'stop')
    assert stop['verification'] == 'adapter_raised'


def test_a_probed_bridge_whose_provider_was_never_called_is_stopped_and_recorded(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE})
    scope.probe(invocation_id='INV-1', hop_id='H001')
    scope.abandon()
    [stop] = _lines(scope, 'stop')
    assert stop['verification'] == 'provider_not_called'
    scope.abandon()  # idempotent
    assert len(_lines(scope, 'stop')) == 1


def test_the_dispatched_invocation_must_be_the_probed_one(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE})
    scope.probe(invocation_id='INV-1', hop_id='H001')
    scope.around(_Adapter(scope))
    with pytest.raises(McpBridgeSetupError, match='not the dispatched one'):
        scope.execute(_request(tmp_path.resolve() / 'repo', invocation_id='INV-2'))


def test_execute_without_a_probe_is_refused(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE})
    scope.around(_Adapter(scope))
    with pytest.raises(McpBridgeSetupError, match='did not probe'):
        scope.execute(_request(tmp_path.resolve() / 'repo'))


# -- the start line of the call log, and the credential (MS-1, MS-2) --------------


def test_the_start_line_records_the_requirement_and_the_reference_only(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE}, required=(SERVICE,))
    scope.probe(invocation_id='INV-1', hop_id='H001')
    [start] = _lines(scope, 'start')
    assert start['phase'] == 'implement' and start['adapter'] == 'claude_cli'
    [entry] = start['services']
    assert entry == {
        'service': SERVICE, 'endpoint_host': 'service.homelab.invalid', 'endpoint_port': 8080,
        'transport': 'http', 'tools': list(TOOLS), 'call_timeout_seconds': 30.0,
        'log_arguments': False, 'pinned_digest': None, 'credential_reference': CREDENTIAL,
        'requirement': 'required',
    }


def test_no_token_and_no_path_reach_any_record_or_diagnostic(tmp_path):
    scope, outcome = _run_hop(tmp_path, required=(SERVICE,), facts=(_service_facts(),))
    text = Path(scope.log_path).read_text(encoding='utf-8')
    token_file = str((tmp_path / 'token').resolve())
    for secret in (TOKEN, token_file):
        assert secret not in text
        assert not any(secret in line for line in outcome.diagnostics)


def test_a_missing_credential_reference_refuses_the_dispatch_by_name(tmp_path):
    scope = build_scope(tmp_path, outcomes={SERVICE: StartOutcome.AVAILABLE}, environ={})
    with pytest.raises(McpBridgeSetupError, match=MCP_CREDENTIAL_REFERENCE_ABSENT):
        scope.probe(invocation_id='INV-1', hop_id='H001')
    assert not Path(scope.log_path).exists()


@pytest.mark.parametrize(('prepare', 'reason'), [
    (lambda path: path.chmod(0o644), 'group or others'),
    (lambda path: path.chmod(0o200), 'cannot read'),
])
def test_a_credential_file_the_metadata_refuses_is_named_without_its_path(tmp_path, prepare, reason):
    path = _token_file(tmp_path.resolve())
    prepare(path)
    with pytest.raises(McpBridgeSetupError) as refusal:
        operator.admit_mcp_credential_file(CREDENTIAL, {CREDENTIAL: str(path)}, protected={})
    assert MCP_CREDENTIAL_FILE_REFUSED in str(refusal.value)
    assert reason in str(refusal.value)
    assert str(path) not in str(refusal.value)
    path.chmod(0o600)


def test_a_credential_file_inside_a_protected_location_is_refused(tmp_path):
    path = _token_file(tmp_path.resolve())
    with pytest.raises(McpBridgeSetupError, match='inside the repository'):
        operator.admit_mcp_credential_file(
            CREDENTIAL, {CREDENTIAL: str(path)}, protected={'repository': tmp_path.resolve()})


def test_a_credential_file_that_is_not_one_token_is_refused_without_its_content(tmp_path):
    path = tmp_path.resolve() / 'token'
    path.write_text('one two\n', encoding='utf-8')
    path.chmod(0o600)
    with pytest.raises(McpBridgeSetupError) as refusal:
        operator.read_mcp_credential_token(CREDENTIAL, path)
    assert 'printable token' in str(refusal.value)
    assert 'one two' not in str(refusal.value)


def test_the_token_is_read_once_into_memory(tmp_path):
    path = _token_file(tmp_path.resolve())
    assert operator.read_mcp_credential_token(CREDENTIAL, path) == TOKEN


# -- the facts a later reviewing Hop receives (GM-Q-2) ------------------------------


def test_the_facts_of_an_earlier_hop_are_projected_as_facts(tmp_path):
    run_root = tmp_path / 'run-state'
    run_root.mkdir()
    records = [
        {'kind': 'start', 'run': 'R', 'hop': 'H001', 'invocation': 'I1',
         'services': [{'service': SERVICE, 'requirement': 'required'}]},
        {'kind': 'service_stop', 'run': 'R', 'hop': 'H001', 'invocation': 'I1', **_service_facts(
            calls=2, calls_by_class={'ok': 1, 'service_timeout': 1}, loss='observed',
            loss_basis={'sequence': 2, 'code': 'service_timeout', 'session_dropped': False},
            later_success_after_loss=False, availability_failure_unrecovered=True)},
    ]
    (run_root / operator.MCP_BRIDGE_LOG).write_text(
        ''.join(json.dumps(record) + '\n' for record in records), encoding='utf-8')
    lines = operator.prior_mcp_service_lines(run_root, current_hop='H002')
    assert lines == [
        f'prior_mcp_service={SERVICE}|hop=H001|calls=2|ok=1,service_timeout=1|loss=observed'
        '|diagnostics=service_calls_failed,service_lost']
    # Facts, no request and no judgement.
    for word in ('require', 'must', 'should', 'consult'):
        assert word not in lines[0]
    # The Hop's own facts are not projected into itself.
    assert operator.prior_mcp_service_lines(run_root, current_hop='H001') == []


def test_without_a_call_log_nothing_is_projected(tmp_path):
    assert operator.prior_mcp_service_lines(tmp_path / 'absent', current_hop='H002') == []


# -- the plan display, the archive and the pins -------------------------------------


def test_the_call_log_is_archived_and_the_per_service_channel_files_are_not(tmp_path):
    """One fixed file name whatever the number of services, so the archive's
    list needs the one entry; the per-service sockets, relays and the MCP
    configuration in the provider channel are never archived."""
    assert operator.MCP_BRIDGE_LOG in CHECKOUT_ALLOW
    assert operator.MCP_BRIDGE_LOG == 'mcp-bridge.jsonl'
    checkout_dir = tmp_path / 'run' / 'checkouts' / 'checkout-1'
    invocation_dir = checkout_dir / 'provider-channel' / 'INV-1'
    invocation_dir.mkdir(parents=True)
    (checkout_dir / 'run.json').write_text('{}')
    record = {'kind': 'call', 'run': 'RUN-1', 'hop': 'H001', 'invocation': 'INV-1',
              'service': SERVICE, 'sequence': 1, 'tool': 'fixed_text',
              'arguments_sha256': 'a' * 64, 'outcome': 'ok', 'code': None, 'service_code': None,
              'answered_bytes': 10, 'answer_sha256': 'f' * 64, 'duration_ms': 3,
              'correlation_id': 'b' * 32, 'request_id': None}
    (checkout_dir / operator.MCP_BRIDGE_LOG).write_text(json.dumps(record) + '\n')
    for name in (mcp_bridge.relay_name(SERVICE), mcp_bridge.socket_name(SERVICE),
                 mcp_bridge.relay_name('second'), WFC_MCP_CONFIG):
        (invocation_dir / name).write_text('x')
    (invocation_dir / 'claude-closed-settings.json').write_text('{}')
    run_dir = tmp_path / 'run'
    planned = {path.relative_to(run_dir).as_posix() for path in _plan_run_files(run_dir)}
    assert planned == {
        'checkouts/checkout-1/run.json',
        f'checkouts/checkout-1/{operator.MCP_BRIDGE_LOG}',
        'checkouts/checkout-1/provider-channel/INV-1/claude-closed-settings.json'}
    copied: list[dict] = []
    collect_run_files(run_dir, tmp_path / 'attempt', copied)
    paths = {entry['path'] for entry in copied}
    assert f'run/checkouts/checkout-1/{operator.MCP_BRIDGE_LOG}' in paths
    assert not any(name in path for path in paths
                   for name in (mcp_bridge.socket_name(SERVICE), mcp_bridge.relay_name(SERVICE),
                                WFC_MCP_CONFIG))


def test_the_provider_timeout_lies_above_the_declarations_hard_maximum():
    """The declaration's maximum (GM-S4a) and the provider's own timeout stay
    consistent: the provider's is always above the bridge's per-call time."""
    assert LIMITS.call_seconds_maximum == MCP_CALL_TIMEOUT_MAXIMUM_SECONDS
    for seconds in (1.0, 30.0, MCP_CALL_TIMEOUT_MAXIMUM_SECONDS):
        assert mcp_bridge.provider_timeout_seconds(seconds) > seconds


def test_the_capabilitys_one_host_prerequisite_is_the_relay_interpreter():
    assert len(operator.MCP_BRIDGE_PREREQUISITES) == 1
    assert 'python3' in operator.MCP_BRIDGE_PREREQUISITES[0]


def test_an_empty_dispatch_states_nothing():
    assert McpServiceDispatch().context() == ()
    assert operator.mcp_service_context_lines(()) == []
