# Documentation curation step S22: documentation sets of 0.1.0b1 and 0.1.0b2

Execute step **S22** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s22`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main ce138c8e (S01 to S21 integrated). The eight files at the base (the plan's DOC-B member does not exist; say so): wfc_postbeta_doca_onboarding_{broad,focused}_review, wfc_postbeta_docc_readme_ftr_broad_review, wfc_postbeta_docd_history_{broad,focused}_review, wfc_postbeta_bl1_backlog_consolidation_broad_review, wfc_backlog_cleanup_a_report, wfc_backlog_cleanup_b_report, all under docs/warm_storage/post-beta-planning/. Move each into the segment of ITS WorkItem's release, verified per member in Git (git log for the delivering commit, git tag --contains; v0.1.0b1 is dated 2026-11-23, v0.1.0b2 2026-11-30; the clean-up tranches A1 and B1 ran from 2026-11-15 to 2026-11-28), as the sets postbeta-documentation/ (DOC-A, DOC-C, DOC-D reviews and the BL1 review if it belongs there) and backlog-cleanup/ (the A and B reports): destination directories under docs/cold_storage/backlog/pre-0.1.0b1/ or docs/cold_storage/backlog/0.1.0b2/ according to the evidence, with a short README per new group and entries in the segment READMEs. If one member's release is not decidable from Git, put it in docs/cold_storage/backlog/release-neutral/ with the reason (scope includes that directory). Classify (MD-04); if a member still names an open requirement not carried elsewhere, carry it into an open record first (then add that record to the handoff; the scope allows no new backlog file, so name the carrier or stop). Repair link targets in the six inbound documents of the scope (catalogue inventory: post-0.1.0b1/README.adoc moved-path index, corrected-bugs README, history chapters 07 and 11, the history README, wfc_beta2_bk_broad_review); also the earlier moved-path rows. G4 baseline: 83 unresolved links, none new. Moves: file tools only, no Git index commands.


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
