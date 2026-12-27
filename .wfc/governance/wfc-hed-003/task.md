# Hop evidence diagnostics (HED): design continuation under HED strategy 1, governed salvage successor of wfc-hed-002

SALVAGE PRESERVES WORK, NOT AUTHORITY. This checkout starts from `main` plus one non-authoritative `wip(...)` commit that preserves, byte-identically, the candidate of Commission `wfc-hed-002` (branch `wfc/wfc-hed-002` at the head named in the commit message): documents `01` to `05` (`05` is the claim ledger, about 4200 lines), the README and the predecessors' review records `hed1-*` and `hed2-*` in `docs/warm_storage/post-beta-planning/hop-evidence-diagnostics`. Earlier Runs of this package did not converge: every renewed broad review found one to three new blocking findings of one class (an absolute or negative product statement, labelled Verified, that the source contradicts). Ancestry earns no correctness credit. The predecessor review records are read-only provenance.

## Open findings to resolve (from the predecessor's last review)
* F007: the claim that a status `error` "reaches no successor Hop in the shipped programs" (ledger row C52, repeated in documents 01, 02, 03) rests on an enumeration of the producers of the status, not on the paths by which a Hop is dispatched after a Hop whose last attempt holds an `error`. The reviewer found a path: a review Hop without a CommitIntent gets the durable-artifact anomaly, its gate still runs, the Run stops `awaiting_human`, `wfc resume` consults the durable-artifact predicate (which cannot see the evidence error), and the Run returns to `READY`. Correct the premise itself: enumerate the dispatch paths from the code, add the resume path to the design's cases, and say what each case means for how a failing gate is shown to the next Hop. Do not merely relabel the claim.

## Strategy 1 (accepted by the maintainer)
No absolute or negative product claim carries a Verified label. Such statements read "in the paths examined at <commit>, not found: ...", with the method named. Single facts keep a label only where the text shows file and line. Rewrite sentences; do not repair claims through a ledger. Replace the claim ledger `05-claim-ledger.adoc` by a short list of evidence pointers (statement, source, method, state "see source; open if ..."), keeping the rows that a recommendation depends on. Review criteria are not weakened; design-relevant facts stay evidenced.

## What to do
1. Implement phase: read the preserved documents, the predecessor reviews and the code the design relies on. Correct F007 as described, apply strategy 1 to documents 01 to 04, reduce `05` to evidence pointers, and update the README to say what the package now is. If you change nothing in a file, do not name it in a CommitIntent.
2. Broad review: independent review of 01 to 05 and the README against the repository. Findings are defects: a false or misleading design-relevant claim, an inconsistency between documents, a render failure. Unneeded absolutes are non-blocking observations. Judge the documents as they are. Write `hed3-broad-review.adoc`.
3. Correct, focused review and renewed broad review as the program requires. A second blocking pass of the same class stops the package and returns it to the maintainer; say so in the handoff.

## Scope and constraints
File-exact scope: documents 01 to 05, `README.adoc` and the review artifacts `hed3-broad-review.adoc` and `hed3-focused-review.adoc` in `docs/warm_storage/post-beta-planning/hop-evidence-diagnostics`. Design and planning only: no implementation approval, no source change, no weakening of governance. No company-specific content.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Do not run `make` in your sandbox; the evidence commands judge.

## Acceptance

F007's premise is corrected from the code; no absolute product claim carries a Verified label; the ledger is reduced to evidence pointers; lint and docs-render pass; independent review accepts.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
