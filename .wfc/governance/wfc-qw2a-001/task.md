# QW2 E0 and E1: ignored-state prevention documented and effective, authorization facts in the Hop context

Implement E0 and E1 of the accepted Work Item QW2 as specified in `docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw2-workspace-diagnostics.adoc` (section "Implementation decision" E0 and E1, "Implementation-ready scope", acceptance criterion 8) and its review `qw-broad-review.adoc`. Read them first. E2 (the `workspace_read` sidecar with `workspace_state`, `ignored_state`, `intent_preview`) is a separate feature, accepted and to be implemented in later slices; do not start it.

## Maintainer decisions (binding)
- `PYTHONDONTWRITEBYTECODE` is a Python-specific prevention measure on the consumer level, not a stack-specific requirement of the WFC core. The core stays stack-agnostic: add no Python-specific behaviour, default or check to the core.
- The effectiveness of the measure in the relevant execution paths must be verified: add a test (offline, deterministic) showing that a variable declared in `development_environment.agent_only` reaches the Hop's agent environment under BOTH boundary modes (direct and bubblewrap) and is not subject to the store-selection equality check, using the existing resource-plan and launch machinery; where a path cannot be shown offline, state precisely which and why in the documentation.
- WFC's own `.wfc/config.yaml` is not changed (a maintainer-reserved configuration change). Where the documentation shows the declaration, it is an example for consumers; for WFC self-development record the proposal as a proposal in the backlog record.

## Task
1. E0: document the `development_environment.agent_only` declaration of `PYTHONDONTWRITEBYTECODE` (and `-B`/`-p no:cacheprovider` as the pytest counterpart) as the consumer-level prevention of agent-written ignored state, with a worked example, in the Operator Manual (`ch03_running/01_preparation.adoc`, `ch02_commissioning/02_authoring.adoc`), the failure-mode entry (`ch07_diagnostics/02_failure_modes.adoc`) and the skill reference `stops-and-evidence.md`/`commission.md` (word-neutral or with a named allowance as in `tests/unit/test_agent_skill_content.py`).
2. E1: project into the Hop context (the place in `operator.py` or `prompt.py` that the plan names; read both and choose, justify in the handoff) the writable grant roots as the ignored-state walk sees them, the declared durable-artifact paths, the Hop base and one sentence naming the ignored-state invariant and the post-evidence cleanliness requirement. All values are already held there. The text must not read as new authority (no widening of any grant, no new permission wording). Identical in both boundary modes. Pin it with a prompt test in a new file `tests/unit/test_hop_context_authorization_facts.py`; keep the launch golden baseline and the operating-contract tests green, updating a pinned prompt text only where this change necessarily alters it.
3. Update `docs/backlog/BUG-WFC-AGENT-WRITTEN-IGNORED-STATE.adoc` (status: E0/E1 done, E2 planned as slices), register in `docs/backlog/_open.adoc`, one release-notes line.

## Pre-scan before any edit (mandatory)
Before editing anything, find every test, document and skill text that pins or reproduces the output or Hop context you will change (search the repository for the exact strings and the function names; include `tests/`, `examples/`, `docs/operator_manual`, `docs/technical_model`, the skill under `src/workflow_coordinator/agent_skill/`). If any of them lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file (a CommitIntent together with an escalation is refused by the runtime and strands the Run). The maintainer then widens once for all of them.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE=1`, `python -B`, `-p no:cacheprovider`). Trusted evidence: `make lint`, `make format-check`, `make docs-render`, `make test`; your own runs are exploratory. No weakening or deletion of any assertion in the ignored-state, trusted-commit or preservation suites.

## Acceptance

Criterion 8 of QW2 holds and is pinned; the E0 documentation exists and its claim about the declaration is verified by the new offline test in both modes; byte-identity of the launch surface where nothing is declared (golden baseline unchanged); trusted evidence passes.

## Withheld authority

No push, tag, release, publication, external-setting change, configuration change of this repository, Runtime promotion, skill installation, integration into main or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
