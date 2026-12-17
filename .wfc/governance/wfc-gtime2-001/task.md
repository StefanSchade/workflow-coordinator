# Record wall-clock durations of evidence commands and of the integration gates

The maintainer wants a durable, machine-readable, long-term record of how long the quality gates take, to observe development and integration economics empirically.

## Required change

Investigate first which timing facts WFC already records (hop `started_at`/`ended_at`, evidence `Observation`, archive content) and avoid redundant records. Document the finding in the broad-review artifact.

1. **Evidence commands.** Record per evidence command, additively and optionally: start time (UTC ISO‑8601) and wall-clock duration in seconds, next to the already recorded exit code, in the existing `Observation` and its persistence/serialization. Old archives and fixtures without these fields must still load and verify unchanged; do not modify existing fixtures; digests of existing records must not change. No new monitoring infrastructure; evidence semantics, gate semantics and quality requirements stay unchanged.
2. **Integration gates.** Add a small script `scripts/wfc_gate_timing.py` that runs a given ordered list of `make` gates sequentially and appends one JSON line per gate to an output file: gate name, start time, wall-clock duration, exit code, checked commit (`git rev-parse HEAD`), run reference (optional argument, else null), plus one summary line with the total duration of the pass. It must neither change gate commands nor their semantics, and returns the first non-zero exit code after running all gates. Unit-test it.
3. Describe the record shape in one short section of `docs/technical_model/ch02_current_mechanics/03_reduction_git_evidence.adoc`.

## Acceptance

Timing fields are recorded for newly executed evidence commands and absent-tolerant for old records; existing fixtures and archive-equivalence tests stay green unmodified; the gate script produces the specified JSONL and is tested; the independent review confirms no gate or evidence semantics changed.

## Withheld authority

No change outside the Commission scope; no push, tag, release, publication, external setting, Runtime promotion or integration into main.

## Default escalation

Record an inconsistency in your handoff and continue; stop only if the change cannot be made without changing evidence or gate semantics or existing fixtures.
