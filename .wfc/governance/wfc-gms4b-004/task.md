# GM-S4b: dispatch of generic MCP services

Implement the dispatch half **GM-S4b** of slice GM-S4 exactly as the existing, independently reviewed plan states it: `docs/warm_storage/post-beta-planning/generic-mcp-integration/implementation-slices.adoc#gm-s4` ("GM-S4b, dispatch" and the slice's Acceptance), design in `generic-mcp-integration.adoc` (bridge shape, availability matrix, the six facts, `service_calls_failed` and `service_lost` as decided in `docs/backlog/FTR-WFC-CAPABILITY-AVAILABILITY-POLICY.adoc#decisions-2026-12-17`: GM-Q-1 R3, GM-Q-2, GM-Q-3, GM-Q-5), the requirements in `docs/backlog/FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE.adoc`, the contract. The declaration (GM-S4a: Consumer Config facts, envelope pinning, plan display, plan-time refusals; `tests/unit/test_mcp_service_declaration.py`), the inert bridge (GM-S3: `mcp_bridge.py`, `mcp_bridge_client.py`, `gm-s3-design-note.adoc`), the shared sidecar mechanics (GM-S1: `mcp_sidecar_common.py` and the parameterized lifecycle in `operator.py`) and the reference server (GM-S2: `tests/mcp_reference_server/`) are integrated; build on them and follow how the Git read and retrieval sidecars are dispatched. No new design beyond what the plan leaves to this slice.

## Task

1. The dispatch-frame scope for the bridge on the shared lifecycle (one bridge process per provider invocation; the credential handed over from the declared reference by the scope, held in memory only), the probe at dispatch and the availability matrix as decided (optional and required), registration for both providers beside the existing endpoints (tools appear as `mcp__<service>__<tool>`), the factual context lines without the requirement and without any request to use a service (GM-R15), the `start` and `stop` lines, the diagnostics `service_calls_failed` and `service_lost` as decided (recorded facts, never a stop under R3), the archive entry (the call log kept by `wfc archive`), the not-started refusals mapped onto the recovery classes (KS-Q-7, answered from the recovery code), and the projection of facts into a later reviewing Hop if GM-Q-2 was answered yes (read the record).
2. The slice's Acceptance, each as a test: launches without a bridged service byte-identical for both providers and all Git read and retrieval tests unchanged; every row of the availability matrix for optional and required; a required service delivered and never called gives a normal outcome with no diagnostic; calls-failed and service-lost give the decided records and diagnostics and never a stop; the context lines name no requirement; `direct` inert and shown; the call log kept by archive. Offline: reference server and launch goldens for both providers (no live provider run: that is GM-L).
3. Update the owning documentation in the same Run (operator manual, technical model, release notes, the FTRs and GM-S4 status lines, dated; no historical record changed). The optional digest pin and the per-service argument-logging setting may stay deferred as the plan allows; record that.

## Out of scope
Live provider runs and live qualification (GM-L), the contract text, any change of Git read or retrieval behaviour, any real external service, the skill's installation, GM-S5, GM-S6, GM-C. Existing tests change only where a documented pin must name the new capability, never to weaken one; list each such change in the handoff.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; never delete or touch any `__pycache__` or other Git-ignored file; run every Python and pytest command as `PYTHONDONTWRITEBYTECODE=1 python -B ... -p no:cacheprovider`. The Python grants are file-exact on purpose (predecessor Runs stopped on bytecode under directory grants); if the slice needs another source file, stop and name it. Trusted evidence: `make lint`, `make docs-render`, `make test`. Where an acceptance point cannot be met inside scope, stop and say precisely which.

## Acceptance

As the slice lists and as in Task 2; no secret value in any log, diagnostic or output (test searches them); the suite stays green; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, Runtime promotion, change outside the scope, integration into main, skill installation, release of a contract version, or authorization of another slice.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the dispatch cannot be implemented as written, and say precisely where.


== Successor note

This Commission continues `wfc-gms4b-001`, whose two Hops are on the base branch; continue from that state, do not redo it. The predecessor stopped on bytecode created under the directory grant `tests`; the test grants are now file-exact. If a test file not listed is needed, stop and name it.
