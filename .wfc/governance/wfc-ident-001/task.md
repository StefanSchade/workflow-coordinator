# Separate implementation identity from source-commit provenance; one identity check for resume --preview and resume

Fix `docs/backlog/BUG-WFC-SAME-RUN-RESUME-REFUSED-BY-MOVING-SOURCE-COMMIT-IN-SELF-DEVELOPMENT.adoc` (read it first, including the verified coupling section).

## Rules (pre-scan)

Before editing, find every test, document and skill text outside the scope that pins the present behaviour (`source_commit`, `package_identity`, `refused_identity_changed`, the identity check in `_verify_identities_unchanged`, the preview output, `--version --json` output). If any exists outside the scope, escalate at once with kind `scope`, one message with file and line numbers, and no CommitIntent.

## What to change

1. In `src/workflow_coordinator/implementation_identity.py` keep `source_commit` as recorded provenance in the identity record, but define the *authorization-relevant identity* as the version, the implementation tree digest and the resource digests only. Provide one pure comparison function for this (name it clearly), used wherever an identity is compared for authorization or recovery.
2. In `src/workflow_coordinator/frontdoor/lifecycle.py` make `_verify_identities_unchanged` use that function, so that a moved `source_commit` alone no longer refuses, while any change of tree digest, resource digest or version still refuses with the existing classification and message. The executable-identity check stays as it is.
3. Make `wfc resume --preview` perform the identical identity check (the same function and the same predicate order as the real resume) and show its outcome in the preview, so that the preview can no longer promise a recovery the real resume refuses. Preview stays read-only.
4. Compatibility: journals and archives written before this change (identity records containing `source_commit` and, possibly, the old comparison) must remain readable and comparable; add tests.
5. Tests (new `tests/unit/test_implementation_identity_provenance.py`, extending the two lifecycle test modules where they pin the check): moved `source_commit` alone does not refuse; changed tree digest refuses; changed resource digest refuses; changed version refuses; the preview and the resume agree in each case; the preview refuses with the same message when the real resume would; old-format identity records.
6. Record: update the bug record (status, what changed, what remains: the prepare hook still lets the editable scratch venv shadow the selected Runtime's `wfc` -- that is a separate open decision, do not change the hook), `_open.adoc` card and one release-notes line.

## Acceptance

All points above implemented; the existing tests pass without assertion weakening; `make lint`, `make format-check`, `make docs-render`, `make test` pass.

## Withheld authority

No push, tag, release, Runtime promotion, configuration or skill change, change to `scripts/wfc_prepare_checkout_env.sh`, or change outside the scope.

## Default escalation

Escalate at once on any scope gap (kind `scope`) or on an ambiguity about which comparison is authorization-relevant.
