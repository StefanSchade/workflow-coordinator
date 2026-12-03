# Persistence and recovery architecture checkpoint

Produce a short, testable architecture decision analysis in docs/warm_storage/post-beta-planning/evidence-recovery-v2/persistence-checkpoint.adoc, grounded in the second architecture plan, accepted S-1 tests and both independent review records in this dossier, plus actual current source. Do not write a third comprehensive study or duplicate the plan. Distinguish facts established by committed tests, reviewer experiments and code reading; in particular real front-door-launched engine death with end-to-end resume remains unproven, and some test shapes differ from admitted profiles. Respect the user's preferred direction but identify genuinely unresolved, materially significant choices rather than silently deciding them.

Compare (1) run.json with durable pending-Hop state, (2) extending the existing dispatch marker, (3) a separate append-only Hop journal reusing existing journal machinery. Identify authoritative state versus projections, additional durable truth and consistency rules; recommend the smallest model that actually meets crash consistency, or explicitly say when the tradeoff remains non-obvious. Specify testable ordering for atomic writes, flush/fsync and parent-directory durability, including Git-commit versus persisted-state window. Define exact verifiable conditions for reconciling an existing trusted commit or completing prepared commit intent, handling ambiguity fail-closed. Define process liveness and descendant proof before retry, and safe / unproven / forbidden repetition of Evidence including external side effects. Preserve no duplicate agent invocation or commit, no invented success, finding authority, bounded retries, robust@v1 semantics, no new consumer bookkeeping commits and no unauthorized scope expansion. Map concrete code paths and S-1 evidence, record assumptions and missing end-to-end proofs. Provide explicit options and consequences for architecture/security choices needing the maintainer; no irreversible choice masquerading as accepted. Identify R-1/S-2 independent work that can proceed without prejudging unresolved R-2/R-3 decisions. Do not change product, tests or existing plan. No Git mutations by agent; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-CHECKPOINT-001 and actual Hop ID in subject.

## Acceptance

A concise evidence-grounded checkpoint compares the three persistence models and specifies testable durability, commit reconciliation, process-liveness and repeatability contracts or identifies missing decisions. Scope and declared gates pass; no product changes.

## Withheld authority

No Python, tests, configuration, Runtime, existing plan or other files; no push, tag, release, promotion, main integration or Git mutations by agent.

## Default escalation

Report unresolved decisions in the artifact; stop if an essential source cannot be read.
