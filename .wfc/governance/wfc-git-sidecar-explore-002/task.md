# Git Read MCP Sidecar -- successor: verify, complete and finalize the committed plan

The first attempt (`WI-GIT-SIDECAR-EXPLORE-001`, four Hops: plan, broad review "changes required", correction, focused review "accept") produced the complete plan that is already committed on your base (the dossier, the architecture and design, the epic implementation plan, the maintainer decisions, the revised `FTR-WFC-GIT-READ-MCP-SIDECAR.adoc`, and the first review artifacts `git-sidecar-broad-review.adoc` and `git-sidecar-focused-review.adoc`). The Run was stopped only for a mechanical reason: Git-ignored agent state (`docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/.claude/.cc-writes`) appeared inside the writable grant, which the Coordinator refuses before the gates. **Your job: (1) verify the committed plan against the code and the specification below and correct every defect or gap; (2) incorporate the operator's second probe series (see below), which answers the open probe requests OP-1 to OP-5 of the dossier and changes plan content; (3) finish so that the gates pass and an independent final review can accept the whole.** Do not rewrite what is correct; keep the first review artifacts as history (do not edit them) and write the new reviews to the new durable artifact files `git-sidecar-final-broad-review.adoc` and `git-sidecar-final-focused-review.adoc`.

## The second probe series (Operator-reported; read `operator-probe-results.adoc` completely)

The operator ran OP-1 to OP-5 (free, subscription only). Findings that change the plan: (a) **`--safe-mode`, which the qualified Claude launch profile passes, disables `--mcp-config` servers entirely** (empty `mcp_servers`, no `initialize`), while the same invocation without it works; so a Claude Hop cannot use the sidecar under the present profile: this turns decision MD-10 from a risk into a required launch-profile decision with a recorded alternative, and the plan must say what else `--safe-mode` is relied on for in the adapter and how the slices handle its removal for sidecar Hops only; (b) Claude's own command sandbox does not confine the stdio server it starts (assumption A-11 answered, observed once); (c) per-call timeout is configurable per server entry and enforced by the provider (Claude `"timeout"`, Codex `tool_timeout_sec`); (d) a result above the provider's token limit is not delivered to the model but written to a provider-side file in the home directory: the sidecar's own per-call output cap must be below that limit, and the file-spill must be reckoned in the trust model (a provider-side file written outside the view's grants); (e) Claude fails open for the *Run* when a server cannot start (status `failed`, tool absent, exit 0), Codex with `required=true` fails closed before the model runs: the fail-closed policy (MD-11) must be stated per provider, with how the adapter verifies the init event; (f) the protocol versions offered (Claude `2025-11-25`, Codex `2025-06-18`) fix what the relay/server must accept. Replace every "not probed / probe request OP-n" statement in the plan with the observed result (labelled operator-reported, one run), remove the operator-probe-request section accordingly, update the assumption register (settled, still open), the decisions (MD-10, MD-11 and any consequence), the slices and the qualification plan. Remaining open provider questions stay labelled as assumptions.

# Git Read MCP Sidecar -- exploration, architecture and implementation planning

Original planning Commission `wfc-git-sidecar-explore-001`; this successor is `wfc-git-sidecar-explore-002` of the next product initiative: **controlled read-only Git access for Workers and Reviewers through an MCP sidecar**. Result: a complete, implementation-ready overall plan that, once the maintainer accepts it, lets the later implementation Commissions run largely autonomously. **No product implementation**: no change to `src/`, `tests/` (except none), `scripts/`, `Makefile`, `.wfc/`, workflows, `pyproject.toml`; documentation and planning artifacts only. Everything not yet accepted is labelled *proposed*.

Quality and completeness have priority this week; that justifies no unnecessary abstraction, artificial review cycles or speculative extension of the product. Be critical of complexity as well as of missing safeguards.

## Operator-supplied facts (Operator-reported, read these)

`docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/operator-probe-results.adoc` records free probes of the installed Claude Code `2.1.322` and Codex `0.172.0`: Hop-scoped MCP configuration (`--mcp-config` with the already-passed `--strict-mcp-config`; Codex `-c mcp_servers.NAME...`), tool allow-listing as a provider-side gate (`--allowedTools mcp__server__tool`; Codex `enabled_tools`), `--tools` restricting only built-ins, per-invocation server start and signal-terminated end, and what was *not* determined (behaviour inside the WFC `bubblewrap` view; a server outside the view; timeouts; output limits). Treat these as the only empirical provider facts; everything else is documented behaviour or assumption and must be labelled so. If you need a further provider fact, do not try to run a provider CLI from your Hop (a nested provider CLI inside a Hop is a known defect class); list it as an *operator probe request* (question, why it matters, the exact command to run) in the exploration dossier.

## 1. Reconstruct the existing basis (read the code, not only the texts)

Read first: `docs/backlog/FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` (the starting point, not a complete or immutable specification), `docs/backlog/FTR-WFC-INTEGRATION-TARGET-FEATURE-BRANCHES.adoc`, `docs/ai_info/git_policy.adoc`, the functional and technical models, `docs/backlog/FTR-WFC-EXECUTION-TRUST-BOUNDARIES.adoc` and the Execution Boundary records, `FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc` (development resources, `development_environment`), the provider and adapter architecture (`claude_adapter.py`, `codex_adapter.py`, the provider port), execution envelopes and the resource plan, the trusted commit boundary, worktree and checkout lifecycle, evidence recovery and the Hop journal, the Operator Manual (including the failure-mode entry `boundary-no-git`) and the Agent Skill, the project history and earlier consumer qualifications, and the just-integrated API-access epic (a worked example of adding a per-phase capability with envelope pinning, plan display, redaction and report attribution). Establish, with file references:

* why Git access is blocked inside the bubblewrap boundary today (the `.git` masking, the trusted-Git write monopoly, what exactly the view contains), which problems that causes Workers and Reviewers, and which workarounds Level 1 uses now;
* what is **implemented**, what is an **accepted decision**, what is an **open proposal**, what is an **empirically observed limitation**, and what is an **unqualified assumption** -- keep these five categories apart throughout.

## 2. Product requirements and capability model

Derive from concrete use cases which Git information Workers and Reviewers actually need for regular development Commissions: status and changes of the own worktree; comparison with the authorized base commit; commit history; versioned file contents; diffs between relevant revisions; branch and tag information; provenance of code regions; what a reviewer needs to assess an implementation or correction Hop. This list is not a list of tools to build. Derive the capability scope from use cases and separate *required*, *useful optional* and *deliberately not offered* capabilities, with reasons. Examine whether Workers and Reviewers need different capabilities or differently authorized views. Core goal: **more information for agents without additional authority over repository, index, references, history or integration decisions.**

## 3. Architecture and trust model

Develop a reasoned target architecture:

* *Sidecar boundary:* responsibilities of Coordinator, adapter, agent and sidecar; the sidecar's position relative to the Execution Boundary; its access to Git metadata and the worktree; MCP transport and process lifecycle; binding to the concrete Run, Hop and worktree; authorization and bounding of offered capabilities; prevention of access to other worktrees or repositories.
* *Git semantics and security limits:* a read-looking operation is not safe by that fact alone. Examine, and decide for each whether it is relevant to the concrete architecture (no hypothetical protections without a link to the trust model): revision and pathspec resolution, argument validation, repository configuration, external diff programs and textconv filters, hooks and other indirect program execution, optional index refresh, partial clones and implicit network access, symlinks and path resolution, objects outside the authorized view, disclosure of confidential historical content, output size and execution time. A generic Git command executor with a list of allowed subcommands is not to be assumed sufficient. Compare realisation variants (narrowly typed MCP capabilities; controlled Git CLI invocations; a Git library) and recommend one by the existing architecture, the security limits and the implementation and maintenance cost.
* *Integration into WFC:* configuration model and activation of the capability; what is pinned in the execution envelope; prompt projection and tool provision; integration with Claude Code and Codex; `direct` and `bubblewrap`; `subscription` and `api_key` access; provenance and evidence; start, stop, timeout, cancellation and cleanup; behaviour on sidecar failure and interrupted Hops; interplay with evidence recovery. Avoid changes to the provider port, the Hop journal and the recovery architecture. The trusted commit boundary must be preserved.

## 4. Provider qualification

Using the official documentation, the operator probes above, the installed adapters and, only where a concrete architecture uncertainty needs it and a shell suffices, small deterministic experiments with plain `git` in temporary repositories under your scratch directory (for example how `git` behaves with a hostile repository configuration, hooks, textconv, `--no-optional-locks`, safe.directory, partial clone), separate documented properties, empirical observations and assumptions. No paid API probe. No provider-CLI invocation from your Hop.

## 5. Relationship to the cold-storage sidecar

Consider the planned cold-storage sidecar in MCP integration, capability authorization and lifecycle, and check whether a genuinely shared technical core exists. **Do not build a generic sidecar platform or plugin framework.** Separate explicitly: what the Git sidecar needs today; shared mechanisms that are immediately visible; what could be extracted later once a second concrete use case exists. The cold-storage functionality and the separate Integration Targets for feature branches initiative are out of scope unless a compelling dependency is shown.

## 6. Implementation-ready FTRs

Create or revise the FTRs under `docs/backlog/` following the repository conventions; decide from the actual architecture whether one umbrella FTR with implementation slices suffices or several independently acceptable FTRs are justified, and avoid artificial fragmentation. Keep existing FTR identities and historical decisions traceable; mark superseded proposals as such. For each FTR or slice provide at least: goal and benefit; concrete scope; explicit non-scope; prerequisites and dependencies; affected architecture components; invariants and trust properties to preserve; concrete implementation requirements; expected artifacts; verifiable acceptance criteria; test and evidence requirements; documentation changes; migration and compatibility requirements where relevant; remaining maintainer decisions. The plan must be concrete enough that implementation Commissions can be prepared without re-doing architecture.

## 7. Overall plan and delivery sequence

An integrated epic plan with a reasoned order of implementation Commissions. Investigate a possible staging by: sidecar contract and capability model; controlled Git access and its security limits; MCP transport and lifecycle; integration into Coordinator and adapters; provider and boundary qualification; evidence, diagnostics and documentation; a real consumer qualification; final epic integration and Runtime promotion. This order is a starting point, not a prescribed slice structure. Identify real dependencies, integration points and independently executable work. For every planned Commission recommend program, model bindings and reasoning effort (Opus High with independent Opus Broad Reviews are permitted for security-critical work), and state expected size.

## 8. Test and qualification strategy (risk-oriented, complete)

Cover: unit and contract tests; integration tests with real temporary Git repositories; negative authorization and trust-boundary tests; adversarial input; unchanged index and unchanged references; isolation between Runs, Hops and worktrees; lifecycle and cleanup tests; regression tests with the sidecar disabled; real Claude Code and Codex live qualification; `direct` and `bubblewrap` as far as the intended support scope; at least one regular consumer development Commission. State which security and functional properties can be demonstrated by deterministic tests and which only empirically; **an LLM's refusal is not evidence of an enforced security boundary**. Assess whether existing consumer projects, in particular the ASCII Engine or Code Breaker, suit a final realistic qualification (inspect them read-only; they live in sibling directories of the repository root, do not modify them).

## 9. Deliverables (AsciiDoc, existing conventions, no redundant or contradicting normative statements)

Under `docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/` (this directory already holds the operator probe record):

1. `exploration-dossier.adoc` -- the as-is analysis with sources, the five-category classification, use-case analysis and any experiments and operator probe requests.
2. `architecture-and-design.adoc` -- the architecture proposal and technical design (trust model, capability model, realisation variants compared, recommendation).
3. `epic-implementation-plan.adoc` -- the integrated plan, delivery sequence, dependencies, per-Commission bindings, and the test and qualification plan.
4. `maintainer-decisions.adoc` -- consolidated decisions with options, recommendation, reasoning and consequences (numbered, each with its fallback).
5. The FTRs in `docs/backlog/`: revise `FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` to the implementation-ready record (status *proposed*), plus further FTR files only where the architecture justifies them; update `docs/backlog/_open.adoc` and `docs/backlog/README.adoc` (index and cards) and any document index that lists such records.
6. The two durable review artifacts named in the Commission (`git-sidecar-broad-review.adoc`, `git-sidecar-focused-review.adoc` in the same directory).

Mark every not-yet-accepted architecture decision and plan *proposed*. Do not mention a release date.

## 10. Independent review

The Broad Review examines the whole as one coherent product plan: factual correctness of the as-is analysis; agreement with code and documented decisions; completeness and consistency of the trust model; preservation of governance and authority limits; adequacy of the MCP and Git architecture; implementability of the FTRs; consistency of the delivery sequence; quality and verifiability of acceptance criteria; sufficiency of the qualification strategy; proportionality; avoidance of speculative generalisation; visible simplification opportunities. It must challenge both missing safeguards and unnecessary complexity.

## Hard constraints

* The operator probe record `operator-probe-results.adoc` is operator-owned evidence: you may reference it but must not edit it.

* Documentation and planning artifacts only (`docs/backlog/` and the directory above). No product code, test, script, workflow, `.wfc/` or dependency change; no change to the Execution Boundary, `.git` masking or the trusted-Git write monopoly; no credential read; no paid API call; no provider CLI run from your Hop; no push, tag, release; no Git mutation by an agent (provide a CommitIntent with the WorkItem and Hop IDs).
* Do not claim more than the code, the sources or the operator probes show; label documented properties, observations and assumptions.
* The ignore-state friction: never create ignored or untracked files in the repository (no `.claude`, `.cc-writes`, `__pycache__`, caches) and create new files only in directories that already exist and contain tracked files, or in the declared new directory via the editor tool.

## The rule that stopped an earlier Run of this epic (obey it strictly)

**Never run Python (`python`, `python3`, `pytest`, `ruff` or anything that imports repository code) from a Bash command in a way that could write into the repository.** Python writes bytecode next to the sources it imports (`__pycache__` inside the repository), which the Coordinator treats as agent-written ignored state and refuses before the gates, discarding your whole Hop. If you must run Python at all, set `PYTHONDONTWRITEBYTECODE=1` **and** `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B`, and never import repository packages from a working directory inside a writable grant. Prefer reading and careful reasoning: the Coordinator's gates run the real tests and lint. Run every Bash command with the repository root as the working directory and never `cd`; Bash can write only to your scratch directory; create repository files through the editor tools; do not create ignored files inside the repository.

## Acceptance

- The six deliverable groups exist, are internally consistent, state the five categories apart, carry *proposed* markings, and give concrete FTR scope/non-scope/criteria; the architecture recommendation is justified against the compared variants and the trust model; a delivery sequence with dependencies, per-Commission recommendations and a qualification plan with the deterministic/empirical distinction exists; the maintainer decisions are consolidated with options, recommendation, reasoning, consequences and fallbacks; the independent Broad and Focused review artifacts are committed; `lint`, `docs-render` and the full suite pass; no file outside the declared scope changed.

## Withheld authority

No product implementation, no Main integration, Runtime promotion, push, tag or release; no paid API use; no change to governance or boundary behaviour.

## Default escalation

Stop on genuinely necessary out-of-scope work (precise request: file, reason, intended change) or on a contradiction between sources that cannot be resolved by stating the facts as observed.
