# Re-drive of a Run left unstarted after `wfc extend-budget` (BUG-WFC-EXTEND-BUDGET-CONTINUATION-PREFLIGHT-GAP, narrow variant)

## Problem
`wfc extend-budget` grants the extension and spawns the continuation engine before any engine-side preflight can run. If the engine then refuses before it starts (for example because `WFC_BOUNDARY_AUTHENTICATION_PATH` is unset), the Run stays `ready` with the grant recorded, no dispatch marker and no charged Hop, is classified `interrupted`, `wfc extend-budget` refuses it, and `wfc resume` does not act. The analysis (call path, corrections to the record, rejected alternatives) is reproduced below. Read the backlog record `docs/backlog/BUG-WFC-EXTEND-BUDGET-CONTINUATION-PREFLIGHT-GAP.adoc` (or the nearest file by that name under `docs/backlog/`) for the maintainer-side description.

## Decision (maintainer, 2026-12-29)
The narrow re-drive through `wfc resume` is chosen. Not chosen: a preflight before the grant, and a rollback of the grant.

## Analysis and design (from the Level-1 analysis)
## 1. Is the defect present, and the call path

Yes. It is present at current main, with two small corrections to the record's attributions (below).

Call path (`src/workflow_coordinator/...`):

1. `frontdoor/lifecycle.py::cmd_extend_budget` -> `extend_budget_lifecycle`.
2. Pre-mutation checks pass (classification `awaiting_human_budget`, `reducer.diagnose_budget_extension_state/_amount`, live HEAD/clean, `_recovery_commission_identity_ok`, `_pinned_configuration`, `_verify_identities_unchanged`, engine executable exists). None of them looks at `WFC_BOUNDARY_AUTHENTICATION_PATH` or the boundary at all.
3. Grant: `extend_hop_budget` (reducer) -> under the ownership lock: journal `budget_extension_intent`, `write_run_snapshot(run_path, extended)` (Run to `ready`, `hop_limit` raised, grant in `budget_extensions`), checkpoint rewritten, journal `budget_extension_granted`.
4. Spawn: `_do_continuation_launch` (`_continuation_engine_argv`, `Popen`). Journal `budget_extension_launch_intent`, `budget_extension_launch_spawned`.
5. The `except LifecycleError` rollback (restore the pre-grant Run and checkpoint, journal `budget_extension_rolled_back`) wraps steps 3-4 only. It fires only when `Popen` raises `OSError` (or an earlier step raises). Confirmed.
6. `process.wait()`: the return value (engine exit code) is discarded.
7. Engine side: `operator.py::main` -> `_continue_existing_run` -> `_preflight` (admission) -> `run_serial_hops`. In the per-Hop dispatch frame (`run_serial_hops`, around the `derive_boundary_grant` call) `_boundary_authentication_path()` returns `None` when the variable is unset, `_invocation_credential` passes that into the grant, and `_preflight_boundary` raises `OperatorPreflightError` ("no provider authentication location is configured (set WFC_BOUNDARY_AUTHENTICATION_PATH ...)"). That is the "not-started refusal" case. Its docstring says so. `_continue_existing_run`'s outer `except Exception` writes a failure summary and returns 1. Run status stays `ready`.
8. Back in `extend_budget_lifecycle`: `_classify_from_state_root` -> `_classify`: status READY -> "interrupted" (the `status in (READY, RUNNING, AWAITING_SUPERVISOR, SUSPENDED) or dispatch_marker_present` branch). Not "inconsistent", so no raise. The result is journaled as `classified` = `interrupted`, then preservation/postrun run, and the CLI exits 14 (`EXIT_CODES["interrupted"]`).

Order inside the engine (inference from code layout): `_preflight_boundary` is in `operator.py`, before the provider adapter is built. The dispatch marker is written later in `slice4.run_real_one_hop` (`write_dispatch_marker`), and a Hop is charged only after a result. So "no marker, no charge" at this refusal is consistent with the code. The channel directory is created (`channel_dir.mkdir`) just before `_preflight_boundary`, so an empty per-invocation channel dir is probably left behind (inference, harmless).

What I could verify from code:
- grant recorded before the engine runs; rollback only on spawn failure; exit code ignored; engine refuses fail-closed; Run left READY; classification `interrupted`.
- `wfc extend-budget` refuses afterwards: first gate in `extend_budget_lifecycle` is `classification != "awaiting_human_budget"` -> `refused_budget_extension` ("... not awaiting_human_budget: interrupted"). Independently `reducer.diagnose_budget_extension_state` would refuse a non-`awaiting_human_budget` Run.
- `wfc resume` does not act (see section 2).

What I could not verify: the actual state of RUN-0cf917627204442eb3b524fe59e5243b (not read, and already salvaged per the record); the observed `resume --preview` wording (I traced `_preview_recovery` but did not run it); that the engine really exits via the `except Exception` path rather than another route (the code path is the only one I found).

Corrections to the record (locate by symbol):
- "`_classify` ... early return ... returns the recorded classification": `_classify` has no such early return; it returns "interrupted" for a READY Run. The no-op "returns the recorded classification" is `_evaluate`'s `classified is not None` shortcut (reached from `resume_lifecycle` -> `_advance` -> `_continue_after_launch` -> `_evaluate`).
- "`operator.py` (around line 2300): the refusal of `extend-budget` for a Run that is not budget-stopped": that location is `_preflight_boundary` (the engine refusal that triggers the bug). The extend-budget refusal lives in `lifecycle.extend_budget_lifecycle` (classification gate) and `reducer.diagnose_budget_extension_state`.

Sibling (inference): `_attempt_mechanical_recovery` has the same shape (rewrites the Run to `ready`, spawns the engine, rolls back only on a `LifecycleError` from the launch, ignores the exit code). An engine preflight refusal there should leave the same READY/`interrupted` state. Not in the record's scope; not exercised by me.

## 2. What goes wrong in the reachable state

State after the failed extend-budget (env unset):
- Run: status `ready`, `hop_limit` 14 (was 12), `hop_used` 12, `budget_extensions` holds the grant, `stop_reason` cleared (inference: `extend_hop_budget` moves to READY), no `dispatch.json`.
- Journal (append-only): intent, granted, launch_intent, launch_spawned, `classified` = `interrupted`. No `budget_extension_rolled_back`, so `_journaled_budget_extensions` still counts the grant against the total bound.
- Operator view:
  - `wfc status` (`_evaluate`): classification `interrupted`, "lifecycle already classified (no-op)", run status `ready`, extension list shows the grant.
  - `wfc resume`: `_attempt_mechanical_recovery` -> `_recovery_candidate_run` admits `interrupted` -> `_diagnose_recovery` finds no class (all four predicates require RECONCILE_REQUIRED/AWAITING_HUMAN-type stops or a marker) -> `_attempt_hop_completion_recovery` -> `_hop_completion_candidate` false (not RECONCILE_REQUIRED, no marker) -> `None` -> `_advance` -> latest launch marker is the ORIGINAL `launch_spawned` -> `_continue_after_launch` -> `_evaluate` -> cached `interrupted`, no-op. Exit 14. `--preview` reports no recovery class (traced, not run).
  - `wfc extend-budget`: refused as above.
- Regular recovery today: none. The only exit is the documented salvage (operator manual ch. 6), costing a successor Run. Setting the env var afterwards does not help, because nothing re-drives the READY Run. Note the Run itself is healthy: READY, budget available (12 < 14), nothing in flight.
- Not security-relevant: fail-closed throughout, no Hop charged or refunded, no identity or evidence rule bypassed.


Design to implement:
### C. Let `wfc resume` re-drive a READY, nothing-in-flight Run
- Changes: a new, separately gated attempt in `resume_lifecycle`/`_attempt_mechanical_recovery`, modelled on `_attempt_hop_completion_recovery` (which writes no Run state and therefore needs no rollback): consulted only when `_diagnose_recovery` is not in scope and the hop-completion scope gate returned `None`. Predicate (pure, in `reducer.py` or next to the class): status READY, no `dispatch.json`, `hop_used < hop_limit`, classification `interrupted`; narrow variant additionally requires the latest launch-family journal record to be a continuation `*_launch_spawned` (so only a Run the Coordinator itself continued is eligible). Then the same live checks (`facts.head == run.current_head`, clean tree, `_recovery_identity_refusal`, engine executable, lock) and `_do_continuation_launch`, journaled with its own record prefix; `--preview` (`_preview_recovery`) must report it truthfully.
- Files: `frontdoor/lifecycle.py`; `reducer.py` (if predicate is pure there); the report/next-choice vocabulary if a new classification or record kind is user-visible; tests: `tests/unit/test_mechanical_recovery_lifecycle.py`/`test_recovery_routing_reducer.py`, `test_budget_extension_lifecycle.py`, fixtures as above.
- Invariants: no Run write at all (grant, charges, schema untouched); a present marker keeps routing to existing classes; identity checks identical; if the env is still unset the engine refuses again and the state is unchanged (idempotent; the Operator can fix and retry).
- Pros: heals states already left by the old behaviour (including the mechanical-recovery sibling and any other cause of "READY, nothing in flight"), no state rewrite. Cons: the recovery diagnosis is a central, heavily characterised surface (preview, journal vocabulary, reports); a broad predicate re-drives any READY/`interrupted` Run (the narrow variant limits this); a stuck Run no longer shows that its grant is "pending" unless the message says so.
- Effort: about 4-5 Hops (predicate + attempt + preview + tests).


The operator-facing hint (option D1 of the analysis) is part of this work: print the environment requirement in the confirmation block or refusal text of `extend-budget` and in the interrupted next-action line.

Proposed file-exact scope (C-narrow + D1):
- `src/workflow_coordinator/frontdoor/lifecycle.py` (new re-drive attempt, hooked into `resume_lifecycle`; `_preview_recovery` branch; hint text in `extend_budget_lifecycle`)
- `src/workflow_coordinator/reducer.py` only if the predicate is put there as a pure function (otherwise omit)
- `tests/unit/test_budget_extension_lifecycle.py`
- `tests/unit/test_mechanical_recovery_lifecycle.py` (or a new `tests/unit/test_unstarted_continuation_redrive.py`, preferred to keep existing characterization files untouched)
- `tests/fixtures/bp4/fake_engine.py` (one new mode: exits 1 at a "not-started" refusal, leaving the Run untouched; one mode that then succeeds on the second call)
- operator manual chapter 6 / `docs/backlog/BUG-WFC-...adoc` status line only after the maintainer accepts the fix (not authorized by this proposal)
No change to `operator.py`, the Run schema, the journal record kinds, or the preflight itself.

Tests that must exist:
1. Defect reproduction: extend-budget with the fake engine refusing at its preflight leaves Run READY, grant kept, classified `interrupted` (pins the current stranded shape).
2. New behaviour: `wfc resume --preview` on that state names the re-drive (and still changes nothing); `wfc resume` with the fake engine now succeeding drives the Run to `completed`/next stop with the same `run_id`, `hop_used` unchanged by the re-drive itself, `hop_limit` still 14, grant still counted once.
3. Legacy state handled: build the stranded state exactly as the old code leaves it (Run READY with grant in `budget_extensions`, journal `budget_extension_granted` + `..._launch_spawned` + `classified interrupted`, no marker) from a fixture/journal written before the change, and assert `resume` re-drives it without any Run write before the engine starts.
4. Idempotence: engine refuses again -> state byte-identical, resume can be retried; a second extend-budget is still refused (no double grant).
5. Negative gates (must NOT re-drive): dispatch marker present; READY but `hop_used >= hop_limit`; HEAD differs; dirty worktree; Commission/envelope/implementation identity changed; classification other than `interrupted`; a `reconcile_required` Run still routes to its existing classes unchanged (existing tests in `test_quiescent_interruption_lifecycle.py`, `test_hop_completion_lifecycle.py`, `test_mechanical_recovery_lifecycle.py`, `test_recovery_routing_reducer.py` must pass untouched).
6. No refund: a Run with a charged Hop keeps `hop_used`/`hops` byte-for-byte across the re-drive.
7. The existing `test_a_launch_failure_rolls_the_extension_back_and_a_later_call_still_extends` stays green (spawn failure rollback unchanged).

Residual risks/open points for the maintainer: whether to cover `_attempt_mechanical_recovery`'s own stranding (the C predicate does by construction, inference); the pandas/Python-compat gate does not matter here (no pandas); the true engine exit path should be confirmed with one controlled, scoped repro (a test with the fake engine does that) before claiming the fix covers the real engine.


## Constraints
Use only the file-exact scope declared in this Commission. Contract text, version, journal record kinds, Run schema and archive layout do not change. Do not weaken any existing test. Keep the existing characterization files untouched; add new tests in the new test file named above. No behavioural change to `operator.py`.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path; an absent scope entry authorizes exactly one new regular file. Never change directory in a Bash call; no Git write commands; leave no untracked files.

## Acceptance

All seven listed tests exist and pass; the legacy stranded state is re-driven without any Run write before the engine starts; negative gates do not re-drive; a charged Hop is never refunded; the existing recovery and extend-budget tests pass unchanged; lint, format-check and the full tests pass; an independent broad review is recorded.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
