"""WI-CCW-001 (`docs/backlog/BUG-WFC-AGENT-WRITTEN-IGNORED-STATE.adoc`): the
Claude adapter assigns ``CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1`` for every
invocation.

Deterministic, no provider: the composed Claude environment holds the
variable with ``1`` in both boundary modes, with and without the Git read
capability, and the Git read variant otherwise moves nothing; the name is
reserved, so neither a consumer declaration nor the operator's extra names can
supply or override it; Codex composes exactly as before. The goldens that pin
the whole launch are in `test_launch_golden_baseline`; the ignored-state check
(D4), unchanged, keeps refusing a provider-written ``.claude`` tree in
`test_s5_ignored_state`.
"""
from __future__ import annotations

from functools import partial
from pathlib import Path

import pytest

from tests.unit import test_launch_golden_baseline as golden
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml
from workflow_coordinator.git_read_server import GitReadEndpoint
from workflow_coordinator.resource_plan import (
    CLAUDE_GIT_READ_PROFILE, CLAUDE_LAUNCH_PROFILE, EnvironmentNameError, EnvironmentSource, ReservedClass,
    ResourcePlanError, compose_environment, reserved_entry, validate_claude_extra_environment_names,
    validate_name,
)

VARIABLE = "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR"
GIT_READ_NAMES = tuple(name for name, _ in CLAUDE_GIT_READ_PROFILE)
CLAUDE_CASES = ("claude_cli/direct", "claude_cli/bubblewrap")
CODEX_CASES = ("codex_cli/direct", "codex_cli/bubblewrap")
CONFIG = """schema_version: 2
repository_name: demo
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 4
default_execution: {adapter: claude_cli, model: fixture-model, reasoning: high}
"""


def _capture(case: str, root: Path, monkeypatch: pytest.MonkeyPatch, *, endpoint: bool) -> dict:
    """The golden test's own capture of the real adapter's launch; with
    ``endpoint`` the adapters hold a Git read endpoint (the capability)."""
    if endpoint:
        held = GitReadEndpoint(str(root / "channel"))
        monkeypatch.setattr(golden, "ClaudeCliAdapter", partial(ClaudeCliAdapter, git_read=held))
        monkeypatch.setattr(golden, "CodexCliAdapter", partial(CodexCliAdapter, git_read=held))
    return golden.capture_adapter(case, root, monkeypatch)


def test_the_always_on_profile_is_exactly_the_one_documented_variable():
    assert CLAUDE_LAUNCH_PROFILE == ((VARIABLE, "1"),)
    assert not {name for name, _ in CLAUDE_LAUNCH_PROFILE} & set(GIT_READ_NAMES)


# -- (a) every Claude launch carries it; the Git read variant moves nothing else --

@pytest.mark.parametrize("endpoint", [False, True], ids=["without-git-read", "with-git-read"])
@pytest.mark.parametrize("case", CLAUDE_CASES)
def test_every_claude_launch_carries_the_variable(
        case: str, endpoint: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    environment = _capture(case, tmp_path, monkeypatch, endpoint=endpoint)["environment"]
    assert environment[VARIABLE] == "1"
    names = list(environment)
    # Right after the WFC base names (and the Git read pair, when active),
    # before the operator's extra names.
    profile = [*(GIT_READ_NAMES if endpoint else ()), VARIABLE]
    assert names[4:4 + len(profile)] == profile and names[4 + len(profile)] == "EXTRA_ONE"


@pytest.mark.parametrize("case", CLAUDE_CASES)
def test_the_git_read_variant_differs_only_by_its_two_variables(
        case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    plain = _capture(case, tmp_path / "plain", monkeypatch, endpoint=False)["environment"]
    held = _capture(case, tmp_path / "held", monkeypatch, endpoint=True)["environment"]
    assert {name: held[name] for name in GIT_READ_NAMES} == dict(CLAUDE_GIT_READ_PROFILE)
    remainder = [(name, value) for name, value in held.items() if name not in GIT_READ_NAMES]
    assert remainder == list(plain.items())


def test_the_composition_is_the_same_in_both_boundary_modes_except_the_scratch(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for endpoint in (False, True):
        direct, view = (
            _capture(case, tmp_path / f"{endpoint}-{case.replace('/', '-')}", monkeypatch, endpoint=endpoint)
            ["environment"] for case in CLAUDE_CASES)
        assert list(direct) == list(view)
        assert {name: value for name, value in direct.items() if name not in ("TMPDIR", "TMP", "TEMP")} == {
            name: value for name, value in view.items() if name not in ("TMPDIR", "TMP", "TEMP")}


@pytest.mark.parametrize("mode", ["direct", "bubblewrap"])
def test_the_assignment_overrides_a_launch_environment_value_and_is_the_adapters(mode: str):
    scratch = "/tmp/s" if mode == "bubblewrap" else "/tmp/wfc-claude-0123456789abcdef"
    composed = compose_environment(
        adapter="claude_cli", mode=mode, declared_names=(), scratch=scratch, profile=CLAUDE_LAUNCH_PROFILE,
        launch_environment={"PATH": "/usr/bin", VARIABLE: "0"})
    assert composed.environment[VARIABLE] == "1"
    assert composed.source_of(VARIABLE) is EnvironmentSource.ADAPTER
    assert (VARIABLE, "1") in composed.plan.assigned and VARIABLE not in composed.plan.passed_names


@pytest.mark.parametrize("mode", ["direct", "bubblewrap"])
def test_the_authentication_probe_receives_the_same_environment_holding_the_variable(
        mode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    paths = golden._layout(tmp_path)
    golden._isolate(monkeypatch, paths)
    recorder = golden._ProbeRecorder({"authMethod": "claude.ai"})
    monkeypatch.setattr(golden.claude_adapter_module, "subprocess", recorder)
    ClaudeCliAdapter(paths["channel"], model="claude-model", reasoning_effort="high",
                     executable=str(paths["provider"]), boundary=golden._adapter_grant("claude_cli", mode, paths),
                     check_authentication=True).execute(golden._request(paths["repo"]))
    [(probe, probe_kwargs, _), (_, kwargs, _)] = recorder.calls
    assert probe[-3:] == ("auth", "status", "--json")
    assert probe_kwargs["env"] == kwargs["env"] and kwargs["env"][VARIABLE] == "1"


# -- (b) reserved: neither a consumer nor the operator's extra names supply it --

def test_the_name_is_a_provider_owned_reserved_name_of_the_claude_adapter():
    entry = reserved_entry(VARIABLE)
    assert (entry.pattern, entry.reserved_class, entry.owner) == (VARIABLE, ReservedClass.PROVIDER_OWNED, "claude_cli")


def test_a_consumer_declaration_cannot_supply_it():
    with pytest.raises(EnvironmentNameError, match=f"environment name {VARIABLE} is reserved "
                                                   f"\\(provider_owned: {VARIABLE}\\)"):
        validate_name(VARIABLE)
    for part in ("shared", "agent_only"):
        with pytest.raises(CommissionError, match=VARIABLE):
            consumer_config_from_yaml(CONFIG + f"development_environment:\n  {part}:\n    {VARIABLE}: '0'\n")


def test_the_operators_extra_names_cannot_supply_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    message = f"invalid or reserved Claude CLI extra environment name: '{VARIABLE}'"
    with pytest.raises(EnvironmentNameError, match=message):
        validate_claude_extra_environment_names((VARIABLE,))
    with pytest.raises(EnvironmentNameError, match=message):
        validate_claude_extra_environment_names(("EXTRA_ONE", VARIABLE))
    with pytest.raises(EnvironmentNameError, match=message):
        ClaudeCliAdapter(tmp_path, model="m", reasoning_effort="high", extra_environment_names=(VARIABLE,))
    monkeypatch.setenv("WFC_CLAUDE_EXTRA_ENV_NAMES", f"EXTRA_ONE,{VARIABLE}")
    with pytest.raises(EnvironmentNameError, match=message):
        ClaudeCliAdapter(tmp_path, model="m", reasoning_effort="high")
    with pytest.raises(EnvironmentNameError, match=message):
        compose_environment(adapter="claude_cli", mode="direct", launch_environment={VARIABLE: "0"},
                            declared_names=(), scratch="/tmp/s", extra_names=(VARIABLE,),
                            profile=CLAUDE_LAUNCH_PROFILE)


def test_the_git_read_names_stay_refused_as_extra_names():
    for name in GIT_READ_NAMES:
        with pytest.raises(EnvironmentNameError, match="invalid or reserved"):
            validate_claude_extra_environment_names((name,))


# -- (c) Codex is unchanged ------------------------------------------------------

@pytest.mark.parametrize("endpoint", [False, True], ids=["without-git-read", "with-git-read"])
@pytest.mark.parametrize("case", CODEX_CASES)
def test_codex_never_receives_the_variable(case: str, endpoint: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(VARIABLE, "1")
    captured = _capture(case, tmp_path, monkeypatch, endpoint=endpoint)
    assert VARIABLE not in captured["environment"]
    if not endpoint:
        assert captured == golden._adapter_golden(case)


def test_codex_may_not_assign_the_claude_profile():
    with pytest.raises(ResourcePlanError, match="codex_cli may not assign"):
        compose_environment(adapter="codex_cli", mode="direct", launch_environment={}, declared_names=(),
                            scratch=None, profile=CLAUDE_LAUNCH_PROFILE)
