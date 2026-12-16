# Beta 4 archive step S05: git-read-mcp-sidecar/, part 2: the record

Execute step **ARC4-S05** of the archive plan `docs/warm_storage/post-beta-planning/beta4-archive/archive-plan.adoc` (anchor `#s05`), exactly as the step's entry states it: set, precondition, moved-path table, link consumers, segment entry, warm-README row, gates, size. Read first, completely: the step entry, the plan's "Basis and method" and "Rules for every step" sections (`#common`), `docs/ai_info/doc_conventions.adoc` (`[[knowledge-lifecycle]]`), the segment README `docs/cold_storage/backlog/0.1.0b4/README.adoc` and the `0.1.0b3` segment README as the form precedent, and the curation target structure under `docs/warm_storage/post-beta-planning/doc-curation/` (rules R1 to R9, release assignment). Execution is authorized by the maintainer's standing order of 2026-12-16 (release-related archiving is part of the release order); no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Plan base with S01 to S04 integrated. Precondition: classify the record's deferred capabilities (history search, rename detection, worktree state) and its future use cases: decided deferrals are parked ideas, provenance in cold storage, which a later Commission may reactivate; any one the step finds still relevant is carried first into an open record, linked both ways (docs/backlog/FTR-WFC-GIT-READ-DEFERRED-CAPABILITIES.adoc, new, listed in the backlog index and the overview). Re-compute the link consumers by search over docs/ at this base (the plan lists 46; earlier restarts stopped on consumers outside scope). Segment anchor s05-moved; this step completes the set.

## Performing moves (mandatory method)

Perform every move with ordinary file tools only: create the new file with the identical content (apart from the link-target repairs), then delete the old file with the file tools or `rm`. **Never use `git mv`, `git rm`, `git add` or any other Git command that changes the index**: a staged or pre-existing index state stops the Run mechanically. Check with `git status --short` (working-tree changes only) that every old path is deleted and every new path exists **before** you write the CommitIntent, which lists every old path as a deletion and every new path as an addition. Re-compute the link consumers at this base (grep the maintained documentation for the old paths and their file names); a consumer outside the scope stops the step: list it in the handoff instead of skipping it.

## Scope and boundaries

Change **only** the files listed in the Commission scope. Bodies of moved files change only in link targets the move broke; inbound link targets are repaired with link text and prose unchanged (rule R6); nothing under `.wfc/`, `governance/`, `src/`, `tests/`, `.github/` or `project_memory/` changes. Do not state an acceptance, closure, qualification, promotion or release the maintainer has not stated; the maintainer's statements are cited from the records. If the step's count exceeds its bound, stop and say so.

## Rules for your Hop (mechanical stops)

* Never change directory in a Bash call; use paths from the repository root.
* Leave no untracked or ignored file anywhere. If you run Python, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory in your scratch, use `python3 -B`, and never write into the repository.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.
* Keep `make lint` and `make docs-render` green; follow the repository's header-attribute conventions.

## Acceptance

The step's entry is carried out completely and only that; its gates hold; the segment README entry (anchor `s05-moved`) carries the moved-path table and the evidence the entry demands; the handoff lists, for every moved file, the classification and the four-way assessment of rule R4 and every out-of-scope observation. The independent review samples the changes against the entry, the rules and the conventions, including that every moved file's body is unchanged apart from repaired link targets.

## Withheld authority

No change outside the scope; no Runtime, adapter, launch, plan, archive-action or configuration change; no `.wfc/` change; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real content uncertainty is recorded in the handoff and the rest of the step is done; stop only if the records contradict each other so that the step cannot be carried out, and say precisely where.
