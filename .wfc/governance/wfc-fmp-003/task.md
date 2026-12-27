# Functional Model evolution, part 2(a): reference-model delimitation (06) and target structure (07), governed salvage successor of wfc-fmp-002

SALVAGE PRESERVES WORK, NOT AUTHORITY. This checkout starts from `main` plus one non-authoritative `wip(...)` commit that preserves, byte-identically, documents `06-reference-model-delimitation.adoc` and `07-target-structure.adoc` of the preserved candidate of Commission `wfc-fmp-002` (branch `wfc/wfc-fmp-002` at `66042026`). That Commission produced documents 06 to 10 and did not converge; the maintainer decomposed it into (a) documents 06 and 07, (b) a gap list, (c) work plan and open decisions. This task is (a) only. Ancestry earns no correctness credit.

Part 1 of the package (README and documents 01 to 05, `inputs/evidence-source-inventory.adoc`) is the baseline already on `main`; re-verify any claim you rely on.

## Maintainer decisions that bind this part
* D2: the three reference models. Functional Model: the user's view (product goals, problem space, wanted capabilities, requirements, use cases). Semantic Model: the abstract, implementation-independent solution model (abstract algorithms, entities, state transitions, rules, invariants, authority relations). Technical Model: the concrete implementation design of that abstract model.
* Prefer consolidating the existing Functional Model over a second competing representation; keep stable `GOAL-WFC-*` and `UC-*` identifiers; separate time-stable from version-dependent content; no feature list, no marketing.
* D3: external experts are a perspective audience only; distinguish empirically supported findings, plausible hypotheses and open questions; the ASCII-engine consumer is the second consumer and that implies no completed qualification.
* Documentation strategy (HED strategy 1): avoid unnecessary absolute, negative and completeness claims; relativise by rewriting the sentence, not by a ledger; design-relevant facts stay evidenced; no weakening of review criteria.

## What to do
1. Implement phase: read 06 and 07 as they are. Check every statement about the current product, repository or documentation landscape against the repository; correct or relativise false, unsupported or needlessly absolute statements in the text itself. Keep conceptual content that is sound. Update `README.adoc` only with rows or a short status for documents 06 and 07 (and mention that 08 to 10 are still planned); keep part 1 intact. If you change nothing in a file, do not name it in a CommitIntent.
2. Broad review: independent review of documents 06 and 07 (and the README change) against the repository, the part-1 documents and D2. Findings are defects: a false or misleading design-relevant claim, an inconsistency between 06 and 07, a render failure. Unneeded absolutes are non-blocking observations. Judge the documents as they are, not the delta. Write `fmp3-broad-review.adoc`.
3. Correct, focused review and renewed broad review as the program requires. A second blocking review pass of the same class means the package should stop and return to the maintainer; say so in the handoff rather than iterating without bound.

## Scope and constraints
File-exact scope: the two documents, `README.adoc` and the two review artifacts `fmp3-broad-review.adoc` and `fmp3-focused-review.adoc` in `docs/warm_storage/post-beta-planning/functional-model-evolution`. Documentation only: no product code, tests, governance files or configuration. No company-specific content; private evidence only as abstracted statement with pointer.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Do not run `make` in your sandbox; the evidence commands judge.

## Acceptance

06 and 07 state the D2 delimitation, a decision rule an agent can apply, the consolidated target structure and the ADR-home proposal with alternatives and recommendation; claims about the current product are evidenced or relativised; lint and docs-render pass; independent review accepts.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
