# Beta-5 candidate B5-C2: name a directory-shaped CommitIntent path in trusted_commit's diagnostic

Implement candidate **B5-C2** exactly as specified in section "B5-C2" of `docs/warm_storage/post-beta-planning/beta5-failure-economics/03-beta5-candidates.adoc` (problem, "The smallest change", "What changes for the reader", "Files likely touched", "Tests and evidence" (i) to (vii), "Risks"). The maintainer accepted the candidate on 2026-12-26, including the recommendation to record the change as a diagnostic only: it decides nothing between Option 1 and Option 2 of `docs/backlog/BUG-WFC-COMMIT-INTENT-DIRECTORY-PATH-RECONCILIATION.adoc`, and the BUG note says so.

## Decisions for the open point of the specification
The specification leaves open whether, when `missing` holds several directories, the diagnostic names every one. Decision: name every directory of `missing` in one message, in sorted order, using the existing `bounded_path_commit` text per directory joined as that function's style allows; a path in `missing` that is not a directory keeps today's behaviour and is reported by the existing refusal when no directory is present. The change must not alter which inputs reach a commit: it only changes the text of refusals that already happen (the invariant in the specification).

## Scope and constraints
File-exact scope: `src/workflow_coordinator/git_facts.py`, `tests/unit/test_git_facts.py`, `docs/backlog/BUG-WFC-COMMIT-INTENT-DIRECTORY-PATH-RECONCILIATION.adoc`, and the review artifacts `docs/warm_storage/post-beta-planning/beta5-failure-economics/b5c2-broad-review.adoc` and `b5c2-focused-review.adoc`. If a pinning test outside this scope asserts the text you change (the specification names `tests/unit/test_slice4b_git_authority.py`, `tests/unit/test_operator.py` and `tests/unit/test_bounded_path_commit.py` as expected not to change), do not edit it: record exact paths and the reason in the review artifact and the handoff and stop with a scope escalation. No weakening of any assertion, of Trusted Commit, of scope enforcement or of evidence. Do not touch `bounded_path_commit` behaviour.

## Rules
Commit only through CommitIntent with file-exact paths naming only the files you changed in that Hop, one regular file per path, never a directory and never a path you left untouched; if you change nothing, report no CommitIntent. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Do not rely on the full suite in your sandbox: it fails there for sandbox-bound reasons; the trusted evidence commands judge. Writing style for every document you touch: avoid unnecessary absolute, negative and completeness claims; state design-relevant facts with their evidence.

## Pre-scan before any edit (mandatory)
Before editing, search `src/` and `tests/` once for every place that pins or parses the refusal texts of `trusted_commit` ("unexpected dirty path", "no worktree mutation", "is a directory, not a leaf"). If a file outside the scope must change, edit nothing and escalate as described above. The rule forbids edits only when it fires; once it does not fire, the review artifacts are written by the review phases.

## Acceptance

Tests (i) to (vii) of the specification exist and each of (i), (ii) and the type-change test (iv) fails against the old implementation; the check is keyed on `missing` only, runs before the first mutating Git command and before `before_mutation`; the BUG record carries a dated note that the diagnostic changed and the option choice did not.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
