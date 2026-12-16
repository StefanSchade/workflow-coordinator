# Beta 4 release closure: archive inventory and bounded archive plan

`0.1.0b4` was published on 16 December 2026 (tag `v0.1.0b4` on `16c33576`). The release runbook (`docs/developer_guide/ch04_release_management.adoc`, "Archive and history") and the recurring-lifecycle rule (`docs/ai_info/doc_conventions.adoc`, `[[knowledge-lifecycle]]`: "At each release") require, after the tag, listing the sets the release completed and archiving each into `docs/cold_storage/backlog/0.1.0b4/` in bounded steps, one set (or two small sets) per step. The maintainer ordered release-related archiving to be a regular part of release closure (2026-12-16). This Run is the first part of that closure: it produces the inventory and the executable step plan. It moves NO file and changes no existing document except the one backlog segment README named below.

## Read first, completely

`docs/ai_info/doc_conventions.adoc` (`[[knowledge-lifecycle]]`: packages, the archive criterion with its member classification, the recurring lifecycle, link rules), `docs/warm_storage/README.adoc` (the package table), `docs/cold_storage/README.adoc` (release segments, the rule, other segments), the segment READMEs `docs/cold_storage/backlog/0.1.0b3/README.adoc` and the moved-path table style of its entries, the curation target structure and maintainer decisions `docs/warm_storage/post-beta-planning/doc-curation/` (the precedent of steps S01 to S37, their moved-path tables, the link-consumer handling and the lessons recorded there), `docs/backlog/README.adoc` and `docs/backlog/_open.adoc` (statuses), the `0.1.0b4` release notes section, the release record `docs/cold_storage/project_history/0.1.0b4/29-the-release-of-0-1-0b4.adoc` and the Beta 4 readiness summary `docs/warm_storage/post-beta-planning/beta4-readiness/readiness-summary.adoc` (what the release delivered).

## What to produce

1. `docs/warm_storage/post-beta-planning/beta4-archive/archive-plan.adoc`: for EVERY warm package and loose artifact under `docs/warm_storage/` (all eleven workstreams, with the focus on `post-beta-planning/`) the decision `archive in 0.1.0b4`, `stay warm` or `blocked on a maintainer closure statement`, with the controlling record, its status and the positive evidence in the repository (cite file and anchor), the delivering commits or merge and proof that they are contained in the tag `v0.1.0b4` (you may use Git read-only if available; otherwise cite the release chapter and records; label what you could not verify), the classification of members per the criterion, and the reason. Sets that still support active work stay warm: in particular the Knowledge Service package, the Level-1 work-management and orchestration-capability packages, the release-process-simplification package (planning accepted 2026-12-16, implementation pending), the open curation follow-up, and anything whose record is still open. A set whose archiving the conventions subject to a maintainer closure statement that is not recorded is `blocked`; name the statement needed and recommend nothing beyond that. Group the `archive` decisions into bounded steps (one set or two small sets per step) in dependency order; for each step give the file-exact moved-path table (old path, new path), the link consumers on both sides that must be updated in the same step (scope must contain the destination directory and every consumer file; the lesson of the curation steps), the segment README entry to be written, the warm-storage README row to be removed, the backlog/index consequences, the gates the step must keep green (`make lint`, `make docs-render`, `make doc-catalog-check` after `make doc-catalog`), and a proposed `robust@v2` Commission shape (scope list, models, hop estimate). Keep the plan executable: another Operator must be able to run each step from it. Also state the cleanup rule for the Operator's own resources after the closure (own Run worktrees and scratch directories by exact name; never broad globs).
2. `docs/cold_storage/backlog/0.1.0b4/README.adoc`: the segment README for `0.1.0b4`, created empty exactly in the manner of the `0.1.0b3` segment's creation (the release, tag and commit; the rule; "created empty on 2026-12-16"; the structure to expect), because the first archive step otherwise creates it. Link only existing targets. Do not move anything into it.
3. The review artifacts of this Run.

## Rules for your Hops

* Change only the two new files above and your review artifacts. Do not move, rename or edit any other file; the steps run later as separate Commissions.
* Be exact and cite; mark every unverified statement; invent no status or evidence.
* Refer to people by role. Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. `make lint` and `make docs-render` stay green; every link target exists.

## Acceptance

Every warm package and loose artifact is classified with cited evidence; the `archive` decisions are grouped into bounded, ordered, executable steps with file-exact moved-path tables and link-consumer lists; sets that stay warm or are blocked are named with the reason; the segment README exists and is consistent with its siblings; nothing else changed; `make lint` and `make docs-render` pass. The independent review spot-checks the status evidence of every `archive` and `stay warm` decision, the completeness of the inventory against the actual directory tree, and that no step would break a link or archive a set that supports active work.

## Withheld authority

No move or edit outside the named files; no source, script, workflow, skill or `.wfc/` change; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

Record uncertainty as a `blocked` or `stay warm` decision with the missing evidence; stop only if the sources contradict each other so that the inventory cannot be consistent, and say precisely where.
