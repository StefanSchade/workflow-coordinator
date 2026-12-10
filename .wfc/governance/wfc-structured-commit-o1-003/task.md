# Structured commit messages, O1: advance the Agent Operating Contract to v7

**Corrections of the first attempt (read first).** The first attempt of this Commission was stopped for two mechanical reasons: (1) its commit subject omitted the Work Item/Hop identity as this task asked, but **this Run still executes under the previous Runtime, which requires both identities as tokens in your commit subject**. So for *your own commits in this Run* write the legacy shape, for example `docs(backlog): WI-STRUCTURED-COMMIT-O1-003 H001 advance the contract to v7`; the new code accepts this shape unchanged, and wherever this task says that agents omit the identity, it describes the contract v7 text you write, not your own commits now. (2) Creating a new file in `src/workflow_coordinator/resources/` with the file tool made the provider write Git-ignored state there. **In `src/workflow_coordinator/resources/` use only the shell, never the file tool:** `cp agent_operating_contract_v6.txt agent_operating_contract_v7.txt`, edit the copy with shell tools (`sed`, `python3 -B` writing to the file with `PYTHONDONTWRITEBYTECODE=1`), and remove v6 with `rm` once v7 replaces it (the architecture tests pin exactly one contract file `agent_operating_contract_v*.txt`; v6 stays *readable as history* through the archives and fixtures that record version 6, not as a shipped resource -- verify this against the code and tests, and keep the historical records readable). Create no other new file except the two named review artifacts.


The structured-commit-message design is implemented and independently accepted on this line (see `docs/backlog/FTR-WFC-STRUCTURED-COMMIT-MESSAGES.adoc` and `docs/warm_storage/post-beta-planning/structured-commit-broad-review.adoc`, read both completely). The maintainer decided **option B** of observation O1: the Agent Operating Contract advances from v6 to **v7**, so that responsibility for identity and process information in commit messages lies with the Coordinator in the agent contract too. **The agent supplies only the semantic part of the subject** (`type(scope): description`); the Coordinator appends the identity suffix and writes the trailers. This small Commission does exactly the following.

## 1. The contract v7

Create `agent_operating_contract_v7.txt` in `src/workflow_coordinator/resources/` by the shell procedure stated above, with the v6 text unchanged except for the commit-subject rule: the agent must supply a Conventional-Commit-compatible one-line semantic subject without Work Item or Hop identity (the Coordinator adds the suffix `[WORK_ITEM/HOP]` and the trailers), and must never write trailers or multiple lines. Find every place the v6 file is named, loaded, hashed or asserted (start from `prompt.py`, `implementation_identity.py`, `frontdoor/verify.py`, `proof_harness.py`, `scripts/wfc_dist_audit.py`, the tests that pin it such as `test_a3_operating_contract.py`, `test_archive_equivalence.py`, `tests/architecture/test_offline_distribution.py`, and the Developer Guide release chapter `docs/developer_guide/ch04_release_management.adoc`, plus the technical model chapters that cite it) and move the *active* contract to v7. Decide from the code whether v6 must remain shipped or readable (historical archives, fixtures, replays that record version 6 must still read and verify); keep the backward compatibility already implemented: **legacy-shaped agent subjects that carry both identities remain valid and unchanged.** Update the contract identity hash/digest expectations exactly as the existing mechanics require; never weaken a digest or identity test.

## 2. Documentation tools (O3)

Check the existing documentation tools against the suffix form: `scripts/wfc_doc_catalog.py` (form classification of subjects, currently `split` or `workitem_only`) and anything else that parses Hop-commit subjects or message trailers. Establish whether the suffix form needs a dedicated, compatible handling; if so, implement the smallest compatible change and test it; if not, state precisely why in the FTR. Existing catalog output for existing history must not change.

## 3. Small items

* O4: fix the cosmetic `commit ={...}` spacing in `tests/unit/test_structured_commit_messages.py` (only that).
* O2: document, in the FTR and the Operator Manual place that already describes the admission of the subject, that refusing tabs and other control characters in a subject is an **intended** change of the structured-commit-message work.

## 4. FTR verification and close

In `FTR-WFC-STRUCTURED-COMMIT-MESSAGES.adoc`: record the maintainer's O1 decision (option B, contract v7), and add a section *Verification against the original FTR* that goes through every original goal and acceptance criterion of the FTR (the maintainer requirement text, the questions for exploration, the proposed acceptance) and states for each: fulfilled, with the evidence (code, test, document), or deliberately not implemented, with the reason. Known candidates for "not implemented": the multiline body (FTR-WFC-COMMIT-INTENT-BODY, kept separate), a modelled epic identity (no domain-model field was added), an applied-route trailer (does not exist at commit time by design), code that creates operator/integration commits (documentation only by design), `WFC-Commit-Kind` on commits that cannot carry it. Verify these against the code, do not copy them. Set the status to *implemented, accepted by the maintainer in principle; integration pending* (the maintainer integrates; do not write that it is integrated). Keep the `_open.adoc` card in step.

## 5. Operational friction (record only)

Add to the FTR one short section *Operational friction observed* listing facts only, no remedy and no new work: (a) a robust@v1 broad reviewer returned `changes_required` without the required CommitIntent for its durable artifact, so the review and its findings were lost and the Run was stopped (`mechanical_preemption: required durable artifact has no CommitIntent`); (b) a launch under `nohup` makes the baseline probe fail on `test_engine_sigint_during_observe_ends_the_evidence_group` and spends the checkout identity; (c) the agent-written ignored state class (`.claude/.cc-writes`, `__pycache__`) seen in earlier Runs. Do not open backlog items for them and do not change code for them.

## Non-scope (hard)

No change of commit authority, the Hop lifecycle, the order of trusted commit, Evidence and routing, the Execution Boundary, the `CommitIntent` schema or recovery; no history rewrite; no body implementation; no new implementation strand for the friction items; no integration to main, Runtime promotion, push, tag or release.

## Working rules (mechanical; earlier Runs were stopped by them)

* Leave no untracked or ignored file anywhere in the repository (no `.claude`, `.cc-writes`, `__pycache__`, `.pytest_cache`, caches). Create new files only in directories that already contain tracked files.
* **Never run Python (`python`, `python3`, `pytest`, `ruff`, or anything importing repository code) from a Bash command in a way that could write into the repository.** If you must, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B` and `-p no:cacheprovider`. Prefer careful reading; the Coordinator's gates (`lint`, `docs-render`, `task-check` = `make test`) run the real suite.
* Commit only through the CommitIntent mechanism; do not run Git write commands.
* **Review rule:** every review Hop must write its durable review artifact (the path the Commission names) and report it in `commit_intent` (`paths` = the artifact path, a Conventional-Commit `subject`) whatever the verdict, including `changes_required`; a review without that commit intent is lost and stops the Run. The subject has no Work Item/Hop identity part (the Coordinator adds it; legacy-shaped subjects are still accepted).

## Acceptance

- Contract v7 is the active agent contract with the commit-subject rule stated; the v6 compatibility decision is implemented and tested; identity/digest, audit, release and documentation artifacts that depend on the contract are consistent; O3 is resolved or reasoned; O4 and O2 are done; the FTR carries the maintainer decision, the verification section and the friction facts; `lint`, `docs-render` and `task-check` pass; the independent review accepts without open findings.

## Withheld authority

No change of commit authority, lifecycle, order of commit/Evidence/routing, schema or recovery; no history rewrite; no main integration, Runtime promotion, push, tag or release.

## Default escalation

Stop on a genuinely necessary substantial decision (state the options), on out-of-scope work (file, reason, intended change), or on a contradiction between sources that cannot be resolved by stating the facts as observed.
