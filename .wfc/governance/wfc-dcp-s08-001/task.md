# Documentation curation step S08: project history: 0.1.0b3 and 0.1.0b4 directories (MD-09)

Execute step **S08** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s08`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main c5a9b3ba (S01 to S07 integrated; chapters 01 to 16 already under project_history/0.1.0b1 and 0.1.0b2). Moves (12 delete/add pairs): chapters 17 to 22 from docs/cold_storage/project_history/post-0.1.0b1/ to docs/cold_storage/project_history/0.1.0b3/ and chapters 23 to 28 to docs/cold_storage/project_history/0.1.0b4/ (file names unchanged); post-0.1.0b1/ then holds no chapter. Moved chapters keep their directory depth. Repair (a) links between history chapters that cross directories now (also in chapters 01 to 16 that point forward and still use ../post-0.1.0b1/), (b) inbound link targets in the maintained documents of the scope (catalogue query: the Level-1 FTR, chapters 8, 9, 14 and 16, the readiness summary, the friction analysis, the two presentation sources); update the twelve include:: lines of the history README and extend the moved-path table the previous step started there (S09 owns its final form and restructures headings; do not restructure them). Frozen prose and code-span mentions of the old path stay unedited (moved-path table). Chapter 28 is the project's own record of this programme: move it like the others and change nothing in its text beyond link targets. Count about 45 leaves. G4 baseline: 83 unresolved links, none new. The broad review renders the history assembly and samples five moved chapters against git show BASE:OLD.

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
