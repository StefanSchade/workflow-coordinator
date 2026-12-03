# Correct S-1 characterization review findings

The new S-1 tests at tests/unit/test_evidence_recovery_characterization_s1.py were independently reviewed in docs/warm_storage/post-beta-planning/evidence-recovery-v2/s1-independent-review.adoc. Correct the review's substantive findings in that newly introduced test file only; do not modify pre-existing product code or other tests. Replace vacuous assertions with meaningful negative and positive controls; correct misleading docstrings; characterize resume after the post-commit exception; connect actual engine-death state to the real Front-Door classification and resume path and verify actual SIGKILL; add a gate-review evidence-error case with a reviewer Finding delta and assert actual independent Finding handling; strengthen no-op resume identity checks. Test actual behavior on unchanged code, including evidence that contradicts the plan, never modify assertions to manufacture success. Read the review's detailed caveats and recommended next steps. If a high-value case cannot be implemented reliably in the scope, state the precise limitation; do not overclaim a fake driver as the full Front-Door engine. Keep subprocesses synchronized, bounded and cleaned up. Do not mutate Git; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-S1-002 and actual Hop ID in subject.

## Acceptance

The new S-1 tests are accurate, meaningful and pass on unchanged product code; review findings are resolved or explicitly identified as unproven, no pre-existing tests weakened, and declared gates pass.

## Withheld authority

No Python product code, pre-existing tests, config or Runtime changes; no push, tag, release, promotion, main integration or Git mutation by agent.

## Default escalation

Report unproven test cases; stop for a genuinely necessary out-of-scope change.
