#!/usr/bin/env python3
"""Recompute the evidence statistics of the WFC introduction dossier.

Usage: evidence-stats.py LABEL=EVIDENCE_REPO_ROOT [LABEL=ROOT ...]
Reads every `archive/**/audit.json` (schema wfc.audit/1) below each root. Unit of count:
one archived Attempt (one audit.json); an Attempt is one Run's archived state, a recovered
or resumed Run can add a further archive of the same Run id (counted once per Run id by
its largest-hop archive). Counts are over what is archived, not over everything ever run.
"""
import collections
import glob
import json
import statistics
import sys


def family(model):
    m = (model or "").lower()
    if "sonnet" in m:
        return "Claude Sonnet"
    if "opus" in m:
        return "Claude Opus"
    if "fable" in m:
        return "Claude Fable"
    if m.startswith("gpt"):
        return "Codex (GPT)"
    return "unrecorded (older archive format)"


def load(root):
    runs = {}
    for path in sorted(glob.glob(root + "/archive/**/audit.json", recursive=True)):
        try:
            audit = json.load(open(path))
        except (OSError, ValueError):
            continue
        rid = audit.get("run", {}).get("run_id") or audit.get("attempt_id")
        best = runs.get(rid)
        if best is None or len(audit.get("hops", [])) > len(best.get("hops", [])):
            runs[rid] = audit
    return runs


def summarize(label, root):
    runs = load(root)
    status = collections.Counter()
    fam = collections.Counter()
    phase = collections.Counter()
    outcome = collections.Counter()
    hops_completed = []
    with_correction = with_blocking = 0
    tok = collections.Counter()
    complete_usage = 0
    for audit in runs.values():
        run = audit["run"]
        status[run.get("status")] += 1
        hops = audit.get("hops", [])
        if run.get("status") == "completed":
            hops_completed.append(len(hops))
        corr = False
        for hop in hops:
            fam[family(hop.get("model"))] += 1
            phase[hop.get("phase") or "unrecorded"] += 1
            outcome[hop.get("outcome")] += 1
            corr = corr or hop.get("phase") == "correct"
        with_correction += corr
        with_blocking += any(f.get("blocking") for f in audit.get("findings", []))
        usage = audit.get("usage", {})
        cov = usage.get("coverage_counts", {})
        if usage.get("totals") and not cov.get("partial") and not cov.get("none"):
            complete_usage += 1
            for key in ("output_tokens", "reasoning_output_tokens"):
                tok[key] += usage["totals"].get(key, {}).get("value", 0)
    return {
        "label": label,
        "runs_archived": len(runs),
        "run_status": dict(status),
        "hops_total": sum(fam.values()),
        "hops_by_model_family": dict(fam),
        "hops_by_phase": dict(phase),
        "hop_outcomes": dict(outcome),
        "completed_runs_hops_median": statistics.median(hops_completed) if hops_completed else None,
        "completed_runs_hops_max": max(hops_completed) if hops_completed else None,
        "completed_runs_with_two_hops_or_fewer": sum(1 for h in hops_completed if h <= 2),
        "runs_with_a_correction_hop": with_correction,
        "runs_with_a_blocking_finding": with_blocking,
        "runs_with_complete_usage_data": complete_usage,
        "output_tokens_complete_usage_runs": tok["output_tokens"],
    }


if __name__ == "__main__":
    out = []
    for arg in sys.argv[1:]:
        label, root = arg.split("=", 1)
        out.append(summarize(label, root))
    print(json.dumps(out, indent=1))
