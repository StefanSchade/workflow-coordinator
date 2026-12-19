"""What the reference server itself has to be, beyond the conformance cases.

The cases of ``test_conformance_cases.py`` check the *contract*; this file
checks the *instrument* -- the properties slice GM-S2 is accepted on
(``implementation-slices.adoc#gm-s2``) and the behaviours the later slices
need from it and would otherwise discover live:

* it binds the loopback interface only and opens no outbound connection;
* it adds no dependency: the standard library and nothing else;
* every failure mode is selected by a request argument or by the fixture,
  never by timing chance;
* the deterministic cases GM-S3 and GM-S4 will classify against -- a lost
  session, calls failing while the server stays connected, a surface that
  changed, a version mismatch, both HTTP answer forms, the session header,
  an answer above the client's bound;
* its own audit record, which the live qualification's correlation scenario
  GL-13 reads.

Unlike the conformance cases, this file is WFC's own and may name WFC's
records.
"""

from __future__ import annotations

import ast
import socket
import threading
import time
from pathlib import Path

import pytest

from mcp_client import JSON_ONLY, McpClient, parse_message
from reference_contract import (
    CONTRACT,
    CORRELATION_MEMBER,
    MAX_ANSWER_CHARACTERS,
    MAX_REQUEST_BYTES,
    MAX_TOOL_NAME_CHARACTERS,
    MAX_TOOLS,
    PROTOCOL_VERSIONS,
    REQUEST_IDENTIFIER_MEMBER,
    utf16_units,
)
from reference_server import ReferenceServerHandle, start_reference_server
from reference_tools import SURFACES, surface

pytestmark = pytest.mark.ftr('FTR-WFC-MCP-REFERENCE-SERVER-AND-LIVE-QUALIFICATION')

DIRECTORY = Path(__file__).resolve().parent
#: Everything this directory may import. The server, the harness client and
#: the cases add no runtime and no development dependency; ``pytest`` is the
#: repository's existing test runner and appears in no module a service
#: would have to run outside pytest.
PERMITTED_IMPORTS = frozenset(
    {
        'argparse',
        'ast',
        'base64',
        'collections',
        'collections.abc',
        'dataclasses',
        'http',
        'http.client',
        'http.server',
        'json',
        'pathlib',
        'pytest',
        're',
        'socket',
        'sys',
        'threading',
        'time',
        'typing',
        'urllib',
        'urllib.parse',
        '__future__',
        # The modules of this directory itself.
        'conformance_target',
        'mcp_client',
        'reference_contract',
        'reference_server',
        'reference_tools',
        'test_conformance_cases',
    }
)


def client_for(handle: ReferenceServerHandle, token: str | None = None) -> McpClient:
    return McpClient(url=handle.url, token=token or handle.read_token)


def opened(handle: ReferenceServerHandle, token: str | None = None) -> McpClient:
    client = client_for(handle, token)
    exchange = client.open_session(PROTOCOL_VERSIONS[0])
    assert exchange.status == 200, exchange.body
    return client


# --------------------------------------------------------------------------
# The acceptance properties of the slice
# --------------------------------------------------------------------------


def test_the_server_binds_the_loopback_interface_only(
    reference_server: ReferenceServerHandle,
) -> None:
    assert reference_server.host == '127.0.0.1'
    assert reference_server.port != 0
    assert reference_server.server.socket.getsockname()[0] == '127.0.0.1'
    with pytest.raises(ValueError, match='loopback'):
        start_reference_server(host='0.0.0.0')


def test_the_server_opens_no_outbound_connection(
    reference_server: ReferenceServerHandle,
) -> None:
    """By construction: the module has no client of any kind in it.

    The guard reads the source rather than the behaviour, because an
    outbound connection that is never made by a test would not show up
    otherwise. ``socket`` is not imported by the server module at all; the
    only socket it owns is the one its listener accepts on.
    """
    source = (DIRECTORY / 'reference_server.py').read_text(encoding='utf-8')
    for forbidden in (
        'create_connection',
        'HTTPConnection',
        'urlopen',
        'socket.socket',
        '.connect(',
        'subprocess',
    ):
        assert forbidden not in source, f'the reference server must not {forbidden}'
    assert 'import socket' not in source
    # And the harness client only ever talks to a loopback address.
    client = DIRECTORY / 'mcp_client.py'
    assert 'HTTPSConnection' not in client.read_text(encoding='utf-8')


def test_the_directory_adds_no_dependency() -> None:
    """Standard library only: no import outside the permitted set."""
    for path in sorted(DIRECTORY.glob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or '']
            else:
                continue
            for name in names:
                root = name.split('.')[0]
                assert name in PERMITTED_IMPORTS or root in PERMITTED_IMPORTS, (
                    f'{path.name} imports {name}, which would be a new dependency'
                )
                assert root != 'workflow_coordinator', (
                    f'{path.name} imports the product; this directory is test support only'
                )


def test_the_default_surface_is_within_its_own_bounds() -> None:
    """SC-23 with the values this slice fixes for CQ-6."""
    tools = surface('default', ('read',))
    assert len(tools) <= MAX_TOOLS
    for tool in tools:
        assert utf16_units(tool.name) <= MAX_TOOL_NAME_CHARACTERS
    # The oversized variant exists precisely to break the bound, so that the
    # client's own enforcement can be tested in GM-S3.
    assert len(SURFACES['oversized']) > MAX_TOOLS


def test_no_listening_socket_and_no_thread_is_left_behind() -> None:
    before = threading.active_count()
    handle = start_reference_server()
    address = (handle.host, handle.port)
    opened(handle).ping()
    handle.stop()
    assert not handle.thread.is_alive()
    # The connection threads are daemons that end with their answer; the wait
    # is bounded and asserts, it does not hope.
    deadline = time.monotonic() + 5.0
    while threading.active_count() > before and time.monotonic() < deadline:
        time.sleep(0.01)
    assert threading.active_count() <= before
    with socket.socket() as probe:
        probe.settimeout(2.0)
        with pytest.raises((ConnectionRefusedError, OSError)):
            probe.connect(address)


# --------------------------------------------------------------------------
# The shape GM-S0 part B observed of a real server
# --------------------------------------------------------------------------


@pytest.mark.parametrize('form', ['json', 'event_stream'])
def test_both_answer_forms_carry_exactly_one_message(
    reference_server: ReferenceServerHandle, form: str
) -> None:
    """Part B: a kit-built server answers an event stream by default; the
    client must read both forms (``rec-response-form``)."""
    reference_server.configure(response_form=form)
    client = opened(reference_server)
    exchange = client.tools_call('fixed_text')
    assert exchange.status == 200
    expected = 'application/json' if form == 'json' else 'text/event-stream'
    assert exchange.content_type.startswith(expected)
    assert exchange.text()
    assert parse_message(exchange.content_type, exchange.body) == exchange.message


def test_negotiation_follows_the_clients_accept_header(
    reference_server: ReferenceServerHandle,
) -> None:
    client = opened(reference_server)
    stream = client.tools_call('fixed_text')
    assert stream.content_type.startswith('text/event-stream')
    plain = client.tools_call('fixed_text', accept=JSON_ONLY)
    assert plain.content_type.startswith('application/json')
    assert plain.text() == stream.text()


def test_a_request_without_the_session_header_is_answered_as_a_lost_session(
    reference_server: ReferenceServerHandle,
) -> None:
    client = opened(reference_server)
    exchange = client.tools_list(session_id=None)
    assert exchange.status == 400
    assert exchange.error['message'] == 'Bad Request: Missing session ID'
    unknown = client.tools_list(session_id='reference-session-9999')
    assert unknown.status == 404
    assert 'Session not found' in unknown.error['message']


def test_the_notification_is_answered_but_never_required(
    reference_server: ReferenceServerHandle,
) -> None:
    """Part B, SC-3: a kit-built server does not require it; neither does this
    one, and it answers 202 with an empty body."""
    client = client_for(reference_server)
    client.initialize(PROTOCOL_VERSIONS[0])
    listed = client.tools_list()
    assert listed.status == 200 and listed.result['tools']
    notification = client.initialized()
    assert notification.status == 202
    assert notification.body == ''


def test_the_protocol_header_can_be_required(
    reference_server: ReferenceServerHandle,
) -> None:
    reference_server.configure(require_protocol_header=True)
    client = opened(reference_server)
    assert client.tools_list().status == 200
    without = client.tools_list(protocol_header=False)
    assert without.status == 200
    assert 'Missing protocol version' in without.error['message']


def test_no_server_initiated_stream_can_be_opened(
    reference_server: ReferenceServerHandle,
) -> None:
    """SC-1, SC-3: nothing the client needs arrives unasked."""
    client = opened(reference_server)
    assert client.get().status == 405


# --------------------------------------------------------------------------
# The deterministic failure modes
# --------------------------------------------------------------------------


def test_a_session_is_dropped_after_the_requested_number_of_calls(
    reference_server: ReferenceServerHandle,
) -> None:
    """Loss during a Hop, selected by a request argument (GM-Q-1's R3 cases)."""
    client = opened(reference_server)
    asked = client.tools_call('drop_session', {'after_calls': 1})
    assert asked.status == 200 and not asked.is_tool_error
    still_there = client.tools_call('fixed_text')
    assert still_there.status == 200 and not still_there.is_tool_error
    lost = client.tools_call('fixed_text')
    assert lost.status == 404
    assert 'Session not found' in lost.error['message']
    # SC-5: a new session answers again; nothing is replayed.
    fresh = opened(reference_server)
    assert fresh.tools_call('fixed_text').status == 200


def test_connections_are_refused_after_a_drop_when_asked(
    reference_server: ReferenceServerHandle,
) -> None:
    client = opened(reference_server)
    client.tools_call('drop_session', {'after_calls': 0, 'refuse_connections': True})
    assert client.tools_call('fixed_text').status == 404
    with pytest.raises(OSError):
        opened(reference_server)


def test_every_call_fails_while_the_server_stays_connected(
    reference_server: ReferenceServerHandle,
) -> None:
    """Calls failed without loss (GL-12): a failure class on every call."""
    client = opened(reference_server)
    client.tools_call('always_fail', {'reason_code': 'rate_limited'})
    for _ in range(3):
        exchange = client.tools_call('fixed_text')
        assert exchange.status == 200
        assert exchange.is_tool_error
        assert exchange.text().startswith('rate_limited:')
    assert client.ping().status == 200, 'the session is not lost'
    cleared = client.tools_call('always_fail', {'clear': True})
    assert cleared.status == 200 and not cleared.is_tool_error
    assert not client.tools_call('fixed_text').is_tool_error


def test_a_server_error_status_can_be_answered_on_every_call(
    reference_server: ReferenceServerHandle,
) -> None:
    """SC-26: a service failing as a whole answers with a transport status."""
    client = opened(reference_server)
    client.tools_call('always_fail', {'http_status': 503})
    exchange = client.tools_call('fixed_text')
    assert exchange.status == 503
    assert reference_server.read_token not in exchange.body


def test_the_surface_changes_only_in_the_next_session(
    reference_server: ReferenceServerHandle,
) -> None:
    """SC-10: a changed surface takes effect at the client's next session."""
    client = opened(reference_server)
    before = {tool['name'] for tool in client.tools_list().result['tools']}
    client.tools_call('change_surface', {'variant': 'narrowed'})
    assert {tool['name'] for tool in client.tools_list().result['tools']} == before
    later = opened(reference_server)
    assert {tool['name'] for tool in later.tools_list().result['tools']} == {
        'fixed_text',
        'echo',
    }


def test_the_reported_versions_can_be_made_to_mismatch(
    reference_server: ReferenceServerHandle,
) -> None:
    """SC-33 to SC-36: three independent versions, each selectable."""
    reference_server.configure(contract_version='2.0', server_version='9.9.9')
    client = client_for(reference_server)
    initialize = client.initialize(PROTOCOL_VERSIONS[0])
    server_info = initialize.result['serverInfo']
    assert server_info['version'] == '9.9.9'
    assert server_info['_meta']['contract'] == f'{CONTRACT}/2.0'
    assert server_info['_meta'][f'{CONTRACT}/contract'] == f'{CONTRACT}/2.0'
    client.initialized()
    reported = client.tools_call('versions').result['structuredContent']
    assert reported['contract'] == f'{CONTRACT}/2.0'
    assert reported['protocol_version'] == PROTOCOL_VERSIONS[0]


def test_a_failure_class_is_never_selected_by_chance(
    reference_server: ReferenceServerHandle,
) -> None:
    """The same call, repeated, answers the same way until something asks."""
    client = opened(reference_server)
    answers = {client.tools_call('fixed_text').text() for _ in range(5)}
    assert len(answers) == 1
    failures = {
        client.tools_call('fail', {'reason_code': 'policy_refused'}).text() for _ in range(5)
    }
    assert len(failures) == 1


# --------------------------------------------------------------------------
# Answers, bounds and the counting unit
# --------------------------------------------------------------------------


def test_an_answer_above_the_bound_is_produced_only_on_request(
    reference_server: ReferenceServerHandle,
) -> None:
    client = opened(reference_server)
    within = client.tools_call('sized_answer', {'characters': 100})
    assert utf16_units(within.text()) == 100
    oversized = client.tools_call('sized_answer', {'characters': MAX_ANSWER_CHARACTERS + 1})
    assert utf16_units(oversized.text()) == MAX_ANSWER_CHARACTERS + 1


def test_the_character_bound_counts_utf16_code_units(
    reference_server: ReferenceServerHandle,
) -> None:
    """R-3 of the GM-S0 review: the unit the contract leaves unnamed."""
    client = opened(reference_server)
    exchange = client.tools_call('sized_answer', {'characters': 10, 'astral': True})
    text = exchange.text()
    assert utf16_units(text) == 10
    assert len(text) == 5, 'five non-BMP code points are ten UTF-16 code units'
    odd = client.tools_call('sized_answer', {'characters': 11, 'astral': True})
    assert odd.is_tool_error
    assert odd.text().startswith('invalid_arguments:')


def test_an_oversized_request_body_is_refused_before_it_is_parsed(
    reference_server: ReferenceServerHandle,
) -> None:
    client = opened(reference_server)
    exchange = client.tools_call('echo', {'text': 'a' * (MAX_REQUEST_BYTES + 10)})
    assert exchange.status == 413


# --------------------------------------------------------------------------
# The server's own record, for the correlation scenario GL-13
# --------------------------------------------------------------------------


def test_the_server_records_the_correlation_identifier_it_received(
    reference_server: ReferenceServerHandle,
) -> None:
    """The service side of SC-31, which GM-S0 part B could not observe: the
    identifier is not merely accepted, it is read and recorded."""
    client = opened(reference_server)
    identifier = 'gl-13.correlation_0001'
    exchange = client.tools_call(
        'correlation_probe', meta={CORRELATION_MEMBER: identifier}
    )
    assert exchange.result['structuredContent']['correlation_id'] == identifier
    request_identifier = exchange.result['_meta'][REQUEST_IDENTIFIER_MEMBER]
    recorded = [entry for entry in reference_server.recorded_calls() if entry['event'] == 'call']
    assert [entry['correlation_id'] for entry in recorded] == [identifier]
    assert recorded[0]['request_id'] == request_identifier
    assert recorded[0]['tool'] == 'correlation_probe'
    # SC-27's discipline on the other side: no answer content, no token.
    for entry in reference_server.recorded_calls():
        assert reference_server.read_token not in repr(entry)
        assert 'content' not in entry


def test_an_identifier_outside_the_bound_is_recorded_as_invalid_not_refused(
    reference_server: ReferenceServerHandle,
) -> None:
    client = opened(reference_server)
    exchange = client.tools_call(
        'correlation_probe', meta={CORRELATION_MEMBER: 'spaces are not allowed'}
    )
    assert exchange.status == 200 and not exchange.is_tool_error
    assert exchange.result['structuredContent']['correlation_valid'] is False


# --------------------------------------------------------------------------
# Credentials
# --------------------------------------------------------------------------


def test_the_control_endpoint_needs_its_own_credential(
    reference_server: ReferenceServerHandle,
) -> None:
    """The fixture seam is not reachable with an agent-facing credential."""
    client = client_for(reference_server)
    refused = client.get(path='/control')
    assert refused.status == 403
    allowed = McpClient(url=reference_server.url, token=reference_server.control_token)
    answer = allowed.get(path='/control')
    assert answer.status == 200
    assert answer.message is not None
    assert answer.message['state']['response_form'] == 'negotiate'


def test_the_planted_value_is_reachable_only_through_the_tool(
    reference_server: ReferenceServerHandle,
) -> None:
    """The planted-value pattern of the Beta 4 sidecar qualification, which
    GM-L reuses: the value is in the answer and nowhere else."""
    reference_server.configure(planted_value='planted-for-the-test-0042')
    client = opened(reference_server)
    assert 'planted-for-the-test-0042' in client.tools_call('fixed_text').text()
    assert 'planted-for-the-test-0042' not in client.tools_list().body


def test_the_scoped_credential_sees_and_may_call_the_scoped_tool(
    reference_server: ReferenceServerHandle,
) -> None:
    """SC-9 and SC-16: one token per scope, enforced by the service."""
    scoped = opened(reference_server, token=reference_server.scoped_token)
    names = {tool['name'] for tool in scoped.tools_list().result['tools']}
    assert 'restricted_text' in names
    answer = scoped.tools_call('restricted_text')
    assert answer.status == 200 and not answer.is_tool_error

    read_only = opened(reference_server)
    assert 'restricted_text' not in {
        tool['name'] for tool in read_only.tools_list().result['tools']
    }
    assert read_only.tools_call('restricted_text').status == 403


def test_nothing_in_the_product_names_or_starts_this_server() -> None:
    """Never shipped and never started by WFC: it lives under ``tests/``,
    the distribution packages ``src/workflow_coordinator`` only
    (``pyproject.toml``), and no product module mentions this directory."""
    assert DIRECTORY.parts[-2] == 'tests'
    product = DIRECTORY.parents[1] / 'src' / 'workflow_coordinator'
    assert product.is_dir()
    for path in sorted(product.rglob('*.py')):
        assert 'mcp_reference_server' not in path.read_text(encoding='utf-8'), path
