"""The Git read capability in the Coordinator's dispatch frame (S3 of
FTR-WFC-GIT-READ-MCP-SIDECAR; TW-3's wiring half, GR-8, GR-13).

Deterministic: ``operator.run_serial_hops``'s production path with the
provider replaced by a recording fake (``operator._execution_adapter``),
trusted evidence by a recording runner and ``operator._GitReadScope`` by a
recording stand-in. Shown by observation: under ``bubblewrap`` exactly the
declared phase's invocation is wrapped -- outermost, around the work-area
scope -- with its own channel, its provider holds the endpoint and its
prompt the four context lines; an undeclared phase, every ``direct``
invocation, an undeclared Run and a pending-Hop completion get no scope, no
endpoint and no line. The real sidecar's lifecycle is
``tests/integration/test_git_read_dispatch.py``.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

from workflow_coordinator import execution_launcher, operator
from workflow_coordinator.adapter import AgentExecutionOutcome, AgentExecutionRequest
from workflow_coordinator.execution_launcher import BoundaryGrant
from workflow_coordinator.git_read import TOOLS
from workflow_coordinator.git_read_server import GitReadEndpoint
from workflow_coordinator.model import (
    ExecutionBinding, GitReadDeclaration, RepositoryPolicy, RunExecutionConfiguration, RunStatus, WorkflowRole,
    WorkItem, new_run,
)
from workflow_coordinator.operator import run_serial_hops
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.slice4 import checkout_state_root, register_checkout
from tests.support import phase, prepared_evidence, profile, route, simulated_observation

pytestmark = pytest.mark.ftr("FTR-WFC-GIT-READ-MCP-SIDECAR")

PERSONAS = {WorkflowRole.WORKER: "fixture worker", WorkflowRole.INDEPENDENT_REVIEWER: "fixture reviewer"}


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


@dataclass(frozen=True)
class _Provider:
    """A recording stand-in for a provider adapter, frozen with the
    ``boundary`` and ``git_read`` fields of the real ones, so the frame hands
    it the area and the endpoint exactly as it does them."""

    boundary: BoundaryGrant
    repository: Path
    log: list = field(compare=False)
    git_read: GitReadEndpoint | None = None

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        invocation = request.invocation
        self.log.append({"hop_id": invocation.hop_id, "invocation_id": invocation.invocation_id,
                         "git_read": self.git_read, "prompt": request.prompt})
        if invocation.hop_id == "H001":
            self.repository.joinpath("PROOF.md").write_text(f"after {invocation.invocation_id}\n")
            result = {"schema_version": 1, "status": "completed", "requested_route": "verify",
                      "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                      "claimed_commits": [],
                      "commit_intent": {"paths": ["PROOF.md"], "subject": "docs(workflow): WI-GR H001 fixture"},
                      "evidence_refs": [], "summary": "prepared"}
        else:
            result = {"schema_version": 1, "outcome": "completed", "requested_route": "done",
                      "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                      "claimed_commits": [], "commit_intent": None, "evidence_refs": [], "summary": "verified"}
        envelope = {"schema_version": 1, "run_id": invocation.run_id, "hop_id": invocation.hop_id,
                    "invocation_id": invocation.invocation_id, "result": result}
        return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")


class _Runner:
    def observe(self, command):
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
    root = tmp_path / "coordinator-tmp"
    root.mkdir()
    credential = tmp_path / "credential" / "auth.json"
    credential.parent.mkdir()
    credential.write_text("{}\n")
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(root))
    for name in ("WFC_WORK_AREA_MAX_BYTES", "WFC_WORK_AREA_MAX_FILES", "WFC_CLAUDE_EXTRA_ENV_NAMES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WFC_BOUNDARY_AUTHENTICATION_PATH", str(credential))
    # The host-dependent boundary checks are other tests' subject: here the
    # grant is derived as usual and the view is never started.
    monkeypatch.setattr(operator, "_preflight_boundary", lambda *args, **kwargs: None)
    monkeypatch.setattr(execution_launcher, "validate_grant", lambda grant: None)
    log: list[dict] = []
    built: list[BoundaryGrant] = []
    scopes: list[SimpleNamespace] = []

    def build(binding, *, result_directory, executable, boundary):
        built.append(boundary)
        return _Provider(boundary, repository, log)

    class RecordingScope:
        """Stands in for `operator._GitReadScope`: records how the frame
        built it and passes the call through."""

        def __init__(self, adapter, **kwargs):
            self.adapter = adapter
            self.entry = SimpleNamespace(adapter=adapter, kwargs=kwargs, executed=[])
            scopes.append(self.entry)

        def execute(self, request):
            self.entry.executed.append(request.invocation.invocation_id)
            return self.adapter.execute(request)

    monkeypatch.setattr(operator, "_execution_adapter", build)
    monkeypatch.setattr(operator, "_GitReadScope", RecordingScope)
    return SimpleNamespace(tmp_path=tmp_path, repository=repository, log=log, built=built, scopes=scopes)


def _run(env, *, boundary: str, declaration: GitReadDeclaration | None):
    repository = env.repository
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "prepare": replace(phase({"verify": route("goto", "verify")}), authorized_scope=("PROOF.md",),
                           evidence=("tests",)),
        "verify": replace(phase({"done": route("complete")}, role="independent_reviewer"),
                          authorized_scope=("PROOF.md",), evidence=("tests",)),
    })
    item = WorkItem(2, "WI-GR", "fixture", "profile.yml", "repo", ("PROOF.md",), "prepare", 2, PERSONAS)
    policy = RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("PROOF.md",), 2,
                              ("edit", "commit"), {})
    run = new_run(item, workflow, policy, run_id="RUN-GR", baseline_head=baseline, boundary=boundary)
    state = env.tmp_path / "state"
    association = register_checkout(state, repository)
    components = {name: PromptComponent(name, name, baseline, name)
                  for name in ("worker", "independent_reviewer", "testing")}
    binding = ExecutionBinding("claude_cli", "fixture-model", "high")
    configuration = RunExecutionConfiguration(
        schema_version=2, bindings=MappingProxyType({}),
        phase_bindings=MappingProxyType({"prepare": binding, "verify": binding}),
        boundary=boundary, git_read=declaration,
    )
    final, _ = run_serial_hops(
        run, workflow, repository, components, state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), task_payload="task", governing={},
        timeout_seconds=5, personas=PERSONAS, executable="fake-provider-not-resolved",
        execution_configuration=configuration, evidence_runner=_Runner(),
        evidence_commands=prepared_evidence(repository),
    )
    return SimpleNamespace(final=final, run_root=checkout_state_root(state, association), baseline=baseline,
                           association=association, state=state)


CONTEXT_LINES = ("git_read=active", "git_read_server=wfc_git", "git_read_tools=" + ",".join(TOOLS))


def test_under_bubblewrap_exactly_the_declared_phases_invocation_is_wrapped_outermost(setup):
    outcome = _run(setup, boundary="bubblewrap", declaration=GitReadDeclaration(("prepare",)))
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = setup.log
    [scope] = setup.scopes
    channel = outcome.run_root / "provider-channel" / worker["invocation_id"]
    assert scope.executed == [worker["invocation_id"]]
    assert scope.kwargs["phase"] == "prepare" and scope.kwargs["adapter_kind"] == "claude_cli"
    assert scope.kwargs["channel"] == channel and scope.kwargs["run_root"] == outcome.run_root
    assert scope.kwargs["association"] == outcome.association
    assert scope.kwargs["run"].run_id == "RUN-GR" and scope.kwargs["run"].current_head == outcome.baseline
    # Outermost: the work-area scope, and inside it the provider, are wrapped.
    assert isinstance(scope.adapter, operator._WorkAreaScope)
    assert scope.adapter.adapter.git_read == GitReadEndpoint(str(channel))
    # The provider of the declared phase holds the endpoint; the other none.
    assert worker["git_read"] == GitReadEndpoint(str(channel))
    assert reviewer["git_read"] is None
    for line in (*CONTEXT_LINES, f"run_baseline={outcome.baseline}"):
        assert line in worker["prompt"].splitlines()
    assert "git_read" not in reviewer["prompt"] and "run_baseline=" not in reviewer["prompt"]


@pytest.mark.parametrize(("boundary", "declaration"), [
    ("direct", GitReadDeclaration()),
    ("direct", GitReadDeclaration(("prepare",))),
    ("bubblewrap", None),
    ("direct", None),
])
def test_no_active_phase_means_no_scope_no_endpoint_and_no_context_line(setup, boundary, declaration):
    outcome = _run(setup, boundary=boundary, declaration=declaration)
    assert outcome.final.status is RunStatus.COMPLETED
    assert setup.scopes == []
    assert [entry["git_read"] for entry in setup.log] == [None, None]
    assert not any("git_read" in entry["prompt"] or "run_baseline=" in entry["prompt"] for entry in setup.log)
    assert not (outcome.run_root / operator.GIT_READ_LOG).exists()


def test_a_pending_hop_completion_starts_no_sidecar(setup, monkeypatch: pytest.MonkeyPatch):
    """The completion invokes no provider: no scope is built or executed,
    even with the capability active for the phase."""
    def completion(run, profile, repository, **kwargs):
        return SimpleNamespace(run=replace(run, status=RunStatus.COMPLETED))

    monkeypatch.setattr(operator, "hop_completion_admitted", lambda run, profile: True)
    monkeypatch.setattr(operator, "complete_accepted_hop", completion)
    state_root = setup.tmp_path / "state"
    association = register_checkout(state_root, setup.repository)
    (checkout_state_root(state_root, association) / "dispatch.json").write_text("{}")
    outcome = _run(setup, boundary="bubblewrap", declaration=GitReadDeclaration())
    assert outcome.final.status is RunStatus.COMPLETED
    assert setup.scopes == [] and setup.built == [] and setup.log == []
    assert not (outcome.run_root / operator.GIT_READ_LOG).exists()
