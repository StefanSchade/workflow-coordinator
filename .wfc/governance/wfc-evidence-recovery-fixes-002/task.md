# Evidence-recovery feature review fixes (B1, B2, N1, N4 and documentation findings)

Resolve the findings of the independent feature review in
docs/warm_storage/post-beta-planning/evidence-recovery-v2/feature-review-fable.adoc
(read it first: sections "Blocking findings" and "Non-blocking observations" carry traces, line references and suggested remedies; line numbers refer to the reviewed state and may be approximate). One robust Commission fixes B1, B2, N1 and N4 together with the documentation corrections N2, N7 and N8, and dispositions the remaining observations. Prefer small, structural, proportionate changes. The ratified product boundaries K3-K6 (decisions.adoc) stay exactly as they are: no new guarantees, no containment work, no adoption of Git commits that no journal record names, no config field, no `never_repeat` attribute. `robust@v1` and `simple@v1` keep their bytes (golden digests of S-1 stay green) and their semantics.

## B1 (code, central recovery invariant)

Resume after an engine kill fails for every committing Hop after the first: `run_serial_hops` enters the dispatch loop for an uncharged accepted Hop, validates the HEAD against the Run's recorded head, fails with `inter_hop_git_validation_failed` and writes `AWAITING_HUMAN`, from which no recovery exists. First prove it with a reproducing test, then fix it:
. Complete an uncharged accepted Hop before the dispatch loop (beside the existing pending branch) so the loop is never entered for it; treat the "not applicable" outcome as falling through. The in-loop branch in `run_real_one_hop` may stay as a second line of defence. Completing a Hop must not derive a provider grant, run the provider-boundary preflight or create a provider channel directory.
. Add real engine-kill tests (same layer and style as the existing worker-evidence kill tests, unit lifecycle and robust@v2 end-to-end with the fake provider) for a kill during a REVIEW Hop's evidence and during a REPAIR Hop's evidence, each resumed through `wfc resume` exactly once: no second provider call, commit, charge or reduction; the Run continues to the correct end state.
. Make recovery preview, the actual recovery and the refusal semantics consistent: what the preview says "would proceed" must proceed; a refused recovery must leave `run.json` byte-identical (assert it in a test for a refusal); a Run that cannot be recovered must be refused, never converted into a worse state.

## N1 (code, test)

A process left behind by an evidence command can hold the liveness lock at the next dispatch; under `robust@v2` the dispatch refusal currently escapes as an operator error and leaves the Run `interrupted` with no recovery class. Turn this refusal into an explicit, recorded human stop with a named reason and an actionable message (consumer responsibility under K5: a process left behind), so the Run is not left unexplained. Qualify it with a test that holds the lock and dispatches a Hop (end state, reason, evidence of the stop). Do not widen K5: no process killing beyond what exists, no descendant guarantees.

## N4 (code)

The commit plan's per-path content (state, mode, SHA-256, byte count; `CommitPlan`/`CommitPlanPath`, `_planned_path`, `commit_plan_for_intent`, state constants) is written on every commit and read by nothing, since K4 forbids adoption. Reduce it structurally to what the planner actually uses (that a commit was prepared, plus what other code truly reads, for example the subject), removing the unused computation and re-reading of every committed file. Keep journal readability of already-written records sensible (a journal written by the previous format must not crash the reader; unknown extra fields may be tolerated or the schema changed with a clear rule) and update tests and texts. No implementation of later commit adoption.

## N2 (code and text, make semantics and promise consistent)

`complete_accepted_hop` normalizes the Run (a write) before it can still refuse (resume_pending_hop, observation mismatch, liveness lock). Choose the simplest consistent resolution: preferably order the checks so that every refusal precedes the first write (move the liveness probe and the cheap mismatch checks before the normalization where it is safe), otherwise correct the promise. Then make docstrings (slice4.py), the technical model (03_reduction_git_evidence.adoc) and the skill/manual statements say exactly what is true, and cover the refusal/no-write behaviour with a test.

## B2 (documentation)

Update the Operator Manual per the review's minimal remedy: the evidence-command consumer contract where evidence commands are authored (chapter 2 or 4): restart safe in the ratified K6 wording, not required to be idempotent, side-effect free or deterministic, re-run after interruption permitted, leftovers must not impair the new check, result attributable to the checked candidate, example SonarQube analysis then quality gate, commands must leave no process behind, WFC cannot detect a violation, no Commission field declares it, state the N1 consequence; add `robust@v2` to the program description; the third recovery class, the pending state and its preview in ch06; correct the three "two recovery classes" passages (ch02 02_authoring, ch06 01_outcomes, ch09 01_quickstart and 04_tutorial_stops); name `supervisor_setup_failed` (with its 2 s readiness bound as a stated limit, see N3) and the N1 dispatch refusal in ch07 02_failure_modes; spell out for salvage the consequences listed under N6 (engine death between reduction and marker retirement or between Hops; death during the last allowed evidence attempt; journal write failing after the commit). Keep the manual standalone-link rules and the tutorial-kit quote tests green.

## N7, N8, remaining observations (documentation and small edits)

N7: fix the two skill sentences (a Worker-side gate failure is a further Hop of the same phase charged against the Hop budget; evidence commands are run again from the start, never resumed). N8: refresh README.adoc and implementation-status.adoc of the dossier (status, S-1..S-4 and B reached, reviews accepted, true statement on v1: profile literals byte-identical by golden digest, routing unchanged, behaviour not identical because of the watcher and journal; point only to sections that exist). Disposition explicitly, in a short section "Disposition of the feature review findings" in the dossier's implementation-status.adoc, EVERY finding B1, B2, N1..N9: fixed, documented, or accepted with reason. Suggested dispositions: N3 documented as stated limit (bound unchanged unless trivial and clearly safe); N5 correct the technical model sentence "because no provider ran" and note the row facts; N6 documented; N9 fix the misplaced comment in hop_journal.py and the KeyError-to-JournalCorruptionError where trivial, leave the triplicated reserved-route check. No unnecessary scope expansion; if something needs more than a small edit, record it as a finding and do not invent scope.

## Additional requirements

Keep the live Level-1 skill sources (agent_skill) accurate and compact; line-budget increases in test_agent_skill_content.py only as modest, file-specific allowance and without padding. Do not touch references/setup.md. No real provider call. Do not mutate Git; return the exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-FIXES-002 and the actual Hop ID in the subject.

## Acceptance

B1 is reproduced by a failing test and fixed; real kill tests for review and repair Hops pass; preview, recovery and refusal are consistent with a byte-identical refusal assertion; N1 is a recorded human stop qualified by a test; N4 is structurally reduced; N2 promise and behaviour agree; manual, skill and dossier are consistent and complete as above; every finding is dispositioned; v1 programs unchanged; all coordinator gates and independent reviews pass.

## Withheld authority

No change to provider authorization, no runtime promotion, consumer configuration, push, tag, release, or Git mutation by an agent.

## Default escalation

Stop on genuinely necessary out-of-scope work, unresolved security or material architecture conflict.
