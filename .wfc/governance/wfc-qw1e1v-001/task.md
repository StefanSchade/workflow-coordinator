# QW1 element E1: independent verification of the preserved `required_inputs` candidate

The candidate for QW1 element E1 (`required_inputs`) was implemented and documented over two earlier Runs (`wfc-qw1e1-001`, `wfc-qw1e1b-001`) and is preserved on the branch merged into your checkout (top commit `merge(candidate)`). Those Runs never converged because the trusted `test` evidence failed intermittently on two test flakes (not on the candidate); both flakes are fixed on `main` (`wfc-flk2-001`: refusals are counted before the connection is closed; test sentinels are published atomically). Seven earlier reviews accepted the candidate with no Finding, and product bytes have not changed since. This Commission is the short, independent closing verification. Quality requirements are unchanged: nothing is accepted on the strength of earlier reviews.

Read `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw1-resource-preflight.adoc` ("Implementation decision", "Implementation-ready scope", acceptance criteria 1-4 and 7; criteria 5-6 concern E2 (integrated) and E3 (not part of this Commission)), the `required_service_availability` precedent (`frontdoor/request.py`, `commissioning.py`), `context_view_path_shape` in `serialization.py` and the `path_facts` machinery behind `VIEW_PATH_ABSENT`.

## Binding design points
* At most 16 entries `{path, phases?, reason?}`; literal, normalized, repository-relative paths each receiving phase must be able to read with its file tools; refusal `refused_prelaunch` by name (`REQUIRED_INPUT_ABSENT`) at authorization and re-checked before each dispatch when absent, not a regular file or real directory, or outside the checkout; a Git-ignored in-checkout path is accepted.
* A Commission may *require* within an existing authorization and may never create or widen one; omit-when-absent: Requests that do not use the key keep byte-identical envelopes, manifests and Run serialization (golden baseline unchanged).
* `required_inputs` naming a phase that is not an executing phase of the program is refused at plan time, as `context_view` and `git_read.phases` already are.
* Effective-read-view rendering (E2): a `required_inputs` path shown with its presence only if minimal and additive; otherwise `plan.py` stays out and the handoff says so.

## What to do
1. Verify the candidate critically and independently against the QW1 record: for each of acceptance criteria 1-4 and 7 and each design point, find the code and the test that establishes it, and run what you need exploratorily. Correct what is wrong; do not rewrite wholesale; keep byte-identity for Requests without the key. Include the documentation (`ch02_commissioning/02_authoring.adoc`, `ch03_running/01_preparation.adoc`, `ch07_diagnostics/02_failure_modes.adoc`, the skill reference `stops-and-evidence.md` whose word and line budgets are pinned by `tests/unit/test_agent_skill_content.py`, `docs/backlog/_open.adoc`, release notes).
2. Write your result as the new file `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw1e1v-verification.adoc`: a criterion-by-criterion table (criterion or design point, code location, test, result, verified by what) and a list of anything you corrected or could not verify. This file is your Hop's deliverable; write it even if you change nothing else. Do not edit the earlier review artifacts (`qw1e1b-broad-review.adoc`, `qw1e1b-focused-review.adoc`).
3. The independent broad review follows and writes its own artifact.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; use `-p no:cacheprovider`). Trusted evidence is what the Coordinator runs; your own `pytest`/`ruff` runs are exploratory. Do not weaken or delete an assertion; update a pinned text only where this change necessarily alters it, and say so.

## Pre-scan before any edit (mandatory)
Before editing, find every test, document and skill text that pins or reproduces anything you change (search exact strings and function names in `tests/`, `docs/`, `examples/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file.

## Acceptance

Acceptance criteria 1-4 and 7 of the QW1 record hold and are evidenced in the verification file; Requests without the key are byte-identical in envelope and manifest; trusted evidence passes; the independent broad review accepts or its Findings are corrected.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
