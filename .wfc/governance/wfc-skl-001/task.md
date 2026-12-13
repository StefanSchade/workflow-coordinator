# Skill curation before the next Runtime promotion

Curate the WFC Agent Skill (`src/workflow_coordinator/agent_skill/wfc/SKILL.md` and `references/`, installed for Claude and for Codex by `wfc skill install`) before the next Runtime promotion. Read first, completely: the skill files, `src/workflow_coordinator/frontdoor/skill.py` (how the two hosts are installed and verified), `tests/unit/test_agent_skill_content.py` (the content and *line-limit* tests), the Operator Manual chapters on Git read (`git_read`) and Context Sculpting (`context_view`, retrieval; `docs/operator_manual/ch02_commissioning/02_authoring.adoc`, `ch03_running/*`, `ch07_diagnostics/02_failure_modes.adoc`) and `docs/backlog/FTR-WFC-CONTEXT-SCULPTING.adoc` with its capability-gap table.

## Questions to answer and act on

* Are **Git read and Context Sculpting** (the `context_view` states `visible`/`retrievable`/`hidden`, the retrieval sidecar) represented adequately in the skill? Are they findable and understandable for the operator?
* Are the Commission- and Hop-related configuration options described sufficiently (including that `context_view` has no `wfc request`/`wfc plan` flag and is written into the Consumer Request YAML, and the Codex pairing of `--executable` with its authentication path that a wrong value turns into a bare provider error)?
* Are prerequisites, limits and **non-guarantees** stated appropriately (only under `bubblewrap`; reads committed content at the Hop base; no confidentiality claim; `hidden` refused where `git_read` is active; `hidden`/`retrievable` inside a write grant refused; the task text is an information channel)?
* Is anything **outdated** (old instructions, superseded workarounds), **redundant** or **contradictory**? Are the sections and references still sensibly delimited? Are the Claude and Codex installations consistent?
* **Line limits** are reviewed deliberately: raise them moderately where the content has a factual need, and justify each change in the test comment. Do *not* press the new capabilities into the old limits at any price, and do not inflate the skill either: prefer existing mechanisms, reference documentation (link to the Operator Manual) and progressive disclosure.

## Boundaries

Documentation of the skill only plus its content tests: no change to Runtime behaviour, to launch, plan or archive code, to configuration keys or to any golden or pin other than the skill-content tests and whatever digest of the skill text a test pins (state each such change explicitly). Do not weaken a skill rule that expresses an authorization boundary (Authorization items, `## Never`). Add no new approval step or delegation mechanism to the skill. Keep the skill's statements true to the *current* implementation on this line; where a capability is limited (the capability gaps CG-1..CG-5), say so plainly.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere (no `.claude`, `.cc-writes`, `__pycache__`, caches, scratch in the repository). If you run Python at all, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory inside your scratch directory in the same command, use `python3 -B`, and never write into the repository.
* Commit only through the CommitIntent mechanism; no Git write commands; no network.
* Documentation tables need the numbered first cell in friction-log rows; keep `make docs-render` green.

## Acceptance

The skill describes Git read and Context Sculpting accurately and findably, the configuration options and prerequisites and non-guarantees are stated, obsolete or contradictory instructions are removed, every changed line limit is justified, Claude and Codex consistency holds under the existing skill tests, and `make lint`, `make docs-render` and `make test` pass. The independent reviews check each statement against the implementation and the Operator Manual, that no authorization rule was weakened or added, and that the size growth is proportionate.

## Withheld authority

No change outside the scope below; no Runtime, adapter, launch, plan, archive or configuration change; no `.wfc/` change; no installation of the skill; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

If the skill and the implementation contradict each other in a way that needs a product decision, stop and say precisely where. Otherwise finish so the gates pass.
