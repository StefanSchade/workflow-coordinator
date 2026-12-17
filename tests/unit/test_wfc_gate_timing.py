import importlib.util
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "wfc_gate_timing", Path(__file__).resolve().parents[2] / "scripts/wfc_gate_timing.py"
)
timing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(timing)

COMMIT = "0123456789abcdef0123456789abcdef01234567"


class FakeClock:
    """Deterministic wall clock and monotonic clock; each gate takes its scripted time."""

    def __init__(self):
        self.now = 100.0
        self.wall = 0

    def monotonic(self):
        return self.now

    def wall_clock(self):
        self.wall += 1
        return f"2026-12-17T10:00:{self.wall:02d}.000000Z"


def scripted_gates(clock, outcomes):
    calls = []

    def run_gate(make, gate, cwd):
        calls.append((make, gate, cwd))
        exit_code, seconds = outcomes[gate]
        clock.now += seconds
        return exit_code

    return run_gate, calls


def read_lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_runs_every_gate_in_order_and_appends_one_line_each_plus_a_summary(tmp_path):
    clock = FakeClock()
    run_gate, calls = scripted_gates(clock, {"lint": (0, 2.5), "test": (0, 40.0)})
    output = tmp_path / "out" / "timing.jsonl"

    exit_code = timing.run_gates(
        ["lint", "test"], output, run_ref="RUN-1", cwd=tmp_path, run_gate=run_gate,
        read_commit=lambda cwd: COMMIT, wall_clock=clock.wall_clock, monotonic=clock.monotonic,
    )

    assert exit_code == 0
    assert calls == [("make", "lint", tmp_path), ("make", "test", tmp_path)]
    lines = read_lines(output)
    assert lines == [
        {
            "schema_version": 1, "record": "gate", "gate": "lint",
            "started_at": "2026-12-17T10:00:02.000000Z", "duration_seconds": 2.5,
            "exit_code": 0, "commit": COMMIT, "run_ref": "RUN-1",
        },
        {
            "schema_version": 1, "record": "gate", "gate": "test",
            "started_at": "2026-12-17T10:00:03.000000Z", "duration_seconds": 40.0,
            "exit_code": 0, "commit": COMMIT, "run_ref": "RUN-1",
        },
        {
            "schema_version": 1, "record": "summary", "gates": ["lint", "test"],
            "started_at": "2026-12-17T10:00:01.000000Z", "duration_seconds": 42.5,
            "exit_code": 0, "commit": COMMIT, "run_ref": "RUN-1",
        },
    ]


def test_a_failing_gate_does_not_stop_the_pass_and_its_code_is_returned_first(tmp_path):
    clock = FakeClock()
    run_gate, calls = scripted_gates(
        clock, {"lint": (2, 1.0), "test": (0, 3.0), "docs-render": (1, 1.0)}
    )
    output = tmp_path / "timing.jsonl"

    exit_code = timing.run_gates(
        ["lint", "test", "docs-render"], output, run_gate=run_gate,
        read_commit=lambda cwd: COMMIT, wall_clock=clock.wall_clock, monotonic=clock.monotonic,
    )

    assert exit_code == 2
    assert [gate for _, gate, _ in calls] == ["lint", "test", "docs-render"]
    lines = read_lines(output)
    assert [line["exit_code"] for line in lines] == [2, 0, 1, 2]
    assert lines[-1]["record"] == "summary"
    assert all(line["run_ref"] is None for line in lines)


def test_lines_are_appended_to_an_existing_record_and_commit_may_be_unreadable(tmp_path):
    output = tmp_path / "timing.jsonl"
    output.write_text('{"earlier":"pass"}\n', encoding="utf-8")
    clock = FakeClock()
    run_gate, _ = scripted_gates(clock, {"lint": (0, 1.0)})

    timing.run_gates(
        ["lint"], output, run_gate=run_gate, read_commit=lambda cwd: None,
        wall_clock=clock.wall_clock, monotonic=clock.monotonic,
    )

    lines = read_lines(output)
    assert lines[0] == {"earlier": "pass"}
    assert [line["record"] for line in lines[1:]] == ["gate", "summary"]
    assert all(line["commit"] is None for line in lines[1:])


@pytest.mark.parametrize("gate", ["", "-k", "--jobs", "VAR=1", "two words"])
def test_options_and_assignments_are_refused_before_anything_runs(tmp_path, gate):
    called = []
    output = tmp_path / "timing.jsonl"
    with pytest.raises(Exception, match="not a plain make gate"):
        timing.run_gates(
            ["lint", gate], output, run_gate=lambda *args: called.append(args) or 0,
            read_commit=lambda cwd: COMMIT,
        )
    assert called == []
    assert not output.exists()
    with pytest.raises(SystemExit):
        timing.main(["--output", str(output), gate])
    assert not output.exists()


def test_signal_and_not_started_exit_codes(tmp_path, monkeypatch):
    assert timing.process_exit_status(-15) == 143
    assert timing.process_exit_status(2) == 2

    def missing(*args, **kwargs):
        raise FileNotFoundError("make")

    monkeypatch.setattr(timing.subprocess, "run", missing)
    assert timing.run_make_gate("make", "lint", tmp_path) == timing.MAKE_NOT_STARTED
    assert timing.checked_commit(tmp_path) is None


@pytest.mark.skipif(
    shutil.which("make") is None or shutil.which("git") is None,
    reason="needs make and git",
)
def test_end_to_end_with_real_make_and_git(tmp_path, capfd):
    repository = tmp_path / "repo"
    repository.mkdir()
    (repository / "Makefile").write_text(
        "ok:\n\t@echo gate-ok-output\nbad:\n\t@exit 3\nlater:\n\t@touch later.ran\n",
        encoding="utf-8",
    )
    for args in (
        ("init", "-q"),
        ("config", "user.email", "fixture@example.invalid"),
        ("config", "user.name", "Fixture"),
        ("add", "Makefile"),
        ("commit", "-q", "-m", "test: fixture"),
    ):
        subprocess.run(("git", "-C", str(repository), *args), check=True)
    head = subprocess.run(
        ("git", "-C", str(repository), "rev-parse", "HEAD"),
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    output = tmp_path / "timing.jsonl"

    status = timing.main(
        ["--output", str(output), "--directory", str(repository), "--run-ref", "pass-7",
         "ok", "bad", "later"]
    )

    # make reports a failed recipe as exit 2; the later gate still ran.
    assert status == 2
    assert (repository / "later.ran").exists()
    # The gate's own output reaches the terminal unchanged, not the record.
    assert "gate-ok-output" in capfd.readouterr().out
    assert "gate-ok-output" not in output.read_text(encoding="utf-8")
    lines = read_lines(output)
    assert [(line["record"], line.get("gate"), line["exit_code"]) for line in lines] == [
        ("gate", "ok", 0), ("gate", "bad", 2), ("gate", "later", 0), ("summary", None, 2),
    ]
    for line in lines:
        assert line["commit"] == head and line["run_ref"] == "pass-7"
        started = datetime.fromisoformat(line["started_at"].replace("Z", "+00:00"))
        assert started.tzinfo == timezone.utc
        assert line["duration_seconds"] >= 0
    # Microsecond rounding of each figure aside, the pass spans its gates.
    gate_total = sum(line["duration_seconds"] for line in lines[:-1])
    assert lines[-1]["duration_seconds"] >= gate_total - 1e-5
