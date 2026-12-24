# QW1 element E1: `required_inputs`, one optional Consumer Request key

Implement element E1 of QW1 exactly as accepted in `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw1-resource-preflight.adoc` ("Implementation decision", "Implementation-ready scope", acceptance criteria 1-4 and 7; criteria 5-6 concern E2 (already integrated) and E3 (not part of this Commission)). Read that record, the `required_service_availability` precedent it names (GM-S4a, `frontdoor/request.py`, `commissioning.py`), `context_view_path_shape` in `serialization.py` and the `path_facts` machinery behind `VIEW_PATH_ABSENT`.

## Binding design points
* At most 16 entries `{path, phases?, reason?}`; literal, normalized, repository-relative paths each receiving phase must be able to read with its file tools; refusal `refused_prelaunch` by name (`REQUIRED_INPUT_ABSENT`) at authorization and re-checked before each dispatch when absent, not a regular file or real directory, or outside the checkout; a Git-ignored in-checkout path is accepted.
* A Commission may *require* within an existing authorization and may never create or widen one; omit-when-absent: Requests that do not use the key keep byte-identical envelopes, manifests and Run serialization (golden baseline unchanged).
* `required_inputs` naming a phase that is not an executing phase of the program is refused at plan time, as `context_view` and `git_read.phases` already are.
* The effective-read-view rendering (E2) already exists in `frontdoor/plan.py`; show each `required_inputs` path with its presence there only if that is a minimal, additive change; otherwise leave `plan.py` out and say so in the handoff.

## Coexistence with a parallel Run
Another Run (QW5 S3/S4) concurrently edits `frontdoor/lifecycle.py`, `frontdoor/plan.py`, the operator manual chapters `ch02_commissioning/02_authoring.adoc`, `ch03_running/01_preparation.adoc`, `ch03_running/02_launch_status.adoc`, `ch07_diagnostics/02_failure_modes.adoc`, `ch09`/`ch08` examples and the skill references. Keep your `lifecycle.py` change small and local (the pre-launch refusal only; do not touch run-argument parsing or `_authorize`), put logic in the modules you own, and do NOT edit those documents or the skill. The documentation of this element for those files is a separate follow-up slice; record in the handoff and in the controlling record exactly which sentences it must change.

## Scope
E1 only (no E3, no E2 changes beyond the optional rendering). Pinned tests may be extended; no existing assertion is weakened, relaxed or deleted.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; also use `-p no:cacheprovider`). Trusted evidence is what the Coordinator runs; your own runs of `pytest`/`ruff` (now available in the Hop) are exploratory. Do not weaken or delete an assertion; update a pinned text only where this change necessarily alters it, and say so. Skill word budgets are pinned by `tests/unit/test_agent_skill_content.py`: keep skill edits word-neutral or escalate in the pre-scan.

## Pre-scan before any edit (mandatory)
Before editing, find every test, document and skill text that pins or reproduces anything you change (search for the exact strings and function names in `tests/`, `docs/`, `examples/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file (a CommitIntent together with an escalation is refused by the runtime). The maintainer widens once for all of them. Exception: the documents and skill files named under "Coexistence" are deliberately deferred to a follow-up slice and are not an escalation reason, unless an existing automated test would fail without editing them (then escalate naming that test).

## Acceptance

Acceptance criteria 1-4 and 7 of the QW1 record hold; Requests without the key are byte-identical in envelope and manifest; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
