#!/usr/bin/env python3
"""Q1 preparation, execution, verification, record and status post of the release qualification.

Q1 is the consumer smoke qualification of a release: two minimal WFC Runs, one
per provider adapter (variants A and B), on exactly the files the tag run
published on TestPyPI. This tool makes the preparation, the execution, the
read-only post-run verification and the qualification record of both Runs
versioned, derived and drift-free (RPS-WI-02, RPS-WI-03). It changes nothing
outside the directories it is told to create; `probe`, `fetch` and `prepare`
never start a Run.

Subcommands (offline except where the index or a provider is named):

  probe    Check the Q1 prerequisites before a tag is spent: the provider CLIs,
           the absence of Git clean/process filters, the state directory of
           the Codex session, and one minimal call per model of the profile.
           It reads the profile only; it creates nothing. Usable on the local
           build before the tag (add --wfc to also read that build's identity).
           With --token-file PATH it also checks the ES-7 token file (the
           checks of scripts/wfc_release_credential.py) and, read-only through
           scripts/wfc_release_facts.py, the external G7 prerequisites: the
           token's login (GET /user), its expiry as GitHub reports it, a read
           of the commit statuses of main, the repository variable
           WFC_RELEASE_STATUS_ACCOUNT equal to that login, and the `pypi`
           environment's required-reviewer rule (the last two with the
           optional read token of --read-token-env). Each is ok, REFUSED or
           UNREAD; an UNREAD item is never satisfied and fails the probe unless
           it is one the release order's settings sentence may carry and
           --settings-confirmed says the order carries it.
  fetch    Read the index JSON of the version (TestPyPI by default), require
           exactly one wheel and one sdist, download both, verify each SHA-256
           against the index digest and against --expect-sha256 when given,
           and keep them under ROOT/files.
  prepare  fetch (or re-verify), install the wheel with --no-deps into a fresh
           venv and its dependencies from the offline bundle, compare
           `wfc --version --json` with the tag version, a null source_commit
           and the implementation_tree_sha256 computed from the tagged commit,
           create one disposable consumer per variant with the demo kit
           (examples/consumer-demo/make_workspace.py) whose Evidence
           repository is one persistent repository outside ROOT, write only
           default_execution and phase_execution from the profile into the
           configuration `wfc init` produced, prepare a fresh checkout per Run
           with `wfc prepare-checkout`, emit each Consumer Request with
           `wfc request`, and require `wfc plan` and the baseline check to pass.
  launch   Run the two prepared Runs as one order, Q1-A and then Q1-B, always
           both (each is reported separately and one never replaces the other):
           `wfc run --yes` of the venv's `wfc` on each checkout, `--yes` being
           the release order that the request names as its authority_source.
           A variant already launched is never launched again; the outcome of
           each launch is written to ROOT/q1-manifest.json and ROOT/logs.
  verify   Read-only. Check each Run after its launch by the six post-run
           checks of P3 (terminal state, the target as a regular file and
           blob, its exact first line, one adding commit, nothing outside the
           scope, the archive) from the checkout, the archive files of the
           Q1 Evidence repository and `wfc report --json`; never from the text
           of `wfc status`. It writes nothing. Prints each check and one
           verdict per Run (`passed`, `failed`, `not_run`) and the overall
           verdict; `--json` prints that report as canonical JSON.
  record   Verify as above, then write the qualification record as canonical
           JSON (no timestamp, no absolute path) and commit it in the release
           evidence repository (--release-evidence-repository), a repository
           this tool owns, created once and never WFC's Evidence repository.
           The same facts always give the same bytes; a committed record that
           differs is never overwritten. The record is written for every
           verdict; only `passed` for both Runs is `passed` overall.
  run      launch, then record, in that order, for the whole order.
  post-status
           Post the qualification status on the tagged commit of the root
           (binding O2, RPS-WI-05): context `wfc/release-qualification`, the
           target URL the TestPyPI page of the version, and --state
             pending  at the start of Q1;
             success  only if the release evidence repository holds a
                      committed record with verdict `passed` for this tag
                      whose wheel and sdist SHA-256 equal those of the
                      manifest and of the files under ROOT/files; the
                      description is `w=<wheel SHA-256> s=<sdist SHA-256>`;
             failure  only with --abandoned, after the maintainer abandoned
                      the version; it is final for the commit.
           It reads the statuses of the commit first and never posts
           `success` or `pending` after a `failure` or `error`, never a second
           `success`, and never a `pending` after a `success`; a status
           already posted is not posted again. The token (statuses read and
           write, MR-3) is read either from the token file of --token-file,
           which the tool checks and reads itself (an unsafe file is a named
           `token_file_*` refusal), or from the environment variable named by
           --token-env (default WFC_RELEASE_STATUS_TOKEN), never both; it is
           sent only to the GitHub API, never printed and masked in every
           error text. --dry-run prints the call it would make and posts
           nothing. Nothing else is written; the Operator records the outcome
           in the release ledger.

The ES-7 token is read only by `probe` and `post-status`, the Operator's own
steps; it is never handed to a Hop: the subprocesses of every command get an
environment without WFC_RELEASE_STATUS_TOKEN and WFC_RELEASE_GITHUB_READ_TOKEN.

A missing result is never a pass: a Run that did not start is `not_run`, a Run
that stopped, was not accepted or fails one check is `failed`, and the overall
verdict is `passed` only if both Runs are `passed`. Q1 is a technical consumer
smoke only, never a bugfix qualification; the record states that.

Everything the tool creates is listed in ROOT/q1-manifest.json *before* it is
created, so a refusal leaves only listed resources. The tool removes nothing.
Every provider adapter, model and reasoning level comes from the profile
(scripts/wfc_release_q1_profile.yaml); the tool never substitutes one.

Exit status: 0 success (for launch, verify, record and run: both Runs passed;
for post-status: posted, already posted, or the dry run printed), 1 a named
refusal (`refused (CODE): detail` on stderr), 2 a usage error, 3 a
halt: a Run is not `passed` (the report names the verdicts and the failed
checks; nothing is repaired, retried or posted). Requires PyYAML (a dependency
of WFC itself) and Git.

Drivers of the installed `wfc` CLI (Front Door docs-sync, RPS-R66): `--version
--json`, `init` (through the kit), `prepare-checkout`, `request`, `plan`, `run
--yes` and `report --json`.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import email
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import NamedTuple

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROFILE_PATH = HERE / "wfc_release_q1_profile.yaml"
KIT_PATH = ROOT / "examples" / "consumer-demo" / "make_workspace.py"
TEST_INPUTS_PATH = HERE / "wfc_test_inputs.py"
GATE_PATH = HERE / "wfc_release_gate.py"
FACTS_PATH = HERE / "wfc_release_facts.py"
CREDENTIAL_PATH = HERE / "wfc_release_credential.py"

MANIFEST_NAME = "q1-manifest.json"
FILES_DIR = "files"
VENV_DIR = "venv"
CONSUMERS_DIR = "consumers"
LOGS_DIR = "logs"
CONFIG_PATH = ".wfc/config.yaml"
PACKAGE_PATH = "src/workflow_coordinator"
BASE_REF = "main"
GOVERNANCE_DIR = ".wfc/governance"

# The provider adapters the profile may name, and the executable each one is
# looked up by. These are adapter protocol names, never model identifiers.
ADAPTER_EXECUTABLES = {"claude_cli": "claude", "codex_cli": "codex"}
VARIANT_KEYS = ("A", "B")
MODEL_PROBE_PROMPT = "Reply with the single word OK."
MODEL_PROBE_TIMEOUT_SECONDS = 180
STEP_TIMEOUT_SECONDS = 900
HOP_TIMEOUT_SECONDS = 3600

# The release evidence repository the tool owns (RPS-R41, binding O3): a marker
# file makes it recognisable, so that the tool never writes into a repository
# it did not create.
RELEASE_EVIDENCE_MARKER = ".wfc-release-evidence"
RELEASE_EVIDENCE_MARKER_TEXT = "release evidence repository of scripts/wfc_release_q1.py\n"
RECORD_DIR = "records"
RECORD_NAME = "qualification-record.json"
RECORD_KIND = "wfc-release-qualification-record"
LIMITATION = (
    "Q1 is a technical consumer smoke qualification only (one new AsciiDoc leaf per "
    "adapter); it is not a bugfix qualification and says nothing about the behaviour of "
    "a model beyond that task."
)
VERDICTS = ("passed", "failed", "not_run")
HALT_EXIT_STATUS = 3

# The status post (binding O2): the repository whose tagged commit carries the
# status (the same default as scripts/wfc_release_facts.py), the API and the
# environment variable that holds the Operator's statuses token (MR-3).
DEFAULT_GITHUB_REPOSITORY = "StefanSchade/workflow-coordinator"
DEFAULT_GITHUB_API = "https://api.github.com"
DEFAULT_STATUS_TOKEN_ENV = "WFC_RELEASE_STATUS_TOKEN"
# The optional GitHub read token of scripts/wfc_release_facts.py (its DEFAULT_TOKEN_ENV).
DEFAULT_READ_TOKEN_ENV = "WFC_RELEASE_GITHUB_READ_TOKEN"
STATUS_STATES = ("pending", "success", "failure")

MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_FILE_BYTES = 256 * 1024 * 1024
DETAIL_LIMIT = 600

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_COMMISSION_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_WORK_ITEM_ID = re.compile(r"WI-[A-Z0-9]+(?:-[A-Z0-9]+)*")
_BRANCH = re.compile(r"[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)*")
_PROGRAM = re.compile(r"[a-z][a-z0-9_-]*@v[0-9]+")
_PHASE_NAME = re.compile(r"[a-z][a-z_]*")
_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_DEFAULT_EXECUTION_LINE = "default_execution: {}"
_RUN_ID = re.compile(r"^RUN ID: (RUN-[0-9a-f]+)\s*$", re.MULTILINE)
_COMMISSION_DIGEST = re.compile(r"^Commission digest: sha256:([0-9a-f]{64})\s*$", re.MULTILINE)
_ENVELOPE_DIGEST = re.compile(r"^Execution envelope digest: sha256:([0-9a-f]{64})\s*$", re.MULTILINE)
_TAG_RUN_ID = re.compile(r"[0-9]{1,20}")
_RECORD_ABSOLUTE_PATH = re.compile(
    r"(?<![\w.:/-])/(?:home|Users|root|tmp|var|private|mnt|media|srv|run|opt|usr|etc)/"
)
# `wfc run` exit codes of a lifecycle that never started a Run: the refusals, a
# failed engine start and `not_launched` (workflow_coordinator.frontdoor.
# lifecycle.EXIT_CODES, whose values are frozen; a test pins this set against
# that table), plus 2 (usage) and 127 (the executable could not be started).
NOT_RUN_EXIT_CODES = frozenset({2, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 33, 127})
# Never passed to a subprocess: the interpreter overrides and, because no
# credential is ever handed to a Hop (the provider CLIs, `wfc run` and its
# Workers and Reviewers), the default variables of the ES-7 statuses token and
# of the optional GitHub read token of scripts/wfc_release_facts.py.
_CREDENTIAL_ENVIRONMENT = frozenset({DEFAULT_STATUS_TOKEN_ENV, DEFAULT_READ_TOKEN_ENV})
_DROPPED_ENVIRONMENT = frozenset({"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "WFC_BIN"}) \
    | _CREDENTIAL_ENVIRONMENT


class Refusal(Exception):
    """A named refusal: a stable ``code`` and a human ``detail``."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class Result(NamedTuple):
    returncode: int
    stdout: str
    stderr: str


def default_run(argv, *, cwd=None, env=None, timeout=None, input_text=None) -> Result:
    """Run one argv without a shell; a failure to start is a result, not a raise."""
    try:
        completed = subprocess.run(
            [str(token) for token in argv], cwd=cwd, env=env, input=input_text,
            capture_output=True, text=True, errors="replace", timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        return Result(124, "", f"timed out after {timeout} seconds")
    except OSError as error:
        return Result(127, "", str(error))
    return Result(completed.returncode, completed.stdout, completed.stderr)


def _check_url(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return
    if parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS:
        return
    raise Refusal("url_not_allowed", f"only https URLs (or http on loopback) are fetched: {url}")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_fetch(url: str, limit: int) -> bytes:
    """Fetch one URL, at most ``limit`` bytes, over https (or http on loopback)."""
    _check_url(url)
    opener = urllib.request.build_opener(_CheckedRedirects())
    try:
        with opener.open(url, timeout=120) as response:
            data = response.read(limit + 1)
    except Refusal:
        raise
    except Exception as error:  # noqa: BLE001 - any transport failure is a fetch failure
        raise Refusal("fetch_failed", f"{url}: {error}") from error
    if len(data) > limit:
        raise Refusal("fetch_too_large", f"{url}: more than {limit} bytes")
    return data


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A request that carries a token is never redirected: a redirect is an answer."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def default_request(method: str, url: str, headers: dict, body: bytes | None = None):
    """One request (https, or http on loopback), never redirected: ``(status, headers, body)``."""
    _check_url(url)
    wire = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
    opener = urllib.request.build_opener(_NoRedirects())
    try:
        with opener.open(wire, timeout=120) as answer:
            return (answer.status, {k.lower(): v for k, v in answer.headers.items()},
                    answer.read(MAX_JSON_BYTES + 1))
    except urllib.error.HTTPError as error:
        return (error.code, {k.lower(): v for k, v in error.headers.items()},
                error.read(MAX_JSON_BYTES + 1))
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise Refusal("request_failed", f"{method} {url}: {error}") from error


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _verify_bundle(bundle: Path, profile_id: str) -> None:
    """Verify the offline dependency bundle against its repository profile."""
    inputs = _load_module("wfc_release_q1_test_inputs", TEST_INPUTS_PATH)
    try:
        inputs.verify_bundle(inputs.load_profile(profile_id), bundle)
    except inputs.InputsError as error:
        raise Refusal("bundle_invalid", "; ".join(error.problems)) from error


def _load_facts():
    """The read-only fact readers (scripts/wfc_release_facts.py), loaded once."""
    name = "wfc_release_facts"
    return sys.modules[name] if name in sys.modules else _load_module(name, FACTS_PATH)


def _load_credential():
    """The token-file checks and the ES-7 prerequisites (scripts/wfc_release_credential.py)."""
    name = "wfc_release_credential"
    return sys.modules[name] if name in sys.modules else _load_module(name, CREDENTIAL_PATH)


class Context:
    """Every effect the tool has on the outside, injectable for offline tests.

    ``fetcher`` is the GET seam of scripts/wfc_release_facts.py, used by the probe's
    read-only ES-7 checks (default: that module's fetcher); ``today`` gives the date
    the token's expiry is compared with.
    """

    def __init__(self, *, run=default_run, fetch=default_fetch, which=shutil.which,
                 environ=None, verify_bundle=_verify_bundle, request=default_request,
                 fetcher=None, today=None):
        self.run = run
        self.fetch = fetch
        self.request = request
        self.which = which
        self.environ = dict(os.environ if environ is None else environ)
        self.verify_bundle = verify_bundle
        self.fetcher = fetcher
        self.today = today or datetime.date.today

    def clean_environ(self, **extra: str) -> dict[str, str]:
        environment = {k: v for k, v in self.environ.items() if k not in _DROPPED_ENVIRONMENT}
        environment.update(extra)
        return environment


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(data) -> str:
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def _tail(text: str, limit: int = DETAIL_LIMIT) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else "..." + text[-limit:]


# ----------------------------------------------------------------- profile

def render(template: str, values: dict) -> str:
    """Fill ``{name}`` placeholders; an unknown name is a refusal, never a gap."""

    def substitute(match):
        name = match.group(1)
        if name not in values:
            raise Refusal("profile_invalid", f"unknown placeholder {{{name}}} in {template!r}")
        return str(values[name])

    return _PLACEHOLDER.sub(substitute, template)


def _single_line(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or value.splitlines() != [value] or "\0" in value:
        raise Refusal("profile_invalid", f"{where} must be a non-empty single-line string")
    return value


def _text(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise Refusal("profile_invalid", f"{where} must be a non-empty string")
    return value


def _binding(value, where: str) -> dict:
    if not isinstance(value, dict) or set(value) != {"model", "reasoning"}:
        raise Refusal(
            "profile_invalid",
            f"{where} must be exactly one model/reasoning binding, not a map of bindings",
        )
    return {name: _single_line(value[name], f"{where}.{name}") for name in ("model", "reasoning")}


def _relative_path(value: str, where: str) -> str:
    path = PurePosixPath(value)
    if (
        "\\" in value or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts) or not path.parts
    ):
        raise Refusal("profile_invalid", f"{where} must be a repository-relative path: {value!r}")
    return value


def load_profile(path: Path = PROFILE_PATH) -> dict:
    """Load and validate the committed Q1 profile; every pattern is rendered once."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise Refusal("profile_unreadable", f"{path}: {error}") from error
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise Refusal("profile_invalid", "the profile must be a mapping with schema_version 1")
    for key in ("project", "index_url", "program", "max_autonomous_hops", "guidance_path",
                "evidence", "personas", "authority_source", "task", "variants"):
        if key not in data:
            raise Refusal("profile_invalid", f"missing key {key}")
    for key in ("project", "index_url", "guidance_path"):
        _single_line(data[key], key)
    _check_url(data["index_url"])
    _relative_path(data["guidance_path"], "guidance_path")
    if not isinstance(data["program"], str) or not _PROGRAM.fullmatch(data["program"]):
        raise Refusal("profile_invalid", "program must read ID@vN, for example robust@v1")
    hops = data["max_autonomous_hops"]
    if not isinstance(hops, int) or isinstance(hops, bool) or hops <= 0:
        raise Refusal("profile_invalid", "max_autonomous_hops must be a positive integer")
    evidence = data["evidence"]
    timeout = evidence.get("timeout_seconds") if isinstance(evidence, dict) else None
    argv = evidence.get("argv") if isinstance(evidence, dict) else None
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise Refusal("profile_invalid", "evidence.timeout_seconds must be a positive integer")
    if not isinstance(argv, list) or not argv:
        raise Refusal("profile_invalid", "evidence.argv must be a non-empty list")
    for token in argv:
        _text(token, "evidence.argv token")
    if not isinstance(data["personas"], dict) or not data["personas"]:
        raise Refusal("profile_invalid", "personas must be a non-empty mapping")
    for role, persona in data["personas"].items():
        _single_line(role, "persona role")
        _text(persona, f"personas.{role}")
    _text(data["authority_source"], "authority_source")
    task = data["task"]
    if not isinstance(task, dict) or set(task) != {
        "title", "body", "acceptance", "withheld_authority", "escalation_default",
    }:
        raise Refusal("profile_invalid", "task needs exactly title, body, acceptance, "
                      "withheld_authority and escalation_default")
    for name, value in task.items():
        _text(value, f"task.{name}")
    variants = data["variants"]
    if not isinstance(variants, dict) or set(variants) != set(VARIANT_KEYS):
        raise Refusal("profile_invalid", f"variants must be exactly {', '.join(VARIANT_KEYS)}")
    for key, variant in variants.items():
        where = f"variants.{key}"
        if not isinstance(variant, dict) or set(variant) != {
            "host", "label", "adapter", "worker", "reviewer", "commission_id", "branch",
            "target", "title", "review_artifacts",
        }:
            raise Refusal("profile_invalid", f"{where} has missing or unknown keys")
        for name in ("host", "label", "commission_id", "branch", "target", "title"):
            _single_line(variant[name], f"{where}.{name}")
        if variant["adapter"] not in ADAPTER_EXECUTABLES:
            raise Refusal("profile_invalid", f"{where}.adapter must be one of "
                          f"{', '.join(sorted(ADAPTER_EXECUTABLES))}")
        variant["worker"] = _binding(variant["worker"], f"{where}.worker")
        variant["reviewer"] = _binding(variant["reviewer"], f"{where}.reviewer")
        artifacts = variant["review_artifacts"]
        if not isinstance(artifacts, dict) or not artifacts:
            raise Refusal("profile_invalid", f"{where}.review_artifacts must be a non-empty mapping")
        for phase, pattern in artifacts.items():
            if not isinstance(phase, str) or not _PHASE_NAME.fullmatch(phase):
                raise Refusal("profile_invalid", f"{where}.review_artifacts has a bad phase name")
            _single_line(pattern, f"{where}.review_artifacts.{phase}")
    for key in VARIANT_KEYS:  # render every pattern once: an unknown placeholder fails here
        derive(data, key, "0.0.0b0", wheel_sha256="0" * 64, sdist_sha256="1" * 64)
    return data


# --------------------------------------------------------------- derivation

def validate_version(version: str) -> str:
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise Refusal("version_invalid", f"not a release version such as 0.1.0b4: {version!r}")
    return version


def derive(profile: dict, key: str, version: str, *, wheel_sha256: str, sdist_sha256: str) -> dict:
    """Every identifier and text of one variant, derived from the version alone.

    The one function that makes Commission and Work-Item IDs, the branch, the
    target and review artifact paths, the task texts and the check argv. Nothing
    is typed by hand per release (DR-3), and every ID is validated.
    """
    validate_version(version)
    variant = profile["variants"][key]
    values = {
        "version": version, "version_us": version.replace(".", "_"),
        "slug": version.replace(".", "-"), "variant": key, "variant_lower": key.lower(),
        "label": variant["label"], "host": variant["host"],
    }
    commission_id = render(variant["commission_id"], values)
    if not _COMMISSION_ID.fullmatch(commission_id):
        raise Refusal("id_invalid", f"derived Commission ID {commission_id!r} is not lower-case "
                      "alphanumeric words joined by hyphens")
    work_item_id = "WI-" + commission_id.upper()
    if not _WORK_ITEM_ID.fullmatch(work_item_id):
        raise Refusal("id_invalid", f"derived Work Item ID {work_item_id!r} is malformed")
    values.update(commission_id=commission_id, work_item_id=work_item_id)
    branch = render(variant["branch"], values)
    if not _BRANCH.fullmatch(branch) or ".." in branch:
        raise Refusal("profile_invalid", f"derived branch {branch!r} is not a plain branch name")
    values["branch"] = branch
    values["target"] = _relative_path(render(variant["target"], values), "target")
    values["title"] = render(variant["title"], values)
    artifacts = {}
    for phase, pattern in variant["review_artifacts"].items():
        if phase in values:
            raise Refusal("profile_invalid", f"review phase name {phase!r} collides with a placeholder")
        artifacts[phase] = _relative_path(render(pattern, values), f"review artifact {phase}")
        values[phase] = artifacts[phase]
    scope = [values["target"], *artifacts.values()]
    if len(set(scope)) != len(scope):
        raise Refusal("profile_invalid", "target and review artifacts must be distinct paths")
    values.update(wheel_sha256=wheel_sha256, sdist_sha256=sdist_sha256)
    return {
        "key": key,
        "adapter": variant["adapter"],
        "worker": dict(variant["worker"]),
        "reviewer": dict(variant["reviewer"]),
        "commission_id": commission_id,
        "work_item_id": work_item_id,
        "branch": branch,
        "target": values["target"],
        "title": values["title"],
        "review_artifacts": artifacts,
        "scope": scope,
        "authority_source": render(profile["authority_source"], values).strip(),
        "task": {name: render(text, values).strip() for name, text in profile["task"].items()},
        "evidence_argv": [render(token, values) for token in profile["evidence"]["argv"]],
    }


def task_document(task: dict) -> str:
    return (
        f"# {task['title']}\n\n{task['body']}\n\n## Acceptance\n\n{task['acceptance']}\n\n"
        f"## Withheld authority\n\n{task['withheld_authority']}\n\n"
        f"## Default escalation\n\n{task['escalation_default']}\n"
    )


# ----------------------------------------------------------------- manifest

class Manifest:
    """The resource manifest: every resource the tool creates, listed first."""

    def __init__(self, root: Path, data: dict):
        self.root = root
        self.path = root / MANIFEST_NAME
        self.data = data

    @classmethod
    def begin(cls, root: Path, version: str) -> "Manifest":
        """Open ``root`` for this release: new or empty, or holding only what an
        earlier ``fetch`` of the same version left (the manifest and ``files``)."""
        if root.exists():
            if not root.is_dir():
                raise Refusal("root_invalid", f"not a directory: {root}")
            present = set(os.listdir(root))
            if present - {MANIFEST_NAME, FILES_DIR}:
                raise Refusal("root_not_fresh", f"{root} holds more than an earlier fetch left; "
                              "use a new root for each release preparation")
            if present:
                if MANIFEST_NAME not in present:
                    raise Refusal("root_not_fresh", f"{root} holds files but no manifest")
                try:
                    data = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
                except (OSError, ValueError) as error:
                    raise Refusal("manifest_unreadable", str(error)) from error
                if not isinstance(data, dict) or data.get("version") != version:
                    raise Refusal("root_not_fresh", f"{root} belongs to another version")
                return cls(root, data)
        else:
            if not root.parent.is_dir():
                raise Refusal("root_invalid", f"parent directory does not exist: {root.parent}")
            root.mkdir()
        manifest = cls(root, {
            "schema_version": 1, "version": version, "tag": f"v{version}", "resources": [],
        })
        manifest.save()
        return manifest

    @classmethod
    def open(cls, root: Path) -> "Manifest":
        """Open the manifest of a prepared root; it creates nothing."""
        path = root / MANIFEST_NAME
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise Refusal("manifest_unreadable", f"{path.name} of {root.name}: {error}") from error
        if not isinstance(data, dict) or not isinstance(data.get("variants"), dict) \
                or data.get("status") not in ("prepared", "q1_launched"):
            raise Refusal("not_prepared", f"{path.name} is not that of a prepared Q1 root "
                          "(run `prepare` first)")
        if set(data["variants"]) != set(VARIANT_KEYS):
            raise Refusal("not_prepared", "the manifest does not hold exactly the variants "
                          f"{', '.join(VARIANT_KEYS)}")
        return cls(root, data)

    def rel(self, path: Path) -> str:
        resolved = Path(path).resolve()
        try:
            return resolved.relative_to(self.root).as_posix()
        except ValueError:
            return str(resolved)

    def add_resource(self, path: Path, kind: str, *, persistent: bool = False, **facts) -> None:
        """List a resource *before* it is created."""
        entry = {"kind": kind, "path": self.rel(path), "persistent": persistent, **facts}
        if all(item["path"] != entry["path"] for item in self.data["resources"]):
            self.data["resources"].append(entry)
            self.save()

    def set(self, key: str, value) -> None:
        self.data[key] = value
        self.save()

    def save(self) -> None:
        temporary = self.root / f".{MANIFEST_NAME}.tmp"
        temporary.write_text(canonical_json(self.data), encoding="utf-8")
        os.replace(temporary, self.path)


# -------------------------------------------------------------------- index

def index_json_url(index_url: str, project: str, version: str) -> str:
    return (f"{index_url.rstrip('/')}/{urllib.parse.quote(project)}/"
            f"{urllib.parse.quote(version)}/json")


def read_index(profile: dict, version: str, index_url: str, ctx: Context) -> dict:
    """The exact file set of ``version`` on the index: one wheel, one sdist."""
    raw = ctx.fetch(index_json_url(index_url, profile["project"], version), MAX_JSON_BYTES)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as error:
        raise Refusal("index_malformed", f"the index answer is not JSON: {error}") from error
    if not isinstance(data, dict) or not isinstance(data.get("urls"), list) \
            or not isinstance(data.get("info"), dict):
        raise Refusal("index_malformed", "the index answer lacks `info` and `urls`")
    if data["info"].get("version") != version:
        raise Refusal("index_version_mismatch",
                      f"asked for {version}, the index answers {data['info'].get('version')!r}")
    found = {"bdist_wheel": [], "sdist": []}
    names = []
    for entry in data["urls"]:
        if not isinstance(entry, dict):
            raise Refusal("index_malformed", "a file entry of the index is not an object")
        filename = entry.get("filename")
        names.append(str(filename))
        kind = entry.get("packagetype")
        if kind in found:
            found[kind].append(entry)
        else:
            found.setdefault("other", []).append(entry)
    if found.get("other") or len(found["bdist_wheel"]) != 1 or len(found["sdist"]) != 1:
        raise Refusal("index_file_set", f"expected exactly one wheel and one sdist for {version}; "
                      f"the index lists {sorted(names)}")
    records = {}
    for kind, entry in (("wheel", found["bdist_wheel"][0]), ("sdist", found["sdist"][0])):
        filename = entry.get("filename")
        digests = entry.get("digests")
        digest = digests.get("sha256") if isinstance(digests, dict) else None
        suffix = ".whl" if kind == "wheel" else ".tar.gz"
        if (not isinstance(filename, str) or Path(filename).name != filename
                or not filename.endswith(suffix) or f"-{version}" not in filename):
            raise Refusal("index_filename", f"unexpected {kind} file name {filename!r}")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise Refusal("index_digest_missing", f"{filename}: the index gives no SHA-256")
        if not isinstance(entry.get("url"), str):
            raise Refusal("index_malformed", f"{filename}: the index gives no URL")
        records[kind] = {"filename": filename, "sha256": digest, "url": entry["url"]}
    return records


def parse_expectations(values: list[str]) -> dict:
    expected: dict[str, str] = {}
    for item in values or []:
        kind, separator, digest = item.partition("=")
        if not separator or kind not in ("wheel", "sdist") or kind in expected \
                or not _SHA256.fullmatch(digest):
            raise Refusal("expect_invalid", "--expect-sha256 reads wheel=HEX or sdist=HEX "
                          f"(64 lower-case hex digits, once each): {item!r}")
        expected[kind] = digest
    return expected


def ensure_files(files: dict, expect: dict, root: Path, ctx: Context, manifest: Manifest) -> dict:
    """Download both files (or, if ``files/`` already exists, re-verify them).

    Verification comes first: nothing is written unless both digests equal the
    index digests and, when given, the expected ones.
    """
    for kind, digest in expect.items():
        if files[kind]["sha256"] != digest:
            raise Refusal("expect_mismatch", f"{kind}: expected {digest}, the index lists "
                          f"{files[kind]['sha256']}")
    destination = root / FILES_DIR
    paths = {kind: destination / files[kind]["filename"] for kind in ("wheel", "sdist")}
    if destination.exists():
        if set(os.listdir(destination)) != {files[k]["filename"] for k in files}:
            raise Refusal("files_unexpected", f"{destination} does not hold exactly the wheel "
                          "and the sdist of the index")
        for kind, path in paths.items():
            actual = sha256_hex(path.read_bytes())
            if actual != files[kind]["sha256"]:
                raise Refusal("digest_mismatch", f"{path.name}: on disk {actual}, "
                              f"the index lists {files[kind]['sha256']}")
        return paths
    blobs = {}
    for kind in ("wheel", "sdist"):
        data = ctx.fetch(files[kind]["url"], MAX_FILE_BYTES)
        actual = sha256_hex(data)
        if actual != files[kind]["sha256"]:
            raise Refusal("digest_mismatch", f"{files[kind]['filename']}: downloaded {actual}, "
                          f"the index lists {files[kind]['sha256']}")
        blobs[kind] = data
    manifest.add_resource(destination, "files")
    destination.mkdir()
    for kind, path in paths.items():
        with open(path, "xb") as handle:
            handle.write(blobs[kind])
    return paths


def wheel_requirements(wheel: Path) -> list[str]:
    """The runtime ``Requires-Dist`` entries of a wheel (extras are not runtime)."""
    try:
        with zipfile.ZipFile(wheel) as archive:
            candidates = [n for n in archive.namelist()
                          if re.fullmatch(r"[^/]+\.dist-info/METADATA", n)]
            if len(candidates) != 1:
                raise Refusal("wheel_invalid", f"{wheel.name}: expected one dist-info METADATA")
            message = email.message_from_bytes(archive.read(candidates[0]))
    except (OSError, zipfile.BadZipFile) as error:
        raise Refusal("wheel_invalid", f"{wheel.name}: {error}") from error
    requirements = []
    for item in message.get_all("Requires-Dist") or []:
        _, _, marker = item.partition(";")
        if "extra" not in marker:
            requirements.append(item.strip())
    return requirements


# ----------------------------------------------------------------- identity

def _git_bytes(repository: Path, *args: str) -> bytes:
    completed = subprocess.run(
        ["git", "-C", str(repository), *args], capture_output=True, check=False,
    )
    if completed.returncode != 0:
        raise Refusal("git_failed", f"git {' '.join(args)}: "
                      f"{_tail(completed.stderr.decode('utf-8', 'replace'))}")
    return completed.stdout


def tagged_commit(repository: Path, tag: str) -> str:
    try:
        commit = _git_bytes(repository, "rev-parse", "--verify", "--quiet",
                            f"refs/tags/{tag}^{{commit}}").decode("ascii").strip()
    except Refusal as error:
        raise Refusal("tag_not_found", f"tag {tag} does not exist in {repository} or does not "
                      "peel to a commit; fetch the tag first") from error
    if not _COMMIT.fullmatch(commit):
        raise Refusal("tag_not_found", f"tag {tag} did not resolve to a commit")
    return commit


def tree_digest_at(repository: Path, commit: str) -> str:
    """``implementation_tree_sha256`` of the package as committed at ``commit``.

    The same digest ``workflow_coordinator.implementation_identity`` computes
    over an installed package: files below the package directory, ordered by
    path components, without bytecode, each as length-prefixed name and bytes.
    """
    listing = _git_bytes(repository, "ls-tree", "-r", "-z", "--full-tree", commit, "--",
                         PACKAGE_PATH)
    entries = []
    for record in listing.split(b"\0"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        mode, kind, sha = meta.decode("ascii").split(" ")
        relative = PurePosixPath(raw_path.decode("utf-8")).relative_to(PACKAGE_PATH)
        if "__pycache__" in relative.parts or relative.suffix in (".pyc", ".pyo"):
            continue
        if kind != "blob" or mode not in ("100644", "100755"):
            raise Refusal("tagged_tree_entry", f"{relative} is not a regular file at {commit}")
        entries.append((relative, sha))
    if not entries:
        raise Refusal("tagged_tree_empty", f"no {PACKAGE_PATH} files at {commit}")
    entries.sort(key=lambda item: item[0].parts)
    digest = hashlib.sha256()
    for relative, sha in entries:
        name = relative.as_posix().encode("utf-8")
        data = _git_bytes(repository, "cat-file", "blob", sha)
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def read_identity(wfc: Path, ctx: Context) -> dict:
    result = ctx.run([str(wfc), "--version", "--json"], env=ctx.clean_environ(),
                     timeout=STEP_TIMEOUT_SECONDS)
    if result.returncode != 0:
        raise Refusal("identity_unreadable", f"`{wfc.name} --version --json` exited "
                      f"{result.returncode}: {_tail(result.stderr)}")
    try:
        identity = json.loads(result.stdout)
    except ValueError as error:
        raise Refusal("identity_unreadable", f"not JSON: {error}") from error
    if not isinstance(identity, dict):
        raise Refusal("identity_unreadable", "`--version --json` did not print an object")
    return identity


def check_identity(identity: dict, version: str, expected_tree: str) -> None:
    """The installed wheel is the tagged source: version, no source commit, same tree."""
    if identity.get("version") != version:
        raise Refusal("identity_version_mismatch",
                      f"the installed wheel reports {identity.get('version')!r}, the tag is {version}")
    if identity.get("source_commit") is not None:
        raise Refusal("identity_source_commit", "the installed wheel reports a source_commit "
                      f"({identity.get('source_commit')!r}); a wheel must report none")
    if identity.get("implementation_tree_sha256") != expected_tree:
        raise Refusal("identity_tree_mismatch",
                      f"installed {identity.get('implementation_tree_sha256')!r}, "
                      f"expected {expected_tree} from the tagged commit")


# -------------------------------------------------------------- configuration

def execution_block(adapter: str, worker: dict, reviewer: dict, phases) -> list[str]:
    lines = [
        "default_execution:",
        f"  adapter: {json.dumps(adapter)}",
        f"  model: {json.dumps(worker['model'])}",
        f"  reasoning: {json.dumps(worker['reasoning'])}",
        "phase_execution:",
    ]
    for phase in phases:
        lines += [f"  {phase}:", f"    model: {json.dumps(reviewer['model'])}",
                  f"    reasoning: {json.dumps(reviewer['reasoning'])}"]
    return lines


def bind_execution(config_path: Path, adapter: str, worker: dict, reviewer: dict, phases) -> None:
    """Write ``default_execution`` and ``phase_execution`` into a config ``wfc init``
    wrote, changing nothing else, and verify that nothing else changed."""
    text = config_path.read_text(encoding="utf-8")
    try:
        before = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise Refusal("config_unreadable", f"{config_path.name}: {error}") from error
    if not isinstance(before, dict) or not isinstance(before.get("default_execution"), dict):
        raise Refusal("config_unexpected", "the config has no default_execution mapping")
    default = before["default_execution"]
    roles = sorted(str(k) for k, v in default.items() if isinstance(v, dict))
    if roles:
        raise Refusal("config_role_keyed", "default_execution is the retired role-keyed form "
                      f"(entries: {', '.join(roles)}); this tool writes the phase-only form")
    if default or "phase_execution" in before:
        raise Refusal("config_unexpected", "expected the empty default_execution and no "
                      "phase_execution that `wfc init` writes")
    lines = text.splitlines()
    if lines.count(_DEFAULT_EXECUTION_LINE) != 1:
        raise Refusal("config_unexpected", f"expected exactly one `{_DEFAULT_EXECUTION_LINE}` line")
    index = lines.index(_DEFAULT_EXECUTION_LINE)
    new_text = "\n".join(
        lines[:index] + execution_block(adapter, worker, reviewer, phases) + lines[index + 1:]
    ) + "\n"
    expected = dict(before)
    expected["default_execution"] = {"adapter": adapter, **worker}
    expected["phase_execution"] = {phase: dict(reviewer) for phase in phases}
    if yaml.safe_load(new_text) != expected:
        raise Refusal("config_verification", "the rewritten config differs from the intended one")
    config_path.write_text(new_text, encoding="utf-8")


# -------------------------------------------------------------------- probe

class Check(NamedTuple):
    name: str
    ok: bool
    code: str
    detail: str
    unread: bool = False   # unreadable: ``ok`` only where the order's settings sentence carries it


def _check_provider_cli(adapter: str, explicit, ctx: Context, resolved: dict) -> Check:
    name = f"provider CLI for {adapter}"
    program = explicit or ADAPTER_EXECUTABLES[adapter]
    found = ctx.which(program, path=ctx.environ.get("PATH"))
    if not found:
        return Check(name, False, "provider_cli_missing", f"`{program}` was not found or is not executable")
    parts = set(Path(found).parts) | set(Path(os.path.realpath(found)).parts)
    if adapter == "codex_cli" and ".codex" in parts:
        return Check(name, False, "provider_cli_location",
                     "the Codex executable lies under a .codex directory, which the provider "
                     "refuses late (friction entry 86); use the launcher of the Node installation")
    resolved[adapter] = found
    return Check(name, True, "", str(found))


def _check_state_directory(ctx: Context) -> Check:
    name = "WFC state directory writable"
    configured = ctx.environ.get("XDG_STATE_HOME")
    home = ctx.environ.get("HOME")
    if configured:
        base = Path(configured)
    elif home:
        base = Path(home) / ".local" / "state"
    else:
        return Check(name, False, "state_directory_unknown", "neither XDG_STATE_HOME nor HOME is set")
    ancestor = base / "wfc"
    while not ancestor.exists() and ancestor.parent != ancestor:
        ancestor = ancestor.parent
    if not os.access(ancestor, os.W_OK | os.X_OK):
        return Check(name, False, "state_directory_not_writable",
                     f"{ancestor} is not writable; point XDG_STATE_HOME at a scratch directory "
                     "(friction entry 86)")
    return Check(name, True, "", str(base / "wfc"))


def _check_git_filters(ctx: Context) -> Check:
    name = "no Git clean/process filter"
    result = ctx.run(["git", "config", "--get-regexp", r"^filter\..*\.(clean|process)$"],
                     cwd=tempfile.gettempdir(), env=ctx.clean_environ(), timeout=60)
    if result.returncode == 0 and result.stdout.strip():
        names = sorted({line.split()[0] for line in result.stdout.splitlines() if line.strip()})
        return Check(name, False, "git_filter_configured",
                     f"a live Run refuses its trusted commits while one is configured: {', '.join(names)}")
    if result.returncode not in (0, 1):
        return Check(name, False, "git_unavailable", _tail(result.stderr))
    return Check(name, True, "", "")


def model_probe_argv(adapter: str, executable: str, model: str, reasoning: str):
    """One minimal call: (argv, stdin text)."""
    if adapter == "claude_cli":
        return [executable, "-p", "--model", model, "--effort", reasoning,
                "--no-session-persistence", MODEL_PROBE_PROMPT], None
    return [executable, "--ask-for-approval", "never", "exec", "--ephemeral",
            "--skip-git-repo-check", "--color", "never", "--sandbox", "read-only",
            "--model", model, "-c", f'model_reasoning_effort="{reasoning}"',
            "-c", "sandbox_workspace_write.network_access=true", "-"], MODEL_PROBE_PROMPT


def _check_model(adapter: str, executable, model: str, reasoning: str, ctx: Context) -> Check:
    name = f"model {model} ({adapter}, {reasoning})"
    if executable is None:
        return Check(name, False, "model_unchecked",
                     "the provider CLI is not usable, so the model was not asked")
    argv, stdin = model_probe_argv(adapter, executable, model, reasoning)
    result = ctx.run(argv, env=ctx.clean_environ(), cwd=tempfile.gettempdir(),
                     timeout=MODEL_PROBE_TIMEOUT_SECONDS, input_text=stdin)
    if result.returncode != 0 or not result.stdout.strip():
        return Check(name, False, "model_unavailable", _tail(result.stderr or result.stdout, 200)
                     or f"exited {result.returncode} without an answer")
    return Check(name, True, "", "")


def _check_wfc(wfc: str, ctx: Context) -> Check:
    name = "wfc build"
    try:
        identity = read_identity(Path(wfc), ctx)
    except Refusal as refusal:
        return Check(name, False, refusal.code, refusal.detail)
    return Check(name, True, "", f"version {identity.get('version')}, "
                 f"source_commit {identity.get('source_commit')}")


def run_probe(profile: dict, ctx: Context, *, executables=None, wfc=None) -> list:
    """Every prerequisite check; a model that does not answer is recorded, never replaced."""
    executables = executables or {}
    variants = [profile["variants"][key] for key in VARIANT_KEYS]
    adapters = list(dict.fromkeys(variant["adapter"] for variant in variants))
    resolved: dict[str, str] = {}
    checks = [_check_provider_cli(a, executables.get(a), ctx, resolved) for a in adapters]
    checks.append(_check_state_directory(ctx))
    checks.append(_check_git_filters(ctx))
    asked = set()
    for variant in variants:
        for role in ("worker", "reviewer"):
            adapter = variant["adapter"]
            binding = variant[role]
            identity = (adapter, binding["model"], binding["reasoning"])
            if identity in asked:
                continue
            asked.add(identity)
            checks.append(_check_model(adapter, resolved.get(adapter), binding["model"],
                                       binding["reasoning"], ctx))
    if wfc:
        checks.append(_check_wfc(wfc, ctx))
    return checks


def run_credential_probe(token_file: Path, ctx: Context, *, github_repo: str,
                         status_account: str | None, read_token_env: str,
                         settings_confirmed: bool) -> list:
    """The ES-7 token file and the external G7 prerequisites, read-only (GET only).

    The token is read from the file here and handed only to a reader of
    scripts/wfc_release_facts.py, which sends it to api.github.com alone. An
    unreadable item is never ``ok`` unless the release order's settings sentence
    carries it (``settings_confirmed``) and it is one that sentence may carry.
    """
    credential = _load_credential()
    facts = _load_facts()
    name = "ES-7 token file"
    try:
        token, _ = credential.read_token_file(token_file)
    except credential.CredentialRefusal as refusal:
        return [Check(name, False, refusal.code, refusal.detail)]
    fetcher = ctx.fetcher or facts.default_fetcher
    token_reader = facts.Reader(fetcher, token=token, repository=github_repo)
    read_reader = facts.Reader(fetcher, token=ctx.environ.get(read_token_env) or None,
                               repository=github_repo)
    items = credential.check_prerequisites(token_reader=token_reader, read_reader=read_reader,
                                           status_account=status_account, today=ctx.today())
    checks = [Check(name, True, "", "an owner-only regular file outside every Git work tree")]
    for item in items:
        detail = credential.mask(item.detail, token)
        if item.state == credential.SATISFIED:
            checks.append(Check(item.name, True, "", detail))
        elif item.state == credential.FAILED:
            checks.append(Check(item.name, False, item.code, detail))
        elif item.carriable and settings_confirmed:
            checks.append(Check(item.name, True, item.code, detail + "; carried by the release "
                                "order's settings sentence, not satisfied", unread=True))
        else:
            hint = ("; not satisfied: give the read token or the release order's settings "
                    "sentence (--settings-confirmed)") if item.carriable else "; not satisfied"
            checks.append(Check(item.name, False, item.code, detail + hint, unread=True))
    return checks


# ---------------------------------------------------------------- preparation

def _git_in(repository: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repository), "-c", "commit.gpgsign=false",
         "-c", f"core.hooksPath={os.devnull}", *args],
        capture_output=True, text=True, check=False,
    )
    if completed.returncode != 0:
        raise Refusal("git_failed", f"git {' '.join(args)} in {repository.name}: "
                      f"{_tail(completed.stderr)}")
    return completed.stdout


def plan_arguments(task_path: Path, checkout: Path, profile: dict, derived: dict,
                   guidance_commit: str) -> list[str]:
    """The inputs `wfc request` and `wfc plan` share, every value in `--name=value` form."""
    arguments = [str(task_path), "--repository", str(checkout)]
    arguments += [f"--scope={path}" for path in derived["scope"]]
    arguments += [
        f"--commission-id={derived['commission_id']}",
        f"--work-item-id={derived['work_item_id']}",
        f"--authority-source={derived['authority_source']}",
        f"--program={profile['program']}",
    ]
    arguments += [f"--persona={role}={text}" for role, text in profile["personas"].items()]
    arguments += [f"--evidence-argv={token}" for token in derived["evidence_argv"]]
    arguments += [
        f"--evidence-timeout={profile['evidence']['timeout_seconds']}",
        f"--max-autonomous-hops={profile['max_autonomous_hops']}",
    ]
    arguments += [f"--durable-artifact={phase}={path}"
                  for phase, path in derived["review_artifacts"].items()]
    arguments += [f"--guidance-path={profile['guidance_path']}",
                  f"--guidance-commit={guidance_commit}"]
    return arguments


def _load_kit():
    return _load_module("wfc_release_q1_make_workspace", KIT_PATH)


def _create_venv(python: str, venv: Path, wheel: Path, requirements: list, bundle, ctx: Context):
    pip_environment = {name: value for name, value in ctx.clean_environ().items()
                       if not name.upper().startswith("PIP_")}
    pip_environment.update({
        "PIP_CONFIG_FILE": os.devnull, "PIP_NO_INDEX": "1", "PIP_NO_CACHE_DIR": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1",
    })
    created = ctx.run([python, "-m", "venv", str(venv)], env=ctx.clean_environ(),
                      timeout=STEP_TIMEOUT_SECONDS)
    if created.returncode != 0:
        raise Refusal("venv_failed", _tail(created.stderr or created.stdout))
    interpreter = str(venv / "bin" / "python")
    steps = []
    if requirements:
        steps.append(("dependencies", [interpreter, "-m", "pip", "install", "--no-index",
                                       "--find-links", str(bundle), *requirements]))
    steps.append(("wheel", [interpreter, "-m", "pip", "install", "--no-index", "--no-deps",
                            str(wheel)]))
    for label, argv in steps:
        installed = ctx.run(argv, env=pip_environment, timeout=STEP_TIMEOUT_SECONDS)
        if installed.returncode != 0:
            raise Refusal("install_failed", f"{label}: {_tail(installed.stderr or installed.stdout)}")


def _prepare_variant(key: str, derived: dict, profile: dict, root: Path, wfc: Path,
                     evidence: Path, kit, ctx: Context, manifest: Manifest) -> dict:
    lower = key.lower()
    workspace = root / CONSUMERS_DIR / lower
    manifest.add_resource(workspace, "consumer", variant=key)
    captured_out, captured_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(captured_out), contextlib.redirect_stderr(captured_err):
        code = kit.create_workspace(workspace, str(wfc), evidence)
    if code != 0:
        raise Refusal("consumer_creation_failed", f"variant {key}, kit exit {code}: "
                      f"{_tail(captured_err.getvalue())}")
    greeter = workspace / "greeter"
    phases = list(derived["review_artifacts"])
    bind_execution(greeter / CONFIG_PATH, derived["adapter"], derived["worker"],
                   derived["reviewer"], phases)
    _git_in(greeter, "add", "--", CONFIG_PATH)
    _git_in(greeter, "commit", "-q", "-m",
            f"chore(q1): execution binding of the Q1-{key} profile")
    base_commit = _git_in(greeter, "rev-parse", "HEAD").strip()

    checkout = workspace / f"greeter-q1{lower}"
    scratch = workspace / f"greeter-q1{lower}-scratch"
    task_path = workspace / "requests" / f"q1{lower}.task.md"
    request_path = workspace / "requests" / f"q1{lower}.request.yaml"
    for path, kind in ((checkout, "checkout"), (scratch, "scratch"), (task_path, "file"),
                       (request_path, "file")):
        manifest.add_resource(path, kind, variant=key)
    environment = ctx.clean_environ()
    prepared = ctx.run([str(wfc), "prepare-checkout", "--repository", str(greeter),
                        "--path", str(checkout), "--branch", derived["branch"],
                        "--base-ref", BASE_REF, "--scratch", str(scratch), "--no-hook"],
                       env=environment, timeout=STEP_TIMEOUT_SECONDS)
    if prepared.returncode != 0:
        raise Refusal("prepare_checkout_failed", f"variant {key}: {_tail(prepared.stderr)}")
    guidance_commit = _git_in(checkout, "log", "-1", "--format=%H", "--",
                              profile["guidance_path"]).strip()
    if not _COMMIT.fullmatch(guidance_commit):
        raise Refusal("guidance_missing", f"variant {key}: no commit touches {profile['guidance_path']}")
    task_path.write_text(task_document(derived["task"]), encoding="utf-8")
    arguments = plan_arguments(task_path, checkout, profile, derived, guidance_commit)
    emitted = ctx.run([str(wfc), "request", *arguments, f"--output={request_path}"],
                      env=environment, timeout=STEP_TIMEOUT_SECONDS)
    if emitted.returncode != 0:
        raise Refusal("request_refused", f"variant {key}: {_tail(emitted.stderr or emitted.stdout)}")
    planned = ctx.run([str(wfc), "plan", *arguments], env=environment, timeout=STEP_TIMEOUT_SECONDS)
    if planned.returncode != 0:
        raise Refusal("plan_refused", f"variant {key}: {_tail(planned.stderr or planned.stdout)}")
    baseline = ctx.run(derived["evidence_argv"], cwd=str(checkout), timeout=STEP_TIMEOUT_SECONDS,
                       env=ctx.clean_environ(TMPDIR=str(scratch / "tmp"),
                                             PYTHONDONTWRITEBYTECODE="1"))
    if baseline.returncode != 0:
        raise Refusal("baseline_check_failed", f"variant {key}: exit {baseline.returncode}: "
                      f"{_tail(baseline.stderr or baseline.stdout)}")
    unclean = _git_in(checkout, "status", "--porcelain").strip()
    if unclean:
        raise Refusal("baseline_check_dirty", f"variant {key}: the baseline check changed "
                      f"the clean checkout: {_tail(unclean)}")
    return {
        "adapter": derived["adapter"],
        "base_commit": base_commit,
        "branch": derived["branch"],
        "checkout": manifest.rel(checkout),
        "commission_id": derived["commission_id"],
        "config": CONFIG_PATH,
        "greeter": manifest.rel(greeter),
        "guidance_commit": guidance_commit,
        "request": manifest.rel(request_path),
        "review_artifacts": derived["review_artifacts"],
        "reviewer": derived["reviewer"],
        "scope": derived["scope"],
        "scratch": manifest.rel(scratch),
        "target": derived["target"],
        "task": manifest.rel(task_path),
        "title": derived["title"],
        "work_item_id": derived["work_item_id"],
        "worker": derived["worker"],
        "workspace": manifest.rel(workspace),
    }


def fetch_command(args, ctx: Context, profile: dict) -> Manifest:
    version = validate_version(args.version)
    expect = parse_expectations(args.expect_sha256)
    files = read_index(profile, version, args.index_url or profile["index_url"], ctx)
    root = Path(args.root).resolve()
    manifest = Manifest.begin(root, version)
    paths = ensure_files(files, expect, root, ctx, manifest)
    manifest.set("files", {kind: {**files[kind], "path": manifest.rel(paths[kind])}
                           for kind in files})
    return manifest


def prepare_command(args, ctx: Context, profile: dict) -> Manifest:
    version = validate_version(args.version)
    tag = f"v{version}"
    expect = parse_expectations(args.expect_sha256)
    root = Path(args.root).resolve()
    evidence = Path(args.evidence_repository).resolve()
    if evidence == root or root in evidence.parents:
        raise Refusal("evidence_inside_root", "the Q1 Evidence repository must be persistent, "
                      f"outside the root that is cleaned up: {evidence}")
    if args.expect_tree_sha256 is not None and not _SHA256.fullmatch(args.expect_tree_sha256):
        raise Refusal("expect_invalid", "--expect-tree-sha256 reads 64 lower-case hex digits")
    repository = Path(args.repository).resolve()
    commit = tagged_commit(repository, tag)
    tagged_tree = tree_digest_at(repository, commit)
    expected_tree = args.expect_tree_sha256 or tagged_tree
    files = read_index(profile, version, args.index_url or profile["index_url"], ctx)
    derived = {key: derive(profile, key, version, wheel_sha256=files["wheel"]["sha256"],
                           sdist_sha256=files["sdist"]["sha256"]) for key in VARIANT_KEYS}

    manifest = Manifest.begin(root, version)
    manifest.set("tagged_commit", commit)
    paths = ensure_files(files, expect, root, ctx, manifest)
    manifest.set("files", {kind: {**files[kind], "path": manifest.rel(paths[kind])}
                           for kind in files})
    requirements = wheel_requirements(paths["wheel"])
    if requirements and not (args.bundle and args.inputs_profile):
        raise Refusal("bundle_required", "the wheel has runtime dependencies "
                      f"({', '.join(requirements)}); give --bundle and --inputs-profile "
                      "(the offline bundle of scripts/wfc_test_inputs.py)")
    if requirements:
        ctx.verify_bundle(Path(args.bundle), args.inputs_profile)

    venv = root / VENV_DIR
    manifest.add_resource(venv, "venv")
    _create_venv(args.python or sys.executable, venv, paths["wheel"], requirements,
                 args.bundle, ctx)
    wfc = venv / "bin" / "wfc"
    if not os.access(wfc, os.X_OK):
        raise Refusal("wfc_not_installed", f"the wheel installed no `wfc` executable at {wfc.name}")
    identity = read_identity(wfc, ctx)
    manifest.set("identity", {
        "expected_tree_sha256": expected_tree,
        "implementation_tree_sha256": identity.get("implementation_tree_sha256"),
        "source_commit": identity.get("source_commit"),
        "tagged_tree_sha256": tagged_tree,
        "tree_digest_source": "explicit" if args.expect_tree_sha256 else "tagged_commit",
        "version": identity.get("version"),
    })
    check_identity(identity, version, expected_tree)

    consumers = root / CONSUMERS_DIR
    manifest.add_resource(consumers, "consumers")
    consumers.mkdir()
    existed = evidence.exists()
    manifest.add_resource(evidence, "evidence_repository", persistent=True, preexisting=existed)
    kit = _load_kit()
    variants = {}
    for key in VARIANT_KEYS:
        variants[key] = _prepare_variant(key, derived[key], profile, root, wfc, evidence, kit,
                                         ctx, manifest)
        manifest.set("variants", variants)
    manifest.set("evidence_repository", str(evidence))
    manifest.set("status", "prepared")
    return manifest


# ---------------------------------------------------------------- execution

def _wfc_executable(arg, root: Path) -> Path:
    wfc = Path(arg) if arg else root / VENV_DIR / "bin" / "wfc"
    if not os.access(wfc, os.X_OK):
        raise Refusal("wfc_not_installed", f"no executable `wfc` at {wfc.name}; the Q1 root must "
                      "hold the venv `prepare` created (or name one with --wfc)")
    return wfc


def _prepared_variant(manifest: Manifest, key: str, *fields: str) -> dict:
    """One variant of the manifest; a missing fact is a refusal, never a default."""
    variant = manifest.data["variants"].get(key)
    missing = [name for name in fields if not isinstance(variant, dict) or name not in variant]
    if missing:
        raise Refusal("manifest_incomplete", f"variant {key} of the manifest lacks "
                      f"{', '.join(missing)}; prepare the root again with this tool")
    return variant


def _release_order_refusal(manifest: Manifest, key: str, variant: dict) -> str | None:
    """Why the request of ``key`` does not carry the release order, or None.

    ``wfc run --yes`` answers the authorization prompt; it may only do so under
    the release order the request names as its ``authority_source`` for exactly
    this version and these two files.
    """
    path = manifest.root / variant["request"]
    try:
        request = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        return f"{path.name}: {error}"
    if not isinstance(request, dict):
        return f"{path.name} is not a mapping"
    for name in ("commission_id", "work_item_id"):
        if request.get(name) != variant[name]:
            return f"{name} of {path.name} is {request.get(name)!r}, the manifest says {variant[name]!r}"
    authority = request.get("authority_source")
    files = manifest.data.get("files") or {}
    needed = [manifest.data.get("version"), (files.get("wheel") or {}).get("sha256"),
              (files.get("sdist") or {}).get("sha256")]
    if not isinstance(authority, str) or not all(isinstance(n, str) and n in authority
                                                 for n in needed):
        return (f"the authority_source of {path.name} does not name the release order for "
                f"{manifest.data.get('version')} and both file digests")
    return None


def parse_launch_output(output: str) -> dict:
    """The Run ID and the two digests the lifecycle prints when it authorizes a Run."""
    def last(pattern):
        found = pattern.findall(output)
        return found[-1] if found else None
    return {"run_id": last(_RUN_ID), "commission_digest": last(_COMMISSION_DIGEST),
            "envelope_digest": last(_ENVELOPE_DIGEST)}


def _launch_variant(key: str, variant: dict, manifest: Manifest, wfc: Path, executable,
                    reason: str, hop_timeout: int, ctx: Context) -> dict:
    run = {"adapter": variant["adapter"], "commission_id": variant["commission_id"],
           "work_item_id": variant["work_item_id"], "launched": False, "state": "not_launched",
           "exit_code": None, "run_id": None, "commission_digest": None, "envelope_digest": None,
           "log": None, "reason": reason}
    runs = manifest.data.setdefault("runs", {})
    if executable is None:
        runs[key] = run
        manifest.set("runs", runs)
        return run
    log = manifest.root / LOGS_DIR / f"q1{key.lower()}.log"
    manifest.add_resource(log, "file", variant=key)
    run.update(launched=True, state="launching", reason="", log=manifest.rel(log))
    runs[key] = dict(run)
    manifest.set("runs", runs)  # written before the effect: a crash is never read as "not launched"
    checkout = manifest.root / variant["checkout"]
    scratch = manifest.root / variant["scratch"]
    environment = ctx.clean_environ(
        TMPDIR=str(scratch / "tmp"),
        PATH=os.pathsep.join([str(wfc.parent), str(Path(executable).parent),
                              ctx.environ.get("PATH", "")]),
    )
    argv = [str(wfc), "run", "--repository", str(checkout),
            "--request", str(manifest.root / variant["request"]),
            "--executable", str(executable), "--hop-timeout-seconds", str(hop_timeout), "--yes"]
    result = ctx.run(argv, cwd=str(checkout), env=environment)
    log.write_text(f"{result.stdout}\n--- stderr ---\n{result.stderr}\nexit {result.returncode}\n",
                   encoding="utf-8", errors="replace")
    run.update(parse_launch_output(result.stdout))
    run.update(state="finished", exit_code=result.returncode)
    runs[key] = dict(run)
    manifest.set("runs", runs)
    return run


def launch_command(args, ctx: Context) -> Manifest:
    """Q1-A, then Q1-B, always both; never a variant that was launched before."""
    if args.hop_timeout_seconds <= 0:
        raise Refusal("usage", "--hop-timeout-seconds must be a positive number of seconds")
    root = Path(args.root).resolve()
    manifest = Manifest.open(root)
    if manifest.data.get("runs"):
        raise Refusal("launch_repeated", "this root was launched before; a completed or stopped "
                      "Q1 Run is evidence and is never launched again (a new attempt is the "
                      "maintainer's decision and needs a freshly prepared root)")
    wfc = _wfc_executable(args.wfc, root)
    fields = ("adapter", "checkout", "commission_id", "request", "scratch", "work_item_id")
    variants = {key: _prepared_variant(manifest, key, *fields) for key in VARIANT_KEYS}
    for key, variant in variants.items():
        for name in ("checkout", "scratch"):
            if not (root / variant[name]).is_dir():
                raise Refusal("not_prepared", f"variant {key}: {variant[name]} does not exist")
        why = _release_order_refusal(manifest, key, variant)
        if why:
            raise Refusal("order_not_named", f"variant {key}: {why}")
    explicit = {"claude_cli": args.claude, "codex_cli": args.codex}
    manifest.add_resource(root / LOGS_DIR, "logs")
    (root / LOGS_DIR).mkdir(exist_ok=True)
    for key in VARIANT_KEYS:
        variant = variants[key]
        resolved: dict[str, str] = {}
        check = _check_provider_cli(variant["adapter"], explicit.get(variant["adapter"]), ctx,
                                    resolved)
        reason = "" if check.ok else f"{check.code}: {check.detail}"
        _launch_variant(key, variant, manifest, wfc, resolved.get(variant["adapter"]), reason,
                        args.hop_timeout_seconds, ctx)
    manifest.set("status", "q1_launched")
    return manifest


def _print_launch(manifest: Manifest) -> int:
    clean = True
    for key in VARIANT_KEYS:
        run = manifest.data["runs"][key]
        if not run["launched"]:
            clean = False
            print(f"Q1-{key}: not launched ({run['reason']})")
            continue
        clean = clean and run["exit_code"] == 0
        print(f"Q1-{key}: exit {run['exit_code']}, Run {run['run_id']}, Commission digest "
              f"{run['commission_digest']}, envelope digest {run['envelope_digest']}, "
              f"log {run['log']}")
    print("launched: both Runs ended with exit 0 (verify them next)" if clean
          else "launched: a Run did not end with exit 0; report it, do not repair it (halt H-09)")
    return 0 if clean else HALT_EXIT_STATUS


# ------------------------------------------------------------- verification

def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _read_git(repository: Path, ctx: Context, *args: str) -> tuple[int, str]:
    """One read-only Git call; optional locks are off so not even the index is refreshed."""
    completed = subprocess.run(
        ["git", "-C", str(repository), *args], capture_output=True, check=False,
        env=ctx.clean_environ(GIT_OPTIONAL_LOCKS="0"),
    )
    return completed.returncode, completed.stdout.decode("utf-8", "replace")


def _read_json_object(path: Path):
    """``(data, problem)`` of a JSON object file that is not a symlink."""
    if path.is_symlink() or not path.is_file():
        return None, f"{path.name} is not a regular file"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return None, f"{path.name}: {error}"
    return (data, None) if isinstance(data, dict) else (None, f"{path.name} is not an object")


def find_archive(evidence: Path, run_id: str) -> tuple[Path | None, str]:
    """The one archive directory whose manifest names ``run_id`` (the layout WFC archives:
    ``archive/<class>/<attempt>/manifest.json`` with ``facts.run_id``)."""
    root = evidence / "archive"
    if not root.is_dir():
        return None, "the Q1 Evidence repository has no archive directory"
    found = []
    for path in sorted(root.rglob("manifest.json")):
        data, _ = _read_json_object(path)
        facts = data.get("facts") if data else None
        if isinstance(facts, dict) and facts.get("run_id") == run_id:
            found.append(path.parent)
    if len(found) != 1:
        return None, f"{len(found)} archive directories name {run_id}"
    return found[0], ""


def _changed_paths(raw: str) -> dict[str, tuple[str, str]]:
    """``path -> (status, new mode)`` of ``git diff --raw -z --no-renames``."""
    tokens = raw.split("\0")
    changed = {}
    index = 0
    while index + 1 < len(tokens):
        meta = tokens[index]
        if not meta.startswith(":"):
            break
        fields = meta[1:].split(" ")
        changed[tokens[index + 1]] = (fields[4][:1], fields[1])
        index += 2
    return changed


def verify_run(key: str, variant: dict, run: dict, root: Path, evidence: Path, wfc: Path,
               ctx: Context) -> tuple[list[dict], dict]:
    """The six post-run checks of P3 for one Run, read-only.

    Reads the checkout with Git, the archive files of the Q1 Evidence repository and
    ``wfc report --json``; never the text of ``wfc status``. Returns the checks and the
    facts the record needs. A successful baseline probe or a green task-check alone never
    passes: the target must exist and sit in an accepted commit.
    """
    checks: list[dict] = []
    facts: dict = {"archive": None, "archive_commit": None}

    def check(identifier: str, name: str, ok, detail: str = "") -> bool:
        checks.append({"id": identifier, "name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    checkout = root / variant["checkout"]
    target, title, base = variant["target"], variant["title"], variant["base_commit"]
    scope = set(variant["scope"])
    commission_dir = f"{GOVERNANCE_DIR}/{variant['commission_id']}/"
    run_id = run.get("run_id")

    check("0a", "the launch recorded the Run ID and both digests",
          run_id and run.get("commission_digest") and run.get("envelope_digest"),
          "" if run_id else "no `RUN ID` in the output of `wfc run`")
    code, head = _read_git(checkout, ctx, "rev-parse", "--verify", "HEAD")
    head = head.strip() if code == 0 else ""
    check("0b", "the base commit is an ancestor of HEAD",
          head and _read_git(checkout, ctx, "merge-base", "--is-ancestor", base, "HEAD")[0] == 0,
          f"base {base[:12]}")

    # 1 terminal state, from the archive and `wfc report --json`
    archive, why = find_archive(evidence, run_id) if run_id else (None, "no Run ID")
    report = None
    audit = manifest_facts = None
    if archive is not None:
        manifest_data, _ = _read_json_object(archive / "manifest.json")
        audit, _ = _read_json_object(archive / "audit.json")
        manifest_facts = (manifest_data or {}).get("facts")
        result = ctx.run([str(wfc), "report", "--json", str(archive)], env=ctx.clean_environ(),
                         timeout=STEP_TIMEOUT_SECONDS)
        try:
            report = json.loads(result.stdout) if result.returncode == 0 else None
        except ValueError:
            report = None
        if not isinstance(report, dict):
            report = None
    classification = ((audit or {}).get("lifecycle") or {}).get("classification")
    check("1a", "the Run is terminal and completed (report and audit)",
          report and report.get("schema") == "wfc.report/1" and report.get("status") == "completed"
          and report.get("status_known") is True and classification == "completed",
          f"report {None if report is None else report.get('status')}, "
          f"classification {classification}")
    check("1b", "the Run ID and the Work Item ID match the launch",
          report and report.get("run_id") == run_id
          and report.get("work_item_id") == variant["work_item_id"],
          f"expected {run_id}, report {None if report is None else report.get('run_id')}")

    # 2 and 3: the target as a regular file and blob with the exact first line
    path = checkout / target
    inside = os.path.realpath(path).startswith(os.path.realpath(checkout) + os.sep)
    check("2", "the target is a regular file, not a symlink, inside the checkout",
          path.is_file() and not path.is_symlink() and inside, target)
    _, tree = _read_git(checkout, ctx, "ls-tree", "HEAD", "--", target)
    check("2b", "the target is a regular blob (mode 100644/100755) in HEAD",
          tree.split()[:1] in (["100644"], ["100755"]), tree.split()[0] if tree.split() else "absent")
    code, blob = _read_git(checkout, ctx, "show", f"HEAD:{target}")
    first = blob.splitlines()[:1] if code == 0 else None
    check("3", "the first line of the committed target equals the expected title exactly",
          first == [title], repr(first))

    # 4 and 5: one adding commit; nothing outside the scope
    _, added = _read_git(checkout, ctx, "log", "--no-renames", "--diff-filter=A", "--format=%H",
                         f"{base}..HEAD", "--", target)
    check("4", "the new file is added by exactly one commit after the base",
          len(added.split()) == 1, f"{len(added.split())} commit(s)")
    code, raw = _read_git(checkout, ctx, "diff", "--raw", "-z", "--no-renames", base, "HEAD")
    changed = _changed_paths(raw) if code == 0 else {}
    extra = sorted(p for p in changed if p not in scope and not p.startswith(commission_dir))
    check("5", "only the target, its review artifacts and the Commission directory changed",
          code == 0 and not extra,
          f"{len(extra)} unexpected, first: {extra[:3]}" if extra else f"{len(changed)} changed path(s)")
    check("5b", "the target is among the changed paths", target in changed)
    irregular = sorted(p for p, (status, mode) in changed.items()
                       if status not in ("A", "M") or mode not in ("100644", "100755"))
    check("5c", "every changed path is an added or modified regular file",
          code == 0 and not irregular, f"first: {irregular[:3]}" if irregular else "")
    _, dirty = _read_git(checkout, ctx, "status", "--porcelain", "--untracked-files=all")
    check("5d", "the checkout is clean", not dirty.strip(), _tail(dirty, 200))

    # 6 the archive
    if archive is None:
        check("6", "exactly one archive directory for the Run", False, why)
        return checks, facts
    relative = archive.relative_to(evidence).as_posix()
    check("6", "exactly one archive directory for the Run", True, relative)
    check("6a", "manifest.json and audit.json exist and are JSON objects",
          manifest_facts is not None and audit is not None, relative)
    manifest_facts = manifest_facts if isinstance(manifest_facts, dict) else {}
    audit = audit if isinstance(audit, dict) else {}
    check("6b", "manifest facts: Run ID, Work Item ID, status completed",
          manifest_facts.get("run_id") == run_id and manifest_facts.get("run_status") == "completed"
          and manifest_facts.get("work_item_id") == variant["work_item_id"],
          f"{manifest_facts.get('run_id')} {manifest_facts.get('run_status')}")
    hops = manifest_facts.get("hops")
    check("6c", "recorded Hops match the Hops used",
          isinstance(hops, list) and _is_int(manifest_facts.get("hop_used"))
          and len(hops) == manifest_facts.get("hop_used"),
          f"{len(hops) if isinstance(hops, list) else None}/{manifest_facts.get('hop_used')}")
    check("6d", "the audit anomaly_count is 0", audit.get("anomaly_count") == 0,
          str(audit.get("anomaly_count")))
    audit_hops = audit.get("hops") if isinstance(audit.get("hops"), list) else []
    reviews = [h for h in audit_hops if isinstance(h, dict) and h.get("role") == "independent_reviewer"]
    check("6e", "the last independent-reviewer Hop took the accept route and completed",
          bool(reviews) and reviews[-1].get("applied_route") == "accept"
          and reviews[-1].get("outcome") == "completed")
    findings = audit.get("findings") if isinstance(audit.get("findings"), list) else None
    check("6f", "no open Findings",
          findings is not None and report is not None
          and report.get("findings_open_blocking") == []
          and all(isinstance(f, dict) and f.get("state") in ("resolved", "closed", "withdrawn")
                  for f in findings),
          str(len(findings)) if findings is not None else "no findings list")
    _, archived = _read_git(evidence, ctx, "log", "-1", "--format=%H", "--", relative)
    _, uncommitted = _read_git(evidence, ctx, "status", "--porcelain", "--", relative)
    archive_commit = archived.strip()
    check("6g", "the archive is committed in the Evidence repository and unchanged",
          _COMMIT.fullmatch(archive_commit) and not uncommitted.strip(), archive_commit[:12])
    check("6h", "the archived final head is the head of the checkout",
          head and manifest_facts.get("final_head") == head, head[:12])
    worker, reviewer = variant["worker"], variant["reviewer"]
    check("6i", "the archived adapter, models and reasoning are the profile's",
          manifest_facts.get("adapters") == [variant["adapter"]]
          and set(manifest_facts.get("models") or []) == {worker["model"], reviewer["model"]}
          and set(manifest_facts.get("reasoning_levels") or [])
          == {worker["reasoning"], reviewer["reasoning"]},
          f"{manifest_facts.get('adapters')} {manifest_facts.get('models')}")
    envelope = (audit.get("governance") or {}).get("execution_envelope_sha256")
    check("6j", "the archived execution envelope is the one authorized at launch",
          envelope and envelope == run.get("envelope_digest"), "")
    facts.update(archive=relative, archive_commit=archive_commit or None,
                 models=sorted(manifest_facts.get("models") or []),
                 hops_used=manifest_facts.get("hop_used"))
    return checks, facts


def run_verdict(run: dict | None, checks: list[dict]) -> tuple[str, str]:
    """``(verdict, reason)``: ``passed`` only for exit 0 and every check passing."""
    if run is None:
        return "not_run", "the Run was never launched"
    if not run.get("launched"):
        return "not_run", f"not launched: {run.get('reason')}"
    code = run.get("exit_code")
    if code in NOT_RUN_EXIT_CODES:
        return "not_run", f"`wfc run` exited {code} before a Run started"
    if code != 0:
        return "failed", f"`wfc run` exited {code}" if code is not None else "the launch never ended"
    failed = [c["id"] for c in checks if not c["ok"]]
    if failed or not checks:
        return "failed", f"failed checks: {', '.join(failed) if failed else 'none ran'}"
    return "passed", ""


def overall_verdict(verdicts) -> str:
    """``passed`` only if every Run passed; else ``failed`` if one failed; else ``not_run``."""
    verdicts = list(verdicts)
    if verdicts and all(v == "passed" for v in verdicts):
        return "passed"
    return "failed" if "failed" in verdicts else "not_run"


def qualify(manifest: Manifest, wfc: Path, ctx: Context) -> dict:
    """Verify both Runs from the launch facts of the manifest; reads only."""
    evidence_text = manifest.data.get("evidence_repository")
    runs = manifest.data.get("runs") if isinstance(manifest.data.get("runs"), dict) else {}
    results = {}
    for key in VARIANT_KEYS:
        variant = _prepared_variant(
            manifest, key, "adapter", "base_commit", "checkout", "commission_id", "reviewer",
            "scope", "target", "title", "work_item_id", "worker")
        run = runs.get(key)
        checks: list[dict] = []
        facts: dict = {"archive": None, "archive_commit": None}
        started = isinstance(run, dict) and run.get("launched") \
            and run.get("exit_code") not in NOT_RUN_EXIT_CODES
        if started:
            if not isinstance(evidence_text, str):
                raise Refusal("manifest_incomplete", "the manifest names no Evidence repository")
            checks, facts = verify_run(key, variant, run, manifest.root, Path(evidence_text),
                                       wfc, ctx)
        verdict, reason = run_verdict(run, checks)
        results[key] = {"verdict": verdict, "reason": reason, "checks": checks, "facts": facts,
                        "run": run}
    return {"runs": results, "verdict": overall_verdict(r["verdict"] for r in results.values())}


def _print_qualification(qualification: dict) -> int:
    for key in VARIANT_KEYS:
        result = qualification["runs"][key]
        print(f"Q1-{key}")
        for item in result["checks"]:
            detail = f" -- {item['detail']}" if item["detail"] else ""
            print(f"  [{'PASS' if item['ok'] else 'FAIL'}] {item['id']} {item['name']}{detail}")
        reason = f" ({result['reason']})" if result["reason"] else ""
        print(f"  verdict: {result['verdict']}{reason}")
    print(f"RESULT: {qualification['verdict']}")
    return 0 if qualification["verdict"] == "passed" else HALT_EXIT_STATUS


def _qualification_json(qualification: dict) -> str:
    """The report of ``verify --json``: the verdicts and the checks, never a raw path."""
    return canonical_json({
        "verdict": qualification["verdict"],
        "runs": {key: {"verdict": r["verdict"], "reason": r["reason"], "checks": r["checks"]}
                 for key, r in qualification["runs"].items()},
    })


def verify_command(args, ctx: Context) -> tuple[Manifest, dict]:
    root = Path(args.root).resolve()
    manifest = Manifest.open(root)
    wfc = _wfc_executable(args.wfc, root)
    return manifest, qualify(manifest, wfc, ctx)


# ------------------------------------------------------------------- record

def build_record(data: dict, qualification: dict, tag_run_id: str | None) -> dict:
    """The qualification record (RPS-R41) from the manifest and the verification.

    No timestamp and no path outside a repository: the same facts give the same bytes.
    """
    files = data.get("files") or {}
    identity = data.get("identity") or {}
    runs = {}
    for key in VARIANT_KEYS:
        result = qualification["runs"][key]
        variant, run, facts = data["variants"][key], result["run"] or {}, result["facts"]
        runs[key] = {
            "adapter": variant["adapter"],
            "archive": facts["archive"],
            "archive_commit": facts["archive_commit"],
            "checks": [{"id": c["id"], "ok": c["ok"]} for c in result["checks"]],
            "commission_digest": run.get("commission_digest"),
            "commission_id": variant["commission_id"],
            "envelope_digest": run.get("envelope_digest"),
            "exit_code": run.get("exit_code"),
            "reason": result["reason"],
            "reviewer": variant["reviewer"],
            "run_id": run.get("run_id"),
            "verdict": result["verdict"],
            "work_item_id": variant["work_item_id"],
            "worker": variant["worker"],
        }
    return {
        "schema_version": 1,
        "kind": RECORD_KIND,
        "version": data["version"],
        "tag": data["tag"],
        "tagged_commit": data.get("tagged_commit"),
        "tag_run_id": tag_run_id,
        "artifacts": {kind: {"filename": (files.get(kind) or {}).get("filename"),
                             "sha256": (files.get(kind) or {}).get("sha256"),
                             "url": (files.get(kind) or {}).get("url")}
                      for kind in ("wheel", "sdist")},
        "identity": {"implementation_tree_sha256": identity.get("implementation_tree_sha256"),
                     "source_commit": identity.get("source_commit"),
                     "version": identity.get("version")},
        "runs": runs,
        "verdict": qualification["verdict"],
        "limitation": LIMITATION,
    }


def record_text(record: dict, *forbidden: str) -> str:
    """Canonical JSON of the record; a path of this machine in it is a refusal."""
    text = canonical_json(record)
    leaked = [value for value in forbidden if value and value in text]
    if _RECORD_ABSOLUTE_PATH.search(text) or leaked:
        raise Refusal("record_not_path_free", "the record would contain an absolute path; "
                      "a committed artifact names none")
    return text


def _ensure_release_repository(path: Path, root: Path, evidence: Path, manifest: Manifest,
                               ctx: Context) -> Path:
    """The release evidence repository: created once, owned by this tool, adopted by marker."""
    path = path.resolve()
    for other, name in ((root, "the Q1 root"), (evidence, "the Q1 Evidence repository")):
        if path == other or other in path.parents or path in other.parents:
            raise Refusal("release_repository_location", f"the release evidence repository must "
                          f"be persistent and separate from {name}")
    existed = path.exists()
    if existed:
        if not path.is_dir():
            raise Refusal("release_repository_invalid", f"not a directory: {path.name}")
        entries = set(os.listdir(path))
        if entries:
            marker = path / RELEASE_EVIDENCE_MARKER
            toplevel = _git_in(path, "rev-parse", "--show-toplevel").strip() \
                if (path / ".git").exists() else ""
            if (not marker.is_file() or marker.read_text(encoding="utf-8")
                    != RELEASE_EVIDENCE_MARKER_TEXT or Path(toplevel).resolve() != path):
                raise Refusal("release_repository_foreign", f"{path.name} is not a release "
                              "evidence repository of this tool (no marker); it is never written to")
            return path
    elif not path.parent.is_dir():
        raise Refusal("release_repository_invalid", f"parent directory does not exist: {path.parent}")
    manifest.add_resource(path, "release_evidence_repository", persistent=True, preexisting=existed)
    path.mkdir(exist_ok=True)
    _git_in(path, "init", "-q", "-b", BASE_REF)
    (path / RELEASE_EVIDENCE_MARKER).write_text(RELEASE_EVIDENCE_MARKER_TEXT, encoding="utf-8")
    _git_in(path, "add", "--", RELEASE_EVIDENCE_MARKER)
    _git_in(path, "commit", "-q", "-m", "chore(release-evidence): initialize the repository")
    return path


def write_record(repository: Path, record: dict, text: str) -> dict:
    """Write and commit the record; the same bytes again change nothing, other bytes refuse."""
    relative = f"{RECORD_DIR}/{record['tag']}/{RECORD_NAME}"
    path = repository / relative
    digest = sha256_hex(text.encode("utf-8"))
    if path.exists():
        if path.is_symlink() or path.read_text(encoding="utf-8") != text:
            raise Refusal("record_conflict", f"{relative} is committed with other content; a "
                          "committed record is never overwritten (a fresh attempt is the "
                          "maintainer's decision, halt H-09)")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    state = _git_in(repository, "status", "--porcelain", "--", relative).strip()
    if state:
        _git_in(repository, "add", "--", relative)
        _git_in(repository, "commit", "-q", "-m",
                f"chore(qualification): record Q1 {record['verdict']} for {record['tag']}\n\n"
                f"sha256 {digest}")
    commit = _git_in(repository, "log", "-1", "--format=%H", "--", relative).strip()
    return {"path": relative, "sha256": digest, "commit": commit, "written": bool(state)}


def record_command(args, ctx: Context, manifest: Manifest | None = None) -> tuple[dict, dict]:
    if args.tag_run_id is not None and not _TAG_RUN_ID.fullmatch(args.tag_run_id):
        raise Refusal("tag_run_id_invalid", "--tag-run-id reads the digits of the Actions run ID")
    root = Path(args.root).resolve()
    manifest = manifest or Manifest.open(root)
    wfc = _wfc_executable(args.wfc, root)
    qualification = qualify(manifest, wfc, ctx)
    evidence = Path(manifest.data["evidence_repository"]).resolve()
    record = build_record(manifest.data, qualification, args.tag_run_id)
    text = record_text(record, str(root), str(evidence),
                       str(Path(args.release_evidence_repository).resolve()))
    repository = _ensure_release_repository(args.release_evidence_repository, root, evidence,
                                            manifest, ctx)
    manifest.set("release_evidence_repository", str(repository))
    return qualification, write_record(repository, record, text)


def _print_record(written: dict) -> None:
    print(f"qualification record {written['path']} sha256 {written['sha256']} "
          f"commit {written['commit']} ({'written' if written['written'] else 'unchanged'})")


# -------------------------------------------------------------- status post

def _load_gate():
    """The gate script of the workflow: one definition of the context, the description
    and the status reader for both sides of the binding."""
    return _load_module("wfc_release_q1_gate", GATE_PATH)


def read_committed_record(repository: Path, tag: str) -> tuple[dict, str]:
    """``(record, sha256)`` of the record of ``tag`` as committed at HEAD of the release
    evidence repository; an uncommitted, changed or non-canonical record refuses."""
    path = Path(repository).resolve()
    marker = path / RELEASE_EVIDENCE_MARKER
    if (not path.is_dir() or marker.is_symlink() or not marker.is_file()
            or marker.read_text(encoding="utf-8") != RELEASE_EVIDENCE_MARKER_TEXT
            or Path(_git_in(path, "rev-parse", "--show-toplevel").strip()).resolve() != path):
        raise Refusal("release_repository_foreign", f"{path.name} is not a release evidence "
                      "repository of this tool (no marker)")
    relative = f"{RECORD_DIR}/{tag}/{RECORD_NAME}"
    try:
        raw = _git_bytes(path, "show", f"HEAD:{relative}")
    except Refusal as error:
        raise Refusal("record_not_committed", f"no committed qualification record {relative}; "
                      "a `success` is posted only for a committed record") from error
    if _git_in(path, "status", "--porcelain", "--", relative).strip():
        raise Refusal("record_not_committed", f"{relative} has uncommitted changes")
    try:
        text = raw.decode("utf-8")
        record = json.loads(text)
    except (UnicodeDecodeError, ValueError) as error:
        raise Refusal("record_invalid", f"{relative} is not JSON: {error}") from error
    if not isinstance(record, dict) or text != canonical_json(record):
        raise Refusal("record_invalid", f"{relative} is not the canonical JSON this tool writes")
    return record, sha256_hex(raw)


def qualified_digests(manifest: Manifest) -> dict:
    """The SHA-256 of the wheel and the sdist Q1 ran on: the manifest's, equal to the files."""
    files = manifest.data.get("files")
    digests = {}
    for kind in ("wheel", "sdist"):
        entry = files.get(kind) if isinstance(files, dict) else None
        if not isinstance(entry, dict) or not isinstance(entry.get("filename"), str) \
                or Path(entry["filename"]).name != entry["filename"] \
                or not _SHA256.fullmatch(str(entry.get("sha256"))):
            raise Refusal("manifest_incomplete", f"the manifest names no verified {kind}")
        path = manifest.root / FILES_DIR / entry["filename"]
        if path.is_symlink() or not path.is_file():
            raise Refusal("files_missing", f"{FILES_DIR}/{entry['filename']} is not in the root")
        actual = sha256_hex(path.read_bytes())
        if actual != entry["sha256"]:
            raise Refusal("digest_mismatch", f"{entry['filename']}: on disk {actual}, the "
                          f"manifest lists {entry['sha256']}")
        digests[kind] = actual
    return digests


def check_record_for_success(record: dict, data: dict, digests: dict) -> None:
    """A `success` needs a passed record of this tag and commit for exactly these bytes."""
    if record.get("kind") != RECORD_KIND or record.get("schema_version") != 1:
        raise Refusal("record_invalid", "not a qualification record of this tool")
    runs = record.get("runs") if isinstance(record.get("runs"), dict) else {}
    verdicts = {key: (runs.get(key) or {}).get("verdict") for key in VARIANT_KEYS}
    if record.get("verdict") != "passed" or set(runs) != set(VARIANT_KEYS) \
            or any(verdict != "passed" for verdict in verdicts.values()):
        raise Refusal("record_not_passed", f"the record's verdict is {record.get('verdict')!r} "
                      f"(runs: {verdicts}); a `success` is posted only for a passed "
                      "qualification (halt H-09)")
    for field in ("version", "tag", "tagged_commit"):
        if record.get(field) != data.get(field):
            raise Refusal("record_mismatch", f"the record's {field} {record.get(field)!r} is "
                          f"not the root's {data.get(field)!r}")
    artifacts = record.get("artifacts") if isinstance(record.get("artifacts"), dict) else {}
    recorded = {kind: (artifacts.get(kind) or {}).get("sha256") for kind in ("wheel", "sdist")}
    if recorded != digests:
        raise Refusal("record_digest_mismatch", f"the record names {recorded}, the qualified "
                      f"files are {digests} (identity mismatch)")


def status_post_decision(gate, state: str, statuses, account: str,
                         description: str) -> tuple[str, str, str]:
    """``(action, code, detail)``: action ``post``, ``skip`` (already posted) or ``refuse``.

    A `failure` or `error` of the context is final: after one, only the designated
    account's own final `failure` may still be posted. One `success` per commit, never
    after a `failure`, and a `pending` never follows a `success`.
    """
    ordered = gate.qualification_statuses(statuses)
    latest = ordered[0] if ordered else None
    own = [s for s in ordered if s.get("creator") == account]
    if state == "failure":
        if any(s.get("state") in gate.FAILURE_STATES for s in own):
            return "skip", "", f"a `failure` by {account} is already posted; it is final"
        return "post", "", ""
    final = [s for s in ordered if s.get("state") in gate.FAILURE_STATES]
    if final:
        return ("refuse", "status_final", f"a `{final[0].get('state')}` by "
                f"{final[0].get('creator')} is on the commit; it is final and is never followed "
                f"by `{state}`")
    is_latest_own = latest is not None and latest.get("creator") == account
    if state == "success":
        if any(s.get("state") == "success" for s in own):
            if is_latest_own and latest.get("state") == "success" \
                    and latest.get("description") == description:
                return "skip", "", f"`success` for these digests by {account} is already posted"
            return ("refuse", "status_conflict", f"{account} already posted a `success` that "
                    "is not the latest status or names other digests; never a second one")
        if any(s.get("state") != "pending" for s in own):
            return "refuse", "status_conflict", "an unexpected status by the account is on the commit"
        return "post", "", ""
    if any(s.get("state") != "pending" for s in own):
        return ("refuse", "status_conflict", f"{account} already posted a status other than "
                "`pending`; a `pending` never follows it")
    if is_latest_own and latest.get("state") == "pending" \
            and latest.get("description") == description:
        return "skip", "", f"`pending` by {account} is already the latest status"
    return "post", "", ""


def status_target_url(profile: dict, version: str) -> str:
    """The project page of the version on the index Q1 fetched from (TestPyPI)."""
    parts = urllib.parse.urlsplit(profile["index_url"])
    return (f"{parts.scheme}://{parts.netloc}/project/{urllib.parse.quote(profile['project'])}/"
            f"{urllib.parse.quote(version)}/")


def post_status_command(args, ctx: Context, profile: dict) -> int:
    gate = _load_gate()
    if gate.account_decision(args.status_account) is not None:
        raise Refusal("status_account_invalid", "--status-account names the designated "
                      "account's GitHub login")
    if not gate.REPOSITORY_NAME.fullmatch(args.github_repo):
        raise Refusal("github_repo_invalid", f"--github-repo reads OWNER/NAME: {args.github_repo!r}")
    _check_url(args.api_url)
    if args.state == "failure" and not args.abandoned:
        raise Refusal("abandonment_not_confirmed", "a `failure` is final for the version; it is "
                      "posted only after the maintainer abandoned the version (--abandoned)")
    if args.state != "success" and args.release_evidence_repository is not None:
        raise Refusal("usage", "--release-evidence-repository belongs to --state success")
    root = Path(args.root).resolve()
    manifest = Manifest.open(root)
    data = manifest.data
    version, tag, commit = data.get("version"), data.get("tag"), data.get("tagged_commit")
    if not isinstance(version, str) or not _VERSION.fullmatch(version) or tag != f"v{version}" \
            or not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise Refusal("manifest_incomplete", "the manifest names no version, tag and tagged commit")
    if args.state == "success":
        if args.release_evidence_repository is None:
            raise Refusal("record_not_committed", "--state success needs "
                          "--release-evidence-repository, the repository of the record")
        digests = qualified_digests(manifest)
        record, record_sha256 = read_committed_record(args.release_evidence_repository, tag)
        check_record_for_success(record, data, digests)
        text = None
        print(f"qualification record of {tag}: verdict passed, sha256 {record_sha256}")
    elif args.state == "pending":
        text = f"Q1 running for {version}"
    else:
        text = f"Q1 failed for {version}; the version is abandoned"
    try:
        description = gate.success_description(digests) if text is None \
            else gate.check_description(text)
    except ValueError as error:
        raise Refusal("description_invalid", str(error)) from error

    token, source = status_token(args, ctx)
    if token is None and not args.dry_run:
        raise Refusal("token_missing", f"no statuses token in {source} (halt H-12: the "
                      "maintainer provisions or renews it, MR-3)")
    try:
        return _post_status(args, ctx, profile, gate, commit, version, description, token, source)
    except Refusal as refusal:
        raise Refusal(refusal.code, _load_credential().mask(refusal.detail, token)) from None


def status_token(args, ctx: Context) -> tuple[str | None, str]:
    """``(token, source)``: from ``--token-file`` (checked, read by this tool) or from the
    environment variable of ``--token-env``; never both."""
    if args.token_file is not None:
        if args.token_env is not None:
            raise Refusal("token_source_ambiguous", "--token-file and --token-env name two "
                          "sources of the statuses token; give one")
        credential = _load_credential()
        try:
            token, _ = credential.read_token_file(args.token_file)
        except credential.CredentialRefusal as refusal:
            raise Refusal(refusal.code, f"{refusal.detail}; nothing was posted (halt H-12)") \
                from None
        return token, "the token file"
    name = args.token_env or DEFAULT_STATUS_TOKEN_ENV
    return ctx.environ.get(name) or None, f"${name}"


def _post_status(args, ctx: Context, profile: dict, gate, commit: str, version: str,
                 description: str, token: str | None, source: str) -> int:
    def fetch(url: str, headers: dict):
        try:
            return gate.Response(*ctx.request("GET", url, headers, None))
        except Refusal as error:
            raise gate.FetchError(error.detail) from error

    def redact(text: str) -> str:
        return _load_credential().mask(text, token)

    reader = gate.Reader(fetch, api_url=args.api_url, repository=args.github_repo, token=token)
    statuses = reader.statuses(commit)
    if not statuses.ok:
        raise Refusal("statuses_unreadable", f"{statuses.detail}; nothing is posted on an "
                      "unread state")
    action, code, detail = status_post_decision(gate, args.state, statuses.value,
                                                args.status_account, description)
    if action == "refuse":
        raise Refusal(code, detail)
    if action == "skip":
        print(redact(f"post-status: nothing to post: {detail}"))
        return 0
    url = f"{args.api_url.rstrip('/')}/repos/{args.github_repo}/statuses/{commit}"
    body = {"context": gate.STATUS_CONTEXT, "description": description, "state": args.state,
            "target_url": status_target_url(profile, version)}
    if args.dry_run:
        print(f"post-status (dry run): would POST {url}")
        sys.stdout.write(canonical_json(body))
        state = "read and checked" if args.token_file is not None else \
            ("set" if token else "not set")
        print(f"token: {source} is {state}; nothing was posted")
        return 0
    headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
               "Content-Type": "application/json", "User-Agent": "wfc-release-q1",
               "X-GitHub-Api-Version": "2022-11-28"}
    status, _, raw = ctx.request("POST", url, headers,
                                 json.dumps(body, sort_keys=True).encode("utf-8"))
    try:
        answer = json.loads(raw.decode("utf-8")) if raw else None
    except (UnicodeDecodeError, ValueError):
        answer = None
    if status != 201:
        message = answer.get("message") if isinstance(answer, dict) else None
        raise Refusal("status_post_failed", redact(
            f"HTTP {status}{f': {_tail(str(message), 200)}' if message else ''} (halt H-12; "
            "nothing was posted)"))
    answer = answer if isinstance(answer, dict) else {}
    creator = answer.get("creator").get("login") if isinstance(answer.get("creator"), dict) \
        else None
    if creator != args.status_account:
        raise Refusal("status_creator_mismatch", f"the status was posted by {creator!r}, not by "
                      f"the designated account {args.status_account}; the gate refuses it")
    if any(answer.get(key) != body[key] for key in ("context", "description", "state")):
        raise Refusal("status_post_unexpected", "GitHub answered with another status than the "
                      "one posted")
    print(redact(f"post-status: posted `{args.state}` on {commit} by {creator}: {description}"))
    return 0


# ----------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wfc_release_q1.py", description=__doc__.split("\n\n")[0],
        epilog=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p, *, release: bool):
        p.add_argument("--profile", type=Path, default=PROFILE_PATH,
                       help="the Q1 profile (default: scripts/wfc_release_q1_profile.yaml)")
        if release:
            p.add_argument("--version", required=True, help="the release version, e.g. 0.1.0b4")
            p.add_argument("--root", required=True, type=Path,
                           help="directory to create for this preparation (new or empty)")
            p.add_argument("--index-url", default=None,
                           help="base of the index JSON API (default: the profile's, TestPyPI)")
            p.add_argument("--expect-sha256", action="append", default=[], metavar="KIND=HEX",
                           help="require a file's SHA-256, KIND being wheel or sdist (repeatable)")

    probe = sub.add_parser("probe", help="check the Q1 prerequisites; creates nothing")
    common(probe, release=False)
    probe.add_argument("--claude", default=None, help="the Claude CLI executable (default: on PATH)")
    probe.add_argument("--codex", default=None, help="the Codex CLI executable (default: on PATH)")
    probe.add_argument("--wfc", default=None, help="also read this wfc build's identity")
    probe.add_argument("--token-file", type=Path, default=None, metavar="PATH",
                       help="also check this ES-7 token file and, read-only, the external G7 "
                            "prerequisites on GitHub")
    probe.add_argument("--status-account", default=None, metavar="LOGIN",
                       help="the account the release order names (compared with the token)")
    probe.add_argument("--github-repo", default=DEFAULT_GITHUB_REPOSITORY, metavar="OWNER/NAME",
                       help="the repository of the release (default: %(default)s)")
    probe.add_argument("--read-token-env", default=DEFAULT_READ_TOKEN_ENV,
                       metavar="NAME", help="the variable of the optional GitHub read token "
                       "(variable and environment reads; default: %(default)s)")
    probe.add_argument("--settings-confirmed", action="store_true",
                       help="the release order carries the settings sentence: it carries an "
                            "unreadable variable, environment or expiry (never satisfies it)")

    fetch = sub.add_parser("fetch", help="download and verify the two files of the index")
    common(fetch, release=True)

    prepare = sub.add_parser("prepare", help="prepare both Q1 consumers on the published files")
    common(prepare, release=True)
    prepare.add_argument("--evidence-repository", required=True, type=Path, metavar="PATH",
                         help="the persistent Q1 Evidence repository, outside --root")
    prepare.add_argument("--repository", type=Path, default=ROOT,
                         help="the repository holding the tag (default: this checkout)")
    prepare.add_argument("--expect-tree-sha256", default=None, metavar="HEX",
                         help="compare the installed identity with this digest instead of the one "
                              "computed from the tagged commit (recorded as `explicit`; for a "
                              "digest taken from the wheel built locally from the tag)")
    prepare.add_argument("--bundle", type=Path, default=None,
                         help="the offline dependency bundle (scripts/wfc_test_inputs.py)")
    prepare.add_argument("--inputs-profile", default=None,
                         help="the bundle's profile id, e.g. cp313-linux-x86_64")
    prepare.add_argument("--python", default=None, help="the interpreter for the venv")

    def prepared(p, *, launch: bool, record: bool):
        p.add_argument("--root", required=True, type=Path,
                       help="the Q1 root `prepare` created (holds q1-manifest.json)")
        p.add_argument("--wfc", default=None,
                       help="the wfc executable (default: the venv of the root, i.e. the "
                            "published wheel)")
        if launch:
            p.add_argument("--claude", default=None,
                           help="the Claude CLI executable (default: on PATH)")
            p.add_argument("--codex", default=None,
                           help="the Codex CLI executable (default: on PATH)")
            p.add_argument("--hop-timeout-seconds", type=int, default=HOP_TIMEOUT_SECONDS,
                           help="`wfc run` per-Hop cap (default: %(default)s)")
        if record:
            p.add_argument("--release-evidence-repository", required=True, type=Path,
                           metavar="PATH", help="the persistent release evidence repository "
                           "this tool owns (created once; never WFC's Evidence repository)")
            p.add_argument("--tag-run-id", default=None, metavar="DIGITS",
                           help="the Actions run ID of the tag run, recorded as given")

    launch = sub.add_parser("launch", help="run Q1-A, then Q1-B, under the release order")
    prepared(launch, launch=True, record=False)
    verify = sub.add_parser("verify", help="check both Runs read-only; writes nothing")
    prepared(verify, launch=False, record=False)
    verify.add_argument("--json", action="store_true", help="print the report as canonical JSON")
    record = sub.add_parser("record", help="verify both Runs and commit the qualification record")
    prepared(record, launch=False, record=True)
    run = sub.add_parser("run", help="launch, verify and record, in that order")
    prepared(run, launch=True, record=True)

    post = sub.add_parser("post-status", help="post the qualification status on the tagged "
                          "commit (pending, success or failure)")
    common(post, release=False)
    post.add_argument("--root", required=True, type=Path,
                      help="the Q1 root `prepare` created (holds q1-manifest.json)")
    post.add_argument("--state", required=True, choices=STATUS_STATES,
                      help="pending at the start of Q1; success for a committed passed record; "
                           "failure only with --abandoned")
    post.add_argument("--status-account", required=True, metavar="LOGIN",
                      help="the designated account the gate accepts (the repository variable)")
    post.add_argument("--release-evidence-repository", type=Path, default=None, metavar="PATH",
                      help="the release evidence repository holding the record (--state success)")
    post.add_argument("--abandoned", action="store_true",
                      help="confirm that the maintainer abandoned the version (--state failure)")
    post.add_argument("--github-repo", default=DEFAULT_GITHUB_REPOSITORY, metavar="OWNER/NAME",
                      help="the repository of the tagged commit (default: %(default)s)")
    post.add_argument("--api-url", default=DEFAULT_GITHUB_API,
                      help="the GitHub API (default: %(default)s)")
    post.add_argument("--token-env", default=None, metavar="NAME",
                      help="the environment variable holding the statuses token; the token is "
                           f"never printed (default: {DEFAULT_STATUS_TOKEN_ENV})")
    post.add_argument("--token-file", type=Path, default=None, metavar="PATH",
                      help="read the statuses token from this owner-only file outside every "
                           "Git work tree instead (not with --token-env)")
    post.add_argument("--dry-run", action="store_true",
                      help="print the call it would make; post nothing")
    return parser


def _print_probe(checks: list, *, credential_checked: bool = True) -> int:
    refused = 0
    for check in checks:
        if check.unread:
            refused += not check.ok
            print(f"UNREAD   {check.name} [{check.code}]: {check.detail}")
        elif check.ok:
            print(f"ok       {check.name}" + (f": {check.detail}" if check.detail else ""))
        else:
            refused += 1
            print(f"REFUSED  {check.name} [{check.code}]: {check.detail}")
    if not credential_checked:
        print("not checked: the ES-7 statuses credential and the external G7 prerequisites "
              "(give --token-file; `make release-q1-probe RELEASE_STATUS_TOKEN_FILE=<path>`)")
    print("probe passed" if not refused else f"probe refused: {refused} check(s) failed")
    return 1 if refused else 0


def _probe_command(args, ctx: Context, profile: dict) -> int:
    if args.token_file is not None:
        gate = _load_gate()
        if args.status_account is not None \
                and gate.account_decision(args.status_account) is not None:
            raise Refusal("status_account_invalid", "--status-account names the designated "
                          "account's GitHub login")
        if not gate.REPOSITORY_NAME.fullmatch(args.github_repo):
            raise Refusal("github_repo_invalid",
                          f"--github-repo reads OWNER/NAME: {args.github_repo!r}")
    executables = {"claude_cli": args.claude, "codex_cli": args.codex}
    checks = run_probe(profile, ctx, executables=executables, wfc=args.wfc)
    if args.token_file is None:
        return _print_probe(checks, credential_checked=False)
    checks += run_credential_probe(args.token_file, ctx, github_repo=args.github_repo,
                                   status_account=args.status_account,
                                   read_token_env=args.read_token_env,
                                   settings_confirmed=args.settings_confirmed)
    return _print_probe(checks)


def main(argv=None, ctx: Context | None = None) -> int:
    args = build_parser().parse_args(argv)
    ctx = ctx or Context()
    try:
        if args.command in ("launch", "verify", "record", "run"):
            return _prepared_command(args, ctx)
        profile = load_profile(args.profile)
        if args.command == "post-status":
            return post_status_command(args, ctx, profile)
        if args.command == "probe":
            return _probe_command(args, ctx, profile)
        manifest = (fetch_command if args.command == "fetch" else prepare_command)(args, ctx, profile)
    except Refusal as refusal:
        return _refused(args, refusal.code, refusal.detail)
    except OSError as error:
        return _refused(args, "io_error", str(error))
    if args.command == "fetch":
        for kind, record in manifest.data["files"].items():
            print(f"{kind}: {record['filename']} sha256 {record['sha256']}")
    else:
        for key, record in manifest.data["variants"].items():
            print(f"Q1-{key}: {record['commission_id']} ready to launch in {record['checkout']} "
                  f"(request {record['request']})")
        print(f"manifest: {manifest.path}")
    return 0


def _refused(args, code: str, detail: str) -> int:
    print(f"wfc_release_q1: refused ({code}): {detail}", file=sys.stderr)
    creates = hasattr(args, "root") and args.command != "post-status"
    listed = Path(getattr(args, "root", "")) / MANIFEST_NAME if creates else None
    if listed is not None and listed.is_file():
        print(f"resources created so far are listed in {listed}", file=sys.stderr)
    return 1


def _prepared_command(args, ctx: Context) -> int:
    """launch, verify, record and run: the commands of a prepared root."""
    if args.command == "verify":
        _, qualification = verify_command(args, ctx)
        if args.json:
            sys.stdout.write(_qualification_json(qualification))
            return 0 if qualification["verdict"] == "passed" else HALT_EXIT_STATUS
        return _print_qualification(qualification)
    manifest = None
    if args.command in ("launch", "run"):
        manifest = launch_command(args, ctx)
        status = _print_launch(manifest)
        if args.command == "launch":
            return status
    qualification, written = record_command(args, ctx, manifest)
    code = _print_qualification(qualification)
    _print_record(written)
    return code


if __name__ == "__main__":
    sys.exit(main())
