# S4b -- Controlled Development Execution: Codex tool policy under the Bubblewrap boundary (FR-11)

This is a follow-up Commission to slice S4 of the maintainer-approved implementation program in `docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc` (S1-S4 are integrated; read the FTR sections `boundary-modes`, FR-11, AC-11 and the slice entry S4, and the bug record `docs/backlog/BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc`, whose S4 status section the previous slice wrote).

## Finding that motivates this Commission (live qualification, verified by the Level-1 operator)

The live qualification of S4 ran a real Codex Hop (codex-cli 0.172.0) under `boundary: bubblewrap` on a real consumer (Code Breaker). S4's provider state works: Codex initialised and started. The Hop then could not execute any command: Codex's own native sandbox (`--sandbox workspace-write`, `src/workflow_coordinator/codex_adapter.py` argument construction around line 488-491) runs each command in a nested `bwrap` that must create protected metadata mount targets inside the workspace; the Codex stderr/diagnostic was: `bwrap: Can't mkdir <repository>/.agents: Read-only file system`. WFC's boundary binds the repository read-only except for the staged scope grants, so Codex's inner sandbox cannot create `.agents` there, and no tool call succeeds. This is exactly the gap FR-11 and AC-11 name: resources and provider state being visible is not enough if the effective provider tool policy does not let the agent execute commands. (Under `boundary: direct` the repository is writable and the S3 smoke ran; that path is unchanged.)

## Decision recorded by the Level-1 operator under the maintainer's mandate (boundary-modes)

The maintainer's mandate of 2026-12-06 allows selective relaxation of native provider sandboxing under Bubblewrap only if a concrete provider-integration problem makes retention impractical, the decision is explicit and documented, the qualified WFC guarantees remain intact, the provider receives no additional authority outside the authorized WFC boundary, and there is no silent fallback to unconfined execution. This finding is such a concrete problem: Codex's nested sandbox needs mount targets in a repository that the authoritative WFC boundary deliberately keeps read-only. The decision, to be implemented and documented here:

* Under `boundary: bubblewrap` only, the Codex adapter runs Codex with its native sandbox set to `danger-full-access` instead of `workspace-write` (and drops the `workspace-write`-only network configuration argument if Codex requires that; verify against Codex's CLI semantics in the repository's own Codex documentation/tests and the installed `codex exec --help` if it is available to you; do not run a provider). WFC's Bubblewrap view stays the authoritative boundary: the same view, repository grants, work area, provider state, credential placement and network posture as qualified; the provider receives no path, mount, variable or network reach it did not already have inside that view. `--ask-for-approval never` stays.
* Under `boundary: direct` (and for every other adapter and mode) nothing changes: Codex keeps `--sandbox workspace-write` and its network configuration exactly as today; goldens for those entries stay untouched.
* No silent fallback and no general sandbox-disabling mechanism: the choice is a fixed, code-owned function of the boundary mode (bubblewrap implies the relaxed native sandbox for this adapter), not an operator-, consumer- or task-controllable option; a Codex adapter built for bubblewrap can never run with a weaker combination than `danger-full-access` inside the view, and one built for direct can never be switched to it by configuration. State the guarantee table precisely: what is WFC-enforced (the view) versus what is no longer provider-enforced (Codex's inner confinement of commands inside the view) and what that means for the writable grants.
* Record the decision explicitly and visibly: a short subsection in the FTR's `boundary-modes` section (what, why, the verified evidence, the conditions of the mandate and how each is met, the residual: inside the view Codex commands are no longer additionally confined by Codex's native sandbox; the view's read-only repository and scope grants remain the enforcement), an update to the bug record's status, the technical-model adapter page, and the guarantee table. Do not edit anything else of the FTR, and do not edit release notes (S8).

## Work

1. The Codex adapter's argument construction takes the relaxed native-sandbox form under bubblewrap only, per above; goldens: only the Codex/bubblewrap argument entries change, each noted in the golden file; Claude and Codex/direct entries unchanged.
2. Deterministic tests: argument vectors per mode (bubblewrap relaxed; direct unchanged), that no configuration/environment/task input can select the relaxed form under direct or the strict form under bubblewrap, that no other adapter is affected, and that the generic boundary code stays provider-neutral (the decision lives in the adapter keyed on the boundary mode it is already constructed with; keep the existing structure).
3. A real-`bwrap` fixture test in the style of `tests/integration/test_provider_state_bwrap.py` is optional and only where meaningful without a provider.
4. Documentation in step as listed above.

## Evidence discipline

The Worker and the Reviewers may run the project's own commands inside their Hop (formatter, linter, the relevant tests with `pytest`) and are expected to; those results are untrusted observations and never replace the Coordinator's gates. Do not run a real provider.

## Acceptance

- Under bubblewrap the Codex adapter uses the relaxed native sandbox as a fixed function of the boundary mode, with no configurability and no effect on direct, Claude or other entries; goldens changed only for Codex/bubblewrap arguments, each noted; tests as above; the decision is recorded explicitly (FTR boundary-modes subsection, bug record status, technical model, guarantee table) with the mandate's conditions and the residual stated honestly; existing suite green; lint, docs-render and task-check pass; no file outside the declared scope changed; none of S5-S8 started.

## Withheld authority

No new CLI option, Consumer Config key, envelope change, operator input, mount or network grant; no general sandbox-disabling mechanism; no workflow/skill/governance change; no push, tag or release; no Git mutation by an agent (provide a CommitIntent with the WorkItem and Hop IDs); no weakening of the Execution Boundary view, the `.git` mask, the trusted-Git write monopoly, scope or commit authority.

## Default escalation

Stop on genuinely necessary out-of-scope work, on a necessary expansion of the approved security or authority model beyond what is written above, or if the finding cannot be reproduced from the code (say what you found).
