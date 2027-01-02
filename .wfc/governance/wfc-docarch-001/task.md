# DOC-AR: Documentation architecture and lifecycle consolidation -- target picture and migration plan

This is a pure analysis and planning Commission (maintainer order of 2027-01-02, "Documentation Architecture and Lifecycle Consolidation"). It runs in parallel to the architecture and refactoring campaign, which keeps its priority. It produces a compact AsciiDoc planning package. It implements nothing: no migration, no move, no archiving or closing of any backlog item, no change to the catalog generator.

## Motivation and starting observations (the maintainer's, to verify, not to assume)

WFC has grown from about 800 commits, no Claude adapter and no PyPI release (mid-November 2026) to five beta releases and a much larger product. Level 1 is expected to be an extension of a largely mature Level 0, not a rebuild. The software architecture is being consolidated; the information architecture needs the same. Observations of the maintainer, each to be *re-measured by you* (with the catalog and `rg`), with the method stated:

* `docs/warm_storage/post-beta-planning/` has become a catch-all whose name no longer structures anything after five beta releases;
* the document catalog lists about 1,315 documents, about 565 in warm storage and about 497 under `post-beta-planning`; for about 270 of those 497 the file name suggests a review artifact (a heuristic observation, not a classification);
* the backlog has about 69 FTRs and 29 BUG records, many probably done, superseded or otherwise overtaken;
* warm storage holds finished investigations that are not subject of active work (for example `persistent-hops-architecture`);
* earlier curation and archiving campaigns did groundwork that is to be used.

## Goals and quality requirements (assess the architecture against these)

. *Human readability:* a person new to the project can orient themselves easily (essential given the intended internal adoption of WFC).
. *Token efficiency:* agents find relevant information with as little unnecessary context as possible.
. *Context Sculpting:* technical findings, requirements, historical decisions and review artifacts can be included in or excluded from a work context *independently of each other*, with few `context_view` declarations.
. *Cold storage as long-term memory:* explicitly not a data graveyard. It holds knowledge not needed in the active context by default but deliberately reactivatable: findability, understandability, provenance and selective reactivation are quality requirements.
. *Backlog transparency:* the backlog shows actual outstanding need; finished, superseded and deferred items are distinguishable.
. *Provenance:* historical findings, decisions, review results and their relations to the items concerned stay traceable.
. *Sustainability:* the target structure can be kept up with reasonable ongoing effort and avoids renewed uncontrolled accumulation.
. *Continuity:* usable existing mechanisms are reused; there is no mandate to reinvent working concepts or infrastructure.

## Independent assessment and avoiding conservatism

The existing documentation architecture is the *object* of the study, not its sole yardstick. Earlier decisions and accepted reviews may have been entirely appropriate at the time without being optimal under today's requirements. Earlier campaigns showed that historical reviews and accepted decisions can make an independent reassessment harder and can encourage an inherent conservatism in LLM agents. Therefore:

* derive recommendations from the current maintainer goals above and from the actual inventory;
* distinguish historical rationale from present requirements;
* justify both keeping and changing an existing mechanism;
* do not treat an earlier review's acceptance as lasting protection of what it accepted;
* equally, avoid change for its own sake.

No technical hiding of any part of the documentation is used for this Commission: the documentation is the subject. `rg`, catalog queries (`scripts/wfc_doc_catalog.py`) and the permitted mechanisms for examining Git provenance stay available to you. Use the catalog to *pre-select* sources instead of reading large amounts of historical reviews indiscriminately.

## What to reconstruct first, and how to judge each mechanism

Reconstruct the existing information architecture, at least: the documentation conventions and governance rules (`docs/ai_info/`, `docs/README.adoc`, `docs/ai_info/doc_conventions.adoc`); existing FTRs on documentation and information architecture (for example `FTR-WFC-DOCUMENTATION-INFORMATION-ARCHITECTURE-FOLLOWUP`, `FTR-WFC-CURATION-RESIDUALS`, `FTR-WFC-CATALOG-RETRIEVAL-ERGONOMICS-AND-DIAGNOSTICS`, `FTR-WFC-KNOWLEDGE-CATALOG-PILOT`); earlier documentation-curation campaigns and their results (`docs/warm_storage/post-beta-planning/doc-curation/`, `doc-curation-reviews/`, `skill-curation/`, `beta4-archive/`, `l1-inventory/` and whatever else you find); the backlog, `docs/backlog/_open.adoc`, and the existing closing and archiving mechanics; existing archive inventories and maintainer decision lists (for example the archive inventory Q1 to Q25 after 0.1.0b5); Project Memory (`docs/project_memory.adoc` and its source) and its delimitation from the backlog; warm and cold storage; the document catalog and `scripts/wfc_doc_catalog.py`; Context Sculpting and the retrieval sidecar; the Project History and the separate run-evidence repository (`forensics/`, `archive/`); release closure and documentation upkeep (`docs/developer_guide/`, release notes, `docs/release_notes/`).

Judge each mechanism as *Retain*, *Adapt*, *Replace*, *Retire* or (only if a mechanism is truly missing) *Introduce*. Make sure nothing that already exists is treated as missing: before you propose a new mechanism, show by `rg` and catalog that none exists.

## Structural decisions to examine

*Review separation.* Examine a physical separation of historical reviews from FTRs, BUG records, concepts and technical planning documents. The aim: hide historical reviews with a few `context_view` declarations while the documents they review stay visible or retrievable; keep the relation between each review and its subject; examine also whether the same separation makes sense for *active* review artifacts, without disturbing running correction and review loops (a review artifact is a durable artifact written by a reviewer Hop at a scoped path: check what a path change would affect in the Commission machinery before you propose one).

*Backlog.* A structure by document type and lifecycle: open features, open bugs, technical debt, friction, completed, superseded, deferred. Examine the existing closing mechanics and develop a procedure for evidence-based backlog triage. For BUG records, it must later be traceable which bugs still exist, which are demonstrably fixed and where further investigation is needed. Implementation, independent acceptance and formal closure must not be equated.

*Warm storage.* A thematically stable structure that can replace the catch-all `post-beta-planning`; traceable criteria for when a document or concept stays warm and when it moves into long-term memory.

*Cold storage.* A structure supporting long-term reuse and targeted retrieval, preserving the earlier release-based provenance where it has real use.

*Document catalog.* To what extent does the existing catalog already support the target architecture and its upkeep? Identify needed extensions, justified by concrete requirements. Examine its current size limit and the long-term viability of that limit. *No change to the generator is made in this Commission.*

## Deliverables (the scope admits exactly these files)

All under `docs/warm_storage/post-beta-planning/documentation-architecture-consolidation/`:

* `README.adoc`
* `01-inventory-and-assessment-of-mechanisms.adoc`
* `02-target-architecture.adoc`
* `03-migration-plan.adoc`
* `04-maintenance-concept.adoc`
* `05-maintainer-decisions.adoc`
* `06-appendix-measurements.adoc`

and the review artifacts `docarch-broad-review.adoc` and `docarch-focused-review.adoc` (written only by the reviewers).

The package contains: (1) an inventory and assessment of existing mechanisms (Retain/Adapt/Replace/Retire/Introduce, each with reason); (2) a target picture with a concrete directory structure, document types, authorities and lifecycles; (3) an implementation-ready migration plan including backlog triage, a warm-storage inventory, review separation, preservation of provenance and references; (4) a concept for ongoing upkeep, especially tied to the closure of development programmes and releases; (5) a consolidated list of maintainer decision questions. Use diagrams where they truly improve understanding (PlantUML as plain `[source,plantuml]` listing blocks, as in the architecture-reconstruction package). Keep the package compact: do not produce a disproportionately large body of documentation about cleaning up documentation. Complete file-by-file triage and migration are later steps; this analysis must prepare them sensibly (representative samples and measured classification rules, not a full listing). `06-appendix-measurements.adoc` holds the measurements and any script used to make them (runnable read-only, with its method).

## Hard constraints of this Commission

* *No test suite runs of any kind*, neither complete nor partial, also not as a manual baseline measurement inside a Worker or Reviewer Hop. Do not run `make test`, `pytest` or any test file. The declared evidence is `make lint`, `make format-check` and `make docs-render` (the Coordinator runs them after your Hop).
* Read access to documentation, source code and tests is allowed and required for the study; *writes* are limited to the scope above.
* No change to source code, tests, scripts, configuration, skills, governance rules or existing technical documents. No change or move inside the architecture-reconstruction package (that campaign is running). No archiving or closing of any backlog item before maintainer acceptance. No change to `scripts/wfc_doc_catalog.py` or the generated catalog.
* A migration proposal is a proposal: it authorizes nothing and moves nothing.
* Mark what you measured (`[M]`, with the command), what you read (`[V]`, with path and line), what you infer (`[H]`) and what you could not establish (`[G]`). Counts are from your own commands against the checkout, never copied from this text.

## Evidence labels

`[V]` verified by reading the cited file and lines; `[M]` measured by a command you ran; `[H]` hypothesis or inference; `[G]` evidence gap; `[D]` a design decision with its reason.

## How to work

Start with the catalog to pre-select; read closely what your conclusions rest on, and survey the rest mechanically (and say which is which). Verify each count you state. One complete candidate per Worker Hop; use the later Hops for reviewer findings. The independent reviewers verify sampled measurements by re-running the commands, check that no existing mechanism is listed as missing, and test the target picture against the eight goals and the constraints.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

The package exists with the files named above, renders strictly and passes `make lint` and `make format-check`; it contains the five deliverable parts; each existing mechanism has a disposition with a reason; the target picture names concrete directories, document types, authorities and lifecycles and is checked against the eight goals; the migration plan is implementation-ready (ordered steps, prerequisites, risks, rollback, qualification per step) and keeps provenance and references; the maintenance concept ties upkeep to programme and release closure; the decision questions are consolidated; every count is measured with a stated method; nothing existing is treated as missing without a search; no file outside the scope changed; the independent broad review re-ran a sample of the measurements and the focused review checked the structure and render.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, widening of scope, or authorization of another Work Item. Any move, rename, archiving or closure of a document or backlog item; any change to the catalog generator or other scripts; any test-suite run.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
