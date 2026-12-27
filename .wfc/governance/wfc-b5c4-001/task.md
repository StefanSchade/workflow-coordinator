# Beta-5 candidate B5-C4: one sentence on absent scope entries in the shipped Level-1 skill, and one optional clause

Implement candidate **B5-C4** exactly as specified in section "B5-C4" of `docs/warm_storage/post-beta-planning/beta5-failure-economics/03-beta5-candidates.adoc`. The maintainer accepted it on 2026-12-26 and ordered it on 2026-12-27. The change alters the shipped source text only; installing the skill is a separate maintainer act and not part of this task.

## Decisions for the open points
- Element 1 (required): one sentence in `commission.md` stating that an absent scope entry authorizes exactly one regular file, not a directory tree, and that to let a Worker fill a new directory the author creates the directory in the repository first and names it, or names the files. Check the rule against `docs/operator_manual/ch07_diagnostics/02_failure_modes.adoc` (around lines 360-363) and the code (`execution_boundary.py` around lines 1436-1438) before writing.
- Element 2 (include): one qualifying clause inside the existing table row of `stops-and-evidence.md` (row about `mechanical_preemption:`), so it agrees with the paragraph that says the resume class is the durable-artifact anomaly class and that a worktree, ignored-state or `trusted_commit:` anomaly is refused by name. It stays one table line. Drop it only if it cannot be stated accurately within the line.
- Bound decision: prefer rewrapping the surrounding paragraph at the same line count. If that harms clarity, raise the bound in the test with a recorded reason in the established style of the file, naming the allowance, and keep the 10050-word skill total unless the reason names a new allowance. State in the handoff and review artifact which route was taken and why.

## Scope and constraints
File-exact scope: `src/workflow_coordinator/agent_skill/wfc/references/commission.md`, `src/workflow_coordinator/agent_skill/wfc/references/stops-and-evidence.md`, `tests/unit/test_agent_skill_content.py`, and review artifacts `docs/warm_storage/post-beta-planning/beta5-failure-economics/b5c4-broad-review.adoc` and `b5c4-focused-review.adoc`. Add content tests asserting each new sentence or clause in the style of the existing phrase guards; all existing structural guards must pass unchanged. If another pinned file outside scope must change, edit nothing and escalate with exact paths. No weakening of any assertion.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Do not rely on the full suite in your sandbox; the trusted evidence commands judge. Avoid unnecessary absolute, negative and completeness claims; state design-relevant facts with their evidence.

## Acceptance

Both texts present and accurate against their sources; bound decision recorded; new tests exist; existing guards unchanged; lint, format-check and tests pass.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
