# Documentation curation step S02: status-fact reconciliation (MD-06, MD-12)

Execute step **S02** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s02`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main cd8cdc35 (S01 integrated). Rows re-derived at the base: census rows 1, 2, 7, 14, 26, 28, 52, 56, 57, 72 are still stale (their records are in the scope); rows 37 and 45 are already current (WI-RDY-001) and are NOT in the scope; rows 1 and 86 of the backlog README bullets, the overview _open.adoc (release section to 0.1.0b3 released and 0.1.0b4 planned with the Beta 4 programme, four misfiled cards to the implemented section; the Four corrected BUGs card and the Beta-epic closure entry are left to S13), the API adapter record FTR-WFC-ANTHROPIC-API-ADAPTER (link to its orphaned epic-final-report.adoc under anthropic-api-adapter/) and tutorial-qualification-results.adoc (still 'pending integration' though e0b3246a integrated the correction). The release notes headings were corrected by WI-RDY-001: check them, change nothing. Use Git (git log, git tag --contains, git branch --contains) as the evidence for each fact. G4 baseline: 83 unresolved links.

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
