# Analyse execution-binding drift and record it as a backlog bug (no fix)

An external WFC consumer (Knowledge Service) reports that execution overrides given to `wfc request` were not given to `wfc run`, so the Run resolved a different binding (Sonnet instead of the intended Opus) with no mismatch detected. Read the consumer's forensic report `docs/warm_storage/post-beta-planning/execution-binding-drift/inputs/ks-forensic-report-2026-12-18.adoc.txt` (informative, operator-reported, unverified; do not treat its claims as established) and the package `docs/warm_storage/post-beta-planning/execution-binding-drift/README.adoc`.

## Task

1. **Assess** the finding from the viewpoint of WFC's product architecture against the current source on main (`src/workflow_coordinator/frontdoor/{plan,emit_request,request,lifecycle,config}.py` and neighbours): where the Consumer Request, the Execution Envelope and the Run launch are separated, which invariants that separation serves, whether the mechanism described is real, and what is intentional versus a defect. Check the report's claims against the code; correct what does not hold. Record the Beta 4 versus current-main question (code at tag `v0.1.0b4` versus main) from Git.
2. **Reproduce deterministically**, offline, without a billable provider (a fake or scripted provider, or pre-dispatch interception, using the existing test harness): request with an override, launch without it; the positive counterpart with the override; a divergent launch binding including the subscription versus `api_key` access mode and the per-invocation budget. State the observed behaviour, not the expected one.
3. **Record** it as `docs/backlog/BUG-WFC-EXECUTION-BINDING-DRIFT.adoc`, following the structure and header fields of the existing `docs/backlog/BUG-WFC-*.adoc` records: facts, mechanism, classification (product contract defect versus operator error versus both), severity rationale including the billing-authority extension, the reproduction (exact steps and, if added, the test), the evidence reference to the consumer case `KS-WFC-EXECUTION-BINDING-20261218-01` and its Run IDs by reference only (the consumer's Evidence is private and not available to you; copy none of it), the desired product property, the candidate remedies of the report with their trade-offs against existing invariants (resume, replanning, old requests, unattended operation, Beta 4 consumers), open questions, and a proposed next action. State what remains unverified, in particular the historical population of affected Runs, which only the consumer's own Evidence can establish.
4. The reproduction may be committed as a test only if it is deterministic, offline and fast, and is marked `xfail(strict=True)` for the defective behaviour so that the suite stays green and the test flips when the defect is fixed. Otherwise describe the reproduction in the record. Do not weaken or change any existing test.

## Out of scope

No fix and no change under `src/`, no design of the remedy beyond the trade-off analysis, no change to configuration, skills or governance. The separate quota-interrupted-empty-Hop budget observation of the report is another candidate: mention it once as out of scope, do not analyse it.

## Rules

Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (set `PYTHONDONTWRITEBYTECODE=1`). Trusted evidence: `make lint`, `make docs-render`, `make test`. Update `docs/warm_storage/post-beta-planning/execution-binding-drift/README.adoc` status to point at the record. The independent broad review checks the claims against code and Git, the reproduction, that no fix crept in, and that evidence is referenced rather than copied.

## Acceptance

The backlog record exists, follows the BUG record structure, and states facts, mechanism, classification, severity, reproduction, evidence reference, candidate remedies with trade-offs, open questions and next action; every claim about WFC behaviour is checked against code or Git; unverified items are labelled; the optional reproduction test is deterministic, offline, fast and \`xfail(strict=True)\`; no file under \`src/\` or outside the scope changed; the trusted evidence passes.

## Withheld authority

No push, tag, release, publication, Runtime promotion, change outside the scope, or authorization of a fix Commission.

## Default escalation

Record an uncertainty in the record and your handoff with a recommendation and continue; stop only if the analysis cannot be performed, and say precisely why.
