# Beta-5 failure economics, reduced-scope salvage successor of wfc-fe-003: documents 06 and 07 relativised, document 08 as a gap list

SALVAGE PRESERVES WORK, NOT AUTHORITY. This checkout starts from `main` plus one non-authoritative `wip(...)` commit that preserves, byte-identically, the candidate of the budget-stopped Commission `wfc-fe-003` (branch `wfc/wfc-fe-003` at `15036a56`): documents `06-salvage-economics-and-asymmetry.adoc`, `07-delegable-salvage-authority-and-integration.adoc`, `08-claim-ledger-continuation.adoc`, the extended `README.adoc`, and the predecessors' review records `fe2-broad-review.adoc`, `fe2-focused-review.adoc`, `fe3-broad-review.adoc`, `fe3-focused-review.adoc` in `docs/warm_storage/post-beta-planning/beta5-failure-economics`. Ancestry earns no correctness credit. The maintainer released this reduced-scope successor on 2026-12-27 after the predecessor used its budget without a final broad review.

Why reduced: each predecessor broad-review round found two or three new blocking items of one class (a status or behaviour statement, or an absolute, that the cited source does not support in the stated wording), concentrated in the large claim ledger (document 08). The recommendations were not reversed by any round. The predecessors' review records are read-only provenance: read them, do not edit them, and do not treat their resolved findings as a verdict on the current text.

## What to do
1. Implement phase. (a) Documents 06 and 07: keep the design content; check every statement about code, the skill, the manual or backlog records against the repository; rewrite needlessly absolute, negative or completeness statements in the sentence itself (not by a ledger); keep a fact only with its source. (b) Document 08: replace the claim ledger by a gap list with evidence pointers and no *Verified* labels: each row names the statement, the source location and the state "see source; open if ...". Aim for a document a reviewer can check row by row; shorter is better. Keep every row that a recommendation in 06 or 07 depends on. (c) Update `README.adoc` so its rows and status describe 06 to 08 as they now are. If you change nothing in a file, do not name it in a CommitIntent.
2. Broad review: independent review of 06 to 08 and the README change against the repository and documents 01 to 05. Findings are defects: a false or misleading design-relevant claim, an inconsistency between the documents, a render failure. Unneeded absolutes are non-blocking observations. Judge the documents as they are. Write `fe4-broad-review.adoc`.
3. Correct, focused review and renewed broad review as the program requires. If a second blocking review pass reports defects of the same class as the first, the package stops and returns to the maintainer; say so in the handoff instead of iterating.

## Scope and constraints
File-exact scope: documents 06, 07, 08, `README.adoc`, and the review artifacts `fe4-broad-review.adoc` and `fe4-focused-review.adoc`, all in `docs/warm_storage/post-beta-planning/beta5-failure-economics`. Analysis and planning only: no implementation approval, no change to any source file, no weakening of any governance rule. Writing style: avoid unnecessary absolute, negative and completeness claims; state design-relevant facts only with their evidence; where a fact is not evidenced say so plainly. No company-specific content.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Do not run `make` in your sandbox; the evidence commands judge.

## Acceptance

06 and 07 carry no unsupported absolute; 08 is a gap list without *Verified* labels, each row pointing to its source; the README agrees; lint and docs-render pass; independent review accepts.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
