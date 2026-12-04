# Diagnose and resolve R-1 process cleanup baseline failure

The full baseline of WI-WFC-EVIDENCE-RECOVERY-JOURNAL-004 failed at tests/unit/test_evidence_process_lifecycle.py::test_observe_fails_closed_and_ends_a_sigterm_ignoring_group_when_supervisor_setup_fails: _alive(child_pid) remained true. One out of five targeted repeats also failed. Diagnose using actual process state and signals: distinguish a live descendant from a zombie or transient scheduling, and examine whether group cleanup can return before the descendant has stopped. Correct product code where needed; if the test is incorrect, correct its oracle without weakening the guarantee or masking live processes. Exercise realistic repeated and controlled timing, real process groups and SIGTERM-ignoring children, and preserve compatibility, observation fidelity, fail-closed behavior and existing program routing. The prior review documents residual crash windows; do not claim guarantees beyond evidence. No recovery schema or policy. Independently review safety, test validity, and liveness. Do not mutate Git; return exact CommitIntent with WI-WFC-EVIDENCE-RECOVERY-R1-004 and actual Hop ID in subject.

## Acceptance

Cause established or bounded by actual evidence, correct behavior and meaningful tests demonstrated, full gates pass, and independent broad review accepts.

## Withheld authority

No R-2 schema or recovery policy, config, runtime, push, tag, release, or Git mutations by agent.

## Default escalation

Stop on material unresolved safety or architecture conflict or required out-of-scope change.
