# QW5 S3/S4 closing correction: the expectation core's docstring states the current wiring

The branch you start from carries the complete, independently reviewed implementation of QW5 slices S3 and S4 (`wfc run` discovers, compares and refuses with `refused_drift`; documentation and record). The predecessor Run (`wfc-qw5i3-001`) ended with one open blocking Finding on the independent broad review, recorded in `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw5i3-broad-review.adoc` (section "Blocking Finding -- the expectation core still says it is not called from `wfc run`"): the module docstring of `src/workflow_coordinator/frontdoor/execution_expectation.py` (lines 7-10) says the module "is not called from `wfc run` yet", which is false now that `lifecycle.py` imports it and `_execution_expectation_gate` calls it on every launch.

## What to do
Replace that clause so the docstring states the current wiring: the module reads no file, writes no file and starts no provider, and `wfc run` calls it once, from `_authorize`, through `_execution_expectation_gate`. Keep the governing invariant sentence ("Nothing here may be changed to let a launch read a binding out of it") untouched. This is the only edit. Then review independently whether the delivered S3/S4 state meets acceptance A8 to A14 of `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw5-handover-design/implementation-slices.adoc` (read-only checks; do not change other files) and record the result in the review artifacts.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; use `-p no:cacheprovider`). A trusted `test` run that fails with exit 2 while your own exploratory runs pass is a known load symptom of parallel Runs; none runs in parallel now, so a failure of the trusted run is then a real defect: report it precisely.

## Acceptance

The docstring states the current wiring and nothing else changed; independent review finds A8-A14 satisfied or records precisely which is not; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
