# DOC-M1: Documentation conventions for the target structure (forward only)

This is step M1 of the accepted documentation migration plan (`docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/03-migration-plan.adoc`, the step table). It is a documentation-only Commission. The maintainer accepted the package `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/` with decisions DA-01 to DA-12 and additions (below) on 2027-01-02, and released M1 for autonomous execution. The accepted target picture is `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/02-target-architecture.adoc`; read it, the migration plan and the decision questions (`05-maintainer-decisions.adoc`) first. They are your specification, with the maintainer's additions below, which take precedence where they differ.

## What M1 does

Write the target rules into the current conventions, so that Commissions created after the merge declare packages and review artifacts at the target paths. *Nothing moves, nothing is archived, no record is closed, no existing document is relocated.* Exactly these files are written:

* `docs/ai_info/doc_conventions.adoc`
* `docs/warm_storage/README.adoc`
* `docs/cold_storage/README.adoc`
* `docs/backlog/README.adoc`
* `docs/warm_storage/reviews/README.adoc`
* `docs/cold_storage/reviews/README.adoc`

and the review artifacts `m1-broad-review.adoc` and `m1-focused-review.adoc` in `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/` (written only by the reviewers).

### 1. `docs/ai_info/doc_conventions.adoc`
The knowledge lifecycle: workstream rules, the review tree, the lifecycle token, `Defect::`, the exit rules, and the updated `context_view` recipe. Reword the two sentences that today exclude lifecycle states (the plan names lines 75 and 92-93; verify them at the current file) so that they say the backlog's own schema carries the token; backlog records keep their schema and gain no additional status apparatus.

### 2. `docs/warm_storage/README.adoc`
The seven workstream rows (three reuse existing names: `coordinator-mechanics`, `front-door-and-program-lifecycle`, `documentation-and-knowledge`; new: `execution-boundary-and-capabilities`, `level1-orchestration`, `engineering-and-release`, `programmes`), the `reviews/` root, and `post-beta-planning/` *closed to new packages* (its existing content stays and is listed as being dissolved step by step). The five legacy workstreams (`claude-adapter-and-sandbox/`, `agent-public-internet/`, `test-infrastructure/`, `p35-finding-reachability/`, `projected-result-contracts/`) stay listed until they are folded (DA-04). Do not create empty workstream directories (Git tracks none); a workstream directory appears with its first package. Do not invent owners or packages; use the mapping of `03-migration-plan.adoc` (warm inventory).

### 3. `docs/cold_storage/README.adoc`
The `reviews/` tree, the thematic structure for *new* archivings (maintainer addition, below), `.ignore` and the retrieval section, the segment entry requirements (owning record, class, reactivation pointer), repository-relative moved-path tables, and the documented exception for the release tooling's two release reviews (DA-05: they stay under `docs/cold_storage/backlog/<release>/release-<release>/` until a code-scoped Commission changes `scripts/wfc_release_closure.py`; do not touch the script).

### 4. `docs/backlog/README.adoc`
The token vocabulary with the authority per token, the relation to the record's own `== Lifecycle` sections and `Priority::` headers (summarized, not duplicated; priority stays the maintainer's), `Defect::` for BUG records, the overview's selection rule and the exit rule. Do *not* yet retire the "Candidate records" list and do not restructure `_open.adoc`: that is step M5. Say in the README that M5 does that, so the text stays true until then.

### 5. The two review roots (new files)
`docs/warm_storage/reviews/README.adoc` and `docs/cold_storage/reviews/README.adoc`: the mirror rule, the WorkItem named in each review's opening, the note that the root must exist for a `context_view` entry (`view_path_absent`), and what the recipe keeps visible. Each must have real content (Git tracks no empty directory).

## Maintainer additions that take precedence over the package text

* *Cold storage is long-term memory, not a graveyard.* Findability, understandability, provenance and selective reactivation are quality requirements; the content is not in the active context by default but can be reactivated deliberately. State this in the cold README and the conventions.
* *Thematic structure also in cold storage, for new archivings:* `docs/cold_storage/backlog/<segment>/<workstream>/<set>/` and `docs/cold_storage/reviews/<segment>/<workstream>/<set>/`. The release-based segmentation and `release-neutral/` stay. Already archived sets are not migrated for this reason alone; their thematic assignment is checked when they are handled in the later review separation. Historical paths stay traceable. Create no artificial time-based workstreams for old material. Adapt the review mirror rule of the plan (which has `<segment>/<set>`) accordingly, and state consistently in all files what mirrors what.
* *Processing status and contextual availability are two dimensions.* A deferred FTR does not need its whole planning package in warm storage: a completed concept without current processing or decision intent may move to cold storage while the deferred FTR stays in the backlog with a reference to it. Adapt the lifecycle and archiving criteria (including the exit rule for ownerless or consumed-input packages, DA-07) accordingly, *without introducing an additional status apparatus*.
* *Review separation and Context Sculpting* (from the final broad review of the package; read `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/docarch-broad-review.adoc`, its non-blocking observations included, and take over the open precisions relevant to the rules): historical reviews can be hidden independently of subject documents; a Run's own review artifacts stay available under the existing write grants and `context_view` rules; a review's visibility to another reviewer is declared explicitly where wanted; `hidden` is refused where the Git read capability is active in the same phase (the recipe then uses `retrievable`). Verify each of these statements against `docs/operator_manual/ch05*/02_authoring.adoc` (or wherever the current text lives) and `src/workflow_coordinator/model.py` before you write it into a convention.
* DA-03 (back-migration of historical cold reviews): a goal of the campaign with lower priority, decided after the other migration steps. State it as pending in the cold README, not as done and not as dropped. DA-06 (16 MiB runaway guard), DA-09 and DA-10 (overview restructuring, closure triage) are later steps: mention them only as planned where a rule needs the reference.

## Hard constraints

* Writes only to the files above. No change to source code, tests, scripts, configuration, skills, governance rules, `_open.adoc`, any backlog record, the generated catalog (the Operator regenerates it after the merge) or any other document. *The architecture-reconstruction package and the documentation-architecture package (other than the two review artifacts named above) are protected: do not touch them.*
* *No test suite runs of any kind*, complete or partial, also not as a manual baseline in a Hop. The declared evidence is `make lint`, `make format-check` and `make docs-render`. Read-only static inspection of tests that read the edited documents (for example by `rg`) is allowed and expected: list the tests or scripts that read these files, and check by reading that your edits cannot break them; report the result.
* Rules apply to Commissions *created after* the merge. Do not rewrite a rule in a way that contradicts a currently running Commission's declared paths. No Commission with open Run touches these files.
* No gate contract is changed or weakened.
* Every rule you write is either taken from the accepted package, from the maintainer additions above, or verified in the code or the Operator Manual; where you add a judgement of your own, label it `[D]` in the review notes, not in the convention text. Use the repository's documentation style; keep the conventions compact and avoid duplicating the package text: the convention states the rule, the package remains the reasoning.
* Every path that a convention or a recipe names and that should exist must exist at the step's head, except placeholders such as `<workstream>`; the reviewer checks this.

## Evidence labels (for the review artifacts)

`[V]` verified by reading the cited file and lines; `[M]` measured by a command; `[H]` hypothesis; `[G]` evidence gap; `[D]` design decision.

## How to work

One complete candidate per Worker Hop; later Hops are for reviewer findings. The broad review checks each rule against the specification and the maintainer additions, tests consistency between the six files, the existence of every named path, and that nothing outside the scope changed. The focused review checks rendering, links and structure.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

The six files are written as specified; each rule traces to the accepted package, a maintainer addition or a verification; the workstream, review-tree (warm and cold), token, `Defect::`, exit and cold thematic rules are stated once in the conventions and consistently in the three READMEs and the two review roots; the two sentences excluding lifecycle states are reworded; the two review roots exist with content; `post-beta-planning/` is closed to new packages; the `context_view` recipe is updated and every non-placeholder path in it exists; the release-tooling exception is documented; `make lint`, `make format-check` and `make docs-render` pass; no test was run; no file outside the scope changed; the independent broad review read the files against the specification, and its verdict is accept.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, widening of scope, or authorization of another Work Item. Any move, rename, archiving or closure of a document or backlog item (steps M2 to M9 are separate Commissions); any change to the catalog generator or other scripts; any test-suite run.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
