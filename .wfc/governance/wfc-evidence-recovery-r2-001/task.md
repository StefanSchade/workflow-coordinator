# Persist accepted hops in a separate journal

Implement R-2 as the write-only prerequisite for evidence recovery, based on the committed architecture plan docs/warm_storage/post-beta-planning/wfc-evidence-reducer-architecture-plan.md sections 5.6 and 8 and the more recent persistence-checkpoint.adoc and decisions.adoc in docs/warm_storage/post-beta-planning/evidence-recovery-v2/. The maintainer chose a separate hop journal, with run.json authoritative for fully reduced state and dispatch.json retaining its present meaning; record kinds are for this implementation to determine. Reuse the hardened existing framed journal implementation where its guarantees apply, without creating competing state authorities. Resolve the checkpoint's J1-J7 and journal identity, ordering, validation and archiving issues against actual code; document any justified deviations in the scoped dossier. Persist validated accepted result and commit intent before Git mutation, observed commit facts before evidence, and evidence observations before next command or reduction. Do not silently drop corruption, leak unbounded output, write bookkeeping commits to the consumer repository, or alter existing program routing and recovery semantics. Add the archive allowlist safely. Capture meaningful commit plan identities without inventing trusted Git facts. Cover actual process death and interruptions at each persistence boundary, partial and corrupt records, idempotency, Git/state inconsistencies and v1 compatibility. Distinguish process-crash evidence from power loss: verify ordering and fail closed on inconsistency; do not claim empirical power-loss testing or change trusted Git durability policy. The journal must be write-only in the execution lifecycle: no automatic recovery, no replay, no new program semantics or evidence repeats; R-3 remains a later explicitly qualified slice. Preserve existing tests and security boundaries. Independently review crash consistency, consistency with run.json and Git, data exposure and compatibility. If necessary guarantees require a material architecture or trust decision not determined by the maintainer's choice, document it and stop rather than invent authority. Do not mutate Git; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-R2-001 and actual Hop ID in subject.

## Acceptance

Journal data are durably and correctly recorded and archived at relevant boundaries; existing runs and routing keep their semantics; no recovery consumption is enabled; tests, full coordinator gates and independent security review pass. Unsupported crash or power-loss cases are stated accurately.

## Withheld authority

No R-3 recovery activation, no R-2 change to provider authorization, no runtime promotion, consumer configuration, push, tag, release, or Git mutation by agent.

## Default escalation

Stop on genuinely necessary out-of-scope work, unresolved security or material architecture conflict.
