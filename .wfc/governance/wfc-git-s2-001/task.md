# Git Read MCP Sidecar, S2: the sidecar process and MCP transport (`git_read_server.py`)

Implement slice **S2** of the accepted epic `FTR-WFC-GIT-READ-MCP-SIDECAR`, exactly as specified there. Read first, completely: `docs/backlog/FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` (the S2 slice `[[s2]]`, the invariants GR-*, the capability scope, the non-scope and the decided maintainer decisions), `docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/architecture-and-design.adoc` (the trust model, the Git execution discipline, the revision and path grammars, the tool set and its answers), `.../epic-implementation-plan.adoc` (the test matrix TP-1 to TP-6 and what each shows; S2 is integrated: read `src/workflow_coordinator/git_read.py` and its tests as the existing basis), `.../maintainer-decisions.adoc` (decided 2026-12-10, with the precisions) and `.../operator-probe-results.adoc`. The maintainer accepted all of it; **do not re-open or re-design decisions.**

## Deliverable

* `src/workflow_coordinator/git_read_server.py` (new), exactly as the FTR's S2 scope and implementation requirements state: the entry point (grant and call-log path on the first standard-input line, lifeline on standard input, exactly one `ready` line on standard output, then closed); the call-log writer (`connect`, `initialize`, `tools_listed`, `call`, `budget_exhausted`, `exit`, `fatal`, each `call` line written before its answer, opened once `O_WRONLY|O_APPEND|O_NOFOLLOW` without `O_CREAT`); the socket bind relative to the channel (mode `0600`); the MCP subset of the design with bounded framing accepting exactly the protocol versions `2025-06-18` and `2025-11-25`; closed tool schemas without `anthropic/maxResultSizeChars`; the answer and error caps applied to the serialized text; sequential request handling; per-Hop budgets; at most 8 accepted connections; exit within 2 s of lifeline EOF; the relay source as an embedded string constant (Python standard library only) and a function writing it. It uses S2's tool functions and central limits; it does not change `git_read.py` except for a defect you can show.
* Tests TP-1 to TP-6 under `task-check`, including real `bwrap` views built by `execution_boundary.build_argv` with the channel read-only and writable, a fake provider's relay, a channel path over 108 bytes, the call-log bounds and failure behaviour, SIGKILL durability; the package-boundary or architecture tests that must learn about the new module.
* Documentation: the technical model's section for the sidecar process and transport, and the FTR's S2 implementation entry (nothing beyond S2).

## Hard rules from the decisions (do not weaken)

* **Fail closed:** a log write that fails refuses that and every later call (`log_unavailable`); no unconfined or degraded mode.
* The server sends no request to the client; never more than one client at a time; no data beyond the standard library; no import of provider adapters.
* Transport and MCP framing functions free of Git imports, **without any registry, plugin type or generic sidecar framework** (MD-15, no speculative generalization).
* **Blocking threshold for reviews (decided to end endless edge-case chains; the maintainer's rule is to treat concrete blocking Findings and not to widen the scope for purely hypothetical problems):** a Finding is blocking only if a stated trust property or acceptance criterion is violated, an answer or log line can be wrong or unbounded, a bypass exists, or a test claims what it does not show. An input that is refused or dropped *without* any bypass, wrong answer or state change, and an edge case with no realistic route from a provider or Worker, is *not* blocking: record it as a non-blocking observation and leave it.

## Non-scope (hard)

Everything the FTR lists as S2 non-scope; any change to commit authority, the Hop lifecycle, the Execution Boundary's existing behaviour, the `CommitIntent` schema or recovery; no integration to `main`, Runtime promotion, push, tag or release. If a blocking problem needs a decision, stop with the options stated rather than deciding.

## Working rules (mechanical)

* **Subject rule: every commit subject you or the reviewers report must carry the Work Item and the Hop as tokens, for example `feat(git-read): WI-GIT-READ-S2-001 H001 add the sidecar server` or `docs(review): WI-GIT-READ-S2-001 H002 record the broad review`** (this Run executes under a Runtime that requires it).
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, `.ruff_cache`). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`, and never write into the repository; the Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; no Git write commands.
* **Review rule:** every review Hop writes its durable review artifact and reports it in `commit_intent` whatever the verdict, with a subject in the legacy shape above. The broad review is security-focused: it verifies the trust claims against the code (no program from repository configuration can run, no write, no network, no worktree read, no unconfined path) and traces every `subprocess` use.

## Acceptance

- AC-S2-1 to AC-S2-9 of the FTR hold, shown by tests that run under `task-check`; the server serves exactly one client over the socket with bounded framing and an append-only call log written before each answer; the technical model and the FTR are updated; `lint`, `docs-render` and `task-check` pass; both independent reviews accept without open findings.

## Withheld authority

No configuration, envelope, dispatch wiring, creation of the call log, its `start`/`stop` lines, the start verification, adapter, operator or prompt change (S3); no decision beyond the maintainer's; no integration to `main`, Runtime promotion, push, tag or release.

## Default escalation

Stop on a genuinely necessary decision outside the accepted plan (state the options), on out-of-scope work (file, reason, intended change), or on a contradiction between sources that cannot be resolved by stating the facts as observed.
