# Documentation curation step S19: DG-6 follow-up investigation: candidate preservation on abort (MD-14)

Execute step **S19** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s19`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main ed776dfe (S01 to S18b integrated; the Beta-1 epic is archived). INVESTIGATION, not a migration: read access to src/, tests/, scripts/ and every archived record; you write only the report docs/warm_storage/post-beta-planning/candidate-preservation-on-abort/investigation.adoc (new; copy header attributes from a neighbour) and the status of docs/backlog/FTR-WFC-CANDIDATE-PRESERVATION-ON-ABORT.adoc. Question (MD-14 of 2026-12-14, verbatim in maintainer-decisions-2026-12-14.adoc): is the technical requirement 'preserve unadopted agent work when the process is aborted, without adopting it, working tree untouched' fulfilled, replaced or made moot by the evidence recovery of 0.1.0b3 (see docs/warm_storage/post-beta-planning/evidence-recovery-v2/) or other later work, and which case, if any, is still uncovered (engine killed mid-Hop, Coordinator crash, surviving provider process with quiescence unattested, other interruptions, awaiting_human stops)? Method: for each case state the code path and the test that exercises it (file and line, verified at the base; tests may be read, you cannot run them here, say so), what is actually preserved, where (refs/wfc/preserved/..., the archive, the salvage tooling), and what is not. Do not assume fulfilment from BP4b's acceptance or the historical release decision, and do not assume the opposite: every case ends as 'fulfilled by X (evidence)', 'replaced by X', 'moot because Y' or 'uncovered', each marked [P] where verified in the source tree at the base and [A] where it is your judgement; no live experiment. Then, on that basis only, update the FTR record: close it (status line states the evidence and links the report) only if every case is fulfilled, replaced or moot with evidence; modify it to the remaining uncovered cases if some are not; keep it open with the reasons if the evidence does not settle it. The decision to close is covered by MD-14 ('erst auf Grundlage dieser Untersuchung schliessen, modifizieren oder offen halten'). Withheld: any change to source, tests, lifecycle, preservation or recovery; any Run; no implementation proposal beyond naming what an uncovered case would need. G4 baseline: 83 unresolved links, none new.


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
