"""RPS-WI-07: release-closure automation (scripts/wfc_release_closure.py and
scripts/wfc_release_record_task.md): `verify-published`, `record-task`, `cleanup`
(and `register`, which lists a path in the manifest before it is created).

Everything is offline. The remote is a fake fetcher that answers from synthetic
index, GitHub Release and Actions shapes (the fields the WI-04 readers read);
`pip`, `venv`, `wfc` and the dist audit are a fake runner (only `git` runs for
real, against a synthetic repository in a temporary directory); the clock and the
sleep of the retry window are fakes. No test touches the network, an index, a
provider or the real repository.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


facts = _load("wfc_release_facts", SCRIPTS / "wfc_release_facts.py")
closure = _load("wfc_release_closure_under_test", SCRIPTS / "wfc_release_closure.py")

VERSION = "0.1.0b9"
TAG = f"v{VERSION}"
REPO = "owner/project"
API = f"https://api.github.com/repos/{REPO}"
PYPI_JSON = f"https://pypi.org/pypi/workflow-coordinator/{VERSION}/json"
TESTPYPI_JSON = f"https://test.pypi.org/pypi/workflow-coordinator/{VERSION}/json"
WHEEL_NAME = f"workflow_coordinator-{VERSION}-py3-none-any.whl"
SDIST_NAME = f"workflow_coordinator-{VERSION}.tar.gz"
WHEEL_BYTES = b"the wheel bytes of the release"
SDIST_BYTES = b"the sdist bytes of the release"
WHEEL_SHA = hashlib.sha256(WHEEL_BYTES).hexdigest()
SDIST_SHA = hashlib.sha256(SDIST_BYTES).hexdigest()
TREE = "ab" * 32
OTHER = "cd" * 32
APPROVER = "the-approving-account-login"
CREATOR = "the-status-creator-login"
TOKEN = "ghp-read-token-value"
RUN_ID = 424242
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid",
}
WINDOW, INTERVAL = 30.0, 10.0


# ---------------------------------------------------------------------- fakes

class Clock:
    """The window's time: sleeping advances it, nothing really waits."""

    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class Web:
    """The one fetcher: a route answers from a list; the last answer repeats."""

    def __init__(self):
        self.routes: dict = {}
        self.requests: list = []

    def set(self, url: str, body, status: int = 200) -> None:
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.routes[url] = [facts.Response(status, {}, raw)]

    def sequence(self, url: str, answers: list) -> None:
        self.routes[url] = list(answers)

    def __call__(self, request):
        self.requests.append(request)
        answers = self.routes.get(request.url)
        if answers is None:
            return facts.Response(404, {}, b"{}")
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def count(self, url: str) -> int:
        return sum(1 for r in self.requests if r.url == url)


def not_found() -> facts.Response:
    return facts.Response(404, {}, b"{}")


class Runner:
    """`pip`, `venv`, `wfc` and the audit are fakes; `git` is real."""

    def __init__(self):
        self.calls: list = []
        self.pip_failures = 0
        self.audit_returncode = 0
        self.identity = {"version": VERSION, "source_commit": None,
                         "implementation_tree_sha256": TREE}
        self.skill_state = "current"
        self.skill_version = VERSION

    def __call__(self, argv, *, cwd=None, env=None, timeout=60):
        argv = [str(a) for a in argv]
        self.calls.append((argv, env))
        if argv[0] == "git":
            return facts.default_run(argv, cwd=cwd, env=env, timeout=timeout)
        if argv[1:3] == ["-m", "venv"]:
            python = Path(argv[3]) / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.write_text("", encoding="utf-8")
            return facts.Result(0, "", "")
        if argv[1:3] == ["-m", "pip"]:
            if self.pip_failures > 0:
                self.pip_failures -= 1
                return facts.Result(1, "", "ERROR: no matching distribution found")
            return facts.Result(0, "installed", "")
        if argv[1].endswith("wfc_dist_audit.py"):
            return facts.Result(self.audit_returncode, "FAIL: x" if self.audit_returncode else "ok", "")
        if argv[0].endswith("/wfc") and argv[1:] == ["--version", "--json"]:
            return facts.Result(0, json.dumps(self.identity), "")
        if argv[0].endswith("/wfc") and argv[1:3] == ["skill", "install"]:
            return facts.Result(0, "INSTALLED", "")
        if argv[0].endswith("/wfc") and argv[1:3] == ["skill", "status"]:
            payload = {"host": argv[3], "packaged_version": VERSION, "installations": [
                {"scope": "custom", "path": "x", "state": self.skill_state,
                 "installed_version": self.skill_version}]}
            return facts.Result(0, json.dumps(payload), "")
        raise AssertionError(f"an unexpected command: {argv}")

    def pip_calls(self) -> int:
        return sum(1 for argv, _ in self.calls if argv[1:3] == ["-m", "pip"])


def _pkt(text: str) -> bytes:
    raw = text.encode()
    return f"{len(raw) + 4:04x}".encode() + raw


def _index(label: str, files: dict) -> dict:
    return {"info": {"name": "workflow-coordinator", "version": VERSION}, "urls": [
        {"filename": name, "packagetype": "bdist_wheel" if name.endswith(".whl") else "sdist",
         "url": f"https://files.example.invalid/{label}/{name}", "size": len(body) if body else 1,
         "upload_time_iso_8601": "2026-12-18T10:00:00.000000Z", "yanked": False,
         "requires_python": ">=3.10", "digests": {"sha256": sha}}
        for name, (sha, body) in files.items()]}


def _release(draft: bool = False, assets: dict | None = None) -> dict:
    assets = assets if assets is not None else {
        WHEEL_NAME: WHEEL_SHA, SDIST_NAME: SDIST_SHA, "SHA256SUMS.txt": None}
    return {"tag_name": TAG, "draft": draft, "prerelease": True,
            "published_at": "2026-12-18T10:05:00Z", "target_commitish": "main",
            "assets": [{"name": name, "digest": f"sha256:{sha}" if sha else None, "size": 7,
                        "browser_download_url":
                            f"https://github.com/{REPO}/releases/download/{TAG}/{name}"}
                       for name, sha in assets.items()]}


class World:
    """A published, correct release: every reader answers consistently."""

    def __init__(self, tmp_path: Path):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.tmp = tmp_path
        self.repo = tmp_path / "repo"
        self.root = tmp_path / "root"
        self.evidence = tmp_path / "q1-evidence"
        self.release_evidence = tmp_path / "release-evidence"
        self.clock = Clock()
        self.web = Web()
        self.runner = Runner()
        self._git_repository()
        self._root()
        self._record()
        self._web()

    # -- the local side ------------------------------------------------------

    def git(self, *args):
        done = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True,
                              text=True, env={**os.environ, **GIT_ENV}, check=True)
        return done.stdout.strip()

    def _git_repository(self):
        self.repo.mkdir()
        history = self.repo / "docs" / "cold_storage" / "project_history"
        for directory, name in (("0.1.0b3", "21a-the-release-of-0-1-0b3.adoc"),
                                ("0.1.0b4", "28-consolidation.adoc"),
                                ("0.1.0b4", "29-the-release-of-0-1-0b4.adoc")):
            (history / directory).mkdir(parents=True, exist_ok=True)
            (history / directory / name).write_text("= x\n", encoding="utf-8")
        (history / "README.adoc").write_text("= History\n", encoding="utf-8")
        (self.repo / "pyproject.toml").write_text('version = "0.1.0b8"\n', encoding="utf-8")
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "docs: history")
        (self.repo / "pyproject.toml").write_text(f'version = "{VERSION}"\nmore = 1\n',
                                                  encoding="utf-8")
        self.git("commit", "-q", "-am", f"chore(release): prepare {VERSION}")
        self.git("tag", "-a", TAG, "-m", f"WFC {VERSION} (Beta 9)")
        self.commit = self.git("rev-parse", "HEAD")
        self.tag_object = self.git("rev-parse", TAG)

    def _root(self):
        self.root.mkdir()
        for name in ("files", "consumers", "venv", "logs"):
            (self.root / name).mkdir()
            (self.root / name / "content.txt").write_text(name, encoding="utf-8")
        self.evidence.mkdir()
        (self.evidence / "ledger.txt").write_text("evidence", encoding="utf-8")
        self.manifest = {
            "schema_version": 1, "version": VERSION, "tag": TAG, "status": "q1_launched",
            "evidence_repository": str(self.evidence),
            "resources": [
                {"kind": "files", "path": "files", "persistent": False},
                {"kind": "venv", "path": "venv", "persistent": False},
                {"kind": "consumers", "path": "consumers", "persistent": False},
                {"kind": "logs", "path": "logs", "persistent": False},
                {"kind": "evidence_repository", "path": str(self.evidence), "persistent": True},
            ]}
        self.write_manifest()

    def write_manifest(self):
        (self.root / "q1-manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def _record(self):
        self.record_data = {
            "schema_version": 1, "kind": closure.RECORD_KIND, "version": VERSION, "tag": TAG,
            "tagged_commit": self.commit, "tag_run_id": str(RUN_ID),
            "artifacts": {"wheel": {"filename": WHEEL_NAME, "sha256": WHEEL_SHA, "url": "u"},
                          "sdist": {"filename": SDIST_NAME, "sha256": SDIST_SHA, "url": "u"}},
            "identity": {"implementation_tree_sha256": TREE, "source_commit": None,
                         "version": VERSION},
            "runs": {key: {"adapter": adapter, "archive": "archive/x", "archive_commit": "e" * 40,
                           "checks": [{"id": "C1", "ok": True}, {"id": "C2", "ok": True}],
                           "commission_digest": "f" * 64, "envelope_digest": "9" * 64,
                           "commission_id": f"wfc-q1{key.lower()}", "exit_code": 0,
                           "reason": "", "run_id": f"RUN-{key.lower() * 8}",
                           "reviewer": {"model": "reviewer-model", "reasoning": "high"},
                           "worker": {"model": "worker-model", "reasoning": "medium"},
                           "verdict": "passed", "work_item_id": f"WI-Q1{key}"}
                     for key, adapter in (("A", "claude_cli"), ("B", "codex_cli"))},
            "verdict": "passed", "limitation": "Q1 is a technical consumer smoke only.",
        }
        self.record_path = self.tmp / "qualification-record.json"
        self.write_record()

    def write_record(self):
        self.record_path.write_text(json.dumps(self.record_data, sort_keys=True, indent=2) + "\n",
                                    encoding="utf-8")

    # -- the remote side -----------------------------------------------------

    def _web(self):
        web = self.web
        good = {WHEEL_NAME: (WHEEL_SHA, WHEEL_BYTES), SDIST_NAME: (SDIST_SHA, SDIST_BYTES)}
        for label, url in (("pypi", PYPI_JSON), ("testpypi", TESTPYPI_JSON)):
            web.set(url, _index(label, good))
            for name, (_, body) in good.items():
                web.set(f"https://files.example.invalid/{label}/{name}", body)
        web.set(f"{API}/releases/tags/{TAG}", _release())
        base = f"https://github.com/{REPO}/releases/download/{TAG}"
        web.set(f"{base}/{WHEEL_NAME}", WHEEL_BYTES)
        web.set(f"{base}/{SDIST_NAME}", SDIST_BYTES)
        web.set(f"{base}/SHA256SUMS.txt",
                f"{WHEEL_SHA}  {WHEEL_NAME}\n{SDIST_SHA}  {SDIST_NAME}\n".encode())
        web.set(f"https://github.com/{REPO}.git/info/refs?service=git-upload-pack",
                _pkt("# service=git-upload-pack\n") + b"0000"
                + _pkt(f"{self.commit} refs/heads/main\0caps\n")
                + _pkt(f"{self.tag_object} refs/tags/{TAG}\n")
                + _pkt(f"{self.commit} refs/tags/{TAG}^{{}}\n") + b"0000")
        run = {"id": RUN_ID, "name": "release", "event": "push", "head_branch": TAG,
               "head_sha": self.commit, "status": "completed", "conclusion": "success"}
        push = {"id": 111, "name": "release", "event": "push", "head_branch": "main",
                "head_sha": self.commit, "status": "completed", "conclusion": "success"}
        web.set(f"{API}/actions/runs?head_sha={self.commit}&per_page=100",
                {"workflow_runs": [push, run]})
        web.set(f"{API}/actions/runs/{RUN_ID}/jobs?per_page=100", {"jobs": [
            {"id": 1, "name": "check", "status": "completed", "conclusion": "success"},
            {"id": 2, "name": "publish-pypi", "status": "completed", "conclusion": "success"}]})
        web.set(f"{API}/actions/runs/{RUN_ID}/approvals", [
            {"state": "approved", "comment": "", "user": {"login": APPROVER},
             "environments": [{"name": "pypi"}]}])
        web.set(f"{API}/commits/{self.commit}/statuses?per_page=100", [
            {"id": 7, "context": facts.STATUS_CONTEXT, "state": "success",
             "description": f"w={WHEEL_SHA} s={SDIST_SHA}", "creator": {"login": CREATOR},
             "created_at": "2026-12-18T09:00:00Z"}])

    # -- running -------------------------------------------------------------

    def main(self, *argv, environ=None):
        out = io.StringIO()
        code = closure.main([str(a) for a in argv], fetcher=self.web, run=self.runner,
                            environ=environ or {}, out=out, sleep=self.clock.sleep,
                            clock=self.clock.clock)
        return code, out.getvalue()

    def verify(self, *extra, environ=None, window=WINDOW, interval=INTERVAL):
        return self.main("verify-published", "--version", VERSION, "--root", self.root,
                         "--record", self.record_path, "--github-repo", REPO,
                         "--window", window, "--interval", interval, "--json", *extra,
                         environ=environ)

    def record_task(self, *extra, environ=None):
        return self.main("record-task", "--version", VERSION, "--root", self.root,
                         "--record", self.record_path, "--github-repo", REPO,
                         "--repository", self.repo, *extra, environ=environ)

    def verified(self):
        code, out = self.verify()
        assert code == 0, out
        return json.loads(out)

    def manifest_data(self) -> dict:
        return json.loads((self.root / "q1-manifest.json").read_text(encoding="utf-8"))


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def _check(report: dict, name: str) -> dict:
    return next(c for c in report["checks"] if c["name"] == name)


# ----------------------------------------------------------- verify-published

def test_equal_digests_everywhere_pass_all_ten_checks(world):
    report = world.verified()
    assert report["status"] == "passed" and report["halt"] is None
    assert [c["id"] for c in report["checks"]] == [f"V{n:02d}" for n in range(1, 11)]
    assert {c["status"] for c in report["checks"]} == {"passed"}
    assert report["attempts"] == 1 and world.clock.slept == []
    assert report["record_sha256"] == hashlib.sha256(world.record_path.read_bytes()).hexdigest()
    # the files of every source were downloaded and kept under the closure directory
    for source in ("pypi", "testpypi", "release"):
        assert (world.root / "closure" / "downloads" / source / WHEEL_NAME).read_bytes() \
            == WHEEL_BYTES
    assert json.loads((world.root / "closure" / "verification.json").read_text()) == report


def test_the_closure_directory_is_listed_in_the_manifest_before_it_is_created(world):
    before = world.manifest_data()
    assert not (world.root / "closure").exists()
    world.verified()
    after = world.manifest_data()
    assert {k: v for k, v in after.items() if k != "resources"} == \
        {k: v for k, v in before.items() if k != "resources"}
    assert after["resources"][:-1] == before["resources"]
    assert after["resources"][-1] == {"kind": "closure", "path": "closure", "persistent": False}
    world.verified()  # a second verification lists nothing twice
    assert world.manifest_data()["resources"] == after["resources"]


def test_install_and_skill_commands_are_the_documented_ones_in_a_closed_environment(world):
    world.verify(environ={"WFC_RELEASE_GITHUB_READ_TOKEN": TOKEN, "SECRET_OTHER": "x"})
    commands = {tuple(a[1:4]) if a[1:3] == ["-m", "pip"] else tuple(a[1:3]): a
                for a, _ in world.runner.calls if a[0] != "git"}
    install = commands[("-m", "pip", "install")]
    assert install[4:] == ["--pre", "--no-input", "--index-url", closure.DEFAULT_PIP_INDEX,
                           f"workflow-coordinator=={VERSION}"]
    for host in ("claude", "codex"):
        assert any(a[1:4] == ["skill", "install", host] and "--skills-dir" in a
                   for a, _ in world.runner.calls)
    for argv, env in world.runner.calls:
        assert TOKEN not in json.dumps(argv) and "SECRET_OTHER" not in (env or {})
        assert TOKEN not in (env or {}).values()
        assert env["HOME"] == str(world.root.resolve() / "closure" / "home")


def test_the_read_token_goes_only_to_the_github_api_and_is_never_printed(world, capsys):
    code, out = world.verify(environ={"WFC_RELEASE_GITHUB_READ_TOKEN": TOKEN})
    assert code == 0
    for request in world.web.requests:
        has_token = any(TOKEN in value for _, value in request.headers)
        assert has_token == request.url.startswith("https://api.github.com/"), request.url
    assert TOKEN not in out and TOKEN not in capsys.readouterr().err


def _delayed(world, what: str, count: int) -> None:
    """The evidence of ``what`` is missing for the first ``count`` reads, then correct."""
    late = [not_found()] * count
    if what == "pypi_listing":
        good = world.web.routes[PYPI_JSON][0]
        world.web.sequence(PYPI_JSON, [*late, good])
    elif what == "release_assets":
        good = world.web.routes[f"{API}/releases/tags/{TAG}"][0]
        world.web.sequence(f"{API}/releases/tags/{TAG}", [*late, good])
    elif what == "release_checksums":
        url = f"https://github.com/{REPO}/releases/download/{TAG}/SHA256SUMS.txt"
        good = world.web.routes[url][0]
        world.web.sequence(url, [*[facts.FetchError("not yet")] * count, good])
    elif what == "download_pypi":
        url = f"https://files.example.invalid/pypi/{WHEEL_NAME}"
        good = world.web.routes[url][0]
        world.web.sequence(url, [*late, good])
    else:
        world.runner.pip_failures = count


@pytest.mark.parametrize("what", ["pypi_listing", "release_assets", "release_checksums",
                                  "download_pypi", "install_identity"])
def test_propagation_delay_within_the_window_passes_and_beyond_it_halts(tmp_path, what):
    within = World(tmp_path / "within")
    _delayed(within, what, 3)                # reads at 0, 10, 20 s fail; the read at 30 s passes
    code, out = within.verify()
    report = json.loads(out)
    assert code == 0 and report["status"] == "passed", report
    assert report["attempts"] == 4 and within.clock.slept == [10.0, 10.0, 10.0]

    beyond = World(tmp_path / "beyond")
    _delayed(beyond, what, 4)                # the read at 30 s, the last of the window, fails too
    code, out = beyond.verify()
    report = json.loads(out)
    assert code == closure.HALT_EXIT_STATUS and report["status"] == "exhausted"
    assert report["halt"] == "H-17" and beyond.clock.now == WINDOW and report["attempts"] == 4
    assert any(c["status"] == "exhausted" for c in report["checks"])


def test_an_exhausted_verification_names_what_is_missing(world):
    world.web.set(PYPI_JSON, {}, status=404)
    code, out = world.main("verify-published", "--version", VERSION, "--root", world.root,
                           "--record", world.record_path, "--github-repo", REPO,
                           "--window", 20, "--interval", 10)
    assert code == closure.HALT_EXIT_STATUS
    assert "HALT H-17" in out and "PyPI does not list" in out and "V01 pypi_listing" in out
    assert "status exhausted" in out
    # checks that depend on the missing evidence are blocked, independent ones passed
    report = json.loads((world.root / "closure" / "verification.json").read_text())
    assert _check(report, "download_pypi")["status"] == "blocked"
    assert _check(report, "testpypi_listing")["status"] == "passed"


def _mismatch_cases():
    def pypi_digest(w):
        w.web.set(PYPI_JSON, _index("pypi", {WHEEL_NAME: (OTHER, WHEEL_BYTES),
                                             SDIST_NAME: (SDIST_SHA, SDIST_BYTES)}))

    def pypi_extra(w):
        w.web.set(PYPI_JSON, _index("pypi", {WHEEL_NAME: (WHEEL_SHA, WHEEL_BYTES),
                                             SDIST_NAME: (SDIST_SHA, SDIST_BYTES),
                                             "extra-0.1.0b9.tar.gz": (OTHER, b"x")}))

    def testpypi_digest(w):
        w.web.set(TESTPYPI_JSON, _index("testpypi", {WHEEL_NAME: (WHEEL_SHA, WHEEL_BYTES),
                                                     SDIST_NAME: (OTHER, SDIST_BYTES)}))

    def release_draft(w):
        w.web.set(f"{API}/releases/tags/{TAG}", _release(draft=True))

    def release_asset_digest(w):
        w.web.set(f"{API}/releases/tags/{TAG}", _release(assets={
            WHEEL_NAME: OTHER, SDIST_NAME: SDIST_SHA, "SHA256SUMS.txt": None}))

    def release_extra_asset(w):
        w.web.set(f"{API}/releases/tags/{TAG}", _release(assets={
            WHEEL_NAME: WHEEL_SHA, SDIST_NAME: SDIST_SHA, "SHA256SUMS.txt": None,
            "notes.txt": None}))

    def checksums(w):
        w.web.set(f"https://github.com/{REPO}/releases/download/{TAG}/SHA256SUMS.txt",
                  f"{OTHER}  {WHEEL_NAME}\n{SDIST_SHA}  {SDIST_NAME}\n".encode())

    def download_bytes(w):
        w.web.set(f"https://files.example.invalid/pypi/{WHEEL_NAME}", b"other bytes")

    def release_bytes(w):
        w.web.set(f"https://github.com/{REPO}/releases/download/{TAG}/{SDIST_NAME}", b"other")

    def audit(w):
        w.runner.audit_returncode = 1

    def tree(w):
        w.runner.identity["implementation_tree_sha256"] = OTHER

    def source_commit(w):
        w.runner.identity["source_commit"] = "a" * 40

    def version(w):
        w.runner.identity["version"] = "0.1.0b8"

    def skill(w):
        w.runner.skill_state = "stale"

    return [
        ("PyPI", "V01", pypi_digest, "has SHA-256"),
        ("PyPI", "V01", pypi_extra, "unexpected file"),
        ("TestPyPI", "V02", testpypi_digest, "has SHA-256"),
        ("draft", "V03", release_draft, "draft"),
        ("Release", "V03", release_asset_digest, "the API lists SHA-256"),
        ("Release", "V03", release_extra_asset, "unexpected asset"),
        ("SHA256SUMS", "V04", checksums, "SHA256SUMS.txt lists"),
        ("PyPI download", "V05", download_bytes, "has SHA-256"),
        ("Release download", "V07", release_bytes, "has SHA-256"),
        ("audit", "V08", audit, "wfc_dist_audit.py failed"),
        ("identity", "V09", tree, "implementation_tree_sha256"),
        ("identity", "V09", source_commit, "source_commit"),
        ("identity", "V09", version, "reports version"),
        ("skill", "V10", skill, "not current"),
    ]


@pytest.mark.parametrize("label,check_id,mutate,named", _mismatch_cases(),
                         ids=lambda v: v if isinstance(v, str) else None)
def test_any_difference_halts_at_once_with_the_named_mismatch(world, label, check_id, mutate,
                                                             named):
    mutate(world)
    code, out = world.verify()
    report = json.loads(out)
    assert code == closure.HALT_EXIT_STATUS
    assert report["status"] == "failed" and report["halt"] == "H-17"
    failed = [c for c in report["checks"] if c["status"] == "failed"]
    assert [c["id"] for c in failed][0] == check_id
    assert named in failed[0]["detail"] and label in failed[0]["detail"] + failed[0]["name"] \
        or named in failed[0]["detail"]
    assert world.clock.slept == [], "a mismatch is never waited out"
    assert report["attempts"] == 1


def test_a_passed_check_is_not_repeated_while_another_is_retried(world):
    world.runner.pip_failures = 2
    report = world.verified()
    assert world.runner.pip_calls() == 3
    assert world.web.count(PYPI_JSON) == 1 and world.web.count(TESTPYPI_JSON) == 1
    assert _check(report, "install_identity")["attempts"] == 3
    assert _check(report, "pypi_listing")["attempts"] == 1


@pytest.mark.parametrize("change,code", [
    (lambda w: w.record_data.update(verdict="failed"), "record_not_passed"),
    (lambda w: w.record_data.update(version="0.1.0b8"), "record_version_mismatch"),
    (lambda w: w.record_data.update(kind="other"), "record_invalid"),
    (lambda w: w.record_data["artifacts"]["wheel"].update(sha256="short"), "record_invalid"),
])
def test_a_record_that_did_not_pass_is_refused_before_anything_is_created(world, capsys,
                                                                          change, code):
    change(world)
    world.write_record()
    before = world.manifest_data()
    exit_code, _ = world.verify()
    assert exit_code == 1 and f"refused ({code})" in capsys.readouterr().err
    assert world.manifest_data() == before and not (world.root / "closure").exists()
    assert world.web.requests == []


def test_the_window_is_bounded_and_validated(world, capsys):
    assert world.verify(window=closure.MAX_WINDOW_SECONDS + 1)[0] == 2
    assert world.verify(interval=0)[0] == 2
    assert world.main("verify-published", "--version", "not-a-version", "--root", world.root,
                      "--record", world.record_path)[0] == 2
    assert world.web.requests == []


def test_a_root_without_a_manifest_is_refused(world, tmp_path, capsys):
    (tmp_path / "empty").mkdir()
    code, _ = world.main("verify-published", "--version", VERSION, "--root", tmp_path / "empty",
                         "--record", world.record_path)
    assert code == 1 and "manifest_unreadable" in capsys.readouterr().err


def test_the_only_http_method_used_is_a_get_through_the_one_fetcher(world):
    world.verified()
    assert world.web.requests and all(
        r.url.startswith("https://") and isinstance(r, facts.Request) for r in world.web.requests)


# ---------------------------------------------------------------- record-task

def _task(world, *extra) -> str:
    world.verified()
    code, out = world.record_task(*extra)
    assert code == 0, out
    return out


def test_the_task_carries_every_fact_with_its_class(world):
    text = _task(world)
    for heading in ("Class 1, direct Git and local facts", "Class 2, hosted-run and index",
                    "Class 1/2, Operator-side facts", "Class 3, maintainer statements",
                    "Class 4, inferences", "Class 5, facts that cannot be reconstructed"):
        assert heading in text
    # class 1: the tag, the commit, local main
    assert f"annotated tag (tag object `{world.tag_object}`)" in text
    assert f"commit `{world.commit}`" in text and "chore(release): prepare 0.1.0b9" in text
    assert "changes 1 files with 2 insertions and 1 deletions" in text
    assert f"Local `main` is at `{world.commit}`" in text
    # class 2: remote refs, runs, jobs, approvals, status, both indexes, the Release
    assert f"The remote tag `{TAG}` is object `{world.tag_object}`" in text
    assert f"Tag run `{RUN_ID}`" in text and "`publish-pypi` success" in text
    assert "lists 1 review(s) for the environment `pypi`, states `approved`" in text
    assert f"`w={WHEEL_SHA} s={SDIST_SHA}`" in text
    assert text.count(f"lists `{WHEEL_NAME}`") == 2 and "uploaded 2026-12-18T10:00:00" in text
    assert f"The GitHub Release `{TAG}`: published 2026-12-18T10:05:00Z, draft False" in text
    # class 1/2: both Q1 Runs separately and every verification check
    assert "Q1-A (adapter `claude_cli`" in text and "Q1-B (adapter `codex_cli`" in text
    assert "worker `worker-model medium`" in text and "reviewer `reviewer-model high`" in text
    for check in _check_names():
        assert f"`{check}` passed" in text
    # class 3 and 5: no ledger, so no maintainer statement; the fixed gap
    assert "No release ledger was supplied" in text
    assert "Who pushed the commit and the tag is not recorded" in text
    # the full digests of the four sources
    assert text.count(f"`{WHEEL_SHA}`") >= 4 and text.count(f"`{SDIST_SHA}`") >= 4


def _check_names():
    return ["pypi_listing", "testpypi_listing", "release_assets", "release_checksums",
            "download_pypi", "download_testpypi", "download_release", "dist_audit",
            "install_identity", "skill_install"]


def test_the_task_embeds_the_record_verbatim_with_its_digest_and_the_fixed_commission(world):
    text = _task(world)
    raw = world.record_path.read_text(encoding="utf-8")
    digest = hashlib.sha256(raw.encode()).hexdigest()
    assert f"Its SHA-256 is `{digest}`" in text
    assert f"~~~~json\n{raw.rstrip()}\n~~~~" in text
    assert "Program: `robust@v2`" in text
    assert "docs/cold_storage/project_history/0.1.0b9/30-the-release-of-0-1-0b9.adoc" in text
    assert "docs/cold_storage/project_history/README.adoc" in text
    assert "release-0.1.0b9-broad-review.adoc" in text and "release-0.1.0b9-focused-review.adoc" in text
    assert "docs/cold_storage/project_history/0.1.0b4/29-the-release-of-0-1-0b4.adoc" in text
    assert "Q1 is a technical consumer smoke only, never a bugfix qualification" in text
    assert "no push, tag, release, integration into main or runtime promotion" in text.lower()


def test_the_task_names_no_person_account_or_machine_path(world):
    text = _task(world)
    for secret in (APPROVER, CREATOR, str(world.tmp), str(world.root), str(world.evidence),
                   str(Path.home())):
        assert secret not in text
    assert not closure._ABSOLUTE_PATH.search(text)


def test_the_same_facts_give_the_same_bytes_and_an_output_is_never_overwritten(world, capsys):
    first = _task(world)
    assert world.record_task()[1] == first
    target = world.tmp / "task.md"
    code, out = world.record_task("--output", target)
    assert code == 0 and "written: task.md" in out and target.read_text() == first
    code, out = world.record_task("--output", target)
    assert code == 0 and "unchanged: task.md" in out
    target.write_text("changed", encoding="utf-8")
    code, _ = world.record_task("--output", target)
    assert code == 1 and "output_exists" in capsys.readouterr().err
    assert target.read_text() == "changed"


def test_an_output_below_the_root_is_listed_in_the_manifest_first(world):
    world.verified()
    target = world.root / "record-task.md"
    assert world.record_task("--output", target)[0] == 0
    assert {"kind": "file", "path": "record-task.md", "persistent": False} in \
        world.manifest_data()["resources"]


def test_the_ledger_order_is_the_only_class_3_content(world):
    ledger = world.tmp / "ledger.json"
    ledger.write_text(json.dumps({"order": {"version": VERSION, "push_mode": "two-pushes",
                                            "settings_confirmed": True,
                                            "status_account": CREATOR}}), encoding="utf-8")
    text = _task(world, "--ledger", ledger)
    assert "The release order as recorded in the ledger: version `0.1.0b9`, push_mode " \
        "`two-pushes`, settings_confirmed `True`" in text
    assert "No release ledger was supplied" not in text and CREATOR not in text.split(
        "## Qualification record")[0]


def test_an_unreadable_source_becomes_a_gap_never_a_guess(world):
    world.verified()
    world.web.sequence(PYPI_JSON, [facts.FetchError("down")])
    world.web.sequence(f"{API}/releases/tags/{TAG}", [not_found()])
    world.web.sequence(f"{API}/actions/runs/{RUN_ID}/approvals",
                       [facts.Response(500, {}, b"")])
    code, text = world.record_task()
    assert code == 0
    gaps = text.split("**Class 5")[1]
    assert "PyPI was not readable" in gaps and "approvals were not readable" in gaps
    assert "The GitHub Release was not readable" in gaps or "GitHub Release" in gaps
    assert "* PyPI lists" not in text and "* The GitHub Release `" not in text


def test_the_task_is_refused_without_a_passed_verification_of_this_record(world, capsys):
    code, _ = world.record_task()                    # no verification yet
    assert code == 1 and "verification_missing" in capsys.readouterr().err
    world.verified()
    report_path = world.root / "closure" / "verification.json"
    report = json.loads(report_path.read_text())
    for change in ({"status": "exhausted"}, {"record_sha256": "0" * 64}, {"version": "0.1.0b8"}):
        report_path.write_text(json.dumps({**report, **change}), encoding="utf-8")
        assert world.record_task()[0] == 1
        assert "verification_not_passed" in capsys.readouterr().err


def test_the_task_is_refused_for_a_missing_tag_or_another_tagged_commit(world, capsys):
    world.verified()
    world.record_data["tagged_commit"] = "1" * 40
    world.write_record()
    world.verified()
    assert world.record_task()[0] == 1 and "tag_mismatch" in capsys.readouterr().err
    world.git("tag", "-d", TAG)
    assert world.record_task()[0] == 1 and "tag_unreadable" in capsys.readouterr().err


def test_the_chapter_number_follows_the_history_or_the_option(world):
    layout = closure.project_history_layout(world.repo, VERSION, None)
    assert layout["chapter"].endswith("0.1.0b9/30-the-release-of-0-1-0b9.adoc")
    assert layout["models"] == [
        "docs/cold_storage/project_history/0.1.0b3/21a-the-release-of-0-1-0b3.adoc",
        "docs/cold_storage/project_history/0.1.0b4/29-the-release-of-0-1-0b4.adoc"]
    assert closure.project_history_layout(world.repo, VERSION, "31")["chapter"] \
        .endswith("/31-the-release-of-0-1-0b9.adoc")
    with pytest.raises(closure.Refusal):
        closure.project_history_layout(world.repo, VERSION, "../x")


def test_the_shipped_template_is_complete_and_unknown_fields_are_refused(world):
    template = closure.TEMPLATE_PATH.read_text(encoding="utf-8")
    names = set(closure._MARKER.findall(template))
    assert {"VERSION", "FACTS", "RECORD", "RECORD_SHA256", "CHAPTER", "README", "BROAD_REVIEW",
            "FOCUSED_REVIEW", "PROGRAM", "DIGEST_TABLE"} <= names
    text = _task(world)
    assert not closure._MARKER.search(text)
    with pytest.raises(closure.Refusal) as refusal:
        closure.render_template("@@NOT_A_FIELD@@", {})
    assert refusal.value.code == "template_invalid"
    broken = world.tmp / "broken.md"
    broken.write_text("@@NOT_A_FIELD@@", encoding="utf-8")
    assert world.record_task("--template", broken)[0] == 1


# -------------------------------------------------------------------- cleanup

def _tree(root: Path) -> set:
    return {p.relative_to(root).as_posix() for p in root.rglob("*")}


def test_cleanup_is_a_dry_run_by_default_and_removes_nothing(world):
    before = _tree(world.root)
    code, out = world.main("cleanup", "--root", world.root, "--json")
    report = json.loads(out)
    assert code == 0 and report["dry_run"] is True
    assert report["removed"] == ["consumers", "files", "logs", "venv"]
    assert _tree(world.root) == before and world.evidence.exists()
    code, out = world.main("cleanup", "--root", world.root, "--dry-run")
    assert code == 0 and "would remove: venv" in out and "RESULT: ok" in out


def test_cleanup_removes_exactly_the_manifest_entries(world):
    (world.root / "stranger.txt").write_text("not in the manifest", encoding="utf-8")
    (world.root / "files-not-listed").mkdir()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    report = json.loads(out)
    assert code == 0 and report["dry_run"] is False
    assert report["removed"] == ["consumers", "files", "logs", "venv"]
    assert report["kept"] == [str(world.evidence)]
    assert _tree(world.root) == {"q1-manifest.json", "stranger.txt", "files-not-listed"}
    assert (world.evidence / "ledger.txt").read_text() == "evidence"
    # the manifest is untouched and a repeat finds everything absent
    assert world.manifest_data() == world.manifest
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    again = json.loads(out)
    assert code == 0 and again["removed"] == [] and again["absent"] == report["removed"]


def test_the_removed_paths_are_manifest_paths_as_the_inspector_reads_them(world):
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    listed = {r["path"] for r in world.manifest["resources"]}
    assert set(json.loads(out)["removed"]) <= listed


def test_verification_downloads_and_the_venv_are_cleaned_up_with_the_manifest(world):
    world.verified()
    assert (world.root / "closure" / "venv" / "bin" / "python").exists()
    assert world.main("cleanup", "--root", world.root, "--execute")[0] == 0
    assert not (world.root / "closure").exists() and _tree(world.root) == {"q1-manifest.json"}


def test_cleanup_refuses_a_path_that_is_not_in_the_manifest(world):
    (world.root / "stranger").mkdir()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--only", "venv",
                           "--only", "stranger", "--json")
    report = json.loads(out)
    assert code == closure.HALT_EXIT_STATUS and report["halt"] == "H-19"
    assert report["refused"][0]["path"] == "stranger" \
        and report["refused"][0]["code"] == "not_in_manifest"
    assert (world.root / "venv").exists() and (world.root / "stranger").exists()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--only", "venv",
                           "--json")
    assert code == 0 and json.loads(out)["removed"] == ["venv"]
    assert (world.root / "files").exists() and not (world.root / "venv").exists()


@pytest.mark.parametrize("path", ["../outside", "a/../../outside", ".", "/etc/passwd"])
def test_cleanup_refuses_an_entry_outside_the_release_scratch_root(world, path):
    outside = world.tmp / "outside"
    outside.mkdir()
    world.manifest["resources"].append({"kind": "x", "path": path, "persistent": False})
    world.write_manifest()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    report = json.loads(out)
    assert code == closure.HALT_EXIT_STATUS
    assert [r["code"] for r in report["refused"]] == ["outside_root"]
    assert report["removed"] == [] and (world.root / "venv").exists() and outside.exists()


def test_cleanup_does_not_follow_a_symbolic_link_out_of_the_root(world):
    outside = world.tmp / "outside"
    (outside / "sub").mkdir(parents=True)
    (outside / "sub" / "keep.txt").write_text("keep", encoding="utf-8")
    (world.root / "escape").symlink_to(outside)
    world.manifest["resources"].append({"kind": "x", "path": "escape/sub", "persistent": False})
    world.write_manifest()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    assert code == closure.HALT_EXIT_STATUS
    assert json.loads(out)["refused"][0]["code"] == "outside_root"
    assert (outside / "sub" / "keep.txt").exists()
    # a listed link itself is removed, never its target
    world.manifest["resources"][-1] = {"kind": "x", "path": "escape", "persistent": False}
    world.write_manifest()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    assert code == 0 and "escape" in json.loads(out)["removed"]
    assert not (world.root / "escape").exists() and (outside / "sub" / "keep.txt").exists()


def test_cleanup_refuses_every_evidence_repository(world):
    inner = world.root / "consumers" / "inner-evidence"
    inner.mkdir()
    cases = {
        "kind": {"kind": "release_evidence_repository", "path": "logs", "persistent": False},
        "marker": {"kind": "x", "path": "marked", "persistent": False},
        "persistent_inside": {"kind": "x", "path": "consumers", "persistent": False},
    }
    (world.root / "marked").mkdir()
    (world.root / "marked" / ".wfc-release-evidence").write_text("x", encoding="utf-8")
    base = json.loads(json.dumps(world.manifest))
    for name, entry in cases.items():
        world.manifest = json.loads(json.dumps(base))
        world.manifest["resources"] = [r for r in world.manifest["resources"]
                                       if r["path"] not in ("logs", "consumers")]
        world.manifest["resources"].append(entry)
        if name == "persistent_inside":
            world.manifest["resources"].append(
                {"kind": "evidence_repository", "path": "consumers/inner-evidence",
                 "persistent": True})
        world.write_manifest()
        code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
        report = json.loads(out)
        assert code == closure.HALT_EXIT_STATUS, name
        assert report["refused"] and report["refused"][0]["code"] == "protected", name
        assert report["removed"] == [] and inner.exists() and (world.root / "marked").exists()
        assert (world.root / "venv").exists(), "all or nothing"


def test_cleanup_protects_a_named_repository_and_a_persistent_entry_is_never_selectable(world):
    held = world.root / "consumers" / "release-evidence"
    held.mkdir()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--protect", held, "--json")
    report = json.loads(out)
    assert code == closure.HALT_EXIT_STATUS and report["refused"][0]["path"] == "consumers"
    assert held.exists()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--only",
                           str(world.evidence), "--json")
    assert code == closure.HALT_EXIT_STATUS and json.loads(out)["refused"][0]["code"] == "protected"
    assert (world.evidence / "ledger.txt").exists()


def test_the_root_manifest_evidence_repository_key_protects_even_an_unflagged_entry(world):
    world.manifest["resources"].append({"kind": "x", "path": "venv/inside", "persistent": False})
    world.manifest["evidence_repository"] = "venv/inside"
    world.write_manifest()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    assert code == closure.HALT_EXIT_STATUS
    assert {r["code"] for r in json.loads(out)["refused"]} == {"protected"}
    assert (world.root / "venv").exists()


def test_cleanup_refuses_a_root_that_is_a_repository_or_holds_this_one(world, tmp_path,
                                                                      monkeypatch):
    (world.root / ".git").mkdir()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    assert code == closure.HALT_EXIT_STATUS
    assert json.loads(out)["refused"][0]["code"] == "root_unsuitable"
    assert (world.root / "venv").exists()
    (world.root / ".git").rmdir()
    enclosing = tmp_path / "enclosing"
    (enclosing / "work").mkdir(parents=True)
    (enclosing / "q1-manifest.json").write_text(json.dumps({"resources": [
        {"kind": "x", "path": "work", "persistent": False}]}), encoding="utf-8")
    monkeypatch.setattr(closure, "ROOT", Path(os.path.realpath(enclosing / "work")))   # this repository lies inside it
    plan = closure.plan_cleanup(closure.RootManifest.open(enclosing), None, [])
    assert [code for _, code, _ in plan.refused] == ["root_unsuitable"] and not plan.remove


def test_cleanup_reports_a_failed_removal_as_a_halt(world, monkeypatch):
    def refuse(path, *args, **kwargs):
        raise PermissionError("no")

    monkeypatch.setattr(closure.shutil, "rmtree", refuse)
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    report = json.loads(out)
    assert code == closure.HALT_EXIT_STATUS and report["failed"]
    assert all(set(f) == {"path", "detail"} for f in report["failed"])


# ------------------------------------------------------------------- register

def test_register_lists_a_path_before_it_is_created_and_only_inside_the_root(world, capsys):
    code, out = world.main("register", "--root", world.root, "--kind", "checkout",
                           world.root / "record" / "checkout", "archive-scratch")
    assert code == 0 and "listed: record/checkout" in out and "listed: archive-scratch" in out
    resources = world.manifest_data()["resources"]
    assert {"kind": "checkout", "path": "record/checkout", "persistent": False} in resources
    assert world.main("register", "--root", world.root, "--kind", "checkout",
                      "archive-scratch")[0] == 0
    assert world.manifest_data()["resources"] == resources
    for argv, code_name in (
            (["--kind", "checkout", world.tmp / "elsewhere"], "outside_root"),
            (["--kind", "checkout", "../elsewhere"], "outside_root"),
            (["--kind", "checkout", str(world.root)], "outside_root"),
            (["--kind", "evidence_repository", "x"], "kind_invalid"),
            (["--kind", "Bad Kind", "x"], "kind_invalid")):
        assert world.main("register", "--root", world.root, *argv)[0] == 1
        assert code_name in capsys.readouterr().err
    assert world.manifest_data()["resources"] == resources
    # what was listed can then be cleaned up like any entry
    (world.root / "record").mkdir()
    (world.root / "record" / "checkout").mkdir()
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    assert "record/checkout" in json.loads(out)["removed"]
    assert not (world.root / "record" / "checkout").exists()


# --------------------------------------------------------- the ES-7 token file

FAKE_TOKEN = "github_pat_FAKE0closure0token0never0a0real0one"


@pytest.fixture
def token_file(world) -> Path:
    """The maintainer's token file: owner-only, outside every Git work tree."""
    directory = world.tmp / "handover"
    directory.mkdir(mode=0o700)
    if closure.C.work_tree_of(directory / "es7-token") is not None:
        pytest.skip("the pytest scratch lies inside a Git work tree; run the suite with "
                    "TMPDIR (or --basetemp) outside the checkout and outside /tmp")
    path = directory / "es7-token"
    path.write_text(FAKE_TOKEN + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def _register(world, path, *extra):
    return world.main("register-credential", "--root", world.root, "--token-file", path, *extra)


def test_the_registered_token_file_is_removed_by_cleanup_and_nothing_else(world, token_file):
    code, out = _register(world, token_file, "--expiry", "2027-01-31")
    assert code == 0 and "ES-7 token file es7-token (expiry 2027-01-31)" in out
    info = os.stat(token_file)
    assert world.manifest_data()["credentials"] == [{
        "token_file": os.path.realpath(token_file), "device": info.st_dev,
        "inode": info.st_ino, "expiry": "2027-01-31"}]
    assert FAKE_TOKEN not in (world.root / "q1-manifest.json").read_text(encoding="utf-8")
    neighbour = token_file.parent / "the-maintainers-other-file"
    neighbour.write_text("not registered", encoding="utf-8")
    code, out = world.main("cleanup", "--root", world.root, "--json")
    report = json.loads(out)
    assert code == 0 and token_file.exists()
    assert report["credential"]["token_files"] == [{"name": "es7-token", "state": "would remove"}]
    code, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    report = json.loads(out)
    assert code == 0 and not token_file.exists()
    assert report["credential"] == {
        "token_files": [{"name": "es7-token", "state": "removed"}], "expiry": "2027-01-31",
        "open_item": closure.credential_open_item("2027-01-31")}
    assert "revoke" in report["credential"]["open_item"]
    assert "2027-01-31" in report["credential"]["open_item"]
    # the token file is never a manifest path, so the inspector's H-19 rule still holds
    assert report["removed"] == ["consumers", "files", "logs", "venv"]
    assert neighbour.exists() and token_file.parent.is_dir()
    code, out = world.main("cleanup", "--root", world.root)
    assert code == 0 and "ES-7 token file es7-token: absent" in out
    assert "ES-7 expiry: 2027-01-31" in out and "OPEN ITEM for the completion report" in out
    assert FAKE_TOKEN not in out


def _replace(path: Path) -> None:
    renewed = path.parent / "renewed"
    renewed.write_text("another-fake-token\n", encoding="utf-8")
    renewed.chmod(0o600)
    os.replace(renewed, path)


def _link(path: Path) -> None:
    target = path.parent / "target"
    target.write_text("another-fake-token\n", encoding="utf-8")
    target.chmod(0o600)
    path.unlink()
    path.symlink_to(target)


@pytest.mark.parametrize("change, code", [
    (lambda p: p.chmod(0o644), "token_file_permissions"),
    (_replace, "token_file_changed"),
    (_link, "token_file_symlink"),
], ids=["mode-loosened", "replaced", "symlink"])
def test_a_changed_or_unsafe_token_file_is_left_in_place_and_halts_cleanup(world, token_file,
                                                                            change, code):
    assert _register(world, token_file)[0] == 0
    change(token_file)
    before = _tree(world.root)
    status, out = world.main("cleanup", "--root", world.root, "--execute", "--json")
    report = json.loads(out)
    assert status == 3 and report["halt"] == "H-19"
    assert [item["code"] for item in report["refused"]] == [code]
    assert report["refused"][0]["path"] == "token file es7-token"
    assert os.path.lexists(token_file) and _tree(world.root) == before
    if (token_file.parent / "target").exists():
        assert (token_file.parent / "target").read_text(encoding="utf-8") == "another-fake-token\n"


def test_register_credential_refuses_an_unsafe_file_or_a_bad_expiry(world, token_file, capsys):
    before = world.manifest_data()
    inside = world.repo / "token"
    inside.write_text(FAKE_TOKEN, encoding="utf-8")
    inside.chmod(0o600)
    for path, extra, code in ((inside, (), "token_file_in_work_tree"),
                              (token_file.parent / "absent", (), "token_file_missing"),
                              (token_file, ("--expiry", "31.01.2027"), "expiry_invalid"),
                              (token_file, ("--expiry", "2027-02-30"), "expiry_invalid")):
        assert _register(world, path, *extra)[0] == 1
        err = capsys.readouterr().err
        assert f"refused ({code})" in err and FAKE_TOKEN not in err
    token_file.chmod(0o640)
    assert _register(world, token_file)[0] == 1
    assert "refused (token_file_permissions)" in capsys.readouterr().err
    assert world.manifest_data() == before


def test_cleanup_with_only_leaves_the_token_file_and_without_one_names_the_open_item(
        world, token_file):
    assert _register(world, token_file)[0] == 0
    code, out = world.main("cleanup", "--root", world.root, "--only", "venv", "--execute",
                           "--json")
    report = json.loads(out)
    assert code == 0 and report["removed"] == ["venv"] and token_file.exists()
    assert report["credential"]["token_files"] == []
    assert report["credential"]["expiry"] is None
    assert "not registered here" in report["credential"]["open_item"]


def test_cleanup_without_a_registered_token_file_still_names_the_open_item(world):
    code, out = world.main("cleanup", "--root", world.root, "--json")
    assert code == 0
    assert json.loads(out)["credential"] == {"token_files": [], "expiry": None,
                                             "open_item": closure.credential_open_item(None)}
    code, out = world.main("cleanup", "--root", world.root)
    assert "ES-7 token file: none registered" in out and "ES-7 expiry: unknown" in out


# -------------------------------------------------------------------- seams

def test_the_reports_are_what_the_inspector_reads_from_the_ledger(world):
    state = _load("wfc_release_state_for_closure", SCRIPTS / "wfc_release_state.py")
    report = world.verified()

    def s14(status):
        ledger = {"closure": {"verification": {"status": status}}}
        return state.Evaluator(types.SimpleNamespace(
            cfg=None, ledger_data=lambda: ledger)).s14()

    assert s14(report["status"]).holds is True
    for status in ("exhausted", "failed"):
        check = s14(status)
        assert check.holds is False and [f.halt for f in check.findings] == ["H-17"]

    world.main("cleanup", "--root", world.root, "--execute")
    removed = json.loads(world.main("cleanup", "--root", world.root, "--json")[1])
    ledger = {"closure": {"cleanup": {"removed": ["consumers", "files", "logs", "venv",
                                                  "closure"]}}}
    x = types.SimpleNamespace(
        cfg=None, ledger_data=lambda: ledger, q1_root=world.root,
        manifest=facts.ok({"data": world.manifest_data(), "sha256": ""}, "manifest"))
    check = state.Evaluator(x).s16()
    assert not check.findings and not any("resources still present" in m for m in check.missing)
    assert removed["removed"] == []


def test_the_module_reads_through_the_readers_and_has_no_write_path():
    source = (SCRIPTS / "wfc_release_closure.py").read_text(encoding="utf-8")
    assert "urllib" not in source and "subprocess" not in source
    used = set(re.findall(r'git\.git\("([a-z-]+)"', source))
    assert used and used <= set(facts.READ_ONLY_GIT)
    assert {"for-each-ref", "log", "show"} <= set(facts.READ_ONLY_GIT)
    assert not {"push", "tag", "commit", "fetch", "config"} & set(facts.READ_ONLY_GIT)
