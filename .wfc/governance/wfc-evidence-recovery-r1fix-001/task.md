# Correct the remaining two-recovery-classes / two-programs statements (requalification finding R1)

Read finding R1 in docs/warm_storage/post-beta-planning/evidence-recovery-v2/feature-requalification-fable.adoc (section "R1") and apply its minimal remedy, documentation only:
. docs/operator_manual/ch08_examples/02_command_flow.adoc: the `wfc resume` row names the third class (hop completion) with the link used in chapter 6.
. docs/operator_manual/ch10_level1_orchestration/01_operating_pattern.adoc: extend the resumable stop-table row to the skill's wording (agent_skill/wfc/references/stops-and-evidence.md line ~78 is the reference), including `hop_completion_pending` and an `interrupted` Run with a journaled accepted Hop, which go to `wfc resume --preview`; replace the sentence "Either recovery class requires ... a remaining autonomous Hop, and an unchanged HEAD" by one that holds for all three classes (unchanged implementation identity and clean worktree; the further conditions per class are in chapter 6); name `robust@v2` where the program choice is described (lines ~64-65 and ~317-325).
. docs/technical_model/ch01_architecture_views/02_runtime_view.adoc lines ~62-70: "two mechanically decidable recovery classes" -> three.
. src/workflow_coordinator/agent_skill/wfc/references/stops-and-evidence.md line ~151: "either resume class" -> wording that matches "exactly three recoverable classes" (one word, no budget increase).
Then grep the whole docs/ and the skill sources for any other "two recovery classes", "either class", "two eligible", `simple@v1` or `robust@v1` only-lists and correct what is the same kind of statement; list in the commit message what you changed. Keep manual standalone-link rules and the skill content tests green. No other change.

## Acceptance

No statement of two recovery classes or two programs remains in docs/ or the skill; the gates pass.

## Withheld authority

No code or test change, no runtime promotion, push, tag, release or Git mutation by an agent.

## Default escalation

Stop on genuinely necessary out-of-scope work.
