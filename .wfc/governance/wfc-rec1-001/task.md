# Reconcile stale statements in the Functional Model, architecture.md and the Semantic Model

Planning package `docs/warm_storage/post-beta-planning/functional-model-evolution/` (README, `01-documentation-landscape-as-is.adoc` section "currency", and the README section "Changes this package found necessary outside its scope") found statements that no longer match the product. This Commission removes those factual errors *before* any structural work. It restructures nothing, changes no identifier (`GOAL-WFC-*`, `UC-*`), adds no new concept and takes no side in the model-evolution question.

## What to reconcile
1. *Programs.* The Functional Model's present-capability text names `simple@v1`, `direct@v1`, `robust@v1`; the compiler branches on `simple@v1`, `robust@v1`, `robust@v2`; `direct@v1` is unsupported per the architecture decision of 2026-11-21 (AD-2); `robust@v2` shipped with 0.1.0b3. Verify each claim in `src/` (the program compiler and `governance/workflow-programs/`), the ADR and the release notes; do not trust this list.
2. *Evidence profiles.* The evidence-profile mechanism was removed on 2026-11-27 but is still described in two Functional Model sections, in `docs/architecture.md` (approx. lines 37-56, "evidence-profile slots") and in the Semantic Model. Verify against the code and the release notes, then correct.
3. *Semantic Model program files.* `workflow_execution_semantics.adoc` (approx. lines 63-66) names `governance/workflow-programs/*/v1.yaml` as "the programs" although ADR AD-3 and the current layout differ; verify and correct.
4. *Other occurrences.* The package's line lists are *evidence for the scope, not the scope*: repeat the search yourself across `docs/functional_model/`, `docs/architecture.md` and `docs/semantic_model/` (program names, `direct@v1`, `robust@v1` as the only robust program, "evidence profile", "profile slot", and the `As-of::` line of the workflow-program use cases whose standing is mixed) and correct every occurrence of the same two error classes. Report the search terms used and the hits left unchanged with the reason.
5. *Navigation.* `docs/warm_storage/README.adoc`: add the 13 missing package rows of `post-beta-planning/` (one row per package, following the table's own convention; the full list is in document 01 of the planning package; verify against the directory).

## How to correct
* Replace a wrong present-tense statement with the verified fact and its source (file path or decision identifier); keep the document's voice and density. Where a statement is historical and correct as history, keep it and mark it as history with its date instead of deleting it.
* Where you cannot verify a claim, leave the text and record it in the handoff; never guess.
* Do not edit anything under `docs/cold_storage/`. Keep every existing heading anchor and identifier; add none.
* No "as of version X" decoration beyond what the document already uses.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. Trusted evidence is what the Coordinator runs.

## Pre-scan before any edit (mandatory)
Before editing, find every test, document and skill text that pins or reproduces anything you change (search exact strings in `tests/`, `docs/`, `src/workflow_coordinator/agent_skill/`, `examples/`). If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file.

## Acceptance

Every verified instance of the two error classes inside the three document sets is corrected with its source; the repeated search and its unchanged hits are reported; the 13 navigation rows exist; no identifier or anchor was changed or removed; `make docs-render` and lint pass.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
