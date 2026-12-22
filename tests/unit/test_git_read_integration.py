"""WFC integration of the Git read capability (S3 of FTR-WFC-GIT-READ-MCP-SIDECAR).

Deterministic, without a provider, a sidecar process or a real ``bwrap``:

* TW-1 -- the Consumer Config key ``git_read`` and its named refusals, the
  envelope byte-identical without it and pinned with it, ``wfc resume``'s
  drift refusal, the strict envelope parser and the activation rule;
* TW-2 -- the plan display (active, inert under ``direct``, not declared)
  and the pre-launch refusals of the capability's host prerequisites, which
  are checked only where the capability is active (MD-16);
* TW-4 -- the launch changes of an endpoint-holding adapter, compared with
  the unchanged launch goldens: exactly the MD-10 (a) variant and the MCP
  registration for Claude, exactly the ``mcp_servers.wfc_git`` entries for
  Codex, nothing without an endpoint; the reserved Claude names;
* TW-5 -- the four context lines and the byte-identical context without
  them; the operating contract's digest;
* TW-6 -- the archive allow-list entry for ``git-read.jsonl``.

The sidecar's lifecycle in the dispatch frame (TW-3) and gate integrity
(TW-7) are in ``tests/integration/test_git_read_dispatch.py``.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest
import yaml

from tests.support import phase, profile, route, run_for
from tests.unit import test_launch_golden_baseline as golden
from tests.unit.test_frontdoor_init_plan import _TASK_TEXT, _plan_args, _run, git, repository  # noqa: F401
from workflow_coordinator import operator
from workflow_coordinator.claude_adapter import GIT_READ_MCP_CONFIG, ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.frontdoor import plan as plan_module
from workflow_coordinator.frontdoor.archive import CHECKOUT_ALLOW, _plan_run_files, collect_run_files
from workflow_coordinator.frontdoor.audit import _guard_raw_credentials
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml, resolve_execution
from workflow_coordinator.frontdoor.journal import JournalRecord
from workflow_coordinator.git_read import TOOLS
from workflow_coordinator.git_read_server import (
    RELAY_INTERPRETER, RELAY_NAME, SERVER_NAME, SOCKET_NAME, GitReadEndpoint, relay_argv,
)
from workflow_coordinator.model import GitReadDeclaration
from workflow_coordinator.prompt import REVIEWED_SHA256, load_agent_operating_contract
from workflow_coordinator.resource_plan import (
    BASE_ENVIRONMENT_NAMES, CLAUDE_GIT_READ_PROFILE, EnvironmentNameError, ResourcePlanError,
    compose_environment, validate_claude_extra_environment_names, validate_name,
)
from workflow_coordinator.serialization import (
    ValidationError, git_read_declaration_from_data, run_execution_configuration_from_yaml,
)

pytestmark = pytest.mark.ftr("FTR-WFC-GIT-READ-MCP-SIDECAR")

PHASES = ("implement", "broad_review", "correct", "focused_review")

BASE_CONFIG = """schema_version: 2
repository_name: demo
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 4
default_execution: {adapter: claude_cli, model: fixture-model, reasoning: high}
"""

# The envelope of BASE_CONFIG as every Runtime before S3 resolved it.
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

TOOL_NAMES = tuple(f"mcp__wfc_git__{tool}" for tool in TOOLS)


def _config(declaration: object = None, *, boundary: str | None = "bubblewrap", extra: str = "") -> str:
    text = BASE_CONFIG + (f"boundary: {boundary}\n" if boundary else "") + extra
    if declaration is not None:
        text += yaml.safe_dump({"git_read": declaration}, sort_keys=False)
    return text


def _envelope(declaration: object = None, *, boundary: str | None = "bubblewrap", extra: str = ""):
    return resolve_execution(consumer_config_from_yaml(_config(declaration, boundary=boundary, extra=extra)),
                             {}, PHASES)


# -- TW-1: the Consumer Config key, the envelope and resume ---------------------

@pytest.mark.parametrize("boundary", [None, "bubblewrap"])
def test_an_undeclared_envelope_and_its_digest_are_byte_identical(boundary):
    envelope = _envelope(boundary=boundary)
    expected = UNDECLARED_ENVELOPE + ("boundary: bubblewrap\n" if boundary else "")
    assert envelope.text == expected
    assert envelope.digest == hashlib.sha256(expected.encode("utf-8")).hexdigest()
    assert envelope.configuration.git_read is None
    assert "git_read" not in envelope.text
    assert not any(envelope.configuration.git_read_active(phase_key) for phase_key in PHASES)


@pytest.mark.parametrize(("declaration", "pinned", "normalized"), [
    ({}, "git_read: {}\n", GitReadDeclaration()),
    ({"phases": ["implement", "broad_review"]}, "git_read:\n  phases:\n  - broad_review\n  - implement\n",
     GitReadDeclaration(("broad_review", "implement"))),
])
def test_a_declaration_is_pinned_normalized_after_everything_else_and_moves_the_digest(declaration, pinned, normalized):
    plain = _envelope()
    declared = _envelope(declaration)
    assert declared.text == plain.text + pinned
    assert declared.digest != plain.digest
    parsed = run_execution_configuration_from_yaml(declared.text)
    assert parsed.git_read == normalized == consumer_config_from_yaml(_config(declaration)).git_read
    assert parsed.sha256 == declared.digest


def test_two_spellings_of_one_declaration_pin_one_digest():
    first = _envelope({"phases": ["implement", "correct"]})
    second = _envelope({"phases": ["correct", "implement"]})
    assert first.text == second.text and first.digest == second.digest


def test_the_declaration_follows_a_development_declaration():
    development = "development_environment:\n  shared:\n    FIXTURE_OFFLINE: 'true'\n"
    envelope = _envelope({}, extra=development)
    data = yaml.safe_load(envelope.text)
    assert list(data)[-2:] == ["development_environment", "git_read"]


REFUSALS = [
    (None, "must be a mapping (write 'git_read: {}'"),
    ([], "must be a mapping"),
    ("all", "must be a mapping"),
    ({"limits": {"answer_chars": 1}}, "has unknown fields: limits"),
    ({"mode": "direct"}, "has unknown fields: mode"),
    ({"tools": ["log"]}, "has unknown fields: tools"),
    ({"phases": []}, "phases must be a non-empty list"),
    ({"phases": "implement"}, "phases must be a non-empty list"),
    ({"phases": ["implement", "implement"]}, "names a phase more than once"),
    ({"phases": [" implement"]}, "phases[0] must be a single-line phase name"),
    ({"phases": ["a\nb"]}, "phases[0] must be a single-line phase name"),
    ({"phases": [1]}, "phases[0] must be a single-line phase name"),
]


@pytest.mark.parametrize(("value", "message"), REFUSALS)
def test_every_malformed_declaration_is_a_named_refusal(value, message):
    with pytest.raises(ValidationError, match=_literal(message)):
        git_read_declaration_from_data(value)
    with pytest.raises(CommissionError, match=r"Consumer Config\.git_read"):
        consumer_config_from_yaml(BASE_CONFIG + yaml.safe_dump({"git_read": value}))


def _literal(message: str) -> str:
    return "".join("\\" + character if character in ".^$*+?()[]{}|\\" else character for character in message)


def test_a_config_without_the_key_has_no_declaration():
    assert consumer_config_from_yaml(BASE_CONFIG).git_read is None


def test_phases_must_name_executing_phases():
    with pytest.raises(CommissionError, match="git_read.phases names unknown or nonexecuting phases in the selected "
                                              "program: deploy"):
        _envelope({"phases": ["implement", "deploy"]})


def test_the_envelope_parser_stays_strict_and_format_1_carries_no_declaration():
    declared = _envelope({"phases": ["implement"]}).text
    with pytest.raises(ValidationError, match=r"Run execution configuration\.git_read has unknown fields: limits"):
        run_execution_configuration_from_yaml(declared + "  limits: 1\n")
    with pytest.raises(ValidationError, match=r"git_read\.phases names a phase more than once"):
        run_execution_configuration_from_yaml(declared.replace("  - implement\n", "  - implement\n  - implement\n"))
    legacy = "schema_version: 1\nbindings:\n  worker: {adapter: codex_cli, model: m, reasoning: high}\n"
    assert run_execution_configuration_from_yaml(legacy).git_read is None
    with pytest.raises(ValidationError, match="unknown fields: git_read"):
        run_execution_configuration_from_yaml(legacy + "git_read: {}\n")


def test_resume_refuses_a_changed_declaration_as_envelope_drift(tmp_path: Path):
    envelope = _envelope({"phases": ["implement"]})
    checkout_dir = tmp_path / "checkout"
    (checkout_dir / "commission").mkdir(parents=True)
    pinned = checkout_dir / "commission" / "envelope.yaml"
    pinned.write_text(envelope.text, encoding="utf-8")
    authorized = JournalRecord("authorized", {"envelope_digest": envelope.digest}, 1, 0.0)
    assert lifecycle._pinned_configuration(checkout_dir, authorized).git_read == GitReadDeclaration(("implement",))
    pinned.write_text(envelope.text.replace("  - implement\n", "  - broad_review\n"), encoding="utf-8")
    with pytest.raises(lifecycle.LifecycleError, match="execution envelope digest changed") as caught:
        lifecycle._pinned_configuration(checkout_dir, authorized)
    assert caught.value.classification == "refused_drift"


def test_the_capability_is_active_only_for_a_declared_phase_under_bubblewrap():
    """MD-3: under direct the declaration is inert; MD-7: the phases list
    restricts; the rule is the envelope's own, shared by every caller."""
    restricted = _envelope({"phases": ["broad_review", "focused_review"]}).configuration
    assert [key for key in PHASES if restricted.git_read_active(key)] == ["broad_review", "focused_review"]
    everywhere = _envelope({}).configuration
    assert all(everywhere.git_read_active(key) for key in PHASES)
    inert = _envelope({}, boundary=None).configuration
    assert inert.git_read == GitReadDeclaration() and not any(inert.git_read_active(key) for key in PHASES)


# -- TW-2: plan display and the pre-launch refusals --------------------------

@pytest.fixture
def host_prerequisites_met(monkeypatch):
    """The host prerequisites as met, whatever this host has."""
    monkeypatch.setattr(operator, "_relay_interpreter_refusal", lambda: None)
    monkeypatch.setattr(operator, "_host_git_version", lambda: "git version 2.47.3")


def test_the_plan_shows_active_inert_and_undeclared_phases_and_the_claude_variant():
    lines = plan_module.render_git_read_lines(_envelope({"phases": ["implement", "broad_review"]}))
    assert lines[0] == "git_read by phase (Consumer Config; pinned in the execution envelope):"
    tools = ", ".join(TOOLS)
    assert (f"  implement: git_read: active (tools: {tools}); Claude launch-profile variant: without "
            "--safe-mode, with --disable-slash-commands, CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 and "
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY=1") in lines
    assert "  correct: git_read: none (not named in git_read.phases)" in lines
    assert lines[-1] == ("git_read prerequisites (of the activated capability, not of WFC; checked for its active "
                         f"phases): a system python3 at {RELAY_INTERPRETER} in the view, Git 2.45 or later, a "
                         "repository without alternates")
    inert = plan_module.render_git_read_lines(_envelope({}, boundary=None))
    assert inert == ["git_read by phase (Consumer Config; pinned in the execution envelope):",
                     *(f"  {key}: git_read: declared, inactive under direct" for key in sorted(PHASES))]
    assert plan_module.render_git_read_lines(_envelope()) == []


def test_a_codex_phase_shows_no_launch_profile_variant():
    codex = "phase_execution:\n  implement: {adapter: codex_cli, model: m}\n"
    envelope = resolve_execution(consumer_config_from_yaml(
        BASE_CONFIG.replace("adapter: claude_cli", "adapter: codex_cli") + "boundary: bubblewrap\n" + codex
        + "git_read: {}\n"), {}, PHASES)
    assert f"  implement: git_read: active (tools: {', '.join(TOOLS)})" in plan_module.render_git_read_lines(envelope)


@pytest.mark.parametrize(("declaration", "boundary"), [
    (None, "bubblewrap"), ({}, None), ({"phases": ["implement"]}, None),
])
def test_without_an_active_capability_no_prerequisite_is_checked_or_shown(monkeypatch, tmp_path, declaration, boundary):
    def never(*_args, **_kwargs):
        raise AssertionError("checked without an active capability")

    monkeypatch.setattr(plan_module, "check_git_read_prerequisites", never)
    monkeypatch.setattr(plan_module, "git_read_common_dir", never)
    envelope = _envelope(declaration, boundary=boundary)
    assert plan_module.git_read_prerequisite_refusal(tmp_path, envelope.configuration) is None
    lifecycle.refuse_git_read_prerequisites_prelaunch(envelope.configuration, repository=tmp_path)
    assert not any("prerequisites" in line for line in plan_module.render_git_read_lines(envelope))


def _common_dir(tmp_path: Path, *, alternates: str | None = None) -> Path:
    common = tmp_path / "common"
    (common / "objects" / "info").mkdir(parents=True)
    if alternates is not None:
        (common / "objects" / "info" / "alternates").write_text(alternates)
    return common


@pytest.mark.parametrize(("interpreter", "version", "alternates", "codes"), [
    ("python3_unavailable: no system python3", "git version 2.47.3", None, ["python3_unavailable"]),
    (None, "git version 2.44.2", None, ["git_too_old"]),
    (None, "git version 1.9", None, ["git_too_old"]),
    (None, None, None, ["git_unavailable"]),
    (None, "git version 2.47.3", "/elsewhere/objects\n", ["alternates_present"]),
    ("python3_unavailable: x", "git version 2.40.0", "/x\n", ["python3_unavailable", "git_too_old",
                                                                "alternates_present"]),
])
def test_each_unmet_prerequisite_is_refused_by_name(monkeypatch, tmp_path, interpreter, version, alternates, codes):
    monkeypatch.setattr(operator, "_relay_interpreter_refusal", lambda: interpreter)
    monkeypatch.setattr(operator, "_host_git_version", lambda: version)
    with pytest.raises(operator.GitReadPrerequisiteError) as caught:
        operator.check_git_read_prerequisites(_common_dir(tmp_path, alternates=alternates))
    message = str(caught.value)
    assert "(of the capability, not of WFC)" in message
    assert [code for code in ("python3_unavailable", "git_unavailable", "git_too_old", "alternates_present")
            if f"{code}:" in message] == codes


def test_met_prerequisites_return_the_git_version_and_empty_alternates_pass(tmp_path, host_prerequisites_met):
    assert operator.check_git_read_prerequisites(_common_dir(tmp_path)) == "2.47.3"
    assert operator.check_git_read_prerequisites(_common_dir(tmp_path / "blank", alternates="\n")) == "2.47.3"


def test_an_active_phase_refuses_at_plan_and_at_wfc_run_prelaunch(monkeypatch, tmp_path):
    monkeypatch.setattr(operator, "_relay_interpreter_refusal", lambda: None)
    monkeypatch.setattr(operator, "_host_git_version", lambda: "git version 2.44.0")
    common = _common_dir(tmp_path)
    monkeypatch.setattr(plan_module, "git_read_common_dir", lambda repository: common)  # noqa: F811 -- pytest fixture parameter
    configuration = _envelope({"phases": ["broad_review"]}).configuration
    refusal = plan_module.git_read_prerequisite_refusal(tmp_path, configuration)
    assert refusal is not None and "git_too_old: 'git version 2.44.0' is older than 2.45" in refusal
    with pytest.raises(lifecycle.LifecycleError, match="git_too_old") as caught:
        lifecycle.refuse_git_read_prerequisites_prelaunch(configuration, repository=tmp_path)
    assert caught.value.classification == "refused_prelaunch"


def _bubblewrap_git_read_plan(repository: Path, declaration: str, *, adapter: str = "codex_cli") -> list[str]:  # noqa: F811 -- pytest fixture parameter
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "bubblewrap"])
    config = repository / ".wfc" / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8") + declaration, encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    args = _plan_args(repository, task_path=task_path)
    return [f"implement.adapter={adapter}" if item == "implement.adapter=codex_cli" else item for item in args]


def test_wfc_plan_shows_the_active_capability_and_its_prerequisites(repository: Path, host_prerequisites_met):  # noqa: F811 -- pytest fixture parameter
    code, out, err = _run(_bubblewrap_git_read_plan(repository, "git_read: {}\n", adapter="claude_cli"))
    assert code == 0, err
    assert "git_read by phase (Consumer Config; pinned in the execution envelope):" in out
    assert "  implement: git_read: active (tools: " in out and "without --safe-mode" in out
    assert "git_read prerequisites (of the activated capability, not of WFC" in out


def test_wfc_plan_refuses_an_active_capability_whose_prerequisites_fail(repository: Path, monkeypatch):  # noqa: F811 -- pytest fixture parameter
    monkeypatch.setattr(operator, "_relay_interpreter_refusal",
                        lambda: "python3_unavailable: no system python3 at /usr/bin/python3")
    monkeypatch.setattr(operator, "_host_git_version", lambda: "git version 2.47.3")
    code, out, err = _run(_bubblewrap_git_read_plan(repository, "git_read: {}\n"))
    assert code == 2 and out == ""
    assert err.startswith("wfc plan: the Git read capability is declared active but its host prerequisites")
    assert "python3_unavailable" in err


def test_wfc_plan_without_the_declaration_prints_no_git_read_line(repository: Path, monkeypatch):  # noqa: F811 -- pytest fixture parameter
    def never(*_args, **_kwargs):
        raise AssertionError("checked without a declaration")

    monkeypatch.setattr(plan_module, "check_git_read_prerequisites", never)
    code, out, err = _run(_bubblewrap_git_read_plan(repository, ""))
    assert code == 0, err
    assert "git_read" not in out


# -- TW-4: the launch changes, beside the unchanged goldens --------------------

def _capture(case: str, root: Path, monkeypatch: pytest.MonkeyPatch, *, endpoint: bool) -> dict:
    """The golden test's own capture, with the adapters constructed holding
    the invocation's endpoint when ``endpoint``."""
    if endpoint:
        held = GitReadEndpoint(str(root / "channel"))
        monkeypatch.setattr(golden, "ClaudeCliAdapter", partial(ClaudeCliAdapter, git_read=held))
        monkeypatch.setattr(golden, "CodexCliAdapter", partial(CodexCliAdapter, git_read=held))
    return golden.capture_adapter(case, root, monkeypatch)


@pytest.mark.parametrize("case", golden.ADAPTER_CASES)
def test_without_an_endpoint_every_launch_is_the_golden(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """GR-13, GR-19: the existing goldens, `--safe-mode` included, through
    the same capture; no MCP configuration file is written."""
    captured = _capture(case, tmp_path, monkeypatch, endpoint=False)
    assert captured == golden._adapter_golden(case)
    assert "--safe-mode" in captured["argv"] or case.startswith("codex_cli")
    assert not any(item.startswith(("--mcp-config", "--allowedTools", "--disable-slash-commands"))
                   or "mcp_servers" in item for item in captured["argv"])
    assert not (tmp_path / "channel" / GIT_READ_MCP_CONFIG).exists()


@pytest.mark.parametrize("case", ["claude_cli/direct", "claude_cli/bubblewrap"])
def test_a_claude_launch_with_an_endpoint_differs_exactly_by_the_md10_variant_and_the_registration(
        case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    expected = golden._adapter_golden(case)
    captured = _capture(case, tmp_path, monkeypatch, endpoint=True)
    argv = list(expected["argv"])
    argv[argv.index("--safe-mode")] = "--disable-slash-commands"
    at = argv.index("--strict-mcp-config") + 1
    argv[at:at] = [f"--mcp-config=<root>/channel/{GIT_READ_MCP_CONFIG}", "--allowedTools=" + ",".join(TOOL_NAMES)]
    assert captured["argv"] == argv
    settings = json.loads(json.dumps(expected["settings"]))
    settings["permissions"]["allow"] += list(TOOL_NAMES)
    assert captured["settings"] == settings
    environment = dict(expected["environment"])
    environment.update(CLAUDE_GIT_READ_PROFILE)
    assert captured["environment"] == environment
    base = [name for name in expected["environment"] if name in BASE_ENVIRONMENT_NAMES]
    rest = [name for name in expected["environment"] if name not in BASE_ENVIRONMENT_NAMES]
    assert list(captured["environment"]) == [*base, *(name for name, _ in CLAUDE_GIT_READ_PROFILE), *rest]
    assert (captured["cwd"], captured["pass_fds"]) == (expected["cwd"], expected["pass_fds"])
    configuration = json.loads((tmp_path / "channel" / GIT_READ_MCP_CONFIG).read_text())
    channel = str(tmp_path / "channel")
    assert configuration == {"mcpServers": {"wfc_git": {
        "type": "stdio", "command": "/usr/bin/python3",
        "args": ["-I", "-S", "-B", f"{channel}/{RELAY_NAME}", channel], "timeout": 20000}}}


@pytest.mark.parametrize("case", ["codex_cli/direct", "codex_cli/bubblewrap"])
def test_a_codex_launch_with_an_endpoint_gains_exactly_the_mcp_server_entries(
        case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    expected = golden._adapter_golden(case)
    captured = _capture(case, tmp_path, monkeypatch, endpoint=True)
    argv = list(expected["argv"])
    at = argv.index("sandbox_workspace_write.network_access=true") + 1
    channel = "<root>/channel"
    argv[at:at] = [
        "-c", 'mcp_servers.wfc_git.command="/usr/bin/python3"',
        "-c", f'mcp_servers.wfc_git.args=["-I","-S","-B","{channel}/{RELAY_NAME}","{channel}"]',
        "-c", "mcp_servers.wfc_git.enabled_tools=[" + ",".join(f'"{tool}"' for tool in TOOLS) + "]",
        "-c", "mcp_servers.wfc_git.required=true",
        "-c", "mcp_servers.wfc_git.startup_timeout_sec=20",
        "-c", "mcp_servers.wfc_git.tool_timeout_sec=20",
    ]
    assert captured["argv"] == argv
    assert {key: value for key, value in captured.items() if key != "argv"} == {
        key: value for key, value in expected.items() if key != "argv"}


UNUSUAL_CHANNELS = [
    "/state/run root/provider-channel/INV-1",
    '/state/"quoted"/back\\slash/INV-1',
    "/state/näme-漢\U0001f600/INV-1",
    "/state/control\x01and\x7fdel/INV-1",
]


@pytest.mark.parametrize("channel", UNUSUAL_CHANNELS)
def test_the_codex_entries_are_correct_toml_for_an_unusual_channel_path(channel: str):
    tomllib = pytest.importorskip("tomllib")
    adapter = CodexCliAdapter(Path("/results"), model="m", reasoning_effort="high",
                              git_read=GitReadEndpoint(channel))
    arguments = adapter.git_read_arguments()
    assert arguments[0::2] == ("-c",) * 6
    parsed = {}
    for item in arguments[1::2]:
        key, _, value = item.partition("=")
        parsed[key] = tomllib.loads(f"value = {value}")["value"]
    assert parsed == {
        "mcp_servers.wfc_git.command": RELAY_INTERPRETER,
        "mcp_servers.wfc_git.args": relay_argv(channel)[1:],
        "mcp_servers.wfc_git.enabled_tools": list(TOOLS),
        "mcp_servers.wfc_git.required": True,
        "mcp_servers.wfc_git.startup_timeout_sec": 20,
        "mcp_servers.wfc_git.tool_timeout_sec": 20,
    }


def test_the_authentication_probe_vector_is_unchanged_by_an_endpoint(tmp_path: Path):
    plain = ClaudeCliAdapter(tmp_path, model="m", reasoning_effort="high", extra_environment_names=())
    held = replace(plain, git_read=GitReadEndpoint(str(tmp_path)))
    settings = tmp_path / "claude-closed-settings.json"
    assert held.authentication_argv(settings) == plain.authentication_argv(settings) == (
        "claude", "--restricted", "--settings", str(settings), "auth", "status", "--json")


def test_the_endpoint_carries_the_server_the_relay_and_the_provider_timeout():
    endpoint = GitReadEndpoint("/run/provider-channel/INV-1")
    assert endpoint.server == SERVER_NAME == "wfc_git"
    assert (endpoint.command, *endpoint.args) == tuple(relay_argv("/run/provider-channel/INV-1"))
    assert endpoint.tools == TOOLS and endpoint.tool_names() == TOOL_NAMES
    assert endpoint.timeout_seconds == 20
    with pytest.raises(ValueError, match="GitReadEndpoint"):
        ClaudeCliAdapter(Path("/r"), model="m", reasoning_effort="high", extra_environment_names=(),
                         git_read="/run/provider-channel/INV-1")
    with pytest.raises(ValueError, match="GitReadEndpoint"):
        CodexCliAdapter(Path("/r"), model="m", reasoning_effort="high", git_read="/run/provider-channel/INV-1")


@pytest.mark.parametrize("name", [name for name, _ in CLAUDE_GIT_READ_PROFILE])
def test_the_two_claude_profile_names_are_reserved_for_the_adapter(name: str):
    with pytest.raises(EnvironmentNameError, match=f"{name} is reserved \\(provider_owned: {name}\\)"):
        validate_name(name)
    with pytest.raises(CommissionError, match=name):
        consumer_config_from_yaml(BASE_CONFIG + f"development_environment:\n  agent_only:\n    {name}: '0'\n")
    with pytest.raises(EnvironmentNameError):
        validate_claude_extra_environment_names((name,))
    with pytest.raises(EnvironmentNameError):
        ClaudeCliAdapter(Path("/r"), model="m", reasoning_effort="high", extra_environment_names=(name,))


@pytest.mark.parametrize(("adapter", "profile"), [
    ("codex_cli", CLAUDE_GIT_READ_PROFILE),
    ("claude_cli", (("PATH", "/x"),)),
    ("claude_cli", (("ANTHROPIC_API_KEY", "x"),)),
    ("claude_cli", (("FIXTURE", "1"),)),
    ("claude_cli", CLAUDE_GIT_READ_PROFILE + CLAUDE_GIT_READ_PROFILE[:1]),
    ("claude_cli", (("CLAUDE_CODE_DISABLE_CLAUDE_MDS", "1\n2"),)),
])
def test_only_the_adapters_own_reserved_names_can_be_profile_assignments(adapter, profile):
    with pytest.raises(ResourcePlanError):
        compose_environment(adapter=adapter, mode="direct", launch_environment={}, declared_names=(),
                            scratch="/tmp/s" if adapter == "claude_cli" else None, profile=profile)


def test_a_profile_assignment_overrides_no_launch_environment_value():
    composed = compose_environment(
        adapter="claude_cli", mode="direct", declared_names=(), scratch="/tmp/s", profile=CLAUDE_GIT_READ_PROFILE,
        launch_environment={"PATH": "/usr/bin", "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "0"})
    assert composed.environment["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
    assert composed.environment["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert dict(composed.plan.assigned)["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"


# -- TW-5: the context lines ---------------------------------------------------

def _context_run():
    workflow = profile({"implement": phase({"done": route("complete")})})
    run = replace(run_for(workflow), baseline_head="b" * 40, current_head="c" * 40)
    return run, workflow


def test_with_the_capability_exactly_four_context_lines_appear():
    run, workflow = _context_run()
    plain = operator._reconstructed_context(run, workflow, Path("/unused"), (), ())
    active = operator._reconstructed_context(run, workflow, Path("/unused"), (), (), git_read_tools=TOOLS)
    plain_lines = plain[0].content.split("\n")
    active_lines = active[0].content.split("\n")
    assert active_lines[:4] == plain_lines[:4]
    assert active_lines[4:8] == [
        "git_read=active", "git_read_server=wfc_git", "git_read_tools=" + ",".join(TOOLS),
        "run_baseline=" + "b" * 40,
    ]
    assert active_lines[8:] == plain_lines[4:]
    assert active[0].reference == plain[0].reference


def test_without_the_capability_the_context_is_byte_identical():
    run, workflow = _context_run()
    plain = operator._reconstructed_context(run, workflow, Path("/unused"), (), ())
    assert operator._reconstructed_context(run, workflow, Path("/unused"), (), (), git_read_tools=()) == plain
    assert plain[0].content == "\n".join((
        "provenance=coordinator_derived", "current_phase=implement", "current_head=" + "c" * 40,
        "durable_artifacts=",
    ))
    assert "git_read" not in plain[0].content and "run_baseline" not in plain[0].content


def test_the_operating_contract_is_unchanged():
    from tests.architecture.test_package_boundaries import ACCEPTED_CONTRACT

    contract = load_agent_operating_contract()
    assert REVIEWED_SHA256 == ACCEPTED_CONTRACT["sha256"] == contract.sha256
    assert "git_read" not in contract.text


# -- TW-6: the archive -----------------------------------------------------------

def test_the_call_log_is_archived_and_the_channel_files_are_not(tmp_path: Path):
    assert "git-read.jsonl" in CHECKOUT_ALLOW and operator.GIT_READ_LOG == "git-read.jsonl"
    checkout_dir = tmp_path / "run" / "checkouts" / "checkout-1"
    invocation_dir = checkout_dir / "provider-channel" / "INV-1"
    invocation_dir.mkdir(parents=True)
    (checkout_dir / "run.json").write_text("{}")
    record = {"kind": "call", "run": "RUN-1", "hop": "H001", "invocation": "INV-1", "sequence": 1,
              "tool": "read_file", "arguments": {"revision": "a" * 40, "path": "src/x.py"}, "outcome": "ok",
              "code": None, "answered_bytes": 10, "answer_sha256": "f" * 64, "duration_ms": 3}
    (checkout_dir / "git-read.jsonl").write_text(json.dumps(record) + "\n")
    (invocation_dir / RELAY_NAME).write_text("relay")
    (invocation_dir / GIT_READ_MCP_CONFIG).write_text("{}")
    (invocation_dir / "claude-closed-settings.json").write_text("{}")
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.getcwd()
    try:
        os.chdir(invocation_dir)
        listener.bind(SOCKET_NAME)
    finally:
        os.chdir(previous)
        listener.close()
    run_dir = tmp_path / "run"
    planned = {path.relative_to(run_dir).as_posix() for path in _plan_run_files(run_dir)}
    assert planned == {"checkouts/checkout-1/run.json", "checkouts/checkout-1/git-read.jsonl",
                       "checkouts/checkout-1/provider-channel/INV-1/claude-closed-settings.json"}
    copied: list[dict] = []
    collect_run_files(run_dir, tmp_path / "attempt", copied)
    paths = {entry["path"] for entry in copied}
    assert "run/checkouts/checkout-1/git-read.jsonl" in paths
    assert not any(name in path for path in paths for name in (SOCKET_NAME, RELAY_NAME, GIT_READ_MCP_CONFIG))
    assert (tmp_path / "attempt" / "run/checkouts/checkout-1/git-read.jsonl").read_text() == json.dumps(record) + "\n"
    _guard_raw_credentials(tmp_path / "attempt", paths)
