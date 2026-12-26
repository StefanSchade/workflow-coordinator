"""BP6a: a pure, read-only, default-deny projection of an archived Attempt.

``project_audit`` builds ``wfc.audit/1`` from the raw files a ``wfc archive``
run already copied and verified (``manifest.json``, ``run/operator-plan.json``,
``run/operator-summary.json``, ``run/checkouts/<id>/run.json``,
``run/checkouts/<id>/execution-evidence.json``, and, only for a Run that
declared development resources, ``run/checkouts/<id>/development-resources.json``,
and, only for a Run that dispatched Claude, ``run/checkouts/<id>/provider-access.json``,
and, only for a Run archived while a dispatch hold was recorded,
``run/checkouts/<id>/dispatch-hold.json``).
Before projecting, every copied raw file is checked for an Anthropic-key
shape and an unredacted API key file in retained Claude settings
(``_guard_raw_credentials``). Every field of the result is
read from an explicit, named source key by an explicit allow-list -- there is
no copy-and-scrub of any source object. A field whose source file or key is
absent is omitted or set to ``null`` and the omission is named in ``limits``;
nothing is guessed.

This module never writes to, reads git state from, or re-derives trust for the
raw archive; it only reads the files ``wfc archive`` already placed and
verified. It performs no Git operation and never touches ``manifest.json`` or
any raw file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..api_access import REDACTED_KEY_FILE, contains_key_shape, settings_name_a_key_file
from ..dispatch_hold import (
    DISPATCH_HOLD_FILENAME,
    HOLD_REASON_PROVENANCE,
    REFUSAL_FOREIGN,
    DispatchHold,
    HoldRefusal,
)
from ..persistence import read_dispatch_hold
from ..reducer import DISPATCH_HOLD_STOP_REASON

_RAW_RETENTION_CHOICES = ("local", "commit", "discard")
# The provider-channel file an ``api_key`` launch's helper is written into.
CLAUDE_SETTINGS_NAME = "claude-closed-settings.json"

SCHEMA = "wfc.audit/1"

_CHECKOUT_RUN_RE = re.compile(r"^run/checkouts/([^/]+)/run\.json$")

_RUN_KEYS = frozenset({
    "run_id", "work_item_id", "status", "stop_reason", "hops_used", "hop_limit",
    "baseline_head", "final_head", "worktree_clean", "human_question_present",
    "semantic_stop_present", "budget_extensions",
    # O10B: one of the three closed reconcile reasons, or null. Without it a
    # report cannot tell a proven-quiescent post-dispatch interruption --
    # which `wfc resume` now recovers -- from any other `reconcile_required`
    # Run, and would have to keep asserting a conflicting state the recovery
    # predicate proves is absent. A closed enum, so it carries no path and
    # no free text.
    "reconcile_reason",
})
# O8: one recorded maintainer Hop-budget extension, projected *structurally*.
# The authority statement's free text is deliberately absent and represented
# by its SHA-256: this projection is default-deny and passes a privacy guard
# that refuses any absolute path, private string or remote URL, and an
# operator's free-text sentence must never be able to decide whether a Run is
# archivable at all. The verbatim statement is in the archived raw
# ``run.json``, and this digest ties the two together.
_BUDGET_EXTENSION_KEYS = frozenset({
    "sequence", "granted_at", "additional_hops", "hop_limit_before", "hop_limit_after",
    "hop_used_at_grant", "run_status_at_grant", "stop_reason_at_grant",
    "current_head_at_grant", "authority_sha256",
})
_AGENT_CONTRACT_KEYS = frozenset({"id", "version", "sha256"})
_GOVERNANCE_KEYS = frozenset({
    "policy_id", "policy_revision", "profile_id", "profile_revision",
    "agent_contract", "governing_inputs", "component_digests", "role_bindings",
    "executable", "phase_bindings", "execution_envelope_sha256",
})
_COMPONENT_DIGEST_KEYS = frozenset({"path", "digest"})
_EXECUTABLE_KEYS = frozenset({"name"})
_HOP_KEYS = frozenset({
    "hop_id", "sequence", "phase", "role", "adapter", "model", "reasoning", "boundary",
    "outcome", "applied_route", "commits", "finding_delta_ids", "usage",
    "evidence",
})
# S4 of FTR-WFC-ANTHROPIC-API-ADAPTER added to the per-Hop and per-model usage
# entries: ``access``, the cache-creation split, ``server_tool_requests``,
# ``turns`` and, for an ``api_key`` Hop only, the provider's estimate. Each is
# projected only when the record reports it, so an archive without them
# reprojects byte-identically.
_HOP_USAGE_BASE_KEYS = frozenset({
    "coverage", "input_tokens", "output_tokens", "cache_read_tokens",
    "cache_creation_tokens", "reasoning_output_tokens",
    "input_includes_cache_read", "per_model",
})
_HOP_USAGE_KEYS = _HOP_USAGE_BASE_KEYS | {
    "access", "server_tool_requests", "cache_creation_5m_tokens", "cache_creation_1h_tokens",
    "turns", "estimated_cost_usd", "cost_basis",
}
_MODEL_USAGE_BASE_KEYS = frozenset({
    "model", "input_tokens", "output_tokens", "cache_read_tokens",
    "cache_creation_tokens", "reasoning_output_tokens",
})
_MODEL_USAGE_KEYS = _MODEL_USAGE_BASE_KEYS | {
    "server_tool_requests", "cache_creation_5m_tokens", "cache_creation_1h_tokens",
    "estimated_cost_usd", "cost_basis",
}
_USAGE_METRIC_NAMES = (
    "input_tokens", "output_tokens", "cache_read_tokens",
    "cache_creation_tokens", "reasoning_output_tokens",
)
# Aggregated only when some invocation reports them: (name, path in a record).
_USAGE_OPTIONAL_METRICS = (
    ("cache_creation_5m_tokens", ("cache_creation_5m_tokens",)),
    ("cache_creation_1h_tokens", ("cache_creation_1h_tokens",)),
    ("web_search_requests", ("server_tool_requests", "web_search")),
    ("web_fetch_requests", ("server_tool_requests", "web_fetch")),
)
_USAGE_ALL_METRIC_NAMES = frozenset({
    *_USAGE_METRIC_NAMES, *(name for name, _ in _USAGE_OPTIONAL_METRICS), "estimated_cost_usd",
})
_USAGE_FIGURE_KEYS = frozenset({"value", "lower_bound"})
_ESTIMATE_FIGURE_KEYS = frozenset({"value", "lower_bound", "basis", "access"})
_USAGE_SUMMARY_KEYS = frozenset({
    "coverage_counts", "totals", "by_role", "by_model", "by_access", "billed_usage_unmeasured_hops",
})
_ACCESS_BUCKETS = ("subscription", "api_key")
_ACCESS_UNSPECIFIED = "unspecified"
_ACCESS_API_KEY = "api_key"
_COST_BASIS_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
_COVERAGE_COUNT_KEYS = frozenset({"complete", "partial", "none"})
_EVIDENCE_KEYS = frozenset({
    "command_name", "status", "exit_code", "argv_digest", "error_class",
    "stdout_sha256", "stderr_sha256", "executable_identity_stable",
})
_FINDING_KEYS = frozenset({
    "finding_id", "state", "blocking", "disposition", "introduced_by_hop",
    "changed_by_hop",
})
_PRESERVATION_KEYS = frozenset({
    "outcome", "ref", "commit", "tree", "file_count", "bytes", "quiescence",
    "reason_code",
})
_LIFECYCLE_KEYS = frozenset({"classification", "preservation"})
_RAW_FILE_KEYS = frozenset({"path", "sha256", "bytes"})
_RAW_KEYS = frozenset({"retention", "manifest_sha256", "files"})
_TOP_KEYS = frozenset({
    "schema", "attempt_id", "run", "governance", "hops", "findings",
    "anomaly_count", "lifecycle", "raw", "limits", "usage", "development", "access",
    # QW3 (C2): present only for a Run that stopped for human authority or a
    # scope change *and* whose stopped Hop proposed Findings.
    "proposed_findings",
    # FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, P2: present only for a Run archived
    # while a dispatch hold record existed (see ``_dispatch_hold_entry``).
    "dispatch_hold",
})
# FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, P2: the audit's view of a dispatch
# hold. The operator's ``--reason`` is free text and this projection is
# sanitized by contract, so it is deliberately absent: the entry carries only
# the closed state (``held`` or ``refused``), the refusal's fixed name, the
# validated UTC instant the hold was requested, the fixed marker saying the
# reason is operator-supplied text (never its content) and the boundary at
# which the engine stopped the Run. The reason is read by the operator
# surfaces from the live record (``wfc status``, ``wfc resume --preview``) or
# from the archived raw record (``wfc report``), never from this document.
_DISPATCH_HOLD_KEYS = frozenset({
    "state", "refusal", "requested_at", "reason_class", "observed_before_hop",
})
# QW3 (C2): one Finding a stopped Hop proposed, projected as observation only.
# It is not ledger state and carries no ``finding_id`` or state, so the closed
# set has exactly the three fields ``Run.proposed_findings`` records.
_PROPOSED_FINDING_KEYS = frozenset({"invariant", "blocking", "evidence_refs"})
# What a proposed Finding's agent-authored text becomes when the privacy guard
# would refuse it: the archive stays projectable, the entry and its blocking
# flag stay visible, only the offending text is withheld.
_WITHHELD_TEXT = "[withheld]"
# S2 of FTR-WFC-ANTHROPIC-API-ADAPTER: one Claude invocation's intended access
# and its checked effective authentication, from ``provider-access.json``.
# Enum values and the cap only; the record never holds a path or a key.
_ACCESS_KEYS = frozenset({
    "invocation_id", "hop_id", "phase", "adapter", "boundary", "access", "max_budget_usd",
    "key_file", "authentication",
})
_AUTHENTICATION_KEYS = frozenset({
    "expected_auth_method", "expected_api_key_source", "auth_method", "api_key_source", "outcome",
    "reason",
})
# S6 of FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION: one invocation's resolved
# development resources, projected structurally. The resolved host paths and
# path_prepend entries are absolute and stay in the raw record only (the
# privacy guard refuses absolute paths); names, classes, the launch variable
# naming each path, the identity kind and the check outcomes are projected.
_DEVELOPMENT_KEYS = frozenset({
    "invocation_id", "phase", "adapter", "boundary", "resources", "path_prepend_entries",
    "shared", "agent_only", "store_selection",
})
_DEVELOPMENT_RESOURCE_KEYS = frozenset({"name", "class", "path_from", "kind"})
_STORE_SELECTION_KEYS = frozenset({"kind", "name", "outcome"})

_LIMIT_USAGE_NOT_REPORTED = "usage_not_reported"
_LIMIT_USAGE_PARTIALLY_REPORTED = "usage_partially_reported"
# S4: an ``api_key`` Hop whose usage is unknown (a timeout, a killed provider,
# no result) -- the invocation was billed all the same.
_LIMIT_BILLED_USAGE_UNMEASURED = "billed_usage_unmeasured"
_LIMIT_NO_LIFECYCLE_FACTS = "no_lifecycle_facts"
_LIMIT_PRESERVATION_NOT_RECORDED = "preservation_not_recorded"
_LIMIT_GOVERNANCE_NOT_RECORDED = "governance_not_recorded"
_LIMIT_RUN_SUMMARY_NOT_RECORDED = "run_summary_not_recorded"
_LIMIT_TRUSTED_EVIDENCE_NOT_RECORDED = "trusted_evidence_not_recorded"

_WINDOWS_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
_REMOTE_URL_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.\-]*://|\bgit@[\w.\-]+:")
_PATH_COMPONENT_RE = re.compile(r"[\\/]")
_TOKEN_RE = re.compile(r"[^0-9A-Za-z_]+")


class AuditError(RuntimeError):
    """A structural refusal: the archive is not projectable as given."""


class ProjectionError(RuntimeError):
    """The privacy guard refused to produce output; names only the JSON path."""


def _assert_keys(value: Mapping[str, Any], allowed: frozenset[str], *, context: str) -> None:
    extra = set(value.keys()) - allowed
    if extra:
        raise AuditError(f"internal: {context} carries unexpected keys {sorted(extra)}")


def _load_manifest(attempt_dir: Path) -> dict:
    manifest_path = attempt_dir / "manifest.json"
    if not manifest_path.is_file():
        raise AuditError(f"missing manifest.json under {attempt_dir}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise AuditError(f"manifest.json does not parse: {error}") from error
    if not isinstance(manifest, dict):
        raise AuditError("manifest.json does not contain a JSON object")
    copied = manifest.get("copied_files")
    if not isinstance(copied, list) or not copied:
        raise AuditError("manifest.json lists no copied files")
    return manifest


def _copied_relpaths(manifest: dict) -> frozenset[str]:
    paths = set()
    for entry in manifest["copied_files"]:
        if isinstance(entry, dict) and isinstance(entry.get("path"), str):
            paths.add(entry["path"])
    return frozenset(paths)


def _read_copied_json(attempt_dir: Path, relpath: str, copied: frozenset[str]) -> dict | None:
    if relpath not in copied:
        return None
    path = attempt_dir / relpath
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise AuditError(f"{relpath} does not parse: {error}") from error
    if not isinstance(data, dict):
        raise AuditError(f"{relpath} does not contain a JSON object")
    return data


def _find_checkout(copied: frozenset[str]) -> tuple[str, str] | None:
    """Return ``(checkout_id, run.json relative path)`` for the single checkout."""

    matches = sorted(
        (match.group(1), relpath)
        for relpath in copied
        for match in (_CHECKOUT_RUN_RE.match(relpath),)
        if match is not None
    )
    return matches[0] if matches else None


def _basename(value: str) -> str:
    return value.replace("\\", "/").rsplit("/", 1)[-1]


def _build_run_section(run_doc: dict, summary_doc: dict | None, limits: list[str]) -> dict:
    final_head = None
    worktree_clean = None
    if summary_doc is not None:
        final_head = summary_doc.get("final_head")
        worktree_clean = summary_doc.get("worktree_clean")
    else:
        limits.append(_LIMIT_RUN_SUMMARY_NOT_RECORDED)
    if final_head is None:
        final_head = run_doc.get("current_head")

    section = {
        "run_id": run_doc.get("run_id"),
        "work_item_id": run_doc.get("work_item_id"),
        "status": run_doc.get("status"),
        "stop_reason": run_doc.get("stop_reason"),
        "hops_used": run_doc.get("hop_used"),
        "hop_limit": run_doc.get("hop_limit"),
        "baseline_head": run_doc.get("baseline_head"),
        "final_head": final_head,
        "worktree_clean": worktree_clean,
        "human_question_present": run_doc.get("human_question") is not None,
        "semantic_stop_present": run_doc.get("semantic_stop") is not None,
        "budget_extensions": _budget_extension_entries(run_doc),
        "reconcile_reason": _reconcile_reason_entry(run_doc),
    }
    _assert_keys(section, _RUN_KEYS, context="run section")
    return section


# The exact set ``reducer.require_reconcile`` can write, and nothing else.
# R-3 adds ``hop_completion_pending``: an accepted Hop that is charged, not
# reduced, and waiting for an explicit ``wfc resume``. It is one more value
# of an existing key -- ``run.json`` gains no field for it.
_RECONCILE_REASONS = frozenset({
    "interruption", "prerequisite_return", "mechanical_recoverable",
    "hop_completion_pending",
})


def _reconcile_reason_entry(run_doc: dict) -> str | None:
    """O10B: the Run's reconcile reason, admitted only from the closed set.

    Default-deny like every other field of this projection: anything that is
    not one of the three reasons the reducer can write -- including an absent
    key and an unrecognised future value -- projects as ``null`` rather than
    being copied through.
    """

    recorded = run_doc.get("reconcile_reason")
    return recorded if recorded in _RECONCILE_REASONS else None


def _budget_extension_entries(run_doc: dict) -> list:
    """O8: every recorded maintainer Hop-budget extension, by explicit key.

    An empty list for every Run that was never extended (which is every Run
    archived before this slice: the key is absent from their ``run.json``).
    """

    recorded = run_doc.get("budget_extensions")
    if not isinstance(recorded, list):
        return []
    entries = []
    for extension in recorded:
        if not isinstance(extension, dict):
            continue
        entry = {
            "sequence": extension.get("sequence"),
            "granted_at": extension.get("granted_at"),
            "additional_hops": extension.get("additional_hops"),
            "hop_limit_before": extension.get("hop_limit_before"),
            "hop_limit_after": extension.get("hop_limit_after"),
            "hop_used_at_grant": extension.get("hop_used_at_grant"),
            "run_status_at_grant": extension.get("run_status_at_grant"),
            "stop_reason_at_grant": extension.get("stop_reason_at_grant"),
            "current_head_at_grant": extension.get("current_head_at_grant"),
            "authority_sha256": extension.get("authority_sha256"),
        }
        _assert_keys(entry, _BUDGET_EXTENSION_KEYS, context="budget extension entry")
        entries.append(entry)
    return entries


def _proposed_finding_entries(
    run_doc: dict, private_strings: Sequence[str], private_tokens: Sequence[str],
) -> list:
    """QW3 (C2): the Findings a stopped Hop proposed, by explicit key.

    Observation only -- a Run that stopped for human authority or a scope
    change never applied them to its ledger -- so they are carried beside, never
    inside, ``findings``. Default-deny: only a well-formed entry is projected,
    and only its invariant, blocking flag and evidence references. Their text is
    the agent's own, and an agent's sentence must never decide whether a Run can
    be archived (the rule of the budget-extension projection above), so a string
    the privacy guard below would refuse is replaced by ``_WITHHELD_TEXT``
    instead of failing the whole projection; the guard itself still runs over
    the finished document. Empty for every Run that proposed nothing, which is
    every Run archived before QW3: the key is absent from their ``run.json``.
    """

    recorded = run_doc.get("proposed_findings")
    if not isinstance(recorded, list):
        return []

    def admitted(text: str) -> str:
        return _WITHHELD_TEXT if _string_violation(text, private_strings, private_tokens) else text

    entries = []
    for item in recorded:
        if not isinstance(item, dict) or not isinstance(item.get("invariant"), str):
            continue
        refs = item.get("evidence_refs")
        entry = {
            "invariant": admitted(item["invariant"]),
            "blocking": item.get("blocking") is True,
            "evidence_refs": (
                [admitted(ref) for ref in refs if isinstance(ref, str)] if isinstance(refs, list) else []
            ),
        }
        _assert_keys(entry, _PROPOSED_FINDING_KEYS, context="proposed finding entry")
        entries.append(entry)
    return entries


def _hold_relpath(checkout_id: str) -> str:
    return f"run/checkouts/{checkout_id}/{DISPATCH_HOLD_FILENAME}"


def read_archived_dispatch_hold(attempt_dir: Path | str) -> DispatchHold | HoldRefusal | None:
    """The archived raw hold record of an Attempt directory, read and never trusted.

    ``None`` means exactly that the manifest lists no ``dispatch-hold.json``
    for the Run's checkout (or lists none that exists): the Run was not
    archived while a hold was recorded, or the raw files are not here. A
    listed record that cannot be read is a ``HoldRefusal``. Read-only; used
    by ``wfc report``, which is the one surface that shows the operator's
    reason from an archive -- the audit projection never carries it.
    """

    attempt_dir = Path(attempt_dir)
    try:
        copied = _copied_relpaths(_load_manifest(attempt_dir))
    except AuditError:
        return None
    checkout = _find_checkout(copied)
    if checkout is None:
        return None
    return _read_listed_dispatch_hold(attempt_dir, copied, checkout[0])


def _read_listed_dispatch_hold(
    attempt_dir: Path, copied: frozenset[str], checkout_id: str,
) -> DispatchHold | HoldRefusal | None:
    relpath = _hold_relpath(checkout_id)
    if relpath not in copied:
        return None
    return read_dispatch_hold(attempt_dir / relpath)


def _dispatch_hold_entry(
    record: DispatchHold | HoldRefusal | None, run_doc: dict,
) -> dict | None:
    """P2: the audit's view of the archived hold record, by explicit key.

    Default-deny and free of the operator's text: the readable record
    contributes only its validated UTC instant, and the marker
    ``reason_class`` is the constant that states the reason is operator-supplied
    (it is never copied from the record, whose bytes are not trusted). A record
    that cannot be read, or that names another Run than the archived one, is
    projected as ``refused`` with the fixed name of the refusal and carries
    nothing it said. ``observed_before_hop`` is the boundary at which the
    engine stopped the Run -- the Hop it would have dispatched, as the
    checkpoint records it -- and is ``null`` while the Run is not stopped at a
    hold, which is a hold recorded but not yet observed.
    """

    if record is None:
        return None
    refusal: str | None = None
    if isinstance(record, HoldRefusal):
        refusal = record.name
    elif record.run_id != run_doc.get("run_id"):
        refusal = REFUSAL_FOREIGN
    hops_used = run_doc.get("hop_used")
    stopped_at_hold = (
        run_doc.get("status") == "awaiting_human"
        and run_doc.get("stop_reason") == DISPATCH_HOLD_STOP_REASON
        and isinstance(hops_used, int)
        and not isinstance(hops_used, bool)
    )
    entry = {
        "state": "held" if refusal is None else "refused",
        "refusal": refusal,
        "requested_at": record.requested_at if refusal is None else None,
        "reason_class": HOLD_REASON_PROVENANCE if refusal is None else None,
        "observed_before_hop": hops_used + 1 if stopped_at_hold else None,
    }
    _assert_keys(entry, _DISPATCH_HOLD_KEYS, context="dispatch hold entry")
    return entry


def _build_governance_section(plan_doc: dict | None, run_doc: dict, limits: list[str]) -> dict | None:
    if plan_doc is None:
        limits.append(_LIMIT_GOVERNANCE_NOT_RECORDED)
        return None

    contract = plan_doc.get("agent_operating_contract")
    agent_contract = None
    if isinstance(contract, dict):
        agent_contract = {
            "id": contract.get("contract_id"),
            "version": contract.get("version"),
            "sha256": contract.get("sha256"),
        }
        _assert_keys(agent_contract, _AGENT_CONTRACT_KEYS, context="agent_contract")

    governing_inputs = dict(plan_doc.get("governing_inputs") or {})

    component_digests = {}
    for component_id, reference in (plan_doc.get("components") or {}).items():
        if not isinstance(reference, dict):
            continue
        entry = {"path": reference.get("path"), "digest": reference.get("digest")}
        _assert_keys(entry, _COMPONENT_DIGEST_KEYS, context="component_digests entry")
        component_digests[component_id] = entry

    executable = None
    authored_executable = plan_doc.get("executable")
    if isinstance(authored_executable, str) and authored_executable:
        executable = {"name": _basename(authored_executable)}
        _assert_keys(executable, _EXECUTABLE_KEYS, context="executable")

    section = {
        "policy_id": run_doc.get("policy_id"),
        "policy_revision": run_doc.get("policy_revision"),
        "profile_id": run_doc.get("profile_id"),
        "profile_revision": run_doc.get("profile_revision"),
        "agent_contract": agent_contract,
        "governing_inputs": governing_inputs,
        "component_digests": component_digests,
        "executable": executable,
    }
    # Whichever keying the Run actually recorded: ``phase_bindings`` for
    # every Run the Front Door authorizes, ``role_bindings`` only for an
    # archived Run from before execution selection became phase-only. Neither
    # is invented when absent, so an archived report never claims a keying
    # its Run did not have.
    for key in ("role_bindings", "phase_bindings"):
        if key in plan_doc:
            section[key] = {
                name: {field: binding.get(field) for field in ("adapter", "model", "reasoning")}
                for name, binding in (plan_doc.get(key) or {}).items()
                if isinstance(binding, dict)
            }
    if "execution_envelope_sha256" in plan_doc:
        section["execution_envelope_sha256"] = plan_doc["execution_envelope_sha256"]
    _assert_keys(section, _GOVERNANCE_KEYS, context="governance section")
    return section


def _evidence_entry(observation: dict, admitted_fingerprints: Mapping[str, Any]) -> dict:
    entry: dict[str, Any] = {
        "command_name": observation.get("command_name"),
        "status": observation.get("status"),
        "exit_code": observation.get("exit_code"),
        "argv_digest": observation.get("argv_digest"),
    }
    if observation.get("error_class") is not None:
        entry["error_class"] = observation["error_class"]
    if observation.get("stdout_sha256") is not None:
        entry["stdout_sha256"] = observation["stdout_sha256"]
    if observation.get("stderr_sha256") is not None:
        entry["stderr_sha256"] = observation["stderr_sha256"]
    admitted = admitted_fingerprints.get(observation.get("command_name"))
    observed = observation.get("stat_fingerprint")
    if admitted is not None and observed is not None:
        entry["executable_identity_stable"] = admitted == observed
    _assert_keys(entry, _EVIDENCE_KEYS, context="hop evidence entry")
    return entry


def _not_executed_evidence_entries(attempt: Mapping[str, Any]) -> list[dict]:
    """Project the planned evidence commands the fail-fast stop never reached.

    An ordered evidence sequence stops at its first non-passing command, and a
    command that did not run has no Observation at all (FTR-WFC-EVIDENCE-
    COMMAND-SEQUENCE, Design decision (d)). Without these entries a report
    showing only "lint fail" could be read as if the later gates had passed.
    ``not_executed`` is this projection's own marker and is deliberately not a
    trusted Observation status: no runner can produce it, and it never carries
    an exit code or a stream digest.
    """

    observed = {
        observation.get("command_name")
        for observation in attempt.get("trusted_observations", []) or []
    }
    entries = []
    for planned in attempt.get("required_evidence", []) or []:
        name = planned.get("command_name")
        if name in observed:
            continue
        entry = {
            "command_name": name,
            "status": "not_executed",
            "exit_code": None,
            "argv_digest": planned.get("argv_digest"),
        }
        _assert_keys(entry, _EVIDENCE_KEYS, context="hop evidence entry")
        entries.append(entry)
    return entries


def _hop_usage_entry(raw_record: Mapping[str, Any] | None) -> dict | None:
    """Project one persisted invocation usage record into the exact,
    allow-listed per-hop audit shape, or ``None`` when no record was
    persisted for this Hop (never guessed, never zero-filled)."""

    if raw_record is None:
        return None
    access = _record_access(raw_record)
    per_model = []
    for item in raw_record.get("per_model") or []:
        if not isinstance(item, Mapping):
            continue
        model_entry = {
            "model": item.get("model"),
            "input_tokens": item.get("input_tokens"),
            "output_tokens": item.get("output_tokens"),
            "cache_read_tokens": item.get("cache_read_tokens"),
            "cache_creation_tokens": item.get("cache_creation_tokens"),
            "reasoning_output_tokens": item.get("reasoning_output_tokens"),
            **_usage_additions(item, access=access, per_model=True),
        }
        _assert_keys(model_entry, _MODEL_USAGE_KEYS, context="hop usage per_model entry")
        per_model.append(model_entry)
    entry = {
        "coverage": raw_record.get("coverage"),
        "input_tokens": raw_record.get("input_tokens"),
        "output_tokens": raw_record.get("output_tokens"),
        "cache_read_tokens": raw_record.get("cache_read_tokens"),
        "cache_creation_tokens": raw_record.get("cache_creation_tokens"),
        "reasoning_output_tokens": raw_record.get("reasoning_output_tokens"),
        "input_includes_cache_read": raw_record.get("input_includes_cache_read"),
        "per_model": per_model,
        **({} if access is None else {"access": access}),
        **_usage_additions(raw_record, access=access, per_model=False),
    }
    _assert_keys(entry, _HOP_USAGE_KEYS, context="hop usage entry")
    return entry


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _cost(value: Any) -> float | None:
    """A finite non-negative estimate, else ``None`` (never a guess)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _record_access(record: Mapping[str, Any]) -> str | None:
    access = record.get("access")
    return access if access in _ACCESS_BUCKETS else None


def _usage_additions(
    record: Mapping[str, Any], *, access: str | None, per_model: bool,
) -> dict[str, Any]:
    """The S4 figures a record reports, allow-listed: the cache-creation
    split, the server-tool requests, the Hop's ``turns`` and -- only for an
    ``api_key`` record -- the provider's estimate and its basis. Absent when
    not reported, so an older record projects as it always did."""

    additions: dict[str, Any] = {}
    for key in ("cache_creation_5m_tokens", "cache_creation_1h_tokens"):
        if _count(record.get(key)) is not None:
            additions[key] = record[key]
    requests = record.get("server_tool_requests")
    if isinstance(requests, Mapping):
        projected = {name: _count(requests.get(name)) for name in ("web_search", "web_fetch")}
        if any(value is not None for value in projected.values()):
            additions["server_tool_requests"] = projected
    if not per_model and _count(record.get("turns")) is not None:
        additions["turns"] = record["turns"]
    if access == _ACCESS_API_KEY:
        if _cost(record.get("estimated_cost_usd")) is not None:
            additions["estimated_cost_usd"] = float(record["estimated_cost_usd"])
        basis = record.get("cost_basis")
        if isinstance(basis, str) and _COST_BASIS_RE.fullmatch(basis):
            additions["cost_basis"] = basis
    return additions


def _usage_figure(values: Sequence[Any]) -> dict:
    known = [value for value in values if isinstance(value, int) and not isinstance(value, bool)]
    if not known:
        figure = {"value": None, "lower_bound": False}
    else:
        figure = {"value": sum(known), "lower_bound": len(known) != len(values)}
    _assert_keys(figure, _USAGE_FIGURE_KEYS, context="usage figure")
    return figure


def _field(record: Mapping[str, Any] | None, path: tuple[str, ...]) -> Any:
    value: Any = record
    for key in path:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value


def _estimate_figure(
    raw_records: Sequence[Mapping[str, Any] | None], accesses: Sequence[str | None],
) -> dict | None:
    """The provider's estimated cost over the ``api_key`` Hops among these
    records -- and only those: a ``subscription`` Hop has no estimate, so
    nothing of another access mode is ever added in. ``None`` when no Hop is
    ``api_key``. ``lower_bound`` marks an ``api_key`` Hop with no estimate;
    ``basis`` lists the provider's labels (observed: ``list``). The figures
    are summed as exact decimals."""

    api_key = [
        record for record, access in zip(raw_records, accesses, strict=True) if access == _ACCESS_API_KEY
    ]
    if not api_key:
        return None
    values = [_cost(_field(record, ("estimated_cost_usd",))) for record in api_key]
    known = [value for value in values if value is not None]
    bases = sorted({
        basis for basis in (_field(record, ("cost_basis",)) for record in api_key)
        if isinstance(basis, str) and _COST_BASIS_RE.fullmatch(basis)
    })
    figure = {
        "value": float(sum(Decimal(repr(value)) for value in known)) if known else None,
        "lower_bound": bool(known) and len(known) != len(values),
        "basis": bases,
        "access": _ACCESS_API_KEY,
    }
    _assert_keys(figure, _ESTIMATE_FIGURE_KEYS, context="usage estimate figure")
    return figure


def _usage_metrics(
    raw_records: Sequence[Mapping[str, Any] | None], accesses: Sequence[str | None] | None = None,
    *, with_estimate: bool = False,
) -> dict:
    """The token figures of ``raw_records``; the optional S4 figures only when
    some record reports them; with ``with_estimate`` the ``api_key`` estimate
    (and only that mode's) when any of the records is an ``api_key`` Hop."""

    metrics = {
        name: _usage_figure([record.get(name) if record is not None else None for record in raw_records])
        for name in _USAGE_METRIC_NAMES
    }
    for name, path in _USAGE_OPTIONAL_METRICS:
        values = [_field(record, path) for record in raw_records]
        if any(_count(value) is not None for value in values):
            metrics[name] = _usage_figure(values)
    if with_estimate and accesses is not None:
        estimate = _estimate_figure(raw_records, accesses)
        if estimate is not None:
            metrics["estimated_cost_usd"] = estimate
    _assert_keys(metrics, _USAGE_ALL_METRIC_NAMES, context="usage metrics")
    return metrics


def _build_by_access(
    raw_records: Sequence[Mapping[str, Any] | None], accesses: Sequence[str | None],
) -> dict | None:
    """Token totals per access mode and, for ``api_key`` only, the estimate
    total: the estimates of different modes are never added together. Absent
    when no Hop names its access (an archive from before S4 without a
    provider-access record), so such an archive reprojects as it was. A Hop
    naming no access is counted under ``unspecified`` (for example a Codex
    Hop)."""

    if not any(access in _ACCESS_BUCKETS for access in accesses):
        return None
    by_access: dict[str, dict] = {}
    for bucket in (*_ACCESS_BUCKETS, _ACCESS_UNSPECIFIED):
        indices = [
            index for index, access in enumerate(accesses)
            if (access if access in _ACCESS_BUCKETS else _ACCESS_UNSPECIFIED) == bucket
        ]
        if indices:
            by_access[bucket] = _usage_metrics(
                [raw_records[index] for index in indices], [accesses[index] for index in indices],
                with_estimate=True)
    return by_access


def _build_usage_section(
    raw_records: Sequence[Mapping[str, Any] | None], hop_roles: Sequence[str | None],
    hop_accesses: Sequence[str | None] | None = None, hop_ids: Sequence[str | None] | None = None,
) -> dict | None:
    """Only when at least one Hop carries a persisted usage record (even one
    whose own coverage is ``none``): the Run-wide totals, per-role, per-model
    and (S4) per-access aggregates, coverage counts and the ``api_key`` Hops
    whose usage is unmeasured. Omitted entirely otherwise, so an archive with
    no usage capture at all reprojects byte-identically to before this field
    existed. ``hop_accesses`` is each Hop's access mode (its record's, else
    ``provider-access.json``'s), ``None`` where unknown."""

    if not any(record is not None for record in raw_records):
        return None
    accesses = list(hop_accesses) if hop_accesses is not None else [None] * len(raw_records)
    coverage_counts = {"complete": 0, "partial": 0, "none": 0}
    for record in raw_records:
        coverage = record.get("coverage") if record is not None else None
        bucket = coverage if coverage in coverage_counts else "none"
        coverage_counts[bucket] += 1
    _assert_keys(coverage_counts, _COVERAGE_COUNT_KEYS, context="usage coverage_counts")

    totals = _usage_metrics(raw_records)

    by_role: dict[str, dict] = {}
    for role in sorted({role for role in hop_roles if role is not None}):
        indices = [index for index, hop_role in enumerate(hop_roles) if hop_role == role]
        by_role[role] = _usage_metrics(
            [raw_records[index] for index in indices], [accesses[index] for index in indices],
            with_estimate=True)

    by_model: dict[str, dict] = {}
    models = sorted({
        record.get("model") for record in raw_records
        if record is not None and isinstance(record.get("model"), str)
    })
    for model in models:
        indices = [
            index for index, record in enumerate(raw_records)
            if record is not None and record.get("model") == model
        ]
        by_model[model] = _usage_metrics(
            [raw_records[index] for index in indices], [accesses[index] for index in indices],
            with_estimate=True)

    section = {
        "coverage_counts": coverage_counts, "totals": totals, "by_role": by_role, "by_model": by_model,
    }
    by_access = _build_by_access(raw_records, accesses)
    if by_access is not None:
        section["by_access"] = by_access
    ids = list(hop_ids) if hop_ids is not None else [None] * len(raw_records)
    unmeasured = [
        hop_id for hop_id, record, access in zip(ids, raw_records, accesses, strict=True)
        if isinstance(hop_id, str) and access == _ACCESS_API_KEY and record is not None
        and record.get("coverage") == "none"
    ]
    if unmeasured:
        section["billed_usage_unmeasured_hops"] = unmeasured
    _assert_keys(section, _USAGE_SUMMARY_KEYS, context="usage section")
    return section


def _hop_accesses(
    raw_records: Sequence[Mapping[str, Any] | None], hop_ids: Sequence[Any], access_doc: dict | None,
) -> list[str | None]:
    """Each Hop's access mode: its usage record's own ``access`` (S4), else the
    one ``provider-access.json`` recorded for that Hop, else ``None``."""

    recorded: dict[Any, str] = {}
    for record in (access_doc or {}).get("records") or []:
        if isinstance(record, Mapping) and record.get("access") in _ACCESS_BUCKETS:
            recorded[record.get("hop_id")] = record["access"]
    return [
        (None if record is None else _record_access(record)) or recorded.get(hop_id)
        for record, hop_id in zip(raw_records, hop_ids, strict=True)
    ]


def _build_hops_section(
    run_doc: dict, plan_doc: dict | None, exec_evidence_doc: dict | None,
    usage_doc: dict | None, limits: list[str],
) -> tuple[list[dict], list[Mapping[str, Any] | None], list[str | None]]:
    # One Run-wide value (<<enablement>>), read from the trusted Run snapshot
    # rather than the per-role/phase execution envelope. Absent (None) means
    # unambiguously a Run from before this slice, never guessed as "direct".
    run_boundary = run_doc.get("boundary")
    role_bindings = (plan_doc or {}).get("role_bindings") or {}
    phase_bindings = (plan_doc or {}).get("phase_bindings")

    admitted_fingerprints: dict[str, Any] = {}
    if plan_doc is not None:
        for command in (plan_doc.get("evidence") or {}).get("selected_commands", []) or []:
            name = command.get("command_name")
            if name:
                admitted_fingerprints[name] = command.get("stat_fingerprint")

    attempts_by_hop: dict[str, dict] = {}
    if exec_evidence_doc is not None:
        for attempt in exec_evidence_doc.get("attempts", []) or []:
            hop_id = attempt.get("hop_id")
            if hop_id:
                attempts_by_hop[hop_id] = attempt
    else:
        limits.append(_LIMIT_TRUSTED_EVIDENCE_NOT_RECORDED)

    raw_hops = sorted(
        run_doc.get("hops", []) or [],
        key=lambda hop: (hop.get("sequence") if isinstance(hop.get("sequence"), int) else 0, hop.get("hop_id") or ""),
    )

    hops_section: list[dict] = []
    raw_usage_records: list[Mapping[str, Any] | None] = []
    hop_roles: list[str | None] = []
    for hop in raw_hops:
        role = hop.get("role")
        attempt = attempts_by_hop.get(hop.get("hop_id"))
        phase = hop.get("phase")
        if phase_bindings is not None and phase is None and attempt is not None:
            # Legacy Hop summaries omit the phase. The execution attempt records it.
            phase = attempt.get("phase")
        binding = phase_bindings.get(phase) if phase_bindings is not None else role_bindings.get(role)
        if not isinstance(binding, dict):
            binding = {}
        evidence_list = []
        if attempt is not None:
            for observation in attempt.get("trusted_observations", []) or []:
                evidence_list.append(_evidence_entry(observation, admitted_fingerprints))
            evidence_list.extend(_not_executed_evidence_entries(attempt))

        raw_usage_record = None
        if usage_doc is not None:
            raw_usage_record = (usage_doc.get("records") or {}).get(hop.get("hop_id"))
            if not isinstance(raw_usage_record, Mapping):
                raw_usage_record = None
        raw_usage_records.append(raw_usage_record)
        hop_roles.append(role)

        entry = {
            "hop_id": hop.get("hop_id"),
            "sequence": hop.get("sequence"),
            "phase": phase,
            "role": role,
            "adapter": binding.get("adapter"),
            "model": binding.get("model"),
            "reasoning": binding.get("reasoning"),
            "boundary": run_boundary,
            "outcome": hop.get("outcome"),
            "applied_route": hop.get("applied_route"),
            "commits": list(hop.get("actual_commits") or []),
            "finding_delta_ids": list(hop.get("finding_delta_ids") or []),
            "usage": _hop_usage_entry(raw_usage_record),
            "evidence": evidence_list,
        }
        _assert_keys(entry, _HOP_KEYS, context="hop entry")
        hops_section.append(entry)
    return hops_section, raw_usage_records, hop_roles


def _string_list(value: Any) -> list:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _build_development_section(development_doc: dict | None) -> list[dict] | None:
    """One entry per recorded invocation of ``development-resources.json``,
    or ``None`` when the Run recorded none -- so an archive without the file
    reprojects byte-identically to before S6."""

    if development_doc is None:
        return None
    entries = []
    for record in development_doc.get("records") or []:
        if not isinstance(record, Mapping):
            continue
        resources = []
        for item in record.get("resources") or []:
            if not isinstance(item, Mapping):
                continue
            identity = item.get("identity") if isinstance(item.get("identity"), Mapping) else {}
            resource = {
                "name": item.get("name"), "class": item.get("class"), "path_from": item.get("path_from"),
                "kind": identity.get("kind"),
            }
            _assert_keys(resource, _DEVELOPMENT_RESOURCE_KEYS, context="development resource entry")
            resources.append(resource)
        checks = []
        for check in record.get("store_selection") or []:
            if not isinstance(check, Mapping):
                continue
            projected = {"kind": check.get("kind"), "name": check.get("name"), "outcome": check.get("outcome")}
            _assert_keys(projected, _STORE_SELECTION_KEYS, context="store selection entry")
            checks.append(projected)
        prepend = record.get("path_prepend")
        entry = {
            "invocation_id": record.get("invocation_id"),
            "phase": record.get("phase"),
            "adapter": record.get("adapter"),
            "boundary": record.get("boundary"),
            "resources": resources,
            "path_prepend_entries": len(prepend) if isinstance(prepend, list) else 0,
            "shared": _string_list(record.get("shared")),
            "agent_only": _string_list(record.get("agent_only")),
            "store_selection": checks,
        }
        _assert_keys(entry, _DEVELOPMENT_KEYS, context="development entry")
        entries.append(entry)
    return entries


def _build_access_section(access_doc: dict | None) -> list[dict] | None:
    """One entry per recorded Claude invocation of ``provider-access.json``,
    or ``None`` when the Run recorded none -- so an archive without the file
    reprojects byte-identically to before S2."""

    if access_doc is None:
        return None
    entries = []
    for record in access_doc.get("records") or []:
        if not isinstance(record, Mapping):
            continue
        raw = record.get("authentication") if isinstance(record.get("authentication"), Mapping) else {}
        authentication = {key: raw[key] for key in sorted(_AUTHENTICATION_KEYS) if key in raw}
        entry = {
            key: record.get(key)
            for key in ("invocation_id", "hop_id", "phase", "adapter", "boundary", "access")
        }
        for key in ("max_budget_usd", "key_file"):
            if key in record:
                entry[key] = record.get(key)
        entry["authentication"] = authentication
        _assert_keys(entry, _ACCESS_KEYS, context="access entry")
        entries.append(entry)
    return entries


def _build_findings_section(run_doc: dict) -> list[dict]:
    findings_section = []
    for finding in run_doc.get("findings", []) or []:
        entry = {
            "finding_id": finding.get("finding_id"),
            "state": finding.get("state"),
            "blocking": finding.get("blocking"),
            "disposition": finding.get("disposition"),
            "introduced_by_hop": finding.get("introduced_by_hop"),
            "changed_by_hop": finding.get("changed_by_hop"),
        }
        _assert_keys(entry, _FINDING_KEYS, context="finding entry")
        findings_section.append(entry)
    return findings_section


def _build_lifecycle_section(lifecycle: Mapping[str, Any] | None, limits: list[str]) -> dict | None:
    if lifecycle is None:
        limits.append(_LIMIT_NO_LIFECYCLE_FACTS)
        return None

    preservation_in = lifecycle.get("preservation")
    preservation_out = None
    if isinstance(preservation_in, Mapping):
        preservation_out = {
            "outcome": preservation_in.get("outcome"),
            "ref": preservation_in.get("ref"),
            "commit": preservation_in.get("commit"),
            "tree": preservation_in.get("tree"),
            "file_count": preservation_in.get("file_count"),
            "bytes": preservation_in.get("bytes"),
            "quiescence": preservation_in.get("quiescence"),
            "reason_code": preservation_in.get("reason_code"),
        }
        _assert_keys(preservation_out, _PRESERVATION_KEYS, context="preservation fact")
    else:
        limits.append(_LIMIT_PRESERVATION_NOT_RECORDED)

    section = {"classification": lifecycle.get("classification"), "preservation": preservation_out}
    _assert_keys(section, _LIFECYCLE_KEYS, context="lifecycle section")
    return section


def _build_raw_section(manifest: dict, manifest_path: Path, raw_retention: str) -> dict:
    manifest_sha256 = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    files = []
    for entry in manifest["copied_files"]:
        if not isinstance(entry, dict):
            continue
        file_entry = {
            "path": entry.get("path"),
            "sha256": entry.get("sha256"),
            "bytes": entry.get("bytes"),
        }
        _assert_keys(file_entry, _RAW_FILE_KEYS, context="raw file entry")
        files.append(file_entry)
    files.sort(key=lambda item: item["path"] or "")
    section = {"retention": raw_retention, "manifest_sha256": manifest_sha256, "files": files}
    _assert_keys(section, _RAW_KEYS, context="raw section")
    return section


def _whole_component_or_token_match(value: str, names: Sequence[str]) -> bool:
    """True when ``value`` contains one of ``names`` as an exact path
    component (split on ``/``/``\\``) or an exact token (split on anything
    but letters, digits and underscore) -- never as a mere substring of a
    longer component or token. Used for matching that must not collide on
    an incidental substring, such as a short OS user name."""

    wanted = {name for name in names if name}
    if not wanted:
        return False
    pieces = set(_PATH_COMPONENT_RE.split(value)) | set(_TOKEN_RE.split(value))
    return bool(wanted & pieces)


def _string_violation(
    value: str, private_strings: Sequence[str], private_tokens: Sequence[str] = (),
) -> bool:
    stripped = value
    if stripped.startswith("/") or _WINDOWS_ABS_RE.match(stripped) or stripped.startswith("\\\\"):
        return True
    if _REMOTE_URL_RE.search(stripped):
        return True
    for private in private_strings:
        if private and private in value:
            return True
    return _whole_component_or_token_match(value, private_tokens)


def _guard_raw_credentials(attempt_dir: Path, copied: frozenset[str]) -> None:
    """Refuse an archive whose copied raw files still hold an Anthropic-key
    shape, or a retained Claude settings document that still names an API
    key file (S2 of FTR-WFC-ANTHROPIC-API-ADAPTER). Value-agnostic: WFC never
    knows a key; it recognizes the shape and the unredacted helper only."""

    for relpath in sorted(copied):
        path = attempt_dir / relpath
        if not path.is_file():
            continue
        data = path.read_bytes()
        if contains_key_shape(data):
            raise ProjectionError(
                f"privacy guard refused the archive: {relpath} contains an Anthropic-key-shaped string")
        if _basename(relpath) == CLAUDE_SETTINGS_NAME and settings_name_a_key_file(
                data.decode("utf-8", errors="replace")):
            raise ProjectionError(
                f"privacy guard refused the archive: {relpath} still names an API key file (its "
                "provider ended before WFC redacted it); replace the path by "
                f"{REDACTED_KEY_FILE} in that file, then archive again")


def _guard_privacy(
    value: Any, path: str, private_strings: Sequence[str], private_tokens: Sequence[str] = (),
) -> None:
    if isinstance(value, str):
        if _string_violation(value, private_strings, private_tokens):
            raise ProjectionError(f"privacy guard refused projection at {path or '<root>'}")
    elif isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(key, str) and _string_violation(key, private_strings, private_tokens):
                raise ProjectionError(f"privacy guard refused projection at {path}.<key>")
            child_path = f"{path}.{key}" if path else str(key)
            _guard_privacy(item, child_path, private_strings, private_tokens)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _guard_privacy(item, f"{path}[{index}]", private_strings, private_tokens)


def project_audit(
    attempt_dir: Path | str,
    *,
    raw_retention: str = "local",
    lifecycle: Mapping[str, Any] | None = None,
    private_strings: Sequence[str] = (),
    private_tokens: Sequence[str] = (),
) -> dict:
    """Build the ``wfc.audit/1`` projection of ``attempt_dir``.

    Pure and read-only: no write, no Git operation, no re-verification of the
    raw archive (``wfc archive`` already verified it). Raises ``AuditError``
    when the attempt directory is not a projectable archive, and
    ``ProjectionError`` when the built projection would carry an absolute
    path, a caller-supplied private string or private token, or a Git remote
    URL. ``private_strings`` matches as a plain substring; ``private_tokens``
    matches only a whole path component or whole token (see
    ``_whole_component_or_token_match``), so a short value (for example an
    OS user name) does not collide with an unrelated field that merely
    contains it as a substring.
    """

    attempt_dir = Path(attempt_dir)
    manifest_path = attempt_dir / "manifest.json"
    manifest = _load_manifest(attempt_dir)
    copied = _copied_relpaths(manifest)

    attempt_id = manifest.get("attempt_id")
    if not isinstance(attempt_id, str) or not attempt_id:
        raise AuditError("manifest.json carries no usable attempt_id")

    checkout = _find_checkout(copied)
    if checkout is None:
        raise AuditError("no run.json found among the archived files; not a projectable attempt")
    checkout_id, run_relpath = checkout
    run_doc = _read_copied_json(attempt_dir, run_relpath, copied)
    if run_doc is None:
        raise AuditError(f"{run_relpath} is listed in the manifest but is not readable")

    limits: list[str] = []

    summary_doc = _read_copied_json(attempt_dir, "run/operator-summary.json", copied)
    plan_doc = _read_copied_json(attempt_dir, "run/operator-plan.json", copied)
    exec_evidence_doc = _read_copied_json(
        attempt_dir, f"run/checkouts/{checkout_id}/execution-evidence.json", copied,
    )
    usage_doc = _read_copied_json(attempt_dir, f"run/checkouts/{checkout_id}/usage.json", copied)
    development_doc = _read_copied_json(
        attempt_dir, f"run/checkouts/{checkout_id}/development-resources.json", copied,
    )
    access_doc = _read_copied_json(
        attempt_dir, f"run/checkouts/{checkout_id}/provider-access.json", copied,
    )
    _guard_raw_credentials(attempt_dir, copied)

    run_section = _build_run_section(run_doc, summary_doc, limits)
    governance_section = _build_governance_section(plan_doc, run_doc, limits)
    hops_section, raw_usage_records, hop_roles = _build_hops_section(
        run_doc, plan_doc, exec_evidence_doc, usage_doc, limits
    )
    findings_section = _build_findings_section(run_doc)
    anomaly_count = len(run_doc.get("anomalies") or [])
    lifecycle_section = _build_lifecycle_section(lifecycle, limits)
    raw_section = _build_raw_section(manifest, manifest_path, raw_retention)
    hop_ids = [hop.get("hop_id") for hop in hops_section]
    usage_section = _build_usage_section(
        raw_usage_records, hop_roles, _hop_accesses(raw_usage_records, hop_ids, access_doc), hop_ids)

    if usage_section is None:
        limits.append(_LIMIT_USAGE_NOT_REPORTED)
    else:
        if usage_section.get("billed_usage_unmeasured_hops"):
            limits.append(_LIMIT_BILLED_USAGE_UNMEASURED)
        counts = usage_section["coverage_counts"]
        if counts["complete"] + counts["partial"] == 0:
            limits.append(_LIMIT_USAGE_NOT_REPORTED)
        elif counts["partial"] > 0 or counts["none"] > 0:
            limits.append(_LIMIT_USAGE_PARTIALLY_REPORTED)

    audit = {
        "schema": SCHEMA,
        "attempt_id": attempt_id,
        "run": run_section,
        "governance": governance_section,
        "hops": hops_section,
        "findings": findings_section,
        "anomaly_count": anomaly_count,
        "lifecycle": lifecycle_section,
        "raw": raw_section,
        "limits": sorted(set(limits)),
    }
    if usage_section is not None:
        audit["usage"] = usage_section
    development_section = _build_development_section(development_doc)
    if development_section is not None:
        audit["development"] = development_section
    access_section = _build_access_section(access_doc)
    if access_section is not None:
        audit["access"] = access_section
    proposed_section = _proposed_finding_entries(
        run_doc, tuple(s for s in private_strings if s), tuple(t for t in private_tokens if t),
    )
    if proposed_section:
        audit["proposed_findings"] = proposed_section
    hold_section = _dispatch_hold_entry(
        _read_listed_dispatch_hold(attempt_dir, copied, checkout_id), run_doc,
    )
    if hold_section is not None:
        audit["dispatch_hold"] = hold_section
    _assert_keys(audit, _TOP_KEYS, context="audit document")

    _guard_privacy(
        audit, "", tuple(s for s in private_strings if s), tuple(t for t in private_tokens if t),
    )
    return audit


def render_audit_json(audit: Mapping[str, Any]) -> str:
    """Deterministic bytes for one audit document: sorted keys, no timestamps."""

    return json.dumps(audit, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def _create_only_write(target: Path, text: str) -> None:
    if target.exists():
        existing = target.read_text(encoding="utf-8")
        if existing == text:
            return
        raise AuditError(f"refusing to overwrite existing audit.json with different content: {target}")
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary_name, target)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def write_audit(
    attempt_dir: Path | str,
    *,
    raw_retention: str = "local",
    lifecycle: Mapping[str, Any] | None = None,
    private_strings: Sequence[str] = (),
    private_tokens: Sequence[str] = (),
) -> Path:
    """Project and write ``audit.json`` beside ``manifest.json``, create-only.

    Idempotent for byte-identical content; refuses a different existing
    ``audit.json``. Never edits ``manifest.json`` or any raw file, and
    performs no Git operation.
    """

    attempt_dir = Path(attempt_dir)
    audit = project_audit(
        attempt_dir, raw_retention=raw_retention, lifecycle=lifecycle,
        private_strings=private_strings, private_tokens=private_tokens,
    )
    text = render_audit_json(audit)
    target = attempt_dir / "audit.json"
    _create_only_write(target, text)
    return target


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="wfc audit",
        description="Project a sanitized wfc.audit/1 record beside an already archived Attempt's manifest.json.",
    )
    parser.add_argument("attempt_dir", metavar="attempt-dir", help="an archived Attempt directory (contains manifest.json)")
    parser.add_argument("--raw-retention", choices=_RAW_RETENTION_CHOICES, default="local")
    parser.add_argument("--lifecycle-json", metavar="FILE", default=None, help="caller-supplied lifecycle facts, stored verbatim within the allow-list")
    parser.add_argument("--private-string", action="append", default=[], metavar="S", dest="private_strings")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    lifecycle = None
    if args.lifecycle_json is not None:
        try:
            lifecycle = json.loads(Path(args.lifecycle_json).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            print(f"wfc audit: --lifecycle-json is not readable JSON: {error}", file=sys.stderr)
            return 2
        if not isinstance(lifecycle, dict):
            print("wfc audit: --lifecycle-json must contain a JSON object", file=sys.stderr)
            return 2
    try:
        target = write_audit(
            args.attempt_dir, raw_retention=args.raw_retention, lifecycle=lifecycle,
            private_strings=tuple(args.private_strings),
        )
    except ProjectionError as error:
        print(f"wfc audit: {error}", file=sys.stderr)
        return 3
    except AuditError as error:
        print(f"wfc audit: {error}", file=sys.stderr)
        return 2
    print(f"AUDIT: {target}")
    return 0
