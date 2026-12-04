"""WI-WFC-EVIDENCE-RECOVERY-S4-002: the `robust@v2` literal and its Front
Door wiring (plan 5.3, 6, 7).

Scope: the program literal itself, its compilation through the real
consumer-neutral pipeline, its admission by the unchanged kernel S-2 and R-3
already built, and that `robust@v1`/`simple@v1` stay byte-identical. The
kernel mechanics (evidence verdict, the pending state, the recovery class)
are proven generically by the S-2/S-3/R-3 test files; this file proves only
that the new literal actually uses them, through the identical phase names
and routes the architecture plan's table 5.3 specifies.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from workflow_coordinator import commissioning
from workflow_coordinator.commissioning import CommissionError, compile_commission
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml
from workflow_coordinator.frontdoor.request import consumer_request_from_yaml
from workflow_coordinator.model import EvidenceInconclusive
from workflow_coordinator.operator import _admit_evidence_disposition
from workflow_coordinator.prompt import (
    Invocation,
    PromptComponent,
    assemble_prompt,
    load_agent_operating_contract,
)
from workflow_coordinator.reducer import permitted_route_keys
from workflow_coordinator.serialization import workflow_profile_from_yaml
from tests.support import run_for

# ---------------------------------------------------------------------------
# S-1 regression: the two v1 literals this slice must not move one byte of.
# ---------------------------------------------------------------------------

_ROBUST_V1_DIGEST = "e8dca5a4bace0305c629509a67d9b166072ff59536985c42d587359c19be8df5"
_SIMPLE_V1_DIGEST = "88dfb697b4a3d64434d413b0e352200f775ed0e93198382202949cdbf9023bc5"


def _digest(template: dict) -> str:
    return hashlib.sha256(json.dumps(template, sort_keys=True).encode("utf-8")).hexdigest()


def test_robust_v1_and_simple_v1_literals_are_byte_identical_after_s4():
    assert _digest(commissioning._robust_template()) == _ROBUST_V1_DIGEST
    assert _digest(commissioning._simple_template()) == _SIMPLE_V1_DIGEST


# ---------------------------------------------------------------------------
# The robust@v2 literal's own shape (plan 5.3's table), independent of any
# repository or compilation.
# ---------------------------------------------------------------------------

def test_robust_v2_template_matches_plan_5_3():
    template = commissioning._robust_v2_template()
    assert (template["program_id"], template["revision"]) == ("robust", "v2")
    phases = template["phases"]
    assert set(phases) == {"implement", "broad_review", "correct", "focused_review"}

    for worker_phase, repair_target, agent_route in (
        ("implement", "implement", "broad_review"),
        ("correct", "correct", "focused_review"),
    ):
        phase = phases[worker_phase]
        assert phase["role"] == "worker"
        assert phase["review"] is None
        assert phase["evidence"] == "E"
        assert phase["evidence_inconclusive"] == "reconcile"
        assert phase["evidence_failure_route"] == "evidence_repair"
        assert phase["routes"] == {
            agent_route: {"effect": "goto", "target": agent_route},
            "evidence_repair": {"effect": "goto", "target": repair_target},
        }

    for review_phase in ("broad_review", "focused_review"):
        phase = phases[review_phase]
        assert phase["role"] == "independent_reviewer"
        assert phase["evidence"] == "E"
        assert phase["evidence_inconclusive"] == "reconcile"
        assert "evidence_failure_route" not in phase
        assert phase["review"]["failed_evidence_route"] == "correction"
        assert phase["review"]["authority"] == "gate"


def test_robust_v2_is_offered_beside_v1_and_v1_literal_is_untouched():
    bound = commissioning._consumer_program_template("robust", "v2")
    assert (bound["program_id"], bound["revision"]) == ("robust", "v2")
    for phase in bound["phases"].values():
        assert phase["components"]["repository_policy"] == ["repository_policy"]
    unbound = commissioning._robust_v2_template()
    for phase in unbound["phases"].values():
        phase["components"]["repository_policy"] = ["repository_policy"]
    assert bound == unbound
    assert commissioning._consumer_program_template("robust", "v1") != bound
    with pytest.raises(CommissionError, match="simple@v1, robust@v1 and robust@v2"):
        commissioning._consumer_program_template("robust", "v3")


# ---------------------------------------------------------------------------
# Front Door tables (frontdoor/request.py), the second surface plan 6/7 names.
# ---------------------------------------------------------------------------

def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks" / "check.sh"
    check.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("hello\n", encoding="utf-8")
    (repo / "docs" / "reviews").mkdir(parents=True)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable non-Python consumer repository")
    return repo


def robust_v2_request_text(head: str, *, scope: str = "src, docs") -> str:
    return f"""schema_version: 1
commission_id: consumer-robust-v2-test
work_item_id: WI-CONSUMER-ROBUST-V2-TEST
authority_source: Maintainer authorizes the stated bounded consumer test only.
program: {{id: robust, revision: v2}}
task:
  title: Consumer robust v2 test
  body: Compile the consumer-neutral robust@v2 program.
  acceptance: The compiled bundle admits without a provider call.
  withheld_authority: Nothing outside the requested scope is authorized.
  escalation_default: Use a typed scope escalation when another path is needed.
scope: [{scope}]
personas:
  worker: Bounded worker persona.
  independent_reviewer: Independent adversarial reviewer persona.
evidence:
  argv: [sh, checks/check.sh]
  timeout_seconds: 10
max_autonomous_hops: 8
durable_artifacts:
  broad_review: [docs/reviews/broad.md]
  focused_review: [docs/reviews/focused.md]
guidance: {{path: GUIDANCE.md, source_commit: {head}}}
"""


def config_text() -> str:
    return """schema_version: 2
repository_name: consumer-repo
governance_dir: .wfc/commissions
work_item_scope_ceiling: [src, docs]
max_autonomous_hops: 8
default_execution: {adapter: codex_cli, model: model-a, reasoning: medium}
"""


def test_consumer_request_admits_robust_v2(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_v2_request_text(head))
    assert (request.program.id, request.program.revision) == ("robust", "v2")
    assert set(request.personas) == {"worker", "independent_reviewer"}
    assert set(request.durable_artifacts) == {"broad_review", "focused_review"}


def test_consumer_request_robust_v2_requires_both_personas(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    text = robust_v2_request_text(head).replace(
        "  independent_reviewer: Independent adversarial reviewer persona.\n", ""
    )
    with pytest.raises(CommissionError, match="missing required field.*independent_reviewer"):
        consumer_request_from_yaml(text)


def test_consumer_compile_robust_v2_phases_match_plan_5_3(repository: Path) -> None:
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_v2_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)

    again = compile_commission(request, config, repository=repository)
    assert compiled.texts == again.texts  # deterministic compilation.

    phases = yaml.safe_load(compiled.texts[compiled.paths["profile"]])["phases"]
    scope = ["src", "docs"]
    assert phases["implement"]["evidence"] == ["task-check"]
    assert phases["implement"]["evidence_failure_route"] == "evidence_repair"
    assert phases["implement"]["evidence_inconclusive"] == "reconcile"
    assert phases["implement"]["routes"] == {
        "broad_review": {"effect": "goto", "target": "broad_review"},
        "evidence_repair": {"effect": "goto", "target": "implement"},
    }
    assert phases["implement"]["authorized_scope"] == scope
    assert phases["correct"]["evidence_failure_route"] == "evidence_repair"
    assert phases["correct"]["routes"] == {
        "focused_review": {"effect": "goto", "target": "focused_review"},
        "evidence_repair": {"effect": "goto", "target": "correct"},
    }
    for review_phase in ("broad_review", "focused_review"):
        assert phases[review_phase]["evidence_inconclusive"] == "reconcile"
        assert phases[review_phase]["review"]["failed_evidence_route"] == "correction"
        assert "evidence_failure_route" not in phases[review_phase]


def test_profile_schema_stays_2_and_evidence_names_are_filled_everywhere(repository: Path) -> None:
    """Plan 6: profile schema stays 2; both new keys are emitted only by
    ``robust@v2`` and every gated phase -- Worker included -- gets the
    identical ordered evidence sequence."""

    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_v2_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    profile_data = yaml.safe_load(compiled.texts[compiled.paths["profile"]])
    assert profile_data["schema_version"] == 2
    for phase_key, phase in profile_data["phases"].items():
        assert phase["evidence"] == ["task-check"], phase_key


# ---------------------------------------------------------------------------
# Admission: the real compiled literal passes the kernel's own evidence-
# disposition preflight (S-2/operator._admit_evidence_disposition), and the
# reserved ``evidence_repair`` route never reaches the agent (prompt header
# and permitted_route_keys).
# ---------------------------------------------------------------------------

def _compiled_profile(repository: Path):
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_v2_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(request, config, repository=repository)
    return workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])


def test_robust_v2_compiled_profile_passes_evidence_disposition_admission(repository: Path) -> None:
    profile = _compiled_profile(repository)
    _admit_evidence_disposition(profile)  # raises on refusal; no return value to assert.
    for phase_key in ("implement", "correct", "broad_review", "focused_review"):
        assert profile.phases[phase_key].evidence_inconclusive is EvidenceInconclusive.RECONCILE


def test_robust_v2_reserved_evidence_repair_route_is_excluded_from_permitted_routes(repository: Path) -> None:
    profile = _compiled_profile(repository)
    run = run_for(profile, initial_phase="implement")
    expected = {"implement": {"broad_review"}, "correct": {"focused_review"}}
    for phase_key in ("implement", "correct"):
        run_at_phase = replace(run, phase=phase_key)
        keys = permitted_route_keys(run_at_phase, profile)
        assert "evidence_repair" not in keys
        assert set(keys) == expected[phase_key]


def test_robust_v2_prompt_header_never_names_the_reserved_repair_route(repository: Path) -> None:
    profile = _compiled_profile(repository)
    run = run_for(profile, initial_phase="implement")
    contract = load_agent_operating_contract()
    package = assemble_prompt(
        run,
        profile.phases["implement"],
        {
            "worker": PromptComponent("worker", "worker.txt", "HEAD", "worker"),
            "repository_policy": PromptComponent("repository_policy", "GUIDANCE.md", "HEAD", "guidance"),
        },
        agent_operating_contract=contract,
        invocation=Invocation("RUN-1", "H001", "INV-1"),
        persona="fixture persona", task_payload="implement the bounded change",
        profile=profile,
    )
    assert "permitted_routes=broad_review\n" in package.text
    assert "evidence_repair" not in package.text
    assert "evidence=task-check\n" in package.text
