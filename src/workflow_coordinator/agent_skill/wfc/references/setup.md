# Setup

Distils Operator Manual chapter 9, [consumer quickstart](https://github.com/StefanSchade/workflow-coordinator/blob/v0.1.0b4/docs/operator_manual/ch09_consumer_quickstart/01_quickstart.adoc), at this skill's release tag.

## Prerequisites

Nothing here assumes a language or build tool: WFC runs the commands the repository declares.

* Git, with a completely clean working tree -- `wfc run` refuses a dirty
  one -- and a `TMPDIR` outside that working tree.
* An already-installed, already-authenticated provider CLI for the adapter
  in use: `codex` for `codex_cli`, `claude` for `claude_cli`.
* The repository's committed evidence commands, passing on today's clean tree.
* A Git identity in real Git configuration, and no content filter (Git LFS
  included) reachable from the repository -- see *Git identity and filters*.

## Install and version discovery

WFC itself is a Python package -- a fact about the Runtime, not about any
repository it operates on. Install it in its own virtual environment, outside
every consumer repository's working tree.

```shell
python3 -m pip install 'workflow-coordinator==0.1.0b4'
wfc --version --json
```

The exact pin installs this pre-release deliberately: a plain
`pip install workflow-coordinator` does not. `--version --json` reports the
implementation identity. If `wfc skill status HOST` leaves unclear which
installation this skill was loaded from, proceed only when every installation
not `absent` is `current`; else read `wfc skill show`.

## Host environment: tool `PATH` and tool network

Separate preconditions: (A) the skill is installed, (B) WFC is installed, and
(C) the accepted Runtime is reachable from the tool shell. Reading this file proves only (A).

**Tool `PATH`.** If `wfc` is missing, diagnose read-only and report. Install,
change and switch nothing. Compare `command -v wfc` with
`bash -lc 'command -v wfc'`, and `echo "$PATH"` with `bash -lc 'echo "$PATH"'`.
A login shell may rebuild `PATH`. Each shell or subprocess needs the correct
environment. Codex's shell-environment policy may need `PATH` explicitly.
The human starts the host that way:

```text
export PATH="VENV_BIN:$PATH"
codex -c "shell_environment_policy.set.PATH=\"$PATH\""
```

**Tool network.** A passing WFC preflight leaves provider reachability unchecked.

* From the launch shell (the Codex Level-1 tool shell on Codex), test HTTPS to
  the configured provider API host without credentials:
  `curl -q -sS -I --max-time 10 -o /dev/null -w '%{http_code}\n' "https://PROVIDER_HOST/"`.
  An HTTP response checks reachability only. Diagnose DNS with
  `getent hosts PROVIDER_HOST`. If unreachable, report, do not launch. Never
  blindly repeat a charged Hop (`wfc status`, `stops-and-evidence.md`).
* Change no sandbox or network permission without authorization. Keep any
  authorized outside-sandbox calls limited to the WFC invocations. For Codex
  workspace-write, a possible human-authorized remedy is to start that session
  with `codex -c 'sandbox_workspace_write.network_access=true'`. No blanket release.
* `boundary: bubblewrap` protects the Level-0 providers only where enabled
  (`wfc init` writes it; for a config without the key the default is `direct`)
  and effective, never against the Level-1 operator's own actions.

## Bubblewrap readiness

For `bubblewrap`, consult the installed Runtime's requirements (the quickstart's
*Bubblewrap and qualified platform*). An ordinary provider installation is
covered automatically from the configured `--executable`;
`WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS` names a nonstandard one the Runtime
cannot derive on its own. To check `bwrap` and unprivileged user namespaces,
run its no-provider probe with the selected Runtime's Python:

```shell
"RUNTIME_PYTHON" -c 'from shutil import which; from workflow_coordinator.execution_boundary import probe_system_view; raise SystemExit(probe_system_view(which("bwrap") or "bwrap").returncode)'
```

Check any required explicitly configured authentication path using metadata only.
Verify export via `printenv WFC_BOUNDARY_AUTHENTICATION_PATH >/dev/null` and verify
the path names a readable file or directory meeting the Runtime's mount
requirements. It must be the effective adapter's own credential (Codex reads it
as `auth.json` in a fresh `CODEX_HOME`). Claude's pre-dispatch authentication
check refuses a mismatch by name, uncharged. For Codex, beyond the bare-name
refusal (*Execution bindings and adapters*), WFC checks neither that nor an
explicit `--executable` path or wrapper: a pairing with the other provider passes
every launch check and fails only in a charged Hop, as a bare provider error
(HTTP 401, `unknown option`). Ask for missing configuration. Never guess a path
or read or print credentials. Boundary preparation can still fail at dispatch.

## Host toolchain, WFC boundary, provider tool policy

Three stacked policies; none implies another. **The host toolchain is the
consumer owner's**: they document tools, versions, bootstrap and checks,
supply a reproducible environment, own the complete direct *and* transitive
dependency set, and expressly authorize any grant a stack needs. **WFC
enforces its own authorized boundaries and only those**: under `bubblewrap`
the repository is read-only apart from the Commission's authorized scope, and
nothing is granted that the Commission and the maintainer's configuration did
not already authorize. It records Coordinator evidence, but promises neither
that a consumer's grants suffice for an arbitrary stack, nor confinement of
the network, nor that Coordinator evidence commands run inside the view --
they run on the host, so a gate passing there proves nothing about a Hop's
view. **The provider CLI then applies its own tool policy** in that view.

Visibility of an executable is not a grant of what it needs: project files
outside the authorized scope, a writable working directory, a cache or home,
the further programs it invokes, credentials and network are each separate.
With the containing directory or that exact file in scope, `npm init` can
create `package.json`; other `npm` operations also want existing files, a
writable cache and fetched resources, and other stacks want the analogous
things -- so discover them as below, never by installing anything or widening
a sandbox.

## Dependency discovery before a first Run

Before a new consumer's first `wfc plan` or `wfc run`, read what it already
documents instead of assuming it: README, developer guide, build file,
dependency manifest, CI configuration, `AGENTS.md`, `CLAUDE.md`, and
`docs/operator-notes.md` where present (*Consumer operator notes* below).
Record a documented version, required executable or declared command as
such, distinct from your own assumption.

Verify only what the launch shell lets you check without a provider Hop:
tool visibility (`command -v TOOL`) and executability (`TOOL --version`),
read-only, in the actual host and launch environment -- it cannot guarantee
dispatch inside the Execution Boundary.

Prefer the repository's own bootstrap command -- a committed setup target, `uv sync`,
Cargo or Gradle -- over a new one, and the committed
`checkout_preparation_hook`/`WFC_PREPARE_PATH_PREPEND` (below) over a parallel dependency
manager. Never install or change the host without authorization.

Gather what this surfaces -- an undocumented dependency or missing
prerequisite -- into one report to the maintainer before the first Run.

## `wfc init` and configuration

No `.wfc/config.yaml` at the Git root: an uninitialised consumer -- start here, before any
`wfc plan` or `wfc run`. Scope ceiling, Evidence repository, execution bindings and Hop
ceiling are the maintainer's decisions: ask, never choose.

```shell
wfc init --repository . --scope-ceiling src --evidence-repository ../wfc-evidence
```

This writes `.wfc/config.yaml` (never committing it) and creates or adopts the Evidence
repository, a separate, remote-less Git repository. `--scope-ceiling` is repeatable and
names every path a future Commission's scope may touch; a root-level file is listed
individually, never implied by a sibling directory. The config then needs one
`default_execution` binding and a commit -- the maintainer's own file, never edited on
your own initiative.

The execution boundary is one more such decision. `wfc init --boundary
{bubblewrap,direct}` (default `bubblewrap`) writes it explicitly; only the committed
config changes it -- no launch flag, environment variable, Commission or Hop selects
or overrides it. `bubblewrap` is the recommended normal operation: WFC's own isolation
of each Hop is an essential part of the intended protections. `direct` is chiefly a
debugging option or a deliberately chosen setting for a justified special case: ask
before choosing it, never switch to it to get past a refusal. Under `direct` WFC
builds no isolation and does not verify the provider's, so it is not equivalent to
the native provider sandbox: WFC may, for functional reasons, configure individual
provider-side sandbox restrictions differently from an ordinary native provider call.
A dedicated VM reduces certain risks but does not replace the project-specific
isolation. A config without the key means `direct`: `wfc plan` and `wfc run` print
the effective mode with its source (`[config:boundary]` or `[wfc:default]`, the
latter with a warning) and name the declared capabilities inert under `direct`
(`git_read`, `mcp_services`, a Commission's `context_view`, which is also refused).
Report that, never fix it unasked.

The config's optional `hop_timeout_seconds` key is the default per-Hop CAP, only to end a
genuinely hung provider invocation; `wfc run --hop-timeout-seconds` overrides it once;
absent both: 14400 seconds (4 hours). The optional `min_dispatch_interval_seconds` key
sets a minimum time, at most 3600 seconds, from one dispatch's start to the next: a
cadence, not a budget. `wfc run --min-dispatch-interval-seconds` overrides it once; absent
both, no pacing. Both are the human's choice: never add either unasked.

## Execution bindings and adapters

Execution is selected **by executing phase**, never by workflow role: a role grants
authority and selects no model, adapter or reasoning level.

```yaml
schema_version: 2
default_execution: {adapter: codex_cli, model: YOUR_MODEL, reasoning: medium}
phase_execution:
  broad_review: {model: BROAD_REVIEW_MODEL}
```

Precedence, lowest first and field by field: `default_execution` (role-free, every
phase; partial or empty as `wfc init` writes it), `--execution-default FIELD=VALUE`,
`phase_execution.PHASE`, `--execution-override PHASE.FIELD=VALUE`. So phase-specific
beats Run-wide, and inside each the command line beats the committed config; values are
preserved exactly, surrounding spaces included. `PHASE` is reachable from the entry
through `goto` routes (`robust@v1`: `implement`, `broad_review`, `correct`,
`focused_review`), so one `independent_reviewer` role can take two review models. Every
*effective* binding needs all three fields, nonempty, single-line and
provider-supported. WFC refuses unknown, unreachable or misspelled phase keys (a role
name is just an unknown phase), extra fields, incomplete bindings and invalid values. A
`schema_version: 1` config, with role-keyed `default_execution`, is retired: WFC refuses
it and prints what to change.

All effective bindings must use one adapter. A committed `phase_execution` entry
beats `--execution-default`, so moving a Run to another adapter needs an
`--execution-override` for every bound phase. Before dispatch, WFC rejects a bare
`--executable` resolving to the other adapter's known binary. Verify explicit paths
and wrappers yourself. Read the effective bindings and their deciding layer in
`wfc plan`, which `wfc run` reprints. WFC pins the envelope through launch and resume.

**API billing.** A Claude phase's `access` is `subscription` (default) or
`api_key`, which bills that phase per token to the key's Console organization
and requires `max_budget_usd`, a per-invocation cap, not a Run budget. It is
the human's billing decision: never select it yourself. The human exports
`WFC_ANTHROPIC_API_KEY_FILE`, the path of a `0600` key file outside every
repository, in the launch shell only; never read that file and never export
`ANTHROPIC_API_KEY`. `wfc plan` shows access and cap per phase. Both boundary
modes. `access` and `max_budget_usd` travel the four layers like a model and
are the human's authority facts: never add, raise or drop them yourself. The key
file is the human's to provide; never print, copy, commit or record it. A
`subscription` phase under `bubblewrap` still needs
`WFC_BOUNDARY_AUTHENTICATION_PATH`, so a mixed Run without it is refused before
any Hop; an all-`api_key` Run needs none. A hand-built Evidence repository
without the managed `.gitignore` block makes the archive refuse; `wfc init`
writes it.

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

## Development resources: `development_environment`

This optional `.wfc/config.yaml` key lets Hops run the repository's own build, test and
analysis tools: read-only toolchains and stores whose paths come from launch-environment
variables, `shared` selectors that must equal the launch environment,
and `agent_only` cache locations in each invocation's fresh work area (`{work}`). It is the
maintainer's decision: propose, never add, and name its obligations: `agent_only` values are
pure locations, no tool reads store-selecting configuration from outside the declared store or
tracked files, and gates check a lockfile instead of updating it. `wfc plan` lists it per
phase; `wfc run` checks each resolved path, `shared` value and `PATH` prefix against the launch
shell, refusing a mismatch before authorization -- source `launch-env.sh` and retry, never
change the config to pass. Gates run on the host; agent runs are never evidence.

## Git history in a Hop: `git_read`

Under `bubblewrap` a Hop has no Git at all (`git status`: `not a git repository`): the boundary
masks the Git administration by design, never to be worked around (Operator Manual ch03, *Run
preparation*). The optional `.wfc/config.yaml` key `git_read` (`{}` for every executing phase, or
`phases: [...]`) gives the declared phases eight read-only tools over the committed history of the
Hop base and its ancestors, served from outside the view; inert under `direct`, where agents run
`git` themselves. Like `development_environment`, it is the maintainer's decision: propose, never
add. `wfc plan` and `wfc run` show it per phase with its host prerequisites -- a system `python3` at
`/usr/bin/python3`, Git 2.45 or later, no alternates -- and refuse an unmet one by name. It reads no
worktree state (a Worker compares its edits with `HOP_BASE` file by file), is no confidentiality
boundary, and runs a Claude invocation in a stated launch variant without `--safe-mode`.
`git_read_not_initialized` means the provider never listed its tools (`stops-and-evidence.md`).
Without the key, read the history on the host and put what matters, with full commit IDs, into the
task text.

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
