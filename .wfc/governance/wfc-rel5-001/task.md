# Project history: the release of 0.1.0b5 (release record)

Write the historical release record of `0.1.0b5` (tag `v0.1.0b5`, tagged 2026-12-30): a project-history chapter `docs/cold_storage/project_history/0.1.0b5/31-the-release-of-0-1-0b5.adoc` that is also the release record, and the matching update of `docs/cold_storage/project_history/README.adoc`. Pure documentation: it must not change any source, skill, test, gate, script, release note, contract chapter or existing chapter text. Cut-off of the chapter: the tagged commit `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7`, after the publication and its verification.

Program: `robust@v2` (independent review). Scope: exactly `docs/cold_storage/project_history/0.1.0b5/31-the-release-of-0-1-0b5.adoc`, `docs/cold_storage/project_history/README.adoc`, `docs/cold_storage/backlog/0.1.0b5/release-0.1.0b5/release-0.1.0b5-broad-review.adoc` and `docs/cold_storage/backlog/0.1.0b5/release-0.1.0b5/release-0.1.0b5-focused-review.adoc`. Evidence: `make lint` and `make docs-render`.

Read first, completely: the most recent release chapters, which are the models for form, the evidence classes, the full-digest table and the "does not claim" list:

* `docs/cold_storage/project_history/0.1.0b4/29-the-release-of-0-1-0b4.adoc`
* `docs/cold_storage/project_history/0.1.0b4/30-after-the-release-of-0-1-0b4.adoc`

Also read the chapters of the `0.1.0b5` part of `docs/cold_storage/project_history/` for cut-offs and conventions, the project-history `README.adoc` (preamble, notes, the part of `0.1.0b5`), `docs/developer_guide/ch04_release_management.adoc` (`[[release-gates]]`, `[[release-runbook]]`, `[[external-setup]]`) and the `0.1.0b5` section of `docs/release_notes/release_notes.adoc`.

## Rules (controlling)

Label every statement or table row with one of five classes, as the model chapters do: (1) direct verified facts (Git, repository files, local checks); (2) hosted-run and index results (GitHub Actions, PyPI, TestPyPI, GitHub Release as read through their APIs); (3) maintainer statements; (4) plausible but unproven inferences; (5) facts that cannot be reconstructed. Facts of the Operator's own reads of material outside the development repository (the Q1 Evidence repository, downloaded files, fresh virtual environments) carry the label `[1/2] Operator-side`, as in the model chapters, and say that they cannot be checked from the repository. State no acceptance, approval or closure that is not listed below. Refer to people and accounts by role (the maintainer, the designated account), never by name or login. Invent no fact beyond this task and the files you read; mark every inference as an inference. Proportionate length: a chapter of moderate size, not a book.

Q1 is a technical consumer smoke only, never a bugfix qualification; say so where the qualification is recorded.

## Facts established by the Operator (generated; use these, invent no others)

**Class 1, direct Git and local facts (development repository `workflow-coordinator`)**
* The tag `v0.1.0b5` is an annotated tag (tag object `280ef3b5e172f31ec18e1cc82d5389fd5510857d`), message "WFC 0.1.0b5 (Beta 5)", tagger date 2026-12-30T15:16:03+01:00, pointing at commit `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7`.
* The tagged commit `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7` is "chore(release): prepare 0.1.0b5" (author date 2026-12-30T01:29:52+01:00); it changes 10 files with 27 insertions and 27 deletions.
* Local `main` is at `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7`; the remote-tracking ref `origin/main` of the local repository is at `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7`; the tagged commit is reachable from local `main`.

**Class 2, hosted-run and index results (GitHub API, PyPI and TestPyPI JSON APIs, read when this task was generated)**
* The remote tag `v0.1.0b5` is object `280ef3b5e172f31ec18e1cc82d5389fd5510857d` and peels to `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7`, equal to the local tag. The remote `main` is at `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7`.
* Push run `52647485306` on the tagged commit (branch `main`): status `completed`, conclusion `success`.
* Tag run `52767967235` (branch `v0.1.0b5`, head `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7`): status `completed`, conclusion `success`.
* Jobs of tag run `52767967235`: `check` success, `publish-pypi` success, `publish-testpypi` success, `python-compat (3.10)` success, `python-compat (3.11)` success, `python-compat (3.12)` success, `qualification-gate` success, `release` success.
* The approvals endpoint of the tag run lists 1 review(s) for the environment `pypi`, states `approved`. It names the approving account (which is not reproduced) and gives no approval time.
* The commit status `wfc/release-qualification` on the tagged commit: 2 status(es); the latest is `success`, description `w=858c1a32a52986ea5d8e222259f415244a531e8b6794d3fc95e1c0a1a575e28e s=7403981b3044afc8f5bef32c1598fc2736695d2083f5abc174bbe3550c78d722` (created by the designated account, which is not named).
* TestPyPI lists `workflow_coordinator-0.1.0b5-py3-none-any.whl`: 702211 bytes, uploaded 2026-12-30T14:35:54.321970Z, yanked False, requires_python `>=3.10`, SHA-256 `858c1a32a52986ea5d8e222259f415244a531e8b6794d3fc95e1c0a1a575e28e`.
* TestPyPI lists `workflow_coordinator-0.1.0b5.tar.gz`: 662036 bytes, uploaded 2026-12-30T14:35:56.074110Z, yanked False, requires_python `>=3.10`, SHA-256 `7403981b3044afc8f5bef32c1598fc2736695d2083f5abc174bbe3550c78d722`.
* PyPI lists `workflow_coordinator-0.1.0b5-py3-none-any.whl`: 702211 bytes, uploaded 2026-12-30T17:00:08.233818Z, yanked False, requires_python `>=3.10`, SHA-256 `858c1a32a52986ea5d8e222259f415244a531e8b6794d3fc95e1c0a1a575e28e`.
* PyPI lists `workflow_coordinator-0.1.0b5.tar.gz`: 662036 bytes, uploaded 2026-12-30T17:00:09.890413Z, yanked False, requires_python `>=3.10`, SHA-256 `7403981b3044afc8f5bef32c1598fc2736695d2083f5abc174bbe3550c78d722`.
* The GitHub Release `v0.1.0b5`: published 2026-12-30T17:00:24Z, draft False, prerelease False, target `main`, assets `SHA256SUMS.txt` (214 bytes), `workflow_coordinator-0.1.0b5-py3-none-any.whl` (702211 bytes), `workflow_coordinator-0.1.0b5.tar.gz` (662036 bytes).

**Class 1/2, Operator-side facts (the Operator's own checks and the Q1 qualification, material outside the development repository; say so)**
* Q1-A (adapter `claude_cli`; worker `claude-haiku-5-5 medium`; reviewer `claude-sonnet-5 high`): Run `RUN-1b1a1b6bbd0d4bfba813d06aaa725938`, commission `wfc-q1a-0-1-0b5-consumer-smoke-claude-001`, work item `WI-WFC-Q1A-0-1-0B5-CONSUMER-SMOKE-CLAUDE-001`, verdict `passed`, post-run checks failed: none, commission digest `4cfbd9a2b824d9bbc8ee709e3d49766caf4c45f0e07467193abd3938ab4766c9`, execution envelope digest `ccbf58bd36bba0e4feb734d4a35dbff1c5a69ca609233fa64f2eded6a03c3749`, archive commit `687690f5bdb9e6d85932ff5cfa93ee6ff7989d8e`.
* Q1-B (adapter `codex_cli`; worker `gpt-6.2-sol medium`; reviewer `gpt-6.1-terra high`): Run `RUN-4ab74b9bf187483588080b83f0323e42`, commission `wfc-q1b-0-1-0b5-consumer-smoke-codex-001`, work item `WI-WFC-Q1B-0-1-0B5-CONSUMER-SMOKE-CODEX-001`, verdict `passed`, post-run checks failed: none, commission digest `016740ccc67bf15341a847d34759dcc275662ab7d87103c98445ddbd6777b0c8`, execution envelope digest `430c4bdf1b6a2b84e9ac0f15c16887384c4df0c82b4972eeb05e9327e6fd8fbf`, archive commit `60ed718e67cdd2362843b975b30b6bef9681d77a`.
* The overall Q1 verdict of the qualification record is `passed`. Limitation recorded: Q1 is a technical consumer smoke qualification only (one new AsciiDoc leaf per adapter); it is not a bugfix qualification and says nothing about the behaviour of a model beyond that task.
* The record is committed in the release evidence repository (a repository outside the development repository); its SHA-256 is `0507f726c28616c3afd2baeae6854b0a1ea1c085daf780d2a53a00a65a5611e2`; it is reproduced verbatim below.
* Post-publication check V01 `pypi_listing` passed: PyPI lists exactly the wheel and the sdist with the recorded SHA-256
* Post-publication check V02 `testpypi_listing` passed: TestPyPI lists exactly the wheel and the sdist with the recorded SHA-256
* Post-publication check V03 `release_assets` passed: the Release is published and holds exactly the wheel, the sdist and SHA256SUMS.txt
* Post-publication check V04 `release_checksums` passed: SHA256SUMS.txt lists exactly the wheel and the sdist with the recorded SHA-256
* Post-publication check V05 `download_pypi` passed: the files downloaded from PyPI hash equal to the record
* Post-publication check V06 `download_testpypi` passed: the files downloaded from TestPyPI hash equal to the record
* Post-publication check V07 `download_release` passed: the files downloaded from Release hash equal to the record
* Post-publication check V08 `dist_audit` passed: wfc_dist_audit.py passes over the PyPI downloads
* Post-publication check V09 `install_identity` passed: the package installed from PyPI reports version 0.1.0b5, no source_commit and implementation_tree_sha256 89a11bc6e2c87e51d0a44371e15e2c1a374e2571482342bb67e785af2a59ba24
* Post-publication check V10 `skill_install` passed: the claude and codex skills install into an isolated directory and report current at 0.1.0b5

**Class 3, maintainer statements (cite, do not extend)**
* The release order as recorded in the ledger: version `0.1.0b5`, push_mode `two-pushes`, remote_tag_at_order `None`. The order authorizes the release; the approval of the `pypi` environment is the maintainer's act; cite them, state nothing stronger.

**Class 4, inferences**
* None are supplied; mark any inference you make as an inference.

**Additional Operator-recorded deviations and friction of this first complete run of the new release process (class 1/2 Operator-side unless marked; they come from the Operator's private release ledger and friction log, which are outside the repository and cannot be checked from it; state exactly this and nothing stronger)**
* H-20 (order deviation): the maintainer pushed `main` including the prepare commit before the Operator's preflight on that commit had run, because the Operator's instruction naming the commit to push was ambiguous. The maintainer accepted the deviation (class 3): no rollback, no force-push; the full preflight was made up on the pushed commit. Result of the made-up preflight on `1f39083dff0d0cc3731b813296ea1de8ca7b2dd7`: lint, format-check, test, docs-render, doc-catalog, doc-catalog-check, build and dist-audit each exit 0, and the Q1 probe passed for the four models of the profile. The process detects but does not prevent push-before-preflight.
* H-01: `make release-check` with PRE_PUSH could not pass while the local `main` was dozens of commits ahead of the remote; the process assumes `main` is in sync before the release is prepared.
* Preflight scratch: `make test` with the default scratch directory inside the Git work tree failed 23 tests (release rehearsal: "workspace target is inside a Git work tree") and a closure cleanup test; with `TMPDIR` pointing at a directory outside every Git work tree the suite passed (exit 0, about 1081 s). The runbook does not state that `make release-preflight` needs it. A first suite start overlapped a running pytest of another project and was stopped within seconds, then restarted behind a 90 s quiet wait.
* An untracked project-local skill copy `.claude/skills/wfc/` in the repository (not created by the Operator) fails the "working tree is not clean" rule of `make release-check`; the Operator left it for the maintainer.
* Pause: the maintainer paused the release on 2026-12-30 for several hours so that another project could use the machine exclusively (class 3); the ledger, the prepare commit and the evidence were preserved; the preflight resumed afterwards.
* Tag run: after the tag push, `qualification-gate` failed after about 6 s with `gate: fail (account_unset): the variable naming the designated account is unset; configuration missing, the gate fails closed` (message supplied by the maintainer, class 3). The external G7 prerequisites (the repository variable naming the designated account, the ES-7 statuses token) were not provisioned, and the preflight and the Q1 probe do not read them, so nothing before the tag could show it. In the push mode `two-pushes` the gate also starts before Q1 can have finished, so a re-run of the gate job after Q1 is needed in any case. The inspector halted at H-05 (the `pypi` environment's required-reviewer rule unreadable), H-13 (gate failure) and H-14 (no approval entry).
* Recovery (class 1/2 Operator-side): the Operator documented the missing configuration as a qualification finding and prepared a decision brief at the maintainer's request (no override of the gate exists; the workflow is triggered only by the tag push). The maintainer stated that the variable and the token were set up (class 3). The first `pending` status post was refused with HTTP 403 (the token did not cover the repository); the maintainer corrected the token's repository permissions to commit statuses read and write on this repository only, with an unchanged token value (class 3); the second post succeeded. Q1 then ran on the TestPyPI files as recorded above, the record was committed, the `success` status was posted, and the tag run later shows `qualification-gate` and `publish-pypi` as success and one approved review for the `pypi` environment (class 2 above). That the failed gate job was re-run in the same run, and by whom, was not read by the Operator and was not stated to it; it is an inference (class 4) from the final job results. The tag, the release commit and the gate were not changed. The ES-7 token file was kept outside the repository, read only into an environment variable, never printed; the maintainer removed the temporary credential files afterwards (class 3). The expiry date of the ES-7 token is not known to the Operator (class 5).
* The maintainer stated (class 3) that Beta 5 is published and accepted, and that G7 is kept for now. Bug candidates and design questions recorded for the follow-up work (not implemented): the preflight does not check the external G7 prerequisites; handling and operational setup of the ES-7 credential; the roles of qualification, status report and maintainer approval; the usability friction of the first full run. These belong in a short "Findings of the first run" section; do not claim any of them as fixed.

**Class 5, facts that cannot be reconstructed (say so; do not guess)**
* Who pushed the commit and the tag is not recorded by the sources read: a remote-tracking reflog records that a ref moved and when, not by whom.

### Full digests

Each row was compared by the Operator's verification, byte for byte over the downloaded files, against the qualification record.

| Source | Class | Wheel SHA-256 | Sdist SHA-256 |
|---|---|---|---|
| qualification record (the qualified TestPyPI files) | [1/2] Operator-side | `858c1a32a52986ea5d8e222259f415244a531e8b6794d3fc95e1c0a1a575e28e` | `7403981b3044afc8f5bef32c1598fc2736695d2083f5abc174bbe3550c78d722` |
| TestPyPI download | [1/2] Operator-side | `858c1a32a52986ea5d8e222259f415244a531e8b6794d3fc95e1c0a1a575e28e` | `7403981b3044afc8f5bef32c1598fc2736695d2083f5abc174bbe3550c78d722` |
| PyPI download | [1/2] Operator-side | `858c1a32a52986ea5d8e222259f415244a531e8b6794d3fc95e1c0a1a575e28e` | `7403981b3044afc8f5bef32c1598fc2736695d2083f5abc174bbe3550c78d722` |
| GitHub Release asset download and `SHA256SUMS.txt` | [1/2] Operator-side | `858c1a32a52986ea5d8e222259f415244a531e8b6794d3fc95e1c0a1a575e28e` | `7403981b3044afc8f5bef32c1598fc2736695d2083f5abc174bbe3550c78d722` |

## Qualification record (verbatim)

The qualification record of `0.1.0b5` is committed in the release evidence repository, a repository outside the development repository. Its SHA-256 is `0507f726c28616c3afd2baeae6854b0a1ea1c085daf780d2a53a00a65a5611e2`. It is reproduced here without change, so that the evidence of the qualification (G7) is held in this repository once the chapter is integrated; cite it, do not extend it.

~~~~json
{
  "artifacts": {
    "sdist": {
      "filename": "workflow_coordinator-0.1.0b5.tar.gz",
      "sha256": "7403981b3044afc8f5bef32c1598fc2736695d2083f5abc174bbe3550c78d722",
      "url": "https://test-files.pythonhosted.org/packages/b2/ae/3c074269a370970d4c405788c2dac204b7bea360e6c23d4f7f61d019f96b/workflow_coordinator-0.1.0b5.tar.gz"
    },
    "wheel": {
      "filename": "workflow_coordinator-0.1.0b5-py3-none-any.whl",
      "sha256": "858c1a32a52986ea5d8e222259f415244a531e8b6794d3fc95e1c0a1a575e28e",
      "url": "https://test-files.pythonhosted.org/packages/f6/01/c1a6e0a13cdbf75344fa489eee56db45953e1ff31c450ac356be5f05634c/workflow_coordinator-0.1.0b5-py3-none-any.whl"
    }
  },
  "identity": {
    "implementation_tree_sha256": "89a11bc6e2c87e51d0a44371e15e2c1a374e2571482342bb67e785af2a59ba24",
    "source_commit": null,
    "version": "0.1.0b5"
  },
  "kind": "wfc-release-qualification-record",
  "limitation": "Q1 is a technical consumer smoke qualification only (one new AsciiDoc leaf per adapter); it is not a bugfix qualification and says nothing about the behaviour of a model beyond that task.",
  "runs": {
    "A": {
      "adapter": "claude_cli",
      "archive": "archive/unclassified/greeter-run-1b1a1b6bbd0d4bfba813d06aaa725938",
      "archive_commit": "687690f5bdb9e6d85932ff5cfa93ee6ff7989d8e",
      "checks": [
        {
          "id": "0a",
          "ok": true
        },
        {
          "id": "0b",
          "ok": true
        },
        {
          "id": "1a",
          "ok": true
        },
        {
          "id": "1b",
          "ok": true
        },
        {
          "id": "2",
          "ok": true
        },
        {
          "id": "2b",
          "ok": true
        },
        {
          "id": "3",
          "ok": true
        },
        {
          "id": "4",
          "ok": true
        },
        {
          "id": "5",
          "ok": true
        },
        {
          "id": "5b",
          "ok": true
        },
        {
          "id": "5c",
          "ok": true
        },
        {
          "id": "5d",
          "ok": true
        },
        {
          "id": "6",
          "ok": true
        },
        {
          "id": "6a",
          "ok": true
        },
        {
          "id": "6b",
          "ok": true
        },
        {
          "id": "6c",
          "ok": true
        },
        {
          "id": "6d",
          "ok": true
        },
        {
          "id": "6e",
          "ok": true
        },
        {
          "id": "6f",
          "ok": true
        },
        {
          "id": "6g",
          "ok": true
        },
        {
          "id": "6h",
          "ok": true
        },
        {
          "id": "6i",
          "ok": true
        },
        {
          "id": "6j",
          "ok": true
        }
      ],
      "commission_digest": "4cfbd9a2b824d9bbc8ee709e3d49766caf4c45f0e07467193abd3938ab4766c9",
      "commission_id": "wfc-q1a-0-1-0b5-consumer-smoke-claude-001",
      "envelope_digest": "ccbf58bd36bba0e4feb734d4a35dbff1c5a69ca609233fa64f2eded6a03c3749",
      "exit_code": 0,
      "reason": "",
      "reviewer": {
        "model": "claude-sonnet-5",
        "reasoning": "high"
      },
      "run_id": "RUN-1b1a1b6bbd0d4bfba813d06aaa725938",
      "verdict": "passed",
      "work_item_id": "WI-WFC-Q1A-0-1-0B5-CONSUMER-SMOKE-CLAUDE-001",
      "worker": {
        "model": "claude-haiku-5-5",
        "reasoning": "medium"
      }
    },
    "B": {
      "adapter": "codex_cli",
      "archive": "archive/unclassified/greeter-run-4ab74b9bf187483588080b83f0323e42",
      "archive_commit": "60ed718e67cdd2362843b975b30b6bef9681d77a",
      "checks": [
        {
          "id": "0a",
          "ok": true
        },
        {
          "id": "0b",
          "ok": true
        },
        {
          "id": "1a",
          "ok": true
        },
        {
          "id": "1b",
          "ok": true
        },
        {
          "id": "2",
          "ok": true
        },
        {
          "id": "2b",
          "ok": true
        },
        {
          "id": "3",
          "ok": true
        },
        {
          "id": "4",
          "ok": true
        },
        {
          "id": "5",
          "ok": true
        },
        {
          "id": "5b",
          "ok": true
        },
        {
          "id": "5c",
          "ok": true
        },
        {
          "id": "5d",
          "ok": true
        },
        {
          "id": "6",
          "ok": true
        },
        {
          "id": "6a",
          "ok": true
        },
        {
          "id": "6b",
          "ok": true
        },
        {
          "id": "6c",
          "ok": true
        },
        {
          "id": "6d",
          "ok": true
        },
        {
          "id": "6e",
          "ok": true
        },
        {
          "id": "6f",
          "ok": true
        },
        {
          "id": "6g",
          "ok": true
        },
        {
          "id": "6h",
          "ok": true
        },
        {
          "id": "6i",
          "ok": true
        },
        {
          "id": "6j",
          "ok": true
        }
      ],
      "commission_digest": "016740ccc67bf15341a847d34759dcc275662ab7d87103c98445ddbd6777b0c8",
      "commission_id": "wfc-q1b-0-1-0b5-consumer-smoke-codex-001",
      "envelope_digest": "430c4bdf1b6a2b84e9ac0f15c16887384c4df0c82b4972eeb05e9327e6fd8fbf",
      "exit_code": 0,
      "reason": "",
      "reviewer": {
        "model": "gpt-6.1-terra",
        "reasoning": "high"
      },
      "run_id": "RUN-4ab74b9bf187483588080b83f0323e42",
      "verdict": "passed",
      "work_item_id": "WI-WFC-Q1B-0-1-0B5-CONSUMER-SMOKE-CODEX-001",
      "worker": {
        "model": "gpt-6.2-sol",
        "reasoning": "medium"
      }
    }
  },
  "schema_version": 1,
  "tag": "v0.1.0b5",
  "tag_run_id": "52767967235",
  "tagged_commit": "1f39083dff0d0cc3731b813296ea1de8ca7b2dd7",
  "verdict": "passed",
  "version": "0.1.0b5"
}
~~~~

## What to write

1. A chapter `docs/cold_storage/project_history/0.1.0b5/31-the-release-of-0-1-0b5.adoc` in the style of the model chapters (heading levels, label vocabulary, anchors with the prefix of the chapter number): a short evidence-base note first; the release preparation read from Git; the push and the tag; the hosted runs and the publication (a timeline table); the artifact identity and the digest table (full digests, sources named); the qualification and its disposition (each Q1 Run separately, then what the maintainer stated, as class 3, and no more); the external settings and the approval as maintainer acts, only as far as the facts above state them; the Operator's post-publication verification; a five-class table; a "What this chapter does not claim" list; and the open items at the cut-off.
2. `docs/cold_storage/project_history/README.adoc`: add the chapter to the part of `0.1.0b5`, update the sentences that list the published releases and that say which releases have their own chapter, as far as needed and with a dated note in the style of the existing notes; keep every existing chapter text, anchor and the moved-path table unchanged.
3. The independent review artifacts `docs/cold_storage/backlog/0.1.0b5/release-0.1.0b5/release-0.1.0b5-broad-review.adoc` and `docs/cold_storage/backlog/0.1.0b5/release-0.1.0b5/release-0.1.0b5-focused-review.adoc` are written by the reviewer, not the worker.
4. Do not edit any other file.

## Acceptance

The chapter exists with the evidence-class label on every fact and the full digests as listed; each Q1 Run and any maintainer statement are recorded separately and not beyond what was given; no archive, cleanup, Runtime promotion or closure is claimed as done unless a fact above states it; the README is consistent with the chapter and nothing else in it changed; no other file changed; `make docs-render` and `make lint` pass. The independent review checks every digest and statement character for character against this task and the files, looks for anything stronger than the sources say, and applies the blocking threshold.

## Withheld authority

No change outside the scope; no source, skill, test, script, configuration, release-note or `.wfc/` change; no Runtime, adapter, launch, plan or archive action; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real uncertainty is recorded in the chapter as a non-reconstructable fact and in the handoff; stop only if the facts contradict each other so that the chapter cannot be written, and say precisely where.
