"""RPS-WI-09: the controlled release rehearsal, Level R1 of the rehearsal plan.

One integration test drives the whole release state machine S00 to S16 of
``docs/warm_storage/post-beta-planning/release-process-simplification/
target-process.adoc`` against local fixtures, with the merged tooling of
RPS-WI-01 to RPS-WI-08, and then injects every fault of the plan's injection
list and requires its named halt with a complete report and without a forbidden
repetition. What the rehearsal proved, what it could not prove and the three
defects it found are recorded in ``rehearsal-record.adoc`` next to the plan.

Nothing here publishes, tags, pushes outside its own throwaway bare repository,
calls a provider or changes a setting:

* ``origin`` is a real bare repository in a temporary directory; the pushes of
  ``main`` and of the annotated tag are made by the test as the maintainer's
  stand-in (authentication acts A1 and A2) and reach only that repository;
* one HTTP server on the loopback interface serves the GitHub, TestPyPI and
  PyPI endpoints the tooling reads, driven by the scripted timeline of
  ``tests/fixtures/release_rehearsal/timeline.json``. The tooling's own URL
  building, transport and parsing run for real; only the host is the fixture's.
  ``git ls-remote`` reads the real wire form of the real bare repository;
* the wheel and the sdist are built offline from the rehearsal's own checkout
  and served as the staged files; the SHA-256 the index advertises are theirs;
* both Q1 Runs are real WFC Runs driven by the demo kit's scripted provider
  (``examples/consumer-demo/scripted_provider.py``), as in RPS-WI-03's
  rehearsal; no provider and no network is reached. The Q1 probe of S02 runs
  for real against a local executable that stands in for the provider CLI;
* every tool runs in its dry-run or fixture mode: ``post-status --dry-run``
  prints the call it would make and posts nothing, ``cleanup`` is a dry run
  before it is executed inside the rehearsal's own scratch root, the gate reads
  the fixture statuses, and the server answers no method but GET -- a write
  attempt would be recorded and fails the rehearsal.

The two CI-side gate steps are not re-typed here: they are read out of
``.github/workflows/release.yml`` as data, so the rehearsal drives exactly the
command the pipeline drives, in the pipeline's order.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.server
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import threading
import urllib.parse
import zipfile
from pathlib import Path
from typing import Callable, NamedTuple

import pytest
import yaml

from workflow_coordinator.frontdoor.lifecycle import EXIT_CODES

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
FIXTURES = ROOT / "tests" / "fixtures" / "release_rehearsal"
WFC_ENTRY = ROOT / "tests" / "fixtures" / "bp9" / "wfc_entry.py"
SCRIPTED_PROVIDER = ROOT / "examples" / "consumer-demo" / "scripted_provider.py"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
PLANNING = (ROOT / "docs" / "warm_storage" / "post-beta-planning"
            / "release-process-simplification")
PLAN = PLANNING / "rehearsal-and-test-plan.adoc"
TARGET_PROCESS = PLANNING / "target-process.adoc"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


facts = _load("wfc_release_facts", SCRIPTS / "wfc_release_facts.py")
state = _load("wfc_release_state_rehearsed", SCRIPTS / "wfc_release_state.py")
gate = _load("wfc_release_gate_rehearsed", SCRIPTS / "wfc_release_gate.py")
closure = _load("wfc_release_closure_rehearsed", SCRIPTS / "wfc_release_closure.py")
q1 = _load("wfc_release_q1_rehearsed", SCRIPTS / "wfc_release_q1.py")
release_check = _load("wfc_release_check_rehearsed", SCRIPTS / "wfc_release_check.py")
gates = _load("wfc_gates_rehearsed", SCRIPTS / "wfc_gates.py")

VERSION = "0.1.0b9"
PREVIOUS = "0.1.0b8"
TAG = f"v{VERSION}"
REPOSITORY = facts.DEFAULT_REPOSITORY
ACCOUNT = "wfc-release-operator"
MAINTAINER = "the-maintainer"
MODEL = "rehearsal-no-model"
WHEEL_NAME = f"workflow_coordinator-{VERSION}-py3-none-any.whl"
SDIST_NAME = f"workflow_coordinator-{VERSION}.tar.gz"
MAIN_RUN, TAG_RUN, SECOND_TAG_RUN = 7101001, 7101002, 7101003
TOKEN = "a-read-token-that-is-never-printed"
SUBJECT = f"chore(release): prepare {VERSION}"
# The project-history chapter name: the version with its dots replaced by dashes, the
# form every chapter in docs/cold_storage/project_history/ uses, which
# `wfc_release_closure.py record-task` emits and the `s15` check of
# wfc_release_state.py accepts (defect D-3 of the rehearsal record, fixed). The task's
# own name is asserted against this value on the happy path.
CHAPTER = f"30-the-release-of-{VERSION.replace('.', '-')}.adoc"

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Release Rehearsal", "GIT_AUTHOR_EMAIL": "rehearsal@example.invalid",
    "GIT_COMMITTER_NAME": "Release Rehearsal",
    "GIT_COMMITTER_EMAIL": "rehearsal@example.invalid",
    "GIT_TERMINAL_PROMPT": "0",
}


# --------------------------------------------------------------- small helpers

def git(repository: Path, *arguments: str) -> str:
    done = subprocess.run(["git", "-C", str(repository), "-c", "commit.gpgsign=false",
                           *arguments], capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}, check=True)
    return done.stdout.strip()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def capture(call) -> tuple[int, str, str]:
    """``(exit code, stdout, stderr)`` of one tool invocation."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = call()
    return code, out.getvalue(), err.getvalue()


def canonical(data) -> str:
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def chapter_of(task_text: str) -> str:
    """The chapter file name the generated release-record task names (``@@CHAPTER@@``)."""
    named = set(re.findall(
        rf"docs/cold_storage/project_history/{re.escape(VERSION)}/\S+?\.adoc", task_text))
    assert len(named) == 1, sorted(named)
    return named.pop().rsplit("/", 1)[-1]


def job_update(name: str, **fields):
    """A fixture change that updates one job of a `.../jobs` body in place."""
    def change(data) -> None:
        for job in data["jobs"]:
            if job["name"] == name:
                job.update(fields)
    return change


# ------------------------------------------------- the plan read as the source

_TABLE_ROW = re.compile(r"^\|(?P<fault>[^|]+)\|(?P<halt>[^|]+)\|(?P<observation>.+)$")


def plan_fault_rows() -> list[dict]:
    """The fault-injection list of the rehearsal plan, read from the plan itself."""
    text = PLAN.read_text(encoding="utf-8")
    block = text.split("*Fault injection list*", 1)[1].split("*What R1 proves:*", 1)[0]
    rows = []
    for line in block.splitlines():
        match = _TABLE_ROW.match(line.strip())
        if not match or match["fault"].strip().startswith("Injected fault"):
            continue
        rows.append({"fault": match["fault"].strip(), "halt": match["halt"].strip(),
                     "observation": match["observation"].strip()})
    return rows


def plan_states() -> list[tuple[str, str]]:
    """``(id, name)`` of every state of the target process, read from the document."""
    text = TARGET_PROCESS.read_text(encoding="utf-8")
    block = text.split("[[states]]", 1)[1].split("[[halts]]", 1)[0]
    found = []
    for index, line in enumerate(block.splitlines()):
        stripped = line.strip()
        if re.fullmatch(r"\|S[0-9]{2}", stripped):
            name = block.splitlines()[index + 1].strip().lstrip("|").strip("`")
            found.append((stripped[1:], name))
    return found


FAULT_ROWS = plan_fault_rows()
PLAN_STATES = plan_states()


# ------------------------------------------------- the pipeline read as data

def _workflow_step(job: str, step_name: str) -> dict:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = document["jobs"][job]["steps"]
    return next(s for s in steps if str(s.get("name", "")).startswith(step_name))


def workflow_gate_argv(job: str, step_name: str, **substitutions: str) -> list[str]:
    """The arguments ``release.yml`` passes to the gate, so the rehearsal drives them."""
    tokens = shlex.split(_workflow_step(job, step_name)["run"])
    index = next(i for i, token in enumerate(tokens) if token.endswith("wfc_release_gate.py"))
    return [substitutions.get(token, token) for token in tokens[index + 1:]]


def workflow_gate_environment(job: str, step_name: str) -> dict:
    return dict(_workflow_step(job, step_name).get("env") or {})


# ---------------------------------------------------------- the fixture server

class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *arguments):  # the server is silent in tests
        return

    def _answer(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler's name
        path = urllib.parse.urlsplit(self.path).path
        self.server.observed.append(("GET", path))
        entry = self.server.routes.get(path)
        if entry is None:
            self._answer(404, b'{"message": "Not Found"}', "application/json")
            return
        status, body, content_type = entry
        self._answer(status, body, content_type)

    def _refuse_write(self):
        path = urllib.parse.urlsplit(self.path).path
        self.server.observed.append((self.command, path))
        self.server.writes.append((self.command, path))
        self._answer(405, b'{"message": "the rehearsal server answers no method but GET"}',
                     "application/json")

    do_POST = do_PUT = do_PATCH = do_DELETE = _refuse_write


class FixtureServer:
    """One loopback HTTP server; the scripted timeline fills its routes."""

    def __init__(self):
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        self._server.routes = {}
        self._server.observed = []
        self._server.writes = []
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def observed(self) -> list:
        return self._server.observed

    @property
    def writes(self) -> list:
        return self._server.writes

    def body(self, path: str):
        """The JSON body currently served at ``path``."""
        return json.loads(self._server.routes[path][1])

    def serve(self, path: str, body, *, status: int = 200, content_type: str | None = None):
        if isinstance(body, bytes):
            raw, kind = body, content_type or "application/octet-stream"
        elif isinstance(body, str):
            raw, kind = body.encode("utf-8"), content_type or "text/plain; charset=utf-8"
        else:
            raw, kind = json.dumps(body).encode("utf-8"), content_type or "application/json"
        self._server.routes[path] = (status, raw, kind)

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10)


# ------------------------------------------------------- the offline artifacts

def build_wheel(package: Path, version: str) -> bytes:
    """A wheel built offline from the rehearsal's checkout (stdlib only)."""
    buffer = io.BytesIO()
    dist_info = f"workflow_coordinator-{version}.dist-info"
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(package.rglob("*")):
            if path.is_file():
                archive.writestr(f"workflow_coordinator/{path.relative_to(package).as_posix()}",
                                 path.read_bytes())
        archive.writestr(f"{dist_info}/METADATA", "Metadata-Version: 2.1\n"
                         f"Name: workflow-coordinator\nVersion: {version}\n")
        archive.writestr(f"{dist_info}/WHEEL", "Wheel-Version: 1.0\nGenerator: rehearsal\n"
                         "Root-Is-Purelib: true\nTag: py3-none-any\n")
    return buffer.getvalue()


def build_sdist(package: Path, version: str) -> bytes:
    buffer = io.BytesIO()
    prefix = f"workflow_coordinator-{version}"
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path in sorted(package.rglob("*")):
            if path.is_file():
                info = tarfile.TarInfo(
                    f"{prefix}/src/workflow_coordinator/{path.relative_to(package).as_posix()}")
                data = path.read_bytes()
                info.size, info.mtime, info.mode = len(data), 0, 0o644
                archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def tree_digest(package: Path) -> str:
    """The digest ``wfc --version --json`` reports for an installed tree."""
    digest = hashlib.sha256()
    for path in sorted(package.rglob("*")):
        if path.is_file():
            name = path.relative_to(package).as_posix().encode("utf-8")
            data = path.read_bytes()
            digest.update(len(name).to_bytes(8, "big") + name
                          + len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


# ---------------------------------------------------------------- fake runners

def write_venv_wfc(bin_dir: Path, identity: dict) -> None:
    """``venv/bin/wfc`` of the Q1 venv: the published identity, the real engine."""
    identity_file = bin_dir / "identity.json"
    identity_file.write_text(json.dumps(identity), encoding="utf-8")
    script = bin_dir / "wfc"
    script.write_text(
        f"#!{sys.executable}\n"
        "import subprocess, sys\n"
        "if sys.argv[1:2] == ['--version']:\n"
        f"    sys.stdout.write(open({str(identity_file)!r}).read())\n"
        "    raise SystemExit(0)\n"
        f"raise SystemExit(subprocess.call([sys.executable, {str(WFC_ENTRY)!r}, *sys.argv[1:]]))\n",
        encoding="utf-8")
    script.chmod(0o755)


class Q1Runner:
    """The Q1 venv and its pip step are fakes; every other command really runs."""

    def __init__(self, identity: dict):
        self.identity = identity

    def __call__(self, argv, *, cwd=None, env=None, timeout=None, input_text=None):
        argv = [str(token) for token in argv]
        if argv[1:3] == ["-m", "venv"]:
            bin_dir = Path(argv[3]) / "bin"
            bin_dir.mkdir(parents=True)
            (bin_dir / "python").write_text("", encoding="utf-8")
            return q1.Result(0, "", "")
        if argv[1:4] == ["-m", "pip", "install"]:
            if "--no-deps" in argv:
                write_venv_wfc(Path(argv[0]).parent, self.identity)
            return q1.Result(0, "", "")
        return q1.default_run(argv, cwd=cwd, env=env, timeout=timeout, input_text=input_text)


class ClosureRunner:
    """`pip`, `venv`, `wfc` and the dist audit of the closure checks are fakes."""

    def __init__(self, identity: dict):
        self.identity = identity
        self.calls: list = []
        self.audit_returncode = 0
        self.skill_state = "current"

    def __call__(self, argv, *, cwd=None, env=None, timeout=60):
        argv = [str(token) for token in argv]
        self.calls.append(argv)
        if argv[0] == "git":
            return facts.default_run(argv, cwd=cwd, env=env, timeout=timeout)
        if argv[1:3] == ["-m", "venv"]:
            python = Path(argv[3]) / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.write_text("", encoding="utf-8")
            return facts.Result(0, "", "")
        if argv[1:3] == ["-m", "pip"]:
            return facts.Result(0, "installed", "")
        if argv[1].endswith("wfc_dist_audit.py"):
            return facts.Result(self.audit_returncode,
                                "FAIL: audit" if self.audit_returncode else "ok", "")
        if argv[0].endswith("/wfc") and argv[1:] == ["--version", "--json"]:
            return facts.Result(0, json.dumps(self.identity), "")
        if argv[0].endswith("/wfc") and argv[1:3] == ["skill", "install"]:
            return facts.Result(0, "INSTALLED", "")
        if argv[0].endswith("/wfc") and argv[1:3] == ["skill", "status"]:
            return facts.Result(0, json.dumps({
                "host": argv[3], "packaged_version": VERSION,
                "installations": [{"scope": "custom", "path": "x", "state": self.skill_state,
                                   "installed_version": VERSION}]}), "")
        raise AssertionError(f"the rehearsal did not expect the command {argv}")


class Clock:
    """The retry window's time: sleeping advances it; nothing really waits."""

    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


# ------------------------------------------------------------------- the world

class World:
    """One rehearsed release: a real origin, a real loopback API, the real tools."""

    def __init__(self, directory: Path, *, real_q1: bool = False, q1_modes=None):
        self.tmp = directory
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.real_q1 = real_q1
        self.q1_modes = q1_modes or {"A": "accepted", "B": "accepted"}
        self.repo = self.tmp / "checkout"
        self.origin = self.tmp / "origin.git"
        self.q1_root = self.tmp / "q1"
        self.q1_evidence = self.tmp / "q1-evidence"
        self.release_evidence = self.tmp / "release-evidence"
        self.ledger_dir = self.tmp / "ledger"
        self.dist = self.tmp / "dist"
        self.ledger: dict = {}
        self.observations: list[dict] = []
        self.stage = -1
        self.base_commit = ""
        self.release_commit = ""
        self.tag_object = ""
        self.clock = Clock()
        self.timeline = json.loads((FIXTURES / "timeline.json").read_text(encoding="utf-8"))
        self.server = FixtureServer()
        self._build_repository()
        self._build_artifacts()
        self.identity = {"version": VERSION, "source_commit": None,
                         "implementation_tree_sha256": self.tree, "resources": {}}
        self.closure_runner = ClosureRunner(self.identity)
        self._serve_files()
        self._serve_advertisement()
        self.apply("S00")

    # -- paths ---------------------------------------------------------------

    @property
    def ledger_path(self) -> Path:
        return self.ledger_dir / f"{VERSION}-ledger.json"

    @property
    def manifest_path(self) -> Path:
        return self.q1_root / q1.MANIFEST_NAME

    @property
    def record_path(self) -> Path:
        return self.release_evidence / q1.RECORD_DIR / TAG / q1.RECORD_NAME

    def close(self) -> None:
        self.server.close()

    # -- the local repository and the offline artifacts -----------------------

    def _build_repository(self) -> None:
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)],
                       check=True, env={**os.environ, **GIT_ENV}, capture_output=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True,
                       env={**os.environ, **GIT_ENV}, capture_output=True)
        package = self.repo / "src" / "workflow_coordinator"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "frontdoor.py").write_text("ENTRY = 'wfc'\n", encoding="utf-8")
        history = self.repo / "docs" / "cold_storage" / "project_history"
        (history / PREVIOUS).mkdir(parents=True)
        # the previous release's chapter in the form the real project history uses: the
        # version with its dots replaced by dashes, which is also the form `record-task`
        # reads as its model chapter and emits for this release (defect D-3)
        previous_chapter = f"29-the-release-of-{PREVIOUS.replace('.', '-')}.adoc"
        (history / PREVIOUS / previous_chapter).write_text(
            "= The previous release\n", encoding="utf-8")
        (history / "README.adoc").write_text("= Project history\n", encoding="utf-8")
        self._write_version_files(PREVIOUS)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", f"chore(release): prepare {PREVIOUS}")
        git(self.repo, "remote", "add", "origin", str(self.origin))
        git(self.repo, "push", "-q", "origin", "main")
        self.base_commit = git(self.repo, "rev-parse", "HEAD")
        self.package = package

    def _write_version_files(self, version: str) -> None:
        (self.repo / "pyproject.toml").write_text(
            "[project]\nname = \"workflow-coordinator\"\n"
            f"version = \"{version}\"\n", encoding="utf-8")
        (self.repo / "README.md").write_text(
            "# Workflow Coordinator\n\n"
            f"[Operator Manual](https://github.com/{REPOSITORY}/blob/v{version}"
            "/docs/operator_manual/README.adoc)\n", encoding="utf-8")
        notes = self.repo / "docs" / "release_notes" / "release_notes.adoc"
        notes.parent.mkdir(parents=True, exist_ok=True)
        previous = notes.read_text(encoding="utf-8").split("\n", 2)[-1] if notes.exists() else ""
        notes.write_text(f"= WFC Release Notes\n\n== {version} -- (released)\n\nThe release.\n\n"
                         f"{previous}", encoding="utf-8")

    def _build_artifacts(self) -> None:
        self.wheel_bytes = build_wheel(self.package, VERSION)
        self.sdist_bytes = build_sdist(self.package, VERSION)
        self.wheel, self.sdist = sha256(self.wheel_bytes), sha256(self.sdist_bytes)
        self.tree = tree_digest(self.package)
        self.checksums = (f"{self.wheel}  {WHEEL_NAME}\n{self.sdist}  {SDIST_NAME}\n")
        self.dist.mkdir()
        (self.dist / WHEEL_NAME).write_bytes(self.wheel_bytes)
        (self.dist / SDIST_NAME).write_bytes(self.sdist_bytes)
        (self.dist / "SHA256SUMS.txt").write_text(self.checksums, encoding="utf-8")

    def _serve_files(self) -> None:
        for index in ("testpypi", "pypi"):
            self.server.serve(f"/files/{index}/{WHEEL_NAME}", self.wheel_bytes)
            self.server.serve(f"/files/{index}/{SDIST_NAME}", self.sdist_bytes)
        base = f"/web/{REPOSITORY}/releases/download/{TAG}"
        self.server.serve(f"{base}/{WHEEL_NAME}", self.wheel_bytes)
        self.server.serve(f"{base}/{SDIST_NAME}", self.sdist_bytes)
        self.server.serve(f"{base}/SHA256SUMS.txt", self.checksums)

    def _serve_advertisement(self) -> None:
        """The real smart-HTTP v0 advertisement of the real bare repository."""
        advertised = subprocess.run(["git", "upload-pack", "--advertise-refs", str(self.origin)],
                                    check=True, capture_output=True,
                                    env={**os.environ, **GIT_ENV}).stdout
        header = b"# service=git-upload-pack\n"
        prologue = b"%04x" % (len(header) + 4) + header + b"0000"
        self.server.serve(self.route("advertisement"), prologue + advertised,
                          content_type="application/x-git-upload-pack-advertisement")

    # -- the scripted timeline ------------------------------------------------

    def substitutions(self) -> dict:
        return {
            "@BASE@": self.server.base, "@REPO@": REPOSITORY, "@TAG@": TAG,
            "@VERSION@": VERSION, "@COMMIT@": self.release_commit or "0" * 40,
            "@TAGOBJ@": self.tag_object or "0" * 40, "@WHEEL@": self.wheel,
            "@SDIST@": self.sdist, "@WHEELNAME@": WHEEL_NAME, "@SDISTNAME@": SDIST_NAME,
            "@ACCOUNT@": ACCOUNT, "@MAINTAINER@": MAINTAINER,
            "@MAINRUN@": str(MAIN_RUN), "@TAGRUN@": str(TAG_RUN),
        }

    def render(self, value):
        if isinstance(value, str):
            for name, replacement in self.substitutions().items():
                value = value.replace(name, replacement)
            return int(value) if re.fullmatch(r"[0-9]{6,}", value) else value
        if isinstance(value, dict):
            return {key: self.render(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.render(item) for item in value]
        return value

    def route(self, key: str) -> str:
        return self.render(self.timeline["routes"][key])

    def step(self, state_id: str) -> dict:
        return next(s for s in self.timeline["states"] if s["id"] == state_id)

    def apply(self, state_id: str) -> None:
        """Serve the bodies the timeline makes true at ``state_id``."""
        for key, body in self.step(state_id)["serve"].items():
            self.server.serve(self.route(key), self.render(body))

    def edit(self, key: str, change: Callable[[object], None]) -> None:
        """Change a served body in place (the fault injection's one seam)."""
        data = self.server.body(self.route(key))
        change(data)
        self.server.serve(self.route(key), data)

    def replace(self, key: str, change) -> None:
        """Serve a new body derived from the served one."""
        self.server.serve(self.route(key), change(self.server.body(self.route(key))))

    # -- the seams of the read-only tooling -----------------------------------

    def fetcher(self):
        """The one injectable fetcher: GitHub's hosts become the loopback fixture."""
        base = self.server.base

        def fetch(request):
            url = request.url
            if url.startswith(facts.GITHUB_API):
                url = base + "/api" + url[len(facts.GITHUB_API):]
            elif url.startswith(facts.GITHUB_WEB + "/"):
                url = base + "/web" + url[len(facts.GITHUB_WEB):]
            return facts.default_fetcher(facts.Request(url, request.headers))
        return fetch

    def runner(self):
        """Local Git really runs; ``wfc status`` only exists where a Q1 venv does."""
        return facts.default_run

    def state_arguments(self, command: str, *extra: str, manifest: bool | None = None) -> list[str]:
        arguments = [command, "--version", VERSION, "--repository", str(self.repo),
                     "--github-repo", REPOSITORY, "--ledger", str(self.ledger_path),
                     "--record", str(self.record_path),
                     "--status-account", ACCOUNT,
                     "--testpypi-url", f"{self.server.base}/testpypi",
                     "--pypi-url", f"{self.server.base}/pypi"]
        if self.q1_evidence.is_dir():
            arguments += ["--q1-evidence", str(self.q1_evidence)]
        with_manifest = True if manifest is None else manifest
        if self.manifest_path.is_file() and with_manifest:
            arguments += ["--q1-manifest", str(self.manifest_path)]
        return arguments + list(extra)

    def inspect(self, command: str = "inspect", *extra: str, environ=None):
        argv = self.state_arguments(command, *extra)
        return capture(lambda: state.main(argv, fetcher=self.fetcher(), run=self.runner(),
                                          environ=environ or {"WFC_RELEASE_GITHUB_READ_TOKEN":
                                                              TOKEN},
                                          sleep=lambda seconds: None))

    def assess(self, *, manifest: bool | None = None):
        argv = self.state_arguments("inspect", manifest=manifest)
        parsed = state.build_parser().parse_args(argv)
        config = state.config_from(parsed)
        reader = facts.Reader(self.fetcher(), token=TOKEN, repository=REPOSITORY,
                              sleep=lambda seconds: None)
        return state.assess(config, reader, self.runner())

    def gate_environment(self, **extra: str) -> dict:
        environment = {
            "GITHUB_TOKEN": TOKEN, "WFC_RELEASE_STATUS_ACCOUNT": ACCOUNT,
            "GITHUB_SHA": self.release_commit, "GITHUB_REPOSITORY": REPOSITORY,
            "GITHUB_RUN_ID": str(TAG_RUN), "GITHUB_API_URL": f"{self.server.base}/api",
        }
        environment.update(extra)
        return environment

    def run_gate(self, argv: list[str], *, environ=None):
        arguments = [*argv, "--dist", str(self.dist)]
        if argv[0] == "check-before-upload":
            arguments += ["--pypi-url", f"{self.server.base}/pypi"]
        return capture(lambda: gate.main(arguments, environ=environ or self.gate_environment(),
                                         sleep=self.clock.sleep, clock=self.clock.clock))

    def pre_upload_argv(self, upload: Path) -> list[str]:
        """The `publish-pypi` pre-upload step of the pipeline, staging into ``upload``."""
        return workflow_gate_argv("publish-pypi", "Pre-upload checks",
                                  **{"${GITHUB_REF_NAME#v}": VERSION, "upload": str(upload)})

    def run_closure(self, *argv, environ=None):
        arguments = [str(token) for token in argv]
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = closure.main(arguments, fetcher=self.fetcher(), run=self.closure_runner,
                                environ=environ or {}, out=out, sleep=self.clock.sleep,
                                clock=self.clock.clock)
        return code, out.getvalue(), err.getvalue()

    def closure_common(self) -> list[str]:
        return ["--github-repo", REPOSITORY,
                "--testpypi-url", f"{self.server.base}/testpypi",
                "--pypi-url", f"{self.server.base}/pypi"]

    def write_ledger(self) -> None:
        self.ledger_dir.mkdir(parents=True, exist_ok=True)
        self.ledger_path.write_text(canonical(self.ledger), encoding="utf-8")

    # -- the acts of the release order ---------------------------------------

    def record_order(self) -> None:
        self.ledger["order"] = {
            "version": VERSION, "push_mode": "two-pushes", "settings_confirmed": False,
            "remote_tag_at_order": None, "status_account": ACCOUNT,
            "closure": "standard closure",
        }
        self.write_ledger()

    def prepare(self) -> None:
        self._write_version_files(VERSION)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", SUBJECT)
        self.release_commit = git(self.repo, "rev-parse", "HEAD")
        mode, failures = release_check.run_checks(self.repo, None, pre_push=True)
        assert (mode, failures) == ("pre-push", []), failures
        self.server.serve(self.route("statuses"), [])

    def provider_executable(self, *, answers: bool) -> Path:
        """A local stand-in for the provider CLI the Q1 probe asks."""
        path = self.tmp / ("answering-cli" if answers else "refusing-cli")
        path.write_text(f"#!{sys.executable}\nimport sys\n"
                        + ("print('a one-token answer')\n" if answers else "sys.exit(7)\n"),
                        encoding="utf-8")
        path.chmod(0o755)
        return path

    def preflight(self) -> None:
        """S02: the Q1 probe really runs; the seven local gates are recorded facts.

        The gates of S02 (`lint`, `format-check`, `test`, `docs-render`,
        `doc-catalog-check`, `build`, `dist-audit`) run on the project, not on this
        rehearsal's synthetic fixture repository, so the ledger carries them as the
        recorded evidence the inspector reads. `make test`, which runs this file, is
        where they really run.
        """
        self.probe = capture(lambda: q1.main(
            ["probe", "--profile", str(self.q1_profile()),
             "--codex", str(self.provider_executable(answers=True))], self.q1_context()))
        self.ledger["preflight"] = {
            "commit": self.release_commit,
            "gates": {name: 0 for name in state.REQUIRED_GATES},
            "probe": {"status": "passed" if self.probe[0] == 0 else "failed", "failed": []},
            "environment": {"required_reviewer": True},
        }
        self.write_ledger()

    def push_main(self) -> None:
        git(self.repo, "push", "-q", "origin", "main")
        self._serve_advertisement()

    def push_tag(self) -> None:
        git(self.repo, "tag", "-a", TAG, "-m", f"WFC {VERSION}")
        git(self.repo, "push", "-q", "origin", TAG)
        self.tag_object = git(self.repo, "rev-parse", TAG)
        self._serve_advertisement()

    # -- Q1 -------------------------------------------------------------------

    def q1_profile(self) -> Path:
        data = yaml.safe_load((SCRIPTS / "wfc_release_q1_profile.yaml").read_text(
            encoding="utf-8"))
        for variant in data["variants"].values():
            variant["adapter"] = "codex_cli"
            variant["worker"] = {"model": MODEL, "reasoning": "medium"}
            variant["reviewer"] = {"model": MODEL, "reasoning": "medium"}
        path = self.tmp / "rehearsal-profile.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return path

    def q1_context(self) -> "q1.Context":
        return q1.Context(run=Q1Runner(self.identity), fetch=q1.default_fetch,
                          verify_bundle=lambda bundle, profile_id: None)

    def prepare_q1(self) -> None:
        if not self.real_q1:
            self._synthetic_q1_root()
            return
        code, out, err = capture(lambda: q1.main(
            ["prepare", "--profile", str(self.q1_profile()), "--version", VERSION,
             "--root", str(self.q1_root), "--evidence-repository", str(self.q1_evidence),
             "--repository", str(self.repo),
             "--index-url", f"{self.server.base}/testpypi"], self.q1_context()))
        assert code == 0, out + err
        # Read before the closure removes the root: the bytes Q1 was prepared on.
        self.downloaded = {
            kind: sha256((self.q1_root / q1.FILES_DIR / name).read_bytes())
            for kind, name in (("wheel", WHEEL_NAME), ("sdist", SDIST_NAME))}

    def run_q1(self) -> None:
        if not self.real_q1:
            self._synthetic_q1_runs()
            return
        self.q1_launch = capture(lambda: q1.main(
            ["launch", "--root", str(self.q1_root), "--codex", str(self.scripted_provider()),
             "--hop-timeout-seconds", "120"], self.q1_context()))

    def verify_q1(self) -> None:
        if not self.real_q1:
            self._synthetic_record()
            return
        self.q1_record = capture(lambda: q1.main(
            ["record", "--root", str(self.q1_root),
             "--release-evidence-repository", str(self.release_evidence),
             "--tag-run-id", str(TAG_RUN)], self.q1_context()))
        self.manifest_snapshot = json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def scripted_provider(self) -> Path:
        """One executable for both variants; the scenario follows the checkout."""
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        scripts = {}
        for key, mode in self.q1_modes.items():
            variant = manifest["variants"][key]
            script = self.tmp / f"scenario-{key}.json"
            script.write_text(json.dumps({"steps": scenario(mode, variant)}), encoding="utf-8")
            scripts[Path(variant["checkout"]).name] = str(script)
        mapping = self.tmp / "provider-scripts.json"
        mapping.write_text(json.dumps(scripts), encoding="utf-8")
        wrapper = self.tmp / "scripted-codex"
        wrapper.write_text(
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "arguments = sys.argv[1:]\n"
            "checkout = Path(arguments[arguments.index('--cd') + 1]).name\n"
            f"scripts = json.load(open({str(mapping)!r}))\n"
            "os.environ['WFC_DEMO_SCRIPT'] = scripts[checkout]\n"
            f"os.execv(sys.executable, [sys.executable, {str(SCRIPTED_PROVIDER)!r}, *arguments])\n",
            encoding="utf-8")
        wrapper.chmod(0o755)
        return wrapper

    # -- a Q1 root without a Run, for the fault rows that need no engine ------

    def _synthetic_q1_root(self) -> None:
        files = self.q1_root / q1.FILES_DIR
        files.mkdir(parents=True)
        (files / WHEEL_NAME).write_bytes(self.wheel_bytes)
        (files / SDIST_NAME).write_bytes(self.sdist_bytes)
        (self.q1_root / "venv").mkdir()
        (self.q1_root / "logs").mkdir()
        variants = {}
        for key in ("A", "B"):
            checkout = self.q1_root / "consumers" / key.lower() / f"greeter-q1{key.lower()}"
            checkout.mkdir(parents=True)
            variants[key] = {
                "adapter": "codex_cli",
                "checkout": f"consumers/{key.lower()}/greeter-q1{key.lower()}",
                "commission_id": f"wfc-q1{key.lower()}-001", "work_item_id": f"WI-Q1-{key}",
                "worker": {"model": MODEL, "reasoning": "medium"},
                "reviewer": {"model": MODEL, "reasoning": "medium"},
                "target": "docs/smoke.adoc", "title": "= Smoke",
            }
        self.q1_evidence.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.q1_evidence)], check=True,
                       env={**os.environ, **GIT_ENV}, capture_output=True)
        base = f"{self.server.base}/files/testpypi"
        self.manifest = {
            "schema_version": 1, "version": VERSION, "tag": TAG, "status": "prepared",
            "tagged_commit": self.release_commit,
            "files": {"wheel": {"filename": WHEEL_NAME, "sha256": self.wheel,
                                "path": f"{q1.FILES_DIR}/{WHEEL_NAME}",
                                "url": f"{base}/{WHEEL_NAME}"},
                      "sdist": {"filename": SDIST_NAME, "sha256": self.sdist,
                                "path": f"{q1.FILES_DIR}/{SDIST_NAME}",
                                "url": f"{base}/{SDIST_NAME}"}},
            "identity": {"version": VERSION, "source_commit": None,
                         "implementation_tree_sha256": self.tree,
                         "tagged_tree_sha256": self.tree, "expected_tree_sha256": self.tree,
                         "tree_digest_source": "tagged_commit"},
            "variants": variants,
            "evidence_repository": str(self.q1_evidence),
            "resources": [
                {"kind": "files", "path": q1.FILES_DIR, "persistent": False},
                {"kind": "venv", "path": "venv", "persistent": False},
                {"kind": "logs", "path": "logs", "persistent": False},
                {"kind": "consumers", "path": "consumers", "persistent": False},
                {"kind": "evidence_repository", "path": str(self.q1_evidence),
                 "persistent": True},
                {"kind": "release_evidence_repository", "path": str(self.release_evidence),
                 "persistent": True},
            ],
        }
        self.write_manifest()

    def write_manifest(self) -> None:
        self.manifest_path.write_text(canonical(self.manifest), encoding="utf-8")

    def _synthetic_q1_runs(self, **run_facts) -> None:
        """Two archived Runs without an engine: the recorded evidence the inspector reads.

        The synthesized manifest carries the status `q1_launched` a real `launch`
        writes (defect D-1 of the rehearsal record, fixed: the S07 check accepts it).
        """
        self.run_ids = {"A": "RUN-aaaa1111", "B": "RUN-bbbb2222"}
        for key, run_id in self.run_ids.items():
            directory = (self.q1_evidence / "archive" / "2026-12"
                         / f"{run_id[4:]}-greeter-q1{key.lower()}")
            directory.mkdir(parents=True)
            (directory / "manifest.json").write_text("{}", encoding="utf-8")
            (directory / "audit.json").write_text('{"anomaly_count": 0}', encoding="utf-8")
            (directory / "run.json").write_text(json.dumps(run_facts.get(key) or {
                "hops": [{"role": "independent_reviewer", "applied_route": "accept",
                          "outcome": "completed"}], "findings": []}), encoding="utf-8")
        git(self.q1_evidence, "add", "-A")
        git(self.q1_evidence, "commit", "-q", "-m", "chore(evidence): archive the Q1 Runs")
        self.manifest["status"] = "q1_launched"
        self.manifest["runs"] = {
            key: {"run_id": run_id, "exit_code": 0, "state": "finished",
                  "commission_digest": "a" * 64, "envelope_digest": "b" * 64,
                  "log": f"logs/q1{key.lower()}.log"}
            for key, run_id in self.run_ids.items()}
        self.write_manifest()
        for key in self.run_ids:
            (self.q1_root / "logs" / f"q1{key.lower()}.log").write_text("log\n", encoding="utf-8")

    def _synthetic_record(self, verdict: str = "passed", **run_verdicts: str) -> None:
        files = self.manifest["files"]
        self.record = {
            "schema_version": 1, "kind": q1.RECORD_KIND, "version": VERSION, "tag": TAG,
            "tagged_commit": self.release_commit, "tag_run_id": str(TAG_RUN),
            "artifacts": {kind: {"filename": files[kind]["filename"],
                                 "sha256": files[kind]["sha256"], "url": files[kind]["url"]}
                          for kind in ("wheel", "sdist")},
            "identity": {"implementation_tree_sha256": self.tree, "source_commit": None,
                         "version": VERSION},
            "runs": {key: {
                "adapter": "codex_cli", "archive": f"archive/2026-12/{run_id[4:]}-greeter",
                "archive_commit": "c" * 40,
                "checks": [{"id": "1a", "ok": True}, {"id": "6", "ok": True}],
                "commission_digest": "a" * 64, "commission_id": f"wfc-q1{key.lower()}-001",
                "envelope_digest": "b" * 64, "exit_code": 0, "reason": "",
                "reviewer": {"model": MODEL, "reasoning": "medium"}, "run_id": run_id,
                "verdict": run_verdicts.get(key, "passed"), "work_item_id": f"WI-Q1-{key}",
                "worker": {"model": MODEL, "reasoning": "medium"}}
                for key, run_id in self.run_ids.items()},
            "verdict": verdict, "limitation": q1.LIMITATION,
        }
        self.write_record()

    def write_record(self) -> None:
        if not (self.release_evidence / ".git").exists():
            self.release_evidence.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-q", "-b", "main", str(self.release_evidence)],
                           check=True, env={**os.environ, **GIT_ENV}, capture_output=True)
        self.record_path.parent.mkdir(parents=True, exist_ok=True)
        self.record_path.write_text(canonical(self.record), encoding="utf-8")
        git(self.release_evidence, "add", "-A")
        git(self.release_evidence, "commit", "-q", "-m",
            f"chore(qualification): record Q1 for {TAG}")

    # -- the remaining acts ---------------------------------------------------

    def post_status(self) -> None:
        """The dry run prints the call; the timeline then serves exactly that status."""
        self.status_dry_run = capture(lambda: q1.main(
            ["post-status", "--root", str(self.q1_root), "--state", "success",
             "--status-account", ACCOUNT, "--github-repo", REPOSITORY,
             "--api-url", f"{self.server.base}/api",
             "--release-evidence-repository", str(self.release_evidence),
             "--profile", str(self.q1_profile()), "--dry-run"], self.q1_context()))

    def run_gate_wait(self) -> None:
        """S11: the `qualification-gate` job of the pipeline, read out of release.yml."""
        argv = workflow_gate_argv("qualification-gate", "Wait for the recorded",
                                  **{"${GITHUB_REF_NAME#v}": VERSION})
        self.gate_wait = (argv, self.run_gate(argv))

    def approve(self) -> None:
        """The maintainer's approval (G8) and the start of `publish-pypi`.

        The approval and the job's start are the facts the pipeline's pre-upload step
        reads; both come from the timeline's S12 body, so they are not re-typed here.
        """
        self.server.serve(self.route("approvals"), self.render(self.step("S12")["serve"]
                                                               ["approvals"]))
        self.server.serve(self.route("pending"), [])
        self.edit("jobs_tag", job_update("publish-pypi", status="in_progress", conclusion=None))

    def gate_job(self, conclusion: str) -> None:
        self.edit("jobs_tag", job_update("qualification-gate", status="completed",
                                         conclusion=conclusion))

    def approve_pypi(self) -> None:
        """S12: the one regular release act, then `publish-pypi`'s pre-upload checks."""
        self.ledger.setdefault("notice", {})["approval_sent"] = True
        self.write_ledger()
        self.approve()
        upload = self.tmp / "upload"
        output = self.tmp / "step-output.txt"
        self.pre_upload = (self.run_gate(self.pre_upload_argv(upload),
                                         environ=self.gate_environment(
                                             GITHUB_OUTPUT=str(output))), upload, output)

    def verify_publication(self) -> None:
        code, out, err = self.run_closure(
            "verify-published", "--version", VERSION, "--root", str(self.q1_root),
            "--record", str(self.record_path), *self.closure_common(),
            "--window", "600", "--interval", "30", "--json")
        self.verification = (code, out, err)
        status = json.loads(out)["status"] if out.strip().startswith("{") else "failed"
        self.ledger.setdefault("closure", {})["verification"] = {"status": status}
        self.write_ledger()

    def record_release(self, *, chapter_name: str | None = None) -> None:
        self.record_task = self.tmp / "release-record-task.md"
        self.record_task_result = self.run_closure(
            "record-task", "--version", VERSION, "--record", str(self.record_path),
            "--root", str(self.q1_root), "--ledger", str(self.ledger_path),
            "--repository", str(self.repo), *self.closure_common(),
            "--output", str(self.record_task))
        # The chapter the generated task really names, read back out of it: the seam
        # between `record-task` and the `s15` matcher. A world whose `record-task`
        # refused wrote no task; the happy path asserts both the exit code and the name.
        self.task_chapter = (chapter_of(self.record_task.read_text(encoding="utf-8"))
                             if self.record_task.is_file() else None)
        # The walk creates the chapter under the name the task really emits (defect D-3
        # of the rehearsal record: the `s15` matcher now accepts that name); a world
        # whose `record-task` refused falls back to `CHAPTER`.
        chapter_name = chapter_name or self.task_chapter or CHAPTER
        self.chapter_created = chapter_name
        chapter = (self.repo / "docs" / "cold_storage" / "project_history" / VERSION
                   / chapter_name)
        chapter.parent.mkdir(parents=True, exist_ok=True)
        chapter.write_text(f"= The release of {VERSION}\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", f"docs(history): the release of {VERSION}")
        self.ledger.setdefault("closure", {})["record_run"] = {
            "checkout": "consumers/record", "run_id": "RUN-record01",
            "integrated_commit": git(self.repo, "rev-parse", "HEAD")}
        self.write_ledger()

    def close_release(self) -> None:
        archive = self.repo / "docs" / "cold_storage" / "backlog" / VERSION / "archive.adoc"
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_text("= Archived\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "docs(archive): the release set")
        closure_entry = self.ledger.setdefault("closure", {})
        closure_entry["archive"] = {"integrated_commit": git(self.repo, "rev-parse", "HEAD")}
        closure_entry["preserved"] = True
        self.cleanup_dry_run = self.run_closure(
            "cleanup", "--root", str(self.q1_root), "--dry-run", "--json")
        removed = json.loads(self.cleanup_dry_run[1])["removed"]
        self.cleanup_executed = self.run_closure(
            "cleanup", "--root", str(self.q1_root), "--execute", "--json")
        closure_entry["cleanup"] = {"removed": json.loads(self.cleanup_executed[1])["removed"]}
        closure_entry["completion_report_sent"] = True
        # the maintainer's ES-7 decision, the open item of the completion report
        credential = json.loads(self.cleanup_executed[1])["credential"]
        assert "revoke" in credential["open_item"]
        closure_entry["credential"] = {"decision": "revoked"}
        self.write_ledger()
        assert removed == closure_entry["cleanup"]["removed"]

    # -- the walk --------------------------------------------------------------

    def walk(self) -> None:
        for index, entry in enumerate(self.timeline["states"]):
            act = entry["act"]
            if act:
                getattr(self, act)()
            self.apply(entry["id"])
            assessment = self.assess()
            self.observations.append({
                "expected": entry["id"], "name": entry["name"],
                "state": assessment.state[0], "state_name": assessment.state[1],
                "next": assessment.next_action, "halts": [h["id"] for h in assessment.halts],
                "forbidden": sorted(assessment.forbidden),
                "unreadable": assessment.unreadable, "spent": assessment.spent,
                "index": index,
            })
            self.stage = index


# ------------------------------------------------- the scripted Q1 scenarios

def _result(disposition: str, route: str, summary: str, **extra) -> dict:
    result = {"schema_version": 1, "disposition": disposition, "requested_route": route,
              "scope_changed": False, "requires_human": False, "escalation": None,
              "findings": [], "claimed_commits": [], "evidence_refs": [], "summary": summary,
              "commit_intent": None}
    result.update(extra)
    return result


def _intent(path: str, description: str) -> dict:
    return {"paths": [path], "type": "docs", "description": description}


def scenario(mode: str, variant: dict) -> list[dict]:
    """The scripted steps of one Q1 Run: ``accepted`` or ``not_accepting``."""
    target, title = variant["target"], variant["title"]
    broad = variant["review_artifacts"]["broad_review"]
    implement = {
        "expect_phase": "implement",
        "write": {target: f"{title}\n\nCreated by a WFC consumer smoke qualification run.\n"},
        "result": _result("completed", "broad_review", "created the smoke page",
                          commit_intent=_intent(target, "add the smoke page")),
    }
    if mode == "accepted":
        return [implement, {
            "expect_phase": "broad_review",
            "write": {broad: "= Broad review\n\nThe smoke page is as asked.\n"},
            "result": _result("accept", "accept", "the review accepts",
                              commit_intent=_intent(broad, "record the broad review")),
        }]
    assert mode == "not_accepting"
    finding = {"finding_id": None, "invariant": "the page lacks the required paragraph",
               "blocking": True, "proposed_state": "open", "evidence_refs": [broad],
               "successor_ref": None, "new_material_evidence": True}
    return [implement, {
        "expect_phase": "broad_review",
        "write": {broad: "= Broad review\n\nBlocking: the paragraph is missing.\n"},
        "result": _result("changes_required", "correction", "a blocking defect",
                          findings=[finding],
                          commit_intent=_intent(broad, "record the broad review")),
    }, {"expect_phase": "correct",
        "result": _result("blocked", "accept", "stopped for a human decision",
                          requires_human=True,
                          escalation={"kind": "scope", "question": "a human must decide"})}]


# ------------------------------------------------------------------- fixtures

@pytest.fixture(scope="module", autouse=True)
def throwaway_home(tmp_path_factory):
    """An isolated HOME: no test reads or writes the operator's own configuration."""
    patch = pytest.MonkeyPatch()
    home = tmp_path_factory.mktemp("home")
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Release Rehearsal\n\temail = rehearsal@example.invalid\n",
        encoding="utf-8")
    patch.setenv("HOME", str(home))
    for name in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME"):
        patch.delenv(name, raising=False)
    yield home
    patch.undo()


@pytest.fixture(scope="module")
def rehearsal(tmp_path_factory, throwaway_home):
    """The happy path S00 to S16, driven once with two real, accepted Q1 Runs."""
    world = World(tmp_path_factory.mktemp("rehearsal") / "world", real_q1=True)
    try:
        world.walk()
        yield world
    finally:
        world.close()


def _real_q1_world(directory: Path, modes: dict, *, refuse_a: bool) -> World:
    """A world driven to S07, whose Q1 Runs are then launched, verified and recorded."""
    world = World(directory, real_q1=True, q1_modes=modes)
    for entry in world.timeline["states"]:
        if entry["id"] == "S08":
            break
        if entry["act"]:
            getattr(world, entry["act"])()
        world.apply(entry["id"])
    if refuse_a:
        # Run A refuses its own baseline probe: its target is already committed with
        # another first line, so `wfc run` never starts a lifecycle.
        manifest = json.loads(world.manifest_path.read_text(encoding="utf-8"))
        variant = manifest["variants"]["A"]
        checkout = world.q1_root / variant["checkout"]
        target = checkout / variant["target"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("= Not the expected first line\n", encoding="utf-8")
        git(checkout, "add", "-A")
        git(checkout, "commit", "-q", "-m", "a target the baseline probe refuses")
    world.run_q1()
    world.verify_q1()
    return world


@pytest.fixture(scope="module")
def q1_refused(tmp_path_factory, throwaway_home):
    """Q1-A stops before a lifecycle starts; Q1-B is accepted."""
    world = _real_q1_world(tmp_path_factory.mktemp("q1-refused") / "world",
                           {"A": "accepted", "B": "accepted"}, refuse_a=True)
    try:
        yield world
    finally:
        world.close()


@pytest.fixture(scope="module")
def q1_not_accepting(tmp_path_factory, throwaway_home):
    """Q1-A is accepted; Q1-B's independent review does not accept and leaves a Finding."""
    world = _real_q1_world(tmp_path_factory.mktemp("q1-not-accepting") / "world",
                           {"A": "accepted", "B": "not_accepting"}, refuse_a=False)
    try:
        yield world
    finally:
        world.close()


def cheap_world(tmp_path: Path, stage: str, **run_facts) -> World:
    """A world at ``stage`` without a WFC Run: the Q1 evidence is synthesized."""
    world = World(tmp_path / "world")
    world.synthetic_run_facts = run_facts
    for entry in world.timeline["states"]:
        if entry["act"] == "run_q1" and run_facts:
            world._synthetic_q1_runs(**run_facts)
        elif entry["act"]:
            getattr(world, entry["act"])()
        world.apply(entry["id"])
        if entry["id"] == stage:
            break
    return world


@pytest.fixture
def world_at(tmp_path):
    made: list[World] = []

    def make(stage: str, **run_facts) -> World:
        world = cheap_world(tmp_path / f"at-{stage}{len(made)}", stage, **run_facts)
        made.append(world)
        return world
    yield make
    for world in made:
        world.close()


# ============================================================ the rehearsal R1

def test_the_rehearsal_drives_every_state_of_the_target_process(rehearsal):
    """S00 to S16, each named by the inspector, with the next action and its owner."""
    observed = rehearsal.observations
    assert [o["expected"] for o in observed] == [s[0] for s in PLAN_STATES]
    expected_next = {index: state.NEXT_ACTIONS[index][:2] for index in range(len(PLAN_STATES))}
    for entry in observed:
        assert entry["state"] == entry["expected"], entry
        assert entry["state_name"] == entry["name"], entry
        assert entry["halts"] == [], entry
        assert entry["unreadable"] == [], entry
        assert (entry["next"]["action"], entry["next"]["owner"]) == expected_next[entry["index"]]
    assert observed[-1]["next"]["action"] == "none"


def test_the_local_preflight_and_the_q1_probe_of_s02_really_passed(rehearsal):
    """S01 and S02: the pre-push mode of RPS-WI-01 and a real Q1 probe (RPS-R38)."""
    code, out, err = rehearsal.probe
    assert code == 0, out + err
    assert "probe passed" in out
    assert MODEL in out
    # S01's pre-push check is asserted inside `prepare`; the ledger carries S02's gates
    # as recorded facts, which the inspector reads and the record names as a limitation.
    recorded = json.loads(rehearsal.ledger_path.read_text(encoding="utf-8"))["preflight"]
    assert recorded["probe"] == {"status": "passed", "failed": []}
    assert sorted(recorded["gates"]) == sorted(state.REQUIRED_GATES)


def test_q1_executed_is_named_once_both_runs_are_archived(rehearsal):
    """S08: the producer/consumer seam between RPS-WI-02/03 and RPS-WI-04."""
    entry = next(o for o in rehearsal.observations if o["expected"] == "S08")
    assert (entry["state"], entry["state_name"]) == ("S08", "q1_executed")
    assert entry["halts"] == []
    assert entry["next"]["action"] == "verify_q1"


def test_the_evidence_of_q1_executed_really_holds_and_s08_is_named(rehearsal):
    """The facts S08 reads are on disk: a launched manifest, two finished Runs, two archives."""
    entry = next(o for o in rehearsal.observations if o["expected"] == "S08")
    assert entry["state"] == "S08" and entry["halts"] == []
    manifest = json.loads(rehearsal.manifest_path.read_text(encoding="utf-8"))
    assert manifest["status"] == "q1_launched"
    assert set(manifest["runs"]) == {"A", "B"}
    for run in manifest["runs"].values():
        assert run["exit_code"] == 0 and run["state"] == "finished"
    archives = sorted(path.name for path in (rehearsal.q1_evidence / "archive").rglob("run.json"))
    assert len(archives) == 2
    assert git(rehearsal.q1_evidence, "status", "--porcelain") == ""


def test_s07_holds_for_the_manifest_status_after_launch(rehearsal):
    """Defect D-1: the `q1_launched` that `launch` writes keeps S07, and the chain, intact."""
    manifest = json.loads(rehearsal.manifest_path.read_text(encoding="utf-8"))
    assert manifest["status"] == "q1_launched"
    with_manifest = rehearsal.assess(manifest=True)
    assert with_manifest.state[0] == "S16"
    s07 = with_manifest.checks[state.STATE_INDEX["S07"]]
    assert s07.holds is True, s07.missing
    assert with_manifest.state == rehearsal.assess(manifest=False).state


@pytest.mark.parametrize("status", ["prepared", "q1_launched"])
def test_s07_accepts_the_prepared_and_the_launched_manifest_status(world_at, status):
    world = world_at("S07")
    world.manifest["status"] = status
    world.write_manifest()
    s07 = world.assess().checks[state.STATE_INDEX["S07"]]
    assert s07.holds is True, s07.missing


@pytest.mark.parametrize("status", [None, "unprepared", "finished", "q1_verified", ""])
def test_s07_still_rejects_every_other_manifest_status(world_at, status):
    """Defect D-1 widened S07 by one value only: any other status is still refused."""
    world = world_at("S07")
    assert world.assess().checks[state.STATE_INDEX["S07"]].holds is True
    if status is None:
        del world.manifest["status"]
    else:
        world.manifest["status"] = status
    world.write_manifest()
    s07 = world.assess().checks[state.STATE_INDEX["S07"]]
    assert s07.holds is False
    assert [text for text in s07.missing if "not prepared" in text], s07.missing


def test_the_states_of_the_timeline_are_the_states_of_the_target_process(rehearsal):
    timeline = [(entry["id"], entry["name"]) for entry in rehearsal.timeline["states"]]
    assert timeline == PLAN_STATES
    assert PLAN_STATES == [(sid, name) for sid, name in state.STATES]


def test_q1_runs_on_exactly_the_staged_bytes(rehearsal):
    """The published files, their digests and the record agree with the staged bytes."""
    manifest = rehearsal.manifest_snapshot
    assert manifest["files"]["wheel"]["sha256"] == rehearsal.wheel
    assert manifest["files"]["sdist"]["sha256"] == rehearsal.sdist
    assert rehearsal.downloaded == {"wheel": rehearsal.wheel, "sdist": rehearsal.sdist}
    identity = manifest["identity"]
    assert identity["implementation_tree_sha256"] == identity["tagged_tree_sha256"]
    assert identity["source_commit"] is None and identity["version"] == VERSION
    record = json.loads(rehearsal.record_path.read_text(encoding="utf-8"))
    assert record["verdict"] == "passed"
    assert record["artifacts"]["wheel"]["sha256"] == rehearsal.wheel
    assert record["artifacts"]["sdist"]["sha256"] == rehearsal.sdist
    assert record["limitation"] == q1.LIMITATION
    assert all(entry["verdict"] == "passed" for entry in record["runs"].values())


def test_the_status_the_dry_run_would_post_is_the_status_the_gate_reads(rehearsal):
    """`post-status --dry-run` posts nothing, and names exactly the rehearsed status."""
    code, out, err = rehearsal.status_dry_run
    assert code == 0, out + err
    assert "would POST" in out and "nothing was posted" in out
    body = json.loads(out[out.index("{"):out.rindex("}") + 1])
    assert body["context"] == facts.STATUS_CONTEXT and body["state"] == "success"
    assert body["description"] == f"w={rehearsal.wheel} s={rehearsal.sdist}"
    assert len(body["description"]) <= gate.DESCRIPTION_LIMIT
    served = rehearsal.server.body(rehearsal.route("statuses"))
    assert served[0]["description"] == body["description"]
    assert served[0]["context"] == body["context"] and served[0]["state"] == body["state"]
    assert rehearsal.server.writes == []


def test_the_gate_of_the_pipeline_passes_on_the_rehearsed_qualification(rehearsal):
    """The two gate steps of release.yml, read as data and driven in the pipeline's order."""
    assert workflow_gate_environment("qualification-gate", "Wait for the recorded")[
        "WFC_RELEASE_STATUS_ACCOUNT"].strip().startswith("${{ vars.")
    argv, (code, out, err) = rehearsal.gate_wait
    assert argv[0] == "wait" and "--version" in argv
    assert code == 0, out + err
    assert "gate: pass (qualified)" in out
    assert rehearsal.wheel in out and rehearsal.sdist in out

    (code, out, err), upload, output = rehearsal.pre_upload
    assert code == 0, out + err
    assert sorted(path.name for path in upload.iterdir()) == sorted([WHEEL_NAME, SDIST_NAME])
    assert sha256((upload / WHEEL_NAME).read_bytes()) == rehearsal.wheel
    assert sha256((upload / SDIST_NAME).read_bytes()) == rehearsal.sdist
    assert "upload=true" in output.read_text(encoding="utf-8")
    assert TOKEN not in out + err
    assert rehearsal.server.writes == []


def _check_job_steps() -> list[dict]:
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return document["jobs"]["check"]["steps"]


def _make_targets(step: dict) -> list[str]:
    return re.findall(r"^\s*make\s+([A-Za-z][A-Za-z0-9_-]*)", str(step.get("run", "")), re.M)


def test_the_hosted_check_job_renders_and_catalogs_in_the_order_of_the_manifest():
    """Slice 3 of the single gate list: the render and catalog steps, read as data.

    The three gates the hosted job runs after the smoke are the manifest's
    pre-push gates in the manifest's own order, each exactly once through
    `make`, unconditionally, after the Asciidoctor install they depend on, and
    none of them is still exempt. Whether the hosted run passes is established
    only by a hosted run on `main`, never by this test.
    """
    manifest = gates.load_manifest(ROOT / gates.MANIFEST)
    steps = _check_job_steps()
    wanted = [name for name in gates.names(manifest, "pre_push")
              if name in ("docs-render", "doc-catalog", "doc-catalog-check")]
    assert wanted == ["docs-render", "doc-catalog", "doc-catalog-check"]

    positions = []
    for name in wanted:
        owners = [i for i, step in enumerate(steps) if name in _make_targets(step)]
        assert len(owners) == 1, f"`make {name}` must run in exactly one step: {owners}"
        step = steps[owners[0]]
        assert str(step["run"]).strip() == f"make {name}", step
        assert "if" not in step, f"`make {name}` must not be conditional: {step}"
        positions.append(owners[0])
    assert positions == sorted(positions) and len(set(positions)) == 3

    install = next(i for i, step in enumerate(steps)
                   if str(step.get("name", "")).startswith("Install Asciidoctor"))
    smoke = next(i for i, step in enumerate(steps)
                 if str(step.get("name", "")).startswith("Clean-environment install"))
    assert install < smoke < positions[0]
    # The catalog is generated, then read: nothing sits between the two steps.
    assert positions[2] == positions[1] + 1

    rendered = next(step for step in steps if "docs-render" in _make_targets(step))
    assert rendered["name"] == "Documentation renders strictly (G5)"
    assert not any("asciidoctor --safe-mode" in str(step.get("run", "")) for step in steps), (
        "the inline nine-document render is replaced by `make docs-render`")

    exempt = {(item["gate"], item["context"]) for item in manifest["exemptions"]}
    assert not exempt & {(name, "pipeline") for name in wanted}
    assert {name for name, _ in exempt} == {"test", "build"}
    assert gates.check(ROOT) == []


def test_the_checked_artifact_is_the_published_artifact(rehearsal):
    """The pipeline's `sha256sum -c` step, rehearsed over the same dist/ the gate read."""
    listed = {}
    for line in (rehearsal.dist / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        digest, name = line.split()
        listed[name] = digest
    assert listed == {WHEEL_NAME: rehearsal.wheel, SDIST_NAME: rehearsal.sdist}
    for name, digest in listed.items():
        assert sha256((rehearsal.dist / name).read_bytes()) == digest
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for job in ("qualification-gate", "publish-pypi"):
        runs = [str(step.get("run", "")) for step in document["jobs"][job]["steps"]]
        assert any("sha256sum -c SHA256SUMS.txt" in run for run in runs), job


def test_the_approval_notice_is_sent_once_at_s11_and_asks_nothing(rehearsal, tmp_path):
    """The notice names the gates, both Runs, the digests and where to approve."""
    world = cheap_world(tmp_path / "notice", "S11")
    try:
        code, out, _ = world.inspect("notice")
        assert code == 0, out
        for needle in ("the approval is pending", VERSION, TAG, world.release_commit,
                       "G7 (Q1 consumer smoke qualification", "consumer smoke only",
                       world.wheel, world.sdist, "qualification-gate passed.",
                       "No reply in chat is expected."):
            assert needle in out, needle
        assert "G1: success" in out and "G9: success" in out
        # sent once: the ledger records it and the notice is then refused
        world.ledger.setdefault("notice", {})["approval_sent"] = True
        world.write_ledger()
        code, out, err = world.inspect("notice")
        assert code == 3 and "sent" in err
        code, out, _ = world.inspect("notice", "--kind", "gates")
        assert code == 0 and "G7: record verdict passed" in out
    finally:
        world.close()


def test_the_closure_verifies_records_and_cleans_up_only_its_own_resources(rehearsal):
    """S14 to S16: the verification passes, the record task is written, cleanup is bounded."""
    code, out, err = rehearsal.verification
    assert code == 0, out + err
    report = json.loads(out)
    assert report["status"] == "passed"
    assert {check["id"] for check in report["checks"]} >= {"V01", "V02", "V03", "V04", "V08"}
    assert all(check["status"] == "passed" for check in report["checks"])

    code, out, err = rehearsal.record_task_result
    assert code == 0, out + err
    text = rehearsal.record_task.read_text(encoding="utf-8")
    assert str(rehearsal.tmp) not in text and str(Path.home()) not in text
    assert VERSION in text and rehearsal.wheel in text

    # The seam of defect D-3: the task names the chapter with the dashed version, the
    # walk created exactly that name, and it satisfies `s15`
    # (`test_s15_accepts_the_chapter_the_record_task_names` drives it on its own).
    assert f"docs/cold_storage/project_history/{VERSION}/{CHAPTER}" in text
    assert rehearsal.task_chapter == CHAPTER
    assert rehearsal.chapter_created == CHAPTER

    removed = json.loads(rehearsal.cleanup_executed[1])["removed"]
    assert rehearsal.cleanup_executed[0] == 0
    assert q1.FILES_DIR in removed and "consumers" in removed
    assert not (rehearsal.q1_root / q1.FILES_DIR).exists()
    assert rehearsal.q1_evidence.is_dir() and (rehearsal.q1_evidence / "archive").is_dir()
    assert rehearsal.release_evidence.is_dir() and rehearsal.record_path.is_file()
    assert rehearsal.manifest_path.is_file()


def test_s15_accepts_the_chapter_the_record_task_names(world_at):
    """S15 with the chapter name `record-task` really emits: defect D-3 of the record.

    The release-record Commission is told to write
    ``30-the-release-of-0-1-0b9.adoc`` (the dashed form of the version, as every chapter
    of the project history uses), and the `s15` matcher accepts that name. That ``CHAPTER``
    really is the name ``@@CHAPTER@@`` carries is asserted on the happy path, against the
    generated task itself
    (`test_the_closure_verifies_records_and_cleans_up_only_its_own_resources`); here the
    chapter is created under the name the task read back names, nothing else.
    """
    world = world_at("S14")
    world.record_release()
    world.apply("S15")
    assert world.task_chapter == world.chapter_created == CHAPTER
    on_main = git(world.repo, "ls-tree", "--name-only", "refs/heads/main",
                  f"docs/cold_storage/project_history/{VERSION}/").splitlines()
    assert [name.rsplit("/", 1)[-1] for name in on_main] == [CHAPTER]

    assessment = world.assess()
    check = assessment.checks[state.STATE_INDEX["S15"]]
    assert check.holds is True, check.missing
    assert any(CHAPTER in line for line in check.evidence)
    assert assessment.state_index >= state.STATE_INDEX["S15"], assessment.state


def test_the_manifest_resources_are_all_gone_at_s16(rehearsal):
    """The S16 resource check, which the D-1 workaround leaves out of the chain."""
    check = rehearsal.assess(manifest=True).checks[state.STATE_INDEX["S16"]]
    assert check.holds is True, check.missing
    assert check.findings == []


def test_the_rehearsal_never_wrote_to_the_remote_and_never_left_its_own_directories(
        rehearsal, throwaway_home):
    """No method but GET reached the fixture; every resource lies inside the rehearsal."""
    assert rehearsal.server.writes == []
    assert {method for method, _ in rehearsal.server.observed} == {"GET"}
    inside = rehearsal.tmp.resolve()
    for path in (rehearsal.repo, rehearsal.origin, rehearsal.q1_root, rehearsal.q1_evidence,
                 rehearsal.release_evidence, rehearsal.ledger_dir, rehearsal.dist,
                 rehearsal.record_path, rehearsal.manifest_path, rehearsal.record_task):
        assert path.resolve().is_relative_to(inside), path
    assert Path(os.environ["HOME"]).resolve() == throwaway_home.resolve()
    # the two pushes of the release order reached nothing but the throwaway bare repository
    remote_refs = git(rehearsal.origin, "for-each-ref", "--format=%(refname)").splitlines()
    assert sorted(remote_refs) == ["refs/heads/main", f"refs/tags/{TAG}"]
    assert git(rehearsal.repo, "remote", "get-url", "origin") == str(rehearsal.origin)


def test_the_release_is_reported_complete_only_at_s16(rehearsal):
    last = rehearsal.observations[-1]
    assert last["state"] == "S16" and last["state_name"] == "closed"
    assert last["next"]["action"] == "none"
    for entry in rehearsal.observations[:-1]:
        assert entry["next"]["action"] != "none"


# ====================================================== resume and never-repeat

def test_an_interrupted_process_resumes_to_the_same_state_without_repeating_anything(world_at):
    """The three interruption points of the injection list: no second Run, upload or status."""
    during_q1 = world_at("S07")
    first = during_q1.assess()
    again = during_q1.assess()
    assert (first.state[0], again.state[0]) == ("S07", "S07")
    assert again.halts == []
    assert again.next_action["action"] == "run_q1"

    during_gate = world_at("S10")
    assert during_gate.assess().state[0] == "S10"
    assert during_gate.assess().next_action["action"] == "wait_gate"
    assert "rerun_publish_testpypi" in during_gate.assess().forbidden
    code, out, _ = during_gate.inspect("next", "--check", "post_success_status")
    assert code == 0 and "allowed" in out

    after_upload = world_at("S12")
    assessment = after_upload.assess()
    assert assessment.state[0] == "S12" and assessment.halts == []
    assert "rerun_publish_pypi" in assessment.forbidden
    code, out, _ = after_upload.inspect("next", "--check", "rerun_publish_pypi")
    assert code == 3 and "forbidden" in out


def test_a_q1_run_that_exists_is_never_launched_a_second_time(world_at, rehearsal):
    """Its archive is the evidence; a second launch is forbidden, not merely discouraged."""
    world = world_at("S09")
    assessment = world.assess()
    assert "launch_q1_run" in assessment.forbidden
    code, out, _ = world.inspect("next", "--check", "launch_q1_run")
    assert code == 3 and state.NEVER_REPEAT["launch_q1_run"] in out
    # the same holds for the real Runs of the rehearsal, whose checkouts cleanup removed
    assert "launch_q1_run" in rehearsal.assess().forbidden


def test_wait_reaches_the_next_state_by_polling_and_stops_at_a_halt(world_at):
    """`wait --until` polls at a bounded interval; it never asks and never writes."""
    world = world_at("S05")
    polls: list[int] = []

    def sleeping(seconds: float) -> None:
        polls.append(seconds)
        world.apply("S06")

    reader = facts.Reader(world.fetcher(), token=TOKEN, repository=REPOSITORY,
                          sleep=lambda seconds: None)
    parsed = state.build_parser().parse_args(world.state_arguments("inspect"))
    config = state.config_from(parsed)
    code, assessment = state.wait_for(config, reader, state.STATE_INDEX["S06"], interval=1,
                                      timeout=600, sleep=sleeping, clock=lambda: 0.0,
                                      run=world.runner(), emit=lambda text: None)
    assert code == 0 and assessment.state[0] == "S06"
    assert polls and all(poll >= state.MIN_INTERVAL for poll in polls)

    halting = world_at("S06")
    halting.edit("jobs_tag", job_update("check", status="completed", conclusion="failure"))
    reader = facts.Reader(halting.fetcher(), token=TOKEN, repository=REPOSITORY,
                          sleep=lambda seconds: None)
    code, assessment = state.wait_for(config, reader, state.STATE_INDEX["S13"], interval=1,
                                      timeout=600, sleep=lambda seconds: None,
                                      clock=lambda: 0.0, run=halting.runner(),
                                      emit=lambda text: None)
    assert code == state.EXIT_HALT and assessment.halts


# ============================================================= fault injection

class Worlds(NamedTuple):
    """The worlds a fault case may draw on."""

    at: Callable[..., World]
    rehearsal: World
    q1_refused: World
    q1_not_accepting: World


def halt_ids(assessment) -> set:
    return {halt["id"] for halt in assessment.halts}


def assert_halt_report(assessment, halt_id: str, fragment: str) -> dict:
    """A halt carries every report field of the target process, and names its evidence."""
    assert halt_id in halt_ids(assessment), (assessment.state, assessment.halts)
    halt = next(h for h in assessment.halts if h["id"] == halt_id)
    klass, decision, whom, recovery = state.HALTS[halt_id]
    assert halt["class"] == klass
    assert halt["state_reached"]
    assert halt["failing_evidence"]
    for item in halt["failing_evidence"]:
        assert item["evidence"] and item["expected"] and item["observed"]
    assert fragment in json.dumps(halt["failing_evidence"]), halt["failing_evidence"]
    assert set(halt["spent"]) == {"tag", "testpypi_version", "pypi_version"}
    assert isinstance(halt["intact"], list) and isinstance(halt["held_resources"], list)
    assert halt["recovery_row"] == (state.RECOVERY_ROWS[recovery] if recovery else None)
    assert halt["needed"] == {"decision": decision, "from": whom}
    # a halt stops every step that could spend or publish; nothing is repeated
    assert assessment.next_action["action"] == "report_halt"
    assert assessment.next_action["action"] not in assessment.forbidden
    return halt


def assert_gate_refusal(result, row: str, *, upload: Path) -> None:
    """The CI-side halt: the gate refuses by name and stages nothing for an upload."""
    code, out, err = result
    assert code == 1, out + err
    assert f"gate: fail ({row})" in out, out
    assert not upload.exists() or list(upload.iterdir()) == []
    assert TOKEN not in out + err


# -- the cases, one per row of the plan's fault-injection list ----------------

def fault_staged_wheel_replaced(w: Worlds) -> str:
    """A staged wheel that is not the build the index advertises: H-07, nothing launched."""
    world = w.at("S06")
    other = world.wheel_bytes + b"\n# another build\n"
    world.server.serve(f"/files/testpypi/{WHEEL_NAME}", other)
    root = world.tmp / "q1-refused"
    code, out, err = capture(lambda: q1.main(
        ["fetch", "--profile", str(world.q1_profile()), "--version", VERSION,
         "--root", str(root), "--index-url", f"{world.server.base}/testpypi"],
        world.q1_context()))
    assert code == 1 and "digest_mismatch" in err, out + err
    assert not (root / q1.FILES_DIR / WHEEL_NAME).exists()
    world.prepare_q1()
    world.manifest["files"]["wheel"]["sha256"] = sha256(other)
    (world.q1_root / q1.FILES_DIR / WHEEL_NAME).write_bytes(other)
    world.write_manifest()
    assessment = world.assess()
    assert_halt_report(assessment, "H-07", "wheel")
    # nothing was launched: no Run in the manifest and no archive in the Q1 evidence
    assert "runs" not in json.loads(world.manifest_path.read_text(encoding="utf-8"))
    assert not (world.q1_evidence / "archive").exists()
    assert assessment.spent["tag"] == f"{TAG} pushed"
    return "H-07"


def fault_installed_tree_differs(w: Worlds) -> str:
    """The installed tree is not the tagged source: H-08, both digests named."""
    world = w.at("S07")
    world.manifest["identity"]["implementation_tree_sha256"] = "c" * 64
    world.write_manifest()
    halt = assert_halt_report(world.assess(), "H-08", "implementation_tree_sha256")
    observed = json.dumps(halt["failing_evidence"])
    assert "c" * 12 in observed and world.tree[:12] in observed
    return "H-08"


def fault_testpypi_third_file(w: Worlds) -> str:
    """TestPyPI lists a third file: H-07, the file list named; the fetch refuses."""
    world = w.at("S06")
    extra = {"filename": f"workflow_coordinator-{VERSION}.zip", "packagetype": "bdist_dumb",
             "url": f"{world.server.base}/files/testpypi/{WHEEL_NAME}",
             "digests": {"sha256": "e" * 64}}
    world.edit("testpypi", lambda data: data["urls"].append(extra))
    code, out, err = capture(lambda: q1.main(
        ["fetch", "--profile", str(world.q1_profile()), "--version", VERSION,
         "--root", str(world.tmp / "q1-third"),
         "--index-url", f"{world.server.base}/testpypi"], world.q1_context()))
    assert code == 1, out + err
    assert_halt_report(world.assess(), "H-07", ".zip")
    return "H-07"


def fault_remote_tag_peels_elsewhere(w: Worlds) -> str:
    """The remote tag peels to another commit: H-06, and no re-tag is proposed."""
    world = w.at("S05")
    git(world.repo, "commit", "-q", "--allow-empty", "-m", "another commit")
    other = git(world.repo, "rev-parse", "HEAD")
    git(world.repo, "tag", "-f", "-a", TAG, "-m", "a tag of another commit", other)
    git(world.repo, "push", "-q", "--force", "origin", TAG)
    git(world.repo, "reset", "-q", "--hard", world.release_commit)
    world._serve_advertisement()
    assessment = world.assess()
    assert_halt_report(assessment, "H-06", other[:12])
    assert "push_tag" in assessment.forbidden and "create_tag" in assessment.forbidden
    assert assessment.next_action["action"] == "report_halt"
    return "H-06"


def fault_model_probe_fails(w: Worlds) -> str:
    """A model of the profile does not answer: H-03 at S02, before the tag."""
    world = w.at("S02")
    code, out, err = capture(lambda: q1.main(
        ["probe", "--profile", str(world.q1_profile()),
         "--codex", str(world.provider_executable(answers=False))], world.q1_context()))
    assert code == 1, out + err
    assert "probe refused" in out and MODEL in out
    world.ledger["preflight"]["probe"] = {"status": "failed", "failed": [f"model {MODEL}"]}
    world.write_ledger()
    assessment = world.assess()
    assert_halt_report(assessment, "H-03", MODEL)
    assert assessment.spent == {"tag": "not pushed", "testpypi_version": "not uploaded",
                                "pypi_version": "not uploaded"}
    return "H-03"


def fault_q1_refused_probe(w: Worlds) -> str:
    """Q1-A stops `refused_probe`: H-09, verdict `not_run`, and no `success` posted."""
    world = w.q1_refused
    record = json.loads(world.record_path.read_text(encoding="utf-8"))
    assert record["runs"]["A"]["exit_code"] == EXIT_CODES["refused_probe"]
    assert record["runs"]["A"]["run_id"] is None
    assert record["runs"]["A"]["verdict"] == "not_run"
    assert record["runs"]["B"]["verdict"] == "passed"
    assert record["verdict"] == "not_run"
    assert_halt_report(world.assess(), "H-09", "not_run")
    code, out, err = capture(lambda: q1.main(
        ["post-status", "--root", str(world.q1_root), "--state", "success",
         "--status-account", ACCOUNT, "--github-repo", REPOSITORY,
         "--api-url", f"{world.server.base}/api",
         "--release-evidence-repository", str(world.release_evidence),
         "--profile", str(world.q1_profile()), "--dry-run"], world.q1_context()))
    assert code == 1 and "record_not_passed" in err, out + err
    assert "H-09" in err
    assert world.server.body(world.route("statuses")) == []
    assert world.server.writes == []
    return "H-09"


def fault_review_not_accepting(w: Worlds) -> str:
    """Q1-B's review does not accept and a blocking Finding is open: verdict `failed`.

    The plan's row expects H-10. The Run stops `awaiting_human` on the blocking Finding;
    the archive that holds the review outcome shows it, so the inspector names H-10 (the
    blocking Finding) and H-11 (the record's verdict), not H-09 (defect D-2 of the
    rehearsal record, fixed). The archive evidence H-10 is built on is checked here, and
    `test_a_non_accepting_review_in_the_archive_is_h_10` shows the reading itself works.
    """
    world = w.q1_not_accepting
    record = json.loads(world.record_path.read_text(encoding="utf-8"))
    assert record["runs"]["A"]["verdict"] == "passed"
    assert record["runs"]["B"]["verdict"] == "failed"
    assert record["verdict"] == "failed"
    failed = {check["id"] for check in record["runs"]["B"]["checks"] if not check["ok"]}
    assert {"1a", "6e", "6f"} <= failed, failed
    archive = facts.read_archive(world.q1_evidence, record["runs"]["B"]["run_id"],
                                 facts.default_run)
    assert archive.ok and archive.value["review_accepted"] is False
    assert archive.value["findings_open"] is True
    assessment = world.assess()
    assert halt_ids(assessment) == {"H-10", "H-11"}
    halt = assert_halt_report(assessment, "H-10", "awaiting_human")
    assert halt["class"] == "blocking finding"
    assert_halt_report(assessment, "H-11", "verdict failed")
    return "H-10"


def fault_verifier_file_outside_scope(w: Worlds) -> str:
    """A file outside the scope fails the post-run verification: H-11, the check named."""
    world = w.q1_not_accepting
    manifest = json.loads(world.manifest_path.read_text(encoding="utf-8"))
    checkout = world.q1_root / manifest["variants"]["A"]["checkout"]
    head = git(checkout, "rev-parse", "HEAD")
    (checkout / "outside-the-scope.txt").write_text("not in the scope\n", encoding="utf-8")
    git(checkout, "add", "-A")
    git(checkout, "commit", "-q", "-m", "a file outside the scope")
    try:
        code, out, err = capture(lambda: q1.main(
            ["verify", "--root", str(world.q1_root), "--json"], world.q1_context()))
        assert code == 3, out + err
        report = json.loads(out)
        assert report["runs"]["A"]["verdict"] == "failed"
        failed = {check["id"] for check in report["runs"]["A"]["checks"] if not check["ok"]}
        assert {"5", "6h"} <= failed, failed
    finally:
        git(checkout, "reset", "-q", "--hard", head)
        git(checkout, "clean", "-qfd")
    halting = w.at("S09")
    halting._synthetic_record(verdict="failed", A="failed")
    halt = assert_halt_report(halting.assess(), "H-11", "verdict failed")
    assert halt["needed"]["from"] == "maintainer"
    return "H-11"


def fault_stale_status_digests(w: Worlds) -> str:
    """A `success` for the digests of an earlier build: the gate fails at once (H-13)."""
    world = w.at("S10")
    world.edit("statuses", lambda data: data[0].update(
        description=f"w={'c' * 64} s={'d' * 64}"))
    code, out, err = world.run_gate(["wait", "--version", VERSION])
    assert code == 1 and "gate: fail (digest_mismatch)" in out, out + err
    assert world.clock.slept == []
    world.gate_job("failure")
    assert_halt_report(world.assess(), "H-13", "stale record")
    return "H-13"


def fault_foreign_status(w: Worlds) -> str:
    """A status by a foreign account: the gate fails at once (H-13)."""
    world = w.at("S10")
    world.edit("statuses", lambda data: data.insert(0, dict(
        data[0], id=5002, created_at="2026-12-18T10:40:00Z",
        creator={"login": "an-intruder", "type": "User"})))
    code, out, err = world.run_gate(["wait", "--version", VERSION])
    assert code == 1 and "gate: fail (foreign_writer)" in out, out + err
    assert world.clock.slept == []
    assert_halt_report(world.assess(), "H-13", "foreign creator")
    return "H-13"


def fault_status_flips_to_failure(w: Worlds) -> str:
    """The status flips to `failure` after the gate passed: the pre-upload check refuses."""
    world = w.at("S11")
    assert world.gate_wait[1][0] == 0, "the gate passed before the status changed"
    world.approve()
    upload = world.tmp / "upload-after-failure"
    argv = world.pre_upload_argv(upload)
    assert world.run_gate(argv)[0] == 0
    shutil.rmtree(upload)
    world.edit("statuses", lambda data: data.insert(0, dict(
        data[0], id=5003, state="failure", description="abandoned",
        created_at="2026-12-18T10:50:00Z")))
    assert_gate_refusal(world.run_gate(argv), "final_failure", upload=upload)
    world.edit("jobs_tag", job_update("publish-pypi", status="completed", conclusion="failure"))
    halt = assert_halt_report(world.assess(), "H-14", "nothing uploaded")
    assert halt["spent"]["pypi_version"] == "not uploaded"
    return "H-14"


def fault_no_approval_entry(w: Worlds) -> str:
    """`publish-pypi` runs without an approved review: refused; an approval is never inferred."""
    world = w.at("S11")
    world.edit("jobs_tag", job_update("publish-pypi", status="in_progress", conclusion=None))
    upload = world.tmp / "upload-without-approval"
    argv = world.pre_upload_argv(upload)
    code, out, err = world.run_gate(argv)
    assert_gate_refusal((code, out, err), "approval_absent", upload=upload)
    assert "never inferred" in out
    halt = assert_halt_report(world.assess(), "H-14", "no approval entry")
    assert halt["class"] == "identity mismatch / stale record"
    assert "infer_approval" in world.assess().forbidden
    return "H-14"


def fault_pypi_holds_an_identical_file(w: Worlds) -> str:
    """PyPI already holds an identical file: no halt and no upload attempt for it."""
    world = w.at("S12")
    world.replace("pypi", lambda data: {**data, "urls": [data["urls"][0]]})
    upload = world.tmp / "upload-partial"
    argv = world.pre_upload_argv(upload)
    output = world.tmp / "partial-output.txt"
    code, out, err = world.run_gate(
        argv, environ=world.gate_environment(GITHUB_OUTPUT=str(output)))
    assert code == 0, out + err
    assert [path.name for path in upload.iterdir()] == [SDIST_NAME]
    assert "already on PyPI with the same SHA-256" in out and WHEEL_NAME in out
    assert "upload=true" in output.read_text(encoding="utf-8")

    world.apply("S12")  # both files again
    whole = world.tmp / "upload-none"
    code, out, err = world.run_gate(world.pre_upload_argv(whole))
    assert code == 0 and "gate: pass (nothing_to_upload)" in out, out + err
    assert list(whole.iterdir()) == []
    assert world.assess().halts == []
    return "none"


def fault_pypi_holds_a_different_file(w: Worlds) -> str:
    """PyPI holds a different file of the same name: refused before any upload (H-14)."""
    world = w.at("S11")
    world.approve()
    world.apply("S12")
    world.edit("pypi", lambda data: data["urls"][0]["digests"].update(sha256="f" * 64))
    upload = world.tmp / "upload-different"
    assert_gate_refusal(world.run_gate(world.pre_upload_argv(upload)), "pypi_different_file",
                        upload=upload)
    # the inspector reads the same contradiction from PyPI's own listing
    assert "H-16" in halt_ids(world.assess())
    return "H-14"


def fault_published_digest_differs(w: Worlds) -> str:
    """A published digest differs from the record: H-16, and the yank decision is named."""
    world = w.at("S13")
    world.edit("pypi", lambda data: data["urls"][0]["digests"].update(sha256="f" * 64))
    halt = assert_halt_report(world.assess(), "H-16", "wheel sha256")
    assert "yank" in halt["needed"]["decision"]
    assert halt["recovery_row"] == state.RECOVERY_ROWS["wrong_content"]
    code, out, err = world.run_closure(
        "verify-published", "--version", VERSION, "--root", str(world.q1_root),
        "--record", str(world.record_path), *world.closure_common(),
        "--window", "600", "--interval", "30", "--json")
    assert code == 3, out + err
    report = json.loads(out)
    assert report["status"] == "failed"
    assert any(check["status"] == "failed" for check in report["checks"])
    return "H-16"


def fault_propagation_slower_than_the_window(w: Worlds) -> str:
    """The index does not catch up inside the window: retried, then H-17."""
    world = w.at("S13")
    world.server.serve(world.route("pypi"), {"message": "Not Found"}, status=404)
    code, out, err = world.run_closure(
        "verify-published", "--version", VERSION, "--root", str(world.q1_root),
        "--record", str(world.record_path), *world.closure_common(),
        "--window", "120", "--interval", "30", "--json")
    assert code == 3, out + err
    report = json.loads(out)
    assert report["status"] == "exhausted"
    assert world.clock.slept, "the window is retried before it is given up"
    world.ledger.setdefault("closure", {})["verification"] = {"status": "exhausted"}
    world.write_ledger()
    assert_halt_report(world.assess(), "H-17", "retry window")
    return "H-17"


def fault_record_run_stops(w: Worlds) -> str:
    """The release-record Run stops: H-18, and the successor path is named."""
    world = w.at("S14")
    checkout = world.q1_root / "consumers" / "record"
    checkout.mkdir(parents=True, exist_ok=True)
    fake_wfc = world.q1_root / "venv" / "bin"
    fake_wfc.mkdir(parents=True, exist_ok=True)
    script = fake_wfc / "wfc"
    script.write_text(f"#!{sys.executable}\n"
                      "print('CLASSIFICATION: awaiting_human_budget')\n"
                      "print('RUN STATUS: stopped')\n"
                      "print('RUN ID: RUN-record01')\n"
                      "print('MESSAGE: the Hop budget is exhausted')\n", encoding="utf-8")
    script.chmod(0o755)
    world.ledger.setdefault("closure", {})["record_run"] = {
        "checkout": "consumers/record", "run_id": "RUN-record01", "integrated_commit": None}
    world.write_ledger()
    halt = assert_halt_report(world.assess(), "H-18", "awaiting_human_budget")
    assert "successor" in halt["needed"]["decision"]
    return "H-18"


def fault_cleanup_touches_the_release_evidence(w: Worlds) -> str:
    """Cleanup asked to remove the release evidence repository: H-19, refused."""
    world = w.at("S15")
    before = sorted(path.name for path in world.release_evidence.iterdir())
    code, out, err = world.run_closure(
        "cleanup", "--root", str(world.q1_root), "--only", str(world.release_evidence),
        "--execute", "--json")
    assert code == 3, out + err
    assert "H-19" in out + err
    assert sorted(path.name for path in world.release_evidence.iterdir()) == before
    assert world.q1_evidence.is_dir() and (world.q1_evidence / "archive").is_dir()
    assert (world.q1_root / q1.FILES_DIR).is_dir(), "nothing is removed when one entry refuses"
    return "H-19"


def fault_two_tag_runs(w: Worlds) -> str:
    """Two runs for the same tag: H-20, the unexpected state."""
    world = w.at("S06")
    world.edit("runs", lambda data: data["workflow_runs"].append(
        dict(data["workflow_runs"][1], id=SECOND_TAG_RUN)))
    world.server.serve(
        world.render(f"/api/repos/{REPOSITORY}/actions/runs/{SECOND_TAG_RUN}/jobs"),
        world.server.body(world.route("jobs_tag")))
    assert_halt_report(world.assess(), "H-20", "2 tag runs")
    return "H-20"


FAULT_CASES = {
    "Staged wheel replaced by a different build (identity mismatch)":
        fault_staged_wheel_replaced,
    "Installed tree digest differs from the tagged source (identity mismatch)":
        fault_installed_tree_differs,
    "TestPyPI lists a third file (unexpected state)": fault_testpypi_third_file,
    "Remote tag peels to another commit (identity mismatch)": fault_remote_tag_peels_elsewhere,
    "Q1-B's model probe fails (missing evidence)": fault_model_probe_fails,
    "Q1-A stops `refused_probe` (missing evidence)": fault_q1_refused_probe,
    "Q1-B review not accepting, blocking Finding open (blocking finding)":
        fault_review_not_accepting,
    "Post-run verifier: file outside scope (missing evidence)":
        fault_verifier_file_outside_scope,
    "Process killed during Q1, during the gate wait, after the PyPI upload "
    "(interrupted process)": None,
    "Status `success` with old digests from an earlier build (stale record)":
        fault_stale_status_digests,
    "Status by a foreign account (trust)": fault_foreign_status,
    "Status flips to `failure` after the gate passed (stale record)":
        fault_status_flips_to_failure,
    "No approval entry although the job runs (approval inferred)": fault_no_approval_entry,
    "PyPI already holds an identical file (re-run)": fault_pypi_holds_an_identical_file,
    "PyPI holds a different file of the same name": fault_pypi_holds_a_different_file,
    "PyPI digest differs from the record after publication": fault_published_digest_differs,
    "Index propagation slower than the window": fault_propagation_slower_than_the_window,
    "Release-record Run stops on budget": fault_record_run_stops,
    "Cleanup asked to remove the release evidence repository":
        fault_cleanup_touches_the_release_evidence,
    "Two tag runs for the same tag (unexpected state)": fault_two_tag_runs,
}

# The interruption row is rehearsed by its own test (resume, never-repeat), which
# needs the three points of one timeline rather than one injected fault.
INTERRUPTION_ROW = ("Process killed during Q1, during the gate wait, after the PyPI upload "
                    "(interrupted process)")

@pytest.mark.parametrize("row", [pytest.param(r, id=r["fault"][:48]) for r in FAULT_ROWS
                                 if r["fault"] != INTERRUPTION_ROW])
def test_every_injected_fault_ends_in_its_named_halt(row, world_at, rehearsal, q1_refused,
                                                     q1_not_accepting):
    case = FAULT_CASES[row["fault"]]
    observed = case(Worlds(world_at, rehearsal, q1_refused, q1_not_accepting))
    assert observed == row["halt"], (row, observed)


def test_a_non_accepting_review_in_the_archive_is_h_10(world_at):
    """The H-10 reading itself works: the inspector does not trust the record over the archive."""
    world = world_at("S09", B={
        "hops": [{"role": "independent_reviewer", "applied_route": "correction",
                  "outcome": "changes_required"}],
        "findings": [{"finding_id": "F-1", "state": "open", "blocking": True}]})
    halt = assert_halt_report(world.assess(), "H-10", "review accepted: False")
    assert halt["class"] == "blocking finding"
    assert "never worked around" in halt["needed"]["decision"]


def test_the_injection_list_of_the_plan_is_rehearsed_completely():
    """Every row of the plan's list has a case here, and no case invents a row."""
    assert FAULT_ROWS, "the plan's fault-injection list was not found"
    assert set(FAULT_CASES) == {row["fault"] for row in FAULT_ROWS}
    assert FAULT_CASES[INTERRUPTION_ROW] is None
    assert all(case is not None for fault, case in FAULT_CASES.items()
               if fault != INTERRUPTION_ROW)


def test_the_interruption_row_is_rehearsed_by_the_resume_test():
    row = next(r for r in FAULT_ROWS if r["fault"] == INTERRUPTION_ROW)
    assert row["halt"] == "none"
    assert "Resume reaches the same state" in row["observation"]
