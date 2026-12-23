# Knowledge infrastructure, document governance and project memory: architecture concept

Produce an *architecture concept* for the systematic indexing and use of the project knowledge present in a repository. This is a planning and documentation Commission: it implements nothing, changes no product code, test, configuration, skill or script, and authorizes nothing.

## Predecessor state (this is a continuation Commission)

Predecessor `wfc-kinf-003` (Hops: draft re-verification, independent Broad Review with three blocking Findings F001-F003 recorded in `docs/warm_storage/post-beta-planning/knowledge-infrastructure/kinf-broad-review.adoc`, then a correction Hop) was stopped mechanically: its correction Hop rewrote the documents but its commit was refused, and same-Run recovery was impossible. The operator restored that uncommitted correction draft in your checkout (the top commit, message `docs(salvage)`). Treat it as an unreviewed correction draft: in your first Hop read the recorded Broad Review (F001-F003 and its other remarks), verify each Finding is actually resolved in the current documents against repository sources, finish any open correction, cut redundancy; do not rewrite wholesale and do not edit the existing review artifact. An independent Broad Review of the result follows. All requirements below are unchanged.

## Inputs (all in your checkout; verify before relying)

* Input digest: `docs/warm_storage/post-beta-planning/knowledge-infrastructure/inputs/knowledge-infra-inputs.adoc` (facts about ASE task plans and lifecycles and about the Spreadsheet-Handling core's project memory, each labelled with its source; use as input, not as authority).
* The WFC Document Catalog (`scripts/wfc_doc_catalog.py`, `make doc-catalog`, generated catalog files, `docs/` conventions), the WFC Project Memory as it exists in this repository (search for `project_memory`, `current_context`), the documentation and governance conventions (`docs/ai_info/_ai_info.adoc`, `.wfc/governance/`), the backlog (`docs/backlog/` FTR/BUG/FRICTION records and `_open.adoc`), reviews, Findings and decisions records, work items and Run evidence references.
* Requirement RQ12 and the Level-1 concept: `docs/backlog/FTR-WFC-LEVEL1-DETERMINISTIC-ORCHESTRATION-CAPABILITIES.adoc`, `docs/warm_storage/post-beta-planning/level1-orchestration-capabilities/`; the Knowledge Service records under `docs/warm_storage/post-beta-planning/knowledge-service/` as far as they describe it as retrieval infrastructure.

*Step 0.* Open the input digest and the catalog script. If either is unreadable from your view, stop at once with an escalation of kind `prerequisite`.

## Brief (binding for content; German source, paraphrased)

Investigate first the existing functionality and concepts. Target picture:

a) *Deterministic knowledge access.* A machine-readable index, generated as automatically as possible, over the project artefacts and their relationships: stable identities; status and authority; document type and lifecycle; relationships between requirements, reviews, Findings, decisions, work items and implementing Runs; dependencies and relevant evidence. Avoid manually maintained parallel truths; examine how existing documents act as canonical sources from which indexes are derived deterministically.

b) *Consumer conventions.* Which minimal generic governance core is needed for mechanised development control, and which concrete documentation conventions can remain with the consumer; repository-level configuration and extension points.

c) *Project memory.* The link between long-lived strategic concerns, relevant events and insights, decisions, and operative work and planning. A concern must not by its mere existence create new authority or binding requirements. How can a Level-1 agent take relevant strategic concerns into account when planning without constantly reading the whole project?

d) *Efficiency and immediate benefit.* Which parts could already help today's probabilistic Level-1 coordinator: targeted retrieval of relevant knowledge; context selection; status determination; navigation of document relationships; avoiding redundant documentation; better documentation quality and density. Treat the Knowledge Service as future retrieval infrastructure and distinguish its semantic knowledge access from deterministic, repository-local project-state access.

## What to produce

New documents in the scope directory `docs/warm_storage/post-beta-planning/knowledge-infrastructure/` (the input directory is part of it; do not modify the input digest): `README.adoc` (purpose, non-authorizing status, reading order, one-page summary, recommendation, decisions requested), the concept documents you consider necessary (suggested: what exists today verified in source; the target model and identity/authority/relationship rules; architecture alternatives with trade-offs; the generic core versus consumer conventions; project memory and Level-1 planning use; relation to the Knowledge Service and to ASE-style task lifecycles; recommended small, independently usable first slices with effort and benefit; risks), plus the two review artifacts named below (written by the reviewers). Compact and dense, well under 120 KB in total.

## Method requirements

Label every substantive claim *verified in source/records*, *from the input digest*, *hypothesis* or *prospective requirement*. Recompute any number you cite from the repository. Say where an idea is unsupported, redundant with an existing capability, or counterproductive, and propose better alternatives.

## Out of scope

Everything outside the scope directory; implementing any mechanism; authoring implementation Commissions.

## Rules

Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (run Python only as `PYTHONDONTWRITEBYTECODE=1 python -B ... -p no:cacheprovider`). Trusted evidence: `make lint` and `make docs-render`. The independent Broad Reviewer always writes its review artifact with a CommitIntent, also when it raises blocking Findings. A Finding is blocking only if it would make a conclusion unsupported, wrong or unsafe, or the concept unimplementable.

## Acceptance

The documents exist in the named directory and cover a) to d); alternatives, a recommendation, the generic-core/consumer split, identity and authority rules, project-memory use by Level 1, the Knowledge-Service distinction, candidate first slices with effort and risks, and explicit maintainer decisions are given; claims are labelled; the independent Broad Review accepted or its blocking Findings were corrected and re-reviewed; `make lint` and `make docs-render` pass.

## Withheld authority

No push, tag, release, publication, Runtime promotion, configuration or skill change, change outside the scope, or authorization of any implementation Commission.

## Default escalation

Record an uncertainty in the documents with a recommendation and continue; stop only if the work cannot be performed, and say precisely why.
