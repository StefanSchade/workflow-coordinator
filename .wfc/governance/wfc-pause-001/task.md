# Analysis and implementation-ready FTRs: controlled pause between Hops, deterministic pacing, provider-limit detection

The maintainer wants three connected capabilities analysed and turned into implementation-ready feature records (FTRs):
1. *Controlled pause between Hops* of one Run: a defined, recoverable, evidence-visible pause (and resume) rather than an accidental stop.
2. *Deterministic pacing*: a rule-based minimum spacing or rate discipline between provider calls inside a Run, configured and recorded, never adaptive guesswork.
3. *Provider-limit detection*: recognising that a provider refused or throttled because of a usage/rate/credit/session limit, classifying it deterministically per adapter, and deriving the right stop or pause from it.

## Grounding (read first)
- The landed persistent-hops analysis `docs/warm_storage/post-beta-planning/persistent-hops-architecture/` (the feature is NOT pursued; use its measurements and its provider-capability findings, do not re-open it).
- Current mechanics: the Hop timeout, the per-invocation cap, `awaiting_human_budget`, stops, `wfc resume`, adapters (`claude_cli`, `codex`, API), run states and classifications (`src/workflow_coordinator/`, `docs/technical_model`, `docs/operator_manual/ch07_diagnostics`).
- Real evidence: staged read-only under `build/wfc/inputs/` (forensic collections and run archives; `PROVENANCE.txt`, `SHA256SUMS`); look for every observed provider-limit, budget-exhaustion, rate-limit, session-limit and timeout case and what each adapter actually printed. Cite exactly; mark everything not observed as unverified.
- The authority levels: Level 0 orchestrates exactly one Commission per Run and chains nothing; waiting across Runs or deciding a portfolio is Level 1. Say precisely which part of each capability lives inside Level 0 and which would be Level-1 operating practice (skill/documentation).

## Task
Write a package `docs/warm_storage/post-beta-planning/pause-pacing-limits/` with: `README.adoc` (decision summary, maintainer questions each with alternatives, recommendation and consequence), `current-state.adoc` (verified mechanics and gaps, with file:line), `provider-signals.adoc` (observed signals per adapter and what is not observable), `design.adoc` (the three capabilities, their interaction, state-machine and evidence/archive consequences, failure modes, security/billing considerations, what stays out). Then three implementation-ready records `docs/backlog/FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS.adoc`, `docs/backlog/FTR-WFC-DETERMINISTIC-PACING.adoc`, `docs/backlog/FTR-WFC-PROVIDER-LIMIT-DETECTION.adoc` (each: problem, invariants, design, file-exact scope, slices with scope/acceptance/test strategy/qualification/effort/regression risk, dependencies, open questions), registered in `docs/backlog/_open.adoc`. Recommend an implementation order and which slice is the smallest valuable first one. Real unknowns that need a live provider probe become qualification steps, not guesses.

## Scope (file-exact)
`docs/warm_storage/post-beta-planning/pause-pacing-limits/README.adoc`, `current-state.adoc`, `provider-signals.adoc`, `design.adoc`; the three FTR files; `docs/backlog/_open.adoc`; the review artifacts `pause-broad-review.adoc` and `pause-focused-review.adoc` in the package directory.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; also use `-p no:cacheprovider`). Trusted evidence is what the Coordinator runs; your own runs of `pytest`/`ruff` (now available in the Hop) are exploratory. Do not weaken or delete an assertion; update a pinned text only where this change necessarily alters it, and say so. Skill word budgets are pinned by `tests/unit/test_agent_skill_content.py`: keep skill edits word-neutral or escalate in the pre-scan.

## Pre-scan before any edit (mandatory)
Before editing, find every test, document and skill text that pins or reproduces anything you change (search for the exact strings and function names in `tests/`, `docs/`, `examples/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file (a CommitIntent together with an escalation is refused by the runtime). The maintainer widens once for all of them.

## Acceptance

A reader can start an implementation Commission from each FTR without further questions except the listed maintainer questions; every claim is labelled verified (with source) or unverified; the three records are mutually consistent; trusted evidence passes. No source, test or config file is changed.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
