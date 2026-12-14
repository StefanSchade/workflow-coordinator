# Documentation curation step S15: list B3: FTR-WFC-REFERENCE-MODELS-MODULARIZATION

Execute step **S15** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s15`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 3db2e7ce (S01 to S14 integrated). Before the move, the FTR's status line records the formal product acceptance as THE MAINTAINER'S STATEMENT OF 2026-12-14 (MD-05 list B3: 'Formelle Produktabnahme nachholen und das FTR mit seinen zugehoerigen Reviews unter dem tatsaechlichen Release archivieren'), with a link to the decision record; the Run-level facts (M1 c3d3cbbb, M2 88bc7901, both contained in v0.1.0b1, independent reviews, task-check) stay stated as recorded; nothing else is stated as accepted. Then move the FTR and its four reviews (docs/warm_storage/documentation-and-knowledge/wfc_reference_models_m1_001_broad_review.adoc, _m1_001_focused_review.adoc, _m2_001_broad_review.adoc, _m2_001_focused_review.adoc) to docs/cold_storage/backlog/pre-0.1.0b1/reference-models-modularization/ (new group with a short README and an entry in docs/cold_storage/backlog/pre-0.1.0b1/README.adoc). Classify each member (MD-04); if the FTR still names an open requirement, carry it into an open record first (the FTR's own text says what is implemented). Link repairs (catalogue inventory, link targets only): docs/backlog/FTR-WFC-KNOWLEDGE-CATALOG-PILOT.adoc, FTR-WFC-OPERATIONAL-PROVENANCE-PILOT.adoc, _open.adoc (and its card for this FTR: replace by a dated pointer to the archive), docs/warm_storage/documentation-and-knowledge/wfc_review_finding_dispositions_pilot.adoc, the two warm backlog-cleanup reports; list further prose mentions (postbeta_plan_p1, history chapter 10, warm reviews) in the handoff without editing frozen ones. G4 baseline: 83 unresolved links, none new.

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
