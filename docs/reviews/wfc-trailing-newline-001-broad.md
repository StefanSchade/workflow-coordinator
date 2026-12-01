# Broad review of Commission task rendering

H002 reviewed Development candidate `ac7e6b62a6b1b17274389f8f2656486a951bc609`
against `9c7ac959c4c1c5ee70f2d9bc7cbd7f02ba1b73fa` for
`WI-WFC-TRAILING-NEWLINE-001` in Run `RUN-406f95b3a0114509b13d908dbe68878e`.
Verdict is **changes required**.

## Blocking finding

The compiled task must end with exactly one newline. The Consumer Request
parser accepts the following YAML field, which stores two CRLF line endings
at the end of the escalation text.

```yaml
  escalation_default: "Repro line.\r\n\r\n"
```

Passing that request through `consumer_request_from_yaml` and
`compile_commission` produced the final text `'Repro line.\r\n\r\n'`.
[`_task_text`](../../src/workflow_coordinator/commissioning.py#L166) strips
only LF. The preceding CR stops the strip, so appending LF recreates the
last CRLF and leaves a blank line at EOF. Physical CRLF line endings in
literal-block YAML are normalized by the parser and passed the same check.

Trimming terminal CR and LF characters before appending the final LF fixes
the reproduced case. An in-memory compiler probe confirmed that this also
preserves an embedded CRLF between two lines of escalation content. Add the
escaped CRLF case to the compiler regression.

## Remaining review checks

- All three committed regression assertions passed against the candidate.
  The literal clip and keep assertions failed with the baseline renderer,
  while the plain scalar continued to pass. The probe reused the committed
  test and substituted the tracked `CLAUDE.md` for disposable fixture
  guidance. Separate multiline literal strip and keep probes preserved
  embedded blank lines and trailing spaces in content.
- The candidate touches the renderer, focused test, bug record, and active
  backlog card. Both records identify the Development implementation
  milestone and leave independent acceptance pending. The bug record still
  cites obsolete renderer line numbers and shows the old template under
  “Root cause.” This is a nonblocking provenance note. The candidate diff
  contains no changes to historical bundles, Runtime, or configuration.
- Agent-local lint, format check, candidate diff whitespace checks, and
  strict rendering of all 683 AsciiDoc files passed. Focused compiler probes
  used pinned guidance and read-only Git operations. The full test gate is
  handled by the Coordinator as trusted evidence.
