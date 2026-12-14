# Documentation curation step S10: gather small epics (warm to warm)

Execute step **S10** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s10`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 3ea31dec (S01 to S09 integrated). Moves (10 delete/add pairs, file names unchanged): the seven docs/warm_storage/post-beta-planning/git-sidecar-*.adoc reviews into docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/; docs/warm_storage/post-beta-planning/cc-writes-bugfix-broad-review.adoc into docs/warm_storage/post-beta-planning/cc-writes-provider-staging/; the two docs/warm_storage/post-beta-planning/structured-commit-*.adoc reviews (structured-commit-broad-review.adoc, structured-commit-o1-broad-review.adoc) into the NEW directory docs/warm_storage/post-beta-planning/structured-commit-messages/. Inbound references found at the base: docs/backlog/FTR-WFC-GIT-READ-MCP-SIDECAR.adoc (reviews s1b, s2, s3b, s4), docs/backlog/BUG-WFC-AGENT-WRITTEN-IGNORED-STATE.adoc, docs/warm_storage/README.adoc (cc-writes review mention), and the moved reviews' links to each other (git-sidecar-s1b, s1-focused, structured-commit-o1). Repair link targets only; text unchanged. Add the new package row (structured-commit-messages/, with its owning record docs/backlog/FTR-WFC-STRUCTURED-COMMIT-MESSAGES.adoc) to docs/warm_storage/README.adoc following the table's existing style; no status, no dates. The Context Sculpting trial cannot run (boundary bubblewrap is not configured in this repository; a configuration change is the maintainer's): state nothing about a trial. G4 baseline: 83 unresolved links, none new.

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
