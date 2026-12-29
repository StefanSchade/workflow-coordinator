# D1a option B: a description on CommitIntent.paths in both structured-result schema projections

Background and decision: `docs/warm_storage/post-beta-planning/l1-inventory/decision-briefs-round2-2026-12-26.adoc` section 1 and `decision-briefs-round3-2026-12-28.adoc` section 1. A Worker lists unchanged files or directories in `CommitIntent.paths`, and the Trusted Commit refuses ("has no worktree mutation"). The Operating Contract states the rule in prose but the schema, the one place the model reliably reads when it fills the field, does not. The maintainer approved option B: put the rule into the schema as a `description` of `paths`. A probe on 2026-12-28 showed with the real CLIs (Claude Code 2.1.322 `--json-schema`; Codex 0.178.0 `--output-schema`) that a `description` on an array property is conveyed to the model and followed. No contract migration is authorized: the Operating Contract text and version, every wire shape and every other schema property stay as they are.

## Decisions
* The description text (exactly, one constant, defined once and used by both projections): "List in CommitIntent.paths only files you actually changed in this Hop, one regular file per path. Do not list a directory or an unchanged file."
* It is attached as `description` on the `paths` property of `commit_intent` in the Claude/envelope projection (`structured_result_schema.py`, where `commit_intent` is built from `_strict_object`) and in the Codex projection's own copy of `commit_intent` (`codex_adapter.py`, around the `commit_intent = {` block). Do not duplicate the string literal: define the constant once where the module boundaries allow (check `tests/architecture` before importing across modules) and say how you decided.
* The Codex strict-subset checker `assert_openai_strict_schema` (`_STRICT_KEYS`) must admit `description` as an annotation keyword and keep rejecting every other unsupported keyword; `description` must not be allowed to change the structure (it carries a string only, never a schema node). Keep the "pure anyOf node" rule for `anyOf` nodes as it is: place the description on the `paths` array node, which is not an `anyOf` node.
* A short docstring sentence in `structured_result_schema.py` says why the description exists and that it states the rule of the Operating Contract, not a new rule.
* Part (b) of D1a (an absent scope entry authorizes exactly one new regular file) is NOT carried by this change: it reaches Workers through the skill and the task text only (already shipped) and would need a contract advance, which is reserved.

## Pre-scan before any edit (mandatory)
Search `src/` and `tests/` once for code or tests that pin the schema bytes, the schema digest, the set of schema keys, the Codex strict keywords or the contract digest (for example `test_launch_golden_baseline.py`, `test_claude_adapter_conformance.py`, `test_codex_adapter_conformance.py`, `test_codex_adapter_smoke.py`, `test_archive_provider_channel.py`, `test_slice4.py`, `test_reducer.py`, archive fixtures under `tests/fixtures`). Run those tests before and after. If a test or a fixture outside the file-exact scope must change (the golden baseline derives the schema by calling the production function, so it is expected not to), stop and name it precisely in the handoff; do not widen.

## Tests (new `tests/unit/test_commit_intent_schema_description.py`, plus extensions in the two conformance tests where they pin the schema shape)
* Both projections carry exactly the constant on `commit_intent.paths`, for every contract version and every phase variant the builders produce (iterate the builder's own inputs; do not hard-code one shape).
* The description appears nowhere else (no other property gains a `description`); the rest of each schema is equal to the schema before the change after removing exactly that key (compare against a copy built by deleting the key, so the test would fail on any other drift).
* `assert_openai_strict_schema` accepts the Codex projection with the description, still rejects an unsupported keyword (use two: a keyword that is not `description`, and a `description` that is not a string), and rejects a node that mixes `anyOf` with `description`.
* The Operating Contract file and its digest/provenance are unchanged: assert, with the repository's existing means, that the contract text and the pinned contract digest tests are untouched and pass; do not edit them.

## Scope and constraints
File-exact scope: `src/workflow_coordinator/structured_result_schema.py`, `src/workflow_coordinator/codex_adapter.py`, `tests/unit/test_codex_adapter_conformance.py`, `tests/unit/test_claude_adapter_conformance.py`, `tests/unit/test_commit_intent_schema_description.py` (new) and the two review artifacts `docs/warm_storage/post-beta-planning/l1-inventory/d1a-broad-review.adoc` and `d1a-focused-review.adoc` (new, written by the reviewers). No contract file, no contract version, no resource, no skill, no manual change in this Commission. State in the handoff that the implementation-tree digest moves and that nothing else does.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path; an absent scope entry authorizes exactly one new regular file. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored files.

## Acceptance

Both projections carry the one description; the strict checker admits only that annotation; the contract, every wire shape and every other schema property are unchanged and tests prove it; the new tests fail when the description is removed, altered or added elsewhere; lint, format-check and tests pass; an independent broad review is recorded.

## Withheld authority

No push, tag, release, publication, configuration change, contract version advance, Runtime promotion, skill installation, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
