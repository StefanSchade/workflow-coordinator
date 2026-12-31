#!/usr/bin/env python3
"""Release-state inspector, resume and wait (RPS-WI-04).

A read-only command that names the current state of a release (S00 to S16 of
docs/warm_storage/post-beta-planning/release-process-simplification/
target-process.adoc), the next action and who owns it, detects the controlled
halts (H-01 to H-20) that can be seen from facts, and waits by state instead of
asking. It never writes: no file, no Git object, no ref, no remote, no setting.

Subcommands (all take the release VERSION and the sources named below):

  inspect  Print the state, the next action and owner, every halt with its
           report fields, what is unreadable, and the actions that must never be
           repeated. Exit 0; exit 3 when at least one halt is named.
  next     The next action only, with the never-repeat list enforced: an action
           that the evidence forbids is never printed as next (it becomes the
           halt H-20). ``--check ACTION`` exits 0 if the action is allowed now and
           3 if it is forbidden.
  wait     ``--until STATE`` (id such as S06, or name such as staged): poll at a
           bounded interval (--interval, clamped to 10..900 s) up to --timeout
           seconds, print each change of state, stop at the target (exit 0), at
           a halt (exit 3) or at the timeout (exit 4).
  notice   The approval notice (sent once, at S11, never a question) or, with
           ``--kind gates``, the consolidated gate summary G1 to G9. It prints and
           never records that it was sent; the Operator records that in the ledger.

Where the facts come from (scripts/wfc_release_facts.py reads them; this module
only judges them). Observed facts: local Git of --repository, ``git ls-remote``
of the public repository, the GitHub REST API (runs, jobs, approvals, pending
deployments, commit statuses, the ``pypi`` environment, the Release), the
TestPyPI and PyPI JSON APIs, ``wfc status`` of the Q1 and record checkouts, and
the archive directories of the Q1 Evidence repository. Recorded facts (advisory;
an observed fact outranks them): the release ledger, the qualification record,
the Q1 resource manifest. A state whose evidence cannot be read is reported as
unreadable and is never guessed; the ``pypi`` environment is read with the
optional token and reported as "unreadable" when it cannot be.

Release ledger (JSON, in the release evidence repository; paths relative to the
Q1 root, never absolute)::

  {"order": {"version", "push_mode": "two-pushes"|"atomic", "settings_confirmed",
             "remote_tag_at_order", "status_account"},
   "preflight": {"commit", "gates": {"lint": 0, ...}, "probe": {"status", "failed"},
                 "environment": {"required_reviewer": true}},
   "notice": {"approval_sent": true},
   "status_post": {"outcome": "refused"|"failed", "reason"},
   "closure": {"verification": {"status": "passed"|"retrying"|"exhausted"|"failed"},
               "record_run": {"checkout", "run_id", "integrated_commit"},
               "archive": {"integrated_commit"}, "preserved": true,
               "cleanup": {"removed": [paths]}, "completion_report_sent": true,
               "credential": {"decision": "revoked"|"continue", "expiry": "YYYY-MM-DD"}}}

The ES-7 decision (closure.credential) is the maintainer's: revoke the statuses
token, or keep using it until its expiry (``continue`` needs the date). While it
is missing or unrecognised, S16 names it as an open item and the next action is
the maintainer's ``decide_credential``; it is never assumed. A token file that
``wfc_release_closure.py register-credential`` listed in the Q1 manifest and that
still exists keeps S16 from holding.

Qualification record (JSON; the facts read: ``version``, ``verdict``, ``runs`` with
``run_id`` and ``verdict`` per Run key, ``artifacts`` or ``wheel_sha256`` and
``sdist_sha256``) and its commit in the release evidence repository.

Environment: the optional GitHub read token is taken from the variable named by
--token-env (default WFC_RELEASE_GITHUB_READ_TOKEN); it is sent only to the
GitHub API and never printed.

Gates: the gate names a recorded preflight must carry (``REQUIRED_GATES``) are
the ``release_state`` context of scripts/gates.yaml, read through the projector
scripts/wfc_gates.py, which is the only reader of the manifest (this script
imports no YAML library). If the manifest cannot be read, is invalid or names no
gate, nothing is inspected: the script exits 1 naming the reason.

Exit status: 0 success, 1 the gate list cannot be derived, 2 usage error, 3 a
halt (or a forbidden action), 4 a timeout of ``wait``.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _load_facts():
    name = "wfc_release_facts"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / "wfc_release_facts.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


F = _load_facts()


class GateListError(RuntimeError):
    """``REQUIRED_GATES`` cannot be derived from the gate manifest (the reason is the message)."""


def _project_required_gates() -> tuple:
    """The ``release_state`` gate names of ``scripts/gates.yaml``, through ``wfc_gates.py``.

    The projector is the only reader of the manifest, so this script stays
    standard-library-only. Any failure to load it or to read the manifest, and
    any answer that is not a non-empty tuple of names, raises ``GateListError``:
    an empty or guessed list would accept any ledger.
    """
    path = HERE / "wfc_gates.py"
    try:
        spec = importlib.util.spec_from_file_location("wfc_gates", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        required = module.required_gates()
    except Exception as exc:  # fail closed: whatever went wrong, no list is invented
        raise GateListError(
            f"REQUIRED_GATES cannot be derived from scripts/gates.yaml through {path.name}: "
            f"{type(exc).__name__}: {exc}") from exc
    if (not isinstance(required, tuple) or not required
            or not all(isinstance(name, str) and name for name in required)):
        raise GateListError(
            f"REQUIRED_GATES cannot be derived from scripts/gates.yaml: {path.name} answered "
            f"{required!r}, not a non-empty tuple of gate names")
    return required


def _derive_required_gates() -> tuple:
    try:
        return _project_required_gates()
    except GateListError as exc:
        if __name__ == "__main__":  # on the command line the reason, not a traceback
            raise SystemExit(f"wfc_release_state: {exc}") from None
        raise


STATES = (
    ("S00", "ordered"), ("S01", "prepared"), ("S02", "preflighted"), ("S03", "main_pushed"),
    ("S04", "main_green"), ("S05", "tag_pushed"), ("S06", "staged"), ("S07", "q1_prepared"),
    ("S08", "q1_executed"), ("S09", "q1_verified"), ("S10", "qualification_posted"),
    ("S11", "awaiting_approval"), ("S12", "published"), ("S13", "released"),
    ("S14", "verified"), ("S15", "recorded"), ("S16", "closed"),
)
STATE_INDEX = {sid: i for i, (sid, _) in enumerate(STATES)}
STATE_NAMES = {name: i for i, (_, name) in enumerate(STATES)}

# What to do once the state holds (the "Next / actor" column of the state table).
NEXT_ACTIONS = {
    -1: ("record_order", "Maintainer", "give the release order (version, push mode, Q1 profile, "
         "qualification status, closure, settings)"),
    0: ("prepare", "Operator", "run `make release-prepare VERSION=<v>`"),
    1: ("preflight", "Operator", "run the local gates (`make release-preflight`) and the Q1 "
        "probe on the local build; record the result in the ledger"),
    2: ("push_main", "Maintainer", "push `main` (authentication act A1); the Operator prints "
        "the command and waits by state"),
    3: ("wait_main_checks", "CI", "wait for `check` and `python-compat` on `main`"),
    4: ("push_tag", "Maintainer", "create and push the annotated tag (authentication act "
        "A2); the Operator prints the command and waits by state"),
    5: ("wait_tag_run", "CI", "wait for the tag run up to `publish-testpypi`"),
    6: ("prepare_q1", "Operator", "fetch the TestPyPI files and prepare both Q1 consumers "
        "(`wfc_release_q1.py prepare`)"),
    7: ("run_q1", "Operator", "launch Q1-A, then Q1-B, under the release order"),
    8: ("verify_q1", "Operator", "verify both Runs read-only and write the qualification record"),
    9: ("post_status", "Operator", "post the qualification status `success` with both digests"),
    10: ("wait_gate", "CI", "wait for `qualification-gate`"),
    11: ("approve_pypi", "Maintainer", "approve the `pypi` deployment (G8); the Operator sends "
         "the one approval notice and waits, asking nothing in chat"),
    12: ("wait_release", "CI", "wait for the `release` job"),
    13: ("verify_publication", "Operator", "run the post-publication verification"),
    14: ("record_release", "Operator", "run the release-record Run and integrate it into "
         "local `main`"),
    15: ("close_release", "Operator", "archive, preserve evidence, clean up by manifest, then "
         "send the completion report"),
    16: ("none", "none", "nothing: the release is complete"),
}
# At S16, while the ledger records no ES-7 decision: the maintainer's open item of the
# completion report (ch04, `credential-lifecycle`), never assumed either way.
CREDENTIAL_DECISION_ACTION = (
    "decide_credential", "Maintainer", "revoke the ES-7 statuses token, or decide to keep "
    "using it until its expiry; the Operator records the decision in the ledger as "
    "closure.credential (`revoked`, or `continue` with the expiry)")

# Rows of the recovery table of ch04 (anchor `recovery`), for the halt reports.
RECOVERY_ROWS = {
    "before_upload_repository": "Failed before any upload, caused by this repository",
    "before_upload_other": "Failed before any upload, not caused by this repository",
    "testpypi_spent": "TestPyPI upload succeeded, a later step failed",
    "pypi_spent": "PyPI upload succeeded, a later job failed",
    "wrong_content": "Wrong content on PyPI",
}

# H-id: (commission class, decision or act needed, from whom, recovery row key or None)
HALTS = {
    "H-01": ("error", "correct the preparation or integrate the moved origin/main, then prepare "
             "again", "Operator for its own preparation, otherwise the maintainer", None),
    "H-02": ("error", "a development Commission for the red gate, then a new preparation",
             "maintainer", None),
    "H-03": ("missing evidence", "re-authenticate or approve a changed Q1 profile (MR-7); "
             "never a silent substitute", "maintainer", None),
    "H-04": ("error", "repository-caused: fix and prepare again before the tag, or delete and "
             "re-tag after the tag and before any upload; otherwise re-run the failed jobs",
             "maintainer", "before_upload_repository"),
    "H-05": ("missing evidence", "confirm or fix the `pypi` required-reviewer rule, or put the "
             "confirmation sentence in the release order", "maintainer", None),
    "H-06": ("identity mismatch", "decide about the remote tag; never re-tag automatically",
             "maintainer", None),
    "H-07": ("identity mismatch", "the version is spent; decide the next version",
             "maintainer", "testpypi_spent"),
    "H-08": ("identity mismatch", "the version is spent; never qualify anyway",
             "maintainer", "testpypi_spent"),
    "H-09": ("missing evidence", "abandon the version (the Operator then posts `failure`) or "
             "authorize one fresh Q1 attempt at fresh paths", "maintainer", "testpypi_spent"),
    "H-10": ("blocking finding", "as H-09; a negative review is never worked around",
             "maintainer", "testpypi_spent"),
    "H-11": ("missing evidence", "as H-09", "maintainer", "testpypi_spent"),
    "H-12": ("missing evidence", "renew the status credential (MR-3); the Operator then posts "
             "again", "maintainer", None),
    "H-13": ("identity mismatch / stale record", "re-run the gate after the cause is removed; a "
             "`failure` status is final for the version", "maintainer", "testpypi_spent"),
    "H-14": ("identity mismatch / stale record", "decide; nothing was uploaded",
             "maintainer", "testpypi_spent"),
    "H-15": ("error", "re-run the failed jobs; a partial PyPI upload is reported as such",
             "maintainer", "pypi_spent"),
    "H-16": ("identity mismatch", "yank and release the next version", "maintainer",
             "wrong_content"),
    "H-17": ("missing evidence", "decide; the publication stands", "maintainer", None),
    "H-18": ("error / blocking finding", "a successor Run with the same scope for a technical "
             "stop, otherwise a maintainer decision", "Level 1, otherwise the maintainer", None),
    "H-19": ("unexpected state", "leave the resource and report it", "maintainer", None),
    "H-20": ("unexpected state", "decide how the contradicting evidence is to be read",
             "maintainer", None),
}

# What must never be repeated once its evidence exists (target-process, "resume").
NEVER_REPEAT = {
    "create_tag": "a remote tag is final; a mismatch is H-06",
    "push_tag": "a remote tag is final; a mismatch is H-06",
    "rerun_publish_testpypi": "TestPyPI refuses a second upload and `skip-existing` is forbidden",
    "rerun_publish_pypi": "a successful or partial `publish-pypi` is never re-run (a partial "
                          "upload is H-15)",
    "launch_q1_run": "a completed or stopped Q1 Run is evidence; one lifecycle per checkout; a "
                     "new attempt only by the H-09 decision at fresh paths",
    "post_success_status": "a `failure` qualification status is final and is never overwritten "
                           "by `success`",
    "send_approval_notice": "the approval notice is sent once per gate pass",
    "infer_approval": "the approval is the maintainer's act and is never inferred",
}

# The next action id -> the never-repeat action it would amount to.
_ACTION_GUARD = {"push_tag": "push_tag", "run_q1": "launch_q1_run",
                 "post_status": "post_success_status", "approve_pypi": "infer_approval"}

# What replaces a next action that the never-repeat list forbids.
_GUARD_ALTERNATIVE = {
    "run_q1": ("resume_q1", "Operator",
               "a Q1 Run already exists: follow WFC's own rule (`wfc status`, `wfc resume "
               "--preview`, `wfc resume` only where the printed classification permits it); "
               "never launch a second lifecycle"),
}

# The gates a recorded preflight must carry: the `release_state` context of
# scripts/gates.yaml, read at import. Not a copy: if the manifest cannot be read
# the module does not load (GateListError), it never falls back to another list.
REQUIRED_GATES = _derive_required_gates()
STOP_CLASSIFICATIONS = frozenset({
    "awaiting_human", "awaiting_human_budget", "reconcile_required", "stopped", "interrupted",
    "engine_exited_before_state", "uncertain_launch", "inconsistent", "launch_failed_no_engine",
    "refused_unauthorized", "refused_drift", "refused_prelaunch", "refused_probe",
    "refused_identity_changed", "refused_launch_exhausted", "refused_active_lifecycle",
    "refused_journal_root", "refused_no_lifecycle", "refused_not_recoverable",
})
# The Q1 manifest statuses S07 holds for: `prepared` by the preparation, `q1_launched` once
# `wfc_release_q1.py launch` has written it (the same two values that tool reads back).
MANIFEST_STATUSES = frozenset({"prepared", "q1_launched"})
# The stop classification of a Run that waits on a human after a blocking Finding. The
# review outcome in the Q1 archive tells that stop from any other (H-10 against H-09).
BLOCKING_STOP_CLASSIFICATIONS = frozenset({"awaiting_human"})
RUNNING_CLASSIFICATIONS = frozenset({"engine_active", "lifecycle_active"})
STATUS_DESCRIPTION = re.compile(r"w=([0-9a-f]{64}) s=([0-9a-f]{64})")
VARIANT_KEYS = ("A", "B")
MIN_INTERVAL, MAX_INTERVAL = 10, 900
DEFAULT_INTERVAL, DEFAULT_TIMEOUT, MAX_TIMEOUT = 60, 21600, 86400
EXIT_HALT, EXIT_TIMEOUT = 3, 4


# ------------------------------------------------------------------- results

@dataclass
class Item:
    """One failing piece of evidence: what was read, what was expected, what was seen."""

    evidence: str
    expected: str
    observed: str

    def as_dict(self) -> dict:
        return {"evidence": self.evidence, "expected": self.expected, "observed": self.observed}


@dataclass
class Finding:
    halt: str
    items: list


@dataclass
class Check:
    """The verdict on one state: True, False, or None (the evidence is unreadable)."""

    holds: bool | None
    evidence: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    kind: str = "observed"
    findings: list = field(default_factory=list)
    progress: str = ""


@dataclass(frozen=True)
class Config:
    version: str
    repository: Path = ROOT
    github_repo: str = F.DEFAULT_REPOSITORY
    ledger: Path | None = None
    record: Path | None = None
    q1_manifest: Path | None = None
    q1_evidence: Path | None = None
    evidence_repo: Path | None = None
    wfc: str | None = None
    status_account: str | None = None
    testpypi_url: str = F.TESTPYPI_INDEX
    pypi_url: str = F.PYPI_INDEX

    @property
    def tag(self) -> str:
        return f"v{self.version}"


# ----------------------------------------------------------------- inspection

class JobState:
    __slots__ = ("status", "conclusion")

    def __init__(self, status, conclusion):
        self.status, self.conclusion = status, conclusion

    @property
    def success(self) -> bool:
        return self.status == "completed" and self.conclusion == "success"

    @property
    def failed(self) -> bool:
        return self.status == "completed" and self.conclusion not in (None, "success", "skipped")

    def __repr__(self):
        return f"{self.status}/{self.conclusion}"


def job_group(jobs: list, name: str) -> JobState | None:
    """The state of the job ``name`` (a matrix job counts as all of its members)."""
    members = [j for j in jobs if j["name"] == name or str(j["name"]).startswith(f"{name} (")]
    if not members:
        return None
    pending = [j["status"] for j in members if j["status"] != "completed"]
    if pending:
        return JobState("waiting" if "waiting" in pending else pending[0], None)
    failed = [j["conclusion"] for j in members if j["conclusion"] != "success"]
    return JobState("completed", failed[0] if failed else "success")


def _within(root: Path, relative: Any) -> Path | None:
    """A ledger or manifest path below ``root``; anything else (absolute, ``..``) is refused."""
    if not isinstance(relative, str) or not relative:
        return None
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts:
        return None
    return root / Path(*pure.parts)


def _short(value: Any) -> str:
    return str(value)[:12] if isinstance(value, str) and len(value) >= 40 else str(value)


class Inspection:
    """The facts of one inspection, each read lazily and at most once."""

    def __init__(self, config: Config, reader, run: Callable = F.default_run):
        self.cfg = config
        self.reader = reader
        self._run = run
        self.git = F.LocalGit(config.repository, run)
        self._memo: dict = {}

    def memo(self, key, make):
        if key not in self._memo:
            self._memo[key] = make()
        return self._memo[key]

    # -- local evidence ------------------------------------------------------

    @property
    def ledger(self):
        return self.memo("ledger", lambda: F.read_json_file(self.cfg.ledger, "release ledger"))

    def ledger_data(self) -> dict:
        return self.ledger.value["data"] if self.ledger.ok else {}

    @property
    def order(self) -> dict:
        order = self.ledger_data().get("order")
        return order if isinstance(order, dict) else {}

    @property
    def atomic(self) -> bool:
        return self.order.get("push_mode") == "atomic"

    def credential_decision(self) -> tuple[bool, str]:
        """``(recorded, text)``: the maintainer's ES-7 decision as the ledger records it
        (closure.credential); a missing or unrecognised entry is reported, never guessed."""
        entry = (self.ledger_data().get("closure") or {}).get("credential")
        if entry is None:
            return False, ("open item (maintainer): the ES-7 decision -- revoke the statuses "
                           "token, or keep using it until its expiry -- is not recorded in the "
                           "ledger (closure.credential)")
        decision = entry.get("decision") if isinstance(entry, dict) else None
        expiry = entry.get("expiry") if isinstance(entry, dict) else None
        dated = isinstance(expiry, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", expiry)
        if decision == "revoked":
            return True, "the ES-7 statuses token is recorded as revoked"
        if decision == "continue" and dated:
            return True, f"the ES-7 statuses token is recorded as kept in use until {expiry}"
        return False, ("open item (maintainer): the ledger's closure.credential is not a "
                       "decision this inspector reads (`revoked`, or `continue` with an expiry "
                       "YYYY-MM-DD); it is not guessed")

    @property
    def record(self):
        return self.memo("record", lambda: F.read_json_file(self.cfg.record, "qualification record"))

    @property
    def manifest(self):
        return self.memo("manifest", lambda: F.read_json_file(self.cfg.q1_manifest, "Q1 manifest"))

    @property
    def q1_root(self) -> Path | None:
        return self.cfg.q1_manifest.parent if self.cfg.q1_manifest else None

    def wfc_executable(self) -> str | None:
        if self.cfg.wfc:
            return self.cfg.wfc
        root = self.q1_root
        if root is not None and (root / "venv" / "bin" / "wfc").is_file():
            return str(root / "venv" / "bin" / "wfc")
        return None

    # -- local git -----------------------------------------------------------

    @property
    def local(self):
        return self.memo("local", lambda: F.read_local_main(self.git))

    def release_commits(self) -> list:
        subject = f"chore(release): prepare {self.cfg.version}"
        return self.memo("release_commits", lambda: [
            e for e in self.git.first_parent_log("refs/heads/main") if e["subject"] == subject])

    def release_sha(self) -> str | None:
        commits = self.release_commits()
        return commits[0]["sha"] if len(commits) == 1 else None

    # -- remote --------------------------------------------------------------

    @property
    def remote(self):
        return self.memo("remote", lambda: self.reader.remote_refs(self.cfg.github_repo))

    def remote_tag(self) -> dict | None:
        """``{"object", "peeled"}`` of the remote tag, None if absent (remote must be ok)."""
        refs = self.remote.value
        name = f"refs/tags/{self.cfg.tag}"
        if name not in refs["tags"]:
            return None
        return {"object": refs["tags"][name], "peeled": refs["peeled"].get(name)}

    def main_pushed(self) -> bool | None:
        release = self.release_sha()
        if release is None:
            return False
        if not self.remote.ok:
            return None
        main = self.remote.value["heads_main"]
        if main == release:
            return True
        if main is None:
            return False
        return self.git.is_ancestor(release, main) is True

    @property
    def runs(self):
        release = self.release_sha()
        return self.memo("runs", lambda: (
            self.reader.workflow_runs(release) if release
            else F.absent("GitHub runs", "no release commit")))

    def _release_runs(self) -> list:
        runs = self.runs.value if self.runs.ok else []
        return [r for r in runs if r["event"] == "push"
                and (str(r.get("path") or "").endswith("release.yml") or r.get("name") == "release")]

    def main_run(self) -> dict | None:
        runs = [r for r in self._release_runs() if r["head_branch"] == "main"]
        return runs[-1] if runs else None

    def tag_runs(self) -> list:
        return [r for r in self._release_runs() if r["head_branch"] == self.cfg.tag]

    def jobs(self, run: dict | None):
        if run is None:
            return F.absent("GitHub jobs", "no such run")
        return self.memo(("jobs", run["id"]), lambda: self.reader.run_jobs(run["id"]))

    def job(self, run: dict | None, name: str) -> JobState | None:
        fact = self.jobs(run)
        return job_group(fact.value, name) if fact.ok else None

    def approvals(self, run: dict):
        return self.memo(("approvals", run["id"]), lambda: self.reader.run_approvals(run["id"]))

    def pending(self, run: dict):
        return self.memo(("pending", run["id"]), lambda: self.reader.pending_deployments(run["id"]))

    @property
    def statuses(self):
        release = self.release_sha()
        return self.memo("statuses", lambda: (
            self.reader.commit_statuses(release) if release
            else F.absent("GitHub statuses", "no release commit")))

    @property
    def testpypi(self):
        return self.memo("testpypi", lambda: self.reader.index_files(
            self.cfg.testpypi_url, self.cfg.version, "TestPyPI"))

    @property
    def pypi(self):
        return self.memo("pypi", lambda: self.reader.index_files(
            self.cfg.pypi_url, self.cfg.version, "PyPI"))

    @property
    def environment(self):
        return self.memo("environment", lambda: self.reader.environment_protection("pypi"))

    @property
    def release(self):
        return self.memo("release", lambda: self.reader.github_release(self.cfg.tag))

    def checksums(self, release: dict):
        asset = next((a for a in release["assets"] if a["name"] == "SHA256SUMS.txt"), None)
        if asset is None or not asset["url"]:
            return F.absent("SHA256SUMS.txt", "the Release has no such asset")
        return self.memo("sums", lambda: self.reader.checksums_asset(asset["url"]))

    # -- derived -------------------------------------------------------------

    def index_pair(self, fact) -> tuple[dict | None, list]:
        """``({"wheel": {...}, "sdist": {...}}, problems)`` of an index listing."""
        if not fact.ok:
            return None, []
        problems = []
        files = fact.value["files"]
        wheels = [f for f in files if f["packagetype"] == "bdist_wheel"]
        sdists = [f for f in files if f["packagetype"] == "sdist"]
        others = [f for f in files if f["packagetype"] not in ("bdist_wheel", "sdist")]
        if fact.value.get("version") not in (None, self.cfg.version):
            problems.append(f"the index answers version {fact.value.get('version')}")
        if others or len(wheels) != 1 or len(sdists) != 1:
            problems.append("lists " + ", ".join(str(f["filename"]) for f in files))
        for f in files:
            if not isinstance(f["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", f["sha256"]):
                problems.append(f"{f['filename']} has no SHA-256")
        if problems:
            return None, problems
        return {"wheel": wheels[0], "sdist": sdists[0]}, []

    def staged_digests(self) -> dict | None:
        pair, problems = self.index_pair(self.testpypi)
        if pair is None or problems:
            return None
        return {"wheel": pair["wheel"]["sha256"], "sdist": pair["sdist"]["sha256"]}

    def record_digests(self) -> dict | None:
        if not self.record.ok:
            return None
        data = self.record.value["data"]
        artifacts = data.get("artifacts") if isinstance(data.get("artifacts"), dict) else {}

        def digest(kind: str):
            entry = artifacts.get(kind)
            found = entry.get("sha256") if isinstance(entry, dict) else entry
            return found or data.get(f"{kind}_sha256")
        wheel, sdist = digest("wheel"), digest("sdist")
        return {"wheel": wheel, "sdist": sdist} if wheel and sdist else None

    def q1_run(self, key: str) -> dict:
        """The state of Q1 Run ``key``: observed (``wfc status``, archive) else recorded."""
        def make():
            result: dict = {"key": key, "observed": None, "archive": None, "recorded": None}
            manifest = self.manifest.value["data"] if self.manifest.ok else {}
            variant = (manifest.get("variants") or {}).get(key) or {}
            checkout = _within(self.q1_root, variant.get("checkout")) if self.q1_root else None
            wfc = self.wfc_executable()
            if checkout is not None and checkout.is_dir() and wfc:
                result["observed"] = F.read_wfc_status(self._run, wfc, checkout)
            if self.record.ok:
                runs = self.record.value["data"].get("runs")
                entry = runs.get(key) if isinstance(runs, dict) else None
                if isinstance(entry, dict):
                    result["recorded"] = {"run_id": entry.get("run_id"),
                                          "verdict": entry.get("verdict")}
            run_id = None
            if result["observed"] is not None and result["observed"].ok:
                run_id = result["observed"].value.get("run_id")
            run_id = run_id or (result["recorded"] or {}).get("run_id")
            evidence = self.cfg.q1_evidence or (
                Path(manifest["evidence_repository"]) if manifest.get("evidence_repository")
                else None)
            result["run_id"] = run_id
            if run_id and evidence is not None and Path(evidence).is_dir():
                result["archive"] = F.read_archive(Path(evidence), run_id, self._run)
            return result
        return self.memo(("q1", key), make)


# --------------------------------------------------------------------- states

class Evaluator:
    """One check per state; each reports its evidence and the halts it can see."""

    def __init__(self, inspection: Inspection):
        self.x = inspection
        self.cfg = inspection.cfg
        self.checks: list[Check] = []

    def run_all(self) -> list:
        for index in range(len(STATES)):
            check = getattr(self, f"s{index:02d}")()
            self.checks.append(check)
        return self.checks

    def _holds(self, index: int) -> bool | None:
        return self.checks[index].holds

    # S00 -------------------------------------------------------------------
    def s00(self) -> Check:
        ledger = self.x.ledger
        if ledger.unreadable:
            return Check(None, missing=[f"release ledger: {ledger.detail}"], kind="recorded")
        order = self.x.order
        if order.get("version") == self.cfg.version:
            return Check(True, [f"the release order for {self.cfg.version} is in the ledger"],
                         kind="recorded")
        return Check(False, missing=["no release order for this version in the ledger"],
                     kind="recorded")

    # S01 -------------------------------------------------------------------
    def s01(self) -> Check:
        x = self.x
        commits = x.release_commits()
        subject = f"chore(release): prepare {self.cfg.version}"
        if not x.local.ok:
            return Check(None, missing=[f"local Git: {x.local.detail}"])
        if not commits:
            return Check(False, missing=[f"local main carries no `{subject}` commit"])
        if len(commits) > 1:
            return Check(False, missing=[f"{len(commits)} commits `{subject}` on main"],
                         findings=[Finding("H-20", [Item(
                             "git log --first-parent main", "exactly one prepare commit",
                             ", ".join(_short(c["sha"]) for c in commits))])])
        sha = commits[0]["sha"]
        problems: list[Item] = []
        version = F.read_pyproject_version(x.git, sha)
        if version != self.cfg.version:
            problems.append(Item(f"pyproject.toml at {_short(sha)}", f"version {self.cfg.version}",
                                 f"version {version}"))
        marker = F.read_notes_marker(x.git, sha, self.cfg.version)
        if marker is None or marker.lower().startswith("planned"):
            problems.append(Item(f"{F.RELEASE_NOTES} at {_short(sha)}",
                                 "section heading ending in `(released)`",
                                 "no section" if marker is None else f"`{marker}`"))
        pushed = x.main_pushed()
        if pushed is False:
            local = x.local.value
            if local["head_branch"] != "main":
                problems.append(Item("git symbolic-ref HEAD", "main", str(local["head_branch"])))
            if local["tree_clean"] is False:
                problems.append(Item("git status --porcelain", "clean tree", "unclean tree"))
            tracking = local["origin_main"]
            ahead = x.git.commits_between(tracking, "refs/heads/main") if tracking else None
            if tracking is None:
                problems.append(Item("refs/remotes/origin/main", "known locally", "unknown"))
            elif ahead != [sha] or commits[0]["parents"] != [tracking]:
                problems.append(Item("local main against origin/main",
                                     "origin/main plus exactly the prepare commit",
                                     f"{len(ahead or [])} commit(s) ahead"))
            if x.remote.ok:
                remote_main = x.remote.value["heads_main"]
                if remote_main and tracking and remote_main != tracking:
                    problems.append(Item(
                        f"git ls-remote {x.cfg.github_repo} refs/heads/main",
                        f"origin/main at {_short(tracking)}", f"origin/main moved to {_short(remote_main)}"))
        if problems:
            return Check(False, missing=[f"{p.evidence}: expected {p.expected}, saw {p.observed}"
                                         for p in problems], findings=[Finding("H-01", problems)])
        return Check(True, [f"release commit {_short(sha)} `{subject}`, version {version}, notes "
                            f"`{marker}`"])

    # S02 -------------------------------------------------------------------
    def s02(self) -> Check:
        x = self.x
        release = x.release_sha()
        preflight = x.ledger_data().get("preflight")
        if release is None or not isinstance(preflight, dict):
            return Check(False, missing=["no preflight recorded in the ledger for the release "
                                         "commit"], kind="recorded")
        findings, missing, evidence = [], [], []
        if preflight.get("commit") != release:
            missing.append("the recorded preflight is for another commit")
        gates = preflight.get("gates") if isinstance(preflight.get("gates"), dict) else {}
        red = [Item(f"make {name}", "exit 0", f"exit {gates.get(name)}") for name in REQUIRED_GATES
               if name in gates and gates[name] != 0]
        absent_gates = [name for name in REQUIRED_GATES if name not in gates]
        if red:
            findings.append(Finding("H-02", red))
        if absent_gates:
            missing.append("gates not recorded: " + ", ".join(absent_gates))
        probe = preflight.get("probe") if isinstance(preflight.get("probe"), dict) else {}
        if probe.get("status") == "failed":
            findings.append(Finding("H-03", [Item(
                "wfc_release_q1.py probe", "every check passes",
                "failed: " + ", ".join(str(n) for n in probe.get("failed") or ["unspecified"]))]))
        elif probe.get("status") != "passed":
            missing.append("the Q1 probe is not recorded as passed")
        environment = self._environment(preflight)
        if environment.holds is not True:
            findings += environment.findings
            missing += environment.missing
        else:
            evidence += environment.evidence
        if missing or findings:
            only_unreadable = (environment.holds is None and len(missing) == len(environment.missing)
                               and all(f.halt == "H-05" for f in findings))
            return Check(None if only_unreadable else False, evidence, missing,
                         kind="recorded", findings=findings)
        return Check(True, [f"gates {', '.join(REQUIRED_GATES)} exit 0 at {_short(release)}",
                            "Q1 probe passed", *evidence], kind="recorded")

    def _environment(self, preflight: dict) -> Check:
        """The `pypi` required-reviewer evidence: order sentence, recorded read, or a live read."""
        x = self.x
        recorded = preflight.get("environment")
        recorded_ok = isinstance(recorded, dict) and recorded.get("required_reviewer") is True
        sentence = x.order.get("settings_confirmed") is True
        tag_exists = x.remote.ok and x.remote_tag() is not None
        live = x.environment if not sentence and not tag_exists else None
        if live is not None and live.ok and not live.value["required_reviewers"]:
            return Check(False, findings=[Finding("H-05", [Item(
                live.source, "a required-reviewer rule", "no required reviewer")])],
                missing=["the `pypi` environment shows no required reviewer"])
        if sentence:
            return Check(True, ["the order confirms the external settings are unchanged"])
        if live is not None and live.ok:
            return Check(True, [f"the `pypi` environment requires a reviewer "
                                f"({', '.join(live.value['reviewers']) or 'rule present'})"])
        if recorded_ok:
            return Check(True, ["the preflight recorded the `pypi` required-reviewer rule"])
        detail = live.detail if live is not None else "not read after the tag exists"
        return Check(None, findings=[Finding("H-05", [Item(
            "GitHub environment pypi", "a readable required-reviewer rule",
            f"unreadable: {detail}")])],
            missing=[f"the `pypi` environment is unreadable ({detail}) and the order carries no "
                     "settings sentence"])

    # S03 -------------------------------------------------------------------
    def s03(self) -> Check:
        x = self.x
        pushed = x.main_pushed()
        if pushed is None:
            return Check(None, missing=[f"remote refs: {x.remote.detail}"])
        if not pushed:
            return Check(False, missing=["refs/heads/main of the remote is not at the release "
                                         "commit"])
        return Check(True, [f"git ls-remote: refs/heads/main contains the release commit "
                            f"{_short(x.release_sha())}"])

    # S04 -------------------------------------------------------------------
    def s04(self) -> Check:
        x = self.x
        if x.release_sha() is None:
            return Check(False, missing=["no release commit"])
        if not x.runs.ok:
            return Check(None, missing=[f"{x.runs.source}: {x.runs.detail}"])
        run = (x.tag_runs()[-1] if x.tag_runs() else None) if x.atomic else x.main_run()
        label = "the tag run (push mode atomic)" if x.atomic else "the `push` run on main"
        if run is None:
            return Check(False, missing=[f"no {label} for the release commit"])
        return self._jobs_check(run, ("check", "python-compat"), label, "H-04")

    def _jobs_check(self, run: dict, names: tuple, label: str, halt: str) -> Check:
        x = self.x
        jobs = x.jobs(run)
        if not jobs.ok:
            return Check(None, missing=[f"{jobs.source}: {jobs.detail}"])
        states = {name: job_group(jobs.value, name) for name in names}
        failed = [Item(f"{label} {run['html_url'] or run['id']}, job {n}", "success",
                       f"{s.conclusion}") for n, s in states.items() if s is not None and s.failed]
        if failed:
            return Check(False, missing=[f"{label}: a job failed"],
                         findings=[Finding(halt, failed)])
        waiting = [n for n, s in states.items() if s is None or not s.success]
        if waiting:
            running = [f"{n}: {states[n] or 'not started'}" for n in waiting]
            return Check(False, missing=[f"{label}: " + ", ".join(running)],
                         progress=", ".join(running))
        return Check(True, [f"{label} run {run['id']}: " + ", ".join(f"{n} success" for n in names)])

    # S05 -------------------------------------------------------------------
    def s05(self) -> Check:
        x = self.x
        if not x.remote.ok:
            return Check(None, missing=[f"remote refs: {x.remote.detail}"])
        tag = x.remote_tag()
        order_tag = x.order.get("remote_tag_at_order")
        release = x.release_sha()
        if tag is None:
            return Check(False, missing=[f"refs/tags/{self.cfg.tag} does not exist remotely"])
        items = []
        if tag["peeled"] is None:
            items.append(Item(f"git ls-remote refs/tags/{self.cfg.tag}", "an annotated tag",
                              "a lightweight tag (no peeled commit)"))
        elif tag["peeled"] != release:
            items.append(Item(f"git ls-remote refs/tags/{self.cfg.tag}^{{}}",
                              f"the release commit {_short(release)}", _short(tag["peeled"])))
        if order_tag:
            items.append(Item("the ledger's order", "no remote tag at the time of the order",
                              f"the tag existed at {_short(order_tag)}"))
        if items:
            return Check(False, missing=[f"{i.evidence}: expected {i.expected}, saw {i.observed}"
                                         for i in items], findings=[Finding("H-06", items)])
        return Check(True, [f"refs/tags/{self.cfg.tag} is annotated and peels to "
                            f"{_short(release)}"])

    # S06 -------------------------------------------------------------------
    def s06(self) -> Check:
        x = self.x
        findings, missing = [], []
        runs = x.tag_runs()
        if len(runs) > 1:
            findings.append(Finding("H-20", [Item(
                "GitHub runs of the release commit", "one tag run",
                f"{len(runs)} tag runs: " + ", ".join(str(r["id"]) for r in runs))]))
        listing = x.testpypi
        pair, problems = x.index_pair(listing)
        if problems:
            findings.append(Finding("H-07", [Item(listing.source, "exactly one wheel and one "
                                                   "sdist", "; ".join(problems))]))
        if x.runs.unreadable:
            return Check(None, missing=[f"{x.runs.source}: {x.runs.detail}"], findings=findings)
        if not runs:
            return Check(False, missing=["no tag run for the release commit"], findings=findings)
        job_check = self._jobs_check(runs[-1], ("check", "python-compat", "publish-testpypi"),
                                     "the tag run", "H-04")
        findings += job_check.findings
        if job_check.holds is not True:
            return Check(job_check.holds, missing=job_check.missing + missing, findings=findings,
                         progress=job_check.progress)
        if listing.unreadable:
            return Check(None, missing=[f"{listing.source}: {listing.detail}"], findings=findings)
        if listing.absent:
            return Check(False, missing=["TestPyPI does not list the version yet"],
                         findings=findings, progress="waiting for the index")
        if pair is None or findings:
            return Check(False, missing=["TestPyPI file set is not the expected one"],
                         findings=findings)
        return Check(True, job_check.evidence + [
            "TestPyPI lists " + ", ".join(f"{k} {pair[k]['filename']} sha256 {pair[k]['sha256'][:12]}"
                                          for k in ("wheel", "sdist"))])

    # S07 -------------------------------------------------------------------
    def s07(self) -> Check:
        x = self.x
        if x.manifest.unreadable:
            return Check(None, missing=[f"Q1 manifest: {x.manifest.detail}"], kind="recorded")
        if x.manifest.absent:
            if self._holds_later_record():
                return Check(True, ["the Q1 manifest is gone; the committed qualification record "
                                    "carries both Runs on the staged digests (implied)"],
                             kind="recorded")
            return Check(False, missing=["no Q1 manifest: the Q1 preparation has not run"],
                         kind="recorded")
        data = x.manifest.value["data"]
        findings, missing = [], []
        if data.get("version") != self.cfg.version or data.get("status") not in MANIFEST_STATUSES:
            return Check(False, missing=[f"the manifest is for {data.get('version')} with status "
                                         f"{data.get('status')!r}, not prepared or launched"],
                         kind="recorded")
        staged = x.staged_digests()
        files = data.get("files") if isinstance(data.get("files"), dict) else {}
        if staged:
            wrong = [Item(f"{k} of the manifest", f"TestPyPI sha256 {staged[k][:12]}",
                          str((files.get(k) or {}).get("sha256"))[:12]) for k in ("wheel", "sdist")
                     if (files.get(k) or {}).get("sha256") != staged[k]]
            for kind in ("wheel", "sdist"):
                path = _within(x.q1_root, (files.get(kind) or {}).get("path")) if x.q1_root else None
                if path is not None and path.is_file():
                    actual = hashlib.sha256(path.read_bytes()).hexdigest()
                    if actual != staged[kind]:
                        wrong.append(Item(f"downloaded {kind}", f"TestPyPI sha256 {staged[kind][:12]}",
                                          actual[:12]))
            if wrong:
                findings.append(Finding("H-07", wrong))
        identity = data.get("identity") if isinstance(data.get("identity"), dict) else {}
        release = x.release_sha()
        wrong_identity = []
        if identity.get("version") != self.cfg.version:
            wrong_identity.append(Item("wfc --version --json: version", self.cfg.version,
                                       str(identity.get("version"))))
        if identity.get("source_commit") is not None:
            wrong_identity.append(Item("wfc --version --json: source_commit", "null",
                                       str(identity.get("source_commit"))))
        if identity.get("implementation_tree_sha256") != identity.get("tagged_tree_sha256"):
            wrong_identity.append(Item(
                "implementation_tree_sha256", f"the tagged tree {str(identity.get('tagged_tree_sha256'))[:12]}",
                str(identity.get("implementation_tree_sha256"))[:12]))
        if data.get("tagged_commit") != release:
            wrong_identity.append(Item("tagged commit of the manifest", _short(release),
                                       _short(data.get("tagged_commit"))))
        if wrong_identity:
            findings.append(Finding("H-08", wrong_identity))
        variants = data.get("variants") if isinstance(data.get("variants"), dict) else {}
        for key in VARIANT_KEYS:
            if key not in variants:
                missing.append(f"consumer {key} is not prepared")
        if findings or missing:
            return Check(False, missing=missing + ["the preparation evidence contradicts the "
                                                   "staged files or the tagged source"
                                                   if findings else ""], findings=findings,
                         kind="recorded")
        return Check(True, ["both files verified against the TestPyPI digests; the installed "
                            "identity equals the tagged source; consumers A and B are prepared"],
                     kind="recorded")

    def _holds_later_record(self) -> bool:
        """The committed, passing record that implies the earlier local steps happened."""
        record = self._record_state()
        return record.holds is True

    # S08 -------------------------------------------------------------------
    def s08(self) -> Check:
        x = self.x
        findings, missing, evidence = [], [], []
        unreadable_ = False
        for key in VARIANT_KEYS:
            run = x.q1_run(key)
            observed = run["observed"]
            if observed is not None and observed.ok:
                status = observed.value
                classification = status["classification"]
                if classification in STOP_CLASSIFICATIONS:
                    stopped_archive = run["archive"]
                    if (classification in BLOCKING_STOP_CLASSIFICATIONS
                            and stopped_archive is not None and stopped_archive.ok
                            and stopped_archive.value["findings_open"]):
                        # a Run that waits on a human with a Finding open in its archive was
                        # stopped by that Finding: H-10, not the stop of a missing Run (H-09)
                        value = stopped_archive.value
                        findings.append(Finding("H-10", [Item(
                            f"archive of Q1-{key} ({value['directory']})",
                            "an accepting independent review and no open Finding",
                            f"CLASSIFICATION: {classification}, review accepted: "
                            f"{value['review_accepted']}, open Findings: "
                            f"{value['findings_open']}")]))
                    else:
                        findings.append(Finding("H-09", [Item(
                            f"wfc status of Q1-{key}", "CLASSIFICATION: completed",
                            f"CLASSIFICATION: {classification}")]))
                    missing.append(f"Q1-{key} stopped: {classification}")
                    continue
                if classification in RUNNING_CLASSIFICATIONS or classification in (
                        "not_launched", "no_lifecycle"):
                    missing.append(f"Q1-{key}: {classification}")
                    continue
                if classification != "completed" or status["run_status"] != "completed":
                    missing.append(f"Q1-{key}: {classification} / {status['run_status']}")
                    continue
                evidence.append(f"Q1-{key} {status['run_id']}: completed")
            elif observed is not None:
                unreadable_ = True
                missing.append(f"Q1-{key}: {observed.source}: {observed.detail}")
                continue
            else:
                recorded = run["recorded"]
                if not recorded or not (self._holds_later_record()):
                    missing.append(f"Q1-{key}: no checkout to read and no committed record")
                    continue
                evidence.append(f"Q1-{key} {recorded['run_id']}: recorded in the committed record "
                                f"({recorded['verdict']})")
            archive = run["archive"]
            if archive is None:
                if observed is not None:
                    missing.append(f"Q1-{key}: no Q1 Evidence repository to read the archive from")
                continue
            if archive.unreadable:
                missing.append(f"Q1-{key}: {archive.detail}")
                unreadable_ = True
            elif archive.absent:
                missing.append(f"Q1-{key}: archive: {archive.detail}")
            else:
                value = archive.value
                if not value["committed"]:
                    missing.append(f"Q1-{key}: the archive is not committed in the Evidence "
                                   "repository")
                if value["findings_open"] or value["review_accepted"] is False:
                    findings.append(Finding("H-10", [Item(
                        f"archive of Q1-{key} ({value['directory']})",
                        "an accepting independent review and no open Finding",
                        f"review accepted: {value['review_accepted']}, open Findings: "
                        f"{value['findings_open']}")]))
                    missing.append(f"Q1-{key}: the review did not accept or a Finding is open")
        if findings or missing:
            return Check(None if (unreadable_ and not findings) else False, evidence, missing,
                         findings=findings)
        return Check(True, evidence)

    # S09 -------------------------------------------------------------------
    def _record_state(self) -> Check:
        return self.x.memo("record_state", self._record_check)

    def s09(self) -> Check:
        return self._record_state()

    def _record_check(self) -> Check:
        x = self.x
        record = x.record
        if record.unreadable:
            return Check(None, missing=[f"qualification record: {record.detail}"],
                         kind="recorded")
        if record.absent:
            return Check(False, missing=["no qualification record"], kind="recorded")
        data = record.value["data"]
        verdict = data.get("verdict")
        if data.get("version") not in (None, self.cfg.version):
            return Check(False, missing=[f"the record is for version {data.get('version')}"],
                         kind="recorded")
        if verdict == "not_run":
            return Check(False, missing=["the record's verdict is not_run"], kind="recorded",
                         findings=[Finding("H-09", [Item("qualification record", "verdict passed",
                                                         "verdict not_run")])])
        if verdict == "failed":
            return Check(False, missing=["the record's verdict is failed"], kind="recorded",
                         findings=[Finding("H-11", [Item("qualification record", "verdict passed",
                                                         "verdict failed")])])
        if verdict != "passed":
            return Check(False, missing=[f"the record's verdict is {verdict!r}"], kind="recorded")
        staged, recorded = x.staged_digests(), x.record_digests()
        if recorded is None:
            return Check(False, missing=["the record names no artifact digests"], kind="recorded")
        if staged is not None and staged != recorded:
            return Check(False, missing=["the record's digests differ from TestPyPI's"],
                         kind="recorded",
                         findings=[Finding("H-13", [Item(
                             "qualification record against TestPyPI", "equal wheel and sdist "
                             "SHA-256", "the record names other digests (stale record)")])])
        path = self.cfg.record
        if path is not None:
            root = _repository_root(path)
            git = F.LocalGit(root, x._run)
            relative = Path(path).resolve().relative_to(root).as_posix()
            committed = bool(git.last_commit_touching(relative))
            clean = git.git("status", "--porcelain", "--", relative).stdout.strip() == ""
            if not committed or not clean:
                return Check(False, missing=["the record is not committed (or has uncommitted "
                                             "changes) in the release evidence repository"],
                             kind="recorded")
        return Check(True, [f"qualification record verdict passed, sha256 "
                            f"{record.value['sha256'][:12]}, committed"], kind="recorded")

    # S10 -------------------------------------------------------------------
    def s10(self) -> Check:
        x = self.x
        statuses = x.statuses
        account = x.cfg.status_account or x.order.get("status_account")
        if x.release_sha() is None:
            return Check(False, missing=["no release commit"])
        if statuses.unreadable:
            return Check(None, missing=[f"{statuses.source}: {statuses.detail}"])
        post = x.ledger_data().get("status_post")
        post_failed = isinstance(post, dict) and post.get("outcome") in ("refused", "failed")
        if not statuses.value:
            findings = []
            if post_failed and self._holds(8) is not False and self._holds(9):
                findings.append(Finding("H-12", [Item(
                    "the status post", "a posted `success` status",
                    f"{post.get('outcome')}: {post.get('reason')}")]))
            return Check(False, missing=["no `wfc/release-qualification` status yet"],
                         findings=findings, progress="")
        if not account:
            return Check(None, missing=["the designated account is unknown (no --status-account "
                                        "and no `status_account` in the order)"])
        latest = statuses.value[0]
        findings = []
        failures = [s for s in statuses.value if s["creator"] == account
                    and s["state"] in ("failure", "error")]
        if failures:
            findings.append(Finding("H-13", [Item(
                "commit status wfc/release-qualification", "no `failure` or `error` by "
                f"{account}", f"{failures[0]['state']} (final for the version)")]))
        if latest["creator"] != account:
            findings.append(Finding("H-13", [Item(
                "commit status wfc/release-qualification", f"latest status by {account}",
                f"latest status by {latest['creator']} (foreign creator)")]))
        mine = [s for s in statuses.value if s["creator"] == account]
        success = next((s for s in mine if s["state"] == "success"), None)
        staged = x.staged_digests()
        if success is not None and latest["creator"] == account and not failures:
            match = STATUS_DESCRIPTION.fullmatch(success["description"].strip())
            if match is None or (staged and (match[1], match[2]) != (staged["wheel"],
                                                                        staged["sdist"])):
                gate = x.job(x.tag_runs()[-1], "qualification-gate") if x.tag_runs() else None
                halt = "H-13" if gate is not None and gate.failed else "H-20"
                findings.append(Finding(halt, [Item(
                    "commit status wfc/release-qualification", "digests equal to TestPyPI's",
                    "a status for other digests (stale record): " + success["description"][:60])]))
        if findings:
            return Check(False, missing=["the qualification status is not valid for these files"],
                         findings=findings)
        if success is None:
            return Check(False, missing=["only `pending` statuses so far"])
        return Check(True, [f"status success by {account} for wheel {staged['wheel'][:12]} and "
                            f"sdist {staged['sdist'][:12]}" if staged else f"status success by {account}"])

    # S11 -------------------------------------------------------------------
    def _tag_run(self) -> dict | None:
        runs = self.x.tag_runs()
        return runs[-1] if runs else None

    def s11(self) -> Check:
        x = self.x
        run = self._tag_run()
        if run is None:
            return Check(False, missing=["no tag run"])
        jobs = x.jobs(run)
        if not jobs.ok:
            return Check(None, missing=[f"{jobs.source}: {jobs.detail}"])
        gate = job_group(jobs.value, "qualification-gate")
        publish = job_group(jobs.value, "publish-pypi")
        findings = []
        if gate is not None and gate.failed:
            findings.append(Finding("H-13", [Item(
                f"qualification-gate of run {run['id']}", "success", str(gate.conclusion))]))
            return Check(False, missing=["qualification-gate failed"], findings=findings)
        if gate is None or not gate.success:
            return Check(False, missing=[f"qualification-gate: {gate or 'not in the tag run'}"],
                         progress=f"qualification-gate {gate}" if gate else "")
        if publish is None:
            return Check(False, missing=["publish-pypi is not in the tag run"])
        reached = publish.status in ("waiting", "in_progress", "completed", "queued")
        if not reached:
            return Check(False, missing=[f"publish-pypi: {publish}"])
        evidence = ["qualification-gate success", f"publish-pypi {publish}"]
        pending = x.pending(run)
        if pending.ok and any(p["environment"] == "pypi" for p in pending.value):
            evidence.append("pending deployment for `pypi` listed")
        return Check(True, evidence)

    # S12 -------------------------------------------------------------------
    def s12(self) -> Check:
        x = self.x
        run = self._tag_run()
        if run is None:
            return Check(False, missing=["no tag run"])
        jobs = x.jobs(run)
        if not jobs.ok:
            return Check(None, missing=[f"{jobs.source}: {jobs.detail}"])
        publish = job_group(jobs.value, "publish-pypi")
        listing = x.pypi
        findings, missing = [], []
        pypi_files = listing.value["files"] if listing.ok else []
        if publish is not None and publish.status in ("in_progress", "completed"):
            approvals = x.approvals(run)
            if approvals.ok and not any(
                    a["state"] == "approved" and "pypi" in a["environments"]
                    for a in approvals.value):
                findings.append(Finding("H-14", [Item(
                    f"GitHub approvals of run {run['id']}", "an approved review for `pypi`",
                    "no approval entry although publish-pypi runs (approval inferred)")]))
        if publish is not None and publish.failed:
            if pypi_files:
                findings.append(Finding("H-15", [Item(
                    f"publish-pypi of run {run['id']}", "success",
                    f"{publish.conclusion}; PyPI lists "
                    f"{', '.join(str(f['filename']) for f in pypi_files)} (partial upload "
                    "if fewer than two)")]))
            else:
                findings.append(Finding("H-14", [Item(
                    f"publish-pypi of run {run['id']}", "success",
                    f"{publish.conclusion}; PyPI lists no file (nothing uploaded)")]))
        if listing.unreadable:
            return Check(None, missing=[f"{listing.source}: {listing.detail}"], findings=findings)
        staged = x.staged_digests()
        if pypi_files:
            pair, problems = x.index_pair(listing)
            differs = []
            if pair is not None and staged is not None:
                for kind in ("wheel", "sdist"):
                    if pair[kind]["sha256"] != staged[kind]:
                        differs.append(Item(f"PyPI {kind} sha256", f"TestPyPI/record "
                                            f"{staged[kind][:12]}", pair[kind]["sha256"][:12]))
            elif pair is not None and (rec := x.record_digests()):
                for kind in ("wheel", "sdist"):
                    if pair[kind]["sha256"] != rec[kind]:
                        differs.append(Item(f"PyPI {kind} sha256", f"record {rec[kind][:12]}",
                                            pair[kind]["sha256"][:12]))
            if problems and len(pypi_files) > 2:
                differs.append(Item(listing.source, "exactly one wheel and one sdist",
                                    "; ".join(problems)))
            if differs:
                findings.append(Finding("H-16", differs))
        if publish is None or not publish.success:
            missing.append(f"publish-pypi: {publish or 'not in the tag run'}")
        pair, problems = x.index_pair(listing)
        if publish is not None and publish.success and (listing.absent or pair is None):
            missing.append("PyPI does not list exactly the two files yet")
        if missing or findings:
            return Check(False, missing=missing, findings=findings,
                         progress="; ".join(missing))
        return Check(True, ["publish-pypi success; PyPI lists exactly the wheel and the sdist "
                            "with the staged digests"])

    # S13 -------------------------------------------------------------------
    def s13(self) -> Check:
        x = self.x
        run = self._tag_run()
        if run is None:
            return Check(False, missing=["no tag run"])
        job = x.job(run, "release")
        findings = []
        if job is not None and job.failed:
            findings.append(Finding("H-15", [Item(f"release job of run {run['id']}", "success",
                                                  str(job.conclusion))]))
            return Check(False, missing=["the release job failed"], findings=findings)
        if job is None or not job.success:
            return Check(False, missing=[f"release job: {job or 'not in the tag run'}"])
        release = x.release
        if release.unreadable:
            return Check(None, missing=[f"{release.source}: {release.detail}"])
        if release.absent:
            return Check(False, missing=["the GitHub Release does not exist"])
        names = {a["name"] for a in release.value["assets"]}
        staged = x.staged_digests()
        pair, _ = x.index_pair(x.testpypi)
        if pair is None or staged is None:
            return Check(None, missing=["the staged digests are not readable"])
        expected = {pair["wheel"]["filename"], pair["sdist"]["filename"], "SHA256SUMS.txt"}
        if names != expected:
            return Check(False, missing=[f"the Release assets are {sorted(names)}, expected "
                                         f"{sorted(expected)}"])
        wrong = []
        for kind in ("wheel", "sdist"):
            asset = next(a for a in release.value["assets"]
                         if a["name"] == pair[kind]["filename"])
            if asset["sha256"] and asset["sha256"] != staged[kind]:
                wrong.append(Item(f"Release asset {asset['name']}", staged[kind][:12],
                                  asset["sha256"][:12]))
        sums = x.checksums(release.value)
        if sums.unreadable:
            return Check(None, missing=[f"{sums.source}: {sums.detail}"])
        if sums.ok:
            for kind in ("wheel", "sdist"):
                name = pair[kind]["filename"]
                if sums.value.get(name) != staged[kind]:
                    wrong.append(Item(f"SHA256SUMS.txt entry {name}", staged[kind][:12],
                                      str(sums.value.get(name))[:12]))
        if wrong:
            return Check(False, missing=["the GitHub Release digests differ from the record"],
                         findings=[Finding("H-16", wrong)])
        return Check(True, ["release job success; the Release carries the wheel, the sdist and "
                            "SHA256SUMS.txt with the recorded digests"])

    # S14 -------------------------------------------------------------------
    def s14(self) -> Check:
        verification = (self.x.ledger_data().get("closure") or {}).get("verification")
        status = verification.get("status") if isinstance(verification, dict) else None
        if status == "passed":
            return Check(True, ["post-publication verification recorded as passed"],
                         kind="recorded")
        if status in ("exhausted", "failed"):
            return Check(False, missing=[f"post-publication verification {status}"],
                         kind="recorded",
                         findings=[Finding("H-17", [Item(
                             "post-publication verification", "passed within the retry window",
                             str(status))])])
        return Check(False, missing=["post-publication verification not recorded as passed"],
                     kind="recorded", progress=str(status or ""))

    # S15 -------------------------------------------------------------------
    def _integrated(self, commit: Any) -> bool | None:
        if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
            return False
        main = self.x.git.rev("refs/heads/main")
        return self.x.git.is_ancestor(commit, main) if main else None

    def s15(self) -> Check:
        x = self.x
        closure = x.ledger_data().get("closure") or {}
        record_run = closure.get("record_run")
        if not isinstance(record_run, dict):
            return Check(False, missing=["no release-record Run recorded"], kind="recorded")
        findings = []
        wfc = x.wfc_executable()
        checkout = _within(x.q1_root, record_run.get("checkout")) if x.q1_root else None
        if checkout is not None and checkout.is_dir() and wfc:
            status = F.read_wfc_status(x._run, wfc, checkout)
            if status.ok:
                classification = status.value["classification"]
                if classification in STOP_CLASSIFICATIONS:
                    findings.append(Finding("H-18", [Item(
                        "wfc status of the release-record Run", "CLASSIFICATION: completed",
                        f"CLASSIFICATION: {classification}")]))
                elif classification != "completed":
                    return Check(False, missing=[f"the release-record Run: {classification}"],
                                 kind="recorded")
        integrated = self._integrated(record_run.get("integrated_commit"))
        if findings:
            return Check(False, missing=["the release-record Run stopped"], findings=findings,
                         kind="recorded")
        if integrated is None:
            return Check(None, missing=["the integrated commit cannot be checked locally"],
                         kind="recorded")
        if not integrated:
            return Check(False, missing=["the release-record Run is not integrated into local "
                                         "main"], kind="recorded")
        chapter = None
        names = x.git.list_tree("refs/heads/main", f"docs/cold_storage/project_history/{self.cfg.version}")
        if names:
            # the form the project history uses and `wfc_release_closure.py record-task` emits
            # is the version with its dots replaced by dashes; the dotted form, the only one
            # this check accepted before, stays accepted so no earlier chapter is refused
            forms = "|".join(re.escape(v) for v in (self.cfg.version.replace(".", "-"),
                                                    self.cfg.version))
            chapter = next((n for n in names if re.fullmatch(
                rf"\d+[a-z]?-the-release-of-(?:{forms})\.adoc", n)), None)
        if chapter is None:
            return Check(False, missing=["the project-history chapter of the release is not on "
                                         "local main"], kind="recorded")
        return Check(True, [f"the release-record Run is integrated into local main ({chapter})"],
                     kind="recorded")

    # S16 -------------------------------------------------------------------
    def s16(self) -> Check:
        x = self.x
        closure = x.ledger_data().get("closure") or {}
        archive = closure.get("archive")
        findings, missing = [], []
        removed = (closure.get("cleanup") or {}).get("removed") or []
        manifest = x.manifest.value["data"] if x.manifest.ok else {}
        listed = {r.get("path") for r in manifest.get("resources") or [] if isinstance(r, dict)}
        if x.manifest.ok and any(p not in listed for p in removed):
            findings.append(Finding("H-19", [Item(
                "the ledger's cleanup", "only resources of the manifest",
                "removed or planned outside the manifest: " + ", ".join(
                    str(p) for p in removed if p not in listed))]))
        if findings:
            return Check(False, missing=["cleanup touched something outside the manifest"],
                         findings=findings, kind="recorded")
        if not isinstance(archive, dict) or self._integrated(archive.get("integrated_commit")) is not True:
            missing.append("the archive Runs are not integrated into local main")
        if closure.get("preserved") is not True:
            missing.append("Q1 evidence preservation is not recorded")
        if x.manifest.ok and x.q1_root is not None:
            left = []
            for resource in manifest.get("resources") or []:
                if isinstance(resource, dict) and not resource.get("persistent"):
                    path = _within(x.q1_root, resource.get("path"))
                    if path is not None and path.exists():
                        left.append(str(resource["path"]))
            if left:
                missing.append("resources still present: " + ", ".join(left))
        if x.manifest.ok:
            left = [Path(str(e.get("token_file"))).name for e in manifest.get("credentials") or []
                    if isinstance(e, dict) and isinstance(e.get("token_file"), str)
                    and os.path.lexists(e["token_file"])]
            if left:
                missing.append("the registered ES-7 token file is still present: "
                               + ", ".join(left))
        if closure.get("completion_report_sent") is not True:
            missing.append("the completion report is not recorded as sent")
        if missing:
            return Check(False, missing=missing, kind="recorded")
        decided, text = x.credential_decision()
        evidence = ["archives integrated; evidence preserved; manifest resources removed; "
                    "completion report sent"]
        if decided:
            return Check(True, [*evidence, text], kind="recorded")
        return Check(True, evidence, kind="recorded", progress=text)


def _repository_root(path: Path) -> Path:
    """The nearest directory at or above ``path`` that holds a ``.git`` entry."""
    for parent in Path(path).resolve().parents:
        if (parent / ".git").exists():
            return parent
    return Path(path).resolve().parent


# ------------------------------------------------------------------ assessment

@dataclass
class Assessment:
    version: str
    state_index: int
    checks: list
    halts: list
    next_action: dict
    forbidden: dict
    unreadable: list
    notes: list
    spent: dict
    intact: list
    held: list
    backoffs: list
    inspection: Any = None

    @property
    def state(self) -> tuple:
        return STATES[self.state_index] if self.state_index >= 0 else ("S--", "no_order")

    def as_dict(self) -> dict:
        sid, name = self.state
        return {
            "version": self.version,
            "state": {"id": sid, "name": name, "index": self.state_index},
            "next": self.next_action,
            "halts": self.halts,
            "unreadable": self.unreadable,
            "notes": self.notes,
            "forbidden_actions": [{"action": a, "reason": r} for a, r in sorted(self.forbidden.items())],
            "spent": self.spent,
            "intact": self.intact,
            "held_resources": self.held,
            "backoffs": self.backoffs,
            "states": [{"id": STATES[i][0], "name": STATES[i][1], "holds": c.holds,
                        "evidence_class": c.kind, "evidence": c.evidence, "missing": c.missing,
                        "progress": c.progress} for i, c in enumerate(self.checks)],
        }


def _forbidden(x: Inspection, checks: list) -> dict:
    """The never-repeat actions whose evidence exists (target-process, "resume")."""
    forbidden: dict = {}
    if x.remote.ok and x.remote_tag() is not None:
        forbidden["create_tag"] = NEVER_REPEAT["create_tag"]
        forbidden["push_tag"] = NEVER_REPEAT["push_tag"]
    tag_run = x.tag_runs()[-1] if x.tag_runs() else None
    testpypi_done = (x.job(tag_run, "publish-testpypi") is not None
                     and x.job(tag_run, "publish-testpypi").success) or (
                         x.testpypi.ok and bool(x.testpypi.value["files"]))
    if testpypi_done:
        forbidden["rerun_publish_testpypi"] = NEVER_REPEAT["rerun_publish_testpypi"]
    publish = x.job(tag_run, "publish-pypi") if tag_run else None
    if (publish is not None and publish.success) or (x.pypi.ok and x.pypi.value["files"]):
        forbidden["rerun_publish_pypi"] = NEVER_REPEAT["rerun_publish_pypi"]
    for key in VARIANT_KEYS:
        run = x.q1_run(key)
        observed = run["observed"]
        if observed is not None and observed.ok and observed.value["classification"] not in (
                "not_launched", "no_lifecycle"):
            forbidden["launch_q1_run"] = NEVER_REPEAT["launch_q1_run"]
        if run["archive"] is not None and run["archive"].ok:
            forbidden["launch_q1_run"] = NEVER_REPEAT["launch_q1_run"]
    if x.statuses.ok and any(s["state"] in ("failure", "error") for s in x.statuses.value):
        forbidden["post_success_status"] = NEVER_REPEAT["post_success_status"]
    if (x.ledger_data().get("notice") or {}).get("approval_sent") is True:
        forbidden["send_approval_notice"] = NEVER_REPEAT["send_approval_notice"]
    forbidden["infer_approval"] = NEVER_REPEAT["infer_approval"]
    return forbidden


def _spent(x: Inspection) -> dict:
    spent = {"tag": "not pushed", "testpypi_version": "not uploaded", "pypi_version": "not uploaded"}
    if x.remote.ok and x.remote_tag() is not None:
        spent["tag"] = f"{x.cfg.tag} pushed"
    elif x.remote.unreadable:
        spent["tag"] = "unknown (remote unreadable)"
    if x.testpypi.ok and x.testpypi.value["files"]:
        spent["testpypi_version"] = "uploaded: " + ", ".join(
            str(f["filename"]) for f in x.testpypi.value["files"])
    elif x.testpypi.unreadable:
        spent["testpypi_version"] = "unknown (index unreadable)"
    if x.pypi.ok and x.pypi.value["files"]:
        spent["pypi_version"] = "uploaded: " + ", ".join(
            str(f["filename"]) for f in x.pypi.value["files"])
    elif x.pypi.unreadable:
        spent["pypi_version"] = "unknown (index unreadable)"
    return spent


def _intact(x: Inspection) -> list:
    intact = []
    if x.main_pushed():
        intact.append("the release commit is on the remote main")
    if x.remote.ok and x.remote_tag() is not None and x.remote_tag()["peeled"] == x.release_sha():
        intact.append(f"{x.cfg.tag} peels to the release commit")
    if x.staged_digests():
        intact.append("TestPyPI lists exactly the wheel and the sdist")
    if x.record.ok:
        intact.append("a qualification record exists")
    return intact


def _held(x: Inspection) -> list:
    held = []
    if x.manifest.ok and x.q1_root is not None:
        for resource in x.manifest.value["data"].get("resources") or []:
            if not isinstance(resource, dict):
                continue
            path = Path(resource.get("path", ""))
            full = path if path.is_absolute() else x.q1_root / path
            if full.exists():
                # a path outside the Q1 root is named by its kind, never by an absolute path
                name = "outside the Q1 root" if path.is_absolute() else resource.get("path")
                held.append(f"{resource.get('kind')}: {name}"
                            + (" (persistent)" if resource.get("persistent") else ""))
    return held


def _halt_report(finding: Finding, base: dict) -> dict:
    klass, decision, whom, recovery = HALTS[finding.halt]
    return {
        "id": finding.halt, "class": klass, "state_reached": base["state"],
        "failing_evidence": [i.as_dict() for i in finding.items],
        "spent": base["spent"], "intact": base["intact"],
        "recovery_row": RECOVERY_ROWS.get(recovery) if recovery else None,
        "needed": {"decision": decision, "from": whom},
        "held_resources": base["held"],
    }


def assess(config: Config, reader, run: Callable = F.default_run) -> Assessment:
    inspection = Inspection(config, reader, run)
    evaluator = Evaluator(inspection)
    checks = evaluator.run_all()
    chain = -1
    for index, check in enumerate(checks):
        if check.holds is True:
            chain = index
        else:
            break
    notes, unreadable_ = [], []
    findings: list[Finding] = [f for c in checks for f in c.findings]
    if chain + 1 < len(checks) and checks[chain + 1].holds is None:
        unreadable_ = [m for m in checks[chain + 1].missing]
    gaps = [STATES[j][0] for j in range(chain + 2, len(checks)) if checks[j].holds is True]
    if gaps and checks[chain + 1].holds is False:
        findings.append(Finding("H-20", [Item(
            f"evidence of {', '.join(gaps)}", f"the evidence of {STATES[chain + 1][0]} "
            f"({STATES[chain + 1][1]}) before it",
            "; ".join(checks[chain + 1].missing) or "missing")]))
    findings += _unexpected(inspection, chain)
    for index, check in enumerate(checks):
        if check.holds is None and index != chain + 1:
            unreadable_ += check.missing
    notes += [f"{STATES[i][0]}: {c.progress}" for i, c in enumerate(checks) if c.progress]
    notes += list(inspection.reader.backoffs)
    seen, merged = set(), []
    for finding in findings:
        key = (finding.halt, tuple((i.evidence, i.observed) for i in finding.items))
        if key not in seen:
            seen.add(key)
            merged.append(finding)
    forbidden = _forbidden(inspection, checks)
    action_id, owner, text = NEXT_ACTIONS[chain]
    guarded = _ACTION_GUARD.get(action_id)
    next_action = {"action": action_id, "owner": owner,
                   "description": text.replace("<v>", config.version)}
    if guarded and guarded in forbidden and guarded != "infer_approval" and not merged:
        if action_id in _GUARD_ALTERNATIVE:
            alternative = _GUARD_ALTERNATIVE[action_id]
            next_action = {"action": alternative[0], "owner": alternative[1],
                           "description": alternative[2]}
        else:
            merged.append(Finding("H-20", [Item(
                f"the evidence at {STATES[max(chain, 0)][0]}", f"`{action_id}` is allowed",
                f"`{action_id}` is forbidden: {forbidden[guarded]}")]))
    state_label = f"{STATES[chain][0]} {STATES[chain][1]}" if chain >= 0 else "no release order"
    base = {"state": state_label, "spent": _spent(inspection), "intact": _intact(inspection),
            "held": _held(inspection)}
    halts = [_halt_report(f, base) for f in merged]
    if halts:
        next_action = {"action": "report_halt", "owner": "Operator",
                       "description": "send the halt report and do nothing that spends or "
                                      "publishes; read-only monitoring continues"}
    elif chain + 1 < len(checks) and checks[chain + 1].holds is None and not halts:
        next_action = {"action": "restore_readability", "owner": "Operator",
                       "description": "evidence is unreadable; restore the source named under "
                                      "`unreadable` (never guess); nothing is spent meanwhile"}
    elif chain == STATE_INDEX["S16"] and not inspection.credential_decision()[0]:
        next_action = dict(zip(("action", "owner", "description"), CREDENTIAL_DECISION_ACTION))
    return Assessment(config.version, chain, checks, halts, next_action, forbidden, unreadable_,
                      notes, base["spent"], base["intact"], base["held"],
                      list(inspection.reader.backoffs), inspection)


def _unexpected(x: Inspection, chain: int) -> list:
    """Contradictions that are not a missing earlier state (H-20 and H-19 by facts)."""
    findings = []
    if x.pypi.ok and x.pypi.value["files"]:
        tag_run = x.tag_runs()[-1] if x.tag_runs() else None
        publish = x.job(tag_run, "publish-pypi") if tag_run else None
        if publish is None or publish.status == "waiting" or (
                publish.status == "queued" and not publish.success):
            findings.append(Finding("H-20", [Item(
                f"PyPI JSON API {x.cfg.version}", "no file before publish-pypi has run",
                "PyPI lists " + ", ".join(str(f["filename"]) for f in x.pypi.value["files"])
                + " but no tag run published it")]))
    if x.manifest.ok and x.q1_root is not None:
        for resource in x.manifest.value["data"].get("resources") or []:
            if (isinstance(resource, dict) and resource.get("persistent")
                    and chain >= STATE_INDEX["S08"]):
                path = Path(resource.get("path", ""))
                full = path if path.is_absolute() else x.q1_root / path
                if not full.exists() and resource.get("kind") == "evidence_repository":
                    findings.append(Finding("H-19", [Item(
                        "the Q1 Evidence repository", "present (persistent)", "missing")]))
    return findings


# ------------------------------------------------------------ rendering, next

def render_inspect(a: Assessment) -> str:
    sid, name = a.state
    lines = [f"release {a.version}: state {sid} {name}",
             f"next: {a.next_action['action']} -- owner {a.next_action['owner']}: "
             f"{a.next_action['description']}"]
    for halt in a.halts:
        lines.append(f"HALT {halt['id']} ({halt['class']}) at {halt['state_reached']}")
        for item in halt["failing_evidence"]:
            lines.append(f"  evidence: {item['evidence']}; expected: {item['expected']}; "
                         f"observed: {item['observed']}")
        lines.append("  spent: " + "; ".join(f"{k}: {v}" for k, v in sorted(halt["spent"].items())))
        lines.append("  intact: " + ("; ".join(halt["intact"]) or "nothing recorded"))
        lines.append("  recovery table row: " + str(halt["recovery_row"] or "none applies"))
        lines.append(f"  needed from {halt['needed']['from']}: {halt['needed']['decision']}")
        lines.append("  resources held: " + ("; ".join(halt["held_resources"]) or "none"))
    if a.unreadable:
        lines.append("unreadable (never guessed):")
        lines += [f"  {u}" for u in a.unreadable]
    for note in a.notes:
        lines.append(f"note: {note}")
    if a.forbidden:
        lines.append("never repeat: " + ", ".join(sorted(a.forbidden)))
    return "\n".join(lines)


# ------------------------------------------------------------------- notice

def gate_summary(x: Inspection) -> list:
    """G1 to G6 and G9 from the tag run's jobs and steps; what is not observed says so."""
    run = x.tag_runs()[-1] if x.tag_runs() else None
    lines = []
    jobs = x.jobs(run) if run else None
    for gate in ("G1", "G2", "G3", "G4", "G5", "G6", "G9"):
        if jobs is None or not jobs.ok:
            lines.append((gate, "not observed", "no readable tag run"))
            continue
        if gate == "G6":
            state = job_group(jobs.value, "publish-testpypi")
        elif gate == "G9":
            state = job_group(jobs.value, "python-compat")
        else:
            state = job_group(jobs.value, "check")
        if state is None:
            lines.append((gate, "not observed", "job not in the run"))
        else:
            lines.append((gate, "success" if state.success else str(state), "tag run"))
    return lines


def render_notice(a: Assessment, x: Inspection) -> str:
    version, tag = a.version, x.cfg.tag
    release = x.release_sha()
    staged = x.staged_digests() or {}
    record = x.record.value["data"] if x.record.ok else {}
    lines = [f"Release {version}: the approval is pending", "",
             f"Version {version}, tag {tag}, commit {release}.", "",
             "Gate results (tag run):"]
    for gate, outcome, source in gate_summary(x):
        lines.append(f"- {gate}: {outcome} ({source})")
    lines += ["", "G7 (Q1 consumer smoke qualification; limitation: consumer smoke only):"]
    runs = record.get("runs") if isinstance(record.get("runs"), dict) else {}
    for key in VARIANT_KEYS:
        entry = runs.get(key) if isinstance(runs.get(key), dict) else {}
        models = ", ".join(str(entry[k]) for k in ("adapter", "worker", "reviewer") if entry.get(k))
        lines.append(f"- Q1-{key}: Run {entry.get('run_id')}, verdict {entry.get('verdict')}"
                     + (f", {models}" if models else ""))
    lines.append(f"- record SHA-256 {x.record.value['sha256'] if x.record.ok else 'unavailable'}")
    lines += ["", f"Artifacts on TestPyPI: wheel sha256 {staged.get('wheel')}, sdist sha256 "
              f"{staged.get('sdist')} (equal to the qualified files).",
              "qualification-gate passed.", "",
              "Approve the `pypi` deployment of the tag run in GitHub: "
              f"{(x.tag_runs()[-1]['html_url'] if x.tag_runs() else 'the tag run')}",
              "No reply in chat is expected."]
    return "\n".join(lines)


def render_gates(a: Assessment, x: Inspection) -> str:
    lines = [f"Gate summary for {a.version} (state {a.state[0]} {a.state[1]}):"]
    lines += [f"- {gate}: {outcome} ({source})" for gate, outcome, source in gate_summary(x)]
    verdict = x.record.value["data"].get("verdict") if x.record.ok else "no record"
    lines.append(f"- G7: record verdict {verdict}")
    status = "latest status " + x.statuses.value[0]["state"] if x.statuses.ok and x.statuses.value \
        else "no qualification status"
    lines.append(f"- qualification status: {status}")
    return "\n".join(lines)


# ----------------------------------------------------------------------- wait

def resolve_state(text: str) -> int:
    key = text.strip()
    if key.upper() in STATE_INDEX:
        return STATE_INDEX[key.upper()]
    if key.lower() in STATE_NAMES:
        return STATE_NAMES[key.lower()]
    raise ValueError(f"unknown state {text!r}; use S00 to S16 or a state name")


def wait_for(config: Config, reader, target: int, *, interval: float = DEFAULT_INTERVAL,
             timeout: float = DEFAULT_TIMEOUT, sleep: Callable = time.sleep,
             clock: Callable = time.monotonic, run: Callable = F.default_run,
             emit: Callable = print) -> tuple[int, Assessment]:
    """Poll until the state reaches ``target`` (0), a halt appears (3) or time is up (4)."""
    interval = min(max(interval, MIN_INTERVAL), MAX_INTERVAL)
    timeout = min(timeout, MAX_TIMEOUT)
    started = clock()
    last = None
    while True:
        assessment = assess(config, reader, run)
        label = f"{assessment.state[0]} {assessment.state[1]}"
        if label != last:
            emit(f"{config.version}: {label}")
            last = label
        if assessment.halts:
            return EXIT_HALT, assessment
        if assessment.state_index >= target:
            return 0, assessment
        if clock() - started + interval > timeout:
            return EXIT_TIMEOUT, assessment
        sleep(interval)


# ------------------------------------------------------------------------ CLI

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wfc_release_state.py", description=__doc__.split("\n\n")[0],
        epilog=__doc__.split("\n\n", 1)[1], formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--version", required=True, help="the release version, e.g. 0.1.0b5")
        p.add_argument("--repository", type=Path, default=ROOT,
                       help="the local WFC repository (default: this one)")
        p.add_argument("--github-repo", default=F.DEFAULT_REPOSITORY, metavar="OWNER/REPO")
        p.add_argument("--evidence-repo", type=Path, default=None,
                       help="the release evidence repository; the default ledger and record "
                            "are <it>/<version>/ledger.json and .../qualification-record.json")
        p.add_argument("--ledger", type=Path, default=None)
        p.add_argument("--record", type=Path, default=None)
        p.add_argument("--q1-manifest", type=Path, default=None,
                       help="q1-manifest.json of the Q1 root")
        p.add_argument("--q1-evidence", type=Path, default=None,
                       help="the Q1 Evidence repository (default: the manifest's)")
        p.add_argument("--wfc", default=None, help="the wfc executable for `wfc status`")
        p.add_argument("--status-account", default=None,
                       help="the account whose qualification statuses count")
        p.add_argument("--token-env", default=F.DEFAULT_TOKEN_ENV, metavar="NAME",
                       help="the environment variable holding an optional GitHub read token")
        p.add_argument("--testpypi-url", default=F.TESTPYPI_INDEX)
        p.add_argument("--pypi-url", default=F.PYPI_INDEX)
        p.add_argument("--json", action="store_true", help="print canonical JSON")

    inspect = sub.add_parser("inspect", help="the state, next action, halts and what is unreadable")
    common(inspect)
    nxt = sub.add_parser("next", help="the next action; never an action the evidence forbids")
    common(nxt)
    nxt.add_argument("--check", metavar="ACTION", default=None,
                     help="exit 0 if ACTION is allowed now, 3 if it must not be repeated")
    wait = sub.add_parser("wait", help="poll until a state, a halt or the timeout")
    common(wait)
    wait.add_argument("--until", required=True, metavar="STATE")
    wait.add_argument("--interval", type=float, default=DEFAULT_INTERVAL)
    wait.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    notice = sub.add_parser("notice", help="the approval notice or the gate summary")
    common(notice)
    notice.add_argument("--kind", choices=("approval", "gates"), default="approval")
    return parser


def config_from(args) -> Config:
    evidence = args.evidence_repo
    ledger = args.ledger or (evidence / args.version / "ledger.json" if evidence else None)
    record = args.record or (evidence / args.version / "qualification-record.json"
                             if evidence else None)
    if not re.fullmatch(r"[0-9]+(\.[0-9]+)*(a|b|rc)?[0-9]*", args.version):
        raise ValueError(f"not a release version: {args.version!r}")
    return Config(version=args.version, repository=args.repository.resolve(),
                  github_repo=args.github_repo, ledger=ledger, record=record,
                  q1_manifest=args.q1_manifest, q1_evidence=args.q1_evidence,
                  evidence_repo=evidence, wfc=args.wfc, status_account=args.status_account,
                  testpypi_url=args.testpypi_url, pypi_url=args.pypi_url)


def _dump(data: dict) -> str:
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=True)


def main(argv=None, *, fetcher=None, run=F.default_run, environ=None, out=None, sleep=time.sleep,
         clock=time.monotonic) -> int:
    out = out or sys.stdout
    environ = os.environ if environ is None else environ
    try:
        args = build_parser().parse_args(argv)
        config = config_from(args)
    except ValueError as error:
        print(f"usage error: {error}", file=sys.stderr)
        return 2
    reader = F.Reader(fetcher or F.default_fetcher, token=environ.get(args.token_env),
                      repository=config.github_repo)

    def emit(text):
        print(text, file=out)

    if args.command == "wait":
        try:
            target = resolve_state(args.until)
        except ValueError as error:
            print(f"usage error: {error}", file=sys.stderr)
            return 2
        code, assessment = wait_for(config, reader, target, interval=args.interval,
                                    timeout=args.timeout, sleep=sleep, clock=clock, run=run,
                                    emit=emit)
        emit(_dump(assessment.as_dict()) if args.json else render_inspect(assessment))
        if code == EXIT_TIMEOUT:
            emit(f"timed out before {STATES[target][0]} {STATES[target][1]}")
        return code
    assessment = assess(config, reader, run)
    if args.command == "inspect":
        emit(_dump(assessment.as_dict()) if args.json else render_inspect(assessment))
        return EXIT_HALT if assessment.halts else 0
    if args.command == "next":
        if args.check:
            if args.check not in NEVER_REPEAT:
                print(f"usage error: unknown action {args.check!r}; known: "
                      f"{', '.join(sorted(NEVER_REPEAT))}", file=sys.stderr)
                return 2
            reason = assessment.forbidden.get(args.check)
            emit(f"{args.check}: " + (f"forbidden -- {reason}" if reason else "allowed"))
            return EXIT_HALT if reason else 0
        payload = {"version": assessment.version, "state": assessment.as_dict()["state"],
                   "next": assessment.next_action, "halts": [h["id"] for h in assessment.halts],
                   "forbidden_actions": sorted(assessment.forbidden)}
        emit(_dump(payload) if args.json else
             f"{assessment.next_action['action']} -- owner {assessment.next_action['owner']}: "
             f"{assessment.next_action['description']}")
        return EXIT_HALT if assessment.halts else 0
    # notice
    inspection = assessment.inspection
    if args.kind == "gates":
        emit(render_gates(assessment, inspection))
        return 0
    if assessment.halts or assessment.state_index != STATE_INDEX["S11"]:
        print(f"no approval notice: the state is {assessment.state[0]} {assessment.state[1]}"
              + (f" with halts {', '.join(h['id'] for h in assessment.halts)}"
                 if assessment.halts else "; the notice is sent once, at S11"), file=sys.stderr)
        return EXIT_HALT
    if "send_approval_notice" in assessment.forbidden:
        print("no approval notice: the ledger records that it was sent for this gate pass",
              file=sys.stderr)
        return EXIT_HALT
    emit(render_notice(assessment, inspection))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
