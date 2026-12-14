# Documentation curation step S12: list B1: BUG-WFC-CLAUDE-REVIEWER-NEW-ARTIFACT-DIRECTORY

Execute step **S12** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s12`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main b0f1f95b (S01 to S11 integrated). The BUG BUG-WFC-CLAUDE-REVIEWER-NEW-ARTIFACT-DIRECTORY.adoc (status: corrected and qualified 2026-11-30; evidence: Commission wfc-beta2-rad-001, RAD broad review, the Q2 requalification record under docs/warm_storage/post-beta-planning/wfc_q2_requalification_record.adoc) and its three RAD records (docs/warm_storage/post-beta-planning/wfc_beta2_rad_report.adoc, wfc_beta2_rad_broad_review.adoc, wfc_beta2_rad_focused_review.adoc) move to docs/cold_storage/backlog/0.1.0b2/claude-reviewer-new-artifact-directory/ after the follow-up requirement (record permission_denials in Hop diagnostics; it is mentioned at docs/backlog/_open.adoc around line 797) is carried into an open record: check first BUG-WFC-PHASE-COMPLETION-CONTRACT-OPAQUENESS.adoc (open, owns Hop and stop diagnostics) and use it if it fits; otherwise create docs/backlog/FTR-WFC-HOP-PERMISSION-DENIAL-DIAGNOSTICS.adoc; link both ways. The BUG's status line records its closure as the maintainer's decision MD-05 list B1 of 2026-12-14 (link to maintainer-decisions-2026-12-14.adoc), with the evidence you verify in Git and the records (release by git tag --contains). The Q2 requalification record stays warm. The RAD records are provenance (MD-04); the closure does not claim anything beyond the maintainer's statement and the recorded evidence. Inbound link repairs (catalogue inventory): docs/backlog/_open.adoc, docs/backlog/README.adoc if it lists the BUG, docs/warm_storage/README.adoc, the warm friction log wfc_level1_operator_friction_log.adoc and wfc_q2_qualification_record.adoc (link targets only), history chapters 0.1.0b2/14 and 0.1.0b2/15 and the history README (link targets only), docs/cold_storage/backlog/0.1.0b2/README.adoc (entry). G4 baseline: 83 unresolved links, none new. Mention in the handoff that two Level-1 planning documents under level1-work-management/ and the 0.1.0b3 history pack mention the BUG by name in prose (not edited).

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
