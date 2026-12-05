# Feature requalification after the feature-review fixes (evidence recovery v2 with B)

This is a bounded requalification, not a restart of the original review. Read first docs/warm_storage/post-beta-planning/evidence-recovery-v2/feature-review-fable.adoc (your original review of this feature), then the fixes: `git diff 779de1d0..HEAD` (Commission WI-WFC-EVIDENCE-RECOVERY-FIXES-002, commits e4b0da11 and 878af035; ignore .wfc/governance files), the dossier section "Disposition of the feature review findings" in implementation-status.adoc and fixes-broad-review.adoc (a prior review: evidence to check, not to trust).

Subject, in this order:
. B1: verify against the code that the resume after an engine kill of a committing non-first Hop (review Hop, repair Hop) now completes exactly once; that recovery preview, actual recovery and refusal agree; that a refusal leaves run.json untouched; that the new kill tests really kill and really exercise the formerly failing path (compare with your reproduction recipe). Run the relevant tests if the shell permits and say plainly what you could or could not execute.
. B2: the Operator Manual and the consumer contract (K5/K6 wording, no process left behind, WFC cannot detect a violation) are now correct, complete and consistent with product and skill; no remaining "two programs" or "two recovery classes" statements; no unjustified guarantee.
. N1, N2, N4, N7, N8 and the dispositions of N3, N5, N6, N9: each fix does what the disposition claims; each disposition is honest.
. Regressions introduced by the fixes: the early completion before the dispatch loop, the reordered refusals, the commit-plan reduction (journal reader compatibility with previously written records, planner behaviour, K4 boundary), the new N1 human stop; robust@v1 and simple@v1 unaffected; the ratified boundaries K3-K6 and B's accepted limits unchanged; no disproportionate complexity.

Deliver one document with a reasoned final verdict (ready for main / ready after named blocking findings / not ready), a status line per original finding (resolved, resolved with remarks, not resolved), any new findings separated into blocking and non-blocking with evidence (file, line, reasoning or reproduction), and an explicit statement that the evidence-recovery feature is or is not ready for integration into main. No product change.

## Acceptance

One document with the verdict, per-finding status, new findings separated by severity and evidence; no product change; declared gate passes.

## Withheld authority

No product, test or governance change, no runtime promotion, consumer configuration, push, tag, release, or Git mutation by agent.

## Default escalation

Stop on genuinely necessary out-of-scope work or an unresolvable material architecture or security conflict.
