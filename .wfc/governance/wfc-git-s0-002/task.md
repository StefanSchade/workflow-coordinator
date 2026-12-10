# Git Read MCP Sidecar, S0: record the maintainer's decisions and bring the plan up to date

**Successor note (read first).** The first attempt (`WI-GIT-READ-S0-001`, Hop H001) produced a complete candidate that is already committed on your base (commit `16036873`; the gates have not run on it). It was stopped only for a mechanical reason: the provider's file operations created Git-ignored state (`.claude/.cc-writes`) in the writable directory grant of the sidecar documents. **Your writable scope is therefore now a list of individual files** (the FTR, `_open.adoc`, the backlog `README.adoc`, the dossier, the design, the plan, the decisions record and the probe record) plus the two review artifacts; you cannot create files anywhere else, and you must not need to. **Your job:** verify the committed candidate against the specification below by careful reading, correct every defect or gap (do not rewrite what is correct), and complete anything missing, so that the gates pass and the independent reviews can accept. Leave no untracked or ignored file.


The maintainer accepted the architecture, the design and the implementation plan of the Git Read MCP Sidecar (`docs/backlog/FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` and `docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/`, read all of it first, including `operator-probe-results.adoc`, which holds OP-6) including the independent reviews, and decided all sixteen maintainer decisions. **This Commission is documentation only: it records the decisions and reconciles the plan documents. No product code, no tests, no `.wfc`.**

## The decisions (maintainer, 2026-12-10; authoritative, do not reinterpret)

MD-1 to MD-13 and MD-15, MD-16: **option (a)**, the plan's recommendation. MD-14: **option (c)** (the Reviewer-prompt diff projection is *not* done now; revisit after the consumer qualification). Precisions:

* **MD-5:** the whole history reachable from the Hop's base commit is authorized. No access to parallel development lines or further references. A merge of `main` into a long-lived feature branch between Runs remains an ordinary operator action, and the history it brings in becomes readable under MD-5 accordingly; no function is to be developed for it.
* **MD-6 / MD-7:** differentiated confidentiality and trust profiles (for example external versus self-hosted models) may become relevant. Such a distinction must later be considered consistently across worktree visibility, Git history, cold storage, prompts and artifact forwarding. Document this as a *future use case*; no implementation in this epic.
* **MD-8:** the eight proposed tools are sufficient for the first scope. Controlled historical debugging (for example `git bisect` with regression tests) may become interesting later; it is a different problem class from the reading sidecar and stays out of scope.
* **MD-9:** isolation per Git call as proposed; the isolation of the whole sidecar (the broad review's RN1) stays a possible later alternative. **No fallback of its own to unisolated Git calls** (fail closed).
* **MD-10:** accepted taking the OP-6 result into account (the narrow replacement variant (a)); the plan documents must be updated accordingly. The differing launch profile applies **only when the capability is active**. Extend the live qualification by the check the reviewer raised (planted settings hooks, review observation RN2 of the final broad review), and keep *observed properties* apart from *further assumptions*.
* **MD-11:** as proposed. No stronger guarantees may be derived from the limited observability of the provider's initialization.
* **MD-13:** fixed limits, defined centrally and typed where possible, easy to change internally; **no consumer configuration interface for now.** The consumer qualification Q-C also records the actual usage and any limits reached.
* **MD-16:** the additional host prerequisites apply **only to the activated Git-read capability**, not to WFC in general.
* **Procedure:** S1 -> S2 -> S3 -> live qualification -> S4, strictly serial, each its own Commission with independent acceptance; `robust@v1`; Opus High for implement, correct and broad review, Sonnet High for the focused review; a purely documentary closing slice may use Sonnet High in all phases; subscription access. No speculative generalization, in particular **no generic sidecar framework**; no scope extension for purely hypothetical problems.

## What to do

1. **Decisions record:** in `maintainer-decisions.adoc` mark the file as *decided on 2026-12-10* (title, maturity, authority, updated line), record for each of MD-1..MD-16 the decided option and the precision above in the entry's own shape (keep the original options, reasoning and fallbacks as history; do not delete them), and fix the sentences that call decisions or OP-6 "open".
2. **The controlling record:** in `FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` set status and next action (accepted by the maintainer on 2026-12-10, implementation starts with S1, nothing integrated into `main`), update the decisions table (`[[decisions]]`) to the decided options, remove the S0 work package's "open probe" wording (OP-6 is recorded in `operator-probe-results.adoc`; S0 is closed by this Commission), and add a section *Future use cases and explicit non-scope* with: differentiated confidentiality and trust profiles (MD-6/MD-7), controlled historical debugging such as `git bisect` (MD-8), whole-sidecar isolation as a later alternative (MD-9), no generic sidecar framework, no Reviewer diff projection now (MD-14 revisit trigger), no consumer limits configuration (MD-13).
3. **OP-6 reconciliation (dossier, design, plan, FTR, decisions):** every statement that treats OP-6 as an open request must state the observed result instead, labelled as operator-reported, one run, outside WFC and any Execution Boundary: under `--restricted` the planted project customizations (`CLAUDE.md`, skills, commands, agents, output styles) were not loaded in any of the three profiles; `--safe-mode` only suppressed the `--mcp-config` servers (and dropped the `statusline-setup` agent); the replacement variant started the server; `--disable-slash-commands` also removed the user-level skills. Say what this means for MD-10 and keep the replacement switches as defence in depth, not as the observed reason. Settle assumption A-3 as far as the observation reaches and keep the rest an explicit assumption. Remove the open-probe-request section as the earlier probe records were handled. Do not edit the earlier review artifacts (`git-sidecar-broad-review.adoc`, `git-sidecar-focused-review.adoc`, `git-sidecar-final-broad-review.adoc`, `git-sidecar-final-focused-review.adoc`): they are history.
4. **Live qualification:** add, in the plan's live qualification (and the FTR's matching section), the settings-hooks check: a project `.claude/settings.json` hook (for example a `SessionStart` hook and a `PreToolUse` hook that each write a marker file outside the prompt) planted in the synthetic consumer repository under the capability's launch profile; the check reports the marker file's presence or absence as an observation and does *not* claim a guarantee beyond it. Add a short list that separates *observed properties* from *assumptions* for the Claude launch profile.
5. **MD-13 and Q-C:** the plan's S1 text states the limits as one central, typed definition (not scattered literals, no configuration surface); the consumer qualification Q-C records per Hop the number and size of calls, the answer sizes and every limit reached, and reports them.
6. **MD-5, MD-9, MD-11, MD-16:** make sure design, plan and FTR agree with the precisions (reachable history only; fail closed without an unisolated fallback; no guarantee beyond what the init observation shows; host prerequisites only for the activated capability, shown where `wfc plan` or the Operator Manual would name them).
7. **Consistency:** the plan's Commission table, the delivery sequence and the bindings match the procedure above; counts, links and IDs resolve; the `_open.adoc` card and the backlog `README.adoc` entry are in step.

## Non-scope (hard)

No product code, tests, scripts or `.wfc`; no new decision beyond the maintainer's; no change to the design or plan beyond what the decisions and OP-6 require; no new implementation strand; no integration to `main`, Runtime promotion, push, tag or release.

## Working rules (mechanical)

* **Subject rule: every commit subject you or the reviewers report must carry the Work Item and the Hop as tokens, for example `docs(git-sidecar): WI-GIT-READ-S0-002 H001 record the decisions` or `docs(review): WI-GIT-READ-S0-002 H002 record the broad review`** (this Run executes under a Runtime that requires it).
* Edit existing files only, plus the two named review artifacts. Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, caches). Never run Python from Bash in a way that could write into the repository (`PYTHONDONTWRITEBYTECODE=1`, `python3 -B`, no pytest); the Coordinator's gates run the real suite. Commit only through the CommitIntent mechanism.
* **Review rule:** every review Hop writes its durable review artifact and reports it in `commit_intent` whatever the verdict, with a subject in the legacy shape above.

## Acceptance

- The decisions and their precisions are recorded exactly as decided; no document treats a decided question or OP-6 as open; observed properties and assumptions are kept apart; the settings-hooks check, the central typed limits, the Q-C usage record and the future-use-case section exist; the plan and the FTR agree with each other and with the decisions; history records are untouched; `lint`, `docs-render` and `task-check` pass; the independent reviews accept without open findings.

## Withheld authority

No product implementation, no decision beyond the maintainer's, no integration to `main`, Runtime promotion, push, tag or release.

## Default escalation

Stop on a contradiction between the decisions and the plan that cannot be resolved by recording the decision as given (state the options), or on out-of-scope work (file, reason, intended change).
