# Git Read MCP Sidecar, S3: WFC integration

Implement slice **S3** of the accepted epic `FTR-WFC-GIT-READ-MCP-SIDECAR`, exactly as specified there. Read first, completely: `docs/backlog/FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` (the S3 slice `[[s3]]`, the invariants GR-*, the capability scope, the non-scope and the decided maintainer decisions), `docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/architecture-and-design.adoc` (the trust model, the Git execution discipline, the revision and path grammars, the tool set and its answers), `.../epic-implementation-plan.adoc` (the test matrix TW-1 to TW-7 and what each shows; S1 and S2 are integrated: read `src/workflow_coordinator/git_read.py` and `git_read_server.py` with their tests as the existing basis), `.../maintainer-decisions.adoc` (decided 2026-12-10, with the precisions) and `.../operator-probe-results.adoc`. The maintainer accepted all of it; **do not re-open or re-design decisions.**

## Deliverable

Exactly the FTR's S3 scope and implementation requirements: the Consumer Config key `git_read` (optional `phases`) with parsing and named refusals, its normalized conditional pin in the execution envelope and its parsing back; `wfc plan` and `wfc run` display per phase; pre-launch refusals (no system `python3` in the view, Git older than 2.45, alternates) **only for a phase where the capability is active**; `_GitReadScope` in the dispatch frame as the outermost adapter wrapper (grant derivation, creation of `git-read.jsonl` and its `start` line, sidecar start with `-B`, `PYTHONDONTWRITEBYTECODE=1` and standard error to `/dev/null`, the single `ready` line, relay file, stop, socket removal, the `stop` line, the outcome diagnostic line, and the start verification of MD-11); the optional endpoint field on both adapters as the only switch for every launch change (Claude: the configuration file in the channel with `"timeout": 20000`, `--mcp-config=<file>`, `--allowedTools=` and the settings allow entries, the MD-10 variant -- `--safe-mode` replaced by `--disable-slash-commands`, the environment `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, both names reserved in `resource_plan.py` -- applied only when the capability is active; Codex: `-c mcp_servers.wfc_git.*` including `required=true` and both timeouts); the four context lines in the Coordinator reconstruction; the archive allow-list entry for `git-read.jsonl`; tests TW-1 to TW-7 under `task-check`; the documentation of AC-S3-8 (Operator Manual including `boundary-no-git` and chapters 9 and 10 and the configuration reference, the Agent Skill's references with the skill word budget and digest tests handled deliberately and **the budget not raised**, the technical model, the release notes, the FTR's S3 implementation entry).

## Hard rules from the decisions and the invariants (do not weaken)

* **Without the declaration nothing changes (GR-13):** write the golden tests that prove byte-identical envelopes, launches and prompts *first*; the existing exact-argv conformance test and launch goldens pass unchanged; endpoint-holding cases are added beside them.
* **MD-10:** the launch-profile variant only when the capability is active; the qualified Claude launch with `--safe-mode` stays the default for every other invocation. Keep *observed properties* and *assumptions* apart in code comments and docs.
* **MD-11:** no stronger guarantee than the client's `tools/list` (`tools_listed` line); a provider exit 0 without it ends the Hop with `git_read_not_initialized` before the trusted commit and evidence; non-zero exit without it takes the unchanged transport-failure path with the diagnostic added. **No new recovery class.**
* **MD-16:** the host prerequisites are prerequisites of the activated capability only, never of WFC in general, and shown as such.
* **MD-3:** `direct` activation is not provided. **MD-13:** no limits configuration. **MD-14:** no Reviewer diff projection. The sidecar is stopped and recorded before the trusted commit and evidence; a path that invokes no provider starts none; the scope reads no pipe of the sidecar after `ready`.
* **No speculative generalization:** no generic sidecar framework, registry or plugin interface (MD-15).
* **Blocking threshold for reviews (decided to end endless edge-case chains; the maintainer's rule is to treat concrete blocking Findings and not to widen the scope for purely hypothetical problems):** a Finding is blocking only if a stated trust property, invariant or acceptance criterion is violated, an envelope, launch or prompt without the declaration changes, a bypass exists, or a test claims what it does not show. An input that is refused without any bypass or wrong behaviour, and an edge case with no realistic route, is *not* blocking: record it as a non-blocking observation and leave it.

## Non-scope (hard)

Everything the FTR lists as S3 non-scope (MD-3, MD-13, MD-14; agent view, launcher, provider port, Hop journal, recovery classes unchanged); any change to commit authority, the Hop lifecycle, the Execution Boundary's existing behaviour, the `CommitIntent` schema or recovery; no integration to `main`, Runtime promotion, push, tag or release. If a blocking problem needs a decision, stop with the options stated rather than deciding.

## Working rules (mechanical)

* **Subject rule: every commit subject you or the reviewers report must carry the Work Item and the Hop as tokens, for example `feat(git-read): WI-GIT-READ-S3-001 H001 wire the Git read capability into WFC` or `docs(review): WI-GIT-READ-S3-001 H002 record the broad review`** (this Run executes under a Runtime that requires it).
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, `.ruff_cache`). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`, and never write into the repository; the Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; no Git write commands.
* **Review rule:** every review Hop writes its durable review artifact and reports it in `commit_intent` whatever the verdict, with a subject in the legacy shape above. The broad review is security-focused: it verifies the trust claims against the code (no program from repository configuration can run, no write, no network, no worktree read, no unconfined path) and traces every `subprocess` use.

## Acceptance

- AC-S3-1 to AC-S3-9 of the FTR hold, shown by tests that run under `task-check`; the capability is declared, planned, pinned, started, verified, stopped, recorded and archived exactly as specified, with every launch, envelope and prompt without the declaration unchanged; the technical model and the FTR are updated; `lint`, `docs-render` and `task-check` pass; both independent reviews accept without open findings.

## Withheld authority

No `direct` activation, limits configuration, change of the agent view, the launcher or its staging, the provider port, the Hop journal or the recovery classes, worktree state or Reviewer diff projection; no decision beyond the maintainer's; no integration to `main`, Runtime promotion, push, tag or release.

## Default escalation

Stop on a genuinely necessary decision outside the accepted plan (state the options), on out-of-scope work (file, reason, intended change), or on a contradiction between sources that cannot be resolved by stating the facts as observed.
