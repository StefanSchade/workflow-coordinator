"""BP6a: the consolidated ``wfc report``, computed from an audit projection.

``build_report`` interprets nothing the engine did not persist: every field
it reports is read from ``wfc.audit/1`` (see ``frontdoor.audit``) by name.
The one addition is the operator's own reason for a dispatch hold
(FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS, P2): free text the sanitized audit
deliberately does not carry, shown only when the caller hands in the archived
raw hold record it was read from, and only if that record is the one the audit
describes. It never claims a Run was pushed, merged or otherwise acted on beyond what
the audit's own facts record, and it never reports an unknown or stopped
status as success.
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from .audit import AuditError, ProjectionError, project_audit, read_archived_dispatch_hold
from .config import consumer_config_from_yaml, resolve_evidence
from ..commissioning import CommissionError, _path
from ..dispatch_hold import (
    HOLD_REASON_PROVENANCE,
    REFUSAL_FOREIGN,
    REFUSAL_MALFORMED,
    REFUSAL_UNREADABLE,
    DispatchHold,
    HoldRefusal,
    hold_timestamp_error,
)
from ..git_facts import GitPreflightError, repository_identity
from ..reducer import (
    DISPATCH_HOLD_STOP_REASON,
    EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON,
    MECHANICAL_PREEMPTION_PREFIX,
    RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES,
)

DEFAULT_CONFIG_PATH = ".wfc/config.yaml"

REPORT_SCHEMA = "wfc.report/1"

# The honest next-action line for a recoverable mechanical stop (WI-WFC-
# RECOVERY-ROUTING-001): `wfc resume` itself decides, from the Run's own
# recorded facts, whether this is automatically recoverable or must refuse
# with a named reason -- this text promises only that real, existing path.
# Shared by both shapes a recoverable mechanical stop can be reported under:
# a legacy-classified "awaiting_human" Attempt with no recorded human
# question, and the new "reconcile_required" classification Part A gives a
# recoverable mechanical stop going forward. Both uses require the
# `mechanical_preemption:` stop-reason prefix below -- a question-less
# "awaiting_human" stop that is NOT a recoverable mechanical one (e.g. an
# open blocking Finding) gets its own, separate text instead; see
# `_NO_RECOVERY_NEXT_ACTION`.
_MECHANICAL_RECOVERY_NEXT_ACTION = (
    "a human must inspect the recorded mechanical stop facts; "
    "run `wfc resume`, which recovers it automatically if it is "
    "eligible, or refuses with a named reason if it is not"
)

# B5-C3: a mechanical stop whose anomaly text -- the stop reason after the
# prefix, as a whole -- is not a member of
# `reducer.RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES`. Membership is a necessary
# condition of `wfc resume`'s mechanical-recovery eligibility
# (`reducer.diagnose_mechanical_recovery_eligibility`), so non-membership
# decides ineligibility from the archive projection alone; membership decides
# nothing (the other conjuncts are not projected), which is why a member keeps
# `_MECHANICAL_RECOVERY_NEXT_ACTION`. The set is imported, never copied, so a
# text added to it in `reducer.py` reaches this report without an edit here.
# The alternatives are the maintainer outcomes of the operator manual's
# recovery chapter (`ch06_recovery/01_outcomes.adoc`, "Four outcomes").
_INELIGIBLE_MECHANICAL_NEXT_ACTION = (
    "a human must inspect the recorded mechanical stop facts; this stop reason is not "
    "one of the recoverable durable-artifact anomaly texts, so `wfc resume` does not "
    "recover it and refuses it by name; the maintainer chooses between preserving the "
    "candidate and authorizing a successor Run, forensic preservation only, or "
    "discarding the candidate (operator manual, recovery outcomes 2 to 4)"
)

# A question-less "awaiting_human" stop that is also not a recoverable
# mechanical one: `wfc resume`'s own eligibility check requires the
# `mechanical_preemption:` prefix, so for this shape it silently no-ops
# rather than recovering or refusing by name. Naming `wfc resume` here would
# repeat the incident this WorkItem fixes; this text promises neither an
# open question (there is none) nor a recovery (there is none).
_NO_RECOVERY_NEXT_ACTION = (
    "a human must inspect the recorded stop facts directly; no open "
    "question is recorded, this is not a recoverable mechanical stop, "
    "and no automated recovery exists for it"
)

# O10B: a `reconcile_required` Run whose reconcile reason is `interruption`
# -- the invocation was interrupted after its dispatch marker existed, so
# its Hop is already charged and is never replayed. The fixed table's
# generic "a human must reconcile the Run's conflicting state before
# resuming" is wrong for this shape in both halves: there may be no
# conflicting state at all, and `wfc resume` does now recover it where its
# own predicate holds. `--preview` is named first because it is the
# read-only way to learn which of the two it is.
_INTERRUPTION_RECOVERY_NEXT_ACTION = (
    "a human must validate current reality after an interrupted invocation, whose "
    "Hop is already charged and is never replayed; run `wfc resume --preview` to "
    "see whether the interruption is provably quiescent, then `wfc resume`, which "
    "continues this same Run or refuses with a named reason"
)

# R-3: a `reconcile_required` Run whose reconcile reason is
# `hop_completion_pending` -- the Hop's accepted result is durably journaled
# and its evidence did not answer, so the Hop is charged, unreduced and
# waiting. The generic line is wrong here in both halves for the same reason
# it was wrong for an interruption: there need be no conflicting state, and
# `wfc resume` does complete this Hop where its own plan holds. `--preview`
# is named first because it is the read-only way to see which commands would
# run again and what the last attempt recorded.
_HOP_COMPLETION_NEXT_ACTION = (
    "a human must decide whether to complete the pending Hop, whose accepted result "
    "is already durable and whose evidence did not answer; run `wfc resume --preview` "
    "to see the decision, the commands that would run again and the recorded state of "
    "the last attempt, then `wfc resume`, which completes this same Hop exactly once "
    "-- with no further agent invocation, commit or charged Hop -- or refuses with a "
    "named reason"
)

# P2 of FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS: a Run the engine stopped at a
# dispatch hold (`stop_reason: dispatch_hold_requested`). Nothing went wrong, so
# neither "answer the open question" (the question is only how to withdraw the
# hold) nor a failure line is true; the one path is the two explicit acts, and
# `wfc resume` itself refuses by name while the request is still recorded.
_HOLD_NEXT_ACTION = (
    "nothing went wrong: an operator asked that no further Hop be dispatched, and the "
    "engine stopped here with no Hop charged for it; withdraw the request with "
    "`wfc hold --release`, then run `wfc resume` (`wfc resume --preview` first, if "
    "unsure), which continues this same Run or refuses with a named reason"
)

# HED slice 1, D-HED-4 part 3: a Run the engine stopped at its dispatch
# boundary because the bounded untrusted output of the last failed gate did not
# fit the next Hop's prompt context budget even at the smallest per-stream
# bound (`stop_reason: evidence_diagnostic_context_does_not_fit`). No Hop was
# dispatched, charged or replayed and no provider was called. `wfc resume` does
# apply -- it returns this identical Run to `ready` -- but it decides nothing
# about the fit: the engine evaluates the same check again at its next
# dispatch, so the line says that a Run whose cause persists stops again with
# the same reason, and what `wfc resume` refuses (a changed Commission, HEAD or
# worktree) so that it never promises a recovery of a cause it cannot reach.
_EVIDENCE_DIAGNOSTIC_CONTEXT_NEXT_ACTION = (
    "no Hop was dispatched, charged or replayed and no provider was called: the "
    "untrusted output of the last failed gate does not fit the next Hop's prompt context "
    "budget even at the smallest per-stream bound; run `wfc resume --preview` to see the "
    "decision, then `wfc resume`, which returns this identical Run to `ready` and lets the "
    "engine evaluate the same fit check again -- it continues the Run if the output now "
    "fits and otherwise stops again with this same reason; `wfc resume` refuses a "
    "changed Commission, HEAD or worktree, so a prompt context that the pinned "
    "Commission itself makes too large continues only through a successor Run"
)

# Fixed table: the one line naming the next human choice, keyed by the
# reported status. Anything not in this table (together with "completed",
# which needs no further action) is reported as "unknown", never as success.
#
# BP6b (review observation): this table now covers every real
# ``model.RunStatus`` value and every ``frontdoor.lifecycle.EXIT_CODES``
# classification, not only the six a BP6a archived fixture can carry --
# ``test_report_status_coverage.py`` pins that coverage against both
# vocabularies directly (without importing ``lifecycle`` here, which would
# pull its Git/subprocess dependencies into this deliberately pure module).
# A status outside this table, including a genuinely unrecognized future
# one, is still reported as "unknown", never silently as success.
_NEXT_HUMAN_CHOICE = {
    # model.RunStatus: non-terminal states an archived Attempt should not
    # normally carry, but a mid-flight or malformed archive still can.
    "ready": "the Run has not started; launch it, or inspect why it has not",
    "running": "the Run is still in progress; wait, then re-check with `wfc report`",
    "awaiting_supervisor": "a human must inspect the pending supervisor step and advance it",
    "suspended": "a human must resolve the suspending prerequisite, then run `wfc resume`",
    # model.RunStatus / frontdoor.lifecycle.EXIT_CODES: shared terminal/stop names.
    # "awaiting_human" has three distinct shapes (WI-WFC-RECOVERY-ROUTING-001):
    # see the ``human_question_present``/``mechanical_stop``-conditional
    # overrides in ``build_report`` below -- this default applies only when
    # a human question is actually recorded (or that signal is unavailable,
    # a legacy or malformed audit), so it never regresses to promising a
    # question that provably does not exist, nor a recovery that provably
    # does not happen.
    "awaiting_human": "a human must answer the open question, then run `wfc resume`",
    # O8: before this slice this line named `wfc resume`, which never
    # answered a budget stop at all (its recovery predicate requires a
    # `mechanical_preemption:` stop reason). It now names the command that
    # does, and the authority it actually requires.
    "awaiting_human_budget": (
        "a human must decide whether to authorize additional Hop budget; on the "
        "maintainer's explicit instruction run `wfc extend-budget --additional-hops N "
        "--authority \"<the instruction>\"`, which records the extension and continues "
        "the same Run, or prepare a successor Commission instead"
    ),
    "reconcile_required": "a human must reconcile the Run's conflicting state before resuming",
    "stopped": "a human must decide how to proceed; this Run will not resume on its own",
    # frontdoor.lifecycle.EXIT_CODES: controller-level classifications.
    "interrupted": "a human must inspect the Run and decide whether to resume it",
    "engine_active": "the engine is still running; wait for it to finish, then re-check",
    "engine_exited_before_state": "a human must inspect the Run directly; the engine exited before writing a terminal state",
    "uncertain_launch": "a human must determine whether the engine actually launched before taking any further action",
    "inconsistent": "a human must inspect the Run directly; its recorded state is internally inconsistent",
    "launch_failed_no_engine": "a human must diagnose the launch failure before retrying",
    "refused_unauthorized": "a human must review and re-authorize this lifecycle step",
    "refused_drift": "a human must reconcile the repository, which drifted from what was authorized",
    "refused_prelaunch": "a human must inspect the pre-launch refusal before retrying",
    "refused_probe": "a human must fix the environment or the failing baseline check before retrying",
    "refused_identity_changed": "a human must review the changed implementation identity before retrying",
    "refused_launch_exhausted": "a human must inspect the Run directly; its launch retry budget is exhausted",
    "refused_active_lifecycle": "a human must resolve the other already-active lifecycle first",
    "refused_journal_root": "a human must inspect the Run directly; its lifecycle journal root is invalid",
    "refused_no_lifecycle": "a human must start a lifecycle for this Run before it can proceed",
    "not_launched": "the Run has not been launched yet; launch it, or inspect why it has not",
    "lifecycle_active": "the lifecycle is still active; wait, then re-check with `wfc report`",
    "no_lifecycle": "a human must inspect why no lifecycle journal exists for this Run",
    "refused_not_recoverable": "a human must inspect the named refusal reason; nothing was changed by the attempt",
    "refused_budget_extension": (
        "a human must inspect the named refusal reason; no extension was recorded and "
        "nothing was changed, so the Run keeps its stop and every charged Hop"
    ),
}
_UNKNOWN_NEXT_ACTION = "status is unknown; a human must inspect this Run directly"
_KNOWN_STATUSES = frozenset({"completed", *_NEXT_HUMAN_CHOICE})


class ReportError(RuntimeError):
    """A refusal to build or render a report from malformed audit input."""


def _proposed_findings_entries(recorded: Any) -> list[dict]:
    """QW3 (C2): the Findings a stopped Hop proposed, by explicit key.

    They are observation only -- a Run that stopped for human authority or a
    scope change never applied them to its ledger -- so they are carried
    beside, never inside, ``findings_open_blocking``. Default-deny: only a
    well-formed entry is carried, and only its invariant, blocking flag and
    evidence references.
    """

    if not isinstance(recorded, list):
        return []
    entries = []
    for item in recorded:
        if not isinstance(item, Mapping) or not isinstance(item.get("invariant"), str):
            continue
        refs = item.get("evidence_refs")
        entries.append({
            "invariant": item["invariant"],
            "blocking": item.get("blocking") is True,
            "evidence_refs": [ref for ref in refs if isinstance(ref, str)] if isinstance(refs, list) else [],
        })
    return entries


_HOLD_REFUSALS = frozenset({REFUSAL_UNREADABLE, REFUSAL_MALFORMED, REFUSAL_FOREIGN})
_HOLD_REASON_NOT_IN_AUDIT = (
    "not carried by the audit (operator-supplied text; give `wfc report` the archived "
    "Attempt directory, or an audit.json beside its manifest.json, to read it)"
)


def _dispatch_hold_report(
    entry: Any, run: Mapping[str, Any], hold_record: DispatchHold | HoldRefusal | None,
) -> dict | None:
    """P2: the audit's hold entry, plus the operator's reason when it can be read.

    Default-deny: only the audit's closed vocabulary is carried over (an
    unrecognized state, refusal name or instant becomes ``None``). The reason
    is shown only for a readable raw record that is *the* record the audit
    describes -- the same Run and the same requested instant -- so a stray
    sibling file can never put another hold's text beside this Run's.
    """

    if not isinstance(entry, Mapping) or entry.get("state") not in ("held", "refused"):
        return None
    state = entry["state"]
    requested_at = entry.get("requested_at")
    if not isinstance(requested_at, str) or hold_timestamp_error(requested_at) is not None:
        requested_at = None
    boundary = entry.get("observed_before_hop")
    if not isinstance(boundary, int) or isinstance(boundary, bool):
        boundary = None
    refusal = entry.get("refusal") if entry.get("refusal") in _HOLD_REFUSALS else None
    reason = None
    if (
        state == "held"
        and isinstance(hold_record, DispatchHold)
        and hold_record.run_id == run.get("run_id")
        and hold_record.requested_at == requested_at
    ):
        reason = hold_record.reason
    marker = HOLD_REASON_PROVENANCE if entry.get("reason_class") == HOLD_REASON_PROVENANCE else None
    return {
        "state": state,
        "refusal": refusal if state == "refused" else None,
        "requested_at": requested_at,
        "observed_before_hop": boundary,
        "reason_class": marker,
        "reason": reason,
        "reason_source": (
            None if state != "held"
            else "archived hold record" if reason is not None else "not carried by the audit"
        ),
    }


def one_line(text: str, limit: int = 240) -> str:
    """Agent-authored text on one terminal line: no control character survives."""

    flat = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return flat if len(flat) <= limit else flat[: limit - 3] + "..."


def build_report(
    audit: Mapping[str, Any], *, archive_ref: str | None = None,
    hold_record: DispatchHold | HoldRefusal | None = None,
) -> dict:
    """Project ``wfc.report/1`` from an already-built ``wfc.audit/1`` mapping.

    ``hold_record`` is the archived raw dispatch-hold record
    (``audit.read_archived_dispatch_hold``), handed in only by a caller that
    can read the archive; it is what lets the report name the operator's
    reason, which the audit does not carry. Without it the report says so.
    """

    run = audit.get("run") or {}
    governance = audit.get("governance")
    lifecycle = audit.get("lifecycle")

    classification = lifecycle.get("classification") if isinstance(lifecycle, Mapping) else None
    raw_status = classification or run.get("status")
    status = raw_status if raw_status in _KNOWN_STATUSES else "unknown"
    success = status == "completed"

    program = None
    if isinstance(governance, Mapping):
        profile_id, profile_revision = governance.get("profile_id"), governance.get("profile_revision")
        if profile_id and profile_revision:
            program = f"{profile_id}@{profile_revision}"

    findings = audit.get("findings") or []
    open_blocking = [
        finding.get("finding_id")
        for finding in findings
        if finding.get("blocking") and finding.get("state") == "open"
    ]

    proposed = _proposed_findings_entries(audit.get("proposed_findings"))

    hops = audit.get("hops") or []
    commits = [commit for hop in hops for commit in (hop.get("commits") or [])]
    evidence_lines = [
        {"hop_id": hop.get("hop_id"), **item}
        for hop in hops
        for item in (hop.get("evidence") or [])
    ]

    limits = list(audit.get("limits") or [])
    not_done = ["nothing was pushed"]
    if not success:
        not_done.append("the task is not complete")
    if limits:
        not_done.append("limits: " + ", ".join(sorted(limits)))

    usage = audit.get("usage")
    usage_reported = (
        isinstance(usage, Mapping)
        and (usage["coverage_counts"]["complete"] + usage["coverage_counts"]["partial"]) > 0
    )
    # Nothing was actually reported by any invocation (every record, if any,
    # carries coverage "none"): keep the pre-usage report wording and
    # behavior exactly as before, per the task's explicit requirement.
    usage_report = (
        {
            "coverage_counts": dict(usage["coverage_counts"]),
            "totals": usage["totals"],
            "by_role": usage["by_role"],
            # S4: tokens and (api_key only) the provider's estimate per access mode.
            **({"by_access": usage["by_access"]} if "by_access" in usage else {}),
        }
        if usage_reported
        else None
    )
    # S4: api_key Hops whose usage is unknown although the invocation was
    # billed; reported even when no invocation reported any usage at all.
    unmeasured = (
        [hop_id for hop_id in usage.get("billed_usage_unmeasured_hops") or [] if isinstance(hop_id, str)]
        if isinstance(usage, Mapping) else []
    )

    stop_reason = run.get("stop_reason")
    mechanical_stop = isinstance(stop_reason, str) and stop_reason.startswith(
        MECHANICAL_PREEMPTION_PREFIX
    )
    # B5-C3: the whole anomaly text, exactly as the eligibility predicate cuts
    # it, so a concatenation of anomalies is not a member either.
    ineligible_mechanical = mechanical_stop and (
        stop_reason[len(MECHANICAL_PREEMPTION_PREFIX):] not in RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES
    )
    mechanical_next_action = (
        _INELIGIBLE_MECHANICAL_NEXT_ACTION if ineligible_mechanical else _MECHANICAL_RECOVERY_NEXT_ACTION
    )

    # S2 of FTR-WFC-ANTHROPIC-API-ADAPTER: the access mode per Claude Hop and
    # the checked authentication, carried over from the audit's enum-only
    # projection; absent (and the report unchanged) for a Run without it.
    access_report = None
    if isinstance(audit.get("access"), list):
        access_report = []
        for entry in audit["access"]:
            if not isinstance(entry, Mapping):
                continue
            authentication = entry.get("authentication")
            authentication = authentication if isinstance(authentication, Mapping) else {}
            access_report.append({
                "hop_id": entry.get("hop_id"), "phase": entry.get("phase"), "access": entry.get("access"),
                "max_budget_usd": entry.get("max_budget_usd"),
                "auth_method": authentication.get("auth_method"),
                "api_key_source": authentication.get("api_key_source"),
                "check": authentication.get("outcome"),
            })

    no_question = status == "awaiting_human" and run.get("human_question_present") is False

    # O10B: the audit's closed-enum projection of the Run's reconcile reason.
    # Absent from every archive built before that slice, which therefore
    # keeps the fixed table's generic `reconcile_required` line unchanged.
    interruption_reconcile = run.get("reconcile_reason") == "interruption"
    # R-3: the third `reconcile_required` shape with a real recovery path.
    hop_completion_reconcile = run.get("reconcile_reason") == "hop_completion_pending"

    next_action = None
    if not success:
        if status == "awaiting_human" and stop_reason == DISPATCH_HOLD_STOP_REASON:
            # P2: the fourth recovery class. Checked first because the hold
            # stop carries its own question (how to withdraw it), so the
            # question-less branches below do not apply, and the generic
            # "answer the open question" line would not name `wfc hold`.
            next_action = _HOLD_NEXT_ACTION
        elif status == "awaiting_human" and stop_reason == EVIDENCE_DIAGNOSTIC_CONTEXT_OVERFLOW_STOP_REASON:
            # D-HED-4 part 3: the fifth recovery class. Checked before the
            # question-keyed branches: the stop carries its own question, and
            # the generic "answer the open question, then run `wfc resume`"
            # would name no recovery that the engine's fit check can reach.
            next_action = _EVIDENCE_DIAGNOSTIC_CONTEXT_NEXT_ACTION
        elif no_question and mechanical_stop:
            # No open human question is recorded, and the stop is a
            # recoverable mechanical one: "answer the open question" would
            # name a path that does not exist (the exact incident this
            # WorkItem fixes), but `wfc resume` genuinely does -- unless the
            # anomaly text proves it ineligible (B5-C3).
            next_action = mechanical_next_action
        elif status == "reconcile_required" and mechanical_stop:
            # Part A's whole point: a recoverable mechanical stop now
            # classifies "reconcile_required" rather than terminal
            # "awaiting_human". The fixed table's "a human must reconcile
            # the Run's conflicting state before resuming" asserts a
            # conflicting state the recovery predicate guarantees is absent,
            # and withholds the one path that actually exists for it -- unless
            # the anomaly text proves it ineligible (B5-C3).
            next_action = mechanical_next_action
        elif status == "reconcile_required" and hop_completion_reconcile:
            # R-3: narrow on purpose, exactly like the interruption line
            # below it -- keyed on the audit's own closed-enum projection of
            # the reconcile reason, so every other reason and every archive
            # built before this slice keeps the fixed table's generic line.
            next_action = _HOP_COMPLETION_NEXT_ACTION
        elif status == "reconcile_required" and interruption_reconcile:
            # O10B: the one other `reconcile_required` shape with a real
            # recovery path. Kept narrow on purpose: every other reconcile
            # reason, and a legacy archive with none recorded, keeps the
            # fixed table's generic line, which is fail-closed.
            next_action = _INTERRUPTION_RECOVERY_NEXT_ACTION
        elif no_question:
            # No open human question is recorded, but the stop is NOT a
            # recoverable mechanical one (e.g. an open blocking Finding):
            # `wfc resume`'s own eligibility check requires the
            # `mechanical_preemption:` prefix, so for this shape it silently
            # no-ops rather than recovering or refusing by name. Naming it
            # here would repeat the incident under a different trigger.
            next_action = _NO_RECOVERY_NEXT_ACTION
        else:
            next_action = _NEXT_HUMAN_CHOICE.get(status, _UNKNOWN_NEXT_ACTION)

    report = {
        "schema": REPORT_SCHEMA,
        "attempt_id": audit.get("attempt_id"),
        "status": status,
        "status_known": status != "unknown",
        "stop_reason": run.get("stop_reason"),
        "run_id": run.get("run_id"),
        "work_item_id": run.get("work_item_id"),
        "program": program,
        "hops_used": run.get("hops_used"),
        "hop_limit": run.get("hop_limit"),
        # O8: the audit's structural projection of every recorded maintainer
        # Hop-budget extension, carried through unchanged (an empty list for
        # every Run that was never extended).
        "budget_extensions": run.get("budget_extensions") or [],
        "commits": commits,
        "evidence": evidence_lines,
        "findings_open_blocking": open_blocking,
        "archive_ref": archive_ref,
        "limits": limits,
        "next_action": next_action,
        "not_done": not_done,
        "usage": usage_report,
    }
    hold = _dispatch_hold_report(audit.get("dispatch_hold"), run, hold_record)
    if hold is not None:
        # P2: present only for a Run archived while a hold record existed, so
        # every other report keeps its exact keys.
        report["dispatch_hold"] = hold
    if proposed:
        # QW3 (C2): present only when the stopped Run recorded a proposal, so
        # every other report keeps its exact keys.
        report["findings_proposed"] = proposed
    if access_report is not None:
        report["access"] = access_report
    if unmeasured:
        report["billed_usage_unmeasured"] = unmeasured
    return report


_USAGE_METRIC_LABELS = (
    ("input_tokens", "input"),
    ("output_tokens", "output"),
    ("cache_read_tokens", "cache_read"),
    ("cache_creation_tokens", "cache_creation"),
    ("reasoning_output_tokens", "reasoning"),
)
# Shown only when the audit carries them (an invocation reported them).
_USAGE_OPTIONAL_LABELS = (
    ("cache_creation_5m_tokens", "cache_creation_5m"),
    ("cache_creation_1h_tokens", "cache_creation_1h"),
    ("web_search_requests", "web_search"),
    ("web_fetch_requests", "web_fetch"),
)
_ESTIMATE_NOTE = (
    "usage note  every cost figure is the provider's own list-price estimate for api_key Hops, "
    "never the bill; the billed cost is the Console's"
)


def _render_estimate(figure: Mapping[str, Any]) -> str | None:
    """``estimate USD x`` for one estimate figure, with its basis; a trailing
    ``+`` marks a lower bound. The word "estimate" always stands beside the
    amount, and the figure is labelled as covering ``api_key`` Hops only."""

    if figure.get("value") is None:
        return None
    marker = "+" if figure.get("lower_bound") else ""
    basis = ", ".join(figure.get("basis") or []) or "basis not reported"
    amount = format(Decimal(repr(figure["value"])), "f")
    return f"estimate USD {amount}{marker} (api_key Hops only, {basis})"


def _render_usage_metrics(metrics: Mapping[str, Any]) -> str:
    """One compact line fragment per figure; a trailing ``+`` marks a total
    that is a lower bound (some contributing invocation's figure was
    unknown) -- never presented as exact when it is not. The estimate, when
    the group has one, follows the token figures."""

    parts = []
    for key, label in (*_USAGE_METRIC_LABELS, *_USAGE_OPTIONAL_LABELS):
        figure = metrics.get(key)
        if figure is None or figure["value"] is None:
            continue
        marker = "+" if figure["lower_bound"] else ""
        parts.append(f"{label}={figure['value']}{marker}")
    estimate = _render_estimate(metrics.get("estimated_cost_usd") or {})
    if estimate is not None:
        parts.append(estimate)
    return " ".join(parts) if parts else "none reported"


def _render_dispatch_hold(hold: Mapping[str, Any] | None) -> list[str]:
    """P2: the hold, when it was observed and the operator's reason, as report lines."""

    if not hold:
        return []
    requested = f"  requested {hold['requested_at']}" if hold.get("requested_at") else ""
    boundary = hold.get("observed_before_hop")
    if hold.get("state") == "refused":
        name = hold.get("refusal")
        detail = HoldRefusal(name).detail if name in _HOLD_REFUSALS else "the hold record was not followed"
        lines = [f"hold        refused ({name or 'unnamed'}): {detail}"]
    elif boundary is not None:
        lines = [
            f"hold        held{requested}  observed at the boundary before Hop {boundary}; "
            "nothing was dispatched and no Hop was charged"
        ]
    else:
        lines = [f"hold        recorded{requested}  not yet observed by the engine"]
    if hold.get("state") == "held":
        if hold.get("reason") is not None:
            lines.append(
                f"hold reason {one_line(hold['reason'], 500)}  "
                "(operator-supplied text, never an authority)"
            )
        else:
            lines.append(f"hold reason {_HOLD_REASON_NOT_IN_AUDIT}")
    return lines


def render_report_text(report: Mapping[str, Any]) -> str:
    lines = [f"WFC RUN  {report.get('attempt_id') or ''}", ""]

    budget = ""
    if report.get("hop_limit") is not None:
        budget = f"  {report.get('hops_used')} of {report.get('hop_limit')} hops"
    program = f"  {report['program']}" if report.get("program") else ""
    lines.append(f"outcome     {report['status']}{program}{budget}  run {report.get('run_id') or ''}")
    if not report.get("status_known"):
        lines.append("            status is unknown -- not reported as success")
    if report.get("stop_reason"):
        lines.append(f"stop reason {report['stop_reason']}")

    for extension in report.get("budget_extensions") or []:
        lines.append(
            f"budget ext  +{extension.get('additional_hops')} hops "
            f"({extension.get('hop_limit_before')} -> {extension.get('hop_limit_after')})  "
            f"used {extension.get('hop_used_at_grant')} at grant  "
            f"{extension.get('granted_at')}  "
            f"authority sha256:{extension.get('authority_sha256')}"
        )

    lines.extend(_render_dispatch_hold(report.get("dispatch_hold")))

    if report.get("commits"):
        lines.append("commits     " + "  ".join(report["commits"]))
    else:
        lines.append("commits     none")

    if report.get("evidence"):
        for item in report["evidence"]:
            status_bit = item.get("status") or item.get("error_class") or "unknown"
            exit_bit = "" if item.get("exit_code") is None else f"  exit {item['exit_code']}"
            lines.append(f"evidence    {item.get('command_name')}  {status_bit}{exit_bit}  ({item.get('hop_id')})")
    else:
        lines.append("evidence    none")

    if report.get("findings_open_blocking"):
        lines.append("findings    open blocking: " + ", ".join(report["findings_open_blocking"]))
    elif report.get("findings_proposed"):
        # The ledger is empty of open Findings, but the stopped Hop proposed
        # some it never applied: "none open" would read as "none found".
        lines.append("findings    ledger: no open Finding")
    else:
        lines.append("findings    none open")
    proposed = report.get("findings_proposed") or []
    if proposed:
        blocking = sum(1 for item in proposed if item["blocking"])
        lines.append(
            "findings    proposed (observation only, not ledger state): "
            f"{len(proposed)}, {blocking} blocking"
        )
        for item in proposed:
            kind = "blocking" if item["blocking"] else "non-blocking"
            refs = f"  [{', '.join(one_line(ref, 80) for ref in item['evidence_refs'])}]" if item["evidence_refs"] else ""
            lines.append(f"            {kind}: {one_line(item['invariant'])}{refs}")

    if report.get("usage"):
        usage = report["usage"]
        counts = usage["coverage_counts"]
        lines.append(
            "usage       coverage "
            f"complete={counts['complete']} partial={counts['partial']} none={counts['none']}"
        )
        lines.append(f"usage total {_render_usage_metrics(usage['totals'])}")
        for role in sorted(usage["by_role"]):
            lines.append(f"usage role  {role}  {_render_usage_metrics(usage['by_role'][role])}")
        for mode in usage.get("by_access") or {}:
            lines.append(f"usage mode  {mode}  {_render_usage_metrics(usage['by_access'][mode])}")
        if any(
            isinstance(metrics, Mapping) and "estimated_cost_usd" in metrics
            for group in (usage["by_role"], usage.get("by_access") or {})
            for metrics in group.values()
        ):
            lines.append(_ESTIMATE_NOTE)

    if report.get("billed_usage_unmeasured"):
        lines.append(
            "unmeasured  api_key hops " + ", ".join(report["billed_usage_unmeasured"])
            + ": billed_usage_unmeasured -- its usage is unknown and cost of unknown amount may have been incurred "
            "(a timeout, a killed provider or no result); the Console is where to look"
        )

    for item in report.get("access") or []:
        cap = f"  cap USD {item['max_budget_usd']}" if item.get("max_budget_usd") else ""
        found = item.get("auth_method") or "not probed"
        if item.get("api_key_source"):
            found += f"/{item['api_key_source']}"
        lines.append(
            f"access      {item.get('hop_id')}  {item.get('phase')}  {item.get('access')}{cap}  "
            f"auth {found} ({item.get('check')})"
        )

    if report.get("archive_ref"):
        lines.append(f"archive     {report['archive_ref']}")

    if report.get("next_action"):
        lines.append(f"next        {report['next_action']}")

    for item in report.get("not_done") or []:
        lines.append(f"not done    {item}")

    return "\n".join(lines) + "\n"


def render_report_json(report: Mapping[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


def _load_audit_source(path: Path) -> dict:
    """Accept either an attempt directory or an already-written ``audit.json``."""

    if path.is_dir():
        return project_audit(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReportError(f"{path} is not a readable audit.json or attempt directory: {error}") from error
    if not isinstance(data, dict):
        raise ReportError(f"{path} does not contain a JSON object")
    return data


def _archived_hold_record(source: Path) -> DispatchHold | HoldRefusal | None:
    """The raw hold record archived beside ``source``, if one can be read.

    ``source`` is an Attempt directory or an ``audit.json``, whose own
    ``manifest.json`` sits in the same directory; with neither (a bare
    ``audit.json``, or raw files that were not retained) there is nothing to
    read and the report says the reason is not carried by the audit.
    """

    return read_archived_dispatch_hold(source if source.is_dir() else source.parent)


def resolve_attempt_from_repository(repository: str, config_relpath: str) -> Path:
    """Resolve the one archived Attempt's ``audit.json`` from ``repository``'s
    own Consumer Config, via ``frontdoor.config.resolve_evidence`` (WI-WFC-
    BETA2-O5-001, D1 Option B's companion report-side change).

    ``--repository`` here names the CONSUMER repository, never the Evidence
    repository or an Attempt directly -- the positional ``source`` argument
    still does that. Refuses (``ReportError``) when the Evidence location
    cannot be resolved at all, when it holds no archived Attempt yet, and
    when it holds more than one: this command resolves *an* Attempt, singular,
    and never guesses which one among several."""

    try:
        root = repository_identity(Path(repository))
    except GitPreflightError as error:
        raise ReportError(str(error)) from error

    try:
        _path(config_relpath, context="--config")
    except CommissionError as error:
        raise ReportError(str(error)) from error

    config_file = root / config_relpath
    try:
        config_text = config_file.read_text(encoding="utf-8")
    except OSError as error:
        raise ReportError(
            f"cannot read Consumer Config '{config_file}': {error} (run `wfc init` first, or pass --config)"
        ) from error

    try:
        config = consumer_config_from_yaml(config_text)
        settings = resolve_evidence(config, root)
    except CommissionError as error:
        raise ReportError(f"cannot resolve the Evidence location from {root}'s Consumer Config: {error}") from error

    if not settings.path.is_dir():
        raise ReportError(
            f"unresolvable Evidence location: no Evidence repository at {settings.path} "
            "(run `wfc init` against it, or pass an Attempt directory or audit.json path directly as SOURCE)"
        )

    candidates = sorted(settings.path.glob("archive/**/audit.json"))
    if not candidates:
        raise ReportError(
            f"unresolvable Evidence location: no archived Attempt found under {settings.path} "
            "(pass an Attempt directory or audit.json path directly as SOURCE once a Run has been archived)"
        )
    if len(candidates) > 1:
        listed = ", ".join(str(candidate) for candidate in candidates)
        raise ReportError(
            f"ambiguous input: {len(candidates)} archived Attempts found under {settings.path}; "
            f"pass one explicitly as SOURCE instead of --repository: {listed}"
        )
    return candidates[0]


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="wfc report",
        description=(
            "Render the consolidated result of an archived Attempt from its audit projection. "
            "SOURCE (an archived Attempt directory, or an audit.json path) names the Evidence/"
            "Attempt location directly. --repository instead names the CONSUMER repository and "
            "resolves the Evidence location from its own Consumer Config, refusing if that "
            "resolves to zero or more than one archived Attempt. Pass exactly one of the two."
        ),
    )
    parser.add_argument("source", nargs="?", default=None,
                         help="an archived Attempt directory, or an audit.json path "
                              "(mutually exclusive with --repository)")
    parser.add_argument("--repository", default=None,
                         help="the CONSUMER repository whose own Consumer Config names the Evidence "
                              "location (mutually exclusive with SOURCE)")
    parser.add_argument("--config", default=DEFAULT_CONFIG_PATH,
                         help=f"Consumer Config path, relative to --repository; used only with "
                              f"--repository (default: {DEFAULT_CONFIG_PATH})")
    parser.add_argument("--json", action="store_true", dest="as_json")
    return parser.parse_args(argv)


def _resolve_source(args: argparse.Namespace) -> Path:
    if args.source is not None and args.repository is not None:
        raise ReportError(
            f"ambiguous input: pass either SOURCE ({args.source!r}) or --repository "
            f"({args.repository!r}), not both"
        )
    if args.source is not None:
        return Path(args.source)
    if args.repository is None:
        raise ReportError("either SOURCE or --repository is required")
    return resolve_attempt_from_repository(args.repository, args.config)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    try:
        source = _resolve_source(args)
        audit = _load_audit_source(source)
        report = build_report(audit, hold_record=_archived_hold_record(source))
    except ProjectionError as error:
        print(f"wfc report: {error}", file=sys.stderr)
        return 3
    except (ReportError, AuditError) as error:
        print(f"wfc report: {error}", file=sys.stderr)
        return 2
    print(render_report_json(report) if args.as_json else render_report_text(report), end="")
    return 0
