# Broad review of WFC boundaries and consumer responsibility in the Level-1 skill

H002 reviewed Development candidate `e1ea724107c2e1cb7fa2711979830e032c1f45e3`
against Commission baseline `d9cfb0a88d781db2a8a265fbf09c731cc5b6cea3` for
`WI-WFC-BOUNDARIES-SKILL-A2-001` in Run `RUN-f99b9625c636466e8a56c427672f2f8f`.
Verdict is **accept**. No blocking findings. The Run holds no open Finding and
this Hop opens none.

The candidate touches exactly four leaves: `SKILL.md`,
`references/commission.md`, `references/setup.md` and
`tests/unit/test_agent_skill_content.py`. No Runtime, Front Door, Boundary,
reducer or consumer-configuration file is changed, no reference file is added
or removed, and no version-pinned link is introduced, so the packaging
allow-list (`dist_audit.WHEEL_SKILL_FILES`) and the release bump surface are
untouched.

## Claim-by-claim verification against the implemented contracts

Each statement the candidate adds was checked against this tree, not against
the worker's summary.

- **The human above both levels; a record is not an approval.**
  `authority_source` is a plain `Consumer Request` text field
  ([request parser](../../../../src/workflow_coordinator/frontdoor/request.py#L174))
  and `--yes` is a confirmation callback whose refusal is the only decision it
  can express
  ([authorize](../../../../src/workflow_coordinator/frontdoor/lifecycle.py#L346));
  nothing verifies that a human spoke. The new wording claims no more than
  that, and agrees with the pre-existing `--yes` authority rule.
- **A Hop cannot widen its own projected authority; the Coordinator commits.**
  The post-Hop control is `trusted_commit` with
  `allowed_paths=phase.authorized_scope`, and a result with no permitted intent
  falls through to `observe_hop` with the same bound
  ([vertical](../../../../src/workflow_coordinator/vertical.py#L405)). The projection
  of scope, actions, routes and Finding rights is per phase, as this
  invocation's own contract shows.
- **Governance readable, never writable, with both real refusals.**
  Compilation refuses a Consumer Request scope path at or inside
  `governance_dir`, or at the guidance path
  ([compile](../../../../src/workflow_coordinator/commissioning.py#L311)), and
  admission refuses a phase whose `authorized_scope` overlaps
  `policy.governance_paths` in either direction
  ([admission](../../../../src/workflow_coordinator/operator.py#L262)). Readability
  was confirmed empirically: this Hop's checkout carries
  `.wfc/governance/wfc-boundaries-skill-a2-001/` (bundle, `policy.yaml`,
  `request.yaml`, `task.md`) and the guidance file, while this phase's
  authorized scope is `docs/reviews/...` and overlaps none of it.
- **Git pinning of every versioned input, and the uncommitted-config
  consequence.** `verify_commission` re-reads the Request, the Consumer Config
  and every compiled byte with `_tree_text` at the Commission commit, plus the
  guidance both there and at its pinned `source_commit`
  ([verify](../../../../src/workflow_coordinator/frontdoor/verify.py#L70)).
  Authorization, by contrast, reads the config from the working tree
  (`(repository / config_path).read_text()`), and `_do_commit` commits only the
  compiled bundle plus `request.yaml` under `target_dir`
  ([commit](../../../../src/workflow_coordinator/frontdoor/lifecycle.py#L703)) — so an
  untracked or ignored config does pass authorization and then fails
  post-commit verification as `inconsistent`
  ([classification](../../../../src/workflow_coordinator/frontdoor/lifecycle.py#L757)),
  after the Commission commit. `wfc run --request` is a required plain
  filesystem path and `task` is inline in the request, so the statement that
  neither is the operator's to commit holds.
- **Three stacked tool policies, and no accidental security guarantee.**
  `_system_view_args` unshares PID and starts a new session but no network
  namespace, and binds `/usr`, the `/bin` family and narrow `/etc` read-only
  ([system view](../../../../src/workflow_coordinator/execution_boundary.py#L834));
  the repository itself is bound `--ro-bind` with writable paths derived from
  the authorized scope alone
  ([grant derivation](../../../../src/workflow_coordinator/execution_launcher.py#L497)),
  and `.git` is masked. Coordinator evidence runs with `subprocess.Popen` on
  the host, never in the view
  ([evidence runner](../../../../src/workflow_coordinator/evidence.py#L329)), so "a
  gate passing there proves nothing about a Hop's view" is exact. No
  isolation overclaim appears anywhere in the four files (checked for *fully
  isolated*, *complete isolation*, *guarantees isolation*, *cannot escape*).
- **Executable visibility grants nothing else.** `_preflight_boundary` checks
  only that the *provider* executable resolves under a view-visible root
  ([preflight](../../../../src/workflow_coordinator/operator.py#L162)); every other
  need is a separate grant or host fact. The `npm init` sentence stays an
  illustration: no `--bind`, `--ro-bind`, `node_modules` or mount instruction
  appears in the section, and it defers to the existing *Dependency discovery*
  section rather than restating it — that section already carries documented
  sources, evidence versus assumption, the committed
  `checkout_preparation_hook`, one report of what is missing, and "never
  install or change the host without authorization". Reuse over duplication
  here is the right call.
- **Stable boundary versus per-Commission grant; no resources DSL.**
  `boundary:` (default `direct`) and `checkout_preparation_hook:` are Consumer
  Config keys
  ([config](../../../../src/workflow_coordinator/frontdoor/config.py#L89)) that
  `verify_commission` re-reads from the Commission commit, so they change only
  by a committed change; `--execution-override` admits only
  `adapter`/`model`/`reasoning` per role
  ([overrides](../../../../src/workflow_coordinator/frontdoor/config.py#L145)), so a
  run cannot select a boundary. No declarative resources or mounts surface
  exists.
- **Optional qualification Commission.** `simple@v1` is a real supported
  single-Worker program
  ([programs](../../../../src/workflow_coordinator/frontdoor/request.py#L24)), and
  nothing in compilation or admission requires a prior qualification Run. The
  text recommends and never requires it, and says plainly that it qualifies
  only what it tried.

## Budget, tests and gates

- Per-file net lines: `SKILL.md` 193 → 200 (+7); `references/commission.md`
  194 → 229 (+35); `references/setup.md` 223 → 247 (+24);
  `references/stops-and-evidence.md` 200 → 200 (0). **Total +66 net**, inside
  the 70 maximum. Above the 30-45 target; given that each of the seven
  required distinctions carries a verified refusal or an explicit
  non-promise, compressing further would have cost accuracy, so the overrun is
  justified rather than slack.
- Budget-test changes are exact: the SKILL.md fourth-heading bound 95 → 98
  (actual 98) with `headings[1][0] <= 45` untouched (actual 45); the single
  shared 225-line reference ceiling replaced by per-file bounds (default 225,
  `setup.md` 247, `commission.md` 229, both the measured values), so one
  file's need no longer loosens the others; `SKQ_SKILL_GROWTH_BUDGET` 60 → 136
  and `SKQ_TOTAL_GROWTH_BUDGET` 450 → 1071. Measured independently with
  `str.split()` as the test does: skill 1675 → 1811 words (+136) and total
  6481 → 7552 (+1071). The previous skill budget was already saturated at 1735.
- The twelve added guards were verified mechanically rather than by reading:
  every content assertion in the ten new content tests (70 substring
  assertions, extracted from the test AST) resolves against the actual
  section text, every negative assertion is absent, the ordering assertion
  holds, and neither new section names a `CONSUMER_SPECIFIC_TOKENS` entry. The
  new text adds no fenced shell block and no pinned link, so the CLI drift and
  release-bump guards are unaffected, and the skill-related fixtures in
  `test_frontdoor_skill.py` and `test_release_tooling.py` are synthetic and
  digest-at-runtime, so they need no change.
- This agent shell has neither `pytest` nor `ruff`
  (`ModuleNotFoundError: No module named 'pytest'`), so `make lint`,
  `make format-check` and `make test` could not be run here. That is an
  agent-local environmental limitation, not a candidate defect; the declared
  gates `lint`, `format-check` and `task-check` are Coordinator-owned trusted
  evidence. `format-check` covers a fixed file list that does not include the
  changed test module, and `ruff` selects only `F`, so no line-length rule
  applies to the new assertion lines.

## Nonblocking observations

- `setup.md`: "nothing is granted that the Commission and the maintainer's
  configuration did not already authorize" is true of every repository and
  host-path grant, but the generated read-only system view (`/usr`, the `/bin`
  family, narrow `/etc`, `/dev`, a fresh `/proc`, a private `/tmp` tmpfs) is
  WFC's own construction rather than something the Commission authorized.
  Within the sentence's subject ("WFC enforces its own authorized boundaries")
  and next to the three explicit non-promises this does not mislead, but
  "nothing *of the repository or the host* is granted ..." would be strictly
  exact. Wording only; no contract is misstated.
- `commission.md`: the opening clause "Every versioned input is read from Git,
  not the working tree" is about the pinned re-read; authorization genuinely
  reads the config and request from the filesystem. The next two sentences say
  so ("passes authorization, then fails post-commit verification"), so the
  paragraph as a whole is accurate.
- `test_the_new_boundary_guidance_names_no_consumer_specific_token` is
  subsumed by the existing parametrized whole-file guard
  `test_generic_skill_names_no_consumer_stack_or_repository_layout`, which
  already checks the same token list over all four files. It follows the
  precedent set by the equivalent dependency-discovery guard, so it is left
  as is; removing both someday would lose nothing.
- The word-growth ceilings are now set exactly at the measured size, leaving
  no headroom, so the next wording change to any skill file must edit them.
  This matches the file's stated "ceilings, not targets" convention and the
  previous slice's saturated state; noted as a recurring maintenance cost, not
  a defect.
- Out of scope, reported as notes rather than escalations: the `225` default
  reference line bound remains the value raised for `setup.md` by the previous
  WorkItem, so `stops-and-evidence.md` (200 lines) still carries a loosened
  default; `tests/unit/test_frontdoor_skill.py` was in scope and correctly
  needed no change.
