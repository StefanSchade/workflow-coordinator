# QW3: remove the durable-artifact/escalation contradiction and project proposed Findings as observation

Implement the accepted Work Item QW3, elements C1 and C2, exactly as specified in
`docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw3-durable-artifact-semantic-stop.adoc`
(sections "Implementation decision", "Implementation-ready scope", "Acceptance criteria", "Test and qualification strategy") and its review `qw-broad-review.adoc` in the same directory. Read both first. Take the review's non-blocking observations that concern QW3 into account. Do not repeat the planning.

## Task
1. Reproduce first: a failing test for the historical case (gate review, `durable_artifact: required`, escalation or `requires_human`, blocking Findings, no CommitIntent) must exist before the change and turn green with it.
2. C1: in `_durable_artifact_anomalies` the missing-CommitIntent anomaly yields when the result carries `requires_human`, an `escalation` or `scope_changed`, so the Run stops with its own `mechanical_preemption:human_authority[:kind]` / `mechanical_preemption:scope_changed` reason and the already-built `semantic_stop`. Document in a comment why the skipped set equals the disposition refusals of `permitted_intent`.
3. C2: record the result's proposed Findings on the stopped Run as observation only (invariant, blocking flag, evidence references), serialized omitted-when-empty so existing Run bytes are unchanged, no `finding_id`, no change to the authoritative Finding ledger, no disposition authority exercised. Show them in `wfc status` and the operator report so that a stop never reads "findings none open" while blocking Findings were proposed.
4. Horn 2 stays unchanged: a CommitIntent together with an escalation is still refused. Class B (completed or changes_required without any of the three flags and without CommitIntent) still stops with the anomaly. The other durable-artifact anomalies, scope, evidence and trusted-commit checks are not weakened. `operator.py` prompt text stays unchanged.
5. New tests in `tests/unit/test_durable_artifact_semantic_stop.py` as specified. Existing tests must keep passing unchanged; weaken, relax or delete none.
6. Documentation as listed in the plan (vocabulary, technical model, operator manual outcomes and failure modes, the skill reference `stops-and-evidence.md`), plus the controlling backlog record `docs/backlog/BUG-WFC-DURABLE-ARTIFACT-SEMANTIC-STOP-CONTRADICTION.adoc` (status, selected remedy C1+C2, distinction from `BUG-WFC-CLAUDE-REVIEWER-NEW-ARTIFACT-DIRECTORY`) and register it in `docs/backlog/_open.adoc`.
7. Create the backlog item `docs/backlog/FTR-WFC-ESCALATING-REVIEWER-ARTIFACT-COMMIT-INTENT.adoc`: the open architecture question whether an escalating reviewer may submit a CommitIntent limited to the declared review artifact (an escalation analogue of `review_artifact_commit`). Describe the question, the two defects it would solve, the authority consequence (an escalated disposition currently mutates no Git), the alternatives of the plan, and that it is explicitly not a prerequisite of C1/C2 and not implemented now. Register it in `docs/backlog/_open.adoc`.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (use `PYTHONDONTWRITEBYTECODE=1`, `python -B`, `-p no:cacheprovider`). Trusted evidence: `make lint`, `make docs-render`, `make test`; your own runs are exploratory. Read `build/wfc/inputs` only if you need the historical fixture; it is staged read-only and not required otherwise.

## Out of scope
Permitting a CommitIntent under escalation (alternative 1), any change of the Finding ledger semantics, any other quick win, release notes beyond one line, push, tag, promotion, configuration change.

## Acceptance

All acceptance criteria of QW3 (items 1 to 8) hold and are independently confirmed; the reproduction test fails at the base and passes after; existing tests pass unchanged; byte-equality of Run documents without proposed Findings is shown; documentation and both backlog records exist and are registered; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, external-setting change, Runtime promotion, skill installation, integration into main or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
