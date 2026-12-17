# Raise the document-catalog size limit from 1 MiB to 2 MiB

The generated document catalog (`make doc-catalog`, `scripts/wfc_doc_catalog.py`) refuses to be written above `LIMIT = 1024 * 1024` bytes. The tracked documentation has grown to within about 20 KiB of that limit, and a pending, reviewed documentation package would exceed it. The maintainer decided on 2026-12-17 to raise the limit to 2 MiB (`2 * 1024 * 1024`).

## Required change

* Change `LIMIT` in `scripts/wfc_doc_catalog.py` to `2 * 1024 * 1024`, and update every comment, docstring, error text or message in that file that states the old value.
* Add or adjust a unit test in `tests/unit/test_wfc_doc_catalog.py` that pins the new limit (a catalog just above the limit is refused with the existing error; the limit constant equals 2 MiB). Existing tests stay green and none is weakened or deleted.
* Change nothing else: no other behaviour, no other file, no other gate.

## Acceptance

`LIMIT` is exactly `2 * 1024 * 1024`, its test pins it, the existing tests stay green; the independent review confirms nothing else changed.

## Withheld authority

No change outside the Commission scope; no push, tag, release, publication, external setting, Runtime promotion or integration into main.

## Default escalation

Record an inconsistency in your handoff and continue; stop only if the change cannot be made as written.
