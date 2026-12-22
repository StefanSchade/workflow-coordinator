# QW5 design: deterministic handover of the resolved execution plan from preparation to authorization and execution

Design work for the final solution of the execution-binding-drift defect class (backlog record `docs/backlog/BUG-WFC-EXECUTION-BINDING-DRIFT.adoc`, plan `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw5-execution-binding-drift.adoc` and its review `qw-broad-review.adoc`; forensic evidence staged under `build/wfc/inputs/`, digests in `build/wfc/inputs/SHA256SUMS`, provenance in `PROVENANCE.txt`). This is design, not implementation: no source or test change. Step 0: open one file from each staged directory and stop at once with an escalation of kind `prerequisite` if one is not readable.

## Successor context
This Commission continues `wfc-qw5d-001`. Its Hop H001 produced the design documents now in this checkout (accepted by neither review yet). Its Hop H002 found one imprecise claim in `design.adoc` (the callers of `resolve_execution`: two callers, `_compile` and the preview at `plan.py:936`) and wrote the correction, which was not committed because the Run stopped on an unrelated flaky test (`tests/unit/test_git_read_server.py::test_one_client_at_a_time_reconnection_and_the_connection_cap`, a Unix-socket concurrency case that passed on this base). The correction is staged as `build/wfc/inputs/prior-candidate/H002-correction.patch`: verify it against source and apply it. Then re-check the design once more against source, address anything the independent review finds, and keep everything else as it is. If `make test` fails on exactly that sidecar case, say so in the handoff as an unrelated, probably load-dependent flake and do not touch source or tests.

## Maintainer position (binding)
The plan's analysis is accepted. Determinism inside the Run stays unchanged. The fault source is the handover between the preparation of the Commission and its actual authorization and execution. E1 (the output correction in `wfc request`) is released for implementation separately and is not part of this design. For the final solution there is a reservation: an optional `--expect-execution-envelope` parameter can be forgotten by the probabilistically working Coordinator exactly like the execution overrides that must be repeated today, so the original defect class would not be eliminated; and a digest alone allows no field-exact diagnosis when the originally expected binding is not available. The goal is a deterministic handover, not the displacement of a repeatedly observed agent failure onto another optional CLI parameter. The final mechanism is not prescribed; prefer a small, well isolated solution.

## Task
Develop the final design and decide between alternatives, investigating at least:
1. the reliable handover of an already deterministically resolved execution plan to the actual execution;
2. the possible use of a separate, consumable execution-plan artifact (what it contains, who writes and who consumes it, pinning/digest, single use or reuse, where it lives relative to the Request, its trust level, staleness, and what happens when it is absent);
3. preserving the conceptual separation between the factual Request (closed, execution-free grammar) and the operational execution authorization;
4. handling deliberate changes versus accidental drift (for instance a re-plan with changed overrides, a changed Config, a changed runtime default): how the operator states intent, and what is refused by default;
5. field-exact, traceable diagnosis of deviations (phase, field, both values, deciding layer on each side), also when only a digest or no original is available;
6. the financial and qualitative consequences of the defect class documented in the backlog record (cases A to D), and which fields are the sharp edge (`access`, `max_budget_usd`, `model`, `reasoning`);
7. the interplay with `wfc resume` and the continuation callers (no new execution input), with `--yes`, and with the existing `_authorize` path and journal;
8. regression risk and byte-compatibility for existing requests and Run documents;
9. the open questions 1 to 5 of the backlog record and the plan's decision D5 (default refusal for `access`/`max_budget_usd`), answered or turned into explicit maintainer decisions.

Deliver: alternatives with a decision and rationale; the selected mechanism in implementation-ready form (file-exact scope, element split into slices, acceptance criteria, test and qualification strategy, effort and regression risk, order); what must be decided by the maintainer because it changes the authorization architecture, stated as precise questions with a recommendation. If a substantial decision about the existing authorization architecture is needed, say so plainly rather than deciding it. Label claims as in the planning package (`[V]` verified in source, `[M]` measured, `[P]` proposal).

## Output
Directory `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw5-handover-design/`: `README.adoc` (summary, decision, maintainer questions), `design.adoc` (alternatives, mechanism, diagnostics), `implementation-slices.adoc` (scope, acceptance, tests, order). Dense; no document above 350 lines; do not repeat the plan.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. Trusted evidence: `make lint`, `make docs-render`, `make test`. Reviewers always write the review artifact, also when they escalate; blocking Findings only for defects that would make the design unsound or unimplementable.

## Acceptance

Every product statement is verified in source at the base commit; alternatives are weighed honestly including the maintainer's reservation; the selected mechanism closes the forgetting failure mode or states exactly what remains; slices are implementation-ready; maintainer questions are precise; no implementation was done.

## Withheld authority

No push, tag, release, publication, external-setting change, Runtime promotion, skill installation, integration into main, implementation or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the design cannot be completed inside scope and say precisely why.
