# RPS-WI-06: implementation of the accepted release-process-simplification plan

Implement Work Item **RPS-WI-06** exactly as the accepted plan specifies it: `docs/warm_storage/post-beta-planning/release-process-simplification/work-items.adoc` (anchor `#wi06`: goal, scope, acceptance, tests, documents, risks, the "Design decided here" notes), together with its "Common rules for every Work Item" (`#common`). The plan was independently reviewed and accepted on 2026-12-16 and is the implementation basis without a further planning round; its requirements `RPS-Rnn` in `docs/warm_storage/post-beta-planning/release-process-simplification/requirements.adoc`, the target process `target-process.adoc`, the binding `qualification-binding.adoc`, the rehearsal and test plan and the normative-impact list are the specification; read the entries your Work Item cites. The maintainer's commission of 2026-12-16 (`docs/warm_storage/post-beta-planning/release-process-simplification/inputs/maintainer-commission-2026-12-16.adoc`, nine decisions) is controlling where anything differs. Your Work Item's scope in the plan is the Commission scope; the plan's maintainer-reserved list (`README.adoc`, MR-1 to MR-9) is unchanged: you perform no push, tag, publication, provider call outside an offline fake, external-setting change, Runtime promotion, or weakening of a gate, trust boundary, scope ceiling, reviewer requirement or security control, and no real release.

## Operator notes for this Run

This is the only Work Item allowed to touch .github/workflows/release.yml; the file-exact scope-ceiling entry for it exists only in the worktree-local base commit and is never integrated (maintainer standing authorization 2026-11-25). RPS-WI-01 to WI-05 and WI-07 are integrated on main; use their real tool interfaces (scripts/wfc_release_gate.py, wfc_release_closure.py, wfc_release_q1.py, the release-state inspector) when you write the pipeline wiring and chapter 4. Nothing is pushed; the GitHub credential (MR-3) is provisioned by the maintainer before real operation; describe it, do not create it.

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

## Scope amendment (maintainer decision, this session)

`tests/unit/test_release_tooling.py` is added to this Commission's scope, solely to adapt the two `release-preflight` order tests to the new final Q1-probe step (`$(MAKE) release-q1-probe` as the last preflight line, per the Work Item). No test may be weakened or deleted; the order assertions must cover the new step. An earlier attempt failed `make test` exactly there.
