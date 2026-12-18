# RPS-WI-09 (correction): resolve the blocking Finding of the independent review of the rehearsal candidate

The checkout starts from the candidate of the Commission `wfc-rpswi09-002` (rehearsal test, fixtures, `rehearsal-record.adoc`, and its review `rpswi09-broad-review.adoc`). That Run stopped (`reconcile_required`, not recoverable) with one open blocking Finding, F001, recorded in `docs/warm_storage/post-beta-planning/release-process-simplification/rpswi09-broad-review.adoc` (section "Blocking Finding -- `S15` holds only through the fixture's filename"). Read it and the Work Item `docs/warm_storage/post-beta-planning/release-process-simplification/work-items.adoc#wi09`. Treat the existing candidate as work to correct, not to redo.

## Task

Apply the review's feasible correction, inside the Work Item's scope and with no change to `scripts/`:
1. Assert the seam: the chapter filename the rehearsal creates is the one the generated release-record task names (`@@CHAPTER@@`).
2. Show the defect: one test that creates the chapter under the name the record task emits and asserts that `s15` then does not hold, naming the two filename forms, pinned (strict `xfail` or equivalent) so that it fails when the matcher is fixed.
3. Keep the chain readable: keep the dotted name in the main walk with an in-place comment marking the `s15` workaround (as done for `D-1`), or strictly `xfail` the `S15`/`S16` rows.
4. Record it: a third defect `D-3` in `rehearsal-record.adoc` with the structure of `D-1` and `D-2` (fact, effect, evidence, recommendation), the `S14` to `S16` claim qualified, and the recommendation folded into the one corrective Work Item the record already proposes.
Verify the review's other findings and observations stay satisfied. The old review file stays unchanged as history; the reviews of this Run are `rpswi09c-broad-review.adoc` and `rpswi09c-focused-review.adoc`.

## Out of scope
Any change to `scripts/`, workflows, contract chapters, existing tests or other files; no fix of the matcher; no network, provider, real release, tag, push or setting change.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (set `PYTHONDONTWRITEBYTECODE=1`). Trusted evidence: `make lint`, `make docs-render`, `make test`.

## Acceptance

F001 resolved as described and independently confirmed; the record states what was not proven; the Work Item's acceptance criteria hold; no other file changed; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, external-setting change, Runtime promotion, integration into main or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the correction cannot be made inside scope, and say precisely why.
