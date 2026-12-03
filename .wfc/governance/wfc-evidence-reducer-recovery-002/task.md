# Reassess evidence routing and recovery architecture

Continue the committed document docs/warm_storage/post-beta-planning/wfc-evidence-reducer-architecture-plan.md in place; do not create a competing overall plan. Baseline ed38e77f8480be6c0d8eb4feae5a4ce4a2c67754 contains the completed prior Run RUN-a71f4de411414fb281565ef5ee1c9199, WI-WFC-EVIDENCE-REDUCER-ARCH-001 H001. This is a new independent Run, not a claim of formal successor provenance. Clearly distinguish what the first inquiry established from new findings and recommendations; do not retroactively describe later choices as previous decisions.

Reconsider the existing recommendation robust@v2, Worker evidence, coordinator-reserved evidence_failure_route, bounded Worker correction, independent review, no agentless phase, and especially D11's deferral of recovery. Based on actual reducer.py, model.py, commissioning.py, vertical.py, journal, recovery, profiles and tests, compare (A) leaving current recovery unchanged, (B) addressing recovery as part of this architecture development, and (C) a narrow safe-reconstruction intermediate. Evaluate domain consistency, cost/testability, existing Run invariants, data-loss safety, persistence and crash windows, maintenance and autonomous long-running utility; do not assume smallest diff is best.

Trace dispatch marker, agent invocation, result validation, trusted commit, coordinator evidence, persistence of evidence/hop result, reduction and durable transition. At each meaningful interruption, identify durable facts, trustworthy reconstruction, operations that must never repeat (especially agent invocation), safe repeats and cases requiring a human. Analyze explicitly the non-atomic Git commit/journal-checkpoint crash window; whether prepared operation IDs, commit hashes and existing journal data resolve it; and the relative merits of journal/evidence checkpoints versus extra consumer Git commits. Keep consumer history distinct from versioned evidence in the Evidence repository.

Separate observation (PASS, ordinary FAIL, abnormal exit, timeout, unknown after interruption), diagnosis hypothesis (implementation defect, test defect, environment, external service, resource exhaustion), and authorized disposition (correction, bounded retry, technical diagnosis, human escalation). Analyze normal cargo test failure; SonarQube unavailable causing wrapper timeout; test-code memory leak killing the test process; host overload killing WFC; successful evidence lost before persistence; and evidence with external side effects that cannot safely be repeated. Do not infer root cause from exit status or timeout alone; critically reassess fail-to-correction versus error/timeout-to-mechanical-stop. Deterministic evidence failure is not an independent reviewer Finding; do not change Finding authority. Do not invent a general diagnosis engine absent demonstrated need.

Compare the previous small reducer extension against a cleaner separation of agent result, trusted commit, evidence observation, diagnosis and routing; distinguish durable facts, derived state, hypotheses and authorized transitions. Preserve no uncontrolled repeated agent calls, no assumed evidence success, independent Finding lifecycle, no self-authorized scope or correction rights, bounded loops, fail-closed uncertain recovery, protected robust@v1 semantics, and stable Run/Hop identity meanings.

Revise the original document's architecture comparison and recommendation; state/transition and recovery model; D11; interfaces, data structures, persistence/journal requirements; program versioning and compatibility; small independently qualifiable implementation slices and dependencies; regression matrix including crash and recovery; and remaining explicit maintainer decisions. If recovery is included, identify prerequisites before activating Worker evidence. If deferred, justify based on actual crash semantics, not just smaller diff. End with a proposed first implementation commission; this document authorizes no implementation. No Git mutation by agent. Return exact-path CommitIntent with WI-WFC-EVIDENCE-RECOVERY-002 and actual Hop ID in subject.

## Acceptance

The existing committed plan is updated in place with a technically grounded, balanced, historically honest analysis of evidence routing and crash recovery, actionable slices, tests, and clearly identified maintainer decisions. Declared evidence passes; no other documentation or product files change.

## Withheld authority

No Python code, tests, program/profile or Runtime changes; no new competing overall plan; no push, tag, release, promotion, automatic integration or Git mutation by agent.

## Default escalation

Stop on unavailable committed baseline, unsupported Fable model, or necessary out-of-scope change.
