"""The retrieval sidecar in the dispatch frame (slice CX4b of
FTR-WFC-CONTEXT-SCULPTING).

AC-CX4-2 through the real wiring, AC-CX4-4 and AC-CX4-6 (TX-21, TX-23,
TX-25) with the real ``operator._RetrievalScope`` -- alone and directly inside
the real ``operator._GitReadScope`` -- the real sidecar processes and relays,
real repositories, the real Git and the real ``bwrap``: fake providers that
speak MCP through the relays, in this process or as a provider executable
inside the agent view the real adapters build with the served root removed
from it; for gate integrity a whole Hop through ``slice4.run_real_one_hop``
with the trusted commit and evidence; the plan-time snapshot check.

The sidecars run the Runtime's installed package; here, where the package is
imported from the source tree, the tests add that tree to their composed
environments. Like the other real-``bwrap`` suites these need a host where
``bwrap`` can create a user namespace; the Coordinator's task check is their
authoritative execution.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from tests.integration.test_git_read_bwrap import build_reference, git
from tests.integration.test_git_read_dispatch import _credential, _gate_checkout
from tests.integration.test_git_read_server_process import StdioClient
from tests.support import phase, prepared_evidence, profile, route, run_for, simulated_observation
from tests.unit.test_git_read_server import CLAUDE_INITIALIZE, read_log
from workflow_coordinator import operator, retrieval, vertical
from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionOutcome, AgentExecutionRequest,
    ExecutionResultValidationError, Invocation,
)
from workflow_coordinator.claude_adapter import WFC_MCP_CONFIG, ClaudeCliAdapter, ClaudeCliError
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.execution_launcher import (
    classify_writable_scope, derive_boundary_grant, effective_context_view,
)
from workflow_coordinator.frontdoor.archive import collect_run_files
from workflow_coordinator.frontdoor.audit import _guard_raw_credentials
from workflow_coordinator.git_read_server import GitReadEndpoint
from workflow_coordinator.git_read_server import SOCKET_NAME as GIT_SOCKET_NAME
from workflow_coordinator.git_read_server import relay_argv as git_relay_argv
from workflow_coordinator.model import ContextView, RetrievableRoot, ViewDeclaration, ViewState
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.retrieval import TOOLS
from workflow_coordinator.retrieval_server import RELAY_NAME, SOCKET_NAME, RetrievalEndpoint, relay_argv
from workflow_coordinator.slice4 import checkout_state_root, register_checkout, run_real_one_hop

pytestmark = [
    pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING"),
    pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not available on this host"),
]

SOURCE = Path(operator.__file__).resolve().parents[1]
INVOCATION = Invocation("RUN-RT", "H001", "INV-RT")
TIMEOUT = 90.0
REASON = "inactive provenance"
# Content of ``docs/ü-notes.md`` in the reference repository: it is read
# through the sidecar and must never reach a record (CS-MD-12).
SECRET_TEXT = "世界"


@pytest.fixture(autouse=True)
def importable(monkeypatch: pytest.MonkeyPatch):
    """The sidecars import this source tree, as an installed Runtime imports
    its own package; nothing else of their environments changes."""
    monkeypatch.setattr(operator, "_RETRIEVAL_SIDECAR_ENVIRONMENT",
                        dict(operator._RETRIEVAL_SIDECAR_ENVIRONMENT, PYTHONPATH=str(SOURCE)))
    monkeypatch.setattr(operator, "_GIT_READ_SIDECAR_ENVIRONMENT",
                        dict(operator._GIT_READ_SIDECAR_ENVIRONMENT, PYTHONPATH=str(SOURCE)))


def _view(repo: Path, scope=("README.md",), declarations=None) -> ContextView:
    """The dispatch's effective view of ``docs`` declared retrievable, as the
    frame computes it."""
    declarations = declarations or (ViewDeclaration("docs", ViewState.RETRIEVABLE, REASON),)
    return effective_context_view(
        phase="implement", declarations=declarations, repository=repo,
        scope_entries=classify_writable_scope(repo, scope, ()), boundary="bubblewrap", git_read_active=False,
        admission=False)


def _frame(tmp_path: Path) -> dict:
    fixture = build_reference(tmp_path)
    repo = fixture["repo"]
    state = tmp_path / "state"
    association = register_checkout(state, repo)
    run_root = checkout_state_root(state, association)
    channel = run_root / "provider-channel" / INVOCATION.invocation_id
    channel.mkdir(parents=True)
    workflow = profile({"implement": phase({"done": route("complete")})})
    run = replace(run_for(workflow), run_id=INVOCATION.run_id, repository="fixture-repo",
                  baseline_head=fixture["baseline"], current_head=fixture["head"])
    return {**fixture, "state": state, "association": association, "run_root": run_root, "channel": channel,
            "run": run, "log": run_root / operator.RETRIEVAL_LOG, "git_log": run_root / operator.GIT_READ_LOG,
            "view": _view(repo)}


def _scope(frame: dict, adapter, *, adapter_kind: str = "claude_cli", view: ContextView | None = None):
    return operator._RetrievalScope(
        adapter, adapter_kind=adapter_kind, phase="implement", run=frame["run"],
        association=frame["association"], state_root=frame["state"], repository=frame["repo"],
        run_root=frame["run_root"], channel=frame["channel"], view=view or frame["view"],
    )


def _git_scope(frame: dict, adapter, *, adapter_kind: str = "claude_cli"):
    return operator._GitReadScope(
        adapter, adapter_kind=adapter_kind, phase="implement", run=frame["run"],
        association=frame["association"], state_root=frame["state"], repository=frame["repo"],
        run_root=frame["run_root"], channel=frame["channel"],
    )


def _request(repository: Path) -> AgentExecutionRequest:
    return AgentExecutionRequest(INVOCATION, "prompt", repository, ROUTING_RESULT_ENVELOPE_CONTRACT, TIMEOUT,
                                 permitted_routes=("done",))


def _lines(path: Path) -> list[dict]:
    return [line for line in read_log(path) if line["invocation"] == INVOCATION.invocation_id]


def _kinds(path: Path) -> list[str]:
    return [line["kind"] for line in _lines(path)]


def _stop_line(path: Path) -> dict:
    [stop] = [line for line in _lines(path) if line["kind"] == "stop"]
    return stop


RETRIEVAL_CALLS = (
    {"name": "context"},
    {"name": "search", "arguments": {"query": "Guide"}},
    {"name": "read", "arguments": {"path": "docs/ü-notes.md"}},
)


@dataclass
class FakeProvider:
    """A provider in this process: through the real relays, on the host, it
    speaks MCP to each server named in ``servers`` as ``behaviour`` says,
    then 'exits' with ``returncode``."""

    channel: Path
    behaviour: str
    returncode: int = 0
    servers: tuple[str, ...] = ("retrieval",)
    answers: list = field(default_factory=list)
    seen: list = field(default_factory=list)

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        # The scopes have started the sidecars and written the relays already.
        self.seen.append({"relay": (self.channel / RELAY_NAME).is_file(),
                          "socket": (self.channel / SOCKET_NAME).is_socket(),
                          "git_socket": (self.channel / GIT_SOCKET_NAME).is_socket()})
        if self.behaviour == "raise":
            raise ClaudeCliError("fixture: refused before the provider started")
        if self.behaviour != "silent":
            for server in self.servers:
                argv = relay_argv(str(self.channel)) if server == "retrieval" else git_relay_argv(str(self.channel))
                relay = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                try:
                    self._speak(StdioClient(relay), server)
                finally:
                    relay.stdin.close()
                    relay.wait(TIMEOUT)
                    relay.stdout.close()
        return AgentExecutionOutcome(None, self.returncode, False, "fake stdout", "", ("fake diagnostic",))

    def _speak(self, client: StdioClient, server: str) -> None:
        assert client.request("initialize", CLAUDE_INITIALIZE)["result"]["protocolVersion"] == "2025-11-25"
        if self.behaviour == "initialize_only":
            return
        client.process.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        client.process.stdin.flush()
        listed = client.request("tools/list")["result"]["tools"]
        if server == "retrieval":
            assert [tool["name"] for tool in listed] == list(TOOLS)
            calls = RETRIEVAL_CALLS if self.behaviour == "calls" else ()
        else:
            calls = ({"name": "read_file", "arguments": {"path": "README.md"}},) if self.behaviour == "calls" else ()
        for arguments in calls:
            result = client.request("tools/call", arguments)["result"]
            self.answers.append((server, result["isError"], result["content"][0]["text"]))


# -- TX-23: lifecycle, ordering and the start verification --------------------------

def test_a_confirmed_server_with_calls_is_framed_and_stopped_and_records_no_content(tmp_path):
    frame = _frame(tmp_path)
    provider = FakeProvider(frame["channel"], "calls")
    outcome = _scope(frame, provider).execute(_request(frame["repo"]))
    assert outcome.returncode == 0
    assert [(server, error) for server, error, _ in provider.answers] == [("retrieval", False)] * 3
    assert provider.seen == [{"relay": True, "socket": True, "git_socket": False}]
    log = frame["log"]
    assert _kinds(log) == ["start", "snapshot", "connect", "initialize", "tools_listed", "call", "call", "call",
                           "exit", "stop"]
    start = _lines(log)[0]
    assert start == {
        "kind": "start", "run": "RUN-RT", "hop": "H001", "invocation": "INV-RT", "phase": "implement",
        "adapter": "claude_cli", "git_version": start["git_version"], "hop_base": frame["head"],
        "declarations": [{"path": "docs", "state": "retrievable", "reason": REASON}],
        "roots": [{"path": "docs", "excluded_in_view": [], "excluded_hidden": []}], "tools": list(TOOLS),
        "claude_profile": "git_read"}
    assert start["git_version"].split(".")[0].isdigit()
    assert _stop_line(log) == {"kind": "stop", "run": "RUN-RT", "hop": "H001", "invocation": "INV-RT",
                               "stopped": "graceful", "exit_status": 0, "connect": 1, "initialize": 1,
                               "tools_listed": 1, "calls": 3, "verification": "confirmed"}
    assert outcome.diagnostics == ("fake diagnostic", (
        "retrieval sidecar graceful (exit status 0): 1 connect, 1 initialize, 1 tools_listed, 3 call line(s); "
        "start verification: confirmed; sidecar record: exit"))
    # CS-MD-12: the search term is recorded, bounded; no answer content is.
    calls = [line for line in _lines(log) if line["kind"] == "call"]
    assert calls[1]["arguments"]["query"] == "Guide"
    for line, (_, _, text) in zip(calls, provider.answers):
        assert line["answer_sha256"] == hashlib.sha256(text.encode("utf-8")).hexdigest()
    read_answer = provider.answers[2][2]
    assert SECRET_TEXT in read_answer
    assert SECRET_TEXT not in json.dumps(read_log(log), ensure_ascii=False)
    # Stopped and cleaned: no socket name; the relay stays in the channel,
    # which is never reused and never archived. No Git read log exists.
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)
    assert (frame["channel"] / RELAY_NAME).is_file()
    assert not frame["git_log"].exists()


@pytest.mark.parametrize(("behaviour", "kinds"), [
    ("silent", ["start", "snapshot", "exit", "stop"]),
    ("initialize_only", ["start", "snapshot", "connect", "initialize", "exit", "stop"]),
])
def test_a_provider_exit_0_without_tools_listed_ends_the_hop_named(tmp_path, behaviour, kinds):
    frame = _frame(tmp_path)
    with pytest.raises(ExecutionResultValidationError) as caught:
        _scope(frame, FakeProvider(frame["channel"], behaviour)).execute(_request(frame["repo"]))
    assert str(caught.value).startswith("retrieval_not_initialized: the provider exited 0 without having listed")
    assert caught.value.outcome.diagnostics[-1].endswith(
        "start verification: retrieval_not_initialized; sidecar record: exit")
    assert _kinds(frame["log"]) == kinds
    assert _stop_line(frame["log"])["verification"] == operator.RETRIEVAL_NOT_INITIALIZED
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)


def test_a_provider_exit_1_without_connecting_takes_the_transport_failure_path(tmp_path):
    frame = _frame(tmp_path)
    outcome = _scope(frame, FakeProvider(frame["channel"], "silent", returncode=1)).execute(_request(frame["repo"]))
    assert (outcome.candidate_result, outcome.returncode, outcome.stdout) == (None, 1, "fake stdout")
    assert outcome.diagnostics[1].endswith("start verification: not_confirmed; sidecar record: exit")
    assert _stop_line(frame["log"])["verification"] == "not_confirmed"


def test_an_adapter_that_raises_keeps_its_own_exception(tmp_path):
    frame = _frame(tmp_path)
    with pytest.raises(ClaudeCliError, match="fixture: refused before the provider started"):
        _scope(frame, FakeProvider(frame["channel"], "raise")).execute(_request(frame["repo"]))
    assert _kinds(frame["log"]) == ["start", "snapshot", "exit", "stop"]
    assert _stop_line(frame["log"])["verification"] == "adapter_raised"
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)


@pytest.mark.parametrize(("change", "reason"), [
    # The start check of the reused Git read core (G-0): HEAD is not the Hop base.
    ("hop_base", "head_mismatch"),
    # A served root absent at the Hop base: the snapshot refuses the grant.
    ("absent_root", "invalid_grant"),
])
def test_a_sidecar_that_cannot_start_refuses_as_not_started(tmp_path, change, reason):
    frame = _frame(tmp_path)
    view = frame["view"]
    if change == "hop_base":
        frame["run"] = replace(frame["run"], current_head=frame["second"])
    else:
        view = dataclasses.replace(view, retrievable=(RetrievableRoot("no-such-directory"),))
    provider = FakeProvider(frame["channel"], "calls")
    with pytest.raises(operator.RetrievalSetupError, match=f"did not become ready.*{reason}") as caught:
        _scope(frame, provider, view=view).execute(_request(frame["repo"]))
    assert isinstance(caught.value, operator.ExecutionNotStartedError)
    assert provider.seen == []
    assert _kinds(frame["log"]) == ["start", "fatal", "stop"]
    assert _stop_line(frame["log"])["verification"] == "not_started"
    assert not os.path.lexists(frame["channel"] / SOCKET_NAME)


def test_an_unmet_prerequisite_refuses_before_anything_is_created(tmp_path, monkeypatch):
    frame = _frame(tmp_path)
    monkeypatch.setattr(operator, "_host_git_version", lambda: "git version 2.44.0")
    provider = FakeProvider(frame["channel"], "calls")
    with pytest.raises(operator.RetrievalSetupError, match="the retrieval capability is declared active.*git_too_old"):
        _scope(frame, provider).execute(_request(frame["repo"]))
    assert provider.seen == [] and not frame["log"].exists() and os.listdir(frame["channel"]) == []


def test_a_relay_that_cannot_be_written_refuses_as_not_started(tmp_path):
    frame = _frame(tmp_path)
    (frame["channel"] / RELAY_NAME).write_text("left in the way")
    provider = FakeProvider(frame["channel"], "calls")
    with pytest.raises(operator.RetrievalSetupError, match="the relay could not be written"):
        _scope(frame, provider).execute(_request(frame["repo"]))
    assert provider.seen == []
    assert _kinds(frame["log"]) == ["start", "snapshot", "exit", "stop"]
    assert _stop_line(frame["log"])["verification"] == "not_started"


# -- both sidecars in one invocation ----------------------------------------------------

def test_both_sidecars_serve_one_invocation_and_each_is_framed_and_stopped(tmp_path):
    frame = _frame(tmp_path)
    provider = FakeProvider(frame["channel"], "calls", servers=("git_read", "retrieval"))
    outcome = _git_scope(frame, _scope(frame, provider)).execute(_request(frame["repo"]))
    assert outcome.returncode == 0
    assert [(server, error) for server, error, _ in provider.answers] == [
        ("git_read", False), ("retrieval", False), ("retrieval", False), ("retrieval", False)]
    assert provider.seen == [{"relay": True, "socket": True, "git_socket": True}]
    assert _kinds(frame["git_log"]) == ["start", "connect", "initialize", "tools_listed", "call", "exit", "stop"]
    assert _kinds(frame["log"])[-2:] == ["exit", "stop"]
    assert _stop_line(frame["git_log"])["verification"] == _stop_line(frame["log"])["verification"] == "confirmed"
    # The inner scope's line first, then the outer one's.
    assert [line.split(" sidecar")[0] for line in outcome.diagnostics[1:]] == ["retrieval", "git_read"]
    for name in (SOCKET_NAME, GIT_SOCKET_NAME):
        assert not os.path.lexists(frame["channel"] / name)


def test_one_of_two_sidecars_failing_to_start_ends_the_hop_with_its_own_named_error(tmp_path):
    frame = _frame(tmp_path)
    view = dataclasses.replace(frame["view"], retrievable=(RetrievableRoot("no-such-directory"),))
    provider = FakeProvider(frame["channel"], "calls", servers=("git_read", "retrieval"))
    with pytest.raises(operator.RetrievalSetupError, match="did not become ready.*invalid_grant"):
        _git_scope(frame, _scope(frame, provider, view=view)).execute(_request(frame["repo"]))
    assert provider.seen == []
    assert _stop_line(frame["log"])["verification"] == "not_started"
    # The outer Git read scope stopped its own sidecar and recorded why.
    assert _kinds(frame["git_log"]) == ["start", "exit", "stop"]
    assert _stop_line(frame["git_log"])["verification"] == "adapter_raised"


# -- TX-25: the real record is archived and passes the privacy guard -------------------

def test_the_real_call_log_is_archived_without_the_channel_files(tmp_path):
    frame = _frame(tmp_path)
    _scope(frame, FakeProvider(frame["channel"], "calls")).execute(_request(frame["repo"]))
    copied: list[dict] = []
    collect_run_files(frame["state"], tmp_path / "attempt", copied)
    paths = {entry["path"] for entry in copied}
    relative = f"run/checkouts/{frame['association'].checkout_id}/{operator.RETRIEVAL_LOG}"
    assert relative in paths
    assert (tmp_path / "attempt" / relative).read_bytes() == frame["log"].read_bytes()
    assert not any(name in path for path in paths for name in (SOCKET_NAME, RELAY_NAME, WFC_MCP_CONFIG))
    _guard_raw_credentials(tmp_path / "attempt", paths)


# -- AC-CX4-2: the real adapters register both relays inside the agent view ------------

FAKE_PROVIDER = r'''#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys
PLAN = json.loads(%r)
args = sys.argv[1:]
if args and args[-1] == "-":
    sys.stdin.read()
report = {"profile": [item for item in args if item in ("--safe-mode", "--disable-slash-commands")],
          "mcp_config": [item.split("=", 1)[0] for item in args if item.startswith("--mcp-config")],
          "listing": sorted(os.listdir("docs")) if os.path.isdir("docs") else None, "servers": {}}
commands = {}
for item in args:
    if item.startswith("--mcp-config="):
        for name, server in json.loads(pathlib.Path(item.split("=", 1)[1]).read_text())["mcpServers"].items():
            commands[name] = [server["command"], *server["args"]]
codex = {}
for index, item in enumerate(args[:-1]):
    if item == "-c" and args[index + 1].startswith("mcp_servers."):
        key, value = args[index + 1][len("mcp_servers."):].split("=", 1)
        name, _, setting = key.partition(".")
        codex.setdefault(name, {})[setting] = json.loads(value)
for name, settings in codex.items():
    commands[name] = [settings["command"], *settings["args"]]
CALLS = {"wfc_git": {"name": "read_file", "arguments": {"path": "README.md"}},
         "wfc_retrieval": {"name": "read", "arguments": {"path": "docs/guide.md"}}}
for name in sorted(commands):
    process = subprocess.Popen(commands[name], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    def send(message):
        process.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        process.stdin.flush()
        return json.loads(process.stdout.readline()) if "id" in message else None
    initialized = send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "fake", "version": "1"}}})
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    listed = send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    called = send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": CALLS[name]})
    process.stdin.close()
    provenance = json.loads(called["result"]["content"][0]["text"])["provenance"]
    report["servers"][name] = {
        "version": initialized["result"]["protocolVersion"],
        "tools": len(listed["result"]["tools"]),
        "is_error": called["result"]["isError"],
        # Git read names the paths it read; retrieval its sources with blobs.
        "paths": provenance.get("paths") or [item["path"] for item in provenance.get("sources", [])],
        "settings": {key: codex.get(name, {}).get(key) for key in ("required", "startup_timeout_sec",
                                                                    "tool_timeout_sec")},
        "relay_exit": process.wait(timeout=30),
    }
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


@pytest.mark.parametrize("kind", ["claude_cli", "codex_cli"])
@pytest.mark.parametrize("with_git", [False, True])
def test_the_real_adapters_register_the_relays_in_the_agent_view(tmp_path, kind, with_git):
    """The endpoints are the adapters' one switch: the provider inside the
    real ``bwrap`` view, in which ``docs`` is non-visible, finds each server
    through its registration -- one shared MCP file for Claude, one block per
    server for Codex -- starts its relay and reaches its sidecar."""
    frame = _frame(tmp_path)
    channel = frame["channel"]
    executable = _fake_provider(channel, {})
    codex = kind == "codex_cli"
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=frame["repo"], authorized_scope=("README.md",), provider_channel=channel,
        provider_channel_writable=codex, authentication_path=_credential(tmp_path), context_view=frame["view"],
    )
    assert grant.non_visible_repository_paths == ("docs",)
    adapter_type = CodexCliAdapter if codex else ClaudeCliAdapter
    adapter = adapter_type(channel, model="m", reasoning_effort="high", executable=str(executable), boundary=grant,
                           git_read=GitReadEndpoint(str(channel)) if with_git else None,
                           retrieval=RetrievalEndpoint(str(channel)))
    scope = _scope(frame, adapter, adapter_kind=kind)
    if with_git:
        scope = _git_scope(frame, scope, adapter_kind=kind)
    outcome = scope.execute(_request(frame["repo"]))
    assert outcome.returncode == 0, outcome.stderr
    report = json.loads(outcome.stdout.strip().splitlines()[-1])
    # The served root is out of the filesystem view; its content is served.
    assert report["listing"] == []
    expected = {"wfc_retrieval": ["docs/guide.md"], **({"wfc_git": ["README.md"]} if with_git else {})}
    assert {name: server["paths"] for name, server in report["servers"].items()} == expected
    for name, server in report["servers"].items():
        assert (server["version"], server["is_error"], server["relay_exit"]) == ("2025-11-25", False, 0)
        assert server["tools"] == (len(TOOLS) if name == "wfc_retrieval" else 8)
    if codex:
        assert report["profile"] == [] and report["mcp_config"] == []
        assert report["servers"]["wfc_retrieval"]["settings"] == {
            "required": True, "startup_timeout_sec": 20, "tool_timeout_sec": 40}
    else:
        assert report["profile"] == ["--disable-slash-commands"] and report["mcp_config"] == ["--mcp-config"]
    assert _stop_line(frame["log"])["verification"] == "confirmed" and _stop_line(frame["log"])["calls"] == 1
    if with_git:
        assert _stop_line(frame["git_log"])["verification"] == "confirmed"


# -- AC-CX4-4: gate integrity ----------------------------------------------------------------

class _Runner:
    """Trusted evidence, recording whether every stop line is in its call
    log when each command starts."""

    def __init__(self, logs: tuple[Path, ...]) -> None:
        self.logs = logs
        self.seen: list[bool] = []

    def observe(self, command):
        self.seen.append(all(log.exists() and '"kind":"stop"' in log.read_text() for log in self.logs))
        return simulated_observation(command)


@pytest.mark.parametrize("capabilities", [("retrieval",), ("git_read", "retrieval")])
def test_both_scopes_stop_and_record_before_the_trusted_commit_and_evidence(tmp_path, monkeypatch, capabilities):
    """A Worker with a retrievable ``docs`` that edits a visible file and
    creates a new file inside the retrievable directory (A2): the Hop
    completes with exactly the authorized paths committed, no ignored-state
    anomaly, and every active sidecar stopped and recorded before the
    trusted commit and the first evidence command."""
    checkout = _gate_checkout(tmp_path)
    monkeypatch.setattr(operator, "_RETRIEVAL_SIDECAR_ENVIRONMENT",
                        dict(operator._RETRIEVAL_SIDECAR_ENVIRONMENT, PYTHONPATH=str(checkout / "src")))
    monkeypatch.setattr(operator, "_GIT_READ_SIDECAR_ENVIRONMENT",
                        dict(operator._GIT_READ_SIDECAR_ENVIRONMENT, PYTHONPATH=str(checkout / "src")))
    head = git(checkout, "rev-parse", "HEAD")
    scope = ("src", "README.md", "docs/created.md")
    state = tmp_path / "state"
    association = register_checkout(state, checkout)
    run_root = checkout_state_root(state, association)
    logs = {"retrieval": run_root / operator.RETRIEVAL_LOG, "git_read": run_root / operator.GIT_READ_LOG}
    active = tuple(logs[name] for name in capabilities)
    channel = tmp_path / "channel"
    channel.mkdir()
    view = _view(checkout, scope=scope)
    assert view.retrievable == (RetrievableRoot("docs", ("docs/created.md",)),)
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
        provider_channel_writable=False, authentication_path=_credential(tmp_path), context_view=view,
    )
    assert tuple(grant.creatable_repository_paths) == ("docs/created.md",)
    assert grant.non_visible_repository_paths == ("docs",)
    workflow = profile({"implement": replace(phase({"done": route("complete")}, role="worker"),
                                             authorized_scope=scope, evidence=("tests",))})
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    adapter = ClaudeCliAdapter(channel, model="m", reasoning_effort="high", executable=str(executable),
                               boundary=grant, retrieval=RetrievalEndpoint(str(channel)),
                               git_read=GitReadEndpoint(str(channel)) if "git_read" in capabilities else None)
    committed: list[bool] = []
    original = vertical.trusted_commit

    def observed_commit(*args, **kwargs):
        committed.append(all(log.exists() and '"kind":"stop"' in log.read_text() for log in active))
        return original(*args, **kwargs)

    monkeypatch.setattr(vertical, "trusted_commit", observed_commit)
    common = dict(phase="implement", run=run, association=association, state_root=state, repository=checkout,
                  run_root=run_root, channel=channel)
    adapter = operator._RetrievalScope(adapter, adapter_kind="claude_cli", view=view, **common)
    if "git_read" in capabilities:
        adapter = operator._GitReadScope(adapter, adapter_kind="claude_cli", **common)
    runner = _Runner(active)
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
    assert committed == [True] and runner.seen == [True]
    report = json.loads(json.loads(hop.outcome.stdout)["structured_output"]["result"]["summary"])
    # Inside the view the retrievable directory listed nothing; its content
    # was served from the Hop base.
    assert report["listing"] == []
    assert report["servers"]["wfc_retrieval"]["paths"] == ["docs/guide.md"]
    for log in active:
        assert [(line["verification"], line["calls"]) for line in read_log(log) if line["kind"] == "stop"] == [
            ("confirmed", 1)]


# -- TX-24: the plan-time snapshot check through the real runner -------------------------

def test_the_plan_time_snapshot_check_builds_through_the_confined_runner(tmp_path, monkeypatch):
    fixture = build_reference(tmp_path)
    repo = fixture["repo"]
    status = git(repo, "status", "--porcelain", "--untracked-files=all", "--ignored")
    view = _view(repo)
    assert operator.retrieval_snapshot_refusal(repo, view) is None
    assert operator.retrieval_snapshot_refusal(repo, ContextView("implement")) is None
    absent = dataclasses.replace(view, retrievable=(RetrievableRoot("no-such-directory"),))
    assert operator.retrieval_snapshot_refusal(repo, absent).startswith(
        "invalid_grant: the served root no-such-directory is absent at the Hop base")
    monkeypatch.setattr(retrieval, "LIMITS", dataclasses.replace(retrieval.LIMITS, snapshot_entries=1))
    assert operator.retrieval_snapshot_refusal(repo, view).startswith(
        "snapshot_too_large: the served roots hold more than 1 entries")
    # Nothing was written into the checkout.
    assert git(repo, "status", "--porcelain", "--untracked-files=all", "--ignored") == status
