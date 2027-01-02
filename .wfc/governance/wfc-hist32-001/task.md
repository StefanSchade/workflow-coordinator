# HIST-32: Project History chapter 32, "From Emergent Architecture to Intentional Architecture"

This is a documentation Commission of the Workflow Coordinator project (maintainer order of 2027-01-02): add one chapter to the Project History. It changes documentation only: no product code, no tests, no configuration, no Runtime change, no push.

## The chapter

Write chapter 32 of the Project History as `docs/cold_storage/project_history/0.1.0b5/32-from-emergent-architecture-to-intentional-architecture.adoc`, and register it in `docs/cold_storage/project_history/README.adoc` the way chapter 30 (`0.1.0b4/30-after-the-release-of-0-1-0b4.adoc`) and chapter 31 were registered (read both chapters, their entries in the README, its preamble and its source map first and follow the conventions found there: headings, dates as author dates, evidence style, the non-authorizing tone, the cross-reference and moved-path tables where they apply). Chapter 32 continues the history after the release of 0.1.0b5 (30 December 2026); the directory `0.1.0b5/` holds chapters 31 and 32 as the directory `0.1.0b4/` holds the post-release chapter 30. If you find that the README's structure calls for a different placement, say so in your report and keep the file path named here (the scope admits exactly these two files).

Theme: *From Emergent Architecture to Intentional Architecture.* The chapter is a connected, readable narrative, not a chronological list of every Commission or review finding. It covers:

. the empirically grown architecture up to Beta 5;
. the transition from exploratory feature development to deliberate consolidation, and why it was made;
. motivation, course and findings of the architecture reconstruction (AR-1a to AR-1e);
. the initially conservative result of the consolidation planning (AR-2, document 13) and why it was conservative;
. the independent reassessment with Context Sculpting (AR-2a-1) and the subsequent confrontation (AR-2a-2): what was set up, what it showed, what it cannot show;
. the maintainer decisions that followed (D0 route B and the decisions on options 1 to 11);
. the development of the concrete target architecture and the migration plan (AR-2b-1, AR-2b-2);
. the start of the preparatory architecture safeguards, *as far as actually reached at the cut-off* (see the digest's cut-off section: state only what the digest and the repository show).

Audience: a maintainer or a third party who wants to understand how and why the architecture work was organised, without reading the Commissions. Length: as long as the story needs, in the register of the existing chapters.

## Sources

The product repository (your checkout) holds the documents you may cite: the package `docs/warm_storage/post-beta-planning/architecture-reconstruction/` (documents 01 to 20, review artifacts, README), the backlog records, and the Git history of `main`. Read what you cite. Everything else you need from outside the repository is in the evidence digest below; it is curated, not exhaustive. You cannot read the run-evidence repository and must not try; cite it by the paths and commits the digest gives, and do not restate its primary evidence.

Rules of use:

* State each claim at the strength the source supports. The digest marks observations ([B]), interpretations ([P]) and open hypotheses ([O]); keep that difference visible in the prose (for example "the records show", "one plausible reading", "not established").
* The independent reassessment was *not a controlled experiment* (information base, goals and task shape changed together); say so in the chapter, and do not present the comparison as proof that Context Sculpting caused any difference.
* Commit references: use short commit ids that exist on `main` (check each with `git log`) and the evidence-repository references exactly as given in the digest. No invented ids, dates or counts.
* No sensitive content and no bulk duplication of primary evidence: no credentials, no tokens, no transcript excerpts; figures only where the digest gives them.
* The chapter is non-authorizing; it records what happened and what was decided by whom, and decides nothing.

## Evidence digest (curated; this is the only channel to the run-evidence repository)

### Digest 1. Campaign timeline (Git `main` of the product repository; local only, nothing pushed)

Code baseline of the reconstruction: `a4743749` (merge of `wfc-rcl-001`, 2026-12-31); `src/`, `tests/` and `scripts/` are unchanged by the reconstruction documents themselves. Order and merges [B, Git]:

* 2026-12-25: initiative record `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION` recorded (deferred; documentation and planning only; working-draft map of the maintainer explicitly "not a statement about the architecture actually implemented"). Bounding record of 2026-09-24 (`FTR-WFC-ARCHITECTURAL-CORE-AND-CONSOLIDATION-BOUNDARIES`): preserve the deterministic core and effect shell; no cleanup program.
* 2026-12-28: the same record received a section on test-suite runtime (full suite about 1270 to 1320 s against a 1500 s per-command cap; suites run one after another).
* 2026-12-31 to 2027-01-01, reconstruction AR-1 (documents 01 to 11 and the consolidated model 09 to 12), merges: AR-1a `b50b265b` (method, static survey, semantic core), AR-1b `bf71eb20` (Level-0 shell, front door, persistence, evidence), AR-1c `8d37684a` (execution port, boundary, adapters), AR-1d `ac120cea` (test architecture, differentiated qualification; a first attempt was stopped and a successor completed), AR-1e `23e80684` (consolidated as-is model, views, problems and latent functionality; hop budget 24).
* 2027-01-01: PDF tooling `36f7fa04` (`make architecture-draft-pdf`, `make technical-model-pdf`; the PDF is generated, not versioned).
* 2027-01-01: AR-2 `1e76f56f` (document 13, preliminary consolidation plan).
* 2027-01-01: AR-2a-1 `d4519134` (document 14, independent initial assessment under a Context Sculpting view), AR-2a-2 `ce28c48e` (document 15, confrontation and options decision).
* 2027-01-01: AR-2b-1 `fad6e9a8` (documents 16 and 17, target architecture and its views).
* 2027-01-02: AR-2b-2 `5a7e047f` (documents 18 to 20: migration plan, test reliability and component qualification, end-to-end commission sequence; correction of the truncated hierarchical diagram in document 10).
* 2027-01-02: first preparatory safeguard, slice P1 (slice S2.1 of document 18: pin the import sets and banned calls of `model` and `reducer` by an architecture test), merged as `c28c02f7`. Slice P2 (hardening of the silent weakenings of existing guards, S2.2) was started afterwards and slice P3 (stale docstrings) is planned. *Cut-off rule:* describe as reached only what `git log main` shows at your base commit; anything the repository shows as merged after P1 you may add; anything not merged is "planned" or "in progress" and is described as such.

### Digest 2. Commission facts (archives in the run-evidence repository, `archive/unclassified/`; statuses and Hop counts from the archived manifests; all runs `robust@v2`, subscription access, bubblewrap boundary)

All bindings as approved: Worker and Correction `claude-opus-5-5` high; broad review `claude-fable-5-2` high; focused review `claude-sonnet-5-5` high.

* AR-1a 14 of 16 Hops, AR-1b 6 (one interruption resumed), AR-1c 5, AR-1d 9 (after a first attempt that stopped at its first Hop with a preserved unreviewed candidate), AR-1e 11 of 24.
* AR-2: 7 of 16 Hops, two quiescent interruptions resumed; AR-2a-1: 8 of 16, no interruption; AR-2a-2: 5 of 16; AR-2b-1: 14 of 16, three interruptions resumed; AR-2b-2: 8 of 24; P1: 2 of 8.
* Output tokens per Hop for AR-2a-1 (8 Hops, 357,817 in total): worker 138,103; broad review 56,499; correction 29,477; focused review 16,973; broad review 49,510; correction 8,585; focused review 11,575; final broad review 47,095. Output tokens of the AR-2 and AR-2a-2 worker Hops were 128,054 and 128,527.
* Evidence-repository commits of the final archives: AR-2 `74b5208`, AR-2a-1 `0cfb7d4`, AR-2a-2 `c40e3dd`, AR-2b-1 `9850dfa`, AR-2b-2 `2aa33c2`, P1 `866f590` (repository `workflow-coordinator-run-evidence`, archive paths `archive/unclassified/workflow-coordinator-run-<run id>`).
* The number of review rounds: AR-2a-1 had two rounds of "changes required" before the third broad review accepted.

### Digest 3. The independent reassessment (forensic report, evidence repository commit `d28d035`)

Report: `forensics/self-development/wfc-architecture-reassessment-context-sculpting-20270101-01/architecture-reassessment-context-sculpting-2027-01-02.adoc`; data `data/runs.csv`, `data/hop-usage.csv`, `data/ar2a1-context-view.csv` in the same directory. Findings [B unless marked]:

* Setup: the archived `context-view.json` of AR-2a-1 has 8 records (one per invocation, all phases including both reviews), each with the same 19 declarations, all `hidden`, none visible-exception: the initiative record, the bounding record of 2026-09-24, `docs/cold_storage`, documents 12 and 13, the package README and the review artifacts of AR-1a to AR-1e, AR-2 and the PDF tooling. Documents 01 to 11 stayed visible (they carry some evaluative statements, which document 14 names itself). The task text was a visible channel and stated the new quality goals, the eleven options and two directions on the latent mechanisms.
* Effect of the separation: document 14 contains no reference to the hidden documents and the hop journal has no trace of them [B]; whether a Worker's own file tools could have read the hidden paths is not established by the archive [O].
* Not a controlled experiment: information base, quality goals and task shape changed together between documents 13 and 14, so no difference can be attributed to Context Sculpting alone [B as a statement of design; P for any causal reading].
* Document 13 (conservative): 33 candidate slices in six stages; decomposition only of `operator.py` and the sidecar servers, and only on a maintainer decision; explicit non-proposals for `frontdoor/lifecycle.py`, `serialization.py`, `reducer.py`, `run_serial_hops`, renames and an interpreter/reducer split, because the 2026-09-24 record and the absence of a responsibility problem entry in document 12 did not admit size, breadth or naming as reasons.
* Document 14 (independent, under the new goals: human readability, traceability and third-party assessability count as goals of their own): recommended staged decomposition of `operator.py`, a narrow one of `frontdoor/lifecycle.py`, a grammar split of `serialization.py`, a limited restructuring of `reducer.py`, early extraction of the stages of `run_serial_hops`, renames of historically named modules, no interpreter/reducer split, a deferred hierarchical package layout, explicit dependency rules first, a component map for tests, keeping the correction-convergence mechanism and examining the proof profile. It labelled every token or context saving as a hypothesis at most, measured lines and bytes instead, and stated its gaps (no Git history, no test run).
* Document 15 (confrontation) found defects in both earlier documents, for example that moving the successor block before admission would create a new import cycle (order reversed), set out two routes for the deferred options (route A: the bounding record's own conditions found met; route B: its trigger rule set aside for this initiative) and said that most of the divergence between documents 13 and 14 is explained by their inputs rather than by contradictory facts. Against document 14 it narrowed the serialization split, made the declarative rule table conditional and narrowed the interpreter single-sourcing; it confirmed the direction for the others.
* Methodological findings [P]: separate the premise from the facts before comparing; hide recommendations and not facts; name the evaluative content that stayed visible; treat the task text as an information channel; let the confrontation test the bounding records; include a mechanical dependency check; shared blind spots are not removed by independence.

### Digest 4. Maintainer decisions (order of 2027-01-01, recorded in the maintainer's messages to the operator and reflected in documents 16 to 20; cite the documents)

AR-1 accepted as a qualified working basis; AR-2 preliminary; AR-2a-1 and AR-2a-2 accepted as basis. D0: route B for all affected options (human readability, traceability and human maintainability legitimise consolidation on their own; the time- and feature-bound restrictions of the 2026-09-24 record are lifted for this initiative while its semantic, security and architectural protection principles remain). Staged decomposition accepted for `operator.py` (dependency-respecting order), `frontdoor/lifecycle.py` (explicit three-layer variant preferred), `serialization.py` (profile grammar first), the reducer (limited; precedence and effect-freedom preserved) and `run_serial_hops` (after characterisation). Responsibility-oriented module names; a hierarchical package structure designed top-down and realised low-risk; no permanent alias modules for internal historical names; a lean declarative rule table plus one AST architecture test; mechanically generated test-to-component assignment; the convergence mechanism kept and delimited; the proof profile investigated, not removed; corrections go into the current documentation and historical documents stay; test reliability is a precondition of low-risk code changes (no gate weakening, no timeout increase). Authorised next: the target architecture and migration plan (AR-2b); the preparatory safeguards S2.1 and S2.2 and obviously stale docstrings as separate Commissions; structural code moves only after the maintainer accepts the target architecture and plan. No push, no Runtime promotion, no semantic change. On 2027-01-02 the hop budget for the campaign's Commissions was allowed up to 24 for justified need within the existing limits.

### Digest 5. Limits the chapter must keep visible

* The campaign is not finished at the cut-off: the target architecture and migration plan await the maintainer's acceptance; no structural code move has started.
* The independent reassessment is one instance with one model family and one operator; its result is an example, not a proof.
* Nothing was pushed; the commits are local.


## Evidence labels

`[V]` verified by reading the cited file and lines in your checkout; `[M]` measured by a command you ran; `[D]` design decision with its reason; `[G]` evidence gap. Statements taken from the digest and not re-verified in the repository carry `[digest]`.

## How to work

Read chapters 30 and 31 and the README conventions, then the architecture-reconstruction package README and documents 13, 14, 15 and the decision-relevant parts of 16 to 20, then the digest; verify every date, id and count you use against `git log` and the documents. One complete candidate per Worker Hop. Run `make lint`, `make format-check` and `make docs-render` on your candidate (the Coordinator runs the declared evidence after your Hop). Reviewers write the durable review artifacts only when they are the reviewer.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

Chapter 32 exists at the stated path and is registered in the README in the existing manner; it is a coherent narrative covering the eight points above at the reached cut-off; every commit id, date and count is verifiable against the repository or the digest; the uncertainty of the independent reassessment is stated; no claim exceeds its evidence; no sensitive or bulk primary evidence is included; `make lint`, `make format-check` and `make docs-render` pass; the diff touches only the two files named in the scope and the review artifacts; the independent broad review checked a meaningful sample of the chapter's claims against the repository and the digest, and the focused review checked the README registration and the strict render.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, widening of scope, or authorization of another Work Item. Any change outside the two named documentation files; any change to `src/`, `tests/`, `scripts/`, gates, test selection or timeouts; any statement that a maintainer decision was taken which the digest or the repository does not record.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
