# Documentation curation step S34: Skill package (warm), series 2 of 2; docs/reviews/ dissolved (MD-08)

Execute step **S34** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s34`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 9e590b3d (S01 to S33b integrated; series 1 is in docs/warm_storage/post-beta-planning/agent-skill-distribution/ with its README). Gather (warm to warm, names unchanged) the 14 files named in the Commission scope into the same package: the B1 skill S1 verification? (see scope), the B2 skill S2 reviews, the two Level-1 docb reviews, the Q2 qualification record and requalification record, the skill consolidation inventory, the SKQ report, the two SKA records, and the three docs/reviews/*.md files (wfc-boundaries-skill-a2-001-broad.md, wfc-skill-autonomy-friction-004-broad.md, wfc-skill-autonomy-friction-004-focused.md; these move to docs/warm_storage/post-beta-planning/agent-skill-distribution/ too, content unchanged apart from link targets). docs/reviews/ is then EMPTY and leaves Git (MD-08): state the evidence (git ls-files docs/reviews is empty at the candidate head). Extend the package README (all members now there; no per-document inventory beyond the owning records; no status, no dates). The friction log stays where it is. Repair link targets in the 28 inbound documents of the scope (catalogue inventory; link targets only; the release notes link targets only; the already moved series-1 members that link to these). Update the cold README sentence that says docs/reviews/ receives no new file to state that the directory was dissolved (R8, MD-08) with a pointer to the package, and add moved-path rows for docs/reviews/* where the cold README or the history README keeps a moved-path table (prose and code-span mentions of docs/reviews/ in other frozen documents stay). About 56 leaves. G4 baseline: 82 unresolved links, none new. Moves: file tools only, no Git index commands.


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
