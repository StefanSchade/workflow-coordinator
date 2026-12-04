# Independent feature-level review of evidence recovery v2 (with provider-boundary B)

Review the whole evidence-recovery feature as it stands in this checkout, i.e. everything since it branched off main (main is 478f65a39cbe7ac57a59fe2b1f465a0b58c52bb0; use `git log`/`git diff 478f65a3..HEAD`), including the merged provider-boundary work B. The subject is not the last slice: it is the architecture decisions, the interplay between slices S-1, S-2, R-1, R-2, S-3, R-3, S-4 and B, and the resulting overall properties. Read the committed architecture plan, persistence-checkpoint.adoc, decisions.adoc, the dossier and its reviews (docs/warm_storage/post-beta-planning/evidence-recovery-v2/ and .../provider-executable-b/), the source and the tests. You make NO product change: write exactly one review document.

Consider in particular: architectural coherence; cross-slice invariants; crash consistency and recovery semantics; preservation of trust and governance properties (Coordinator-trusted Git and evidence, independent reviews, mount/credential/Git boundaries); risks of duplicate provider executions or commits; test coverage and whether end-to-end qualification is real rather than shape-only; unnecessary complexity and structural weaknesses; integration readiness of the whole feature for main. Additionally check the maintainer's ratified product limits (2026-12-04): K3 process-death claim only, fail closed for power loss, no Git durability policy change; K4 no adoption of Git commits not named by a journal record (refusal and manual salvage accepted); K5 process group plus liveness lock with known limits, evidence commands are trusted consumer commands, no guarantee that all descendants are dead, no containment infrastructure; K6 evidence commands need to be restart safe (not idempotent or side-effect free) under a documented consumer contract without config field or never_repeat attribute; WFC owns recovery of its own execution state, the consumer owns recoverability of its checks, WFC is neither a universal process supervisor nor a distributed transaction coordinator. Judge whether code, tests and texts (including the installable skill sources) keep these limits consistently: flag unjustified security or guarantee promises as well as disproportionate technical complexity. Known and accepted limits of B, to be reported as such and not as findings by themselves: no authenticated live provider smoke is required before main; a narrow window remains between the last identity check and exec; no run-wide pinning guarantee. Also verify the claims of the dossier against the code where they matter, and that robust@v1 and simple@v1 semantics are preserved.

Deliver a reasoned overall verdict (ready for main / ready after named blocking findings are resolved / not ready), with blocking findings clearly separated from non-blocking observations; each finding with evidence (file, line, reproduction or reasoning), severity and a proposed minimal remedy. Do not pad with praise or restate the design. Do not mutate Git; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-FEATURE-REVIEW-001 and the actual Hop ID in the subject.

## Acceptance

One review document with the verdict, the separated blocking findings and non-blocking observations, evidence for each, and an explicit statement on each review criterion above and on K3-K6; no product change; declared gates pass.

## Withheld authority

No product, test or governance change, no runtime promotion, consumer configuration, push, tag, release, or Git mutation by agent.

## Default escalation

Stop on genuinely necessary out-of-scope work or an unresolvable material architecture or security conflict.
