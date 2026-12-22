"""Reproduction of the execution-binding drift between ``wfc request`` and
``wfc run`` recorded in ``docs/backlog/BUG-WFC-EXECUTION-BINDING-DRIFT.adoc``
(consumer case ``KS-WFC-EXECUTION-BINDING-20261218-01``).

The Consumer Request carries no execution binding by design
(``frontdoor/request.py``); the Execution Envelope is resolved separately,
field by field, by ``frontdoor.config.resolve_execution``. ``wfc request``
previews both and persists only the request bytes
(``frontdoor/emit_request.py``), and ``wfc run`` re-resolves the envelope
from *its own* command line (``frontdoor/lifecycle.py``,
``_parse_run_args``/``_authorize``). An execution flag given to ``wfc
request`` and omitted from ``wfc run`` therefore produces a different, valid
envelope, and nothing compares the launched envelope with the previewed one.

The desired product property these tests state is the one the backlog record
proposes: *once a specific execution binding has been accepted as the basis
for a Run, an unattended launch either uses that binding or refuses before
provider dispatch.* The three tests that assert it for an omitted flag are
``xfail(strict=True)``: they fail today, and either admissible remedy -- the
launch reproducing the accepted envelope, or refusing before dispatch --
makes them pass, which is when the marker must be removed.

Everything here is offline and provider-free. The launch is intercepted at
the authorization callback, which records the envelope digest the Front Door
resolved and then *refuses*, so ``run_lifecycle`` raises before the
pre-launch checks, before the Commission commit and before any dispatch. No
credential exists anywhere in this module; the one pre-launch check a test
has to neutralise, and why, is in the fixture
``no_unrelated_api_key_file_refusal``.
"""

from __future__ import annotations

import contextlib
import io
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.cli import main as cli_main

FAKE_PROVIDER = Path(__file__).resolve().parent.parent / "fixtures" / "bp4" / "fake_provider.py"

# The committed, lower-precedence binding of the fixture repository: what an
# omitted launch-time override falls back to.
BASELINE_EXECUTION = {"adapter": "claude_cli", "model": "claude-sonnet-5", "reasoning": "medium"}

TASK_TEXT = """# Bounded execution-binding reproduction task

Exercise the request/launch seam of a robust@v1 Commission against a
disposable consumer repository.

## Acceptance

The effective execution binding is observed at both ends of the seam.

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


def _consumer_repository(
    root: Path, *, default_execution: dict, phase_execution: dict | None = None,
) -> Path:
    """A disposable, non-WFC consumer repository whose committed config
    carries the lower-precedence execution binding (the pattern of
    ``tests/unit/test_lifecycle_controller.py``)."""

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
    config["default_execution"] = default_execution
    if phase_execution is not None:
        config["phase_execution"] = phase_execution
    config_path.write_text(yaml.safe_dump(config, sort_keys=True), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repository


def _shared_request_arguments(repository: Path, task_path: Path) -> list[str]:
    """The task-shaped inputs, identical for every case: only the execution
    flags differ between the request and the launch."""

    return [
        str(task_path),
        "--repository", str(repository),
        "--scope", "src",
        "--commission-id", "ebd-reproduction",
        "--work-item-id", "WI-EBD-REPRODUCTION",
        "--authority-source", "test authorizes this bounded preview only.",
        "--program", "robust@v1",
        "--persona", "worker=Bounded worker persona.",
        "--persona", "independent_reviewer=Bounded independent reviewer persona.",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh", "--evidence-timeout", "60",
        "--max-autonomous-hops", "3",
        "--durable-artifact", "broad_review=src/broad-review.adoc",
        "--durable-artifact", "focused_review=src/focused-review.adoc",
        "--guidance-path", "GUIDANCE.md",
    ]


@dataclass(frozen=True)
class Accepted:
    """What ``wfc request`` projected and persisted: the envelope the
    operator read and accepted, and the request file, which is the only
    durable artifact of that acceptance."""

    request_path: Path
    envelope_digest: str
    effective_lines: tuple[str, ...]


@dataclass
class Launched:
    """What ``wfc run`` resolved for the same request file.

    ``confirm_reached`` is the decisive observation: the authorization
    callback runs only if nothing refused the drift first, so a future
    refusal before provider dispatch leaves it ``False``.
    """

    confirm_reached: bool = False
    envelope_digest: str | None = None
    announced: list[str] = field(default_factory=list)
    refusal: str | None = None
    classification: str | None = None

    @property
    def effective_lines(self) -> tuple[str, ...]:
        return _effective_lines("\n".join(self.announced))


def _effective_lines(text: str) -> tuple[str, ...]:
    """The per-phase binding lines of ``render_effective_execution_lines`` --
    the same shared renderer ``wfc request`` prints and ``wfc run``
    announces, so the two ends are read through one projection."""

    lines, inside = [], False
    for line in text.splitlines():
        if line.startswith("effective execution by phase"):
            inside = True
            continue
        if not inside:
            continue
        if line.startswith("  ") or line.startswith("API billing:"):
            lines.append(line.strip())
        elif lines:
            break
    return tuple(lines)


def _accept(root: Path, repository: Path, execution_flags: list[str]) -> Accepted:
    """``wfc request``: project the Commission and the Execution Envelope and
    persist the Consumer Request."""

    task_path = root / "task.md"
    task_path.write_text(TASK_TEXT, encoding="utf-8")
    request_path = root / "request.yaml"
    code, out, err = _cli([
        "request", *_shared_request_arguments(repository, task_path),
        *execution_flags, "--output", str(request_path),
    ])
    assert code == 0, err
    digests = [
        line.split("sha256:", 1)[1].strip()
        for line in out.splitlines() if line.startswith("execution envelope digest: sha256:")
    ]
    assert len(digests) == 1, out
    assert request_path.is_file()
    return Accepted(request_path, digests[0], _effective_lines(out))


def _launch(repository: Path, accepted: Accepted, execution_flags: list[str]) -> Launched:
    """``wfc run`` up to, and no further than, the authorization gesture.

    The confirm callback refuses, so ``run_lifecycle`` raises
    ``refused_unauthorized`` before the pre-launch checks, the Commission
    commit and any provider dispatch: this reproduction never starts a
    process of any kind.
    """

    observed = Launched()

    def confirm(_commission_digest: str, envelope_digest: str) -> bool:
        observed.confirm_reached = True
        observed.envelope_digest = envelope_digest
        return False

    inputs = L.RunInputs(
        repository=repository, config_path=L.DEFAULT_CONFIG_PATH,
        request_path=accepted.request_path, target_dir=None,
        overrides=L.execution_overrides_from_flags(
            [value for flag, value in zip(execution_flags[::2], execution_flags[1::2])
             if flag == "--execution-override"]),
        execution_defaults=L.execution_defaults_from_flags(
            [value for flag, value in zip(execution_flags[::2], execution_flags[1::2])
             if flag == "--execution-default"]),
        executable=str(FAKE_PROVIDER), hop_timeout_seconds=60.0, confirm=confirm,
        announce=observed.announced.append,
    )
    try:
        L.run_lifecycle(inputs)
    except L.LifecycleError as error:
        observed.refusal = str(error)
        observed.classification = error.classification
    return observed


def _assert_accepted_binding_is_honoured_or_refused(accepted: Accepted, launched: Launched) -> None:
    """The desired product property, in its two admissible forms.

    Every caller has first removed whatever *unrelated* pre-launch refusal
    its case could otherwise hit, so a launch that does not reach the
    authorization gesture can only have been stopped by a check on the
    binding itself.
    """

    if not launched.confirm_reached:
        # Refused before the authorization gesture, and so before any
        # provider dispatch: the second admissible remedy.
        assert launched.classification is not None and launched.refusal
        return
    assert launched.envelope_digest == accepted.envelope_digest, (
        "the launch resolved a different Execution Envelope than the one accepted at request "
        f"time, and nothing refused it.\n  accepted: {list(accepted.effective_lines)}\n"
        f"  launched: {list(launched.effective_lines)}"
    )


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep every Run-state write inside the test's own temporary tree."""

    home = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home / "wfc"


@pytest.fixture
def no_unrelated_api_key_file_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralise the key-file pre-launch check for a launch that still has
    an ``api_key`` phase -- the one refusal unrelated to this reproduction.

    ``refuse_unadmissible_api_key_file_prelaunch`` judges the *operator's
    environment*: whether ``WFC_ANTHROPIC_API_KEY_FILE`` names a file with
    admissible ``lstat`` metadata outside every location
    ``execution_launcher.development_resource_locations`` protects -- among
    them the Coordinator's ``TMPDIR`` and the work-area roots, which is where
    a test's own temporary tree normally lives. A test therefore cannot
    depend on satisfying it, and should not try: it is orthogonal to the
    question here, which is *which binding* the launch resolved for an
    already-accepted Run.

    Removing it leaves the resolution path, the announcement and the
    authorization gesture exactly as they are, and means that a launch which
    does not reach the authorization gesture was stopped by something about
    the binding. No credential, key file or provider is involved at any
    point.
    """

    monkeypatch.setattr(
        L, "refuse_unadmissible_api_key_file_prelaunch",
        lambda *_args, **_kwargs: None,
    )


def test_launch_repeating_the_accepted_override_reproduces_the_accepted_envelope(
    tmp_path: Path, state_home: Path,
):
    """The positive counterpart: supplying the same override to ``wfc run``
    reproduces the accepted envelope byte for byte. This holds today and must
    keep holding under any remedy -- it is the deliberate-override path the
    record's candidate remedies must not break."""

    repository = _consumer_repository(tmp_path, default_execution=BASELINE_EXECUTION)
    flags = ["--execution-override", "broad_review.model=claude-opus-5-5"]
    accepted = _accept(tmp_path, repository, flags)
    launched = _launch(repository, accepted, flags)

    assert launched.confirm_reached
    assert launched.envelope_digest == accepted.envelope_digest
    assert launched.effective_lines == accepted.effective_lines
    assert any("model=claude-opus-5-5" in line and line.startswith("broad_review:")
               for line in accepted.effective_lines)
    # Refused at the gesture: no Commission commit, no Run state, no dispatch.
    assert launched.classification == "refused_unauthorized"
    assert not state_home.exists()


@pytest.mark.xfail(
    strict=True,
    reason="BUG-WFC-EXECUTION-BINDING-DRIFT: a launch that omits an execution override accepted "
           "at request time resolves a different binding and nothing refuses it",
)
def test_launch_omitting_the_accepted_model_override_keeps_the_binding_or_refuses(
    tmp_path: Path, state_home: Path,
):
    """The reported case: the Broad Review model accepted at request time is
    not what the Run launches when the flag is not repeated."""

    repository = _consumer_repository(tmp_path, default_execution=BASELINE_EXECUTION)
    accepted = _accept(tmp_path, repository,
                       ["--execution-override", "broad_review.model=claude-opus-5-5"])
    launched = _launch(repository, accepted, [])

    _assert_accepted_binding_is_honoured_or_refused(accepted, launched)


@pytest.mark.xfail(
    strict=True,
    reason="BUG-WFC-EXECUTION-BINDING-DRIFT: the same omission silently drops an accepted "
           "api_key access mode and its per-invocation budget back to subscription",
)
def test_launch_omitting_the_accepted_api_access_keeps_the_binding_or_refuses(
    tmp_path: Path, state_home: Path,
):
    """The billing-authority extension: ``access`` and ``max_budget_usd``
    travel through the same precedence layers as the model, so the same
    omission changes which account a phase is billed to. No fixture is
    needed to neutralise the key-file check here: the launch this case
    produces has no ``api_key`` phase left, which is the defect."""

    repository = _consumer_repository(tmp_path, default_execution=BASELINE_EXECUTION)
    accepted = _accept(tmp_path, repository, [
        "--execution-override", "broad_review.access=api_key",
        "--execution-override", "broad_review.max_budget_usd=0.30",
    ])
    launched = _launch(repository, accepted, [])

    _assert_accepted_binding_is_honoured_or_refused(accepted, launched)


@pytest.mark.xfail(
    strict=True,
    reason="BUG-WFC-EXECUTION-BINDING-DRIFT: the same omission raises an accepted per-invocation "
           "budget cap back to the committed, higher one",
)
def test_launch_omitting_the_accepted_lower_budget_cap_keeps_it_or_refuses(
    tmp_path: Path, state_home: Path, no_unrelated_api_key_file_refusal: None,
):
    """The spend direction of the same mechanism: the operator accepted a cap
    below the committed one, and the launch restores the committed cap."""

    repository = _consumer_repository(
        tmp_path,
        default_execution={**BASELINE_EXECUTION, "access": "api_key", "max_budget_usd": "5.00"},
    )
    accepted = _accept(tmp_path, repository,
                       ["--execution-override", "broad_review.max_budget_usd=0.30"])
    launched = _launch(repository, accepted, [])

    _assert_accepted_binding_is_honoured_or_refused(accepted, launched)
