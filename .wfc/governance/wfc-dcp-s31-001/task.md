# Documentation curation step S31: consumer surface

Execute step **S31** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s31`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main f7a5f6bf (S01 to S30 integrated). (A) ARCHIVE the set consumer-demo-kit-git-identity: docs/backlog/BUG-WFC-CONSUMER-DEMO-KIT-GIT-IDENTITY.adoc (BUG row 9, closed 2026-11-24), docs/backlog/FTR-WFC-DEMO-EVIDENCE-GITIGNORE-DRIFT.adoc (row 52, status reconciled by S02) and their two warm reviews (docs/warm_storage/post-beta-planning/wfc_bug_demo_kit_git_identity_broad_review.adoc, wfc_demo_evidence_gitignore_drift_broad_review.adoc) into docs/cold_storage/backlog/<segment>/consumer-demo-kit-git-identity/ where the segment is the release the evidence gives (0.1.0b2 expected; verify with git tag --contains on the delivering commits; candidates in scope: docs/cold_storage/backlog/0.1.0b2, docs/cold_storage/backlog/0.1.0b3, docs/cold_storage/backlog/release-neutral); classify (MD-04), an open requirement is carried into an open record first (name it; no new backlog file in scope). (B) GATHER into a new WARM package docs/warm_storage/post-beta-planning/consumer-surface/ (move within warm storage, with a README that names the package and links its owning records FTR-WFC-CONSUMER-DEMO-WORKSPACE (row 43) and FTR-WFC-CONSUMER-TUTORIALS (row 44), which stay active in the backlog; no status, no dates) the 13 files in the scope: the a1/a2/a3/c tutorial and demo slice reviews and verifications, wfc_tutorial_reconciliation_report.adoc, wfc_postbeta_consumer_surface_concept.adoc, wfc_consumer_config_compatibility_design_note.adoc. tutorial-qualification/ stays as it is (Beta 4, not released), the Codex consumer qualification record stays. Add the new package row to docs/warm_storage/README.adoc (in scope), segment README entry. Repair link targets in the 18 inbound documents of the scope (catalogue inventory; the two consumer records, the overview, the release notes' 0.1.0b2 section (link targets only), history chapters 0.1.0b1/01, 0.1.0b2/03, 09, 12, 13 and the history README, the clean-up reports, the warm friction log). Operator Manual chapter 9 and the demo kit are NOT edited. About 55 leaves. G4 baseline: 82 unresolved links, none new. G3: the tutorial tests are not run inside the Hop (the Operator runs them after); do not touch the tutorial pages. Moves: file tools only, no Git index commands.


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
