# Documentation curation step S05: dissolve post-0.1.0b1: the 0.1.0b2 and neutral part

Execute step **S05** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s05`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 74ac6d92 (S01 to S04 integrated). Moves (7 delete/add pairs): the two history-maintenance reviews wfc_beta2_hist_broad_review.adoc and wfc_beta2_hist_focused_review.adoc and the four files of wfc_project_history_inputs_2026-11-27/ (including its README) from post-0.1.0b1/post-beta-planning/ to docs/cold_storage/backlog/0.1.0b2/project-history-maintenance/ (the pack keeps its own subdirectory name under it), and FTR-WFC-RELEASE-CONSUMER-SMOKE-PLACEMENT.adoc to docs/cold_storage/backlog/release-neutral/release-consumer-smoke-placement/. Release evidence per move: git tag --contains on the delivering commits (state it in the segment README entries; a record that is not delivered or spans releases is neutral and gets no release status). Inbound link inventory (catalogue query --refs-to, 11 source documents besides the segment README, all in the scope; the inventory names current backlog documents, hence robust@v1): repair only link targets of moved files, text unchanged; project-history chapters and README get link-target repairs only (their reorganization is a later step). Finish post-0.1.0b1/README.adoc as the moved-path index of the dissolved segment (tranche text unchanged, a table added). Add entries to the 0.1.0b2 and release-neutral segment READMEs (they exist; the group directories are new). G4 baseline: 83 unresolved links, none new.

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
