# QW5 E1: say in the `wfc request` output what the written file does not carry

Implement E1 of the accepted Work Item QW5 exactly as released by the maintainer: see `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw5-execution-binding-drift.adoc` (section "Implementation decision", E1; scope "Source, E1"), the backlog record `docs/backlog/BUG-WFC-EXECUTION-BINDING-DRIFT.adoc` (R3 output correction) and `qw5-handover-design/implementation-slices.adoc` (the interaction with E1: the sentence is owned by E1, a later slice edits its wording). Read them first.

## Task
Extend the closing statement of `wfc request` (`frontdoor/emit_request.py`, `render_request_summary`) so that it states: the execution envelope previewed above is NOT carried by the written request file; the execution bindings (`--execution-override` values, execution defaults) must be repeated, identically, at `wfc run`; and a difference between the previewed and the launched binding is a different Commission. Name the flags to repeat. The written file's bytes stay exactly as they are (the byte-for-byte emission test passes unchanged); only the printed output changes. Update the tests that pin the output, the quickstart text that reproduces it, the Operator Manual passage on phase execution bindings (`ch03_running/01_preparation.adoc`, one sentence), the skill reference text where the request output is described (check `references/commission.md`), one line in the release notes and the backlog record's status line.

## Pre-scan before any edit (mandatory)
Before editing anything, find every test, document and skill text that pins or reproduces the output or Hop context you will change (search the repository for the exact strings and the function names; include `tests/`, `examples/`, `docs/operator_manual`, `docs/technical_model`, the skill under `src/workflow_coordinator/agent_skill/`). If any of them lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file (a CommitIntent together with an escalation is refused by the runtime and strands the Run). The maintainer then widens once for all of them.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE=1`, `python -B`, `-p no:cacheprovider`). Trusted evidence: `make lint`, `make format-check`, `make docs-render`, `make test`; your own runs are exploratory. Do not weaken or delete an assertion; update a pinned output text only where this change necessarily alters it. Skill word budgets are pinned by `tests/unit/test_agent_skill_content.py` (at their ceilings): keep skill edits word-neutral or escalate in the pre-scan.

## Out of scope
The remedy E2 (expectation artifact), the Consumer Request grammar, any resolution logic, push, tag, promotion, configuration change.

## Acceptance

The closing statement contains the three facts and the flags to repeat; the written file is byte-identical; pinned tests and reproduced documentation are consistent; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, external-setting change, Runtime promotion, skill installation, integration into main or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
