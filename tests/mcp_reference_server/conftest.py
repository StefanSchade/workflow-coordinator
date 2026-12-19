"""Fixtures of the reference server and of the conformance target.

Each test gets its own server instance on an ephemeral loopback port and the
instance is stopped in the fixture's teardown, so no test leaves a listening
socket, a thread or a process behind. Nothing here reads the clock, draws a
random value or depends on a port being free.

In another repository (SC-38) this file is the only one a service replaces:
it writes its own `ConformanceTarget` for its own server and keeps
``test_conformance_cases.py`` and ``mcp_client.py`` unchanged.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from conformance_target import ConformanceTarget
from mcp_client import McpClient
from reference_contract import (
    CONTRACT_VERSION,
    EXECUTION_LIMIT_SECONDS,
    MAX_ANSWER_CHARACTERS,
    MAX_CORRELATION_CHARACTERS,
    MAX_DESCRIPTION_CHARACTERS,
    MAX_REFERENCE_CHARACTERS,
    MAX_REFERENCE_STRINGS,
    MAX_SCHEMA_BYTES,
    MAX_SERVICE_IDENTIFIER_CHARACTERS,
    MAX_TOOL_NAME_CHARACTERS,
    MAX_TOOLS,
    PROTOCOL_VERSIONS,
    UNKNOWN_TOKEN,
)
from reference_server import ReferenceServerHandle, start_reference_server

#: A protocol version the server does not support, for CC-1's refusal. It is
#: deliberately not one of the versions a later minor revision might add.
UNSUPPORTED_PROTOCOL_VERSION = '1999-01-01'


@pytest.fixture
def reference_server() -> Iterator[ReferenceServerHandle]:
    """One started reference server, stopped again whatever the test does."""
    handle = start_reference_server()
    try:
        assert handle.host == '127.0.0.1'
        yield handle
    finally:
        handle.stop()


@pytest.fixture
def conformance_target(reference_server: ReferenceServerHandle) -> ConformanceTarget:
    """The reference server as the conformance cases address it.

    A service adopting the cases returns its own target here.
    """
    return ConformanceTarget(
        url=reference_server.url,
        token=reference_server.read_token,
        unknown_token=UNKNOWN_TOKEN,
        protocol_versions=PROTOCOL_VERSIONS,
        unsupported_protocol_version=UNSUPPORTED_PROTOCOL_VERSION,
        stable_tool='fixed_text',
        failing_tool='fail',
        failing_arguments={'reason_code': 'policy_refused', 'message': 'refused on request'},
        failing_reason_code='policy_refused',
        paging_tool='sized_answer',
        paging_arguments={
            'characters': MAX_ANSWER_CHARACTERS * 2 + 10,
            'page_characters': MAX_ANSWER_CHARACTERS,
        },
        answer_character_bound=MAX_ANSWER_CHARACTERS,
        long_running_tool='wait',
        long_running_arguments={'seconds': 0.01},
        execution_limit_seconds=EXECUTION_LIMIT_SECONDS,
        correlation_tool='correlation_probe',
        correlation_reports_identifier=True,
        references_tool='references',
        references_arguments={'count': 3, 'length': 24},
        provides_service_identifier=True,
        provides_contract_version=True,
        scoped_tool='restricted_text',
        secret_values=(
            reference_server.read_token,
            reference_server.scoped_token,
            reference_server.control_token,
        ),
        max_tool_name_characters=MAX_TOOL_NAME_CHARACTERS,
        max_tools=MAX_TOOLS,
        max_description_characters=MAX_DESCRIPTION_CHARACTERS,
        max_schema_bytes=MAX_SCHEMA_BYTES,
        max_reference_strings=MAX_REFERENCE_STRINGS,
        max_reference_characters=MAX_REFERENCE_CHARACTERS,
        max_service_identifier_characters=MAX_SERVICE_IDENTIFIER_CHARACTERS,
        max_correlation_characters=MAX_CORRELATION_CHARACTERS,
        non_text_tool='non_text_content',
        stateful_tools=('change_surface', 'drop_session', 'always_fail'),
    )


@pytest.fixture
def contract_version() -> str:
    """The contract version the cases are written against."""
    return CONTRACT_VERSION


@pytest.fixture
def client(conformance_target: ConformanceTarget) -> McpClient:
    """A client that has not opened a session yet."""
    return McpClient(url=conformance_target.url, token=conformance_target.token)
