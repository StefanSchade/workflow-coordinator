# Documentation curation step S06: history input packs (MD-03; the Context Sculpting trial falls back to S10)

Execute step **S06** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s06`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main a0f98161 (S01 to S05 integrated). Moves (4 delete/add pairs): docs/warm_storage/post-beta-planning/wfc_project_history_inputs_2026-11-28/ (01_orchestrator_fact_pack.adoc, README.adoc; consumed by WI-WFC-BETA2-HIST2-001, accepted 456baa44, v0.1.0b2) to docs/cold_storage/backlog/0.1.0b2/project-history-maintenance/wfc_project_history_inputs_2026-11-28/ and docs/warm_storage/post-beta-planning/wfc_project_history_inputs_2026-12-01/ (the same two file names; consumed by WI-WFC-POSTB2-HIST3-SUCCESSOR-002, accepted 74346a65, v0.1.0b3) to docs/cold_storage/backlog/0.1.0b3/project-history-maintenance/wfc_project_history_inputs_2026-12-01/ (new group; give it a short README like the one S05 made for the 0.1.0b2 group). Repair the link targets in docs/cold_storage/project_history/README.adoc and docs/cold_storage/project_history/post-0.1.0b1/09-sources-and-recomputation.adoc (the inventory names only these two); add the entries to both segment READMEs and the group README; the warm README docs/warm_storage/README.adoc loses the two package rows (lines about the two packs). Context Sculpting: the plan's trial needs boundary bubblewrap, which the repository configuration does not set; a configuration change is the maintainer's. Therefore this step runs WITHOUT a context_view, as the plan's fallback states; do not mention a trial result. G4 baseline: 83 unresolved links, none new. Verify the release of both sets with git tag --contains on the acceptance commits named.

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
