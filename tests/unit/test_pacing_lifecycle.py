"""FTR-WFC-DETERMINISTIC-PACING, slice C1: the launch side of the pacing interval.

``wfc run --min-dispatch-interval-seconds``, its precedence (flag, then the
``min_dispatch_interval_seconds`` Consumer Config key, then absent), the
admission refusal of an inadmissible interval before anything is created, the
value on the engine's argv for the first launch and for a continuation, and the
FTR's own status line. The engine is a recording stub that hands over to the
repository's existing fake engine, so no provider and no real engine runs; the
pacing wait itself is covered at engine level in ``test_operator.py`` with an
injected clock.

The rule of the slice: no test calls sleep. ``test_pacing.py`` reads this
module's syntax tree to keep it that way.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from workflow_coordinator.frontdoor import journal as J
from workflow_coordinator.frontdoor import lifecycle as L
from workflow_coordinator.frontdoor.cli import main as cli_main
from workflow_coordinator.pacing import INTERVAL_FLAG

pytestmark = pytest.mark.ftr("FTR-WFC-DETERMINISTIC-PACING")

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "bp4"
FAKE_PROVIDER = FIXTURES / "fake_provider.py"
FAKE_ENGINE = FIXTURES / "fake_engine.py"
FTR_RECORD = ROOT / "docs" / "backlog" / "FTR-WFC-DETERMINISTIC-PACING.adoc"

_WORKER_OVERRIDE_FLAGS = [
    "--execution-override", "implement.adapter=codex_cli",
    "--execution-override", "implement.model=fixture-model",
    "--execution-override", "implement.reasoning=medium",
]
_OVERRIDES = {"implement": {"adapter": "codex_cli", "model": "fixture-model", "reasoning": "medium"}}


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _restore_engine_command():
    original = L._ENGINE_COMMAND
    yield
    L._ENGINE_COMMAND = original


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "xdg-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home / "wfc"


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks" / "check.sh"
    check.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable consumer repository")
    assert cli_main([
        "init", "--repository", str(repo), "--scope-ceiling", "src", "--boundary", "direct",
        "--evidence-repository", str(repo.parent / "evidence-repo"),
    ]) == 0
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repo


def _commit_config_line(repository: Path, line: str) -> None:
    config = repository / L.DEFAULT_CONFIG_PATH
    config.write_text(config.read_text() + f"\n{line}\n")
    git(repository, "add", L.DEFAULT_CONFIG_PATH)
    git(repository, "commit", "-q", "-m", "test: set a pacing interval default")


def _write_request(repository: Path, path: Path) -> Path:
    head = git(repository, "rev-parse", "HEAD")
    data = {
        "schema_version": 1, "commission_id": "pace-smoke", "work_item_id": "WI-PACE-SMOKE",
        "authority_source": "test authorizes this bounded lifecycle.",
        "program": {"id": "simple", "revision": "v1"},
        "task": {
            "title": "bounded smoke task", "body": "exercise the pacing launch path",
            "acceptance": "task-check passes", "withheld_authority": "none beyond scope",
            "escalation_default": "stop on ambiguity",
        },
        "scope": ["src"], "personas": {"worker": "Bounded worker persona."},
        "evidence": {"argv": ["sh", "checks/check.sh"], "timeout_seconds": 60},
        "max_autonomous_hops": 3, "durable_artifacts": {},
        "guidance": {"path": "GUIDANCE.md", "source_commit": head},
    }
    path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    return path


def _recording_engine(tmp_path: Path) -> tuple[Path, Path]:
    """An engine stand-in that records the argv it was handed, then hands over
    to the repository's own fake engine (which does not know the new flag, so
    the flag and its value are removed from what the fake engine sees)."""

    record = tmp_path / "engine-argv.json"
    stub = tmp_path / "recording-engine.py"
    stub.write_text(
        "import json, runpy, sys\n"
        "argv = sys.argv[1:]\n"
        f"open({str(record)!r}, 'w', encoding='utf-8').write(json.dumps(argv))\n"
        f"flag = {INTERVAL_FLAG!r}\n"
        "if flag in argv:\n"
        "    index = argv.index(flag)\n"
        "    del argv[index:index + 2]\n"
        f"sys.argv = [{str(FAKE_ENGINE)!r}, *argv]\n"
        f"runpy.run_path({str(FAKE_ENGINE)!r}, run_name='__main__')\n",
        encoding="utf-8",
    )
    return stub, record


def _launch(repository: Path, tmp_path: Path, *extra: str) -> tuple[int, list[str] | None]:
    """``wfc run`` through the CLI; returns the exit code and the engine's argv."""

    stub, record = _recording_engine(tmp_path)
    request_path = _write_request(repository, tmp_path / "request.yaml")
    os.environ["WFC_FAKE_ENGINE_MODE"] = "awaiting_human"
    L._ENGINE_COMMAND = (sys.executable, str(stub))
    code = cli_main([
        "run", "--repository", str(repository), "--request", str(request_path),
        "--executable", str(FAKE_PROVIDER), "--yes", *_WORKER_OVERRIDE_FLAGS, *extra,
    ])
    return code, (json.loads(record.read_text()) if record.exists() else None)


def _journal(repository: Path) -> J.Journal:
    return J.Journal(J.checkout_directory(J.canonical_checkout(repository)) / "journal.jsonl")


def _value_after(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


# --------------------------------------------------------------------------
# The flag and its precedence: flag, then the config key, then absent.
# --------------------------------------------------------------------------

def test_the_run_command_parses_the_flag_and_defaults_to_no_pacing():
    assert L._parse_run_args(["--request", "r.yaml"]).min_dispatch_interval_seconds is None
    parsed = L._parse_run_args(["--request", "r.yaml", INTERVAL_FLAG, "120"])
    assert parsed.min_dispatch_interval_seconds == 120.0 and isinstance(
        parsed.min_dispatch_interval_seconds, float
    )


def test_the_flag_help_states_its_precedence_and_that_it_is_a_cadence_not_a_budget(capsys):
    with pytest.raises(SystemExit):
        L._parse_run_args(["--help"])
    parser_help = " ".join(capsys.readouterr().out.split())
    assert "--min-dispatch-interval-seconds" in parser_help
    assert "this flag, then the min_dispatch_interval_seconds key in .wfc/config.yaml, then no pacing" in parser_help
    assert "a cadence, not a budget" in parser_help and "3600" in parser_help


def test_without_the_flag_or_the_key_the_authorization_and_the_engine_argv_are_unchanged(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """AC-C1-1 at the launch seam."""

    code, argv = _launch(repository, tmp_path)

    assert code == L.EXIT_CODES["awaiting_human"]
    assert "min_dispatch_interval_seconds" not in _journal(repository).latest(("authorized",)).data
    assert INTERVAL_FLAG not in argv
    assert _value_after(argv, "--timeout-seconds") == str(L.DEFAULT_HOP_TIMEOUT_SECONDS)
    assert argv[-2] == "--executable"
    intent = _journal(repository).latest(("launch_intent",)).data["argv"]
    assert INTERVAL_FLAG not in intent
    assert intent[2:] == argv, "the journalled argv is the argv the engine received"


def test_the_config_key_applies_when_the_flag_is_absent(
    repository: Path, tmp_path: Path, state_home: Path,
):
    _commit_config_line(repository, "min_dispatch_interval_seconds: 90")

    code, argv = _launch(repository, tmp_path)

    assert code == L.EXIT_CODES["awaiting_human"]
    assert _journal(repository).latest(("authorized",)).data["min_dispatch_interval_seconds"] == 90.0
    assert _value_after(argv, INTERVAL_FLAG) == "90.0"


def test_the_flag_overrides_the_config_key(repository: Path, tmp_path: Path, state_home: Path):
    _commit_config_line(repository, "min_dispatch_interval_seconds: 90")

    code, argv = _launch(repository, tmp_path, INTERVAL_FLAG, "45")

    assert code == L.EXIT_CODES["awaiting_human"]
    assert _journal(repository).latest(("authorized",)).data["min_dispatch_interval_seconds"] == 45.0
    assert _value_after(argv, INTERVAL_FLAG) == "45.0"
    assert argv.count(INTERVAL_FLAG) == 1


def test_the_flag_alone_applies_when_the_config_has_no_key(
    repository: Path, tmp_path: Path, state_home: Path,
):
    code, argv = _launch(repository, tmp_path, INTERVAL_FLAG, "3600")

    assert code == L.EXIT_CODES["awaiting_human"]
    assert _value_after(argv, INTERVAL_FLAG) == "3600.0"


def test_the_interval_is_an_operating_number_beside_the_timeout_and_not_part_of_the_envelope(
    repository: Path, tmp_path: Path, state_home: Path,
):
    """D6(a): two launches of the same Commission, paced differently, authorize
    the same execution envelope."""

    # A second checkout of the same repository, made before either launch
    # commits anything, so both launch the same Commission.
    second = tmp_path / "second"
    second.mkdir()
    other = second / "paced-consumer-repo"
    subprocess.run(("git", "clone", "-q", str(repository), str(other)), check=True)
    git(other, "config", "user.email", "consumer@example.invalid")
    git(other, "config", "user.name", "Consumer test")

    code, argv = _launch(repository, tmp_path)
    assert code == L.EXIT_CODES["awaiting_human"] and INTERVAL_FLAG not in argv
    plain = _journal(repository).latest(("authorized",)).data["envelope_digest"]

    # The second launch's own exit code is not the point here (both Runs
    # archive to one Evidence repository under the config's repository name,
    # so the second archive step refuses); what it authorized is.
    _, argv = _launch(other, second, INTERVAL_FLAG, "120")
    assert argv is not None and INTERVAL_FLAG in argv
    paced = _journal(other).latest(("authorized",)).data["envelope_digest"]

    assert paced == plain


# --------------------------------------------------------------------------
# DP-7 / AC-C1-6: refused by name at admission, before anything is created.
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("value", "name"),
    [
        ("3601", "pacing_interval_above_cap"),
        ("86400", "pacing_interval_above_cap"),
        ("0", "pacing_interval_not_positive"),
        ("-1", "pacing_interval_not_positive"),
        ("nan", "pacing_interval_not_finite"),
        ("inf", "pacing_interval_not_finite"),
    ],
)
def test_an_inadmissible_flag_is_refused_by_name_before_anything_is_created_or_charged(
    repository: Path, tmp_path: Path, state_home: Path, capsys, value, name,
):
    head = git(repository, "rev-parse", "HEAD")

    code, argv = _launch(repository, tmp_path, INTERVAL_FLAG, value)

    assert code == L.EXIT_CODES["refused_prelaunch"]
    assert f"{name}: " in capsys.readouterr().err
    assert argv is None, "the engine was launched"
    assert git(repository, "rev-parse", "HEAD") == head
    assert not state_home.exists(), "a state directory was created before the refusal"


def test_an_inadmissible_config_key_is_refused_by_name_before_anything_is_created(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    _commit_config_line(repository, "min_dispatch_interval_seconds: 5000")

    code, argv = _launch(repository, tmp_path)

    assert code == L.EXIT_CODES["refused_prelaunch"]
    assert "min_dispatch_interval_seconds: pacing_interval_above_cap: " in capsys.readouterr().err
    assert argv is None and not state_home.exists()


def test_an_inadmissible_config_key_is_a_bad_config_whatever_the_flag_says(
    repository: Path, tmp_path: Path, state_home: Path, capsys,
):
    """The config is parsed again by the compile step, so a bad key is a bad
    config even when a valid flag would have taken precedence: nothing is
    launched."""

    _commit_config_line(repository, "min_dispatch_interval_seconds: 0")

    code, argv = _launch(repository, tmp_path, INTERVAL_FLAG, "60")

    assert code != L.EXIT_CODES["awaiting_human"]
    assert argv is None
    assert "pacing_interval_not_positive" in capsys.readouterr().err


def test_the_library_entry_refuses_an_inadmissible_interval_before_creating_a_checkout_directory(
    repository: Path, tmp_path: Path, state_home: Path,
):
    request_path = _write_request(repository, tmp_path / "request.yaml")
    for bad in (0, -2.0, float("nan"), float("inf"), 3600.5):
        inputs = L.RunInputs(
            repository=repository, config_path=L.DEFAULT_CONFIG_PATH, request_path=request_path,
            target_dir=None, overrides=_OVERRIDES, executable=str(FAKE_PROVIDER),
            hop_timeout_seconds=60.0, confirm=lambda a, b: True, min_dispatch_interval_seconds=bad,
        )
        with pytest.raises(L.LifecycleError, match="pacing_interval_") as excinfo:
            L.run_lifecycle(inputs)
        assert excinfo.value.classification == "refused_prelaunch"
    assert not state_home.exists()


# --------------------------------------------------------------------------
# The value on both engine argvs: a first launch and a continuation.
# --------------------------------------------------------------------------

def test_both_engine_argvs_carry_the_authorized_interval_and_stay_identical_without_one(
    repository: Path, tmp_path: Path, state_home: Path,
):
    code, argv = _launch(repository, tmp_path, INTERVAL_FLAG, "75")
    assert code == L.EXIT_CODES["awaiting_human"]
    journal = _journal(repository)
    checkout_dir = J.checkout_directory(J.canonical_checkout(repository))
    authorized = journal.latest(("authorized",))
    prelaunch = journal.latest(("prelaunch_passed",))
    committed = journal.latest(("commission_committed",))

    first = L._engine_argv(repository, checkout_dir, authorized, prelaunch, committed)
    again = L._continuation_engine_argv(
        repository, checkout_dir, authorized, prelaunch, current_head=committed.data["commit"],
    )

    assert _value_after(first, INTERVAL_FLAG) == "75.0" and first.count(INTERVAL_FLAG) == 1
    assert _value_after(again, INTERVAL_FLAG) == "75.0" and again.count(INTERVAL_FLAG) == 1
    assert again[-1] == "--continue-existing"
    assert first == journal.latest(("launch_intent",)).data["argv"]
    # Without the interval, the argvs are the same lists with the pair removed.
    unpaced = SimpleNamespace(data={
        key: value for key, value in authorized.data.items() if key != "min_dispatch_interval_seconds"
    })
    plain_first = L._engine_argv(repository, checkout_dir, unpaced, prelaunch, committed)
    plain_again = L._continuation_engine_argv(
        repository, checkout_dir, unpaced, prelaunch, current_head=committed.data["commit"],
    )
    assert INTERVAL_FLAG not in plain_first and INTERVAL_FLAG not in plain_again
    pair = first.index(INTERVAL_FLAG)
    assert first[:pair] + first[pair + 2:] == plain_first
    pair = again.index(INTERVAL_FLAG)
    assert again[:pair] + again[pair + 2:] == plain_again


def test_the_pacing_argv_is_read_from_the_authorization_record_alone():
    assert L._pacing_argv(SimpleNamespace(data={})) == []
    assert L._pacing_argv(SimpleNamespace(data={"min_dispatch_interval_seconds": None})) == []
    assert L._pacing_argv(SimpleNamespace(data={"min_dispatch_interval_seconds": 12.5})) == [
        INTERVAL_FLAG, "12.5",
    ]


# --------------------------------------------------------------------------
# The shipped skill reference names the key beside the one it mirrors.
# --------------------------------------------------------------------------

def test_the_skill_setup_reference_names_the_key_in_the_paragraph_after_hop_timeout_seconds():
    setup = ROOT / "src" / "workflow_coordinator" / "agent_skill" / "wfc" / "references" / "setup.md"
    text = setup.read_text(encoding="utf-8")
    paragraphs = [" ".join(block.split()) for block in text.split("\n\n")]
    [timeout] = [i for i, block in enumerate(paragraphs) if "`hop_timeout_seconds`" in block]
    block = paragraphs[timeout]
    assert "`min_dispatch_interval_seconds`" in block, "the key is not beside hop_timeout_seconds"
    assert "`wfc run --min-dispatch-interval-seconds`" in block
    assert "cadence, not a budget" in block and "3600" in block and "no pacing" in block


# --------------------------------------------------------------------------
# The record of the capability states what is and is not done.
# --------------------------------------------------------------------------

def test_the_ftr_status_line_records_the_implementation_honestly():
    text = FTR_RECORD.read_text(encoding="utf-8")
    status = text.split("Status::", 1)[1].split("Current controlling source::", 1)[0]
    flat = " ".join(status.replace("*", "").split())
    assert "C1" in flat and "implemented" in flat
    assert "live qualification" in flat and "open" in flat
    assert "C2" in flat and "not started" in flat
    assert "nothing implemented" not in flat, "the proposal's status line was left standing"
