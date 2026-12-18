# RPS-WI-09: implementation of the accepted release-process-simplification plan

Implement Work Item **RPS-WI-09** exactly as the accepted plan specifies it: `docs/warm_storage/post-beta-planning/release-process-simplification/work-items.adoc` (anchor `#wi09`: goal, scope, acceptance, tests, documents, risks, the "Design decided here" notes), together with its "Common rules for every Work Item" (`#common`). The plan was independently reviewed and accepted on 2026-12-16 and is the implementation basis without a further planning round; its requirements `RPS-Rnn` in `docs/warm_storage/post-beta-planning/release-process-simplification/requirements.adoc`, the target process `target-process.adoc`, the binding `qualification-binding.adoc`, the rehearsal and test plan and the normative-impact list are the specification; read the entries your Work Item cites. The maintainer's commission of 2026-12-16 (`docs/warm_storage/post-beta-planning/release-process-simplification/inputs/maintainer-commission-2026-12-16.adoc`, nine decisions) is controlling where anything differs. Your Work Item's scope in the plan is the Commission scope; the plan's maintainer-reserved list (`README.adoc`, MR-1 to MR-9) is unchanged: you perform no push, tag, publication, provider call outside an offline fake, external-setting change, Runtime promotion, or weakening of a gate, trust boundary, scope ceiling, reviewer requirement or security control, and no real release.

## Operator notes for this Run

RPS-WI-01 to WI-08 are integrated on main. Drive the rehearsal against the merged tools (scripts/wfc_release_*.py, the Makefile targets, the switched-over release.yml read as data) with local fixtures only; no network, no provider, no real release, tag, push or setting change. Follow rehearsal-and-test-plan.adoc: S00 to S16 and every fault of the injection list; the record states what was and was not proven and names the residual assumptions [X].

This is the successor of the Commission wfc-rpswi09-001, whose first Hop stopped on an exhausted API credit balance (no review, no gates, nothing committed). Its partial candidate is available as untrusted input under docs/warm_storage/post-beta-planning/release-process-simplification/inputs/wi09-attempt1-candidate/ (README.adoc there; the test, fixture README and timeline as .txt copies). You may use it as a starting point, but you verify, complete and own the result; it has never run a gate or been reviewed. The scope, acceptance and hop budget are unchanged.

## Rules for your Hops

* Implement with tests (offline, no network, no provider; fakes and fixtures as the plan states); do not weaken or delete an existing test; the existing tests of the touched modules stay green.
* Follow the repository's conventions (`docs/developer_guide/ch03_engineering_conventions.adoc`, the Front Door docs-sync rule where the plan names it); update the owning documentation in the same Run as the plan says for this Work Item.
* Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (set `PYTHONDONTWRITEBYTECODE=1`; no stray build output).
* The trusted evidence is `make lint`, `make docs-render` and `make test`; run them before you finish.

## Acceptance

The Work Item's acceptance criteria and tests of the plan hold; the touched documents are updated; no other file changed; the trusted evidence passes. The independent review checks the implementation against the Work Item and the cited requirements, the tests against the acceptance criteria, that no gate or control is weakened, and that the reserved decisions are respected.

## Withheld authority

No change outside the Commission scope; no push, tag, release, publication, external-setting change, Runtime promotion, integration into main or authorization of another Work Item.

## Default escalation

Record an uncertainty or a plan inconsistency in your handoff with a recommendation and continue with the rest of the Work Item; stop only if the plan cannot be implemented as written, and say precisely where.
