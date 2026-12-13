# Context Sculpting slice CX1 -- filtered view construction (the boundary primitive)

Implement **exactly slice CX1** as specified in `docs/warm_storage/post-beta-planning/cold-storage-retrieval/epic-implementation-plan.adoc` (section `cx1`: Goal, Scope, Non-scope, Effect on the Git sidecar, Acceptance criteria AC-CX1-1 to AC-CX1-6, Test strategy) and in `architecture-and-design.adoc` (the A2 mechanism, the case table and the refusals). Read both sections, the settled decisions in `maintainer-decisions.adoc` (CS-MD-1 to CS-MD-14) and the code you change (`execution_boundary.py`, `execution_launcher.py`, `resource_plan.py`, their tests and goldens) completely before writing. The slice is *inert*: nothing in the product sets the new fields yet; with both fields empty every `bwrap` vector must stay byte-identical (the launch, system-view and staging goldens pass unchanged). **Do not change any golden, envelope pin, plan text or existing test expectation.** Do not touch the durable-artifact grant shape (that is CX2 and escalation CS-ESC-1), the Git read sidecar, the adapters, the declaration or any operator-facing text beyond the technical-model section named in the plan.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, `.ruff_cache`, scratch in the repository). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`, and never write into the repository; real-`bwrap` tests that need a throw-away directory use the test framework's temporary paths. The Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.

## Acceptance

AC-CX1-1 to AC-CX1-6 of the plan hold under the Coordinator's gates (`make lint`, `make docs-render`, `make test`); unit tests of `validate` and of the argument vector (ordering, byte identity) and real-`bwrap` integration tests per case exist and skip cleanly where `bwrap` is unavailable exactly as the existing boundary tests do; the existing boundary suites are unchanged; the technical-model section is updated factually. The independent reviews check the refusals one by one against the design, the unchanged byte identity, the ordering of staged views and filtered directories, the carry-back and discard behaviour, and that nothing outside the scope changed.

## Withheld authority

No change outside the scope below; no change of any golden, pin or existing expectation; no declaration, plan, prompt, adapter, sidecar or Consumer Config change; no `.wfc/` change; no push, tag, release, integration or Runtime promotion.

## Default escalation

If the design and the code contradict each other in a way that changes the specified behaviour, stop and say precisely where; do not choose silently. Otherwise finish so the gates pass.
