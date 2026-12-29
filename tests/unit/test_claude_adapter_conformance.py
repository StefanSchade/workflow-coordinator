"""Offline conformance tests for the restricted Claude Code CLI adapter."""

from __future__ import annotations

import json
import os
import shutil
import stat
import textwrap
from dataclasses import replace
from pathlib import Path

import pytest

from workflow_coordinator import claude_adapter as claude_adapter_module
from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation,
    ResultValidationError, validated_result,
)
from workflow_coordinator.claude_adapter import ClaudeCliAdapter, ClaudeCliError
from workflow_coordinator.model import ResultContractKind
from workflow_coordinator.structured_result_schema import COMMIT_INTENT_PATHS_DESCRIPTION


ROUTES = ("broad_review",)

# The adapter's clock starts when it spawns the fake ``claude`` script, so every
# timeout below also covers the Python interpreter's start-up, which a loaded
# host can stretch past any short constant (see
# docs/backlog/BUG-WFC-LOAD-DEPENDENT-RETRIEVAL-SERVER-TEST.adoc, flake 3).
# A child that must finish on its own gets a timeout far above any plausible
# start-up; it costs no wall-clock time because the child ends at once.
COMPLETES_SECONDS = 30
# A child that must be started, must publish what the test reads, and must then
# be killed by the timeout gets several seconds of start-up margin; the test
# then waits this long. It blocks for far longer, so only the timeout ends it.
KILLED_SECONDS = 5
BLOCKS_SECONDS = 60


def request(repository: Path, invocation: Invocation | None = None, timeout: float = COMPLETES_SECONDS, *, finding_authority: tuple[str, ...] | None = None) -> AgentExecutionRequest:
    return AgentExecutionRequest(invocation or Invocation("RUN-C", "H001", "INV-C"), "make the bounded change", repository, ROUTING_RESULT_ENVELOPE_CONTRACT, timeout, permitted_routes=ROUTES, finding_authority=finding_authority)


def envelope(invocation: Invocation, *, run_id: str | None = None) -> dict:
    return {"schema_version": 1, "run_id": run_id or invocation.run_id, "hop_id": invocation.hop_id, "invocation_id": invocation.invocation_id, "result": {"schema_version": 1, "outcome": "completed", "requested_route": "broad_review", "scope_changed": False, "requires_human": False, "escalation": None, "findings": [], "claimed_commits": [], "commit_intent": None, "evidence_refs": [], "summary": "done"}}


def fake(tmp_path: Path, body: str) -> Path:
    executable = tmp_path / "fake-claude"
    executable.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(body), encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    return executable


def adapter(tmp_path: Path, executable: Path) -> ClaudeCliAdapter:
    return ClaudeCliAdapter(tmp_path, model="claude-model", reasoning_effort="high", executable=str(executable))


def test_exact_network_argv_profile_settings_cwd_prompt_and_environment(tmp_path: Path):
    observed = tmp_path / "observed.json"
    executable = fake(tmp_path, f'''\
        import json, os, pathlib, sys
        arguments = sys.argv[1:]
        schema = json.loads(arguments[arguments.index("--json-schema") + 1])
        settings = pathlib.Path(arguments[arguments.index("--settings") + 1])
        pathlib.Path({str(observed)!r}).write_text(json.dumps({{
            "argv": arguments, "cwd": os.getcwd(), "scrub": os.environ.get("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"),
            "schema": schema, "settings": json.loads(settings.read_text()),
        }}))
        print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                          "structured_output": {envelope(Invocation("RUN-C", "H001", "INV-C"))!r}}}))
    ''')
    outcome = adapter(tmp_path, executable).execute(request(tmp_path))
    observation = json.loads(observed.read_text())
    argv = observation["argv"]
    assert argv[:4] == ["-p", "--output-format", "json", "--json-schema"]
    schema = observation["schema"]
    assert argv[4] == json.dumps(schema, separators=(",", ":"), sort_keys=True)
    assert argv[5:] == ["--model", "claude-model", "--effort", "high", "--restricted", "--safe-mode", "--strict-mcp-config", "--tools", "Read,Glob,Grep,Edit,Write,Bash,WebFetch,WebSearch", "--settings", str(tmp_path / "claude-closed-settings.json"), "--permission-mode", "acceptEdits", "--permission-prompts", "none", "--no-session-persistence", "make the bounded change"]
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    assert schema["required"] == ["schema_version", "run_id", "hop_id", "invocation_id", "result"]
    assert set(schema["properties"]) == set(schema["required"])
    assert schema["properties"]["schema_version"]["enum"] == [1]
    assert schema["properties"]["run_id"]["enum"] == ["RUN-C"]
    assert schema["properties"]["hop_id"]["enum"] == ["H001"]
    assert schema["properties"]["invocation_id"]["enum"] == ["INV-C"]
    result_schema = schema["properties"]["result"]
    assert result_schema["properties"]["schema_version"]["enum"] == [1]
    assert result_schema["required"] == [
        "schema_version", "outcome", "requested_route", "scope_changed", "requires_human",
        "escalation", "findings", "claimed_commits", "commit_intent", "evidence_refs", "summary",
    ]
    assert result_schema["properties"]["outcome"]["enum"] == [
        "completed", "changes_required", "blocked", "failed",
    ]
    assert result_schema["properties"]["requested_route"]["enum"] == ["broad_review"]
    # The one annotation the dispatched schema carries: the Operating Contract's
    # rule for CommitIntent.paths, beside the unchanged array shape.
    assert result_schema["properties"]["commit_intent"]["anyOf"][1]["properties"]["paths"] == {
        "type": "array", "items": {"type": "string"},
        "description": COMMIT_INTENT_PATHS_DESCRIPTION,
    }
    forbidden =("codex", "--mcp-config", "--allowed-tools", "--fallback-model", "--resume", "--continue", "--add-dir", "--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "bypassPermissions")
    assert not any(item in argv for item in forbidden)
    assert observation["cwd"] == str(tmp_path) and observation["scrub"] is None
    scratch = str(ClaudeCliAdapter._external_scratch_dir(request(tmp_path)).resolve())
    # The permission-rule wildcard is intentional. A bare WebFetch grant
    # does not feed the sandbox proxy; a raw allowedDomains=["*"] is a
    # distinct setting with a conflicting exported runtime schema.
    assert observation["settings"] == {"sandbox": {"enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False, "filesystem": {"denyRead": ["~/"], "allowRead": [str(tmp_path), scratch], "allowWrite": [scratch]}, "network": {"allowedDomains": []}}, "permissions": {"allow": ["Edit", "Write", "WebFetch(domain:*)", "WebSearch", "Bash(curl:*)"], "deny": [], "blockReadsOutsideWorkingDirectories": True}}
    assert outcome.returncode == 0 and not outcome.timed_out
    assert json.loads(outcome.candidate_result or "{}") == envelope(Invocation("RUN-C", "H001", "INV-C"))


def test_edit_grant_uses_only_resolved_repository_as_working_directory(tmp_path: Path):
    repository = tmp_path / "repository"
    repository.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(repository, target_is_directory=True)
    observed = tmp_path / "grant.json"
    executable = fake(tmp_path, f'''\
        import json, os, pathlib, sys
        args = sys.argv[1:]
        settings = json.loads(pathlib.Path(args[args.index("--settings") + 1]).read_text())
        pathlib.Path({str(observed)!r}).write_text(json.dumps({{
            "cwd": os.getcwd(), "args": args, "settings": settings,
            "scrub": os.environ.get("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"),
        }}))
    ''')
    adapter(tmp_path, executable).execute(request(alias))
    result = json.loads(observed.read_text())
    assert result["cwd"] == str(repository.resolve())
    assert result["scrub"] is None
    assert "--restricted" in result["args"]
    assert "--add-dir" not in result["args"]
    assert result["settings"]["permissions"]["allow"] == ["Edit", "Write", "WebFetch(domain:*)", "WebSearch", "Bash(curl:*)"]
    scratch = str(ClaudeCliAdapter._external_scratch_dir(request(alias)).resolve())
    assert result["settings"]["sandbox"]["filesystem"] == {
        "denyRead": ["~/"], "allowRead": [str(repository.resolve()), scratch], "allowWrite": [scratch],
    }


def test_child_environment_is_explicit_and_extra_names_are_additive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HOME", "/example/home")
    monkeypatch.setenv("USER", "example")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("UNRELATED_SECRET", "never-copy")
    monkeypatch.setenv("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "nested-session")
    monkeypatch.delenv("WFC_CLAUDE_EXTRA_ENV_NAMES", raising=False)
    observed = tmp_path / "environment.json"
    executable = fake(tmp_path, f'''\
        import json, os, pathlib
        pathlib.Path({str(observed)!r}).write_text(json.dumps(dict(os.environ)))
    ''')
    instance = adapter(tmp_path, executable)
    instance.execute(request(tmp_path))
    baseline = json.loads(observed.read_text())
    expected_tmp = str(instance._short_subprocess_tmp_dir(request(tmp_path)))
    # The adapter's own always-on assignment (WI-CCW-001) after the base names.
    assert baseline == {"PATH": "/usr/bin:/bin", "HOME": "/example/home", "USER": "example",
                        "LANG": "C.UTF-8", "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR": "1",
                        "TMPDIR": expected_tmp, "TMP": expected_tmp, "TEMP": expected_tmp}

    monkeypatch.setenv("WFC_CLAUDE_EXTRA_ENV_NAMES", "EXTRA_ONE, EXTRA_TWO,MISSING")
    monkeypatch.setenv("EXTRA_ONE", "old")
    extended = adapter(tmp_path, executable)
    monkeypatch.setenv("EXTRA_ONE", "at-launch")
    monkeypatch.setenv("EXTRA_TWO", "second")
    monkeypatch.setenv("WFC_CLAUDE_EXTRA_ENV_NAMES", "UNRELATED_SECRET")
    extended.execute(request(tmp_path))
    assert json.loads(observed.read_text()) == {**baseline, "EXTRA_ONE": "at-launch", "EXTRA_TWO": "second"}


@pytest.mark.parametrize("names", ["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", "CLAUDE_CODE_SESSION_ID", "X=value", "TMPDIR", "OK,,OTHER",
                                   "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR"])
def test_extra_environment_names_reject_reserved_or_non_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: str):
    monkeypatch.setenv("WFC_CLAUDE_EXTRA_ENV_NAMES", names)
    with pytest.raises(ValueError, match="invalid or reserved"):
        adapter(tmp_path, tmp_path / "unused")


def test_successful_wrapper_candidate_is_still_validated_by_wfc(tmp_path: Path):
    invocation = Invocation("RUN-C", "H001", "INV-C")
    executable = fake(tmp_path, f'''\
        import json
        print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "structured_output": {envelope(invocation)!r}}}))
    ''')
    outcome = adapter(tmp_path, executable).execute(request(tmp_path, invocation))
    assert validated_result(outcome.candidate_result or "", invocation).summary == "done"


def test_dispatched_findings_surface_follows_the_admitted_finding_authority(tmp_path: Path):
    """AD-4/H1 on the Claude path: the schema this adapter actually dispatches
    admits exactly the Finding operations the admitted phase carries, so an
    unauthorized disposition is unexpressible rather than only refused later."""
    invocation = Invocation("RUN-C", "H001", "INV-C")
    executable = fake(tmp_path, f'''\
        import json
        print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "structured_output": {envelope(invocation)!r}}}))
    ''')

    def dispatched_shapes(finding_authority, contract_version=1, kind=ResultContractKind.GENERIC_ROUTING_RESULT):
        dispatched = replace(
            request(tmp_path, invocation, finding_authority=finding_authority),
            contract_version=contract_version, result_contract_kind=kind,
        )
        assert adapter(tmp_path, executable).execute(dispatched).candidate_result is not None
        schema = json.loads((tmp_path / "structured-result.schema.json").read_text(encoding="utf-8"))
        return schema["properties"]["result"]["properties"]["findings"]["items"]["anyOf"]

    # An empty authority leaves only ``open``, the one state that needs no
    # disposition authority; v3's authoritative transition shape is absent.
    for shape in dispatched_shapes(()):
        assert shape["properties"]["proposed_state"]["enum"] == ["open"]
    assert len(dispatched_shapes((), 3, ResultContractKind.WORK_RESULT)) == 2

    # ``resolve`` admits exactly the resolution shape, and nothing else.
    for shape in dispatched_shapes(("resolve",)):
        assert shape["properties"]["proposed_state"]["enum"] == ["open", "resolved"]
    transition = dispatched_shapes(("resolve",), 3, ResultContractKind.WORK_RESULT)[2]
    assert [branch["properties"]["state"]["enum"] for branch in transition["properties"]["target"]["anyOf"]] == [["resolved"]]


@pytest.mark.parametrize("wrapper", ["not-json", json.dumps({"type": "result", "subtype": "error", "is_error": True}), json.dumps({"type": "result", "subtype": "success", "is_error": False}), json.dumps({"type": "result", "subtype": "success", "is_error": False, "structured_output": "not-an-object"})])
def test_zero_exit_malformed_or_unsuccessful_wrapper_never_yields_a_candidate(tmp_path: Path, wrapper: str):
    outcome = adapter(tmp_path, fake(tmp_path, f"print({wrapper!r})\n")).execute(request(tmp_path))
    assert outcome.returncode == 0 and not outcome.timed_out and outcome.candidate_result is None


def test_malformed_extracted_envelope_is_not_repaired_or_accepted(tmp_path: Path):
    wrapper = json.dumps({"type": "result", "subtype": "success", "is_error": False, "structured_output": {"bad": True}})
    outcome = adapter(tmp_path, fake(tmp_path, f"print({wrapper!r})\n")).execute(request(tmp_path))
    assert outcome.candidate_result == '{"bad": true}'
    with pytest.raises(ResultValidationError):
        validated_result(outcome.candidate_result, Invocation("RUN-C", "H001", "INV-C"))


@pytest.mark.parametrize("field", ["run_id", "hop_id", "invocation_id"])
def test_mismatched_correlation_is_never_repaired(tmp_path: Path, field: str):
    invocation = Invocation("RUN-C", "H001", "INV-C")
    mismatched = envelope(invocation)
    mismatched[field] = "OTHER"
    executable = fake(tmp_path, f'''\
        import json
        print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "structured_output": {mismatched!r}}}))
    ''')
    outcome = adapter(tmp_path, executable).execute(request(tmp_path, invocation))
    assert json.loads(outcome.candidate_result or "{}")[field] == "OTHER"
    with pytest.raises(ResultValidationError, match="does not correlate"):
        validated_result(outcome.candidate_result or "", invocation)


@pytest.mark.parametrize("mode", ["success", "refused", "nonzero", "timeout"])
def test_network_profile_never_retries_with_weaker_permissions(tmp_path: Path, mode: str):
    observed = tmp_path / "launches.jsonl"
    wrapper = {"type": "result", "subtype": "success", "is_error": False,
               "structured_output": envelope(Invocation("RUN-C", "H001", "INV-C"))}
    if mode == "refused":
        wrapper.update(subtype="error", is_error=True)
    executable = fake(tmp_path, f'''\
        import json, os, pathlib, sys, time
        args = sys.argv[1:]
        settings = json.loads(pathlib.Path(args[args.index("--settings") + 1]).read_text())
        with pathlib.Path({str(observed)!r}).open("a") as stream:
            stream.write(json.dumps({{"argv": args, "settings": settings,
                "tmpdir": os.environ["TMPDIR"],
                "scratch": os.path.realpath(os.environ["TMPDIR"]),
                "scratch_mode": os.stat(os.environ["TMPDIR"]).st_mode & 0o777}}) + "\\n")
        print({json.dumps(wrapper)!r}, flush=True)
        print("transport diagnostic", file=sys.stderr, flush=True)
        if {mode!r} == "timeout":
            time.sleep({BLOCKS_SECONDS})
        sys.exit(7 if {mode!r} == "nonzero" else 0)
    ''')
    # Only the timeout mode is ended by the timeout, after the child started and
    # recorded its launch; every other mode must finish on its own.
    timeout = KILLED_SECONDS if mode == "timeout" else COMPLETES_SECONDS
    outcome = adapter(tmp_path, executable).execute(request(tmp_path, timeout=timeout))
    launches = [json.loads(line) for line in observed.read_text().splitlines()]
    assert len(launches) == 1
    launch = launches[0]
    args, settings = launch["argv"], launch["settings"]
    assert args[args.index("--tools") + 1].split(",") == [
        "Read", "Glob", "Grep", "Edit", "Write", "Bash", "WebFetch", "WebSearch",
    ]
    assert args[args.index("--permission-mode") + 1] == "acceptEdits"
    assert args[args.index("--permission-prompts") + 1] == "none"
    assert settings["permissions"] == {
        "allow": ["Edit", "Write", "WebFetch(domain:*)", "WebSearch", "Bash(curl:*)"],
        "deny": [], "blockReadsOutsideWorkingDirectories": True,
    }
    assert settings["sandbox"] == {
        "enabled": True, "failIfUnavailable": True, "allowUnsandboxedCommands": False,
        "network": {"allowedDomains": []},
        "filesystem": {"denyRead": ["~/"], "allowRead": [str(tmp_path), launch["scratch"]],
                       "allowWrite": [launch["scratch"]]},
    }
    assert launch["scratch_mode"] == 0o700
    assert not Path(launch["tmpdir"]).is_symlink()
    assert not Path(launch["tmpdir"]).exists() and not Path(launch["scratch"]).exists()
    assert "transport diagnostic" in outcome.stderr
    assert outcome.timed_out is (mode == "timeout")
    assert outcome.diagnostics == (
        ("Claude CLI timed out",) if mode == "timeout" else
        ("Claude CLI exited 7",) if mode == "nonzero" else ()
    )
    if mode == "success":
        assert validated_result(outcome.candidate_result or "", Invocation("RUN-C", "H001", "INV-C")).summary == "done"
    else:
        assert outcome.candidate_result is None


def test_nonzero_valid_looking_output_and_timeout_partial_output_are_transport_only(tmp_path: Path):
    good = json.dumps({"type": "result", "subtype": "success", "is_error": False, "structured_output": envelope(Invocation("RUN-C", "H001", "INV-C"))})
    outcome = adapter(tmp_path, fake(tmp_path, f"import sys\nprint({good!r})\nsys.exit(9)\n")).execute(request(tmp_path))
    assert outcome.returncode == 9 and outcome.candidate_result is None
    slow = fake(tmp_path, f"import sys, time\nsys.stdout.write('{{\\\"partial\\\":')\nsys.stdout.flush()\ntime.sleep({BLOCKS_SECONDS})\n")
    outcome = adapter(tmp_path, slow).execute(request(tmp_path, timeout=KILLED_SECONDS))
    assert outcome.timed_out and outcome.candidate_result is None and "partial" in outcome.stdout


def test_local_startup_failure_and_unroutable_request_never_launch(tmp_path: Path):
    with pytest.raises(ClaudeCliError, match="pre-acceptance executable launch failure"):
        adapter(tmp_path, tmp_path / "missing-claude").execute(request(tmp_path))
    executable = tmp_path / "must-not-run"
    bad = AgentExecutionRequest(Invocation("RUN-C", "H001", "INV-C"), "p", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 1, permitted_routes=())
    with pytest.raises(ClaudeCliError, match="no permitted routes"):
        adapter(tmp_path, executable).execute(bad)
    assert not executable.exists()


def test_subprocess_tmpdir_is_short_and_cleaned_up_regardless_of_ambient_tmpdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    # A realistic long, human-readable ambient TMPDIR, as WFC's own launch.sh
    # sets it (Attempt-scoped scratch root); this is what previously leaked
    # into the Claude subprocess and broke its Bash-tool sandbox bridge.
    long_ambient = tmp_path / (
        "wfc-bubblewrap-fs-isolation-001-review-001-correction-002-20261106-01"
    )
    long_ambient.mkdir()
    monkeypatch.setenv("TMPDIR", str(long_ambient))
    monkeypatch.setenv("TMP", str(long_ambient))
    monkeypatch.setenv("TEMP", str(long_ambient))

    observed = tmp_path / "tmpdir_observed.json"
    executable = fake(tmp_path, f'''\
        import json, os, pathlib
        pathlib.Path({str(observed)!r}).write_text(json.dumps({{
            "tmpdir": os.environ.get("TMPDIR"), "tmp": os.environ.get("TMP"),
            "temp": os.environ.get("TEMP"),
            "tmpdir_exists": os.path.isdir(os.environ.get("TMPDIR", "")),
            "tmpdir_is_symlink": os.path.islink(os.environ.get("TMPDIR", "")),
            "tmpdir_realpath": os.path.realpath(os.environ.get("TMPDIR", "")),
        }}))
        print('{{"type":"result","subtype":"success","is_error":false}}')
    ''')
    settings = tmp_path / "claude-closed-settings.json"
    adapter(tmp_path, executable).execute(request(tmp_path))
    observation = json.loads(observed.read_text())
    granted = json.loads(settings.read_text())["sandbox"]["filesystem"]

    # Same short value across all three variables, independent of the long
    # ambient one, with enough headroom for Claude Code's own
    # claude-<uid>/<mangled-cwd>/<session-uuid>/<socket> suffix to stay
    # under the 108-byte AF_UNIX sun_path limit.
    assert observation["tmpdir"] == observation["tmp"] == observation["temp"]
    assert len(observation["tmpdir"]) <= 40
    assert observation["tmpdir"] != str(long_ambient)
    assert observation["tmpdir_exists"] is True

    # The short TMPDIR is a symlink; its real target resolves under the
    # dedicated external scratch location (the ambient long_ambient this
    # test stands in for), not under the short root itself.
    assert observation["tmpdir_is_symlink"] is True
    assert observation["tmpdir_realpath"] != observation["tmpdir"]
    assert observation["tmpdir_realpath"].startswith(str(long_ambient) + os.sep)

    # The sandbox filesystem grant names exactly that real resolved target,
    # never the symlink and never the external scratch's own ancestor.
    assert granted["allowRead"][-1] == observation["tmpdir_realpath"]
    assert granted["allowWrite"] == [observation["tmpdir_realpath"]]

    # Cleaned up again once the subprocess has exited: neither the symlink
    # itself nor its real target still exist (a dangling symlink would still
    # report not-exists via Path.exists(), so is_symlink() is checked too).
    tmpdir_path = Path(observation["tmpdir"])
    assert not tmpdir_path.is_symlink()
    assert not tmpdir_path.exists()
    assert not Path(observation["tmpdir_realpath"]).exists()


def test_subprocess_tmpdir_is_cleaned_up_even_on_timeout(tmp_path: Path):
    observed = tmp_path / "tmpdir_on_timeout.json"
    slow = fake(tmp_path, f'''\
        import json, os, pathlib, sys, time
        pathlib.Path({str(observed)!r}).write_text(json.dumps({{
            "tmpdir": os.environ.get("TMPDIR"),
            "tmpdir_realpath": os.path.realpath(os.environ.get("TMPDIR", "")),
        }}))
        sys.stdout.write("partial")
        sys.stdout.flush()
        time.sleep({BLOCKS_SECONDS})
    ''')
    outcome = adapter(tmp_path, slow).execute(request(tmp_path, timeout=KILLED_SECONDS))
    assert outcome.timed_out
    recorded = json.loads(observed.read_text())
    recorded_tmpdir = Path(recorded["tmpdir"])
    assert not recorded_tmpdir.is_symlink()
    assert not recorded_tmpdir.exists()
    assert not Path(recorded["tmpdir_realpath"]).exists()


def test_subprocess_tmpdir_symlink_and_real_target_are_cleaned_up_on_launch_failure(tmp_path: Path):
    observed = tmp_path / "tmpdir_on_failure.json"
    executable = fake(tmp_path, f'''\
        import json, os, pathlib, sys
        pathlib.Path({str(observed)!r}).write_text(json.dumps({{
            "tmpdir": os.environ.get("TMPDIR"),
            "tmpdir_realpath": os.path.realpath(os.environ.get("TMPDIR", "")),
        }}))
        sys.exit(7)
    ''')
    outcome = adapter(tmp_path, executable).execute(request(tmp_path))
    assert outcome.returncode == 7
    recorded = json.loads(observed.read_text())
    recorded_tmpdir = Path(recorded["tmpdir"])
    assert not recorded_tmpdir.is_symlink()
    assert not recorded_tmpdir.exists()
    assert not Path(recorded["tmpdir_realpath"]).exists()


def test_external_scratch_root_falls_back_when_ambient_default_coincides_with_short_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    # The stock Ubuntu/WSL default: no WFC launcher has exported
    # TMPDIR/TMP/TEMP, so tempfile.gettempdir() is consulted -- and on an
    # ordinary host that is _SHORT_TMP_ROOT itself. Without a distinct
    # fallback this collapses the short symlink and its own real target
    # onto one path, breaking every invocation (see the finding this
    # correction addresses).
    #
    # _SHORT_TMP_ROOT is rebound to a dedicated tmp_path sibling, distinct
    # from _WFC_FALLBACK_SCRATCH_ROOT below. The real constant is the host's
    # actual /tmp, which pytest's own tmp_path fixture may itself sit under
    # when no WFC launcher has relocated TMPDIR for this test process --
    # exactly the coincidence this test isolates, not a path this test's own
    # fixture should reproduce by accident.
    short_root_dir = tmp_path / "short-root"
    short_root_dir.mkdir()
    monkeypatch.setattr(claude_adapter_module, "_SHORT_TMP_ROOT", short_root_dir)
    monkeypatch.delenv("TMPDIR", raising=False)
    monkeypatch.delenv("TMP", raising=False)
    monkeypatch.delenv("TEMP", raising=False)
    monkeypatch.setattr(
        claude_adapter_module.tempfile, "gettempdir",
        lambda: str(claude_adapter_module._SHORT_TMP_ROOT),
    )
    fallback_root = tmp_path / "fallback-root"
    monkeypatch.setattr(claude_adapter_module, "_WFC_FALLBACK_SCRATCH_ROOT", fallback_root)

    observed = tmp_path / "coincidence_observed.json"
    executable = fake(tmp_path, f'''\
        import json, os, pathlib
        pathlib.Path({str(observed)!r}).write_text(json.dumps({{
            "tmpdir": os.environ.get("TMPDIR"),
            "tmpdir_realpath": os.path.realpath(os.environ.get("TMPDIR", "")),
        }}))
        print('{{"type":"result","subtype":"success","is_error":false}}')
    ''')
    settings = tmp_path / "claude-closed-settings.json"
    outcome = adapter(tmp_path, executable).execute(request(tmp_path))

    # The degenerate case does not raise, does not launch against a
    # collapsed path, and does not leave the real target un-granted.
    assert outcome.returncode == 0 and not outcome.timed_out
    observation = json.loads(observed.read_text())
    granted = json.loads(settings.read_text())["sandbox"]["filesystem"]
    tmpdir_path = Path(observation["tmpdir"])
    realpath = Path(observation["tmpdir_realpath"])
    short_root = claude_adapter_module._SHORT_TMP_ROOT.resolve()

    assert realpath != tmpdir_path
    assert realpath != short_root and short_root not in realpath.parents
    assert short_root == short_root_dir.resolve()
    assert str(realpath).startswith(str(fallback_root.resolve()) + os.sep)
    assert granted["allowWrite"] == [str(realpath)]

    # Cleaned up afterward like every other outcome.
    assert not tmpdir_path.is_symlink() and not tmpdir_path.exists()
    assert not realpath.exists()


def test_external_scratch_root_falls_back_when_operator_sets_tmpdir_to_short_root_explicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    # The same coincidence occurs whenever an operator or environment sets
    # TMPDIR=/tmp explicitly, independent of the gettempdir() platform
    # default exercised above.
    #
    # _SHORT_TMP_ROOT is rebound to a dedicated tmp_path sibling, distinct
    # from _WFC_FALLBACK_SCRATCH_ROOT below, for the same reason as the
    # preceding test: pytest's own tmp_path fixture may itself sit under the
    # host's real /tmp when no WFC launcher has relocated TMPDIR, which must
    # not be mistaken for the coincidence this test means to isolate.
    short_root_dir = tmp_path / "short-root"
    short_root_dir.mkdir()
    monkeypatch.setattr(claude_adapter_module, "_SHORT_TMP_ROOT", short_root_dir)
    monkeypatch.setenv("TMPDIR", str(short_root_dir))
    monkeypatch.setenv("TMP", str(short_root_dir))
    monkeypatch.setenv("TEMP", str(short_root_dir))
    fallback_root = tmp_path / "fallback-root"
    monkeypatch.setattr(claude_adapter_module, "_WFC_FALLBACK_SCRATCH_ROOT", fallback_root)

    observed = tmp_path / "explicit_coincidence_observed.json"
    executable = fake(tmp_path, f'''\
        import json, os, pathlib
        pathlib.Path({str(observed)!r}).write_text(json.dumps({{
            "tmpdir": os.environ.get("TMPDIR"),
            "tmpdir_realpath": os.path.realpath(os.environ.get("TMPDIR", "")),
        }}))
        print('{{"type":"result","subtype":"success","is_error":false}}')
    ''')
    outcome = adapter(tmp_path, executable).execute(request(tmp_path))

    assert outcome.returncode == 0 and not outcome.timed_out
    observation = json.loads(observed.read_text())
    tmpdir_path = Path(observation["tmpdir"])
    realpath = Path(observation["tmpdir_realpath"])
    short_root_resolved = claude_adapter_module._SHORT_TMP_ROOT.resolve()

    assert short_root_resolved == short_root_dir.resolve()
    assert realpath != short_root_resolved and short_root_resolved not in realpath.parents
    assert not tmpdir_path.is_symlink() and not tmpdir_path.exists()
    assert not realpath.exists()


def test_leftover_at_derived_paths_is_safely_superseded_when_owned_by_current_user(tmp_path: Path):
    instance = adapter(tmp_path, fake(tmp_path, '''\
        print('{"type":"result","subtype":"success","is_error":false}')
    '''))
    pending = request(tmp_path)
    tmp_dir = instance._short_subprocess_tmp_dir(pending)
    real_dir = instance._external_scratch_dir(pending)
    stale_target = real_dir.parent / "stale-unrelated-target"
    try:
        # A leftover real directory from an unclean prior shutdown, with
        # stale content inside it that a naive non-recursive cleanup would
        # miss.
        real_dir.mkdir(parents=True)
        (real_dir / "stale-leftover-file").write_text("from a previous attempt")
        # A leftover short symlink pointing at a (now different, soon to be
        # recreated) target, also from a prior invocation.
        stale_target.mkdir()
        tmp_dir.symlink_to(stale_target)

        outcome = instance.execute(pending)

        assert outcome.returncode == 0 and not outcome.timed_out
        assert not tmp_dir.is_symlink() and not tmp_dir.exists()
        assert not real_dir.exists()
    finally:
        shutil.rmtree(real_dir, ignore_errors=True)
        shutil.rmtree(stale_target, ignore_errors=True)
        if tmp_dir.is_symlink():
            tmp_dir.unlink()


def test_leftover_at_derived_path_not_owned_by_current_user_is_rejected_not_touched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    instance = adapter(tmp_path, tmp_path / "must-not-run")
    pending = request(tmp_path)
    real_dir = instance._external_scratch_dir(pending)
    real_dir.mkdir(parents=True)
    marker = real_dir / "not-wfc-owned-marker"
    marker.write_text("do not touch")
    try:
        impostor_uid = os.geteuid() + 1
        monkeypatch.setattr(claude_adapter_module.os, "geteuid", lambda: impostor_uid)
        with pytest.raises(ClaudeCliError, match="not owned by the current user"):
            instance.execute(pending)
        # Rejected, not superseded: the unrelated leftover is left exactly
        # as it was found.
        assert marker.read_text() == "do not touch"
    finally:
        shutil.rmtree(real_dir, ignore_errors=True)


def test_zero_exit_sandbox_refusal_does_not_retry_or_invent_transport_failure(tmp_path: Path):
    observed = tmp_path / "calls"
    executable = fake(tmp_path, f'''\
        import pathlib
        pathlib.Path({str(observed)!r}).write_text("one")
        print('{{"type":"result","subtype":"success","is_error":false}}')
    ''')
    outcome = adapter(tmp_path, executable).execute(request(tmp_path))
    assert observed.read_text() == "one"
    assert outcome.returncode == 0 and not outcome.timed_out and outcome.candidate_result is None


def test_explicit_direct_mode_grant_is_byte_identical_to_no_grant_at_all(tmp_path: Path):
    """A dispatch frame that always computes and passes a grant -- even a
    ``mode="direct"`` one -- must produce exactly the same settings and
    environment as an adapter constructed with ``boundary=None``
    (<<a-carrier>>): the grant's *mode* is the only thing that may ever
    select a behaviour, never its mere presence."""
    from dataclasses import replace as _replace

    from workflow_coordinator.execution_boundary import EXTERNAL_SCRATCH_DESTINATION
    from workflow_coordinator.execution_launcher import derive_boundary_grant

    observed_without = tmp_path / "observed-without.json"
    observed_with = tmp_path / "observed-with.json"

    def script(observed_path: Path) -> str:
        return f'''\
            import json, pathlib, sys
            arguments = sys.argv[1:]
            settings = pathlib.Path(arguments[arguments.index("--settings") + 1])
            pathlib.Path({str(observed_path)!r}).write_text(settings.read_text())
            print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                              "structured_output": {envelope(Invocation("RUN-C", "H001", "INV-C"))!r}}}))
        '''

    repository = tmp_path / "repo"
    repository.mkdir()
    without_grant = adapter(tmp_path, fake(tmp_path, script(observed_without)))
    without_grant.execute(request(repository))

    direct_grant = derive_boundary_grant(mode="direct", repository=repository, authorized_scope=())
    with_grant = _replace(
        without_grant, boundary=direct_grant, executable=str(fake(tmp_path, script(observed_with))),
    )
    with_grant.execute(request(repository))

    settings_without = json.loads(observed_without.read_text())
    settings_with = json.loads(observed_with.read_text())
    assert settings_without == settings_with
    assert str(EXTERNAL_SCRATCH_DESTINATION) not in json.dumps(settings_with)
