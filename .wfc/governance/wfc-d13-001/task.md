# Release-tool defects D-1 to D-3 (offline, Must for Beta 5)

Fix the three recorded offline defects of the release tooling. Source of the records: `docs/warm_storage/post-beta-planning/l1-inventory/decision-briefs-round2-2026-12-26.adoc`, section 4 (current-source check at the time of writing; re-verify each against the code first).

* **D-1.** The S07 check in `scripts/wfc_release_state.py` (around `:875`) requires the Q1 manifest `status == "prepared"`; after launch the manifest status is `q1_launched`, so the check rejects a launched state. A strict `xfail` in `tests/integration/test_release_rehearsal.py` records it. Fix the check so that it accepts the post-launch status where the step is meant to hold afterwards, and keep rejecting any other status. Turn the strict `xfail` into a passing test.
* **D-2.** A Run stopped by a blocking Finding is reported as `H-09` instead of `H-10` (`scripts/wfc_release_state.py`, around `:941-945`, `STOP_CLASSIFICATIONS`). Read the surrounding classification and finding code first, determine from the code which stop classifications belong to which finding, then make the classification of a Run stopped by a blocking Finding produce `H-10`. This defect is reported but not re-read by the author of the brief: if the code shows it is not present or is already specified otherwise, say so with the evidence and make no change for D-2.
* **D-3.** Chapter filename mismatch: `scripts/wfc_release_closure.py` (around `:931`) emits the dashed form (`...-the-release-of-0-1-0b5.adoc`), while `scripts/wfc_release_state.py` (around `:1304`) accepts only the dotted version in the pattern (`...the-release-of-{version}.adoc`). Make the two agree. Decide which form is the intended one from the other uses in `scripts/`, `docs/` and the tests (search, do not guess), change the side that is wrong and name the evidence in the handoff. The post-publication steps S15 and S16 must accept the name the tooling itself emits.

## Decisions
* Minimal fixes. Each defect gets a test that fails on the unfixed code and passes on the fixed code, written first where practical. No existing assertion is weakened or removed (the strict xfail of D-1 is replaced by a passing test of the same behavior).
* No change to release behaviour beyond the three defects; no gate, workflow, Makefile, config or documentation change.

## Scope and constraints
File-exact scope: `scripts/wfc_release_state.py`, `scripts/wfc_release_closure.py`, `tests/integration/test_release_rehearsal.py`, and the two review artifacts `docs/warm_storage/post-beta-planning/l1-inventory/d13-broad-review.adoc` and `d13-focused-review.adoc` (new, authored by the reviewers). Run targeted tests with the checkout's own Python; the full gate runs as Evidence after your Hop.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path; an absent scope entry authorizes exactly one new regular file. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored files.

## Acceptance

D-1, D-2 (or evidenced non-presence) and D-3 are fixed with tests that fail before and pass after; lint, format-check and tests pass; an independent broad review is recorded.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
