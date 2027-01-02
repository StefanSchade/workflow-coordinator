# P1: Pin the effect-freedom of `model` and `reducer` by their import sets and banned calls (slice S2.1)

This is an implementation Commission of the initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION`, authorised by the maintainer's order of 2027-01-01 (preparatory, low-risk architecture safeguards and obviously stale docstrings may be implemented and qualified now). Its basis is the migration plan `docs/warm_storage/post-beta-planning/architecture-reconstruction/18-migration-plan.adoc` and the target architecture `docs/warm_storage/post-beta-planning/architecture-reconstruction/16-target-architecture.adoc` (on `main`, independently reviewed; read the named slice and the passages it cites first). Behaviour preservation is the rule: no semantic change, no change of any gate, test selection or timeout, no weakening of any existing assertion.

## The slice

Implement slice P1 of document 18 (`docs/warm_storage/post-beta-planning/architecture-reconstruction/18-migration-plan.adoc`, anchor `s-p1`, brief `brief-p1`) exactly as specified there: new test functions in `tests/architecture/test_package_boundaries.py` or in a new file `tests/architecture/test_core_purity.py` (your choice within these two paths): the exact import sets of `model` and `reducer` (`from __future__ import annotations` admitted in both; `model`'s `TYPE_CHECKING` import of `resource_plan` admitted by name), the banned calls of document 16's purity section absent from both modules, module discovery by dotted name through `importlib` and the module's origin (not by a hard-coded path) so a later move cannot make the test vacuous, and a negative fixture (an in-memory module with one forbidden import and one banned call) that shows the guard fails. Read the existing guards in `tests/architecture/test_package_boundaries.py` first and follow their conventions (`ast` walk, `TYPE_CHECKING` imports counted); `test_gate_coverage.py`'s negative-case style is the model for the fixture. Note that `test_package_boundaries.py` is in the `format-check` recipe.

## Evidence labels

`[V]` verified by reading the cited file and lines; `[M]` measured by a command you ran; `[D]` design decision with its reason; `[G]` evidence gap.

## How to work

Read the slice and its cited sources first, then verify every premise against the actual files (line numbers in the plan may have shifted by a line or two; the code is the authority). One complete candidate per Worker Hop. Run `make lint`, `make format-check`, the tests you added or touched, and where the full suite is cheap enough in your view run it; the Coordinator runs the evidence sequence after your Hop. Write the reviews' durable artifacts only when you are a reviewer. The review artifacts live under the documentation directory given in the scope; they are durable artifacts written only by the reviewers.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

The new test passes on the current modules and fails on the negative fixture; no existing assertion changes; `src/` is unchanged; `make lint`, `make format-check`, `make docs-render` and `make test` pass; the independent broad review ran the new test, the negative case and a check that a deliberately added forbidden import would fail it, and found no blocking defect.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, widening of scope, or authorization of another Work Item. Any change to `src/`, to other tests, to `scripts/`; any change of another guard. Any change of a gate, the test selection or a timeout; any weakening of an existing assertion; any behaviour change in `src/`.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
