# Documentation curation step S21: phase-execution bindings and phase-model choice (MD-03)

Execute step **S21** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s21`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main eaa6262a (S01 to S20b integrated). Move (9 pairs): docs/backlog/FTR-WFC-PHASE-EXECUTION-BINDINGS.adoc and the six warm post-beta-planning reviews (wfc_phase_execution_bindings_broad_review, _successor_broad_review, _successor_verification, wfc_recovery_routing_fix_broad_review, _focused_review, _verification) to docs/cold_storage/backlog/0.1.0b2/phase-execution-bindings/ (new group with README; first in v0.1.0b2: commits 1bdc21f4 and 432083b, verified with git tag --contains), and docs/reviews/wfc-phase-model-choice-002-broad.md and -focused.md to docs/cold_storage/backlog/0.1.0b3/phase-model-choice/ (new group with README; verify at the base that the WorkItem shipped in v0.1.0b3 with git; if the evidence does not support v0.1.0b3, stop and say so). The FTR's status was reconciled by S02: do not change its status statements beyond the link targets, but classify it (MD-04): if it still names an open requirement, carry it into an open record first and say which. Add the segment README entries (docs/cold_storage/backlog/0.1.0b2/README.adoc, docs/cold_storage/backlog/0.1.0b3/README.adoc). Repair link targets in the inbound documents of the scope (catalogue inventory: _open.adoc, history chapters 0.1.0b2/02 and 03, 0.1.0b3/19, the history README, the warm README rows, the two warm backlog-cleanup reports). Prose mentions in other frozen documents stay. G4 baseline: 83 unresolved links, none new. Moves: file tools only, no Git index commands.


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
