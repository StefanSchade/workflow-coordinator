# Gate-Slice 3: Makefile and hosted-pipeline alignment

SALVAGE PRESERVES WORK, NOT AUTHORITY. This checkout is a clean checkout of `main`; the candidate of the paused Commission `wfc-gs3-003` is NOT applied, because it turns four existing architecture tests red by construction and the baseline probe would refuse such a checkout. It is reproduced as a patch in the appendix below, as a non-authoritative proposal. The candidate consists of: `release.yml` (the inline render replaced by `make docs-render`, then `make doc-catalog` and `make doc-catalog-check`), `scripts/gates.yaml` (three pipeline exemptions deleted, the 234 s measurement recorded), chapter 4, and a new workflow-as-data test in `tests/integration/test_release_rehearsal.py`. Nothing in it is accepted. Re-establish it: apply what is right of it yourself, read it against the record and this task, fix any defect or weak assertion you find, do not rewrite what is correct. The previous Worker could not complete because four tests in `tests/architecture/test_gate_coverage.py` perturb exactly the exemptions the slice deletes.

## The extension of scope (maintainer-authorized, file-exact)
In addition to the scope below you may change `tests/architecture/test_gate_coverage.py`, and nothing else beyond. Adapt the four failing tests (`test_every_exemption_names_a_reason_an_owner_and_a_record`, the two `test_each_workflow_assertion_fails_when_the_workflow_is_perturbed` cases `invocation-exemption-resolved` and `presence-exemption-resolved`, `test_a_removed_exemption_exposes_the_divergence_it_named`) so that each keeps its full power to fail: the perturbations must target the exemptions that remain (the test and build wrapper exemptions) or, where a test existed to prove that a removed exemption would expose a divergence, prove the equivalent for a *removed step* of the new pipeline (a deliberately deleted catalog, catalog-check or render step must make the coverage test fail). Do not delete a test, do not loosen an assertion, do not skip or xfail. Show in the handoff, for each of the four, what it perturbed before, what it perturbs now, and one mutation of the production side that makes it fail. The reviewers must check this explicitly.

Implement Slice 3 of `docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc` (section "Slice 3", questions Q4 and Q5) under the maintainer's decisions below. Read that record, `scripts/gates.yaml` (the single gate list), `tests/architecture/test_gate_coverage.py` (the consistency test, read-only for you), `docs/developer_guide/ch04_release_management.adoc` and `.github/workflows/release.yml` first.

## Decisions (binding)
* Content (a), the `release-preflight` catalog line (`make doc-catalog` before `doc-catalog-check`), is already done on `main` (commit `81cfcc3e`); verify it and add a regression assertion only if none exists.
* Content (b): add the `doc-catalog` and `doc-catalog-check` steps to the hosted `check` job of `release.yml` (both through `make`, in the order the local preflight runs them) and delete the exemption in `scripts/gates.yaml` that records their absence.
* Content (c): replace the inline nine-document `asciidoctor` call ("Documentation renders strictly (G5)") by `make docs-render`, the common entry point. This is the maintainer's decision, conditional on an acceptable runtime: the measured local wall-clock time of `make docs-render` on 1222 files is 234 s (one measurement, 2026-12-28, with another test suite running; informational), against a hosted job timeout of 320 minutes. Record that measurement in `scripts/gates.yaml` and in chapter 4 as a measurement, not a budget. If you find a reason in the workflow that makes `make docs-render` unsafe on the hosted runner (for example a missing tool that the inline call does not need), do not guess: keep the inline step, name the reason with evidence in the handoff and record the exemption with the measurement.
* Content (d) is NOT done: the *Required test suite* and *Build distributions* steps stay as they are (their offline-bundle wrapper is deliberate); record that wrapper in the manifest where the design says so, only if the existing schema already has the field.
* Acceptance as the record states: every non-exempt `pipeline` gate has a step; each remaining exemption carries a measurement, not an assumption; ch04's two enumerations match the manifest.
* The slice must end in an explicit state "awaiting hosted confirmation". The changes to `release.yml` can only be established by a hosted run on `main`, which is the maintainer's act; make no completion claim for it, in the chapter or in your handoff. No push, no hosted run, no tag.

## Scope and constraints
File-exact scope: `tests/architecture/test_gate_coverage.py` (as described above), `Makefile`, `.github/workflows/release.yml` (the only workflow file released, file-exactly, for this slice), `docs/developer_guide/ch04_release_management.adoc`, `tests/integration/test_release_rehearsal.py`, `scripts/gates.yaml`, and the two review artifacts. `scripts/wfc_gates.py` is out of scope: if a change you need cannot be made without it, stop and name the reason. `tests/architecture/test_gate_coverage.py` is in scope only as described above. No `.wfc/config.yaml` change, no other workflow, no Dependabot change, no gate weakened or removed, no change to the test or build steps.

## Tests
Extend the rehearsal's workflow-as-data assertions so that the hosted `check` job is checked for the catalog steps and the render step, in order, against the manifest. A fresh `git clone` into a temporary directory followed by `make doc-catalog` and `make doc-catalog-check` is the direct check for the preflight; add it only if it can run offline and quickly. The full gate runs as Evidence after your Hop; run targeted tests yourself.

## Rules
Commit only through CommitIntent with file-exact paths naming only files changed in that Hop, one regular file per path, never a directory, never an unchanged path; an absent scope entry authorizes exactly one new regular file. Never change directory in a Bash call; no Git write commands; leave no untracked or ignored files.

## Acceptance

(b) and (c) done or (c) kept with evidence; the manifest, the workflow, the Makefile, ch04 and the tests agree; lint, format-check and tests pass; an independent broad review is recorded; the state is "awaiting hosted confirmation".

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into main, hosted run, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.


## Appendix: the previous Worker's candidate patch (non-authoritative; apply by hand, verify, correct)

```diff
diff --git a/.github/workflows/release.yml b/.github/workflows/release.yml
index eb831a89..1531d866 100644
--- a/.github/workflows/release.yml
+++ b/.github/workflows/release.yml
@@ -171,14 +171,20 @@ jobs:
           print(f"C3 clean-venv install smoke OK (version={payload['version']}, source_commit=null)")
           PY
 
+      # The common entry point of the single gate list (scripts/gates.yaml):
+      # every .adoc file under docs/, strictly, with the Asciidoctor 2.0.23 this
+      # job installed above (`make docs-render` fails if asciidoctor is absent).
       - name: Documentation renders strictly (G5)
-        run: |
-          asciidoctor --safe-mode=safe -a assembled -o /dev/null --failure-level=WARN \
-            docs/operator_manual/operator_manual.adoc docs/developer_guide/developer_guide.adoc \
-            docs/functional_model/workflow_program_use_cases.adoc docs/README.adoc \
-            docs/semantic_model/workflow_execution_semantics.adoc docs/backlog/_open.adoc \
-            docs/technical_model/workflow_program_architecture.adoc \
-            docs/ai_info/_ai_info.adoc docs/ai_info/doc_conventions.adoc
+        run: make docs-render
+
+      # The two catalog gates, in the order `make release-preflight` runs them:
+      # `doc-catalog` generates the ignored build/wfc/ projection that
+      # `doc-catalog-check` reads. Neither reads Git history or the network.
+      - name: Generate the documentation catalog
+        run: make doc-catalog
+
+      - name: Documentation catalog check
+        run: make doc-catalog-check
 
       # The mandatory release preflight (G1) runs for release-tag events only.
       # On an ordinary `main` push the release notes still say `planned` by
diff --git a/docs/developer_guide/ch04_release_management.adoc b/docs/developer_guide/ch04_release_management.adoc
index 2c85a5f8..5de572c5 100644
--- a/docs/developer_guide/ch04_release_management.adoc
+++ b/docs/developer_guide/ch04_release_management.adoc
@@ -183,7 +183,10 @@ secret anywhere in the file. Six jobs:
   required suite (`... exec -- python3 -m pytest -q`); builds once (`...
   exec -- python3 -m build`); runs `make dist-audit` (C2, G3); runs the C3/G4
   clean-environment install-and-identity smoke from a directory outside the
-  checkout; runs the G5 strict documentation render; runs the mandatory `make
+  checkout; runs the G5 strict documentation render through `make
+  docs-render` (every `.adoc` file under `docs/`, with the pinned Asciidoctor
+  2.0.23), then `make doc-catalog` and `make doc-catalog-check`, in the order
+  of the local preflight; runs the mandatory `make
   release-check TAG=$\{GITHUB_REF_NAME}` (tag mode, G1) for release-tag events
   only -- the preflight refuses a `planned` release-notes section, which is the
   normal state of an ordinary `main` push during a development cycle, so it
@@ -205,6 +208,22 @@ secret anywhere in the file. Six jobs:
   `bwrap --version`, the pytest pass/skip counts, artifact names, sizes and
   SHA-256, `implementation_tree_sha256`, and the `dist-audit` result -- in
   both branch-push and tag-push runs, since `check` runs on both triggers.
++
+The hosted steps and the local preflight take their gate list from one place,
+`scripts/gates.yaml`, and `tests/architecture/test_gate_coverage.py` fails
+when they disagree. Two steps deliberately do not run `make test` and `make
+build`: the *Required test suite* and *Build distributions* steps run `pytest
+-q` and `python -m build` through the offline test-input bundle runner, which
+the manifest records as exemptions. The strict render replaced an inline call
+over nine named documents with `make docs-render`, on the maintainer's
+decision of 2026-12-28, conditional on an acceptable runtime. One local
+wall-clock measurement of `make docs-render` is 234 s over 1222 files
+(2026-12-28, with another test suite running on the same machine); it is a
+measurement, not a budget, and no hosted duration has been measured. The
+`check` job sets no `timeout-minutes`, so the GitHub default of 360 minutes
+applies. *Awaiting hosted confirmation:* the catalog steps and the render
+step in this job are established only by a hosted run on `main`, which is the
+maintainer's act; this chapter makes no claim that such a run has passed.
 * `python-compat` (both triggers, `needs: check`, no elevated permissions,
   matrix CPython 3.10, 3.11 and 3.12 on `ubuntu-24.04`): the maintainer's
   small compatibility job of 2026-11-23, made release gate *G9* by
@@ -605,7 +624,7 @@ without "maintainer" runs without a further instruction.
 |G2 |`python -m pytest -q`, zero flake, host and profile recorded. *Accepted by the maintainer for 0.1.0b1 on 2026-11-23:* the hosted `check` job's required-suite step (<<release-ci>>) is the binding mechanism; the Operator runs it locally too, in `make release-preflight`. |CI, confirmed by Operator
 |G3 |Both artifacts contain exactly the C2 allow-list. |CI and Operator
 |G4 |Fresh-venv install outside the checkout; `wfc --help`; `wfc --version --json` reports the tag's version. |CI and Operator
-|G5 |`asciidoctor --safe-mode=safe -a assembled -o /dev/null --failure-level=WARN` over the assembled books: exit 0, no output, with Asciidoctor 2.0.23 or newer (the `check` job pins 2.0.23; see the development chapter's `docs-render` paragraph for why older versions are not acceptable). |CI
+|G5 |`asciidoctor --safe-mode=safe -a assembled -o /dev/null --failure-level=WARN` over every `.adoc` file under `docs/` (`make docs-render`; before 2026-12-28 over nine assembled books): exit 0 and no file named as failing, with Asciidoctor 2.0.23 or newer (the `check` job pins 2.0.23; see the development chapter's `docs-render` paragraph for why older versions are not acceptable). |CI
 |G6 |`publish-testpypi` uploads the real checked artifact via OIDC. |CI and Operator
 |G7 |*A technical qualification gate* (maintainer decision 5 of 2026-12-16): both Q1 Runs on exactly the TestPyPI files, each archived and independently reviewed, both passing the read-only post-run verification, and the result held as a committed qualification record whose digests the pipeline checks through <<qualification-binding>>. Reported separately, one never replacing the other; a truthful stop is a valid outcome and is recorded as `failed` or `not_run`, never as a pass. Its results are a basis of the G8 decision; on success no separate human G7 release is given. |Operator (evidence and record), CI (`qualification-gate`)
 |G8 |The `pypi` environment's required-reviewer approval: the one regular human release act and the binding authorization of the PyPI publication; never inferred from a green job, and mechanically re-checked in `publish-pypi` before the upload. No confirmation in chat is requested in addition. |Maintainer
diff --git a/scripts/gates.yaml b/scripts/gates.yaml
index a0fb5244..c912b97c 100644
--- a/scripts/gates.yaml
+++ b/scripts/gates.yaml
@@ -32,9 +32,12 @@
 #     would run the long test gate twice per probe and per Hop.
 #   * `timeout_seconds` is the per-command cap a Commission declares (required
 #     for a Commission gate; the Coordinator's hard maximum is 1500).
-#   * `typical_seconds` is null where nothing has been measured. The two values
-#     given are single local wall-clock measurements of 2026-12-23 and are
-#     informational, not a budget.
+#   * `typical_seconds` is null where nothing has been measured. The values
+#     given are single local wall-clock measurements and are informational, not
+#     a budget: `lint` and `format-check` on 2026-12-23, and `docs-render` on
+#     2026-12-28 (234 s over 1222 files, with another test suite running on the
+#     same machine; the hosted `check` job's `timeout-minutes` is the GitHub
+#     default of 360, and no hosted duration has been measured).
 #   * Not listed, because no Makefile target exists and this change adds none:
 #     a `gates-check` gate for `wfc_gates.py check`. The consistency check runs
 #     as a test today.
@@ -45,6 +48,9 @@
 # `make release-preflight` already runs `make doc-catalog` before
 # `make doc-catalog-check` (the fix of the second defect in the BUG record is
 # done, by the maintainer's instruction); the ten lines below are its recipe.
+# The hosted `check` job runs the same two steps, after `make docs-render`
+# (Slice 3 of the design; awaiting hosted confirmation -- only a hosted run on
+# `main`, the maintainer's act, can establish the workflow change).
 #
 # `format-check` is a bounded gate: its recipe covers five named files, which
 # pyproject.toml documents as provisional until the baseline is formatted in a
@@ -99,7 +105,7 @@ gates:
     argv: [make, docs-render]
     toolchain: ruby
     timeout_seconds: 900
-    typical_seconds: null
+    typical_seconds: 234
     contexts:
       commission: {requirement: when_documentation, order: 30}
       pre_push: {requirement: required, order: 40}
@@ -179,25 +185,6 @@ gates:
 # `aspect: invocation` means the place runs the gate by another command, in the
 # named `step`. Only the hosted `pipeline` is comparable this way today.
 exemptions:
-  - gate: doc-catalog
-    context: pipeline
-    aspect: presence
-    reason: >-
-      No hosted step exists. The catalog is generated under the ignored build/
-      directory, and the hosted cost of generating it is unmeasured.
-    owner: maintainer
-    record: FTR-WFC-SINGLE-GATE-LIST.adoc
-
-  - gate: doc-catalog-check
-    context: pipeline
-    aspect: presence
-    reason: >-
-      No hosted step exists although the gate is required by the preflight and
-      by REQUIRED_GATES; it needs `make doc-catalog` first and its hosted cost
-      is unmeasured.
-    owner: maintainer
-    record: BUG-WFC-GATE-COVERAGE-DRIFT.adoc
-
   - gate: test
     context: pipeline
     aspect: invocation
@@ -220,17 +207,6 @@ exemptions:
     owner: maintainer
     record: FTR-WFC-SINGLE-GATE-LIST.adoc
 
-  - gate: docs-render
-    context: pipeline
-    aspect: invocation
-    step: Documentation renders strictly (G5)
-    reason: >-
-      The hosted step renders nine named documents with an inline asciidoctor
-      call; `make docs-render` renders every .adoc file under docs/, and its
-      hosted duration is unmeasured.
-    owner: maintainer
-    record: BUG-WFC-GATE-COVERAGE-DRIFT.adoc
-
 # Prose that restates a gate sequence. Until one generated table replaces them
 # (Slice 7), each enumeration must name exactly the gates the manifest projects
 # for the stated context. The span runs from `begin` to `end` (whitespace
diff --git a/tests/integration/test_release_rehearsal.py b/tests/integration/test_release_rehearsal.py
index 8066e818..873a9809 100644
--- a/tests/integration/test_release_rehearsal.py
+++ b/tests/integration/test_release_rehearsal.py
@@ -88,6 +88,7 @@ gate = _load("wfc_release_gate_rehearsed", SCRIPTS / "wfc_release_gate.py")
 closure = _load("wfc_release_closure_rehearsed", SCRIPTS / "wfc_release_closure.py")
 q1 = _load("wfc_release_q1_rehearsed", SCRIPTS / "wfc_release_q1.py")
 release_check = _load("wfc_release_check_rehearsed", SCRIPTS / "wfc_release_check.py")
+gates = _load("wfc_gates_rehearsed", SCRIPTS / "wfc_gates.py")
 
 VERSION = "0.1.0b9"
 PREVIOUS = "0.1.0b8"
@@ -1349,6 +1350,57 @@ def test_the_gate_of_the_pipeline_passes_on_the_rehearsed_qualification(rehearsa
     assert rehearsal.server.writes == []
 
 
+def _check_job_steps() -> list[dict]:
+    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
+    return document["jobs"]["check"]["steps"]
+
+
+def _make_targets(step: dict) -> list[str]:
+    return re.findall(r"^\s*make\s+([A-Za-z][A-Za-z0-9_-]*)", str(step.get("run", "")), re.M)
+
+
+def test_the_hosted_check_job_renders_and_catalogs_in_the_order_of_the_manifest():
+    """Slice 3 of the single gate list: the render and catalog steps, read as data.
+
+    The three gates the hosted job runs after the smoke are the manifest's
+    pre-push gates in the manifest's own order, each exactly once through
+    `make`, unconditionally, after the Asciidoctor install they depend on, and
+    none of them is still exempt. Whether the hosted run passes is established
+    only by a hosted run on `main`, never by this test.
+    """
+    manifest = gates.load_manifest(ROOT / gates.MANIFEST)
+    steps = _check_job_steps()
+    wanted = [name for name in gates.names(manifest, "pre_push")
+              if name in ("docs-render", "doc-catalog", "doc-catalog-check")]
+    assert wanted == ["docs-render", "doc-catalog", "doc-catalog-check"]
+
+    positions = []
+    for name in wanted:
+        owners = [i for i, step in enumerate(steps) if name in _make_targets(step)]
+        assert len(owners) == 1, f"`make {name}` must run in exactly one step: {owners}"
+        step = steps[owners[0]]
+        assert str(step["run"]).strip() == f"make {name}", step
+        assert "if" not in step, f"`make {name}` must not be conditional: {step}"
+        positions.append(owners[0])
+    assert positions == sorted(positions) and len(set(positions)) == 3
+
+    install = next(i for i, step in enumerate(steps)
+                   if str(step.get("name", "")).startswith("Install Asciidoctor"))
+    assert install < positions[0]
+    # The catalog is generated, then read: nothing sits between the two steps.
+    assert positions[2] == positions[1] + 1
+
+    rendered = next(step for step in steps if "docs-render" in _make_targets(step))
+    assert rendered["name"] == "Documentation renders strictly (G5)"
+    assert not any("asciidoctor --safe-mode" in str(step.get("run", "")) for step in steps), (
+        "the inline nine-document render is replaced by `make docs-render`")
+
+    exempt = {(item["gate"], item["context"]) for item in manifest["exemptions"]}
+    assert not exempt & {(name, "pipeline") for name in wanted}
+    assert {name for name, _ in exempt} == {"test", "build"}
+    assert gates.check(ROOT) == []
+
+
 def test_the_checked_artifact_is_the_published_artifact(rehearsal):
     """The pipeline's `sha256sum -c` step, rehearsed over the same dist/ the gate read."""
     listed = {}

```
