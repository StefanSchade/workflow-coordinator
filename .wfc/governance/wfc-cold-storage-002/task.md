# Cold Storage Retrieval -- exploration, architecture and implementation planning

Produce an independently reviewable architecture and implementation plan for **Cold Storage Retrieval**: taking large, rarely needed information stocks out of an agent's immediate context and providing them on demand, first as *repository-internal cold storage in a consumer repository* (older FTRs, closed planning and exploration documents, historical ADRs, review artifacts, older documentation). **Planning only: no product code, no tests, no change outside the scope below.** The result is documentation on the epic line `epic/cold-storage-retrieval`; its integration into `main`, any Runtime promotion, push, tag and release are not part of this Commission.

## Method rules

* Keep four categories apart everywhere and label them: **proven existing property** (cite file/section or code), **empirical observation** (say run/count; "operator-reported" where applicable), **assumption**, **new proposal**. No claim stronger than its source.
* Derive the architecture from use cases and constraints, not from an attractive generalisation. A generalisation must be justified by at least two concrete present needs or be explicitly deferred.
* Keep **context steering** (what the agent is shown or can easily find) apart from **enforced confidentiality** (what it cannot read). Enforced confidentiality is *not* a goal of this epic unless a use case demands it; if you propose any, say which boundary enforces it. Do not design a confidentiality architecture.
* Do not change the Git read authorization model silently; state every interaction with it explicitly.
* No public interface may be designed *from* the hypothetical future services in the outlook section; only state which choices keep them possible.
* Read the sources yourself (code and documents); do not rely on this task's summary where the source is available. Free file reads in the repository are all you need; do not run network calls or paid services.

## Part 1 -- Exploration dossier (`exploration-dossier.adoc`)

1. **Reconstruction of earlier concepts**: cold-storage / warm-storage structure of this repository (`docs/cold_storage/README.adoc`, the warm/cold documentation convention), context management and "context sculpting" (`docs/research/context_sculpting_and_knowledge_lifecycle.adoc`), Slice B of the controlled-development-execution line (view/filesystem restriction), project memory (`docs/project_memory.adoc`, `core/project_memory` conventions as far as present), the knowledge catalog pilot, cross-repository read access, and anything else you find by searching `docs/` for those terms. State for each what it solved, what it deliberately left open, and what is still valid.
2. **Distinguish and define** the separate concerns: context reduction, targeted retrieval, filesystem-view restriction, integrity (is what I read the version I think it is), confidentiality. Map each existing concept to them.
3. **Inventory of the implemented Git read sidecar** (read the code under `src/workflow_coordinator/` -- `git_read.py`, `git_read_server.py`, the adapter/launch integration, config key `git_read`, envelope pin, plan display, start verification, call-log archive -- and the planning package under `docs/warm_storage/post-beta-planning/git-read-mcp-sidecar/` incl. `live-qualification.adoc`, `consumer-qualification.adoc`): lifecycle, dispatch frame, socket/relay, MCP layer, provider registration, launch profiles per provider, start verification, config and envelope pinning, capability model and limits, call log and evidence, error behaviour, qualification results. Mark what is **Git-specific**, what is **reusable as-is**, what would need parameterisation. Give an effort and friction estimate of what the Git sidecar took (use the history chapters and run ledger; label estimates as such).
4. **Existing consumer reality**: how a consumer declares things today (`.wfc/config.yaml` keys, resources, `development_environment`), what the two present consumers' cold material looks like at the level you can read from this repository's own documentation (do not read other repositories).

## Part 2 -- Architecture options (`architecture-options.adoc`)

Compare at least these, plus sensible intermediate variants (for example: a read-only *file-tree view* restriction without MCP; an MCP sidecar that serves a declared directory subset by path with a simple deterministic index; a build-time generated, committed index plus plain file reads):

* **A** -- a second concrete WFC-owned MCP sidecar for cold storage, beside the Git sidecar, no shared code beyond what exists.
* **B** -- shared infrastructure for WFC-owned sidecars (extract the reusable lifecycle/relay/MCP/registration/pinning/log parts), with Git read and cold storage as the first two users.
* **C** -- a controlled architecture that also admits **external** MCP services (consumer-declared, with trust, credentials, provenance and availability handling).

Criteria, each rated with a reason: actual need now, implementation effort, maintainability, size of the public config surface, deterministic authorization, trust boundaries, provider independence (Claude and Codex), qualification effort, risk of speculative generalisation, and the impact on the already qualified Git sidecar (regression and re-qualification cost). Give a **reasoned recommendation**. Do not pre-decide to generalise; if B or C is not recommended now, say what trigger would justify it and how the recommended variant keeps it possible without paying for it now.

**Future outlook only (a clearly separated short section; no design):** literature retrieval over about 1,000 private EPUBs and an external embedding-based RAG service. Describe only: how it differs from repository-internal cold storage (data location, mutability, ranking is non-deterministic, provenance, credentials, availability), what a consumer declaration would have to say at the level of *kinds of fact* (not syntax), local versus separate-service trust boundaries, read-only, provenance and auditability needs, behaviour when the service is unavailable. No EPUB ingest, embeddings, vector database or RAG infrastructure; no interface designed from this service.

## Part 3 -- Architecture and design (`architecture-and-design.adoc`) of the recommended variant

* **Information organisation**: how a consumer declares and classifies cold material (kinds/collections, location, what is eligible, what is excluded), with a minimal declaration syntax proposal and its relation to existing config.
* **Retrieval capabilities**: list; metadata/title search; deterministic full-text search; read a document or a section; reference navigation. Decide per capability whether it is in the first feature scope, and why. Prefer deterministic behaviour; state the output caps and the per-provider result-size limit established by the Git sidecar probes.
* **Visibility and authorization**: the execution boundary (`direct` vs `bubblewrap`), which phases get the capability, interaction with the Git read sidecar (including: cold content remains readable through Git history and the Git read tools -- say plainly whether that is acceptable, and that it is context steering, not confidentiality), the relation to future trust profiles, and what the plan shows the operator. Distinguish what the Coordinator enforces from what only guides the agent.
* **Freshness and traceability**: binding to the Hop's base commit, whether an index is needed at all (and if so who builds it, when, and where it is stored), version identification of what was served, metadata recorded in Run evidence (call log).
* **Operations**: activation and config, limits, lifecycle, error behaviour, compatibility with existing envelopes (no change to pinned envelopes of existing Runs), behaviour when a consumer declares nothing, and what the Git sidecar and cold storage share or do not.

## Part 4 -- Epic implementation plan (`epic-implementation-plan.adoc`)

Proposed slices with order, scope, acceptance criteria, evidence/qualification per slice, expected complexity (small/medium/large, with reasoning), dependencies, a live-qualification plan consistent with how the Git sidecar was qualified, the **recommended first feature scope** and what is explicitly deferred, the effect on the Git sidecar per slice (ideally none), and the risks. Slices must be implementable by WFC Commissions under the existing process.

## Part 5 -- Maintainer decisions (`maintainer-decisions.adoc`) and the umbrella record

* `maintainer-decisions.adoc`: numbered decisions the maintainer must take (each with options, recommendation, consequence), separated from decisions already settled by evidence.
* A new umbrella record `docs/backlog/FTR-WFC-COLD-STORAGE-RETRIEVAL.adoc` (status: proposed, plan produced, awaiting acceptance; no implementation authorized) with scope, non-scope, acceptance criteria and links to the five artifacts, and entries in `docs/backlog/_open.adoc` and `docs/backlog/README.adoc` where comparable records are indexed. Do not edit other records except for one-line cross-links.

All five artifacts live under `docs/warm_storage/post-beta-planning/cold-storage-retrieval/` (AsciiDoc; use the repository's documentation conventions; they must pass `make docs-render`). Cross-link between them.

## Acceptance

The five artifacts and the umbrella record exist, satisfy Parts 1-5, keep the four evidence categories and the steering/confidentiality distinction explicit, compare at least A, B and C with the stated criteria and a justified recommendation, include the clearly separated outlook without design, and pass `make lint`, `make docs-render` and `make test`. The independent broad review accepts the plan as coherent: the architecture follows from the use cases, any generalisation is justified or deferred, steering and confidentiality are not conflated, the Git-sidecar integration is consistent, the complexity is proportionate, and later external services are enabled but not pre-empted.

## Withheld authority

No product code, test or configuration change; no change to `.wfc/`, `src/`, `tests/` or existing records beyond one-line cross-links and the index entries named above; no Git write command; no network access; no secrets; no push, tag, release or Runtime change.

## Default escalation

If a source named here does not exist, say so in the dossier and continue from what does. Stop and report only if the scope grant prevents writing one of the named artifacts.
