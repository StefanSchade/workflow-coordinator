# GM-S2: reference MCP server and conformance cases

Implement slice **GM-S2** exactly as the existing, independently reviewed plan states it: `docs/warm_storage/post-beta-planning/generic-mcp-integration/implementation-slices.adoc#gm-s2`, owned by `docs/backlog/FTR-WFC-MCP-REFERENCE-SERVER-AND-LIVE-QUALIFICATION.adoc`; design in `generic-mcp-integration.adoc#reference-server`, the contract and its conformance cases CC-1 to CC-10 in `shared-integration-contract.adoc#conformance` (draft `1.0-draft.1`, reviewed in `gm-s0-record.adoc#contract-review`), the observed facts about real kit servers in `gm-s0-part-b-record.adoc` (use them as counterexamples for the profile, not as the profile). No new design, no bridge code, no WFC configuration.

## Task

1. A small MCP server over HTTP on the **loopback interface only**, as test support code under the new directory `tests/mcp_reference_server/` (a test-support package, never shipped, never started by WFC), **standard library only** (no new runtime or dev dependency). Deterministic tools as the slice lists: fixed text; echo; answer of a requested size; wait a requested time; fail with a requested class; reject a missing or wrong token; change the surface on request; drop the session after a requested number of calls; answer every call with a requested failure class while staying connected; record a received correlation identifier and return its own request identifier; return reference strings; return non-text content; report a contract and server version. Every failure mode is selected by a request argument or a test fixture, never by timing chance.
2. The contract's conformance cases CC-1 to CC-10 as tests that run against it (offline, in the repository's normal test run, using a standard-library client; keep the cases in a form a service can run in its own repository without WFC, SC-38). Fix from the reference server the contract's open values that the slice assigns to it (CQ-6, and the others `gm-s0-record.adoc` assigns to GM-S2); you may not change the contract: list a proposed contract change as a proposal in the FTR.
3. Update the status lines of the FTR and GM-S2 in `implementation-slices.adoc` (dated; no historical record changed).

## Out of scope
Product code under `src/`, existing tests, the contract text, the live qualification (GM-L), any bridge code, any WFC configuration, any network beyond loopback, any real external service.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (set `PYTHONDONTWRITEBYTECODE=1`); tests must not leave listening sockets, threads or processes and must not be flaky (ephemeral ports, bounded waits, fixed seeds). Trusted evidence: `make lint`, `make docs-render`, `make test`. Where a conformance case cannot be implemented as the contract is written, record it with the reason and a proposal and continue.

## Acceptance

The reference server passes CC-1 to CC-10; it binds the loopback interface only and makes no outbound connection; it adds no runtime dependency; every failure mode is selected by a request argument or fixture; the suite stays green and no existing test is changed; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, Runtime promotion, change outside the scope, integration into main, release of a contract version, or authorization of another slice.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the slice cannot be implemented as written, and say precisely where.
