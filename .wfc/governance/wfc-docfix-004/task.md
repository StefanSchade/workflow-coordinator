# Documentation of the sixth recovery class (`unstarted_continuation`) and the extend-budget hint

## What changed in the product
Merged in `main` as `wfc-eb-001` (commit `7ed02a48`, read it with `git show`): `wfc resume` now has a sixth mechanically decidable recovery class. A `ready` Run that the Coordinator's own continuation launch (`wfc extend-budget` or a mechanical recovery) left unstarted because the engine refused before it began -- no dispatch marker, no open stop or question, at least one autonomous Hop of budget left, and the latest launch-family journal record a continuation spawn followed by the cached classification `interrupted` -- is started again by `wfc resume`. Unlike the other classes it writes no Run state at all (grant, charged Hops and checkpoint stay byte for byte); the live-fact and identity re-verification is the shared one; the journal uses the existing `mechanical_recovery_*` records with `recovery_class` `unstarted_continuation`; `wfc resume --preview` names it; the extend-budget confirmation block now carries an `environment` line (the continuation engine inherits the environment, `WFC_BOUNDARY_AUTHENTICATION_PATH` must be set when the boundary needs it), and the refusal of `wfc extend-budget` for an `interrupted` Run explains the re-drive. Read the code (`reducer.py::diagnose_unstarted_continuation_redrive_eligibility`, `frontdoor/lifecycle.py` near `RECOVERY_CLASS_UNSTARTED_CONTINUATION`, the preview text and `_CONTINUATION_ENVIRONMENT_HINT`) and the independent review `docs/warm_storage/post-beta-planning/l1-inventory/eb-broad-review.adoc` before writing.

## What to do
1. `docs/operator_manual/ch06_recovery/01_outcomes.adoc`: change "five" to "six" wherever it counts the classes `wfc resume` drives (lines around 45, 74, 79, 95, 100), add the sixth class with its distinguishing facts and the sentence that it writes nothing to the Run, and keep the neighbouring classes' text unchanged. Add an anchor for the class like the neighbours.
2. Where the operator manual documents `wfc extend-budget` (search `docs/operator_manual/` for it; `ch03_running/01_preparation.adoc` and `ch07_diagnostics/02_failure_modes.adoc` are in scope for this), state the environment requirement and that a continuation that refused before starting is started again by `wfc resume` without a new grant. Change those two files only where the statement belongs; do not touch unrelated "five" counts.
3. `docs/release_notes/release_notes.adoc`: add a short entry under the not-yet-released section in the style of its neighbours (integrated in `main`; not released) for the sixth recovery class.
4. `docs/backlog/BUG-WFC-EXTEND-BUDGET-CONTINUATION-PREFLIGHT-GAP.adoc`: change the status line to state that the defect is fixed in `main` by `wfc-eb-001` (commit `7ed02a48`) through the narrow re-drive, and that a preflight before the grant and a rollback of the grant were considered and not chosen; keep the rest of the record.

## Constraints
File-exact scope: the five documents named above and the two review artifacts `docs/warm_storage/post-beta-planning/l1-inventory/dfx-broad-review.adoc` and `dfx-focused-review.adoc` (new). Dense reference style; no claim beyond what the code and the review establish; no change to historical review artifacts.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path; an absent scope entry authorizes exactly one new regular file. Never change directory in a Bash call; no Git write commands; leave no untracked files.

## Acceptance

The manual counts six classes consistently; the sixth class and the extend-budget environment hint are documented and agree with the code; the release-note entry and the backlog status are accurate; documentation renders strictly; lint, format-check and tests pass; an independent broad review is recorded.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
