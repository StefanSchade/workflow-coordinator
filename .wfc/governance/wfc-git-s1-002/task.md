# Git Read MCP Sidecar, S1: the Git read core (`git_read.py`)

**Successor note (read first).** The first attempt (`WI-GIT-READ-S1-001`) delivered the complete S1 candidate, now committed on your base (head `5c5b556f`): twelve Hops, five independent review passes, three Findings resolved (a first record above the cap, a raw output cut before its first record, truncation marking of `list_tags` and `blame`), the gates `lint`, `docs-render` and `task-check` green on every reviewed state. The Run stopped only because its twelve-Hop budget was exhausted; its last Hop `H012` corrected a late observation of the last review (a `tag:` revision holding a lone UTF-16 surrogate raised instead of being refused, which failed closed because no Git process started) and was not reviewed. Read the review record `git-sidecar-s1-broad-review.adoc` and `git-sidecar-s1-focused-review.adoc` on your base (history; do not edit them: write your own to the durable artifact names below, which are *new files* `git-sidecar-s1b-broad-review.adoc` and `git-sidecar-s1b-focused-review.adoc`).

**Your job:** verify that the `H012` correction is right and tested, verify the whole candidate once against AC-S1-1 to AC-S1-13 and the hard rules, correct only what is *blocking*, and complete. **Blocking threshold (decided for this successor to end an endless edge-case chain; the maintainer's rule is: treat concrete blocking Findings, do not widen the scope for purely hypothetical problems):** a Finding is blocking only if a stated trust property or acceptance criterion is violated, an answer can be wrong or unbounded, a bypass or unconfined path exists, or a test claims what it does not show. An input that is refused or raises *without* any bypass, wrong answer or process start, and an edge case with no realistic route from a Worker, is *not* blocking: record it as a non-blocking observation with its fail-closed reason and leave it. Do not open further truncation or encoding variants beyond what a concrete route demonstrates.


Implement slice **S1** of the accepted epic `FTR-WFC-GIT-READ-MCP-SIDECAR`, exactly as specified there. Read first, completely: `docs/backlog/FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` (the S1 slice `[[s1]]`, the invariants GR-*, the capability scope, the non-scope and the decided maintainer decisions), `docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/architecture-and-design.adoc` (the trust model, the Git execution discipline, the revision and path grammars, the tool set and its answers), `.../epic-implementation-plan.adoc` (the test matrix TU-1, TU-2, TI-1 to TI-10 and what each shows), `.../maintainer-decisions.adoc` (decided 2026-12-10, with the precisions) and `.../operator-probe-results.adoc`. The maintainer accepted all of it; **do not re-open or re-design decisions.**

## Deliverable

* `src/workflow_coordinator/git_read.py` (new): the `GitReadGrant` value; the revision and path grammars; **one** controlled Git execution function (the only `subprocess` use in the module) with the composed environment, the fixed configuration overrides and flags, explicit `--git-dir` and the empty private `--work-tree`, `GIT_INDEX_FILE` naming a non-existent file, the bounds, and the confined `bwrap` view of the Git directories only; the start checks (the `--no-lazy-fetch` check runs the option); the eight tool functions returning data with provenance or a refusal with a stable reason code; all limits as fixed values in **one central, typed definition** (no scattered literals, **no configuration surface**); the serialized answer bounded to 32,000 characters at a record boundary and every refusal message to 4,000 characters.
* `src/workflow_coordinator/execution_boundary.py`: only the public variant of the system-view helper, with byte-identical output for the agent view (golden test).
* Tests: unit tests (TU-1, TU-2) and integration tests (TI-1 to TI-10) with real temporary repositories, the real Git and real `bwrap`, including a linked worktree, a `sha256` repository, a partial clone and the hostile-configuration, stale-stat, symlink and bounds cases of the matrix; one test per tool for functional equality with the host's `git` (AC-S1-13); the architecture or package-boundary tests that must learn about the new module.
* Documentation: the technical model's mechanism section for the Git read core, and the FTR's S1 implementation entry (status of the slice; nothing beyond S1).

## Hard rules from the decisions (do not weaken)

* **Fail closed (MD-9):** no unconfined fallback of any kind. If the confined Git view cannot be provided, the call is refused by name and no Git process runs outside it.
* **MD-5:** the authorized history is everything reachable from the Hop's base commit; no other reference, no parallel line, no `WORKTREE` endpoint, no worktree or index read (no `status`).
* **MD-8:** exactly the eight designed tools; no more.
* **MD-13:** fixed, central, typed limits, easy to change internally; no consumer configuration.
* **No speculative generalization:** no generic sidecar framework, no abstraction for future sidecars, nothing for MCP, sockets, the call log, configuration, the envelope, adapters, operator wiring or prompts (those are S2 and S3).

## Non-scope (hard)

Everything the FTR lists as S1 non-scope; any change to commit authority, the Hop lifecycle, the Execution Boundary's existing behaviour, the `CommitIntent` schema or recovery; no integration to `main`, Runtime promotion, push, tag or release. If a blocking problem needs a decision, stop with the options stated rather than deciding.

## Working rules (mechanical)

* **Subject rule: every commit subject you or the reviewers report must carry the Work Item and the Hop as tokens, for example `feat(git-read): WI-GIT-READ-S1-002 H001 add the Git read core` or `docs(review): WI-GIT-READ-S1-002 H002 record the broad review`** (this Run executes under a Runtime that requires it).
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, `.ruff_cache`). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`, and never write into the repository; the Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; no Git write commands.
* **Review rule:** every review Hop writes its durable review artifact and reports it in `commit_intent` whatever the verdict, with a subject in the legacy shape above. The broad review is security-focused: it verifies the trust claims against the code (no program from repository configuration can run, no write, no network, no worktree read, no unconfined path) and traces every `subprocess` use.

## Acceptance

- AC-S1-1 to AC-S1-13 of the FTR hold, shown by tests that run under `task-check`; the module has one execution path and no unconfined fallback; limits are central and typed; the agent view's `bwrap` vector is unchanged; the technical model and the FTR are updated; `lint`, `docs-render` and `task-check` pass; both independent reviews accept without open findings.

## Withheld authority

No MCP, socket, call log, configuration, envelope, adapter, operator or prompt change (S2, S3); no decision beyond the maintainer's; no integration to `main`, Runtime promotion, push, tag or release.

## Default escalation

Stop on a genuinely necessary decision outside the accepted plan (state the options), on out-of-scope work (file, reason, intended change), or on a contradiction between sources that cannot be resolved by stating the facts as observed.
