# QW5 implementation slices S1 and S2: the expectation core and the writer

Implement slices S1 and S2 of the accepted QW5 design exactly as specified in `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw5-handover-design/` (read README.adoc, design.adoc and implementation-slices.adoc, sections S1 and S2, and the acceptance criteria A1 to A7). The maintainer accepted all questions Q1 to Q7 with the recommendations of the README: `wfc request` writes the second file `<request>.execution.yaml` (Q1); the artifact is compared, never consumed (Q2 — write this rule into the invariant list of `docs/backlog/BUG-WFC-EXECUTION-BINDING-DRIFT.adoc`).

## Two maintainer refinements of the design (they override the design text)
1. A missing expectation artifact does not abort a launch (backward compatibility), but the absence must be visible as a missing safeguard. S1 therefore also provides the single sentence/line (one constant, used later by the launch) that states "no execution expectation found: the launched bindings are not protected against drift"; S3 will print it. Do not wire it into `wfc run` in this Commission.
2. Accepting an execution difference (`--accept-execution-change`, implemented later in S3) replaces no existing authorization: it is an operator statement that is journalled; the launch still needs the unchanged authorization (`--yes`/confirmation). Record this sentence in the design record and the README of the package as a decision, and make the S1 core's vocabulary say "accepted difference", never "authorized".

## Scope
S1 and S2 only; S3 (`wfc run` discovery/refusal, `lifecycle.py`, `plan.py`) and S4 are a later Commission. Include the update of `tests/unit/test_frontdoor_emit_request.py` (the one sanctioned expectation change, renamed test) and the documentation that reproduces the `wfc request` output (see the files the E1 correction touched: `git log` of `wfc-qw5e1-001`).

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; also use `-p no:cacheprovider`). Trusted evidence is what the Coordinator runs; your own runs of `pytest`/`ruff` (now available in the Hop) are exploratory. Do not weaken or delete an assertion; update a pinned text only where this change necessarily alters it, and say so. Skill word budgets are pinned by `tests/unit/test_agent_skill_content.py`: keep skill edits word-neutral or escalate in the pre-scan.

## Pre-scan before any edit (mandatory)
Before editing, find every test, document and skill text that pins or reproduces anything you change (search for the exact strings and function names in `tests/`, `docs/`, `examples/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file (a CommitIntent together with an escalation is refused by the runtime). The maintainer widens once for all of them.

## Acceptance

A1 to A7 of implementation-slices.adoc hold; the written request bytes are unchanged; the pair is written under the identical refusals; pinned tests and reproduced documentation are consistent; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
