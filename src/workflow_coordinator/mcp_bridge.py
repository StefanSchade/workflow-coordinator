"""The generic MCP bridge's core: the start probe, the frozen tool surface,
the bounds, the error classes and the call log of one declared external MCP
service.

Slice GM-S3 of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION (design:
``docs/warm_storage/post-beta-planning/generic-mcp-integration/
generic-mcp-integration.adoc``, sections "The proposed bridge", "Limits",
"Timeouts and error classification", "Six facts and their owners" and "Call log
and Run evidence"; the slice is ``implementation-slices.adoc#gm-s3`` and its
design note ``gm-s3-design-note.adoc``). Its security, authorization and
evidence requirements (MS-1 to MS-11) are owned by
FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE; the availability policy it
records facts for is owned by FTR-WFC-CAPABILITY-AVAILABILITY-POLICY and was
decided on 2026-12-17 as GM-Q-1 R3.

*Inert.* Nothing imports this module: no adapter, no operator, no dispatch
frame, no Consumer Config, no plan and no execution envelope knows it, and no
launch changes because it exists (GM-R13). The declaration, the dispatch-frame
scope, the provider-side registration and the availability behaviour at
dispatch are a later, separately authorized slice; a launch without a bridged
service stays byte for byte what it is.

What is here, and where the line runs:

* `ServiceBridge` is one declared service's whole WFC-side behaviour: the
  start probe with its four outcomes, the bounded and frozen tool surface with
  its digest, call handling with every bound of `LIMITS`, the error classes,
  the call-log lines written *before* each answer, and the facts the six-fact
  policy needs. It answers with an MCP tool result and decides nothing beyond
  its own bounds.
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
availability*: that is a start precondition of the later slice's dispatch, it
is never shown to the agent, and no rule here derives anything from a call
count (GM-R15).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
import secrets
import time
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit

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
    LOG_UNAVAILABLE,
    CallLog,
    bounded_text,
    valid_text,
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
