"""QW5 S1 and S2: the execution expectation core and the writer.

The design is ``docs/warm_storage/post-beta-planning/quick-wins-implementation-
planning/qw5-handover-design/``. S1 is a pure, filesystem-free core
(``frontdoor/execution_expectation.py``): the name derivation, the artifact's
bytes, a closed-schema parser and the comparison. S2 is ``wfc request``
writing the artifact beside the request. Nothing here launches anything: the
discovery and refusal at ``wfc run`` is S3 and is tested in
``test_execution_expectation_launch.py``.

Acceptance criteria A1 to A7 of ``implementation-slices.adoc`` are named at
their tests.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

import workflow_coordinator.frontdoor.execution_expectation as core
from workflow_coordinator.api_access import API_KEY_FILE_VARIABLE
from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.frontdoor import emit_request
from workflow_coordinator.frontdoor.cli import main
from workflow_coordinator.frontdoor.config import (
    consumer_config_from_yaml,
    execution_defaults_from_flags,
    execution_overrides_from_flags,
    resolve_execution,
)

PHASES = ("broad_review", "correct", "focused_review", "implement")
CONFIG = """\
schema_version: 2
repository_name: fixture
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 4
default_execution: {adapter: claude_cli, model: claude-sonnet-5, reasoning: medium}
"""
REQUEST = SimpleNamespace(commission_id="qw5-core", work_item_id="WI-QW5-CORE")
ACCEPTED_FLAGS = (
    "broad_review.model=claude-opus-5-5",
    "broad_review.access=api_key",
    "broad_review.max_budget_usd=0.30",
)


def _envelope(*, overrides=(), defaults=(), config: str = CONFIG, phases=PHASES):
    return resolve_execution(
        consumer_config_from_yaml(config), execution_overrides_from_flags(list(overrides)), phases,
        defaults=execution_defaults_from_flags(list(defaults)),
    )


def _accepted(*, overrides=ACCEPTED_FLAGS, **kwargs) -> core.ExecutionExpectation:
    envelope = _envelope(overrides=overrides, **kwargs)
    return core.expectation_from_yaml(core.expectation_text(REQUEST, envelope))


# -- A1: the one name derivation ------------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("request.yaml", "request.execution.yaml"),
    ("request.yml", "request.execution.yaml"),
    ("request", "request.execution.yaml"),
    ("q1a.request.yaml", "q1a.request.execution.yaml"),
    ("request.YAML", "request.YAML.execution.yaml"),
    ("request.json", "request.json.execution.yaml"),
    ("request.execution.yaml", "request.execution.execution.yaml"),
])
def test_a1_expectation_path_for_maps_the_request_name(name: str, expected: str):
    request = Path("/scratch/package") / name
    assert core.expectation_path_for(request) == Path("/scratch/package") / expected


def test_a1_the_derivation_is_pure_and_stays_in_the_request_directory(tmp_path: Path):
    request = tmp_path / "sub" / "request.yaml"
    derived = core.expectation_path_for(request)
    assert derived.parent == request.parent
    assert not request.parent.exists() and not derived.exists()


# -- A2: the artifact's bytes ----------------------------------------------

def test_a2_expectation_text_states_the_five_fields_the_layers_and_the_identity():
    envelope = _envelope(overrides=ACCEPTED_FLAGS)
    document = core.expectation_from_yaml(core.expectation_text(REQUEST, envelope))
    assert (document.commission_id, document.work_item_id) == ("qw5-core", "WI-QW5-CORE")
    assert document.envelope_digest == f"sha256:{envelope.digest}"
    assert set(document.phase_bindings) == set(PHASES)
    assert document.phase_bindings["broad_review"] == {
        "adapter": "claude_cli", "model": "claude-opus-5-5", "reasoning": "medium",
        "access": "api_key", "max_budget_usd": "0.30",
    }
    assert document.decided_by["broad_review"] == {
        "adapter": "config:default_execution", "model": "cli:--execution-override",
        "reasoning": "config:default_execution", "access": "cli:--execution-override",
        "max_budget_usd": "cli:--execution-override",
    }
    # a subscription phase carries no cap, and access unnamed by every layer
    # says so: it is the WFC default, never "unknown"
    assert document.phase_bindings["implement"] == {
        "adapter": "claude_cli", "model": "claude-sonnet-5", "reasoning": "medium", "access": "subscription",
    }
    assert document.decided_by["implement"]["access"] == "wfc:default"


def test_a2_the_text_is_deterministic_with_sorted_keys():
    first = core.expectation_text(REQUEST, _envelope(overrides=ACCEPTED_FLAGS))
    second = core.expectation_text(REQUEST, _envelope(overrides=reversed(ACCEPTED_FLAGS)))
    assert first == second
    body = [line for line in first.splitlines() if not line.startswith("#")]
    top_level = [line.split(":")[0] for line in body if line and not line.startswith(" ")]
    assert top_level == sorted(top_level)
    assert first.endswith("\n")


def test_a2_the_text_is_byte_identical_across_processes():
    program = (
        "import sys\n"
        "from types import SimpleNamespace\n"
        "from workflow_coordinator.frontdoor import execution_expectation as core\n"
        "from workflow_coordinator.frontdoor.config import "
        "consumer_config_from_yaml, execution_overrides_from_flags, resolve_execution\n"
        "config = consumer_config_from_yaml(sys.argv[1])\n"
        "envelope = resolve_execution(config, execution_overrides_from_flags(sys.argv[3:]), sys.argv[2].split(','))\n"
        "sys.stdout.write(core.expectation_text("
        "SimpleNamespace(commission_id='qw5-core', work_item_id='WI-QW5-CORE'), envelope))\n"
    )
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "PYTHONDONTWRITEBYTECODE": "1"}
    outputs = []
    for seed in ("1", "2"):
        completed = subprocess.run(
            [sys.executable, "-B", "-c", program, CONFIG, ",".join(PHASES), *ACCEPTED_FLAGS],
            env={**environment, "PYTHONHASHSEED": seed}, capture_output=True, text=True, check=True,
        )
        outputs.append(completed.stdout)
    assert outputs[0] == outputs[1]
    assert outputs[0] == core.expectation_text(REQUEST, _envelope(overrides=ACCEPTED_FLAGS))


def test_a2_the_text_carries_no_timestamp_no_absolute_path_and_no_credential(tmp_path: Path):
    text = core.expectation_text(REQUEST, _envelope(overrides=ACCEPTED_FLAGS))
    assert not re.search(r"\d{4}-\d{2}-\d{2}|\d{2}:\d{2}:\d{2}", text)
    assert "/" not in text.replace("sha256:", "")
    assert str(tmp_path) not in text and str(Path.home()) not in text
    assert API_KEY_FILE_VARIABLE not in text
    assert "sk-ant" not in text and "key_file" not in text


# -- A3: the closed schema --------------------------------------------------

def _valid_document() -> dict:
    return yaml.safe_load(core.expectation_text(REQUEST, _envelope(overrides=ACCEPTED_FLAGS)))


def _refused(document, *, containing: str) -> None:
    text = document if isinstance(document, str) else yaml.safe_dump(document)
    with pytest.raises(CommissionError) as raised:
        core.expectation_from_yaml(text)
    assert containing in str(raised.value)


def test_a3_the_valid_document_round_trips():
    document = _valid_document()
    parsed = core.expectation_from_yaml(yaml.safe_dump(document))
    assert parsed.phase_bindings == document["phase_bindings"]
    assert parsed.decided_by == document["decided_by"]


def test_a3_an_unexpected_top_level_key_is_refused_by_name():
    document = _valid_document()
    document["model"] = "claude-opus-5-5"
    _refused(document, containing="forbidden field(s): model")


@pytest.mark.parametrize("version", [2, 0, "1", True, 1.5, None])
def test_a3_an_unknown_schema_version_is_refused_by_name(version):
    document = _valid_document()
    document["schema_version"] = version
    _refused(document, containing="schema_version")


def test_a3_an_unknown_schema_version_is_named_before_the_keys_of_a_future_schema():
    _refused({"schema_version": 2, "something_new": 1}, containing="schema_version 2 is not supported")


@pytest.mark.parametrize("bindings", [[], "implement", 3, None, {}])
def test_a3_a_non_mapping_or_empty_phase_bindings_is_refused_by_name(bindings):
    document = _valid_document()
    document["phase_bindings"] = bindings
    _refused(document, containing="phase_bindings")


def test_a3_a_phase_binding_that_is_not_a_mapping_is_refused_by_name():
    document = _valid_document()
    document["phase_bindings"]["implement"] = "claude-sonnet-5"
    _refused(document, containing="phase_bindings.implement must be a mapping")


def test_a3_an_unknown_field_inside_a_binding_is_refused_by_name():
    document = _valid_document()
    document["phase_bindings"]["implement"]["boundary"] = "direct"
    _refused(document, containing="phase_bindings.implement contains forbidden field(s): boundary")


def test_a3_a_binding_missing_a_required_field_is_refused_by_name():
    document = _valid_document()
    del document["phase_bindings"]["implement"]["reasoning"]
    _refused(document, containing="phase_bindings.implement is missing required field(s): reasoning")


def test_a3_a_binding_value_must_be_a_non_empty_string():
    document = _valid_document()
    document["phase_bindings"]["broad_review"]["max_budget_usd"] = 0.3
    _refused(document, containing="phase_bindings.broad_review.max_budget_usd must be a non-empty string")


def test_a3_decided_by_must_describe_exactly_the_phases_and_fields_of_the_bindings():
    document = _valid_document()
    del document["decided_by"]["implement"]
    _refused(document, containing="decided_by must name exactly the phases of phase_bindings: implement")
    document = _valid_document()
    document["decided_by"]["implement"]["max_budget_usd"] = "cli:--execution-override"
    _refused(document, containing="decided_by.implement contains forbidden field(s): max_budget_usd")


def test_a3_a_malformed_digest_and_a_duplicate_key_are_refused():
    document = _valid_document()
    document["envelope_digest"] = "sha256:abc"
    _refused(document, containing="envelope_digest")
    _refused("schema_version: 1\nschema_version: 1\n", containing="duplicate key")
    _refused("- not\n- a mapping\n", containing="must be a mapping")


# -- A4: the comparison -----------------------------------------------------

def test_a4_equal_bindings_are_no_difference():
    assert core.compare(_accepted(), _envelope(overrides=ACCEPTED_FLAGS)) == ()


def test_a4_a_forgotten_override_is_reported_field_by_field_with_both_layers():
    expected = _accepted()
    differences = core.compare(expected, _envelope())
    assert [(d.phase, d.field) for d in differences] == [
        ("broad_review", "model"), ("broad_review", "access"), ("broad_review", "max_budget_usd"),
    ]
    model, access, cap = differences
    assert (model.accepted, model.resolved) == ("claude-opus-5-5", "claude-sonnet-5")
    assert (model.accepted_by, model.resolved_by) == ("cli:--execution-override", "config:default_execution")
    assert (access.accepted, access.resolved) == ("api_key", "subscription")
    assert (access.accepted_by, access.resolved_by) == ("cli:--execution-override", "wfc:default")
    assert (cap.accepted, cap.resolved) == ("0.30", None)
    assert (cap.accepted_by, cap.resolved_by) == ("cli:--execution-override", None)
    assert [d.key for d in differences] == [
        "broad_review.model", "broad_review.access", "broad_review.max_budget_usd",
    ]


def test_a4_a_committed_cap_restored_is_a_difference_of_the_cap_alone():
    expected = _accepted(overrides=("broad_review.access=api_key", "broad_review.max_budget_usd=0.30"))
    config = CONFIG + "phase_execution:\n  broad_review: {access: api_key, max_budget_usd: '5.00'}\n"
    differences = core.compare(expected, _envelope(config=config))
    assert [(d.field, d.accepted, d.resolved) for d in differences] == [("max_budget_usd", "0.30", "5.00")]
    assert differences[0].resolved_by == "config:phase_execution"


def test_a4_only_the_deciding_layer_differing_is_no_difference():
    """A value that stops coming from the command line because the operator
    committed it is a convergence, not a drift."""

    expected = _accepted()
    config = CONFIG + (
        "phase_execution:\n  broad_review: {model: claude-opus-5-5, access: api_key, max_budget_usd: '0.30'}\n"
    )
    converged = _envelope(config=config)
    assert converged.sources["broad_review"]["model"] == "config:phase_execution"
    assert expected.decided_by["broad_review"]["model"] == "cli:--execution-override"
    assert core.compare(expected, converged) == ()


def test_a4_a_phase_present_on_one_side_only_is_one_difference_of_its_own():
    expected = _accepted()
    fewer = core.compare(expected, _envelope(overrides=ACCEPTED_FLAGS, phases=("broad_review", "implement")))
    assert [(d.phase, d.field) for d in fewer] == [("correct", None), ("focused_review", None)]
    assert all(d.resolved is None and "adapter=claude_cli" in d.accepted for d in fewer)
    assert fewer[0].key == "correct"

    smaller = _accepted(phases=("broad_review", "implement"))
    more = core.compare(smaller, _envelope(overrides=ACCEPTED_FLAGS))
    assert [(d.phase, d.field) for d in more] == [("correct", None), ("focused_review", None)]
    assert all(d.accepted is None and "access=subscription" in d.resolved for d in more)


def test_a4_the_differences_are_ordered_by_phase_then_field():
    expected = _accepted(overrides=())
    differences = core.compare(expected, _envelope(
        overrides=("implement.reasoning=high", "broad_review.reasoning=low", "broad_review.model=other"),
    ))
    assert [(d.phase, d.field) for d in differences] == [
        ("broad_review", "model"), ("broad_review", "reasoning"), ("implement", "reasoning"),
    ]


def test_a4_the_envelope_digest_is_not_a_gate():
    """A config change elsewhere (here the boundary) moves the digest without
    moving a binding and must not refuse a launch."""

    expected = _accepted()
    other = _envelope(overrides=ACCEPTED_FLAGS, config=CONFIG + "boundary: bubblewrap\n")
    assert f"sha256:{other.digest}" != expected.envelope_digest
    assert core.compare(expected, other) == ()


# -- compare, never consume --------------------------------------------------

_CORE_SOURCE = Path(core.__file__).read_text(encoding="utf-8")


def test_the_core_never_resolves_and_never_touches_the_filesystem():
    """The artifact is comparison data only: nothing in the core resolves an
    envelope, reads or writes a file or starts a process."""

    tree = ast.parse(_CORE_SOURCE)
    imported = {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) for alias in node.names
    } | {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert "resolve_execution" not in imported
    assert not imported & {"subprocess", "os", "shutil", "tempfile", "socket", "time", "datetime"}
    called = {
        node.func.attr for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    } | {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not called & {
        "open", "read_text", "write_text", "read_bytes", "write_bytes", "exists", "is_file", "mkdir",
        "resolve", "stat", "iterdir", "unlink", "replace", "rename",
    }


def test_the_comparison_leaves_the_resolved_envelope_untouched():
    envelope = _envelope()
    before = (envelope.text, envelope.digest, dict(envelope.sources))
    core.compare(_accepted(), envelope)
    assert (envelope.text, envelope.digest, dict(envelope.sources)) == before


def test_the_vocabulary_says_accepted_difference_never_authorized():
    """Accepting a difference replaces no authorization: it is an operator
    statement. The core therefore never speaks of an authorized binding."""

    assert "authorized" not in _CORE_SOURCE.lower()
    names = {name.lower() for name in dir(core) if not name.startswith("__")}
    assert not [name for name in names if "authoriz" in name]


def test_the_absent_expectation_has_exactly_one_statement():
    assert core.NO_EXPECTATION_STATEMENT == (
        "no execution expectation found: the launched bindings are not protected against drift"
    )
    assert "\n" not in core.NO_EXPECTATION_STATEMENT
    assert _CORE_SOURCE.count("not protected against drift") == 1


# -- S2: wfc request writes the pair ----------------------------------------

def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True
    ).stdout.strip()


def _run(args: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repo = tmp_path / "consumer-repo"
    repo.mkdir()
    subprocess.run(("git", "init", "-q", str(repo)), check=True)
    git(repo, "config", "user.email", "consumer@example.invalid")
    git(repo, "config", "user.name", "Consumer test")
    (repo / "GUIDANCE.md").write_text("Keep changes small and reviewed.\n", encoding="utf-8")
    (repo / "checks").mkdir()
    check = repo / "checks/check.sh"
    check.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    check.chmod(0o755)
    (repo / "src").mkdir()
    (repo / "src/app.txt").write_text("hello\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: seed disposable non-Python consumer repository")
    code, _out, err = _run(["init", "--repository", str(repo), "--scope-ceiling", "src", "--boundary", "direct"])
    assert code == 0, err
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "chore: commit Consumer Config")
    return repo


_TASK_TEXT = """# Bounded expectation emission task

Emit a Consumer Request and the execution expectation beside it.

## Acceptance

The pair is written under the identical refusals.

## Withheld authority

No project command, provider call, Commission write or Git mutation.

## Default escalation

Stop if a required input is missing or unclear.
"""


def _request_args(repository: Path, tmp_path: Path, output: Path, *extra: str) -> list[str]:
    task_path = tmp_path / "task.md"
    task_path.write_text(_TASK_TEXT, encoding="utf-8")
    return [
        "request", str(task_path), "--repository", str(repository), "--scope", "src",
        "--commission-id", "qw5-s2", "--work-item-id", "WI-QW5-S2",
        "--authority-source", "Maintainer authorizes this bounded preview only.",
        "--program", "simple@v1", "--persona", "worker=Bounded worker persona.",
        "--evidence-argv", "sh", "--evidence-argv", "checks/check.sh",
        "--guidance-path", "GUIDANCE.md",
        "--execution-default", "adapter=codex_cli", "--execution-default", "model=model-a",
        "--execution-default", "reasoning=medium",
        "--output", str(output), *extra,
    ]


def test_a5_the_request_and_its_expectation_are_written_as_a_pair(repository: Path, tmp_path: Path):
    output = tmp_path / "scratch" / "request.yaml"
    code, out, err = _run(_request_args(repository, tmp_path, output))
    assert code == 0, err
    sibling = core.expectation_path_for(output)
    assert sibling == tmp_path / "scratch" / "request.execution.yaml"
    assert sorted(path.name for path in output.parent.iterdir()) == ["request.execution.yaml", "request.yaml"]

    written = core.expectation_from_yaml(sibling.read_text(encoding="utf-8"))
    assert (written.commission_id, written.work_item_id) == ("qw5-s2", "WI-QW5-S2")
    assert written.phase_bindings == {"implement": {
        "adapter": "codex_cli", "model": "model-a", "reasoning": "medium", "access": "subscription",
    }}
    assert written.decided_by["implement"]["model"] == "cli:--execution-default"
    # the seam: the digest the command printed is the digest it wrote
    printed = [line for line in out.splitlines() if line.startswith("execution envelope digest:")]
    assert printed == [f"execution envelope digest: {written.envelope_digest}"]
    # and what the request would resolve to compares equal
    config = consumer_config_from_yaml(
        (repository / ".wfc" / "config.yaml").read_text(encoding="utf-8"))
    resolved = resolve_execution(
        config, {}, ("implement",),
        defaults=execution_defaults_from_flags(["adapter=codex_cli", "model=model-a", "reasoning=medium"]),
    )
    assert core.compare(written, resolved) == ()
    assert f"sha256:{resolved.digest}" == written.envelope_digest


def test_a5_the_written_request_bytes_do_not_change_by_the_expectation(repository: Path, tmp_path: Path):
    from workflow_coordinator.frontdoor.plan import add_plan_input_arguments, resolve_plan_inputs

    output = tmp_path / "scratch" / "request.yaml"
    args = _request_args(repository, tmp_path, output)
    assert _run(args)[0] == 0
    parser = argparse.ArgumentParser()
    add_plan_input_arguments(parser)
    inputs = resolve_plan_inputs(parser.parse_args(args[1:args.index("--output")]))
    assert output.read_text(encoding="utf-8") == inputs.request.raw_text
    assert not {"phase_bindings", "decided_by", "envelope_digest"} & set(
        yaml.safe_load(output.read_text(encoding="utf-8")))


def test_a5_the_name_derivation_is_the_one_the_writer_uses(repository: Path, tmp_path: Path):
    for name, sibling in (("one.yml", "one.execution.yaml"), ("two", "two.execution.yaml")):
        output = tmp_path / "scratch" / name
        code, _out, err = _run(_request_args(repository, tmp_path, output))
        assert code == 0, err
        assert (output.parent / sibling).is_file()
        assert core.expectation_path_for(output) == output.parent / sibling


def test_a5_inside_the_worktree_exactly_the_two_untracked_files_appear(repository: Path, tmp_path: Path):
    head = git(repository, "rev-parse", "HEAD")
    output = repository / "request.yaml"
    code, _out, err = _run(_request_args(repository, tmp_path, output, "--allow-inside-repository"))
    assert code == 0, err
    assert git(repository, "rev-parse", "HEAD") == head
    status = git(repository, "status", "--porcelain", "--untracked-files=all").splitlines()
    assert sorted(status) == ["?? request.execution.yaml", "?? request.yaml"]


def test_a6_an_existing_expectation_refuses_before_any_write_and_leaves_both_paths_untouched(
    repository: Path, tmp_path: Path,
):
    output = tmp_path / "scratch" / "request.yaml"
    sibling = core.expectation_path_for(output)
    sibling.parent.mkdir(parents=True)
    sibling.write_text("preexisting\n", encoding="utf-8")

    code, out, err = _run(_request_args(repository, tmp_path, output))
    assert code != 0
    assert out == ""
    assert "refusing to overwrite existing file" in err and str(sibling) in err
    assert not output.exists()
    assert sibling.read_text(encoding="utf-8") == "preexisting\n"


def test_a6_an_existing_request_refuses_and_no_expectation_appears(repository: Path, tmp_path: Path):
    output = tmp_path / "scratch" / "request.yaml"
    output.parent.mkdir(parents=True)
    output.write_text("preexisting\n", encoding="utf-8")

    code, out, err = _run(_request_args(repository, tmp_path, output))
    assert code != 0 and out == ""
    assert "refusing to overwrite existing file" in err
    assert output.read_text(encoding="utf-8") == "preexisting\n"
    assert not core.expectation_path_for(output).exists()


def test_a6_force_rewrites_both_files_together(repository: Path, tmp_path: Path):
    output = tmp_path / "scratch" / "request.yaml"
    sibling = core.expectation_path_for(output)
    sibling.parent.mkdir(parents=True)
    output.write_text("preexisting\n", encoding="utf-8")
    sibling.write_text("preexisting\n", encoding="utf-8")

    code, _out, err = _run(_request_args(repository, tmp_path, output, "--force"))
    assert code == 0, err
    assert output.read_text(encoding="utf-8") != "preexisting\n"
    assert core.expectation_from_yaml(sibling.read_text(encoding="utf-8")).commission_id == "qw5-s2"


def test_a6_both_files_are_refused_inside_the_worktree_without_the_flag(repository: Path, tmp_path: Path):
    output = repository / "request.yaml"
    status_before = git(repository, "status", "--porcelain", "--untracked-files=all")

    code, out, err = _run(_request_args(repository, tmp_path, output))
    assert code != 0 and out == ""
    assert "inside the consumer repository" in err
    assert not output.exists() and not core.expectation_path_for(output).exists()
    assert git(repository, "status", "--porcelain", "--untracked-files=all") == status_before


def test_a6_the_expectation_destination_is_judged_by_the_same_rules_on_its_own():
    """The sibling is the second destination of one resolution step, so a
    refusal of either one is a refusal of the pair."""

    args = SimpleNamespace(output="/nonexistent-qw5/out/request.yaml", force=False, allow_inside_repository=False)
    output, sibling = emit_request.resolve_output_paths(args, repository=Path("/elsewhere"))
    assert (output, sibling) == (
        Path("/nonexistent-qw5/out/request.yaml"), Path("/nonexistent-qw5/out/request.execution.yaml"),
    )
    inside = SimpleNamespace(output="/repo/out/request.yaml", force=False, allow_inside_repository=False)
    with pytest.raises(emit_request.OutputPathError, match="inside the consumer repository"):
        emit_request.resolve_output_paths(inside, repository=Path("/repo"))


def test_a6_a_failed_second_write_degrades_to_the_request_alone_and_says_so(repository: Path, tmp_path: Path):
    output = tmp_path / "scratch" / "request.yaml"
    sibling = core.expectation_path_for(output)
    sibling.mkdir(parents=True)  # --force passes the existence rule; the write itself cannot succeed

    code, out, err = _run(_request_args(repository, tmp_path, output, "--force"))
    assert code == 1 and out == ""
    assert output.is_file()
    assert "execution expectation could not be written" in err
    assert "not protected against execution-binding drift" in err


def test_a7_the_closing_statement_names_both_files_what_each_carries_and_the_comparison(
    repository: Path, tmp_path: Path,
):
    output = tmp_path / "scratch" / "request.yaml"
    code, out, err = _run(_request_args(repository, tmp_path, output))
    assert code == 0, err
    sibling = core.expectation_path_for(output)
    assert f"Consumer Request written to: {output}" in out
    assert f"Execution expectation written to: {sibling}" in out

    statement = out[out.index("NEXT EXPLICIT ACTION:"):]
    # what the request file does not carry (E1, unchanged) ...
    assert "execution envelope previewed above is NOT carried by the written file" in statement
    assert "identically, at `wfc run`" in statement
    # ... and what the sibling does
    assert "`request.execution.yaml` beside it carries the accepted per-phase bindings" in statement
    for name in core.BINDING_FIELDS:
        assert name in statement
    assert "envelope digest" in statement
    assert "compares the bindings it resolves with it and refuses a difference" in statement
    assert "never reads a binding out of it" in statement
    assert "The two files belong together" in statement
    assert out.index("execution envelope digest:") < out.index("NEXT EXPLICIT ACTION:")
