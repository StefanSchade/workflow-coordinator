"""Declaration of generic external MCP services (GM-S4a).

Slice GM-S4a of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION: the
*declaration* half. Deterministic, without a provider, a bridge process, a
network or a real ``bwrap``:

* TD-1 -- the Consumer Config key ``mcp_services`` and every malformed
  declaration refused by name; the envelope byte-identical without it and
  pinned, normalized and sorted with it; the strict envelope parser; the
  reserved-name and reserved-prefix refusals (GM-Q-5); ``wfc resume``'s
  drift refusal;
* TD-2 -- the Commission's ``required_service_availability``, its parse, its
  compilation per phase and the plan-time refusal of a requirement outside an
  authorization (`MCP_SERVICE_NOT_AUTHORIZED`);
* TD-3 -- the plan display: declared facts per phase, the credential by
  reference only, never a secret, and what the display says happens at
  dispatch;
* TD-4 -- the declaration's reach: which production modules read the
  declaration at all, that the declaration path itself reaches no bridge
  code, and that an adapter holds a service only when the dispatch frame sets
  one;
* TD-5 -- the figures and names this slice owns, pinned against the bridge
  core and against WFC's own servers so the two sides cannot drift.

_Updated by GM-S4b (the dispatch half), in the three places where a pin of
this file states what GM-S4a did not yet do: the plan display's closing lines
(TD-3), the list of modules that may read the declaration and the adapters'
fields (TD-4). Each pin is narrowed to the new truth, never removed; what
GM-S4b itself adds -- the probe, the availability matrix, the registration,
the context lines, the diagnostics, the archive entry -- is pinned in
``test_mcp_service_dispatch.py``, ``test_mcp_bridge_server.py`` and
``test_mcp_service_dispatch_frame.py``._
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml

from workflow_coordinator import mcp_bridge
from workflow_coordinator.commissioning import CommissionError, compile_commission
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.frontdoor import plan as plan_module
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml, resolve_execution
from workflow_coordinator.frontdoor.journal import JournalRecord
from workflow_coordinator.frontdoor.request import consumer_request_from_yaml
from workflow_coordinator.git_read_server import SERVER_NAME as GIT_READ_SERVER_NAME
from workflow_coordinator.model import (
    MCP_CALL_TIMEOUT_DEFAULT_SECONDS,
    MCP_CALL_TIMEOUT_MAXIMUM_SECONDS,
    MCP_CREDENTIAL_PREFIX,
    MCP_CREDENTIAL_REFERENCE_UNRESERVED,
    MCP_REQUIRED_AVAILABILITY_KEY,
    MCP_SERVICE_NAME_RESERVED,
    MCP_SERVICE_NOT_AUTHORIZED,
    MCP_SERVICE_TOOLS_LIMIT,
    MCP_SERVICES_KEY,
    MCP_SERVICES_LIMIT,
    RESERVED_SERVICE_NAMES,
    McpServiceDeclaration,
    reserved_service_name,
)
from workflow_coordinator.operator import MCP_BRIDGE_PREREQUISITES
from workflow_coordinator.resource_plan import RESERVED_ENVIRONMENT_NAMES, ReservedClass
from workflow_coordinator.retrieval_server import SERVER_NAME as RETRIEVAL_SERVER_NAME
from workflow_coordinator.serialization import (
    ValidationError,
    mcp_services_from_data,
    run_execution_configuration_from_yaml,
    workflow_profile_from_yaml,
)
from tests.unit.test_frontdoor_init_plan import _TASK_TEXT, _plan_args, _run, git, repository  # noqa: F401

pytestmark = pytest.mark.ftr("FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION")

PHASES = ("implement", "broad_review", "correct", "focused_review")

BASE_CONFIG = """schema_version: 2
repository_name: demo
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 4
default_execution: {adapter: claude_cli, model: fixture-model, reasoning: high}
"""

# The envelope of BASE_CONFIG as every Runtime before GM-S4a resolved it.
UNDECLARED_ENVELOPE = """schema_version: 2
phase_bindings:
  broad_review:
    adapter: claude_cli
    model: fixture-model
    reasoning: high
  correct:
    adapter: claude_cli
    model: fixture-model
    reasoning: high
  focused_review:
    adapter: claude_cli
    model: fixture-model
    reasoning: high
  implement:
    adapter: claude_cli
    model: fixture-model
    reasoning: high
"""

CREDENTIAL = f"{MCP_CREDENTIAL_PREFIX}KNOWLEDGE_TOKEN_FILE"
ADDRESS = "http://knowledge.homelab:8080/mcp"
KNOWLEDGE = {
    "address": ADDRESS,
    "transport": "http",
    "tools": ["find_documents", "get_document"],
    "credential": CREDENTIAL,
}


def _literal(message: str) -> str:
    return "".join("\\" + character if character in ".^$*+?()[]{}|\\" else character for character in message)


def _config(services: object = None, *, boundary: str | None = "bubblewrap", extra: str = "") -> str:
    text = BASE_CONFIG + (f"boundary: {boundary}\n" if boundary else "") + extra
    if services is not None:
        text += yaml.safe_dump({MCP_SERVICES_KEY: services}, sort_keys=False)
    return text


def _envelope(services: object = None, *, boundary: str | None = "bubblewrap", extra: str = ""):
    return resolve_execution(
        consumer_config_from_yaml(_config(services, boundary=boundary, extra=extra)), {}, PHASES)


# -- TD-1: the Consumer Config key, the envelope and resume --------------------

@pytest.mark.parametrize("boundary", [None, "bubblewrap"])
def test_an_undeclared_envelope_and_its_digest_are_byte_identical(boundary):
    """GM-R13: declaring nothing changes nothing -- not one byte of the
    envelope, and so not the digest a Run is authorized on."""
    envelope = _envelope(boundary=boundary)
    expected = UNDECLARED_ENVELOPE + ("boundary: bubblewrap\n" if boundary else "")
    assert envelope.text == expected
    assert envelope.digest == hashlib.sha256(expected.encode("utf-8")).hexdigest()
    assert envelope.configuration.mcp_services == ()
    assert MCP_SERVICES_KEY not in envelope.text
    assert consumer_config_from_yaml(BASE_CONFIG).mcp_services == ()


def test_a_declaration_is_pinned_normalized_after_everything_else_and_moves_the_digest():
    plain = _envelope()
    declared = _envelope({"knowledge": KNOWLEDGE})
    pinned = (
        "mcp_services:\n"
        "  knowledge:\n"
        f"    address: {ADDRESS}\n"
        "    transport: http\n"
        "    tools:\n"
        "    - find_documents\n"
        "    - get_document\n"
        f"    credential: {CREDENTIAL}\n"
    )
    assert declared.text == plain.text + pinned
    assert declared.digest != plain.digest
    parsed = run_execution_configuration_from_yaml(declared.text)
    expected = McpServiceDeclaration(
        name="knowledge", address=ADDRESS, transport="http",
        tools=("find_documents", "get_document"), credential=CREDENTIAL)
    assert parsed.mcp_services == (expected,)
    assert consumer_config_from_yaml(_config({"knowledge": KNOWLEDGE})).mcp_services == (expected,)
    assert parsed.sha256 == declared.digest


def test_an_omitted_optional_fact_stays_omitted_and_a_stated_one_is_pinned():
    """Only what the operator stated is pinned, so a declaration that states
    nothing optional keeps the bytes it had before the optional facts
    existed."""
    digest = "a" * 64
    stated = _envelope({"knowledge": {
        **KNOWLEDGE, "phases": ["implement"], "call_timeout_seconds": 45,
        "log_arguments": True, "pinned_digest": digest}})
    data = yaml.safe_load(stated.text)[MCP_SERVICES_KEY]["knowledge"]
    assert list(data) == [
        "address", "transport", "tools", "credential", "phases", "call_timeout_seconds",
        "log_arguments", "pinned_digest"]
    assert data["phases"] == ["implement"] and data["call_timeout_seconds"] == 45.0
    assert data["log_arguments"] is True and data["pinned_digest"] == digest
    default = yaml.safe_load(_envelope({"knowledge": KNOWLEDGE}).text)[MCP_SERVICES_KEY]["knowledge"]
    assert list(default) == ["address", "transport", "tools", "credential"]
    service = run_execution_configuration_from_yaml(stated.text).mcp_services[0]
    assert service.call_timeout_seconds == 45.0 and service.log_arguments is True
    assert service.pinned_digest == digest


def test_the_declared_timeout_default_is_not_pinned_even_when_stated():
    """The default spelled out and the default omitted are the same
    declaration, so they pin one digest."""
    stated = _envelope({"knowledge": {**KNOWLEDGE, "call_timeout_seconds": MCP_CALL_TIMEOUT_DEFAULT_SECONDS}})
    assert stated.text == _envelope({"knowledge": KNOWLEDGE}).text
    assert stated.digest == _envelope({"knowledge": KNOWLEDGE}).digest


def test_two_spellings_of_one_declaration_pin_one_digest():
    first = _envelope({"knowledge": KNOWLEDGE, "quality": {**KNOWLEDGE, "credential": CREDENTIAL}})
    second = _envelope({"quality": {**KNOWLEDGE, "credential": CREDENTIAL}, "knowledge": KNOWLEDGE})
    assert first.text == second.text and first.digest == second.digest
    assert [service.name for service in first.configuration.mcp_services] == ["knowledge", "quality"]
    phases_first = _envelope({"knowledge": {**KNOWLEDGE, "phases": ["correct", "implement"]}})
    phases_second = _envelope({"knowledge": {**KNOWLEDGE, "phases": ["implement", "correct"]}})
    assert phases_first.text == phases_second.text


def test_the_declaration_follows_a_git_read_declaration():
    envelope = _envelope({"knowledge": KNOWLEDGE}, extra="git_read: {}\n")
    assert list(yaml.safe_load(envelope.text))[-2:] == ["git_read", MCP_SERVICES_KEY]


REFUSALS = [
    (None, "must be a mapping with string keys"),
    ([], "must be a mapping with string keys"),
    ({}, "must name at least one service (omit the key to declare none)"),
    ({"knowledge": {k: v for k, v in KNOWLEDGE.items() if k != "address"}},
     "is missing fields: address"),
    ({"knowledge": {k: v for k, v in KNOWLEDGE.items() if k != "transport"}},
     "is missing fields: transport"),
    ({"knowledge": {k: v for k, v in KNOWLEDGE.items() if k != "tools"}}, "is missing fields: tools"),
    ({"knowledge": {k: v for k, v in KNOWLEDGE.items() if k != "credential"}},
     "is missing fields: credential"),
    ({"knowledge": {**KNOWLEDGE, "endpoint": ADDRESS}}, "has unknown fields: endpoint"),
    ({"knowledge": {**KNOWLEDGE, "limits": {"answer_characters": 1}}}, "has unknown fields: limits"),
    ({"knowledge": {**KNOWLEDGE, "token": "secret"}}, "has unknown fields: token"),
    ({"knowledge": {**KNOWLEDGE, "correlation": True}}, "has unknown fields: correlation"),
    ({"knowledge": {**KNOWLEDGE, "address": "knowledge.homelab:8080"}},
     "address must be an http or https URL with a host"),
    ({"knowledge": {**KNOWLEDGE, "address": "ftp://knowledge.homelab/mcp"}},
     "address must be an http or https URL with a host"),
    ({"knowledge": {**KNOWLEDGE, "address": "http:///mcp"}},
     "address must be an http or https URL with a host"),
    ({"knowledge": {**KNOWLEDGE, "address": "http://user:pass@knowledge.homelab/mcp"}},
     "must not carry a credential in its authority"),
    ({"knowledge": {**KNOWLEDGE, "address": "http://knowledge.homelab/mcp#tools"}},
     "must not carry a fragment"),
    ({"knowledge": {**KNOWLEDGE, "address": "http://knowledge.homelab:port/mcp"}},
     "address has no valid port"),
    ({"knowledge": {**KNOWLEDGE, "address": "http://knowledge.homelab:99999/mcp"}},
     "address has no valid port"),
    ({"knowledge": {**KNOWLEDGE, "address": "http://a/mcp\nhttp://b/mcp"}},
     "address must be one single-line URL"),
    ({"knowledge": {**KNOWLEDGE, "address": 8080}}, "address must be one single-line URL"),
    ({"knowledge": {**KNOWLEDGE, "transport": "stdio"}}, "transport must be one of: http"),
    ({"knowledge": {**KNOWLEDGE, "transport": "https"}}, "transport must be one of: http"),
    ({"knowledge": {**KNOWLEDGE, "tools": []}}, "tools must be a non-empty list"),
    ({"knowledge": {**KNOWLEDGE, "tools": "find_documents"}}, "tools must be a non-empty list"),
    ({"knowledge": {**KNOWLEDGE, "tools": ["find_documents", "find_documents"]}},
     "tools names a tool more than once"),
    ({"knowledge": {**KNOWLEDGE, "tools": ["Find_Documents"]}}, "tools[0] must be a tool name matching"),
    ({"knowledge": {**KNOWLEDGE, "tools": ["get.document"]}}, "tools[0] must be a tool name matching"),
    ({"knowledge": {**KNOWLEDGE, "tools": ["get-document"]}}, "tools[0] must be a tool name matching"),
    ({"knowledge": {**KNOWLEDGE, "tools": [""]}}, "tools[0] must be a tool name matching"),
    ({"knowledge": {**KNOWLEDGE, "tools": [1]}}, "tools[0] must be a tool name matching"),
    ({"knowledge": {**KNOWLEDGE, "tools": ["a" * 49]}}, "tools[0] must be a tool name matching"),
    ({"knowledge": {**KNOWLEDGE, "tools": [f"tool_{index}" for index in range(MCP_SERVICE_TOOLS_LIMIT + 1)]}},
     f"tools names more than the {MCP_SERVICE_TOOLS_LIMIT} tools"),
    ({"knowledge": {**KNOWLEDGE, "phases": []}}, "phases must be a non-empty list"),
    ({"knowledge": {**KNOWLEDGE, "phases": "implement"}}, "phases must be a non-empty list"),
    ({"knowledge": {**KNOWLEDGE, "phases": ["implement", "implement"]}}, "phases names a phase more than once"),
    ({"knowledge": {**KNOWLEDGE, "phases": [" implement"]}}, "phases[0] must be a single-line phase name"),
    ({"knowledge": {**KNOWLEDGE, "phases": ["a\nb"]}}, "phases[0] must be a single-line phase name"),
    ({"knowledge": {**KNOWLEDGE, "call_timeout_seconds": 0}}, "call_timeout_seconds must be a number above 0"),
    ({"knowledge": {**KNOWLEDGE, "call_timeout_seconds": -1}}, "call_timeout_seconds must be a number above 0"),
    ({"knowledge": {**KNOWLEDGE, "call_timeout_seconds": MCP_CALL_TIMEOUT_MAXIMUM_SECONDS + 1}},
     "call_timeout_seconds must be a number above 0"),
    ({"knowledge": {**KNOWLEDGE, "call_timeout_seconds": True}}, "call_timeout_seconds must be a number above 0"),
    ({"knowledge": {**KNOWLEDGE, "call_timeout_seconds": "30"}}, "call_timeout_seconds must be a number above 0"),
    ({"knowledge": {**KNOWLEDGE, "log_arguments": "yes"}}, "log_arguments must be true or false"),
    ({"knowledge": {**KNOWLEDGE, "pinned_digest": "abc"}}, "pinned_digest must be a 64-character"),
    ({"knowledge": {**KNOWLEDGE, "pinned_digest": "A" * 64}}, "pinned_digest must be a 64-character"),
    ({"Knowledge": KNOWLEDGE}, "must be a service name matching"),
    ({"knowledge-service": KNOWLEDGE}, "must be a service name matching"),
    ({"1knowledge": KNOWLEDGE}, "must be a service name matching"),
    ({"k" * 33: KNOWLEDGE}, "must be a service name matching"),
    ({f"service_{index}": KNOWLEDGE for index in range(MCP_SERVICES_LIMIT + 1)},
     f"declares more than the {MCP_SERVICES_LIMIT} services"),
]


@pytest.mark.parametrize(("value", "message"), REFUSALS)
def test_every_malformed_declaration_is_a_named_refusal(value, message):
    with pytest.raises(ValidationError, match=_literal(message)):
        mcp_services_from_data(value)
    with pytest.raises(CommissionError, match=_literal(f"Consumer Config.{MCP_SERVICES_KEY}")):
        consumer_config_from_yaml(BASE_CONFIG + yaml.safe_dump({MCP_SERVICES_KEY: value}))


@pytest.mark.parametrize("name", ["wfc", "wfc_git", "wfc_retrieval", "wfc_anything", "wfc_"])
def test_a_service_name_wfc_reserves_is_refused_by_name(name):
    """A declared service is exposed as ``mcp__<service>__<tool>`` beside
    WFC's own servers; the reserved family keeps a consumer out of that
    space, now and for every later WFC-owned server."""
    with pytest.raises(ValidationError, match=_literal(f"refused ({MCP_SERVICE_NAME_RESERVED})")):
        mcp_services_from_data({name: KNOWLEDGE})
    with pytest.raises(CommissionError, match=_literal(MCP_SERVICE_NAME_RESERVED)):
        consumer_config_from_yaml(_config({name: KNOWLEDGE}))


@pytest.mark.parametrize("name", ["knowledge", "quality", "wf", "w", "git_read", "retrieval"])
def test_a_service_name_wfc_does_not_reserve_stays_declarable(name):
    assert reserved_service_name(name) is None
    assert mcp_services_from_data({name: KNOWLEDGE})[0].name == name


@pytest.mark.parametrize("credential", [
    "KNOWLEDGE_TOKEN_FILE", "WFC_KNOWLEDGE_TOKEN_FILE", "WFC_ANTHROPIC_API_KEY_FILE",
    "wfc_mcp_knowledge", "WFC_MCP_", "WFC_MCP_TOKEN-FILE", "/run/secrets/knowledge.token",
])
def test_a_credential_reference_outside_the_reserved_prefix_is_refused_by_name(credential):
    """GM-Q-5, decided 2026-12-17: one reserved prefix and nothing else. A
    freely named variable would not be covered by the reserved-name table, so
    a consumer declaration could pass it into a provider environment."""
    with pytest.raises(ValidationError, match=_literal(f"refused ({MCP_CREDENTIAL_REFERENCE_UNRESERVED})")):
        mcp_services_from_data({"knowledge": {**KNOWLEDGE, "credential": credential}})
    with pytest.raises(CommissionError, match=_literal(MCP_CREDENTIAL_REFERENCE_UNRESERVED)):
        consumer_config_from_yaml(_config({"knowledge": {**KNOWLEDGE, "credential": credential}}))


def test_the_credential_reference_prefix_is_reserved_runtime_control():
    """The other half of GM-Q-5: the prefix is in the code-owned
    reserved-name table, so no consumer declaration and no operator
    extra-name list can pass such a variable into a provider environment."""
    table = {entry.pattern: entry for entry in RESERVED_ENVIRONMENT_NAMES}
    entry = table[f"{MCP_CREDENTIAL_PREFIX}*"]
    assert entry.reserved_class is ReservedClass.RUNTIME_CONTROL and entry.owner is None
    assert entry.matches(CREDENTIAL)


def test_a_declaration_names_only_the_credential_and_never_a_path_or_a_value():
    """MS-2: nothing of the declaration can hold a secret. The credential is
    one variable *name*; a path or a value does not pass the grammar, and no
    other key admits a free string."""
    service = mcp_services_from_data({"knowledge": KNOWLEDGE})[0]
    assert service.credential == CREDENTIAL
    for secret in ("/run/secrets/token", "sk-not-a-real-token", "~/.token"):
        with pytest.raises(ValidationError):
            mcp_services_from_data({"knowledge": {**KNOWLEDGE, "credential": secret}})


def test_phases_must_name_executing_phases():
    with pytest.raises(CommissionError, match=_literal(
            f"{MCP_SERVICES_KEY}.knowledge.phases names unknown or nonexecuting phases in the selected "
            "program: deploy")):
        _envelope({"knowledge": {**KNOWLEDGE, "phases": ["implement", "deploy"]}})


def test_the_envelope_parser_stays_strict_and_format_1_carries_no_declaration():
    declared = _envelope({"knowledge": KNOWLEDGE}).text
    with pytest.raises(ValidationError, match=_literal(
            f"Run execution configuration.{MCP_SERVICES_KEY}.knowledge has unknown fields: token")):
        run_execution_configuration_from_yaml(declared + "    token: secret\n")
    with pytest.raises(ValidationError, match="tools names a tool more than once"):
        run_execution_configuration_from_yaml(
            declared.replace("    - get_document\n", "    - get_document\n    - get_document\n"))
    legacy = "schema_version: 1\nbindings:\n  worker: {adapter: codex_cli, model: m, reasoning: high}\n"
    assert run_execution_configuration_from_yaml(legacy).mcp_services == ()
    with pytest.raises(ValidationError, match=f"unknown fields: {MCP_SERVICES_KEY}"):
        run_execution_configuration_from_yaml(legacy + f"{MCP_SERVICES_KEY}: {{}}\n")


def test_resume_refuses_a_changed_declaration_as_envelope_drift(tmp_path: Path):
    envelope = _envelope({"knowledge": KNOWLEDGE})
    checkout_dir = tmp_path / "checkout"
    (checkout_dir / "commission").mkdir(parents=True)
    pinned = checkout_dir / "commission" / "envelope.yaml"
    pinned.write_text(envelope.text, encoding="utf-8")
    authorized = JournalRecord("authorized", {"envelope_digest": envelope.digest}, 1, 0.0)
    assert lifecycle._pinned_configuration(checkout_dir, authorized).mcp_services[0].address == ADDRESS
    pinned.write_text(
        envelope.text.replace(ADDRESS, "http://elsewhere.example.invalid:8080/mcp"), encoding="utf-8")
    with pytest.raises(lifecycle.LifecycleError, match="execution envelope digest changed") as caught:
        lifecycle._pinned_configuration(checkout_dir, authorized)
    assert caught.value.classification == "refused_drift"


def test_authorization_is_per_phase_and_independent_of_the_boundary_mode():
    """The six facts stay apart: authorization is the operator's, stated once
    on the declaration (`McpServiceDeclaration.applies_to`, the one rule the
    plan display and the Commission compiler share), and a boundary mode is
    not one of its inputs. What ``direct`` changes is that the declaration is
    inert, which the display states."""
    restricted = _envelope({"knowledge": {**KNOWLEDGE, "phases": ["broad_review", "focused_review"]}})
    service = restricted.configuration.mcp_services[0]
    assert [key for key in PHASES if service.applies_to(key)] == ["broad_review", "focused_review"]
    inert = _envelope({"knowledge": KNOWLEDGE}, boundary=None).configuration
    assert inert.boundary == "direct"
    assert all(inert.mcp_services[0].applies_to(key) for key in PHASES)


# -- TD-2: the Commission's required availability -----------------------------

REQUEST_TEMPLATE = """schema_version: 1
commission_id: gms4a-fixture
work_item_id: WI-GMS4A-FIXTURE
authority_source: Maintainer authorizes this bounded fixture only.
program: {id: simple, revision: v1}
task:
  title: Bounded fixture task
  body: Do the bounded fixture work.
  acceptance: The fixture compiles.
  withheld_authority: Everything not named here.
  escalation_default: Stop and ask.
scope: [src]
personas: {worker: Bounded worker persona.}
evidence:
  - name: task-check
    argv: [sh, checks/check.sh]
    timeout_seconds: 60
max_autonomous_hops: 1
durable_artifacts: {}
guidance: {path: GUIDANCE.md, source_commit: "COMMIT"}
"""


def _request(requirements: object = None, *, commit: str = "0" * 40):
    text = REQUEST_TEMPLATE.replace("COMMIT", commit)
    if requirements is not None:
        text += yaml.safe_dump({MCP_REQUIRED_AVAILABILITY_KEY: requirements}, sort_keys=False)
    return consumer_request_from_yaml(text)


def test_a_request_without_the_key_requires_nothing():
    assert _request().required_service_availability == ()


def test_a_requirement_is_parsed_with_its_phases():
    entries = _request([{"service": "knowledge", "phases": ["implement"]}, {"service": "quality"}])
    requirement = entries.required_service_availability
    assert [entry.service for entry in requirement] == ["knowledge", "quality"]
    assert requirement[0].phases == ("implement",) and requirement[1].phases is None
    assert requirement[1].applies_to("implement") and not requirement[0].applies_to("correct")


REQUEST_REFUSALS = [
    ([], "must be a non-empty list of service requirements"),
    ("knowledge", "must be a non-empty list of service requirements"),
    ([{"service": "knowledge"}, {"service": "knowledge"}], "names a service more than once"),
    ([{"service": "knowledge", "required": True}], "has unknown fields: required"),
    ([{"phases": ["implement"]}], "is missing fields: service"),
    ([{"service": "Knowledge"}], "service must be a declared service name matching"),
    ([{"service": "knowledge", "phases": []}], "phases must be a non-empty list"),
    ([{"service": "knowledge", "phases": ["implement", "implement"]}], "names a phase more than once"),
    ([{"service": "knowledge"}] * (MCP_SERVICES_LIMIT + 1), f"more than {MCP_SERVICES_LIMIT} requirements"),
]


@pytest.mark.parametrize(("value", "message"), REQUEST_REFUSALS)
def test_every_malformed_requirement_is_a_named_refusal(value, message):
    with pytest.raises(CommissionError, match=_literal(message)):
        _request(value)


def _compiled(repository_path: Path, *, services: object, requirements: object):
    """Compile one Commission against a Consumer Config declaration."""
    commit = git(repository_path, "rev-parse", "HEAD")
    config = consumer_config_from_yaml(_config(services))
    return compile_commission(
        _request(requirements, commit=commit), config, repository=repository_path,
        target_dir="governance/gms4a-fixture")


def test_a_requirement_is_compiled_into_the_profile_of_the_phases_it_names(repository: Path):  # noqa: F811
    compiled = _compiled(
        repository, services={"knowledge": KNOWLEDGE}, requirements=[{"service": "knowledge"}])
    profile = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    assert profile.phases["implement"].required_service_availability == ("knowledge",)
    assert plan_module.required_service_availability_by_phase(compiled) == {"implement": ("knowledge",)}


def test_a_commission_without_the_key_compiles_byte_identically(repository: Path):  # noqa: F811
    """The Commission bytes, and so every digest derived from them, are what
    they were before GM-S4a for a request that declares no requirement --
    even where the Consumer Config declares services."""
    without_key = _compiled(repository, services=None, requirements=None)
    with_services = _compiled(repository, services={"knowledge": KNOWLEDGE}, requirements=None)
    profile_path = without_key.paths["profile"]
    assert with_services.texts[profile_path] == without_key.texts[profile_path]
    assert MCP_REQUIRED_AVAILABILITY_KEY not in without_key.texts[profile_path]
    assert plan_module.required_service_availability_by_phase(with_services) == {}


@pytest.mark.parametrize(("services", "requirements", "message"), [
    (None, [{"service": "knowledge"}], "declares no MCP service named knowledge"),
    ({"quality": KNOWLEDGE}, [{"service": "knowledge"}],
     "declares no MCP service named knowledge (declared: quality)"),
    ({"knowledge": {**KNOWLEDGE, "phases": ["broad_review"]}}, [{"service": "knowledge"}],
     "does not authorize the service knowledge for phase implement"),
])
def test_a_requirement_outside_an_authorization_is_refused_by_name_at_plan_time(
        repository: Path, services, requirements, message):  # noqa: F811
    """A Commission can raise a service from optional to required; it can
    neither create nor widen the operator's authorization (GM-R4)."""
    with pytest.raises(CommissionError, match=_literal(message)) as caught:
        _compiled(repository, services=services, requirements=requirements)
    assert MCP_SERVICE_NOT_AUTHORIZED in str(caught.value)


def test_a_requirement_naming_a_nonexecuting_phase_is_refused(repository: Path):  # noqa: F811
    with pytest.raises(CommissionError, match="is not an executing phase of simple@v1: broad_review"):
        _compiled(
            repository, services={"knowledge": KNOWLEDGE},
            requirements=[{"service": "knowledge", "phases": ["broad_review"]}])


@pytest.mark.parametrize(("broken", "message"), [
    (["knowledge", "knowledge"], "names a service more than once"),
    (["quality", "knowledge"], "must be sorted by service name"),
    (["Knowledge"], "must be a declared service name matching"),
    ([], "must be a non-empty list of declared service names"),
    ("knowledge", "must be a non-empty list of declared service names"),
    ([f"service_{index}" for index in range(MCP_SERVICES_LIMIT + 1)],
     f"names more than {MCP_SERVICES_LIMIT} services"),
])
def test_the_compiled_profile_key_is_parsed_strictly(repository: Path, broken, message):  # noqa: F811
    """The compiled profile is re-parsed, strictly, wherever a Run reads it:
    a hand-edited Commission cannot smuggle a requirement past it."""
    compiled = _compiled(
        repository, services={"knowledge": KNOWLEDGE}, requirements=[{"service": "knowledge"}])
    data = yaml.safe_load(compiled.texts[compiled.paths["profile"]])
    assert data["phases"]["implement"][MCP_REQUIRED_AVAILABILITY_KEY] == ["knowledge"]
    data["phases"]["implement"][MCP_REQUIRED_AVAILABILITY_KEY] = broken
    with pytest.raises(ValidationError, match=_literal(message)):
        workflow_profile_from_yaml(yaml.safe_dump(data, sort_keys=False))


# -- TD-3: the plan display ----------------------------------------------------

def test_the_plan_shows_the_declaration_per_phase_with_the_credential_by_reference():
    lines = plan_module.render_mcp_service_lines(
        _envelope({"knowledge": {**KNOWLEDGE, "phases": ["implement", "broad_review"]}}),
        {"implement": ("knowledge",)})
    assert lines[0] == f"{MCP_SERVICES_KEY} by phase (Consumer Config; pinned in the execution envelope):"
    assert ("  implement: knowledge: declared, authorized for this phase; the Commission requires it "
            "available before this phase's Hop starts") in lines
    assert "  broad_review: knowledge: declared, authorized for this phase" in lines
    assert f"  correct: knowledge: none (not named in {MCP_SERVICES_KEY}.knowledge.phases)" in lines
    assert (f"  implement: knowledge: address {ADDRESS}, transport http, per-call timeout 30s, "
            f"arguments: digest only, credential by reference from ${CREDENTIAL} (the name only -- no "
            "path, file or token is stored, shown or recorded)") in lines
    assert "  implement: knowledge: tools: find_documents, get_document" in lines
    # GM-S4b: what happens at dispatch, which this display cannot anticipate.
    assert lines[-2].startswith(f"{MCP_SERVICES_KEY}: at dispatch each authorized service is probed once")
    assert "refuses the dispatch as not started without charging a Hop" in lines[-2]
    assert lines[-1] == (
        f"{MCP_SERVICES_KEY} prerequisites (of the activated capability, not of WFC; checked for its "
        "authorized phases): " + ", ".join(MCP_BRIDGE_PREREQUISITES))


def test_the_plan_shows_the_declaration_as_inert_under_direct():
    """MS-11: under ``direct`` the declaration is inert and shown as such --
    per phase, and in the closing line, which states it for the Run."""
    lines = plan_module.render_mcp_service_lines(_envelope({"knowledge": KNOWLEDGE}, boundary=None))
    assert [line for line in lines if line.endswith("declared, inactive under direct")] == [
        f"  {phase}: knowledge: declared, inactive under direct" for phase in sorted(PHASES)]
    assert lines[-1] == (
        f"{MCP_SERVICES_KEY}: declared and pinned only -- under direct no bridged service is started, "
        "registered or dispatched, and no Hop receives one (MS-11)")


def test_the_plan_shows_the_optional_facts_only_when_declared():
    digest = "b" * 64
    lines = plan_module.render_mcp_service_lines(_envelope({"knowledge": {
        **KNOWLEDGE, "phases": ["implement"], "call_timeout_seconds": 90,
        "log_arguments": True, "pinned_digest": digest}}))
    assert any("per-call timeout 90s" in line and "logged in clear beside their digest" in line
               for line in lines)
    assert f"  implement: knowledge: pinned tool-surface digest: sha256:{digest}" in lines
    plain = plan_module.render_mcp_service_lines(_envelope({"knowledge": KNOWLEDGE}))
    assert not any("pinned tool-surface digest" in line for line in plain)
    assert all("logged in clear" not in line for line in plain)


def test_an_undeclared_envelope_prints_no_line():
    assert plan_module.render_mcp_service_lines(_envelope()) == []


def test_no_rendered_line_can_carry_a_secret():
    """Nothing the display prints comes from a file, a variable or a service:
    every fact is the operator's own declared text, and the credential
    appears as a name."""
    lines = plan_module.render_mcp_service_lines(
        _envelope({"knowledge": {**KNOWLEDGE, "log_arguments": True}}), {"implement": ("knowledge",)})
    rendered = "\n".join(lines)
    assert CREDENTIAL in rendered
    for secret in ("/run/secrets", "token=", "Bearer", "Authorization"):
        assert secret not in rendered


def test_wfc_plan_shows_a_declared_service_and_nothing_without_one(repository: Path):  # noqa: F811
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    config = repository / ".wfc" / "config.yaml"
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    baseline = config.read_text(encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    code, plain, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert MCP_SERVICES_KEY not in plain

    config.write_text(
        baseline + yaml.safe_dump({MCP_SERVICES_KEY: {"knowledge": KNOWLEDGE}}, sort_keys=False),
        encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: declare an MCP service")
    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert f"{MCP_SERVICES_KEY} by phase (Consumer Config; pinned in the execution envelope):" in out
    assert f"credential by reference from ${CREDENTIAL}" in out
    # The preview's boundary is ``direct``, where the declaration is inert.
    assert "no bridged service is started, registered or dispatched" in out

    def _stable(text: str) -> list[str]:
        """Every preview line a declaration must not move: the digests change
        because the committed config itself changed, and ``guidance`` because
        the extra commit moved ``HEAD``."""
        return [
            line for line in text.splitlines()
            if MCP_SERVICES_KEY not in line and "knowledge" not in line
            and "sha256" not in line and not line.startswith("guidance:")
        ]

    assert _stable(plain) == _stable(out)


# -- TD-4: the declaration's reach ----------------------------------------------

PACKAGE = Path(plan_module.__file__).resolve().parents[1]
#: The modules of the declaration path itself: the value and its names, its
#: parsers, the reserved-name table, the Consumer Config and envelope
#: resolution, the Consumer Request, the Commission compiler, the plan display
#: and the authorization ritual that prints it.
DECLARATION_MODULES = {
    "model.py", "serialization.py", "commissioning.py", "resource_plan.py",
    "frontdoor/config.py", "frontdoor/request.py", "frontdoor/plan.py", "frontdoor/lifecycle.py",
}
#: The modules the *dispatch* half adds (GM-S4b): the dispatch frame, whose
#: scope probes, registers, records and diagnoses, and the two provider
#: adapters, whose field of that name holds the *delivered endpoints* the
#: frame sets -- never a declaration, an envelope or a Consumer Config, which
#: `test_an_adapter_holds_delivered_endpoints_and_reads_no_declaration` pins.
DISPATCH_MODULES = {"operator.py", "claude_adapter.py", "codex_adapter.py"}


def test_only_the_declaration_path_and_the_dispatch_frame_read_the_declaration():
    """The declaration reaches exactly two places: the path that parses, pins
    and shows it, and the dispatch frame that acts on it (GM-S4b). No
    launcher, boundary, prompt, persistence or reducer module mentions it, so
    nothing else can make a declared service appear."""
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE).as_posix()
        if relative in DECLARATION_MODULES | DISPATCH_MODULES:
            continue
        text = path.read_text(encoding="utf-8")
        assert MCP_SERVICES_KEY not in text, relative
        assert MCP_REQUIRED_AVAILABILITY_KEY not in text, relative


def test_the_declaration_path_does_not_reach_the_inert_bridge_core():
    """The bridge core of GM-S3 stays unimported: the declaration slice
    duplicates no bridge behaviour and makes none reachable. (The
    package-wide guard is
    ``tests/architecture/test_package_boundaries.py``.)"""
    for relative in sorted(DECLARATION_MODULES):
        text = (PACKAGE / relative).read_text(encoding="utf-8")
        assert "import mcp_bridge" not in text and "from .mcp_bridge" not in text, relative


def test_an_adapter_holds_delivered_endpoints_and_reads_no_declaration():
    """An adapter never sees a declaration. Its one field of this name holds
    `mcp_bridge.BridgeEndpoint` values, which the dispatch frame sets from the
    *probe's* outcome; an adapter constructed without them launches exactly as
    the unchanged launch goldens pin (``test_mcp_service_dispatch.py``)."""
    from workflow_coordinator.claude_adapter import ClaudeCliAdapter
    from workflow_coordinator.codex_adapter import CodexCliAdapter

    declared = _envelope({"knowledge": KNOWLEDGE}).configuration.mcp_services
    for adapter in (ClaudeCliAdapter, CodexCliAdapter):
        fields = {field for field in adapter.__dataclass_fields__}
        assert "mcp_services" in fields
        assert not any("declaration" in field or "envelope" in field or "config" in field
                       for field in fields), adapter
        # A declaration is not an endpoint: it cannot be handed to an adapter.
        with pytest.raises(ValueError, match="BridgeEndpoint"):
            adapter(Path("/r"), model="m", reasoning_effort="high", mcp_services=tuple(declared))


def test_the_envelope_exposes_exactly_one_activation_rule_for_a_service():
    """As `git_read_active` is the one rule the plan display, the pre-launch
    check and the dispatch frame share, `mcp_services_for` is that rule here
    (GM-S4b): declared, authorized for the phase, and under ``bubblewrap``."""
    configuration = _envelope({"knowledge": KNOWLEDGE}).configuration
    assert configuration.mcp_services
    assert sorted(name for name in dir(configuration) if "mcp" in name) == [
        "mcp_services", "mcp_services_for"]
    assert configuration.mcp_services_for("implement") == configuration.mcp_services
    inert = _envelope({"knowledge": KNOWLEDGE}, boundary=None).configuration
    assert inert.mcp_services and inert.mcp_services_for("implement") == ()


# -- TD-5: the figures and names this slice owns -------------------------------

def test_the_per_call_time_matches_the_bridge_the_declaration_feeds():
    """CQ-6: the bridge core enforces the per-call maximum and left the
    figure to this slice. The two sides are pinned against each other so the
    confirmed figure cannot drift from the enforced one -- the production
    declaration code imports nothing of the inert bridge."""
    assert MCP_CALL_TIMEOUT_DEFAULT_SECONDS == mcp_bridge.LIMITS.call_seconds
    assert MCP_CALL_TIMEOUT_MAXIMUM_SECONDS == mcp_bridge.LIMITS.call_seconds_maximum
    assert MCP_SERVICE_TOOLS_LIMIT == mcp_bridge.LIMITS.tools


def test_the_declared_facts_are_the_shape_the_bridge_core_expects():
    """The declaration states every fact ``mcp_bridge.ServiceDeclaration``
    needs, so GM-S4b can hand one to the other without a new decision. The
    bridge's ``correlation`` stays its own default: this slice declares no
    key for it."""
    service = mcp_services_from_data({"knowledge": KNOWLEDGE})[0]
    bridge_fields = set(mcp_bridge.ServiceDeclaration.__dataclass_fields__)
    declared_fields = set(McpServiceDeclaration.__dataclass_fields__)
    assert bridge_fields - declared_fields == {"call_seconds", "correlation"}
    assert declared_fields - bridge_fields == {
        "transport", "credential", "phases", "call_timeout_seconds"}
    accepted = mcp_bridge.ServiceDeclaration(
        name=service.name, address=service.address, tools=service.tools,
        call_seconds=service.call_timeout_seconds, log_arguments=service.log_arguments,
        pinned_digest=service.pinned_digest)
    assert accepted.endpoint_host == "knowledge.homelab" and accepted.endpoint_port == 8080


def test_the_reserved_service_names_are_wfcs_own_servers_and_their_family():
    """Pinned against the servers' own constants so a renamed WFC server
    cannot leave the reserved table behind."""
    assert RESERVED_SERVICE_NAMES == ("wfc", GIT_READ_SERVER_NAME, RETRIEVAL_SERVER_NAME, "wfc_*")
    for name in (GIT_READ_SERVER_NAME, RETRIEVAL_SERVER_NAME):
        assert reserved_service_name(name) == name
