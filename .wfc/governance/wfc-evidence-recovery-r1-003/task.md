# Close R-1 process-supervisor failure gaps

The prior R-1 candidate and accepted reviews are committed in this baseline. Read docs/warm_storage/post-beta-planning/evidence-recovery-v2/r1-broad-review.adoc H008 non-blocking observations and inspect actual code. The Level-1 acceptance review found that a failed supervisor start currently returns None and may silently leave engine SIGKILL/SIGTERM cleanup unavailable, contradicting the requested dependable P2 behavior. The watcher arming window outside the cleanup try also leaves a preventable SIGINT gap. Treat these as unresolved acceptance risks, not as closed Findings from the prior Run.

Within this narrow slice, make supervisor setup fail closed: do not proceed as though protected if the watchdog cannot start or confirm readiness. Handle setup exceptions, interrupt during arming, death before handshake and resource exhaustion without orphaning an already started process group; ensure bounded cleanup and preserve diagnostics. Investigate the pre-existing irreducible race between process spawn and watchdog readiness, including SIGKILL; if the full requested guarantee cannot be achieved without material architecture or additional trust boundary, report it honestly rather than claiming closure. Preserve existing program routing and fail-fast semantics, no new privileges, no R-2/R-3 journal or retry design. Add deterministic tests for start returning None, failed setup, SIGINT during arming and child processes that ignore SIGTERM; never weaken existing tests. The new broad reviewer must independently assess whether the original R-1 P2 acceptance claim is actually justified and identify remaining crash windows explicitly. No Git mutations by agents; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-R1-003 and actual Hop ID in subject.

## Acceptance

Supervisor setup failures fail closed without silent loss of the promised cleanup; preventable interrupt window is covered; remaining irreducible crash windows are accurately bounded and reviewed; meaningful tests, existing gates and independent security review pass.

## Withheld authority

No R-2 record schema, recovery/retry decisions, program changes, new trust boundary, config changes, push, tag, release, promotion, main integration or Git mutations by agents.

## Default escalation

Stop on a material unresolved architecture/security conflict or required out-of-scope change.
