# Make explicitly selected regular provider executables usable in Bubblewrap

Support explicitly operator-selected ordinary host installations of Claude and Codex inside Bubblewrap, without a second installation. Investigate actual install forms separately; resolve symlinks in a controlled way; expose only required executable files and demonstrably required runtime resources read-only via an explicit provider-executable mount category. Never broadly mount HOME, ~/.local, or provider configuration. Authentication remains a separate explicit decision; never read credentials. Assess symlink swaps, TOCTOU, mount overlap, missing dependencies and provider auto-updates. New runs may use updated installations; do not require run-long executable version pinning merely as a precaution. If a concrete exploitable safety risk requires stable binding, stop and explain the risk instead of adding complexity without justification. Explicitly extend the existing M7/M8 mount-category decision; do not silently circumvent it. Maintain existing security boundaries and direct mode; require fail-closed paths rather than fallback. Add meaningful positive and negative tests for real installation shapes, symlinks, overlapping or unauthorized mounts and missing dependencies; update only scoped operator pages. Independently security-review the complete change. If correctness requires broad host access or additional files, stop and report. Never mutate Git. Supply CommitIntent with exact paths and Conventional Commit subject containing WI-WFC-PROVIDER-BOUNDARY-003 and actual Hop ID.

## Acceptance

Explicitly selected normal Claude and Codex host installations work under Bubblewrap with narrowly bounded read-only exposure; no broad home/config mounts, no weakened security or implicit authentication. Positive and negative regression tests, independent security review and all declared gates pass. Version pinning is not required absent a demonstrated security need.

## Withheld authority

No broad host filesystem grants, authentication-policy changes, unrelated features, consumer config changes within the commission, push, tag, release or runtime promotion. No provider credential reads or Git mutations by agents.

## Default escalation

Stop if implementation needs broader host access, additional files outside scope, or another human decision.
