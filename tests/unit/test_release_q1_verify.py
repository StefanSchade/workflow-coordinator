"""RPS-WI-03: Q1 execution, post-run verification and the qualification record
(scripts/wfc_release_q1.py: ``launch``, ``verify``, ``record``, ``run``).

Everything is offline and uses no provider. The verifier is exercised on
synthetic Git repositories (the Q1 checkouts and the Q1 Evidence repository) and
synthetic archives in the layout WFC writes (``archive/<class>/<attempt>/``
with ``manifest.json`` and ``audit.json``); ``wfc report --json`` is a fake that
answers from the same facts, so these tests also *pin* the archive and report
fields the verifier reads: a change of that WFC-internal format makes them fail
(tests/integration/test_release_q1_rehearsal.py reads the real ones). ``launch``
is exercised with a fake ``wfc run``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
TOOL_SOURCE = ROOT / "scripts" / "wfc_release_q1.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


q1 = _load("wfc_release_q1_verify_under_test", TOOL_SOURCE)

VERSION = "0.1.0b7"
KEYS = ("A", "B")


@pytest.fixture(autouse=True)
def throwaway_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home with a Git identity, so the tool's own commits never depend on the host's."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Q1 Test\n\temail = q1-test@example.invalid\n", encoding="utf-8"
    )
    monkeypatch.setenv("HOME", str(home))
    for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    return home
WHEEL_SHA = "a" * 64
SDIST_SHA = "b" * 64
TITLE = "= WFC Consumer Smoke {host} " + VERSION


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), "-c", "commit.gpgsign=false", "-c", "user.name=Fixture",
         "-c", "user.email=fixture@example.invalid", *args],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _init(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True, capture_output=True)
    return path


def _commit(repository: Path, message: str) -> str:
    _git(repository, "add", "-A")
    _git(repository, "commit", "-q", "--allow-empty", "-m", message)
    return _git(repository, "rev-parse", "HEAD")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# ------------------------------------------------------------------ the world

def _variant(key: str) -> dict:
    host = {"A": "Claude", "B": "Codex"}[key]
    lower = key.lower()
    return {
        "adapter": {"A": "claude_cli", "B": "codex_cli"}[key],
        "base_commit": "",
        "checkout": f"consumers/{lower}/greeter-q1{lower}",
        "commission_id": f"wfc-q1{lower}-0-1-0b7-consumer-smoke-{host.lower()}-001",
        "config": ".wfc/config.yaml",
        "request": f"consumers/{lower}/requests/q1{lower}.request.yaml",
        "review_artifacts": {
            "broad_review": f"docs/smoke/wfc_smoke_{host.lower()}_0_1_0b7_broad_review.adoc",
            "focused_review": f"docs/smoke/wfc_smoke_{host.lower()}_0_1_0b7_focused_review.adoc",
        },
        "reviewer": {"model": f"reviewer-model-{lower}", "reasoning": "high"},
        "scope": [],
        "scratch": f"consumers/{lower}/greeter-q1{lower}-scratch",
        "target": f"docs/smoke/wfc_smoke_{host.lower()}_0_1_0b7.adoc",
        "title": TITLE.format(host=host),
        "work_item_id": f"WI-WFC-Q1{key}-0-1-0B7-CONSUMER-SMOKE-{host.upper()}-001",
        "worker": {"model": f"worker-model-{lower}", "reasoning": "medium"},
    }


def _run_id(key: str) -> str:
    return "RUN-" + ({"A": "a", "B": "b"}[key] * 32)


def _hex(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _build_variant(root: Path, evidence: Path, key: str, knobs: dict) -> tuple[dict, dict, dict]:
    """The checkout, the archive and the launch facts of one Run; ``knobs`` tamper with them."""
    variant = _variant(key)
    variant["scope"] = [variant["target"], *variant["review_artifacts"].values()]
    checkout = _init(root / variant["checkout"])
    (root / variant["scratch"] / "tmp").mkdir(parents=True)
    _write(checkout / "README.md", "consumer\n")
    variant["base_commit"] = _commit(checkout, "seed")
    commission_dir = f".wfc/governance/{variant['commission_id']}"
    _write(checkout / commission_dir / "work-item.yaml", "id: x\n")
    _commit(checkout, "feat(commission): commission")
    target = checkout / variant["target"]
    if knobs.get("target") == "symlink":
        target.parent.mkdir(parents=True)
        target.symlink_to("/etc/hostname")
    elif knobs.get("target") != "absent":
        first = knobs.get("first_line", variant["title"])
        _write(target, f"{first}\n\nCreated by a WFC consumer smoke qualification run.\n")
    _commit(checkout, "docs: add the smoke page")
    if knobs.get("two_adds"):
        target.unlink()
        _commit(checkout, "docs: remove the smoke page")
        _write(target, f"{variant['title']}\n\nAgain.\n")
        _commit(checkout, "docs: add the smoke page again")
    _write(checkout / variant["review_artifacts"]["broad_review"], "= Broad review\n\nAccepted.\n")
    if knobs.get("stray"):
        _write(checkout / "stray.txt", "outside the scope\n")
    head = _commit(checkout, "docs: record the broad review")
    if knobs.get("untracked"):
        _write(checkout / "left-over.txt", "untracked\n")

    run_id = None if knobs.get("no_run_id") else _run_id(key)
    envelope = _hex(f"envelope-{key}")
    run = {"adapter": variant["adapter"], "commission_id": variant["commission_id"],
           "work_item_id": variant["work_item_id"], "launched": True, "state": "finished",
           "exit_code": knobs.get("exit_code", 0), "run_id": run_id,
           "commission_digest": _hex(f"commission-{key}"), "envelope_digest": envelope,
           "log": f"logs/q1{key.lower()}.log", "reason": ""}

    archive_id = f"greeter-run-{_run_id(key)[4:]}"
    archive = evidence / "archive" / "unclassified" / archive_id
    models = sorted({variant["worker"]["model"], variant["reviewer"]["model"]})
    if knobs.get("models"):
        models = knobs["models"]
    hops = [{"hop_id": "H001", "role": None, "outcome": "completed", "summary": None},
            {"hop_id": "H002", "role": None, "outcome": "completed", "summary": None}]
    facts = {
        "run_id": _run_id(key), "work_item_id": variant["work_item_id"],
        "run_status": knobs.get("run_status", "completed"), "status": "completed",
        "hop_limit": 6, "hop_used": 2, "hops": hops[: knobs.get("hops_recorded", 2)],
        "final_head": knobs.get("final_head", head), "adapters": [variant["adapter"]],
        "models": models,
        "reasoning_levels": sorted({variant["worker"]["reasoning"], variant["reviewer"]["reasoning"]}),
    }
    audit = {
        "anomaly_count": knobs.get("anomalies", 0),
        "findings": knobs.get("findings", []),
        "hops": [
            {"hop_id": "H001", "role": "worker", "applied_route": "broad_review", "outcome": "completed"},
            {"hop_id": "H002", "role": "independent_reviewer",
             "applied_route": knobs.get("review_route", "accept"), "outcome": "completed"},
        ],
        "lifecycle": {"classification": "completed", "preservation": None},
        "governance": {"execution_envelope_sha256": knobs.get("envelope", envelope)},
    }
    report = {
        "schema": "wfc.report/1", "run_id": knobs.get("report_run_id", _run_id(key)),
        "work_item_id": variant["work_item_id"], "status": knobs.get("report_status", "completed"),
        "status_known": True, "findings_open_blocking": knobs.get("blocking", []),
        "stop_reason": None,
    }
    if knobs.get("archive") != "absent":
        _write(archive / "manifest.json", json.dumps({"attempt_id": archive_id, "facts": facts}))
        _write(archive / "audit.json", json.dumps(audit))
        _write(archive / "run" / "run.json", "{}")
        if knobs.get("archive") == "duplicate":
            twin = evidence / "archive" / "unclassified" / (archive_id + "-twin")
            _write(twin / "manifest.json", json.dumps({"attempt_id": archive_id, "facts": facts}))
    return variant, run, report


def _world(tmp_path: Path, a: dict | None = None, b: dict | None = None, *, launched: bool = True,
           evidence_committed: bool = True) -> types.SimpleNamespace:
    """A prepared Q1 root with both variants built, and a ``Context`` whose ``wfc report``
    answers from the synthetic archives."""
    root, evidence = tmp_path / "q1-root", tmp_path / "q1-evidence"
    root.mkdir(parents=True)
    _init(evidence)
    _write(evidence / "README.md", "evidence\n")
    _commit(evidence, "init")
    variants, runs, reports = {}, {}, {}
    for key, knobs in (("A", a or {}), ("B", b or {})):
        variants[key], runs[key], reports[key] = _build_variant(root, evidence, key, knobs)
        _write(root / variants[key]["request"], yaml.safe_dump({
            "commission_id": variants[key]["commission_id"],
            "work_item_id": variants[key]["work_item_id"],
            "authority_source": f"Release order for {VERSION}: wheel {WHEEL_SHA} sdist {SDIST_SHA}",
        }))
    if evidence_committed:
        _commit(evidence, "archive the Runs")
    data = {
        "schema_version": 1, "version": VERSION, "tag": f"v{VERSION}", "status": "prepared",
        "tagged_commit": "c" * 40, "resources": [],
        "files": {"wheel": {"filename": f"w-{VERSION}.whl", "sha256": WHEEL_SHA,
                            "url": f"https://files.invalid/w-{VERSION}.whl"},
                  "sdist": {"filename": f"w-{VERSION}.tar.gz", "sha256": SDIST_SHA,
                            "url": f"https://files.invalid/w-{VERSION}.tar.gz"}},
        "identity": {"implementation_tree_sha256": "d" * 64, "source_commit": None,
                     "version": VERSION},
        "variants": variants, "evidence_repository": str(evidence),
    }
    if launched:
        data["runs"] = runs
        data["status"] = "q1_launched"
    wfc = root / q1.VENV_DIR / "bin" / "wfc"
    wfc.parent.mkdir(parents=True)
    wfc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    wfc.chmod(0o755)
    (root / q1.MANIFEST_NAME).write_text(q1.canonical_json(data), encoding="utf-8")
    calls: list[list[str]] = []

    def run(argv, *, cwd=None, env=None, timeout=None, input_text=None):
        argv = [str(token) for token in argv]
        calls.append(argv)
        if argv[1:3] != ["report", "--json"]:
            raise AssertionError(f"the verifier ran {argv}")
        for key in KEYS:
            if argv[3].endswith(f"greeter-run-{_run_id(key)[4:]}"):
                return q1.Result(0, json.dumps(reports[key]), "")
        return q1.Result(2, "", "no such archive")

    return types.SimpleNamespace(
        root=root, evidence=evidence, data=data, calls=calls, wfc=wfc, runs=runs,
        ctx=q1.Context(run=run, environ={"PATH": os.environ.get("PATH", "")}),
        manifest=lambda: q1.Manifest.open(root),
    )


def _qualify(world) -> dict:
    return q1.qualify(world.manifest(), world.wfc, world.ctx)


def _failed(qualification: dict, key: str) -> set[str]:
    return {item["id"] for item in qualification["runs"][key]["checks"] if not item["ok"]}


def _snapshot(*roots: Path) -> dict[str, str]:
    found = {}
    for root in roots:
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink():
                found[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


# ------------------------------------------------------------- the verifier

def test_a_clean_run_passes_every_check_and_the_verdict_is_passed(tmp_path: Path):
    world = _world(tmp_path)
    qualification = _qualify(world)
    assert qualification["verdict"] == "passed"
    for key in KEYS:
        result = qualification["runs"][key]
        assert result["verdict"] == "passed", result["checks"]
        assert _failed(qualification, key) == set()
        ids = [item["id"] for item in result["checks"]]
        assert ids == ["0a", "0b", "1a", "1b", "2", "2b", "3", "4", "5", "5b", "5c", "5d",
                       "6", "6a", "6b", "6c", "6d", "6e", "6f", "6g", "6h", "6i", "6j"]
        assert re.fullmatch(r"[0-9a-f]{40}", result["facts"]["archive_commit"])
        assert result["facts"]["archive"].startswith("archive/unclassified/greeter-run-")
    # the six P3 checks read the archive and `wfc report --json`, never the text of `wfc status`
    assert world.calls and all(argv[1:3] == ["report", "--json"] for argv in world.calls)


@pytest.mark.parametrize("knobs, expected", [
    ({"archive": "absent"}, {"6"}),
    ({"archive": "duplicate"}, {"6"}),
    ({"first_line": "= Another title"}, {"3"}),
    ({"stray": True}, {"5"}),
    ({"target": "symlink"}, {"2", "2b", "3"}),
    ({"target": "absent"}, {"2", "2b", "3", "4", "5b"}),
    ({"two_adds": True}, {"4"}),
    ({"untracked": True}, {"5d"}),
    ({"no_run_id": True}, {"0a", "6"}),
    ({"report_status": "awaiting_human"}, {"1a"}),
    ({"report_run_id": "RUN-" + "f" * 32}, {"1b"}),
    ({"run_status": "awaiting_human"}, {"6b"}),
    ({"hops_recorded": 1}, {"6c"}),
    ({"anomalies": 1}, {"6d"}),
    ({"review_route": "correction"}, {"6e"}),
    ({"findings": [{"finding_id": "F001", "state": "open", "blocking": True}]}, {"6f"}),
    ({"blocking": ["F001"]}, {"6f"}),
    ({"final_head": "0" * 40}, {"6h"}),
    ({"models": ["another-model"]}, {"6i"}),
    ({"envelope": "e" * 64}, {"6j"}),
])
def test_each_tampered_run_fails_its_named_check_and_never_passes(tmp_path: Path, knobs: dict,
                                                                  expected: set):
    world = _world(tmp_path, a=knobs)
    qualification = _qualify(world)
    assert _failed(qualification, "A") >= expected, qualification["runs"]["A"]["checks"]
    assert qualification["runs"]["A"]["verdict"] == "failed"
    assert qualification["runs"]["B"]["verdict"] == "passed"  # reported separately
    assert qualification["verdict"] == "failed"


def test_an_archive_that_is_not_committed_or_is_changed_fails_6g(tmp_path: Path):
    world = _world(tmp_path, evidence_committed=False)
    qualification = _qualify(world)
    assert _failed(qualification, "A") == {"6g"} == _failed(qualification, "B")
    assert qualification["verdict"] == "failed"
    _commit(world.evidence, "archive the Runs")
    assert _qualify(world)["verdict"] == "passed"
    archive = next((world.evidence / "archive").rglob("audit.json"))
    archive.write_text(archive.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert "6g" in _failed(_qualify(world), "A") | _failed(_qualify(world), "B")


def test_the_verifier_writes_nothing(tmp_path: Path):
    world = _world(tmp_path, a={"untracked": True})
    before = _snapshot(world.root, world.evidence)
    _qualify(world)
    assert _snapshot(world.root, world.evidence) == before


def test_the_archive_is_found_by_the_run_id_of_its_manifest_and_only_by_that(tmp_path: Path):
    world = _world(tmp_path)
    found, _ = q1.find_archive(world.evidence, _run_id("A"))
    assert found is not None and found.name == f"greeter-run-{_run_id('A')[4:]}"
    assert q1.find_archive(world.evidence, "RUN-" + "0" * 32)[0] is None
    # a symlinked manifest is no evidence
    (found / "manifest.json").rename(found / "manifest.moved")
    (found / "manifest.json").symlink_to(found / "manifest.moved")
    assert q1.find_archive(world.evidence, _run_id("A"))[0] is None


def test_the_changed_paths_are_parsed_from_the_raw_diff():
    raw = (":000000 100644 0000000 1111111 A\0docs/a.adoc\0"
           ":100644 100755 1111111 2222222 M\0docs/b.adoc\0"
           ":100644 120000 1111111 2222222 T\0docs/c.adoc\0")
    assert q1._changed_paths(raw) == {
        "docs/a.adoc": ("A", "100644"), "docs/b.adoc": ("M", "100755"),
        "docs/c.adoc": ("T", "120000")}
    assert q1._changed_paths("") == {}


# ----------------------------------------------------------------- verdicts

def _launched(code, **extra) -> dict:
    return {"launched": True, "exit_code": code, "reason": "", **extra}


def test_a_missing_result_is_never_a_pass():
    good = [{"id": "1", "ok": True}]
    assert q1.run_verdict(_launched(0), good) == ("passed", "")
    assert q1.run_verdict(None, [])[0] == "not_run"
    assert q1.run_verdict({"launched": False, "reason": "no CLI"}, [])[0] == "not_run"
    assert q1.run_verdict(_launched(0), [])[0] == "failed"  # no check ran
    assert q1.run_verdict(_launched(0), good + [{"id": "2", "ok": False}])[0] == "failed"
    assert q1.run_verdict(_launched(None), good)[0] == "failed"  # a launch that never ended
    assert q1.run_verdict(_launched(23), [])[0] == "not_run"  # refused_probe
    for code in (10, 11, 12, 13, 14, 15, 16, 17, 18, 30, 32):
        assert q1.run_verdict(_launched(code), good)[0] == "failed", code


@pytest.mark.parametrize("verdicts, expected", [
    (["passed", "passed"], "passed"),
    (["passed", "failed"], "failed"),
    (["failed", "passed"], "failed"),
    (["passed", "not_run"], "not_run"),
    (["not_run", "not_run"], "not_run"),
    (["failed", "not_run"], "failed"),
    ([], "not_run"),
])
def test_the_overall_verdict_is_passed_only_if_both_runs_passed(verdicts, expected):
    assert q1.overall_verdict(verdicts) == expected


def test_the_not_run_exit_codes_are_the_lifecycle_refusals_of_this_wfc():
    """Pins the part of the frozen ``EXIT_CODES`` table that means "no Run started"."""
    from workflow_coordinator.frontdoor.lifecycle import EXIT_CODES

    refusals = {name for name in EXIT_CODES if name.startswith("refused_")
                and name != "refused_budget_extension"}
    refusals |= {"launch_failed_no_engine", "not_launched"}
    assert {EXIT_CODES[name] for name in refusals} | {2, 127} == q1.NOT_RUN_EXIT_CODES
    for name in ("completed", "awaiting_human", "awaiting_human_budget", "reconcile_required",
                 "stopped", "interrupted", "engine_active", "engine_exited_before_state",
                 "uncertain_launch", "inconsistent", "lifecycle_active", "no_lifecycle"):
        assert EXIT_CODES[name] not in q1.NOT_RUN_EXIT_CODES, name


def test_a_refused_probe_and_a_never_launched_run_are_not_run_and_not_verified(tmp_path: Path):
    world = _world(tmp_path, a={"exit_code": 23, "archive": "absent"})
    qualification = _qualify(world)
    assert qualification["runs"]["A"]["verdict"] == "not_run"
    assert qualification["runs"]["A"]["checks"] == []
    assert qualification["runs"]["B"]["verdict"] == "passed"
    assert qualification["verdict"] == "not_run"
    unlaunched = _qualify(_world(tmp_path / "again", launched=False))
    assert unlaunched["verdict"] == "not_run"
    assert {r["verdict"] for r in unlaunched["runs"].values()} == {"not_run"}


def test_a_scope_stop_and_a_non_accepting_review_are_failed(tmp_path: Path):
    stop = _world(tmp_path / "stop", a={"exit_code": 10, "run_status": "awaiting_human",
                                          "report_status": "awaiting_human"})
    assert _qualify(stop)["runs"]["A"]["verdict"] == "failed"
    review = _world(tmp_path / "review", a={"review_route": "correction"})
    assert _qualify(review)["runs"]["A"]["verdict"] == "failed"


# ------------------------------------------------------------------ the record

def _record_arguments(world, release: Path, *extra: str) -> list[str]:
    return ["record", "--root", str(world.root), "--wfc", str(world.wfc),
            "--release-evidence-repository", str(release), *extra]


def test_the_record_names_the_facts_of_rps_r41_and_no_absolute_path(tmp_path: Path, capsys):
    world = _world(tmp_path)
    release = tmp_path / "release-evidence"
    assert q1.main(_record_arguments(world, release, "--tag-run-id", "99"), world.ctx) == 0
    out = capsys.readouterr().out
    path = release / q1.RECORD_DIR / f"v{VERSION}" / q1.RECORD_NAME
    text = path.read_text(encoding="utf-8")
    record = json.loads(text)
    assert text == q1.canonical_json(record)
    assert record["schema_version"] == 1 and record["kind"] == q1.RECORD_KIND
    assert (record["version"], record["tag"], record["tagged_commit"], record["tag_run_id"]) == (
        VERSION, f"v{VERSION}", "c" * 40, "99")
    assert record["artifacts"]["wheel"] == {
        "filename": f"w-{VERSION}.whl", "sha256": WHEEL_SHA, "url": f"https://files.invalid/w-{VERSION}.whl"}
    assert record["artifacts"]["sdist"]["sha256"] == SDIST_SHA
    assert record["identity"] == {"implementation_tree_sha256": "d" * 64, "source_commit": None,
                                  "version": VERSION}
    assert record["verdict"] == "passed" and record["limitation"] == q1.LIMITATION
    assert "not a bugfix qualification" in record["limitation"]
    for key in KEYS:
        entry = record["runs"][key]
        assert entry["verdict"] == "passed" and entry["run_id"] == _run_id(key)
        assert entry["commission_digest"] == world.runs[key]["commission_digest"]
        assert entry["envelope_digest"] == world.runs[key]["envelope_digest"]
        assert entry["archive_commit"] == _git(world.evidence, "log", "-1", "--format=%H", "--",
                                              entry["archive"])
        assert entry["adapter"] == world.data["variants"][key]["adapter"]
        assert entry["worker"] == world.data["variants"][key]["worker"]
        assert all(item["ok"] for item in entry["checks"])
    for forbidden in (str(tmp_path), "/home/", "/tmp/", "/Users/"):
        assert forbidden not in text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert digest in out and digest in _git(release, "log", "-1", "--format=%B")
    assert _git(release, "status", "--porcelain") == ""
    assert (release / q1.RELEASE_EVIDENCE_MARKER).read_text(encoding="utf-8") \
        == q1.RELEASE_EVIDENCE_MARKER_TEXT
    # the same facts, written twice, are the same bytes and one commit
    commits = _git(release, "log", "--format=%H").splitlines()
    assert q1.main(_record_arguments(world, release, "--tag-run-id", "99"), world.ctx) == 0
    assert path.read_text(encoding="utf-8") == text
    assert _git(release, "log", "--format=%H").splitlines() == commits
    assert "unchanged" in capsys.readouterr().out
    # and the fields the inspector of RPS-WI-04 reads are there
    assert record["runs"]["A"]["run_id"] and record["runs"]["A"]["verdict"] and record["verdict"]


@pytest.mark.parametrize("a, b, overall", [
    ({}, {}, "passed"),
    ({"exit_code": 10}, {}, "failed"),
    ({}, {"exit_code": 23, "archive": "absent"}, "not_run"),
    ({"stray": True}, {"exit_code": 23, "archive": "absent"}, "failed"),
])
def test_the_record_is_written_for_every_verdict_and_passed_only_for_two_passes(
    tmp_path: Path, capsys, a: dict, b: dict, overall: str,
):
    world = _world(tmp_path, a=a, b=b)
    release = tmp_path / "release-evidence"
    code = q1.main(_record_arguments(world, release), world.ctx)
    assert code == (0 if overall == "passed" else 3), capsys.readouterr().out
    record = json.loads((release / q1.RECORD_DIR / f"v{VERSION}" / q1.RECORD_NAME).read_text())
    assert record["verdict"] == overall
    assert (record["verdict"] == "passed") == all(r["verdict"] == "passed"
                                                  for r in record["runs"].values())
    assert _git(release, "log", "-1", "--format=%s") == (
        f"chore(qualification): record Q1 {overall} for v{VERSION}")


def test_a_committed_record_is_never_overwritten_by_other_facts(tmp_path: Path, capsys):
    world = _world(tmp_path)
    release = tmp_path / "release-evidence"
    assert q1.main(_record_arguments(world, release), world.ctx) == 0
    path = release / q1.RECORD_DIR / f"v{VERSION}" / q1.RECORD_NAME
    before = path.read_bytes()
    assert q1.main(_record_arguments(world, release, "--tag-run-id", "5"), world.ctx) == 1
    assert "refused (record_conflict)" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_the_release_evidence_repository_is_owned_by_the_tool(tmp_path: Path, capsys):
    world = _world(tmp_path)
    foreign = _init(tmp_path / "foreign")
    _write(foreign / "file.txt", "something else\n")
    _commit(foreign, "other")
    for location, code in ((foreign, "release_repository_foreign"),
                           (world.evidence, "release_repository_location"),
                           (world.root / "inside", "release_repository_location"),
                           (tmp_path / "no-parent" / "repo", "release_repository_invalid")):
        assert q1.main(_record_arguments(world, location), world.ctx) == 1
        assert f"refused ({code})" in capsys.readouterr().err, code
    assert not (foreign / q1.RECORD_DIR).exists()
    assert not (world.root / "inside").exists()
    # adopted by its marker, once created
    release = tmp_path / "release-evidence"
    assert q1.main(_record_arguments(world, release), world.ctx) == 0
    assert q1.main(_record_arguments(world, release), world.ctx) == 0
    listed = [e for e in json.loads((world.root / q1.MANIFEST_NAME).read_text())["resources"]
              if e["kind"] == "release_evidence_repository"]
    assert len(listed) == 1 and listed[0]["persistent"] is True and listed[0]["preexisting"] is False


def test_a_record_with_an_absolute_path_or_a_bad_tag_run_id_is_refused(tmp_path: Path, capsys):
    with pytest.raises(q1.Refusal) as caught:
        q1.record_text({"detail": "see /home/someone/work"})
    assert caught.value.code == "record_not_path_free"
    assert q1.record_text({"detail": "ok"}, "secret-root")  # a forbidden literal is named by the caller
    with pytest.raises(q1.Refusal):
        q1.record_text({"detail": "in secret-root"}, "secret-root")
    assert q1.record_text({"url": "https://files.invalid/tmp/x"}).endswith("}\n")
    world = _world(tmp_path)
    release = tmp_path / "release-evidence"
    assert q1.main(_record_arguments(world, release, "--tag-run-id", "run-1"), world.ctx) == 1
    assert "refused (tag_run_id_invalid)" in capsys.readouterr().err
    assert not release.exists()


# ------------------------------------------------------------------------ launch

OUTPUT = (
    "Commission digest: sha256:{commission}\nExecution envelope digest: sha256:{envelope}\n"
    "CLASSIFICATION: completed\nRUN ID: {run_id}\nRUN STATUS: completed\n"
)


class FakeWfcRun:
    """``wfc run`` stand-in: answers per checkout and checks the manifest on disk at call time."""

    def __init__(self, world, exit_codes: dict[str, int]):
        self.world = world
        self.exit_codes = exit_codes
        self.calls: list[dict] = []
        self.inflight: list[dict] = []

    def __call__(self, argv, *, cwd=None, env=None, timeout=None, input_text=None):
        argv = [str(token) for token in argv]
        key = "A" if "greeter-q1a" in argv[argv.index("--repository") + 1] else "B"
        on_disk = json.loads((self.world.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.inflight.append(on_disk["runs"][key])
        self.calls.append({"argv": argv, "cwd": cwd, "env": env, "key": key})
        code = self.exit_codes[key]
        out = OUTPUT.format(commission=_hex(f"c{key}"), envelope=_hex(f"e{key}"), run_id=_run_id(key)) \
            if code == 0 or code == 10 else "refused: the baseline probe failed\n"
        return q1.Result(code, out, "")


def _executable(path: Path) -> Path:
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _launch_world(tmp_path: Path, exit_codes: dict[str, int] | None = None):
    world = _world(tmp_path, launched=False)
    fake = FakeWfcRun(world, exit_codes or {"A": 0, "B": 0})
    world.ctx = q1.Context(run=fake, environ={"PATH": "/usr/bin:/bin", "TMPDIR": "/elsewhere",
                                             "PYTHONPATH": "/dropped"})
    world.fake = fake
    world.claude = _executable(tmp_path / "claude")
    world.codex = _executable(tmp_path / "codex")
    return world


def _launch_arguments(world, *extra: str) -> list[str]:
    return ["launch", "--root", str(world.root), "--claude", str(world.claude),
            "--codex", str(world.codex), "--hop-timeout-seconds", "77", *extra]


def test_launch_runs_q1_a_then_q1_b_under_the_release_order(tmp_path: Path, capsys):
    world = _launch_world(tmp_path)
    assert q1.main(_launch_arguments(world), world.ctx) == 0, capsys.readouterr().err
    assert [call["key"] for call in world.fake.calls] == ["A", "B"]
    for call, executable in zip(world.fake.calls, (world.claude, world.codex)):
        argv = call["argv"]
        assert argv[1] == "run" and argv[-1] == "--yes"
        assert argv[argv.index("--executable") + 1] == str(executable)
        assert argv[argv.index("--hop-timeout-seconds") + 1] == "77"
        assert Path(argv[argv.index("--request") + 1]).is_file()
        assert Path(argv[0]).resolve() == world.wfc.resolve()
        assert call["env"]["TMPDIR"].endswith("-scratch/tmp") and "PYTHONPATH" not in call["env"]
        assert call["env"]["PATH"].split(os.pathsep)[:2] == [str(world.wfc.resolve().parent),
                                                            str(executable.parent)]
    data = json.loads((world.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert data["status"] == "q1_launched"
    for key in KEYS:
        run = data["runs"][key]
        assert run["state"] == "finished" and run["exit_code"] == 0 and run["launched"] is True
        assert (run["run_id"], run["commission_digest"], run["envelope_digest"]) == (
            _run_id(key), _hex(f"c{key}"), _hex(f"e{key}"))
        assert "exit 0" in (world.root / run["log"]).read_text(encoding="utf-8")
    listed = {e["path"] for e in data["resources"]}
    assert {"logs", "logs/q1a.log", "logs/q1b.log"} <= listed
    # written before the effect: a crash during the Run is never read as "not launched"
    assert [run["state"] for run in world.fake.inflight] == ["launching", "launching"]
    assert "Q1-A: exit 0" in capsys.readouterr().out


def test_launch_always_runs_both_and_reports_each_separately(tmp_path: Path, capsys):
    world = _launch_world(tmp_path, {"A": 23, "B": 0})
    assert q1.main(_launch_arguments(world), world.ctx) == 3
    assert [call["key"] for call in world.fake.calls] == ["A", "B"]
    out = capsys.readouterr().out
    assert "Q1-A: exit 23" in out and "Q1-B: exit 0" in out and "halt H-09" in out
    data = json.loads((world.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert data["runs"]["A"]["run_id"] is None and data["runs"]["B"]["run_id"] == _run_id("B")


def test_launch_never_launches_a_root_twice(tmp_path: Path, capsys):
    world = _launch_world(tmp_path)
    assert q1.main(_launch_arguments(world), world.ctx) == 0
    capsys.readouterr()
    assert q1.main(_launch_arguments(world), world.ctx) == 1
    assert "refused (launch_repeated)" in capsys.readouterr().err
    assert len(world.fake.calls) == 2
    # a root that holds even a half-written launch is no exception
    world2 = _launch_world(tmp_path / "second")
    data = json.loads((world2.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    data["runs"] = {"A": {"launched": True, "state": "launching"}}
    (world2.root / q1.MANIFEST_NAME).write_text(q1.canonical_json(data), encoding="utf-8")
    assert q1.main(_launch_arguments(world2), world2.ctx) == 1
    assert "refused (launch_repeated)" in capsys.readouterr().err
    assert world2.fake.calls == []


def test_a_variant_whose_provider_cli_is_missing_is_not_launched_but_the_other_is(
    tmp_path: Path, capsys,
):
    world = _launch_world(tmp_path)
    arguments = _launch_arguments(world)
    arguments[arguments.index("--claude") + 1] = str(tmp_path / "no-such-claude")
    assert q1.main(arguments, world.ctx) == 3
    assert [call["key"] for call in world.fake.calls] == ["B"]
    data = json.loads((world.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert data["runs"]["A"]["launched"] is False and "provider_cli_missing" in data["runs"]["A"]["reason"]
    assert "Q1-A: not launched" in capsys.readouterr().out
    assert q1.main(["verify", "--root", str(world.root), "--wfc", str(world.wfc), "--json"],
                   q1.Context(run=lambda *a, **k: q1.Result(2, "", ""))) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["runs"]["A"]["verdict"] == "not_run" and report["verdict"] != "passed"


@pytest.mark.parametrize("mutate, why", [
    (lambda r, v: r.update(authority_source="The workspace owner authorizes this."), "authority_source"),
    (lambda r, v: r.update(authority_source=f"Release order for {VERSION}: wheel {WHEEL_SHA}"),
     "authority_source"),
    (lambda r, v: r.update(commission_id="another-001"), "commission_id"),
])
def test_launch_passes_yes_only_under_the_release_order_of_these_files(
    tmp_path: Path, capsys, mutate, why: str,
):
    world = _launch_world(tmp_path)
    path = world.root / world.data["variants"]["B"]["request"]
    request = yaml.safe_load(path.read_text(encoding="utf-8"))
    mutate(request, None)
    path.write_text(yaml.safe_dump(request), encoding="utf-8")
    assert q1.main(_launch_arguments(world), world.ctx) == 1
    err = capsys.readouterr().err
    assert "refused (order_not_named)" in err and why in err
    assert world.fake.calls == []
    assert not (world.root / q1.LOGS_DIR).exists()


def test_launch_and_verify_refuse_an_unprepared_root_or_a_missing_wfc(tmp_path: Path, capsys):
    empty = tmp_path / "empty-root"
    empty.mkdir()
    for command in ("launch", "verify", "record"):
        extra = ["--release-evidence-repository", str(tmp_path / "r")] if command == "record" else []
        assert q1.main([command, "--root", str(empty), *extra]) == 1
        assert "refused (manifest_unreadable)" in capsys.readouterr().err
    world = _launch_world(tmp_path / "w")
    world.wfc.unlink()
    assert q1.main(_launch_arguments(world), world.ctx) == 1
    assert "refused (wfc_not_installed)" in capsys.readouterr().err
    old = _launch_world(tmp_path / "old")
    data = json.loads((old.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    del data["variants"]["A"]["title"]
    (old.root / q1.MANIFEST_NAME).write_text(q1.canonical_json(data), encoding="utf-8")
    old.data = data
    assert q1.main(["verify", "--root", str(old.root)], old.ctx) == 1
    assert "refused (manifest_incomplete)" in capsys.readouterr().err


def test_the_launch_output_is_read_for_the_run_id_and_both_digests_only():
    parsed = q1.parse_launch_output(OUTPUT.format(commission="1" * 64, envelope="2" * 64,
                                                 run_id="RUN-abc123"))
    assert parsed == {"run_id": "RUN-abc123", "commission_digest": "1" * 64,
                      "envelope_digest": "2" * 64}
    assert q1.parse_launch_output("refused\n") == {
        "run_id": None, "commission_digest": None, "envelope_digest": None}


# ------------------------------------------------------------------------ the CLI

def test_usage_text_names_the_new_subcommands_and_the_rules(capsys):
    with pytest.raises(SystemExit) as caught:
        q1.main(["--help"])
    assert caught.value.code == 0
    output = " ".join(capsys.readouterr().out.split())
    for word in ("launch", "verify", "record", "run", "not_run", "passed", "never substitutes",
                 "wfc report --json", "bugfix qualification", "release evidence repository"):
        assert word in output, word
    for command in ("launch", "verify", "record", "run", "post-status"):
        with pytest.raises(SystemExit):
            q1.main([command, "--help"])
        assert "--root" in capsys.readouterr().out
    # RPS-WI-05: the status post and its rules are in the usage text
    with pytest.raises(SystemExit):
        q1.main(["--help"])
    output = " ".join(capsys.readouterr().out.split())
    for word in ("post-status", "wfc/release-qualification", "--abandoned", "never printed",
                 "WFC_RELEASE_STATUS_TOKEN", "--dry-run"):
        assert word in output, word


def test_verify_json_is_canonical_and_exit_status_follows_the_verdict(tmp_path: Path, capsys):
    world = _world(tmp_path)
    assert q1.main(["verify", "--root", str(world.root), "--wfc", str(world.wfc), "--json"],
                   world.ctx) == 0
    text = capsys.readouterr().out
    assert text == q1.canonical_json(json.loads(text)) and json.loads(text)["verdict"] == "passed"
    assert str(tmp_path) not in text
    assert q1.main(["verify", "--root", str(world.root), "--wfc", str(world.wfc)], world.ctx) == 0
    assert "RESULT: passed" in capsys.readouterr().out
    failing = _world(tmp_path / "failing", a={"stray": True})
    assert q1.main(["verify", "--root", str(failing.root), "--wfc", str(failing.wfc)],
                   failing.ctx) == 3
    out = capsys.readouterr().out
    assert "[FAIL] 5 " in out and "RESULT: failed" in out


def test_the_tool_never_reads_the_text_of_wfc_status_and_names_no_home_path():
    source = TOOL_SOURCE.read_text(encoding="utf-8")
    assert "CLASSIFICATION:" not in source and "RUN STATUS" not in source
    for forbidden in ("/home/", "/Users/", "~/", "expanduser", "Path.home"):
        assert forbidden not in source, forbidden
