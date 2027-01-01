# AR-1e: Architecture reconstruction -- synthesis: the consolidated hierarchical component model with contracts, multi-level PlantUML views, dynamic views cross-checked against the static model, problem and latent-functionality inventory, and the whole-model independent review

This is work package AR-1E of the maintainer-ordered initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION` (read `docs/backlog/FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION.adoc` completely first). AR-1a is integrated; this package continues the as-is reconstruction. Analysis and documentation only: no product code, tests, gates or configuration are changed.

## As-is reference

The code state to be reconstructed remains `a4743749` (full `a4743749385f8a3d48e1d1d59b5a2d481e527ac0`): `src/`, `tests/` and `scripts/` here are exactly that state; `main` has since moved only by documentation (the AR-1a package and its governance bundle). Every statement about the implementation is made about that state; name it in your documents. Reading `src/`, `tests/` and `scripts/` is required; only writing there is withheld.

## Maintainer requirements that bind this package (summary; the FTR and the order behind it are authoritative)

* The FTR's section 3 map is a *working draft and a hypothesis to test*, never a result to copy. Derive the real components, boundaries and dependency directions from the code and tests. Do not force a layered architecture, and do not force a one-to-one mapping of components to Python files.
* Distinguish three kinds of rule explicitly: *program-specific rules* (declared phases, roles, routes, sequences of a workflow program), *general interpreter rules* (how any program is interpreted, how state is reduced), and *overriding governance invariants* (hold whatever program is selected). Establish, with evidence, where each lives today and how explicit and secured the delimitation is. Treat the FTR section 4 "observation to verify" (compiler templates versus `governance/workflow-programs/` YAML versus the reducer) as a question to answer from the code, not a finding.
* Distinguish static dependencies, runtime call relations and data flows.
* Size (LOC) is an observation to explain, never a reason in itself. Judge architecture problems by their actual architectural effect. Missing current use is no sufficient reason to remove something; hypothetical future use is no sufficient reason to keep it.


## Lessons from AR-1a that bind this package

* AR-1a needed five corrections, all of one class: a cell or sentence claiming that a test *secures* a rule when the cited test did not exercise the rule's subject, and absolutes ("only", "never", "all") stated without an exhaustive check. For every "secured by" statement, open the cited test and confirm it exercises the subject; otherwise mark it `[H]` or name the real test or the gap. Qualify every absolute or back it with a stated exhaustive measurement.
* Reuse, do not redo: read the package documents already on `main` first (`README.adoc`, `01-method-and-static-survey.adoc`, `02-semantic-core-and-program-interpreter.adoc` and the two AR-1a review artifacts, including their open items). They hold the module inventory, the measurement script and the import graph. Cite them by section instead of repeating them; where your reading contradicts them, record the discrepancy explicitly (a section "Discrepancies against AR-1a and other documents") instead of silently overriding.
* Use the same per-component contract schema as AR-1a document 02: responsibility and delimitation; input and input contract; essential processing; output and error states; public interface; dependencies and permitted directions; side effects; trust and authority boundaries; realization in the repository; existing tests and guards; protection gaps.

## What to produce (files exactly as scoped)

Directory `docs/warm_storage/post-beta-planning/architecture-reconstruction/` (exists; documents 01 to 08 are the verified building blocks -- synthesise from them, re-verify against the code wherever you combine or generalise; do not copy unverified statements). AsciiDoc; PlantUML as plain `[source,plantuml]` listing blocks (no include, no external rendering needed); informative and non-authorizing (say so in each header); name the exact as-is repo state.

1. `README.adoc` -- extend the index with the AR-1e rows and status.
2. `09-consolidated-component-model.adoc` -- the hierarchical component model (levels from the whole product down to the components of documents 02 to 06: Front Door, Commission formation, Commission Interface/Admission, Workflow Interpreter versus Reducer, Prompt Assembly, Evidence/Persistence/Journal/Recovery, Git observation and trusted mutation, Execution Port/Launcher/Boundary, Provider Adapters, MCP/Git-read/Retrieval sidecars, Level-0/Level-1 placement) with a component contract per component in the uniform schema of document 02, a reconciliation of the maintainer's working-draft map (FTR section 3) against the verified model (confirmed, refined, refuted, open), and the answers to the FTR section 3 open questions.
3. `10-architecture-views.adoc` -- PlantUML diagrams at several abstraction levels: hierarchical decomposition, component dependency (static import direction, with guarded and unguarded edges marked), layered/trust-boundary view, each with a legend and the derivation of its edges (`[M]` or `[V]`).
4. `11-dynamic-views.adoc` -- sequence and activity diagrams for: request, compile, verify, launch; one full Hop; evidence execution and error handling; review and correction cycles; interruption and recovery; run completion and archive. Cross-check each against the static model and state every mismatch found.
5. `12-problems-and-latent-functionality.adoc` -- the inventory of architecture problems (each with evidence, impact, and whether a behaviour-preserving slice could address it) and the inventory of unused, latent, historical or superseded mechanisms classified by FTR section 6 classes 1 to 6 (use, reachability, qualification, purpose, cost of keeping, effect of removal); no removal recommendation because of missing current use alone, no blanket retention; the consolidated list of discrepancies against existing documentation (Technical Model, operator notes, the handoff) and among documents 01 to 08.
6. `ar1e-broad-review.adoc` and `ar1e-focused-review.adoc` -- the review artifacts. The broad review is an independent review of the *whole* As-is model (documents 01 to 12) against code and tests: verified statements, deviations, open hypotheses, evidence gaps, with sampled re-verification of claims inherited from 02 to 08 and a check that every diagram edge and every "secured by" claim is backed.

## Evidence labels (use on every non-trivial statement)

* `[V]` verified by reading the cited source: give `path:line`.
* `[M]` measured by a script you ran: state the command (an `ast`-based analysis run with the provided Python, output to stdout only; write no scratch file inside the checkout) so a reviewer can rerun it.
* `[H]` working hypothesis, not verified; say what would verify it.
* `[G]` evidence gap: something relevant you could not establish.

A reviewer will check claims against the source independently. A confident wrong statement is a defect; an honest `[H]` or `[G]` is not. Cite line numbers from the files as they are here. Do not copy statements from earlier documents without verifying them: documents (including the FTR, `docs/technical_model/`, `docs/architecture.md` and the handoff-style notes) may be stale. Where they differ from the code, record the discrepancy explicitly in a section "Discrepancies against existing documents".

## How to work

* The source is large (about 39,000 lines in `src/workflow_coordinator`); read selectively and systematically. Use `ast` to compute imports, public names and definitions; read the cores (`model.py`, `reducer.py`, `commissioning.py`) closely, others by interface and entry points. State in the method section what you read closely and what you only surveyed mechanically, so the review can target the weakly covered parts.
* Use the provided Python for read-only analysis. Do not run `make`, the test suite or any gate: the Coordinator runs the declared evidence (`make lint`, `make format-check`, `make docs-render`) after your Hop. Do not report `blocked` because a tool is missing from your view.
* Keep each document coherent and navigable (table of contents, stable section anchors, cross-references with `xref:` or relative `link:` that resolve). A broken reference or an AsciiDoc warning fails the strict render.
* No company-specific content. No credentials. German is not required; write in English like the other documents of the repository.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

README and documents 09 to 12 and the review artifacts exist, render strictly, name the exact as-is repo state, carry evidence labels, contain the hierarchical model with uniform contracts, PlantUML views at several levels, the six dynamic views cross-checked against the static model, the problem and latency inventories, and the discrepancy list. The independent broad review verified the whole model against code and tests and found no remaining blocking defect; every 'secured by' claim names a test that exercises its subject; `make lint`, `make format-check` and `make docs-render` pass.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, change of any gate or test, change to `src/`, `tests/` or `scripts/`, widening of scope, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
