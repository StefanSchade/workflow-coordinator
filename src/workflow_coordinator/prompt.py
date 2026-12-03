"""Small, deterministic Slice-3 prompt assembly with visible bounded omissions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from importlib import resources
from typing import Mapping

from .adapter import Invocation
from .model import (
    ConvergenceRole,
    DurableArtifact,
    Phase,
    ResultContractKind,
    ReviewAuthority,
    RouteEffect,
    Run,
    WorkflowProfile,
    admits_result_contract_version,
)

COMPONENT_LIMIT_BYTES = 65_536
CONTEXT_LIMIT_BYTES = 196_608
DIFF_LIMIT_BYTES = 65_536
DIFF_FILE_LIMIT = 12
CONTRACT_ID = "workflow_coordinator.agent_operating_contract"
CONTRACT_VERSION = 6
RESOURCE = "resources/agent_operating_contract_v6.txt"
REVIEWED_SHA256 = "7abf57ab315965c4266674efdb71c6cd1415989cdb771b9232501563862ca8f7"


class CoordinatorResourceError(RuntimeError):
    """The mandatory Coordinator-owned resource could not be admitted."""


@dataclass(frozen=True)
class AgentOperatingContract:
    text: str

    @property
    def byte_count(self) -> int:
        return len(self.text.encode("utf-8"))

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def provenance(self) -> dict[str, object]:
        return {
            "contract_id": CONTRACT_ID,
            "version": CONTRACT_VERSION,
            "resource": RESOURCE,
            "byte_count": self.byte_count,
            "sha256": self.sha256,
        }


def load_agent_operating_contract() -> AgentOperatingContract:
    """Load and admit the sole reviewed Coordinator-owned operating contract."""

    try:
        content = (
            resources.files(__package__) / "resources" / "agent_operating_contract_v6.txt"
        ).read_bytes()
    except (OSError, TypeError) as error:
        raise CoordinatorResourceError("Coordinator operating contract resource is unavailable") from error
    if hashlib.sha256(content).hexdigest() != REVIEWED_SHA256:
        raise CoordinatorResourceError("Coordinator operating contract resource is unavailable")
    try:
        return AgentOperatingContract(content.decode("utf-8", errors="strict"))
    except UnicodeDecodeError as error:
        raise CoordinatorResourceError("Coordinator operating contract resource is unavailable") from error


@dataclass(frozen=True)
class PromptComponent:
    """A versioned natural-language source selected by a phase, never a template."""

    component_id: str
    path: str
    revision: str
    content: str

    @property
    def byte_size(self) -> int:
        return len(self.content.encode("utf-8"))

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()

    def reference(self) -> dict[str, object]:
        return {"id": self.component_id, "path": self.path, "revision": self.revision,
                "digest": self.digest, "bytes": self.byte_size, "retrieval": f"git show {self.revision}:{self.path}"}


@dataclass(frozen=True)
class ContextItem:
    reference: str
    content: str
    required: bool = False

    @property
    def byte_size(self) -> int:
        return len(self.content.encode("utf-8"))


@dataclass(frozen=True)
class PromptPackage:
    text: str
    agent_operating_contract: dict[str, object]
    selected_components: tuple[dict[str, object], ...]
    omissions: tuple[dict[str, object], ...]
    inline_diff: str | None
    diff_reference: dict[str, object] | None


def _selected_ids(phase: Phase) -> tuple[str, ...]:
    """Keep the FTR's role, modifier, policy selection ordering explicit."""

    return (*phase.role_components, *phase.modifier_components, *phase.repository_policy_components)


def _header(
    run: Run,
    phase: Phase,
    invocation: Invocation,
    *,
    contract_version: int,
    result_contract_kind: ResultContractKind,
) -> str:
    routes = ", ".join(
        sorted(
            key
            for key in phase.routes
            if not (
                phase.convergence_role is ConvergenceRole.EVALUATOR
                and key == phase.escape_route
            )
            and key != phase.evidence_failure_route
        )
    )
    finding_authority = phase.review.finding_authority if phase.review is not None else ()
    result_contract = (
        f"structured_result_v{contract_version}"
        if result_contract_kind is ResultContractKind.GENERIC_ROUTING_RESULT
        else f"{result_contract_kind.value}_v{contract_version}"
    )
    return (
        "[identity]\n"
        f"work_item_id={run.work_item_id}\nrun_id={invocation.run_id}\n"
        f"hop_id={invocation.hop_id}\ninvocation_id={invocation.invocation_id}\n"
        f"base_head={run.current_head}\n"
        f"phase={run.phase}\nworkflow_role={phase.role.value}\n"
        f"authorized_scope={','.join(phase.authorized_scope)}\n"
        f"authorized_actions={','.join(phase.authorized_actions)}\n"
        f"permitted_routes={routes}\nfinding_authority={','.join(finding_authority)}\n"
        f"evidence={','.join(phase.evidence)}\n"
        f"output_contract={result_contract}\n"
    )


def _review_route_semantics_block(phase: Phase, profile: WorkflowProfile) -> str:
    """C(i)/(ii), WI-WFC-RECOVERY-ROUTING-001: a generic, profile-derived
    statement of what each permitted route means and the forward-route rule,
    for every phase with a gate review.

    Route names, target phases and roles are read from ``profile``/``phase``
    only -- never hard-coded -- so this is identical in shape for any
    profile's route vocabulary. The incident this WorkItem fixes was exactly
    a reviewer choosing a hand-back-to-Worker route (``correction``) despite
    finding nothing to correct, immediately followed by a required-evidence
    re-review that forgot the durable-artifact CommitIntent; both rules
    below name that pair of mistakes directly.
    """

    assert phase.review is not None
    lines: list[str] = []
    for key in sorted(phase.routes):
        if phase.convergence_role is ConvergenceRole.EVALUATOR and key == phase.escape_route:
            continue
        route = phase.routes[key]
        parts = [f"effect={route.effect.value}"]
        hands_back_to_worker = False
        if route.effect is RouteEffect.GOTO and route.target is not None:
            target_phase = profile.phases.get(route.target)
            target_role = target_phase.role.value if target_phase is not None else "unknown"
            parts.append(f"target_phase={route.target}")
            parts.append(f"target_phase_role={target_role}")
            hands_back_to_worker = target_role == "worker"
        parts.append(f"hands_back_to_worker={'true' if hands_back_to_worker else 'false'}")
        parts.append(
            f"is_failed_evidence_route={'true' if key == phase.review.failed_evidence_route else 'false'}"
        )
        lines.append(f"{key}: " + "; ".join(parts))
    rule = (
        "A review Hop that finds no blocking issue must choose the forward route that "
        "continues toward acceptance, never a route with hands_back_to_worker=true. "
        "The route named is_failed_evidence_route=true exists only for a required-"
        "evidence failure or an outcome=changes_required disposition, never as an "
        "ordinary choice when nothing needs correcting."
    )
    blocks = ["[review_route_semantics]\n" + rule]
    if phase.durable_artifact is DurableArtifact.REQUIRED:
        blocks.append(
            "In every review Hop of this phase, including a re-review with no new "
            "Finding, update the required durable artifact with this Hop's verdict "
            "and name that artifact's path in the CommitIntent."
        )
    blocks.append("routes:\n" + "\n".join(f"  {line}" for line in lines))
    return "\n".join(blocks) + "\n"


def assemble_prompt(
    run: Run,
    phase: Phase,
    components: Mapping[str, PromptComponent],
    *,
    agent_operating_contract: AgentOperatingContract,
    invocation: Invocation,
    persona: str,
    task_payload: str,
    profile: WorkflowProfile | None = None,
    context: tuple[ContextItem, ...] = (),
    diff: str | None = None,
    diff_base: str | None = None,
    diff_head: str | None = None,
    changed_paths: tuple[str, ...] = (),
    contract_version: int | None = None,
    result_contract_kind: ResultContractKind = ResultContractKind.GENERIC_ROUTING_RESULT,
) -> PromptPackage:
    """Compose one fresh prompt; all optional content is included or referenced.

    ``profile`` is required only for a phase with a gate review (C(i)/(ii),
    WI-WFC-RECOVERY-ROUTING-001): resolving a ``goto`` route's target phase
    role needs it. Every other phase shape is unaffected and may omit it.
    """

    try:
        digest = hashlib.sha256(agent_operating_contract.text.encode("utf-8")).hexdigest()
    except (AttributeError, UnicodeEncodeError) as error:
        raise CoordinatorResourceError("Coordinator operating contract resource is unavailable") from error
    if digest != REVIEWED_SHA256:
        raise CoordinatorResourceError("Coordinator operating contract resource is unavailable")
    selected: list[dict[str, object]] = []
    omissions: list[dict[str, object]] = []
    selected_contract_version = (
        3
        if run.schema_version == 3
        and result_contract_kind in {
            ResultContractKind.WORK_RESULT,
            ResultContractKind.REVIEW_VERDICT,
        }
        else 2 if run.schema_version == 3 else 1
    ) if contract_version is None else contract_version
    if not admits_result_contract_version(result_contract_kind, selected_contract_version):
        raise ValueError("unsupported structured-result contract version")
    blocks = [
        _header(
            run,
            phase,
            invocation,
            contract_version=selected_contract_version,
            result_contract_kind=result_contract_kind,
        ),
        agent_operating_contract.text,
    ]
    used = 0
    for component_id in _selected_ids(phase):
        component = components.get(component_id)
        if component is None:
            raise ValueError(f"selected prompt component is unavailable: {component_id}")
        reference = component.reference()
        selected.append(reference)
        if component.byte_size > COMPONENT_LIMIT_BYTES:
            omissions.append({"kind": "component", "reason": "component_limit", **reference})
        elif used + component.byte_size > CONTEXT_LIMIT_BYTES:
            omissions.append({"kind": "component", "reason": "total_limit", **reference})
        else:
            blocks.append(component.content)
            used += component.byte_size
    blocks.append(
        "[persona_guidance]\n"
        "source=work_item\n"
        "authority=none\n"
        f"persona_json={json.dumps(persona, ensure_ascii=True)}"
    )
    blocks.append("[workflow_policy]\n" + f"durable_artifact={phase.durable_artifact.value}\n")
    if phase.review is not None and phase.review.authority is ReviewAuthority.GATE:
        if profile is None:
            raise ValueError(
                "gate-review prompt assembly requires the profile to derive route semantics"
            )
        blocks.append(_review_route_semantics_block(phase, profile))
    blocks.append("[task]\n" + task_payload)
    for item in context:
        reference = {"reference": item.reference, "bytes": item.byte_size, "retrieval": item.reference}
        if used + item.byte_size > CONTEXT_LIMIT_BYTES:
            if item.required:
                raise ValueError(
                    f"required prompt context exceeds bounded context limit: {item.reference}"
                )
            omissions.append({"kind": "context", "reason": "total_limit", **reference})
        else:
            blocks.append("[context]\n" + item.content)
            used += item.byte_size
    inline_diff = None
    diff_reference = None
    if diff is not None:
        diff_bytes = len(diff.encode("utf-8"))
        diff_reference = {"base": diff_base, "head": diff_head, "changed_paths": list(changed_paths),
                          "bytes": diff_bytes, "file_count": len(changed_paths),
                          "retrieval": f"git diff {diff_base}..{diff_head}"}
        if diff_bytes > DIFF_LIMIT_BYTES or len(changed_paths) > DIFF_FILE_LIMIT:
            omissions.append({"kind": "diff", "reason": "diff_limit", **diff_reference})
        else:
            inline_diff = diff
            blocks.append("[diff]\n" + diff)
    family_label = f"structured_result_v{selected_contract_version}"
    family_vocabulary = ""
    if result_contract_kind is ResultContractKind.WORK_RESULT:
        family_label = f"work-result structured_result_v{selected_contract_version}"
        family_vocabulary = " Use status=completed|blocked; do not emit review verdict vocabulary."
    elif result_contract_kind is ResultContractKind.REVIEW_VERDICT:
        family_label = f"review-verdict structured_result_v{selected_contract_version}"
        family_vocabulary = " Use verdict=accept|changes_required; do not emit worker status vocabulary."
    blocks.append(
        "[result_output_contract]\n"
        f"Return one JSON {family_label} envelope; prose cannot replace fields.{family_vocabulary}"
    )
    return PromptPackage(
        "\n\n".join(blocks) + "\n",
        agent_operating_contract.provenance(),
        tuple(selected),
        tuple(omissions),
        inline_diff,
        diff_reference,
    )
