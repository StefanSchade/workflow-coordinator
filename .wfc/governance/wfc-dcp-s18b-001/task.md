# Documentation curation step S18B: Beta-1 epic archive, part 4: warm series 3 of 3 and the warm README (MD-14, list B5)

Execute step **S18B** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s18b`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 2c80f74b (S01 to S18 integrated). Move the last 17 files of the warm group (series 3 of the group README's classification table) from docs/warm_storage/beta1-productization/ to docs/cold_storage/backlog/pre-0.1.0b1/beta1-productization/ (file names unchanged); the warm group directory is then empty. Repair link targets in the inbound documents of the scope (catalogue inventory, 11 documents including docs/ai_info/_ai_info.adoc, the Beta-1 plan archive copies, docs/functional_model/workflow_program_use_cases.adoc, docs/research/README.adoc and two research concepts, two warm review records, the corrected-bugs README; link targets only). Complete the group README: the moved-path table for series 3 (series 1 and 2 are in it), a short statement that the group is complete and cross-linked with beta1-delivery-chronicle/, and no per-document inventory beyond the classification. In docs/warm_storage/README.adoc remove the row for beta1-productization/ (the group no longer exists in warm storage; its archive location is in the cold README and the group README; keep the table style; no status, no dates). The S16 classification said no member stays warm: if a limitations record in series 3 must stay warm after all, stop and say so. Do NOT touch src/ or tests (frozen strings keep their paths, MD-07). G4 baseline: 83 unresolved links, none new. G5: old and new bodies differ only in link-target lines.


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
