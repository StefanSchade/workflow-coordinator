# Single gate list, slice 2: `REQUIRED_GATES` derived from the manifest

Implement Slice 2 of `docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc` exactly as specified there (section "Slice 2", and Q6 as accepted by the maintainer: `scripts/wfc_release_state.py` loads the projector `scripts/wfc_gates.py` through the `importlib.util` pattern it already uses for `wfc_release_facts.py`; no PyYAML import, no second serialized copy of the manifest). Slice 1 (manifest `scripts/gates.yaml`, projector, `tests/architecture/test_gate_coverage.py`) is already integrated; read them first.

## Scope
`scripts/wfc_release_state.py`, `tests/unit/test_release_state.py`, `tests/integration/test_release_rehearsal.py`, `scripts/wfc_gates.py` (only to add what the `release_state` projection needs), `tests/architecture/test_gate_coverage.py` (only to keep its assertions green and to add the consistency assertion for this slice), `scripts/gates.yaml` (only if the slice needs a field), `docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc` (status line), the review artifacts `gates6-broad-review.adoc` and `gates6-focused-review.adoc` in `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/`.

## Requirements (from the record, binding)
The tuple's value is unchanged at the implementation commit (`("lint","format-check","test","docs-render","doc-catalog-check","build","dist-audit")`); the two test modules that build ledgers from it pass unchanged; removing a gate from the manifest changes the inspector's `missing` diagnostic accordingly; one test that the projection equals the manifest; one test that an unreadable or invalid manifest FAILS CLOSED with a named reason rather than an empty gate list (an empty tuple would silently accept any ledger: the one dangerous failure mode of this slice, the test is mandatory); the script stays standard-library-only.

## Pre-scan before any edit (mandatory)
Find every test, document and skill text that pins or reproduces `REQUIRED_GATES` or the inspector's diagnostics (`tests/`, `docs/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the scope above, do NOT edit anything: escalate at once with kind `scope`, listing all with line numbers in ONE message, with NO CommitIntent and no changed file.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. `pytest` and `ruff` are available in your Hop (`-p no:cacheprovider`); only the Coordinator's evidence counts. Do not weaken or delete an assertion.

## Acceptance

As stated in Slice 2 of the record, including the fail-closed test; each new assertion is shown to fail under a deliberate perturbation; nothing outside the listed paths changed; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
