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
        config.write_text(config.read_text(encoding="utf-8") + "boundary: bubblewrap\n", encoding="utf-8")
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
