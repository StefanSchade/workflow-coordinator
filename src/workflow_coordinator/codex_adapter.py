"""Codex CLI transport adapter and its OpenAI strict-schema projection.

This module owns Codex argv/process behavior.  The schema a launch writes for
Codex is the shared closed envelope of ``structured_result_schema``
(`structured_result_envelope_openai_schema`); the module's own per-family
projection from canonical semantic facts in ``serialization`` is not used by
the launch.  It neither parses nor accepts a semantic RoutingResult.
"""

from __future__ import annotations

import contextlib
import json
import os
import copy
import signal
import subprocess
from dataclasses import dataclass, replace
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, ClassVar

from .adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    AgentExecutionOutcome,
    AgentExecutionRequest,
    ExecutionNotStartedError,
    Invocation,
)
from .execution_boundary import EXTERNAL_SCRATCH_DESTINATION
from .git_read_server import GitReadEndpoint
from .mcp_bridge import BridgeEndpoint
from .mcp_sidecar_common import SidecarEndpoint
from .retrieval_server import RetrievalEndpoint
from .execution_launcher import (
    BUBBLEWRAP,
    DIRECT,
    BoundaryGrant,
    LaunchPlan,
    close_started_signal_write_end,
    create_work_area,
    direct_grant,
    finish,
    open_started_signal,
    prepare,
    provider_started,
    provider_state_area_name,
    release_work_area,
    work_area_name,
    work_area_root,
)
from .persistence import atomic_write_json, atomic_write_text
from .serialization import (
    ESCALATION_KINDS,
    ESCALATION_REQUIRED_KEYS,
    COMMIT_INTENT_REQUIRED_KEYS,
    EXISTING_FINDING_DELTA_KEYS,
    FINDING_CITATION_KEYS,
    FINDING_TRANSITION_KEYS,
    NEW_FINDING_DELTA_KEYS,
    NEW_FINDING_DELTA_V2_KEYS,
    ROUTING_RESULT_REQUIRED_KEYS,
    ROUTING_RESULT_V2_REQUIRED_KEYS,
)
from .model import (
    ConvergenceAssessmentResult,
    CoverageDisposition,
    DiagnosisClassification,
    FindingState,
    NO_USAGE_REPORTED,
    Outcome,
    ResultContractKind,
    UsageRecord,
    admits_result_contract_version,
    coerce_token_count,
    usage_coverage_for,
    StrategyAssessmentResult,
    StrategyRevisionKind,
)
from .resource_plan import (
    CODEX_CLI,
    CredentialPlacement,
    DevelopmentPlan,
    ProviderStateDeclaration,
    compose_environment,
    provider_state_required,
    validate_adapter_environment_names,
    work_area_required,
)
from .structured_result_schema import (
    COMMIT_INTENT_PATHS_DESCRIPTION,
    StructuredResultSchemaError,
    structured_result_envelope_schema,
)


class CodexCliError(ExecutionNotStartedError, RuntimeError):
    """A local pre-launch Codex setup or launch failure."""


# The names the Codex adapter declares beyond the WFC base (`PATH`, `HOME`,
# `USER`, `LANG`) and the scratch variables; nothing else of the launch
# environment reaches the Codex process (D5 of
# `docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc`). What the CLI
# needs to start, reach its model endpoint and run commands:
#
# * the proxy variables, in both spellings, because the provider's network
#   client and the commands it runs honour either;
# * the CA-bundle overrides `SSL_CERT_FILE`, `SSL_CERT_DIR` and Codex's own
#   `CODEX_CA_CERTIFICATE`, for a host behind a TLS-intercepting proxy;
# * the locale `LC_ALL`, `LC_CTYPE` beside the base's `LANG`.
#
# No credential (Codex reads its file credential through `HOME` under
# `direct` and, under `bubblewrap`, at its placement in the provider-state
# area below; an API key in the environment is not part of WFC's provider
# contract), no `CODEX_HOME` copied from the launch environment (under
# `bubblewrap` `PROVIDER_STATE` assigns it; under `direct` Codex keeps its own
# home), no loader or runtime injection name. An assumption until the
# operator's real direct-mode Codex smoke confirms it; amend here only,
# `validate_adapter_environment_names` checks every entry.
ENVIRONMENT_NAMES: tuple[str, ...] = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "CODEX_CA_CERTIFICATE",
    "LC_ALL", "LC_CTYPE",
)

# The Codex adapter's provider-state declaration (slice S4 of
# `docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc`, closing
# `docs/backlog/BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc`). The Codex
# CLI needs a writable home even for `exec --ephemeral`, and the `bubblewrap`
# view has none. Under `bubblewrap` the Coordinator therefore creates a
# fresh, host-disk provider-state area per invocation, `CODEX_HOME` names its
# view destination, and the operator's authentication file
# (`WFC_BOUNDARY_AUTHENTICATION_PATH`) is bound read-only at `auth.json`
# inside it, where the CLI reads its file credential -- never copied, never
# writable. Under `direct` nothing of this applies (`provider_state_required`).
PROVIDER_STATE = ProviderStateDeclaration(
    adapter=CODEX_CLI,
    environment_name="CODEX_HOME",
    credential_placements=(CredentialPlacement("auth.json"),),
)

# Codex's native sandbox (`--sandbox`) as a fixed function of the boundary
# mode the adapter is constructed with (slice S4b of
# `docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc`, decision
# "codex-native-sandbox" under "boundary-modes"). Under `bubblewrap` Codex's nested sandbox cannot create
# its protected metadata mount targets (`<repository>/.agents`) in the
# repository WFC's view keeps read-only, so no command could run; WFC's view
# is the enforcing boundary there and Codex's own confinement is not
# requested. Under `direct` it stays `workspace-write`. No input selects
# another value; an unrecognised mode is refused, never defaulted.
NATIVE_SANDBOX: Mapping[str, str] = MappingProxyType({
    DIRECT: "workspace-write",
    BUBBLEWRAP: "danger-full-access",
})


def native_sandbox(mode: str) -> str:
    """The `--sandbox` value for one boundary mode; fails closed."""
    try:
        return NATIVE_SANDBOX[mode]
    except (KeyError, TypeError):
        raise ValueError(f"no Codex native sandbox for boundary mode {mode!r}") from None


class OpenAIStrictSchemaError(ValueError):
    """The Codex Structured Outputs projection leaves the supported subset."""


# ``description`` is the one annotation keyword: it carries a string only and
# never a schema node, so it cannot change the structure the checker walks.
_STRICT_KEYS = frozenset({
    "type", "additionalProperties", "required", "properties", "items", "enum", "anyOf",
    "description",
})


def assert_openai_strict_schema(schema: dict[str, Any]) -> None:
    """Check the documented strict subset used by this exact projection offline."""
    def walk(node: Any, location: str) -> None:
        if not isinstance(node, dict):
            raise OpenAIStrictSchemaError(f"{location}: schema node is not an object")
        unsupported = set(node) - _STRICT_KEYS
        if unsupported:
            raise OpenAIStrictSchemaError(f"{location}: unsupported keywords {sorted(unsupported)}")
        if "description" in node and not isinstance(node["description"], str):
            raise OpenAIStrictSchemaError(f"{location}: description must be a string")
        if "anyOf" in node:
            if set(node) != {"anyOf"}:
                raise OpenAIStrictSchemaError(f"{location}: composition must be a pure anyOf node")
            branches = node["anyOf"]
            if not isinstance(branches, list) or not branches:
                raise OpenAIStrictSchemaError(f"{location}: anyOf must have branches")
            for index, branch in enumerate(branches):
                walk(branch, f"{location}.anyOf[{index}]")
            return
        node_type = node.get("type")
        if node_type is None:
            raise OpenAIStrictSchemaError(f"{location}: explicit type is required")
        types = node_type if isinstance(node_type, list) else [node_type]
        if not types or not all(item in {"object", "array", "string", "integer", "boolean", "null"} for item in types):
            raise OpenAIStrictSchemaError(f"{location}: unsupported type")
        if "object" in types:
            properties = node.get("properties")
            if not isinstance(properties, dict) or node.get("additionalProperties") is not False:
                raise OpenAIStrictSchemaError(f"{location}: object must be strict")
            if set(node.get("required", [])) != set(properties):
                raise OpenAIStrictSchemaError(f"{location}: required must exactly cover properties")
            for name, child in properties.items():
                walk(child, f"{location}.properties.{name}")
        if "array" in types:
            if "items" not in node:
                raise OpenAIStrictSchemaError(f"{location}: array requires items")
            walk(node["items"], f"{location}.items")
    walk(schema, "$")


def _bounded(value: str, limit: int = 16_384) -> str:
    return value[-limit:]


_CODEX_USAGE_FIELDS = (
    "input_tokens", "output_tokens", "cached_input_tokens",
    "cache_write_input_tokens", "reasoning_output_tokens",
)


def _usage_from_stdout(stdout: str) -> UsageRecord:
    """Parse Codex's token usage from the full, un-bounded ``exec --json``
    stdout stream.

    Collects every ``turn.completed`` event's ``usage`` object across the
    whole invocation (Codex may emit more than one per invocation). Rule for
    multiple events, per field: sum across events only when every single
    event reports that field as a well-formed non-negative integer; if any
    event is missing it, has the wrong type, or the event itself is not a
    well-formed usage object, that one figure becomes unknown (``None``)
    rather than a guessed or partial sum -- never raises, never alters
    acceptance. A single event is the degenerate case of this same rule. No
    event at all (including fully malformed/truncated stdout) yields
    ``NO_USAGE_REPORTED``.
    """

    usage_events: list[object] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, ValueError, RecursionError):
            continue
        if isinstance(event, dict) and event.get("type") == "turn.completed":
            usage_events.append(event.get("usage"))
    if not usage_events:
        return NO_USAGE_REPORTED

    totals: dict[str, int | None] = {}
    for field_name in _CODEX_USAGE_FIELDS:
        total = 0
        well_formed = True
        for usage in usage_events:
            if not isinstance(usage, dict):
                well_formed = False
                break
            value = coerce_token_count(usage.get(field_name))
            if value is None:
                well_formed = False
                break
            total += value
        totals[field_name] = total if well_formed else None

    return UsageRecord(
        coverage=usage_coverage_for(totals["input_tokens"], totals["output_tokens"]),
        input_tokens=totals["input_tokens"],
        output_tokens=totals["output_tokens"],
        cache_read_tokens=totals["cached_input_tokens"],
        cache_creation_tokens=totals["cache_write_input_tokens"],
        reasoning_output_tokens=totals["reasoning_output_tokens"],
        # Codex's ``input_tokens`` already includes ``cached_input_tokens``
        # (cache read); unlike Claude, it is not reported net of cache.
        input_includes_cache_read=True,
        per_model=(),
    )


def routing_result_openai_schema(
    contract_version: int = 1, *, permitted_routes: tuple[str, ...]
) -> dict[str, Any]:
    """Project canonical RoutingResult facts into the Codex strict dialect."""
    return _result_openai_schema(contract_version, permit_v3=False, permitted_routes=permitted_routes)


def _result_openai_schema(
    contract_version: int, *, permit_v3: bool, permitted_routes: tuple[str, ...]
) -> dict[str, Any]:
    """Build the shared result projection for one already-admitted family."""
    if contract_version not in ({1, 2, 3} if permit_v3 else {1, 2}):
        raise OpenAIStrictSchemaError("unsupported RoutingResult contract version")
    if not permitted_routes:
        raise OpenAIStrictSchemaError(
            "requested_route enum requires at least one current-phase permitted route"
        )
    string_array = {"type": "array", "items": {"type": "string"}}
    new_finding = {
        "type": "object", "additionalProperties": False,
        "required": list(
            NEW_FINDING_DELTA_KEYS
            if contract_version == 1
            else NEW_FINDING_DELTA_V2_KEYS
        ),
        "properties": {
            "finding_id": {"type": "null"}, "invariant": {"type": "string"},
            "blocking": {"type": "boolean"},
            "proposed_state": {"type": "string", "enum": [state.value for state in FindingState]},
            "evidence_refs": string_array, "successor_ref": {"type": ["string", "null"]},
            "new_material_evidence": {"type": "boolean"},
        },
    }


    if contract_version in {2, 3}:
        new_finding["properties"]["local_ref"] = {"type": ["string", "null"]}
    existing_finding = {
        "type": "object", "additionalProperties": False, "required": list(EXISTING_FINDING_DELTA_KEYS),
        "properties": {
            "finding_id": {"type": "string"},
            "proposed_state": {"type": "string", "enum": [state.value for state in FindingState]},
            "evidence_refs": string_array, "successor_ref": {"type": ["string", "null"]},
            "new_material_evidence": {"type": "boolean"},
        },
    }
    if contract_version == 3:
        citation = {
            "type": "object", "additionalProperties": False,
            "required": list(FINDING_CITATION_KEYS),
            "properties": {
                "finding_id": {"type": "string"}, "evidence_refs": string_array,
            },
        }

        def target(properties: dict[str, Any]) -> dict[str, Any]:
            return {
                "type": "object", "additionalProperties": False,
                "required": list(properties), "properties": properties,
            }

        transition = {
            "type": "object", "additionalProperties": False,
            "required": list(FINDING_TRANSITION_KEYS),
            "properties": {
                "finding_id": {"type": "string"}, "evidence_refs": string_array,
                "target": {"anyOf": [
                    target({"state": {"type": "string", "enum": [FindingState.RESOLVED.value]}}),
                    target({"state": {"type": "string", "enum": [FindingState.RESIDUAL.value]}}),
                    target({
                        "state": {"type": "string", "enum": [FindingState.SUPERSEDED.value]},
                        "successor_ref": {"type": "string"},
                    }),
                    target({
                        "state": {"type": "string", "enum": [FindingState.OPEN.value]},
                        "new_material_evidence": {"type": "boolean"},
                    }),
                ]},
            },
        }
        finding = {"anyOf": [new_finding, citation, transition]}
    else:
        finding = {"anyOf": [new_finding, existing_finding]}
    escalation = {
        "type": "object", "additionalProperties": False, "required": list(ESCALATION_REQUIRED_KEYS),
        "properties": {"kind": {"type": "string", "enum": list(ESCALATION_KINDS)}, "question": {"type": "string"}},
    }
    commit_intent = {
        "type": "object", "additionalProperties": False,
        "required": list(COMMIT_INTENT_REQUIRED_KEYS),
        "properties": {
            "paths": {**string_array, "description": COMMIT_INTENT_PATHS_DESCRIPTION},
            "subject": {"type": "string"},
        },
    }
    properties = {
            "schema_version": {"type": "integer", "enum": [contract_version]},
            "outcome": {"type": "string", "enum": [outcome.value for outcome in Outcome]},
            "requested_route": {"type": "string", "enum": list(permitted_routes)}, "scope_changed": {"type": "boolean"},
            "requires_human": {"type": "boolean"}, "escalation": {"anyOf": [{"type": "null"}, escalation]},
            "findings": {"type": "array", "items": finding}, "claimed_commits": string_array,
            "commit_intent": {"anyOf": [{"type": "null"}, commit_intent]},
            "evidence_refs": string_array, "summary": {"type": "string"},
        }
    if contract_version in {2, 3}:
        coverage_claim = {
            "type": "object", "additionalProperties": False,
            "required": ["finding_id", "disposition", "evidence_refs"],
            "properties": {
                "finding_id": {"type": "string"},
                "disposition": {
                    "type": "string",
                    "enum": [item.value for item in CoverageDisposition],
                },
                "evidence_refs": string_array,
            },
        }
        assessment = {
            "type": "object", "additionalProperties": False,
            "required": ["finding_id", "correction_hop_id", "result", "evidence_refs"],
            "properties": {
                "finding_id": {"type": "string"},
                "correction_hop_id": {"type": "string"},
                "result": {
                    "type": "string",
                    "enum": [item.value for item in ConvergenceAssessmentResult],
                },
                "evidence_refs": string_array,
            },
        }
        diagnosis = {
            "type": "object", "additionalProperties": False,
            "required": ["escape_hop_id", "finding_ids", "classification", "analysis", "evidence_refs"],
            "properties": {"escape_hop_id": {"type": "string"}, "finding_ids": string_array,
                           "classification": {"type": "string", "enum": [item.value for item in DiagnosisClassification]},
                           "analysis": {"type": "string"}, "evidence_refs": string_array},
        }
        revision = {
            "type": "object", "additionalProperties": False,
            "required": ["escape_hop_id", "diagnosis_hop_id", "finding_ids", "kind", "plan", "evidence_refs"],
            "properties": {"escape_hop_id": {"type": "string"}, "diagnosis_hop_id": {"type": "string"},
                           "finding_ids": string_array, "kind": {"type": "string", "enum": [item.value for item in StrategyRevisionKind]},
                           "plan": {"type": "string"}, "evidence_refs": string_array},
        }
        strategy_assessment = {
            "type": "object", "additionalProperties": False,
            "required": ["escape_hop_id", "diagnosis_hop_id", "revision_hop_id", "finding_ids", "result", "evidence_refs"],
            "properties": {"escape_hop_id": {"type": "string"}, "diagnosis_hop_id": {"type": "string"},
                           "revision_hop_id": {"type": "string"}, "finding_ids": string_array,
                           "result": {"type": "string", "enum": [item.value for item in StrategyAssessmentResult]},
                           "evidence_refs": string_array},
        }
        properties.update({
            "coverage_claims": {"type": "array", "items": coverage_claim},
            "convergence_assessments": {"type": "array", "items": assessment},
            "diagnosis": {"anyOf": [{"type": "null"}, diagnosis]},
            "strategy_revision": {"anyOf": [{"type": "null"}, revision]},
            "strategy_assessment": {"anyOf": [{"type": "null"}, strategy_assessment]},
        })
    return {
        "type": "object", "additionalProperties": False,
        "required": list(
            ROUTING_RESULT_REQUIRED_KEYS
            if contract_version == 1
            else ROUTING_RESULT_V2_REQUIRED_KEYS
        ),
        "properties": properties,
    }


def projected_result_openai_schema(
    kind: ResultContractKind, contract_version: int, *, permitted_routes: tuple[str, ...]
) -> dict[str, Any]:
    """Project one selected semantic family without widening it to RoutingResult."""
    if kind is ResultContractKind.GENERIC_ROUTING_RESULT:
        return routing_result_openai_schema(contract_version, permitted_routes=permitted_routes)
    if kind not in {ResultContractKind.WORK_RESULT, ResultContractKind.REVIEW_VERDICT}:
        raise OpenAIStrictSchemaError(f"unsupported result contract kind: {kind}")
    if not admits_result_contract_version(kind, contract_version):
        raise OpenAIStrictSchemaError("unsupported result contract version")
    schema = copy.deepcopy(
        _result_openai_schema(contract_version, permit_v3=True, permitted_routes=permitted_routes)
    )
    result = schema["properties"]
    required = schema["required"]
    result.pop("outcome")
    required.remove("outcome")
    # Convergence records remain exclusively on the untouched generic family.
    for name in ("coverage_claims", "convergence_assessments", "diagnosis", "strategy_revision", "strategy_assessment"):
        result.pop(name, None)
        if name in required:
            required.remove(name)
    field, values = (
        ("status", [Outcome.COMPLETED.value, Outcome.BLOCKED.value])
        if kind is ResultContractKind.WORK_RESULT
        else ("verdict", ["accept", Outcome.CHANGES_REQUIRED.value])
    )
    result[field] = {"type": "string", "enum": values}
    required.append(field)
    return schema


def structured_result_envelope_openai_schema(
    invocation: Invocation, contract_version: int = 1,
    result_contract_kind: ResultContractKind = ResultContractKind.GENERIC_ROUTING_RESULT,
    *, permitted_routes: tuple[str, ...], finding_authority: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Return the shared closed WFC schema in Codex's strict dialect."""
    try:
        return structured_result_envelope_schema(
            invocation, contract_version, result_contract_kind,
            permitted_routes=permitted_routes, finding_authority=finding_authority,
        )
    except StructuredResultSchemaError as error:
        raise OpenAIStrictSchemaError(str(error)) from error


def _toml_string(value: str) -> str:
    """``value`` as a TOML basic string: quote and backslash escaped, every
    control character and DEL as ``\\uXXXX`` (TOML forbids them raw), every
    other character -- non-ASCII included -- as itself, so a path survives
    exactly."""
    escaped = []
    for character in value:
        if character in '"\\':
            escaped.append("\\" + character)
        elif ord(character) < 0x20 or ord(character) == 0x7F:
            escaped.append(f"\\u{ord(character):04x}")
        else:
            escaped.append(character)
    return '"' + "".join(escaped) + '"'


def _toml_array(values: tuple[str, ...]) -> str:
    return "[" + ",".join(_toml_string(value) for value in values) + "]"


@dataclass(frozen=True)
class CodexCliAdapter:
    """Concrete single-provider implementation of the execution port."""

    # Read by the Coordinator's dispatch frame (`operator._WorkAreaScope`),
    # which creates the declared area; never a consumer input (I-1).
    PROVIDER_STATE: ClassVar[ProviderStateDeclaration | None] = PROVIDER_STATE

    result_directory: Path
    model: str
    reasoning_effort: str
    executable: str = "codex"
    # None (the default) means today's unisolated behaviour; see the matching
    # field on ClaudeCliAdapter.
    boundary: BoundaryGrant | None = None
    # The invocation's resolved consumer declaration (S6); see the matching
    # field on ClaudeCliAdapter. With one, Codex gets a work area under
    # direct as well, and its temporary variables name it.
    development: DevelopmentPlan | None = None
    # FTR-WFC-GIT-READ-MCP-SIDECAR S3: the invocation's Git read endpoint,
    # set by the dispatch frame only where the capability is active; its one
    # launch change is the `-c mcp_servers.wfc_git.*` registration
    # (`git_read_arguments`). Under bubblewrap the fresh CODEX_HOME carries
    # no user MCP configuration. None (the default) launches as before.
    git_read: GitReadEndpoint | None = None
    # CX4 of FTR-WFC-CONTEXT-SCULPTING: the invocation's retrieval endpoint,
    # set by the dispatch frame only for a phase whose effective view has a
    # retrievable root; its one launch change is the
    # `-c mcp_servers.wfc_retrieval.*` block (`retrieval_arguments`),
    # appended after the unchanged `git_read_arguments` (CS-MD-10). None (the
    # default) launches as before.
    retrieval: RetrievalEndpoint | None = None
    # GM-S4b of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION: the
    # invocation's *delivered* external MCP services, set by the dispatch
    # frame from the probe's outcome only. Each is one more
    # `-c mcp_servers.<service>.*` block of the same shape, appended after the
    # unchanged Git read and retrieval blocks, in declaration order. Empty
    # (the default) launches as before.
    mcp_services: tuple[BridgeEndpoint, ...] = ()

    def __post_init__(self) -> None:
        if self.development is not None and not isinstance(self.development, DevelopmentPlan):
            raise ValueError("Codex CLI development must be a resolved DevelopmentPlan")
        for name, endpoint, kind in (("git_read", self.git_read, GitReadEndpoint),
                                     ("retrieval", self.retrieval, RetrievalEndpoint)):
            if endpoint is not None and not isinstance(endpoint, kind):
                raise ValueError(f"Codex CLI {name} must be a {kind.__name__}")
        if not isinstance(self.mcp_services, tuple) or not all(
                isinstance(endpoint, BridgeEndpoint) for endpoint in self.mcp_services):
            raise ValueError("Codex CLI mcp_services must be a tuple of BridgeEndpoint")
        servers = [endpoint.server for endpoint in self.mcp_services]
        if len(set(servers)) != len(servers):
            raise ValueError("Codex CLI mcp_services must name each service once")
        for name, value in (
            ("model", self.model),
            ("reasoning_effort", self.reasoning_effort),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Codex CLI {name} must be explicit and non-empty")
            if value.splitlines() != [value] or "\0" in value:
                raise ValueError(f"Codex CLI {name} must be a single-line value")
        validate_adapter_environment_names(CODEX_CLI, ENVIRONMENT_NAMES)

    def argv(self, request: AgentExecutionRequest, schema: Path, result: Path) -> tuple[str, ...]:
        # The native sandbox follows the mode this adapter was constructed
        # with (`NATIVE_SANDBOX`); `execute` launches under that same mode.
        # The network setting configures only `workspace-write`; under
        # `danger-full-access` it is inert and kept, so the vector differs
        # between the modes in the `--sandbox` value alone.
        mode = DIRECT if self.boundary is None else self.boundary.mode
        return (
            self.executable, "--ask-for-approval", "never", "exec", "--ephemeral", "--json",
            "--color", "never", "--sandbox", native_sandbox(mode), "--model", self.model,
            "-c", f'model_reasoning_effort="{self.reasoning_effort}"',
            "-c", "sandbox_workspace_write.network_access=true", *self.mcp_arguments(),
            "--cd", str(request.repository.resolve()),
            "--output-schema", str(schema), "--output-last-message", str(result), "-",
        )

    @property
    def endpoints(self) -> tuple[SidecarEndpoint, ...]:
        """The MCP endpoints this invocation holds, Git read first, then
        retrieval, then every delivered bridged service in declaration order:
        the sequence the registration is written for, once (GM-S1). Empty
        without one, and then the launch is as before."""
        return (
            *(endpoint for endpoint in (self.git_read, self.retrieval) if endpoint is not None),
            *self.mcp_services,
        )

    @staticmethod
    def _server_arguments(endpoint: SidecarEndpoint) -> tuple[str, ...]:
        """The ``-c mcp_servers.<server>.*`` registration of one endpoint: the
        relay as the stdio server, exactly the active tools, ``required=true``
        so a server that cannot start fails ``codex exec`` before the model
        runs (observed in OP-4a), and both provider timeouts. Values are TOML
        (`_toml_string`)."""
        prefix = f"mcp_servers.{endpoint.server}"
        settings = (
            ("command", _toml_string(endpoint.command)),
            ("args", _toml_array(endpoint.args)),
            ("enabled_tools", _toml_array(endpoint.tools)),
            ("required", "true"),
            ("startup_timeout_sec", str(endpoint.startup_timeout_seconds)),
            ("tool_timeout_sec", str(endpoint.timeout_seconds)),
        )
        arguments: list[str] = []
        for key, value in settings:
            arguments += ["-c", f"{prefix}.{key}={value}"]
        return tuple(arguments)

    def mcp_arguments(self) -> tuple[str, ...]:
        """The registration blocks of the endpoints this invocation holds, in
        their order: the Git read block unchanged, the retrieval block after
        it (CS-MD-10) and one block per delivered bridged service after those
        (GM-S4b). Empty without an endpoint."""
        return tuple(item for endpoint in self.endpoints for item in self._server_arguments(endpoint))

    def mcp_service_arguments(self) -> tuple[str, ...]:
        """The registration blocks of this invocation's delivered bridged
        services, empty without one, in the Git read block's shape: the
        service's own relay as the stdio server, exactly its declared tools,
        ``required=true`` as for every WFC server -- WFC decided at the probe
        that the service is delivered, so optionality is never a provider
        default -- and both provider timeouts above its declared per-call
        time."""
        return tuple(item for endpoint in self.mcp_services for item in self._server_arguments(endpoint))

    def git_read_arguments(self) -> tuple[str, ...]:
        """The Git read endpoint's registration, empty without one. Its
        startup timeout is its per-call timeout: the sidecar listens before
        the provider starts."""
        return () if self.git_read is None else self._server_arguments(self.git_read)

    def retrieval_arguments(self) -> tuple[str, ...]:
        """The retrieval endpoint's registration, empty without one, in the
        Git read block's shape: exactly the six tools, the startup timeout
        (the snapshot is built before the provider starts, so it does not
        count against it) and the per-call timeout above the sidecar's 30 s
        compute bound."""
        return () if self.retrieval is None else self._server_arguments(self.retrieval)

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        if request.result_contract != ROUTING_RESULT_ENVELOPE_CONTRACT:
            raise CodexCliError(f"unsupported result contract: {request.result_contract}")
        if request.result_contract_kind not in set(ResultContractKind):
            raise CodexCliError(f"unsupported result contract kind: {request.result_contract_kind}")
        if request.timeout_seconds <= 0:
            raise CodexCliError("timeout must be positive")
        if not admits_result_contract_version(
            request.result_contract_kind, request.contract_version
        ):
            raise CodexCliError("unsupported result contract version")
        if not request.permitted_routes:
            raise CodexCliError(
                "current phase has no permitted routes; refusing to dispatch an unroutable invocation"
            )
        grant = self.boundary if self.boundary is not None else direct_grant(request.repository.resolve())
        started_signal = None
        prepared = None
        own_area = None
        own_state = None
        staging_notes: tuple[str, ...] = ()
        try:
            try:
                invocation = request.invocation
                developing = self.development is not None
                if work_area_required(CODEX_CLI, grant.mode, development=developing) \
                        and grant.external_scratch is None:
                    # Used outside the Coordinator's dispatch frame, which
                    # otherwise creates the work area and hands it over on
                    # the grant: provision one through the same mechanism.
                    # Under `direct` without a development declaration Codex
                    # references none (its temporary variables stay the
                    # launch environment's), so none is made.
                    own_area = create_work_area(work_area_root(), work_area_name(
                        CODEX_CLI, invocation.run_id, invocation.hop_id, invocation.invocation_id))
                    grant = replace(grant, external_scratch=own_area.path)
                if provider_state_required(CODEX_CLI, grant.mode, PROVIDER_STATE) \
                        and grant.provider_state is None:
                    # Likewise the provider-state area (S4) and its declared
                    # credential placement, outside the dispatch frame.
                    own_state = create_work_area(work_area_root(), provider_state_area_name(
                        CODEX_CLI, invocation.run_id, invocation.hop_id, invocation.invocation_id))
                    grant = replace(grant, provider_state=own_state.path,
                                    credential_placement=PROVIDER_STATE.credential_placement)
                started_signal = open_started_signal() if grant.mode == BUBBLEWRAP else None
                schema = self.result_directory / "structured-result.schema.json"
                result = self.result_directory / "result-message.json"
                atomic_write_json(
                    schema,
                    structured_result_envelope_openai_schema(
                        request.invocation, request.contract_version, request.result_contract_kind,
                        permitted_routes=request.permitted_routes,
                        finding_authority=request.finding_authority,
                    ),
                )
                atomic_write_text(result, "")
                # D5: the composed environment, never the inherited one. The
                # work area is the child's scratch at /tmp/s under bubblewrap
                # (under direct, with a development declaration, its host
                # path), and CODEX_HOME names the provider-state area (S4).
                if grant.mode == BUBBLEWRAP:
                    scratch = str(EXTERNAL_SCRATCH_DESTINATION)
                elif developing:
                    scratch = str(grant.external_scratch)
                else:
                    scratch = None
                environment = dict(compose_environment(
                    adapter=CODEX_CLI, mode=grant.mode, launch_environment=os.environ,
                    declared_names=ENVIRONMENT_NAMES, scratch=scratch,
                    provider_state=PROVIDER_STATE, development=self.development,
                ).environment)
                plan = LaunchPlan(
                    grant, self.argv(request, schema, result), None, environment,
                    status_fd=None if started_signal is None else started_signal.write_fd,
                )
                prepared = prepare(plan)
                child = subprocess.Popen(
                    prepared.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, start_new_session=True, env=prepared.environment,
                    pass_fds=() if started_signal is None else (started_signal.write_fd,),
                )
            except (OSError, ValueError) as error:
                raise CodexCliError("local pre-acceptance executable launch failure") from error
            finally:
                if started_signal is not None:
                    close_started_signal_write_end(started_signal)
            try:
                stdout, stderr = child.communicate(request.prompt, timeout=request.timeout_seconds)
                timed_out = False
            except subprocess.TimeoutExpired:
                timed_out = True
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    stdout, stderr = child.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    stdout, stderr = child.communicate()
            started = provider_started(started_signal) if started_signal is not None else True
            if not timed_out and child.returncode != 0 and not started:
                # The started-signal pipe never received an `exit-code`
                # document: bwrap's own setup failed before Codex ever ran
                # (not-started), proven by a descriptor the confined process
                # can neither write nor withdraw -- never by guessing from
                # stderr text.
                raise CodexCliError("execution boundary failed before the provider started")
        finally:
            if started_signal is not None:
                with contextlib.suppress(OSError):
                    os.close(started_signal.read_fd)
            # The process has exited (or never started): carry authorized
            # staged files back and drop the staging directory, before the
            # caller observes the repository.
            staging_notes = finish(prepared)
            # Fail closed: raises `WorkAreaCleanupError` rather than leaving
            # an area behind silently; the other area is removed regardless.
            try:
                if own_state is not None:
                    release_work_area(own_state)
            finally:
                if own_area is not None:
                    release_work_area(own_area)
        candidate = result.read_text(encoding="utf-8") or None
        usage = _usage_from_stdout(stdout)
        diagnostics = () if child.returncode == 0 and not timed_out else (
            "Codex CLI timed out" if timed_out else f"Codex CLI exited {child.returncode}",
        )
        diagnostics += staging_notes
        return AgentExecutionOutcome(
            candidate, child.returncode, timed_out, _bounded(stdout), _bounded(stderr), diagnostics,
            usage=usage,
        )
