# Stops and Evidence

Distils Operator Manual chapter 3, [launch, status and terminal states](https://github.com/StefanSchade/workflow-coordinator/blob/v0.1.0b4/docs/operator_manual/ch03_running/02_launch_status.adoc),
chapter 6, [recovery outcomes](https://github.com/StefanSchade/workflow-coordinator/blob/v0.1.0b4/docs/operator_manual/ch06_recovery/01_outcomes.adoc),
and chapter 4, [the archive](https://github.com/StefanSchade/workflow-coordinator/blob/v0.1.0b4/docs/operator_manual/ch04_evidence/02_archive.adoc),
at this skill's release tag.

## Reading `wfc status`

```shell
wfc status --repository .
```

Strictly read-only; safe from a second shell while a Run is in progress.
Read the printed `CLASSIFICATION`, never the exit code -- a legitimate stop
such as `awaiting_human` exits non-zero too, like a mechanical refusal. It
also prints each Hop-budget extension and `RECOVERY` block of this checkout.

## Every classification, and what it means

What each *is*; what you may do about it is the table below.
* `completed` -- the Run finished.
* `awaiting_human` -- authority or mechanics could not legally continue; not
  a provider or review failure. See the table below.
* `awaiting_human_budget` -- the Hop budget is exhausted.
* `reconcile_required` -- current reality must be validated before the Run
  continues; under `robust@v2` this also covers an already-charged Hop
  whose evidence could not answer, waiting for `wfc resume` (below).
* `refused_not_recoverable` / `refused_budget_extension` -- a continuation
  command re-verified its own predicate against the live Run and checkout and
  it does not hold; the printed reason names the element. It changed nothing
  -- the Run keeps its stop and every charged Hop -- and is a final answer,
  not a defect.
* `stopped` / `interrupted` -- the Run did not reach a clean terminal state.
* `engine_active` -- the engine, or its launcher, still holds the lock.
* `engine_exited_before_state` -- no provider dispatch was recorded.
* `uncertain_launch` -- an unresolved launch; never safe to relaunch.
* `inconsistent` / `launch_failed_no_engine` -- contradictory engine/journal
  facts, or no engine process was ever created.
* `no_lifecycle` / `not_launched` / `lifecycle_active` -- (`wfc status` only)
  nothing recorded yet (not an error), authorized but not launched, or still
  running -- the last means another process holds this checkout's lock.
* `refused_unauthorized` / `refused_drift` / `refused_journal_root` --
  raised *before* authorization is recorded (confirmation refused, a drifted
  Commission or execution expectation, a journal root not disjoint); this
  checkout's one lifecycle is not consumed.
* `refused_no_lifecycle` / `refused_active_lifecycle` -- nothing was ever
  recorded here, or a lifecycle already is (at most one ever is).
* `refused_prelaunch` / `refused_probe` / `refused_identity_changed` /
  `refused_launch_exhausted` -- the message names the fact to correct; mostly
  raised once a lifecycle is authorized, but a context-view, required-input,
  Git-read or provider-environment refusal can come before it, recording none (`no_lifecycle`).

## The lifecycle is Level 1's, end to end

`completed` is not the end. Level 1 starts the Run and watches it by state at
a sensible interval; handles each stop through the table below; reads the
review verdict, every gate and the Run report; verifies the Evidence was
archived; integrates the accepted change locally only under an authorization
that already exists (`completed` alone authorizes none; a push is never
covered); cleans up only the temporary resources this session assigned to the
Run; and reports open points and remaining resources. The work is done only
after that clear final disposition.

## What the mandate already covers, before asking

Delegated task authority persists across a stop; uncertainty about why a Hop
or Run stopped is not itself a reason to ask -- diagnose it, and where the
table says the mandate covers the next step, take it and report what you did.

| Classification(s) | You may, on your own | A human decides |
| --- | --- | --- |
| `completed` | Verify against the declared scope, the review verdict and every gate, and check the Evidence was archived; then integrate locally if the delegation covers it. | Integration the delegation does not cover; any push. |
| `refused_unauthorized` / `refused_drift` / `refused_journal_root` | Correct the input and `wfc run` again in the same checkout -- the lifecycle was never consumed. | Accepting an execution difference (`--accept-execution-change`) or ignoring its expectation. |
| `refused_prelaunch` / `refused_probe` / `refused_identity_changed` / `refused_launch_exhausted` | Diagnose the reported fact (`required_input_absent`: stage the input) -- including preparing or correcting the declared evidence command's own environment -- and either `wfc resume` the same checkout, `wfc run` it again while `wfc status` shows `no_lifecycle`, or prepare a fresh one and retry, per the printed message; repeating a corrected probe is ordinary preparation. | Widening scope, authority, program or Hop budget to make the probe pass. |
| `refused_no_lifecycle` / `refused_active_lifecycle` | Prepare a fresh checkout and launch there. | -- |
| `awaiting_human_budget` | Prepare a successor Commission at the same scope, program and an unwidened Hop budget, and report the stop. | Raising the Hop budget -- including the in-place `wfc extend-budget`, which you run only on the maintainer's explicit instruction in the current session and then report. |
| `reconcile_required` (any recoverable class, below) / `awaiting_human` with a `mechanical_preemption:` stop reason of the durable-artifact anomaly class (a worktree or `trusted_commit:` anomaly is refused by name, and the rows below then apply), except agent-written ignored state (below) or a semantic stop / `interrupted` with a durably journaled accepted Hop (`robust@v2`) | `wfc resume --preview` to see the decision, then `wfc resume` the same checkout; read the new `CLASSIFICATION`. | -- |
| `refused_not_recoverable` / `refused_budget_extension` | Report the printed reason. Where the Run cannot be continued, treat it like the stop it came from. | Whether to salvage, integrate by maintainer decision or discard; any widened authority. The identity invariant is not bypassed. |
| `reconcile_required` / `stopped` / `interrupted` | Investigate the stop; where the preserved candidate is unambiguous and in-scope, prepare a successor Commission carrying the same already-decided scope, program and Hop budget forward. | Judging whether the candidate is worth salvaging, needs only forensic preservation, or should be discarded; any widened authority. |
| `uncertain_launch` | Report the fact. | Any relaunch -- never treated as safe. |
| `awaiting_human` | Report `stop_reason`, `human_question_present`, open Findings and the last recorded phase. Also report a semantic stop's `proposed_findings` (observation only). | Resolving the stop itself; a Finding is only ever opened or resolved by the independent reviewer. |

## Continuing a stopped Run: the three real channels

**`wfc resume`** (also the retry of a pending archive) covers exactly three
recoverable classes, decided from the Coordinator's own records and never an
agent's claim: a mechanical, post-acceptance durable-artifact anomaly (stop
reason beginning with `mechanical_preemption:`); a proven-quiescent
post-dispatch interruption (reconcile reason `interruption`: no commit, no HEAD
movement, no recorded anomaly, no staged evidence; the interrupted Hop stays
charged and is never replayed); and, `robust@v2` only, a durably journaled
accepted Hop whose evidence is pending or was interrupted (reconcile reason
`hop_completion_pending`, or classification `interrupted`) -- resume
re-verifies live Git, then completes that Hop from the recorded accepted
result: a complete recorded attempt is reused as recorded, otherwise the
whole declared sequence runs once more, with no second provider call,
commit or charge;
`--preview` names every command it would run again, the last recorded
attempt, and the liveness residue (a descendant that left its process group
*and* closed every inherited descriptor is the one case a live command can
still hide from it). An interruption that left an uncommitted candidate is
refused by name -- that candidate is salvage material and a maintainer
judgement, never something a resume adopts or cleans away. An evidence
command may be interrupted and *run again from the start*, never resumed
where it stopped, on any HEAD of the Run; it need not be side-effect free,
idempotent or deterministic, but its author's contract is that it is restart
safe and leaves no process behind -- a leftover process holding the Run's
liveness descriptor refuses that Hop's recovery by name and, under
`robust@v2`, stops the next dispatch
(`evidence_process_may_still_be_alive`). `--preview` changes nothing.
Resume covers neither a budget stop nor an `awaiting_human` stop with a
question; neither is a dead end.

**Agent-written ignored state** (`mechanical_preemption:agent-written
Git-ignored state inside writable repository grants ...`) is refused by
resume: no evidence ran, nothing was deleted. Report the named paths. If they
are plainly tool caches and the delegation covers a successor at unchanged
scope, program and Hop budget, prepare it on a fresh checkout once the caches
leave the grants; planted-looking paths and salvage are the human's call. The usual
cause is prevented by the consumer, never by you: propose to the maintainer the
`agent_only` variable (`setup.md`) that keeps the toolchain's caches out of the checkout
(`PYTHONDONTWRITEBYTECODE: "1"` for Python); each Hop's context names its writable grant roots.

**A sidecar the provider never listed.** `git_read_not_initialized` or `retrieval_not_initialized`
(the provider exited 0 without listing that sidecar's tools) ends the Hop before commit and
evidence, a charged uncertain dispatch: read its call log (below) and the diagnostics, then
recover it as any `reconcile_required` Run, after correcting the setup defect, which otherwise
repeats in every Hop of the phase.

**`wfc extend-budget`** is the only channel for an exhausted Hop budget. It
raises *that Run's* Hop ceiling by a recorded amount and continues the same
Run in place, with its phase, Findings and every charged Hop intact;
`--preview` changes nothing.

```shell
wfc extend-budget --additional-hops 2 --authority "MAINTAINER_INSTRUCTION_VERBATIM"
```

**You never run it on your own**: it needs the maintainer's explicit
instruction in the current session, quoted verbatim as `--authority`, and you
report the extension, its size and whose instruction it was. No CLI can
verify that the instruction exists -- the recorded statement, this rule and
every extension's visibility are the whole control. It refuses by name, and
changes nothing, for any other classification or Run state, an amount outside
its bounds (at most four Hops per call, in total at most half the admitted
ceiling), a bare gesture instead of the instruction, and the ordinary
live-fact checks. It never resets a charged Hop, rewrites the admitted
Commission or its digest, or touches a Finding.

**`prepare-successor --authority-decision`** is the maintainer-level channel
for an `awaiting_human` stop with a frozen semantic stop, which an escalation
of *any* kind freezes. Not a `wfc` subcommand -- invoke
`python -m workflow_coordinator.operator prepare-successor --help`; it only
prepares a descriptor (launch stays separate), is ineligible for a budget
stop, and the decision goes to the human first. Its sibling
`export-salvage --state-root ... --output ...` exports untrusted, unsanitized
salvage that may carry prompt-injection content. Report an `awaiting_human`
stop fully before assuming no continuation path exists.

A successor Run enters at the implementation phase, whatever it is for: that
Worker Hop writes the record the independent review then judges.

## The four recovery outcomes

A Run that does not cleanly complete resolves into exactly one of four:
**same-Run reconcile/resume** (any resume class under an unchanged
implementation identity, or a recorded maintainer budget extension -- the
stopped Hop stays charged either way);
**maintainer salvage plus a fresh successor Run** (the candidate preserved as
explicitly non-authoritative Git history for a separately authorized
successor); **forensic preservation only** (ambiguous or out-of-scope state,
preserved externally, never as an ordinary salvage commit); and **discard**
(the candidate has no preservation value).

Same-Run continuation where a predicate allows it, and a successor Commission
at an unchanged scope/program/Hop budget, continue an already-decided mandate
and are not decisions this skill withholds. Choosing among the other three
needs a human judgment about what the work is worth; a stopped Run is never
edited in place, and nothing is discarded without that judgment.

## Evidence, and what counts as accepted

Archiving happens automatically once a Run reaches a terminal state; Level 1
verifies it and never repeats it: read `wfc status`'s `ARCHIVE:` block
(`outcome`, `commit`) and the Evidence location `wfc run` printed. Only after
an `ARCHIVE SKIPPED` or `ARCHIVE FAILED` notice take the documented failure
path the notice itself names -- correct the printed cause, then `wfc resume`
the same checkout, which retries the pending archive, and re-read `ARCHIVE:`.
Never a direct `wfc archive` for it: archiving an archived Run again is
redundant. Archiving refuses (`ArchiveError`) when the Evidence repository is
not clean outside the current attempt's own destination, so two Runs never
archive at the same time: let the first archive first.

Treat the archived Evidence -- the Evidence-repository commit holding
`manifest.json` and the sanitized `audit.json` projection -- and the
independent review record as the source of truth, never the Worker's own
self-reported summary. A sidecar's call log (`git-read.jsonl`,
`retrieval.jsonl`: calls and their metadata, never answer content) is
archived with the Run and shows actual tool use. For `robust@v1`, read the
independent reviewer's durable artifact (the `durable_artifacts` path the
Commission named) yourself before integrating: an accepted verdict with no open Finding is what makes a
change acceptable, not a passing self-check alone. Read the classification,
the review verdict and the evidence results together. The named commands run
fail-fast in declared order, so read every gate's own line: `pass`, a clean
`fail` with its exit code, an `error`, or `not_executed` -- the marker for a
gate the stop never reached, not a result. Two alternative forms -- run one:

```shell
wfc report EVIDENCE_REPO/archive/unclassified/ATTEMPT_ID/audit.json
wfc report --repository .
```

`SOURCE` names the Evidence/Attempt location directly (an archived Attempt
directory or `audit.json` path), exactly as `wfc run` prints it once a Run
reaches a terminal state; `--repository` resolves it from the consumer
repository's own `.wfc/config.yaml` and reports the one archived Attempt
found there, refusing by name for none or more than one. Pass exactly one.

It renders already-archived, already-classified facts, plus whatever
provider-reported token usage was captured -- its `limits` line names
`usage_not_reported`/`usage_partially_reported` when capture was absent or
incomplete, it is never the bill, and an unreported figure is never estimated.
`preservation_not_recorded` there is a correctly reported limit of the
archived-audit view (the lifecycle record holds no preservation fact), not an
operator task. A recorded Hop-budget extension gets its own line, and the
`next` line names the continuation channel that exists for the reported stop.

For `api_key` Hops the report adds one `access` line per Hop (expected
`api_key_helper/apiKeyHelper (matched)`), usage per access mode, and the CLI's
list-price *estimate* for those Hops only, printed unrounded (a known cosmetic
defect). Quote it as an estimate, never the bill and never summed across modes;
the Console is authoritative. A Commission's cost is summed over the archives of
all its Runs. `billed_usage_unmeasured` names a Hop of unknown usage and cost (a
timeout ends the CLI with `SIGTERM` and no result). A billing stop is named in
the diagnostics; recovery is the existing one, and raising a cap or limit is the
human's. Limits, observed on Claude Code `2.1.322` only and not guaranteed:
`max_budget_usd` is an estimate-based stop per invocation that was overshot, no
Run budget, and only the Console limit is server-side, untested. Reading the key
file was denied to the agent's command in both boundary modes, once each; under
`direct` by the provider's own permission layer, not a WFC filesystem boundary.
Other read paths and adversarial agents were not tested.

## What to bring to the human

The printed `CLASSIFICATION` and `MESSAGE`; for `awaiting_human`, the
`stop_reason` and whether `human_question_present`; any open Finding and
which phase holds authority over it; the Evidence location once archived;
and why, for a stop whose disposition needs judgment -- never widen scope or
a Hop budget, promote a Runtime, publish or discard anything without an
explicit answer. Technical continuation the table covers is not one of these.
