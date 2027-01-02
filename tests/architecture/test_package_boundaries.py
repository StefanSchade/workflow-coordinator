"""Standalone package-boundary and installed-relocatability guards."""

from __future__ import annotations

import ast
import importlib
import importlib.resources
import os
import pkgutil
import subprocess
import sys
from pathlib import Path

import pytest

import workflow_coordinator
from workflow_coordinator import prompt


pytestmark = [
    pytest.mark.ftr("FTR-AGENT-WORKFLOW-COORDINATOR-P5"),
    pytest.mark.guardrail,
]

PACKAGE_DIRECTORY = Path(workflow_coordinator.__file__).resolve().parent
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
EXECUTABLE_MODULES = ("operator", "proof_harness", "codex_adapter_smoke")
ACCEPTED_CONTRACT = {
    "contract_id": "workflow_coordinator.agent_operating_contract",
    "version": 7,
    "byte_count": 5916,
    "sha256": "c0de977e8d761c2071ad683fe756d314b05bae9f8909ae1e59d81a8d09a1003b",
}


def _child(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONSAFEPATH", None)
    return subprocess.run(
        (sys.executable, *args),
        cwd=cwd,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )


def _assert_relative_imports_without_source_bootstrap(package_directory: Path) -> None:
    """Every module below ``package_directory``, in every subpackage, imports
    the package relatively and neither bootstraps a source path nor names
    one: a module moved into a subpackage stays under the rule."""

    production_files = tuple(sorted(package_directory.rglob("*.py")))
    assert production_files
    for path in production_files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        absolute_internal = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.level == 0
            and (node.module or "").startswith(
                ("workflow_coordinator", "scripts", "spreadsheet_handling")
            )
        ]
        sys_path = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "sys"
            and node.attr == "path"
        ]
        assert not absolute_internal, path
        assert not sys_path, path
        assert "scripts.workflow_coordinator" not in source, path
        assert "__file__" not in source, path
        assert "PYTHONPATH" not in source, path
        assert "PYTHONSAFEPATH" not in source, path


def test_production_uses_relative_imports_without_source_bootstrap() -> None:
    _assert_relative_imports_without_source_bootstrap(PACKAGE_DIRECTORY)

    for test_path in (
        REPOSITORY_ROOT / "tests/unit/test_operator.py",
        REPOSITORY_ROOT / "tests/unit/test_a2_evidence_commands.py",
    ):
        assert '"workflow_coordinator.evidence.' not in test_path.read_text(encoding="utf-8")


def _package_with_moved_module(root: Path, moved_source: str) -> Path:
    """A clean top-level module and one module moved into a subpackage."""

    package = root / "pkg"
    (package / "sub").mkdir(parents=True)
    (package / "__init__.py").write_text('"""Clean."""\n', encoding="utf-8")
    (package / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (package / "sub" / "moved.py").write_text(moved_source, encoding="utf-8")
    return package


@pytest.mark.parametrize(
    "moved_source",
    [
        "from workflow_coordinator import model\n",
        "import sys\n\nsys.path.insert(0, 'src')\n",
        "NAME = 'scripts.workflow_coordinator'\n",
        "HERE = __file__\n",
        "import os\n\nos.environ['PYTHONPATH'] = ''\n",
        "import os\n\nos.environ.pop('PYTHONSAFEPATH', None)\n",
    ],
    ids=["absolute-import", "sys-path", "scripts-name", "file", "pythonpath", "pythonsafepath"],
)
def test_relative_import_rule_reaches_a_module_moved_into_a_subpackage(
    tmp_path: Path, moved_source: str
) -> None:
    package = _package_with_moved_module(tmp_path, moved_source)
    with pytest.raises(AssertionError, match="moved.py"):
        _assert_relative_imports_without_source_bootstrap(package)


def test_relative_import_rule_passes_a_clean_subpackage(tmp_path: Path) -> None:
    package = _package_with_moved_module(tmp_path, "from .. import VERSION\n")
    _assert_relative_imports_without_source_bootstrap(package)


def test_all_modules_import_under_final_identity_only() -> None:
    names = [workflow_coordinator.__name__]
    names.extend(
        item.name
        for item in pkgutil.walk_packages(workflow_coordinator.__path__, "workflow_coordinator.")
    )
    for name in names:
        module = importlib.import_module(name)
        origin = Path(module.__spec__.origin or "").resolve()
        assert PACKAGE_DIRECTORY == origin.parent or PACKAGE_DIRECTORY in origin.parents
    assert "scripts" not in sys.modules
    assert "spreadsheet_handling" not in sys.modules


def test_installed_module_help_seams_are_provider_free(tmp_path: Path) -> None:
    cwd = tmp_path / "unrelated-cwd"
    cwd.mkdir()
    for module in EXECUTABLE_MODULES:
        completed = _child("-m", f"workflow_coordinator.{module}", "--help", cwd=cwd)
        assert completed.returncode == 0, completed.stderr


def _package_dotted_path(path: Path) -> list[str]:
    """The dotted path of the package *containing* ``path`` -- its own
    filename stem dropped, whether that stem is a regular module name or
    ``__init__`` (PEP 328's ``__package__``)."""

    relative = path.relative_to(PACKAGE_DIRECTORY.parent).with_suffix("")
    return list(relative.parts)[:-1]


def _import_targets(path: Path, node: ast.AST) -> set[str]:
    """Every fully-dotted module name one import statement could resolve to,
    absolute imports as-is and relative ones resolved against ``path``'s own
    package (PEP 328) -- this repository's internal imports are always
    relative (see ``test_production_uses_relative_imports_without_source_bootstrap``)."""

    if isinstance(node, ast.Import):
        return {alias.name for alias in node.names}
    if not isinstance(node, ast.ImportFrom):
        return set()
    if not node.level:
        base = node.module or ""
        return {base} | ({f"{base}.{alias.name}" for alias in node.names} if base else set())
    own_package = _package_dotted_path(path)
    strip = node.level - 1
    base_parts = own_package[: len(own_package) - strip] if strip else own_package
    base = ".".join(base_parts)
    if node.module:
        full = f"{base}.{node.module}" if base else node.module
        return {full}
    return {f"{base}.{alias.name}" if base else alias.name for alias in node.names}


def test_skill_module_imports_are_bounded() -> None:
    """SI-4, SI-10: ``frontdoor/skill.py`` imports only the standard library
    and ``implementation_identity.VERSION``, nothing else from the package."""

    path = PACKAGE_DIRECTORY / "frontdoor" / "skill.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    allowed_stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in allowed_stdlib, f"skill.py imports non-stdlib module: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                targets = _import_targets(path, node)
                assert targets == {"workflow_coordinator.implementation_identity"}, (
                    f"skill.py may only import from implementation_identity, found: {targets}"
                )
                imported_names = {alias.name for alias in node.names}
                assert imported_names == {"VERSION"}, (
                    f"skill.py may only import VERSION from implementation_identity, found: {imported_names}"
                )
            else:
                top = (node.module or "").split(".")[0]
                assert top in allowed_stdlib, f"skill.py imports non-stdlib module: {node.module}"


def test_git_read_core_imports_are_bounded() -> None:
    """S1 of FTR-WFC-GIT-READ-MCP-SIDECAR: the Git read core imports only the
    standard library and ``execution_boundary`` (for the public system-view
    helper) -- no adapter, operator, persistence or provider module, and
    nothing for MCP or sockets, which belong to later slices."""

    path = PACKAGE_DIRECTORY / "git_read.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    internal: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            internal |= _import_targets(path, node)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            for name in names:
                top = name.split(".")[0]
                assert top in sys.stdlib_module_names, (
                    f"git_read.py imports non-stdlib module: {name}"
                )
                assert top not in {"socket", "asyncio", "http", "multiprocessing"}, name
    assert internal == {"workflow_coordinator.execution_boundary"}


SHARED_SIDECAR_TRANSPORT = (
    "bounded_text",
    "valid_text",
    "encode_line",
    "CallLog",
    "ChannelSocket",
    "bind_channel_socket",
    "FrameTooLong",
    "take_line",
    "Incoming",
    "decode_message",
    "response",
    "error_response",
    "StartLineError",
    "read_start_line",
    "RELAY_SOURCE",
    "write_relay",
    "relay_argv",
)


def _top_level_definitions(tree: ast.Module) -> dict[str, ast.AST]:
    definitions: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            definitions[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    definitions[target.id] = node
    return definitions


def _internal_imports(path: Path, tree: ast.Module) -> set[str]:
    """The package modules ``path`` imports; every other import must name the
    standard library."""

    internal: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            internal |= _import_targets(path, node)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            for name in names:
                assert name.split(".")[0] in sys.stdlib_module_names, f"{path.name} imports {name}"
    return internal


def test_shared_sidecar_transport_imports_are_bounded() -> None:
    """GM-S1 of FTR-WFC-MCP-SHARED-SIDECAR-REFACTORING: the module the MCP
    sidecars share holds their transport and MCP framing and imports the
    standard library alone -- not the Git read core, not the package
    version, and no adapter, operator or provider module -- so the
    extraction out of ``git_read_server.py`` stayed a move and the framing
    touches no capability (MD-15, CS-MD-7: no registry or plugin type
    either)."""

    path = PACKAGE_DIRECTORY / "mcp_sidecar_common.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    assert _internal_imports(path, tree) == set()
    defined = _top_level_definitions(tree)
    for name in SHARED_SIDECAR_TRANSPORT:
        names = {item.id for item in ast.walk(defined[name]) if isinstance(item, ast.Name)}
        assert not names & {"git_read", "VERSION"}, f"{name} uses the Git read core"


def test_git_read_server_imports_are_bounded() -> None:
    """S2 of FTR-WFC-GIT-READ-MCP-SIDECAR: the sidecar imports only the
    standard library, the Git read core, the package version and the shared
    sidecar transport -- no adapter, operator or provider module. Since GM-S1
    the transport and MCP framing live in ``mcp_sidecar_common.py``; the
    sidecar re-exports them under the names its callers know, and they are
    the very objects that module defines."""

    from workflow_coordinator import git_read_server, mcp_sidecar_common

    path = PACKAGE_DIRECTORY / "git_read_server.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    assert _internal_imports(path, tree) == {
        "workflow_coordinator.git_read",
        "workflow_coordinator.implementation_identity",
        "workflow_coordinator.mcp_sidecar_common",
    }
    defined = _top_level_definitions(tree)
    for name in SHARED_SIDECAR_TRANSPORT:
        assert name not in defined, f"{name} is defined again instead of re-exported"
        assert getattr(git_read_server, name) is getattr(mcp_sidecar_common, name)


MCP_BRIDGE_MODULES = (
    "workflow_coordinator.mcp_bridge",
    "workflow_coordinator.mcp_bridge_client",
)


#: The three modules the bridge is reachable from since GM-S4b, and nothing
#: else: the dispatch frame, which probes, registers, records and diagnoses,
#: and the two provider adapters, which hold the endpoint shape of a delivered
#: service. ``mcp_bridge_client`` stays reachable from the core alone.
MCP_BRIDGE_CONSUMERS = {
    "operator.py",
    "claude_adapter.py",
    "codex_adapter.py",
}


def test_mcp_bridge_imports_are_bounded_and_only_the_dispatch_half_reaches_it() -> None:
    """GM-S3 and GM-S4b of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION:
    the generic bridge and its client import the standard library, the shared
    sidecar mechanics, the package version and -- for the core -- the client,
    and nothing else: no adapter, operator, persistence or provider module,
    and no Git read or retrieval code, because the bridge is
    service-independent and knows no capability.

    GM-S3 was *inert*: nothing imported either module. GM-S4b makes exactly
    the dispatch half reach the core -- the dispatch frame and the two
    provider adapters, for the endpoint shape -- and nothing else; the client
    stays reachable from the core alone. A launch without a declared service
    still changes nothing (GM-R13), which the launch goldens pin.
    """

    client = PACKAGE_DIRECTORY / "mcp_bridge_client.py"
    core = PACKAGE_DIRECTORY / "mcp_bridge.py"
    client_tree = ast.parse(client.read_text(encoding="utf-8"), filename=str(client))
    core_tree = ast.parse(core.read_text(encoding="utf-8"), filename=str(core))
    assert _internal_imports(client, client_tree) == {"workflow_coordinator.mcp_sidecar_common"}
    assert _internal_imports(core, core_tree) == {
        "workflow_coordinator.implementation_identity",
        "workflow_coordinator.mcp_bridge_client",
        "workflow_coordinator.mcp_sidecar_common",
    }
    reaching: dict[str, set[str]] = {}
    for path in sorted(PACKAGE_DIRECTORY.rglob("*.py")):
        if path in (client, core):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            reached = _import_targets(path, node) & set(MCP_BRIDGE_MODULES)
            if reached:
                reaching.setdefault(path.relative_to(PACKAGE_DIRECTORY).as_posix(), set()).update(
                    reached
                )
    assert set(reaching) == MCP_BRIDGE_CONSUMERS
    for consumer, reached in reaching.items():
        assert reached == {"workflow_coordinator.mcp_bridge"}, consumer


def _assert_only_cli_imports(skill_module: str, cli_path: Path) -> None:
    """No module but ``cli_path`` imports ``skill_module``, and ``cli_path``
    does: once the skill module moves, its old name is imported by nothing,
    and the guard fails instead of passing with nothing checked."""

    importers: set[Path] = set()
    for path in sorted(PACKAGE_DIRECTORY.rglob("*.py")):
        if path.name == "skill.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            targets = _import_targets(path, node)
            if skill_module in targets:
                assert path == cli_path, (
                    f"{path} imports frontdoor.skill; only frontdoor/cli.py may"
                )
                importers.add(path)
    assert importers == {cli_path}, f"{cli_path} does not import {skill_module}"


def test_only_cli_imports_skill_module() -> None:
    """SI-10: no module but ``frontdoor/cli.py`` imports ``frontdoor/skill.py``,
    and ``frontdoor/cli.py`` does."""

    _assert_only_cli_imports(
        "workflow_coordinator.frontdoor.skill", PACKAGE_DIRECTORY / "frontdoor" / "cli.py"
    )


def test_only_cli_imports_skill_module_fails_once_nothing_imports_the_name() -> None:
    """The name a moved skill module leaves behind is imported by no module."""

    with pytest.raises(AssertionError, match="does not import"):
        _assert_only_cli_imports(
            "workflow_coordinator.frontdoor.moved_skill",
            PACKAGE_DIRECTORY / "frontdoor" / "cli.py",
        )


def test_a3_resource_identity_and_provenance_are_exact() -> None:
    contract = prompt.load_agent_operating_contract()
    assert prompt.__package__ == "workflow_coordinator"
    resource = importlib.resources.files(prompt.__package__) / prompt.RESOURCE
    data = resource.read_bytes()
    assert len(data) == 5916
    assert contract.provenance() == {
        **ACCEPTED_CONTRACT,
        "resource": "resources/agent_operating_contract_v7.txt",
    }
    assert data.decode("utf-8") == contract.text
    assert sorted(
        path.name
        for path in resource.parent.iterdir()
        if path.name.startswith("agent_operating_contract_v")
    ) == ["agent_operating_contract_v7.txt"]
