# WFC Consumer Demo Kit

A generator for a disposable WFC demo workspace: a tiny consumer
repository (`greeter/`), its Evidence repository, and three ready-made
Commission requests -- created outside this checkout, with no remote.
Deleting the workspace directory removes every trace.

## Commands

    python3 make_workspace.py WORKSPACE [--wfc PATH] [--evidence-repository PATH]

Creates the workspace at `WORKSPACE`, a path that does not yet exist or is
an empty directory, outside every Git work tree. The `wfc` executable used
is `--wfc`, else the `WFC_BIN` environment variable, else `wfc` on `PATH`.

By default the kit seeds the Evidence repository `greeter-evidence/` inside
the workspace, so deleting the workspace removes it too. With
`--evidence-repository PATH` the kit seeds none: `wfc init` creates the
Evidence repository at `PATH` (absolute, or relative to the current
directory) the first time and adopts it when it already is one, so a
persistent Evidence repository outside the workspace can serve several
workspaces and outlives each of them. `PATH` must lie outside the workspace;
a non-empty `PATH` that is not an Evidence repository is refused before
anything is created. The same option is the `evidence_repository` parameter
of `create_workspace(workspace, wfc_bin, evidence_repository=None)`, the
importable entry that `scripts/wfc_release_q1.py` uses to prepare the Q1
consumers of a release; without the option, behaviour is unchanged.

    python3 rehearse.py WORKSPACE SCENARIO [--wfc PATH]

Runs one complete WFC Run offline and in seconds, in a fresh worktree
(`greeter-run-SCENARIO/`), with a scripted stand-in for the provider instead
of a real one. `SCENARIO` is one of `t1-hello-page`, `t2-farewell`,
`t3-scope-stop` or `t3-probe-refusal` (see `scenarios/*.json`). Every
archived Hop of a rehearsal names the model `rehearsal-no-model`, and a
banner says so before and after WFC's own output -- this shows WFC's
control flow, commits and evidence, never what a real model would do.
Reusing a scenario's worktree is refused; create a new workspace to
rehearse it again. The stand-in is launched through a small wrapper,
`rehearsal-home/scripts/SCENARIO-provider`, which names the scenario
script: WFC gives a provider only an explicitly composed environment, never
the variables of the shell that started `wfc run`.

Once the workspace exists, inspect `requests/` and run any of the three
tasks live, with your own provider credentials, in a fresh checkout of your
own (a sibling of `greeter/`, as the rehearsal worktrees are):

    wfc prepare-checkout --repository greeter --path greeter-live-t1 \
      --branch live/t1 --base-ref main
    source greeter-live-t1-scratch/launch-env.sh

`wfc prepare-checkout` creates the worktree, the branch, a sibling scratch
directory with the `TMPDIR` the baseline probe and every Hop's check
inherit, and the `launch-env.sh` sourced above; it removes nothing and
authorizes nothing. Then use the installed `wfc plan` (preview, no write) and `wfc run`
(a real Run, without `--yes`, so you answer the authorization prompt
yourself) -- see each `requests/*.request.yaml` file for the exact fields,
and the consumer quickstart below for the full walkthrough.

Each shipped request declares its gate with a single `evidence:` mapping:
that is the degenerate one-command form of the Commission's ordered evidence
sequence, admitted unchanged, and it names the command `task-check`. Declare
a YAML list of named commands instead once a repository has more than one
gate.

## Phase-specific models for the live `t2-farewell` task

Execution is selected by executing phase, never by workflow role. For
`robust@v1`, set one role-free default and add `phase_execution` in the live
worktree's `.wfc/config.yaml`. `wfc init` wrote that file with an empty
`default_execution: {}`; **replace that line** rather than appending the
block below, or the file carries the key twice and every `wfc` command
refuses it with `invalid Consumer Config YAML: ... duplicate key:
default_execution`. Replace the sample model names with your approved
provider choices and commit the config before launching.

```yaml
schema_version: 2
default_execution: {adapter: codex_cli, model: worker-model, reasoning: medium}
phase_execution:
  broad_review: {model: broad-model, reasoning: high}
  focused_review: {model: focused-model, reasoning: medium}
```

Both review phases keep the `independent_reviewer` role and use the same
adapter and executable -- selecting by phase is exactly what lets the two of
them run different models. `wfc plan` shows the binding for each phase (one
`effective execution by phase` line per executing phase, each field tagged
with the layer that decided it) and its envelope digest. Precedence, lowest
first: `default_execution`, `--execution-default FIELD=VALUE`,
`phase_execution.PHASE`, `--execution-override PHASE.FIELD=VALUE`.

Use this fragment in a worktree dedicated to the live `t2-farewell` request,
never in `greeter/` itself: an entry for a phase the selected program does
not execute is refused. With `broad_review`/`focused_review` committed, the
`simple@v1` scenarios `t1-hello-page` and `t3-scope-stop` are refused with
`phase_execution names unknown or nonexecuting phases in the selected
program` -- `wfc run` exits `22` and `wfc plan` exits `2`, before any
provider starts.

## Further reading

See the chapter overview,
`docs/operator_manual/ch09_consumer_quickstart/00_overview.adoc`, for a map
of the workspace this kit builds, and the four tutorials built on it --
`02_first_run_example.adoc`, `03_tutorial_program_change.adoc`,
`04_tutorial_stops.adoc` and `05_tutorial_context_view.adoc` in the same
directory -- for the full walkthroughs this kit shortens. The fourth has no
rehearsal scenario: it runs live only, under the `bubblewrap` boundary, and
creates what it needs with shown commands on branches of your own.
