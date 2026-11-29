#!/usr/bin/env python3
"""S3 AC-9 host-discovery probe for FTR-WFC-AGENT-SKILL-DISTRIBUTION.

Standalone, standard-library-only tool run by hand by the maintainer or the
Operator; it is outside the package, the wheel and the required suite. Given
``--wfc PATH``, it installs the packaged skill into a freshly built, isolated
home and then asks each host *itself* which skills it sees -- Claude Code's
``stream-json`` init event, Codex's ``app-server skills/list`` -- without any
model usage or credentials. It never reads or writes the real ``HOME``,
``CLAUDE_CONFIG_DIR``, ``~/.claude`` or ``~/.agents``: every child environment
is built explicitly from an empty base, and every install path it reads is
asserted to lie inside the isolated home.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT = 20.0


class ProbeFailure(Exception):
    """A precise, reportable refusal -- never a crash with a traceback."""


# --------------------------------------------------------------------------
# Pure parsing and assertion logic (no subprocess, no filesystem).
# --------------------------------------------------------------------------

def parse_init_event(line: str) -> dict[str, Any]:
    """Parse Claude Code's first ``stream-json`` line as a ``system``/``init`` event."""
    try:
        event = json.loads(line)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ProbeFailure(f"first line is not valid JSON: {exc}") from exc
    is_system = isinstance(event, dict) and event.get("type") == "system"
    if not (is_system and event.get("subtype") == "init"):
        raise ProbeFailure(f"first line is not a system/init event: {line.strip()!r}")
    return event


def check_claude_init_event(event: dict[str, Any], name: str = "wfc") -> bool:
    """Returns whether ``name`` is in the init event's ``skills`` array."""
    skills = event.get("skills")
    if not isinstance(skills, list):
        raise ProbeFailure("init event has no 'skills' array")
    return name in skills


def _parsed_messages(lines: list[str]) -> list[dict[str, Any]]:
    """Decodes ``lines`` as JSON, silently skipping blank or malformed ones."""
    messages = []
    for line in lines:
        try:
            parsed = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(parsed, dict):
            messages.append(parsed)
    return messages


def find_jsonrpc_response(lines: list[str], response_id: int) -> dict[str, Any]:
    """Finds the JSON-RPC response with ``id == response_id`` among ``lines``."""
    for message in _parsed_messages(lines):
        if message.get("id") == response_id:
            return message
    raise ProbeFailure(f"no JSON-RPC response with id {response_id} found")


def check_codex_skills_result(
    message: dict[str, Any], expected_path: str, name: str = "wfc",
) -> None:
    """Raises precisely unless ``name`` has ``scope == "user"``, ``enabled``
    and ``path == expected_path`` in the ``skills/list`` response."""
    result = message.get("result")
    if not isinstance(result, dict):
        raise ProbeFailure("skills/list response has no 'result' object")
    data = result.get("data")
    if not isinstance(data, list) or not data:
        raise ProbeFailure("skills/list result has no 'data' entries")
    for entry in data:
        skills = entry.get("skills") if isinstance(entry, dict) else None
        if not isinstance(skills, list):
            continue
        for skill in skills:
            if not (isinstance(skill, dict) and skill.get("name") == name):
                continue
            if skill.get("scope") != "user":
                raise ProbeFailure(
                    f"skill {name!r} has scope {skill.get('scope')!r}, expected 'user'"
                )
            if skill.get("enabled") is not True:
                raise ProbeFailure(
                    f"skill {name!r} has enabled={skill.get('enabled')!r}, expected true"
                )
            if skill.get("path") != expected_path:
                raise ProbeFailure(
                    f"skill {name!r} has path {skill.get('path')!r}, expected {expected_path!r}"
                )
            return
    raise ProbeFailure(f"no skill named {name!r} found in skills/list result")


def build_child_env(
    base_env: dict[str, str],
    home: Path,
    *,
    claude_config_dir: Path | None = None,
    codex_home: Path | None = None,
) -> dict[str, str]:
    """Only ``HOME`` (the isolated home), a forwarded ``PATH``/locale and the one
    override requested; never the caller's real ``CLAUDE_CONFIG_DIR`` or ``CODEX_HOME``."""
    env = {"HOME": str(home)}
    for name in ("PATH", "LANG", "LC_ALL", "TMPDIR"):
        if name in base_env:
            env[name] = base_env[name]
    if claude_config_dir is not None:
        env["CLAUDE_CONFIG_DIR"] = str(claude_config_dir)
    if codex_home is not None:
        env["CODEX_HOME"] = str(codex_home)
    return env


def decide_exit_code(results: dict[str, str]) -> int:
    """0 only if every host that ran passed and at least one ran; 1 otherwise."""
    ran = [status for status in results.values() if status != "not_run"]
    if not ran or any(status == "fail" for status in ran):
        return 1
    return 0


def _assert_within(path: Path, root: Path) -> None:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise ProbeFailure(f"{path} is not inside the isolated home {root}") from exc


def _digest_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


# --------------------------------------------------------------------------
# Process control (bounded reads, bounded termination).
# --------------------------------------------------------------------------

def _read_line_with_timeout(stream, timeout: float) -> str | None:
    """Returns the next line, ``""`` at EOF, or ``None`` if ``timeout`` elapses first."""
    outcome: dict[str, str] = {}

    def _reader() -> None:
        outcome["line"] = stream.readline()

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return None
    return outcome.get("line", "")


def _terminate(proc: subprocess.Popen, timeout: float) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=timeout)


def _read_lines_until_id(stream, response_id: int, timeout: float) -> list[str]:
    deadline = time.monotonic() + timeout
    lines: list[str] = []
    while time.monotonic() < deadline:
        line = _read_line_with_timeout(stream, deadline - time.monotonic())
        if not line:
            break
        lines.append(line)
        try:
            message = json.loads(line)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(message, dict) and message.get("id") == response_id:
            break
    return lines


# --------------------------------------------------------------------------
# Per-host probes.
# --------------------------------------------------------------------------

def _install_skill(wfc: str, host: str, env: dict[str, str], cwd: Path, timeout: float) -> None:
    try:
        completed = subprocess.run(
            [wfc, "skill", "install", host],
            cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProbeFailure(f"could not run '{wfc} skill install {host}': {exc}") from exc
    if completed.returncode != 0:
        raise ProbeFailure(
            f"'{wfc} skill install {host}' failed (exit {completed.returncode}): "
            f"{completed.stderr.strip()}"
        )


def probe_claude(args: argparse.Namespace, home: Path) -> dict[str, Any]:
    skill_path = home / "claude-config" / "skills" / "wfc"
    record: dict[str, Any] = {
        "host": "claude", "result": "not_run", "reason": None,
        "host_version": None, "skill_path": str(skill_path), "skill_digest": None,
    }
    if shutil.which(args.claude) is None:
        record["reason"] = f"executable not found: {args.claude}"
        return record

    try:
        _assert_within(skill_path, home)
        env = build_child_env(os.environ, home, claude_config_dir=home / "claude-config")
        _install_skill(args.wfc, "claude", env, home, args.timeout)
        record["skill_digest"] = _digest_file(skill_path / "SKILL.md")
        try:
            proc = subprocess.Popen(
                [args.claude, "-p", "ping", "--output-format", "stream-json", "--verbose"],
                cwd=str(home), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            )
        except OSError as exc:
            raise ProbeFailure(f"could not start {args.claude}: {exc}") from exc
        try:
            line = _read_line_with_timeout(proc.stdout, args.timeout)
        finally:
            _terminate(proc, args.timeout)
        if not line:
            raise ProbeFailure(f"no output from {args.claude} within {args.timeout}s")
        event = parse_init_event(line)
        record["host_version"] = event.get("claude_code_version")
        if not check_claude_init_event(event):
            raise ProbeFailure("'wfc' not in init event's 'skills' array")
    except ProbeFailure as exc:
        record["result"] = "fail"
        record["reason"] = str(exc)
        return record

    record["result"] = "pass"
    return record


def probe_codex(args: argparse.Namespace, home: Path, codex_home: Path) -> dict[str, Any]:
    skill_path = home / ".agents" / "skills" / "wfc"
    record: dict[str, Any] = {
        "host": "codex", "result": "not_run", "reason": None,
        "host_version": None, "skill_path": str(skill_path), "skill_digest": None,
        "user_agent": None,
    }
    if shutil.which(args.codex) is None:
        record["reason"] = f"executable not found: {args.codex}"
        return record

    try:
        _assert_within(skill_path, home)
        _assert_within(codex_home, home)
        env = build_child_env(os.environ, home, codex_home=codex_home)
        _install_skill(args.wfc, "codex", env, home, args.timeout)
        record["skill_digest"] = _digest_file(skill_path / "SKILL.md")
        record["host_version"] = _codex_version(args.codex, env, args.timeout)

        try:
            proc = subprocess.Popen(
                [args.codex, "app-server"],
                cwd=str(home), env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True,
            )
        except OSError as exc:
            raise ProbeFailure(f"could not start {args.codex} app-server: {exc}") from exc
        try:
            messages = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "clientInfo": {"name": "wfc-skill-host-probe", "version": "0"},
                    "capabilities": {},
                }},
                {"jsonrpc": "2.0", "method": "initialized", "params": {}},
                {
                    "jsonrpc": "2.0", "id": 2, "method": "skills/list",
                    "params": {"cwds": [str(home)]},
                },
            ]
            try:
                for message in messages:
                    proc.stdin.write(json.dumps(message) + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                raise ProbeFailure(f"could not write to {args.codex} app-server: {exc}") from exc
            lines = _read_lines_until_id(proc.stdout, 2, args.timeout)
        finally:
            _terminate(proc, args.timeout)

        initialize_message = next(
            (message for message in _parsed_messages(lines) if message.get("id") == 1), None,
        )
        if initialize_message is not None and isinstance(initialize_message.get("result"), dict):
            record["user_agent"] = initialize_message["result"].get("userAgent")

        response = find_jsonrpc_response(lines, 2)
        expected_path = str(skill_path / "SKILL.md")
        check_codex_skills_result(response, expected_path)
    except ProbeFailure as exc:
        record["result"] = "fail"
        record["reason"] = str(exc)
        return record

    record["result"] = "pass"
    return record


def _codex_version(executable: str, env: dict[str, str], timeout: float) -> str | None:
    try:
        completed = subprocess.run(
            [executable, "--version"], env=env, capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


# --------------------------------------------------------------------------
# Reporting.
# --------------------------------------------------------------------------

def format_summary(results: dict[str, dict[str, Any]]) -> str:
    parts = []
    for host, record in results.items():
        suffix = f" ({record['reason']})" if record.get("reason") else ""
        parts.append(f"{host}: {record['result']}{suffix}")
    return "; ".join(parts)


# --------------------------------------------------------------------------
# CLI.
# --------------------------------------------------------------------------

@contextlib.contextmanager
def _isolated_home(keep: bool):
    home = Path(tempfile.mkdtemp(prefix="wfc-skill-host-probe-"))
    try:
        yield home
    finally:
        if keep:
            print(f"kept isolated home: {home}", file=sys.stderr)
        else:
            shutil.rmtree(home, ignore_errors=True)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wfc", required=True, help="the 'wfc' executable under test")
    parser.add_argument("--host", choices=("claude", "codex", "both"), default="both")
    parser.add_argument("--claude", default="claude", help="the Claude Code executable")
    parser.add_argument("--codex", default="codex", help="the Codex executable")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, metavar="SECONDS")
    parser.add_argument("--json", action="store_true", help="print only the JSON report")
    parser.add_argument("--keep-home", action="store_true", help="do not delete the isolated home")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    hosts = ("claude", "codex") if args.host == "both" else (args.host,)

    with _isolated_home(args.keep_home) as home:
        results: dict[str, dict[str, Any]] = {}
        if "claude" in hosts:
            results["claude"] = probe_claude(args, home)
        if "codex" in hosts:
            codex_home = home / "codex-home"
            codex_home.mkdir(parents=True, exist_ok=True)
            results["codex"] = probe_codex(args, home, codex_home)

    print(json.dumps(results, sort_keys=True))
    if not args.json:
        print(format_summary(results))
    return decide_exit_code({host: record["result"] for host, record in results.items()})


if __name__ == "__main__":
    raise SystemExit(main())
