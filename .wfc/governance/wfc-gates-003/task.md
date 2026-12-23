# Gate coverage: one binding list of deterministic checks for every place that runs gates (backlog record and design)

Trigger: GitHub release pipeline runs #45 and #46 on `main` failed at `make format-check` (`tests/architecture/test_package_boundaries.py`, line-wrap of `reaching.setdefault(...).update(reached)`, introduced by WI-GM-S3/S4b). The formatting itself was corrected by the operator in `8c150891`. This Work Item records and designs the cause: gate coverage is maintained in several places that drifted apart. The maintainer's goal: one binding list of deterministic checks at ONE place, used by all places; not just a cosmetic fix.

## Facts found by the operator (verify, do not trust)
- WFC Commissions of the Level-1 operator run the evidence commands `lint`, `docs-render`, `test`. `format-check` is not among them; `make check` (= lint, format-check, test) is not what the evidence runs. So a Commission can be accepted and integrated with a failing `format-check`, and the pipeline then fails after integration. The same file was already repaired twice before (`f0b6a3c4`-era `fix(tests)` and `5e5186c7`, "operator unblocking fix").
- `make format-check` covers a hard-coded list of five files, not the repository (`ruff format --check .` would flag 231 files). Which files belong into that list is itself maintained by hand in the Makefile.
- Places that each carry their own gate list: `Makefile` (`check`, `release-preflight`), `.github/workflows/release.yml` (steps Lint, Format check, Required test suite, build, dist-audit ...), `scripts/wfc_release_state.py` (`REQUIRED_GATES`), `docs/developer_guide/ch01_development.adoc` and `ch04_release_management.adoc`, each Commission's evidence commands (operator-authored per Commission), the Consumer Config of this repository (`.wfc/config.yaml` has no evidence-command default) and the skill text. `doc-catalog-check` and `docs-render` are in `release-preflight` but must be checked for presence in the hosted pipeline.
- The release-process simplification (RPS-WI-01..06) created `release-preflight` and `REQUIRED_GATES` but did not make the pipeline, the Makefile and the Commission evidence derive from one list.

## Task
1. Verify the facts above in source and record the finding as a backlog record `docs/backlog/BUG-WFC-GATE-COVERAGE-DRIFT.adoc` (cause chain, evidence incl. the three earlier repairs of the same file, what each place covers, the gap table), registered in `docs/backlog/_open.adoc`.
2. Design, as a document in the same record or a separate `FTR-WFC-SINGLE-GATE-LIST.adoc`, the target: one authoritative, machine-readable list of deterministic gates (names, commands, which contexts require them: local Commission evidence, pre-push, hosted pipeline, release state), consumed by the Makefile, the pipeline, `REQUIRED_GATES`, the documentation and the Commission-authoring guidance, plus a consistency test that fails when a place disagrees. Weigh alternatives (a Makefile aggregate target such as `make gates` that everything calls; a small manifest read by scripts; the committed `.wfc/config.yaml` evidence defaults, noting that a configuration change is reserved to the maintainer), the `format-check` file list versus the whole repository (migration cost, one-time reformat churn, ordering), and the effect on run time of Commission baseline probes (the test gate is ~17 minutes; adding gates must not duplicate it). State the minimal first slice and a split into slices with acceptance, test and qualification strategy, effort and regression risk. Decisions that are the maintainer's (config change, whole-repository formatting, CI changes) are listed as questions with a recommendation.
3. Do not change source, Makefile, workflow, scripts or tests in this Work Item.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. Trusted evidence: `make lint`, `make docs-render`, `make test`. Reviewers always write the review artifact, also when they escalate.

## Acceptance

Facts verified or corrected with source citations; the backlog record and design exist and are registered; the first slice is implementable as one Commission; maintainer questions are precise; nothing outside the scope changed.

## Withheld authority

No push, tag, release, publication, external-setting change, configuration change, Runtime promotion, integration into main or implementation.

## Default escalation

Record an uncertainty with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why.
