# Beta-5 candidates B5-C1 and B5-C3: scope classification in the run ritual; ineligible recovery class in the stop report

Implement candidates **B5-C1** and **B5-C3** exactly as specified in sections "B5-C1" and "B5-C3" of `docs/warm_storage/post-beta-planning/beta5-failure-economics/03-beta5-candidates.adoc` (problem, "The smallest change", "Files likely touched", "Tests and evidence", "Risks"). The maintainer accepted both on 2026-12-26. Both are output-only: no new check, no new refusal, no eligibility or authorization decision moves.

## Decisions for the open points
- B5-C1: `_authorize` computes the report itself with one call, as it does for `context_view_report`. Print the classification for the initial phase only (the phase the prelaunch refusal judges). Under `direct` print one line stating that no writable-scope classification applies under `direct`. Wording of per-entry lines is exactly `render_boundary_scope_lines` output, identical to `wfc plan`.
- B5-C3: import `RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES` from `reducer`, never copy it; a test asserts the import rather than a literal list. Non-membership of the whole anomaly text yields the new next-action line naming the fact and the real alternatives; every other shape keeps today's text unchanged.

## Scope and constraints
File-exact scope: `src/workflow_coordinator/frontdoor/lifecycle.py`, `src/workflow_coordinator/frontdoor/report.py`, `tests/unit/test_lifecycle_controller.py`, `tests/unit/test_report.py`, `tests/unit/test_report_status_coverage.py`, `docs/operator_manual/ch03_running/01_preparation.adoc`, `docs/operator_manual/ch07_diagnostics/02_failure_modes.adoc`, and review artifacts `docs/warm_storage/post-beta-planning/beta5-failure-economics/b5c13-broad-review.adoc` and `b5c13-focused-review.adoc`. Edit a doc file only if it actually enumerates the changed output. If a pinning test outside this scope asserts changed text, do not edit it: record exact paths and reason in the review artifact and handoff and stop with a scope escalation. No weakening of any assertion, of Trusted Commit, scope enforcement or evidence.

## Rules
Commit only through CommitIntent with file-exact paths naming only the files you changed in that Hop, one regular file per path, never a directory, never an unchanged path; if you change nothing, report no CommitIntent. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Do not rely on the full suite in your sandbox; the trusted evidence commands judge. Writing style for every document you touch: avoid unnecessary absolute, negative and completeness claims; state design-relevant facts with their evidence.

## Pre-scan before any edit (mandatory)
Search `src/` and `tests/` once for tests pinning the ritual transcript of `wfc run` and the report next-action text. If a file outside scope must change, edit nothing and escalate as above.

## Acceptance

Both change sets exist with the tests listed in the specifications; the new tests fail against the old implementation; existing ritual blocks and their order and every other report status text are unchanged; lint, format-check and tests pass.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
