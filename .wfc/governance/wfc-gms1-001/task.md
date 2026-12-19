# GM-S1: behaviour-preserving extraction of the shared MCP sidecar mechanics

Implement slice **GM-S1** exactly as the existing, independently reviewed plan states it: `docs/warm_storage/post-beta-planning/generic-mcp-integration/implementation-slices.adoc#gm-s1`, owned by `docs/backlog/FTR-WFC-MCP-SHARED-SIDECAR-REFACTORING.adoc`, design in `generic-mcp-integration.adoc#path` (path G-b in its narrowest form; read the table of mechanisms there and `gm-s0-record.adoc`). No new design, no registry, plugin type or declarative sidecar definition, no bridge code.

## Task

1. **Pins first.** Before moving code, make sure the behaviour to preserve is pinned: the launch argument goldens of both providers for no sidecar, Git read only, retrieval only and both; the lifecycle order of both existing scopes (`operator._GitReadScope`, `operator._RetrievalScope`: start, ready, lifeline, stop, read-back, stop record, start verification); call-log, context-line, limit and failure-policy behaviour. Existing tests that already pin a point stay untouched; add new tests only in `tests/unit/test_mcp_sidecar_common.py`. Existing tests are not in scope and must pass unchanged, not weakened, deleted or re-recorded.
2. **Extract**: the Git-free transport and framing of the two server modules into a neutral module `src/workflow_coordinator/mcp_sidecar_common.py`; one lifecycle implementation for the two dispatch-frame scopes, parameterized by a small typed description of what differs; a sequence of endpoints in both adapters with the registration written once. Nothing of the semantics moves; module attributes that existing tests or other modules reference keep their names (re-export where needed).
3. Register the new module in `tests/architecture/test_package_boundaries.py` only if that test requires it, and update the status lines of the FTR and of GM-S1 in `implementation-slices.adoc` (dated; no historical record changed).

## Out of scope
Any change of semantics, grants, tools, limits, logs, context lines or failure policies (MD-11, CS-MD-11); any file outside the scope; any existing test; any bridge code; any change visible to a consumer; live provider runs (qualification is offline; the live exercise is GM-L).

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (set `PYTHONDONTWRITEBYTECODE=1`). Trusted evidence: `make lint`, `make docs-render`, `make test`. Where a scope or an acceptance point cannot be met without touching an existing test or out-of-scope file, stop and say precisely which.

## Acceptance

Every existing test passes unchanged; launch goldens of both providers byte-identical for no sidecar, Git read only, retrieval only and both; call logs `git-read.jsonl` and `retrieval.jsonl`, context lines, limits and failure policy unchanged; new unit tests pin the shared lifecycle order for both parameterizations; no registry, plugin type or declarative sidecar definition; architecture tests pass; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, Runtime promotion, change outside the scope, integration into main, or authorization of another slice.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the extraction cannot be done behaviour-preservingly inside scope, and say precisely why.
