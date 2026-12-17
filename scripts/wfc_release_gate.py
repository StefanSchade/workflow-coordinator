#!/usr/bin/env python3
"""Qualification gate of the release workflow: the CI side of the binding (RPS-WI-05).

The binding of a passed Q1 qualification to the pending PyPI approval
(docs/warm_storage/post-beta-planning/release-process-simplification/
qualification-binding.adoc, "Recommendation"): the Operator posts one commit
status on the tagged commit, context `wfc/release-qualification`, state
`success` and the description `w=<wheel SHA-256> s=<sdist SHA-256>`, after
both Q1 Runs passed and the qualification record is committed
(`scripts/wfc_release_q1.py post-status`). This script reads that status in
CI. It only ever *refuses*: a pass lets the workflow go on to the human
approval of the `pypi` environment, which stays the one authorization of the
publication (decisions 5 and 6). It has no write path to GitHub or to an index:
its only HTTP method is GET.

Subcommands:

  wait                 Re-verify dist/ (exactly one wheel and one sdist, and
                       SHA256SUMS.txt when present), then poll the statuses of
                       the tagged commit at a bounded interval and apply the
                       decision table of the binding:

    the variable naming the designated account is unset  fail now  account_unset
    any `failure` or `error` by the designated account   fail now  final_failure
    latest status by another account                    fail now  foreign_writer
    latest `success` by the account, digests equal       pass      qualified
    latest `success` by the account, digests differ      fail now  digest_mismatch
    none, or only `pending`                              wait      waiting
    time limit reached while waiting                     fail      timeout

                       Anything the table does not name (an unknown state, a
                       `pending` after a `success`) fails now as
                       unexpected_state; statuses that cannot be read fail
                       after a bounded number of consecutive attempts.
  check-before-upload  After the approval, before the upload to PyPI, three
                       checks in this order, each failing closed:
                       (1) the gate decision once more: anything but `pass`
                       refuses (a status changed after the gate passed is a
                       stale record); (2) the run's approvals hold one
                       `approved` review for the `pypi` environment (an
                       approval is never inferred from a running job); (3)
                       PyPI's JSON for the version: a file already there with
                       the *same* SHA-256 leaves the upload set, a file with a
                       *different* SHA-256 or a file dist/ does not hold
                       refuses. The upload set is copied into --upload-dir (new
                       or empty); dist/ is never changed. An empty upload set
                       ends with `upload=false` and nothing to upload.

Where the facts come from: --sha, --repository and --run-id default to
GITHUB_SHA, GITHUB_REPOSITORY and GITHUB_RUN_ID; the designated account is read
from the environment variable named by --account-env (default
WFC_RELEASE_STATUS_ACCOUNT, set by the workflow from the repository variable);
the API token from the variable named by --token-env (default GITHUB_TOKEN). The
token is sent only to the host of --api-url and is never printed. Every URL is
https (http only on a loopback host, for a local fixture).

Exit status: 0 pass (for check-before-upload: the upload set is ready, possibly
empty), 1 fail (the reason is named on stdout as `gate: fail (ROW): detail`), 2
a usage error. Standard library only: the workflow runs this file on its own.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, NamedTuple

STATUS_CONTEXT = "wfc/release-qualification"
PYPI_ENVIRONMENT = "pypi"
PROJECT = "workflow-coordinator"
DEFAULT_API_URL = "https://api.github.com"
DEFAULT_PYPI_URL = "https://pypi.org/pypi"
DEFAULT_ACCOUNT_ENV = "WFC_RELEASE_STATUS_ACCOUNT"
DEFAULT_TOKEN_ENV = "GITHUB_TOKEN"
CHECKSUMS = "SHA256SUMS.txt"

# GitHub's limit of a commit status description [X-4]; a success description
# is 133 characters.
DESCRIPTION_LIMIT = 140
DEFAULT_INTERVAL_SECONDS = 60
MIN_INTERVAL_SECONDS = 10
MAX_INTERVAL_SECONDS = 900
DEFAULT_TIMEOUT_SECONDS = 5 * 3600
# Below the time limit of a hosted job (about six hours [X-5]), so that the
# gate ends with its own named reason, never with a cancelled job.
MAX_TIMEOUT_SECONDS = 5 * 3600 + 1800
MAX_UNREADABLE_POLLS = 5
MAX_PAGES = 10
MAX_BYTES = 8 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 30

PASS, FAIL, WAIT = "pass", "fail", "wait"
FAILURE_STATES = ("failure", "error")
KNOWN_STATES = ("pending", "success", "failure", "error")

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SHA256 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"[0-9a-f]{40}")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
REPOSITORY_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")
_RUN_ID = re.compile(r"[0-9]{1,20}")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:(?:a|b|rc)[0-9]+)?")
_SUCCESS_DESCRIPTION = re.compile(r"w=([0-9a-f]{64}) s=([0-9a-f]{64})")


class Decision(NamedTuple):
    """One outcome (pass, fail or wait), the row of the table it comes from and why."""

    outcome: str
    row: str
    detail: str


class Fact(NamedTuple):
    """What a reader observed: ``value`` when ``ok``, else the reason it could not."""

    ok: bool
    value: object = None
    detail: str = ""
    missing: bool = False


# ------------------------------------------------------------- descriptions

def success_description(digests: dict) -> str:
    """The description of a `success` status: both digests, 133 characters."""
    for kind in ("wheel", "sdist"):
        if not isinstance(digests.get(kind), str) or not _SHA256.fullmatch(digests[kind]):
            raise ValueError(f"the {kind} digest is not 64 lower-case hex digits")
    return check_description(f"w={digests['wheel']} s={digests['sdist']}")


def check_description(text: str) -> str:
    """``text`` if it is a single line within the description limit, else ValueError."""
    if not text or "\n" in text or len(text) > DESCRIPTION_LIMIT:
        raise ValueError(f"a status description is one line of at most {DESCRIPTION_LIMIT} "
                         f"characters ({len(text or '')} given)")
    return text


def parse_success_description(text) -> dict | None:
    """``{"wheel", "sdist"}`` of a success description, or None if it is not one."""
    match = _SUCCESS_DESCRIPTION.fullmatch(text.strip()) if isinstance(text, str) else None
    return {"wheel": match[1], "sdist": match[2]} if match else None


# ---------------------------------------------------------------- decisions

def account_decision(account) -> Decision | None:
    """A failing decision if the designated account is unset or not a login, else None."""
    if not isinstance(account, str) or not account.strip():
        return Decision(FAIL, "account_unset", "the variable naming the designated account is "
                        "unset; configuration missing, the gate fails closed")
    if not LOGIN.fullmatch(account):
        return Decision(FAIL, "account_unset", "the variable naming the designated account does "
                        "not hold a GitHub login; configuration missing, the gate fails closed")
    return None


def qualification_statuses(statuses) -> list[dict]:
    """The statuses of the qualification context, newest first."""
    own_context = [s for s in statuses if s.get("context") == STATUS_CONTEXT]
    return sorted(own_context, key=lambda s: (str(s.get("created_at") or ""),
                                              s.get("id") if isinstance(s.get("id"), int) else 0),
                  reverse=True)


def gate_decision(account, statuses, digests: dict) -> Decision:
    """The decision table of the binding over the statuses of the tagged commit.

    ``statuses`` are the commit's statuses as ``{"context", "state", "description",
    "creator", "created_at", "id"}``; only the qualification context counts.
    ``digests`` are the SHA-256 of the wheel and the sdist in dist/.
    """
    unset = account_decision(account)
    if unset is not None:
        return unset
    ordered = qualification_statuses(statuses)
    final = [s for s in ordered if s.get("creator") == account
             and s.get("state") in FAILURE_STATES]
    if final:
        return Decision(FAIL, "final_failure", f"`{final[0].get('state')}` by {account}: a failed "
                        "qualification is final for the version")
    if not ordered:
        return Decision(WAIT, "waiting", f"no `{STATUS_CONTEXT}` status yet; Q1 still running")
    latest = ordered[0]
    if latest.get("creator") != account:
        return Decision(FAIL, "foreign_writer", "the latest status is by "
                        f"{latest.get('creator')!r}, not by the designated account {account}")
    if latest.get("state") == "success":
        posted = parse_success_description(latest.get("description"))
        if posted is not None and posted == {"wheel": digests["wheel"],
                                             "sdist": digests["sdist"]}:
            return Decision(PASS, "qualified", f"`success` by {account} for wheel "
                            f"{digests['wheel']} and sdist {digests['sdist']}")
        return Decision(FAIL, "digest_mismatch", "the `success` status names other bytes than "
                        f"dist/ (identity mismatch or stale record): {latest.get('description')!r}")
    if all(s.get("state") == "pending" for s in ordered):
        return Decision(WAIT, "waiting", "only `pending` so far; Q1 still running")
    return Decision(FAIL, "unexpected_state", f"the latest status is `{latest.get('state')}` "
                    "after another state; the table names no such sequence")


def approval_decision(approvals) -> Decision:
    """Pass only if one review of the run is `approved` for the `pypi` environment."""
    for entry in approvals:
        environments = entry.get("environments") or []
        if entry.get("state") == "approved" and PYPI_ENVIRONMENT in environments:
            return Decision(PASS, "approved",
                            f"`{PYPI_ENVIRONMENT}` approved by {entry.get('user')}")
    return Decision(FAIL, "approval_absent", "the run holds no `approved` review for "
                    f"`{PYPI_ENVIRONMENT}`; an approval is never inferred")


def upload_decision(dist: dict, published) -> tuple[Decision, list[str]]:
    """``(decision, upload set)`` from dist/ ``{name: sha256}`` and PyPI's files of the version.

    ``published`` is a list of ``{"filename", "sha256"}``. A file PyPI already holds
    with the same digest leaves the upload set; a different digest, a file dist/ does
    not hold or a file without a digest refuses.
    """
    skipped = []
    for entry in published:
        name, digest = entry.get("filename"), entry.get("sha256")
        if name not in dist:
            return Decision(FAIL, "pypi_unexpected_file", f"PyPI holds {name!r} for this "
                            "version, which dist/ does not hold"), []
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            return Decision(FAIL, "pypi_digest_missing", f"PyPI gives no SHA-256 for {name}"), []
        if digest != dist[name]:
            return Decision(FAIL, "pypi_different_file", f"PyPI holds {name} with SHA-256 "
                            f"{digest}; dist/ has {dist[name]}"), []
        skipped.append(name)
    upload = sorted(name for name in dist if name not in skipped)
    if not upload:
        return Decision(PASS, "nothing_to_upload", "PyPI already holds every file of dist/ with "
                        "the same SHA-256; nothing is uploaded"), []
    detail = f"upload {', '.join(upload)}"
    if skipped:
        detail += f"; already on PyPI with the same SHA-256: {', '.join(sorted(skipped))}"
    return Decision(PASS, "upload", detail), upload


def pre_upload_decision(account, statuses, digests: dict, approvals, dist: dict,
                        published) -> tuple[Decision, list[str]]:
    """The three pre-upload checks in their order; the first that does not pass decides."""
    gate = gate_decision(account, statuses, digests)
    if gate.outcome != PASS:
        return Decision(FAIL, gate.row, "the gate decision no longer passes (a status changed "
                        f"after the gate passed is a stale record): {gate.detail}"), []
    approval = approval_decision(approvals)
    if approval.outcome != PASS:
        return approval, []
    return upload_decision(dist, published)


# ---------------------------------------------------------------------- dist

def read_dist(directory: Path, version: str) -> tuple[dict, dict]:
    """``({"wheel", "sdist"} -> sha256, {file name -> sha256})`` of dist/; ValueError if odd.

    dist/ holds exactly one wheel and one sdist of ``version`` (and SHA256SUMS.txt,
    which then lists exactly those two with their digests); nothing is a symlink.
    """
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError(f"{directory} is not a directory")
    names = sorted(os.listdir(directory))
    wheels = [n for n in names if n.endswith(".whl")]
    sdists = [n for n in names if n.endswith(".tar.gz")]
    others = [n for n in names if n not in wheels and n not in sdists and n != CHECKSUMS]
    if len(wheels) != 1 or len(sdists) != 1 or others:
        raise ValueError(f"dist/ must hold exactly one wheel and one sdist; it holds {names}")
    wheel, sdist = wheels[0], sdists[0]
    if f"-{version}-" not in wheel or not sdist.endswith(f"-{version}.tar.gz"):
        raise ValueError(f"dist/ holds {wheel} and {sdist}, not the files of {version}")
    files = {}
    for name in (wheel, sdist):
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{name} is not a regular file")
        files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    checksums = directory / CHECKSUMS
    if CHECKSUMS in names:
        if checksums.is_symlink() or not checksums.is_file():
            raise ValueError(f"{CHECKSUMS} is not a regular file")
        listed = {}
        for line in checksums.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"([0-9a-f]{64}) [ *](\S+)", line.strip())
            if not match or match[2] in listed:
                raise ValueError(f"{CHECKSUMS} has an unexpected line: {line!r}")
            listed[match[2]] = match[1]
        if listed != files:
            raise ValueError(f"{CHECKSUMS} does not match dist/ (the checked artifact changed)")
    return {"wheel": files[wheel], "sdist": files[sdist]}, files


# -------------------------------------------------------------------- reader

class Response(NamedTuple):
    status: int
    headers: dict
    body: bytes


class FetchError(Exception):
    """A transport failure (no answer at all)."""


def check_url(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return
    if parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS:
        return
    raise FetchError(f"only https URLs (or http on loopback) are read: {url}")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Every redirect target is checked, and credentials never follow a host change."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and (urllib.parse.urlsplit(newurl).hostname
                                       != urllib.parse.urlsplit(req.full_url).hostname):
            for name in list(redirected.headers):
                if name.lower() == "authorization":
                    del redirected.headers[name]
            redirected.unredirected_hdrs.pop("Authorization", None)
        return redirected


def default_fetch(url: str, headers: dict) -> Response:
    """GET one URL (at most MAX_BYTES); an HTTP error status is a Response."""
    check_url(url)
    wire = urllib.request.Request(url, method="GET", headers=dict(headers))
    opener = urllib.request.build_opener(_CheckedRedirects())
    try:
        with opener.open(wire, timeout=FETCH_TIMEOUT_SECONDS) as answer:
            body = answer.read(MAX_BYTES + 1)
            status = answer.status
            answer_headers = {k.lower(): v for k, v in answer.headers.items()}
    except urllib.error.HTTPError as error:
        body = error.read(MAX_BYTES + 1)
        status, answer_headers = error.code, {k.lower(): v for k, v in error.headers.items()}
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise FetchError(f"{url}: {error}") from error
    if len(body) > MAX_BYTES:
        raise FetchError(f"{url}: more than {MAX_BYTES} bytes")
    return Response(status, answer_headers, body)


def _next_link(header: str) -> str | None:
    for part in (header or "").split(","):
        match = re.fullmatch(r'\s*<([^>]+)>;\s*rel="next"\s*', part)
        if match:
            return match[1]
    return None


class Reader:
    """The thin reader of the gate: GitHub statuses and approvals, PyPI's JSON; GET only."""

    def __init__(self, fetch: Callable[[str, dict], Response] = default_fetch, *,
                 api_url: str = DEFAULT_API_URL, repository: str, token: str | None = None):
        self._fetch = fetch
        self.api_url = api_url.rstrip("/")
        self.repository = repository
        self._token = token or None

    def _headers(self, url: str) -> dict:
        headers = {"User-Agent": "wfc-release-gate", "Accept": "application/vnd.github+json"}
        if self._token and (urllib.parse.urlsplit(url).hostname
                            == urllib.parse.urlsplit(self.api_url).hostname):
            headers["Authorization"] = f"Bearer {self._token}"
            headers["X-GitHub-Api-Version"] = "2022-11-28"
        return headers

    def _redact(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    def _get_json(self, url: str, source: str, *, missing_on_404: bool = False):
        try:
            check_url(url)
            response = self._fetch(url, self._headers(url))
        except FetchError as error:
            detail = self._redact(f"{source}: transport failure: {error}")
            return None, Fact(False, detail=detail), ""
        if response.status == 404 and missing_on_404:
            return None, Fact(True, None, missing=True), ""
        if response.status != 200:
            return None, Fact(False, detail=f"{source}: HTTP {response.status}"), ""
        try:
            data = json.loads(response.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as error:
            return None, Fact(False, detail=f"{source}: the answer is not JSON: {error}"), ""
        return data, None, _next_link(response.headers.get("link", ""))

    def statuses(self, sha: str) -> Fact:
        """Every status of the commit (all contexts), normalized; paginated, bounded."""
        source = f"statuses of {sha[:12]}"
        url: str | None = (f"{self.api_url}/repos/{self.repository}/commits/{sha}/statuses"
                           "?per_page=100")
        found: list[dict] = []
        for _ in range(MAX_PAGES):
            data, failure, url = self._get_json(url, source)
            if failure is not None:
                return failure
            if not isinstance(data, list):
                return Fact(False, detail=f"{source}: the answer has an unexpected shape")
            for raw in data:
                if not isinstance(raw, dict):
                    return Fact(False, detail=f"{source}: a status is not an object")
                creator = raw.get("creator") if isinstance(raw.get("creator"), dict) else {}
                found.append({"context": raw.get("context"), "state": raw.get("state"),
                              "description": raw.get("description") or "",
                              "creator": creator.get("login"), "created_at": raw.get("created_at"),
                              "id": raw.get("id")})
            if url is None:
                return Fact(True, found)
        return Fact(False, detail=f"{source}: more than {MAX_PAGES} pages; not read to the end")

    def approvals(self, run_id: str) -> Fact:
        """The reviews of the run's deployments: state, user and environment names."""
        source = f"approvals of run {run_id}"
        data, failure, _ = self._get_json(
            f"{self.api_url}/repos/{self.repository}/actions/runs/{run_id}/approvals", source)
        if failure is not None:
            return failure
        if not isinstance(data, list):
            return Fact(False, detail=f"{source}: the answer has an unexpected shape")
        approvals = []
        for entry in data:
            if not isinstance(entry, dict):
                return Fact(False, detail=f"{source}: a review is not an object")
            user = entry.get("user") if isinstance(entry.get("user"), dict) else {}
            names = [e.get("name") for e in entry.get("environments") or [] if isinstance(e, dict)]
            approvals.append({"state": entry.get("state"), "user": user.get("login"),
                              "environments": names})
        return Fact(True, approvals)

    def pypi_files(self, index_url: str, project: str, version: str) -> Fact:
        """PyPI's files of the version as ``{"filename", "sha256"}``; 404 is no file."""
        source = f"PyPI JSON of {project} {version}"
        url = (f"{index_url.rstrip('/')}/{urllib.parse.quote(project)}/"
               f"{urllib.parse.quote(version)}/json")
        data, failure, _ = self._get_json(url, source, missing_on_404=True)
        if failure is not None:
            return Fact(True, []) if failure.missing else failure
        if not isinstance(data, dict) or not isinstance(data.get("urls"), list):
            return Fact(False, detail=f"{source}: the answer lacks `urls`")
        files = []
        for entry in data["urls"]:
            if not isinstance(entry, dict) or not isinstance(entry.get("filename"), str):
                return Fact(False, detail=f"{source}: a file entry has no file name")
            digests = entry.get("digests") if isinstance(entry.get("digests"), dict) else {}
            files.append({"filename": entry["filename"], "sha256": digests.get("sha256")})
        return Fact(True, files)


# -------------------------------------------------------------------- the wait

def wait_for_decision(read: Callable[[], Fact], account, digests: dict, *, interval: float,
                      timeout: float, sleep: Callable[[float], None] = time.sleep,
                      clock: Callable[[], float] = time.monotonic,
                      report: Callable[[str], None] = print) -> Decision:
    """Poll until the table passes or fails, or the time limit ends the wait (fail)."""
    unset = account_decision(account)
    if unset is not None:
        return unset
    deadline = clock() + timeout
    unreadable = 0
    last = None
    while True:
        fact = read()
        if fact.ok:
            unreadable = 0
            decision = gate_decision(account, fact.value, digests)
        else:
            unreadable += 1
            if unreadable >= MAX_UNREADABLE_POLLS:
                return Decision(FAIL, "unreadable", f"{fact.detail} ({unreadable} reads in a row)")
            decision = Decision(WAIT, "unreadable", fact.detail)
        if decision.outcome != WAIT:
            return decision
        if (decision.row, decision.detail) != last:
            report(f"gate: wait ({decision.row}): {decision.detail}")
            last = (decision.row, decision.detail)
        remaining = deadline - clock()
        if remaining <= 0:
            return Decision(FAIL, "timeout", f"the time limit of {int(timeout)} s ended the wait "
                            "without a qualification status (missing evidence)")
        sleep(min(interval, remaining))


# ----------------------------------------------------------------------- CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wfc_release_gate.py", description=__doc__.split("\n\n")[0],
        epilog=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--dist", type=Path, default=Path("dist"),
                       help="the downloaded release-dist directory (default: dist)")
        p.add_argument("--version", required=True, help="the release version, e.g. 0.1.0b5")
        p.add_argument("--sha", default=None, help="the tagged commit (default: $GITHUB_SHA)")
        p.add_argument("--repository", default=None,
                       help="OWNER/NAME (default: $GITHUB_REPOSITORY)")
        p.add_argument("--api-url", default=None,
                       help="the GitHub API (default: $GITHUB_API_URL or https://api.github.com)")
        p.add_argument("--account-env", default=DEFAULT_ACCOUNT_ENV,
                       help="the variable naming the designated account (default: %(default)s)")
        p.add_argument("--token-env", default=DEFAULT_TOKEN_ENV,
                       help="the variable holding the API token (default: %(default)s)")

    wait = sub.add_parser("wait", help="poll the qualification status until it passes or fails")
    common(wait)
    wait.add_argument("--interval", type=int, default=DEFAULT_INTERVAL_SECONDS,
                      help=f"seconds between polls, {MIN_INTERVAL_SECONDS} to "
                           f"{MAX_INTERVAL_SECONDS} (default: %(default)s)")
    wait.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS,
                      help=f"the time limit in seconds, at most {MAX_TIMEOUT_SECONDS} "
                           "(default: %(default)s)")

    before = sub.add_parser("check-before-upload",
                            help="the three checks after the approval, before the PyPI upload")
    common(before)
    before.add_argument("--run-id", default=None, help="the workflow run (default: $GITHUB_RUN_ID)")
    before.add_argument("--pypi-url", default=DEFAULT_PYPI_URL,
                        help="the PyPI JSON API (default: %(default)s)")
    before.add_argument("--project", default=PROJECT, help="the project (default: %(default)s)")
    before.add_argument("--upload-dir", type=Path, required=True,
                        help="the directory (new or empty) that receives the upload set")
    before.add_argument("--output", type=Path, default=None,
                        help="the step output file for `upload=true|false` "
                             "(default: $GITHUB_OUTPUT)")
    return parser


def _fail(decision: Decision) -> int:
    print(f"gate: fail ({decision.row}): {decision.detail}")
    return 1


def _setting(value, environ: dict, name: str, pattern: re.Pattern, what: str) -> str:
    value = value if value is not None else environ.get(name, "")
    if not pattern.fullmatch(value or ""):
        raise ValueError(f"{what} is missing or malformed (give it, or set {name})")
    return value


def main(argv=None, *, environ=None, fetch: Callable[[str, dict], Response] = default_fetch,
         sleep: Callable[[float], None] = time.sleep,
         clock: Callable[[], float] = time.monotonic) -> int:
    args = build_parser().parse_args(argv)
    environ = dict(os.environ if environ is None else environ)
    account = environ.get(args.account_env)
    unset = account_decision(account)
    if unset is not None:
        return _fail(unset)
    try:
        if not _VERSION.fullmatch(args.version):
            raise ValueError(f"--version {args.version!r} is not a release version")
        sha = _setting(args.sha, environ, "GITHUB_SHA", _COMMIT, "the tagged commit")
        repository = _setting(args.repository, environ, "GITHUB_REPOSITORY", REPOSITORY_NAME,
                              "the repository")
        run_id = _setting(args.run_id, environ, "GITHUB_RUN_ID", _RUN_ID, "the run ID") \
            if args.command == "check-before-upload" else None
        api_url = args.api_url or environ.get("GITHUB_API_URL") or DEFAULT_API_URL
        check_url(api_url)
        token = environ.get(args.token_env) or None
        if token is None:
            raise ValueError(f"no API token in ${args.token_env}")
        digests, dist = read_dist(args.dist, args.version)
    except (ValueError, FetchError, OSError) as error:
        return _fail(Decision(FAIL, "configuration", str(error)))
    print(f"gate: dist/ wheel {digests['wheel']} sdist {digests['sdist']}")
    reader = Reader(fetch, api_url=api_url, repository=repository, token=token)

    if args.command == "wait":
        if not MIN_INTERVAL_SECONDS <= args.interval <= MAX_INTERVAL_SECONDS \
                or not 0 < args.timeout <= MAX_TIMEOUT_SECONDS:
            return _fail(Decision(FAIL, "configuration", "--interval or --timeout out of bounds"))
        decision = wait_for_decision(lambda: reader.statuses(sha), account, digests,
                                     interval=args.interval, timeout=args.timeout,
                                     sleep=sleep, clock=clock)
        if decision.outcome != PASS:
            return _fail(decision)
        print(f"gate: pass ({decision.row}): {decision.detail}")
        return 0

    facts = {}
    for name, read in (("statuses", lambda: reader.statuses(sha)),
                       ("approvals", lambda: reader.approvals(run_id)),
                       ("published", lambda: reader.pypi_files(args.pypi_url, args.project,
                                                               args.version))):
        fact = read()
        if not fact.ok:
            return _fail(Decision(FAIL, "unreadable", fact.detail))
        facts[name] = fact.value
    decision, upload = pre_upload_decision(account, facts["statuses"], digests,
                                           facts["approvals"], dist, facts["published"])
    if decision.outcome != PASS:
        return _fail(decision)
    try:
        _stage_upload(args.dist, args.upload_dir, upload, dist)
        output = args.output or (Path(environ["GITHUB_OUTPUT"]) if environ.get("GITHUB_OUTPUT")
                                 else None)
        if output is not None:
            with open(output, "a", encoding="utf-8") as handle:
                handle.write(f"upload={'true' if upload else 'false'}\n")
    except (ValueError, OSError) as error:
        return _fail(Decision(FAIL, "upload_set", str(error)))
    print(f"gate: pass ({decision.row}): {decision.detail}")
    return 0


def _stage_upload(dist: Path, target: Path, upload: list[str], digests: dict) -> None:
    """Copy the upload set into ``target`` (new or empty) and re-verify each copy."""
    if target.exists() and (not target.is_dir() or target.is_symlink() or os.listdir(target)):
        raise ValueError(f"{target} exists and is not an empty directory")
    if dist.resolve() == target.resolve():
        raise ValueError("the upload directory must not be dist/")
    target.mkdir(parents=True, exist_ok=True)
    for name in upload:
        copy = target / name
        shutil.copyfile(dist / name, copy)
        if hashlib.sha256(copy.read_bytes()).hexdigest() != digests[name]:
            raise ValueError(f"the copy of {name} differs from dist/")


if __name__ == "__main__":
    sys.exit(main())
