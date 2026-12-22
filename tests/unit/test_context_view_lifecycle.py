"""``wfc run``'s authorization ritual with a Commission's ``context_view``
(CX2 of FTR-WFC-CONTEXT-SCULPTING, AC-CX2-1, AC-CX2-2 and AC-CX2-6): the
per-phase lines are announced in the text ``wfc plan`` would print, and every
refusal lands before authorization -- nothing is confirmed, journaled as
authorized or committed. Without the key nothing is announced.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.unit import test_lifecycle_controller as lifecycle_tests
from tests.unit.test_lifecycle_controller import _inputs, _write_request, git
from workflow_coordinator.frontdoor import journal as J
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.plan import HIDDEN_GUARANTEE
from workflow_coordinator.model import (
    CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, VIEW_DECLARATION_INSIDE_WRITE_GRANT, VIEW_PATH_ABSENT,
)

pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

# The lifecycle tests' initialised consumer repository and state home, as
# fixtures here.
repository = lifecycle_tests.repository
state_home = lifecycle_tests.state_home


def _prepare(repository: Path, *, boundary: str) -> None:
    (repository / "src" / "private").mkdir()
    (repository / "src" / "private" / "notes.txt").write_text("notes\n", encoding="utf-8")
    if boundary == "bubblewrap":
        config = repository / ".wfc" / "config.yaml"
        config.write_text(
            config.read_text(encoding="utf-8").replace("boundary: direct\n", "boundary: bubblewrap\n"),
            encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: private notes and the boundary")


def _request(repository: Path, path: Path, view: list[dict] | None) -> Path:
    _write_request(repository, path)
    if view is not None:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["context_view"] = view
        path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


def _authorize(repository: Path, request_path: Path):
    announced: list[str] = []
    confirmed: list[tuple[str, str]] = []

    def confirm(commission_digest, envelope_digest):
        confirmed.append((commission_digest, envelope_digest))
        return True

    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    journal = J.Journal(checkout_dir / "journal.jsonl")
    inputs = _inputs(repository, request_path, confirm=confirm, announce=announced.append)
    return announced, confirmed, checkout_dir, journal, inputs


@pytest.mark.parametrize(("boundary", "view", "name", "path"), [
    ("direct", [{"path": "checks", "state": "hidden"}], CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, "checks"),
    ("bubblewrap", [{"path": "src/private", "state": "hidden"}], VIEW_DECLARATION_INSIDE_WRITE_GRANT, "src/private"),
    ("bubblewrap", [{"path": "docs/absent", "state": "hidden"}], VIEW_PATH_ABSENT, "docs/absent"),
])
def test_a_refused_view_is_named_before_authorization(repository, tmp_path, state_home, boundary, view, name, path):
    _prepare(repository, boundary=boundary)
    head = git(repository, "rev-parse", "HEAD")
    announced, confirmed, checkout_dir, journal, inputs = _authorize(
        repository, _request(repository, tmp_path / "request.yaml", view))
    with pytest.raises(L.LifecycleError) as caught:
        L._authorize(inputs, checkout_dir, journal)
    assert caught.value.classification == "refused_prelaunch"
    assert str(caught.value).startswith(
        f"context_view refused: {name}: context_view path {path} for phase implement: ")
    assert "context_view by phase (Commission; enforced under bubblewrap):" in announced
    assert any(line.startswith(f"  implement: REFUSED: {name}: ") for line in announced)
    # Nothing was confirmed, authorized or committed.
    assert confirmed == []
    assert not (checkout_dir / "journal.jsonl").exists() or "authorized" not in (
        checkout_dir / "journal.jsonl").read_text(encoding="utf-8")
    assert git(repository, "rev-parse", "HEAD") == head


def test_an_admitted_view_is_announced_and_authorized(repository, tmp_path, state_home):
    _prepare(repository, boundary="bubblewrap")
    announced, confirmed, checkout_dir, journal, inputs = _authorize(repository, _request(
        repository, tmp_path / "request.yaml",
        [{"path": "checks", "state": "hidden", "reason": "the gates' scripts are not the task"}]))
    record, lock = L._authorize(inputs, checkout_dir, journal)
    try:
        assert len(confirmed) == 1
        start = announced.index("context_view by phase (Commission; enforced under bubblewrap):")
        assert announced[start + 1:start + 3] == [
            '  implement: hidden checks ("the gates\' scripts are not the task"); git_read: inactive for this phase',
            HIDDEN_GUARANTEE,
        ]
        assert record.data["commission_id"] == "bp4-smoke"
    finally:
        J.release_lock(lock)


@pytest.mark.parametrize("boundary", ["direct", "bubblewrap"])
def test_without_the_key_nothing_is_announced(repository, tmp_path, state_home, boundary):
    _prepare(repository, boundary=boundary)
    announced, confirmed, checkout_dir, journal, inputs = _authorize(
        repository, _request(repository, tmp_path / "request.yaml", None))
    _, lock = L._authorize(inputs, checkout_dir, journal)
    J.release_lock(lock)
    assert len(confirmed) == 1
    assert not any("context_view" in line for line in announced)


# -- QW4: the authorization states the execution boundary before the bindings --

_BOUNDARY_LINE = (
    "execution boundary (one value for the whole Run; set only in the Consumer Config, "
    "pinned in the execution envelope): "
)


def _authorized_lines(repository, tmp_path, view) -> list[str]:
    announced, _, checkout_dir, journal, inputs = _authorize(
        repository, _request(repository, tmp_path / "request.yaml", view))
    try:
        _, lock = L._authorize(inputs, checkout_dir, journal)
    except L.LifecycleError:
        return announced  # a refusal comes after the lines under test
    J.release_lock(lock)
    return announced


def _index_of_boundary_line(announced: list[str]) -> int:
    first = next(index for index, line in enumerate(announced) if line.startswith(_BOUNDARY_LINE))
    bindings = next(index for index, line in enumerate(announced) if line.startswith("effective execution by phase"))
    assert first < bindings
    return first


@pytest.mark.parametrize("boundary", ["direct", "bubblewrap"])
def test_the_authorization_states_a_configured_mode_and_its_source_first(repository, tmp_path, state_home, boundary):
    _prepare(repository, boundary=boundary)
    announced = _authorized_lines(repository, tmp_path, None)
    first = _index_of_boundary_line(announced)
    assert announced[first] == f"{_BOUNDARY_LINE}{boundary} [config:boundary]"
    assert not any("WARNING" in line for line in announced)


def test_the_authorization_flags_a_config_without_the_key(repository, tmp_path, state_home):
    """A Config as it was before ``wfc init`` wrote the key still means
    ``direct``; the ritual now says so, and warns, before the bindings."""
    _prepare(repository, boundary="direct")
    config = repository / ".wfc" / "config.yaml"
    config.write_text("".join(
        line for line in config.read_text(encoding="utf-8").splitlines(keepends=True)
        if not line.startswith(("boundary:", "# "))), encoding="utf-8")
    git(repository, "commit", "-q", "-am", "chore: a Config as it was before `wfc init` wrote the key")
    assert "boundary" not in config.read_text(encoding="utf-8")
    announced = _authorized_lines(repository, tmp_path, None)
    first = _index_of_boundary_line(announced)
    assert announced[first] == f"{_BOUNDARY_LINE}direct [wfc:default]"
    assert announced[first + 1].startswith("  WARNING: the Consumer Config states no `boundary`")


def test_under_direct_a_declared_context_view_is_named_as_inert_and_still_refused(repository, tmp_path, state_home):
    _prepare(repository, boundary="direct")
    announced = _authorized_lines(repository, tmp_path, [{"path": "checks", "state": "hidden"}])
    assert any(line.startswith("  inert under direct: context_view is declared by this Commission")
               for line in announced)
    assert any(line.startswith(f"  implement: REFUSED: {CONTEXT_VIEW_REQUIRES_BUBBLEWRAP}: ") for line in announced)
