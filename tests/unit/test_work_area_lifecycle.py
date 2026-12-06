"""Per-invocation work areas in the Coordinator's dispatch frame (S2 of
FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION; AC-10, I-6, I-8, I-9).

Layer 1, deterministic: ``operator.run_serial_hops``'s production path with
the provider replaced by a recording fake (``operator._execution_adapter``)
and trusted evidence by a recording runner. Proven by observation, not by
reading the source: the area exists, fresh and empty, when the provider
starts; it is gone before any evidence command starts; it is removed after a
failed, an interrupted and a timed-out invocation; a cleanup failure stops
the Hop before evidence; every invocation gets its own area; leftovers are
swept on the next engine start, before a pending-Hop completion, which
itself creates none; a launch that references no area gets none.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import ClassVar

import pytest

from workflow_coordinator import codex_adapter, execution_launcher, operator
from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionOutcome, AgentExecutionRequest,
    ExecutionResultValidationError, Invocation,
)
from workflow_coordinator.execution_launcher import BoundaryGrant, WorkAreaBudget
from workflow_coordinator.model import (
    ExecutionBinding, RepositoryPolicy, RunExecutionConfiguration, RunStatus, WorkflowRole,
    WorkItem, new_run,
)
from workflow_coordinator.operator import OperatorPreflightError, run_serial_hops
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.slice4 import checkout_state_root, register_checkout
from tests.support import phase, prepared_evidence, profile, route, simulated_observation

PERSONAS = {WorkflowRole.WORKER: "fixture worker", WorkflowRole.INDEPENDENT_REVIEWER: "fixture reviewer"}


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


@dataclass(frozen=True)
class _Provider:
    """A recording stand-in for a provider adapter. Frozen with a
    ``boundary`` field like the real ones, so the Coordinator hands it the
    area exactly as it does them."""

    boundary: BoundaryGrant
    repository: Path
    log: list = field(compare=False)
    behaviour: str = "complete"

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        area = self.boundary.external_scratch
        invocation = request.invocation
        entry = {"hop_id": invocation.hop_id, "invocation_id": invocation.invocation_id, "area": area}
        if area is not None:
            entry.update(exists=area.is_dir(), contents=sorted(os.listdir(area)),
                         mode=stat.S_IMODE(os.lstat(area).st_mode))
            (area / "build").mkdir()
            (area / "build" / "out.bin").write_bytes(b"x" * 1000)
        self.log.append(entry)
        if self.behaviour == "raise":
            raise RuntimeError("provider transport broke")
        if self.behaviour == "interrupt":
            raise KeyboardInterrupt
        if self.behaviour == "timeout":
            return AgentExecutionOutcome(None, None, True, "", "", ("fixture timed out",))
        if self.behaviour == "escape":
            shutil.rmtree(area)
            area.symlink_to(self.repository.parent / "outside")
        if invocation.hop_id == "H001":
            self.repository.joinpath("PROOF.md").write_text(f"after {invocation.invocation_id}\n")
            result = {"schema_version": 1, "status": "completed", "requested_route": "verify",
                      "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                      "claimed_commits": [],
                      "commit_intent": {"paths": ["PROOF.md"], "subject": "docs(workflow): WI-AREA H001 fixture"},
                      "evidence_refs": [], "summary": "prepared"}
        else:
            result = {"schema_version": 1, "outcome": "completed", "requested_route": "done",
                      "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                      "claimed_commits": [], "commit_intent": None, "evidence_refs": [], "summary": "verified"}
        envelope = {"schema_version": 1, "run_id": invocation.run_id, "hop_id": invocation.hop_id,
                    "invocation_id": invocation.invocation_id, "result": result}
        return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")


class _Runner:
    """Trusted evidence as the Coordinator runs it, recording what of the
    work-area root exists when each command starts."""

    def __init__(self, root: Path):
        self.root = root
        self.seen: list[list[str]] = []

    def observe(self, command):
        self.seen.append(sorted(os.listdir(self.root)) if self.root.exists() else [])
        return simulated_observation(command)


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repository = tmp_path / "repo"
    subprocess.run(("git", "init", str(repository)), check=True, capture_output=True)
    _git(repository, "config", "user.email", "fixture@example.invalid")
    _git(repository, "config", "user.name", "Fixture")
    (repository / "PROOF.md").write_text("before\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: baseline")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "keep").write_text("outside every area")
    root = tmp_path / "coordinator-tmp"
    root.mkdir()
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(root))
    for name in ("WFC_WORK_AREA_MAX_BYTES", "WFC_WORK_AREA_MAX_FILES", "WFC_BOUNDARY_AUTHENTICATION_PATH"):
        monkeypatch.delenv(name, raising=False)
    log: list[dict] = []
    behaviours: dict[str, str] = {}
    built: list[BoundaryGrant] = []

    def build(binding, *, result_directory, executable, boundary):
        built.append(boundary)
        return _Provider(boundary, repository, log, behaviours.get(f"H{len(built):03d}", "complete"))

    monkeypatch.setattr(operator, "_execution_adapter", build)
    return SimpleNamespace(tmp_path=tmp_path, repository=repository, root=root, log=log,
                           behaviours=behaviours, built=built)


def _run(env, adapter: str = "claude_cli", *, run=None, hops: int = 2, boundary: str = "direct"):
    repository = env.repository
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "prepare": replace(phase({"verify": route("goto", "verify")}), authorized_scope=("PROOF.md",),
                           evidence=("tests",)),
        "verify": replace(phase({"done": route("complete")}, role="independent_reviewer"),
                          authorized_scope=("PROOF.md",), evidence=("tests",)),
    })
    if run is None:
        item = WorkItem(2, "WI-AREA", "fixture", "profile.yml", "repo", ("PROOF.md",), "prepare", hops, PERSONAS)
        policy = RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("PROOF.md",), 2,
                                  ("edit", "commit"), {})
        run = new_run(item, workflow, policy, run_id="RUN-AREA", baseline_head=baseline, boundary=boundary)
    state = env.tmp_path / "state"
    association = register_checkout(state, repository)
    components = {name: PromptComponent(name, name, baseline, name)
                  for name in ("worker", "independent_reviewer", "testing")}
    runner = _Runner(env.root)
    configuration = RunExecutionConfiguration(
        schema_version=1,
        bindings=MappingProxyType({role: ExecutionBinding(adapter, "fixture-model", "high") for role in PERSONAS}),
        boundary=boundary,
    )
    final, rows = run_serial_hops(
        run, workflow, repository, components, state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), task_payload="task", governing={},
        timeout_seconds=5, personas=PERSONAS, executable="fake-provider-not-resolved",
        execution_configuration=configuration, evidence_runner=runner,
        evidence_commands=prepared_evidence(repository),
    )
    run_root = checkout_state_root(state, association)
    return SimpleNamespace(final=final, rows=rows, runner=runner, run_root=run_root, workflow=workflow,
                           records=_records(run_root))


def _records(run_root: Path) -> list[dict]:
    path = run_root / operator.WORK_AREA_RECORD
    return json.loads(path.read_text())["records"] if path.exists() else []


def _areas(root: Path) -> list[str]:
    return sorted(name for name in os.listdir(root) if name.startswith("wfc-"))


def test_each_invocation_gets_a_fresh_area_removed_before_its_evidence(setup):
    outcome = _run(setup)
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = setup.log
    for entry in (worker, reviewer):
        # Created before the provider starts: present, empty, owner-only,
        # directly in the Coordinator's root, named for exactly this invocation.
        assert entry["exists"] and entry["contents"] == [] and entry["mode"] == 0o700
        assert entry["area"] == setup.root.resolve() / execution_launcher.work_area_name(
            "claude_cli", "RUN-AREA", entry["hop_id"], entry["invocation_id"])
    # Never reused: the Reviewer's area is its own and starts empty although
    # the Worker wrote into its area.
    assert worker["area"] != reviewer["area"]
    # Removed before trusted evidence: no area, no lock, when each evidence
    # command started -- and none afterwards.
    assert outcome.runner.seen == [[], []]
    assert _areas(setup.root) == []
    released = [record for record in outcome.records if record["event"] == "released"]
    assert [record["hop_id"] for record in released] == ["H001", "H002"]
    for record in released:
        assert record["removed"] is True and record["error"] is None
        assert (record["bytes"], record["files"], record["walk_complete"]) == (1000, 2, True)
        assert record["budget"] == {"max_bytes": execution_launcher.DEFAULT_WORK_AREA_MAX_BYTES,
                                    "max_files": execution_launcher.DEFAULT_WORK_AREA_MAX_FILES}
        assert record["budget_exceeded"] == [] and record["budget_enforced"] is False
        assert record["adapter"] == "claude_cli" and record["boundary"] == "direct"
        assert set(record["filesystem"]) == {"bytes_available", "inodes_available", "inodes_total"}
    # Shown where the invocation's facts are shown: its diagnostics.
    for row in outcome.rows:
        [line] = [item for item in row["diagnostics"] if item.startswith("work area wfc-claude-")]
        assert "1000 bytes in 2 files" in line and "reported, not enforced" in line


def test_an_exceeded_budget_is_reported_and_the_hop_proceeds(setup, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WFC_WORK_AREA_MAX_BYTES", "10")
    outcome = _run(setup)
    assert outcome.final.status is RunStatus.COMPLETED
    for record in outcome.records:
        assert record["budget_exceeded"] == ["bytes"] and record["bytes"] == 1000
    assert all(any("exceeded (bytes)" in line for line in row["diagnostics"]) for row in outcome.rows)


def test_an_invalid_budget_refuses_before_any_area_or_dispatch(setup, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WFC_WORK_AREA_MAX_FILES", "many")
    with pytest.raises(OperatorPreflightError, match="WFC_WORK_AREA_MAX_FILES"):
        _run(setup)
    assert setup.log == [] and _areas(setup.root) == []


@pytest.mark.parametrize("behaviour", ["raise", "timeout"])
def test_the_area_is_removed_after_a_failed_or_timed_out_invocation(setup, behaviour: str):
    setup.behaviours["H001"] = behaviour
    outcome = _run(setup)
    assert outcome.final.status is RunStatus.RECONCILE_REQUIRED
    assert len(setup.log) == 1 and setup.log[0]["exists"]
    assert outcome.runner.seen == []
    assert _areas(setup.root) == []
    [record] = outcome.records
    assert record["removed"] is True and record["files"] == 2


def test_the_area_is_removed_after_an_interrupted_invocation(setup):
    setup.behaviours["H001"] = "interrupt"
    with pytest.raises(KeyboardInterrupt):
        _run(setup)
    assert len(setup.log) == 1 and setup.log[0]["exists"]
    assert _areas(setup.root) == []


def test_a_cleanup_failure_stops_the_hop_before_evidence_and_the_next_start_refuses(setup):
    """I-9: the provider replaced its area with a symlink leaving the root.
    Removal refuses to follow it; the Hop ends as an uncertain dispatch with
    a named error and no evidence; the record and the lock file stay; the
    next engine start refuses until the operator has removed it by hand."""
    setup.behaviours["H001"] = "escape"
    outcome = _run(setup)
    assert outcome.final.status is RunStatus.RECONCILE_REQUIRED
    assert outcome.runner.seen == []
    assert (setup.tmp_path / "outside" / "keep").read_text() == "outside every area"
    [record] = outcome.records
    assert record["removed"] is False and "not a real directory" in record["error"]
    diagnostics = json.loads(next((outcome.run_root / "invocation-diagnostics").iterdir()).read_text())
    assert any("work area failure, stopped before trusted evidence" in item for item in diagnostics["diagnostics"])
    area = setup.log[0]["area"]
    assert area.is_symlink() and Path(f"{area}.lock").is_file()
    with pytest.raises(OperatorPreflightError, match="remove it by hand"):
        _run(setup, run=outcome.final)
    assert (setup.tmp_path / "outside" / "keep").read_text() == "outside every area"
    area.unlink()
    resumed = _run(setup, run=outcome.final)
    assert _areas(setup.root) == []
    assert resumed.records[-1] == {"event": "swept", "run_id": "RUN-AREA", "name": area.name}


def test_a_leftover_is_swept_on_the_next_start_and_a_live_or_foreign_one_is_not(setup):
    root = setup.root
    leftover = execution_launcher.create_work_area(root, execution_launcher.work_area_name(
        "claude_cli", "RUN-AREA", "H001", "INV-crashed"))
    (leftover.path / "half-built").write_text("from the interrupted engine")
    os.close(leftover.lock_descriptor)  # the engine died; its lock went with it
    live = execution_launcher.create_work_area(root, execution_launcher.work_area_name(
        "codex_cli", "RUN-OTHER", "H001", "INV-live"))
    foreign = root / "wfc-claude-0000000000000000"
    foreign.mkdir()
    try:
        outcome = _run(setup)
        assert not os.path.lexists(leftover.path) and not leftover.lock_path.exists()
        assert live.path.is_dir() and foreign.is_dir()
        assert outcome.records[0] == {"event": "swept", "run_id": "RUN-AREA", "name": leftover.path.name}
    finally:
        execution_launcher.release_work_area(live)


def test_the_sweep_precedes_a_pending_hop_completion_which_creates_no_area(
    setup, monkeypatch: pytest.MonkeyPatch,
):
    """I-8: the completion invokes no provider and creates no area; and a
    leftover of the interrupted Hop is gone before the completion's own
    evidence can start."""
    leftover = execution_launcher.create_work_area(setup.root, execution_launcher.work_area_name(
        "claude_cli", "RUN-AREA", "H001", "INV-interrupted"))
    os.close(leftover.lock_descriptor)
    observed: list[list[str]] = []

    def completion(run, profile, repository, **kwargs):
        observed.append(_areas(setup.root))
        return SimpleNamespace(run=replace(run, status=RunStatus.COMPLETED))

    monkeypatch.setattr(operator, "hop_completion_admitted", lambda run, profile: True)
    monkeypatch.setattr(operator, "complete_accepted_hop", completion)
    state_root = setup.tmp_path / "state"
    association = register_checkout(state_root, setup.repository)
    (checkout_state_root(state_root, association) / "dispatch.json").write_text("{}")
    outcome = _run(setup)
    assert observed == [[]]
    assert setup.built == [] and setup.log == []
    assert outcome.final.status is RunStatus.COMPLETED
    assert [record["event"] for record in outcome.records] == ["swept"]


def test_codex_under_direct_gets_no_area(setup):
    outcome = _run(setup, adapter="codex_cli")
    assert outcome.final.status is RunStatus.COMPLETED
    assert [entry["area"] for entry in setup.log] == [None, None]
    assert outcome.records == [] and _areas(setup.root) == []
    assert all(not any(item.startswith("work area") for item in row["diagnostics"]) for row in outcome.rows)



# -- the provider-state area in the dispatch frame (S4) ------------------------------

@dataclass(frozen=True)
class _DeclaringProvider(_Provider):
    """The recording provider with the Codex adapter's provider-state
    declaration on its class, where the dispatch frame reads it."""

    PROVIDER_STATE: ClassVar = codex_adapter.PROVIDER_STATE

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        state = self.boundary.provider_state
        self.log.append({"provider_state": state, "placement": self.boundary.credential_placement,
                         "state_contents": None if state is None else sorted(os.listdir(state))})
        return super().execute(request)


def _declaring(setup, monkeypatch: pytest.MonkeyPatch) -> None:
    def build(binding, *, result_directory, executable, boundary):
        setup.built.append(boundary)
        return _DeclaringProvider(boundary, setup.repository, setup.log)

    monkeypatch.setattr(operator, "_execution_adapter", build)


def test_codex_under_direct_gets_no_provider_state_area(setup, monkeypatch: pytest.MonkeyPatch):
    """Under direct the declaration changes nothing: no area, no record,
    nothing on the grant (Codex keeps its own home, as S3 left it)."""
    _declaring(setup, monkeypatch)
    outcome = _run(setup, adapter="codex_cli")
    assert outcome.final.status is RunStatus.COMPLETED
    states = [entry for entry in setup.log if "provider_state" in entry]
    assert [(entry["provider_state"], entry["placement"]) for entry in states] == [(None, None), (None, None)]
    assert outcome.records == [] and _areas(setup.root) == []


def test_the_dispatch_frame_creates_the_declared_provider_state_area_under_bubblewrap(
    setup, monkeypatch: pytest.MonkeyPatch,
):
    """The frame reads the declaration from the adapter class, creates the
    area beside the work area with the declared placement, and removes both
    before each Hop's evidence. The host-side boundary checks (bwrap probe,
    view validation) are replaced here; the view itself is covered by
    `test_provider_state.py` and the real-bwrap integration test."""
    _declaring(setup, monkeypatch)
    credential = setup.tmp_path / "credential" / "auth.json"
    credential.parent.mkdir()
    credential.write_text("{}")
    monkeypatch.setenv("WFC_BOUNDARY_AUTHENTICATION_PATH", str(credential))
    monkeypatch.setattr(operator, "_preflight_boundary", lambda *args, **kwargs: None)
    monkeypatch.setattr(operator.execution_launcher, "validate_grant", lambda *args, **kwargs: None)
    outcome = _run(setup, adapter="codex_cli", boundary="bubblewrap")
    assert outcome.final.status is RunStatus.COMPLETED
    states = [entry for entry in setup.log if "provider_state" in entry]
    assert len(states) == 2
    for entry in states:
        assert entry["provider_state"].name.startswith("wfc-codex-state-")
        assert entry["provider_state"].parent == setup.root.resolve()
        assert entry["placement"] == "auth.json" and entry["state_contents"] == []
    assert states[0]["provider_state"] != states[1]["provider_state"]
    # Removed before trusted evidence, with the work area.
    assert outcome.runner.seen == [[], []] and _areas(setup.root) == []
    released = [record for record in outcome.records if record.get("purpose") == "provider_state"]
    assert [record["hop_id"] for record in released] == ["H001", "H002"]
    assert all(record["removed"] is True for record in released)
    for row in outcome.rows:
        assert any(item.startswith("provider-state area wfc-codex-state-") for item in row["diagnostics"])


# -- the scope itself: placement and the evidence environment ----------------------

def _scope(tmp_path: Path, provider, *, environments=(), protected=None) -> operator._WorkAreaScope:
    run_root = tmp_path / "run"
    run_root.mkdir(exist_ok=True)
    return operator._WorkAreaScope(
        provider, adapter_kind="claude_cli", root=tmp_path / "root", budget=WorkAreaBudget(),
        run_root=run_root, evidence_environments=environments,
        protected=protected or {}, coordinator_tmp=tmp_path / "coordinator-tmp",
    )


def _request(repository: Path) -> AgentExecutionRequest:
    return AgentExecutionRequest(
        Invocation("RUN-S", "H001", "INV-S"), "prompt", repository, ROUTING_RESULT_ENVELOPE_CONTRACT, 5,
        permitted_routes=("done",))


def test_an_evidence_environment_naming_the_area_refuses_before_the_provider_starts(tmp_path: Path):
    log: list = []
    provider = _Provider(BoundaryGrant(mode="direct", repository=tmp_path), tmp_path, log)
    name = execution_launcher.work_area_name("claude_cli", "RUN-S", "H001", "INV-S")
    scope = _scope(tmp_path, provider, environments=[{"CACHE_DIR": f"/anywhere/{name}/cache"}])
    with pytest.raises(operator.WorkAreaSetupError, match="CACHE_DIR"):
        scope.execute(_request(tmp_path))
    assert log == [] and os.listdir(tmp_path / "root") == []


def test_an_area_overlapping_a_protected_location_refuses_before_the_provider_starts(tmp_path: Path):
    log: list = []
    provider = _Provider(BoundaryGrant(mode="direct", repository=tmp_path), tmp_path, log)
    scope = _scope(tmp_path, provider, protected={"repository": (tmp_path / "root").resolve()})
    with pytest.raises(operator.WorkAreaSetupError, match="overlaps the repository"):
        scope.execute(_request(tmp_path))
    assert log == [] and os.listdir(tmp_path / "root") == []


def test_an_evidence_environment_naming_the_area_afterwards_stops_before_evidence(tmp_path: Path):
    """The assertion also runs after removal, so nothing that named the area
    while the provider ran can reach evidence."""
    environment: dict[str, str] = {}

    @dataclass(frozen=True)
    class Leaking(_Provider):
        def execute(self, request):
            environment["LEAKED"] = str(self.boundary.external_scratch)
            return AgentExecutionOutcome("{}", 0, False, "", "")

    provider = Leaking(BoundaryGrant(mode="direct", repository=tmp_path), tmp_path, [])
    scope = _scope(tmp_path, provider, environments=[environment])
    with pytest.raises(ExecutionResultValidationError, match="LEAKED") as raised:
        scope.execute(_request(tmp_path))
    assert "stopped before trusted evidence" in str(raised.value)
    [line] = raised.value.outcome.diagnostics
    assert line.startswith("work area wfc-claude-") and line.endswith("; removed")
    assert _areas(tmp_path / "root") == []
