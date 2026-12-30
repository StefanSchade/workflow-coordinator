# Archive inventory after the release of 0.1.0b5: which artifact sets satisfy the archive criterion

Produce one inventory record that classifies the backlog records and warm-storage packages against the archive criterion of the knowledge lifecycle, so that bounded archive steps can follow. This task moves, edits and deletes nothing: it only reads and writes the inventory and its two review artifacts. Pure documentation.

Program: `robust@v2`. Scope: exactly `docs/warm_storage/post-beta-planning/l1-inventory/archive-inventory-0.1.0b5-2026-12-30.adoc` (new) and the review artifacts `docs/warm_storage/post-beta-planning/l1-inventory/archive-inventory-broad-review.adoc` and `docs/warm_storage/post-beta-planning/l1-inventory/archive-inventory-focused-review.adoc`. Evidence: `make lint` and `make docs-render`.

## The criterion and the order (controlling; read them first)

* `docs/ai_info/doc_conventions.adoc`, section "Packages, archiving and the release lifecycle" (anchor `knowledge-lifecycle`): an artifact set moves to cold storage when its controlling record's status and the backlog overview support completion, supersession or withdrawal with positive evidence in the repository, its release is determined, and every member is classified as exactly one of the four classes named there. "Age, a completed review or a location alone never qualifies a set. Acceptance and closure stay the maintainer's."
* `docs/cold_storage/README.adoc` (release segments) and `docs/warm_storage/README.adoc` (the package list).
* The maintainer's order of 2026-12-30: "Archive completed backlog entries and warm-storage work packages according to the established knowledge lifecycle. [...] Do not rewrite historical release notes and evidence. Unclear or not mechanically decidable cleanups are to be presented separately."

## What to produce

1. A table of every record in `docs/backlog/` (except `_open.adoc` and `README.adoc`) with: record, type (BUG, FTR, FRICTION, TECH-DEBT), the status line quoted from the record, the evidence for completion or its absence (the release-notes section, a merge named in `_open.adoc`, a project-history chapter, a test), the release that delivered it (`0.1.0b1` to `0.1.0b5`, or none), and the verdict: **A** archive-ready under the criterion (completion and release determined by positive evidence in the repository, and the maintainer's closure not required by the record), **B** not archive-ready because the work is open, a candidate, planned or not delivered, **C** needs a maintainer decision or is not mechanically decidable (for example: "acceptance and closure stay the maintainer's" and the record says acceptance is outstanding, or the status wording is ambiguous), **D** withdrawn or superseded with evidence (target `release-neutral`).
2. A table of every package listed in `docs/warm_storage/README.adoc` with the same columns, the owning record, the members classified by the four classes only for packages of verdict **A** (give the proposed classification per member group, not per file, when a package has many files), and links held to it from current documents that an archive step would have to repair.
3. A proposed order of bounded archive steps for the **A** sets: one set or two small sets per step, with the segment (`0.1.0bN` of the delivering release) and the paths that would move, so that each step can later be given to a WFC documentation Run with a file-exact scope.
4. A separate section "Presented to the maintainer" listing every **C** set with the exact question that needs the decision.
5. A short statement of what the inventory did not examine.

## Rules

* Decide **A** only on positive evidence you can cite from the repository; when in doubt, **C**, never **A**. Do not mark a set **A** because it is old or because its review is complete.
* A record whose work is merged into `main` but is not contained in a released tag is **B** until the next release (state the commit if you cite it).
* Cite by path and anchor; do not copy long text. Keep each table row to one line of prose; the document may be long as a table but must contain no narrative beyond the sections above.
* No company-specific content; no person's name.
* Do not move, edit or delete any file; do not run `git mv`.

## Acceptance

* Every record of `docs/backlog/` appears in table 1 and every package of the warm-storage README in table 2; each **A** has at least one cited evidence item; **C** items carry a precise question; the proposed steps name concrete paths; `make lint` and `make docs-render` pass; no file outside the scope changed.

## Withheld authority

No change outside the scope; no move or deletion of any file; no source, skill, test, script, configuration, release-note or `.wfc/` change; no Runtime, adapter, launch, plan or archive action; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

Record an uncertainty as a **C** row with the question; stop only if the criterion itself cannot be applied, and say precisely why.
