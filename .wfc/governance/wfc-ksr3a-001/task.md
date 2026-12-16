# Knowledge Service incubation package, part A: product, requirements, domain, architecture, ingestion and retrieval (maintainer commission of 2026-12-16, part 3)

Third Run of the maintainer's commission `docs/warm_storage/post-beta-planning/knowledge-service/inputs/maintainer-commission-2026-12-16.adoc` (read it first and completely; section 8 is your assignment, sections 3, 4, 6, 11 and 12 bind you). Runs 1 and 2 are merged: the concept package `docs/warm_storage/post-beta-planning/knowledge-service/` is revised (read its `revision-2026-12-16.adoc` first) and the WFC side is in `docs/warm_storage/post-beta-planning/generic-mcp-integration/`. The commission authorizes documentation only: no implementation, experiment, repository creation, migration or acquisition.

## What this Run builds

The first half of a **self-contained, transferable incubation package** in `docs/warm_storage/post-beta-planning/knowledge-service/incubation-handoff/`, which the maintainer will later copy into `knowledge-service/docs/incubation/` of a new repository. The receiving repository must be able to start product development without access to this repository or to the conversations that produced the concept. A second Run (part B) writes the other half and finalizes the entry README; you write the files below and a provisional `README.adoc` that part B replaces.

Files of this Run (numbered so that the package reads in order; part B continues the numbering):

1. `README.adoc` -- provisional entry: what the package is (a portable project seed, not a second permanently maintained source of truth), the reading order of the files that exist so far, the convention for evidence labels and decision status, a note that part B finalizes it.
2. `01-vision-scope-actors-scenarios.adoc` -- product vision, scope and non-goals, actors, usage scenarios.
3. `02-requirements.adoc` -- functional and quality requirements, with stable IDs and the decision or scenario each traces to.
4. `03-corpus-and-migration.adoc` -- corpus characteristics (technical literature, scientific papers, historical literature, privately digitized books), acquisition and migration assumptions, the non-destructive migration to the content-addressed library with preservation of paths, acquisition provenance, publisher information and bundle membership, and the conditions for ever retiring the legacy library.
5. `04-decisions-and-open-questions.adoc` -- the accepted decisions (the maintainer's KS-MD-1 to KS-MD-24 as the package states them, each with its effect), the distinction between explicit maintainer decisions and implementation choices that remain subject to qualification, and every remaining open question with a recommendation.
6. `05-domain-model.adoc` -- the domain model and domain invariants (work, edition, file; small typed core; declarative metadata profiles; collections, profiles and access policies as separate concerns; typed identifiers and trusted ingress).
7. `06-reference-architecture.adoc` -- the reference architecture and module boundaries: pragmatic modular monolith with independently deployable entry points for ingestion, retrieval and where useful the human web interface; ports and adapters; persistence and storage concepts (PostgreSQL behind ports, content-addressed canonical library, backup classes and the application-level prerequisites for consistent backup and restore); the lessons applied from the maintainer's other projects (explicit typed domain concepts, strict boundary validation, strict type checking, architecture tests).
8. `07-ingestion-and-retrieval.adoc` -- the ingestion architecture (EPUB first, early HTML, PDF text extraction for scientific literature; OCR as a future capability only) and the retrieval architecture (PostgreSQL full-text search as the lexical baseline, semantic and hybrid retrieval, the embedding port with local CPU-first embeddings or a separately deployed embedding service, versioned compatible embedding sets across ingestion and retrieval), including what is a decision and what must be qualified empirically.

## How to build it

Reuse, adapt and reorganize the revised concept package's AsciiDoc (the plan, requirements, domain model, reference architecture, architecture exploration, interfaces, qualification, estimates, experiments and the new companions) instead of recreating it: the incubation files are the portable, product-centred form of that material, with WFC self-development history and WFC-internal planning left out. Preserve the evidence discipline: every estimate, proposal or unverified technical claim keeps its label and is never promoted to fact. Keep the existing identifiers where they help traceability and add a short provenance line per file naming the source documents of the concept package it was derived from (as file names and section anchors of that package, not as links), so that part B can build the provenance manifest.

## Portability rules (acceptance-critical)

* No link may leave the `incubation-handoff/` directory. Every cross-reference is a relative link to another file of the package or to a heading anchor within it. Anything that is genuinely external (the WFC release, the shared integration contract's counterpart in the WFC repository, MCP specifications, PostgreSQL features) is named in a short "External references" section at the end of the file with a stable description and, where a public URL exists and you can verify its form, the URL as plain text; WFC's repository documentation is referred to by its release tag `v0.1.0b4`, never by a local path.
* Do not include proprietary source documents, secrets, private corpus contents, the maintainer's private library listing, WFC self-development history unrelated to the product, or run archives.
* Refer to people by role; no personal data. The hardware and deployment facts of the commission (Proxmox on NAS-03, Minisforum N5 with Ryzen 7 255, 64 GB DDR5, 4 TB NVMe for databases and 1 TB NVMe for system and virtual machines, NAS-02 for backup capacity) are product deployment facts and may be stated as such.
* The package is a project seed: say so, and say how its material can later be promoted into the new repository's own authoritative documentation and backlog (part B writes the promotion guide; you only mark the files "seed, promote into the product documentation").

## Rules for your Hops

* Change only the files named above (inside `incubation-handoff/`) and your review artifacts; do not edit the concept package, `inputs/`, the WFC package, the backlog, `src/`, `.wfc/` or `governance/`.
* Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. `make lint` and `make docs-render` stay green; every link target exists inside the package (add a link-check by search over your files before finishing).
* Proportionate size and no architecture expansion beyond what the commission and the decisions require.

## Acceptance

The eight files exist and cover every item listed for them; they are consistent with the maintainer's decisions KS-MD-1 to KS-MD-24 and with the revised concept package; no estimate, proposal or unverified claim is stated as fact; no link leaves the package; external dependencies are named explicitly; no private or WFC-internal material is included; nothing outside the scope changed; `make lint` and `make docs-render` pass. The independent review checks decision consistency, preservation of the evidence labels, portability (follow every link and search for paths into this repository), absence of unnecessary complexity, and that a reader without access to this repository could start from these files.

## Withheld authority

No change outside the scope; no implementation, experiment, repository creation, migration or acquisition; no source, workflow, script, skill or `.wfc/` change; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

Record an uncertainty as an open question with a recommendation in `04-decisions-and-open-questions.adoc`; stop only if the sources contradict each other so that the package cannot be consistent, and say precisely where.
