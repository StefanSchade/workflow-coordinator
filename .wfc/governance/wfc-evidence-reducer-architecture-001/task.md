# Review the evidence and reducer architecture

Read the committed input docs/warm_storage/post-beta-planning/wfc-evidence-reducer-initial-design.md as a proposal, not a decision. Examine the actual reducer, model, commissioning, vertical execution, profiles and tests. Compare extending gate semantics, an agentless coordinator evidence phase, and generalizing the reducer to distinguish agent results, trusted evidence, and routing; consider simpler alternatives. Evaluate semantic clarity, complexity, scope, testability and compatibility without automatically preferring the smallest diff. Produce a concise technical architecture and implementation plan: current model and limitations; comparison and recommendation; state and transitions; program versioning and compatibility; affected modules and interfaces; independently testable slices; regression tests including crash/replay/recovery and bounded evidence-failure routes; and maintainer decisions. Preserve trusted evidence independence, independent review/finding lifecycle, bounded correction, journal/replay/recovery and existing run identities. Existing robust@v1 runs must not silently change semantics. No general abstraction without need. Read-only research; do not mutate Git. Return an exact-path CommitIntent with WI-WFC-EVIDENCE-REDUCER-ARCH-001 and actual Hop ID in subject.

## Acceptance

One technically grounded documentation-only plan covering all requested alternatives, invariants, slices, tests, and decisions; all declared gates pass.

## Withheld authority

No Python, program, tests, runtime, configuration, push, tag, release, promotion, or integration into main.

## Default escalation

Stop on missing required model, unavailable source material or required out-of-scope change.
