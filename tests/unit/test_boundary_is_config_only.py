"""QW4: the execution boundary is a repository-configuration decision, and only that.

Which isolation a Run uses -- ``bubblewrap`` or ``direct`` -- is one optional
key of the committed Consumer Config under ``.wfc/``. No Launch, Commission,
Request, environment variable or Hop-level setting can select or override it,
by accident or on purpose. That held by careful code before this Work Item;
this file states it executably, so a regression cannot break it silently:

* no Front Door launch command declares a boundary argument, and
  ``wfc init`` -- which writes the Config and authorizes nothing -- is the one
  command whose arguments name it;
* no environment variable moves the resolved mode (the only ``WFC_BOUNDARY_*``
  names configure an *already selected* boundary);
* neither the execution flags, nor a phase or default binding, nor the closed
  Consumer Request grammar, nor an envelope phase binding can carry one;
* the Commission's projected bytes do not depend on the mode;
* a change of the Config is the only thing that changes the resolved mode and
  the envelope it is pinned in, and an absent key still resolves to ``direct``
  with exactly the envelope bytes and digest it always had.

It audits the argument and input surface; the grant, mount, preflight, pin and
resume-refusal behaviour of the mode itself stays pinned by the existing
boundary, golden-baseline and product-invariant tests, which this file does
not touch.
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import re
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.frontdoor import emit_request
from workflow_coordinator.frontdoor import init as init_module
from workflow_coordinator.frontdoor import lifecycle
from workflow_coordinator.frontdoor import plan as plan_module
from workflow_coordinator.frontdoor.config import (
    consumer_config_from_yaml,
    execution_defaults_from_flags,
    execution_overrides_from_flags,
    resolve_execution,
)
from workflow_coordinator.frontdoor.request import ConsumerRequest, consumer_request_from_yaml
from workflow_coordinator.serialization import ValidationError, run_execution_configuration_from_yaml
from tests.unit.test_frontdoor_init_plan import _TASK_TEXT, _plan_args, _run, git, repository  # noqa: F401 -- pytest fixture

PACKAGE = Path(plan_module.__file__).resolve().parents[1]
FRONTDOOR = PACKAGE / "frontdoor"

_BASE_CONFIG = """\
schema_version: 2
repository_name: fixture
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 5
default_execution: {adapter: claude_cli, model: m, reasoning: high}
"""
_PHASES = ("implement", "broad_review")


def _resolved(config_extra: str) -> tuple[str, str, str, str]:
    """(Config mode, envelope mode, envelope bytes, envelope digest)."""
    config = consumer_config_from_yaml(_BASE_CONFIG + config_extra)
    envelope = resolve_execution(config, {}, _PHASES)
    return config.boundary, envelope.configuration.boundary, envelope.text, envelope.digest


# -- 1. The argument surface --------------------------------------------------


class _Captured(Exception):
    def __init__(self, parser: argparse.ArgumentParser) -> None:
        super().__init__("parser captured")
        self.parser = parser


def _parser_of(monkeypatch: pytest.MonkeyPatch, build, *args) -> argparse.ArgumentParser:
    """The real parser a Front Door command builds, taken at the moment it
    would parse -- nothing is parsed, nothing is run."""

    def capture(self, args=None, namespace=None):
        raise _Captured(self)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", capture)
    with pytest.raises(_Captured) as caught:
        build(*args)
    return caught.value.parser


_LAUNCH_PARSERS = {
    "wfc plan": (plan_module._parse_args, ([],)),
    "wfc request": (emit_request._parse_args, ([],)),
    "wfc run": (lifecycle._parse_run_args, ([],)),
    "wfc resume": (lifecycle._parse_resume_args, ([],)),
    "wfc extend-budget": (lifecycle._parse_extend_budget_args, ([],)),
    "wfc status": (lifecycle._parse_simple_args, ("wfc status", [])),
}


@pytest.mark.parametrize("command", sorted(_LAUNCH_PARSERS))
def test_no_launch_command_takes_a_boundary_argument(monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    build, args = _LAUNCH_PARSERS[command]
    parser = _parser_of(monkeypatch, build, *args)
    names = [name for action in parser._actions for name in (*action.option_strings, action.dest)]
    assert "--repository" in names, "the capture must have seen the real parser"
    assert not [name for name in names if "boundary" in name.lower()], command
    # Nor a differently named option whose value is the mode.
    choices = {str(choice) for action in parser._actions for choice in (action.choices or ())}
    assert not choices & {"bubblewrap", "direct"}, command


def test_wfc_init_is_the_one_command_whose_argument_names_the_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    parser = _parser_of(monkeypatch, init_module._parse_args, [])
    declared = [action for action in parser._actions if "--boundary" in action.option_strings]
    assert len(declared) == 1
    assert set(declared[0].choices) == {"bubblewrap", "direct"}
    assert declared[0].default == "bubblewrap"


def _argument_strings(path: Path) -> list[str]:
    """Every string a module passes as an option name or ``dest`` to ``add_argument``."""
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument":
            found += [arg.value for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)]
            found += [
                keyword.value.value for keyword in node.keywords
                if keyword.arg == "dest" and isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, str)
            ]
    return found


def _boundary_declaring_modules(package: Path) -> set[str]:
    """The dotted names of the modules below ``package / "frontdoor"``, in every
    subpackage, that pass a string naming the boundary to ``add_argument``.
    Module names, not base names: an ``init.py`` in a subpackage is another module."""
    declaring: set[str] = set()
    for path in sorted((package / "frontdoor").rglob("*.py")):
        if any("boundary" in text.lower() for text in _argument_strings(path)):
            parts = path.relative_to(package.parent).with_suffix("").parts
            declaring.add(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    return declaring


def test_only_wfc_init_declares_a_boundary_argument_anywhere_in_the_front_door() -> None:
    assert _boundary_declaring_modules(PACKAGE) == {"workflow_coordinator.frontdoor.init"}


_DECLARES_A_BOUNDARY = 'parser.add_argument("--boundary")\n'


def _front_door_tree(root: Path, declaring: str) -> Path:
    """A front door whose ``init.py`` and one module in a subpackage declare a boundary argument."""
    package = root / "workflow_coordinator"
    (package / "frontdoor" / "setup").mkdir(parents=True)
    for relative, text in (
        ("frontdoor/__init__.py", ""), ("frontdoor/setup/__init__.py", ""),
        ("frontdoor/init.py", _DECLARES_A_BOUNDARY), (declaring, _DECLARES_A_BOUNDARY),
    ):
        (package / relative).write_text(text, encoding="utf-8")
    return package


@pytest.mark.parametrize(
    ("declaring", "module"),
    [
        ("frontdoor/setup/run.py", "workflow_coordinator.frontdoor.setup.run"),
        ("frontdoor/setup/init.py", "workflow_coordinator.frontdoor.setup.init"),
    ],
    ids=["subpackage-module", "same-base-name-in-a-subpackage"],
)
def test_boundary_argument_scan_reaches_front_door_subpackages_by_module_name(
    tmp_path: Path, declaring: str, module: str,
) -> None:
    found = _boundary_declaring_modules(_front_door_tree(tmp_path, declaring))
    assert found == {"workflow_coordinator.frontdoor.init", module}


# -- 2. The environment -------------------------------------------------------

_ENVIRONMENT_NAMES = (
    "WFC_BOUNDARY", "WFC_BOUNDARY_MODE", "WFC_EXECUTION_BOUNDARY", "BOUNDARY", "WFC_SANDBOX",
    "WFC_BOUNDARY_AUTHENTICATION_PATH", "WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS",
)


@pytest.mark.parametrize("config_extra", ["", "boundary: direct\n", "boundary: bubblewrap\n"],
                         ids=["absent", "direct", "bubblewrap"])
@pytest.mark.parametrize("name", _ENVIRONMENT_NAMES)
def test_no_environment_variable_changes_the_resolved_mode(
    monkeypatch: pytest.MonkeyPatch, name: str, config_extra: str,
) -> None:
    baseline = _resolved(config_extra)
    for value in ("direct", "bubblewrap", "1", ""):
        monkeypatch.setenv(name, value)
        assert _resolved(config_extra) == baseline


def test_the_only_boundary_environment_names_configure_an_already_selected_boundary() -> None:
    """A new ``WFC_BOUNDARY_*`` name is a new input to the boundary; it must be
    a conscious decision, made here, never an accident."""
    names: set[str] = set()
    for path in PACKAGE.rglob("*.py"):
        names |= set(re.findall(r"WFC_BOUNDARY_[A-Z_]*[A-Z]", path.read_text(encoding="utf-8")))
    assert names == {"WFC_BOUNDARY_AUTHENTICATION_PATH", "WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS"}


# -- 3. Execution selection, the Consumer Request and the envelope ------------


def test_no_execution_flag_selects_the_boundary() -> None:
    with pytest.raises(CommissionError, match="--execution-default must be FIELD=VALUE"):
        execution_defaults_from_flags(["boundary=bubblewrap"])
    with pytest.raises(CommissionError, match="--execution-override must be PHASE.FIELD=VALUE"):
        execution_overrides_from_flags(["implement.boundary=bubblewrap"])
    config = consumer_config_from_yaml(_BASE_CONFIG)
    with pytest.raises(CommissionError, match="boundary"):
        resolve_execution(config, {"implement": {"boundary": "bubblewrap"}}, _PHASES)
    with pytest.raises(CommissionError, match="boundary"):
        resolve_execution(config, {}, _PHASES, defaults={"boundary": "bubblewrap"})


def test_no_default_or_phase_binding_of_the_config_carries_a_boundary() -> None:
    in_default = _BASE_CONFIG.replace("reasoning: high}", "reasoning: high, boundary: bubblewrap}")
    assert in_default != _BASE_CONFIG
    with pytest.raises(CommissionError, match="boundary"):
        consumer_config_from_yaml(in_default)
    with pytest.raises(CommissionError, match="boundary"):
        consumer_config_from_yaml(_BASE_CONFIG + "phase_execution:\n  implement: {boundary: bubblewrap}\n")


def _request_data() -> dict[str, object]:
    return {
        "schema_version": 1, "commission_id": "qw4-config-only", "work_item_id": "WI-QW4-CONFIG-ONLY",
        "authority_source": "test authorizes this audit.",
        "program": {"id": "simple", "revision": "v1"},
        "task": {
            "title": "audit", "body": "audit the Request grammar", "acceptance": "parses",
            "withheld_authority": "none", "escalation_default": "stop",
        },
        "scope": ["src"], "personas": {"worker": "Bounded worker persona."},
        "evidence": {"argv": ["sh", "checks/check.sh"], "timeout_seconds": 60},
        "max_autonomous_hops": 1, "durable_artifacts": {},
        "guidance": {"path": "GUIDANCE.md", "source_commit": "a" * 40},
    }


def test_the_consumer_request_grammar_is_closed_to_a_boundary() -> None:
    assert consumer_request_from_yaml(yaml.safe_dump(_request_data())).commission_id == "qw4-config-only"
    assert not [field.name for field in dataclasses.fields(ConsumerRequest) if "boundary" in field.name]
    top = _request_data() | {"boundary": "bubblewrap"}
    with pytest.raises(CommissionError, match="boundary"):
        consumer_request_from_yaml(yaml.safe_dump(top))
    nested = _request_data()
    nested["task"] = dict(nested["task"]) | {"boundary": "bubblewrap"}  # type: ignore[arg-type]
    with pytest.raises(CommissionError, match="boundary"):
        consumer_request_from_yaml(yaml.safe_dump(nested))


def test_an_envelope_phase_binding_cannot_carry_a_boundary() -> None:
    binding = {"adapter": "claude_cli", "model": "m", "reasoning": "high"}
    run_execution_configuration_from_yaml(yaml.safe_dump(
        {"schema_version": 2, "phase_bindings": {"implement": binding}}))
    with pytest.raises(ValidationError, match="boundary"):
        run_execution_configuration_from_yaml(yaml.safe_dump(
            {"schema_version": 2, "phase_bindings": {"implement": binding | {"boundary": "bubblewrap"}}}))


# -- 4. A Config change is the only thing that changes the mode ---------------


def test_a_config_change_is_the_only_thing_that_changes_the_resolved_mode() -> None:
    absent = _resolved("")
    direct = _resolved("boundary: direct\n")
    bubblewrap = _resolved("boundary: bubblewrap\n")
    # An existing Config without the key: still ``direct``, byte-identical
    # envelope and digest to an explicit ``direct``.
    assert absent == direct
    assert absent[:2] == ("direct", "direct") and "boundary" not in absent[2]
    assert bubblewrap[:2] == ("bubblewrap", "bubblewrap")
    assert "boundary: bubblewrap" in bubblewrap[2]
    assert bubblewrap[3] != direct[3]


def test_the_projected_commission_does_not_depend_on_the_boundary(repository: Path) -> None:  # noqa: F811 -- pytest fixture parameter
    """Between the two modes only the separately pinned execution envelope
    (and the plan's boundary lines) differ, and the manifest, which pins the
    digest of the committed Consumer Config it was projected from and so
    follows any Config change: every other projected Commission file is
    byte-identical, so no Commission file can carry the choice."""
    code, _, err = _run([
        "init", "--repository", str(repository), "--scope-ceiling", "src", "--scope-ceiling", "tests",
        "--boundary", "direct",
    ])
    assert code == 0, err
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "chore: commit Consumer Config")
    head = git(repository, "rev-parse", "HEAD")
    task_path = repository / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    args = _plan_args(repository, task_path=task_path)
    # One file-exact scope entry, so that the very same inputs plan under both modes.
    scope_at = args.index("--scope")
    args[scope_at:scope_at + 4] = ["--scope", "src/app.txt"]
    args += ["--guidance-commit", head]

    code, direct_out, err = _run(args)
    assert code == 0, err
    config = repository / ".wfc" / "config.yaml"
    config.write_text(
        re.sub(r"(?m)^boundary: .*$", "boundary: bubblewrap", config.read_text(encoding="utf-8")), encoding="utf-8")
    git(repository, "commit", "-q", "-am", "chore: select bubblewrap")
    code, bubblewrap_out, err = _run(args)
    assert code == 0, err

    def commission_lines(out: str) -> list[str]:
        # The manifest and its digest bind the Config's own bytes, which differ by design.
        return [line for line in out.splitlines()
                if ("sha256:" in line) and not line.startswith("execution envelope digest")
                and "commission-manifest.json" not in line and "manifest digest" not in line]

    assert commission_lines(direct_out) and commission_lines(direct_out) == commission_lines(bubblewrap_out)
    digest = {
        mode: next(line for line in out.splitlines() if line.startswith("execution envelope digest"))
        for mode, out in (("direct", direct_out), ("bubblewrap", bubblewrap_out))
    }
    assert digest["direct"] != digest["bubblewrap"]
