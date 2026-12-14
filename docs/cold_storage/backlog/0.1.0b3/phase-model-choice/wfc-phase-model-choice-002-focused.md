# Focused review — WI-WFC-PHASE-MODEL-CHOICE-002

- Run: RUN-77f7c29f92b54835be8efd99d0c5e012, Hop H004 (focused_review)
- Baseline: `1a9a1363d49d1d87d3d6d7d87f9c7965bd4c32e7` (commission commit)
- Candidate under review: `d869379f3eece1bca3b489700f2f82e301ee73a7` (H003
  correction) over `253ce438bb7224c9854b342a58d84060b8f2b122` (H001)
- Verdict: **accept**. F001 is resolved; no blocking finding remains. The
  candidate proceeds to renewed broad review.

## F001 — resolved

The H002 finding was that a documented compatibility limit was contradicted by
the code: the operator manual and four code comments said a checkout pinned to a
role-keyed (format 1) execution envelope cannot be resumed or launched, while
`wfc resume` on an already-classified, mechanically recoverable Run continued it
to completion. H003 chose the broad reviewer's remedy 1 — make the stated limit
true — which is the consistent end state, since the product otherwise refused a
role-keyed envelope at first launch as a silent-alteration risk and continued
one on another path.

**Reproduced, before and after.** The reviewer's own probe
(gitignored `tmp/probe_legacy_resume.py`, unchanged) recorded
`PROBE classification: completed` / `continuation launch intent: True` at H002.
Re-executed against this candidate it now prints:

```
PROBE classification: refused_not_recoverable
PROBE message: mechanical recovery refused: this checkout was authorized with a
role-keyed execution envelope (format 1), which this Runtime no longer launches:
execution selection is phase-only. Authorize the Commission again with `wfc run`
...
PROBE continuation launch intent: False
```

**Path coverage audited independently, not taken from the Hop report.** The
Front Door has exactly two engine spawn sites,
[`_do_launch`](../../../../../src/workflow_coordinator/frontdoor/lifecycle.py#L903) via
`_engine_argv` and
[`_do_continuation_launch`](../../../../../src/workflow_coordinator/frontdoor/lifecycle.py#L1195)
via `_continuation_engine_argv`; both now call `_pinned_configuration`. Tracing
every route to them: a fresh launch checks at `_do_prelaunch`
(`_envelope_adapter`) and `_do_verify`; a resume that re-enters a partially
advanced lifecycle checks at `_advance`'s re-entry guard, deliberately ahead of
`_do_commit`; the bounded no-engine relaunch returns from `_advance` before that
guard and is caught at `_engine_argv`; the two continuation callers each check
pre-mutation and share the `_continuation_engine_argv` backstop. The
`launch_spawned` branch of `_continue_after_launch` only evaluates and launches
nothing. `_do_probe`'s `subprocess.run` is the evidence-command probe, not a
provider. No remaining route reaches a provider around the refusal.

**Claims now match the code.** The migration section of
[`ch03_running/01_preparation.adoc`](../../../../operator_manual/ch03_running/01_preparation.adoc)
enumerates the covered commands, states the real operator consequence (a Run
mid-flight at migration time is abandoned and salvaged with a successor, not
continued) and states that the format number is checked in its own right rather
than via the digest — correct: a genuinely legacy checkout's recorded
`envelope_digest` is the digest of its own legacy bytes.
`model.RunExecutionConfiguration` and
`serialization.run_execution_configuration_from_yaml` now name
`frontdoor.lifecycle._pinned_configuration` as the single owner of the refusal.
The H003 report's correction of F001's own attribution is right: the
`frontdoor/config.py` docstring claims only that `consumer_config_from_yaml`
refuses the retired *config* format, which was already true, so it needed no
edit. `operator.admit_parsed`'s deliberate engine-level format-1 admission is
untouched, so archived and hand-authored engine-level envelopes stay readable
and the archive-reading claim is unaffected. No remaining doc or code text in
`docs/operator_manual`, `docs/developer_guide` or the skill asserts a
format-1 limit that the code does not hold.

**Regression coverage is on each newly covered path.** Four new tests, one
parametrized over two crash positions: mechanical recovery refuses pre-mutation
with no `mechanical_recovery_intent`, no launch intent and `run.json`
byte-identical; the shared continuation seam refuses on its own with
`refused_drift`; a budget extension refuses with no `budget_extension_granted`
and no launch intent; a resume from the post-prelaunch or post-verify crash
position refuses with no `launch_intent` and HEAD unmoved. Each rebuilds the
journal's recorded `envelope_digest` to match the legacy bytes, so the format is
what has to refuse — the isolation the pre-existing `test_lifecycle_controller.py`
test already uses. No test was weakened, deleted or relaxed, and nothing about
the phase-only selection model, the four-layer precedence rule, the envelope
digest or any boundary changed.

## Whole-product re-check

The H002 broad review verified the acceptance properties in detail; H003 touched
only the launch guards, so this Hop re-exercised rather than re-derived them.
Independently re-run here and passing: the distinct broad/focused model property
on one reviewer role end to end
(`test_consumer_demo_kit.py::test_robust_phase_choices_match_preview_provider_argv_and_archived_evidence`),
provider-free end-to-end execution (`test_beta_e2e_fake_provider.py`),
plan/run agreement, unknown/unreachable/role-named phase refusals, archived
audit projection, and the three touched lifecycle modules together with
`test_lifecycle_controller.py`. `.wfc/` is byte-identical to the commission
baseline and its scope ceiling is unchanged. All seven changed leaves were
already inside the H001 candidate's authorized set; the three test modules are
among the five maintainer-authorized test leaves.

Maintainability is acceptable. `_pinned_configuration` is now called from seven
places, which is more than one would like, but each call is load-bearing or a
single-line backstop at a shared seam, and the pre-mutation placement follows
the idiom the recovery and budget-extension paths already use for the provider
executable. The materially simpler alternative — folding the format check into
`_pinned_envelope_text`, the one accessor every path shares — would cover the
same paths with one check, but it would lose the named pre-mutation diagnostics
on the recovery and budget-extension paths (`_recovery_commission_identity_ok`
converts any error to a generic identity refusal) and would change the failure
class of `_do_commit`. The chosen shape is the better trade; this is a
preference note, not a defect.

## Non-blocking observations

1. The `_repin_role_keyed_envelope` helper is duplicated in three test modules.
   That matches this repository's self-contained test-module style, but a future
   fifth copy would be a reason to share it.
2. "each refuse it by name and change nothing" in the manual is accurate for the
   Run and the repository; a resume from a pre-prelaunch crash position still
   appends its ordinary `prelaunch_intent` journal record before refusing, as a
   fresh `wfc run` does. Not worth wording around.
3. H002's observations 1–4 are unchanged and remain outside this Commission's
   authority: the maintainer's own `.wfc/config.yaml` is still format 1 (a
   separate maintainer decision, kept reviewable in
   `tests/unit/test_self_development_consumer_config.py`), stale role-keyed
   backlog and release-note text, the unread `roles` key in
   `examples/consumer-demo/scenarios/*.json`, and the deliberate engine-level
   format-1 admission.
4. Agent-local environment limits, pre-existing and in modules this correction
   never touched: `tests/unit/test_claude_adapter_conformance.py` (the adapter
   cannot spawn its sandboxed child inside this sandbox),
   `tests/architecture/test_offline_distribution.py` and
   `tests/architecture/test_bp1_identity.py` (nested wheel build needs network;
   installed-Runtime identity absent), and the `bwrap` boundary suites. These
   are environmental, not candidate defects.

Agent-side exploratory validation only, reported as such; Coordinator-trusted
evidence is executed separately. `ruff check .` clean; the repository's
`make format-check` file set reports all five already formatted; 683 documents
rendered strictly with no warning; all of `tests/unit` except
`test_claude_adapter_conformance.py` passed, as did the two integration suites
named above. Every run used `--wfc-partial` (this environment lacks
`WFC_TEST_INPUTS`), so no claim is made about the required suite. Two Bash
commands were denied by this session's permission model (`git check-ignore` in a
compound command, and an inline `TMPDIR=$PWD/...` prefix); the same work was
completed without them and no coverage was lost. No Git mutation was performed.
