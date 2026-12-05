# CONTINUATION: FTR Controlled Development Execution -- resolve the blocking Broad-Review finding F1

The checkout already contains the candidate of a previous Run of this very task (commit 98c1d5d3: docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc, the _open.adoc card, history chapter 22 and the history README paragraph). That Run's independent Broad Review (Opus) judged the candidate and returned ONE blocking Finding (F1) plus non-blocking observations N1-N3, quoted verbatim below; the Run then stopped mechanically only because the reviewer gave no CommitIntent for its review artifact (the review artifact itself is not in the repository; its relevant content is quoted here). Gates (lint, docs-render, task-check) passed for the candidate.

YOUR JOB in this Run: (1) resolve F1 in the FTR with ONE chosen, stated rule, making the example, FR-4, the C-5 classification, the 'Relation to the gates' section, H-4, the residual risks, AC-2 and slice S6 consistent with it (the reviewer's options (a), (b) or (c) are suggestions; pick the one best justified by the security invariants and the evidence, and say why; the Cargo/vendored-source CB-08 case must close end to end in the example, and a Python (pytest) case must be consistent with it); (2) address N1 (extend I-2's overlap list and the S6 validation list); (3) keep everything else of the candidate intact unless needed for consistency; do not weaken any security invariant; (4) the Worker may also correct any other defect it finds while re-reading the FTR critically against section 3 (quality bar) of the original task below. Update the project-history chapter 22 only if a statement in it became inaccurate. The Broad and Focused Review of THIS Run are independent and fresh: they write their own durable review artifacts (the paths declared in the Commission) and must each end with the CommitIntent the contract requires.

----- F1 AND OBSERVATIONS OF THE PREVIOUS BROAD REVIEW (verbatim) -----

[[f1]]
=== F1 (blocking) -- FR-4 and C-5 are not met by the target architecture; the flagship Rust example does not close the CB-08 chain

Invariant:: The FTR must solve the actual consumer problem and be internally
consistent (task section 3). It classifies C-5 ("Worker and gate see
different environments") as *missing WFC functionality* and sets FR-4: "the
Worker and the gates resolve against the *same* declared store, so a gate does
not rewrite what the Worker produced". the FTR's "Lockfiles" section then relies on
FR-4 to claim the post-evidence worktree stays clean.

Defect:: The target does not provide what FR-4 needs.
* the FTR's "Relation to the gates" section: gates "keep running on the host ... with the launch
  environment, exactly as today". The consumer's declared `environment`
  reaches agents only; nothing the target defines reaches the gates.
* Only the store *path* is shared (via the hook's launch-environment
  variable). What makes a tool resolve against a store is its *configuration*,
  and that diverges by design. The illustrative config sets the agent's
  `CARGO_HOME` to a fresh, empty `{work}/cargo-home`, while the CB gate's
  `CARGO_HOME` was the operator's prepared vendored-source home (O-7).
  `CB_VENDOR_DIR` is not a variable Cargo reads, and the example has no
  source-replacement configuration. As written, the agent's Cargo has no
  instruction to use the vendored store, so the CB-08 case would not resolve
  offline. Nor would the Worker's `Cargo.lock` be the gate's, because the
  two sides resolve under different configurations.
* H-4 tests whether the *same* source yields the same lockfile. It does not
  name the open question that comes first: how a per-invocation, empty tool
  home gets the store-selecting configuration. The work area has no seeding
  step, and gates do not see the declared variables.
* The residual-risk list mentions toolchain-version divergence only, not
  configuration or environment divergence. C-5 is therefore classified as
  missing functionality and then left unresolved without saying so.

Consequence:: AC-2 and slice S6, the slice that implements the central consumer
case, cannot be derived concretely. A Commission built from the record as it
stands could implement S6 exactly and still reproduce the CB-08b stop.

Feasible correction (documentation only, within the FTR):: Choose and state
one rule, and make the example, FR-4, C-5's classification, the FTR's "Relation to the gates" section,
H-4, the risks and AC-2 consistent with it. For example:
(a) store-selecting configuration lives where both sides read it
identically: in the read-only store itself (for example a prepared tool home
or configuration file inside the declared resource), in the launch
environment the gates already inherit, or in a tracked repository file.
Only output and cache locations point into `{work}`. The example shows the
Cargo case end to end.
(b) Alternatively, the declared environment is also applied to evidence
commands, with `{work}` resolving to a gate-owned fresh area, never an agent
area (I-6). The record would then say what this changes for the gates.
Or (c): C-5 is reclassified as a consumer obligation, with the residual stated
and a qualification check that a Worker-produced lockfile survives the gate
unchanged. No new mechanism beyond what the record already proposes is
required for (a) or (c).

[[observations]]
=== Non-blocking observations

N1 -- I-2's overlap list:: I-2 and the FTR's "Composition" section refuse overlap with
the repository, Run state, channel, credentials and staging root, but do not
name the area roots, the checkout scratch's `tmp/` (the gates' `TMPDIR` and
the Claude scratch root) or the prepared launch-environment file. A resource
declared as the whole checkout scratch directory, a natural mistake since the
venv lives there, would expose gate temporaries and other invocations' areas
read-only. Worth adding to the S6 validation list. This is not a requirement
of this review.
N2 -- untracked checkout-root placeholders:: `.bashrc`, `.gitconfig`, `.idea`,
`.mcp.json`, `.vscode`, `.claude/` and others are untracked in the checkout
and not part of the candidate. They are consistent with friction entry 31,
are not a candidate defect, and are noted only because a post-evidence
cleanliness check may see them.
N3 -- recorded follow-ups:: The bug record's back-link and the technical-model
drift about `WebFetch`/`WebSearch` (confirmed: `claude_adapter.py:53` and
`:260` allow both) are correctly named as out-of-scope follow-ups.


----- ORIGINAL TASK (unchanged, still binding) -----

# FTR: Controlled Development Execution (Beta-4 line, high priority)

Author ONE implementation-ready FTR `docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc` following the conventions of the existing FTR records in docs/backlog (study FTR-WFC-EXECUTION-TRUST-BOUNDARIES.adoc, FTR-WFC-AGENT-PUBLIC-INTERNET-CAPABILITY.adoc, FTR-WFC-ATOMIC-HOP-RECOVERY.adoc and docs/backlog/README.adoc; follow docs/ai_info/doc_conventions.adoc and the documentation rules). Documentation only: no code, test, configuration, runtime or skill change, no implementation of the proposed functionality, no Git-Sidecar work, no fix of the Codex bug, no release activity. The FTR is a PROPOSAL: its integration is not a maintainer approval of its target architecture; the next human stop is the maintainer's review. Write the FTR in English unless the neighbouring FTRs are German (match them).

Beyond the FTR, in scope: register it with HIGH priority in docs/backlog/_open.adoc (priority over the planned Git-Sidecar initiative; keep the existing structure; status "proposed, awaiting maintainer review"), register it where the repository's doc catalogs require (docs/backlog/README.adoc, docs/README.adoc, docs/ai_info/_ai_info.adoc; find out how existing entries are catalogued, change only what is needed so the docs checks and tests stay green), add a short cross-reference to the FTR from the Codex bug entry only if that file is in scope (it is not: instead name the link in the FTR and record in the result that the bug entry should link back), and anchor the initiative in the project history: new chapter docs/cold_storage/project_history/post-0.1.0b1/22-controlled-development-execution.adoc (brief, factual: Beta-3 is released, the Beta-4 line opens with this initiative because production consumer use exposed it, the evidence base, the decision to put it before the Git-Sidecar initiative, the FTR as the deliverable, explicit statement that no architecture decision has been taken) plus the paragraph in docs/cold_storage/project_history/README.adoc. Do not claim any outcome that has not happened.

## 1. Mandate (from the maintainer, condensed faithfully)

Initiative "Controlled Development Execution". Worker and Reviewer must, inside their Provider Boundary, be able to run the build, test, formatting and analysis tools that their development task needs. Functional goal: a Worker performs a regular local development cycle inside ONE Hop -- implement, compile, test, analyse, correct -- and Reviewers can perform their own technical verification. The authoritative Evidence Gates stay independent and under WFC control. It is explicitly NOT the goal to accept Worker-generated test results as trusted Evidence or to replace the independent gates by self-qualification. The goal is to reduce avoidable external correction cycles and raise implementation and review quality.

Architecture and problem analysis to perform (determine from the code what is actually the case; do not assume): analyse the current Provider Boundary implementation and the current possibilities to provide development resources. Cover at least: toolchains and executable development tools; Python virtual environments and comparable environments; dependency caches and vendored dependencies; temporary and writable build directories; the creation of regular, product-owned build artifacts such as lockfiles; environment variables and path resolution; lifetime, isolation and possible reuse of resources; the differing needs of implementation, correction and review Hops; the separation between provider resources and project-specific development resources; possible common mechanisms with the documented Codex provider-state bug (docs/backlog/BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc, whose target direction is a provider-neutral resource declaration). Determine which observed limitations are actually caused by missing WFC functionality and which by configuration, skill content, task wording or model behaviour. Examine whether a bounded extension of existing mechanisms suffices or whether a new architectural abstraction is required. A declarative resource provision is one possible direction, NOT a predetermined decision.

Security and governance requirements (must be preserved, and the FTR must reason about each): no self-widening of access rights by Worker, Reviewer or provider adapter; no implicit release of arbitrary host directories; no uncontrolled network release for dependency resolution; no mixing of provider credentials, development resources and trusted Evidence; no possibility for earlier Worker tests or shared writable state to manipulate the authoritative gate execution; no weakening of the Git, scope or commit authority; preservation of existing isolation, traceability and recovery properties (including the Hop journal and evidence recovery v2). Build and test tools themselves execute potentially untrusted project code: analyse the security implications of USING resources, not only of providing them (e.g. build scripts, procedural macros, conftest/plugins, writes into shared caches, poisoned caches or lockfiles, symlink and path escapes, resource exhaustion, secrets in the environment, network access during builds).

Deliverable content of the FTR (all of it, concretely): evidence-based problem description; functional requirements and explicit non-goals; analysis of the existing architecture state (with file/function references you verified in the repository); evaluation of solution alternatives (include at least: do nothing / skill and task conventions only; bounded extension of existing boundary mounts and environment; declarative resource provision with a trusted policy; a general development-environment platform -- and say why the last is rejected if it is); a reasoned target architecture; security model and invariants; authority and configuration model (who declares, who decides, where it is configured, what a consumer config looks like, schema impact); effects on existing components, adapters (Claude, Codex) and consumer configurations; compatibility and migration requirements (existing Consumer Config schema_version 2, existing Runs and Evidence, no regression for consumers that declare nothing); concrete acceptance criteria; test and qualification strategy covering REAL development flows with at least one Python consumer and one Rust consumer (version/start checks of toolchains are explicitly not sufficient), with both positive functional proofs and negative security tests; a sensible incremental implementation order broken into slices from which implementation Commissions can be derived directly (each slice with scope, acceptance and dependencies); remaining risks; and the maintainer decisions that are actually necessary (decisions only, no padding). Avoid both a point solution only for Cargo or pytest and a speculative universal development platform.

## 2. Evidence you must use (it is provided HERE because Worker and Reviewer cannot read files outside the repository checkout)

Distinguish in the FTR CONFIRMED OBSERVATIONS, RECONSTRUCTED CAUSES and UNCONFIRMED HYPOTHESES. The facts below were reported by operators; where you can verify a claim in the repository (code, docs, run evidence stored in the repository) do so and say which claims you verified; state claims you could not verify as reported. Also read within the repository: docs/backlog/BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc, docs/backlog/FTR-WFC-EXECUTION-TRUST-BOUNDARIES.adoc, docs/backlog/BUG-WFC-PYTEST-TEMP-RESOURCE-EXHAUSTION.adoc, BUG-WFC-NESTED-PREPARE-OFFLINE-BUILD-ISOLATION.adoc, BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE.adoc, docs/warm_storage/post-beta-planning/provider-executable-b/README.adoc, docs/warm_storage/post-beta-planning/consumer-qualification-ce36e4b.adoc, docs/warm_storage/post-beta-planning/evidence-recovery-v2/engineering-post-mortem.adoc and its addendum, docs/warm_storage/post-beta-planning/wfc_level1_operator_friction_log.adoc (search for the repository's own friction log under docs/warm_storage), the operator manual chapters on the Execution Boundary, the technical model chapters on the Execution Boundary and the provider adapters, and the code in src/workflow_coordinator/execution_boundary.py, claude_adapter.py, codex_adapter.py and the Front Door run/plan modules (execution_boundary: _system_view_args, build_argv, the mounts, EXTERNAL_SCRATCH_DESTINATION /tmp/s, readable_host_paths, provider executable grants; adapters: argv, environment handling, TMPDIR/scratch handling; how Coordinator evidence commands are executed and with what environment).

### 2.1 Observations from WFC's own development (reported by the operator; the repository's friction logs and BUG entries are the authoritative record)

- In WFC self-development Runs, Workers and Reviewers could in part not run pytest inside their Hops (see the pytest/temp BUG entry and the friction logs; check what is really recorded).
- The ascii-engine Rust consumer reported that Reviewers could not run Cargo (see 2.3).

### 2.2 Code Breaker consumer (Rust; Run series 2026-12-05, WFC 0.1.0b3, all roles Claude Sonnet) -- operator log, verbatim

# Code Breaker full run, Sonnet everywhere, WFC 0.1.0b3 - running log
- CB-06 RUN-accf501e2d2540e38508a68bcaf24bac: completed, 7 hops (H001 worker, H002 broad changes_required, H003 fix fmt, H004 focused, H005 fix clippy type_complexity, H006 focused accept, H007 broad accept). Sonnet worker did not run fmt/clippy before hand-off -> two repair cycles. No operator intervention. Broad review forced to sonnet via --execution-override broad_review.model=sonnet.
- CB-07 RUN-9f1d341ef3c74e499cb479838056c93b: completed (end head 1093f466); hop list in git log. First wait-monitor fired early because the checkout did not exist yet (operator script bug, fixed).
- CB-08 RUN-c7549c22bbda4c32bf0cc6160aac3343: awaiting_human after H001 (stop mechanical_preemption:human_authority:prerequisite). Worker escalated the MD-02 prerequisite (crossterm offline): the vendored crates/CARGO_HOME I prepared in the scratch dir are invisible in the provider sandbox, since /tmp/s is a fresh per-invocation external scratch and run offers no CLI to declare extra read-only mounts. Run is terminal (resume has no answer channel; this stop class refuses). Finding: operator cannot provision offline dependencies to the Worker under the 0.1.0b3 boundary (same family as the Codex provider-state bug: no resource declaration interface). Workaround: new Run cb08b with task text telling the worker the prerequisite is gate-side only; gates build crossterm with CARGO_HOME from the launching environment.
- CB-08b RUN-3da95b44b2cb4f35b5c69d1ad0447ea0: awaiting_human after 2 hops: mechanical stop 'post-evidence worktree is not clean' because the Worker could not produce Cargo.lock (no crossterm in sandbox) and the gate's offline cargo rewrote it; plus real clippy::collapsible_if failure. The Sonnet broad reviewer accepted the code without compiling (cannot see crossterm either). Terminal. Next: cb08c based on the cb08b branch, with Cargo.lock supplied verbatim in the task.
- CB-08c: refused before launch (nothing ran): baseline probe fails because the base-ref (cb08b branch) fails the clippy gate and the dirty Cargo.lock; WFC requires a gate-clean base. Checkout spent. -> cb08d fresh from main.
- CB-08d RUN-eb93ebfd0e724c9e8fd6e00654ce3980: completed (end de06a142). Lock supplied verbatim in task, worker wrote crossterm backend blind.
- CB-09 RUN-06cd73e65ad64a3b8a4cc5db229d6dab: completed (end b383e3ea), see git log for hops.
- MV-01..06 executed by the operator (me) in tmux 3.5a on the built main binary, all pass; one false alarm because the maintainer's ~/.tmux.conf sets alternate-screen off (confirmed with -f /dev/null).
- CB-10 RUN-14a8963f84134bbeb6b000119bdc62e2: completed (end cf8004e2). Plan complete CB-01..CB-10.

Additional confirmed observations from the Code Breaker series, same session:
- Gates (Coordinator) ran cargo with CARGO_HOME taken from the launching environment (a vendored-source Cargo home prepared by the operator under the checkout scratch directory). The Worker sandbox set CARGO_HOME=/tmp/s/cargo-home by task instruction; /tmp/s is a fresh per-invocation external scratch directory (EXTERNAL_SCRATCH_DESTINATION in execution_boundary.py; real source: claude_adapter `_external_scratch_dir`), so operator-prepared files were not visible there. The only readable host paths in the Worker sandbox are /usr (read-only), the repository checkout (read-only except the staged writable grants), declared mounts and the provider channel.
- `wfc run` in 0.1.0b3 has no command-line option to declare additional mounts or readable host paths for the provider sandbox (verify in the code: Front Door run options versus ExecutionBoundary.mounts / readable_host_paths).
- The Worker could not compile any crate that depends on crossterm, could not create Cargo.lock, and wrote code against the library API blind. Run cb08b stopped mechanically because the Coordinator gate's offline cargo then rewrote Cargo.lock ("post-evidence worktree is not clean"); a continuation Run was refused because the Baseline probe requires a gate-clean base. The operator workaround was to paste the complete Cargo.lock into the task document.
- Quality signal: the Sonnet Broad Reviewer accepted blind-written code (cb08b) that later failed the clippy gate; and CB-06/CB-09 needed two repair cycles each for formatting/lint findings that a Worker able to run `cargo fmt` and `cargo clippy` itself would normally have fixed within H001. CB-07, CB-08d and CB-10 completed in 2 hops after the task text told the Worker to run fmt/clippy/test (for CB-07, where the toolchain worked in the sandbox).
- Where the toolchain was usable (items without third-party dependencies), Workers ran cargo fmt/clippy/test inside the sandbox using CARGO_HOME=/tmp/s/cargo-home, CARGO_TARGET_DIR=/tmp/s/target, CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=/usr/bin/gcc, CARGO_INCREMENTAL=0 given in the task (the Rust toolchain lives under /usr/local/lib/code-breaker-rust-1.100.1, readable via the /usr bind). So the std-only case works with task-supplied environment variables; the dependency case does not.
- The consumer config for the Code Breaker is `.wfc/config.yaml` schema_version 2 with `boundary: bubblewrap`.

### 2.3 ascii-engine consumer (Rust; reported by its operator) -- verbatim log

# WFC 0.1.0b3 consumer friction log: ascii-engine

Location: outside the engine repository (`~/repos/ascii-engine/`, not a Git repo).
Runtime/skill: unchanged published 0.1.0b3 (skill state `current`). Nothing in WFC or its skills was modified.
Structure per entry: **Fact** (observed) / **Suspected cause** (unverified) / **Possible improvement**.
Times are local (CET), 2026-12-05. Append new entries below; do not rewrite old ones.

## Runs and evidence references

| Item | Value |
|---|---|
| Run 1 | `RUN-19add3f6de7f45f59a81b32a3a3f4328` (Commission `foundation-001`, checkout `~/repos/ascii-engine/work-foundation-001`, branch `work/foundation-001`) |
| Run 1 result | `awaiting_human`, stop reason `mechanical_preemption:dirty tracked state; non-ignored untracked state; post-evidence worktree is not clean with resolved submodules; trusted_commit:pre-existing staged state`; 1 of 12 hops; no commit, no evidence, no findings |
| Run 1 Evidence | Evidence repo `~/repos/ascii-engine/wfc-evidence`, commit `81c1eb66b2d4b57d6211e19b4dfec9805a003997`, `archive/unclassified/ascii-engine-run-19add3f6de7f45f59a81b32a3a3f4328` |
| Run 1 preserved candidate | `refs/wfc/preserved/RUN-19add3f6de7f45f59a81b32a3a3f4328/1` (commit `ed391b174d01689989d4d51cd34ac16d5f0d5628`, 11 files, 68114 bytes, quiescence `unattested`) |
| Run 1 Commission commit | `644a1b61869b19ac3719c094bd83fb726bd23f32` (16:58:33) |
| Run 1 envelope / Commission digest | execution envelope `sha256:490dbf93...5869f0`; Commission `sha256:c3039075...00be48` |
| Run 2 | Commission `foundation-002`, checkout `~/repos/ascii-engine/work-foundation-002`, branch `work/foundation-002`; Commission commit `98b9cb2` (17:07:12); Run ID: read from `wfc status` / `run2.log` (see below) |
| Run 2 envelope digest | `sha256:81ec7b0510aded7290261dfe6b93901f3c5dd4051e636be650365447d3bca59c` (matches the authorized `wfc plan`) |
| Scratch artefacts | `~/repos/ascii-engine/wfc-scratch/` (`foundation-task.md`, `plan.sh`, `request.yaml`, `request2.yaml`, `run.log`, `run2.log`) |
| Base commit | `6f53ab06274bc0d633213cab51b57fc73bec7664` |

## F-01: execution overrides given to `plan`/`request` but not to `run`

**Fact**
- Authorized binding: Worker and Broad Review = Opus (`claude-opus-5-5`), Focused Review = Sonnet. Committed `default_execution` is Sonnet.
- I passed `--execution-override implement/correct/broad_review.model=claude-opus-5-5` to `wfc plan` and `wfc request`; the plan showed Opus (envelope `sha256:81ec7b05...`).
- `wfc request` output and `request.yaml` carry no execution binding. I launched `wfc run --request ... --executable ... --yes` without the overrides.
- Run 1 therefore ran with all phases on Sonnet (`wfc status`: all four phases `claude-sonnet-5-5 [config:default_execution]`, envelope `sha256:490dbf93...`). Noticed only after the stop.
- `wfc run --help` accepts `--execution-default` / `--execution-override`.
- The skill (`commission.md`, *Launch readiness* step 2) says to repeat `wfc plan` "with the request inputs and launch overrides" and "match the authorized envelope digest". I did not repeat the plan from the launch checkout with the final `run` argument set, which would have exposed the mismatch.

**Suspected cause (unverified)**
- The execution binding is deliberately separate from the Request ("separate from the Commission; not published"), so the emitted request is silently incomplete for the intended Run. The skill's `wfc run` example (`wfc run --request REQUEST --executable PROVIDER --yes`) shows no overrides, which invites copying that line. Operator error on my side, favoured by this interface shape.

**Possible improvements**
- Skill: in the launch example and in the *Launch readiness* checklist, state explicitly that overrides are not part of the request file and must be repeated on `wfc run`; recommend verifying the envelope digest printed by `run`/`status` against the authorized plan before relying on the Run.
- CLI: `wfc run` could print the effective execution per phase and envelope digest *before* dispatch (or require `--expect-envelope-digest SHA`), or `wfc request` could optionally embed/emit the binding so plan, request and run cannot diverge.
- Recurrence check: pending (see "To verify later").

## F-02: Worker used `git rm`, correct mechanical stop

**Fact**
- Run 1 Worker hop produced a candidate in scope, but the checkout had staged state (`D  docs/README.md` staged, `docs/bootstrap/bootstrap-report.md` deleted unstaged, new directories untracked). Stop reason: `mechanical_preemption: ... trusted_commit:pre-existing staged state`.
- The task document told the Worker "no `git add`/`git commit`/other Git mutation, report a `CommitIntent`" as the skill recommends. The Worker still removed a file in a way that touched the index.
- The scope also required deleting `docs/README.md`, so deletion was a legitimate need; no explicit alternative was given.

**Suspected cause (unverified)**
- Deletion/move is naturally done with `git rm`/`git mv`; whether the prohibition "other Git mutation" was read as covering them is not established. The recorded Worker output was not analysed for this entry.

**Possible improvements**
- Operating contract / skill's commission-authoring rules: an explicit list of forbidden index-touching operations (`git add`, `git rm`, `git mv`, `git restore --staged`, `git stash`, ...) next to the permitted file operations (plain `rm`, `mv`, editor writes; leave the index untouched; deletions are reported through the candidate and `CommitIntent`).
- Mitigation applied in Run 2 (consumer side only): the task text now says to delete/move with plain filesystem operations and leave the index untouched.

## F-03: commissioning latency (observation)

**Fact**
- Run 1 Commission commit 16:58:33; its archive commit 17:06:43 (about 8 min 10 s, one Worker hop on Sonnet, then stop and archive); Run 2 Commission commit 17:07:12. Between the Run 1 Commission commit and the corrected Run 2 start: about 8 min 39 s (about 9 min, as noted by the maintainer). About 29 s of that lies between Run 1's archive and Run 2's Commission commit (new checkout, task edit, plan/request, readiness checks, launch).
- Most of the elapsed time is therefore Run 1's single hop, not preparation of Run 2.

**Suspected cause**
- Not a Level-0 overhead measurement: the figures mix provider time and orchestration. The cost of the model mix-up (F-01) is one wasted Worker hop (about 8 min, 44 input / 65544 output / 1.64 M cache-read tokens, Sonnet).

**Possible improvements**
- Detect envelope mismatch before dispatch (see F-01) to avoid a spent hop; if finer commissioning latency matters, record phase timestamps in the operator summary so provider time and Coordinator overhead can be separated.

## F-04 (positive): mechanical stop detection and recovery by a new Run

**Fact**
- WFC detected the dirty/staged candidate mechanically and stopped with a named reason, preserved the candidate under `refs/wfc/preserved/...`, archived Evidence to the Evidence repository, reported `nothing was pushed` / `task is not complete`, and left no open Finding.
- `wfc status` / `wfc report` gave enough information to diagnose the cause without reading internals.
- I did not use `wfc resume` (it would have kept the pinned Sonnet envelope, contradicting the authorized binding). I prepared a fresh checkout with `wfc prepare-checkout`, repeated plan/request, and launched Run 2 within the already-given delegation (same scope, program, Hop budget 12, models). No human re-ask was needed for scope/budget; the model correction restored the authorized binding.
- Run 1's worktree and archive were kept; nothing of the maintainer's input was touched.

## F-05: other frictions of the bootstrap phase (earlier in the session)

**Fact / Suspected cause / Possible improvement**
- `cargo` not on the default tool PATH: I exported `~/.cargo/bin` in the launch shell instead of writing a hook. Skill already covers PATH diagnosis; a committed hook is the maintainer's decision.
- `wfc plan` argparse rejects `--evidence-argv` values starting with `-` unless written `--evidence-argv=--check`. Skill examples do not mention it. Improvement: note the `=` form in `commission.md`.
- `wfc init` takes `repository_name` from the directory name (`main`) because of the `main/` checkout layout. Improvement: mention `--repository-name`.
- Ambient `PATH` of the tool shell changed during the session and put another project's WFC 0.1.0b1 runtime (inside an unrelated repository's virtualenv) ahead of the installed b3. Evidence: `prepare-checkout` failed with `Consumer Config.schema_version must be 1`, `wfc skill status` reported `stale` / packaged 0.1.0b1. I did not use that runtime; all commands since use an explicit PATH with `~/wfc-consumer-env/0.1.0b3/bin` first. Improvement: the skill's preflight already checks `wfc --version`; a reminder to re-run it whenever the shell environment may have changed, and to record the absolute `wfc` path, would help.
- `robust@v1` requires `--durable-artifact` for `broad_review` and `focused_review` (not mentioned in the quick `wfc plan` example); I placed them under `docs/planning/reviews/` inside the authorized scope. Improvement: show a `robust@v1` example in `commission.md`.
- Governance/guidance paths cannot be in scope; the guidance file under `docs/` forced a list of narrow scope directories instead of `docs` (scope design consequence, noted only).

## To verify later
- Whether F-01 recurs (record per launch: effective-execution lines from `wfc run` output vs authorized plan).
- Whether the Worker in Run 2 stays free of index mutations (F-02 mitigation).
- Run 2 Run ID and Evidence reference: add after completion.

## Run 2 outcome (appended after completion)

**Fact**
- Run 2: `RUN-d16f8444ff6f479e97c7aa20f96e8659`, Commission `foundation-002`, `completed`, 2 of 12 hops (H001 implement, Opus; H002 broad review, Opus, verdict accept, no open Finding). Focused review (Sonnet) and correction did not run.
- Commits on `work/foundation-002`: `6960bad95eb9c48f774cd76084095c27f55fdfda` (H001), `e617a7d614cb8ed2eba62e23f8d081ead69d17c5` (H002).
- All five gates passed in H002 (maintainer-input, adoc, fmt, clippy, test). Evidence: `~/repos/ascii-engine/wfc-evidence/archive/unclassified/ascii-engine-run-d16f8444ff6f479e97c7aa20f96e8659/` (audit.json). Report limit: `preservation_not_recorded`. Review artifact: `docs/planning/reviews/foundation-002-broad-review.md` on the work branch.
- F-01 did not recur (effective execution of `wfc run` matched: Opus for implement/correct/broad_review, Sonnet for focused_review). F-02 did not recur (no index mutation; the plain-filesystem instruction was in the task text).
- Friction: `wfc report --repository .` refused with "ambiguous input: 2 archived Attempts"; the audit.json path had to be passed explicitly because both Runs archive into the same Evidence repository. Possible improvement: `wfc report` could select the Attempt of the current checkout's lifecycle by default.
- The Broad Reviewer could not run `cargo` (sandbox denied, nobody to approve); it relied on the Coordinator's evidence. Observation only.

### 2.4 Codex provider-state bug

Documented in docs/backlog/BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc (read it): the Codex adapter needs a writable provider state directory that the boundary does not provide; maintainer direction: fix after Beta-3 without a Codex-specific workaround, towards a provider-neutral interface through which an adapter declares resource and environment needs, decided and enforced by the trusted infrastructure, never self-granted. Analyse explicitly what the Codex provider state and the development resources have in common (resource classes, lifetimes, writable-per-invocation versus read-only shared, who decides) and what must stay separate (credentials, trusted evidence); recommend whether the two share one mechanism or only one vocabulary, and how the slices should be ordered relative to the Codex fix.

## 3. Quality bar, Reviewer focus

The Broad Review must check that the FTR: solves the actual consumer problem (not only the symptoms Cargo and pytest); builds on the existing WFC architecture (reuses mounts, scratch, provider channel, policy where possible); preserves every security invariant above and names the residual risks honestly; generalizes appropriately without a speculative platform; is concrete enough to derive implementation Commissions directly (slices with scope and acceptance); avoids unnecessary architectural complexity; and keeps confirmed observation, reconstructed cause and hypothesis separated. The Focused Review checks structure, convention conformity, internal consistency, verifiable references (every code reference exists), catalog registration and the documentation gates. Reviewers write only their designated durable artifacts.

## Acceptance

- The FTR exists, is complete per section 1, evidence-based per section 2, honest about verification state; the backlog overview carries it with high priority; catalogs are consistent; the project-history chapter 22 and README paragraph exist; lint, docs-render and the test suite pass; no file outside the declared scope changed; no implementation.

## Withheld authority

No code, test, configuration, runtime or skill change; no push, tag or release; no Git mutation by an agent (provide a CommitIntent with the WorkItem and Hop IDs).

## Default escalation

Stop on genuinely necessary out-of-scope work.
