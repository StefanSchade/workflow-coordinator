"""Bounded acceptance for carve-out A2 evidence command authority."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from workflow_coordinator import evidence
from workflow_coordinator.adapter import AgentExecutionOutcome
from workflow_coordinator.evidence import (
    CWD_POLICY,
    ENVIRONMENT_POLICY,
    PRODUCTION_EVIDENCE_RUNNER,
    EvidencePreparationError,
    authored_argv_digest,
    observation_error,
    prepare_evidence_commands,
    resolve_executable,
    snapshot_environment,
)
from workflow_coordinator.model import (
    COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS,
    EvidenceCommand,
    RunStatus,
)
from workflow_coordinator.operator import (
    OperatorPreflightError,
    _selected_evidence_names,
)
from workflow_coordinator.persistence import observation_to_data
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.serialization import (
    ValidationError,
    repository_policy_from_yaml,
    workflow_profile_from_yaml,
)
from workflow_coordinator.vertical import run_one_hop
from tests.support import (
    phase,
    prepared_evidence,
    profile,
    route,
    run_for,
    simulated_observation,
)

pytestmark = pytest.mark.ftr("FTR-AGENT-WORKFLOW-COORDINATOR-P5")


def policy_data() -> dict[str, object]:
    return {
        "schema_version": 3,
        "policy_id": "a2",
        "revision": "r1",
        "scope": ["repo"],
        "governance_paths": ["governance"],
        "work_item_scope_ceiling": ["payload.txt"],
        "max_autonomous_hops": 1,
        "actions": ["edit", "commit"],
        "evidence_commands": {
            "check": {"argv": ["git", "--version"], "timeout_seconds": 10}
        },
    }


def load_policy(data: dict[str, object]):
    return repository_policy_from_yaml(yaml.safe_dump(data, sort_keys=False))


def test_v3_accepts_valid_and_explicit_empty_command_mapping():
    assert load_policy(policy_data()).evidence_commands["check"] == EvidenceCommand(
        ("git", "--version"), 10
    )
    empty = policy_data()
    empty["evidence_commands"] = {}
    assert load_policy(empty).evidence_commands == {}


@pytest.mark.parametrize("version", [1, 2])
def test_old_policy_versions_require_v3_migration(version):
    data = policy_data()
    data["schema_version"] = version
    with pytest.raises(ValidationError, match=rf"schema_version {version}.*migration.*3"):
        load_policy(data)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda data: data.pop("evidence_commands"), "missing fields: evidence_commands"),
        (lambda data: data.update(extra=True), "unknown fields: extra"),
        (
            lambda data: data["evidence_commands"]["check"].pop("argv"),
            "missing fields: argv",
        ),
        (
            lambda data: data["evidence_commands"]["check"].update(shell=True),
            "unknown fields: shell",
        ),
    ],
)
def test_policy_and_command_fields_are_exact(mutate, message):
    data = policy_data()
    mutate(data)
    with pytest.raises(ValidationError, match=message):
        load_policy(data)


def test_duplicate_command_key_is_rejected():
    text = yaml.safe_dump(policy_data(), sort_keys=False).replace(
        "  check:\n", "  check:\n", 1
    )
    duplicate = text + "  check:\n    argv: [git]\n    timeout_seconds: 1\n"
    with pytest.raises(ValidationError, match="duplicate key: check"):
        repository_policy_from_yaml(duplicate)


@pytest.mark.parametrize("name", ["", "Upper", "9start", "a" * 65, "ok\nname"])
def test_command_name_requires_full_match(name):
    data = policy_data()
    data["evidence_commands"] = {name: {"argv": ["git"], "timeout_seconds": 1}}
    with pytest.raises(ValidationError, match="command name must match"):
        load_policy(data)


def test_hyphenated_command_name_task_check_is_accepted_and_selectable(tmp_path):
    data = policy_data()
    data["evidence_commands"] = {
        "task-check": {"argv": ["git", "--version"], "timeout_seconds": 10}
    }
    policy = load_policy(data)
    assert policy.evidence_commands["task-check"] == EvidenceCommand(
        ("git", "--version"), 10
    )
    workflow = profile(
        {"one": replace(phase({"done": route("complete")}), evidence=("task-check",))}
    )
    assert _selected_evidence_names(workflow, policy) == ("task-check",)
    assert prepare_evidence_commands(
        ("task-check",), policy.evidence_commands, tmp_path
    )[0].command_name == "task-check"


@pytest.mark.parametrize(
    "argv",
    [[], [""], [1], ["git", 1], ["git\0bad"], ["git", "bad\0arg"]],
)
def test_argv_rejects_empty_executable_non_strings_and_nul(argv):
    data = policy_data()
    data["evidence_commands"]["check"]["argv"] = argv
    with pytest.raises(ValidationError, match="argv"):
        load_policy(data)


def test_empty_later_argv_item_is_preserved():
    data = policy_data()
    data["evidence_commands"]["check"]["argv"] = ["git", ""]
    assert load_policy(data).evidence_commands["check"].argv == ("git", "")


@pytest.mark.parametrize("timeout", [True, 1.5, 0, -1, 1501])
def test_timeout_is_non_boolean_integer_in_hard_range(timeout):
    data = policy_data()
    data["evidence_commands"]["check"]["timeout_seconds"] = timeout
    with pytest.raises(ValidationError, match="timeout_seconds"):
        load_policy(data)


def test_policy_basis_hard_maximum_is_1500_and_accepted_at_the_bound():
    assert COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS == 1500
    data = policy_data()
    data["evidence_commands"]["check"]["timeout_seconds"] = 1500
    assert load_policy(data).evidence_commands["check"].timeout_seconds == 1500
    data["evidence_commands"]["check"]["timeout_seconds"] = 1501
    with pytest.raises(ValidationError, match="1..1500"):
        load_policy(data)


def test_duplicate_phase_reference_is_rejected_only_by_serialization():
    document = """schema_version: 2
profile_id: duplicate
revision: r1
phases:
  work:
    role: worker
    components: {role: [], modifiers: [], repository_policy: []}
    durable_artifact: none
    authorized_scope: []
    authorized_actions: []
    human_gates: []
    evidence: [check, check]
    review: null
    routes: {done: {effect: complete}}
"""
    with pytest.raises(ValidationError, match="evidence references must be unique"):
        workflow_profile_from_yaml(document)


def test_reference_coherence_unused_definitions_and_reuse_across_phases(tmp_path):
    command = EvidenceCommand(("git", "--version"), 10)
    policy = replace(
        load_policy(policy_data()),
        evidence_commands={
            "check": command,
            "unused": EvidenceCommand(("./definitely-missing",), 10),
        },
    )
    workflow = profile(
        {
            "one": replace(phase({"next": route("goto", "two")}), evidence=("check",)),
            "two": replace(phase({"done": route("complete")}), evidence=("check",)),
        }
    )
    assert _selected_evidence_names(workflow, policy) == ("check",)
    assert prepare_evidence_commands(
        ("check",), policy.evidence_commands, tmp_path
    )[0].command_name == "check"
    unknown = replace(workflow, phases={"one": replace(workflow.phases["one"], evidence=("absent",))})
    with pytest.raises(OperatorPreflightError, match="undefined evidence command"):
        _selected_evidence_names(unknown, policy)


def make_executable(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def test_resolution_absolute_relative_bare_empty_path_and_symlink(tmp_path):
    target = make_executable(tmp_path / "tool")
    link = tmp_path / "link"
    link.symlink_to(target.name)
    inherited = snapshot_environment({"PATH": str(tmp_path)})
    empty = snapshot_environment({"PATH": ""})

    absolute = resolve_executable(str(target), tmp_path, inherited)
    relative = resolve_executable("./tool", tmp_path, inherited)
    bare = resolve_executable("tool", tmp_path, inherited)
    empty_path = resolve_executable("tool", tmp_path, empty)
    symlink = resolve_executable("./link", tmp_path, inherited)

    assert {absolute.invocation_path, relative.invocation_path, bare.invocation_path, empty_path.invocation_path} == {str(target)}
    assert symlink.invocation_path == str(link)
    assert symlink.canonical_path == str(target)
    assert symlink.stat_fingerprint == absolute.stat_fingerprint
    assert empty.path_source == "inherited"


def test_relative_path_entry_is_rooted_at_repository(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    executable = make_executable(tools / "relative-tool")
    snapshot = snapshot_environment({"PATH": "tools"})
    assert resolve_executable(
        "relative-tool", tmp_path, snapshot
    ).invocation_path == str(executable)


def test_missing_and_non_executable_selected_commands_reject_admission(tmp_path):
    non_executable = tmp_path / "noexec"
    non_executable.write_text("no\n", encoding="utf-8")
    for argv0 in ("./missing", "./noexec"):
        with pytest.raises(EvidencePreparationError, match="executable regular file"):
            prepare_evidence_commands(
                ("check",), {"check": EvidenceCommand((argv0,), 1)}, tmp_path
            )


@pytest.mark.parametrize("timeout", [0, 1501, True, 1.5])
def test_in_memory_timeout_must_match_hard_runtime_invariant(tmp_path, timeout):
    with pytest.raises(EvidencePreparationError, match="timeout_seconds"):
        prepare_evidence_commands(
            ("check",), {"check": EvidenceCommand(("git",), timeout)}, tmp_path
        )


def test_in_memory_timeout_accepts_the_hard_maximum(tmp_path):
    prepared = prepare_evidence_commands(
        ("check",), {"check": EvidenceCommand(("git",), 1500)}, tmp_path
    )
    assert prepared[0].timeout_seconds == 1500


def test_environment_snapshot_missing_path_uses_os_defpath_and_is_immutable():
    source = {"A2_VALUE": "before"}
    snapshot = snapshot_environment(source)
    source["A2_VALUE"] = "after"
    assert snapshot.values["PATH"] == os.defpath
    assert snapshot.path_source == "os.defpath"
    assert snapshot.values["A2_VALUE"] == "before"
    with pytest.raises(TypeError):
        snapshot.values["A2_VALUE"] = "mutation"  # type: ignore[index]


def test_execution_is_literal_rooted_devnull_and_preserves_empty_arg(tmp_path):
    literal_args = ["$", ";", "*", "$(touch nope)", ""]
    code = (
        "import os,sys; "
        f"assert os.getcwd() == {str(tmp_path)!r}; "
        "assert sys.stdin.buffer.read() == b''; "
        f"assert sys.argv[1:] == {literal_args!r}; "
        "assert os.environ['A2_VALUE'] == 'snapshotted'; "
        "sys.stdout.buffer.write(b'out'); "
        "sys.stderr.buffer.write(b'err')"
    )
    authored = (sys.executable, "-c", code, *literal_args)
    prepared = prepare_evidence_commands(
        ("literal",), {"literal": EvidenceCommand(authored, 10)}, tmp_path,
        environ={"PATH": os.defpath, "A2_VALUE": "snapshotted"},
    )[0]
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == "pass" and observation.exit_code == 0
    assert observation.command[1:] == authored[1:]
    assert observation.command[-1] == ""
    assert observation.argv_digest == authored_argv_digest(authored)
    assert observation.cwd_policy == CWD_POLICY
    assert observation.environment_policy == ENVIRONMENT_POLICY
    assert observation.stdout_byte_count == 3 and observation.stdout_body_omitted is True
    assert observation.stderr_byte_count == 3
    assert observation.stderr_sha256 == hashlib.sha256(b"err").hexdigest()
    assert "snapshotted" not in observation.summary
    assert not (tmp_path / "nope").exists()


def _sequence(tmp_path, *names):
    definitions = {name: EvidenceCommand(("git", "--version"), 10) for name in names}
    prepared = prepare_evidence_commands(names, definitions, tmp_path)
    return names, {command.command_name: command for command in prepared}


class _RecordingRunner:
    """Returns the status scripted per command name and records the order."""

    def __init__(self, statuses):
        self.statuses = statuses
        self.calls: list[str] = []

    def observe(self, command):
        self.calls.append(command.command_name)
        status = self.statuses.get(command.command_name, "pass")
        return simulated_observation(command, status=status, summary=f"scripted {status}")


def test_required_evidence_runs_the_whole_sequence_in_declared_order(tmp_path):
    names, commands = _sequence(tmp_path, "lint", "format-check", "task-check")
    runner = _RecordingRunner({})

    observations, errors = evidence.observe_required_evidence(names, commands, runner)

    assert runner.calls == ["lint", "format-check", "task-check"]
    assert [item.command_name for item in observations] == list(names)
    assert errors == ()


@pytest.mark.parametrize("status", ["fail", "error", "not_run"])
def test_required_evidence_stops_at_the_first_command_that_does_not_pass(tmp_path, status):
    names, commands = _sequence(tmp_path, "lint", "format-check", "task-check")
    runner = _RecordingRunner({"format-check": status})

    observations, errors = evidence.observe_required_evidence(names, commands, runner)

    # Fail-fast: the expensive gate is never spent on a tree the cheap gate
    # already rejected, and the command that did not run has no Observation.
    assert runner.calls == ["lint", "format-check"]
    assert [item.command_name for item in observations] == ["lint", "format-check"]
    assert observations[-1].status == status
    assert errors == ()


def test_required_evidence_stops_at_a_malformed_observation_and_names_it(tmp_path):
    names, commands = _sequence(tmp_path, "lint", "task-check")

    class ForgingRunner:
        def __init__(self):
            self.calls: list[str] = []

        def observe(self, command):
            self.calls.append(command.command_name)
            return replace(simulated_observation(command), argv_digest="0" * 64)

    runner = ForgingRunner()
    observations, errors = evidence.observe_required_evidence(names, commands, runner)

    assert runner.calls == ["lint"]
    assert len(observations) == 1
    assert errors == ("malformed trusted evidence: authored argv digest mismatch",)


def test_evidence_verdict_matches_a_clean_pass(tmp_path):
    names, commands = _sequence(tmp_path, "lint", "task-check")
    observations, errors = evidence.observe_required_evidence(names, commands, _RecordingRunner({}))

    verdict = evidence.evidence_verdict(observations, errors)

    assert verdict == evidence.EvidenceVerdict(
        required_evidence_error=None, required_evidence_failed=False
    )


def test_evidence_verdict_a_clean_fail_is_independent_of_an_absent_error(tmp_path):
    names, commands = _sequence(tmp_path, "lint", "task-check")
    runner = _RecordingRunner({"lint": "fail"})
    observations, errors = evidence.observe_required_evidence(names, commands, runner)

    verdict = evidence.evidence_verdict(observations, errors)

    assert verdict.required_evidence_failed is True
    assert verdict.required_evidence_error is None


@pytest.mark.parametrize("status", ["error", "not_run"])
def test_evidence_verdict_an_observation_level_error_or_not_run_is_the_error_summary(tmp_path, status):
    names, commands = _sequence(tmp_path, "lint", "task-check")
    runner = _RecordingRunner({"lint": status})
    observations, errors = evidence.observe_required_evidence(names, commands, runner)

    verdict = evidence.evidence_verdict(observations, errors)

    assert verdict.required_evidence_error == f"scripted {status}"
    assert verdict.required_evidence_failed is False


def test_evidence_verdict_a_boundary_validation_error_always_takes_priority(tmp_path):
    names, commands = _sequence(tmp_path, "lint", "task-check")

    class ForgingRunner:
        def observe(self, command):
            return replace(simulated_observation(command, status="error"), argv_digest="0" * 64)

    observations, errors = evidence.observe_required_evidence(names, commands, ForgingRunner())
    assert errors, "the boundary validator must actually have rejected this Observation"

    verdict = evidence.evidence_verdict(observations, errors)

    assert verdict.required_evidence_error == errors[0]
    assert verdict.required_evidence_error != observations[0].summary


def test_valid_production_and_simulated_observations_pass_boundary_validation(tmp_path):
    prepared = prepare_evidence_commands(
        ("valid",), {"valid": EvidenceCommand((sys.executable, "-c", "pass"), 10)}, tmp_path
    )[0]
    assert observation_error(
        PRODUCTION_EVIDENCE_RUNNER.observe(prepared), expected=prepared
    ) is None
    assert observation_error(simulated_observation(prepared), expected=prepared) is None


@pytest.mark.parametrize(("exit_code", "status"), [(0, "pass"), (7, "fail")])
def test_exit_taxonomy_and_complete_empty_stream_facts(tmp_path, exit_code, status):
    prepared = prepare_evidence_commands(
        ("exit",),
        {"exit": EvidenceCommand((sys.executable, "-c", f"raise SystemExit({exit_code})"), 10)},
        tmp_path,
    )[0]
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == status and observation.exit_code == exit_code
    assert observation.stdout_byte_count == observation.stderr_byte_count == 0
    assert observation.stdout_sha256 == hashlib.sha256(b"").hexdigest()
    assert observation.stdout_body_omitted is False
    if status == "pass":
        assert observation.untrusted_diagnostic is None
    else:
        # A "fail" observation always carries a capture, even with empty real streams.
        assert observation.untrusted_diagnostic is not None
        assert observation.untrusted_diagnostic.stdout_tail_base64 == ""
        assert observation.untrusted_diagnostic.stdout_tail_truncated is False
        assert observation.untrusted_diagnostic.stderr_tail_base64 == ""
        assert observation.untrusted_diagnostic.stderr_tail_truncated is False


def test_signal_is_error_with_complete_streams(tmp_path):
    prepared = prepare_evidence_commands(
        ("signal",),
        {"signal": EvidenceCommand((sys.executable, "-c", "import os,signal; os.kill(os.getpid(), signal.SIGTERM)"), 10)},
        tmp_path,
    )[0]
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == "error" and observation.signal == signal.SIGTERM
    assert observation.error_class == "signal" and observation.exit_code is None
    assert observation.stdout_byte_count == 0
    # R-1: a signal still delivers complete (here: empty) streams, so it now
    # carries the same bounded untrusted capture a "fail" always has -- an
    # "error" status is no longer, by itself, a reason to withhold the tail.
    assert observation.untrusted_diagnostic is not None
    assert observation.untrusted_diagnostic.stdout_tail_base64 == ""
    assert observation.untrusted_diagnostic.stderr_tail_base64 == ""


def test_runtime_resolution_failure_has_unavailable_streams(tmp_path):
    executable = make_executable(tmp_path / "vanishes")
    prepared = prepare_evidence_commands(
        ("vanishes",), {"vanishes": EvidenceCommand((str(executable),), 10)}, tmp_path
    )[0]
    executable.unlink()
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == "error"
    assert observation.invocation_path is None
    assert observation.stdout_byte_count is observation.stdout_sha256 is None
    assert observation.stdout_body_omitted is None
    assert observation.untrusted_diagnostic is None


def test_spawn_permission_error_is_classified_and_streams_unavailable(tmp_path, monkeypatch):
    prepared = prepare_evidence_commands(
        ("spawn",), {"spawn": EvidenceCommand((sys.executable, "-c", "pass"), 10)}, tmp_path
    )[0]

    def denied(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(evidence.subprocess, "Popen", denied)
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == "error"
    assert observation.error_class == "spawn:PermissionError"
    assert observation.stdout_byte_count is None
    assert observation.untrusted_diagnostic is None


def test_subprocess_communication_failure_is_infrastructure_error(tmp_path, monkeypatch):
    prepared = prepare_evidence_commands(
        ("communication",),
        {"communication": EvidenceCommand((sys.executable, "-c", "pass"), 10)},
        tmp_path,
    )[0]

    class BrokenProcess:
        # An improbable pid: real enough for `os.killpg`/`evidence_supervisor`
        # to treat it as an ordinary (here: already-gone) process group,
        # never a collision with a real one in this test.
        pid = 2**30 - 1
        returncode = 0
        stdout = None
        stderr = None

        def communicate(self, timeout=None):
            raise RuntimeError("broken pipe machinery")

        def poll(self):
            return 0

        def wait(self):
            return 0

    # Mock only the evidence leader's own `Popen` call (identified by the
    # `cwd` kwarg this runner alone passes): `subprocess` is one shared
    # module object, so a blanket patch would also replace the real
    # `evidence_supervisor` watcher's unrelated `Popen` call below it.
    real_popen = evidence.subprocess.Popen
    monkeypatch.setattr(
        evidence.subprocess, "Popen",
        lambda *args, **kwargs: BrokenProcess() if "cwd" in kwargs else real_popen(*args, **kwargs),
    )
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == "error"
    assert observation.error_class == "communication:RuntimeError"
    assert observation.stdout_byte_count is None
    assert observation.untrusted_diagnostic is None


def test_timeout_kills_and_reaps_direct_child(tmp_path):
    pid_file = tmp_path / "pid"
    code = f"import os,time,pathlib; pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(30)"
    prepared = prepare_evidence_commands(
        ("timeout",), {"timeout": EvidenceCommand((sys.executable, "-c", code), 1)}, tmp_path
    )[0]
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    pid = int(pid_file.read_text())
    assert observation.status == "error" and observation.error_class == "timeout"
    # R-1/E5: the killed child's own pipes are drained, not abandoned, so a
    # timeout Observation now carries complete (here: empty, since the
    # child only slept) stream facts and the same bounded capture any other
    # non-pass status gets.
    assert observation.stdout_byte_count == 0
    assert observation.stdout_sha256 == hashlib.sha256(b"").hexdigest()
    assert observation.untrusted_diagnostic is not None
    assert observation.untrusted_diagnostic.stdout_tail_base64 == ""
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_fail_observation_carries_bounded_untrusted_diagnostic_capture(tmp_path):
    stdout_payload = b"fail-stdout-body"
    stderr_payload = b"fail-stderr-body"
    code = (
        "import sys; "
        f"sys.stdout.buffer.write({stdout_payload!r}); "
        f"sys.stderr.buffer.write({stderr_payload!r}); "
        "sys.exit(1)"
    )
    prepared = prepare_evidence_commands(
        ("fail",), {"fail": EvidenceCommand((sys.executable, "-c", code), 10)}, tmp_path
    )[0]
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == "fail"
    diagnostic = observation.untrusted_diagnostic
    assert diagnostic is not None
    assert base64.b64decode(diagnostic.stdout_tail_base64) == stdout_payload
    assert diagnostic.stdout_tail_truncated is False
    assert base64.b64decode(diagnostic.stderr_tail_base64) == stderr_payload
    assert diagnostic.stderr_tail_truncated is False
    # Existing trusted facts remain the untruncated original digests/counts.
    assert observation.stdout_byte_count == len(stdout_payload)
    assert observation.stdout_sha256 == hashlib.sha256(stdout_payload).hexdigest()
    assert observation.stderr_byte_count == len(stderr_payload)
    assert observation.stderr_sha256 == hashlib.sha256(stderr_payload).hexdigest()
    assert observation.artifact_ref is None


@pytest.mark.parametrize(
    ("overflow", "expected_truncated"),
    [(-1, False), (0, False), (1, True), (509, True)],
)
def test_fail_diagnostic_capture_bounds_each_stream_to_16kib_tail(
    tmp_path, overflow, expected_truncated
):
    limit = evidence.UNTRUSTED_DIAGNOSTIC_CAPTURE_LIMIT_BYTES
    size = limit + overflow
    payload = bytes((index % 251) for index in range(size))
    code = (
        "import sys; "
        f"sys.stdout.buffer.write(bytes((i % 251) for i in range({size}))); "
        "sys.exit(3)"
    )
    prepared = prepare_evidence_commands(
        ("fail",), {"fail": EvidenceCommand((sys.executable, "-c", code), 10)}, tmp_path
    )[0]
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == "fail"
    diagnostic = observation.untrusted_diagnostic
    captured_stdout = base64.b64decode(diagnostic.stdout_tail_base64)
    assert captured_stdout == payload[-limit:]
    assert len(captured_stdout) == min(size, limit)
    assert diagnostic.stdout_tail_truncated is expected_truncated
    # The pre-existing trusted byte count always reflects the untruncated original size.
    assert observation.stdout_byte_count == size


def test_exact_attempt_projection_has_no_output_body_or_combined_digest(tmp_path):
    prepared = prepare_evidence_commands(
        ("audit",), {"audit": EvidenceCommand((sys.executable, "-c", "print('secret-body')"), 10)}, tmp_path
    )[0]
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    data = observation_to_data(observation)
    assert set(data) == {
        "provider", "status", "command_name", "command", "summary", "artifact_ref",
        "argv_digest", "authored_argv0", "timeout_seconds", "cwd_policy",
        "invocation_path", "canonical_path", "stat_fingerprint", "environment_policy",
        "path_source", "path_digest", "exit_code", "signal", "error_class",
        "stdout_byte_count", "stdout_sha256", "stdout_body_omitted",
        "stderr_byte_count", "stderr_sha256", "stderr_body_omitted",
        "untrusted_diagnostic", "started_at", "duration_seconds",
    }
    assert data["provider"] == data["command_name"] == "audit"
    assert "digest" not in data
    assert not any(key in data for key in ("stdout", "stderr", "output", "body"))
    # A "pass" observation must never carry the untrusted diagnostic capture.
    assert observation.status == "pass"
    assert observation.untrusted_diagnostic is None
    assert data["untrusted_diagnostic"] is None


def _assert_timed(observation, *, at_least: float = 0.0) -> None:
    from datetime import datetime, timezone

    assert observation.started_at is not None and observation.started_at.endswith("Z")
    started = datetime.fromisoformat(observation.started_at.replace("Z", "+00:00"))
    assert started.tzinfo == timezone.utc
    assert abs((datetime.now(timezone.utc) - started).total_seconds()) < 600
    assert isinstance(observation.duration_seconds, float)
    assert observation.duration_seconds >= at_least


@pytest.mark.parametrize(("exit_code", "status"), [(0, "pass"), (3, "fail")])
def test_spawned_command_records_its_start_and_wall_clock_duration(tmp_path, exit_code, status):
    code = f"import time; time.sleep(0.2); raise SystemExit({exit_code})"
    prepared = prepare_evidence_commands(
        ("timed",), {"timed": EvidenceCommand((sys.executable, "-c", code), 10)}, tmp_path
    )[0]
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.status == status and observation.exit_code == exit_code
    _assert_timed(observation, at_least=0.2)
    data = observation_to_data(observation)
    assert data["started_at"] == observation.started_at
    assert data["duration_seconds"] == observation.duration_seconds


def test_timeout_and_signal_observations_are_timed_too(tmp_path):
    prepared = prepare_evidence_commands(
        ("timeout", "signal"),
        {
            "timeout": EvidenceCommand((sys.executable, "-c", "import time; time.sleep(30)"), 1),
            "signal": EvidenceCommand(
                (sys.executable, "-c", "import os,signal; os.kill(os.getpid(), signal.SIGTERM)"),
                10,
            ),
        },
        tmp_path,
    )
    timed_out = PRODUCTION_EVIDENCE_RUNNER.observe(prepared[0])
    assert timed_out.error_class == "timeout"
    _assert_timed(timed_out, at_least=1.0)
    signalled = PRODUCTION_EVIDENCE_RUNNER.observe(prepared[1])
    assert signalled.error_class == "signal"
    _assert_timed(signalled)


def test_unspawned_command_records_no_timing_and_projects_no_timing_keys(tmp_path, monkeypatch):
    prepared = prepare_evidence_commands(
        ("spawn",), {"spawn": EvidenceCommand((sys.executable, "-c", "pass"), 10)}, tmp_path
    )[0]

    def denied(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(evidence.subprocess, "Popen", denied)
    observation = PRODUCTION_EVIDENCE_RUNNER.observe(prepared)
    assert observation.error_class == "spawn:PermissionError"
    assert observation.started_at is None and observation.duration_seconds is None
    data = observation_to_data(observation)
    assert "started_at" not in data and "duration_seconds" not in data


def test_timing_facts_do_not_change_boundary_validation_or_the_verdict(tmp_path):
    prepared = prepare_evidence_commands(
        ("check",), {"check": EvidenceCommand((sys.executable, "-c", "pass"), 10)}, tmp_path
    )[0]
    for status in ("pass", "fail"):
        untimed = simulated_observation(prepared, status=status, summary=f"exit {status}")
        timed = replace(
            untimed, started_at="2026-12-17T10:00:00.000000Z", duration_seconds=12.5
        )
        assert observation_error(timed, expected=prepared) == observation_error(
            untimed, expected=prepared
        )
        assert evidence.evidence_verdict((timed,), ()) == evidence.evidence_verdict(
            (untimed,), ()
        )
        assert evidence.observed_evidence_outcome(
            (timed,), (), planned_command_count=1
        ) == evidence.observed_evidence_outcome((untimed,), (), planned_command_count=1)


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True
    ).stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repo"
    git(tmp_path, "init", str(repository))
    git(repository, "config", "user.email", "fixture@example.invalid")
    git(repository, "config", "user.name", "Fixture")
    (repository / "payload.txt").write_text("baseline\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-m", "test: baseline")
    return repository


class CompletedAdapter:
    def execute(self, request):
        result = {
            "schema_version": 1, "status": "completed", "requested_route": "done",
            "scope_changed": False, "requires_human": False, "escalation": None,
            "findings": [], "claimed_commits": [], "commit_intent": None,
            "evidence_refs": [], "summary": "done",
        }
        envelope = {
            "schema_version": 1, "run_id": request.invocation.run_id,
            "hop_id": request.invocation.hop_id,
            "invocation_id": request.invocation.invocation_id, "result": result,
        }
        return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")


@pytest.mark.parametrize("mutation", ["dirty", "head"])
def test_post_evidence_git_reobservation_preempts_normal_completion(repository, mutation):
    workflow = profile({
        "work": replace(
            phase({"done": route("complete")}),
            authorized_scope=("payload.txt",),
            evidence=("check",),
        )
    })
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    commands = prepared_evidence(repository, ("check",))

    class MutatingRunner:
        def observe(self, command):
            if mutation == "dirty":
                (repository / "payload.txt").write_text("dirty\n", encoding="utf-8")
            else:
                git(repository, "commit", "--allow-empty", "-m", "test: evidence moved HEAD")
            return simulated_observation(command)

    vertical = run_one_hop(
        run, workflow, repository, CompletedAdapter(),
        {"worker": PromptComponent("worker", "worker", head, "worker"),
         "testing": PromptComponent("testing", "testing", head, "testing")},
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona", task_payload="task", invocation_id="INV-A2",
        evidence_runner=MutatingRunner(), evidence_commands=commands,
    )
    assert vertical.reduction.run.status is not RunStatus.COMPLETED
    expected = "worktree is not clean" if mutation == "dirty" else "HEAD differs"
    assert expected in (vertical.reduction.run.stop_reason or "")


def test_phase_reference_order_is_execution_order(repository):
    workflow = profile({
        "work": replace(
            phase({"done": route("complete")}),
            authorized_scope=("payload.txt",),
            evidence=("second", "first"),
        )
    })
    head = git(repository, "rev-parse", "HEAD")
    run = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    commands = prepared_evidence(repository, ("first", "second"))

    class OrderedRunner:
        calls: list[str] = []

        def observe(self, command):
            self.calls.append(command.command_name)
            return simulated_observation(command)

    runner = OrderedRunner()
    completed = run_one_hop(
        run, workflow, repository, CompletedAdapter(),
        {"worker": PromptComponent("worker", "worker", head, "worker"),
         "testing": PromptComponent("testing", "testing", head, "testing")},
        agent_operating_contract=load_agent_operating_contract(), persona="fixture persona", task_payload="task", invocation_id="INV-ORDER",
        evidence_runner=runner, evidence_commands=commands,
    )
    assert completed.reduction.run.status is RunStatus.COMPLETED
    assert runner.calls == ["second", "first"]
