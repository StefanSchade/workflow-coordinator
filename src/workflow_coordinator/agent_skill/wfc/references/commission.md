# Commission authoring

Distils Operator Manual chapter 2,
[Commission authoring](https://github.com/StefanSchade/workflow-coordinator/blob/v0.1.0b4/docs/operator_manual/ch02_commissioning/02_authoring.adoc)
at this skill's release tag.

## Task document

A task document is `# title` / body / `Acceptance` / `Withheld authority` / `Default escalation`,
written outside the repository (a sibling scratch directory keeps the working tree clean). Prepare a
long draft in a persistent scratch directory, not under `/tmp`: a Commission's durable form is the
committed bundle under `.wfc/governance/`. `wfc plan` and `wfc run` read the Consumer Request's
`guidance.path` from Git history at a pinned commit, never from the working tree, so the guidance
file must already exist and be committed before planning.

Every versioned input is read from Git, not the working tree: `wfc run` commits the compiled bundle,
then re-reads the Consumer Request, the Consumer Config, every compiled file (work item, profile,
policy, components, task) and the guidance at that Commission commit -- the guidance also at its
own pinned `source_commit` -- and refuses unless all of them match. The Consumer Config must
therefore be committed there: an untracked or ignored working-tree copy (under `tmp/`, say) passes
authorization, then fails post-commit verification as `inconsistent`, lifecycle already spent.
Neither the task document nor the emitted request is yours to commit: both are authored outside the
repository (`wfc run --request`), and the bundle `wfc run` commits carries their compiled form.

## `wfc plan` preview

Entirely read-only: no project command, provider, Commission write or Git
mutation.

```shell
wfc plan task.md --repository . \
  --scope src \
  --commission-id example-001 --work-item-id WI-EXAMPLE-001 \
  --authority-source "Repository owner authorizes this bounded task." \
  --program simple@v1 \
  --persona worker="Bounded worker persona." \
  --evidence-command lint --evidence-argv LINT_ARGV_TOKEN \
  --evidence-timeout 120 \
  --evidence-command task-check --evidence-argv TASK_CHECK_ARGV_TOKEN \
  --guidance-path .wfc/governance/repository-policy.md
```

`--scope` is repeatable: a bounded, file-exact (or deliberately directory-scoped) mutation boundary.
Under `bubblewrap` an absent scope entry authorizes exactly one regular file, not a directory tree:
to let a Worker fill a new directory, create the directory in the repository first and name it, or
name the files. `--program` is `simple@v1`, `robust@v1` or `robust@v2` (`direct@v1` is withheld).
`--persona` is repeatable, one per required program role. `--durable-artifact PHASE=PATH` is
`robust@v1`/`robust@v2` only. `--execution-default FIELD=VALUE` (Run-wide) and `--execution-override
PHASE.FIELD=VALUE` (one phase) adjust a binding field; `setup.md` holds precedence and shape, with
the same one-adapter/`--executable` rule at launch.

The evidence flags declare an **ordered sequence of named commands**:
`--evidence-command NAME` opens a gate, and the `--evidence-argv TOKEN`
(repeatable, one token per flag) and optional `--evidence-timeout SECONDS`
(default 900, maximum 1500, **per command**) that follow belong to it. Tokens
given before any `--evidence-command` belong to an implicit first gate named
`task-check`, so a single `--evidence-argv` pair alone still means what it
always did. `wfc plan` prints the gates in order with the worst-case total.

## `wfc request`: emitting the Consumer Request

`wfc request` takes exactly the same task document and flags as `wfc plan`, plus an explicit
`--output PATH`, and writes the Consumer Request YAML `wfc plan` would preview -- byte for byte the
same request-construction path, so the two commands' projected digests are always identical for
identical inputs. The following is a fragment, not a complete command line: repeat every flag of
the `wfc plan` call above, with `request` in place of `plan`, and add the output path.

```text
wfc request task.md --repository . ... --output ../wfc-scratch/request.yaml
```

Refuses, before any write, either file: an existing destination (pass `--force`) and one inside this
repository's worktree (pass `--allow-inside-repository`) -- an uncommitted file would dirty the
clean tree `wfc run` requires. It authorizes nothing; its closing line restates that scope, program,
personas, Hop budget, evidence commands and `authority_source` are this operator's own judgement,
merely carried. The previewed envelope is not in the request: beside it, `request.execution.yaml` holds
the accepted bindings; `wfc run` compares them, never consumes them, and refuses a difference
(`refused_drift`) -- repeat the flags or re-emit with `--force`. `--accept-execution-change` and
`--no-execution-expectation` are the maintainer's, never yours unasked; without the file nothing is
compared, and a hand-appended `context_view` leaves it valid. `wfc run --request PATH` re-reads the
request, re-parses it under the closed schema and re-digests it as it would a hand-authored one.

## What each phase sees: `context_view`

Context Sculpting (Operator Manual ch02, *Commission authoring*; ch03, *Controlled development
execution*): under `boundary: bubblewrap` only, a Commission may narrow per phase what an agent can
*read* through its filesystem view; never what it may write. No `wfc plan` or `wfc request` flag
exists: write the key into the Consumer Request YAML `wfc run --request` reads -- by hand, or
appended to the file `wfc request` emitted. `wfc plan` cannot preview it, and the Commission digest
`wfc run` prints then differs from the one `wfc plan` printed (the envelope digest does not).

```yaml
context_view:
  - path: docs/archive
    state: retrievable
    reason: inactive provenance, read on demand
  - path: docs/reviews
    state: hidden
    phases: [broad_review, focused_review]
  - path: docs/reviews/README.md
    state: visible
    phases: [broad_review, focused_review]
```

* **States.** `visible` (the default); `hidden`: out of the view, served by nothing; `retrievable`:
  out of the view, and the phase's read-only `wfc_retrieval` tools (`context`, `list`, `find`,
  `search`, `outline`, `read`) serve its *committed* content at the Hop base -- never uncommitted
  or ignored files, and an earlier Hop's commit only from the next Hop on. No `editable`: writing
  comes only from `scope` and `durable_artifacts`. Literal repository-relative paths, at most 64
  entries; `phases` names executing phases (default: all); `reason` is shown, never prompted.
* **Resolution.** The longest declared path containing a path decides. A phase's write grants stay
  visible and writable at exactly their extent; its new durable artifact in a masked directory
  becomes a creation grant for that one file.
* **Refusals.** `wfc run` prints `context_view by phase` and refuses by name before authorization,
  lifecycle unconsumed: a `direct` Run (`context_view_requires_bubblewrap`); `hidden` in a phase
  whose `git_read` is active (`hidden_path_readable_through_git_read`; `git_read.phases` is the
  maintainer's configuration); a `hidden` or `retrievable` path at or inside that phase's write
  grant (`view_declaration_inside_write_grant`); an absent or symlinked path; for `retrievable`, an
  unmet host prerequisite (those of `git_read`, `setup.md`) or served paths over the snapshot
  limits (40,000 entries, 128 MiB).
* **Not confidentiality.** `hidden` closes only WFC's own channels inside that Hop (view,
  retrieval, Git). The task text is an information channel: task, personas, guidance and Findings
  reach the agent regardless, and the compiled task sits in every checkout -- never name there what
  a phase must not see. Copies in visible files, the network and other phases are not covered;
  `git_read` also reads `retrievable` content. Gates run on the host and see everything; keep
  visible what the agent's own build, test and documentation tools read.
* **Not offered** (capability gaps CG-1 to CG-5, `FTR-WFC-CONTEXT-SCULPTING`): a restriction inside
  a write grant -- split the grant or list files (CG-1); a write allowlist inside a writable
  directory (CG-3); patterns (CG-4); a restricted view without `bubblewrap` (CG-5). CG-2 is solved
  only for a phase's own new durable artifact.

## Commission-authoring rules

* **Verify, do not inherit.** Check each claim about a shipped file (what a
  text says, a test asserts, a default is) against the actual file before
  writing it into a task document: an inherited premise can be stale or
  wrong, and the Commission adopts the error.
* **Check the basis document's baseline.** When the basis document names a
  base commit or comparison point, compare it with the current integration
  branch before commissioning and state any drift in the task text: a stale
  basis can carry claims the repository has outgrown.
* **A temporary scope-ceiling entry and its pinning test move together.**
  If a task needs a maintainer-granted temporary entry in
  `.wfc/config.yaml`'s `work_item_scope_ceiling`, and the repository has a
  test asserting the exact committed ceiling list, state in the task that the
  test must be updated in the same worktree-local base commit -- otherwise
  the next Run's baseline probe fails before any provider runs.
* **State the commit mechanics explicitly.** Remind the Worker in the task
  text: no `git add`/`git commit`/other Git mutation -- report a
  `CommitIntent` instead, its `subject` one Conventional-Commit line
  (`feat(x): SUMMARY`). The Coordinator appends `[WI-.../H00N]` and writes
  the `WFC-` trailers; a subject already naming both ids stays unchanged.
* **A note is not an escalation.** A `CommitIntent` is permitted only with a
  clean disposition -- no escalation, no `scope_changed`, no `requires_human`;
  combined with any of them it stops the Run mechanically before task-check
  and review, and the candidate then needs salvage and a successor. Say in
  the task text that a stale or out-of-scope statement the work uncovers is
  reported as a note in a `completed` result. Stating this is necessary
  preparation, not a proven remedy -- a Worker may still combine them; expect
  the stop and work it through `stops-and-evidence.md`'s recovery table
  rather than treat repeating the instruction as having fixed it.
* **Say who runs what.** The Coordinator runs the declared evidence commands
  after the Hop: say so, and that the Worker neither runs a gate whose tool
  its view lacks nor reports `blocked` for one. Name the format, lint, build
  and test commands the Worker runs before it reports, and that a Reviewer
  verifies in its own work area; both report results as untrusted
  observations.

## Scope and the scope ceiling

Every scope path must equal, or sit strictly beneath, a path already named
in `.wfc/config.yaml`'s `--scope-ceiling`; a root-level file must be listed
individually, never implied by a sibling directory. A Commission that moves
or deletes many files must list every directory or file holding a link into
the moved paths -- an unlisted consumer stops the Run after the work is
done. Derive that list mechanically: search the repository for the statement
or path the work retires, before launching. The same tracing applies to a
behaviour change that is not a move or delete: search for every caller and
coupled test the change affects, not only a retired phrase or path, before
fixing the scope. A change to what a parser accepts or what a pinned digest
or golden output covers also moves the tests and fixtures pinning it: scope
them, or the Worker stops in its first Hop, rightly refusing to patch a
digest to fit. A change of dependencies puts the lockfile in scope.

Governance is readable, never writable, from inside a Run: the bundle, the
policy and the guidance file are in every Hop's checkout, but compilation
refuses a scope path at or inside the governance directory or the guidance
path, and admission refuses a phase whose authorized scope overlaps the
policy's governance paths. Changing governance is the maintainer's own commit.

## Program and model choices

`simple@v1`: a sole Worker self-checks and the Coordinator runs the evidence
sequence; no independent review/correction loop. `robust@v1`: fresh
independent review and, when warranted, correction and renewed broad review.
`robust@v2`: like `robust@v1`, but `implement` and `correct` each also run
the evidence sequence; a failure there routes into a bounded,
Coordinator-reserved repair Hop of the same phase (never a route you request,
and charged against the Hop budget like any Hop -- size it for that) before
any reviewer runs, and a check that could not answer (a timeout or a signal,
not a clean failure) leaves the Hop pending for an explicit `wfc resume`
rather than stopping it (`stops-and-evidence.md`). Prefer `robust@v2` once
the repository's own deterministic gates are a signal the Worker should meet
before the reviewer, not only after it. For small, low-risk tasks, consider
`simple@v1` and inexpensive models as a starting point. Justify proposing
`robust@v1`/`robust@v2` or expensive frontier models by the task's risk,
complexity or assurance needs. Keep the human-authorized program and model
bindings unless the human authorizes a change. A phase's `access` and
`max_budget_usd` are such bindings: `wfc plan` shows them.

## Hop budget

`max_autonomous_hops` is a bounded *worst-case safety ceiling*, not an
estimate of expected Run length -- the single most commonly misapplied
piece of operator judgment. A too-tight ceiling converts healthy
review/correction convergence into an unnecessary `awaiting_human_budget`
stop. Such a Run can be continued in place with `wfc extend-budget`, but
only on the maintainer's explicit instruction in the current session --
already given counts, a launch never substitutes for it -- and within its
bounds (at most four Hops per call, in total at most half the ceiling this
Commission admitted) -- *an agent never extends a budget on its own*
(`stops-and-evidence.md`). Plan the ceiling so you never need it.

Budget from convergence actually observed in this repository -- its own
operator notes are where such figures belong -- not from the expected count,
and widen the ceiling for a shape that has historically needed it (a
retire-heavy change that removes a mechanism, its tests and the statements
about it across documents). A figure measured once is an observation, not a
rule.

## Qualifying a new environment

Boundary and environment are stable, versioned repository facts -- `boundary:`
and the committed hook change only by the maintainer's own commit -- while
scope, program and Hop budget are each Commission's own human-authorized
grant. Widening either needs express authorization; a task declares no
grant, and read-only development resources come only from the committed
`development_environment` (`setup.md`). Under `bubblewrap` a Hop's writable
paths are derived from its authorized scope alone (besides its fresh
per-invocation areas outside the repository); under `direct` nothing is
confined and the post-Hop scope check is what holds the work inside it. `direct`
is chiefly a debugging option or a deliberate special case, not the native
provider sandbox: read the boundary lines of `wfc plan` (mode and source) before
launching, and report an unwanted `direct`, never edit the config.

For a first setup, or after a material boundary or toolchain change,
*consider proposing* -- a recommendation, never an admission step -- one
bounded `simple@v1` Commission whose work is a real provider invocation
attempting the operations the maintainer picked as representative, recording
what each needed and under what conditions. It qualifies only what it tried:
no perfect isolation, no automatic qualification of an untried stack.

## The evidence commands and their baseline probe

A Commission declares an **ordered sequence of named trusted commands**, each
with its own timeout (the sequence's worst case is the sum). **The sequence must
be the repository's own deterministic gates, not only its tests, cheapest first**
-- typically a linter, then a formatting check, then the test suite, plus any
gate covering the artifacts this Commission writes (a documentation render). The
repository names them (build files, CI configuration or committed operator notes,
`setup.md`); this skill does not. Take the list from there, not the example
above; paste a repository command's flag output rather than retyping it. They
run in the declared order and stop at the first failure, which the diagnostic
names, so a lint residue costs one cheap gate instead of a test suite. A
tests-only sequence can pass every Hop and review while a lint-only defect (an
unused import left by a removal) goes undetected: no test runs the linter, and
reviewers are no substitute for a cheap deterministic check. One conflated
command (an aggregate target or wrapper script) is still admitted as a
one-element sequence, but it reports one exit code for every gate and cannot
fail fast at the cheap one.

The identical sequence runs as a mandatory baseline probe before any provider
starts. Every command must already be committed. A failed, missing or timed-out
command, or a tree mutation, yields `refused_probe` and consumes the lifecycle.
A non-zero exit prints a bounded, untrusted stdout/stderr tail. Correcting a
missing input or misplaced scratch directory and retrying in a fresh checkout
is ordinary preparation. See `stops-and-evidence.md` for the full table.

## Launch readiness

Before the first `wfc run` in each checkout, check every prerequisite you can without consuming its
lifecycle. Use the actual launch shell, permissions and environment. Use the same absolute installed
`wfc` for status, preview and launch. Resolve failures under existing authorization before launching.

1. In the checkout root, source `launch-env.sh`. Check `PATH`, writable external `TMPDIR`,
   hook inputs, `git status --porcelain` (empty), *Git identity and filters* in `setup.md`,
   and `wfc status --repository .` (`no_lifecycle`).
2. Check `--version --json` against the Runtime used for the authorized preview. Repeat `wfc plan`
   with the request inputs and launch overrides here. Match the authorized envelope digest and
   effective adapter, model and reasoning by phase.
3. Explicitly match `--executable` to the effective adapter (`codex` for `codex_cli`, `claude` for
   `claude_cli`). Verify wrappers target that CLI. Resolve the name with `command -v PROVIDER` or
   check the explicit path with `test -f "PROVIDER_PATH" && test -x "PROVIDER_PATH"`. Run its
   `--version`, confirm existing authentication without inspecting credentials, and follow *Tool network* in `setup.md`.
4. Resolve the declared evidence tools. Run each exact argv in plan order. Require exit `0`,
   unchanged `HEAD` and a still-clean tree.
5. If enabled, complete *Bubblewrap readiness* in `setup.md`.
