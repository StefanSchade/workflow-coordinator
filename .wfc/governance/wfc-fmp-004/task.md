# Functional Model evolution, part 2(b): document 08 as a gap list with evidence pointers, governed salvage successor of wfc-fmp-002

SALVAGE PRESERVES WORK, NOT AUTHORITY. This checkout starts from `main` plus one non-authoritative `wip(...)` commit that preserves, byte-identically, document `08-gap-analysis.adoc` of the preserved candidate of Commission `wfc-fmp-002` (branch `wfc/wfc-fmp-002` at `66042026`). Documents 06 and 07 of part 2 are already on `main` (reviewed). This task is (b) of the maintainer-accepted decomposition: document 08 only. Ancestry earns no correctness credit.

## Maintainer decisions that bind this part
* D2 reference models as stated in `06-reference-model-delimitation.adoc` and `07-target-structure.adoc` (read both; apply them, do not redo them).
* HED strategy 1: avoid unnecessary absolute, negative and completeness claims; relativise by rewriting; design-relevant facts stay evidenced; review criteria are not weakened.
* Document 08 becomes a *gap list with evidence pointers and no Verified labels*: each row names the gap (target versus current state per chapter and problem area), the source location that shows the current state, the evidence status vocabulary of part 1, the closure kind (reconcile, write, empirically qualify, decide, defer) and the state "see source; open if ...". Rows that make a claim about the current product carry a pointer, not a verdict.

## What to do
1. Implement phase: read the preserved 08, the part-1 documents 01 to 05, and 06 and 07. Rewrite 08 as described; keep every gap that 07 or the later work plan depends on; drop prose that restates sources. Update `README.adoc` only with the row or status for document 08 (09 and 10 remain planned). If you change nothing in a file, do not name it in a CommitIntent.
2. Broad review: independent review of 08 and the README change against the repository, documents 01 to 07 and D2. Findings are defects: a false or misleading design-relevant claim, an inconsistency with 06/07, a row without a usable source pointer, a render failure. Unneeded absolutes are non-blocking observations. Write `fmp4-broad-review.adoc`.
3. Correct, focused review and renewed broad review as the program requires. A second blocking pass of the same class means the package stops and returns to the maintainer; say so in the handoff.

## Scope and constraints
File-exact scope: `08-gap-analysis.adoc`, `README.adoc` and the two review artifacts `fmp4-broad-review.adoc` and `fmp4-focused-review.adoc` in `docs/warm_storage/post-beta-planning/functional-model-evolution`. Documentation only: no product code, tests, governance files or configuration. No company-specific content.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Do not run `make` in your sandbox; the evidence commands judge.

## Acceptance

08 is a gap list, each row with a source pointer and no *Verified* label; the D2 delimitation is applied consistently with 06 and 07; the README agrees; lint and docs-render pass; independent review accepts.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
