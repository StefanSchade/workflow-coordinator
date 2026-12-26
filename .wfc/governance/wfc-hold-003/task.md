# Execution control, slice P1: the dispatch hold

Implement slice **P1 -- the dispatch hold** of `docs/backlog/FTR-WFC-CONTROLLED-PAUSE-BETWEEN-HOPS.adoc` exactly as that record specifies it (sections "Invariants", "Design", "File-exact scope" P1, and the slice "P1 -- the dispatch hold" with acceptance criteria AC-P1-1 to AC-P1-9, test strategy and regression-risk notes). Background, verified mechanics and the cross-capability principles: `docs/warm_storage/post-beta-planning/pause-pacing-limits/README.adoc`, `current-state.adoc` and `design.adoc`.

The maintainer's decisions for this slice (recommended there, not objected to): **D1(a)** a held Run stops and exits, `wfc resume` continues it (the engine never waits in place); **D2(a)** `stop_reason="dispatch_hold_requested"` within the existing awaiting-human status, with a third pure recovery predicate, and no new `RunStatus`; **D3(a)** releasing a hold and resuming are two separate acts, so withdrawing a hold can never start a provider.

## Scope and constraints
The file-exact scope is the table of the FTR's P1 section plus the FTR's own status line and the two review artifacts; the Commission's `--scope` entries are exactly these files. Slices P2 (operator surface in `wfc status`, report projection and `wfc resume --preview`), classification, pacing and any provider-limit logic are **out of scope**. Do not change the Level-1 skill files (their installation is the maintainer's), `scripts/`, `.github/` or configuration.

Hard invariants: the hold decision is a pure function and the engine only applies it; a hold never dispatches a provider, mints an invocation identity, creates a provider channel, charges a Hop or alters any `run.json` field except `status`, `stop_reason` and `human_question`; `wfc hold` performs no Git operation and writes nothing into the repository; the existing recovery predicates must diagnose exactly as before; no existing assertion may be weakened; no gate, trusted-commit, scope, evidence or review requirement is relaxed; a malformed or foreign hold refuses the dispatch by name.

## Salvaged starting point (read first; SALVAGE PRESERVES WORK, NOT AUTHORITY)
The checkout's HEAD contains commit `6b527085`, a maintainer-owned, non-authoritative salvage commit of the candidate of a predecessor Run (`wfc-hold-002`, Run `RUN-d9a78baa54bf4671a7434eda5b80166f`). It is not a trusted Hop result, not reviewed, not accepted, and carries no correctness credit. The assurance baseline is the commit before it, `main` at `18d1648e`; the independent review judges the complete resulting slice (every salvaged line) against that baseline and against AC-P1-1 to AC-P1-9, never only your delta on top of the salvage commit. Every salvaged line is unverified candidate material: keep, change, replace or remove it after your own inspection; you own what you keep.

What is known about the predecessor, without being a verdict on the code: its trusted `test` evidence was green in its last Hop, after two earlier failures that no Hop could see. The first was a test that forbade the Git verb `status` while the engine's read-only checkout identification legitimately runs `git status --porcelain=v1`. The second was a test file out of scope for the slice calling `_diagnose_recovery` without the two new keyword arguments. The predecessor stopped because its last CommitIntent listed paths that had no worktree mutation, so the Trusted Commit refused; no code defect caused the stop. Open questions the predecessor recorded in its summaries and that review must judge: the predicate count (the FTR says third, the code already had three), a second stop reason for a malformed or foreign hold record (`dispatch_hold_unreadable` next to `dispatch_hold_requested`), the exact wording "no Git operation" for `wfc hold`, and the test seam for `_diagnose_recovery`.

Your CommitIntent must name only paths you actually changed in this Hop, one regular file per path, never a directory and never a path you left untouched; if you change nothing, report no CommitIntent. Do not rely on the full suite in your sandbox: it fails there for sandbox reasons (read-only `/tmp`, user namespaces, `git rev-parse` exit 128); run the four slice test files, `tests/architecture` and the files you touch. The trusted evidence is authoritative.

## Rules
Commit only through CommitIntent with file-exact paths; never change directory in a Bash call; no Git write commands; leave no untracked or ignored file.

## Pre-scan before any edit (mandatory)
Before editing, search the repository once for every file that pins or enumerates what this slice changes -- tests asserting the set of stop reasons or recovery classes or the archive allow-list, the command surface and CLI dispatch, the semantic-model state table, documents and skill-content tests that list commands, architecture tests on module boundaries and imports. If any file outside the scope must change, do NOT edit: escalate with kind `scope` listing ALL such files with their line locations in ONE message and submit no CommitIntent.

## Acceptance

AC-P1-1 to AC-P1-9 of the FTR are met and each has a test that fails without the implementation; the named existing test files are extended without weakening any assertion; the operator-manual and semantic-model texts are updated; the FTR status line records the implementation honestly (implemented, qualification runs still open); lint, format-check, docs-render and the trusted `test` pass.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item. The two live qualification runs named in the FTR are not part of this Commission.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
