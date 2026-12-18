= Fixtures of the controlled release rehearsal (RPS-WI-09)
:toc: macro

Authority:: test fixture. Used only by `tests/integration/test_release_rehearsal.py`.
Nothing here is a requirement, a contract or a recorded fact about the real
GitHub, TestPyPI or PyPI services.

== What is here

`timeline.json`::
The scripted timeline of Level R1 of
link:../../../docs/warm_storage/post-beta-planning/release-process-simplification/rehearsal-and-test-plan.adoc[the
rehearsal and test plan]: the endpoints the release tooling reads (`routes`) and,
per state S00 to S16 of
link:../../../docs/warm_storage/post-beta-planning/release-process-simplification/target-process.adoc[the
target process], the response bodies that become true at that state (`states`).
A body stays served until a later state replaces it, so a state fixture carries
the evidence of every earlier state with it, as the target process requires.

== How it is used

The rehearsal starts one HTTP server on the loopback interface and serves these
bodies from it. Nothing is recorded or replayed in-process: the tooling's own
URL building, transport, pagination and JSON parsing run for real, and only the
host is the fixture's instead of GitHub's or an index's. The Git ref
advertisement is not in this file: it is produced by `git upload-pack
--advertise-refs` from the real bare repository the rehearsal creates as
`origin`, so `git ls-remote` reads a real wire form.

The placeholders (`@COMMIT@`, `@TAG@`, `@WHEEL@`, …) are substituted before a
body is served; `timeline.json` names each of them.

== What these fixtures cannot establish

The field names, shapes and semantics are those of the documented APIs, but a
fixture cannot prove that the services behave this way. That fidelity is carried
as a residual assumption in
link:../../../docs/warm_storage/post-beta-planning/release-process-simplification/rehearsal-record.adoc[the
rehearsal record] (X-10), together with the external assumptions X-1 to X-9 of
the rehearsal plan, which only a hosted exercise (R2) or the first real release
(R3) can check.
