"""RPS-WI-04: the release-state inspector (scripts/wfc_release_state.py and
scripts/wfc_release_facts.py).

Everything is offline. The remote is a recorded-response fixture behind the
inspector's one injectable fetcher (tests/fixtures/release_state/); the local
repository is a real synthetic Git repository with a bare repository as its
"origin" (only the test, as the maintainer's stand-in, pushes, and only into
that bare repository); `wfc status` is a fake runner. No test touches the
network, a provider or the real repository.

A *world* is built cumulatively: world(k) is the evidence of states S00 to S<k>
and nothing beyond it, so each state fixture proves the state *and* that the
evidence of every earlier state holds with it.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "release_state"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


facts = _load("wfc_release_facts", ROOT / "scripts" / "wfc_release_facts.py")
state = _load("wfc_release_state_under_test", ROOT / "scripts" / "wfc_release_state.py")

VERSION = "0.1.0b5"
TAG = f"v{VERSION}"
REPO = "StefanSchade/workflow-coordinator"
API = f"https://api.github.com/repos/{REPO}"
ACCOUNT = "wfc-operator"
SUBJECT = f"chore(release): prepare {VERSION}"
WHEEL_BYTES, SDIST_BYTES = b"wheel-bytes", b"sdist-bytes"
WHEEL_NAME = f"workflow_coordinator-{VERSION}-py3-none-any.whl"
SDIST_NAME = f"workflow_coordinator-{VERSION}.tar.gz"
RUN_IDS = {"A": "RUN-aaaa0001", "B": "RUN-bbbb0002"}
RECORD_RUN_ID = "RUN-cccc0003"
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}, check=True)
    return done.stdout.strip()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fixture_text(relative: str, **substitutions: str) -> str:
    text = (FIXTURES / relative).read_text(encoding="utf-8")
    for name, value in substitutions.items():
        text = text.replace(f"@{name}@", value)
    return text


def advertisement(ls_remote_text: str) -> bytes:
    """The smart-HTTP v0 wire form of an ``ls-remote`` listing."""
    def line(payload: str) -> bytes:
        data = payload.encode()
        return b"%04x" % (len(data) + 4) + data

    out = line("# service=git-upload-pack\n") + b"0000"
    for number, entry in enumerate(ls_remote_text.splitlines()):
        sha, ref = entry.split("\t")
        suffix = "\0multi_ack thin-pack side-band agent=git/2\n" if number == 0 else "\n"
        out += line(f"{sha} {ref}{suffix}")
    return out + b"0000"


# ----------------------------------------------------------------------- world

class World:
    """The evidence of states S00 to S<stage>, as a local repository plus recordings."""

    def __init__(self, tmp_path: Path, stage: int, *, notes: str = "released"):
        self.tmp = tmp_path
        self.stage = stage
        self.notes = notes
        self.wheel, self.sdist = sha256(WHEEL_BYTES), sha256(SDIST_BYTES)
        self.responses: dict = {}
        self.requests: list = []
        self.commands: list = []
        self.status_text: dict = {}
        self.ledger: dict = {}
        self.record: dict | None = None
        self.origin = tmp_path / "origin.git"
        self.repo = tmp_path / "repo"
        self.evidence = tmp_path / "release-evidence"
        self.q1 = tmp_path / "q1"
        self.q1_evidence = tmp_path / "q1-evidence"
        self.release = None
        self.base = None
        self.tag_object = "7" * 40
        self.integrated: dict = {}
        self._build()

    # -- paths and URLs ------------------------------------------------------

    @property
    def ledger_path(self) -> Path:
        return self.evidence / VERSION / "ledger.json"

    @property
    def record_path(self) -> Path:
        return self.evidence / VERSION / "qualification-record.json"

    @property
    def manifest_path(self) -> Path:
        return self.q1 / "q1-manifest.json"

    def url_runs(self) -> str:
        return f"{API}/actions/runs?head_sha={self.release}&per_page=100"

    @staticmethod
    def url_jobs(run_id: int) -> str:
        return f"{API}/actions/runs/{run_id}/jobs?per_page=100"

    @staticmethod
    def url_approvals(run_id: int) -> str:
        return f"{API}/actions/runs/{run_id}/approvals"

    @staticmethod
    def url_pending(run_id: int) -> str:
        return f"{API}/actions/runs/{run_id}/pending_deployments"

    def url_statuses(self) -> str:
        return f"{API}/commits/{self.release}/statuses?per_page=100"

    URL_REMOTE = f"https://github.com/{REPO}.git/info/refs?service=git-upload-pack"
    URL_TESTPYPI = f"https://test.pypi.org/pypi/workflow-coordinator/{VERSION}/json"
    URL_PYPI = f"https://pypi.org/pypi/workflow-coordinator/{VERSION}/json"
    URL_ENVIRONMENT = f"{API}/environments/pypi"
    URL_RELEASE = f"{API}/releases/tags/{TAG}"
    URL_SUMS = f"https://github.com/{REPO}/releases/download/{TAG}/SHA256SUMS.txt"

    # -- recording -----------------------------------------------------------

    def serve(self, url: str, body, status: int = 200, headers: dict | None = None) -> None:
        if not isinstance(body, bytes):
            body = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.responses[url] = (status, headers or {}, body)

    def edit(self, url: str, change) -> None:
        status, headers, body = self.responses[url]
        data = json.loads(body)
        change(data)
        self.responses[url] = (status, headers, json.dumps(data).encode())

    def subs(self) -> dict:
        return {"RELEASE": self.release or "0" * 40, "TAGOBJ": self.tag_object,
                "WHEEL": self.wheel, "SDIST": self.sdist, "ACCOUNT": ACCOUNT}

    def serve_fixture(self, url: str, relative: str, status: int = 200) -> None:
        self.serve(url, fixture_text(relative, **self.subs()), status)

    def serve_ls_remote(self, relative: str | None = None, text: str | None = None) -> None:
        listing = text if text is not None else fixture_text(relative, **self.subs())
        self.serve(self.URL_REMOTE, advertisement(listing))

    def write_ledger(self) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.ledger_path.write_text(json.dumps(self.ledger, sort_keys=True), encoding="utf-8")

    def write_record(self, commit: bool = True) -> None:
        self.evidence.mkdir(exist_ok=True)
        if not (self.evidence / ".git").exists():
            subprocess.run(["git", "init", "-q", "-b", "main", str(self.evidence)], check=True,
                           env={**os.environ, **GIT_ENV})
        self.record_path.parent.mkdir(parents=True, exist_ok=True)
        self.record_path.write_text(json.dumps(self.record, sort_keys=True), encoding="utf-8")
        if commit:
            git(self.evidence, "add", "-A")
            git(self.evidence, "commit", "-q", "-m", "record")

    # -- construction --------------------------------------------------------

    def _build(self) -> None:
        stage = self.stage
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)],
                       check=True, env={**os.environ, **GIT_ENV})
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True,
                       env={**os.environ, **GIT_ENV})
        self._commit_release_files("0.1.0b4", "released", "chore: the previous release")
        git(self.repo, "remote", "add", "origin", str(self.origin))
        git(self.repo, "push", "-q", "origin", "main")
        self.base = git(self.repo, "rev-parse", "HEAD")
        if stage >= 1:
            self._commit_release_files(VERSION, self.notes, SUBJECT)
            self.release = git(self.repo, "rev-parse", "HEAD")
        if stage >= 3:
            git(self.repo, "push", "-q", "origin", "main")
        self.q1.mkdir()
        if stage >= 0:
            self.ledger["order"] = {"version": VERSION, "push_mode": "two-pushes",
                                    "settings_confirmed": True, "remote_tag_at_order": None,
                                    "status_account": ACCOUNT}
        if stage >= 2:
            self.ledger["preflight"] = {
                "commit": self.release,
                "gates": {name: 0 for name in state.REQUIRED_GATES},
                "probe": {"status": "passed", "failed": []},
            }
        self._remote_responses()
        if stage >= 7:
            self._q1_prepared()
        if stage >= 8:
            self._q1_executed()
        if stage >= 9:
            self.record = {
                "version": VERSION, "verdict": "passed",
                "artifacts": {"wheel": {"sha256": self.wheel}, "sdist": {"sha256": self.sdist}},
                "runs": {key: {"run_id": RUN_IDS[key], "verdict": "passed", "adapter": "codex",
                              "worker": f"model-{key}", "reviewer": f"reviewer-{key}"}
                         for key in "AB"},
                "limitation": "consumer smoke only",
            }
            self.write_record()
        if stage >= 14:
            self.ledger.setdefault("closure", {})["verification"] = {"status": "passed"}
        if stage >= 15:
            self._record_run()
        if stage >= 16:
            self._closed()
        if stage >= 0:
            self.write_ledger()

    def _commit_release_files(self, version: str, marker: str, subject: str) -> None:
        (self.repo / "pyproject.toml").write_text(
            f'[project]\nname = "workflow-coordinator"\nversion = "{version}"\n',
            encoding="utf-8")
        notes = self.repo / "docs" / "release_notes" / "release_notes.adoc"
        notes.parent.mkdir(parents=True, exist_ok=True)
        previous = notes.read_text(encoding="utf-8") if notes.exists() else ""
        notes.write_text(f"= WFC Release Notes\n\n== {version} -- {marker}\n\ntext\n\n{previous}",
                         encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", subject)

    def _remote_responses(self) -> None:
        stage = self.stage
        if stage < 3:
            self.serve_ls_remote(text=f"{self.base}\trefs/heads/main\n")
        elif stage < 5:
            self.serve_ls_remote("git/ls_remote_main.txt")
        else:
            self.serve_ls_remote("git/ls_remote_annotated_tag.txt")
        if self.release:
            self.serve(self.url_runs(), {"workflow_runs": []})
            if stage >= 4:
                self.serve_fixture(self.url_runs(), "github/runs_main.json")
            if stage >= 6:
                self.serve_fixture(self.url_runs(), "github/runs_main_and_tag.json")
            self.serve_fixture(self.url_jobs(1001), "github/jobs_main.json")
            jobs = {6: "staged", 11: "awaiting_approval", 12: "published", 13: "released"}
            chosen = max((k for k in jobs if k <= stage), default=None)
            if chosen is not None:
                self.serve_fixture(self.url_jobs(1002), f"github/jobs_tag_{jobs[chosen]}.json")
            self.serve(self.url_statuses(), [])
            if stage >= 10:
                self.serve_fixture(self.url_statuses(), "github/statuses_success.json")
        if stage >= 6:
            self.serve_fixture(self.URL_TESTPYPI, "index/pair.json")
        if stage >= 11:
            self.serve(self.url_approvals(1002), [])
            self.serve_fixture(self.url_pending(1002), "github/pending_pypi.json")
        if stage >= 12:
            self.serve_fixture(self.url_approvals(1002), "github/approvals_approved.json")
            self.serve(self.url_pending(1002), [])
            self.serve_fixture(self.URL_PYPI, "index/pair.json")
        if stage >= 13:
            self.serve_fixture(self.URL_RELEASE, "github/release_complete.json")
            self.serve_fixture(self.URL_SUMS, "github/SHA256SUMS.txt")
        self.serve_fixture(self.URL_ENVIRONMENT, "github/environment_pypi_reviewers.json")

    def _q1_prepared(self) -> None:
        for name, data in (("files/" + WHEEL_NAME, WHEEL_BYTES), ("files/" + SDIST_NAME,
                                                                 SDIST_BYTES)):
            path = self.q1 / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
        tree = "d" * 64
        variants = {}
        for key in "AB":
            checkout = self.q1 / "consumers" / key.lower() / f"greeter-q1{key.lower()}"
            checkout.mkdir(parents=True)
            variants[key] = {"checkout": f"consumers/{key.lower()}/greeter-q1{key.lower()}"}
            self.status_text[checkout.name] = "CLASSIFICATION: not_launched\nMESSAGE: not launched\n"
        (self.q1 / "venv").mkdir()
        self.q1_evidence.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.q1_evidence)], check=True,
                       env={**os.environ, **GIT_ENV})
        self.manifest = {
            "schema_version": 1, "version": VERSION, "tag": TAG, "status": "prepared",
            "tagged_commit": self.release,
            "files": {"wheel": {"filename": WHEEL_NAME, "sha256": self.wheel,
                                "path": "files/" + WHEEL_NAME},
                      "sdist": {"filename": SDIST_NAME, "sha256": self.sdist,
                                "path": "files/" + SDIST_NAME}},
            "identity": {"expected_tree_sha256": tree, "implementation_tree_sha256": tree,
                         "source_commit": None, "tagged_tree_sha256": tree,
                         "tree_digest_source": "tagged_commit", "version": VERSION},
            "variants": variants,
            "evidence_repository": str(self.q1_evidence),
            "resources": [
                {"kind": "files", "path": "files", "persistent": False},
                {"kind": "venv", "path": "venv", "persistent": False},
                {"kind": "consumers", "path": "consumers", "persistent": False},
                {"kind": "evidence_repository", "path": str(self.q1_evidence),
                 "persistent": True},
            ],
        }
        self.write_manifest()

    def write_manifest(self) -> None:
        self.manifest_path.write_text(json.dumps(self.manifest, sort_keys=True), encoding="utf-8")

    def _q1_executed(self) -> None:
        for key in "AB":
            name = f"greeter-q1{key.lower()}"
            self.status_text[name] = fixture_text("wfc/status_completed.txt", RUNID=RUN_IDS[key])
            directory = self.q1_evidence / "archive" / "2026-12" / f"{RUN_IDS[key][4:]}-greeter"
            directory.mkdir(parents=True)
            (directory / "manifest.json").write_text("{}", encoding="utf-8")
            (directory / "audit.json").write_text('{"anomaly_count": 0}', encoding="utf-8")
            (directory / "run.json").write_text(json.dumps({
                "hops": [{"role": "independent_reviewer", "applied_route": "accept",
                          "outcome": "completed"}], "findings": []}), encoding="utf-8")
        git(self.q1_evidence, "add", "-A")
        git(self.q1_evidence, "commit", "-q", "-m", "archive")

    def _record_run(self) -> None:
        checkout = self.q1 / "consumers" / "record"
        checkout.mkdir(parents=True, exist_ok=True)
        self.status_text["record"] = fixture_text("wfc/status_completed.txt",
                                                  RUNID=RECORD_RUN_ID)
        chapter = (self.repo / "docs" / "cold_storage" / "project_history" / VERSION
                   / f"30-the-release-of-{VERSION}.adoc")
        chapter.parent.mkdir(parents=True)
        chapter.write_text("= The release\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "docs: the release record")
        self.integrated["record"] = git(self.repo, "rev-parse", "HEAD")
        self.ledger.setdefault("closure", {})["record_run"] = {
            "checkout": "consumers/record", "run_id": RECORD_RUN_ID,
            "integrated_commit": self.integrated["record"]}

    def _closed(self) -> None:
        archive = self.repo / "docs" / "cold_storage" / "backlog" / VERSION / "archive.txt"
        archive.parent.mkdir(parents=True)
        archive.write_text("archived\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "docs: archive")
        self.integrated["archive"] = git(self.repo, "rev-parse", "HEAD")
        removed = [r["path"] for r in self.manifest["resources"] if not r["persistent"]]
        closure = self.ledger["closure"]
        closure["archive"] = {"integrated_commit": self.integrated["archive"]}
        closure["preserved"] = True
        closure["cleanup"] = {"removed": removed}
        closure["completion_report_sent"] = True
        closure["credential"] = {"decision": "continue", "expiry": "2027-01-31"}
        for name in removed:
            shutil.rmtree(self.q1 / name)

    # -- the seams -----------------------------------------------------------

    def fetcher(self):
        def fetch(request):
            self.requests.append(request)
            entry = self.responses.get(request.url)
            if entry is None:
                return facts.Response(404, {}, b'{"message": "Not Found"}')
            return facts.Response(entry[0], entry[1], entry[2])
        return fetch

    def runner(self):
        def run(argv, *, cwd=None, env=None, timeout=60):
            argv = [str(a) for a in argv]
            self.commands.append(argv)
            if argv[0] == "git":
                return facts.default_run(argv, cwd=cwd, env=env, timeout=timeout)
            assert argv[0] == "fake-wfc" and argv[1] == "status", argv
            name = Path(argv[argv.index("--repository") + 1]).name
            return facts.Result(0, self.status_text[name], "")
        return run

    def config(self, **changes):
        values = dict(version=VERSION, repository=self.repo, ledger=self.ledger_path,
                      record=self.record_path, q1_manifest=self.manifest_path,
                      evidence_repo=self.evidence, wfc="fake-wfc", status_account=ACCOUNT,
                      github_repo=REPO)
        values.update(changes)
        return state.Config(**values)

    def reader(self, **options):
        return facts.Reader(self.fetcher(), sleep=lambda seconds: None, **options)

    def assess(self, **changes):
        return state.assess(self.config(**changes), self.reader(), self.runner())

    def main(self, *arguments: str):
        out = io.StringIO()
        code = state.main(
            [*arguments, "--version", VERSION, "--repository", str(self.repo),
             "--evidence-repo", str(self.evidence), "--q1-manifest", str(self.manifest_path),
             "--wfc", "fake-wfc", "--status-account", ACCOUNT, "--github-repo", REPO],
            fetcher=self.fetcher(), run=self.runner(), environ={}, out=out,
            sleep=lambda seconds: None)
        return code, out.getvalue()


def world_in(tmp_path: Path, name: str, stage: int, **options) -> World:
    directory = tmp_path / name
    directory.mkdir()
    return World(directory, stage, **options)


def halt_ids(assessment) -> set:
    return {halt["id"] for halt in assessment.halts}


# ------------------------------------------------------------- every state

EXPECTED_NEXT = {k: (v[0], v[1]) for k, v in state.NEXT_ACTIONS.items()}


@pytest.mark.parametrize("stage", list(range(17)))
def test_every_state_is_named_with_its_next_action(tmp_path, stage):
    world = World(tmp_path, stage)
    assessment = world.assess()
    assert assessment.halts == [], assessment.halts
    assert assessment.state_index == stage, (assessment.state, [
        (c.holds, c.missing) for c in assessment.checks[: stage + 2]])
    assert (assessment.state[0], assessment.state[1]) == state.STATES[stage]
    assert (assessment.next_action["action"], assessment.next_action["owner"]) == \
        EXPECTED_NEXT[stage]
    assert assessment.unreadable == []
    for index in range(stage + 1):
        assert assessment.checks[index].holds is True, (index, assessment.checks[index])


def test_without_an_order_no_state_is_reached(tmp_path):
    world = World(tmp_path, -1)
    assessment = world.assess()
    assert assessment.state_index == -1 and assessment.state[1] == "no_order"
    assert assessment.next_action["action"] == "record_order"
    assert assessment.next_action["owner"] == "Maintainer"


def test_the_state_table_matches_the_target_process():
    assert [s[0] for s in state.STATES] == [f"S{i:02d}" for i in range(17)]
    assert [s[1] for s in state.STATES] == [
        "ordered", "prepared", "preflighted", "main_pushed", "main_green", "tag_pushed",
        "staged", "q1_prepared", "q1_executed", "q1_verified", "qualification_posted",
        "awaiting_approval", "published", "released", "verified", "recorded", "closed"]
    assert set(state.HALTS) == {f"H-{i:02d}" for i in range(1, 21)}


def test_atomic_push_mode_reads_the_tag_run_for_s04(tmp_path):
    world = World(tmp_path, 6)
    world.ledger["order"]["push_mode"] = "atomic"
    world.write_ledger()
    # no `push` run on main: the tag run's check and python-compat are S04's evidence
    world.edit(world.url_runs(), lambda d: d["workflow_runs"].pop(0))
    world.serve_fixture(world.url_jobs(1002), "github/jobs_tag_staged.json")
    assessment = world.assess()
    assert assessment.state_index == 6 and assessment.halts == []


def test_a_waiting_state_reports_its_progress_and_names_the_ci_owner(tmp_path):
    world = World(tmp_path, 4)
    world.serve_fixture(world.url_runs(), "github/runs_main_and_tag.json")
    world.serve_fixture(world.url_jobs(1002), "github/jobs_tag_staged.json")
    world.edit(world.url_jobs(1002), lambda d: d["jobs"].pop())  # publish-testpypi not yet
    world.serve_ls_remote("git/ls_remote_annotated_tag.txt")
    assessment = world.assess()
    assert assessment.state_index == 5
    assert assessment.next_action["owner"] == "CI"
    assert any("publish-testpypi" in note for note in assessment.notes)


# ------------------------------------------------------------ never writes

def _tree_snapshot(*roots: Path) -> dict:
    snapshot = {}
    for root in roots:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                snapshot[str(path)] = (path.read_bytes(), path.stat().st_mtime_ns)
    return snapshot


@pytest.mark.parametrize("stage", [1, 8, 16])
def test_inspection_never_writes(tmp_path, stage):
    world = World(tmp_path, stage)
    before = _tree_snapshot(tmp_path)
    for command in (("inspect",), ("inspect", "--json"), ("next",), ("next", "--check", "push_tag"),
                    ("notice", "--kind", "gates")):
        world.main(*command)
    assert _tree_snapshot(tmp_path) == before
    allowed = set(facts.READ_ONLY_GIT)
    for argv in world.commands:
        if argv[0] == "git":
            assert argv[3] in allowed, argv
        else:
            assert argv[:2] == ["fake-wfc", "status"]
    assert all(isinstance(r, facts.Request) and r.url.startswith("https://")
               for r in world.requests)
    assert facts.Request._fields == ("url", "headers")  # a GET carries no method or body


@pytest.mark.parametrize("subcommand", ["commit", "push", "fetch", "tag", "update-ref", "add",
                                        "config", "checkout", "reset", "clean", "gc", "remote"])
def test_the_git_reader_refuses_everything_but_its_read_only_list(tmp_path, subcommand):
    reader = facts.LocalGit(tmp_path, lambda argv, **kw: pytest.fail("must not run"))
    with pytest.raises(facts.ReadOnlyViolation):
        reader.git(subcommand, "x")


# ---------------------------------------------------------------- the halts

def _remote_moved(w):
    w.serve_ls_remote(text=f"{'f' * 40}\trefs/heads/main\n")


def _two_commits_ahead(w):
    git(w.repo, "commit", "-q", "--allow-empty", "-m", "another commit")


def _red_gate(w):
    w.ledger["preflight"]["gates"]["test"] = 1
    w.write_ledger()


def _probe_failed(w):
    w.ledger["preflight"]["probe"] = {"status": "failed", "failed": ["model B"]}
    w.write_ledger()


def _check_failed(w):
    w.edit(w.url_jobs(1001), lambda d: d["jobs"][0].update(conclusion="failure"))


def _settings_unreadable(w):
    w.ledger["order"]["settings_confirmed"] = False
    w.write_ledger()
    w.serve(w.URL_ENVIRONMENT, {"message": "Not Found"}, status=404)


def _no_reviewer(w):
    w.ledger["order"]["settings_confirmed"] = False
    w.write_ledger()
    w.serve_fixture(w.URL_ENVIRONMENT, "github/environment_pypi_none.json")


def _lightweight(w):
    w.serve_ls_remote("git/ls_remote_lightweight_tag.txt")


def _tag_elsewhere(w):
    w.serve_ls_remote(text=f"{w.release}\trefs/heads/main\n{w.tag_object}\trefs/tags/{TAG}\n"
                           f"{'9' * 40}\trefs/tags/{TAG}^{{}}\n")


def _tag_before_order(w):
    w.ledger["order"]["remote_tag_at_order"] = "8" * 40
    w.write_ledger()


def _third_file(w):
    def add(data):
        data["urls"].append({"filename": f"workflow_coordinator-{VERSION}.zip",
                             "packagetype": "bdist_dumb", "url": "https://x.invalid/z",
                             "digests": {"sha256": "e" * 64}})
    w.edit(w.URL_TESTPYPI, add)


def _download_differs(w):
    w.manifest["files"]["wheel"]["sha256"] = "c" * 64
    w.write_manifest()


def _tree_differs(w):
    w.manifest["identity"]["implementation_tree_sha256"] = "c" * 64
    w.write_manifest()


def _q1_refused_probe(w):
    w.status_text["greeter-q1a"] = fixture_text("wfc/status_refused_probe.txt", RUNID=RUN_IDS["A"])


def _review_not_accepting(w):
    path = next((w.q1_evidence / "archive").rglob("run.json"))
    path.write_text(json.dumps({"hops": [{"role": "independent_reviewer",
                                          "applied_route": "return", "outcome": "completed"}],
                                "findings": [{"state": "open"}]}), encoding="utf-8")


def _record_verdict(verdict):
    def change(w):
        w.record["verdict"] = verdict
        w.write_record()
    return change


def _status_post_refused(w):
    w.ledger["status_post"] = {"outcome": "refused", "reason": "credential expired"}
    w.write_ledger()
    w.serve(w.url_statuses(), [])


def _foreign_status(w):
    def change(data):
        data.insert(0, {"id": 9999, "state": "success", "context": state.F.STATUS_CONTEXT,
                        "description": f"w={w.wheel} s={w.sdist}",
                        "created_at": "2026-12-20T11:00:00Z", "creator": {"login": "intruder"}})
    w.edit(w.url_statuses(), change)


def _failure_status(w):
    def change(data):
        data.insert(0, {"id": 9999, "state": "failure", "context": state.F.STATUS_CONTEXT,
                        "description": "abandoned", "created_at": "2026-12-20T11:00:00Z",
                        "creator": {"login": ACCOUNT}})
    w.edit(w.url_statuses(), change)


def _gate_failed(w):
    def change(data):
        for job in data["jobs"]:
            if job["name"] == "qualification-gate":
                job.update(conclusion="failure")
    w.edit(w.url_jobs(1002), change)


def _stale_record(w):
    w.record["artifacts"]["wheel"]["sha256"] = "c" * 64
    w.write_record()


def _status_other_digests(w):
    def change(data):
        data[0]["description"] = f"w={'c' * 64} s={'d' * 64}"
    w.edit(w.url_statuses(), change)


def _publish_running_without_approval(w):
    def change(data):
        for job in data["jobs"]:
            if job["name"] == "publish-pypi":
                job.update(status="in_progress", conclusion=None)
    w.edit(w.url_jobs(1002), change)
    w.serve(w.url_approvals(1002), [])


def _publish_failed(w):
    def change(data):
        for job in data["jobs"]:
            if job["name"] == "publish-pypi":
                job.update(conclusion="failure")
    w.edit(w.url_jobs(1002), change)


def _pypi_nothing(w):
    w.serve(w.URL_PYPI, {"message": "Not Found"}, status=404)


def _pypi_partial(w):
    w.edit(w.URL_PYPI, lambda d: d["urls"].pop())


def _release_job_failed(w):
    def change(data):
        for job in data["jobs"]:
            if job["name"] == "release":
                job.update(conclusion="failure")
    w.edit(w.url_jobs(1002), change)


def _pypi_digest_differs(w):
    w.edit(w.URL_PYPI, lambda d: d["urls"][0]["digests"].update(sha256="c" * 64))


def _verification_exhausted(w):
    w.ledger["closure"]["verification"] = {"status": "exhausted"}
    w.write_ledger()


def _record_run_stopped(w):
    w.status_text["record"] = fixture_text("wfc/status_refused_probe.txt", RUNID=RECORD_RUN_ID)


def _cleanup_outside_manifest(w):
    w.ledger["closure"]["cleanup"]["removed"].append("somewhere/else")
    w.write_ledger()


def _evidence_repository_removed(w):
    shutil.rmtree(w.q1_evidence)


def _two_tag_runs(w):
    def change(data):
        extra = dict(data["workflow_runs"][1], id=1003)
        data["workflow_runs"].append(extra)
    w.edit(w.url_runs(), change)


def _pypi_without_publication(w):
    w.serve_fixture(w.URL_PYPI, "index/pair.json")


def _missing_preflight(w):
    del w.ledger["preflight"]
    w.write_ledger()


def _second_prepare_commit(w):
    git(w.repo, "commit", "-q", "--allow-empty", "-m", SUBJECT)


# (halt id, world stage, mutation, a fragment that the failing evidence must contain)
HALT_CASES = [
    ("H-01", 2, _remote_moved, "moved"),
    ("H-01", 1, _two_commits_ahead, "commit(s) ahead"),
    ("H-01", 1, lambda w: None, "(released)"),
    ("H-02", 2, _red_gate, "make test"),
    ("H-03", 2, _probe_failed, "model B"),
    ("H-04", 4, _check_failed, "failure"),
    ("H-05", 2, _settings_unreadable, "unreadable"),
    ("H-05", 2, _no_reviewer, "no required reviewer"),
    ("H-06", 5, _lightweight, "lightweight"),
    ("H-06", 5, _tag_elsewhere, "9999"),
    ("H-06", 5, _tag_before_order, "existed"),
    ("H-07", 6, _third_file, ".zip"),
    ("H-07", 7, _download_differs, "wheel"),
    ("H-08", 7, _tree_differs, "implementation_tree_sha256"),
    ("H-09", 8, _q1_refused_probe, "refused_probe"),
    ("H-09", 9, _record_verdict("not_run"), "not_run"),
    ("H-10", 8, _review_not_accepting, "accepting independent review"),
    ("H-11", 9, _record_verdict("failed"), "failed"),
    ("H-12", 9, _status_post_refused, "credential expired"),
    ("H-13", 10, _foreign_status, "foreign creator"),
    ("H-13", 10, _failure_status, "final for the version"),
    ("H-13", 11, _gate_failed, "qualification-gate"),
    ("H-13", 9, _stale_record, "stale record"),
    ("H-13", 11, lambda w: (_gate_failed(w), _status_other_digests(w)), "stale record"),
    ("H-14", 12, _publish_running_without_approval, "no approval entry"),
    ("H-14", 12, lambda w: (_publish_failed(w), _pypi_nothing(w)), "nothing uploaded"),
    ("H-15", 12, lambda w: (_publish_failed(w), _pypi_partial(w)), "partial upload"),
    ("H-15", 13, _release_job_failed, "release job"),
    ("H-16", 12, _pypi_digest_differs, "wheel sha256"),
    ("H-17", 14, _verification_exhausted, "retry window"),
    ("H-18", 15, _record_run_stopped, "release-record"),
    ("H-19", 16, _cleanup_outside_manifest, "somewhere/else"),
    ("H-19", 16, _evidence_repository_removed, "Q1 Evidence repository"),
    ("H-20", 6, _two_tag_runs, "2 tag runs"),
    ("H-20", 2, _pypi_without_publication, "no tag run published it"),
    ("H-20", 3, _missing_preflight, "evidence of S03"),
    ("H-20", 1, _second_prepare_commit, "exactly one prepare commit"),
    ("H-20", 10, _status_other_digests, "other digests"),
]


@pytest.mark.parametrize("halt_id,stage,mutate,fragment", HALT_CASES)
def test_every_fact_detectable_halt_is_named_with_its_report(tmp_path, halt_id, stage, mutate,
                                                             fragment):
    world = World(tmp_path, stage, notes="planned" if fragment == "(released)" else "released")
    mutate(world)
    assessment = world.assess()
    assert halt_id in halt_ids(assessment), (assessment.state, assessment.halts)
    halt = next(h for h in assessment.halts if h["id"] == halt_id)
    klass, decision, whom, recovery = state.HALTS[halt_id]
    # the report fields of target-process "Controlled halts"
    assert halt["state_reached"].startswith("S") or halt["state_reached"] == "no release order"
    assert halt["failing_evidence"], "the failing evidence is named"
    for item in halt["failing_evidence"]:
        assert item["evidence"] and item["expected"] and item["observed"]
    assert fragment in json.dumps(halt["failing_evidence"])
    assert set(halt["spent"]) == {"tag", "testpypi_version", "pypi_version"}
    assert isinstance(halt["intact"], list) and isinstance(halt["held_resources"], list)
    assert halt["recovery_row"] == (state.RECOVERY_ROWS[recovery] if recovery else None)
    assert halt["needed"] == {"decision": decision, "from": whom}
    assert halt["class"] == klass
    # a halt stops every step that could spend or publish
    assert assessment.next_action["action"] == "report_halt"


def test_every_halt_of_the_target_process_is_covered_by_a_case():
    assert {case[0] for case in HALT_CASES} == set(state.HALTS)


def test_inspect_exits_3_and_prints_the_halt_report(tmp_path):
    world = World(tmp_path, 4)
    _check_failed(world)
    code, out = world.main("inspect")
    assert code == 3
    for needle in ("HALT H-04", "evidence:", "expected:", "observed:", "spent:", "intact:",
                   "recovery table row: Failed before any upload, caused by this repository",
                   "needed from", "resources held:"):
        assert needle in out
    code, out = world.main("inspect", "--json")
    assert code == 3 and json.loads(out)["halts"][0]["id"] == "H-04"


def test_an_unreadable_environment_is_reported_not_guessed(tmp_path):
    world = World(tmp_path, 2)
    _settings_unreadable(world)
    assessment = world.assess()
    assert assessment.state_index == 1
    assert assessment.checks[2].holds is None
    assert any("pypi" in line and "unreadable" in line for line in assessment.unreadable)
    assert "H-05" in halt_ids(assessment)
    # with the confirmation sentence in the order the halt does not arise
    world.ledger["order"]["settings_confirmed"] = True
    world.write_ledger()
    assert "H-05" not in halt_ids(world.assess())
    assert world.assess().state_index == 2


def test_the_environment_is_tried_before_the_order_sentence_is_needed(tmp_path):
    world = World(tmp_path, 2)
    world.ledger["order"]["settings_confirmed"] = False
    world.write_ledger()
    assessment = world.assess()
    assert assessment.state_index == 2 and assessment.halts == []
    assert any(r.url == world.URL_ENVIRONMENT for r in world.requests)


def test_an_unreadable_remote_stops_the_chain_without_a_guess(tmp_path):
    world = World(tmp_path, 5)
    world.serve(world.URL_REMOTE, "boom", status=500)
    assessment = world.assess()
    assert assessment.state_index == 2
    assert assessment.next_action["action"] == "restore_readability"
    assert any("HTTP 500" in line for line in assessment.unreadable)
    assert assessment.halts == []


# ------------------------------------------------------------ never repeated

@pytest.mark.parametrize("action,allowed_stage,forbidden_stage", [
    ("create_tag", 4, 5), ("push_tag", 4, 5), ("rerun_publish_testpypi", 5, 6),
    ("rerun_publish_pypi", 11, 12), ("launch_q1_run", 7, 8),
])
def test_the_never_repeat_list_is_enforced_by_next(tmp_path, action, allowed_stage,
                                                   forbidden_stage):
    allowed = world_in(tmp_path, "allowed", allowed_stage)
    forbidden = world_in(tmp_path, "forbidden", forbidden_stage)
    assert allowed.main("next", "--check", action)[0] == 0
    code, out = forbidden.main("next", "--check", action)
    assert code == 3 and "forbidden" in out and state.NEVER_REPEAT[action] in out


def test_a_partial_pypi_upload_forbids_a_second_upload(tmp_path):
    world = World(tmp_path, 12)
    _publish_failed(world)
    _pypi_partial(world)
    assert world.main("next", "--check", "rerun_publish_pypi")[0] == 3
    assert "H-15" in halt_ids(world.assess())


def test_a_failure_status_is_never_overwritten_by_success(tmp_path):
    world = World(tmp_path, 9)
    assert world.main("next", "--check", "post_success_status")[0] == 0
    world.serve(world.url_statuses(), [{"id": 1, "state": "failure",
                                        "context": state.F.STATUS_CONTEXT, "description": "x",
                                        "created_at": "2026-12-20T10:00:00Z",
                                        "creator": {"login": ACCOUNT}}])
    code, out = world.main("next", "--check", "post_success_status")
    assert code == 3 and "final" in out


def test_the_approval_is_never_inferred_and_the_notice_is_never_sent_twice(tmp_path):
    world = World(tmp_path, 11)
    assert world.main("next", "--check", "infer_approval")[0] == 3
    assert world.main("next", "--check", "send_approval_notice")[0] == 0
    world.ledger["notice"] = {"approval_sent": True}
    world.write_ledger()
    assert world.main("next", "--check", "send_approval_notice")[0] == 3
    code, _ = world.main("notice")
    assert code == 3


def test_next_never_prints_a_forbidden_action(tmp_path):
    # a running Q1 Run: S07 would say "launch"; the evidence forbids a second lifecycle
    world = World(tmp_path, 7)
    world.status_text["greeter-q1a"] = fixture_text("wfc/status_engine_active.txt",
                                                    RUNID=RUN_IDS["A"])
    assessment = world.assess()
    assert assessment.state_index == 7 and assessment.halts == []
    assert "launch_q1_run" in assessment.forbidden
    assert assessment.next_action["action"] == "resume_q1"
    code, out = world.main("next", "--json")
    assert code == 0 and json.loads(out)["next"]["action"] == "resume_q1"
    # a lightweight tag: no re-tag is proposed, the halt is
    tagged = world_in(tmp_path, "tagged", 4)
    _lightweight(tagged)
    result = tagged.assess()
    assert "H-06" in halt_ids(result) and result.next_action["action"] == "report_halt"
    assert tagged.main("next", "--check", "push_tag")[0] == 3


def test_a_stopped_q1_run_is_never_launched_again(tmp_path):
    world = World(tmp_path, 8)
    _q1_refused_probe(world)
    assessment = world.assess()
    assert "H-09" in halt_ids(assessment)
    assert world.main("next", "--check", "launch_q1_run")[0] == 3


def test_the_recorded_environment_read_carries_s02_once_the_tag_exists(tmp_path):
    world = World(tmp_path, 5)
    world.ledger["order"]["settings_confirmed"] = False
    world.ledger["preflight"]["environment"] = {"required_reviewer": True}
    world.write_ledger()
    assessment = world.assess()
    assert assessment.state_index == 5 and assessment.halts == []
    del world.ledger["preflight"]["environment"]
    world.write_ledger()
    assessment = world.assess()
    assert assessment.state_index == 1 and "H-05" in halt_ids(assessment)


def test_unknown_actions_are_a_usage_error(tmp_path):
    world = World(tmp_path, 4)
    assert world.main("next", "--check", "nonsense")[0] == 2


# --------------------------------------------------------------------- wait

def _scripted(monkeypatch, assessments):
    queue = list(assessments)
    monkeypatch.setattr(state, "assess", lambda config, reader, run=None: queue.pop(0))
    return queue


def _fake_assessment(index, halts=()):
    return state.Assessment(VERSION, index, [], [{"id": h} for h in halts],
                            {"action": "x", "owner": "y", "description": "z"}, {}, [], [], {}, [],
                            [], [])


def test_wait_polls_at_a_bounded_interval_until_the_state(monkeypatch):
    _scripted(monkeypatch, [_fake_assessment(3), _fake_assessment(3), _fake_assessment(4),
                            _fake_assessment(6)])
    sleeps, lines, now = [], [], [0.0]

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds
    code, final = state.wait_for(state.Config(version=VERSION), None, 6, interval=1,
                                 timeout=10_000, sleep=sleep, clock=lambda: now[0],
                                 emit=lines.append)
    assert code == 0 and final.state_index == 6
    assert sleeps == [state.MIN_INTERVAL] * 3          # 1 s is raised to the lower bound
    assert [line.split(": ")[1] for line in lines] == [
        "S03 main_pushed", "S04 main_green", "S06 staged"]   # one line per change of state


def test_wait_clamps_a_long_interval(monkeypatch):
    _scripted(monkeypatch, [_fake_assessment(0), _fake_assessment(1)])
    sleeps = []
    code, _ = state.wait_for(state.Config(version=VERSION), None, 1, interval=99_999,
                             timeout=10_000, sleep=sleeps.append, clock=lambda: 0.0,
                             emit=lambda line: None)
    assert code == 0 and sleeps == [state.MAX_INTERVAL]


def test_wait_stops_at_a_halt(monkeypatch):
    _scripted(monkeypatch, [_fake_assessment(3), _fake_assessment(3, halts=["H-04"])])
    sleeps = []
    code, final = state.wait_for(state.Config(version=VERSION), None, 6, sleep=sleeps.append,
                                 clock=lambda: 0.0, emit=lambda line: None)
    assert code == state.EXIT_HALT and final.halts == [{"id": "H-04"}]
    assert len(sleeps) == 1


def test_wait_stops_at_the_timeout(monkeypatch):
    _scripted(monkeypatch, [_fake_assessment(3)] * 10)
    now, sleeps = [0.0], []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds
    code, _ = state.wait_for(state.Config(version=VERSION), None, 6, interval=60, timeout=150,
                             sleep=sleep, clock=lambda: now[0], emit=lambda line: None)
    assert code == state.EXIT_TIMEOUT and sleeps == [60, 60]


def test_wait_through_the_cli(tmp_path):
    world = World(tmp_path, 6)
    code, out = world.main("wait", "--until", "S06")
    assert code == 0 and "S06 staged" in out
    code, out = world.main("wait", "--until", "staged")
    assert code == 0
    code, out = world.main("wait", "--until", "S07", "--timeout", "1")
    assert code == state.EXIT_TIMEOUT and "timed out before S07 q1_prepared" in out
    assert world.main("wait", "--until", "S99")[0] == 2
    _check_failed(world)
    assert world.main("wait", "--until", "S07")[0] == state.EXIT_HALT


# ------------------------------------------------------------------- notice

def test_the_approval_notice_carries_the_required_content(tmp_path):
    world = World(tmp_path, 11)
    code, out = world.main("notice")
    assert code == 0
    for needle in (VERSION, TAG, world.release, "G1", "G2", "G3", "G4", "G5", "G6", "G9",
                   RUN_IDS["A"], RUN_IDS["B"], "verdict passed", "consumer smoke only",
                   "model-A", world.wheel, world.sdist,
                   sha256(world.record_path.read_bytes()), "qualification-gate passed",
                   "actions/runs/1002", "No reply in chat is expected"):
        assert needle in out, needle
    assert "?" not in out                                     # it is not a question


def test_the_notice_is_refused_outside_s11(tmp_path):
    for stage in (10, 12):
        assert world_in(tmp_path, f"s{stage}", stage).main("notice")[0] == 3


def test_the_gate_summary_is_available_and_says_what_is_not_observed(tmp_path):
    world = World(tmp_path, 3)
    code, out = world.main("notice", "--kind", "gates")
    assert code == 0 and "G1: not observed" in out and "G7: record verdict no record" in out
    late = world_in(tmp_path, "late", 11)
    code, out = late.main("notice", "--kind", "gates")
    assert "G6: success" in out and "G9: success" in out and "G7: record verdict passed" in out


# ------------------------------------------------------- readers and the seam

def test_canonical_json_is_deterministic_and_path_and_token_free(tmp_path):
    world = World(tmp_path, 8)
    first = world.main("inspect", "--json")[1]
    second = world.main("inspect", "--json")[1]
    assert first == second
    assert list(json.loads(first)) == sorted(json.loads(first))
    assert str(tmp_path) not in first and "/home/" not in first
    assert any("evidence_repository: outside the Q1 root (persistent)" in held
               for held in json.loads(first)["held_resources"])


def test_the_token_goes_only_to_the_github_api_and_is_never_printed(tmp_path):
    world = World(tmp_path, 6)
    seen = []

    def fetch(request):
        seen.append(request)
        return world.fetcher()(request)
    out = io.StringIO()
    state.main(["inspect", "--version", VERSION, "--repository", str(world.repo),
                "--evidence-repo", str(world.evidence), "--q1-manifest",
                str(world.manifest_path), "--wfc", "fake-wfc", "--status-account", ACCOUNT,
                "--github-repo", REPO, "--token-env", "MY_READ_TOKEN"],
               fetcher=fetch, run=world.runner(), environ={"MY_READ_TOKEN": "s3cret-token"},
               out=out)
    with_token = [r for r in seen if dict(r.headers).get("Authorization")]
    assert with_token and all(r.url.startswith("https://api.github.com/") for r in with_token)
    assert all("Authorization" not in dict(r.headers) for r in seen
               if not r.url.startswith("https://api.github.com/"))
    assert "s3cret-token" not in out.getvalue()


def test_a_rate_limit_is_backed_off_from_and_reported(tmp_path):
    sleeps = []
    answers = [facts.Response(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1005"},
                              b"{}"),
               facts.Response(200, {}, b'{"workflow_runs": []}')]
    reader = facts.Reader(lambda request: answers.pop(0), sleep=sleeps.append,
                          clock=lambda: 1000.0)
    fact = reader.workflow_runs("a" * 40)
    assert fact.ok and fact.value == [] and sleeps == [6.0]
    assert reader.backoffs and "backed off 6 s" in reader.backoffs[0]


def test_a_rate_limit_that_does_not_clear_is_reported_as_unreadable(tmp_path):
    reader = facts.Reader(
        lambda request: facts.Response(429, {"retry-after": "3600"}, b"{}"),
        sleep=lambda s: pytest.fail("must not wait an hour"), clock=lambda: 0.0)
    fact = reader.run_jobs(7)
    assert fact.unreadable and "rate limited" in fact.detail
    # persistent short limits give up after the bounded number of attempts
    sleeps = []
    reader = facts.Reader(lambda request: facts.Response(429, {"retry-after": "1"}, b"{}"),
                          sleep=sleeps.append, max_attempts=3)
    assert reader.run_jobs(7).unreadable and len(sleeps) == 2


def test_a_rate_limit_is_visible_in_the_assessment(tmp_path):
    world = World(tmp_path, 4)
    original = world.fetcher()
    calls = {"n": 0}

    def fetch(request):
        if request.url == world.url_runs() and calls["n"] == 0:
            calls["n"] += 1
            return facts.Response(403, {"x-ratelimit-remaining": "0",
                                        "x-ratelimit-reset": "100"}, b"{}")
        return original(request)
    reader = facts.Reader(fetch, sleep=lambda s: None, clock=lambda: 95.0)
    assessment = state.assess(world.config(), reader, world.runner())
    assert assessment.state_index == 4
    assert any("backed off" in note for note in assessment.notes)


def test_transport_failures_are_unreadable_facts_not_crashes(tmp_path):
    def broken(request):
        raise facts.FetchError("connection refused")
    reader = facts.Reader(broken)
    assert reader.remote_refs(REPO).unreadable
    assert reader.index_files(facts.TESTPYPI_INDEX, VERSION, "TestPyPI").unreadable


def test_the_ref_advertisement_is_parsed_with_peeled_tags():
    text = fixture_text("git/ls_remote_annotated_tag.txt", RELEASE="1" * 40, TAGOBJ="2" * 40)
    parsed = facts.parse_ref_advertisement(advertisement(text))
    assert parsed["heads_main"] == "1" * 40
    assert parsed["tags"] == {f"refs/tags/{TAG}": "2" * 40}
    assert parsed["peeled"] == {f"refs/tags/{TAG}": "1" * 40}
    lightweight = facts.parse_ref_advertisement(advertisement(
        fixture_text("git/ls_remote_lightweight_tag.txt", RELEASE="1" * 40)))
    assert lightweight["peeled"] == {}
    for bad in (b"", b"zzzz", b"0008abc", advertisement(text)[:50]):
        with pytest.raises(ValueError):
            facts.parse_ref_advertisement(bad)


def test_the_default_fetcher_reads_only_https_or_loopback():
    for url in ("http://example.invalid/x", "file:///etc/passwd", "ftp://example.invalid/x"):
        with pytest.raises(facts.FetchError):
            facts.default_fetcher(facts.Request(url))
    facts._check_url("https://api.github.com/x")
    facts._check_url("http://127.0.0.1:8000/x")


def test_the_index_listing_is_exact_and_a_404_is_absent():
    answers = {"urls": [
        {"filename": "a.whl", "packagetype": "bdist_wheel", "url": "u", "digests": {"sha256": "1"}},
        {"filename": "a.tar.gz", "packagetype": "sdist", "url": "u", "digests": {"sha256": "2"}}],
        "info": {"version": VERSION}}
    reader = facts.Reader(lambda r: facts.Response(200, {}, json.dumps(answers).encode()))
    fact = reader.index_files(facts.PYPI_INDEX, VERSION, "PyPI")
    assert fact.ok and [f["filename"] for f in fact.value["files"]] == ["a.tar.gz", "a.whl"]
    missing = facts.Reader(lambda r: facts.Response(404, {}, b"{}"))
    assert missing.index_files(facts.PYPI_INDEX, VERSION, "PyPI").absent
    # for GitHub a 404 on a protected endpoint is not "absent": it cannot be told apart
    assert missing.environment_protection("pypi").unreadable
    assert missing.run_approvals(5).unreadable


def test_the_inspector_reads_every_declared_source_and_only_those(tmp_path):
    world = World(tmp_path, 16)
    world.assess()
    hosts = {r.url.split("/")[2] for r in world.requests}
    assert hosts <= {"api.github.com", "github.com", "test.pypi.org", "pypi.org"}
    assert any(r.url.endswith("info/refs?service=git-upload-pack") for r in world.requests)


def test_the_source_modules_state_their_read_only_contract():
    source = (ROOT / "scripts" / "wfc_release_facts.py").read_text(encoding="utf-8")
    for forbidden in ("method=\"POST\"", "method=\"PUT\"", "method=\"PATCH\"",
                      "method=\"DELETE\"", ".write_text(", ".write_bytes(", "open(\"w"):
        assert forbidden not in source
    state_source = (ROOT / "scripts" / "wfc_release_state.py").read_text(encoding="utf-8")
    for forbidden in (".write_text(", ".write_bytes(", "os.remove", "shutil.", "subprocess"):
        assert forbidden not in state_source


# ------------------------------------------- REQUIRED_GATES derived from the manifest
# Slice 2 of docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc: the tuple is the manifest's
# `release_state` projection, read through scripts/wfc_gates.py, and an unreadable
# manifest must stop the inspector instead of yielding an empty list that would
# accept any ledger.

GATE_NAMES = ("lint", "format-check", "test", "docs-render", "doc-catalog-check", "build",
              "dist-audit")
SCRIPT_FILES = ("wfc_release_state.py", "wfc_release_facts.py", "wfc_gates.py", "gates.yaml")


def _scripts_copy(tmp_path: Path) -> Path:
    """A throwaway ``scripts`` directory: the inspector, its two siblings and the manifest."""
    directory = tmp_path / "copy" / "scripts"
    directory.mkdir(parents=True)
    for name in SCRIPT_FILES:
        shutil.copy(ROOT / "scripts" / name, directory / name)
    return directory


def _load_copy(directory: Path, monkeypatch):
    name = "wfc_release_state_copy"
    spec = importlib.util.spec_from_file_location(name, directory / "wfc_release_state.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)  # a dataclass needs its module; undone after
    spec.loader.exec_module(module)
    return module


def _edit_manifest(directory: Path, change) -> None:
    data = yaml.safe_load((directory / "gates.yaml").read_text(encoding="utf-8"))
    change(data)
    (directory / "gates.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _leave_release_state(name: str):
    def change(data):
        next(g for g in data["gates"] if g["name"] == name)["contexts"].pop("release_state")
    return change


def _no_release_state_gate(data) -> None:
    for gate in data["gates"]:
        gate["contexts"].pop("release_state", None)


def _write(directory: Path, name: str, text: str) -> None:
    (directory / name).write_text(text, encoding="utf-8")


def test_required_gates_are_the_release_state_projection_of_the_manifest():
    projector = _load("wfc_gates_for_state_test", ROOT / "scripts" / "wfc_gates.py")
    manifest = projector.load_manifest(ROOT / "scripts" / "gates.yaml")
    projected = tuple(projector.names(manifest, "release_state"))
    assert state.REQUIRED_GATES == projected == projector.required_gates()
    # the value the tuple had before it was derived, so no recorded ledger changes meaning
    assert state.REQUIRED_GATES == GATE_NAMES
    assert isinstance(state.REQUIRED_GATES, tuple)


# ------------------------------------------------------- the ES-7 decision

@pytest.mark.parametrize("entry", [
    None, {"decision": "continue"}, {"decision": "continue", "expiry": "soon"},
    {"decision": "keep"}, "revoked",
], ids=["missing", "continue-without-expiry", "continue-bad-expiry", "unknown", "not-an-object"])
def test_a_missing_or_unreadable_credential_decision_is_reported_never_guessed(tmp_path, entry):
    world = World(tmp_path, 16)
    closure = world.ledger["closure"]
    closure.pop("credential")
    if entry is not None:
        closure["credential"] = entry
    world.write_ledger()
    assessment = world.assess()
    assert assessment.state[0] == "S16" and assessment.halts == []
    assert (assessment.next_action["action"], assessment.next_action["owner"]) == (
        "decide_credential", "Maintainer")
    assert any(note.startswith("S16: open item (maintainer)") for note in assessment.notes)
    assert not any("revoked" in line or "kept in use" in line
                   for line in assessment.checks[state.STATE_INDEX["S16"]].evidence)


@pytest.mark.parametrize("entry, text", [
    ({"decision": "revoked"}, "recorded as revoked"),
    ({"decision": "continue", "expiry": "2027-01-31"}, "kept in use until 2027-01-31"),
])
def test_a_recorded_credential_decision_closes_the_release(tmp_path, entry, text):
    world = World(tmp_path, 16)
    world.ledger["closure"]["credential"] = entry
    world.write_ledger()
    assessment = world.assess()
    assert assessment.next_action["action"] == "none"
    assert any(text in line for line in assessment.checks[state.STATE_INDEX["S16"]].evidence)
    assert not any("open item" in note for note in assessment.notes)


def test_the_decision_is_not_asked_before_the_completion_report(tmp_path):
    world = World(tmp_path, 15)
    world.ledger.setdefault("closure", {}).pop("credential", None)
    world.write_ledger()
    assessment = world.assess()
    assert assessment.next_action["action"] == state.NEXT_ACTIONS[15][0]
    assert not any("open item" in note for note in assessment.notes)


def test_a_registered_token_file_that_still_exists_keeps_s16_from_holding(tmp_path):
    world = World(tmp_path, 16)
    left = tmp_path / "handover" / "es7-token"
    left.parent.mkdir()
    left.write_text("github_pat_FAKE0state0token\n", encoding="utf-8")
    world.manifest["credentials"] = [{"token_file": str(left), "device": 1, "inode": 1,
                                      "expiry": None}]
    world.write_manifest()
    check = world.assess().checks[state.STATE_INDEX["S16"]]
    assert check.holds is False
    assert any("token file is still present: es7-token" in m for m in check.missing)
    assert not any(str(left.parent) in m for m in check.missing)
    left.unlink()
    assert world.assess().checks[state.STATE_INDEX["S16"]].holds is True


def test_the_inspector_stays_standard_library_only_and_holds_no_gate_list_of_its_own():
    tree = ast.parse((ROOT / "scripts" / "wfc_release_state.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and not node.level:
            imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names), imported - set(sys.stdlib_module_names)
    literal = [n for n in tree.body if isinstance(n, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "REQUIRED_GATES" for t in n.targets)
               and any(isinstance(c, ast.Constant) and isinstance(c.value, str)
                       for c in ast.walk(n.value))]
    assert literal == []


def test_a_copy_of_the_scripts_derives_the_same_tuple(tmp_path, monkeypatch):
    """The control of the fail-closed cases below: the unperturbed copy loads."""
    copy = _load_copy(_scripts_copy(tmp_path), monkeypatch)
    assert copy.REQUIRED_GATES == GATE_NAMES


FAIL_CLOSED_CASES = [
    pytest.param(lambda d: (d / "gates.yaml").unlink(), "cannot read", id="manifest-missing"),
    pytest.param(lambda d: _write(d, "gates.yaml", "gates: [unclosed\n"),
                 "not valid YAML", id="manifest-not-yaml"),
    pytest.param(lambda d: _write(d, "gates.yaml", ""), "not a mapping",
                 id="manifest-empty-file"),
    pytest.param(lambda d: _write(d, "gates.yaml", "schema_version: 1\ngates: []\n"),
                 "non-empty list", id="manifest-without-gates"),
    pytest.param(lambda d: _edit_manifest(d, lambda data: data.update(schema_version=2)),
                 "schema_version must be", id="manifest-invalid"),
    pytest.param(lambda d: _edit_manifest(d, _no_release_state_gate),
                 "names no gate", id="manifest-without-release-state-gates"),
    pytest.param(lambda d: (d / "wfc_gates.py").unlink(), "FileNotFoundError",
                 id="projector-missing"),
    pytest.param(lambda d: _write(d, "wfc_gates.py", "def required_gates(:\n"),
                 "SyntaxError", id="projector-broken"),
    pytest.param(lambda d: _write(d, "wfc_gates.py", "def required_gates():\n    return ()\n"),
                 "not a non-empty tuple", id="projector-answers-nothing"),
]


@pytest.mark.parametrize("break_it,reason", FAIL_CLOSED_CASES)
def test_an_unreadable_or_invalid_manifest_fails_closed_with_a_named_reason(
        tmp_path, monkeypatch, break_it, reason):
    directory = _scripts_copy(tmp_path)
    break_it(directory)
    pattern = "(?s)REQUIRED_GATES cannot be derived.*" + reason
    with pytest.raises(RuntimeError, match=pattern) as caught:
        _load_copy(directory, monkeypatch)
    assert type(caught.value).__name__ == "GateListError"


def test_a_missing_yaml_library_fails_closed_instead_of_projecting_nothing(tmp_path, monkeypatch):
    directory = _scripts_copy(tmp_path)
    monkeypatch.setitem(sys.modules, "yaml", None)  # `import yaml` now raises ImportError
    with pytest.raises(RuntimeError, match="(?s)REQUIRED_GATES cannot be derived.*PyYAML"):
        _load_copy(directory, monkeypatch)


def test_on_the_command_line_an_unreadable_manifest_names_the_reason_and_inspects_nothing(
        tmp_path):
    directory = _scripts_copy(tmp_path)
    script = str(directory / "wfc_release_state.py")
    intact = subprocess.run([sys.executable, script, "--help"], capture_output=True, text=True)
    assert intact.returncode == 0 and "inspect" in intact.stdout
    (directory / "gates.yaml").unlink()
    broken = subprocess.run([sys.executable, script, "inspect", "--version", VERSION],
                            capture_output=True, text=True)
    assert broken.returncode == 1
    assert broken.stdout == ""
    assert "REQUIRED_GATES cannot be derived" in broken.stderr and "cannot read" in broken.stderr
    assert "Traceback" not in broken.stderr


def _record_gates(world: World, **exit_codes: int) -> None:
    """The preflight ledger of ``world`` without ``build`` and ``dist-audit``, plus ``exit_codes``."""
    gates = world.ledger["preflight"]["gates"]
    for name in ("build", "dist-audit"):
        gates.pop(name, None)
    gates.update({name.replace("_", "-"): code for name, code in exit_codes.items()})
    world.write_ledger()


def _preflight_check(module, world: World):
    config = module.Config(**dataclasses.asdict(world.config()))
    return module.assess(config, world.reader(), world.runner()).checks[2]


def test_removing_a_gate_from_the_manifest_changes_the_missing_diagnostic(tmp_path, monkeypatch):
    world = world_in(tmp_path, "world", 2)
    _record_gates(world)  # `build` and `dist-audit` are not recorded
    assert "gates not recorded: build, dist-audit" in _preflight_check(state, world).missing

    directory = _scripts_copy(tmp_path)
    _edit_manifest(directory, _leave_release_state("build"))
    shorter = _load_copy(directory, monkeypatch)
    assert shorter.REQUIRED_GATES == tuple(n for n in GATE_NAMES if n != "build")
    check = _preflight_check(shorter, world)
    assert "gates not recorded: dist-audit" in check.missing
    assert not any("build" in item for item in check.missing)


def test_a_gate_that_left_the_manifest_is_no_longer_judged_in_the_ledger(tmp_path, monkeypatch):
    world = world_in(tmp_path, "world", 2)
    _record_gates(world, build=1, dist_audit=0)  # a red `build`
    red = _preflight_check(state, world)
    assert red.holds is False and [f.halt for f in red.findings] == ["H-02"]

    directory = _scripts_copy(tmp_path)
    _edit_manifest(directory, _leave_release_state("build"))
    shorter = _load_copy(directory, monkeypatch)
    check = _preflight_check(shorter, world)
    assert check.holds is True and check.findings == [] and check.missing == []
    assert "build" not in check.evidence[0]
