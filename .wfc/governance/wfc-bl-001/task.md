# Backlog records for four observed defects and lessons

Create backlog records following `docs/backlog/README.adoc` (read it first: naming, status lines, registration in `docs/backlog/_open.adoc`, category) for the findings below. Use exactly the facts given; where a fact is not given, write "not established". Record candidates for a fix and the open questions, but implement nothing and change no source, test or config file.

1. `BUG-WFC-TEST-DEPENDS-ON-INHERITED-SIGINT`: `tests/unit/test_evidence_process_lifecycle.py::test_engine_sigint_during_observe_ends_the_evidence_group` fails when pytest runs as a background job of a non-interactive shell, because such a job inherits SIGINT as ignored (SigIgn mask lacks the SIGINT bit only after the starter restores it). Observed four times on 2026-12-22/23 as a baseline-probe failure (`wfc run: baseline probe command 'test' failed with exit code 2; no provider ran`, exit 23, no Hop charged) when a launch script was started from within a script or loop; each time `.pytest_cache/v/cache/lastfailed` contained only this test. Operator workaround: a launch wrapper restores SIGINT to default through a Python exec before running `wfc run`. Candidate fixes: the test establishes the signal disposition itself for the process under test; or the baseline probe/evidence runner normalizes it; or the test is skipped with an explicit reason when the disposition is inherited as ignored. Note that the Run is lost in a way the operator cannot see before ~20 minutes of baseline.
2. `BUG-WFC-LOAD-DEPENDENT-RETRIEVAL-SERVER-TEST`: `tests/integration/test_retrieval_server_process.py::test_one_client_at_a_time_reconnection_and_the_connection_cap` failed once at the assertion near line 540 (`lines[-1] == {..., 'kind': 'exit', 'calls': 2, 'refused_connections': 2}` with actual `refused_connections: 1`) in a Run baseline on 2026-12-23 while two other Runs' baselines and providers were active on the same host; the same suite passed in other baselines the same day. Hypothesis (unverified): the refused-connection counter is read before the sidecar has processed the second refused connection (a timing race). Candidate fixes: wait for the condition (poll the call log with a bounded timeout) instead of asserting immediately; make the counter's visibility deterministic. Record that an earlier operator hypothesis blaming `test_git_read_server` was wrong and unproven.
3. `FRICTION-WFC-STAGED-INPUTS-INVISIBLE-UNDER-BUBBLEWRAP`: inputs staged into the checkout under `build/wfc/inputs/` (the L1 operator's pattern for forensic evidence) were NOT visible to the Hops of Run `wfc-pause-001` under `boundary: bubblewrap` (the Worker reported the directory absent from its filesystem; the analysis therefore had to rely on committed measurement records). Under `direct` such staged inputs were readable. Cross-reference `docs/backlog/FTR-WFC-CROSS-REPOSITORY-READ-ACCESS.adoc`, `context_view`, and the quick win QW1 (`docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/qw1-resource-preflight.adoc`, E1 `required_inputs`, E2 effective read view); candidate: a declared, preflighted way to hand read-only inputs to a bubblewrap Hop, and `wfc plan` stating it. Not established: whether `context_view` of the checkout already makes an ignored path visible.
4. `FRICTION-WFC-L1-OPERATING-PRACTICE-FOR-SKILL-REVISION`: two items reserved by the maintainer for the later skill revision: (a) canonicalize the forensic practice used so far (staging read-only inputs, pre-scan rule before editing, citing exact evidence, labelling claims verified/unverified, never trusting an agent's own test runs over the Coordinator's evidence); (b) a stable integration checkout: integration into `main` from one stable checkout, with salvage work (successors, recovered candidates) kept in separate worktrees; record what the problem was (integration and salvage in the same working tree, fragile cleanups) as far as it is established by the repository's own history, without inventing specifics. Link both to the existing backlog items on skills if any exists.

Register all four in `docs/backlog/_open.adoc`.

## Pre-scan before any edit (mandatory)
Search `docs/backlog/` for existing records on the same subjects (signal handling, retrieval server test, cross-repository read, skill revision). If one exists, do not duplicate it: extend it only if it is inside the scope below, otherwise escalate at once with kind `scope`, listing it with line numbers, with NO CommitIntent and no changed file.

## Rules
Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file. Trusted evidence is what the Coordinator runs.

## Acceptance

Four records exist, follow the backlog conventions, state only the facts given, are registered in `_open.adoc`, cross-reference correctly; trusted evidence passes.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; a durable review artifact is always written, also when escalating.
