"""The retrieval capability in the Coordinator's dispatch frame (slice CX4b
of FTR-WFC-CONTEXT-SCULPTING; G-4's wiring half, TX-23 and TX-24).

Deterministic: ``operator.run_serial_hops``'s production path with the
provider replaced by a recording fake, trusted evidence by a recording runner
and both sidecar scopes by recording stand-ins, as
``test_git_read_dispatch_frame.py`` does for Git read. Shown by observation:
under ``bubblewrap`` exactly the invocation of the phase with a retrievable
path is wrapped by ``_RetrievalScope`` -- directly around the work-area scope,
and directly inside ``_GitReadScope`` when that is active too -- with its own
channel and the dispatch's effective view; its provider holds the
``RetrievalEndpoint`` and its prompt the three factual lines; a hidden-only
view, a phase without a declaration and a Run without the key get no scope,
no endpoint and no line. The real sidecar is
``tests/integration/test_retrieval_dispatch.py``.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

from tests.support import phase, prepared_evidence, profile, route
from tests.unit.test_git_read_dispatch_frame import PERSONAS, _git, _Runner
from workflow_coordinator import execution_launcher, operator
from workflow_coordinator.adapter import AgentExecutionOutcome, AgentExecutionRequest
from workflow_coordinator.execution_launcher import BoundaryGrant
from workflow_coordinator.git_read import TOOLS as GIT_TOOLS
from workflow_coordinator.git_read_server import GitReadEndpoint
from workflow_coordinator.model import (
    ExecutionBinding, GitReadDeclaration, RepositoryPolicy, RetrievableRoot, RunExecutionConfiguration, RunStatus,
    ViewDeclaration, ViewState, WorkItem, new_run,
)
from workflow_coordinator.operator import run_serial_hops
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.retrieval import TOOLS
from workflow_coordinator.retrieval_server import RetrievalEndpoint
from workflow_coordinator.slice4 import checkout_state_root, register_checkout

pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

REASON = "inactive provenance, retrieved when a question needs it"
COLD = (ViewDeclaration("docs/cold", ViewState.RETRIEVABLE, REASON),)
RETRIEVAL_LINES = ("retrieval=active", "retrieval_server=wfc_retrieval", "retrieval_tools=" + ",".join(TOOLS))
GIT_LINES = ("git_read=active", "git_read_server=wfc_git", "git_read_tools=" + ",".join(GIT_TOOLS))


@dataclass(frozen=True)
class _Provider:
    """A recording stand-in for a provider adapter, frozen with the
    ``boundary``, ``git_read`` and ``retrieval`` fields of the real ones."""

    boundary: BoundaryGrant
    repository: Path
    log: list = field(compare=False)
    git_read: GitReadEndpoint | None = None
    retrieval: RetrievalEndpoint | None = None

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        invocation = request.invocation
        self.log.append({"hop_id": invocation.hop_id, "invocation_id": invocation.invocation_id,
                         "git_read": self.git_read, "retrieval": self.retrieval, "prompt": request.prompt})
        if invocation.hop_id == "H001":
            self.repository.joinpath("PROOF.md").write_text(f"after {invocation.invocation_id}\n")
            result = {"schema_version": 1, "status": "completed", "requested_route": "verify",
                      "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                      "claimed_commits": [],
                      "commit_intent": {"paths": ["PROOF.md"], "subject": "docs(workflow): WI-RT H001 fixture"},
                      "evidence_refs": [], "summary": "prepared"}
        else:
            result = {"schema_version": 1, "outcome": "completed", "requested_route": "done",
                      "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                      "claimed_commits": [], "commit_intent": None, "evidence_refs": [], "summary": "verified"}
        envelope = {"schema_version": 1, "run_id": invocation.run_id, "hop_id": invocation.hop_id,
                    "invocation_id": invocation.invocation_id, "result": result}
        return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")


@pytest.fixture
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repository = tmp_path / "repo"
    subprocess.run(("git", "init", str(repository)), check=True, capture_output=True)
    _git(repository, "config", "user.email", "fixture@example.invalid")
    _git(repository, "config", "user.name", "Fixture")
    (repository / "PROOF.md").write_text("before\n")
    (repository / "docs" / "cold").mkdir(parents=True)
    (repository / "docs" / "cold" / "old.md").write_text("= Old\n")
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
    # The host-dependent boundary checks are other tests' subject.
    monkeypatch.setattr(operator, "_preflight_boundary", lambda *args, **kwargs: None)
    monkeypatch.setattr(execution_launcher, "validate_grant", lambda grant: None)
    log: list[dict] = []
    built: list[BoundaryGrant] = []
    scopes: list[SimpleNamespace] = []

    def build(binding, *, result_directory, executable, boundary):
        built.append(boundary)
        return _Provider(boundary, repository, log)

    def recording(kind: str):
        class RecordingScope:
            """Stands in for one sidecar scope: records how the frame built
            it and passes the call through."""

            def __init__(self, adapter, **kwargs):
                self.adapter = adapter
                self.entry = SimpleNamespace(kind=kind, adapter=adapter, kwargs=kwargs, executed=[])
                scopes.append(self.entry)

            def execute(self, request):
                self.entry.executed.append(request.invocation.invocation_id)
                return self.adapter.execute(request)

        return RecordingScope

    monkeypatch.setattr(operator, "_execution_adapter", build)
    monkeypatch.setattr(operator, "_GitReadScope", recording("git_read"))
    monkeypatch.setattr(operator, "_RetrievalScope", recording("retrieval"))
    return SimpleNamespace(tmp_path=tmp_path, repository=repository, log=log, built=built, scopes=scopes)


def _run(env, *, boundary: str = "bubblewrap", prepare_view=COLD, verify_view=(), git_read=None):
    repository = env.repository
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "prepare": replace(phase({"verify": route("goto", "verify")}), authorized_scope=("PROOF.md",),
                           evidence=("tests",), context_view=tuple(prepare_view)),
        "verify": replace(phase({"done": route("complete")}, role="independent_reviewer"),
                          authorized_scope=("PROOF.md",), evidence=("tests",), context_view=tuple(verify_view)),
    })
    item = WorkItem(2, "WI-RT", "fixture", "profile.yml", "repo", ("PROOF.md",), "prepare", 2, PERSONAS)
    policy = RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("PROOF.md",), 2,
                              ("edit", "commit"), {})
    run = new_run(item, workflow, policy, run_id="RUN-RT", baseline_head=baseline, boundary=boundary)
    state = env.tmp_path / "state"
    association = register_checkout(state, repository)
    components = {name: PromptComponent(name, name, baseline, name)
                  for name in ("worker", "independent_reviewer", "testing")}
    binding = ExecutionBinding("claude_cli", "fixture-model", "high")
    configuration = RunExecutionConfiguration(
        schema_version=2, bindings=MappingProxyType({}),
        phase_bindings=MappingProxyType({"prepare": binding, "verify": binding}),
        boundary=boundary, git_read=git_read,
    )
    final, _ = run_serial_hops(
        run, workflow, repository, components, state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), task_payload="task", governing={},
        timeout_seconds=5, personas=PERSONAS, executable="fake-provider-not-resolved",
        execution_configuration=configuration, evidence_runner=_Runner(),
        evidence_commands=prepared_evidence(repository),
    )
    return SimpleNamespace(final=final, run_root=checkout_state_root(state, association), baseline=baseline,
                           association=association)


def _context_lines(prompt: str) -> list[str]:
    return [line for line in prompt.splitlines() if line.startswith(("git_read", "retrieval", "run_baseline="))]


def test_the_phase_with_a_retrievable_path_is_wrapped_directly_around_the_work_area_scope(setup):
    outcome = _run(setup)
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = setup.log
    [scope] = setup.scopes
    channel = outcome.run_root / "provider-channel" / worker["invocation_id"]
    assert scope.kind == "retrieval" and scope.executed == [worker["invocation_id"]]
    assert scope.kwargs["phase"] == "prepare" and scope.kwargs["adapter_kind"] == "claude_cli"
    assert scope.kwargs["channel"] == channel and scope.kwargs["run_root"] == outcome.run_root
    assert scope.kwargs["association"] == outcome.association
    assert scope.kwargs["run"].run_id == "RUN-RT" and scope.kwargs["run"].current_head == outcome.baseline
    # The dispatch's own effective view: the same value the grant and the
    # record were built from.
    view = scope.kwargs["view"]
    assert view.phase == "prepare" and view.retrievable == (RetrievableRoot("docs/cold"),)
    assert setup.built[0].non_visible_repository_paths == view.non_visible == ("docs/cold",)
    assert isinstance(scope.adapter, operator._WorkAreaScope)
    assert scope.adapter.adapter.retrieval == RetrievalEndpoint(str(channel))
    assert worker["retrieval"] == RetrievalEndpoint(str(channel)) and worker["git_read"] is None
    assert reviewer["retrieval"] is None and reviewer["git_read"] is None
    # Three factual lines, nothing about paths, reasons or reading.
    assert _context_lines(worker["prompt"]) == list(RETRIEVAL_LINES)
    assert "docs/cold" not in worker["prompt"] and REASON not in worker["prompt"]
    assert _context_lines(reviewer["prompt"]) == []
    records = json.loads((outcome.run_root / operator.CONTEXT_VIEW_RECORD).read_text())["records"]
    assert records[0]["retrievable"] == [{"path": "docs/cold", "excluded_in_view": [], "excluded_hidden": []}]
    assert "retrievable" not in records[1]


def test_with_both_capabilities_the_git_read_scope_stays_outermost(setup):
    outcome = _run(setup, git_read=GitReadDeclaration(("prepare",)))
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = setup.log
    channel = outcome.run_root / "provider-channel" / worker["invocation_id"]
    # Built inside out: the retrieval scope first, then the Git read scope
    # directly around it; each executed once, for the worker's invocation.
    assert [scope.kind for scope in setup.scopes] == ["retrieval", "git_read"]
    retrieval_entry, git_entry = setup.scopes
    assert git_entry.adapter.entry is retrieval_entry
    assert isinstance(retrieval_entry.adapter, operator._WorkAreaScope)
    assert git_entry.executed == retrieval_entry.executed == [worker["invocation_id"]]
    assert worker["git_read"] == GitReadEndpoint(str(channel))
    assert worker["retrieval"] == RetrievalEndpoint(str(channel))
    assert _context_lines(worker["prompt"]) == [*GIT_LINES, f"run_baseline={outcome.baseline}", *RETRIEVAL_LINES]
    assert _context_lines(reviewer["prompt"]) == []


@pytest.mark.parametrize(("prepare_view", "boundary"), [
    ((ViewDeclaration("docs/cold", ViewState.HIDDEN),), "bubblewrap"),
    ((), "bubblewrap"),
    ((), "direct"),
])
def test_without_a_retrievable_root_there_is_no_scope_no_endpoint_and_no_line(setup, prepare_view, boundary):
    outcome = _run(setup, prepare_view=prepare_view, boundary=boundary)
    assert outcome.final.status is RunStatus.COMPLETED
    assert setup.scopes == []
    assert [(entry["retrieval"], entry["git_read"]) for entry in setup.log] == [(None, None), (None, None)]
    assert not any(_context_lines(entry["prompt"]) for entry in setup.log)
    assert not (outcome.run_root / operator.RETRIEVAL_LOG).exists()


def test_a_retrievable_path_of_another_phase_starts_nothing_for_this_one(setup):
    outcome = _run(setup, prepare_view=(), verify_view=COLD)
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = setup.log
    [scope] = setup.scopes
    assert scope.executed == [reviewer["invocation_id"]] and scope.kwargs["phase"] == "verify"
    assert worker["retrieval"] is None and reviewer["retrieval"] is not None
    assert _context_lines(worker["prompt"]) == [] and _context_lines(reviewer["prompt"]) == list(RETRIEVAL_LINES)
