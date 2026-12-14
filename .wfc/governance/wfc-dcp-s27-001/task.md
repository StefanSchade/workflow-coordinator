# Documentation curation step S27: operator efficiency of 0.1.0b2 (part 2 of 2)

Execute step **S27** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s27`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main c15d5340 (S01 to S26 integrated; part 1 created docs/cold_storage/backlog/0.1.0b2/operator-efficiency/ with its README). Move into that group (extend README with a second section; verify the release of each in Git, v0.1.0b2 is 2026-11-30; a member of another release or undecidable goes to the matching segment or release-neutral with the reason, both in scope via docs/cold_storage/backlog/0.1.0b3 and docs/cold_storage/backlog/release-neutral): the four done records BUG-WFC-DOCS-RENDER-GATE-COVERAGE, BUG-WFC-PRELAUNCH-REFUSAL-ERGONOMICS, FTR-WFC-EVIDENCE-COMMAND-SEQUENCE, FTR-WFC-UNUSED-ROLE-DEFAULT-TOLERANCE (census rows 11, 23, 55, 88; statuses reconciled by S02; classify each (MD-04): an open requirement is carried into an existing open record first, named; no new backlog file in scope; if none fits, the record stays in docs/backlog and you say so), the Hop-timeout default review and the three token-usage records (wfc_token_usage_verification.adoc is cited by the API adapter record, which no longer blocks it: repair that link). The ANALYSIS wfc_beta2_operator_efficiency_analysis.adoc and its broad review: classify (MD-04): it is cited by about ten open or active records (incl. the open timeout BUG and the Level-1 concept): it STAYS WARM only if you find it a current binding working basis, otherwise it moves with the set; record the reasoning and, if it stays, name it in the group README as the one member left in warm storage, under its owning record. The friction log stays warm (living record). Repair link targets in the 25 inbound documents of the scope (catalogue inventory, link targets only; docs/developer_guide/ch01_development.adoc and docs/operator_manual/ch04_evidence/01_acceptance.adoc included). About 45 leaves. G4 baseline: 82 unresolved links, none new. Moves: file tools only, no Git index commands.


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
