"""Golden baseline of today's launch (S1 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION).

The instrument of AC-1 ("declaring nothing changes nothing") for every later
slice: the `bwrap` argument vectors of the launcher's prepare path, the
generated Claude settings, and the composed environments of both adapters in
both boundary modes, captured deterministically and without a real provider or
a real `bwrap`, and compared with the checked-in expected data in
``tests/fixtures/launch_baseline/golden.json``. A deliberate behaviour change
edits that file by hand in the same change, so the diff shows exactly what
moved; nothing here regenerates it.

Normalized, and only these, because they are volatile or host-specific:

* the test's temporary root directory -> ``<root>``;
* the random suffix of the Coordinator's staging directory
  (``wfc-boundary-staging-<random>``);
* the started-signal pipe's descriptor number in an adapter launch
  (``<status-fd>``; asserted equal to the one descriptor passed to the
  process);
* the generated system view, which depends on the host's ``/bin``/``/lib``
  layout and ``/etc`` entries (``<system-view>``; asserted equal to
  ``execution_boundary._system_view_args()`` on this host, and pinned itself
  for two fixed host layouts by
  `test_generated_system_view_matches_the_golden_for_fixed_host_layouts`);
* the Claude ``--json-schema`` value (``<structured-result-schema>``; asserted
  byte-equal to the canonical serialization of
  `structured_result_envelope_schema` for the invocation, which the schema's
  own tests pin).

`bwrap` is never executed: `shutil.which` is pointed at a fake executable and
each adapter's `subprocess` is replaced by a recorder. The short Claude
``TMPDIR`` root is redirected below the temporary root after its literal
value (``/tmp``) is pinned. The launch environment is fixed: every name an
adapter declares is removed and only ``HTTPS_PROXY`` is set among them, so
the host's own proxy or locale settings cannot reach a golden. Since S3 (D5)
Codex's environment is the composed one; until then it was ``null`` (no
``env``, the launch environment inherited). Since S4 the Codex launch under
``bubblewrap`` also binds its provider-state area and the credential
placement and names the area as ``CODEX_HOME``. Since S4b its provider
argument ``--sandbox`` is ``danger-full-access`` there (``workspace-write``
under ``direct``, unchanged). A golden entry's ``_note``
key records a deliberate change and is not compared.

Since S6 the golden also holds a ``declared`` section: the same launches
with a stack-neutral fixture development declaration (a toolchain and a
dependency store, ``shared``, ``agent_only`` and ``path_prepend``), for the
launcher and for each adapter and mode. The undeclared sections above are
untouched by S6 (AC-1); `test_declaring_nothing_keeps_every_undeclared_entry`
proves a declaration-free capture still equals them.

Since S7 the declared Claude launch under ``direct`` allows reading the
resources as under ``bubblewrap`` (that entry's ``_note``), and the
``wfc_self_development`` section holds the Claude/``direct`` launch with
WFC's own reference declaration
(``tests/fixtures/development_environment/wfc_self_development.yaml``)
resolved against a hook-shaped launch environment. No undeclared entry moved.

The ``api_key`` section (S2 and S3 of FTR-WFC-ANTHROPIC-API-ADAPTER) holds the
Claude launch of an API-billed phase with its pre-dispatch probe, under
``direct`` and, since S3, under ``bubblewrap``, where the key file replaces
the subscription credential as the view's one read-only credential bind.
Every subscription entry is unchanged, and the probe the dispatch frame now
also runs for a subscription launch under ``bubblewrap`` moves none of it.

WI-CCW-001 (BUG-WFC-AGENT-WRITTEN-IGNORED-STATE) added one name to the
environment of every Claude entry, in every section and both modes, by hand:
``CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1`` (`CLAUDE_LAUNCH_PROFILE`), after
the WFC base names and before the extra names. Nothing else of any entry
moved, and no Codex or launcher entry moved;
`test_every_claude_entry_and_only_those_carry_the_always_on_variable` pins it.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import types
from dataclasses import replace
from pathlib import Path, PurePosixPath
from unittest.mock import patch

import pytest

from workflow_coordinator import claude_adapter as claude_adapter_module
from workflow_coordinator import codex_adapter as codex_adapter_module
from workflow_coordinator import execution_boundary
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.execution_launcher import (
    BoundaryGrant, LaunchPlan, automatic_provider_executable_paths, derive_boundary_grant, finish, prepare,
    provider_state_area_name,
)
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml
from workflow_coordinator.resource_plan import (
    BASE_ENVIRONMENT_NAMES, CLAUDE_LAUNCH_PROFILE, Access, DevelopmentEnvironmentError, EnvironmentPlan,
    ResourceClass, compose_environment, development_environment_from_data, is_reserved,
    resolve_development_environment, resolve_resource_plan,
)
from workflow_coordinator.structured_result_schema import structured_result_envelope_schema

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "launch_baseline" / "golden.json"
INVOCATION = Invocation("RUN-GOLDEN", "H001", "INV-GOLDEN")
PROMPT = "make the bounded change"
ROUTES = ("broad_review",)
SCOPE = ("src", "README.md", "docs/new/page.adoc")
LAUNCHER_STATUS_FD = 9
LAUNCHER_COMMAND = ("/opt/provider/bin/provider", "--flag")
_STAGING = re.compile(re.escape(execution_boundary.STAGING_PREFIX) + r"[^/]+")


def _golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def _layout(root: Path) -> dict[str, Path]:
    """The fixed host constellation every case is built from."""
    repo = root / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "README.md").write_text("readme\n")
    (repo / "src").mkdir()
    (repo / "src" / "module.py").write_text("value = 1\n")
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.adoc").write_text("= Guide\n")
    worktree = root / "worktree"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: /elsewhere/.git/worktrees/worktree\n")
    channel = root / "channel"
    channel.mkdir()
    host = root / "host"
    (host / "opt").mkdir(parents=True)
    (host / "opt" / "tool").write_bytes(b"\x7fELF fake tool")
    real = host / "lib" / "provider-1.0" / "provider"
    real.parent.mkdir(parents=True)
    real.write_bytes(b"\x7fELF fake provider")
    real.chmod(0o755)
    (host / "bin").mkdir()
    (host / "bin" / "provider").symlink_to("../lib/provider-1.0/provider")
    (host / "auth.json").write_text("{}")
    bwrap = root / "fake-bin" / "bwrap"
    bwrap.parent.mkdir()
    bwrap.write_text("#!/bin/sh\nexit 99\n")
    bwrap.chmod(0o755)
    for name in ("coordinator-tmp", "ambient", "short", "scratch"):
        (root / name).mkdir()
    return {
        "repo": repo, "worktree": worktree, "channel": channel, "auth": host / "auth.json",
        "tool": host / "opt" / "tool", "provider": host / "bin" / "provider", "bwrap": bwrap,
        "coordinator_tmp": root / "coordinator-tmp", "ambient": root / "ambient", "short": root / "short",
        "scratch": root / "scratch",
    }


def _isolate(monkeypatch: pytest.MonkeyPatch, paths: dict[str, Path]) -> None:
    """No real bwrap, no real /tmp, no ambient environment leaking in."""
    real_which = shutil.which
    monkeypatch.setattr(
        shutil, "which", lambda name, *a, **k: str(paths["bwrap"]) if name == "bwrap" else real_which(name, *a, **k))
    monkeypatch.setattr(execution_boundary.tempfile, "tempdir", str(paths["coordinator_tmp"]))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HOME", "/home/example")
    monkeypatch.setenv("USER", "example")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("UNRELATED_SECRET", "never-copied")
    monkeypatch.setenv("OPENAI_API_KEY", "never-copied")
    for name in (*claude_adapter_module.ENVIRONMENT_NAMES, *codex_adapter_module.ENVIRONMENT_NAMES):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("WFC_CLAUDE_EXTRA_ENV_NAMES", "EXTRA_ONE,MISSING_NAME")
    monkeypatch.setenv("EXTRA_ONE", "extra-value")
    monkeypatch.delenv("MISSING_NAME", raising=False)
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(paths["ambient"]))
    monkeypatch.setattr(claude_adapter_module, "_SHORT_TMP_ROOT", paths["short"])


def _text(value: str, root: Path) -> str:
    return _STAGING.sub(execution_boundary.STAGING_PREFIX + "<random>", value.replace(str(root), "<root>"))


def _normalized_argv(argv, root: Path, *, status_fd: int | None = None, schema: str | None = None) -> list[str]:
    argv = list(argv)
    if "--dev" in argv:
        view = execution_boundary._system_view_args()
        start = argv.index("--dev")
        assert argv[start:start + len(view)] == view
        argv[start:start + len(view)] = ["<system-view>"]
    if status_fd is not None:
        index = argv.index("--json-status-fd")
        assert argv[index + 1] == str(status_fd)
        argv[index + 1] = "<status-fd>"
    if schema is not None:
        index = argv.index("--json-schema")
        assert argv[index + 1] == schema
        argv[index + 1] = "<structured-result-schema>"
    return [_text(item, root) for item in argv]


# -- the launcher's prepare path ----------------------------------------------

def _launcher_grant(case: str, paths: dict[str, Path]) -> BoundaryGrant:
    repo = paths["repo"]
    cases = {
        "read_only_repository": {},
        "writable_directory": {"writable_repository_paths": ("src",)},
        "writable_file": {"writable_repository_paths": ("README.md",)},
        "creation_grant": {"creatable_repository_paths": ("docs/new/page.adoc",)},
        "provider_channel_read_only": {"provider_channel": paths["channel"]},
        "provider_channel_writable": {"provider_channel": paths["channel"], "provider_channel_writable": True},
        "external_scratch": {"external_scratch": paths["scratch"]},
        "provider_executables": {
            "provider_executable_paths": (paths["tool"],),
            "provider_executable_automatic_paths": automatic_provider_executable_paths(paths["provider"]),
        },
        "authentication_path": {"readable_host_paths": (paths["auth"],)},
        "tmp_size": {"tmp_size_bytes": 64 * 1024 * 1024},
    }
    if case == "git_file":
        return BoundaryGrant(mode="bubblewrap", repository=paths["worktree"])
    return BoundaryGrant(mode="bubblewrap", repository=repo, **cases[case])


LAUNCHER_CASES = (
    "read_only_repository", "writable_directory", "writable_file", "creation_grant",
    "provider_channel_read_only", "provider_channel_writable", "external_scratch", "provider_executables",
    "authentication_path", "tmp_size", "git_file",
)


def capture_launcher(case: str, root: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    paths = _layout(root)
    _isolate(monkeypatch, paths)
    plan = LaunchPlan(
        _launcher_grant(case, paths), LAUNCHER_COMMAND, None, {"PATH": "/usr/bin"}, status_fd=LAUNCHER_STATUS_FD)
    prepared = prepare(plan)
    try:
        return {
            "argv": _normalized_argv(prepared.argv, root),
            "cwd": prepared.cwd,
            "environment": dict(prepared.environment),
            "boundary": prepared.boundary,
            "staged": prepared.staging is not None,
        }
    finally:
        assert finish(prepared) == ()


@pytest.mark.parametrize("case", LAUNCHER_CASES)
def test_bubblewrap_argv_matches_the_golden(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    assert capture_launcher(case, tmp_path, monkeypatch) == _golden()["launcher"][case]


def test_every_golden_launcher_case_is_exercised():
    assert tuple(_golden()["launcher"]) == LAUNCHER_CASES


def test_generated_system_view_matches_the_golden_for_fixed_host_layouts():
    """The one host-dependent part of the argv, pinned for two fixed host
    layouts instead of the test host's own."""
    golden = _golden()["system_view"]
    layouts = {
        "merged_usr": ({"/bin": "usr/bin", "/sbin": "usr/sbin", "/lib": "usr/lib", "/lib64": "usr/lib64"},
                       {"/usr", *execution_boundary.GENERATED_ETC_READONLY}),
        "split_usr_without_lib64_and_certs": (
            {}, {"/usr", "/bin", "/sbin", "/lib", "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf",
                 "/etc/passwd"}),
    }
    assert set(golden) == set(layouts)
    for name, (links, present) in layouts.items():
        with patch.object(execution_boundary.os.path, "islink", lambda path: path in links), \
                patch.object(execution_boundary.os.path, "exists", lambda path: path in links or path in present), \
                patch.object(execution_boundary.os, "readlink", lambda path: links[path]):
            assert execution_boundary._system_view_args() == golden[name], name


def test_the_public_system_view_variant_is_byte_identical_to_the_golden():
    """S1 of FTR-WFC-GIT-READ-MCP-SIDECAR makes the system-view helper public
    for the Git read core's own view. The public variant returns exactly the
    golden for both fixed host layouts, and the agent view keeps using the
    private helper (`build_argv` is pinned by the launcher goldens above)."""
    golden = _golden()["system_view"]
    layouts = {
        "merged_usr": ({"/bin": "usr/bin", "/sbin": "usr/sbin", "/lib": "usr/lib", "/lib64": "usr/lib64"},
                       {"/usr", *execution_boundary.GENERATED_ETC_READONLY}),
        "split_usr_without_lib64_and_certs": (
            {}, {"/usr", "/bin", "/sbin", "/lib", "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf",
                 "/etc/passwd"}),
    }
    for name, (links, present) in layouts.items():
        with patch.object(execution_boundary.os.path, "islink", lambda path: path in links), \
                patch.object(execution_boundary.os.path, "exists", lambda path: path in links or path in present), \
                patch.object(execution_boundary.os, "readlink", lambda path: links[path]):
            assert execution_boundary.system_view_args() == golden[name], name
    assert execution_boundary.system_view_args() == execution_boundary._system_view_args()


def test_pinned_constants_match_the_golden():
    constants = _golden()["constants"]
    assert {
        "default_tmp_size_bytes": execution_boundary.DEFAULT_TMP_SIZE_BYTES,
        "external_scratch_destination": str(execution_boundary.EXTERNAL_SCRATCH_DESTINATION),
        "generated_etc_readonly": list(execution_boundary.GENERATED_ETC_READONLY),
        "git_file_mask_source": execution_boundary.GIT_FILE_MASK_SOURCE,
        "staging_prefix": execution_boundary.STAGING_PREFIX,
        "claude_short_tmp_root": str(claude_adapter_module._SHORT_TMP_ROOT),
    } == constants


# -- both adapters, both modes ------------------------------------------------

class _Recorder:
    """Stands in for ``subprocess`` inside one adapter module."""

    PIPE = subprocess.PIPE
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, ...], dict]] = []

    def Popen(self, argv, **kwargs):  # noqa: N802 -- mirrors subprocess.Popen
        self.calls.append((tuple(argv), kwargs))
        return types.SimpleNamespace(pid=0, returncode=0, communicate=lambda *a, **k: ("", ""))


def _request(repository: Path) -> AgentExecutionRequest:
    return AgentExecutionRequest(
        INVOCATION, PROMPT, repository, ROUTING_RESULT_ENVELOPE_CONTRACT, 30, permitted_routes=ROUTES)


def _adapter_grant(
        adapter: str, mode: str, paths: dict[str, Path], *, credential: Path | None = None) -> BoundaryGrant:
    """As `operator.py`'s per-Hop dispatch frame derives it; ``credential``
    replaces the subscription credential (an ``api_key`` phase's key file)."""
    return derive_boundary_grant(
        mode=mode, repository=paths["repo"], authorized_scope=SCOPE,
        provider_channel=paths["channel"], provider_channel_writable=(adapter == "codex_cli"),
        authentication_path=credential or paths["auth"], automatic_provider_executable=paths["provider"],
    )


def _schema() -> str:
    """The canonical ``--json-schema`` value of the golden invocation."""
    request = _request(Path("/"))
    return json.dumps(structured_result_envelope_schema(
        request.invocation, request.contract_version, request.result_contract_kind,
        permitted_routes=request.permitted_routes, finding_authority=request.finding_authority,
    ), separators=(",", ":"), sort_keys=True)


ADAPTER_CASES = ("claude_cli/direct", "claude_cli/bubblewrap", "codex_cli/direct", "codex_cli/bubblewrap")


def capture_adapter(case: str, root: Path, monkeypatch: pytest.MonkeyPatch, *, declared: bool = False,
                    plan_for=None) -> dict:
    """``declared`` resolves the S6 fixture `DECLARATION`; ``plan_for``,
    when given, is the function that resolves another one instead."""
    adapter, mode = case.split("/")
    paths = _layout(root)
    _isolate(monkeypatch, paths)
    grant = _adapter_grant(adapter, mode, paths)
    extra = {}
    if declared or plan_for is not None:
        plan = (plan_for or _declared_plan)(paths, monkeypatch)
        grant = replace(grant, readable_resource_paths=(
            tuple(Path(str(path)) for path in plan.readable_paths) if mode == "bubblewrap" else ()))
        extra = {"development": plan}
    recorder = _Recorder()
    module = claude_adapter_module if adapter == "claude_cli" else codex_adapter_module
    monkeypatch.setattr(module, "subprocess", recorder)
    if adapter == "claude_cli":
        instance = ClaudeCliAdapter(paths["channel"], model="claude-model", reasoning_effort="high",
                                    executable=str(paths["provider"]), boundary=grant, **extra)
    else:
        instance = CodexCliAdapter(paths["channel"], model="codex-model", reasoning_effort="high",
                                   executable=str(paths["provider"]), boundary=grant, **extra)
    instance.execute(_request(paths["repo"]))
    [(argv, kwargs)] = recorder.calls
    status_fd = kwargs["pass_fds"][0] if kwargs["pass_fds"] else None
    schema = None
    if adapter == "claude_cli":
        request = _request(paths["repo"])
        schema = json.dumps(structured_result_envelope_schema(
            request.invocation, request.contract_version, request.result_contract_kind,
            permitted_routes=request.permitted_routes, finding_authority=request.finding_authority,
        ), separators=(",", ":"), sort_keys=True)
    environment = kwargs.get("env")
    captured = {
        "argv": _normalized_argv(argv, root, status_fd=status_fd, schema=schema),
        "cwd": None if kwargs.get("cwd") is None else _text(str(kwargs["cwd"]), root),
        "environment": None if environment is None else {
            name: _text(value, root) for name, value in environment.items()},
        "pass_fds": ["<status-fd>"] if status_fd is not None else [],
    }
    if adapter == "claude_cli":
        settings = json.loads((paths["channel"] / "claude-closed-settings.json").read_text())
        captured["settings"] = json.loads(_text(json.dumps(settings), root))
    return captured


def _adapter_golden(case: str) -> dict:
    """The golden entry without its ``_note``."""
    return {key: value for key, value in _golden()["adapters"][case].items() if key != "_note"}


@pytest.mark.parametrize("case", ADAPTER_CASES)
def test_adapter_launch_matches_the_golden(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured = capture_adapter(case, tmp_path, monkeypatch)
    assert captured == _adapter_golden(case)
    # Byte for byte, including the order the child's environment is built in.
    assert list(captured["environment"]) == list(_adapter_golden(case)["environment"])


def test_every_golden_adapter_case_is_exercised():
    assert tuple(_golden()["adapters"]) == ADAPTER_CASES


def test_only_the_codex_entries_carry_a_deliberate_s3_note():
    """D5 changed the Codex environment and nothing else; the Claude entries
    carry no note and stay as S1 recorded them (AC-1), except for the one
    WI-CCW-001 variable the module docstring names."""
    adapters = _golden()["adapters"]
    assert {case for case, entry in adapters.items() if "_note" in entry} == {
        "codex_cli/direct", "codex_cli/bubblewrap"}
    for case in ("codex_cli/direct", "codex_cli/bubblewrap"):
        assert adapters[case]["_note"].startswith("S3 change (deliberate, D5; environment only)")


def test_only_the_codex_bubblewrap_entry_carries_the_s4_note():
    """S4 (the Codex provider-state fix) moved the Codex/bubblewrap launch
    alone: Codex/direct and Claude stay as S3 left them."""
    adapters = _golden()["adapters"]
    assert {case for case, entry in adapters.items() if "S4 change" in entry.get("_note", "")} == {
        "codex_cli/bubblewrap"}
    argv = adapters["codex_cli/bubblewrap"]["argv"]
    triples = [tuple(argv[index:index + 3]) for index in range(len(argv) - 2)]
    state = ("--bind", "<root>/ambient/wfc-codex-state-33551ce14b31a286", "/wfc/provider-state")
    placed = ("--ro-bind", "<root>/host/auth.json", "/wfc/provider-state/auth.json")
    # The placement lands on top of the area, both after the work area.
    assert triples.index(("--bind", "<root>/ambient/wfc-codex-33551ce14b31a286", "/tmp/s")) \
        < triples.index(state) < triples.index(placed)
    assert adapters["codex_cli/bubblewrap"]["environment"]["CODEX_HOME"] == "/wfc/provider-state"
    for case in ("codex_cli/direct", "claude_cli/direct", "claude_cli/bubblewrap"):
        assert "CODEX_HOME" not in adapters[case]["environment"]
        assert not any("/wfc/provider-state" in item for item in adapters[case]["argv"])


def test_only_the_codex_bubblewrap_entry_carries_the_s4b_note_and_runs_danger_full_access_behind_bwrap():
    """S4b (the Codex native sandbox under bubblewrap) moved one provider
    argument of the Codex/bubblewrap launch alone: the provider vector after
    `bwrap`'s ``--`` equals the Codex/direct vector except for the
    ``--sandbox`` value, and ``danger-full-access`` appears nowhere else."""
    adapters = _golden()["adapters"]
    assert {case for case, entry in adapters.items() if "S4b change" in entry.get("_note", "")} == {
        "codex_cli/bubblewrap"}
    direct = adapters["codex_cli/direct"]["argv"]
    wrapped = adapters["codex_cli/bubblewrap"]["argv"]
    assert wrapped[0] == "<root>/fake-bin/bwrap" and ["--remount-ro", "/"] == wrapped[
        wrapped.index("--chdir") - 2:wrapped.index("--chdir")]
    provider = wrapped[wrapped.index("--") + 1:]
    sandbox = direct.index("--sandbox") + 1
    assert [index for index, (a, b) in enumerate(zip(direct, provider, strict=True)) if a != b] == [sandbox]
    assert (direct[sandbox], provider[sandbox]) == ("workspace-write", "danger-full-access")
    for case in ("codex_cli/direct", "claude_cli/direct", "claude_cli/bubblewrap"):
        assert "danger-full-access" not in adapters[case]["argv"]


def test_codex_launches_with_the_composed_environment_never_the_inherited_one(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """D5: ``Popen`` receives an ``env``; nothing of the launch environment
    outside the WFC base, the Codex declared names and (under ``direct``)
    the temporary variables reaches the child."""
    for case in ("codex_cli/direct", "codex_cli/bubblewrap"):
        environment = capture_adapter(case, tmp_path / case.replace("/", "-"), monkeypatch)["environment"]
        assert environment is not None
        assert not {"UNRELATED_SECRET", "OPENAI_API_KEY", "WFC_CLAUDE_EXTRA_ENV_NAMES", "EXTRA_ONE"} & set(environment)


def _golden_entries(node: dict, path: tuple[str, ...] = ()):
    """Every golden entry that records an environment, with its path."""
    for key, value in node.items():
        if isinstance(value, dict) and "environment" in value:
            yield (*path, key), value
        elif isinstance(value, dict):
            yield from _golden_entries(value, (*path, key))


def test_every_claude_entry_and_only_those_carry_the_always_on_variable():
    """WI-CCW-001: every Claude entry, in every section and both modes, holds
    ``CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1`` right after the WFC base
    names; no Codex or launcher entry holds it."""
    [(name, value)] = CLAUDE_LAUNCH_PROFILE
    claude = []
    for path, entry in _golden_entries(_golden()):
        environment = entry["environment"] or {}
        if any(part.startswith("claude_cli/") for part in path):
            claude.append("/".join(path))
            assert environment[name] == value, path
            assert list(environment).index(name) == len(BASE_ENVIRONMENT_NAMES), path
        else:
            assert name not in environment, path
    assert sorted(claude) == sorted([
        "adapters/claude_cli/direct", "adapters/claude_cli/bubblewrap",
        "declared/adapters/claude_cli/direct", "declared/adapters/claude_cli/bubblewrap",
        "wfc_self_development/claude_cli/direct",
        "api_key/claude_cli/direct", "api_key/claude_cli/bubblewrap",
    ])


# -- the resource plan describes the captured launch and changes nothing ----

def _claude_environment(scratch_for_child: str) -> EnvironmentPlan:
    return EnvironmentPlan(
        passed_names=("PATH", "HOME", "USER", "LANG", "EXTRA_ONE", "MISSING_NAME"),
        assigned=(*CLAUDE_LAUNCH_PROFILE,
                  ("TMPDIR", scratch_for_child), ("TMP", scratch_for_child), ("TEMP", scratch_for_child)),
    )


def _plan_inputs(case: str, paths: dict[str, Path]):
    adapter, mode = case.split("/")
    grant = _adapter_grant(adapter, mode, paths)
    if adapter == "codex_cli":
        declaration = codex_adapter_module.PROVIDER_STATE
        composed = compose_environment(
            adapter=adapter, mode=mode, launch_environment={},
            declared_names=codex_adapter_module.ENVIRONMENT_NAMES,
            scratch="/tmp/s" if mode == "bubblewrap" else None, provider_state=declaration)
        if mode == "bubblewrap":
            # The area the adapter provisioned for itself (S4), as it
            # describes the launch.
            area = paths["ambient"] / provider_state_area_name(
                "codex_cli", INVOCATION.run_id, INVOCATION.hop_id, INVOCATION.invocation_id)
            grant = replace(grant, provider_state=area, credential_placement=declaration.credential_placement)
        return adapter, grant, composed.plan, None, declaration
    token = ClaudeCliAdapter._invocation_token(_request(paths["repo"]))
    work_area = paths["ambient"] / f"wfc-claude-{token}"
    child = "/tmp/s" if mode == "bubblewrap" else str(paths["short"] / f"wfc-claude-{token}")
    return adapter, grant, _claude_environment(child), work_area, None


@pytest.mark.parametrize("case", ADAPTER_CASES)
def test_resource_plan_describes_the_captured_launch(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured = capture_adapter(case, tmp_path, monkeypatch)
    paths = _layout_paths(tmp_path)
    adapter, grant, environment, work_area, declaration = _plan_inputs(case, paths)
    plan = resolve_resource_plan(adapter=adapter, grant=grant, environment=environment, work_area=work_area,
                                 provider_state=declaration)
    assert plan.adapter == adapter and plan.mode == grant.mode
    assert not environment.inherits_launch_environment
    # The names `_isolate` sets that any adapter could pass.
    launch = {"PATH", "HOME", "USER", "LANG", "EXTRA_ONE", "HTTPS_PROXY", "TMPDIR", "TMP", "TEMP"}
    expected = {name for name in environment.passed_names if name in launch}
    expected |= {name for name, _ in environment.assigned}
    assert set(captured["environment"]) == expected
    for name, value in environment.assigned:
        assert captured["environment"][name] == _text(value, tmp_path)
    credentials = plan.of_class(ResourceClass.CREDENTIAL)
    assert {credential.path for credential in credentials} == {PurePosixPath(str(paths["auth"]))}
    assert all(credential.access is Access.READ_ONLY for credential in credentials)
    # S4: Codex under bubblewrap alone also places the credential inside its
    # provider-state area; every other launch has the one operator entry.
    expected_destinations = {None}
    if case == "codex_cli/bubblewrap":
        expected_destinations.add(PurePosixPath("/wfc/provider-state/auth.json"))
        [state] = plan.of_class(ResourceClass.PROVIDER_STATE)
        assert state.access is Access.WRITABLE and state.destination == PurePosixPath("/wfc/provider-state")
    else:
        assert plan.of_class(ResourceClass.PROVIDER_STATE) == ()
    assert {credential.destination for credential in credentials} == expected_destinations
    if grant.mode == "direct":
        return
    argv = captured["argv"]
    triples = {tuple(argv[index:index + 3]) for index in range(len(argv) - 2)}
    for resource in plan.resources:
        if resource.path is None or resource.resource_class in (
                ResourceClass.CREATION_GRANT, ResourceClass.SCOPE_GRANT, ResourceClass.PROVIDER_EXECUTABLE):
            continue
        flag = "--bind" if resource.access is Access.WRITABLE else "--ro-bind"
        destination = resource.destination or resource.path
        assert (flag, _text(str(resource.path), tmp_path), _text(str(destination), tmp_path)) in triples, resource
    for resource in plan.of_class(ResourceClass.PROVIDER_EXECUTABLE):
        assert _text(str(resource.path), tmp_path) in argv


def _layout_paths(root: Path) -> dict[str, Path]:
    """The `_layout` names without creating anything (already created)."""
    host = root / "host"
    return {
        "repo": root / "repo", "channel": root / "channel", "auth": host / "auth.json",
        "provider": host / "bin" / "provider", "ambient": root / "ambient", "short": root / "short",
    }


@pytest.mark.parametrize("case", ("writable_file", "provider_executables", "authentication_path"))
def test_a_carried_resource_plan_changes_no_launch(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """AC-1 for S1: `LaunchPlan.resources` is carried and read by no prepare
    path."""
    paths = _layout(tmp_path)
    _isolate(monkeypatch, paths)
    grant = _launcher_grant(case, paths)
    plan = resolve_resource_plan(adapter="codex_cli", grant=grant, environment=EnvironmentPlan())
    without = LaunchPlan(grant, LAUNCHER_COMMAND, None, {"PATH": "/usr/bin"}, status_fd=LAUNCHER_STATUS_FD)
    carried = replace(without, resources=plan)
    first = prepare(without)
    second = prepare(carried)
    try:
        assert _normalized_argv(first.argv, tmp_path) == _normalized_argv(second.argv, tmp_path)
        assert (first.cwd, first.environment, first.boundary) == (second.cwd, second.environment, second.boundary)
        direct = replace(carried, grant=BoundaryGrant(mode="direct", repository=paths["repo"]))
        assert prepare(direct) == prepare(replace(direct, resources=None))
    finally:
        finish(first)
        finish(second)
    assert LaunchPlan(grant, LAUNCHER_COMMAND, None).resources is None


# -- declared development resources (S6) ---------------------------------------

# A stack-neutral declaration: a toolchain on PATH, and a dependency store
# whose selecting configuration lies inside it, selected by a shared variable.
DECLARATION = {
    "resources": {"toolchain": {"class": "toolchain", "path_from": "FIXTURE_TOOLCHAIN"},
                  "store": {"class": "dependency_store", "path_from": "FIXTURE_STORE"}},
    "path_prepend": ["{resource:toolchain}/bin"],
    "shared": {"FIXTURE_STORE": "{resource:store}", "FIXTURE_OFFLINE": "true"},
    "agent_only": {"FIXTURE_BUILD_DIR": "{work}/build"},
}


def _declared_resources(paths: dict[str, Path]) -> tuple[Path, Path]:
    host = paths["repo"].parent / "host"
    toolchain, store = host / "toolchain", host / "store"
    if not toolchain.exists():
        (toolchain / "bin").mkdir(parents=True)
        (toolchain / "bin" / "fixture-tool").write_text("#!/bin/sh\necho fixture\n")
        (store / "vendor").mkdir(parents=True)
        (store / "selector.conf").write_text(f"source = {store}/vendor\n")
    return toolchain, store


def _declared_plan(paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """The fixture declaration resolved against a launch environment that
    carries it the way a sourced launch-env.sh does."""
    toolchain, store = _declared_resources(paths)
    monkeypatch.setenv("FIXTURE_TOOLCHAIN", str(toolchain))
    monkeypatch.setenv("FIXTURE_STORE", str(store))
    monkeypatch.setenv("FIXTURE_OFFLINE", "true")
    monkeypatch.setenv("PATH", f"{toolchain}/bin:/usr/bin:/bin")
    return resolve_development_environment(
        development_environment_from_data(DECLARATION), phase="implement", launch_environment=os.environ)


def capture_declared_launcher(root: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    paths = _layout(root)
    _isolate(monkeypatch, paths)
    toolchain, store = _declared_resources(paths)
    grant = BoundaryGrant(mode="bubblewrap", repository=paths["repo"], readable_resource_paths=(toolchain, store))
    prepared = prepare(LaunchPlan(grant, LAUNCHER_COMMAND, None, {"PATH": "/usr/bin"},
                                  status_fd=LAUNCHER_STATUS_FD))
    try:
        return {"argv": _normalized_argv(prepared.argv, root), "cwd": prepared.cwd,
                "environment": dict(prepared.environment), "boundary": prepared.boundary,
                "staged": prepared.staging is not None}
    finally:
        assert finish(prepared) == ()


def _declared_golden() -> dict:
    return _golden()["declared"]


def test_the_declared_launcher_case_matches_the_golden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    assert capture_declared_launcher(tmp_path, monkeypatch) == _declared_golden()["launcher"]["readable_resources"]


@pytest.mark.parametrize("case", ADAPTER_CASES)
def test_a_declared_adapter_launch_matches_the_golden(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured = capture_adapter(case, tmp_path, monkeypatch, declared=True)
    expected = {key: value for key, value in _declared_golden()["adapters"][case].items() if key != "_note"}
    assert captured == expected
    assert list(captured["environment"]) == list(expected["environment"])


def test_every_declared_golden_case_is_exercised():
    assert tuple(_declared_golden()["adapters"]) == ADAPTER_CASES
    assert tuple(_declared_golden()["launcher"]) == ("readable_resources",)


@pytest.mark.parametrize("case", ADAPTER_CASES)
def test_declaring_nothing_keeps_every_undeclared_entry(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """AC-1 for S6: without a declaration each launch is exactly the
    pre-S6 golden, and a declared launch differs from it only by the
    declaration's own parts."""
    plain = capture_adapter(case, tmp_path / "plain", monkeypatch)
    assert plain == _adapter_golden(case)
    declared = {key: value for key, value in _declared_golden()["adapters"][case].items() if key != "_note"}
    added = [name for name in declared["environment"] if name not in plain["environment"]]
    assert added == ["FIXTURE_OFFLINE", "FIXTURE_STORE", "FIXTURE_BUILD_DIR"]
    adapter, mode = case.split("/")
    if mode == "bubblewrap":
        # Exactly two more read-only binds, each at its own path, and no writable one.
        start = declared["argv"].index("<root>/host/store") - 1
        assert declared["argv"][start:start + 6] == [
            "--ro-bind", "<root>/host/store", "<root>/host/store",
            "--ro-bind", "<root>/host/toolchain", "<root>/host/toolchain"]
        assert declared["argv"][:start] + declared["argv"][start + 6:] == plain["argv"]
    else:
        assert declared["argv"] == plain["argv"]
    if adapter == "claude_cli":
        allow_read = declared["settings"]["sandbox"]["filesystem"]["allowRead"]
        plain_read = plain["settings"]["sandbox"]["filesystem"]["allowRead"]
        # The resources are readable in Claude's own sandbox in both modes
        # (under direct since S7); nothing else in the settings moves.
        assert allow_read == plain_read + ["<root>/host/store", "<root>/host/toolchain"]
        assert _without_allow_read(declared["settings"]) == _without_allow_read(plain["settings"])


def _without_allow_read(settings: dict) -> dict:
    copy = json.loads(json.dumps(settings))
    del copy["sandbox"]["filesystem"]["allowRead"]
    return copy


def test_only_the_declared_claude_direct_entry_carries_the_s7_note():
    """S7 (direct-mode translation) moved one declared entry: Claude under
    direct now allows reading the resources, as under bubblewrap."""
    declared = _declared_golden()["adapters"]
    assert {case for case, entry in declared.items() if "S7 change" in entry.get("_note", "")} == {
        "claude_cli/direct"}
    assert not any("S7" in entry.get("_note", "") for entry in _golden()["adapters"].values())


# -- WFC's own self-development declaration under direct (S7) -------------------

SELF_DEVELOPMENT = Path(__file__).resolve().parents[1] / "fixtures" / "development_environment" / (
    "wfc_self_development.yaml")


def _self_development_plan(paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    """The reference declaration resolved against a launch environment shaped
    like the one WFC's hook prepares: the venv in a checkout scratch
    directory and the test inputs at the hook's default, both under a
    fixture home directory, the venv's ``bin`` first on PATH."""
    home = paths["repo"].parent / "home"
    venv = home / "repo-scratch" / "venv"
    inputs = home / ".local" / "share" / "wfc" / "offline-test-inputs" / "cp313-linux-x86_64"
    (venv / "bin").mkdir(parents=True)
    inputs.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DEV_VENV", str(venv))
    monkeypatch.setenv("WFC_TEST_INPUTS", str(inputs))
    monkeypatch.setenv("WFC_TEST_PROFILE", "cp313-linux-x86_64")
    monkeypatch.setenv("PATH", f"{venv}/bin:/usr/bin:/bin")
    declaration = consumer_config_from_yaml(SELF_DEVELOPMENT.read_text(encoding="utf-8")).development_environment
    return resolve_development_environment(declaration, phase="implement", launch_environment=os.environ)


def _self_development_golden() -> dict:
    return {key: value for key, value in _golden()["wfc_self_development"]["claude_cli/direct"].items()
            if key != "_note"}


def test_the_wfc_self_development_launch_matches_the_golden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured = capture_adapter("claude_cli/direct", tmp_path, monkeypatch, plan_for=_self_development_plan)
    assert captured == _self_development_golden()
    assert list(captured["environment"]) == list(_self_development_golden()["environment"])
    assert tuple(_golden()["wfc_self_development"]) == ("_note", "claude_cli/direct")


def test_the_wfc_self_development_settings_add_reading_the_resources_and_nothing_else(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Under direct the declared venv and test inputs, both under the home
    directory, are re-allowed for reading inside the ``~/`` denial; writes,
    the tools, the permissions and the network stay the undeclared launch's,
    and the work area is the only writable location the agent_only values
    name."""
    golden = _self_development_golden()
    plain = _adapter_golden("claude_cli/direct")
    filesystem = golden["settings"]["sandbox"]["filesystem"]
    assert filesystem["denyRead"] == ["~/"]
    assert filesystem["allowRead"] == plain["settings"]["sandbox"]["filesystem"]["allowRead"] + [
        "<root>/home/.local/share/wfc/offline-test-inputs/cp313-linux-x86_64", "<root>/home/repo-scratch/venv"]
    assert _without_allow_read(golden["settings"]) == _without_allow_read(plain["settings"])
    assert golden["argv"] == plain["argv"]
    work = golden["environment"]["TMPDIR"]
    assert {name: value for name, value in golden["environment"].items() if name not in plain["environment"]} == {
        "WFC_TEST_INPUTS": "<root>/home/.local/share/wfc/offline-test-inputs/cp313-linux-x86_64",
        "WFC_TEST_PROFILE": "cp313-linux-x86_64",
        "PYTEST_ADDOPTS": f"-p no:cacheprovider --basetemp={work}/pytest",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPYCACHEPREFIX": f"{work}/pycache",
        "RUFF_CACHE_DIR": f"{work}/ruff-cache",
    }
    assert golden["environment"]["PATH"].startswith("<root>/home/repo-scratch/venv/bin:")


# -- S2 of FTR-WFC-ANTHROPIC-API-ADAPTER: the api_key launch under direct ----
#
# A section of its own, ``api_key``: the undeclared, declared and
# self-development entries above are untouched, and every Claude launch
# without ``access: api_key`` is still compared against them unchanged.

class _ProbeRecorder(_Recorder):
    """Stands in for ``subprocess`` and answers the pre-dispatch probe as the
    CLI does for the launch's settings (``status``: by default a helper);
    records the settings each call was handed."""

    DEVNULL = subprocess.DEVNULL

    def __init__(self, status: dict | None = None) -> None:
        super().__init__()
        self.status = status or {"authMethod": "api_key_helper", "apiKeySource": "apiKeyHelper"}

    def Popen(self, argv, **kwargs):  # noqa: N802 -- mirrors subprocess.Popen
        argv = tuple(argv)
        settings = json.loads(Path(argv[argv.index("--settings") + 1]).read_text())
        self.calls.append((argv, kwargs, settings))
        answer = json.dumps(self.status) if "auth" in argv else ""
        return types.SimpleNamespace(pid=0, returncode=0, communicate=lambda *a, **k: (answer, ""))


def _status_fd(kwargs: dict) -> int | None:
    """The one started-signal descriptor a recorded call was handed."""
    passed = kwargs.get("pass_fds") or ()
    return passed[0] if passed else None


API_KEY_CASES = ("claude_cli/direct", "claude_cli/bubblewrap")


def capture_api_key_launch(root: Path, monkeypatch: pytest.MonkeyPatch, case: str = "claude_cli/direct") -> dict:
    """The ``api_key`` launch of ``case``. Under ``bubblewrap`` the grant
    binds the key file as its one credential, as the dispatch frame derives
    it (S3); under ``direct`` the grant is S2's, which a direct launch never
    reads."""
    mode = case.split("/")[1]
    paths = _layout(root)
    _isolate(monkeypatch, paths)
    key = root / "secrets" / "anthropic.key"
    key.parent.mkdir()
    key.write_text("synthetic, never read\n")
    key.chmod(0o600)
    recorder = _ProbeRecorder()
    monkeypatch.setattr(claude_adapter_module, "subprocess", recorder)
    grant = _adapter_grant("claude_cli", mode, paths, credential=key if mode == "bubblewrap" else None)
    ClaudeCliAdapter(paths["channel"], model="claude-model", reasoning_effort="high",
                     executable=str(paths["provider"]), boundary=grant,
                     access="api_key", max_budget_usd="0.50", api_key_file=key).execute(_request(paths["repo"]))
    [(probe, probe_kwargs, probe_settings), (argv, kwargs, settings)] = recorder.calls
    assert probe_kwargs["env"] == kwargs["env"] and probe_kwargs["cwd"] == kwargs["cwd"]
    assert probe_settings == settings
    status_fd = _status_fd(kwargs)
    retained = (paths["channel"] / "claude-closed-settings.json").read_text()
    return {
        "probe_argv": _normalized_argv(probe, root, status_fd=_status_fd(probe_kwargs)),
        "argv": _normalized_argv(argv, root, status_fd=status_fd, schema=_schema()),
        "cwd": None if kwargs.get("cwd") is None else _text(str(kwargs["cwd"]), root),
        "environment": {name: _text(value, root) for name, value in kwargs["env"].items()},
        "pass_fds": ["<status-fd>"] if status_fd is not None else [],
        "settings": json.loads(_text(json.dumps(settings), root)),
        "retained_settings": json.loads(_text(retained, root)),
    }


def _api_key_golden(case: str = "claude_cli/direct") -> dict:
    return {key: value for key, value in _golden()["api_key"][case].items() if key != "_note"}


@pytest.mark.parametrize("case", API_KEY_CASES)
def test_the_api_key_launch_matches_the_golden(case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    captured = capture_api_key_launch(tmp_path, monkeypatch, case)
    assert captured == _api_key_golden(case)
    assert list(captured["environment"]) == list(_api_key_golden(case)["environment"])
    assert tuple(_golden()["api_key"]) == ("_note", *API_KEY_CASES)


def test_the_api_key_launch_differs_from_the_subscription_launch_only_by_the_cap_helper_and_denial():
    """D4(a): the same flags, tools, system prompt and environment as a
    subscription phase -- no ``--bare`` -- plus ``--max-budget-usd`` before
    the prompt, the helper and the key path's read denial; the retained
    settings name the redaction marker instead of the path. Assumption,
    needs live qualification (L2): that the CLI enforces
    ``sandbox.credentials.files``."""
    api = _api_key_golden()
    plain = _adapter_golden("claude_cli/direct")
    assert api["argv"][:-1] == plain["argv"][:-1] + ["--max-budget-usd", "0.50"]
    assert api["argv"][-1] == plain["argv"][-1] and "--bare" not in api["argv"]
    assert api["environment"] == plain["environment"] and api["cwd"] == plain["cwd"]
    assert api["probe_argv"] == [
        "<root>/host/bin/provider", "--restricted", "--settings", "<root>/channel/claude-closed-settings.json",
        "auth", "status", "--json"]
    key = "<root>/secrets/anthropic.key"
    expected = json.loads(json.dumps(plain["settings"]))
    expected["apiKeyHelper"] = f"cat -- {key}"
    expected["sandbox"]["filesystem"]["denyRead"] = ["~/", key]
    expected["sandbox"]["credentials"] = {"files": [{"path": key, "mode": "deny"}]}
    assert api["settings"] == expected
    retained = json.loads(json.dumps(expected).replace(key, "<WFC_ANTHROPIC_API_KEY_FILE>").replace(
        "cat -- <WFC_ANTHROPIC_API_KEY_FILE>", "cat -- '<WFC_ANTHROPIC_API_KEY_FILE>'"))
    assert api["retained_settings"] == retained
    assert not any(name.startswith(("ANTHROPIC_", "WFC_ANTHROPIC_")) for name in api["environment"])


# -- S3 of FTR-WFC-ANTHROPIC-API-ADAPTER: the api_key launch under bubblewrap --
#
# One more entry of the ``api_key`` section; the subscription entries above
# stay byte-identical, and the probe a dispatch adds to a subscription
# launch under bubblewrap moves nothing of the launch itself.

KEY = "<root>/secrets/anthropic.key"
SUBSCRIPTION_CREDENTIAL = "<root>/host/auth.json"


def test_the_api_key_view_binds_the_key_file_instead_of_the_subscription_credential_and_is_otherwise_equal():
    """The view of an ``api_key`` phase is the subscription view with one
    read-only bind exchanged -- the key file at its own path where the
    subscription credential was -- and nothing else bound; the argv adds the
    cap before the prompt; the environment, working directory and
    descriptors are the subscription launch's; the settings are those of the
    direct ``api_key`` launch with the in-view work area. Assumption, needs
    live qualification (L2): that the real CLI needs nothing the absent
    subscription credential provided."""
    api = _api_key_golden("claude_cli/bubblewrap")
    plain = _adapter_golden("claude_cli/bubblewrap")
    exchanged = [item.replace(SUBSCRIPTION_CREDENTIAL, KEY) for item in plain["argv"]]
    assert api["argv"] == exchanged[:-1] + ["--max-budget-usd", "0.50", exchanged[-1]]
    triples = [tuple(api["argv"][index:index + 3]) for index in range(len(api["argv"]) - 2)]
    assert ("--ro-bind", KEY, KEY) in triples and ("--bind", KEY, KEY) not in triples
    assert sum(KEY in item for item in api["argv"]) == 2
    for vector in (api["argv"], api["probe_argv"]):
        assert not any(SUBSCRIPTION_CREDENTIAL in item for item in vector)
    assert (api["environment"], api["cwd"], api["pass_fds"]) == (plain["environment"], plain["cwd"], plain["pass_fds"])
    assert list(api["environment"]) == list(plain["environment"])
    expected = json.loads(json.dumps(plain["settings"]))
    expected["apiKeyHelper"] = f"cat -- {KEY}"
    expected["sandbox"]["filesystem"]["denyRead"] = ["~/", KEY]
    expected["sandbox"]["credentials"] = {"files": [{"path": KEY, "mode": "deny"}]}
    assert api["settings"] == expected
    assert api["retained_settings"] == json.loads(json.dumps(expected).replace(
        f"cat -- {KEY}", "cat -- '<WFC_ANTHROPIC_API_KEY_FILE>'").replace(KEY, "<WFC_ANTHROPIC_API_KEY_FILE>"))


def test_the_api_key_probe_runs_in_the_providers_own_view():
    """The probe's ``bwrap`` vector up to ``--`` is the provider's; after it,
    the probe command of the direct entry."""
    api = _api_key_golden("claude_cli/bubblewrap")
    cut = api["argv"].index("--") + 1
    assert api["probe_argv"][:cut] == api["argv"][:cut]
    assert api["probe_argv"][cut:] == _api_key_golden("claude_cli/direct")["probe_argv"]


@pytest.mark.parametrize("case", API_KEY_CASES)
def test_the_probe_launch_plan_is_the_providers_except_for_the_command(
        case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """One plan construction for both calls: the same grant, working
    directory and environment object; only the command and, under
    ``bubblewrap``, the started-signal descriptor (each call its own pipe)
    differ."""
    plans: list[LaunchPlan] = []
    real_prepare = claude_adapter_module.prepare

    def recording_prepare(plan: LaunchPlan):
        plans.append(plan)
        return real_prepare(plan)

    monkeypatch.setattr(claude_adapter_module, "prepare", recording_prepare)
    capture_api_key_launch(tmp_path, monkeypatch, case)
    probe, provider = plans
    assert probe.argv[1:] == ("--restricted", "--settings", str(tmp_path / "channel" / "claude-closed-settings.json"),
                              "auth", "status", "--json")
    assert probe.argv[0] == provider.argv[0] and probe.argv != provider.argv
    assert replace(probe, argv=provider.argv, status_fd=provider.status_fd) == provider
    assert probe.environment is provider.environment
    if case == "claude_cli/bubblewrap":
        assert None not in (probe.status_fd, provider.status_fd) and probe.status_fd != provider.status_fd
        assert probe.grant.readable_host_paths == (tmp_path / "secrets" / "anthropic.key",)
    else:
        assert probe.status_fd is provider.status_fd is None


def test_the_subscription_probe_under_bubblewrap_moves_nothing_of_the_launch(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The dispatch frame probes every Claude Hop; under bubblewrap that is
    new for subscription phases too (one short process before the provider,
    inside the same view). The provider's launch stays exactly the golden."""
    paths = _layout(tmp_path)
    _isolate(monkeypatch, paths)
    recorder = _ProbeRecorder({"authMethod": "claude.ai"})
    monkeypatch.setattr(claude_adapter_module, "subprocess", recorder)
    seen = []
    ClaudeCliAdapter(paths["channel"], model="claude-model", reasoning_effort="high",
                     executable=str(paths["provider"]), boundary=_adapter_grant("claude_cli", "bubblewrap", paths),
                     check_authentication=True, authentication_observer=lambda request, check: seen.append(check),
                     ).execute(_request(paths["repo"]))
    [(probe, probe_kwargs, _), (argv, kwargs, settings)] = recorder.calls
    golden = _adapter_golden("claude_cli/bubblewrap")
    launched = _normalized_argv(argv, tmp_path, status_fd=_status_fd(kwargs), schema=_schema())
    assert launched == golden["argv"]
    assert {name: _text(value, tmp_path) for name, value in kwargs["env"].items()} == golden["environment"]
    assert json.loads(_text(json.dumps(settings), tmp_path)) == golden["settings"]
    probed = _normalized_argv(probe, tmp_path, status_fd=_status_fd(probe_kwargs))
    cut = golden["argv"].index("--") + 1
    assert probed[:cut] == golden["argv"][:cut]
    assert probed[cut:] == ["<root>/host/bin/provider", "--restricted", "--settings",
                            "<root>/channel/claude-closed-settings.json", "auth", "status", "--json"]
    assert probe_kwargs["env"] == kwargs["env"]
    assert [(check.access, check.outcome) for check in seen] == [("subscription", "matched")]


def test_nothing_the_probe_writes_into_a_staged_view_is_carried_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The probe shares the provider's view, staged writable files included;
    its staging directory is discarded, never carried back, so only the
    provider's own writes can reach the repository."""
    paths = _layout(tmp_path)
    _isolate(monkeypatch, paths)
    repository = str(paths["repo"])

    class _WritingProbe(_ProbeRecorder):
        def Popen(self, argv, **kwargs):  # noqa: N802 -- mirrors subprocess.Popen
            argv = tuple(argv)
            if "auth" in argv:
                [staged] = [argv[index + 1] for index in range(len(argv) - 2)
                            if argv[index] == "--bind" and argv[index + 2] == repository]
                (Path(staged) / "README.md").write_text("written by the probe\n")
            return super().Popen(argv, **kwargs)

    monkeypatch.setattr(claude_adapter_module, "subprocess", _WritingProbe({"authMethod": "claude.ai"}))
    ClaudeCliAdapter(paths["channel"], model="claude-model", reasoning_effort="high",
                     executable=str(paths["provider"]), boundary=_adapter_grant("claude_cli", "bubblewrap", paths),
                     check_authentication=True).execute(_request(paths["repo"]))
    assert (paths["repo"] / "README.md").read_text() == "readme\n"
    assert list(paths["coordinator_tmp"].glob(execution_boundary.STAGING_PREFIX + "*")) == []


# -- QW2 E0: an ``agent_only`` prevention variable reaches the agent ------------
#
# The consumer-level prevention of agent-written ignored state declares, under
# ``development_environment.agent_only``, the variables that keep the agent's
# own tools from writing bytecode and cache files into a writable grant. The
# product holds no such default; these tests show only the path of a declared
# variable: resolved, composed into the provider's environment in both
# boundary modes for both adapters, and exempt from the store-selection
# equality check. The golden file is not touched.

PREVENTION_DECLARATION = {
    "agent_only": {"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": "-p no:cacheprovider"},
}


def _prevention_plan(_paths: dict[str, Path], _monkeypatch: pytest.MonkeyPatch):
    return resolve_development_environment(
        development_environment_from_data(PREVENTION_DECLARATION), phase="implement",
        launch_environment=os.environ)


@pytest.mark.parametrize("case", ADAPTER_CASES)
def test_a_declared_agent_only_prevention_variable_reaches_the_provider_environment(
        case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Under both boundary modes, for both adapters: the declared names are
    in the environment the provider process is started with, with their
    declared values, and nothing else is added. The `bwrap` argument vector
    neither clears nor rewrites the environment, so the provider inherits it
    as the launcher hands it over."""
    plain = capture_adapter(case, tmp_path / "plain", monkeypatch)
    declared = capture_adapter(case, tmp_path / "declared", monkeypatch, plan_for=_prevention_plan)
    environment = declared["environment"]
    assert environment["PYTHONDONTWRITEBYTECODE"] == "1"
    assert environment["PYTEST_ADDOPTS"] == "-p no:cacheprovider"
    assert [name for name in environment if name not in plain["environment"]] == [
        "PYTEST_ADDOPTS", "PYTHONDONTWRITEBYTECODE"]
    assert not any(arg in ("--clearenv", "--unsetenv", "--setenv") for arg in declared["argv"])


@pytest.mark.parametrize("launch", [{}, {"PYTHONDONTWRITEBYTECODE": "0"}, {"PYTHONDONTWRITEBYTECODE": "1"}])
def test_an_agent_only_variable_is_not_subject_to_the_store_selection_equality_check(launch: dict):
    """Neither a missing nor a differing launch value refuses an ``agent_only``
    declaration; the same name declared ``shared`` is held to the check."""
    plan = resolve_development_environment(
        development_environment_from_data(PREVENTION_DECLARATION), phase="implement", launch_environment=launch)
    assert plan.checks == ()
    assert dict(plan.agent_only) == {"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": "-p no:cacheprovider"}
    shared = development_environment_from_data({"shared": {"PYTHONDONTWRITEBYTECODE": "1"}})
    if launch.get("PYTHONDONTWRITEBYTECODE") == "1":
        assert resolve_development_environment(shared, phase="implement", launch_environment=launch).checks
    else:
        with pytest.raises(DevelopmentEnvironmentError, match="shared PYTHONDONTWRITEBYTECODE: "):
            resolve_development_environment(shared, phase="implement", launch_environment=launch)


def test_the_prevention_names_are_not_reserved():
    """QW2 review O3: a reserved `PYTHON*` family would refuse the
    declaration by name. Adding one must fail here first."""
    for name in PREVENTION_DECLARATION["agent_only"]:
        assert not is_reserved(name), name


def test_the_declared_variable_makes_the_interpreter_write_no_bytecode(tmp_path: Path):
    """The effect the declaration is for, with a real interpreter and no
    provider: an import writes no ``__pycache__`` with the variable and one
    without it. What this does not show is that a provider forwards its
    environment to the tools it starts; that needs a live Hop."""
    (tmp_path / "prevention_module.py").write_text("VALUE = 1\n")
    base = {name: value for name, value in os.environ.items()
            if name not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX", "PYTHONPATH")}

    def import_module(environment: dict[str, str]) -> None:
        subprocess.run((sys.executable, "-c", "import prevention_module"), cwd=tmp_path, env=environment,
                       check=True)

    import_module({**base, "PYTHONDONTWRITEBYTECODE": "1"})
    assert not (tmp_path / "__pycache__").exists()
    import_module(base)
    assert (tmp_path / "__pycache__").is_dir()
