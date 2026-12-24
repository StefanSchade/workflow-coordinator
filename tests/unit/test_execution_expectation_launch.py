"""QW5 S3: ``wfc run`` discovers the execution expectation, compares, refuses.

The design is ``docs/warm_storage/post-beta-planning/quick-wins-implementation-
planning/qw5-handover-design/`` (``implementation-slices.adoc``, S3). The
expectation ``wfc request`` writes beside the request is *compared, never
consumed*: ``wfc run --request R`` looks for ``R``'s derived sibling, resolves
its own envelope exactly as before and refuses ``refused_drift`` on a
difference, before every pre-launch check, the confirmation, the lock and any
Commission write. Everything here is offline and provider-free: a launch is
intercepted at the authorization callback, or driven to the authorization
record with the fake engine.

Acceptance criteria A8 to A13 of ``implementation-slices.adoc`` are named at
their tests; A11 is carried by ``test_execution_binding_drift_reproduction.py``,
whose three cases pass without any execution flag at the launch.
"""

from __future__ import annotations

import contextlib
import inspect
import io
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.frontdoor import execution_expectation as core
from workflow_coordinator.frontdoor import journal as J
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor import plan as P
from workflow_coordinator.frontdoor.cli import main as cli_main

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bp4"
FAKE_PROVIDER = FIXTURES / "fake_provider.py"
FAKE_ENGINE = FIXTURES / "fake_engine.py"

BASELINE = {"adapter": "claude_cli", "model": "claude-sonnet-5", "reasoning": "medium"}
OPUS = ["--execution-override", "broad_review.model=claude-opus-5-5"]
API = [
    "--execution-override", "broad_review.access=api_key",
    "--execution-override", "broad_review.max_budget_usd=0.30",
]
MODEL_LINE = (
    "  broad_review.model  accepted claude-opus-5-5 [cli:--execution-override]  "
    "resolved claude-sonnet-5 [config:default_execution]"
)
ACCESS_LINE = (
    "  broad_review.access  accepted api_key [cli:--execution-override]  resolved subscription [wfc:default]"
)
CAP_LINE = (
    "  broad_review.max_budget_usd  accepted 0.30 [cli:--execution-override]  resolved (not set)"
)

_TASK = """# Bounded execution-expectation launch task

Exercise the request/launch seam of a robust@v1 Commission.

## Acceptance

The launch compares the accepted bindings with the resolved ones.

## Withheld authority

No provider call and no change outside the disposable fixture.

## Default escalation

Stop on ambiguity.
"""


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


def _cli(args: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli_main(args)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home / "wfc"


@pytest.fixture(autouse=True)
def _restore_engine_command():
    original = L._ENGINE_COMMAND
    yield
    L._ENGINE_COMMAND = original


@pytest.fixture
def no_unrelated_api_key_file_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """The key-file pre-launch check judges the operator's environment, which
    a test cannot satisfy; it is orthogonal to the comparison under test."""

    monkeypatch.setattr(L, "refuse_unadmissible_api_key_file_prelaunch", lambda *_a, **_k: None)


def _repository(root: Path, *, default_execution: dict | None = None) -> Path:
    repository = root / "consumer-repo"
    repository.mkdir()
    subprocess.run(("git", "init", "-q", str(repository)), check=True)
    git(repository, "config", "user.email", "consumer@example.invalid")
    git(repository, "config", "user.name", "Consumer test")
    (repository / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repository / "checks").mkdir()
    check = repository / "checks" / "check.sh"
    check.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    check.chmod(0o755)
    (repository / "src").mkdir()
    (repository / "src" / "app.txt").write_text("hello\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: seed disposable consumer repository")
    code, _out, err = _cli([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--boundary", "direct",
        "--evidence-repository", str(root / "evidence-repo"),
    ])
    assert code == 0, err
    config_path = repository / L.DEFAULT_CONFIG_PATH
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["default_execution"] = default_execution or BASELINE
    config_path.write_text(yaml.safe_dump(config, sort_keys=True), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repository


def _emit(
    root: Path, repository: Path, flags: list[str], *, name: str = "request.yaml",
    commission_id: str = "ebd-launch", work_item_id: str = "WI-EBD-LAUNCH",
) -> Path:
    """``wfc request``: the request and, beside it, the expectation."""

    task = root / "task.md"
    task.write_text(_TASK, encoding="utf-8")
    request_path = root / "emitted" / name
    code, _out, err = _cli([
        "request", str(task), "--repository", str(repository), "--scope", "src",
        "--commission-id", commission_id, "--work-item-id", work_item_id,
        "--authority-source", "test authorizes this bounded preview only.", "--program", "robust@v1",
        "--persona", "worker=Bounded worker persona.",
        "--persona", "independent_reviewer=Bounded independent reviewer persona.",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh", "--evidence-timeout", "60",
        "--max-autonomous-hops", "3",
        "--durable-artifact", "broad_review=src/broad-review.adoc",
        "--durable-artifact", "focused_review=src/focused-review.adoc",
        "--guidance-path", "GUIDANCE.md", *flags, "--output", str(request_path),
    ])
    assert code == 0, err
    assert core.expectation_path_for(request_path).is_file()
    return request_path


@dataclass
class Launched:
    announced: list[str] = field(default_factory=list)
    confirm_calls: list[tuple[str, str]] = field(default_factory=list)
    classification: str | None = None
    refusal: str | None = None
    result: object = None

    @property
    def text(self) -> str:
        return "\n".join(self.announced)


def _launch(
    repository: Path, request_path: Path, flags: list[str], *, statements: L.ExpectationStatements | None = None,
    approve: bool = False,
) -> Launched:
    """``run_lifecycle`` up to the authorization gesture, which refuses unless
    ``approve`` -- an approving launch goes on to the fake engine."""

    observed = Launched()

    def confirm(commission_digest: str, envelope_digest: str) -> bool:
        observed.confirm_calls.append((commission_digest, envelope_digest))
        return approve

    pairs = list(zip(flags[::2], flags[1::2]))
    inputs = L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path, target_dir=None,
        overrides=L.execution_overrides_from_flags([v for f, v in pairs if f == "--execution-override"]),
        execution_defaults=L.execution_defaults_from_flags([v for f, v in pairs if f == "--execution-default"]),
        executable=str(FAKE_PROVIDER), hop_timeout_seconds=60.0, confirm=confirm,
        announce=observed.announced.append,
        **({"expectation": statements} if statements is not None else {}),
    )
    try:
        observed.result = L.run_lifecycle(inputs)
    except L.LifecycleError as error:
        observed.refusal = str(error)
        observed.classification = error.classification
    return observed


def _full_launch(monkeypatch: pytest.MonkeyPatch, repository: Path, request_path: Path, flags: list[str], **kwargs):
    monkeypatch.setenv("WFC_FAKE_ENGINE_MODE", "awaiting_human")
    monkeypatch.setattr(L, "_ENGINE_COMMAND", (sys.executable, str(FAKE_ENGINE)))
    return _launch(repository, request_path, flags, approve=True, **kwargs)


def _authorized(repository: Path):
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    return J.Journal(checkout_dir / "journal.jsonl").latest(("authorized",))


def _rewrite_expectation(request_path: Path, edit) -> Path:
    path = core.expectation_path_for(request_path)
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(document)
    path.write_text(yaml.safe_dump(document, sort_keys=True), encoding="utf-8")
    return path


class _Probe:
    """Everything the pre-launch path would do after the comparison. A refused
    drift must reach none of it."""

    NAMES = (
        "context_view_report", "refuse_git_read_prerequisites_prelaunch", "refuse_credential_selectors_prelaunch",
        "refuse_unadmissible_api_key_file_prelaunch", "development_prelaunch_lines", "try_acquire_lock",
        "repository_head", "_fsync_write_text",
    )

    def __init__(self, monkeypatch: pytest.MonkeyPatch):
        self.reached: list[str] = []
        for name in self.NAMES:
            monkeypatch.setattr(L, name, self._tripwire(name))

    def _tripwire(self, name: str):
        def reached(*_args, **_kwargs):
            self.reached.append(name)
            raise AssertionError(f"{name} was reached after a refused execution difference")
        return reached


# -- A8: a matching expectation ---------------------------------------------

def test_a8_a_matching_expectation_announces_one_matched_line_and_changes_nothing_else(
    tmp_path: Path, state_home: Path,
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    sibling = core.expectation_path_for(request_path)
    digest = core.expectation_from_yaml(sibling.read_text(encoding="utf-8")).envelope_digest

    matched = _launch(repository, request_path, OPUS)
    assert matched.classification == "refused_unauthorized"
    assert [line for line in matched.announced if line.startswith("accepted execution expectation")] == [
        f"accepted execution expectation: matched 4 phase bindings ({digest} from request.execution.yaml)"
    ]
    assert core.NO_EXPECTATION_STATEMENT not in matched.announced

    # The same launch without the expectation: every other announced line and
    # both digests handed to the gesture are the same.
    sibling.rename(sibling.with_name("moved-away.yaml"))
    plain = _launch(repository, request_path, OPUS)
    assert [line for line in plain.announced if line != core.NO_EXPECTATION_STATEMENT] == [
        line for line in matched.announced if not line.startswith("accepted execution expectation")
    ]
    assert matched.confirm_calls == plain.confirm_calls and len(matched.confirm_calls) == 1
    assert not state_home.exists()


def test_a8_a_matching_launch_journals_the_fact_and_leaves_the_expectation_untouched(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    sibling = core.expectation_path_for(request_path)
    before = sibling.read_bytes()

    launched = _full_launch(monkeypatch, repository, request_path, OPUS)
    assert launched.classification is None and launched.result.classification == "awaiting_human"
    fact = _authorized(repository).data["execution_expectation"]
    assert fact == {
        "source": "request.execution.yaml", "digest": core.expectation_from_yaml(before.decode()).envelope_digest,
        "outcome": "matched",
    }
    assert sibling.read_bytes() == before
    # the pinned envelope still carries the launch's own resolution
    pinned = (J.checkout_directory(J.canonical_checkout(repository)) / "commission" / "envelope.yaml")
    assert "claude-opus-5-5" in pinned.read_text(encoding="utf-8")


def test_a8_the_expectation_is_reusable_after_a_refusal_for_another_reason(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    sibling = core.expectation_path_for(request_path)
    before = sibling.read_bytes()
    first = _launch(repository, request_path, OPUS)
    second = _launch(repository, request_path, OPUS)
    assert first.classification == second.classification == "refused_unauthorized"
    assert first.announced == second.announced
    assert sibling.read_bytes() == before


# -- A9, A10: a difference refuses, early, with the field-exact text -----------

@pytest.mark.parametrize("emit_flags, expected_lines", [
    (OPUS, [MODEL_LINE]),
    (API, [ACCESS_LINE, CAP_LINE]),
])
def test_a9_a_difference_refuses_drift_before_every_check_the_gesture_and_any_write(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch, emit_flags, expected_lines,
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, emit_flags)
    head = git(repository, "rev-parse", "HEAD")
    probe = _Probe(monkeypatch)

    launched = _launch(repository, request_path, [], approve=True)   # an approving gesture, were it reached
    assert launched.classification == "refused_drift"
    assert L.EXIT_CODES[launched.classification] == 21
    assert launched.confirm_calls == []
    assert probe.reached == []
    assert not state_home.exists()
    assert git(repository, "rev-parse", "HEAD") == head and git(repository, "status", "--porcelain") == ""
    assert launched.refusal.startswith(
        "the execution binding accepted for this request is not the one this launch resolved "
        f"({len(expected_lines)} difference{'s' if len(expected_lines) > 1 else ''}, "
        "expectation request.execution.yaml):\n"
    )
    for line in expected_lines:       # A10: phase, field, both values, both deciding layers
        assert line in launched.refusal.splitlines()


def test_a10_the_refusal_names_all_three_differences_in_binding_field_order(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, [*OPUS, *API])
    launched = _launch(repository, request_path, [])
    lines = launched.refusal.splitlines()
    assert lines[0].endswith("(3 differences, expectation request.execution.yaml):")
    assert lines[1:4] == [MODEL_LINE, ACCESS_LINE, CAP_LINE]
    assert "re-emit with `wfc request --force`" in launched.refusal
    assert "--accept-execution-change broad_review.access --accept-execution-change broad_review.max_budget_usd" \
        in launched.refusal
    assert launched.refusal.index(MODEL_LINE) < launched.refusal.index(ACCESS_LINE)


def test_a10_a_changed_committed_cap_is_named_with_both_layers(
    tmp_path: Path, state_home: Path, no_unrelated_api_key_file_refusal: None,
):
    repository = _repository(tmp_path, default_execution={**BASELINE, "access": "api_key", "max_budget_usd": "5.00"})
    request_path = _emit(tmp_path, repository, ["--execution-override", "broad_review.max_budget_usd=0.30"])
    launched = _launch(repository, request_path, [])
    assert launched.classification == "refused_drift"
    assert (
        "  broad_review.max_budget_usd  accepted 0.30 [cli:--execution-override]  "
        "resolved 5.00 [config:default_execution]"
    ) in launched.refusal.splitlines()


def test_a9_through_the_cli_the_refusal_is_exit_21_on_stderr_with_nothing_launched(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    gestures: list[bool] = []

    def make_confirm(*, yes: bool, **_kwargs):
        def confirm(_commission_digest: str, _envelope_digest: str) -> bool:
            gestures.append(yes)
            return yes
        return confirm

    monkeypatch.setattr(L, "_make_confirm", make_confirm)
    capsys.readouterr()
    code = cli_main(["run", "--repository", str(repository), "--request", str(request_path), "--yes"])
    captured = capsys.readouterr()
    assert code == 21
    assert captured.err.startswith(
        "wfc run: the execution binding accepted for this request is not the one this launch")
    assert MODEL_LINE in captured.err
    assert gestures == []          # `--yes` is the unattended path: it never got to approve anything
    assert not state_home.exists()


def test_a9_the_comparison_follows_the_announcement_so_both_sides_are_readable(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    launched = _launch(repository, request_path, [])
    assert any(line.startswith("effective execution by phase") for line in launched.announced)
    assert "  broad_review: adapter=claude_cli [config:default_execution] model=claude-sonnet-5" in launched.text


# -- compare, never consume ------------------------------------------------------

def test_the_expectation_never_changes_what_the_launch_resolves(tmp_path: Path, state_home: Path):
    """Whatever the file says, the envelope the gesture sees is the launch's own
    resolution: a tampered file can refuse a launch and can never bind one."""

    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    without = _launch(repository, request_path, [], statements=L.ExpectationStatements(ignore=True))
    with_difference = _launch(
        repository, request_path, [], statements=L.ExpectationStatements(accept_changes=(L.ACCEPT_WHOLESALE,)),
    )
    assert with_difference.classification == without.classification == "refused_unauthorized"
    assert with_difference.confirm_calls == without.confirm_calls and len(without.confirm_calls) == 1
    # and the accepted difference is announced from the resolved side
    assert MODEL_LINE in with_difference.announced


def test_a_hostile_expectation_can_only_refuse(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    baseline = _launch(repository, request_path, OPUS, statements=L.ExpectationStatements(ignore=True))
    sibling = core.expectation_path_for(request_path)
    for hostile in (
        "not: [valid\n",
        "schema_version: 1\nextra: key\n",
        yaml.safe_dump({"schema_version": 7}),
        "",
    ):
        sibling.write_text(hostile, encoding="utf-8")
        launched = _launch(repository, request_path, OPUS)
        assert launched.classification == "refused_drift"
        assert launched.refusal.startswith("the execution expectation request.execution.yaml is not valid: ")
        assert "wfc request --force" in launched.refusal and "--no-execution-expectation" in launched.refusal
        assert launched.confirm_calls == []
    assert len(baseline.confirm_calls) == 1


def test_an_unreadable_expectation_is_refused_not_treated_as_absent(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    sibling = core.expectation_path_for(request_path)
    sibling.unlink()
    sibling.mkdir()
    launched = _launch(repository, request_path, OPUS)
    assert launched.classification == "refused_drift"
    assert "exists but cannot be read" in launched.refusal
    assert core.NO_EXPECTATION_STATEMENT not in launched.announced


def test_a_mispaired_expectation_is_refused_by_name(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    _rewrite_expectation(request_path, lambda document: document.update(work_item_id="WI-SOMEONE-ELSE"))
    launched = _launch(repository, request_path, OPUS)
    assert launched.classification == "refused_drift"
    assert "WI-SOMEONE-ELSE" in launched.refusal and "WI-EBD-LAUNCH" in launched.refusal
    assert "mispaired" in launched.refusal
    assert launched.confirm_calls == []


def test_a_changed_config_that_moves_no_binding_does_not_refuse(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    config_path = repository / L.DEFAULT_CONFIG_PATH
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    config["hop_timeout_seconds"] = 4321
    config_path.write_text(yaml.safe_dump(config, sort_keys=True), encoding="utf-8")
    git(repository, "commit", "-q", "-am", "chore: change a key that is no binding")
    launched = _launch(repository, request_path, OPUS)
    assert launched.classification == "refused_unauthorized"
    assert any(line.startswith("accepted execution expectation: matched") for line in launched.announced)


def test_a_phase_present_on_one_side_only_is_a_difference(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)

    def add_phase(document):
        document["phase_bindings"]["archivist"] = dict(document["phase_bindings"]["implement"])
        document["decided_by"]["archivist"] = dict(document["decided_by"]["implement"])
        del document["phase_bindings"]["correct"], document["decided_by"]["correct"]

    _rewrite_expectation(request_path, add_phase)
    launched = _launch(repository, request_path, OPUS)
    assert launched.classification == "refused_drift"
    lines = launched.refusal.splitlines()
    assert any(line.startswith("  archivist  accepted adapter=claude_cli") and
               line.endswith("resolved (phase is not in this launch)") for line in lines)
    assert any(line.startswith("  correct  accepted (phase is not in the accepted expectation)  resolved adapter=")
               for line in lines)
    # the bare flag never admits a phase-level difference; its name does
    bare = _launch(repository, request_path, OPUS,
                   statements=L.ExpectationStatements(accept_changes=(L.ACCEPT_WHOLESALE,)))
    assert bare.classification == "refused_drift"
    assert "--accept-execution-change archivist --accept-execution-change correct" in bare.refusal
    named = _launch(repository, request_path, OPUS,
                    statements=L.ExpectationStatements(accept_changes=("archivist", "correct")))
    assert named.classification == "refused_unauthorized"


# -- A12: --accept-execution-change ----------------------------------------------

def test_a12_the_bare_flag_accepts_a_model_difference_announces_and_journals_it(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    statements = L.ExpectationStatements(accept_changes=(L.ACCEPT_WHOLESALE,))

    launched = _full_launch(monkeypatch, repository, request_path, [], statements=statements)
    assert launched.classification is None and launched.result.classification == "awaiting_human"
    assert (
        "execution difference accepted by the operator (--accept-execution-change; it replaces no "
        "authorization), 1 against request.execution.yaml:"
    ) in launched.announced
    assert MODEL_LINE in launched.announced
    fact = _authorized(repository).data["execution_expectation"]
    assert fact["outcome"] == "accepted_difference" and fact["source"] == "request.execution.yaml"
    assert fact["accept_statements"] == ["*"]
    assert fact["accepted_differences"] == [{
        "key": "broad_review.model", "accepted": "claude-opus-5-5", "resolved": "claude-sonnet-5",
        "accepted_by": "cli:--execution-override", "resolved_by": "config:default_execution",
    }]
    # the Run launched what the launch resolved, not what the file said
    pinned = J.checkout_directory(J.canonical_checkout(repository)) / "commission" / "envelope.yaml"
    assert "claude-opus-5-5" not in pinned.read_text(encoding="utf-8")


def test_a12_an_accepted_difference_replaces_no_authorization(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    launched = _launch(repository, request_path, [],
                       statements=L.ExpectationStatements(accept_changes=(L.ACCEPT_WHOLESALE,)))
    assert launched.classification == "refused_unauthorized"      # the gesture still decides
    assert len(launched.confirm_calls) == 1
    assert not state_home.exists()


def test_a12_the_bare_flag_never_admits_access_or_the_cap_and_names_the_form_that_does(
    tmp_path: Path, state_home: Path,
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, [*OPUS, *API])
    bare = _launch(repository, request_path, [],
                   statements=L.ExpectationStatements(accept_changes=(L.ACCEPT_WHOLESALE,)))
    assert bare.classification == "refused_drift"
    assert "(2 differences; 1 more accepted by --accept-execution-change, expectation" in bare.refusal
    assert MODEL_LINE not in bare.refusal.splitlines()
    assert ACCESS_LINE in bare.refusal.splitlines() and CAP_LINE in bare.refusal.splitlines()
    assert "The bare flag admits only model and reasoning differences" in bare.refusal
    assert bare.confirm_calls == []

    only_access = _launch(repository, request_path, [], statements=L.ExpectationStatements(
        accept_changes=(L.ACCEPT_WHOLESALE, "broad_review.access")))
    assert only_access.classification == "refused_drift"
    assert CAP_LINE in only_access.refusal.splitlines() and ACCESS_LINE not in only_access.refusal.splitlines()

    both = _launch(repository, request_path, [], statements=L.ExpectationStatements(
        accept_changes=("broad_review.access", "broad_review.max_budget_usd", "broad_review.model")))
    assert both.classification == "refused_unauthorized"
    assert [line for line in both.announced if line.startswith("  broad_review.")][-3:] == [
        MODEL_LINE, ACCESS_LINE, CAP_LINE]


def test_a12_adapter_is_accepted_by_name_only(tmp_path: Path, state_home: Path):
    """One adapter per envelope, so a changed adapter differs in every phase;
    the bare flag admits none of them, each is named."""

    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, ["--execution-default", "adapter=codex_cli"])
    bare = _launch(repository, request_path, [],
                   statements=L.ExpectationStatements(accept_changes=(L.ACCEPT_WHOLESALE,)))
    assert bare.classification == "refused_drift"
    assert "(4 differences, expectation" in bare.refusal
    assert "--accept-execution-change broad_review.adapter" in bare.refusal
    named = _launch(repository, request_path, [], statements=L.ExpectationStatements(
        accept_changes=tuple(f"{phase}.adapter" for phase in ("broad_review", "correct", "focused_review", "implement"))))
    assert named.classification == "refused_unauthorized"


def test_a12_an_acceptance_that_matches_no_difference_is_said_so(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    launched = _launch(repository, request_path, OPUS, statements=L.ExpectationStatements(
        accept_changes=(L.ACCEPT_WHOLESALE, "broad_review.access")))
    assert launched.classification == "refused_unauthorized"
    assert "--accept-execution-change (bare) matched no difference" in launched.announced
    assert "--accept-execution-change broad_review.access matched no difference" in launched.announced


def test_a12_through_the_cli_the_flag_is_parsed_bare_and_with_a_name():
    args = L._parse_run_args(["--request", "r.yaml", "--accept-execution-change", "--yes"])
    assert L.accept_changes_from_flags(args.accept_execution_change) == ("*",) and args.yes
    args = L._parse_run_args([
        "--request", "r.yaml", "--accept-execution-change", "broad_review.access",
        "--accept-execution-change", "broad_review.max_budget_usd", "--accept-execution-change",
    ])
    assert L.accept_changes_from_flags(args.accept_execution_change) == (
        "broad_review.access", "broad_review.max_budget_usd", "*")
    assert args.no_execution_expectation is False and args.expect_execution_envelope is None


@pytest.mark.parametrize("value", ["broad_review.colour", ".model", "broad_review.", ""])
def test_a12_a_statement_that_could_never_name_a_difference_is_refused_by_name(value: str):
    with pytest.raises(L.LifecycleError) as excinfo:
        L.accept_changes_from_flags([value])
    assert excinfo.value.classification == "refused_prelaunch" and value in str(excinfo.value)


def test_a12_the_cli_refuses_a_malformed_statement_before_anything_else(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    code, _out, err = _cli(["run", "--repository", str(repository), "--request", str(request_path),
                            "--accept-execution-change", "broad_review.colour"])
    assert code == L.EXIT_CODES["refused_prelaunch"]
    assert "--accept-execution-change takes no value, or PHASE.FIELD" in err
    assert not state_home.exists()


# -- --no-execution-expectation ------------------------------------------------------

def test_the_opt_out_does_not_read_the_artifact_and_journals_the_fact(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    core.expectation_path_for(request_path).write_text("garbage: [\n", encoding="utf-8")   # never read
    launched = _full_launch(monkeypatch, repository, request_path, [],
                            statements=L.ExpectationStatements(ignore=True))
    assert launched.classification is None
    assert (
        "execution expectation ignored by --no-execution-expectation: the launched bindings are not "
        "compared with any accepted bindings"
    ) in launched.announced
    assert core.NO_EXPECTATION_STATEMENT not in launched.announced
    assert _authorized(repository).data["execution_expectation"] == {
        "source": None, "digest": None, "outcome": "ignored"}


# -- --expect-execution-envelope: the digest-only grade --------------------------------

def test_the_digest_grade_gates_on_equality_and_says_when_the_accepted_side_is_unavailable(
    tmp_path: Path, state_home: Path,
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    accepted = core.expectation_from_yaml(core.expectation_path_for(request_path).read_text(encoding="utf-8"))
    core.expectation_path_for(request_path).unlink()           # the original is gone, its digest survives

    matched = _launch(repository, request_path, OPUS,
                      statements=L.ExpectationStatements(expected_digest=accepted.envelope_digest))
    assert matched.classification == "refused_unauthorized" and len(matched.confirm_calls) == 1
    assert f"execution envelope matched the expected digest {accepted.envelope_digest}" in matched.announced
    assert core.NO_EXPECTATION_STATEMENT not in matched.announced

    drifted = _launch(repository, request_path, [],
                      statements=L.ExpectationStatements(expected_digest=accepted.envelope_digest))
    assert drifted.classification == "refused_drift" and drifted.confirm_calls == []
    assert f"is not the expected one ({accepted.envelope_digest})" in drifted.refusal
    assert "No expectation file was read, so the accepted side is unavailable for a field-level comparison" \
        in drifted.refusal
    assert "  broad_review: adapter=claude_cli [config:default_execution] model=claude-sonnet-5" \
        in drifted.refusal
    assert not state_home.exists()


def test_the_digest_gate_never_loosens_the_file_comparison(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    resolved_only = _launch(repository, request_path, [], statements=L.ExpectationStatements(ignore=True))
    digest = f"sha256:{resolved_only.confirm_calls[0][1]}"
    # the digest names exactly the launch's own envelope, yet the file still refuses the difference
    launched = _launch(repository, request_path, [], statements=L.ExpectationStatements(expected_digest=digest))
    assert launched.classification == "refused_drift" and "broad_review.model" in launched.refusal
    # and a digest that does not match refuses even where the file matches
    launched = _launch(repository, request_path, OPUS,
                       statements=L.ExpectationStatements(expected_digest="sha256:" + "0" * 64))
    assert launched.classification == "refused_drift"
    assert "The resolved side is:" in launched.refusal


@pytest.mark.parametrize("value", ["abc", "sha256:ABC", "sha256:" + "0" * 63, "md5:" + "0" * 64])
def test_a_malformed_digest_is_refused_by_name(value: str):
    with pytest.raises(L.LifecycleError) as excinfo:
        L.expected_digest_from_flag(value)
    assert excinfo.value.classification == "refused_prelaunch" and "--expect-execution-envelope" in str(excinfo.value)
    assert L.expected_digest_from_flag(None) is None


# -- A13: no expectation, no new flag --------------------------------------------------

def test_a13_without_an_expectation_the_launch_is_unchanged_and_says_the_safeguard_is_missing(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch,
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    core.expectation_path_for(request_path).unlink()       # a 0.1.0b4-shaped request: no sibling

    launched = _full_launch(monkeypatch, repository, request_path, OPUS)
    assert launched.classification is None and launched.result.classification == "awaiting_human"
    assert launched.announced.count(core.NO_EXPECTATION_STATEMENT) == 1
    assert core.NO_EXPECTATION_STATEMENT == (
        "no execution expectation found: the launched bindings are not protected against drift")
    assert _authorized(repository).data["execution_expectation"] == {
        "source": None, "digest": None, "outcome": "absent"}


def test_a13_a_launch_that_omits_an_override_is_as_before_for_a_request_without_an_expectation(tmp_path: Path, state_home: Path):
    """Today's behaviour for a launch that omits an override is kept for a
    request without an expectation -- and said aloud."""

    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    core.expectation_path_for(request_path).unlink()
    launched = _launch(repository, request_path, [])
    assert launched.classification == "refused_unauthorized" and len(launched.confirm_calls) == 1
    assert launched.announced.count(core.NO_EXPECTATION_STATEMENT) == 1


def test_a13_under_yes_through_the_cli_an_absent_expectation_prints_the_statement_and_launches_as_before(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, OPUS)
    core.expectation_path_for(request_path).unlink()
    monkeypatch.setenv("WFC_FAKE_ENGINE_MODE", "awaiting_human")
    monkeypatch.setattr(L, "_ENGINE_COMMAND", (sys.executable, str(FAKE_ENGINE)))
    capsys.readouterr()
    code = cli_main([
        "run", "--repository", str(repository), "--request", str(request_path),
        "--executable", str(FAKE_PROVIDER), "--yes", *OPUS,
    ])
    captured = capsys.readouterr()
    out, err = captured.out, captured.err
    assert code == L.EXIT_CODES["awaiting_human"], err
    assert out.splitlines().count(core.NO_EXPECTATION_STATEMENT) == 1
    assert out.index("effective execution by phase") < out.index(core.NO_EXPECTATION_STATEMENT)


def test_a13_resume_and_the_continuation_commands_accept_no_execution_input():
    execution_flags = (
        "--accept-execution-change", "--no-execution-expectation", "--expect-execution-envelope",
        "--execution-override", "--execution-default",
    )
    for flag in execution_flags:
        with pytest.raises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            L._parse_resume_args([flag] if flag in ("--accept-execution-change", "--no-execution-expectation")
                                 else [flag, "x=y"])
        with pytest.raises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            L._parse_extend_budget_args(
                ["--additional-hops", "1", "--authority", "maintainer says so", flag]
                if flag in ("--accept-execution-change", "--no-execution-expectation")
                else ["--additional-hops", "1", "--authority", "maintainer says so", flag, "x=y"]
            )
    assert set(inspect.signature(L.resume_lifecycle).parameters) == {"repository", "preview", "out"}
    assert not {"expectation", "overrides", "execution_defaults"} & set(
        inspect.signature(L.extend_budget_lifecycle).parameters)
    for recovery in (L._attempt_mechanical_recovery, L._attempt_hop_completion_recovery):
        assert not {"expectation", "overrides", "execution_defaults"} & set(inspect.signature(recovery).parameters)


def test_a13_the_expectation_is_read_in_authorize_only(tmp_path: Path):
    """The continuation paths reach the binding only through the pinned
    envelope: nothing but ``_authorize`` may call the gate."""

    source = Path(L.__file__).read_text(encoding="utf-8")
    assert source.count("_execution_expectation_gate(") == 2      # its definition and its one call
    authorize = inspect.getsource(L._authorize)
    assert "_execution_expectation_gate(inputs, request_1, envelope)" in authorize
    assert authorize.index("render_mcp_service_lines") < authorize.index("_execution_expectation_gate") \
        < authorize.index("context_view_report")


# -- the rendering shared with the refusal ------------------------------------------------

def test_the_difference_rendering_covers_every_shape():
    differences = (
        core.ExecutionDifference("p", "model", "a", "b", "cli:--execution-override", "config:default_execution"),
        core.ExecutionDifference("p", "max_budget_usd", "0.30", None, "cli:--execution-override", None),
        core.ExecutionDifference("p", "max_budget_usd", None, "5.00", None, "config:default_execution"),
        core.ExecutionDifference("q", None, "adapter=claude_cli model=m", None, None, None),
        core.ExecutionDifference("r", None, None, "adapter=claude_cli model=m", None, None),
    )
    assert P.render_execution_difference_lines(differences) == [
        "  p.model  accepted a [cli:--execution-override]  resolved b [config:default_execution]",
        "  p.max_budget_usd  accepted 0.30 [cli:--execution-override]  resolved (not set)",
        "  p.max_budget_usd  accepted (not set)  resolved 5.00 [config:default_execution]",
        "  q  accepted adapter=claude_cli model=m  resolved (phase is not in this launch)",
        "  r  accepted (phase is not in the accepted expectation)  resolved adapter=claude_cli model=m",
    ]
    assert P.render_execution_difference_lines(()) == []


def test_the_launch_text_never_calls_an_accepted_difference_authorized(tmp_path: Path, state_home: Path):
    repository = _repository(tmp_path)
    request_path = _emit(tmp_path, repository, [*OPUS, *API])
    refused = _launch(repository, request_path, [])
    accepted = _launch(repository, request_path, [], statements=L.ExpectationStatements(
        accept_changes=("broad_review.model", "broad_review.access", "broad_review.max_budget_usd")))
    for text in (refused.refusal, accepted.text):
        assert "authorized" not in text.lower()
    assert "the launch still needs its own authorization" in refused.refusal
