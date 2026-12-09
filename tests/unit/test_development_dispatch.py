"""Consumer-declared development resources in the Coordinator's dispatch
frame (S6 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION; I-1, I-6, I-8, I-9,
AC-7, AC-8, AC-10).

Layer 1, deterministic: ``operator.run_serial_hops``'s production path with
the provider replaced by a recording fake and trusted evidence by a
recording runner, as in ``tests/unit/test_work_area_lifecycle.py``. Proven by
observation: each executing phase the declaration selects receives the
resolved plan and a fresh work area, a phase ``phases`` excludes receives
neither plan nor record; the invocation record holds names, classes, paths,
identity facts and check outcomes but no value; a store-selection mismatch
or an I-2 overlap refuses before anything is created or dispatched; the
evidence environment is byte-identical with and without a declaration and
never names a work area or an ``agent_only`` variable; the declared budget
reaches the work-area record.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

from workflow_coordinator import operator
from workflow_coordinator.adapter import AgentExecutionOutcome, AgentExecutionRequest
from workflow_coordinator.evidence import prepare_evidence_commands
from workflow_coordinator.execution_launcher import BoundaryGrant
from workflow_coordinator.model import (
    EvidenceCommand, ExecutionBinding, RepositoryPolicy, RunExecutionConfiguration, RunStatus, WorkflowRole,
    WorkItem, new_run,
)
from workflow_coordinator.operator import OperatorPreflightError, run_serial_hops
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.resource_plan import (
    DevelopmentEnvironmentError, DevelopmentPlan, development_environment_from_data,
)
from workflow_coordinator.slice4 import checkout_state_root, register_checkout
from tests.support import phase, profile, route, simulated_observation

PERSONAS = {WorkflowRole.WORKER: "fixture worker", WorkflowRole.INDEPENDENT_REVIEWER: "fixture reviewer"}

DECLARATION = {
    "resources": {"toolchain": {"class": "toolchain", "path_from": "FIXTURE_TOOLCHAIN"},
                  "store": {"class": "dependency_store", "path_from": "FIXTURE_STORE"}},
    "work_area": {"budget_mib": 64, "budget_files": 500},
    "path_prepend": ["{resource:toolchain}/bin"],
    "shared": {"FIXTURE_STORE": "{resource:store}", "FIXTURE_OFFLINE": "true"},
    "agent_only": {"FIXTURE_BUILD_DIR": "{work}/build"},
}


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


@dataclass(frozen=True)
class _Provider:
    """A recording stand-in with the real adapters' ``boundary`` and
    ``development`` fields."""

    boundary: BoundaryGrant
    repository: Path
    log: list = field(compare=False)
    development: DevelopmentPlan | None = None

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        invocation = request.invocation
        area = self.boundary.external_scratch
        self.log.append({"hop_id": invocation.hop_id, "development": self.development, "area": area,
                         "area_empty": area is not None and os.listdir(area) == [],
                         "readable": self.boundary.readable_resource_paths})
        if area is not None:
            (area / "build").mkdir()
            (area / "build" / "artifact").write_bytes(b"y" * 100)
        if invocation.hop_id == "H001":
            self.repository.joinpath("PROOF.md").write_text(f"after {invocation.invocation_id}\n")
            result = {"schema_version": 1, "status": "completed", "requested_route": "verify",
                      "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                      "claimed_commits": [],
                      "commit_intent": {"paths": ["PROOF.md"], "subject": "docs(workflow): WI-DEV H001 fixture"},
                      "evidence_refs": [], "summary": "prepared"}
        else:
            result = {"schema_version": 1, "outcome": "completed", "requested_route": "done",
                      "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                      "claimed_commits": [], "commit_intent": None, "evidence_refs": [], "summary": "verified"}
        envelope = {"schema_version": 1, "run_id": invocation.run_id, "hop_id": invocation.hop_id,
                    "invocation_id": invocation.invocation_id, "result": result}
        return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")


class _Runner:
    """Trusted evidence, recording the environment each command runs with
    and what of the work-area root exists then."""

    def __init__(self, root: Path):
        self.root = root
        self.environments: list[dict[str, str]] = []
        self.areas: list[list[str]] = []

    def observe(self, command):
        self.environments.append(dict(command.environment.values))
        self.areas.append(sorted(os.listdir(self.root)))
        return simulated_observation(command)


def _repository(path: Path) -> Path:
    subprocess.run(("git", "init", str(path)), check=True, capture_output=True)
    _git(path, "config", "user.email", "fixture@example.invalid")
    _git(path, "config", "user.name", "Fixture")
    (path / "PROOF.md").write_text("before\n")
    _git(path, "add", ".")
    _git(path, "commit", "-m", "test: baseline")
    return path


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root_path = tmp_path.resolve()
    repository = _repository(root_path / "repo")
    toolchain = root_path / "host" / "toolchain"
    (toolchain / "bin").mkdir(parents=True)
    store = root_path / "host" / "store"
    (store / "vendor").mkdir(parents=True)
    (store / "selector.conf").write_text(f"source = {store}/vendor\n")
    root = root_path / "coordinator-tmp"
    root.mkdir()
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(root))
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    for name in ("WFC_WORK_AREA_MAX_BYTES", "WFC_WORK_AREA_MAX_FILES", "WFC_BOUNDARY_AUTHENTICATION_PATH"):
        monkeypatch.delenv(name, raising=False)
    # The launch environment the gates inherit, as a sourced launch-env.sh leaves it.
    monkeypatch.setenv("FIXTURE_TOOLCHAIN", str(toolchain))
    monkeypatch.setenv("FIXTURE_STORE", str(store))
    monkeypatch.setenv("FIXTURE_OFFLINE", "true")
    monkeypatch.setenv("PATH", f"{toolchain}/bin:{os.environ.get('PATH', '/usr/bin:/bin')}")
    log: list[dict] = []

    def build(binding, *, result_directory, executable, boundary, development=None):
        return _Provider(boundary, boundary.repository, log, development)

    monkeypatch.setattr(operator, "_execution_adapter", build)
    return SimpleNamespace(tmp_path=root_path, repository=repository, root=root, log=log, toolchain=toolchain,
                           store=store)


def _run(env, declaration: dict | None, *, repository: Path | None = None, state_name: str = "state",
         adapter: str = "codex_cli"):
    repository = env.repository if repository is None else repository
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "prepare": replace(phase({"verify": route("goto", "verify")}), authorized_scope=("PROOF.md",),
                           evidence=("tests",)),
        "verify": replace(phase({"done": route("complete")}, role="independent_reviewer"),
                          authorized_scope=("PROOF.md",), evidence=("tests",)),
    })
    item = WorkItem(2, "WI-DEV", "fixture", "profile.yml", "repo", ("PROOF.md",), "prepare", 2, PERSONAS)
    policy = RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("PROOF.md",), 2,
                              ("edit", "commit"), {})
    run = new_run(item, workflow, policy, run_id="RUN-DEV", baseline_head=baseline, boundary="direct")
    state = env.tmp_path / state_name
    association = register_checkout(state, repository)
    components = {name: PromptComponent(name, name, baseline, name)
                  for name in ("worker", "independent_reviewer", "testing")}
    runner = _Runner(env.root)
    configuration = RunExecutionConfiguration(
        schema_version=1,
        bindings=MappingProxyType({role: ExecutionBinding(adapter, "fixture-model", "high")
                                   for role in PERSONAS}),
        development_environment=None if declaration is None else development_environment_from_data(declaration),
    )
    commands = {command.command_name: command for command in prepare_evidence_commands(
        ("tests",), {"tests": EvidenceCommand(("git", "--version"), 10)}, repository)}
    final, rows = run_serial_hops(
        run, workflow, repository, components, state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), task_payload="task", governing={},
        timeout_seconds=5, personas=PERSONAS, executable="fake-provider-not-resolved",
        execution_configuration=configuration, evidence_runner=runner, evidence_commands=commands,
    )
    run_root = checkout_state_root(state, association)
    return SimpleNamespace(final=final, rows=rows, runner=runner, run_root=run_root)


def _records(run_root: Path, name: str) -> list[dict]:
    path = run_root / name
    return json.loads(path.read_text())["records"] if path.exists() else []


def test_each_receiving_phase_gets_the_plan_a_fresh_area_and_a_record(env):
    outcome = _run(env, DECLARATION)
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = env.log
    for entry, phase_name in ((worker, "prepare"), (reviewer, "verify")):
        plan = entry["development"]
        assert isinstance(plan, DevelopmentPlan) and plan.phase == phase_name
        assert plan.shared == (("FIXTURE_OFFLINE", "true"), ("FIXTURE_STORE", str(env.store)))
        # Codex under direct: a declaration always comes with a fresh, empty area;
        # a direct grant carries no view, so no bind.
        assert entry["area"] is not None and entry["area_empty"] and entry["readable"] == ()
    assert worker["area"] != reviewer["area"]
    # Removed before trusted evidence.
    assert outcome.runner.areas == [[], []]
    records = _records(outcome.run_root, operator.DEVELOPMENT_RECORD)
    assert [record["phase"] for record in records] == ["prepare", "verify"]
    for record in records:
        assert record["adapter"] == "codex_cli" and record["boundary"] == "direct"
        assert [(item["name"], item["class"], item["path"]) for item in record["resources"]] == [
            ("store", "dependency_store", str(env.store)), ("toolchain", "toolchain", str(env.toolchain))]
        assert all(item["identity"]["kind"] == "directory" for item in record["resources"])
        assert record["shared"] == ["FIXTURE_OFFLINE", "FIXTURE_STORE"]
        assert record["agent_only"] == ["FIXTURE_BUILD_DIR"]
        assert {check["outcome"] for check in record["store_selection"]} == {"equal", "prefix"}
        # Names, never values: the shared constant does not appear.
        assert '"true"' not in json.dumps(record)
    # The declared budget is the area's configured budget, reported.
    released = [record for record in _records(outcome.run_root, operator.WORK_AREA_RECORD)
                if record["event"] == "released"]
    assert [record["budget"] for record in released] == [{"max_bytes": 64 * 1024 * 1024, "max_files": 500}] * 2


def test_an_operator_budget_variable_overrides_the_declared_budget(env, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WFC_WORK_AREA_MAX_FILES", "7")
    outcome = _run(env, DECLARATION)
    released = [record for record in _records(outcome.run_root, operator.WORK_AREA_RECORD)
                if record["event"] == "released"]
    assert {(record["budget"]["max_bytes"], record["budget"]["max_files"]) for record in released} == {
        (64 * 1024 * 1024, 7)}


def test_phases_restrict_which_hops_receive_the_declaration(env):
    outcome = _run(env, {**DECLARATION, "phases": ["prepare"]})
    assert outcome.final.status is RunStatus.COMPLETED
    worker, reviewer = env.log
    assert worker["development"] is not None and reviewer["development"] is None
    # Codex under direct without a declaration gets no area, as before S6.
    assert reviewer["area"] is None
    assert [record["phase"] for record in _records(outcome.run_root, operator.DEVELOPMENT_RECORD)] == ["prepare"]


def test_an_undeclared_run_writes_no_record_and_passes_no_plan(env):
    outcome = _run(env, None)
    assert outcome.final.status is RunStatus.COMPLETED
    assert [entry["development"] for entry in env.log] == [None, None]
    assert not (outcome.run_root / operator.DEVELOPMENT_RECORD).exists()


@pytest.mark.parametrize(("change", "message"), [
    (lambda env, mp: mp.setenv("FIXTURE_OFFLINE", "false"),
     "shared FIXTURE_OFFLINE: resolves to 'true', which differs"),
    (lambda env, mp: mp.delenv("FIXTURE_OFFLINE"), "shared FIXTURE_OFFLINE: the launch environment does not set it"),
    (lambda env, mp: mp.setenv("PATH", f"/usr/bin:{env.toolchain}/bin"), "not in this position of the launch PATH"),
    (lambda env, mp: mp.delenv("FIXTURE_TOOLCHAIN"), "the launch environment does not set FIXTURE_TOOLCHAIN"),
    # The resource follows its own path_from and the shared value with it, so
    # these pass the store-selection check and meet the I-2 list.
    (lambda env, mp: mp.setenv("FIXTURE_STORE", str(env.repository)), "overlaps the repository"),
    (lambda env, mp: mp.setenv("FIXTURE_STORE", str(env.root)), "overlaps the Coordinator TMPDIR"),
    (lambda env, mp: mp.setenv("FIXTURE_STORE", str(env.tmp_path / "state")), "overlaps the Run state"),
    (lambda env, mp: mp.setenv("FIXTURE_STORE", str(env.tmp_path / "host" / "absent")), "does not exist"),
])
def test_a_refusal_lands_before_any_area_record_or_dispatch(env, monkeypatch: pytest.MonkeyPatch, change, message):
    """I-9, AC-7: a named refusal, and nothing created, recorded or dispatched."""
    change(env, monkeypatch)
    with pytest.raises(OperatorPreflightError, match="the development environment is refused for phase prepare") \
            as caught:
        _run(env, DECLARATION)
    assert message in str(caught.value)
    assert env.log == []
    assert [name for name in os.listdir(env.root) if name.startswith("wfc-")] == []
    run_roots = list((env.tmp_path / "state").rglob(operator.DEVELOPMENT_RECORD))
    assert run_roots == []


@pytest.mark.parametrize(("adapter", "shared", "launch", "message"), [
    # A name the Codex adapter's code-declared list already composes.
    ("codex_cli", {"HTTPS_PROXY": "http://proxy.example:3128"}, {"HTTPS_PROXY": "http://proxy.example:3128"},
     "declares HTTPS_PROXY, which the codex_cli composition already sets"),
    ("codex_cli", {"LC_ALL": "C.UTF-8"}, {"LC_ALL": "C.UTF-8"},
     "declares LC_ALL, which the codex_cli composition already sets"),
    # A name the operator's WFC_CLAUDE_EXTRA_ENV_NAMES already composes.
    ("claude_cli", {}, {"WFC_CLAUDE_EXTRA_ENV_NAMES": "FIXTURE_OFFLINE"},
     "declares FIXTURE_OFFLINE, which the claude_cli composition already sets"),
])
def test_a_name_the_composition_owns_is_refused_before_any_area_record_or_dispatch(
        env, monkeypatch: pytest.MonkeyPatch, adapter, shared, launch, message):
    """F001 of the S6 broad review (AC-7, I-9): refused by name in the
    dispatch frame, not as an unnamed launch failure inside the adapter."""
    for name, value in launch.items():
        monkeypatch.setenv(name, value)
    declaration = {**DECLARATION, "shared": {**DECLARATION["shared"], **shared}}
    with pytest.raises(OperatorPreflightError,
                       match="the development environment is refused for phase prepare") as caught:
        _run(env, declaration, adapter=adapter)
    assert message in str(caught.value)
    assert env.log == []
    assert [name for name in os.listdir(env.root) if name.startswith("wfc-")] == []
    assert list((env.tmp_path / "state").rglob(operator.DEVELOPMENT_RECORD)) == []
    assert list((env.tmp_path / "state").rglob("provider-channel")) == []


def test_the_evidence_environment_is_byte_identical_with_and_without_a_declaration(env):
    """I-6: the gates keep the launch environment; the declaration, the work
    area and every agent_only variable stay out of it."""
    declared = _run(env, DECLARATION, state_name="state-declared")
    plain = _run(env, None, repository=_repository(env.tmp_path / "repo-plain"), state_name="state-plain")
    assert declared.final.status is plain.final.status is RunStatus.COMPLETED
    assert declared.runner.environments and declared.runner.environments == plain.runner.environments
    for environment in declared.runner.environments:
        assert "FIXTURE_BUILD_DIR" not in environment
        assert not any("wfc-codex-" in value for value in environment.values())
        # The reference values the agent side was checked against are the gates' own.
        assert environment["FIXTURE_STORE"] == str(env.store) and environment["FIXTURE_OFFLINE"] == "true"


# -- credential selectors (S1 of FTR-WFC-ANTHROPIC-API-ADAPTER) -------------------

@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CONFIG_DIR", "WFC_ANTHROPIC_X"])
def test_a_credential_selector_in_the_operator_list_is_refused_before_any_hop_is_charged(
        env, monkeypatch: pytest.MonkeyPatch, name):
    """The refusal is named, lands in the dispatch frame before the provider
    channel, a work area or the adapter exist, and charges nothing."""
    monkeypatch.setenv("WFC_CLAUDE_EXTRA_ENV_NAMES", f"FIXTURE_OFFLINE,{name}")
    with pytest.raises(OperatorPreflightError,
                       match="the Claude provider environment is refused for phase prepare") as caught:
        _run(env, None, adapter="claude_cli")
    assert f"WFC_CLAUDE_EXTRA_ENV_NAMES names {name}" in str(caught.value)
    assert env.log == []
    assert [entry for entry in os.listdir(env.root) if entry.startswith("wfc-")] == []
    assert list((env.tmp_path / "state").rglob("provider-channel")) == []


def test_the_operator_list_is_not_judged_for_a_run_that_binds_codex(env, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("WFC_CLAUDE_EXTRA_ENV_NAMES", "ANTHROPIC_API_KEY")
    assert _run(env, None, adapter="codex_cli").final.status is RunStatus.COMPLETED
    assert len(env.log) == 2


def test_a_credential_selector_in_a_consumer_declaration_never_reaches_dispatch(env):
    with pytest.raises(DevelopmentEnvironmentError, match="ANTHROPIC_API_KEY is reserved"):
        _run(env, {"agent_only": {"ANTHROPIC_API_KEY": "x"}}, adapter="claude_cli")
    assert env.log == []
    assert list((env.tmp_path / "state").rglob("provider-channel")) == []
