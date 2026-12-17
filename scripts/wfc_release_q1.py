#!/usr/bin/env python3
"""Q1 preparation and probe for the release qualification (RPS-WI-02).

Q1 is the consumer smoke qualification of a release: two minimal WFC Runs, one
per provider adapter (variants A and B), on exactly the files the tag run
published on TestPyPI. This tool makes the preparation of both Runs
versioned, derived and drift-free; it never starts a Run and never changes
anything outside the directories it is told to create.

Subcommands (offline except where the index or a provider is named):

  probe    Check the Q1 prerequisites before a tag is spent: the provider CLIs,
           the absence of Git clean/process filters, the state directory of
           the Codex session, and one minimal call per model of the profile.
           It reads the profile only; it creates nothing. Usable on the local
           build before the tag (add --wfc to also read that build's identity).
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

Everything the tool creates is listed in ROOT/q1-manifest.json *before* it is
created, so a refusal leaves only listed resources. The tool removes nothing.
Every provider adapter, model and reasoning level comes from the profile
(scripts/wfc_release_q1_profile.yaml); the tool never substitutes one.

Exit status: 0 success, 1 a named refusal (`refused (CODE): detail` on stderr),
2 a usage error. Requires PyYAML (a dependency of WFC itself) and Git.

Drivers of the installed `wfc` CLI (Front Door docs-sync, RPS-R66): `--version
--json`, `init` (through the kit), `prepare-checkout`, `request`, `plan`.
"""

from __future__ import annotations

import argparse
import contextlib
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

MANIFEST_NAME = "q1-manifest.json"
FILES_DIR = "files"
VENV_DIR = "venv"
CONSUMERS_DIR = "consumers"
CONFIG_PATH = ".wfc/config.yaml"
PACKAGE_PATH = "src/workflow_coordinator"
BASE_REF = "main"

# The provider adapters the profile may name, and the executable each one is
# looked up by. These are adapter protocol names, never model identifiers.
ADAPTER_EXECUTABLES = {"claude_cli": "claude", "codex_cli": "codex"}
VARIANT_KEYS = ("A", "B")
MODEL_PROBE_PROMPT = "Reply with the single word OK."
MODEL_PROBE_TIMEOUT_SECONDS = 180
STEP_TIMEOUT_SECONDS = 900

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
_DROPPED_ENVIRONMENT = frozenset({"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "WFC_BIN"})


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


class Context:
    """Every effect the tool has on the outside, injectable for offline tests."""

    def __init__(self, *, run=default_run, fetch=default_fetch, which=shutil.which,
                 environ=None, verify_bundle=_verify_bundle):
        self.run = run
        self.fetch = fetch
        self.which = which
        self.environ = dict(os.environ if environ is None else environ)
        self.verify_bundle = verify_bundle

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
        "scratch": manifest.rel(scratch),
        "target": derived["target"],
        "task": manifest.rel(task_path),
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
    return parser


def _print_probe(checks: list) -> int:
    refused = 0
    for check in checks:
        if check.ok:
            print(f"ok       {check.name}" + (f": {check.detail}" if check.detail else ""))
        else:
            refused += 1
            print(f"REFUSED  {check.name} [{check.code}]: {check.detail}")
    print("probe passed" if not refused else f"probe refused: {refused} check(s) failed")
    return 1 if refused else 0


def main(argv=None, ctx: Context | None = None) -> int:
    args = build_parser().parse_args(argv)
    ctx = ctx or Context()
    try:
        profile = load_profile(args.profile)
        if args.command == "probe":
            executables = {"claude_cli": args.claude, "codex_cli": args.codex}
            return _print_probe(run_probe(profile, ctx, executables=executables, wfc=args.wfc))
        manifest = (fetch_command if args.command == "fetch" else prepare_command)(args, ctx, profile)
    except Refusal as refusal:
        print(f"wfc_release_q1: refused ({refusal.code}): {refusal.detail}", file=sys.stderr)
        listed = Path(getattr(args, "root", "")) / MANIFEST_NAME if hasattr(args, "root") else None
        if listed is not None and listed.is_file():
            print(f"resources created so far are listed in {listed}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"wfc_release_q1: refused (io_error): {error}", file=sys.stderr)
        return 1
    if args.command == "fetch":
        for kind, record in manifest.data["files"].items():
            print(f"{kind}: {record['filename']} sha256 {record['sha256']}")
    else:
        for key, record in manifest.data["variants"].items():
            print(f"Q1-{key}: {record['commission_id']} ready to launch in {record['checkout']} "
                  f"(request {record['request']})")
        print(f"manifest: {manifest.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
