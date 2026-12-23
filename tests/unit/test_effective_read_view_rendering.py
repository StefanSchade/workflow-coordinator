"""QW1 element E2: the effective read view per phase in ``wfc plan`` and
``wfc run``'s authorization (``docs/warm_storage/post-beta-planning/
quick-wins-implementation-planning/qw1-resource-preflight.adoc``).

The block is output only: it is built from values the Run already holds (the
boundary mode and adapter of the envelope, the declared development
resources, the ``git_read`` activation and the Commission's ``context_view``)
and changes no grant, ``allowRead`` entry, refusal or boundary behaviour.

The expected text below is written out literally, never imported from
``plan.py``, so a changed claim is a visible change here. What the block
states as fact is checked against the launch the adapters and the boundary
really compose (``tests/fixtures/launch_baseline/golden.json``) and against
the boundary module itself; what the source does not settle is stated as
"not guaranteed" and pinned as such.
"""
from __future__ import annotations

import contextlib
import inspect
import io
import json
from pathlib import Path

import pytest
import yaml

from tests.unit import test_consumer_compiler as compiler_tests
from tests.unit.test_consumer_compiler import config_text, git, robust_request_text
from workflow_coordinator import execution_boundary
from workflow_coordinator.commissioning import compile_commission
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.frontdoor import plan as plan_module
from workflow_coordinator.frontdoor.cli import main
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml, resolve_execution
from workflow_coordinator.frontdoor.request import consumer_request_from_yaml

pytestmark = pytest.mark.ftr("FTR-WFC-CROSS-REPOSITORY-READ-ACCESS")

# The disposable consumer repository of the compiler tests (program ``robust@v1``).
repository = compiler_tests.repository

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "launch_baseline" / "golden.json"

HEADER = (
    "effective read view by phase (what each executing phase can read at the checkout; shown only -- it adds no "
    "grant, widens no read and changes no boundary behaviour):"
)

# -- the literal wording, per mode and adapter -------------------------------------

BUBBLEWRAP_CLAUDE = (
    "private staged view built by WFC -- read-only except this phase's write grants, `.git` empty in it; "
    "the Claude file tools are confined to the checkout as well"
)
BUBBLEWRAP_CODEX = "private staged view built by WFC -- read-only except this phase's write grants, `.git` empty in it"
DIRECT_CLAUDE = (
    "direct, no WFC view -- the provider's own file tools are confined to the checkout "
    "(Claude `--restricted`, `blockReadsOutsideWorkingDirectories`)"
)
DIRECT_CODEX = (
    "direct, no WFC view -- what the provider can read is decided by its own sandbox "
    "(Codex `workspace-write`), not verified by WFC: not guaranteed"
)
CHECKOUT = {
    ("bubblewrap", "claude_cli"): BUBBLEWRAP_CLAUDE, ("bubblewrap", "codex_cli"): BUBBLEWRAP_CODEX,
    ("direct", "claude_cli"): DIRECT_CLAUDE, ("direct", "codex_cli"): DIRECT_CODEX,
}
UNTRACKED = {
    "bubblewrap": (
        "not hidden by WFC's view, which binds the whole working tree but `.git` and any path a view "
        "restriction hides; whether the provider's own file tools list them: not guaranteed"
    ),
    "direct": (
        "not hidden by WFC, which builds no view; whether the provider's own file tools list them: "
        "not guaranteed"
    ),
}
NOTHING_DECLARED = "no development resource, Git read capability or view restriction declared for this phase"


def _checkout_line(phase: str, mode: str, adapter: str) -> str:
    return f"  {phase}: checkout root: {CHECKOUT[(mode, adapter)]}"


def _untracked_line(phase: str, mode: str) -> str:
    return (f"  {phase}: untracked and Git-ignored paths in the checkout (for example build/wfc/inputs/): "
            f"{UNTRACKED[mode]}")


def _undeclared_block(phase: str, mode: str, adapter: str) -> list[str]:
    """The exact form of one phase's block when the Commission declares none
    of the mechanisms: three lines."""
    return [_checkout_line(phase, mode, adapter), _untracked_line(phase, mode), f"  {phase}: {NOTHING_DECLARED}"]


def _compiled(repository: Path, *, boundary: str, adapter: str, config_extra: str = "", request_extra: str = ""):
    head = git(repository, "rev-parse", "HEAD")
    consumer = consumer_config_from_yaml(config_text() + f"boundary: {boundary}\n" + config_extra)
    request = consumer_request_from_yaml(robust_request_text(head) + request_extra)
    compiled = compile_commission(request, consumer, repository=repository)
    overrides = {phase: {"adapter": adapter} for phase in compiled.phase_roles}
    envelope = resolve_execution(consumer, overrides, compiled.phase_roles)
    return compiled, envelope


MODES = [("bubblewrap", "claude_cli"), ("bubblewrap", "codex_cli"), ("direct", "claude_cli"), ("direct", "codex_cli")]


# -- a Commission declaring none of the mechanisms: one three-line block per phase --


@pytest.mark.parametrize(("mode", "adapter"), MODES)
def test_a_commission_declaring_nothing_gets_exactly_one_three_line_block_per_phase(repository, mode, adapter):
    compiled, envelope = _compiled(repository, boundary=mode, adapter=adapter)
    phases = sorted(envelope.configuration.phase_bindings)
    assert len(phases) > 1 and phases == sorted(compiled.phase_roles)
    expected = [HEADER]
    for phase in phases:
        expected += _undeclared_block(phase, mode, adapter)
    assert plan_module.render_effective_read_view_lines(envelope, compiled) == expected


@pytest.mark.parametrize(("mode", "adapter"), MODES)
def test_no_mechanism_key_is_named_when_none_is_declared(repository, mode, adapter):
    """Other tests pin that a Commission declaring none of the mechanisms
    shows none of their names (``git_read``, ``context_view``, ...)."""
    compiled, envelope = _compiled(repository, boundary=mode, adapter=adapter)
    text = "\n".join(plan_module.render_effective_read_view_lines(envelope, compiled))
    for name in ("git_read", "context_view", "mcp_services", "development_environment"):
        assert name not in text


@pytest.mark.parametrize("mode", ["bubblewrap", "direct"])
def test_untracked_and_ignored_paths_are_never_claimed_visible(repository, mode):
    """The one open point: WFC's view does not hide such a path (verified
    below), but whether the provider's own tools list it is not settled by
    the source, so the line says "not guaranteed" and never "visible"."""
    compiled, envelope = _compiled(repository, boundary=mode, adapter="claude_cli")
    lines = [line for line in plan_module.render_effective_read_view_lines(envelope, compiled)
             if "untracked and Git-ignored paths" in line]
    assert len(lines) == len(envelope.configuration.phase_bindings)
    for line in lines:
        assert "whether the provider's own file tools list them: not guaranteed" in line
        assert "build/wfc/inputs/" in line
        assert "visible to" not in line and "can see" not in line and "readable" not in line


def test_the_block_reads_nothing_and_changes_no_envelope(repository):
    compiled, envelope = _compiled(repository, boundary="bubblewrap", adapter="codex_cli")
    before = (envelope.text, envelope.digest, dict(compiled.texts))
    first = plan_module.render_effective_read_view_lines(envelope, compiled)
    assert plan_module.render_effective_read_view_lines(envelope, compiled) == first
    assert (envelope.text, envelope.digest, dict(compiled.texts)) == before
    # No repository parameter: nothing of the checkout can be read.
    assert list(inspect.signature(plan_module.render_effective_read_view_lines).parameters) == [
        "envelope", "compiled"]


# -- declared mechanisms ------------------------------------------------------------

DEVELOPMENT = {
    "resources": {
        "toolchain": {"class": "toolchain", "path_from": "FIXTURE_TOOLCHAIN"},
        "store": {"class": "dependency_store", "path_from": "FIXTURE_STORE"},
    },
    "phases": ["implement"],
}
CONFIG_EXTRA = (
    yaml.safe_dump({"development_environment": DEVELOPMENT}, sort_keys=False)
    + "git_read:\n  phases: [implement]\n"
)
REQUEST_VIEW = """context_view:
  - path: docs/reviews
    state: hidden
    phases: [broad_review, focused_review]
    reason: earlier verdicts must not anchor this independent review
  - path: docs/reviews/README.md
    state: visible
    phases: [broad_review, focused_review]
"""


def test_declared_mechanisms_under_bubblewrap_with_claude(repository):
    compiled, envelope = _compiled(
        repository, boundary="bubblewrap", adapter="claude_cli", config_extra=CONFIG_EXTRA, request_extra=REQUEST_VIEW)
    lines = plan_module.render_effective_read_view_lines(envelope, compiled)
    view = (
        "context_view: restricted view -- not shown in it: docs/reviews (\"earlier verdicts must not anchor this "
        "independent review\") [hidden]; visible exceptions: docs/reviews/README.md "
        "(the context_view lines state the effective view at this checkout)"
    )
    assert lines[0] == HEADER
    by_phase = {}
    for line in lines[1:]:
        by_phase.setdefault(line.split(":", 1)[0].strip(), []).append(line)
    assert by_phase["implement"] == [
        _checkout_line("implement", "bubblewrap", "claude_cli"),
        _untracked_line("implement", "bubblewrap"),
        "  implement: development resource store (dependency_store, read-only): view-bound (bound read-only at "
        "its own path in the view; the Claude file tools still stop at the checkout)",
        "  implement: development resource toolchain (toolchain, read-only): view-bound (bound read-only at "
        "its own path in the view; the Claude file tools still stop at the checkout)",
        f"  implement: git_read: active (tools: {', '.join(plan_module.git_read.TOOLS)})",
    ]
    for phase in ("broad_review", "focused_review"):
        assert by_phase[phase] == [
            _checkout_line(phase, "bubblewrap", "claude_cli"),
            _untracked_line(phase, "bubblewrap"),
            f"  {phase}: {view}",
        ]
    assert by_phase["correct"] == _undeclared_block("correct", "bubblewrap", "claude_cli")


@pytest.mark.parametrize(("adapter", "reach"), [
    ("claude_cli", "shell only (the Claude file tools are confined to the checkout)"),
    ("codex_cli", "not guaranteed (WFC builds no view and Codex gets no resource translation under direct)"),
])
def test_declared_mechanisms_under_direct(repository, adapter, reach):
    compiled, envelope = _compiled(
        repository, boundary="direct", adapter=adapter, config_extra=CONFIG_EXTRA, request_extra=REQUEST_VIEW)
    lines = plan_module.render_effective_read_view_lines(envelope, compiled)
    assert f"  implement: development resource store (dependency_store, read-only): {reach}" in lines
    assert f"  implement: development resource toolchain (toolchain, read-only): {reach}" in lines
    assert "  implement: git_read: declared but inert under direct (agents run git themselves)" in lines
    assert "  broad_review: context_view: declared, refused under direct (it needs bubblewrap)" in lines
    # The resource, git_read and view lines are the only differences from an undeclared block.
    assert lines.count(f"  correct: {NOTHING_DECLARED}") == 1


def test_a_resource_is_shown_only_for_the_phases_that_receive_the_declaration(repository):
    compiled, envelope = _compiled(
        repository, boundary="bubblewrap", adapter="codex_cli", config_extra=CONFIG_EXTRA)
    text = "\n".join(plan_module.render_effective_read_view_lines(envelope, compiled))
    assert "  implement: development resource toolchain" in text
    for phase in ("correct", "broad_review", "focused_review"):
        assert f"{phase}: development resource" not in text
        assert f"  {phase}: {NOTHING_DECLARED}" in text


def test_a_view_that_hides_nothing_is_not_called_restricted(repository):
    request_extra = "context_view:\n  - {path: docs/reviews, state: visible, phases: [broad_review]}\n"
    compiled, envelope = _compiled(repository, boundary="bubblewrap", adapter="codex_cli", request_extra=request_extra)
    assert "  broad_review: context_view: declared, hides nothing" in plan_module.render_effective_read_view_lines(
        envelope, compiled)


# -- the surfaces: plan, request and the run authorization ------------------------------


def _plan_arguments(repository: Path, command: str) -> list[str]:
    task = repository / "task.md"
    task.write_text(
        "# Bounded plan-preview smoke task\n\nPreview.\n\n## Acceptance\n\nA summary.\n\n"
        "## Withheld authority\n\nNone.\n\n## Default escalation\n\nStop.\n", encoding="utf-8")
    return [
        command, str(task), "--repository", str(repository), "--scope", "src", "--scope", "tests", "--scope", "docs",
        "--commission-id", "read-view-smoke", "--work-item-id", "WI-READ-VIEW-SMOKE",
        "--authority-source", "Maintainer authorizes this bounded preview only.", "--program", "robust@v1",
        "--persona", "worker=Bounded worker persona.", "--persona", "independent_reviewer=Reviewer persona.",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh", "--guidance-path", "GUIDANCE.md",
        "--durable-artifact", "broad_review=docs/reviews/broad.md",
        "--durable-artifact", "focused_review=docs/reviews/focused.md",
    ]


def _committed_config(repository: Path, boundary: str) -> None:
    config = repository / ".wfc" / "config.yaml"
    config.parent.mkdir()
    config.write_text(config_text() + f"boundary: {boundary}\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")


def _run(arguments: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(arguments)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("boundary", ["bubblewrap", "direct"])
def test_wfc_plan_differs_from_today_only_by_the_block(repository, monkeypatch, boundary):
    """Every other line of the plan is byte-identical to the plan without the
    renderer; the block sits after the boundary lines, before the bindings."""
    _committed_config(repository, boundary)
    arguments = _plan_arguments(repository, "plan")
    code, out, err = _run(arguments)
    assert code == 0, err
    monkeypatch.setattr(plan_module, "render_effective_read_view_lines", lambda envelope, compiled: [])
    code, today, err = _run(arguments)
    assert code == 0, err
    monkeypatch.undo()

    lines = out.splitlines()
    start = lines.index(HEADER)
    length = 1 + 3 * 4  # the header and one three-line block per executing phase (robust@v1 has four)
    block = lines[start:start + length]
    assert all(line.startswith("  ") for line in block[1:])
    assert "\n".join(lines[:start] + lines[start + length:]) + "\n" == today
    assert lines.index(next(line for line in lines if line.startswith("execution boundary (one value"))) < start
    assert start + length == lines.index(next(
        line for line in lines if line.startswith("effective execution by phase")))
    # The same block for every phase the plan lists as executing.
    phases = [line.split(":", 1)[0].strip() for line in block[1:] if ": checkout root:" in line]
    assert phases == sorted(phases) and len(phases) == 4


def test_wfc_request_shares_the_block_with_wfc_plan(repository, tmp_path):
    _committed_config(repository, "bubblewrap")
    code, plan_out, err = _run(_plan_arguments(repository, "plan"))
    assert code == 0, err
    code, request_out, err = _run([*_plan_arguments(repository, "request"), "--output", str(tmp_path / "request.yaml")])
    assert code == 0, err
    block = [line for line in plan_out.splitlines() if line == HEADER or line.startswith("  ") and (
        ": checkout root: " in line or ": untracked and Git-ignored" in line or NOTHING_DECLARED in line)]
    assert len(block) == 1 + 3 * 4 and all(line in request_out for line in block)


def test_the_run_authorization_announces_the_same_renderer():
    """``wfc run`` prints through the boundary renderer ``_authorize`` already
    calls with the compiled Commission, so plan and run cannot disagree."""
    source = inspect.getsource(lifecycle._authorize)
    assert "render_boundary_lines(envelope, compiled)" in source


def test_a_caller_without_a_commission_gets_the_boundary_lines_unchanged(repository):
    compiled, envelope = _compiled(repository, boundary="direct", adapter="codex_cli")
    without = plan_module.render_boundary_lines(envelope)
    with_commission = plan_module.render_boundary_lines(envelope, compiled)
    assert HEADER not in without
    assert with_commission[:len(without)] == without
    assert with_commission[len(without):] == plan_module.render_effective_read_view_lines(envelope, compiled)


# -- what the block states as fact, checked at its source -----------------------------


def _golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


@pytest.mark.parametrize("mode", ["direct", "bubblewrap"])
def test_the_claude_file_tools_are_confined_to_the_checkout_in_both_modes(mode):
    """Verified in the composed launch: ``--restricted`` and
    ``blockReadsOutsideWorkingDirectories`` are not conditional on the mode."""
    entry = _golden()["adapters"][f"claude_cli/{mode}"]
    assert "--restricted" in entry["argv"]
    assert entry["settings"]["permissions"]["blockReadsOutsideWorkingDirectories"] is True


def test_codex_under_direct_runs_its_own_workspace_write_sandbox():
    """Why the block does not claim file-tool confinement for Codex under
    ``direct``: the launch hands the decision to Codex's own sandbox."""
    golden = _golden()["adapters"]
    argv = golden["codex_cli/direct"]["argv"]
    assert argv[argv.index("--sandbox") + 1] == "workspace-write"
    argv = golden["codex_cli/bubblewrap"]["argv"]
    assert argv[argv.index("--sandbox") + 1] == "danger-full-access"


def test_the_bubblewrap_view_binds_the_whole_checkout_and_masks_only_git():
    """The launch of a phase with no write grant: the repository is bound
    read-only as one tree (so tracked, untracked and ignored paths alike), and
    only ``.git`` is masked."""
    argv = _golden()["launcher"]["read_only_repository"]["argv"]
    assert argv[argv.index("--ro-bind"):][:3] == ["--ro-bind", "<root>/repo", "<root>/repo"]
    assert argv[argv.index("--tmpfs"):][:4] == ["--tmpfs", "<root>/repo/.git", "--remount-ro", "<root>/repo/.git"]
    assert [item for item in argv if item.startswith("<root>/repo") and item not in {
        "<root>/repo", "<root>/repo/.git"}] == []


def test_the_boundary_never_consults_git_status():
    """No path is shown or hidden because Git tracks or ignores it: the
    module that builds the view names no such Git facility."""
    source = inspect.getsource(execution_boundary)
    for facility in ("gitignore", "check-ignore", "ls-files", "ls_files", "untracked", "status --porcelain"):
        assert facility not in source
