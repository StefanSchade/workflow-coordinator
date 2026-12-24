"""``required_inputs`` through ``wfc run``'s lifecycle (QW1 element E1,
acceptance criteria 1-4): an absent required path is refused
``refused_prelaunch`` by name at authorization (before the confirmation,
recording no lifecycle), again at pre-launch, before any Commission commit and
before any provider process; the same Request with the path present authorizes and
launches with the envelope it has without the key; a Git-ignored path inside
the checkout is accepted and one outside it is refused by name; a phase that
is not an executing phase of the program is refused at plan time.

Offline and provider-free: the launch is taken to the engine hand-off with
the lifecycle tests' fake engine (``tests/fixtures/bp4/fake_engine.py``),
and every refusal is shown to have started nothing -- the engine command in
those tests would leave a marker file if it ever ran.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

from tests.unit import test_lifecycle_controller as lifecycle_tests
from tests.unit.test_lifecycle_controller import FAKE_ENGINE, _inputs, _write_request, git
from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.frontdoor import journal as J
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.model import REQUIRED_INPUT_ABSENT, REQUIRED_INPUTS_KEY

pytestmark = pytest.mark.ftr("FTR-WFC-CROSS-REPOSITORY-READ-ACCESS")

# The lifecycle tests' initialised consumer repository and state home, as
# fixtures here.
repository = lifecycle_tests.repository
state_home = lifecycle_tests.state_home


def _request(repository: Path, tmp_path: Path, required: list[dict] | None) -> Path:
    path = _write_request(repository, tmp_path / "request.yaml")
    if required is not None:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data[REQUIRED_INPUTS_KEY] = required
        path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


@pytest.fixture
def engine_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An engine command that leaves a marker if it is ever started, so a
    refusal can show that nothing was launched."""
    marker = tmp_path / "engine-started"
    monkeypatch.setattr(L, "_ENGINE_COMMAND", (sys.executable, "-c", f"open({str(marker)!r}, 'w').write('x')"))
    return marker


@pytest.fixture
def fake_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(L, "_ENGINE_COMMAND", (sys.executable, str(FAKE_ENGINE)))
    monkeypatch.setenv("WFC_FAKE_ENGINE_MODE", "awaiting_human")


def _assert_nothing_committed_or_started(repository: Path, head_before: str, marker: Path) -> None:
    assert git(repository, "rev-parse", "HEAD") == head_before
    assert git(repository, "status", "--porcelain", "--untracked-files=all") == ""
    assert not (repository / ".wfc" / "governance").exists()
    assert not marker.exists()


def test_an_absent_required_input_is_refused_prelaunch_by_name_before_any_commit_or_provider(
    repository: Path, tmp_path: Path, state_home: Path, engine_marker: Path,
):
    request_path = _request(repository, tmp_path, [{"path": "docs/design.adoc", "reason": "the design record"}])
    head_before = git(repository, "rev-parse", "HEAD")
    confirmed: list[tuple[str, str]] = []
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(_inputs(repository, request_path, confirm=lambda a, b: confirmed.append((a, b)) or True))
    assert excinfo.value.classification == "refused_prelaunch"
    message = str(excinfo.value)
    assert f"{REQUIRED_INPUT_ABSENT}: required_inputs path docs/design.adoc for phase implement" in message
    # At authorization: the human is never asked to confirm what cannot
    # launch, and no lifecycle is journaled (the checkout can run again).
    assert not confirmed
    assert not state_home.exists()
    _assert_nothing_committed_or_started(repository, head_before, engine_marker)


def test_an_input_removed_after_authorization_is_refused_again_at_prelaunch(
    repository: Path, tmp_path: Path, state_home: Path, engine_marker: Path,
):
    """The authorization judges the inputs before the confirmation; the
    pre-launch step judges them again, so a staged (Git-ignored) input removed
    in between is still refused by name before the Commission commit."""
    (repository / ".gitignore").write_text("build/\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: ignore the staged inputs")
    staged = repository / "build" / "wfc" / "inputs"
    staged.mkdir(parents=True)
    export = staged / "export.json"
    export.write_text("{}\n", encoding="utf-8")
    request_path = _request(repository, tmp_path, [{"path": "build/wfc/inputs/export.json"}])
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    authorized, lock = L._authorize(_inputs(repository, request_path), checkout_dir, journal)
    try:
        export.unlink()
        with pytest.raises(L.LifecycleError) as excinfo:
            L._do_prelaunch(repository, checkout_dir, journal, authorized)
    finally:
        J.release_lock(lock)
    assert excinfo.value.classification == "refused_prelaunch"
    assert f"{REQUIRED_INPUT_ABSENT}: required_inputs path build/wfc/inputs/export.json for phase implement" in str(
        excinfo.value)
    assert journal.latest(("prelaunch_passed",)) is None
    assert git(repository, "rev-parse", "HEAD") == authorized.data["base_head"]
    assert not engine_marker.exists()


def test_the_same_request_with_the_path_present_launches_with_the_envelope_it_has_without_the_key(
    repository: Path, tmp_path: Path, state_home: Path, fake_engine: None,
):
    (repository / "docs").mkdir()
    (repository / "docs" / "design.adoc").write_text("the design\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "docs: add the design record")
    declared = _request(repository, tmp_path, [{"path": "docs/design.adoc"}])
    plain = _write_request(repository, tmp_path / "plain.yaml")
    inputs = _inputs(repository, declared)

    # The envelope is the Execution Envelope's, resolved without the Request:
    # the key cannot move it.
    expected = L._compile(
        repository, (repository / L.DEFAULT_CONFIG_PATH).read_text(encoding="utf-8"),
        plain.read_text(encoding="utf-8"), target_dir=None, overrides=inputs.overrides, defaults={},
    )[3]

    result = L.run_lifecycle(inputs)
    assert result.classification == "awaiting_human"
    pinned = J.checkout_directory(J.canonical_checkout(repository)) / "commission" / "envelope.yaml"
    assert pinned.read_text(encoding="utf-8") == expected.text
    # The Commission was committed, and its profile carries the requirement.
    profile = next((repository / ".wfc" / "governance").glob("*/profile.yaml"))
    assert yaml.safe_load(profile.read_text(encoding="utf-8"))["phases"]["implement"][REQUIRED_INPUTS_KEY] == [
        {"path": "docs/design.adoc"}]


def test_a_git_ignored_path_inside_the_checkout_is_accepted(
    repository: Path, tmp_path: Path, state_home: Path, fake_engine: None,
):
    """The staged-inputs pattern becomes declarable: the path is present and
    inside the checkout, and that Git ignores it is not asked."""
    (repository / ".gitignore").write_text("build/\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: ignore the staged inputs")
    staged = repository / "build" / "wfc" / "inputs"
    staged.mkdir(parents=True)
    (staged / "export.json").write_text("{}\n", encoding="utf-8")
    assert git(repository, "check-ignore", "build/wfc/inputs/export.json") == "build/wfc/inputs/export.json"
    request_path = _request(
        repository, tmp_path, [{"path": "build/wfc/inputs"}, {"path": "build/wfc/inputs/export.json"}])
    result = L.run_lifecycle(_inputs(repository, request_path))
    assert result.classification == "awaiting_human"


@pytest.mark.parametrize("path", ["/etc/hostname", "../outside/file.txt"])
def test_a_path_outside_the_checkout_is_refused_by_name_before_authorization(
    repository: Path, tmp_path: Path, state_home: Path, engine_marker: Path, path: str,
):
    request_path = _request(repository, tmp_path, [{"path": path}])
    head_before = git(repository, "rev-parse", "HEAD")
    confirmed: list[tuple[str, str]] = []
    inputs = _inputs(repository, request_path, confirm=lambda a, b: confirmed.append((a, b)) or True)
    with pytest.raises(CommissionError, match=f"{REQUIRED_INPUT_ABSENT}.*outside the checkout"):
        L.run_lifecycle(inputs)
    assert not confirmed
    _assert_nothing_committed_or_started(repository, head_before, engine_marker)
    assert not state_home.exists()


def test_a_symlink_that_leaves_the_checkout_is_refused_prelaunch_by_name(
    repository: Path, tmp_path: Path, state_home: Path, engine_marker: Path,
):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "export.json").write_text("{}\n", encoding="utf-8")
    (repository / "linked").symlink_to(outside, target_is_directory=True)
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: link a directory outside the checkout")
    request_path = _request(repository, tmp_path, [{"path": "linked/export.json"}])
    head_before = git(repository, "rev-parse", "HEAD")
    with pytest.raises(L.LifecycleError) as excinfo:
        L.run_lifecycle(_inputs(repository, request_path))
    assert excinfo.value.classification == "refused_prelaunch"
    assert f"{REQUIRED_INPUT_ABSENT}: required_inputs path linked/export.json for phase implement" in str(excinfo.value)
    assert not state_home.exists()
    _assert_nothing_committed_or_started(repository, head_before, engine_marker)


def test_a_phase_that_is_not_an_executing_phase_is_refused_at_plan_time(
    repository: Path, tmp_path: Path, state_home: Path, engine_marker: Path,
):
    request_path = _request(repository, tmp_path, [{"path": "docs/design.adoc", "phases": ["broad_review"]}])
    head_before = git(repository, "rev-parse", "HEAD")
    confirmed: list[tuple[str, str]] = []
    inputs = _inputs(repository, request_path, confirm=lambda a, b: confirmed.append((a, b)) or True)
    with pytest.raises(CommissionError, match="not an executing phase of simple@v1: broad_review"):
        L.run_lifecycle(inputs)
    assert not confirmed
    _assert_nothing_committed_or_started(repository, head_before, engine_marker)
    assert not state_home.exists()


def test_a_request_without_the_key_is_not_judged_at_all(
    repository: Path, tmp_path: Path, state_home: Path, fake_engine: None,
):
    result = L.run_lifecycle(_inputs(repository, _request(repository, tmp_path, None)))
    assert result.classification == "awaiting_human"
    profile = next((repository / ".wfc" / "governance").glob("*/profile.yaml"))
    assert REQUIRED_INPUTS_KEY not in profile.read_text(encoding="utf-8")
