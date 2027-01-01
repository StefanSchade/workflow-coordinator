# AR-2a-2: Independent reassessment of architecture consolidation options -- confrontation with the earlier recommendations and maintainer decision document

This is work package 2 of 2 of the analysis order AR-2a (maintainer order of 2027-01-01). Package 1 produced, under a restricted information view, the preserved *initial* assessment `docs/warm_storage/post-beta-planning/architecture-reconstruction/14-independent-consolidation-assessment-initial.adoc` (on `main`). Nothing is hidden from you in this package. Your task is the confrontation: set the initial assessment against the earlier recommendations and produce a compact decision document that lets the maintainer decide each option on a reasoned basis.

Pure analysis and documentation. No change to product code, tests, runtime, qualification rules, configuration or remotes; no removal and no semantic change; **no target architecture is released** (a concrete target follows only after the maintainer's decisions). Document 14 and all earlier documents stay unchanged: where you find a defect in one, record it in your document instead of editing it.

## Quality goals that now apply (maintainer order of 2027-01-01)

The development phase and the strategic goals have changed. Human readability, architectural traceability and maintainability *by humans* are now independent, highly weighted quality goals. WFC is expected to be presented and applied in professional settings, where third parties must be able to convince themselves of the architecture and its guarantees independently of the capability of strong LLMs. That strong LLMs can still maintain and extend the present system successfully is therefore *not* a sufficient argument against a structural consolidation. There is no mandate for a fundamental redesign: the grown architecture is in principle sound. Equally, neither a blanket endorsement of decomposing large modules nor a blanket preservation of existing structures is intended: judge each option on its own evidence.

Binding at all times and available to you in full: the security, authority, governance and semantic invariants of WFC (the verified rules recorded in the Technical Model and the reference documents that are visible to you). They are not an object of this assessment.

## Inputs to confront

* The initial assessment (document 14): read it completely, including its option sections, its limits section and its section on evaluative content found in its inputs.
* The preliminary consolidation plan AR-2 (`docs/warm_storage/post-beta-planning/architecture-reconstruction/13-preliminary-consolidation-plan.adoc`), in particular the stated non-recommendations and what is deliberately not proposed (the maintainer points at pages 68 to 69 of the architecture draft PDF), and the problem inventory (`12-problems-and-latent-functionality.adoc`).
* The boundary record of 2026-09-24 (`docs/backlog/FTR-WFC-ARCHITECTURAL-CORE-AND-CONSOLIDATION-BOUNDARIES.adoc`) and the initiative record (`docs/backlog/FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION.adoc`).
* The reviews of earlier packages only as evidence sources, never as proof that a decision remains optimal: the earlier decisions were taken under earlier goals; do not assume they are still right, and do not assume they are wrong.

## The options to assess, each on its own

1. Decomposition of `src/workflow_coordinator/operator.py` along its identified responsibilities.
2. Decomposition of `src/workflow_coordinator/frontdoor/lifecycle.py`.
3. Decomposition of `src/workflow_coordinator/serialization.py`.
4. The internal structure of `src/workflow_coordinator/reducer.py`.
5. The structure of `run_serial_hops` (locate it yourself).
6. Renaming or consolidating historically grown modules such as `vertical.py` and `slice4.py` (and any comparable ones you find).
7. The delimitation of Workflow Interpreter and Reducer.
8. An understandable hierarchical package structure.
9. Explicit dependency rules and component contracts (including how they would be secured mechanically).
10. A stronger assignment of tests to components.
11. Latent and historical mechanisms: *do not* classify the historical convergence logic (the correction convergence escape) as obsolete merely because it is currently unused; the workflow definition historically embedded in the core is a concrete candidate for an examination of its present necessity and a possible later removal. No removal and no semantic change is proposed or authorised here.

For each option work out: (1) benefit for maintainability by LLMs, context need and token efficiency; (2) benefit for human readability, comprehensibility, navigability and independent technical assessment by third parties; (3) potential for better test isolation and component-related qualification; (4) cost of implementation and qualification; (5) risks of the change; (6) risk mitigation through characterization tests, explicit contracts and small behaviour-preserving steps; (7) disadvantages and long-term cost of keeping the present structure; (8) recommendation, rationale, uncertainties and any additional investigation needed.

Separate, with the labels below, measured findings, demonstrated properties, reasoned hypotheses and mere expectations. In particular a claimed saving of token consumption is never presented as established without evidence: where you can measure something relevant (for example what a reader must load to make a given change, counted in lines, bytes or distinct responsibilities per module and per function; how many modules a typical change touches), measure it with your own commands and state exactly what was and was not measured.

## What to produce (files exactly as scoped)

Directory `docs/warm_storage/post-beta-planning/architecture-reconstruction/` (AsciiDoc; PlantUML only as plain `[source,plantuml]` listing blocks; informative and non-authorizing, say so in the header; as-is reference `a4743749` for `src/`, `tests/`, `scripts/`, plus the current merged state of the package).

1. `README.adoc` -- extend the index with document 14 and the new rows and status.
2. `15-consolidation-options-decision.adoc` -- a *compact* decision document (a decision aid, not a survey): for each of the eleven options one entry stating the initial assessment (from document 14, kept recognisable), the earlier recommendation and its stated reason (AR-2, the 2026-09-24 record), agreement or divergence, *why* (re-verify against code and tests wherever the two differ or where the reason rests on a premise that may have changed with today's goals; mark what you re-verified), the resulting recommendation with uncertainties and required further investigation, prerequisites and the risk-mitigation path (characterization tests, explicit contracts, small behaviour-preserving steps), and the concrete question the maintainer must decide. Close with: a table of all options and their recommendation; the interactions and a suggested decision order; the open maintainer decisions; what would have to be investigated before any target structure is proposed. State explicitly that no target architecture is released and that no removal or semantic change is proposed. Record under "documentation follow-ups (recorded, not performed)": the truncated hierarchical diagram on page 374 of the architecture draft PDF (find the source diagram in the planning package and state the probable cause if you can establish it) and the missing readable end-to-end sequence of one Commission through the logical components (Commission Intent, Front Door, Commission Formation, Admission, Workflow Interpretation, Hop execution, Evidence, Reduction, Persistence, completion); do not fix either here.
3. `ar2a2-broad-review.adoc` and `ar2a2-focused-review.adoc` -- the review artifacts. The broad review checks independently against source, tests and the cited documents that the comparison is fair to both sides (neither the initial nor the earlier view is strawmanned), that the divergences are re-verified where claimed, that no token or effort saving is stated above its evidence, that latent functionality is not classified obsolete for lack of use (the correction convergence escape) and that the historically embedded core workflow is treated only as a candidate for an examination, and that nothing beyond analysis is proposed as decided.

## Acceptance

README, document 15 and the review artifacts exist, render strictly, cover all eleven options with the required entries, contain the closing table, the decision order, the open decisions, the further investigations and the recorded documentation follow-ups, release no target architecture and propose no removal or semantic change. The independent broad review verified the comparison and the re-verified divergences against code and tests and found no remaining blocking defect; `make lint`, `make format-check` and `make docs-render` pass.

## Evidence labels

`[V]` verified by reading the cited file and lines; `[M]` measured by a command you ran; `[P]` demonstrated property (test or executable check you ran); `[H]` reasoned hypothesis; `[X]` mere expectation; `[G]` evidence gap.

## How to work

* The source is large (about 39,000 lines in `src/workflow_coordinator`); read selectively and systematically. Use `ast` to compute imports, public names and definitions; read the cores (`model.py`, `reducer.py`, `commissioning.py`) closely, others by interface and entry points. State in the method section what you read closely and what you only surveyed mechanically, so the review can target the weakly covered parts.
* Use the provided Python for read-only analysis. Do not run `make`, the test suite or any gate: the Coordinator runs the declared evidence (`make lint`, `make format-check`, `make docs-render`) after your Hop. Do not report `blocked` because a tool is missing from your view.
* Keep each document coherent and navigable (table of contents, stable section anchors, cross-references with `xref:` or relative `link:` that resolve). A broken reference or an AsciiDoc warning fails the strict render.
* No company-specific content. No credentials. German is not required; write in English like the other documents of the repository.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, change of any gate or test, change to `src/`, `tests/` or `scripts/`, widening of scope, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
