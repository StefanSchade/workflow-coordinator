# 0.1.0b3 release notes: record the Codex start failure as a known limitation with its bug reference

Edit docs/release_notes/release_notes.adoc (the `== 0.1.0b3 -- planned` section only; leave the 0.1.0b2 and earlier sections untouched) and the beta-limitations list of docs/operator_manual/ch09_consumer_quickstart/01_quickstart.adoc. The Codex limitation is already partly stated in the 0.1.0b3 section (search for "Read-only file system" and "Codex under the enabled"). Make it one clear, transparent *known limitation* entry in the section's known-limitations list (and a matching short entry in the quickstart's beta limitations that points to it, no duplication of prose):

. State plainly: the regular Codex Hop under the new Provider Boundary (Bubblewrap) failed during the consumer qualification of this release, although earlier start and `--version` checks of the provider executable under the boundary had succeeded; the Codex CLI could not initialize its own state ("Read-only file system", exit 1, first Hop charged, Run left in `reconcile_required`).
. State what is known without overreach: the confirmed cause characterized by reproducing the failure outside WFC (Codex needs a writable provider state directory, which the current boundary view does not provide); that with a writable state location and a read-only credential file an authenticated call worked in those experiments; and what is NOT established (token refresh with a read-only credential file, real multi-turn Hops, state volume). Do not make claims about provider compatibility beyond what the qualification covers: Claude under the boundary was qualified by two live Hops of a consumer; Codex under the enabled boundary is not qualified; Codex without the boundary is not affected by this bug (say only that it is not affected by this particular defect, not that it is qualified).
. Reference the bug entry docs/backlog/BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc (relative link in the style of the surrounding links; note that README links must stay tag-pinned but release notes may use relative links like the rest of the file) and state the planned handling: the fix is planned after this release and is intended to come through a provider-neutral way for an adapter to declare its resource and environment needs to the Provider Boundary, decided and enforced by WFC's trusted infrastructure, not through a Codex-specific workaround; no date is promised.
. State explicitly that this limitation is not a blocker for this beta.
. Practical operator advice in one or two sentences: use the Claude adapter under `boundary: bubblewrap` for this release; a Codex-adapter Run under the enabled boundary will stop at its first Hop (the Hop is charged) and is recovered or abandoned per the recovery chapter.
Keep the rest of the 0.1.0b3 section consistent (adjust other sentences only where they would now contradict this entry or repeat it needlessly). No version literal changes, no other files.

## Acceptance

One consolidated, accurate known-limitation entry with the bug reference and planned handling, quickstart pointer; docs-render and the test suite pass; no other file changed.

## Withheld authority

No code, test or configuration change, no version bump, no push, tag or release, no Git mutation by an agent.

## Default escalation

Stop on genuinely necessary out-of-scope work.
