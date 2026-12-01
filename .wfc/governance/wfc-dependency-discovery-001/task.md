# Discover consumer dependencies before a first Run

Improve the existing shared Level-1 WFC skill minimally. On a new consumer, before its first Run, discover documented development environment requirements from README, developer guide, Makefile, build and dependency manifests, CI, AGENTS.md, CLAUDE.md and committed operator notes where present. Distinguish documented versions, required executables, setup and test commands from assumptions. Inspect actual host and launch environments read-only and test relevant tool visibility and executability in the chosen Execution Boundary as far as possible without a provider Hop. Gather missing prerequisites and undocumented dependencies into one report to the maintainer. Prefer existing repository bootstrap commands such as make setup, uv sync, Cargo or Gradle; never install or change the host without authorization. Use existing committed checkout_preparation_hook and WFC_PREPARE_PATH_PREPEND mechanisms where appropriate; do not propose a parallel dependency manager. Preserve existing skill authority, preflight, lifecycle and security rules, and clarify that a no-Hop check cannot guarantee all dispatch outcomes. Add focused skill-conformance tests for the guidance. Refine existing sections, not a new dependency DSL or architecture.

Development N+1 only; Runtime N is stable separately promoted 0.1.0b2. Do not mutate Git, including add or commit. Report a CommitIntent with exact changed leaves and Conventional Commit subject containing WI-WFC-DEPENDENCY-DISCOVERY-001 and the actual Hop ID as separate tokens. Report out-of-scope observations as notes in a completed result, not an escalation alongside a CommitIntent.

## Acceptance

The shared skill gives actionable, proportionate discovery, read-only verification and aggregated reporting guidance covering the above sources and boundary, respects explicit installation authorization, uses existing bootstrap and preparation mechanisms and preserves existing contracts. Focused conformance tests and all declared gates pass.

## Withheld authority

No product Runtime, Front Door, Execution Boundary, consumer config or unrelated changes; no new dependency DSL or automatic package installs, no skill installation, Runtime promotion, push, tag or release. No Git mutations by agents.

## Default escalation

Stop if the task requires changes outside the authorized scope or a human decision.
