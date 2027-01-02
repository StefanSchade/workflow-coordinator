"""Atomic local anchors of a Run and the views generated from them.

The atomic text and JSON writers; the Observation codec; the dispatch-hold
record reader and its exclusive creator; Run snapshot and dispatch-marker
reading and writing, and the conservative recovery of an uncertain dispatch;
execution-evidence publication; usage records; the trusted qualification
index; and the checkpoint projection with its input validation. Files only:
no process and no Git.
"""

from __future__ import annotations

import json
import os
import tempfile
import hashlib
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping

from .dispatch_hold import (
    HOLD_RECORD_MAX_BYTES,
    REFUSAL_MALFORMED,
    REFUSAL_UNREADABLE,
    DispatchHold,
    HoldRefusal,
    dispatch_hold_to_json,
)
from .model import (
    DispatchMarker,
    ExecutionEvidenceDocument,
    ExecutionEvidenceRunIdentity,
    Hop,
    LegacyExecutionEvidenceDocument,
    Observation,
    Run,
    StagedQualificationAttempt,
    StatFingerprint,
    TrustedQualificationIndex,
    UntrustedDiagnosticCapture,
)
from .reducer import (
    INTERRUPTION_RECONCILE_REASON,
    UNCERTAIN_DISPATCH_ATTRIBUTION,
    UNCERTAIN_DISPATCH_HOP_STOP_REASON,
    UNCERTAIN_DISPATCH_OUTCOME,
    UNCERTAIN_DISPATCH_ROLE,
    ReductionError,
    derive_convergence_facts,
    permitted_route_keys,
    require_reconcile,
    validate_convergence_route_history,
)
from .serialization import (
    ValidationError,
    dispatch_hold_from_json,
    dispatch_marker_from_json,
    dispatch_marker_to_data,
    execution_evidence_from_json,
    execution_evidence_to_json,
    load_run,
    observation_timing,
    omit_absent_observation_timing,
    run_to_json,
)
from .model import WorkflowProfile, record_hop

Replace = Callable[[str, str], None]


def observation_to_data(observation: Observation) -> dict[str, Any]:
    """Project the exact bounded A2 attempt record without stream bodies.

    The optional timing pair (``started_at``, ``duration_seconds``) is written
    only when present, so an Observation without it projects to exactly the
    bytes it always did."""

    fingerprint = observation.stat_fingerprint
    return omit_absent_observation_timing({
        "provider": observation.provider,
        "status": observation.status,
        "command_name": observation.command_name,
        "command": list(observation.command),
        "summary": observation.summary,
        "artifact_ref": observation.artifact_ref,
        "argv_digest": observation.argv_digest,
        "authored_argv0": observation.authored_argv0,
        "timeout_seconds": observation.timeout_seconds,
        "cwd_policy": observation.cwd_policy,
        "invocation_path": observation.invocation_path,
        "canonical_path": observation.canonical_path,
        "stat_fingerprint": None if fingerprint is None else {
            "st_dev": fingerprint.st_dev,
            "st_ino": fingerprint.st_ino,
            "st_mode": fingerprint.st_mode,
            "st_size": fingerprint.st_size,
            "st_mtime_ns": fingerprint.st_mtime_ns,
        },
        "environment_policy": observation.environment_policy,
        "path_source": observation.path_source,
        "path_digest": observation.path_digest,
        "exit_code": observation.exit_code,
        "signal": observation.signal,
        "error_class": observation.error_class,
        "stdout_byte_count": observation.stdout_byte_count,
        "stdout_sha256": observation.stdout_sha256,
        "stdout_body_omitted": observation.stdout_body_omitted,
        "stderr_byte_count": observation.stderr_byte_count,
        "stderr_sha256": observation.stderr_sha256,
        "stderr_body_omitted": observation.stderr_body_omitted,
        "untrusted_diagnostic": (
            None
            if observation.untrusted_diagnostic is None
            else {
                "stdout_tail_base64": observation.untrusted_diagnostic.stdout_tail_base64,
                "stdout_tail_truncated": observation.untrusted_diagnostic.stdout_tail_truncated,
                "stderr_tail_base64": observation.untrusted_diagnostic.stderr_tail_base64,
                "stderr_tail_truncated": observation.untrusted_diagnostic.stderr_tail_truncated,
            }
        ),
        "started_at": observation.started_at,
        "duration_seconds": observation.duration_seconds,
    })


def observation_from_data(data: Mapping[str, Any]) -> Observation:
    """The exact inverse of ``observation_to_data``, parsed fail-closed.

    R-3 needs it to use a *recorded* complete evidence attempt as recorded
    (plan 5.7, I8) instead of re-running a sequence that already answered.
    Every field is read by key and type-checked by the ``Observation``
    contract's own boundary validator afterwards; anything missing or of the
    wrong shape raises ``ValueError`` here rather than producing a half-built
    Observation. The projection is lossless for every field it carries, and
    it carries no stream body beyond the bounded untrusted tail -- which is
    exactly what the forward projection published.
    """

    def required(key: str) -> Any:
        if key not in data:
            raise ValueError(f"persisted Observation lacks {key}")
        return data[key]

    def optional_int(key: str) -> int | None:
        value = data.get(key)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"persisted Observation has a non-integer {key}")
        return value

    fingerprint = data.get("stat_fingerprint")
    if fingerprint is not None and not isinstance(fingerprint, Mapping):
        raise ValueError("persisted Observation has a malformed stat_fingerprint")
    capture = data.get("untrusted_diagnostic")
    if capture is not None and not isinstance(capture, Mapping):
        raise ValueError("persisted Observation has a malformed untrusted_diagnostic")
    command = required("command")
    if isinstance(command, (str, bytes)) or not isinstance(command, (list, tuple)):
        raise ValueError("persisted Observation has a malformed command")
    # Absent-tolerant: a record written before the timing pair existed has
    # neither key and reads back with neither fact.
    started_at, duration_seconds = observation_timing(
        data.get("started_at"), data.get("duration_seconds"),
        context="persisted Observation",
    )
    return Observation(
        provider=str(required("provider")),
        status=str(required("status")),
        command_name=str(required("command_name")),
        command=tuple(str(item) for item in command),
        summary=str(required("summary")),
        artifact_ref=None if data.get("artifact_ref") is None else str(data["artifact_ref"]),
        argv_digest=str(required("argv_digest")),
        authored_argv0=str(required("authored_argv0")),
        timeout_seconds=int(required("timeout_seconds")),
        cwd_policy=str(required("cwd_policy")),
        invocation_path=(
            None if data.get("invocation_path") is None else str(data["invocation_path"])
        ),
        canonical_path=(
            None if data.get("canonical_path") is None else str(data["canonical_path"])
        ),
        stat_fingerprint=(
            None if fingerprint is None
            else StatFingerprint(
                st_dev=int(fingerprint["st_dev"]),
                st_ino=int(fingerprint["st_ino"]),
                st_mode=int(fingerprint["st_mode"]),
                st_size=int(fingerprint["st_size"]),
                st_mtime_ns=int(fingerprint["st_mtime_ns"]),
            )
        ),
        environment_policy=str(required("environment_policy")),
        path_source=str(required("path_source")),
        path_digest=str(required("path_digest")),
        exit_code=optional_int("exit_code"),
        signal=optional_int("signal"),
        error_class=None if data.get("error_class") is None else str(data["error_class"]),
        stdout_byte_count=optional_int("stdout_byte_count"),
        stdout_sha256=None if data.get("stdout_sha256") is None else str(data["stdout_sha256"]),
        stdout_body_omitted=(
            None if data.get("stdout_body_omitted") is None
            else bool(data["stdout_body_omitted"])
        ),
        stderr_byte_count=optional_int("stderr_byte_count"),
        stderr_sha256=None if data.get("stderr_sha256") is None else str(data["stderr_sha256"]),
        stderr_body_omitted=(
            None if data.get("stderr_body_omitted") is None
            else bool(data["stderr_body_omitted"])
        ),
        untrusted_diagnostic=(
            None if capture is None
            else UntrustedDiagnosticCapture(
                stdout_tail_base64=str(capture["stdout_tail_base64"]),
                stdout_tail_truncated=bool(capture["stdout_tail_truncated"]),
                stderr_tail_base64=str(capture["stderr_tail_base64"]),
                stderr_tail_truncated=bool(capture["stderr_tail_truncated"]),
            )
        ),
        started_at=started_at,
        duration_seconds=duration_seconds,
    )


def atomic_write_text(path: Path, text: str, *, replace_file: Replace = os.replace) -> None:
    """Publish one complete file or leave the previous file untouched."""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as temporary:
            temporary.write(text)
            temporary.flush()
            os.fsync(temporary.fileno())
        replace_file(temporary_name, str(path))
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def atomic_write_json(
    path: Path, value: Mapping[str, Any], *, replace_file: Replace = os.replace
) -> None:
    text = json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    atomic_write_text(path, text, replace_file=replace_file)


def read_dispatch_hold(path: Path) -> DispatchHold | HoldRefusal | None:
    """Read the one dispatch hold record at ``path``; fail closed.

    ``None`` means exactly one thing: nothing exists at ``path``. Anything
    that exists and cannot be read as a hold record -- a directory, a
    dangling link, unreadable bytes, truncated or foreign JSON -- is a
    ``HoldRefusal``, never ``None``, so no unreadable request is silently
    treated as no request (CP-8). The read is bounded; the bytes are not
    trusted and are never copied into the refusal.
    """

    if not os.path.lexists(path):
        return None
    try:
        with path.open("rb") as handle:
            raw = handle.read(HOLD_RECORD_MAX_BYTES + 1)
    except OSError:
        return HoldRefusal(REFUSAL_UNREADABLE)
    try:
        return dispatch_hold_from_json(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValidationError, RecursionError):
        return HoldRefusal(REFUSAL_MALFORMED)


def create_dispatch_hold(path: Path, hold: DispatchHold) -> None:
    """Publish one complete hold record at ``path``, only if nothing is there.

    Raises ``FileExistsError`` when anything -- a record, a directory, a
    dangling link -- already occupies ``path``, and never replaces it. The
    record is written to a temporary file first and linked into place, so the
    engine can never observe a partial record, and two concurrent requests
    cannot both succeed. Where the filesystem cannot link, the same
    exclusivity is kept by an existence check followed by an atomic rename.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as temporary:
            temporary.write(dispatch_hold_to_json(hold))
            temporary.flush()
            os.fsync(temporary.fileno())
        try:
            os.link(temporary_name, path)
        except FileExistsError:
            raise
        except OSError:
            if os.path.lexists(path):
                raise FileExistsError(str(path)) from None
            os.replace(temporary_name, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass


def write_run_snapshot(path: Path, run: Run, *, replace_file: Replace = os.replace) -> None:
    # A persistence-causing transition is the sole permitted legacy upgrade.
    # Read-only loads/projections retain v1 exactly; a failed replacement leaves
    # its previous bytes intact through atomic_write_text.
    persisted = replace(run, schema_version=2) if run.schema_version == 1 else run
    atomic_write_text(path, run_to_json(persisted), replace_file=replace_file)


def write_dispatch_marker(
    path: Path,
    marker: DispatchMarker,
    *,
    replace_file: Replace = os.replace,
) -> None:
    atomic_write_json(path, dispatch_marker_to_data(marker), replace_file=replace_file)


def load_dispatch_marker(path: Path) -> DispatchMarker:
    return dispatch_marker_from_json(path.read_text(encoding="utf-8"))


def recover_uncertain_dispatch(
    run: Run,
    marker: DispatchMarker | None,
    *,
    current_head: str,
    actual_commits: tuple[str, ...] = (),
) -> Run:
    """Conservatively charge an uncertain marked invocation and never replay it."""

    if marker is None:
        return run
    if marker.run_id != run.run_id:
        raise ReductionError("dispatch marker Run identity mismatch")
    if marker.budget_reserved != 1:
        raise ReductionError("dispatch marker must reserve exactly one Hop")

    existing = next((hop for hop in run.hops if hop.hop_id == marker.hop_id), None)
    if existing is None:
        if marker.base_head != run.current_head:
            raise ReductionError("dispatch marker base HEAD mismatch")
        if marker.sequence != run.hop_used + 1:
            raise ReductionError("dispatch marker sequence mismatch")
        charged = record_hop(
            run,
            Hop(
                hop_id=marker.hop_id,
                sequence=marker.sequence,
                phase=run.phase,
                role=UNCERTAIN_DISPATCH_ROLE,
                context="fresh",
                started_at="unknown",
                ended_at=None,
                base_head=marker.base_head,
                end_head=current_head,
                actual_commits=actual_commits,
                invocation_status="acceptance_not_disproved",
                outcome=UNCERTAIN_DISPATCH_OUTCOME,
                finding_delta_ids=(),
                evidence_refs=(),
                applied_route=None,
                stop_reason=UNCERTAIN_DISPATCH_HOP_STOP_REASON,
                summary="Invocation may have been accepted; charged without replay.",
                attribution=UNCERTAIN_DISPATCH_ATTRIBUTION,
                pre_route_anchor_sha256=marker.pre_route_anchor_sha256,
            ),
        )
    else:
        if existing.sequence != marker.sequence:
            raise ReductionError("dispatch marker conflicts with charged Hop")
        if existing.pre_route_anchor_sha256 != marker.pre_route_anchor_sha256:
            raise ReductionError("dispatch marker anchor conflicts with charged Hop")
        charged = replace(run, current_head=current_head)
    return require_reconcile(
        charged, reason=INTERRUPTION_RECONCILE_REASON, current_head=current_head,
    )


def execution_evidence_run_identity(run: Run) -> ExecutionEvidenceRunIdentity:
    return ExecutionEvidenceRunIdentity(
        run_id=run.run_id,
        work_item_id=run.work_item_id,
        profile_id=run.profile_id,
        profile_revision=run.profile_revision,
    )


def load_execution_evidence(
    path: Path,
) -> ExecutionEvidenceDocument | LegacyExecutionEvidenceDocument:
    return execution_evidence_from_json(path.read_text(encoding="utf-8"))


def publish_execution_evidence(
    path: Path,
    run_identity: ExecutionEvidenceRunIdentity,
    attempt: StagedQualificationAttempt,
    *,
    replace_file: Replace = os.replace,
) -> tuple[ExecutionEvidenceDocument, str]:
    """Append one schema-4 row atomically, preserving all predecessor rows."""

    if path.exists():
        original = path.read_text(encoding="utf-8")
        parsed = execution_evidence_from_json(original)
        if not isinstance(parsed, ExecutionEvidenceDocument):
            raise ReductionError("legacy execution evidence cannot be extended as schema 4")
        if parsed.run != run_identity:
            raise ReductionError("execution evidence Run identity conflict")
        for existing in parsed.attempts:
            same_hop = (
                existing.hop_id == attempt.hop_id
                or existing.hop_sequence == attempt.hop_sequence
            )
            same_invocation = existing.invocation_id == attempt.invocation_id
            if existing == attempt:
                return parsed, original
            if same_hop or same_invocation:
                raise ReductionError("conflicting duplicate execution evidence attempt")
        document = replace(parsed, attempts=(*parsed.attempts, attempt))
    else:
        document = ExecutionEvidenceDocument(4, run_identity, (attempt,))
    text = execution_evidence_to_json(document)
    atomic_write_text(path, text, replace_file=replace_file)
    return document, text


USAGE_RECORD_SCHEMA_VERSION = 1


def write_usage_record(
    path: Path,
    run_id: str,
    hop_id: str,
    record: Mapping[str, Any],
    *,
    replace_file: Replace = os.replace,
) -> dict[str, Any]:
    """Append one invocation's usage record atomically, keyed by Hop id.

    Idempotent for an identical repeat (a resumed/re-checked Hop); refuses a
    conflicting duplicate for the same Hop id rather than silently
    overwriting it. Adds no new write surface beyond this one bounded
    checkout-scoped leaf, with the same crash-safety discipline as
    ``write_run_snapshot``/``publish_execution_evidence``.
    """

    if path.exists():
        document = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(document, dict)
            or document.get("schema_version") != USAGE_RECORD_SCHEMA_VERSION
            or document.get("run_id") != run_id
        ):
            raise ReductionError("usage record Run identity conflict")
        records = dict(document.get("records") or {})
        existing = records.get(hop_id)
        if existing == record:
            return document
        if existing is not None:
            raise ReductionError("conflicting duplicate usage record for Hop")
        records[hop_id] = dict(record)
    else:
        records = {hop_id: dict(record)}
    document = {"schema_version": USAGE_RECORD_SCHEMA_VERSION, "run_id": run_id, "records": records}
    atomic_write_json(path, document, replace_file=replace_file)
    return document


def trusted_qualification_index_for_run(
    run: Run,
    document: ExecutionEvidenceDocument,
    *,
    marker: DispatchMarker | None = None,
) -> TrustedQualificationIndex:
    """Validate the exact Run/evidence pair and exclude abandoned staged rows."""

    identity = execution_evidence_run_identity(run)
    if document.run != identity:
        raise ReductionError("execution evidence identity does not match Run")
    if run.schema_version != 3:
        return TrustedQualificationIndex.empty()

    hops_by_id = {hop.hop_id: hop for hop in run.hops}
    paired: list[StagedQualificationAttempt] = []
    paired_hops: set[str] = set()
    for attempt in document.attempts:
        hop = hops_by_id.get(attempt.hop_id)
        if hop is None or hop.sequence != attempt.hop_sequence:
            raise ReductionError("execution evidence row references an unknown Hop")
        if hop.role == UNCERTAIN_DISPATCH_ROLE:
            if (
                marker is None
                or marker.run_id != run.run_id
                or marker.hop_id != attempt.hop_id
                or marker.sequence != attempt.hop_sequence
                or marker.invocation_id != attempt.invocation_id
                or marker.pre_route_anchor_sha256 != attempt.pre_route_anchor_sha256
                or hop.pre_route_anchor_sha256 != attempt.pre_route_anchor_sha256
            ):
                raise ReductionError("abandoned staged evidence lacks exact marker correlation")
            continue
        if hop.pre_route_anchor_sha256 is None:
            raise ReductionError("execution evidence row is unpaired")
        if (
            attempt.pre_route_anchor_sha256 != hop.pre_route_anchor_sha256
            or attempt.phase != hop.phase
            or attempt.workflow_role != hop.role
            or attempt.outcome != hop.outcome
            or attempt.base_head != hop.base_head
            or attempt.end_head != hop.end_head
            or attempt.actual_commits != hop.actual_commits
        ):
            raise ReductionError("execution evidence row conflicts with Hop provenance")
        paired.append(attempt)
        paired_hops.add(hop.hop_id)
    missing = [
        hop.hop_id
        for hop in run.hops
        if (
            hop.pre_route_anchor_sha256 is not None
            and hop.role != UNCERTAIN_DISPATCH_ROLE
            and hop.hop_id not in paired_hops
        )
    ]
    if missing:
        raise ReductionError("Run Hop anchor lacks paired execution evidence")
    return TrustedQualificationIndex(identity, tuple(paired))


def _qualification_index_for_inputs(
    run: Run,
    execution_evidence_json: str | None,
    *,
    marker: DispatchMarker | None = None,
) -> TrustedQualificationIndex:
    """Validate pair authority while retaining historical no-anchor semantics."""

    anchored_hops = tuple(
        hop
        for hop in run.hops
        if hop.pre_route_anchor_sha256 is not None
        and hop.role != UNCERTAIN_DISPATCH_ROLE
    )
    if execution_evidence_json is None:
        if run.schema_version == 3 and anchored_hops:
            raise ReductionError("Run Hop anchor lacks paired execution evidence")
        return TrustedQualificationIndex.empty()
    document = execution_evidence_from_json(execution_evidence_json)
    if isinstance(document, ExecutionEvidenceDocument):
        return trusted_qualification_index_for_run(run, document, marker=marker)
    if run.schema_version == 3 and anchored_hops:
        raise ReductionError("anchored Run requires schema-4 execution evidence")
    return TrustedQualificationIndex.empty()


def qualification_index_for_inputs(
    run: Run,
    execution_evidence_json: str | None,
    *,
    marker: DispatchMarker | None = None,
) -> TrustedQualificationIndex:
    """Expose the one strict qualification-input policy to live consumers."""

    return _qualification_index_for_inputs(run, execution_evidence_json, marker=marker)


def checkpoint_projection(
    run: Run,
    profile: WorkflowProfile,
    *,
    observations: tuple[Observation, ...] = (),
    qualified_cycle_limit: int | None = None,
    execution_evidence_json: str | None = None,
    dispatch_marker: DispatchMarker | None = None,
    dispatch_hold: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a compact view, optionally including replay-derived convergence facts.

    ``dispatch_hold`` (FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, P1) is the
    ``dispatch_hold.dispatch_hold_projection`` of a Run the engine stopped at
    a hold, carried under ``state`` so ``wfc status`` can show it without
    reading a second file. Omitted when ``None``, so every other checkpoint
    keeps its exact bytes.
    """

    evidence_digest = (
        None
        if execution_evidence_json is None
        else hashlib.sha256(execution_evidence_json.encode("utf-8")).hexdigest()
    )
    qualification_index = _qualification_index_for_inputs(
        run, execution_evidence_json, marker=dispatch_marker
    )
    validate_convergence_route_history(run, profile, qualification_index)
    projection = {
        "identity": {
            "work_item_id": run.work_item_id,
            "run_id": run.run_id,
            "profile": f"{run.profile_id}@{run.profile_revision}",
            "policy": f"{run.policy_id}@{run.policy_revision}",
            # This projection is published alongside the immutable Run
            # snapshot.  It records the exact snapshot bytes it projects so a
            # later preparation action cannot silently turn a changed
            # ``run.json`` into new predecessor truth.
            "run_json_sha256": hashlib.sha256(run_to_json(run).encode("utf-8")).hexdigest(),
            "execution_evidence_sha256": evidence_digest,
        },
        "heads": {"baseline": run.baseline_head, "current": run.current_head},
        "state": {
            "phase": run.phase,
            "status": run.status.value,
            "reconcile_reason": run.reconcile_reason,
            "reconcile_anchor": run.reconcile_anchor,
            "stop_reason": run.stop_reason,
            "human_question": run.human_question,
            "semantic_stop": None if run.semantic_stop is None else {
                "kind": run.semantic_stop.kind,
                "question": run.semantic_stop.question,
                "source_hop_id": run.semantic_stop.source_hop_id,
            },
            "successor_provenance": None if run.successor_provenance is None else {
                "predecessor_run_id": run.successor_provenance.predecessor_run_id,
                "predecessor_work_item_id": run.successor_provenance.predecessor_work_item_id,
                "predecessor_final_head": run.successor_provenance.predecessor_final_head,
                "authority_decision_ref": run.successor_provenance.authority_decision_ref,
                "authority_decision_sha256": run.successor_provenance.authority_decision_sha256,
                "continuation_descriptor_sha256": run.successor_provenance.continuation_descriptor_sha256,
                "salvage_manifest_sha256": run.successor_provenance.salvage_manifest_sha256,
            },
            "anomalies": list(run.anomalies),
            "child_run_id": run.child_run_id,
            "suspension_head": run.suspension_head,
            # QW3 (C2): observation only, never ledger state (see
            # ``findings`` below); present only when the stopped Run carries
            # a proposal, so every other checkpoint keeps its exact bytes.
            **(
                {
                    "proposed_findings": [
                        {
                            "invariant": item.invariant,
                            "blocking": item.blocking,
                            "evidence_refs": list(item.evidence_refs),
                        }
                        for item in run.proposed_findings
                    ]
                }
                if run.proposed_findings
                else {}
            ),
            **(
                {"dispatch_hold": dict(dispatch_hold)}
                if dispatch_hold is not None
                else {}
            ),
        },
        # O8: ``limit`` is the *effective* ceiling and ``extended_by`` the
        # total a recorded maintainer extension added to the admitted one, so
        # a checkpoint states the budget it was projected under rather than
        # leaving the ceiling to be inferred. ``used`` is never reduced by an
        # extension (`WFC-AUTO-05`).
        "budget": {
            "used": run.hop_used,
            "remaining": run.hop_remaining,
            "limit": run.hop_limit,
            "extended_by": run.extended_hops,
        },
        "hops": [
            {
                "hop_id": hop.hop_id,
                **({"phase": hop.phase} if run.schema_version == 3 else {}),
                "role": hop.role,
                "outcome": hop.outcome,
                "range": f"{hop.base_head}..{hop.end_head}",
                "finding_delta_ids": list(hop.finding_delta_ids),
                "evidence_refs": list(hop.evidence_refs),
                "route": hop.applied_route,
                "summary": hop.summary,
                "attribution": hop.attribution,
                **(
                    {
                        "requested_route": hop.requested_route,
                        "applied_route": hop.applied_route,
                        "route_reason": hop.route_reason,
                    }
                    if run.schema_version == 3
                    else {}
                ),
            }
            for hop in run.hops
        ],
        "findings": [
            {
                "finding_id": finding.finding_id,
                "state": finding.state.value,
                "blocking": finding.blocking,
                "introduced_by_hop": finding.introduced_by_hop,
                "changed_by_hop": finding.changed_by_hop,
                "evidence_refs": list(finding.evidence_refs),
            }
            for finding in run.findings
        ],
        "evidence": [observation_to_data(observation) for observation in observations],
        "next_permitted_route_keys": list(permitted_route_keys(run, profile)),
    }
    if qualified_cycle_limit is not None:
        facts = derive_convergence_facts(
            run, qualification_index, qualified_cycle_limit
        )
        projection["convergence_facts"] = [
            {
                "finding_id": fact.finding_id,
                "strategy_generation": fact.strategy_generation,
                "qualified_cycle_count": fact.qualified_cycle_count,
                "qualified_cycle_limit": fact.qualified_cycle_limit,
                "goalpost_reached": fact.goalpost_reached,
                "source_evaluator_hops": list(fact.source_evaluator_hops),
            }
            for fact in facts
        ]
        if run.schema_version == 3:
            latest_coverage: dict[str, dict[str, Any]] = {}
            latest_evaluation: dict[str, dict[str, Any]] = {}
            for hop in run.hops:
                for claim in hop.coverage_claims:
                    latest_coverage[claim.finding_id] = {
                        "source_hop_id": hop.hop_id,
                        "disposition": claim.disposition.value,
                        "evidence_refs": list(claim.evidence_refs),
                        "attribution": "agent_attributed",
                    }
                for assessment in hop.convergence_assessments:
                    latest_evaluation[assessment.finding_id] = {
                        "source_hop_id": hop.hop_id,
                        "correction_hop_id": assessment.correction_hop_id,
                        "result": assessment.result.value,
                        "evidence_refs": list(assessment.evidence_refs),
                        "attribution": "agent_attributed",
                    }
            projection["convergence"] = {
                "attribution": "coordinator_derived",
                "open_tracked_obligations": [
                    {
                        "finding_id": finding.finding_id,
                        "owner": finding.correction_obligation.owner.value,
                        "introduced_by_hop": finding.correction_obligation.introduced_by_hop,
                        "invariant": finding.invariant,
                        "evidence_refs": list(finding.evidence_refs),
                        "semantic_attribution": "agent_attributed",
                        "latest_coverage": latest_coverage.get(finding.finding_id),
                        "latest_evaluation": latest_evaluation.get(finding.finding_id),
                    }
                    for finding in sorted(run.findings, key=lambda item: item.finding_id)
                    if (
                        finding.correction_obligation is not None
                        and finding.state.value == "open"
                        and finding.blocking
                    )
                ],
                "facts": [
                    {
                        "finding_id": fact.finding_id,
                        "strategy_generation": fact.strategy_generation,
                        "qualified_cycle_count": fact.qualified_cycle_count,
                        "qualified_cycle_limit": fact.qualified_cycle_limit,
                        "goalpost_reached": fact.goalpost_reached,
                        "source_evaluator_hops": list(fact.source_evaluator_hops),
                    }
                    for fact in facts
                ],
                "escape_routes": [
                    {
                        "evaluator_hop_id": hop.hop_id,
                        "triggering_finding_ids": [
                            item
                            for item in (hop.route_reason or "").partition(":")[2].split(",")
                            if item
                        ],
                        "trigger_generations": {
                            finding_id: sum(
                                1
                                for prior in run.hops[:index]
                                if prior.strategy_assessment is not None
                                and prior.strategy_assessment.result.value == "accepted"
                                and finding_id in prior.strategy_assessment.finding_ids
                            )
                            for finding_id in (hop.route_reason or "").partition(":")[2].split(",")
                            if finding_id
                        },
                        "requested_route": hop.requested_route,
                        "applied_route": hop.applied_route,
                        "route_reason": hop.route_reason,
                        "attribution": "coordinator_derived",
                        "state": (
                            "consumed" if any(
                                item.strategy_assessment is not None
                                and item.strategy_assessment.escape_hop_id == hop.hop_id
                                and item.strategy_assessment.result.value == "accepted"
                                for item in run.hops
                            ) else "unconsumed"
                        ),
                        "diagnosis": next(({"hop_id": item.hop_id, "classification": item.diagnosis.classification.value, "analysis": item.diagnosis.analysis, "evidence_refs": list(item.diagnosis.evidence_refs), "attribution": "agent_attributed"} for item in run.hops if item.diagnosis is not None and item.diagnosis.escape_hop_id == hop.hop_id), None),
                        "strategy_revision": next(({"hop_id": item.hop_id, "kind": item.strategy_revision.kind.value, "plan": item.strategy_revision.plan, "evidence_refs": list(item.strategy_revision.evidence_refs), "attribution": "agent_attributed"} for item in reversed(run.hops) if item.strategy_revision is not None and item.strategy_revision.escape_hop_id == hop.hop_id), None),
                        "strategy_assessment": next(({"hop_id": item.hop_id, "result": item.strategy_assessment.result.value, "evidence_refs": list(item.strategy_assessment.evidence_refs), "attribution": "agent_attributed"} for item in reversed(run.hops) if item.strategy_assessment is not None and item.strategy_assessment.escape_hop_id == hop.hop_id), None),
                    }
                    for index, hop in enumerate(run.hops)
                    if hop.route_reason is not None
                    and hop.route_reason.startswith("convergence_escape:")
                ],
            }
    return projection


def validate_checkpoint_inputs(
    checkpoint: Mapping[str, Any],
    run: Run,
    *,
    execution_evidence_json: str | None,
    dispatch_marker: DispatchMarker | None = None,
) -> None:
    """Reject a checkpoint that is not bound to one valid authoritative pair."""

    _qualification_index_for_inputs(
        run, execution_evidence_json, marker=dispatch_marker
    )

    try:
        identity = checkpoint["identity"]
        run_digest = identity["run_json_sha256"]
        evidence_digest = identity["execution_evidence_sha256"]
    except (KeyError, TypeError) as error:
        raise ReductionError("checkpoint lacks dual-input identity") from error
    expected_run = hashlib.sha256(run_to_json(run).encode("utf-8")).hexdigest()
    expected_evidence = (
        None
        if execution_evidence_json is None
        else hashlib.sha256(execution_evidence_json.encode("utf-8")).hexdigest()
    )
    if run_digest != expected_run:
        raise ReductionError("checkpoint Run digest mismatch")
    if evidence_digest != expected_evidence:
        raise ReductionError("checkpoint execution-evidence digest mismatch")


__all__ = [
    "atomic_write_json",
    "checkpoint_projection",
    "execution_evidence_run_identity",
    "load_execution_evidence",
    "load_dispatch_marker",
    "observation_to_data",
    "load_run",
    "recover_uncertain_dispatch",
    "publish_execution_evidence",
    "qualification_index_for_inputs",
    "trusted_qualification_index_for_run",
    "validate_checkpoint_inputs",
    "write_dispatch_marker",
    "write_run_snapshot",
]
