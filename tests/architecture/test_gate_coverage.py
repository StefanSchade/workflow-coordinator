"""The single gate list agrees with every place that restates it.

``scripts/gates.yaml`` is the one list of deterministic gates
(``docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc``, Slice 1; the cause and the gap
table are in ``docs/backlog/BUG-WFC-GATE-COVERAGE-DRIFT.adoc``). The comparison
itself is ``wfc_gates.check``, which can also run as a gate. These tests do two
things: they run it against the real tree, and they show that every assertion
of it fails when the artifact it guards is perturbed. Each perturbation is made
in a temporary copy of the real artifacts, never in the repository, and the
unperturbed copy is first shown to pass, so a failure is caused by the
perturbation alone.
"""

from __future__ import annotations

import importlib.util
import re
import shlex
import shutil
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "wfc_gates.py"

_spec = importlib.util.spec_from_file_location("wfc_gates_under_test", SCRIPT)
gates = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gates)

# What the gap table of BUG-WFC-GATE-COVERAGE-DRIFT shows, plus the catalog line
# the maintainer added to the preflight: gate -> the contexts that run it.
GAP_TABLE = {
    "lint": {"commission", "pre_push", "pipeline", "release_state"},
    "format-check": {"commission", "pre_push", "pipeline", "release_state"},
    "test": {"commission", "pre_push", "pipeline", "release_state"},
    "docs-render": {"commission", "pre_push", "pipeline", "release_state"},
    "doc-catalog": {"pre_push", "pipeline"},
    "doc-catalog-check": {"pre_push", "pipeline", "release_state"},
    "build": {"pre_push", "pipeline", "release_state"},
    "dist-audit": {"pre_push", "pipeline", "release_state"},
    "release-check": {"pre_push", "pipeline"},
    "release-q1-probe": {"pre_push"},
}

# The four-gate sequence of Commission wfc-gates-005 (lint, format-check,
# docs-render, test), as its request declares it.
COMMISSION_EVIDENCE = [
    {"name": "lint", "argv": ["make", "lint"], "timeout_seconds": 900},
    {"name": "format-check", "argv": ["make", "format-check"], "timeout_seconds": 900},
    {"name": "docs-render", "argv": ["make", "docs-render"], "timeout_seconds": 900},
    {"name": "test", "argv": ["make", "test"], "timeout_seconds": 1500},
]
COMMISSION_FLAGS = (
    "--evidence-command lint --evidence-argv make --evidence-argv lint "
    "--evidence-timeout 900 \\\n"
    "--evidence-command format-check --evidence-argv make --evidence-argv format-check "
    "--evidence-timeout 900 \\\n"
    "--evidence-command docs-render --evidence-argv make --evidence-argv docs-render "
    "--evidence-timeout 900 \\\n"
    "--evidence-command test --evidence-argv make --evidence-argv test "
    "--evidence-timeout 1500\n"
)
PRE_PUSH_NAMES = [
    "lint",
    "format-check",
    "test",
    "docs-render",
    "doc-catalog",
    "doc-catalog-check",
    "build",
    "dist-audit",
    "release-check",
    "release-q1-probe",
]
RELEASE_STATE_NAMES = [
    "lint",
    "format-check",
    "test",
    "docs-render",
    "doc-catalog-check",
    "build",
    "dist-audit",
]
REQUEST = ROOT / ".wfc" / "governance" / "wfc-gates-005" / "request.yaml"


def _manifest() -> dict:
    return gates.load_manifest(ROOT / gates.MANIFEST)


def _sequence_of(flags: str) -> list[dict]:
    """Group evidence flags the way ``wfc plan`` does: a command opens a gate."""

    tokens = shlex.split(flags.replace("\\\n", " "))
    sequence: list[dict] = []
    for option, value in zip(tokens[::2], tokens[1::2]):
        if option == "--evidence-command":
            sequence.append({"name": value, "argv": [], "timeout_seconds": None})
        elif option == "--evidence-argv":
            sequence[-1]["argv"].append(value)
        elif option == "--evidence-timeout":
            sequence[-1]["timeout_seconds"] = int(value)
        else:
            raise AssertionError(option)
    return sequence


# ---------------------------------------------------------------- temporary trees


def _tree(tmp_path: Path) -> Path:
    """A throwaway tree holding exactly the files ``check`` reads, copied unchanged."""

    manifest = _manifest()
    relatives = [gates.MAKEFILE, gates.WORKFLOW, gates.MANIFEST, gates.RELEASE_STATE]
    relatives += [Path(item["path"]) for item in manifest["documents"]]
    relatives += [gates.RECORD_DIRECTORY / item["record"] for item in manifest["exemptions"]]
    root = tmp_path / "tree"
    for relative in relatives:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / relative, target)
    return root


def _edit(root: Path, relative: str, old: str, new: str) -> None:
    path = root / relative
    text = path.read_text(encoding="utf-8")
    assert old in text, f"the perturbation does not apply to {relative}: {old!r}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _edit_manifest(root: Path, change) -> None:
    path = root / gates.MANIFEST
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _gate(data: dict, name: str) -> dict:
    return next(gate for gate in data["gates"] if gate["name"] == name)


def _exemption(data: dict, gate: str) -> dict:
    return next(item for item in data["exemptions"] if item["gate"] == gate)


def _projector_entry(data: dict) -> dict:
    return next(item for item in data["documents"] if "projector" in item)


def _assert_fails(root: Path, code: str, text: str = "") -> list[str]:
    problems = gates.check(root)
    assert any(p.startswith(code + ":") and text in p for p in problems), problems
    return problems


# ----------------------------------------------------------------- the real tree


def test_the_real_tree_agrees_with_the_manifest():
    assert gates.check(ROOT) == []


def test_the_manifest_names_every_gate_of_the_gap_table_with_its_contexts():
    manifest = _manifest()
    assert {gate["name"]: set(gate["contexts"]) for gate in manifest["gates"]} == GAP_TABLE
    requirements = {
        (gate["name"], context): entry["requirement"]
        for gate in manifest["gates"]
        for context, entry in gate["contexts"].items()
    }
    assert requirements[("docs-render", "commission")] == "when_documentation"
    assert requirements[("release-check", "pipeline")] == "tag_only"
    assert {v for k, v in requirements.items() if k[1] != "commission"} <= {"required", "tag_only"}
    assert {gate["name"] for gate in manifest["gates"] if gate["toolchain"] == "ruby"} == {
        "docs-render"
    }


def test_the_manifest_has_one_kind_per_line_of_the_preflight():
    kinds = {gate["name"]: gate["kind"] for gate in _manifest()["gates"]}
    assert kinds["release-check"] == "check"
    assert kinds["release-q1-probe"] == "probe"
    assert kinds["doc-catalog"] == "prepare"
    assert {name for name, kind in kinds.items() if kind == "gate"} == (
        set(GAP_TABLE) - {"doc-catalog", "release-check", "release-q1-probe"}
    )


def test_every_exemption_names_a_reason_an_owner_and_a_record():
    exemptions = _manifest()["exemptions"]
    # Slice 3 removed the catalog and render exemptions: the hosted job runs
    # `make doc-catalog`, `make doc-catalog-check` and `make docs-render`. What
    # remains are the two deliberate offline-bundle wrappers, and no other.
    assert {(item["gate"], item["context"], item["aspect"]) for item in exemptions} == {
        ("test", "pipeline", "invocation"),
        ("build", "pipeline", "invocation"),
    }
    for item in exemptions:
        assert item["reason"].strip() and item["owner"].strip(), item
        assert (ROOT / gates.RECORD_DIRECTORY / item["record"]).is_file(), item


def test_the_projections_are_the_ordered_lists_of_each_context():
    manifest = _manifest()
    assert gates.names(manifest, "commission") == ["lint", "format-check", "test"]
    assert gates.names(manifest, "commission", documentation=True) == [
        "lint",
        "format-check",
        "docs-render",
        "test",
    ]
    assert gates.names(manifest, "pre_push") == PRE_PUSH_NAMES
    assert gates.names(manifest, "release_state") == RELEASE_STATE_NAMES
    assert set(gates.names(manifest, "pipeline")) == set(GAP_TABLE) - {"release-q1-probe"}
    argv = {g["name"]: gates.argv_of(g, "pre_push") for g in gates.select(manifest, "pre_push")}
    assert argv["release-check"] == ["make", "release-check", "PRE_PUSH=1"]
    assert argv["lint"] == ["make", "lint"]


def test_the_command_line_projects_names_argv_and_flags(capsys):
    assert gates.main(["names", "--context", "release_state"]) == 0
    assert capsys.readouterr().out.split() == RELEASE_STATE_NAMES
    assert gates.main(["argv", "--context", "pre_push"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "make lint" and lines[8] == "make release-check PRE_PUSH=1"
    assert len(lines) == 10
    assert gates.main(["evidence-flags", "--documentation"]) == 0
    assert capsys.readouterr().out == COMMISSION_FLAGS
    assert gates.main(["check"]) == 0


# ------------------------------------------------- the Commission's own sequence


def test_evidence_flags_reproduce_this_commissions_four_gate_sequence_byte_for_byte():
    flags = gates.evidence_flags(_manifest(), documentation=True)
    assert flags == COMMISSION_FLAGS
    assert _sequence_of(flags) == COMMISSION_EVIDENCE


def test_evidence_flags_without_documentation_omit_only_the_render_gate():
    flags = gates.evidence_flags(_manifest())
    assert [gate["name"] for gate in _sequence_of(flags)] == ["lint", "format-check", "test"]
    assert _sequence_of(flags) == [g for g in COMMISSION_EVIDENCE if g["name"] != "docs-render"]


@pytest.mark.skipif(not REQUEST.is_file(), reason="the Commission directory is not present")
def test_evidence_flags_equal_the_declared_sequence_of_the_commission_request():
    declared = yaml.safe_load(REQUEST.read_text(encoding="utf-8"))["evidence"]
    flags = gates.evidence_flags(_manifest(), documentation=True)
    assert _sequence_of(flags) == declared


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda d: _gate(d, "test").update(timeout_seconds=900), id="timeout"),
        pytest.param(lambda d: _gate(d, "lint")["contexts"].pop("commission"), id="gate-dropped"),
        pytest.param(
            lambda d: _gate(d, "docs-render")["contexts"]["commission"].update(order=50),
            id="order",
        ),
        pytest.param(
            lambda d: _gate(d, "format-check").update(argv=["make", "format-check", "-n"]),
            id="argv",
        ),
    ],
)
def test_the_flags_assertion_fails_when_the_manifest_changes(tmp_path, change):
    root = _tree(tmp_path)
    assert gates.evidence_flags(gates.load_manifest(root / gates.MANIFEST), documentation=True) == (
        COMMISSION_FLAGS
    )
    _edit_manifest(root, change)
    try:
        flags = gates.evidence_flags(gates.load_manifest(root / gates.MANIFEST), documentation=True)
    except gates.ManifestError:
        return  # an argv that is not `make <name>` is refused outright
    assert flags != COMMISSION_FLAGS


# ------------------------------------------------------- perturbations of places

MAKEFILE_CASES = [
    pytest.param("\t$(MAKE) build\n", "", "makefile.preflight_mismatch", id="line-dropped"),
    pytest.param(
        "\t$(MAKE) lint\n\t$(MAKE) format-check\n",
        "\t$(MAKE) format-check\n\t$(MAKE) lint\n",
        "makefile.preflight_mismatch",
        id="order-swapped",
    ),
    pytest.param(
        "$(MAKE) release-check PRE_PUSH=1",
        "$(MAKE) release-check",
        "makefile.preflight_mismatch",
        id="argument-dropped",
    ),
    pytest.param(
        "\t$(MAKE) dist-audit\n",
        "\t$(MAKE) dist-audit\n\t$(MAKE) coverage\n",
        "makefile.preflight_mismatch",
        id="line-added",
    ),
    pytest.param(
        "\t$(MAKE) doc-catalog\n", "", "makefile.preflight_mismatch", id="catalog-line-removed"
    ),
    pytest.param(
        "\t$(MAKE) release-q1-probe\n",
        "\tmake release-q1-probe\n",
        "makefile.preflight_line",
        id="line-not-a-make-invocation",
    ),
    pytest.param("build:\n", "package:\n", "makefile.target_missing", id="target-renamed"),
    pytest.param(
        "lint:\n", "lint: format-check\n", "makefile.aggregate", id="commission-gate-aggregates"
    ),
    pytest.param(
        "check: lint format-check test\n",
        "check: lint format-check test docs-render\n",
        "makefile.check_needs_ruby",
        id="check-needs-ruby",
    ),
    pytest.param(
        "check: lint format-check test\n",
        "check: lint format-check test indirect\nindirect: docs-render\n",
        "makefile.check_needs_ruby",
        id="check-needs-ruby-indirectly",
    ),
]


def test_the_makefile_assertions_hold_on_an_unperturbed_copy(tmp_path):
    assert gates.check(_tree(tmp_path)) == []


@pytest.mark.parametrize(("old", "new", "code"), MAKEFILE_CASES)
def test_each_makefile_assertion_fails_when_the_makefile_is_perturbed(tmp_path, old, new, code):
    root = _tree(tmp_path)
    _edit(root, "Makefile", old, new)
    _assert_fails(root, code)


def test_a_manifest_aggregate_in_the_commission_context_fails(tmp_path):
    root = _tree(tmp_path)

    def add_check(data):
        data["gates"].insert(
            0,
            {
                "name": "check",
                "make": "check",
                "kind": "gate",
                "argv": ["make", "check"],
                "toolchain": "python",
                "timeout_seconds": 1500,
                "typical_seconds": None,
                "contexts": {"commission": {"requirement": "required", "order": 5}},
            },
        )

    _edit_manifest(root, add_check)
    _assert_fails(root, "makefile.aggregate", "commission gate check")


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(
            lambda d: _gate(d, "test")["contexts"]["pre_push"].update(order=45), id="order"
        ),
        pytest.param(lambda d: _gate(d, "build")["contexts"].pop("pre_push"), id="gate-removed"),
        pytest.param(
            lambda d: _gate(d, "release-check")["contexts"]["pre_push"].pop("args"),
            id="arguments-removed",
        ),
    ],
)
def test_the_preflight_assertion_fails_when_the_manifest_changes(tmp_path, change):
    root = _tree(tmp_path)
    _edit_manifest(root, change)
    _assert_fails(root, "makefile.preflight_mismatch")


WORKFLOW_CASES = [
    pytest.param(
        "      - name: Lint\n        run: make lint\n\n",
        "",
        "workflow.step_missing",
        id="step-removed",
    ),
    pytest.param(
        "        run: make lint\n",
        "        run: |\n          make lint\n          make mystery-gate\n",
        "workflow.unknown_gate",
        id="step-without-a-gate",
    ),
    pytest.param(
        "        if: startsWith(github.ref, 'refs/tags/v')\n        run: |\n"
        "          set -euo pipefail\n          make release-check",
        "        run: |\n          set -euo pipefail\n          make release-check",
        "workflow.tag_condition",
        id="tag-only-step-made-unconditional",
    ),
    pytest.param(
        "      - name: Lint\n        run: make lint\n",
        "      - name: Lint\n        if: startsWith(github.ref, 'refs/tags/v')\n"
        "        run: make lint\n",
        "workflow.tag_condition",
        id="required-step-made-tag-only",
    ),
    # The invocation exemptions that remain are the two offline-bundle wrappers.
    # Each case makes the exempt step itself run the gate through `make`.
    pytest.param(
        '          set -euo pipefail\n          mkdir -p "$XDG_CONFIG_HOME/git"\n',
        '          set -euo pipefail\n          make test\n          mkdir -p "$XDG_CONFIG_HOME/git"\n',
        "exemption.stale",
        id="invocation-exemption-resolved",
    ),
    pytest.param(
        "      - name: Build distributions\n        run: >\n",
        "      - name: Build distributions\n        run: |\n          make build\n",
        "exemption.stale",
        id="invocation-exemption-resolved-build",
    ),
    # A separate new step runs an exempt gate through `make`: the exemption no
    # longer describes the workflow, whichever step holds the call.
    pytest.param(
        "      - name: Distribution content audit (C2, G3)\n",
        "      - name: Build through make\n        run: make build\n\n"
        "      - name: Distribution content audit (C2, G3)\n",
        "exemption.stale",
        id="presence-exemption-resolved",
    ),
    pytest.param(
        "      - name: Distribution content audit (C2, G3)\n",
        "      - name: Test through make\n        run: make test\n\n"
        "      - name: Distribution content audit (C2, G3)\n",
        "exemption.stale",
        id="presence-exemption-resolved-test",
    ),
    # Slice 3: a deliberately deleted step of the new pipeline is a divergence.
    pytest.param(
        "      - name: Documentation renders strictly (G5)\n        run: make docs-render\n\n",
        "",
        "workflow.step_missing",
        id="render-step-removed",
    ),
    pytest.param(
        "      - name: Generate the documentation catalog\n        run: make doc-catalog\n\n",
        "",
        "workflow.step_missing",
        id="catalog-step-removed",
    ),
    pytest.param(
        "      - name: Documentation catalog check\n        run: make doc-catalog-check\n\n",
        "",
        "workflow.step_missing",
        id="catalog-check-step-removed",
    ),
    pytest.param(
        "        run: make docs-render\n",
        "        run: asciidoctor --safe-mode=safe -a assembled -o /dev/null docs/README.adoc\n",
        "workflow.step_missing",
        id="render-step-inline-again",
    ),
    pytest.param(
        "      - name: Documentation catalog check\n        run: make doc-catalog-check\n",
        "      - name: Documentation catalog check\n"
        "        if: startsWith(github.ref, 'refs/tags/v')\n        run: make doc-catalog-check\n",
        "workflow.tag_condition",
        id="catalog-check-made-tag-only",
    ),
    pytest.param(
        "      - name: Required test suite\n",
        "      - name: Renamed test suite\n",
        "exemption.stale",
        id="exempt-step-gone",
    ),
    pytest.param(
        "  check:\n    runs-on: ubuntu-24.04\n",
        "  verify:\n    runs-on: ubuntu-24.04\n",
        "workflow.unreadable",
        id="job-renamed",
    ),
]


@pytest.mark.parametrize(("old", "new", "code"), WORKFLOW_CASES)
def test_each_workflow_assertion_fails_when_the_workflow_is_perturbed(tmp_path, old, new, code):
    root = _tree(tmp_path)
    _edit(root, ".github/workflows/release.yml", old, new)
    _assert_fails(root, code)


@pytest.mark.parametrize("gate", ["test", "build"])
def test_a_removed_exemption_exposes_the_divergence_it_named(tmp_path, gate):
    # The wrappers are the exemptions that remain; with one removed, no step
    # runs `make <gate>` and the divergence it named is a missing step.
    root = _tree(tmp_path)
    assert gates.check(root) == []
    _edit_manifest(root, lambda d: d["exemptions"].remove(_exemption(d, gate)))
    _assert_fails(root, "workflow.step_missing", f"`make {gate}`")


def test_an_exemption_added_for_a_gate_that_has_a_step_is_stale(tmp_path):
    # The presence aspect has no entry left; the schema still carries it, and an
    # exemption that declares a step missing while the workflow runs it fails.
    root = _tree(tmp_path)

    def exempt_the_catalog_check(data):
        data["exemptions"].append(
            {
                "gate": "doc-catalog-check",
                "context": "pipeline",
                "aspect": "presence",
                "reason": "a perturbation: the step exists",
                "owner": "maintainer",
                "record": "FTR-WFC-SINGLE-GATE-LIST.adoc",
            }
        )

    _edit_manifest(root, exempt_the_catalog_check)
    _assert_fails(root, "exemption.stale", "doc-catalog-check/pipeline is exempt (presence)")


def test_a_probe_cannot_run_in_the_hosted_pipeline_or_a_commission(tmp_path):
    for context, entry in (
        ("pipeline", {"requirement": "required"}),
        ("commission", {"requirement": "required", "order": 50}),
    ):
        root = _tree(tmp_path / context)
        _edit_manifest(
            root,
            lambda d, c=context, e=entry: _gate(d, "release-q1-probe")["contexts"].update({c: e}),
        )
        _assert_fails(root, "manifest.invalid", "probe")


# Slice 2: REQUIRED_GATES is derived from the manifest, so the script is no longer
# compared with a literal; the guard is that no literal copy comes back.
DERIVATION = "REQUIRED_GATES = _derive_required_gates()"
REQUIRED_GATES_CASES = [
    pytest.param(
        DERIVATION,
        'REQUIRED_GATES = ("lint", "format-check", "test", "docs-render", "doc-catalog-check",\n'
        '                  "build", "dist-audit")',
        "release_state.pinned",
        id="literal-copy-returns",
    ),
    pytest.param(
        DERIVATION,
        'REQUIRED_GATES = ("lint", "format-check", "docs-render", "test", "doc-catalog-check",\n'
        '                  "build", "dist-audit")',
        "release_state.pinned",
        id="literal-copy-with-another-order",
    ),
    pytest.param(
        DERIVATION,
        'REQUIRED_GATES = _derive_required_gates() + ("dist-audit",)',
        "release_state.pinned",
        id="literal-gate-added-to-the-derivation",
    ),
    pytest.param(
        DERIVATION,
        "REQUIRED = _derive_required_gates()",
        "release_state.unreadable",
        id="assignment-not-found",
    ),
]


@pytest.mark.parametrize(("old", "new", "code"), REQUIRED_GATES_CASES)
def test_each_required_gates_assertion_fails_when_the_derivation_is_perturbed(
    tmp_path, old, new, code
):
    root = _tree(tmp_path)
    assert gates.check(root) == []
    _edit(root, "scripts/wfc_release_state.py", old, new)
    _assert_fails(root, code)


def test_required_gates_equal_the_release_state_projection_of_the_manifest():
    """The one assertion that compares the derived value with the manifest."""

    spec = importlib.util.spec_from_file_location(
        "wfc_release_state_under_gate_test", ROOT / "scripts" / "wfc_release_state.py"
    )
    inspector = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = inspector  # its dataclasses need the module registered
    try:
        spec.loader.exec_module(inspector)
    finally:
        del sys.modules[spec.name]
    expected = tuple(gates.names(_manifest(), "release_state"))
    assert inspector.REQUIRED_GATES == expected == tuple(RELEASE_STATE_NAMES)


def test_the_derived_tuple_follows_the_manifest_and_an_emptied_context_is_refused(tmp_path):
    root = _tree(tmp_path)
    assert gates.required_gates(root / gates.MANIFEST) == tuple(RELEASE_STATE_NAMES)
    _edit_manifest(root, lambda d: _gate(d, "lint")["contexts"].pop("release_state"))
    assert gates.required_gates(root / gates.MANIFEST) == tuple(RELEASE_STATE_NAMES[1:])
    assert gates.check(root) == []  # the derivation still holds; the value follows the manifest

    def drop_all(data):
        for gate in data["gates"]:
            gate["contexts"].pop("release_state", None)

    _edit_manifest(root, drop_all)
    with pytest.raises(gates.ManifestError, match="names no gate"):
        gates.required_gates(root / gates.MANIFEST)
    _assert_fails(root, "release_state.empty")


DOCUMENT_CASES = [
    pytest.param(
        "docs/developer_guide/ch04_release_management.adoc",
        "`doc-catalog-check`, `build`, `dist-audit`, the read-only",
        "`build`, `dist-audit`, the read-only",
        "document.mismatch",
        id="ch04-preflight-gate-dropped",
    ),
    pytest.param(
        "docs/developer_guide/ch04_release_management.adoc",
        "`lint`, `format-check`, `test`, `docs-render`, `doc-catalog-check`, `build`,",
        "`lint`, `format-check`, `docs-render`, `test`, `doc-catalog-check`, `build`,",
        "document.mismatch",
        id="ch04-preflight-order-changed",
    ),
    pytest.param(
        "docs/developer_guide/ch01_development.adoc",
        "`docs-render` -- since",
        "-- since",
        "document.mismatch",
        id="ch01-documentation-gate-dropped",
    ),
    pytest.param(
        "docs/developer_guide/ch01_development.adoc",
        "since a Commission declares",
        "since commissions declare",
        "document.span_missing",
        id="ch01-span-reworded",
    ),
    # Slice 4: the friction entry and the operator texts point at the projector
    # instead of enumerating. Each has two perturbations: the call is gone, or
    # a gate is typed by hand again.
    pytest.param(
        "docs/backlog/FTR-WFC-LEVEL1-OPERATOR-GUIDANCE.adoc",
        "`python3 scripts/wfc_gates.py evidence-flags --documentation`",
        "`the projector`",
        "document.projector_missing",
        id="friction-entry-projector-call-removed",
    ),
    pytest.param(
        "docs/backlog/FTR-WFC-LEVEL1-OPERATOR-GUIDANCE.adoc",
        "it adds the\ndocumentation gate.",
        "it adds the\ndocumentation gate (`docs-render`).",
        "document.enumerated",
        id="friction-entry-gate-typed-by-hand",
    ),
    pytest.param(
        "docs/operator_manual/ch03_running/01_preparation.adoc",
        "python3 scripts/wfc_gates.py evidence-flags --documentation",
        "python3 scripts/wfc_gates.py names",
        "document.projector_missing",
        id="preparation-example-projector-call-removed",
    ),
    pytest.param(
        "docs/operator_manual/ch03_running/01_preparation.adoc",
        "--program           robust@v1 \\\n",
        "--program           robust@v1 \\\n"
        "  --evidence-command  lint --evidence-argv make --evidence-argv lint \\\n",
        "document.enumerated",
        id="preparation-example-gate-typed-by-hand",
    ),
    pytest.param(
        "docs/operator_manual/ch02_commissioning/02_authoring.adoc",
        "python3 scripts/wfc_gates.py evidence-flags --documentation",
        "python3 scripts/wfc_gates.py names",
        "document.projector_missing",
        id="authoring-example-projector-call-removed",
    ),
    pytest.param(
        "docs/operator_manual/ch02_commissioning/02_authoring.adoc",
        "--program           robust@v1 \\\n",
        "--program           robust@v1 \\\n"
        "  --evidence-command  task-check --evidence-argv make --evidence-argv test \\\n",
        "document.enumerated",
        id="authoring-example-gate-typed-by-hand",
    ),
    pytest.param(
        "docs/operator_manual/ch08_examples/03_commission_to_archive.adoc",
        "python3 scripts/wfc_gates.py evidence-flags",
        "python3 scripts/wfc_gates.py names",
        "document.projector_missing",
        id="archive-example-projector-call-removed",
    ),
    pytest.param(
        "docs/operator_manual/ch08_examples/03_commission_to_archive.adoc",
        "--program           simple@v1 \\\n",
        "--program           simple@v1 \\\n"
        "  --evidence-command  lint --evidence-argv make --evidence-argv lint \\\n",
        "document.enumerated",
        id="archive-example-gate-typed-by-hand",
    ),
    pytest.param(
        "docs/operator-notes.md",
        "python3 scripts/wfc_gates.py evidence-flags --documentation",
        "python3 scripts/wfc_gates.py names",
        "document.projector_missing",
        id="operator-notes-projector-call-removed",
    ),
    pytest.param(
        "docs/operator-notes.md",
        "Use the second form",
        "Use the second form (`lint`, then `test`)",
        "document.enumerated",
        id="operator-notes-flag-block-typed-by-hand",
    ),
    pytest.param(
        "docs/operator-notes.md",
        "`make format-check`, `make test`",
        "`make test`",
        "document.mismatch",
        id="operator-notes-gate-sentence-gate-dropped",
    ),
]


@pytest.mark.parametrize(("relative", "old", "new", "code"), DOCUMENT_CASES)
def test_each_document_assertion_fails_when_the_enumeration_is_perturbed(
    tmp_path, relative, old, new, code
):
    root = _tree(tmp_path)
    _edit(root, relative, old, new)
    _assert_fails(root, code)


PROJECTOR_DOCUMENTS = [
    item["path"] for item in _manifest()["documents"] if "projector" in item
]


def test_the_operator_texts_of_slice_4_are_all_checked_against_the_projector_call():
    assert sorted(PROJECTOR_DOCUMENTS) == [
        "docs/backlog/FTR-WFC-LEVEL1-OPERATOR-GUIDANCE.adoc",
        "docs/operator-notes.md",
        "docs/operator_manual/ch02_commissioning/02_authoring.adoc",
        "docs/operator_manual/ch03_running/01_preparation.adoc",
        "docs/operator_manual/ch08_examples/03_commission_to_archive.adoc",
    ]


def _typed_evidence_commands(text: str, known: set) -> list[str]:
    """Gate names a text declares with a literal ``--evidence-command NAME``."""

    found = re.findall(r"--evidence-command\s+([A-Za-z][A-Za-z0-9-]*)", text)
    return [name for name in found if name in known or name == "task-check"]


@pytest.mark.parametrize("relative", sorted(set(PROJECTOR_DOCUMENTS)))
def test_no_projector_document_types_an_evidence_command_of_the_manifest(relative):
    known = {gate["name"] for gate in _manifest()["gates"]}
    text = (ROOT / relative).read_text(encoding="utf-8")
    assert _typed_evidence_commands(text, known) == []
    # The scan sees what it is meant to see: a hand-typed gate fails it.
    typed = text + "\n--evidence-command lint --evidence-argv make --evidence-argv lint\n"
    assert _typed_evidence_commands(typed, known) == ["lint"]


def test_a_document_that_cannot_be_read_fails(tmp_path):
    root = _tree(tmp_path)
    (root / "docs/developer_guide/ch04_release_management.adoc").unlink()
    _assert_fails(root, "document.unreadable")


def test_the_document_assertion_fails_when_the_manifest_changes(tmp_path):
    root = _tree(tmp_path)
    _edit_manifest(root, lambda d: _gate(d, "docs-render")["contexts"].pop("pre_push"))
    _assert_fails(root, "document.mismatch")


# ------------------------------------------------------------------- exemptions


@pytest.mark.parametrize(
    ("change", "text"),
    [
        pytest.param(
            lambda d: _exemption(d, "test").pop("reason"), "reason is required", id="reason"
        ),
        pytest.param(
            lambda d: _exemption(d, "test").update(owner=" "), "owner is required", id="owner"
        ),
        pytest.param(
            lambda d: _exemption(d, "test").pop("record"), "record is required", id="record"
        ),
        pytest.param(
            lambda d: _exemption(d, "test").pop("step"), "names the workflow step", id="step"
        ),
        pytest.param(
            lambda d: _exemption(d, "test").update(gate="nothing"),
            "not in the manifest",
            id="unknown-gate",
        ),
        pytest.param(
            lambda d: d["exemptions"].append(dict(_exemption(d, "test"))),
            "listed more than once",
            id="duplicate",
        ),
    ],
)
def test_an_exemption_without_its_reason_owner_record_or_target_is_refused(tmp_path, change, text):
    root = _tree(tmp_path)
    _edit_manifest(root, change)
    _assert_fails(root, "manifest.invalid", text)


def test_an_exemption_naming_a_missing_record_fails(tmp_path):
    root = _tree(tmp_path)
    _edit_manifest(root, lambda d: _exemption(d, "build").update(record="NO-SUCH-RECORD.adoc"))
    _assert_fails(root, "exemption.record_missing", "NO-SUCH-RECORD.adoc")


# --------------------------------------------------------------------- manifest


@pytest.mark.parametrize(
    ("change", "text"),
    [
        pytest.param(
            lambda d: _gate(d, "docs-render")["contexts"]["commission"].update(order=10),
            "already used by",
            id="duplicate-order",
        ),
        pytest.param(
            lambda d: _gate(d, "lint").pop("timeout_seconds"),
            "needs timeout_seconds",
            id="commission-gate-without-timeout",
        ),
        pytest.param(
            lambda d: _gate(d, "test").update(timeout_seconds=1501),
            "needs timeout_seconds",
            id="timeout-above-the-coordinator-maximum",
        ),
        pytest.param(
            lambda d: _gate(d, "lint").update(argv=["make", "lintx"]),
            "argv must be",
            id="argv-not-make-name",
        ),
        pytest.param(
            lambda d: _gate(d, "lint").update(invented="x"), "unknown keys", id="unknown-gate-key"
        ),
        pytest.param(
            lambda d: d.update(invented=1), "unknown top-level keys", id="unknown-top-level-key"
        ),
        pytest.param(
            lambda d: d.update(schema_version=2), "schema_version must be", id="schema-version"
        ),
        pytest.param(
            lambda d: _gate(d, "doc-catalog")["contexts"].update(
                commission={"requirement": "required", "order": 50}
            ),
            "only an atomic",
            id="non-gate-in-commission",
        ),
        pytest.param(
            lambda d: _gate(d, "lint")["contexts"]["pipeline"].update(requirement="always"),
            "requirement must be one of",
            id="requirement-vocabulary",
        ),
        pytest.param(
            lambda d: _gate(d, "lint")["contexts"].update(elsewhere={"requirement": "required"}),
            "unknown context",
            id="unknown-context",
        ),
        pytest.param(
            lambda d: _gate(d, "lint").update(typical_seconds=0),
            "typical_seconds",
            id="measurement",
        ),
        pytest.param(
            lambda d: _gate(d, "lint").update(toolchain="java"), "toolchain must be", id="toolchain"
        ),
        pytest.param(
            lambda d: d["gates"].append(dict(_gate(d, "lint"))),
            "listed more than once",
            id="duplicate-gate",
        ),
        pytest.param(
            lambda d: _projector_entry(d).update(projector="names"),
            "projector must be one of",
            id="unknown-projector",
        ),
        pytest.param(
            lambda d: _projector_entry(d).update(context="pre_push"),
            "prints the commission context",
            id="projector-of-another-context",
        ),
        pytest.param(
            lambda d: _projector_entry(d).pop("documentation"),
            "documentation must be true or false",
            id="projector-without-documentation",
        ),
    ],
)
def test_each_manifest_rule_fails_when_the_manifest_is_perturbed(tmp_path, change, text):
    root = _tree(tmp_path)
    _edit_manifest(root, change)
    _assert_fails(root, "manifest.invalid", text)


def test_an_unreadable_manifest_fails_closed_instead_of_projecting_nothing(tmp_path):
    root = _tree(tmp_path)
    (root / gates.MANIFEST).unlink()
    _assert_fails(root, "manifest.invalid", "cannot read")
    with pytest.raises(gates.ManifestError, match="cannot read"):
        gates.load_manifest(root / gates.MANIFEST)
    (root / gates.MANIFEST).write_text("gates: [unclosed\n", encoding="utf-8")
    with pytest.raises(gates.ManifestError, match="not valid YAML"):
        gates.load_manifest(root / gates.MANIFEST)
    (root / gates.MANIFEST).write_text("gates: []\nschema_version: 1\n", encoding="utf-8")
    with pytest.raises(gates.ManifestError, match="non-empty list"):
        gates.load_manifest(root / gates.MANIFEST)


def test_the_check_command_reports_every_disagreement_and_exits_one(tmp_path, capsys):
    root = _tree(tmp_path)
    _edit(root, "Makefile", "\t$(MAKE) build\n", "")
    _edit(root, "scripts/wfc_release_state.py", DERIVATION, "REQUIRED = _derive_required_gates()")
    assert gates.main(["check", "--root", str(root)]) == 1
    error = capsys.readouterr().err
    assert "makefile.preflight_mismatch" in error and "release_state.unreadable" in error


# ----------------------------------------------------------------- parser details


def test_the_makefile_reader_joins_continuations_and_skips_assignments_and_special_targets():
    rules = gates.parse_makefile(
        "PYTHON ?= python3\n"
        "RUN := $(PYTHON) -m x\n"
        ".PHONY: a b\n"
        "a: b c\n"
        "\t$(PYTHON) one \\\n"
        "\t\ttwo\n"
        "# a comment\n"
        "\n"
        "b:\n"
        "\t@$(MAKE) a\n"
    )
    assert sorted(rules) == ["a", "b"]
    assert rules["a"] == {"prerequisites": ["b", "c"], "recipe": ["$(PYTHON) one two"]}
    assert rules["b"] == {"prerequisites": [], "recipe": ["@$(MAKE) a"]}


def test_the_document_reader_resolves_aliases_and_ignores_other_words():
    found = gates.document_gates(
        "`lint` (`make lint`), `task-check` (`make test`), `check`, `unknown`, make docs-render",
        {"lint", "test", "docs-render"},
        {"task-check": "test"},
    )
    assert found == ["lint", "test", "docs-render"]


def test_the_document_reader_sees_a_gate_named_only_by_a_backticked_make_call():
    # `make lint` once read as the word "make" and hid the gate it names.
    known = {"lint", "format-check", "test"}
    assert gates.document_gates("`make lint` and `make format-check`", known, {}) == [
        "lint",
        "format-check",
    ]
    assert gates.document_gates("`make check` and `make`", known, {}) == []
