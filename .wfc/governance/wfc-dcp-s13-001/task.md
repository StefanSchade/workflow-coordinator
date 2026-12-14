# Documentation curation step S13: Beta-1 closure records (MD-14; list B2 and B5)

Execute step **S13** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s13`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main 67fdf453 (S01 to S12 integrated). Follow the S13 entry of the plan exactly, with these base facts: the overview's card 'Four corrected BUGs' names BUG-WFC-FINDING-DELTA-COMPATIBILITY-SHIM, BUG-WFC-IMMUTABLE-FINDING-ECHO, BUG-WFC-OPERATOR-DIAGNOSTIC-PROPAGATION and BUG-WFC-EVIDENCE-FAILURE-DIAGNOSTICS (commits fc55bc1 acceptance 3f39e69; ddd93a2 correction 6745daa; 3bdae01 tests c7e8e7c; df51c9f acceptance 4933b9f, all contained in v0.1.0b1 per the findings; re-verify in Git). Establish the real set first from the records and Git: the overview's dated 2026-11-14 census counts 'six' BUGs without names; derive what you can and write the derivation into the G0 record. Only the four records above and BUG-WFC-CLAUDE-ADAPTER-WRITE-PERMISSION-MISMATCH are in the Commission scope: if the established set contains a further BUG, name it in the G0 record and the handoff as 'established but not closed in this step' and do not touch it (a later step handles it); a BUG whose evidence does not cover its original requirement stays open and is named as such. The G0 record is docs/backlog/beta1_epic_closure_record.adoc; the two new requirement records are docs/backlog/FTR-WFC-UNFAMILIAR-USER-TRIAL.adoc and docs/backlog/FTR-WFC-CANDIDATE-PRESERVATION-ON-ABORT.adoc. The decision texts to carry are in maintainer-decisions-2026-12-14.adoc (MD-14 and MD-05 list B2 and B5); the earlier decision preparation reached the same content, but the decision record controls. No published-wheel check may be claimed; no preventive isolation may be claimed; no closure beyond MD-14 and MD-05 B2; the new FTR for candidate preservation states that its fulfilment is not assumed (a later investigation step checks Evidence Recovery and later developments). Closure statements are the maintainer's, recorded with a link to the decision record. G4 baseline: 83 unresolved links, none new.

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
