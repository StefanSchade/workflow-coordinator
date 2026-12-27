# Functional Model evolution, part 2(c): work plan (09) and open decisions (10), governed salvage successor of wfc-fmp-002

SALVAGE PRESERVES WORK, NOT AUTHORITY. This checkout starts from `main` plus one non-authoritative `wip(...)` commit that preserves, byte-identically, documents `09-work-plan.adoc` and `10-open-decisions.adoc` of the preserved candidate of Commission `wfc-fmp-002` (branch `wfc/wfc-fmp-002` at `66042026`). Documents 06 to 08 of part 2 are already on `main` (reviewed). This task is (c) of the maintainer-accepted decomposition: documents 09 and 10 only. Ancestry earns no correctness credit.

## Maintainer decisions that bind this part
* D2 reference models as stated in `06-reference-model-delimitation.adoc` and `07-target-structure.adoc` (read both; apply them, do not redo them).
* HED strategy 1: avoid unnecessary absolute, negative and completeness claims; relativise by rewriting; design-relevant facts stay evidenced; review criteria are not weakened.
* Document 09 is the work plan: work packages with the proposed Commission split (scope, program, review emphasis, expected size, model recommendation per phase), dependencies, integration order, what may run in parallel (test-intensive Commissions run alone; docs-only may run beside), the D4 offline questions as packages, the consumer-qualification package, the deep-topic work as planning/analysis packages only. Document 10 lists the decisions the maintainer must still take, each with options and a recommendation; nothing is pre-decided.

## What to do
1. Implement phase: read the preserved 09 and 10, the part-1 documents, and 06 to 08. Check every claim about the current product, process or repository against the repository; correct or relativise in the sentence itself. Keep sound structure. Update `README.adoc` only with rows or status for 09 and 10 (part 2 complete). If you change nothing in a file, do not name it in a CommitIntent.
2. Broad review: independent review of 09 and 10 and the README change against the repository, documents 01 to 08 and D2. Findings are defects: a false or misleading design-relevant claim, an inconsistency with 06 to 08, a package without scope or dependencies, a render failure. Unneeded absolutes are non-blocking observations. Write `fmp5-broad-review.adoc`.
3. Correct, focused review and renewed broad review as the program requires. A second blocking pass of the same class means the package stops and returns to the maintainer; say so in the handoff.

## Scope and constraints
File-exact scope: `09-work-plan.adoc`, `10-open-decisions.adoc`, `README.adoc` and the two review artifacts `fmp5-broad-review.adoc` and `fmp5-focused-review.adoc` in `docs/warm_storage/post-beta-planning/functional-model-evolution`. Documentation only: no product code, tests, governance files or configuration. No company-specific content.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Do not run `make` in your sandbox; the evidence commands judge.

## Acceptance

09 and 10 meet the descriptions above, each work package is executable (scope, dependencies, evidence needs), open decisions are explicit with options and recommendation, claims about the current product are evidenced or relativised, lint and docs-render pass, independent review accepts.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
