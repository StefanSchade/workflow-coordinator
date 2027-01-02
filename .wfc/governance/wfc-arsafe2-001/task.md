# P2: Make the existing guards fail, not pass with less, on a package-structure change (slice S2.2)

This is an implementation Commission of the initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION`, authorised by the maintainer's order of 2027-01-01 (preparatory, low-risk architecture safeguards and obviously stale docstrings may be implemented and qualified now). Its basis is the migration plan `docs/warm_storage/post-beta-planning/architecture-reconstruction/18-migration-plan.adoc` and the target architecture `docs/warm_storage/post-beta-planning/architecture-reconstruction/16-target-architecture.adoc` (on `main`, independently reviewed; read the named slice and the passages it cites first). Behaviour preservation is the rule: no semantic change, no change of any gate, test selection or timeout, no weakening of any existing assertion.

## The slice

Implement slice P2 of document 18 (`docs/warm_storage/post-beta-planning/architecture-reconstruction/18-migration-plan.adoc`, anchor `s-p2`, brief `brief-p2`) exactly as specified: the seven parts (a) to (g), each with a negative case in its own file, and verify every cited line against the current code first. (a) `tests/architecture/test_package_boundaries.py` scans recursively; decide the one known text match (`__file__` in the docstring of `src/workflow_coordinator/frontdoor/archive.py:49`) by either editing the word (comment/docstring only) or checking `ast` names instead of text, and record the decision and its reason in your report. (b) `tests/unit/test_boundary_is_config_only.py` scans `frontdoor/` recursively and compares module names, not base names. (c) `tests/architecture/test_bp1_identity.py` computes the exemption from the path relative to the package root and names the package by `workflow_coordinator.__path__`. (d) to (f) the three negative-only scans in `tests/unit/test_wfc_presentations.py`, `tests/unit/test_environment_composition.py` and `tests/unit/test_frontdoor_prepare_checkout.py` assert that they read at least one file and take their root from the imported package. (g) `test_only_cli_imports_skill_module` asserts non-vacuity. `P1` (`tests/architecture/test_core_purity.py`) is already on `main`; do not change it. Where a guard newly reaches code that was never checked and finds something legitimate, record it as a decision in your report; do not fix it up silently.

## Evidence labels

`[V]` verified by reading the cited file and lines; `[M]` measured by a command you ran; `[D]` design decision with its reason; `[G]` evidence gap.

## How to work

Read the slice and its cited sources first, then verify every premise against the actual files (line numbers in the plan may have shifted by a line or two; the code is the authority). One complete candidate per Worker Hop. Run `make lint`, `make format-check`, the tests you added or touched, and where the full suite is cheap enough in your view run it; the Coordinator runs the evidence sequence after your Hop. Write the reviews' durable artifacts only when you are a reviewer. The review artifacts live under the documentation directory given in the scope; they are durable artifacts written only by the reviewers.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

Each part has a negative case that fails without the hardening and passes with it; every existing assertion still holds on today's tree and none is weakened; `src/` is unchanged except, if chosen, the docstring word at `frontdoor/archive.py:49`; `make lint`, `make format-check`, `make docs-render` and `make test` pass; the independent broad review ran the negative cases.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, widening of scope, or authorization of another Work Item. Any change to `src/` other than the single docstring word named above; any other test or guard. Any change of a gate, the test selection or a timeout; any weakening of an existing assertion; any behaviour change in `src/`.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
