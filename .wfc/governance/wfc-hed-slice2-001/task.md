# HED slice 2: baseline measurement script (before-population)

Implement the *measurement tooling* of slice 2 in `docs/warm_storage/post-beta-planning/hop-evidence-diagnostics/04-implementation-slices.adoc` (section 8.3, "Slice 2") and `06-maintainer-decisions.adoc`. The maintainer released the baseline measurement. This Commission delivers the script, its tests and the metric definitions; the operator runs the script on the private archive afterwards and records aggregates.

## Decisions
* Metric definitions are written first, in `07-baseline-metric-definitions.adoc`, before the script: *reaction length*, *budget exhaustion with a red gate*, *same-bytes status groups* (group key `end_head`, `command_name`, `argv_digest`; two or more distinct statuses; split by the pairs `error`-then-other, `fail`-then-`pass`, `pass`-then-`fail`, and by re-run-within-one-Hop versus Hops that commit nothing). The *naming* and *diff relevance* metrics are out of scope (the first is agent-attributed text, the second is an after-change metric). Say so.
* Every metric states its source field, its unit, how a Run is excluded (and counted as excluded with the reason) and what the metric does not show. No benefit claim.
* The script is read-only: it opens archive files for reading only, never writes under the archive root, never follows paths outside it, and writes its report only to stdout or to a path the caller names outside the archive root. Output is aggregates only: counts, shares, per-Commission and per-model groupings by opaque index, never Run text, task text, summaries, diagnostics or paths of consumer repositories.
* Input: an archive root passed on the command line; the script reads `run.json` and the hop journal in the layouts that `src/` reads today (read `src/workflow_coordinator/hop_journal.py` and the archive layout code; do not guess field names). A Run whose files do not parse is counted as unreadable, not skipped silently.
* The report states the population: number of Runs read, number with at least one non-pass evidence observation, distinct Commissions, distinct models, and whether the 10-Run/3-Commission/2-model threshold of 04 section 8.3 is met. Below the threshold it says "shipped, not qualified" applies.

## Scope and constraints
File-exact scope: `scripts/wfc_hed_baseline.py` (new), `tests/unit/test_wfc_hed_baseline.py` (new), `docs/warm_storage/post-beta-planning/hop-evidence-diagnostics/07-baseline-metric-definitions.adoc` (new), and the two review artifacts. No `src/` change, no Makefile or gate change, no archive content, no consumer-specific names. Tests use small synthetic fixtures built in `tmp_path`, covering: a Run with a red gate then a fix, exhaustion with a red last attempt, each same-bytes pair, an unreadable Run, a read-only guarantee (archive tree bytes unchanged after the run), and the population statement below and above the threshold.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path; an absent scope entry authorizes exactly one new regular file. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored files. A new `.adoc` file is catalogued by the operator after the Run, not by you.

## Acceptance

Definitions precede and match the script; every metric of 04 section 8.3 that is in scope is computed; the script is demonstrably read-only; tests pass and fail on a deliberately wrong definition (state one mutation you checked); lint, format-check and tests pass.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
