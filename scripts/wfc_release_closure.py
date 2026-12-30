#!/usr/bin/env python3
"""Release-closure automation: verify, record, clean up (RPS-WI-07).

The Operator-side steps after the publication of a release (target process,
"Post-publication closure"): the verification of what was published (S14), the
Commission input of the release-record Run (S15) and the removal of the
resources the release created (S16). Nothing here runs in CI (RPS-R68): the
checks retry inside a bounded window, outside the pipeline. The tool performs
no push, tag, publication or upload and writes nothing to any index or to
GitHub: its only network access is GET, through the one injectable fetcher of
``scripts/wfc_release_facts.py`` (RPS-WI-04), and its only effects on disk are
the ones named below, inside the release scratch root.

The *release scratch root* is the Q1 root of ``scripts/wfc_release_q1.py``: the
directory that holds ``q1-manifest.json``, the resource manifest (RPS-R55).
Everything this tool creates below the root is listed in that manifest before it
is created; cleanup removes exactly what the manifest lists and nothing else.

Subcommands:

  verify-published  Read-only towards the world; creates ``ROOT/closure`` (listed
                    first in the manifest) for downloads, one venv and an isolated
                    home. With ``--record`` (the committed qualification record,
                    whose verdict must be ``passed`` for this version) it checks,
                    in this order, with bounded retries for propagation:
                      V01 pypi_listing        PyPI's JSON API lists exactly the wheel
                                              and the sdist, with the recorded SHA-256
                      V02 testpypi_listing    TestPyPI lists the same files, same SHA-256
                      V03 release_assets      the GitHub Release of the tag is published
                                              (not a draft) and holds exactly the wheel,
                                              the sdist and SHA256SUMS.txt; a digest the
                                              API lists equals the record
                      V04 release_checksums   SHA256SUMS.txt lists exactly the two files
                                              with the recorded SHA-256
                      V05..V07 download_*     the files downloaded from PyPI, TestPyPI
                                              and the Release hash equal to the record
                      V08 dist_audit          scripts/wfc_dist_audit.py passes over the
                                              PyPI downloads
                      V09 install_identity    `pip install --pre workflow-coordinator==V`
                                              from PyPI into a fresh venv; `wfc --version
                                              --json` reports the version, no
                                              source_commit and the recorded
                                              implementation_tree_sha256
                      V10 skill_install       `wfc skill install` for claude and codex
                                              into an isolated directory, then `wfc
                                              skill status` reports `current` at V
                    A check whose evidence is missing or unreadable, or whose
                    install fails, is *retried* every --interval seconds until
                    --window seconds have passed (index and CDN propagation). A
                    value that is present and *different* (another SHA-256, an extra
                    file, a draft Release, a wrong identity) is a *mismatch*: it
                    halts at once and is named; no wait turns it into a pass. A check
                    that passed is not repeated. Exit 0: all checks passed. Exit 3:
                    halt H-17, status `exhausted` (still failing after the window) or
                    `failed` (a mismatch). The report (checks, status, attempts) is
                    printed (--json: canonical JSON) and written to
                    ROOT/closure/verification.json; the Operator records its
                    `status` as closure.verification.status in the release ledger.
  record-task       Write the Commission input (the task text) of the release-record
                    Run from scripts/wfc_release_record_task.md: the labelled fact
                    table (the five evidence classes of the release chapters, plus
                    the Operator-side class; RPS-R67), the digest table and the
                    qualification record verbatim with its SHA-256 (the G7 evidence is
                    held in the repository). Facts come from local Git (read-only
                    commands), the same readers as verify-published, the record, the
                    passed verification report (--verification, default
                    ROOT/closure/verification.json) and, when given, the release
                    ledger (its `order` is the only class-3 content). A fact that
                    cannot be read becomes a class-5 row, never a guess. People and
                    accounts are never named, no absolute path appears (a refusal
                    otherwise), and the same facts give the same bytes. The program is
                    robust@v2 (independent review); the scope is the chapter, the
                    history README and the two review artifacts. --output writes a
                    new file (a different existing file is never overwritten); without
                    it the text goes to standard output.
  cleanup           Remove exactly the entries of the manifest that are not
                    persistent. --dry-run is the default and removes nothing;
                    --execute removes. All entries are validated first and nothing is
                    removed if any is refused (halt H-19, exit 3): a path that is not
                    a manifest entry (--only names entries and each must be one), an
                    entry that is absolute, climbs out with `..`, resolves outside the
                    release scratch root (also through a symbolic link), is the root
                    itself, or is, holds or lies within an Evidence repository or the
                    release evidence repository (persistent entries, the manifest's
                    `evidence_repository`, the kinds `evidence_repository` and
                    `release_evidence_repository`, and every --protect PATH). Persistent
                    entries are kept and reported. The root, the manifest and the
                    persistent repositories stay. The report lists `removed` (the
                    manifest's `path` strings, which the Operator records as
                    closure.cleanup.removed), `absent`, `kept` and `refused`.
                    Without --only it also removes each ES-7 token file registered
                    with register-credential, and only if it is still the
                    registered file (same device and inode) with the safe
                    properties of scripts/wfc_release_credential.py; a changed or
                    unsafe file is refused and left in place (H-19). Its section
                    `credential` (token files, expiry, the open item) is the
                    completion report's input for ES-7: the expiry, or `unknown`,
                    and the maintainer's revoke-or-continue decision, always open
                    until the ledger records it as closure.credential.
  register          List a path in the manifest *before* it is created (for the
                    record and archive checkouts and their scratch, which the Operator
                    creates with `wfc prepare-checkout`): PATH must lie inside the
                    root, below it, and is never persistent.
  register-credential
                    Name the ES-7 token file of this release for cleanup: the file
                    must have the safe properties (owner-only regular file outside
                    every Git work tree); its location, device and inode and the
                    --expiry date (YYYY-MM-DD, optional) are listed under
                    `credentials` in the manifest. The content is never read.

The GitHub read token is taken from the variable named by --token-env (default
WFC_RELEASE_GITHUB_READ_TOKEN) and is sent only to api.github.com, never printed.
Subprocesses (venv, pip, wfc) run with a closed environment: PATH, locale, proxy
and certificate variables, and a HOME below ROOT/closure; no token reaches them.

Exit status: 0 success (cleanup: the plan was valid; dry run or executed), 1 a named
refusal (`refused (CODE): detail` on stderr), 2 a usage error, 3 a halt (verify-
published H-17; cleanup H-19). Standard library only, except that the readers it
shares with scripts/wfc_release_state.py are those of scripts/wfc_release_facts.py
and the token-file checks are those of scripts/wfc_release_credential.py.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, NamedTuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TEMPLATE_PATH = HERE / "wfc_release_record_task.md"
AUDIT_PATH = HERE / "wfc_dist_audit.py"


def _load_sibling(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_facts():
    return _load_sibling("wfc_release_facts")


F = _load_facts()
# The token-file checks; this tool inspects and removes the registered file, never reads it.
C = _load_sibling("wfc_release_credential")

MANIFEST_NAME = "q1-manifest.json"
CREDENTIALS_KEY = "credentials"
CLOSURE_DIR = "closure"
VERIFICATION_NAME = "verification.json"
RECORD_KIND = "wfc-release-qualification-record"
PROGRAM = "robust@v2"
HALT_EXIT_STATUS = 3
DEFAULT_WINDOW_SECONDS = 900.0
DEFAULT_INTERVAL_SECONDS = 30.0
MAX_WINDOW_SECONDS = 3 * 3600.0
STEP_TIMEOUT_SECONDS = 900
DEFAULT_PIP_INDEX = "https://pypi.org/simple/"
SKILL_HOSTS = ("claude", "codex")
PROTECTED_KINDS = frozenset({"evidence_repository", "release_evidence_repository"})
DETAIL_LIMIT = 300

_SHA256 = re.compile(r"[0-9a-f]{64}")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?")
_KIND = re.compile(r"[a-z][a-z0-9_]*")
_ABSOLUTE_PATH = re.compile(
    r"(?<![\w.:/-])/(?:home|Users|root|tmp|var|private|mnt|media|srv|run|opt|usr|etc)/"
)
_MARKER = re.compile(r"@@([A-Z0-9_]+)@@")
_CHAPTER = re.compile(r"^(\d+)([a-z]?)-.*\.adoc$")
_CHAPTER_NUMBER = re.compile(r"[0-9]+[a-z]?")

PASS, RETRY, FAIL = "pass", "retry", "fail"


class Refusal(Exception):
    """A named refusal: a stable ``code`` and a human ``detail``."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(data) -> str:
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def _tail(text: str, limit: int = DETAIL_LIMIT) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else "..." + text[-limit:]


def _short(sha: str | None) -> str:
    return sha[:12] if isinstance(sha, str) else "-"


# ------------------------------------------------------------------- manifest

class RootManifest:
    """The Q1 resource manifest of the release scratch root: read, and append entries.

    Only ``resources`` entries and the registered ES-7 token files (``credentials``,
    outside the root and never a resource) are added; every other key stays as the Q1
    tool wrote it.
    """

    def __init__(self, root: Path, data: dict):
        self.root = root
        self.path = root / MANIFEST_NAME
        self.data = data

    @classmethod
    def open(cls, root: Path) -> "RootManifest":
        root = Path(root)
        if not root.is_dir():
            raise Refusal("root_invalid", "the release scratch root is not a directory")
        root = Path(os.path.realpath(root))
        path = root / MANIFEST_NAME
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise Refusal("manifest_unreadable", f"{MANIFEST_NAME}: {error}") from error
        if not isinstance(data, dict) or not isinstance(data.get("resources"), list):
            raise Refusal("manifest_invalid", f"{MANIFEST_NAME} holds no resource list")
        return cls(root, data)

    @property
    def version(self) -> str | None:
        return self.data.get("version")

    def listed(self, relative: str) -> bool:
        return any(isinstance(r, dict) and r.get("path") == relative
                   for r in self.data["resources"])

    def relative(self, path: Path) -> str:
        """The manifest form of a path inside the root; a refusal for any other."""
        inside = _inside_root(self.root, path)
        if inside is None:
            raise Refusal("outside_root", "a path outside the release scratch root is never "
                          "listed or created")
        return inside

    def register(self, path: Path, kind: str) -> str:
        """List ``path`` before it is created; listed twice is listed once."""
        relative = self.relative(path)
        if not _KIND.fullmatch(kind) or kind in PROTECTED_KINDS:
            raise Refusal("kind_invalid", f"{kind!r} is not a kind a closure resource may have")
        if not self.listed(relative):
            self.data["resources"].append({"kind": kind, "path": relative, "persistent": False})
            self._save()
        return relative

    @property
    def credentials(self) -> list:
        """The registered ES-7 token files: ``{"token_file", "device", "inode", "expiry"}``."""
        entries = self.data.get(CREDENTIALS_KEY)
        return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []

    def register_credential(self, path: Path, expiry: str | None) -> dict:
        """List the token file the maintainer named for this release, after checking that it
        has the safe properties; the same file again only updates the expiry."""
        try:
            checked = C.inspect_token_file(path)
        except C.CredentialRefusal as refusal:
            raise Refusal(refusal.code, refusal.detail) from None
        if expiry is not None:
            date = C.parse_expiry(expiry)
            if date is None or date.isoformat() != expiry:
                raise Refusal("expiry_invalid", f"--expiry reads YYYY-MM-DD: {expiry!r}")
        entry = {"token_file": str(checked.path), "device": checked.device,
                 "inode": checked.inode, "expiry": expiry}
        entries = [e for e in self.credentials if e.get("token_file") != entry["token_file"]]
        self.data[CREDENTIALS_KEY] = [*entries, entry]
        self._save()
        return entry

    def _save(self) -> None:
        temporary = self.root / f".{MANIFEST_NAME}.tmp"
        temporary.write_text(canonical_json(self.data), encoding="utf-8")
        os.replace(temporary, self.path)


def _inside_root(root: Path, candidate: Path) -> str | None:
    """The POSIX path of ``candidate`` relative to ``root``, or None.

    The parent chain is resolved (a symbolic link may not lead out of the root); the last
    component is not followed, so a link is addressed itself. The root itself is not inside.
    """
    candidate = Path(candidate)
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = Path(os.path.realpath(candidate.parent)) / candidate.name
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        return None
    if not relative.parts or ".." in relative.parts:
        return None
    return relative.as_posix()


# --------------------------------------------------------------------- record

@dataclass(frozen=True)
class Qualified:
    """What the committed qualification record says was qualified."""

    version: str
    tag: str
    tagged_commit: str | None
    files: dict           # kind -> {"filename", "sha256"}
    tree_sha256: str | None
    source_commit: object
    sha256: str           # of the record file's bytes
    text: str
    data: dict


def read_record(path: Path, version: str) -> Qualified:
    """The qualification record of ``version``; a verdict other than ``passed`` is a refusal."""
    try:
        raw = Path(path).read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as error:
        raise Refusal("record_unreadable", f"the qualification record: {error}") from error
    if not isinstance(data, dict) or data.get("kind") != RECORD_KIND \
            or data.get("schema_version") != 1:
        raise Refusal("record_invalid", "not a qualification record of scripts/wfc_release_q1.py")
    if data.get("version") != version:
        raise Refusal("record_version_mismatch", f"the record is for {data.get('version')!r}, "
                      f"not {version}")
    if data.get("verdict") != "passed":
        raise Refusal("record_not_passed", f"the record's verdict is {data.get('verdict')!r}; "
                      "a release that did not qualify is not verified or recorded here")
    artifacts = data.get("artifacts") if isinstance(data.get("artifacts"), dict) else {}
    files = {}
    for kind in ("wheel", "sdist"):
        entry = artifacts.get(kind) if isinstance(artifacts.get(kind), dict) else {}
        filename, digest = entry.get("filename"), entry.get("sha256")
        if not isinstance(filename, str) or Path(filename).name != filename \
                or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise Refusal("record_invalid", f"the record names no usable {kind} (file name and "
                          "SHA-256)")
        files[kind] = {"filename": filename, "sha256": digest}
    if files["wheel"]["sha256"] == files["sdist"]["sha256"]:
        raise Refusal("record_invalid", "the record gives the wheel and the sdist one digest")
    identity = data.get("identity") if isinstance(data.get("identity"), dict) else {}
    tree = identity.get("implementation_tree_sha256")
    return Qualified(version=version, tag=str(data.get("tag") or f"v{version}"),
                     tagged_commit=data.get("tagged_commit"), files=files,
                     tree_sha256=tree if isinstance(tree, str) and _SHA256.fullmatch(tree) else None,
                     source_commit=identity.get("source_commit"), sha256=sha256_hex(raw),
                     text=raw.decode("utf-8"), data=data)


# ---------------------------------------------------------------- verification

class Outcome(NamedTuple):
    status: str       # PASS, RETRY (evidence not there yet), FAIL (a mismatch)
    detail: str


@dataclass
class CheckState:
    id: str
    name: str
    after: tuple = ()
    status: str = "pending"      # pending, retrying, passed, failed
    detail: str = ""
    attempts: int = 0


@dataclass
class Verifier:
    """One verification of one published release against its qualification record."""

    qualified: Qualified
    reader: object
    run: Callable
    closure: Path
    manifest_root: Path
    python: str
    pip_index: str
    testpypi_url: str
    pypi_url: str
    audit_script: Path = AUDIT_PATH
    urls: dict = field(default_factory=dict)       # source -> {kind: url}
    downloads: dict = field(default_factory=dict)  # source -> {kind: Path}

    # -- helpers ------------------------------------------------------------

    @property
    def version(self) -> str:
        return self.qualified.version

    def _expected_names(self) -> dict:
        return {entry["filename"]: kind for kind, entry in self.qualified.files.items()}

    def _environment(self) -> dict:
        keep = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "HTTPS_PROXY", "HTTP_PROXY",
                "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SSL_CERT_FILE",
                "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE")
        environment = {k: os.environ[k] for k in keep if k in os.environ}
        environment.update({"HOME": str(self.closure / "home"), "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                            "PYTHONDONTWRITEBYTECODE": "1"})
        return environment

    # -- the listing of an index --------------------------------------------

    def _listing(self, label: str, index_url: str) -> Outcome:
        fact = self.reader.index_files(index_url, self.version, label)
        if fact.unreadable:
            return Outcome(RETRY, f"{label} cannot be read: {fact.detail}")
        if fact.absent:
            return Outcome(RETRY, f"{label} does not list {self.version} yet")
        listed = fact.value
        if listed.get("version") != self.version:
            return Outcome(FAIL, f"{label} answers for version {listed.get('version')!r}, "
                           f"not {self.version}")
        names = self._expected_names()
        seen: dict = {}
        for entry in listed["files"]:
            filename = entry.get("filename")
            if filename not in names:
                return Outcome(FAIL, f"{label} lists an unexpected file {filename!r}")
            expected = self.qualified.files[names[filename]]["sha256"]
            if entry.get("sha256") != expected:
                return Outcome(FAIL, f"{label}: {filename} has SHA-256 {entry.get('sha256')}, "
                               f"the record has {expected}")
            seen[names[filename]] = entry.get("url")
        missing = sorted(set(self.qualified.files) - set(seen))
        if missing:
            return Outcome(RETRY, f"{label} does not list the {' and the '.join(missing)} yet")
        self.urls[label] = seen
        return Outcome(PASS, f"{label} lists exactly the wheel and the sdist with the recorded "
                       "SHA-256")

    def v01(self) -> Outcome:
        return self._listing("PyPI", self.pypi_url)

    def v02(self) -> Outcome:
        return self._listing("TestPyPI", self.testpypi_url)

    # -- the GitHub Release ---------------------------------------------------

    def v03(self) -> Outcome:
        fact = self.reader.github_release(self.qualified.tag)
        if fact.unreadable:
            return Outcome(RETRY, f"the GitHub Release cannot be read: {fact.detail}")
        if fact.absent:
            return Outcome(RETRY, f"the GitHub Release {self.qualified.tag} does not exist yet")
        release = fact.value
        if release.get("tag") != self.qualified.tag:
            return Outcome(FAIL, f"the Release is for tag {release.get('tag')!r}, not "
                           f"{self.qualified.tag}")
        if release.get("draft"):
            return Outcome(FAIL, "the GitHub Release is a draft, not published")
        names = self._expected_names()
        wanted = {**names, "SHA256SUMS.txt": "checksums"}
        urls: dict = {}
        for asset in release["assets"]:
            name = asset.get("name")
            if name not in wanted:
                return Outcome(FAIL, f"the Release holds an unexpected asset {name!r}")
            if wanted[name] != "checksums":
                expected = self.qualified.files[wanted[name]]["sha256"]
                if asset.get("sha256") is not None and asset["sha256"] != expected:
                    return Outcome(FAIL, f"Release asset {name}: the API lists SHA-256 "
                                   f"{asset['sha256']}, the record has {expected}")
            urls[wanted[name]] = asset.get("url")
        missing = sorted(set(wanted.values()) - set(urls))
        if missing:
            return Outcome(RETRY, f"the Release does not hold the {', '.join(missing)} yet")
        if any(not isinstance(url, str) for url in urls.values()):
            return Outcome(RETRY, "an asset of the Release gives no download URL yet")
        self.urls["Release"] = urls
        return Outcome(PASS, "the Release is published and holds exactly the wheel, the sdist "
                       "and SHA256SUMS.txt")

    def v04(self) -> Outcome:
        fact = self.reader.checksums_asset(self.urls["Release"]["checksums"])
        if fact.unreadable:
            return Outcome(RETRY, f"SHA256SUMS.txt cannot be read: {fact.detail}")
        sums = fact.value
        expected = {e["filename"]: e["sha256"] for e in self.qualified.files.values()}
        for name in sorted(set(sums) | set(expected)):
            if sums.get(name) != expected.get(name):
                return Outcome(FAIL, f"SHA256SUMS.txt lists {name!r} with {sums.get(name)}, the "
                               f"record has {expected.get(name)}")
        return Outcome(PASS, "SHA256SUMS.txt lists exactly the wheel and the sdist with the "
                       "recorded SHA-256")

    # -- downloads --------------------------------------------------------------

    def _download(self, label: str) -> Outcome:
        urls = self.urls[label]
        target = self.closure / "downloads" / label.lower()
        target.mkdir(parents=True, exist_ok=True)
        paths: dict = {}
        for kind in ("wheel", "sdist"):
            entry = self.qualified.files[kind]
            response, failure = self.reader.get(urls[kind], f"{label} download {entry['filename']}")
            if failure is not None:
                return Outcome(RETRY, failure.detail)
            if response.status != 200:
                return Outcome(RETRY, f"{label} download of {entry['filename']}: HTTP "
                               f"{response.status}")
            actual = sha256_hex(response.body)
            if actual != entry["sha256"]:
                return Outcome(FAIL, f"{label} download {entry['filename']} has SHA-256 {actual}, "
                               f"the record has {entry['sha256']}")
            path = target / entry["filename"]
            path.write_bytes(response.body)
            paths[kind] = path
        self.downloads[label] = paths
        return Outcome(PASS, f"the files downloaded from {label} hash equal to the record")

    def v05(self) -> Outcome:
        return self._download("PyPI")

    def v06(self) -> Outcome:
        return self._download("TestPyPI")

    def v07(self) -> Outcome:
        return self._download("Release")

    # -- the local checks ----------------------------------------------------------

    def v08(self) -> Outcome:
        paths = [str(p) for p in self.downloads["PyPI"].values()]
        result = self.run([self.python, str(self.audit_script), *paths], cwd=None,
                          env=self._environment(), timeout=STEP_TIMEOUT_SECONDS)
        if result.returncode != 0:
            return Outcome(FAIL, "wfc_dist_audit.py failed over the PyPI downloads: "
                           + _tail(result.stdout or result.stderr))
        return Outcome(PASS, "wfc_dist_audit.py passes over the PyPI downloads")

    def v09(self) -> Outcome:
        venv = self.closure / "venv"
        environment = self._environment()
        python = venv / "bin" / "python"
        if not python.exists():
            created = self.run([self.python, "-m", "venv", str(venv)], cwd=None,
                               env=environment, timeout=STEP_TIMEOUT_SECONDS)
            if created.returncode != 0:
                return Outcome(FAIL, "the venv could not be created: "
                               + _tail(created.stderr or created.stdout))
        installed = self.run(
            [str(python), "-m", "pip", "install", "--pre", "--no-input", "--index-url",
             self.pip_index, f"{F.PROJECT}=={self.version}"],
            cwd=None, env=environment, timeout=STEP_TIMEOUT_SECONDS)
        if installed.returncode != 0:
            return Outcome(RETRY, f"pip could not install {F.PROJECT}=={self.version} yet: "
                           + _tail(installed.stderr or installed.stdout))
        reported = self.run([str(venv / "bin" / "wfc"), "--version", "--json"], cwd=None,
                            env=environment, timeout=STEP_TIMEOUT_SECONDS)
        try:
            identity = json.loads(reported.stdout)
        except ValueError:
            identity = None
        if reported.returncode != 0 or not isinstance(identity, dict):
            return Outcome(FAIL, "`wfc --version --json` of the installed package is unreadable "
                           f"(exit {reported.returncode})")
        if identity.get("version") != self.version:
            return Outcome(FAIL, f"the installed package reports version "
                           f"{identity.get('version')!r}, not {self.version}")
        if identity.get("source_commit") is not None:
            return Outcome(FAIL, "the installed package reports a source_commit "
                           f"({identity.get('source_commit')!r}); a wheel reports none")
        if self.qualified.tree_sha256 is None:
            return Outcome(FAIL, "the record holds no implementation_tree_sha256 to compare")
        if identity.get("implementation_tree_sha256") != self.qualified.tree_sha256:
            return Outcome(FAIL, "the installed package reports implementation_tree_sha256 "
                           f"{identity.get('implementation_tree_sha256')!r}, the record has "
                           f"{self.qualified.tree_sha256}")
        return Outcome(PASS, f"the package installed from PyPI reports version {self.version}, no "
                       f"source_commit and implementation_tree_sha256 {self.qualified.tree_sha256}")

    def v10(self) -> Outcome:
        wfc = str(self.closure / "venv" / "bin" / "wfc")
        environment = self._environment()
        (self.closure / "home").mkdir(parents=True, exist_ok=True)
        for host in SKILL_HOSTS:
            skills = self.closure / "skills" / host
            done = self.run([wfc, "skill", "install", host, "--skills-dir", str(skills)],
                            cwd=None, env=environment, timeout=STEP_TIMEOUT_SECONDS)
            if done.returncode != 0:
                return Outcome(FAIL, f"`wfc skill install {host}` failed: "
                               + _tail(done.stderr or done.stdout))
            status = self.run([wfc, "skill", "status", host, "--skills-dir", str(skills), "--json"],
                              cwd=None, env=environment, timeout=STEP_TIMEOUT_SECONDS)
            try:
                payload = json.loads(status.stdout)
                installation = payload["installations"][0]
            except (ValueError, KeyError, IndexError, TypeError):
                return Outcome(FAIL, f"`wfc skill status {host}` is unreadable")
            if installation.get("state") != "current" \
                    or installation.get("installed_version") != self.version:
                return Outcome(FAIL, f"the {host} skill is {installation.get('state')!r} at "
                               f"{installation.get('installed_version')!r}, not current at "
                               f"{self.version}")
        return Outcome(PASS, "the claude and codex skills install into an isolated directory and "
                       f"report current at {self.version}")

    def checks(self) -> list:
        return [
            (CheckState("V01", "pypi_listing"), self.v01),
            (CheckState("V02", "testpypi_listing"), self.v02),
            (CheckState("V03", "release_assets"), self.v03),
            (CheckState("V04", "release_checksums", ("V03",)), self.v04),
            (CheckState("V05", "download_pypi", ("V01",)), self.v05),
            (CheckState("V06", "download_testpypi", ("V02",)), self.v06),
            (CheckState("V07", "download_release", ("V03",)), self.v07),
            (CheckState("V08", "dist_audit", ("V05",)), self.v08),
            (CheckState("V09", "install_identity", ("V01",)), self.v09),
            (CheckState("V10", "skill_install", ("V09",)), self.v10),
        ]


def verify_published(verifier: Verifier, *, window: float, interval: float,
                     sleep: Callable = time.sleep, clock: Callable = time.monotonic) -> dict:
    """Run the checks inside a bounded retry window; the report is the result.

    The window is inclusive: a check that passes at the last attempt, at ``window`` seconds,
    passes. A mismatch ends the verification at once (status ``failed``); evidence that is
    still missing after the window ends it as ``exhausted``.
    """
    entries = verifier.checks()
    states = {state.id: state for state, _ in entries}
    started = clock()
    attempts = 0
    while True:
        attempts += 1
        failed = False
        for state, check in entries:
            if state.status in ("passed", "failed"):
                failed = failed or state.status == "failed"
                continue
            if any(states[dependency].status != "passed" for dependency in state.after):
                continue
            state.attempts += 1
            outcome = check()
            state.detail = outcome.detail
            state.status = {PASS: "passed", RETRY: "retrying", FAIL: "failed"}[outcome.status]
            failed = failed or outcome.status == FAIL
        if failed:
            status = "failed"
            break
        if all(state.status == "passed" for state, _ in entries):
            status = "passed"
            break
        elapsed = clock() - started
        if elapsed >= window:
            status = "exhausted"
            break
        sleep(min(interval, window - elapsed))
    for state, _ in entries:
        if state.status == "pending":
            state.status = "blocked"      # a check it depends on did not pass
        elif state.status == "retrying" and status == "exhausted":
            state.status = "exhausted"
    return {
        "version": verifier.version, "tag": verifier.qualified.tag, "status": status,
        "halt": None if status == "passed" else "H-17", "attempts": attempts,
        "window_seconds": window, "interval_seconds": interval,
        "record_sha256": verifier.qualified.sha256,
        "checks": [{"id": s.id, "name": s.name, "status": s.status, "attempts": s.attempts,
                    "detail": s.detail} for s, _ in entries],
    }


def render_verification(report: dict) -> str:
    lines = [f"verify-published {report['version']} ({report['tag']})"]
    for check in report["checks"]:
        mark = {"passed": "PASS", "failed": "FAIL", "exhausted": "WAIT", "retrying": "WAIT",
                "blocked": "----", "pending": "----"}[check["status"]]
        lines.append(f"  [{mark}] {check['id']} {check['name']} -- {check['detail']}"
                     if check["detail"] else f"  [{mark}] {check['id']} {check['name']}")
    if report["status"] == "passed":
        lines.append("RESULT: passed")
    else:
        why = ("a mismatch was found" if report["status"] == "failed" else
               f"the evidence was still missing after the window of "
               f"{report['window_seconds']:g} s")
        lines.append(f"HALT H-17: {why}; the publication stands, the maintainer decides "
                     f"(status {report['status']})")
    return "\n".join(lines)


# ----------------------------------------------------------------- record task

CLASS_LABELS = {
    "1": "[1] Verified", "2": "[2] Hosted", "3": "[3] Maintainer", "4": "[4] Inference",
    "5": "[5] Gap", "1/2": "[1/2] Operator-side",
}
CLASS_HEADINGS = (
    ("1", "Class 1, direct Git and local facts (development repository `workflow-coordinator`)"),
    ("2", "Class 2, hosted-run and index results (GitHub API, PyPI and TestPyPI JSON APIs, read "
          "when this task was generated)"),
    ("1/2", "Class 1/2, Operator-side facts (the Operator's own checks and the Q1 qualification, "
            "material outside the development repository; say so)"),
    ("3", "Class 3, maintainer statements (cite, do not extend)"),
    ("4", "Class 4, inferences"),
    ("5", "Class 5, facts that cannot be reconstructed (say so; do not guess)"),
)


class FactRow(NamedTuple):
    cls: str
    statement: str


def _model_text(value) -> str:
    if isinstance(value, dict):
        model = value.get("model")
        reasoning = value.get("reasoning")
        return f"{model} {reasoning}" if model and reasoning else str(model or "-")
    return str(value) if value else "-"


def _local_facts(git, tag: str, rows: list) -> dict:
    """Class 1 rows from read-only Git; returns the tag facts the task template needs."""
    listed = git.git("for-each-ref", f"refs/tags/{tag}", "--format="
                     "%(objecttype)%09%(objectname)%09%(*objectname)%09"
                     "%(taggerdate:iso8601-strict)%09%(contents:subject)")
    line = listed.stdout.splitlines()[0] if listed.returncode == 0 and listed.stdout.strip() else ""
    parts = line.split("\t")
    if len(parts) < 5 or not parts[0]:
        raise Refusal("tag_unreadable", f"the local repository has no tag {tag}; the record is "
                      "written after the tag exists")
    kind, tag_object, peeled, tagger_date, subject = parts[0], parts[1], parts[2], parts[3], \
        "\t".join(parts[4:])
    commit = peeled or tag_object
    if kind == "tag":
        rows.append(FactRow("1", f"The tag `{tag}` is an annotated tag (tag object `{tag_object}`),"
                            f" message \"{subject}\", tagger date {tagger_date}, pointing at "
                            f"commit `{commit}`."))
    else:
        rows.append(FactRow("1", f"The tag `{tag}` is a lightweight tag pointing at commit "
                            f"`{commit}`."))
    show = git.git("log", "-1", "--format=%aI%x09%s", commit)
    if show.returncode == 0 and show.stdout.strip():
        author_date, _, commit_subject = show.stdout.strip().partition("\t")
        stat = git.git("show", "--numstat", "--format=", commit)
        files = insertions = deletions = 0
        if stat.returncode == 0:
            for entry in stat.stdout.splitlines():
                fields = entry.split("\t")
                if len(fields) == 3:
                    files += 1
                    insertions += int(fields[0]) if fields[0].isdigit() else 0
                    deletions += int(fields[1]) if fields[1].isdigit() else 0
        rows.append(FactRow("1", f"The tagged commit `{commit}` is \"{commit_subject}\" (author "
                            f"date {author_date}); it changes {files} files with {insertions} "
                            f"insertions and {deletions} deletions."))
    else:
        rows.append(FactRow("5", f"The commit `{commit}` of the tag is not readable in the local "
                            "repository."))
    main = F.read_local_main(git)
    if main.ok:
        reachable = git.is_ancestor(commit, main.value["sha"])
        origin = main.value["origin_main"]
        rows.append(FactRow("1", f"Local `main` is at `{main.value['sha']}`; the remote-tracking "
                            f"ref `origin/main` of the local repository is at "
                            f"`{origin or 'not present'}`; the tagged commit is "
                            + ("reachable from local `main`." if reachable else
                               "not reachable from local `main`." if reachable is False else
                               "not comparable with local `main` (an object is missing).")))
    else:
        rows.append(FactRow("5", f"Local `main` is not readable: {main.detail}."))
    return {"commit": commit, "tag_object": tag_object, "annotated": kind == "tag",
            "tagger_date": tagger_date}


def _remote_facts(reader, tag: str, local: dict, qualified: Qualified, indexes: tuple,
                  rows: list) -> None:
    refs = reader.remote_refs()
    if refs.ok:
        name = f"refs/tags/{tag}"
        remote_object = refs.value["tags"].get(name)
        peeled = refs.value["peeled"].get(name) or remote_object
        if remote_object is None:
            rows.append(FactRow("2", f"The remote lists no tag `{tag}`."))
        else:
            equal = remote_object == local["tag_object"] and peeled == local["commit"]
            rows.append(FactRow("2", f"The remote tag `{tag}` is object `{remote_object}` and "
                                f"peels to `{peeled}`"
                                + (", equal to the local tag." if equal else
                                   ", which differs from the local tag.")
                                + f" The remote `main` is at `{refs.value['heads_main']}`."))
    else:
        rows.append(FactRow("5", f"The remote refs were not readable: {refs.detail}."))
    runs = reader.workflow_runs(local["commit"])
    tag_run = None
    if runs.ok:
        pushes = [r for r in runs.value if r["event"] == "push"]
        for run in (r for r in pushes if r["head_branch"] == "main"):
            rows.append(FactRow("2", f"Push run `{run['id']}` on the tagged commit (branch "
                                f"`main`): status `{run['status']}`, conclusion "
                                f"`{run['conclusion']}`."))
        tag_runs = [r for r in pushes if r["head_branch"] == tag]
        if len(tag_runs) == 1:
            tag_run = tag_runs[0]
        else:
            rows.append(FactRow("5", f"{len(tag_runs)} tag runs of `{tag}` exist; the tag run "
                                "cannot be named without a guess."))
    else:
        rows.append(FactRow("5", f"The workflow runs were not readable: {runs.detail}."))
    if tag_run is not None:
        rows.append(FactRow("2", f"Tag run `{tag_run['id']}` (branch `{tag}`, head "
                            f"`{tag_run['head_sha']}`): status `{tag_run['status']}`, conclusion "
                            f"`{tag_run['conclusion']}`."))
        jobs = reader.run_jobs(tag_run["id"])
        if jobs.ok:
            text = ", ".join(f"`{j['name']}` {j['conclusion'] or j['status']}"
                             for j in sorted(jobs.value, key=lambda j: str(j["name"])))
            rows.append(FactRow("2", f"Jobs of tag run `{tag_run['id']}`: {text}."))
        else:
            rows.append(FactRow("5", f"The jobs of the tag run were not readable: {jobs.detail}."))
        approvals = reader.run_approvals(tag_run["id"])
        if approvals.ok:
            states = [a["state"] for a in approvals.value if "pypi" in (a["environments"] or [])]
            rows.append(FactRow("2", f"The approvals endpoint of the tag run lists "
                                f"{len(states)} review(s) for the environment `pypi`, states "
                                f"{', '.join(f'`{s}`' for s in states) or 'none'}. It names the "
                                "approving account (which is not reproduced) and gives no "
                                "approval time."))
        else:
            rows.append(FactRow("5", f"The approvals were not readable: {approvals.detail}."))
    statuses = reader.commit_statuses(local["commit"])
    if statuses.ok and statuses.value:
        latest = statuses.value[0]
        rows.append(FactRow("2", f"The commit status `{F.STATUS_CONTEXT}` on the tagged commit: "
                            f"{len(statuses.value)} status(es); the latest is `{latest['state']}`, "
                            f"description `{latest['description']}` (created by the designated "
                            "account, which is not named)."))
    elif statuses.ok:
        rows.append(FactRow("5", f"No `{F.STATUS_CONTEXT}` status is on the tagged commit."))
    else:
        rows.append(FactRow("5", f"The commit statuses were not readable: {statuses.detail}."))
    for label, index_url in indexes:
        rows.extend(_index_rows(reader, label, index_url, qualified))
    rows.extend(_release_rows(reader, tag))


def _index_rows(reader, label: str, index_url: str, qualified: Qualified) -> list:
    url = (f"{index_url.rstrip('/')}/{F.PROJECT}/{qualified.version}/json")
    data, failure = reader.get_json(url, f"{label} JSON API", absent_on_404=True)
    if failure is not None:
        return [FactRow("5", f"{label} was not readable: {failure.detail or failure.status}.")]
    files = data.get("urls") if isinstance(data, dict) else None
    if not isinstance(files, list):
        return [FactRow("5", f"{label} gave an answer without a file list.")]
    rows = []
    for entry in sorted((e for e in files if isinstance(e, dict)),
                        key=lambda e: str(e.get("filename"))):
        digests = entry.get("digests") if isinstance(entry.get("digests"), dict) else {}
        rows.append(FactRow("2", f"{label} lists `{entry.get('filename')}`: {entry.get('size')} "
                            f"bytes, uploaded {entry.get('upload_time_iso_8601')}, yanked "
                            f"{bool(entry.get('yanked'))}, requires_python "
                            f"`{entry.get('requires_python')}`, SHA-256 `{digests.get('sha256')}`."))
    return rows or [FactRow("5", f"{label} lists no file for {qualified.version}.")]


def _release_rows(reader, tag: str) -> list:
    url = f"{F.GITHUB_API}/repos/{reader.repository}/releases/tags/{tag}"
    data, failure = reader.get_json(url, f"GitHub Release {tag}", absent_on_404=True)
    if failure is not None:
        return [FactRow("5", f"The GitHub Release was not readable: {failure.detail}.")]
    if not isinstance(data, dict):
        return [FactRow("5", "The GitHub Release gave an unexpected answer.")]
    assets = ", ".join(f"`{a.get('name')}` ({a.get('size')} bytes)" for a in sorted(
        (a for a in data.get("assets") or [] if isinstance(a, dict)),
        key=lambda a: str(a.get("name"))))
    return [FactRow("2", f"The GitHub Release `{tag}`: published {data.get('published_at')}, draft "
                    f"{bool(data.get('draft'))}, prerelease {bool(data.get('prerelease'))}, target "
                    f"`{data.get('target_commitish')}`, assets {assets or 'none'}.")]


def _record_rows(qualified: Qualified, rows: list) -> None:
    data = qualified.data
    for key, run in sorted((data.get("runs") or {}).items()):
        if not isinstance(run, dict):
            continue
        checks = run.get("checks") if isinstance(run.get("checks"), list) else []
        failed = [c.get("id") for c in checks if isinstance(c, dict) and not c.get("ok")]
        rows.append(FactRow("1/2", (
            f"Q1-{key} (adapter `{run.get('adapter')}`; worker `{_model_text(run.get('worker'))}`;"
            f" reviewer `{_model_text(run.get('reviewer'))}`): Run `{run.get('run_id')}`, "
            f"commission `{run.get('commission_id')}`, work item `{run.get('work_item_id')}`, "
            f"verdict `{run.get('verdict')}`, post-run checks failed: "
            f"{', '.join(map(str, failed)) or 'none'}, commission digest "
            f"`{run.get('commission_digest')}`, execution envelope digest "
            f"`{run.get('envelope_digest')}`, archive commit `{run.get('archive_commit')}`."
            + (f" Reason: {run['reason']}" if run.get("reason") else ""))))
    rows.append(FactRow("1/2", f"The overall Q1 verdict of the qualification record is "
                        f"`{data.get('verdict')}`. Limitation recorded: {data.get('limitation')}"))
    rows.append(FactRow("1/2", f"The record is committed in the release evidence repository (a "
                        f"repository outside the development repository); its SHA-256 is "
                        f"`{qualified.sha256}`; it is reproduced verbatim below."))


def _verification_rows(report: dict, rows: list) -> None:
    for check in report["checks"]:
        rows.append(FactRow("1/2", f"Post-publication check {check['id']} `{check['name']}` "
                            f"passed: {check['detail']}"))


def _ledger_rows(ledger: dict | None, rows: list) -> None:
    order = ledger.get("order") if isinstance(ledger, dict) else None
    if not isinstance(order, dict):
        rows.append(FactRow("5", "No release ledger was supplied: no maintainer statement is "
                            "given here beyond the facts above; write none."))
        return
    parts = [f"{key} `{order[key]}`" for key in ("version", "push_mode", "settings_confirmed",
                                                  "remote_tag_at_order") if key in order]
    rows.append(FactRow("3", "The release order as recorded in the ledger: "
                        + (", ".join(parts) or "no recognised field") + ". The order authorizes "
                        "the release; the approval of the `pypi` environment is the maintainer's "
                        "act; cite them, state nothing stronger."))


def _digest_table(qualified: Qualified, report: dict) -> str:
    """The full digests; a hosted source shows them only if its download check passed."""
    verified = {c["id"]: c["status"] == "passed" for c in report["checks"]}
    sources = (("qualification record (the qualified TestPyPI files)", None),
               ("TestPyPI download", "V06"), ("PyPI download", "V05"),
               ("GitHub Release asset download and `SHA256SUMS.txt`", "V07"))
    lines = ["| Source | Class | Wheel SHA-256 | Sdist SHA-256 |", "|---|---|---|---|"]
    for name, check in sources:
        shown = check is None or verified.get(check)
        wheel, sdist = (qualified.files[kind]["sha256"] if shown else "not verified"
                        for kind in ("wheel", "sdist"))
        lines.append(f"| {name} | {CLASS_LABELS['1/2']} | `{wheel}` | `{sdist}` |")
    return "\n".join(lines)


def project_history_layout(repository: Path, version: str, chapter_number: str | None) -> dict:
    """Where the release chapter goes and which earlier release chapters are its models."""
    history = Path(repository) / "docs" / "cold_storage" / "project_history"
    highest = (0, "")
    models = []
    if history.is_dir():
        for directory in sorted(p for p in history.iterdir() if p.is_dir()):
            for entry in sorted(directory.iterdir()):
                match = _CHAPTER.match(entry.name)
                if not match:
                    continue
                key = (int(match[1]), match[2])
                highest = max(highest, key)
                if "-the-release-of-" in entry.name:
                    models.append((key, f"docs/cold_storage/project_history/{directory.name}/"
                                   f"{entry.name}"))
    number = chapter_number or str(highest[0] + 1)
    if not _CHAPTER_NUMBER.fullmatch(number):
        raise Refusal("chapter_number_invalid", f"{number!r} is not a chapter number")
    dashed = version.replace(".", "-")
    return {
        "chapter": f"docs/cold_storage/project_history/{version}/{number}-the-release-of-{dashed}.adoc",
        "readme": "docs/cold_storage/project_history/README.adoc",
        "broad": f"docs/cold_storage/backlog/{version}/release-{version}/release-{version}-broad-review.adoc",
        "focused": f"docs/cold_storage/backlog/{version}/release-{version}/release-{version}-focused-review.adoc",
        "models": [path for _, path in sorted(models)[-2:]],
    }


def render_template(template: str, values: dict) -> str:
    def replace(match):
        name = match.group(1)
        if name not in values:
            raise Refusal("template_invalid", f"the template names an unknown field {name}")
        return values[name]
    return _MARKER.sub(replace, template)


def build_task(*, template: str, qualified: Qualified, rows: list, report: dict, layout: dict,
               local: dict) -> str:
    empty = {"3": "None are supplied; state no maintainer statement beyond the sources named "
                  "in this task.",
             "4": "None are supplied; mark any inference you make as an inference.",
             "5": "None are listed; record any gap you find as a gap."}
    sections = []
    for cls, heading in CLASS_HEADINGS:
        selected = [row.statement for row in rows if row.cls == cls]
        body = "\n".join(f"* {text}" for text in selected) if selected else \
            f"* {empty.get(cls, 'None.')}"
        sections.append(f"**{heading}**\n{body}")
    record_text = qualified.text
    fence = "~~~~"
    if fence in record_text:
        raise Refusal("record_not_embeddable", "the record contains the fence marker")
    models = "\n".join(f"* `{path}`" for path in layout["models"]) or \
        "* (no earlier release chapter exists in the history)"
    values = {
        "VERSION": qualified.version, "TAG": qualified.tag, "COMMIT": local["commit"],
        "COMMIT_SHORT": local["commit"][:8], "TAG_DATE": local["tagger_date"][:10],
        "CHAPTER": layout["chapter"], "README": layout["readme"],
        "BROAD_REVIEW": layout["broad"], "FOCUSED_REVIEW": layout["focused"],
        "MODEL_CHAPTERS": models, "PROGRAM": PROGRAM, "FACTS": "\n\n".join(sections),
        "DIGEST_TABLE": _digest_table(qualified, report),
        "RECORD_SHA256": qualified.sha256,
        "RECORD": f"{fence}json\n{record_text.rstrip()}\n{fence}",
    }
    text = render_template(template, values)
    if _ABSOLUTE_PATH.search(text):
        raise Refusal("task_not_path_free", "the task would contain an absolute path of this "
                      "machine; a committed artifact names none")
    return text if text.endswith("\n") else text + "\n"


def record_task(args, reader, run, out) -> int:
    root = Path(args.root) if args.root else None
    manifest = RootManifest.open(root) if root else None
    version = args.version
    qualified = read_record(args.record, version)
    verification = Path(args.verification) if args.verification else (
        manifest.root / CLOSURE_DIR / VERIFICATION_NAME if manifest else None)
    if verification is None:
        raise Refusal("verification_missing", "name the verification report (--verification) or "
                      "the root (--root) whose closure directory holds it")
    try:
        report = json.loads(Path(verification).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refusal("verification_missing", f"the verification report: {error}") from error
    if not isinstance(report, dict) or report.get("status") != "passed" \
            or report.get("version") != version or report.get("record_sha256") != qualified.sha256:
        raise Refusal("verification_not_passed", "the verification report is not a passed "
                      "verification of this version and this record (S14 comes before S15)")
    try:
        template = Path(args.template).read_text(encoding="utf-8")
    except OSError as error:
        raise Refusal("template_unreadable", f"the template: {error}") from error
    ledger = None
    if args.ledger:
        fact = F.read_json_file(Path(args.ledger), "release ledger")
        if fact.ok:
            ledger = fact.value["data"]
    git = F.LocalGit(Path(args.repository), run)
    rows: list = []
    local = _local_facts(git, qualified.tag, rows)
    if qualified.tagged_commit and qualified.tagged_commit != local["commit"]:
        raise Refusal("tag_mismatch", f"the record's tagged commit {_short(qualified.tagged_commit)}"
                      f" is not the commit {_short(local['commit'])} of the local tag")
    _remote_facts(reader, qualified.tag, local, qualified,
                  (("TestPyPI", args.testpypi_url), ("PyPI", args.pypi_url)), rows)
    _record_rows(qualified, rows)
    _verification_rows(report, rows)
    _ledger_rows(ledger, rows)
    rows.append(FactRow("5", "Who pushed the commit and the tag is not recorded by the sources "
                        "read: a remote-tracking reflog records that a ref moved and when, not "
                        "by whom."))
    layout = project_history_layout(Path(args.repository), version, args.chapter_number)
    text = build_task(template=template, qualified=qualified, rows=rows, report=report,
                      layout=layout, local=local)
    if not args.output:
        out.write(text)
        return 0
    target = Path(args.output)
    if target.is_symlink():
        raise Refusal("output_exists", "the output is a symbolic link")
    if target.exists():
        if target.read_text(encoding="utf-8") != text:
            raise Refusal("output_exists", f"{target.name} exists with other content; a task is "
                          "never overwritten")
        print(f"unchanged: {target.name}", file=out)
        return 0
    if not target.parent.is_dir():
        raise Refusal("output_invalid", "the parent directory of the output does not exist")
    if manifest is not None and _inside_root(manifest.root, target) is not None:
        manifest.register(target, "file")
    target.write_text(text, encoding="utf-8")
    print(f"written: {target.name} (sha256 {sha256_hex(text.encode('utf-8'))})", file=out)
    return 0


# --------------------------------------------------------------------- cleanup

class Entry(NamedTuple):
    path: str            # as listed in the manifest
    kind: str
    full: Path | None    # the location inside the root, None when refused


@dataclass
class CleanupPlan:
    remove: list = field(default_factory=list)
    kept: list = field(default_factory=list)
    refused: list = field(default_factory=list)   # (path, code, detail)
    credentials: list = field(default_factory=list)   # (file name, registered entry | None)
    expiry: str | None = None


def credential_open_item(expiry: str | None) -> str:
    """The maintainer's open item of every completion report (ES-7 lifecycle)."""
    until = expiry or "its expiry date, which is not registered here"
    return ("Maintainer: revoke the ES-7 statuses token, or decide to keep using it until "
            f"{until}; the Operator records the decision in the ledger as closure.credential")


def _plan_credentials(manifest: RootManifest, protected: list, plan: CleanupPlan) -> None:
    """The registered token files: each is removed only if it is still the registered
    file with the safe properties; anything else is refused and left in place."""
    for entry in manifest.credentials:
        location = entry.get("token_file")
        name = f"token file {Path(str(location)).name}"
        if not isinstance(location, str) or not Path(location).is_absolute() \
                or not isinstance(entry.get("device"), int) \
                or not isinstance(entry.get("inode"), int):
            plan.refused.append((name, "credential_entry_invalid", "the registered token file "
                                 "has no absolute path, device and inode"))
            continue
        if not os.path.lexists(location):
            plan.credentials.append((Path(location).name, None))
            continue
        try:
            checked = C.still_registered(location, entry["device"], entry["inode"])
        except C.CredentialRefusal as refusal:
            plan.refused.append((name, refusal.code, f"{refusal.detail}; it is left in place"))
            continue
        if _conflicts(checked.path, protected) is not None:
            plan.refused.append((name, "protected", "the token file is, holds or lies within an "
                                 "Evidence repository or the release evidence repository"))
            continue
        plan.credentials.append((checked.path.name, entry))


def _protected_paths(manifest: RootManifest, extra: list) -> list:
    """Resolved locations that cleanup must never touch or contain."""
    protected = []
    candidates = [r for r in manifest.data["resources"] if isinstance(r, dict)
                  and (r.get("persistent") or r.get("kind") in PROTECTED_KINDS)]
    named = [r.get("path") for r in candidates]
    if isinstance(manifest.data.get("evidence_repository"), str):
        named.append(manifest.data["evidence_repository"])
    named += [str(p) for p in extra]
    for item in named:
        if isinstance(item, str) and item:
            location = Path(item)
            location = location if location.is_absolute() else manifest.root / location
            protected.append(Path(os.path.realpath(location)))
    return protected


def _conflicts(candidate: Path, protected: list) -> Path | None:
    for other in protected:
        if candidate == other or other in candidate.parents or candidate in other.parents:
            return other
    return None


def plan_cleanup(manifest: RootManifest, only: list | None, extra_protected: list) -> CleanupPlan:
    plan = CleanupPlan()
    root = manifest.root
    resources = [r for r in manifest.data["resources"] if isinstance(r, dict)]
    listed = {r.get("path") for r in resources}
    repository = Path(os.path.realpath(ROOT))
    if os.path.realpath(Path.home()) == str(root) or root.parent == root \
            or (root / ".git").exists() or root == repository or repository in root.parents \
            or root in repository.parents:
        plan.refused.append((".", "root_unsuitable", "the root is a repository, holds this "
                             "repository, or is not a release scratch root"))
        return plan
    protected = _protected_paths(manifest, extra_protected)
    for name in only or []:
        if name not in listed:
            plan.refused.append((name, "not_in_manifest", "this is not an entry of the manifest; "
                                 "cleanup removes exactly what the manifest lists"))
    seen = set()
    for resource in resources:
        path, kind = resource.get("path"), str(resource.get("kind"))
        if not isinstance(path, str) or not path:
            plan.refused.append((str(path), "entry_invalid", "an entry has no path"))
            continue
        if path in seen:
            continue
        seen.add(path)
        selected = only is None or path in only
        if resource.get("persistent"):
            if only is not None and path in only:
                plan.refused.append((path, "protected", "a persistent resource or an Evidence "
                                     "repository is never removed by cleanup"))
            else:
                plan.kept.append(path)
            continue
        if kind in PROTECTED_KINDS:
            plan.refused.append((path, "protected", f"the entry is a {kind} that the manifest "
                                 "does not list as persistent (an unexpected state); an Evidence "
                                 "repository is never removed by cleanup"))
            continue
        if not selected:
            continue
        pure = PurePosixPath(path)
        if pure.is_absolute() or ".." in pure.parts or not pure.parts or path == ".":
            plan.refused.append((path, "outside_root", "the entry is absolute, climbs out with "
                                 "`..` or names the root; it is outside the release scratch root"))
            continue
        relative = _inside_root(root, root / path)
        if relative is None:
            plan.refused.append((path, "outside_root", "the entry resolves outside the release "
                                 "scratch root"))
            continue
        full = Path(os.path.realpath((root / path).parent)) / pure.name
        conflict = _conflicts(full, protected)
        if conflict is not None:
            plan.refused.append((path, "protected", "the entry is, holds or lies within an "
                                 "Evidence repository or the release evidence repository"))
            continue
        if (root / path).exists() and (root / path).is_dir() and not (root / path).is_symlink() \
                and (root / path / ".wfc-release-evidence").exists():
            plan.refused.append((path, "protected", "the entry is a release evidence repository"))
            continue
        plan.remove.append(Entry(path, kind, root / path))
    if only is None:
        _plan_credentials(manifest, protected, plan)
    plan.expiry = next((e["expiry"] for e in reversed(manifest.credentials)
                        if isinstance(e.get("expiry"), str)), None)
    return plan


def run_cleanup(plan: CleanupPlan, execute: bool) -> dict:
    report = {"dry_run": not execute, "removed": [], "absent": [], "kept": sorted(plan.kept),
              "refused": [{"path": p, "code": c, "detail": d} for p, c, d in plan.refused],
              "failed": [],
              "credential": {"token_files": [], "expiry": plan.expiry,
                             "open_item": credential_open_item(plan.expiry)}}
    if plan.refused:
        report["halt"] = "H-19"
        return report
    token_files = report["credential"]["token_files"]
    for name, entry in plan.credentials:
        if entry is None:
            token_files.append({"name": name, "state": "absent"})
            continue
        if not execute:
            token_files.append({"name": name, "state": "would remove"})
            continue
        try:
            checked = C.still_registered(entry["token_file"], entry["device"], entry["inode"])
            os.unlink(checked.path)
            token_files.append({"name": name, "state": "removed"})
        except (C.CredentialRefusal, OSError) as error:
            detail = error.code if isinstance(error, C.CredentialRefusal) \
                else error.__class__.__name__
            report["failed"].append({"path": f"token file {name}", "detail": detail})
            token_files.append({"name": name, "state": "left in place"})
    for entry in sorted(plan.remove, key=lambda e: (-len(PurePosixPath(e.path).parts), e.path)):
        target = entry.full
        if not (target.exists() or target.is_symlink()):
            report["absent"].append(entry.path)
            continue
        if not execute:
            report["removed"].append(entry.path)
            continue
        try:
            if target.is_symlink() or target.is_file():
                target.unlink()
            else:
                shutil.rmtree(target)
            report["removed"].append(entry.path)
        except OSError as error:
            report["failed"].append({"path": entry.path, "detail": error.__class__.__name__})
    report["removed"].sort()
    report["absent"].sort()
    if report["failed"]:
        report["halt"] = "H-19"
    return report


def render_cleanup(report: dict) -> str:
    verb = "would remove" if report["dry_run"] else "removed"
    lines = [f"cleanup ({'dry run' if report['dry_run'] else 'executed'})"]
    for key, label in (("removed", verb), ("absent", "already absent"), ("kept", "kept (persistent)")):
        for path in report[key]:
            lines.append(f"  {label}: {path}")
    for item in report["refused"]:
        lines.append(f"  REFUSED {item['path']} ({item['code']}): {item['detail']}")
    for item in report["failed"]:
        lines.append(f"  FAILED {item['path']}: {item['detail']}")
    credential = report["credential"]
    for item in credential["token_files"]:
        lines.append(f"  ES-7 token file {item['name']}: {item['state']}")
    if not credential["token_files"] and not report.get("halt"):
        lines.append("  ES-7 token file: none registered for this root")
    lines.append(f"  ES-7 expiry: {credential['expiry'] or 'unknown (not registered)'}")
    lines.append(f"  OPEN ITEM for the completion report: {credential['open_item']}")
    lines.append("HALT H-19: nothing was removed that the plan did not validate; the entries above "
                 "are left and reported" if report.get("halt") else "RESULT: ok")
    return "\n".join(lines)


# ------------------------------------------------------------------------ CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wfc_release_closure.py", description=__doc__.split("\n\n")[0],
        epilog=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def readers(p):
        p.add_argument("--github-repo", default=F.DEFAULT_REPOSITORY, metavar="OWNER/REPO")
        p.add_argument("--token-env", default=F.DEFAULT_TOKEN_ENV, metavar="NAME",
                       help="the environment variable holding an optional GitHub read token")
        p.add_argument("--testpypi-url", default=F.TESTPYPI_INDEX)
        p.add_argument("--pypi-url", default=F.PYPI_INDEX)

    verify = sub.add_parser("verify-published", help="verify the published release (S14)")
    verify.add_argument("--version", required=True)
    verify.add_argument("--root", type=Path, required=True,
                        help="the release scratch root (the Q1 root with q1-manifest.json)")
    verify.add_argument("--record", type=Path, required=True,
                        help="the committed qualification record (JSON)")
    verify.add_argument("--window", type=float, default=DEFAULT_WINDOW_SECONDS,
                        help="seconds to retry for propagation (default %(default)g)")
    verify.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS,
                        help="seconds between attempts (default %(default)g)")
    verify.add_argument("--python", default=sys.executable, help="the interpreter for the venv")
    verify.add_argument("--pip-index-url", default=DEFAULT_PIP_INDEX)
    verify.add_argument("--json", action="store_true")
    readers(verify)

    task = sub.add_parser("record-task", help="write the release-record Commission input (S15)")
    task.add_argument("--version", required=True)
    task.add_argument("--record", type=Path, required=True)
    task.add_argument("--root", type=Path, default=None)
    task.add_argument("--verification", type=Path, default=None,
                      help="the passed verification report (default ROOT/closure/verification.json)")
    task.add_argument("--ledger", type=Path, default=None, help="the release ledger (JSON)")
    task.add_argument("--repository", type=Path, default=ROOT,
                      help="the local WFC repository (default: this one)")
    task.add_argument("--template", type=Path, default=TEMPLATE_PATH)
    task.add_argument("--chapter-number", default=None, help="default: the next chapter number")
    task.add_argument("--output", type=Path, default=None)
    readers(task)

    clean = sub.add_parser("cleanup", help="remove exactly the manifest's entries (S16)")
    clean.add_argument("--root", type=Path, required=True)
    mode = clean.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="list what would be removed (default)")
    mode.add_argument("--execute", action="store_true", help="remove")
    clean.add_argument("--only", action="append", metavar="PATH",
                       help="limit to this manifest entry (repeatable); it must be one")
    clean.add_argument("--protect", action="append", default=[], metavar="PATH",
                       help="an Evidence or release evidence repository that must never be "
                            "touched (repeatable)")
    clean.add_argument("--json", action="store_true")

    register = sub.add_parser("register", help="list a path in the manifest before creating it")
    register.add_argument("--root", type=Path, required=True)
    register.add_argument("--kind", required=True)
    register.add_argument("paths", nargs="+", type=Path, metavar="PATH")

    credential = sub.add_parser("register-credential",
                                help="name the ES-7 token file of this release for cleanup")
    credential.add_argument("--root", type=Path, required=True)
    credential.add_argument("--token-file", type=Path, required=True, metavar="PATH",
                            help="the owner-only token file the maintainer named (outside "
                                 "every Git work tree); its content is never read")
    credential.add_argument("--expiry", default=None, metavar="YYYY-MM-DD",
                            help="the token's expiry date (from the probe, or as the "
                                 "maintainer recorded it)")
    return parser


def _reader(args, environ, fetcher, sleep):
    kwargs = {"token": environ.get(args.token_env), "repository": args.github_repo, "sleep": sleep}
    return F.Reader(fetcher or F.default_fetcher, **kwargs)


def main(argv=None, *, fetcher=None, run=F.default_run, environ=None, out=None, sleep=time.sleep,
         clock=time.monotonic) -> int:
    out = out or sys.stdout
    environ = os.environ if environ is None else environ
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as error:   # argparse: 0 for --help, 2 for a usage error
        return 0 if error.code in (0, None) else 2
    if args.command == "verify-published":
        if not _VERSION.fullmatch(args.version):
            print(f"usage error: not a release version: {args.version!r}", file=sys.stderr)
            return 2
        if not (0 <= args.window <= MAX_WINDOW_SECONDS) or args.interval <= 0:
            print(f"usage error: --window is 0 to {MAX_WINDOW_SECONDS:g} seconds and --interval "
                  "is positive", file=sys.stderr)
            return 2
    try:
        if args.command == "verify-published":
            manifest = RootManifest.open(args.root)
            if manifest.version not in (None, args.version):
                raise Refusal("root_version_mismatch", f"the root belongs to {manifest.version}")
            qualified = read_record(args.record, args.version)
            closure = manifest.root / CLOSURE_DIR
            manifest.register(closure, "closure")
            closure.mkdir(exist_ok=True)
            (closure / "home").mkdir(exist_ok=True)
            reader = _reader(args, environ, fetcher, sleep)
            verifier = Verifier(qualified=qualified, reader=reader, run=run, closure=closure,
                                manifest_root=manifest.root, python=args.python,
                                pip_index=args.pip_index_url, testpypi_url=args.testpypi_url,
                                pypi_url=args.pypi_url)
            report = verify_published(verifier, window=args.window, interval=args.interval,
                                      sleep=sleep, clock=clock)
            (closure / VERIFICATION_NAME).write_text(canonical_json(report), encoding="utf-8")
            print(canonical_json(report).rstrip() if args.json else render_verification(report),
                  file=out)
            return 0 if report["status"] == "passed" else HALT_EXIT_STATUS
        if args.command == "record-task":
            if not _VERSION.fullmatch(args.version):
                print(f"usage error: not a release version: {args.version!r}", file=sys.stderr)
                return 2
            return record_task(args, _reader(args, environ, fetcher, sleep), run, out)
        manifest = RootManifest.open(args.root)
        if args.command == "register":
            for path in args.paths:
                print(f"listed: {manifest.register(path, args.kind)}", file=out)
            return 0
        if args.command == "register-credential":
            entry = manifest.register_credential(args.token_file, args.expiry)
            print(f"registered: ES-7 token file {Path(entry['token_file']).name} (expiry "
                  f"{entry['expiry'] or 'unknown'}); cleanup removes it", file=out)
            return 0
        plan = plan_cleanup(manifest, args.only, args.protect)
        report = run_cleanup(plan, execute=args.execute)
        print(canonical_json(report).rstrip() if args.json else render_cleanup(report), file=out)
        return HALT_EXIT_STATUS if report.get("halt") else 0
    except Refusal as refusal:
        print(f"refused ({refusal.code}): {refusal.detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
