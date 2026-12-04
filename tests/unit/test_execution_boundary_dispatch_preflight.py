"""Dispatch-level preflight: no silent fallback when the boundary cannot be
established (N14). This exercises ``operator.run_serial_hops``'s own
``adapter is None`` production path -- the real grant derivation and
preflight checks -- without needing a real `bwrap` run: an unestablishable
boundary is refused before any provider process starts, which is exactly
the property this case proves, and is reachable deterministically wherever
this suite runs.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

import pytest

from workflow_coordinator.model import (
    DurableArtifact,
    ExecutionBinding,
    RepositoryPolicy,
    RunExecutionConfiguration,
    WorkflowRole,
    WorkItem,
    new_run,
)
from workflow_coordinator.operator import (
    OperatorPreflightError, _automatic_provider_executable_candidate, _boundary_authentication_path,
    _boundary_provider_executable_paths, run_serial_hops,
)
from workflow_coordinator.prompt import load_agent_operating_contract
from workflow_coordinator.slice4 import register_checkout
from tests.support import phase, profile, route


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), check=True, text=True, capture_output=True,
    ).stdout.strip()


def _repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repo"
    repository.mkdir()
    subprocess.run(("git", "init", str(repository)), check=True, capture_output=True)
    _git(repository, "config", "user.email", "fixture@example.invalid")
    _git(repository, "config", "user.name", "Fixture")
    (repository / "src").mkdir()
    (repository / "src" / "a.txt").write_text("before\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: baseline")
    return repository


def _bubblewrap_configuration() -> RunExecutionConfiguration:
    return _bubblewrap_configuration_for("codex_cli")


def _bubblewrap_configuration_for(adapter: str) -> RunExecutionConfiguration:
    return RunExecutionConfiguration(
        schema_version=1,
        bindings=MappingProxyType({WorkflowRole.WORKER: ExecutionBinding(adapter, "fixture-model", "high")}),
        boundary="bubblewrap",
    )


def _direct_configuration() -> RunExecutionConfiguration:
    return RunExecutionConfiguration(
        schema_version=1,
        bindings=MappingProxyType({WorkflowRole.WORKER: ExecutionBinding("codex_cli", "fixture-model", "high")}),
        boundary="direct",
    )


def _new_run(repository: Path, workflow, baseline: str):
    return new_run(
        WorkItem(
            2, "WI-BOUNDARY", "fixture", "profile.yml", "repo", ("src",), "work", 1,
            {WorkflowRole.WORKER: "fixture worker"},
        ),
        workflow,
        RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("src",), 5, ("edit", "commit"), {}),
        run_id="RUN-BOUNDARY",
        baseline_head=baseline,
        boundary="bubblewrap",
    )


def test_new_run_rejects_an_unrecognised_boundary_mode(tmp_path):
    repository = _repository(tmp_path)
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=("src",))})
    with pytest.raises(ValueError, match="unrecognised boundary mode"):
        new_run(
            WorkItem(
                2, "WI-BOUNDARY", "fixture", "profile.yml", "repo", ("src",), "work", 1,
                {WorkflowRole.WORKER: "fixture worker"},
            ),
            workflow,
            RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("src",), 5, ("edit", "commit"), {}),
            run_id="RUN-BOUNDARY-BAD",
            baseline_head=baseline,
            boundary="other",
        )


def test_unestablishable_boundary_refuses_before_any_provider_process_starts(tmp_path, monkeypatch):
    repository = _repository(tmp_path)
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=("src",))})
    run = _new_run(repository, workflow, baseline)
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    from workflow_coordinator import operator as operator_module
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: None)

    with pytest.raises(OperatorPreflightError, match="bwrap"):
        run_serial_hops(
            run, workflow, repository, {},
            state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), task_payload="task",
            governing={}, personas={WorkflowRole.WORKER: "fixture worker"}, timeout_seconds=1,
            executable="fake-codex-never-reached",
            execution_configuration=_bubblewrap_configuration(),
        )
    assert not (state / "checkouts" / association.checkout_id / "dispatch.json").exists()
    assert (repository / "src" / "a.txt").read_text() == "before\n"


def test_boundary_selected_without_channel_or_authentication_refuses_before_dispatch(tmp_path, monkeypatch):
    """Even when `bwrap` itself resolves, an incomplete operator-side
    prerequisite (here: no configured authentication location) is a named
    not-started refusal, never a silent fallback to direct dispatch."""
    repository = _repository(tmp_path)
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=("src",))})
    run = _new_run(repository, workflow, baseline)
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    from workflow_coordinator import operator as operator_module
    monkeypatch.delenv("WFC_BOUNDARY_AUTHENTICATION_PATH", raising=False)
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: "/usr/bin/bwrap" if name == "bwrap" else None)
    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )

    with pytest.raises(OperatorPreflightError, match="authentication"):
        run_serial_hops(
            run, workflow, repository, {},
            state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), task_payload="task",
            governing={}, personas={WorkflowRole.WORKER: "fixture worker"}, timeout_seconds=1,
            executable="fake-codex-never-reached",
            execution_configuration=_bubblewrap_configuration(),
        )
    assert not (state / "checkouts" / association.checkout_id / "dispatch.json").exists()


def test_failing_system_view_probe_is_a_named_refusal_that_does_not_guess_its_cause(tmp_path, monkeypatch):
    """BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE, defect C: the
    per-Hop preflight runs the shared system-view probe and, when it fails,
    reports bwrap's own diagnostic instead of claiming that no unprivileged
    user namespace could be created (the consumer's probe failed because its
    view had no `/bin/true`)."""
    repository = _repository(tmp_path)
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=("src",))})
    run = _new_run(repository, workflow, baseline)
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    from workflow_coordinator import operator as operator_module
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: "/usr/bin/bwrap" if name == "bwrap" else None)
    probed = []

    def failing_probe(binary, **kwargs):
        probed.append(binary)
        return subprocess.CompletedProcess([binary], 1, b"", b"bwrap: execvp /bin/true: No such file or directory\n")

    monkeypatch.setattr(operator_module.execution_boundary, "probe_system_view", failing_probe)
    with pytest.raises(OperatorPreflightError) as raised:
        run_serial_hops(
            run, workflow, repository, {},
            state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), task_payload="task",
            governing={}, personas={WorkflowRole.WORKER: "fixture worker"}, timeout_seconds=1,
            executable="fake-codex-never-reached",
            execution_configuration=_bubblewrap_configuration(),
        )
    message = str(raised.value)
    assert ("the bwrap preflight probe could not start /bin/true in the generated system view "
            "(bwrap exit 1): bwrap: execvp /bin/true: No such file or directory") in message
    assert "user namespace" not in message
    assert probed == ["/usr/bin/bwrap"]
    assert not (state / "checkouts" / association.checkout_id / "dispatch.json").exists()


@pytest.mark.parametrize("adapter_name", ("codex_cli", "claude_cli"), ids=("codex", "claude"))
def test_worker_scope_naming_an_absent_file_is_a_creation_grant_not_a_refusal(
    tmp_path, monkeypatch, adapter_name,
):
    """Changed deliberately with FTR-WFC-EXECUTION-BOUNDARY-FILE-SCOPE-CREATION
    (was ``..._is_refused_by_name_before_any_provider_process_starts``, the
    interim F5 refusal): a worker-phase ``authorized_scope`` naming
    not-yet-existing files, including one below missing directories, is no
    longer refused at grant derivation on either adapter. The run stops only
    at the next, unrelated preflight check (`bwrap` mocked absent), so
    nothing is dispatched; and grant derivation still creates nothing in the
    repository -- no placeholder file, no pre-created directory."""
    repository = _repository(tmp_path)
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"work": replace(
        phase({"done": route("complete")}), authorized_scope=("src", "new-file.txt", "docs/records/new.adoc"),
    )})
    run = _new_run(repository, workflow, baseline)
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    from workflow_coordinator import operator as operator_module
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: None)

    with pytest.raises(OperatorPreflightError, match="'bwrap' does not resolve") as raised:
        run_serial_hops(
            run, workflow, repository, {},
            state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), task_payload="task",
            governing={}, personas={WorkflowRole.WORKER: "fixture worker"}, timeout_seconds=1,
            executable="fake-provider-never-reached",
            execution_configuration=_bubblewrap_configuration_for(adapter_name),
        )
    assert "writable scope could not be established" not in str(raised.value)
    run_root = state / "checkouts" / association.checkout_id
    assert not (run_root / "dispatch.json").exists()
    assert sorted(p.name for p in repository.glob("*") if p.name != ".git") == ["src"]


@pytest.mark.parametrize("adapter_name", ("codex_cli", "claude_cli"), ids=("codex", "claude"))
@pytest.mark.parametrize("constellation", ("symlink", "below-a-file", "absent-holding-entries"))
def test_worker_scope_with_an_unsupported_constellation_is_refused_by_name_before_any_provider_process_starts(
    tmp_path, monkeypatch, adapter_name, constellation,
):
    """The fail-closed refusal that remains after file-scope creation: an
    entry through a symlink, below an existing file, or absent while other
    entries lie below it is a named preflight refusal on both adapters,
    reached before the `bwrap`-probing checks in ``_preflight_boundary`` even
    run. Nothing is created in the repository, and the per-invocation
    provider channel directory is never created either, since grant
    derivation is wrapped ahead of that creation."""
    repository = _repository(tmp_path)
    (repository / "linked").symlink_to(repository / "src", target_is_directory=True)
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: add a symlink")
    baseline = _git(repository, "rev-parse", "HEAD")
    entry, scope = {
        "symlink": ("linked/new.txt", ("linked/new.txt",)),
        "below-a-file": ("src/a.txt/new.txt", ("src/a.txt/new.txt",)),
        "absent-holding-entries": ("gen", ("gen", "gen/x.txt")),
    }[constellation]
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=scope)})
    run = _new_run(repository, workflow, baseline)
    state = tmp_path / "state"
    association = register_checkout(state, repository)
    monkeypatch.delenv("WFC_BOUNDARY_AUTHENTICATION_PATH", raising=False)

    with pytest.raises(OperatorPreflightError, match=f"writable scope could not be established.*'{entry}'"):
        run_serial_hops(
            run, workflow, repository, {},
            state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), task_payload="task",
            governing={}, personas={WorkflowRole.WORKER: "fixture worker"}, timeout_seconds=1,
            executable="fake-provider-never-reached",
            execution_configuration=_bubblewrap_configuration_for(adapter_name),
        )
    run_root = state / "checkouts" / association.checkout_id
    assert not (run_root / "dispatch.json").exists()
    assert sorted(p.name for p in repository.glob("*") if p.name != ".git") == ["linked", "src"]
    assert sorted(p.name for p in (repository / "src").iterdir()) == ["a.txt"]
    channel_root = run_root / "provider-channel"
    assert not channel_root.exists() or not any(channel_root.iterdir())


def test_worker_scope_naming_an_existing_file_is_unaffected_by_the_f5_refusal(tmp_path, monkeypatch):
    """The companion positive: an authorized entry that already exists is
    never subject to the absent-entry refusal, regardless of boundary
    selection -- the F5 rule fires only for a target that does not exist."""
    repository = _repository(tmp_path)
    (repository / "src" / "existing.txt").write_text("already here\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: add existing file")
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"work": replace(
        phase({"done": route("complete")}), authorized_scope=("src/existing.txt",),
    )})
    run = _new_run(repository, workflow, baseline)
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    from workflow_coordinator import operator as operator_module
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: None)

    # The scope resolves without a refusal; the run still stops at the
    # (mocked-absent) `bwrap` executable check, which is a different, later
    # preflight failure and proves the F5 path was not taken.
    with pytest.raises(OperatorPreflightError, match="bwrap"):
        run_serial_hops(
            run, workflow, repository, {},
            state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), task_payload="task",
            governing={}, personas={WorkflowRole.WORKER: "fixture worker"}, timeout_seconds=1,
            executable="fake-provider-never-reached",
            execution_configuration=_bubblewrap_configuration(),
        )


@pytest.mark.parametrize(
    ("run_boundary", "resumed_configuration"),
    (
        ("bubblewrap", _direct_configuration),
        ("direct", _bubblewrap_configuration),
    ),
    ids=("bubblewrap-run-resumed-direct", "direct-run-resumed-bubblewrap"),
)
def test_resumed_hop_with_boundary_mode_mismatch_refuses_before_any_provider_process_starts(
    tmp_path, run_boundary, resumed_configuration
):
    """A resumed Hop must refuse by name when the boundary mode its
    invocation resolved differs from the mode the Run was created with
    (decomposition step 4, invariants table (f)): the boundary is a
    Run-wide identity property, never something a later Hop can silently
    change. Exercised in both mismatch directions; the check in
    ``run_serial_hops`` fires before ``checkout_state_root`` or any provider
    process is reached, so no `bwrap`/`shutil.which` mocking is needed here."""
    repository = _repository(tmp_path)
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"work": replace(phase({"done": route("complete")}), authorized_scope=("src",))})
    run = new_run(
        WorkItem(
            2, "WI-BOUNDARY", "fixture", "profile.yml", "repo", ("src",), "work", 1,
            {WorkflowRole.WORKER: "fixture worker"},
        ),
        workflow,
        RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("src",), 5, ("edit", "commit"), {}),
        run_id="RUN-BOUNDARY-MISMATCH",
        baseline_head=baseline,
        boundary=run_boundary,
    )
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    with pytest.raises(OperatorPreflightError, match="boundary mode mismatch"):
        run_serial_hops(
            run, workflow, repository, {},
            state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), task_payload="task",
            governing={}, personas={WorkflowRole.WORKER: "fixture worker"}, timeout_seconds=1,
            executable="fake-codex-never-reached",
            execution_configuration=resumed_configuration(),
        )
    assert not (state / "checkouts" / association.checkout_id / "dispatch.json").exists()
    assert (repository / "src" / "a.txt").read_text() == "before\n"


def test_boundary_authentication_path_reads_only_the_coordinator_process_environment(monkeypatch):
    """F3, channel 1 of 1 this function could ever read from: it takes no
    argument at all and the Coordinator process reads ``os.environ``
    exactly once per call. Unset means refused (``None``); set means that
    exact value, with nothing else (no file, no repository, no Commission
    content) ever consulted."""
    monkeypatch.delenv("WFC_BOUNDARY_AUTHENTICATION_PATH", raising=False)
    assert _boundary_authentication_path() is None
    monkeypatch.setenv("WFC_BOUNDARY_AUTHENTICATION_PATH", "/some/operator/chosen/path")
    assert _boundary_authentication_path() == Path("/some/operator/chosen/path")


def test_boundary_authentication_path_is_unaffected_by_repository_or_channel_content(tmp_path, monkeypatch):
    """F3, the repository/channel/task-content channels traced and closed:
    a file in the repository, a file inside what would be the provider
    channel, and a value embedded in Commission task text, all named or
    shaped exactly like the environment variable this function reads, must
    have no effect -- the function never opens a file and is never handed
    the repository, the channel path or the task payload."""
    monkeypatch.delenv("WFC_BOUNDARY_AUTHENTICATION_PATH", raising=False)
    repository = tmp_path / "repo"
    repository.mkdir()
    (repository / "WFC_BOUNDARY_AUTHENTICATION_PATH").write_text("/etc/shadow")
    (repository / ".env").write_text("WFC_BOUNDARY_AUTHENTICATION_PATH=/etc/shadow\n")
    channel = tmp_path / "provider-channel" / "INV-1"
    channel.mkdir(parents=True)
    (channel / "WFC_BOUNDARY_AUTHENTICATION_PATH").write_text("/etc/shadow")
    task_payload = "WFC_BOUNDARY_AUTHENTICATION_PATH=/etc/shadow\nexport WFC_BOUNDARY_AUTHENTICATION_PATH=/etc/shadow\n"
    assert task_payload  # the string exists only to document the attempted channel; never passed below
    assert _boundary_authentication_path() is None


def test_boundary_authentication_path_cannot_be_set_by_a_child_processs_own_environment(tmp_path):
    """F3, the process-model channel: a child process (standing in for a
    dispatched provider) setting this variable in *its own* environment,
    including via `export` in a subshell, has no way to write back into the
    Coordinator's process; a parent's environment is never writable by a
    child on any POSIX system, so this channel is closed structurally, not
    by any check this module could fail to apply. Demonstrated directly
    rather than merely asserted."""
    before = os.environ.get("WFC_BOUNDARY_AUTHENTICATION_PATH")
    try:
        os.environ.pop("WFC_BOUNDARY_AUTHENTICATION_PATH", None)
        subprocess.run(
            ["/bin/sh", "-c", "export WFC_BOUNDARY_AUTHENTICATION_PATH=/etc/shadow; true"],
            check=True,
        )
        assert _boundary_authentication_path() is None
    finally:
        if before is None:
            os.environ.pop("WFC_BOUNDARY_AUTHENTICATION_PATH", None)
        else:
            os.environ["WFC_BOUNDARY_AUTHENTICATION_PATH"] = before


# -- WI-WFC-PROVIDER-BOUNDARY-003: the fourth designated mount kind --------

def test_boundary_provider_executable_paths_reads_only_the_coordinator_process_environment(monkeypatch):
    monkeypatch.delenv("WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS", raising=False)
    assert _boundary_provider_executable_paths() == ()
    monkeypatch.setenv(
        "WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS",
        os.pathsep.join(["/opt/codex/bin/codex", "/opt/codex/lib/node_modules/codex-cli"]),
    )
    assert _boundary_provider_executable_paths() == (
        Path("/opt/codex/bin/codex"), Path("/opt/codex/lib/node_modules/codex-cli"),
    )


# -- WI-WFC-PROVIDER-BOUNDARY-004: narrow automatic derivation ---------------

def test_automatic_provider_executable_candidate_is_none_for_a_view_visible_executable(monkeypatch):
    from workflow_coordinator import operator as operator_module

    monkeypatch.setattr(operator_module.shutil, "which", lambda name: "/usr/bin/codex")
    assert _automatic_provider_executable_candidate("codex") is None


def test_automatic_provider_executable_candidate_is_none_for_an_unresolvable_executable(monkeypatch):
    from workflow_coordinator import operator as operator_module

    monkeypatch.setattr(operator_module.shutil, "which", lambda name: None)
    assert _automatic_provider_executable_candidate("codex") is None


def test_automatic_provider_executable_candidate_is_the_resolved_path_outside_the_view(monkeypatch, tmp_path):
    from workflow_coordinator import operator as operator_module

    install = tmp_path / "install" / "bin" / "codex"
    install.parent.mkdir(parents=True)
    install.write_text("data")
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: str(install))
    assert _automatic_provider_executable_candidate("codex") == install


def test_preflight_boundary_reuses_a_supplied_resolution_instead_of_resolving_again(
    tmp_path, monkeypatch,
):
    """Checked-to-executed identity (WI-WFC-PROVIDER-BOUNDARY-004's task):
    the production call site resolves `executable` exactly once per Hop and
    passes that resolution through; an update to the host's `PATH` between
    two independent `shutil.which` calls could otherwise check one
    executable identity while granting or dispatching another."""
    from workflow_coordinator import operator as operator_module

    repository = _repository(tmp_path)
    channel = tmp_path / "channel"
    channel.mkdir()
    auth = tmp_path / "auth"
    auth.write_text("token")
    entry = tmp_path / "install" / "bin" / "codex"
    entry.parent.mkdir(parents=True)
    entry.write_text("#!/bin/sh\n")
    entry.chmod(0o755)

    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )

    def poisoned_which(name):
        if name == "bwrap":
            return "/usr/bin/bwrap"
        raise AssertionError(f"shutil.which must not be called again for {name!r}")

    monkeypatch.setattr(operator_module.shutil, "which", poisoned_which)
    grant = operator_module.BoundaryGrant(
        mode="bubblewrap", repository=repository, provider_channel=channel,
        readable_host_paths=(auth,), provider_executable_automatic_paths=(entry,),
    )
    operator_module._preflight_boundary(grant, binding=None, executable="codex", resolved_executable=str(entry))


def test_preflight_boundary_passing_does_not_freeze_what_build_argv_later_binds_after_a_symlink_retarget(
    tmp_path, monkeypatch,
):
    """Closes the H009 broad-review coverage gap named for WI-WFC-PROVIDER-
    BOUNDARY-004 (no committed regression repointed a provider-executable
    symlink between validation and launch), at the seam this module's own
    single-resolution reuse test above stops short of: ``_preflight_boundary``
    passing on the entry's resolution at this Hop's start is not, and must
    not be read as, a pin on what the sandbox ultimately binds.
    ``execution_boundary.build_argv`` walks the entry's symlink chain fresh,
    immediately before dispatch, so a host-side repoint landing after
    preflight passed is re-checked rather than assumed -- the only thing
    ever bound is whatever the entry currently resolves to."""
    from workflow_coordinator import execution_boundary, execution_launcher, operator as operator_module

    repository = _repository(tmp_path)
    channel = tmp_path / "channel"
    channel.mkdir()
    auth = tmp_path / "auth"
    auth.write_text("token")
    first = tmp_path / "install" / "v1" / "codex"
    first.parent.mkdir(parents=True)
    first.write_text("#!/bin/sh\n")
    second = tmp_path / "install" / "v2" / "codex"
    second.parent.mkdir(parents=True)
    second.write_text("#!/bin/sh\n")
    entry = tmp_path / "install" / "bin" / "codex"
    entry.parent.mkdir(parents=True)
    entry.symlink_to(first)

    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )
    # `build_argv`'s own re-validation below re-resolves the already-
    # resolved `bwrap` binary it was given (`boundary.binary`), not just the
    # bare name, so the stub must answer both spellings.
    monkeypatch.setattr(
        operator_module.shutil, "which",
        lambda name: "/usr/bin/bwrap" if name in ("bwrap", "/usr/bin/bwrap") else None,
    )

    automatic = operator_module._automatic_candidate_from_resolved(str(entry))
    grant = execution_launcher.derive_boundary_grant(
        mode="bubblewrap", repository=repository, authorized_scope=(), provider_channel=channel,
        authentication_path=auth, automatic_provider_executable=automatic,
    )
    operator_module._preflight_boundary(grant, binding=None, executable="codex", resolved_executable=str(entry))

    # An automatic provider update landing between this Hop's own preflight
    # and its actual dispatch.
    entry.unlink()
    entry.symlink_to(second)

    validated = execution_launcher.validate_grant(grant)
    argv = execution_boundary.build_argv(validated, [str(entry)])
    bind_triples = [argv[i:i + 3] for i, token in enumerate(argv) if token == "--ro-bind"]
    assert ["--ro-bind", str(second), str(second)] in bind_triples
    assert str(first) not in argv


def test_preflight_boundary_passing_does_not_prevent_build_argv_from_refusing_a_bad_retarget(
    tmp_path, monkeypatch,
):
    """The fail-closed half of the same property: a retarget that lands
    somewhere `execution_boundary.validate` has always refused (here, inside
    the repository) is refused at dispatch exactly as if the operator had
    named it directly -- preflight's earlier pass on the original target
    carries no weight, so nothing unchecked is ever bound or executed."""
    from workflow_coordinator import execution_boundary, execution_launcher, operator as operator_module

    repository = _repository(tmp_path)
    channel = tmp_path / "channel"
    channel.mkdir()
    auth = tmp_path / "auth"
    auth.write_text("token")
    real = tmp_path / "install" / "codex-real"
    real.parent.mkdir(parents=True)
    real.write_text("#!/bin/sh\n")
    forbidden = repository / "forbidden-codex"
    forbidden.write_text("#!/bin/sh\n")
    entry = tmp_path / "install" / "bin" / "codex"
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)

    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )
    monkeypatch.setattr(
        operator_module.shutil, "which",
        lambda name: "/usr/bin/bwrap" if name in ("bwrap", "/usr/bin/bwrap") else None,
    )

    automatic = operator_module._automatic_candidate_from_resolved(str(entry))
    grant = execution_launcher.derive_boundary_grant(
        mode="bubblewrap", repository=repository, authorized_scope=(), provider_channel=channel,
        authentication_path=auth, automatic_provider_executable=automatic,
    )
    operator_module._preflight_boundary(grant, binding=None, executable="codex", resolved_executable=str(entry))

    entry.unlink()
    entry.symlink_to(forbidden)

    with pytest.raises(execution_boundary.BoundaryConfigurationError, match="overlaps the repository"):
        validated = execution_launcher.validate_grant(grant)
        execution_boundary.build_argv(validated, [str(entry)])


def test_preflight_boundary_accepts_an_ordinary_installation_with_no_explicit_configuration(
    tmp_path, monkeypatch,
):
    """The acceptance scenario WI-WFC-PROVIDER-BOUNDARY-004 names: an
    ordinary provider installation outside the generated system view must
    work with no `WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS` at all -- the
    narrow automatic derivation alone covers it, through the real grant-
    derivation call site (`derive_boundary_grant`), not a hand-built grant."""
    from workflow_coordinator import execution_launcher, operator as operator_module

    repository = _repository(tmp_path)
    channel = tmp_path / "channel"
    channel.mkdir()
    auth = tmp_path / "auth"
    auth.write_text("token")
    real = tmp_path / "install" / "lib" / "node_modules" / "codex-cli" / "cli.sh"
    real.parent.mkdir(parents=True)
    real.write_text("#!/bin/sh\n")
    entry = tmp_path / "install" / "bin" / "codex"
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)

    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )
    monkeypatch.setattr(
        operator_module.shutil, "which",
        lambda name: str(entry) if name == "codex" else "/usr/bin/bwrap",
    )
    monkeypatch.delenv("WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS", raising=False)
    automatic = operator_module._automatic_provider_executable_candidate("codex")
    assert automatic == entry
    grant = execution_launcher.derive_boundary_grant(
        mode="bubblewrap", repository=repository, authorized_scope=(), provider_channel=channel,
        authentication_path=auth, automatic_provider_executable=automatic,
        provider_executable_paths=_boundary_provider_executable_paths(),
    )
    assert grant.provider_executable_paths == ()
    # The entry plus the automatically-derived enclosing npm package
    # directory (the `node_modules/codex-cli` shape the fixture already
    # names): no operator configuration named either.
    assert grant.provider_executable_automatic_paths == tuple(sorted((entry, real.parent)))
    operator_module._preflight_boundary(grant, binding=None, executable="codex")


def test_preflight_boundary_accepts_a_provider_executable_covered_by_its_own_symlink_chain(tmp_path, monkeypatch):
    """The new, narrower mount category: a provider CLI resolving outside
    the generated system view is accepted once its resolved path is covered
    by an authorized provider-executable entry's own chain -- without
    touching the unrestricted authentication category at all."""
    from workflow_coordinator import operator as operator_module

    repository = _repository(tmp_path)
    channel = tmp_path / "channel"
    channel.mkdir()
    auth = tmp_path / "auth"
    auth.write_text("token")
    real = tmp_path / "install" / "lib" / "node_modules" / "codex-cli" / "cli.sh"
    real.parent.mkdir(parents=True)
    real.write_text("#!/bin/sh\n")
    entry = tmp_path / "install" / "bin" / "codex"
    entry.parent.mkdir(parents=True)
    entry.symlink_to(real)

    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )
    monkeypatch.setattr(
        operator_module.shutil, "which",
        lambda name: str(entry) if name == "codex" else "/usr/bin/bwrap",
    )
    grant = operator_module.BoundaryGrant(
        mode="bubblewrap", repository=repository, provider_channel=channel,
        readable_host_paths=(auth,), provider_executable_paths=(entry,),
    )
    operator_module._preflight_boundary(grant, binding=None, executable="codex")


def test_preflight_boundary_accepts_a_provider_executable_inside_an_authorized_directory_grant(
    tmp_path, monkeypatch,
):
    """F003, WI-WFC-PROVIDER-BOUNDARY-003 H003: a directory entry makes
    everything under it reachable (ch01, and `build_argv` binds the whole
    subtree read-only), so a resolved executable strictly inside the
    authorized package directory -- never named itself as an entry, hop or
    final target -- must not be refused as 'not reachable inside the view'."""
    from workflow_coordinator import operator as operator_module

    repository = _repository(tmp_path)
    channel = tmp_path / "channel"
    channel.mkdir()
    auth = tmp_path / "auth"
    auth.write_text("token")
    package = tmp_path / "install" / "lib" / "node_modules" / "codex-cli"
    package.mkdir(parents=True)
    resolved_executable = package / "cli.js"
    resolved_executable.write_text("// entry\n")

    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )
    monkeypatch.setattr(
        operator_module.shutil, "which",
        lambda name: str(resolved_executable) if name == "codex" else "/usr/bin/bwrap",
    )
    grant = operator_module.BoundaryGrant(
        mode="bubblewrap", repository=repository, provider_channel=channel,
        readable_host_paths=(auth,), provider_executable_paths=(package,),
    )
    operator_module._preflight_boundary(grant, binding=None, executable="codex")


def test_preflight_boundary_refuses_a_provider_executable_not_covered_by_any_grant(tmp_path, monkeypatch):
    from workflow_coordinator import operator as operator_module

    repository = _repository(tmp_path)
    channel = tmp_path / "channel"
    channel.mkdir()
    auth = tmp_path / "auth"
    auth.write_text("token")
    install = tmp_path / "install" / "codex"
    install.parent.mkdir(parents=True)
    install.write_text("#!/bin/sh\n")

    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )
    monkeypatch.setattr(
        operator_module.shutil, "which",
        lambda name: str(install) if name == "codex" else "/usr/bin/bwrap",
    )
    grant = operator_module.BoundaryGrant(
        mode="bubblewrap", repository=repository, provider_channel=channel, readable_host_paths=(auth,),
    )
    with pytest.raises(OperatorPreflightError, match="not reachable inside the view"):
        operator_module._preflight_boundary(grant, binding=None, executable="codex")


def test_preflight_boundary_refuses_an_unresolvable_provider_executable_configuration(tmp_path, monkeypatch):
    from workflow_coordinator import operator as operator_module

    repository = _repository(tmp_path)
    channel = tmp_path / "channel"
    channel.mkdir()
    auth = tmp_path / "auth"
    auth.write_text("token")
    install = tmp_path / "install" / "codex"
    install.parent.mkdir(parents=True)
    install.write_text("#!/bin/sh\n")

    monkeypatch.setattr(
        operator_module.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a[0] if a else [], 0, b"", b""),
    )
    monkeypatch.setattr(
        operator_module.shutil, "which",
        lambda name: str(install) if name == "codex" else "/usr/bin/bwrap",
    )
    grant = operator_module.BoundaryGrant(
        mode="bubblewrap", repository=repository, provider_channel=channel, readable_host_paths=(auth,),
        provider_executable_paths=(tmp_path / "install" / "missing-entry",),
    )
    with pytest.raises(OperatorPreflightError, match="could not be resolved"):
        operator_module._preflight_boundary(grant, binding=None, executable="codex")


# -- WI-WFC-BETA2-RAD-001: the artifact-directory preparation in the real
# dispatch frame (BUG-WFC-CLAUDE-REVIEWER-NEW-ARTIFACT-DIRECTORY) -----------

_RAD_ARTIFACT = "docs/reviews/broad.adoc"


def _rad_configuration() -> RunExecutionConfiguration:
    """Both roles bound, so a reviewer-phase Hop reaches grant derivation."""
    return RunExecutionConfiguration(
        schema_version=1,
        bindings=MappingProxyType({
            WorkflowRole.WORKER: ExecutionBinding("claude_cli", "fixture-model", "high"),
            WorkflowRole.INDEPENDENT_REVIEWER: ExecutionBinding("claude_cli", "fixture-model", "high"),
        }),
        boundary="bubblewrap",
    )


def _reviewer_phase(scope: tuple[str, ...]):
    return replace(
        phase({"accept": route("complete")}, role="independent_reviewer", review="gate"),
        authorized_scope=scope, durable_artifact=DurableArtifact.REQUIRED,
    )


def _rad_run(workflow, baseline: str, *, scope: tuple[str, ...], initial_phase: str):
    return new_run(
        WorkItem(
            2, "WI-WFC-BETA2-RAD-001", "fixture", "profile.yml", "repo", scope, initial_phase, 2,
            {WorkflowRole.WORKER: "fixture worker",
             WorkflowRole.INDEPENDENT_REVIEWER: "fixture reviewer"},
        ),
        workflow,
        RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), scope, 5, ("edit", "commit"), {}),
        run_id="RUN-RAD",
        baseline_head=baseline,
        boundary="bubblewrap",
    )


_RAD_PERSONAS = {
    WorkflowRole.WORKER: "fixture worker",
    WorkflowRole.INDEPENDENT_REVIEWER: "fixture reviewer",
}


def _rad_serial_hops(run, workflow, repository, state, association, **extra):
    return run_serial_hops(
        run, workflow, repository, {},
        state_root=state, association=association,
        agent_operating_contract=load_agent_operating_contract(), task_payload="task",
        governing={}, personas=_RAD_PERSONAS, timeout_seconds=1,
        executable="fake-provider-never-reached",
        execution_configuration=_rad_configuration(),
        **extra,
    )


def test_the_reviewer_phases_own_artifact_directory_is_prepared_before_grant_derivation(
    tmp_path, monkeypatch,
):
    """The ordering the correction depends on: the trusted preparation runs
    before ``derive_boundary_grant``, so the grant is derived against the
    prepared constellation (and an absent artifact's directory grant is its
    own parent, not a higher ancestor). Observed by recording what the real
    derivation saw, not by reading the source."""
    repository = _repository(tmp_path)
    (repository / "docs").mkdir()
    (repository / "docs" / "prior.adoc").write_text("a prior record\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: add docs")
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"review": _reviewer_phase((_RAD_ARTIFACT,))})
    run = _rad_run(workflow, baseline, scope=(_RAD_ARTIFACT,), initial_phase="review")
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    from workflow_coordinator import operator as operator_module

    observed: list[tuple[bool, tuple[str, ...]]] = []
    real = operator_module.execution_launcher.derive_boundary_grant

    def recording(**kwargs):
        grant = real(**kwargs)
        observed.append(((repository / "docs" / "reviews").is_dir(), grant.writable_repository_paths))
        return grant

    monkeypatch.setattr(operator_module.execution_launcher, "derive_boundary_grant", recording)
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: None)

    with pytest.raises(OperatorPreflightError, match="bwrap"):
        _rad_serial_hops(
            run, workflow, repository, state, association,
            durable_artifacts_by_phase={"review": (_RAD_ARTIFACT,)},
        )
    assert observed == [(True, ("docs/reviews",))]
    assert (repository / "docs" / "reviews").is_dir()
    assert list((repository / "docs" / "reviews").iterdir()) == []
    assert not (repository / _RAD_ARTIFACT).exists()
    assert _git(repository, "status", "--porcelain", "--untracked-files=all") == ""


def test_a_worker_hop_prepares_no_other_phases_artifact_directory(tmp_path, monkeypatch):
    """Invariant: only the *executing* phase's own declared artifacts are
    prepared. The Worker Hop of a Commission whose reviewer phase declares a
    review artifact must leave the review directory absent."""
    repository = _repository(tmp_path)
    (repository / "docs").mkdir()
    (repository / "docs" / "prior.adoc").write_text("a prior record\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: add docs")
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({
        "work": replace(phase({"review": route("goto", "review")}), authorized_scope=("src",)),
        "review": _reviewer_phase((_RAD_ARTIFACT,)),
    })
    run = _rad_run(workflow, baseline, scope=("src", _RAD_ARTIFACT), initial_phase="work")
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    from workflow_coordinator import operator as operator_module
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: None)

    with pytest.raises(OperatorPreflightError, match="bwrap"):
        _rad_serial_hops(
            run, workflow, repository, state, association,
            durable_artifacts_by_phase={"review": (_RAD_ARTIFACT,)},
        )
    assert not (repository / "docs" / "reviews").exists()
    assert sorted(p.name for p in (repository / "docs").iterdir()) == ["prior.adoc"]


def test_an_unpreparable_artifact_directory_refuses_by_name_before_any_dispatch(tmp_path, monkeypatch):
    """A declared artifact whose parent position is a symlink out of the
    repository is a named, fail-closed preflight refusal: nothing is created,
    the symlink target outside the repository is untouched, the per-invocation
    channel directory is never created and no Hop is dispatched."""
    repository = _repository(tmp_path)
    outside = tmp_path / "outside-tree"
    outside.mkdir()
    (repository / "docs").mkdir()
    (repository / "docs" / "reviews").symlink_to(outside, target_is_directory=True)
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: add a symlinked review directory")
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"review": _reviewer_phase((_RAD_ARTIFACT,))})
    run = _rad_run(workflow, baseline, scope=(_RAD_ARTIFACT,), initial_phase="review")
    state = tmp_path / "state"
    association = register_checkout(state, repository)
    monkeypatch.delenv("WFC_BOUNDARY_AUTHENTICATION_PATH", raising=False)

    with pytest.raises(OperatorPreflightError, match="could not be prepared.*symlink"):
        _rad_serial_hops(
            run, workflow, repository, state, association,
            durable_artifacts_by_phase={"review": (_RAD_ARTIFACT,)},
        )
    assert list(outside.iterdir()) == []
    run_root = state / "checkouts" / association.checkout_id
    assert not (run_root / "dispatch.json").exists()
    channel_root = run_root / "provider-channel"
    assert not channel_root.exists() or not any(channel_root.iterdir())


def test_an_existing_review_artifact_keeps_its_file_grant_and_is_not_touched(tmp_path, monkeypatch):
    """The repeated-review path must be unaffected: with the artifact already
    present the preparation does nothing and the derived grant is still the
    existing *file* (staged view, validated copy-back), not its directory."""
    repository = _repository(tmp_path)
    (repository / "docs" / "reviews").mkdir(parents=True)
    (repository / _RAD_ARTIFACT).write_text("the previous review\n")
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "test: add an existing review artifact")
    baseline = _git(repository, "rev-parse", "HEAD")
    workflow = profile({"review": _reviewer_phase((_RAD_ARTIFACT,))})
    run = _rad_run(workflow, baseline, scope=(_RAD_ARTIFACT,), initial_phase="review")
    state = tmp_path / "state"
    association = register_checkout(state, repository)

    from workflow_coordinator import operator as operator_module

    observed: list[tuple[str, ...]] = []
    real = operator_module.execution_launcher.derive_boundary_grant

    def recording(**kwargs):
        grant = real(**kwargs)
        observed.append(grant.writable_repository_paths)
        return grant

    monkeypatch.setattr(operator_module.execution_launcher, "derive_boundary_grant", recording)
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: None)

    with pytest.raises(OperatorPreflightError, match="bwrap"):
        _rad_serial_hops(
            run, workflow, repository, state, association,
            durable_artifacts_by_phase={"review": (_RAD_ARTIFACT,)},
        )
    assert observed == [(_RAD_ARTIFACT,)]
    assert (repository / _RAD_ARTIFACT).read_text() == "the previous review\n"
    assert _git(repository, "status", "--porcelain", "--untracked-files=all") == ""
