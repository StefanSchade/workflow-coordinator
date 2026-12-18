"""RPS-WI-05: the qualification gate (scripts/wfc_release_gate.py) and the status
publisher (scripts/wfc_release_q1.py ``post-status``), the two sides of the binding
of qualification-binding.adoc ("Recommendation").

Everything is offline: GitHub and PyPI are fake fetchers that answer from recorded
shapes (the statuses, approvals and PyPI JSON fields the gate reads are pinned
here; the hosted rehearsal or the first real release checks them, [X-2] to [X-4]).
Every row of the binding's decision table and every pre-upload case is a test.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE_SOURCE = ROOT / "scripts" / "wfc_release_gate.py"
Q1_SOURCE = ROOT / "scripts" / "wfc_release_q1.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gate = _load("wfc_release_gate_under_test", GATE_SOURCE)
q1 = _load("wfc_release_q1_post_status_under_test", Q1_SOURCE)

ACCOUNT = "release-operator"
OTHER = "someone-else"
VERSION = "0.1.0b9"
SHA = "c" * 40
REPO = "owner/project"
API = "https://api.github.com"
TOKEN = "ghs-secret-token-value"
WHEEL = f"workflow_coordinator-{VERSION}-py3-none-any.whl"
SDIST = f"workflow_coordinator-{VERSION}.tar.gz"
WHEEL_BYTES = b"wheel bytes of the tag run"
SDIST_BYTES = b"sdist bytes of the tag run"
WHEEL_SHA = hashlib.sha256(WHEEL_BYTES).hexdigest()
SDIST_SHA = hashlib.sha256(SDIST_BYTES).hexdigest()
DIGESTS = {"wheel": WHEEL_SHA, "sdist": SDIST_SHA}
DIST = {WHEEL: WHEEL_SHA, SDIST: SDIST_SHA}
GOOD = f"w={WHEEL_SHA} s={SDIST_SHA}"


def _status(state: str, creator: str = ACCOUNT, *, at: int, description: str = "",
            context: str = gate.STATUS_CONTEXT) -> dict:
    return {"context": context, "state": state, "description": description, "creator": creator,
            "created_at": f"2026-12-18T10:{at:02d}:00Z", "id": 1000 + at}


# ------------------------------------------------- the decision table, row by row

@pytest.mark.parametrize("account", [None, "", "   ", "not a login", "-bad-", "x" * 40])
def test_row_1_an_unset_designated_account_fails_closed(account):
    decision = gate.gate_decision(account, [_status("success", at=1, description=GOOD)], DIGESTS)
    assert (decision.outcome, decision.row) == ("fail", "account_unset")


@pytest.mark.parametrize("final", ["failure", "error"])
def test_row_2_any_failure_or_error_by_the_account_fails_now_even_before_a_success(final):
    statuses = [_status(final, at=1), _status("success", at=2, description=GOOD)]
    decision = gate.gate_decision(ACCOUNT, statuses, DIGESTS)
    assert (decision.outcome, decision.row) == ("fail", "final_failure")
    alone = gate.gate_decision(ACCOUNT, [_status(final, at=3)], DIGESTS)
    assert (alone.outcome, alone.row) == ("fail", "final_failure")


@pytest.mark.parametrize("latest", ["success", "pending"])
def test_row_3_a_latest_status_by_another_account_fails_now(latest):
    statuses = [_status("success", at=1, description=GOOD),
                _status(latest, OTHER, at=2, description=GOOD)]
    decision = gate.gate_decision(ACCOUNT, statuses, DIGESTS)
    assert (decision.outcome, decision.row) == ("fail", "foreign_writer")
    assert OTHER in decision.detail
    # a status made with the job token is the Actions bot's: foreign as well
    bot = [_status("success", "github-actions[bot]", at=3, description=GOOD)]
    assert gate.gate_decision(ACCOUNT, bot, DIGESTS).row == "foreign_writer"


def test_row_4_the_latest_success_by_the_account_for_these_digests_passes():
    statuses = [_status("pending", at=1, description="Q1 running"),
                _status("success", at=2, description=GOOD)]
    decision = gate.gate_decision(ACCOUNT, statuses, DIGESTS)
    assert (decision.outcome, decision.row) == ("pass", "qualified")
    # statuses of other contexts do not count, in either direction
    noise = [_status("failure", OTHER, at=9, context="ci/other"),
             _status("success", OTHER, at=8, context="ci/other")]
    assert gate.gate_decision(ACCOUNT, statuses + noise, DIGESTS).outcome == "pass"


@pytest.mark.parametrize("description", [
    f"w={'0' * 64} s={SDIST_SHA}",
    f"w={WHEEL_SHA} s={'0' * 64}",
    f"w={SDIST_SHA} s={WHEEL_SHA}",
    "qualified",
    "",
])
def test_row_5_a_latest_success_for_other_digests_fails_now(description):
    decision = gate.gate_decision(ACCOUNT, [_status("success", at=1, description=description)],
                                  DIGESTS)
    assert (decision.outcome, decision.row) == ("fail", "digest_mismatch")


def test_row_6_none_or_only_pending_waits():
    assert gate.gate_decision(ACCOUNT, [], DIGESTS)[:2] == ("wait", "waiting")
    only_pending = [_status("pending", OTHER, at=1), _status("pending", at=2)]
    assert gate.gate_decision(ACCOUNT, only_pending, DIGESTS)[:2] == ("wait", "waiting")
    other_context = [_status("success", at=3, description=GOOD, context="ci/other")]
    assert gate.gate_decision(ACCOUNT, other_context, DIGESTS)[:2] == ("wait", "waiting")


def test_row_7_the_time_limit_ends_the_wait_with_a_failure():
    clock = FakeClock()
    reads = []

    def read():
        reads.append(clock.now)
        return gate.Fact(True, [_status("pending", at=1)])

    decision = gate.wait_for_decision(read, ACCOUNT, DIGESTS, interval=60, timeout=300,
                                      sleep=clock.sleep, clock=clock, report=lambda line: None)
    assert (decision.outcome, decision.row) == ("fail", "timeout")
    assert clock.now == 300 and reads == [0, 60, 120, 180, 240, 300]


def test_a_sequence_the_table_does_not_name_fails_closed():
    pending_after_success = [_status("success", at=1, description=GOOD), _status("pending", at=2)]
    assert gate.gate_decision(ACCOUNT, pending_after_success, DIGESTS)[:2] == (
        "fail", "unexpected_state")
    unknown = [_status("queued", at=1)]
    assert gate.gate_decision(ACCOUNT, unknown, DIGESTS)[:2] == ("fail", "unexpected_state")


def test_latest_is_decided_by_creation_time_not_by_answer_order():
    statuses = [_status("success", at=5, description=GOOD), _status("pending", OTHER, at=1)]
    assert gate.gate_decision(ACCOUNT, list(reversed(statuses)), DIGESTS).outcome == "pass"


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_the_wait_polls_at_its_interval_until_the_status_passes():
    clock = FakeClock()
    answers = iter([[], [_status("pending", at=1)], [_status("pending", at=1),
                                                     _status("success", at=2, description=GOOD)]])
    lines: list[str] = []
    decision = gate.wait_for_decision(lambda: gate.Fact(True, next(answers)), ACCOUNT, DIGESTS,
                                      interval=60, timeout=3600, sleep=clock.sleep, clock=clock,
                                      report=lines.append)
    assert decision.outcome == "pass" and clock.sleeps == [60, 60]
    assert len(lines) == 2 and all(line.startswith("gate: wait (waiting)") for line in lines)


def test_the_wait_survives_a_few_unreadable_polls_and_then_fails_closed():
    clock = FakeClock()
    answers = iter([gate.Fact(False, detail="HTTP 502"),
                    gate.Fact(True, [_status("success", at=1, description=GOOD)])])
    assert gate.wait_for_decision(lambda: next(answers), ACCOUNT, DIGESTS, interval=60,
                                  timeout=3600, sleep=clock.sleep, clock=clock,
                                  report=lambda line: None).outcome == "pass"
    decision = gate.wait_for_decision(lambda: gate.Fact(False, detail="HTTP 502"), ACCOUNT,
                                      DIGESTS, interval=60, timeout=3600, sleep=clock.sleep,
                                      clock=clock, report=lambda line: None)
    assert (decision.outcome, decision.row) == ("fail", "unreadable")


def test_the_wait_with_an_unset_account_fails_before_any_read():
    decision = gate.wait_for_decision(lambda: pytest.fail("read"), None, DIGESTS, interval=60,
                                      timeout=60, sleep=pytest.fail, clock=lambda: 0.0)
    assert decision.row == "account_unset"


# --------------------------------------------------------- the pre-upload checks

APPROVED = [{"state": "approved", "user": "maintainer", "environments": ["pypi"]}]
QUALIFIED = [_status("pending", at=1), _status("success", at=2, description=GOOD)]


def _pre_upload(statuses=QUALIFIED, approvals=APPROVED, published=()):
    return gate.pre_upload_decision(ACCOUNT, statuses, DIGESTS, approvals, DIST, list(published))


def test_pre_upload_with_the_approval_and_nothing_on_pypi_uploads_both_files():
    decision, upload = _pre_upload()
    assert (decision.outcome, decision.row) == ("pass", "upload")
    assert upload == sorted([WHEEL, SDIST])


@pytest.mark.parametrize("approvals", [
    [],
    [{"state": "rejected", "user": "maintainer", "environments": ["pypi"]}],
    [{"state": "approved", "user": "maintainer", "environments": ["testpypi"]}],
    [{"state": "approved", "user": "maintainer", "environments": []}],
])
def test_pre_upload_without_an_approved_pypi_review_refuses(approvals):
    decision, upload = _pre_upload(approvals=approvals)
    assert (decision.outcome, decision.row, upload) == ("fail", "approval_absent", [])


@pytest.mark.parametrize("changed, row", [
    (QUALIFIED + [_status("failure", at=3)], "final_failure"),
    (QUALIFIED + [_status("success", at=3, description=f"w={'0' * 64} s={SDIST_SHA}")],
     "digest_mismatch"),
    (QUALIFIED + [_status("pending", OTHER, at=3)], "foreign_writer"),
    ([_status("pending", at=1)], "waiting"),
    ([], "waiting"),
])
def test_pre_upload_refuses_when_the_status_changed_after_the_gate_passed(changed, row):
    decision, upload = _pre_upload(statuses=changed)
    assert (decision.outcome, decision.row, upload) == ("fail", row, [])
    assert "stale record" in decision.detail


def test_pre_upload_removes_a_file_pypi_already_holds_with_the_same_digest():
    decision, upload = _pre_upload(published=[{"filename": WHEEL, "sha256": WHEEL_SHA}])
    assert (decision.outcome, upload) == ("pass", [SDIST])
    assert "already on PyPI" in decision.detail


def test_pre_upload_with_every_file_already_on_pypi_has_an_empty_upload_set():
    decision, upload = _pre_upload(published=[{"filename": WHEEL, "sha256": WHEEL_SHA},
                                              {"filename": SDIST, "sha256": SDIST_SHA}])
    assert (decision.outcome, decision.row, upload) == ("pass", "nothing_to_upload", [])


@pytest.mark.parametrize("published, row", [
    ([{"filename": WHEEL, "sha256": "0" * 64}], "pypi_different_file"),
    ([{"filename": "workflow_coordinator-0.1.0b9-py3-none-other.whl", "sha256": "0" * 64}],
     "pypi_unexpected_file"),
    ([{"filename": SDIST, "sha256": None}], "pypi_digest_missing"),
])
def test_pre_upload_refuses_a_different_or_unexpected_file_on_pypi(published, row):
    decision, upload = _pre_upload(published=published)
    assert (decision.outcome, decision.row, upload) == ("fail", row, [])


def test_pre_upload_checks_in_order_gate_then_approval_then_pypi():
    stale = [_status("failure", at=3)]
    different = [{"filename": WHEEL, "sha256": "0" * 64}]
    assert _pre_upload(statuses=stale, approvals=[], published=different)[0].row == "final_failure"
    assert _pre_upload(approvals=[], published=different)[0].row == "approval_absent"


# -------------------------------------------------------------- descriptions

def test_the_success_description_carries_both_digests_within_140_characters():
    text = gate.success_description(DIGESTS)
    assert text == GOOD and len(text) == 133 <= gate.DESCRIPTION_LIMIT == 140
    assert gate.parse_success_description(text) == DIGESTS
    assert gate.check_description("x" * 140) == "x" * 140
    for bad in ("x" * 141, "", "two\nlines"):
        with pytest.raises(ValueError):
            gate.check_description(bad)
    with pytest.raises(ValueError):
        gate.success_description({"wheel": "A" * 64, "sdist": SDIST_SHA})


# --------------------------------------------------------------------- dist/

def _dist(tmp_path: Path, *, checksums: bool = True, extra: str | None = None) -> Path:
    dist = tmp_path / "dist"
    dist.mkdir(parents=True)
    (dist / WHEEL).write_bytes(WHEEL_BYTES)
    (dist / SDIST).write_bytes(SDIST_BYTES)
    if checksums:
        (dist / gate.CHECKSUMS).write_text(f"{WHEEL_SHA}  {WHEEL}\n{SDIST_SHA}  {SDIST}\n",
                                           encoding="utf-8")
    if extra:
        (dist / extra).write_bytes(b"x")
    return dist


def test_dist_is_read_with_and_without_its_checksums(tmp_path: Path):
    assert gate.read_dist(_dist(tmp_path), VERSION) == (DIGESTS, DIST)
    assert gate.read_dist(_dist(tmp_path / "b", checksums=False), VERSION) == (DIGESTS, DIST)


def test_an_odd_dist_is_refused(tmp_path: Path):
    with pytest.raises(ValueError):
        gate.read_dist(_dist(tmp_path / "third", extra="other-1.0.tar.gz"), VERSION)
    with pytest.raises(ValueError):
        gate.read_dist(_dist(tmp_path / "stray", extra="notes.txt"), VERSION)
    with pytest.raises(ValueError):
        gate.read_dist(_dist(tmp_path / "version"), "0.1.0b8")
    changed = _dist(tmp_path / "changed")
    (changed / WHEEL).write_bytes(b"rebuilt")
    with pytest.raises(ValueError, match="SHA256SUMS"):
        gate.read_dist(changed, VERSION)
    missing = _dist(tmp_path / "missing", checksums=False)
    (missing / SDIST).unlink()
    with pytest.raises(ValueError):
        gate.read_dist(missing, VERSION)


# --------------------------------------------------------- the CLI, fake API

class FakeApi:
    """Recorded GitHub and PyPI answers by URL; records every request and its headers."""

    def __init__(self, *, statuses=QUALIFIED, approvals=APPROVED, published=None):
        self.statuses = statuses
        self.approvals = approvals
        self.published = published
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url: str, headers: dict):
        self.calls.append((url, dict(headers)))
        if url == f"{API}/repos/{REPO}/commits/{SHA}/statuses?per_page=100":
            raw = [{"context": s["context"], "state": s["state"], "description": s["description"],
                    "creator": {"login": s["creator"]}, "created_at": s["created_at"],
                    "id": s["id"], "target_url": None} for s in self.statuses]
            return gate.Response(200, {}, json.dumps(raw).encode())
        if url == f"{API}/repos/{REPO}/actions/runs/42/approvals":
            raw = [{"state": a["state"], "comment": "", "user": {"login": a["user"]},
                    "environments": [{"name": n} for n in a["environments"]]}
                   for a in self.approvals]
            return gate.Response(200, {}, json.dumps(raw).encode())
        if url == f"https://pypi.org/pypi/workflow-coordinator/{VERSION}/json":
            if self.published is None:
                return gate.Response(404, {}, b'{"message": "Not Found"}')
            raw = {"info": {"version": VERSION},
                   "urls": [{"filename": f["filename"], "digests": {"sha256": f["sha256"]}}
                            for f in self.published]}
            return gate.Response(200, {}, json.dumps(raw).encode())
        return gate.Response(404, {}, b"{}")


ENVIRON = {"GITHUB_SHA": SHA, "GITHUB_REPOSITORY": REPO, "GITHUB_RUN_ID": "42",
           "GITHUB_TOKEN": TOKEN, "WFC_RELEASE_STATUS_ACCOUNT": ACCOUNT}


def _main(argv, api, environ=None, clock=None):
    clock = clock or FakeClock()
    return gate.main(argv, environ=dict(ENVIRON if environ is None else environ), fetch=api,
                     sleep=clock.sleep, clock=clock)


def test_wait_passes_on_a_qualified_status_and_never_prints_the_token(tmp_path: Path, capsys):
    api = FakeApi()
    assert _main(["wait", "--dist", str(_dist(tmp_path)), "--version", VERSION], api) == 0
    out = capsys.readouterr()
    assert "gate: pass (qualified)" in out.out and WHEEL_SHA in out.out
    assert TOKEN not in out.out + out.err
    assert [headers.get("Authorization") for _, headers in api.calls] == [f"Bearer {TOKEN}"]


@pytest.mark.parametrize("statuses, row", [
    ([_status("failure", at=1)], "final_failure"),
    ([_status("success", OTHER, at=1, description=GOOD)], "foreign_writer"),
    ([_status("success", at=1, description=f"w={'0' * 64} s={SDIST_SHA}")], "digest_mismatch"),
])
def test_wait_fails_now_on_each_failing_row(tmp_path: Path, capsys, statuses, row):
    clock = FakeClock()
    assert _main(["wait", "--dist", str(_dist(tmp_path)), "--version", VERSION],
                 FakeApi(statuses=statuses), clock=clock) == 1
    assert f"gate: fail ({row})" in capsys.readouterr().out
    assert clock.sleeps == []


def test_wait_times_out_with_only_pending(tmp_path: Path, capsys):
    clock = FakeClock()
    assert _main(["wait", "--dist", str(_dist(tmp_path)), "--version", VERSION, "--interval",
                  "60", "--timeout", "600"], FakeApi(statuses=[_status("pending", at=1)]),
                 clock=clock) == 1
    assert "gate: fail (timeout)" in capsys.readouterr().out
    assert sum(clock.sleeps) == 600


@pytest.mark.parametrize("value", [None, ""])
def test_wait_with_the_account_variable_unset_fails_without_reading(tmp_path: Path, capsys, value):
    environ = dict(ENVIRON)
    if value is None:
        del environ["WFC_RELEASE_STATUS_ACCOUNT"]
    else:
        environ["WFC_RELEASE_STATUS_ACCOUNT"] = value
    api = FakeApi()
    assert _main(["wait", "--dist", str(_dist(tmp_path)), "--version", VERSION], api, environ) == 1
    assert "gate: fail (account_unset)" in capsys.readouterr().out
    assert api.calls == []


@pytest.mark.parametrize("change", [
    {"GITHUB_TOKEN": ""}, {"GITHUB_SHA": "abc"}, {"GITHUB_REPOSITORY": "no-slash"},
])
def test_wait_refuses_a_missing_or_malformed_setting(tmp_path: Path, capsys, change):
    api = FakeApi()
    assert _main(["wait", "--dist", str(_dist(tmp_path)), "--version", VERSION], api,
                 {**ENVIRON, **change}) == 1
    assert "gate: fail (configuration)" in capsys.readouterr().out
    assert api.calls == []


@pytest.mark.parametrize("extra", [["--interval", "5"], ["--interval", "901"],
                                   ["--timeout", "0"], ["--timeout", "21601"],
                                   ["--api-url", "http://api.example.invalid"]])
def test_wait_refuses_bounds_and_urls_it_does_not_accept(tmp_path: Path, capsys, extra):
    api = FakeApi()
    assert _main(["wait", "--dist", str(_dist(tmp_path)), "--version", VERSION, *extra], api) == 1
    assert "gate: fail (configuration)" in capsys.readouterr().out
    assert api.calls == []


def test_wait_refuses_a_changed_dist_before_reading(tmp_path: Path, capsys):
    dist = _dist(tmp_path)
    (dist / SDIST).write_bytes(b"other")
    api = FakeApi()
    assert _main(["wait", "--dist", str(dist), "--version", VERSION], api) == 1
    assert "SHA256SUMS" in capsys.readouterr().out and api.calls == []


def test_the_statuses_are_read_across_pages_and_a_runaway_listing_is_unreadable():
    pages = {f"{API}/repos/{REPO}/commits/{SHA}/statuses?per_page=100": (
        [_status("pending", at=1)], f"<{API}/page2>; rel=\"next\""),
        f"{API}/page2": ([_status("success", at=2, description=GOOD)], "")}

    def fetch(url, headers):
        statuses, link = pages[url]
        raw = [{**s, "creator": {"login": s["creator"]}} for s in statuses]
        return gate.Response(200, {"link": link}, json.dumps(raw).encode())

    fact = gate.Reader(fetch, repository=REPO, token=TOKEN).statuses(SHA)
    assert fact.ok and [s["state"] for s in fact.value] == ["pending", "success"]

    def endless(url, headers):
        return gate.Response(200, {"link": f"<{API}/again>; rel=\"next\""}, b"[]")

    assert not gate.Reader(endless, repository=REPO, token=TOKEN).statuses(SHA).ok


def test_the_token_goes_to_the_api_host_only():
    seen = []

    def fetch(url, headers):
        seen.append((url, headers))
        return gate.Response(404, {}, b"{}")

    reader = gate.Reader(fetch, repository=REPO, token=TOKEN)
    assert reader.pypi_files("https://pypi.org/pypi", "workflow-coordinator", VERSION).value == []
    reader.approvals("42")
    assert "Authorization" not in seen[0][1] and seen[1][1]["Authorization"] == f"Bearer {TOKEN}"


def test_a_transport_failure_never_shows_the_token():
    def fetch(url, headers):
        raise gate.FetchError(f"connection reset while sending {headers['Authorization']}")

    fact = gate.Reader(fetch, repository=REPO, token=TOKEN).statuses(SHA)
    assert not fact.ok and TOKEN not in fact.detail


def _before(tmp_path: Path, api, *extra, environ=None):
    dist = _dist(tmp_path)
    upload, output = tmp_path / "upload", tmp_path / "github-output"
    code = _main(["check-before-upload", "--dist", str(dist), "--version", VERSION,
                  "--upload-dir", str(upload), "--output", str(output), *extra], api, environ)
    return code, dist, upload, output


def test_check_before_upload_stages_the_upload_set_and_leaves_dist_unchanged(tmp_path: Path,
                                                                             capsys):
    code, dist, upload, output = _before(
        tmp_path, FakeApi(published=[{"filename": WHEEL, "sha256": WHEEL_SHA}]))
    assert code == 0, capsys.readouterr().out
    assert sorted(p.name for p in upload.iterdir()) == [SDIST]
    assert (upload / SDIST).read_bytes() == SDIST_BYTES
    assert sorted(p.name for p in dist.iterdir()) == sorted([WHEEL, SDIST, gate.CHECKSUMS])
    assert output.read_text(encoding="utf-8") == "upload=true\n"


def test_check_before_upload_with_everything_on_pypi_uploads_nothing(tmp_path: Path, capsys):
    published = [{"filename": WHEEL, "sha256": WHEEL_SHA}, {"filename": SDIST, "sha256": SDIST_SHA}]
    code, _, upload, output = _before(tmp_path, FakeApi(published=published))
    assert code == 0
    assert list(upload.iterdir()) == [] and output.read_text(encoding="utf-8") == "upload=false\n"
    assert "nothing_to_upload" in capsys.readouterr().out


@pytest.mark.parametrize("api, row", [
    (FakeApi(approvals=[]), "approval_absent"),
    (FakeApi(statuses=QUALIFIED + [_status("failure", at=3)]), "final_failure"),
    (FakeApi(published=[{"filename": WHEEL, "sha256": "0" * 64}]), "pypi_different_file"),
])
def test_check_before_upload_refuses_and_stages_nothing(tmp_path: Path, capsys, api, row):
    code, _, upload, output = _before(tmp_path, api)
    assert code == 1 and f"gate: fail ({row})" in capsys.readouterr().out
    assert not upload.exists() and not output.exists()


def test_check_before_upload_refuses_an_unreadable_source_and_a_used_upload_dir(tmp_path: Path,
                                                                               capsys):
    class Broken(FakeApi):
        def __call__(self, url, headers):
            if "approvals" in url:
                return gate.Response(500, {}, b"")
            return super().__call__(url, headers)

    code, *_ = _before(tmp_path / "a", Broken())
    assert code == 1 and "gate: fail (unreadable)" in capsys.readouterr().out
    used = tmp_path / "b"
    used.mkdir()
    (used / "upload").mkdir()
    (used / "upload" / "old.whl").write_bytes(b"x")
    code, *_ = _before(used, FakeApi())
    assert code == 1 and "gate: fail (upload_set)" in capsys.readouterr().out
    missing_run = {k: v for k, v in ENVIRON.items() if k != "GITHUB_RUN_ID"}
    code, *_ = _before(tmp_path / "c", FakeApi(), environ=missing_run)
    assert code == 1 and "gate: fail (configuration)" in capsys.readouterr().out


def test_the_gate_uses_the_standard_library_only_and_only_reads():
    source = GATE_SOURCE.read_text(encoding="utf-8")
    modules = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            modules.add(node.module.split(".")[0])
    assert modules - {"__future__"} <= set(sys.stdlib_module_names), modules
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert f'"{method}"' not in source
    assert 'method="GET"' in source


def test_the_gate_usage_text_names_both_subcommands_and_the_table(capsys):
    with pytest.raises(SystemExit) as caught:
        gate.main(["--help"], environ={})
    assert caught.value.code == 0
    out = " ".join(capsys.readouterr().out.split())
    for word in ("wait", "check-before-upload", "account_unset", "final_failure", "foreign_writer",
                 "qualified", "digest_mismatch", "waiting", "timeout", "never printed"):
        assert word in out, word


# -------------------------------------------------- the seam to the other tools

def test_both_sides_and_the_inspector_share_the_context_description_and_repository():
    facts = _load("wfc_release_facts_for_gate_test", ROOT / "scripts" / "wfc_release_facts.py")
    state = _load("wfc_release_state_for_gate_test", ROOT / "scripts" / "wfc_release_state.py")
    assert gate.STATUS_CONTEXT == facts.STATUS_CONTEXT
    assert q1.DEFAULT_GITHUB_REPOSITORY == facts.DEFAULT_REPOSITORY
    match = state.STATUS_DESCRIPTION.fullmatch(gate.success_description(DIGESTS))
    assert match is not None and (match[1], match[2]) == (WHEEL_SHA, SDIST_SHA)


# ---------------------------------------------------------- post-status (q1)

@pytest.fixture(autouse=True)
def throwaway_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home with a Git identity, so the tool's own commits never depend on the host's."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Gate Test\n\temail = gate-test@example.invalid\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    return home


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repository), *args], capture_output=True, text=True,
                          check=True).stdout.strip()


def _q1_root(tmp_path: Path) -> Path:
    root = tmp_path / "q1-root"
    (root / q1.FILES_DIR).mkdir(parents=True)
    (root / q1.FILES_DIR / WHEEL).write_bytes(WHEEL_BYTES)
    (root / q1.FILES_DIR / SDIST).write_bytes(SDIST_BYTES)
    data = {
        "schema_version": 1, "version": VERSION, "tag": f"v{VERSION}", "tagged_commit": SHA,
        "status": "q1_launched", "resources": [],
        "files": {"wheel": {"filename": WHEEL, "sha256": WHEEL_SHA, "url": "https://f.invalid/w"},
                  "sdist": {"filename": SDIST, "sha256": SDIST_SHA, "url": "https://f.invalid/s"}},
        "variants": {"A": {}, "B": {}},
    }
    (root / q1.MANIFEST_NAME).write_text(q1.canonical_json(data), encoding="utf-8")
    return root


def _record(verdict: str = "passed", **change) -> dict:
    runs = {key: {"verdict": verdict, "run_id": f"RUN-{key.lower() * 8}"} for key in ("A", "B")}
    record = {"schema_version": 1, "kind": q1.RECORD_KIND, "version": VERSION,
              "tag": f"v{VERSION}", "tagged_commit": SHA, "tag_run_id": "42",
              "artifacts": {"wheel": {"filename": WHEEL, "sha256": WHEEL_SHA, "url": None},
                            "sdist": {"filename": SDIST, "sha256": SDIST_SHA, "url": None}},
              "runs": runs, "verdict": verdict, "limitation": q1.LIMITATION}
    record.update(change)
    return record


def _release_repository(tmp_path: Path, record: dict | None) -> Path:
    repository = tmp_path / "release-evidence"
    repository.mkdir()
    _git(repository, "init", "-q", "-b", "main")
    (repository / q1.RELEASE_EVIDENCE_MARKER).write_text(q1.RELEASE_EVIDENCE_MARKER_TEXT,
                                                        encoding="utf-8")
    _git(repository, "add", "-A")
    _git(repository, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init")
    if record is not None:
        q1.write_record(repository, record, q1.canonical_json(record))
    return repository


class FakeGitHub:
    """The statuses endpoints of one commit: GET lists, POST creates as ``login``."""

    def __init__(self, statuses=(), *, login: str = ACCOUNT, post_status: int = 201,
                 get_status: int = 200):
        self.statuses = [dict(s) for s in statuses]
        self.login = login
        self.post_status = post_status
        self.get_status = get_status
        self.calls: list[tuple[str, str, dict, bytes | None]] = []

    def __call__(self, method: str, url: str, headers: dict, body: bytes | None = None):
        self.calls.append((method, url, dict(headers), body))
        if method == "GET" and url == f"{API}/repos/{REPO}/commits/{SHA}/statuses?per_page=100":
            raw = [{**s, "creator": {"login": s["creator"]}} for s in reversed(self.statuses)]
            return self.get_status, {}, json.dumps(raw).encode()
        if method == "POST" and url == f"{API}/repos/{REPO}/statuses/{SHA}":
            if self.post_status != 201:
                return self.post_status, {}, json.dumps(
                    {"message": f"Bad credentials for {headers.get('Authorization')}"}).encode()
            posted = json.loads(body)
            status = {**posted, "creator": self.login, "id": 2000 + len(self.statuses),
                      "created_at": f"2026-12-18T11:{len(self.statuses):02d}:00Z"}
            self.statuses.append(status)
            return 201, {}, json.dumps({**status, "creator": {"login": self.login}}).encode()
        return 404, {}, b"{}"

    @property
    def posts(self) -> list[dict]:
        return [json.loads(body) for method, _, _, body in self.calls if method == "POST"]


def _post(root: Path, github: FakeGitHub, state: str, *extra: str, token: str | None = TOKEN):
    environ = {"PATH": "/usr/bin:/bin"}
    if token is not None:
        environ[q1.DEFAULT_STATUS_TOKEN_ENV] = token
    argv = ["post-status", "--root", str(root), "--state", state, "--status-account", ACCOUNT,
            "--github-repo", REPO, *extra]
    return q1.main(argv, q1.Context(request=github, environ=environ))


def test_post_status_posts_success_for_a_committed_passed_record_of_equal_digests(
    tmp_path: Path, capsys,
):
    root, repository = _q1_root(tmp_path), _release_repository(tmp_path, _record())
    github = FakeGitHub([_status("pending", at=1, description=f"Q1 running for {VERSION}")])
    assert _post(root, github, "success", "--release-evidence-repository", str(repository)) == 0
    out = capsys.readouterr()
    assert github.posts == [{"context": "wfc/release-qualification", "description": GOOD,
                             "state": "success",
                             "target_url": "https://test.pypi.org/project/workflow-coordinator/"
                                           f"{VERSION}/"}]
    post = [call for call in github.calls if call[0] == "POST"][0]
    assert post[2]["Authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in out.out + out.err and "posted `success`" in out.out
    # what the publisher posted is what the gate passes
    assert gate.gate_decision(ACCOUNT, github.statuses, DIGESTS).outcome == "pass"
    # and posting again changes nothing
    assert _post(root, github, "success", "--release-evidence-repository", str(repository)) == 0
    assert len(github.posts) == 1 and "nothing to post" in capsys.readouterr().out


@pytest.mark.parametrize("record, code", [
    (None, "record_not_committed"),
    (_record("failed"), "record_not_passed"),
    (_record("not_run"), "record_not_passed"),
    (_record(runs={"A": {"verdict": "passed"}, "B": {"verdict": "failed"}}), "record_not_passed"),
    (_record(runs={"A": {"verdict": "passed"}}), "record_not_passed"),
    (_record(artifacts={"wheel": {"sha256": "0" * 64}, "sdist": {"sha256": SDIST_SHA}}),
     "record_digest_mismatch"),
    (_record(tagged_commit="d" * 40), "record_mismatch"),
    (_record(kind="something-else"), "record_invalid"),
])
def test_post_status_refuses_success_without_a_committed_passed_record_of_equal_digests(
    tmp_path: Path, capsys, record, code,
):
    root, repository = _q1_root(tmp_path), _release_repository(tmp_path, record)
    github = FakeGitHub()
    assert _post(root, github, "success", "--release-evidence-repository", str(repository)) == 1
    assert f"refused ({code})" in capsys.readouterr().err
    assert github.calls == []


def test_post_status_refuses_an_uncommitted_record_and_files_that_are_not_the_qualified_ones(
    tmp_path: Path, capsys,
):
    root, repository = _q1_root(tmp_path), _release_repository(tmp_path, _record())
    path = repository / q1.RECORD_DIR / f"v{VERSION}" / q1.RECORD_NAME
    path.write_text(path.read_text(encoding="utf-8").replace("passed", "failed"), encoding="utf-8")
    github = FakeGitHub()
    assert _post(root, github, "success", "--release-evidence-repository", str(repository)) == 1
    assert "refused (record_not_committed)" in capsys.readouterr().err
    _git(repository, "checkout", "--", ".")
    (root / q1.FILES_DIR / WHEEL).write_bytes(b"another build")
    assert _post(root, github, "success", "--release-evidence-repository", str(repository)) == 1
    assert "refused (digest_mismatch)" in capsys.readouterr().err
    (root / q1.FILES_DIR / WHEEL).write_bytes(WHEEL_BYTES)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    _git(foreign, "init", "-q")
    assert _post(root, github, "success", "--release-evidence-repository", str(foreign)) == 1
    assert "refused (release_repository_foreign)" in capsys.readouterr().err
    assert _post(root, github, "success") == 1
    assert "refused (record_not_committed)" in capsys.readouterr().err
    assert github.calls == []


@pytest.mark.parametrize("final, creator", [("failure", ACCOUNT), ("error", ACCOUNT),
                                            ("failure", OTHER)])
def test_post_status_never_posts_success_or_pending_after_a_failure(tmp_path: Path, capsys,
                                                                    final, creator):
    root, repository = _q1_root(tmp_path), _release_repository(tmp_path, _record())
    github = FakeGitHub([_status("pending", at=1), _status(final, creator, at=2)])
    assert _post(root, github, "success", "--release-evidence-repository", str(repository)) == 1
    assert "refused (status_final)" in capsys.readouterr().err
    assert _post(root, github, "pending") == 1
    assert "refused (status_final)" in capsys.readouterr().err
    assert github.posts == []


def test_post_status_never_posts_a_second_success_or_a_pending_after_one(tmp_path: Path, capsys):
    root, repository = _q1_root(tmp_path), _release_repository(tmp_path, _record())
    other = f"w={'0' * 64} s={SDIST_SHA}"
    github = FakeGitHub([_status("success", at=1, description=other)])
    assert _post(root, github, "success", "--release-evidence-repository", str(repository)) == 1
    assert "refused (status_conflict)" in capsys.readouterr().err
    github = FakeGitHub([_status("success", at=1, description=GOOD),
                         _status("pending", OTHER, at=2)])
    assert _post(root, github, "success", "--release-evidence-repository", str(repository)) == 1
    assert "refused (status_conflict)" in capsys.readouterr().err
    assert _post(root, github, "pending") == 1
    assert "refused (status_conflict)" in capsys.readouterr().err
    assert github.posts == []


def test_post_status_pending_is_posted_once(tmp_path: Path, capsys):
    root = _q1_root(tmp_path)
    github = FakeGitHub()
    assert _post(root, github, "pending") == 0
    assert _post(root, github, "pending") == 0
    assert [p["state"] for p in github.posts] == ["pending"]
    assert github.posts[0]["description"] == f"Q1 running for {VERSION}"
    assert "nothing to post" in capsys.readouterr().out
    assert gate.gate_decision(ACCOUNT, github.statuses, DIGESTS).outcome == "wait"


def test_post_status_failure_needs_the_recorded_abandonment_and_is_final(tmp_path: Path, capsys):
    root = _q1_root(tmp_path)
    github = FakeGitHub([_status("pending", at=1)])
    assert _post(root, github, "failure") == 1
    assert "refused (abandonment_not_confirmed)" in capsys.readouterr().err
    assert github.calls == []
    assert _post(root, github, "failure", "--abandoned") == 0
    assert _post(root, github, "failure", "--abandoned") == 0
    assert [p["state"] for p in github.posts] == ["failure"]
    assert len(github.posts[0]["description"]) <= 140
    assert gate.gate_decision(ACCOUNT, github.statuses, DIGESTS).row == "final_failure"


def test_post_status_dry_run_prints_the_call_and_posts_nothing(tmp_path: Path, capsys):
    root, repository = _q1_root(tmp_path), _release_repository(tmp_path, _record())
    github = FakeGitHub()
    assert _post(root, github, "success", "--release-evidence-repository", str(repository),
                 "--dry-run") == 0
    out = capsys.readouterr()
    assert f"would POST {API}/repos/{REPO}/statuses/{SHA}" in out.out and GOOD in out.out
    assert TOKEN not in out.out + out.err and "is set" in out.out
    assert github.posts == []
    assert _post(root, github, "pending", "--dry-run", token=None) == 0
    assert "is not set" in capsys.readouterr().out and github.posts == []


def test_post_status_refuses_without_a_token_or_on_unread_statuses(tmp_path: Path, capsys):
    root = _q1_root(tmp_path)
    github = FakeGitHub()
    assert _post(root, github, "pending", token=None) == 1
    assert "refused (token_missing)" in capsys.readouterr().err and github.calls == []
    github = FakeGitHub(get_status=500)
    assert _post(root, github, "pending") == 1
    assert "refused (statuses_unreadable)" in capsys.readouterr().err and github.posts == []


def test_post_status_reports_a_refused_post_and_a_foreign_creator_without_the_token(
    tmp_path: Path, capsys,
):
    root = _q1_root(tmp_path)
    assert _post(root, FakeGitHub(post_status=401), "pending") == 1
    err = capsys.readouterr().err
    assert "refused (status_post_failed)" in err and "HTTP 401" in err and TOKEN not in err
    assert _post(root, FakeGitHub(login=OTHER), "pending") == 1
    err = capsys.readouterr().err
    assert "refused (status_creator_mismatch)" in err and OTHER in err


def test_post_status_refuses_a_bad_account_repository_or_api_url(tmp_path: Path, capsys):
    root = _q1_root(tmp_path)
    github = FakeGitHub()
    for extra, code in ((["--github-repo", "nope"], "github_repo_invalid"),
                        (["--api-url", "http://api.example.invalid"], "url_not_allowed")):
        assert _post(root, github, "pending", *extra) == 1
        assert f"refused ({code})" in capsys.readouterr().err
    argv = ["post-status", "--root", str(root), "--state", "pending", "--status-account", "",
            "--github-repo", REPO]
    assert q1.main(argv, q1.Context(request=github, environ={TOKEN: TOKEN})) == 1
    assert "refused (status_account_invalid)" in capsys.readouterr().err
    assert github.calls == []


def test_the_default_request_reaches_only_https_or_loopback_http():
    with pytest.raises(q1.Refusal) as caught:
        q1.default_request("POST", "http://api.example.invalid/x", {}, b"{}")
    assert caught.value.code == "url_not_allowed"
