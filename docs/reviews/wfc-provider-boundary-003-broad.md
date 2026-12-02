# Broad review of the provider-executable mount category

H002 reviewed Development candidate `6dafebe550d10adc3c84ce34a3d7e8c79fdf977e`
against Commission baseline `95ed9384b17cf3e72d6f494ef9c0f149a4720007` for
`WI-WFC-PROVIDER-BOUNDARY-003` in Run `RUN-235081cb8dbb4b49bb886666f4ade8ce`.
Verdict is **changes_required**. Three blocking findings, each reproduced in
this checkout; the route is `correction`.

The candidate touches ten leaves — `execution_boundary.py`,
`execution_launcher.py`, `operator.py`, four test modules and the three
scoped operator-manual pages. Scope is correct: no consumer configuration, no
Front Door, no reducer, no release surface, no Git mutation, and no
authentication-policy change. The shape of the solution is right: a fourth,
separately named designated mount kind
(`WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS`), read-only, dropped in direct mode
([derive](../../src/workflow_coordinator/execution_launcher.py#L550)), with no
version pinning across invocations and no auto-discovery of transitive
dependencies. The blocking findings are about the strength of the new
category's checks, two unpassable new tests, and a preflight refusal that
contradicts the page the same commit writes — not about the design choice.

## Blocking findings

### B1 — every check in the new category is applied to a literal path string, so a symlinked *directory component* defeats all of them

`_resolve_host_symlink_chain`
([boundary](../../src/workflow_coordinator/execution_boundary.py#L274)) walks
only the **last** component of each hop. Directory components are never
inspected, and relative hop targets are folded lexically with
`os.path.normpath`. Every guardrail the category rests on —
`_check_provider_executable_not_broad`
([L313](../../src/workflow_coordinator/execution_boundary.py#L313)) and the
repository / system-root / other-mount / generated-system-view overlap checks
([L507–L542](../../src/workflow_coordinator/execution_boundary.py#L507)) — then
compares strings, while `build_argv` hands that same string to `bwrap`
([L1084–L1092](../../src/workflow_coordinator/execution_boundary.py#L1084)),
which resolves it through the host kernel. The path that is checked and the
inode that is mounted are therefore not the same thing.

Reproduced in this checkout (direct `validate()`/`build_argv()` calls, no
`bwrap` needed — the argv is the mount set):

- `install/lib -> ~/.claude/local`, entry `install/bin/claude -> ../lib/cli.js`:
  **accepted**, and the emitted `--ro-bind` source resolves to
  `.../.claude/local/cli.js`. The reserved-provider-config guard is bypassed —
  the one thing this category "must never become a side channel into provider
  settings or credentials".
- `install/h -> $HOME`, entry `install/h/.local`: **accepted**, binding the
  whole `~/.local` read-only. Named directly, the same path is refused
  ("must not be the whole home directory or ~/.local"), so the acceptance
  criterion "no broad home/config mounts" is defeated by one directory
  symlink.
- `install/r -> <repository>`, entry `install/r/.git`: **accepted**, emitting
  `--ro-bind` of the real, otherwise *masked* `.git` directory while the
  `--tmpfs <repo>/.git` mask is still in the same argv
  ([mask](../../src/workflow_coordinator/execution_boundary.py#L1062)). The
  repository-overlap check and the `.git` mask — an existing security
  boundary this module takes considerable care over — are both bypassed.
- Control: that same aliased `.git/config` path offered as
  `readable_host_paths` is **refused** — `source must be an absolute real
  path` ([_real_path](../../src/workflow_coordinator/execution_boundary.py#L185)).

That control is the point. Every pre-existing category requires a fully
canonical real path, which is exactly what makes its string-level checks
sound; the new category drops that requirement for directory components
without saying so, and so is strictly weaker than the category the Worker
summary describes as "intentionally unrestricted". The module comment at
L493–L502 claims "every path the chain actually touches (the entry, each hop,
and the final target) is checked exactly like an external mount source", and
ch01 L83 claims "WFC itself refuses" these shapes; neither holds.

This is not only an adversarial case: real version-manager layouts contain
directory symlinks (`/opt/node/current`, shim trees), and anything running as
the host user — including a provider auto-update that repoints a directory in
the install tree — can introduce one after the operator configured the path.
That is precisely the symlink-swap dimension the task asks to assess, and it
is unmitigated for directory components.

Feasible, minimal fix, consistent with what the module already does
everywhere else: in the per-entry loop, require each involved path's
directory components to be canonical — refuse by name when
`os.path.realpath(path.parent) != str(path.parent)` for the entry, each hop
and the final target. The operator can always name the canonical path; the
intended feature (a *final-component* symlink chain) is untouched, and no new
mechanism or state is added.

### B2 — two of the three new real-`bwrap` tests cannot pass, so `task-check` (`make test`) fails

`tests/integration/test_execution_boundary_bwrap.py` has no skip markers, so
`make test` runs these cases on any host where the suite runs at all.

- `test_provider_executable_symlink_entry_is_runnable_inside_the_view`
  ([L531–L533](../../tests/integration/test_execution_boundary_bwrap.py#L531))
  asserts both `result.returncode == 0` and `result.stdout == b''` for
  `sh -c 'cat <sibling> 2>/dev/null; [ -d <install> ] && echo present'`. The
  script's status is the status of the trailing `&&` list, so the two
  assertions are mutually exclusive regardless of what the sandbox shows.
  Reproduced locally without `bwrap`: directory present → `rc=0`,
  `stdout=b'present\n'`; directory absent → `rc=1`, `stdout=b''`. Either way
  one assertion fails.
- `test_provider_executable_directory_grant_exposes_its_whole_tree_read_only`
  ([L559–L561](../../tests/integration/test_execution_boundary_bwrap.py#L559))
  asserts `b'exit:0' not in result.stdout` for `ls <parent-of-the-grant>`.
  `bwrap` materialises the directories it needs to carry a bind destination —
  a behaviour this module itself relies on and names at
  [L1097–L1100](../../src/workflow_coordinator/execution_boundary.py#L1097)
  ("every directory bwrap materialised to carry a bind destination") — so the
  grant's parent exists in the view, `ls` exits 0, and the assertion fails.

Both cases are testing the right property with the wrong observable. What is
actually guaranteed is that the parent's *host content* is not visible, not
that the parent is absent: assert that a sibling file next to the grant
cannot be read and that the parent lists nothing but the grant itself. The
third new case (missing shebang interpreter fails closed) is sound.

`bwrap` could not be executed in this review shell — this session denies
running it outright, and the prior Hop recorded that unprivileged user
namespaces are unavailable here — so B2's first case is a local shell-level
reproduction and its second case rests on documented `bwrap` behaviour that
this module already depends on. The declared gates remain Coordinator-owned
trusted evidence.

### B3 — a directory entry containing the resolved executable is refused as "not reachable inside the view", contradicting the page this commit writes

`_preflight_boundary` tests exact set membership,
`Path(resolved_executable) not in reachable`
([operator](../../src/workflow_coordinator/operator.py#L188)), while
`provider_executable_targets` returns only the entries, hops and final
targets ([L614](../../src/workflow_coordinator/execution_boundary.py#L614)).
For a *directory* entry the whole subtree is genuinely bound read-only, and
ch01 L75–L82 promises exactly that ("absolute host paths (files or
directories) … Only the entry (and, for a directory, everything under it)
becomes reachable").

Reproduced: with the package directory named as the single entry, both
`<package>/cli.js` and the PATH symlink pointing into it fail the membership
test, so an operator who names their install *directory* — the native-install
and npm-package shape — is refused with a message telling them the executable
is not reachable inside the view, when it is. This is fail-closed, so it is
not a security defect; it is a false refusal that blocks a configuration the
same commit documents as supported, against the acceptance criterion that
normal host installations work.

Fix: make the check a covered-by test (`resolved == target or
resolved.is_relative_to(target)`) rather than exact membership. That grants
nothing new — the subtree is already bound — and it is the only
reachability-shaped statement the preflight is making.

## Non-blocking observations

- `build_argv` re-walks each chain after `_revalidated()` has already walked
  it ([L1084](../../src/workflow_coordinator/execution_boundary.py#L1084)),
  and `provider_executable_targets` walks a third time from the raw grant.
  `ValidatedBoundary` therefore no longer determines the mount set for this
  one category, unlike every other. Carrying the walked chain (hops plus
  final) in `ValidatedBoundary` and emitting exactly that would close the
  small validate→argv window, drop one of the three walks, and give B1's
  canonicality rule a single enforcement point. The module's standing
  stability assumption ("sources must remain stable between validation and
  execution") covers the residual window either way, so this is
  simplification, not a safety requirement.
- Lexical `normpath` of a relative hop target can diverge from kernel
  resolution when a component is a symlink; the canonicality rule proposed
  for B1 removes this too.
- Naming a PATH symlink together with the package directory that holds its
  final target is refused as "provider executable paths overlap one another"
  (reproduced), although the exposure is identical to naming the directory
  alone. Realistic npm installs that need sibling runtime resources
  (vendored binaries, wasm) must therefore enumerate sibling subpaths. Worth
  deciding deliberately: permitting a hop or final target nested inside
  another named directory entry would make the primary target shape directly
  expressible.
- `~/.claude/local/claude` — the layout `claude migrate-installer` produces —
  is categorically refused by the reserved-name guard. Fail-closed and
  arguably right, but it is a real Claude installation form, and the operator
  pages promise that normal installations work; the maintainer should know
  that this form is excluded by design rather than by accident.
- `_check_provider_executable_not_broad` refuses exactly `$HOME` and
  `$HOME/.local`. `/home` itself is refused only transitively, because the
  repository usually lives under it; with a repository elsewhere, naming
  `/home` would be accepted. One more comparison would close that.
- ch01 L70 breaks a line mid-hyphenation ("fourth designated external-" /
  "mount kind"), which AsciiDoc renders as "external- mount kind". The header
  comment at
  [tests/integration/test_execution_boundary_bwrap.py#L502](../../tests/integration/test_execution_boundary_bwrap.py#L502)
  reads "both read-only, read-write (writable)", which does not describe the
  cases below it.

## What was verified as sound

- The category is genuinely separate from authentication: no credential read
  anywhere in the diff, `readable_host_paths` untouched, and the preflight
  still requires an authentication path independently.
- Direct mode is unaffected: `derive_boundary_grant` drops the field unless
  the mode is `bubblewrap`, with a test for it.
- Bounded, cycle-safe walking; `Path.resolve()` is never called on an
  operator-supplied entry; non-file/non-directory inodes (fifo) refused;
  absolute-path requirement; unreadable entry refused by name.
- The env var is read only from the Coordinator's own process environment,
  mirroring `_boundary_authentication_path`, with a test that a child
  process's environment cannot set it.
- No run-long version pinning was added, consistent with the task's explicit
  instruction; a later invocation re-derives everything.
- The M7/M8 decision is extended explicitly and named in code, tests and the
  operator pages rather than circumvented.
- Unit coverage of the literal guardrails is genuinely good (20 new cases);
  what is missing is the aliased-directory-component negative case, which
  B1's fix should bring with it.

## Evidence limits of this review

This shell has no `pytest` (`ModuleNotFoundError: No module named 'pytest'`)
and may not execute `bwrap`, so `lint`, `format-check`, `task-check` and
`docs-render` were not run here; they remain Coordinator-owned trusted
evidence. All reproductions above were made by importing
`workflow_coordinator.execution_boundary` directly with `python3 -I` and
inspecting the argv the module builds, plus one `/bin/sh` reproduction of the
assertion pair in B2. `ruff` selects `F` only and `format-check` covers a
fixed file list that excludes these modules, so neither gate speaks to the
findings above.
