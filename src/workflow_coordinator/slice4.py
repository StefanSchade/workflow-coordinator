"""Bounded Slice-4 local Codex boundary for the one disposable proof.

This is intentionally a concrete Codex CLI call, not an adapter registry.  Its
state root is external to the repository passed to Codex.
"""

from __future__ import annotations

import json
import subprocess
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping

from .adapter import (
    AgentExecutionOutcome,
    AgentExecutionRequest,
    ExecutionNotStartedError,
    ExecutionResultValidationError,
    Invocation, AgentExecutionPort,
    ROUTING_RESULT_ENVELOPE_CONTRACT,
)
from .claude_adapter import ClaudeCliError
from .codex_adapter import CodexCliAdapter, CodexCliError
from .execution_launcher import BoundaryGrant
from .git_facts import GitPreflightError, observe_hop, preflight_hop
from .evidence import EvidenceRunner, FAIL_CLOSED_EVIDENCE_RUNNER, PreparedEvidenceCommand
from .hop_journal import HopIdentity, HopJournalWriter, hop_journal_path
from .model import DispatchMarker, ExecutionEvidenceDocument, Run, WorkflowProfile
from .persistence import (
    atomic_write_json, checkpoint_projection, recover_uncertain_dispatch,
    execution_evidence_run_identity, load_dispatch_marker,
    publish_execution_evidence, write_dispatch_marker, write_run_snapshot,
)
from .prompt import AgentOperatingContract, ContextItem, PromptComponent
from .serialization import execution_evidence_from_json
from .vertical import VerticalRun, run_one_hop


class Slice4Error(RuntimeError):
    """The real-agent boundary cannot safely proceed."""


def dispatch_eligible(run: Run) -> bool:
    """Small fail-closed assertion at the provider-capable boundary."""
    return run.status.value == "ready" and run.hop_used < run.hop_limit


@dataclass(frozen=True)
class CheckoutAssociation:
    checkout_id: str
    canonical_path: str
    git_dir: str
    common_dir: str


@dataclass(frozen=True)
class RealHopRun:
    """A completed vertical Hop or an honestly unreduced uncertain recovery."""

    vertical: VerticalRun | None
    run: Run
    checkpoint: dict[str, object]
    outcome: AgentExecutionOutcome | None
    outcome_error: str | None = None

    @property
    def reduction(self):
        return self.vertical.reduction if self.vertical is not None else None


def _git(repository: Path, *args: str) -> str:
    completed = subprocess.run(("git", "-C", str(repository), *args), text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if completed.returncode:
        raise Slice4Error(completed.stderr.strip() or "Git fact lookup failed")
    return completed.stdout.strip()


def _facts(repository: Path) -> tuple[str, str, str]:
    root = Path(_git(repository, "rev-parse", "--show-toplevel")).resolve()
    git_dir = Path(_git(root, "rev-parse", "--absolute-git-dir")).resolve()
    common_dir = Path(_git(root, "rev-parse", "--git-common-dir"))
    if not common_dir.is_absolute():
        common_dir = (root / common_dir).resolve()
    return str(root), str(git_dir), str(common_dir)


def _require_external_state_root(state_root: Path, repository: Path) -> None:
    """Reject both nesting directions before coordinator state can be written."""
    root = state_root.resolve()
    checkout = Path(_facts(repository)[0])
    if root == checkout or checkout in root.parents or root in checkout.parents:
        raise Slice4Error("trusted state root must be disjoint from agent workspace")


def register_checkout(state_root: Path, repository: Path) -> CheckoutAssociation:
    """Create the one opaque association, or validate its existing exact facts."""
    state_root = state_root.resolve()
    _require_external_state_root(state_root, repository)
    canonical_path, git_dir, common_dir = _facts(repository)
    mapping = state_root / "checkout-association.json"
    if mapping.exists():
        return validate_checkout(state_root, repository)
    association = CheckoutAssociation(str(uuid.uuid4()), canonical_path, git_dir, common_dir)
    atomic_write_json(mapping, {"schema_version": 1, **association.__dict__})
    (state_root / "checkouts" / association.checkout_id).mkdir(parents=True, exist_ok=True)
    return association


def validate_checkout(state_root: Path, repository: Path) -> CheckoutAssociation:
    """Fail closed; a moved checkout needs explicit maintainer re-registration."""
    state_root = state_root.resolve()
    _require_external_state_root(state_root, repository)
    mapping = state_root / "checkout-association.json"
    try:
        data = json.loads(mapping.read_text(encoding="utf-8"))
        expected = CheckoutAssociation(**{key: data[key] for key in CheckoutAssociation.__dataclass_fields__})
    except (FileNotFoundError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise Slice4Error("external checkout association is absent or malformed") from error
    if (
        set(data) != {"schema_version", *CheckoutAssociation.__dataclass_fields__}
        or data.get("schema_version") != 1
        or not all(isinstance(value, str) and value for value in expected.__dict__.values())
    ):
        raise Slice4Error("external checkout association has unsupported schema")
    try:
        uuid.UUID(expected.checkout_id)
    except ValueError as error:
        raise Slice4Error("external checkout association has malformed checkout ID") from error
    actual = _facts(repository)
    if actual != (expected.canonical_path, expected.git_dir, expected.common_dir):
        raise Slice4Error("checkout/Git association mismatch; explicit maintainer re-registration required")
    return expected


def checkout_state_root(state_root: Path, association: CheckoutAssociation) -> Path:
    return state_root.resolve() / "checkouts" / association.checkout_id


def invoke_codex(
    *, repository: Path, state_root: Path, association: CheckoutAssociation,
    prompt: str, expected: Invocation, timeout_seconds: float,
    model: str, reasoning_effort: str, permitted_routes: tuple[str, ...], executable: str = "codex",
) -> AgentExecutionOutcome:
    """Compatibility wrapper for the concrete Codex execution port."""
    _require_external_state_root(state_root, repository)
    validate_checkout(state_root, repository)
    run_root = checkout_state_root(state_root, association)
    try:
        return CodexCliAdapter(
            run_root,
            model=model,
            reasoning_effort=reasoning_effort,
            executable=executable,
        ).execute(
            AgentExecutionRequest(
                expected, prompt, repository, ROUTING_RESULT_ENVELOPE_CONTRACT, timeout_seconds,
                permitted_routes=permitted_routes,
            )
        )
    except CodexCliError as error:
        raise Slice4Error(str(error)) from error


def run_real_one_hop(
    run: Run, profile: WorkflowProfile, repository: Path, components: dict[str, PromptComponent],
    *, agent_operating_contract: AgentOperatingContract, state_root: Path,
    association: CheckoutAssociation, task_payload: str,
    invocation_id: str, persona: str, timeout_seconds: float, executable: str = "codex",
    model: str | None = None,
    reasoning_effort: str | None = None,
    durable_artifacts: tuple[str, ...] = (),
    adapter: AgentExecutionPort | None = None,
    context_items: tuple[ContextItem, ...] = (),
    evidence_runner: EvidenceRunner = FAIL_CLOSED_EVIDENCE_RUNNER,
    evidence_commands: dict[str, PreparedEvidenceCommand] | None = None,
    execution_binding: Mapping[str, object] | None = None,
    boundary: BoundaryGrant | None = None,
) -> RealHopRun:
    """Plug the concrete process boundary into the sole accepted vertical path."""
    if validate_checkout(state_root, repository) != association:
        raise Slice4Error("provided checkout association does not match trusted state")
    run_root = checkout_state_root(state_root, association)
    dispatch_path = run_root / "dispatch.json"
    evidence_path = run_root / "execution-evidence.json"

    def evidence_text() -> str | None:
        return evidence_path.read_text(encoding="utf-8") if evidence_path.exists() else None

    if dispatch_path.exists():
        pending = load_dispatch_marker(dispatch_path)
        existing = next((hop for hop in run.hops if hop.hop_id == pending.hop_id), None)
        if existing is not None:
            if (
                pending.run_id != run.run_id
                or existing.sequence != pending.sequence
                or existing.base_head != pending.base_head
            ):
                raise Slice4Error("dispatch marker conflicts with completed Hop pair")
            if run.schema_version == 3 and existing.role == "uncertain_dispatch":
                if (
                    existing.outcome != "uncertain"
                    or existing.applied_route is not None
                    or existing.pre_route_anchor_sha256
                    != pending.pre_route_anchor_sha256
                ):
                    raise Slice4Error("dispatch marker conflicts with charged uncertain Hop")
                delta = observe_hop(
                    repository,
                    base_head=run.current_head,
                    allowed_paths=profile.phases[run.phase].authorized_scope,
                )
                recovered = recover_uncertain_dispatch(
                    run,
                    pending,
                    current_head=delta.end_head,
                    actual_commits=delta.actual_commits,
                )
                new_anomalies = tuple(
                    anomaly
                    for anomaly in delta.anomalies
                    if anomaly not in recovered.anomalies
                )
                if new_anomalies:
                    recovered = replace(
                        recovered,
                        anomalies=(*recovered.anomalies, *new_anomalies),
                    )
                checkpoint = checkpoint_projection(
                    recovered,
                    profile,
                    execution_evidence_json=evidence_text(),
                    dispatch_marker=pending,
                )
                write_run_snapshot(run_root / "run.json", recovered)
                atomic_write_json(run_root / "checkpoint.json", checkpoint)
                return RealHopRun(None, recovered, checkpoint, None)
            raw_evidence = evidence_text()
            if run.schema_version != 3:
                checkpoint = checkpoint_projection(
                    run, profile, execution_evidence_json=raw_evidence
                )
                atomic_write_json(run_root / "checkpoint.json", checkpoint)
                dispatch_path.unlink(missing_ok=True)
                return RealHopRun(None, run, checkpoint, None)
            if (
                existing.pre_route_anchor_sha256 is None
                or existing.pre_route_anchor_sha256
                != pending.pre_route_anchor_sha256
                or raw_evidence is None
            ):
                raise Slice4Error("dispatch marker conflicts with completed Hop pair")
            parsed_evidence = execution_evidence_from_json(raw_evidence)
            if not isinstance(parsed_evidence, ExecutionEvidenceDocument):
                raise Slice4Error("completed dispatch pair lacks schema-4 evidence")
            matching_rows = tuple(
                attempt
                for attempt in parsed_evidence.attempts
                if attempt.hop_id == existing.hop_id
            )
            if (
                len(matching_rows) != 1
                or matching_rows[0].invocation_id != pending.invocation_id
                or matching_rows[0].pre_route_anchor_sha256
                != pending.pre_route_anchor_sha256
            ):
                raise Slice4Error("dispatch marker conflicts with completed Hop pair")
            checkpoint = checkpoint_projection(
                run,
                profile,
                execution_evidence_json=raw_evidence,
                dispatch_marker=pending,
            )
            atomic_write_json(run_root / "checkpoint.json", checkpoint)
            dispatch_path.unlink(missing_ok=True)
            return RealHopRun(None, run, checkpoint, None)
        delta = observe_hop(
            repository,
            base_head=run.current_head,
            allowed_paths=profile.phases[run.phase].authorized_scope,
        )
        recovered = recover_uncertain_dispatch(
            run,
            pending,
            current_head=delta.end_head,
            actual_commits=delta.actual_commits,
        )
        checkpoint = checkpoint_projection(
            recovered,
            profile,
            execution_evidence_json=evidence_text(),
            dispatch_marker=pending,
        )
        write_run_snapshot(run_root / "run.json", recovered)
        atomic_write_json(run_root / "checkpoint.json", checkpoint)
        return RealHopRun(None, recovered, checkpoint, None)

    if not dispatch_eligible(run):
        raise Slice4Error("Run is not dispatch-eligible")
    if adapter is None and (model is None or reasoning_effort is None):
        raise Slice4Error("explicit model and reasoning are required for Codex execution")
    try:
        preflight_hop(
            repository,
            expected_repository=repository,
            expected_head=run.current_head,
        )
    except GitPreflightError as error:
        raise Slice4Error(str(error)) from error
    hop_id = f"H{run.hop_used + 1:03d}"
    marker = DispatchMarker(
        1,
        run.run_id,
        hop_id,
        run.hop_used + 1,
        invocation_id,
        run.current_head,
        1,
        None,
    )
    write_run_snapshot(run_root / "run.json", run)
    write_dispatch_marker(dispatch_path, marker)
    # Per-invocation, never per-checkout (F2); see operator.py's matching
    # comment for the identity and archive-lifetime rationale. This is the
    # second of the two construction sites <<a-carrier>> names (used only by
    # a caller that injects no adapter, e.g. the Codex proof harness) --
    # created here only in that case, since an injected adapter already
    # carries its own ``result_directory`` and its caller (operator.py's
    # dispatch frame) has already created that directory itself; creating
    # it again here too would collide with that one, not reuse it.
    channel_dir = run_root / "provider-channel" / invocation_id
    if adapter is None:
        try:
            channel_dir.mkdir(parents=True)
        except FileExistsError as error:
            raise Slice4Error(
                f"provider channel directory already exists for invocation {invocation_id}: {channel_dir}"
            ) from error
    execution_port = adapter or CodexCliAdapter(
        channel_dir,
        model=model,
        reasoning_effort=reasoning_effort,
        executable=executable,
        boundary=boundary,
    )

    def require_registered_checkout() -> None:
        if validate_checkout(state_root, repository) != association:
            raise Slice4Error("provided checkout association does not match trusted state")

    def recover_uncertain(
        outcome: AgentExecutionOutcome | None,
        outcome_error: str | None = None,
    ) -> RealHopRun:
        """Retain dispatch authority unless execution was proven absent."""
        delta = observe_hop(
            repository, base_head=run.current_head,
            allowed_paths=profile.phases[run.phase].authorized_scope,
        )
        recovered = recover_uncertain_dispatch(
            run, marker, current_head=delta.end_head, actual_commits=delta.actual_commits,
        )
        if delta.anomalies:
            recovered = replace(recovered, anomalies=(*recovered.anomalies, *delta.anomalies))
        checkpoint = checkpoint_projection(
            recovered,
            profile,
            execution_evidence_json=evidence_text(),
            dispatch_marker=marker,
        )
        write_run_snapshot(run_root / "run.json", recovered)
        atomic_write_json(run_root / "checkpoint.json", checkpoint)
        return RealHopRun(None, recovered, checkpoint, outcome, outcome_error)

    def publish_staged(attempt):
        nonlocal marker
        marker = replace(
            marker, pre_route_anchor_sha256=attempt.pre_route_anchor_sha256
        )
        write_dispatch_marker(dispatch_path, marker)
        return publish_execution_evidence(
            evidence_path,
            execution_evidence_run_identity(run),
            attempt,
        )

    # The Hop journal is bound to exactly the identity the marker above was
    # written with, and lives beside ``run.json`` in this Run root.  It is
    # created here, at the one engine entry point every Run passes through,
    # rather than inside ``run_one_hop``, because this is the frame that
    # knows the Run root at all; a caller that drives ``run_one_hop``
    # directly (a test, the N=1 proof) journals nothing and is unchanged.
    hop_journal = HopJournalWriter(
        hop_journal_path(run_root),
        identity=HopIdentity(
            run_id=run.run_id,
            hop_id=hop_id,
            sequence=run.hop_used + 1,
            invocation_id=invocation_id,
        ),
    )

    try:
        vertical = run_one_hop(
            run, profile, repository, execution_port, components, task_payload=task_payload,
            agent_operating_contract=agent_operating_contract,
            invocation_id=invocation_id, persona=persona,
            durable_artifacts=durable_artifacts,
            execution_timeout_seconds=timeout_seconds,
            registered_checkout_validator=require_registered_checkout,
            context_items=context_items,
            evidence_runner=evidence_runner,
            evidence_commands=evidence_commands,
            execution_binding=(
                execution_binding
                or {
                    "adapter": "local" if adapter is not None else "codex_cli",
                    "executable": executable,
                    "model": model,
                    "reasoning": reasoning_effort,
                }
            ),
            publish_staged_attempt=publish_staged,
            hop_journal=hop_journal,
        )
    except ExecutionResultValidationError as error:
        return recover_uncertain(error.outcome, str(error))
    except (CodexCliError, ClaudeCliError) as error:
        dispatch_path.unlink(missing_ok=True)
        raise Slice4Error(str(error)) from error
    except ExecutionNotStartedError:
        dispatch_path.unlink(missing_ok=True)
        raise
    except Exception:
        return recover_uncertain(None)
    write_run_snapshot(run_root / "run.json", vertical.reduction.run)
    checkpoint = checkpoint_projection(
        vertical.reduction.run,
        profile,
        observations=vertical.observations,
        execution_evidence_json=evidence_text(),
        dispatch_marker=marker,
    )
    atomic_write_json(run_root / "checkpoint.json", checkpoint)
    dispatch_path.unlink(missing_ok=True)
    vertical = replace(vertical, checkpoint=checkpoint)
    return RealHopRun(vertical, vertical.reduction.run, checkpoint, vertical.execution_outcome)
