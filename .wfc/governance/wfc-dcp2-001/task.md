# Documentation curation: align the migration plan with the maintainer decisions (WI-DCP-002)

This is a **documentation-only plan alignment**. The maintainer decided the sixteen decisions of `docs/warm_storage/post-beta-planning/doc-curation/decisions-and-acceptance.adoc`; the verbatim statement is `docs/warm_storage/post-beta-planning/doc-curation/maintainer-decisions-2026-12-14.adoc` (read it completely first; it controls where it differs from the plan). Adapt the four plan documents in that directory so that the plan can be executed step by step. **Move, rename, archive or delete nothing outside the directory; no new architecture** beyond what the decisions state.

Read first: the decision record, then `decisions-and-acceptance.adoc`, `migration-plan.adoc`, `target-structure.adoc`, `findings.adoc`; the Beta 4 programme `docs/backlog/FTR-WFC-BETA4-CONSOLIDATION-PROGRAM.adoc`; `docs/warm_storage/post-beta-planning/beta4-readiness/readiness-summary.adoc`; the tutorial qualification results; the follow-up FTR `docs/backlog/FTR-WFC-DOCUMENTATION-INFORMATION-ARCHITECTURE-FOLLOWUP.adoc`.

## What to change

1. `decisions-and-acceptance.adoc`: record every decision as decided (number, option taken, deviation from the recommendation, link to the decision record). Keep a short list of what stays maintainer-owned (Beta 4 tag, push, publication).
2. `target-structure.adoc`: MD-03 -- **release-based assignment**. Archived sets are assigned to the release in which the functionality was delivered, not to the time of archiving; define the rule for not delivered, discarded and multi-release work (a neutral place that attributes no false release status); define the initial clean-up of the existing cold stock (inventory of current `cold_storage` groups against their real release, with evidence per group, and what is moved or only indexed); define the recurring archiving step of the feature and release lifecycle as a permanent convention. MD-09 -- **release-structured project history**: a concrete target chapter structure for Beta 1 to Beta 4 and how existing chapters are reorganized by actual release boundaries, navigation, includes and overviews to update, and the rule that continues it. MD-04 -- the three-way distinction (provenance and researchable evidence; open requirements; current binding working bases) and that references from current documents do not block archiving. MD-08 -- dissolving `docs/reviews/`. MD-10 -- the context_view template is a recommendation, governance directories stay visible until qualified.
3. `migration-plan.adoc`: a full replacement of the tier model by one ordered, complete sequence of bounded steps (full curation before Beta 4, optional packages included, M6 included because programme step 6 is done; the post-tag segment M7 stays out because the tag is withheld). For each step: exact scope, program (`simple@v1` mechanical, `robust@v1` semantic), models (Opus high for semantic work and broad reviews, Sonnet high for mechanical work and focused reviews), gates, rollback, expected size and its precondition check; large steps split. Add the steps the decisions create: list-B closures (B1 BUG plus the `permission_denials` follow-up requirement in a suitable open record or a new record; B2 the four BUGs, first establishing the real set and resolving the inconsistency between four and six in the records; B3 reference-models modularization with the formal product acceptance catch-up *recorded as the maintainer's statement of 2026-12-14*; B4 roadmap brief with the P1 plan; B5 Beta-1 epic per MD-14; B6 P1 plan after checking every remaining open requirement is covered), the Beta-1 closure per MD-14 (collective statement as G0 record; BP9 installed-wheel note without any claim about published wheels; unfamiliar-user trial as an independent open backlog requirement; DG-6 closed as moot with a follow-up requirement for candidate preservation on process abort, linked to the historical record; the Claude positive case continued in the Execution Boundary Layer 2 record, BUG linked), the later small investigation Commission for that follow-up (planned only, after the archive), the release-structured history step, the cold-stock clean-up step and the context-sculpting trial. Keep the conflict-free serial order rule and the existing gates and acceptance criteria.
4. `findings.adoc`: only where a decision changes a classification (for example the set of four or six BUGs); mark each change.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere. If you run Python, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory in your scratch, use `python3 -B`, and never write into the repository.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.
* Keep `make docs-render` and `make lint` green; copy header attributes from neighbouring files.

## Acceptance

The four documents agree with the decision record and with each other; every decision appears as decided; the migration plan is one complete ordered sequence with a gate, rollback and program choice per step; nothing is claimed that the maintainer did not state (no acceptance, no wheel claim, no isolation claim); a reader can start executing step 1 from the plan alone. Independent review: check every decision against the plan by sampling and the absence of unstated acceptances.

## Withheld authority

No change outside the scope; no move, rename, deletion or archiving of existing documents; no Runtime, adapter, launch, plan, archive or configuration change; no `.wfc/` change; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

If a decision is a real content uncertainty, list it in `decisions-and-acceptance.adoc` under a heading "Open points" and continue; stop only if the records contradict each other so that no plan can be written, and say precisely where.
