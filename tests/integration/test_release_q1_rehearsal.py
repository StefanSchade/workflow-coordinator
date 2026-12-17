"""RPS-WI-03: an offline end-to-end rehearsal of ``launch``, ``verify`` and ``record``.

``scripts/wfc_release_q1.py`` prepares two real consumers from a fixture index
(as tests/unit/test_release_q1_prepare.py does), runs them with the real ``wfc``
of this checkout (through a small ``venv/bin/wfc`` wrapper that only overrides
``--version --json``), and verifies the real archives with ``wfc report --json``.
The provider is the demo kit's scripted provider
(examples/consumer-demo/scripted_provider.py), reached through one wrapper
executable that picks the scenario of the checkout it is started in, so no
provider and no network is ever called. Both variants name the ``codex_cli``
adapter and the model ``rehearsal-no-model`` in a profile written by the test:
the scripted provider speaks the Codex transport only.

The scenarios are the plan's: two accepted Runs (``passed``), a refused probe,
a scope stop and a non-accepting review (each ``not_run`` or ``failed``, never
``passed``), and the four tampered archives or checkouts the verifier must fail.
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
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WFC_ENTRY = ROOT / "tests" / "fixtures" / "bp9" / "wfc_entry.py"
TOOL_SOURCE = ROOT / "scripts" / "wfc_release_q1.py"
PROFILE_SOURCE = ROOT / "scripts" / "wfc_release_q1_profile.yaml"
SCRIPTED_PROVIDER = ROOT / "examples" / "consumer-demo" / "scripted_provider.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


q1 = _load("wfc_release_q1_rehearsal_under_test", TOOL_SOURCE)

VERSION = "0.1.0b7"
INDEX_BASE = "https://index.invalid/pypi"
MODEL = "rehearsal-no-model"


# ------------------------------------------------------------------ the world

@pytest.fixture
def throwaway_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Q1 Rehearsal\n\temail = q1-rehearsal@example.invalid\n", encoding="utf-8"
    )
    monkeypatch.setenv("HOME", str(home))
    for name in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)
    return home


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _release_repository(tmp_path: Path) -> tuple[Path, str]:
    """A tagged repository whose package tree the fake ``wfc`` identity is computed from."""
    repository = tmp_path / "release-repo"
    package = repository / "src" / "workflow_coordinator"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "a.py").write_text("a = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repository)], check=True,
                   capture_output=True)
    _git(repository, "add", "-f", "-A")
    _git(repository, "commit", "-q", "-m", "release")
    _git(repository, "tag", "-a", f"v{VERSION}", "-m", f"release {VERSION}")
    digest = hashlib.sha256()
    for path in sorted(package.rglob("*")):
        name = path.relative_to(package).as_posix().encode("utf-8")
        data = path.read_bytes()
        digest.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
    return repository, digest.hexdigest()


def _wheel_bytes() -> bytes:
    buffer = io.BytesIO()
    dist_info = f"workflow_coordinator-{VERSION}.dist-info"
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{dist_info}/METADATA", f"Metadata-Version: 2.1\nName: x\nVersion: {VERSION}\n")
        archive.writestr(f"{dist_info}/WHEEL", "Wheel-Version: 1.0\n")
    return buffer.getvalue()


class FakeIndex:
    def __init__(self):
        self.responses: dict[str, bytes] = {}
        wheel, sdist = _wheel_bytes(), b"sdist bytes"
        urls = []
        for name, data, kind in (
            (f"workflow_coordinator-{VERSION}-py3-none-any.whl", wheel, "bdist_wheel"),
            (f"workflow_coordinator-{VERSION}.tar.gz", sdist, "sdist"),
        ):
            url = f"https://files.invalid/{name}"
            self.responses[url] = data
            urls.append({"filename": name, "packagetype": kind, "url": url,
                         "digests": {"sha256": hashlib.sha256(data).hexdigest()}})
        self.responses[f"{INDEX_BASE}/workflow-coordinator/{VERSION}/json"] = json.dumps(
            {"info": {"version": VERSION}, "urls": urls}).encode("utf-8")

    def fetch(self, url: str, limit: int) -> bytes:
        if url not in self.responses:
            raise q1.Refusal("fetch_failed", f"unexpected URL {url}")
        return self.responses[url]


def _write_venv_wfc(bin_dir: Path, identity: dict) -> None:
    """``venv/bin/wfc``: the identity is the fixture's; everything else is the real entry."""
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
        encoding="utf-8",
    )
    script.chmod(0o755)


class FakeRunner:
    """Stands in for the venv and pip steps; every other command really runs."""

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
                _write_venv_wfc(Path(argv[0]).parent, self.identity)
            return q1.Result(0, "", "")
        return q1.default_run(argv, cwd=cwd, env=env, timeout=timeout, input_text=input_text)


def _profile(tmp_path: Path) -> Path:
    """The committed profile with the scripted provider's one adapter and model."""
    data = yaml.safe_load(PROFILE_SOURCE.read_text(encoding="utf-8"))
    for variant in data["variants"].values():
        variant["adapter"] = "codex_cli"
        variant["worker"] = {"model": MODEL, "reasoning": "medium"}
        variant["reviewer"] = {"model": MODEL, "reasoning": "medium"}
    path = tmp_path / "rehearsal-profile.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def _result(disposition: str, route: str, summary: str, **extra) -> dict:
    result = {"schema_version": 1, "disposition": disposition, "requested_route": route,
              "scope_changed": False, "requires_human": False, "escalation": None,
              "findings": [], "claimed_commits": [], "evidence_refs": [], "summary": summary,
              "commit_intent": None}
    result.update(extra)
    return result


def _intent(path: str, description: str) -> dict:
    return {"paths": [path], "type": "docs", "description": description}


def _blocked(question: str) -> dict:
    return _result("blocked", "accept", "stopped for a human decision", requires_human=True,
                   escalation={"kind": "scope", "question": question})


def _scenario(mode: str, variant: dict) -> list[dict]:
    """The scripted steps of one Q1 Run: ``accepted``, ``scope_stop`` or ``not_accepting``."""
    target, title = variant["target"], variant["title"]
    broad = variant["review_artifacts"]["broad_review"]
    implement = {
        "expect_phase": "implement",
        "write": {target: f"{title}\n\nCreated by a WFC consumer smoke qualification run.\n"},
        "result": _result("completed", "broad_review", "created the smoke page",
                          commit_intent=_intent(target, "add the smoke page")),
    }
    if mode == "scope_stop":
        return [{"expect_phase": "implement", "result": _blocked("the task needs another file")}]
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
        "result": _result("changes_required", "correction", "a blocking defect", findings=[finding],
                          commit_intent=_intent(broad, "record the broad review")),
    }, {"expect_phase": "correct", "result": _blocked("the correction needs a human")}]


def _provider(tmp_path: Path, scripts: dict[str, Path]) -> Path:
    """One executable for both variants: the script is chosen by the checkout it runs in."""
    mapping = tmp_path / "provider-scripts.json"
    mapping.write_text(json.dumps({name: str(path) for name, path in scripts.items()}),
                       encoding="utf-8")
    wrapper = tmp_path / "scripted-codex"
    wrapper.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "arguments = sys.argv[1:]\n"
        "checkout = Path(arguments[arguments.index('--cd') + 1]).name\n"
        f"scripts = json.load(open({str(mapping)!r}))\n"
        "os.environ['WFC_DEMO_SCRIPT'] = scripts[checkout]\n"
        f"os.execv(sys.executable, [sys.executable, {str(SCRIPTED_PROVIDER)!r}, *arguments])\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return wrapper


def _world(tmp_path: Path, capsys, modes: dict[str, str]):
    """A prepared Q1 root whose two checkouts play the scenarios of ``modes``."""
    repository, tree = _release_repository(tmp_path)
    index = FakeIndex()
    identity = {"version": VERSION, "source_commit": None, "implementation_tree_sha256": tree,
                "resources": {}}
    ctx = q1.Context(run=FakeRunner(identity), fetch=index.fetch,
                     verify_bundle=lambda bundle, profile_id: None)
    root, evidence = tmp_path / "q1-root", tmp_path / "q1-evidence"
    code = q1.main(["prepare", "--profile", str(_profile(tmp_path)), "--version", VERSION,
                    "--root", str(root), "--evidence-repository", str(evidence),
                    "--repository", str(repository), "--index-url", INDEX_BASE], ctx)
    assert code == 0, capsys.readouterr().err
    manifest = json.loads((root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    scripts = {}
    for key, mode in modes.items():
        variant = manifest["variants"][key]
        script = tmp_path / f"scenario-{key}.json"
        script.write_text(json.dumps({"steps": _scenario(mode, variant)}), encoding="utf-8")
        scripts[Path(variant["checkout"]).name] = script
    capsys.readouterr()
    return types.SimpleNamespace(
        root=root, evidence=evidence, ctx=ctx, manifest=manifest, provider=_provider(tmp_path, scripts),
        release=tmp_path / "release-evidence",
    )


def _arguments(world, command: str, *extra: str) -> list[str]:
    arguments = [command, "--root", str(world.root)]
    if command in ("launch", "run"):
        arguments += ["--codex", str(world.provider), "--hop-timeout-seconds", "120"]
    if command in ("record", "run"):
        arguments += ["--release-evidence-repository", str(world.release)]
    return arguments + list(extra)


def _data(world) -> dict:
    return json.loads((world.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))


def _record(world) -> tuple[Path, dict]:
    path = world.release / q1.RECORD_DIR / f"v{VERSION}" / q1.RECORD_NAME
    return path, json.loads(path.read_text(encoding="utf-8"))


def _snapshot(*roots: Path) -> dict[str, str]:
    found = {}
    for root in roots:
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink():
                found[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def _verify(world, capsys) -> tuple[int, dict]:
    code = q1.main(_arguments(world, "verify", "--json"), world.ctx)
    out = capsys.readouterr().out
    return code, json.loads(out)


def _failed_ids(report: dict, key: str) -> set[str]:
    return {item["id"] for item in report["runs"][key]["checks"] if not item["ok"]}


# ----------------------------------------------------------------- scenarios

def test_two_accepted_runs_pass_and_the_record_is_deterministic_and_path_free(
    tmp_path: Path, throwaway_home: Path, capsys: pytest.CaptureFixture[str],
):
    world = _world(tmp_path, capsys, {"A": "accepted", "B": "accepted"})
    code = q1.main(_arguments(world, "run", "--tag-run-id", "4242"), world.ctx)
    output = capsys.readouterr()
    assert code == 0, output.out + output.err
    assert "RESULT: passed" in output.out

    data = _data(world)
    assert data["status"] == "q1_launched"
    assert list(data["runs"]) == ["A", "B"]
    for key in ("A", "B"):
        run = data["runs"][key]
        assert run["exit_code"] == 0 and run["state"] == "finished"
        assert re.fullmatch(r"RUN-[0-9a-f]+", run["run_id"])
        assert re.fullmatch(r"[0-9a-f]{64}", run["commission_digest"])
        assert re.fullmatch(r"[0-9a-f]{64}", run["envelope_digest"])
        assert (world.root / run["log"]).is_file()
    listed = {entry["path"] for entry in data["resources"]}
    assert "logs" in listed and {"logs/q1a.log", "logs/q1b.log"} <= listed
    assert any(entry["kind"] == "release_evidence_repository" and entry["persistent"]
               for entry in data["resources"])

    # the verifier on the real archives and the real `wfc report --json`
    code, report = _verify(world, capsys)
    assert code == 0 and report["verdict"] == "passed"
    for key in ("A", "B"):
        assert report["runs"][key]["verdict"] == "passed"
        assert all(item["ok"] for item in report["runs"][key]["checks"])
        assert {"1a", "2", "3", "4", "5", "6", "6e", "6g"} <= {
            item["id"] for item in report["runs"][key]["checks"]}

    # the record: canonical JSON, committed in the release evidence repository
    path, record = _record(world)
    text = path.read_text(encoding="utf-8")
    assert text == q1.canonical_json(record)
    assert record["verdict"] == "passed" and record["tag"] == f"v{VERSION}"
    assert record["tag_run_id"] == "4242" and record["limitation"] == q1.LIMITATION
    assert record["tagged_commit"] == data["tagged_commit"]
    assert record["artifacts"]["wheel"]["sha256"] == data["files"]["wheel"]["sha256"]
    assert record["artifacts"]["sdist"]["url"] == data["files"]["sdist"]["url"]
    for key in ("A", "B"):
        entry = record["runs"][key]
        assert entry["verdict"] == "passed" and entry["run_id"] == data["runs"][key]["run_id"]
        assert entry["archive"].startswith("archive/") and re.fullmatch(r"[0-9a-f]{40}", entry["archive_commit"])
        assert entry["commission_digest"] == data["runs"][key]["commission_digest"]
        assert entry["envelope_digest"] == data["runs"][key]["envelope_digest"]
        assert entry["adapter"] == "codex_cli" and entry["worker"]["model"] == MODEL
    for forbidden in (str(tmp_path), str(throwaway_home), "/home/", "/tmp/"):
        assert forbidden not in text
    assert q1._RECORD_ABSOLUTE_PATH.search(text) is None
    assert _git(world.release, "status", "--porcelain") == ""
    commits = _git(world.release, "log", "--format=%s").splitlines()
    assert commits == [f"chore(qualification): record Q1 passed for v{VERSION}",
                       "chore(release-evidence): initialize the repository"]

    # writing it again from the same facts changes nothing: same bytes, no new commit
    before = text
    assert q1.main(_arguments(world, "record", "--tag-run-id", "4242"), world.ctx) == 0
    assert "unchanged" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == before
    assert _git(world.release, "log", "--format=%s").splitlines() == commits

    # other facts never overwrite the committed record
    assert q1.main(_arguments(world, "record", "--tag-run-id", "4243"), world.ctx) == 1
    assert "refused (record_conflict)" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == before

    # `verify` writes nothing: neither a checkout, nor the Evidence repository, nor the root
    snapshot = _snapshot(world.root, world.evidence, world.release)
    assert _verify(world, capsys)[0] == 0
    assert _snapshot(world.root, world.evidence, world.release) == snapshot

    # a launched root is never launched again
    assert q1.main(_arguments(world, "launch"), world.ctx) == 1
    assert "refused (launch_repeated)" in capsys.readouterr().err


def test_the_verifier_fails_each_tampered_run_and_names_the_check(
    tmp_path: Path, throwaway_home: Path, capsys: pytest.CaptureFixture[str],
):
    world = _world(tmp_path, capsys, {"A": "accepted", "B": "accepted"})
    assert q1.main(_arguments(world, "run"), world.ctx) == 0
    capsys.readouterr()
    variant = _data(world)["variants"]["A"]
    checkout = world.root / variant["checkout"]
    target = checkout / variant["target"]
    good_head = _git(checkout, "rev-parse", "HEAD")

    def commit_all(message: str) -> None:
        _git(checkout, "add", "-A")
        _git(checkout, "commit", "-q", "-m", message)

    def restore() -> None:
        _git(checkout, "reset", "-q", "--hard", good_head)

    # a file outside the scope
    (checkout / "stray.txt").write_text("outside the scope\n", encoding="utf-8")
    commit_all("stray")
    code, report = _verify(world, capsys)
    assert code == 3 and report["runs"]["A"]["verdict"] == "failed"
    assert {"5", "6h"} <= _failed_ids(report, "A") and report["runs"]["B"]["verdict"] == "passed"
    restore()

    # a wrong first line
    target.write_text("= Another title\n\nCreated.\n", encoding="utf-8")
    commit_all("retitle")
    assert "3" in _failed_ids(_verify(world, capsys)[1], "A")
    restore()

    # a symlink in place of the target
    target.unlink()
    target.symlink_to("/etc/hostname")
    commit_all("symlink")
    failed = _failed_ids(_verify(world, capsys)[1], "A")
    assert {"2", "2b", "3"} <= failed
    restore()

    # an absent archive
    archive = world.evidence / "archive"
    moved = world.evidence / "archive-moved"
    archive.rename(moved)
    code, report = _verify(world, capsys)
    assert code == 3 and report["runs"]["A"]["verdict"] == "failed"
    assert "6" in _failed_ids(report, "A") and report["runs"]["B"]["verdict"] == "failed"
    moved.rename(archive)

    # and the untampered root passes again
    code, report = _verify(world, capsys)
    assert code == 0 and report["verdict"] == "passed"


def _outcome(world, capsys, expected_code: int) -> dict:
    code = q1.main(_arguments(world, "run"), world.ctx)
    output = capsys.readouterr()
    assert code == expected_code, output.out + output.err
    return _record(world)[1]


def test_a_refused_probe_is_not_run_and_never_passed(
    tmp_path: Path, throwaway_home: Path, capsys: pytest.CaptureFixture[str],
):
    world = _world(tmp_path, capsys, {"A": "accepted", "B": "accepted"})
    variant = world.manifest["variants"]["A"]
    checkout = world.root / variant["checkout"]
    # a committed target with the wrong first line: the baseline probe of the task check fails
    (checkout / variant["target"]).parent.mkdir(parents=True, exist_ok=True)
    (checkout / variant["target"]).write_text("= Not the title\n", encoding="utf-8")
    _git(checkout, "add", "-A")
    _git(checkout, "commit", "-q", "-m", "a bad target")
    record = _outcome(world, capsys, 3)
    assert record["runs"]["A"]["verdict"] == "not_run"
    assert record["runs"]["A"]["exit_code"] == 23 and record["runs"]["A"]["archive"] is None
    assert record["runs"]["B"]["verdict"] == "passed"  # both are always launched, reported separately
    assert record["verdict"] == "not_run"


def test_a_scope_stop_is_failed_and_never_passed(
    tmp_path: Path, throwaway_home: Path, capsys: pytest.CaptureFixture[str],
):
    world = _world(tmp_path, capsys, {"A": "accepted", "B": "scope_stop"})
    record = _outcome(world, capsys, 3)
    assert record["runs"]["A"]["verdict"] == "passed"
    assert record["runs"]["B"]["verdict"] == "failed" and record["runs"]["B"]["exit_code"] == 10
    assert record["verdict"] == "failed"


def test_a_non_accepting_review_is_failed_and_never_passed(
    tmp_path: Path, throwaway_home: Path, capsys: pytest.CaptureFixture[str],
):
    world = _world(tmp_path, capsys, {"A": "not_accepting", "B": "accepted"})
    record = _outcome(world, capsys, 3)
    assert record["runs"]["A"]["verdict"] == "failed"
    assert "6e" in {c["id"] for c in record["runs"]["A"]["checks"] if not c["ok"]}
    assert record["runs"]["B"]["verdict"] == "passed"
    assert record["verdict"] == "failed"
    assert _git(world.release, "log", "-1", "--format=%s").endswith(f"record Q1 failed for v{VERSION}")


def test_the_scripted_provider_is_the_only_provider_and_no_network_is_used(
    tmp_path: Path, throwaway_home: Path, capsys: pytest.CaptureFixture[str],
):
    world = _world(tmp_path, capsys, {"A": "accepted", "B": "accepted"})
    seen: list[list[str]] = []

    def watching(argv, **kwargs):
        seen.append([str(token) for token in argv])
        return world.ctx.run(argv, **kwargs)

    ctx = q1.Context(run=watching, fetch=world.ctx.fetch, verify_bundle=world.ctx.verify_bundle)
    assert q1.main(_arguments(world, "run"), ctx) == 0
    capsys.readouterr()
    runs = [argv for argv in seen if argv[1:2] == ["run"]]
    assert [argv[argv.index("--executable") + 1] for argv in runs] == [str(world.provider)] * 2
    assert all("--yes" in argv for argv in runs)
    assert all(argv[1:3] != ["status"] for argv in seen)  # never the text of `wfc status`
    assert [argv[argv.index("--repository") + 1] for argv in runs] == [
        str(world.root.resolve() / world.manifest["variants"][key]["checkout"])
        for key in ("A", "B")]
    assert os.environ.get("WFC_DEMO_SCRIPT") is None
