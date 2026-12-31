# AR-1a: Architecture reconstruction -- method, static survey, and the semantic core (program versus interpreter)

This is the first work package (AR-1a) of the maintainer-ordered initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION` (read `docs/backlog/FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION.adoc` completely first, then the records it names under *Related records*). Initiative: understand the emergent WFC architecture as it is implemented, document it navigably, then (later, separately) consolidate it. It is analysis and documentation only: no product code, no tests, no gates, no configuration.

## As-is reference

The code state to be reconstructed is `main` at full commit `a4743749` as checked out here (`src/`, `tests/`, `scripts/` are exactly that state; documentation-only Commissions of this initiative change nothing under them). Every statement about the implementation in your documents is made about this state. Name it in the documents.

## Maintainer requirements that bind this package (summary; the FTR and the order behind it are authoritative)

* The FTR's section 3 map is a *working draft and a hypothesis to test*, never a result to copy. Derive the real components, boundaries and dependency directions from the code and tests. Do not force a layered architecture, and do not force a one-to-one mapping of components to Python files.
* Distinguish three kinds of rule explicitly: *program-specific rules* (declared phases, roles, routes, sequences of a workflow program), *general interpreter rules* (how any program is interpreted, how state is reduced), and *overriding governance invariants* (hold whatever program is selected). Establish, with evidence, where each lives today and how explicit and secured the delimitation is. Treat the FTR section 4 "observation to verify" (compiler templates versus `governance/workflow-programs/` YAML versus the reducer) as a question to answer from the code, not a finding.
* Distinguish static dependencies, runtime call relations and data flows.
* Size (LOC) is an observation to explain, never a reason in itself. Judge architecture problems by their actual architectural effect. Missing current use is no sufficient reason to remove something; hypothetical future use is no sufficient reason to keep it.

## What to produce (files exactly as scoped)

Directory: `docs/warm_storage/post-beta-planning/architecture-reconstruction/` (new; you create it by writing the files). AsciiDoc only. Informative and non-authorizing: state that in each document header. Diagrams are PlantUML written as plain `[source,plantuml]` listing blocks (`@startuml` ... `@enduml`); the strict docs render does not render them, it must only parse the file without a warning. Do not use diagram extensions or includes of non-existent files.

1. `README.adoc` -- the package index: purpose, the as-is reference (`a4743749`), the evidence labels below, the document list with status (this Commission fills AR-1a rows; later packages AR-1b to AR-1e add theirs), a short statement of what the package is not (no decision, no authorization).
2. `01-method-and-static-survey.adoc` -- method; a complete module inventory of `src/workflow_coordinator` (every `.py` file and `frontdoor/`, plus `agent_skill/` and `resources/` at directory level): measured size, stated responsibility, what it imports from the package (measured, see below), and who imports it; the static import graph at module level with cycles and fan-in/fan-out facts; the existing mechanical guards in `tests/architecture/` and what each actually enforces (read the tests, run nothing that needs `make`), including how a package-structure change would affect each guard. This is the shared factual base for AR-1b to AR-1e: make it precise and reusable.
3. `02-semantic-core-and-program-interpreter.adoc` -- the semantic core in depth: `model.py`, `reducer.py`, `serialization.py`, `commissioning.py` (compilation and the program templates), `prompt.py`, `structured_result_schema.py`, and whatever else the evidence shows belongs to them. For each: responsibility and delimitation, inputs and input contract, essential processing, outputs and error states, public interface, dependencies and permitted directions, side effects, trust and authority boundaries, realization in the repository, existing tests and guards, and protection gaps. Then the program-versus-interpreter-versus-governance-invariant inventory (a table of concrete rules with `file:line`), including the status of `governance/workflow-programs/` YAML files and of any program the code or tests still refer to, and whether program semantics hide in the reducer. Whether the FTR's "Workflow Interpreter" and "State Machine / Reducer" are separable in the code is an explicit question to answer.
4. `ar1a-broad-review.adoc` and `ar1a-focused-review.adoc` -- the review artifacts written by the reviewers (durable artifacts; the program defines who writes which).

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

The three documents and the README exist in the scoped directory, render strictly, state the as-is reference commit, carry evidence labels, contain the module inventory with measured imports, the guard analysis, the per-component descriptions of the semantic core in the contract schema above, and the program-versus-interpreter-versus-invariant inventory with `file:line` evidence. The independent broad review verified the central claims against the source and found no remaining blocking defect; `make lint`, `make format-check` and `make docs-render` pass.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, change of any gate or test, change to `src/`, `tests/` or `scripts/`, widening of scope, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
