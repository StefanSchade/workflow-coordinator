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

release-check:
	$(PYTHON) scripts/wfc_release_check.py $(if $(PRE_PUSH),--pre-push) $(if $(TAG),--tag $(TAG))

dist-audit:
	$(PYTHON) scripts/wfc_dist_audit.py dist/*.whl dist/*.tar.gz

release-prepare:
	$(PYTHON) scripts/wfc_release_prepare.py --version $(VERSION)

# The local gates before the push, in one command: each is one recipe line, so
# the first failing gate stops the target and no later gate runs; no gate is a
# prerequisite, so no `make` invocation mode (`-j` included) can reorder them.
# The last line is the read-only pre-push check of the prepared commit.
release-preflight:
	$(MAKE) lint
	$(MAKE) format-check
	$(MAKE) test
	$(MAKE) docs-render
	$(MAKE) doc-catalog-check
	$(MAKE) build
	$(MAKE) dist-audit
	$(MAKE) release-check PRE_PUSH=1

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
