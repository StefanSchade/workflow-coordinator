# Deterministic fix of a third family of load-dependent test failures (tiny timeouts racing child start-up)

After the connection-cap and sentinel flakes (`wfc-flk2-001`, merged), the trusted baseline `test` of a new Run failed once more under host load, in a different place: `tests/unit/test_claude_adapter_conformance.py::test_subprocess_tmpdir_is_cleaned_up_even_on_timeout` with `FileNotFoundError` reading the file the fake child was to write. Read `docs/backlog/BUG-WFC-LOAD-DEPENDENT-RETRIEVAL-SERVER-TEST.adoc` (flake records and the two earlier fixes) first. Fix this family at its cause; no gate or evidence requirement is weakened.

## Operator analysis (verify it, do not take it on trust)
The test runs a fake `claude` executable (a Python script) with `request(tmp_path, timeout=0.05)`. The adapter kills the child at the timeout. The child only writes the observation file after the Python interpreter has started; under host load interpreter start-up can exceed 50 ms, so the child is killed before it writes and the test reads a file that never appeared. The same shape exists in `test_nonzero_valid_looking_output_and_timeout_partial_output_are_transport_only` (timeout 0.05, expects `"partial"` in the child's stdout) and, with a 0.3 s timeout, in the parametrized adapter test that expects the *success* and *nonzero* modes to finish before the timeout (about lines 230-295: under load a 0.3 s timeout can fire in a mode that must not time out). `tests/unit/test_mcp_bridge_client.py:325` uses `timeout=0.05` too; check whether it races a child or only a deliberate wait.

## What to do
1. Verify the analysis in the code (adapter timeout handling in `src/workflow_coordinator/claude_adapter.py` and the tests). Search the whole `tests/` tree for the same pattern: a short timeout, deadline or `sleep` window that a started child process or thread must beat (for example `timeout=0.`, `time.sleep(0.`, short `join(`/`wait(` timeouts, `deadline` loops with a small constant). Report every occurrence with your classification (exposed / deliberate wait that cannot race / not applicable). Fix every *exposed* occurrence in the files in scope; list exposed occurrences in other files without editing them.
2. Make the tests deterministic without weakening any assertion: a test that needs the child to have started and then be killed by the timeout must give the child a generous timeout (several seconds, so that start-up under load cannot reach it) and the child must block much longer than that; a mode that must *not* time out must get a timeout far above any plausible start-up (tens of seconds). Prefer synchronising on an observable event (a file the child publishes atomically, see the helper added by `wfc-flk2-001` in `tests/unit/test_evidence_process_lifecycle.py` and its reasoning) over any shorter constant; keep the added wall-clock small and say what it is. Do not add retry loops and do not lengthen timeouts of production code.
3. If the adapter itself shows a real defect (a race in the production timeout path), do not fix it here: record it precisely and escalate in the handoff.
4. Update the backlog record and `_open.adoc` card with the verified cause, the fix, the complete occurrence list, and what stays unverified.

## Rules
Product code is not in scope. Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; use `-p no:cacheprovider`). Your own `pytest` runs are exploratory; the trusted `test` takes about 20 minutes. Do not weaken or delete an assertion.

## Pre-scan before any edit (mandatory)
Find every test, document and skill text that pins or reproduces anything you change. If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file.

## Acceptance

Cause verified; every exposed occurrence in scope fixed deterministically; occurrences elsewhere listed; no assertion weakened; trusted evidence passes; the record states proven cause versus remaining hypotheses.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
