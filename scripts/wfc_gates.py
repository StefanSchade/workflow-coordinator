#!/usr/bin/env python3
"""Project the single gate manifest and check it against the places that restate it.

The manifest is ``scripts/gates.yaml``; the design is
``docs/backlog/FTR-WFC-SINGLE-GATE-LIST.adoc``. This script is read-only: it
reads the manifest and the places it is compared with, writes nothing, runs no
gate and calls no provider.

Usage::

    python3 scripts/wfc_gates.py names --context commission [--documentation]
    python3 scripts/wfc_gates.py argv --context pre_push
    python3 scripts/wfc_gates.py evidence-flags [--documentation]
    python3 scripts/wfc_gates.py check [--root DIR]

``names`` prints the ordered gate names of a context, one per line, and
``argv`` the command lines. ``evidence-flags`` prints the ``wfc plan``
``--evidence-command/--evidence-argv/--evidence-timeout`` flags of the
``commission`` context, ready to paste into a Commission; ``--documentation``
adds the gates a documentation Commission also needs. ``check`` compares the
manifest with the Makefile, the hosted workflow, the documents that restate
a sequence and the documents that must show the ``evidence-flags`` call and
enumerate no gate (a ``projector`` entry), checks that ``REQUIRED_GATES`` is derived from the manifest
(``required_gates``) and not typed beside it, and exits 1 naming every
disagreement.

The manifest is read with PyYAML, a product dependency available in the
development environment.
"""

from __future__ import annotations

import argparse
import ast
import re
import shlex
import sys
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
CONTEXTS = ("commission", "pre_push", "pipeline", "release_state")
KINDS = ("gate", "check", "probe", "prepare")
TOOLCHAINS = ("python", "ruby")
REQUIREMENTS = {
    "commission": ("required", "when_documentation"),
    "pre_push": ("required",),
    "pipeline": ("required", "tag_only"),
    "release_state": ("required",),
}
ORDERED_CONTEXTS = ("commission", "pre_push", "release_state")
EXEMPTION_ASPECTS = ("presence", "invocation")
EXEMPTION_CONTEXTS = ("pipeline",)
PIPELINE_JOB = "check"
COORDINATOR_HARD_MAX_TIMEOUT_SECONDS = 1500

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path("scripts/gates.yaml")
MAKEFILE = Path("Makefile")
WORKFLOW = Path(".github/workflows/release.yml")
RELEASE_STATE = Path("scripts/wfc_release_state.py")
RECORD_DIRECTORY = Path("docs/backlog")
PROJECTOR_SCRIPT = "python3 scripts/wfc_gates.py"
PREFLIGHT_TARGET = "release-preflight"
AGGREGATE_TARGET = "check"

_GATE_KEYS = {
    "name",
    "make",
    "kind",
    "argv",
    "toolchain",
    "timeout_seconds",
    "typical_seconds",
    "contexts",
}
_ENTRY_KEYS = {"requirement", "order", "args"}
_EXEMPTION_KEYS = {"gate", "context", "aspect", "step", "reason", "owner", "record"}
_DOCUMENT_KEYS = {
    "path",
    "context",
    "documentation",
    "ordered",
    "begin",
    "end",
    "aliases",
    "projector",
}
_PROJECTORS = ("evidence-flags",)
_NAME =re.compile(r"^[a-z][a-z0-9-]*$")


class ManifestError(ValueError):
    """The manifest is unreadable or invalid; ``problems`` names every defect found."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


# --------------------------------------------------------------------------- loading


def load_manifest(path: Path) -> dict[str, Any]:
    """Read and validate the manifest; raise ``ManifestError`` naming every defect."""

    try:
        import yaml
    except ImportError as exc:  # fail closed rather than project an empty list
        raise ManifestError([f"PyYAML is required to read the gate manifest: {exc}"]) from exc
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError([f"cannot read {path}: {exc}"]) from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ManifestError([f"{path} is not valid YAML: {exc}"]) from exc
    errors = _validate(data)
    if errors:
        raise ManifestError(errors)
    return data


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate(data: object) -> list[str]:
    if not isinstance(data, dict):
        return ["the manifest is not a mapping"]
    errors: list[str] = []
    unknown = sorted(set(data) - {"schema_version", "gates", "exemptions", "documents"})
    if unknown:
        errors.append(f"unknown top-level keys: {', '.join(map(str, unknown))}")
    if data.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    gates = data.get("gates")
    if not isinstance(gates, list) or not gates:
        errors.append("gates must be a non-empty list")
        return errors
    names: list[str] = []
    orders: dict[str, dict[int, str]] = {context: {} for context in ORDERED_CONTEXTS}
    for position, gate in enumerate(gates):
        where = f"gates[{position}]"
        if not isinstance(gate, dict):
            errors.append(f"{where} is not a mapping")
            continue
        name = gate.get("name")
        where = f"gate {name!r}" if isinstance(name, str) else where
        errors += _validate_gate(gate, where, names, orders)
    gate_names = {gate["name"] for gate in gates if isinstance(gate, dict) and "name" in gate}
    errors += _validate_exemptions(data.get("exemptions", []), gates, gate_names)
    errors += _validate_documents(data.get("documents", []), gate_names)
    return errors


def _validate_gate(gate: dict, where: str, names: list[str], orders: dict) -> list[str]:
    errors: list[str] = []
    unknown = sorted(set(gate) - _GATE_KEYS)
    if unknown:
        errors.append(f"{where}: unknown keys {', '.join(map(str, unknown))}")
    name = gate.get("name")
    if not isinstance(name, str) or not _NAME.match(name):
        errors.append(f"{where}: name must be a lowercase make target name")
        return errors
    if name in names:
        errors.append(f"{where}: name is listed more than once")
    names.append(name)
    if gate.get("make") != name:
        errors.append(f"{where}: make must equal the gate name (the invocation is `make <name>`)")
    if gate.get("argv") != ["make", name]:
        errors.append(f"{where}: argv must be [make, {name}]")
    if gate.get("kind") not in KINDS:
        errors.append(f"{where}: kind must be one of {', '.join(KINDS)}")
    if gate.get("toolchain") not in TOOLCHAINS:
        errors.append(f"{where}: toolchain must be one of {', '.join(TOOLCHAINS)}")
    typical = gate.get("typical_seconds", "missing")
    if typical == "missing" or not (
        typical is None
        or (isinstance(typical, (int, float)) and not isinstance(typical, bool) and typical > 0)
    ):
        errors.append(f"{where}: typical_seconds must be null (unmeasured) or a positive number")
    contexts = gate.get("contexts")
    if not isinstance(contexts, dict) or not contexts:
        errors.append(f"{where}: contexts must be a non-empty mapping")
        return errors
    for context, entry in contexts.items():
        errors += _validate_entry(gate, where, context, entry, name, orders)
    timeout = gate.get("timeout_seconds")
    if "commission" in contexts:
        if not _is_int(timeout) or not 0 < timeout <= COORDINATOR_HARD_MAX_TIMEOUT_SECONDS:
            errors.append(
                f"{where}: a commission gate needs timeout_seconds between 1 and "
                f"{COORDINATOR_HARD_MAX_TIMEOUT_SECONDS}"
            )
    elif timeout is not None:
        errors.append(f"{where}: timeout_seconds is only for a commission gate")
    return errors


def _validate_entry(
    gate: dict, where: str, context: object, entry: object, name: str, orders: dict
) -> list[str]:
    if context not in CONTEXTS:
        return [f"{where}: unknown context {context!r}"]
    here = f"{where}, context {context}"
    if not isinstance(entry, dict):
        return [f"{here}: the entry is not a mapping"]
    errors: list[str] = []
    unknown = sorted(set(entry) - _ENTRY_KEYS)
    if unknown:
        errors.append(f"{here}: unknown keys {', '.join(map(str, unknown))}")
    if entry.get("requirement") not in REQUIREMENTS[context]:
        errors.append(f"{here}: requirement must be one of {', '.join(REQUIREMENTS[context])}")
    kind = gate.get("kind")
    if context in ("commission", "release_state") and kind != "gate":
        errors.append(f"{here}: only an atomic `gate` may be named here, not kind {kind!r}")
    if context in ("commission", "pipeline") and kind == "probe":
        errors.append(f"{here}: a provider probe may never run in the {context} context")
    if context in ORDERED_CONTEXTS:
        order = entry.get("order")
        if not _is_int(order) or order <= 0:
            errors.append(f"{here}: order must be a positive integer")
        elif order in orders[context]:
            errors.append(f"{here}: order {order} is already used by {orders[context][order]}")
        else:
            orders[context][order] = name
    elif "order" in entry:
        errors.append(f"{here}: this context is not ordered")
    if "args" in entry:
        args = entry["args"]
        if context != "pre_push" or not (
            isinstance(args, list) and args and all(isinstance(item, str) for item in args)
        ):
            errors.append(f"{here}: args are a non-empty list of strings, for pre_push only")
    return errors


def _validate_exemptions(exemptions: object, gates: list, gate_names: set) -> list[str]:
    if not isinstance(exemptions, list):
        return ["exemptions must be a list"]
    errors: list[str] = []
    seen: set = set()
    contexts = {
        gate["name"]: gate.get("contexts") or {}
        for gate in gates
        if isinstance(gate, dict) and isinstance(gate.get("name"), str)
    }
    for position, item in enumerate(exemptions):
        where = f"exemptions[{position}]"
        if not isinstance(item, dict):
            errors.append(f"{where} is not a mapping")
            continue
        unknown = sorted(set(item) - _EXEMPTION_KEYS)
        if unknown:
            errors.append(f"{where}: unknown keys {', '.join(map(str, unknown))}")
        for key in ("gate", "context", "aspect", "reason", "owner", "record"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                errors.append(f"{where}: {key} is required (a reason, an owner and a record)")
        key = (item.get("gate"), item.get("context"))
        where = f"exemption {key[0]}/{key[1]}"
        if key in seen:
            errors.append(f"{where}: listed more than once")
        seen.add(key)
        if item.get("gate") not in gate_names:
            errors.append(f"{where}: the gate is not in the manifest")
        elif item.get("context") not in contexts.get(item["gate"], {}):
            errors.append(f"{where}: the gate has no such context entry")
        if item.get("context") not in EXEMPTION_CONTEXTS:
            errors.append(f"{where}: only {', '.join(EXEMPTION_CONTEXTS)} can be compared today")
        if item.get("aspect") not in EXEMPTION_ASPECTS:
            errors.append(f"{where}: aspect must be one of {', '.join(EXEMPTION_ASPECTS)}")
        has_step = isinstance(item.get("step"), str) and item["step"].strip()
        if item.get("aspect") == "invocation" and not has_step:
            errors.append(f"{where}: an invocation exemption names the workflow step")
        if item.get("aspect") == "presence" and "step" in item:
            errors.append(f"{where}: a presence exemption names no step")
    return errors


def _validate_documents(documents: object, gate_names: set) -> list[str]:
    if not isinstance(documents, list):
        return ["documents must be a list"]
    errors: list[str] = []
    for position, item in enumerate(documents):
        where = f"documents[{position}]"
        if not isinstance(item, dict):
            errors.append(f"{where} is not a mapping")
            continue
        unknown = sorted(set(item) - _DOCUMENT_KEYS)
        if unknown:
            errors.append(f"{where}: unknown keys {', '.join(map(str, unknown))}")
        for key in ("path", "begin", "end"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                errors.append(f"{where}: {key} is required")
        if item.get("context") not in CONTEXTS:
            errors.append(f"{where}: context must be one of {', '.join(CONTEXTS)}")
        projector = item.get("projector")
        if "projector" in item and projector not in _PROJECTORS:
            errors.append(f"{where}: projector must be one of {', '.join(_PROJECTORS)}")
        if projector is not None and item.get("context") != "commission":
            errors.append(f"{where}: the evidence-flags projector prints the commission context")
        for key in ("documentation", "ordered"):
            if key == "ordered" and projector is not None and key not in item:
                continue  # a span that points at the projector enumerates nothing to order
            if not isinstance(item.get(key), bool):
                errors.append(f"{where}: {key} must be true or false")
        aliases = item.get("aliases", {})
        if not isinstance(aliases, dict) or any(
            not isinstance(alias, str) or target not in gate_names
            for alias, target in aliases.items()
        ):
            errors.append(f"{where}: aliases map a document's name to a manifest gate")
    return errors


# ------------------------------------------------------------------------ projection


def select(
    manifest: dict, context: str, *, documentation: bool = False, kinds: tuple | None = None
) -> list[dict]:
    """The gates of a context in its own order (manifest order where it has none)."""

    members = []
    for index, gate in enumerate(manifest["gates"]):
        entry = gate["contexts"].get(context)
        if entry is None:
            continue
        if entry["requirement"] == "when_documentation" and not documentation:
            continue
        if kinds is not None and gate["kind"] not in kinds:
            continue
        members.append((entry.get("order", 0), index, gate))
    return [gate for _, _, gate in sorted(members, key=lambda member: member[:2])]


def names(manifest: dict, context: str, *, documentation: bool = False) -> list[str]:
    return [gate["name"] for gate in select(manifest, context, documentation=documentation)]


def argv_of(gate: dict, context: str) -> list[str]:
    """The command line of a gate in a context (the preflight line carries its arguments)."""

    return list(gate["argv"]) + list(gate["contexts"][context].get("args", []))


def evidence_flags(manifest: dict, *, documentation: bool = False) -> str:
    """The ``wfc plan`` evidence flags of the commission context, one gate per line."""

    lines = []
    for gate in select(manifest, "commission", documentation=documentation):
        tokens = ["--evidence-command", gate["name"]]
        for token in gate["argv"]:
            tokens += ["--evidence-argv", token]
        tokens += ["--evidence-timeout", str(gate["timeout_seconds"])]
        lines.append(shlex.join(tokens))
    return " \\\n".join(lines) + "\n"


# ----------------------------------------------------------------------------- places


def parse_makefile(text: str) -> dict[str, dict[str, list]]:
    """Rules of a Makefile as ``{target: {"prerequisites": [...], "recipe": [...]}}``.

    Only what the comparison needs: explicit rules, their prerequisites and
    their recipe lines, with backslash continuations joined. Variable
    assignments and special targets are skipped.
    """

    rules: dict[str, dict[str, list]] = {}
    current: list[str] = []
    for raw in text.replace("\\\n", " ").split("\n"):
        if raw.startswith("\t"):
            for target in current:
                rules[target]["recipe"].append(" ".join(raw.split()))
            continue
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"^([^\s:=$][^:=$]*?)\s*:(?!=)\s*([^|]*)", line)
        if match is None:
            current = []
            continue
        targets = [target for target in match.group(1).split() if not target.startswith(".")]
        for target in targets:
            rule = rules.setdefault(target, {"prerequisites": [], "recipe": []})
            rule["prerequisites"] += match.group(2).split()
        current = targets
    return rules


def _closure(rules: dict, target: str) -> list[str]:
    seen: list[str] = []
    pending = list(rules.get(target, {}).get("prerequisites", []))
    while pending:
        item = pending.pop(0)
        if item not in seen:
            seen.append(item)
            pending += rules.get(item, {}).get("prerequisites", [])
    return seen


def _preflight_lines(rules: dict) -> tuple[list[tuple[str, ...]], list[str]]:
    lines, problems = [], []
    for recipe in rules.get(PREFLIGHT_TARGET, {}).get("recipe", []):
        tokens = recipe.lstrip("@-+").split()
        if len(tokens) < 2 or tokens[0] != "$(MAKE)":
            problems.append(f"makefile.preflight_line: not a `$(MAKE) <target>` line: {recipe}")
        else:
            lines.append(tuple(tokens[1:]))
    return lines, problems


def check_makefile(manifest: dict, text: str) -> list[str]:
    rules = parse_makefile(text)
    problems = []
    for gate in manifest["gates"]:
        if gate["name"] not in rules:
            problems.append(f"makefile.target_missing: no Makefile rule for gate {gate['name']}")
    actual, line_problems = _preflight_lines(rules)
    problems += line_problems
    if PREFLIGHT_TARGET not in rules:
        problems.append(f"makefile.preflight_missing: no {PREFLIGHT_TARGET} rule")
    expected = [
        (gate["name"], *gate["contexts"]["pre_push"].get("args", []))
        for gate in select(manifest, "pre_push")
    ]
    if PREFLIGHT_TARGET in rules and actual != expected:
        problems.append(
            "makefile.preflight_mismatch: release-preflight runs "
            f"{[' '.join(line) for line in actual]} but the manifest's pre_push context is "
            f"{[' '.join(line) for line in expected]}"
        )
    gate_names = {gate["name"] for gate in manifest["gates"]}
    for gate in select(manifest, "commission", documentation=True):
        prerequisites = [
            item
            for item in rules.get(gate["name"], {}).get("prerequisites", [])
            if item in gate_names
        ]
        if prerequisites:
            problems.append(
                f"makefile.aggregate: commission gate {gate['name']} has the gate(s) "
                f"{', '.join(prerequisites)} as prerequisites, so declaring both runs one twice"
            )
    ruby = {gate["name"] for gate in manifest["gates"] if gate["toolchain"] == "ruby"}
    if AGGREGATE_TARGET not in rules:
        problems.append(f"makefile.check_missing: no {AGGREGATE_TARGET} rule")
    reached = sorted(ruby & set(_closure(rules, AGGREGATE_TARGET)))
    if reached:
        problems.append(
            f"makefile.check_needs_ruby: `make {AGGREGATE_TARGET}` needs the Ruby gate(s) "
            f"{', '.join(reached)}"
        )
    return problems


def check_workflow(manifest: dict, text: str) -> list[str]:
    try:
        import yaml

        workflow = yaml.safe_load(text)
        steps = workflow["jobs"][PIPELINE_JOB]["steps"]
        if not isinstance(steps, list):
            raise TypeError("steps is not a list")
    except Exception as exc:  # any malformed workflow is one named problem
        return [f"workflow.unreadable: no readable {PIPELINE_JOB} job steps: {exc}"]
    step_names = {step.get("name") for step in steps if isinstance(step, dict)}
    runs: dict[str, list[dict]] = {}
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("run"), str):
            continue
        for target in re.findall(r"^\s*make\s+([A-Za-z][A-Za-z0-9_-]*)", step["run"], re.M):
            runs.setdefault(target, []).append(step)
    exemptions = {(item["gate"], item["context"]): item for item in manifest.get("exemptions", [])}
    problems = []
    pipeline = {gate["name"]: gate for gate in select(manifest, "pipeline")}
    for target in sorted(set(runs) - set(pipeline)):
        problems.append(f"workflow.unknown_gate: step runs `make {target}`, not a pipeline gate")
    for name, gate in pipeline.items():
        requirement = gate["contexts"]["pipeline"]["requirement"]
        exemption = exemptions.get((name, "pipeline"))
        steps_for = runs.get(name, [])
        if exemption is not None:
            if steps_for:
                problems.append(
                    f"exemption.stale: {name}/pipeline is exempt ({exemption['aspect']}) but the "
                    f"workflow runs `make {name}`; delete the exemption"
                )
            if exemption["aspect"] == "invocation" and exemption["step"] not in step_names:
                problems.append(
                    f"exemption.stale: {name}/pipeline names the step {exemption['step']!r}, "
                    "which the workflow no longer has"
                )
            continue
        if not steps_for:
            problems.append(f"workflow.step_missing: no step runs `make {name}` and none is exempt")
            continue
        conditions = [str(step.get("if", "")) for step in steps_for]
        tagged = [condition for condition in conditions if "refs/tags/" in condition]
        if requirement == "tag_only" and len(tagged) != len(conditions):
            problems.append(f"workflow.tag_condition: the `make {name}` step is not tag-only")
        if requirement == "required" and tagged:
            problems.append(f"workflow.tag_condition: the `make {name}` step is tag-only")
    return problems


def required_gates(path: Path | None = None) -> tuple[str, ...]:
    """The gate names a recorded preflight ledger must carry: the ``release_state`` context.

    ``scripts/wfc_release_state.py`` derives its ``REQUIRED_GATES`` from this
    function. It fails closed: an unreadable or invalid manifest raises
    ``ManifestError``, and so does a manifest whose ``release_state`` context
    names no gate, because an empty tuple would accept any ledger.
    """

    manifest = load_manifest(REPOSITORY_ROOT / MANIFEST if path is None else Path(path))
    required = tuple(names(manifest, "release_state"))
    if not required:
        raise ManifestError(
            ["the release_state context names no gate; an empty list would accept any ledger"]
        )
    return required


def required_gates_value(text: str) -> ast.expr | None:
    """The expression a script assigns to ``REQUIRED_GATES``, read without executing it."""

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "REQUIRED_GATES" for t in node.targets
        ):
            return node.value
    return None


def check_release_state(manifest: dict, text: str) -> list[str]:
    """``REQUIRED_GATES`` must be derived from the manifest, never typed beside it.

    The value follows the manifest by construction (``required_gates``), so what
    is checked here is the derivation: the script assigns an expression that
    contains no gate name of its own, and the ``release_state`` context names at
    least one gate. The derived value itself is compared by the test.
    """

    value = required_gates_value(text)
    if value is None:
        return ["release_state.unreadable: no REQUIRED_GATES assignment in the script"]
    problems = []
    if any(isinstance(n, ast.Constant) and isinstance(n.value, str) for n in ast.walk(value)):
        problems.append(
            "release_state.pinned: REQUIRED_GATES carries a gate list of its own; derive it "
            "from the manifest's release_state context (wfc_gates.required_gates)"
        )
    if not names(manifest, "release_state"):
        problems.append("release_state.empty: the manifest's release_state context names no gate")
    return problems


# A backtick opens a bare name only when it is not the start of a ``make <name>`` call:
# otherwise `` `make lint` `` would read as the word "make" and hide the gate.
_GATE_TOKEN = re.compile(r"(?:--evidence-command\s+|\bmake\s+|`(?!make\s))([A-Za-z][A-Za-z0-9-]*)")


def document_gates(span: str, known: set, aliases: dict) -> list[str]:
    """Gate names a prose span enumerates, in order, each once, aliases resolved."""

    found: list[str] = []
    for token in _GATE_TOKEN.findall(span):
        name = aliases.get(token, token)
        if (token in aliases or name in known) and name not in found:
            found.append(name)
    return found


def check_document(manifest: dict, document: dict, text: str) -> list[str]:
    where = f"{document['path']} ({document['context']})"
    flat = " ".join(text.split())
    begin = " ".join(document["begin"].split())
    end = " ".join(document["end"].split())
    start = flat.find(begin)
    stop = flat.find(end, start + len(begin)) if start >= 0 else -1
    if start < 0 or stop < 0:
        return [f"document.span_missing: {where}: cannot find the text from {begin!r} to {end!r}"]
    known = {gate["name"] for gate in manifest["gates"]}
    actual = document_gates(flat[start:stop], known, document.get("aliases", {}))
    if "projector" in document:
        return check_projector_span(document, flat[start:stop], actual, where)
    expected = [
        gate["name"]
        for gate in select(
            manifest, document["context"], documentation=document["documentation"], kinds=("gate",)
        )
    ]
    same = actual == expected if document["ordered"] else set(actual) == set(expected)
    if same:
        return []
    return [
        f"document.mismatch: {where} enumerates {actual} but the manifest's "
        f"{document['context']} context is {expected}"
    ]


def projector_call(document: dict) -> str:
    """The exact call a span that points at the projector has to show."""

    call = f"{PROJECTOR_SCRIPT} {document['projector']}"
    return f"{call} --documentation" if document["documentation"] else call


def check_projector_span(
    document: dict, span: str, enumerated: list[str], where: str
) -> list[str]:
    """A span that shows the projector call and enumerates no gate by hand."""

    problems = []
    call = projector_call(document)
    if call not in span:
        problems.append(f"document.projector_missing: {where} does not show the call {call!r}")
    if enumerated:
        problems.append(
            f"document.enumerated: {where} enumerates {enumerated} by hand; the manifest's "
            f"{document['context']} context is printed by the projector call instead"
        )
    return problems


def _read(root: Path, relative: Path, code: str, problems: list[str]) -> str | None:
    try:
        return (root / relative).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        problems.append(f"{code}: cannot read {relative}: {exc}")
        return None


def check(root: Path) -> list[str]:
    """Every disagreement between the manifest and the places that restate it."""

    root = Path(root)
    try:
        manifest = load_manifest(root / MANIFEST)
    except ManifestError as exc:
        return [f"manifest.invalid: {problem}" for problem in exc.problems]
    problems: list[str] = []
    makefile = _read(root, MAKEFILE, "makefile.unreadable", problems)
    if makefile is not None:
        problems += check_makefile(manifest, makefile)
    workflow = _read(root, WORKFLOW, "workflow.unreadable", problems)
    if workflow is not None:
        problems += check_workflow(manifest, workflow)
    release_state = _read(root, RELEASE_STATE, "release_state.unreadable", problems)
    if release_state is not None:
        problems += check_release_state(manifest, release_state)
    for document in manifest.get("documents", []):
        text = _read(root, Path(document["path"]), "document.unreadable", problems)
        if text is not None:
            problems += check_document(manifest, document, text)
    for item in manifest.get("exemptions", []):
        if not (root / RECORD_DIRECTORY / item["record"]).is_file():
            problems.append(
                f"exemption.record_missing: {item['gate']}/{item['context']} names the record "
                f"{item['record']}, which is not under {RECORD_DIRECTORY}"
            )
    return problems


# ------------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("names", "argv"):
        sub = commands.add_parser(command)
        sub.add_argument("--context", required=True, choices=CONTEXTS)
        sub.add_argument("--documentation", action="store_true")
    flags = commands.add_parser("evidence-flags")
    flags.add_argument("--documentation", action="store_true")
    checker = commands.add_parser("check")
    checker.add_argument("--root", type=Path, default=REPOSITORY_ROOT)
    arguments = parser.parse_args(argv)

    if arguments.command == "check":
        problems = check(arguments.root)
        if problems:
            print("wfc_gates: FAIL: the gate manifest disagrees with its places:", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            return 1
        print("wfc_gates: the manifest agrees with the Makefile, the workflow and the documents")
        return 0

    try:
        manifest = load_manifest(REPOSITORY_ROOT / MANIFEST)
    except ManifestError as exc:
        for problem in exc.problems:
            print(f"wfc_gates: FAIL: {problem}", file=sys.stderr)
        return 1
    if arguments.command == "evidence-flags":
        sys.stdout.write(evidence_flags(manifest, documentation=arguments.documentation))
    elif arguments.command == "names":
        for name in names(manifest, arguments.context, documentation=arguments.documentation):
            print(name)
    else:
        for gate in select(manifest, arguments.context, documentation=arguments.documentation):
            print(shlex.join(argv_of(gate, arguments.context)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
