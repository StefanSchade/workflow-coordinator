"""Tests for the standalone S3 AC-9 host-discovery probe.

No test here needs ``claude``, ``codex`` or a network. The parsing and
assertion logic is exercised with inline fixtures that copy the real host
shapes; two end-to-end tests drive the full control flow against small fake
executables written to a temporary directory.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "wfc_skill_host_probe", Path(__file__).resolve().parents[2] / "scripts/wfc_skill_host_probe.py"
)
probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(probe)


def _fake(tmp_path: Path, name: str, body: str) -> Path:
    executable = tmp_path / name
    executable.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    executable.chmod(0o755)
    return executable


# --------------------------------------------------------------------------
# parse_init_event / check_claude_init_event.
# --------------------------------------------------------------------------

def test_parse_init_event_accepts_the_real_shape():
    line = json.dumps({
        "type": "system", "subtype": "init", "skills": ["wfc"],
        "slash_commands": ["/wfc"], "claude_code_version": "2.1.322",
    })
    event = probe.parse_init_event(line)
    assert event["claude_code_version"] == "2.1.322"
    assert probe.check_claude_init_event(event) is True


def test_parse_init_event_rejects_malformed_json():
    with pytest.raises(probe.ProbeFailure, match="not valid JSON"):
        probe.parse_init_event("{not json")


def test_parse_init_event_rejects_the_wrong_event_shape():
    with pytest.raises(probe.ProbeFailure, match="not a system/init event"):
        probe.parse_init_event(json.dumps({"type": "result", "subtype": "success"}))


def test_check_claude_init_event_reports_wfc_absent():
    event = {"type": "system", "subtype": "init", "skills": ["other-skill"]}
    assert probe.check_claude_init_event(event) is False


def test_check_claude_init_event_rejects_a_missing_skills_array():
    with pytest.raises(probe.ProbeFailure, match="no 'skills' array"):
        probe.check_claude_init_event({"type": "system", "subtype": "init"})


# --------------------------------------------------------------------------
# find_jsonrpc_response / check_codex_skills_result.
# --------------------------------------------------------------------------

_INIT_RESPONSE = json.dumps(
    {"jsonrpc": "2.0", "id": 1, "result": {"userAgent": "codex-cli/0.167.0"}}
)


def _skills_response(*, scope="user", enabled=True, path="/home/probe/.agents/skills/wfc/SKILL.md"):
    return json.dumps({
        "jsonrpc": "2.0", "id": 2,
        "result": {"data": [{"skills": [
            {"name": "wfc", "path": path, "scope": scope, "enabled": enabled},
        ]}]},
    })


def test_find_jsonrpc_response_skips_malformed_and_unrelated_lines():
    lines = ["not json", "", _INIT_RESPONSE, _skills_response()]
    response = probe.find_jsonrpc_response(lines, 2)
    assert response["id"] == 2


def test_find_jsonrpc_response_raises_when_the_id_is_missing():
    with pytest.raises(probe.ProbeFailure, match="no JSON-RPC response with id 2"):
        probe.find_jsonrpc_response(["not json", _INIT_RESPONSE], 2)


def test_check_codex_skills_result_accepts_the_expected_shape():
    expected_path = "/home/probe/.agents/skills/wfc/SKILL.md"
    message = json.loads(_skills_response(path=expected_path))
    probe.check_codex_skills_result(message, expected_path)  # does not raise


def test_check_codex_skills_result_rejects_wfc_absent():
    message = json.loads(_skills_response())
    message["result"]["data"][0]["skills"][0]["name"] = "other-skill"
    with pytest.raises(probe.ProbeFailure, match="no skill named 'wfc'"):
        probe.check_codex_skills_result(message, "/home/probe/.agents/skills/wfc/SKILL.md")


def test_check_codex_skills_result_rejects_the_wrong_scope():
    message = json.loads(_skills_response(scope="project"))
    with pytest.raises(probe.ProbeFailure, match="expected 'user'"):
        probe.check_codex_skills_result(message, "/home/probe/.agents/skills/wfc/SKILL.md")


def test_check_codex_skills_result_rejects_disabled():
    message = json.loads(_skills_response(enabled=False))
    with pytest.raises(probe.ProbeFailure, match="expected true"):
        probe.check_codex_skills_result(message, "/home/probe/.agents/skills/wfc/SKILL.md")


def test_check_codex_skills_result_rejects_the_wrong_path():
    message = json.loads(_skills_response(path="/elsewhere/wfc/SKILL.md"))
    with pytest.raises(probe.ProbeFailure, match="has path"):
        probe.check_codex_skills_result(message, "/home/probe/.agents/skills/wfc/SKILL.md")


def test_check_codex_skills_result_rejects_a_missing_result_object():
    with pytest.raises(probe.ProbeFailure, match="no 'result' object"):
        probe.check_codex_skills_result({"jsonrpc": "2.0", "id": 2}, "/x")


def test_check_codex_skills_result_rejects_missing_data():
    with pytest.raises(probe.ProbeFailure, match="no 'data' entries"):
        probe.check_codex_skills_result({"jsonrpc": "2.0", "id": 2, "result": {}}, "/x")


# --------------------------------------------------------------------------
# build_child_env.
# --------------------------------------------------------------------------

def test_build_child_env_never_leaks_the_caller_s_real_home_paths(tmp_path):
    real_env = {
        "HOME": "/home/real-user",
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "CLAUDE_CONFIG_DIR": "/home/real-user/.claude-real",
        "CODEX_HOME": "/home/real-user/.codex-real",
        "SOME_UNRELATED_VAR": "value",
    }
    isolated_home = tmp_path / "isolated"

    env = probe.build_child_env(
        real_env, isolated_home,
        claude_config_dir=isolated_home / "claude-config", codex_home=isolated_home / "codex-home",
    )

    assert env["HOME"] == str(isolated_home)
    assert env["PATH"] == "/usr/bin:/bin"
    assert env["LANG"] == "C.UTF-8"
    assert env["CLAUDE_CONFIG_DIR"] == str(isolated_home / "claude-config")
    assert env["CODEX_HOME"] == str(isolated_home / "codex-home")
    assert "SOME_UNRELATED_VAR" not in env
    assert "/home/real-user" not in " ".join(env.values())


def test_build_child_env_omits_unrequested_overrides(tmp_path):
    real_env = {"HOME": "/home/real-user", "CLAUDE_CONFIG_DIR": "/home/real-user/.claude-real"}
    env = probe.build_child_env(real_env, tmp_path)
    assert "CLAUDE_CONFIG_DIR" not in env
    assert "CODEX_HOME" not in env
    assert env["HOME"] == str(tmp_path)


# --------------------------------------------------------------------------
# decide_exit_code / format_summary.
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("results", "expected"),
    [
        ({"claude": "pass", "codex": "pass"}, 0),
        ({"claude": "pass", "codex": "not_run"}, 0),
        ({"claude": "fail", "codex": "pass"}, 1),
        ({"claude": "not_run", "codex": "not_run"}, 1),
        ({"claude": "fail"}, 1),
    ],
)
def test_decide_exit_code(results, expected):
    assert probe.decide_exit_code(results) == expected


def test_format_summary_includes_the_reason_only_when_present():
    summary = probe.format_summary({
        "claude": {"result": "pass", "reason": None},
        "codex": {"result": "fail", "reason": "boom"},
    })
    assert summary == "claude: pass; codex: fail (boom)"


# --------------------------------------------------------------------------
# _assert_within / _digest_file.
# --------------------------------------------------------------------------

def test_assert_within_rejects_a_path_outside_the_isolated_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    with pytest.raises(probe.ProbeFailure, match="is not inside the isolated home"):
        probe._assert_within(tmp_path / "elsewhere", home)


def test_assert_within_accepts_a_path_inside_the_isolated_home(tmp_path):
    home = tmp_path / "home"
    (home / "skills" / "wfc").mkdir(parents=True)
    probe._assert_within(home / "skills" / "wfc", home)  # does not raise


def test_digest_file_returns_none_for_a_missing_file(tmp_path):
    assert probe._digest_file(tmp_path / "missing.md") is None


def test_digest_file_matches_sha256_of_the_content(tmp_path):
    path = tmp_path / "SKILL.md"
    path.write_bytes(b"skill content\n")
    import hashlib
    assert probe._digest_file(path) == hashlib.sha256(b"skill content\n").hexdigest()


# --------------------------------------------------------------------------
# Host executable not found -- no subprocess involved.
# --------------------------------------------------------------------------

def test_probe_claude_reports_not_run_when_the_executable_is_missing(tmp_path):
    args = argparse.Namespace(
        claude=str(tmp_path / "does-not-exist"), wfc="irrelevant", timeout=1.0,
    )
    record = probe.probe_claude(args, tmp_path)
    assert record == {
        "host": "claude", "result": "not_run",
        "reason": f"executable not found: {tmp_path / 'does-not-exist'}",
        "host_version": None, "skill_path": str(tmp_path / "claude-config/skills/wfc"),
        "skill_digest": None,
    }


def test_probe_codex_reports_not_run_when_the_executable_is_missing(tmp_path):
    args = argparse.Namespace(codex=str(tmp_path / "does-not-exist"), wfc="irrelevant", timeout=1.0)
    record = probe.probe_codex(args, tmp_path, tmp_path / "codex-home")
    assert record["result"] == "not_run"
    assert record["reason"] == f"executable not found: {tmp_path / 'does-not-exist'}"


# --------------------------------------------------------------------------
# End-to-end control flow against fake host executables.
# --------------------------------------------------------------------------

_FAKE_WFC = '''
import os
import sys
from pathlib import Path

host = sys.argv[3]
home = Path(os.environ["HOME"])
if host == "claude":
    destination = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "skills" / "wfc"
else:
    destination = home / ".agents" / "skills" / "wfc"
destination.mkdir(parents=True, exist_ok=True)
(destination / "SKILL.md").write_text("fake wfc skill\\n", encoding="utf-8")
'''

_FAKE_CLAUDE = '''
import json
import time

print(json.dumps({
    "type": "system", "subtype": "init", "skills": ["wfc"], "slash_commands": ["/wfc"],
    "claude_code_version": "2.1.322",
}), flush=True)
time.sleep(30)
'''


def _fake_codex(*, scope="user"):
    return f'''
import json
import os
import sys
import time
from pathlib import Path

if "--version" in sys.argv:
    print("codex-cli 0.167.0", flush=True)
    sys.exit(0)

skill_path = Path(os.environ["HOME"]) / ".agents" / "skills" / "wfc" / "SKILL.md"
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    message = json.loads(line)
    if message.get("method") == "initialize":
        print(json.dumps({{
            "jsonrpc": "2.0", "id": message["id"], "result": {{"userAgent": "codex-cli/0.167.0"}},
        }}), flush=True)
    elif message.get("method") == "skills/list":
        print(json.dumps({{
            "jsonrpc": "2.0", "id": message["id"], "result": {{"data": [{{"skills": [
                {{"name": "wfc", "path": str(skill_path), "scope": {scope!r}, "enabled": True}}
            ]}}]}},
        }}), flush=True)
        break
time.sleep(30)
'''


def test_probe_passes_for_both_hosts_against_fake_host_executables(tmp_path, capsys):
    fake_wfc = _fake(tmp_path, "fake-wfc", _FAKE_WFC)
    fake_claude = _fake(tmp_path, "fake-claude", _FAKE_CLAUDE)
    fake_codex = _fake(tmp_path, "fake-codex", _fake_codex())

    exit_code = probe.main([
        "--wfc", str(fake_wfc), "--claude", str(fake_claude), "--codex", str(fake_codex),
        "--timeout", "5", "--json",
    ])

    assert exit_code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["claude"]["result"] == "pass"
    assert report["claude"]["host_version"] == "2.1.322"
    assert report["claude"]["skill_digest"] is not None
    assert report["codex"]["result"] == "pass"
    assert report["codex"]["host_version"] == "codex-cli 0.167.0"
    assert report["codex"]["user_agent"] == "codex-cli/0.167.0"
    assert report["codex"]["skill_path"].endswith("/.agents/skills/wfc")


def test_probe_reports_a_precise_failure_for_the_wrong_scope(tmp_path, capsys):
    fake_wfc = _fake(tmp_path, "fake-wfc", _FAKE_WFC)
    fake_codex = _fake(tmp_path, "fake-codex", _fake_codex(scope="project"))

    exit_code = probe.main([
        "--wfc", str(fake_wfc), "--host", "codex", "--codex", str(fake_codex),
        "--timeout", "5", "--json",
    ])

    assert exit_code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["codex"]["result"] == "fail"
    assert "expected 'user'" in report["codex"]["reason"]
    assert "claude" not in report


# --------------------------------------------------------------------------
# CLI usage errors.
# --------------------------------------------------------------------------

def test_missing_required_wfc_argument_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        probe.main([])
    assert excinfo.value.code == 2


def test_invalid_host_choice_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        probe.main(["--wfc", "irrelevant", "--host", "nonsense"])
    assert excinfo.value.code == 2
