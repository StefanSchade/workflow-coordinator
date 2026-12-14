# Documentation curation step S28: members held warm only by citation (MD-04)

Execute step **S28** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s28`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main d7ca60be (S01 to S27 integrated). Move (5 pairs, names unchanged): docs/warm_storage/post-beta-planning/wfc_postbeta_b1_commit_intent_record_broad_review.adoc (B1 record review of the CommitIntent enumeration), wfc_postbeta_d3_warm_grouping_broad_review.adoc and wfc_postbeta_d4_root_and_qualification_broad_review.adoc (P2 packages D3 and D4), docs/warm_storage/documentation-and-knowledge/wfc_documentation_curation_c3_001_broad_review.adoc, and docs/warm_storage/operator-manual-consolidation/wfc_operator_manual_self_development_review_001_broad_review_2026-11-11.adoc. Destinations: D3, D4 and B1 into docs/cold_storage/backlog/pre-0.1.0b1/documentation-information-architecture/ beside the P2 plan IF Git shows they belong to v0.1.0b1 (git tag --contains on the delivering commits; v0.1.0b1 2026-11-23, v0.1.0b2 2026-11-30): a member of another release goes to that segment's matching group (scope includes docs/cold_storage/backlog/0.1.0b2 and docs/cold_storage/backlog/0.1.0b3) or to release-neutral, with the reason; C3 beside the C1 to C4 record S04 moved (same group); the operator-manual-consolidation review into docs/cold_storage/backlog/pre-0.1.0b1/operator-manual-consolidation/. G7: confirm each member is provenance/evidence and NOT a working basis. The citing OPEN records (FTR-WFC-COMMIT-INTENT-ENUMERATION, BUG-WFC-EVIDENCE-TIMEOUT-DIAGNOSTICS) keep their requirements text and get repaired link targets only; the group READMEs' sentences saying a member 'stays warm for ...' get a dated note instead of deletion. The warm group docs/warm_storage/operator-manual-consolidation/ then disappears: remove its row from docs/warm_storage/README.adoc (keep the table style). Repair link targets in the nine inbound documents of the scope. About 18 leaves. G4 baseline: 82 unresolved links, none new. Moves: file tools only, no Git index commands.


## Performing moves (mandatory method)

Perform every move with ordinary file tools only: create the new file with the identical content (apart from the link-target repairs), then delete the old file with the file tools or `rm`. **Never use `git mv`, `git rm`, `git add` or any other Git command that changes the index**: a staged or otherwise pre-existing index state stops the Run mechanically. Check with `git status --short` (not staged, only working-tree changes) that every old path is deleted and every new path exists **before** you write the CommitIntent, which lists every old path as a deletion and every new path as an addition.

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
