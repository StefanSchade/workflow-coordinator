# Documentation curation step S11: gather CDX and presentation reviews (warm to warm)

Execute step **S11** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s11`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main d529bf8c (S01 to S10 integrated). Moves (16 delete/add pairs, file names unchanged): the thirteen docs/warm_storage/post-beta-planning/cdx-*.adoc reviews into the NEW directory docs/warm_storage/post-beta-planning/controlled-development-execution/ and the three docs/warm_storage/post-beta-planning/pres-*.adoc reviews (pres-001c-broad-review, pres-002-broad-review, pres-003-presentation-review) into the NEW directory docs/warm_storage/post-beta-planning/presentations/. Inbound references found at the base: docs/cold_storage/project_history/0.1.0b4/23-presentation-infrastructure-and-project-introduction.adoc, docs/presentations/wfc-introduction/wfc-introduction.adoc, docs/presentations/_sources/wfc-introduction/evidence-dossier.adoc (the presentation is outward-facing but not product documentation: change only link targets), and the moved reviews' links to each other. Repair link targets only; text unchanged. Add two package rows (controlled-development-execution/, presentations/) to docs/warm_storage/README.adoc in the table's existing style with a link to each owning record (find the owning FTR in docs/backlog for CDX, and the presentation record that the pres- reviews name); no status, no dates. Do not touch the history chapter text beyond link targets. G4 baseline: 83 unresolved links, none new.


## Performing the moves (a previous attempt failed here)

A previous attempt of this step stopped mechanically: its CommitIntent named the old and new paths of the moves, but the working tree still contained the old files and no new files. Do each move in the working tree with ordinary file tools (create the new file with the identical content, then delete the old file), and check with `git status --short` that every old path is deleted and every new path exists, **before** you write the CommitIntent. The CommitIntent then lists every old path as a deletion and every new path as an addition (16 pairs) plus the modified link consumers.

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
