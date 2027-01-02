"""The effect-freedom of ``model`` and ``reducer``, pinned by imports and calls.

Slice P1 of the architecture migration plan
(``docs/warm_storage/post-beta-planning/architecture-reconstruction/18-migration-plan.adoc``,
``s-p1``) turns the measured purity of the pair into a guard before anything
moves. Each module imports exactly the modules of its pin, ``__future__``
included; ``model``'s one ``TYPE_CHECKING`` import of ``resource_plan`` is
admitted by module and name and nowhere else. Neither module makes a banned
call of the target architecture's purity rule (document 16, ``rules-purity``):
a clock read, console or file I/O, or dynamic code, also not through an
allowed module.

The modules are found by dotted name through ``importlib`` and read from their
``__spec__.origin``, never from a hard-coded path: a moved or renamed module
fails the import instead of leaving nothing to check, and the pin is rebound by
name when the modules move. Imports are collected by an ``ast`` walk, so
function-local and ``TYPE_CHECKING`` imports are counted, as in
``test_package_boundaries.py``. The perturbation tests show, on an in-memory
copy of the real source that is first shown to pass, that every assertion
fails when the module gains what the pin forbids.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
from dataclasses import dataclass
from pathlib import Path

import pytest

import workflow_coordinator


pytestmark = [
    pytest.mark.ftr("FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION"),
    pytest.mark.guardrail,
]

PACKAGE_DIRECTORY = Path(workflow_coordinator.__file__).resolve().parent

# Calls a pure module must not make, even through an allowed module: a clock
# read, console or file I/O, dynamic code (document 16, ``rules-purity``).
BANNED_CALLS = frozenset(
    {
        "now",
        "utcnow",
        "today",
        "open",
        "print",
        "input",
        "exec",
        "eval",
        "read_text",
        "write_text",
        "read_bytes",
        "write_bytes",
    }
)


@dataclass(frozen=True)
class Pin:
    """What one pure module may import: ``runtime`` names every module imported
    outside a ``TYPE_CHECKING`` block, ``typing_only`` every ``(module, name)``
    imported inside one. Both are compared exactly."""

    runtime: frozenset[str]
    typing_only: frozenset[tuple[str, str]] = frozenset()


PINS = {
    "workflow_coordinator.model": Pin(
        runtime=frozenset({"__future__", "dataclasses", "enum", "types", "typing"}),
        typing_only=frozenset({("workflow_coordinator.resource_plan", "DevelopmentEnvironment")}),
    ),
    "workflow_coordinator.reducer": Pin(
        runtime=frozenset(
            {"__future__", "dataclasses", "hashlib", "re", "workflow_coordinator.model"}
        ),
    ),
}


def _discover(name: str) -> tuple[str, str]:
    """The source and the package of the module importable as ``name``."""

    module = importlib.import_module(name)
    spec = module.__spec__
    assert spec is not None and spec.name == name, name
    origin = Path(spec.origin or "")
    assert origin.suffix == ".py" and origin.is_file(), f"{name} has no source origin: {origin}"
    assert PACKAGE_DIRECTORY in origin.resolve().parents, f"{name} loads from {origin}"
    return origin.read_text(encoding="utf-8"), spec.parent


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "TYPE_CHECKING"
        and isinstance(test.value, ast.Name)
        and test.value.id == "typing"
    )


def _imported(node: ast.Import | ast.ImportFrom, package: str) -> list[tuple[str, str]]:
    """``(module, name)`` for each name one import statement binds; relative
    imports are resolved against ``package`` (PEP 328), and a plain ``import``
    or a relative ``from . import x`` binds a module, with an empty name."""

    if isinstance(node, ast.Import):
        return [(alias.name, "") for alias in node.names]
    if not node.level:
        return [(node.module or "", alias.name) for alias in node.names]
    base = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
    if node.module:
        return [(base, alias.name) for alias in node.names]
    return [(f"{base}.{alias.name}", "") for alias in node.names]


def _imports(tree: ast.Module, package: str) -> tuple[set[str], set[tuple[str, str]]]:
    """The modules imported outside ``TYPE_CHECKING`` blocks, and the
    ``(module, name)`` pairs imported inside them, anywhere in ``tree``."""

    typing_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            for statement in node.body:
                typing_nodes.update(
                    id(sub)
                    for sub in ast.walk(statement)
                    if isinstance(sub, (ast.Import, ast.ImportFrom))
                )
    runtime: set[str] = set()
    typing_only: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        pairs = _imported(node, package)
        if id(node) in typing_nodes:
            typing_only.update(pairs)
        else:
            runtime.update(module for module, _name in pairs)
    return runtime, typing_only


def _banned_calls(tree: ast.Module) -> list[tuple[str, int]]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            function = node.func
            name = (
                function.attr
                if isinstance(function, ast.Attribute)
                else getattr(function, "id", None)
            )
            if name in BANNED_CALLS:
                found.append((name, node.lineno))
    return sorted(found, key=lambda item: item[1])


def _violations(name: str, source: str, package: str, pin: Pin) -> list[str]:
    """Every way ``source`` departs from ``pin``; empty when it keeps it."""

    tree = ast.parse(source, filename=name)
    runtime, typing_only = _imports(tree, package)
    problems = [f"unexpected import {module}" for module in sorted(runtime - pin.runtime)]
    problems += [f"missing import {module}" for module in sorted(pin.runtime - runtime)]
    problems += [
        f"unexpected TYPE_CHECKING import {module}:{item}"
        for module, item in sorted(typing_only - pin.typing_only)
    ]
    problems += [
        f"missing TYPE_CHECKING import {module}:{item}"
        for module, item in sorted(pin.typing_only - typing_only)
    ]
    problems += [f"banned call {call}() at line {line}" for call, line in _banned_calls(tree)]
    return problems


def _without_lines(problems: list[str]) -> list[str]:
    return [problem.split(" at line ")[0] for problem in problems]


# ----------------------------------------------------------------- the real modules


@pytest.mark.parametrize("name", sorted(PINS))
def test_pure_module_imports_exactly_its_pin_and_makes_no_banned_call(name: str) -> None:
    source, package = _discover(name)
    assert _violations(name, source, package, PINS[name]) == []


def test_discovery_is_by_dotted_name_and_fails_closed_for_a_missing_module() -> None:
    for name in PINS:
        source, package = _discover(name)
        assert package == name.rpartition(".")[0]
        assert ast.parse(source).body, name
    with pytest.raises(ModuleNotFoundError):
        _discover("workflow_coordinator.no_such_pure_module")


# ------------------------------------------------------------- the negative fixture


@pytest.mark.parametrize("name", sorted(PINS))
def test_an_added_forbidden_import_and_banned_call_fail_the_guard(name: str) -> None:
    source, package = _discover(name)
    assert _violations(name, source, package, PINS[name]) == []
    fixture = source + "\nimport os\n\n\ndef _report():\n    print(os.getcwd())\n"
    line = len(source.splitlines()) + 6
    assert _violations(name, fixture, package, PINS[name]) == [
        "unexpected import os",
        f"banned call print() at line {line}",
    ]


PERTURBATIONS = [
    pytest.param(
        "workflow_coordinator.model",
        "if TYPE_CHECKING:\n    from .resource_plan import DevelopmentEnvironment\n",
        "from .resource_plan import DevelopmentEnvironment\n",
        [
            "unexpected import workflow_coordinator.resource_plan",
            "missing TYPE_CHECKING import workflow_coordinator.resource_plan:DevelopmentEnvironment",
        ],
        id="typing-only-import-executed",
    ),
    pytest.param(
        "workflow_coordinator.model",
        "    from .resource_plan import DevelopmentEnvironment\n",
        "    from .resource_plan import DevelopmentEnvironment\n    from .git_facts import Facts\n",
        ["unexpected TYPE_CHECKING import workflow_coordinator.git_facts:Facts"],
        id="second-typing-only-import",
    ),
    pytest.param(
        "workflow_coordinator.reducer",
        "import hashlib\n",
        "",
        ["missing import hashlib"],
        id="pinned-import-vanished",
    ),
    pytest.param(
        "workflow_coordinator.reducer",
        "import re\n",
        "import re\n\n\ndef _clock():\n    from datetime import datetime\n\n"
        "    return datetime.now()\n",
        ["unexpected import datetime", "banned call now()"],
        id="function-local-clock-read-through-an-allowed-module",
    ),
    pytest.param(
        "workflow_coordinator.reducer",
        "import re\n",
        "import re\n\n\ndef _dynamic(text):\n    return eval(text)\n",
        ["banned call eval()"],
        id="dynamic-code",
    ),
]


@pytest.mark.parametrize(("name", "old", "new", "expected"), PERTURBATIONS)
def test_each_purity_assertion_fails_when_the_module_is_perturbed(
    name: str, old: str, new: str, expected: list[str]
) -> None:
    source, package = _discover(name)
    assert _violations(name, source, package, PINS[name]) == []
    assert source.count(old) == 1, f"the perturbation does not apply to {name}: {old!r}"
    perturbed = source.replace(old, new, 1)
    assert _without_lines(_violations(name, perturbed, package, PINS[name])) == expected
