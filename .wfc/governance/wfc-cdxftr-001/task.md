# Record the Codex qualification friction: new FTR, active-work card and Beta 4 release note

Write three documentation changes, using only the facts stated in this task and in the files named here. Do not invent facts, run identifiers, versions or dates.

## Background (facts established by the Operator on 2026-12-16)

The maintainer qualified Codex (codex-cli 0.178.0) as Level-1 orchestrator and as provider (every phase on the Codex adapter; models `terra` and `sol`) on the consumer repository `code-breaker` (boundary `bubblewrap`), with a small feature, WI-CB-11-001 (`--seed`). It took three Runs under `robust@v2`:

1. `RUN-0bde1742be32476a852517d4966f1a7a`: stopped, WFC classification `inconsistent`, nothing dispatched, 0 Hops used, no changed paths. The provider executable was the Codex binary under `~/.codex/packages/app-server-daemon/releases/<version>/bin/codex`. The Execution Boundary refuses any provider-executable path that passes through a provider configuration directory (`.claude`, `.codex`): `RESERVED_PROVIDER_CONFIG_NAMES` in `src/workflow_coordinator/execution_boundary.py` and the path rules in the Operator Manual (`docs/operator_manual/ch01_orientation/02_boundaries.adoc`, `docs/operator_manual/ch03_running/01_preparation.adoc`). The Coordinator had already committed the Commission commit when the refusal came. The rule exists because those directories hold the provider's credentials and must never become a side channel into the sandbox.
2. `RUN-69108f3aac6b4c2f8794e3684b1bac0f`: after the executable was copied alone to a path outside `~/.codex`, Hop `H001` stopped `awaiting_human`: the Codex package is a directory, not a file (`bin/codex`, `bin/codex-code-mode-host`, `bin/codex-exec-server`, `codex-path/`, `codex-resources/`, `codex-package.json`, about 484 MB), and the provider reported that its command tool could not spawn the adjacent `codex-code-mode-host`. One Hop was charged, no candidate commit. Evidence is archived (evidence commit `afc7dc18ffbaa84a38ffb88f35a83d2560b8a296`). The report advised answering the question and running `wfc resume`, while `wfc resume --preview` refused because of an open semantic stop; the Level-1 session discarded its own checkout and started a successor.
3. `RUN-a471f1aa3e4248caa26411e9b629af55`: succeeded after the whole release directory had been copied to a location outside `~/.codex` and `~/.claude` (a real copy, no symlink into `.codex`, checksums compared with the original): 5 of 20 Hops, the four gates passed in every Hop, the broad review accepted without open findings, evidence archived (evidence commit `353e7352`), integrated locally by the Codex Level-1 session (merge `7d8c590` in `code-breaker`, not pushed). This is a Level-1 observation; the maintainer has not issued a formal acceptance.

Two further operator observations, not Run failures: the Codex session's shell could not reach `chatgpt.com` until Codex was started with `codex -c 'sandbox_workspace_write.network_access=true'` (solved; the skill's provider-reachability preflight is what exposed it), and the default state directory was read-only in the Codex sandbox, so `XDG_STATE_HOME` was pointed at a scratch directory so that the Run journal could be created. A `NO_COLOR` variable set by the Codex shell broke two color tests of `code-breaker`; that is a `code-breaker` test-hygiene item, not a WFC matter, and must not appear in the FTR.

## Maintainer decisions (2026-12-16, controlling)

* The Front Door does **not** create the copy itself and there is **no** helper command: installing or copying a provider binary is a host change and the choice of which binary the sandbox trusts stays with the operator; the reserved-name rule is a security boundary. A **documented operator rule** is the way.
* **No code change before Beta 4.** The agent skill text lives in the code tree (`src/workflow_coordinator/agent_skill/wfc/`), so changing it also waits until after Beta 4. The Operator Manual may be changed, but this task does not change it; the release note below carries the workaround for Beta 4.
* After Beta 4 the product should: (a) validate the provider executable early, in `wfc plan` and before the Commission commit, from the same source as the boundary, so that a refusal leaves no checkout state; (b) classify the refusal as a not-started preflight refusal, not as `inconsistent`; (c) state in the message the resolved path chain, the violated rule and the permitted remedies; (d) show the executable path and version in `wfc plan`; (e) document the full-directory copy with identity check in the Operator Manual and in the Codex section of the skill's setup reference; (f) make the report recommendation consistent with `wfc resume --preview` when a stop is not resumable.

## Change 1: new record `docs/backlog/FTR-WFC-PROVIDER-EXECUTABLE-EARLY-REFUSAL.adoc`

Follow the structure of an existing FTR in `docs/backlog/` (read two, for example `FTR-WFC-AGENT-SKILL-DISTRIBUTION.adoc` and `FTR-WFC-EXECUTION-BOUNDARY-PHASE-PROFILES.adoc`, for header fields, anchors and tone) and write it in English. Content: problem and evidence (the three Runs above, by identifier, with what each showed); the decisions above (including the explicit rejection of automatic copying and of a helper command, with the reasons); the target behavior (a) to (f); what is explicitly out of scope (the Front Door never copies or installs a provider; `NO_COLOR` is not part of this record; the network flag is solved and only a line in the setup recipe); status *proposed, planned for after `0.1.0b4`, no Commission authorized*; a short "Beta 4 handling" section that points to the release note. Do not claim acceptance, qualification or release.

## Change 2: active-work card in `docs/backlog/_open.adoc`

Add a card for the new record in the way the existing cards of this file are written (read them first), in the appropriate section, with status *proposed, after `0.1.0b4`*. Do not alter any other card or the ordering statements.

## Change 3: release note in `docs/release_notes/release_notes.adoc`

In the `0.1.0b4 -- planned` section add, before `=== Not included`, a section with an anchor like `[[b4-codex-operator-setup]]` titled "Codex as provider and as Level-1 orchestrator: operator setup (observed workaround)". State, factually and without claiming acceptance: a Codex Run under `boundary: bubblewrap` on the consumer `code-breaker` completed with the Codex adapter in every phase (Run `RUN-a471f1aa3e4248caa26411e9b629af55`, 5 of 20 Hops, evidence archived) after two stopped attempts, and that Codex needs an operator step Claude does not need. The required setup, as a short list: (1) the provider executable must not lie under `~/.codex` or `~/.claude` (the boundary refuses it by rule); (2) the Codex installation is a directory, so copy the **whole** release directory to a location outside those directories (a real copy, no symlink chain into `.codex`), compare checksums with the original, and pass the copied `codex` as `--executable`; copying the main binary alone is not enough; (3) when Codex itself is the Level-1 session, start it with `codex -c 'sandbox_workspace_write.network_access=true'` so that its shell can reach the provider; (4) the credential location under `bubblewrap` is named by `WFC_BOUNDARY_AUTHENTICATION_PATH` as before (name the path only; never print the credential); (5) if the default state directory is read-only in the Codex sandbox, point `XDG_STATE_HOME` at a scratch directory. Add: Claude needs none of this; the refusal currently arrives late, after the Commission commit, and is classified `inconsistent`; the early check and clearer classification are recorded in link:../backlog/FTR-WFC-PROVIDER-EXECUTABLE-EARLY-REFUSAL.adoc[the record]; no code changes for it are in this release. Also add one bullet to the upgrade notes (`[[b4-upgrade]]`) for consumers that use Codex, pointing to this section.

## Rules for your Hop

* Change only the files in the Commission scope; no other file. Use the repository's header and link conventions; keep `make docs-render` and `make lint` green.
* Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file anywhere.
* State no acceptance, closure, qualification, promotion or release the maintainer has not stated.

## Acceptance

The three changes exist exactly as described, use only the facts above, and `make docs-render` and `make lint` pass. The handoff lists every file changed and anything that could not be stated from the facts given.

## Withheld authority

No change outside the scope; no source, skill, test, configuration or `.wfc/` change; no Runtime, adapter, launch, plan or archive action; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real uncertainty about a fact is recorded in the handoff and the rest is written; stop only if the facts contradict each other so that the record cannot be written, and say precisely where.
