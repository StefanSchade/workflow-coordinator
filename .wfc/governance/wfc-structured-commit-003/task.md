# Structured commit messages -- successor: review, verify and complete the committed candidate

The first attempt (`WI-STRUCTURED-COMMIT-002`) produced a complete candidate that is already committed on your base (commit `24fe7aed`, H001; the gates `lint`, `docs-render` and `task-check` passed on it). The Run was stopped only for a mechanical reason: its broad reviewer returned `changes_required` but delivered no CommitIntent for the required durable review artifact, so the review text and its findings were lost. **Your job: treat the candidate as the Worker's proposal; verify it against the specification below and the code, correct every defect and gap you find (do not rewrite what is correct), and complete anything missing, so that the gates pass and the independent reviews can accept.**

**Review rule (it exists because of that stop):** every review Hop must write its durable review artifact (the path the Commission names) and report it in `commit_intent` (`paths` = the artifact path, a Conventional-Commit `subject`) whatever the verdict, including `changes_required`; a review without that commit intent is lost and stops the Run.

The specification of the original task follows unchanged.

## Original specification

Design and implement, in this one Commission, the change specified in `docs/backlog/FTR-WFC-STRUCTURED-COMMIT-MESSAGES.adoc` (read it completely first, with `docs/backlog/FTR-WFC-COMMIT-INTENT-BODY.adoc` and `docs/ai_info/git_policy.adoc`). The FTR contains the operator's as-is inventory (verified against the code) and a *proposed* design. Verify the inventory against the code yourself, refine the design where the code demands it, record the result in the FTR (status stays *proposed* until the maintainer accepts), and implement it.

### Goal

Every trusted commit of a regular Hop carries a consistent, Coordinator-generated structure. The agent supplies only semantic text: Conventional-Commit type, optional scope, short description (its existing `CommitIntent.subject`). Process metadata comes from authoritative Coordinator data: Work Item, Hop number, phase and the *requested* route known at commit time. `git log --oneline` must still show Work Item and Hop; machine-readable metadata goes into Git trailers written by the Coordinator.

### Required behaviour (refine, do not weaken)

. *No `CommitIntent` schema change* (`paths` + `subject`; strict result schema and parser unchanged). Existing result contracts, journals and Runs stay valid; no migration.
. A Coordinator function composes the final commit message from the agent's semantic subject and the authoritative data. A subject that already contains both the Work Item and the Hop token (legacy shape) is kept unchanged; otherwise the Coordinator appends the fixed identity suffix `[WORK_ITEM/HOP]` to the subject. Subject validation (Conventional shape, one non-empty line) remains. The composition must leave a clean extension point for the optional body of FTR-WFC-COMMIT-INTENT-BODY without implementing the body.
. Trailers, one block after a blank line, written by the trusted commit path only: `WFC-Work-Item`, `WFC-Hop`, `WFC-Phase`, `WFC-Requested-Route`. `Requested` is the agent's own request at commit time and is named as such. Never write or invent an applied route: it does not exist before the trusted commit, Evidence and routing, and their order must not change. An agent-supplied subject must not be able to forge or inject a trailer (it is one line; verify and test this, including odd characters).
. The same composition serves both trusted commit paths (`trusted_commit`, `trusted_new_path_commit`). `CommitPlan`, the post-commit observation (the observed message must equal the composed one) and `_subject_anomalies` operate on the composed message. Recovery and the Hop Journal behave as before; show by test that a journal with an old-style plan is still read and that no recovery path compares a subject it did not compose.
. Coordinator-originated commits (Commission commit, evidence archive, preservation commit): keep their subjects and the Commission retry adoption by exact subject working. Add a `WFC-Commit-Kind` trailer only where it provably cannot break adoption or any existing test; otherwise leave them unchanged and document why.
. Operator, Commission and integration commit conventions are *documentation only* (Git policy, operator manual): a distinguishing subject/marker convention, no code creating such commits, no new orchestration mechanism.
. Update the prompt projection or wherever agents are told the subject convention (tell them to omit the identity suffix; legacy subjects stay accepted), the operator manual (commissioning and evidence chapters that cite the subject shape), the Agent Skill wording only if it cites the subject convention (the skill word budget and digest tests stay green; do not raise the budget), and the existing commit-message tests. Add focused tests for composition, legacy subjects, trailer forgery, both commit paths, the plan/observation equality and that existing history-reading code (`git log` parsing in operator/proof harness) still works with trailers.

### Non-scope (hard)

No rewrite or relabelling of existing history; no change of commit authority, the Hop lifecycle, the order trusted commit / Evidence / routing, or the Execution Boundary; no new domain field (no epic identity); no body implementation; no schema or recovery decision beyond what is stated. If you find that the work cannot be done without a substantial schema, compatibility or recovery decision, do not decide it: stop with a finding that states the options so the maintainer can decide.

### Working rules (mechanical; they exist because earlier Runs were stopped by them)

* Leave no untracked or ignored file anywhere in the repository (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, caches). Create new files only in directories that already contain tracked files.
* *Never run Python (`python`, `python3`, `pytest`, `ruff`, or anything importing repository code) from a Bash command in a way that could write into the repository.* Python writes bytecode (`__pycache__`) next to imported sources; the Coordinator treats that as agent-written ignored state and refuses before the gates, discarding the Hop. If you must run Python, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B`, and `-p no:cacheprovider` for pytest. Prefer careful reading; the Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; do not run Git write commands.

### Review expectations

Broad review (Opus): verifies against the code that the as-is claims are true, that no authority, order or recovery behaviour changed, that trailers cannot be forged, that legacy subjects and existing Runs work, and that docs and tests match the implementation. Focused review (Sonnet): the composition function, both commit paths, tests and the documentation edits line by line. Both write their verdict to their durable review artifact.

## Acceptance

- The composition is implemented in the Coordinator for both trusted commit paths with the unchanged `CommitIntent` schema; every Hop commit carries the identity in the subject and the four trailers; legacy subjects pass; trailer forgery is impossible and tested; requested route only; Commission/archive commits and recovery unaffected and shown by tests; operator/integration conventions documented; the FTR records the verified inventory and the final design (status proposed); docs, prompt wording and tests updated; `lint`, `docs-render` and `task-check` pass; both independent reviews accept without open findings.

## Withheld authority

No change of commit authority, the Hop lifecycle or the order of trusted commit, Evidence and routing; no history rewrite; no schema or recovery decision beyond the task; no main integration, Runtime promotion, push, tag or release.

## Default escalation

Stop on a genuinely necessary substantial schema, compatibility or recovery decision (state the options), on out-of-scope work (file, reason, intended change), or on a contradiction between sources that cannot be resolved by stating the facts as observed.
