# Documentation curation step S30: evidence recovery of 0.1.0b3, part 2: decisions, records, post-mortems

Execute step **S30** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s30`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 58df135b (S01 to S29b integrated; the 26 reviews are in docs/cold_storage/backlog/0.1.0b3/evidence-recovery/{evidence-recovery-v2,provider-executable-b,provider-boundary-reviews}/ with a group README). THIS step moves the remaining 14 members named in the Commission scope: the evidence-recovery-v2 README, decisions, both post-mortems (engineering-post-mortem, -addendum), feature-requalification-fable, implementation-status, persistence-checkpoint and the r2, r3, s3, s4 implementation records, the provider-executable-b README, and the two wfc-evidence-reducer plans (.md) from docs/warm_storage/post-beta-planning/ into the same group: evidence-recovery-v2/ and provider-executable-b/ members into the matching sub-directories, the two reducer plans into a new sub-directory reducer-plans/. Names unchanged. Complete the group README (all members classified MD-04: nothing here is a current binding working basis unless you find it so: if so, carry its current statements into the owning documentation first and say it). v0.1.0b3 is the release (git tag --contains). consumer-qualification-ce36e4b.adoc STAYS WARM (it qualifies the CDX fix of a BUG that is in no tag yet). Repair link targets in the 24 inbound documents of the scope: the Operator Manual ch04 acceptance page, the Technical Model reduction chapter, the presentation and its dossier, history chapters 20 to 22 and the history README, the Level-1 FTR and warm Level-1 documents, the candidate-preservation investigation and open records, the moved reviews of S29 that link to these members, the warm friction log (link targets only), the warm README rows (remove the rows of the two warm packages evidence-recovery-v2/ and provider-executable-b/ that disappear; keep the table style). Prose mentions in other frozen documents stay. Ten source and test modules cite these paths in comments: untouched (MD-07). About 60 leaves. G4 baseline: 82 unresolved links, none new. Moves: file tools only, no Git index commands.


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
