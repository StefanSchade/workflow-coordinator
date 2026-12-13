# Context Sculpting slice CX4a -- retrieval sidecar server and G-2 (no WFC wiring)

The plan allows CX4 to be split into **CX4a** (server and G-2) and **CX4b** (G-3 to G-5, operator wiring, plan/lifecycle/archive and the documentation), as the Git epic did with its S2 and S3. This Commission is **CX4a only**. Implement it as specified in `docs/warm_storage/post-beta-planning/cold-storage-retrieval/epic-implementation-plan.adoc` (section `cx4`, restricted to the server and G-2 as stated below) and in `architecture-and-design.adoc` (the MCP server surface, protocol versions, tool schemas and discovery wording, endpoint, start/lifeline/`snapshot`/`ready` lines, call log kinds and fields). Read both sections, the settled decisions in `maintainer-decisions.adoc` (CS-MD-1 to CS-MD-14, CS-ESC-1/2 decisions), `retrieval.py` (CX3, already on this line) and the Git sidecar (`git_read_server.py` and its tests) completely before writing.

## Scope of CX4a

* New `src/workflow_coordinator/retrieval_server.py`: `RetrievalServer` implementing the Git server's MCP subset (protocol versions `2025-06-18` and `2025-11-25`, `tools_listed` once per connection, one client at a time, up to 8 connections, **log before answer**), closed tool schemas with the design's discovery wording, `RetrievalEndpoint`, `main` (start line, lifeline, `snapshot` line, one `ready` line), importing the Git-free framing. The call log is `retrieval.jsonl` with exactly the designed kinds and fields: calls, bounded search terms, provenance and result metadata, **never answer content** (CS-MD-12).
* `git_read_server.py`: **G-2 only**, strictly additive (the framing/helpers the retrieval server imports); Git-only behaviour, argument vectors, settings, relay bytes and call log byte-identical; every existing Git test passes **unchanged**; if one must change, stop and escalate.
* Tests: unit tests of the server and its protocol handling; real-`bwrap` relay tests where the harness exists (the Git epic's S2 tests are the model); the properties TP-1 to TP-6 of the Git sidecar hold for `wfc_retrieval`, including log before answer, no stall with more than 1 MiB of call log and every answered call surviving `SIGKILL`; a fake provider's relay completes `initialize`, `tools/list` and `tools/call` through a real view, alone and beside a Git relay in one view, as far as it can be exercised without the operator and adapter wiring of CX4b (state precisely in the technical-model section what is exercised and what CX4b covers).
* Technical model: the retrieval server section.

Non-scope: adapters and launch vectors (G-3), `operator.py` scopes (G-4), `frontdoor/*` including the removal of `retrievable_not_available` (CX4b), `frontdoor/archive.py` (G-5), Operator Manual, Agent Skill, release notes, any change to `_GitReadScope`, the Git grant or Git tools, HIDDEN with `git_read`. **`retrievable` therefore stays refused by name for dispatch after CX4a.** No change of any golden or pin.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, `.ruff_cache`, scratch in the repository). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`, and never write into the repository; real-`bwrap` tests that need a throw-away directory use the test framework's temporary paths. The Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.

## Acceptance

AC-CX4-1 holds under the Coordinator's gates (`make lint`, `make docs-render`, `make test`) and the AC-CX4-2 parts that CX4a can exercise are demonstrated; the closed tool schemas and the call-log fields are exactly the design's; the existing Git suites and goldens are unchanged; tests skip cleanly where `bwrap` is unavailable as the existing ones do. The independent reviews check the protocol subset against the Git server, log-before-answer, the absence of answer content in the log, the bounds, the unchanged Git behaviour, and that nothing outside the scope changed.

## Withheld authority

No change outside the scope below; no change of any golden, pin or existing test expectation; no adapter, operator, Front Door, archive, prompt, declaration or Consumer Config change; no `.wfc/` change; no push, tag, release, integration or Runtime promotion.

## Default escalation

If the design and the code contradict each other in a way that changes the specified behaviour, or a case arises that CS-MD-1..14 and the plan do not cover, stop and say precisely where; do not choose silently. Otherwise finish so the gates pass.
