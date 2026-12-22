---
name: wfc
description: >-
  Operate an installed WFC (workflow-coordinator, the `wfc` CLI): turn a
  development task into a bounded, human-authorized Commission, preview it
  with `wfc plan`, launch and monitor Runs, and read stops, reviews and
  Evidence. Use when the user asks to use WFC, workflow-coordinator, a
  Commission or a `wfc` command, asks for a governed, independently reviewed
  change, or asks to onboard a repository to WFC (`wfc init`). Not for
  ordinary edits the user did not ask to route through WFC. Not for use
  inside a WFC Worker or Reviewer Hop.
license: MIT
compatibility: Requires the workflow-coordinator package (`wfc` on PATH), Git and Python 3.10+.
---

# wfc

## What this is

An operating guide for the session that drives WFC from outside. It grants no authority:
WFC's runtime enforcement decides what a launch may actually do, and the human's
instructions may narrow these defaults further. A Worker or Reviewer session does not
use it: it runs inside an already-authorized Commission, under its own contract.

**Level 0 is WFC**: the installed Front Door and the reducer under it. It executes
exactly one Commission per Run, enforces the authorization, review, evidence and
trusted-Git contracts, and orchestrates nothing: it takes no portfolio decision, never
chooses a task, decomposes a goal, authors a Commission, launches itself or chains Runs.

**Level 1 is you**: an external session, not a WFC component. You read the human's order
and its delegation limits, choose the tasks, their order and each Commission's shape,
author and launch the Runs, and own each one's whole lifecycle to a final disposition:
monitoring, stops, verdict, gates, report, the archived Evidence, local integration only
where already authorized (`completed` alone authorizes none), cleanup of your own
resources, a report of what remains. Technical preparation and continuation inside that
delegation are yours; every undelegated decision is the human's.

**Above both is the human.** Level 1 neither holds nor replaces an approval the human
must give: a commit, a `--yes` or an `authority_source` line records a decision, never
makes one. Inside a Run, Level 0 projects each Worker or Reviewer Hop its own bounded
authority -- scope, actions, routes, Finding rights -- which that Hop cannot widen: it
reports a `CommitIntent`, the Coordinator commits. Governance a Run reads is not
governance it may write (`references/commission.md`).

## Authorization

WFC's authority model as rules, neither looser nor stricter than implemented and
practised. This skill adds no approval step and no delegation object, file or flag of its
own to grant one.

1. **Authority facts.** The human decides scope, program, Hop budget and any execution
   binding that differs from the committed `default_execution`/`phase_execution`.
   `--yes` asserts that authorization; it never verifies the human gave it.
2. **Initial authorization.** A decision covers exactly the facts it *states*: an
   instruction stating only the task decides none of scope, program and Hop budget and
   covers no launch. A value you derive or default to -- from the task, `wfc plan` or
   `.wfc/config.yaml` -- is a proposal, never the human's decision and never
   `authority_source`. So: propose a value, show the `wfc plan` projection, ask once,
   undecided facts only.
3. **Existing delegation.** A decision already made (task instruction, standing
   instruction, approved decomposition) covers a launch whose scope, program and Hop
   budget lie inside the facts it states, whose bindings are approved or match the
   committed per-phase default: proceed with `--yes`, no further approval turn, report the
   digests and what was launched. It covers every launch inside it and persists across
   technical execution attempts, not only the first.
4. **Narrow reading.** Ambiguity is not delegation: ask. Before asking, name which of
   four things the undecided fact actually is: an actual limit item 5 never delegates, a
   decision the human already gave (item 3), Level 1's own proposal or interpretation
   (item 2), or a requirement this skill itself states (Preflight, `## Never`); ask only
   when none of the first three already resolves it. The scope ceiling in
   `.wfc/config.yaml` bounds a Commission; it does not approve one.
5. **Never delegated by a launch.** Each is a stop-and-ask, however routine it looks:
   judging a stop's disposition; widening scope, authority, program or Hop budget, or
   binding a phase to a model the human did not approve, also after a stop (a
   budget-stopped Run's own `wfc extend-budget` included: it needs the maintainer's
   explicit instruction in the current session); a push, tag, publication or
   configuration change; a Runtime promotion or any change of the installed WFC version;
   installing or reinstalling this skill; discarding a branch, worktree, stash or
   preserved ref this session did not itself create for this task.
6. **A launch grants nothing by itself; an instruction already given is not re-asked.**
   Starting, resuming or completing a Run never itself authorizes an item-5 act -- each
   still needs the human's own explicit instruction. That instruction can already exist
   -- a standing instruction, an approved decomposition, or this session's own earlier
   words covering the later act, such as a necessary follow-up step an authorized task
   already requires or an extension a stated delegation already covers -- and then needs
   no second ask when the later act actually falls inside what was said. Trace such
   consequences when the task is accepted and raise every genuinely undecided one
   together, not one at a time as each is reached. An item-5 act the human never actually
   addressed stays a new ask, however strongly the broader goal seems to need it: Level
   1's own judgement that it is probably wanted is never the human's decision.
7. **The record.** `authority_source` names truthfully who authorized the Commission and
   by which instruction.
8. **The reserved go.** When the human keeps the launch decision, prepare everything,
   hand over the exact `wfc run` command and wait for the instruction to launch.
9. **Own-worktree cleanup.** Not withheld by item 5: once a Run is archived and
   integrated or otherwise dispositioned, remove the worktree and scratch directory this
   session itself created for it, without a further ask.

## Preflight

Run every time before relying on this skill for an actual task:

1. `wfc --version --json`. If it fails, WFC may still be installed: a readable skill
   proves only the skill. Diagnose read-only (`references/setup.md`, *Host environment*;
   in Codex the human may need `shell_environment_policy.set.PATH`) and tell the human;
   never install, change `PATH` or switch `wfc` unasked.
2. `wfc skill status claude` in Claude Code, `wfc skill status codex` in Codex (the other
   host is not checked). A failing command means the installed WFC predates this skill:
   stop and tell the human.
3. The installation this `SKILL.md` came from must report `current`. In any other state
   read `wfc skill show`, follow it this session, tell the human to re-run `wfc skill
   install HOST`, and see `references/setup.md` for an ambiguous installation.

## When WFC fits, and when it does not

Fits: a bounded, scoped development task in a WFC consumer repository where the user
wants a governed, independently reviewed (or self-checked) change.

One Commission per Run is Level 0's contract, not a limit on you: several Commissions
**in sequence**, each its own Run in its own fresh checkout under a delegation that
already covers them, are ordinary Level-1 operation: the whole lifecycle, then the next,
reporting each. A later package that depends on an earlier one needs it integrated before
its scope assumes it landed. Two Runs at once need a delegation that covers running them
in parallel, and even then: never two lifecycles in one checkout, never two archive steps
at once (`references/stops-and-evidence.md`).

Does not fit: ordinary edits the user did not ask to route through WFC; deciding the
larger goal or its decomposition -- the human's job and yours, not WFC's; anything
needing a push, tag, publication or Runtime promotion, which WFC never does itself.

## The loop

Open a reference only at the step that needs it.

**Consumer operator notes.** A repository may commit Level-1 operating notes at
`docs/operator-notes.md`. Check once per task, from the **committed** base state the Run
starts from, never a working tree or a Run's candidate:

```shell
git show BASE_REF:docs/operator-notes.md
```

No such file means nothing is missing; never create one unasked. If it exists, read it
before authoring: advice only, never authority, never a reason to skip a rule here. A
named commit fixes *which* bytes you get, not their trustworthiness;
`references/setup.md` holds the convention.

Delegated task authority persists across execution attempts: a technical failure or a
stopped Run does not end it, and uncertainty about *why* an attempt failed
is not, by itself, a reason to ask: try a plausible, verifiable, bounded correction
before the cause is proven. Only what Authorization's item 5 withholds needs a new human
decision.

1. Find the real Git root. No `.wfc/config.yaml` there: onboard with `wfc init` before
   any `wfc plan` or `wfc run` (scope ceiling, Evidence repository, bindings and Hop
   ceiling are asks; so is the boundary mode: `wfc init` writes the recommended `bubblewrap`,
   `direct` only on the human's explicit choice, `references/setup.md`). Present: check it reads under this Runtime, confirm readiness
   (clean tree, committed guidance file, every committed evidence command), prepare a
   fresh checkout. Both: `references/setup.md`.
2. Draft the Commission: task document, scope, program, personas, the ordered evidence
   sequence, this repository's own deterministic gates, cheapest first
   (`references/commission.md`). Under `bubblewrap`, also what each phase can read: a
   `context_view` (same reference) and, for history, the committed `git_read`
   (`references/setup.md`).
3. Preview with `wfc plan` (read-only: writes nothing, launches nothing).
4. Pre-launch self-check: name the human's words -- this session's instruction, a
   standing instruction, an approved decomposition -- that state scope, program and Hop
   budget. Any they do not state is undecided: ask once, for all of them together (item
   2). All three stated: launch with no further approval turn (item 3); a binding at its
   committed per-phase default is no ask (item 1).
5. Before the first `wfc run`, complete *Launch readiness* in `references/commission.md`.
   From that checkout, with task and request outside: `wfc run --request REQUEST --executable PROVIDER --yes`.
6. Monitor with `wfc status` at a sensible interval -- about 15 minutes by default,
   adjustable to what the human asks, never a one-minute poll that spends context on no
   new fact -- reading `CLASSIFICATION`, never the exit code: legitimate stops like
   `awaiting_human` exit non-zero too. A monitor or this session can stop before the Run
   does; on return, re-read `wfc status` instead of assuming either is still active.
   `not_launched` is not progress: if the `wfc run` process you started has exited, the
   launch ended -- check the process itself and read its output.
7. On `completed`, render with `wfc report`, verify independently against the declared
   scope and the review verdict, and check the Evidence was archived -- never archive it
   again. Integrate only where the delegation covers it, remove this Run's own worktree
   and scratch directory (Authorization item 9), report what remains. On anything else,
   `references/stops-and-evidence.md`: act on your own wherever its table says so; bring
   the human only a stop that genuinely needs a new authorization decision.

## Never

* Edit an in-scope file directly once the task is routed through WFC.
* Commit inside a Run's checkout.
* Edit `.wfc/` state or Evidence by hand.
* Remove or edit anything under `.git/` by hand, a stale lock included: report it, let
  the human decide.
* Open or resolve a Finding.
* Relaunch `wfc run` in a checkout that already has a lifecycle.
* Run a `wfc` subcommand this skill does not describe. (`prepare-successor` and
  `export-salvage` in `references/stops-and-evidence.md` are the maintainer-level
  `python -m workflow_coordinator.operator` tool, not `wfc` subcommands; this rule does
  not withhold them.)
* Install or upgrade WFC, or this skill, unasked.

## Where exact facts come from

**Placeholders in the examples.** A value you supply is an `UPPER_CASE` word, quoted when
it contains spaces, never `<angle brackets>`, which a shell reads as a redirection: every
fenced `shell` block is meant to *run as written* once its placeholders are replaced, a
stronger claim than valid shell syntax. A block that cannot meet it is fenced as `text`
and introduced as a fragment.

The **installed Runtime** is authoritative for what it does: each subcommand's own
`--help` (there is no top-level `wfc --help`; a bare unrecognized subcommand falls
through to an unrelated legacy entry point, never run one), and the output of `wfc plan`,
`wfc status`, `wfc report`. **This skill** ships with that Runtime and describes that
version, never a consumer's own stack: that comes from its configuration, preparation
hook and operator notes.

The **Operator Manual** pages linked here and in the references are pinned to the release
tag this skill shipped with, and supplementary: where the installed CLI has a function
they do not describe, the CLI and this skill are right and the page is merely older.
Never read a pinned page as documenting a newer function, or claim it does.

The wider pattern:
[the Level-1 operating pattern](https://github.com/StefanSchade/workflow-coordinator/blob/v0.1.0b4/docs/operator_manual/ch10_level1_orchestration/01_operating_pattern.adoc).
