"""Declared external MCP services in the Coordinator's dispatch frame (GM-S4b
of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION).

Deterministic: ``operator.run_serial_hops``'s production path with the
provider replaced by a recording fake (``operator._execution_adapter``),
trusted evidence by a recording runner and ``operator._McpBridgeScope`` by a
recording stand-in, as ``test_git_read_dispatch_frame.py`` does for the Git
read sidecar. Shown by observation: under ``bubblewrap`` exactly the
authorized phase's invocation is wrapped -- outermost, around the Git read and
work-area scopes -- with its own channel; the probe runs before the prompt
exists and decides the registration; the provider of that phase holds one
endpoint per *delivered* service and its prompt the factual lines; an
unauthorized phase, every ``direct`` invocation, an undeclared Run and a
pending-Hop completion get no scope, no endpoint and no line. The scope's own
behaviour is ``test_mcp_service_dispatch.py``; the real process is
``tests/integration/test_mcp_bridge_process.py``.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

from workflow_coordinator import execution_launcher, mcp_bridge, operator
from workflow_coordinator.adapter import AgentExecutionOutcome, AgentExecutionRequest
from workflow_coordinator.execution_launcher import BoundaryGrant
from workflow_coordinator.mcp_bridge import BridgeEndpoint, ServiceDeclaration
from workflow_coordinator.model import (
    ExecutionBinding,
    McpServiceDeclaration,
    RepositoryPolicy,
    RunExecutionConfiguration,
    RunStatus,
    WorkflowRole,
    WorkItem,
    new_run,
)
from workflow_coordinator.operator import McpServiceDispatch, run_serial_hops
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.slice4 import checkout_state_root, register_checkout
from tests.support import phase, prepared_evidence, profile, route, simulated_observation

pytestmark = pytest.mark.ftr("FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION")

PERSONAS = {WorkflowRole.WORKER: "fixture worker",
            WorkflowRole.INDEPENDENT_REVIEWER: "fixture reviewer"}

SERVICE = "reference"
TOOLS = ("fixed_text", "echo")
CREDENTIAL = "WFC_MCP_REFERENCE"


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


def _declaration(name: str = SERVICE, phases=None) -> McpServiceDeclaration:
    return McpServiceDeclaration(
        name=name, address="http://service.homelab.invalid:8080/mcp", transport="http",
        tools=TOOLS, credential=CREDENTIAL, phases=phases)


@dataclass(frozen=True)
class _Provider:
    """A recording stand-in for a provider adapter, frozen with the
    ``boundary`` and ``mcp_services`` fields of the real ones, so the frame
    hands it the delivered endpoints exactly as it does them."""

    boundary: BoundaryGrant
    repository: Path
    log: list = field(compare=False)
    mcp_services: tuple = ()

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        invocation = request.invocation
        self.log.append({"hop_id": invocation.hop_id, "invocation_id": invocation.invocation_id,
                         "mcp_services": self.mcp_services, "prompt": request.prompt})
        if invocation.hop_id == "H001":
            self.repository.joinpath("PROOF.md").write_text(f"after {invocation.invocation_id}\n")
            result = {"schema_version": 1, "status": "completed", "requested_route": "verify",
                      "scope_changed": False, "requires_human": False, "escalation": None,
                      "findings": [], "claimed_commits": [],
                      "commit_intent": {"paths": ["PROOF.md"],
                                        "subject": "docs(workflow): WI-GMS4B H001 fixture"},
                      "evidence_refs": [], "summary": "prepared"}
        else:
            # The verify phase is a reviewing one (GM-Q-2's "later reviewing
            # Hop"), so its contract is the review verdict.
            result = {"schema_version": 1, "verdict": "accept", "requested_route": "done",
                      "scope_changed": False, "requires_human": False, "escalation": None,
                      "findings": [], "claimed_commits": [], "commit_intent": None,
                      "evidence_refs": [], "summary": "verified"}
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
    monkeypatch.setattr(operator, "_preflight_boundary", lambda *args, **kwargs: None)
    monkeypatch.setattr(execution_launcher, "validate_grant", lambda grant: None)
    log: list[dict] = []
    scopes: list[SimpleNamespace] = []

    def build(binding, *, result_directory, executable, boundary):
        return _Provider(boundary, repository, log)

    class RecordingScope:
        """Stands in for `operator._McpBridgeScope`: records how the frame
        built it, what it probed and in which order, and passes the call
        through. It delivers every declared service, which is the case the
        registration and the context lines are observed in; the matrix's other
        rows are ``test_mcp_service_dispatch.py``'s."""

        def __init__(self, adapter, **kwargs):
            self.adapter = adapter
            self.entry = SimpleNamespace(kwargs=kwargs, probed=[], wrapped=[], executed=[],
                                         abandoned=0)
            scopes.append(self.entry)

        def probe(self, *, invocation_id: str, hop_id: str) -> McpServiceDispatch:
            self.entry.probed.append((invocation_id, hop_id))
            self.dispatch = McpServiceDispatch(tuple(self.entry.kwargs["services"]), ())
            return self.dispatch

        def around(self, adapter):
            self.adapter = adapter
            self.entry.wrapped.append(type(adapter).__name__)
            return self

        def execute(self, request):
            self.entry.executed.append(request.invocation.invocation_id)
            return self.adapter.execute(request)

        def abandon(self):
            # The frame closes the window between the probe and the provider
            # call on every path; the real scope stops a process the provider
            # was never given, and does nothing once it was.
            self.entry.abandoned += 1

    monkeypatch.setattr(operator, "_execution_adapter", build)
    monkeypatch.setattr(operator, "_McpBridgeScope", RecordingScope)
    return SimpleNamespace(tmp_path=tmp_path, repository=repository, log=log, scopes=scopes)


def _run(env, *, boundary: str, services=(), required=()):
    repository = env.repository
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "prepare": replace(phase({"verify": route("goto", "verify")}),
                           authorized_scope=("PROOF.md",), evidence=("tests",),
                           required_service_availability=tuple(required)),
        "verify": replace(phase({"done": route("complete")}, role="independent_reviewer",
                                review="gate"),
                          authorized_scope=("PROOF.md",), evidence=("tests",)),
    })
    item = WorkItem(2, "WI-GMS4B", "fixture", "profile.yml", "repo", ("PROOF.md",), "prepare", 2,
                    PERSONAS)
    policy = RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("PROOF.md",), 2,
                              ("edit", "commit"), {})
    run = new_run(item, workflow, policy, run_id="RUN-GMS4B", baseline_head=baseline, boundary=boundary)
    state = env.tmp_path / "state"
    association = register_checkout(state, repository)
    components = {name: PromptComponent(name, name, baseline, name)
                  for name in ("worker", "independent_reviewer", "testing")}
    binding = ExecutionBinding("claude_cli", "fixture-model", "high")
    configuration = RunExecutionConfiguration(
        schema_version=2, bindings=MappingProxyType({}),
        phase_bindings=MappingProxyType({"prepare": binding, "verify": binding}),
        boundary=boundary, mcp_services=tuple(services),
    )
    final, _ = run_serial_hops(
        run, workflow, repository, components, state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), task_payload="task", governing={},
        timeout_seconds=5, personas=PERSONAS, executable="fake-provider-not-resolved",
        execution_configuration=configuration, evidence_runner=_Runner(),
        evidence_commands=prepared_evidence(repository),
    )
    return SimpleNamespace(final=final, run_root=checkout_state_root(state, association),
                           baseline=baseline, association=association, state=state)


CONTEXT_LINE = f"mcp_service={SERVICE}|state=available|tools=" + ",".join(TOOLS)


def test_under_bubblewrap_the_authorized_phase_is_probed_wrapped_and_registered(setup):
    outcome = _run(setup, boundary="bubblewrap", services=(_declaration(phases=("prepare",)),),
                   required=(SERVICE,))
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = setup.log
    [scope] = setup.scopes
    channel = outcome.run_root / "provider-channel" / worker["invocation_id"]
    assert scope.probed == [(worker["invocation_id"], "H001")]
    assert scope.executed == [worker["invocation_id"]]
    # The probe-to-provider window is closed once, after the dispatch.
    assert scope.abandoned == 1
    assert scope.kwargs["phase"] == "prepare" and scope.kwargs["adapter_kind"] == "claude_cli"
    assert scope.kwargs["channel"] == channel and scope.kwargs["run_root"] == outcome.run_root
    assert scope.kwargs["association"] == outcome.association
    assert scope.kwargs["services"] == (_declaration(phases=("prepare",)),)
    assert scope.kwargs["required"] == (SERVICE,)
    # Outermost: it wraps the work-area scope, and through it the provider.
    assert scope.wrapped == ["_WorkAreaScope"]
    # The provider of the authorized phase holds one endpoint per delivered
    # service; the other phase's provider holds none.
    assert worker["mcp_services"] == (BridgeEndpoint.of(str(channel), ServiceDeclaration(
        name=SERVICE, address="http://service.homelab.invalid:8080/mcp", tools=TOOLS)),)
    assert reviewer["mcp_services"] == ()
    assert CONTEXT_LINE in worker["prompt"].splitlines()
    assert "mcp_service" not in reviewer["prompt"]


def test_the_requirement_never_reaches_the_prompt(setup):
    """GM-R15: the Commission's required availability is recorded for the
    operator -- the plan display and the call log's ``start`` line -- and is
    never shown to the agent. Nothing of the key or of the word is in any
    prompt line that mentions the service.

    The service is looked for as a *name* -- the contract's own prose says
    "evidence references", and the operator's service names are not read out
    of English words."""
    named = re.compile(rf"\b{re.escape(SERVICE)}\b")
    outcome = _run(setup, boundary="bubblewrap", services=(_declaration(),), required=(SERVICE,))
    assert outcome.final.status is RunStatus.COMPLETED
    for entry in setup.log:
        service_lines = [line for line in entry["prompt"].splitlines() if named.search(line)]
        assert service_lines == ([CONTEXT_LINE] if entry["mcp_services"] else [])
        assert "required_service_availability" not in entry["prompt"]
        assert CREDENTIAL not in entry["prompt"]


@pytest.mark.parametrize(("boundary", "services"), [
    ("direct", (_declaration(),)),
    ("direct", (_declaration(phases=("prepare",)),)),
    ("bubblewrap", ()),
    ("direct", ()),
])
def test_no_authorized_service_means_no_scope_no_endpoint_and_no_line(setup, boundary, services):
    outcome = _run(setup, boundary=boundary, services=services)
    assert outcome.final.status is RunStatus.COMPLETED
    assert setup.scopes == []
    assert [entry["mcp_services"] for entry in setup.log] == [(), ()]
    assert not any("mcp_service" in entry["prompt"] for entry in setup.log)
    assert not (outcome.run_root / operator.MCP_BRIDGE_LOG).exists()


def test_an_unauthorized_phase_of_a_declared_run_is_untouched(setup):
    outcome = _run(setup, boundary="bubblewrap", services=(_declaration(phases=("verify",)),))
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = setup.log
    assert len(setup.scopes) == 1
    assert setup.scopes[0].kwargs["phase"] == "verify"
    assert worker["mcp_services"] == ()
    assert "mcp_service" not in worker["prompt"]
    assert reviewer["mcp_services"] != ()


def test_a_pending_hop_completion_probes_nothing(setup, monkeypatch: pytest.MonkeyPatch):
    """The completion invokes no provider: no scope is built, probed or
    executed, even with a declared and authorized service."""
    def completion(run, profile, repository, **kwargs):
        return SimpleNamespace(run=replace(run, status=RunStatus.COMPLETED))

    monkeypatch.setattr(operator, "hop_completion_admitted", lambda run, profile: True)
    monkeypatch.setattr(operator, "complete_accepted_hop", completion)
    state_root = setup.tmp_path / "state"
    association = register_checkout(state_root, setup.repository)
    (checkout_state_root(state_root, association) / "dispatch.json").write_text("{}")
    outcome = _run(setup, boundary="bubblewrap", services=(_declaration(),))
    assert outcome.final.status is RunStatus.COMPLETED
    assert setup.scopes == [] and setup.log == []
    assert not (outcome.run_root / operator.MCP_BRIDGE_LOG).exists()


def test_a_reviewing_hop_receives_the_facts_of_the_earlier_hop(setup):
    """GM-Q-2, decided as yes: the counts and the diagnostics of an earlier
    Hop's bridged service reach a later reviewing Hop as facts, read from the
    Coordinator's own call log."""
    run_root = checkout_state_root(setup.tmp_path / "state",
                                   register_checkout(setup.tmp_path / "state", setup.repository))
    run_root.mkdir(parents=True, exist_ok=True)
    records = [
        {"kind": "start", "run": "RUN-GMS4B", "hop": "H001", "invocation": "INV-earlier",
         "services": [{"service": SERVICE, "requirement": "required"}]},
        {"kind": "service_stop", "run": "RUN-GMS4B", "hop": "H001", "invocation": "INV-earlier",
         "service": SERVICE, "calls": 2, "calls_by_class": {"ok": 1, "service_timeout": 1},
         "loss": "observed", "later_success_after_loss": False,
         "availability_failure_unrecovered": True,
         "loss_basis": {"sequence": 2, "code": "service_timeout", "session_dropped": False}},
    ]
    (run_root / operator.MCP_BRIDGE_LOG).write_text(
        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    outcome = _run(setup, boundary="bubblewrap", services=(_declaration(phases=("verify",)),))
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = setup.log
    projected = [line for line in reviewer["prompt"].splitlines() if line.startswith("prior_mcp_service=")]
    assert projected == [
        f"prior_mcp_service={SERVICE}|hop=H001|calls=2|ok=1,service_timeout=1|loss=observed"
        "|diagnostics=service_calls_failed,service_lost"]
    # The worker's own Hop is not a reviewing one and receives nothing.
    assert "prior_mcp_service" not in worker["prompt"]


def test_a_refused_probe_charges_no_hop_and_leaves_the_run_unchanged(setup, monkeypatch):
    """KS-Q-7, answered from the recovery code: a not-started refusal of the
    availability matrix is no recovery class at all. It happens before the
    dispatch marker is written and before a Hop is charged, so there is
    nothing to reconcile and the same continuation command dispatches again."""
    class RefusingScope:
        def __init__(self, adapter, **kwargs):
            self.adapter = adapter

        def probe(self, *, invocation_id: str, hop_id: str):
            raise operator.McpBridgeSetupError(
                "mcp_bridge: the dispatch is not started: service_unavailable: ...")

    monkeypatch.setattr(operator, "_McpBridgeScope", RefusingScope)
    with pytest.raises(operator.McpBridgeSetupError, match="not started"):
        _run(setup, boundary="bubblewrap", services=(_declaration(),), required=(SERVICE,))
    state = setup.tmp_path / "state"
    run_root = checkout_state_root(state, register_checkout(state, setup.repository))
    # No provider ran, no dispatch was marked and no call log was created.
    assert setup.log == []
    assert not (run_root / "dispatch.json").exists()
    assert not (run_root / operator.MCP_BRIDGE_LOG).exists()


def test_the_channel_name_of_each_services_relay_is_its_own(setup):
    """One socket and one relay per service, so two services never collide in
    one channel."""
    assert mcp_bridge.socket_name("first") != mcp_bridge.socket_name("second")
    assert mcp_bridge.relay_name("first") != mcp_bridge.relay_name("second")
