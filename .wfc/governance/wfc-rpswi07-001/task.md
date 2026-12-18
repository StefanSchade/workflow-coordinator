# RPS-WI-07: implementation of the accepted release-process-simplification plan

Implement Work Item **RPS-WI-07** exactly as the accepted plan specifies it: `docs/warm_storage/post-beta-planning/release-process-simplification/work-items.adoc` (anchor `#wi07`: goal, scope, acceptance, tests, documents, risks, the "Design decided here" notes), together with its "Common rules for every Work Item" (`#common`). The plan was independently reviewed and accepted on 2026-12-16 and is the implementation basis without a further planning round; its requirements `RPS-Rnn` in `docs/warm_storage/post-beta-planning/release-process-simplification/requirements.adoc`, the target process `target-process.adoc`, the binding `qualification-binding.adoc`, the rehearsal and test plan and the normative-impact list are the specification; read the entries your Work Item cites. The maintainer's commission of 2026-12-16 (`docs/warm_storage/post-beta-planning/release-process-simplification/inputs/maintainer-commission-2026-12-16.adoc`, nine decisions) is controlling where anything differs. Your Work Item's scope in the plan is the Commission scope; the plan's maintainer-reserved list (`README.adoc`, MR-1 to MR-9) is unchanged: you perform no push, tag, publication, provider call outside an offline fake, external-setting change, Runtime promotion, or weakening of a gate, trust boundary, scope ceiling, reviewer requirement or security control, and no real release.

## Operator notes for this Run

Closure automation per the plan: read-only verification through the injected readers of WI-04 (scripts/wfc_release_state.py, scripts/wfc_release_facts.py) with a bounded configurable retry window; cleanup removes exactly the entries of the WI-02 manifest, dry-run by default, and refuses any path outside the manifest, any Evidence or release evidence repository and any path outside the release scratch root; the generated release-record task follows the wfc-rel4-001 request (see .wfc/governance/wfc-rel4-001/ and docs/cold_storage/project_history/0.1.0b4/29-the-release-of-0-1-0b4.adoc for the fact classes). No network in tests, no real release, no push, tag or publication.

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
