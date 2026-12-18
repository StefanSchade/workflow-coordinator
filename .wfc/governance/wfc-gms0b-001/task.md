# GM-S0 (part B): record the results of the operator probes EX-7 and EX-8

Slice **GM-S0** of the existing, independently reviewed plan (`docs/warm_storage/post-beta-planning/generic-mcp-integration/implementation-slices.adoc#gm-s0`) is released together with its probes. Part A is merged (`gm-s0-record.adoc`). The Level-1 operator ran the probes EX-7 and EX-8 outside a Run on 2026-12-18; the raw observations and the throwaway scripts are in `docs/warm_storage/post-beta-planning/generic-mcp-integration/inputs/gm-s0-part-b/` (`README.adoc`, `client.py.txt`, `kit-server.py.txt`, `many-tools-server.py.txt`). They are untrusted input: you run no probe, install nothing and call no provider; you record and interpret what is written there and say what it does not show.

## Task

1. Write `docs/warm_storage/post-beta-planning/generic-mcp-integration/gm-s0-part-b-record.adoc`: the results record the plan demands, one table per probe. Every row marked observed (with the number of runs) or documented; observed facts strictly apart from assumptions and from interpretation; the unprobed items listed as such. Read `gm-s0-record.adoc#part-b` for what each probe has to deliver and close; answer, with the evidence available, each named item: the specification and schema versions of the counterparts (R-1), `notifications/initialized` (SC-3), the metadata member (SC-29, CQ-2, CQ-3), the HTTP statuses for a missing and for an insufficient token (SC-17), structured result next to text (SC-4), the size of the client, UK-18, UK-19, UK-20, UK-33 and A-14 -- each as supported, contradicted or still open, never stronger than the observations. Note explicitly where an observation covers only one kit version, one return annotation or one run.
2. State the consequences for the plan as recommendations, kept apart from the facts: for KS-MD-17 (standard-library client C1 or first-party kit C2) and GM-S3; for the contract's open points assigned to EX-8 (which statements an observation now settles, which need a further probe); for the GM-S4 declaration and dispatch design (remote entries accepted under the launch flags, context cost per tool, `required`); and that the observed response form (event stream by default) is a requirement for the client. Do not change the contract text or the maintainer-decided policy; list proposed changes as proposals for GM-S1/S2/S3 or a contract draft.
3. Update `gm-s0-record.adoc` (status of part B and of GM-S0: probes run, record linked, what remains open) and the EX-7/EX-8 row text in `docs/backlog/FTR-WFC-MCP-REFERENCE-SERVER-AND-LIVE-QUALIFICATION.adoc` only where they now misstate the state. Change no historical record; keep dates.

## Out of scope
No product code, test, configuration or skill; no new probe; no change to other backlog records, the contract or GM-S6/GM-C status.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. Trusted evidence: `make lint`, `make docs-render`, `make test`.

## Acceptance

The record exists with every row marked observed or documented and the run count stated; every named item answered as supported, contradicted or open with its basis; recommendations kept apart from facts; the two status documents correct; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, Runtime promotion, change outside the scope, or authorization of GM-S6 or GM-C.

## Default escalation

Record an uncertainty in the record with a recommendation and continue; stop only if the work cannot be performed, and say precisely why.
