"""Unit tests of the generic MCP bridge's core (slice GM-S3 of
FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION; its security, authorization
and evidence criteria are owned by
FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE).

What this file pins is the acceptance of the slice, point by point:

* every row of the error classification, each class distinct, and an
  availability failure never reported as an authorization failure (GM-R7);
* the six facts recorded as specified, including "no call made" and "loss not
  observed" (GM-R16, GM-Q-1 R3);
* each call logged before it is answered, and a log that cannot be written
  stopping every further answer (the existing fail-closed rule);
* the limits enforced independent of the service -- an oversized answer, a
  slow answer, an oversized surface and an oversized body (GM-R6);
* a planted token in no log line, diagnostic, error text or output (MS-2);
* no service-specific name, tool or branch in the code (GM-R14).

Everything runs offline against the reference MCP server of GM-S2 on an
ephemeral loopback port, with every failure mode selected by a request
argument, by that server's fixture seam or by a bound this test sets -- never
by timing chance. The reference server is test support and is not changed
here. The *client* half of the bridge is pinned in
``test_mcp_bridge_client.py``; the import boundary and the inertness of both
modules are pinned in ``tests/architecture/test_package_boundaries.py``.
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import re
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

import pytest

from workflow_coordinator import mcp_bridge, mcp_bridge_client
from workflow_coordinator.mcp_bridge import (
    AVAILABILITY_CLASSES,
    AUTHORIZATION_CLASSES,
    BUDGET_EXHAUSTED,
    CLASS_FACTS,
    ERROR_CLASSES,
    INVALID_ARGUMENTS,
    LIMITS,
    OK,
    OUTCOME_CLASSES,
    OUTPUT_TRUNCATED,
    SERVICE_ERROR,
    SERVICE_INCOMPATIBLE,
    SERVICE_TIMEOUT,
    SERVICE_UNAUTHORIZED,
    SERVICE_UNAVAILABLE,
    TOOL_NOT_AUTHORIZED,
    Credential,
    ServiceBridge,
    ServiceDeclaration,
    StartOutcome,
    surface_digest,
)
from workflow_coordinator.mcp_sidecar_common import LOG_UNAVAILABLE, CallLog

# The reference server of GM-S2 is test support beside this directory and has
# no package of its own; the cases of its own directory reach it by name, and
# so does this file.
REFERENCE_DIRECTORY = Path(__file__).resolve().parents[1] / 'mcp_reference_server'
if str(REFERENCE_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(REFERENCE_DIRECTORY))

from reference_contract import (  # noqa: E402
    MAX_ANSWER_CHARACTERS,
    MAX_CORRELATION_CHARACTERS,
    MAX_DESCRIPTION_CHARACTERS,
    MAX_SCHEMA_BYTES,
    MAX_SERVICE_IDENTIFIER_CHARACTERS,
    MAX_TOOLS,
    UNKNOWN_TOKEN,
)
from reference_server import ReferenceServerHandle, start_reference_server  # noqa: E402

pytestmark = pytest.mark.ftr('FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION')

#: The invocation identity every call-log line carries, as the Coordinator
#: hands it to a sidecar today.
IDENTITY = {'run': 'RUN-gms3', 'hop': 'H001', 'invocation': 'INV-gms3'}

#: The tools this test declares. They are the reference server's, named here
#: and nowhere in the product: to the bridge each is a name in an operator's
#: allow-list (GM-R14).
ALLOWED = (
    'fixed_text',
    'echo',
    'sized_answer',
    'wait',
    'fail',
    'change_surface',
    'drop_session',
    'always_fail',
    'correlation_probe',
    'references',
    'non_text_content',
    'versions',
)
#: One tool of the service's surface the operator did *not* allow, and one the
#: service does not offer at all.
NOT_ALLOWED = 'echo'
NOT_OFFERED = 'no_such_tool'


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


class _Log:
    """One call log on a real file, with its lines read back as the operator
    and the archive would read them."""

    def __init__(self, path: Path, *, fail_call_after: int | None = None) -> None:
        self.path = path
        path.write_text('', encoding='utf-8')
        self.log = _FailingCallLog(
            CallLog.open(str(path)), IDENTITY, fail_call_after=fail_call_after
        )

    def lines(self, kind: str | None = None) -> list[dict[str, Any]]:
        records = [
            json.loads(line)
            for line in self.path.read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        return [record for record in records if kind is None or record['kind'] == kind]

    def text(self) -> str:
        return self.path.read_text(encoding='utf-8')


class _FailingCallLog(CallLog):
    """A call log whose write fails from a chosen call on, exactly as a real
    failed or short write does: unavailable for good, and nothing more
    written."""

    def __init__(self, fd: int, identity: dict[str, str], *, fail_call_after: int | None) -> None:
        super().__init__(fd, identity)
        self._remaining = fail_call_after

    def write_locked(self, kind: str, **values: object) -> bool:
        if self._remaining is not None and kind == 'call':
            if self._remaining <= 0:
                self.available = False
                return False
            self._remaining -= 1
        return super().write_locked(kind, **values)


def declaration_for(
    handle: ReferenceServerHandle, **changes: Any
) -> ServiceDeclaration:
    values: dict[str, Any] = {
        'name': 'reference',
        'address': handle.url,
        'tools': ALLOWED,
    }
    values.update(changes)
    return ServiceDeclaration(**values)


def bridge_for(
    handle: ReferenceServerHandle,
    log: _Log,
    *,
    token: str | None = None,
    limits: mcp_bridge.BridgeLimits = LIMITS,
    correlation_factory: Callable[[], str] | None = None,
    **changes: Any,
) -> ServiceBridge:
    return ServiceBridge(
        declaration_for(handle, **changes),
        Credential(handle.read_token if token is None else token),
        log.log,
        limits=limits,
        **(
            {'correlation_factory': correlation_factory}
            if correlation_factory is not None
            else {}
        ),
    )


def started(handle: ReferenceServerHandle, log: _Log, **changes: Any) -> ServiceBridge:
    bridge = bridge_for(handle, log, **changes)
    result = bridge.start()
    assert result.outcome == StartOutcome.AVAILABLE, result.detail
    return bridge


def code_of(result: dict[str, Any]) -> str | None:
    """The stable class code at the start of a tool error's text, which is how
    the agent sees it (PR-5, SC-24)."""
    if not result['isError']:
        return None
    match = re.match(r'\A([a-z_]+):', result['content'][0]['text'])
    return match.group(1) if match else None


def answered(result: dict[str, Any]) -> str:
    return result['content'][0]['text']


# --------------------------------------------------------------------------
# The vocabulary itself
# --------------------------------------------------------------------------


def test_every_error_class_is_distinct_and_belongs_to_one_fact() -> None:
    """The classification table of the design: one class per cause, and each
    class belonging to exactly one of the six facts."""
    assert len(set(ERROR_CLASSES)) == len(ERROR_CLASSES)
    assert OK not in ERROR_CLASSES
    assert set(OUTCOME_CLASSES) == {OK} | set(ERROR_CLASSES)
    assert set(CLASS_FACTS) == set(ERROR_CLASSES)
    assert set(CLASS_FACTS.values()) == {
        'authorization_service',
        'authorization_wfc',
        'failed_invocation_availability',
        'failed_invocation_other',
    }


def test_availability_and_authorization_are_disjoint_vocabularies() -> None:
    """GM-R7: "do not equate availability errors with authorization errors".
    The separation is in the vocabulary before it is in any branch."""
    assert AVAILABILITY_CLASSES == {SERVICE_UNAVAILABLE, SERVICE_TIMEOUT}
    assert AUTHORIZATION_CLASSES == {SERVICE_UNAUTHORIZED, TOOL_NOT_AUTHORIZED}
    assert not AVAILABILITY_CLASSES & AUTHORIZATION_CLASSES
    assert {CLASS_FACTS[name] for name in AVAILABILITY_CLASSES} == {
        'failed_invocation_availability'
    }
    assert {CLASS_FACTS[name] for name in AUTHORIZATION_CLASSES} == {
        'authorization_service',
        'authorization_wfc',
    }


def test_the_four_start_outcomes_are_the_designs_four() -> None:
    assert StartOutcome.ALL == ('available', 'unavailable', 'unauthorized', 'incompatible')
    assert len(set(StartOutcome.ALL)) == 4


def test_the_published_bounds_are_the_contracts_figures() -> None:
    """The bounds exist to be published, so a service can design for them. The
    tool-surface and identifier figures are the ones slice GM-S2 fixed for the
    contract's open point CQ-6 from the reference server: the two sides of the
    same proposal must not drift apart."""
    assert LIMITS.answer_characters == MAX_ANSWER_CHARACTERS == 32_000
    assert LIMITS.error_characters == 4_000
    assert LIMITS.request_bytes == 64 * 1024
    assert LIMITS.calls_per_hop == 1_000
    assert LIMITS.answered_bytes_per_hop == 16 * 1024 * 1024
    assert LIMITS.start_seconds == 10.0
    assert LIMITS.call_seconds == 30.0
    assert LIMITS.tools == MAX_TOOLS
    assert LIMITS.description_characters == MAX_DESCRIPTION_CHARACTERS
    assert LIMITS.schema_bytes == MAX_SCHEMA_BYTES
    assert LIMITS.correlation_characters == MAX_CORRELATION_CHARACTERS
    assert mcp_bridge_client.SERVICE_IDENTIFIER_CHARACTERS == MAX_SERVICE_IDENTIFIER_CHARACTERS
    assert LIMITS.response_body_bytes == LIMITS.answer_characters * LIMITS.response_body_multiple


# --------------------------------------------------------------------------
# Every row of the error classification
# --------------------------------------------------------------------------


def _probe_code(bridge: ServiceBridge) -> str:
    result = bridge.start()
    assert not result.available
    assert result.code is not None
    return result.code


def _row_server_error(handle: ReferenceServerHandle, log: _Log) -> str:
    """SC-26: a service failing as a whole answers with a transport status."""
    bridge = started(handle, log)
    bridge.call('always_fail', {'http_status': 503})
    return code_of(bridge.call('fixed_text'))


def _row_dropped_session(handle: ReferenceServerHandle, log: _Log) -> str:
    bridge = started(handle, log)
    bridge.call('drop_session', {'after_calls': 0})
    return code_of(bridge.call('fixed_text'))


def _row_refused_connection(handle: ReferenceServerHandle, log: _Log) -> str:
    bridge = started(handle, log)
    handle.stop()
    return code_of(bridge.call('fixed_text'))


def _row_timeout(handle: ReferenceServerHandle, log: _Log) -> str:
    """The service answers inside its own documented execution limit; WFC's
    per-call time is the one that runs out, twenty times sooner."""
    bridge = started(handle, log, call_seconds=0.05)
    return code_of(bridge.call('wait', {'seconds': 1.0}))


def _row_unauthorized_probe(handle: ReferenceServerHandle, log: _Log) -> str:
    """The credential's class arises at the probe. It cannot arise on a call
    against a conforming service: a tool the credential may not use is not
    listed, so it is not in the frozen surface, so the WFC side refuses it
    before the service ever sees it -- which is the separation of the two
    authorization layers, not a gap (SC-14)."""
    return _probe_code(bridge_for(handle, log, token=UNKNOWN_TOKEN))


def _row_oversized_surface(handle: ReferenceServerHandle, log: _Log) -> str:
    handle.configure(surface_variant='oversized')
    return _probe_code(bridge_for(handle, log))


def _row_missing_declared_tool(handle: ReferenceServerHandle, log: _Log) -> str:
    """SC-9: a tool the operator allowed and the service does not list makes
    the service incompatible for this invocation."""
    handle.configure(surface_variant='narrowed')
    return _probe_code(bridge_for(handle, log))


def _row_pinned_digest(handle: ReferenceServerHandle, log: _Log) -> str:
    return _probe_code(bridge_for(handle, log, pinned_digest='0' * 64))


def _row_non_text_content(handle: ReferenceServerHandle, log: _Log) -> str:
    """SC-4: a result in a content form the bridge does not carry."""
    bridge = started(handle, log)
    return code_of(bridge.call('non_text_content'))


def _row_service_error(handle: ReferenceServerHandle, log: _Log) -> str:
    bridge = started(handle, log)
    return code_of(bridge.call('fail', {'reason_code': 'policy_refused'}))


def _row_tool_not_authorized(handle: ReferenceServerHandle, log: _Log) -> str:
    bridge = started(handle, log, tools=tuple(n for n in ALLOWED if n != NOT_ALLOWED))
    return code_of(bridge.call(NOT_ALLOWED))


def _row_budget_exhausted(handle: ReferenceServerHandle, log: _Log) -> str:
    bridge = started(handle, log, limits=replace(LIMITS, calls_per_hop=1))
    assert code_of(bridge.call('fixed_text')) is None
    return code_of(bridge.call('fixed_text'))


def _row_oversized_answer(handle: ReferenceServerHandle, log: _Log) -> str:
    bridge = started(handle, log)
    return code_of(bridge.call('sized_answer', {'characters': LIMITS.answer_characters + 1}))


def _row_oversized_body(handle: ReferenceServerHandle, log: _Log) -> str:
    """The hard stop on the response body, which protects the bridge itself
    before anything is parsed; the contract treats it as an oversized answer."""
    bridge = started(handle, log)
    return code_of(bridge.call('sized_answer', {'characters': 1_000_000}))


def _row_invalid_arguments(handle: ReferenceServerHandle, log: _Log) -> str:
    bridge = started(handle, log)
    return code_of(bridge.call('echo', {'text': 'a' * (LIMITS.request_bytes + 1)}))


def _row_log_unavailable(handle: ReferenceServerHandle, log: _Log) -> str:
    bridge = started(handle, log)
    return code_of(bridge.call('fixed_text'))


CLASSIFICATION: tuple[tuple[str, str, Callable[..., str]], ...] = (
    (SERVICE_UNAVAILABLE, 'a server-error status', _row_server_error),
    (SERVICE_UNAVAILABLE, 'a dropped session', _row_dropped_session),
    (SERVICE_UNAVAILABLE, 'a refused connection', _row_refused_connection),
    (SERVICE_TIMEOUT, 'a call beyond the per-call time', _row_timeout),
    (SERVICE_UNAUTHORIZED, 'a credential the service rejects', _row_unauthorized_probe),
    (SERVICE_INCOMPATIBLE, 'a tool surface beyond its bounds', _row_oversized_surface),
    (SERVICE_INCOMPATIBLE, 'a declared tool the service does not list', _row_missing_declared_tool),
    (SERVICE_INCOMPATIBLE, 'a surface against the pinned digest', _row_pinned_digest),
    (SERVICE_INCOMPATIBLE, 'a result in a form the bridge does not carry', _row_non_text_content),
    (SERVICE_ERROR, "the service's own tool error", _row_service_error),
    (TOOL_NOT_AUTHORIZED, 'a tool outside the frozen surface', _row_tool_not_authorized),
    (BUDGET_EXHAUSTED, 'the per-Hop budget spent', _row_budget_exhausted),
    (OUTPUT_TRUNCATED, 'an answer above the answer bound', _row_oversized_answer),
    (OUTPUT_TRUNCATED, 'a response body above the hard stop', _row_oversized_body),
    (INVALID_ARGUMENTS, 'a call above the request bound', _row_invalid_arguments),
    (LOG_UNAVAILABLE, 'a call log that cannot be written', _row_log_unavailable),
)


@pytest.mark.parametrize('expected,description,row', CLASSIFICATION)
def test_every_row_of_the_error_classification(
    service: ReferenceServerHandle,
    tmp_path: Path,
    expected: str,
    description: str,
    row: Callable[..., str],
) -> None:
    """Each cause of the classification table, produced against the reference
    server and classified as exactly one class -- and an availability failure
    never reported as an authorization failure (GM-R7)."""
    log = _Log(
        tmp_path / 'external-mcp.jsonl',
        fail_call_after=0 if expected == LOG_UNAVAILABLE else None,
    )
    observed = row(service, log)
    assert observed == expected, f'{description}: {observed} instead of {expected}'
    if expected in AVAILABILITY_CLASSES:
        assert observed not in AUTHORIZATION_CLASSES


def test_the_classification_covers_every_class_at_least_once() -> None:
    """The rows above are the table, not a sample of it."""
    assert {expected for expected, _, _ in CLASSIFICATION} == set(ERROR_CLASSES)


def test_a_services_own_reason_code_is_passed_through_and_never_remapped(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The service's statement stays the service's: the class is
    ``service_error`` and its own code is recorded beside it and passed on
    unchanged, not mapped onto one of WFC's classes (the design's addition of
    2026-12-17; SC-25).

    The agent reads one of WFC's classes first and the service's own code
    directly behind it, so the two vocabularies cannot be confused -- a
    service is free to use a code that happens to spell one of WFC's classes.
    """
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    for reason in ('rate_limited', 'not_found', 'permission_denied', 'service_unavailable'):
        result = bridge.call('fail', {'reason_code': reason, 'message': 'as asked'})
        assert answered(result).startswith(f'{SERVICE_ERROR}: {reason}: ')
        assert 'as asked' in answered(result)
        line = log.lines('call')[-1]
        assert line['outcome'] == SERVICE_ERROR
        assert line['service_code'] == reason
    # `permission_denied` is the one that could be mistaken for WFC's own
    # authorization classes; it is neither of them.
    assert {line['outcome'] for line in log.lines('call')} == {SERVICE_ERROR}


# --------------------------------------------------------------------------
# The start probe and the frozen tool surface
# --------------------------------------------------------------------------


def test_the_probe_records_the_six_start_facts(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The design's start record: service, endpoint host, the service's own
    name and version, the negotiated protocol version, the exposed tools and
    the digest of the frozen definitions."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    upstream = log.lines('upstream')[-1]
    assert upstream['service'] == 'reference'
    assert upstream['outcome'] == StartOutcome.AVAILABLE
    assert upstream['server_name']
    assert upstream['server_version']
    assert upstream['protocol_version'] == '2025-11-25'
    assert upstream['tools'] == list(ALLOWED)
    assert upstream['surface_sha256'] == bridge.surface.digest
    assert log.lines('tools_listed')[-1]['exposed'] == len(ALLOWED)
    assert log.lines('initialize')[-1]['protocol_version'] == '2025-11-25'
    # The endpoint's host is recorded; the address never carries a credential,
    # and no line holds one.
    assert bridge.declaration.endpoint_host == '127.0.0.1'


def test_the_tool_surface_is_frozen_for_the_invocation(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """SC-10: taken once, bounded, digested, never refreshed. A service that
    changes its surface changes nothing inside this invocation -- and the
    digest is the evidence of which surface the model was given."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    before = bridge.surface
    bridge.call('change_surface', {'variant': 'widened'})
    assert bridge.surface is before
    assert bridge.surface.digest == surface_digest(before.tools)
    assert bridge.surface.names == ALLOWED
    # The descriptions and schemas the model would see are the service's text,
    # bounded and frozen; nothing reads them.
    definitions = bridge.surface.definitions()
    assert {entry['name'] for entry in definitions} == set(ALLOWED)
    assert all(entry['description'] for entry in definitions)
    assert all(entry['inputSchema']['type'] == 'object' for entry in definitions)


def test_a_tool_the_operator_did_not_allow_is_not_exposed_and_not_callable(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """GM-R4: only declared tools of a declared service. A service that widens
    its surface changes nothing (the fail-closed shape of R-4)."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    allowed = tuple(name for name in ALLOWED if name != NOT_ALLOWED)
    bridge = started(service, log, tools=allowed)
    assert NOT_ALLOWED not in bridge.surface
    assert code_of(bridge.call(NOT_ALLOWED)) == TOOL_NOT_AUTHORIZED
    assert code_of(bridge.call(NOT_OFFERED)) == TOOL_NOT_AUTHORIZED
    # The refusal is WFC's own and the service never saw the call.
    assert not [
        entry
        for entry in service.recorded_calls()
        if entry['event'] == 'call' and entry['tool'] in (NOT_ALLOWED, NOT_OFFERED)
    ]


def test_a_pinned_digest_matches_the_surface_it_was_taken_from(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """KS-MD-20's optional pin, from the operator's side: the digest of one
    invocation admits the next one. Where a pin is declared is the later
    slice's; that it is enforced here is this one's."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    digest = started(service, log).surface.digest
    second = _Log(tmp_path / 'external-mcp-2.jsonl')
    pinned = bridge_for(service, second, pinned_digest=digest)
    assert pinned.start().available


# --------------------------------------------------------------------------
# Log before answer, and fail closed
# --------------------------------------------------------------------------


def test_each_call_is_in_the_log_when_its_answer_is_given(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """GM-R9: the call line is written before the answer, so a Run's records
    can never be behind what the agent was told."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    passage = 'a distinctive passage the service returned'
    for sequence, (tool, arguments) in enumerate(
        (
            ('fixed_text', {}),
            ('echo', {'text': passage}),
            ('fail', {'reason_code': 'not_found'}),
            (NOT_OFFERED, {}),
        ),
        start=1,
    ):
        result = bridge.call(tool, arguments)
        lines = log.lines('call')
        assert len(lines) == sequence, 'the answer arrived without its line'
        assert lines[-1]['sequence'] == sequence
        assert lines[-1]['tool'] == tool
        # The line holds the digest of the answer, never its content (MD-12).
        assert lines[-1]['answer_sha256']
        assert result['content']
    assert passage not in log.text()


def test_a_log_that_cannot_be_written_stops_every_further_answer(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The existing fail-closed rule, applied to the bridge: the first call
    whose line fails is refused, and no later call is answered or recorded."""
    log = _Log(tmp_path / 'external-mcp.jsonl', fail_call_after=2)
    bridge = started(service, log)
    assert code_of(bridge.call('fixed_text')) is None
    assert code_of(bridge.call('fixed_text')) is None
    assert code_of(bridge.call('fixed_text')) == LOG_UNAVAILABLE
    assert not bridge.log_available
    before = log.text()
    for _ in range(3):
        assert code_of(bridge.call('fixed_text')) == LOG_UNAVAILABLE
    assert log.text() == before, 'nothing is written after the log failed'
    assert len(log.lines('call')) == 2


def test_the_log_holds_the_arguments_digest_and_clear_text_only_when_asked(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """A data-handling choice of the operator per service (the declaration's
    fact table). The default records the digest alone; nothing but the
    operator's setting puts an argument in clear."""
    quiet = _Log(tmp_path / 'quiet.jsonl')
    bridge = started(service, quiet)
    bridge.call('echo', {'text': 'a passage the agent asked for'})
    line = quiet.lines('call')[-1]
    assert line['arguments_sha256']
    assert 'arguments' not in line
    assert 'a passage the agent asked for' not in quiet.text()

    loud = _Log(tmp_path / 'loud.jsonl')
    talkative = started(service, loud, log_arguments=True)
    talkative.call('echo', {'text': 'a passage the agent asked for'})
    assert loud.lines('call')[-1]['arguments'] == {'text': 'a passage the agent asked for'}


# --------------------------------------------------------------------------
# The six facts
# --------------------------------------------------------------------------


def test_a_service_delivered_and_never_called_records_zero_and_no_loss(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """"No call made" is a legitimate result (GM-Q-1 R3): the stop record
    counts zero calls, every class zero, and the loss "not observed". Nothing
    follows from it, and nothing here knows whether the Commission required
    the service."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    facts = bridge.stop()
    assert facts['calls'] == 0
    assert facts['calls_by_class'] == {name: 0 for name in OUTCOME_CLASSES}
    assert facts['loss'] == 'not observed'
    assert facts['loss_basis'] is None
    assert facts['later_success_after_loss'] is None
    assert facts['probe_outcome'] == StartOutcome.AVAILABLE
    assert 'required' not in json.dumps(facts)
    recorded = log.lines('service_stop')[-1]
    assert recorded['calls'] == 0
    assert recorded['loss'] == 'not observed'
    assert recorded['service'] == 'reference'


def test_calls_are_counted_by_class_including_the_classes_that_did_not_occur(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The failed-invocation fact: counts by class, so an operator reading the
    stop line sees what happened and what did not."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    bridge.call('fixed_text')
    bridge.call('fail', {'reason_code': 'rate_limited'})
    bridge.call(NOT_OFFERED)
    bridge.call('non_text_content')
    facts = bridge.stop()
    assert facts['calls'] == 4
    assert facts['calls_by_class'][OK] == 1
    assert facts['calls_by_class'][SERVICE_ERROR] == 1
    assert facts['calls_by_class'][TOOL_NOT_AUTHORIZED] == 1
    assert facts['calls_by_class'][SERVICE_INCOMPATIBLE] == 1
    assert facts['calls_by_class'][SERVICE_UNAVAILABLE] == 0
    assert set(facts['calls_by_class']) == set(OUTCOME_CLASSES)
    # None of those four says anything about availability, so no loss.
    assert facts['loss'] == 'not observed'


def test_calls_failed_without_loss_are_not_a_loss(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """GL-12's offline twin: the service answers every call with a failure
    class while staying connected. Counted by class; no loss recorded."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    bridge.call('always_fail', {'reason_code': 'unavailable_dependency'})
    for _ in range(3):
        assert code_of(bridge.call('fixed_text')) == SERVICE_ERROR
    facts = bridge.stop()
    assert facts['calls_by_class'][SERVICE_ERROR] == 3
    assert facts['loss'] == 'not observed'


def test_a_lost_service_is_recorded_as_a_fact_with_its_basis(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """GM-Q-1 R3: a loss during the Hop is a recorded fact with its basis --
    which call observed it -- for optional and required services alike, and no
    stop. The agent saw the failure when it happened."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    bridge.call('drop_session', {'after_calls': 0, 'refuse_connections': True})
    assert code_of(bridge.call('fixed_text')) == SERVICE_UNAVAILABLE
    facts = bridge.stop()
    assert facts['loss'] == 'observed'
    assert facts['loss_basis'] == {
        'sequence': 2,
        'code': SERVICE_UNAVAILABLE,
        'session_dropped': True,
    }
    assert facts['later_success_after_loss'] is False
    assert log.lines('service_stop')[-1]['loss_basis']['sequence'] == 2


def test_an_availability_failure_without_a_later_success_is_a_loss(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The design's second basis for a loss: availability-class failures after
    a successful start with no later success. The service stays reachable but
    answers nothing -- and the basis names the first failure of the run."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    bridge.call('fixed_text')
    bridge.call('always_fail', {'http_status': 503})
    assert code_of(bridge.call('fixed_text')) == SERVICE_UNAVAILABLE
    facts = bridge.stop()
    assert facts['loss'] == 'observed'
    assert facts['loss_basis']['sequence'] == 3
    assert facts['loss_basis']['session_dropped'] is False
    assert facts['later_success_after_loss'] is False


def test_a_session_regained_after_a_loss_keeps_the_loss_recorded(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """SC-5 lets the client open a new session, and R5 leaves the choice to
    this slice: the call that observed the loss is reported and recorded as a
    failure, a later call opens one further session, and the loss stays a
    recorded fact with ``later_success_after_loss`` beside it -- a retry never
    turns a failure into a success that did not happen."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    bridge.call('drop_session', {'after_calls': 0})
    assert code_of(bridge.call('fixed_text')) == SERVICE_UNAVAILABLE
    assert code_of(bridge.call('fixed_text')) is None
    facts = bridge.stop()
    assert facts['sessions'] == 2
    assert facts['loss'] == 'observed'
    assert facts['later_success_after_loss'] is True
    assert facts['calls_by_class'][SERVICE_UNAVAILABLE] == 1
    assert facts['calls_by_class'][OK] == 2


def test_an_unrecovered_availability_failure_is_a_fact_apart_from_the_loss_basis(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """GM-Q-1 R3 keeps "calls failed with no later success" apart from "service
    lost". The loss record prefers a dropped session's basis, so after a drop
    that recovered, ``later_success_after_loss`` is true even when availability
    failures followed the last success; the bridge therefore states the second
    situation as a fact of its own, and the derivation the operator owns reads
    both from the bridge's own facts (GMS4B broad review, F-1)."""
    from workflow_coordinator import operator as coordinator_operator

    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    bridge.call('drop_session', {'after_calls': 0})
    assert code_of(bridge.call('fixed_text')) == SERVICE_UNAVAILABLE  # the drop
    assert code_of(bridge.call('fixed_text')) is None  # reopened under SC-5
    bridge.call('always_fail', {'http_status': 503})
    assert code_of(bridge.call('fixed_text')) == SERVICE_UNAVAILABLE  # and down for good
    facts = bridge.stop()
    assert facts['loss_basis']['session_dropped'] is True
    assert facts['later_success_after_loss'] is True
    assert facts['availability_failure_unrecovered'] is True
    recorded = log.lines('service_stop')[-1]
    named = [
        line.split(':', 1)[0]
        for line in coordinator_operator.mcp_service_diagnostics('reference', recorded, required=True)
    ]
    assert named == [mcp_bridge.SERVICE_CALLS_FAILED, mcp_bridge.SERVICE_LOST]
    # An optional service is a loss and never calls-failed.
    assert [
        line.split(':', 1)[0]
        for line in coordinator_operator.mcp_service_diagnostics('reference', recorded, required=False)
    ] == [mcp_bridge.SERVICE_LOST]


def test_a_success_after_the_last_availability_failure_leaves_nothing_unrecovered(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The control of the test above: the drop recovered and nothing failed
    afterwards, so the loss is recorded and no calls-failed fact stands."""
    from workflow_coordinator import operator as coordinator_operator

    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    bridge.call('drop_session', {'after_calls': 0})
    assert code_of(bridge.call('fixed_text')) == SERVICE_UNAVAILABLE
    assert code_of(bridge.call('fixed_text')) is None
    facts = bridge.stop()
    assert facts['loss'] == 'observed'
    assert facts['availability_failure_unrecovered'] is False
    named = [
        line.split(':', 1)[0]
        for line in coordinator_operator.mcp_service_diagnostics(
            'reference', log.lines('service_stop')[-1], required=True)
    ]
    assert named == [mcp_bridge.SERVICE_LOST]


def test_a_service_never_called_has_no_unrecovered_availability_failure(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    bridge = started(service, _Log(tmp_path / 'external-mcp.jsonl'))
    assert bridge.stop()['availability_failure_unrecovered'] is False


def test_a_surface_that_changed_in_a_new_session_is_incompatible(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """SC-10 with the re-opened session: a surface that is not the frozen one
    is not quietly adopted; the service is incompatible for the rest of the
    invocation."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    allowed = ('fixed_text', 'echo', 'change_surface', 'drop_session')
    bridge = started(service, log, tools=allowed)
    bridge.call('change_surface', {'variant': 'narrowed'})
    bridge.call('drop_session', {'after_calls': 0})
    assert code_of(bridge.call('fixed_text')) == SERVICE_UNAVAILABLE
    assert code_of(bridge.call('fixed_text')) == SERVICE_INCOMPATIBLE
    assert code_of(bridge.call('fixed_text')) == SERVICE_INCOMPATIBLE
    assert bridge.stop()['calls_by_class'][SERVICE_INCOMPATIBLE] == 2


def test_no_closing_contact_is_made_at_stop(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """GM-Q-3, decided 2026-12-17: no ``ping`` at stop. A loss no call
    observed did not affect the Hop, and nothing is invented to look for one."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    bridge.call('fixed_text')
    before = len(service.recorded_calls())
    bridge.stop()
    assert len(service.recorded_calls()) == before


# --------------------------------------------------------------------------
# The limits, independent of the service
# --------------------------------------------------------------------------


def test_an_oversized_answer_becomes_an_honest_tool_error(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """SC-19: the service produced exactly what it was asked for; WFC replaces
    it by an error that asks to narrow the request, and the agent is told so
    at once."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    at_the_bound = bridge.call('sized_answer', {'characters': LIMITS.answer_characters})
    assert not at_the_bound['isError']
    assert len(answered(at_the_bound)) == LIMITS.answer_characters
    over = bridge.call('sized_answer', {'characters': LIMITS.answer_characters + 1})
    assert code_of(over) == OUTPUT_TRUNCATED
    assert 'narrow the request' in answered(over)
    assert len(answered(over)) <= LIMITS.error_characters


def test_the_character_bound_counts_utf16_code_units(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """R-3 of the GM-S0 contract review: the unit the contract leaves unnamed
    is the one WFC's servers already count in, so a service can page against
    it."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    astral = bridge.call(
        'sized_answer', {'characters': LIMITS.answer_characters, 'astral': True}
    )
    assert not astral['isError']
    assert len(answered(astral)) == LIMITS.answer_characters // 2
    over = bridge.call(
        'sized_answer', {'characters': LIMITS.answer_characters + 2, 'astral': True}
    )
    assert code_of(over) == OUTPUT_TRUNCATED


def test_a_paged_answer_passes_through_untouched(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The division of labour the contract asks for: the service pages, WFC
    bounds. Nothing is summarized, rewritten or cached here."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    page = bridge.call(
        'sized_answer',
        {'characters': LIMITS.answer_characters * 2, 'page_characters': 1000, 'page': 3},
    )
    assert not page['isError']
    assert len(answered(page)) == 1000


def test_the_budget_is_recorded_once_and_the_later_refusals_counted(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """MD-13's shape: one ``budget_exhausted`` line, the later refusals
    counted, so a spent budget cannot grow the log without bound."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log, limits=replace(LIMITS, calls_per_hop=2))
    for _ in range(2):
        assert code_of(bridge.call('fixed_text')) is None
    for _ in range(3):
        assert code_of(bridge.call('fixed_text')) == BUDGET_EXHAUSTED
    assert len(log.lines('budget_exhausted')) == 1
    facts = bridge.stop()
    assert facts['calls'] == 2
    assert facts['calls_by_class'][BUDGET_EXHAUSTED] == 3
    assert facts['refused_after_budget'] == 2


def test_the_answered_byte_budget_is_enforced_too(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log, limits=replace(LIMITS, answered_bytes_per_hop=1000))
    assert code_of(bridge.call('sized_answer', {'characters': 2000})) is None
    assert code_of(bridge.call('fixed_text')) == BUDGET_EXHAUSTED


def test_a_declaration_cannot_raise_the_per_call_time_past_the_maximum(
    service: ReferenceServerHandle,
) -> None:
    """SC-22: the per-call time is the one bound a declaration may set, within
    a hard maximum. The figure of the maximum is the declaration slice's to
    confirm (CQ-6); that it is enforced is this slice's."""
    assert declaration_for(service, call_seconds=LIMITS.call_seconds_maximum)
    with pytest.raises(ValueError):
        declaration_for(service, call_seconds=LIMITS.call_seconds_maximum + 1)
    with pytest.raises(ValueError):
        declaration_for(service, call_seconds=0)


def test_a_service_name_that_could_not_be_exposed_is_refused(
    service: ReferenceServerHandle,
) -> None:
    """The shape only: which names WFC *reserves* is a plan-time refusal of
    the declaration slice, not of the core."""
    for name in ('', 'Upper', 'with-dash', 'x' * 40):
        with pytest.raises(ValueError):
            declaration_for(service, name=name)
    with pytest.raises(ValueError):
        declaration_for(service, tools=())
    with pytest.raises(ValueError):
        declaration_for(service, tools=('echo', 'echo'))


# --------------------------------------------------------------------------
# Correlation
# --------------------------------------------------------------------------


def test_the_correlation_identifier_is_in_the_call_line_and_the_services_record(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """GL-13's offline twin (SC-30 to SC-32): the identifier WFC sends is in
    the call log and in the service's own record, it carries no content of the
    call and no credential, and the mapping to Run, Hop and invocation stays
    in WFC's log, where the identity of every line already is."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    identifiers = iter(('corr-0001', 'corr-0002'))
    bridge = started(service, log, correlation_factory=lambda: next(identifiers))
    answer = bridge.call('correlation_probe')
    line = log.lines('call')[-1]
    assert line['correlation_id'] == 'corr-0001'
    assert 'corr-0001' in answered(answer)
    recorded = [entry for entry in service.recorded_calls() if entry['event'] == 'call']
    assert recorded[-1]['correlation_id'] == 'corr-0001'
    # SC-29: the service's own request identifier, recorded beside it.
    assert line['request_id'] == recorded[-1]['request_id']
    # The identity of the line is WFC's, the identifier carries none of it.
    assert line['run'] == IDENTITY['run']
    assert IDENTITY['run'] not in line['correlation_id']


def test_correlation_can_be_switched_off_and_nothing_depends_on_it(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log, correlation=False)
    assert not bridge.call('correlation_probe')['isError']
    assert log.lines('call')[-1]['correlation_id'] is None
    recorded = [entry for entry in service.recorded_calls() if entry['event'] == 'call']
    assert recorded[-1]['correlation_id'] is None


def test_an_identifier_outside_the_contracts_bound_is_not_sent(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """SC-30 bounds the identifier's length and alphabet. Correlation is
    optional, so an identifier that would break the rule is simply not sent;
    the call is answered as without one."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log, correlation_factory=lambda: 'spaces are not allowed')
    assert not bridge.call('correlation_probe')['isError']
    assert log.lines('call')[-1]['correlation_id'] is None
    long = _Log(tmp_path / 'long.jsonl')
    bridge = started(
        service,
        long,
        correlation_factory=lambda: 'x' * (LIMITS.correlation_characters + 1),
    )
    assert not bridge.call('correlation_probe')['isError']
    assert long.lines('call')[-1]['correlation_id'] is None


def test_the_default_identifier_is_opaque_and_within_the_bound() -> None:
    first = mcp_bridge._default_correlation()
    second = mcp_bridge._default_correlation()
    assert first != second
    for identifier in (first, second):
        assert len(identifier) <= LIMITS.correlation_characters
        assert re.match(r'\A[A-Za-z0-9._-]+\Z', identifier)


# --------------------------------------------------------------------------
# The credential, in no output of any test
# --------------------------------------------------------------------------


def test_a_planted_token_appears_in_no_line_diagnostic_error_text_or_output(
    tmp_path: Path,
) -> None:
    """MS-2 and GM-R5, searched rather than asserted in the abstract: one
    planted token, every path of the bridge exercised, and then everything
    this Run could show a human searched for it -- the whole call log, every
    answer and refusal the agent would see, every diagnostic, every exception,
    the representation of every object involved, the service's own record and
    whatever was written to standard output or standard error."""
    planted = 'planted-bridge-credential-003f'
    handle = start_reference_server(read_token=planted)
    texts: list[str] = []
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            log = _Log(tmp_path / 'external-mcp.jsonl')
            credential = Credential(planted)
            bridge = ServiceBridge(
                declaration_for(handle, log_arguments=True), credential, log.log
            )
            start = bridge.start()
            texts.extend([repr(start), repr(bridge), repr(credential), repr(bridge.surface)])
            # One call of every kind the bridge can answer.
            for tool, arguments in (
                ('fixed_text', {}),
                ('echo', {'text': 'an argument'}),
                ('fail', {'reason_code': 'policy_refused'}),
                ('non_text_content', {}),
                (NOT_OFFERED, {}),
                ('sized_answer', {'characters': LIMITS.answer_characters + 1}),
                ('wait', {'seconds': 0}),
                ('correlation_probe', {}),
                ('versions', {}),
                ('drop_session', {'after_calls': 0}),
                ('fixed_text', {}),
            ):
                texts.append(answered(bridge.call(tool, arguments)))
            texts.append(json.dumps(bridge.stop()))
            # And the failure paths of the client, whose details are the one
            # place a service's answer could have been copied into a record.
            for token in (planted, UNKNOWN_TOKEN):
                broken = ServiceBridge(
                    declaration_for(handle, address='http://127.0.0.1:1/mcp'),
                    Credential(token),
                    log.log,
                )
                texts.append(repr(broken.start()))
            try:
                raise ValueError(repr(credential))
            except ValueError as error:
                texts.append(str(error))
    finally:
        handle.stop()
    texts.extend([log.text(), json.dumps(handle.recorded_calls()), out.getvalue(), err.getvalue()])
    # The planted *value* of a tool answer is reachable through the bridged
    # tool -- that is the live qualification's point -- so the credential is
    # planted apart from it; here only the credential is searched for.
    leaked = [text for text in texts if planted in text]
    assert not leaked, f'the token leaked into {len(leaked)} place(s)'
    assert log.lines('call')
    assert 'Bearer' not in log.text()
    assert 'authorization' not in log.text().lower()


def test_the_planted_value_of_a_tool_answer_is_not_mistaken_for_the_credential(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The counterpart of the test above: what the *service* answers does
    reach the agent (that is what a bridged tool is for) and still never
    reaches the call log, which holds the digest alone (MD-12, SC-27)."""
    service.configure(planted_value='planted-answer-value-0007')
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    assert 'planted-answer-value-0007' in answered(bridge.call('fixed_text'))
    assert 'planted-answer-value-0007' not in log.text()


# --------------------------------------------------------------------------
# Nothing service-specific (GM-R14)
# --------------------------------------------------------------------------


def test_the_bridge_names_no_service_no_tool_and_no_provider_of_one() -> None:
    """GM-R14: the mechanism contains no logic specific to one service. The
    guard reads the two modules' source, because a branch that no test takes
    would not show up otherwise.

    It looks where service-specific logic would have to be -- a *name*: a
    string the code compares with or looks up, or an identifier it defines or
    reads. Prose is not searched, because several of the reference server's
    tools are ordinary English words ("fail", "wait") that any sentence about
    failing or waiting contains; a branch on one of them cannot hide in a
    sentence.
    """
    forbidden = set(ALLOWED) | {
        'restricted_text',
        'filler_tool_00',
        'knowledge',
        'sonar',
        'epub',
        'describe',
        'find_documents',
        'get_document',
        'search_passages',
        'resolve_reference',
        'run_program',
    }
    for module in (mcp_bridge, mcp_bridge_client):
        path = Path(module.__file__)
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                names.add(node.value)
            elif isinstance(node, ast.Name):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                names.add(node.attr)
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.keyword) and node.arg:
                names.add(node.arg)
        collisions = sorted(names & forbidden)
        assert not collisions, f'{path.name} names {collisions}'
        # And no service of the planning is named at all, in prose either.
        lowered = path.read_text(encoding='utf-8').lower()
        for service_name in ('knowledge service', 'sonarqube', 'sonar'):
            assert service_name not in lowered, f'{path.name} names {service_name}'


def test_the_bridge_knows_no_tool_by_meaning(
    service: ReferenceServerHandle, tmp_path: Path
) -> None:
    """The behavioural half of GM-R14: every declared tool is handled by the
    same path. Two tools whose answers differ in every way a service could
    make them differ are logged and answered by the same rules."""
    log = _Log(tmp_path / 'external-mcp.jsonl')
    bridge = started(service, log)
    for tool, arguments in (('fixed_text', {}), ('versions', {}), ('references', {})):
        result = bridge.call(tool, arguments)
        assert not result['isError']
        line = log.lines('call')[-1]
        assert line['tool'] == tool
        assert line['outcome'] == OK
        assert line['code'] is None
        assert set(line) == set(log.lines('call')[0])
