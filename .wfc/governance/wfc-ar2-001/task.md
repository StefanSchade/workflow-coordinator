# AR-2: Preliminary consolidation plan -- small independently qualifiable, behaviour-preserving refactoring slices derived from the verified as-is model

This is work package AR-2 of the maintainer-ordered initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION` (read `docs/backlog/FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION.adoc` completely first). AR-1a is integrated; this package continues the as-is reconstruction. Analysis and documentation only: no product code, tests, gates or configuration are changed.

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

Directory `docs/warm_storage/post-beta-planning/architecture-reconstruction/` (documents 01 to 12 are the reviewed As-is model, merged on `main`; `pdf-rendering.adoc` is tooling). AsciiDoc; PlantUML as plain `[source,plantuml]` listing blocks; informative and non-authorizing (say so in each header): this is a *preliminary* plan for the maintainer's review; nothing in it is decided or released, and no implementation is authorized.

1. `README.adoc` -- extend the index with the AR-2 rows and status.
2. `13-preliminary-consolidation-plan.adoc` -- the plan. Derive every slice from a problem, discrepancy or latent-functionality item recorded in document 12 (and documents 09 to 11), cite it, and re-verify against code and tests where the slice depends on it. Organise as small independently qualifiable refactoring slices in stages (suggested order: 1 documentation and model corrections; 2 architecture tests that secure verified boundaries; 3 removal of unwanted dependencies and side entries; 4 typed contracts at the verified interfaces; 5 decomposition of large modules along identified responsibilities, only where document 12 shows a responsibility problem and never because of size alone; 6 consolidation or controlled removal of historical mechanisms, each separately authorized). For every slice state: purpose, components concerned, prerequisites and ordering constraints, contracts and behaviour to preserve, test protection (which existing tests exercise the subject, which new architecture or characterization tests would be needed, with the honest limits from document 07), acceptance criteria, risks, and the per-Hop qualification that document 08 would allow (as an option only; the gate contract, test selection and timeouts are not changed by this plan). Behaviour preservation is the default; mark any slice that would change behaviour as a separate semantic change. Include the dependency graph between slices (PlantUML), an explicit list of what is deliberately *not* proposed, the open maintainer decisions, and the risks of a package-structure change.
3. `ar2-broad-review.adoc` and `ar2-focused-review.adoc` -- review artifacts. The broad review checks each slice against the as-is model and the code/tests: that the cited problem exists, that the preserved contracts and the claimed test protection are real (each "secured by" claim names a test that exercises its subject), that slices are independently qualifiable and correctly ordered, and that nothing outside the mandate (gate, selection or timeout change; removal because of missing use alone) is proposed as decided.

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

README, document 13 and the review artifacts exist, render strictly, name the as-is reference, carry evidence labels, contain slices with all required fields derived from cited problems of document 12, the dependency graph, the not-proposed list, the open maintainer decisions and the package-structure risks, and propose no gate, selection or timeout change and no removal as decided. The independent broad review verified the slices' premises, preserved contracts and claimed test protection against code and tests and found no remaining blocking defect; `make lint`, `make format-check` and `make docs-render` pass.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, change of any gate or test, change to `src/`, `tests/` or `scripts/`, widening of scope, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
