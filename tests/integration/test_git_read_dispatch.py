"""The Git read sidecar in the dispatch frame (S3 of FTR-WFC-GIT-READ-MCP-SIDECAR).

TW-3, TW-6 and TW-7 with the real ``operator._GitReadScope``, the real
sidecar process, the real relay, real repositories, the real Git and the
real ``bwrap``: fake providers that speak MCP through the relay -- in this
process, or as a provider executable inside the agent view the real
adapters build -- and, for gate integrity, a whole Hop through
``slice4.run_real_one_hop`` with the trusted commit and evidence.

The sidecar runs the Runtime's installed package; here, where the package is
imported from the source tree, the tests add that tree to the sidecar's
composed environment (``operator._GIT_READ_SIDECAR_ENVIRONMENT``).

This implementing Hop's sandbox could neither create ``AF_UNIX`` sockets nor
start ``bwrap``; these tests are authoritative under the Coordinator's
task-check.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from tests.integration.test_git_read_bwrap import build_reference, git
from tests.integration.test_git_read_server_process import StdioClient
from tests.support import phase, prepared_evidence, profile, route, run_for, simulated_observation
from tests.unit.test_git_read_server import CLAUDE_INITIALIZE, read_log
from workflow_coordinator import operator, vertical
from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionOutcome, AgentExecutionRequest,
    ExecutionResultValidationError, Invocation,
)
from workflow_coordinator.claude_adapter import ClaudeCliAdapter, ClaudeCliError
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.execution_launcher import derive_boundary_grant
from workflow_coordinator.frontdoor.archive import collect_run_files
from workflow_coordinator.frontdoor.audit import _guard_raw_credentials
from workflow_coordinator.git_read import LIMITS, TOOLS
from workflow_coordinator.git_read_server import RELAY_NAME, SOCKET_NAME, GitReadEndpoint, relay_argv
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.slice4 import checkout_state_root, register_checkout, run_real_one_hop, validate_checkout

pytestmark = [
    pytest.mark.ftr("FTR-WFC-GIT-READ-MCP-SIDECAR"),
    pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host"),
]

SOURCE = Path(operator.__file__).resolve().parents[1]
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
INVOCATION = Invocation("RUN-GR", "H001", "INV-GR")
TIMEOUT = 60.0


@pytest.fixture(autouse=True)
def importable(monkeypatch: pytest.MonkeyPatch):
    """The sidecar imports this source tree, as an installed Runtime imports
    its own package; nothing else of its environment changes."""
    monkeypatch.setattr(operator, "_GIT_READ_SIDECAR_ENVIRONMENT",
                        dict(operator._GIT_READ_SIDECAR_ENVIRONMENT, PYTHONPATH=str(SOURCE)))


def _frame(tmp_path: Path, *, hop_base: str | None = None) -> dict:
    """A real repository, its registered checkout, the Run root and a fresh
    channel, and the Run as the dispatch frame holds it."""
    fixture = build_reference(tmp_path)
    repo = fixture["repo"]
    state = tmp_path / "state"
    association = register_checkout(state, repo)
    run_root = checkout_state_root(state, association)
    channel = run_root / "provider-channel" / INVOCATION.invocation_id
    channel.mkdir(parents=True)
    workflow = profile({"implement": phase({"done": route("complete")})})
    run = replace(run_for(workflow), run_id=INVOCATION.run_id, repository="fixture-repo",
                  baseline_head=fixture["baseline"], current_head=hop_base or fixture["head"])
    return {**fixture, "state": state, "association": association, "run_root": run_root, "channel": channel,
            "run": run, "log": run_root / operator.GIT_READ_LOG}


def _scope(frame: dict, adapter, *, adapter_kind: str = "claude_cli") -> operator._GitReadScope:
    return operator._GitReadScope(
        adapter, adapter_kind=adapter_kind, phase="implement", run=frame["run"],
        association=frame["association"], state_root=frame["state"], repository=frame["repo"],
        run_root=frame["run_root"], channel=frame["channel"],
    )


def _request(repository: Path, invocation: Invocation = INVOCATION) -> AgentExecutionRequest:
    return AgentExecutionRequest(invocation, "prompt", repository, ROUTING_RESULT_ENVELOPE_CONTRACT, TIMEOUT,
                                 permitted_routes=("done",))


def _lines(frame: dict) -> list[dict]:
    return [line for line in read_log(frame["log"]) if line["invocation"] == INVOCATION.invocation_id]


def _kinds(frame: dict) -> list[str]:
    return [line["kind"] for line in _lines(frame)]


@dataclass
class FakeProvider:
    """A provider in this process: through the real relay, on the host, it
    speaks MCP as ``behaviour`` says, then 'exits' with ``returncode``."""

    channel: Path
    behaviour: str
    returncode: int = 0
    calls: list = field(default_factory=list)
    log: Path | None = None
    marker: Path | None = None
    seen: list = field(default_factory=list)

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        # The scope has started the sidecar and written the relay already.
        self.seen.append({"relay": (self.channel / RELAY_NAME).is_file(),
                          "socket": (self.channel / SOCKET_NAME).is_socket()})
        if self.behaviour == "raise":
            raise ClaudeCliError("fixture: refused before the provider started")
        if self.behaviour != "silent":
            relay = subprocess.Popen(relay_argv(str(self.channel)), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                self._speak(StdioClient(relay))
            finally:
                relay.stdin.close()
                relay.wait(TIMEOUT)
                relay.stdout.close()
        return AgentExecutionOutcome(None, self.returncode, False, "fake stdout", "", ("fake diagnostic",))

    def _speak(self, client: StdioClient) -> None:
        assert client.request("initialize", CLAUDE_INITIALIZE)["result"]["protocolVersion"] == "2025-11-25"
        if self.behaviour == "initialize_only":
            return
        client.process.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        client.process.stdin.flush()
        assert len(client.request("tools/list")["result"]["tools"]) == len(TOOLS)
        if self.behaviour == "bulk":
            # 32 paths of 512 bytes: exactly the path-byte cap of one call.
            paths = [f"{index:02d}" + "x" * 508 + "/p" for index in range(LIMITS.paths_per_call)]
            while self.log.stat().st_size <= 1024 * 1024:
                answer = client.request("tools/call", {"name": "log", "arguments": {"paths": paths, "max_count": 1}})
                self.calls.append(answer["result"]["isError"])
            return
        for arguments in ({"name": "context"}, {"name": "read_file", "arguments": {"path": "README.md"}},
                          {"name": "log", "arguments": {"max_count": 2}})[:{"list": 0}.get(self.behaviour, 3)]:
            self.calls.append(client.request("tools/call", arguments)["result"]["isError"])
        if self.behaviour == "calls_then_hang":
            self.marker.write_text("calls answered")
            time.sleep(300)


def _stop_line(frame: dict) -> dict:
    [stop] = [line for line in _lines(frame) if line["kind"] == "stop"]
    return stop


# -- TW-3: lifecycle, ordering and the start verification --------------------------

def test_a_confirmed_server_with_calls_passes_and_everything_is_framed_and_stopped(tmp_path):
    frame = _frame(tmp_path)
    provider = FakeProvider(frame["channel"], "calls")
    outcome = _scope(frame, provider).execute(_request(frame["repo"]))
    assert outcome.returncode == 0 and provider.calls == [False, False, False]
    # The relay and the listening socket existed when the provider started.
    assert provider.seen == [{"relay": True, "socket": True}]
    assert _kinds(frame) == ["start", "connect", "initialize", "tools_listed", "call", "call", "call", "exit",
                             "stop"]
    start = _lines(frame)[0]
    assert start == {"kind": "start", "run": "RUN-GR", "hop": "H001", "invocation": "INV-GR",
                     "phase": "implement", "adapter": "claude_cli", "git_version": start["git_version"],
                     "hop_base": frame["head"], "run_baseline": frame["baseline"], "tools": list(TOOLS),
                     "claude_profile": "git_read"}
    assert start["git_version"].split(".")[0].isdigit()
    assert _stop_line(frame) == {"kind": "stop", "run": "RUN-GR", "hop": "H001", "invocation": "INV-GR",
                                 "stopped": "graceful", "exit_status": 0, "connect": 1, "initialize": 1,
                                 "tools_listed": 1, "calls": 3, "verification": "confirmed"}
    assert outcome.diagnostics[:-1] == ("fake diagnostic",)
    assert outcome.diagnostics[-1] == ("git_read sidecar graceful (exit status 0): 1 connect, 1 initialize, "
                                       "1 tools_listed, 3 call line(s); start verification: confirmed; "
                                       "sidecar record: exit")
    # Stopped and cleaned: no socket name; the relay stays in the channel,
    # which is never reused and never archived.
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)
    assert (frame["channel"] / RELAY_NAME).is_file()


def test_a_confirmed_server_without_calls_passes(tmp_path):
    frame = _frame(tmp_path)
    outcome = _scope(frame, FakeProvider(frame["channel"], "list")).execute(_request(frame["repo"]))
    assert outcome.returncode == 0
    assert _kinds(frame) == ["start", "connect", "initialize", "tools_listed", "exit", "stop"]
    assert _stop_line(frame)["verification"] == "confirmed"


@pytest.mark.parametrize(("behaviour", "kinds"), [
    ("silent", ["start", "exit", "stop"]),
    # The rejected-version and post-answer timeout shape: the client got the
    # sidecar's answer and left without listing the tools.
    ("initialize_only", ["start", "connect", "initialize", "exit", "stop"]),
])
def test_a_provider_exit_0_without_tools_listed_ends_the_hop_named(tmp_path, behaviour, kinds):
    frame = _frame(tmp_path)
    with pytest.raises(ExecutionResultValidationError) as caught:
        _scope(frame, FakeProvider(frame["channel"], behaviour)).execute(_request(frame["repo"]))
    assert str(caught.value).startswith("git_read_not_initialized: the provider exited 0 without having listed")
    assert caught.value.outcome.returncode == 0
    assert caught.value.outcome.diagnostics[-1].endswith(
        "start verification: git_read_not_initialized; sidecar record: exit")
    assert _kinds(frame) == kinds
    assert _stop_line(frame)["verification"] == "git_read_not_initialized"
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)


def test_a_provider_exit_1_without_connecting_takes_the_transport_failure_path(tmp_path):
    """The Codex ``required=true`` shape: the outcome is returned with the
    diagnostic added and nothing else changed; the existing transport-failure
    path (``vertical.run_one_hop``) refuses it."""
    frame = _frame(tmp_path)
    outcome = _scope(frame, FakeProvider(frame["channel"], "silent", returncode=1)).execute(_request(frame["repo"]))
    assert (outcome.candidate_result, outcome.returncode, outcome.timed_out, outcome.stdout) == (
        None, 1, False, "fake stdout")
    assert outcome.diagnostics[0] == "fake diagnostic"
    assert outcome.diagnostics[1].endswith("start verification: not_confirmed; sidecar record: exit")
    assert _stop_line(frame)["verification"] == "not_confirmed"


def test_an_adapter_that_raises_before_the_provider_starts_keeps_its_own_exception(tmp_path):
    frame = _frame(tmp_path)
    with pytest.raises(ClaudeCliError, match="fixture: refused before the provider started"):
        _scope(frame, FakeProvider(frame["channel"], "raise")).execute(_request(frame["repo"]))
    assert _kinds(frame) == ["start", "exit", "stop"]
    assert _stop_line(frame)["verification"] == "adapter_raised"
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)


def test_a_sidecar_that_cannot_start_refuses_as_not_started(tmp_path):
    """The sidecar's own start check (the worktree's HEAD is not the Hop
    base): no provider runs, the reason is named, the record is framed."""
    frame = _frame(tmp_path)
    frame["run"] = replace(frame["run"], current_head=frame["second"])
    provider = FakeProvider(frame["channel"], "calls")
    with pytest.raises(operator.GitReadSetupError, match="did not become ready.*head_mismatch") as caught:
        _scope(frame, provider).execute(_request(frame["repo"]))
    assert isinstance(caught.value, operator.ExecutionNotStartedError)
    assert provider.seen == []
    assert _kinds(frame) == ["start", "fatal", "stop"]
    assert _stop_line(frame)["verification"] == "not_started"
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)


def test_an_unmet_prerequisite_refuses_before_anything_is_created(tmp_path, monkeypatch):
    frame = _frame(tmp_path)
    monkeypatch.setattr(operator, "_host_git_version", lambda: "git version 2.44.0")
    provider = FakeProvider(frame["channel"], "calls")
    with pytest.raises(operator.GitReadSetupError, match="git_too_old"):
        _scope(frame, provider).execute(_request(frame["repo"]))
    assert provider.seen == [] and not frame["log"].exists() and os.listdir(frame["channel"]) == []


def test_a_relay_that_cannot_be_written_refuses_as_not_started(tmp_path):
    frame = _frame(tmp_path)
    (frame["channel"] / RELAY_NAME).write_text("left in the way")
    provider = FakeProvider(frame["channel"], "calls")
    with pytest.raises(operator.GitReadSetupError, match="the relay could not be written"):
        _scope(frame, provider).execute(_request(frame["repo"]))
    assert provider.seen == []
    assert _kinds(frame) == ["start", "exit", "stop"]
    assert _stop_line(frame)["verification"] == "not_started"
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)


def test_each_invocation_gets_its_own_sidecar_and_one_framed_record(tmp_path):
    frame = _frame(tmp_path)
    first = _scope(frame, FakeProvider(frame["channel"], "calls"))
    first.execute(_request(frame["repo"]))
    second_invocation = Invocation("RUN-GR", "H002", "INV-GR-2")
    channel = frame["run_root"] / "provider-channel" / second_invocation.invocation_id
    channel.mkdir()
    second = operator._GitReadScope(
        FakeProvider(channel, "list"), adapter_kind="codex_cli", phase="implement", run=frame["run"],
        association=frame["association"], state_root=frame["state"], repository=frame["repo"],
        run_root=frame["run_root"], channel=channel)
    second.execute(_request(frame["repo"], second_invocation))
    lines = read_log(frame["log"])
    assert [(line["invocation"], line["kind"]) for line in lines if line["kind"] in ("start", "stop")] == [
        ("INV-GR", "start"), ("INV-GR", "stop"), ("INV-GR-2", "start"), ("INV-GR-2", "stop")]
    starts = [line for line in lines if line["kind"] == "start"]
    assert "claude_profile" in starts[0] and "claude_profile" not in starts[1]
    assert [line["calls"] for line in lines if line["kind"] == "stop"] == [3, 0]


def test_more_than_a_mebibyte_of_call_log_while_blocked_in_the_adapter_call(tmp_path):
    """The scope reads no pipe of the sidecar after ``ready``: more than
    1 MiB of call log is written while it is blocked in the adapter call,
    and every call is answered."""
    frame = _frame(tmp_path)
    provider = FakeProvider(frame["channel"], "bulk", log=frame["log"])
    outcome = _scope(frame, provider).execute(_request(frame["repo"]))
    assert outcome.returncode == 0
    assert len(provider.calls) > 60 and not any(provider.calls)
    assert frame["log"].stat().st_size > 1024 * 1024
    stop = _stop_line(frame)
    assert (stop["calls"], stop["stopped"], stop["verification"]) == (len(provider.calls), "graceful", "confirmed")


ENGINE = '''\
import json, sys
sys.path[:0] = json.loads(sys.argv[1])
from tests.integration.test_git_read_dispatch import run_engine
run_engine(json.loads(sys.argv[2]))
'''


def run_engine(values: dict) -> None:
    """A Coordinator process for the kill test: the real scope around a
    provider that makes three calls and then hangs."""
    operator._GIT_READ_SIDECAR_ENVIRONMENT = dict(operator._GIT_READ_SIDECAR_ENVIRONMENT, PYTHONPATH=values["source"])
    repo, state = Path(values["repo"]), Path(values["state"])
    association = validate_checkout(state, repo)
    workflow = profile({"implement": phase({"done": route("complete")})})
    run = replace(run_for(workflow), run_id=INVOCATION.run_id, repository="fixture-repo",
                  baseline_head=values["baseline"], current_head=values["head"])
    channel = Path(values["channel"])
    provider = FakeProvider(channel, "calls_then_hang", marker=Path(values["marker"]))
    operator._GitReadScope(
        provider, adapter_kind="claude_cli", phase="implement", run=run, association=association, state_root=state,
        repository=repo, run_root=checkout_state_root(state, association), channel=channel,
    ).execute(_request(repo))


def test_a_killed_coordinator_leaves_the_call_lines_and_no_stop_line(tmp_path):
    frame = _frame(tmp_path)
    marker = tmp_path / "calls-answered"
    values = {"source": str(SOURCE), "repo": str(frame["repo"]), "state": str(frame["state"]),
              "baseline": frame["baseline"], "head": frame["head"], "channel": str(frame["channel"]),
              "marker": str(marker)}
    engine = subprocess.Popen(
        (sys.executable, "-B", "-c", ENGINE, json.dumps([str(SOURCE), str(REPOSITORY_ROOT)]), json.dumps(values)),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), start_new_session=True,
    )
    try:
        deadline = time.monotonic() + TIMEOUT
        while not marker.exists():
            assert engine.poll() is None, engine.communicate()
            assert time.monotonic() < deadline, "the fake provider never answered its calls"
            time.sleep(0.1)
    finally:
        engine.send_signal(signal.SIGKILL)
        engine.communicate()
    # The lifeline closed with the engine: the sidecar records `exit` and ends.
    deadline = time.monotonic() + 15
    while "exit" not in _kinds(frame):
        assert time.monotonic() < deadline, _kinds(frame)
        time.sleep(0.1)
    # The killed engine's relay, in its process group, ends with the sidecar;
    # end it regardless.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(engine.pid, signal.SIGKILL)
    assert _kinds(frame) == ["start", "connect", "initialize", "tools_listed", "call", "call", "call", "exit"]
    assert "stop" not in _kinds(frame)


# -- TW-6: the real record is archived and passes the privacy guard -------------------

def test_the_real_call_log_is_archived_without_the_channel_files(tmp_path):
    frame = _frame(tmp_path)
    _scope(frame, FakeProvider(frame["channel"], "calls")).execute(_request(frame["repo"]))
    run_dir = frame["state"]
    copied: list[dict] = []
    collect_run_files(run_dir, tmp_path / "attempt", copied)
    paths = {entry["path"] for entry in copied}
    relative = f"run/checkouts/{frame['association'].checkout_id}/{operator.GIT_READ_LOG}"
    assert relative in paths
    assert (tmp_path / "attempt" / relative).read_bytes() == frame["log"].read_bytes()
    assert not any(name in path for path in paths for name in (SOCKET_NAME, RELAY_NAME))
    _guard_raw_credentials(tmp_path / "attempt", paths)


# -- the real adapters: endpoint, registration and relay inside the agent view -------

FAKE_PROVIDER = r'''#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys
PLAN = json.loads(%r)
args = sys.argv[1:]
if args and args[-1] == "-":
    sys.stdin.read()
report = {"profile": [item for item in args if item in ("--safe-mode", "--disable-slash-commands")],
          "environment": {name: os.environ.get(name) for name in
                          ("CLAUDE_CODE_DISABLE_CLAUDE_MDS", "CLAUDE_CODE_DISABLE_AUTO_MEMORY")},
          "answers": None}
command = None
for item in args:
    if item.startswith("--mcp-config="):
        server = json.loads(pathlib.Path(item.split("=", 1)[1]).read_text())["mcpServers"]["wfc_git"]
        command = [server["command"], *server["args"]]
codex = {}
for index, item in enumerate(args[:-1]):
    if item == "-c" and args[index + 1].startswith("mcp_servers.wfc_git."):
        key, value = args[index + 1][len("mcp_servers.wfc_git."):].split("=", 1)
        codex[key] = json.loads(value)
if codex:
    command = [codex["command"], *codex["args"]]
    report["codex"] = {key: codex[key] for key in ("enabled_tools", "required", "startup_timeout_sec",
                                                   "tool_timeout_sec")}
if command is not None:
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    def send(message):
        process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        process.stdin.flush()
        return json.loads(process.stdout.readline()) if "id" in message else None
    initialized = send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "fake", "version": "1"}}})
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    listed = send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    called = send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
        "name": "read_file", "arguments": {"path": "README.md"}}})
    # Compact: the provider's standard output is bounded by the adapter.
    report["answers"] = {
        "version": initialized["result"]["protocolVersion"],
        "tools": [tool["name"] for tool in listed["result"]["tools"]],
        "is_error": called["result"]["isError"],
        "paths": json.loads(called["result"]["content"][0]["text"])["provenance"]["paths"],
    }
    process.stdin.close()
    report["relay_exit"] = process.wait(timeout=30)
repo = pathlib.Path.cwd()
for relative, text in PLAN.get("writes", {}).items():
    (repo / relative).write_text(text)
result = PLAN.get("result")
if result is None:
    print(json.dumps(report))
else:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "structured_output": {
        "schema_version": 1, "run_id": PLAN["run_id"], "hop_id": "H001", "invocation_id": PLAN["invocation_id"],
        "result": dict(result, summary=json.dumps(report, sort_keys=True))}}))
'''


def _fake_provider(directory: Path, plan: dict) -> Path:
    executable = directory / "fake-provider.py"
    executable.write_text(FAKE_PROVIDER % json.dumps(plan))
    executable.chmod(0o755)
    return executable


def _credential(tmp_path: Path) -> Path:
    credential = tmp_path / "credential" / "auth.json"
    credential.parent.mkdir()
    credential.write_text('{"fixture": true}\n')
    return credential


def _check_answers(report: dict) -> None:
    assert report["answers"] == {"version": "2025-11-25", "tools": list(TOOLS), "is_error": False,
                                 "paths": ["README.md"]}
    assert report["relay_exit"] == 0


@pytest.mark.parametrize("kind", ["claude_cli", "codex_cli"])
def test_the_real_adapters_register_the_relay_in_the_agent_view(tmp_path, kind):
    """The endpoint is the adapters' one switch: the provider inside the real
    ``bwrap`` view finds the server through its registration, starts the
    relay with the system interpreter and reaches the sidecar through the
    channel (read-only for Claude, writable for Codex)."""
    frame = _frame(tmp_path)
    channel = frame["channel"]
    executable = _fake_provider(channel, {})
    codex = kind == "codex_cli"
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=frame["repo"], authorized_scope=("README.md",), provider_channel=channel,
        provider_channel_writable=codex, authentication_path=_credential(tmp_path),
    )
    adapter_type = CodexCliAdapter if codex else ClaudeCliAdapter
    adapter = adapter_type(channel, model="m", reasoning_effort="high", executable=str(executable), boundary=grant,
                           git_read=GitReadEndpoint(str(channel)))
    outcome = _scope(frame, adapter, adapter_kind=kind).execute(_request(frame["repo"]))
    assert outcome.returncode == 0, outcome.stderr
    report = json.loads(outcome.stdout.strip().splitlines()[-1])
    _check_answers(report)
    if codex:
        assert report["codex"] == {"enabled_tools": list(TOOLS), "required": True, "startup_timeout_sec": 20,
                                   "tool_timeout_sec": 20}
        assert report["profile"] == [] and report["environment"] == {
            "CLAUDE_CODE_DISABLE_CLAUDE_MDS": None, "CLAUDE_CODE_DISABLE_AUTO_MEMORY": None}
    else:
        assert report["profile"] == ["--disable-slash-commands"]
        assert report["environment"] == {"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
    assert _stop_line(frame)["verification"] == "confirmed" and _stop_line(frame)["calls"] == 1


# -- TW-7: gate integrity ----------------------------------------------------------------

def _gate_checkout(root: Path) -> Path:
    """A consumer checkout that holds the Runtime package itself, with its
    bytecode ignored -- as WFC's own self-development checkout does -- so a
    bytecode file the sidecar wrote would be ignored state the D4 check sees."""
    checkout = root / "checkout"
    git(root, "init", "-q", "-b", "main", str(checkout))
    git(checkout, "config", "user.email", "fixture@example.invalid")
    git(checkout, "config", "user.name", "Fixture")
    shutil.copytree(SOURCE / "workflow_coordinator", checkout / "src" / "workflow_coordinator",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (checkout / ".gitignore").write_text("__pycache__/\n")
    (checkout / "README.md").write_text("version 0\n")
    (checkout / "docs").mkdir()
    (checkout / "docs" / "guide.md").write_text("= Guide\n")
    git(checkout, "add", "-A")
    git(checkout, "commit", "-q", "-m", "test: baseline")
    return checkout


class _Runner:
    """Trusted evidence, recording whether the stop line is in the call log
    when each command starts."""

    def __init__(self, log: Path) -> None:
        self.log = log
        self.seen: list[bool] = []

    def observe(self, command):
        self.seen.append(self.log.exists() and '"kind":"stop"' in self.log.read_text())
        return simulated_observation(command)


@pytest.mark.parametrize("capability", [True, False])
def test_trusted_commit_and_evidence_behave_as_without_the_capability(tmp_path, monkeypatch, capability):
    """With file and creation grants the launcher stages and a directory
    grant over the package the sidecar imports: the Hop completes with
    exactly the authorized paths committed, no ignored-state anomaly (no
    bytecode in ``src``), and -- with the capability -- the sidecar stopped
    and recorded before the trusted commit and the first evidence command."""
    checkout = _gate_checkout(tmp_path)
    monkeypatch.setattr(operator, "_GIT_READ_SIDECAR_ENVIRONMENT",
                        dict(operator._GIT_READ_SIDECAR_ENVIRONMENT, PYTHONPATH=str(checkout / "src")))
    head = git(checkout, "rev-parse", "HEAD")
    scope = ("src", "README.md", "docs/created.md")
    state = tmp_path / "state"
    association = register_checkout(state, checkout)
    run_root = checkout_state_root(state, association)
    log = run_root / operator.GIT_READ_LOG
    channel = tmp_path / "channel"
    channel.mkdir()
    result = {"schema_version": 1, "status": "completed", "requested_route": "done", "scope_changed": False,
              "requires_human": False, "escalation": None, "findings": [], "claimed_commits": [],
              "commit_intent": {"paths": ["README.md", "docs/created.md"],
                                "subject": "docs(workflow): WI-1 H001 gate integrity fixture"},
              "evidence_refs": [], "summary": ""}
    executable = _fake_provider(channel, {
        "writes": {"README.md": "version 1\n", "docs/created.md": "created\n"},
        "result": result, "run_id": "RUN-1", "invocation_id": "INV-1"})
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=checkout, authorized_scope=scope, provider_channel=channel,
        provider_channel_writable=False, authentication_path=_credential(tmp_path),
    )
    assert set(grant.writable_repository_paths) == {"src", "README.md"}
    assert tuple(grant.creatable_repository_paths) == ("docs/created.md",)
    workflow = profile({"implement": replace(phase({"done": route("complete")}, role="worker"),
                                             authorized_scope=scope, evidence=("tests",))})
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    adapter = ClaudeCliAdapter(channel, model="m", reasoning_effort="high", executable=str(executable),
                               boundary=grant)
    committed: list[bool] = []
    original = vertical.trusted_commit

    def observed_commit(*args, **kwargs):
        committed.append(log.exists() and '"kind":"stop"' in log.read_text())
        return original(*args, **kwargs)

    monkeypatch.setattr(vertical, "trusted_commit", observed_commit)
    if capability:
        adapter = operator._GitReadScope(
            replace(adapter, git_read=GitReadEndpoint(str(channel))), adapter_kind="claude_cli",
            phase="implement", run=run, association=association, state_root=state, repository=checkout,
            run_root=run_root, channel=channel)
    runner = _Runner(log)
    hop = run_real_one_hop(
        run, workflow, checkout, {name: PromptComponent(name, f"{name}.txt", "PIN", name)
                                  for name in ("worker", "testing", "independent_reviewer")},
        agent_operating_contract=load_agent_operating_contract(), state_root=state, association=association,
        task_payload="fixture", invocation_id="INV-1", persona="fixture persona", timeout_seconds=TIMEOUT,
        executable=str(executable), adapter=adapter, evidence_runner=runner,
        evidence_commands=prepared_evidence(checkout),
    )
    assert hop.reduction.run.status.value == "completed", (hop.run.stop_reason, hop.outcome and hop.outcome.stderr)
    assert hop.run.anomalies == ()
    assert sorted(git(checkout, "show", "--name-only", "--format=", "HEAD").splitlines()) == [
        "README.md", "docs/created.md"]
    assert git(checkout, "status", "--porcelain", "--untracked-files=all", "--ignored") == ""
    assert not list((checkout / "src").rglob("__pycache__"))
    assert committed == [capability] and runner.seen == [capability]
    report = json.loads(json.loads(hop.outcome.stdout)["structured_output"]["result"]["summary"])
    if capability:
        _check_answers(report)
        stop = [line for line in read_log(log) if line["kind"] == "stop"]
        assert [(line["verification"], line["calls"]) for line in stop] == [("confirmed", 1)]
    else:
        assert report["answers"] is None and not log.exists()
