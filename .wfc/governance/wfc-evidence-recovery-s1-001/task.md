# Characterize evidence interruption and recovery on the unchanged runtime

Use the committed architecture plan docs/warm_storage/post-beta-planning/wfc-evidence-reducer-architecture-plan.md (second investigation, 9a52304) as a hypothesis, not a specification. Produce new executable characterization tests only in tests/unit/test_evidence_recovery_characterization_s1.py, using existing test helpers read-only. Do not edit any existing tests or product code. Identify actual behavior even where it contradicts the plan; do not make test assertions match an unverified claim. Cover as many of these high-value cases as can be made meaningful in this slice: exception during evidence after trusted commit; actual engine process death after trusted commit (real subprocess termination, not merely a simulated exception); completed evidence observation lost before persistence; fail versus error versus timeout; and wfc resume on these states. Inspect durable markers, Git state and persisted observations; assert observable outcomes and absence of an extra provider invocation, without assuming recovery works. Use bounded subprocesses/timeouts and deterministic synchronization, no real provider or network. If some case cannot be established reliably within scope, report the concrete limitation and deliver the remaining valid tests rather than faking coverage. Each test documents its scenario and the observed behavior; test results must pass on unchanged product code. Any contradiction of the plan is a finding, not a reason to change the assertion. Do not mutate Git. Return exact-path CommitIntent with WI-WFC-EVIDENCE-RECOVERY-S1-001 and actual Hop ID in subject.

## Acceptance

New meaningful executable characterization tests pass against unchanged product code; cover the most important feasible crash/evidence/resume cases with explicit limitations; full declared gates pass; no changes to existing tests, product code or unrelated files.

## Withheld authority

No product code, existing tests, configuration or Runtime modifications, no push, tag, release, promotion, or integration to main; no Git mutation by agent.

## Default escalation

Stop only if no meaningful authorized characterization can be produced; report uncertain cases without inventing conclusions.
