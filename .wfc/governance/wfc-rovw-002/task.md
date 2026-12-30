# Release history overview: fill the commit counts with Git-measured facts

`docs/release_notes/release_history.adoc` (merged from Commission `wfc-rovw-001`) states two commit counts as gaps and says that Git could not be read in the Hop. The Operator measured them in the full repository and supplies them here. Update the overview so that all four ranges carry a measured count. Documentation only.

Program: `robust@v2`. Scope: exactly `docs/release_notes/release_history.adoc`, `docs/cold_storage/backlog/0.1.0b5/release-history/release-history-fix-broad-review.adoc` and `docs/cold_storage/backlog/0.1.0b5/release-history/release-history-fix-focused-review.adoc`. Evidence: `make lint` and `make docs-render`.

## Facts measured by the Operator (Git of the development repository, read 2026-12-30; use exactly these, invent no others)

Commits reachable from the later tag and not from the earlier tag (`git rev-list --count EARLIER..LATER`), with the number of merge commits among them and the number on the first-parent line of the later tag:

| Range | Commits | Merge commits | First-parent commits |
|---|---|---|---|
| `v0.1.0b1..v0.1.0b2` | 347 | 11 | 272 |
| `v0.1.0b2..v0.1.0b3` | 184 | 10 | 138 |
| `v0.1.0b3..v0.1.0b4` | 476 | 70 | 121 |
| `v0.1.0b4..v0.1.0b5` | 542 | 87 | 155 |

The commits up to and including `v0.1.0b1`: 1294. The counts 184 and 476 equal what the project-history chapters 21a and 29 record. Tagger dates of the annotated tags (class: Git facts): `v0.1.0b1` 2026-11-23 16:33 +0100, `v0.1.0b2` 2026-11-30 23:01 +0100, `v0.1.0b3` 2026-12-05 13:35 +0100, `v0.1.0b4` 2026-12-16 19:22 +0100, `v0.1.0b5` 2026-12-30 15:16 +0100; these fall on the calendar days the overview already uses.

## What to change

* In the table, replace the two "not stated (gap)" / "-- (first tag)" count cells by the measured counts: Beta 1 stays "--" (first tag; 1294 commits up to the tag may be mentioned in the source note, not as a range); Beta 2 347; Beta 3 184; Beta 4 476; Beta 5 542. Add one column "Merge commits" with 11, 10, 70, 87 and a note below the table that merge commits are integrations of branches (many of them Commission integrations) and are given as measured, not as a Commission count; the overview still gives no Commission count.
* Update the column "Source of date and count" and the paragraph below the table: dates from the release chapters' tag date as before (the Git tagger dates equal the calendar days), counts measured by the Operator with `git rev-list --count`, 184 and 476 confirmed equal to chapters 21a and 29. Remove the statement that no figure was measured from Git and that Git could not be read, and the gap bullet; keep one sentence that the Hop that wrote the first version had no Git read and that the Operator supplied the figures.
* In "What the series shows" replace the sentence about the counts by one that names all four measured counts and the intervals; keep the `_Reading:_` label for the interpretation, and add no judgement about speed or quality beyond: the counts per release are 347, 184, 476 and 542 and the intervals are 7, 5, 11 and 14 days.
* Change nothing else.

## Acceptance

* The four counts and the merge counts equal the table above; the sentence about "could not be measured" is gone; the gap bullet is gone; no other text changed beyond what the section above names.
* `make lint` and `make docs-render` pass; no file outside the scope changed.

## Withheld authority

No change outside the scope; no source, skill, test, script, configuration, release-note or `.wfc/` change; no Runtime, adapter, launch, plan or archive action; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

If a stated fact contradicts the document in a way this task does not cover, record it in the review artifact and stop; do not guess.
