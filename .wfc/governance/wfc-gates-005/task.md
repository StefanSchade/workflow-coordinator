# Single gate list, slice 1: the manifest, the projector and the consistency test

Implement Slice 1 of `docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc` exactly as specified there (section "Slice 1"), grounded in `docs/backlog/BUG-WFC-GATE-COVERAGE-DRIFT.adoc` (the gap table). The maintainer accepted Q1 to Q6 with the recommendations: the manifest is `scripts/gates.yaml` (Q1); the Consumer Config gains no evidence default now (Q2 later); whole-repository formatting is a separate mechanical change (Q3) and must not be bundled; Q7 (Ruff rule selection) is deferred; `scripts/wfc_release_state.py` (Slice 2) is NOT part of this Commission.

## Scope
Exactly the paths of Slice 1: `scripts/gates.yaml` (new), `scripts/wfc_gates.py` (new), `tests/architecture/test_gate_coverage.py` (new), `docs/developer_guide/ch01_development.adoc` (a short section naming the manifest as the single list), the record's status line in `docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc`, plus the review artifacts. No change to any gate, the Makefile, the workflow, `REQUIRED_GATES` or any Commission. The `make release-preflight` catalog step was already fixed directly by the maintainer's instruction (commit on main): transcribe the Makefile as it now stands and note in the manifest that fix is done.

Because Slice 1's manifest must reproduce the evidence sequence byte for byte, check that `scripts/wfc_gates.py evidence-flags` output equals the four-gate sequence this very Commission uses (lint, format-check, docs-render, test; argv and timeouts as in its request).

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; also use `-p no:cacheprovider`). Trusted evidence is what the Coordinator runs; your own runs of `pytest`/`ruff` (now available in the Hop) are exploratory. Do not weaken or delete an assertion; update a pinned text only where this change necessarily alters it, and say so. Skill word budgets are pinned by `tests/unit/test_agent_skill_content.py`: keep skill edits word-neutral or escalate in the pre-scan.

## Pre-scan before any edit (mandatory)
Before editing, find every test, document and skill text that pins or reproduces anything you change (search for the exact strings and function names in `tests/`, `docs/`, `examples/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file (a CommitIntent together with an escalation is refused by the runtime). The maintainer widens once for all of them.

## Acceptance

As stated in Slice 1 of the record: the manifest names every gate of the gap table with its contexts; each test assertion is shown to fail under a deliberate perturbation (the tests build perturbed copies in temporary trees); each exemption names a reason, an owner and a record; nothing outside the listed paths changed; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
