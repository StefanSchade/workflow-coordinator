# AR-2a-1: Independent reassessment of architecture consolidation options -- initial, context-restricted assessment

This is work package 1 of 2 of the analysis order AR-2a "Independent Reassessment of Architecture Consolidation Options" (maintainer order of 2027-01-01), within the initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION`. The accepted working basis is the architecture reconstruction (documents 01 to 11 of the planning package, visible to you). The earlier preliminary consolidation plan, its reviews, the problem inventory and the earlier boundary records are deliberately *not visible* in this Commission (Context Sculpting `context_view`): the aim is an independent first judgement under today's goals, not a reproduction of earlier decisions. Do not look for them, do not reconstruct them from memory or history (no Git history reading beyond what your view offers), and do not cite or infer them. If you notice that something you read already contains an evaluative recommendation, say so in the document under limits and weigh it as input like any other.

This is a pure analysis and documentation Commission. No change to product code, tests, runtime, qualification rules, configuration or remotes. It releases no target architecture.

## Quality goals that now apply (maintainer order of 2027-01-01)

The development phase and the strategic goals have changed. Human readability, architectural traceability and maintainability *by humans* are now independent, highly weighted quality goals. WFC is expected to be presented and applied in professional settings, where third parties must be able to convince themselves of the architecture and its guarantees independently of the capability of strong LLMs. That strong LLMs can still maintain and extend the present system successfully is therefore *not* a sufficient argument against a structural consolidation. There is no mandate for a fundamental redesign: the grown architecture is in principle sound. Equally, neither a blanket endorsement of decomposing large modules nor a blanket preservation of existing structures is intended: judge each option on its own evidence.

Binding at all times and available to you in full: the security, authority, governance and semantic invariants of WFC (the verified rules recorded in the Technical Model and the reference documents that are visible to you). They are not an object of this assessment.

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

Directory `docs/warm_storage/post-beta-planning/architecture-reconstruction/` (AsciiDoc; PlantUML only as plain `[source,plantuml]` listing blocks; informative and non-authorizing, say so in the header; name the exact as-is repo state `a4743749` for `src/`, `tests/`, `scripts/`).

1. `14-independent-consolidation-assessment-initial.adoc` -- the initial assessment: one section per option above, with the eight criteria, the labelled evidence, a recommendation with uncertainties and required further investigations, and a short section on what context you had and did not have. The document is the preserved *initial* finding: a later Commission will confront it with the earlier recommendations and must not have to edit it, so write it as a finished, self-contained document. Keep it compact: a decision aid for the maintainer, not a survey.
2. `ar2a1-broad-review.adoc` and `ar2a1-focused-review.adoc` -- the review artifacts. The broad review checks, independently against source and tests, that the measured and verified claims are true, that no claim about tokens or savings is stated above its evidence, that each option is judged on its own, and that no removal or semantic change is proposed.

## Acceptance

Document 14 and the review artifacts exist, render strictly, state the as-is reference, assess every listed option on all eight criteria with correctly labelled evidence, contain no unsupported token-saving claim, propose no removal or semantic change, release no target architecture, and state what context was withheld. The independent broad review verified the central claims against code and tests and found no remaining blocking defect; `make lint`, `make format-check` and `make docs-render` pass.

## Evidence labels

`[V]` verified by reading the cited file and lines; `[M]` measured by a command you ran (state the command class and the result); `[P]` demonstrated property (shown by a test or an executable check you ran); `[H]` reasoned hypothesis; `[X]` mere expectation; `[G]` evidence gap.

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
