# Engineering post-mortem of the evidence-recovery v2 epic

Write one stand-alone AsciiDoc document docs/warm_storage/post-beta-planning/evidence-recovery-v2/engineering-post-mortem.adoc: a comprehensive, critical, evidence-based post-mortem of the ENGINEERING PROCESS of the whole epic that produced evidence recovery v2 (slices S-1, S-2, R-1 with its follow-ups, R-2, S-3, R-3, S-4, the provider-executable boundary B, the feature review, the fixes, the requalification, the integration into main as ce36e4bd, the runtime promotion and the Code Breaker consumer qualification). The subject is NOT the technical correctness of the feature but how the work was done over the past days.

Answer at least these questions, each with evidence and an honest assessment, including where the evidence is thin:
. How did WFC prove itself, and where did it deliver concrete value (defects caught by reviews or gates, recoveries, governance properties that mattered)?
. Which problems, frictions and inefficient loops occurred (count and name Hops, Runs, re-launches, spent checkouts, refused starts, rework rounds, quota-driven pauses), and what did they cost?
. How did the review levels (in-Hop evidence gates, focused review, broad review, Level-1 verification, the independent Fable feature review and requalification) perform: what did each catch that the others did not, what did each miss, and what was redundant? Quantify where the archives allow it (Hops, findings, blocking vs non-blocking).
. How appropriate were the architecture decisions (for example the write-only journal, bounded recovery, K3-K6), the WorkItem decomposition (slice sizes, dependencies, the late discovery of B1 and B2, the doubled merge of B and C) and the model choices (Opus/Sonnet/Fable/Codex assignment per phase, reasoning levels, cost against output)?
. What follows from the change of Level-1 orchestrator from Terra (Codex) to Sonnet (Claude): handover quality, continuity, differences in behavior, errors of either, what the handover document contained or lacked?
. Which human interventions were necessary, which were avoidable, and what did each decide?
. What concrete, prioritized improvement options follow for future development initiatives (process, WFC product, skill, operator notes, decomposition, review design, monitoring)? Recommendations are NOT implemented by this Commission.

Use the available evidence: the handover tmp/wfc-level1-handover-2026-12-04.adoc, the Level-1 friction log docs/warm_storage/post-beta-planning/wfc_level1_operator_friction_log.adoc, the dossier docs/warm_storage/post-beta-planning/evidence-recovery-v2/ (decisions, implementation status, all slice and review records, the feature review and requalification), docs/warm_storage/post-beta-planning/provider-executable-b/, docs/warm_storage/post-beta-planning/consumer-qualification-ce36e4b.adoc, the project history under docs/cold_storage/project_history/, Git history (git log, merge commits, branch and commit identities from the base 478f65a3 backwards as far as the epic reaches), .wfc/governance Commission records, and the evidence repository /home/stefan/repos/spreadsheet-handling/workflow-coordinator-run-evidence/ (archive/unclassified/workflow-coordinator-run-*, run ledger project_memory/run_ledger.adoc if present; read-only). Run counts and usage numbers must come from these sources, not from memory; state the method and its limits. Do not modify any file other than the one document. If a needed source cannot be read, say so.

Be critical: separate what worked from what only looks like it worked, name what the process cannot show, and avoid praise or blame without evidence. Cover this epic only, not the earlier history of WFC.

## Acceptance

One document with a short executive summary, the sections for the seven questions with evidence references (commit identities, Run IDs, file paths), a table of the epic's Commissions and Runs with hops, outcome and model assignment as far as determinable, a list of the human interventions, a prioritized improvement list, and a section on method and limits; docs-render passes; no other file changed.

## Withheld authority

No product, test, configuration or governance change, no implementation of recommendations, no runtime promotion, push, tag, release, or Git mutation by an agent.

## Default escalation

Stop on genuinely necessary out-of-scope work.
