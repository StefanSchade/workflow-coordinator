# Documentation and knowledge-lifecycle curation: planning

This is a **planning Commission**. It produces findings, criteria, a target structure and a migration plan; it moves, renames, archives or deletes nothing outside its own output directory. The maintainer decides afterwards which parts are executed, in bounded follow-up Commissions.

Read first, completely: `docs/backlog/FTR-WFC-DOCUMENTATION-INFORMATION-ARCHITECTURE-FOLLOWUP.adoc` and every record it links to (the completed documentation curation, the document catalogue, project memory `docs/project_memory.adoc`), `docs/backlog/FTR-WFC-BETA4-CONSOLIDATION-PROGRAM.adoc` (step 5, step 6, step 9), `docs/backlog/README.adoc` and `_open.adoc`, `docs/backlog/FTR-WFC-CONTEXT-SCULPTING.adoc`, `docs/backlog/FTR-WFC-LEVEL1-DETERMINISTIC-ORCHESTRATION-CAPABILITIES.adoc` (knowledge-lifecycle theme), `docs/README.adoc`, the layout of `docs/` (including `docs/warm_storage`, `docs/cold_storage`, `docs/reviews`, `docs/release_notes`, the project-history chapters and `docs/operator_manual`), `scripts/wfc_docs_render.py` and the tests and tooling that read document paths. Build on these records; **create no competing information architecture**: extend or correct what exists, and say where you deviate and why.

## Deliverables (all under `docs/warm_storage/post-beta-planning/doc-curation/`)

1. `findings.adoc`: the evidence-based findings.
   * *Backlog census* of every file in `docs/backlog`: classify each as done, superseded, redundant, partly implemented or still open, comparing the recorded status with the *actual integration state* (check code, tests, release notes and git history through your read tools); roadmap currency. A table with one row per item (item, recorded status, actual state, evidence, proposed disposition). No item that is a valuable open requirement may be proposed for archiving.
   * *Warm-storage census* of `docs/warm_storage` and `docs/reviews`: which coherent work artifact sets belong to which FTR, epic or workstream; large unstructured collection directories; duplicates; orphaned items; size.
   * *Consistency inventory*: which active links, project-memory entries, document-catalogue entries, includes, docs-render rules, skill references and tutorials depend on current paths (count and examples), so that the migration cost and risks are known.
2. `target-structure.adoc`: criteria and target information architecture: grouping of work artifacts by FTR, epic or workstream; no large unstructured collection directories; consistent warm and cold storage rules; suitability for Context Sculpting (what an agent should find through `retrievable` views, which directories are natural `retrievable` or `hidden` candidates, and what stays visible); archiving of coherent artifact sets *together with their FTR* (including `docs/reviews`), with canonical Run evidence staying in the evidence repository and **no duplication of it**; the chapter structure for the project history that grows with the release history (which chapters exist, what the next release adds); the handling of historical provenance (original paths may be kept where changing them would falsify history). Prefer rules and indexes over wholesale moves.
3. `migration-plan.adoc`: an incremental plan in bounded steps, each step with scope (exact paths), what moves or changes, link/catalogue/project-memory/skill/tutorial updates it requires, its gates (`make docs-render`, `make lint`, tests that read paths), rollback, expected size, and the order. State which steps can be executed by a `simple@v1` documentation Commission and which need `robust@v1`.
4. `decisions-and-acceptance.adoc`: the **open maintainer decisions, bundled and numbered with a recommendation each** (this file is read first by the maintainer), the acceptance criteria for the curation and a qualification strategy (how each step is checked, including a final docs-render, link and catalogue consistency check, and how tutorials step 6 relies on the new structure).
5. The two review documents named under Durable artifacts below.

## Principles

No unfounded deletion of historical documents: every proposed removal or archiving names the evidence that it is superseded, duplicated or complete. Do not archive anything that is still referenced as a requirement. Do not change the Runtime, tests or configuration; do not propose a new tooling framework (a small check inside the existing docs-render is acceptable if justified). Weigh consumer and Operator impact: the structure must be easier to find things in, not merely tidier. Keep the plan proportionate: it should be executable in a handful of bounded Commissions.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, caches, scratch in the repository). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B`, and never write into the repository.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.
* Documentation tables need the numbered first cell in friction-log rows; keep `make docs-render` green (AsciiDoc strict rendering; every new document needs the repository's usual header attributes: copy them from a neighbouring file).

## Acceptance

All four planning documents exist and are consistent with each other and with the existing records; the backlog census covers every file in `docs/backlog` and the warm-storage census every top-level set in `docs/warm_storage` and `docs/reviews`; each proposed disposition cites evidence; the target structure and migration plan respect the principles; the maintainer decisions are bundled and numbered with recommendations; `make lint` and `make docs-render` pass. The independent reviews check census accuracy by sampling against the repository, that nothing valuable is proposed for removal, that no competing architecture is created and that every migration step is bounded and reversible.

## Withheld authority

No change outside the scope below; no move, rename, deletion or archiving of existing documents; no Runtime, adapter, launch, plan, archive or configuration change; no `.wfc/` change; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

If a decision is needed that you cannot recommend from the records, list it in `decisions-and-acceptance.adoc` and continue with the remaining work; stop only if the existing records contradict each other so that no plan can be written, and say precisely where.
