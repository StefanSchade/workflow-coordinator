"""S5 / D4, Layer 2: a fake provider plants Git-ignored state inside its grant.

End-to-end through the real Front Door lifecycle and the real engine
subprocess, with the scripted fixture provider of BP9
(``tests/fixtures/bp9/scripted_provider.py``); no real provider runs. The
evidence command appends the HEAD it ran against to a marker outside the
repository, so "evidence did not run for this Hop" is an observed fact, not
an inference: the baseline probe runs on the baseline HEAD, and only a Hop
whose evidence ran adds that Hop's end HEAD.

Two Runs: one whose Worker also writes an ignored file inside the ``src``
grant -- refused by name before evidence, through the existing mechanical
human stop that ``wfc resume`` refuses -- and one whose Worker writes none
and leaves the checkout-preparation-provided ignored cache untouched, which
completes exactly as before.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.cli import main as cli_main
from tests.support import scripted_provider_wrapper

pytestmark = pytest.mark.ftr("FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION")

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bp9"
WFC_ENTRY = FIXTURES / "wfc_entry.py"
SCRIPTED_PROVIDER = FIXTURES / "scripted_provider.py"
_EXECUTION = {"adapter": "codex_cli", "model": "fixture-model", "reasoning": "medium"}
PLANTED = (
    "agent-written Git-ignored state inside writable repository grants (1 path), "
    "refused before trusted evidence: created src/planted.log (grant src)"
)


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _in_process_engine():
    original = L._ENGINE_COMMAND
    L._ENGINE_COMMAND = (sys.executable, str(WFC_ENTRY))
    yield
    L._ENGINE_COMMAND = original


@pytest.fixture
def throwaway_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))
    return home


def _seed(tmp_path: Path, marker: Path) -> Path:
    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / ".gitignore").write_text("*.log\ncache/\n", encoding="utf-8")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks" / "check.sh"
    check.write_text(
        f"#!/bin/sh\ngit rev-parse HEAD >> '{marker}'\nexit 0\n", encoding="utf-8",
    )
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable consumer repository")
    args = ["init", "--repository", str(repo), "--evidence-repository", str(tmp_path / "evidence-repo"),
            "--scope-ceiling", "src", "--boundary", "direct"]
    assert cli_main(args) == 0
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    # What authorized checkout preparation leaves: an ignored cache inside
    # the writable grant, present before the first Hop.
    (repo / "src" / "cache").mkdir()
    (repo / "src" / "cache" / "prepared.bin").write_bytes(b"prepared store\n")
    assert git(repo, "status", "--porcelain") == ""
    return repo


def _request(repo: Path, path: Path, commission_id: str) -> Path:
    data = {
        "schema_version": 1, "commission_id": commission_id, "work_item_id": f"WI-{commission_id.upper()}",
        "authority_source": "test authorizes this bounded lifecycle.",
        "program": {"id": "simple", "revision": "v1"},
        "task": {
            "title": "s5 ignored-state smoke", "body": "exercise the D4 refusal end to end",
            "acceptance": "task-check passes", "withheld_authority": "none beyond scope",
            "escalation_default": "stop on ambiguity",
        },
        "scope": ["src"], "personas": {"worker": "Bounded worker persona."},
        "evidence": {"argv": ["sh", "checks/check.sh"], "timeout_seconds": 60},
        "max_autonomous_hops": 1, "durable_artifacts": {},
        "guidance": {"path": "GUIDANCE.md", "source_commit": git(repo, "rev-parse", "HEAD")},
    }
    path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


def _run(tmp_path: Path, repo: Path, writes: dict[str, str], commission_id: str) -> L.LifecycleResult:
    step = {
        "expect_phase": "implement", "write": writes,
        "result": {"schema_version": 1, "disposition": "completed", "requested_route": "accept",
                   "scope_changed": False, "requires_human": False, "escalation": None,
                   "findings": [], "claimed_commits": [], "evidence_refs": [], "summary": "updated app",
                   "commit_intent": {"paths": ["src/app.txt"], "type": "feat", "description": "update app"}},
    }
    script = tmp_path / "script.json"
    script.write_text(json.dumps([step]), encoding="utf-8")
    provider = scripted_provider_wrapper(SCRIPTED_PROVIDER, "WFC_BP9_SCRIPT", script)
    request = _request(repo, tmp_path / "request.yaml", commission_id)
    return L.run_lifecycle(L.RunInputs(
        repository=repo, config_path=L.DEFAULT_CONFIG_PATH, request_path=request,
        target_dir=None, overrides={}, executable=str(provider),
        hop_timeout_seconds=60.0, confirm=lambda a, b: True, execution_defaults=_EXECUTION,
    ))


def _heads(marker: Path) -> list[str]:
    return marker.read_text(encoding="utf-8").split() if marker.exists() else []


def test_planted_ignored_file_is_refused_by_name_before_evidence_runs(
    tmp_path: Path, throwaway_home: Path,
):
    marker = tmp_path / "evidence-heads"
    repo = _seed(tmp_path, marker)
    baseline = git(repo, "rev-parse", "HEAD")

    result = _run(tmp_path, repo, {"src/app.txt": "hello v2\n", "src/planted.log": "planted\n"}, "s5-refused")

    assert result.classification == "awaiting_human", result.message
    assert result.exit_code == L.EXIT_CODES["awaiting_human"]
    run_doc = json.loads((Path(result.checkout_state_root) / "run.json").read_text(encoding="utf-8"))
    assert run_doc["stop_reason"] == f"mechanical_preemption:{PLANTED}"
    assert run_doc["anomalies"] == [PLANTED]
    # The in-scope change took the trusted commit as it always does ...
    end_head = git(repo, "rev-parse", "HEAD")
    assert end_head != baseline and run_doc["current_head"] == end_head
    # ... but evidence never ran on it: only the baseline probe's HEAD.
    assert _heads(marker) == [baseline]
    # Nothing was purged; the operator sees exactly what the agent left.
    assert (repo / "src" / "planted.log").read_text(encoding="utf-8") == "planted\n"
    assert (repo / "src" / "cache" / "prepared.bin").read_bytes() == b"prepared store\n"

    # Not recoverable by continuing: `wfc resume` refuses it by name.
    preview = L.resume_lifecycle(repo, preview=True)
    resumed = L.resume_lifecycle(repo)
    assert resumed.classification == "refused_not_recoverable", resumed.message
    assert resumed.message == (
        "mechanical recovery refused: the stop reason is not the recoverable durable-artifact "
        f"anomaly class: {PLANTED}"
    )
    assert preview.message == (
        "preview only; recovery would refuse: the stop reason is not the recoverable "
        f"durable-artifact anomaly class: {PLANTED}"
    )
    assert _heads(marker) == [baseline]


def test_a_worker_that_writes_no_ignored_state_completes_with_evidence(
    tmp_path: Path, throwaway_home: Path,
):
    marker = tmp_path / "evidence-heads"
    repo = _seed(tmp_path, marker)
    baseline = git(repo, "rev-parse", "HEAD")

    result = _run(tmp_path, repo, {"src/app.txt": "hello v2\n"}, "s5-clean")

    assert result.classification == "completed", result.message
    end_head = git(repo, "rev-parse", "HEAD")
    assert end_head != baseline
    assert _heads(marker) == [baseline, end_head]
    assert os.path.exists(repo / "src" / "cache" / "prepared.bin")
