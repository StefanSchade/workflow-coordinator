# Preserve evidence observation fidelity and control evidence processes

Implement the bounded R-1 slice of the committed evidence-recovery-v2 plan and persistence checkpoint, without deciding R-2/R-3 journal records, retry policy or robust@v2. Improve explicit, coordinator-owned evidence verdict classification, preserving the existing meaning and routing of pass/fail/error/not_run in all committed programs. Correctly distinguish regular failure, timeout, signal and abnormal process end as observations rather than diagnosing their cause. Capture a bounded explicitly untrusted stdout/stderr diagnostic tail for non-pass cases when bytes are actually available; do not make that tail trusted evidence or a routing fact, and preserve backward reading compatibility of existing evidence. Preserve fail-fast ordering and per-command timeouts.

Control the whole evidence process group on timeout and abnormal communication. The checkpoint warns that a new session alone worsens engine-death behavior; any isolated process group must be accompanied by a reliable bounded cleanup when the parent engine is terminated, including SIGKILL, tested with real subprocesses and descendants that ignore SIGTERM. If that cannot be implemented reliably within scope and supported platform constraints, stop with the technical conflict rather than silently ship a regression or broaden host permissions. Do not treat group cleanup as proof that all descendants are gone: escaped sessions and liveness for safe retry remain R-3 decisions. Do not make a process identity durable, pass the WFC ownership lock to evidence or implement any automatic rerun. Ensure no permanent change to old Run/observation schema semantics, no new trust boundary, and avoid additional privileges.

Add meaningful real subprocess regression tests for timeout, signal, stdout/stderr partial captures, bounded process-group cleanup and actual engine death, including descendant survivors and no hangs. Existing S-1 characterization assertions about old orphan behavior may be updated only to reflect deliberately changed actual behavior, with clear historical explanation; do not delete or weaken unrelated tests. If an implementation needs material new architecture or out-of-scope files, report a bounded escalation instead of improvising. Update only scoped technical documentation to explain actual observation semantics and limitations. Independently security-review the full change. Do not mutate Git; provide exact CommitIntent containing WI-WFC-EVIDENCE-RECOVERY-R1-001 and actual Hop ID in subject.

## Acceptance

Observation fidelity and bounded diagnostics improve; evidence timeout, signal and engine-death cleanup are accurately tested with real processes; no rerun or weakened Finding/security rules; committed program behavior and old evidence reading remain compatible; full declared gates and independent Broad Review pass.

## Withheld authority

No R-2 journal or record-type decisions, no R-3 retry/recovery, no robust@v2 activation, no expanded host privileges, config changes, push, tag, release, runtime promotion, main integration or Git mutations by agent.

## Default escalation

Stop on unprovable process-death cleanup, material platform/security tradeoff, or required out-of-scope architecture.
