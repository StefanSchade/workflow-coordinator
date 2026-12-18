# GM-S0 (part A): record the decisions, review the shared contract, remove stale authorization statements

Execute the documentation part of slice **GM-S0** of the existing, independently reviewed plan `docs/warm_storage/post-beta-planning/generic-mcp-integration/implementation-slices.adoc#gm-s0` (no new plan, no new design). The maintainer's decisions are recorded verbatim in `docs/warm_storage/post-beta-planning/maintainer-decisions-2026-12-17.adoc`: **GM-Q-1: R3** (no stop after a successful start; `service_calls_failed` and `service_lost` as recorded facts), **GM-Q-2, GM-Q-3, GM-Q-5 as recommended** (read each recommendation in `docs/warm_storage/post-beta-planning/generic-mcp-integration/generic-mcp-integration.adoc#open-questions`), **GM-Q-4 to be settled in the contract review**, and the release of GM-S0 including EX-7/EX-8 and of GM-S1 to GM-S5 and GM-L under the existing plan. Read the package (`docs/warm_storage/post-beta-planning/generic-mcp-integration/README.adoc`, `generic-mcp-integration.adoc`, `shared-integration-contract.adoc`, `implementation-slices.adoc`) and `docs/warm_storage/post-beta-planning/knowledge-service-revision/ksr4-closing-report.adoc` (it names the stale statements).

## Task

1. **Record the decisions** where the plan says they live: `docs/backlog/FTR-WFC-CAPABILITY-AVAILABILITY-POLICY.adoc` owns the policy (GM-Q-1 R3 and GM-Q-2/3/5 as decided, with date, the source record and the plan's wording of each).
2. **Review the shared contract** `wfc-mcp-service-contract` `1.0-draft.1` as the slice describes: settle GM-Q-4; check every *(spec)* statement as far as the MCP specification text is available to you in this repository's documents (CQ-1); mark each statement checked, not checkable offline (name what would check it, e.g. EX-8), or wrong; either issue a new draft (`1.0-draft.2`) with the open points settled, or list each remaining open point with the slice that settles it. The contract stays a draft until GM-L. Do not invent specification text from memory; say what you could not verify.
3. **Fix the stale statements** found by KSR-4 (the package README, `implementation-slices.adoc`, the related FTRs: "not authorized / GM-Q-1 open") so they state the true status: GM-S0 to GM-S5 and GM-L released on 2026-12-17 under the existing plan (GM-S6 and GM-C not released), the decisions taken, EX-7 and EX-8 released but not yet run. Change no historical record; every correction keeps the date.
4. State, in a new record `docs/warm_storage/post-beta-planning/generic-mcp-integration/gm-s0-record.adoc`, what GM-S0 part A did, what part B (the operator probes EX-7 and EX-8, run outside a Run by the Level-1 operator) still has to deliver, and the contract's open points.

## Out of scope
No product code, test, configuration or skill; no probe or experiment is run by you; no new integration plan or design; no change to GM-S6 or GM-C status.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. Trusted evidence: `make lint`, `make docs-render`, `make test`.

## Acceptance

Decisions recorded in the owning FTR with their source; contract reviewed with every (spec) statement classified and GM-Q-4 settled, the contract draft revised or its open points assigned to slices; no stale "not authorized" statement left for GM-S0 to GM-S5 and GM-L; the record exists; observed facts are kept apart from assumptions; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, Runtime promotion, change outside the scope, or authorization of GM-S6 or GM-C.

## Default escalation

Record an uncertainty in the record and the handoff with a recommendation and continue; stop only if the work cannot be performed, and say precisely why.
