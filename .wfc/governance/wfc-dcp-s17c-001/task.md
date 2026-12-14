# Documentation curation step S17: Beta-1 epic archive, part 2: warm series 1 of 3 (MD-14, list B5)

Execute step **S17** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s17`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 7443be4c (S01 to S16 integrated). Move the 17 files of series 1 (named in the group README's classification table of step S16 and in this scope) from docs/warm_storage/beta1-productization/ to docs/cold_storage/backlog/pre-0.1.0b1/beta1-productization/ (file names unchanged): all are classified provenance and evidence; the five limitations records' current content is already carried into Developer Guide chapter 2 by S16. Repair link targets in the inbound documents of the scope (catalogue inventory: docs/backlog/BUG-WFC-COMMISSION-RENDER-CHECK-WRITES-BUNDLE.adoc, docs/backlog/FTR-WFC-LIFECYCLE-ROTATION.adoc, the archived beta1_productization.adoc, docs/developer_guide/ch02_code_navigation.adoc: link targets only) and add the moved-path rows of series 1 to the group README docs/cold_storage/backlog/pre-0.1.0b1/beta1-productization/README.adoc (the classification table stays). Moved files change only in link targets that the move or the earlier moves broke. Do NOT touch docs/warm_storage/README.adoc (S18b), the later series, src/ or tests (frozen strings keep their paths, MD-07). G4 baseline: 83 unresolved links, none new. G5: the old and new bodies differ only in link-target lines.


## Performing moves (mandatory method)

Perform every move with ordinary file tools only: create the new file with the identical content (apart from the link-target repairs), then delete the old file with the file tools or `rm`. **Never use `git mv`, `git rm`, `git add` or any other Git command that changes the index**: a staged or otherwise pre-existing index state stops the Run mechanically (a previous attempt of this step stopped that way). Check with `git status --short` (nothing staged, only working-tree changes) that every old path is deleted and every new path exists **before** you write the CommitIntent, which lists every old path as a deletion and every new path as an addition.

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
