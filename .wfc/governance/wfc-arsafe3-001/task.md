# P3: Correct the obviously stale docstrings and comments (slice S1.3 part a)

This is an implementation Commission of the initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION`, authorised by the maintainer's order of 2027-01-01 (preparatory, low-risk architecture safeguards and obviously stale docstrings may be implemented and qualified now). Its basis is the migration plan `docs/warm_storage/post-beta-planning/architecture-reconstruction/18-migration-plan.adoc` and the target architecture `docs/warm_storage/post-beta-planning/architecture-reconstruction/16-target-architecture.adoc` (on `main`, independently reviewed; read the named slice and the passages it cites first). Behaviour preservation is the rule: no semantic change, no change of any gate, test selection or timeout, no weakening of any existing assertion.

## The slice

Implement slice P3 of document 18 (`docs/warm_storage/post-beta-planning/architecture-reconstruction/18-migration-plan.adoc`, anchor `s-p3`, brief `brief-p3`): correct, to what the code actually does, each stale docstring or comment that the package README lists under "outside scope" (`docs/warm_storage/post-beta-planning/architecture-reconstruction/README.adoc`, anchor `outside-scope`) and that slice P3 names, for example `model.py:1`, `slice4.py:1`, `persistence.py:1`, `reducer.py:921-925`, `vertical.py:438`, `vertical.py:740-742`, `frontdoor/verify.py:3-4`, `provider_limits.py:1-3`, `frontdoor/journal.py:160-169`, `evidence.py:458-461` and `:581-583`, `execution_launcher.py:743-745`, `codex_adapter.py:3-5`, `model.py:1334-1336`, `retrieval_server.py:9-11`, `mcp_bridge_client.py:13-18`, `operator.py:1016-1017` and `:1203-1205`, `git_facts.py:76-77` and `:1426`, and the test function name at `tests/unit/test_resource_plan.py:216`. Line numbers may have shifted: verify each row against the code first, and correct only rows that are in fact stale; a row that turns out not to be stale is left alone and reported. State the rule, not a count or a line number, in the new text. Optional: the admission-bypass sentence in the docstring of `proof_harness.py` that document 16 asks for (proof profile section), only if you can verify it. Do *not* touch `src/workflow_coordinator/frontdoor/lifecycle.py` at all (its `wfc run --help` text is command output, decision G-P3b), and do not touch `operator.py:2` (printed by the engine's `--help`). Only comment lines, docstring lines and the one test name may change: no executable statement, no string that a command prints, no text that a test scans for (`test_package_boundaries.py` scans for `__file__`, `PYTHONPATH`, `PYTHONSAFEPATH`; `test_wfc_presentations.py`, `test_environment_composition.py` and `test_mcp_service_declaration.py` also scan text: do not introduce or remove any scanned token). Record before/after `wfc run --help` and the engine's `--help` output of your checkout and confirm they are byte-identical.

## Evidence labels

`[V]` verified by reading the cited file and lines; `[M]` measured by a command you ran; `[D]` design decision with its reason; `[G]` evidence gap.

## How to work

Read the slice and its cited sources first, then verify every premise against the actual files (line numbers in the plan may have shifted by a line or two; the code is the authority). One complete candidate per Worker Hop. Run `make lint`, `make format-check`, the tests you added or touched, and where the full suite is cheap enough in your view run it; the Coordinator runs the evidence sequence after your Hop. Write the reviews' durable artifacts only when you are a reviewer. The review artifacts live under the documentation directory given in the scope; they are durable artifacts written only by the reviewers.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

The diff contains only comment, docstring and test-name lines; `wfc run --help` and the engine's `--help` are byte-identical before and after; each corrected statement is true against the code (cite the lines); `make lint`, `make format-check`, `make docs-render` and `make test` pass; the independent broad review verified, by a sample of every file touched, that each changed line is a comment or docstring and re-ran the help comparison.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, widening of scope, or authorization of another Work Item. Any executable change; `src/workflow_coordinator/frontdoor/lifecycle.py`; any module rename; any other test. Any change of a gate, the test selection or a timeout; any weakening of an existing assertion; any behaviour change in `src/`.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
