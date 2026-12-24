# QW1 element E1 (continuation): `required_inputs` verification and documentation

Implement element E1 of QW1 exactly as accepted in `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw1-resource-preflight.adoc` ("Implementation decision", "Implementation-ready scope", acceptance criteria 1-4 and 7; criteria 5-6 concern E2 (already integrated) and E3 (not part of this Commission)). Read that record, the `required_service_availability` precedent it names (GM-S4a, `frontdoor/request.py`, `commissioning.py`), `context_view_path_shape` in `serialization.py` and the `path_facts` machinery behind `VIEW_PATH_ABSENT`.

## Binding design points
* At most 16 entries `{path, phases?, reason?}`; literal, normalized, repository-relative paths each receiving phase must be able to read with its file tools; refusal `refused_prelaunch` by name (`REQUIRED_INPUT_ABSENT`) at authorization and re-checked before each dispatch when absent, not a regular file or real directory, or outside the checkout; a Git-ignored in-checkout path is accepted.
* A Commission may *require* within an existing authorization and may never create or widen one; omit-when-absent: Requests that do not use the key keep byte-identical envelopes, manifests and Run serialization (golden baseline unchanged).
* `required_inputs` naming a phase that is not an executing phase of the program is refused at plan time, as `context_view` and `git_read.phases` already are.
* The effective-read-view rendering (E2) already exists in `frontdoor/plan.py`; show each `required_inputs` path with its presence there only if that is a minimal, additive change; otherwise leave `plan.py` out and say so in the handoff.

## Predecessor state (continuation Commission)
The predecessor Run `wfc-qw1e1-001` implemented E1 in one committed Hop (code in `request.py`, `serialization.py`, `commissioning.py`, `model.py`, `lifecycle.py`, `operator.py`; tests `tests/unit/test_required_inputs.py`, `tests/integration/test_required_inputs_prelaunch.py`; documentation in the technical-model chapter and the FTR) and was then stopped by repeated trusted-evidence `test` failures (exit 2) that only occurred while another Run loaded the host, and by a Worker CommitIntent without worktree change. Your checkout is current `main` plus that committed implementation, merged by the operator (top commit `merge(salvage)`); nothing else runs in parallel now, so a failing trusted `test` is a real defect: report it precisely.

## What to do
1. Verify the committed implementation critically against the QW1 record (E1 design points, acceptance criteria 1-4 and 7) and correct what is wrong; do not rewrite wholesale. Keep byte-identity for Requests without the key.
2. Write the deferred documentation now that QW5 is integrated: `ch02_commissioning/02_authoring.adoc` (the key), `ch03_running/01_preparation.adoc` (required inputs in the effective read view / launch preparation, replacing the conceded gap), `ch07_diagnostics/02_failure_modes.adoc` (the refusal name `REQUIRED_INPUT_ABSENT`), `agent_skill/wfc/references/stops-and-evidence.md` (the refusal; the skill is pinned at exact word and line budgets by `tests/unit/test_agent_skill_content.py`: keep that edit word- and line-neutral, e.g. by tightening neighbouring text), `docs/backlog/_open.adoc` and the release notes (one concise entry; unreleased).
3. The independent broad review follows.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; also use `-p no:cacheprovider`). Trusted evidence is what the Coordinator runs; your own runs of `pytest`/`ruff` (now available in the Hop) are exploratory. Do not weaken or delete an assertion; update a pinned text only where this change necessarily alters it, and say so. Skill word budgets are pinned by `tests/unit/test_agent_skill_content.py`: keep skill edits word-neutral or escalate in the pre-scan.

## Pre-scan before any edit (mandatory)
Before editing, find every test, document and skill text that pins or reproduces anything you change (search for the exact strings and function names in `tests/`, `docs/`, `examples/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file (a CommitIntent together with an escalation is refused by the runtime). The maintainer widens once for all of them.

## Acceptance

Acceptance criteria 1-4 and 7 of the QW1 record hold; Requests without the key are byte-identical in envelope and manifest; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
