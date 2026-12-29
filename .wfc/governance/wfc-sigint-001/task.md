# Make the engine-SIGINT evidence test independent of the inherited SIGINT disposition

## The defect
`tests/unit/test_evidence_process_lifecycle.py::test_engine_sigint_during_observe_ends_the_evidence_group` starts a separate "engine" process (`engine_driver.py`) with `subprocess.Popen` and sends it a real `SIGINT`, asserting that the whole evidence group ends. When the pytest process itself runs with SIGINT *ignored* (the disposition a background job of a non-interactive shell inherits: `cmd &` from a script, `nohup cmd &`), the child inherits the ignored disposition across `exec`, no `KeyboardInterrupt` is ever raised in the engine, and the test fails on `assert not _alive(leader_pid)`. The test then depends on how its parent was started, not on the product behaviour. The failure was reproduced: normal start passes; `(trap '' INT; python -m pytest ...)` fails. It cost a Commission twelve Hops because the Operator's launch scripts inherited the ignored disposition (those scripts are fixed; the test is still fragile).

## What to do
Make the test deterministic with respect to the inherited disposition: the engine process the test starts must start with SIGINT at its default disposition, whatever the test process inherited (for example by resetting `SIGINT` to `SIG_DFL` first thing in the driver template, or with `preexec_fn`; choose the more robust and simpler one and say why). Search the same file and the other tests that signal a child (`grep` for `SIGINT`, `send_signal`, `os.kill` in `tests/`) for the same dependency on the inherited disposition and fix only what is inside the file-exact scope; name any other hit in the handoff without changing it.

## What must not change
The invariant under test and its strength: the engine receives a real SIGINT while blocked in `observe`'s `communicate()`; the whole evidence group, the leader and its descendant that ignores SIGTERM, must end promptly; the assertions and their messages, the deadlines, the production code. No skip, no xfail, no weakened assertion, no loosened deadline. The test must still *fail* if the production behaviour is broken: demonstrate that with one mutation of the production side (for example making `observe`'s `finally` not end the group) run against the test in your sandbox, and restore the file.

## Evidence for the handoff
Run the test normally and under an ignored SIGINT (`bash -c 'trap "" INT; ...'` around the pytest call) before and after your change, and report all four results.

## Scope and constraints
File-exact scope: `tests/unit/test_evidence_process_lifecycle.py` and the two review artifacts `docs/warm_storage/post-beta-planning/l1-inventory/sigint-broad-review.adoc` and `sigint-focused-review.adoc` (new, written by the reviewers). No production code.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path; an absent scope entry authorizes exactly one new regular file. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored files.

## Acceptance

The test passes under both start modes and fails under a production mutation; nothing else changed; lint, format-check and tests pass; an independent broad review is recorded.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
