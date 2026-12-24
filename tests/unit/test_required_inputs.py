"""``required_inputs``, one optional Consumer Request key (QW1 element E1 of
docs/warm_storage/post-beta-planning/quick-wins-implementation-planning/
qw1-resource-preflight.adoc, acceptance criteria 1-4 and 7).

Deterministic and offline; no provider, no ``bwrap``. Pinned here:

* the grammar -- at most 16 entries ``{path, phases?, reason?}``, a literal,
  normalized, repository-relative path, every other key refused by name;
* per-phase resolution and the plan-time refusal of a phase that is not an
  executing phase of the program (as ``context_view`` and ``git_read.phases``);
* omit-when-absent -- a Request without the key compiles to the bytes it
  always did, and the key changes nothing but the profile and the Request
  digest (it never creates or widens an authorization);
* the one refusal name, ``required_input_absent``, naming the path and the
  phase, for an absent path, one that is not a regular file or a real
  directory, and one that reaches outside the checkout;
* the judgement shared by ``wfc run``'s pre-launch step and every dispatch
  (``operator.required_inputs_refusal``, and the dispatch frame's own
  re-check before anything is created).
"""
from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from tests.support import phase, profile, route
from tests.unit.test_execution_boundary_dispatch_preflight import (
    _bubblewrap_configuration, _direct_configuration, _git, _repository,
)
from tests.unit.test_frontdoor_init_plan import git, repository  # noqa: F401
from workflow_coordinator.commissioning import CommissionError, compile_commission, compiled_required_inputs
from workflow_coordinator.execution_launcher import view_path_facts
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml, resolve_execution
from workflow_coordinator.frontdoor.request import consumer_request_from_yaml
from workflow_coordinator.model import (
    REQUIRED_INPUT_ABSENT,
    REQUIRED_INPUTS_KEY,
    RepositoryPolicy,
    RequiredInput,
    RequiredInputRefusal,
    WorkflowRole,
    WorkItem,
    check_required_inputs,
    new_run,
)
from workflow_coordinator.operator import OperatorPreflightError, required_inputs_refusal, run_serial_hops
from workflow_coordinator.prompt import load_agent_operating_contract
from workflow_coordinator.serialization import REQUIRED_INPUTS_LIMITS, workflow_profile_from_yaml
from workflow_coordinator.slice4 import register_checkout

pytestmark = pytest.mark.ftr("FTR-WFC-CROSS-REPOSITORY-READ-ACCESS")

ROBUST_PHASES = ("implement", "broad_review", "correct", "focused_review")

CONFIG = """schema_version: 2
repository_name: demo
governance_dir: governance
work_item_scope_ceiling: [src]
max_autonomous_hops: 4
default_execution: {adapter: claude_cli, model: fixture-model, reasoning: high}
"""

SIMPLE = """schema_version: 1
commission_id: qw1e1-fixture
work_item_id: WI-QW1E1-FIXTURE
authority_source: Maintainer authorizes this bounded fixture only.
program: {id: simple, revision: v1}
task:
  title: Bounded fixture task
  body: Do the bounded fixture work.
  acceptance: The fixture compiles.
  withheld_authority: Everything not named here.
  escalation_default: Stop and ask.
scope: [src]
personas: {worker: Bounded worker persona.}
evidence:
  - name: task-check
    argv: [sh, checks/check.sh]
    timeout_seconds: 60
max_autonomous_hops: 1
durable_artifacts: {}
guidance: {path: GUIDANCE.md, source_commit: "COMMIT"}
"""

ROBUST = SIMPLE.replace("id: simple, revision: v1", "id: robust, revision: v1").replace(
    "personas: {worker: Bounded worker persona.}",
    "personas: {worker: Bounded worker persona., independent_reviewer: Bounded reviewer persona.}",
).replace(
    "durable_artifacts: {}",
    "durable_artifacts: {broad_review: [src/broad.adoc], focused_review: [src/focused.adoc]}",
)


def _literal(message: str) -> str:
    return "".join("\\" + character if character in ".^$*+?()[]{}|\\" else character for character in message)


def _text(template: str, required: object = None, *, commit: str = "0" * 40) -> str:
    text = template.replace("COMMIT", commit)
    if required is not None:
        text += yaml.safe_dump({REQUIRED_INPUTS_KEY: required}, sort_keys=False)
    return text


def _request(required: object = None, *, template: str = SIMPLE, commit: str = "0" * 40):
    return consumer_request_from_yaml(_text(template, required, commit=commit))


def _compiled(repository_path: Path, required: object = None, *, template: str = SIMPLE):
    commit = git(repository_path, "rev-parse", "HEAD")
    return compile_commission(
        _request(required, template=template, commit=commit), consumer_config_from_yaml(CONFIG),
        repository=repository_path, target_dir="governance/qw1e1-fixture")


# -- the grammar --------------------------------------------------------------

def test_a_request_without_the_key_requires_nothing():
    assert _request().required_inputs == ()


def test_an_entry_is_parsed_with_its_reason_and_phases():
    entries = _request([
        {"path": "docs/a.adoc", "phases": ["implement", "broad_review"], "reason": "the design record"},
        {"path": "build/wfc/inputs"},
    ]).required_inputs
    assert [entry.declaration.path for entry in entries] == ["docs/a.adoc", "build/wfc/inputs"]
    assert entries[0].declaration.reason == "the design record" and entries[1].declaration.reason is None
    assert entries[0].phases == ("broad_review", "implement") and entries[1].phases is None
    assert entries[1].applies_to("implement") and not entries[0].applies_to("correct")


def test_sixteen_entries_are_admitted_and_seventeen_are_not():
    assert REQUIRED_INPUTS_LIMITS.entries == 16
    sixteen = [{"path": f"docs/{index:02d}.adoc"} for index in range(16)]
    assert len(_request(sixteen).required_inputs) == 16
    with pytest.raises(CommissionError, match="holds more than 16 required inputs"):
        _request([*sixteen, {"path": "docs/16.adoc"}])


REQUEST_REFUSALS = [
    ([], "must be a non-empty list of required inputs"),
    ("docs/a.adoc", "must be a non-empty list of required inputs"),
    ([{"path": "docs/a.adoc", "state": "visible"}], "has unknown fields: state"),
    ([{"phases": ["implement"]}], "is missing fields: path"),
    (["docs/a.adoc"], "must be a mapping"),
    ([{"path": "docs/*.adoc"}], "must be one literal, normalized repository-relative path"),
    ([{"path": "docs/[ab].adoc"}], "must be one literal, normalized repository-relative path"),
    ([{"path": "docs//a.adoc"}], "must be one literal, normalized repository-relative path"),
    ([{"path": "docs/./a.adoc"}], "must be one literal, normalized repository-relative path"),
    ([{"path": "docs/"}], "must be one literal, normalized repository-relative path"),
    ([{"path": "."}], "must be one literal, normalized repository-relative path"),
    ([{"path": ""}], "must be one literal, normalized repository-relative path"),
    ([{"path": 7}], "must be one literal, normalized repository-relative path"),
    ([{"path": ".git/config"}], "no .git component"),
    # A NUL or a lone surrogate would escape ``os.lstat`` / the UTF-8 sort key
    # as an uncaught ValueError instead of this named refusal.
    ([{"path": "docs/a\0b"}], "must be one literal, normalized repository-relative path"),
    ([{"path": "docs/a\ud800b"}], "must be one literal, normalized repository-relative path"),
    ([{"path": "docs/a.adoc", "reason": ""}], "reason must be one non-empty line"),
    ([{"path": "docs/a.adoc", "reason": "two\nlines"}], "reason must be one non-empty line"),
    ([{"path": "docs/a.adoc", "reason": "x" * 201}], "reason must be one non-empty line of at most 200"),
    ([{"path": "docs/a.adoc", "phases": []}], "phases must be a non-empty list"),
    ([{"path": "docs/a.adoc", "phases": ["implement", "implement"]}], "names a phase more than once"),
    ([{"path": "docs/a.adoc", "phases": [" implement"]}], "must be a single-line phase name"),
]


@pytest.mark.parametrize(("value", "message"), REQUEST_REFUSALS)
def test_every_malformed_entry_is_a_named_refusal(value, message):
    with pytest.raises(CommissionError, match=_literal(message)):
        _request(value)


# -- no widening: a path outside the checkout is refused by name ---------------

@pytest.mark.parametrize("path", ["/etc/passwd", "../sibling/file", "docs/../../elsewhere", "/"])
def test_a_path_outside_the_checkout_is_refused_by_name_at_the_request(path):
    with pytest.raises(CommissionError) as excinfo:
        _request([{"path": path}])
    message = str(excinfo.value)
    assert REQUIRED_INPUT_ABSENT in message and "outside the checkout" in message and repr(path) in message


def test_an_unknown_key_cannot_carry_a_grant_the_grammar_has_no_such_key():
    for key in ("writable", "state", "grant", "scope", "root", "readable"):
        with pytest.raises(CommissionError, match=f"unknown fields: {key}"):
            _request([{"path": "docs/a.adoc", key: True}])


# -- per-phase resolution and the plan-time phase refusal --------------------------

def test_an_entry_without_phases_applies_to_every_executing_phase(repository: Path):  # noqa: F811
    compiled = _compiled(repository, [{"path": "docs/b.adoc"}, {"path": "docs/a.adoc", "reason": "first"}],
                         template=ROBUST)
    by_phase = compiled_required_inputs(compiled)
    assert set(by_phase) == set(ROBUST_PHASES)
    for phase_key in ROBUST_PHASES:
        # Sorted by path bytes, whatever the order written.
        assert by_phase[phase_key] == (RequiredInput("docs/a.adoc", "first"), RequiredInput("docs/b.adoc"))


def test_phases_narrow_an_entry_to_the_phases_it_names(repository: Path):  # noqa: F811
    compiled = _compiled(
        repository,
        [{"path": "docs/a.adoc", "phases": ["broad_review"]}, {"path": "docs/b.adoc", "phases": ["implement", "correct"]}],
        template=ROBUST)
    assert compiled_required_inputs(compiled) == {
        "broad_review": (RequiredInput("docs/a.adoc"),),
        "implement": (RequiredInput("docs/b.adoc"),),
        "correct": (RequiredInput("docs/b.adoc"),),
    }
    parsed = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    assert parsed.phases["focused_review"].required_inputs == ()
    data = yaml.safe_load(compiled.texts[compiled.paths["profile"]])
    assert REQUIRED_INPUTS_KEY not in data["phases"]["focused_review"]
    assert data["phases"]["implement"][REQUIRED_INPUTS_KEY] == [{"path": "docs/b.adoc"}]


def test_the_same_path_for_different_phases_is_admitted(repository: Path):  # noqa: F811
    compiled = _compiled(
        repository,
        [{"path": "docs/a.adoc", "phases": ["implement"], "reason": "for the worker"},
         {"path": "docs/a.adoc", "phases": ["broad_review"], "reason": "for the reviewer"}],
        template=ROBUST)
    by_phase = compiled_required_inputs(compiled)
    assert by_phase["implement"][0].reason == "for the worker"
    assert by_phase["broad_review"][0].reason == "for the reviewer"


def test_a_phase_that_is_not_an_executing_phase_of_the_program_is_refused_at_plan_time(repository: Path):  # noqa: F811
    with pytest.raises(CommissionError) as excinfo:
        _compiled(repository, [{"path": "docs/a.adoc", "phases": ["implement", "broad_review"]}], template=SIMPLE)
    message = str(excinfo.value)
    assert "required_inputs[0].phases names a phase that is not an executing phase of simple@v1" in message
    assert "broad_review" in message and "(executing phases: implement)" in message
    with pytest.raises(CommissionError, match="not an executing phase of robust@v1: nonesuch"):
        _compiled(repository, [{"path": "docs/a.adoc", "phases": ["nonesuch"]}], template=ROBUST)


def test_the_same_path_twice_for_one_phase_is_refused_at_plan_time(repository: Path):  # noqa: F811
    with pytest.raises(CommissionError, match="names the path docs/a.adoc more than once for phase implement"):
        _compiled(repository, [{"path": "docs/a.adoc"}, {"path": "docs/a.adoc", "reason": "again"}])
    with pytest.raises(CommissionError, match="more than once for phase broad_review"):
        _compiled(repository, [{"path": "docs/a.adoc"}, {"path": "docs/a.adoc", "phases": ["broad_review"]}],
                  template=ROBUST)


def test_a_compiled_profile_entry_is_re_parsed_strictly(repository: Path):  # noqa: F811
    compiled = _compiled(repository, [{"path": "docs/a.adoc"}])
    text = compiled.texts[compiled.paths["profile"]]
    data = yaml.safe_load(text)
    for broken, message in (
        ([], "must be a non-empty list of required inputs"),
        ([{"path": "docs/a.adoc"}, {"path": "docs/a.adoc"}], "names a path more than once"),
        ([{"path": "docs/a.adoc", "phases": ["implement"]}], "unknown fields: phases"),
        ([{"path": "docs/x.adoc"}] * 17, "holds more than 16 required inputs"),
    ):
        data["phases"]["implement"][REQUIRED_INPUTS_KEY] = broken
        with pytest.raises(ValueError, match=_literal(message)):
            workflow_profile_from_yaml(yaml.safe_dump(data, sort_keys=True))


# -- omit-when-absent; the key requires, it never grants -----------------------------

def test_a_request_without_the_key_compiles_a_profile_without_it(repository: Path):  # noqa: F811
    compiled = _compiled(repository, None, template=ROBUST)
    assert REQUIRED_INPUTS_KEY not in compiled.texts[compiled.paths["profile"]]
    assert compiled_required_inputs(compiled) == {}
    assert all(not item.required_inputs
               for item in workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]]).phases.values())


def test_the_key_changes_only_the_profile_the_request_and_their_digests(repository: Path):  # noqa: F811
    """Nothing but the profile (the requirement itself) and the Request
    digest moves: the WorkItem, the policy, the scope of every phase, the
    task, the components and the execution envelope are the bytes they were
    -- so the key requires and never creates or widens an authorization."""
    plain = _compiled(repository, None, template=ROBUST)
    declared = _compiled(repository, [{"path": "docs/a.adoc", "reason": "the record"}], template=ROBUST)
    changed = {path for path in plain.texts if plain.texts[path] != declared.texts[path]}
    assert changed == {plain.paths["profile"], plain.paths["manifest"]}
    assert set(plain.texts) == set(declared.texts)
    before = yaml.safe_load(plain.texts[plain.paths["profile"]])["phases"]
    after = yaml.safe_load(declared.texts[declared.paths["profile"]])["phases"]
    for phase_key in ROBUST_PHASES:
        added = {key for key in after[phase_key] if key not in before[phase_key]}
        assert added == {REQUIRED_INPUTS_KEY}
        assert {key: value for key, value in after[phase_key].items() if key != REQUIRED_INPUTS_KEY} == before[phase_key]
    manifest_before, manifest_after = plain.manifest, declared.manifest
    assert {key for key in manifest_before if manifest_before[key] != manifest_after[key]} == {"request", "digests"}
    assert manifest_before["config"] == manifest_after["config"]
    assert manifest_before["targets"] == manifest_after["targets"]
    envelope = lambda compiled: resolve_execution(  # noqa: E731
        consumer_config_from_yaml(CONFIG), {}, tuple(compiled.phase_roles))
    assert envelope(plain).text == envelope(declared).text
    assert envelope(plain).digest == envelope(declared).digest


# -- the refusal: one name, the path and the phase -----------------------------------

def _checkout(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "present.adoc").write_text("present\n", encoding="utf-8")
    (root / "docs" / "dir").mkdir()
    (root / "docs" / "dir" / "inner.txt").write_text("inner\n", encoding="utf-8")
    return root


def _judge(root: Path, *paths: str, phase_key: str = "implement") -> None:
    inputs = tuple(RequiredInput(path) for path in paths)
    check_required_inputs(phase_key, inputs, path_facts=view_path_facts(root, [item.path for item in inputs]))


def test_a_present_file_and_a_present_directory_are_admitted(tmp_path):
    root = _checkout(tmp_path)
    _judge(root, "docs/present.adoc", "docs/dir", "docs/dir/inner.txt")


def test_an_absent_path_is_refused_naming_the_path_and_the_phase(tmp_path):
    root = _checkout(tmp_path)
    with pytest.raises(RequiredInputRefusal) as excinfo:
        _judge(root, "docs/present.adoc", "docs/absent.adoc", phase_key="broad_review")
    error = excinfo.value
    assert (error.name, error.phase, error.path) == (REQUIRED_INPUT_ABSENT, "broad_review", "docs/absent.adoc")
    assert str(error) == (
        "required_input_absent: required_inputs path docs/absent.adoc for phase broad_review: "
        "the path does not exist in the checkout")


def test_the_first_refusal_is_in_path_order_whatever_the_declared_order(tmp_path):
    root = _checkout(tmp_path)
    with pytest.raises(RequiredInputRefusal) as excinfo:
        _judge(root, "docs/z-absent", "docs/a-absent")
    assert excinfo.value.path == "docs/a-absent"


def test_a_path_below_a_regular_file_is_refused(tmp_path):
    root = _checkout(tmp_path)
    with pytest.raises(RequiredInputRefusal, match="required_input_absent: .*docs/present.adoc/x.*is not a directory"):
        _judge(root, "docs/present.adoc/x")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")
def test_a_path_that_is_neither_a_regular_file_nor_a_directory_is_refused(tmp_path):
    root = _checkout(tmp_path)
    os.mkfifo(root / "docs" / "pipe")
    with pytest.raises(RequiredInputRefusal, match="required_input_absent: .*docs/pipe.*neither a regular file"):
        _judge(root, "docs/pipe")


def test_a_symlink_that_leaves_the_checkout_is_refused_by_name(tmp_path):
    """The one way a literal in-checkout path can reach outside it: no
    Commission can open a path the checkout does not hold."""
    root = _checkout(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside\n", encoding="utf-8")
    (root / "docs" / "link-file").symlink_to(outside / "secret.txt")
    (root / "docs" / "link-dir").symlink_to(outside, target_is_directory=True)
    for path in ("docs/link-file", "docs/link-dir", "docs/link-dir/secret.txt"):
        with pytest.raises(RequiredInputRefusal, match=f"required_input_absent: required_inputs path {path} .*symlink"):
            _judge(root, path)


def test_a_symlink_that_stays_inside_the_checkout_is_also_refused(tmp_path):
    """Regular file or real directory only, reached without a symlink -- the
    reading ``context_view`` applies to its paths."""
    root = _checkout(tmp_path)
    (root / "docs" / "alias.adoc").symlink_to(root / "docs" / "present.adoc")
    with pytest.raises(RequiredInputRefusal, match="symlink"):
        _judge(root, "docs/alias.adoc")


def test_a_git_ignored_in_checkout_path_is_accepted(tmp_path):
    """Whether Git tracks or ignores the path is not asked: the staged-inputs
    pattern (``build/wfc/<topic>/``) becomes declarable."""
    root = _checkout(tmp_path)
    (root / ".gitignore").write_text("build/\n", encoding="utf-8")
    (root / "build" / "wfc" / "inputs").mkdir(parents=True)
    (root / "build" / "wfc" / "inputs" / "export.json").write_text("{}\n", encoding="utf-8")
    _judge(root, "build/wfc/inputs", "build/wfc/inputs/export.json")


def test_a_fact_for_every_path_is_required():
    with pytest.raises(ValueError, match="internal: no checkout fact"):
        check_required_inputs("implement", (RequiredInput("docs/a.adoc"),), path_facts={})


# -- the shared judgement of pre-launch and dispatch ---------------------------------

def test_the_shared_judgement_is_none_without_inputs_and_reads_nothing(tmp_path):
    assert required_inputs_refusal(tmp_path / "does-not-exist", {}) is None
    assert required_inputs_refusal(tmp_path / "does-not-exist", {"implement": ()}) is None


def test_the_shared_judgement_names_the_first_phase_in_name_order(tmp_path):
    root = _checkout(tmp_path)
    refusal = required_inputs_refusal(root, {
        "implement": (RequiredInput("docs/present.adoc"),),
        "correct": (RequiredInput("docs/absent-for-correct"),),
        "broad_review": (RequiredInput("docs/absent-for-review"),),
    })
    assert refusal == (
        "required_inputs refused: required_input_absent: required_inputs path docs/absent-for-review "
        "for phase broad_review: the path does not exist in the checkout")
    assert required_inputs_refusal(root, {"implement": (RequiredInput("docs/present.adoc"),)}) is None


# -- the dispatch re-check (before anything is created or charged) -------------------

def _dispatch(tmp_path, monkeypatch, *, required, expect, boundary="bubblewrap", adapter=None, prepare=None):
    """Drive ``run_serial_hops``'s own dispatch frame for one Hop and expect
    ``OperatorPreflightError`` matching ``expect``. A refusal by
    ``required_input_absent`` must also have created and charged nothing: no
    dispatch marker, no provider channel, a clean checkout."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    repository_path = _repository(tmp_path)
    (repository_path / "docs").mkdir()
    (repository_path / "docs" / "ref.adoc").write_text("reference\n")
    _git(repository_path, "add", ".")
    _git(repository_path, "commit", "-m", "test: add reference")
    if prepare is not None:
        prepare(repository_path)
    baseline = _git(repository_path, "rev-parse", "HEAD")
    workflow = profile({"work": replace(
        phase({"done": route("complete")}), authorized_scope=("src",), required_inputs=required)})
    run = new_run(
        WorkItem(2, "WI-REQUIRED-INPUTS", "fixture", "profile.yml", "repo", ("src",), "work", 1,
                 {WorkflowRole.WORKER: "fixture worker"}),
        workflow,
        RepositoryPolicy(3, "policy", "1", ("repo",), ("governance",), ("src",), 5, ("edit", "commit"), {}),
        run_id="RUN-REQUIRED-INPUTS", baseline_head=baseline, boundary=boundary,
    )
    state = tmp_path / "state"
    association = register_checkout(state, repository_path)
    from workflow_coordinator import operator as operator_module
    # Without the refusal under test the Hop would next fail on the missing
    # `bwrap`, which is how a test tells "refused first" from "went on".
    monkeypatch.setattr(operator_module.shutil, "which", lambda name: None)
    configuration = _bubblewrap_configuration() if boundary == "bubblewrap" else _direct_configuration()
    kwargs = {} if adapter is None else {"adapter": adapter}
    with pytest.raises(OperatorPreflightError, match=expect):
        run_serial_hops(
            run, workflow, repository_path, {},
            state_root=state, association=association,
            agent_operating_contract=load_agent_operating_contract(), task_payload="task",
            governing={}, personas={WorkflowRole.WORKER: "fixture worker"}, timeout_seconds=1,
            executable="fake-provider-never-reached", execution_configuration=configuration, **kwargs,
        )
    if REQUIRED_INPUT_ABSENT in expect:
        assert not (state / "checkouts" / association.checkout_id / "dispatch.json").exists()
        assert not list(state.glob("checkouts/*/provider-channel"))
        assert _git(repository_path, "status", "--porcelain", "--untracked-files=all") == ""


def test_an_absent_required_input_refuses_the_dispatch_before_anything_is_created(tmp_path, monkeypatch):
    _dispatch(
        tmp_path, monkeypatch, required=(RequiredInput("docs/ref.adoc"), RequiredInput("docs/gone.adoc")),
        expect="required_input_absent: required_inputs path docs/gone.adoc for phase work")


def test_an_input_removed_after_authorization_refuses_the_next_dispatch(tmp_path, monkeypatch):
    def remove(repository_path: Path) -> None:
        (repository_path / "docs" / "ref.adoc").unlink()
        _git(repository_path, "add", ".")
        _git(repository_path, "commit", "-m", "test: an earlier Hop removed the reference")

    _dispatch(
        tmp_path, monkeypatch, required=(RequiredInput("docs/ref.adoc"),), prepare=remove,
        expect="required_input_absent: required_inputs path docs/ref.adoc for phase work")


def test_a_present_required_input_does_not_change_the_dispatch(tmp_path, monkeypatch):
    """The dispatch goes on exactly as without the key -- here to the next
    refusal, the missing `bwrap` the test stages."""
    _dispatch(tmp_path / "with", monkeypatch, required=(RequiredInput("docs/ref.adoc"),), expect="bwrap")
    _dispatch(tmp_path / "without", monkeypatch, required=(), expect="bwrap")


def test_a_direct_run_re_checks_too_and_so_does_an_injected_adapter(tmp_path, monkeypatch):
    gone = (RequiredInput("docs/gone.adoc"),)
    _dispatch(tmp_path / "direct", monkeypatch, required=gone, boundary="direct", expect="required_input_absent")

    class NeverCalled:
        def __getattr__(self, name):  # pragma: no cover - only reached on a failure of the property
            raise AssertionError(f"the injected adapter was touched: {name}")

    _dispatch(tmp_path / "injected", monkeypatch, required=gone, adapter=NeverCalled(), expect="required_input_absent")
