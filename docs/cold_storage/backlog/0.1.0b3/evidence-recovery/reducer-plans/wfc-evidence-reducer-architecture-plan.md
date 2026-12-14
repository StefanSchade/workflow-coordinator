# Evidence and reducer architecture: analysis and implementation plan

Standing: planning record for maintainer decision. It authorizes no
implementation, changes no contract and commissions nothing.
Input: `wfc-evidence-reducer-initial-design.md` in this directory, read as a
proposal.

This one document carries two inquiries. The second continues the first in
place; it is not a competing plan.

| | First inquiry | Second inquiry |
|---|---|---|
| WorkItem, Hop | `WI-WFC-EVIDENCE-REDUCER-ARCH-001`, `H001` | `WI-WFC-EVIDENCE-RECOVERY-002`, `H001` |
| Run | `RUN-a71f4de411414fb281565ef5ee1c9199` | `RUN-d574310749ac49dca66ddfa36b9ad945` |
| Verified against | base HEAD `1dee0e6` | base HEAD `a14c770` |
| Committed text | `ed38e77` | this revision |
| Question | where evidence failure should route | the same, plus what actually survives an interruption |

The second Run is a new, independent Run. It is not a formal successor of the
first and inherits no Finding, acceptance or authority from it.

Between `1dee0e6` and `a14c770` only this document and two Commission
directories changed; no file under `src/`, `tests/` or `scripts/` differs. The
first inquiry's line numbers therefore still resolve. Where a line drifts
later, the named symbol governs. Neither inquiry executed product code or a
test; every statement about behavior is from reading source and tests.

## 0. How to read this revision

Each section says whose it is:

- *First inquiry, retained*: the text of `ed38e77`, unchanged in substance.
- *First inquiry, amended*: retained text plus a marked second-inquiry note.
- *Second inquiry*: new.

Section numbers 1 to 11 and the labels L1 to L6, I1 to I7, D1 to D11 and S-1
to S-5 keep their first-inquiry meaning. New material takes new numbers
(2.4 onward, 4.4 onward, 5.5 onward, section 12) and new labels (L7 onward,
I8 onward, D12 onward, R-1 onward). The verbatim first text is at `ed38e77`.

The first inquiry named its routing options A, B and C. The task of the
second inquiry names three *recovery* options (A), (B) and (C). To keep them
apart, the recovery options are called R-A, R-B and R-C here.

What the second inquiry does to each first-inquiry position:

| First-inquiry position | Status now | Where |
|---|---|---|
| Routing option A with a reserved, phase-level `evidence_failure_route` | retained | 4.3, 5.1, 5.2 |
| No agentless phase, no new Hop kind | retained, with a stronger reason | 4.5 |
| "No reducer restructuring" | retained for `reduce_result`; one derived value and one pre-reduction completeness rule are added outside it | 4.4, 5.5 |
| "No new Run state" | retained for `RunStatus`; one new `reconcile_reason` value is proposed | 5.7 |
| `robust@v2`, `robust@v1` frozen | retained; the `v2` phase table gains one field | 5.3, 6 |
| Worker self-loop, bounded by the Hop budget | retained | 5.3 |
| Independent review unchanged, evidence failure is not a Finding | retained | I2 |
| D6: an evidence `error` or timeout stays a mechanical stop | amended: still a stop, no longer terminal on phases that opt in | 5.5, D6 |
| 5.4: restart-stable context from `execution-evidence.json` | amended: same goal, different durable source | 5.4 |
| L5 and its crash tests | corrected: they describe one of two interruption modes | 2.3, 2.5, 9 |
| D11: accept L5 for Worker Hops, defer recovery | reversed as a recommendation; the decision stays the maintainer's | 4.5, D11 |
| "unchanged: `vertical.py`, `slice4.py`, `persistence.py`, journal" | no longer true under the revised recommendation | 7 |

## 1. Result in brief

### 1.1 First inquiry (retained)

The proposal's diagnosis is correct. Its candidate remedy, an agentless
Coordinator evidence phase, is larger than the problem.

The Coordinator already runs the ordered, fail-fast evidence sequence inside a
Hop, after the agent's result is validated and its trusted commit has landed
(`vertical.py:434-437`). What is missing is only a *failure disposition for a
phase without a review*: admission refuses evidence on such a phase
(`operator.py:215-229`) and the reducer stops the Run if it meets one
(`reducer.py:2053-2067`).

The first inquiry recommended one optional, phase-level, Coordinator-reserved
`evidence_failure_route` and a new closed program revision `robust@v2` whose
Worker phases carry the evidence sequence and route a failure back to
themselves, with `robust@v1` frozen. It stated: no agentless phase, no new
Hop kind, no new Run state, no reducer restructuring.

Measured on the program's own topology, a Worker-caused lint failure costs
three Hops and one reviewer invocation under `robust@v2`, against five Hops
and three reviewer invocations under `robust@v1` (section 5.3).

### 1.2 Second inquiry

The routing recommendation stands. The recovery recommendation does not.

Five findings carry the change:

1. **Nothing the Coordinator learns inside a Hop is durable until the Hop is
   fully reduced.** Between the dispatch marker and the reduced `run.json`,
   the only durable fact a consumer Run gains is the Git commit. The validated
   agent result and every evidence observation exist in memory only (2.4).
2. **There are two interruption modes, and the first inquiry described one.**
   If the engine process survives, it charges an uncertain Hop. If the engine
   process dies, nothing is charged, the lifecycle classifies the Run
   `interrupted`, and `wfc resume` does nothing for that classification at any
   point of the Hop (2.5).
3. **An evidence `error` is terminal today and discards an accepted result.**
   A timeout or a signal stops the Run `awaiting_human` outside every recovery
   class. On a review Hop the reviewer's verdict and Finding deltas are never
   applied and are not stored anywhere (2.7).
4. **`robust@v2` as first planned doubles that exposure.** Evidence would run
   after every Worker Hop as well, so the post-commit window on Worker Hops
   grows from milliseconds to the duration of the evidence sequence, and the
   stranded artifact becomes the Worker's commit (4.5).
5. **Existing data cannot close the Git commit / Coordinator state window.**
   The marker and the commit subject identify which Hop a commit belongs to.
   They cannot prove who made it and cannot restore the agent result that the
   reduction needs (2.6).

Revised recommendation: keep routing option A and `robust@v2`, and make a
narrow recovery capability (R-C) a prerequisite for offering `robust@v2`:

- a write-ahead **Hop journal** in Coordinator state that makes the accepted
  result, the commit plan and each evidence observation durable in order;
- one new same-Run recovery class, **Hop completion**, that finishes an
  accepted Hop from durable facts on an explicit `wfc resume`, without ever
  invoking the agent again;
- an **inconclusive** evidence verdict that phases may declare resumable
  instead of terminal, with a bounded, explicit evidence re-run.

Interruption before the agent result is accepted stays exactly as fail-closed
as it is today. `reduce_result` keeps its order. No consumer Git commit is
added. `robust@v1` compiles and reduces as before.

## 2. Current model

### 2.1 How evidence reaches a routing decision

*First inquiry, retained.*

1. *Which phases are gated* is the program's decision, *which commands* the
   Commission's: the compiler substitutes the request's ordered names into
   every phase declaring `evidence: "E"` (`commissioning.py:359-360`).
2. `run_one_hop` executes, in this order: agent invocation, result
   validation, trusted commit, `observe_required_evidence`
   (`evidence.py:408-438`, fail-fast, a non-run tail has no Observation),
   post-evidence HEAD and cleanliness check, `record_hop`, `reduce_result`.
3. The evidence outcome enters the reducer as two fields of
   `MechanicalFacts` (`model.py:906-912`):
   `required_evidence_error` (an `error`, `not_run` or malformed Observation)
   and `required_evidence_failed` (a clean `fail`).
4. An *error* is a mechanical preemption and stops the Run before any Finding
   or route authority (`reducer.py:1909-1933`).
5. A *fail* substitutes the requested route by
   `phase.review.failed_evidence_route`, and only if the phase is a gate
   review whose named route is `goto` or `await_human`; otherwise the Run
   stops with `required_evidence_failed_without_route`
   (`reducer.py:2053-2067`). The substitution happens after Finding deltas
   are applied and after a `blocked` result has stopped the Run.
6. Admission mirrors this: evidence is admitted only on a gate review with a
   `failed_evidence_route`, or on the closed terminal Worker shape of
   `simple@v1` (`operator.py:215-229`, `model.py:752-786`).

### 2.2 The shipped programs

*First inquiry, retained.*

| Program | Phase | Role | Evidence | On evidence fail |
|---|---|---|---|---|
| `robust@v1` | `implement` | worker | none | not applicable |
| | `broad_review` | reviewer, gate | E | `correction` to `correct` |
| | `correct` | worker | none | not applicable |
| | `focused_review` | reviewer, gate | E | `correction` to `correct` |
| `simple@v1` | `implement` | worker | E | Run stops, `awaiting_human` |

Source: `commissioning.py:134-159`.

### 2.3 Limitations

*First inquiry, amended.*

- **L1, cost.** In `robust@v1` a deterministic defect made by the Worker is
  first observed *after* a complete reviewer invocation, because evidence
  belongs to the review phase and runs after its agent. The reviewer's
  verdict is then overridden. `FTR-WFC-EVIDENCE-COMMAND-SEQUENCE` shipped
  the ordered sequence but, by its Design decision (b), left the Worker and
  correction phases of `robust@v1` ungated.
- **L2, a correction without an addressee.** An accepting review plus failed
  evidence routes to `correct` with no open Finding. The correction Worker's
  only signal is `trusted_evidence=<name>|status=fail|summary="exit 1"`
  (`operator.py:741-745`).
- **L3, that signal is process-local.** It comes from the local variable
  `prior_observations` (`operator.py:1001`, `:1265`). After any restart or
  budget extension it is empty, and a schema-2 Run persists neither
  `requested_route` nor `route_reason` (`serialization.py:1385-1392`), so the
  next Hop is not told that evidence failed.
- **L4, one route namespace.** The failure route is an attribute of the
  *review descriptor* and an ordinary agent-selectable route key. The reducer
  therefore needs the contradictory-route rule (`reducer.py:2026-2052`) to
  stop a reviewer from choosing it as a normal exit.
- **L5, the evidence window is not recoverable.** The dispatch marker spans
  agent, commit and evidence (`slice4.py:312-323`, `:420-429`). An
  interruption during evidence after a commit is charged as an uncertain Hop
  with a commit, and the quiescent-interruption class refuses a Hop that left
  one (`reducer.py:633-637`). Today this affects review Hops only.
- **L6, `simple@v1` cannot correct.** A clean evidence failure ends the Run.

Second-inquiry note on L5. The sentence "is charged as an uncertain Hop" is
true when the engine process survives the interruption. When the engine
process itself dies, no Hop is charged at all and the outcome is a different
one (2.5). L5 is therefore wider than stated: it is not specific to the
evidence window, and the engine-death half of it has no recovery class at any
point of a Hop.

### 2.4 The Hop as executed: steps and durable facts

*Second inquiry.*

Every Run the Front Door creates is schema 2 (`commissioning.py:362`,
`model.py:1134`). For such a Run one Hop performs these steps. Files are under
the engine state root's `checkouts/<id>/` unless stated.

| Step | What happens | Code | What becomes durable |
|---|---|---|---|
| P0 | inter-Hop Git and governing-input checks; provider channel directory | `operator.py:1038-1161` | `provider-channel/<invocation_id>/` |
| P1 | pre-Hop snapshot, then dispatch marker | `slice4.py:322-323` | `run.json` (unchanged Run), `dispatch.json` |
| P2 | agent invocation | `vertical.py:337-344` | provider effects only: worktree edits; on Codex a provider-written `result-message.json` |
| P3 | result validation | `vertical.py:345-360` | nothing |
| P4 | trusted commit: `git add`, `git commit`, post-commit observation | `vertical.py:402-413`, `git_facts.py:807-839` | Git index, then one commit |
| P5 | post-acceptance anomaly checks | `vertical.py:428-433` | nothing |
| P6 | evidence sequence | `vertical.py:434-437` | nothing; whatever the commands themselves do |
| P7 | post-evidence HEAD and cleanliness check | `vertical.py:438-447` | nothing |
| P8 | `record_hop`, `reduce_result` | `vertical.py:533-577` | nothing |
| P9 | reduced snapshot | `slice4.py:420` | `run.json` with the charged Hop and the applied route |
| P10 | checkpoint | `slice4.py:421-428` | `checkpoint.json`, holding this Hop's observations until the next Hop overwrites it |
| P11 | marker removal | `slice4.py:429` | `dispatch.json` gone |
| P12 | usage record, checkpoint rewrite | `operator.py:1229-1258` | `usage.json` |
| P13 | evidence row | `operator.py:1278-1302` | `execution-evidence.json`, the only lasting record of the observations |

Three facts follow.

- **The marker carries no result.** `DispatchMarker` holds Run, Hop, sequence,
  invocation, base HEAD and the budget reservation (`model.py:924-933`). A
  schema-3 Run additionally publishes a staged attempt row before reduction
  (`vertical.py:471-532`, `slice4.py:376-386`); a schema-2 Run does not.
- **The validated agent result is never stored.** On Claude it is parsed from
  the provider's stdout (`claude_adapter.py:287-301`). On Codex a copy exists
  in the provider channel, a location the provider can write, which the
  archiver itself treats as a trusted location with untrusted content
  (`frontdoor/archive.py:107-123`).
- **The engine writes nothing to the lifecycle journal.** That journal holds
  launch-level records only (authorization, prelaunch, Commission commit,
  launch, classification, recovery events). It has no per-Hop record.

### 2.5 Two interruption modes

*Second inquiry.*

- **M1, the engine survives.** The provider fails, times out, returns nothing
  usable, or code inside `run_one_hop` raises. `recover_uncertain` observes
  Git and charges an `uncertain_dispatch` Hop, the Run becomes
  `reconcile_required`, and the marker stays (`slice4.py:352-374`,
  `:410-419`, `persistence.py:150-204`).
- **M2, the engine dies.** `SIGKILL`, the kernel's out-of-memory killer, a
  host reboot or power loss. `SIGTERM` and `SIGINT` belong here too: the
  engine installs no handler, and `KeyboardInterrupt` is not caught by
  `except Exception` (`slice4.py:418`). No code runs. `run.json` is whatever
  was last written.

M2 is classified by the lifecycle from `run.json` and the marker: any `ready`
or `running` Run, or any present marker, is `interrupted`
(`frontdoor/lifecycle.py:911-933`). Same-Run recovery is offered only for the
classifications `reconcile_required` and `awaiting_human`
(`frontdoor/lifecycle.py:1206-1226`). An `interrupted` checkout is therefore
answered with "lifecycle already classified (no-op)", which the crash matrix
pins (`tests/unit/test_lifecycle_crash_matrix.py:138`, `:167-173`). The
library can reconcile such a marker (`slice4.py:278-297`), but no production
path calls it for a dead engine.

What each window leaves behind today:

| Window | Durable facts | M1 outcome | M2 outcome |
|---|---|---|---|
| W0, between Hops | reduced `run.json`, no marker | not applicable | `interrupted`, no resume, although nothing was in flight |
| W1, marker written, agent running | marker; possibly a dirty worktree | uncertain Hop; resumable only if clean and commit-free (quiescent class) | `interrupted`; the provider runs in its own session (`claude_adapter.py:377`, `codex_adapter.py:472`) and may still be alive |
| W2, result validated, before `git add` | marker; candidate in the worktree | a refused commit is reduced to a terminal mechanical stop; an exception gives an uncertain Hop with a dirty-tree anomaly | `interrupted`; candidate preserved by `frontdoor/preservation.py` |
| W3, inside the trusted commit | marker; staged index or a landed commit | commit error reduced to a terminal mechanical stop | `interrupted`; HEAD may be ahead of `run.json` |
| W4, commit landed, evidence pending or running | marker; commit | exception: uncertain Hop with a commit, refused (`reducer.py:633-637`). `error` observation: terminal mechanical stop | `interrupted`; the evidence process may still be alive |
| W5, evidence finished, before P9 | marker; commit | exception: as W4 | `interrupted`; a passing observation is lost |
| W6, reduced `run.json`, marker present | complete Hop | exception propagates; marker stays | `interrupted` whenever the Run was routed onward, although the Hop is complete |
| W7, marker removed, before P13 | complete Hop | evidence row missing | classified by the reduced Run status, `interrupted` if routed onward; evidence row missing for good |

The windows differ greatly in duration. W1 lasts as long as the agent, up to
the Hop timeout. W4 and W5 last as long as the evidence sequence, up to 900
seconds per command (`model.py:27`). The others last milliseconds.

The post-commit M1 case is pinned by
`tests/unit/test_slice4.py:1115-1147`, and its refusal by
`tests/unit/test_quiescent_interruption_lifecycle.py:409`.

### 2.6 The Git commit and Coordinator state are not one transaction

*Second inquiry.*

The trusted commit is three Git operations: `git add` of the intent paths,
`git commit`, and an observation (`git_facts.py:807-839`). The Coordinator's
record of that commit is the reduced `run.json` at P9, written after evidence.
A crash in between leaves Git ahead of Coordinator state.

What existing data can and cannot establish afterwards:

| Question | Available evidence | Answer |
|---|---|---|
| Which Hop does the commit belong to? | marker `hop_id` and `base_head`; commit parent; WorkItem and Hop tokens in the subject (`git_facts.py:433`) | yes |
| Is it exactly one in-scope commit? | `observe_hop` (`git_facts.py:651-715`) | yes |
| Did the Coordinator make it? | nothing. An agent with a shell can write the same subject; `tests/unit/test_slice4.py:1119-1126` does exactly that | no |
| Does it contain exactly the validated CommitIntent? | the intent is gone | no |
| What did the agent return: outcome, requested route, Finding deltas, escalation, `scope_changed`? | nothing stored | no |
| Did evidence pass on that commit? | nothing stored | no |

So the commit hash and the existing identifiers *identify* the commit but can
neither *authenticate* it nor *complete* the Hop. Predicting the commit hash
would not help either: it would require pinning author and committer times,
and it still would not restore the agent result.

The repository already contains the pattern that does close such a window.
The Commission commit journals its intent before acting, and on re-entry
adopts an existing commit only if parent, subject, changed paths and every
blob's content equal what it intended (`frontdoor/lifecycle.py:675-699`); it
also reconciles a crash between `git add` and `git commit`
(`frontdoor/lifecycle.py:722-753`). Three tests pin it
(`tests/unit/test_lifecycle_crash_matrix.py:216-305`). The Hop's trusted
commit has no such prepared record. That, not a missing identifier, is the
gap.

### 2.7 Observation, diagnosis and disposition as implemented

*Second inquiry.*

Three things are distinct and are currently folded into one status word.

- An **observation** is what the Coordinator measured: an exit code, a
  signal, a timeout, an unresolvable executable.
- A **diagnosis** is a hypothesis about why: an implementation defect, a
  defective test, the environment, an external service, exhausted resources.
- A **disposition** is what the program authorizes next: correction, a
  bounded retry, a technical diagnosis, human escalation.

`ProductionEvidenceRunner` maps exit 0 to `pass`, a positive exit code to
`fail`, and resolution failure, spawn failure, timeout, signal and
communication failure all to `error` (`evidence.py:312-402`). The reducer
then maps `fail` to the correction route and `error` to a mechanical stop.

That mapping reads as a diagnosis, "fail means the Worker broke it, error
means the infrastructure broke", and neither half follows from the
observation:

- A positive exit code is also what a wrapper returns when a service refuses
  the connection, a disk is full or a test is flaky.
- A timeout is also what a newly introduced infinite loop produces, and a
  `SIGKILL` is also what a newly introduced memory leak produces.

What the code does hold, and what makes the *default dispositions*
defensible without any diagnosis, is one prior: the baseline probe ran the
whole sequence successfully on the baseline HEAD before any provider ran
(`frontdoor/lifecycle.py:621-668`). A later non-pass therefore differs from a
known pass in the commits made since and in elapsed time. That is a reason to
try the cheapest in-scope actor first. It is not a finding of cause.

The stop on `error` has three properties that are not inherent in stopping:

- It is terminal. `mechanical_preemption:timeout after 900s` is outside the
  recoverable durable-artifact class (`reducer.py:541-542`), so `wfc resume`
  refuses.
- It discards the accepted result. Mechanical preemption precedes Finding
  application (`reducer.py:1909-1933`). On a review Hop the reviewer's verdict
  and Finding deltas are never applied, and since the result is not stored
  (2.4) they cannot be applied later.
- It leaves almost nothing to diagnose with. A timeout records no stream
  facts and no output tail (`evidence.py:349-363`, pinned by
  `tests/unit/test_a2_evidence_commands.py:484-496`). A signal records stream
  digests but no tail, because the tail is captured for `fail` only
  (`evidence.py:399-401`).

A fourth case is a different kind of thing and must stay hard: a *malformed*
Observation (`evidence.py:441-514`) means the runner's report contradicts its
prepared command. That is an integrity failure of the Coordinator's own
machinery, not an inconclusive measurement.

### 2.8 Limitations found by the second inquiry

- **L7, an accepted result is not durable.** Any interruption after P3 loses
  the outcome, requested route, Finding deltas and escalation (2.4).
- **L8, engine death is unrecoverable at every point.** Including W0 and W6,
  where nothing is in flight and the state is provably consistent (2.5).
- **L9, evidence `error` is terminal and discards the result** (2.7).
- **L10, the observation record trails the decision it justified.** The route
  is durable at P9, the observations at P13, in a separate write by a
  different module. After a crash in W6 or W7 the archive shows a gated Hop
  with no evidence rows: `frontdoor/audit.py:_build_hops_section` finds no
  attempt and emits an empty list. I7 then holds but cannot be shown.
- **L11, evidence processes are not contained.** The runner starts the
  command without its own session and on timeout kills the direct child only
  (`evidence.py:329-337`, `:349-351`). A wrapper's descendants survive the
  timeout, and an evidence command survives the death of the engine. Provider
  processes, by contrast, are killed as a process group.
- **L12, nothing declares an evidence command repeatable.** `EvidenceCommand`
  is an argv and a timeout (`model.py:229-231`). Yet every command already
  runs once at the baseline probe and once after every gated Hop.

## 3. Invariants every option must keep

*First inquiry, retained (I1 to I7).*

- **I1 Trusted evidence independence.** Only the Coordinator prepares, runs
  and judges evidence; no agent field is consulted; an agent verdict never
  overrides a failure.
- **I2 Independent review and Finding lifecycle.** Only a gate review opens
  or disposes Findings. An evidence failure is not a Finding and opens none.
  A prior Finding stays open until an independent reviewer disposes it.
- **I3 Bounded correction.** Every loop consumes the ordinary Hop budget and
  ends in a declared stop.
- **I4 Journal, replay, recovery.** An agent invocation is never replayed; an
  uncertain Hop stays charged; persisted Runs replay byte-identically.
- **I5 Run identity.** Run, Hop and invocation identifiers, the Run schema
  version and the commit-subject contract are unchanged.
- **I6 `robust@v1` is frozen.** Its compiled bytes and its reduction do not
  change.
- **I7 The completing HEAD is gated.** The last commit of a completed Run has
  passed the full evidence sequence.

*Second inquiry (I8 to I12).* These make explicit what the recovery design
must not weaken.

- **I8 No assumed evidence.** A verdict is used only if a durable Observation
  of that exact command on that exact HEAD exists. An unknown result is never
  read as a pass, and never as a fail.
- **I9 Consumer history stays the consumer's.** A Hop adds at most its one
  trusted commit to the consumer repository. Coordinator records live in
  Coordinator state; versioned evidence lives in the Evidence repository, put
  there by `wfc archive`.
- **I10 Uncertain recovery fails closed.** Recovery acts only on an exact
  correlation of durable Coordinator records with live Git facts. Anything
  else is a named refusal that changes nothing.
- **I11 No self-authorized disposition.** A diagnosis is a hypothesis. It
  never selects a route, widens a scope or grants a correction right. Only a
  disposition the profile declares, applied by the Coordinator, moves a Run.
- **I12 Every loop has a durable bound.** A repetition that charges no Hop
  needs its own counter, derived from durable records so that a crash cannot
  reset it.

## 4. Comparison

### 4.1 Routing options

*First inquiry, retained.*

- **A. Extend gate semantics.** Keep in-Hop evidence. Let a review-less
  Worker phase carry evidence with a declared failure route.
- **B. Agentless Coordinator evidence phase** (the proposal). A phase with no
  agent, evidence only, routes `pass` and `fail`, executed by the serial
  driver between agent Hops.
- **C. Generalize the reducer.** Make the evidence verdict a first-class
  reducer input beside the agent result, with an explicit route-resolution
  stage and a per-phase routing table.
- **S1. Agent self-check only.** Tell the Worker to run the gates itself. No
  kernel change.
- **S2. Pre-dispatch gate inside the review Hop.** Run evidence before the
  reviewer starts and skip the reviewer on failure. No topology change.

### 4.2 Assessment of the routing options

*First inquiry, amended.*

| Criterion | A | B | C | S1 | S2 |
|---|---|---|---|---|---|
| Removes L1 | yes | yes | only with A or B | no guarantee | yes |
| Semantic clarity | good with a reserved route | best | best inside the reducer | unchanged | poor |
| New concepts | one phase field | agentless phase, non-agent role, pass/fail routes, a Hop or step record without an invocation | new input type and routing stage | none | Hop without invocation, implicit |
| Source modules touched (B estimated) | 8, section 7 | about 15 | reducer plus all its callers | role text, skill | as B |
| Risk to `robust@v1` | none, new branch is unreachable from v1 bytes | medium, shared driver and admission | high, rewrites pinned ordering | none | high, changes v1 Hop meaning |
| Testability | reducer unit tests plus one vertical path | new driver, persistence and archive paths | full reducer suite re-proved | not testable as a guarantee | as B |
| Fixes L5 for Worker Hops | no, widens exposure | yes, by design | no | no | no |

Why B is larger than it looks. A Hop is "one accepted invocation"
(`model.py:1152`). An agentless phase needs an answer at each place that
assumes an agent:

- the closed role vocabulary (`WorkflowRole`, `model.py:156`);
- exact persona-to-role admission (`operator.py:474-488`);
- exact execution-binding-to-executing-phase admission
  (`operator.py:496-519`) and the Front Door resolver;
- component selection and prompt assembly;
- result-contract selection (`model.py:789`);
- the dispatch marker, whose meaning is "charge and never replay", wrong for
  a replayable check;
- Hop budget meaning, which would silently double per Worker Hop, or a
  second non-Hop record type in `run.json`;
- usage records, the audit's one-attempt-per-Hop mapping
  (`frontdoor/audit.py:501-520`), report, archive conformance.

It also leaves two evidence mechanisms: review phases still need in-Hop
evidence to keep I7, because the review commits its own artifact.

Why C is premature. `reduce_result` is about 350 lines whose *order* is the
contract (Technical Model, "Reduction order") and which a 2500-line unit
suite and the architecture replays pin. The present need is one additional
routing fact. A first-class evidence-verdict type with a single consumer is
an abstraction ahead of need. The useful core of C is small and is taken into
the recommendation: the failure disposition becomes a *phase* fact that the
Coordinator alone may apply, instead of a review attribute an agent can name.

Why S1 and S2 are not alternatives. S1 is exploratory validation by
definition (Semantic Model, "trusted evidence"); it lowers frequency and is
worth doing as a complement, but guarantees nothing. S2 is B with the phase
left implicit: the same invocation-less Hop, less visible.

Second-inquiry note on the last table row. "B fixes L5 by design" holds for
M1 only. B would put evidence after a fully reduced Worker Hop, so an
exception during evidence would no longer strand that Hop. An engine death
during B's evidence step would still be classified `interrupted` and still
have no resume path, and B by itself stores observations no earlier than
today. B relocates the window; it does not make its contents durable.

### 4.3 Routing recommendation of the first inquiry

*First inquiry, retained; the recovery sentence is superseded by 4.7.*

**A, with the reserved phase-level route taken from C, shipped as
`robust@v2`.**

It uses the one existing evidence execution site unchanged, including order,
per-command timeouts and the not-executed tail. It adds one optional profile
field and one reducer branch that no `v1` profile can reach. It keeps Hop,
budget, marker, archive and binding semantics exactly as they are.

The first inquiry stated the cost as L5: Worker Hops gain an evidence window
in which an interruption is not same-Run recoverable, a class that exists
today for review Hops and fails closed. It recorded that as decision D11 with
a trigger for revisiting B, and did not solve it.

### 4.4 Reducer shape: small extension or cleaner separation

*Second inquiry.*

The question is where to separate five things: the agent result, the trusted
commit, the evidence observation, the diagnosis and the routing.

| Kind | What belongs to it | Where it lives today | Where it should live |
|---|---|---|---|
| Durable fact | dispatch; validated result; commit plan and observed commit; each Observation; the reduced Run | marker, Git, and from P9 `run.json`; result and Observations in memory | recorded at the moment each is established (5.6) |
| Derived state | evidence verdict; permitted routes; repair count; "the completing HEAD is gated" | verdict derived ad hoc in `vertical.py:448-458` as one string and one flag | one pure function; never stored as truth |
| Hypothesis | why a check did not pass | implied by the status word | agent-attributed text in a result or escalation, or a human's statement; never an input to routing |
| Authorized transition | what follows each verdict | `reduce_result`, plus a terminal stop for every `error` | profile-declared per verdict, applied by the Coordinator |

Three candidate shapes:

| | Small extension (first inquiry) | Full separation inside the reducer (option C) | Separation at the Hop pipeline (recommended) |
|---|---|---|---|
| Change to `reduce_result` | one lookup | new input type, new stage, reorder | one lookup, as the first inquiry |
| Where the verdict is computed | scattered | reducer | one pure function before reduction |
| An inconclusive verdict | reduced to a terminal stop | a reducer branch | the Hop is not reduced yet |
| Reducer suite and replays | untouched | re-proved | untouched |
| Makes a durable accepted result necessary | no | no | yes, and supplies it |

The third shape gets the separation without touching the pinned order. Its
one rule is: **`reduce_result` is called when the Hop's fact set is complete,
and not before.** A complete fact set is a validated result, a consistent
commit observation and a *conclusive* evidence verdict. The reducer stays
what it is, a pure function from complete facts to a transition. What is new
sits around it: a verdict function and a pending state.

The first inquiry's judgement that option C is premature therefore stands,
for the reason it gave. What changes is the claim "no reducer restructuring"
read as "no change to the Hop pipeline": the driver around the reducer does
change.

### 4.5 Recovery options

*Second inquiry.*

- **R-A, leave recovery unchanged.** The first inquiry's D11. Ship Worker
  evidence; accept that a post-commit interruption and every evidence `error`
  end the Run.
- **R-B, address recovery fully as part of this development.** Make the Hop
  an explicitly staged, journaled operation that can be continued from every
  step in both interruption modes, including engine death while the agent
  runs, with automatic continuation of safely repeatable steps.
- **R-C, a narrow safe-reconstruction intermediate.** Make durable exactly
  what a Hop needs in order to be *completed* once the agent result is
  accepted. Recover only from that point on, only on exact correlation, only
  on an explicit `wfc resume`. Everything before acceptance stays as it is.

| Criterion | R-A | R-B | R-C |
|---|---|---|---|
| Domain consistency | evidence is a routing input whose facts are not durable when the route is | consistent | consistent from acceptance on; pre-acceptance interruption keeps today's honest "unknown" |
| Run invariants | untouched | needs provider liveness proof, possibly an uncharged Attempt (the FTR's R2) | one new `reconcile_reason`; Hop charged once; no replay |
| Data-loss safety | work survives as a commit; verdict, Finding deltas and observations are lost | best | the accepted result and observations survive; an uncommitted candidate is still the human's |
| Crash windows covered | none | W0 to W7, both modes | W2 to W7 in both modes; inconclusive evidence |
| Persistence cost | none | journal, liveness records, retry allowance | one append-only file, seven record kinds |
| Testability | as today | large matrix, process-liveness tests that are hard to make deterministic | one pure planner over record prefixes, table-tested; crash injection at each append |
| Maintenance | implicit windows stay implicit | a general recovery framework, which the O10B design rejected for two classes | a third predicate of the existing shape (`frontdoor/lifecycle.py:1117-1155`) |
| Autonomous long-running use | a transient evidence error ends a Run that may hold several open Findings | best | a transient evidence error costs one human action and no agent invocation |
| Risk of a wrong adoption | none, nothing is adopted | highest surface | bounded by exact-content correlation and digests |

The case for R-A, stated fairly. Its behavior is fail-closed and loses no
committed work. The frequency of interruption during evidence is unmeasured:
the atomic-recovery record notes that none of seven dogfood attempts recorded
an operational interruption, and the Evidence repository is outside this
Run's sandbox, so this inquiry could not measure it either. R-C touches the
most safety-critical ordering in the engine. If evidence commands in practice
are fast and local, R-A's expected loss is small.

Why R-A is nevertheless not recommended. The reasons are about what actually
happens, not about diff size.

1. `robust@v2` changes the exposure it would leave unrecovered. Under `v1` a
   Worker Hop's post-commit window is milliseconds of bookkeeping. Under `v2`
   it is the full evidence sequence, on every Worker Hop. The number of
   evidence executions per Run roughly doubles, and each one is a chance of a
   terminal stop from a timeout that has nothing to do with the work.
2. What is stranded changes. Today it is a review artifact. Under `v2` it is
   also the Worker's commit, with the Run-local Findings, phase and budget
   history that a successor Run does not inherit.
3. `v2` exists to save cost on deterministic failures. Without recovery it
   buys that saving with doubled fragility to transient ones. Whether that is
   a net gain depends on rates nobody has measured; it should not be assumed.
4. L7 and L10 are defects of the record whatever the frequency: a route is
   applied on facts the archive may not be able to show.
5. The first inquiry's own S-3 and its test "no evidence is assumed" need a
   durable evidence record in any case.

Why not all of R-B. Its remainder over R-C is recovery in W1 under M2: the
engine died while the agent was running. That window is the longest, but it
is the one `v2` does not change, and its recoverable value is small. The
agent's uncommitted work cannot be adopted (the atomic-recovery record's
class 2), so the best possible outcome is a charged uncertain Hop and a clean
resume. Getting there needs proof that the provider's process group is gone,
which no record supports today. It is recorded as a later slice with a
trigger (R-5), not as a prerequisite.

R-C also answers the second trigger D11 named for reopening routing option B,
"a need to re-run evidence without an agent Hop". That need is real: it is
exactly the inconclusive and the interrupted evidence case. It is met by
re-running evidence *inside the accepted Hop*. No agentless phase is needed,
one Hop stays one invocation, and review phases and Worker phases keep a
single evidence mechanism.

### 4.6 Journal and evidence checkpoints, or extra consumer commits

*Second inquiry.*

Making Hop facts durable needs a store. Three candidates:

| | Coordinator-state journal | Extra commits in the consumer repository | Git refs outside branches |
|---|---|---|---|
| Atomic with the trusted commit | no; ordered write-ahead instead | only for facts known before the commit | no |
| Can hold evidence observations | yes | only in a second commit, after the evidence ran | awkwardly |
| Effect on I7 | none | the completing HEAD is no longer the HEAD that was gated; needs an exemption rule for record-only commits | none |
| Effect on I5 and one commit per Hop | none | breaks the one-commit observation (`git_facts.py:824`) and the subject contract | none |
| Write authority needed | none new; state root is already disjoint from the agent workspace (`slice4.py:89-94`) | a Coordinator write scope inside the consumer repository, outside every phase scope | none new |
| What enters consumer history | nothing | Run-local bookkeeping, host paths (`invocation_path`, `canonical_path`), untrusted output tails | nothing in history |
| Survives loss of the state root | no | only if pushed, and WFC never pushes | no |
| Reaches the Evidence repository | through the existing archive allow-list | would duplicate it | not archived |

An extra consumer commit looks attractive because Git is transactional. It
does not deliver that for evidence: the commands must run on the committed
HEAD, so their result can only be recorded by a later commit, and running and
recording remain two steps. What it does deliver is permanent Coordinator
bookkeeping in the product's history and a weakened I7.

Recommendation: an append-only journal in Coordinator state, archived to the
Evidence repository with the Run's other records. The consumer repository
receives exactly the commits it receives today. Git is *read* during
recovery, to correlate the landed commit with the prepared record; it is
never used as the Coordinator's log.

### 4.7 Revised recommendation

*Second inquiry.*

1. Routing: option A with the reserved phase-level `evidence_failure_route`,
   as the first inquiry recommended.
2. Reducer: unchanged order; separation at the Hop pipeline (4.4).
3. Recovery: R-C, as a prerequisite for *offering* `robust@v2`. The kernel
   fact of 5.1 may land earlier, because no offered program uses it.
4. Store: Hop journal in Coordinator state (4.6).
5. Deferred, each with a trigger: the rest of R-B, an automatic evidence
   re-run, a human-selected conversion of an inconclusive verdict, a declared
   non-repeatable command class (section 10).

## 5. Target design

### 5.1 Profile facts

*First inquiry, amended.*

`Phase.evidence_failure_route: str | None`, optional in profile schema 2,
absent by default.

Admission rules (parser plus `_admit_evidence_disposition`):

- allowed only on a phase with `review: null`; a gate review keeps
  `review.failed_evidence_route`; never both;
- must name a route of the phase with effect `goto` or `await_human`, not
  `supervisor`;
- a `goto` target must be a review-less Worker phase carrying the *same*
  evidence tuple and its own `evidence_failure_route`, so a repair can never
  leave the gated region ungated;
- the phase must keep at least one other route;
- a review-less phase with evidence and without the field is admitted only as
  the closed terminal Worker shape, as today.

Reservation: the named route is Coordinator-only, in the same way as an
evaluator's `escape_route`.

- `permitted_route_keys` excludes it (`reducer.py:2544-2568`), so it is
  absent from the projected schema enum and from the prompt header.
- A result that requests it stops with
  `mechanical_preemption:reserved_route:<key>`.

This removes L4 for the new phases without touching the review rule: no
contradictory-route check is needed, because the agent cannot express the
route.

Second-inquiry addition: `Phase.evidence_inconclusive`, optional in profile
schema 2, with the closed values `stop` and `reconcile`, default `stop`.

- `stop` is today's behavior: an inconclusive verdict is reduced as
  `required_evidence_error`.
- `reconcile` leaves the Hop pending (5.5, 5.7).
- Admitted on any phase that has evidence, review or not. Refused on a phase
  without evidence.
- No program compiled today emits the key, so every existing profile keeps
  `stop`.

### 5.2 Reduction

*First inquiry, retained.*

The order of `reduce_result` is unchanged. Only the failure-route lookup
changes:

```
if facts.required_evidence_failed:
    failure_key = phase.evidence_failure_route            # new, review-less phases
                  or gate review's failed_evidence_route  # unchanged
    no usable route -> stop required_evidence_failed_without_route   # unchanged
```

Consequences, all from the existing order; the first matching row wins:

| Worker result | Evidence | Outcome |
|---|---|---|
| any | error, timeout, malformed | mechanical stop, as today |
| any, with escalation or `requires_human` | any | human stop, as today |
| `failed` | any | stop `result_failed` |
| `blocked` | any | stop `result_blocked` |
| `completed` | fail, budget exhausted | `awaiting_human_budget`, route not applied |
| `completed` | fail | reserved failure route |
| `completed` | pass | requested route |

No Finding delta is created or changed by an evidence failure (I2). A Worker
phase has no Finding authority before or after.

Second-inquiry note. The first row describes a phase with
`evidence_inconclusive: stop`, and a malformed Observation on any phase. On a
phase with `reconcile`, an `error` or timeout does not reach this table until
it has become conclusive or its allowance is spent (5.5).

### 5.3 `robust@v2`

*First inquiry, amended by one column.*

| Phase | Role | Evidence | Agent routes | Reserved failure route | Inconclusive |
|---|---|---|---|---|---|
| `implement` | worker | E | `broad_review` | `evidence_repair` to `implement` | `reconcile` |
| `broad_review` | reviewer, gate | E | `accept`, `correction` | as v1: `correction` | `reconcile` |
| `correct` | worker | E | `focused_review` | `evidence_repair` to `correct` | `reconcile` |
| `focused_review` | reviewer, gate | E | `correction`, `renew_broad_review` | as v1: `correction` | `reconcile` |

Self-loops instead of a fifth phase: a repair leaves by the same route and
holds the same authority as the phase it repairs, which is what distinguishes
phases in this model. A budget stop also resolves correctly, because
`extend_hop_budget` returns the Run to its unchanged phase
(`reducer.py:2489-2543`), which is the loop target.

Review phases keep their in-Hop evidence unchanged. The review commits its
durable artifact after the Worker's gate ran, so without it I7 would not
hold.

Transitions for a Worker-caused gate failure:

```
v1: implement -> broad_review(E fail) -> correct -> focused_review -> broad_review -> complete
v2: implement(E fail) -> implement(E pass) -> broad_review -> complete
```

A persistent failure repeats the Worker phase until `hop_used == hop_limit`
and stops with `autonomous_hop_budget_exhausted`, which `wfc extend-budget`
can extend by recorded maintainer authority. A Worker that cannot repair
returns `blocked` or an escalation and stops the Run.

Second-inquiry note. The `Inconclusive` column is new. On the two review
phases it is where the value is largest: an evidence timeout no longer
discards a completed review.

### 5.4 Restart-stable failure context

*First inquiry, amended in its source.*

The repair Hop must learn *which* gate failed after a restart (L3). The first
inquiry proposed to derive the prior Hop's observations from the persisted
execution-evidence document (`operator.py:797-852`) when its last attempt's
`hop_id` equals the Run's last Hop, instead of from the process-local
variable, projecting name, status and summary as today. It noted that this is
independent of 5.1, also repairs L3 for `robust@v1`, and changes no route.

Second-inquiry amendment. That document is written at P13, after the route is
durable (L10), so it is the wrong source for exactly the restart it is meant
to survive. With the Hop journal of 5.6 the observations are durable before
the reduction. The context is then read from the journal's last completed
evidence attempt for the Run's last Hop. Goal, projection and independence
from 5.1 are unchanged.

### 5.5 Evidence verdict and disposition

*Second inquiry.*

One pure function replaces the derivation at `vertical.py:448-458`:

```
evidence_verdict(plan, observations, validation_errors) -> verdict
```

| Verdict | Condition | Meaning |
|---|---|---|
| `not_required` | the phase declares no evidence | nothing to observe |
| `passed` | every planned command has a `pass` Observation | conclusive |
| `failed` | the first non-pass is a clean `fail` | conclusive: the check ran and said no |
| `inconclusive` | the first non-pass is an `error` (not started, timeout, signal, communication), or the sequence was interrupted | the check did not deliver an answer |
| `integrity_error` | any Observation is malformed, or its status is `not_run` | the Coordinator's own evidence machinery contradicts itself |

The verdict is derived state. It is recomputed from the journal whenever
needed and never stored as truth.

Authorized dispositions, per verdict:

| Verdict | Phase declares | Disposition | Who acts |
|---|---|---|---|
| `passed` | any | the agent's requested route, under every existing check | Coordinator |
| `failed` | gate review | `review.failed_evidence_route`, unchanged | Coordinator |
| `failed` | `evidence_failure_route` | bounded correction by the reserved route | Coordinator, then the Worker |
| `failed` | neither | stop `required_evidence_failed_without_route`, unchanged | human |
| `inconclusive` | `stop` | mechanical stop, unchanged | human |
| `inconclusive` | `reconcile` | Hop pending; bounded evidence re-run on explicit `wfc resume` | human starts it, Coordinator runs it |
| `inconclusive`, allowance spent | `reconcile` | mechanical stop, exactly as `stop` | human |
| `integrity_error` | any | mechanical stop, never resumable by this class | human |

Mapping to the two existing reducer facts, so that `reduce_result` and every
`v1` path stay untouched: `failed` sets `required_evidence_failed`;
`inconclusive` on a `stop` phase and `integrity_error` set
`required_evidence_error`; `inconclusive` on a `reconcile` phase does not
call the reducer.

No diagnosis appears in either table, by intent. The Coordinator records what
it observed and applies what the profile declares. A diagnosis enters in two
places only, both attributed and neither authoritative:

- the Worker of a repair Hop forms one and either corrects within its scope
  or returns `blocked` or an escalation through the existing result fields;
- the human who resumes a pending Hop has formed one, and expresses it by
  resuming or by choosing salvage and a successor instead.

Reassessment of the two default mappings:

- **`failed` to correction is kept.** It is justified as a disposition: the
  baseline passed, the Worker's commits are what changed, a repair Hop is the
  cheapest in-scope next step, the Hop budget bounds it, and the independent
  review still follows. It is *not* justified as a diagnosis, so the repair
  Hop must be able to say "not mine". It already can, through `blocked` or an
  escalation. What it lacks is context (D8).
- **`error` to a stop is kept; its terminality is not.** Stopping is right:
  no agent can be presumed able to fix a timeout, and nothing may be assumed
  to have passed. Ending the Run, discarding the accepted result and treating
  the Hop as reduced are three further effects that stopping does not
  require. On a `reconcile` phase the Hop waits instead.

Two observation-fidelity changes belong with this, independent of any
routing:

- Capture the bounded untrusted tail for every non-pass Observation,
  including timeout and signal, under the existing 16 KiB limit and the
  existing trust label.
- Run each evidence command in its own session and end the whole process
  group on timeout, as both provider adapters already do (L11).

### 5.6 Hop stages and the Hop journal

*Second inquiry.*

A Hop passes through stages. Each stage is established by one durable record
and by nothing else:

```
dispatched -> accepted -> committed -> observed -> reduced
   marker     hop_accepted  commit_observed  evidence_attempt_completed  run.json
```

The journal is one append-only file per Run in the run root, beside
`run.json`, using the framing `frontdoor/journal.py:138-226` already defines:
length, SHA-256 and payload per record, a torn last record dropped, any other
mismatch refused as corruption. Every record carries `run_id`, `hop_id`,
`sequence` and `invocation_id`.

| Record | Written | Content |
|---|---|---|
| `hop_accepted` | after P3, before any Git write | base HEAD; result contract kind and version; the validated result in canonical form and its SHA-256 (`serialization.canonical_candidate_result_sha256`); transport facts; the commit plan, or null |
| `commit_observed` | after P4 and P5 | end HEAD, actual commits, changed paths, anomalies, any trusted-commit error |
| `evidence_attempt_started` | before the first command of an attempt | attempt ordinal; HEAD; the plan as name, argv digest and timeout; trigger `initial` or `resume` |
| `evidence_command_started` | before each command | attempt ordinal; command name |
| `evidence_command_observed` | after each command | attempt ordinal; the Observation as `persistence.observation_to_data` projects it |
| `evidence_attempt_completed` | after the sequence ends | attempt ordinal; verdict |
| `hop_reduced` | after P9, before P11 | SHA-256 of the reduced `run.json`; applied route; Run status |

The commit plan is the prepared operation: subject, paths and, per path, the
Git blob id of the validated worktree content (or a deletion mark), computed
read-only after `trusted_commit`'s pre-staging checks have passed.

Write-ahead rules:

- **J1** `hop_accepted` is durable before the first Git mutation.
- **J2** `commit_observed` is durable before the first evidence command.
- **J3** Each Observation is durable before the next command starts and
  before reduction.
- **J4** The evidence row of `execution-evidence.json` is published before
  the reduced `run.json`, or is reproducible from the journal; publication is
  idempotent by equality, as `persistence.py:244-247` already is for schema 4.
- **J5** The reduced `run.json` is durable before the marker is retired. This
  is today's order.
- **J6** The journal is never truncated or rewritten within a Run, and is
  archived with it.
- **J7** The journal holds no stream body beyond the bounded untrusted tail.
  It stays in Coordinator state and the Evidence repository and is never
  written into the consumer repository.

The journal is written for every Run. Nothing in it changes a `v1` Run's
`run.json`, marker, checkpoint or reduction.

### 5.7 Recovery model

*Second inquiry.*

**One pure planner.** A function of the persisted Run, the marker, the
journal records of the marker's Hop, the live Git observation and the profile
returns exactly one plan from a closed set:

| Plan | Condition | Effect |
|---|---|---|
| `none` | no marker; Run at a reduced boundary | nothing to recover |
| `finish_reduced` | the marker's Hop is already in `run.json` | republish projections, retire the marker |
| `charge_uncertain` | marker, no `hop_accepted` | today's `recover_uncertain_dispatch`, unchanged |
| `complete_accepted` | `hop_accepted` verifies; commit resolves; phase declares `reconcile` | adopt or redo the commit, use or re-run evidence, reduce once |
| `refuse` | anything else | a named reason; no mutation |

Being pure, the planner can be tested over every prefix of the record
sequence.

**Commit resolution inside `complete_accepted`:**

| Live Git state | Journal | Resolution |
|---|---|---|
| HEAD equals base, clean | plan is null | no commit was owed; proceed |
| HEAD's only new commit has parent base, subject equal to the plan, changed paths equal to the plan, every blob equal to the plan; index and worktree clean | plan present | adopt; record `commit_observed` if missing |
| HEAD equals base; index clean; worktree changes are exactly the plan's paths with the plan's blobs | plan present | Coordinator repeats `trusted_commit` with the stored intent |
| HEAD equals base; staged paths and blobs equal the plan | plan present | complete the commit, as the Commission commit does |
| any other state, including a stale Git lock file | any | `refuse` |

This is the adoption proof of `frontdoor/lifecycle.py:675-699` with blob ids
in place of expected texts. An agent-made commit passes it only if it is
byte-identical to what the Coordinator had validated and was about to commit.

**Evidence resolution inside `complete_accepted`:**

- A completed attempt on the same HEAD with verdict `passed` or `failed` is a
  durable fact and is used as recorded (I8).
- An attempt without `evidence_attempt_completed` is *unknown*. It is neither
  a pass nor a fail. The whole sequence is run again as a new attempt.
- A completed `inconclusive` attempt is run again as a new attempt.
- An attempt is one coherent fail-fast prefix. Results are never mixed across
  attempts.
- The number of attempts per Hop is capped by a Coordinator constant. The
  count is the number of `evidence_attempt_started` records, so no crash can
  reset it (I12). When the cap is reached the Hop is reduced with
  `required_evidence_error`, which is today's terminal stop.
- Before a re-run, no evidence process of the Hop may still be alive.

**The pending state.** When an accepted Hop cannot be reduced yet, the engine
charges it with `record_hop` and stops the Run `reconcile_required` with a
new `reconcile_reason`, `hop_completion_pending`. The Hop is in `run.hops`
with no applied route. If the engine cannot write that (it died, or the write
failed), the on-disk shape is the pre-Hop Run plus the marker; recovery first
normalizes it to the same charged shape from `hop_accepted`. Either way the
accepted invocation is charged exactly once and keeps its Hop id.

**The new recovery class.** `wfc resume` gains a third class beside the
durable-artifact and quiescent-interruption classes, decided by a third pure
predicate of the same shape and dispatched in the same place
(`frontdoor/lifecycle.py:1117-1155`). It differs from the other two in three
ways:

- It needs no free Hop: completing a Hop invokes no agent and charges
  nothing new. If the applied route then needs a Hop and none is left, the
  reducer stops `awaiting_human_budget` as for any Hop.
- It returns the Run to `running` for the pending Hop, not to `ready`,
  through a new pure reducer function beside `resume_after_reconcile`.
  `reduce_result` already requires exactly that state (`reducer.py:1857`).
- It is admitted from the `interrupted` classification as well, for a Hop
  with a verifying `hop_accepted` record.

It shares everything else with them: live HEAD and worktree re-verified
before any mutation, unchanged Commission and implementation identity, the
ownership lock, a journaled intent, rollback on a failed continuation launch,
`wfc resume --preview`, and a named refusal that mutates nothing.

**By window, under the target design.** "Never" is unconditional; "safe"
means safe for the Coordinator to repeat without a new decision.

| Window | Trustworthy reconstruction | Must never repeat | Safe to repeat | Needs a human |
|---|---|---|---|---|
| W0 | `run.json` | nothing was in flight | everything | no; resumable by the optional boundary class (R-4), otherwise as today |
| W1 | none about the agent | the invocation | charging the uncertain Hop | yes, unless clean, commit-free and the engine survived (existing class) |
| W2 | result and commit plan from `hop_accepted` | the invocation | the trusted commit, if the worktree equals the plan | if the worktree differs from the plan |
| W3 | as W2, plus Git | the invocation; a second commit once one landed | completing or adopting the commit | on any mismatch or a stale Git lock |
| W4 | result, commit, completed observations | the invocation; the commit | the evidence sequence, as a new attempt | to start it; and if an evidence process is alive |
| W5 | result, commit, a complete attempt | the invocation; the commit; a conclusive attempt | reduction | to start it |
| W6 | everything; the Hop is reduced | the invocation; the reduction; the charge | marker retirement, projections, evidence row | no; `finish_reduced` |
| W7 | everything | as W6 | evidence row and usage row from the journal | no |

What keeps the agent invocation from repeating is unchanged and sufficient:
the marker's Hop is charged before any further dispatch; every dispatch takes
a fresh `invocation_id`; its channel directory refuses to pre-exist
(`operator.py:1155-1161`); `record_hop` refuses a duplicate Hop id
(`model.py:1163`). Recovery adds no path that calls an adapter.

### 5.8 Six scenarios

*Second inquiry.* Each row keeps observation, hypotheses and disposition
apart. "Today" is `robust@v1` at a review Hop. "Target" is a `robust@v2`
phase.

| Scenario | Observation | Hypotheses the observation cannot separate | Today | Target disposition |
|---|---|---|---|---|
| 1. `cargo test` fails | `fail`, exit 101, output tail | implementation defect; defective test; flaky test; changed toolchain | correction route after a full review | reserved repair route to the same Worker phase; the Worker repairs or escalates; not a Finding |
| 2. SonarQube unreachable, wrapper times out | `error`, timeout, no output | external service; network; a hang the Worker introduced; an overloaded host | terminal mechanical stop; result discarded | Hop pending; a human resumes when the service is back; sequence re-run on the same HEAD; no agent call |
| 2b. SonarQube unreachable, wrapper exits 1 | `fail` | the same | correction route | repair route; the Worker cannot fix it and escalates; human stop through the existing channel; one Hop spent |
| 3. Memory leak in test code kills the test process | `error`, signal 9; or `fail` if the harness survives its child | a leak the Worker introduced; an old leak under new pressure; the kernel choosing this victim | terminal mechanical stop | Hop pending; one or two explicit re-runs; a repeat with the same signal exhausts the allowance and ends in the mechanical stop |
| 4. Host overload kills WFC | none; the engine is dead (M2) | not applicable | `interrupted`, no resume | before acceptance: unchanged. After acceptance: `complete_accepted` on resume |
| 5. Evidence passed, then a crash before it was stored | a pass that existed in memory only | not applicable | lost; the Hop cannot be completed | each Observation is durable before the next step (J3); a complete attempt is used as recorded |
| 6. An evidence command has an effect that must not happen twice | whatever it returned, or unknown | not applicable | already runs at the probe and after every gated Hop | outside the evidence contract; see below |

Scenario 2b is the honest residue of "failed to correction". A wrapper that
turns "could not run" into exit 1 sends the Coordinator a `fail`, and the
cost is one repair Hop that ends in an escalation. No mechanism is proposed
for it. A declared exit code meaning "inconclusive" would be a contract with
the command's author rather than an inference, and is recorded as a possible
later refinement without demonstrated need.

Scenario 3 shows why no diagnosis engine is proposed. A second identical
signal makes a deterministic cause more likely, and that is all the
Coordinator can truthfully record. Whether the repeated failure then goes to
the Worker is a human's choice (D19), not a Coordinator inference.

Scenario 6. A command with a non-repeatable effect is already unsafe as
evidence under `v1`, where it runs at the probe and after every review, at
HEADs that are later superseded. `v2` runs it more often still. The contract
to state in the Commission documentation is therefore: *an evidence command
is an observation that may run any number of times on any HEAD of the Run*.
Recovery must not make the existing weakness worse silently. It re-runs
evidence only under an explicit `wfc resume`, and the preview names every
command it will run again and the recorded state of its last attempt. A
machine-enforced "never repeat" attribute is possible and deferred (D20).

## 6. Versioning and compatibility

*First inquiry, amended.*

- `_robust_template` and `_simple_template` are not edited. `robust@v2` is a
  new literal, a new branch in `_consumer_program_template` and one entry in
  each of the three tables of `frontdoor/request.py:26-34`. This follows
  AD-1 and AD-3: a new revision ships in a WFC release with its own tests.
  The O7 precedent of an in-place edit does not apply: that edit moved no
  compiled byte, this one changes both bytes and semantics.
- Profile schema stays 2. The new key is emitted only by `robust@v2`, so a
  `robust@v1` Commission compiles byte-for-byte as before. An older package
  refuses a `v2` profile through the closed phase schema
  (`serialization.py:737-757`), which is the wanted fail-closed result.
- Run schema stays 2. `run.json` gains no key. Worker attempts in the
  execution-evidence document gain non-empty `required_evidence` and
  `trusted_observations`, a shape `simple@v1` Runs already produce and the
  audit already reads.
- The new reducer branch requires `phase.evidence_failure_route`; no pinned
  `v1` profile has it. Result-contract selection for `implement` and
  `correct` is unchanged (`work-result`, one permitted route).
- An in-flight Run cannot cross the release: resume refuses a changed
  implementation identity (`frontdoor/lifecycle.py:578-583`). No running
  `robust@v1` Run can therefore change meaning mid-Run, and none is migrated.
- Archived Runs need no reader change.
- `--program` has no default (`frontdoor/plan.py:450`), so offering `v2`
  changes no existing command line.

Second-inquiry additions:

- **Two profile keys, not one.** `evidence_inconclusive` is the second
  optional key in profile schema 2. Both are emitted by `robust@v2` only.
- **One new value, no new key, in `run.json`.** `reconcile_reason` may be
  `hop_completion_pending`. It is written only for a phase that declares
  `reconcile`. The audit's closed set (`frontdoor/audit.py:223`) and the
  report's next-action text need the value.
- **One new file.** The Hop journal joins the archive's checkout allow-list
  (`frontdoor/archive.py:96-104`). An archive without it is a Run from before
  the journal and is read as today.
- **Engine-wide changes are not program changes.** The journal writes, the
  process-group handling and the tail for every non-pass Observation apply to
  every Run of the new package, `robust@v1` included. They change neither its
  compiled bytes nor its reduction, so I6 holds as the first inquiry defined
  it. They do change what an `error` Observation records and what a timeout
  kills, and that belongs in the release notes (D18).
- **Recovery behavior is gated by the profile.** The planner returns
  `complete_accepted` only for a phase declaring `reconcile`. A `v1` Run that
  is interrupted after acceptance is therefore handled exactly as today, even
  though its journal exists (D17).
- **Archived `v1` evidence stays readable.** The legacy schema-3 attempt list
  is still written; only the moment of writing moves (J4).

## 7. Affected modules and interfaces

*Revised by the second inquiry. The first inquiry's rows are kept; its
"unchanged" row no longer holds and is replaced.*

| Module | First inquiry | Second inquiry adds |
|---|---|---|
| `model.py` | `Phase.evidence_failure_route` | `Phase.evidence_inconclusive`; the verdict value; journal record types |
| `serialization.py` | parse the optional key; structural validation of 5.1 | parse the second key; journal record wire; new `reconcile_reason` value |
| `operator.py` | third admitted shape in `_admit_evidence_disposition`; restart-stable prior observations (5.4) | context source becomes the journal; evidence row published before reduction; continuation admits a pending Hop |
| `reducer.py` | reservation in `permitted_route_keys`; reserved-route refusal; failure-route lookup | third recovery predicate; the resume function for a pending Hop; the new reason in `require_reconcile` |
| `prompt.py` | header route list must use the same projection as `permitted_route_keys` (today it re-derives it, `prompt.py:135-143`) | nothing |
| `commissioning.py`, `frontdoor/request.py`, `frontdoor/plan.py` | `robust@v2` literal, tables, help text | the extra phase key in the literal |
| `evidence.py` | unchanged | `evidence_verdict`; own session and group kill; tail for every non-pass |
| `vertical.py` | unchanged | journal appends at J1 to J3; no reduction for a pending Hop |
| `slice4.py` | unchanged | the marker re-entry branch (`:191-297`) consults the planner; pending stop |
| `persistence.py` | unchanged | journal append and read; `plan_hop_recovery` |
| `git_facts.py` | not listed | read-only blob ids for the commit plan; an adoption check. `trusted_commit` itself is not changed |
| `frontdoor/lifecycle.py` | not listed | third class in `_diagnose_recovery`; `interrupted` admitted for it; preview text |
| `frontdoor/journal.py` | unchanged | its framing is reused; whether by import or by moving it to the core is a slice decision, since `frontdoor` imports the core and not the reverse |
| `frontdoor/audit.py`, `frontdoor/report.py`, `frontdoor/archive.py` | unchanged | the new reason value; the journal in the allow-list |
| adapters, result schemas, role resources | unchanged | unchanged |

New interfaces, all pure except the two appends:

| Interface | Kind | Purpose |
|---|---|---|
| `evidence_verdict(plan, observations, validation_errors)` | pure | the one derivation of the verdict |
| `append_hop_record(path, record)`, `read_hop_records(path)` | effect, read | the journal |
| `plan_hop_recovery(run, marker, records, git_delta, profile)` | pure | the closed plan set of 5.7 |
| `diagnose_hop_completion_recovery_eligibility(run)` | pure | third predicate, same return shape as the two existing ones |
| `resume_pending_hop(run, profile, *, current_head)` | pure | `reconcile_required` to `running` for the pending Hop |

No CLI command, exit code or result-contract field is added. `wfc resume` and
`wfc resume --preview` gain one class.

Role resources stay byte-identical, so `RESOURCE_DIGESTS` does not move. The
Worker learns of its gates from the existing header line `evidence=<names>`.

Documentation owed with the code: Semantic Model "trusted evidence" and the
`reconcile_required` row of its state table; Technical Model "Reduction
order", "Evidence processing" and "Persistence"; the ADR's enumerated program
surface; the atomic-recovery record's Design section, which names the classes
`wfc resume` admits; Operator Manual evidence, troubleshooting and recovery
chapters; the skill references `commission.md` and `stops-and-evidence.md`,
including the optional agent self-check note (S1) and the repeatability
contract of scenario 6.

## 8. Independently testable slices

*Revised by the second inquiry.* Each slice is one Commission, lands alone
and leaves the suite green. S-names are the first inquiry's; R-names are new.

1. **S-1 Pin and characterize.** Tests only. As the first inquiry defined it:
   golden digests of the compiled `robust@v1` and `simple@v1` profile bytes
   and characterization tests of both `v1` evidence-failure paths. Extended
   by the second inquiry with characterization tests of today's interruption
   and `error` behavior (section 12).
2. **R-1 Observation fidelity.** `evidence_verdict`; own session and group
   kill; tail for every non-pass. The verdict feeds the two existing reducer
   facts and changes no route.
3. **R-2 Hop journal, write-only.** Records and rules J1 to J7; archive
   allow-list; the pure `plan_hop_recovery` with its table tests. Nothing
   reads the journal for a decision yet.
4. **S-2 Kernel fact.** Sections 5.1 and 5.2 in `model`, `serialization`,
   `operator` admission, `reducer`, `prompt`. No program uses the field.
5. **S-3 Restart-stable failure context.** Section 5.4, from the journal.
6. **R-3 Hop completion.** `evidence_inconclusive`; the pending state; the
   third recovery class including `interrupted`; the attempt cap; preview.
   Proven with hand-built profiles; no offered program declares `reconcile`.
7. **S-4 Program.** `robust@v2` literal and Front Door tables; fake-provider
   end-to-end paths; documentation and skill text.
8. **R-4 Boundary interruption, optional.** `interrupted` with no marker, or
   with a marker whose Hop is already reduced, becomes resumable for every
   program. Provably quiescent without any liveness record. Not a
   prerequisite of anything.
9. **R-5, not planned.** Recovery before acceptance after engine death;
   automatic evidence re-run; routing option B. Opened only by the triggers
   in section 10. This replaces the first inquiry's S-5.

Dependencies:

```
S-1 -> R-1 -> R-2 -> S-3
                 \-> R-3 -> S-4
S-1 -> S-2 --------> R-3
S-2, S-3 ----------> S-4
```

S-2 is independent of R-1 and R-2 and can run beside them. R-3 needs R-2 and
S-2. S-4 needs S-2, S-3 and R-3.

Prerequisites before Worker evidence is activated, that is before S-4 offers
`robust@v2`: R-1, R-2 and R-3 accepted. If the maintainer decides D11 the
other way, S-4 needs only S-2 and S-3, and R-1 and R-2 remain worthwhile on
their own for L10 and L11.

## 9. Regression tests

*Revised by the second inquiry.*

### 9.1 Routing and authority

*First inquiry, retained.*

- A Worker gate failure precedes any reviewer invocation: adapter call log
  shows no reviewer dispatch before a passing Worker observation.
- After a repair the full sequence runs again, in declared order.
- A passing gate leads to the independent broad review; `accept` still comes
  only from the reviewer.
- An agent cannot override a failure: `completed` plus `fail` takes the
  reserved route whatever `requested_route` says.
- The reserved route is absent from `permitted_route_keys`, the projected
  schema and the prompt header; requesting it stops with `reserved_route`.
- `blocked`, `failed` and escalation still stop before evidence routing.
- An evidence `error` or timeout still stops mechanically and is not routed.
- Focused review still resolves a prior Finding after a `correct` repair
  loop; the Finding is open and unchanged throughout the loop.
- No Finding is opened or modified by any evidence failure.
- Admission refusals: field on a review phase; both fields; unknown route;
  `complete` or `supervisor` target; target without the same evidence;
  no remaining agent route.

Second-inquiry note: the seventh item holds for a `stop` phase. For a
`reconcile` phase section 9.4 applies.

### 9.2 Bounded failure routes

*First inquiry, retained.*

- Persistent failure consumes one Hop per repair and ends in
  `awaiting_human_budget` with the route unapplied.
- Budget extension returns to the same phase; the next Hop receives the
  failed-gate context (S-3).
- Failure at the last Hop of a `correct` loop leaves open Findings open and
  completion impossible.

### 9.3 Evidence fidelity

*First inquiry, retained, with three additions.*

- Fail-fast order, per-command timeouts and the `not_executed` projection are
  identical on Worker Hops and review Hops.
- The archive and audit show the Worker Hop's observations and the applied
  reserved route.
- The prepared command identity (argv digest, executable fingerprint) cannot
  be altered by a Worker Hop.
- *Added:* a timeout ends the command's whole process group; a descendant
  that ignores the parent's death does not survive it.
- *Added:* timeout and signal Observations carry a bounded untrusted tail;
  the tail is never consulted by `evidence_verdict`.
- *Added:* `evidence_verdict` over every status and every prefix; a malformed
  Observation is `integrity_error` and never `inconclusive`.

### 9.4 Verdict and disposition

*Second inquiry.*

- On a `reconcile` phase a timeout leaves the Hop charged, unreduced and the
  Run `reconcile_required` with reason `hop_completion_pending`; no Finding
  delta is applied and no route is taken.
- The same input on a `stop` phase, and on every `v1` profile, produces
  today's stop reason byte-for-byte.
- A review Hop that timed out and is then resumed with passing evidence
  applies the reviewer's original Finding deltas and requested route, from
  the stored result, with no reviewer invocation.
- A resumed Hop whose evidence now fails takes the failure route.
- The attempt cap: the last permitted attempt, if inconclusive, reduces to
  the mechanical stop. A further `wfc resume` refuses by name.
- The cap survives a crash between two attempts.
- No path selects a route from an output tail, a signal number or a summary.
- A repair Hop that returns `blocked` stops the Run as today.

### 9.5 Crash and recovery matrix

*Second inquiry.* One test per cell. "Kill" is the engine process ended at
the named point; "raise" is an exception injected there. Target behavior is
for a `reconcile` phase.

| Point | Inject | Expected today (to be pinned by S-1) | Expected under the target |
|---|---|---|---|
| after the marker, agent running | kill | `interrupted`; resume is a no-op | unchanged |
| agent returns nothing usable | provider failure | uncertain Hop; quiescent class if clean | unchanged |
| after `hop_accepted`, before `git add` | kill | `interrupted` | `complete_accepted`; the commit is made by the Coordinator from the stored intent; adapter call count stays 1 |
| same, worktree then altered | kill, edit | `interrupted` | `refuse`: worktree differs from the plan |
| between `git add` and `git commit` | kill | `interrupted` | commit completed; exactly one commit |
| after `git commit`, before `commit_observed` | kill | `interrupted` | commit adopted on exact blob equality |
| same, but the commit carries different content under the same subject | kill, rewrite | `interrupted` | `refuse` |
| during an evidence command | kill | `interrupted` | attempt is unknown; sequence re-run as attempt 2 |
| during an evidence command, command still alive at resume | kill | `interrupted` | `refuse`: evidence process alive |
| during an evidence command | raise | uncertain Hop with a commit; refused | pending Hop; resumable |
| after a complete passing attempt, before the reduced `run.json` | kill | `interrupted`; the pass is lost | recorded attempt used; reduced once; evidence run count stays 1 |
| after the reduced `run.json`, marker present | kill | `interrupted` | `finish_reduced` (R-4 for `v1`); the route already applied is kept |
| after marker removal, before the evidence row | kill | evidence row missing | row republished from the journal |
| torn last journal record | truncate | not applicable | record treated as absent; the plan degrades to the previous stage |
| corrupt non-tail journal record | flip a byte | not applicable | `refuse`: journal corruption |
| `hop_accepted` digest does not match its payload | edit | not applicable | `refuse` |
| implementation identity changed before resume | swap | refused | refused, before any mutation |
| continuation launch fails after the intent is journaled | fail spawn | rolled back | rolled back to identical bytes |

Properties asserted across the whole matrix:

- The adapter is called exactly once per Hop id in every row.
- No row completes a Run without a durable passing attempt on the completing
  HEAD.
- Every refusal leaves `run.json`, the marker, the journal and Git
  byte-identical.
- `hop_used` never decreases and never counts one invocation twice.
- The consumer repository gains no commit other than the Hop's one trusted
  commit.

### 9.6 Replay and existing recovery

*First inquiry, amended.*

- Interruption after the marker and before the agent returns, on a gated
  Worker phase: quiescent class, resumable, unchanged.
- A `robust@v2` Run with repair Hops round-trips through
  `run_to_json`/`run_from_json` byte-identically and projects a deterministic
  checkpoint.
- The existing pre-slice replay fixtures and the lifecycle crash matrix pass
  unchanged, and the crash matrix is additionally parametrized over
  `robust@v2`.
- Resume under a changed implementation identity is refused.

Second-inquiry corrections to two first-inquiry items:

- "Interruption during evidence after a Worker commit: charged uncertain Hop
  with the commit, `reconcile_required`, quiescent recovery refuses by name"
  describes M1 on a `stop` phase. It remains a valid test there. Under M2 the
  expected result today is `interrupted`, and under the target it is the
  matrix above.
- "Interruption after the reduced Run is written and before the marker is
  removed: idempotent completion (`slice4.py:191-246`)" is true of the
  library function. No lifecycle path reaches it for a dead engine today.
  The test must be driven through `wfc resume`, which is what R-4 or R-3
  makes possible.

### 9.7 Compatibility

*First inquiry, retained, with one addition.*

- S-1 digests are unchanged after S-2, S-3 and S-4.
- `robust@v1` `implement` still projects an empty `evidence=` line and a
  `v1` gate failure still routes to `correction`.
- `simple@v1` failure still stops with
  `required_evidence_failed_without_route`.
- No self-acceptance: no `robust@v2` path completes without a reviewer
  `accept` and a passing sequence on the completing HEAD.
- *Added:* S-1 digests and every S-1 characterization of a `v1` reduction are
  also unchanged after R-1, R-2 and R-3; a `v1` Run's `run.json`, marker and
  checkpoint bytes are identical with and without the journal.

## 10. Maintainer decisions

### 10.1 First-inquiry decisions and their status

| # | Question | First-inquiry recommendation | Second-inquiry status |
|---|---|---|---|
| D1 | Option A with a reserved phase-level route, rather than B or C? | Yes | unchanged |
| D2 | New revision `robust@v2`, `robust@v1` frozen and still offered? | Yes | unchanged; `v2` gains one phase key |
| D3 | Self-loop on the Worker phase, or a dedicated repair phase? | Self-loop | unchanged |
| D4 | Do review phases keep in-Hop evidence in `v2`? | Yes, required for I7 | unchanged |
| D5 | Optional key in profile schema 2, or a new profile schema version? | Optional key | unchanged; applies to the second key too |
| D6 | Does an evidence `error` or timeout stay a mechanical stop? | Yes, unchanged | amended: yes for `v1` and for `stop` phases; on `reconcile` phases it stays a stop but is no longer terminal (D13) |
| D7 | A cap on consecutive repairs below the Hop budget? | No. If wanted later, derive it from Hop history, store nothing | unchanged; distinct from the evidence attempt cap (D15) |
| D8 | Project the bounded untrusted output tail into the repair prompt? | Separate decision; S-3 projects name, status and summary only | still open; R-1 records the tail in any case, and `wfc resume --preview` shows it to the human |
| D9 | A `simple@v2` with self-repair? | Not now; it changes the closed terminal Worker shape and result-contract selection | unchanged |
| D10 | When does the skill recommend `v2` over `v1`? | After S-4 is accepted and one real Run completed | amended: and after one real Run was resumed through the new class |
| D11 | Accept L5 for Worker Hops, and what reopens B? | Accept. Reopen on a recorded Run lost to an interruption during evidence, or a need to re-run evidence without an agent Hop | revised, below |

**D11, revised.** The question is now: is recovery from the accepted-result
point on (R-C: slices R-1, R-2, R-3) a prerequisite for offering
`robust@v2`?

- Second-inquiry recommendation: yes.
- The first inquiry recommended accepting L5. It did so on a model in which
  an interrupted evidence window always yields a charged uncertain Hop, and
  without the findings of 2.4 to 2.7. That recommendation is not relabelled
  here; it is the alternative the maintainer may still choose.
- If the answer is no: ship S-4 after S-2 and S-3, keep `evidence_inconclusive`
  out of the `v2` literal, and record L7 to L10 as accepted limits of `v2`.
- Routing option B stays closed either way. The need to re-run evidence
  without an agent Hop is met inside the Hop (4.5).

### 10.2 New decisions

| # | Question | Recommendation |
|---|---|---|
| D12 | Keep `reduce_result`'s order and separate at the Hop pipeline, rather than restructure the reducer? | Yes (4.4) |
| D13 | May a phase declare an inconclusive verdict resumable instead of terminal? | Yes, by `evidence_inconclusive: reconcile`, emitted by `robust@v2` only |
| D14 | Where do Hop facts become durable: a Coordinator-state journal, a rewritten marker, extra consumer commits, or Git refs? | An append-only journal in the run root. No consumer commit (4.6) |
| D15 | How is an evidence re-run started and bounded? | Only by an explicit `wfc resume`; at most three attempts per Hop, a Coordinator constant; no automatic re-run. Alternative for later: one automatic re-run, which the attempt ordinal already supports |
| D16 | After an interruption, use a complete recorded attempt, or always run the sequence again? | Use a complete attempt on the same HEAD; re-run only an incomplete or inconclusive one |
| D17 | Does Hop completion after an interruption also apply to `v1` and `simple@v1` Runs? | Not at first. Gate it by the profile key so that a `v1` Run's crash handling is unchanged; revisit after field experience |
| D18 | Do process-group handling and the tail for every non-pass apply to all programs? | Yes. They are engine fidelity, not program semantics; release-note them |
| D19 | May a human convert an inconclusive verdict into the declared failure route? | Not now. Trigger: a recorded Run that exhausted its attempts on a deterministic timeout |
| D20 | A declared "never repeat" attribute for evidence commands? | Not now. State the repeatability contract in the Commission documentation. Trigger: a real command that needs it |
| D21 | Ship the boundary interruption class (R-4) for every program? | Optional, later; it is cheap and provably safe but covers millisecond windows |
| D22 | Recover an engine death while the agent runs (rest of R-B)? | Defer. Trigger: a recorded long Run with open Findings lost that way. Needs a provider liveness record first |
| D23 | How is it established that no evidence process of the interrupted Hop is alive? | Decide in R-3's design. Candidate: evidence processes inherit the ownership lock, so the existing lock check refuses while any of them lives |

## 11. Out of scope and open points

*First inquiry, retained.*

- This plan was produced from source reading only; no test was run and no
  prototype built. S-1 is the first executable check of its claims.
- The repository content an evidence command reads (for example a Makefile
  inside the authorized scope) can be edited by a Worker under `v1` and `v2`
  alike. The independent broad review remains the control; this plan neither
  weakens nor strengthens it.
- The new document is not yet registered in any index or catalog; that is
  outside this Hop's scope.

*Second inquiry.*

- The same limit applies to this inquiry: source reading only. Every "today"
  cell of 2.5 and 9.5 is a prediction from code until S-1 pins it.
- No frequency was measured. The Evidence repository is outside this Run's
  sandbox. The recommendation on D11 rests on the mechanics of 2.4 to 2.7 and
  on what `v2` changes, not on an observed loss rate.
- Side effects outside Git, ignored paths and escaped descendants of a
  *provider* are the pre-existing trust-boundary gap the atomic-recovery
  record names. Hop completion extends no new trust to them: it reads no
  agent output after acceptance and invokes no agent.
- The exact journal file name, record field names, the engine-side entry for
  completing a pending Hop and the liveness mechanism are left to the design
  Hop of the slice that introduces each.
- This revision touches no index, no backlog record and no other document.
  The atomic-recovery record's Design section and the Semantic Model's state
  table will need to name the third class when R-3 ships; that is owed then,
  by that slice.

## 12. Proposed first implementation commission

*Second inquiry.* A proposal for the maintainer. This document authorizes
none of it.

**Slice S-1, extended: pin `v1` and characterize today's evidence and
interruption behavior. Tests only.**

| | |
|---|---|
| Why first | Every later slice claims to leave `v1` unchanged or to change a specific "today" behavior. Neither claim is checkable until today's behavior is pinned. It also turns the predictions of 2.5 and 9.5 into executed facts, and shows where this plan is wrong before any engine code moves |
| Program | `robust@v1`, with independent review |
| Scope | new files under `tests/unit/` and, if needed, new fixtures under `tests/fixtures/`. No file under `src/`, `scripts/` or `docs/` |
| Evidence | the repository's usual sequence: `format-check`, `lint`, `task-check` |
| Withheld | any source change; any change to an existing test; any new program or profile key |

Deliverables:

1. Golden SHA-256 digests of the compiled `robust@v1` and `simple@v1`
   profile, policy and component bytes for a fixed request.
2. Characterization of both `v1` evidence-failure paths: gate-review `fail`
   to `correction`; `simple@v1` `fail` to
   `required_evidence_failed_without_route`.
3. Characterization of `error`: a timeout and a signal on a gate-review Hop
   each end in `mechanical_preemption:` with no Finding delta applied, and
   `wfc resume` answers `refused_not_recoverable`.
4. Characterization of M1 after a commit: an exception during evidence yields
   a charged uncertain Hop carrying the commit, and resume refuses by name.
5. Characterization of M2 at four points, driven through the lifecycle with
   a fake engine (a new fixture; existing fixtures and tests untouched):
   agent running; commit landed with evidence
   pending; reduced `run.json` with the marker present; marker removed with
   the evidence row absent. Each is `interrupted` (or the classification the
   test discovers), and `wfc resume` changes nothing.
6. Characterization of observation fidelity: a timeout Observation has no
   stream facts and no tail; a timed-out command's descendant survives.
7. Characterization of L10: after the fourth M2 point the audit projects the
   gated Hop with an empty evidence list.

Acceptance: all new tests pass on the unchanged source; the existing suite is
untouched and green; each characterization names, in its docstring, the
section of this plan it pins and whether a later slice is expected to change
it. A characterization that contradicts this plan is a result, not a failure:
it is reported, and the plan is corrected before R-1 is commissioned.

The next Commission after it would be R-1 or S-2, which are independent of
each other.
