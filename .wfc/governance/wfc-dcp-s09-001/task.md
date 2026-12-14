# Documentation curation step S09: history README parts and overviews (MD-09)

Execute step **S09** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s09`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 48f66fba (S01 to S08 integrated; every chapter is now under project_history/0.1.0b1 to 0.1.0b4; the old post-0.1.0b1 directory no longer exists). Release facts to use: tags v0.1.0b1, v0.1.0b2 and v0.1.0b3 exist (verify with git tag and the tag dates); 0.1.0b4 is planned and untagged: mark it planned, state no tag. Chapters per release as the directories now hold them. Follow the entry exactly: one level-2 part heading per release with an overview (period, tag or planned, one line per chapter), chapters one level down with leveloffset=+1 on every include so no chapter file changes, a 'Releases and chapters' table after the introduction, a dated note at the preamble's directory description, the continuation rule of target-structure.adoc#history-continuation, and the history line of the cold README structure block. Do NOT change any chapter file. The broad review renders the full assembly (make docs-render, and the assembled project-history document if the repository builds one) and checks every chapter is included exactly once under its release. G4 baseline: 83 unresolved links, none new.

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
