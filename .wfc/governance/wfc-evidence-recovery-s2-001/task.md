# Add coordinator-reserved phase evidence failure routing

Implement the bounded S-2 slice in the committed second architecture plan and evidence-recovery-v2 dossier. Introduce a phase-level, coordinator-reserved evidence_failure_route for phases explicitly declaring it, including review-less worker phases. Preserve existing required-evidence safeguards, ordered fail-fast commands and timeouts. Admission must reject missing, ambiguous or invalid failure routes and prevent unbounded or unauthorized transitions; the agent must neither see nor select the reserved route in prompts or structured result schemas, and a forged agent selection must fail closed. Only coordinator-trusted required evidence failure may choose it. Keep agent results, independent review and Finding authority separate. Preserve existing review-gate failed_evidence_route semantics, and all robust@v1 and simple@v1 program behavior and compiled bytes. No existing program may use the new field yet; do not introduce robust@v2, inconclusive evidence, recovery/persistence design, or auto-acceptance. Add focused regression tests for admission, schemas/prompt exclusion, forged selection, fail/pass/error routing, worker and review cases, existing programs and lifecycle. Preserve actual existing results and security boundaries. Use only declared files; if additional files are truly needed, report an explicit bounded escalation rather than silently reaching outside scope. Do not mutate Git. Supply exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-S2-001 and actual Hop ID in subject.

## Acceptance

An optional coordinator-only phase evidence failure route works only under trusted failed evidence; agent selection is unavailable and refused; required-evidence admission and independent review remain sound; legacy program bytes and behavior unchanged; focused regressions and full declared gates pass; independent security/broad and focused review where required.

## Withheld authority

No activation in existing programs, robust@v2, hop-recovery or journal design, runtime promotion, config changes, push, tag, release, main integration or Git mutations by agent.

## Default escalation

Stop on security/compatibility ambiguity or genuinely necessary out-of-scope change; don't weaken guards to finish.
