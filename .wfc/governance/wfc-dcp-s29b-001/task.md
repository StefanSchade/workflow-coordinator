# Documentation curation step S29: evidence recovery of 0.1.0b3, part 1: the reviews

Execute step **S29** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s29`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 6bd8eceb (S01 to S28 integrated). The evidence-recovery set is archived in two Commissions: THIS step moves the 26 REVIEW files named in the Commission scope (the review records under docs/warm_storage/post-beta-planning/evidence-recovery-v2/ -- journal, journal-read, r1, r1-followup, r2, r3, fixes, feature-review-fable -- and provider-executable-b/ -- s1 to s4 reviews, identity and broad/focused 004 -- and the two docs/reviews/wfc-provider-boundary-003-{broad,focused}.md) to docs/cold_storage/backlog/0.1.0b3/evidence-recovery/ keeping the sub-structure: docs/cold_storage/backlog/0.1.0b3/evidence-recovery/evidence-recovery-v2/ and .../provider-executable-b/ for the warm directories' members, .../provider-boundary-reviews/ for the two .md reviews (new group, one README for the group written in this step; the second step S30 completes it). Names unchanged. The epic and the provider line shipped in v0.1.0b3 (verify with git tag --contains on the delivering commits; v0.1.0b3 tag exists); a member that Git shows not in v0.1.0b3 goes to the right segment or release-neutral, with the reason. Current documentation does not cite these reviews; the only inbound documents are history chapter 0.1.0b3/21 and the history README (repair link targets). The non-review members (decisions, post-mortems, implementation records, README, reducer plans) are S30, NOT in this scope and must stay where they are, so links from the moved reviews to them need repairing to their current warm path (they move later). Ten source and test modules cite these paths in comments: untouched (MD-07). Classify every member (MD-04). About 60 leaves. G4 baseline: 82 unresolved links, none new. Moves: file tools only, no Git index commands.


## Performing moves (mandatory method)

Perform every move with ordinary file tools only: create the new file with the identical content (apart from the link-target repairs), then delete the old file with the file tools or `rm`. **Never use `git mv`, `git rm`, `git add` or any other Git command that changes the index**: a staged or otherwise pre-existing index state stops the Run mechanically. Check with `git status --short` (not staged, only working-tree changes) that every old path is deleted and every new path exists **before** you write the CommitIntent, which lists every old path as a deletion and every new path as an addition.

## Lesson of the previous attempt (mandatory)

A previous attempt of this step stopped: the S30 members (decisions, post-mortems, implementation-status, persistence-checkpoint, the r2, r3, s3 and s4 implementation records, README, feature-requalification-fable) link to the reviews that move here, and with them outside the scope the catalogue's unresolved links rose from 82 to 100. Those fourteen warm files are now IN the scope for ONE purpose: repair, in them, the link targets that point to the moved reviews (new relative path, text unchanged). They themselves stay where they are (S30 moves them). Also repair links inside the moved reviews that point to those not-yet-moved siblings.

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
