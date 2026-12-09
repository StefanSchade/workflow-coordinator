"""Credential-selector hardening for Claude runs (slice S1 of
`docs/backlog/FTR-WFC-ANTHROPIC-API-ADAPTER.adoc`), qualification Layer 1.

``ANTHROPIC_*`` and ``CLAUDE_CONFIG_DIR`` are provider-owned by ``claude_cli``
and ``WFC_ANTHROPIC_*`` is Runtime control. Deterministic, without a provider
credential or a network: the table, each path that can put a name into the
provider environment (the operator's ``WFC_CLAUDE_EXTRA_ENV_NAMES``, a
consumer ``development_environment`` in both maps and as ``path_from``, an
adapter's own declaration) refusing by name with its exact text, the
pre-launch check, the composed environments of both adapters, and the
unchanged owner exemption and unrelated names.
"""
from __future__ import annotations

import json
import os
import stat
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from workflow_coordinator import claude_adapter as claude_adapter_module
from workflow_coordinator import codex_adapter as codex_adapter_module
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml, resolve_execution
from workflow_coordinator.model import ExecutionBinding
from workflow_coordinator.operator import check_claude_credential_selectors
from workflow_coordinator.resource_plan import (
    RESERVED_ENVIRONMENT_NAMES,
    DevelopmentEnvironmentError,
    EnvironmentNameError,
    ReservedClass,
    compose_environment,
    credential_selector_entry,
    development_environment_from_data,
    is_reserved,
    refuse_claude_extra_environment_selectors,
    reserved_entry,
    validate_adapter_environment_names,
    validate_claude_extra_environment_names,
    validate_name,
)
from workflow_coordinator.serialization import ValidationError, run_execution_configuration_from_yaml

SELECTORS = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANTHROPIC_BASE_URL",
    "ANTHROPIC_MODEL", "ANTHROPIC_FOO", "ANTHROPIC_X", "CLAUDE_CONFIG_DIR",
)
CONTROL = ("WFC_ANTHROPIC_API_KEY_FILE", "WFC_ANTHROPIC_X")
# Not in either family: the pattern is the prefix ``ANTHROPIC_`` (so the bare
# word is outside it), and ``CLAUDE_CONFIG_DIR`` is an exact name.
UNAFFECTED = (
    "ANTHROPIC", "MY_ANTHROPIC_X", "XANTHROPIC_X", "CLAUDE_CONFIGURATION", "CLAUDE_CONFIG", "CLAUDE_CONFIG_DIRS",
    "CLAUDE_MODEL", "WFC_ANTHROPIC", "WFC_ANTHROPICX", "ANTHROPICX_Y",
)

BASE = {"PATH": "/usr/bin:/bin", "HOME": "/home/example", "USER": "example", "LANG": "C.UTF-8"}
LAUNCH_WITH_SELECTORS = {
    **BASE, **{name: f"value-of-{name}" for name in (*SELECTORS, *CONTROL, "CLAUDE_CODE_OAUTH_TOKEN")},
    "WFC_CLAUDE_EXTRA_ENV_NAMES": "EXTRA_ONE", "EXTRA_ONE": "one", "UNRELATED": "u",
}

# The refusal texts, spelled out: the reason and the remedy are part of the contract.
REASON = (
    "it selects which credential or credential store the Claude CLI uses, and with it the billing path of a "
    "Run (an API key or token bills per token instead of the subscription); WFC reserves it and provides no "
    "way to run Claude on API billing. Remove it from {where}: Claude runs use the CLI's own subscription login"
)


def _pattern(name: str) -> str:
    return "CLAUDE_CONFIG_DIR" if name == "CLAUDE_CONFIG_DIR" else "ANTHROPIC_*"


def _consumer_text(name: str) -> str:
    return (f"environment name {name} is reserved (provider_owned: {_pattern(name)}): "
            + REASON.format(where="the development_environment declaration"))


def _extra_text(name: str) -> str:
    return (f"WFC_CLAUDE_EXTRA_ENV_NAMES names {name}, a Claude credential selector: "
            + REASON.format(where="WFC_CLAUDE_EXTRA_ENV_NAMES"))


def _control_extra_text(name: str) -> str:
    return (f"WFC_CLAUDE_EXTRA_ENV_NAMES names {name}, which is reserved Runtime control (WFC_ANTHROPIC_*) for "
            "WFC's own use and never reaches the provider; remove it from WFC_CLAUDE_EXTRA_ENV_NAMES")


# -- the table ----------------------------------------------------------------

def test_the_table_reserves_the_selectors_for_claude_and_the_control_family():
    table = {entry.pattern: entry for entry in RESERVED_ENVIRONMENT_NAMES}
    for pattern in ("ANTHROPIC_*", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_*"):
        assert table[pattern].reserved_class is ReservedClass.PROVIDER_OWNED
        assert table[pattern].owner == "claude_cli"
    assert table["WFC_ANTHROPIC_*"].reserved_class is ReservedClass.RUNTIME_CONTROL
    assert table["WFC_ANTHROPIC_*"].owner is None
    assert table["CODEX_*"].owner == "codex_cli"


@pytest.mark.parametrize("name", SELECTORS)
def test_every_selector_is_a_provider_owned_credential_selector(name):
    assert is_reserved(name)
    assert reserved_entry(name).reserved_class is ReservedClass.PROVIDER_OWNED
    assert reserved_entry(name).owner == "claude_cli"
    assert credential_selector_entry(name) is reserved_entry(name)


@pytest.mark.parametrize("name", CONTROL)
def test_the_control_family_is_reserved_and_is_not_a_selector(name):
    assert reserved_entry(name).reserved_class is ReservedClass.RUNTIME_CONTROL
    assert credential_selector_entry(name) is None


@pytest.mark.parametrize("name", UNAFFECTED)
def test_names_outside_both_families_are_unaffected(name):
    assert not is_reserved(name)
    assert credential_selector_entry(name) is None
    assert validate_name(name) == name
    assert validate_claude_extra_environment_names((name,)) == (name,)
    assert validate_adapter_environment_names("codex_cli", (name,)) == (name,)


def test_matching_is_case_sensitive_like_the_environment():
    """Environment names are case-sensitive on Linux, so ``Anthropic_Api_Key``
    is not a name the Claude CLI reads; the consumer grammar admits upper case
    only, so no lower-case variant is reachable there either."""
    assert not is_reserved("Anthropic_Api_Key") and not is_reserved("claude_config_dir")
    with pytest.raises(EnvironmentNameError, match="does not match"):
        validate_name("Anthropic_Api_Key")


# -- the operator's extra names -------------------------------------------------

@pytest.mark.parametrize("name", SELECTORS)
def test_the_operator_list_refuses_each_selector_by_name(name):
    with pytest.raises(EnvironmentNameError) as caught:
        validate_claude_extra_environment_names(("EXTRA_ONE", name))
    assert str(caught.value) == _extra_text(name)
    with pytest.raises(EnvironmentNameError) as caught:
        refuse_claude_extra_environment_selectors((name,))
    assert str(caught.value) == _extra_text(name)


@pytest.mark.parametrize("name", CONTROL)
def test_the_operator_list_refuses_the_control_family_by_name(name):
    with pytest.raises(EnvironmentNameError) as caught:
        validate_claude_extra_environment_names((name,))
    assert str(caught.value) == _control_extra_text(name)


def test_the_operator_list_rule_is_otherwise_unchanged():
    assert validate_claude_extra_environment_names(
        ("EXTRA_ONE", "lower_ok", "WFC_BOUNDARY_X", "MY_ANTHROPIC_X", "ANTHROPIC", "CLAUDE_CONFIGURATION")) == (
        "EXTRA_ONE", "lower_ok", "WFC_BOUNDARY_X", "MY_ANTHROPIC_X", "ANTHROPIC", "CLAUDE_CONFIGURATION")
    for bad in ("CLAUDE_CODE_SESSION_ID", "TMPDIR", "TMP", "TEMP", "X=value", "", "1A", "ANTHROPIC_A-B"):
        with pytest.raises(EnvironmentNameError, match="invalid or reserved Claude CLI extra environment name"):
            validate_claude_extra_environment_names((bad,))
    # The selector check judges selectors only; a malformed entry is the old rule's.
    refuse_claude_extra_environment_selectors(("X=value", "", "EXTRA_ONE"))


@pytest.mark.parametrize("name", SELECTORS)
def test_the_adapter_refuses_a_selector_from_the_environment_at_construction(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name):
    monkeypatch.setenv("WFC_CLAUDE_EXTRA_ENV_NAMES", f"EXTRA_ONE,{name}")
    with pytest.raises(EnvironmentNameError) as caught:
        ClaudeCliAdapter(tmp_path, model="m", reasoning_effort="high")
    assert str(caught.value) == _extra_text(name)


@pytest.mark.parametrize("name", SELECTORS)
def test_the_pre_dispatch_check_refuses_the_operator_list_for_claude_only(name):
    environ = {"WFC_CLAUDE_EXTRA_ENV_NAMES": f"EXTRA_ONE, {name}"}
    with pytest.raises(EnvironmentNameError) as caught:
        check_claude_credential_selectors(adapter="claude_cli", environ=environ)
    assert str(caught.value) == _extra_text(name)
    # Codex never reads the variable, so it is not judged for it.
    check_claude_credential_selectors(adapter="codex_cli", environ=environ)


def test_the_pre_dispatch_check_passes_everything_else():
    for environ in ({}, {"WFC_CLAUDE_EXTRA_ENV_NAMES": ""},
                    {"WFC_CLAUDE_EXTRA_ENV_NAMES": "EXTRA_ONE, MISSING,MY_ANTHROPIC_X"},
                    {"WFC_CLAUDE_EXTRA_ENV_NAMES": "X=value"},
                    {"ANTHROPIC_API_KEY": "present in the launch environment only"}):
        check_claude_credential_selectors(adapter="claude_cli", environ=environ)


def _configuration(*adapters: str):
    return SimpleNamespace(phase_bindings={
        f"phase{index}": ExecutionBinding(adapter, "fixture-model", "high") for index, adapter in enumerate(adapters)})


@pytest.mark.parametrize("name", SELECTORS)
def test_the_prelaunch_check_refuses_before_authorization_with_the_prelaunch_class(name):
    environ = {"WFC_CLAUDE_EXTRA_ENV_NAMES": name}
    with pytest.raises(lifecycle.LifecycleError) as caught:
        lifecycle.refuse_credential_selectors_prelaunch(_configuration("claude_cli"), environ=environ)
    assert caught.value.classification == "refused_prelaunch"
    assert str(caught.value) == f"the Claude provider environment is refused: {_extra_text(name)}"


def test_the_prelaunch_check_is_silent_when_nothing_is_refused():
    selector = {"WFC_CLAUDE_EXTRA_ENV_NAMES": "ANTHROPIC_API_KEY"}
    lifecycle.refuse_credential_selectors_prelaunch(_configuration("codex_cli"), environ=selector)
    lifecycle.refuse_credential_selectors_prelaunch(_configuration("claude_cli"), environ={})
    # The launch environment's own ANTHROPIC_* is never passed on, so never refused here.
    lifecycle.refuse_credential_selectors_prelaunch(
        _configuration("claude_cli"), environ={"ANTHROPIC_API_KEY": "x", "CLAUDE_CONFIG_DIR": "/x"})


# -- consumer declarations ---------------------------------------------------------

@pytest.mark.parametrize("name", SELECTORS)
@pytest.mark.parametrize("key", ["shared", "agent_only"])
def test_a_consumer_declaration_refuses_each_selector_in_both_maps(name, key):
    with pytest.raises(DevelopmentEnvironmentError) as caught:
        development_environment_from_data({key: {name: "x"}})
    assert str(caught.value) == f"development_environment.{key}.{name}: {_consumer_text(name)}"


@pytest.mark.parametrize("name", SELECTORS)
def test_a_consumer_path_from_refuses_each_selector(name):
    with pytest.raises(DevelopmentEnvironmentError) as caught:
        development_environment_from_data({"resources": {"a": {"class": "toolchain", "path_from": name}}})
    assert str(caught.value) == f"development_environment.resources.a.path_from: {_consumer_text(name)}"


@pytest.mark.parametrize("name", CONTROL)
def test_a_consumer_declaration_refuses_the_control_family(name):
    with pytest.raises(DevelopmentEnvironmentError) as caught:
        development_environment_from_data({"shared": {name: "x"}})
    assert str(caught.value) == (
        f"development_environment.shared.{name}: environment name {name} is reserved "
        "(runtime_control: WFC_ANTHROPIC_*)")


@pytest.mark.parametrize("name", UNAFFECTED)
def test_a_consumer_may_still_declare_names_outside_both_families(name):
    shared = development_environment_from_data({"shared": {name: "x"}})
    agent_only = development_environment_from_data({"agent_only": {name: "x"}})
    assert dict(shared.shared) == {name: "x"} and dict(agent_only.agent_only) == {name: "x"}


_CONSUMER_CONFIG = """schema_version: 2
repository_name: demo
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 4
default_execution: {adapter: claude_cli, model: fixture-model, reasoning: high}
development_environment:
  shared:
    FIXTURE_OFFLINE: "true"
"""


def test_the_consumer_config_refuses_a_selector_before_any_run():
    text = _CONSUMER_CONFIG.replace("FIXTURE_OFFLINE", "ANTHROPIC_PROFILE")
    with pytest.raises(CommissionError) as caught:
        consumer_config_from_yaml(text)
    assert str(caught.value) == (
        "Consumer Config.development_environment.shared.ANTHROPIC_PROFILE: " + _consumer_text("ANTHROPIC_PROFILE"))


def test_the_pinned_envelope_refuses_a_selector_too():
    """``wfc resume`` re-reads the envelope: a pinned selector is refused there as well."""
    envelope = resolve_execution(consumer_config_from_yaml(_CONSUMER_CONFIG), {}, ("implement",))
    assert "FIXTURE_OFFLINE" in envelope.text
    with pytest.raises(ValidationError, match=r"ANTHROPIC_BASE_URL is reserved \(provider_owned: ANTHROPIC_\*\)"):
        run_execution_configuration_from_yaml(envelope.text.replace("FIXTURE_OFFLINE", "ANTHROPIC_BASE_URL"))


# -- adapter declarations -----------------------------------------------------------

@pytest.mark.parametrize("name", SELECTORS)
def test_another_adapter_may_not_declare_a_selector(name):
    with pytest.raises(EnvironmentNameError) as caught:
        validate_adapter_environment_names("codex_cli", (name,))
    assert str(caught.value) == (
        f"codex_cli declares the reserved name {name} (provider_owned: {_pattern(name)}); "
        "it is a credential selector that only claude_cli may declare")
    with pytest.raises(EnvironmentNameError, match="only claude_cli may declare"):
        validate_adapter_environment_names("codex_cli", (name.lower(),))


@pytest.mark.parametrize("name", CONTROL)
def test_no_adapter_may_declare_the_control_family(name):
    for adapter in ("claude_cli", "codex_cli"):
        with pytest.raises(EnvironmentNameError) as caught:
            validate_adapter_environment_names(adapter, (name,))
        assert str(caught.value) == (
            f"{adapter} declares the reserved name {name} (runtime_control: WFC_ANTHROPIC_*)")


def test_the_owner_exemption_is_unchanged_and_the_credential_class_rule_still_applies():
    """The owning adapter's own declaration stays possible for the family's
    non-credential names (the later slices rely on it); a credential-class
    name is refused for everyone (I-5)."""
    assert validate_adapter_environment_names(
        "claude_cli", ("ANTHROPIC_BASE_URL", "CLAUDE_CONFIG_DIR", "ANTHROPIC_FOO", "CLAUDE_CODE_X")) == (
        "ANTHROPIC_BASE_URL", "CLAUDE_CONFIG_DIR", "ANTHROPIC_FOO", "CLAUDE_CODE_X")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        with pytest.raises(EnvironmentNameError, match=f"credential-class name {name}"):
            validate_adapter_environment_names("claude_cli", (name,))


def test_both_adapters_own_declared_lists_are_unchanged():
    assert claude_adapter_module.ENVIRONMENT_NAMES == ()
    assert codex_adapter_module.ENVIRONMENT_NAMES == (
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
        "http_proxy", "https_proxy", "all_proxy", "no_proxy",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "CODEX_CA_CERTIFICATE",
        "LC_ALL", "LC_CTYPE",
    )
    assert validate_adapter_environment_names("codex_cli", codex_adapter_module.ENVIRONMENT_NAMES)
    assert validate_adapter_environment_names("claude_cli", claude_adapter_module.ENVIRONMENT_NAMES) == ()


# -- the composed environments never carry them ------------------------------------------

def _compose(adapter_kind: str, mode: str, launch, **overrides):
    arguments = {
        "adapter": adapter_kind, "mode": mode, "launch_environment": launch,
        "declared_names": (codex_adapter_module if adapter_kind == "codex_cli" else claude_adapter_module
                           ).ENVIRONMENT_NAMES,
        "scratch": "/tmp/s" if mode == "bubblewrap" else (
            "/tmp/wfc-claude-0123456789abcdef" if adapter_kind == "claude_cli" else None),
    }
    arguments.update(overrides)
    return compose_environment(**arguments)


@pytest.mark.parametrize("adapter_kind", ["claude_cli", "codex_cli"])
@pytest.mark.parametrize("mode", ["direct", "bubblewrap"])
def test_a_launch_environment_with_every_selector_yields_a_provider_environment_without_them(adapter_kind, mode):
    composed = _compose(adapter_kind, mode, LAUNCH_WITH_SELECTORS)
    carried = set(composed.environment)
    assert not carried & {*SELECTORS, *CONTROL, "CLAUDE_CODE_OAUTH_TOKEN"}
    assert not any(is_reserved(name) and name not in ("PATH", "HOME", "TMPDIR", "TMP", "TEMP") for name in carried)
    # Byte-identical to the composition of a launch environment without them.
    without = {name: value for name, value in LAUNCH_WITH_SELECTORS.items()
               if name not in {*SELECTORS, *CONTROL, "CLAUDE_CODE_OAUTH_TOKEN"}}
    expected = _compose(adapter_kind, mode, without)
    assert list(composed.environment.items()) == list(expected.environment.items())
    assert composed.sources == expected.sources and composed.plan == expected.plan


@pytest.mark.parametrize("mode", ["direct", "bubblewrap"])
def test_the_operators_unrelated_extra_names_still_compose_next_to_the_selectors(mode):
    composed = _compose("claude_cli", mode, LAUNCH_WITH_SELECTORS, extra_names=("EXTRA_ONE", "MISSING"))
    assert composed.environment["EXTRA_ONE"] == "one"
    assert not set(composed.environment) & {*SELECTORS, *CONTROL}


@pytest.mark.parametrize("name", SELECTORS)
def test_composition_refuses_a_selector_in_the_extra_names(name):
    with pytest.raises(EnvironmentNameError) as caught:
        _compose("claude_cli", "direct", LAUNCH_WITH_SELECTORS, extra_names=(name,))
    assert str(caught.value) == _extra_text(name)


def _fake(tmp_path: Path, observed: Path) -> Path:
    executable = tmp_path / "fake-provider"
    executable.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(f"""\
        import json, os, pathlib
        pathlib.Path({str(observed)!r}).write_text(json.dumps(dict(os.environ)))
    """), encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    return executable


@pytest.mark.parametrize("adapter_kind", ["claude_cli", "codex_cli"])
def test_no_selector_reaches_either_provider_process(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter_kind: str):
    """Through the real adapters and a fake provider that records its environment."""
    short = tmp_path / "short"
    short.mkdir()
    monkeypatch.setattr(claude_adapter_module, "_SHORT_TMP_ROOT", short)
    for name, value in LAUNCH_WITH_SELECTORS.items():
        if name not in BASE:  # the host's own PATH keeps the fake provider's interpreter reachable
            monkeypatch.setenv(name, value)
    monkeypatch.delenv("WFC_CLAUDE_EXTRA_ENV_NAMES", raising=False)
    launch_before = dict(os.environ)
    observed = tmp_path / "environment.json"
    executable = _fake(tmp_path, observed)
    request = AgentExecutionRequest(
        Invocation("RUN-S", "H001", "INV-S"), "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 10,
        permitted_routes=("broad_review",))
    if adapter_kind == "claude_cli":
        ClaudeCliAdapter(tmp_path, model="m", reasoning_effort="high", executable=str(executable)).execute(request)
    else:
        CodexCliAdapter(tmp_path, model="m", reasoning_effort="high", executable=str(executable)).execute(request)
    child = json.loads(observed.read_text())
    assert not set(child) & {*SELECTORS, *CONTROL, "CLAUDE_CODE_OAUTH_TOKEN", "UNRELATED", "EXTRA_ONE"}
    assert dict(os.environ) == launch_before
