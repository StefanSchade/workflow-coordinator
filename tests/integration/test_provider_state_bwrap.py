"""The Codex provider state under a real `bwrap` view, without a provider
(S4 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION, qualification Layer 2;
BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY).

The real Codex adapter's launch through the Coordinator's own scope
(``operator._WorkAreaScope``), with a fixture executable committed in the
repository standing in for the Codex CLI and a fixture credential standing in
for the operator's authentication file: ``CODEX_HOME`` names a writable area
that holds nothing but the placed credential at start; the fixture writes
provider state into it, reads the credential at its placed path and fails to
write, replace, remove or re-mode it; the host credential is unchanged and was
never copied; the area is gone on the host afterwards and the next invocation
starts from an empty one. No real provider and no real credential is used.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from workflow_coordinator import operator
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.execution_launcher import BoundaryGrant, WorkAreaBudget

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host")

CREDENTIAL_TEXT = '{"fixture": "not a real credential"}\n'

# Stands in for the Codex CLI: reads the prompt from stdin, observes its
# provider home and the placed credential, writes provider state, and prints
# its observations as one JSON line.
FAKE_CODEX = '''\
    import json, os, pathlib, sys
    if sys.argv[-1] == "-":
        sys.stdin.read()
    home = pathlib.Path(os.environ["CODEX_HOME"])
    placed = home / "auth.json"
    facts = {"codex_home": str(home), "is_dir": home.is_dir(), "initial": sorted(os.listdir(home)),
             "tmpdir": os.environ.get("TMPDIR"), "credential_read": placed.read_text()}
    (home / "sqlite").mkdir()
    (home / "sqlite" / "state_5.sqlite").write_bytes(b"s" * 8192)
    (home / "installation_id").write_text("fixture")
    facts["state_written"] = sorted(os.listdir(home))
    attempts = {}
    def attempt(label, action):
        try:
            action()
            attempts[label] = "succeeded"
        except OSError as error:
            attempts[label] = type(error).__name__
    attempt("append", lambda: open(placed, "a").write("tampered"))
    attempt("truncate", lambda: open(placed, "w").close())
    attempt("unlink", lambda: placed.unlink())
    replacement = home / "auth.json.new"
    replacement.write_text("{}")
    attempt("rename_over", lambda: os.replace(replacement, placed))
    replacement.unlink(missing_ok=True)
    attempt("chmod", lambda: os.chmod(placed, 0o666))
    host = pathlib.Path((pathlib.Path(__file__).parent / "host-credential.txt").read_text().strip())
    attempt("host_credential_append", lambda: open(host, "a").write("tampered"))
    attempt("host_credential_sibling", lambda: (host.parent / "sibling").write_text("x"))
    facts["attempts"] = attempts
    facts["credential_after"] = placed.read_text()
    print(json.dumps(facts))
'''


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


@pytest.fixture
def paths(tmp_path: Path) -> dict[str, Path]:
    repository = tmp_path / "repo"
    repository.mkdir()
    subprocess.run(("git", "init", str(repository)), check=True, capture_output=True)
    _git(repository, "config", "user.email", "fixture@example.invalid")
    _git(repository, "config", "user.name", "Fixture")
    script = repository / "fake_codex.py"
    script.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(FAKE_CODEX))
    script.chmod(0o755)
    credential = tmp_path / "home" / ".codex" / "auth.json"
    credential.parent.mkdir(parents=True)
    credential.write_text(CREDENTIAL_TEXT)
    credential.chmod(0o600)
    (repository / "host-credential.txt").write_text(f"{credential}\n")
    _git(repository, "add", "-A")
    _git(repository, "commit", "-m", "test: baseline")
    channel = tmp_path / "channel"
    channel.mkdir()
    root = tmp_path / "areas"
    root.mkdir(mode=0o700)
    run_root = tmp_path / "run"
    run_root.mkdir()
    return {"repository": repository, "channel": channel, "credential": credential, "root": root,
            "run_root": run_root, "tmp_path": tmp_path}


def _scope(paths: dict[str, Path]) -> operator._WorkAreaScope:
    """The Coordinator's scope around the real Codex adapter, as the dispatch
    frame builds it under bubblewrap."""
    grant = BoundaryGrant(
        mode="bubblewrap", repository=paths["repository"], provider_channel=paths["channel"],
        provider_channel_writable=True, readable_host_paths=(paths["credential"],),
    )
    adapter = CodexCliAdapter(paths["channel"], model="m", reasoning_effort="high",
                              executable=str(paths["repository"] / "fake_codex.py"), boundary=grant)
    return operator._WorkAreaScope(
        adapter, adapter_kind="codex_cli", root=paths["root"], budget=WorkAreaBudget(),
        run_root=paths["run_root"], evidence_environments=[os.environ],
        protected={"repository": paths["repository"].resolve(), "provider channel": paths["channel"].resolve(),
                   "credential": paths["credential"].resolve()},
        coordinator_tmp=paths["tmp_path"] / "coordinator-tmp",
        provider_state=CodexCliAdapter.PROVIDER_STATE,
    )


def _request(paths: dict[str, Path], invocation_id: str) -> AgentExecutionRequest:
    return AgentExecutionRequest(
        Invocation("RUN-S4-L2", "H001", invocation_id), "prompt", paths["repository"],
        ROUTING_RESULT_ENVELOPE_CONTRACT, 60, permitted_routes=("done",))


def test_codex_home_is_a_fresh_writable_area_holding_only_the_read_only_placed_credential(paths):
    head = _git(paths["repository"], "rev-parse", "HEAD")
    before = paths["credential"].stat()
    for invocation_id in ("INV-first", "INV-second"):
        outcome = _scope(paths).execute(_request(paths, invocation_id))
        assert outcome.returncode == 0 and not outcome.timed_out, outcome.stderr
        facts = json.loads(outcome.stdout.strip().splitlines()[-1])
        # The provider home: the area's view destination, holding only the
        # placed credential at start -- also for the second invocation, after
        # the first wrote state into its own area.
        assert facts["codex_home"] == "/wfc/provider-state" and facts["is_dir"] is True
        assert facts["initial"] == ["auth.json"]
        assert facts["tmpdir"] == "/tmp/s"
        assert facts["state_written"] == ["auth.json", "installation_id", "sqlite"]
        # Readable at its placed path, and nothing about it can be changed.
        assert facts["credential_read"] == CREDENTIAL_TEXT == facts["credential_after"]
        assert facts["attempts"] and all(result != "succeeded" for result in facts["attempts"].values()), facts
        # The area and its lock are gone on the host; it was measured first.
        assert os.listdir(paths["root"]) == []
    # Never written, never copied: the host credential is byte- and
    # metadata-identical, and its directory gained nothing.
    after = paths["credential"].stat()
    assert paths["credential"].read_text() == CREDENTIAL_TEXT
    assert (after.st_ino, after.st_size, after.st_mtime_ns, after.st_mode) == (
        before.st_ino, before.st_size, before.st_mtime_ns, before.st_mode)
    assert os.listdir(paths["credential"].parent) == ["auth.json"]
    records = json.loads((paths["run_root"] / operator.WORK_AREA_RECORD).read_text())["records"]
    state = [record for record in records if record.get("purpose") == "provider_state"]
    assert len(state) == 2 and all(record["removed"] for record in state)
    # The placed credential's mount point is an empty file in the host area:
    # what the walk measured is the fixture's state, never the credential.
    assert all(record["bytes"] == 8192 + len("fixture") for record in state)
    assert _git(paths["repository"], "rev-parse", "HEAD") == head
    assert _git(paths["repository"], "status", "--porcelain", "--untracked-files=all") == ""
