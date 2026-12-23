# QW1 element E2: render the effective read view per phase in `wfc plan` and `wfc run`

Implement element E2 of the accepted quick win QW1 (`docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw1-resource-preflight.adoc`, "Implementation decision" E2, acceptance criterion 5, and its documentation list). E1 (`required_inputs`) and E3 (refusing an inert `git_read`) are NOT part of this Commission.

## Task
`wfc plan` and `wfc run` print, per executing phase, one block describing what that phase can actually read, using only values `RunExecutionConfiguration` already holds: the checkout root and how it is exposed under the Run-wide boundary (`direct`: the provider's own file tools confined to the checkout; `bubblewrap`: a private staged view of the checkout), each declared development resource with its reachability class (`shell only` under `direct`, `view-bound` under `bubblewrap`), the `git_read` activation (including "declared but inert under direct"), and the `context_view` state (including a restricted view and what it hides). Decide, from the adapter and boundary source, and state in the block and the documentation what is verified: whether paths under the checkout that are untracked or ignored (for example the staged inputs under `build/wfc/inputs/`) are visible to a Hop under each boundary mode. Observation from a recent Run `[M]`: under `bubblewrap` a Hop could not see `build/wfc/inputs/`. Verify against the source; if the source does not settle it, write the line as "not guaranteed" and record the open point in the backlog record named below; never claim visibility you did not verify. No access is widened, no grant, `allowRead` entry or boundary behaviour changes, and no guarantee is given about provider-internal tools. The block is output only; a Commission declaring none of the mechanisms and running under the same boundary gets exactly one concise block per phase (state the exact form in the test) while every other line of `wfc plan` stays byte-identical to today.

## Scope (file-exact)
`src/workflow_coordinator/frontdoor/plan.py`; the new test `tests/unit/test_effective_read_view_rendering.py`; the tests that pin the plan output: `tests/unit/test_frontdoor_init_plan.py`, `tests/unit/test_launch_golden_baseline.py`, `tests/unit/test_context_view.py`, `tests/unit/test_context_view_dispatch_frame.py`, `tests/unit/test_wfc_self_development.py`, `tests/unit/test_boundary_is_config_only.py`; documentation: `docs/operator_manual/ch03_running/01_preparation.adoc` (the effective read view, replacing the conceded gap), `docs/operator_manual/ch07_diagnostics/02_failure_modes.adoc` only if a failure-mode line pins the old output, `docs/release_notes/release_notes.adoc` (one entry), `docs/backlog/FTR-WFC-CROSS-REPOSITORY-READ-ACCESS.adoc` (status line and the open point), the review artifacts `qw1e2-broad-review.adoc` and `qw1e2-focused-review.adoc` in `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/`.

## Pre-scan before any edit (mandatory)
Find every test, document and skill text that pins or reproduces `wfc plan`/`wfc run` output you change (search exact strings and function names in `tests/`, `docs/`, `examples/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the scope above, do NOT edit anything: escalate at once with kind `scope`, listing every one with line numbers in ONE message, with NO CommitIntent and no changed file (a CommitIntent together with an escalation is refused by the runtime). Skill word budgets are pinned by `tests/unit/test_agent_skill_content.py`: keep skill edits word-neutral or list them in the escalation.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. `pytest` and `ruff` are available in your Hop (`-p no:cacheprovider`); the Coordinator's evidence is what counts. Do not weaken or delete an assertion; update a pinned output only where this change necessarily alters it, and say so.

## Acceptance

Per executing phase the block exists and matches the real configuration in both boundary modes; every claim in it is verified or labelled "not guaranteed"; `wfc plan` for a Commission under the same boundary differs from today only by the new block; no existing behaviour, refusal or grant changed; pinned tests and docs consistent; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
