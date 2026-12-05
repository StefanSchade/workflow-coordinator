# Project history: close the evidence-recovery epic (chapter 21)

Extend the project history briefly up to the close of the evidence-recovery v2 epic. Read first: docs/cold_storage/project_history/README.adoc (cut-off conventions, how later chapters are introduced), the newest chapter post-0.1.0b1/20-evidence-recovery-and-boundary-qualification.adoc (style, labels, how it cites sources) and its place in the README. Write ONE new chapter post-0.1.0b1/21-closing-the-evidence-recovery-epic.adoc and add the matching README paragraph (a cut-off statement for chapter 21 in the same manner as the earlier groups, giving the cut-off commit 77732964 on main, date 5 December 2026) and whatever index/links the history README or doc catalog require. Keep it SHORT (about one to two printed pages): it records what happened and points to the analysis; it does not analyze. Use the analytical post-mortem for all evaluation: docs/warm_storage/post-beta-planning/evidence-recovery-v2/engineering-post-mortem.adoc and engineering-post-mortem-addendum.adoc (reference them; do not restate their findings beyond one or two sentences).

Facts to record (verify each against git log and the cited records; use commit identities; keep the existing labeling of facts only an operator account can support):
. 3-4 December: integration line wfc/evidence-recovery-v2 formed: R-2 f99b09c7, history merge f25089a4, S-3 9cdf8525, R-3 aa682919, S-4 35f38024, provider-boundary B merged d3db98c2 with its Level-1 acceptance 8819c1e9 (no authenticated live hop, only --version smokes, a narrow identity-check-to-exec window, no run-wide pinning guarantee).
. The Level-1 orchestrator changed from Terra (Codex) to Sonnet (Claude) at the handover of 4 December (tmp/wfc-level1-handover-2026-12-04.adoc, untracked); reference the post-mortem for the assessment.
. Independent Fable feature review 779de1d0 (feature-review-fable.adoc): verdict ready only after two blocking findings: B1 (resume after an engine kill fails for every committing Hop after the first) and B2 (Operator Manual and consumer contract not updated). Ratified decisions K3-K6 of 4 December bound the product claims (process death only; no adoption of unjournaled Git commits; process-group and liveness-lock limits; restart-safe evidence commands as the consumer contract).
. 5 December: the fixes Commission WI-WFC-EVIDENCE-RECOVERY-FIXES-002 (Opus, two Hops; e4b0da11 and the broad review 878af035): B1, B2, N1, N2, N4, N7, N8 fixed, remaining findings dispositioned; Fable requalification 7803d127 found one blocking documentation finding R1 (two-recovery-classes statements in chapters 8 and 10 and two riders), fixed by a Sonnet simple Commission; main fast-forwarded to ce36e4bd. Non-blocking requalification findings R2-R8 stay open.
. Runtime ce36e4b promoted and Claude and Codex skills updated (operator account: ~/wfc-runtime-env/PROMOTION-ce36e4b.md, outside this repository); full gates passed.
. Consumer qualification with Code Breaker: config migration to format 2; Codex adapter did not start under the Bubblewrap boundary (reconcile_required at the first Hop, read-only file system), characterized by experiments and recorded as docs/backlog/BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc (fix planned after 0.1.0b3, provider-neutral resource declaration direction); two Claude Runs CB-04 and CB-05 completed with all gates; record docs/warm_storage/post-beta-planning/consumer-qualification-ce36e4b.adoc (8432d48e).
. The engineering post-mortem 6f886eb8 and its addendum e88f6f1f (Fable).
. Release preparation of 0.1.0b3 follows; this chapter states no release, tag or publication, and nothing was pushed.

Do not edit earlier chapters except the README's cut-off paragraph and index lines. No product code, tests or other documents.

## Acceptance

Chapter 21 exists, brief and accurate, with commit identities and links to the post-mortem and records; README updated; docs-render, lint and the test suite (including the doc catalog and link checks) pass; no other file changed.

## Withheld authority

No product, test, configuration or governance change, no runtime promotion, push, tag, release, or Git mutation by an agent.

## Default escalation

Stop on genuinely necessary out-of-scope work.
