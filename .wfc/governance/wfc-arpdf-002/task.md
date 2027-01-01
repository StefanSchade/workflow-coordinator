# AR-PDF: Narrow documentation tooling -- render AsciiDoc with PlantUML diagrams to PDF (`make technical-model-pdf`) and render the AR-1 draft as one reviewable PDF

This is a tightly scoped tooling work package of the maintainer-ordered initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION` (mandate of 2026-12-31). It changes no WFC runtime behaviour, no gate contract, no existing test and no existing document.

## Maintainer requirements that bind this package

* A `make technical-model-pdf` target renders the Technical Model (`docs/technical_model/`) to PDF with local PlantUML and embedded diagrams.
* The same tooling must be able to render the reviewable AR-1 draft (the package `docs/warm_storage/post-beta-planning/architecture-reconstruction/`, documents 01 to 12 and README) as one coherent PDF, with a target `make architecture-draft-pdf`.
* No new mandatory dependency of the runtime or the test suite: `plantuml`, `asciidoctor-pdf`, `java` and `dot` are optional local host tools (present at `/usr/bin`); the targets must fail with a clear message when a tool is missing and must never be a prerequisite of `check`, `test`, `lint`, `format-check` or `docs-render`.
* Generated PDFs and intermediate files go outside versioned sources (under `build/`, which is git-ignored); nothing generated is committed.
* `make docs-render` (strict per-file `asciidoctor`) must keep passing unchanged; PlantUML stays in plain `[source,plantuml]` listing blocks in the sources. The tooling therefore extracts those blocks from a copy, renders them to SVG or PNG with `plantuml`, and substitutes image references in the *build copy only*; it must not modify sources.
* Do not change `scripts/gates.yaml`, the `make test` / `make check` contracts, test selection, timeouts or any existing test. If an existing architecture test pins the Makefile targets or script lists so that the addition cannot pass without changing it, stop and use the default escalation; do not edit the test.

## What to produce (files exactly as scoped)

1. `scripts/wfc_model_pdf.py` -- a standard-library-only script: arguments select a source (technical model index or the AR-1 package README), an output path under `build/`, and a diagram directory; it discovers the tools with `shutil.which`, extracts `[source,plantuml]` blocks from a build copy, renders them, rewrites to image macros in the copy, assembles one master document (include-based, in the documented reading order of the source's index) and calls `asciidoctor-pdf`. Deterministic output names; non-zero exit and a one-line message for a missing tool or a failed diagram (name the file and block).
2. `Makefile` -- add the targets `technical-model-pdf` and `architecture-draft-pdf` (both `.PHONY`, both calling the script, neither a prerequisite of anything); add nothing else.
3. `tests/unit/test_wfc_model_pdf.py` -- a NEW test file: pure unit tests of the script's extraction, rewrite and master-assembly logic on small in-test fixtures, with tool discovery and subprocess calls injected or stubbed so the test never needs `plantuml`, `java` or `asciidoctor-pdf`; fast (well under a second). Keep it ruff-clean.
4. `docs/warm_storage/post-beta-planning/architecture-reconstruction/pdf-rendering.adoc` -- a short usage note: targets, tools, output locations, limits, and what was actually verified. Informative and non-authorizing.
5. `docs/warm_storage/post-beta-planning/architecture-reconstruction/arpdf-broad-review.adoc` and `docs/warm_storage/post-beta-planning/architecture-reconstruction/arpdf-focused-review.adoc` -- the review artifacts.

Verify the tooling for real in your view if the tools are available (run the two targets, check that a PDF exists under `build/` and that diagrams appear in it, for example by `pdftotext` or by the image count); report the result truthfully, including anything you could not run.

## Evidence labels

`[V]` verified by reading (`file:line`), `[M]` measured by a command you ran, `[H]` hypothesis, `[G]` evidence gap.

## How to work

Read `Makefile`, `scripts/wfc_docs_render.py`, `tests/unit/test_wfc_docs_render.py`, `tests/architecture/test_gate_coverage.py` and `.gitignore` first and follow the conventions of the existing scripts (typing, docstrings, ruff settings in `pyproject.toml`). One complete candidate per Hop; run `make lint`, `make format-check`, `make docs-render` and `python3 -m pytest -q tests/unit/test_wfc_model_pdf.py tests/architecture/test_gate_coverage.py` before you report.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

`scripts/wfc_model_pdf.py`, the two Makefile targets, the new unit test, the usage note and the review artifacts exist; the targets produce PDFs with embedded diagrams under `build/` from the Technical Model and from the AR-1 package when the host tools are present and fail clearly when not; no source is modified by rendering; nothing generated is versioned; no existing test, gate, timeout or document is changed; `make lint`, `make format-check`, `make docs-render` and the two named test files pass; the independent broad review verified the behaviour (including by running the targets) against the requirements above and found no blocking defect.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, change of any gate or test, change to `src/`, `tests/` or `scripts/`, widening of scope, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
