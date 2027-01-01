PYTHON ?= python3
SHEETS_RUN ?= sheets-run
DOCS_ROOT ?= docs

MEMORY_WORKBOOK := $(PYTHON) scripts/memory_workbook.py --sheets-run $(SHEETS_RUN)

.PHONY: test lint format-check check build snapshot snapshot-multi coverage coverage-html
.PHONY: memory-setup memory-export memory-import memory-roundtrip-check
.PHONY: docs-render check-docs

test:
	$(PYTHON) -m pytest -q

coverage:
	@mkdir -p build
	COVERAGE_FILE=build/.coverage $(PYTHON) -m pytest --cov=workflow_coordinator --cov-report=term-missing

coverage-html:
	@mkdir -p build
	COVERAGE_FILE=build/.coverage $(PYTHON) -m pytest --cov=workflow_coordinator --cov-report=html:build/htmlcov

lint:
	$(PYTHON) -m ruff check .

format-check:
	$(PYTHON) -m ruff format --check scripts/memory_workbook.py scripts/wfc_snapshot.py \
		tests/unit/test_memory_workbook.py tests/unit/test_wfc_snapshot.py \
		tests/architecture/test_package_boundaries.py

check: lint format-check test

# `check` stays independent of the documentation toolchain: adding asciidoctor
# as a prerequisite would make every Commission's baseline probe depend on
# Ruby. docs-render is the separate, opt-in gate; check-docs aggregates both
# so a documentation Commission can still name one evidence command.
docs-render:
	$(PYTHON) scripts/wfc_docs_render.py $(DOCS_ROOT)

check-docs: check docs-render

build:
	$(PYTHON) -m build

snapshot: snapshot-multi

snapshot-multi:
	$(PYTHON) scripts/wfc_snapshot.py

# Project Memory spreadsheet round trip.
#
# Two persistent representations, Git as the review boundary:
#
#   project_memory/canonical/*.json   authoritative Project Memory
#   project_memory.ods                an alternate editable representation
#
#   memory-export           canonical JSON -> workbook.
#   memory-import           edited workbook -> validated temporary JSON ->
#                           canonical JSON, as ordinary working-tree changes.
#                           Review them with `git diff`; accept with a commit,
#                           reject with `git restore`.
#   memory-roundtrip-check  transformation invariant -- canonical JSON -> ODS ->
#                           JSON must reproduce canonical exactly, without
#                           writing canonical or the maintainer's workbook.
#
# No target is a prerequisite of another and each is one self-contained process,
# so no `make` invocation mode -- `-j` included -- can act on stale output.

memory-setup:
	$(PYTHON) -m pip install -r requirements/spreadsheet-handling.txt

memory-export:
	$(MEMORY_WORKBOOK) export

memory-import:
	$(MEMORY_WORKBOOK) import

memory-roundtrip-check:
	$(MEMORY_WORKBOOK) roundtrip-check

.PHONY: doc-catalog doc-catalog-check

doc-catalog:
	$(PYTHON) scripts/wfc_doc_catalog.py generate

doc-catalog-check:
	$(PYTHON) scripts/wfc_doc_catalog.py check

.PHONY: release-check dist-audit release-prepare release-preflight
.PHONY: release-q1-probe release-state

release-check:
	$(PYTHON) scripts/wfc_release_check.py $(if $(PRE_PUSH),--pre-push) $(if $(TAG),--tag $(TAG))

dist-audit:
	$(PYTHON) scripts/wfc_dist_audit.py dist/*.whl dist/*.tar.gz

release-prepare:
	$(PYTHON) scripts/wfc_release_prepare.py --version $(VERSION)

# The local gates before the push, in one command: each is one recipe line, so
# the first failing gate stops the target and no later gate runs; no gate is a
# prerequisite, so no `make` invocation mode (`-j` included) can reorder them.
# The pre-push check of the prepared commit is read-only; the Q1 probe runs
# last, after every deterministic local gate, because it is the only line that
# calls a provider: a stale provider binding then halts before the tag, while
# nothing is spent (state S02, halt H-03).
release-preflight:
	$(MAKE) lint
	$(MAKE) format-check
	$(MAKE) test
	$(MAKE) docs-render
	$(MAKE) doc-catalog
	$(MAKE) doc-catalog-check
	$(MAKE) build
	$(MAKE) dist-audit
	$(MAKE) release-check PRE_PUSH=1
	$(MAKE) release-q1-probe

# The Q1 prerequisites, read-only and before the tag: the provider CLIs of the
# committed Q1 profile, one minimal call per profile model, the absence of a
# Git clean or process filter and the Codex session prerequisites. It creates
# nothing and never starts a Run. `WFC=<path to a wfc executable>` also reads
# that build's identity. `RELEASE_STATUS_TOKEN_FILE=<path>` also checks the
# ES-7 token file the maintainer named and, read-only, the external G7
# prerequisites on GitHub (ch04, `credential-preflight`);
# `RELEASE_STATUS_ACCOUNT=<login>` compares the token with the release order's
# account and `RELEASE_SETTINGS_CONFIRMED=1` states that the order carries the
# settings sentence for what cannot be read. Only the path is ever passed.
release-q1-probe:
	$(PYTHON) scripts/wfc_release_q1.py probe $(if $(WFC),--wfc $(WFC)) \
		$(if $(RELEASE_STATUS_TOKEN_FILE),--token-file $(RELEASE_STATUS_TOKEN_FILE)) \
		$(if $(RELEASE_STATUS_ACCOUNT),--status-account $(RELEASE_STATUS_ACCOUNT)) \
		$(if $(RELEASE_SETTINGS_CONFIRMED),--settings-confirmed)

# The read-only release-state inspector: `make release-state VERSION=0.1.0bN`
# names the state, the next action and its owner, and every halt it can see.
# `RELEASE_STATE_COMMAND=` selects another read-only subcommand (`next`,
# `wait`, `notice`) and `RELEASE_STATE_ARGS=` passes that subcommand's own
# options, for example the release evidence repository or the Q1 manifest:
#   make release-state VERSION=0.1.0bN RELEASE_STATE_COMMAND=wait \
#        RELEASE_STATE_ARGS="--until staged"
# Both names are release-specific on purpose: `make` takes every environment
# variable as a variable, so a short name such as STATE_ARGS could change the
# command from the environment unnoticed.
# It writes nothing: no file, no Git object, no ref, no remote, no setting.
RELEASE_STATE_COMMAND ?= inspect

release-state:
	$(PYTHON) scripts/wfc_release_state.py $(RELEASE_STATE_COMMAND) --version $(VERSION) $(RELEASE_STATE_ARGS)

# Standalone presentations (docs/presentations): documentation tooling that needs Ruby
# (asciidoctor and the pinned asciidoctor-revealjs). No other target depends on any of
# these, so `check`, `docs-render` and the product build stay independent of it.
# See docs/presentations/README.adoc.

PRESENTATIONS_OUT ?= build/presentations
PORT ?= 8000
PRESENTATIONS := $(PYTHON) scripts/wfc_presentations.py

.PHONY: presentations presentations-check presentations-clean serve watch dev

presentations:
	$(PRESENTATIONS) build --out $(PRESENTATIONS_OUT)

presentations-check:
	$(PRESENTATIONS) check

serve: presentations
	$(PRESENTATIONS) serve --out $(PRESENTATIONS_OUT) --port $(PORT)

watch:
	$(PRESENTATIONS) watch --out $(PRESENTATIONS_OUT)

dev:
	$(PRESENTATIONS) dev --out $(PRESENTATIONS_OUT) --port $(PORT)

presentations-clean:
	$(PRESENTATIONS) clean --out $(PRESENTATIONS_OUT)

# PDF renderings with PlantUML diagrams: documentation tooling that needs the optional
# host tools asciidoctor-pdf, plantuml, java and dot. No other target depends on these,
# so `check`, `test`, `lint`, `format-check` and `docs-render` stay independent of them.
# Sources are copied to build/pdf/ and never modified; all output stays under build/.
# See docs/warm_storage/post-beta-planning/architecture-reconstruction/pdf-rendering.adoc.

MODEL_PDF_OUT ?= build/pdf
MODEL_PDF := $(PYTHON) scripts/wfc_model_pdf.py

.PHONY: technical-model-pdf architecture-draft-pdf

technical-model-pdf:
	$(MODEL_PDF) docs/technical_model/workflow_program_architecture.adoc \
		--output $(MODEL_PDF_OUT)/technical-model.pdf \
		--diagrams $(MODEL_PDF_OUT)/technical-model-diagrams

architecture-draft-pdf:
	$(MODEL_PDF) docs/warm_storage/post-beta-planning/architecture-reconstruction/README.adoc \
		--output $(MODEL_PDF_OUT)/architecture-draft.pdf \
		--diagrams $(MODEL_PDF_OUT)/architecture-draft-diagrams
