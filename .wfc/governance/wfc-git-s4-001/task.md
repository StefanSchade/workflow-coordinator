# Git Read MCP Sidecar, S4: documentation close-out of the epic

Close out the epic `FTR-WFC-GIT-READ-MCP-SIDECAR` on the documentation side. **Documentation only: no product code, no tests, no `.wfc`.** Read first, completely: `docs/backlog/FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` (the S4 slice `[[s4]]` and the assumption register), `docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/live-qualification.adoc` and `.../consumer-qualification.adoc` (the operator records of the live qualification L-1 to L-7 and the consumer qualification Q-C; they are *evidence*, edit them only to repair a wrong link, anchor or plain factual slip you can prove), `.../epic-implementation-plan.adoc` and `.../maintainer-decisions.adoc` (decided 2026-12-10), and the implemented code (`src/workflow_coordinator/git_read.py`, `git_read_server.py`, the S3 integration) to check every statement you write against it.

## Deliverable

1. **The record's status and assumptions (AC-S4-3):** in `FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` set the status to *implemented on the epic line `epic/git-read-mcp-sidecar`, live-qualified (L-1 to L-7) and consumer-qualified (Q-C); awaiting the maintainer's acceptance; not integrated into `main`, not promoted, not pushed* (do not write that it is accepted or integrated); mark each assumption of the register as *settled by L / by Q-C / by an earlier operator probe*, or *still an assumption*, naming the evidence (the Run ID or probe number) for each; add the implementation entries of S1 to S3 if missing and a section *Qualification summary* that points to the two operator records with their Runs. Add a short section *Operational friction observed* with **facts only, no remedy and no new work**: the Git-ignored agent state (`.claude/.cc-writes`, `__pycache__`) that stopped runs of this epic (counts from the Evidence), the twelve-Hop budget exhaustion of S1, the two baseline failures of the S3 candidate that the operator repaired (lint F811, one pin test), that Runs execute under the installed Runtime, and that the first live attempts failed for operator set-up reasons (the Codex credential path; a missing consumer test; hook markers in a non-existent directory).
2. **Qualification statements (AC-S4-1, AC-S4-2):** every statement of qualification in the Operator Manual, the technical model, the FTR and the release notes names its evidence (the L or Q-C record, a Run ID or a test ID) and claims nothing beyond L and Q-C. Limits stay stated plainly: L-8 (API billing path) not run; one run per scenario; the Codex display observation of L-4; the stale queued requests after a stall consume call budget (L-5); the settings-hooks observation is an observation without a guarantee; behaviour inside the view of other provider versions is not shown.
3. **Operator Manual (minimum versions):** state, where the host prerequisites of the activated capability are listed, the versions the capability was *observed with* (Claude Code 2.1.322, Codex CLI 0.172.0, Git 2.47.3 on the qualification host, system Python 3 at `/usr/bin/python3`, Git 2.45 or later required) labelled as observed and as prerequisites of the activated capability only (MD-16), not of WFC. Make sure the failure-mode entry `boundary-no-git`, chapter 9's limitation list and chapter 10's `level1-git-history` agree with the implemented behaviour, and that every link and anchor you add or touch resolves.
4. **Release notes and cards:** add the capability to the release notes in their existing style (an unreleased, epic-line entry; do not claim a release, a version or an integration) and bring `docs/backlog/_open.adoc` and the backlog `README.adoc` in step with the status.
5. **Consistency:** the plan, the decisions record, the FTR and the two operator records agree (counts, Run IDs, links); a stale statement you find that contradicts the records is corrected where it is mine to correct, or reported in your result where it is history (do not edit review artifacts).

## Non-scope (hard)

No product code, tests, scripts or `.wfc`; no new decision beyond the maintainer's; no new implementation strand and no remedy for the friction items; no integration to `main`, Runtime promotion, push, tag or release; do not edit the earlier review artifacts or the dossier, design and decisions records beyond a proven link repair.

## Working rules (mechanical)

* **Subject rule: every commit subject you or the reviewers report must carry the Work Item and the Hop as tokens, for example `docs(git-sidecar): WI-GIT-READ-S4-001 H001 close out the epic documentation` or `docs(review): WI-GIT-READ-S4-001 H002 record the broad review`** (this Run executes under a Runtime that requires it).
* **Do not run Python, pytest, ruff or anything that imports repository code at all.** Work by careful reading; the Coordinator's gates (`lint`, `docs-render`, `task-check`) run the real suite and report to you. Leave no untracked or ignored file anywhere. Commit only through the CommitIntent mechanism; no Git write commands.
* **Review rule:** every review Hop writes its durable review artifact and reports it in `commit_intent` whatever the verdict, with a subject in the legacy shape above. **Blocking threshold:** a Finding is blocking only if a statement is false against the code or the records, a qualification claim lacks its evidence or goes beyond it, a limit is softened, a link or anchor is broken, or a decision is misrecorded; wording preferences and hypothetical edge cases are non-blocking observations.

## Acceptance

- AC-S4-1 to AC-S4-3 of the FTR hold; every qualification statement names its evidence and claims nothing beyond L and Q-C; assumptions are marked as L and Q-C settled them; the status says awaiting acceptance and not integrated; the friction facts are recorded without remedy; links and anchors resolve; `lint`, `docs-render` and `task-check` pass; both independent reviews accept without open findings.

## Withheld authority

No product implementation, no decision beyond the maintainer's, no integration to `main`, Runtime promotion, push, tag or release.

## Default escalation

Stop on a contradiction between the records and the code that cannot be resolved by stating the facts as observed (state the options), or on out-of-scope work (file, reason, intended change).
