"""The generic MCP bridge: the start probe, the frozen tool surface, the
bounds, the error classes and the call log of one declared external MCP
service, and the sidecar process that serves the delivered services to a
provider.

Slice GM-S3 of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION (design:
``docs/warm_storage/post-beta-planning/generic-mcp-integration/
generic-mcp-integration.adoc``, sections "The proposed bridge", "Limits",
"Timeouts and error classification", "Six facts and their owners" and "Call log
and Run evidence"; the slice is ``implementation-slices.adoc#gm-s3`` and its
design note ``gm-s3-design-note.adoc``) wrote the core. Slice GM-S4b
(``implementation-slices.adoc#gm-s4``, "GM-S4b, dispatch") added the
provider-facing half below: the endpoint a provider adapter registers, the
start record of the process, the server that answers one provider connection
per delivered service, and the process entry point. Its security,
authorization and evidence requirements (MS-1 to MS-11) are owned by
FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE; the availability policy it
records facts for is owned by FTR-WFC-CAPABILITY-AVAILABILITY-POLICY and was
decided on 2026-12-17 as GM-Q-1 R3.

*Reachable since GM-S4b, and only there* (GM-R13): the dispatch-frame scope
``operator._McpBridgeScope`` starts this module as
``python -B -m workflow_coordinator.mcp_bridge`` for a phase with a declared,
authorized service under ``bubblewrap``, and the two provider adapters hold
`BridgeEndpoint` values of this invocation. Nothing else in the package
imports it; without a declared service no launch, prompt, record or log
changes, byte for byte.

What is here, and where the line runs:

* `ServiceBridge` is one declared service's whole WFC-side behaviour: the
  start probe with its four outcomes, the bounded and frozen tool surface with
  its digest, call handling with every bound of `LIMITS`, the error classes,
  the call-log lines written *before* each answer, and the facts the six-fact
  policy needs. It answers with an MCP tool result and decides nothing beyond
  its own bounds.
* `BridgeServer` is the provider-facing half: one socket in the provider
  channel per *delivered* service, the minimal MCP subset the existing
  sidecars speak, the frozen surface as the tool list, and every
  ``tools/call`` handed to that service's `ServiceBridge`. It decides nothing
  either: which services are delivered was decided by the probe, and what
  follows from an undelivered one is the Coordinator's availability policy.
* The client toward the service is `mcp_bridge_client`; the transport, framing
  and the call-log writer are the sidecars' shared `mcp_sidecar_common`, used
  unchanged. There is no registry, plugin type or generic service layer
  (MD-15, CS-MD-7): this is one more concrete sidecar whose backend is an MCP
  endpoint.
* *Nothing service-specific* (GM-R14): no service name, no tool name, no
  branch on either. Every tool is a name in the operator's allow-list, every
  answer is text to bound and record, every reason code of the service is
  passed through and never re-mapped.

The facts this module records, and the ones it deliberately does not: of the
six facts (GM-R16) it owns *actual invocation* (the call count, zero
included), *failed invocation* (the counts by class) and *loss during the Hop*
(observed with its basis, or "not observed" -- nothing is invented, and no
contact is made to look for one, GM-Q-3). It records *declared availability*
and the WFC-side *authorization* as it received them, and the probe outcome at
which they meet reality. It never learns the Commission's *required
availability*: that is a start precondition the dispatch-frame scope checks,
it is never shown to the agent, and no rule here derives anything from a call
count (GM-R15). The diagnostics the Coordinator derives from these facts
(``service_calls_failed``, ``service_lost``) are derived in the scope, from
the recorded lines and from nothing the agent says.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
import re
import secrets
import selectors
import signal
import socket
import threading
import time
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

from .implementation_identity import VERSION
from .mcp_bridge_client import (
    SERVICE_INCOMPATIBLE,
    SERVICE_TIMEOUT,
    SERVICE_UNAVAILABLE,
    SERVICE_UNAUTHORIZED,
    AnswerTooLarge,
    Credential,
    ServiceClient,
    ServiceIdentity,
    UpstreamFailure,
    UpstreamTool,
)
from .mcp_sidecar_common import (
    CLIENT_TEXT_CHARS,
    EXIT_GRACE_SECONDS,
    FATAL_MESSAGE_CHARS,
    INVALID_PARAMS,
    INVALID_REQUEST,
    LATEST_PROTOCOL_VERSION,
    LOG_LOCK_WAIT_SECONDS,
    LOG_UNAVAILABLE,
    MAX_CONNECTIONS,
    METHOD_NOT_FOUND,
    NOT_INITIALIZED,
    PROTOCOL_VERSIONS,
    READY_LINE,
    CallLog,
    ChannelSocket,
    FrameTooLong,
    Incoming,
    SidecarEndpoint,
    StartLineError,
    bind_channel_socket,
    bounded_text,
    decode_message,
    encode_line,
    error_response,
    read_start_line,
    relay_source,
    response,
    take_line,
    valid_text,
    write_relay,
)

# `Credential` is imported, not reimplemented: the token belongs where the
# header it builds is sent (`mcp_bridge_client`), and a caller of the bridge
# reaches it from here -- the pattern `git_read_server` follows for the shared
# transport.


# -- the limits, in one place ------------------------------------------------


@dataclass(frozen=True)
class BridgeLimits:
    """The bounds WFC enforces on every call of every bridged service,
    independent of the service's own behaviour (GM-R6).

    They are the published figures of the shared contract's bounds section
    (SC-19 to SC-23), which exist so that a service can design for them. As in
    the Git read sidecar (MD-13) there is deliberately no configuration
    interface: a change is a code change with its tests. The one exception the
    design names is the per-call time, which a service declaration may raise
    within `call_seconds_maximum`; where a declaration comes from, and the
    figure of that maximum, belong to the declaration slice (contract CQ-6).
    """

    answer_characters: int
    """SC-19. UTF-16 code units, the measure WFC's existing servers count in,
    so the bound holds however a provider counts (GM-S0 review, R-3)."""
    error_characters: int
    """SC-20."""
    request_bytes: int
    """SC-21: one call's name and arguments, UTF-8 bytes."""
    calls_per_hop: int
    answered_bytes_per_hop: int
    response_body_multiple: int
    """The hard stop on a response body, as a multiple of the answer cap: the
    cap is counted in characters and a body in bytes, and this multiple is the
    envelope for four UTF-8 bytes per code unit plus JSON framing. It protects
    the bridge itself, before anything is parsed."""
    start_seconds: float
    """Connect, initialize and list, together."""
    call_seconds: float
    """SC-22, the default a declaration may raise."""
    call_seconds_maximum: float
    """SC-22's hard maximum. The figure is the declaration slice's to confirm
    (CQ-6); the bridge enforces whatever it is."""
    tools: int
    """SC-23: tools in the surface a service lists to the credential."""
    description_characters: int
    """SC-23, per tool description."""
    schema_bytes: int
    """SC-23, per input schema."""
    sessions_per_invocation: int
    """How often the bridge may open a session toward one service in one
    invocation: the first one and a bounded number of re-opens after an
    observed loss (SC-5 makes a new session harmless; it never turns a failure
    into a success that did not happen)."""
    correlation_characters: int
    """SC-30."""

    @property
    def response_body_bytes(self) -> int:
        return self.answer_characters * self.response_body_multiple


LIMITS = BridgeLimits(
    answer_characters=32_000,
    error_characters=4_000,
    request_bytes=64 * 1024,
    calls_per_hop=1_000,
    answered_bytes_per_hop=16 * 1024 * 1024,
    response_body_multiple=8,
    start_seconds=10.0,
    call_seconds=30.0,
    call_seconds_maximum=120.0,
    tools=24,
    description_characters=1_000,
    schema_bytes=8_192,
    sessions_per_invocation=4,
    correlation_characters=64,
)


def text_size(text: str) -> int:
    """Size in UTF-16 code units, the measure of every character bound here --
    the same measure as the Git read core's `git_read.text_size` and the
    shared `mcp_sidecar_common.bounded_text`, so a bound holds for either way
    of counting."""
    return len(text.encode('utf-16-le', 'surrogatepass')) // 2


# -- the error classes -------------------------------------------------------

OK = 'ok'
"""Not a failure: the outcome of a call the service answered and WFC passed
on. It is counted beside the failure classes so that a count by class is
complete."""

SERVICE_ERROR = 'service_error'
"""The service answered with a tool error of its own; passed through and
bounded. Its reason code is the service's statement and is recorded beside the
class, never mapped onto one of these classes."""
TOOL_NOT_AUTHORIZED = 'tool_not_authorized'
"""The provider called a tool outside the frozen surface. WFC-side policy --
the only class that *is* an authorization refusal."""
BUDGET_EXHAUSTED = 'budget_exhausted'
OUTPUT_TRUNCATED = 'output_truncated'
INVALID_ARGUMENTS = 'invalid_arguments'
"""The WFC-side bounds, with the meaning the existing sidecars give them."""

ERROR_CLASSES: tuple[str, ...] = (
    SERVICE_UNAVAILABLE,
    SERVICE_TIMEOUT,
    SERVICE_UNAUTHORIZED,
    SERVICE_INCOMPATIBLE,
    SERVICE_ERROR,
    TOOL_NOT_AUTHORIZED,
    BUDGET_EXHAUSTED,
    OUTPUT_TRUNCATED,
    INVALID_ARGUMENTS,
    LOG_UNAVAILABLE,
)
"""Every class of a failed call, each distinct, each with one cause."""

OUTCOME_CLASSES: tuple[str, ...] = (OK,) + ERROR_CLASSES

AVAILABILITY_CLASSES: frozenset[str] = frozenset({SERVICE_UNAVAILABLE, SERVICE_TIMEOUT})
"""The two classes that say the service could not be reached now, and the only
evidence from which a loss during the Hop is derived."""
AUTHORIZATION_CLASSES: frozenset[str] = frozenset({SERVICE_UNAUTHORIZED, TOOL_NOT_AUTHORIZED})
"""The service-side and the WFC-side authorization refusal. An availability
failure is never reported as one of these (GM-R7, brief B)."""

SERVICE_CALLS_FAILED = 'service_calls_failed'
"""The named diagnostic of a *required* service whose calls of the
availability kind failed with no later success (GM-Q-1 R3). A recorded fact
beside the counts and never a stop: the agent saw every failure when it
happened, and whether the result is sound without the missing answers is the
reviewing phase's question. Derived by the dispatch-frame scope from the
recorded facts, never from anything the agent says."""
SERVICE_LOST = 'service_lost'
"""The named diagnostic of a service that became unusable after a successful
start, for optional and required services alike (GM-Q-1 R3: the name of a
recorded fact, no longer of a stop). The basis is the call that observed it;
the next Hop's probe decides afresh."""

CLASS_FACTS: Mapping[str, str] = {
    SERVICE_UNAVAILABLE: 'failed_invocation_availability',
    SERVICE_TIMEOUT: 'failed_invocation_availability',
    SERVICE_UNAUTHORIZED: 'authorization_service',
    TOOL_NOT_AUTHORIZED: 'authorization_wfc',
    SERVICE_INCOMPATIBLE: 'failed_invocation_other',
    SERVICE_ERROR: 'failed_invocation_other',
    BUDGET_EXHAUSTED: 'failed_invocation_other',
    OUTPUT_TRUNCATED: 'failed_invocation_other',
    INVALID_ARGUMENTS: 'failed_invocation_other',
    LOG_UNAVAILABLE: 'failed_invocation_other',
}
"""Which of the six facts each class belongs to (the design's addition of
2026-12-17 to the classification). ``log_unavailable`` is first of all a
security invariant and the design's list does not name it; it is counted here
as a failed invocation that says nothing about availability, which is what it
is for the operator reading the counts."""

#: What the text of a refusal looks like to the agent: the stable code, then
#: WFC's own words. No text of a service is ever used to build one.
_MESSAGES: Mapping[str, str] = {
    SERVICE_UNAVAILABLE: 'the declared service could not be reached for this call',
    SERVICE_TIMEOUT: 'the declared service did not answer within the per-call time',
    SERVICE_UNAUTHORIZED: 'the declared service rejected this bridge credential; '
                          'the operator configuration has to be corrected',
    SERVICE_INCOMPATIBLE: 'the declared service does not answer within the agreed profile',
    TOOL_NOT_AUTHORIZED: 'this tool is not in the frozen surface of this service for this Hop',
    BUDGET_EXHAUSTED: 'the per-Hop budget of this service is spent; no further call is answered',
    OUTPUT_TRUNCATED: 'the answer exceeds the answer bound; narrow the request',
    INVALID_ARGUMENTS: 'the call exceeds the request bound; narrow the arguments',
    LOG_UNAVAILABLE: 'the call log cannot be written, so no further call is answered '
                     'in this invocation',
}

#: A service's own reason code, as SC-24 and SC-25 shape it: the text of a
#: tool error begins with the code, a colon and an explanation. The code is
#: recorded as the service's statement; a text that does not begin with one is
#: recorded without a code, never refused.
_REASON_CODE = re.compile(r'\A([a-z][a-z0-9_]{0,47}):')

#: The shape a service name must have to be exposed as ``mcp__<service>__<tool>``.
#: Which names WFC *reserves* is the declaration slice's refusal, not this one's.
_SERVICE_NAME = re.compile(r'\A[a-z][a-z0-9_]{0,31}\Z')

#: SC-30's alphabet for a correlation identifier.
_CORRELATION = re.compile(r'\A[A-Za-z0-9._-]+\Z')


class StartOutcome:
    """The four outcomes of the start probe (the design's start section).

    They are the vocabulary the availability matrix is written in; what
    follows from each -- which dispatch is refused as not started, which Hop
    runs without the service -- is the policy of the later slice, not of this
    module.
    """

    AVAILABLE = 'available'
    UNAVAILABLE = 'unavailable'
    UNAUTHORIZED = 'unauthorized'
    INCOMPATIBLE = 'incompatible'

    ALL: tuple[str, ...] = (AVAILABLE, UNAVAILABLE, UNAUTHORIZED, INCOMPATIBLE)


_PROBE_OUTCOMES: Mapping[str, str] = {
    SERVICE_UNAVAILABLE: StartOutcome.UNAVAILABLE,
    SERVICE_TIMEOUT: StartOutcome.UNAVAILABLE,
    SERVICE_UNAUTHORIZED: StartOutcome.UNAUTHORIZED,
    SERVICE_INCOMPATIBLE: StartOutcome.INCOMPATIBLE,
}


# -- the declaration, the surface and the results ----------------------------


@dataclass(frozen=True)
class ServiceDeclaration:
    """What one declared service fixes for the bridge.

    *Where these facts come from is not this slice's:* the declaration slice
    owns the Consumer Config keys, the pinning in the execution envelope, the
    reserved credential prefix and the plan-time refusals. This is the shape
    the bridge is handed, so that the core can be written and tested without
    any of it.
    """

    name: str
    """The service name, as the tools appear to the model
    (``mcp__<name>__<tool>``)."""
    address: str
    """The endpoint's URL. Only its host and port are ever recorded."""
    tools: tuple[str, ...]
    """The operator's allow-list: the tools this service may contribute."""
    call_seconds: float = LIMITS.call_seconds
    """The per-call time, within `BridgeLimits.call_seconds_maximum`."""
    log_arguments: bool = False
    """Whether the arguments may be recorded in clear beside their digest. A
    data-handling choice of the operator per service; the default records the
    digest alone."""
    correlation: bool = True
    """Whether the bridge attaches a correlation identifier to each forwarded
    call (SC-30). Opaque, optional, and ignored by a service that does not
    support it."""
    pinned_digest: str | None = None
    """An optionally pinned digest of the frozen tool definitions; a surface
    that does not match it is incompatible (KS-MD-20)."""

    def __post_init__(self) -> None:
        if not _SERVICE_NAME.match(self.name):
            raise ValueError(f'a service name must match {_SERVICE_NAME.pattern}')
        if not self.tools:
            raise ValueError('a declared service offers at least one tool')
        if len(set(self.tools)) != len(self.tools):
            raise ValueError('the tool allow-list names each tool once')
        if not 0 < self.call_seconds <= LIMITS.call_seconds_maximum:
            raise ValueError(
                f'the per-call time must be above 0 and at most {LIMITS.call_seconds_maximum:g} s'
            )

    @property
    def endpoint_host(self) -> str:
        return urlsplit(self.address).hostname or ''

    @property
    def endpoint_port(self) -> int | None:
        return urlsplit(self.address).port


@dataclass(frozen=True)
class FrozenTool:
    """One tool of the frozen surface, as the service described it once."""

    name: str
    description: str
    input_schema: Mapping[str, Any]

    def definition(self) -> dict[str, Any]:
        """The entry a provider-facing server would list. The description is
        the service's text, bounded and recorded, never interpreted (SC-11,
        MS-9)."""
        return {
            'name': self.name,
            'description': self.description,
            'inputSchema': dict(self.input_schema),
        }


@dataclass(frozen=True)
class ToolSurface:
    """The tool surface of one invocation: taken once, bounded, frozen and
    digested, and never refreshed while the invocation runs (SC-10)."""

    tools: tuple[FrozenTool, ...]
    digest: str
    listed: int
    """How many tools the service listed to the credential, before the
    intersection with the allow-list."""

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(tool.name for tool in self.tools)

    def __contains__(self, name: object) -> bool:
        return any(tool.name == name for tool in self.tools)

    def definitions(self) -> list[dict[str, Any]]:
        return [tool.definition() for tool in self.tools]


class SurfaceRefused(Exception):
    """The surface cannot be frozen: the service is incompatible for this
    invocation. The reason is WFC's own words and names no text of the
    service."""

    code = SERVICE_INCOMPATIBLE

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def surface_digest(tools: Sequence[FrozenTool]) -> str:
    """The digest of the frozen tool definitions: SHA-256 over their canonical
    JSON, sorted by name, so the same surface always digests the same way."""
    canonical = json.dumps(
        [tool.definition() for tool in sorted(tools, key=lambda tool: tool.name)],
        ensure_ascii=True,
        sort_keys=True,
        separators=(',', ':'),
    )
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def freeze_surface(
    listed: Sequence[UpstreamTool],
    allowed: Sequence[str],
    limits: BridgeLimits = LIMITS,
    *,
    pinned_digest: str | None = None,
) -> ToolSurface:
    """Bound, intersect, freeze and digest what ``tools/list`` returned.

    The bounds are checked against the surface the service *lists* to the
    credential, which is what SC-23 bounds; the frozen surface is its
    intersection with the operator's allow-list. A tool the operator allowed
    and the service does not list makes the service incompatible (SC-9); a
    tool the service lists and the operator did not allow is simply not
    exposed -- a service that widens its surface changes nothing, one that
    narrows it is refused, which is the fail-closed shape the contract review
    asked to state (R-4).

    Tool descriptions and schemas are written by a third party and reach the
    model's context. Bounding and freezing them once is the control: they are
    data here, nothing reads them.
    """
    if len(listed) > limits.tools:
        raise SurfaceRefused(
            f'the service lists {len(listed)} tools, more than the {limits.tools} this bridge '
            'carries'
        )
    names = [tool.name for tool in listed]
    if len(set(names)) != len(names):
        raise SurfaceRefused('the service lists a tool name twice')
    schemas: dict[str, Any] = {}
    for tool in listed:
        if text_size(tool.description) > limits.description_characters:
            raise SurfaceRefused(
                f'a tool description exceeds {limits.description_characters} characters'
            )
        try:
            encoded = json.dumps(tool.input_schema, ensure_ascii=False).encode('utf-8')
        except (TypeError, ValueError):
            raise SurfaceRefused('a tool input schema is not JSON this bridge can carry') from None
        if len(encoded) > limits.schema_bytes:
            raise SurfaceRefused(f'a tool input schema exceeds {limits.schema_bytes} bytes')
        schemas[tool.name] = json.loads(encoded.decode('utf-8'))
    by_name = {tool.name: tool for tool in listed}
    missing = [name for name in allowed if name not in by_name]
    if missing:
        raise SurfaceRefused(
            f'{len(missing)} declared tool(s) of this service are not listed by it'
        )
    frozen = tuple(
        FrozenTool(
            name=name,
            description=valid_text(by_name[name].description),
            input_schema=schemas[name],
        )
        for name in allowed
    )
    digest = surface_digest(frozen)
    if pinned_digest is not None and digest != pinned_digest:
        raise SurfaceRefused('the frozen tool surface does not match the pinned digest')
    return ToolSurface(tools=frozen, digest=digest, listed=len(listed))


@dataclass(frozen=True)
class StartResult:
    """What the start probe found, as the later slice's dispatch reads it."""

    outcome: str
    code: str | None = None
    """The failure class behind a non-available outcome, for the record."""
    detail: str | None = None
    """WFC's own words about it; never a service's text."""
    identity: ServiceIdentity | None = None
    surface: ToolSurface | None = None

    @property
    def available(self) -> bool:
        return self.outcome == StartOutcome.AVAILABLE


def tool_result(text: str, is_error: bool) -> dict[str, Any]:
    """The MCP tool result the bridge answers with: text content, marked as an
    error or not, exactly as the existing sidecars answer (PR-5, SC-24)."""
    return {'content': [{'type': 'text', 'text': text}], 'isError': is_error}


def _default_correlation() -> str:
    """An opaque identifier: no Run content, no credential, no meaning a
    service could interpret (SC-30, SC-32); the mapping to Run, Hop and
    invocation stays in WFC's call log, where the identity of every line
    already is."""
    return secrets.token_hex(16)


# -- the bridge --------------------------------------------------------------


class ServiceBridge:
    """One declared service, for one provider invocation.

    The order of a call is fixed and is the order of the design: check the
    frozen surface and the budgets, forward with the per-call time, bound the
    answer, classify the outcome, *write the call line*, and only then answer.
    A line that cannot be written refuses that call and every later one
    (``log_unavailable``, the existing fail-closed rule): nothing is answered
    that is not recorded.

    The counters are the Hop's. `facts` is what the stop record carries: the
    call count including zero, the counts by class including the classes that
    did not occur, and the loss fact with its basis or "not observed".
    """

    def __init__(
        self,
        declaration: ServiceDeclaration,
        credential: Credential | None,
        log: CallLog,
        *,
        limits: BridgeLimits = LIMITS,
        client_factory: Callable[..., ServiceClient] | None = None,
        correlation_factory: Callable[[], str] = _default_correlation,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.declaration = declaration
        self.limits = limits
        self._credential = credential
        self._log = log
        self._clock = clock
        self._correlation_factory = correlation_factory
        self._client_factory = client_factory or self._build_client
        self._client: ServiceClient | None = None
        self._surface: ToolSurface | None = None
        self._start: StartResult | None = None
        self._sessions = 0
        self._sequence = 0
        self._answered_bytes = 0
        self._counts: dict[str, int] = {name: 0 for name in OUTCOME_CLASSES}
        self._budget_logged = False
        self._refused_after_budget = 0
        self._session_lost = False
        self._dropped: dict[str, Any] | None = None
        self._trailing: dict[str, Any] | None = None
        self._last_success: int | None = None
        self._incompatible = False
        self._log_unavailable = False

    def _build_client(self) -> ServiceClient:
        return ServiceClient(
            self.declaration.address,
            self._credential,
            start_seconds=self.limits.start_seconds,
            call_seconds=self.declaration.call_seconds,
            response_body_bytes=self.limits.response_body_bytes,
        )

    # -- start: probe, tool surface, record -------------------------------

    def start(self) -> StartResult:
        """Connect, initialize, list, bound, freeze and digest; record.

        The outcome is one of the four of `StartOutcome`. What follows from it
        is the availability policy of the later slice; nothing here decides
        whether a Hop starts.
        """
        if self._start is not None:
            raise RuntimeError('the bridge probed this service already')
        try:
            client = self._client_factory()
            self._client = client
            identity = client.open_session()
            self._sessions = 1
            self._log_line(
                'initialize',
                protocol_version=identity.protocol_version,
                server_name=identity.server_name,
                server_version=identity.server_version,
                contract_version=identity.contract_version,
            )
            listed = client.list_tools()
            surface = freeze_surface(
                listed,
                self.declaration.tools,
                self.limits,
                pinned_digest=self.declaration.pinned_digest,
            )
        except (UpstreamFailure, SurfaceRefused, AnswerTooLarge) as failure:
            result = self._failed_start(failure)
            self._start = result
            return result
        self._surface = surface
        self._log_line(
            'tools_listed',
            listed=surface.listed,
            exposed=len(surface.tools),
        )
        self._log_line(
            'upstream',
            outcome=StartOutcome.AVAILABLE,
            server_name=identity.server_name,
            server_version=identity.server_version,
            protocol_version=identity.protocol_version,
            contract_version=identity.contract_version,
            tools=list(surface.names),
            surface_sha256=surface.digest,
        )
        self._start = StartResult(
            outcome=StartOutcome.AVAILABLE, identity=identity, surface=surface
        )
        return self._start

    def _failed_start(self, failure: Exception) -> StartResult:
        if isinstance(failure, AnswerTooLarge):
            code, detail = SERVICE_INCOMPATIBLE, 'the service answered the start beyond the bound'
        elif isinstance(failure, SurfaceRefused):
            code, detail = failure.code, failure.reason
        else:
            code, detail = failure.code, failure.detail
        self._log_line('upstream', outcome=_PROBE_OUTCOMES[code], code=code, detail=detail)
        return StartResult(outcome=_PROBE_OUTCOMES[code], code=code, detail=detail)

    # -- a call ------------------------------------------------------------

    def call(self, tool: object, arguments: object = None) -> dict[str, Any]:
        """One tool call of the provider, answered as an MCP tool result.

        Arguments and text pass through; nothing is interpreted, rewritten,
        summarized, cached or validated against a schema beyond its size.
        """
        began = self._clock()
        if self._log_unavailable:
            # Nothing more is written and nothing more is answered.
            return tool_result(self._text(LOG_UNAVAILABLE), True)
        name = tool if isinstance(tool, str) else ''
        values = dict(arguments) if isinstance(arguments, Mapping) else {}
        if self._start is None or not self._start.available or self._surface is None:
            # A service that was not delivered is refused under the class its
            # own probe found, not under availability: the later slice does not
            # register the tools of such a service at all, and if a call ever
            # arrives anyway it is answered with the truth.
            return self._refuse(
                name,
                SERVICE_UNAVAILABLE if self._start is None or not self._start.code
                else self._start.code,
                began,
                values,
            )
        if self._incompatible:
            return self._refuse(name, SERVICE_INCOMPATIBLE, began, values)
        if name not in self._surface:
            return self._refuse(name, TOOL_NOT_AUTHORIZED, began, values)
        if arguments is not None and not isinstance(arguments, Mapping):
            # ``arguments`` is an object or it is nothing (SC-6, the profile's
            # encoding); anything else is refused rather than silently emptied.
            return self._refuse(name, INVALID_ARGUMENTS, began, values)
        if self._request_bytes(name, values) > self.limits.request_bytes:
            return self._refuse(name, INVALID_ARGUMENTS, began, values)
        if (
            self._sequence >= self.limits.calls_per_hop
            or self._answered_bytes >= self.limits.answered_bytes_per_hop
        ):
            return self._budget_refusal()
        if self._session_lost and not self._reopen():
            return self._refuse(
                name,
                SERVICE_INCOMPATIBLE if self._incompatible else SERVICE_UNAVAILABLE,
                began,
                values,
            )
        identifier = self._correlation_identifier()
        try:
            answer = self._client.call(
                name,
                values,
                correlation_identifier=identifier,
                timeout=self.declaration.call_seconds,
            )
        except AnswerTooLarge:
            return self._refuse(name, OUTPUT_TRUNCATED, began, values, correlation=identifier)
        except UpstreamFailure as failure:
            if failure.session_lost:
                self._session_lost = True
            return self._refuse(
                name, failure.code, began, values, correlation=identifier
            )
        if text_size(answer.text) > self.limits.answer_characters:
            return self._refuse(
                name,
                OUTPUT_TRUNCATED,
                began,
                values,
                correlation=identifier,
                request_identifier=answer.request_identifier,
            )
        text = valid_text(answer.text)
        if answer.is_error:
            # The service's own statement, passed through and bounded, behind
            # the class: the leading code the agent reads is always one of
            # WFC's classes, and the service's own reason code follows it
            # unchanged and is recorded beside the class, never re-mapped.
            return self._answer(
                name,
                SERVICE_ERROR,
                bounded_text(f'{SERVICE_ERROR}: {text}', self.limits.error_characters),
                True,
                began,
                values,
                correlation=identifier,
                request_identifier=answer.request_identifier,
                service_code=self._reason_code(text),
            )
        return self._answer(
            name,
            OK,
            text,
            False,
            began,
            values,
            correlation=identifier,
            request_identifier=answer.request_identifier,
        )

    def _request_bytes(self, name: str, values: Mapping[str, Any]) -> int:
        try:
            request = json.dumps({'name': name, 'arguments': values}, ensure_ascii=False)
        except (TypeError, ValueError):
            # Arguments that do not serialize cannot be forwarded at all; the
            # size bound is the honest refusal for them too.
            return self.limits.request_bytes + 1
        return len(request.encode('utf-8'))

    def _correlation_identifier(self) -> str | None:
        if not self.declaration.correlation:
            return None
        identifier = self._correlation_factory()
        if (
            not isinstance(identifier, str)
            or len(identifier) > self.limits.correlation_characters
            or not _CORRELATION.match(identifier)
        ):
            # An identifier that would break SC-30 is not sent at all:
            # correlation is optional and nothing depends on it.
            return None
        return identifier

    def _reopen(self) -> bool:
        """Open one further session after an observed loss (SC-5).

        The call that observed the loss is never retried and never hidden: it
        was already reported to the agent and recorded with its class. A new
        session must show the same frozen surface -- a different one is a
        changed surface and makes the service incompatible for the rest of the
        invocation (SC-10).
        """
        if self._sessions >= self.limits.sessions_per_invocation or self._client is None:
            return False
        try:
            self._client.close()
            identity = self._client.open_session()
            listed = self._client.list_tools()
        except (UpstreamFailure, AnswerTooLarge):
            # Still unreachable: the call that asked for it stays an
            # availability failure.
            return False
        self._sessions += 1
        detail = None
        try:
            surface = freeze_surface(listed, self.declaration.tools, self.limits)
        except SurfaceRefused as refused:
            detail = refused.reason
        else:
            if self._surface is None or surface.digest != self._surface.digest:
                detail = 'the surface of a new session differs from the frozen one'
        if detail is not None:
            # A changed surface is not quietly adopted (SC-10): the service is
            # incompatible for the rest of the invocation, which waiting does
            # not mend.
            self._incompatible = True
            self._log_line(
                'upstream',
                outcome=StartOutcome.INCOMPATIBLE,
                code=SERVICE_INCOMPATIBLE,
                detail=detail,
                session=self._sessions,
            )
            return False
        self._session_lost = False
        self._log_line(
            'upstream',
            outcome=StartOutcome.AVAILABLE,
            server_name=identity.server_name,
            server_version=identity.server_version,
            protocol_version=identity.protocol_version,
            contract_version=identity.contract_version,
            tools=list(surface.names),
            surface_sha256=surface.digest,
            session=self._sessions,
        )
        return True

    # -- answering, recording, counting ------------------------------------

    def _text(self, code: str) -> str:
        """The refusal text of one class: the stable code, then WFC's own
        words, within the error-text bound."""
        return bounded_text(f'{code}: {_MESSAGES[code]}', self.limits.error_characters)

    @staticmethod
    def _reason_code(text: str) -> str | None:
        match = _REASON_CODE.match(text)
        return match.group(1) if match else None

    def _refuse(
        self,
        tool: str,
        code: str,
        began: float,
        arguments: Mapping[str, Any],
        *,
        correlation: str | None = None,
        request_identifier: str | None = None,
    ) -> dict[str, Any]:
        return self._answer(
            tool,
            code,
            self._text(code),
            True,
            began,
            arguments,
            correlation=correlation,
            request_identifier=request_identifier,
        )

    def _budget_refusal(self) -> dict[str, Any]:
        """The spent budget: one line the first time, the later refusals
        counted -- the shape of the existing sidecars (MD-13), which keeps a
        spent budget from growing the log without bound."""
        self._counts[BUDGET_EXHAUSTED] += 1
        if self._budget_logged:
            self._refused_after_budget += 1
        elif self._log_line('budget_exhausted'):
            self._budget_logged = True
        else:
            return tool_result(self._text(LOG_UNAVAILABLE), True)
        return tool_result(self._text(BUDGET_EXHAUSTED), True)

    def _answer(
        self,
        tool: str,
        outcome: str,
        text: str,
        is_error: bool,
        began: float,
        arguments: Mapping[str, Any],
        *,
        correlation: str | None = None,
        request_identifier: str | None = None,
        service_code: str | None = None,
    ) -> dict[str, Any]:
        """Record, and only then answer and count what was recorded."""
        encoded = text.encode('utf-8')
        duration_ms = round((self._clock() - began) * 1000)
        values: dict[str, Any] = {
            'sequence': self._sequence + 1,
            'tool': tool or None,
            'arguments_sha256': self._arguments_digest(arguments),
            'outcome': outcome,
            'code': None if outcome == OK else outcome,
            'service_code': service_code,
            'answered_bytes': len(encoded),
            'answer_sha256': hashlib.sha256(encoded).hexdigest(),
            'duration_ms': duration_ms,
            'correlation_id': correlation,
            'request_id': request_identifier,
        }
        if self.declaration.log_arguments:
            values['arguments'] = self._logged_arguments(arguments)
        with self._log.lock:
            logged = self._log_locked('call', **values)
            if logged:
                self._sequence += 1
        if not logged:
            # Fail closed: the answer that was not recorded is not given, and
            # the class it would have had is not counted -- the agent received
            # ``log_unavailable`` and nothing else.
            self._log_unavailable = True
            self._counts[LOG_UNAVAILABLE] += 1
            return tool_result(self._text(LOG_UNAVAILABLE), True)
        self._counts[outcome] += 1
        self._answered_bytes += len(encoded)
        if outcome == OK:
            self._last_success = self._sequence
            self._trailing = None
        self._observe(outcome, self._sequence)
        return tool_result(text, is_error)

    def _observe(self, outcome: str, sequence: int) -> None:
        """Keep the loss fact apart from the failed-call facts.

        A loss is a dropped session, or availability-class failures after a
        successful start with no later success. Nothing else is a loss: a
        refused request, an oversized answer or a spent budget says nothing
        about the service's availability.
        """
        if outcome not in AVAILABILITY_CLASSES:
            return
        record = {'sequence': sequence, 'code': outcome}
        if self._session_lost and self._dropped is None:
            self._dropped = dict(record, session_dropped=True)
        if self._trailing is None:
            self._trailing = dict(record, session_dropped=self._session_lost)

    def _arguments_digest(self, arguments: Mapping[str, Any]) -> str:
        canonical = json.dumps(
            arguments, ensure_ascii=True, sort_keys=True, separators=(',', ':'), default=repr
        )
        return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

    def _logged_arguments(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """The arguments in clear, where the operator's setting allows it:
        bounded per value, and only ever what the agent itself sent."""
        bounded: dict[str, Any] = {}
        for key, value in arguments.items():
            text = value if isinstance(value, str) else json.dumps(value, default=repr)
            name = bounded_text(valid_text(str(key)), self.limits.error_characters)
            bounded[name] = bounded_text(valid_text(text), self.limits.error_characters)
        return bounded

    # -- the log -----------------------------------------------------------

    def _log_line(self, kind: str, **values: object) -> bool:
        with self._log.lock:
            return self._log_locked(kind, **values)

    def _log_locked(self, kind: str, **values: object) -> bool:
        written = self._log.write_locked(kind, service=self.declaration.name, **values)
        if not written:
            self._log_unavailable = True
        return written

    # -- stop: the facts, and no closing contact ---------------------------

    def facts(self) -> dict[str, Any]:
        """The six facts as this bridge owns them, for the stop record.

        *Required availability is deliberately absent*: the Commission's
        precondition is checked at dispatch by the later slice, which records
        it in the start line; it is never shown to the agent and nothing here
        derives anything from a call count (GM-R15).

        ``calls`` is the number of calls that have a ``call`` line, zero
        included. ``calls_by_class`` counts every call the bridge answered,
        including the refusals that have no line of their own -- the budget
        refusals after the first, which `_budget_refusal` counts instead
        (MD-13), and a refusal the log itself prevented -- so its sum can
        exceed ``calls``; ``refused_after_budget`` names the difference the
        budget accounts for.
        """
        loss = self._dropped or self._trailing
        later_success = (
            None
            if loss is None
            else self._last_success is not None and self._last_success > loss['sequence']
        )
        return {
            'service': self.declaration.name,
            'endpoint_host': self.declaration.endpoint_host,
            'endpoint_port': self.declaration.endpoint_port,
            'declared_tools': list(self.declaration.tools),
            'probe_outcome': None if self._start is None else self._start.outcome,
            'exposed_tools': [] if self._surface is None else list(self._surface.names),
            'surface_sha256': None if self._surface is None else self._surface.digest,
            'sessions': self._sessions,
            'calls': self._sequence,
            'calls_by_class': dict(self._counts),
            'answered_bytes': self._answered_bytes,
            'refused_after_budget': self._refused_after_budget,
            'loss': 'observed' if loss is not None else 'not observed',
            'loss_basis': dict(loss) if loss is not None else None,
            'later_success_after_loss': later_success,
            # GM-Q-1 R3's second situation, kept apart from the loss above: a
            # call of the availability kind failed and no call succeeded
            # after it. `_trailing` is set by such a failure and cleared by
            # the next success, so it is that condition exactly, whichever
            # basis the loss record reports.
            'availability_failure_unrecovered': self._trailing is not None,
        }

    def stop(self) -> dict[str, Any]:
        """Record the per-service facts and let the session go.

        No closing contact is made (GM-Q-3, decided 2026-12-17: no ``ping`` at
        stop). A loss no call observed did not affect the Hop and is recorded
        as "not observed"; the next Hop's probe decides afresh.
        """
        facts = self.facts()
        self._log_line('service_stop', **{k: v for k, v in facts.items() if k != 'service'})
        if self._client is not None:
            self._client.close()
        return facts

    # -- what the later slice reads ----------------------------------------

    @property
    def surface(self) -> ToolSurface | None:
        """The frozen surface, from which a provider-facing server lists the
        tools it may offer; None while no start succeeded."""
        return self._surface

    @property
    def log_available(self) -> bool:
        """False once a line could not be written: nothing more is answered."""
        return not self._log_unavailable


# ============================================================================
# The provider-facing half and the sidecar process (slice GM-S4b)
# ============================================================================
#
# Everything above is one declared service toward the service. Everything
# below is the same service toward the *provider*: the registration shape, the
# start record of the process, the server that answers one provider
# connection per delivered service, and the process entry point. It adds no
# decision: which services are delivered is the probe's answer
# (`ServiceBridge.start`), what follows from an undelivered one is the
# Coordinator's availability policy, and the bounds, the classes and the
# records are the core's above.


# -- the provider registration ------------------------------------------------

PROVIDER_TIMEOUT_MARGIN_SECONDS = 10
"""How far the providers' own per-call timeout lies above the bridge's: the
provider's timeout must not fire before WFC's own, so that a slow service is
``service_timeout`` with its record rather than a provider-side error without
one (the Git read sidecar's 20 s above 15 s, the retrieval sidecar's 40 s
above its 30 s compute bound)."""


def provider_timeout_seconds(call_seconds: float) -> int:
    """The providers' per-call and startup timeout for one bridged service:
    its declared per-call time plus the fixed margin, in whole seconds."""
    return int(math.ceil(call_seconds)) + PROVIDER_TIMEOUT_MARGIN_SECONDS


def socket_name(service: str) -> str:
    """The service's socket in the provider channel. One socket per service,
    bound and connected by this relative name, so the 108-byte ``sun_path``
    limit never applies (the shared mechanics' rule)."""
    return f'mcp-{service}.sock'


def relay_name(service: str) -> str:
    """The service's relay in the provider channel: one per service, because
    each delivered service is one stdio server entry of the provider."""
    return f'mcp-{service}-relay.py'


def write_service_relay(channel: str, service: str) -> str:
    """Write one service's relay into ``channel`` (mode ``0600``, a new file,
    never through a symlink) and return its path. The relay is the shared one,
    generated for this service's socket name; it parses nothing and holds no
    authority."""
    return write_relay(channel, relay_name(service), relay_source(socket_name(service)))


class BridgeEndpoint(SidecarEndpoint):
    """What a provider adapter needs to register one *delivered* service of
    this invocation: the service's name as the server name, the relay command,
    the tools the provider allows and the two provider timeouts.

    The shape is `mcp_sidecar_common.SidecarEndpoint`, as
    `git_read_server.GitReadEndpoint` and `retrieval_server.RetrievalEndpoint`
    are; what is its own is the per-service relay (`relay_name`), because one
    process serves several services through one socket each. The tools appear
    to the model as ``mcp__<service>__<tool>`` (`SidecarEndpoint.tool_names`),
    the form WFC already uses for its own servers.

    An endpoint exists for a service the probe found *available* only: an
    undelivered service is registered nowhere, so no tool of it is in the
    prompt (GM-R12, the availability matrix).
    """

    @property
    def relay_name(self) -> str:  # type: ignore[override]
        """This service's relay in the channel. The base's class-level name
        belongs to the first sidecar, which has exactly one relay."""
        return relay_name(self.server)

    @classmethod
    def of(cls, channel: str, declaration: 'ServiceDeclaration') -> 'BridgeEndpoint':
        """The endpoint of one delivered service: its declared name, its
        declared allow-list -- which is exactly the frozen surface, since a
        declared tool the service does not list makes it incompatible -- and
        the provider timeouts derived from its declared per-call time."""
        timeout = provider_timeout_seconds(declaration.call_seconds)
        return cls(
            channel=channel,
            server=declaration.name,
            tools=tuple(declaration.tools),
            timeout_seconds=timeout,
            startup_timeout_seconds=timeout,
        )


# -- the start record: what the Coordinator hands the process -----------------

TOKEN_CHARACTERS = 4096
"""The bound of a start line's credential token. The token never reaches a
record, a diagnostic or an exception; the bound exists so that a malformed
start line cannot grow without limit."""


@dataclass(frozen=True)
class ServiceStart:
    """One declared service as the dispatch-frame scope hands it over: the
    declaration the core works from, and the credential's *token*.

    The token travels on the process's standard input and nowhere else
    (MS-1): the scope admitted the token file by its metadata and read it
    once, so this process never learns the variable, the path or the file and
    has nothing to be confined away from (the GM-S3 design note's KS-Q-6
    preparation). `credential` builds the withholding `Credential` the client
    sends; neither it nor this value appears in any record, diagnostic or
    representation (MS-2), which is what `__repr__` keeps true.
    """

    declaration: ServiceDeclaration
    token: str

    def credential(self) -> Credential:
        return Credential(self.token)

    def __repr__(self) -> str:
        return f'ServiceStart(declaration={self.declaration!r}, token={Credential.WITHHELD})'


@dataclass(frozen=True)
class BridgeGrant:
    """The invocation's bridge grant: its identity, the call log the
    Coordinator created and framed, and the services to probe, in declaration
    order."""

    run_id: str
    hop_id: str
    invocation_id: str
    phase: str
    call_log: str
    services: tuple[ServiceStart, ...]


def log_identity(grant: BridgeGrant) -> dict[str, str]:
    """The invocation identity every call-log line of the bridge carries, as
    the two existing sidecars write it."""
    return {'run': grant.run_id, 'hop': grant.hop_id, 'invocation': grant.invocation_id}


@dataclass(frozen=True)
class BridgeStart:
    """The first standard-input line, parsed."""

    grant: BridgeGrant
    channel: str


_DECLARATION_MEMBERS = (
    'name', 'address', 'tools', 'call_seconds', 'log_arguments', 'correlation', 'pinned_digest',
)
_GRANT_MEMBERS = ('run_id', 'hop_id', 'invocation_id', 'phase', 'call_log', 'services')


def encode_start(grant: BridgeGrant, channel: str) -> bytes:
    """The start line the dispatch-frame scope writes; `parse_start` reads it.

    It carries each service's credential token, so it exists in the
    Coordinator's memory and in the pipe to this process and nowhere else: it
    is never written to a file, a record or a diagnostic (MS-2).
    """
    services = []
    for service in grant.services:
        declaration = service.declaration
        services.append({
            **{name: getattr(declaration, name) for name in _DECLARATION_MEMBERS},
            'tools': list(declaration.tools),
            'token': service.token,
        })
    return encode_line({
        'grant': {
            'run_id': grant.run_id, 'hop_id': grant.hop_id, 'invocation_id': grant.invocation_id,
            'phase': grant.phase, 'call_log': grant.call_log, 'services': services,
        },
        'channel': channel,
    })


def parse_start(line: bytes) -> BridgeStart:
    """The start record, completely validated; `StartLineError` otherwise.

    Strict in the shape of `git_read_server.parse_start`: exactly the members,
    exactly the types, an absolute normalized channel. A malformed line is a
    defect of the Coordinator that wrote it, never a service's doing, and no
    refusal here names any part of a credential.
    """
    try:
        record = json.loads(line.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise StartLineError('the start line is not one JSON value in UTF-8') from None
    if not isinstance(record, dict) or set(record) != {'grant', 'channel'}:
        raise StartLineError('the start line must hold exactly grant and channel')
    values, channel = record['grant'], record['channel']
    if not isinstance(values, dict) or set(values) != set(_GRANT_MEMBERS):
        raise StartLineError('the grant must hold exactly the BridgeGrant members')
    for name in _GRANT_MEMBERS[:-1]:
        if not isinstance(values[name], str) or not values[name]:
            raise StartLineError(f'the grant member {name} must be a non-empty string')
    if (not isinstance(channel, str) or not channel.startswith('/') or channel == '/' or '\0' in channel
            or '\n' in channel or os.path.normpath(channel) != channel):
        raise StartLineError('the channel must be a normalized absolute path')
    if not isinstance(values['services'], list) or not values['services']:
        raise StartLineError('the grant must name at least one service')
    services: list[ServiceStart] = []
    for entry in values['services']:
        if not isinstance(entry, dict) or set(entry) != {*_DECLARATION_MEMBERS, 'token'}:
            raise StartLineError('a service entry must hold exactly the declaration members and a token')
        token = entry['token']
        if not isinstance(token, str) or not token or len(token) > TOKEN_CHARACTERS:
            # The complaint names no part of the value (MS-2).
            raise StartLineError('a service entry must hold one bounded, non-empty credential token')
        if not isinstance(entry['tools'], list) or not all(isinstance(tool, str) for tool in entry['tools']):
            raise StartLineError('a service entry must hold its tool allow-list as strings')
        try:
            declaration = ServiceDeclaration(
                name=entry['name'], address=entry['address'], tools=tuple(entry['tools']),
                call_seconds=entry['call_seconds'], log_arguments=entry['log_arguments'],
                correlation=entry['correlation'], pinned_digest=entry['pinned_digest'],
            )
        except (TypeError, ValueError) as error:
            raise StartLineError(f'a service entry is not a valid declaration: {error}') from None
        services.append(ServiceStart(declaration, token))
    names = [service.declaration.name for service in services]
    if len(set(names)) != len(names):
        raise StartLineError('the grant names a service twice')
    grant = BridgeGrant(
        run_id=values['run_id'], hop_id=values['hop_id'], invocation_id=values['invocation_id'],
        phase=values['phase'], call_log=values['call_log'], services=tuple(services),
    )
    return BridgeStart(grant, channel)


# -- the provider-facing server -------------------------------------------------

_RECEIVE_BYTES = 65536

_LOG_UNAVAILABLE_TEXT = (
    LOG_UNAVAILABLE + ': the call log cannot be written, so no further call is answered '
    'in this invocation'
)


class _RequestError(Exception):
    """A JSON-RPC error answer rather than a tool result, as the existing
    sidecars raise it."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(code, message)
        self.code = code
        self.message = message


@dataclass
class _ProviderSession:
    """What one provider connection to one service has done; a new connection
    starts afresh, exactly as in the existing sidecars."""

    initialized: bool = False
    notified: bool = False
    listed: bool = False
    buffer: bytearray = field(default_factory=bytearray)


class _ServedService:
    """One delivered service as the provider-facing server holds it: its
    bridge, its listening socket in the channel and its one connection."""

    def __init__(self, bridge: ServiceBridge, channel_socket: ChannelSocket) -> None:
        self.bridge = bridge
        self.socket = channel_socket
        self.connection: socket.socket | None = None
        self.session = _ProviderSession()
        self.accepted = 0
        self.refused_connections = 0

    @property
    def name(self) -> str:
        return self.bridge.declaration.name


class BridgeServer:
    """Serves the delivered services of one invocation to the provider: one
    socket per service in the provider channel, one connection at a time on
    each, every request answered sequentially.

    One process for all declared services (KS-Q-9, answered in the GM-S3
    design note): the services share this process, this log and this lifeline,
    and nothing in one refers to another -- each holds its own bridge, its own
    frozen surface, its own counters and its own socket.

    `run` returns the exit status: 0 after the lifeline ended, 1 after an
    unexpected exception (recorded as one ``fatal`` line). At its end every
    *probed* service's facts are recorded as one ``service_stop`` line --
    including a service the probe did not deliver, whose facts are its probe
    outcome and zero calls -- and no closing contact is made with any service
    (GM-Q-3).
    """

    def __init__(
        self,
        served: Sequence[_ServedService],
        probed: Sequence[ServiceBridge],
        log: CallLog,
        *,
        limits: BridgeLimits = LIMITS,
        force_exit: Callable[[int], object] = os._exit,
    ) -> None:
        self._served = list(served)
        self._probed = list(probed)
        self._log = log
        self._limits = limits
        self._force_exit = force_exit
        self._stop_lock = threading.Lock()
        # Released once, when the serving loop has returned; the lifeline
        # watcher acquires it with the exit grace as its bound. A counting
        # semaphore rather than an event, because GM-R14's name guard forbids
        # this module every tool name of the reference surface, and an event
        # is waited on by one of them.
        self._returned = threading.Semaphore(0)

    # ---- lifecycle ----

    def run(self, lifeline_fd: int) -> int:
        wake_read, wake_write = os.pipe()
        threading.Thread(target=self._watch_lifeline, args=(lifeline_fd, wake_write), daemon=True).start()
        try:
            self._serve(wake_read)
            status = 0
        except Exception as error:  # every unexpected failure ends as one bounded fatal line
            self._stop('fatal', exception=type(error).__name__,
                       message=bounded_text(valid_text(str(error)), FATAL_MESSAGE_CHARS))
            status = 1
        finally:
            self._returned.release()
            for service in self._served:
                if service.connection is not None:
                    service.connection.close()
                service.socket.listener.close()
            os.close(wake_read)
        return status

    def _watch_lifeline(self, lifeline_fd: int, wake_fd: int) -> None:
        """Wait for the lifeline's end of file, record the facts and the
        ``exit`` line, wake the serving loop and, should it be inside a call,
        end the process after `EXIT_GRACE_SECONDS`."""
        while True:
            try:
                if not os.read(lifeline_fd, 4096):
                    break
            except OSError:
                break
        self._stop('exit')
        try:
            os.write(wake_fd, b'x')
        except OSError:
            pass  # the serving loop has already returned
        finally:
            os.close(wake_fd)
        if not self._returned.acquire(timeout=EXIT_GRACE_SECONDS):
            self._force_exit(0)

    def _stop(self, kind: str, **values: object) -> None:
        """Record every service's facts, then the one terminal line, close the
        log and remove the socket names; the first caller wins.

        The per-service ``service_stop`` lines are written before the log is
        closed and outside its lock, because each takes the lock itself; the
        terminal line's counts are then exact under the lock."""
        if not self._stop_lock.acquire(blocking=False):
            return
        for bridge in self._probed:
            bridge.stop()
        acquired = self._log.lock.acquire(timeout=LOG_LOCK_WAIT_SECONDS)
        try:
            if acquired:
                if kind == 'exit':
                    values = {
                        'services': len(self._probed), 'delivered': len(self._served),
                        'calls': sum(bridge.facts()['calls'] for bridge in self._probed),
                        'refused_connections': sum(service.refused_connections for service in self._served),
                    }
                self._log.write_locked(kind, **values)
            self._log.closed = True
        finally:
            if acquired:
                self._log.lock.release()
        for service in self._served:
            service.socket.remove()

    # ---- connections ----

    def _serve(self, wake_fd: int) -> None:
        # Within one wake-up the open connections go first, as in the existing
        # sidecars: a client that closed and reconnected has its end of file
        # handled before its new connection is accepted.
        order = {'wake': 0, 'connection': 1, 'listener': 2}
        with selectors.DefaultSelector() as selector:
            selector.register(wake_fd, selectors.EVENT_READ, ('wake', None))
            for service in self._served:
                selector.register(service.socket.listener, selectors.EVENT_READ, ('listener', service))
            while True:
                for key, _ in sorted(selector.select(), key=lambda item: order[item[0].data[0]]):
                    kind, service = key.data
                    if kind == 'wake':
                        return
                    if kind == 'listener':
                        self._accept(selector, service)
                    elif service.connection is not None:
                        self._receive(selector, service)

    def _accept(self, selector: selectors.BaseSelector, service: _ServedService) -> None:
        try:
            connection, _ = service.socket.listener.accept()
        except (BlockingIOError, InterruptedError, ConnectionAbortedError):
            return
        if service.connection is not None or service.accepted >= MAX_CONNECTIONS:
            # Count first: the client's end of file must imply the counted refusal.
            service.refused_connections += 1
            connection.close()
            return
        connection.setblocking(True)
        service.accepted += 1
        service.connection = connection
        service.session = _ProviderSession()
        self._log.write('connect', service=service.name)
        selector.register(connection, selectors.EVENT_READ, ('connection', service))

    def _close(self, selector: selectors.BaseSelector, service: _ServedService) -> None:
        connection, service.connection = service.connection, None
        if connection is not None:
            selector.unregister(connection)
            connection.close()

    def _send(self, selector: selectors.BaseSelector, service: _ServedService, data: bytes) -> bool:
        try:
            service.connection.sendall(data)
            return True
        except OSError:
            self._close(selector, service)
            return False

    def _receive(self, selector: selectors.BaseSelector, service: _ServedService) -> None:
        try:
            data = service.connection.recv(_RECEIVE_BYTES)
        except OSError:
            data = b''
        if not data:
            self._close(selector, service)
            return
        session = service.session
        session.buffer += data
        while service.connection is not None:
            try:
                line = take_line(session.buffer, self._limits.request_bytes)
            except FrameTooLong:
                self._send(selector, service, error_response(
                    None, INVALID_REQUEST,
                    f'a request line exceeds {self._limits.request_bytes} bytes; the connection is closed'))
                self._close(selector, service)
                return
            if line is None:
                return
            answer = self._handle(service, decode_message(line))
            if answer is not None and not self._send(selector, service, answer):
                return

    # ---- the MCP subset ----

    def _handle(self, service: _ServedService, incoming: Incoming) -> bytes | None:
        if incoming.kind == 'ignored':
            return None
        if incoming.kind == 'invalid':
            return error_response(incoming.id, *incoming.error)
        if incoming.kind == 'notification':
            if incoming.method == 'notifications/initialized' and service.session.initialized:
                service.session.notified = True
            return None  # any other notification is ignored
        try:
            if incoming.method == 'initialize':
                result = self._initialize(service, incoming.params)
            elif incoming.method == 'ping':
                result = {}
            elif incoming.method == 'tools/list':
                result = self._list_tools(service, incoming.params)
            elif incoming.method == 'tools/call':
                result = self._call_tool(service, incoming.params)
            else:
                raise _RequestError(METHOD_NOT_FOUND, 'method not found')
        except _RequestError as error:
            return error_response(incoming.id, error.code, error.message)
        return response(incoming.id, result)

    def _initialize(self, service: _ServedService, params: object) -> dict[str, Any]:
        if service.session.initialized:
            raise _RequestError(INVALID_REQUEST, 'initialize was already answered on this connection')
        if not isinstance(params, dict) or not isinstance(params.get('protocolVersion'), str):
            raise _RequestError(INVALID_PARAMS, 'initialize needs params with a string protocolVersion')
        offered = params['protocolVersion']
        answered = offered if offered in PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
        client = params.get('clientInfo')
        client = client if isinstance(client, dict) else {}

        def client_text(name: str) -> str | None:
            value = client.get(name)
            return bounded_text(valid_text(value), CLIENT_TEXT_CHARS) if isinstance(value, str) else None

        # The provider's own initialize, kept apart from the bridge's
        # ``initialize`` toward the service: one log, two directions, never
        # one kind for both (the GM-S3 design note's log table).
        self._log.write('provider_initialize', service=service.name,
                        offered_version=bounded_text(valid_text(offered), CLIENT_TEXT_CHARS),
                        answered_version=answered, client_name=client_text('name'),
                        client_version=client_text('version'))
        service.session.initialized = True
        return {'protocolVersion': answered, 'capabilities': {'tools': {}},
                'serverInfo': {'name': service.name, 'version': VERSION}}

    def _list_tools(self, service: _ServedService, params: object) -> dict[str, Any]:
        if not service.session.initialized:
            raise _RequestError(NOT_INITIALIZED, 'the server has not answered initialize on this connection')
        if params is not None and not isinstance(params, dict):
            raise _RequestError(INVALID_PARAMS, 'tools/list params must be an object')
        surface = service.bridge.surface
        # The frozen surface and nothing else: taken once at the probe,
        # bounded, digested and never refreshed while the invocation runs
        # (SC-10). The descriptions are the service's text, carried as data.
        tools = [] if surface is None else surface.definitions()
        if not service.session.listed:
            service.session.listed = True
            self._log.write('provider_tools_listed', service=service.name, tools=len(tools),
                            initialized_notification=service.session.notified)
        return {'tools': tools}

    def _call_tool(self, service: _ServedService, params: object) -> dict[str, Any]:
        if not service.session.initialized:
            raise _RequestError(NOT_INITIALIZED, 'the server has not answered initialize on this connection')
        if not isinstance(params, dict) or not isinstance(params.get('name'), str):
            raise _RequestError(INVALID_PARAMS, 'tools/call needs params with a string name')
        if not self._log.available or self._log.closed:
            return tool_result(_LOG_UNAVAILABLE_TEXT, True)
        # The core answers: it checks the frozen surface and the budgets,
        # forwards with the per-call time, bounds and classifies the answer,
        # writes the ``call`` line and only then answers.
        return service.bridge.call(params['name'], params.get('arguments'))


# -- the entry point --------------------------------------------------------------

def _to_devnull(fd: int) -> None:
    devnull = os.open(os.devnull, os.O_WRONLY | os.O_CLOEXEC)
    os.dup2(devnull, fd)
    os.close(devnull)


def probe_services(
    grant: BridgeGrant, channel: str, log: CallLog, *, limits: BridgeLimits = LIMITS,
    bridge_factory: Callable[..., ServiceBridge] | None = None,
) -> tuple[list[_ServedService], list[ServiceBridge]]:
    """Probe every declared service once and bind a socket for each available
    one; return the delivered services and every probed bridge.

    The probe is the design's start sequence (connect, initialize, list,
    bound, freeze, digest, record) and its outcome is one of the four of
    `StartOutcome`. *Nothing is decided here*: a service that is not available
    gets no socket and no relay, and whether the dispatch is then refused as
    not started or the Hop runs without that service is the Coordinator's
    availability policy, which reads the recorded outcome.
    """
    factory = bridge_factory or ServiceBridge
    served: list[_ServedService] = []
    probed: list[ServiceBridge] = []
    try:
        for service in grant.services:
            bridge = factory(service.declaration, service.credential(), log, limits=limits)
            probed.append(bridge)
            if bridge.start().available:
                served.append(_ServedService(
                    bridge, bind_channel_socket(channel, socket_name(service.declaration.name))))
    except BaseException:
        # A socket this probe bound before it failed leaves no name behind:
        # the caller has no served list yet to clean up for it.
        for item in served:
            item.socket.listener.close()
            item.socket.remove()
        raise
    return served, probed


def main() -> int:
    """Probe, serve until the lifeline ends, and return the exit status: 0
    graceful, 1 when the start failed or an unexpected exception ended the
    process (with a ``fatal`` line whenever the call log could be opened).

    The sequence is the two existing sidecars': the start record on standard
    input, the work before ``ready`` -- here the probe of every declared
    service, as the retrieval sidecar builds its snapshot before ``ready`` --,
    exactly one ``ready`` line, and then no pipe is written again.
    """
    # A file-size limit makes a log write fail with EFBIG instead of killing
    # the process, so it is refused log_unavailable like any failed write.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    _to_devnull(2)
    try:
        start = parse_start(read_start_line(0))
        log = CallLog(CallLog.open(start.grant.call_log), log_identity(start.grant))
    except Exception:
        return 1  # nothing to record into
    served: list[_ServedService] = []
    try:
        served, probed = probe_services(start.grant, start.channel, log)
        try:
            os.write(1, READY_LINE)
            _to_devnull(1)
        except BaseException:
            for service in served:
                service.socket.remove()
            raise
    except Exception as error:
        log.write('fatal', exception=type(error).__name__,
                  message=bounded_text(valid_text(str(error)), FATAL_MESSAGE_CHARS))
        for service in served:
            service.socket.remove()
        return 1
    return BridgeServer(served, probed, log).run(0)


if __name__ == '__main__':
    raise SystemExit(main())
