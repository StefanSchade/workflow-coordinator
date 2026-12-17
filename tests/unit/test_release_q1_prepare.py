"""RPS-WI-02: Q1 preparation and probe (scripts/wfc_release_q1.py).

Everything is offline. The index is a fixture (a dict of URL to bytes behind the
tool's injected fetcher); the provider CLIs and the wheel installation are
replaced by a fake runner; the Release repository is a synthetic Git
repository. ``prepare`` still drives the real demo kit and the real ``wfc``
entry of this checkout (through a small ``venv/bin/wfc`` wrapper that only
overrides ``--version --json`` and, in two tests, one refusal), as
tests/integration/test_consumer_demo_kit.py does. No test calls a provider or
the network.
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


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


q1 = _load("wfc_release_q1_under_test", TOOL_SOURCE)

VERSION = "0.1.0b7"
INDEX_BASE = "https://index.invalid/pypi"


# ------------------------------------------------------------------ fixtures

@pytest.fixture
def throwaway_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Q1 Test\n\temail = q1-test@example.invalid\n", encoding="utf-8"
    )
    monkeypatch.setenv("HOME", str(home))
    for name in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "FAKE_WFC_MODE"):
        monkeypatch.delenv(name, raising=False)
    return home


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repository), "-c", "commit.gpgsign=false",
         "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _release_repository(tmp_path: Path, *, tag: bool = True) -> tuple[Path, str]:
    """A synthetic repository with a tagged package tree, including the two
    orderings and the bytecode file a naive digest would get wrong."""
    repository = tmp_path / "release-repo"
    package = repository / "src" / "workflow_coordinator"
    for directory in ("a", "sub", "__pycache__"):
        (package / directory).mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "a.py").write_text("a = 1\n", encoding="utf-8")
    (package / "a" / "b.py").write_text("b = 2\n", encoding="utf-8")
    (package / "sub" / "data.bin").write_bytes(b"\x00\xff\x10")
    (package / "__pycache__" / "a.cpython-313.pyc").write_bytes(b"compiled")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repository)], check=True, capture_output=True)
    _git(repository, "add", "-f", "-A")
    _git(repository, "commit", "-q", "-m", "release")
    commit = _git(repository, "rev-parse", "HEAD")
    if tag:
        _git(repository, "tag", "-a", f"v{VERSION}", "-m", f"release {VERSION}")
    return repository, commit


def _reference_tree_digest(package: Path) -> str:
    """The algorithm of ``implementation_identity`` over a directory."""
    digest = hashlib.sha256()
    files = sorted(
        path for path in package.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix not in (".pyc", ".pyo")
    )
    for path in files:
        name = path.relative_to(package).as_posix().encode("utf-8")
        data = path.read_bytes()
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def _wheel_bytes(version: str, requires=()) -> bytes:
    buffer = io.BytesIO()
    dist_info = f"workflow_coordinator-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: workflow-coordinator\nVersion: {version}\n"
    metadata += "".join(f"Requires-Dist: {item}\n" for item in requires)
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{dist_info}/METADATA", metadata)
        archive.writestr(f"{dist_info}/WHEEL", "Wheel-Version: 1.0\n")
        archive.writestr("workflow_coordinator/__init__.py", "")
    return buffer.getvalue()


class FakeIndex:
    """The index JSON and the files behind it, served from memory."""

    def __init__(self, version: str = VERSION, *, requires=(), third_file: bool = False,
                 with_sdist: bool = True, wheel_digest: str | None = None,
                 info_version: str | None = None, omit_digest: bool = False):
        self.responses: dict[str, bytes] = {}
        self.requested: list[str] = []
        self.wheel_name = f"workflow_coordinator-{version}-py3-none-any.whl"
        self.sdist_name = f"workflow_coordinator-{version}.tar.gz"
        self.wheel = _wheel_bytes(version, requires)
        self.sdist = b"sdist bytes of " + version.encode("ascii")
        urls = []

        def add(name: str, data: bytes, kind: str, digest: str | None = None) -> None:
            url = f"https://files.invalid/{name}"
            self.responses[url] = data
            entry = {"filename": name, "packagetype": kind, "url": url}
            if not omit_digest:
                entry["digests"] = {"sha256": digest or hashlib.sha256(data).hexdigest()}
            urls.append(entry)

        add(self.wheel_name, self.wheel, "bdist_wheel", wheel_digest)
        if with_sdist:
            add(self.sdist_name, self.sdist, "sdist")
        if third_file:
            add(f"workflow_coordinator-{version}-py3.egg", b"egg", "bdist_egg")
        document = {"info": {"version": info_version or version}, "urls": urls}
        self.responses[f"{INDEX_BASE}/workflow-coordinator/{version}/json"] = json.dumps(
            document).encode("utf-8")

    @property
    def wheel_sha256(self) -> str:
        return hashlib.sha256(self.wheel).hexdigest()

    @property
    def sdist_sha256(self) -> str:
        return hashlib.sha256(self.sdist).hexdigest()

    def fetch(self, url: str, limit: int) -> bytes:
        self.requested.append(url)
        if url not in self.responses:
            raise q1.Refusal("fetch_failed", f"unexpected URL {url}")
        return self.responses[url]


def _write_fake_wfc(bin_dir: Path, identity: dict) -> None:
    """``venv/bin/wfc``: the identity is the fixture's; everything else is the real entry."""
    identity_file = bin_dir / "identity.json"
    identity_file.write_text(json.dumps(identity), encoding="utf-8")
    script = bin_dir / "wfc"
    script.write_text(
        f"#!{sys.executable}\n"
        "import os, subprocess, sys\n"
        "args = sys.argv[1:]\n"
        "if args[:1] == ['--version']:\n"
        f"    sys.stdout.write(open({str(identity_file)!r}).read())\n"
        "    raise SystemExit(0)\n"
        "mode = os.environ.get('FAKE_WFC_MODE', '')\n"
        "if args[:1] == ['plan'] and mode == 'plan_refuses':\n"
        "    sys.stderr.write('fake wfc plan: refused\\n')\n"
        "    raise SystemExit(2)\n"
        f"code = subprocess.call([sys.executable, {str(WFC_ENTRY)!r}, *args])\n"
        "if args[:1] == ['init'] and code == 0 and mode == 'role_keyed':\n"
        "    config = os.path.join(args[args.index('--repository') + 1], '.wfc', 'config.yaml')\n"
        "    text = open(config).read()\n"
        "    text = text.replace('default_execution: {}', "
        "'default_execution:\\n  worker: {model: m, reasoning: r}')\n"
        "    open(config, 'w').write(text)\n"
        "raise SystemExit(code)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)


class FakeRunner:
    """Stands in for the venv and pip steps; every other command really runs."""

    def __init__(self, identity: dict):
        self.identity = identity
        self.calls: list[dict] = []

    def __call__(self, argv, *, cwd=None, env=None, timeout=None, input_text=None):
        argv = [str(token) for token in argv]
        self.calls.append({"argv": argv, "env": env})
        if argv[1:3] == ["-m", "venv"]:
            bin_dir = Path(argv[3]) / "bin"
            bin_dir.mkdir(parents=True)
            (bin_dir / "python").write_text("", encoding="utf-8")
            return q1.Result(0, "", "")
        if argv[1:4] == ["-m", "pip", "install"]:
            if "--no-deps" in argv:
                _write_fake_wfc(Path(argv[0]).parent, self.identity)
            return q1.Result(0, "", "")
        return q1.default_run(argv, cwd=cwd, env=env, timeout=timeout, input_text=input_text)


def _no_bundle(bundle, profile_id):
    return None


def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, index: FakeIndex | None = None,
           identity: dict | None = None, mode: str = "", tag: bool = True, extra=(),
           evidence: Path | None = None, verify_bundle=_no_bundle) -> types.SimpleNamespace:
    repository, commit = _release_repository(tmp_path, tag=tag)
    tree = _reference_tree_digest(repository / "src" / "workflow_coordinator")
    index = index or FakeIndex()
    fixture_identity = {
        "version": VERSION, "source_commit": None, "implementation_tree_sha256": tree,
        "resources": {},
    }
    fixture_identity.update(identity or {})
    if mode:
        monkeypatch.setenv("FAKE_WFC_MODE", mode)
    runner = FakeRunner(fixture_identity)
    ctx = q1.Context(run=runner, fetch=index.fetch, verify_bundle=verify_bundle)
    root = tmp_path / "q1-root"
    evidence = evidence or tmp_path / "q1-evidence"
    argv = ["prepare", "--version", VERSION, "--root", str(root),
            "--evidence-repository", str(evidence), "--repository", str(repository),
            "--index-url", INDEX_BASE, *extra]
    return types.SimpleNamespace(
        repository=repository, commit=commit, tree=tree, index=index, runner=runner, ctx=ctx,
        root=root, evidence=evidence, argv=argv,
    )


def _only_listed(root: Path) -> None:
    """Every path below ``root`` is the manifest or inside a listed resource."""
    data = json.loads((root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    listed = [root / entry["path"] for entry in data["resources"]
              if not os.path.isabs(entry["path"])]
    for path in sorted(root.rglob("*")):
        if path.parent == root and path.name == q1.MANIFEST_NAME:
            continue
        assert any(path == item or item in path.parents for item in listed), f"unlisted: {path}"


def _refused(code: int, err: str, name: str) -> None:
    assert code == 1, err
    assert f"refused ({name})" in err, err


# ------------------------------------------------------------ derivation, profile

def test_ids_are_derived_from_the_version_by_one_function_and_validated():
    profile = q1.load_profile()
    for key in ("A", "B"):
        derived = q1.derive(profile, key, VERSION, wheel_sha256="0" * 64, sdist_sha256="1" * 64)
        again = q1.derive(profile, key, VERSION, wheel_sha256="0" * 64, sdist_sha256="1" * 64)
        assert derived == again
        assert re.fullmatch(r"wfc-q1[ab]-0-1-0b7-consumer-smoke-(claude|codex)-001",
                            derived["commission_id"])
        assert derived["work_item_id"] == "WI-" + derived["commission_id"].upper()
        assert "B2" not in derived["work_item_id"]  # DR-3: no hand-kept upper-case remnant
        assert derived["target"] in derived["scope"]
        assert derived["scope"][0] == derived["target"] and len(derived["scope"]) == 3
    other = q1.derive(profile, "A", "0.1.0b8", wheel_sha256="0" * 64, sdist_sha256="1" * 64)
    assert other["commission_id"] != q1.derive(
        profile, "A", VERSION, wheel_sha256="0" * 64, sdist_sha256="1" * 64)["commission_id"]
    for bad in ("0.1", "v0.1.0b4", "0.1.0b4; rm", "", "0.1.0-beta"):
        with pytest.raises(q1.Refusal) as caught:
            q1.derive(profile, "A", bad, wheel_sha256="0" * 64, sdist_sha256="1" * 64)
        assert caught.value.code == "version_invalid"


def test_the_committed_profile_names_both_variants_with_phase_only_bindings():
    profile = q1.load_profile()
    assert profile["program"] == "robust@v1" and profile["max_autonomous_hops"] == 6
    assert profile["variants"]["A"]["adapter"] == "claude_cli"
    assert profile["variants"]["B"]["adapter"] == "codex_cli"
    for variant in profile["variants"].values():
        assert set(variant["worker"]) == {"model", "reasoning"}
        assert set(variant["reviewer"]) == {"model", "reasoning"}
        assert set(variant["review_artifacts"]) == {"broad_review", "focused_review"}


def _profile_with(tmp_path: Path, mutate) -> Path:
    data = yaml.safe_load(PROFILE_SOURCE.read_text(encoding="utf-8"))
    mutate(data)
    path = tmp_path / "profile.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_a_role_keyed_or_unknown_profile_content_is_refused(tmp_path: Path):
    def role_keyed(data):
        data["variants"]["A"]["worker"] = {
            "worker": {"model": "m", "reasoning": "r"}, "reviewer": {"model": "m", "reasoning": "r"},
        }

    def unknown_placeholder(data):
        data["variants"]["B"]["target"] = "docs/smoke/{nope}.adoc"

    def unknown_adapter(data):
        data["variants"]["B"]["adapter"] = "other_cli"

    def colliding_phase(data):
        data["variants"]["A"]["review_artifacts"]["target"] = "docs/smoke/x.adoc"

    for mutate in (role_keyed, unknown_placeholder, unknown_adapter, colliding_phase):
        with pytest.raises(q1.Refusal) as caught:
            q1.load_profile(_profile_with(tmp_path, mutate))
        assert caught.value.code == "profile_invalid", mutate.__name__


def test_the_tool_names_no_model_and_no_home_path():
    source = TOOL_SOURCE.read_text(encoding="utf-8")
    profile = q1.load_profile()
    for variant in profile["variants"].values():
        for role in ("worker", "reviewer"):
            assert variant[role]["model"] not in source
    assert not re.search(r"\b(claude|gpt)-[0-9]", source)
    for text in (source, PROFILE_SOURCE.read_text(encoding="utf-8")):
        for forbidden in ("/home/", "/Users/", "~/", "expanduser", "Path.home"):
            assert forbidden not in text, forbidden


def test_usage_text_names_the_subcommands(capsys: pytest.CaptureFixture[str]):
    with pytest.raises(SystemExit) as caught:
        q1.main(["--help"])
    assert caught.value.code == 0
    output = capsys.readouterr().out
    for word in ("probe", "fetch", "prepare", "q1-manifest.json", "never substitutes"):
        assert word in output


# -------------------------------------------------------------- tree digest

def test_tree_digest_from_the_commit_follows_the_identity_algorithm(tmp_path: Path):
    repository, commit = _release_repository(tmp_path)
    expected = _reference_tree_digest(repository / "src" / "workflow_coordinator")
    assert q1.tree_digest_at(repository, commit) == expected
    # the digest is of the commit, not of the work tree
    (repository / "src" / "workflow_coordinator" / "a.py").write_text("a = 2\n", encoding="utf-8")
    assert q1.tree_digest_at(repository, commit) == expected
    assert q1.tagged_commit(repository, f"v{VERSION}") == commit
    with pytest.raises(q1.Refusal) as caught:
        q1.tagged_commit(repository, "v9.9.9")
    assert caught.value.code == "tag_not_found"


def test_tree_digest_equals_the_identity_of_this_checkout_when_it_is_clean():
    status = subprocess.run(
        ["git", "-C", str(ROOT), "status", "--porcelain", "--ignored", "--", "src/workflow_coordinator"],
        capture_output=True, text=True,
    )
    if status.returncode != 0 or any("__pycache__" not in line for line in status.stdout.splitlines()):
        pytest.skip("the package tree of this checkout is not exactly its committed tree")
    from workflow_coordinator.implementation_identity import implementation_identity

    assert q1.tree_digest_at(ROOT, "HEAD") == implementation_identity()["implementation_tree_sha256"]


def test_identity_check_names_each_difference():
    tree = "a" * 64
    good = {"version": VERSION, "source_commit": None, "implementation_tree_sha256": tree}
    q1.check_identity(good, VERSION, tree)
    for change, name in (({"version": "0.1.0b8"}, "identity_version_mismatch"),
                         ({"source_commit": "b" * 40}, "identity_source_commit"),
                         ({"implementation_tree_sha256": "c" * 64}, "identity_tree_mismatch")):
        with pytest.raises(q1.Refusal) as caught:
            q1.check_identity({**good, **change}, VERSION, tree)
        assert caught.value.code == name


# ---------------------------------------------------------- index and fetch

def _read(index: FakeIndex):
    ctx = q1.Context(fetch=index.fetch)
    return q1.read_index(q1.load_profile(), VERSION, INDEX_BASE, ctx)


def test_the_index_file_set_is_exactly_one_wheel_and_one_sdist():
    index = FakeIndex()
    files = _read(index)
    assert files["wheel"] == {"filename": index.wheel_name, "sha256": index.wheel_sha256,
                              "url": f"https://files.invalid/{index.wheel_name}"}
    assert files["sdist"]["sha256"] == index.sdist_sha256
    for broken, code in ((FakeIndex(third_file=True), "index_file_set"),
                         (FakeIndex(with_sdist=False), "index_file_set"),
                         (FakeIndex(info_version="0.1.0b8"), "index_version_mismatch"),
                         (FakeIndex(omit_digest=True), "index_digest_missing")):
        with pytest.raises(q1.Refusal) as caught:
            _read(broken)
        assert caught.value.code == code


def test_a_malformed_index_answer_is_refused():
    index = FakeIndex()
    index.responses[f"{INDEX_BASE}/workflow-coordinator/{VERSION}/json"] = b"not json"
    with pytest.raises(q1.Refusal) as caught:
        _read(index)
    assert caught.value.code == "index_malformed"


def test_fetch_keeps_exactly_the_verified_files_and_lists_them(tmp_path: Path, capsys):
    index = FakeIndex()
    root = tmp_path / "root"
    argv = ["fetch", "--version", VERSION, "--root", str(root), "--index-url", INDEX_BASE,
            "--expect-sha256", f"wheel={index.wheel_sha256}",
            "--expect-sha256", f"sdist={index.sdist_sha256}"]
    assert q1.main(argv, q1.Context(fetch=index.fetch)) == 0
    assert sorted(path.name for path in (root / q1.FILES_DIR).iterdir()) == sorted(
        [index.wheel_name, index.sdist_name])
    assert (root / q1.FILES_DIR / index.wheel_name).read_bytes() == index.wheel
    manifest = json.loads((root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["files"]["wheel"]["sha256"] == index.wheel_sha256
    assert [entry["path"] for entry in manifest["resources"]] == ["files"]
    _only_listed(root)
    # a second fetch into the same root re-verifies and downloads nothing
    before = len(index.requested)
    assert q1.main(argv, q1.Context(fetch=index.fetch)) == 0
    assert index.requested[before:] == [f"{INDEX_BASE}/workflow-coordinator/{VERSION}/json"]


def test_fetch_refuses_a_wrong_digest_and_leaves_no_file(tmp_path: Path, capsys):
    index = FakeIndex(wheel_digest="0" * 64)
    root = tmp_path / "root"
    code = q1.main(["fetch", "--version", VERSION, "--root", str(root), "--index-url", INDEX_BASE],
                   q1.Context(fetch=index.fetch))
    _refused(code, capsys.readouterr().err, "digest_mismatch")
    assert not (root / q1.FILES_DIR).exists()
    _only_listed(root)


def test_fetch_refuses_an_expected_digest_that_differs_before_downloading(tmp_path: Path, capsys):
    index = FakeIndex()
    root = tmp_path / "root"
    code = q1.main(["fetch", "--version", VERSION, "--root", str(root), "--index-url", INDEX_BASE,
                    "--expect-sha256", "wheel=" + "f" * 64], q1.Context(fetch=index.fetch))
    _refused(code, capsys.readouterr().err, "expect_mismatch")
    assert index.requested == [f"{INDEX_BASE}/workflow-coordinator/{VERSION}/json"]
    assert not (root / q1.FILES_DIR).exists()


@pytest.mark.parametrize("value", ["wheel", "wheel=XYZ", "other=" + "a" * 64, "sdist=" + "A" * 64])
def test_a_malformed_expected_digest_is_refused(tmp_path: Path, capsys, value: str):
    index = FakeIndex()
    code = q1.main(["fetch", "--version", VERSION, "--root", str(tmp_path / "root"),
                    "--index-url", INDEX_BASE, "--expect-sha256", value],
                   q1.Context(fetch=index.fetch))
    _refused(code, capsys.readouterr().err, "expect_invalid")


def test_the_default_fetcher_only_reaches_https_or_loopback_http():
    for url in ("file:///etc/passwd", "ftp://example.invalid/x", "http://example.invalid/x"):
        with pytest.raises(q1.Refusal) as caught:
            q1.default_fetch(url, 10)
        assert caught.value.code == "url_not_allowed"
    q1._check_url("https://example.invalid/x")
    q1._check_url("http://127.0.0.1:9/x")


def test_wheel_requirements_skip_extras(tmp_path: Path):
    wheel = tmp_path / "w.whl"
    wheel.write_bytes(_wheel_bytes(VERSION, ("PyYAML>=6", 'pytest>=8; extra == "dev"')))
    assert q1.wheel_requirements(wheel) == ["PyYAML>=6"]


# ------------------------------------------------------------ configuration

_INIT_CONFIG = (
    "schema_version: 2\nrepository_name: greeter\ngovernance_dir: .wfc/governance\n"
    "work_item_scope_ceiling:\n- greeter\n- docs\nmax_autonomous_hops: 6\n"
    "default_execution: {}\nevidence:\n  repository: /somewhere/evidence\n"
)
_WORKER = {"model": "worker-model", "reasoning": "medium"}
_REVIEWER = {"model": "reviewer-model", "reasoning": "high"}


def test_bind_execution_changes_only_the_two_keys(tmp_path: Path):
    config = tmp_path / "config.yaml"
    config.write_text(_INIT_CONFIG, encoding="utf-8")
    q1.bind_execution(config, "claude_cli", _WORKER, _REVIEWER, ["broad_review", "focused_review"])
    before, after = yaml.safe_load(_INIT_CONFIG), yaml.safe_load(config.read_text(encoding="utf-8"))
    assert after.pop("default_execution") == {"adapter": "claude_cli", **_WORKER}
    assert after.pop("phase_execution") == {"broad_review": _REVIEWER, "focused_review": _REVIEWER}
    before.pop("default_execution")
    assert after == before


@pytest.mark.parametrize("text, code", [
    (_INIT_CONFIG.replace("{}", "\n  worker: {model: m, reasoning: r}"), "config_role_keyed"),
    (_INIT_CONFIG.replace("{}", "{adapter: codex_cli}"), "config_unexpected"),
    (_INIT_CONFIG + "phase_execution: {}\n", "config_unexpected"),
    (_INIT_CONFIG.replace("default_execution: {}", "default_execution: {}\nextra: 1\n"
                          "default_execution: {}"), "config_unexpected"),
    ("- not a mapping\n", "config_unexpected"),
])
def test_bind_execution_refuses_every_config_it_did_not_expect(tmp_path: Path, text: str, code: str):
    config = tmp_path / "config.yaml"
    config.write_text(text, encoding="utf-8")
    with pytest.raises(q1.Refusal) as caught:
        q1.bind_execution(config, "claude_cli", _WORKER, _REVIEWER, ["broad_review"])
    assert caught.value.code == code
    assert config.read_text(encoding="utf-8") == text


# ------------------------------------------------------------------- prepare

def test_prepare_makes_two_consumers_ready_to_launch(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    world = _world(tmp_path, monkeypatch)
    code = q1.main(world.argv, world.ctx)
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "Q1-A" in captured.out and "Q1-B" in captured.out and "ready to launch" in captured.out

    profile = q1.load_profile()
    manifest = json.loads((world.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["status"] == "prepared" and manifest["version"] == VERSION
    assert manifest["tag"] == f"v{VERSION}" and manifest["tagged_commit"] == world.commit
    assert manifest["files"]["wheel"]["sha256"] == world.index.wheel_sha256
    assert manifest["files"]["sdist"]["sha256"] == world.index.sdist_sha256
    assert manifest["identity"]["tree_digest_source"] == "tagged_commit"
    assert manifest["identity"]["implementation_tree_sha256"] == world.tree
    _only_listed(world.root)

    # the one persistent Evidence repository: created once by `wfc init`, adopted by the second
    assert (world.evidence / "archive").is_dir()
    assert len(_git(world.evidence, "log", "--format=%H").splitlines()) == 1
    evidence_entries = [e for e in manifest["resources"] if e["kind"] == "evidence_repository"]
    assert len(evidence_entries) == 1
    assert evidence_entries[0]["persistent"] is True and evidence_entries[0]["preexisting"] is False

    for key in ("A", "B"):
        variant = manifest["variants"][key]
        derived = q1.derive(profile, key, VERSION, wheel_sha256=world.index.wheel_sha256,
                            sdist_sha256=world.index.sdist_sha256)
        assert variant["commission_id"] == derived["commission_id"]
        assert variant["work_item_id"] == derived["work_item_id"]
        workspace = world.root / variant["workspace"]
        assert not (workspace / "greeter-evidence").exists()
        checkout = world.root / variant["checkout"]
        assert _git(checkout, "rev-parse", "--is-inside-work-tree") == "true"
        assert _git(checkout, "status", "--porcelain") == ""
        assert _git(checkout, "rev-parse", "HEAD") == variant["base_commit"]
        config = yaml.safe_load((checkout / ".wfc" / "config.yaml").read_text(encoding="utf-8"))
        spec = profile["variants"][key]
        assert config["default_execution"] == {"adapter": spec["adapter"], **spec["worker"]}
        assert config["phase_execution"] == {
            "broad_review": spec["reviewer"], "focused_review": spec["reviewer"],
        }
        assert Path(config["evidence"]["repository"]) == world.evidence.resolve()
        request = yaml.safe_load((world.root / variant["request"]).read_text(encoding="utf-8"))
        assert request["commission_id"] == derived["commission_id"]
        assert request["work_item_id"] == derived["work_item_id"]
        assert request["program"] == {"id": "robust", "revision": "v1"}
        assert request["max_autonomous_hops"] == 6
        assert request["scope"] == derived["scope"]
        assert world.index.wheel_sha256 in request["authority_source"]
        assert request["guidance"]["source_commit"] == variant["guidance_commit"]
        assert not (checkout / derived["target"]).exists()
        assert (world.root / variant["scratch"] / "tmp").is_dir()


def test_prepare_installs_the_wheel_without_an_index_and_dependencies_from_the_bundle(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    seen = []
    bundle = tmp_path / "bundle"
    index = FakeIndex(requires=("PyYAML>=6", 'pytest>=8; extra == "dev"'))
    world = _world(
        tmp_path, monkeypatch, index=index,
        extra=["--bundle", str(bundle), "--inputs-profile", "profile-id"],
        verify_bundle=lambda path, profile_id: seen.append((path, profile_id)),
    )
    assert q1.main(world.argv, world.ctx) == 0, capsys.readouterr().err
    assert seen == [(bundle, "profile-id")]
    installs = [c for c in world.runner.calls if c["argv"][1:4] == ["-m", "pip", "install"]]
    assert len(installs) == 2
    dependencies, wheel = installs[0]["argv"], installs[1]["argv"]
    assert "--no-index" in dependencies and dependencies[-1] == "PyYAML>=6"
    assert dependencies[dependencies.index("--find-links") + 1] == str(bundle)
    assert "--no-index" in wheel and "--no-deps" in wheel
    assert wheel[-1].endswith(index.wheel_name)
    for call in installs:
        assert not any(INDEX_BASE in token for token in call["argv"])
        assert call["env"]["PIP_NO_INDEX"] == "1" and call["env"]["PIP_CONFIG_FILE"] == os.devnull


def test_prepare_refuses_a_wheel_with_dependencies_and_no_bundle(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    world = _world(tmp_path, monkeypatch, index=FakeIndex(requires=("PyYAML>=6",)))
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, "bundle_required")
    assert not (world.root / q1.VENV_DIR).exists()
    _only_listed(world.root)


@pytest.mark.parametrize("index_kwargs, code", [
    ({"third_file": True}, "index_file_set"),
    ({"with_sdist": False}, "index_file_set"),
    ({"info_version": "0.1.0b8"}, "index_version_mismatch"),
])
def test_prepare_refuses_a_wrong_file_set_before_creating_anything(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
    index_kwargs: dict, code: str,
):
    world = _world(tmp_path, monkeypatch, index=FakeIndex(**index_kwargs))
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, code)
    assert not world.root.exists() and not world.evidence.exists()


def test_prepare_refuses_a_wrong_digest_and_keeps_only_listed_resources(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    world = _world(tmp_path, monkeypatch, index=FakeIndex(wheel_digest="0" * 64))
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, "digest_mismatch")
    assert not (world.root / q1.FILES_DIR).exists() and not world.evidence.exists()
    _only_listed(world.root)


@pytest.mark.parametrize("identity, code", [
    ({"version": "0.1.0b8"}, "identity_version_mismatch"),
    ({"implementation_tree_sha256": "f" * 64}, "identity_tree_mismatch"),
    ({"source_commit": "e" * 40}, "identity_source_commit"),
])
def test_prepare_refuses_an_installed_wheel_that_is_not_the_tagged_source(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
    identity: dict, code: str,
):
    world = _world(tmp_path, monkeypatch, identity=identity)
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, code)
    assert not (world.root / q1.CONSUMERS_DIR).exists() and not world.evidence.exists()
    _only_listed(world.root)


def test_a_tree_digest_mismatch_names_both_digests_and_an_explicit_digest_is_recorded(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    explicit = "d" * 64
    world = _world(tmp_path, monkeypatch, extra=["--expect-tree-sha256", explicit])
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, "identity_tree_mismatch")
    manifest = json.loads((world.root / q1.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["identity"]["tree_digest_source"] == "explicit"
    assert manifest["identity"]["expected_tree_sha256"] == explicit
    assert manifest["identity"]["tagged_tree_sha256"] == world.tree
    assert manifest["identity"]["implementation_tree_sha256"] == world.tree


def test_prepare_refuses_a_missing_tag_an_inside_evidence_and_a_used_root(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    world = _world(tmp_path, monkeypatch, tag=False)
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, "tag_not_found")
    assert not world.root.exists()

    inside = tmp_path / "second"
    inside.mkdir()
    world = _world(inside, monkeypatch, evidence=inside / "q1-root" / "evidence")
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, "evidence_inside_root")
    assert not world.root.exists()

    used = tmp_path / "third"
    used.mkdir()
    world = _world(used, monkeypatch)
    world.root.mkdir()
    (world.root / "stray.txt").write_text("x", encoding="utf-8")
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, "root_not_fresh")
    assert [path.name for path in world.root.iterdir()] == ["stray.txt"]


def test_prepare_refuses_a_role_keyed_configuration_and_keeps_only_listed_resources(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    world = _world(tmp_path, monkeypatch, mode="role_keyed")
    _refused(q1.main(world.argv, world.ctx), capsys.readouterr().err, "config_role_keyed")
    _only_listed(world.root)
    assert not (world.root / q1.CONSUMERS_DIR / "b").exists()


def test_prepare_refuses_when_wfc_plan_refuses_and_keeps_only_listed_resources(
    tmp_path: Path, throwaway_home: Path, monkeypatch: pytest.MonkeyPatch, capsys,
):
    world = _world(tmp_path, monkeypatch, mode="plan_refuses")
    code = q1.main(world.argv, world.ctx)
    err = capsys.readouterr().err
    _refused(code, err, "plan_refused")
    assert "resources created so far are listed in" in err
    _only_listed(world.root)
    assert not (world.root / q1.CONSUMERS_DIR / "b").exists()


# --------------------------------------------------------------------- probe

class ProbeRunner:
    """Provider CLIs and `git config` as fakes; records every model asked."""

    def __init__(self, *, unavailable: str | None = None, filters: bool = False, identity=None):
        self.unavailable = unavailable
        self.filters = filters
        self.identity = identity
        self.models: list[str] = []
        self.calls: list[list[str]] = []

    def __call__(self, argv, *, cwd=None, env=None, timeout=None, input_text=None):
        argv = [str(token) for token in argv]
        self.calls.append(argv)
        if argv[:2] == ["git", "config"]:
            if self.filters:
                return q1.Result(0, "filter.lfs.clean git-lfs clean -- %f\n", "")
            return q1.Result(1, "", "")
        if "--model" in argv:
            model = argv[argv.index("--model") + 1]
            self.models.append(model)
            if model == self.unavailable:
                return q1.Result(1, "", "model not found")
            return q1.Result(0, "OK\n", "")
        if argv[1:] == ["--version", "--json"] and self.identity is not None:
            return q1.Result(0, json.dumps(self.identity), "")
        return q1.Result(127, "", "unexpected command")


def _probe_context(tmp_path: Path, runner, *, with_claude: bool = True) -> q1.Context:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("claude", "codex"):
        if name == "claude" and not with_claude:
            continue
        (bin_dir / name).write_text("#!/bin/sh\n", encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    return q1.Context(
        run=runner, environ={"PATH": str(bin_dir), "HOME": str(tmp_path / "h"),
                             "XDG_STATE_HOME": str(state)},
    )


def _profile_models() -> list[str]:
    profile = q1.load_profile()
    return [variant[role]["model"] for variant in profile["variants"].values()
            for role in ("worker", "reviewer")]


def test_probe_asks_exactly_the_profile_models_and_creates_nothing(tmp_path: Path, capsys):
    runner = ProbeRunner()
    ctx = _probe_context(tmp_path, runner)
    before = sorted(path.name for path in tmp_path.rglob("*"))
    assert q1.main(["probe"], ctx) == 0
    assert "probe passed" in capsys.readouterr().out
    assert runner.models == _profile_models()
    assert sorted(path.name for path in tmp_path.rglob("*")) == before
    profile = q1.load_profile()
    for argv in (c for c in runner.calls if "--model" in c):
        adapter = "claude_cli" if "--effort" in argv else "codex_cli"
        spec = next(v for v in profile["variants"].values() if v["adapter"] == adapter)
        assert argv[argv.index("--model") + 1] in (spec["worker"]["model"], spec["reviewer"]["model"])


def test_probe_records_an_unavailable_model_and_never_substitutes_another(tmp_path: Path, capsys):
    unavailable = q1.load_profile()["variants"]["B"]["reviewer"]["model"]
    runner = ProbeRunner(unavailable=unavailable)
    code = q1.main(["probe"], _probe_context(tmp_path, runner))
    out = capsys.readouterr().out
    assert code == 1
    assert "model_unavailable" in out and unavailable in out and "probe refused" in out
    assert runner.models == _profile_models()  # every model asked once, none added


def test_probe_refuses_a_missing_cli_and_does_not_ask_its_models(tmp_path: Path, capsys):
    runner = ProbeRunner()
    code = q1.main(["probe"], _probe_context(tmp_path, runner, with_claude=False))
    out = capsys.readouterr().out
    assert code == 1
    assert "provider_cli_missing" in out and "model_unchecked" in out
    profile = q1.load_profile()
    assert runner.models == [profile["variants"]["B"]["worker"]["model"],
                             profile["variants"]["B"]["reviewer"]["model"]]


def test_probe_refuses_a_codex_executable_under_dot_codex(tmp_path: Path, capsys):
    runner = ProbeRunner()
    ctx = _probe_context(tmp_path, runner)
    hidden = tmp_path / "home-like" / ".codex" / "bin"
    hidden.mkdir(parents=True)
    (hidden / "codex").write_text("#!/bin/sh\n", encoding="utf-8")
    (hidden / "codex").chmod(0o755)
    assert q1.main(["probe", "--codex", str(hidden / "codex")], ctx) == 1
    assert "provider_cli_location" in capsys.readouterr().out


def test_probe_refuses_a_configured_git_filter(tmp_path: Path, capsys):
    code = q1.main(["probe"], _probe_context(tmp_path, ProbeRunner(filters=True)))
    out = capsys.readouterr().out
    assert code == 1 and "git_filter_configured" in out and "filter.lfs.clean" in out


def test_probe_refuses_an_unwritable_state_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ctx = _probe_context(tmp_path, ProbeRunner())
    monkeypatch.setattr(q1.os, "access", lambda *args, **kwargs: False)
    check = q1._check_state_directory(ctx)
    assert not check.ok and check.code == "state_directory_not_writable"


def test_probe_reads_the_identity_of_a_local_build_when_asked(tmp_path: Path, capsys):
    identity = {"version": VERSION, "source_commit": "a" * 40, "implementation_tree_sha256": "b" * 64}
    runner = ProbeRunner(identity=identity)
    assert q1.main(["probe", "--wfc", "wfc-local-build"], _probe_context(tmp_path, runner)) == 0
    assert f"version {VERSION}" in capsys.readouterr().out
