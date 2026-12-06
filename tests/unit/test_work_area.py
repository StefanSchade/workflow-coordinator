"""Per-invocation work areas, the mechanism (S2 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION).

Layer 1, deterministic: creation (fresh, empty, owner-only, exclusive, never
reused), removal (symlinks never followed, a foreign or escaped area refused,
a permission failure named), diagnostics against fixtures (bytes, files,
inode availability; a capped walk says so), budgets that are reported and
never enforced, the sweep of leftovers, the placement refusals, the evidence
environment's non-reference assertion and the operator's budget input. The
lifecycle around a real dispatch is `test_work_area_lifecycle.py`.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from workflow_coordinator import execution_launcher as launcher
from workflow_coordinator import operator
from workflow_coordinator.evidence import (
    EvidenceEnvironmentReferenceError, refuse_work_area_references, snapshot_environment,
)
from workflow_coordinator.execution_launcher import (
    WorkAreaBudget, WorkAreaCleanupError, WorkAreaError, create_work_area, measure_work_area,
    refuse_work_area_placement, release_work_area, sweep_work_areas, work_area_name, work_area_root,
)
from workflow_coordinator.resource_plan import (
    Access, EnvironmentPlan, Origin, ResourceClass, ResourcePlanError, resolve_resource_plan,
    work_area_required,
)

NAME = work_area_name("claude_cli", "RUN-1", "H001", "INV-1")


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    root.mkdir(mode=0o700)
    return root


def _leftover(root: Path, name: str) -> Path:
    """An area as an interrupted engine leaves it: created, written, its lock
    released by the process's death (here: the descriptor closed)."""
    area = create_work_area(root, name)
    (area.path / "output").write_text("left behind")
    os.close(area.lock_descriptor)
    return area.path


# -- names and the root ---------------------------------------------------------

def test_names_are_unique_per_invocation_and_carry_the_adapter():
    worker = work_area_name("claude_cli", "RUN-1", "H001", "INV-a")
    reviewer = work_area_name("claude_cli", "RUN-1", "H002", "INV-b")
    resumed = work_area_name("claude_cli", "RUN-1", "H002", "INV-c")
    assert len({worker, reviewer, resumed}) == 3
    assert worker.startswith("wfc-claude-") and len(worker) == len("wfc-claude-") + 16
    assert work_area_name("codex_cli", "RUN-1", "H001", "INV-a").startswith("wfc-codex-")
    with pytest.raises(WorkAreaError, match="no work area"):
        work_area_name("local", "RUN-1", "H001", "INV-a")


def test_the_root_is_the_existing_claude_scratch_location(tmp_path: Path):
    assert work_area_root({"TMPDIR": str(tmp_path), "TMP": "/elsewhere"}) == tmp_path
    assert work_area_root({"TMP": str(tmp_path)}) == tmp_path
    short = tmp_path / "short"
    short.mkdir()
    fallback = tmp_path / "fallback"
    assert work_area_root({"TMPDIR": str(short)}, short_root=short, fallback=fallback) == fallback


# -- creation: fresh, exclusive, never reused ------------------------------------

def test_a_created_area_is_fresh_empty_owner_only_and_locked(tmp_path: Path):
    root = _root(tmp_path)
    area = create_work_area(root, NAME)
    try:
        assert area.path == root.resolve() / NAME
        assert os.listdir(area.path) == []
        assert stat.S_IMODE(os.lstat(area.path).st_mode) == 0o700
        assert area.lock_path.is_file() and area.lock_descriptor is not None
    finally:
        release_work_area(area)
    assert sorted(os.listdir(root)) == []


def test_a_missing_root_is_created_owner_only(tmp_path: Path):
    area = create_work_area(tmp_path / "new" / "root", NAME)
    release_work_area(area)
    assert stat.S_IMODE(os.lstat(tmp_path / "new" / "root").st_mode) == 0o700


@pytest.mark.parametrize("kind", ["directory", "file", "symlink"])
def test_an_existing_entry_of_the_name_is_refused_never_reused(tmp_path: Path, kind: str):
    root = _root(tmp_path)
    existing = root / NAME
    if kind == "directory":
        existing.mkdir()
        (existing / "foreign").write_text("not ours")
    elif kind == "file":
        existing.write_text("not ours")
    else:
        target = tmp_path / "elsewhere"
        target.mkdir()
        existing.symlink_to(target)
    with pytest.raises(WorkAreaError, match="never reused"):
        create_work_area(root, NAME)
    # Untouched, and no lock file left behind that a sweep could later
    # mistake for this mechanism's own.
    assert os.path.lexists(existing)
    assert sorted(os.listdir(root)) == [NAME]
    if kind == "directory":
        assert (existing / "foreign").read_text() == "not ours"


def test_a_live_area_of_the_same_name_is_refused(tmp_path: Path):
    root = _root(tmp_path)
    live = create_work_area(root, NAME)
    try:
        with pytest.raises(WorkAreaError, match="held by a live process"):
            create_work_area(root, NAME)
        assert live.path.is_dir() and live.lock_path.is_file()
    finally:
        release_work_area(live)


def test_a_world_writable_root_without_the_sticky_bit_is_refused(tmp_path: Path):
    root = _root(tmp_path)
    root.chmod(0o777)
    with pytest.raises(WorkAreaError, match="world-writable"):
        create_work_area(root, NAME)
    root.chmod(0o1777)
    release_work_area(create_work_area(root, NAME))


def test_an_invalid_name_is_refused(tmp_path: Path):
    with pytest.raises(WorkAreaError, match="not a work area name"):
        create_work_area(_root(tmp_path), "../escape")


# -- removal: never following a symlink, refusing what is not ours ---------------

def test_removal_never_follows_a_symlink_and_survives_agent_permissions(tmp_path: Path):
    root = _root(tmp_path)
    outside = tmp_path / "outside"
    (outside / "deep").mkdir(parents=True)
    (outside / "deep" / "keep").write_text("outside the area")
    area = create_work_area(root, NAME)
    (area.path / "build" / "nested").mkdir(parents=True)
    (area.path / "build" / "nested" / "artifact").write_text("x" * 10)
    (area.path / "to-dir").symlink_to(outside)
    (area.path / "build" / "to-file").symlink_to(outside / "deep" / "keep")
    (area.path / "build" / "nested").chmod(0o000)
    (area.path / "build").chmod(0o500)
    report = release_work_area(area)
    assert report.removed and report.error is None
    assert not os.path.lexists(area.path) and not area.lock_path.exists()
    assert (outside / "deep" / "keep").read_text() == "outside the area"


def test_an_area_replaced_by_a_symlink_escaping_the_root_is_refused(tmp_path: Path):
    root = _root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("outside")
    area = create_work_area(root, NAME)
    os.rmdir(area.path)
    area.path.symlink_to(outside)
    with pytest.raises(WorkAreaCleanupError, match="not a real directory") as raised:
        release_work_area(area, WorkAreaBudget())
    assert raised.value.report is not None and raised.value.report.removed is False
    assert (outside / "keep").read_text() == "outside"
    # The lock file stays, so a later sweep retries; the lock itself is released.
    assert area.lock_path.is_file() and area.lock_descriptor is None


def test_an_area_not_owned_by_this_user_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = _root(tmp_path)
    area = create_work_area(root, NAME)
    (area.path / "foreign").write_text("keep")
    real_uid = os.geteuid()
    monkeypatch.setattr(launcher.os, "geteuid", lambda: real_uid + 1)
    with pytest.raises(WorkAreaCleanupError, match="not owned by this user"):
        release_work_area(area)
    monkeypatch.undo()
    assert (area.path / "foreign").read_text() == "keep"
    os.unlink(area.lock_path)
    (area.path / "foreign").unlink()
    area.path.rmdir()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_a_permission_failure_is_a_named_cleanup_failure(tmp_path: Path):
    root = _root(tmp_path)
    area = create_work_area(root, NAME)
    (area.path / "file").write_text("x")
    root.chmod(0o500)
    try:
        with pytest.raises(WorkAreaCleanupError, match="could not be removed"):
            release_work_area(area)
        assert area.path.is_dir()
    finally:
        root.chmod(0o700)
    assert area.lock_path.is_file()
    assert sweep_work_areas(root) == (NAME,)
    assert os.listdir(root) == []


def test_an_area_the_agent_removed_itself_counts_as_removed(tmp_path: Path):
    root = _root(tmp_path)
    area = create_work_area(root, NAME)
    os.rmdir(area.path)
    report = release_work_area(area, WorkAreaBudget())
    assert report.removed and report.usage is None
    assert os.listdir(root) == []


# -- diagnostics against fixtures ------------------------------------------------

def _fixture_tree(path: Path) -> None:
    (path / "a").mkdir()
    (path / "a" / "one").write_bytes(b"1" * 100)
    (path / "a" / "two").write_bytes(b"2" * 250)
    (path / "b").mkdir()
    (path / "b" / "three").write_bytes(b"3" * 50)
    (path / "link").symlink_to("a/one")  # 5 bytes of link text, never followed


def _statvfs(monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> None:
    def fake(path):
        if fail:
            raise OSError("statvfs unavailable")
        return SimpleNamespace(f_bavail=1000, f_frsize=4096, f_favail=12345, f_files=99999)
    monkeypatch.setattr(launcher.os, "statvfs", fake)


def test_diagnostics_report_bytes_files_and_inode_availability(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = _root(tmp_path)
    area = create_work_area(root, NAME)
    _fixture_tree(area.path)
    _statvfs(monkeypatch)
    report = release_work_area(area, WorkAreaBudget(max_bytes=10_000, max_files=100))
    usage = report.usage
    assert (usage.bytes, usage.files, usage.complete) == (405, 6, True)
    assert (usage.filesystem_bytes_available, usage.filesystem_inodes_available,
            usage.filesystem_inodes_total) == (4_096_000, 12345, 99999)
    assert report.exceeded == () and report.removed
    line = report.summary_line()
    assert line.startswith(f"work area {NAME}: 405 bytes in 6 files;")
    assert "4096000 bytes available, 12345 inodes available, 99999 inodes total" in line
    assert "within, reported, not enforced" in line and line.endswith("; removed")
    data = report.to_data()
    assert data["bytes"] == 405 and data["files"] == 6 and data["walk_complete"] is True
    assert data["filesystem"] == {"bytes_available": 4_096_000, "inodes_available": 12345, "inodes_total": 99999}
    assert data["budget_enforced"] is False


def test_a_capped_walk_says_so_and_reports_lower_bounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = _root(tmp_path)
    area = create_work_area(root, NAME)
    _fixture_tree(area.path)
    _statvfs(monkeypatch, fail=True)
    usage = measure_work_area(area.path, area.root, scan_limit=3)
    assert usage.files == 3 and usage.complete is False and usage.scan_limit == 3
    assert usage.filesystem_inodes_available is None
    report = release_work_area(area, WorkAreaBudget(), scan_limit=3)
    line = report.summary_line()
    assert "at least" in line and "walk incomplete, limit 3 entries" in line
    assert "filesystem not measured" in line
    assert report.removed and not os.path.lexists(area.path)


def test_an_exceeded_budget_is_reported_and_nothing_is_prevented_or_truncated(tmp_path: Path):
    """D3/AC-10: a budget is a configured limit with reporting. Writing past
    it succeeds in full; removal reports it; nothing claims a hard bound."""
    root = _root(tmp_path)
    area = create_work_area(root, NAME)
    budget = WorkAreaBudget(max_bytes=1000, max_files=3)
    for index in range(5):
        (area.path / f"part-{index}").write_bytes(b"z" * 400)
    assert sum(item.stat().st_size for item in area.path.iterdir()) == 2000
    report = release_work_area(area, budget)
    assert report.exceeded == ("bytes", "files")
    assert (report.usage.bytes, report.usage.files) == (2000, 5)
    assert "exceeded (bytes, files), reported, not enforced" in report.summary_line()
    assert report.to_data()["budget_enforced"] is False


def test_a_budget_is_positive_integers():
    assert WorkAreaBudget() == WorkAreaBudget(launcher.DEFAULT_WORK_AREA_MAX_BYTES,
                                              launcher.DEFAULT_WORK_AREA_MAX_FILES)
    for bad in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            WorkAreaBudget(max_bytes=bad)


# -- the sweep -------------------------------------------------------------------

def test_the_sweep_removes_only_dead_areas_this_mechanism_created(tmp_path: Path):
    root = _root(tmp_path)
    dead = _leftover(root, work_area_name("claude_cli", "RUN-1", "H001", "INV-dead"))
    dead_codex = _leftover(root, work_area_name("codex_cli", "RUN-1", "H002", "INV-dead"))
    live = create_work_area(root, work_area_name("claude_cli", "RUN-1", "H003", "INV-live"))
    foreign = root / work_area_name("claude_cli", "RUN-0", "H001", "INV-old")
    foreign.mkdir()  # a same-pattern directory without this mechanism's lock
    (root / "gate-tmpfile").write_text("a gate's temporary file")
    stray = root / "wfc-claude-not-hex.lock"
    stray.write_text("")
    try:
        removed = sweep_work_areas(root)
        assert removed == tuple(sorted((dead.name, dead_codex.name)))
        assert not os.path.lexists(dead) and not os.path.lexists(dead_codex)
        assert live.path.is_dir() and live.lock_path.is_file()
        assert foreign.is_dir() and (root / "gate-tmpfile").is_file() and stray.is_file()
    finally:
        release_work_area(live)


def test_the_sweep_skips_a_lock_that_is_a_symlink_and_honours_its_limit(tmp_path: Path):
    root = _root(tmp_path)
    target = tmp_path / "target"
    target.write_text("")
    name = work_area_name("claude_cli", "RUN-1", "H001", "INV-x")
    (root / f"{name}.lock").symlink_to(target)
    (root / name).mkdir()
    assert sweep_work_areas(root) == ()
    assert (root / name).is_dir()
    os.unlink(root / f"{name}.lock")
    os.rmdir(root / name)
    leftover = _leftover(root, name)
    assert sweep_work_areas(root, limit=0) == ()
    assert leftover.is_dir()
    assert sweep_work_areas(root) == (name,)


def test_the_sweep_refuses_a_leftover_it_cannot_remove_safely(tmp_path: Path):
    root = _root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    leftover = _leftover(root, NAME)
    for child in leftover.iterdir():
        child.unlink()
    leftover.rmdir()
    leftover.symlink_to(outside)
    with pytest.raises(WorkAreaCleanupError, match="could not be removed"):
        sweep_work_areas(root)
    assert outside.is_dir() and (root / f"{NAME}.lock").is_file()


def test_the_sweep_of_a_missing_root_is_empty(tmp_path: Path):
    assert sweep_work_areas(tmp_path / "absent") == ()


# -- placement and the evidence environment --------------------------------------

def test_placement_refuses_every_protected_overlap_and_the_coordinator_tmpdir():
    area = Path("/scratch/tmp/wfc-claude-0123456789abcdef")
    refuse_work_area_placement(area, protected={"repository": Path("/work/repo")},
                               coordinator_tmp=Path("/scratch/tmp"))
    for location in (area, area.parent, area / "inside"):
        with pytest.raises(WorkAreaError, match="overlaps the Run state"):
            refuse_work_area_placement(area, protected={"Run state": location})
    for tmp in (area, area / "tmp"):
        with pytest.raises(WorkAreaError, match="Coordinator temporary directory"):
            refuse_work_area_placement(area, protected={}, coordinator_tmp=tmp)


def test_an_evidence_environment_naming_an_area_is_refused():
    area = Path("/scratch/tmp/wfc-claude-0123456789abcdef")
    clean = snapshot_environment({"PATH": "/usr/bin", "TMPDIR": "/scratch/tmp"})
    refuse_work_area_references([clean.values, {"HOME": "/home/x"}], area)
    for value in (str(area), f"{area}/cache", f"/usr/bin:{area}/bin", "/tmp/wfc-claude-0123456789abcdef"):
        with pytest.raises(EvidenceEnvironmentReferenceError, match="CARGO_TARGET_DIR"):
            refuse_work_area_references([clean.values, {"CARGO_TARGET_DIR": value}], area)


# -- the operator's budget input -------------------------------------------------

def test_the_budget_input_defaults_and_overrides(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("WFC_WORK_AREA_MAX_BYTES", raising=False)
    monkeypatch.delenv("WFC_WORK_AREA_MAX_FILES", raising=False)
    assert operator._work_area_budget() == WorkAreaBudget()
    monkeypatch.setenv("WFC_WORK_AREA_MAX_BYTES", "1048576")
    monkeypatch.setenv("WFC_WORK_AREA_MAX_FILES", "")
    assert operator._work_area_budget() == WorkAreaBudget(max_bytes=1048576)
    for bad in ("0", "-5", "1e9", "12 ", "lots"):
        monkeypatch.setenv("WFC_WORK_AREA_MAX_FILES", bad)
        with pytest.raises(operator.OperatorPreflightError, match="WFC_WORK_AREA_MAX_FILES"):
            operator._work_area_budget()


# -- the resource plan describes the area -----------------------------------------

def test_which_launches_reference_a_work_area():
    assert work_area_required("claude_cli", "direct") and work_area_required("claude_cli", "bubblewrap")
    assert work_area_required("codex_cli", "bubblewrap") and not work_area_required("codex_cli", "direct")
    with pytest.raises(ResourcePlanError):
        work_area_required("local", "direct")
    with pytest.raises(ResourcePlanError):
        work_area_required("codex_cli", "container")


def test_the_plan_describes_the_coordinator_work_area_for_both_adapters():
    area = Path("/scratch/tmp/wfc-codex-0123456789abcdef")
    grant = launcher.BoundaryGrant(mode="bubblewrap", repository=Path("/work/repo"), external_scratch=area)
    for adapter in ("codex_cli", "claude_cli"):
        plan = resolve_resource_plan(adapter=adapter, grant=grant, environment=EnvironmentPlan(),
                                     coordinator_work_area=area)
        [resource] = plan.of_class(ResourceClass.WORK_AREA)
        assert (resource.path, resource.access, resource.origin, resource.destination) == (
            PurePosixPath(str(area)), Access.WRITABLE, Origin.COORDINATOR, PurePosixPath("/tmp/s"))
    direct = resolve_resource_plan(
        adapter="claude_cli", grant=launcher.BoundaryGrant(mode="direct", repository=Path("/work/repo")),
        environment=EnvironmentPlan(), coordinator_work_area=area)
    [resource] = direct.of_class(ResourceClass.WORK_AREA)
    assert resource.origin is Origin.COORDINATOR and resource.destination is None
    with pytest.raises(ResourcePlanError, match="never both"):
        resolve_resource_plan(adapter="claude_cli", grant=grant, environment=EnvironmentPlan(),
                              work_area=area, coordinator_work_area=area)
    with pytest.raises(ResourcePlanError, match="differ"):
        resolve_resource_plan(adapter="codex_cli", grant=grant, environment=EnvironmentPlan(),
                              coordinator_work_area=Path("/scratch/tmp/wfc-codex-ffffffffffffffff"))
