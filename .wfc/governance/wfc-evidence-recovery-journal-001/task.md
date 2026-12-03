# Verify and harden existing journal write durability

Investigate the actual existing lifecycle journal implementation src/workflow_coordinator/frontdoor/journal.py and its tests as the explicit maintainer prerequisite before considering reuse for R-2 Hop persistence. Verify whether os.write can return a short count and how a truncated final frame behaves if a later record is appended; reproduce before modifying. If verified, fix the bounded journal implementation so complete valid records are not silently lost after short writes, interruptions, no-progress writes, torn tails or append after an incomplete record; fail closed on ambiguous or corrupt complete records. Preserve valid existing journal bytes/read compatibility, ordering, external API, checkout locking assumptions, and current lifecycle semantics. Distinguish process crash from power-loss guarantees, keep writes and any necessary repair under the existing exclusive ownership contract, never discard valid records or silently skip corruption. Specify and test actual write/flush/fsync ordering and directory durability, partial/interrupted writes, zero progress, exceptions, torn header/body/newline followed by append, complete digest/JSON corruption, repeated recovery, and real process interruption where practical. Do not claim unsimulated power-loss tests. This slice is existing-journal hardening only: no Hop journal record types, no R-2 design, no change to dispatch or run.json authority. Add focused regression tests in the scoped existing journal test file and/or the dedicated new test file. If correctness requires wider architectural changes, changes outside scope or a new trust decision, stop rather than improvise. Independently security-review the full change. Do not mutate Git; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-JOURNAL-001 and actual Hop ID in subject.

## Acceptance

Existing journal behavior is reproducibly characterized, real defects are corrected without data loss or weakening corruption detection, crash/durability tests and full declared gates pass, and an independent Broad Review accepts. No Hop record schema is decided.

## Withheld authority

No R-2 implementation, no new journal record types, no change to existing program semantics, no config, Runtime promotion, push, tag, release, main integration or Git mutations by agent.

## Default escalation

Stop on genuinely necessary out-of-scope work, security/compatibility uncertainty, or inability to demonstrate correctness.
