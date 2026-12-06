"""The Codex provider state under the boundary (S4 of
FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION; closes
BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY).

Layer 1, deterministic, no provider and no real `bwrap` (``shutil.which`` is
pointed at a fake executable that is never run):

* the declaration: adapter code declares provider state, ``CODEX_HOME`` and
  one credential placement; another adapter, a second placement, a writable
  placement and inadmissible names are refused (I-1, I-5);
* the composed environment gains ``CODEX_HOME`` under ``bubblewrap`` only,
  never from the launch environment and never naming the credential;
* the constrained placement in the generic boundary and its refusals --
  escaping destinations, symlink games, a second placement, a missing or
  ambiguous authentication path, a writable credential bind;
* the resolver's description of the area and the placed credential;
* the S2 lifecycle of the provider-state area in the Coordinator's scope:
  fresh, exclusive, removed after normal, failed and interrupted
  invocations and before evidence, measured and recorded, swept, never
  referenced by an evidence environment;
* the Codex adapter outside the dispatch frame provisions and removes its own.

The real-`bwrap` counterpart is ``tests/integration/test_provider_state_bwrap.py``.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import types
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import ClassVar

import pytest

from workflow_coordinator import codex_adapter as codex_adapter_module
from workflow_coordinator import execution_boundary
from workflow_coordinator import execution_launcher as launcher
from workflow_coordinator import operator
from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionOutcome, AgentExecutionRequest,
    ExecutionResultValidationError, Invocation,
)
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.codex_adapter import PROVIDER_STATE, CodexCliAdapter, CodexCliError
from workflow_coordinator.execution_boundary import (
    PROVIDER_STATE_DESTINATION, BoundaryConfigurationError, build_argv, validate,
)
from workflow_coordinator.execution_launcher import (
    BoundaryGrant, WorkAreaBudget, create_work_area, provider_state_area_name, sweep_work_areas,
    validate_grant, work_area_name,
)
from workflow_coordinator.resource_plan import (
    Access, CredentialPlacement, EnvironmentNameError, EnvironmentSource, Origin,
    ProviderStateDeclaration, Resource, ResourceClass, ResourcePlanError, compose_environment,
    provider_state_required, resolve_resource_plan, validate_provider_state_declaration,
)

INVOCATION = Invocation("RUN-S4", "H001", "INV-S4")
CREDENTIAL_TEXT = '{"fixture": "never a real credential"}\n'
STATE_NAME = provider_state_area_name("codex_cli", "RUN-S4", "H001", "INV-S4")


# -- the declaration ------------------------------------------------------------

def test_the_codex_adapter_declares_provider_state_codex_home_and_one_read_only_placement():
    assert PROVIDER_STATE.adapter == "codex_cli"
    assert PROVIDER_STATE.environment_name == "CODEX_HOME"
    assert PROVIDER_STATE.credential_placement == "auth.json"
    [placement] = PROVIDER_STATE.credential_placements
    assert placement.access is Access.READ_ONLY
    # Read off the adapter class by the dispatch frame; Claude declares none.
    assert CodexCliAdapter.PROVIDER_STATE is PROVIDER_STATE
    assert ClaudeCliAdapter.PROVIDER_STATE is None
    # The copied names stay S3's: CODEX_HOME is assigned, never copied.
    assert "CODEX_HOME" not in codex_adapter_module.ENVIRONMENT_NAMES


def test_a_second_placement_is_refused():
    with pytest.raises(ResourcePlanError, match="2 credential placements; at most one"):
        ProviderStateDeclaration("codex_cli", "CODEX_HOME",
                                 (CredentialPlacement("auth.json"), CredentialPlacement("other.json")))


def test_a_writable_credential_placement_is_refused():
    with pytest.raises(ResourcePlanError, match="read-only, never writable"):
        CredentialPlacement("auth.json", access=Access.WRITABLE)
    # The plan vocabulary refuses a writable credential resource as well.
    with pytest.raises(ResourcePlanError, match="read-only, never writable"):
        Resource(ResourceClass.CREDENTIAL, PurePosixPath("/h/auth.json"), Access.WRITABLE, Origin.OPERATOR,
                 PurePosixPath("/wfc/provider-state/auth.json"))


@pytest.mark.parametrize("destination", [
    "../auth.json", "sub/auth.json", "/etc/auth.json", ".auth.json", ".", "..", "", "auth.json/",
    "a" * 129, "auth\0.json", ("auth.json",), None,
])
def test_a_placement_destination_that_could_leave_the_area_is_refused(destination):
    with pytest.raises(ResourcePlanError, match="one plain file name inside the provider-state area"):
        CredentialPlacement(destination)


@pytest.mark.parametrize("adapter, name, message", [
    ("claude_cli", "CODEX_HOME", "reserved name CODEX_HOME"),
    ("codex_cli", "CODEX_AUTH_FILE", "credential-class"),
    ("codex_cli", "HOME", "WFC base"),
    ("codex_cli", "TMPDIR", "reserved name TMPDIR"),
    ("codex_cli", "LD_PRELOAD", "reserved name LD_PRELOAD"),
    ("codex_cli", "codex home", "invalid environment name"),
])
def test_an_inadmissible_provider_state_variable_is_refused(adapter: str, name: str, message: str):
    with pytest.raises(EnvironmentNameError, match=message):
        ProviderStateDeclaration(adapter, name)


def test_an_adapter_other_than_the_declaring_one_is_refused():
    with pytest.raises(ResourcePlanError, match="cannot be used by claude_cli.*declaring adapter"):
        validate_provider_state_declaration("claude_cli", PROVIDER_STATE)
    with pytest.raises(ResourcePlanError, match="not a ProviderStateDeclaration"):
        validate_provider_state_declaration("codex_cli", {"environment_name": "CODEX_HOME"})
    with pytest.raises(ResourcePlanError, match="unknown adapter kind"):
        ProviderStateDeclaration("local", "CODEX_HOME")


def test_provider_state_exists_under_bubblewrap_only():
    assert provider_state_required("codex_cli", "bubblewrap", PROVIDER_STATE) is True
    assert provider_state_required("codex_cli", "direct", PROVIDER_STATE) is False
    assert provider_state_required("claude_cli", "bubblewrap", None) is False
    with pytest.raises(ResourcePlanError):
        provider_state_required("claude_cli", "bubblewrap", PROVIDER_STATE)
    with pytest.raises(ResourcePlanError, match="unrecognised boundary mode"):
        provider_state_required("codex_cli", "container", PROVIDER_STATE)


# -- the composed environment ---------------------------------------------------

LAUNCH = {
    "PATH": "/usr/bin", "HOME": "/home/operator", "USER": "operator", "LANG": "C.UTF-8",
    "CODEX_HOME": "/home/operator/.codex", "HTTPS_PROXY": "http://proxy.example:3128",
    "WFC_BOUNDARY_AUTHENTICATION_PATH": "/home/operator/.codex/auth.json",
    "OPENAI_API_KEY": "never-copied",
}


def test_codex_home_names_the_area_under_bubblewrap_never_the_launch_value_or_the_credential():
    composed = compose_environment(
        adapter="codex_cli", mode="bubblewrap", launch_environment=LAUNCH,
        declared_names=codex_adapter_module.ENVIRONMENT_NAMES, scratch="/tmp/s", provider_state=PROVIDER_STATE)
    environment = dict(composed.environment)
    assert environment["CODEX_HOME"] == str(PROVIDER_STATE_DESTINATION) == "/wfc/provider-state"
    assert composed.source_of("CODEX_HOME") is EnvironmentSource.PROVIDER_STATE
    assert list(environment) == ["PATH", "HOME", "USER", "LANG", "HTTPS_PROXY", "CODEX_HOME",
                                 "TMPDIR", "TMP", "TEMP"]
    assert ("CODEX_HOME", "/wfc/provider-state") in composed.plan.assigned
    # I-5: no credential variable, no value naming the credential or its placement.
    assert not {"WFC_BOUNDARY_AUTHENTICATION_PATH", "OPENAI_API_KEY"} & set(environment)
    assert not any("auth.json" in value or ".codex" in value for value in environment.values())


def test_under_direct_the_codex_environment_is_exactly_s3s():
    with_declaration = compose_environment(
        adapter="codex_cli", mode="direct", launch_environment=LAUNCH,
        declared_names=codex_adapter_module.ENVIRONMENT_NAMES, scratch=None, provider_state=PROVIDER_STATE)
    without = compose_environment(
        adapter="codex_cli", mode="direct", launch_environment=LAUNCH,
        declared_names=codex_adapter_module.ENVIRONMENT_NAMES, scratch=None)
    assert dict(with_declaration.environment) == dict(without.environment)
    assert list(with_declaration.environment) == list(without.environment)
    assert "CODEX_HOME" not in with_declaration.environment


def test_the_composition_refuses_another_adapters_declaration_or_a_doubly_named_variable():
    with pytest.raises(ResourcePlanError, match="cannot be used by claude_cli"):
        compose_environment(adapter="claude_cli", mode="bubblewrap", launch_environment=LAUNCH,
                            declared_names=(), scratch="/tmp/s", provider_state=PROVIDER_STATE)
    with pytest.raises(ResourcePlanError, match="both as a copied name and as its provider-state variable"):
        compose_environment(adapter="codex_cli", mode="bubblewrap", launch_environment=LAUNCH,
                            declared_names=("CODEX_HOME",), scratch="/tmp/s", provider_state=PROVIDER_STATE)


# -- the constrained placement in the generic boundary ------------------------------

def _layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> types.SimpleNamespace:
    """A repository, an operator credential, a provider-state area as the
    Coordinator creates it, and a fake ``bwrap`` that is never executed."""
    repository = tmp_path / "repo"
    (repository / ".git").mkdir(parents=True)
    credential = tmp_path / "home" / ".codex" / "auth.json"
    credential.parent.mkdir(parents=True)
    credential.write_text(CREDENTIAL_TEXT)
    root = tmp_path / "areas"
    root.mkdir(mode=0o700)
    state = create_work_area(root, STATE_NAME)
    bwrap = tmp_path / "fake-bin" / "bwrap"
    bwrap.parent.mkdir()
    bwrap.write_text("#!/bin/sh\nexit 99\n")
    bwrap.chmod(0o755)
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which",
                        lambda name, *a, **k: str(bwrap) if name == "bwrap" else real_which(name, *a, **k))
    return types.SimpleNamespace(repository=repository, credential=credential, root=root, state=state,
                                 tmp_path=tmp_path)


def _validate(layout, **overrides):
    arguments = {
        "provider_state": layout.state.path, "credential_placement": "auth.json",
        "readable_host_paths": (layout.credential,),
    }
    arguments.update(overrides)
    return validate(layout.repository, [execution_boundary.Mount(None, PurePosixPath("/tmp"),
                                                                 execution_boundary.MountMode.SCRATCH)],
                    **arguments)


def _triples(argv) -> list[tuple[str, str, str]]:
    return [tuple(argv[index:index + 3]) for index in range(len(argv) - 2)]


def test_the_credential_is_bound_read_only_inside_the_area_never_copied(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    argv = build_argv(_validate(layout, external_scratch=scratch), ("provider",))
    triples = _triples(argv)
    state = ("--bind", str(layout.state.path), "/wfc/provider-state")
    placed = ("--ro-bind", str(layout.credential), "/wfc/provider-state/auth.json")
    assert triples.index(("--bind", str(scratch), "/tmp/s")) < triples.index(state) < triples.index(placed)
    assert triples.index(placed) < argv.index("--remount-ro", argv.index("/tmp/s"))
    # The credential is never bound writable anywhere, and its operator grant
    # at its own path stays read-only as before.
    assert ("--ro-bind", str(layout.credential), str(layout.credential)) in triples
    assert not any(flag == "--bind" and str(layout.credential) in (source, destination)
                   for flag, source, destination in triples)
    # Nothing was created or copied on the host.
    assert os.listdir(layout.state.path) == []
    assert layout.credential.read_text() == CREDENTIAL_TEXT


@pytest.mark.parametrize("placement", ["../auth.json", "sub/auth.json", "/auth.json", ".auth.json", "..",
                                       ("auth.json", "second.json"), ["auth.json"]])
def test_the_boundary_refuses_a_placement_that_is_not_one_plain_file_name(tmp_path, monkeypatch, placement):
    layout = _layout(tmp_path, monkeypatch)
    with pytest.raises(BoundaryConfigurationError, match="one plain file name"):
        _validate(layout, credential_placement=placement)


def test_a_placement_without_a_provider_state_area_is_refused(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    with pytest.raises(BoundaryConfigurationError, match="requires a provider state area"):
        _validate(layout, provider_state=None)


def test_a_missing_authentication_path_is_refused_where_the_adapter_places_one(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    with pytest.raises(BoundaryConfigurationError, match="exactly one provider authentication path; 0 configured"):
        _validate(layout, readable_host_paths=())
    # Without a placement the area alone needs no credential.
    assert _validate(layout, readable_host_paths=(), credential_placement=None).credential_placement is None


def test_two_authentication_paths_make_the_placement_ambiguous_and_are_refused(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    other = tmp_path / "other-auth.json"
    other.write_text("{}")
    with pytest.raises(BoundaryConfigurationError, match="exactly one provider authentication path; 2 configured"):
        _validate(layout, readable_host_paths=(layout.credential, other))


def test_a_credential_directory_is_not_placed(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    with pytest.raises(BoundaryConfigurationError, match="places a regular file"):
        _validate(layout, readable_host_paths=(layout.credential.parent,))


def test_symlink_games_are_refused(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    # A symlink planted at the placement inside the area: the area is not fresh.
    (layout.state.path / "auth.json").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(BoundaryConfigurationError, match="must be empty .*never reused"):
        _validate(layout)
    (layout.state.path / "auth.json").unlink()
    # The area itself replaced by a symlink.
    alias = tmp_path / "alias"
    alias.symlink_to(layout.state.path)
    with pytest.raises(BoundaryConfigurationError, match="must not be a symlink"):
        _validate(layout, provider_state=alias)
    # The authentication path given through a symlink.
    link = tmp_path / "auth-link.json"
    link.symlink_to(layout.credential)
    with pytest.raises(BoundaryConfigurationError, match="absolute real path"):
        _validate(layout, readable_host_paths=(link,))


def test_a_reused_area_is_refused(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    (layout.state.path / "state.sqlite").write_text("from an earlier invocation")
    with pytest.raises(BoundaryConfigurationError, match="never reused"):
        _validate(layout)


def test_an_area_overlapping_a_protected_location_is_refused(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    inside = layout.repository / "state"
    inside.mkdir()
    with pytest.raises(BoundaryConfigurationError, match="provider state area overlaps the repository"):
        _validate(layout, provider_state=inside)
    with pytest.raises(BoundaryConfigurationError, match="provider state area overlaps the provider authentication"):
        _validate(layout, provider_state=layout.credential.parent, credential_placement=None)
    with pytest.raises(BoundaryConfigurationError, match="provider state area overlaps the external scratch"):
        _validate(layout, external_scratch=layout.state.path)


def test_the_destination_must_not_overlap_another_view_destination(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    monkeypatch.setattr(execution_boundary, "PROVIDER_STATE_DESTINATION",
                        PurePosixPath(str(layout.repository)) / "state")
    with pytest.raises(BoundaryConfigurationError, match="provider state destination overlaps the repository"):
        _validate(layout)
    monkeypatch.setattr(execution_boundary, "PROVIDER_STATE_DESTINATION", PurePosixPath("/tmp/p"))
    with pytest.raises(BoundaryConfigurationError, match="provider state destination overlaps"):
        _validate(layout)


def test_the_launcher_validates_the_grant_fields(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    grant = BoundaryGrant(mode="bubblewrap", repository=layout.repository,
                          readable_host_paths=(layout.credential,), provider_state=layout.state.path,
                          credential_placement="auth.json")
    validated = validate_grant(grant)
    assert (validated.provider_state, validated.credential_placement) == (layout.state.path, "auth.json")
    with pytest.raises(BoundaryConfigurationError, match="one plain file name"):
        validate_grant(replace(grant, credential_placement="../../.ssh/id_ed25519"))


# -- the resolver ---------------------------------------------------------------

def _plan(layout, grant=None, **kwargs):
    composed = compose_environment(
        adapter="codex_cli", mode="bubblewrap", launch_environment={},
        declared_names=codex_adapter_module.ENVIRONMENT_NAMES, scratch="/tmp/s", provider_state=PROVIDER_STATE)
    grant = grant or BoundaryGrant(
        mode="bubblewrap", repository=layout.repository, readable_host_paths=(layout.credential,),
        provider_state=layout.state.path, credential_placement="auth.json")
    arguments = {"environment": composed.plan, "provider_state": PROVIDER_STATE}
    arguments.update(kwargs)
    return resolve_resource_plan(adapter="codex_cli", grant=grant, **arguments)


def test_the_plan_describes_the_area_and_the_placed_credential(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    plan = _plan(layout)
    [state] = plan.of_class(ResourceClass.PROVIDER_STATE)
    assert (state.path, state.access, state.origin, state.destination) == (
        PurePosixPath(str(layout.state.path)), Access.WRITABLE, Origin.ADAPTER, PurePosixPath("/wfc/provider-state"))
    credentials = plan.of_class(ResourceClass.CREDENTIAL)
    assert {(item.path, item.destination, item.access) for item in credentials} == {
        (PurePosixPath(str(layout.credential)), None, Access.READ_ONLY),
        (PurePosixPath(str(layout.credential)), PurePosixPath("/wfc/provider-state/auth.json"), Access.READ_ONLY),
    }


def test_the_plan_refuses_provider_state_not_declared_by_the_adapter(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    with pytest.raises(ResourcePlanError, match="only the adapter's own code declares"):
        _plan(layout, provider_state=None, environment=compose_environment(
            adapter="codex_cli", mode="bubblewrap", launch_environment={}, declared_names=(),
            scratch="/tmp/s").plan)
    with pytest.raises(ResourcePlanError, match="cannot be used by claude_cli"):
        resolve_resource_plan(adapter="claude_cli", grant=BoundaryGrant(mode="bubblewrap", repository=layout.repository),
                              environment=compose_environment(
                                  adapter="claude_cli", mode="bubblewrap", launch_environment={},
                                  declared_names=(), scratch="/tmp/s").plan,
                              provider_state=PROVIDER_STATE)


def test_the_plan_refuses_a_grant_that_does_not_match_the_declaration(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    base = BoundaryGrant(mode="bubblewrap", repository=layout.repository, readable_host_paths=(layout.credential,),
                         provider_state=layout.state.path, credential_placement="auth.json")
    with pytest.raises(ResourcePlanError, match="not the one codex_cli declares"):
        _plan(layout, replace(base, credential_placement="other.json"))
    with pytest.raises(ResourcePlanError, match="not the one codex_cli declares"):
        _plan(layout, replace(base, credential_placement=None))
    with pytest.raises(ResourcePlanError, match="requires a provider state area"):
        _plan(layout, replace(base, provider_state=None))
    with pytest.raises(ResourcePlanError, match="declares provider state, but the grant carries no area"):
        _plan(layout, replace(base, provider_state=None, credential_placement=None))
    with pytest.raises(ResourcePlanError, match="requires exactly one; 0 configured"):
        _plan(layout, replace(base, readable_host_paths=()))
    with pytest.raises(ResourcePlanError, match="one plain file name"):
        _plan(layout, replace(base, credential_placement="../auth.json"))
    with pytest.raises(ResourcePlanError, match="overlaps"):
        _plan(layout, replace(base, provider_state=layout.repository / "state"))


def test_the_plan_refuses_provider_state_under_direct(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    composed = compose_environment(adapter="codex_cli", mode="direct", launch_environment={},
                                   declared_names=(), scratch=None, provider_state=PROVIDER_STATE)
    grant = BoundaryGrant(mode="direct", repository=layout.repository, provider_state=layout.state.path)
    with pytest.raises(ResourcePlanError, match="carries provider state"):
        resolve_resource_plan(adapter="codex_cli", grant=grant, environment=composed.plan,
                              provider_state=PROVIDER_STATE)
    plain = resolve_resource_plan(adapter="codex_cli", grant=replace(grant, provider_state=None),
                                  environment=composed.plan, provider_state=PROVIDER_STATE)
    assert plain.of_class(ResourceClass.PROVIDER_STATE) == ()


def test_the_plan_refuses_an_environment_naming_the_placed_credential(tmp_path, monkeypatch):
    layout = _layout(tmp_path, monkeypatch)
    from workflow_coordinator.resource_plan import EnvironmentPlan
    leaking = EnvironmentPlan(assigned=(("CODEX_HOME", "/wfc/provider-state"),
                                        ("CREDENTIAL_FILE", "/wfc/provider-state/auth.json")))
    with pytest.raises(ResourcePlanError, match="CREDENTIAL_FILE names the placed credential"):
        _plan(layout, environment=leaking)


# -- the lifecycle in the Coordinator's scope -----------------------------------

@dataclass(frozen=True)
class _Codexish:
    """A recording stand-in for the Codex adapter: frozen with a ``boundary``
    field and the declaration on its class, like the real one."""

    PROVIDER_STATE: ClassVar = PROVIDER_STATE

    boundary: BoundaryGrant
    log: list = field(compare=False)
    behaviour: str = "complete"

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        grant = self.boundary
        state = grant.provider_state
        self.log.append({
            "grant": grant, "exists": state.is_dir(), "contents": sorted(os.listdir(state)),
            "mode": stat.S_IMODE(os.lstat(state).st_mode),
            "work_contents": sorted(os.listdir(grant.external_scratch)),
        })
        (state / "sqlite").mkdir()
        (state / "sqlite" / "state.db").write_bytes(b"s" * 3000)
        (state / "installation_id").write_text("fixture")
        if self.behaviour == "raise":
            raise RuntimeError("provider transport broke")
        if self.behaviour == "interrupt":
            raise KeyboardInterrupt
        if self.behaviour == "escape":
            shutil.rmtree(state)
            state.symlink_to(grant.repository)
        return AgentExecutionOutcome("{}", 0, False, "", "")


def _scope(tmp_path: Path, *, behaviour="complete", adapter_kind="codex_cli", credential=True,
           environments=(), log=None):
    repository = tmp_path / "repo"
    repository.mkdir(exist_ok=True)
    authentication = tmp_path / "home" / ".codex" / "auth.json"
    authentication.parent.mkdir(parents=True, exist_ok=True)
    authentication.write_text(CREDENTIAL_TEXT)
    run_root = tmp_path / "run"
    run_root.mkdir(exist_ok=True)
    grant = BoundaryGrant(mode="bubblewrap", repository=repository,
                          readable_host_paths=(authentication,) if credential else ())
    log = [] if log is None else log
    provider = _Codexish(grant, log, behaviour)
    scope = operator._WorkAreaScope(
        provider, adapter_kind=adapter_kind, root=tmp_path / "root", budget=WorkAreaBudget(),
        run_root=run_root, evidence_environments=environments,
        protected={"repository": repository.resolve(), "credential": authentication.resolve()},
        coordinator_tmp=tmp_path / "coordinator-tmp", provider_state=PROVIDER_STATE,
    )
    return scope, log, run_root


def _request(repository: Path) -> AgentExecutionRequest:
    return AgentExecutionRequest(INVOCATION, "prompt", repository, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
                                 permitted_routes=("done",))


def _records(run_root: Path) -> list[dict]:
    path = run_root / operator.WORK_AREA_RECORD
    return json.loads(path.read_text())["records"] if path.exists() else []


def _by_purpose(run_root: Path) -> tuple[dict, dict]:
    """(work-area record, provider-state record); released last-created first."""
    state, work = _records(run_root)
    assert state.get("purpose") == "provider_state" and "purpose" not in work
    return work, state


def test_each_invocation_gets_a_fresh_provider_state_area_removed_before_it_returns(tmp_path: Path):
    scope, log, run_root = _scope(tmp_path)
    outcome = scope.execute(_request(tmp_path / "repo"))
    [entry] = log
    grant = entry["grant"]
    root = (tmp_path / "root").resolve()
    # Created before the provider starts: present, empty, owner-only, its own
    # name beside the work area in the Coordinator's root; the grant carries
    # it with the declared placement.
    assert grant.provider_state == root / STATE_NAME
    assert grant.external_scratch == root / work_area_name("codex_cli", "RUN-S4", "H001", "INV-S4")
    assert grant.provider_state != grant.external_scratch
    assert grant.credential_placement == "auth.json"
    assert entry["exists"] and entry["contents"] == [] and entry["mode"] == 0o700
    assert entry["work_contents"] == []
    # Gone afterwards, area and lock alike.
    assert os.listdir(root) == []
    work, state = _by_purpose(run_root)
    assert work["name"].startswith("wfc-codex-") and work["removed"] is True
    assert state["purpose"] == "provider_state" and state["name"] == STATE_NAME
    assert (state["removed"], state["bytes"], state["files"], state["walk_complete"]) == (True, 3007, 3, True)
    assert set(state["filesystem"]) == {"bytes_available", "inodes_available", "inodes_total"}
    assert state["budget_enforced"] is False and state["budget_exceeded"] == []
    work_line, state_line = outcome.diagnostics
    assert work_line.startswith(f"work area {work['name']}:")
    assert state_line.startswith(f"provider-state area {STATE_NAME}: 3007 bytes in 3 files")
    assert "inodes available" in state_line and state_line.endswith("; removed")


def test_every_invocation_gets_its_own_provider_state_area(tmp_path: Path):
    scope, log, _ = _scope(tmp_path)
    scope.execute(_request(tmp_path / "repo"))
    second = AgentExecutionRequest(Invocation("RUN-S4", "H002", "INV-S4-review"), "prompt", tmp_path / "repo",
                                   ROUTING_RESULT_ENVELOPE_CONTRACT, 5, permitted_routes=("done",))
    scope.execute(second)
    first, reviewer = log
    assert first["grant"].provider_state != reviewer["grant"].provider_state
    assert reviewer["contents"] == []


@pytest.mark.parametrize("behaviour, raised", [("raise", RuntimeError), ("interrupt", KeyboardInterrupt)])
def test_the_area_is_removed_after_a_failed_or_interrupted_invocation(tmp_path: Path, behaviour, raised):
    scope, log, run_root = _scope(tmp_path, behaviour=behaviour)
    with pytest.raises(raised):
        scope.execute(_request(tmp_path / "repo"))
    assert log and os.listdir(tmp_path / "root") == []
    assert [record["removed"] for record in _records(run_root)] == [True, True]


def test_an_adapter_other_than_the_declaring_one_is_refused_before_any_area(tmp_path: Path):
    scope, log, run_root = _scope(tmp_path, adapter_kind="claude_cli")
    with pytest.raises(operator.WorkAreaSetupError, match="declaration is refused.*cannot be used by claude_cli"):
        scope.execute(_request(tmp_path / "repo"))
    assert log == [] and not (tmp_path / "root").exists() and _records(run_root) == []


def test_the_scope_creates_no_provider_state_area_for_a_direct_grant(tmp_path: Path):
    scope, log, run_root = _scope(tmp_path)
    scope.adapter = replace(scope.adapter, boundary=replace(scope.adapter.boundary, mode="direct"))
    with pytest.raises(operator.WorkAreaSetupError, match="bubblewrap only, not under direct"):
        scope.execute(_request(tmp_path / "repo"))
    assert log == [] and not (tmp_path / "root").exists() and _records(run_root) == []


def test_a_missing_authentication_path_refuses_before_any_area(tmp_path: Path):
    scope, log, run_root = _scope(tmp_path, credential=False)
    with pytest.raises(operator.WorkAreaSetupError, match="WFC_BOUNDARY_AUTHENTICATION_PATH"):
        scope.execute(_request(tmp_path / "repo"))
    assert log == [] and not (tmp_path / "root").exists() and _records(run_root) == []


def test_an_evidence_environment_naming_the_provider_state_area_refuses_before_the_provider(tmp_path: Path):
    scope, log, _ = _scope(tmp_path, environments=[{"CACHE": f"/anywhere/{STATE_NAME}/cache"}])
    with pytest.raises(operator.WorkAreaSetupError, match="provider-state area cannot be used.*CACHE"):
        scope.execute(_request(tmp_path / "repo"))
    # The work area created before it is removed as well.
    assert log == [] and os.listdir(tmp_path / "root") == []


def test_a_provider_state_cleanup_failure_stops_before_evidence_and_the_sweep_finishes_it(tmp_path: Path):
    """I-9: the provider replaced its area with a symlink. Removal refuses to
    follow it; the work area is still removed; the Hop ends before evidence
    with a named error; the lock stays for the sweep."""
    scope, _, run_root = _scope(tmp_path, behaviour="escape")
    with pytest.raises(ExecutionResultValidationError,
                       match="provider-state area failure, stopped before trusted evidence") as raised:
        scope.execute(_request(tmp_path / "repo"))
    root = (tmp_path / "root").resolve()
    assert sorted(os.listdir(root)) == [STATE_NAME, f"{STATE_NAME}.lock"]
    assert (root / STATE_NAME).is_symlink() and (tmp_path / "repo").is_dir()
    work, state = _by_purpose(run_root)
    assert work["removed"] is True and state["removed"] is False and "not a real directory" in state["error"]
    assert any(line.startswith("work area wfc-codex-") for line in raised.value.outcome.diagnostics)
    (root / STATE_NAME).unlink()
    assert sweep_work_areas(root) == (STATE_NAME,)
    assert os.listdir(root) == []


def test_a_leftover_provider_state_area_is_swept(tmp_path: Path):
    root = tmp_path / "root"
    leftover = create_work_area(root, STATE_NAME)
    (leftover.path / "logs_1.sqlite").write_text("from a killed engine")
    os.close(leftover.lock_descriptor)
    assert sweep_work_areas(root) == (STATE_NAME,)
    assert os.listdir(root) == []


def test_the_name_is_distinct_from_the_work_area_and_refused_for_an_unknown_adapter():
    assert STATE_NAME.startswith("wfc-codex-state-") and len(STATE_NAME) == len("wfc-codex-state-") + 16
    assert STATE_NAME != work_area_name("codex_cli", "RUN-S4", "H001", "INV-S4")
    with pytest.raises(launcher.WorkAreaError, match="no provider-state area"):
        provider_state_area_name("local", "RUN-S4", "H001", "INV-S4")


# -- the Codex adapter outside the dispatch frame -----------------------------------

class _Recorder:
    PIPE = subprocess.PIPE
    TimeoutExpired = subprocess.TimeoutExpired

    def __init__(self) -> None:
        self.calls: list = []

    def Popen(self, argv, **kwargs):  # noqa: N802 -- mirrors subprocess.Popen
        environment = kwargs["env"]
        state = Path(argv[argv.index("/wfc/provider-state") - 1])
        self.calls.append((tuple(argv), environment, state.is_dir(), sorted(os.listdir(state))))
        return types.SimpleNamespace(pid=0, returncode=0, communicate=lambda *a, **k: ("", ""))


def _outside_frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, credential: bool):
    layout = _layout(tmp_path, monkeypatch)
    ambient = tmp_path / "ambient"
    ambient.mkdir()
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(ambient))
    monkeypatch.setattr(execution_boundary.tempfile, "tempdir", str(tmp_path / "areas"))
    recorder = _Recorder()
    monkeypatch.setattr(codex_adapter_module, "subprocess", recorder)
    channel = tmp_path / "channel"
    channel.mkdir()
    grant = BoundaryGrant(mode="bubblewrap", repository=layout.repository, provider_channel=channel,
                          provider_channel_writable=True,
                          readable_host_paths=(layout.credential,) if credential else ())
    adapter = CodexCliAdapter(channel, model="m", reasoning_effort="high", executable="/usr/bin/true",
                              boundary=grant)
    return adapter, recorder, ambient, layout


def test_the_codex_adapter_outside_the_frame_provisions_and_removes_its_own_area(tmp_path, monkeypatch):
    adapter, recorder, ambient, layout = _outside_frame(tmp_path, monkeypatch, credential=True)
    adapter.execute(_request(layout.repository))
    [(argv, environment, existed, contents)] = recorder.calls
    assert existed and contents == []
    assert environment["CODEX_HOME"] == "/wfc/provider-state"
    assert ("--ro-bind", str(layout.credential), "/wfc/provider-state/auth.json") in _triples(argv)
    assert os.listdir(ambient) == []


def test_the_codex_adapter_refuses_to_launch_without_the_authentication_path_it_places(tmp_path, monkeypatch):
    adapter, recorder, ambient, layout = _outside_frame(tmp_path, monkeypatch, credential=False)
    with pytest.raises(CodexCliError) as raised:
        adapter.execute(_request(layout.repository))
    assert "exactly one provider authentication path; 0 configured" in str(raised.value.__cause__)
    assert recorder.calls == [] and os.listdir(ambient) == []
