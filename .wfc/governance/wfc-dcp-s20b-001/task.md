# Documentation curation step S20: lists B6 and B4: P1 plan, roadmap brief, ADR and hardening

Execute step **S20** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s20`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 530f3300 (S01 to S19 integrated). (1) COVERAGE FIRST (B6, MD-05): check every matrix row of docs/backlog/postbeta_plan_p1_adr_and_hardening.adoc that was NOT delivered (at least census rows 42 and 73; read the plan, the delivery records in _open.adoc and Git) for an owning open backlog record. A requirement without an owner is carried into an existing open record where one fits; where none fits, create ONE collector record docs/backlog/FTR-WFC-P1-RESIDUAL-REQUIREMENTS.adoc (open, proposed, no authorization; one section per residual requirement with its origin row) and link it both ways with the plan; if everything is covered, create nothing and say so with the evidence per row. (2) THEN MOVE (B4 and B6; the roadmap brief UNCHANGED apart from link targets, as a historical planning artifact, together with the P1 plan): the ten files named in the scope (docs/backlog/postbeta_plan_p1_adr_and_hardening.adoc, docs/backlog/ROADMAP-POST-BETA-TO-RELEASE-BRIEF.adoc and the eight warm post-beta-planning reviews wfc_postbeta_adr_workflow_generality_{broad,focused}_review, wfc_postbeta_hardening_{phase_scoped_findings,rename_reconciliation}_broad_review, wfc_postbeta_plan_p1_{broad,focused}_review, wfc_postbeta_plan_p1_final_assurance_{broad_review,verification}) to docs/cold_storage/backlog/pre-0.1.0b1/adr-and-hardening/ (new group with a README; entry in docs/cold_storage/backlog/pre-0.1.0b1/README.adoc is NOT in scope: list it in the handoff for S36). ADR, H1 and H3 shipped in v0.1.0b1: state the tag evidence from Git. Classify each member (MD-04). Repair inbound link targets in the 12 consumers of the scope (catalogue inventory; link targets only; the Technical Model ADR chapter link to the P1 final-assurance verification included). The P3 release-engineering plan stays (S24/S25). G4 baseline: 83 unresolved links, none new.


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
