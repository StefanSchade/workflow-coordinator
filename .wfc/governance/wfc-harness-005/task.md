# Engineering harness for LLM agents: architecture concept

Produce an *architecture concept* for giving LLM agents better tools for engineering and conceptual work. This is a planning and documentation Commission: it implements nothing, changes no product code, test, configuration, skill or script, and authorizes nothing.

## Predecessor state (this is a continuation Commission)

Predecessor Runs of this concept (`wfc-harness-003` and earlier) wrote a draft of the documents in `docs/warm_storage/post-beta-planning/engineering-harness/` but were interrupted by provider interruptions (a usage limit, then a revoked authentication) before any independent review, and their same-Run recovery was impossible. The operator restored the last uncommitted working-tree draft in your checkout (the top commit, message `docs(salvage)`). Treat it as your own unreviewed draft: in your first Hop re-verify it critically against the repository sources, correct errors, strengthen weak labels, cut redundancy and fill gaps against the requirements below; do *not* rewrite wholesale. The independent Broad Review follows. All requirements below are unchanged.

## Inputs (all in your checkout; verify before relying)

Start from `docs/ai_info/_ai_info.adoc`. Read the existing generic MCP integration and its records (search `docs/` and `docs/backlog/` for MCP, `workspace_read`, `mcp_sidecar_common`, the Git read sidecar, the retrieval tools of `context_view`, and the QW1/QW2 quick-win planning under `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/`), the source under `src/workflow_coordinator/` (adapters, `execution_boundary.py`, `operator.py`, the sidecar modules) and the Level-1 concept `docs/backlog/FTR-WFC-LEVEL1-DETERMINISTIC-ORCHESTRATION-CAPABILITIES.adoc`. The Knowledge Service is a separate consumer-side retrieval infrastructure (semantic knowledge access); relate to it only through what the repository records say.

## Question

Human developers do much mechanical exploration through an IDE, whereas LLMs often read large source trees and interpret them themselves. Examine what established tooling could be made available to Hops (and to Level 1) through WFC's generic MCP integration, without WFC building its own IDE or analysis tools and while staying stack-agnostic. Cover at least: code navigation and reference search; call hierarchies and dependency analysis; the Language Server Protocol; structured diagnostics; debugging and targeted runtime analysis; deterministic repository exploration; delivering such tools via the generic MCP integration; and *Code Mode* (service-side combination of tool calls into one efficient program), in particular as a server-side capability. Assess the benefit for implementation and review and for functional and technical planning. The goal is not only token reduction: lower mechanical effort for the agent and higher quality of the semantic work count as well.

## What to produce

New documents in the scope directory `docs/warm_storage/post-beta-planning/engineering-harness/`: `README.adoc` (purpose, non-authorizing status, reading order, one-page summary, recommendation, decisions requested), the concept documents you consider necessary (suggested: the present tool baseline of a Hop verified in source; the capability landscape per tool family with candidate established tools and how each would be connected; architecture alternatives and recommendation with the security and boundary impact under both boundary modes, determinism, evidence and authorization impact, and effort; risks; a bounded experimental qualification with measures and comparison runs; slice proposals that could be small, independently usable Beta 5 candidates), plus the two review artifacts named below (written by the reviewers). Dense and non-redundant, well under 120 KB in total.

## Method requirements

Label every substantive claim *verified in source/records*, *external fact (state the source or that it must be probed)*, *hypothesis* or *prospective requirement*. You have no network access and cannot run providers: external tool facts you cannot verify from the repository are labelled hypotheses with the probe that would settle each. Say where an idea is unsupported, redundant with an existing capability, or counterproductive, and propose better alternatives. Treat Beta 5 slice proposals as proposals; no authority is created.

## Out of scope

Everything outside the scope directory; product code, tests, configuration, skills and scripts; implementing any tool or server; authoring implementation Commissions.

## Rules

Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (run Python only as `PYTHONDONTWRITEBYTECODE=1 python -B ... -p no:cacheprovider`). Trusted evidence: `make lint` and `make docs-render`. The independent Broad Reviewer checks critically: claims verified or labelled; stack-agnosticism; security and boundary impact; whether the proposed experiment is proportionate and measurable; density; no authority created. It always writes its review artifact with a CommitIntent, also when it raises blocking Findings. A Finding is blocking only if it would make a conclusion unsupported, wrong or unsafe, or the concept unimplementable.

## Acceptance

The documents exist in the named directory and cover every topic above; capability claims are verified or labelled with the probe that would settle them; alternatives, a recommendation, risks, a bounded experimental qualification and candidate slices with effort are given; maintainer decisions are explicit; the independent Broad Review accepted or its blocking Findings were corrected and re-reviewed; `make lint` and `make docs-render` pass.

## Withheld authority

No push, tag, release, publication, Runtime promotion, configuration or skill change, change outside the scope, or authorization of any implementation Commission.

## Default escalation

Record an uncertainty in the documents with a recommendation and continue; stop only if the work cannot be performed, and say precisely why.
