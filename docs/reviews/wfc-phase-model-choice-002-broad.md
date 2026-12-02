# Broad review — WI-WFC-PHASE-MODEL-CHOICE-002

- Run: RUN-77f7c29f92b54835be8efd99d0c5e012, Hop H002 (broad_review)
- Baseline: `1a9a1363d49d1d87d3d6d7d87f9c7965bd4c32e7` (commission commit)
- Candidate under review: `253ce438bb7224c9854b342a58d84060b8f2b122` (H001)
- Verdict: **changes_required** — one blocking finding (documented compatibility
  limit contradicted by the code, reproduced), no other blocking issue.

## What was checked, and how

The whole resulting change was tested against the clean baseline, not only the
last correction. Everything below is agent-side exploratory validation;
Coordinator-trusted evidence is executed separately.

| Check | Result |
| --- | --- |
| Selection is phase-only | Pass. `resolve_execution` receives phase names only; nothing in the resolution reads a role. The only `WorkflowRole` reads in `frontdoor/config.py` build diagnostic text. |
| Distinct broad/focused models on **one** reviewer role | Pass, end to end. `tests/integration/test_consumer_demo_kit.py::test_robust_phase_choices_match_preview_provider_argv_and_archived_evidence` drives `t2-farewell` through `wfc plan` and `wfc run` with a scripted provider and asserts the preview, the launched envelope, the per-Hop model/reasoning and the archived audit all agree for `broad_review=broad-model` / `focused_review=focused-model` under the same `independent_reviewer` role. Reproduced independently at unit level. |
| Four-layer precedence, field by field | Pass. Independently reproduced for every combination: `config:default_execution` < `cli:--execution-default` < `config:phase_execution` < `cli:--execution-override`, resolved per field, with the deciding layer reported per field. |
| Unknown / unreachable / role-named / incomplete phases, mixed adapters, invalid values | Pass, all fail closed and by name. A role given to `--execution-override` is refused as an unknown phase and the message says a role selects nothing and lists the executing phases. An empty phase list, a partial effective binding, a mixed-adapter result and a bad `adapter` are each refused. |
| Digest pinning | Pass. The envelope digest is stable across phase order, changes with any binding change, and the `sources` map is outside `text` so it cannot move the digest. `_pinned_envelope_text` still verifies the pinned bytes at prelaunch, verify, launch and resume. |
| Plan and run agree | Pass. `render_effective_execution_lines` is the single renderer shared by `wfc plan`, `wfc request` and the `wfc run` authorization ritual; `test_plan_and_run_agree_on_execution_flags_and_config` asserts the identical effective-binding text in both, not merely equal digests. |
| Roles remain authorization-only | Pass. Personas stay role-keyed, `phase_roles` still carries authority, per-Hop evidence still records `workflow_role`, `verify_commission` still requires personas to match the program's roles, and `binding_for` reads `role` only for a format-1 envelope. The preview prints phase roles in a separate block labelled authorization-only. |
| Archived audit reading | Pass. `_build_governance_section` and `_build_hops_section` report whichever keying the archived plan carries and invent neither; `tests/unit/test_archive_equivalence.py` (untouched, out of scope) still projects two real BP5/BP7 `role_bindings` plans. |
| Refusal of old input | Pass. `schema_version: 1`, a format-2 config still keyed by role, and a role name on `--execution-override` are each refused with actionable migration text. `schema_version: true` is refused as an unsupported format rather than mislabelled as format 1. |
| Provider-free end-to-end execution | Pass. `tests/integration/test_beta_e2e_fake_provider.py` (CLI `init`/`plan`/`run`/`status`/`audit`/`report`) and the demo-kit integration run pass with the scripted provider. |
| Recovery/lifecycle semantics unweakened | Pass. The five maintainer-authorized test modules changed only the override key (`worker` → `implement`) with the same effective binding; 114 tests pass. No test was deleted or weakened without an equivalent or stronger replacement — the 16 removed tests each covered removed behaviour (role-keyed config, ignored-role-default tolerance, format-1 envelope preservation). |
| Protected configuration | Pass. `.wfc/` is byte-identical to the baseline and its scope ceiling is unchanged. |
| Scope | Pass. All 42 changed leaves are inside the WorkItem scope. |
| Lint / format-check / docs-render | Pass agent-side (`ruff check .`; `ruff format --check` on the five named files; 683 documents rendered strictly). |
| Skill budget claim | Pass, measured: `references/setup.md` +48 words, `references/commission.md` +1, `SKILL.md` unchanged, total 7552 → 7601, exactly the declared allowance (6481 + 1071 + 49). The allowance is tight, not slack, and is recorded as this WorkItem's own figure rather than by raising another Commission's measured budget. |
| Tutorial digest claim | Pass, recomputed: the documented `sha256:f657467b1dde…` is the real digest of the format-2 envelope for `implement: claude_cli / your-model-here / medium`. |

Design and maintainability are sound. One precedence rule applies uniformly to
all four layers by iterating the single declared `EXECUTION_PRECEDENCE` tuple,
so the documented order and the code cannot drift. `--execution-default` is
justified rather than redundant: without it a `robust@v1` Run needs twelve
`--execution-override` flags, and the task asks for directly usable inputs. The
display-only `sources` map is the mechanism that keeps a committed default from
being silently in force, which the task requires; it is derived, small and
excluded from the digest. Honesty about what was and was not re-executed for the
tutorials is handled well (`tutorial-program-change-verified`).

## Blocking finding

### B1 — The stated "a format-1-pinned checkout cannot be resumed" limit is false on the mechanical-recovery path

**Claim.** `docs/operator_manual/ch03_running/01_preparation.adoc` states that
"`wfc run`/`wfc resume` refuse to launch a checkout pinned to one" and, under
*What is not preserved, deliberately*, that "an authorized checkout pinned to a
version-1 envelope cannot be resumed". The same claim is repeated in code
comments: `model.RunExecutionConfiguration` ("the Front Door refuses to launch
it"), `serialization.run_execution_configuration_from_yaml` ("the Front Door
refuses to launch a format-1 envelope"), the `frontdoor/config.py` module
docstring, and `lifecycle._pinned_configuration` ("re-authorizing is one `wfc
run` away").

**Reproduction.** `wfc resume` on an already-classified, mechanically
recoverable Run whose pinned envelope is role-keyed format 1 — with the
journal's recorded `envelope_digest` rebuilt to match those bytes, so the digest
check is neither what accepts nor what refuses it — continues the Run and
completes it:

```
PROBE classification: completed
PROBE message: mechanically recovered (durable_artifact_anomaly); classified: completed
PROBE continuation launch intent: True
```

Throwaway reproduction, kept under gitignored `tmp/probe_legacy_resume.py`
(not a product test); it reuses the fixtures of
`tests/unit/test_mechanical_recovery_lifecycle.py` and the fake engine.

**Cause.** `_pinned_configuration` — the function that refuses a format-1
envelope — has exactly two call sites on the live path, `_do_prelaunch`
(via `_envelope_adapter`) and `_do_verify`. `resume_lifecycle` reaches
`_attempt_mechanical_recovery` *before* `_advance`, so for a classified Run
neither is re-entered; `_recovery_commission_identity_ok` and
`_continuation_engine_argv` use only `_pinned_envelope_text`, which checks the
digest and nothing else. The engine's `admit_parsed` still admits format 1, so
the continuation launch succeeds. The same gap applies to the recorded
budget-extension continuation, which shares `_do_continuation_launch`.

**Why this blocks.** The task requires the migration description to "state
actual limits", and acceptance requires migration and compatibility limits to be
explicit; the review mandate is to check that migration claims match code. A
stated limit that the code contradicts is a reproduced miss of that criterion,
independently of the fact that the contradiction happens to be in the permissive
direction. The product is also internally inconsistent: it refuses a format-1
envelope at first launch on the grounds that reinterpreting it would silently
alter a human-authorized binding, then continues one on another path.

**Feasible remedies (either is sufficient; the Worker chooses).**

1. Make the stated limit true: route the continuation path through
   `_pinned_configuration` (one call, e.g. in `_recovery_commission_identity_ok`
   or `_continuation_engine_argv`). The refusal text and its `refused_drift`
   classification already exist; this needs a test on the recovery path.
2. Keep the behaviour and correct the claims to the actual limit: the first
   launch and the verify step refuse a format-1 envelope, while a Run already
   past prelaunch is continued on its own pinned, digest-verified envelope.
   No code change; correct the operator manual and the four code comments
   together so they do not drift apart again.

Remedy 1 is the more consistent end state; remedy 2 is cheaper and arguably
preserves a mid-flight legacy Run usefully. Nothing else about the finding
requires a change to the phase-only model, the precedence rule or any boundary.

## Non-blocking observations

1. **Maintainer prerequisite (out of scope, correctly reported).** The
   repository's own `.wfc/config.yaml` is still format 1, so the Development
   candidate refuses it; a self-development Run on the candidate will not plan or
   launch until the maintainer migrates it. The candidate did not touch `.wfc/`
   and could not: that authority is withheld. The intended one-commit migration
   is kept reviewable in `tests/unit/test_self_development_consumer_config.py`,
   and two tests tie it to the real committed file — one proving only
   `schema_version`, `default_execution` and `phase_execution` change, one
   proving every executing phase of `robust@v1` resolves to exactly the binding
   the committed role map gave that phase's role. The installed stable 0.1.0b2
   Runtime is unaffected.
2. **Stale role-keyed material outside scope.** `docs/backlog/FTR-WFC-CONSUMER-TUTORIALS.adoc`
   (lines 258-260), `docs/backlog/FTR-WFC-LEVEL1-OPERATOR-GUIDANCE.adoc:620`,
   `docs/backlog/FTR-WFC-UNUSED-ROLE-DEFAULT-TOLERANCE.adoc`,
   `docs/backlog/FTR-WFC-PHASE-EXECUTION-BINDINGS.adoc` and
   `docs/release_notes/release_notes.adoc` still describe role-keyed selection or
   the tolerance this change removes. None is in the WorkItem scope.
3. **Unread key in the demo kit.** `examples/consumer-demo/scenarios/*.json`
   still carry a `roles` key that `rehearse.py` no longer reads; only
   `README.md` and `rehearse.py` are in scope there.
4. **Engine-level format-1 admission is retained on purpose.**
   `operator.admit_parsed` still admits a role-keyed envelope for a
   hand-authored engine-level file and an archived Run. That is what lets B1's
   continuation succeed, and it is also what keeps archived reports readable;
   whichever remedy is chosen for B1, this admission branch itself need not
   change.
5. **Agent-local environment limits, pre-existing and unrelated.** In this
   sandbox 86 tests fail in modules the candidate never touched:
   `tests/integration/test_execution_boundary_bwrap.py` (40),
   `tests/unit/test_claude_adapter_conformance.py` (24),
   `tests/integration/test_execution_boundary_dispatch.py` (20) and
   `tests/integration/test_nested_claude_bwrap_qualification.py` (2). The
   dispatch failures surface as "execution boundary failed before the provider
   started", i.e. `bwrap` cannot construct a sandbox inside this sandbox. A
   direct `bwrap` probe could not be run: the command required an approval this
   session cannot answer. These are environmental, not candidate defects, and no
   claim of a passing required suite is made here.
