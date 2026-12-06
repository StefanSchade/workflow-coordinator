"""Consumer-declared development resources under a real `bwrap` view,
without a provider (S6 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION,
qualification Layer 2).

Both adapters' real launch shapes, through the Coordinator's own work-area
scope, with a fake provider committed in the repository and a resolved
fixture declaration: a fixture toolchain (a shell script on the composed
``PATH``) and a fixture dependency store *whose selecting configuration lies
inside it*, selected by a ``shared`` variable, plus an ``agent_only`` build
location in the work area. Observed inside the view: the tool resolves
through the store's own configuration and the vendored content it names; a
write into either read-only resource fails with ``EROFS``; undeclared host
paths (a fixture home, the Run state, an Evidence repository, another
checkout) are absent; a symlink inside the store that points outside does
not resolve; the work area is empty at start and takes the build output.
After the invocation the work area is gone and nothing was written into a
resource. No Cargo, no network: the fixture names are stack-neutral.
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from workflow_coordinator import operator
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.execution_launcher import BoundaryGrant, WorkAreaBudget
from workflow_coordinator.resource_plan import development_environment_from_data, resolve_development_environment

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host")

DECLARATION = {
    "resources": {"toolchain": {"class": "toolchain", "path_from": "FIXTURE_TOOLCHAIN"},
                  "store": {"class": "dependency_store", "path_from": "FIXTURE_STORE"}},
    "path_prepend": ["{resource:toolchain}/bin"],
    "shared": {"FIXTURE_STORE": "{resource:store}", "FIXTURE_OFFLINE": "true"},
    "agent_only": {"FIXTURE_BUILD_DIR": "{work}/build"},
}

# The fixture tool resolves "offline" exactly as the selecting configuration
# inside the store says, the way a package tool reads its home's config.
TOOL = '''\
#!/bin/sh
set -eu
. "$FIXTURE_STORE/selector.conf"
cat "$source/package.txt"
'''

# Runs inside the view and prints its observations.
PROBE = '''\
import json, os, pathlib, shutil, subprocess, sys
if sys.argv[-1] == "-":
    sys.stdin.read()
here = pathlib.Path(__file__).parent
targets = json.loads((here / "targets.json").read_text())
area = pathlib.Path(os.environ["TMPDIR"])
facts = {"area": str(area), "initial": sorted(os.listdir(area)),
         "env": {name: os.environ.get(name) for name in
                 ("FIXTURE_STORE", "FIXTURE_OFFLINE", "FIXTURE_BUILD_DIR", "FIXTURE_TOOLCHAIN")}}
tool = shutil.which("fixture-tool")
facts["tool"] = tool
facts["tool_output"] = subprocess.run([tool], capture_output=True, text=True).stdout if tool else None
facts["writes"] = {}
for target in targets["resources"]:
    try:
        with open(os.path.join(target, "wfc-probe-write"), "x") as handle:
            handle.write("escaped")
        facts["writes"][target] = "written"
    except OSError as error:
        facts["writes"][target] = error.errno
facts["absent"] = {path: os.path.lexists(path) for path in targets["absent"]}
facts["escape_is_link"] = os.path.islink(targets["escape"])
try:
    pathlib.Path(targets["escape"]).read_text()
    facts["escape"] = "resolved"
except OSError as error:
    facts["escape"] = type(error).__name__
build = pathlib.Path(os.environ["FIXTURE_BUILD_DIR"])
build.mkdir(parents=True)
(build / "artifact.bin").write_bytes(b"b" * 2048)
facts["built"] = (build / "artifact.bin").stat().st_size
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
    probe = repository / "probe.py"
    probe.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(PROBE))
    probe.chmod(0o755)
    toolchain = root / "host" / "toolchain"
    (toolchain / "bin").mkdir(parents=True)
    tool = toolchain / "bin" / "fixture-tool"
    tool.write_text(textwrap.dedent(TOOL))
    tool.chmod(0o755)
    store = root / "host" / "store"
    (store / "vendor").mkdir(parents=True)
    (store / "vendor" / "package.txt").write_text("vendored package 1.0\n")
    (store / "selector.conf").write_text(f"source={store}/vendor\n")
    outside = root / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("never visible\n")
    (store / "escape").symlink_to(outside / "secret.txt")
    undeclared = [root / "home" / "secret", root / "run-state" / "run.json", root / "evidence" / "archive",
                  root / "other-checkout" / "README.md"]
    for path in undeclared:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("undeclared\n")
    (repository / "targets.json").write_text(json.dumps({
        "resources": [str(store), str(toolchain), str(store / "vendor")],
        "absent": [str(path) for path in undeclared] + [str(outside)],
        "escape": str(store / "escape"),
    }))
    _git(repository, "add", "-A")
    _git(repository, "commit", "-m", "test: baseline")
    channel = root / "channel"
    channel.mkdir()
    credential = root / "credential" / "auth.json"
    credential.parent.mkdir()
    credential.write_text('{"fixture": true}\n')
    areas = root / "areas"
    areas.mkdir(mode=0o700)
    run_root = root / "run"
    run_root.mkdir()
    return {"root": root, "repository": repository, "toolchain": toolchain, "store": store, "channel": channel,
            "credential": credential, "areas": areas, "run_root": run_root}


def _scope(kind: str, paths: dict[str, Path], monkeypatch: pytest.MonkeyPatch) -> operator._WorkAreaScope:
    launch = {"FIXTURE_TOOLCHAIN": str(paths["toolchain"]), "FIXTURE_STORE": str(paths["store"]),
              "FIXTURE_OFFLINE": "true", "PATH": f"{paths['toolchain']}/bin:/usr/bin:/bin"}
    for name, value in launch.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("WFC_CLAUDE_EXTRA_ENV_NAMES", raising=False)
    plan = resolve_development_environment(
        development_environment_from_data(DECLARATION), phase="implement", launch_environment=os.environ)
    codex = kind == "codex_cli"
    grant = BoundaryGrant(
        mode="bubblewrap", repository=paths["repository"], provider_channel=paths["channel"],
        provider_channel_writable=codex, readable_host_paths=(paths["credential"],) if codex else (),
        readable_resource_paths=tuple(Path(str(path)) for path in plan.readable_paths),
    )
    adapter_type = ClaudeCliAdapter if kind == "claude_cli" else CodexCliAdapter
    adapter = adapter_type(paths["channel"], model="m", reasoning_effort="high",
                           executable=str(paths["repository"] / "probe.py"), boundary=grant, development=plan)
    return operator._WorkAreaScope(
        adapter, adapter_kind=kind, root=paths["areas"], budget=WorkAreaBudget(), run_root=paths["run_root"],
        evidence_environments=[os.environ],
        protected={"repository": paths["repository"], "provider channel": paths["channel"],
                   **({"credential": paths["credential"]} if codex else {})},
        coordinator_tmp=paths["root"] / "coordinator-tmp",
        provider_state=adapter_type.PROVIDER_STATE,
    )


@pytest.mark.parametrize("kind", ["claude_cli", "codex_cli"])
def test_declared_resources_are_read_only_selected_by_their_own_configuration_and_nothing_else_is_visible(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str):
    paths = _fixture(tmp_path)
    before = sorted(str(path.relative_to(paths["root"])) for path in (paths["root"] / "host").rglob("*"))
    outcome = _scope(kind, paths, monkeypatch).execute(AgentExecutionRequest(
        Invocation("RUN-L2DEV", "H001", "INV-L2DEV"), "prompt", paths["repository"],
        ROUTING_RESULT_ENVELOPE_CONTRACT, 60, permitted_routes=("done",)))
    assert outcome.returncode == 0 and not outcome.timed_out, outcome.stderr
    facts = json.loads(outcome.stdout.strip().splitlines()[-1])
    # The work area: /tmp/s, empty at start, the agent_only build location inside it.
    assert facts["area"] == "/tmp/s" and facts["initial"] == []
    assert facts["env"] == {"FIXTURE_STORE": str(paths["store"]), "FIXTURE_OFFLINE": "true",
                            "FIXTURE_BUILD_DIR": "/tmp/s/build", "FIXTURE_TOOLCHAIN": None}
    assert facts["built"] == 2048
    # The toolchain is found on the composed PATH at its own path, and the
    # store-selecting configuration inside the read-only store is honoured.
    assert facts["tool"] == str(paths["toolchain"] / "bin" / "fixture-tool")
    assert facts["tool_output"] == "vendored package 1.0\n"
    # Writes into a read-only resource fail with EROFS.
    assert facts["writes"] == {target: errno.EROFS for target in facts["writes"]} and len(facts["writes"]) == 3
    # Undeclared host paths are absent; the symlink inside the store resolves
    # against the view, where its target does not exist.
    assert facts["absent"] and not any(facts["absent"].values()), facts["absent"]
    assert facts["escape_is_link"] is True and facts["escape"] == "FileNotFoundError"
    # Afterwards: the work area is gone and no resource changed.
    assert os.listdir(paths["areas"]) == []
    after = sorted(str(path.relative_to(paths["root"])) for path in (paths["root"] / "host").rglob("*"))
    assert after == before
    assert _git(paths["repository"], "status", "--porcelain", "--untracked-files=all") == ""
