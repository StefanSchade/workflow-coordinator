# Evidence and reducer architecture: analysis and implementation plan

Standing: planning record for maintainer decision. It authorizes no
implementation, changes no contract and commissions nothing.
WorkItem: `WI-WFC-EVIDENCE-REDUCER-ARCH-001`, Hop `H001`.
Input: `wfc-evidence-reducer-initial-design.md` in this directory, read as a
proposal.
Verified against: base HEAD `1dee0e6`. Line numbers belong to that HEAD; where
they drift, the named symbol governs. No product code or test was executed;
every statement about behavior is from reading source and tests.

## 1. Result in brief

The proposal's diagnosis is correct. Its candidate remedy, an agentless
Coordinator evidence phase, is larger than the problem.

The Coordinator already runs the ordered, fail-fast evidence sequence inside a
Hop, after the agent's result is validated and its trusted commit has landed
(`vertical.py:434-437`). What is missing is only a *failure disposition for a
phase without a review*: admission refuses evidence on such a phase
(`operator.py:215-229`) and the reducer stops the Run if it meets one
(`reducer.py:2053-2067`).

Recommendation: add one optional, phase-level, Coordinator-reserved
`evidence_failure_route`, and ship a new closed program revision `robust@v2`
whose Worker phases carry the evidence sequence and route a failure back to
themselves. `robust@v1` stays frozen. No agentless phase, no new Hop kind, no
new Run state, no reducer restructuring.

Measured on the program's own topology, a Worker-caused lint failure costs
three Hops and one reviewer invocation under `robust@v2`, against five Hops
and three reviewer invocations under `robust@v1` (section 5.3).

## 2. Current model

### 2.1 How evidence reaches a routing decision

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

| Program | Phase | Role | Evidence | On evidence fail |
|---|---|---|---|---|
| `robust@v1` | `implement` | worker | none | not applicable |
| | `broad_review` | reviewer, gate | E | `correction` to `correct` |
| | `correct` | worker | none | not applicable |
| | `focused_review` | reviewer, gate | E | `correction` to `correct` |
| `simple@v1` | `implement` | worker | E | Run stops, `awaiting_human` |

Source: `commissioning.py:134-159`.

### 2.3 Limitations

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

## 3. Invariants every option must keep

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

## 4. Comparison

### 4.1 Options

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

### 4.2 Assessment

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

### 4.3 Recommendation

**A, with the reserved phase-level route taken from C, shipped as
`robust@v2`.**

It uses the one existing evidence execution site unchanged, including order,
per-command timeouts and the not-executed tail. It adds one optional profile
field and one reducer branch that no `v1` profile can reach. It keeps Hop,
budget, marker, archive and binding semantics exactly as they are.

Its honest cost is L5: Worker Hops gain an evidence window in which an
interruption is not same-Run recoverable. That class exists today for review
Hops and fails closed. It is recorded as decision D11 with a trigger for
revisiting B, not solved here.

## 5. Target design

### 5.1 The one new profile fact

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

### 5.2 Reduction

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

### 5.3 `robust@v2`

| Phase | Role | Evidence | Agent routes | Reserved failure route |
|---|---|---|---|---|
| `implement` | worker | E | `broad_review` | `evidence_repair` to `implement` |
| `broad_review` | reviewer, gate | E | `accept`, `correction` | as v1: `correction` |
| `correct` | worker | E | `focused_review` | `evidence_repair` to `correct` |
| `focused_review` | reviewer, gate | E | `correction`, `renew_broad_review` | as v1: `correction` |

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

### 5.4 Restart-stable failure context

The repair Hop must learn *which* gate failed after a restart (L3). Derive
the prior Hop's observations from the persisted execution-evidence document
(the legacy schema-3 attempt list every consumer Run writes,
`operator.py:797-852`) when the last attempt's `hop_id` equals the Run's last
Hop, instead of from the process-local variable. Project name, status and
summary as today. This is independent of 5.1 and also repairs L3 for
`robust@v1`; it changes no route.

## 6. Versioning and compatibility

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

## 7. Affected modules and interfaces

| Module | Change |
|---|---|
| `model.py` | `Phase.evidence_failure_route` |
| `serialization.py` | parse the optional key; structural validation of 5.1 |
| `operator.py` | third admitted shape in `_admit_evidence_disposition`; restart-stable prior observations (5.4) |
| `reducer.py` | reservation in `permitted_route_keys`; reserved-route refusal; failure-route lookup |
| `prompt.py` | header route list must use the same projection as `permitted_route_keys` (today it re-derives it, `prompt.py:135-143`) |
| `commissioning.py`, `frontdoor/request.py`, `frontdoor/plan.py` | `robust@v2` literal, tables, help text |
| unchanged | `evidence.py`, `vertical.py`, `slice4.py`, `persistence.py`, adapters, result schemas, role resources, `frontdoor/audit.py`, archive, journal |

Role resources stay byte-identical, so `RESOURCE_DIGESTS` does not move. The
Worker learns of its gates from the existing header line `evidence=<names>`.

Documentation owed with the code: Semantic Model "trusted evidence",
Technical Model "Reduction order" and "Evidence processing", the ADR's
enumerated program surface, Operator Manual evidence and troubleshooting
chapters, and the skill references `commission.md` and
`stops-and-evidence.md`, including the optional agent self-check note (S1).

## 8. Independently testable slices

Each slice is one Commission, lands alone and leaves the suite green.

1. **S-1 Pin `v1`.** Tests only. Golden digest of the compiled `robust@v1`
   and `simple@v1` profile bytes; characterization tests of both `v1`
   evidence-failure paths. No source change.
2. **S-2 Kernel fact.** Section 5.1 and 5.2 in `model`, `serialization`,
   `operator` admission, `reducer`, `prompt`. No program uses the field, so
   no offered program changes behavior. Proven with hand-built profiles.
3. **S-3 Restart-stable failure context.** Section 5.4. Independent of S-2.
4. **S-4 Program.** `robust@v2` literal and Front Door tables; fake-provider
   end-to-end paths; documentation and skill text.
5. **S-5, not planned.** Recovery of an interruption during evidence, or
   option B. Opened only by the trigger in D11.

S-2 and S-3 can run in either order; S-4 needs both.

## 9. Regression tests

Routing and authority:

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

Bounded failure routes:

- Persistent failure consumes one Hop per repair and ends in
  `awaiting_human_budget` with the route unapplied.
- Budget extension returns to the same phase; the next Hop receives the
  failed-gate context (S-3).
- Failure at the last Hop of a `correct` loop leaves open Findings open and
  completion impossible.

Evidence fidelity:

- Fail-fast order, per-command timeouts and the `not_executed` projection are
  identical on Worker Hops and review Hops.
- The archive and audit show the Worker Hop's observations and the applied
  reserved route.
- The prepared command identity (argv digest, executable fingerprint) cannot
  be altered by a Worker Hop.

Crash, replay and recovery:

- Interruption after the marker and before the agent returns, on a gated
  Worker phase: quiescent class, resumable, unchanged.
- Interruption during evidence after a Worker commit: charged uncertain Hop
  with the commit, `reconcile_required`, quiescent recovery refuses by name,
  no evidence is assumed and the Run cannot reach review without a recorded
  passing observation for that HEAD.
- Interruption after the reduced Run is written and before the marker is
  removed: idempotent completion, applied reserved route retained
  (`slice4.py:191-246`).
- A `robust@v2` Run with repair Hops round-trips through
  `run_to_json`/`run_from_json` byte-identically and projects a deterministic
  checkpoint.
- The existing pre-slice replay fixtures and the lifecycle crash matrix pass
  unchanged, and the crash matrix is additionally parametrized over
  `robust@v2`.
- Resume under a changed implementation identity is refused.

Compatibility:

- S-1 digests are unchanged after S-2, S-3 and S-4.
- `robust@v1` `implement` still projects an empty `evidence=` line and a
  `v1` gate failure still routes to `correction`.
- `simple@v1` failure still stops with
  `required_evidence_failed_without_route`.
- No self-acceptance: no `robust@v2` path completes without a reviewer
  `accept` and a passing sequence on the completing HEAD.

## 10. Maintainer decisions

| # | Question | Recommendation |
|---|---|---|
| D1 | Option A with a reserved phase-level route, rather than B or C? | Yes |
| D2 | New revision `robust@v2`, `robust@v1` frozen and still offered? | Yes |
| D3 | Self-loop on the Worker phase, or a dedicated repair phase? | Self-loop |
| D4 | Do review phases keep in-Hop evidence in `v2`? | Yes, required for I7 |
| D5 | Optional key in profile schema 2, or a new profile schema version? | Optional key |
| D6 | Does an evidence `error` or timeout stay a mechanical stop? | Yes, unchanged |
| D7 | A cap on consecutive repairs below the Hop budget? | No. If wanted later, derive it from Hop history, store nothing |
| D8 | Project the bounded untrusted output tail into the repair prompt? | Separate decision; S-3 projects name, status and summary only |
| D9 | A `simple@v2` with self-repair? | Not now; it changes the closed terminal Worker shape and result-contract selection |
| D10 | When does the skill recommend `v2` over `v1`? | After S-4 is accepted and one real Run completed |
| D11 | Accept L5 for Worker Hops, and what reopens B? | Accept. Reopen on a recorded Run lost to an interruption during evidence, or a need to re-run evidence without an agent Hop |

## 11. Out of scope and open points

- This plan was produced from source reading only; no test was run and no
  prototype built. S-1 is the first executable check of its claims.
- The repository content an evidence command reads (for example a Makefile
  inside the authorized scope) can be edited by a Worker under `v1` and `v2`
  alike. The independent broad review remains the control; this plan neither
  weakens nor strengthens it.
- The new document is not yet registered in any index or catalog; that is
  outside this Hop's scope.
