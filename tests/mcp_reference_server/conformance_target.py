"""What the conformance cases need to know about the service under test.

The cases of ``shared-integration-contract.adoc#conformance`` are written
once and must be runnable by any service in its own repository, without WFC
(SC-38). The contract describes no tool by name and gives no tool a meaning,
so the cases cannot name tools either: a service says here which of its own
tools plays each part, and which of the contract's optional members it
provides. Everything else in the cases is the contract.

A service adopting the cases copies this directory, writes one
`ConformanceTarget` for its own server in its own ``conftest.py``, and runs
the same ``test_conformance_cases.py``. Nothing else of this repository is
needed: the cases import the standard library, pytest, this module and
`mcp_client`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ConformanceTarget:
    """One service under test, as the conformance cases address it."""

    #: The MCP endpoint, for example ``http://127.0.0.1:38491/mcp``.
    url: str
    #: The credential the client presents; the agent-facing read-only one.
    token: str
    #: A token the service does not know, for the missing-authentication case.
    unknown_token: str
    #: The protocol versions the service claims (SC-2); each is initialized.
    protocol_versions: Sequence[str]
    #: A version the service does not support, which must be refused.
    unsupported_protocol_version: str

    #: A tool that answers the same way on every call, with no argument.
    stable_tool: str
    #: The arguments `stable_tool` needs, if any.
    stable_arguments: Mapping[str, Any] = field(default_factory=dict)

    #: A tool that fails with a reason code when asked to (CC-5), and the
    #: arguments that ask for it, plus the code they ask for.
    failing_tool: str | None = None
    failing_arguments: Mapping[str, Any] = field(default_factory=dict)
    failing_reason_code: str | None = None

    #: A tool that answers in pages, the arguments for one page and the
    #: bound the page must respect, in UTF-16 code units (CC-6, SC-19).
    paging_tool: str | None = None
    paging_arguments: Mapping[str, Any] = field(default_factory=dict)
    answer_character_bound: int = 32000

    #: A tool that runs long and the service's own documented execution
    #: limit in seconds, which must be below the client's per-call time
    #: (CC-7, SC-22).
    long_running_tool: str | None = None
    long_running_arguments: Mapping[str, Any] = field(default_factory=dict)
    execution_limit_seconds: float | None = None
    client_call_seconds: float = 30.0

    #: A tool whose answer does not depend on the correlation identifier
    #: (CC-8) and, optionally, one that reports the identifier it received.
    correlation_tool: str | None = None
    correlation_arguments: Mapping[str, Any] = field(default_factory=dict)
    correlation_reports_identifier: bool = False

    #: Optional members of CC-9, each checked only if the service provides
    #: it: reference strings (SC-28), the service's own identifier (SC-29)
    #: and the contract version at initialization (SC-34).
    references_tool: str | None = None
    references_arguments: Mapping[str, Any] = field(default_factory=dict)
    provides_service_identifier: bool = False
    provides_contract_version: bool = False

    #: A tool only a credential with a further permission may call, for the
    #: insufficient-authorization half of CC-3.
    scoped_tool: str | None = None
    scoped_arguments: Mapping[str, Any] = field(default_factory=dict)

    #: Values that must appear in no answer at all (CC-3): every credential
    #: the harness holds.
    secret_values: Sequence[str] = ()

    #: The bounds of SC-6 and SC-23 the surface is checked against. They are
    #: "(value open)" in draft 1.0-draft.1; these defaults are the figures
    #: the reference server of GM-S2 fixes for CQ-6. Every character bound
    #: counts UTF-16 code units.
    max_tool_name_characters: int = 48
    max_tools: int = 24
    max_description_characters: int = 1000
    max_schema_bytes: int = 8192
    max_reference_strings: int = 50
    max_reference_characters: int = 200
    max_service_identifier_characters: int = 128
    max_correlation_characters: int = 64

    #: Methods the client does not use and a service must not require
    #: (CC-10, SC-3). Each is called and must be refused, not served.
    unused_methods: Sequence[str] = (
        'resources/list',
        'resources/templates/list',
        'prompts/list',
    )
    #: Tools that change the service's own behaviour. A conformance case
    #: never calls one by itself: the cases must not depend on the order
    #: they run in, and a case that switched a service's mode would.
    stateful_tools: Sequence[str] = ()
    #: Optional: a tool that answers with non-text content only, the form
    #: the client does not carry (SC-4). A service that has none is not
    #: checked for it; a service that has one must not need it answered.
    non_text_tool: str | None = None
    non_text_arguments: Mapping[str, Any] = field(default_factory=dict)
