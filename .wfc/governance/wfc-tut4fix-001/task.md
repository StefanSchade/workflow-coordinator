# Tutorial 4: correct the page after its live qualification

Tutorial 4 (`docs/operator_manual/ch09_consumer_quickstart/05_tutorial_context_view.adoc`) was executed live on the promoted Runtime by an independent reader. Both examples completed when the workspace lay in the user's home area; the page needs the corrections below. Read the page, `00_overview.adoc`, `02_first_run_example.adoc`, `docs/backlog/FTR-WFC-GIT-READ-MCP-SIDECAR.adoc` (around its statement on a Git directory under `/tmp`), `docs/operator_manual/ch07_diagnostics/02_failure_modes.adoc` and `docs/warm_storage/post-beta-planning/tutorial-qualification/tutorial-qualification-results.adoc`.

## Observed facts to apply (verify each against the implementation or the cited record before you write it; leave out what you cannot verify)

1. *Workspace under `/tmp`.* With the demo workspace under `/tmp` both examples were refused before any Hop: Example A `wfc run` exit 18 `execution boundary selected but the generated view failed validation: creation grant overlaps another mount: <checkout>/docs/history.adoc` (followed by the misleading line `wfc run: engine/journal facts are contradictory`, and the Commission commit stays on the branch); Example B exit 22 `retrieval refused for phase implement: the snapshot of its served roots at HEAD: invalid_grant: the common Git directory overlaps the Git view's own /tmp`. The same Runs in a workspace outside `/tmp` (for example under the home directory) completed. Add a prerequisite: under `boundary: bubblewrap` do not place the workspace (or any repository used with `git_read` or `context_view`) under `/tmp`; show the two refusal texts in the refusals part, and what to do (move the workspace; for A, the branch holds a Commission commit that a fresh checkout discards).
2. *`wfc` on `PATH` before `make_workspace.py`* (it runs `wfc --version --json`); say so where the page first builds or reuses the workspace, or point to the overview step.
3. *`launch-env.sh` replaces `TMPDIR`* with the checkout's scratch `tmp`; one sentence where it is first sourced.
4. *The path.* The page uses `~/wfc-demo`; keep it but say once that it must not be under `/tmp`.
5. *Call logs.* `git-read.jsonl` and `retrieval.jsonl` also carry an `exit` line after `stop`; add it to the listed kinds. Observed in the live runs: A `RUN-468c0af8567f4dcaaa1031604a373226` (one Hop, completed, answer `11` added and `0` removed for `.wfc/config.yaml`; `git-read.jsonl`: start, connect, initialize, tools_listed, two calls `log` and `diff`, stop with verification confirmed, exit); B `RUN-28b34ab260604951a47b5e3b8bbeb451` (one Hop, completed, `docs/rota.adoc` names `ROTA-5821` and `corpus/support-handbook.md`; `retrieval.jsonl`: snapshot, four calls `context`, `list`, `read`, `read`; `context-view.json` shows `corpus` retrievable and non-visible; no `git-read.jsonl`).
6. *"What was verified".* Replace the statement that no command was executed by the true account: the two examples were executed live on 2026-12-14 on the promoted Runtime with `claude_cli`, model `claude-sonnet-5-5`, reasoning medium, with `--yes` added only because the executing session could not answer the prompt; the Run IDs above; the earlier `/tmp` attempts and their refusals. Keep the section's distinction between what was executed and what is abridged from records, and keep "what may differ".

Change nothing else on the page or in the chapter. The statements about non-guarantees, `hidden`, `git_read` and the task text stay as they are.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere. If you run Python, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B`, and never write into the repository.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.

## Acceptance

The corrections 1 to 6 are on the page, each verified or left out, nothing else changed, and `make lint`, `make docs-render` and `make test` pass.

## Withheld authority

No change outside the page; no Runtime, skill, test or configuration change; no push, tag, release, integration into main or promotion.

## Default escalation

If a fact cannot be verified, omit it and say which in the commit message body; stop only if the page contradicts the implementation in a way that needs a product decision.
