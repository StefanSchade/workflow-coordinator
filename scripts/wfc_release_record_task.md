# Project history: the release of @@VERSION@@ (release record)

Write the historical release record of `@@VERSION@@` (tag `@@TAG@@`, tagged @@TAG_DATE@@): a project-history chapter `@@CHAPTER@@` that is also the release record, and the matching update of `@@README@@`. Pure documentation: it must not change any source, skill, test, gate, script, release note, contract chapter or existing chapter text. Cut-off of the chapter: the tagged commit `@@COMMIT@@`, after the publication and its verification.

Program: `@@PROGRAM@@` (independent review). Scope: exactly `@@CHAPTER@@`, `@@README@@`, `@@BROAD_REVIEW@@` and `@@FOCUSED_REVIEW@@`. Evidence: `make lint` and `make docs-render`.

Read first, completely: the most recent release chapters, which are the models for form, the evidence classes, the full-digest table and the "does not claim" list:

@@MODEL_CHAPTERS@@

Also read the chapters of the `@@VERSION@@` part of `docs/cold_storage/project_history/` for cut-offs and conventions, the project-history `README.adoc` (preamble, notes, the part of `@@VERSION@@`), `docs/developer_guide/ch04_release_management.adoc` (`[[release-gates]]`, `[[release-runbook]]`, `[[external-setup]]`) and the `@@VERSION@@` section of `docs/release_notes/release_notes.adoc`.

## Rules (controlling)

Label every statement or table row with one of five classes, as the model chapters do: (1) direct verified facts (Git, repository files, local checks); (2) hosted-run and index results (GitHub Actions, PyPI, TestPyPI, GitHub Release as read through their APIs); (3) maintainer statements; (4) plausible but unproven inferences; (5) facts that cannot be reconstructed. Facts of the Operator's own reads of material outside the development repository (the Q1 Evidence repository, downloaded files, fresh virtual environments) carry the label `[1/2] Operator-side`, as in the model chapters, and say that they cannot be checked from the repository. State no acceptance, approval or closure that is not listed below. Refer to people and accounts by role (the maintainer, the designated account), never by name or login. Invent no fact beyond this task and the files you read; mark every inference as an inference. Proportionate length: a chapter of moderate size, not a book.

Q1 is a technical consumer smoke only, never a bugfix qualification; say so where the qualification is recorded.

## Facts established by the Operator (generated; use these, invent no others)

@@FACTS@@

### Full digests

Each row was compared by the Operator's verification, byte for byte over the downloaded files, against the qualification record.

@@DIGEST_TABLE@@

## Qualification record (verbatim)

The qualification record of `@@VERSION@@` is committed in the release evidence repository, a repository outside the development repository. Its SHA-256 is `@@RECORD_SHA256@@`. It is reproduced here without change, so that the evidence of the qualification (G7) is held in this repository once the chapter is integrated; cite it, do not extend it.

@@RECORD@@

## What to write

1. A chapter `@@CHAPTER@@` in the style of the model chapters (heading levels, label vocabulary, anchors with the prefix of the chapter number): a short evidence-base note first; the release preparation read from Git; the push and the tag; the hosted runs and the publication (a timeline table); the artifact identity and the digest table (full digests, sources named); the qualification and its disposition (each Q1 Run separately, then what the maintainer stated, as class 3, and no more); the external settings and the approval as maintainer acts, only as far as the facts above state them; the Operator's post-publication verification; a five-class table; a "What this chapter does not claim" list; and the open items at the cut-off.
2. `@@README@@`: add the chapter to the part of `@@VERSION@@`, update the sentences that list the published releases and that say which releases have their own chapter, as far as needed and with a dated note in the style of the existing notes; keep every existing chapter text, anchor and the moved-path table unchanged.
3. The independent review artifacts `@@BROAD_REVIEW@@` and `@@FOCUSED_REVIEW@@` are written by the reviewer, not the worker.
4. Do not edit any other file.

## Acceptance

The chapter exists with the evidence-class label on every fact and the full digests as listed; each Q1 Run and any maintainer statement are recorded separately and not beyond what was given; no archive, cleanup, Runtime promotion or closure is claimed as done unless a fact above states it; the README is consistent with the chapter and nothing else in it changed; no other file changed; `make docs-render` and `make lint` pass. The independent review checks every digest and statement character for character against this task and the files, looks for anything stronger than the sources say, and applies the blocking threshold.

## Withheld authority

No change outside the scope; no source, skill, test, script, configuration, release-note or `.wfc/` change; no Runtime, adapter, launch, plan or archive action; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real uncertainty is recorded in the chapter as a non-reconstructable fact and in the handoff; stop only if the facts contradict each other so that the chapter cannot be written, and say precisely where.
