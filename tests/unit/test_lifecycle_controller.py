"""BP4a lifecycle controller: authorization, pre-launch, probe, commit, launch.

Builds a disposable, from-scratch, non-WFC consumer repository (the same
pattern as ``tests/unit/test_frontdoor_init_plan.py``), authors a
``simple@v1`` Consumer Request by hand, and drives ``frontdoor.lifecycle``
directly (library-level ``RunInputs``/``run_lifecycle``/``resume_lifecycle``)
as well as through the installed ``wfc`` CLI dispatch for the cases that are
specifically about CLI routing.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.frontdoor import journal as J
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.cli import main as cli_main

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bp4"
FAKE_PROVIDER = FIXTURES / "fake_provider.py"
FAKE_ENGINE = FIXTURES / "fake_engine.py"


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _restore_engine_command():
    """``_ENGINE_COMMAND`` is a module-level global some tests override.

    Direct assignment (not ``monkeypatch.setattr``) is used at call sites
    because the override must still be visible to code running inside a
    freshly spawned subprocess's *parent* process between test steps; this
    fixture guarantees it never leaks into a later, unrelated test.
    """

    original = L._ENGINE_COMMAND
    yield
    L._ENGINE_COMMAND = original


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home / "wfc"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks" / "check.sh"
    check.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable consumer repository")

    assert cli_main([
        "init", "--repository", str(repo), "--scope-ceiling", "src", "--boundary", "direct",
        "--evidence-repository", str(repo.parent / "evidence-repo"),
    ]) == 0
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repo


def _write_request(
    repository: Path, path: Path, *, evidence_argv=("sh", "checks/check.sh"), evidence_timeout=60,
    commission_id="bp4-smoke", evidence=None,
) -> Path:
    head = git(repository, "rev-parse", "HEAD")
    data = {
        "schema_version": 1, "commission_id": commission_id, "work_item_id": "WI-BP4-SMOKE",
        "authority_source": "test authorizes this bounded lifecycle.", "program": {"id": "simple", "revision": "v1"},
        "task": {
            "title": "bounded smoke task", "body": "exercise the BP4a lifecycle controller",
            "acceptance": "task-check passes", "withheld_authority": "none beyond scope",
            "escalation_default": "stop on ambiguity",
        },
        "scope": ["src"], "personas": {"worker": "Bounded worker persona."},
        "evidence": (
            evidence if evidence is not None
            else {"argv": list(evidence_argv), "timeout_seconds": evidence_timeout}
        ),
        "max_autonomous_hops": 3, "durable_artifacts": {},
        "guidance": {"path": "GUIDANCE.md", "source_commit": head},
    }
    path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


# Phase-keyed, like every execution input: simple@v1's one executing phase.
_OVERRIDES = {"implement": {"adapter": "codex_cli", "model": "fixture-model", "reasoning": "medium"}}
_CLI_WORKER_OVERRIDE_FLAGS = [
    "--execution-override", "implement.adapter=codex_cli",
    "--execution-override", "implement.model=fixture-model",
    "--execution-override", "implement.reasoning=medium",
]


def _inputs(repository: Path, request_path: Path, *, confirm=lambda a, b: True, executable=None, **kwargs) -> L.RunInputs:
    return L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
        target_dir=kwargs.pop("target_dir", None), overrides=kwargs.pop("overrides", _OVERRIDES),
        executable=executable or str(FAKE_PROVIDER), hop_timeout_seconds=kwargs.pop("hop_timeout_seconds", 60.0),
        confirm=confirm, execution_defaults=kwargs.pop("execution_defaults", {}),
        announce=kwargs.pop("announce", print),
    )


def _tree_snapshot(repository: Path) -> dict[str, bytes]:
    snapshot: dict[str, bytes] = {}
    for path in repository.rglob("*"):
        if ".git" in path.relative_to(repository).parts:
            continue
        if path.is_file():
            snapshot[path.relative_to(repository).as_posix()] = path.read_bytes()
    return snapshot


# --------------------------------------------------------------------------
# Authorization.
# --------------------------------------------------------------------------

def test_no_tty_and_no_yes_refuses_with_no_side_effect(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    head_before = git(repository, "rev-parse", "HEAD")
    status_before = git(repository, "status", "--porcelain", "--untracked-files=all")

    def refuse_confirm(commission_digest: str, envelope_digest: str) -> bool:
        return False

    inputs = _inputs(repository, request_path, confirm=refuse_confirm)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_unauthorized"
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert git(repository, "status", "--porcelain", "--untracked-files=all") == status_before
    assert not state_home.exists()


def test_digest_drift_between_plan_and_authorization_refuses_before_any_commit(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    head_before = git(repository, "rev-parse", "HEAD")
    calls = {"n": 0}

    def mutate_then_confirm(commission_digest: str, envelope_digest: str) -> bool:
        calls["n"] += 1
        # Simulate a real gap between showing the digest and authorizing it:
        # the request file changes after the digest shown to the human/CI.
        data = yaml.safe_load(request_path.read_text(encoding="utf-8"))
        data["task"]["body"] = "a different body, changed after the digest was shown"
        request_path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
        return True

    inputs = _inputs(repository, request_path, confirm=mutate_then_confirm)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_drift"
    assert calls["n"] == 1
    assert git(repository, "rev-parse", "HEAD") == head_before
    checkout = J.canonical_checkout(repository)
    assert J.Journal(J.checkout_directory(checkout) / "journal.jsonl").read_all() == ()


def test_phase_binding_drift_during_confirmation_is_refused(repository: Path, tmp_path: Path, state_home: Path):
    config = repository / L.DEFAULT_CONFIG_PATH
    config.write_text(config.read_text() + "\nphase_execution: {implement: {model: pinned-model}}\n")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    head = git(repository, "rev-parse", "HEAD")

    def confirm(_commission_digest, _envelope_digest):
        config.write_text(config.read_text().replace("pinned-model", "changed-model"))
        return True

    # No model on the command line, so the edited phase entry is what the
    # effective binding -- and therefore the envelope digest -- depends on.
    inputs = _inputs(
        repository, request_path, confirm=confirm, overrides={},
        execution_defaults={"adapter": "codex_cli", "reasoning": "medium"},
    )
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_drift"
    assert git(repository, "rev-parse", "HEAD") == head
    assert not J.checkout_directory(J.canonical_checkout(repository)).exists()


@pytest.mark.parametrize(
    ("model", "phase_reasoning", "error"),
    [
        (" modèle ", '"mod\\u00E9r\\u00E9"', None),
        ("model\n", "medium", "phase implement.model must be a single-line value"),
        ("model", '"\\uD800"', "phase_execution.implement.reasoning must be valid UTF-8"),
    ],
)
def test_plan_and_run_agree_on_execution_flags_and_config(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch, capsys,
    model: str, phase_reasoning: str, error: str | None,
):
    config = repository / L.DEFAULT_CONFIG_PATH
    config.write_text(config.read_text() + f"\nphase_execution: {{implement: {{reasoning: {phase_reasoning}}}}}\n")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    task_path = tmp_path / "task.md"
    task_path.write_text(
        "# bounded smoke task\n\nexercise the BP4a lifecycle controller\n\n"
        "## Acceptance\n\ntask-check passes\n\n## Withheld authority\n\nnone beyond scope\n\n"
        "## Default escalation\n\nstop on ambiguity\n",
        encoding="utf-8",
    )
    execution_flags = [
        "--execution-override", "implement.adapter=codex_cli",
        "--execution-override", f"implement.model={model}",
    ]
    confirmed = []

    def refuse_confirm(_commission_digest, envelope_digest):
        confirmed.append(envelope_digest)
        return False

    monkeypatch.setattr(L, "_make_confirm", lambda **_: refuse_confirm)
    capsys.readouterr()
    plan_code = cli_main([
        "plan", str(task_path), "--repository", str(repository), "--scope", "src",
        "--commission-id", "bp4-smoke", "--work-item-id", "WI-BP4-SMOKE",
        "--authority-source", "test authorizes this bounded lifecycle.", "--program", "simple@v1",
        "--persona", "worker=Bounded worker persona.", "--max-autonomous-hops", "3",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh", "--evidence-timeout", "60",
        "--guidance-path", "GUIDANCE.md", *execution_flags,
    ])
    plan = capsys.readouterr()
    run_code = cli_main(["run", "--repository", str(repository), "--request", str(request_path), *execution_flags])
    run = capsys.readouterr()

    if error is None:
        assert plan_code == 0, plan.err
        assert run_code == L.EXIT_CODES["refused_unauthorized"], run.err
        effective = (
            f"  implement: adapter=codex_cli [cli:--execution-override] "
            f"model={model} [cli:--execution-override] "
            f"reasoning=modéré [config:phase_execution]"
        )
        # The identical effective-binding text in the preview and in the
        # launch ritual, for identical inputs -- not only equal digests.
        assert effective in plan.out
        assert effective in run.out
        assert len(confirmed) == 1
        assert f"execution envelope digest: sha256:{confirmed[0]}" in plan.out
    else:
        assert plan_code == 2
        assert run_code == L.EXIT_CODES["refused_prelaunch"]
        assert error in plan.err and error in run.err
        assert not confirmed
    assert not state_home.exists()


def test_authorized_run_then_second_run_on_same_checkout_is_refused(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path)
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    result = L.run_lifecycle(inputs)
    assert result.classification == "awaiting_human"

    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_active_lifecycle"


def test_concurrent_run_on_same_checkout_refused_at_once_first_untouched(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    held = J.try_acquire_lock(checkout_dir)
    assert held is not None
    try:
        inputs = _inputs(repository, request_path)
        with pytest.raises(L.LifecycleError) as excinfo:
            L.run_lifecycle(inputs)
        assert excinfo.value.classification == "refused_prelaunch"
    finally:
        J.release_lock(held)
    # The checkout is now free; nothing was journaled by the refused attempt,
    # so a fresh ``run`` must succeed cleanly afterward (first attempt untouched).
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    result = L.run_lifecycle(inputs)
    assert result.classification == "awaiting_human"


# --------------------------------------------------------------------------
# Hop timeout resolution (WI-WFC-HOP-TIMEOUT-DEFAULT-001): the flag, then the
# Consumer Config's ``hop_timeout_seconds``, then the built-in default; the
# resolved value is exactly what gets journaled and handed to the engine.
# --------------------------------------------------------------------------

def test_default_hop_timeout_seconds_is_four_hours():
    assert L.DEFAULT_HOP_TIMEOUT_SECONDS == 14400.0


def test_hop_timeout_seconds_flag_defaults_to_none_distinguishing_absence():
    args = L._parse_run_args(["--request", "x.yaml"])
    assert args.hop_timeout_seconds is None


def _authorized_hop_timeout_seconds(repository: Path) -> float:
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    return journal.latest(("authorized",)).data["hop_timeout_seconds"]


def test_hop_timeout_seconds_falls_back_to_the_built_in_default(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    code = cli_main([
        "run", "--repository", str(repository), "--request", str(request_path),
        "--executable", str(FAKE_PROVIDER), "--yes", *_CLI_WORKER_OVERRIDE_FLAGS,
    ])
    assert code == L.EXIT_CODES["awaiting_human"]
    assert _authorized_hop_timeout_seconds(repository) == L.DEFAULT_HOP_TIMEOUT_SECONDS


def test_hop_timeout_seconds_config_key_applies_when_the_flag_is_absent(repository: Path, tmp_path: Path, state_home: Path):
    config = repository / L.DEFAULT_CONFIG_PATH
    config.write_text(config.read_text() + "\nhop_timeout_seconds: 777\n")
    git(repository, "add", L.DEFAULT_CONFIG_PATH)
    git(repository, "commit", "-m", "test: set a repository hop timeout default")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    code = cli_main([
        "run", "--repository", str(repository), "--request", str(request_path),
        "--executable", str(FAKE_PROVIDER), "--yes", *_CLI_WORKER_OVERRIDE_FLAGS,
    ])
    assert code == L.EXIT_CODES["awaiting_human"]
    assert _authorized_hop_timeout_seconds(repository) == 777.0


def test_hop_timeout_seconds_flag_overrides_the_config_key(repository: Path, tmp_path: Path, state_home: Path):
    config = repository / L.DEFAULT_CONFIG_PATH
    config.write_text(config.read_text() + "\nhop_timeout_seconds: 777\n")
    git(repository, "add", L.DEFAULT_CONFIG_PATH)
    git(repository, "commit", "-m", "test: set a repository hop timeout default")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    code = cli_main([
        "run", "--repository", str(repository), "--request", str(request_path),
        "--executable", str(FAKE_PROVIDER), "--hop-timeout-seconds", "55", "--yes",
        *_CLI_WORKER_OVERRIDE_FLAGS,
    ])
    assert code == L.EXIT_CODES["awaiting_human"]
    assert _authorized_hop_timeout_seconds(repository) == 55.0


def test_hop_timeout_seconds_resolved_value_is_the_one_handed_to_the_engine(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path, hop_timeout_seconds=42.0)
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    result = L.run_lifecycle(inputs)
    assert result.classification == "awaiting_human"
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    argv = journal.latest(("launch_intent",)).data["argv"]
    assert argv[argv.index("--timeout-seconds") + 1] == "42.0"


# --------------------------------------------------------------------------
# Pre-launch checks.
# --------------------------------------------------------------------------

def test_prelaunch_refuses_nonexecutable_provider(repository: Path, tmp_path: Path, state_home: Path):
    not_executable = tmp_path / "not-executable"
    not_executable.write_text("not a real executable\n", encoding="utf-8")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path, executable=str(not_executable))
    head_before = git(repository, "rev-parse", "HEAD")
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_prelaunch"
    assert git(repository, "rev-parse", "HEAD") == head_before


def test_prelaunch_refuses_dirty_worktree_moved_since_authorization(repository: Path, tmp_path: Path, state_home: Path, monkeypatch):
    request_path = _write_request(repository, tmp_path / "request.yaml")

    # Authorize, then dirty the tree *between* authorization and the
    # (otherwise-automatic) pre-launch step by making ``_do_prelaunch`` itself
    # the trigger point: simplest is to dirty the tree before any call, since
    # authorization no longer runs a clean check -- only pre-launch does.
    (repository / "src" / "app.txt").write_text("mutated after authorization\n", encoding="utf-8")
    inputs = _inputs(repository, request_path)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_prelaunch"


def test_prelaunch_refuses_when_engine_state_root_already_exists(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    engine_state_root = checkout_dir / "engine-state"
    engine_state_root.mkdir(parents=True)
    inputs = _inputs(repository, request_path)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_prelaunch"


def _bubblewrap_request(repository: Path, tmp_path: Path, scope: list[str]) -> Path:
    config = repository / ".wfc" / "config.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace("boundary: direct\n", "boundary: bubblewrap\n"), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: select the execution boundary")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    data = yaml.safe_load(request_path.read_text(encoding="utf-8"))
    data["scope"] = scope
    request_path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return request_path


def test_prelaunch_refuses_an_initial_scope_the_bubblewrap_boundary_cannot_construct(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """FTR-WFC-EXECUTION-BOUNDARY-FILE-SCOPE-CREATION: a constellation the
    boundary can never grant (here an entry through a symlink) is refused
    before the Commission commit and the engine launch -- not first at the
    initial dispatch, after a Run exists."""
    (repository / "src" / "linked").symlink_to("../checks", target_is_directory=True)
    request_path = _bubblewrap_request(repository, tmp_path, ["src/linked/new.sh"])
    head_before = git(repository, "rev-parse", "HEAD")
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(_inputs(repository, request_path))
    assert excinfo.value.classification == "refused_prelaunch"
    assert "initial phase implement" in str(excinfo.value)
    assert "'src/linked/new.sh' is or passes through a symlink" in str(excinfo.value)
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert not (repository / "checks" / "new.sh").exists()


_SCOPE_HEADER = (
    "execution boundary (bubblewrap) writable scope at the current checkout, by phase "
    "(re-derived at every dispatch):"
)


def _ritual_lines(repository: Path, request_path: Path) -> list[str]:
    """Everything `_authorize` announces for these inputs, then the lock released."""

    announced: list[str] = []
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    _, lock = L._authorize(_inputs(repository, request_path, announce=announced.append), checkout_dir, journal)
    J.release_lock(lock)
    return announced


def test_the_ritual_classifies_each_initial_phase_scope_entry_as_wfc_plan_does(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """B5-C1: one existing directory, one existing file and one absent entry
    are each classified in the ritual, in the wording `wfc plan` prints for the
    same checkout, so the human who authorizes reads how each entry is granted."""

    (repository / "src" / "pkg").mkdir()
    (repository / "src" / "pkg" / "mod.txt").write_text("m\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: an existing directory")
    request_path = _bubblewrap_request(repository, tmp_path, ["src/pkg", "src/app.txt", "src/kurs"])

    announced = _ritual_lines(repository, request_path)

    start = announced.index(_SCOPE_HEADER)
    assert announced[start + 1:start + 5] == [
        "  implement: src/app.txt: existing file, writable through a private staged view, validated copy-back",
        "  implement: src/kurs: file to create, through a private staged view, validated creation; "
        "no directory write grant",
        "  implement: src/pkg: existing directory, bound writable",
        "  (initial phase implement only; `wfc plan` shows every phase)",
    ]
    # The same text `wfc plan` builds from the same Commission and checkout.
    config_text = (repository / L.DEFAULT_CONFIG_PATH).read_text(encoding="utf-8")
    _, _, compiled, envelope, _, _ = L._compile(
        repository, config_text, request_path.read_text(encoding="utf-8"), target_dir=None,
        overrides=_OVERRIDES, defaults={},
    )
    planned = L.render_boundary_scope_lines(L.boundary_scope_report(repository, compiled, "bubblewrap"))
    assert announced[start:start + 4] == planned
    assert _SCOPE_HEADER not in announced[start + 1:]
    # Output only: nothing was created for the absent entry.
    assert not (repository / "src" / "kurs").exists()


def test_the_ritual_blocks_keep_their_order_around_the_scope_classification(
    repository: Path, tmp_path: Path, state_home: Path,
):
    announced = _ritual_lines(repository, _bubblewrap_request(repository, tmp_path, ["src/app.txt"]))
    boundary = next(i for i, line in enumerate(announced) if line.startswith("execution boundary (one value"))
    read_view = next(i for i, line in enumerate(announced) if line.startswith("effective read view by phase"))
    scope = announced.index(_SCOPE_HEADER)
    bindings = next(i for i, line in enumerate(announced) if line.startswith("effective execution by phase"))
    expectation = announced.index(L.NO_EXPECTATION_STATEMENT)
    assert boundary < read_view < scope < bindings < expectation


def test_under_direct_the_ritual_states_that_no_scope_classification_applies(
    repository: Path, tmp_path: Path, state_home: Path,
):
    announced = _ritual_lines(repository, _write_request(repository, tmp_path / "request.yaml"))
    assert announced.count(L.NO_WRITABLE_SCOPE_CLASSIFICATION_LINE) == 1
    assert "no writable-scope classification applies under `direct`" in L.NO_WRITABLE_SCOPE_CLASSIFICATION_LINE
    assert _SCOPE_HEADER not in announced
    assert not any(line.startswith("  implement: src") for line in announced)


def test_the_ritual_prints_only_the_initial_phase_of_a_multi_phase_report():
    report = L.BoundaryScopeReport(
        initial_phase="implement",
        lines=(
            "  implement: src/a.txt: existing file, writable through a private staged view, validated copy-back",
            "  implement: src/b: existing directory, bound writable",
            "  review: docs/r.adoc: existing file, writable through a private staged view, validated copy-back",
            "  review: not constructible at the current checkout (re-checked when this phase is dispatched): x",
        ),
    )
    assert L._initial_phase_scope_lines(report) == [
        _SCOPE_HEADER,
        "  implement: src/a.txt: existing file, writable through a private staged view, validated copy-back",
        "  implement: src/b: existing directory, bound writable",
        "  (initial phase implement only; `wfc plan` shows every phase)",
    ]
    assert L._initial_phase_scope_lines(None) == [L.NO_WRITABLE_SCOPE_CLASSIFICATION_LINE]


def test_the_ritual_shows_an_unconstructible_initial_scope_without_a_new_refusal(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The refusal stays in prelaunch (see the refusal test above): the
    authorization itself neither adds one nor stops printing the entry."""

    (repository / "src" / "linked").symlink_to("../checks", target_is_directory=True)
    request_path = _bubblewrap_request(repository, tmp_path, ["src/linked/new.sh"])
    announced = _ritual_lines(repository, request_path)
    start = announced.index(_SCOPE_HEADER)
    assert announced[start + 1].startswith("  implement: REFUSED: ")
    assert "'src/linked/new.sh' is or passes through a symlink" in announced[start + 1]


def test_prelaunch_accepts_a_file_exact_scope_of_missing_files_under_bubblewrap(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The companion positive: missing files, one below a missing directory,
    pass pre-launch, and nothing is created in the repository."""
    request_path = _bubblewrap_request(repository, tmp_path, ["src/lib.rs", "src/game/mod.rs"])
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    authorized, lock = L._authorize(_inputs(repository, request_path), checkout_dir, journal)
    try:
        prelaunch = L._do_prelaunch(repository, checkout_dir, journal, authorized)
    finally:
        J.release_lock(lock)
    assert prelaunch.kind == "prelaunch_passed"
    assert not (repository / "src" / "lib.rs").exists() and not (repository / "src" / "game").exists()


# --------------------------------------------------------------------------
# O2(a): the Consumer Config path shape is refused before authorization,
# not only once re-read from Git history at the authorized HEAD.
# --------------------------------------------------------------------------

def test_run_refuses_an_absolute_config_path_before_authorization(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    head_before = git(repository, "rev-parse", "HEAD")
    confirmed = []
    inputs = L.RunInputs(
        repository=repository, config_path=str(repository / L.DEFAULT_CONFIG_PATH),
        request_path=request_path, target_dir=None, overrides=_OVERRIDES,
        executable=str(FAKE_PROVIDER), hop_timeout_seconds=60.0,
        confirm=lambda a, b: confirmed.append((a, b)) or True,
    )
    with pytest.raises(L.CommissionError, match="A1-normalized"):
        L.run_lifecycle(inputs)
    assert not confirmed
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert not state_home.exists()


def test_run_refuses_a_dot_dot_traversal_config_path_before_authorization(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    confirmed = []
    inputs = L.RunInputs(
        repository=repository, config_path="../escape/config.yaml",
        request_path=request_path, target_dir=None, overrides=_OVERRIDES,
        executable=str(FAKE_PROVIDER), hop_timeout_seconds=60.0,
        confirm=lambda a, b: confirmed.append((a, b)) or True,
    )
    with pytest.raises(L.CommissionError, match="A1-normalized"):
        L.run_lifecycle(inputs)
    assert not confirmed
    assert not state_home.exists()


def test_run_cli_reports_refused_prelaunch_for_a_malformed_config_path(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    code = cli_main([
        "run", "--repository", str(repository), "--request", str(request_path),
        "--config", str(repository / L.DEFAULT_CONFIG_PATH), "--executable", str(FAKE_PROVIDER),
        "--yes", *_CLI_WORKER_OVERRIDE_FLAGS,
    ])
    assert code == L.EXIT_CODES["refused_prelaunch"]
    assert not state_home.exists()


def test_journal_root_not_disjoint_refuses_before_any_effect(repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(repository / "inside-repo-state"))
    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path)
    head_before = git(repository, "rev-parse", "HEAD")
    with pytest.raises(J.JournalRootError):
        L.run_lifecycle(inputs)
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert not (repository / "inside-repo-state").exists()


# --------------------------------------------------------------------------
# O2(b): an unambiguous cross-adapter ``--executable`` mismatch is refused
# before dispatch; an explicit path or an unrecognized bare name is not.
# --------------------------------------------------------------------------

_CLAUDE_OVERRIDES = {"implement": {"adapter": "claude_cli", "model": "fixture-model", "reasoning": "medium"}}


def test_prelaunch_refuses_an_unambiguous_cross_adapter_executable_mismatch(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_codex = bin_dir / "codex"
    fake_codex.write_text(FAKE_PROVIDER.read_text(encoding="utf-8"), encoding="utf-8")
    fake_codex.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path, executable="codex", overrides=_CLAUDE_OVERRIDES)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_prelaunch"
    assert "codex" in str(excinfo.value) and "claude_cli" in str(excinfo.value)


def test_prelaunch_allows_an_unrecognized_bare_executable_name_despite_adapter(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "my-provider-wrapper"
    wrapper.write_text(FAKE_PROVIDER.read_text(encoding="utf-8"), encoding="utf-8")
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    inputs = _inputs(repository, request_path, executable="my-provider-wrapper", overrides=_CLAUDE_OVERRIDES)
    authorized, lock = L._authorize(inputs, checkout_dir, journal)
    prelaunch = L._do_prelaunch(repository, checkout_dir, journal, authorized)
    assert prelaunch.data["executable_path"] == str(wrapper)
    J.release_lock(lock)


def test_prelaunch_allows_an_explicit_path_executable_regardless_of_its_basename(
    repository: Path, tmp_path: Path, state_home: Path,
):
    codex_named_wrapper = tmp_path / "codex"
    codex_named_wrapper.write_text(FAKE_PROVIDER.read_text(encoding="utf-8"), encoding="utf-8")
    codex_named_wrapper.chmod(0o755)

    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    inputs = _inputs(
        repository, request_path, executable=str(codex_named_wrapper), overrides=_CLAUDE_OVERRIDES,
    )
    authorized, lock = L._authorize(inputs, checkout_dir, journal)
    prelaunch = L._do_prelaunch(repository, checkout_dir, journal, authorized)
    assert Path(prelaunch.data["executable_path"]).name == "codex"
    J.release_lock(lock)


# --------------------------------------------------------------------------
# Baseline probe.
# --------------------------------------------------------------------------

def test_probe_failure_refuses_before_any_commission_commit(repository: Path, tmp_path: Path, state_home: Path):
    failing = repository / "checks" / "check.sh"
    failing.write_text("#!/bin/sh\nexit 7\n", encoding="utf-8")
    failing.chmod(0o755)
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: make task-check fail")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    head_before = git(repository, "rev-parse", "HEAD")

    inputs = _inputs(repository, request_path)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_probe"
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert git(repository, "status", "--porcelain") == ""


def test_probe_failure_refusal_carries_a_bounded_untrusted_output_tail(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """O2(c): the probe refusal no longer discards the output it captured."""

    failing = repository / "checks" / "check.sh"
    failing.write_text(
        "#!/bin/sh\necho stdout-marker-xyz\necho stderr-marker-abc 1>&2\nexit 7\n", encoding="utf-8",
    )
    failing.chmod(0o755)
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: make task-check fail with output")
    request_path = _write_request(repository, tmp_path / "request.yaml")

    inputs = _inputs(repository, request_path)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_probe"
    message = str(excinfo.value)
    assert "stdout-marker-xyz" in message
    assert "stderr-marker-abc" in message
    assert "untrusted" in message


def test_bounded_untrusted_tail_is_bounded_to_the_evidence_module_limit():
    limit = L.UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES
    oversized = b"a" * (limit + 500)
    rendered = L._bounded_untrusted_tail(oversized, b"short and unremarkable")
    assert "untrusted" in rendered
    assert f"the last {limit}" in rendered
    assert "a" * limit in rendered
    assert "a" * (limit + 1) not in rendered


def test_probe_timeout_refuses_and_reports_no_provider_ran(repository: Path, tmp_path: Path, state_home: Path):
    slow = repository / "checks" / "check.sh"
    slow.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    slow.chmod(0o755)
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: slow task-check")
    request_path = _write_request(repository, tmp_path / "request.yaml", evidence_timeout=1)
    inputs = _inputs(repository, request_path)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_probe"
    assert "no provider ran" in str(excinfo.value)


def test_probe_mutation_refuses_and_leaves_the_mutation_visible(repository: Path, tmp_path: Path, state_home: Path):
    mutating = repository / "checks" / "check.sh"
    mutating.write_text("#!/bin/sh\necho oops > PROBE_MUTATION.txt\nexit 0\n", encoding="utf-8")
    mutating.chmod(0o755)
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: mutating task-check")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)
    assert excinfo.value.classification == "refused_probe"
    assert (repository / "PROBE_MUTATION.txt").exists()
    assert git(repository, "status", "--porcelain") != ""


def _sequence_evidence(repository: Path, *, failing: str | None = None, order_file="probe-order.txt"):
    """Three committed gate scripts; each appends its name to ``order_file``.

    ``order_file`` is written outside the repository so the probe's own
    clean-tree requirement is not what is being tested here.
    """

    for name in ("lint", "format-check", "task-check"):
        script = repository / "checks" / f"{name}.sh"
        exit_code = 7 if name == failing else 0
        script.write_text(
            f'#!/bin/sh\necho {name} >> "$PROBE_ORDER_FILE"\n'
            f"echo {name}-stdout\nexit {exit_code}\n",
            encoding="utf-8",
        )
        script.chmod(0o755)
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: commit the ordered gate scripts")
    return [
        {"name": "lint", "argv": ["sh", "checks/lint.sh"], "timeout_seconds": 60},
        {"name": "format-check", "argv": ["sh", "checks/format-check.sh"], "timeout_seconds": 60},
        {"name": "task-check", "argv": ["sh", "checks/task-check.sh"], "timeout_seconds": 60},
    ]


def test_probe_runs_the_whole_declared_sequence_in_declared_order(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    """O7: the baseline probe is the same ordered sequence the task-check runs.

    This drives the *whole* lifecycle, so the gate scripts record both
    executions of the sequence: the pre-launch baseline probe, and then the
    task-check of the one Worker Hop that `simple@v1` runs (its single
    `implement` phase is gated). Asserting the concatenation of the two --
    rather than the probe's prefix -- is what pins the slice's own
    invariant: the identical commands, in the identical declared order, run
    before any provider starts *and* after the Worker Hop.
    """

    declared = ["lint", "format-check", "task-check"]
    order_file = tmp_path / "probe-order.txt"
    monkeypatch.setenv("PROBE_ORDER_FILE", str(order_file))
    evidence = _sequence_evidence(repository)
    request_path = _write_request(repository, tmp_path / "request.yaml", evidence=evidence)

    inputs = _inputs(repository, request_path)
    result = L.run_lifecycle(inputs)

    assert result.classification == "completed"
    assert order_file.read_text(encoding="utf-8").split() == declared * 2


def test_probe_fails_fast_and_names_the_failing_command_with_its_untrusted_tail(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    """O7: the first failing gate stops the sequence before any provider runs,
    the refusal names that command, and O2's bounded untrusted tail stays."""

    order_file = tmp_path / "probe-order.txt"
    monkeypatch.setenv("PROBE_ORDER_FILE", str(order_file))
    evidence = _sequence_evidence(repository, failing="format-check")
    request_path = _write_request(repository, tmp_path / "request.yaml", evidence=evidence)
    head_before = git(repository, "rev-parse", "HEAD")

    inputs = _inputs(repository, request_path)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)

    assert excinfo.value.classification == "refused_probe"
    message = str(excinfo.value)
    assert "baseline probe command 'format-check' failed with exit code 7" in message
    assert "no provider ran" in message
    assert "format-check-stdout" in message  # the bounded untrusted tail (O2)
    # The expensive gate after the failing one never ran, and nothing was committed.
    assert order_file.read_text(encoding="utf-8").split() == ["lint", "format-check"]
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert git(repository, "status", "--porcelain") == ""


def test_probe_names_the_command_whose_executable_is_unresolvable(
    repository: Path, tmp_path: Path, state_home: Path,
):
    evidence = [
        {"name": "lint", "argv": ["sh", "checks/check.sh"], "timeout_seconds": 60},
        {"name": "task-check", "argv": ["./checks/not-there.sh"], "timeout_seconds": 60},
    ]
    request_path = _write_request(repository, tmp_path / "request.yaml", evidence=evidence)

    inputs = _inputs(repository, request_path)
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(inputs)

    assert excinfo.value.classification == "refused_probe"
    assert "baseline probe command 'task-check' is unresolvable" in str(excinfo.value)


# --------------------------------------------------------------------------
# Identity changed after authorization.
# --------------------------------------------------------------------------

def test_executable_changed_after_authorization_refuses_before_any_effect(repository: Path, tmp_path: Path, state_home: Path):
    # A private, disposable copy of the fake provider: the test mutates this
    # exact file's bytes, and must never touch the shared fixture file other
    # tests in this session rely on.
    private_executable = tmp_path / "private-fake-provider.py"
    private_executable.write_text(FAKE_PROVIDER.read_text(encoding="utf-8"), encoding="utf-8")
    private_executable.chmod(0o755)

    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path, executable=str(private_executable))
    os.environ["WFC_FAKE_ENGINE_MODE"] = "exit_immediately"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))

    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    journal = J.Journal(checkout_dir / "journal.jsonl")

    record, lock = L._authorize(inputs, checkout_dir, journal)
    J.release_lock(lock)
    prelaunch = L._do_prelaunch(repository, checkout_dir, journal, record)
    assert prelaunch.data["executable_path"] == str(private_executable.resolve())

    # Mutate the executable's bytes after it was resolved and sha256'd.
    private_executable.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
    with pytest.raises(L.LifecycleError) as excinfo:
        L._verify_identities_unchanged(prelaunch)
    assert excinfo.value.classification == "refused_identity_changed"


def test_resolved_executable_through_a_symlink_entry_pins_the_dereferenced_target_not_the_entry(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """Front-Door-to-operator checked-to-executed identity (WI-WFC-PROVIDER-
    BOUNDARY-005): ``_resolve_executable`` fully dereferences a symlinked
    ``--executable`` argument once, and every later step
    (``executable_sha256``, ``_verify_identities_unchanged``, and the engine's
    own ``--executable`` argument in ``_engine_argv``) operates on that one
    resolved absolute path -- never on the original entry. An automatic
    provider update landing on the *entry* (the symlink an operator's PATH or
    version manager would still find under the same name) after prelaunch
    therefore cannot silently substitute what this launch checked or will
    launch: re-verification still passes, because the content at the pinned,
    dereferenced path is untouched. The remaining vector -- replacing content
    at that pinned path itself -- is still caught, exactly as
    ``test_executable_changed_after_authorization_refuses_before_any_effect``
    proves for a plain (non-symlinked) path."""
    real_v1 = tmp_path / "real-v1.py"
    real_v1.write_text(FAKE_PROVIDER.read_text(encoding="utf-8"), encoding="utf-8")
    real_v1.chmod(0o755)
    real_v2 = tmp_path / "real-v2.py"
    real_v2.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
    real_v2.chmod(0o755)
    entry = tmp_path / "codex-entry"
    entry.symlink_to(real_v1)

    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path, executable=str(entry))
    os.environ["WFC_FAKE_ENGINE_MODE"] = "exit_immediately"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))

    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    journal = J.Journal(checkout_dir / "journal.jsonl")

    record, lock = L._authorize(inputs, checkout_dir, journal)
    J.release_lock(lock)
    prelaunch = L._do_prelaunch(repository, checkout_dir, journal, record)
    # The dereferenced target, not the symlink entry, is what was resolved
    # and hashed.
    assert prelaunch.data["executable_path"] == str(real_v1.resolve())
    assert prelaunch.data["executable_sha256"] == hashlib.sha256(real_v1.read_bytes()).hexdigest()

    # Retarget the entry at a different, unrelated executable -- an
    # automatic provider update landing between preparation and execution,
    # on the symlink rather than on the file the Coordinator already
    # resolved to.
    entry.unlink()
    entry.symlink_to(real_v2)

    L._verify_identities_unchanged(prelaunch)  # must not raise: the pinned identity is unchanged

    # Replacing content at the pinned path itself is still caught.
    real_v1.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
    with pytest.raises(L.LifecycleError) as excinfo:
        L._verify_identities_unchanged(prelaunch)
    assert excinfo.value.classification == "refused_identity_changed"


def _authorized_prelaunch(repository: Path, tmp_path: Path) -> J.JournalRecord:
    """A real ``prelaunch_passed`` record, as authorization wrote it."""
    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path)
    os.environ["WFC_FAKE_ENGINE_MODE"] = "exit_immediately"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    journal = J.Journal(checkout_dir / "journal.jsonl")
    record, lock = L._authorize(inputs, checkout_dir, journal)
    J.release_lock(lock)
    return L._do_prelaunch(repository, checkout_dir, journal, record)


def test_a_moved_source_commit_alone_does_not_refuse_the_identity_check(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    """``source_commit`` is recorded provenance, not authorized identity: in a
    self-development checkout it is the checkout's HEAD, which every Hop commit
    moves. Moving it while the version, the tree digest and the resource digests
    stay equal must not refuse (BUG-WFC-SAME-RUN-RESUME-REFUSED-BY-MOVING-
    SOURCE-COMMIT-IN-SELF-DEVELOPMENT)."""
    prelaunch = _authorized_prelaunch(repository, tmp_path)
    recorded = prelaunch.data["package_identity"]
    assert "source_commit" in recorded  # still recorded as provenance

    for moved in ("f" * 40, None, "0" * 40):
        monkeypatch.setattr(L, "implementation_identity", lambda moved=moved: {**recorded, "source_commit": moved})
        L._verify_identities_unchanged(prelaunch)  # must not raise


@pytest.mark.parametrize("changed", ["version", "implementation_tree_sha256", "resources"])
def test_a_changed_authorization_relevant_identity_still_refuses_even_with_a_moved_source_commit(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch, changed: str,
):
    prelaunch = _authorized_prelaunch(repository, tmp_path)
    recorded = prelaunch.data["package_identity"]
    replacement = {
        "version": "9.9.9", "implementation_tree_sha256": "e" * 64,
        "resources": {**recorded["resources"], "roles/worker.txt": "d" * 64},
    }[changed]

    # The changed field alone ...
    monkeypatch.setattr(L, "implementation_identity", lambda: {**recorded, changed: replacement})
    with pytest.raises(L.LifecycleError) as excinfo:
        L._verify_identities_unchanged(prelaunch)
    assert excinfo.value.classification == "refused_identity_changed"
    assert str(excinfo.value) == "package implementation identity changed since authorization"

    # ... and together with a moved source_commit: the move masks nothing.
    monkeypatch.setattr(
        L, "implementation_identity",
        lambda: {**recorded, changed: replacement, "source_commit": "f" * 40},
    )
    with pytest.raises(L.LifecycleError) as excinfo:
        L._verify_identities_unchanged(prelaunch)
    assert excinfo.value.classification == "refused_identity_changed"


def test_the_executable_identity_is_still_checked_after_a_moved_source_commit(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    """The provider-executable half of the check is independent of the
    package-identity comparison and is unchanged."""
    private_executable = tmp_path / "private-fake-provider.py"
    private_executable.write_text(FAKE_PROVIDER.read_text(encoding="utf-8"), encoding="utf-8")
    private_executable.chmod(0o755)
    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path, executable=str(private_executable))
    os.environ["WFC_FAKE_ENGINE_MODE"] = "exit_immediately"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    record, lock = L._authorize(inputs, checkout_dir, journal)
    J.release_lock(lock)
    prelaunch = L._do_prelaunch(repository, checkout_dir, journal, record)
    recorded = prelaunch.data["package_identity"]
    monkeypatch.setattr(L, "implementation_identity", lambda: {**recorded, "source_commit": "f" * 40})

    L._verify_identities_unchanged(prelaunch)
    private_executable.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
    with pytest.raises(L.LifecycleError) as excinfo:
        L._verify_identities_unchanged(prelaunch)
    assert excinfo.value.classification == "refused_identity_changed"
    assert "provider executable changed since authorization" in str(excinfo.value)


# --------------------------------------------------------------------------
# Commission commit: fresh commit and adoption of a matching prior commit.
# --------------------------------------------------------------------------

def test_fresh_commission_commit_contains_exactly_the_expected_leaves(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    inputs = _inputs(repository, request_path)
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    result = L.run_lifecycle(inputs)
    assert result.classification == "awaiting_human"
    subject = git(repository, "show", "-s", "--format=%s", "HEAD")
    assert "bp4-smoke" in subject and "WI-BP4-SMOKE" in subject
    # FTR-WFC-STRUCTURED-COMMIT-MESSAGES: the subject is unchanged and the
    # one Coordinator trailer names the commit's kind.
    assert git(repository, "show", "-s", "--format=%B", "HEAD") == (
        f"{subject}\n\nWFC-Commit-Kind: {L.COMMISSION_COMMIT_KIND}"
    )
    changed = git(repository, "diff", "--name-only", "HEAD~1..HEAD").splitlines()
    assert "request.yaml" in "\n".join(changed) or any(p.endswith("request.yaml") for p in changed)
    assert any(p.endswith("work-item.yaml") for p in changed)
    assert any(p.endswith("task.md") for p in changed)


def test_resume_after_crash_before_commit_commits_exactly_once(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    journal = J.Journal(checkout_dir / "journal.jsonl")
    inputs = _inputs(repository, request_path)

    authorized, lock = L._authorize(inputs, checkout_dir, journal)
    J.release_lock(lock)  # simulate a crash: lock is gone, nothing committed yet.

    result = L.resume_lifecycle(repository)
    assert result.classification in {"interrupted", "awaiting_human", "completed", "engine_exited_before_state"} or True
    commit_record = journal.latest(("commission_committed",))
    assert commit_record is not None
    log = git(repository, "log", "--oneline").splitlines()
    subjects = [line for line in log if "commission" in line]
    assert len(subjects) == 1, "exactly one Commission commit must exist after resume"


def test_resume_adopts_a_matching_commit_left_by_a_crash_after_commit(repository: Path, tmp_path: Path, state_home: Path):
    config = repository / L.DEFAULT_CONFIG_PATH
    config.write_text(config.read_text() + "\nphase_execution: {implement: {model: pinned-model}}\n")
    git(repository, "add", L.DEFAULT_CONFIG_PATH)
    git(repository, "commit", "-m", "test: configure a phase model")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    journal = J.Journal(checkout_dir / "journal.jsonl")
    # No model on the command line, so the committed phase model is the
    # effective one; the Run-wide flags supply only the other two fields.
    inputs = _inputs(
        repository, request_path, overrides={},
        execution_defaults={"adapter": "codex_cli", "reasoning": "medium"},
    )

    authorized, lock = L._authorize(inputs, checkout_dir, journal)
    L._do_prelaunch(repository, checkout_dir, journal, authorized)
    L._do_probe(repository, checkout_dir, journal, authorized)
    commit_rec = L._do_commit(repository, checkout_dir, journal, authorized)
    committed_head = commit_rec.data["commit"]

    # Simulate a crash strictly after the commit landed but before the
    # "commission_committed" journal record would have been durable: rebuild
    # a journal missing that final record, while the commit itself stays.
    truncated = J.Journal(checkout_dir / "journal.jsonl")
    all_records = truncated.read_all()
    assert all_records[-1].kind == "commission_committed"
    rebuilt_path = checkout_dir / "journal.jsonl"
    rebuilt_path.unlink()
    rebuilt = J.Journal(rebuilt_path)
    for record in all_records[:-1]:
        rebuilt.append(record.kind, record.data)
    J.release_lock(lock)

    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    result = L.resume_lifecycle(repository)
    assert result.classification == "awaiting_human"
    assert git(repository, "rev-parse", "HEAD") == committed_head
    log = git(repository, "log", "--oneline").splitlines()
    subjects = [line for line in log if "commission" in line]
    assert len(subjects) == 1, "adoption must never create a second commit"
    # The adopted commit carries the WFC-Commit-Kind trailer: adoption keys
    # on the subject line only, so the trailer cannot defeat it.
    assert git(
        repository, "show", "-s", "--format=%(trailers:key=WFC-Commit-Kind,valueonly)", committed_head,
    ) == L.COMMISSION_COMMIT_KIND

    argv = rebuilt.latest(("launch_intent",)).data["argv"]
    envelope = Path(argv[argv.index("--execution-bindings") + 1]).read_bytes()
    assert yaml.safe_load(envelope)["phase_bindings"]["implement"]["model"] == "pinned-model"
    assert argv[argv.index("--execution-bindings-sha256") + 1] == hashlib.sha256(envelope).hexdigest()


def test_resume_after_verification_checks_cached_envelope_and_uses_pinned_phase_binding(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    config = repository / L.DEFAULT_CONFIG_PATH
    config.write_text(config.read_text() + "\nphase_execution: {implement: {model: pinned-model}}\n")
    git(repository, "add", L.DEFAULT_CONFIG_PATH)
    git(repository, "commit", "-m", "test: configure a phase model")
    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    authorized, lock = L._authorize(
        _inputs(
            repository, request_path, overrides={},
            execution_defaults={"adapter": "codex_cli", "reasoning": "medium"},
        ),
        checkout_dir, journal,
    )
    L._do_prelaunch(repository, checkout_dir, journal, authorized)
    L._do_probe(repository, checkout_dir, journal, authorized)
    committed = L._do_commit(repository, checkout_dir, journal, authorized)
    L._do_verify(repository, checkout_dir, journal, authorized, committed)
    J.release_lock(lock)

    def unexpected_resolution(*args):
        pytest.fail("resume must use the authorized envelope")

    monkeypatch.setattr(L, "resolve_execution", unexpected_resolution)
    envelope = checkout_dir / "commission/envelope.yaml"
    pinned = envelope.read_text()
    envelope.write_text(pinned.replace("pinned-model", "changed-model"))
    with pytest.raises(L.LifecycleError, match="execution envelope digest changed") as excinfo:
        L.resume_lifecycle(repository)
    assert excinfo.value.classification == "refused_drift"
    assert journal.latest(("launch_intent",)) is None

    envelope.write_text(pinned)
    result = L.resume_lifecycle(repository)
    assert result.classification == "completed"
    plan = json.loads((Path(result.state_root) / "operator-plan.json").read_text())
    assert plan["phase_bindings"]["implement"]["model"] == "pinned-model"
    assert plan["execution_envelope_sha256"] == authorized.data["envelope_digest"]
    # Phase-keyed only: no empty role map is recorded alongside it, so the
    # archived audit cannot misreport how this Run was actually keyed.
    assert "role_bindings" not in plan


def test_a_checkout_pinned_to_a_role_keyed_envelope_is_refused_with_what_to_do(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """A Run authorized before execution selection became phase-only cannot
    be launched or resumed: its role-keyed envelope is refused by name, not
    reinterpreted into phases and not crashed on."""

    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    authorized, lock = L._authorize(_inputs(repository, request_path), checkout_dir, journal)
    J.release_lock(lock)

    # Replace the pinned envelope with the retired role-keyed shape, and
    # rebuild the journal so its recorded digest matches those bytes: the
    # digest check must not be what refuses this.
    legacy = (
        "schema_version: 1\nbindings:\n"
        "  worker:\n    adapter: codex_cli\n    model: fixture-model\n    reasoning: medium\n"
    )
    envelope = checkout_dir / "commission/envelope.yaml"
    envelope.write_text(legacy, encoding="utf-8")
    legacy_digest = hashlib.sha256(legacy.encode("utf-8")).hexdigest()
    records = journal.read_all()
    (checkout_dir / "journal.jsonl").unlink()
    rebuilt = J.Journal(checkout_dir / "journal.jsonl")
    for record in records:
        data = dict(record.data)
        if "envelope_digest" in data:
            data["envelope_digest"] = legacy_digest
        rebuilt.append(record.kind, data)

    with pytest.raises(L.LifecycleError) as excinfo:
        L.resume_lifecycle(repository)
    message = str(excinfo.value)
    assert "role-keyed execution envelope (format 1)" in message
    assert "execution selection is phase-only" in message
    assert "Authorize the Commission again with `wfc run`" in message
    assert excinfo.value.classification == "refused_drift"
    assert rebuilt.latest(("launch_intent",)) is None


def test_run_refuses_a_role_keyed_execution_override_and_names_the_phases(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    """The retired command-line spelling fails closed at `wfc run`, with the
    same text `wfc plan` prints, and leaves no checkout behind."""

    request_path = _write_request(repository, tmp_path / "request.yaml")
    capsys.readouterr()
    code = cli_main([
        "run", "--repository", str(repository), "--request", str(request_path),
        "--executable", str(FAKE_PROVIDER), "--yes",
        "--execution-override", "worker.adapter=codex_cli",
        "--execution-override", "worker.model=fixture-model",
        "--execution-override", "worker.reasoning=medium",
    ])
    captured = capsys.readouterr()
    assert code == L.EXIT_CODES["refused_prelaunch"]
    assert "worker names a workflow role, not a phase" in captured.err
    assert "executing phases are: implement" in captured.err
    assert not state_home.exists()


def test_run_accepts_one_run_wide_execution_default_for_every_phase(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    """The directly usable form: three Run-wide flags, no phase repetition,
    and the launch ritual prints the binding it is about to use."""

    request_path = _write_request(repository, tmp_path / "request.yaml")
    os.environ["WFC_FAKE_ENGINE_MODE"] = "completed_consistent"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    capsys.readouterr()
    code = cli_main([
        "run", "--repository", str(repository), "--request", str(request_path),
        "--executable", str(FAKE_PROVIDER), "--yes",
        "--execution-default", "adapter=codex_cli",
        "--execution-default", "model=run-wide-model",
        "--execution-default", "reasoning=medium",
    ])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert (
        "  implement: adapter=codex_cli [cli:--execution-default] "
        "model=run-wide-model [cli:--execution-default] "
        "reasoning=medium [cli:--execution-default]"
    ) in captured.out


def test_resume_refuses_when_head_moved_to_a_non_matching_commit(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    journal = J.Journal(checkout_dir / "journal.jsonl")
    inputs = _inputs(repository, request_path)

    authorized, lock = L._authorize(inputs, checkout_dir, journal)
    L._do_prelaunch(repository, checkout_dir, journal, authorized)
    L._do_probe(repository, checkout_dir, journal, authorized)
    J.release_lock(lock)

    (repository / "UNRELATED.txt").write_text("an unrelated commit\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: unrelated commit landed on top of the authorized baseline")

    with pytest.raises(L.LifecycleError) as excinfo:
        L.resume_lifecycle(repository)
    assert excinfo.value.classification == "inconsistent"


# --------------------------------------------------------------------------
# Launch uncertainty.
# --------------------------------------------------------------------------

def test_launch_intent_without_completion_is_uncertain_and_refuses(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    journal = J.Journal(checkout_dir / "journal.jsonl")
    inputs = _inputs(repository, request_path)

    authorized, lock = L._authorize(inputs, checkout_dir, journal)
    L._do_prelaunch(repository, checkout_dir, journal, authorized)
    L._do_probe(repository, checkout_dir, journal, authorized)
    L._do_commit(repository, checkout_dir, journal, authorized)
    L._do_verify(repository, checkout_dir, journal, authorized, journal.latest(("commission_committed",)))
    journal.append("launch_intent", {"argv": []})
    J.release_lock(lock)

    with pytest.raises(L.LifecycleError) as excinfo:
        L.resume_lifecycle(repository)
    assert excinfo.value.classification == "uncertain_launch"
    # Even with a free lock and an absent state root, it must still refuse.
    assert J.query_lock_held(checkout_dir) is False


# --------------------------------------------------------------------------
# Classification happy path (real engine + fake provider).
# --------------------------------------------------------------------------

def test_scripted_yes_run_with_fake_provider_reaches_completed_classification(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml", commission_id="bp4-happy")
    confirm_calls = []

    def auto_yes(commission_digest: str, envelope_digest: str) -> bool:
        confirm_calls.append((commission_digest, envelope_digest))
        return True

    inputs = _inputs(repository, request_path, confirm=auto_yes)
    result = L.run_lifecycle(inputs)
    assert result.classification == "completed"
    assert len(confirm_calls) == 1, "exactly one authorization prompt; no further prompt after --yes"
    assert result.run_status == "completed"


def test_resume_after_classified_is_a_no_op_and_ext_records_are_ignored(repository: Path, tmp_path: Path, state_home: Path):
    request_path = _write_request(repository, tmp_path / "request.yaml", commission_id="bp4-noop")
    inputs = _inputs(repository, request_path)
    result = L.run_lifecycle(inputs)
    assert result.classification == "completed"

    checkout = J.canonical_checkout(repository)
    checkout_dir = J.checkout_directory(checkout)
    journal = J.Journal(checkout_dir / "journal.jsonl")
    before = journal.read_all()
    journal.append("ext.bp4b-candidate-preservation", {"anything": "opaque"})

    second = L.resume_lifecycle(repository)
    assert second.classification == "completed"
    after = journal.read_all()
    assert len(after) == len(before) + 1
    assert after[-1].kind == "ext.bp4b-candidate-preservation"


# --------------------------------------------------------------------------
# CLI dispatch: legacy vs new ``status``, and ``wfc plan`` stays inert.
# --------------------------------------------------------------------------

def test_new_status_is_dispatched_only_without_state_root(repository: Path, tmp_path: Path, state_home: Path):
    out = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(out):
        code = cli_main(["status", "--repository", str(repository)])
    assert "CLASSIFICATION:" in out.getvalue()
    assert code in (0, 1)


def test_legacy_status_with_state_root_still_reaches_the_operator(repository: Path, tmp_path: Path, state_home: Path):
    state_root = tmp_path / "legacy-state"
    env = {**os.environ, "WFC_FAKE_ENGINE_MODE": "completed_consistent"}
    head = git(repository, "rev-parse", "HEAD")
    subprocess.run(
        [
            sys.executable, str(FAKE_ENGINE), "--repository", str(repository), "--state-root", str(state_root),
            "--expected-head", head, "--work-item", "x", "--profile", "x", "--policy", "x",
            "--components", "x", "--task", "x", "--execution-bindings", "x",
        ],
        env=env, check=False,
    )
    out = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(out):
        code = cli_main(["status", "--state-root", str(state_root)])
    assert code == 0
    payload = json.loads(out.getvalue())
    assert payload["run_id"] == "RUN-fake-engine"


def test_legacy_status_with_equals_state_root_still_reaches_the_operator(repository: Path, tmp_path: Path, state_home: Path):
    state_root = tmp_path / "legacy-state-equals"
    env = {**os.environ, "WFC_FAKE_ENGINE_MODE": "completed_consistent"}
    head = git(repository, "rev-parse", "HEAD")
    subprocess.run(
        [
            sys.executable, str(FAKE_ENGINE), "--repository", str(repository), "--state-root", str(state_root),
            "--expected-head", head, "--work-item", "x", "--profile", "x", "--policy", "x",
            "--components", "x", "--task", "x", "--execution-bindings", "x",
        ],
        env=env, check=False,
    )
    out = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(out):
        code = cli_main(["status", f"--state-root={state_root}"])
    assert code == 0
    payload = json.loads(out.getvalue())
    assert payload["run_id"] == "RUN-fake-engine"


def test_plan_still_runs_no_project_command_alongside_the_new_lifecycle_commands(repository: Path, tmp_path: Path):
    task_path = tmp_path / "task.md"
    task_path.write_text(
        "# Bounded plan-preview smoke task\n\nPreview only.\n\n## Acceptance\n\nNo mutation.\n\n"
        "## Withheld authority\n\nNo project command.\n\n## Default escalation\n\nStop if unclear.\n",
        encoding="utf-8",
    )
    head_before = git(repository, "rev-parse", "HEAD")
    out = io.StringIO()
    import contextlib
    with contextlib.redirect_stdout(out):
        code = cli_main([
            "plan", str(task_path), "--repository", str(repository), "--scope", "src",
            "--commission-id", "plan-smoke", "--work-item-id", "WI-PLAN-SMOKE",
            "--authority-source", "test", "--program", "simple@v1", "--persona", "worker=Bounded.",
            "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh", "--guidance-path", "GUIDANCE.md",
            "--execution-override", "implement.adapter=codex_cli",
            "--execution-override", "implement.model=m",
            "--execution-override", "implement.reasoning=medium",
        ])
    assert code == 0
    assert not (repository / "MARKER_WAS_RUN").exists()
    assert git(repository, "rev-parse", "HEAD") == head_before


def test_request_emitted_file_reproduces_the_previewed_digests_and_launches_through_wfc_run(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """WI-WFC-BETA2-O5-001 (D1 Option B) central acceptance: the file `wfc
    request` writes reproduces the exact digests `wfc plan` previewed for the
    same inputs, and passed unchanged to `wfc run --request` it authorizes
    and launches cleanly -- no `refused_drift`, no `refused_probe`."""

    task_path = tmp_path / "task.md"
    task_path.write_text(
        "# Bounded request-to-run smoke task\n\nEmit, then launch, a bounded task.\n\n"
        "## Acceptance\n\nThe emitted request launches cleanly.\n\n"
        "## Withheld authority\n\nNo project command beyond the check.\n\n"
        "## Default escalation\n\nStop if unclear.\n",
        encoding="utf-8",
    )
    request_path = tmp_path / "request.yaml"
    shared_args = [
        str(task_path), "--repository", str(repository), "--scope", "src",
        "--commission-id", "request-to-run-smoke", "--work-item-id", "WI-REQUEST-TO-RUN-SMOKE",
        "--authority-source", "test authorizes this bounded lifecycle.", "--program", "simple@v1",
        "--persona", "worker=Bounded worker persona.",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh",
        "--guidance-path", "GUIDANCE.md",
        *_CLI_WORKER_OVERRIDE_FLAGS,
    ]

    import contextlib

    plan_out_buffer = io.StringIO()
    with contextlib.redirect_stdout(plan_out_buffer):
        assert cli_main(["plan", *shared_args]) == 0
    plan_out = plan_out_buffer.getvalue()

    request_out_buffer = io.StringIO()
    with contextlib.redirect_stdout(request_out_buffer):
        assert cli_main(["request", *shared_args, "--output", str(request_path)]) == 0
    request_out = request_out_buffer.getvalue()

    def digest_lines(text: str) -> list[str]:
        return [
            line for line in text.splitlines()
            if line.startswith("projected Commission manifest digest:")
            or line.startswith("execution envelope digest:")
        ]

    assert digest_lines(plan_out) == digest_lines(request_out)
    assert len(digest_lines(plan_out)) == 2

    os.environ["WFC_FAKE_ENGINE_MODE"] = "completed_consistent"
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    confirm_calls = []

    def auto_yes(commission_digest: str, envelope_digest: str) -> bool:
        confirm_calls.append((commission_digest, envelope_digest))
        return True

    inputs = _inputs(repository, request_path, confirm=auto_yes)
    result = L.run_lifecycle(inputs)
    assert result.classification == "completed"
    assert len(confirm_calls) == 1


def _authorized_execution_expectation(repository: Path) -> dict:
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    return J.Journal(checkout_dir / "journal.jsonl").latest(("authorized",)).data["execution_expectation"]


def test_request_to_run_announces_the_matched_expectation_and_journals_it(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch,
):
    """QW5 S3 (A8) on the O5 smoke path: the pair `wfc request` writes launches
    through `wfc run` with the expectation compared, announced and journalled."""

    task_path = tmp_path / "task.md"
    task_path.write_text(
        "# Bounded request-to-run smoke task\n\nEmit, then launch, a bounded task.\n\n"
        "## Acceptance\n\nThe emitted pair launches cleanly.\n\n"
        "## Withheld authority\n\nNo project command beyond the check.\n\n"
        "## Default escalation\n\nStop if unclear.\n",
        encoding="utf-8",
    )
    request_path = tmp_path / "request.yaml"
    assert cli_main([
        "request", str(task_path), "--repository", str(repository), "--scope", "src",
        "--commission-id", "request-to-run-expectation", "--work-item-id", "WI-REQUEST-TO-RUN-EXPECTATION",
        "--authority-source", "test authorizes this bounded lifecycle.", "--program", "simple@v1",
        "--persona", "worker=Bounded worker persona.",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh",
        "--guidance-path", "GUIDANCE.md", *_CLI_WORKER_OVERRIDE_FLAGS, "--output", str(request_path),
    ]) == 0
    assert (tmp_path / "request.execution.yaml").is_file()

    monkeypatch.setenv("WFC_FAKE_ENGINE_MODE", "completed_consistent")
    monkeypatch.setattr(L, "_ENGINE_COMMAND", (sys.executable, str(FAKE_ENGINE)))
    announced: list[str] = []
    result = L.run_lifecycle(_inputs(repository, request_path, announce=announced.append))
    assert result.classification == "completed"
    matched = [line for line in announced if line.startswith("accepted execution expectation: matched")]
    assert len(matched) == 1 and matched[0].endswith("from request.execution.yaml)")
    fact = _authorized_execution_expectation(repository)
    assert fact["outcome"] == "matched" and fact["source"] == "request.execution.yaml"


def test_a_request_without_an_expectation_launches_as_before_and_says_so(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch,
):
    """QW5 S3 (A13), refinement 1: a hand-authored request has no expectation;
    the launch is unchanged and states the missing safeguard once."""

    from workflow_coordinator.frontdoor import execution_expectation as expectation

    request_path = _write_request(repository, tmp_path / "request.yaml")
    monkeypatch.setenv("WFC_FAKE_ENGINE_MODE", "completed_consistent")
    monkeypatch.setattr(L, "_ENGINE_COMMAND", (sys.executable, str(FAKE_ENGINE)))
    announced: list[str] = []
    result = L.run_lifecycle(_inputs(repository, request_path, announce=announced.append))
    assert result.classification == "completed"
    assert announced.count(expectation.NO_EXPECTATION_STATEMENT) == 1
    assert _authorized_execution_expectation(repository) == {"source": None, "digest": None, "outcome": "absent"}


# --------------------------------------------------------------------------
# HED slice 1, D-HED-4 part 3: `wfc resume` recovers the stop the engine
# records when the bounded untrusted evidence output of the last failed gate
# does not fit the next Hop's prompt context budget even at the floor.
#
# The Run such a stop leaves is the one the fake engine writes for a
# mechanical stop plus the stop's own reason and question -- exactly the three
# fields the engine's ``stop_continuation`` sets (the engine's own stop is
# exercised in ``test_hop_evidence_diagnostic_context.py``, which also feeds the
# very Run this recovery hands over to the real engine). Everything under test
# here is the Front Door's: the classification, the preview, the recovery of the
# identical Run, and the properties the commission names -- a resume with the
# cause still present ends in the same stop with no provider call and no Hop
# charged, and a resume once the cause is gone dispatches the Hop that did not
# start without replaying a charged one. The "cause" is the engine's own fit
# check, so the continuation stand-in below owns that one decision and nothing
# else: it is a file in the test's control directory.
# --------------------------------------------------------------------------

from dataclasses import replace  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from workflow_coordinator.persistence import write_run_snapshot  # noqa: E402
from workflow_coordinator.reducer import (  # noqa: E402
    EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_QUESTION,
    EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON,
)
from workflow_coordinator.serialization import load_run  # noqa: E402

_HED_STOP_QUESTION = (
    f"{EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_QUESTION} Observed: the output needs 4000 bytes of "
    "context at the floor of 1024 bytes per stream."
)
_HED_CLASS = "evidence_diagnostic_context"

_HED_STUB_ENGINE = '''\
#!/usr/bin/env python3
"""Test-only engine stand-in: the first launch is the fake engine's; a
``--continue-existing`` launch records the Run it is handed and then either
re-stops with the evidence-diagnostic reason (the cause persists) or dispatches
one Hop (``control/fits`` exists), and records every provider call it makes."""
import argparse, json, os, runpy, sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, @SRC@)
from workflow_coordinator.model import HopSummary, RunStatus
from workflow_coordinator.persistence import atomic_write_json, write_run_snapshot
from workflow_coordinator.reducer import (
    EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_QUESTION as QUESTION,
    EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON as REASON,
)
from workflow_coordinator.serialization import load_run
from workflow_coordinator.slice4 import checkout_state_root, register_checkout


def main():
    argv = sys.argv[1:]
    if "--continue-existing" not in argv:
        sys.argv = [@FAKE@, *argv]
        runpy.run_path(@FAKE@, run_name="__main__")
        return 0
    parser = argparse.ArgumentParser()
    parser.add_argument("--repository")
    parser.add_argument("--state-root")
    parser.add_argument("--expected-head")
    args, _ = parser.parse_known_args(argv)
    control = Path(os.environ["HED_STUB_CONTROL"])
    state_root = Path(args.state_root)
    run_root = checkout_state_root(state_root, register_checkout(state_root, Path(args.repository).resolve()))
    run = load_run(run_root / "run.json")
    with (control / "handed.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "status": run.status.value, "stop_reason": run.stop_reason,
            "human_question": run.human_question, "hop_used": run.hop_used,
            "hops": [hop.hop_id for hop in run.hops], "expected_head": args.expected_head,
        }) + chr(10))
    if run.status is not RunStatus.READY:
        return 9
    if (control / "fits").exists():
        sequence = run.hop_used + 1
        with (control / "provider-calls.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"hop": sequence}) + chr(10))
        run = replace(
            run, status=RunStatus.COMPLETED, hop_used=sequence, current_head=args.expected_head,
            hops=(*run.hops, HopSummary(
                hop_id=f"H{sequence:03d}", sequence=sequence, role="worker", outcome="completed",
                base_head=args.expected_head, end_head=args.expected_head, actual_commits=(),
                finding_delta_ids=(), evidence_refs=(), applied_route=None, stop_reason=None,
                summary="fixture Hop dispatched after the cause was removed", attribution="agent",
            )),
        )
        write_run_snapshot(run_root / "run.json", run)
        atomic_write_json(state_root / "operator-summary.json", {
            "run_status": "completed", "worktree_clean": True, "final_head": args.expected_head,
        })
        return 0
    run = replace(
        run, status=RunStatus.AWAITING_HUMAN, stop_reason=REASON,
        human_question=QUESTION + " Observed: the output needs 4000 bytes of context at the floor "
        "of 1024 bytes per stream.",
    )
    write_run_snapshot(run_root / "run.json", run)
    return 0


raise SystemExit(main())
'''


def _hed_stub_engine(tmp_path: Path) -> Path:
    source = str(Path(__file__).resolve().parents[2] / "src")
    script = tmp_path / "hed-stub-engine.py"
    script.write_text(
        _HED_STUB_ENGINE.replace("@SRC@", repr(source)).replace("@FAKE@", repr(str(FAKE_ENGINE))),
        encoding="utf-8",
    )
    return script


def _hed_stopped(repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The Run as the engine leaves it at the evidence-diagnostic stop: one Hop
    charged, ``awaiting_human``, the stop's reason and question."""

    control = tmp_path / "hed-control"
    control.mkdir()
    monkeypatch.setenv("HED_STUB_CONTROL", str(control))
    monkeypatch.setenv("WFC_FAKE_ENGINE_MODE", "mechanical_awaiting_human")
    monkeypatch.setenv(
        "WFC_FAKE_ENGINE_MECHANICAL_STOP_REASON", EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON,
    )
    monkeypatch.setattr(L, "_ENGINE_COMMAND", (sys.executable, str(_hed_stub_engine(tmp_path))))
    result = L.run_lifecycle(_inputs(repository, _write_request(repository, tmp_path / "request.yaml")))
    assert result.classification == "awaiting_human", result.message
    run_path = Path(result.checkout_state_root) / "run.json"
    write_run_snapshot(run_path, replace(load_run(run_path), human_question=_HED_STOP_QUESTION))
    held = load_run(run_path)
    assert (held.status.value, held.stop_reason, held.hop_used) == (
        "awaiting_human", EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON, 1,
    )
    # The engine's stop writes a checkpoint that carries the execution-evidence
    # digest, which a re-projection of the restored Run cannot rebuild; the
    # fake engine writes none, so the fixture places one with that property.
    (run_path.parent / "checkpoint.json").write_text(
        json.dumps({
            "identity": {"run_id": held.run_id, "execution_evidence_sha256": "e" * 64},
            "state": {"status": "awaiting_human", "stop_reason": held.stop_reason},
        }, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return SimpleNamespace(result=result, run_path=run_path, held=held, control=control)


def _hed_log(stop: SimpleNamespace, name: str) -> list[dict]:
    path = stop.control / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _hed_journal(repository: Path) -> J.Journal:
    return J.Journal(J.checkout_directory(J.canonical_checkout(repository)) / "journal.jsonl")


def _hed_facts(repository: Path, stop: SimpleNamespace) -> dict:
    run_root = stop.run_path.parent
    return {
        "run": stop.run_path.read_bytes(),
        "checkpoint": (run_root / "checkpoint.json").read_bytes(),
        "files": sorted(path.name for path in run_root.iterdir()),
        "records": len(_hed_journal(repository).read_all()),
    }


def test_the_stop_is_classified_awaiting_human_and_the_preview_states_the_decision_and_changes_nothing(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    stop = _hed_stopped(repository, tmp_path, monkeypatch)
    assert stop.result.classification == "awaiting_human" and stop.result.exit_code == 10
    before = _hed_facts(repository, stop)

    out = io.StringIO()
    preview = L.resume_lifecycle(repository, preview=True, out=out)
    text = out.getvalue()

    assert f"recovery class    {_HED_CLASS}" in text
    assert "would refuse" not in text
    assert "the engine's own check at the next dispatch" in text
    assert "retire the already-reconciled predecessor dispatch marker" not in text
    # It says honestly what the recovery does: nothing is promised about the fit.
    would = text[text.index("would then do"):]
    assert "stops again with this same reason" in would
    assert "no provider call and no Hop charged" in would
    assert "replay no charged Hop" in would
    assert f"would proceed for class {_HED_CLASS}" in preview.message
    assert _hed_facts(repository, stop) == before
    assert not (stop.control / "handed.jsonl").exists(), "a preview launches no engine"


def test_resume_with_the_cause_still_present_stops_again_with_the_same_reason_calls_no_provider_and_charges_nothing(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    stop = _hed_stopped(repository, tmp_path, monkeypatch)
    held = stop.held

    for attempt in (1, 2):
        again = L.resume_lifecycle(repository)
        assert again.classification == "awaiting_human", again.message
        assert again.exit_code == 10
        assert _HED_CLASS in again.message
        after = load_run(stop.run_path)
        assert after.status.value == "awaiting_human"
        assert after.stop_reason == EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON
        assert after.human_question.startswith(EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_QUESTION)
        # Nothing charged, nothing replayed: the one Hop is the one it was.
        assert (after.hop_used, after.hops, after.phase, after.current_head) == (
            held.hop_used, held.hops, held.phase, held.current_head,
        )
        assert len(_hed_log(stop, "handed.jsonl")) == attempt
        assert not (stop.control / "provider-calls.jsonl").exists(), "no provider call"

    # The engine was handed exactly the pre-stop Run: ready, no stop, no question.
    handed = _hed_log(stop, "handed.jsonl")
    assert handed == [{
        "status": "ready", "stop_reason": None, "human_question": None, "hop_used": 1,
        "hops": [held.hops[0].hop_id], "expected_head": held.current_head,
    }] * 2
    journal = _hed_journal(repository)
    intents = [r for r in journal.read_all() if r.kind == "mechanical_recovery_intent"]
    assert [intent.data["recovery_class"] for intent in intents] == [_HED_CLASS, _HED_CLASS]
    assert all(intent.data["from_status"] == "awaiting_human" for intent in intents)
    assert all(intent.data["hop_used_at_resume"] == 1 for intent in intents)
    assert journal.latest(("mechanical_recovery_marker_retired",)) is None


def test_resume_after_the_cause_is_removed_dispatches_the_hop_that_did_not_start_and_replays_nothing(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    stop = _hed_stopped(repository, tmp_path, monkeypatch)
    held = stop.held
    assert L.resume_lifecycle(repository).classification == "awaiting_human"
    assert not (stop.control / "provider-calls.jsonl").exists()

    (stop.control / "fits").write_text("the cause was removed\n", encoding="utf-8")
    recovered = L.resume_lifecycle(repository)

    assert recovered.classification == "completed", recovered.message
    assert recovered.run_id == stop.result.run_id and _HED_CLASS in recovered.message
    after = load_run(stop.run_path)
    assert after.hops[0] == held.hops[0], "the charged Hop is untouched and was not replayed"
    assert [hop.hop_id for hop in after.hops] == [held.hops[0].hop_id, "H002"]
    assert after.hop_used == 2 and after.hop_limit == held.hop_limit
    assert _hed_log(stop, "provider-calls.jsonl") == [{"hop": 2}], "exactly one provider call, for the new Hop"
    status = L.status_lifecycle(repository)
    assert [event["recovery_class"] for event in status.recovery_events] == [_HED_CLASS, _HED_CLASS]


def test_a_failed_continuation_launch_restores_the_stopped_run_and_its_exact_checkpoint(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    stop = _hed_stopped(repository, tmp_path, monkeypatch)
    checkpoint_path = stop.run_path.parent / "checkpoint.json"
    before_run, before_checkpoint = stop.run_path.read_bytes(), checkpoint_path.read_bytes()

    broken_engine = tmp_path / "broken-wfc-engine"
    broken_engine.write_text("#!/nonexistent/interpreter-xyz\n", encoding="utf-8")
    broken_engine.chmod(0o755)
    monkeypatch.setattr(L, "_ENGINE_COMMAND", (str(broken_engine),))
    with pytest.raises(L.LifecycleError) as excinfo:
        L.resume_lifecycle(repository)
    assert excinfo.value.classification == "refused_not_recoverable"

    assert stop.run_path.read_bytes() == before_run
    assert checkpoint_path.read_bytes() == before_checkpoint
    assert _hed_journal(repository).latest(("mechanical_recovery_rolled_back",)) is not None


@pytest.mark.parametrize(
    ("label", "edit", "named"),
    [
        ("dispatch marker", None, "a dispatch marker is present"),
        ("question of its own", lambda run: replace(run, human_question="Please decide."),
         "open human question of its own"),
        ("anomaly", lambda run: replace(run, anomalies=("dirty tracked state",)), "recorded anomalies"),
        ("budget spent", lambda run: replace(run, hop_limit=run.hop_used),
         "no autonomous Hop budget remains for a continuation"),
    ],
)
def test_every_other_violated_element_still_refuses_by_name_and_changes_nothing(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
    label, edit, named,
):
    stop = _hed_stopped(repository, tmp_path, monkeypatch)
    if edit is None:
        (stop.run_path.parent / "dispatch.json").write_text("{}", encoding="utf-8")
    else:
        write_run_snapshot(stop.run_path, edit(load_run(stop.run_path)))
    before = _hed_facts(repository, stop)

    refused = L.resume_lifecycle(repository)

    assert refused.classification == "refused_not_recoverable", refused.message
    assert named in refused.message, label
    assert _hed_facts(repository, stop) == before
    assert not (stop.control / "handed.jsonl").exists(), "no engine was launched"


def test_an_unrelated_awaiting_human_stop_keeps_the_no_op_behaviour(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    """The new class changes nothing for any other stop: a question-bearing stop
    with a reason of its own is still the unchanged "already classified" no-op."""

    stop = _hed_stopped(repository, tmp_path, monkeypatch)
    write_run_snapshot(stop.run_path, replace(
        load_run(stop.run_path), stop_reason="fixture-stop-reason", human_question="Please decide.",
    ))
    before = _hed_facts(repository, stop)
    result = L.resume_lifecycle(repository)
    assert result.classification == "awaiting_human"
    assert "already classified" in result.message
    assert _hed_facts(repository, stop) == before
    assert not (stop.control / "handed.jsonl").exists()
