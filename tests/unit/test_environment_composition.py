"""Layer-1 tests of the provider-neutral environment composition (slice S3 of
`docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc`).

The composition per adapter and mode, its order and precedence, the
compatibility of ``WFC_CLAUDE_EXTRA_ENV_NAMES``, the reserved-name table and
the adapter-declaration check, the absence of any credential (I-5), the
untouched evidence environment (I-6), determinism and input immutability.
"""
from __future__ import annotations

import copy
import json
import os
import re
import stat
import textwrap
from pathlib import Path
from types import MappingProxyType

import pytest

import workflow_coordinator
from workflow_coordinator import claude_adapter as claude_adapter_module
from workflow_coordinator import codex_adapter as codex_adapter_module
from workflow_coordinator.adapter import ROUTING_RESULT_ENVELOPE_CONTRACT, AgentExecutionRequest, Invocation
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.evidence import snapshot_environment
from workflow_coordinator.resource_plan import (
    ADAPTER_KINDS,
    BASE_ENVIRONMENT_NAMES,
    CLAUDE_LAUNCH_PROFILE,
    CONSUMER_NAME_GRAMMAR,
    RESERVED_ENVIRONMENT_NAMES,
    SCRATCH_ENVIRONMENT_NAMES,
    EnvironmentNameError,
    EnvironmentPlan,
    EnvironmentSource,
    ReservedClass,
    ResourcePlanError,
    compose_environment,
    is_credential_name,
    is_reserved,
    reserved_entry,
    validate_adapter_environment_names,
    validate_claude_extra_environment_names,
    validate_name,
)

#: The imported package's own directory, not a path below this checkout.
SRC = Path(workflow_coordinator.__file__).resolve().parent
CODEX_NAMES = codex_adapter_module.ENVIRONMENT_NAMES
CLAUDE_NAMES = claude_adapter_module.ENVIRONMENT_NAMES

# Credentials and authentication facts a launch environment may hold; none
# may reach a composed environment by WFC's doing (I-5).
CREDENTIALS = {
    "OPENAI_API_KEY": "sk-secret", "CODEX_API_KEY": "codex-secret", "ANTHROPIC_API_KEY": "anthropic-secret",
    "ANTHROPIC_AUTH_TOKEN": "token", "CLAUDE_CODE_OAUTH_TOKEN": "oauth", "GITHUB_TOKEN": "ghp", "GH_TOKEN": "gh",
    "AWS_ACCESS_KEY_ID": "AKIA", "AWS_SECRET_ACCESS_KEY": "aws-secret", "AWS_SESSION_TOKEN": "aws-session",
    "SSH_AUTH_SOCK": "/run/agent.sock", "NPM_TOKEN": "npm", "DATABASE_PASSWORD": "pw",
    "WFC_BOUNDARY_AUTHENTICATION_PATH": "/home/example/.codex/auth.json",
}
# Unrelated launch variables, injection names and Runtime control variables.
UNRELATED = {
    "UNRELATED": "value", "EDITOR": "vi", "CARGO_HOME": "/opt/cargo", "WFC_TEST_INPUTS": "/opt/inputs",
    "LD_PRELOAD": "/tmp/evil.so", "LD_LIBRARY_PATH": "/tmp/lib", "NODE_OPTIONS": "--require /tmp/x.js",
    "BASH_ENV": "/tmp/rc", "CODEX_HOME": "/home/example/.codex", "CLAUDE_CODE_SESSION_ID": "nested",
    "WFC_CLAUDE_EXTRA_ENV_NAMES": "EXTRA_ONE", "WFC_PREPARE_PATH_PREPEND": "/opt/venv/bin",
    "WFC_WORK_AREA_MAX_BYTES": "1", "XDG_CONFIG_HOME": "/home/example/.config", "TERM": "xterm",
}
BASE = {"PATH": "/usr/bin:/bin", "HOME": "/home/example", "USER": "example", "LANG": "C.UTF-8"}
TEMPS = {"TMPDIR": "/scratch/tmp", "TMP": "/scratch/tmp", "TEMP": "/scratch/tmp"}
DECLARED = {"HTTPS_PROXY": "http://proxy.example:3128", "no_proxy": "localhost", "SSL_CERT_FILE": "/etc/ca.pem",
            "LC_ALL": "C.UTF-8"}
LAUNCH = {**UNRELATED, **CREDENTIALS, **DECLARED, **TEMPS, **BASE}


def _compose(adapter_kind: str, boundary: str, launch=None, **overrides):
    """`compose_environment` with each adapter's real inputs; ``overrides``
    replaces any keyword."""
    arguments = {
        "adapter": adapter_kind, "mode": boundary, "launch_environment": LAUNCH if launch is None else launch,
        "declared_names": CODEX_NAMES if adapter_kind == "codex_cli" else CLAUDE_NAMES,
        "scratch": "/tmp/s" if boundary == "bubblewrap" else (
            "/tmp/wfc-claude-0123456789abcdef" if adapter_kind == "claude_cli" else None),
    }
    arguments.update(overrides)
    return compose_environment(**arguments)


# -- the reserved-name table -------------------------------------------------

def test_reserved_table_is_well_formed():
    patterns = [entry.pattern for entry in RESERVED_ENVIRONMENT_NAMES]
    assert len(patterns) == len(set(patterns))
    for entry in RESERVED_ENVIRONMENT_NAMES:
        assert CONSUMER_NAME_GRAMMAR.fullmatch(entry.pattern.removesuffix("*")), entry
        if entry.reserved_class is ReservedClass.PROVIDER_OWNED:
            assert entry.owner in ADAPTER_KINDS
        else:
            assert entry.owner is None
    # The two names of the Claude Git read launch profile (FTR-WFC-GIT-READ-
    # MCP-SIDECAR S3, MD-10) are listed by name inside their family; the
    # always-on Claude launch-profile name (WI-CCW-001) is listed by name.
    assert {entry.pattern: entry.owner for entry in RESERVED_ENVIRONMENT_NAMES
            if entry.owner is not None} == {
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "claude_cli", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "claude_cli",
        "CLAUDE_CODE_*": "claude_cli", "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR": "claude_cli",
        "ANTHROPIC_*": "claude_cli", "CLAUDE_CONFIG_DIR": "claude_cli",
        "CODEX_*": "codex_cli"}


RESERVED = {
    "PATH": ReservedClass.WFC_OWNED, "HOME": ReservedClass.WFC_OWNED, "TMPDIR": ReservedClass.WFC_OWNED,
    "TMP": ReservedClass.WFC_OWNED, "TEMP": ReservedClass.WFC_OWNED,
    "WFC_BOUNDARY_AUTHENTICATION_PATH": ReservedClass.RUNTIME_CONTROL,
    "WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS": ReservedClass.RUNTIME_CONTROL,
    "WFC_BOUNDARY_FUTURE": ReservedClass.RUNTIME_CONTROL,
    "WFC_CLAUDE_EXTRA_ENV_NAMES": ReservedClass.RUNTIME_CONTROL,
    "WFC_PREPARE_PATH_PREPEND": ReservedClass.RUNTIME_CONTROL,
    "WFC_WORK_AREA_MAX_BYTES": ReservedClass.RUNTIME_CONTROL,
    "WFC_WORK_AREA_MAX_FILES": ReservedClass.RUNTIME_CONTROL,
    "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": ReservedClass.PROVIDER_OWNED,
    "CLAUDE_CODE_OAUTH_TOKEN": ReservedClass.PROVIDER_OWNED,
    "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR": ReservedClass.PROVIDER_OWNED,
    "ANTHROPIC_API_KEY": ReservedClass.PROVIDER_OWNED, "ANTHROPIC_BASE_URL": ReservedClass.PROVIDER_OWNED,
    "CLAUDE_CONFIG_DIR": ReservedClass.PROVIDER_OWNED, "WFC_ANTHROPIC_API_KEY_FILE": ReservedClass.RUNTIME_CONTROL,
    # GM-S4a of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION: the one
    # reserved prefix a Consumer Config's ``mcp_services`` credential
    # reference must use (GM-Q-5), so no consumer declaration and no operator
    # extra-name list can pass such a variable into a provider environment.
    "WFC_MCP_KNOWLEDGE_TOKEN_FILE": ReservedClass.RUNTIME_CONTROL,
    "CODEX_HOME": ReservedClass.PROVIDER_OWNED, "CODEX_API_KEY": ReservedClass.PROVIDER_OWNED,
    "CODEX_CA_CERTIFICATE": ReservedClass.PROVIDER_OWNED,
    "LD_PRELOAD": ReservedClass.INJECTION, "LD_LIBRARY_PATH": ReservedClass.INJECTION,
    "LD_AUDIT": ReservedClass.INJECTION, "DYLD_INSERT_LIBRARIES": ReservedClass.INJECTION,
    "GCONV_PATH": ReservedClass.INJECTION, "NODE_OPTIONS": ReservedClass.INJECTION,
    "BASH_ENV": ReservedClass.INJECTION, "ENV": ReservedClass.INJECTION,
    "BASH_FUNC_X": ReservedClass.INJECTION, "SHELLOPTS": ReservedClass.INJECTION,
    "BASHOPTS": ReservedClass.INJECTION, "PERL5OPT": ReservedClass.INJECTION,
    "RUBYOPT": ReservedClass.INJECTION, "JAVA_TOOL_OPTIONS": ReservedClass.INJECTION,
}


@pytest.mark.parametrize("name", sorted(RESERVED))
def test_every_reserved_name_is_refused_by_name_for_a_consumer(name: str):
    assert is_reserved(name)
    assert reserved_entry(name).reserved_class is RESERVED[name]
    with pytest.raises(EnvironmentNameError, match=f"{name} is reserved \\({RESERVED[name].value}"):
        validate_name(name)


@pytest.mark.parametrize("name", [
    "WFC_TEST_INPUTS", "WFC_TEST_PROFILE", "WFC_BIN", "WFC", "USER", "LANG", "CARGO_HOME", "CARGO_NET_OFFLINE",
    "CARGO_TARGET_DIR", "CARGO_INCREMENTAL", "PYTHONPYCACHEPREFIX", "DEV_VENV", "PATHS", "HOMEBREW_PREFIX",
    "TEMPLATE_DIR", "TMPX", "LDFLAGS", "NODE_ENV", "CLAUDE_MODEL", "CODEXX", "ENVIRONMENT", "X",
])
def test_project_and_development_names_stay_declarable(name: str):
    """The whole WFC_* prefix is not reserved (AC-3 on WFC itself), and a
    family reserves its prefix only."""
    assert not is_reserved(name)
    assert validate_name(name) == name


@pytest.mark.parametrize("name", [
    "", "lower", "Mixed", "1ABC", "_X", "A-B", "A B", "A=B", "A.B", "ÄB", "A\0", "A\n", None, 5, b"PATH",
])
def test_a_name_outside_the_grammar_is_refused(name):
    with pytest.raises(EnvironmentNameError, match=re.escape("does not match [A-Z][A-Z0-9_]*")):
        validate_name(name)


def test_every_runtime_control_variable_the_source_names_is_reserved():
    """Every ``WFC_*`` environment name the Runtime's source spells out is a
    control variable and in the table; a new one cannot slip past it."""
    names = set()
    for path in SRC.rglob("*.py"):
        names |= set(re.findall(r"""["'](WFC_[A-Z0-9_]+)["']""", path.read_text(encoding="utf-8")))
    assert names >= {
        "WFC_BOUNDARY_AUTHENTICATION_PATH", "WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS",
        "WFC_CLAUDE_EXTRA_ENV_NAMES", "WFC_PREPARE_PATH_PREPEND", "WFC_WORK_AREA_MAX_BYTES",
        "WFC_WORK_AREA_MAX_FILES"}
    for name in names:
        assert reserved_entry(name).reserved_class is ReservedClass.RUNTIME_CONTROL, name


def _assert_nothing_but_resource_plan_applies_the_consumer_table(package: Path) -> None:
    """No module below ``package`` but ``resource_plan`` applies the table; at
    least one module is read, so a moved tree fails instead of passing with
    nothing read."""
    paths = sorted(package.rglob("*.py"))
    assert paths, f"no product module found below {package}"
    for path in paths:
        if path.name == "resource_plan.py":
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\b(validate_name|is_reserved|reserved_entry)\b", text), path


def test_nothing_applies_the_consumer_table_yet():
    """S3 provides the table; S6 consumes it for consumers, inside
    ``resource_plan`` alone (``development_environment_from_data``), so no
    other module applies it."""
    _assert_nothing_but_resource_plan_applies_the_consumer_table(SRC)


def test_consumer_table_scan_fails_when_it_reads_no_module(tmp_path):
    with pytest.raises(AssertionError, match="no product module found"):
        _assert_nothing_but_resource_plan_applies_the_consumer_table(tmp_path)
    (tmp_path / "moved").mkdir()
    (tmp_path / "moved" / "module.py").write_text('"""Clean."""\n', encoding="utf-8")
    _assert_nothing_but_resource_plan_applies_the_consumer_table(tmp_path)


# -- adapter declarations ------------------------------------------------------

def test_both_adapters_declared_lists_pass_their_own_check():
    assert validate_adapter_environment_names("codex_cli", CODEX_NAMES) == CODEX_NAMES
    assert validate_adapter_environment_names("claude_cli", CLAUDE_NAMES) == CLAUDE_NAMES == ()


def test_the_codex_declared_list_is_the_documented_one():
    """The assumption the operator's direct-mode Codex smoke confirms; a
    change here is deliberate and documented with it."""
    assert CODEX_NAMES == (
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
        "http_proxy", "https_proxy", "all_proxy", "no_proxy",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "CODEX_CA_CERTIFICATE",
        "LC_ALL", "LC_CTYPE",
    )
    assert "CODEX_HOME" not in CODEX_NAMES  # slice S4
    assert not any(is_credential_name(name) for name in CODEX_NAMES)


@pytest.mark.parametrize(("adapter", "names", "message"), [
    ("codex_cli", ("LD_PRELOAD",), "reserved name LD_PRELOAD \\(injection"),
    ("codex_cli", ("ld_preload",), "reserved name ld_preload \\(injection"),
    ("codex_cli", ("NODE_OPTIONS",), "reserved name NODE_OPTIONS \\(injection"),
    ("claude_cli", ("BASH_ENV",), "reserved name BASH_ENV \\(injection"),
    ("codex_cli", ("OPENAI_API_KEY",), "credential-class name OPENAI_API_KEY"),
    ("codex_cli", ("CODEX_API_KEY",), "credential-class name CODEX_API_KEY"),
    ("codex_cli", ("github_token",), "credential-class name github_token"),
    ("claude_cli", ("ANTHROPIC_AUTH_TOKEN",), "credential-class name ANTHROPIC_AUTH_TOKEN"),
    ("claude_cli", ("SSH_AUTH_SOCK",), "credential-class name SSH_AUTH_SOCK"),
    ("codex_cli", ("AWS_SECRET_ACCESS_KEY",), "credential-class name AWS_SECRET_ACCESS_KEY"),
    ("codex_cli", ("NETRC",), "credential-class name NETRC"),
    ("codex_cli", ("CLAUDE_CODE_X",), "reserved name CLAUDE_CODE_X \\(provider_owned"),
    ("claude_cli", ("CODEX_HOME",), "reserved name CODEX_HOME \\(provider_owned"),
    ("codex_cli", ("WFC_BOUNDARY_AUTHENTICATION_PATH",), "reserved name WFC_BOUNDARY_AUTHENTICATION_PATH"),
    ("codex_cli", ("TMPDIR",), "reserved name TMPDIR \\(wfc_owned"),
    ("codex_cli", ("PATH",), "WFC base already composes"),
    ("codex_cli", ("path",), "WFC base already composes"),
    ("claude_cli", ("USER",), "WFC base already composes"),
    ("codex_cli", ("LANG",), "WFC base already composes"),
    ("codex_cli", ("A-B",), "invalid environment name"),
    ("codex_cli", ("",), "invalid environment name"),
    ("codex_cli", (None,), "invalid environment name"),
    ("codex_cli", ("LC_ALL", "LC_ALL"), "LC_ALL twice"),
    ("codex_cli", ["LC_ALL"], "must be a tuple"),
])
def test_an_inadmissible_adapter_declaration_is_a_named_refusal(adapter, names, message):
    with pytest.raises(EnvironmentNameError, match=message):
        validate_adapter_environment_names(adapter, names)


def test_a_provider_owned_family_is_declarable_by_its_owner_only():
    """The explicit exemption: the table keeps CODEX_* from a consumer and
    from Claude, not from the Codex adapter (for S4's CODEX_HOME)."""
    assert validate_adapter_environment_names("codex_cli", ("CODEX_HOME",)) == ("CODEX_HOME",)
    assert validate_adapter_environment_names("claude_cli", ("CLAUDE_CODE_X",)) == ("CLAUDE_CODE_X",)
    with pytest.raises(EnvironmentNameError):
        validate_name("CODEX_HOME")
    with pytest.raises(ResourcePlanError, match="unknown adapter kind"):
        validate_adapter_environment_names("gemini_cli", ())


@pytest.mark.parametrize(("module", "construct"), [
    (codex_adapter_module, lambda tmp_path: CodexCliAdapter(tmp_path, model="m", reasoning_effort="high")),
    (claude_adapter_module, lambda tmp_path: ClaudeCliAdapter(tmp_path, model="m", reasoning_effort="high")),
])
@pytest.mark.parametrize("bad", ["LD_PRELOAD", "OPENAI_API_KEY", "NODE_OPTIONS"])
def test_an_adapter_with_an_inadmissible_declared_list_refuses_construction(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, module, construct, bad: str):
    monkeypatch.delenv("WFC_CLAUDE_EXTRA_ENV_NAMES", raising=False)
    monkeypatch.setattr(module, "ENVIRONMENT_NAMES", (*module.ENVIRONMENT_NAMES, bad))
    with pytest.raises(EnvironmentNameError, match=bad):
        construct(tmp_path)


# -- composition ---------------------------------------------------------------

def _pre_s3_claude_environment(launch, extra_names, scratch_for_child):
    """The Claude adapter's own construction before S3, verbatim."""
    environment = {
        name: launch[name]
        for name in (*("PATH", "HOME", "USER", "LANG"), *extra_names)
        if name in launch
    }
    environment.update(TMPDIR=scratch_for_child, TMP=scratch_for_child, TEMP=scratch_for_child)
    return environment


@pytest.mark.parametrize("mode", ["direct", "bubblewrap"])
@pytest.mark.parametrize("extra", [
    (), ("EXTRA_ONE",), ("EXTRA_ONE", "MISSING"), ("PATH", "EXTRA_ONE", "EXTRA_ONE", "HOME"),
    ("UNRELATED", "OPENAI_API_KEY"), ("lower_case", "LANG"),
])
@pytest.mark.parametrize("launch", [
    LAUNCH, {**LAUNCH, "EXTRA_ONE": "one", "lower_case": "x"}, {"EXTRA_ONE": "only"}, {},
])
def test_claude_composition_is_byte_identical_to_the_pre_s3_construction(mode, extra, launch):
    """AC-1: the same names, values and order as before, including the
    extra names' duplicates and absences."""
    scratch = "/tmp/s" if mode == "bubblewrap" else "/tmp/wfc-claude-0123456789abcdef"
    composed = _compose("claude_cli", mode, launch, extra_names=extra, scratch=scratch)
    expected = _pre_s3_claude_environment(launch, extra, scratch)
    assert dict(composed.environment) == expected
    assert list(composed.environment.items()) == list(expected.items())


def test_codex_composition_against_a_launch_environment_with_secrets_and_unrelated_variables():
    """D5: exactly the WFC base, the Codex declared names present in the
    launch environment and the temporary variables; nothing else."""
    direct = _compose("codex_cli", "direct")
    assert list(direct.environment.items()) == [
        *BASE.items(),
        ("HTTPS_PROXY", "http://proxy.example:3128"), ("no_proxy", "localhost"),
        ("SSL_CERT_FILE", "/etc/ca.pem"), ("LC_ALL", "C.UTF-8"),
        *TEMPS.items(),
    ]
    view = _compose("codex_cli", "bubblewrap")
    assert dict(view.environment) == {**dict(direct.environment), "TMPDIR": "/tmp/s", "TMP": "/tmp/s",
                                      "TEMP": "/tmp/s"}
    for composed in (direct, view):
        assert not set(composed.environment) & (set(CREDENTIALS) | set(UNRELATED))


def test_codex_under_direct_passes_only_the_temporary_variables_the_launch_environment_has():
    composed = _compose("codex_cli", "direct", {**BASE, "TMPDIR": "/scratch/tmp"})
    assert dict(composed.environment) == {**BASE, "TMPDIR": "/scratch/tmp"}
    assert composed.plan == EnvironmentPlan(
        passed_names=(*BASE_ENVIRONMENT_NAMES, *CODEX_NAMES, *SCRATCH_ENVIRONMENT_NAMES))


def test_the_source_record_names_every_composed_name_in_order():
    composed = _compose("claude_cli", "direct", {**LAUNCH, "EXTRA_ONE": "one"},
                        extra_names=("EXTRA_ONE", "PATH"))
    assert composed.sources == (
        ("PATH", EnvironmentSource.BASE), ("HOME", EnvironmentSource.BASE), ("USER", EnvironmentSource.BASE),
        ("LANG", EnvironmentSource.BASE), ("EXTRA_ONE", EnvironmentSource.EXTRA_NAMES),
        ("TMPDIR", EnvironmentSource.SCRATCH), ("TMP", EnvironmentSource.SCRATCH),
        ("TEMP", EnvironmentSource.SCRATCH),
    )
    assert [name for name, _ in composed.sources] == list(composed.environment)
    assert composed.source_of("PATH") is EnvironmentSource.BASE  # named again; keeps its first source
    assert composed.source_of("UNRELATED") is None
    codex = _compose("codex_cli", "bubblewrap")
    assert codex.source_of("HTTPS_PROXY") is EnvironmentSource.ADAPTER
    assert codex.plan.assigned == (("TMPDIR", "/tmp/s"), ("TMP", "/tmp/s"), ("TEMP", "/tmp/s"))


@pytest.mark.parametrize(("overrides", "message"), [
    ({"adapter": "gemini_cli"}, "unknown adapter kind"),
    ({"mode": "chroot"}, "unrecognised boundary mode"),
    ({"launch_environment": [("PATH", "/bin")]}, "must be a mapping"),
    ({"declared_names": ("LD_PRELOAD",)}, "reserved name LD_PRELOAD"),
    ({"declared_names": ("OPENAI_API_KEY",)}, "credential-class"),
    ({"extra_names": ("EXTRA_ONE",)}, "Claude adapter only"),
    ({"extra_names": ("CLAUDE_CODE_X",)}, "invalid or reserved Claude CLI extra environment name"),
    ({"extra_names": ["EXTRA_ONE"]}, "must be a tuple"),
    # S6 admits the consumer part only as a resolved plan (tests/unit/
    # test_development_environment.py covers its composition).
    ({"development": (("CARGO_HOME", "/opt/cargo"),)}, "not a DevelopmentPlan"),
    ({"scratch": "/tmp/s"}, "references no scratch"),
    ({"mode": "bubblewrap", "scratch": None}, "requires its scratch"),
    ({"mode": "bubblewrap", "scratch": "/tmp/other"}, "under bubblewrap the scratch is /tmp/s"),
    ({"launch_environment": {"PATH": 5}}, "PATH is not a valid value"),
    ({"launch_environment": {"LC_ALL": "C\0"}}, "LC_ALL is not a valid value"),
])
def test_an_inadmissible_codex_composition_input_is_a_named_refusal(overrides, message):
    """I-9: never a silent fallback to the launch environment."""
    with pytest.raises(ResourcePlanError, match=message):
        _compose("codex_cli", "direct", **overrides)


@pytest.mark.parametrize(("overrides", "message"), [
    ({"scratch": None}, "requires its scratch"),
    ({"scratch": Path("/tmp/x")}, "as a path string"),
    ({"scratch": "tmp/x"}, "must be an absolute path"),
    ({"scratch": "/tmp/../x"}, "not a canonical path"),
    ({"extra_names": ("TMPDIR",)}, "invalid or reserved"),
])
def test_an_inadmissible_claude_composition_input_is_a_named_refusal(overrides, message):
    with pytest.raises(ResourcePlanError, match=message):
        _compose("claude_cli", "direct", **overrides)


def test_composition_is_deterministic_and_never_mutates_or_aliases_its_inputs():
    launch = dict(LAUNCH)
    before = copy.deepcopy(launch)
    declared = CODEX_NAMES
    first = _compose("codex_cli", "direct", launch, declared_names=declared)
    second = _compose("codex_cli", "direct", launch, declared_names=declared)
    assert first == second
    assert list(first.environment.items()) == list(second.environment.items())
    assert launch == before and declared is CODEX_NAMES
    assert isinstance(first.environment, MappingProxyType)
    with pytest.raises(TypeError):
        first.environment["PATH"] = "/evil"  # type: ignore[index]
    launch["PATH"] = "/changed"
    launch["OPENAI_API_KEY"] = "changed"
    assert first.environment["PATH"] == BASE["PATH"]


def test_the_composition_reads_no_process_environment_file_system_or_process(monkeypatch: pytest.MonkeyPatch):
    """Pure: the launch environment is the argument, never ``os.environ``."""
    import builtins
    import subprocess
    from unittest.mock import patch

    expected = _compose("codex_cli", "direct")

    def refuse(*args, **kwargs):
        raise AssertionError("the composition performed an effect")

    for name in list(os.environ):
        monkeypatch.delenv(name)
    with patch.object(builtins, "open", refuse), patch.object(os, "stat", refuse), \
            patch.object(os, "getenv", refuse), patch.object(subprocess, "Popen", refuse):
        composed = _compose("codex_cli", "direct")
    assert composed == expected and dict(composed.environment)["PATH"] == BASE["PATH"]


def test_composing_a_provider_environment_never_alters_or_aliases_the_evidence_environment():
    """I-6: the evidence environment stays the launch environment, byte for
    byte, whatever the provider's composition does."""
    snapshot = snapshot_environment(LAUNCH)
    before = dict(snapshot.values)
    for adapter, mode in (("claude_cli", "direct"), ("claude_cli", "bubblewrap"),
                          ("codex_cli", "direct"), ("codex_cli", "bubblewrap")):
        composed = _compose(adapter, mode, snapshot.values,
                            extra_names=("UNRELATED",) if adapter == "claude_cli" else ())
        assert composed.environment is not snapshot.values
        assert dict(snapshot.values) == before == {**LAUNCH}
        assert snapshot_environment(LAUNCH) == snapshot
        mutable = dict(composed.environment)
        mutable["PATH"] = "/evil"
        assert snapshot.values["PATH"] == BASE["PATH"]


# -- both adapters, end to end, with a fake provider -------------------------

def _fake(tmp_path: Path, observed: Path) -> Path:
    executable = tmp_path / "fake-provider"
    executable.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(f"""\
        import json, os, pathlib
        pathlib.Path({str(observed)!r}).write_text(json.dumps(dict(os.environ)))
    """), encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    return executable


@pytest.mark.parametrize("adapter_kind", ["claude_cli", "codex_cli"])
def test_no_credential_reaches_either_provider_and_the_launch_environment_is_untouched(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter_kind: str):
    """I-5 and I-6 through the real adapters: every credential and unrelated
    launch variable stays behind, and the Coordinator's own environment --
    which evidence snapshots -- is the same before and after."""
    short = tmp_path / "short"
    short.mkdir()
    monkeypatch.setattr(claude_adapter_module, "_SHORT_TMP_ROOT", short)
    for name, value in {**CREDENTIALS, **UNRELATED}.items():
        monkeypatch.setenv(name, value)
    # No operator extra names: what reaches Claude is WFC's doing alone.
    monkeypatch.delenv("WFC_CLAUDE_EXTRA_ENV_NAMES", raising=False)
    launch_before = dict(os.environ)
    before = snapshot_environment()
    observed = tmp_path / "environment.json"
    executable = _fake(tmp_path, observed)
    request = AgentExecutionRequest(
        Invocation("RUN-E", "H001", "INV-E"), "prompt", tmp_path, ROUTING_RESULT_ENVELOPE_CONTRACT, 10,
        permitted_routes=("broad_review",))
    if adapter_kind == "claude_cli":
        ClaudeCliAdapter(tmp_path, model="m", reasoning_effort="high", executable=str(executable)).execute(request)
    else:
        CodexCliAdapter(tmp_path, model="m", reasoning_effort="high", executable=str(executable)).execute(request)
    child = json.loads(observed.read_text())
    assert not set(child) & set(CREDENTIALS)
    assert not set(child) & set(UNRELATED)
    allowed = {*BASE_ENVIRONMENT_NAMES, *SCRATCH_ENVIRONMENT_NAMES,
               *(CODEX_NAMES if adapter_kind == "codex_cli" else CLAUDE_NAMES)}
    if adapter_kind == "claude_cli":
        # The adapter's own always-on assignment (WI-CCW-001), never a
        # launch-environment value.
        allowed |= {name for name, _ in CLAUDE_LAUNCH_PROFILE}
        assert child["CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR"] == "1"
    else:
        assert "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR" not in child
    # A Python child may add a coerced LC_CTYPE itself (PEP 538).
    assert set(child) - {"LC_CTYPE"} <= allowed
    assert dict(os.environ) == launch_before
    assert snapshot_environment() == before


def test_the_claude_extra_names_rule_is_unchanged():
    assert validate_claude_extra_environment_names(("EXTRA_ONE", "lower_ok", "WFC_BOUNDARY_X")) == (
        "EXTRA_ONE", "lower_ok", "WFC_BOUNDARY_X")
    for bad in ("CLAUDE_CODE_SESSION_ID", "TMPDIR", "TMP", "TEMP", "X=value", "", "1A"):
        with pytest.raises(EnvironmentNameError, match="invalid or reserved"):
            validate_claude_extra_environment_names((bad,))
