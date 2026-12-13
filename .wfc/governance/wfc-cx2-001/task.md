# Context Sculpting slice CX2 -- declaration, effective view and enforcement

Implement **exactly slice CX2** as specified in `docs/warm_storage/post-beta-planning/cold-storage-retrieval/epic-implementation-plan.adoc` (section `cx2`: Goal, Scope, Non-scope, Effect on the Git sidecar, Acceptance criteria AC-CX2-1 to AC-CX2-7, Test strategy) and in `architecture-and-design.adoc` (the declaration, the effective-view computation V-1 to V-5, the refusal names, the plan display, the guarantee wording). Read both sections, the settled decisions in `maintainer-decisions.adoc` (CS-MD-1 to CS-MD-14 and the decision of CS-ESC-1), the slice CX1 code already on this line (`execution_boundary.py` filtered directories, `ValidatedBoundary.non_visible` / `visible_exceptions`) and every file you change, with its tests and goldens, completely before writing.

## Decisions that bind this slice

* **CS-ESC-1 is decided: option (a)**, by the maintainer on 2026-12-13. An absent durable artifact whose directory contains a non-visible path for that phase is classified as a *targeted creation grant for the new artifact* instead of a directory grant. The new artifact must neither expose the masked siblings nor widen the authorized write rights. In every other case today's mechanism (directory grant, parent directories prepared by the Coordinator, durable-artifact obligation, trusted commit check) stays byte-for-byte unchanged. The refusal `view_conflicts_with_artifact_directory` is **not** implemented.
* **CS-ESC-2 stays deferred**: a `retrievable` or `hidden` path that equals a write grant or lies inside a writable directory grant of the same phase is refused by name `view_declaration_inside_write_grant` (the decision-free MVP behaviour).
* `retrievable` is validated and shown but refused by name for dispatch (`retrievable_not_available`) until CX4. `hidden` is refused where `git_read` is active (`hidden_path_readable_through_git_read`). Any restricted view without `bubblewrap` is refused (`context_view_requires_bubblewrap`); there is never a silent full-view execution.
* Without the `context_view` key, request parsing, the compiled profile and digest, `wfc plan` output, every prompt, every grant and every `bwrap` vector are byte-identical to today. **Do not change any golden, envelope pin or existing test expectation.**

Out of scope (Non-scope of the plan): the retrieval sidecar, any prompt line, any Consumer Config key, any change to the Git sidecar or its activation (its activation is only read to refuse HIDDEN), the capability gaps CG-1..CG-5 of the FTR beyond the named MVP refusals.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, `.ruff_cache`, scratch in the repository). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`, and never write into the repository; real-`bwrap` tests that need a throw-away directory use the test framework's temporary paths. The Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.

## Acceptance

AC-CX2-1 to AC-CX2-7 of the plan hold under the Coordinator's gates (`make lint`, `make docs-render`, `make test`), with CS-ESC-1 (a) as stated above for AC-CX2-5. Unit tests of the parser, compiler and core function (including the property test of V-1/V-2), Front Door tests of plan and refusals, operator tests of the dispatch record, and one real-`bwrap` end-to-end test (skipping cleanly where `bwrap` is unavailable, as the existing boundary tests do). Documentation (Operator Manual request reference and boundary chapter, Agent Skill request-authoring reference, technical model, release notes) states the guarantee in the design's wording and makes no confidentiality claim. The independent reviews check every refusal against the design, byte identity without the key, that no declaration changes the write set, the creation-grant shape of CS-ESC-1 (a), the sidecar's unchanged behaviour and that nothing outside the scope changed.

## Withheld authority

No change outside the scope below; no change of any golden, pin or existing expectation; no Consumer Config key, prompt line, adapter or sidecar change; no `.wfc/` change; no push, tag, release, integration or Runtime promotion.

## Default escalation

If the design and the code contradict each other in a way that changes the specified behaviour, or a case arises that CS-MD-1..14, the CS-ESC-1 decision and the plan do not cover, stop and say precisely where; do not choose silently. Otherwise finish so the gates pass.
