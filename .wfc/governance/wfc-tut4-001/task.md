# Tutorial 4: Git read and Context Sculpting for a new consumer

Add a fourth tutorial to the consumer quickstart chapter (`docs/operator_manual/ch09_consumer_quickstart/`) that teaches a new consumer **Git read (`git_read`) and Context Sculpting (`context_view` with the retrieval sidecar)** by two small, *traceable and executable* examples on the demo workspace's `greeter` repository, and make the chapter point to it. Read first, completely: the four existing files of the chapter (`00_overview.adoc` to `04_tutorial_stops.adoc`, `_chapter.adoc`) for the established tutorial shape (goal, task, rehearse/live, what to look at, what was verified, next), `examples/consumer-demo/` (kit, `make_workspace.py`, scenario files, templates and the `// kit:` markers and the tests that check them), `docs/operator_manual/ch02_commissioning/02_authoring.adoc`, `ch03_running/*`, `ch07_diagnostics/02_failure_modes.adoc`, the skill references (`src/workflow_coordinator/agent_skill/wfc/references/*.md`, `commission.md` and `setup.md` on `git_read` and `context_view`), `docs/backlog/FTR-WFC-CONTEXT-SCULPTING.adoc` and the live qualification record `docs/warm_storage/post-beta-planning/cold-storage-retrieval/cx-l-live-qualification-results.adoc` (real, executed Runs and their evidence files), and `docs/warm_storage/post-beta-planning/beta4-qualification/ascii-engine-qualification-results.adoc`.

## What to write

* One new page `05_tutorial_context_view.adoc` (Tutorial 4 -- "reading history and a masked corpus"): *Goal*, *Prerequisites and non-guarantees* (Linux, `bubblewrap`, the provider boundary authentication path, the Codex `--executable` and authentication pairing only if mentioned; the capability is a context-economy and workflow tool, **not a confidentiality guarantee**; reads committed content at the Hop base; `hidden` is refused where `git_read` is active; the task text is an information channel), then **Example A -- Git read**: enable `git_read` in the consumer configuration of a branch of your own, a task that *requires* history (for example counting the changed lines of one named historical commit of `greeter`), and what to look at (`git-read.jsonl`, the tools named in the plan output); **Example B -- Context Sculpting**: a corpus directory declared `retrievable` through `context_view` written into the Consumer Request YAML (there is no CLI flag; `wfc plan` cannot preview it), a task that requires a fact from the masked corpus, and what to look at (`context-view.json`, `retrieval.jsonl`, the refusals by name). Each example gives the exact commands, the task text and the request fragments, and states what the reader should see and how to check it. Closing: what was verified, limits and capability gaps, and a link onward.
* **Truthfulness rule.** Every command output, digest or file name shown as "real" must come from an executed record (the live qualification records named above, or what the existing kit produces when you run `make_workspace.py` and the offline scripts yourself). Where the example cannot be rehearsed offline (it needs a provider and `bwrap`), say so plainly and mark the output as abridged from the qualification records with the Run it came from; never invent output. A reader with a provider must be able to follow it as written; the Operator will execute it live afterwards.
* Update `_chapter.adoc` and `00_overview.adoc` (tutorial table, workspace map if needed, "rehearsal versus live" statement: Tutorial 4 has no offline rehearsal) and every link/include the chapter structure requires. If the kit needs a template or corpus for the tutorial, add it under `examples/consumer-demo/` following its conventions *only if* an existing test pattern covers it; otherwise let the tutorial create what it needs with plain, shown commands inside the reader's own worktree. Add the release-notes line for the `0.1.0b4 -- planned` section only as a documentation entry.
* Keep the existing tutorials unchanged except for the links and the overview table. No change to the Runtime, the skill, tests of behaviour, or configuration keys.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere. If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B`, and never write into the repository. Do not run `make_workspace.py` into the repository; use your scratch directory.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.
* Keep `make docs-render` green; the Operator Manual link guard and the kit tests must stay green.

## Acceptance

The page exists in the chapter's shape, both examples are executable as written, every shown output is traceable to a named record, non-guarantees and limits are stated, the overview and chapter point to it, nothing else in the chapter changed, and `make lint`, `make docs-render` and `make test` pass. The independent reviews check each command and claim against the implementation, the manual and the qualification records, that nothing is invented or overclaimed (no confidentiality claim), and that the page is understandable for a new consumer.

## Withheld authority

No change outside the scope below; no Runtime, skill, adapter, configuration or `.wfc/` change; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

If a statement cannot be verified against the implementation or a record, leave it out and list it in the broad review; stop only if the capability as implemented contradicts the manual in a way that needs a product decision, and say precisely where.
