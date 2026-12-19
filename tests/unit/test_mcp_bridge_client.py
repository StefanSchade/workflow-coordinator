"""Unit tests of the generic MCP bridge's client (slice GM-S3 of
FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION).

What this file pins is the *client half* of the bridge: the profile of the
shared integration contract over HTTP, the shape a real first-party-kit server
forced into it (GM-S0 part B), and the mapping of everything the transport and
the service can say onto the contract's four upstream classes. The policy --
the bounds, the WFC-side classes, the call log and the six availability facts
-- is pinned in ``test_mcp_bridge.py``.

Every test runs offline against the reference MCP server of slice GM-S2, on an
ephemeral loopback port, with every failure mode selected by a request
argument or by that server's fixture seam -- never by timing chance. The
reference server is test support and is not changed here: the two deliberate
blocking cases this file needs that it does not offer -- a connection that is
accepted and never answered, and a port nothing listens on -- are a plain
standard-library socket and a stopped server.
"""

from __future__ import annotations

import contextlib
import socket
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from workflow_coordinator import mcp_bridge_client
from workflow_coordinator.mcp_bridge_client import (
    SERVICE_INCOMPATIBLE,
    SERVICE_TIMEOUT,
    SERVICE_UNAVAILABLE,
    SERVICE_UNAUTHORIZED,
    UPSTREAM_CLASSES,
    AnswerTooLarge,
    Credential,
    ServiceClient,
    UpstreamFailure,
)
from workflow_coordinator.mcp_sidecar_common import PROTOCOL_VERSIONS

# The reference server of GM-S2 is test support beside this directory and has
# no package of its own; the cases of its own directory reach it by name, and
# so does this file.
REFERENCE_DIRECTORY = Path(__file__).resolve().parents[1] / 'mcp_reference_server'
if str(REFERENCE_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(REFERENCE_DIRECTORY))

from reference_contract import (  # noqa: E402
    CONTRACT,
    CORRELATION_MEMBER,
    MAX_ANSWER_CHARACTERS,
    UNKNOWN_TOKEN,
)
from reference_server import ReferenceServerHandle, start_reference_server  # noqa: E402

pytestmark = pytest.mark.ftr('FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION')

#: Bounds for the client under test. They are deliberately *not* the bridge's
#: published figures: this file tests the behaviour at a bound, not the figure,
#: which ``test_mcp_bridge.py`` pins in one place.
START_SECONDS = 5.0
CALL_SECONDS = 5.0
BODY_BYTES = 256_000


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


def client_for(
    handle: ReferenceServerHandle,
    token: str | None = None,
    **bounds: float,
) -> ServiceClient:
    settings: dict[str, float] = {
        'start_seconds': START_SECONDS,
        'call_seconds': CALL_SECONDS,
        'response_body_bytes': BODY_BYTES,
    }
    settings.update(bounds)
    return ServiceClient(
        handle.url,
        Credential(handle.read_token if token is None else token),
        **settings,  # type: ignore[arg-type]
    )


def opened(handle: ReferenceServerHandle, **bounds: float) -> ServiceClient:
    client = client_for(handle, **bounds)
    client.open_session()
    return client


@contextlib.contextmanager
def accepted_but_silent() -> Iterator[str]:
    """An address that accepts a connection and never answers it.

    The kernel completes the handshake from the listen backlog, so the client
    sends its request and then waits -- the deterministic way to reach a read
    timeout without asking any server to be slow.
    """
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(1)
    try:
        yield f'http://127.0.0.1:{listener.getsockname()[1]}/mcp'
    finally:
        listener.close()


# --------------------------------------------------------------------------
# The profile: session, versions, answer forms
# --------------------------------------------------------------------------


def test_the_offered_protocol_versions_are_the_contracts_two() -> None:
    """SC-2, pinned deliberately: the client offers exactly the versions
    contract version 1 covers, newest first, and takes them from the one
    constant the sidecars already hold. Widening that constant after a
    provider upgrade would widen what this client offers upstream, which SC-2
    reserves to a minor revision of the contract -- this test is where that
    decision surfaces."""
    assert mcp_bridge_client.NEGOTIATION_ORDER == ('2025-11-25', '2025-06-18')
    assert set(mcp_bridge_client.NEGOTIATION_ORDER) == set(PROTOCOL_VERSIONS)


def test_the_session_is_opened_at_start_with_the_newest_common_version(
    service: ReferenceServerHandle,
) -> None:
    client = client_for(service)
    identity = client.open_session()
    assert identity.protocol_version == '2025-11-25'
    assert identity.server_name
    assert identity.server_version
    # SC-34: the contract version the service reports, in either spelling.
    assert identity.contract_version == f'{CONTRACT}/1.0-draft.1'
    # The session header of initialize is kept and sent afterwards (part B).
    assert client.session_id
    assert client.list_tools()


def test_the_profiles_fourth_method_answers(service: ReferenceServerHandle) -> None:
    """SC-3 names four methods and binds a service to implement all of them.
    ``ping`` is the one the bridge core itself never needs -- it makes no
    closing contact (GM-Q-3) -- so it is exercised here rather than left as an
    affordance nothing touches."""
    client = opened(service)
    client.ping()
    assert client.session_id


def test_a_service_without_a_common_version_is_incompatible(
    service: ReferenceServerHandle,
) -> None:
    """SC-2: the absence of a common version is incompatibility, not
    unavailability -- waiting does not help."""
    client = ServiceClient(
        service.url,
        Credential(service.read_token),
        start_seconds=START_SECONDS,
        call_seconds=CALL_SECONDS,
        response_body_bytes=BODY_BYTES,
        protocol_versions=('1999-01-01',),
    )
    with pytest.raises(UpstreamFailure) as raised:
        client.open_session()
    assert raised.value.code == SERVICE_INCOMPATIBLE
    assert not raised.value.session_lost


@pytest.mark.parametrize('form', ['json', 'event_stream'])
def test_both_answer_forms_are_read(service: ReferenceServerHandle, form: str) -> None:
    """The one place part B materially enlarged this client: a kit-built
    server answers a single response as a one-message event stream by default,
    and a client that reads only JSON cannot speak to it as shipped."""
    service.configure(response_form=form)
    client = opened(service)
    answer = client.call('fixed_text', {})
    assert answer.text
    assert not answer.is_error


def test_an_event_stream_with_more_than_one_message_is_incompatible() -> None:
    """SC-1: one request, exactly one answer message. A stream is not read."""
    with pytest.raises(UpstreamFailure) as raised:
        mcp_bridge_client.parse_message(
            'text/event-stream',
            'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n'
            'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{}}\n\n',
        )
    assert raised.value.code == SERVICE_INCOMPATIBLE


def test_the_client_opens_no_server_initiated_stream() -> None:
    """SC-3: nothing arrives unasked. By construction -- the client makes POST
    requests only -- so the guard reads the source, because a stream that no
    test opens would not show up otherwise."""
    source = Path(mcp_bridge_client.__file__).read_text(encoding='utf-8')
    assert "'GET'" not in source
    assert "'DELETE'" not in source
    assert 'resources/' not in source
    assert 'prompts/' not in source
    assert 'sampling/' not in source


def test_an_empty_server_version_is_tolerated_and_recorded_as_unknown(
    service: ReferenceServerHandle,
) -> None:
    """Part B observed an empty version from one kit version; SC-8 is not
    contradicted by it, and a client that treated it as incompatibility would
    refuse a conforming service."""
    service.configure(server_version='')
    identity = client_for(service).open_session()
    assert identity.server_version == mcp_bridge_client.UNKNOWN
    assert identity.server_name and identity.server_name != mcp_bridge_client.UNKNOWN


# --------------------------------------------------------------------------
# The four upstream classes
# --------------------------------------------------------------------------


def test_the_four_upstream_classes_are_distinct() -> None:
    assert len(set(UPSTREAM_CLASSES)) == len(UPSTREAM_CLASSES) == 4


def test_a_missing_or_unknown_token_is_unauthorized(service: ReferenceServerHandle) -> None:
    """SC-17, CC-3: the statuses for missing authentication, mapped to the
    credential's class and to nothing else."""
    with pytest.raises(UpstreamFailure) as unknown:
        client_for(service, token=UNKNOWN_TOKEN).open_session()
    assert unknown.value.code == SERVICE_UNAUTHORIZED
    without = ServiceClient(
        service.url,
        None,
        start_seconds=START_SECONDS,
        call_seconds=CALL_SECONDS,
        response_body_bytes=BODY_BYTES,
    )
    with pytest.raises(UpstreamFailure) as missing:
        without.open_session()
    assert missing.value.code == SERVICE_UNAUTHORIZED


def test_an_insufficient_permission_is_unauthorized_not_unavailable(
    service: ReferenceServerHandle,
) -> None:
    """SC-17: the status for insufficient authorization on a tool the
    credential may not call."""
    client = opened(service)
    with pytest.raises(UpstreamFailure) as raised:
        client.call('restricted_text', {})
    assert raised.value.code == SERVICE_UNAUTHORIZED


def test_a_server_error_status_is_unavailable_and_never_unauthorized(
    service: ReferenceServerHandle,
) -> None:
    """SC-26: a service failing as a whole signals it through the transport."""
    client = opened(service)
    client.call('always_fail', {'http_status': 503})
    with pytest.raises(UpstreamFailure) as raised:
        client.call('fixed_text', {})
    assert raised.value.code == SERVICE_UNAVAILABLE
    assert raised.value.code != SERVICE_UNAUTHORIZED


def test_a_refused_connection_is_unavailable(service: ReferenceServerHandle) -> None:
    client = client_for(service)
    service.stop()
    with pytest.raises(UpstreamFailure) as raised:
        client.open_session()
    assert raised.value.code == SERVICE_UNAVAILABLE


def test_a_dropped_session_is_unavailable_and_marked_as_a_loss(
    service: ReferenceServerHandle,
) -> None:
    """The one upstream failure that is evidence of a *loss* rather than of
    one failed call: the session the client held is gone (part B's
    ``Session not found``/``Missing session ID`` shape)."""
    client = opened(service)
    client.call('drop_session', {'after_calls': 0})
    with pytest.raises(UpstreamFailure) as raised:
        client.call('fixed_text', {})
    assert raised.value.code == SERVICE_UNAVAILABLE
    assert raised.value.session_lost
    # SC-5: a new session answers again, and nothing is replayed.
    assert client.open_session()
    assert not client.call('fixed_text', {}).is_error


def test_a_start_that_times_out_is_unavailable_not_a_timeout() -> None:
    """The contract's table: a *start* timeout is unavailability; only a call
    that exceeds its per-call time is `service_timeout`."""
    with accepted_but_silent() as address:
        client = ServiceClient(
            address,
            Credential('planted-token-never-sent-anywhere'),
            start_seconds=0.05,
            call_seconds=0.05,
            response_body_bytes=BODY_BYTES,
        )
        with pytest.raises(UpstreamFailure) as raised:
            client.open_session()
    assert raised.value.code == SERVICE_UNAVAILABLE


def test_a_call_that_exceeds_its_time_is_a_timeout(service: ReferenceServerHandle) -> None:
    """The service answers well within its own documented execution limit; the
    client's per-call time is the one that runs out, twenty times sooner."""
    client = opened(service)
    with pytest.raises(UpstreamFailure) as raised:
        client.call('wait', {'seconds': 1.0}, timeout=0.05)
    assert raised.value.code == SERVICE_TIMEOUT
    assert not raised.value.session_lost


def test_a_result_without_text_content_is_incompatible_on_that_call(
    service: ReferenceServerHandle,
) -> None:
    """SC-4: images, audio and embedded resources are not carried."""
    client = opened(service)
    with pytest.raises(UpstreamFailure) as raised:
        client.call('non_text_content', {})
    assert raised.value.code == SERVICE_INCOMPATIBLE


def test_a_body_beyond_the_hard_stop_is_not_an_upstream_class(
    service: ReferenceServerHandle,
) -> None:
    """The hard stop protects the bridge itself and is WFC's own bound, so it
    is reported as its own condition and not as something the service did
    wrong."""
    client = opened(service, response_body_bytes=4096)
    with pytest.raises(AnswerTooLarge):
        client.call('sized_answer', {'characters': 20_000})


def test_a_tool_error_is_an_answer_not_a_failure(service: ReferenceServerHandle) -> None:
    """SC-24: a refused call is a tool result marked as an error whose text
    begins with the service's own reason code. The client passes it on; it
    maps it onto nothing."""
    client = opened(service)
    answer = client.call('fail', {'reason_code': 'policy_refused', 'message': 'no'})
    assert answer.is_error
    assert answer.text.startswith('policy_refused:')


def test_no_text_of_the_service_reaches_a_failure_detail(
    service: ReferenceServerHandle,
) -> None:
    """The rule that makes the credential guarantee independent of the
    service: a failure's detail is this module's own words and the status, and
    a response body is never copied into it."""
    client = opened(service)
    client.call('always_fail', {'http_status': 500})
    with pytest.raises(UpstreamFailure) as raised:
        client.call('fixed_text', {})
    assert raised.value.detail == 'the service answered HTTP 500'


# --------------------------------------------------------------------------
# Evidence: correlation, the service's identifier, the surface
# --------------------------------------------------------------------------


def test_the_correlation_identifier_travels_in_the_request_metadata(
    service: ReferenceServerHandle,
) -> None:
    """SC-30 with the place and the name GM-Q-4 settled: ``params._meta`` of
    ``tools/call``, under a member prefixed with the contract's name. The
    service reads it, records it beside its own audit entry and is not asked
    to understand it (SC-31, SC-32)."""
    assert mcp_bridge_client.CORRELATION_MEMBER == CORRELATION_MEMBER
    client = opened(service)
    answer = client.call(
        'correlation_probe', {}, correlation_identifier='bridge.correlation_0001'
    )
    assert 'bridge.correlation_0001' in answer.text
    recorded = [entry for entry in service.recorded_calls() if entry['event'] == 'call']
    assert [entry['correlation_id'] for entry in recorded] == ['bridge.correlation_0001']
    assert recorded[0]['correlation_valid'] is True
    # SC-29: the service's own request identifier, where the contract puts it.
    assert answer.request_identifier == recorded[0]['request_id']


def test_a_call_without_correlation_carries_no_member(
    service: ReferenceServerHandle,
) -> None:
    """Optional means optional: nothing is sent and nothing is missing."""
    client = opened(service)
    assert 'none' in client.call('correlation_probe', {}).text
    recorded = [entry for entry in service.recorded_calls() if entry['event'] == 'call']
    assert recorded[0]['correlation_id'] is None


def test_the_tool_surface_is_returned_as_received(service: ReferenceServerHandle) -> None:
    """SC-9: name, description and input schema of every tool the credential
    sees, in the order received, untouched. The bounding, the intersection and
    the digest are the bridge's, not the client's."""
    client = opened(service)
    tools = client.list_tools()
    assert tools
    assert [tool.name for tool in tools] == [tool.name for tool in client.list_tools()]
    assert len({tool.name for tool in tools}) == len(tools)
    assert all(tool.description for tool in tools)
    assert all(tool.input_schema.get('type') == 'object' for tool in tools)
    # What a credential does not see is the service's decision, not a filter
    # of this client's (SC-9).
    assert 'restricted_text' not in {tool.name for tool in tools}


def test_the_scoped_credential_sees_one_tool_more(service: ReferenceServerHandle) -> None:
    """SC-9, SC-16: what a credential sees is the service's decision, enforced
    by the service; the client only reports it."""
    scoped = client_for(service, token=service.scoped_token)
    scoped.open_session()
    assert 'restricted_text' in {tool.name for tool in scoped.list_tools()}


def test_an_answer_at_the_published_bound_is_carried_whole(
    service: ReferenceServerHandle,
) -> None:
    """The client carries what it is given; the answer bound is the bridge's,
    and this is the largest answer that is not over it."""
    client = opened(service)
    answer = client.call('sized_answer', {'characters': MAX_ANSWER_CHARACTERS})
    assert len(answer.text) == MAX_ANSWER_CHARACTERS


# --------------------------------------------------------------------------
# The credential
# --------------------------------------------------------------------------


def test_the_credential_withholds_itself_everywhere_it_could_be_shown() -> None:
    """MS-2: the token is in no representation of the object that holds it, so
    a repr in a diagnostic, a dataclass field or a traceback cannot leak it."""
    credential = Credential('planted-token-0001')
    assert repr(credential) == Credential.WITHHELD
    assert str(credential) == Credential.WITHHELD
    assert 'planted-token-0001' not in f'{credential!r} {credential}'
    assert credential.header_value() == 'Bearer planted-token-0001'
    assert not hasattr(credential, '__dict__')


def test_a_credential_that_is_not_one_token_is_refused_without_naming_it() -> None:
    for value in ('', ' spaced ', 'with\nnewline'):
        with pytest.raises(ValueError) as raised:
            Credential(value)
        assert str(raised.value) == (
            'a service credential must be one printable token without spacing'
        )


def test_the_token_reaches_the_service_only_as_the_authorization_header(
    service: ReferenceServerHandle,
) -> None:
    """The credential is sent to the declared endpoint and to nothing else;
    the service's own audit record keeps no trace of it either."""
    planted = 'planted-bridge-token-0002'
    handle = start_reference_server(read_token=planted)
    try:
        client = ServiceClient(
            handle.url,
            Credential(planted),
            start_seconds=START_SECONDS,
            call_seconds=CALL_SECONDS,
            response_body_bytes=BODY_BYTES,
        )
        client.open_session()
        answer = client.call('fixed_text', {})
        assert planted not in answer.text
        assert planted not in repr(handle.recorded_calls())
    finally:
        handle.stop()


def test_no_closing_contact_is_made_at_stop(service: ReferenceServerHandle) -> None:
    """GM-Q-3, decided 2026-12-17: no ``ping`` at stop. A loss no call
    observed did not affect the Hop, and nothing is invented to look for one."""
    client = opened(service)
    client.call('fixed_text', {})
    before = len(service.recorded_calls())
    client.close()
    assert len(service.recorded_calls()) == before
    assert client.session_id is None
