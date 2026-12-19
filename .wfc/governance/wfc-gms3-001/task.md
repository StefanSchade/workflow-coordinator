# GM-S3: the generic MCP bridge core (inert)

Implement slice **GM-S3** exactly as the existing, independently reviewed plan states it: `docs/warm_storage/post-beta-planning/generic-mcp-integration/implementation-slices.adoc#gm-s3`, design in `generic-mcp-integration.adoc#bridge` and the sections it links (errors, availability matrix, six facts, limits, `service_calls_failed` / `service_lost` per GM-Q-1 R3), requirements in `docs/backlog/FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE.adoc` and `FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION.adoc`, the contract `shared-integration-contract.adoc` (draft `1.0-draft.1`, reviewed in `gm-s0-record.adoc`), the client findings of `gm-s0-part-b-record.adoc` (read what it states for C1 versus C2, the event-stream answer form, the session header; choose C1 or C2 as the slice allows and record why), the reference server and conformance cases of GM-S2 under `tests/mcp_reference_server/` (test against it; do not change it), and the shared sidecar mechanics of GM-S1 in `src/workflow_coordinator/mcp_sidecar_common.py` (reuse; do not change it). No new design beyond what the plan leaves to this slice.

## Task

1. The bridge as **inert library code**: new modules `src/workflow_coordinator/mcp_bridge_client.py` (the MCP client for the contract's profile, standard library only: session start at bridge start, tool list, call, error mapping, event-stream and JSON answer forms, bearer token header) and `src/workflow_coordinator/mcp_bridge.py` (start probe with its four outcomes; bounding, freezing and digesting the tool surface; call handling with the limits; the error classes; the call-log lines including the six facts' records -- call counts with zero, counts by class, the loss fact with its basis; the optional correlation identifier; the credential held in memory only, handed over by a scope that does not exist yet). Nothing imports or starts them: no adapter, operator, configuration, Consumer Config, `wfc plan` or execution-envelope change; the capability is unreachable.
2. Answer in a short design note `gm-s3-design-note.adoc` the questions the slice assigns to it: KS-Q-6 (does the bridge run confined) and KS-Q-9 (one process for all services; the log's shape); state the C1/C2 choice and the client's size.
3. Tests, offline against the reference server (new files only): every row of the error classification, each class distinct, an availability failure never reported as an authorization failure; the six facts recorded as specified including "no call made" and "loss not observed"; each call logged before it is answered, and a log that cannot be written stops all further answers; limits enforced independent of the service (oversized answer, slow answer, oversized surface, oversized body); a planted token appears in no log line, diagnostic, error text or output of any test (a test searches all of them); no service-specific name, tool or branch in the code (GM-R14). Register the new modules in `tests/architecture/test_package_boundaries.py` only as far as that test requires.
4. Update the status lines of the FTRs and GM-S3 in `implementation-slices.adoc` (dated; no historical record changed).

## Out of scope
Any adapter, operator, `.wfc` configuration, Consumer Config, plan, envelope or skill change; any other existing source file or existing test; the contract text (list proposed changes as proposals in the design note); live provider runs; any real external service; network beyond loopback; any change of the reference server or of `mcp_sidecar_common.py`.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (set `PYTHONDONTWRITEBYTECODE=1`); no flaky tests (ephemeral ports, bounded waits, no timing chance). Trusted evidence: `make lint`, `make docs-render`, `make test`. Where an acceptance point cannot be met inside scope, stop and say precisely which.

## Acceptance

As the slice lists: error classification tested and distinct; the six facts recorded; log before answer; limits independent of the service; planted token nowhere; no service-specific code; no adapter, operator or configuration change; offline qualification against the reference server; the suite stays green and no existing test is changed; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, Runtime promotion, change outside the scope, integration into main, release of a contract version, or authorization of another slice.

## Default escalation

Record an uncertainty in the design note with a recommendation and continue; stop only if the slice cannot be implemented as written, and say precisely where.
