# Documentation curation step S24: release engineering of 0.1.0b1

Execute step **S24** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s24`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main d095ac6d (S01 to S23 integrated). Move (21 pairs, names unchanged): docs/backlog/postbeta_plan_p3_release_engineering.adoc and the 20 warm post-beta-planning records of the P3 plan, its update, E0 (flake, index-copy sites, final), E1 (release contract), E2 (tooling), E3 (pipeline), L1 (lint baseline incl. its record) and Q1P (consumer smoke plan), exactly the files listed in the Commission scope, to docs/cold_storage/backlog/pre-0.1.0b1/release-engineering/ (the group of the 0.1.0b1 release records; extend its README). Release evidence per member from Git (git tag --contains; v0.1.0b1 is baab49ee, 2026-11-23); a member not delivered in v0.1.0b1 goes to the segment of its real release or to release-neutral with the reason (the later release-streamlining set belongs to S25 and is NOT in scope). FIRST classify the external set-up items ES-1 to ES-6 that the overview (_open.adoc) cites (MD-04): where one is an open requirement it is carried into an open backlog record or the Developer Guide's release chapter (docs/developer_guide/ch04_release_management.adoc, in scope) and linked both ways; if the carrier would need a NEW backlog file, name the carrier in the handoff and use the Developer Guide chapter or an existing open record instead. The comment in .github/workflows/release.yml keeps its old path (MD-07). Repair link targets in the ten inbound documents of the scope (catalogue inventory). Group README gets the moved-path rows. G4 baseline: 83 unresolved links, none new. Moves: file tools only, no Git index commands.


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
