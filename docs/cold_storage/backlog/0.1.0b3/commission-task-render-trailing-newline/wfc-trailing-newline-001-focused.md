# Focused review of Commission task rendering

H004 reviewed Development candidate `c0c990405f70bcd684093f5f048d817fc5294c94`
against Commission baseline `9c7ac959c4c1c5ee70f2d9bc7cbd7f02ba1b73fa`
for `WI-WFC-TRAILING-NEWLINE-001` in Run
`RUN-406f95b3a0114509b13d908dbe68878e`.
The focused verdict is **accept**. F001 is resolved. The candidate proceeds
to renewed broad review.

## F001 resolution

`_task_text` removes the terminal CR and LF characters from the final
field before appending one LF. This confines normalization to the end
of the task and preserves embedded line endings and the four-section
template. [Renderer](../../../../../src/workflow_coordinator/commissioning.py#L166)

All four committed compiler regression assertions passed using guidance
pinned in the checkout in place of the disposable Git fixture. Against the
baseline renderer, the literal clip, literal keep, and escaped CRLF cases
failed as expected. Against the H002 renderer, only the escaped CRLF case
failed. A separate compilation and materialization probe compared the
written bytes with the compiled text and verified that embedded CRLF blank
lines and content spaces survived, with exactly one LF at EOF.
[Regression test](../../../../../tests/unit/test_consumer_compiler.py#L131)

## Scope and milestone

The full candidate diff is limited to the renderer, focused regression
coverage, both backlog records, and the H002 review artifact. The backlog
records show implementation on Development with independent acceptance
pending. The bug record's old template and stale renderer line numbers
are a nonblocking provenance note.
[Bug record](BUG-WFC-COMMISSION-TASK-RENDER-TRAILING-NEWLINE.adoc)
[Active backlog card](../../../../backlog/_open.adoc)

Agent-local lint, format check, candidate diff whitespace checks, and
strict rendering of all 683 AsciiDoc files passed. The full test suite is
covered by the Coordinator's `task-check`. The Coordinator owns all four
gate verdicts.
