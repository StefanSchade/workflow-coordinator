# Documentation curation step S33: Skill package (warm), series 1 of 2

Execute step **S33** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s33`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main e385d2ff (S01 to S32 integrated). Gather (warm to warm, 9 pairs, names unchanged) the nine skill and Level-1 operation files named in the Commission scope (the beta2 SKQ reviews, the Codex Level-1 consumer qualification record, the three Level-1 autonomy records, the agent-skill-distribution review, the first two B1 skill S1 records) into the NEW warm package docs/warm_storage/post-beta-planning/agent-skill-distribution/ with a README that names the package and links its owning records (FTR-WFC-AGENT-SKILL-DISTRIBUTION, FTR-WFC-LEVEL1-OPERATOR-GUIDANCE, which stay active in the backlog); no status, no dates. The package gets its second series in S34 (including three docs/reviews/*.md files and the ska records), so write the README with the owning records and a sentence that further members follow in the next step; do NOT list per-document inventory. The friction log wfc_level1_operator_friction_log.adoc stays where it is (a living record cited by many records), as do skill-curation/ (Beta 4) and tutorial-qualification/. Add the package row to docs/warm_storage/README.adoc (in scope; table style). Repair link targets in the 15 inbound documents of the scope (catalogue inventory; link targets only; the release notes link targets only; history chapters; the archived G0 record; the two warm Execution Boundary records that link them). Links from the moved files to members that move only in S34 must be repaired to their current location. About 40 leaves. G4 baseline: 82 unresolved links, none new. Moves: file tools only, no Git index commands.


## Performing moves (mandatory method)

Perform every move with ordinary file tools only: create the new file with the identical content (apart from the link-target repairs), then delete the old file with the file tools or `rm`. **Never use `git mv`, `git rm`, `git add` or any other Git command that changes the index**: a staged or otherwise pre-existing index state stops the Run mechanically. Check with `git status --short` (not staged, only working-tree changes) that every old path is deleted and every new path exists **before** you write the CommitIntent, which lists every old path as a deletion and every new path as an addition.

## Lesson of the previous attempt (mandatory)

A previous attempt stopped: three files that move only in the next step (wfc_postbeta_b2_skill_s2_broad_review.adoc, wfc_postbeta_b2_skill_s2_focused_review.adoc, wfc_skq_report.adoc) link to members that move here, and with them outside the scope the catalogue's unresolved links rose from 82 to 86. Those three files are now IN the scope for ONE purpose: repair, in them, the link targets that point to the moved members (new relative path, text unchanged). They stay where they are (S34 moves them).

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
