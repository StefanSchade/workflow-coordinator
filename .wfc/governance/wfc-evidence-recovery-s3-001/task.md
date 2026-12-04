# Restart-stable failed-gate context from the Hop journal

Implement S-3 of the evidence-recovery plan (docs/warm_storage/post-beta-planning/wfc-evidence-reducer-architecture-plan.md section 5.4, amended by the second inquiry; persistence-checkpoint.adoc and decisions.adoc in docs/warm_storage/post-beta-planning/evidence-recovery-v2/; R-2 is integrated, see r2-implementation.adoc and r2-broad-review.adoc including its non-blocking observations). Today the repair Hop learns which evidence gate failed only from a process-local variable (`prior_observations` in operator.py), so after a restart the context is lost (L3). Source it from the durable Hop journal instead: the last completed evidence attempt recorded for the Run's last Hop, read through the existing hop_journal reader. Project name, status and summary only, exactly as today (decision D8: the untrusted output tail is NOT projected into the prompt). The prompt text for an uninterrupted Run must stay byte-identical to today's. Fail closed and visibly on a missing, corrupt, inconsistent or mismatching journal (no silent fall back to an empty context, no guessing); a v1 Run without a journal keeps its current behavior exactly. Read-only use of the journal: no write path changes beyond what is strictly required, no recovery, no replay, no evidence repeat, no change to routing, reducer, run.json, dispatch.json, program semantics or provider authorization. Note the documented limits (nested read_all under an exclusive lock, liveness, R-2 non-blocking observations) and do not widen them. Cover with tests: restart-after-failed-gate yields the same context as an uninterrupted Run, mismatching Hop identity, corrupt and truncated journal, absent journal, multiple attempts, and v1 compatibility. Document the result and any justified deviation in the scoped dossier. Do not mutate Git; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-S3-001 and the actual Hop ID in the subject.

## Acceptance

After a restart the repair Hop receives the same failed-gate context as without a restart, derived from the Hop journal; failures of the journal source are loud and fail closed; existing runs, prompts and routing keep their semantics; no recovery consumption is enabled; tests, full coordinator gates and independent review pass; limits are stated accurately.

## Withheld authority

No R-3 recovery activation, no change to provider authorization, no runtime promotion, consumer configuration, push, tag, release, or Git mutation by agent.

## Default escalation

Stop on genuinely necessary out-of-scope work, unresolved security or material architecture conflict.
