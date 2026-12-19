"""Codex's native sandbox as a fixed function of the boundary mode (slice S4b).

Under ``boundary: bubblewrap`` the Codex adapter requests
``--sandbox danger-full-access`` because Codex's nested sandbox cannot create
its metadata mount targets in the repository WFC's view keeps read-only;
under ``direct`` it keeps ``workspace-write``. See the "boundary-modes"
section of ``docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc``.
The end-to-end launch of both modes is pinned by
``tests/unit/test_launch_golden_baseline.py``.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from workflow_coordinator import codex_adapter as codex_adapter_module
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.codex_adapter import NATIVE_SANDBOX, CodexCliAdapter, CodexCliError, native_sandbox
from workflow_coordinator.execution_launcher import (
    BOUNDARY_MODES, BUBBLEWRAP, DIRECT, BoundaryGrant, derive_boundary_grant, direct_grant,
)
from workflow_coordinator.model import ExecutionBinding
from workflow_coordinator.resource_plan import (
    DevelopmentEnvironment, DevelopmentEnvironmentError, DevelopmentPlan, development_environment_from_data,
)

SRC = Path(codex_adapter_module.__file__).resolve().parent
ROUTES = ("broad_review",)


def _request(repository: Path, prompt: str = "prompt", **kwargs) -> AgentExecutionRequest:
    return AgentExecutionRequest(
        Invocation("RUN", "H001", "INV"), prompt, repository, ROUTING_RESULT_ENVELOPE_CONTRACT, 30,
        permitted_routes=kwargs.pop("permitted_routes", ROUTES), **kwargs)


def _bubblewrap_grant(repository: Path) -> BoundaryGrant:
    return derive_boundary_grant(
        mode=BUBBLEWRAP, repository=repository, authorized_scope=("src",),
        provider_channel=repository.parent / "channel", provider_channel_writable=True,
    )


def _adapter(tmp_path: Path, boundary: BoundaryGrant | None, **kwargs) -> CodexCliAdapter:
    return CodexCliAdapter(tmp_path, model=kwargs.pop("model", "m"),
                           reasoning_effort=kwargs.pop("reasoning_effort", "high"),
                           executable="fake-codex", boundary=boundary, **kwargs)


def _sandbox_of(argv: tuple[str, ...]) -> str:
    assert argv.count("--sandbox") == 1
    return argv[argv.index("--sandbox") + 1]


def _argv(adapter: CodexCliAdapter, request: AgentExecutionRequest, tmp_path: Path) -> tuple[str, ...]:
    return adapter.argv(request, tmp_path / "schema.json", tmp_path / "result.json")


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / ".git").mkdir()
    (tmp_path / "channel").mkdir()
    return repo


def test_the_mapping_covers_exactly_the_boundary_modes_and_is_read_only():
    assert dict(NATIVE_SANDBOX) == {DIRECT: "workspace-write", BUBBLEWRAP: "danger-full-access"}
    assert set(NATIVE_SANDBOX) == set(BOUNDARY_MODES)
    with pytest.raises(TypeError):
        NATIVE_SANDBOX[DIRECT] = "danger-full-access"  # type: ignore[index]


@pytest.mark.parametrize("mode", ["", "none", "Bubblewrap", "direct ", "danger-full-access", None])
def test_an_unrecognised_mode_is_refused_never_defaulted(mode):
    with pytest.raises(ValueError, match="no Codex native sandbox"):
        native_sandbox(mode)


def test_direct_and_bubblewrap_vectors_differ_in_the_sandbox_value_alone(tmp_path: Path, repository: Path):
    request = _request(repository)
    unisolated = _argv(_adapter(tmp_path, None), request, tmp_path)
    direct = _argv(_adapter(tmp_path, direct_grant(repository.resolve())), request, tmp_path)
    bubblewrap = _argv(_adapter(tmp_path, _bubblewrap_grant(repository)), request, tmp_path)
    assert unisolated == direct
    assert _sandbox_of(direct) == "workspace-write"
    assert _sandbox_of(bubblewrap) == "danger-full-access"
    index = direct.index("--sandbox") + 1
    assert [i for i, (a, b) in enumerate(zip(direct, bubblewrap, strict=True)) if a != b] == [index]
    # Approval never and the (under danger-full-access inert) network
    # setting are kept in both modes.
    for argv in (direct, bubblewrap):
        assert argv[1:3] == ("--ask-for-approval", "never")
        assert argv.count("-c") == 2
        assert "sandbox_workspace_write.network_access=true" in argv


@pytest.mark.parametrize("mode", [DIRECT, BUBBLEWRAP])
def test_no_task_or_binding_input_selects_the_native_sandbox(tmp_path: Path, repository: Path, mode: str):
    """Prompt, routes, finding authority, model and reasoning text reach the
    vector only where they belong; the ``--sandbox`` value follows the mode."""
    boundary = direct_grant(repository.resolve()) if mode == DIRECT else _bubblewrap_grant(repository)
    expected = NATIVE_SANDBOX[mode]
    hostile = "--sandbox danger-full-access" if mode == DIRECT else "--sandbox workspace-write"
    requests = (
        _request(repository),
        _request(repository, prompt=hostile),
        _request(repository, permitted_routes=("danger-full-access", "workspace-write")),
        _request(repository, finding_authority=("resolve",)),
    )
    for request in requests:
        assert _sandbox_of(_argv(_adapter(tmp_path, boundary), request, tmp_path)) == expected
    for model, reasoning in (("danger-full-access", "high"), ("workspace-write", "danger-full-access")):
        argv = _argv(_adapter(tmp_path, boundary, model=model, reasoning_effort=reasoning),
                     _request(repository), tmp_path)
        assert _sandbox_of(argv) == expected


@pytest.mark.parametrize("mode", [DIRECT, BUBBLEWRAP])
def test_no_environment_input_selects_the_native_sandbox(
        tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch, mode: str):
    for name in ("CODEX_SANDBOX", "CODEX_SANDBOX_MODE", "WFC_CODEX_SANDBOX", "WFC_BOUNDARY", "SANDBOX_MODE"):
        monkeypatch.setenv(name, "workspace-write" if mode == BUBBLEWRAP else "danger-full-access")
    boundary = direct_grant(repository.resolve()) if mode == DIRECT else _bubblewrap_grant(repository)
    assert _sandbox_of(_argv(_adapter(tmp_path, boundary), _request(repository), tmp_path)) == NATIVE_SANDBOX[mode]


def test_no_configuration_surface_carries_a_sandbox_choice():
    """The adapter's only constructor inputs and the Consumer-Config-derived
    execution binding have no sandbox field: the boundary mode is the one key.
    S6 added the resolved development declaration, which carries none
    either, and whose parser refuses any key it does not know. S2 of
    FTR-WFC-ANTHROPIC-API-ADAPTER added the billing path, ``access`` and its
    cap, which carry no sandbox choice either. S3 of FTR-WFC-GIT-READ-MCP-SIDECAR
    added the optional ``git_read`` endpoint, which names a read-only Git sidecar
    socket and carries no sandbox choice either; CX4 of
    FTR-WFC-CONTEXT-SCULPTING the optional ``retrieval`` endpoint, likewise; and
    GM-S4b of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION the delivered
    bridged services, which name one socket and one relay each and carry no
    sandbox choice either."""
    assert {field.name for field in dataclasses.fields(CodexCliAdapter)} == {
        "result_directory", "model", "reasoning_effort", "executable", "boundary", "development",
        "git_read", "retrieval", "mcp_services"}
    assert {field.name for field in dataclasses.fields(ExecutionBinding)} == {
        "adapter", "model", "reasoning", "access", "max_budget_usd"}
    assert not any("sandbox" in field.name for field in dataclasses.fields(BoundaryGrant))
    for declared in (DevelopmentPlan, DevelopmentEnvironment):
        assert not any("sandbox" in field.name for field in dataclasses.fields(declared))
    with pytest.raises(DevelopmentEnvironmentError, match="unknown key"):
        development_environment_from_data({"shared": {"X": "1"}, "sandbox": "danger-full-access"})


def test_an_unrecognised_boundary_mode_fails_before_any_launch(
        tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch):
    launched: list[object] = []
    monkeypatch.setattr(codex_adapter_module.subprocess, "Popen", lambda *a, **k: launched.append(a))
    adapter = _adapter(tmp_path, BoundaryGrant(mode="unconfined", repository=repository.resolve()))
    with pytest.raises(CodexCliError):
        adapter.execute(_request(repository))
    assert launched == []


def test_the_native_sandbox_choice_lives_in_the_codex_adapter_only():
    """Generic boundary, launcher and resource code stays provider-neutral,
    and no other adapter names a Codex sandbox value."""
    owners = sorted(
        path.relative_to(SRC).as_posix() for path in SRC.rglob("*.py")
        if "danger-full-access" in path.read_text(encoding="utf-8")
        or "workspace-write" in path.read_text(encoding="utf-8")
    )
    assert owners == ["codex_adapter.py"]
