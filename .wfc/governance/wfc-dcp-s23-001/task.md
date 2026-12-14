# Documentation curation step S23: history-maintenance and trailing-newline sets

Execute step **S23** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s23`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main e78887b2 (S01 to S22 integrated). Move (9 pairs): the two WI-WFC-BETA2-HIST2 reviews (docs/warm_storage/post-beta-planning/wfc_beta2_hist2_{broad,focused}_review.adoc) to docs/cold_storage/backlog/0.1.0b2/project-history-maintenance/; the two HIST3 reviews (wfc_postb2_hist3_{broad,focused}_review.adoc) and the two docs/reviews history reviews (wfc-postb2-hist3-successor-002-broad.md, wfc-postb2-hist4-001-broad.md) to docs/cold_storage/backlog/0.1.0b3/project-history-maintenance/; docs/backlog/BUG-WFC-COMMISSION-TASK-RENDER-TRAILING-NEWLINE.adoc (status reconciled by S02; fix c0c99040 should be in v0.1.0b3: verify with git tag --contains) with docs/reviews/wfc-trailing-newline-001-broad.md and -focused.md to docs/cold_storage/backlog/0.1.0b3/commission-task-render-trailing-newline/ (new group with README). Verify each member's release in Git; if the evidence does not support the segment, stop and say so. Do not change the BUG's status statements beyond link targets; classify (MD-04) and carry any open requirement into an open record first if one remains (name it; no new backlog file is in scope). Segment README entries (docs/cold_storage/backlog/0.1.0b2/README.adoc, docs/cold_storage/backlog/0.1.0b3/README.adoc), the group READMEs. Repair link targets in the five inbound documents of the scope (_open.adoc, the clean-up A report in 0.1.0b2/backlog-cleanup, history chapters 0.1.0b2/08, 0.1.0b3/18 and 19). Moved .md reviews change only in link targets. G4 baseline: 83 unresolved links, none new. Moves: file tools only, no Git index commands.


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
