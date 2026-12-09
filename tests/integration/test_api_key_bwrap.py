"""The API path under a real `bwrap` view, without a provider (slice S3 of
FTR-WFC-ANTHROPIC-API-ADAPTER, qualification Layer 2).

The real Claude adapter's launch through the Coordinator's own work-area
scope (``operator._WorkAreaScope``), with a stand-in ``claude`` committed in
the fixture repository, a fixture key file and a fixture subscription
credential -- never a real credential, never the real CLI, no network. The
stand-in reads the settings file it is given with ``--settings``, runs their
``apiKeyHelper`` command inside the view and reports a digest of what the
helper printed, never the content. Its ``auth status`` answer is ``matched``
only from inside a view (no undeclared host path visible) in which the
phase's own credential is readable, so a matched probe shows that the probe
ran in the provider's view.

Observed: in an ``api_key`` phase the key file is readable at its own path
and not writable (``EROFS``), the helper reads it, the subscription
credential and undeclared host paths (a fixture home, the Run state, another
checkout) are absent and the work area is fresh; in a ``subscription`` phase
the subscription credential is visible and the key file absent; a view
without the phase's credential is refused by the probe before the provider
starts.

Assumption, needs live qualification (L2): that the real Claude CLI starts
in this view without the subscription credential, runs its helper there and
reads the key file, and that its ``auth status`` reports there what its
``-p`` launch would use. The stand-in shows the mechanics only.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import stat
import subprocess
import textwrap
from pathlib import Path

import pytest

from workflow_coordinator import operator
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.api_access import REDACTED_KEY_FILE
from workflow_coordinator.claude_adapter import ClaudeAuthenticationRefused, ClaudeCliAdapter
from workflow_coordinator.execution_launcher import BoundaryGrant, WorkAreaBudget

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host")

# A fixture value, not a credential and not key-shaped.
FIXTURE_KEY = b"fixture-key-file-content-not-a-credential\n"

# Stands in for the Claude CLI inside the view.
STAND_IN = '''\
import hashlib, json, os, pathlib, subprocess, sys
argv = sys.argv[1:]
targets = json.loads((pathlib.Path(__file__).parent / "targets.json").read_text())
settings = json.loads(pathlib.Path(argv[argv.index("--settings") + 1]).read_text())


def helper():
    command = settings.get("apiKeyHelper")
    if command is None:
        return None
    done = subprocess.run(["/bin/sh", "-c", command], capture_output=True)
    return {"returncode": done.returncode, "sha256": hashlib.sha256(done.stdout).hexdigest()}


def readable(path):
    try:
        pathlib.Path(path).read_bytes()
        return True
    except OSError:
        return False


undeclared = {path: os.path.lexists(path) for path in targets["undeclared"]}
if "auth" in argv:
    confined = not any(undeclared.values())
    result = helper()
    if result is not None:
        ok = confined and result == {"returncode": 0, "sha256": targets["key_sha256"]}
        status = {"loggedIn": ok, "authMethod": "api_key_helper" if ok else "none"}
        if ok:
            status["apiKeySource"] = "apiKeyHelper"
    else:
        ok = confined and readable(targets["subscription"])
        status = {"loggedIn": ok, "authMethod": "claude.ai" if ok else "none"}
    print(json.dumps(status))
    sys.exit(0 if ok else 1)
area = pathlib.Path(os.environ["TMPDIR"])
facts = {"area": str(area), "initial": sorted(os.listdir(area)), "helper": helper(),
         "key_visible": os.path.lexists(targets["key"]),
         "subscription_visible": os.path.lexists(targets["subscription"]), "undeclared": undeclared}
if facts["key_visible"]:
    try:
        with open(targets["key"], "a") as handle:
            handle.write("tampered")
        facts["key_append"] = "written"
    except OSError as error:
        facts["key_append"] = error.errno
print(json.dumps(facts))
'''


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


def _fixture(tmp_path: Path) -> dict[str, Path]:
    root = tmp_path.resolve()
    repository = root / "repo"
    repository.mkdir()
    subprocess.run(("git", "init", str(repository)), check=True, capture_output=True)
    _git(repository, "config", "user.email", "fixture@example.invalid")
    _git(repository, "config", "user.name", "Fixture")
    stand_in = repository / "claude"
    stand_in.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(STAND_IN))
    stand_in.chmod(0o755)
    key = root / "secrets" / "anthropic.key"
    key.parent.mkdir(mode=0o700)
    key.write_bytes(FIXTURE_KEY)
    key.chmod(0o600)
    subscription = root / "home" / ".claude" / ".credentials.json"
    subscription.parent.mkdir(parents=True)
    subscription.write_text('{"fixture": "not a real credential"}\n')
    undeclared = [root / "home" / "secret", root / "run-state" / "run.json", root / "other-checkout" / "README.md"]
    for path in undeclared:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("undeclared\n")
    (repository / "targets.json").write_text(json.dumps({
        "key": str(key), "key_sha256": hashlib.sha256(FIXTURE_KEY).hexdigest(),
        "subscription": str(subscription), "undeclared": [str(path) for path in undeclared],
    }))
    _git(repository, "add", "-A")
    _git(repository, "commit", "-m", "test: baseline")
    channel = root / "channel"
    channel.mkdir()
    areas = root / "areas"
    areas.mkdir(mode=0o700)
    run_root = root / "run"
    run_root.mkdir()
    return {"root": root, "repository": repository, "stand_in": stand_in, "key": key,
            "subscription": subscription, "channel": channel, "areas": areas, "run_root": run_root}


def _execute(paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch, *, access: str,
             credentials: tuple[Path, ...], seen: list, invocation: str) -> object:
    """One invocation of the real adapter under bubblewrap, through the
    Coordinator's work-area scope, probed first like every dispatch."""
    monkeypatch.delenv("WFC_CLAUDE_EXTRA_ENV_NAMES", raising=False)
    grant = BoundaryGrant(mode="bubblewrap", repository=paths["repository"], provider_channel=paths["channel"],
                          readable_host_paths=credentials)
    fields = (
        {"access": "api_key", "max_budget_usd": "0.50", "api_key_file": paths["key"]} if access == "api_key" else {})
    adapter = ClaudeCliAdapter(
        paths["channel"], model="m", reasoning_effort="high", executable=str(paths["stand_in"]), boundary=grant,
        check_authentication=True, authentication_observer=lambda request, check: seen.append(check), **fields)
    scope = operator._WorkAreaScope(
        adapter, adapter_kind="claude_cli", root=paths["areas"], budget=WorkAreaBudget(), run_root=paths["run_root"],
        evidence_environments=[os.environ],
        protected={"repository": paths["repository"], "provider channel": paths["channel"],
                   **{f"credential {index}": path for index, path in enumerate(credentials)}},
        coordinator_tmp=paths["root"] / "coordinator-tmp",
    )
    return scope.execute(AgentExecutionRequest(
        Invocation("RUN-L2API", "H001", invocation), "prompt", paths["repository"],
        ROUTING_RESULT_ENVELOPE_CONTRACT, 60, permitted_routes=("done",)))


def _facts(outcome) -> dict:
    assert outcome.returncode == 0 and not outcome.timed_out, outcome.stderr
    return json.loads(outcome.stdout.strip().splitlines()[-1])


def test_an_api_key_phase_sees_its_key_file_read_only_and_nothing_of_the_subscription(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    paths = _fixture(tmp_path)
    seen: list = []
    facts = _facts(_execute(paths, monkeypatch, access="api_key", credentials=(paths["key"],), seen=seen,
                            invocation="INV-L2API-KEY"))
    # The probe ran in the provider's view, where the helper read the key file.
    assert [(check.access, check.outcome) for check in seen] == [("api_key", "matched")]
    # The provider's helper reads the key file at its own path inside the view.
    assert facts["helper"] == {"returncode": 0, "sha256": hashlib.sha256(FIXTURE_KEY).hexdigest()}
    assert facts["key_visible"] is True and facts["key_append"] == errno.EROFS
    # The subscription credential and every undeclared host path are absent.
    assert facts["subscription_visible"] is False
    assert facts["undeclared"] and not any(facts["undeclared"].values()), facts["undeclared"]
    # The work area is fresh: /tmp/s, empty when the provider starts.
    assert facts["area"] == "/tmp/s" and facts["initial"] == []
    # Afterwards: the key file is unchanged, the retained settings name the
    # marker instead of its path, the work area is gone, the checkout clean.
    assert paths["key"].read_bytes() == FIXTURE_KEY
    assert stat.S_IMODE(paths["key"].stat().st_mode) == 0o600
    retained = (paths["channel"] / "claude-closed-settings.json").read_text()
    assert str(paths["key"]) not in retained and REDACTED_KEY_FILE in retained
    assert FIXTURE_KEY.decode().strip() not in retained
    assert os.listdir(paths["areas"]) == []
    assert _git(paths["repository"], "status", "--porcelain", "--untracked-files=all") == ""


def test_a_subscription_phase_sees_its_credential_and_no_key_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    paths = _fixture(tmp_path)
    seen: list = []
    facts = _facts(_execute(paths, monkeypatch, access="subscription", credentials=(paths["subscription"],),
                            seen=seen, invocation="INV-L2API-SUBSCRIPTION"))
    assert [(check.access, check.outcome) for check in seen] == [("subscription", "matched")]
    assert facts["helper"] is None and facts["key_visible"] is False
    assert facts["subscription_visible"] is True
    assert not any(facts["undeclared"].values()), facts["undeclared"]
    assert facts["area"] == "/tmp/s" and facts["initial"] == []
    assert os.listdir(paths["areas"]) == []


def test_the_probe_in_the_view_refuses_a_view_without_the_phases_credential(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The probe observes what the provider would see: with no credential
    bound, the stand-in reports no login inside the view and the provider
    is never started."""
    paths = _fixture(tmp_path)
    seen: list = []
    with pytest.raises(ClaudeAuthenticationRefused, match="the status command exited 1"):
        _execute(paths, monkeypatch, access="subscription", credentials=(), seen=seen,
                 invocation="INV-L2API-NONE")
    assert [(check.access, check.outcome) for check in seen] == [("subscription", "refused")]
    assert os.listdir(paths["areas"]) == []
