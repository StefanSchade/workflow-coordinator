# Documentation curation step S04: dissolve post-0.1.0b1: the 0.1.0b1 part

Execute step **S04** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s04`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 0d6ffa47 (S01 to S03 integrated). Moves (12 delete/add pairs): FTR-WFC-DOCUMENTATION-CURATION.adoc and the four documentation-and-knowledge reviews, and the four post-beta-planning reviews (P2 broad and focused, D1, D2), all into docs/cold_storage/backlog/pre-0.1.0b1/documentation-information-architecture/; beta1_bp7_cutover_plan.adoc into pre-0.1.0b1/beta1-productization/ (a new group; create its README); coordinator-mechanics/wfc_hop_ceiling_raise_broad_review.adoc into pre-0.1.0b1/hop-ceiling-and-autonomy-budget/; coordinator-mechanics/wfc_reviewer_prompt_balance_broad_review.adoc into the new pre-0.1.0b1/reviewer-prompt-balance/ (create its README). The destinations are those S03 recorded in pre-0.1.0b1/README.adoc (section s04-destinations). Inbound link inventory (catalogue query --refs-to, 21 source documents, all listed in the Commission scope): repair only the link targets of the moved files in them; frozen historical statements keep their text. Add the moved-path rows to post-0.1.0b1/README.adoc and the entries to the pre-0.1.0b1 segment README and the destination group READMEs. The remaining members of post-0.1.0b1/ (FTR-WFC-RELEASE-CONSUMER-SMOKE-PLACEMENT, the beta2 history reviews and the history input packs) are NOT moved here (S05, S06). Delete/add pairs count about 50 leaves with the 21 modified documents. G4 baseline: 83 unresolved links, none new. Use the moved-path rows for references that are code spans or prose and not link macros.

## Scope and boundaries

Change **only** the files listed in the Commission scope. Moves are delete/add pairs, bodies unchanged apart from link targets the move breaks; nothing is deleted in content; nothing under `.wfc/`, `governance/`, `src/`, `tests/`, `.github/` or `project_memory/`. Do not state an acceptance, closure, qualification, promotion or release the maintainer has not stated; closures the maintainer stated on 2026-12-14 are recorded as the maintainer's statements with a link to the decision record. If a file or link outside the scope must change for the step to be correct, do not touch it: list it in your handoff. If the step's count exceeds its bound, stop and say so.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere. If you run Python, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory in your scratch, use `python3 -B`, and never write into the repository.
* Commit only through the CommitIntent mechanism (moves as delete/add pairs naming both leaves); no Git write commands; no network.
* Keep `make docs-render` and `make lint` green; follow the repository's header-attribute conventions.

## Acceptance

The step's entry is carried out completely and only that; the gates of the entry hold (G1 to G4 and those it names); the handoff lists, for every changed or moved file, the classification and evidence the entry demands and every out-of-scope observation. The independent review samples the changes against the entry, the rules and the decision record.

## Withheld authority

No change outside the scope; no Runtime, adapter, launch, plan, archive or configuration change; no `.wfc/` change; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real content uncertainty is recorded in the handoff and the rest of the step is done; stop only if the records contradict each other so that the step cannot be carried out, and say precisely where.
