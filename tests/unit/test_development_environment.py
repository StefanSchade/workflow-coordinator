"""Consumer-declared development resources (S6 of
FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION), qualification Layer 1.

Deterministic, without a provider or a real `bwrap`: the strict
``development_environment`` parser and its placeholder rules, the pure
resolver over a fixture launch environment and its store-selection checks
(equal, differing, missing, wrong ``PATH`` prefix order), the file-system
half of the I-2 overlap list (every entry, the whole checkout scratch
directory refused and its ``venv`` admitted), envelope digest stability
(undeclared byte-identical; a declaration moves the digest; ``wfc resume``
refuses a changed declaration), the Consumer Config and envelope parsers,
the composition's consumer part and the read-only view category of
``execution_boundary.validate``/``build_argv``. Every refusal is asserted by
its name. Fixture names (``FIXTURE_*``, ``store``) are deliberately not any
real tool's: WFC is stack-agnostic (FR-9).
"""
from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path, PurePosixPath

import pytest
import yaml

from workflow_coordinator import execution_boundary, execution_launcher
from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.execution_boundary import BoundaryConfigurationError
from workflow_coordinator.execution_launcher import BoundaryGrant, derive_boundary_grant, validate_grant
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml, resolve_execution
from workflow_coordinator.frontdoor.journal import JournalRecord
from workflow_coordinator.frontdoor.plan import render_development_environment_lines
from workflow_coordinator.resource_plan import (
    Access, DevelopmentEnvironment, DevelopmentEnvironmentError, EnvironmentSource, Origin, ResourceClass,
    ResourcePlanError, StoreSelectionOutcome, check_development_names, check_store_selection, compose_environment,
    development_record,
    development_environment_from_data, resolve_development_environment, resolve_resource_plan,
    work_area_required,
)
from workflow_coordinator.serialization import ValidationError, run_execution_configuration_from_yaml

PHASES = ("implement", "broad_review", "correct", "focused_review")

BASE_CONFIG = """schema_version: 2
repository_name: demo
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 4
default_execution: {adapter: claude_cli, model: fixture-model, reasoning: high}
"""

# The record's own illustrations (<<authority-config>>), verbatim in shape.
CARGO_EXAMPLE = {
    "resources": {"cargo-home": {"class": "dependency_store", "path_from": "CARGO_HOME"}},
    "work_area": {"budget_mib": 4096, "budget_files": 200000},
    "shared": {"CARGO_HOME": "{resource:cargo-home}", "CARGO_NET_OFFLINE": "true"},
    "agent_only": {"CARGO_TARGET_DIR": "{work}/target", "CARGO_INCREMENTAL": "0",
                   "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER": "/usr/bin/gcc"},
    "phases": ["implement", "correct", "broad_review", "focused_review"],
}
PYTHON_EXAMPLE = {
    "resources": {"venv": {"class": "toolchain", "path_from": "DEV_VENV"},
                  "test-inputs": {"class": "dependency_store", "path_from": "WFC_TEST_INPUTS"}},
    "path_prepend": ["{resource:venv}/bin"],
    "shared": {"WFC_TEST_INPUTS": "{resource:test-inputs}", "WFC_TEST_PROFILE": "cp313-linux-x86_64"},
    "agent_only": {"PYTHONPYCACHEPREFIX": "{work}/pycache"},
}

# A stack-neutral fixture declaration: one toolchain, one store whose
# selecting configuration lies inside it.
FIXTURE = {
    "resources": {"toolchain": {"class": "toolchain", "path_from": "FIXTURE_TOOLCHAIN"},
                  "store": {"class": "dependency_store", "path_from": "FIXTURE_STORE"}},
    "path_prepend": ["{resource:toolchain}/bin"],
    "shared": {"FIXTURE_STORE": "{resource:store}", "FIXTURE_OFFLINE": "true"},
    "agent_only": {"FIXTURE_BUILD_DIR": "{work}/build"},
}
LAUNCH = {
    "FIXTURE_TOOLCHAIN": "/srv/dev/toolchain", "FIXTURE_STORE": "/srv/dev/store", "FIXTURE_OFFLINE": "true",
    "PATH": "/srv/dev/toolchain/bin:/usr/bin:/bin", "HOME": "/home/example",
}


def _config(development: dict | None = None, *, boundary: str | None = None) -> str:
    text = BASE_CONFIG + (f"boundary: {boundary}\n" if boundary else "")
    if development is not None:
        text += yaml.safe_dump({"development_environment": development}, sort_keys=False)
    return text


def _plan(declaration=FIXTURE, launch=LAUNCH, phase="implement"):
    return resolve_development_environment(
        development_environment_from_data(declaration), phase=phase, launch_environment=launch)


# -- the Consumer Config key and its strict parser ------------------------------

@pytest.mark.parametrize("example", [CARGO_EXAMPLE, PYTHON_EXAMPLE, FIXTURE])
def test_the_records_illustrations_parse_and_normalize_stably(example):
    declaration = development_environment_from_data(example)
    assert development_environment_from_data(declaration.to_data()) == declaration
    config = consumer_config_from_yaml(_config(example))
    assert config.development_environment == declaration


def test_normalization_is_independent_of_spelling_order():
    reordered = {key: FIXTURE[key] for key in reversed(list(FIXTURE))}
    reordered["shared"] = dict(reversed(list(FIXTURE["shared"].items())))
    assert development_environment_from_data(reordered) == development_environment_from_data(FIXTURE)
    assert development_environment_from_data(reordered).to_data() == development_environment_from_data(
        FIXTURE).to_data()


def test_path_prepend_keeps_its_declared_order():
    declaration = development_environment_from_data({
        "resources": {"a": {"class": "toolchain", "path_from": "A_DIR"},
                      "b": {"class": "toolchain", "path_from": "B_DIR"}},
        "path_prepend": ["{resource:b}/bin", "{resource:a}/bin", "/opt/tools/bin"],
    })
    assert declaration.path_prepend == ("{resource:b}/bin", "{resource:a}/bin", "/opt/tools/bin")


REFUSALS = [
    ({"unknown": 1, "shared": {"X": "1"}}, "unknown key(s): unknown"),
    ({}, "declares no resource, path_prepend entry or variable"),
    ([], "must be a mapping"),
    ({"resources": {"Bad_Name": {"class": "toolchain", "path_from": "X"}}}, "must match [a-z][a-z0-9-]"),
    ({"resources": {"a": {"class": "toolchain"}}}, "missing key(s): path_from"),
    ({"resources": {"a": {"class": "toolchain", "path_from": "X", "path": "/srv"}}}, "unknown key(s): path"),
    ({"resources": {"a": {"class": "compiler", "path_from": "X"}}}, "must be one of: toolchain, dependency_store"),
    ({"resources": {"a": {"class": "work_area", "path_from": "X"}}}, "the work area is WFC's own"),
    ({"resources": {"a": {"class": "provider_state", "path_from": "X"}}}, "only by adapter code (I-1)"),
    ({"resources": {"a": {"class": "credential", "path_from": "X"}}}, "never a development resource (I-5)"),
    ({"resources": {"a": {"class": "toolchain", "path_from": "lower"}}}, "does not match [A-Z][A-Z0-9_]*"),
    ({"resources": {"a": {"class": "toolchain", "path_from": "HOME"}}}, "HOME is reserved"),
    ({"resources": {"a": {"class": "toolchain", "path_from": "WFC_BOUNDARY_AUTHENTICATION_PATH"}}},
     "WFC_BOUNDARY_AUTHENTICATION_PATH is reserved"),
    ({"resources": {"a": {"class": "toolchain", "path_from": "API_TOKEN"}}}, "credential-class name"),
    ({"shared": {"PATH": "/x"}}, "PATH is reserved"),
    ({"shared": {"TMPDIR": "/x"}}, "TMPDIR is reserved"),
    ({"agent_only": {"HOME": "/x"}}, "HOME is reserved"),
    ({"shared": {"LANG": "C.UTF-8"}}, "shared.LANG: LANG is composed by the WFC base"),
    ({"agent_only": {"USER": "agent"}}, "agent_only.USER: USER is composed by the WFC base"),
    ({"shared": {"CODEX_HOME": "/x"}}, "CODEX_HOME is reserved (provider_owned"),
    ({"agent_only": {"CLAUDE_CODE_X": "1"}}, "CLAUDE_CODE_X is reserved (provider_owned"),
    ({"shared": {"LD_PRELOAD": "/x.so"}}, "LD_PRELOAD is reserved (injection"),
    ({"agent_only": {"NODE_OPTIONS": "--x"}}, "NODE_OPTIONS is reserved (injection"),
    ({"shared": {"WFC_PREPARE_PATH_PREPEND": "/x"}}, "is reserved (runtime_control"),
    ({"shared": {"GITHUB_TOKEN": "x"}}, "credential-class name"),
    ({"agent_only": {"NPM_AUTH": "x"}}, "credential-class name"),
    ({"shared": {"X": True}}, "must be a string (quote it in YAML), not bool"),
    ({"shared": {"X": 1}}, "must be a string"),
    ({"shared": {"X": "a\nb"}}, "contains a control character"),
    ({"shared": {"X": "x" * 4097}}, "4096-byte limit"),
    ({"shared": {"X": "1"}, "agent_only": {"X": "2"}}, "X declared both shared and agent_only"),
    ({"shared": {"X": "1"}, "work_area": {"budget_mib": 0}}, "budget_mib: must be a positive integer"),
    ({"shared": {"X": "1"}, "work_area": {"budget_files": True}}, "budget_files: must be a positive integer"),
    ({"shared": {"X": "1"}, "work_area": {"budget_files": 10**9}}, "of at most 1000000"),
    ({"shared": {"X": "1"}, "work_area": {"quota": 1}}, "unknown key(s): quota"),
    ({"shared": {"X": "1"}, "phases": []}, "must be a non-empty list"),
    ({"shared": {"X": "1"}, "phases": ["implement", "implement"]}, "names a phase more than once"),
    ({"shared": {"X": "1"}, "phases": [" implement"]}, "single-line phase name"),
    ({"path_prepend": "/opt/bin"}, "must be a list"),
    ({"path_prepend": ["relative/bin"]}, "must be an absolute directory"),
    ({"path_prepend": ["/opt/bin:/usr/bin"]}, "without ':'"),
    ({"path_prepend": ["/opt/bin/"]}, "does not resolve to a canonical path"),
    ({"path_prepend": ["/opt/../bin"]}, "does not resolve to a canonical path"),
    ({"path_prepend": ["/opt/bin", "/opt/bin"]}, "repeats the entry"),
    ({"resources": {"a": {"class": "toolchain", "path_from": "A_DIR"}},
      "path_prepend": ["/opt/{resource:a}"]}, "does not resolve to a canonical path"),
]


@pytest.mark.parametrize(("value", "message"), REFUSALS)
def test_every_malformed_declaration_is_a_named_refusal(value, message):
    with pytest.raises(DevelopmentEnvironmentError, match=_literal(message)):
        development_environment_from_data(value)


def _literal(message: str) -> str:
    return "".join("\\" + character if character in ".^$*+?()[]{}|\\" else character for character in message)


PLACEMENT = [
    # {work} only in agent_only: a store selector never points into the work area.
    ({"shared": {"X": "{work}/cache"}}, "{work} may appear only in agent_only values"),
    ({"path_prepend": ["{work}/bin"]}, "{work} may appear only in agent_only values"),
    # {resource:NAME} only in shared and path_prepend: a value naming a store is a selector.
    ({"resources": {"store": {"class": "dependency_store", "path_from": "S_DIR"}},
      "agent_only": {"X": "{resource:store}"}}, "{resource:...} may appear only in shared values and path_prepend"),
    ({"shared": {"X": "{resource:missing}"}}, "names the undeclared resource 'missing'"),
    ({"shared": {"X": "{resource:}"}}, "names the undeclared resource ''"),
    ({"shared": {"X": "{works}"}}, "has a brace outside the placeholders"),
    ({"agent_only": {"X": "{work"}}, "has a brace outside the placeholders"),
    ({"agent_only": {"X": "work}"}}, "has a brace outside the placeholders"),
]


@pytest.mark.parametrize(("value", "message"), PLACEMENT)
def test_a_placeholder_in_the_wrong_place_is_a_named_refusal(value, message):
    with pytest.raises(DevelopmentEnvironmentError, match=_literal(message)):
        development_environment_from_data(value)


def test_admitted_placements_parse():
    declaration = development_environment_from_data({
        "resources": {"store": {"class": "dependency_store", "path_from": "S_DIR"}},
        "shared": {"SELECTOR": "--config={resource:store}/selector.conf", "MODE": "offline"},
        "agent_only": {"OUT": "{work}/out", "CACHE": "{work}", "LINKER": "/usr/bin/gcc"},
        "path_prepend": ["{resource:store}/bin", "/opt/tool/bin"],
    })
    assert dict(declaration.agent_only)["CACHE"] == "{work}"


def test_the_consumer_config_refuses_a_malformed_declaration_by_name():
    with pytest.raises(CommissionError, match=r"Consumer Config\.development_environment\.shared\.PATH"):
        consumer_config_from_yaml(_config({"shared": {"PATH": "/x"}}))


def test_a_config_without_the_key_has_no_declaration():
    assert consumer_config_from_yaml(_config()).development_environment is None


# -- the execution envelope (D2, AC-1, AC-8) ------------------------------------

PRE_S6_ENVELOPE = """schema_version: 2
phase_bindings:
  broad_review:
    adapter: claude_cli
    model: fixture-model
    reasoning: high
  correct:
    adapter: claude_cli
    model: fixture-model
    reasoning: high
  focused_review:
    adapter: claude_cli
    model: fixture-model
    reasoning: high
  implement:
    adapter: claude_cli
    model: fixture-model
    reasoning: high
"""


@pytest.mark.parametrize("boundary", [None, "bubblewrap"])
def test_an_undeclared_envelope_and_its_digest_are_byte_identical(boundary):
    envelope = resolve_execution(consumer_config_from_yaml(_config(boundary=boundary)), {}, PHASES)
    expected = PRE_S6_ENVELOPE + ("boundary: bubblewrap\n" if boundary else "")
    assert envelope.text == expected
    assert envelope.digest == hashlib.sha256(expected.encode("utf-8")).hexdigest()
    assert envelope.configuration.development_environment is None
    assert "development_environment" not in envelope.text


def test_a_declaration_enters_the_envelope_only_when_present_and_moves_the_digest():
    plain = resolve_execution(consumer_config_from_yaml(_config(boundary="bubblewrap")), {}, PHASES)
    declared = resolve_execution(consumer_config_from_yaml(_config(FIXTURE, boundary="bubblewrap")), {}, PHASES)
    assert declared.text.startswith(plain.text)
    assert yaml.safe_load(declared.text)["development_environment"] == development_environment_from_data(
        FIXTURE).to_data()
    assert declared.digest != plain.digest
    parsed = run_execution_configuration_from_yaml(declared.text)
    assert parsed.development_environment == development_environment_from_data(FIXTURE)
    assert parsed.sha256 == declared.digest
    # A changed declaration is a changed envelope.
    changed = dict(FIXTURE, shared={**FIXTURE["shared"], "FIXTURE_OFFLINE": "false"})
    assert resolve_execution(consumer_config_from_yaml(_config(changed, boundary="bubblewrap")), {},
                             PHASES).digest != declared.digest


def test_two_spellings_of_one_declaration_pin_one_digest():
    reordered = {key: FIXTURE[key] for key in reversed(list(FIXTURE))}
    first = resolve_execution(consumer_config_from_yaml(_config(FIXTURE)), {}, PHASES)
    second = resolve_execution(consumer_config_from_yaml(_config(reordered)), {}, PHASES)
    assert first.text == second.text and first.digest == second.digest


def test_phases_must_name_executing_phases():
    with pytest.raises(CommissionError, match="development_environment.phases names unknown or nonexecuting phases"):
        resolve_execution(consumer_config_from_yaml(_config({**FIXTURE, "phases": ["implement", "deploy"]})),
                          {}, PHASES)


def test_the_envelope_parser_stays_strict():
    declared = resolve_execution(consumer_config_from_yaml(_config(FIXTURE)), {}, PHASES).text
    with pytest.raises(ValidationError, match="development_environment.shared.PATH"):
        run_execution_configuration_from_yaml(declared.replace("FIXTURE_OFFLINE:", "PATH:"))
    with pytest.raises(ValidationError):
        run_execution_configuration_from_yaml(declared + "unknown_key: 1\n")
    legacy = "schema_version: 1\nbindings:\n  worker: {adapter: codex_cli, model: m, reasoning: high}\n"
    run_execution_configuration_from_yaml(legacy)
    with pytest.raises(ValidationError):
        run_execution_configuration_from_yaml(legacy + "development_environment: {shared: {X: '1'}}\n")


def test_resume_refuses_a_changed_declaration_as_envelope_drift(tmp_path: Path):
    """I-8, AC-8: the pinned envelope carries the declaration, so editing it
    after authorization is the digest drift every resume path refuses."""
    envelope = resolve_execution(consumer_config_from_yaml(_config(FIXTURE)), {}, PHASES)
    checkout_dir = tmp_path / "checkout"
    (checkout_dir / "commission").mkdir(parents=True)
    pinned = checkout_dir / "commission" / "envelope.yaml"
    pinned.write_text(envelope.text, encoding="utf-8")
    authorized = JournalRecord("authorized", {"envelope_digest": envelope.digest}, 1, 0.0)
    configuration = lifecycle._pinned_configuration(checkout_dir, authorized)
    assert configuration.development_environment == development_environment_from_data(FIXTURE)
    pinned.write_text(envelope.text.replace("FIXTURE_OFFLINE: 'true'", "FIXTURE_OFFLINE: 'false'"),
                      encoding="utf-8")
    with pytest.raises(lifecycle.LifecycleError, match="execution envelope digest changed") as caught:
        lifecycle._pinned_configuration(checkout_dir, authorized)
    assert caught.value.classification == "refused_drift"


# -- the pure resolver and the store-selection rule ----------------------------

def test_resolution_names_paths_resolves_selectors_and_reports_every_check():
    plan = _plan()
    assert [(item.name, item.resource_class, str(item.path)) for item in plan.resources] == [
        ("store", ResourceClass.DEPENDENCY_STORE, "/srv/dev/store"),
        ("toolchain", ResourceClass.TOOLCHAIN, "/srv/dev/toolchain"),
    ]
    assert plan.shared == (("FIXTURE_OFFLINE", "true"), ("FIXTURE_STORE", "/srv/dev/store"))
    assert plan.path_prepend == ("/srv/dev/toolchain/bin",)
    assert plan.agent_only == (("FIXTURE_BUILD_DIR", "{work}/build"),)
    assert [(check.kind, check.name, check.outcome) for check in plan.checks] == [
        ("shared", "FIXTURE_OFFLINE", StoreSelectionOutcome.EQUAL),
        ("shared", "FIXTURE_STORE", StoreSelectionOutcome.EQUAL),
        ("path_prepend", "entry 1", StoreSelectionOutcome.PREFIX),
    ]
    assert plan.consumer_environment("/tmp/s") == (
        ("FIXTURE_OFFLINE", "true"), ("FIXTURE_STORE", "/srv/dev/store"), ("FIXTURE_BUILD_DIR", "/tmp/s/build"))


@pytest.mark.parametrize(("launch", "message"), [
    ({**LAUNCH, "FIXTURE_STORE": "/srv/dev/store2", "FIXTURE_OFFLINE": "true"},
     None),  # differs only because the resource follows its own path_from: equal again
    ({**LAUNCH, "FIXTURE_OFFLINE": "yes"}, "shared FIXTURE_OFFLINE: resolves to 'true', which differs"),
    ({key: value for key, value in LAUNCH.items() if key != "FIXTURE_OFFLINE"},
     "shared FIXTURE_OFFLINE: the launch environment does not set it, so the gates would not see it"),
    ({**LAUNCH, "PATH": "/usr/bin:/srv/dev/toolchain/bin"},
     "path_prepend entry 1 /srv/dev/toolchain/bin: not in this position of the launch PATH"),
    ({key: value for key, value in LAUNCH.items() if key != "PATH"},
     "path_prepend entry 1 /srv/dev/toolchain/bin: the launch environment sets no PATH"),
])
def test_store_selection_against_a_fixture_launch_environment(launch, message):
    if message is None:
        assert _plan(launch=launch).shared == (("FIXTURE_OFFLINE", "true"), ("FIXTURE_STORE", "/srv/dev/store2"))
        return
    with pytest.raises(DevelopmentEnvironmentError, match="store selection differs from the launch environment") as caught:
        _plan(launch=launch)
    assert message in str(caught.value)


def test_a_shared_value_that_differs_from_its_resource_path_is_refused():
    """The selector names a constant other than what the gates inherit."""
    declaration = {**FIXTURE, "shared": {"FIXTURE_STORE": "/elsewhere/store", "FIXTURE_OFFLINE": "true"}}
    with pytest.raises(DevelopmentEnvironmentError, match="shared FIXTURE_STORE: resolves to '/elsewhere/store'"):
        _plan(declaration)


def test_path_prepend_entries_must_lead_the_launch_path_in_their_declared_order():
    declaration = {
        "resources": {"a": {"class": "toolchain", "path_from": "A_DIR"},
                      "b": {"class": "toolchain", "path_from": "B_DIR"}},
        "path_prepend": ["{resource:a}/bin", "{resource:b}/bin"],
    }
    launch = {"A_DIR": "/srv/a", "B_DIR": "/srv/b"}
    assert _plan(declaration, {**launch, "PATH": "/srv/a/bin:/srv/b/bin:/usr/bin"}).path_prepend == (
        "/srv/a/bin", "/srv/b/bin")
    with pytest.raises(DevelopmentEnvironmentError, match="entry 1 /srv/a/bin: not in this position") as caught:
        _plan(declaration, {**launch, "PATH": "/srv/b/bin:/srv/a/bin:/usr/bin"})
    # Every failing check is named, not only the first.
    assert "entry 2 /srv/b/bin: not in this position" in str(caught.value)


def test_check_store_selection_is_byte_for_byte():
    checks = check_store_selection((("X", "a b"),), (), {"X": "a  b"})
    assert checks[0].outcome is StoreSelectionOutcome.DIFFERS
    assert check_store_selection((("X", ""),), (), {"X": ""})[0].outcome is StoreSelectionOutcome.EQUAL


@pytest.mark.parametrize(("launch", "message"), [
    ({key: value for key, value in LAUNCH.items() if key != "FIXTURE_STORE"},
     "development resource store: the launch environment does not set FIXTURE_STORE"),
    ({**LAUNCH, "FIXTURE_STORE": ""}, "does not set FIXTURE_STORE"),
    ({**LAUNCH, "FIXTURE_STORE": "srv/dev/store"}, "must be an absolute path"),
    ({**LAUNCH, "FIXTURE_STORE": "/srv/dev/../store"}, "is not a canonical path"),
    ({**LAUNCH, "FIXTURE_STORE": "/srv/dev/store/"}, "is not a canonical path"),
    ({**LAUNCH, "FIXTURE_STORE": "/"}, "development resource store must not be /"),
    ({**LAUNCH, "FIXTURE_TOOLCHAIN": "/srv/dev/store/toolchain"}, "and toolchain (/srv/dev/store/toolchain) overlap"),
])
def test_an_unresolvable_resource_path_is_a_named_refusal(launch, message):
    with pytest.raises(DevelopmentEnvironmentError, match=_literal(message)):
        _plan(launch=launch)


def test_an_agent_only_constant_naming_a_store_is_refused():
    declaration = {**FIXTURE, "agent_only": {"FIXTURE_CONFIG": "/srv/dev/store/selector.conf"}}
    with pytest.raises(DevelopmentEnvironmentError, match="agent_only FIXTURE_CONFIG names a declared resource"):
        _plan(declaration)


def test_phases_restrict_and_default_to_every_phase():
    restricted = {**FIXTURE, "phases": ["implement", "correct"]}
    assert _plan(restricted, phase="implement") is not None
    assert _plan(restricted, phase="broad_review") is None
    for phase in PHASES:
        assert _plan(phase=phase).phase == phase
    assert resolve_development_environment(None, phase="implement", launch_environment=LAUNCH) is None


def test_the_record_holds_names_classes_paths_and_outcomes_never_values():
    record = development_record(_plan(), {PurePosixPath("/srv/dev/store"): {"kind": "directory", "inode": 7}})
    assert record == {
        "phase": "implement",
        "resources": [
            {"name": "store", "class": "dependency_store", "path_from": "FIXTURE_STORE", "path": "/srv/dev/store",
             "identity": {"kind": "directory", "inode": 7}},
            {"name": "toolchain", "class": "toolchain", "path_from": "FIXTURE_TOOLCHAIN",
             "path": "/srv/dev/toolchain"},
        ],
        "path_prepend": ["/srv/dev/toolchain/bin"],
        "shared": ["FIXTURE_OFFLINE", "FIXTURE_STORE"],
        "agent_only": ["FIXTURE_BUILD_DIR"],
        "store_selection": [
            {"kind": "shared", "name": "FIXTURE_OFFLINE", "outcome": "equal"},
            {"kind": "shared", "name": "FIXTURE_STORE", "outcome": "equal"},
            {"kind": "path_prepend", "name": "entry 1", "outcome": "prefix"},
        ],
    }
    assert "true" not in repr(record)


# -- the consumer part of the composed environment -----------------------------

@pytest.mark.parametrize(("adapter", "mode", "scratch"), [
    ("claude_cli", "bubblewrap", "/tmp/s"), ("claude_cli", "direct", "/tmp/wfc-claude-0123456789abcdef"),
    ("codex_cli", "bubblewrap", "/tmp/s"), ("codex_cli", "direct", "/scratch/tmp/wfc-codex-0123456789abcdef"),
])
def test_the_consumer_part_follows_the_extra_names_and_precedes_the_scratch(adapter, mode, scratch):
    composed = compose_environment(adapter=adapter, mode=mode, launch_environment={**LAUNCH, "SECRET": "x"},
                                   declared_names=(), scratch=scratch, development=_plan())
    assert list(composed.environment.items()) == [
        ("PATH", LAUNCH["PATH"]), ("HOME", LAUNCH["HOME"]),
        ("FIXTURE_OFFLINE", "true"), ("FIXTURE_STORE", "/srv/dev/store"), ("FIXTURE_BUILD_DIR", f"{scratch}/build"),
        ("TMPDIR", scratch), ("TMP", scratch), ("TEMP", scratch),
    ]
    assert composed.source_of("FIXTURE_STORE") is EnvironmentSource.CONSUMER
    assert ("FIXTURE_BUILD_DIR", f"{scratch}/build") in composed.plan.assigned


def test_a_development_declaration_always_comes_with_a_work_area():
    assert not work_area_required("codex_cli", "direct")
    assert work_area_required("codex_cli", "direct", development=True)
    with pytest.raises(ResourcePlanError, match="requires its scratch"):
        compose_environment(adapter="codex_cli", mode="direct", launch_environment=LAUNCH, declared_names=(),
                            scratch=None, development=_plan())


def test_a_consumer_name_never_overrides_the_adapters_composition():
    declaration = {"shared": {"HTTPS_PROXY": "http://proxy.example:3128"}}
    plan = _plan(declaration, {**LAUNCH, "HTTPS_PROXY": "http://proxy.example:3128"})
    with pytest.raises(ResourcePlanError, match="declares HTTPS_PROXY, which the codex_cli composition already sets"):
        compose_environment(adapter="codex_cli", mode="bubblewrap", launch_environment=LAUNCH,
                            declared_names=("HTTPS_PROXY",), scratch="/tmp/s", development=plan)
    with pytest.raises(ResourcePlanError, match="which the claude_cli composition already sets"):
        compose_environment(adapter="claude_cli", mode="bubblewrap", launch_environment=LAUNCH, declared_names=(),
                            extra_names=("HTTPS_PROXY",), scratch="/tmp/s", development=plan)


def test_the_clash_check_is_one_pure_helper_the_dispatch_frame_shares():
    """F001 of the S6 broad review: the check compose_environment applies at
    launch is callable before anything exists, with the same inputs and the
    same named refusal; it needs no scratch."""
    declaration = {"shared": {"HTTPS_PROXY": "http://proxy.example:3128"}, "agent_only": {"LC_ALL": "C"}}
    plan = _plan(declaration, {**LAUNCH, "HTTPS_PROXY": "http://proxy.example:3128"})
    with pytest.raises(DevelopmentEnvironmentError,
                       match="declares HTTPS_PROXY, LC_ALL, which the codex_cli composition already sets"):
        check_development_names(plan, adapter="codex_cli", mode="direct",
                                declared_names=("HTTPS_PROXY", "LC_ALL"))
    with pytest.raises(DevelopmentEnvironmentError, match="declares HTTPS_PROXY, which the claude_cli"):
        check_development_names(plan, adapter="claude_cli", mode="direct", declared_names=(),
                                extra_names=("HTTPS_PROXY",))
    check_development_names(plan, adapter="claude_cli", mode="direct", declared_names=())
    check_development_names(_plan(), adapter="codex_cli", mode="bubblewrap",
                            declared_names=("HTTPS_PROXY", "LC_ALL"))


# -- the file-system half of I-2 ------------------------------------------------

@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A fixture host: a checkout and its sibling scratch directory as
    `wfc prepare-checkout` lays them out, the Coordinator's TMPDIR inside it,
    a Run state, a provider channel, a credential and a fixture home."""
    root = tmp_path.resolve()
    repository = root / "checkout"
    (repository / ".git").mkdir(parents=True)
    scratch = root / "checkout-scratch"
    for name in ("tmp", "venv/bin", "cargo-home/vendor"):
        (scratch / name).mkdir(parents=True)
    (scratch / "launch-env.sh").write_text("export FIXTURE=1\n")
    state = root / "state"
    (state / "provider-channel" / "INV-1").mkdir(parents=True)
    credential = root / "secrets" / "auth.json"
    credential.parent.mkdir()
    credential.write_text("{}")
    home = root / "home"
    for name in (".local/share/tool", ".codex/bin", ".claude", "tools/bin"):
        (home / name).mkdir(parents=True)
    fallback = root / "fallback-areas"
    fallback.mkdir()
    stores = root / "stores"
    (stores / "one").mkdir(parents=True)
    (stores / "two").mkdir()
    (stores / "file.bin").write_bytes(b"x")
    (stores / "alias").symlink_to(stores / "one")
    monkeypatch.setenv("HOME", str(home))
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(scratch / "tmp"))
    monkeypatch.setattr(execution_launcher.tempfile, "tempdir", str(scratch / "tmp"))
    monkeypatch.setattr(execution_launcher, "WORK_AREA_FALLBACK_ROOT", fallback)
    return {"root": root, "repository": repository, "scratch": scratch, "state": state,
            "channel": state / "provider-channel" / "INV-1", "credential": credential, "home": home,
            "fallback": fallback, "stores": stores}


def _check(host, *paths: Path):
    return execution_launcher.check_development_resources(
        tuple((f"r{index}", path) for index, path in enumerate(paths)),
        repository=host["repository"], run_state=host["state"], provider_channel=host["channel"],
        authentication_path=host["credential"])


def test_admissible_resources_pass_with_their_identity_facts(host):
    identities = _check(host, host["scratch"] / "venv", host["scratch"] / "cargo-home", host["stores"] / "one",
                        host["stores"] / "file.bin", host["home"] / "tools")
    assert identities[host["stores"] / "file.bin"]["kind"] == "file"
    assert identities[host["scratch"] / "venv"]["kind"] == "directory"
    assert identities[host["scratch"] / "venv"]["inode"] == os.stat(host["scratch"] / "venv").st_ino


I2_LIST = [
    # The repository, its .git and an ancestor of it.
    (lambda host: host["repository"], "overlaps the repository"),
    (lambda host: host["repository"] / ".git", "overlaps the repository"),
    # The Run state, and the provider channel inside it.
    (lambda host: host["state"], "overlaps the Run state"),
    (lambda host: host["channel"], "overlaps the Run state"),
    # The credentials.
    (lambda host: host["credential"], "overlaps the credential (WFC_BOUNDARY_AUTHENTICATION_PATH)"),
    (lambda host: host["credential"].parent, "overlaps the credential"),
    # The Coordinator's TMPDIR (gate temporaries, the staging root, the Claude
    # scratch root) and every area root.
    (lambda host: host["scratch"] / "tmp", "overlaps the Coordinator TMPDIR"),
    (lambda host: host["fallback"], "overlaps the work-area fallback root"),
    # The prepared launch-environment file, and so the whole scratch directory.
    (lambda host: host["scratch"] / "launch-env.sh", "overlaps the prepared launch-environment file"),
    (lambda host: host["scratch"], "is or contains the checkout scratch directory"),
    (lambda host: host["root"], "is or contains the checkout scratch directory"),
    # Never the home directory itself, ~/.local or a provider configuration directory.
    (lambda host: host["home"], "must not be /, the whole home directory or ~/.local"),
    (lambda host: host["home"] / ".local", "must not be /, the whole home directory or ~/.local"),
    (lambda host: host["home"] / ".codex" / "bin", "must not pass through a provider configuration directory"),
    (lambda host: host["home"] / ".claude", "must not pass through a provider configuration directory"),
    # Absolute, existing and canonical.
    (lambda host: host["stores"] / "absent", "does not exist"),
    (lambda host: host["stores"] / "alias", "is not canonical"),
    (lambda host: Path("relative/store"), "must be an absolute path"),
]


@pytest.mark.parametrize(("location", "message"), I2_LIST)
def test_every_entry_of_the_i2_overlap_list_is_a_named_refusal(host, location, message):
    with pytest.raises(BoundaryConfigurationError, match=_literal(message)):
        _check(host, location(host))


def test_the_system_view_and_slash_are_refused():
    for path, message in ((Path("/usr/lib"), "overlaps the generated system view"),
                          (Path("/"), "must not be /"),
                          (Path("/tmp"), "overlaps the generated system view")):
        with pytest.raises(BoundaryConfigurationError, match=_literal(message)):
            execution_boundary.check_readable_resources((("r", path),))


def test_the_whole_scratch_directory_is_refused_as_enclosing_even_without_tmpdir(host, monkeypatch):
    """With the Coordinator's TMPDIR elsewhere, the scratch directory is
    still known by its launch-environment file: the directory itself (and an
    ancestor) is refused, its subdirectories stay admissible."""
    elsewhere = host["root"] / "elsewhere-tmp"
    elsewhere.mkdir()
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(elsewhere))
    monkeypatch.setattr(execution_launcher.tempfile, "tempdir", str(elsewhere))
    with pytest.raises(BoundaryConfigurationError, match="is or contains the checkout scratch directory"):
        _check(host, host["scratch"])
    assert _check(host, host["scratch"] / "venv")


def test_two_resources_overlapping_each_other_are_refused(host):
    with pytest.raises(BoundaryConfigurationError, match="development resources r0 and r1 overlap"):
        _check(host, host["stores"], host["stores"] / "one")


def test_a_staging_root_inside_the_coordinator_tmpdir_is_covered(host):
    staging = host["scratch"] / "tmp" / (execution_boundary.STAGING_PREFIX + "abc")
    staging.mkdir()
    with pytest.raises(BoundaryConfigurationError, match="overlaps the Coordinator TMPDIR"):
        _check(host, staging)


# -- the read-only view category -------------------------------------------------

@pytest.fixture
def fake_bwrap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bwrap = tmp_path / "fake-bin" / "bwrap"
    bwrap.parent.mkdir()
    bwrap.write_text("#!/bin/sh\nexit 99\n")
    bwrap.chmod(0o755)
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which",
                        lambda name, *a, **k: str(bwrap) if name == "bwrap" else real_which(name, *a, **k))
    return bwrap


def _view_layout(root: Path) -> dict[str, Path]:
    repository = root / "repo"
    (repository / ".git").mkdir(parents=True)
    store = root / "host" / "store"
    (store / "vendor").mkdir(parents=True)
    toolchain = root / "host" / "toolchain"
    (toolchain / "bin").mkdir(parents=True)
    channel = root / "channel"
    channel.mkdir()
    return {"repository": repository, "store": store, "toolchain": toolchain, "channel": channel}


def test_resources_are_bound_read_only_at_their_own_paths_and_nothing_is_writable(tmp_path, fake_bwrap):
    paths = _view_layout(tmp_path.resolve())
    grant = derive_boundary_grant(mode="bubblewrap", repository=paths["repository"], authorized_scope=(),
                                  provider_channel=paths["channel"],
                                  readable_resource_paths=(paths["toolchain"], paths["store"]))
    assert grant.readable_resource_paths == (paths["toolchain"], paths["store"])
    assert grant.writable_host_paths == ()
    validated = validate_grant(grant)
    argv = execution_boundary.build_argv(validated, ("/bin/true",))
    triples = [tuple(argv[index:index + 3]) for index in range(len(argv) - 2)]
    for path in (paths["store"], paths["toolchain"]):
        assert ("--ro-bind", str(path), str(path)) in triples
        assert ("--bind", str(path), str(path)) not in triples
    # In path order, after the channel and before the final --remount-ro /.
    store = triples.index(("--ro-bind", str(paths["store"]), str(paths["store"])))
    toolchain = triples.index(("--ro-bind", str(paths["toolchain"]), str(paths["toolchain"])))
    channel = triples.index(("--ro-bind", str(paths["channel"]), str(paths["channel"])))
    assert channel < store < toolchain < triples.index(("--remount-ro", "/", "--chdir"))


def test_a_direct_grant_carries_no_resource(tmp_path):
    paths = _view_layout(tmp_path.resolve())
    grant = derive_boundary_grant(mode="direct", repository=paths["repository"], authorized_scope=(),
                                  readable_resource_paths=(paths["store"],))
    assert grant.readable_resource_paths == ()


@pytest.mark.parametrize(("mutate", "message"), [
    (lambda paths: paths["repository"] / "inner", "development resource overlaps the repository"),
    (lambda paths: paths["channel"], "overlaps the provider channel directory"),
    (lambda paths: Path("/usr/share"), "development resource overlaps a system mount"),
    (lambda paths: paths["store"] / "missing", "does not exist"),
])
def test_validate_refuses_an_inadmissible_resource_by_name(tmp_path, fake_bwrap, mutate, message):
    paths = _view_layout(tmp_path.resolve())
    (paths["repository"] / "inner").mkdir()
    grant = BoundaryGrant(mode="bubblewrap", repository=paths["repository"], provider_channel=paths["channel"],
                          readable_resource_paths=(mutate(paths),))
    with pytest.raises(BoundaryConfigurationError, match=_literal(message)):
        validate_grant(grant)


def test_validate_refuses_a_symlinked_resource_path(tmp_path, fake_bwrap):
    paths = _view_layout(tmp_path.resolve())
    alias = tmp_path.resolve() / "host" / "alias"
    alias.symlink_to(paths["store"])
    grant = BoundaryGrant(mode="bubblewrap", repository=paths["repository"], readable_resource_paths=(alias,))
    with pytest.raises(BoundaryConfigurationError, match="is not canonical"):
        validate_grant(grant)


def test_the_resource_plan_describes_consumer_resources_read_only(tmp_path):
    paths = _view_layout(tmp_path.resolve())
    launch = {"FIXTURE_TOOLCHAIN": str(paths["toolchain"]), "FIXTURE_STORE": str(paths["store"]),
              "FIXTURE_OFFLINE": "true", "PATH": f"{paths['toolchain']}/bin:/usr/bin"}
    plan = _plan(launch=launch)
    grant = derive_boundary_grant(mode="bubblewrap", repository=paths["repository"], authorized_scope=(),
                                  readable_resource_paths=plan.readable_paths)
    composed = compose_environment(adapter="codex_cli", mode="bubblewrap", launch_environment=launch,
                                   declared_names=(), scratch="/tmp/s", development=plan)
    described = resolve_resource_plan(adapter="codex_cli", grant=grant, environment=composed.plan,
                                      development=plan)
    consumer = [item for item in described.resources if item.origin is Origin.CONSUMER]
    assert {(item.resource_class, str(item.path)) for item in consumer} == {
        (ResourceClass.TOOLCHAIN, str(paths["toolchain"])), (ResourceClass.DEPENDENCY_STORE, str(paths["store"]))}
    assert all(item.access is Access.READ_ONLY and item.destination is None for item in consumer)
    with pytest.raises(ResourcePlanError, match="not the invocation's declared ones"):
        resolve_resource_plan(adapter="codex_cli", grant=grant, environment=composed.plan)
    direct = derive_boundary_grant(mode="direct", repository=paths["repository"], authorized_scope=())
    assert resolve_resource_plan(adapter="claude_cli", grant=direct, environment=composed.plan,
                                 work_area="/scratch/area", development=plan).of_class(
        ResourceClass.TOOLCHAIN)[0].origin is Origin.CONSUMER


# -- wfc plan --------------------------------------------------------------------

def test_wfc_plan_lists_per_phase_resources_budgets_and_names():
    declaration = {**CARGO_EXAMPLE, "phases": ["implement", "correct"]}
    envelope = resolve_execution(consumer_config_from_yaml(_config(declaration)), {}, PHASES)
    lines = render_development_environment_lines(envelope)
    assert lines[0].startswith("development environment by phase")
    assert "  implement: resources: cargo-home (dependency_store, path from $CARGO_HOME, read-only)" in lines
    assert ("  implement: fresh work area per invocation, budget 4096 MiB, 200000 files "
            "(reported, not enforced)") in lines
    assert "  correct: shared (must equal the launch environment): CARGO_HOME, CARGO_NET_OFFLINE" in lines
    assert ("  correct: agent_only: CARGO_INCREMENTAL, CARGO_TARGET_DIR, "
            "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER") in lines
    assert "  broad_review: none (not named in development_environment.phases)" in lines
    # Names only: no host path, no value.
    assert not any("true" in line or "/usr/bin/gcc" in line for line in lines)
    assert render_development_environment_lines(
        resolve_execution(consumer_config_from_yaml(_config()), {}, PHASES)) == []


# -- wfc run's pre-launch check ----------------------------------------------------

def test_wfc_run_repeats_resolved_paths_and_check_outcomes(host):
    venv = host["scratch"] / "venv"
    store = host["stores"] / "one"
    declaration = {
        "resources": {"venv": {"class": "toolchain", "path_from": "DEV_VENV"},
                      "store": {"class": "dependency_store", "path_from": "FIXTURE_STORE_DIR"}},
        "path_prepend": ["{resource:venv}/bin"],
        "shared": {"FIXTURE_STORE": "{resource:store}"},
    }
    configuration = resolve_execution(consumer_config_from_yaml(_config(declaration)), {}, PHASES).configuration
    environ = {"DEV_VENV": str(venv), "FIXTURE_STORE_DIR": str(store), "FIXTURE_STORE": str(store),
               "PATH": f"{venv}/bin:/usr/bin", "TMPDIR": str(host["scratch"] / "tmp")}
    lines = lifecycle.development_prelaunch_lines(configuration, repository=host["repository"],
                                                  run_state=host["state"], environ=environ)
    assert f"  venv: {venv} (directory, from $DEV_VENV, read-only)" in lines
    assert f"  store: {store} (directory, from $FIXTURE_STORE_DIR, read-only)" in lines
    assert "  shared FIXTURE_STORE: equals the launch environment" in lines
    assert f"  path_prepend entry 1 {venv}/bin: the launch PATH begins with it in this position" in lines
    with pytest.raises(lifecycle.LifecycleError, match="shared FIXTURE_STORE: the launch environment does not set it") \
            as caught:
        lifecycle.development_prelaunch_lines(
            configuration, repository=host["repository"], run_state=host["state"],
            environ={key: value for key, value in environ.items() if key != "FIXTURE_STORE"})
    assert caught.value.classification == "refused_prelaunch"
    with pytest.raises(lifecycle.LifecycleError, match="is or contains the checkout scratch directory"):
        lifecycle.development_prelaunch_lines(
            configuration, repository=host["repository"], run_state=host["state"],
            environ={**environ, "DEV_VENV": str(host["scratch"]), "PATH": f"{host['scratch']}/bin:/usr/bin"})
    assert lifecycle.development_prelaunch_lines(
        resolve_execution(consumer_config_from_yaml(_config()), {}, PHASES).configuration,
        repository=host["repository"], run_state=host["state"], environ=environ) == []


def test_wfc_run_refuses_a_variable_the_bound_adapters_composition_owns(host):
    """F001 of the S6 broad review: the operator's WFC_CLAUDE_EXTRA_ENV_NAMES
    already composes the name, so wfc run refuses it by name."""
    store = host["stores"] / "one"
    declaration = {"resources": {"store": {"class": "dependency_store", "path_from": "FIXTURE_STORE_DIR"}},
                   "shared": {"FIXTURE_STORE": "{resource:store}"}}
    configuration = resolve_execution(consumer_config_from_yaml(_config(declaration)), {}, PHASES).configuration
    environ = {"FIXTURE_STORE_DIR": str(store), "FIXTURE_STORE": str(store), "PATH": "/usr/bin",
               "TMPDIR": str(host["scratch"] / "tmp"), "WFC_CLAUDE_EXTRA_ENV_NAMES": "FIXTURE_STORE"}
    with pytest.raises(lifecycle.LifecycleError,
                       match="declares FIXTURE_STORE, which the claude_cli composition already sets") as caught:
        lifecycle.development_prelaunch_lines(configuration, repository=host["repository"],
                                              run_state=host["state"], environ=environ)
    assert caught.value.classification == "refused_prelaunch"


def test_the_declaration_type_is_the_one_the_envelope_carries():
    assert isinstance(development_environment_from_data(FIXTURE), DevelopmentEnvironment)


def test_the_mechanism_holds_no_stack_specific_logic():
    """FR-9: the modules that parse, resolve, check and bind a declaration
    name no language, tool or package manager; those spellings live in
    documentation, fixtures and the qualification script only."""
    package = Path(lifecycle.__file__).resolve().parents[1]
    for relative in ("resource_plan.py", "execution_boundary.py", "execution_launcher.py", "operator.py",
                     "claude_adapter.py", "codex_adapter.py", "serialization.py", "frontdoor/config.py",
                     "frontdoor/plan.py", "frontdoor/lifecycle.py", "frontdoor/audit.py"):
        text = (package / relative).read_text(encoding="utf-8").lower()
        for word in ("cargo", "rustc", "crates", "pytest", "venv", "pip install", "npm install"):
            assert word not in text, (relative, word)
