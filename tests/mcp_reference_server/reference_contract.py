"""The fixed values of the reference MCP server and of the contract.

One place for what the conformance cases, the server and the harness all
have to agree on: the identity it reports, the protocol versions it covers,
the metadata members the contract names, and the values the contract marks
*(value open)* and slice GM-S2 fixes from this server (CQ-6). The owning
record ``FTR-WFC-MCP-REFERENCE-SERVER-AND-LIVE-QUALIFICATION.adoc`` carries
them as proposals to the contract, which this slice may not change.

Nothing here does anything; it is read by ``reference_tools`` and
``reference_server`` and by the tests, and imports nothing of its own
beyond ``re``.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------------
# Identity, protocol and the contract's metadata members
# --------------------------------------------------------------------------

CONTRACT = 'wfc-mcp-service-contract'
CONTRACT_VERSION = '1.0-draft.1'
SERVER_NAME = 'wfc-mcp-reference-server'
SERVER_VERSION = '1.0.0'
#: SC-2. The two protocol versions contract version 1 covers.
PROTOCOL_VERSIONS = ('2025-06-18', '2025-11-25')

#: SC-30, settled by the GM-S0 contract review (GM-Q-4): the correlation
#: identifier travels in ``params._meta`` of ``tools/call`` under a member
#: prefixed with the contract's name.
CORRELATION_MEMBER = f'{CONTRACT}/correlation-id'
#: SC-29: the service's own request identifier, in the result's metadata.
REQUEST_IDENTIFIER_MEMBER = f'{CONTRACT}/request-id'
#: SC-34 names a member ``contract``; CQ-3 recommends contract-prefixed
#: names and GM-Q-4 decided the prefix for the request side. The two cannot
#: both be satisfied by one spelling, so the server reports *both* members
#: and the owning record carries the proposal that settles the spelling.
CONTRACT_MEMBER = 'contract'
PREFIXED_CONTRACT_MEMBER = f'{CONTRACT}/contract'
#: SC-28: the reference strings of evidence level E2.
REFERENCES_MEMBER = 'references'

# --------------------------------------------------------------------------
# The values marked "(value open)" in the contract, fixed from this server
# (CQ-6). The counting unit of every character bound is the UTF-16 code
# unit, the unit WFC's existing sidecars already count in (GM-S0 review,
# R-3); ``utf16_units`` is the one place that counts.
# --------------------------------------------------------------------------

#: SC-6: tool-name length.
MAX_TOOL_NAME_CHARACTERS = 48
#: SC-23: the tool surface.
MAX_TOOLS = 24
MAX_DESCRIPTION_CHARACTERS = 1000
MAX_SCHEMA_BYTES = 8192
#: SC-19: the answer text a client passes on; this server pages at it on
#: request and exceeds it only when a request argument asks it to.
MAX_ANSWER_CHARACTERS = 32000
#: SC-28: the reference strings.
MAX_REFERENCE_STRINGS = 50
MAX_REFERENCE_CHARACTERS = 200
#: SC-29: the service's own identifier.
MAX_SERVICE_IDENTIFIER_CHARACTERS = 128
#: SC-30: the correlation identifier.
MAX_CORRELATION_CHARACTERS = 64
CORRELATION_PATTERN = re.compile(r'\A[A-Za-z0-9._-]+\Z')
#: SC-22: this service's own execution limit, documented in the ``wait``
#: tool's description and far below the client's 30 s per-call time.
EXECUTION_LIMIT_SECONDS = 2.0
#: A request body larger than this is refused before it is parsed; it has no
#: contract rule, because SC-21 is the client's own bound.
MAX_REQUEST_BYTES = 1 << 20
#: The server's own bounded audit record, which GL-13 reads for correlation.
MAX_RECORDED_CALLS = 500

TOOL_NAME_PATTERN = re.compile(r'\A[a-z][a-z0-9_]*\Z')

#: SC-25's common reason codes, plus the shape a service's own code must
#: have. ``fail`` and ``always_fail`` accept either.
COMMON_REASON_CODES = (
    'invalid_arguments',
    'not_found',
    'permission_denied',
    'policy_refused',
    'rate_limited',
    'limit_exceeded',
    'unavailable_dependency',
    'incompatible',
)
REASON_CODE_PATTERN = re.compile(r'\A[a-z][a-z0-9_]{0,47}\Z')

# JSON-RPC codes. Protocol errors stay reserved for protocol faults (SC-24).
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

#: The deterministic filler of ``sized_answer``.
FILLER = 'abcdefghij'
ASTRAL_FILLER = '\U0001f600'
#: The value a Commission must reproduce through the bridged tool in the
#: live qualification, in the manner of the Beta 4 sidecar qualification.
#: A test fixture replaces it; it is no secret and names no real one.
DEFAULT_PLANTED_VALUE = 'reference-planted-value-0001'

DEFAULT_READ_TOKEN = 'reference-read-token'
DEFAULT_SCOPED_TOKEN = 'reference-scoped-token'
DEFAULT_CONTROL_TOKEN = 'reference-control-token'
UNKNOWN_TOKEN = 'reference-unknown-token'

ENDPOINT = '/mcp'
CONTROL_ENDPOINT = '/control'


def utf16_units(text: str) -> int:
    """Count `text` in UTF-16 code units -- the unit of every bound here."""
    return len(text.encode('utf-16-le')) // 2
