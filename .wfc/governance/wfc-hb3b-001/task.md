# Beta 4 documentation: full SHA-256 digests in the 0.1.0b3 release chapter, and the FTR wording on the Codex qualification

Two small corrections, ordered by the maintainer on 2026-12-16. No other change.

## Part 1: full digests in `docs/cold_storage/project_history/0.1.0b3/21a-the-release-of-0-1-0b3.adoc`

The chapter names the published artifacts by SHA-256 *prefix* only (section `[[ch21a-hosted]]`, the TestPyPI/PyPI paragraph, and the fact table `[[ch21a-classes]]`). The maintainer asked to compare the **complete** digests where possible. The Operator did so on 2026-12-16 by downloading the files from each source and hashing them; use exactly these facts.

Complete digests of the two published `0.1.0b3` files:

* wheel `workflow_coordinator-0.1.0b3-py3-none-any.whl` (404,592 bytes): `af2983a6af2a9cda97e740508a01794e6ec875d69fd1d41a140abd7e296aa2bc`
* sdist `workflow_coordinator-0.1.0b3.tar.gz` (373,861 bytes): `652f2efbf4aed080e5c0851740e2d3f55c795f55028f12af9a9243e644f14e14`

Where these two digests were found, each time *identical* (class 2 for what a hosted API or file states; the recomputation of each digest from the downloaded file is the Operator's check, 2026-12-16, which the chapter must label as an operator recomputation, class 1 only if it can be repeated from the repository, which it cannot, so state that it is an operator account):
* the PyPI JSON API's `digests.sha256` for each file, and the SHA-256 computed from the file downloaded from PyPI;
* the same two for TestPyPI;
* the `SHA256SUMS.txt` asset of the GitHub Release `v0.1.0b3` (two lines, the two digests above), and the SHA-256 computed from the two downloaded release assets;
* the `SHA256SUMS.txt` and the files of the workflow artifact `release-dist` of the **tag run** `47520536302` (still downloadable on 2026-12-16): its two lines are the two digests above, and the recomputed SHA-256 of the artifact's two files equals them.

The workflow artifact `release-dist` of the **push run** `47510501973` (on `e23314d9`) holds files with *different* digests: wheel `278a479e1e8cfc1bb9d1bbe22a78690b5e874ecbef4a731207f84954086be950`, sdist `c9f75683b7afb3628181d42b381c16fe89c811874767ab25fb1e82827a8a2951` (its own `SHA256SUMS.txt` agrees with the recomputation). Compared member by member (SHA-256 of every file inside the archives), the push-run wheel and the tag-run wheel hold the same 54 members with identical content, and the two sdists the same 59 members with identical content; only the archive bytes differ. This is the same relation as the chapter 16 record of `0.1.0b2` states ("a build is not byte-reproducible").

What to write: replace the prefix-only statements by the complete digests, add a small table "Complete digests of the published `0.1.0b3` artifacts, by source" (rows: the tag-run artifact, TestPyPI, PyPI, GitHub Release; columns: file, complete SHA-256, what kind of statement it is), add the push-run/tag-run comparison and its limit (it shows the *content* of the two builds is the same and the published bytes are the tag run's; it shows nothing about any qualification), keep the evidence-class labels and the G7 evidence gap exactly as they are, and extend the chapter's fact table and its "does not claim" list accordingly (for example: the digest agreement shows that the published files are the tag run's built artifact, and does not show that any consumer qualification was done on any of these files). Change no other statement of the chapter.

## Part 2: the Codex qualification wording in the FTR and its card

`docs/backlog/FTR-WFC-PROVIDER-EXECUTABLE-EARLY-REFUSAL.adoc` says in its problem section that "The maintainer qualified Codex (codex-cli 0.178.0) as Level-1 orchestrator and as provider", and `docs/backlog/_open.adoc` (the card of this FTR) says "Observed while the maintainer qualified Codex ...". Correct both so that three things are kept apart: (a) the **qualification carried out**: on 2026-12-16 the maintainer had Codex (`codex-cli 0.178.0`, models `terra` and `sol`) act as Level-1 orchestrator and as provider on the consumer repository `code-breaker`; (b) the **observed result**: a first and a second Run stopped (the Runs of the evidence table) and a third Run completed, as the table states; (c) the **formal maintainer acceptance**: none has been issued. Use wording such as "the maintainer had Codex ... carry out a qualification Run ..., observed as follows", and say once, in the problem section and in the card, that no formal maintainer acceptance of the qualification is recorded. Change nothing else in either file; do not touch the decisions, the target behavior or the status.

## Rules for your Hop

* Change only the chapter `21a-the-release-of-0-1-0b3.adoc`, `docs/backlog/FTR-WFC-PROVIDER-EXECUTABLE-EARLY-REFUSAL.adoc`, `docs/backlog/_open.adoc` and your review artifacts. Keep `make docs-render` and `make lint` green.
* Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file anywhere.
* State no acceptance, qualification or release the maintainer has not stated; invent no fact beyond this task and the files.

## Acceptance

The chapter carries the complete digests with the source table and the push-run comparison, its G7 evidence-gap statements are unchanged, the FTR and its card keep the three things apart, nothing else changed, and `make docs-render` and `make lint` pass. The independent review checks every digest character-for-character against this task and looks for any wording that could be read as a qualification or acceptance inferred from the digests.

## Withheld authority

No change outside the three files and the review artifacts; no source, skill, test, configuration or `.wfc/` change; no Runtime, adapter, launch, plan or archive action; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real uncertainty is recorded in the handoff and the rest is done; stop only if the facts contradict each other, and say precisely where.
