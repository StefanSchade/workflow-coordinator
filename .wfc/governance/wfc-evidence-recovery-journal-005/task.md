# Ensure consistent journal reads during tail repair

Inspect the existing lifecycle journal and the N9 observation in docs/warm_storage/post-beta-planning/evidence-recovery-v2/journal-broad-review.adoc. Reproduce concurrent read_all during repair of a torn tail and determine whether readers can observe inconsistent data. Fix the issue minimally if confirmed, preserving fail-closed detection of genuine corruption, existing record format, crash durability and writer locking. Avoid deadlocks, including nested reads during append; test actual concurrent processes, repair, genuine corruption and lock release. Investigate the prior intermittent test_append_repairs_a_preexisting_torn_tail_before_writing_a_new_record baseline failure and document any supported finding without speculation. No new hop-journal schema or recovery policy. Independent broad review must assess safety, compatibility and liveness. Do not mutate Git; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-JOURNAL-005 and actual Hop ID in subject.

## Acceptance

Concurrent journal reads and repair are consistent, genuine corruption still fails closed, focused regression tests and declared gates pass, and independent broad review accepts. Report limitations honestly.

## Withheld authority

No R-2 implementation, no new record schema, no program semantics, config, runtime, push, tag, release, or Git mutations by agent.

## Default escalation

Stop on material unresolved safety or architecture conflict or required out-of-scope change.
