# Setup

Distils Operator Manual chapter 9, [consumer quickstart](https://github.com/StefanSchade/workflow-coordinator/blob/v0.1.0b1/docs/operator_manual/ch09_consumer_quickstart/01_quickstart.adoc), as released with v0.1.0b1.

## Prerequisites

Nothing here assumes a language or build tool: WFC runs the commands the repository declares.

* Git, with a completely clean working tree -- `wfc run` refuses a dirty
  one -- and a `TMPDIR` outside that working tree.
* An already-installed, already-authenticated provider CLI for the adapter
  in use: `codex` for `codex_cli`, `claude` for `claude_cli`.
* The repository's own check commands, already committed, each exiting `0` on
  today's clean tree without changing anything -- `wfc run` executes them
  verbatim, in order, as a mandatory baseline probe and as the declared evidence.
* A Git identity in real Git configuration, and no content filter (Git LFS
  included) reachable from the repository -- see *Git identity and filters*.

## Install and version discovery

WFC itself is a Python package -- a fact about the Runtime, not about any
repository it operates on. Install it in its own virtual environment, outside
every consumer repository's working tree.

```shell
python3 -m pip install 'workflow-coordinator==0.1.0b1'
wfc --version --json
```

The exact pin installs this pre-release deliberately: a plain
`pip install workflow-coordinator` does not. `--version --json` reports the
implementation identity. If `wfc skill status HOST` leaves unclear which
installation this skill was loaded from, proceed only when every installation
not `absent` is `current`; else read `wfc skill show`.

## Host environment: tool `PATH` and tool network

Separate preconditions: (A) this skill is installed for the host; (B) the WFC
package is installed, preferably in its own virtual environment (executable
`bin/wfc`); (C) the right Runtime is reachable from the **tool shells** you
run commands in, by their effective `PATH`. Reading this file proves only (A).

**Tool `PATH`.** `wfc: command not found` does not show that WFC is not
installed. Diagnose read-only and report; install, change and switch nothing:
compare `command -v wfc` with `bash -lc 'command -v wfc'`, and `echo "$PATH"`
with `bash -lc 'echo "$PATH"'` -- a login shell may rebuild `PATH` -- and see
whether the environment's `bin` directory (`VENV_BIN`) is in each. A successful
preflight in one shell proves nothing about the next: whoever starts further
shells or subprocesses answers for their environment. Select the accepted
Runtime by its absolute installed `wfc`, never a bare `wfc` that could resolve
to an unrelated or editable install. Codex's shell-environment policy may need
`PATH` passed explicitly; the human starts the host that way:

```text
export PATH="VENV_BIN:$PATH"
codex -c "shell_environment_policy.set.PATH=\"$PATH\""
```

**Tool network.** A passing preflight proves no provider environment: a
provider Run also needs a valid Consumer Config and bindings, the provider
executable and its resources, and network access to the provider from where
the Run is *actually launched*. A host tool sandbox can block that for the
provider WFC starts (a first Hop failing with `EAI_AGAIN`, for one).

* Check the network before a billed Hop or on the first matching error, from
  the launching shell: `getent hosts PROVIDER_HOST` (the provider CLI's API
  host; for Claude Code `api.anthropic.com`). No answer, while it resolves
  outside the tool sandbox: the sandbox blocks the provider -- report, do not
  launch; never blindly repeat a charged Hop (`wfc status`, `stops-and-evidence.md`).
* Change no sandbox or network permission without authorization. Where the
  host restricts the network, examine an explicitly authorized grant as
  narrow as possible, limited to the WFC invocations. For Codex as Level-1
  operator, authorized WFC calls outside its tool sandbox may be preferred:
  WFC has its own authority, Git, Evidence and Execution Boundary contracts.
  That is not a release of all shell actions; no blanket release is advised.
* `boundary: bubblewrap` protects the Level-0 providers only where enabled
  (the default is `direct`) and effective, never against the Level-1
  operator's own actions.

## `wfc init` and configuration

No `.wfc/config.yaml` at the Git root: an uninitialised consumer -- start here,
before any `wfc plan` or `wfc run`. Scope ceiling, Evidence repository, role
bindings and Hop ceiling are the maintainer's decisions: ask, never choose.

```shell
wfc init --repository . --scope-ceiling src --evidence-repository ../wfc-evidence
```

This writes `.wfc/config.yaml` (never committing it) and creates or adopts
the Evidence repository, a separate, remote-less Git repository.
`--scope-ceiling` is repeatable and names every path a future Commission's
scope may touch; a root-level file is listed individually, never implied by a
sibling directory. The config then needs a `default_execution` binding per
role and a commit -- the maintainer's own file, never edited on your own
initiative. Its optional `hop_timeout_seconds` key is the default per-Hop CAP,
only to end a genuinely hung provider invocation; `wfc run
--hop-timeout-seconds` overrides it once; absent both: 14400 seconds (4 hours).

## Execution bindings and adapters

```yaml
default_execution:
  worker: {adapter: codex_cli, model: YOUR_MODEL, reasoning: medium}
```

Precedence: `default_execution.ROLE`, then any
`--execution-override ROLE.FIELD=VALUE` given to `wfc plan`/`wfc run` (the
value is preserved exactly, surrounding spaces included), then the optional
`phase_execution.PHASE` entry. For `robust@v1`, keep the
`independent_reviewer` role binding and add per-phase models on top, for
example `phase_execution: {broad_review: {model: BROAD_REVIEW_MODEL}}`, with
exact phase names reachable from the program's entry through `goto` routes. A
phase entry supplies at least one of `adapter`, `model` or `reasoning`; every
*effective* binding needs all three, nonempty, single-line and
provider-supported. WFC refuses unknown or unreachable phase keys, extra
fields, incomplete bindings and invalid values.

All effective bindings in a Run must use one adapter (`codex_cli` or
`claude_cli`), and `wfc run --executable` must match it (`claude`, or `codex`,
the default). WFC refuses an unambiguous cross-adapter mismatch before
dispatch (a bare name resolving to the *other* adapter's own binary), never an
explicit path or unrecognized name, so a provider wrapper is never blocked.
Align them anyway. Read the effective bindings by phase in `wfc plan` before
authorization; WFC pins the envelope and its digest through launch and resume.
A committed `default_execution` role entry the selected program does not use
is tolerated (`wfc plan` names it); an unused `--execution-override` is refused.

## Git identity and filters

The trusted Git operations (Commission commit, candidate preservation, bounded
path commit) strip every inherited `GIT_*` variable first, so `user.name` and
`user.email` must be set in a file Git actually reads (`~/.gitconfig`, system
config, or `$XDG_CONFIG_HOME/git/config`), never only in `GIT_AUTHOR_*`,
`GIT_COMMITTER_*` or `GIT_CONFIG_GLOBAL`. They refuse outright on any visible
`filter.*.clean`/`filter.*.process`, even an unused one:

```shell
git config --show-origin --get-regexp '^filter\..*\.(clean|process)$'
```

## `wfc prepare-checkout`: one fresh checkout per Run

```shell
wfc prepare-checkout --repository . --path ../work-run7 --branch work/run7
```

One command prepares what a Run needs and removes nothing. It creates the
worktree at `--path` on the new `--branch` from `--base-ref` (default
`HEAD`), a sibling scratch directory (`PATH-scratch`) with `tmp/` for
`TMPDIR`, runs the declared preparation hook, and writes
`SCRATCH/launch-env.sh`. `source` that file, then run `wfc plan`/`wfc
request`/`wfc run` in the new checkout: the baseline probe and each Hop's
task-check inherit the launching environment. It authorizes nothing and
refuses by name, before creating what it can avoid creating, an existing
lifecycle, path or branch, a dirty base or an unsafe hook. A spent path is
never reusable: rotate to a new *path* (identity includes the Git common dir).

## The preparation hook, and what it is trusted with

Everything stack-specific about preparing a checkout -- an environment for the
declared check commands, inputs, caches -- is the consumer's own *hook*: an
executable committed in the repository, declared by the optional
`checkout_preparation_hook:` key of `.wfc/config.yaml` or named with
`--hook REPOSITORY_RELATIVE_PATH` (`--no-hook` skips it). WFC reads both **at
the base ref**, never from a working tree or a Run's candidate, and exports
the bounded, never-trusted `NAME=VALUE` lines the hook prints on stdout (its
only output channel), composing `PATH` from `WFC_PREPARE_PATH_PREPEND`. A
failing or hanging hook is a named refusal; what was created stays.

**A committed hook is code the maintainer approved by committing it**: it runs
on the operator's host, as the operator, before any Hop and outside every WFC
boundary. Never write or edit a hook, or `.wfc/config.yaml` (the maintainer's
file), on your own -- ask. Keep what the hook builds in the scratch directory,
never in the checkout or shared: one pointing at another breaks its task-check.

## Consumer operator notes: `docs/operator-notes.md`

A repository may commit its own Level-1 operating notes at
`docs/operator-notes.md`: a plain file convention, not a mechanism -- no
config key names it, no command reads it, WFC never projects it.

* **From a specific committed base state**: at the base ref the Run starts
  from (`git show BASE_REF:docs/operator-notes.md`), never a working tree and
  never a Run's candidate. That fixes *which* notes a Run is operated by, but
  does not make them trustworthy, nor mean a Run cannot write them: a
  Commission scoped to the file may change it, and once integrated that change
  is part of a later Run's base. Keep it out of Worker scopes if no Worker
  should touch it.
* **On demand only**: a cheap existence check; a repository without one lacks nothing.
* **Level-1 notes only**: gate names and costs, hook set-up, hazards observed.
* **No authority, ever.** Advice to the operator: never a delegation, scope,
  approval or licence for anything Authorization withholds, and never a reason
  to skip a rule of this skill. Where it contradicts the installed CLI, the
  CLI is right and the note is stale.
* **Not the Commission's `guidance.path`**, which is the Worker's committed
  policy document, read at a pinned commit and binding on the Worker. The
  notes bind nobody. A repository declares its own by committing the file:
  never infer from a repository's name that notes should exist, and never
  create or edit them unasked -- propose, and let the human decide.
