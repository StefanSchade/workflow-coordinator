# Documentation curation step S26: operator efficiency of 0.1.0b2 (part 1 of 2)

Execute step **S26** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s26`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 1224e13f (S01 to S25b integrated). Move (14 pairs, names unchanged): docs/backlog/beta2_operator_efficiency_plan.adoc and the 13 warm post-beta-planning reviews of the O1 to O10 packages (wfc_beta2_o1, o3o2, o4, o5, o6, o7, o8, o9, o10b reviews, exactly the files in the Commission scope) to docs/cold_storage/backlog/0.1.0b2/operator-efficiency/ (new group, README; verify the release in Git: v0.1.0b2 is 2026-11-30). The analysis wfc_beta2_operator_efficiency_analysis.adoc and its broad review are NOT in this step (S27 classifies them). Classify the plan (MD-04): if it still names an open requirement, carry it into an existing open record and name it (no new backlog file in scope). Repair link targets in the 28 inbound documents of the scope (catalogue inventory; link targets only; the open records that cite the plan keep their text; the friction log is a living record: link targets only; docs/operator_manual/ch06_recovery/01_outcomes.adoc link target only). Group README gets the moved-path rows; entry in docs/cold_storage/backlog/0.1.0b2/README.adoc. About 56 leaves plus 28 consumer edits (accepted by the Operator). G4 baseline: 82 unresolved links, none new. Moves: file tools only, no Git index commands.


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
