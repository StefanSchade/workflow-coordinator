# Raise the per-command evidence timeout cap from 900 s to 1500 s

The Coordinator bounds every evidence command by `COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS = 900` (`src/workflow_coordinator/model.py`), enforced at request parse, in the policy basis and in the evidence runner. The repository's own full test suite now takes about 15 minutes, so the cap no longer leaves headroom. The maintainer decided on 2026-12-17 to raise the **hard maximum to 1500 seconds**. The cap exists to bound hanging commands; it stays a hard, validated bound, only at the new value.

## Required change

* `COORDINATOR_HARD_MAX_EVIDENCE_TIMEOUT_SECONDS` becomes `1500`.
* The **default** per-command timeout stays `900` (`DEFAULT_EVIDENCE_TIMEOUT_SECONDS` in `src/workflow_coordinator/frontdoor/plan.py`). Where the `wfc plan`/`wfc run` help text (plan.py, near the `--evidence-timeout` option) currently says "at most {default}", it must state the real hard maximum (derived from the model constant, not a repeated literal) and the default separately.
* Every error text derived from the constant follows it automatically; tests that pin the text `1..900` change to `1..1500`, and a value of 1501 is refused while 1500 is accepted (add tests for both boundaries at request parse and in the policy basis if not already covered).
* Keep every other timeout (hop timeout, hook timeout, probe timeouts, proof harness) untouched.
* Update the documentation that states the cap, saying "at most 1500 seconds" and keeping 900 as the default where the text means the default: `docs/operator_manual/ch04_evidence/01_acceptance.adoc`, `docs/operator_manual/ch02_commissioning/02_authoring.adoc`, `docs/operator_manual/ch09_consumer_quickstart/01_quickstart.adoc`, `docs/technical_model/ch02_current_mechanics/03_reduction_git_evidence.adoc`, `docs/operator-notes.md`, the Agent Skill reference `src/workflow_coordinator/agent_skill/wfc/references/commission.md` (line about "at most 900 seconds"), and add one entry under the unreleased section of `docs/release_notes/release_notes.adoc`. `docs/semantic_model/ch01_current_semantics/04_evidence_and_verification.adoc` states the `task-check` *default* of 900 and stays unchanged.
* No existing test is weakened or deleted; no other behaviour changes. Do not change the contract versions or any Coordinator trust boundary other than this bound.

## Notes

The new cap takes effect only in an installed Runtime built from this change; the maintainer promotes Runtimes. Nothing here promotes, releases, tags or pushes.

## Acceptance

The change is made exactly as specified above, with its tests and documentation; the existing tests stay green; the independent review confirms that nothing else changed.

## Withheld authority

No change outside the Commission scope; no push, tag, release, publication, external setting, Runtime promotion or integration into main.

## Default escalation

Record an inconsistency in your handoff and continue; stop only if the change cannot be made as written.
