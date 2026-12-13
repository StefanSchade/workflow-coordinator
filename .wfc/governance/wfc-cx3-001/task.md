# Context Sculpting slice CX3 -- retrieval core (`retrieval.py`), no MCP

Implement **exactly slice CX3** as specified in `docs/warm_storage/post-beta-planning/cold-storage-retrieval/epic-implementation-plan.adoc` (section `cx3`: Goal, Scope, Non-scope, Effect on the Git sidecar, Acceptance criteria AC-CX3-1 to AC-CX3-8, Test strategy) and in `architecture-and-design.adoc` (the retrieval mechanism, snapshot, classification, parsing subset, the six tools and their answer shape and reason codes, the limits table, G-0 and G-1). Read both sections, the settled decisions in `maintainer-decisions.adoc` (CS-MD-1 to CS-MD-14) and every file you change (`git_read.py`, `git_read_server.py`, their tests) completely before writing. Note that CX1 and CX2 are already integrated on this line.

## Decisions that bind this slice

* Retrieval reads **committed Git objects at the Hop base through the qualified confined Git runner**, never the mutable host worktree (CS-MD-6). In-memory snapshot per invocation, no persistent index; limits 128 MiB snapshot, 40,000 entries, 2 MiB per text document, 60 s snapshot build, 30 s per request, central typed limits in one place; provider response limits unchanged (CS-MD-9). Tools `context`, `list`, `find`, `search`, `outline`, `read` on direct paths; no regex, no reference graph (CS-MD-8).
* **G-1 is additive and the Git read behaviour is protected** (CS-MD-7): every existing Git read test passes **unchanged**; add a test that pins `_run_git`'s argument vector, environment, standard input and bounds to today's. If an existing Git test must change, stop and escalate.
* No MCP, no socket, no process other than Git, no call-log writing, no configuration, no adapter or operator wiring in this slice. No change of any golden or pin.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, `.ruff_cache`, scratch in the repository). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`, and never write into the repository; real-`bwrap` tests that need a throw-away directory use the test framework's temporary paths. The Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.

## Acceptance

AC-CX3-1 to AC-CX3-8 of the plan hold under the Coordinator's gates (`make lint`, `make docs-render`, `make test`); unit and integration tests with real temporary repositories, real Git and real `bwrap` (skipping cleanly where unavailable, like the existing tests); the technical-model retrieval section is written factually. The independent reviews check each AC against the design, that nothing outside a served root or inside an excluded sub-path is ever answered or confirmed, the byte-identical Git runner behaviour, the limits and refusals by name, and that nothing outside the scope changed.

## Withheld authority

No change outside the scope below; no change of any golden, pin or existing test expectation; no MCP, sidecar-process, adapter, operator, prompt, declaration or Consumer Config change; no `.wfc/` change; no push, tag, release, integration or Runtime promotion.

## Default escalation

If the design and the code contradict each other in a way that changes the specified behaviour, or a case arises that CS-MD-1..14 and the plan do not cover, stop and say precisely where; do not choose silently. Otherwise finish so the gates pass.
