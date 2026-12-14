# Focused review of the H003 correction to the provider-executable mount category

H004 reviewed Development candidate `bdb1642ab70563a2927f5c9f71edd824aaa09449`
against Commission baseline `b6cee6afd5eb45633c3cbb2942cc82cfc1767e98` for
`WI-WFC-PROVIDER-BOUNDARY-003` in Run `RUN-235081cb8dbb4b49bb886666f4ade8ce`.
The focused verdict is **accept**. All three blocking findings from the H002
broad review (F001, F002, F003) are resolved. The candidate proceeds to
renewed broad review.

The corrected diff touches exactly the seven leaves the broad review named:
`execution_boundary.py`, `operator.py`, three test modules, and the two
scoped operator-manual pages — no scope creep beyond the three findings.

## F001 — symlinked directory components bypassing the category's guardrails

`_check_canonical_directory_components`
([boundary](../../../../../../src/workflow_coordinator/execution_boundary.py#L313))
refuses any provider-executable path whose parent is not already its own
`os.path.realpath`, exactly the minimal fix the broad review proposed. It is
called on the entry, every symlink hop, and the final target
([call site](../../../../../../src/workflow_coordinator/execution_boundary.py#L544)),
before every other guardrail in the loop, so none of them can see a literal
string that diverges from the inode `build_argv` later binds. The entry's
own final component is deliberately left uninspected, so the intended
final-component symlink-chain feature (version managers, `nvm`/`fnm` shims)
is untouched.

Independently reproduced in this checkout (`python3 -I`, direct `validate()`
calls, no `bwrap` needed) that all three bypasses the broad review reported
are now refused by name:

- `install/lib -> ~/.claude/local`, entry `install/bin/claude -> ../lib/cli.js`
  → `provider executable path has a symlinked directory component`.
- `install/h -> $HOME`, entry `install/h/.local` → same refusal (would
  otherwise have bound the whole `~/.local`).
- `install/r -> <repository>`, entry `install/r/.git` → same refusal (would
  otherwise have bound the real `.git` the module separately masks).
- Control: the legitimate version-manager shape (`install/bin/codex ->
  install/lib/cli.js`, only the final component a symlink) is still
  **accepted**.

New unit tests reproduce the same four cases
([config tests](../../../../../../tests/unit/test_execution_boundary_config.py#L1004)).
ch01 documents the new rule accurately
([boundaries](../../../../../../docs/operator_manual/ch01_orientation/02_boundaries.adoc#L80)).

## F002 — two new real-`bwrap` tests asserted an impossible or wrong observable

Both tests now assert the property that is actually guaranteed instead of one
that isn't:

- `test_provider_executable_symlink_entry_is_runnable_inside_the_view`
  ([L528](../../../../../../tests/integration/test_execution_boundary_bwrap.py#L528))
  no longer combines a shell `&&`-tail exit code with an unrelated `stdout`
  assertion; it separately checks that a sibling file's content is
  unreadable and that `ls` on the real script's own directory lists only the
  real script.
- `test_provider_executable_directory_grant_exposes_its_whole_tree_read_only`
  ([L559](../../../../../../tests/integration/test_execution_boundary_bwrap.py#L559))
  no longer assumes the grant's parent directory is absent from the view
  (contradicting `build_argv`'s own documented bind-destination
  materialization at
  [L1097](../../../../../../src/workflow_coordinator/execution_boundary.py#L1097)); it
  now asserts that a sibling package is invisible and that the parent lists
  only the authorized directory.

`bwrap` cannot execute in this review shell either (`bwrap: No permissions to
create new namespace` — unprivileged user namespaces unavailable, consistent
with the prior Hop's recorded environment), so the corrected assertions rest
on `bwrap`'s documented bind-destination materialization behavior, which this
module already depends on elsewhere in the same file. Both corrected test
bodies parse and import cleanly (`py_compile`); `task-check` (`make test`)
remains Coordinator-owned trusted evidence for actually running them.

## F003 — a directory entry refused as "not reachable" despite ch01's own promise

`_preflight_boundary` now uses a covered-by test —
`target_path == target or (target.is_dir() and
target_path.is_relative_to(target))`
([operator](../../../../../../src/workflow_coordinator/operator.py#L188)) — in place of
exact set membership against `provider_executable_targets`, which returns
only entries/hops/final targets, never a synthesized subtree
([targets](../../../../../../src/workflow_coordinator/execution_boundary.py#L643)). This
grants nothing new: `build_argv` already binds a directory entry's whole
subtree read-only, and the check only recognizes that `target.is_dir()` is
checked against the already-reachable entry itself. A new unit test
reproduces exactly the previously-false refusal (a resolved executable nested
under a named package directory) and confirms it now passes
([preflight test](../../../../../../tests/unit/test_execution_boundary_dispatch_preflight.py#L469)).

## Scope and non-blocking notes carried from the broad review

No implementation file outside the three findings' fix was touched, and the
diff set matches the broad review's named leaves exactly. The broad review's
non-blocking observations (the `normpath`/triple-walk simplification, the
sibling-overlap restriction, the `~/.claude/local/claude` migrated-installer
exclusion, the transitive-only `/home` guard, and the ch01 line-hyphenation
typo) were not required of this correction Hop and remain open design notes
for the maintainer, not blocking findings.

## Evidence limits of this review

This shell has no `pytest` and cannot execute `bwrap` (no unprivileged user
namespaces), so `lint`, `format-check`, `task-check`, and `docs-render` were
not run here; they remain Coordinator-owned trusted evidence. All
reproductions above were made by importing `workflow_coordinator.execution_boundary`
and `workflow_coordinator.operator` directly with `python3 -I` against a
disposable temporary tree (the session's own `$TMPDIR` is itself a symlink,
so reproductions used its `os.path.realpath` instead), plus `py_compile` on
every changed module and test file.
