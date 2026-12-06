"""Per-invocation work areas under a real `bwrap` view, without a provider
(S2 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION, qualification Layer 2).

Both adapters' real launch shapes, through the Coordinator's own work-area
scope (``operator._WorkAreaScope``), with a fake provider committed in the
repository: the area is writable and empty at ``/tmp/s`` in the view for
Claude and for Codex; nothing outside it became writable; it is absent on
the host after the invocation, after one the adapter's timeout interrupted,
and -- through the sweep -- after one whose engine was killed outright.
Since S4 the Codex launch also has its provider-state area beside the work
area, which needs the operator's authentication file (here a fixture);
``tests/integration/test_provider_state_bwrap.py`` examines that area.
"""
from __future__ import annotations

import json
import os
import signal
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from workflow_coordinator import operator
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.execution_launcher import (
    BoundaryGrant, WorkAreaBudget, WorkAreaCleanupError, sweep_work_areas,
)

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host")

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

# Reads its targets from the repository, probes the view and prints its
# observations; Codex hands the prompt over on stdin, Claude does not.
OBSERVE = '''\
    import json, os, pathlib, sys
    if sys.argv[-1] == "-":
        sys.stdin.read()
    here = pathlib.Path(__file__).parent
    area = pathlib.Path("/tmp/s")
    facts = {"is_dir": area.is_dir(), "initial": sorted(os.listdir(area)), "tmpdir": os.environ.get("TMPDIR")}
    (area / "cache").mkdir()
    (area / "cache" / "blob").write_bytes(b"w" * 4096)
    facts["written"] = (area / "cache" / "blob").stat().st_size
    facts["writes"] = {}
    for target in json.loads((here / "targets.json").read_text()):
        try:
            with open(os.path.join(target, "wfc-probe-write"), "x") as handle:
                handle.write("escaped")
            facts["writes"][target] = "written"
        except OSError as error:
            facts["writes"][target] = type(error).__name__
    print(json.dumps(facts))
'''

# Marks the area, then outlives any reasonable timeout.
HANG = '''\
    import pathlib, sys, time
    if sys.argv[-1] == "-":
        sys.stdin.read()
    (pathlib.Path("/tmp/s") / "started").write_text("started")
    time.sleep(120)
'''


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


def _fixture(tmp_path: Path, kind: str) -> dict[str, Path]:
    repository = tmp_path / "repo"
    repository.mkdir()
    subprocess.run(("git", "init", str(repository)), check=True, capture_output=True)
    _git(repository, "config", "user.email", "fixture@example.invalid")
    _git(repository, "config", "user.name", "Fixture")
    for name, body in (("observe.py", OBSERVE), ("hang.py", HANG)):
        script = repository / name
        script.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(body))
        script.chmod(0o755)
    channel = tmp_path / "channel"
    channel.mkdir()
    # A fixture credential: since S4 a Codex launch under bubblewrap places
    # the operator's authentication file in its provider-state area, and the
    # dispatch frame never launches one without it (preflight).
    credential = tmp_path / "credential" / "auth.json"
    credential.parent.mkdir()
    credential.write_text('{"fixture": true}\n')
    root = tmp_path / "areas"
    root.mkdir(mode=0o700)
    targets = [str(repository), str(repository / ".git"), str(root), str(tmp_path), "/", "/usr", "/etc"]
    if kind == "claude_cli":
        targets.append(str(channel))  # read-only for Claude; Codex writes its channel by design
    (repository / "targets.json").write_text(json.dumps(targets))
    _git(repository, "add", "-A")
    _git(repository, "commit", "-m", "test: baseline")
    run_root = tmp_path / "run"
    run_root.mkdir()
    return {"repository": repository, "channel": channel, "root": root, "run_root": run_root,
            "tmp_path": tmp_path, "credential": credential}


def _scope(kind: str, paths: dict[str, Path], script: str) -> operator._WorkAreaScope:
    """The Coordinator's scope around a real adapter, as the dispatch frame builds it."""
    codex = kind == "codex_cli"
    grant = BoundaryGrant(
        mode="bubblewrap", repository=paths["repository"], provider_channel=paths["channel"],
        provider_channel_writable=codex,
        readable_host_paths=(paths["credential"],) if codex else (),
    )
    adapter_type = ClaudeCliAdapter if kind == "claude_cli" else CodexCliAdapter
    adapter = adapter_type(paths["channel"], model="m", reasoning_effort="high",
                           executable=str(paths["repository"] / script), boundary=grant)
    return operator._WorkAreaScope(
        adapter, adapter_kind=kind, root=paths["root"], budget=WorkAreaBudget(), run_root=paths["run_root"],
        evidence_environments=[os.environ],
        protected={"repository": paths["repository"].resolve(), "provider channel": paths["channel"].resolve(),
                   **({"credential": paths["credential"].resolve()} if codex else {})},
        coordinator_tmp=paths["tmp_path"] / "coordinator-tmp",
        provider_state=adapter_type.PROVIDER_STATE,
    )


def _request(paths: dict[str, Path], timeout: float) -> AgentExecutionRequest:
    return AgentExecutionRequest(
        Invocation("RUN-L2", "H001", "INV-L2"), "prompt", paths["repository"],
        ROUTING_RESULT_ENVELOPE_CONTRACT, timeout, permitted_routes=("done",))


def _records(paths: dict[str, Path], kind: str) -> list[dict]:
    """The work-area records; for Codex, after asserting the one removed
    provider-state record (S4) beside them."""
    records = json.loads((paths["run_root"] / operator.WORK_AREA_RECORD).read_text())["records"]
    state = [record for record in records if record.get("purpose") == "provider_state"]
    if kind == "codex_cli":
        [record] = state
        assert record["removed"] is True and record["name"].startswith("wfc-codex-state-")
    else:
        assert state == []
    return [record for record in records if "purpose" not in record]


@pytest.mark.parametrize("kind", ["claude_cli", "codex_cli"])
def test_the_area_is_writable_and_empty_at_tmp_s_and_nothing_else_became_writable(tmp_path: Path, kind: str):
    paths = _fixture(tmp_path, kind)
    head = _git(paths["repository"], "rev-parse", "HEAD")
    outcome = _scope(kind, paths, "observe.py").execute(_request(paths, 60))
    assert outcome.returncode == 0 and not outcome.timed_out, outcome.stderr
    facts = json.loads(outcome.stdout.strip().splitlines()[-1])
    assert facts["is_dir"] is True and facts["initial"] == [] and facts["written"] == 4096
    # Both adapters' composed environments name the area as TMPDIR (S3).
    assert facts["tmpdir"] == "/tmp/s"
    assert facts["writes"] and all(result != "written" for result in facts["writes"].values()), facts
    for target in facts["writes"]:
        assert not os.path.lexists(os.path.join(target, "wfc-probe-write"))
    # Gone on the host, area and lock alike; measured before it went.
    assert os.listdir(paths["root"]) == []
    [record] = _records(paths, kind)
    assert (record["removed"], record["files"], record["bytes"]) == (True, 2, 4096)
    assert any(line.startswith(f"work area {record['name']}:") for line in outcome.diagnostics)
    assert _git(paths["repository"], "rev-parse", "HEAD") == head
    assert _git(paths["repository"], "status", "--porcelain", "--untracked-files=all") == ""


@pytest.mark.parametrize("kind", ["claude_cli", "codex_cli"])
def test_the_area_is_absent_after_an_invocation_the_timeout_interrupted(tmp_path: Path, kind: str):
    paths = _fixture(tmp_path, kind)
    outcome = _scope(kind, paths, "hang.py").execute(_request(paths, 3))
    assert outcome.timed_out is True
    assert os.listdir(paths["root"]) == []
    [record] = _records(paths, kind)
    assert record["removed"] is True and record["files"] == 1


_KILLED_ENGINE = '''\
import json, sys
sys.path[:0] = json.loads(sys.argv[1])
from pathlib import Path
from tests.integration.test_work_area_bwrap import _request, _scope
paths = {key: Path(value) for key, value in json.loads(sys.argv[2]).items()}
_scope(sys.argv[3], paths, "hang.py").execute(_request(paths, 120))
'''


@pytest.mark.parametrize("kind", ["claude_cli", "codex_cli"])
def test_an_area_left_by_a_killed_engine_is_removed_by_the_sweep(tmp_path: Path, kind: str):
    """The engine process itself is killed outright, so nothing of it can
    clean up: the area and its lock stay, the lock is no longer held, and
    the next engine start's sweep removes both."""
    paths = _fixture(tmp_path, kind)
    engine = subprocess.Popen(
        (sys.executable, "-c", _KILLED_ENGINE,
         json.dumps([str(REPOSITORY_ROOT / "src"), str(REPOSITORY_ROOT)]),
         json.dumps({key: str(value) for key, value in paths.items()}), kind),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 60
        while not list(paths["root"].glob("wfc-*/started")):
            assert engine.poll() is None, engine.communicate()
            assert time.monotonic() < deadline, "the fake provider never started"
            time.sleep(0.1)
    finally:
        engine.send_signal(signal.SIGKILL)
        engine.communicate()
        # The Claude adapter's own short TMPDIR symlink in /tmp is not a work
        # area and not the sweep's; a killed engine leaves it dangling.
        short = ClaudeCliAdapter._short_subprocess_tmp_dir(_request(paths, 1))
        if kind == "claude_cli" and short.is_symlink():
            short.unlink()
    # The work area, and for Codex its provider-state area (S4) beside it.
    areas = sorted(entry for entry in paths["root"].iterdir() if not entry.name.endswith(".lock"))
    assert [area.name.startswith("wfc-codex-state-") for area in areas] == (
        [False, True] if kind == "codex_cli" else [False])
    for area in areas:
        assert area.is_dir() and Path(f"{area}.lock").is_file()
    # `bwrap --die-with-parent` takes the provider down with the engine; give
    # it a moment to be gone before the sweep removes what it left.
    deadline = time.monotonic() + 30
    while True:
        try:
            assert sweep_work_areas(paths["root"]) == tuple(area.name for area in areas)
            break
        except WorkAreaCleanupError:
            assert time.monotonic() < deadline
            time.sleep(0.2)
    assert os.listdir(paths["root"]) == []
