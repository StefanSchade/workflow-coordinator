# Documentation curation step S25: release streamlining of 0.1.0b2 (part 1 of 2)

Execute step **S25** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s25`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 495199d3 (S01 to S24 integrated). To keep the step within its bound it is split: THIS step moves the 22 release-streamlining files named in the Commission scope (docs/backlog/beta2_release_streamlining_plan.adoc, the four release FTRs FTR-WFC-RELEASE-CONTRACT-STEADY-STATE, -GATE-AND-DEPENDENCY-AUTOMATION, -PIPELINE-ROBUSTNESS, -PREPARATION, and the 17 warm post-beta-planning records: R-series reviews and verifications, release process comparison, node-pin verification, streamlining planning record and reviews, Beta-2 readiness report, Beta-2 consumer smoke record) to docs/cold_storage/backlog/0.1.0b2/release-streamlining/ (new group, README; verify the release of each member in Git with git tag --contains; v0.1.0b2 is 2026-11-30). The two release-0.1.0b3-* reviews are a later small step (S25b), NOT in this scope. FIRST classify the four release FTRs (MD-04): their status (reconciled by S02 where stale) decides whether each is delivered; if one still names an open requirement not carried elsewhere, carry it into an existing open record and name it (no new backlog file is in scope; if none fits, keep that FTR in docs/backlog and say so, moving the rest). Repair link targets in the 22 inbound documents of the scope (catalogue inventory; link targets only; the Developer Guide release chapter included; .github/dependabot.yml keeps its path, MD-07; the R4 entry in release-neutral gets a link to the plan's new place). Group README gets the moved-path rows; segment README entry in docs/cold_storage/backlog/0.1.0b2/README.adoc. Count about 66 leaves (slightly over the usual bound; accepted by the Operator, do not split further). G4 baseline: 82 unresolved links, none new. Moves: file tools only, no Git index commands.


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
