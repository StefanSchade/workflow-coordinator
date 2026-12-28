"""Access selection and the API path (slices S2 and S3 of
`docs/backlog/FTR-WFC-ANTHROPIC-API-ADAPTER.adoc`), qualification Layer 1.

Since S3 ``access: api_key`` is admitted under ``bubblewrap`` too: the
dispatch frame binds the admitted key file as the invocation's one
credential in place of the subscription credential, the view's validation
refuses an overlapping key file by name without printing its path, and the
probe runs through the provider's own launch plan. Here the frame's
decisions and records are observed with the launch run outside a view
(``_unconfined_bubblewrap``); the launch shapes are pinned by the golden
baseline and the real view by ``tests/integration/test_api_key_bwrap.py``.

Deterministic, offline, without a credential: a scripted stand-in ``claude``
answers the pre-dispatch ``auth status --json`` probe and the provider call.
Covered: the ``access``/``max_budget_usd`` precedence and source labels,
every refusal with its text, the byte-identical all-subscription envelope and
the pinned ``api_key`` envelope, the plan display, the key-file admission by
metadata alone, the generated settings and argv, the two-field probe rule
through the adapter, the dispatch frame end to end, the key-shape redaction
and the archive guard. Nothing here reads a key: the synthetic key file
holds a sentinel that must never appear in any record.

What the stand-in cannot show stays an *Assumption, needs live
qualification (L2)*: that the real CLI accepts and enforces
``sandbox.credentials.files``, that agent commands cannot read the key file,
that ``auth status`` honours a settings file path, and how
``--max-budget-usd`` stops an invocation.
"""
from __future__ import annotations

import builtins
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import textwrap
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest
import yaml

from workflow_coordinator import api_access, claude_adapter as claude_adapter_module, operator
from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    AgentExecutionOutcome,
    AgentExecutionRequest,
    ExecutionNotStartedError,
    Invocation,
)
from workflow_coordinator.api_access import (
    API_KEY_FILE_VARIABLE,
    KEY_SHAPE_MARKER,
    REDACTED_KEY_FILE,
    ApiAccessError,
    admit_api_key_file,
    evaluate_authentication,
    max_budget_usd_value,
    redact_key_shapes,
    settings_name_a_key_file,
)
from workflow_coordinator.claude_adapter import ClaudeAuthenticationRefused, ClaudeCliAdapter, ClaudeCliError
from workflow_coordinator.codex_adapter import CodexCliAdapter
from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.execution_boundary import BoundaryConfigurationError
from workflow_coordinator.execution_launcher import BoundaryGrant, LaunchPlan, PreparedLaunch, validate_grant
from workflow_coordinator.frontdoor import archive as ar
from workflow_coordinator.frontdoor import audit as au
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.frontdoor import report as rp
from workflow_coordinator.frontdoor.config import (
    consumer_config_from_yaml,
    execution_defaults_from_flags,
    execution_overrides_from_flags,
    resolve_execution,
)
from workflow_coordinator.frontdoor.plan import render_effective_execution_lines
from workflow_coordinator.model import (
    ExecutionBinding,
    RepositoryPolicy,
    RunExecutionConfiguration,
    RunStatus,
    WorkflowRole,
    WorkItem,
    new_run,
)
from workflow_coordinator.operator import OperatorPreflightError, run_serial_hops
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.resource_plan import (
    Access,
    EnvironmentPlan,
    Origin,
    ResourceClass,
    ResourcePlanError,
    compose_environment,
    resolve_resource_plan,
)
from workflow_coordinator.serialization import (
    ValidationError,
    execution_binding_to_data,
    run_execution_configuration_from_yaml,
)
from workflow_coordinator.slice4 import Slice4Error, checkout_state_root, register_checkout
from tests.fixtures.bp6 import archive_builder as ab
from tests.support import phase, prepared_evidence, profile, route, simulated_observation

PHASES = ("broad_review", "correct", "focused_review", "implement")
# Synthetic, and assembled at run time so this source file holds no
# key-shaped literal (a repository scan or an archived diff never meets one).
SENTINEL = "sk-ant-" + "api03-SYNTHETIC-sentinel-never-a-real-key-0000000000"
CONFIG = """\
schema_version: 2
repository_name: fixture
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 4
default_execution: {adapter: claude_cli, model: m, reasoning: high}
"""


def _config(extra: str = "", *, default: str | None = None):
    text = CONFIG if default is None else CONFIG.replace(
        "default_execution: {adapter: claude_cli, model: m, reasoning: high}", default)
    return consumer_config_from_yaml(text + extra)


def _resolve(extra: str = "", *, overrides=(), defaults=(), default: str | None = None):
    return resolve_execution(
        _config(extra, default=default), execution_overrides_from_flags(list(overrides)), PHASES,
        defaults=execution_defaults_from_flags(list(defaults)),
    )


# -- the binding fields: precedence, source labels, refusals ---------------

def test_access_unnamed_by_every_layer_is_subscription_from_wfc_default():
    """No layer decided it, so ``sources`` names none (as before S2) and the
    display shows the default's own source label."""
    envelope = _resolve()
    for name in PHASES:
        binding = envelope.configuration.phase_bindings[name]
        assert (binding.access, binding.max_budget_usd) == ("subscription", None)
        assert set(envelope.sources[name]) == {"adapter", "model", "reasoning"}
    assert all(line.endswith("access=subscription [wfc:default]")
               for line in render_effective_execution_lines(envelope)[1:])


def test_an_all_subscription_envelope_keeps_todays_exact_bytes_and_digest():
    """The envelope text is the pre-S2 text: no key is added, and naming
    ``access: subscription`` explicitly changes nothing either."""
    expected = yaml.safe_dump({"schema_version": 2, "phase_bindings": {
        name: {"adapter": "claude_cli", "model": "m", "reasoning": "high"} for name in sorted(PHASES)}},
        sort_keys=False, allow_unicode=True)
    plain = _resolve()
    explicit = _resolve(default="default_execution: {adapter: claude_cli, model: m, reasoning: high, "
                                "access: subscription}")
    assert plain.text == explicit.text == expected
    assert plain.digest == explicit.digest == hashlib.sha256(expected.encode()).hexdigest()
    assert "access" not in plain.text and "max_budget_usd" not in plain.text


def test_each_layer_decides_access_field_by_field_with_its_source_label():
    config_phase = "phase_execution:\n  implement: {access: api_key, max_budget_usd: '0.50'}\n"
    envelope = _resolve(config_phase)
    assert envelope.sources["implement"]["access"] == "config:phase_execution"
    assert envelope.sources["implement"]["max_budget_usd"] == "config:phase_execution"
    assert "access" not in envelope.sources["broad_review"]

    envelope = _resolve(config_phase, overrides=["implement.max_budget_usd=2"])
    assert envelope.configuration.phase_bindings["implement"].max_budget_usd == "2"
    assert envelope.sources["implement"]["max_budget_usd"] == "cli:--execution-override"
    assert envelope.sources["implement"]["access"] == "config:phase_execution"

    envelope = _resolve(defaults=["access=api_key", "max_budget_usd=0.25"])
    for name in PHASES:
        assert envelope.sources[name]["access"] == "cli:--execution-default"
        assert envelope.configuration.phase_bindings[name].max_budget_usd == "0.25"

    envelope = _resolve(default="default_execution: {adapter: claude_cli, model: m, reasoning: high, "
                                "access: api_key, max_budget_usd: '1.00'}")
    assert envelope.sources["correct"]["access"] == "config:default_execution"
    assert envelope.sources["correct"]["max_budget_usd"] == "config:default_execution"


def test_a_cap_left_on_a_phase_moved_back_to_subscription_is_refused():
    """A Run-wide cap meets a phase moved back to subscription: refused,
    never silently dropped."""
    with pytest.raises(CommissionError, match="max_budget_usd is set but access is subscription"):
        _resolve(default="default_execution: {adapter: claude_cli, model: m, reasoning: high, "
                         "access: api_key, max_budget_usd: '1.00'}",
                 overrides=["broad_review.access=subscription"])


def test_the_api_key_envelope_pins_access_and_cap_for_that_phase_only(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(API_KEY_FILE_VARIABLE, "/home/example/.secrets/anthropic.key")
    envelope = _resolve(overrides=["implement.access=api_key", "implement.max_budget_usd=0.50"])
    # The key file is a launch-environment fact of each dispatch, never part
    # of the pinned selection.
    assert "anthropic.key" not in envelope.text and API_KEY_FILE_VARIABLE not in envelope.text
    data = yaml.safe_load(envelope.text)
    assert data["phase_bindings"]["implement"] == {
        "adapter": "claude_cli", "model": "m", "reasoning": "high", "access": "api_key",
        "max_budget_usd": "0.50"}
    for name in ("broad_review", "correct", "focused_review"):
        assert data["phase_bindings"][name] == {"adapter": "claude_cli", "model": "m", "reasoning": "high"}
    # The pinned text parses back to the same bindings, the cap exactly as given.
    parsed = run_execution_configuration_from_yaml(envelope.text)
    assert parsed.phase_bindings["implement"] == ExecutionBinding("claude_cli", "m", "high", "api_key", "0.50")
    assert parsed.sha256 == envelope.digest
    assert execution_binding_to_data(parsed.phase_bindings["implement"])["max_budget_usd"] == "0.50"
    assert execution_binding_to_data(parsed.phase_bindings["correct"]) == {
        "adapter": "claude_cli", "model": "m", "reasoning": "high"}


def test_a_yaml_number_cap_keeps_its_decimal_text_without_float_rounding():
    envelope = _resolve("phase_execution:\n  implement: {access: api_key, max_budget_usd: 0.1}\n")
    assert envelope.configuration.phase_bindings["implement"].max_budget_usd == "0.1"
    assert max_budget_usd_value("0.10", context="c") == "0.10"
    assert max_budget_usd_value(3, context="c") == "3"


@pytest.mark.parametrize("value", ["0", "0.00", "-1", "1e3", "abc", "", " 1", "1.", ".5", "+1", True])
def test_an_invalid_cap_is_refused_by_name(value):
    with pytest.raises(ApiAccessError, match="max_budget_usd"):
        max_budget_usd_value(value, context="phase.max_budget_usd")


@pytest.mark.parametrize(("flags", "message"), [
    (["implement.access=api_key"], "access api_key requires max_budget_usd"),
    (["implement.max_budget_usd=1"], "max_budget_usd is set but access is subscription"),
    (["implement.access=metered"], "access must be one of: subscription, api_key"),
    (["implement.access=api_key", "implement.max_budget_usd=0"], "must be greater than zero"),
])
def test_every_selection_refusal_names_its_rule(flags, message):
    with pytest.raises(CommissionError, match=message):
        _resolve(overrides=flags)


def test_codex_with_api_key_is_a_named_refusal_at_resolution():
    with pytest.raises(CommissionError, match="access api_key is available for the claude_cli adapter only"):
        _resolve(default="default_execution: {adapter: codex_cli, model: m, reasoning: high}",
                 overrides=["implement.access=api_key", "implement.max_budget_usd=1"])


def test_bubblewrap_with_api_key_is_admitted_since_s3():
    """S3 lifted S2's named refusal: the selection resolves, the envelope
    pins it beside the boundary, and the pinned text parses back."""
    envelope = _resolve("boundary: bubblewrap\n", overrides=["implement.access=api_key", "implement.max_budget_usd=1"])
    assert envelope.configuration.boundary == "bubblewrap"
    assert envelope.configuration.phase_bindings["implement"] == ExecutionBinding(
        "claude_cli", "m", "high", "api_key", "1")
    parsed = run_execution_configuration_from_yaml(envelope.text)
    assert parsed.boundary == "bubblewrap" and parsed.phase_bindings["implement"].access == "api_key"
    # Subscription under bubblewrap is unchanged.
    assert _resolve("boundary: bubblewrap\n").configuration.boundary == "bubblewrap"


def test_the_flags_name_the_new_fields():
    assert execution_overrides_from_flags(["implement.access=api_key"]) == {"implement": {"access": "api_key"}}
    assert execution_defaults_from_flags(["max_budget_usd=0.5"]) == {"max_budget_usd": "0.5"}
    with pytest.raises(CommissionError, match="adapter/model/reasoning/access/max_budget_usd"):
        execution_defaults_from_flags(["budget=1"])


@pytest.mark.parametrize(("binding", "message"), [
    ("{adapter: claude_cli, model: m, reasoning: high, access: api_key}", "requires max_budget_usd"),
    ("{adapter: claude_cli, model: m, reasoning: high, max_budget_usd: '1'}", "access is subscription"),
    ("{adapter: codex_cli, model: m, reasoning: high, access: api_key, max_budget_usd: '1'}",
     "claude_cli adapter only"),
    ("{adapter: claude_cli, model: m, reasoning: high, access: other}", "access must be one of"),
])
def test_a_hand_authored_envelope_is_held_to_the_same_rules(binding, message):
    with pytest.raises(ValidationError, match=message):
        run_execution_configuration_from_yaml(f"schema_version: 2\nphase_bindings:\n  implement: {binding}\n")


def test_a_format_one_envelope_admits_no_access_key():
    with pytest.raises(ValidationError, match="access"):
        run_execution_configuration_from_yaml(
            "schema_version: 1\nbindings:\n  worker: {adapter: claude_cli, model: m, reasoning: high, "
            "access: api_key, max_budget_usd: '1'}\n")


def test_resume_refuses_a_changed_access_through_the_envelope_identity(tmp_path: Path):
    envelope = _resolve(overrides=["implement.access=api_key", "implement.max_budget_usd=0.50"])
    (tmp_path / "commission").mkdir()
    pinned = tmp_path / "commission" / "envelope.yaml"
    pinned.write_text(envelope.text, encoding="utf-8")
    authorized = SimpleNamespace(data={"envelope_digest": envelope.digest})
    assert lifecycle._pinned_configuration(tmp_path, authorized).phase_bindings["implement"].access == "api_key"
    pinned.write_text(envelope.text.replace("max_budget_usd: '0.50'", "max_budget_usd: '5.00'"), encoding="utf-8")
    with pytest.raises(lifecycle.LifecycleError, match="digest changed since authorization") as caught:
        lifecycle._pinned_configuration(tmp_path, authorized)
    assert caught.value.classification == "refused_drift"


def test_plan_and_run_show_access_and_cap_per_phase_with_the_billing_line():
    lines = render_effective_execution_lines(
        _resolve(overrides=["implement.access=api_key", "implement.max_budget_usd=0.50"]))
    text = "\n".join(lines)
    assert ("  implement: adapter=claude_cli [config:default_execution] model=m [config:default_execution] "
            "reasoning=high [config:default_execution] access=api_key [cli:--execution-override] "
            "max_budget_usd=0.50 [cli:--execution-override]") in lines
    assert ("  correct: adapter=claude_cli [config:default_execution] model=m [config:default_execution] "
            "reasoning=high [config:default_execution] access=subscription [wfc:default]") in lines
    assert "API billing: implement (cap USD 0.50 per invocation)" in text
    assert "the only server-side spend control is the Console's" in text
    plain = "\n".join(render_effective_execution_lines(_resolve()))
    assert "API billing" not in plain and "max_budget_usd" not in plain


PLAN_TASK = """# Bounded API-billing plan preview

Preview one API-billed phase.

## Acceptance

The preview names the access mode and the cap.

## Withheld authority

No provider call, Commission write or Git mutation.

## Default escalation

Stop if an input is unclear.
"""


def test_wfc_plan_and_its_projected_commission_never_meet_the_key_file(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The real `wfc plan`: its output, the projected Commission files and
    their manifest digest are the same with and without the variable, and
    never name the path; the key file is a fact of each dispatch only."""
    from workflow_coordinator.frontdoor.cli import main

    tmp_path = tmp_path.resolve()
    repository = _git_repository(tmp_path / "consumer")
    (repository / "src").mkdir()
    (repository / "src" / "app.txt").write_text("hello\n")
    (repository / "GUIDANCE.md").write_text("Keep changes small.\n")
    (repository / "checks").mkdir()
    (repository / "checks" / "check.sh").write_text("#!/bin/sh\nexit 0\n")
    (repository / "checks" / "check.sh").chmod(0o755)
    _git(repository, "add", ".")
    _git(repository, "commit", "-q", "-m", "chore: seed")

    def run(args: list[str]) -> str:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            assert main(args) == 0, err.getvalue()
        return out.getvalue()

    run(["init", "--repository", str(repository), "--scope-ceiling", "src", "--boundary", "direct"])
    _git(repository, "add", ".")
    _git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    task = repository / "task.md"
    task.write_text(PLAN_TASK)
    args = [
        "plan", str(task), "--repository", str(repository), "--scope", "src",
        "--commission-id", "api-plan", "--work-item-id", "WI-API-PLAN",
        "--authority-source", "Maintainer authorizes this bounded preview only.",
        "--program", "simple@v1", "--persona", "worker=Bounded worker persona.",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh", "--guidance-path", "GUIDANCE.md",
        "--execution-override", "implement.adapter=claude_cli", "--execution-override", "implement.model=m",
        "--execution-override", "implement.reasoning=high", "--execution-override", "implement.access=api_key",
        "--execution-override", "implement.max_budget_usd=0.50",
    ]
    key = _key_file(tmp_path / "home")
    monkeypatch.setenv(API_KEY_FILE_VARIABLE, str(key))
    with_variable = run(args)
    monkeypatch.delenv(API_KEY_FILE_VARIABLE)
    assert run(args) == with_variable
    assert "access=api_key [cli:--execution-override] max_budget_usd=0.50" in with_variable
    assert "API billing: implement (cap USD 0.50 per invocation)" in with_variable
    assert "projected Commission manifest digest" in with_variable
    assert str(key) not in with_variable and "anthropic.key" not in with_variable


# -- the key file: metadata only ---------------------------------------------

def _key_file(root: Path, mode: int = 0o600) -> Path:
    """A synthetic key file under the canonical form of ``root`` (a pytest
    temporary root may lie behind a symbolic link)."""
    directory = root.resolve() / "secrets"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "anthropic.key"
    path.write_text(SENTINEL + "\n", encoding="utf-8")
    path.chmod(mode)
    return path


def _admit(path_value: str | None, **protected) -> Path:
    environ = {} if path_value is None else {API_KEY_FILE_VARIABLE: path_value}
    return admit_api_key_file(environ, protected={name: Path(value) for name, value in protected.items()})


def test_an_admissible_key_file_is_admitted_without_being_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    key = _key_file(tmp_path)
    opened = []
    real_open = builtins.open

    def recording_open(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording_open)
    monkeypatch.setattr(io, "open", recording_open)
    assert _admit(str(key), repository=tmp_path.resolve() / "repo") == key
    assert str(key) not in opened
    assert _admit(str(_key_file(tmp_path / "ro", 0o400))) is not None


@pytest.mark.parametrize(("mode", "message"), [
    (0o640, "readable or writable by group or others (mode 0640)"),
    (0o604, "readable or writable by group or others (mode 0604)"),
    (0o620, "readable or writable by group or others (mode 0620)"),
    (0o644, "readable or writable by group or others (mode 0644)"),
    (0o200, "its owner cannot read (mode 0200)"),
])
def test_a_key_file_with_a_wrong_mode_is_refused(tmp_path: Path, mode: int, message: str):
    key = _key_file(tmp_path, mode)
    with pytest.raises(ApiAccessError) as caught:
        _admit(str(key))
    assert message in str(caught.value) and str(key) not in str(caught.value)


def test_every_shape_refusal_names_the_variable_never_the_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    tmp_path = tmp_path.resolve()
    key = _key_file(tmp_path)
    link = tmp_path / "link.key"
    link.symlink_to(key)
    linked_dir = tmp_path / "linked-secrets"
    linked_dir.symlink_to(key.parent, target_is_directory=True)
    cases = [
        (None, "is unset or empty"),
        ("", "is unset or empty"),
        ("secrets/anthropic.key", "must be an absolute, normalized path"),
        (str(tmp_path / "secrets" / ".." / "secrets" / "anthropic.key"), "must be an absolute, normalized path"),
        (str(key) + "/", "must be an absolute, normalized path"),
        (str(tmp_path / "absent.key"), "names no accessible file"),
        (str(link), "names a symbolic link"),
        (str(linked_dir / "anthropic.key"), "is not canonical"),
        (str(key.parent), "does not name a regular file"),
    ]
    for value, message in cases:
        with pytest.raises(ApiAccessError) as caught:
            _admit(value)
        assert message in str(caught.value), value
        assert API_KEY_FILE_VARIABLE in str(caught.value)
        assert str(tmp_path) not in str(caught.value)
    operator_uid = os.geteuid()
    monkeypatch.setattr(api_access.os, "geteuid", lambda: operator_uid + 1)
    with pytest.raises(ApiAccessError, match="not owned by the operator running wfc"):
        _admit(str(key))


@pytest.mark.parametrize("label", [
    "repository", "Run state", "provider channel", "work-area root",
    "Coordinator TMPDIR (gate temporaries, staging and Claude scratch root)",
])
def test_a_key_file_inside_a_protected_location_is_refused(tmp_path: Path, label: str):
    key = _key_file(tmp_path)
    with pytest.raises(ApiAccessError, match=f"inside the {re.escape(label)}"):
        admit_api_key_file({API_KEY_FILE_VARIABLE: str(key)}, protected={label: tmp_path.resolve()})
    with pytest.raises(ApiAccessError, match="inside the"):
        admit_api_key_file({API_KEY_FILE_VARIABLE: str(key)}, protected={label: key})


def test_a_key_file_overlapping_a_development_resource_is_refused(tmp_path: Path):
    key = _key_file(tmp_path)
    with pytest.raises(ApiAccessError, match="overlapping a declared development resource"):
        admit_api_key_file({API_KEY_FILE_VARIABLE: str(key)}, protected={}, resources=(key.parent,))


def test_the_prelaunch_check_runs_only_for_an_api_key_phase(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    tmp_path = tmp_path.resolve()
    api = _resolve(overrides=["implement.access=api_key", "implement.max_budget_usd=1"]).configuration
    plain = _resolve().configuration
    monkeypatch.delenv(API_KEY_FILE_VARIABLE, raising=False)
    lifecycle.refuse_unadmissible_api_key_file_prelaunch(plain, repository=tmp_path / "repo", run_state=tmp_path / "run")
    with pytest.raises(lifecycle.LifecycleError, match="the API key file is refused: WFC_ANTHROPIC_API_KEY_FILE "
                                                       "is unset or empty") as caught:
        lifecycle.refuse_unadmissible_api_key_file_prelaunch(api, repository=tmp_path / "repo",
                                                             run_state=tmp_path / "run")
    assert caught.value.classification == "refused_prelaunch"
    repository = tmp_path / "repo"
    key = _key_file(repository)
    with pytest.raises(lifecycle.LifecycleError, match="inside the repository"):
        lifecycle.refuse_unadmissible_api_key_file_prelaunch(
            api, repository=repository, run_state=tmp_path / "run", environ={API_KEY_FILE_VARIABLE: str(key)})


def test_the_launch_environment_variable_never_enters_a_composed_environment():
    launch = {"PATH": "/usr/bin", "HOME": "/home/example", "USER": "example", "LANG": "C.UTF-8",
              API_KEY_FILE_VARIABLE: "/home/example/.secrets/anthropic.key"}
    for adapter, mode in (("claude_cli", "direct"), ("claude_cli", "bubblewrap"), ("codex_cli", "direct")):
        scratch = None if adapter == "codex_cli" else "/tmp/s"
        composed = compose_environment(adapter=adapter, mode=mode, launch_environment=launch, declared_names=(),
                                       scratch=scratch)
        assert API_KEY_FILE_VARIABLE not in composed.environment
        assert not any(name.startswith("ANTHROPIC_") for name in composed.environment)
        assert launch[API_KEY_FILE_VARIABLE] not in composed.environment.values()


# -- the probe's two-field rule ------------------------------------------------

def _status(**fields) -> str:
    return json.dumps({"loggedIn": True, "email": "someone@example.invalid", "orgId": "org-x", **fields})


@pytest.mark.parametrize(("access", "method", "source", "outcome"), [
    ("subscription", "claude.ai", None, "matched"),
    ("subscription", "api_key", "ANTHROPIC_API_KEY", "refused"),
    ("subscription", "oauth_token", None, "refused"),
    ("subscription", "api_key_helper", "apiKeyHelper", "refused"),
    ("subscription", "none", None, "refused"),
    ("api_key", "api_key_helper", "apiKeyHelper", "matched"),
    ("api_key", "api_key_helper", "ANTHROPIC_API_KEY", "refused"),
    ("api_key", "api_key_helper", None, "refused"),
    ("api_key", "api_key", "ANTHROPIC_API_KEY", "refused"),
    ("api_key", "claude.ai", None, "refused"),
    ("api_key", "oauth_token", None, "refused"),
    ("api_key", "third_party", None, "refused"),
])
def test_the_two_field_rule(access, method, source, outcome):
    fields = {"authMethod": method, **({"apiKeySource": source} if source else {})}
    check = evaluate_authentication(access, stdout=_status(**fields), returncode=0, timed_out=False)
    assert (check.outcome, check.auth_method, check.api_key_source) == (outcome, method, source)
    if outcome == "refused":
        message = check.refusal()
        assert f"found authMethod {method}, apiKeySource {source or 'absent'}" in message
        assert "nothing was started or charged" in message
        assert "example.invalid" not in message and "org-x" not in message


@pytest.mark.parametrize(("stdout", "returncode", "timed_out", "reason"), [
    ("not json", 0, False, "printed no parsable authMethod"),
    ("[]", 0, False, "printed no parsable authMethod"),
    (_status(), 0, False, "printed no parsable authMethod"),
    (_status(authMethod="claude.ai"), 1, False, "exited 1"),
    ("", None, True, "timed out"),
])
def test_garbage_a_non_zero_exit_and_a_timeout_are_refusals(stdout, returncode, timed_out, reason):
    check = evaluate_authentication("subscription", stdout=stdout, returncode=returncode, timed_out=timed_out)
    assert check.outcome == "refused" and reason in check.reason and reason in check.refusal()


def test_unknown_values_are_recorded_as_unrecognized_never_copied():
    check = evaluate_authentication(
        "api_key", stdout=_status(authMethod="/home/x/evil", apiKeySource=SENTINEL), returncode=0, timed_out=False)
    assert check.to_record() == {
        "expected_auth_method": "api_key_helper", "expected_api_key_source": "apiKeyHelper",
        "auth_method": "unrecognized", "api_key_source": "unrecognized", "outcome": "refused"}
    assert SENTINEL not in check.refusal()


# -- the adapter: settings, argv, probe, redaction ---------------------------

STAND_IN = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, os, sys, time
    argv = sys.argv[1:]
    log, mode_file = {log!r}, {mode!r}
    mode = open(mode_file).read().strip() if os.path.exists(mode_file) else "real"
    settings = json.loads(open(argv[argv.index("--settings") + 1]).read())
    entry = {{"argv": argv, "env": dict(os.environ), "settings": settings}}
    if "auth" in argv:
        entry["kind"] = "auth"
        with open(log, "a") as handle:
            handle.write(json.dumps(entry) + "\\n")
        if mode == "sleep":
            time.sleep(30)
        if mode == "garbage":
            print("Not JSON at all")
            sys.exit(0)
        if mode == "exit":
            print(json.dumps({{"loggedIn": False, "authMethod": "none"}}))
            sys.exit(1)
        if mode == "environment-key":
            print(json.dumps({{"loggedIn": True, "authMethod": "api_key_helper", "apiKeySource": "ANTHROPIC_API_KEY"}}))
            sys.exit(0)
        if mode == "subscription-only":
            print(json.dumps({{"loggedIn": True, "authMethod": "claude.ai"}}))
            sys.exit(0)
        # "real": what the CLI reports for this launch's own settings (P0).
        if "apiKeyHelper" in settings:
            print(json.dumps({{"loggedIn": True, "authMethod": "api_key_helper", "apiKeySource": "apiKeyHelper",
                              "email": "someone@example.invalid"}}))
        else:
            print(json.dumps({{"loggedIn": True, "authMethod": "claude.ai", "email": "someone@example.invalid"}}))
        sys.exit(0)
    entry["kind"] = "provider"
    with open(log, "a") as handle:
        handle.write(json.dumps(entry) + "\\n")
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    ids = {{key: schema["properties"][key]["enum"][0] for key in ("run_id", "hop_id", "invocation_id")}}
    if mode == "fail":
        print(json.dumps({{"type": "result", "subtype": "error", "is_error": True, "result": "failed"}}))
        sys.stderr.write("upstream said: {key_shape} and more\\n")
        sys.exit(1)
    if mode == "limit-429":
        print(json.dumps({{"type": "result", "subtype": "error_during_execution", "is_error": True,
                          "api_error_status": 429, "result": "usage limit reached",
                          "usage": {{"input_tokens": 3, "output_tokens": 5}}}}))
        sys.exit(1)
    if ids["hop_id"] == "H001":
        open("PROOF.md", "w").write("after " + ids["invocation_id"] + "\\n")
        result = {{"schema_version": 1, "status": "completed", "requested_route": "verify",
                   "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                   "claimed_commits": [],
                   "commit_intent": {{"paths": ["PROOF.md"], "subject": "docs(workflow): WI-API H001 fixture"}},
                   "evidence_refs": [], "summary": "prepared"}}
    else:
        result = {{"schema_version": 1, "outcome": "completed", "requested_route": "done",
                   "scope_changed": False, "requires_human": False, "escalation": None, "findings": [],
                   "claimed_commits": [], "commit_intent": None, "evidence_refs": [], "summary": "verified"}}
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                      "structured_output": {{"schema_version": 1, **ids, "result": result}}}}))
""")


def _stand_in(root: Path) -> SimpleNamespace:
    """A scripted ``claude`` that logs every call (argv, environment, the
    settings it was handed) and answers the probe and the provider call."""
    root.mkdir(parents=True, exist_ok=True)
    log, mode = root / "calls.jsonl", root / "mode"
    executable = root / "claude"
    executable.write_text(STAND_IN.format(log=str(log), mode=str(mode), key_shape="sk-ant-" + "Z" * 40),
                          encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)

    def calls() -> list[dict]:
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    return SimpleNamespace(executable=executable, mode=mode, calls=calls)


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Every temporary root inside ``tmp_path``; the key file beside them,
    outside each; the launch environment carrying the variable and an
    unrelated secret that must stay out of every child."""
    tmp_path = tmp_path.resolve()
    coordinator_tmp = tmp_path / "coordinator-tmp"
    short = tmp_path / "short"
    for directory in (coordinator_tmp, short):
        directory.mkdir()
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(coordinator_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(coordinator_tmp))
    monkeypatch.setattr(claude_adapter_module, "_SHORT_TMP_ROOT", short)
    for name in ("WFC_CLAUDE_EXTRA_ENV_NAMES", "WFC_BOUNDARY_AUTHENTICATION_PATH",
                 "WFC_WORK_AREA_MAX_BYTES", "WFC_WORK_AREA_MAX_FILES"):
        monkeypatch.delenv(name, raising=False)
    key = _key_file(tmp_path)
    monkeypatch.setenv(API_KEY_FILE_VARIABLE, str(key))
    monkeypatch.setenv("UNRELATED_SECRET", "never-copied")
    return SimpleNamespace(tmp_path=tmp_path, key=key, stand_in=_stand_in(tmp_path / "provider"),
                           coordinator_tmp=coordinator_tmp)


def _request(repository: Path, hop_id: str = "H001") -> AgentExecutionRequest:
    return AgentExecutionRequest(
        Invocation("RUN-API", hop_id, f"INV-{hop_id}"), "make the bounded change", repository,
        ROUTING_RESULT_ENVELOPE_CONTRACT, 30, permitted_routes=("verify",))


def _adapter(host: SimpleNamespace, channel: Path, **fields) -> ClaudeCliAdapter:
    channel.mkdir(parents=True, exist_ok=True)
    return ClaudeCliAdapter(channel, model="m", reasoning_effort="high", executable=str(host.stand_in.executable),
                            **fields)


def _api_adapter(host, channel: Path, **fields) -> ClaudeCliAdapter:
    return _adapter(host, channel, **{"access": "api_key", "max_budget_usd": "0.50", "api_key_file": host.key,
                                      **fields})


def _repository(root: Path) -> Path:
    root.mkdir(parents=True)
    return root


def test_the_api_key_launch_adds_the_helper_denial_and_cap_and_nothing_else(host):
    repository = _repository(host.tmp_path / "repo")
    seen = []
    outcome = _api_adapter(host, host.tmp_path / "channel-api",
                           authentication_observer=lambda request, check: seen.append(check)).execute(
        _request(repository))
    plain = _adapter(host, host.tmp_path / "channel-plain").execute(_request(repository, "H002"))
    assert outcome.returncode == plain.returncode == 0
    auth, api, subscription = host.stand_in.calls()
    assert [call["kind"] for call in (auth, api, subscription)] == ["auth", "provider", "provider"]
    # The probe: the same executable and settings, before the subcommand.
    settings_path = str(host.tmp_path / "channel-api" / "claude-closed-settings.json")
    assert auth["argv"] == ["--restricted", "--settings", settings_path, "auth", "status", "--json"]
    assert [check.outcome for check in seen] == ["matched"]
    # The argv: the cap, exactly as given, right before the prompt; no --bare,
    # and nothing else moved (the schema and settings path are per invocation).
    assert api["argv"][-3:] == ["--max-budget-usd", "0.50", "make the bounded change"]
    assert "--max-budget-usd" not in subscription["argv"] and "--bare" not in api["argv"]

    def normalized(argv: list[str]) -> list[str]:
        argv = list(argv)
        for flag in ("--json-schema", "--settings"):
            argv[argv.index(flag) + 1] = f"<{flag}>"
        return argv

    assert normalized(api["argv"][:-3]) + [api["argv"][-1]] == normalized(subscription["argv"])
    # The settings: the helper and the credential denial, the rest as for subscription.
    key = str(host.key)
    settings = api["settings"]
    assert settings["apiKeyHelper"] == f"cat -- {shlex.quote(key)}"
    assert settings["sandbox"]["filesystem"]["denyRead"] == ["~/", key]
    assert settings["sandbox"]["credentials"] == {"files": [{"path": key, "mode": "deny"}]}
    stripped = json.loads(json.dumps(settings))
    del stripped["apiKeyHelper"], stripped["sandbox"]["credentials"]
    stripped["sandbox"]["filesystem"]["denyRead"].remove(key)
    expected = json.loads(json.dumps(subscription["settings"]).replace(
        "wfc-claude-" + ClaudeCliAdapter._invocation_token(_request(repository, "H002")),
        "wfc-claude-" + ClaudeCliAdapter._invocation_token(_request(repository))))
    assert stripped == expected
    assert "apiKeyHelper" not in subscription["settings"] and "credentials" not in subscription["settings"]["sandbox"]


def test_a_path_needing_quotes_is_quoted_for_the_helper(host):
    spaced = host.tmp_path / "secret dir"
    spaced.mkdir()
    key = spaced / "it's.key"
    key.write_text(SENTINEL)
    key.chmod(0o600)
    _api_adapter(host, host.tmp_path / "channel", api_key_file=key).execute(_request(_repository(host.tmp_path / "r")))
    provider = host.stand_in.calls()[-1]
    assert provider["settings"]["apiKeyHelper"] == "cat -- '" + str(key).replace("'", "'\"'\"'") + "'"


def test_neither_child_receives_the_variable_or_a_selector(host):
    _api_adapter(host, host.tmp_path / "channel").execute(_request(_repository(host.tmp_path / "repo")))
    assert os.environ[API_KEY_FILE_VARIABLE] == str(host.key)
    for call in host.stand_in.calls():
        assert API_KEY_FILE_VARIABLE not in call["env"] and "UNRELATED_SECRET" not in call["env"]
        assert not any(name.startswith("ANTHROPIC_") for name in call["env"])
        assert str(host.key) not in json.dumps(call["env"])


def test_the_retained_settings_no_longer_name_the_key_file(host):
    channel = host.tmp_path / "channel"
    _api_adapter(host, channel).execute(_request(_repository(host.tmp_path / "repo")))
    retained = (channel / "claude-closed-settings.json").read_text()
    assert str(host.key) not in retained and SENTINEL not in retained
    data = json.loads(retained)
    assert data["apiKeyHelper"] == f"cat -- '{REDACTED_KEY_FILE}'"
    assert data["sandbox"]["credentials"] == {"files": [{"path": REDACTED_KEY_FILE, "mode": "deny"}]}
    assert not settings_name_a_key_file(retained)
    for path in channel.rglob("*"):
        if path.is_file():
            assert str(host.key) not in path.read_text() and SENTINEL not in path.read_text()


@pytest.mark.parametrize(("access", "mode", "found"), [
    ("subscription", "environment-key", "found authMethod api_key_helper, apiKeySource ANTHROPIC_API_KEY"),
    ("api_key", "environment-key", "found authMethod api_key_helper, apiKeySource ANTHROPIC_API_KEY"),
    ("api_key", "subscription-only", "found authMethod claude.ai, apiKeySource absent"),
    ("subscription", "garbage", "found the status command printed no parsable authMethod"),
    ("api_key", "exit", "found the status command exited 1"),
])
def test_a_mismatching_probe_refuses_before_the_provider_starts(host, access, mode, found):
    host.stand_in.mode.write_text(mode)
    fields = {"check_authentication": True} if access == "subscription" else {}
    seen = []
    adapter = (_adapter if access == "subscription" else _api_adapter)(
        host, host.tmp_path / "channel", authentication_observer=lambda request, check: seen.append(check), **fields)
    with pytest.raises(ClaudeAuthenticationRefused) as caught:
        adapter.execute(_request(_repository(host.tmp_path / "repo")))
    assert isinstance(caught.value, ExecutionNotStartedError) and isinstance(caught.value, ClaudeCliError)
    assert found in str(caught.value) and "nothing was started or charged" in str(caught.value)
    assert str(host.key) not in str(caught.value) and "example.invalid" not in str(caught.value)
    assert [call["kind"] for call in host.stand_in.calls()] == ["auth"]
    assert [check.outcome for check in seen] == ["refused"]


def test_a_probe_that_hangs_is_killed_and_refused(host, monkeypatch: pytest.MonkeyPatch):
    host.stand_in.mode.write_text("sleep")
    monkeypatch.setattr(claude_adapter_module, "AUTHENTICATION_PROBE_TIMEOUT_SECONDS", 0.5)
    with pytest.raises(ClaudeAuthenticationRefused, match="found the status command timed out"):
        _api_adapter(host, host.tmp_path / "channel").execute(_request(_repository(host.tmp_path / "repo")))
    assert [call["kind"] for call in host.stand_in.calls()] == ["auth"]


def test_a_subscription_adapter_outside_the_dispatch_frame_launches_exactly_as_before(host):
    _adapter(host, host.tmp_path / "channel").execute(_request(_repository(host.tmp_path / "repo")))
    assert [call["kind"] for call in host.stand_in.calls()] == ["provider"]


@pytest.mark.parametrize("bound", ["nothing", "the subscription credential", "a second credential"])
def test_an_api_key_launch_under_bubblewrap_must_bind_exactly_its_key_file(host, bound):
    """S3: the key file is the view's one credential bind. A grant that binds
    none, the subscription credential instead, or a second credential beside
    it is refused before a file is written or a process started."""
    subscription = host.tmp_path / "subscription" / ".credentials.json"
    readable = {"nothing": (), "the subscription credential": (subscription,),
                "a second credential": (host.key, subscription)}[bound]
    grant = BoundaryGrant(mode="bubblewrap", repository=host.tmp_path, readable_host_paths=readable)
    channel = host.tmp_path / "channel"
    with pytest.raises(ClaudeCliError, match="binds the admitted key file as the invocation's only credential"):
        _api_adapter(host, channel, boundary=grant).execute(_request(host.tmp_path))
    assert host.stand_in.calls() == []
    assert list(channel.iterdir()) == []


def test_the_adapter_refuses_an_inconsistent_access_construction(host):
    with pytest.raises(ValueError, match="max_budget_usd"):
        _adapter(host, host.tmp_path / "c", access="api_key")
    with pytest.raises(ValueError, match="belong to access api_key only"):
        _adapter(host, host.tmp_path / "c", max_budget_usd="1")
    with pytest.raises(ClaudeCliError, match="needs the key file"):
        _adapter(host, host.tmp_path / "c", access="api_key", max_budget_usd="1").execute(_request(host.tmp_path))


def test_codex_is_untouched():
    assert not hasattr(CodexCliAdapter, "api_key_file")


# -- the dispatch frame, end to end -------------------------------------------

PERSONAS = {WorkflowRole.WORKER: "fixture worker", WorkflowRole.INDEPENDENT_REVIEWER: "fixture reviewer"}


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(("git", "-C", str(repository), *args), check=True, text=True,
                          capture_output=True).stdout.strip()


class _Runner:
    def observe(self, command):
        return simulated_observation(command)


def _git_repository(root: Path) -> Path:
    subprocess.run(("git", "init", "-q", str(root)), check=True, capture_output=True)
    _git(root, "config", "user.email", "fixture@example.invalid")
    _git(root, "config", "user.name", "Fixture")
    (root / "PROOF.md").write_text("before\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "test: baseline")
    return root


def _dispatch(host, *, prepare: ExecutionBinding, verify: ExecutionBinding | None = None,
              boundary: str = "direct", root: str | None = None):
    """One Run through the real dispatch frame; ``root`` names a fresh
    subdirectory for a second Run in the same test."""
    base = host.tmp_path if root is None else host.tmp_path / root
    base.mkdir(parents=True, exist_ok=True)
    repository = _git_repository(base / "repo")
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "prepare": replace(phase({"verify": route("goto", "verify")}), authorized_scope=("PROOF.md",),
                           evidence=("tests",)),
        "verify": replace(phase({"done": route("complete")}, role="independent_reviewer"),
                          authorized_scope=("PROOF.md",), evidence=("tests",)),
    })
    item = WorkItem(2, "WI-API", "fixture", "profile.yml", "repo", ("PROOF.md",), "prepare", 2, PERSONAS)
    policy = RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("PROOF.md",), 2, ("edit", "commit"), {})
    run = new_run(item, workflow, policy, run_id="RUN-API", baseline_head=baseline, boundary=boundary)
    state = base / "state"
    association = register_checkout(state, repository)
    configuration = RunExecutionConfiguration(
        schema_version=2, bindings=MappingProxyType({}),
        phase_bindings=MappingProxyType({
            "prepare": prepare, "verify": verify or ExecutionBinding("claude_cli", "m", "high")}),
        boundary=boundary,
    )
    run_root = checkout_state_root(state, association)
    try:
        final, rows = run_serial_hops(
            run, workflow, repository,
            {name: PromptComponent(name, name, baseline, name) for name in ("worker", "independent_reviewer",
                                                                               "testing")},
            state_root=state, association=association, agent_operating_contract=load_agent_operating_contract(),
            task_payload="task", governing={}, timeout_seconds=30, personas=PERSONAS,
            executable=str(host.stand_in.executable), execution_configuration=configuration,
            evidence_runner=_Runner(), evidence_commands=prepared_evidence(repository),
        )
    except Exception as error:  # returned so each test asserts its own expectation
        return SimpleNamespace(error=error, run_root=run_root, state=state)
    return SimpleNamespace(error=None, final=final, rows=rows, run_root=run_root, state=state)


def _access_records(run_root: Path) -> list[dict]:
    path = run_root / operator.PROVIDER_ACCESS_RECORD
    return json.loads(path.read_text())["records"] if path.exists() else []


def _all_text(root: Path) -> str:
    return "\n".join(path.read_text(errors="replace") for path in sorted(root.rglob("*")) if path.is_file())


API_BINDING = ExecutionBinding("claude_cli", "m", "high", "api_key", "0.50")


def test_a_run_with_an_api_key_phase_and_a_subscription_phase_records_both_and_leaks_nothing(host):
    outcome = _dispatch(host, prepare=API_BINDING)
    assert outcome.error is None, outcome.error
    assert outcome.final.status is RunStatus.COMPLETED
    calls = host.stand_in.calls()
    assert [call["kind"] for call in calls] == ["auth", "provider", "auth", "provider"]
    assert calls[1]["argv"][-3:-1] == ["--max-budget-usd", "0.50"] and "--max-budget-usd" not in calls[3]["argv"]
    assert calls[1]["settings"]["apiKeyHelper"] == f"cat -- {shlex.quote(str(host.key))}"
    assert "apiKeyHelper" not in calls[3]["settings"]
    records = _access_records(outcome.run_root)
    assert [(record["hop_id"], record["phase"], record["access"]) for record in records] == [
        ("H001", "prepare", "api_key"), ("H002", "verify", "subscription")]
    assert records[0]["max_budget_usd"] == "0.50" and records[0]["key_file"] == "admitted"
    assert records[0]["authentication"] == {
        "expected_auth_method": "api_key_helper", "expected_api_key_source": "apiKeyHelper",
        "auth_method": "api_key_helper", "api_key_source": "apiKeyHelper", "outcome": "matched"}
    assert records[1]["authentication"] == {
        "expected_auth_method": "claude.ai", "auth_method": "claude.ai", "api_key_source": None,
        "outcome": "matched"}
    assert "key_file" not in records[1] and "max_budget_usd" not in records[1]
    # Dispatch evidence: the api_key binding adds its access and cap; the
    # subscription binding keeps exactly the keys it always had.
    assert (outcome.rows[0]["access"], outcome.rows[0]["max_budget_usd"]) == ("api_key", "0.50")
    assert "access" not in outcome.rows[1] and "max_budget_usd" not in outcome.rows[1]
    # Neither the path nor the key file's content is anywhere in Run state.
    recorded = _all_text(outcome.state)
    assert str(host.key) not in recorded and SENTINEL not in recorded


def test_the_archive_copy_of_an_api_key_run_never_names_the_key_file_and_passes_the_guard(host):
    """What `wfc archive` copies from this Run's state (the allow-listed
    leaves, `provider-access.json` and the retained provider-channel
    settings among them) holds neither the path nor the file's content, and
    the archive guard admits it."""
    outcome = _dispatch(host, prepare=API_BINDING)
    assert outcome.error is None, outcome.error
    attempt = host.tmp_path / "attempt"
    copied: list[dict] = []
    ar.collect_run_files(outcome.state, attempt, copied)
    paths = frozenset(entry["path"] for entry in copied)
    names = {Path(path).name for path in paths}
    assert {operator.PROVIDER_ACCESS_RECORD, "claude-closed-settings.json"} <= names
    archived = _all_text(attempt)
    assert str(host.key) not in archived and SENTINEL not in archived
    au._guard_raw_credentials(attempt, paths)


@pytest.mark.parametrize("boundary", ["direct", "bubblewrap"])
def test_an_unset_key_file_variable_is_refused_before_anything_is_created(
        host, monkeypatch: pytest.MonkeyPatch, boundary: str):
    monkeypatch.delenv(API_KEY_FILE_VARIABLE)
    outcome = _dispatch(host, prepare=API_BINDING, boundary=boundary)
    assert isinstance(outcome.error, OperatorPreflightError)
    assert str(outcome.error) == (
        "the API access is refused for phase prepare: WFC_ANTHROPIC_API_KEY_FILE is unset or empty; an "
        "access: api_key phase needs it to name the operator's key file (exported in the shell that runs "
        "wfc only)")
    assert host.stand_in.calls() == []
    assert not (outcome.run_root / "provider-channel").exists()
    assert _access_records(outcome.run_root) == []


@pytest.mark.parametrize("boundary", ["direct", "bubblewrap"])
def test_a_key_file_inside_the_coordinator_temporary_root_is_refused_in_the_frame(
        host, monkeypatch: pytest.MonkeyPatch, boundary: str):
    monkeypatch.setenv(API_KEY_FILE_VARIABLE, str(_key_file(host.coordinator_tmp)))
    outcome = _dispatch(host, prepare=API_BINDING, boundary=boundary)
    assert isinstance(outcome.error, OperatorPreflightError)
    assert "names a file inside the Coordinator TMPDIR" in str(outcome.error)
    assert str(host.coordinator_tmp) not in str(outcome.error)
    assert host.stand_in.calls() == []
    assert not (outcome.run_root / "provider-channel").exists()


def test_a_hand_authored_bubblewrap_api_key_envelope_is_admitted_and_so_is_its_key_file(host):
    parsed = run_execution_configuration_from_yaml(
        "schema_version: 2\nboundary: bubblewrap\nphase_bindings:\n  implement: {adapter: claude_cli, model: m, "
        "reasoning: high, access: api_key, max_budget_usd: '0.50'}\n")
    assert parsed.boundary == "bubblewrap" and parsed.phase_bindings["implement"] == API_BINDING
    locations = {"repository": host.tmp_path / "repo", "state_root": host.tmp_path / "s",
                 "provider_channel": host.tmp_path / "c", "development": None}
    assert operator._admitted_api_key_file(API_BINDING, "implement", **locations) == host.key
    assert operator._admitted_api_key_file(ExecutionBinding("claude_cli", "m", "high"), "implement",
                                           **locations) is None


def test_a_key_file_inside_the_subscription_credential_path_is_refused_in_the_frame(
        host, monkeypatch: pytest.MonkeyPatch):
    """The subscription credential's path stays on the I-2 list of the key
    file in an api_key phase, although it is not bound then."""
    monkeypatch.setenv("WFC_BOUNDARY_AUTHENTICATION_PATH", str(host.key.parent))
    message = r"inside the credential \(WFC_BOUNDARY_AUTHENTICATION_PATH\)"
    with pytest.raises(OperatorPreflightError, match=message) as caught:
        operator._admitted_api_key_file(
            API_BINDING, "implement", repository=host.tmp_path / "repo", state_root=host.tmp_path / "s",
            provider_channel=host.tmp_path / "c", development=None)
    assert str(host.key) not in str(caught.value)


def _stop_at_the_adapter(monkeypatch: pytest.MonkeyPatch) -> list[ClaudeCliAdapter]:
    """Replace the bwrap preflight and the Claude launch: the frame's checks
    and grant derivation run for real, then the adapter the frame built is
    recorded and refuses as not started, so nothing is dispatched."""
    built: list[ClaudeCliAdapter] = []

    def stop(self, request):
        built.append(self)
        raise ClaudeCliError("stopped by the test before any process")

    monkeypatch.setattr(operator, "_preflight_boundary", lambda *args, **kwargs: None)
    monkeypatch.setattr(operator.execution_launcher, "validate_grant", lambda grant: None)
    monkeypatch.setattr(ClaudeCliAdapter, "execute", stop)
    return built


def test_under_bubblewrap_the_frame_binds_the_key_file_instead_of_the_subscription_credential(
        host, monkeypatch: pytest.MonkeyPatch):
    """S3: in an api_key phase the grant's one credential is the admitted key
    file; the operator's subscription credential is not bound. A subscription
    phase of the same Run binds the subscription credential, as before; both
    are probed."""
    subscription = host.tmp_path / "subscription" / ".credentials.json"
    subscription.parent.mkdir()
    subscription.write_text("{}\n")
    monkeypatch.setenv("WFC_BOUNDARY_AUTHENTICATION_PATH", str(subscription))
    built = _stop_at_the_adapter(monkeypatch)
    outcome = _dispatch(host, prepare=API_BINDING, boundary="bubblewrap")
    assert outcome.error is not None and host.stand_in.calls() == []
    [adapter] = built
    assert adapter.boundary.mode == "bubblewrap"
    assert adapter.boundary.readable_host_paths == (host.key,)
    assert (adapter.access, adapter.api_key_file, adapter.check_authentication) == ("api_key", host.key, True)
    assert str(subscription) not in repr(adapter.boundary)
    assert not (outcome.run_root / "dispatch.json").exists()

    built.clear()
    plain = _dispatch(host, prepare=ExecutionBinding("claude_cli", "m", "high"), boundary="bubblewrap",
                      root="subscription-run")
    assert plain.error is not None
    [adapter] = built
    assert adapter.boundary.readable_host_paths == (subscription,)
    assert (adapter.access, adapter.api_key_file, adapter.check_authentication) == ("subscription", None, True)


def test_an_api_key_phase_under_bubblewrap_needs_no_subscription_credential(host, monkeypatch: pytest.MonkeyPatch):
    """The key file is the invocation's credential: an unset
    WFC_BOUNDARY_AUTHENTICATION_PATH does not stop an api_key phase."""
    monkeypatch.delenv("WFC_BOUNDARY_AUTHENTICATION_PATH", raising=False)
    built = _stop_at_the_adapter(monkeypatch)
    _dispatch(host, prepare=API_BINDING, boundary="bubblewrap")
    [adapter] = built
    assert adapter.boundary.readable_host_paths == (host.key,)


def test_a_view_refusal_of_the_key_file_names_the_variable_never_the_path(host, monkeypatch: pytest.MonkeyPatch):
    """A validation failure of the key file's bind (here: inside the
    generated system view) is a named refusal before dispatch whose text,
    and chained cause, never carry the path."""
    monkeypatch.setattr(operator, "_preflight_boundary", lambda *args, **kwargs: None)

    def refuse(grant):
        [credential] = grant.readable_host_paths
        raise BoundaryConfigurationError(
            f"provider authentication path destination overlaps the generated system view: {credential}")

    monkeypatch.setattr(operator.execution_launcher, "validate_grant", refuse)
    outcome = _dispatch(host, prepare=API_BINDING, boundary="bubblewrap")
    assert isinstance(outcome.error, OperatorPreflightError)
    assert str(outcome.error) == (
        "execution boundary selected but the generated view failed validation: provider authentication path "
        f"destination overlaps the generated system view: {REDACTED_KEY_FILE}")
    assert outcome.error.__cause__ is None and outcome.error.__suppress_context__
    assert host.stand_in.calls() == [] and not (outcome.run_root / "dispatch.json").exists()


@pytest.mark.parametrize(("place", "message"), [
    ("repository", "provider authentication path overlaps the repository"),
    ("provider channel", "provider authentication path overlaps the provider channel directory"),
    ("work area", "provider authentication path overlaps the external scratch root"),
    ("declared resource", "overlaps the provider authentication path"),
])
def test_the_view_refuses_a_key_file_overlapping_another_mount_by_name(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str, message: str):
    """The second line of defence behind the key file's admission: the
    view's own validation refuses the key file's bind where it would
    overlap the repository, the provider channel, the work area or a
    declared development resource (without a real bwrap: only its path is
    resolved)."""
    tmp_path = tmp_path.resolve()
    fake = tmp_path / "fake-bin" / "bwrap"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\nexit 99\n")
    fake.chmod(0o755)
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which",
                        lambda name, *a, **k: str(fake) if name == "bwrap" else real_which(name, *a, **k))
    repository, channel, area, resource = (tmp_path / name for name in ("repo", "channel", "area", "toolchain"))
    (repository / ".git").mkdir(parents=True)
    for directory in (channel, area, resource):
        directory.mkdir()
    home = {"repository": repository, "provider channel": channel, "work area": area,
            "declared resource": resource}[place]
    key = _key_file(home)
    grant = BoundaryGrant(mode="bubblewrap", repository=repository, provider_channel=channel,
                          external_scratch=area, readable_host_paths=(key,), readable_resource_paths=(resource,))
    with pytest.raises(BoundaryConfigurationError, match=message):
        validate_grant(grant)
    # The same grant with the key file elsewhere is valid.
    elsewhere = _key_file(tmp_path / "outside")
    validated = validate_grant(replace(grant, readable_host_paths=(elsewhere,)))
    assert validated.readable_host_paths == (elsewhere,)


def test_the_key_file_is_the_invocations_credential_resource_and_never_in_an_environment():
    """I-5 as written: under bubblewrap the key file is the plan's one
    read-only, operator-declared credential, no development resource; an
    environment assignment naming it is refused."""
    key = "/home/example/.secrets/anthropic.key"
    grant = BoundaryGrant(mode="bubblewrap", repository=Path("/work/repo"), readable_host_paths=(Path(key),))
    environment = EnvironmentPlan(passed_names=("PATH", "HOME", "USER", "LANG"),
                                  assigned=(("TMPDIR", "/tmp/s"), ("TMP", "/tmp/s"), ("TEMP", "/tmp/s")))
    plan = resolve_resource_plan(adapter="claude_cli", grant=grant, environment=environment)
    [credential] = plan.of_class(ResourceClass.CREDENTIAL)
    assert (str(credential.path), credential.access, credential.origin, credential.destination) == (
        key, Access.READ_ONLY, Origin.OPERATOR, None)
    assert plan.of_class(ResourceClass.TOOLCHAIN) == plan.of_class(ResourceClass.DEPENDENCY_STORE) == ()
    with pytest.raises(ResourcePlanError, match=r"names the credential path \(I-5\)"):
        resolve_resource_plan(adapter="claude_cli", grant=grant, environment=EnvironmentPlan(
            passed_names=("PATH",), assigned=(("HELPER_INPUT", key),)))


def _unconfined_bubblewrap(monkeypatch: pytest.MonkeyPatch) -> list[LaunchPlan]:
    """For a host without a usable bwrap: the frame's bwrap preflight and
    view validation are skipped, and each launch plan of the Claude adapter
    runs without the view (its own argv, working directory and composed
    environment), so the frame's decisions and records can be observed.
    The view itself is Layer 2's (tests/integration/test_api_key_bwrap.py)."""
    plans: list[LaunchPlan] = []
    monkeypatch.setattr(operator, "_preflight_boundary", lambda *args, **kwargs: None)
    monkeypatch.setattr(operator.execution_launcher, "validate_grant", lambda grant: None)

    def unconfined(plan: LaunchPlan) -> PreparedLaunch:
        assert plan.grant.mode == "bubblewrap"
        plans.append(plan)
        return PreparedLaunch(tuple(plan.argv), plan.cwd, plan.environment, "bubblewrap")

    monkeypatch.setattr(claude_adapter_module, "prepare", unconfined)
    return plans


def test_a_bubblewrap_run_with_an_api_key_phase_records_both_and_leaks_nothing(
        host, monkeypatch: pytest.MonkeyPatch):
    """S2's end-to-end assertions under bubblewrap: both phases probed
    through their own plan before their provider, the key file the api_key
    phase's only credential and the subscription credential the
    subscription phase's, the records enum values only, and neither the
    key path nor the key file's content in Run state or the archive copy."""
    subscription = host.tmp_path / "subscription" / ".credentials.json"
    subscription.parent.mkdir()
    subscription.write_text("{}\n")
    monkeypatch.setenv("WFC_BOUNDARY_AUTHENTICATION_PATH", str(subscription))
    plans = _unconfined_bubblewrap(monkeypatch)
    outcome = _dispatch(host, prepare=API_BINDING, boundary="bubblewrap")
    assert outcome.error is None, outcome.error
    assert outcome.final.status is RunStatus.COMPLETED
    calls = host.stand_in.calls()
    assert [call["kind"] for call in calls] == ["auth", "provider", "auth", "provider"]
    assert [plan.grant.readable_host_paths for plan in plans] == [(host.key,)] * 2 + [(subscription,)] * 2
    assert calls[1]["argv"][-3:-1] == ["--max-budget-usd", "0.50"] and "--max-budget-usd" not in calls[3]["argv"]
    assert calls[1]["settings"]["sandbox"]["filesystem"]["allowWrite"] == ["/tmp/s"]
    records = _access_records(outcome.run_root)
    assert [(record["hop_id"], record["boundary"], record["access"], record["authentication"]["outcome"])
            for record in records] == [("H001", "bubblewrap", "api_key", "matched"),
                                       ("H002", "bubblewrap", "subscription", "matched")]
    assert outcome.rows[0]["boundary"] == "bubblewrap" and outcome.rows[0]["access"] == "api_key"
    recorded = _all_text(outcome.state)
    assert str(host.key) not in recorded and SENTINEL not in recorded
    attempt = host.tmp_path / "attempt"
    copied: list[dict] = []
    ar.collect_run_files(outcome.state, attempt, copied)
    archived = _all_text(attempt)
    assert str(host.key) not in archived and SENTINEL not in archived
    au._guard_raw_credentials(attempt, frozenset(entry["path"] for entry in copied))


def test_a_mismatching_probe_under_bubblewrap_charges_no_hop(host, monkeypatch: pytest.MonkeyPatch):
    host.stand_in.mode.write_text("environment-key")
    _unconfined_bubblewrap(monkeypatch)
    outcome = _dispatch(host, prepare=API_BINDING, boundary="bubblewrap")
    assert isinstance(outcome.error, Slice4Error)
    assert "expected authMethod api_key_helper with apiKeySource apiKeyHelper" in str(outcome.error)
    assert [call["kind"] for call in host.stand_in.calls()] == ["auth"]
    assert not (outcome.run_root / "dispatch.json").exists()
    [record] = _access_records(outcome.run_root)
    assert (record["boundary"], record["authentication"]["outcome"]) == ("bubblewrap", "refused")
    run = json.loads((outcome.run_root / "run.json").read_text())
    assert run["hop_used"] == 0 and run["hops"] == []


def test_a_mismatching_probe_in_the_frame_charges_no_hop(host):
    host.stand_in.mode.write_text("environment-key")
    outcome = _dispatch(host, prepare=API_BINDING)
    assert isinstance(outcome.error, Slice4Error)
    assert "expected authMethod api_key_helper with apiKeySource apiKeyHelper" in str(outcome.error)
    assert [call["kind"] for call in host.stand_in.calls()] == ["auth"]
    assert not (outcome.run_root / "dispatch.json").exists()
    [record] = _access_records(outcome.run_root)
    assert record["authentication"]["outcome"] == "refused"
    run = json.loads((outcome.run_root / "run.json").read_text())
    assert run["hop_used"] == 0 and run["hops"] == []


def test_a_subscription_run_is_probed_too_and_a_switched_method_stops_it(host):
    host.stand_in.mode.write_text("environment-key")
    outcome = _dispatch(host, prepare=ExecutionBinding("claude_cli", "m", "high"))
    assert isinstance(outcome.error, Slice4Error)
    assert "does not match access subscription" in str(outcome.error)
    assert [call["kind"] for call in host.stand_in.calls()] == ["auth"]


def test_key_shaped_provider_output_is_redacted_and_counted_in_the_persisted_tails(host):
    host.stand_in.mode.write_text("fail")
    outcome = _dispatch(host, prepare=ExecutionBinding("claude_cli", "m", "high"))
    [path] = list((outcome.run_root / "invocation-diagnostics").glob("*.json"))
    diagnostics = json.loads(path.read_text())
    assert "sk-ant-" not in json.dumps(diagnostics)
    assert KEY_SHAPE_MARKER in diagnostics["stderr_tail"] and diagnostics["key_shapes_redacted"] == 1


def _recorded_diagnostics(run_root: Path) -> dict[str, list]:
    """Every ``diagnostics`` list of the Run's two diagnostics channels."""
    found = {}
    for path in sorted(run_root.rglob("*.json")):
        data = json.loads(path.read_text())
        rows = data if isinstance(data, list) else data.get("attempts", [data]) if isinstance(data, dict) else []
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("diagnostics"), list):
                found[str(path.relative_to(run_root))] = row["diagnostics"]
    return found


_RATE_LIMITED_SENTENCE = (
    "Provider limit (rate_limited_window): the CLI's result reports HTTP 429 or a rate limit; read from "
    "provider output, which WFC does not verify, and diagnostics only: the Hop's charge and the recovery "
    "are unchanged")


def test_a_subscription_429_is_named_in_the_recorded_diagnostics_and_changes_no_state(host):
    """AC-L1-1 and AC-L1-5: the class reaches the diagnostics channels of a
    schema-2 Run, and the Run stops exactly as it did for any interruption."""
    host.stand_in.mode.write_text("limit-429")
    outcome = _dispatch(host, prepare=ExecutionBinding("claude_cli", "m", "high"))
    recorded = _recorded_diagnostics(outcome.run_root)
    expected = ["Claude CLI exited 1", _RATE_LIMITED_SENTENCE]
    named = sorted(name for name, lines in recorded.items() if lines[:2] == expected)
    assert len(named) == 2 and named[0] == "execution-evidence.json"
    assert named[1].startswith("invocation-diagnostics/INV-")
    # The same stop the Run took before the class existed.
    run = json.loads((outcome.run_root / "run.json").read_text())
    assert run["status"] == "reconcile_required" and run["hop_used"] == 1
    assert run["stop_reason"] == "reconcile_requires_explicit_resume"
    assert _RATE_LIMITED_SENTENCE not in (outcome.run_root / "run.json").read_text()


def test_an_unmatched_subscription_failure_records_only_the_transport_line(host):
    host.stand_in.mode.write_text("fail")
    outcome = _dispatch(host, prepare=ExecutionBinding("claude_cli", "m", "high"))
    recorded = _recorded_diagnostics(outcome.run_root)
    assert recorded and all(lines[:1] == ["Claude CLI exited 1"] for lines in recorded.values())
    assert not any("Provider limit" in line for lines in recorded.values() for line in lines)


def test_the_tail_writer_records_no_count_when_nothing_was_redacted(tmp_path: Path):
    outcome = AgentExecutionOutcome(None, 1, False, "plain", "plain", ())
    relative = operator._write_invocation_diagnostics(
        tmp_path, run_id="R", hop_id="H001", invocation_id="INV", outcome=outcome, outcome_error=None)
    assert "key_shapes_redacted" not in json.loads((tmp_path / relative).read_text())


# -- redaction, the archive guard, audit and report ---------------------------

def test_key_shapes_are_replaced_and_counted_value_agnostically():
    text = f"a {'sk-ant-' + 'a' * 20} b sk-ant-api03-{'X_-9' * 10} c sk-ant- d sk-ant-short"
    redacted, count = redact_key_shapes(text)
    assert count == 2 and "sk-ant-a" not in redacted and "sk-ant-api03" not in redacted
    assert redacted.count(KEY_SHAPE_MARKER) == 2 and "sk-ant- d sk-ant-short" in redacted


def _attempt_with(tmp_path: Path, relpath: str, data: bytes) -> Path:
    attempt_dir = ab.build_attempt(tmp_path)
    manifest_path = attempt_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    if relpath.startswith("CHECKOUT/"):
        checkout = next(entry["path"].split("/")[2] for entry in manifest["copied_files"]
                        if entry["path"].startswith("run/checkouts/"))
        relpath = relpath.replace("CHECKOUT", f"run/checkouts/{checkout}")
    (attempt_dir / relpath).parent.mkdir(parents=True, exist_ok=True)
    (attempt_dir / relpath).write_bytes(data)
    manifest["copied_files"].append({"path": relpath, "source": "/state/" + relpath,
                                     "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return attempt_dir


def test_the_archive_guard_refuses_a_raw_file_with_a_key_shape(tmp_path: Path):
    attempt = _attempt_with(tmp_path, "CHECKOUT/invocation-note.txt", f"leaked {SENTINEL}\n".encode())
    with pytest.raises(au.ProjectionError, match="contains an Anthropic-key-shaped string") as caught:
        au.project_audit(attempt)
    assert SENTINEL not in str(caught.value)


def test_the_archive_guard_refuses_unredacted_settings_and_admits_redacted_ones(tmp_path: Path):
    base = {"sandbox": {"filesystem": {"denyRead": ["~/"]}}, "permissions": {}}
    key = Path("/home/example/.secrets/anthropic.key")
    unredacted = api_access.api_key_settings(base, key)
    relpath = "CHECKOUT/provider-channel/INV-1/claude-closed-settings.json"
    with pytest.raises(au.ProjectionError, match="still names an API key file"):
        au.project_audit(_attempt_with(tmp_path / "a", relpath, json.dumps(unredacted).encode()))
    redacted = api_access.redact_key_file(unredacted, key)
    audit = au.project_audit(_attempt_with(tmp_path / "b", relpath, json.dumps(redacted).encode()))
    assert "access" not in audit
    assert str(key) not in json.dumps(redacted)


ACCESS_RECORD = {"schema_version": 1, "records": [
    {"run_id": "RUN-1", "hop_id": "H001", "invocation_id": "INV-1", "phase": "implement", "adapter": "claude_cli",
     "boundary": "direct", "access": "api_key", "max_budget_usd": "0.50", "key_file": "admitted",
     "authentication": {"expected_auth_method": "api_key_helper", "expected_api_key_source": "apiKeyHelper",
                        "auth_method": "api_key_helper", "api_key_source": "apiKeyHelper", "outcome": "matched"}},
    {"run_id": "RUN-1", "hop_id": "H002", "invocation_id": "INV-2", "phase": "broad_review",
     "adapter": "claude_cli", "boundary": "direct", "access": "subscription",
     "authentication": {"expected_auth_method": "claude.ai", "auth_method": "claude.ai", "api_key_source": None,
                        "outcome": "matched"}},
]}


def test_the_audit_projects_the_access_record_and_the_report_shows_it_per_hop(tmp_path: Path):
    attempt = _attempt_with(tmp_path, "CHECKOUT/provider-access.json", json.dumps(ACCESS_RECORD).encode())
    audit = au.project_audit(attempt, private_strings=(ab.DEFAULT_HOME,), private_tokens=(ab.DEFAULT_USER,))
    assert [entry["access"] for entry in audit["access"]] == ["api_key", "subscription"]
    assert audit["access"][0]["max_budget_usd"] == "0.50" and audit["access"][0]["key_file"] == "admitted"
    assert "run_id" not in audit["access"][0]
    report = rp.build_report(audit)
    assert [item["access"] for item in report["access"]] == ["api_key", "subscription"]
    text = rp.render_report_text(report)
    assert "access      H001  implement  api_key  cap USD 0.50  auth api_key_helper/apiKeyHelper (matched)" in text
    assert "access      H002  broad_review  subscription  auth claude.ai (matched)" in text


def test_an_archive_without_the_record_projects_and_reports_no_access(tmp_path: Path):
    audit = au.project_audit(ab.build_attempt(tmp_path))
    assert "access" not in audit
    report = rp.build_report(audit)
    assert "access" not in report and "access " not in rp.render_report_text(report)


# -- billing_stop_diagnostic, characterized (FTR-WFC-PROVIDER-LIMIT-DETECTION L1) ---
#
# Written against the implementation that owned the matching rules before
# `billing_stop_diagnostic` delegated to `provider_limits`: every sentence is
# spelled out in full, so a changed word, a changed rule order or a changed
# cap-dependent clause fails here and not only in the adapter tests.

_CHAR_BUDGET_HEAD = (
    "API billing stop: the per-invocation cap was reached (error_max_budget_usd, budget_exhausted): "
    "the CLI stops on its own estimate against "
)
_CHAR_BUDGET_TAIL = ", so the invocation overshoots it and is charged"
_CHAR_CREDIT = (
    "API billing stop: credit exhausted (Credit balance too low): add credit in the Console or raise "
    "the limit before the next Hop"
)
_CHAR_SPEND = (
    "API billing stop: a spend limit or tier cap was reached (enforced_spend_limit_reached or an API "
    "usage limit): raise the Console workspace or organization limit, or wait for its reset"
)
_CHAR_HELPER = (
    "API billing stop: the API key helper failed (Your apiKeyHelper script is failing): the key file "
    "may be missing or unreadable"
)
_CHAR_REJECTED = "API billing stop: the API key was rejected (HTTP 401): it may be invalid or revoked"
_CHAR_RATE = (
    "API billing stop: rate limit or overload (HTTP 429 or 529) after the CLI's own retries: wait, "
    "then continue"
)

CHARACTERIZED_BILLING_STOPS = [
    # the per-invocation cap, by subtype and by terminal reason, with and without a cap
    ({"subtype": "error_max_budget_usd", "is_error": True}, "0.50",
     _CHAR_BUDGET_HEAD + "the configured cap of USD 0.50" + _CHAR_BUDGET_TAIL),
    ({"subtype": "error_during_execution", "terminal_reason": "budget_exhausted"}, "0.50",
     _CHAR_BUDGET_HEAD + "the configured cap of USD 0.50" + _CHAR_BUDGET_TAIL),
    ({"subtype": "error_max_budget_usd", "is_error": True}, None,
     _CHAR_BUDGET_HEAD + "the configured cap" + _CHAR_BUDGET_TAIL),
    ({"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 0.001857}, "0.001",
     _CHAR_BUDGET_HEAD + "the configured cap of USD 0.001" + _CHAR_BUDGET_TAIL
     + "; the CLI's estimate was USD 0.001857, about USD 0.000857 over the cap (estimates, not the bill)"),
    ({"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 2}, "0.5",
     _CHAR_BUDGET_HEAD + "the configured cap of USD 0.5" + _CHAR_BUDGET_TAIL
     + "; the CLI's estimate was USD 2, about USD 1.5 over the cap (estimates, not the bill)"),
    ({"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 0.001857}, None,
     _CHAR_BUDGET_HEAD + "the configured cap" + _CHAR_BUDGET_TAIL),
    ({"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 0.0005}, "0.001",
     _CHAR_BUDGET_HEAD + "the configured cap of USD 0.001" + _CHAR_BUDGET_TAIL),
    ({"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": True}, "0.001",
     _CHAR_BUDGET_HEAD + "the configured cap of USD 0.001" + _CHAR_BUDGET_TAIL),
    ({"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 1}, "not-a-number",
     _CHAR_BUDGET_HEAD + "the configured cap of USD not-a-number" + _CHAR_BUDGET_TAIL),
    # credit, by result text and by errors, case-insensitively, across the joined parts
    ({"is_error": True, "api_error_status": 400,
      "result": "Your credit balance is too low to access the Anthropic API."}, "0.50", _CHAR_CREDIT),
    ({"is_error": True, "errors": ["CREDIT BALANCE is TOO LOW"]}, None, _CHAR_CREDIT),
    ({"subtype": "error_during_execution", "errors": ["credit balance", "too low"]}, "0.50", _CHAR_CREDIT),
    # spend limit, three triggers
    ({"is_error": True, "errors": ["... enforced_spend_limit_reached ..."]}, "0.50", _CHAR_SPEND),
    ({"is_error": True, "result": "You have hit your workspace spend limit"}, "0.50", _CHAR_SPEND),
    ({"is_error": True, "result": "Exceeded the API usage limits for this organization"}, "0.50",
     _CHAR_SPEND),
    # the key helper and a rejected key
    ({"is_error": True, "api_error_status": 401, "terminal_reason": "api_error",
      "result": "Your apiKeyHelper script is failing"}, "0.50", _CHAR_HELPER),
    ({"is_error": True, "api_error_status": 401}, "0.50", _CHAR_REJECTED),
    ({"is_error": True, "result": "Invalid API key"}, "0.50", _CHAR_REJECTED),
    ({"is_error": True, "errors": ["invalid x-api-key"]}, "0.50", _CHAR_REJECTED),
    # rate limit or overload, by status and by text
    ({"is_error": True, "api_error_status": 429}, "0.50", _CHAR_RATE),
    ({"is_error": True, "api_error_status": 529}, "0.50", _CHAR_RATE),
    ({"is_error": True, "result": "Overloaded"}, None, _CHAR_RATE),
    ({"is_error": True, "result": "You have hit a rate limit"}, None, _CHAR_RATE),
    ({"subtype": "error_during_execution", "api_error_status": 429}, "0.50", _CHAR_RATE),
    # the existing precedence: budget, credit, spend, helper, rejected key, rate limit
    ({"subtype": "error_max_budget_usd", "result": "credit balance is too low"}, "0.50",
     _CHAR_BUDGET_HEAD + "the configured cap of USD 0.50" + _CHAR_BUDGET_TAIL),
    ({"is_error": True, "result": "credit balance is too low; spend limit"}, "0.50", _CHAR_CREDIT),
    ({"is_error": True, "result": "spend limit; apiKeyHelper script is failing"}, "0.50", _CHAR_SPEND),
    ({"is_error": True, "api_error_status": 401, "result": "rate limit; apiKeyHelper script is failing"},
     "0.50", _CHAR_HELPER),
    ({"is_error": True, "api_error_status": 401, "result": "rate limit"}, "0.50", _CHAR_REJECTED),
    ({"is_error": True, "api_error_status": 401, "result": "Overloaded"}, "0.50", _CHAR_REJECTED),
    # the bounded text: eight errors are read, a ninth is not; non-text items are skipped
    ({"is_error": True, "errors": [{"x": 1}, 3, None, "invalid api key"]}, "0.50", _CHAR_REJECTED),
    ({"is_error": True, "errors": ["x"] * 8 + ["credit balance is too low"]}, "0.50", None),
    ({"is_error": True, "errors": ["x"] * 7 + ["credit balance is too low"]}, "0.50", _CHAR_CREDIT),
    ({"is_error": True, "result": 7, "errors": "credit balance is too low"}, "0.50", None),
    # no stop is named: a success, an unrelated failure, a boolean status, an empty wrapper
    ({"type": "result", "subtype": "success", "is_error": False,
      "result": "credit balance is too low (quoted by the model)"}, "0.50", None),
    ({"subtype": "success", "result": "rate limit"}, "0.50", None),
    ({"is_error": "true", "result": "rate limit"}, "0.50", None),
    ({"is_error": True, "api_error_status": 500, "result": "internal error"}, "0.50", None),
    ({"is_error": True, "api_error_status": True}, "0.50", None),
    ({"is_error": True, "api_error_status": "429"}, "0.50", None),
    ({"is_error": True}, "0.50", None),
    ({}, "0.50", None),
]


@pytest.mark.parametrize(("wrapper", "cap", "expected"), CHARACTERIZED_BILLING_STOPS)
def test_billing_stop_diagnostic_is_byte_identical_to_the_characterized_sentences(wrapper, cap, expected):
    assert api_access.billing_stop_diagnostic(wrapper, max_budget_usd=cap) == expected
