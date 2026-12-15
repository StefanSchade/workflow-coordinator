# Broad review — WI-WFC-SKILL-AUTONOMY-FRICTION-004

- Run: RUN-03bed66b97a240f1b5d901b33f1bb1a7
- Baseline: `37ee28b7542020198da9f4eb000178975bb06d72` (commission commit)
- Current Hop: **H002 (first broad review)** over `47342a828cc883b9d1ea16b468ba5c4c538c511e` (H001)
- Verdict: **changes_required** — one blocking finding (F001, below). Route: `correction`.

## H005 (renewed broad review) — verdict: accept

- Baseline for this Hop: `f1fa3f99b7f8d66d22fc273b746597fc430757fd` (H004 focused
  review, F001 resolved). Reviewed the whole product against the task, not
  only H003/H004's correction, per policy.
- **Scope since H002's baseline (`47342a8`).** `git diff --stat 47342a8..f1fa3f9`
  (excluding `docs/reviews/`) shows only `tests/unit/test_agent_skill_content.py`,
  +39 lines (H003), confirmed against H004's own account. `SKILL.md`,
  `references/commission.md`, code and consumer config are untouched since
  H002, so none of H002's already-passed table rows (contradiction fix,
  launch-grants-nothing wording, budget-extension wording, scope-discovery
  generalization, Worker-contract-violation wording, monitoring cadence,
  boundary preservation, no invented mechanism, item-numbering consistency,
  exact size-cap arithmetic) can have regressed; independently re-read in
  this Hop directly against the committed `SKILL.md` and `commission.md`
  rather than re-trusted from H002's table, and found unchanged.
- **F001 (the three named authorization scenarios lacked dedicated,
  both-direction conformance-test coverage) — independently re-verified
  resolved.** Read `tests/unit/test_agent_skill_content.py` lines 1428-1476
  directly: `test_budget_extension_already_given_counts_but_is_still_never_self_granted`
  (pre-existing), `test_scope_expansion_already_authorized_proceeds_but_unapproved_stays_an_ask`,
  and `test_configuration_change_already_authorized_proceeds_but_unapproved_stays_an_ask`
  each bind one Authorization item-5 phrase naming the scenario (`"widening
  scope, authority, program or Hop budget"`; `"a push, tag, publication or
  configuration change"`) to item 6's already-covers/no-second-ask clause and
  its stays-a-new-ask clause, asserting document order. Recomputed all index
  positions independently against the real, committed `SKILL.md` Authorization
  section (not taken from H003's commit message or H004's offsets): order
  holds for both new tests. No `SKILL.md`/`commission.md` prose was touched to
  make this pass, matching H002's "additive to the test file only" remedy.
  F001 is resolved; this is not a new Finding, consistent with the Run's
  existing Finding ledger (`F001|state=resolved`).
- **Exact size-cap arithmetic re-measured directly from the files** (not
  trusted from either prior table): `SKILL.md` word count = 2066 =
  `1675 + 136 + 255` (`SKQ_BASELINE_SKILL_WORDS + SKQ_SKILL_GROWTH_BUDGET +
  FRICTION004_SKILL_ALLOWANCE`), exactly matching the test's own cap, no
  slack. Total across all four skill files = `2066 + 2047 + 1909 + 1917 =
  7939` = `6481 + 1071 + 49 + 338`, exactly matching the test's total cap.
  Both caps are the measured need, not headroom; unchanged since H002
  because no SKILL.md/reference prose moved in H003.
- **New lines' compliance.** The three new/retained scenario tests
  (1428-1476) stay under the project's 100-character `ruff` limit on manual
  inspection; `python3 -m py_compile` on the file succeeds.
- **No code, consumer config, `.wfc/` leaf, or runtime/installation change**
  anywhere in `37ee28b..f1fa3f9`; the skill was not installed in this Hop.
- **Housekeeping note (non-blocking).** Running a shell command from inside
  the skill directory (`src/workflow_coordinator/agent_skill/wfc`) during
  this Hop's independent word-count re-measurement created a transient,
  git-ignored `.claude/` artifact under that path, as the task text warned;
  removed before this Hop's commit. `git status --porcelain` shows no
  working-tree change from this Hop other than this review artifact; the
  handful of top-level untracked dotfiles (`.bash_profile`, `.claude/`,
  `.gitconfig`, etc.) predate this Hop and are session/sandbox environment
  mounts outside the repository's own tree, not product artifacts.
- Coordinator-trusted evidence for this Hop: lint, format-check, task-check
  and docs-render all pass (exit 0).
- **Disposition.** No blocking Finding. Verdict **accept**, forward route
  `accept` per policy (no blocking issue routes to `correction`).

## What was checked

Reviewed range `37ee28b..47342a8`: 3 leaves changed (`SKILL.md`,
`references/commission.md`, `tests/unit/test_agent_skill_content.py`), all
inside the WorkItem scope. No code, consumer config, or `.wfc/` leaf is
touched (`git diff 37ee28b..47342a8 --stat` confirms only the three files).
The skill was not installed.

| Acceptance property | How it was checked | Result |
| --- | --- | --- |
| The Authorization items 5/9 contradiction the operator rejected is actually fixed | Traced the new item 4 (names which of four things an undecided fact is), item 5 (unchanged list of never-delegated acts), and new item 6 ("A launch grants nothing by itself; an instruction already given is not re-asked") end to end. Item 6 resolves the contradiction: item 5's enumerated acts still always need the human's *own* instruction, but that instruction can already exist (this session's own earlier words, a standing instruction, an approved decomposition) and then needs no second ask, while an act the human never actually addressed stays a new ask regardless of how strongly the goal seems to need it. No remaining absolute "always ask" reading stands uncontradicted by item 6. | Pass |
| A launch alone never grants a withheld act, distinguished from prior explicit authorization | Item 6, first two sentences, read together with the Hop-budget clause in `commission.md` ("already given counts, a launch never substitutes for it"). | Pass |
| Budget extension still needs explicit authorization, which may already have been given | `commission.md` Hop-budget paragraph, same clause; `an agent never extends a budget on its own` is unchanged. | Pass |
| Scope-discovery error (entry 37) generalized beyond moves/deletes | `commission.md` "Scope and the scope ceiling": "The same tracing applies to a behaviour change that is not a move or delete: search for every caller and coupled test the change affects". | Pass |
| Worker contract violation (entry 37) addressed without assuming repetition fixes it | `commission.md` "A note is not an escalation": "Stating this is necessary preparation, not a proven remedy -- a Worker may still combine them; expect the stop and work it through `stops-and-evidence.md`'s recovery table rather than treat repeating the instruction as having fixed it." | Pass |
| Monitoring cadence: ~15 min default, adjustable, no 1-minute polling, sessions can stop | `SKILL.md` loop step 6: "about 15 minutes by default, adjustable to what the human asks, never a one-minute poll... A monitor or this session can stop before the Run does; on return, re-read `wfc status` instead of assuming either is still active." | Pass |
| No weakening of WFC admission, Git, or user-restriction boundaries | Item 5's enumerated never-delegated acts, the `## Never` section, and the `AUTHORITY_RULES` phrases (`no self-initiated widening`, `no self-initiated budget extension`, `no promotion, publication or reinstallation`, Finding-authority, `.git/` by hand) are all byte-identical to the pre-H001 text apart from item renumbering. | Pass |
| No invented mechanism, no code/config change | `git show --stat` for H001: only the two skill Markdown files and the test file. | Pass |
| Internal item-numbering consistency after inserting item 6 | Items 7/8/9 renumbered; the one internal cross-reference (`SKILL.md` loop step 7, "Authorization item 9") updated; no stale "item 8" reference remains. Verified by reading the full Authorization section and the loop section. | Pass |
| Size caps raised only by the named, exactly measured allowance | Recomputed independently: `SKILL.md` 2066 words = `1675 + 136 + 255` exactly; total 7939 words = `6481 + 1071 + 49 + 338` exactly; `commission.md` 236 lines = its new cap exactly; `SKILL.md` 218 lines (cap 300); fourth-heading bound 113 = actual line 114 of "When WFC fits" minus 1, exactly; Authorization still begins at line 45 ≤ 45. Every cap is the measured need, not slack. | Pass |
| Conformance tests covering the three named scenarios (previously authorized config migration, scope expansion, budget extension; unapproved equivalents must still be asked) | See **F001** below. | **Fail** |
| Skill conformance suite runs clean | Agent-side only (not Coordinator-trusted evidence; pytest/ruff are not installable in this sandbox without an approval surface this session lacks — a disposable local harness importing the real test module with a minimal in-process `pytest` stub, run against the real skill files). All 96 resulting test invocations (including every parametrized case) pass, `python3 -m py_compile` on the edited test file succeeds. | Pass (exploratory only) |

## F001 — the three named authorization scenarios lack dedicated conformance-test coverage; config migration has none at all

**Claim required by the task.** "Add conformance tests covering previously
authorized config migration, scope expansion, and budget extension;
unapproved equivalents must be asked. The reviewer must test these scenarios
and reject contradictory unconditional wording." This names three concrete
scenarios the committed test suite must cover, each in both directions
(already-authorized proceeds without a renewed ask; unapproved stays an ask).

**What H001 actually added** (`tests/unit/test_agent_skill_content.py`,
the new block starting at the `WI-WFC-SKILL-AUTONOMY-FRICTION-004` banner):

- **Budget extension**: `test_budget_extension_already_given_counts_but_is_still_never_self_granted`
  (lines 1428-1437) is a real, named, both-direction test: it asserts the
  already-given clause ("already given counts, a launch never substitutes
  for it") and the never-self-granted clause ("an agent never extends a
  budget on its own") together.
- **Scope expansion**: no test names this scenario. The only candidate,
  `test_an_item_5_act_the_human_never_addressed_stays_a_new_ask` (lines
  1411-1425), checks the fully generic item-6 "never addressed" sentence and,
  separately, that the generic "widening scope, authority, program or Hop
  budget" phrase from item 5 is still present — it does not connect the two,
  and it does not test the "already-authorized scope expansion proceeds
  without a renewed ask" direction at all. Its own docstring claims it covers
  "an unapproved scope expansion or equivalent", but the assertions are
  scenario-agnostic restatements of rules already pinned elsewhere
  (`test_a_launch_grants_nothing_but_an_already_given_instruction_is_not_reasked`,
  lines 1403-1409, and the pre-existing `AUTHORITY_RULES["no self-initiated
  widening"]`, line 498).
- **Config migration**: no test names this scenario at all. `grep -n -i
  "migrat"` over the test file matches only line 862-863, the pre-existing,
  unrelated `test_skill_does_not_describe_config_schema_migration`, which
  bans the substring "migrat" from the skill text and is not about
  authorization. (That ban is itself a correct, pre-existing constraint —
  the generic skill must not describe this repository's own format-1→2
  migration — but it means a scenario test for this case has to be phrased
  through item 5's generic "a push, tag, publication or configuration
  change" clause plus item 6, not through the word "migration" in the skill
  text.) No test does this.

**Why this blocks.** This is a reproduced miss of an explicit, itemized
acceptance criterion ("add conformance tests covering [three named
scenarios]"), not a defect in the underlying wording — the wording itself is
sound (see the "contradiction" row above, Pass) and the fix is cheap: two
short, narrowly scoped tests, reusing phrases already committed and already
pinned individually elsewhere, following the same pattern as the budget-
extension test that already exists. The task's own text anticipates exactly
this kind of small, individually justified addition ("Add only necessary
skill conformance tests"), and the operator's rejection of the prior candidate
was specifically about this contradiction being verifiably resolved across
all three cases the maintainer named, not only one of them.

**Feasible remedy.** Add two tests next to the existing budget-extension one,
each binding one item-5 phrase to item 6's two halves:

- A scope-expansion test asserting (a) `"widening scope, authority, program
  or Hop budget"` (item 5) and (b) that the already-given direction
  (`"needs no second ask when"`, item 6) and the never-addressed direction
  (`"stays a new ask"`, item 6) both apply to it — e.g. by asserting the
  three phrases co-occur in the same Authorization section, as the existing
  `test_the_delegation_item_and_the_clarification_do_not_contradict` already
  does for the stated-facts/delegation pair.
- A config-migration test asserting item 5's `"a push, tag, publication or
  configuration change"` phrase is present and reading it together with item
  6's two halves, with a docstring that states explicitly why the word
  "migration" itself cannot appear (the pre-existing ban) and that a config
  migration is treated as an instance of this item-5 clause.

No change to `SKILL.md` or `commission.md` prose is needed for this fix; it
is additive to the test file only, so none of the measured word/line budgets
in this review move.

## Non-blocking observations

1. **Untrusted input unreachable, as H001 reported.** `candidate.patch` under
   the sibling scratch worktree is still not present/readable in this
   sandbox (`ls`/`find` confirm only an empty `tmp/` tree). Confirmed again
   independently in this Hop; this is an unchanged agent-local environmental
   limitation, not a product fact, and the review proceeded from the task's
   own description of the rejected candidate's defect.
2. **Item 5's own cross-reference wording is unchanged and still correct.**
   "Not withheld by item 5" (item 9) still names the item that actually
   lists the never-delegated acts; renumbering items 7-9 did not disturb it.

## Agent-side validation performed in this Hop

Not Coordinator-trusted evidence. `pytest`/`ruff` are not installed in this
sandbox and `pip install` (even into a scratch venv under `$TMPDIR`) requires
an approval surface this session does not have, so neither tool could be
invoked directly. As exploratory validation only, a disposable, in-process
`pytest`-stub harness (not committed, written and run entirely under
`$TMPDIR`) imported the real `tests/unit/test_agent_skill_content.py` against
the real skill files and called every one of its test functions, including
every parametrized case: 96 of 96 passed. `python3 -m py_compile` on the test
file also succeeded. Word/line counts and heading positions in the table
above were recomputed directly from the committed files, not taken from the
Work Item's own stated figures. `git status` shows no working-tree change
from this Hop other than this review artifact.
