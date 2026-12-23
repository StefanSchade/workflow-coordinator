# Consumer-defined governance and assurance: architecture and feasibility concept

Produce a compact, independently reviewed *architecture and feasibility concept* as preparation for the later Level-1 architecture. This is a planning and documentation Commission: it implements nothing, changes no product code, test, configuration, skill or script, and authorizes nothing.

## Predecessor state (this is a continuation Commission)

Predecessor Runs of this concept (`wfc-gov-002` and earlier) wrote a draft of the documents in `docs/warm_storage/post-beta-planning/consumer-governance-assurance/` but were interrupted by provider interruptions (a usage limit, then a revoked authentication) before any independent review, and their same-Run recovery was impossible. The operator restored the last uncommitted working-tree draft in your checkout (the top commit, message `docs(salvage)`). Treat it as your own unreviewed draft: in your first Hop re-verify it critically against the repository sources, correct errors, strengthen weak labels, cut redundancy and fill gaps against the requirements below; do *not* rewrite wholesale. The independent Broad Review follows. All requirements below are unchanged.

## Inputs (all in your checkout; verify before relying)

* Abstracted, non-organisation-specific input resource: `docs/warm_storage/post-beta-planning/consumer-governance-assurance/inputs/governance-inputs.adoc` (generalised from observations of a real governance rollout; use it only for the generic structure of governance and control; never try to identify its origin; never add organisation-specific content to the repository).
* The Level-1 concept `docs/backlog/FTR-WFC-LEVEL1-DETERMINISTIC-ORCHESTRATION-CAPABILITIES.adoc` and `docs/warm_storage/post-beta-planning/level1-orchestration-capabilities/` (starting point: requirement RQ13; relate to RQ12 where needed).
* The repository's planning and state model as it exists: Commission, WorkItem, Findings, evidence and program mechanics, the review contracts (`src/workflow_coordinator/`, `docs/technical_model/`, `docs/operator_manual/`), the quick-win planning under `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/` and the new canonical gate list (`scripts/gates.yaml`, `docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc`). Start from `docs/ai_info/_ai_info.adoc`.

*Step 0 (first minutes).* Open the input resource and the Level-1 concept. If either is unreadable from your view, stop at once with an escalation of kind `prerequisite` naming exactly what failed.

## Brief (binding for content; German source, paraphrased)

Consumers should be able to bring project-specific engineering, security, compliance and governance requirements systematically into their development process (examples: secure software development, open-source policy, AI governance, architecture rules, privacy-related process requirements). The policies and criteria come from the consumer; WFC builds none of them in. Investigate:

a) *Risk-adaptive planning.* The existing or future semantic planning step should, besides functional decomposition, consider the relevance of configured governance requirements. Possible independent dimensions: protection need of the application and affected components; character of the change; size and complexity; affected functional and technical areas. Confidentiality/integrity/availability is one possible catalogue but no mandatory WFC product model; different governance areas may use different criteria.

b) *Deriving work and evidence obligations.* Assessments may yield reference architectures, checklists, deeper risk analyses, additional requirements, technical checks, independent reviews, documented decisions and exceptions. Examine how such obligations fit into the normal recursive planning and work structure. A trivial change must not necessarily need an extra Hop; where possible relevance is determined within the planning activity that happens anyway. Higher-level assessments and existing evidence must be reusable; decomposing a larger change must not lose existing obligations; relevant changes may trigger reassessment.

c) *Semantic versus deterministic responsibility.* Distinguish explicitly between semantic classification, assessment and professional judgement, and deterministic assurance that configured checks and evidence obligations were fulfilled. Within its controlled execution path WFC should be able to guarantee that required evidence exists, is correctly attributed and prescribed process steps were performed. The professional correctness of a risk analysis or review is not thereby proven. Neither an audit nor WFC relieves the responsible owner.

d) *Generic extensibility.* Investigate consumer extension points for criteria, triggers, assessment procedures, evidence obligations, technical checks and existing external systems. Prefer integration into the general planning and state model over a separate compliance engine. Examine simple solution variants that could be usable before the full Level-1 implementation.

e) Consider both a small private project without extensive governance and a regulated enterprise setting.

## What to produce

New documents in the scope directory `docs/warm_storage/post-beta-planning/consumer-governance-assurance/` (the input directory is part of it; do not modify the input resource): `README.adoc` (purpose, non-authorizing status, reading order, one-page summary, recommendation, decisions requested), the concept documents you consider necessary (suggested: the generic model and terminology; mapping onto the existing WFC planning, state, evidence and review mechanisms verified in source; alternatives with trade-offs including the simplest early variants; semantic/deterministic split and exactly what WFC can and cannot assure; extension points; application scenarios; open decisions; requirements on Level 1; candidate small slices), plus the two review artifacts named below (written by the reviewers). Compact and dense, no padding, well under 120 KB in total.

## Method requirements

Label every substantive claim *verified in source/records*, *derived from the input resource (generic)*, *hypothesis* or *prospective requirement*. Say where an idea is unsupported, redundant with an existing capability, or counterproductive, and propose better alternatives. Do not include or reconstruct any organisation-specific content.

## Out of scope

Everything outside the scope directory; implementing any mechanism; authoring implementation Commissions; encoding any concrete policy.

## Rules

Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (run Python only as `PYTHONDONTWRITEBYTECODE=1 python -B ... -p no:cacheprovider`). Trusted evidence: `make lint` and `make docs-render`. The independent Broad Reviewer always writes its review artifact with a CommitIntent, also when it raises blocking Findings. A Finding is blocking only if it would make a conclusion unsupported, wrong or unsafe, or the concept unimplementable.

## Acceptance

The documents exist in the named directory and cover a) to e); the semantic/deterministic split is explicit with what WFC can assure and what not; alternatives (including simple early variants), recommendation, scenarios for a small private project and a regulated enterprise, open decisions, requirements on Level 1 and candidate slices are given; claims are labelled; the independent Broad Review accepted or its blocking Findings were corrected and re-reviewed; `make lint` and `make docs-render` pass.

## Withheld authority

No push, tag, release, publication, Runtime promotion, configuration or skill change, change outside the scope, or authorization of any implementation Commission.

## Default escalation

Record an uncertainty in the documents with a recommendation and continue; stop only if the work cannot be performed, and say precisely why.
