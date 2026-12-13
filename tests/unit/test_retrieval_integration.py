"""WFC integration of the retrieval sidecar (slice CX4b of
FTR-WFC-CONTEXT-SCULPTING): G-3 to G-5 and the effective view's served roots.

Deterministic, without a provider, a sidecar process or a real ``bwrap``:

* the effective view: ``retrievable`` is accepted (the CX2 refusal
  ``retrievable_not_available`` is gone, every other refusal stays), its
  served roots and their exclusions, and a property test that the served set
  is exactly the RESEARCHABLE part of the view (design, ``computation``);
* TX-22 -- the launch vectors for none, Git only, retrieval only and both,
  per provider, compared with the unchanged launch goldens: the one MD-10 (a)
  variant for any WFC endpoint, ``git-read-mcp.json`` for Git only and
  ``wfc-mcp.json`` with one entry per active server otherwise, the union of
  the tools, and the Codex ``wfc_retrieval`` block after the unchanged Git
  block (CS-MD-10);
* TX-24 -- the three context lines, the plan display and its refusals;
* TX-25 -- the archive allow-list entry for ``retrieval.jsonl``.

The dispatch frame's wiring is ``test_retrieval_dispatch_frame.py``; the real
sidecar in the frame is ``tests/integration/test_retrieval_dispatch.py``.
"""
from __future__ import annotations

import json
import os
import random
import socket
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest

from tests.unit import test_consumer_compiler as compiler_tests
from tests.unit import test_launch_golden_baseline as golden
from tests.unit.test_context_view import _BUBBLEWRAP, _compiled
from tests.unit.test_git_read_integration import TOOL_NAMES as GIT_TOOL_NAMES
from tests.unit.test_git_read_integration import _context_run
from workflow_coordinator import operator
from workflow_coordinator.claude_adapter import GIT_READ_MCP_CONFIG, WFC_MCP_CONFIG, ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.frontdoor import plan as plan_module
from workflow_coordinator.frontdoor.archive import CHECKOUT_ALLOW, _plan_run_files, collect_run_files
from workflow_coordinator.frontdoor.audit import _guard_raw_credentials
from workflow_coordinator.git_read import TOOLS as GIT_TOOLS
from workflow_coordinator.git_read_server import GitReadEndpoint
from workflow_coordinator.git_read_server import RELAY_NAME as GIT_RELAY_NAME
from workflow_coordinator.model import (
    CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, HIDDEN_PATH_READABLE_THROUGH_GIT_READ, VIEW_DECLARATION_INSIDE_WRITE_GRANT,
    ContextView, ContextViewRefusal, RetrievableRoot, ViewDeclaration, ViewPathFact, ViewPathKind, ViewState,
    ViewWriteSet, effective_view,
)
from workflow_coordinator.operator import GitReadPrerequisiteError
from workflow_coordinator.resource_plan import BASE_ENVIRONMENT_NAMES, CLAUDE_GIT_READ_PROFILE
from workflow_coordinator.retrieval import TOOLS, RetrievalGrant, ServedRoot
from workflow_coordinator.retrieval_server import (
    RELAY_INTERPRETER, RELAY_NAME, SERVER_NAME, SOCKET_NAME, RetrievalEndpoint, relay_argv,
)

pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

repository = compiler_tests.repository

RETRIEVABLE, HIDDEN, VISIBLE = ViewState.RETRIEVABLE, ViewState.HIDDEN, ViewState.VISIBLE
DIRECTORY = ViewPathFact(ViewPathKind.DIRECTORY)
TOOL_NAMES = tuple(f"mcp__wfc_retrieval__{tool}" for tool in TOOLS)


def _view(declarations, *, write_set=ViewWriteSet(), git_read=False, boundary="bubblewrap") -> ContextView:
    facts = {item.path: DIRECTORY for item in declarations}
    return effective_view("implement", tuple(declarations), path_facts=facts, write_set=write_set,
                          boundary=boundary, git_read_active=git_read, admission=True)


# -- the effective view: retrievable is served ----------------------------------


def test_a_retrievable_path_is_accepted_removed_from_the_view_and_served():
    view = _view([ViewDeclaration("docs/cold", RETRIEVABLE, "inactive provenance")])
    assert view.non_visible == ("docs/cold",)
    assert view.retrievable == (RetrievableRoot("docs/cold"),)
    assert view.retrieval_active


@pytest.mark.parametrize(("declarations", "write_set", "roots"), [
    # A visible exception and a write grant inside the root are in the view;
    # a hidden sub-path is hidden; only outermost exclusions are carried.
    ([ViewDeclaration("docs", RETRIEVABLE), ViewDeclaration("docs/README.md", VISIBLE),
      ViewDeclaration("docs/reviews", HIDDEN), ViewDeclaration("docs/reviews/old", HIDDEN),
      ViewDeclaration("docs/guide", VISIBLE), ViewDeclaration("docs/guide/x", HIDDEN)],
     ViewWriteSet(files=("docs/edit.md",), creations=("docs/new/created.md",)),
     (RetrievableRoot("docs", ("docs/README.md", "docs/edit.md", "docs/guide", "docs/new/created.md"),
                      ("docs/reviews",)),)),
    # A retrievable path inside a hidden one is its own root; one inside a
    # retrievable one is not.
    ([ViewDeclaration("docs", RETRIEVABLE), ViewDeclaration("docs/a", HIDDEN), ViewDeclaration("docs/a/b", RETRIEVABLE),
      ViewDeclaration("docs/c", RETRIEVABLE)],
     ViewWriteSet(),
     (RetrievableRoot("docs", (), ("docs/a",)), RetrievableRoot("docs/a/b"))),
    # A retrievable path inside a visible exception of a hidden directory.
    ([ViewDeclaration("src", HIDDEN), ViewDeclaration("src/keep", VISIBLE), ViewDeclaration("src/keep/old", RETRIEVABLE)],
     ViewWriteSet(),
     (RetrievableRoot("src/keep/old"),)),
    # A hidden-only view serves nothing.
    ([ViewDeclaration("docs", HIDDEN)], ViewWriteSet(), ()),
    # A writable directory grant inside the root (case 6) is in the view.
    ([ViewDeclaration("docs", RETRIEVABLE)], ViewWriteSet(directories=("docs/work",)),
     (RetrievableRoot("docs", ("docs/work",)),)),
])
def test_the_served_roots_and_their_exclusions(declarations, write_set, roots):
    view = _view(declarations, write_set=write_set)
    assert view.retrievable == roots
    assert view.retrieval_active is bool(roots)
    # The roots are a valid grant: at most one root serves each path.
    if roots:
        _grant(view)


def test_an_absent_artifact_inside_a_retrievable_directory_is_a_creation_grant_and_in_view():
    write_set = ViewWriteSet(artifact_directories=(("docs/reviews/broad.md", "docs/reviews"),))
    view = _view([ViewDeclaration("docs", RETRIEVABLE)], write_set=write_set)
    assert view.artifact_creations == ("docs/reviews/broad.md",)
    assert view.retrievable == (RetrievableRoot("docs", ("docs/reviews/broad.md",)),)


@pytest.mark.parametrize(("declarations", "kwargs", "name", "path"), [
    ([ViewDeclaration("docs", RETRIEVABLE)], {"boundary": "direct"}, CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, "docs"),
    ([ViewDeclaration("docs", RETRIEVABLE), ViewDeclaration("docs/x", HIDDEN)], {"git_read": True},
     HIDDEN_PATH_READABLE_THROUGH_GIT_READ, "docs/x"),
    ([ViewDeclaration("docs/a.md", RETRIEVABLE)], {"write_set": ViewWriteSet(files=("docs/a.md",))},
     VIEW_DECLARATION_INSIDE_WRITE_GRANT, "docs/a.md"),
    ([ViewDeclaration("docs/old", RETRIEVABLE)], {"write_set": ViewWriteSet(directories=("docs",))},
     VIEW_DECLARATION_INSIDE_WRITE_GRANT, "docs/old"),
])
def test_every_other_refusal_of_cx2_stays(declarations, kwargs, name, path):
    with pytest.raises(ContextViewRefusal) as caught:
        _view(declarations, **kwargs)
    assert (caught.value.name, caught.value.path) == (name, path)


def test_retrievable_with_active_git_read_is_accepted():
    """RESEARCHABLE paths are also readable through the Git read sidecar;
    only HIDDEN is refused where it is active (design, ``git-sidecar``)."""
    view = _view([ViewDeclaration("docs", RETRIEVABLE)], git_read=True)
    assert view.retrievable == (RetrievableRoot("docs"),)


def test_the_record_gains_the_served_roots_only_with_retrieval():
    hidden = _view([ViewDeclaration("docs", HIDDEN)])
    assert set(hidden.to_record()) == {"phase", "declarations", "non_visible", "visible_exceptions", "absent",
                                       "durable_artifact_creation_grants"}
    served = _view([ViewDeclaration("docs", RETRIEVABLE, "cold"), ViewDeclaration("docs/a", VISIBLE)])
    assert served.to_record()["retrievable"] == [
        {"path": "docs", "excluded_in_view": ["docs/a"], "excluded_hidden": []}]


def _grant(view: ContextView) -> RetrievalGrant:
    return RetrievalGrant(repository="r", run_id="RUN-1", hop_id="H001", invocation_id="INV-1", phase="implement",
                          git_dir="/g/.git", common_dir="/g/.git", hop_base="a" * 40, run_baseline="a" * 40,
                          call_log="/state/retrieval.jsonl", roots=operator.served_roots(view))


_TREE_DIRECTORIES = ("a", "a/b", "a/b/c", "a/d", "e", "e/f")
_TREE_FILES = ("a/x", "a/b/y", "a/b/c/z", "a/d/w", "e/v", "e/f/u", "top")


def _declared(path: str, declarations) -> ViewState:
    states = {item.path: item.state for item in declarations}
    candidate = path
    while candidate:
        if candidate in states:
            return states[candidate]
        candidate = candidate.rpartition("/")[0]
    return VISIBLE


def _inside(path: str, other: str) -> bool:
    return path == other or path.startswith(f"{other}/")


def test_property_the_served_set_is_exactly_the_researchable_part_and_never_in_view():
    """Over random declarations of all three states and random write sets:
    a path is served exactly when its declared state is RETRIEVABLE and no
    write grant covers it; every served path is out of the boundary's view
    (it lies at or below a non-visible root with no visible exception or
    write grant between); no hidden path is served."""
    rng = random.Random(20261213)
    paths = _TREE_DIRECTORIES + _TREE_FILES
    accepted = 0
    for _ in range(3000):
        declarations = [ViewDeclaration(path, rng.choice((HIDDEN, VISIBLE, RETRIEVABLE)))
                        for path in rng.sample(paths, rng.randint(1, 6))]
        files = tuple(rng.sample(_TREE_FILES, rng.randint(0, 2)))
        creations = tuple(f"{directory}/new{index}" for index, directory in
                          enumerate(rng.sample(_TREE_DIRECTORIES, rng.randint(0, 2))))
        write_set = ViewWriteSet(files=files, creations=creations)
        facts = {path: DIRECTORY if path in _TREE_DIRECTORIES else ViewPathFact(ViewPathKind.FILE) for path in paths}
        try:
            view = effective_view("p", tuple(declarations), path_facts=facts, write_set=write_set,
                                  boundary="bubblewrap", git_read_active=False, admission=True)
        except ContextViewRefusal:
            continue
        accepted += 1
        writes = (*files, *creations)
        grant = _grant(replace(view, phase="implement")) if view.retrievable else None
        for path in (*paths, *creations):
            expected = (_declared(path, view.declarations) is RETRIEVABLE
                        and not any(_inside(path, granted) for granted in writes))
            served = grant is not None and grant.serves(path)
            assert served == expected, (path, view, write_set)
            if served:
                marks = {**{item: False for item in view.non_visible},
                         **{item: True for item in view.visible_exceptions}, **{item: True for item in writes}}
                candidate, visible = path, True
                while candidate:
                    if candidate in marks:
                        visible = marks[candidate]
                        break
                    candidate = candidate.rpartition("/")[0]
                assert not visible, (path, view)
    assert accepted > 1000


# -- TX-22: the launch vectors per combination and provider ---------------------


def _capture(case: str, root: Path, monkeypatch: pytest.MonkeyPatch, *, git_read: bool, retrieval: bool) -> dict:
    """The golden test's own capture, the adapters constructed holding the
    invocation's endpoints."""
    channel = str(root / "channel")
    endpoints = {"git_read": GitReadEndpoint(channel) if git_read else None,
                 "retrieval": RetrievalEndpoint(channel) if retrieval else None}
    monkeypatch.setattr(golden, "ClaudeCliAdapter", partial(ClaudeCliAdapter, **endpoints))
    monkeypatch.setattr(golden, "CodexCliAdapter", partial(CodexCliAdapter, **endpoints))
    return golden.capture_adapter(case, root, monkeypatch)


@pytest.mark.parametrize("case", golden.ADAPTER_CASES)
def test_without_an_endpoint_every_launch_is_the_golden_and_no_mcp_file_is_written(case, tmp_path, monkeypatch):
    captured = _capture(case, tmp_path, monkeypatch, git_read=False, retrieval=False)
    assert captured == golden._adapter_golden(case)
    assert not (tmp_path / "channel" / WFC_MCP_CONFIG).exists()
    assert not (tmp_path / "channel" / GIT_READ_MCP_CONFIG).exists()


@pytest.mark.parametrize("case", golden.ADAPTER_CASES)
def test_a_git_only_launch_writes_no_shared_mcp_file(case, tmp_path, monkeypatch):
    """CS-MD-10: Git only keeps today's file; the vector itself is pinned,
    unchanged, by ``test_git_read_integration.py``."""
    captured = _capture(case, tmp_path, monkeypatch, git_read=True, retrieval=False)
    assert not (tmp_path / "channel" / WFC_MCP_CONFIG).exists()
    assert not any(SERVER_NAME in item for item in captured["argv"])
    assert (tmp_path / "channel" / GIT_READ_MCP_CONFIG).exists() is case.startswith("claude_cli")


def _relay_args(channel: str, relay: str) -> list[str]:
    return ["-I", "-S", "-B", f"{channel}/{relay}", channel]


@pytest.mark.parametrize("case", ["claude_cli/direct", "claude_cli/bubblewrap"])
@pytest.mark.parametrize("git_read", [False, True])
def test_a_claude_launch_with_retrieval_uses_the_shared_file_and_the_union_of_the_tools(
        case, git_read, tmp_path, monkeypatch):
    expected = golden._adapter_golden(case)
    captured = _capture(case, tmp_path, monkeypatch, git_read=git_read, retrieval=True)
    tools = (*(GIT_TOOL_NAMES if git_read else ()), *TOOL_NAMES)
    argv = list(expected["argv"])
    argv[argv.index("--safe-mode")] = "--disable-slash-commands"
    at = argv.index("--strict-mcp-config") + 1
    argv[at:at] = [f"--mcp-config=<root>/channel/{WFC_MCP_CONFIG}", "--allowedTools=" + ",".join(tools)]
    assert captured["argv"] == argv
    assert sum(item.startswith("--mcp-config") for item in captured["argv"]) == 1
    settings = json.loads(json.dumps(expected["settings"]))
    settings["permissions"]["allow"] += list(tools)
    assert captured["settings"] == settings
    # The one MD-10 (a) variant, as for Git read: no new variant, no new name.
    environment = dict(expected["environment"])
    environment.update(CLAUDE_GIT_READ_PROFILE)
    assert captured["environment"] == environment
    base = [name for name in expected["environment"] if name in BASE_ENVIRONMENT_NAMES]
    rest = [name for name in expected["environment"] if name not in BASE_ENVIRONMENT_NAMES]
    assert list(captured["environment"]) == [*base, *(name for name, _ in CLAUDE_GIT_READ_PROFILE), *rest]
    assert (captured["cwd"], captured["pass_fds"]) == (expected["cwd"], expected["pass_fds"])
    channel = str(tmp_path / "channel")
    servers = {}
    if git_read:
        servers["wfc_git"] = {"type": "stdio", "command": "/usr/bin/python3",
                              "args": _relay_args(channel, GIT_RELAY_NAME), "timeout": 20000}
    servers["wfc_retrieval"] = {"type": "stdio", "command": "/usr/bin/python3",
                                "args": _relay_args(channel, RELAY_NAME), "timeout": 40000}
    configuration = json.loads((tmp_path / "channel" / WFC_MCP_CONFIG).read_text())
    assert configuration == {"mcpServers": servers}
    assert list(configuration["mcpServers"]) == list(servers)
    assert not (tmp_path / "channel" / GIT_READ_MCP_CONFIG).exists()


def _codex_block(server: str, relay: str, tools: tuple[str, ...], startup: int, call: int) -> list[str]:
    channel = "<root>/channel"
    return [
        "-c", f'mcp_servers.{server}.command="/usr/bin/python3"',
        "-c", f'mcp_servers.{server}.args=["-I","-S","-B","{channel}/{relay}","{channel}"]',
        "-c", f"mcp_servers.{server}.enabled_tools=[" + ",".join(f'"{tool}"' for tool in tools) + "]",
        "-c", f"mcp_servers.{server}.required=true",
        "-c", f"mcp_servers.{server}.startup_timeout_sec={startup}",
        "-c", f"mcp_servers.{server}.tool_timeout_sec={call}",
    ]


@pytest.mark.parametrize("case", ["codex_cli/direct", "codex_cli/bubblewrap"])
@pytest.mark.parametrize("git_read", [False, True])
def test_a_codex_launch_appends_the_retrieval_block_after_the_unchanged_git_block(case, git_read, tmp_path, monkeypatch):
    expected = golden._adapter_golden(case)
    captured = _capture(case, tmp_path, monkeypatch, git_read=git_read, retrieval=True)
    argv = list(expected["argv"])
    at = argv.index("sandbox_workspace_write.network_access=true") + 1
    blocks = _codex_block("wfc_git", GIT_RELAY_NAME, GIT_TOOLS, 20, 20) if git_read else []
    blocks += _codex_block("wfc_retrieval", RELAY_NAME, TOOLS, 20, 40)
    argv[at:at] = blocks
    assert captured["argv"] == argv
    assert {key: value for key, value in captured.items() if key != "argv"} == {
        key: value for key, value in expected.items() if key != "argv"}


@pytest.mark.parametrize("channel", ["/state/run root/provider-channel/INV-1", '/state/"q"/back\\slash/INV-1',
                                     "/state/näme-漢\U0001f600/INV-1", "/state/control\x01and\x7fdel/INV-1"])
def test_the_codex_retrieval_entries_are_correct_toml(channel: str):
    tomllib = pytest.importorskip("tomllib")
    adapter = CodexCliAdapter(Path("/results"), model="m", reasoning_effort="high",
                              retrieval=RetrievalEndpoint(channel))
    assert adapter.git_read_arguments() == ()
    arguments = adapter.retrieval_arguments()
    assert arguments[0::2] == ("-c",) * 6
    parsed = {}
    for item in arguments[1::2]:
        key, _, value = item.partition("=")
        parsed[key] = tomllib.loads(f"value = {value}")["value"]
    assert parsed == {
        "mcp_servers.wfc_retrieval.command": RELAY_INTERPRETER,
        "mcp_servers.wfc_retrieval.args": relay_argv(channel)[1:],
        "mcp_servers.wfc_retrieval.enabled_tools": list(TOOLS),
        "mcp_servers.wfc_retrieval.required": True,
        "mcp_servers.wfc_retrieval.startup_timeout_sec": 20,
        "mcp_servers.wfc_retrieval.tool_timeout_sec": 40,
    }


def test_the_endpoint_is_type_checked_and_leaves_the_authentication_probe_unchanged(tmp_path: Path):
    with pytest.raises(ValueError, match="RetrievalEndpoint"):
        ClaudeCliAdapter(Path("/r"), model="m", reasoning_effort="high", extra_environment_names=(),
                         retrieval="/run/provider-channel/INV-1")
    with pytest.raises(ValueError, match="RetrievalEndpoint"):
        CodexCliAdapter(Path("/r"), model="m", reasoning_effort="high", retrieval=GitReadEndpoint("/c"))
    plain = ClaudeCliAdapter(tmp_path, model="m", reasoning_effort="high", extra_environment_names=())
    held = replace(plain, retrieval=RetrievalEndpoint(str(tmp_path)))
    settings = tmp_path / "claude-closed-settings.json"
    assert held.authentication_argv(settings) == plain.authentication_argv(settings)


# -- TX-24: the context lines -----------------------------------------------------


RETRIEVAL_LINES = ["retrieval=active", "retrieval_server=wfc_retrieval", "retrieval_tools=" + ",".join(TOOLS)]


def test_with_retrieval_exactly_three_factual_lines_appear():
    run, workflow = _context_run()
    plain = operator._reconstructed_context(run, workflow, Path("/unused"), (), ())
    active = operator._reconstructed_context(run, workflow, Path("/unused"), (), (), retrieval_tools=TOOLS)
    plain_lines, active_lines = plain[0].content.split("\n"), active[0].content.split("\n")
    assert active_lines == [*plain_lines[:4], *RETRIEVAL_LINES, *plain_lines[4:]]
    assert active[0].reference == plain[0].reference


def test_with_both_capabilities_the_git_lines_come_first():
    run, workflow = _context_run()
    plain = operator._reconstructed_context(run, workflow, Path("/unused"), (), ())
    both = operator._reconstructed_context(run, workflow, Path("/unused"), (), (), git_read_tools=GIT_TOOLS,
                                           retrieval_tools=TOOLS)
    lines = both[0].content.split("\n")
    assert lines[4:8] == ["git_read=active", "git_read_server=wfc_git", "git_read_tools=" + ",".join(GIT_TOOLS),
                          "run_baseline=" + "b" * 40]
    assert lines[8:11] == RETRIEVAL_LINES
    assert lines[11:] == plain[0].content.split("\n")[4:]


def test_without_retrieval_the_context_is_byte_identical():
    run, workflow = _context_run()
    plain = operator._reconstructed_context(run, workflow, Path("/unused"), (), ())
    assert operator._reconstructed_context(run, workflow, Path("/unused"), (), (), retrieval_tools=()) == plain
    assert "retrieval" not in plain[0].content


# -- TX-24: the plan display and its refusals ---------------------------------------

COLD_VIEW = "context_view:\n  - {path: checks, state: retrievable, phases: [implement], reason: not needed}\n"


@pytest.fixture
def checks_pass(monkeypatch: pytest.MonkeyPatch) -> list:
    """The capability's prerequisites and snapshot as met; records each
    check (the real ones are the integration tests' subject)."""
    seen: list = []

    def prerequisites(common_dir, *, capability):
        seen.append(("prerequisites", capability))
        return "2.47.0"

    def snapshot(repository, view):
        seen.append(("snapshot", view.phase, view.retrievable))
        return None

    monkeypatch.setattr(plan_module, "check_git_read_prerequisites", prerequisites)
    monkeypatch.setattr(plan_module, "retrieval_snapshot_refusal", snapshot)
    return seen


def test_the_plan_shows_retrieval_active_and_its_prerequisites(repository, checks_pass):
    _, _, compiled, envelope = _compiled(repository, COLD_VIEW, config=_BUBBLEWRAP)
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal is None
    assert plan_module.render_context_view_lines(report) == [
        "context_view by phase (Commission; enforced under bubblewrap):",
        '  implement: retrievable checks ("not needed"); retrieval: active (tools: context, list, find, search, '
        "outline, read)",
        "  broad_review: none",
        "  correct: none",
        "  focused_review: none",
        "retrieval prerequisites (of the activated capability, not of WFC): a system python3 at /usr/bin/python3 "
        "in the view, Git 2.45 or later, a repository without alternates",
    ]
    assert checks_pass == [("prerequisites", "the retrieval capability"),
                           ("snapshot", "implement", (RetrievableRoot("checks"),))]
    for word in ("confidential", "secret", "inaccessible"):
        assert word not in " ".join(report.lines).lower()


def test_a_hidden_only_view_checks_and_shows_nothing_of_retrieval(repository, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("no retrieval check without a retrievable path")

    monkeypatch.setattr(plan_module, "check_git_read_prerequisites", never)
    monkeypatch.setattr(plan_module, "retrieval_snapshot_refusal", never)
    _, _, compiled, envelope = _compiled(
        repository, "context_view:\n  - {path: checks, state: hidden}\n", config=_BUBBLEWRAP)
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal is None
    assert not any("retrieval" in line for line in report.lines if line != plan_module.HIDDEN_GUARANTEE)


def test_an_unmet_prerequisite_is_refused_by_name(repository, monkeypatch):
    def prerequisites(common_dir, *, capability):
        raise GitReadPrerequisiteError(f"{capability} is declared active but its host prerequisites (of the "
                                       "capability, not of WFC) are not met: git_too_old: 'git version 2.44.0'")

    monkeypatch.setattr(plan_module, "check_git_read_prerequisites", prerequisites)
    monkeypatch.setattr(plan_module, "retrieval_snapshot_refusal", lambda repository, view: None)
    _, _, compiled, envelope = _compiled(repository, COLD_VIEW, config=_BUBBLEWRAP)
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal == ("retrieval refused: the retrieval capability is declared active but its host "
                              "prerequisites (of the capability, not of WFC) are not met: git_too_old: "
                              "'git version 2.44.0'")


def test_a_refused_snapshot_is_refused_by_name_with_its_phase(repository, monkeypatch):
    monkeypatch.setattr(plan_module, "check_git_read_prerequisites", lambda common_dir, *, capability: "2.47.0")
    monkeypatch.setattr(plan_module, "retrieval_snapshot_refusal",
                        lambda repository, view: "snapshot_too_large: the served roots hold more than 40000 entries")
    _, _, compiled, envelope = _compiled(repository, COLD_VIEW, config=_BUBBLEWRAP)
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal == ("retrieval refused for phase implement: the snapshot of its served roots at HEAD: "
                              "snapshot_too_large: the served roots hold more than 40000 entries")


def test_a_retrievable_path_in_a_direct_run_is_refused_before_any_retrieval_check(repository, monkeypatch):
    def never(*args, **kwargs):
        raise AssertionError("not reached")

    monkeypatch.setattr(plan_module, "check_git_read_prerequisites", never)
    monkeypatch.setattr(plan_module, "retrieval_snapshot_refusal", never)
    _, _, compiled, envelope = _compiled(repository, COLD_VIEW, config=compiler_tests.config_text())
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal.startswith(f"context_view refused: {CONTEXT_VIEW_REQUIRES_BUBBLEWRAP}: context_view path "
                                     "checks for phase implement: ")


def test_retrievable_beside_active_git_read_is_shown_with_both(repository, checks_pass):
    _, _, compiled, envelope = _compiled(
        repository, COLD_VIEW, config=_BUBBLEWRAP + "git_read: {phases: [implement]}\n")
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal is None
    assert report.lines[0].startswith('  implement: retrievable checks ("not needed"); retrieval: active')
    lines = plan_module.render_git_read_lines(envelope)
    assert any(line.startswith("  implement: git_read: active") for line in lines)


# -- TX-25: the archive -----------------------------------------------------------


def test_the_call_log_is_archived_and_the_channel_files_are_not(tmp_path: Path):
    assert "retrieval.jsonl" in CHECKOUT_ALLOW and operator.RETRIEVAL_LOG == "retrieval.jsonl"
    checkout_dir = tmp_path / "run" / "checkouts" / "checkout-1"
    invocation_dir = checkout_dir / "provider-channel" / "INV-1"
    invocation_dir.mkdir(parents=True)
    (checkout_dir / "run.json").write_text("{}")
    record = {"kind": "call", "run": "RUN-1", "hop": "H001", "invocation": "INV-1", "sequence": 1, "tool": "search",
              "arguments": {"query": "Guide"}, "sources": [{"path": "docs/guide.md", "blob": "b" * 40}],
              "records": 1, "outcome": "ok", "code": None, "answered_bytes": 10, "answer_sha256": "f" * 64,
              "duration_ms": 3}
    (checkout_dir / "retrieval.jsonl").write_text(json.dumps(record) + "\n")
    (invocation_dir / RELAY_NAME).write_text("relay")
    (invocation_dir / WFC_MCP_CONFIG).write_text("{}")
    (invocation_dir / "claude-closed-settings.json").write_text("{}")
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.getcwd()
    try:
        os.chdir(invocation_dir)
        listener.bind(SOCKET_NAME)
    finally:
        os.chdir(previous)
        listener.close()
    run_dir = tmp_path / "run"
    planned = {path.relative_to(run_dir).as_posix() for path in _plan_run_files(run_dir)}
    assert planned == {"checkouts/checkout-1/run.json", "checkouts/checkout-1/retrieval.jsonl",
                       "checkouts/checkout-1/provider-channel/INV-1/claude-closed-settings.json"}
    copied: list[dict] = []
    collect_run_files(run_dir, tmp_path / "attempt", copied)
    paths = {entry["path"] for entry in copied}
    assert "run/checkouts/checkout-1/retrieval.jsonl" in paths
    assert not any(name in path for path in paths for name in (SOCKET_NAME, RELAY_NAME, WFC_MCP_CONFIG))
    _guard_raw_credentials(tmp_path / "attempt", paths)


def test_the_served_roots_of_the_grant_come_from_the_view():
    view = _view([ViewDeclaration("docs", RETRIEVABLE), ViewDeclaration("docs/a", VISIBLE),
                  ViewDeclaration("docs/b", HIDDEN)])
    assert operator.served_roots(view) == (ServedRoot("docs", ("docs/a",), ("docs/b",)),)
    assert operator.served_roots(ContextView("implement")) == ()
