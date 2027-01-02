# DOC-M2 (FTR records M to Z, FRICTION and TECH-DEBT records): evidence-based backlog triage -- status facts and tokens, no moves

Step M2 of the accepted documentation migration plan (`docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/03-migration-plan.adoc`, steps table and section "Evidence-based backlog triage"). The maintainer accepted the package with decisions DA-01 to DA-12 on 2027-01-02, M1 (conventions) is merged, and M2 is released for autonomous execution. This Commission covers *FTR records M to Z, FRICTION and TECH-DEBT records* (26 records). Two sibling Commissions cover the other record groups in parallel; they edit disjoint records.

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

Write `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/m2-ftrm-triage.adoc` (new): a table per record (record, token, `Defect::`, evidence cited, change made, question for the maintainer), then groups prepared for the later closure decision so that the maintainer has little single-case work: (1) provably finished, closable together; (2) superseded or deferred, with the statement that carries it; (3) still relevant features or bugs; (4) fixed but without verification evidence; (5) individual cases that really need a decision. Reference inventory questions Q1 to Q25 and G1 to G5 where a record touches one, do not rebuild the inventory. For the BUG group also a compact overview of the bugs that *still exist* after the triage (present, unconfirmed, fixed-unverified). Label claims `[V]`, `[M]`, `[H]`, `[G]`.

## Git facts (read on the host, mechanical, at the Hop base)

The read-only Git sidecar (`git_read`) is not configured in `.wfc/config.yaml`; adding it is a maintainer configuration decision that is pending. You therefore have no Git in the boundary. These facts were extracted on the host with `git log --follow`, `git log --merges --grep` and `git tag --contains` over the committed history. They are mechanical and may be incomplete (a WorkItem whose merge subject does not name it is not found); absence here is not proof of absence:

- `FRICTION-WFC-L1-OPERATING-PRACTICE-FOR-SKILL-REVISION.adoc`: 1 commit(s); first `8008a4f1 2026-12-23 docs(backlog): record two test bugs and `; last `8008a4f1 2026-12-23 docs(backlog): record two test bugs and two operator frictions [WI-BL-`
- `FRICTION-WFC-STAGED-INPUTS-INVISIBLE-UNDER-BUBBLEWRAP.adoc`: 1 commit(s); first `8008a4f1 2026-12-23 docs(backlog): record two test bugs and `; last `8008a4f1 2026-12-23 docs(backlog): record two test bugs and two operator frictions [WI-BL-`
- `FTR-WFC-MCP-REFERENCE-SERVER-AND-LIVE-QUALIFICATION.adoc`: 4 commit(s); first `d4babdaf 2026-12-17 docs(generic-mcp-integration): move and `; last `4ed2bdc7 2026-12-19 test(mcp): add the reference MCP server and the conformance cases CC-1`
  - WorkItems cited in the record and their integration commit: WI-GM-S0A->cc1f4969 2026-12-18 (non-merge) first-tag v0.1.0b5; WI-GM-S0B->3d812eb8 2026-12-18 (non-merge) first-tag v0.1.0b5; WI-GM-S2->99e7fc2f 2026-12-19 (non-merge) first-tag v0.1.0b5; WI-KSR-2->5465a836 2026-12-17 first-tag v0.1.0b5
- `FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE.adoc`: 5 commit(s); first `d4babdaf 2026-12-17 docs(generic-mcp-integration): move and `; last `ac12ed97 2026-12-19 feat(mcp): dispatch declared external MCP services to a Hop [WI-GM-S4B`
  - WorkItems cited in the record and their integration commit: WI-GM-S0A->cc1f4969 2026-12-18 (non-merge) first-tag v0.1.0b5; WI-GM-S3->7025ff6c 2026-12-19 (non-merge) first-tag v0.1.0b5; WI-GM-S4A->6988a6a1 2026-12-19 (non-merge) first-tag v0.1.0b5; WI-GM-S4B->3ef03bfe 2026-12-19 (non-merge) first-tag v0.1.0b5; WI-KSR-2->5465a836 2026-12-17 first-tag v0.1.0b5
- `FTR-WFC-MCP-SHARED-SIDECAR-REFACTORING.adoc`: 4 commit(s); first `d4babdaf 2026-12-17 docs(generic-mcp-integration): move and `; last `cdb2570f 2026-12-19 docs(sidecar): record the architecture test change in the GM-S1 status`
  - WorkItems cited in the record and their integration commit: WI-GM-S0A->cc1f4969 2026-12-18 (non-merge) first-tag v0.1.0b5; WI-GM-S1->27e6b8f4 2026-12-19 (non-merge) first-tag v0.1.0b5; WI-KSR-2->5465a836 2026-12-17 first-tag v0.1.0b5
- `FTR-WFC-NO-PROGRESS-STOP.adoc`: 1 commit(s); first `7c88c6de 2026-12-29 docs(qualification): supplementary Runs `; last `7c88c6de 2026-12-29 docs(qualification): supplementary Runs F-H, criteria comparison, no-p`
- `FTR-WFC-OPERATIONAL-PROVENANCE-PILOT.adoc`: 8 commit(s); first `2d4d84e1 2026-11-16 docs: plan modular models, document cata`; last `de3eb133 2026-12-14 docs(curation): record the reference-models product acceptance and arc`
  - WorkItems cited in the record and their integration commit: WI-WFC-FINDING-DELTA-COMPATIBILITY-SHIM-FIX-001->3f39e694 2026-09-30 (non-merge) first-tag v0.1.0b1
- `FTR-WFC-OPERATOR-SCAFFOLDING-AND-CLI-ERGONOMICS.adoc`: 5 commit(s); first `0775b786 2026-11-26 docs(planning): Beta-2 operator-efficien`; last `575d74ef 2026-12-14 docs(curation): archive the remaining 0.1.0b2 operator-efficiency reco`
- `FTR-WFC-P1-RESIDUAL-REQUIREMENTS.adoc`: 1 commit(s); first `8d4c28c6 2026-12-14 docs(curation): check the p1 plan covera`; last `8d4c28c6 2026-12-14 docs(curation): check the p1 plan coverage, carry the h2 remainder int`
- `FTR-WFC-PHASE-SCOPED-RESULT-SCHEMA.adoc`: 7 commit(s); first `56afccc0 2026-09-23 docs(backlog): preserve deferred WFC har`; last `8d4c28c6 2026-12-14 docs(curation): check the p1 plan coverage, carry the h2 remainder int`
- `FTR-WFC-PHASE-WRITE-SCOPE-ARTIFACT-ISOLATION.adoc`: 2 commit(s); first `e68f82b5 2026-10-30 docs(backlog): record Front Door finding`; last `a322a4c2 2026-11-25 docs(backlog): revise the Execution Boundary umbrella and derive Slice`
- `FTR-WFC-PROGRESSIVE-WORKER-EXECUTION.adoc`: 1 commit(s); first `ce69a9b4 2026-11-11 docs(backlog): record FTR-WFC-PROGRESSIV`; last `ce69a9b4 2026-11-11 docs(backlog): record FTR-WFC-PROGRESSIVE-WORKER-EXECUTION as explorat`
- `FTR-WFC-PROVIDER-EXECUTABLE-EARLY-REFUSAL.adoc`: 3 commit(s); first `f3ea3cab 2026-12-16 docs(backlog): record the Codex provider`; last `e0e1aefc 2026-12-16 docs(beta4): record the maintainer's acceptance of the Codex qualifica`
- `FTR-WFC-PROVIDER-LIMIT-DETECTION.adoc`: 4 commit(s); first `72a3f8bf 2026-12-23 docs(backlog): analyse controlled pause,`; last `8c395611 2026-12-28 docs(backlog): drop the link to a focused review that was not written`
  - WorkItems cited in the record and their integration commit: WI-L1-002->eb46c5ec 2026-12-28 (non-merge) first-tag v0.1.0b5; WI-PAUSE-001->dfe082e3 2026-12-23 (non-merge) first-tag v0.1.0b5
- `FTR-WFC-RELEASE-PROCESS-FIRST-RUN-FINDINGS.adoc`: 2 commit(s); first `f1312ccb 2026-12-30 docs(backlog): record 0.1.0b5 release-pr`; last `84fd806a 2026-12-30 feat(release): add the ES-7 credential lifecycle with token-file check`
  - WorkItems cited in the record and their integration commit: WI-RELEASE-CREDENTIAL-LIFECYCLE-001->1e37fdef 2026-12-31 (non-merge) untagged
- `FTR-WFC-RELEASE-PROCESS-SIMPLIFICATION.adoc`: 3 commit(s); first `695a0f33 2026-12-16 docs(planning): add the release-process-`; last `f1312ccb 2026-12-30 docs(backlog): record 0.1.0b5 release-process and runtime-observabilit`
- `FTR-WFC-REPOSITORY-HYGIENE.adoc`: 2 commit(s); first `65c58809 2026-12-12 docs(backlog): add repository hygiene as`; last `4fdf84e0 2026-12-12 docs(backlog): consolidate deterministic Level-1 orchestration capabil`
- `FTR-WFC-RUN-CHECKOUT-PREPARATION.adoc`: 6 commit(s); first `0775b786 2026-11-26 docs(planning): Beta-2 operator-efficien`; last `575d74ef 2026-12-14 docs(curation): archive the remaining 0.1.0b2 operator-efficiency reco`
- `FTR-WFC-RUNTIME-OBSERVABILITY-PROJECTION.adoc`: 2 commit(s); first `f1312ccb 2026-12-30 docs(backlog): record 0.1.0b5 release-pr`; last `bea24685 2026-12-30 docs(backlog): correct ES-2 and ES-7 preflight statements in release c`
- `FTR-WFC-SCOPE-ESCALATION-CONTINUATION.adoc`: 5 commit(s); first `8a0d32bf 2026-09-30 docs(wfc): WI-WFC-SCOPE-ESCALATION-CONTI`; last `dcd1a057 2026-11-10 docs(history): archive sources and record pre-beta project history`
- `FTR-WFC-SELF-DEVELOPMENT-EXECUTION-INTEGRATION-DEBT.adoc`: 4 commit(s); first `affc5799 2026-11-06 docs(backlog): record execution-integrat`; last `664d2a65 2026-11-22 docs(WI-WFC-POSTBETA-D3-WARM-GROUPING-005): H001 group warm storage in`
- `FTR-WFC-SINGLE-GATE-LIST.adoc`: 5 commit(s); first `47123864 2026-12-23 docs(backlog): record gate-coverage drif`; last `787a4f8c 2026-12-25 docs(gates): derive Commission evidence sequence from the gate manifes`
  - WorkItems cited in the record and their integration commit: WI-GATES-S1-001->3201db3e 2026-12-23 (non-merge) first-tag v0.1.0b5; WI-GATES-S2-001->0b3a65e8 2026-12-23 (non-merge) first-tag v0.1.0b5; WI-GATES-S4-004->65737f2a 2026-12-25 (non-merge) first-tag v0.1.0b5
- `FTR-WFC-STOPPED-RUN-CONTINUATION-ECONOMY.adoc`: 6 commit(s); first `0775b786 2026-11-26 docs(planning): Beta-2 operator-efficien`; last `575d74ef 2026-12-14 docs(curation): archive the remaining 0.1.0b2 operator-efficiency reco`
- `FTR-WFC-TRUSTED-GIT-FILTER-COMPATIBILITY.adoc`: 1 commit(s); first `e4124e84 2026-11-23 docs(postbeta-docc): README entry points`; last `e4124e84 2026-11-23 docs(postbeta-docc): README entry points, Agentic Anything Factory ter`
- `FTR-WFC-UNFAMILIAR-USER-TRIAL.adoc`: 4 commit(s); first `2050750d 2026-12-14 docs(backlog): record the beta-1 epic cl`; last `51dc201d 2026-12-15 docs(curation): gather the second skill series and dissolve docs/revie`
- `TECH-DEBT-WFC-LEGACY-COMMIT-MECHANICS.adoc`: 1 commit(s); first `c459e918 2026-11-17 chore: commission SEC-03 Git authority c`; last `c459e918 2026-11-17 chore: commission SEC-03 Git authority correction`


If you need a history fact that is not here, state the gap as `[G]`; do not guess.

## Scope (exactly these files)

* the 26 records: `FRICTION-WFC-L1-OPERATING-PRACTICE-FOR-SKILL-REVISION.adoc`, `FRICTION-WFC-STAGED-INPUTS-INVISIBLE-UNDER-BUBBLEWRAP.adoc`, `FTR-WFC-MCP-REFERENCE-SERVER-AND-LIVE-QUALIFICATION.adoc`, `FTR-WFC-MCP-SECURITY-AUTHORIZATION-AND-EVIDENCE.adoc`, `FTR-WFC-MCP-SHARED-SIDECAR-REFACTORING.adoc`, `FTR-WFC-NO-PROGRESS-STOP.adoc`, `FTR-WFC-OPERATIONAL-PROVENANCE-PILOT.adoc`, `FTR-WFC-OPERATOR-SCAFFOLDING-AND-CLI-ERGONOMICS.adoc`, `FTR-WFC-P1-RESIDUAL-REQUIREMENTS.adoc`, `FTR-WFC-PHASE-SCOPED-RESULT-SCHEMA.adoc`, `FTR-WFC-PHASE-WRITE-SCOPE-ARTIFACT-ISOLATION.adoc`, `FTR-WFC-PROGRESSIVE-WORKER-EXECUTION.adoc`, `FTR-WFC-PROVIDER-EXECUTABLE-EARLY-REFUSAL.adoc`, `FTR-WFC-PROVIDER-LIMIT-DETECTION.adoc`, `FTR-WFC-RELEASE-PROCESS-FIRST-RUN-FINDINGS.adoc`, `FTR-WFC-RELEASE-PROCESS-SIMPLIFICATION.adoc`, `FTR-WFC-REPOSITORY-HYGIENE.adoc`, `FTR-WFC-RUN-CHECKOUT-PREPARATION.adoc`, `FTR-WFC-RUNTIME-OBSERVABILITY-PROJECTION.adoc`, `FTR-WFC-SCOPE-ESCALATION-CONTINUATION.adoc`, `FTR-WFC-SELF-DEVELOPMENT-EXECUTION-INTEGRATION-DEBT.adoc`, `FTR-WFC-SINGLE-GATE-LIST.adoc`, `FTR-WFC-STOPPED-RUN-CONTINUATION-ECONOMY.adoc`, `FTR-WFC-TRUSTED-GIT-FILTER-COMPATIBILITY.adoc`, `FTR-WFC-UNFAMILIAR-USER-TRIAL.adoc`, `TECH-DEBT-WFC-LEGACY-COMMIT-MECHANICS.adoc` (all under `docs/backlog/`);
* `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/m2-ftrm-triage.adoc`;
* the review artifacts `m2-ftrm-broad-review.adoc` and `m2-ftrm-focused-review.adoc` in `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/` (written only by the reviewers).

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
