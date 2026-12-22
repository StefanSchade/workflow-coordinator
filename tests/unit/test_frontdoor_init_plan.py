"""BP3 ``wfc init``/``wfc plan`` coverage against a real non-Python repository.

Every fixture repository here is a disposable, from-scratch Git repository
with no WFC governance/self-development files and no Python-project
assumptions, exactly like ``tests/unit/test_consumer_compiler.py``'s BP2b
fixtures. ``main`` is dispatched through ``frontdoor.cli.main`` -- the real
installed CLI path -- not a stub simulation of either command.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.frontdoor.cli import main
from workflow_coordinator.frontdoor.config import (
    CONSUMER_CONFIG_SCHEMA_VERSION,
    consumer_config_from_yaml,
    resolve_execution,
)


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A from-scratch, non-Python, non-WFC consumer repository."""

    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks/check.sh"
    check.write_text("#!/bin/sh\necho marker > MARKER_WAS_RUN\nexit 0\n", encoding="utf-8")
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src/app.txt").write_text("hello\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests/app_test.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable non-Python consumer repository")
    assert not list(repo.rglob("*.py")) and not (repo / "pyproject.toml").exists()
    assert not (repo / "governance").exists()
    return repo


_TASK_TEXT = """# Bounded plan-preview smoke task

Preview a bounded task against this neutral consumer repository.

## Acceptance

The preview prints a summary and leaves the repository byte-identical.

## Withheld authority

No project command, provider call, Commission write or Git mutation.

## Default escalation

Stop if a required input is missing or unclear.
"""


def _tree_snapshot(repository: Path) -> dict[str, tuple[bytes, int]]:
    """Every worktree path below ``repository``, tracked or not, excluding ``.git``."""

    snapshot: dict[str, tuple[bytes, int]] = {}
    for path in repository.rglob("*"):
        if ".git" in path.relative_to(repository).parts:
            continue
        if path.is_file():
            relative = path.relative_to(repository).as_posix()
            snapshot[relative] = (path.read_bytes(), path.stat().st_mode)
    return snapshot


def _index_bytes(repository: Path) -> bytes:
    index = repository / ".git" / "index"
    return index.read_bytes() if index.exists() else b""


def _run(args: list[str]) -> tuple[int, str, str]:
    import io
    import contextlib

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


def test_init_writes_only_the_consumer_config_and_never_commits(repository: Path):
    head = git(repository, "rev-parse", "HEAD")
    code, out, err = _run([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
    ])
    assert code == 0, err
    config_path = repository / ".wfc" / "config.yaml"
    assert config_path.exists()
    assert git(repository, "rev-parse", "HEAD") == head
    status = git(repository, "status", "--porcelain", "--untracked-files=all")
    assert ".wfc/config.yaml" in status
    assert git(repository, "diff", "--cached", "--name-only") == ""

    # Idempotent refusal: a second call must not overwrite the existing config.
    code, out, err = _run(["init", "--repository", str(repository), "--scope-ceiling", "src"])
    assert code != 0
    assert "refusing to overwrite" in err


def test_init_writes_the_supported_format_with_a_role_free_default_to_fill_in(repository: Path):
    """What ``wfc init`` writes must be exactly what this Runtime accepts: the
    supported format number, and one role-free ``default_execution`` left
    empty rather than guessed. A model is the maintainer's decision, and the
    closing line says so."""

    code, out, err = _run([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
    ])
    assert code == 0, err
    text = (repository / ".wfc" / "config.yaml").read_text(encoding="utf-8")
    assert f"schema_version: {CONSUMER_CONFIG_SCHEMA_VERSION}" in text
    assert "default_execution: {}" in text
    assert "worker" not in text and "independent_reviewer" not in text

    config = consumer_config_from_yaml(text)
    assert config.schema_version == CONSUMER_CONFIG_SCHEMA_VERSION
    assert config.default_execution == {}
    assert config.phase_execution == {}
    # Incomplete on purpose, and refused by name rather than defaulted.
    with pytest.raises(CommissionError, match="execution binding for phase implement is missing"):
        resolve_execution(config, {}, ("implement",))
    assert "fill in default_execution with one adapter/model/reasoning binding" in out


def _assert_init_refused_before_any_mutation(
    repository: Path, *, config_path: str, head_before: str, outside_sentinel: Path, outside_sentinel_text: str,
    outside_escaped: Path,
) -> None:
    status_before = git(repository, "status", "--porcelain", "--untracked-files=all")
    code, out, err = _run([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--config-path", config_path,
    ])
    assert code != 0
    assert out == ""
    assert "wfc init" in err
    assert not outside_escaped.exists()
    assert outside_sentinel.read_text(encoding="utf-8") == outside_sentinel_text
    assert not (repository / ".wfc").exists()
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert git(repository, "status", "--porcelain", "--untracked-files=all") == status_before


def test_init_rejects_absolute_config_path_before_any_mutation(repository: Path, tmp_path: Path):
    head_before = git(repository, "rev-parse", "HEAD")
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "SENTINEL.txt"
    sentinel.write_text("sentinel\n", encoding="utf-8")
    escaped = outside / "escaped.yaml"

    _assert_init_refused_before_any_mutation(
        repository, config_path=str(escaped), head_before=head_before,
        outside_sentinel=sentinel, outside_sentinel_text="sentinel\n", outside_escaped=escaped,
    )


def test_init_rejects_dot_dot_traversal_config_path_before_any_mutation(repository: Path, tmp_path: Path):
    head_before = git(repository, "rev-parse", "HEAD")
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "SENTINEL.txt"
    sentinel.write_text("sentinel\n", encoding="utf-8")
    escaped = outside / "escaped.yaml"

    _assert_init_refused_before_any_mutation(
        repository, config_path="../outside/escaped.yaml", head_before=head_before,
        outside_sentinel=sentinel, outside_sentinel_text="sentinel\n", outside_escaped=escaped,
    )


def test_init_rejects_symlinked_parent_escape_config_path_before_any_mutation(repository: Path, tmp_path: Path):
    head_before = git(repository, "rev-parse", "HEAD")
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = outside / "SENTINEL.txt"
    sentinel.write_text("sentinel\n", encoding="utf-8")
    escaped = outside / "escaped.yaml"

    # A preexisting symlink, inside the repository, whose target directory is
    # outside it -- the config-path argument itself contains no ".." segment.
    linked = repository / "linked"
    linked.symlink_to(outside, target_is_directory=True)

    _assert_init_refused_before_any_mutation(
        repository, config_path="linked/escaped.yaml", head_before=head_before,
        outside_sentinel=sentinel, outside_sentinel_text="sentinel\n", outside_escaped=escaped,
    )


def test_init_still_succeeds_in_repository_after_escape_refusals(repository: Path, tmp_path: Path):
    """R4 regression companion: refusing escapes must not weaken valid in-repository init."""

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SENTINEL.txt").write_text("sentinel\n", encoding="utf-8")
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--config-path", str(outside / "escaped.yaml")])

    code, out, err = _run([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--config-path", "nested/dir/config.yaml",
    ])
    assert code == 0, err
    config_path = repository / "nested" / "dir" / "config.yaml"
    assert config_path.exists()
    assert "nested/dir/config.yaml" in git(repository, "status", "--porcelain", "--untracked-files=all")


def _plan_args(repository: Path, *, task_path: Path) -> list[str]:
    return [
        "plan", str(task_path),
        "--repository", str(repository),
        "--scope", "src", "--scope", "tests",
        "--commission-id", "consumer-plan-smoke",
        "--work-item-id", "WI-CONSUMER-PLAN-SMOKE",
        "--authority-source", "Maintainer authorizes this bounded preview only.",
        "--program", "simple@v1",
        "--persona", "worker=Bounded worker persona.",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh",
        "--guidance-path", "GUIDANCE.md",
        # Phase-only selection: the key is simple@v1's one executing phase.
        "--execution-override", "implement.adapter=codex_cli",
        "--execution-override", "implement.model=model-a",
        "--execution-override", "implement.reasoning=medium",
    ]


def test_plan_previews_without_any_mutation_and_without_running_the_project_command(repository: Path):
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")

    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")

    # A hostile worktree hook must never fire: plan performs no commit/checkout.
    git(repository, "config", "core.hooksPath", ".githooks")
    hook_dir = repository / ".githooks"
    hook_dir.mkdir()
    hook = hook_dir / "post-checkout"
    hook.write_text("#!/bin/sh\necho hook > HOOK_WAS_RUN\n", encoding="utf-8")
    hook.chmod(0o755)

    head_before = git(repository, "rev-parse", "HEAD")
    tree_before = _tree_snapshot(repository)
    index_before = _index_bytes(repository)

    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert out and "plan preview" in out
    assert "consumer-plan-smoke" in out
    assert "WI-CONSUMER-PLAN-SMOKE" in out

    assert git(repository, "rev-parse", "HEAD") == head_before
    assert _index_bytes(repository) == index_before
    assert _tree_snapshot(repository) == tree_before
    assert not (repository / "MARKER_WAS_RUN").exists()
    assert not (repository / "HOOK_WAS_RUN").exists()
    assert not (repository / ".wfc" / "governance").exists()


def test_plan_writes_nothing_anywhere_not_only_inside_the_repository(repository: Path, tmp_path: Path):
    """WI-WFC-BETA2-O5-001: a bare `wfc plan` stays byte-identical -- it must
    still write no file at all, not even outside the repository, now that
    `wfc request` (D1 Option B) exists as the sibling command that does."""

    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")

    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    scratch_before = sorted(scratch.rglob("*"))

    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert sorted(scratch.rglob("*")) == scratch_before
    assert not list(scratch.iterdir())


def test_plan_argument_parser_has_no_output_or_force_flag(capsys):
    """`wfc plan` must never grow a write path: the ``--output``/``--force``/
    ``--allow-inside-repository`` flags belong only to `wfc request`."""

    from workflow_coordinator.frontdoor.plan import _parse_args

    with pytest.raises(SystemExit) as excinfo:
        _parse_args(["--help"])
    assert excinfo.value.code == 0
    help_text = capsys.readouterr().out
    for flag in ("--output", "--force", "--allow-inside-repository"):
        assert flag not in help_text


def test_plan_never_runs_a_repository_configured_fsmonitor_helper(repository: Path):
    """R1 regression: a configured ``core.fsmonitor`` helper must never run on the plan path.

    Before the fix, the default ``--guidance-commit`` lookup called
    ``git_facts.observe_repository``, which runs ``git status`` -- a command
    that *does* consult a repository-configured ``core.fsmonitor`` helper.
    """

    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")

    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")

    fsmonitor = repository / "fsmonitor-hook.sh"
    fsmonitor.write_text("#!/bin/sh\necho marker > FSMONITOR_WAS_RUN\nexit 0\n", encoding="utf-8")
    fsmonitor.chmod(0o755)
    git(repository, "config", "core.fsmonitor", str(fsmonitor))

    # Make every tracked index entry's cached stat data stale, the one state
    # in which an ordinary status-reading Git porcelain would actually refresh
    # the index (and, with the helper configured above, invoke it).
    for path in repository.rglob("*"):
        if path.is_file() and ".git" not in path.relative_to(repository).parts:
            path.touch()

    head_before = git(repository, "rev-parse", "HEAD")
    tree_before = _tree_snapshot(repository)
    index_before = _index_bytes(repository)

    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err

    assert not (repository / "FSMONITOR_WAS_RUN").exists()
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert _index_bytes(repository) == index_before
    assert _tree_snapshot(repository) == tree_before


def test_plan_shows_the_committed_default_and_the_layer_that_decided_it(repository: Path):
    """There is nothing left to "ignore": one role-free default applies to
    every executing phase, and the preview names the deciding layer per
    field, so a committed value is never silently in force."""

    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    config_path = repository / ".wfc" / "config.yaml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            "default_execution: {}\n",
            "default_execution: {adapter: codex_cli, model: committed-model, reasoning: high}\n",
        ),
        encoding="utf-8",
    )
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")

    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")

    args = [
        part for part in _plan_args(repository, task_path=task_path)
        if not part.startswith("implement.") and part != "--execution-override"
    ]
    code, out, err = _run(args)
    assert code == 0, err
    assert (
        "  implement: adapter=codex_cli [config:default_execution] "
        "model=committed-model [config:default_execution] "
        "reasoning=high [config:default_execution]"
    ) in out
    assert "role defaults ignored" not in out


def test_plan_shows_one_run_wide_default_flag_applying_to_every_phase(repository: Path):
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")

    args = [
        part for part in _plan_args(repository, task_path=task_path)
        if not part.startswith("implement.") and part != "--execution-override"
    ] + [
        "--execution-default", "adapter=codex_cli",
        "--execution-default", "model=run-wide-model",
        "--execution-default", "reasoning=medium",
    ]
    code, out, err = _run(args)
    assert code == 0, err
    assert (
        "  implement: adapter=codex_cli [cli:--execution-default] "
        "model=run-wide-model [cli:--execution-default] "
        "reasoning=medium [cli:--execution-default]"
    ) in out
    assert "phase roles (authorization only" in out
    assert "  implement: worker" in out


def test_plan_refuses_an_execution_override_naming_a_role(repository: Path):
    """The retired spelling fails closed and says what to write instead."""

    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")

    args = [
        part.replace("implement.", "worker.")
        for part in _plan_args(repository, task_path=task_path)
    ]
    code, out, err = _run(args)
    assert code == 2
    assert "worker names a workflow role, not a phase" in err
    assert "executing phases are: implement" in err
    assert out == ""


def test_plan_shows_a_phase_override_as_the_highest_layer(repository: Path):
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")

    code, out, err = _run([
        *_plan_args(repository, task_path=task_path), "--execution-default", "model=run-wide-model",
    ])
    assert code == 0, err
    assert "model=model-a [cli:--execution-override]" in out


def test_plan_output_is_stable_across_repeated_calls(repository: Path):
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")

    code_a, out_a, _ = _run(_plan_args(repository, task_path=task_path))
    code_b, out_b, _ = _run(_plan_args(repository, task_path=task_path))
    assert code_a == code_b == 0
    assert out_a == out_b


def test_plan_refuses_an_absolute_config_path_before_any_mutation(repository: Path, tmp_path: Path):
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    head_before = git(repository, "rev-parse", "HEAD")
    outside_config = tmp_path / "outside-config.yaml"
    outside_config.write_text("placeholder\n", encoding="utf-8")

    code, out, err = _run([*_plan_args(repository, task_path=task_path), "--config", str(outside_config)])
    assert code != 0
    assert out == ""
    assert "A1-normalized" in err
    assert git(repository, "rev-parse", "HEAD") == head_before


def test_plan_refuses_a_dot_dot_traversal_config_path_before_any_mutation(repository: Path, tmp_path: Path):
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    head_before = git(repository, "rev-parse", "HEAD")

    code, out, err = _run([*_plan_args(repository, task_path=task_path), "--config", "../escape/config.yaml"])
    assert code != 0
    assert out == ""
    assert "A1-normalized" in err
    assert git(repository, "rev-parse", "HEAD") == head_before


def test_plan_reports_missing_config_clearly(repository: Path):
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code != 0
    assert "Consumer Config" in err
    assert "wfc init" in err


def test_plan_reports_missing_persona_as_an_argparse_error(repository: Path, capsys):
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    reduced = []
    skip_next = False
    for part in _plan_args(repository, task_path=task_path):
        if skip_next:
            skip_next = False
            continue
        if part == "--persona":
            skip_next = True
            continue
        reduced.append(part)
    with pytest.raises(SystemExit) as excinfo:
        main(reduced)
    assert excinfo.value.code == 2
    assert "--persona" in capsys.readouterr().err


def test_plan_reports_missing_execution_binding_clearly(repository: Path):
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    head_before = git(repository, "rev-parse", "HEAD")

    args = [
        part for part in _plan_args(repository, task_path=task_path)
        if not part.startswith("implement.") and part != "--execution-override"
    ]
    code, out, err = _run(args)
    assert code != 0
    assert "execution binding for phase implement is missing" in err
    assert "--execution-override implement.FIELD=VALUE" in err
    assert out == ""
    assert git(repository, "rev-parse", "HEAD") == head_before


def test_plan_reports_malformed_guidance_commit_clearly(repository: Path):
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    code, out, err = _run([*_plan_args(repository, task_path=task_path), "--guidance-commit", "not-a-sha"])
    assert code != 0
    assert "40-character SHA" in err


# --------------------------------------------------------------------------
# The ordered evidence-command sequence on the shared plan/request CLI
# (O7, D6; docs/backlog/FTR-WFC-EVIDENCE-COMMAND-SEQUENCE.adoc Design (c)).
# --------------------------------------------------------------------------

_GATE_FLAGS = [
    "--evidence-command", "lint", "--evidence-argv", "make", "--evidence-argv", "lint",
    "--evidence-timeout", "120",
    "--evidence-command", "task-check", "--evidence-argv", "make", "--evidence-argv", "test",
    "--evidence-timeout", "900",
]


def _plan_args_with_gates(repository: Path, *, task_path: Path, gates: list[str]) -> list[str]:
    args = [
        item for item in _plan_args(repository, task_path=task_path)
        if item not in {"--evidence-argv", "sh", "checks/check.sh"}
    ]
    return [*args, *gates]


def _initialized(repository: Path, *, boundary: str = "direct") -> Path:
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", boundary])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    return task_path


def test_plan_previews_the_ordered_gate_sequence_with_its_worst_case_total(repository: Path):
    task_path = _initialized(repository)

    code, out, err = _run(_plan_args_with_gates(repository, task_path=task_path, gates=_GATE_FLAGS))

    assert code == 0, err
    assert "evidence: 2 ordered fail-fast commands, worst case 1020s in total" in out
    assert "1. lint  timeout 120s  argv: make lint" in out
    assert "2. task-check  timeout 900s  argv: make test" in out
    # Order is the declared order, not alphabetical or sorted by timeout.
    assert out.index("1. lint") < out.index("2. task-check")


def test_plan_carries_the_declared_gate_sequence_into_the_projected_commission(repository: Path):
    from workflow_coordinator.frontdoor.plan import (
        DEFAULT_EVIDENCE_TIMEOUT_SECONDS, evidence_sequence_from_flags, resolve_plan_inputs, _parse_args,
    )

    task_path = _initialized(repository)
    args = _parse_args(_plan_args_with_gates(repository, task_path=task_path, gates=_GATE_FLAGS)[1:])
    inputs = resolve_plan_inputs(args)

    assert [command.name for command in inputs.request.evidence] == ["lint", "task-check"]
    policy = yaml.safe_load(inputs.compiled.texts[inputs.compiled.paths["policy"]])
    assert list(policy["evidence_commands"]) == ["lint", "task-check"]
    profile_data = yaml.safe_load(inputs.compiled.texts[inputs.compiled.paths["profile"]])
    assert profile_data["phases"]["implement"]["evidence"] == ["lint", "task-check"]
    # The grouping itself: tokens attach to the gate opened last.
    assert evidence_sequence_from_flags(
        [("--evidence-argv", "make"), ("--evidence-command", "lint"), ("--evidence-argv", "ruff")],
        default_timeout=DEFAULT_EVIDENCE_TIMEOUT_SECONDS,
    ) == [
        {"name": "task-check", "argv": ["make"], "timeout_seconds": DEFAULT_EVIDENCE_TIMEOUT_SECONDS},
        {"name": "lint", "argv": ["ruff"], "timeout_seconds": DEFAULT_EVIDENCE_TIMEOUT_SECONDS},
    ]


def test_plan_without_any_evidence_command_flag_stays_the_degenerate_task_check(repository: Path):
    """The migration property: a command line written before O7 produces the
    identical Consumer Request bytes, so its projected digests do not move."""

    task_path = _initialized(repository)
    head = git(repository, "rev-parse", "HEAD")

    code, out, err = _run([*_plan_args(repository, task_path=task_path), "--guidance-commit", head])

    assert code == 0, err
    assert "evidence: 1 ordered fail-fast command, worst case 900s in total" in out
    assert "1. task-check  timeout 900s  argv: sh checks/check.sh" in out

    from workflow_coordinator.frontdoor.plan import consumer_request_from_plan_inputs, task_document_from_markdown
    request = consumer_request_from_plan_inputs(
        task=task_document_from_markdown(_TASK_TEXT), commission_id="consumer-plan-smoke",
        work_item_id="WI-CONSUMER-PLAN-SMOKE",
        authority_source="Maintainer authorizes this bounded preview only.", program="simple@v1",
        scope=["src", "tests"], personas=["worker=Bounded worker persona."],
        evidence=[{"name": "task-check", "argv": ["sh", "checks/check.sh"], "timeout_seconds": 900}],
        max_autonomous_hops=5, durable_artifact=[], guidance_path="GUIDANCE.md", guidance_commit=head,
    )
    assert yaml.safe_load(request.raw_text)["evidence"] == {
        "argv": ["sh", "checks/check.sh"], "timeout_seconds": 900,
    }


@pytest.mark.parametrize(
    ("gates", "message"),
    [
        (
            ["--evidence-command", "lint", "--evidence-argv", "make", "--evidence-argv", "lint",
             "--evidence-command", "lint", "--evidence-argv", "make"],
            "names a gate more than once: lint",
        ),
        (
            ["--evidence-argv", "make", "--evidence-command", "lint"],
            "declares no --evidence-argv token: lint",
        ),
        (
            ["--evidence-argv", "make", "--evidence-timeout", "60", "--evidence-timeout", "70"],
            "given more than once for evidence command: task-check",
        ),
        (
            ["--evidence-command", "Lint", "--evidence-argv", "make"],
            r"must match \[a-z\]",
        ),
        (
            ["--evidence-command", "lint", "--evidence-argv", "make", "--evidence-timeout", "1501"],
            "timeout_seconds must be a non-boolean integer in 1..1500",
        ),
    ],
    ids=["duplicate-gate", "gate-without-argv", "double-timeout", "name-shape", "timeout-above-cap"],
)
def test_plan_refuses_a_malformed_gate_sequence(repository: Path, gates: list[str], message: str):
    task_path = _initialized(repository)

    code, out, err = _run(_plan_args_with_gates(repository, task_path=task_path, gates=gates))

    assert code == 2
    assert re.search(message, err), err


def test_plan_accepts_the_hard_maximum_evidence_timeout(repository: Path):
    task_path = _initialized(repository)

    code, out, err = _run(_plan_args_with_gates(
        repository, task_path=task_path,
        gates=["--evidence-command", "task-check", "--evidence-argv", "sh",
               "--evidence-argv", "checks/check.sh", "--evidence-timeout", "1500"],
    ))

    assert code == 0, err


def test_plan_help_states_the_default_and_the_hard_maximum_separately(capsys):
    from workflow_coordinator.frontdoor.plan import DEFAULT_EVIDENCE_TIMEOUT_SECONDS, _parse_args
    from workflow_coordinator.model import COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS

    assert DEFAULT_EVIDENCE_TIMEOUT_SECONDS == 900
    assert COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS == 1500
    with pytest.raises(SystemExit):
        _parse_args(["--help"])
    help_text = " ".join(capsys.readouterr().out.split())
    assert "(default 900; at most 1500 per command)" in help_text


def test_plan_still_requires_at_least_one_evidence_argv(repository: Path, capsys):
    from workflow_coordinator.frontdoor.plan import _parse_args

    task_path = _initialized(repository)
    without = [
        item for item in _plan_args_with_gates(repository, task_path=task_path, gates=[])[1:]
    ]
    with pytest.raises(SystemExit) as excinfo:
        _parse_args(without)
    assert excinfo.value.code == 2
    assert "--evidence-argv" in capsys.readouterr().err


def test_plan_matches_direct_bp2b_compile_and_resolve(repository: Path):
    from workflow_coordinator.commissioning import compile_commission
    from workflow_coordinator.frontdoor.plan import consumer_request_from_plan_inputs, task_document_from_markdown

    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "direct"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    head = git(repository, "rev-parse", "HEAD")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")

    code, out, err = _run([*_plan_args(repository, task_path=task_path), "--guidance-commit", head])
    assert code == 0, err

    task = task_document_from_markdown(_TASK_TEXT)
    config = consumer_config_from_yaml((repository / ".wfc/config.yaml").read_text(encoding="utf-8"))
    request = consumer_request_from_plan_inputs(
        task=task, commission_id="consumer-plan-smoke", work_item_id="WI-CONSUMER-PLAN-SMOKE",
        authority_source="Maintainer authorizes this bounded preview only.", program="simple@v1",
        scope=["src", "tests"], personas=["worker=Bounded worker persona."],
        evidence=[{"name": "task-check", "argv": ["sh", "checks/check.sh"], "timeout_seconds": 900}],
        max_autonomous_hops=5,
        durable_artifact=[], guidance_path="GUIDANCE.md", guidance_commit=head,
    )
    compiled = compile_commission(request, config, repository=repository)
    envelope = resolve_execution(
        config,
        {"implement": {"adapter": "codex_cli", "model": "model-a", "reasoning": "medium"}},
        tuple(compiled.phase_roles),
    )

    for path, text in compiled.texts.items():
        import hashlib
        assert f"{path}  sha256:{hashlib.sha256(text.encode('utf-8')).hexdigest()}" in out
    assert f"execution envelope digest: sha256:{envelope.digest}" in out


# -- FTR-WFC-EXECUTION-BOUNDARY-FILE-SCOPE-CREATION: plan vs dispatch --------


def _bubblewrap_plan_args(repository: Path, *scope: str) -> list[str]:
    """``_plan_args`` against a committed ``boundary: bubblewrap`` Consumer
    Config (written by ``wfc init --boundary bubblewrap``, which is also its
    default), with the given exact scope entries instead of ``src``/``tests``."""
    _run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
          "--boundary", "bubblewrap"])
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    args = _plan_args(repository, task_path=task_path)
    index = args.index("--scope")
    del args[index:index + 4]
    for entry in reversed(scope):
        args[index:index] = ["--scope", entry]
    return args


def test_plan_under_bubblewrap_accepts_and_reports_file_exact_creation(repository: Path):
    """The discrepancy this closes: `wfc plan` accepted a file-exact scope
    of missing files that the boundary then refused at dispatch. Now the
    dispatch accepts it, and the preview says how each entry is granted --
    read-only, nothing created."""
    args = _bubblewrap_plan_args(repository, "src/app.txt", "src/game/mod.rs", "tests/unit/new_test.txt")
    tree_before = _tree_snapshot(repository)
    code, out, err = _run(args)
    assert code == 0, err
    assert ("execution boundary (bubblewrap) writable scope at the current checkout, by phase "
            "(re-derived at every dispatch):") in out
    assert "  implement: src/app.txt: existing file, writable through a private staged view" in out
    assert ("  implement: src/game/mod.rs: file to create with 1 missing parent directory, through a private "
            "staged view, validated creation; no directory write grant") in out
    assert "  implement: tests/unit/new_test.txt: file to create with 1 missing parent directory" in out
    assert _tree_snapshot(repository) == tree_before
    assert not (repository / "src" / "game").exists()


def test_plan_under_bubblewrap_refuses_an_initial_scope_the_boundary_cannot_construct(repository: Path):
    """A truly unconstructible constellation is an operator error at plan
    time (exit 2, named entry and reason), never a preview that presents the
    Commission as executable."""
    (repository / "src" / "linked").symlink_to("../tests", target_is_directory=True)
    args = _bubblewrap_plan_args(repository, "src/linked/new.txt")
    code, out, err = _run(args)
    assert code == 2
    assert out == ""
    assert ("wfc plan: execution boundary (bubblewrap) cannot be constructed for the initial phase implement "
            "at the current checkout: authorized writable scope entry 'src/linked/new.txt' is or passes through "
            "a symlink (src/linked)") in err


def test_plan_under_direct_boundary_prints_no_boundary_scope(repository: Path):
    task_path = _initialized(repository)
    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert "execution boundary (bubblewrap)" not in out


# -- QW4: the execution boundary as an explicit repository setting ------------

_BOUNDARY_LINE = (
    "execution boundary (one value for the whole Run; set only in the Consumer Config, "
    "pinned in the execution envelope): "
)


def _without_boundary_key(text: str) -> str:
    """A Consumer Config as it was before ``wfc init`` wrote the key: neither
    the ``boundary`` key nor the comment above it."""
    return "".join(
        line for line in text.splitlines(keepends=True)
        if not line.startswith("boundary:") and not line.startswith("# ")
    )


def _initialized_with(repository: Path, *, boundary: str | None, extra: str = "", drop_key: bool = False) -> Path:
    args = ["init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests"]
    if boundary is not None:
        args += ["--boundary", boundary]
    code, _, err = _run(args)
    assert code == 0, err
    config = repository / ".wfc" / "config.yaml"
    text = config.read_text(encoding="utf-8")
    config.write_text((_without_boundary_key(text) if drop_key else text) + extra, encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    return task_path


def _envelope_digest_line(out: str) -> str:
    return next(line for line in out.splitlines() if line.startswith("execution envelope digest: "))


def test_init_writes_the_boundary_explicitly_and_defaults_to_bubblewrap(repository: Path):
    code, out, err = _run([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
    ])
    assert code == 0, err
    text = (repository / ".wfc" / "config.yaml").read_text(encoding="utf-8")
    assert "\nboundary: bubblewrap\n" in text
    # The key sits before the binding to fill in, and the comment names the
    # alternative and points to the documentation.
    assert text.index("max_autonomous_hops:") < text.index("boundary: bubblewrap") < text.index("default_execution:")
    assert "# Execution boundary of every Hop (recommended: bubblewrap)." in text
    assert "`direct`" in text and "Operator Manual" in text
    config = consumer_config_from_yaml(text)
    assert (config.boundary, config.boundary_source) == ("bubblewrap", "config:boundary")
    assert "Execution boundary: bubblewrap (recommended), written explicitly." in out
    assert "never a silent fallback to `direct`" in out


def test_init_boundary_direct_is_explicit_and_says_what_it_is(repository: Path):
    code, out, err = _run([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--boundary", "direct",
    ])
    assert code == 0, err
    text = (repository / ".wfc" / "config.yaml").read_text(encoding="utf-8")
    assert "\nboundary: direct\n" in text
    assert "`direct` was chosen explicitly" in text
    assert "`bubblewrap` (recommended for normal operation)" in text
    assert "Operator Manual" in text
    config = consumer_config_from_yaml(text)
    assert (config.boundary, config.boundary_source) == ("direct", "config:boundary")
    assert "Execution boundary: direct, chosen explicitly." in out
    assert "not equivalent to the provider's native sandbox" in out
    assert "Recommended for normal operation: bubblewrap" in out


def test_init_boundary_accepts_exactly_the_two_modes_and_writes_nothing_otherwise(repository: Path, capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["init", "--repository", str(repository), "--scope-ceiling", "src", "--boundary", "other"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err
    assert not (repository / ".wfc").exists()


def test_init_with_evidence_overrides_still_writes_a_config_the_runtime_accepts(repository: Path):
    code, _, err = _run([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--no-evidence-repository",
        "--evidence-raw", "commit", "--evidence-repository", "evidence-here",
    ])
    assert code == 0, err
    config = consumer_config_from_yaml((repository / ".wfc" / "config.yaml").read_text(encoding="utf-8"))
    assert config.boundary == "bubblewrap"
    assert config.evidence is not None and config.evidence.raw == "commit"


def test_plan_states_the_mode_and_that_it_came_from_the_config_key(repository: Path):
    task_path = _initialized_with(repository, boundary="bubblewrap")
    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert f"{_BOUNDARY_LINE}bubblewrap [config:boundary]" in out
    assert "the recommended mode for normal operation" in out
    assert "WARNING" not in out
    # Before the execution bindings the operator is about to authorize.
    assert out.index(_BOUNDARY_LINE) < out.index("effective execution by phase")


def test_plan_under_an_explicit_direct_states_it_and_what_direct_is(repository: Path):
    task_path = _initialized_with(repository, boundary="direct")
    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert f"{_BOUNDARY_LINE}direct [config:boundary]" in out
    assert "WARNING" not in out
    assert "not equivalent to the provider's native sandbox" in out
    assert "Chiefly a debugging option or a deliberately chosen special case" in out
    assert "recommended for normal operation: bubblewrap" in out


def test_plan_warns_when_an_existing_config_without_the_key_means_direct(repository: Path):
    task_path = _initialized_with(repository, boundary="direct", drop_key=True)
    assert "boundary" not in (repository / ".wfc" / "config.yaml").read_text(encoding="utf-8")
    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert f"{_BOUNDARY_LINE}direct [wfc:default]" in out
    assert "WARNING: the Consumer Config states no `boundary`, so this Run is unisolated (direct)" in out
    assert "by the absent-key default, not by a recorded choice" in out


def test_an_absent_key_and_an_explicit_direct_plan_the_same_envelope_digest(repository: Path):
    """Resolution is unchanged: only the displayed source differs, never the
    envelope bytes or digest of an existing Config."""
    task_path = _initialized_with(repository, boundary="direct")
    code, explicit_out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    config = repository / ".wfc" / "config.yaml"
    config.write_text(_without_boundary_key(config.read_text(encoding="utf-8")), encoding="utf-8")
    git(repository, "commit", "-q", "-am", "chore: drop the boundary key")
    code, absent_out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert "[config:boundary]" in explicit_out and "[wfc:default]" in absent_out
    assert _envelope_digest_line(explicit_out) == _envelope_digest_line(absent_out)


def test_plan_names_each_declared_capability_that_is_inert_under_direct(repository: Path):
    task_path = _initialized_with(repository, boundary="direct", extra="git_read: {}\n")
    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert "inert under direct: git_read is declared in this Config but needs bubblewrap" in out
    assert "inert under direct: mcp_services" not in out
    assert "git_read: declared, inactive under direct" in out


def test_plan_names_no_inert_capability_when_none_is_declared(repository: Path):
    task_path = _initialized_with(repository, boundary="direct")
    code, out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    assert "inert under direct" not in out


def test_request_prints_the_same_boundary_lines_as_plan(repository: Path, tmp_path: Path):
    task_path = _initialized_with(repository, boundary="direct", drop_key=True)
    code, plan_out, err = _run(_plan_args(repository, task_path=task_path))
    assert code == 0, err
    request_args = _plan_args(repository, task_path=task_path)
    request_args[0] = "request"
    code, request_out, err = _run([*request_args, "--output", str(tmp_path / "request.yaml")])
    assert code == 0, err
    block = [line for line in plan_out.splitlines() if line.startswith(_BOUNDARY_LINE)]
    assert block and all(line in request_out for line in block)
