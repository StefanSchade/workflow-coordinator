# Deterministic fix of two intermittent test failures (connection-cap counter, sentinel read)

Two trusted-`test` flakes caused 10 failures in 19 observations in an earlier work package and exhausted its Hop budget. Fix both at the cause, without weakening any assertion or gate. Records: `docs/backlog/BUG-WFC-LOAD-DEPENDENT-RETRIEVAL-SERVER-TEST.adoc` (read first, including the 2026-12-24 update).

## Flake 1: `refused_connections` read too early
Failing assertion: `lines[-1] == {..., 'kind': 'exit', 'calls': N, 'refused_connections': 2}` showing 1, in the four tests named `test_one_client_at_a_time_reconnection_and_the_connection_cap` in `tests/unit/test_git_read_server.py`, `tests/unit/test_retrieval_server.py`, `tests/integration/test_git_read_server_process.py`, `tests/integration/test_retrieval_server_process.py`.

Operator analysis (verify it, do not take it on trust): in `_accept` of `src/workflow_coordinator/git_read_server.py`, `src/workflow_coordinator/retrieval_server.py` and `src/workflow_coordinator/mcp_bridge.py` the refused connection is closed (`connection.close()`) *before* the counter is incremented. A client observes the end of file, the test proceeds to stop the sidecar, and the terminal `exit` line can be written (under the log lock, in `_stop`) before the increment executes. Under host load the window is hit. The deterministic fix is to increment the counter *before* closing the refused connection, so that the observable close implies the counted refusal. Check every place where a refusal or the budget refusal (`refused_after_budget`) has the same close-then-count order, fix the same way, and say what you checked. Add or adapt a test that pins the ordering deterministically (for example by observing the counter at the moment of close) without relying on timing; do not add sleeps.

## Flake 2: sentinel read racing the writer
Failing test: `tests/unit/test_evidence_process_lifecycle.py::test_observe_ends_the_evidence_group_when_interrupted_during_supervisor_arming`; it failed once with an empty sentinel read.

Operator analysis (verify): the test waits for `Path.exists()` of the sentinel files and then `int(read_text())`; the writers use `Path.write_text`, which creates (truncates) the file before writing, so a reader can see an existing but empty file. Fix by making the *reader* wait for non-empty, parseable content under the existing deadline, or the writer publish atomically (write to a temporary name in the same directory, then `os.replace`) -- whichever is smaller and keeps the test's meaning. The same pattern occurs at other places in the same module (search for `read_text()` after `exists()` waits, including the child-process driver templates); fix all occurrences in this module with one small shared helper, and report whether other test modules use the same pattern (do not edit modules outside the scope; list them).

## Rules
* No assertion is weakened, deleted or loosened; no timeout is lengthened to hide the race; no retry loop around a whole test; no change to `.wfc/config.yaml`, gates or evidence commands.
* Product changes are limited to the ordering fix in the named server modules (and `mcp_bridge.py` if it has the same order). Behaviour, log format and counters' meaning stay byte-identical.
* Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file (`PYTHONDONTWRITEBYTECODE` is set; use `-p no:cacheprovider`). Trusted evidence is what the Coordinator runs; your own pytest runs are exploratory, and the trusted `test` takes about 20 minutes.
* Update the backlog record with the verified cause and the fix, and the `_open.adoc` card; state in the record what remains unverified (for example whether host load was the only trigger).

## Pre-scan before any edit (mandatory)
Before editing, find every test, document and skill text that pins or reproduces anything you change (search the exact strings and function names in `tests/`, `docs/`, `examples/`, `src/workflow_coordinator/agent_skill/`). If any lies outside the granted scope, do NOT edit anything: escalate at once with kind `scope`, listing every such file with line numbers in ONE message, and submit NO CommitIntent and change no file.

## Acceptance

Both causes are verified in the code and fixed deterministically; the ordering is pinned by a non-timing test; no assertion weakened; trusted evidence (lint, format-check, test) passes; the record states proven cause versus remaining hypotheses.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
