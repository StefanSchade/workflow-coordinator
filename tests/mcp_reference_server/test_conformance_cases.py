"""The conformance cases CC-1 to CC-10 of the WFC MCP service contract.

Source of the cases: ``shared-integration-contract.adoc#conformance`` at
draft ``1.0-draft.1``, reviewed in ``gm-s0-record.adoc#contract-review``.
One test function per case, named for it, with the rules it checks in its
docstring. Where a case cannot be checked as the contract is written, the
test says so in its docstring and checks what the contract does state; the
proposal that would make it checkable is recorded in the owning backlog
record ``FTR-WFC-MCP-REFERENCE-SERVER-AND-LIVE-QUALIFICATION.adoc``.

This file is written to be run by *any* service in its own repository,
without WFC (SC-38). It imports the standard library, pytest, the harness
client and the `ConformanceTarget` its ``conftest.py`` supplies -- nothing
of WFC, nothing of the reference server, and no marker of this repository's
own test suite. A service adopting the cases replaces only the fixture.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from conformance_target import ConformanceTarget
from mcp_client import Exchange, McpClient

#: The place and name of the correlation identifier, as the GM-S0 contract
#: review settled them for GM-Q-4: the metadata member of the ``tools/call``
#: request, under a name prefixed with the contract. The exact spelling is
#: open (CQ-3); a service with another one changes this line.
CORRELATION_MEMBER = 'wfc-mcp-service-contract/correlation-id'

#: The counting unit of every character bound of the contract: a UTF-16
#: code unit. Repeated here rather than imported, because this file must
#: stand alone in another repository.
def utf16_units(text: str) -> int:
    return len(text.encode('utf-16-le')) // 2


#: SC-6: tool names are lower-case ASCII letters, digits and ``_``, and
#: start with a letter.
def valid_tool_name(name: str, bound: int) -> bool:
    return (
        bool(name)
        and name[0].isascii()
        and name[0].islower()
        and name[0].isalpha()
        and all(character.isascii() and (character.islower() or character.isdigit()
                                         or character == '_') for character in name)
        and utf16_units(name) <= bound
    )


def assert_no_secret(exchange: Exchange, target: ConformanceTarget) -> None:
    """SC-13: no credential appears in any answer, header or error text."""
    haystacks = [exchange.body, json.dumps(exchange.headers)]
    for secret in target.secret_values:
        for haystack in haystacks:
            assert secret not in haystack, 'a credential appeared in an answer'


def open_session(target: ConformanceTarget, protocol_version: str | None = None) -> McpClient:
    client = McpClient(url=target.url, token=target.token)
    exchange = client.open_session(protocol_version or target.protocol_versions[0])
    assert exchange.status == 200, exchange.body
    return client


def tool_entries(client: McpClient) -> Sequence[Mapping[str, Any]]:
    exchange = client.tools_list()
    assert exchange.status == 200, exchange.body
    tools = exchange.result['tools']
    assert isinstance(tools, list)
    return tools


# --------------------------------------------------------------------------
# CC-1
# --------------------------------------------------------------------------


def test_cc_1_initialize_each_version_identity_and_refusal(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-1 (SC-2, SC-8): ``initialize`` with each supported protocol version;
    server name and version present; an unsupported version refused.

    SC-8 obliges the service to *report* a name and a version. GM-S0 part B
    observed a real server reporting an *empty* version, which the rule does
    not forbid; the case therefore requires both members to be present and
    the name to be non-empty, and records the version as reported.
    """
    target = conformance_target
    assert target.protocol_versions, 'a service claims at least one protocol version (SC-2)'
    for version in target.protocol_versions:
        client = McpClient(url=target.url, token=target.token)
        exchange = client.initialize(version)
        assert exchange.status == 200, exchange.body
        result = exchange.result
        assert result['protocolVersion'] == version
        server_info = result['serverInfo']
        assert isinstance(server_info.get('name'), str) and server_info['name']
        assert isinstance(server_info.get('version'), str)
        assert_no_secret(exchange, target)
        client.initialized()

    refused = McpClient(url=target.url, token=target.token)
    exchange = refused.initialize(target.unsupported_protocol_version)
    assert 'result' not in (exchange.message or {}), (
        'an unsupported protocol version must be refused, not negotiated away'
    )
    assert exchange.message is not None and 'error' in exchange.message, exchange.body
    assert_no_secret(exchange, target)


# --------------------------------------------------------------------------
# CC-2
# --------------------------------------------------------------------------


def test_cc_2_tool_surface_complete_named_and_bounded(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-2 (SC-6, SC-9, SC-23): ``tools/list`` returns name, description and
    schema for every tool; the names match SC-6; the surface is within SC-23.

    The SC-23 figures are "(value open)" in draft ``1.0-draft.1``; the case
    takes them from the target, which is why slice GM-S2 fixes them from
    this server (CQ-6).
    """
    target = conformance_target
    client = open_session(target)
    tools = tool_entries(client)
    assert tools, 'a service offers at least one tool to its credential'
    assert len(tools) <= target.max_tools
    names = set()
    for tool in tools:
        name = tool['name']
        assert valid_tool_name(name, target.max_tool_name_characters), name
        assert name not in names, f'duplicate tool name {name}'
        names.add(name)
        description = tool['description']
        assert isinstance(description, str) and description.strip()
        assert utf16_units(description) <= target.max_description_characters
        schema = tool['inputSchema']
        assert isinstance(schema, dict) and schema.get('type') == 'object'
        encoded = json.dumps(schema, ensure_ascii=False).encode('utf-8')
        assert len(encoded) <= target.max_schema_bytes
    assert target.stable_tool in names
    assert_no_secret(client.tools_list(), target)


# --------------------------------------------------------------------------
# CC-3
# --------------------------------------------------------------------------


def test_cc_3_missing_unknown_and_insufficient_credentials(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-3 (SC-12, SC-13, SC-17): a call without a token and with an unknown
    token gets the HTTP status for missing authentication; a valid token
    without the permission gets the status for insufficient authorization;
    no token appears in any response.

    SC-17 names the statuses by description, not by number. GM-S0 part B
    observed 401 and 403 from a kit-built server, so the case asserts the
    classes 401 and 403 and records that the contract's wording leaves the
    numbers open; the proposal to name them is in the owning record.
    """
    target = conformance_target
    client = open_session(target)

    without = client.tools_list(token=None)
    assert without.status == 401, without.body
    assert_no_secret(without, target)

    unknown = client.tools_list(token=target.unknown_token)
    assert unknown.status == 401, unknown.body
    assert_no_secret(unknown, target)

    if target.scoped_tool is None:
        pytest.skip('the service offers no tool that needs a further permission')
    insufficient = client.tools_call(target.scoped_tool, target.scoped_arguments)
    assert insufficient.status == 403, insufficient.body
    assert_no_secret(insufficient, target)
    # SC-9: a tool the credential may not call is not listed for it either.
    listed = {tool['name'] for tool in tool_entries(client)}
    assert target.scoped_tool not in listed


def test_cc_3_no_credential_in_any_answer(conformance_target: ConformanceTarget) -> None:
    """CC-3 (SC-13), the second half, over a representative set of answers."""
    target = conformance_target
    client = open_session(target)
    exchanges = [
        client.initialize(target.protocol_versions[0]),
        client.initialized(),
        client.ping(),
        client.tools_list(),
        client.tools_call(target.stable_tool, target.stable_arguments),
        client.tools_call('a_tool_that_does_not_exist', {}),
        client.tools_list(token=None),
        client.tools_list(token=target.unknown_token),
    ]
    if target.failing_tool is not None:
        exchanges.append(client.tools_call(target.failing_tool, target.failing_arguments))
    for exchange in exchanges:
        assert_no_secret(exchange, target)


# --------------------------------------------------------------------------
# CC-4
# --------------------------------------------------------------------------


def test_cc_4_a_new_session_answers_as_the_first(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-4 (SC-5): a call in a new session answers as in the first one."""
    target = conformance_target
    first = open_session(target)
    first_answer = first.tools_call(target.stable_tool, target.stable_arguments)
    assert first_answer.status == 200, first_answer.body
    assert not first_answer.is_tool_error
    first_text = first_answer.text()
    first_tools = [tool['name'] for tool in tool_entries(first)]

    second = open_session(target)
    second_answer = second.tools_call(target.stable_tool, target.stable_arguments)
    assert second_answer.status == 200, second_answer.body
    assert not second_answer.is_tool_error
    assert second_answer.text() == first_text
    assert [tool['name'] for tool in tool_entries(second)] == first_tools


# --------------------------------------------------------------------------
# CC-5
# --------------------------------------------------------------------------


def test_cc_5_a_refused_call_is_a_coded_tool_error(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-5 (SC-24, SC-25): a refused call is a tool result marked as an
    error whose text begins with a reason code and a colon.

    The unknown tool is checked with it: GM-S0 part B observed a kit-built
    server answering it as a tool error rather than through the protocol
    error channel, and SC-24 admits either reading, so the case requires
    only that *whatever* arrives is a coded tool error or a protocol error,
    never a successful result.
    """
    target = conformance_target
    if target.failing_tool is None:
        pytest.skip('the service offers no tool that fails on request')
    client = open_session(target)
    exchange = client.tools_call(target.failing_tool, target.failing_arguments)
    assert exchange.status == 200, exchange.body
    assert exchange.is_tool_error
    text = exchange.text()
    code, separator, explanation = text.partition(':')
    assert separator == ':', f'the error text carries no reason code: {text!r}'
    assert code and code == code.lower() and ' ' not in code
    assert explanation.strip()
    if target.failing_reason_code is not None:
        assert code == target.failing_reason_code
    assert_no_secret(exchange, target)

    unknown = client.tools_call('a_tool_that_does_not_exist', {})
    message = unknown.message or {}
    if 'result' in message:
        assert unknown.is_tool_error
        assert ':' in unknown.text()
    else:
        assert 'error' in message, unknown.body


# --------------------------------------------------------------------------
# CC-6
# --------------------------------------------------------------------------


def test_cc_6_answers_stay_within_the_bound_or_page(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-6 (SC-19): answers to representative calls stay within the answer
    bound, or page.

    The bound counts characters without naming the unit in draft
    ``1.0-draft.1`` (GM-S0 review, R-3). The case counts UTF-16 code units,
    the unit WFC's own servers count in, and the owning record carries the
    proposal to name it in the rule.
    """
    target = conformance_target
    client = open_session(target)
    for tool in {target.stable_tool, target.correlation_tool, target.references_tool} - {None}:
        exchange = client.tools_call(tool, {})
        if exchange.status != 200 or exchange.is_tool_error:
            continue
        assert utf16_units(exchange.text()) <= target.answer_character_bound

    if target.paging_tool is None:
        pytest.skip('the service offers no paging tool')
    exchange = client.tools_call(target.paging_tool, target.paging_arguments)
    assert exchange.status == 200, exchange.body
    assert not exchange.is_tool_error
    first_page = exchange.text()
    assert utf16_units(first_page) <= target.answer_character_bound
    structured = exchange.result.get('structuredContent') or {}
    assert structured.get('paged') is True, 'a paging answer says that it is one'
    assert structured.get('pages', 0) > 1
    assert structured.get('next_page') == 1
    # Walking the pages reaches the end and every page respects the bound.
    seen = utf16_units(first_page)
    page = structured['next_page']
    while page is not None:
        arguments = dict(target.paging_arguments)
        arguments['page'] = page
        following = client.tools_call(target.paging_tool, arguments)
        assert following.status == 200, following.body
        assert not following.is_tool_error
        assert utf16_units(following.text()) <= target.answer_character_bound
        seen += utf16_units(following.text())
        page = (following.result.get('structuredContent') or {}).get('next_page')
    assert seen == structured.get('total_characters', seen)


# --------------------------------------------------------------------------
# CC-7
# --------------------------------------------------------------------------


def test_cc_7_long_running_tool_ends_within_its_documented_limit(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-7 (SC-22): a long-running tool ends within its documented limit,
    below the per-call time.

    The case does not wait out a real limit -- that would make the suite
    slow and its timing a source of flakiness. It checks the three things
    the rule states: the service's documented limit is below the client's
    per-call time; a call within the limit is answered; and a call *above*
    the limit is refused with a reason code rather than delayed past it
    (SC-22's last sentence and the bounds section's "never by delaying an
    answer").
    """
    target = conformance_target
    if target.long_running_tool is None or target.execution_limit_seconds is None:
        pytest.skip('the service documents no execution limit')
    assert target.execution_limit_seconds < target.client_call_seconds

    client = open_session(target)
    description = next(
        tool['description']
        for tool in tool_entries(client)
        if tool['name'] == target.long_running_tool
    )
    assert 'limit' in description.lower(), 'SC-22 asks a service to document its limit'

    started = time.monotonic()
    exchange = client.tools_call(target.long_running_tool, target.long_running_arguments)
    elapsed = time.monotonic() - started
    assert exchange.status == 200, exchange.body
    assert not exchange.is_tool_error
    assert elapsed < target.client_call_seconds

    arguments = dict(target.long_running_arguments)
    arguments['seconds'] = target.execution_limit_seconds + 1
    started = time.monotonic()
    refused = client.tools_call(target.long_running_tool, arguments)
    elapsed = time.monotonic() - started
    assert refused.status == 200, refused.body
    assert refused.is_tool_error
    assert ':' in refused.text()
    assert elapsed < target.execution_limit_seconds + 1, (
        'a request above the limit is refused, not delayed past it'
    )


# --------------------------------------------------------------------------
# CC-8
# --------------------------------------------------------------------------


def test_cc_8_a_correlation_identifier_changes_no_answer(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-8 (SC-30, SC-31): a request carrying a correlation identifier is
    answered as without it.

    The member is ``params._meta`` under the contract-prefixed name settled
    by the GM-S0 review for GM-Q-4; its exact spelling is open (CQ-3), so
    the case takes it from the target's own place. A service that does not
    support correlation must ignore the member and must not refuse the
    call: that is what the comparison checks.
    """
    target = conformance_target
    client = open_session(target)
    tool = target.correlation_tool or target.stable_tool
    arguments = dict(target.correlation_arguments if target.correlation_tool else
                     target.stable_arguments)

    plain = client.tools_call(tool, arguments)
    assert plain.status == 200, plain.body
    assert not plain.is_tool_error

    identifier = 'wfc-conformance-cc8.0001'
    assert len(identifier) <= target.max_correlation_characters
    carried = client.tools_call(
        tool, arguments, meta={CORRELATION_MEMBER: identifier}
    )
    assert carried.status == 200, carried.body
    assert not carried.is_tool_error
    assert_no_secret(carried, target)

    if target.correlation_reports_identifier:
        # A service that records what it received says so, which settles the
        # service side of SC-31 that GM-S0 part B could not observe.
        assert identifier in carried.text()
        structured = carried.result.get('structuredContent') or {}
        assert structured.get('correlation_id') == identifier
        assert structured.get('correlation_valid') is True
        assert (plain.result.get('structuredContent') or {}).get('correlation_id') is None
    else:
        assert carried.text() == plain.text()

    # SC-31: an identifier outside the contract's bound is still no reason
    # to refuse the call.
    tolerated = client.tools_call(
        tool, arguments, meta={CORRELATION_MEMBER: 'x' * (target.max_correlation_characters + 1)}
    )
    assert tolerated.status == 200, tolerated.body
    assert not tolerated.is_tool_error



# --------------------------------------------------------------------------
# CC-9
# --------------------------------------------------------------------------


def test_cc_9_optional_members_are_in_place_and_bounded(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-9 (SC-28, SC-29, SC-34): if provided -- reference strings, the
    service's own identifier and the contract version -- in the documented
    places and within their bounds.

    *The places are open in draft ``1.0-draft.1``* (CQ-2, CQ-3): SC-28 names
    a member ``references`` "in the structured form of the result", SC-29
    "the result's metadata" and SC-34 a member ``contract`` of "the server's
    metadata" while CQ-3 asks for contract-prefixed names. The case
    therefore checks each member where this target documents it and accepts
    either spelling for the contract version; the proposal that closes the
    ambiguity is in the owning record.
    """
    target = conformance_target
    client = McpClient(url=target.url, token=target.token)
    initialize = client.initialize(target.protocol_versions[0])
    client.initialized()

    if target.provides_contract_version:
        server_info = initialize.result['serverInfo']
        metadata = server_info.get('_meta') or {}
        reported = metadata.get('contract') or metadata.get(
            'wfc-mcp-service-contract/contract'
        )
        assert isinstance(reported, str) and reported.startswith('wfc-mcp-service-contract/'), (
            f'SC-34 asks for wfc-mcp-service-contract/<version>, got {reported!r}'
        )

    if target.provides_service_identifier:
        exchange = client.tools_call(target.stable_tool, target.stable_arguments)
        assert exchange.status == 200, exchange.body
        metadata = exchange.result.get('_meta') or {}
        identifiers = [value for value in metadata.values() if isinstance(value, str)]
        assert identifiers, 'SC-29 puts the identifier in the result metadata'
        for identifier in identifiers:
            assert utf16_units(identifier) <= target.max_service_identifier_characters
        assert_no_secret(exchange, target)

    if target.references_tool is not None:
        exchange = client.tools_call(target.references_tool, target.references_arguments)
        assert exchange.status == 200, exchange.body
        assert not exchange.is_tool_error
        structured = exchange.result.get('structuredContent') or {}
        references = structured.get('references')
        assert isinstance(references, list), 'SC-28 puts them in the structured result'
        assert len(references) <= target.max_reference_strings
        for reference in references:
            assert isinstance(reference, str)
            assert utf16_units(reference) <= target.max_reference_characters
        assert_no_secret(exchange, target)


# --------------------------------------------------------------------------
# CC-10
# --------------------------------------------------------------------------


def test_cc_10_nothing_relies_on_what_the_client_does_not_use(
    conformance_target: ConformanceTarget,
) -> None:
    """CC-10 (SC-1, SC-3, SC-4): no result relies on resources, prompts,
    server-initiated messages or non-text content.

    What a service *must not require* can be checked; what it never sends
    can only be checked for the exchanges the case makes. The case
    therefore: calls every method the client does not use and requires each
    to be refused rather than served; reads every answer as exactly one
    message, so nothing arrives on a server-initiated stream; requires every
    ordinary tool answer to carry text; and, where a service deliberately
    offers a non-text tool as a counterexample, requires that the rest of
    the surface does not depend on it.
    """
    target = conformance_target
    client = open_session(target)

    for method in target.unused_methods:
        exchange = client.request(method, {})
        message = exchange.message or {}
        assert 'result' not in message, (
            f'{method} is answered, so a service could come to rely on it (SC-3)'
        )
        assert exchange.status != 200 or 'error' in message, exchange.body

    # SC-1: one request, exactly one answer message. `Exchange.message` is
    # parsed by a reader that refuses anything but a single message, in
    # either the JSON or the single-message event-stream form.
    answer = client.tools_call(target.stable_tool, target.stable_arguments)
    assert answer.status == 200, answer.body
    assert answer.message is not None and 'result' in answer.message
    assert answer.text()

    # SC-4: every tool of the surface except a deliberate counterexample
    # answers with text content.
    for tool in tool_entries(client):
        name = tool['name']
        skipped = {target.non_text_tool, target.failing_tool, target.long_running_tool}
        if name in skipped or name in target.stateful_tools:
            continue
        if (tool['inputSchema'].get('required') or []) and name != target.stable_tool:
            continue
        exchange = client.tools_call(name, {})
        if exchange.status != 200 or exchange.is_tool_error:
            continue
        assert exchange.text(), f'{name} answered without text content'

    if target.non_text_tool is not None:
        exchange = client.tools_call(target.non_text_tool, target.non_text_arguments)
        assert exchange.status == 200, exchange.body
        kinds = {item.get('type') for item in exchange.result.get('content', [])}
        assert 'text' not in kinds, 'the counterexample is the case the client must refuse'
