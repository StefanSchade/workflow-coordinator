# Correct Commission task rendering trailing newline

Fix BUG-WFC-COMMISSION-TASK-RENDER-TRAILING-NEWLINE on this Development base. The existing `_task_text` appends a newline to the escalation field; YAML literal block scalar inputs can already end with one. Make the smallest deterministic correction so rendered task.md ends in exactly one newline, including inputs with and without trailing newlines, while preserving section content and structure and the literal-block authoring convention. Add focused regression coverage at the compiler/rendering seam, and update the bug record and active backlog card to reflect the actual implementation milestone without claiming independent acceptance prematurely. Historical rendered bundles remain untouched.

This is Development N+1 payload; Runtime N remains the separate promoted 0.1.0b2. Do not mutate Git, including add or commit. Report a CommitIntent with exact changed leaves and a Conventional Commit subject containing WI-WFC-TRAILING-NEWLINE-001 and the actual Hop ID as separate tokens. Report stale or out-of-scope observations as notes in a completed result, not an escalation alongside a CommitIntent.

## Acceptance

Rendered task.md has exactly one final newline for representative literal-scalar and non-newline inputs; section content and structure are preserved. A focused regression test detects the prior defect. Backlog status reflects the implementation accurately. All declared gates pass; independent review covers the whole scope.

## Withheld authority

No unrelated product changes, Commission format redesign, changes to Runtime, execution boundary, configuration, historical bundles, push, tag, release or promotion. Do not claim acceptance before review. No Git mutations by agents.

## Default escalation

Stop if the bounded task cannot be completed without exceeding this authority.
