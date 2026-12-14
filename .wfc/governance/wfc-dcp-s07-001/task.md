# Documentation curation step S07: project history: 0.1.0b1 and 0.1.0b2 directories (MD-09)

Execute step **S07** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s07`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main b3edaa82 (S01 to S06 integrated). Moves (16 delete/add pairs): docs/cold_storage/project_history/post-0.1.0b1/01-release-and-consumer-surface.adoc to docs/cold_storage/project_history/0.1.0b1/ and the chapters 02 to 16 to docs/cold_storage/project_history/0.1.0b2/ (file names unchanged). Moved chapters keep their directory depth, so their links to documents outside the history stay valid; repair only (a) links between history chapters that now cross directories, (b) forward links from a moved chapter to chapter 17 or later (point at ../post-0.1.0b1/ until S08), and (c) inbound link targets in the maintained documents of the Commission scope (catalogue query: chapters 17 to 20, the history README, developer guide chapter 3, the Level-1 FTR, the two presentation sources, the readiness summary and the cold backlog segment documents). Update the sixteen include:: lines of the history README (keep the document structure and order; S09 later restructures the headings). Frozen prose and code-span mentions of the old path (docs/reviews, warm review records, plan documents) are NOT edited; they are covered by moved-path rows added to the cold project_history README (a short table; S09 owns its final form). The new directories need no README of their own beyond the table entry. Sampling for the review: five moved chapters against git show BASE:OLD, and render the history assembly. Count about 55 leaves. G4 baseline: 83 unresolved links, none new.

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
