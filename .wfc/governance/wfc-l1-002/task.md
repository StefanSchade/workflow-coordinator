# Beta-5 slice L1 (successor): verify, finish and independently review the salvaged provider-limit classifier

SALVAGE PRESERVES WORK, NOT AUTHORITY. The checkout's first commit is a non-authoritative `wip` operator-salvage commit holding the candidate of the paused Commission `wfc-l1-001` (its Run exhausted its Hop budget; its `make test` gate failed from Hop 3 on for an environmental reason of the operator's launch scripts, not for a product reason). Nothing in the candidate is accepted. This Commission re-establishes the evidence and gets the candidate independently reviewed from scratch.

Specification: `docs/backlog/FTR-WFC-PROVIDER-LIMIT-DETECTION.adoc`, sections "Design", "File-exact scope" slice L1, AC-L1-1 to AC-L1-5, and `docs/warm_storage/post-beta-planning/pause-pacing-limits/design.adoc` Capability 3.

## Decisions
* Classification is diagnostics only: charging, admission, routing, recovery and Finding authority stay unchanged; no class derived from untrusted text may change a charge or an eligibility. The closed class vocabulary of the design; `unknown` is the default; no echo of any input text (PL-4).
* The candidate files are the starting point, not a given. Read them against the specification and each acceptance criterion; fix any defect, gap or weak assertion you find. Do not rewrite what is correct. No existing assertion may be weakened.
* First Hop: verify the candidate (read it, run the targeted tests and the three pre-existing test files it touches), correct what you find, and update the slice record in the FTR document to say what was verified and what changed. That record change is the Hop's commit even if the code needed nothing.
* Run targeted tests with the checkout's own Python; the repository's full gate runs as Evidence after your Hop.

## Scope and constraints
File-exact scope: `src/workflow_coordinator/provider_limits.py`, `api_access.py`, `claude_adapter.py` (all under `src/workflow_coordinator/`), `tests/unit/test_provider_limits.py`, `tests/unit/test_claude_api_usage_execute_s4.py`, `tests/unit/test_api_access.py`, `docs/operator_manual/ch07_diagnostics/02_failure_modes.adoc`, `docs/technical_model/ch02_current_mechanics/04_persistence_adapters.adoc`, `docs/backlog/FTR-WFC-PROVIDER-LIMIT-DETECTION.adoc`, and the two review artifacts `pause-pacing-limits/l1-broad-review.adoc`, `l1-focused-review.adoc` (new; authored by the reviewers). Reviewers: your verdict must stand on your own reading of the code, the tests and the specification, not on any earlier review.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path; an absent scope entry authorizes exactly one new regular file. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored files.

## Acceptance

AC-L1-1 to AC-L1-5 hold and are covered by tests; the no-echo property test covers every branch; the new tests fail against the old implementation where the specification says they must; lint, format-check and tests pass; an independent broad review and a focused review of corrections, if any, are recorded.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
