# GM-S4a: declaration of generic MCP services (no dispatch)

Implement the declaration half **GM-S4a** of slice GM-S4 exactly as the existing, independently reviewed plan states it: `docs/warm_storage/post-beta-planning/generic-mcp-integration/implementation-slices.adoc#gm-s4` (read the whole slice, but implement only "GM-S4a, declaration"), design in `generic-mcp-integration.adoc` (declaration, availability matrix, GM-Q-2/3/5 as recorded in `docs/backlog/FTR-WFC-CAPABILITY-AVAILABILITY-POLICY.adoc`), requirements in `docs/backlog/FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE.adoc`, the contract `shared-integration-contract.adoc`. Follow how the existing declarations of Git read and retrieval were done (Consumer Config parse, execution-envelope pinning, `wfc plan` display, plan-time refusals by name, `direct` inert) -- study `commissioning.py`, `model.py`, `serialization.py`, `execution_boundary.py`, the plan display and their tests; mirror the pattern, do not invent a new one. The inert bridge of GM-S3 (`mcp_bridge.py`, `mcp_bridge_client.py`) stays untouched and unimported.

## Task

1. Consumer Config facts per service: service name, address, transport, tools, phases, per-call timeout, credential reference, argument logging; validated with named refusals. The Commission's required availability per phase. All pinned in the execution envelope.
2. `wfc plan` display of the declaration (never a secret value; the credential only by reference).
3. Plan-time refusals by name: a required service not authorized for the phase; a credential reference outside the reserved prefix (GM-Q-5); a service name WFC reserves; plus the malformed-declaration cases the existing pattern refuses by name.
4. Inert and shown under `direct`; nothing is started, registered or dispatched.
5. Tests for every refusal and for the pinning; launches **without** a declared service byte-identical (envelope digest, plan output, provider launch goldens); update the owning documentation in the same Run as the repository's docs-sync rule requires (operator manual, technical model, release notes, the FTR and GM-S4 status lines, dated). If the docs-sync rule requires a change under `agent_skill`, make it; the skill's installation stays the maintainer's.

## Out of scope
The dispatch-frame scope, the probe, the availability matrix at dispatch, provider registration, context lines, diagnostics, archive entry, recovery mapping (that is GM-S4b); the optional digest pin and per-service argument-logging setting may be limited to declared-and-pinned facts if the plan marks them deferrable (record that); any change of Git read or retrieval behaviour; live provider runs; the contract text; any real external service. Existing tests are changed only where a documented, deliberate pin of the plan or envelope shape must name the new declaration -- never to weaken one; list each such change in the handoff.

## Rules
**Bytecode:** two predecessor Runs stopped (`mechanical_preemption`) on Git-ignored `__pycache__` state under a writable grant: the first because bytecode files were modified, the second because the Worker deleted them. Never delete or touch any `__pycache__` or other ignored file; run every Python and pytest command as `PYTHONDONTWRITEBYTECODE=1 python -B ... -p no:cacheprovider`. The grants under `src/workflow_coordinator/frontdoor` are now file-exact (`plan.py`, `config.py`, `lifecycle.py`, `request.py`, `emit_request.py`); if the slice needs another `frontdoor` file, stop and name it.

Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (set `PYTHONDONTWRITEBYTECODE=1`). Trusted evidence: `make lint`, `make docs-render`, `make test`. Where an acceptance point cannot be met inside scope, stop and say precisely which.

## Acceptance

Declaration, pinning, plan display and every named refusal present and tested; no secret value stored or shown; launches without a service byte-identical; inert under direct; no dispatch behaviour; docs updated; suite green; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, Runtime promotion, change outside the scope, integration into main, skill installation, or authorization of another slice.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the declaration cannot be implemented as written, and say precisely where.
