# Context Sculpting slice CX4b -- WFC integration of the retrieval sidecar (G-3 to G-5, plan, documentation)

CX4 was split as the plan allows. **CX4a** (the server `retrieval_server.py` and G-2) is integrated on this line. This Commission is **CX4b**: it makes `retrievable` take effect. Implement it as specified in `docs/warm_storage/post-beta-planning/cold-storage-retrieval/epic-implementation-plan.adoc` (section `cx4`: the Scope items *Adapters G-3*, *`operator.py` G-4*, *`frontdoor/plan.py` and `frontdoor/lifecycle.py`*, *`frontdoor/archive.py` G-5*, *Documentation*; Non-scope; Effect on the Git sidecar; Acceptance criteria AC-CX4-2 (through the real operator wiring), AC-CX4-3, AC-CX4-4, AC-CX4-5, AC-CX4-6, AC-CX4-7; Test strategy) and in `architecture-and-design.adoc` (provider registration, the launch vectors for none / Git only / retrieval only / both, `_RetrievalScope` and its position, the context lines, `retrieval_not_initialized`, the plan display, the failure policy, archive rules). Read both sections, the settled decisions (CS-MD-1 to CS-MD-14, CS-ESC-1 decided (a), CS-ESC-2 deferred), CX1 to CX4a code already on this line (`execution_boundary.py`, `model.py` effective view, `retrieval.py`, `retrieval_server.py`, `git_read_server.py`) and every file you change, with tests and goldens, completely before writing.

## Decisions that bind this slice

* Simultaneous sidecars (CS-MD-10): a Git-only invocation keeps today's `git-read-mcp.json`, argument and bytes; any invocation with `wfc_retrieval` uses `wfc-mcp.json` with one entry per active server and one `--mcp-config=` argument; the Codex retrieval block is appended after the unchanged `git_read_arguments()`; no new launch-profile variant, no new reserved environment name.
* Failure policy as the Git sidecar (CS-MD-11, provisional); retrieval only under `bubblewrap` (CS-MD-3); retrieval reads committed objects at the Hop base through the CX3 core (CS-MD-6); call log without answer contents (CS-MD-12).
* **The Git-only path is protected:** Git-only argument vectors, settings, MCP file, relay bytes and call log are byte-identical; the existing launch goldens and the exact-argv conformance test pass **unchanged**; combined cases are added beside them. If an existing Git test or golden must change, stop and escalate.
* Without `retrievable` in any declaration everything is byte-identical (plan, prompt, grants, vectors, profile). The refusal `retrievable_not_available` is removed; every other refusal of CX2 stays (CS-ESC-2 deferred behaviour included; HIDDEN with `git_read` stays refused).
* Documentation: Operator Manual (the capability, its prerequisites as the capability's, its limits, committed content at the Hop base only, failure-mode entry `retrieval-not-initialized`, the limitation list, the guarantee wording of AC-CX2-7 with no confidentiality claim), the Agent Skill's setup and request references (keep additions compact; a separate skill curation follows later), the technical model, the release notes.

Non-scope: any change to `_GitReadScope`, the Git grant, the Git tools or a Git-only launch; HIDDEN with `git_read`; any Consumer Config key beyond what the plan names; the capability gaps CG-1..CG-5.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, `.ruff_cache`, scratch in the repository). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`, and never write into the repository; real-`bwrap` tests that need a throw-away directory use the test framework's temporary paths. The Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.

## Acceptance

AC-CX4-2 (through the real operator wiring with a fake provider) and AC-CX4-3 to AC-CX4-7 hold under the Coordinator's gates (`make lint`, `make docs-render`, `make test`); launch vectors for none, Git only, retrieval only and both, per provider, are exactly the design's with Git-only byte-identical; both scopes stop and record before the trusted commit and evidence; start verification and failure paths with one or both scopes; plan, refusals and context lines as designed; `retrieval.jsonl` archived, sockets, relays and MCP files not; real-`bwrap` tests skip cleanly where unavailable. The independent reviews check the byte identity of the Git-only path and of the no-`retrievable` path, the registration per provider, scope ordering and stop behaviour, archive rules, that no answer content reaches any record, documentation truth and that nothing outside the scope changed.

## Withheld authority

No change outside the scope below; no change of any golden, pin or existing test expectation of the Git-only or no-`retrievable` path; no `.wfc/` change; no push, tag, release, integration or Runtime promotion.

## Default escalation

If the design and the code contradict each other in a way that changes the specified behaviour, or a case arises that CS-MD-1..14 and the plan do not cover, stop and say precisely where; do not choose silently. Otherwise finish so the gates pass.
