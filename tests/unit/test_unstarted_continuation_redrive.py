"""BUG-WFC-EXTEND-BUDGET-CONTINUATION-PREFLIGHT-GAP, narrow variant: `wfc resume`
re-drives a Run a Coordinator continuation left unstarted.

`wfc extend-budget` records its grant and spawns the continuation engine before
any engine-side preflight can run. An engine that refuses before it starts (the
real one, for example, when ``WFC_BOUNDARY_AUTHENTICATION_PATH`` is unset)
leaves the Run ``ready`` with the grant recorded, no dispatch marker and no
newly charged Hop, classified ``interrupted``. These tests pin that stranded
shape, the re-drive that heals it without writing any Run state, every negative
gate, the idempotence of a repeated refusal, and that no charged Hop is ever
refunded. The engine is the fake-engine fixture; its ``not_started_refusal``
modes reproduce the refusal's observable effect (exit 1, state untouched), not
the real preflight, whose own behaviour is unchanged by this slice.

Self-contained on purpose: the existing characterization files stay untouched.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.frontdoor import journal as J
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.cli import main as cli_main
from workflow_coordinator.model import DispatchMarker, Run, RunStatus, SemanticStop
from workflow_coordinator.persistence import write_dispatch_marker, write_run_snapshot
from workflow_coordinator.reducer import diagnose_unstarted_continuation_redrive_eligibility
from workflow_coordinator.serialization import load_run

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bp4"
FAKE_PROVIDER = FIXTURES / "fake_provider.py"
FAKE_ENGINE = FIXTURES / "fake_engine.py"

ADMITTED_HOPS = 8
CONFIG_CEILING = 10
GRANT = 2

AUTHORITY = (
    "Maintainer instruction in this session on 2026-12-29: add one correction "
    "cycle so the open broad review can finish; do not widen scope."
)


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _restore_engine_command():
    original = L._ENGINE_COMMAND
    yield
    L._ENGINE_COMMAND = original


@pytest.fixture(autouse=True)
def _clear_fake_engine_env():
    yield
    for name in (
        "WFC_FAKE_ENGINE_MODE", "WFC_FAKE_ENGINE_CONTINUE_MODE", "WFC_FAKE_ENGINE_RUN_ID",
        "WFC_FAKE_ENGINE_BUDGET_HOPS", "WFC_FAKE_ENGINE_COUNTER_FILE",
    ):
        os.environ.pop(name, None)


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home / "wfc"


@pytest.fixture
def evidence_path(tmp_path: Path) -> Path:
    return tmp_path / "evidence"


@pytest.fixture
def repository(tmp_path: Path, evidence_path: Path) -> Path:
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
        "--evidence-repository", str(evidence_path),
        "--max-autonomous-hops", str(CONFIG_CEILING),
    ]) == 0
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repo


def _write_request(repository: Path, path: Path) -> Path:
    head = git(repository, "rev-parse", "HEAD")
    data = {
        "schema_version": 1, "commission_id": "wfc-redrive", "work_item_id": "WI-REDRIVE",
        "authority_source": "test authorizes this bounded lifecycle.",
        "program": {"id": "simple", "revision": "v1"},
        "task": {
            "title": "redrive task", "body": "exercise the unstarted-continuation re-drive",
            "acceptance": "task-check passes", "withheld_authority": "none beyond scope",
            "escalation_default": "stop on ambiguity",
        },
        "scope": ["src"], "personas": {"worker": "Bounded worker persona."},
        "evidence": {"argv": ["sh", "checks/check.sh"], "timeout_seconds": 60},
        "max_autonomous_hops": ADMITTED_HOPS, "durable_artifacts": {},
        "guidance": {"path": "GUIDANCE.md", "source_commit": head},
    }
    path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


_OVERRIDES = {"implement": {"adapter": "codex_cli", "model": "fixture-model", "reasoning": "medium"}}


def _inputs(repository: Path, request_path: Path) -> L.RunInputs:
    return L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
        target_dir=None, overrides=_OVERRIDES, executable=str(FAKE_PROVIDER),
        hop_timeout_seconds=60.0, confirm=lambda a, b: True,
    )


def _run_with_fake_engine(repository: Path, tmp_path: Path, mode: str) -> L.LifecycleResult:
    os.environ["WFC_FAKE_ENGINE_MODE"] = mode
    os.environ["WFC_FAKE_ENGINE_BUDGET_HOPS"] = str(ADMITTED_HOPS)
    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    request_path = _write_request(repository, tmp_path / "request.yaml")
    return L.run_lifecycle(_inputs(repository, request_path))


def _budget_stopped(repository: Path, tmp_path: Path) -> L.LifecycleResult:
    result = _run_with_fake_engine(repository, tmp_path, "budget_exhausted")
    assert result.classification == "awaiting_human_budget", result.message
    return result


def _checkout_dir_and_journal(repository: Path) -> tuple[Path, J.Journal]:
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    return checkout_dir, J.Journal(checkout_dir / "journal.jsonl")


def _run_path(result: L.LifecycleResult) -> Path:
    return Path(result.checkout_state_root) / "run.json"


def _extend(repository: Path, *, preview: bool = False, out=None):
    return L.extend_budget_lifecycle(
        repository, additional_hops=GRANT, authority=AUTHORITY, preview=preview, out=out,
    )


def _stranded(
    repository: Path, tmp_path: Path, *, mode: str = "not_started_refusal",
) -> L.LifecycleResult:
    """The state the old behaviour leaves: a granted extension whose
    continuation engine refused before it started."""

    stopped = _budget_stopped(repository, tmp_path)
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = mode
    extended = _extend(repository)
    assert extended.classification == "interrupted", extended.message
    return stopped


def _bytes(result: L.LifecycleResult) -> tuple[bytes, bytes | None]:
    """The Run record's and the checkpoint's exact bytes (the fixture engine
    writes no checkpoint of its own, so before a grant there may be none)."""

    root = Path(result.checkout_state_root)
    checkpoint = root / "checkpoint.json"
    return (root / "run.json").read_bytes(), checkpoint.read_bytes() if checkpoint.exists() else None


def _kinds_since(journal: J.Journal, before: int) -> list[str]:
    return [record.kind for record in journal.read_all()[before:]]


def _resume(repository: Path) -> L.LifecycleResult:
    return L.resume_lifecycle(repository)


def _preview(repository: Path) -> tuple[L.LifecycleResult, str]:
    out = io.StringIO()
    result = L.resume_lifecycle(repository, preview=True, out=out)
    return result, out.getvalue()


def _assert_not_redriven(journal: J.Journal, before: int) -> None:
    kinds = _kinds_since(journal, before)
    assert "mechanical_recovery_intent" not in kinds
    assert "mechanical_recovery_launch_intent" not in kinds
    assert "mechanical_recovery_launch_spawned" not in kinds


# --------------------------------------------------------------------------
# 1. The defect reproduction: the stranded shape.
# --------------------------------------------------------------------------

def test_an_engine_refusing_before_it_starts_strands_the_run_with_the_grant_kept(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped = _stranded(repository, tmp_path)
    run_path = _run_path(stopped)
    run = load_run(run_path)

    assert run.status is RunStatus.READY
    assert run.hop_used == ADMITTED_HOPS and run.hop_limit == ADMITTED_HOPS + GRANT
    assert [grant.additional_hops for grant in run.budget_extensions] == [GRANT]
    assert run.stop_reason is None
    assert not (run_path.parent / "dispatch.json").exists()

    _, journal = _checkout_dir_and_journal(repository)
    kinds = [record.kind for record in journal.read_all()]
    start = max(index for index, kind in enumerate(kinds) if kind == "budget_extension_intent")
    assert kinds[start:start + 5] == [
        "budget_extension_intent", "budget_extension_granted",
        "budget_extension_launch_intent", "budget_extension_launch_spawned", "classified",
    ]
    assert journal.latest(("classified",)).data["classification"] == "interrupted"
    assert journal.latest(("budget_extension_rolled_back",)) is None
    assert len(L.status_lifecycle(repository).budget_extensions) == 1


def test_a_second_extension_is_still_refused_and_the_refusal_names_the_way_out(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped = _stranded(repository, tmp_path)
    before = _bytes(stopped)
    _, journal = _checkout_dir_and_journal(repository)
    records = len(journal.read_all())

    refused = _extend(repository)
    assert refused.classification == "refused_budget_extension"
    assert "not awaiting_human_budget: interrupted" in refused.message
    assert "wfc resume --preview" in refused.message
    assert "WFC_BOUNDARY_AUTHENTICATION_PATH" in refused.message
    assert _bytes(stopped) == before
    assert len(journal.read_all()) == records  # no double grant, nothing recorded
    assert len(L.status_lifecycle(repository).budget_extensions) == 1


def test_the_extension_confirmation_states_the_environment_requirement(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped = _budget_stopped(repository, tmp_path)
    before = _bytes(stopped)
    out = io.StringIO()

    result = _extend(repository, preview=True, out=out)
    assert result.classification == L.BUDGET_EXTENSION_PREVIEW_CLASSIFICATION
    block = out.getvalue()
    assert "BUDGET EXTENSION (recorded maintainer authority)" in block
    assert "WFC_BOUNDARY_AUTHENTICATION_PATH" in block
    assert "`wfc resume`" in block
    assert _bytes(stopped) == before


# --------------------------------------------------------------------------
# 2. The re-drive: the preview names it, and `wfc resume` performs it.
# --------------------------------------------------------------------------

def test_the_preview_names_the_redrive_and_changes_nothing(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    stopped = _stranded(repository, tmp_path)
    before = _bytes(stopped)
    _, journal = _checkout_dir_and_journal(repository)
    records = len(journal.read_all())

    result, text = _preview(repository)
    assert result.classification == L.RECOVERY_PREVIEW_CLASSIFICATION
    assert "recovery would proceed for class unstarted_continuation" in result.message
    assert "RECOVERY PREVIEW (nothing was changed)" in text
    assert "recovery class    unstarted_continuation" in text
    assert "(matches)" in text and "clean" in text
    assert "identity check" in text
    assert "write nothing to the Run" in text
    assert "WFC_BOUNDARY_AUTHENTICATION_PATH" in text
    assert _bytes(stopped) == before
    assert len(journal.read_all()) == records

    capsys.readouterr()
    assert cli_main(["resume", "--repository", str(repository), "--preview"]) == 0
    assert "recovery class    unstarted_continuation" in capsys.readouterr().out
    assert _bytes(stopped) == before
    assert len(journal.read_all()) == records


def test_resume_redrives_the_run_to_completion_with_no_new_grant_and_no_refund(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped = _stranded(repository, tmp_path)
    before = load_run(_run_path(stopped))
    _, journal = _checkout_dir_and_journal(repository)
    records = len(journal.read_all())

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    resumed = _resume(repository)
    assert resumed.classification == "completed", resumed.message
    assert resumed.run_id == stopped.run_id  # the identical Run, never a successor.

    after = load_run(_run_path(stopped))
    assert after.hop_limit == ADMITTED_HOPS + GRANT == before.hop_limit
    assert after.admitted_hop_limit == ADMITTED_HOPS
    assert after.budget_extensions == before.budget_extensions  # counted once, untouched.
    assert after.hop_used == before.hop_used + 1  # only the engine's own fixture Hop.
    assert after.hops[:ADMITTED_HOPS] == before.hops  # nothing charged is refunded or rewritten.
    assert len(L.status_lifecycle(repository).budget_extensions) == 1

    kinds = _kinds_since(journal, records)
    assert kinds[:3] == [
        "mechanical_recovery_intent", "mechanical_recovery_launch_intent",
        "mechanical_recovery_launch_spawned",
    ]
    assert "classified" in kinds
    assert not any(kind.startswith("budget_extension") for kind in kinds)
    intent = journal.latest(("mechanical_recovery_intent",)).data
    assert intent["recovery_class"] == "unstarted_continuation"
    assert intent["from_status"] == "ready"
    assert intent["hop_used_at_resume"] == ADMITTED_HOPS
    assert intent["hop_limit_at_resume"] == ADMITTED_HOPS + GRANT
    argv = journal.latest(("mechanical_recovery_launch_intent",)).data["argv"]
    assert "--continue-existing" in argv
    assert argv[argv.index("--expected-head") + 1] == git(repository, "rev-parse", "HEAD")
    assert [event["recovery_class"] for event in resumed.recovery_events] == ["unstarted_continuation"]


def test_a_second_call_that_succeeds_drives_the_run_to_its_next_stop(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The fixture engine refuses on its first call (the extension's) and
    behaves normally on its second (the re-drive's)."""

    os.environ["WFC_FAKE_ENGINE_COUNTER_FILE"] = str(tmp_path / "engine-calls")
    stopped = _stranded(repository, tmp_path, mode="not_started_refusal_then_completed_consistent")
    assert (tmp_path / "engine-calls").read_text(encoding="utf-8") == "1"

    resumed = _resume(repository)
    assert resumed.classification == "completed", resumed.message
    assert resumed.run_id == stopped.run_id
    assert (tmp_path / "engine-calls").read_text(encoding="utf-8") == "2"


def test_the_redrive_writes_no_run_state_before_the_engine_starts(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    stopped = _stranded(repository, tmp_path)
    before = _bytes(stopped)
    root = Path(stopped.checkout_state_root)

    def forbidden(*args, **kwargs):
        raise AssertionError("the re-drive wrote Run or checkpoint state")

    monkeypatch.setattr(L, "write_run_snapshot", forbidden)
    monkeypatch.setattr(L, "atomic_write_json", forbidden)
    monkeypatch.setattr(L, "atomic_write_text", forbidden)
    seen: list[tuple[tuple[bytes, bytes], bool]] = []
    real_launch = L._do_continuation_launch

    def observing_launch(*args, **kwargs):
        seen.append((((root / "run.json").read_bytes(), (root / "checkpoint.json").read_bytes()),
                     (root / "dispatch.json").exists()))
        return real_launch(*args, **kwargs)

    monkeypatch.setattr(L, "_do_continuation_launch", observing_launch)

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    assert _resume(repository).classification == "completed"
    assert seen == [(before, False)]  # byte-identical at the instant the engine is spawned.


# --------------------------------------------------------------------------
# 3. The legacy state, built exactly as the old code leaves it.
# --------------------------------------------------------------------------

def _hand_built_legacy_stranded_state(repository: Path, stopped: L.LifecycleResult) -> None:
    """Write, record by record, what the pre-change `wfc extend-budget` left
    after an engine refused before starting -- independent of any code path of
    this slice: the extended Run (``ready``, ceiling raised, grant recorded) and
    its checkpoint, the five journal records, no marker."""

    from workflow_coordinator.persistence import atomic_write_json, checkpoint_projection
    from workflow_coordinator.reducer import extend_hop_budget

    checkout_dir, journal = _checkout_dir_and_journal(repository)
    run_path = _run_path(stopped)
    run = load_run(run_path)
    authorized = journal.latest(("authorized",))
    _, compiled = L._cached_commission(repository, checkout_dir, authorized)
    profile = L.workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    extended = extend_hop_budget(
        run, additional_hops=GRANT, authority=AUTHORITY, granted_at="2026-12-29T00:00:00Z",
        policy_max_autonomous_hops=CONFIG_CEILING,
    )
    grant = extended.budget_extensions[-1]
    facts = {
        "run_id": run.run_id, "work_item_id": run.work_item_id,
        "checkout_state_root": stopped.checkout_state_root,
        "sequence": grant.sequence, "granted_at": grant.granted_at,
        "additional_hops": grant.additional_hops, "hop_limit_before": grant.hop_limit_before,
        "hop_limit_after": grant.hop_limit_after, "hop_used_at_grant": grant.hop_used_at_grant,
        "run_status_at_grant": grant.run_status_at_grant,
        "stop_reason_at_grant": grant.stop_reason_at_grant,
        "current_head_at_grant": grant.current_head_at_grant,
        "authority": grant.authority, "authority_sha256": grant.authority_sha256,
        "phase": run.phase,
    }
    journal.append("budget_extension_intent", facts)
    write_run_snapshot(run_path, extended)
    atomic_write_json(run_path.parent / "checkpoint.json", checkpoint_projection(extended, profile))
    journal.append("budget_extension_granted", facts)
    journal.append("budget_extension_launch_intent", {"argv": ["wfc-engine", "--continue-existing"]})
    journal.append("budget_extension_launch_spawned", {"pid": 4242, "start_time": 1.0})
    journal.append("classified", {
        "classification": "interrupted", "run_id": run.run_id, "run_status": "ready",
        "end_head": run.current_head, "state_root": stopped.state_root,
        "checkout_state_root": stopped.checkout_state_root,
    })


def test_a_legacy_stranded_state_is_redriven_without_any_run_write_before_the_engine_starts(
    repository: Path, tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    stopped = _budget_stopped(repository, tmp_path)
    _hand_built_legacy_stranded_state(repository, stopped)
    before = _bytes(stopped)
    run = load_run(_run_path(stopped))
    assert run.status is RunStatus.READY and not (_run_path(stopped).parent / "dispatch.json").exists()
    assert L.status_lifecycle(repository).classification == "interrupted"

    root = Path(stopped.checkout_state_root)
    seen: list[tuple[bytes, bytes]] = []
    real_launch = L._do_continuation_launch

    def observing_launch(*args, **kwargs):
        seen.append(((root / "run.json").read_bytes(), (root / "checkpoint.json").read_bytes()))
        return real_launch(*args, **kwargs)

    def forbidden(*args, **kwargs):
        raise AssertionError("the re-drive wrote Run or checkpoint state")

    monkeypatch.setattr(L, "_do_continuation_launch", observing_launch)
    monkeypatch.setattr(L, "write_run_snapshot", forbidden)
    monkeypatch.setattr(L, "atomic_write_json", forbidden)
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"

    resumed = _resume(repository)
    assert resumed.classification == "completed", resumed.message
    assert seen == [before]
    after = load_run(_run_path(stopped))
    assert after.budget_extensions == run.budget_extensions
    assert after.hop_limit == ADMITTED_HOPS + GRANT


def test_a_mechanical_recovery_that_was_itself_left_unstarted_is_redriven_too(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """The sibling: `_attempt_mechanical_recovery` has the same shape (it
    rewrites the Run to `ready`, spawns the engine, ignores its exit code)."""

    result = _run_with_fake_engine(repository, tmp_path, "mechanical_awaiting_human")
    assert result.classification == "awaiting_human"
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "not_started_refusal"
    first = _resume(repository)
    assert first.classification == "interrupted", first.message
    run = load_run(_run_path(result))
    assert run.status is RunStatus.READY
    _, journal = _checkout_dir_and_journal(repository)
    assert journal.latest(("mechanical_recovery_launch_spawned",)) is not None

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    second = _resume(repository)
    assert second.classification == "completed", second.message
    assert second.run_id == result.run_id
    assert journal.latest(("mechanical_recovery_intent",)).data["recovery_class"] == "unstarted_continuation"


# --------------------------------------------------------------------------
# 4. Idempotence.
# --------------------------------------------------------------------------

def test_an_engine_that_refuses_again_leaves_the_state_byte_identical_and_resume_can_be_retried(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped = _stranded(repository, tmp_path)
    before = _bytes(stopped)

    again = _resume(repository)  # the environment is still broken: the fixture engine refuses again.
    assert again.classification == "interrupted", again.message
    assert _bytes(stopped) == before
    assert not (_run_path(stopped).parent / "dispatch.json").exists()

    twice = _resume(repository)
    assert twice.classification == "interrupted"
    assert _bytes(stopped) == before

    refused = _extend(repository)
    assert refused.classification == "refused_budget_extension"  # still no double grant.
    assert len(L.status_lifecycle(repository).budget_extensions) == 1

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"  # the Operator fixed it.
    fixed = _resume(repository)
    assert fixed.classification == "completed", fixed.message
    assert fixed.run_id == stopped.run_id


def test_a_failed_spawn_of_the_redrive_changes_nothing_and_does_not_end_eligibility(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped = _stranded(repository, tmp_path)
    before = _bytes(stopped)
    _, journal = _checkout_dir_and_journal(repository)
    records = len(journal.read_all())

    broken_engine = tmp_path / "broken-wfc-engine"
    broken_engine.write_text("#!/nonexistent/interpreter-xyz\n", encoding="utf-8")
    broken_engine.chmod(0o755)
    L._ENGINE_COMMAND = (str(broken_engine),)
    with pytest.raises(L.LifecycleError) as excinfo:
        _resume(repository)
    assert excinfo.value.classification == "refused_not_recoverable"
    assert _bytes(stopped) == before
    assert _kinds_since(journal, records) == [
        "mechanical_recovery_intent", "mechanical_recovery_launch_intent",
        "mechanical_recovery_launch_failed", "mechanical_recovery_rolled_back",
    ]
    assert L.status_lifecycle(repository).recovery_events == ()  # the attempt is not a recovery.

    L._ENGINE_COMMAND = (sys.executable, str(FAKE_ENGINE))
    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    assert _resume(repository).classification == "completed"


# --------------------------------------------------------------------------
# 5. Negative gates: the re-drive must NOT happen.
# --------------------------------------------------------------------------

def _stranded_with_journal(repository: Path, tmp_path: Path):
    stopped = _stranded(repository, tmp_path)
    _, journal = _checkout_dir_and_journal(repository)
    return stopped, journal, _bytes(stopped), len(journal.read_all())


def test_a_present_dispatch_marker_keeps_the_run_out_of_the_redrive(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, _, records = _stranded_with_journal(repository, tmp_path)
    run = load_run(_run_path(stopped))
    marker_path = _run_path(stopped).parent / "dispatch.json"
    write_dispatch_marker(marker_path, DispatchMarker(
        schema_version=1, run_id=run.run_id, hop_id="H009", sequence=9, invocation_id="INV-x",
        base_head=run.current_head, budget_reserved=1,
    ))
    before = _bytes(stopped)

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    resumed = _resume(repository)
    assert resumed.classification != "completed"
    _assert_not_redriven(journal, records)
    assert marker_path.exists()
    assert _bytes(stopped) == before
    text = _preview(repository)[1]
    assert "unstarted_continuation" not in text


def test_a_ready_run_with_no_hop_budget_left_is_not_redriven(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, _, records = _stranded_with_journal(repository, tmp_path)
    run_path = _run_path(stopped)
    run = load_run(run_path)
    spent = tuple(
        replace(run.hops[-1], hop_id=f"H{sequence:03d}", sequence=sequence)
        for sequence in range(run.hop_used + 1, run.hop_limit + 1)
    )
    write_run_snapshot(run_path, replace(
        run, hops=(*run.hops, *spent), hop_used=run.hop_limit,
    ))
    assert load_run(run_path).hop_used == load_run(run_path).hop_limit
    before = _bytes(stopped)

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    resumed = _resume(repository)
    assert resumed.classification == "interrupted"
    assert resumed.message == "lifecycle already classified (no-op)"
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before
    assert "unstarted_continuation" not in _preview(repository)[1]


def test_a_moved_head_is_refused_by_name_and_nothing_starts(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, before, records = _stranded_with_journal(repository, tmp_path)
    (repository / "src" / "extra.txt").write_text("more\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: move HEAD after the stranded continuation")

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    refused = _resume(repository)
    assert refused.classification == "refused_not_recoverable"
    assert "current HEAD differs from the Run's recorded end HEAD" in refused.message
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before
    result, text = _preview(repository)
    assert "would refuse      current HEAD differs from the Run's recorded end HEAD" in text
    assert "recovery would refuse" in result.message


def test_a_dirty_worktree_is_refused_by_name_and_nothing_starts(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, before, records = _stranded_with_journal(repository, tmp_path)
    (repository / "src" / "uncommitted.txt").write_text("dirty\n", encoding="utf-8")

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    refused = _resume(repository)
    assert refused.classification == "refused_not_recoverable"
    assert "worktree is not clean" in refused.message
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before
    assert "would refuse" in _preview(repository)[1]


def test_a_changed_commission_identity_is_refused_by_name_and_nothing_starts(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, before, records = _stranded_with_journal(repository, tmp_path)
    checkout_dir, _ = _checkout_dir_and_journal(repository)
    request_path = checkout_dir / "commission" / "request.yaml"
    document = yaml.safe_load(request_path.read_text(encoding="utf-8"))
    document["task"]["title"] += " (tampered since authorization)"
    request_path.write_text(yaml.safe_dump(document, sort_keys=True), encoding="utf-8")

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    refused = _resume(repository)
    assert refused.classification == "refused_not_recoverable"
    assert "Commission or execution envelope identity changed since authorization" in refused.message
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before
    assert "would refuse" in _preview(repository)[1]


def test_a_changed_provider_executable_identity_is_refused_by_name_and_nothing_starts(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped = _stranded(repository, tmp_path)
    checkout_dir, journal = _checkout_dir_and_journal(repository)
    records_before = journal.read_all()
    (checkout_dir / "journal.jsonl").unlink()
    rebuilt = J.Journal(checkout_dir / "journal.jsonl")
    for record in records_before:
        data = dict(record.data)
        if record.kind == "prelaunch_passed":
            data["executable_sha256"] = "0" * 64
        rebuilt.append(record.kind, data)
    before = _bytes(stopped)
    records = len(rebuilt.read_all())

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    refused = _resume(repository)
    assert refused.classification == "refused_not_recoverable"
    assert "provider executable changed since authorization" in refused.message
    _assert_not_redriven(rebuilt, records)
    assert _bytes(stopped) == before
    assert "would refuse" in _preview(repository)[1]


def test_a_cached_classification_other_than_interrupted_is_not_redriven(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, before, _ = _stranded_with_journal(repository, tmp_path)
    journal.append("classified", {
        "classification": "awaiting_human", "run_id": stopped.run_id, "run_status": "ready",
        "end_head": stopped.end_head, "state_root": stopped.state_root,
        "checkout_state_root": stopped.checkout_state_root,
    })
    records = len(journal.read_all())

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    resumed = _resume(repository)
    assert resumed.classification == "awaiting_human"
    assert resumed.message == "lifecycle already classified (no-op)"
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before
    assert "unstarted_continuation" not in _preview(repository)[1]


def test_a_ready_run_the_coordinator_never_continued_is_not_redriven(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """A `ready` / `interrupted` Run whose latest launch is the original first
    launch is not one a continuation left unstarted (the narrow variant)."""

    stopped = _budget_stopped(repository, tmp_path)
    run_path = _run_path(stopped)
    run = load_run(run_path)
    write_run_snapshot(run_path, replace(
        run, status=RunStatus.READY, stop_reason=None, human_question=None,
        hop_limit=run.hop_limit + GRANT,
    ))
    _, journal = _checkout_dir_and_journal(repository)
    journal.append("classified", {
        "classification": "interrupted", "run_id": stopped.run_id, "run_status": "ready",
        "end_head": stopped.end_head, "state_root": stopped.state_root,
        "checkout_state_root": stopped.checkout_state_root,
    })
    before = _bytes(stopped)
    records = len(journal.read_all())

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    resumed = _resume(repository)
    assert resumed.classification == "interrupted"
    assert resumed.message == "lifecycle already classified (no-op)"
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before
    assert "unstarted_continuation" not in _preview(repository)[1]


def test_a_classification_older_than_the_continuation_launch_is_not_redriven(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """If a continuation was spawned after the latest classification, that
    classification is not its verdict: nothing is proven, so nothing starts."""

    stopped, journal, before, _ = _stranded_with_journal(repository, tmp_path)
    journal.append("mechanical_recovery_launch_spawned", {"pid": 4243, "start_time": 2.0})
    records = len(journal.read_all())

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    resumed = _resume(repository)
    assert resumed.message == "lifecycle already classified (no-op)"
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before


def test_a_continuation_whose_own_spawn_failed_is_not_redriven(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, before, _ = _stranded_with_journal(repository, tmp_path)
    journal.append("budget_extension_launch_intent", {"argv": []})
    journal.append("budget_extension_launch_failed", {"error": "x"})
    journal.append("classified", {
        "classification": "interrupted", "run_id": stopped.run_id, "run_status": "ready",
        "end_head": stopped.end_head, "state_root": stopped.state_root,
        "checkout_state_root": stopped.checkout_state_root,
    })
    records = len(journal.read_all())

    os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
    resumed = _resume(repository)
    assert resumed.message == "lifecycle already classified (no-op)"
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before


def test_an_active_lifecycle_lock_is_refused_by_name_and_nothing_starts(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, before, records = _stranded_with_journal(repository, tmp_path)
    checkout_dir, _ = _checkout_dir_and_journal(repository)
    lock = J.try_acquire_lock(checkout_dir)
    assert lock is not None
    try:
        os.environ["WFC_FAKE_ENGINE_CONTINUE_MODE"] = "completed_consistent"
        refused = _resume(repository)
    finally:
        J.release_lock(lock)
    assert refused.classification == "refused_not_recoverable"
    assert "active lifecycle already running for this checkout" in refused.message
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before


def test_a_missing_engine_executable_is_refused_by_name_and_nothing_starts(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped, journal, before, records = _stranded_with_journal(repository, tmp_path)
    L._ENGINE_COMMAND = (str(tmp_path / "no-such-engine-binary"),)

    refused = _resume(repository)
    assert refused.classification == "refused_not_recoverable"
    assert "no engine executable is available for a continuation" in refused.message
    _assert_not_redriven(journal, records)
    assert _bytes(stopped) == before


def test_a_budget_stop_and_a_reconcile_required_run_keep_their_existing_routing(
    repository: Path, tmp_path: Path, state_home: Path,
):
    stopped = _budget_stopped(repository, tmp_path)
    before = _bytes(stopped)
    resumed = _resume(repository)
    assert resumed.classification == "awaiting_human_budget"
    assert resumed.message == "lifecycle already classified (no-op)"
    assert _bytes(stopped) == before

    run = load_run(_run_path(stopped))
    reconcile = replace(run, status=RunStatus.RECONCILE_REQUIRED)
    assert diagnose_unstarted_continuation_redrive_eligibility(
        reconcile, dispatch_marker_present=False, continuation_launch_recorded=True,
    ) is None


# --------------------------------------------------------------------------
# The pure predicate, one conjunct at a time.
# --------------------------------------------------------------------------

def _ready_run() -> Run:
    return Run(
        schema_version=2, run_id="RUN-pure", work_item_id="WI-PURE", profile_id="p",
        profile_revision="1", policy_id="policy", policy_revision="1", repository="repo",
        baseline_head="a" * 40, current_head="a" * 40, phase="implement",
        status=RunStatus.READY, hop_limit=10, hop_used=8,
    )


def _eligible(run: Run, **overrides) -> str | None:
    facts = {"dispatch_marker_present": False, "continuation_launch_recorded": True, **overrides}
    return diagnose_unstarted_continuation_redrive_eligibility(run, **facts)


def test_the_predicate_proves_exactly_the_unstarted_shape():
    proven = _eligible(_ready_run())
    assert proven is not None and "2 autonomous Hop(s) of budget remain" in proven


@pytest.mark.parametrize("run, facts", [
    (replace(_ready_run(), status=RunStatus.RUNNING), {}),
    (replace(_ready_run(), status=RunStatus.AWAITING_HUMAN), {}),
    (replace(_ready_run(), status=RunStatus.AWAITING_HUMAN_BUDGET), {}),
    (replace(_ready_run(), status=RunStatus.COMPLETED), {}),
    (replace(_ready_run(), stop_reason="anything"), {}),
    (replace(_ready_run(), human_question="a question"), {}),
    (replace(_ready_run(), semantic_stop=SemanticStop(
        kind="scope", question="q?", source_hop_id="H001",
    )), {}),
    (replace(_ready_run(), hop_used=10), {}),
    (replace(_ready_run(), hop_used=11), {}),
    (_ready_run(), {"dispatch_marker_present": True}),
    (_ready_run(), {"continuation_launch_recorded": False}),
])
def test_the_predicate_answers_none_for_every_other_shape(run, facts):
    assert _eligible(run, **facts) is None


def test_the_environment_hint_is_free_of_absolute_paths_and_secrets():
    assert "/home/" not in L._CONTINUATION_ENVIRONMENT_HINT
    assert "/home/" not in L._INTERRUPTED_EXTENSION_REFUSAL_HINT
    assert json.dumps(L.RECOVERY_CLASS_UNSTARTED_CONTINUATION) == '"unstarted_continuation"'
