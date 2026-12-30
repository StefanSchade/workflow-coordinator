# Compact release history: a one-page overview of Beta 1 to Beta 5

Create one short, release-spanning overview `docs/release_notes/release_history.adoc` and link it from the documentation index. Pure documentation: no source, skill, test, script, gate, existing release-note text, contract chapter or project-history chapter may change.

Program: `robust@v2`. Scope: exactly `docs/release_notes/release_history.adoc`, `docs/README.adoc` (one added navigation row or line, nothing else), `docs/cold_storage/backlog/0.1.0b5/release-history/release-history-broad-review.adoc` and `docs/cold_storage/backlog/0.1.0b5/release-history/release-history-focused-review.adoc`. Evidence: `make lint` and `make docs-render`.

## Order of the maintainer (cite, do not extend)

"Check whether a compact feature overview over Beta 1 to Beta 5 already exists. If not, create a short release-spanning AsciiDoc overview under docs/release_notes/: version and release date; the essential new capabilities per release as a compact bullet list; functional and architectural progress; essential improvements of governance and of the release process; references to the detailed release notes and, where applicable, the project history. No mere listing of all commits, no marketing exaggeration. The actual development pace and the functional scope gained per release must be traceable."

The Operator checked: no such overview exists (the release notes are one long file with one section per release; `docs/README.adoc` only links to it). Do not create a second one if you find one; stop and report in the broad review instead.

## Sources (read them; invent nothing)

* `docs/release_notes/release_notes.adoc`: the sections `0.1.0b1` to `0.1.0b5`. Take the contents from the sections' own words, and keep each bullet to one line. The `0.1.0b5` section is `(released)`; `0.1.0b4` and older are frozen.
* `docs/cold_storage/project_history/`: the per-release parts and the chapters of the releases (for release dates and for the pace); the history `README.adoc`.
* Git: `git log -1 --format=%cI vTAG` for the five tags `v0.1.0b1` to `v0.1.0b5` and `git rev-list --count PREV..TAG` for the number of commits between consecutive tags. If a tag is missing in this checkout, take the date from the project-history chapter of the release and say which source was used. Give the pace as such measured facts only (days between releases, commit count between tags, and Commission count where a chapter states it), never as a judgement.
* `docs/developer_guide/ch04_release_management.adoc` and the release-process material, for how the release process changed from release to release (for example: in `0.1.0b5` the process with the hosted gates, the qualification status, the Operator tooling and the release record was used for the first time).

## Content of the overview

* A short preamble: what the page is, what it is not (not release notes, not a complete list, not marketing), and the reading rule that the detailed release notes are authoritative.
* A table: version, tag, release date, days since the previous release, commits since the previous tag (all measured as described above).
* One short section per release (Beta 1 to Beta 5), each with: the essential new capabilities as a compact bullet list (at most about eight bullets); functional and architectural progress (at most three bullets); improvements of governance, evidence and the release process (at most three bullets); a reference line with links to the section of the detailed release notes and to the project-history chapter or part where one exists. Do not repeat the release-note text; condense it, in neutral language, without superlatives.
* A short closing section "What the series shows": at most five sentences, based only on the measured table and the bullets, about scope gained per release; no forecast, no claim about quality beyond what the release notes state.
* State plainly where something is a reading of the Operator's sources and not a recorded fact.

## Rules

* Use relative `link:` references to files that exist in this repository, and anchors that exist; run no link that you did not check. Keep the heading hierarchy and the front matter conventions of neighbouring documents (read `docs/ai_info/doc_conventions.adoc` and one existing document of `docs/release_notes/` or `docs/developer_guide/` for the form).
* No company-specific content, no person's name, no account names.
* Do not change `docs/release_notes/release_notes.adoc` (its standing rule forbids edits to frozen sections and the `0.1.0b5` section was frozen at the tag).
* `docs/README.adoc`: add exactly one row or bullet pointing to the new overview, next to the existing Release Notes entry, and change nothing else in the file.
* Proportionate length: about one to two printed pages of text beside the table.

## Acceptance

* The file exists, renders under `make docs-render` without warning, `make lint` passes.
* Every release date and every commit count equals what `git` reports for the tags in this repository (or is labelled with the other source used).
* Each capability bullet is traceable to its release-notes section; none is invented or reassigned to a different release.
* No file outside the scope changed.

## Withheld authority

No change outside the scope; no source, skill, test, script, configuration, release-note or `.wfc/` change; no Runtime, adapter, launch, plan or archive action; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real uncertainty (for example a missing tag or an unclear assignment of a capability to a release) is stated in the overview as a reading or a gap and in the handoff; stop only if the sources contradict each other so that the overview cannot be written, and say precisely where.
