# Documentation curation step S14: list B2: archive the corrected BUGs

Execute step **S14** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s14`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main e1d845f3 (S01 to S13 integrated). Move to docs/cold_storage/backlog/pre-0.1.0b1/corrected-bugs/ (new group with a README): the four BUG records closed by S13 (BUG-WFC-FINDING-DELTA-COMPATIBILITY-SHIM, BUG-WFC-IMMUTABLE-FINDING-ECHO, BUG-WFC-OPERATOR-DIAGNOSTIC-PROPAGATION, BUG-WFC-EVIDENCE-FAILURE-DIAGNOSTICS; fixes in v0.1.0b1 per the G0 record). Warm artifacts: classify (MD-04) docs/warm_storage/coordinator-mechanics/workflow_coordinator_evidence_failure_diagnostics_2026-11-07_broad_review.adoc (belongs to EVIDENCE-FAILURE-DIAGNOSTICS only: move it into the group if the classification confirms) and docs/warm_storage/coordinator-mechanics/wfc_proof2_bug_lifecycle_broad_review.adoc and wfc_proof2_bug_lifecycle_focused_review.adoc (BP7 proof Run 2 evidence: they belong to the Beta-1 epic's warm group and stay where they are unless the classification finds them to belong only to the four BUGs; say which and why). The reviews already in docs/cold_storage/backlog/history/ stay (MD-13); the group README links them. The G0 record names a residual of EVIDENCE-FAILURE-DIAGNOSTICS (the Evidence repository archive allow-list extension for the new capture, 'a necessary follow-up but explicitly out of scope', other repository): classify it before archiving; if it is an open requirement and no open record covers it, create docs/backlog/FTR-WFC-EVIDENCE-ARCHIVE-ALLOWLIST-FOLLOWUP.adoc (short, open, proposed, no authorization) linked both ways to the archived BUG; if an open record already owns it, link that instead. Inbound link repairs from the catalogue inventory (link targets only): docs/backlog/BUG-WFC-EVIDENCE-TIMEOUT-DIAGNOSTICS.adoc, BUG-WFC-PRELAUNCH-REFUSAL-ERGONOMICS.adoc, _open.adoc, beta1_epic_closure_record.adoc, beta1_execution_plan.adoc, beta1_productization.adoc, docs/cold_storage/backlog/pre-0.1.0b1/README.adoc (entry), docs/cold_storage/backlog/pre-0.1.0b1/simple-v1/workflow_coordinator_simple_v1_implementation_boundary_handoff_2026-10-31.adoc, the two warm backlog-cleanup reports, the two warm test-infrastructure documents, README.adoc of the backlog if it lists them. Remove the 'Four corrected BUGs' card from the active overview ONLY by replacing it with a dated one-line pointer to the G0 record and the archive group (the S13 note already points to the G0 record). Prose mentions of the BUG names in frozen documents are not edited. G4 baseline: 83 unresolved links, none new.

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
