# Knowledge Service revision, step KSR-4: cross-package consistency review and closing report (maintainer commission of 2026-12-16, sections 11 and 12)

Final Run of the Knowledge Service revision. Read first, completely: the maintainer commission `docs/warm_storage/post-beta-planning/knowledge-service/inputs/maintainer-commission-2026-12-16.adoc` (sections 11 and 12 are your assignment), the maintainer decision record `docs/warm_storage/post-beta-planning/knowledge-service/maintainer-decisions.adoc` (KS-MD-1 to 24 decided on 2026-12-16; open questions RQ-1 to RQ-7), the revision record `knowledge-service/revision-2026-12-16.adoc`, the concept package in `docs/warm_storage/post-beta-planning/knowledge-service/`, the incubation package `.../knowledge-service/incubation-handoff/` (README and 01 to 17, shared contract), the WFC self-development package `docs/warm_storage/post-beta-planning/generic-mcp-integration/` (README, planning document, shared contract, slices), the KSR-1 to KSR-3b and catcap review records in `docs/warm_storage/post-beta-planning/knowledge-service-revision/`, and the maintainer decision record of 2026-12-17 `docs/warm_storage/post-beta-planning/maintainer-decisions-2026-12-17.adoc` (it decides GM-Q-1 R3, GM-Q-2, GM-Q-3, GM-Q-5, releases GM-S0 to GM-S5 and GM-L and defers GM-Q-4 to the contract review).

## What this Run does

1. **Cross-package consistency review** of the revised planning package, the incubation package and the WFC generic-MCP package against the commission section 12 checklist: consistency with the maintainer decisions KS-MD-1 to 24; completeness and portability of the incubation package (no link leaves `incubation-handoff/`; external references by release tag); separation of product responsibilities; preservation of security and trust boundaries; pragmatic sequencing; absence of unnecessary complexity; traceability; feasibility of independent development and qualification; coverage of newly identified risks. Check that the incubation copy of the shared integration contract equals the WFC copy in substance and version, that cross-references and anchors resolve, that decision identifiers and open-question numbers agree across files, and that the decisions of 2026-12-17 are not contradicted (record them as decided; do NOT edit documents to apply them unless a document states the opposite as current fact).
2. **Correct only demonstrable inconsistencies**, minimally, inside the Commission scope (the incubation package files). Record every edit (file, anchor, reason) in the closing report: the maintainer must give the parallel Knowledge Service agent the exact list of changed incubation files. Findings outside the scope are listed in the report, not fixed.
3. **Write the concise closing report** `docs/warm_storage/post-beta-planning/knowledge-service-revision/ksr4-closing-report.adoc` naming exactly what the commission asks: revised documents; the exact incubation-package location; created or updated WFC FTRs (verify against the backlog); the shared integration contract (both paths, version); the genuinely remaining maintainer decisions (RQ-1 to RQ-7, KS-Q items, GM-Q-4 and anything newly found; mark what was decided on 2026-12-17); the recommended next Commission per stream (Knowledge Service stream; WFC stream with GM-S0 to GM-S5, GM-L as released). Separate verified facts from recommendations. Add a table "changed incubation files" (empty if none).

## Rules
* Documentation only, no `.wfc/`, `src/`, `tests/`, `.github/` or governance change; no new product decision; do not change a maintainer decision; no estimate or proposal presented as fact.
* Keep `make lint` and `make docs-render` green; follow the repository's header-attribute and link conventions; no untracked file; commit only through the CommitIntent.

## Acceptance

The report exists, is concise, verified against Git and the files, and answers the six items; every edit to the incubation package is minimal and listed; both gates pass; the independent review checks the review claims by sampling the packages and checks that no edit alters a decision or portability.

## Withheld authority

No change outside the scope; no implementation, experiment, repository creation, migration, push, tag, publication, Runtime promotion or integration into main.

## Default escalation

A real uncertainty is recorded in the report and the rest is done; stop only if the records contradict each other so that the review cannot be completed, and say precisely where.
