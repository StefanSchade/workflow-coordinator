# DOC-M2 (BUG records): evidence-based backlog triage -- status facts and tokens, no moves

Step M2 of the accepted documentation migration plan (`docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/03-migration-plan.adoc`, steps table and section "Evidence-based backlog triage"). The maintainer accepted the package with decisions DA-01 to DA-12 on 2027-01-02, M1 (conventions) is merged, and M2 is released for autonomous execution. This Commission covers *BUG records* (29 records). Two sibling Commissions cover the other record groups in parallel; they edit disjoint records.

Read first: the M1 conventions now in `docs/ai_info/doc_conventions.adoc` and `docs/backlog/README.adoc` (token vocabulary, `Defect::`, authority per token, the relation to `== Lifecycle` and `Priority::`), `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/02-target-architecture.adoc` (lifecycle token, record text), the triage procedure in `03-migration-plan.adoc`, and the archive inventory `docs/warm_storage/post-beta-planning/l1-inventory/archive-inventory-0.1.0b5-2026-12-30.adoc` with its broad review. The archive inventory already did a manual pass over all 101 records: *reuse it, do not repeat it*; check it, correct it with evidence, extend it where it is thin.

## What to do

For each record in scope:

. Establish the *actual status* from evidence: the record's own `Status::`/next-action lines and `== Lifecycle` section, the overview card in `docs/backlog/_open.adoc` (read only), the release notes and release records, the archive inventory's row, reviews and qualification records the record cites, and Git facts (below). Do not re-derive what an earlier document already established and cites; cite it.
. Correct a *stale or contradictory status line* in the record with the cited evidence (contradictions between `Status::`, the record's own lifecycle section, the overview and the release notes are corrected in the record, never by picking the more favourable source; if undecidable, list it as a question for the maintainer and leave the text).
. Prefix `Status::` with exactly one lifecycle token, following the procedure in 03 and the conventions. *No `accepted`, `closed`, `deferred`, `superseded` or `withdrawn` without a cited maintainer statement* (a record, a decision record, list B of MD-05, MD-14, or a quoted maintainer instruction). A Run-level review accept alone is evidence for the prose, not for the token. An implemented-and-released record whose closure is not recorded stays `implemented` and goes on the maintainer's closure list with its evidence.
. BUG records only: add `Defect::` with one defect token and the cited evidence (`present`, `unconfirmed`, `fixed-unverified`, `fixed-verified`, `not-reproducible`, `obsolete`). `fixed-verified` needs a named regression test that fails without the fix, or a Run or qualification record reproducing the original scenario after the fix, cited by path; otherwise `fixed-unverified`. *Do not run any test to reproduce a defect* (see constraints): assess existing evidence and state missing proof explicitly (`[G]`).
. A `Priority::` header that contradicts the overview card is not edited; list it as a question.
. Do not decide anything the maintainer reserves (closure, acceptance, deferral, supersession, priority, withdrawal). Record *already documented* maintainer decisions correctly with their source.

Change the record text minimally: the token, `Defect::`, corrected status lines with the evidence; keep the record's content, structure and schema otherwise (no reformatting, no moves, no renames).

## Result artifact

Write `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/m2-bug-triage.adoc` (new): a table per record (record, token, `Defect::`, evidence cited, change made, question for the maintainer), then groups prepared for the later closure decision so that the maintainer has little single-case work: (1) provably finished, closable together; (2) superseded or deferred, with the statement that carries it; (3) still relevant features or bugs; (4) fixed but without verification evidence; (5) individual cases that really need a decision. Reference inventory questions Q1 to Q25 and G1 to G5 where a record touches one, do not rebuild the inventory. For the BUG group also a compact overview of the bugs that *still exist* after the triage (present, unconfirmed, fixed-unverified). Label claims `[V]`, `[M]`, `[H]`, `[G]`.

## Git facts (read on the host, mechanical, at the Hop base)

The read-only Git sidecar (`git_read`) is not configured in `.wfc/config.yaml`; adding it is a maintainer configuration decision that is pending. You therefore have no Git in the boundary. These facts were extracted on the host with `git log --follow`, `git log --merges --grep` and `git tag --contains` over the committed history. They are mechanical and may be incomplete (a WorkItem whose merge subject does not name it is not found); absence here is not proof of absence:

- `BUG-WFC-AGENT-WRITTEN-IGNORED-STATE.adoc`: 6 commit(s); first `c865f38b 2026-12-08 docs(api-adapter): WI-API-S5-001 H001 do`; last `8616ecc6 2026-12-23 feat(operator): project authorization facts into the Hop context and d`
  - WorkItems cited in the record and their integration commit: WI-QW2-E0E1-001->417cbdd0 2026-12-23 (non-merge) first-tag v0.1.0b5
- `BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE.adoc`: 5 commit(s); first `f01fc8cc 2026-11-29 docs(backlog): intake BUG-WFC-BOUNDARY-R`; last `8dc101f8 2026-12-15 docs(curation): gather the Execution Boundary Slice A files into the w`
- `BUG-WFC-CLAUDE-ADAPTER-WRITE-PERMISSION-MISMATCH.adoc`: 10 commit(s); first `9f4dcfc0 2026-11-02 docs(backlog): record Claude adapter wri`; last `6338adac 2026-12-14 docs(curation): archive the Beta-1 epic plans and G0 record with the M`
- `BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc`: 6 commit(s); first `ba510d62 2026-12-05 docs(backlog): record Codex provider-sta`; last `a54ba99c 2026-12-15 docs(curation): archive the evidence-recovery dossier, provider dossie`
- `BUG-WFC-COMMISSION-RENDER-CHECK-WRITES-BUNDLE.adoc`: 8 commit(s); first `e68f82b5 2026-10-30 docs(backlog): record Front Door finding`; last `a2de1749 2026-12-14 docs(curation): archive the Beta-1 productization warm series 1 of 3 (`
- `BUG-WFC-COMMIT-INTENT-DIRECTORY-PATH-RECONCILIATION.adoc`: 3 commit(s); first `1265309e 2026-11-08 docs(backlog): record BUG-WFC-COMMIT-INT`; last `481750eb 2026-12-27 fix(git-facts): name a directory-shaped intent path in trusted_commit `
- `BUG-WFC-CORRECTION-BLOCKING-SET-CARRYOVER.adoc`: 5 commit(s); first `d9cc7530 2026-10-01 docs(backlog): record correction-loop bl`; last `5b53be58 2026-11-03 docs(backlog): resolve convergence-escape status drift, add contract-r`
- `BUG-WFC-DURABLE-ARTIFACT-SEMANTIC-STOP-CONTRADICTION.adoc`: 2 commit(s); first `89986399 2026-12-22 fix(vertical): let a semantic stop pass `; last `3bf964da 2026-12-23 fix(frontdoor): project proposed Findings into the audit and wfc statu`
  - WorkItems cited in the record and their integration commit: WI-QW3-IMPL-001->8e6a0c22 2026-12-23 first-tag v0.1.0b5
- `BUG-WFC-ESTIMATE-UNROUNDED-OUTPUT.adoc`: 2 commit(s); first `9d3b7820 2026-12-09 docs(anthropic-api): project close-out: `; last `2603742e 2026-12-16 docs(archive): move the anthropic-api-adapter set into the 0.1.0b4 seg`
- `BUG-WFC-EVIDENCE-COMMAND-CONSUMER-NEUTRALITY.adoc`: 3 commit(s); first `a152ad25 2026-11-02 docs(commission): prepare first Claude O`; last `89faba8e 2026-11-18 docs: record BP2b implementation acceptance`
- `BUG-WFC-EVIDENCE-COMMAND-RESOLUTION-DIAGNOSTICS.adoc`: 4 commit(s); first `e68f82b5 2026-10-30 docs(backlog): record Front Door finding`; last `0f9b676c 2026-12-14 docs(backlog): reconcile stale status facts and the overview release s`
- `BUG-WFC-EVIDENCE-TIMEOUT-DIAGNOSTICS.adoc`: 8 commit(s); first `09548b4a 2026-11-12 docs(backlog): record evidence timeout a`; last `5fe20db4 2026-12-14 docs(curation): archive the five reviews held warm only by citation in`
- `BUG-WFC-EXECUTION-BINDING-DRIFT.adoc`: 4 commit(s); first `951aded2 2026-12-18 docs(backlog): record the execution-bind`; last `5d1616ef 2026-12-23 feat(frontdoor): compare the accepted execution expectation at wfc run`
  - WorkItems cited in the record and their integration commit: WI-QW5-I1-001->ef542b8b 2026-12-23 (non-merge) first-tag v0.1.0b5; WI-QW5-I3-001->2905e86c 2026-12-24 (non-merge) first-tag v0.1.0b5
- `BUG-WFC-EXTEND-BUDGET-CONTINUATION-PREFLIGHT-GAP.adoc`: 2 commit(s); first `e00c9614 2026-12-27 docs: backlog record for the extend-budg`; last `a9244698 2026-12-29 docs(recovery): document the unstarted-continuation class and the exte`
- `BUG-WFC-FAILING-TEST-NOT-VISIBLE-TO-HOPS.adoc`: 4 commit(s); first `e1c18efb 2026-12-24 docs(backlog): record flake breadth of t`; last `e2d96069 2026-12-28 feat(frontdoor): recover the evidence-diagnostic context stop through `
- `BUG-WFC-GATE-COVERAGE-DRIFT.adoc`: 1 commit(s); first `47123864 2026-12-23 docs(backlog): record gate-coverage drif`; last `47123864 2026-12-23 docs(backlog): record gate-coverage drift and design one binding gate `
  - WorkItems cited in the record and their integration commit: WI-GM-S3->7025ff6c 2026-12-19 (non-merge) first-tag v0.1.0b5; WI-GM-S4B->3ef03bfe 2026-12-19 (non-merge) first-tag v0.1.0b5; WI-RPS-WI-01->8fca3c99 2026-12-17 (non-merge) first-tag v0.1.0b5; WI-RPS-WI-04->90e6ab22 2026-12-17 (non-merge) first-tag v0.1.0b5
- `BUG-WFC-LOAD-DEPENDENT-RETRIEVAL-SERVER-TEST.adoc`: 4 commit(s); first `8008a4f1 2026-12-23 docs(backlog): record two test bugs and `; last `04eff753 2026-12-25 test(adapter): give fake claude children start-up-proof timeouts [WI-F`
  - WorkItems cited in the record and their integration commit: WI-FLK-002->0342304f 2026-12-24 (non-merge) first-tag v0.1.0b5; WI-FLK-003->2da5ba06 2026-12-25 (non-merge) first-tag v0.1.0b5
- `BUG-WFC-NESTED-PREPARE-OFFLINE-BUILD-ISOLATION.adoc`: 8 commit(s); first `5b7e6105 2026-11-01 docs+prompts: offline-execution guidance`; last `664d2a65 2026-11-22 docs(WI-WFC-POSTBETA-D3-WARM-GROUPING-005): H001 group warm storage in`
- `BUG-WFC-OPERATOR-PREPARE-EXECUTABLE-VALIDATION.adoc`: 3 commit(s); first `6550a131 2026-10-15 docs(backlog): record Harness prepare ex`; last `3d6ec75c 2026-10-16 fix(docs): correct migration review requirements WI-WFC-DOCS-ARCHITECT`
- `BUG-WFC-PHASE-COMPLETION-CONTRACT-OPAQUENESS.adoc`: 7 commit(s); first `f7b41445 2026-10-05 docs(backlog): capture phase-completion `; last `89986399 2026-12-22 fix(vertical): let a semantic stop pass the durable-artifact check and`
- `BUG-WFC-PYTEST-TEMP-RESOURCE-EXHAUSTION.adoc`: 7 commit(s); first `49446207 2026-10-29 docs: close out 2026-10-28 /tmp tmpfs-ex`; last `a8368fb9 2026-11-23 docs(backlog): WI-WFC-POSTBETA-BL1-BACKLOG-CONSOLIDATION-001 H001 arch`
- `BUG-WFC-RELEASE-PREFLIGHT-EXTERNAL-G7-PREREQUISITES.adoc`: 3 commit(s); first `f1312ccb 2026-12-30 docs(backlog): record 0.1.0b5 release-pr`; last `84fd806a 2026-12-30 feat(release): add the ES-7 credential lifecycle with token-file check`
  - WorkItems cited in the record and their integration commit: WI-RELEASE-CREDENTIAL-LIFECYCLE-001->1e37fdef 2026-12-31 (non-merge) untagged
- `BUG-WFC-SAME-RUN-RESUME-REFUSED-BY-MOVING-SOURCE-COMMIT-IN-SELF-DEVELOPMENT.adoc`: 3 commit(s); first `dddb2012 2026-12-23 docs(backlog): record the same-run resum`; last `08283edd 2026-12-23 fix(frontdoor): compare authorized implementation identity without sou`
  - WorkItems cited in the record and their integration commit: WI-IDENT-001->92435a7c 2026-12-23 (non-merge) first-tag v0.1.0b5
- `BUG-WFC-SCOPE-ESCALATION-CONTINUATION-GAP.adoc`: 8 commit(s); first `05261956 2026-09-30 docs(wfc): record scope-escalation conti`; last `3d6ec75c 2026-10-16 fix(docs): correct migration review requirements WI-WFC-DOCS-ARCHITECT`
- `BUG-WFC-SEC-03-GIT-SCOPE-COMMIT-AUTHORITY.adoc`: 5 commit(s); first `c459e918 2026-11-17 chore: commission SEC-03 Git authority c`; last `0f9b676c 2026-12-14 docs(backlog): reconcile stale status facts and the overview release s`
- `BUG-WFC-SELF-DEVELOPMENT-GATE-FINDING-AUTHORITY.adoc`: 5 commit(s); first `860b0dc5 2026-10-04 docs(wfc): record self-development findi`; last `886de8c0 2026-11-22 docs(WI-WFC-POSTBETA-D4-ROOT-AND-QUALIFICATION-002): H001 clear the do`
- `BUG-WFC-TEST-DEPENDS-ON-INHERITED-SIGINT.adoc`: 1 commit(s); first `8008a4f1 2026-12-23 docs(backlog): record two test bugs and `; last `8008a4f1 2026-12-23 docs(backlog): record two test bugs and two operator frictions [WI-BL-`
- `BUG-WFC-TRUSTED-COMMIT-RENAME-RECONCILIATION.adoc`: 4 commit(s); first `9a4a38f5 2026-11-19 docs: track trusted commit rename reconc`; last `8d4c28c6 2026-12-14 docs(curation): check the p1 plan coverage, carry the h2 remainder int`
- `BUG-WFC-WORKER-PREMATURE-BLOCKED-CONTRACT-AMBIGUITY.adoc`: 1 commit(s); first `f032a653 2026-11-11 docs(backlog): record BUG-WFC-WORKER-PRE`; last `f032a653 2026-11-11 docs(backlog): record BUG-WFC-WORKER-PREMATURE-BLOCKED-CONTRACT-AMBIGU`


If you need a history fact that is not here, state the gap as `[G]`; do not guess.

## Scope (exactly these files)

* the 29 records: `BUG-WFC-AGENT-WRITTEN-IGNORED-STATE.adoc`, `BUG-WFC-BOUNDARY-REVIEW-ARTIFACT-AND-NESTED-CLAUDE.adoc`, `BUG-WFC-CLAUDE-ADAPTER-WRITE-PERMISSION-MISMATCH.adoc`, `BUG-WFC-CODEX-PROVIDER-STATE-UNDER-BOUNDARY.adoc`, `BUG-WFC-COMMISSION-RENDER-CHECK-WRITES-BUNDLE.adoc`, `BUG-WFC-COMMIT-INTENT-DIRECTORY-PATH-RECONCILIATION.adoc`, `BUG-WFC-CORRECTION-BLOCKING-SET-CARRYOVER.adoc`, `BUG-WFC-DURABLE-ARTIFACT-SEMANTIC-STOP-CONTRADICTION.adoc`, `BUG-WFC-ESTIMATE-UNROUNDED-OUTPUT.adoc`, `BUG-WFC-EVIDENCE-COMMAND-CONSUMER-NEUTRALITY.adoc`, `BUG-WFC-EVIDENCE-COMMAND-RESOLUTION-DIAGNOSTICS.adoc`, `BUG-WFC-EVIDENCE-TIMEOUT-DIAGNOSTICS.adoc`, `BUG-WFC-EXECUTION-BINDING-DRIFT.adoc`, `BUG-WFC-EXTEND-BUDGET-CONTINUATION-PREFLIGHT-GAP.adoc`, `BUG-WFC-FAILING-TEST-NOT-VISIBLE-TO-HOPS.adoc`, `BUG-WFC-GATE-COVERAGE-DRIFT.adoc`, `BUG-WFC-LOAD-DEPENDENT-RETRIEVAL-SERVER-TEST.adoc`, `BUG-WFC-NESTED-PREPARE-OFFLINE-BUILD-ISOLATION.adoc`, `BUG-WFC-OPERATOR-PREPARE-EXECUTABLE-VALIDATION.adoc`, `BUG-WFC-PHASE-COMPLETION-CONTRACT-OPAQUENESS.adoc`, `BUG-WFC-PYTEST-TEMP-RESOURCE-EXHAUSTION.adoc`, `BUG-WFC-RELEASE-PREFLIGHT-EXTERNAL-G7-PREREQUISITES.adoc`, `BUG-WFC-SAME-RUN-RESUME-REFUSED-BY-MOVING-SOURCE-COMMIT-IN-SELF-DEVELOPMENT.adoc`, `BUG-WFC-SCOPE-ESCALATION-CONTINUATION-GAP.adoc`, `BUG-WFC-SEC-03-GIT-SCOPE-COMMIT-AUTHORITY.adoc`, `BUG-WFC-SELF-DEVELOPMENT-GATE-FINDING-AUTHORITY.adoc`, `BUG-WFC-TEST-DEPENDS-ON-INHERITED-SIGINT.adoc`, `BUG-WFC-TRUSTED-COMMIT-RENAME-RECONCILIATION.adoc`, `BUG-WFC-WORKER-PREMATURE-BLOCKED-CONTRACT-AMBIGUITY.adoc` (all under `docs/backlog/`);
* `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/m2-bug-triage.adoc`;
* the review artifacts `m2-bug-broad-review.adoc` and `m2-bug-focused-review.adoc` in `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/` (written only by the reviewers).

## Hard constraints

* *No test runs of any kind*, complete or partial, also not as a manual baseline in a Hop, and none to reproduce a historical defect. Evidence is `make lint`, `make format-check`, `make docs-render`. Reading tests to establish what a regression test covers is allowed.
* Writes only to the scope above. No change to source, tests, scripts, configuration, skills, governance, `_open.adoc`, other backlog records, the M1 conventions, the catalog, the architecture-reconstruction package or the documentation-architecture package (other than the named review artifacts and the result artifact).
* No archiving, moving, closing, deferring or superseding of anything on your own authority. No new maintainer-reserved decision.
* The two sibling triage Commissions edit other records; do not touch them even if a cross-reference needs a correction: list it as a question.
* Mark what you measured (`[M]`, with the command), read (`[V]`, path and line), infer (`[H]`), could not establish (`[G]`).

## How to work

Start from the archive inventory rows and the Git facts; read closely the records whose status is contested or whose evidence is thin; survey the rest mechanically and say which is which. One complete candidate per Worker Hop; later Hops for reviewer findings. The broad review samples at least ten records (or all if fewer) against their cited evidence, checks that no token overstates the state, that no reserved decision was taken, that the M1 conventions are applied exactly, and that nothing outside the scope changed. The focused review checks rendering, links and the result table.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

Every record in scope carries exactly one lifecycle token, each justified by cited evidence; BUG records carry `Defect::` with evidence; stale or contradictory status lines are corrected with evidence; no reserved state is set without a cited maintainer statement; the result artifact has the per-record table, the five groups and (for the BUG group) the overview of still-existing bugs; missing evidence is marked; `make lint`, `make format-check` and `make docs-render` pass; no test was run; no file outside the scope changed; the independent broad review sampled the records against their evidence and its verdict is accept.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, widening of scope, or authorization of another Work Item. Any move, archiving or closure; M3 to M9 are later steps; no test-suite run.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
