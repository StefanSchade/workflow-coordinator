"""WFC's own self-development environment under ``boundary: direct`` (S7 of
FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION; AC-3, ``direct`` half; AC-7).

The reference declaration ``tests/fixtures/development_environment/
wfc_self_development.yaml`` is the live ``.wfc/config.yaml`` plus the
``development_environment`` key; adopting it is the maintainer's decision, so
it is tested here, never written into the live config. Proven, without a
provider:

* the reference cannot drift from the live config;
* the real hook (``scripts/wfc_prepare_checkout_env.sh``, with ``python3``
  stubbed so nothing is installed) declares, on its declaration channel only,
  exactly what the reference resolves against; ``prepare-checkout``'s own
  parser admits it and a stray stdout line is still a refusal;
* the whole chain -- the hook's output, the sourced ``launch-env.sh``, the
  real Consumer Config parser, the resolver with its equality checks, the I-2
  check and the ``wfc plan``/``wfc run`` lines -- passes, and a launch
  environment without ``DEV_VENV`` or with a differing ``WFC_TEST_PROFILE`` is
  refused by name;
* a real venv's interpreter links resolve to the base interpreter, and the
  generated Claude settings make the venv readable inside their ``~/`` denial;
* real processes run with the declared variables -- an import, a nested
  ``pytest`` and ``ruff`` -- write their caches into the work area only, and
  without the ``agent_only`` variables the same runs write into the checkout.

The Python-specific spellings live here, in the fixture, the hook and the
documentation only; the product stays stack-agnostic.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from workflow_coordinator import execution_launcher
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.frontdoor import prepare_checkout as P
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml, resolve_execution
from workflow_coordinator.frontdoor.plan import render_development_environment_lines
from workflow_coordinator.resource_plan import (
    DevelopmentEnvironmentError, ResourceClass, StoreSelectionOutcome, resolve_development_environment,
)

REPOSITORY = Path(__file__).resolve().parents[2]
LIVE_CONFIG = REPOSITORY / ".wfc" / "config.yaml"
REFERENCE = REPOSITORY / "tests" / "fixtures" / "development_environment" / "wfc_self_development.yaml"
HOOK = REPOSITORY / "scripts" / "wfc_prepare_checkout_env.sh"
HOOK_RELATIVE = "scripts/wfc_prepare_checkout_env.sh"
PROFILE = "cp313-linux-x86_64"
PHASES = ("implement", "broad_review", "correct", "focused_review")
BASE_COMMIT = "0" * 40

# `python3` for the hook: `verify` succeeds, `-m venv DIR` makes a venv-shaped
# directory whose `bin/python` accepts the pip install. Each call is logged.
_STUB_PYTHON = """#!/bin/sh
printf '%s\\n' "$*" >> "$STUB_LOG"
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
\tmkdir -p "$3/bin"
\tprintf '#!/bin/sh\\nprintf "venv python %%s\\\\n" "$*" >> "$STUB_LOG"\\n' > "$3/bin/python"
\tchmod +x "$3/bin/python"
fi
exit 0
"""


def _reference_text() -> str:
    return REFERENCE.read_text(encoding="utf-8")


def _reference_configuration():
    return consumer_config_from_yaml(_reference_text())


# -- the reference declaration and the live config ------------------------------

def test_the_reference_is_the_live_config_plus_the_declaration():
    """Without the key the reference is the live config's content, so it
    cannot drift silently; once the maintainer adopts the key, the live
    declaration must be the reference's."""
    reference = yaml.safe_load(_reference_text())
    live = yaml.safe_load(LIVE_CONFIG.read_text(encoding="utf-8"))
    declaration = reference.pop("development_environment")
    adopted = live.pop("development_environment", None)
    assert reference == live
    assert adopted is None or adopted == declaration
    assert set(declaration) == {"resources", "work_area", "path_prepend", "shared", "agent_only"}


def test_the_reference_parses_with_the_real_consumer_config_parser():
    declaration = _reference_configuration().development_environment
    assert [(item.name, item.resource_class, item.path_from) for item in declaration.resources] == [
        ("test-inputs", ResourceClass.DEPENDENCY_STORE, "WFC_TEST_INPUTS"),
        ("venv", ResourceClass.TOOLCHAIN, "DEV_VENV")]
    assert declaration.path_prepend == ("{resource:venv}/bin",)
    assert declaration.shared == (("WFC_TEST_INPUTS", "{resource:test-inputs}"), ("WFC_TEST_PROFILE", PROFILE))
    assert declaration.agent_only == (
        ("PYTEST_ADDOPTS", "-p no:cacheprovider --basetemp={work}/pytest"),
        ("PYTHONDONTWRITEBYTECODE", "1"),
        ("PYTHONPYCACHEPREFIX", "{work}/pycache"),
        ("RUFF_CACHE_DIR", "{work}/ruff-cache"))
    assert declaration.phases is None  # every executing phase
    assert (declaration.work_area_budget_mib, declaration.work_area_budget_files) == (8192, 400000)


def test_wfc_plan_lists_the_declaration_for_every_executing_phase():
    lines = render_development_environment_lines(resolve_execution(_reference_configuration(), {}, PHASES))
    for phase in PHASES:
        assert (f"  {phase}: resources: test-inputs (dependency_store, path from $WFC_TEST_INPUTS, read-only), "
                "venv (toolchain, path from $DEV_VENV, read-only)") in lines
        assert f"  {phase}: path_prepend (the launch PATH must begin with these): {{resource:venv}}/bin" in lines
        assert f"  {phase}: shared (must equal the launch environment): WFC_TEST_INPUTS, WFC_TEST_PROFILE" in lines
        assert f"  {phase}: agent_only: PYTEST_ADDOPTS, PYTHONDONTWRITEBYTECODE, PYTHONPYCACHEPREFIX, RUFF_CACHE_DIR" in lines
    assert not any("not named in development_environment.phases" in line for line in lines)


# -- the real hook and the launch environment it prepares -----------------------

@pytest.fixture
def selfdev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A host laid out as `wfc prepare-checkout` and WFC's hook leave it: a
    checkout and its sibling scratch directory under a fixture home, the
    offline bundle at the hook's default location, the Coordinator's TMPDIR
    in the scratch directory and a stub ``python3``."""
    root = tmp_path.resolve()
    home = root / "home"
    checkout = home / "repos" / "wfc-run"
    (checkout / ".git").mkdir(parents=True)
    scratch = home / "repos" / "wfc-run-scratch"
    (scratch / "tmp").mkdir(parents=True)
    bundle = home / ".local" / "share" / "wfc" / "offline-test-inputs" / PROFILE
    bundle.mkdir(parents=True)
    stub_bin = root / "stub-bin"
    stub_bin.mkdir()
    (stub_bin / "python3").write_text(_STUB_PYTHON)
    (stub_bin / "python3").chmod(0o755)
    fallback = root / "fallback-areas"
    fallback.mkdir()
    state = root / "state"
    state.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(execution_launcher.tempfile, "tempdir", str(scratch / "tmp"))
    monkeypatch.setattr(execution_launcher, "WORK_AREA_FALLBACK_ROOT", fallback)
    operator = {"PATH": f"{stub_bin}:/usr/bin:/bin", "HOME": str(home), "STUB_LOG": str(root / "stub.log")}
    return {"root": root, "home": home, "checkout": checkout, "scratch": scratch, "bundle": bundle,
            "state": state, "operator": operator, "log": root / "stub.log"}


def _hook_stdout(selfdev, *, scratch: Path | None = None, environ: dict | None = None) -> bytes:
    scratch = scratch or selfdev["scratch"]
    completed = subprocess.run(
        (str(HOOK), str(selfdev["checkout"]), str(scratch), BASE_COMMIT), cwd=selfdev["checkout"],
        env={**(environ or selfdev["operator"]), "TMPDIR": str(selfdev["scratch"] / "tmp")},
        capture_output=True, timeout=60)
    assert completed.returncode == 0, completed.stderr.decode()
    return completed.stdout


def _launch_environment(selfdev) -> dict[str, str]:
    """The hook through `prepare-checkout`'s own runner, the launch-env.sh it
    writes, and that file sourced by a real shell, as the operator does."""
    operator = selfdev["operator"]
    tmpdir = selfdev["scratch"] / "tmp"
    prepend, declarations = P._run_hook(
        hook_file=HOOK, hook=HOOK_RELATIVE, worktree=selfdev["checkout"], scratch=selfdev["scratch"],
        tmpdir=tmpdir, base_commit=BASE_COMMIT, timeout_seconds=60, environ=operator)
    environment = P.compose_launch_environment(
        environ=operator, tmpdir=tmpdir, path_prepend=prepend, declarations=declarations)
    env_file = selfdev["scratch"] / P.ENV_FILE_NAME
    env_file.write_text(P.render_env_file(
        environment=environment, worktree=selfdev["checkout"], branch="work/selfdev", base_commit=BASE_COMMIT,
        hook=HOOK_RELATIVE, path_prepend=prepend), encoding="utf-8")
    sourced = subprocess.run(
        ("bash", "-c", '. "$1" && env -0', "bash", str(env_file)),
        env={"PATH": "/usr/bin:/bin", "HOME": operator["HOME"]}, capture_output=True, check=True)
    return dict(item.split("=", 1) for item in sourced.stdout.decode().split("\0") if item)


def test_the_hook_declares_dev_venv_on_its_declaration_channel_only(selfdev):
    stdout = _hook_stdout(selfdev)
    venv = selfdev["scratch"] / "venv"
    assert stdout.decode().splitlines() == [
        f"WFC_PREPARE_PATH_PREPEND={venv}/bin",
        f"DEV_VENV={venv}",
        f"WFC_TEST_INPUTS={selfdev['bundle']}",
        f"WFC_TEST_PROFILE={PROFILE}",
    ]
    prepend, declarations = P.parse_hook_declarations(stdout)
    assert prepend == f"{venv}/bin"
    assert declarations == {"DEV_VENV": str(venv), "WFC_TEST_INPUTS": str(selfdev["bundle"]),
                            "WFC_TEST_PROFILE": PROFILE}
    # The bundle is verified before anything is installed from it.
    log = selfdev["log"].read_text().splitlines()
    assert log[0].startswith(f"scripts/wfc_test_inputs.py verify --profile {PROFILE} --bundle ")
    assert log[1] == f"-m venv {venv}"
    assert log[2].startswith("venv python -m pip install --no-index --find-links")
    # The channel rule still holds for this output: one stray line is a refusal.
    with pytest.raises(P.PreparationRefusal) as refusal:
        P.parse_hook_declarations(stdout + b"Successfully installed workflow-coordinator\n")
    assert refusal.value.name == "refused_hook_output"


def test_the_hook_declares_canonical_paths_through_symlinked_locations(selfdev):
    """A declared resource must be canonical (the I-2 shape check refuses a
    symlink on its path), and `prepare-checkout` resolves the PATH prefix:
    the hook declares DEV_VENV, its PATH prefix and WFC_TEST_INPUTS
    canonically even when it is handed symlinked locations."""
    alias = selfdev["root"] / "alias-home"
    alias.symlink_to(selfdev["home"])
    linked_bundle = alias / selfdev["bundle"].relative_to(selfdev["home"])
    linked_scratch = alias / selfdev["scratch"].relative_to(selfdev["home"])
    stdout = _hook_stdout(selfdev, scratch=linked_scratch,
                          environ={**selfdev["operator"], "WFC_TEST_INPUTS": str(linked_bundle)})
    prepend, declarations = P.parse_hook_declarations(stdout)
    venv = selfdev["scratch"] / "venv"
    assert declarations["DEV_VENV"] == str(venv) and prepend == f"{venv}/bin"
    assert declarations["WFC_TEST_INPUTS"] == str(selfdev["bundle"])


def test_the_reference_passes_every_check_against_the_hooks_launch_environment(selfdev):
    launch = _launch_environment(selfdev)
    venv = selfdev["scratch"] / "venv"
    assert launch["PATH"].startswith(f"{venv}/bin:")
    configuration = resolve_execution(_reference_configuration(), {}, PHASES).configuration
    plan = resolve_development_environment(
        configuration.development_environment, phase="implement", launch_environment=launch)
    assert [(item.name, str(item.path)) for item in plan.resources] == [
        ("test-inputs", str(selfdev["bundle"])), ("venv", str(venv))]
    assert [(check.name, check.outcome) for check in plan.checks] == [
        ("WFC_TEST_INPUTS", StoreSelectionOutcome.EQUAL), ("WFC_TEST_PROFILE", StoreSelectionOutcome.EQUAL),
        ("entry 1", StoreSelectionOutcome.PREFIX)]
    lines = lifecycle.development_prelaunch_lines(
        configuration, repository=selfdev["checkout"], run_state=selfdev["state"], environ=launch)
    assert lines == [
        "development resources resolved against this launch environment (phases broad_review, correct, "
        "focused_review, implement; re-checked at every dispatch):",
        f"  test-inputs: {selfdev['bundle']} (directory, from $WFC_TEST_INPUTS, read-only)",
        f"  venv: {venv} (directory, from $DEV_VENV, read-only)",
        "  shared WFC_TEST_INPUTS: equals the launch environment",
        "  shared WFC_TEST_PROFILE: equals the launch environment",
        f"  path_prepend entry 1 {venv}/bin: the launch PATH begins with it in this position",
    ]


@pytest.mark.parametrize("change, message", [
    ({"DEV_VENV": None},
     "development resource venv: the launch environment does not set DEV_VENV (its path_from); the operator "
     "supplies the host path there, normally by sourcing the checkout's launch-env.sh"),
    ({"WFC_TEST_PROFILE": "cp312-linux-x86_64"},
     "store selection differs from the launch environment the gates inherit: shared WFC_TEST_PROFILE: "
     "resolves to 'cp313-linux-x86_64', which differs from the launch environment's value"),
    ({"WFC_TEST_PROFILE": None},
     "store selection differs from the launch environment the gates inherit: shared WFC_TEST_PROFILE: "
     "the launch environment does not set it, so the gates would not see it"),
])
def test_a_launch_environment_that_does_not_match_is_refused_by_name(selfdev, change, message):
    """A pre-S7 hook (no DEV_VENV) or a shell with another profile is
    refused before authorization, naming the variable."""
    launch = _launch_environment(selfdev)
    for name, value in change.items():
        if value is None:
            del launch[name]
        else:
            launch[name] = value
    configuration = resolve_execution(_reference_configuration(), {}, PHASES).configuration
    with pytest.raises(DevelopmentEnvironmentError) as refusal:
        resolve_development_environment(configuration.development_environment, phase="implement",
                                        launch_environment=launch)
    assert str(refusal.value) == message
    with pytest.raises(lifecycle.LifecycleError) as caught:
        lifecycle.development_prelaunch_lines(
            configuration, repository=selfdev["checkout"], run_state=selfdev["state"], environ=launch)
    assert caught.value.classification == "refused_prelaunch"
    assert str(caught.value) == (
        f"the development environment cannot be provided from this launch environment: {message}")


# -- what Claude may read under direct -------------------------------------------

def _readable(settings: dict, path: Path, home: Path) -> bool:
    """Claude's sandbox read rule as the generated settings state it: a path
    under a ``denyRead`` entry (``~/`` is the home directory) is unreadable
    unless it lies under an ``allowRead`` entry, which takes precedence."""
    filesystem = settings["sandbox"]["filesystem"]

    def under(candidate: Path, entry: str) -> bool:
        root = home if entry == "~/" else Path(entry)
        return candidate == root or root in candidate.parents

    denied = any(under(path, entry) for entry in filesystem["denyRead"])
    return not denied or any(under(path, entry) for entry in filesystem["allowRead"])


def test_a_real_venv_under_the_home_directory_is_readable_in_claudes_direct_settings(selfdev):
    """The venv's own files, its links and the base interpreter they resolve
    to are readable under the settings generated for the resolved
    declaration; nothing writable is added."""
    venv = selfdev["scratch"] / "venv"
    subprocess.run((sys.executable, "-m", "venv", "--without-pip", str(venv)), check=True, capture_output=True)
    bundle = selfdev["bundle"]
    configuration = _reference_configuration()
    launch = {"DEV_VENV": str(venv), "WFC_TEST_INPUTS": str(bundle), "WFC_TEST_PROFILE": PROFILE,
              "PATH": f"{venv}/bin:/usr/bin:/bin"}
    plan = resolve_development_environment(configuration.development_environment, phase="implement",
                                           launch_environment=launch)
    scratch = str(selfdev["scratch"] / "tmp" / "wfc-claude-area")
    request = AgentExecutionRequest(Invocation("RUN-S", "H001", "INV-S"), "prompt", selfdev["checkout"],
                                    ROUTING_RESULT_ENVELOPE_CONTRACT, 30, permitted_routes=("broad_review",))
    settings = ClaudeCliAdapter._settings(request, scratch, tuple(str(path) for path in plan.readable_paths))
    home = selfdev["home"]
    assert settings["sandbox"]["filesystem"]["allowWrite"] == [scratch]
    for entry in (venv, *venv.rglob("*"), bundle):
        assert _readable(settings, entry, home), entry
    # Each link in the venv resolves inside it or to the base interpreter --
    # never to the interpreter of a venv the creating python3 ran from.
    base = Path(os.path.realpath(sys.base_prefix))
    for link in (item for item in venv.rglob("*") if item.is_symlink()):
        target = Path(os.path.realpath(link))
        assert target == venv or venv in target.parents or base in target.parents, (link, target)
        assert _readable(settings, target, home), target
    assert base in Path(os.path.realpath(venv / "bin" / "python")).parents
    # Without the declaration the same settings hide the venv: the gap S7 closes.
    plain = ClaudeCliAdapter._settings(request, scratch)
    assert not _readable(plain, venv / "pyvenv.cfg", home)
    assert not _readable(plain, bundle, home)


# -- no cache outside the work area ---------------------------------------------

_PROJECT = {
    "pyproject.toml": "[tool.pytest.ini_options]\ntestpaths = [\"tests\"]\n\n[tool.ruff]\nline-length = 100\n",
    "pkg/__init__.py": "",
    "pkg/mod.py": "def double(value):\n    return 2 * value\n",
    "tests/test_mod.py": "from pkg.mod import double\n\n\ndef test_double():\n    assert double(2) == 4\n",
    "tests/test_scratch.py": "def test_scratch(tmp_path):\n    (tmp_path / \"note.txt\").write_text(\"x\")\n",
}


def _project(root: Path) -> Path:
    for relative, text in _PROJECT.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def _entries(root: Path) -> set[str]:
    return {str(path.relative_to(root)) for path in root.rglob("*")}


def _run_tools(checkout: Path, environment: dict[str, str]) -> None:
    for argv in ((sys.executable, "-c", "import pkg.mod"), (sys.executable, "-m", "pytest", "-q"),
                 (sys.executable, "-m", "ruff", "check", ".")):
        completed = subprocess.run(argv, cwd=checkout, env=environment, capture_output=True, text=True,
                                   timeout=120)
        assert completed.returncode == 0, (argv, completed.stdout, completed.stderr)


def _base_environment(root: Path, work: Path) -> dict[str, str]:
    """What the Claude composition gives a Bash command besides the consumer
    part: PATH, a fixture home and the work area as the temporary directory."""
    home = root / "home"
    home.mkdir(exist_ok=True)
    (work / "tmp").mkdir(parents=True, exist_ok=True)
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "TMPDIR": str(work / "tmp")}


def _consumer_environment(root: Path, work: Path) -> dict[str, str]:
    """The reference's resolved consumer variables, ``{work}`` replaced by
    ``work``, against a minimal launch environment that passes its checks."""
    venv, bundle = root / "venv", root / "inputs"
    (venv / "bin").mkdir(parents=True)
    bundle.mkdir()
    plan = resolve_development_environment(
        _reference_configuration().development_environment, phase="implement",
        launch_environment={"DEV_VENV": str(venv), "WFC_TEST_INPUTS": str(bundle), "WFC_TEST_PROFILE": PROFILE,
                            "PATH": f"{venv}/bin:/usr/bin"})
    return dict(plan.consumer_environment(str(work)))


def test_the_declared_environment_writes_no_cache_outside_the_work_area(tmp_path: Path):
    """An import, a nested pytest and ruff, run with the reference's resolved
    consumer environment, leave the checkout and the home directory exactly
    as they were; their caches, and pytest's temporary base, are in the work
    area."""
    root = tmp_path.resolve()
    checkout = _project(root / "checkout")
    work = root / "work"
    environment = {**_base_environment(root, work), **_consumer_environment(root, work)}
    assert environment["PYTHONPYCACHEPREFIX"] == f"{work}/pycache"
    # PYTHONDONTWRITEBYTECODE=1 is the primary prevention (no bytecode file at all);
    # this test exercises the prefix, its fallback, so it takes the variable away.
    assert environment.pop("PYTHONDONTWRITEBYTECODE") == "1"
    # `{work}` inside a longer value is substituted in place.
    assert environment["PYTEST_ADDOPTS"] == f"-p no:cacheprovider --basetemp={work}/pytest"
    before = _entries(checkout)
    _run_tools(checkout, environment)
    assert _entries(checkout) == before
    assert _entries(root / "home") == set()
    cached = {path.name for path in (work / "pycache").rglob("*.pyc")}
    assert any(name.startswith("mod.") for name in cached)
    assert any(name.startswith("test_mod.") and "pytest" in name for name in cached)  # pytest's rewrite
    assert (work / "ruff-cache").is_dir()
    assert (work / "pytest" / "test_scratch0" / "note.txt").is_file()
    assert not list((work / "tmp").glob("pytest-of-*"))


def test_the_declared_basetemp_lets_this_suite_run_where_the_work_area_is_under_tmp(tmp_path: Path):
    """Under ``boundary: bubblewrap`` the work area, and with it ``TMPDIR``,
    is ``/tmp/s``, and ``tests/conftest.py`` refuses a ``TMPDIR`` under
    ``/tmp`` (the S8 live qualification's friction). The declared
    ``--basetemp`` places pytest's base in the work area instead, which the
    conftest leaves to pytest. Proven with this repository's own conftest
    and its temporary-storage probe."""
    root = tmp_path.resolve()
    work = root / "work"
    work.mkdir()
    addopts = _consumer_environment(root, work)["PYTEST_ADDOPTS"]
    marker = root / "basetemp"
    # Never inherit this run's own PYTEST_* or temporary variables: a nested
    # pytest with the outer --basetemp would reset the outer run's base.
    inherited = {name: value for name, value in os.environ.items()
                 if not name.startswith("PYTEST_") and name not in ("TMPDIR", "TMP", "TEMP")}
    environment = {**inherited, "TMPDIR": "/tmp", "WFC_TEMP_PROBE": str(marker)}
    argv = (sys.executable, "-m", "pytest", "--wfc-partial", "-q", "-s", "-p", "no:cacheprovider",
            str(REPOSITORY / "tests" / "unit" / "test_pytest_temp_storage.py"), "-k", "temp_storage_probe")

    def run(extra: dict[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run(argv, cwd=REPOSITORY, env={**environment, **extra}, capture_output=True, text=True,
                              timeout=120)

    refused = run({})
    assert refused.returncode != 0
    assert "scratch must be a directory outside /tmp" in refused.stdout + refused.stderr
    assert not marker.exists()
    passed = run({"PYTEST_ADDOPTS": addopts})
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert Path(marker.read_text()) == work / "pytest"


def test_without_the_agent_only_variables_the_same_tools_write_into_the_checkout(tmp_path: Path):
    """The control: the previous test detects a regression, because these
    tools do write bytecode and caches into the checkout by default."""
    root = tmp_path.resolve()
    checkout = _project(root / "checkout")
    before = _entries(checkout)
    _run_tools(checkout, _base_environment(root, root / "work"))
    created = _entries(checkout) - before
    assert {"pkg/__pycache__", "tests/__pycache__", ".pytest_cache", ".ruff_cache"} <= created
