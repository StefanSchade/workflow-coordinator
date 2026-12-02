# Broad review — WI-WFC-PHASE-MODEL-CHOICE-002

- Run: RUN-77f7c29f92b54835be8efd99d0c5e012
- Baseline: `1a9a1363d49d1d87d3d6d7d87f9c7965bd4c32e7` (commission commit)
- Current Hop: **H005 (renewed broad_review)** over
  `63e2f58d320debec657a897bf3d27e9019d812d7`
- Verdict: **accept** — the whole change from the baseline meets the task and
  its acceptance; no blocking finding remains. Route: `accept`.
- Earlier Hop of this phase: H002 returned `changes_required` for one blocking
  finding (F001); its record is kept below as history.

## H005 — renewed broad review of the whole change

Reviewed range `1a9a136..63e2f58`: 44 leaves, all inside the WorkItem scope
(checked leaf by leaf against the Commission's `scope` list, which is itself
inside the maintainer's unchanged ceiling). `.wfc/` is byte-identical to the
baseline — `git diff 1a9a136..63e2f58 -- .wfc` is empty — so the protected
Consumer Config and its scope ceiling were not touched.

This Hop re-derived the acceptance properties from the code rather than
re-reading H002's table. Everything in the "how" column below was executed or
traced in this Hop. Agent-side execution is exploratory validation only;
Coordinator-trusted evidence (`lint`, `format-check`, `task-check`,
`docs-render`) is executed separately, and `task-check` is `make test`, the
whole suite.

| Acceptance property | How it was checked here | Result |
| --- | --- | --- |
| Selection is phase-only | Read `resolve_execution` end to end: it receives phase names (`tuple(compiled.phase_roles)` or a mapping whose keys alone are read) and no branch consults a role; the only `WorkflowRole` reads in `frontdoor/config.py` build refusal text. Probe asserted that passing the phase→role *mapping* yields the identical digest as passing the phase tuple. The only remaining `.bindings`/`binding_for` call sites in `src` are `operator.py:503/1120/2231` and `model.py:205`, and `binding_for` ignores its `role` argument for a format-2 envelope (probed over both roles). | Pass |
| Distinct broad/focused models on **one** reviewer role | Probed at resolver level (`broad_review=broad-model`, `focused_review=focused-model` under the single `independent_reviewer` role) and executed end to end: `tests/integration/test_consumer_demo_kit.py::test_robust_phase_choices_match_preview_provider_argv_and_archived_evidence` drives `t2-farewell` through `wfc plan` and `wfc run` with a provider that *asserts* the per-phase `--model` and reasoning in its own argv, then checks the operator plan, the envelope digest, `audit.json` and the raw per-Hop evidence agree. | Pass |
| One explicit precedence model, no hidden role/phase interaction | Probed all four layers × three fields × four cumulative depths (48 resolutions), asserting both the winning value and the reported deciding layer: `config:default_execution` < `cli:--execution-default` < `config:phase_execution` < `cli:--execution-override`. Also asserted the direction that matters most: a committed `phase_execution` entry beats a Run-wide `--execution-default`. The code applies the layers by iterating the single declared `EXECUTION_PRECEDENCE` tuple, so the documented order and the behaviour cannot drift. Compare the baseline's `resolve_execution`, which merged role defaults *and* chose between a role-keyed and a phase-keyed envelope depending on whether `phase_execution` was present: that interaction is gone. | Pass |
| Fail-closed validation | Probed and reproduced by name: unknown phase, unreachable (declared-but-nonexecuting) phase, a role name in `--execution-override` and in `phase_execution` (the refusal says a role selects nothing and lists the executing phases), empty executing-phase list, incomplete effective binding (names all four places to fix it), mixed adapters, invalid adapter, empty `phase_execution` entry, and every malformed `--execution-override`/`--execution-default` spelling. | Pass |
| Refusal of old input | Probed on real text: `schema_version: 1` and `1.0` are refused as "the retired role-keyed execution format" with the migration; a format-2 config still keyed by role is refused naming the role keys; `schema_version: true` is refused as an unsupported format and deliberately earns *no* migration text. Measured on the repository's own committed `.wfc/config.yaml` by `tests/unit/test_self_development_consumer_config.py`. | Pass |
| Plan and run agree | `render_effective_execution_lines` is the single renderer, and it has exactly three callers: `render_commission_preview_lines` (used by `wfc plan` and `wfc request`) and `_authorize`, which prints it *before* `confirm`, so the human authorizes bindings they can read and not only a digest. `test_plan_and_run_agree_on_execution_flags_and_config` asserts the identical effective-binding line in both outputs, not merely equal digests. | Pass |
| Digest pinning | Probed: the digest is the SHA-256 of the pinned bytes, is independent of phase order, changes with any binding change, and the display-only `sources` map is absent from `text` so it cannot move the digest. Recomputed the digest documented in the tutorial (`sha256:f657467b1dde…`) from the code: it matches exactly. | Pass |
| Roles remain an authorization concept only | `personas` stay role-keyed (`frontdoor/request.py`), `verify_commission` still requires personas to match the program's roles, `profile.phases[*].role` still carries authorized actions, scope, review breadth and Finding authority, per-Hop evidence still records `workflow_role`, and the preview prints phase roles in a block labelled authorization-only. Nothing in execution resolution reads any of it. | Pass |
| Boundary, executable and identity unchanged | `boundary` is still one Run-wide value taken from the config and carried on the envelope only when not `direct` — identical to the baseline, line for line. The one-adapter rule, the cross-adapter executable refusal, `_verify_identities_unchanged`, the Commission-digest re-check at commit and the authorization ritual's double read are untouched. | Pass |
| Archived audit reading, and its limit | Probed `_build_governance_section`/`_build_hops_section` under three archive shapes: `role_bindings` only, `phase_bindings` only, and an old archive carrying both (the previous writer always emitted `role_bindings`). Each reports the keying it finds, invents neither, adds no limit line, and resolves each Hop's binding under that keying; with neither key the binding is `None`, never guessed. `tests/unit/test_archive_equivalence.py` (untouched) still archives real retained BP5/BP7 Runs whose plans are `role_bindings`-keyed and compares manifests byte for byte. | Pass |
| Provider-free end-to-end execution | Executed `tests/integration/test_beta_e2e_fake_provider.py` and `tests/integration/test_consumer_demo_kit.py` here: 38 tests, all passing, covering `init`/`plan`/`run`/`status`/`audit`/`report` with a scripted provider. | Pass |
| Recovery/lifecycle semantics unweakened | Re-read the five maintainer-authorized test modules' diffs: the only change to pre-existing cases is the override key (`worker` → `implement`) with the same effective binding; the removed cases are exactly the ones whose behaviour was removed (role-keyed config, unused-role-default tolerance, format-1 envelope preservation). Nothing was relaxed to pass. | Pass |
| Migration claims match code | See "F001, independently re-verified" below. | Pass |
| Skill budget claim | Re-measured with the test's own metric (whitespace-split words): 1811 + 1964 + 1909 + 1917 = **7601**, exactly the declared bound `6481 + 1071 + 49`. The allowance is the measured cost, with no slack, and is recorded as this WorkItem's own figure instead of inflating another Commission's budget. | Pass |

### F001, independently re-verified

F001 (documented compatibility limit contradicted by the code) is already
resolved in the Run ledger. This Hop re-verified the substance rather than
accepting the disposition:

- **Reproduction.** H002's unchanged gitignored probe
  `tmp/probe_legacy_resume.py`, which printed `classification: completed` /
  `continuation launch intent: True` at H002, now prints
  `refused_not_recoverable`, the full format-1 refusal text, and
  `continuation launch intent: False`.
- **Path audit from the code.** `frontdoor/lifecycle.py` has exactly two
  `subprocess.Popen` provider spawns (lines 903 and 1195), reached only
  through `_engine_argv` and `_continuation_engine_argv`, and *both* argv
  builders call `_pinned_configuration`. That makes the refusal structural: a
  future path that starts a provider has to go through one of those two
  builders. The five further call sites are pre-mutation diagnostics on the
  paths that would otherwise rewrite and roll back state (`_do_prelaunch` via
  `_envelope_adapter`, `_do_verify`, `_advance`'s re-entry guard ahead of
  `_do_commit`, `_attempt_mechanical_recovery`, `extend_budget_lifecycle`).
  The two sites that deliberately kept the digest-only `_pinned_envelope_text`
  — `_do_commit` and `_recovery_commission_identity_ok` — are identity checks,
  not launches.
- **Claims match.** The manual's `config-format-migration` section enumerates
  the covered commands, states the real operator consequence (a Run mid-flight
  at migration time is abandoned and salvaged with a successor) and states
  that the format number is checked in its own right rather than via the
  digest — correct, because a genuinely legacy checkout's recorded
  `envelope_digest` is the digest of its own legacy bytes. No remaining text
  under `docs/operator_manual`, `docs/developer_guide`, the skill or the demo
  kit asserts a limit the code does not hold; the documented `wfc plan` exit
  `2` / `wfc run` exit `22` and the `extend-budget` command name were checked
  against `EXIT_CODES` and `frontdoor/cli.py`.

### Simplicity and maintainability

Net simpler than the baseline, which is the right direction for this task: one
resolver, one precedence tuple, one envelope format produced, and the
role/phase merge plus the unused-role-default tolerance both gone. The three
costs are each justified and proportionate:

1. **`--execution-default` as a fourth layer.** Without it a `robust@v1` Run
   needs twelve `--execution-override` flags for one Run-wide model choice,
   and the task asks for directly usable `plan`/`run` inputs.
2. **The display-only `sources` map.** Derived, small, excluded from the
   digest, and the mechanism that satisfies "no silent default" — it is what
   makes a committed value visible as committed.
3. **`_pinned_configuration`'s seven call sites.** The materially simpler
   alternative — folding the format check into the shared
   `_pinned_envelope_text` accessor — would cover the same paths with one
   check, but it would convert the named refusal into a generic "identity
   changed" on the recovery path and change `_do_commit`'s failure class. Two
   choke points plus five named pre-mutation diagnostics, all enumerated in
   one docstring, is the better trade. A preference note, not a defect.

### Non-blocking observations

1. **Maintainer prerequisite, out of scope and correctly reported.** The
   repository's own `.wfc/config.yaml` is still format 1, so the Development
   candidate refuses it: a self-development Run on the candidate will not plan
   or launch until the maintainer migrates that file. The candidate could not
   touch it (withheld authority) and did not. The intended one-commit
   migration is kept reviewable in
   `tests/unit/test_self_development_consumer_config.py`, which also keeps the
   *real* committed file under test from both sides — one test proves only
   `schema_version`, `default_execution` and `phase_execution` differ, another
   proves every executing phase of `robust@v1` resolves to exactly the binding
   the committed role map gave that phase's role, so the migration is a
   re-expression and not a re-decision. The installed stable 0.1.0b2 Runtime
   is unaffected and was neither promoted nor installed.
2. **Stale role-keyed material outside scope.** `docs/backlog/FTR-WFC-CONSUMER-TUTORIALS.adoc`
   (258-260), `docs/backlog/FTR-WFC-LEVEL1-OPERATOR-GUIDANCE.adoc:620`,
   `docs/backlog/FTR-WFC-UNUSED-ROLE-DEFAULT-TOLERANCE.adoc` (whose feature no
   longer exists at all) and `docs/technical_model/ch04_target_and_alternatives/03_adr_closed_versioned_workflow_programs.adoc:449`
   (whose line citations into `frontdoor/config.py` have drifted) describe the
   retired model. None is in this WorkItem's scope.
   `docs/release_notes/release_notes.adoc:118` also describes role defaults
   and the removed tolerance, but it sits under `== 0.1.0b2 -- (released)`,
   where it is an accurate record of a released version; the next release's
   notes will need their own entry.
3. **Unread key in the demo kit.** `examples/consumer-demo/scenarios/*.json`
   still carry a `roles` key that `rehearse.py` no longer reads. Only
   `README.md` and `rehearse.py` are in scope there.
4. **Engine-level format-1 admission retained on purpose.**
   `operator.admit_parsed` still admits a role-keyed envelope for a
   hand-authored engine-level file and an archived Run; that is what keeps
   archived reports readable, and it is now the *only* place format 1 lives.
5. **A cosmetic edge in the refusal text.** `_pinned_configuration` also
   refuses a format-2 envelope whose `phase_bindings` map is empty (the parser
   accepts that shape), but the message then reads "role-keyed execution
   envelope (format 2)". Practically unreachable — `resolve_execution` never
   produces it and the pinned bytes are digest-verified — and the clause
   usefully guarantees `_envelope_adapter`'s `next(iter(...))` cannot raise.
   Worth one word if that code is touched again.
6. **Agent-local environment limits, pre-existing and unrelated.** In this
   sandbox the `bwrap` boundary suites, `tests/unit/test_claude_adapter_conformance.py`,
   `tests/architecture/test_offline_distribution.py` and
   `tests/architecture/test_bp1_identity.py` fail for environmental reasons in
   modules the candidate never touched. This Hop obtained the direct
   diagnostic H002 could not: `bwrap --ro-bind / / --dev /dev --unshare-all
   /bin/true` reports "No permissions to create new namespace", and the
   dispatch suite's own failure is "execution boundary failed before the
   provider started" — the same cause. The nested wheel build fails because no
   package index is reachable. None is a candidate defect, and no claim about
   the required suite is made from agent-side runs.

### Agent-side validation performed in this Hop

Not Coordinator-trusted evidence, reported as such. `ruff check .` clean;
`ruff format --check` on the repository's `format-check` file set reports all
five already formatted; `scripts/wfc_docs_render.py docs` rendered 683
documents strictly with no warning; all of `tests/unit` except
`test_claude_adapter_conformance.py` passed; `tests/architecture` passed
except the two environmental cases above; `tests/integration/test_beta_e2e_fake_provider.py`
and `tests/integration/test_consumer_demo_kit.py` passed. Every run used
`--wfc-partial`, because this environment lacks `WFC_TEST_INPUTS`. Two
reviewer probes were written under gitignored `tmp/` and are not product
tests: `tmp/h005_probe.py` (43 checks: phase-only selection, the precedence
matrix, fail-closed refusals, old-input refusal, digest pinning, shared
rendering) and `tmp/h005_probe2.py` (envelope-parsing edges and the audit
projection under either archived keying). One Bash command was refused by this
session's permission model (an inline `PYTHONPATH=` prefix); the same work was
done without it with no coverage lost. The implementation was not modified and
no Git mutation was performed.

---

## H002 — history (verdict at the time: changes_required)

- Candidate then under review: `253ce438bb7224c9854b342a58d84060b8f2b122` (H001)
- One blocking finding (F001, recorded as B1 below), no other blocking issue.
  H003 corrected it by making the stated limit true; H004 (focused) and this
  Hop verified the correction.

### What was checked at H002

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

### B1 (= F001) — the stated "a format-1-pinned checkout cannot be resumed" limit was false on the mechanical-recovery path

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
check is neither what accepts nor what refuses it — continued the Run and
completed it:

```
PROBE classification: completed
PROBE message: mechanically recovered (durable_artifact_anomaly); classified: completed
PROBE continuation launch intent: True
```

Throwaway reproduction, kept under gitignored `tmp/probe_legacy_resume.py`
(not a product test); it reuses the fixtures of
`tests/unit/test_mechanical_recovery_lifecycle.py` and the fake engine.

**Cause.** `_pinned_configuration` — the function that refuses a format-1
envelope — had exactly two call sites on the live path, `_do_prelaunch`
(via `_envelope_adapter`) and `_do_verify`. `resume_lifecycle` reaches
`_attempt_mechanical_recovery` *before* `_advance`, so for a classified Run
neither was re-entered; `_recovery_commission_identity_ok` and
`_continuation_engine_argv` used only `_pinned_envelope_text`, which checks the
digest and nothing else. The engine's `admit_parsed` still admits format 1, so
the continuation launch succeeded. The same gap applied to the recorded
budget-extension continuation, which shares `_do_continuation_launch`.

**Why it blocked.** The task requires the migration description to "state
actual limits", and acceptance requires migration and compatibility limits to be
explicit; the review mandate is to check that migration claims match code. A
stated limit that the code contradicts is a reproduced miss of that criterion,
independently of the fact that the contradiction happened to be in the permissive
direction. The product was also internally inconsistent: it refused a format-1
envelope at first launch on the grounds that reinterpreting it would silently
alter a human-authorized binding, then continued one on another path.

**Feasible remedies offered (either sufficient).** (1) Make the stated limit
true by routing the continuation path through `_pinned_configuration`, plus a
recovery-path test. (2) Keep the behaviour and correct the operator manual and
the four code comments to the actual limit. H003 chose remedy 1, the more
consistent end state.

### H002 non-blocking observations

They are carried forward, re-checked and restated in the H005 section above
(the maintainer's own format-1 `.wfc/config.yaml`, stale role-keyed material
outside scope, the unread `roles` key in the demo scenarios, the deliberate
engine-level format-1 admission, and the agent-local environment limits).
