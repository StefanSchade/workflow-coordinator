"""Resource model and pure resolver (S1 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION).

Every path here is a literal that need not exist: the resolver reads no file
system, so nothing is created.
"""
from __future__ import annotations

import ast
import builtins
import dataclasses
import os
import subprocess
from pathlib import Path, PurePosixPath
from unittest.mock import patch

import pytest

from workflow_coordinator import resource_plan
from workflow_coordinator.codex_adapter import ENVIRONMENT_NAMES as CODEX_ENVIRONMENT_NAMES
from workflow_coordinator.execution_launcher import BoundaryGrant, direct_grant
from workflow_coordinator.resource_plan import (
    Access, EnvironmentPlan, Origin, Resource, ResourceClass, ResourcePlan, ResourcePlanError,
    canonical_path, compose_environment, resolve_resource_plan,
)

REPO = Path("/work/repo")
CHANNEL = Path("/state/provider-channel/INV-1")
AUTH = Path("/operator/auth.json")
TOOL = Path("/opt/tool/bin/tool")
PROVIDER = Path("/opt/provider/bin/provider")
PACKAGE = Path("/opt/provider/lib/node_modules/provider")
SCRATCH = Path("/scratch/tmp/wfc-claude-0123456789abcdef")
SHORT = "/tmp/wfc-claude-0123456789abcdef"
P = PurePosixPath

CLAUDE_DIRECT_ENV = EnvironmentPlan(
    passed_names=("PATH", "HOME", "USER", "LANG"),
    assigned=(("TMPDIR", SHORT), ("TMP", SHORT), ("TEMP", SHORT)),
)
CLAUDE_VIEW_ENV = EnvironmentPlan(
    passed_names=("PATH", "HOME", "USER", "LANG"),
    assigned=(("TMPDIR", "/tmp/s"), ("TMP", "/tmp/s"), ("TEMP", "/tmp/s")),
)
# Since S3 (D5) Codex's environment is composed like Claude's.
CODEX_ENV = compose_environment(
    adapter="codex_cli", mode="bubblewrap", launch_environment={},
    declared_names=CODEX_ENVIRONMENT_NAMES, scratch="/tmp/s",
).plan


def _bubblewrap(**overrides) -> BoundaryGrant:
    fields = dict(
        mode="bubblewrap", repository=REPO, writable_repository_paths=("src", "README.md"),
        creatable_repository_paths=("docs/new.adoc",), readable_host_paths=(AUTH,),
        provider_executable_automatic_paths=(PACKAGE, PROVIDER), provider_channel=CHANNEL,
    )
    fields.update(overrides)
    return BoundaryGrant(**fields)


def _direct(**overrides) -> BoundaryGrant:
    fields = dict(mode="direct", repository=REPO, readable_host_paths=(AUTH,))
    fields.update(overrides)
    return BoundaryGrant(**fields)


def _resource(resource_class, path, access, origin, destination=None) -> Resource:
    return Resource(resource_class, None if path is None else P(path), access, origin,
                    None if destination is None else P(destination))


# -- the four adapter/mode combinations ---------------------------------------

def test_claude_direct_plan():
    plan = resolve_resource_plan(adapter="claude_cli", grant=_direct(), environment=CLAUDE_DIRECT_ENV,
                                 work_area=SCRATCH)
    assert plan == ResourcePlan("claude_cli", "direct", (
        _resource(ResourceClass.REPOSITORY, REPO, Access.WRITABLE, Origin.COORDINATOR),
        _resource(ResourceClass.WORK_AREA, SCRATCH, Access.WRITABLE, Origin.ADAPTER),
        _resource(ResourceClass.CREDENTIAL, AUTH, Access.READ_ONLY, Origin.OPERATOR),
    ), CLAUDE_DIRECT_ENV, None)


def test_claude_bubblewrap_plan_takes_the_work_area_from_the_grant_or_the_adapter():
    expected = ResourcePlan("claude_cli", "bubblewrap", (
        _resource(ResourceClass.SYSTEM_VIEW, None, Access.READ_ONLY, Origin.COORDINATOR),
        _resource(ResourceClass.REPOSITORY, REPO, Access.READ_ONLY, Origin.COORDINATOR),
        _resource(ResourceClass.SCOPE_GRANT, REPO / "README.md", Access.WRITABLE, Origin.COMMISSION),
        _resource(ResourceClass.SCOPE_GRANT, REPO / "src", Access.WRITABLE, Origin.COMMISSION),
        _resource(ResourceClass.CREATION_GRANT, REPO / "docs/new.adoc", Access.WRITABLE, Origin.COMMISSION),
        _resource(ResourceClass.PRIVATE_TMP, None, Access.WRITABLE, Origin.COORDINATOR, "/tmp"),
        _resource(ResourceClass.PROVIDER_CHANNEL, CHANNEL, Access.READ_ONLY, Origin.COORDINATOR),
        _resource(ResourceClass.PROVIDER_EXECUTABLE, PROVIDER, Access.READ_ONLY, Origin.COORDINATOR),
        _resource(ResourceClass.PROVIDER_EXECUTABLE, PACKAGE, Access.READ_ONLY, Origin.COORDINATOR),
        _resource(ResourceClass.WORK_AREA, SCRATCH, Access.WRITABLE, Origin.ADAPTER, "/tmp/s"),
        _resource(ResourceClass.CREDENTIAL, AUTH, Access.READ_ONLY, Origin.OPERATOR),
    ), CLAUDE_VIEW_ENV, 256 * 1024 * 1024)
    from_adapter = resolve_resource_plan(
        adapter="claude_cli", grant=_bubblewrap(), environment=CLAUDE_VIEW_ENV, work_area=SCRATCH)
    from_grant = resolve_resource_plan(
        adapter="claude_cli", grant=_bubblewrap(external_scratch=SCRATCH), environment=CLAUDE_VIEW_ENV)
    both = resolve_resource_plan(
        adapter="claude_cli", grant=_bubblewrap(external_scratch=SCRATCH), environment=CLAUDE_VIEW_ENV,
        work_area=SCRATCH)
    assert from_adapter == from_grant == both == expected


def test_codex_direct_plan():
    plan = resolve_resource_plan(adapter="codex_cli", grant=_direct(provider_channel_writable=True),
                                 environment=CODEX_ENV)
    assert plan == ResourcePlan("codex_cli", "direct", (
        _resource(ResourceClass.REPOSITORY, REPO, Access.WRITABLE, Origin.COORDINATOR),
        _resource(ResourceClass.CREDENTIAL, AUTH, Access.READ_ONLY, Origin.OPERATOR),
    ), CODEX_ENV, None)


def test_codex_bubblewrap_plan():
    plan = resolve_resource_plan(
        adapter="codex_cli", grant=_bubblewrap(provider_channel_writable=True, provider_executable_paths=(TOOL,)),
        environment=CODEX_ENV)
    assert plan.adapter == "codex_cli" and plan.mode == "bubblewrap" and plan.environment == CODEX_ENV
    assert plan.of_class(ResourceClass.PROVIDER_CHANNEL) == (
        _resource(ResourceClass.PROVIDER_CHANNEL, CHANNEL, Access.WRITABLE, Origin.COORDINATOR),)
    assert plan.of_class(ResourceClass.PROVIDER_EXECUTABLE) == (
        _resource(ResourceClass.PROVIDER_EXECUTABLE, PROVIDER, Access.READ_ONLY, Origin.COORDINATOR),
        _resource(ResourceClass.PROVIDER_EXECUTABLE, PACKAGE, Access.READ_ONLY, Origin.COORDINATOR),
        _resource(ResourceClass.PROVIDER_EXECUTABLE, TOOL, Access.READ_ONLY, Origin.OPERATOR),
    )
    assert plan.of_class(ResourceClass.WORK_AREA) == ()
    assert plan.tmp_size_bytes == 256 * 1024 * 1024


def test_an_explicit_entry_also_derived_automatically_is_one_operator_resource():
    plan = resolve_resource_plan(
        adapter="codex_cli", grant=_bubblewrap(provider_executable_paths=(PROVIDER,)), environment=CODEX_ENV)
    assert [(item.path, item.origin) for item in plan.of_class(ResourceClass.PROVIDER_EXECUTABLE)] == [
        (P(PROVIDER), Origin.OPERATOR), (P(PACKAGE), Origin.COORDINATOR)]


# -- the empty declaration and the credential class ---------------------------

def test_the_empty_declaration_plan_names_only_what_every_launch_has():
    direct = resolve_resource_plan(adapter="codex_cli", grant=direct_grant(REPO), environment=EnvironmentPlan())
    assert direct.resources == (_resource(ResourceClass.REPOSITORY, REPO, Access.WRITABLE, Origin.COORDINATOR),)
    view = resolve_resource_plan(
        adapter="codex_cli", grant=BoundaryGrant(mode="bubblewrap", repository=REPO), environment=EnvironmentPlan())
    assert [item.resource_class for item in view.resources] == [
        ResourceClass.SYSTEM_VIEW, ResourceClass.REPOSITORY, ResourceClass.PRIVATE_TMP]
    for plan in (direct, view):
        assert plan.environment == EnvironmentPlan()
        for development in (ResourceClass.TOOLCHAIN, ResourceClass.DEPENDENCY_STORE, ResourceClass.PROVIDER_STATE):
            assert plan.of_class(development) == ()


@pytest.mark.parametrize("grant", [_direct(), _bubblewrap()])
def test_the_authentication_path_is_a_read_only_credential_never_a_development_resource(grant):
    plan = resolve_resource_plan(adapter="claude_cli", grant=grant, environment=CLAUDE_VIEW_ENV)
    assert plan.of_class(ResourceClass.CREDENTIAL) == (
        _resource(ResourceClass.CREDENTIAL, AUTH, Access.READ_ONLY, Origin.OPERATOR),)
    assert all(item.path != P(AUTH) for item in plan.resources if item.resource_class is not ResourceClass.CREDENTIAL)


def test_the_plan_never_holds_a_launch_environment_value(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PROVIDER_API_KEY", "secret-value-never-in-a-plan")
    environment = EnvironmentPlan(passed_names=("PATH", "PROVIDER_API_KEY"))
    plan = resolve_resource_plan(adapter="claude_cli", grant=_bubblewrap(), environment=environment)
    assert "secret-value-never-in-a-plan" not in repr(plan)
    assert plan.environment.passed_names == ("PATH", "PROVIDER_API_KEY")


# -- determinism, ordering, immutability, purity ------------------------------

def test_same_inputs_same_plan_and_input_order_does_not_matter():
    first = resolve_resource_plan(adapter="claude_cli", grant=_bubblewrap(), environment=CLAUDE_VIEW_ENV,
                                  work_area=SCRATCH)
    again = resolve_resource_plan(adapter="claude_cli", grant=_bubblewrap(), environment=CLAUDE_VIEW_ENV,
                                  work_area=SCRATCH)
    permuted = resolve_resource_plan(
        adapter="claude_cli",
        grant=_bubblewrap(writable_repository_paths=("README.md", "src"),
                          provider_executable_automatic_paths=(PROVIDER, PACKAGE)),
        environment=CLAUDE_VIEW_ENV, work_area=Path(str(SCRATCH)))
    assert first == again == permuted
    assert hash(first.resources) == hash(permuted.resources)
    order = list(ResourceClass)
    assert [order.index(item.resource_class) for item in first.resources] == sorted(
        order.index(item.resource_class) for item in first.resources)


def test_plan_values_are_immutable():
    plan = resolve_resource_plan(adapter="claude_cli", grant=_bubblewrap(), environment=CLAUDE_VIEW_ENV)
    for value, field in ((plan, "mode"), (plan.resources[0], "access"), (plan.environment, "passed_names")):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(value, field, None)
    assert isinstance(plan.resources, tuple) and isinstance(plan.environment.assigned, tuple)


def test_the_resolver_reads_no_environment_file_system_or_process(monkeypatch: pytest.MonkeyPatch):
    expected = resolve_resource_plan(adapter="claude_cli", grant=_bubblewrap(), environment=CLAUDE_VIEW_ENV,
                                     work_area=SCRATCH)

    def refuse(*args, **kwargs):
        raise AssertionError("the resolver performed an effect")

    for name in list(os.environ):
        monkeypatch.delenv(name)
    with patch.object(builtins, "open", refuse), patch.object(os, "stat", refuse), \
            patch.object(os, "lstat", refuse), patch.object(os, "scandir", refuse), \
            patch.object(os, "readlink", refuse), patch.object(os, "getenv", refuse), \
            patch.object(subprocess, "Popen", refuse):
        plan = resolve_resource_plan(adapter="claude_cli", grant=_bubblewrap(), environment=CLAUDE_VIEW_ENV,
                                     work_area=SCRATCH)
    assert plan == expected


def test_the_module_imports_no_effect_module_directly():
    tree = ast.parse(Path(resource_plan.__file__).read_text(encoding="utf-8"))
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                for alias in node.names}
    imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree)
                 if isinstance(node, ast.ImportFrom) and node.level == 0}
    assert not imported & {"os", "subprocess", "shutil", "tempfile", "socket"}


# -- refusals -----------------------------------------------------------------

@pytest.mark.parametrize("kwargs, message", [
    ({"adapter": "gemini_cli"}, "unknown adapter kind"),
    ({"grant": object()}, "not a BoundaryGrant"),
    ({"environment": {"PATH": "/usr/bin"}}, "not an EnvironmentPlan"),
    ({"grant": BoundaryGrant(mode="chroot", repository=REPO)}, "unrecognised boundary mode"),
    ({"grant": _bubblewrap(writable_host_paths=(Path("/elsewhere"),))}, "writable_host_paths"),
    ({"grant": _bubblewrap(repository=Path("work/repo"))}, "repository must be an absolute path"),
    ({"grant": _bubblewrap(repository=Path("/work/../repo"))}, "repository is not a canonical path"),
    ({"grant": _bubblewrap(writable_repository_paths=("/abs",))}, "writable scope entry"),
    ({"grant": _bubblewrap(writable_repository_paths=("src/../..",))}, "not a canonical path"),
    ({"grant": _bubblewrap(writable_repository_paths=("",))}, "writable scope entry"),
    ({"grant": _bubblewrap(writable_repository_paths=["src"])}, "writable scope must be a tuple"),
    ({"grant": _bubblewrap(creatable_repository_paths=("./new.adoc",))}, "not a canonical path"),
    ({"grant": _bubblewrap(readable_host_paths=(Path("auth.json"),))}, "authentication path must be an absolute path"),
    ({"grant": _bubblewrap(provider_executable_paths=(Path("/opt/tool/../x"),))}, "not a canonical path"),
    ({"grant": _bubblewrap(provider_executable_paths=(TOOL, TOOL))}, "provider_executable path named twice"),
    ({"grant": _bubblewrap(provider_channel="channel")}, "provider channel must be an absolute path"),
    ({"grant": _bubblewrap(provider_channel=42)}, "provider channel is not a path"),
    ({"grant": _bubblewrap(tmp_size_bytes=0)}, "tmp_size_bytes"),
    ({"grant": _bubblewrap(tmp_size_bytes=True)}, "tmp_size_bytes"),
    ({"work_area": Path("scratch")}, "work area must be an absolute path"),
    ({"grant": _bubblewrap(external_scratch=Path("/other")), "work_area": SCRATCH}, "differ"),
    ({"grant": _direct(writable_repository_paths=("src",))}, "carries writable scope"),
    ({"grant": _direct(creatable_repository_paths=("new.adoc",))}, "carries creation grants"),
    ({"grant": _direct(provider_channel=CHANNEL)}, "carries provider channel"),
    ({"grant": _direct(provider_executable_automatic_paths=(PROVIDER,))}, "carries provider executables"),
    ({"environment": EnvironmentPlan(assigned=(("TOKEN_FILE", str(AUTH)),))}, "names the credential path"),
    ({"environment": EnvironmentPlan(assigned=(("CONFIG", "/operator"),))}, "names the credential path"),
])
def test_inadmissible_input_is_a_named_refusal(kwargs, message):
    arguments = {"adapter": "claude_cli", "grant": _bubblewrap(), "environment": CLAUDE_VIEW_ENV, **kwargs}
    with pytest.raises(ResourcePlanError, match=message):
        resolve_resource_plan(**arguments)


@pytest.mark.parametrize("value, message", [
    ("relative/path", "absolute"),
    ("/a/../b", "canonical"),
    ("/a/./b", "canonical"),
    ("/a//b", "canonical"),
    ("//a", "canonical"),
    ("/a/b/", "canonical"),
    ("/a/\0", "canonical"),
    (b"/bytes", "not a path"),
    (None, "not a path"),
])
def test_canonical_path_refuses_by_name(value, message):
    with pytest.raises(ResourcePlanError, match=message):
        canonical_path(value, what="probe")


def test_canonical_path_accepts_root_and_path_objects():
    assert canonical_path("/", what="probe") == P("/")
    assert canonical_path(Path("/a/b"), what="probe") == P("/a/b")


@pytest.mark.parametrize("arguments, message", [
    ((ResourceClass.DEVELOPMENT_ENVIRONMENT, P("/a"), Access.READ_ONLY, Origin.COORDINATOR),
     "carried by ResourcePlan.environment"),
    ((ResourceClass.CREDENTIAL, P("/a"), Access.WRITABLE, Origin.OPERATOR), "credential resource is read-only"),
    ((ResourceClass.TOOLCHAIN, P("/a"), Access.WRITABLE, Origin.OPERATOR), "toolchain resource is read-only"),
    ((ResourceClass.DEPENDENCY_STORE, P("/a"), Access.WRITABLE, Origin.OPERATOR), "is read-only"),
    ((ResourceClass.WORK_AREA, P("/a"), Access.READ_ONLY, Origin.COORDINATOR), "work_area resource is writable"),
    ((ResourceClass.PROVIDER_STATE, P("/a"), Access.READ_ONLY, Origin.ADAPTER), "is writable"),
    ((ResourceClass.TOOLCHAIN, None, Access.READ_ONLY, Origin.OPERATOR), "requires a host path"),
    ((ResourceClass.TOOLCHAIN, P("a"), Access.READ_ONLY, Origin.OPERATOR), "must be an absolute path"),
    ((ResourceClass.WORK_AREA, P("/a"), Access.WRITABLE, Origin.ADAPTER, P("tmp/s")), "destination"),
    (("toolchain", P("/a"), Access.READ_ONLY, Origin.OPERATOR), "unknown resource class"),
    ((ResourceClass.TOOLCHAIN, P("/a"), "read-only", Origin.OPERATOR), "unknown resource access"),
    ((ResourceClass.TOOLCHAIN, P("/a"), Access.READ_ONLY, "operator"), "unknown resource origin"),
])
def test_the_resource_model_refuses_what_the_vocabulary_forbids(arguments, message):
    with pytest.raises(ResourcePlanError, match=message):
        Resource(*arguments)


def test_the_resource_model_canonicalizes_path_objects():
    assert Resource(ResourceClass.TOOLCHAIN, Path("/opt/rust"), Access.READ_ONLY, Origin.OPERATOR).path == P("/opt/rust")


@pytest.mark.parametrize("kwargs, message", [
    ({"passed_names": ("PATH", "PATH")}, "more than once: PATH"),
    ({"passed_names": ("TMPDIR",), "assigned": (("TMPDIR", "/tmp/s"),)}, "more than once: TMPDIR"),
    ({"passed_names": ("BAD-NAME",)}, "invalid environment name"),
    ({"passed_names": ("X=1",)}, "invalid environment name"),
    ({"assigned": (("", "/tmp/s"),)}, "invalid environment name"),
    ({"assigned": (("TMPDIR",),)}, "invalid environment assignment"),
    ({"assigned": (("TMPDIR", 5),)}, "invalid environment assignment"),
    ({"assigned": (("TMPDIR", "/tmp\0"),)}, "invalid environment assignment"),
    ({"passed_names": ["PATH"]}, "must be tuples"),
    ({"inherits_launch_environment": True, "passed_names": ("PATH",)}, "contradicts"),
    ({"inherits_launch_environment": "yes"}, "boolean"),
])
def test_the_environment_model_refuses_by_name(kwargs, message):
    with pytest.raises(ResourcePlanError, match=message):
        EnvironmentPlan(**kwargs)
