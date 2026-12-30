#!/usr/bin/env python3
"""Read-only fact readers of the release-state inspector (RPS-WI-04).

This module only *reads*. It is the one place where the release tooling asks
the outside what is true: local Git (a closed list of read-only subcommands),
the remote's Git refs, the GitHub REST API, the package indexes' JSON APIs, and
a few local evidence files. It has no write path: no Git command that changes
anything is accepted, no HTTP method but GET exists, and every file is opened
for reading only.

All network access goes through ONE injectable fetcher, ``fetcher(Request) ->
Response``. The default fetcher speaks https (http only on loopback, for a
local fixture) and never raises on an HTTP error status; a transport failure
raises ``FetchError``. Tests pass a fetcher that serves recorded responses.

* ``git ls-remote`` over public HTTPS is read as its wire form, the smart-HTTP
  ref advertisement of ``<repository>.git/info/refs?service=git-upload-pack``
  (protocol v0, which also lists the peeled commit of an annotated tag), so that
  the fetcher stays the only network seam.
* The optional GitHub read token is taken from the environment by *name* (never
  from an argument), is sent only to ``api.github.com`` and is never printed,
  logged or returned in a fact. The probe of ``scripts/wfc_release_q1.py`` also
  hands a ``Reader`` the ES-7 statuses token it read from the token file
  (``scripts/wfc_release_credential.py``); this module itself never reads a
  token file, and it treats that token the same way.
* A fact is never guessed: every reader returns a ``Fact`` whose status is
  ``ok``, ``absent`` (the source answered that the thing does not exist) or
  ``unreadable`` (the source could not be read, with the reason). A rate limit
  is backed off from a bounded number of times, then reported as unreadable.

Local evidence read here (the "reading contract" of the inspector; every file is
optional and advisory, an observed fact always outranks a recorded one):

* the release ledger, JSON: ``{"order": {...}, "preflight": {...}, ...}``;
* the qualification record, JSON, and its commit in the release evidence
  repository;
* the Q1 resource manifest ``q1-manifest.json`` of ``wfc_release_q1.py``;
* the archive directories of the Q1 Evidence repository and ``wfc status``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, NamedTuple

DEFAULT_REPOSITORY = "StefanSchade/workflow-coordinator"
PROJECT = "workflow-coordinator"
GITHUB_API = "https://api.github.com"
GITHUB_WEB = "https://github.com"
TESTPYPI_INDEX = "https://test.pypi.org/pypi"
PYPI_INDEX = "https://pypi.org/pypi"
DEFAULT_TOKEN_ENV = "WFC_RELEASE_GITHUB_READ_TOKEN"
STATUS_CONTEXT = "wfc/release-qualification"
RELEASE_NOTES = "docs/release_notes/release_notes.adoc"

MAX_BYTES = 8 * 1024 * 1024
MAX_PAGES = 5
FETCH_TIMEOUT_SECONDS = 30
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SHA1 = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_NOTES_HEADING = re.compile(r"^==\s+(\S+)\s+--\s+(.+?)\s*$")
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
_EXPIRY_TEXT = re.compile(r"[0-9A-Za-z:+. -]{1,64}")

OK = "ok"
ABSENT = "absent"
UNREADABLE = "unreadable"


# ---------------------------------------------------------------------- facts

@dataclass(frozen=True)
class Fact:
    """One observed (or not observable) fact with its source."""

    status: str
    value: Any = None
    source: str = ""
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status == OK

    @property
    def absent(self) -> bool:
        return self.status == ABSENT

    @property
    def unreadable(self) -> bool:
        return self.status == UNREADABLE

    def as_dict(self) -> dict:
        return {"status": self.status, "source": self.source, "detail": self.detail,
                "value": self.value}


def ok(value: Any, source: str, detail: str = "") -> Fact:
    return Fact(OK, value, source, detail)


def absent(source: str, detail: str = "") -> Fact:
    return Fact(ABSENT, None, source, detail)


def unreadable(source: str, detail: str) -> Fact:
    return Fact(UNREADABLE, None, source, detail)


# -------------------------------------------------------------------- fetcher

class Request(NamedTuple):
    """One GET: the only kind of request this module can make."""

    url: str
    headers: tuple = ()


class Response(NamedTuple):
    status: int
    headers: dict
    body: bytes


class FetchError(Exception):
    """A transport failure (no answer at all)."""


def _check_url(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return
    if parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS:
        return
    raise FetchError(f"only https URLs (or http on loopback) are read: {url}")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Every redirect target is checked, and credentials never follow a host change."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and (urllib.parse.urlsplit(newurl).hostname
                                       != urllib.parse.urlsplit(req.full_url).hostname):
            for name in list(redirected.headers):
                if name.lower() == "authorization":
                    del redirected.headers[name]
            redirected.unredirected_hdrs.pop("Authorization", None)
        return redirected


def default_fetcher(request: Request) -> Response:
    """GET one URL (at most MAX_BYTES); an HTTP error status is a Response."""
    _check_url(request.url)
    wire = urllib.request.Request(request.url, method="GET", headers=dict(request.headers))
    opener = urllib.request.build_opener(_CheckedRedirects())
    try:
        with opener.open(wire, timeout=FETCH_TIMEOUT_SECONDS) as answer:
            body = answer.read(MAX_BYTES + 1)
            status, headers = answer.status, {k.lower(): v for k, v in answer.headers.items()}
    except urllib.error.HTTPError as error:
        body = error.read(MAX_BYTES + 1)
        status, headers = error.code, {k.lower(): v for k, v in error.headers.items()}
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise FetchError(f"{request.url}: {error}") from error
    if len(body) > MAX_BYTES:
        raise FetchError(f"{request.url}: more than {MAX_BYTES} bytes")
    return Response(status, headers, body)


# --------------------------------------------------------------------- reader

class Reader:
    """The remote readers: Git refs, GitHub REST, index JSON; one fetcher."""

    def __init__(self, fetcher: Callable[[Request], Response] = default_fetcher, *,
                 token: str | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.time, max_attempts: int = 3,
                 max_backoff_seconds: float = 120.0, repository: str = DEFAULT_REPOSITORY):
        self._fetch = fetcher
        self._token = token or None
        self._sleep = sleep
        self._clock = clock
        self.max_attempts = max_attempts
        self.max_backoff_seconds = max_backoff_seconds
        self.repository = repository
        self.backoffs: list[str] = []

    # -- transport ---------------------------------------------------------

    def _headers(self, url: str, extra: tuple = ()) -> tuple:
        headers = [("User-Agent", "wfc-release-state"), *extra]
        if self._token and urllib.parse.urlsplit(url).hostname == "api.github.com":
            headers += [("Authorization", f"Bearer {self._token}"),
                        ("X-GitHub-Api-Version", "2022-11-28")]
        return tuple(headers)

    def _rate_limit_delay(self, response: Response) -> float | None:
        """Seconds to wait if this answer is a rate limit, else None."""
        if response.status not in (403, 429):
            return None
        headers = response.headers
        if "retry-after" in headers:
            try:
                return max(0.0, float(headers["retry-after"]))
            except ValueError:
                return self.max_backoff_seconds + 1
        if headers.get("x-ratelimit-remaining") == "0":
            try:
                return max(0.0, float(headers.get("x-ratelimit-reset", "")) - self._clock())
            except ValueError:
                return self.max_backoff_seconds + 1
        return None

    def get(self, url: str, source: str, extra: tuple = ()) -> tuple[Response | None, Fact | None]:
        """One GET with a bounded back-off; ``(response, None)`` or ``(None, unreadable)``."""
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self._fetch(Request(url, self._headers(url, extra)))
            except FetchError as error:
                return None, unreadable(source, f"transport failure: {error}")
            delay = self._rate_limit_delay(response)
            if delay is None:
                return response, None
            if delay > self.max_backoff_seconds or attempt == self.max_attempts:
                return None, unreadable(
                    source, f"rate limited (HTTP {response.status}); the limit resets in "
                    f"{int(delay)} s, which is not waited for here")
            self.backoffs.append(f"{source}: backed off {int(delay) + 1} s")
            self._sleep(delay + 1)
        return None, unreadable(source, "rate limited")  # pragma: no cover

    def get_json(self, url: str, source: str, *, absent_on_404: bool = False,
                 extra: tuple = ()) -> tuple[Any, Fact | None]:
        """Parsed JSON, or a non-ok Fact: 404 is ``absent`` only where it is meaningful."""
        response, failure = self.get(url, source, extra)
        if failure is not None:
            return None, failure
        if response.status == 404 and absent_on_404:
            return None, absent(source, "HTTP 404")
        if response.status != 200:
            return None, unreadable(source, f"HTTP {response.status}")
        try:
            return json.loads(response.body.decode("utf-8")), None
        except (ValueError, UnicodeDecodeError) as error:
            return None, unreadable(source, f"the answer is not JSON: {error}")

    def _pages(self, url: str, source: str, key: str | None) -> Fact:
        """A list endpoint, following ``Link: rel=next`` for at most MAX_PAGES pages."""
        items: list = []
        next_url: str | None = url
        for _ in range(MAX_PAGES):
            response, failure = self.get(next_url, source)
            if failure is not None:
                return failure
            if response.status != 200:
                return unreadable(source, f"HTTP {response.status}")
            try:
                data = json.loads(response.body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as error:
                return unreadable(source, f"the answer is not JSON: {error}")
            page = data.get(key) if key and isinstance(data, dict) else data
            if not isinstance(page, list):
                return unreadable(source, "the answer has an unexpected shape")
            items += page
            next_url = _next_link(response.headers.get("link", ""))
            if next_url is None:
                return ok(items, source)
        return unreadable(source, f"more than {MAX_PAGES} pages; the answer is truncated")

    # -- git over https ----------------------------------------------------

    def remote_refs(self, repository: str | None = None) -> Fact:
        """``git ls-remote`` of the public repository: heads/main and the tags (peeled)."""
        repository = repository or self.repository
        url = f"{GITHUB_WEB}/{repository}.git/info/refs?service=git-upload-pack"
        source = f"git ls-remote https://github.com/{repository}.git"
        response, failure = self.get(url, source)
        if failure is not None:
            return failure
        if response.status != 200:
            return unreadable(source, f"HTTP {response.status}")
        try:
            refs = parse_ref_advertisement(response.body)
        except ValueError as error:
            return unreadable(source, f"the ref advertisement is malformed: {error}")
        return ok(refs, source)

    # -- GitHub REST -------------------------------------------------------

    def _api(self, path: str) -> str:
        return f"{GITHUB_API}/repos/{self.repository}/{path}"

    def workflow_runs(self, head_sha: str) -> Fact:
        """Every workflow run of one head commit (branch and tag events)."""
        fact = self._pages(self._api(f"actions/runs?head_sha={head_sha}&per_page=100"),
                           f"GitHub runs of {head_sha[:12]}", "workflow_runs")
        if not fact.ok:
            return fact
        runs = []
        for raw in fact.value:
            if isinstance(raw, dict) and raw.get("head_sha") == head_sha:
                runs.append({key: raw.get(key) for key in (
                    "id", "name", "event", "head_branch", "head_sha", "status", "conclusion",
                    "run_attempt", "html_url", "path")})
        return ok(sorted(runs, key=lambda run: run["id"] or 0), fact.source)

    def run_jobs(self, run_id: int) -> Fact:
        fact = self._pages(self._api(f"actions/runs/{run_id}/jobs?per_page=100"),
                           f"GitHub jobs of run {run_id}", "jobs")
        if not fact.ok:
            return fact
        return ok([{key: job.get(key) for key in ("id", "name", "status", "conclusion")}
                   for job in fact.value if isinstance(job, dict)], fact.source)

    def run_approvals(self, run_id: int) -> Fact:
        data, failure = self.get_json(self._api(f"actions/runs/{run_id}/approvals"),
                                      f"GitHub approvals of run {run_id}")
        if failure is not None:
            return failure
        if not isinstance(data, list):
            return unreadable(f"GitHub approvals of run {run_id}", "unexpected shape")
        approvals = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            user = entry.get("user") if isinstance(entry.get("user"), dict) else {}
            environments = [e.get("name") for e in entry.get("environments") or []
                            if isinstance(e, dict)]
            approvals.append({"state": entry.get("state"), "user": user.get("login"),
                              "environments": environments, "comment": entry.get("comment")})
        return ok(approvals, f"GitHub approvals of run {run_id}")

    def pending_deployments(self, run_id: int) -> Fact:
        source = f"GitHub pending deployments of run {run_id}"
        data, failure = self.get_json(self._api(f"actions/runs/{run_id}/pending_deployments"),
                                      source)
        if failure is not None:
            return failure
        if not isinstance(data, list):
            return unreadable(source, "unexpected shape")
        pending = []
        for entry in data:
            environment = entry.get("environment") if isinstance(entry, dict) else None
            if isinstance(environment, dict):
                pending.append({"environment": environment.get("name"),
                                "current_user_can_approve":
                                    bool(entry.get("current_user_can_approve"))})
        return ok(pending, source)

    def commit_statuses(self, sha: str) -> Fact:
        """The statuses of the context ``wfc/release-qualification``, newest first."""
        fact = self._pages(self._api(f"commits/{sha}/statuses?per_page=100"),
                           f"GitHub statuses of {sha[:12]}", None)
        if not fact.ok:
            return fact
        statuses = []
        for raw in fact.value:
            if not isinstance(raw, dict) or raw.get("context") != STATUS_CONTEXT:
                continue
            creator = raw.get("creator") if isinstance(raw.get("creator"), dict) else {}
            statuses.append({"id": raw.get("id"), "state": raw.get("state"),
                             "description": raw.get("description") or "",
                             "creator": creator.get("login"),
                             "created_at": raw.get("created_at") or "",
                             "target_url": raw.get("target_url")})
        statuses.sort(key=lambda s: (s["created_at"], s["id"] or 0), reverse=True)
        return ok(statuses, fact.source)

    def environment_protection(self, name: str) -> Fact:
        """Whether environment ``name`` has a required-reviewer rule; unreadable if it is not."""
        source = f"GitHub environment {name}"
        data, failure = self.get_json(self._api(f"environments/{name}"), source)
        if failure is not None:
            return failure
        if not isinstance(data, dict):
            return unreadable(source, "unexpected shape")
        reviewers: list[str] = []
        required = False
        for rule in data.get("protection_rules") or []:
            if isinstance(rule, dict) and rule.get("type") == "required_reviewers":
                required = True
                for entry in rule.get("reviewers") or []:
                    reviewer = entry.get("reviewer") if isinstance(entry, dict) else None
                    if isinstance(reviewer, dict) and reviewer.get("login"):
                        reviewers.append(reviewer["login"])
        return ok({"required_reviewers": required, "reviewers": sorted(reviewers)}, source)

    # -- the ES-7 credential (read-only; the probe of wfc_release_q1.py) -----

    def token_owner(self) -> Fact:
        """The login the Reader's token belongs to (``GET /user``) and the expiry GitHub
        reports for it in ``github-authentication-token-expiration``.

        ``absent`` is GitHub's HTTP 401: it does not accept the token. The expiry is
        None when the header is missing and ``""`` when it holds anything but a short
        date-and-time text; it is never interpreted here.
        """
        source = "GitHub authenticated user"
        if not self._token:
            return unreadable(source, "no token was given to read with")
        response, failure = self.get(f"{GITHUB_API}/user", source)
        if failure is not None:
            return failure
        if response.status == 401:
            return absent(source, "HTTP 401: GitHub does not accept the token")
        if response.status != 200:
            return unreadable(source, f"HTTP {response.status}")
        try:
            data = json.loads(response.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as error:
            return unreadable(source, f"the answer is not JSON: {error}")
        login = data.get("login") if isinstance(data, dict) else None
        if not isinstance(login, str) or not _LOGIN.fullmatch(login):
            return unreadable(source, "the answer names no login")
        expiry = next((str(v) for k, v in response.headers.items()
                       if str(k).lower() == "github-authentication-token-expiration"), None)
        if expiry is not None:
            expiry = expiry.strip() if _EXPIRY_TEXT.fullmatch(expiry.strip()) else ""
        return ok({"login": login, "expiry": expiry}, source)

    def commit_status_access(self, ref: str) -> Fact:
        """Whether the commit statuses of ``ref`` can be read: ``ok`` (HTTP 200), ``absent``
        (HTTP 401, 403 or 404: not with this token) or unreadable."""
        source = f"GitHub statuses of {ref[:40]}"
        response, failure = self.get(self._api(f"commits/{ref}/statuses?per_page=1"), source)
        if failure is not None:
            return failure
        if response.status == 200:
            return ok(True, source)
        if response.status in (401, 403, 404):
            return absent(source, f"HTTP {response.status}")
        return unreadable(source, f"HTTP {response.status}")

    def repository_variable(self, name: str) -> Fact:
        """The value of the Actions repository variable ``name``; HTTP 404 is ``absent``.

        Reading a variable needs a token with the *Variables: read* permission; without
        one GitHub answers 401 or 403, which is ``unreadable``, never a value.
        """
        source = f"GitHub repository variable {name}"
        data, failure = self.get_json(self._api(f"actions/variables/{name}"), source,
                                      absent_on_404=True)
        if failure is not None:
            return failure
        value = data.get("value") if isinstance(data, dict) else None
        if not isinstance(value, str):
            return unreadable(source, "the answer holds no value")
        return ok(value, source)

    def github_release(self, tag: str) -> Fact:
        """The GitHub Release of ``tag`` with its assets and, when listed, their digests."""
        source = f"GitHub Release {tag}"
        data, failure = self.get_json(self._api(f"releases/tags/{tag}"), source,
                                      absent_on_404=True)
        if failure is not None:
            return failure
        if not isinstance(data, dict):
            return unreadable(source, "unexpected shape")
        assets = []
        for asset in data.get("assets") or []:
            if isinstance(asset, dict) and isinstance(asset.get("name"), str):
                digest = asset.get("digest")
                digest = digest.removeprefix("sha256:") if isinstance(digest, str) else None
                assets.append({"name": asset["name"], "sha256": digest,
                               "url": asset.get("browser_download_url")})
        return ok({"tag": data.get("tag_name"), "draft": bool(data.get("draft")),
                   "assets": sorted(assets, key=lambda a: a["name"])}, source)

    def checksums_asset(self, url: str) -> Fact:
        """``SHA256SUMS.txt`` of the GitHub Release: ``{file name: sha256}``."""
        source = "GitHub Release asset SHA256SUMS.txt"
        response, failure = self.get(url, source)
        if failure is not None:
            return failure
        if response.status != 200:
            return unreadable(source, f"HTTP {response.status}")
        sums = {}
        for line in response.body.decode("utf-8", "replace").splitlines():
            match = re.fullmatch(r"([0-9a-f]{64}) [ *](\S+)", line.strip())
            if match:
                sums[match[2]] = match[1]
        return ok(sums, source)

    # -- package indexes ---------------------------------------------------

    def index_files(self, index_url: str, version: str, label: str) -> Fact:
        """The files an index lists for ``version`` (JSON API); 404 is ``absent``."""
        source = f"{label} JSON API {PROJECT} {version}"
        url = (f"{index_url.rstrip('/')}/{urllib.parse.quote(PROJECT)}/"
               f"{urllib.parse.quote(version)}/json")
        data, failure = self.get_json(url, source, absent_on_404=True)
        if failure is not None:
            return failure
        if not isinstance(data, dict) or not isinstance(data.get("urls"), list):
            return unreadable(source, "the answer lacks `urls`")
        files = []
        for entry in data["urls"]:
            if not isinstance(entry, dict):
                return unreadable(source, "a file entry is not an object")
            digests = entry.get("digests") if isinstance(entry.get("digests"), dict) else {}
            files.append({"filename": entry.get("filename"), "packagetype": entry.get("packagetype"),
                          "url": entry.get("url"), "sha256": digests.get("sha256")})
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        return ok({"version": info.get("version"),
                   "files": sorted(files, key=lambda f: str(f["filename"]))}, source)


def _next_link(header: str) -> str | None:
    for part in header.split(","):
        match = re.fullmatch(r'\s*<([^>]+)>;\s*rel="next"\s*', part)
        if match:
            return match[1]
    return None


def parse_ref_advertisement(body: bytes) -> dict:
    """Parse a smart-HTTP v0 advertisement into ``{"heads_main", "tags", "peeled"}``.

    ``tags`` maps ``refs/tags/NAME`` to the object it names; ``peeled`` maps the
    same name to the commit an *annotated* tag points to (absent for a
    lightweight tag).
    """
    position = 0
    refs: dict[str, str] = {}
    peeled: dict[str, str] = {}
    seen_service = False
    while position < len(body):
        try:
            length = int(body[position:position + 4], 16)
        except ValueError as error:
            raise ValueError("a packet length is not hexadecimal") from error
        if length == 0:
            position += 4
            continue
        if length < 4 or position + length > len(body):
            raise ValueError("a packet overruns the answer")
        payload = body[position + 4:position + length].rstrip(b"\n")
        position += length
        text = payload.split(b"\0", 1)[0].decode("utf-8", "replace")
        if text.startswith("# service="):
            seen_service = True
            continue
        sha, _, name = text.partition(" ")
        if not _SHA1.fullmatch(sha) or not name:
            continue
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        else:
            refs[name] = sha
    if not seen_service:
        raise ValueError("no `# service=git-upload-pack` header")
    return {"heads_main": refs.get("refs/heads/main"),
            "tags": {k: v for k, v in refs.items() if k.startswith("refs/tags/")},
            "peeled": {k: v for k, v in peeled.items() if k.startswith("refs/tags/")}}


# ------------------------------------------------------------------ local git

READ_ONLY_GIT = frozenset({
    "rev-parse", "log", "show", "cat-file", "rev-list", "merge-base", "ls-tree", "status",
    "symbolic-ref", "for-each-ref",
})


class ReadOnlyViolation(Exception):
    """A command that is not on the read-only list was asked for."""


class Result(NamedTuple):
    returncode: int
    stdout: str
    stderr: str


def default_run(argv, *, cwd=None, env=None, timeout=60) -> Result:
    """Run one argv without a shell; a failure to start is a result, not a raise."""
    try:
        done = subprocess.run([str(a) for a in argv], cwd=cwd, env=env, capture_output=True,
                              text=True, errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return Result(124, "", f"timed out after {timeout} seconds")
    except OSError as error:
        return Result(127, "", str(error))
    return Result(done.returncode, done.stdout, done.stderr)


def _git_environment() -> dict:
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    environment.update({"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0",
                        "LC_ALL": "C"})
    return environment


class LocalGit:
    """Read-only access to one local repository through an injectable runner."""

    def __init__(self, repository: Path, run: Callable[..., Result] = default_run):
        self.repository = Path(repository)
        self._run = run

    def git(self, *args: str) -> Result:
        if not args or args[0] not in READ_ONLY_GIT:
            raise ReadOnlyViolation(f"git {' '.join(args[:1])!r} is not a read-only command")
        return self._run(["git", "-C", str(self.repository), *args], env=_git_environment())

    def rev(self, ref: str) -> str | None:
        result = self.git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None

    def has_object(self, sha: str) -> bool:
        return self.git("cat-file", "-e", f"{sha}^{{commit}}").returncode == 0

    def is_ancestor(self, ancestor: str, descendant: str) -> bool | None:
        """True, False, or None when an object is not known locally."""
        if not (self.has_object(ancestor) and self.has_object(descendant)):
            return None
        return self.git("merge-base", "--is-ancestor", ancestor, descendant).returncode == 0

    def head_branch(self) -> str | None:
        result = self.git("symbolic-ref", "-q", "--short", "HEAD")
        return result.stdout.strip() if result.returncode == 0 else None

    def tree_clean(self) -> bool | None:
        result = self.git("status", "--porcelain")
        if result.returncode != 0:
            return None
        return not result.stdout.strip()

    def first_parent_log(self, ref: str, limit: int = 500) -> list[dict]:
        result = self.git("log", ref, "--first-parent", f"-n{limit}", "--format=%H%x09%P%x09%s")
        if result.returncode != 0:
            return []
        entries = []
        for line in result.stdout.splitlines():
            sha, _, rest = line.partition("\t")
            parents, _, subject = rest.partition("\t")
            entries.append({"sha": sha, "parents": parents.split(), "subject": subject})
        return entries

    def commits_between(self, base: str, tip: str) -> list[str] | None:
        result = self.git("rev-list", f"{base}..{tip}")
        return result.stdout.split() if result.returncode == 0 else None

    def blob(self, commit: str, path: str) -> str | None:
        result = self.git("show", f"{commit}:{path}")
        return result.stdout if result.returncode == 0 else None

    def list_tree(self, commit: str, path: str) -> list[str] | None:
        result = self.git("ls-tree", "--name-only", commit, f"{path.rstrip('/')}/")
        if result.returncode != 0:
            return None
        return [line.rsplit("/", 1)[-1] for line in result.stdout.splitlines()]

    def last_commit_touching(self, path: str) -> str | None:
        result = self.git("log", "-1", "--format=%H", "--", path)
        return result.stdout.strip() or None if result.returncode == 0 else None


def read_local_main(git: LocalGit) -> Fact:
    source = "local Git"
    sha = git.rev("refs/heads/main")
    if sha is None:
        return unreadable(source, "local branch 'main' does not exist or the repository is unreadable")
    return ok({"sha": sha, "origin_main": git.rev("refs/remotes/origin/main"),
               "head_branch": git.head_branch(), "tree_clean": git.tree_clean()}, source)


def read_pyproject_version(git: LocalGit, commit: str) -> str | None:
    text = git.blob(commit, "pyproject.toml")
    if text is None:
        return None
    try:
        return tomllib.loads(text)["project"]["version"]
    except (tomllib.TOMLDecodeError, KeyError, TypeError):
        return None


def read_notes_marker(git: LocalGit, commit: str, version: str) -> str | None:
    """The heading remainder of the notes section of ``version``: ``(released)``, ``planned``…"""
    text = git.blob(commit, RELEASE_NOTES)
    if text is None:
        return None
    for line in text.splitlines():
        match = _NOTES_HEADING.match(line)
        if match and match[1] == version:
            return match[2].strip()
    return None


# ------------------------------------------------------------- local evidence

def read_json_file(path: Path | None, label: str) -> Fact:
    """A local JSON evidence file: absent if missing, unreadable if it cannot be parsed."""
    source = label
    if path is None:
        return absent(source, "no path given")
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return absent(source, "the file does not exist")
    except OSError as error:
        return unreadable(source, f"the file cannot be read: {error.__class__.__name__}")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as error:
        return unreadable(source, f"the file is not JSON: {error}")
    if not isinstance(data, dict):
        return unreadable(source, "the file is not a JSON object")
    return ok({"data": data, "sha256": _sha256(raw)}, source)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class WfcStatus(NamedTuple):
    classification: str | None
    run_status: str | None
    run_id: str | None
    message: str | None


def read_wfc_status(run: Callable[..., Result], wfc: str, checkout: Path) -> Fact:
    """``wfc status --repository CHECKOUT``; the printed lines only, never a guess."""
    source = f"wfc status {Path(checkout).name}"
    result = run([wfc, "status", "--repository", str(checkout)], env=None, timeout=60)
    fields = {}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition(": ")
        if sep and key in ("CLASSIFICATION", "RUN STATUS", "RUN ID", "MESSAGE"):
            fields.setdefault(key, value.strip())
    if "CLASSIFICATION" not in fields:
        return unreadable(source, f"no classification printed (exit {result.returncode})")
    return ok(WfcStatus(fields.get("CLASSIFICATION"), fields.get("RUN STATUS"),
                        fields.get("RUN ID"), fields.get("MESSAGE"))._asdict(), source)


def read_archive(evidence: Path, run_id: str, run: Callable[..., Result]) -> Fact:
    """The archive of one Run in a Q1 Evidence repository (the layout the P3 verifier read).

    ``archive/**/<dir containing the Run's hex id>`` holding ``manifest.json``, ``audit.json``
    and a ``run.json``; reports whether it is committed and whether the independent review
    accepted with no open Finding.
    """
    source = f"archive of {run_id}"
    root = Path(evidence) / "archive"
    if not root.is_dir():
        return absent(source, "the Evidence repository has no archive directory")
    needle = run_id[4:] if run_id.startswith("RUN-") else run_id
    directories = sorted(d for d in root.rglob("*") if d.is_dir() and needle in d.name)
    if len(directories) != 1:
        return absent(source, f"{len(directories)} archive directories for the Run")
    directory = directories[0]
    value: dict = {"directory": directory.relative_to(evidence).as_posix(),
                   "has_manifest": (directory / "manifest.json").is_file(),
                   "has_audit": (directory / "audit.json").is_file()}
    git = LocalGit(evidence, run)
    value["committed"] = bool(git.last_commit_touching(value["directory"]))
    findings_open = None
    review_accepted = None
    run_files = sorted(directory.rglob("run.json"))
    if run_files:
        try:
            record = json.loads(run_files[0].read_text(encoding="utf-8"))
            hops = [h for h in record.get("hops", []) if h.get("role") == "independent_reviewer"]
            review_accepted = bool(hops) and hops[-1].get("applied_route") == "accept" \
                and hops[-1].get("outcome") == "completed"
            findings_open = any(f.get("state") not in ("resolved", "closed", "withdrawn")
                                for f in record.get("findings") or [])
        except (OSError, ValueError, AttributeError):
            return unreadable(source, "run.json cannot be read")
    value["review_accepted"] = review_accepted
    value["findings_open"] = findings_open
    return ok(value, source)
