"""Context Sculpting slice CX2 of FTR-WFC-CONTEXT-SCULPTING: the
``context_view`` declaration, its compilation, the effective view and the
Front Door's display and refusals.

TX-7 (byte identity without the key: request, profile, plan, grant), TX-8
(the parser and every refusal by name, with path and phase), TX-9 (the
deterministic, order-independent resolution and the property test of V-1 and
V-2), and the grant half of TX-10 and TX-11 (the A2 example's grant under
CS-ESC-1 (a), decided 2026-12-13). The dispatch record is
``test_context_view_dispatch_frame.py``; the real view end to end is
``tests/integration/test_context_view_dispatch.py``.
"""
from __future__ import annotations

import dataclasses
import os
import random
from pathlib import Path

import pytest
import yaml

from tests.unit import test_consumer_compiler as compiler_tests
from tests.unit.test_consumer_compiler import config_text, git, robust_request_text
from workflow_coordinator.commissioning import CommissionError, compile_commission
from workflow_coordinator.execution_boundary import BoundaryConfigurationError
from workflow_coordinator.execution_launcher import (
    CREATE_FILE, DURABLE_ARTIFACT_DIRECTORY, EXISTING_DIRECTORY, EXISTING_FILE, apply_context_view,
    classify_writable_scope, derive_boundary_grant, effective_context_view, validate_grant, view_path_facts,
)
from workflow_coordinator.frontdoor import plan as plan_module
from workflow_coordinator.frontdoor.config import consumer_config_from_yaml, resolve_execution
from workflow_coordinator.frontdoor.request import consumer_request_from_yaml
from workflow_coordinator.frontdoor.verify import verify_commission
from workflow_coordinator.model import (
    CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, DUPLICATE_VIEW_PATH, HIDDEN_PATH_READABLE_THROUGH_GIT_READ,
    VIEW_DECLARATION_INSIDE_WRITE_GRANT, VIEW_PATH_ABSENT, VIEW_PATH_NOT_SUPPORTED,
    ContextView, ContextViewRefusal, ViewDeclaration, ViewPathFact, ViewPathKind, ViewState, ViewWriteSet,
    effective_view,
)
from workflow_coordinator.serialization import ValidationError, workflow_profile_from_yaml

pytestmark = pytest.mark.ftr("FTR-WFC-CONTEXT-SCULPTING")

# The disposable consumer repository of the compiler tests, as a fixture here.
repository = compiler_tests.repository

HIDDEN, VISIBLE, RETRIEVABLE = ViewState.HIDDEN, ViewState.VISIBLE, ViewState.RETRIEVABLE
FILE, DIRECTORY = ViewPathFact(ViewPathKind.FILE), ViewPathFact(ViewPathKind.DIRECTORY)
ABSENT = ViewPathFact(ViewPathKind.ABSENT)

# The design's A2 example (CS-MD-5) as the reviewer phase declares it.
A2_VIEW = """context_view:
  - path: docs/reviews
    state: hidden
    phases: [broad_review, focused_review]
    reason: earlier verdicts must not anchor this independent review
  - path: docs/reviews/README.md
    state: visible
    phases: [broad_review, focused_review]
"""


def _with_view(text: str, block: str = A2_VIEW) -> str:
    return text + block


def _seed_reviews(repository: Path) -> str:
    reviews = repository / "docs" / "reviews"
    for name in ("review_001.md", "review_002.md", "review_003.md", "README.md"):
        (reviews / name).write_text(f"{name}\n", encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: seed earlier reviews")
    return git(repository, "rev-parse", "HEAD")


def _view(declarations, *, facts=None, write_set=ViewWriteSet(), boundary="bubblewrap", git_read=False,
          admission=True, phase="broad_review") -> ContextView:
    facts = facts if facts is not None else {item.path: DIRECTORY for item in declarations}
    return effective_view(phase, tuple(declarations), path_facts=facts, write_set=write_set, boundary=boundary,
                          git_read_active=git_read, admission=admission)


# -- the Consumer Request parser (TX-8) ------------------------------------------


def test_a_request_without_the_key_has_no_declaration(repository):
    head = git(repository, "rev-parse", "HEAD")
    assert consumer_request_from_yaml(robust_request_text(head)).context_view == ()


def test_a_request_parses_path_state_phases_and_reason(repository):
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(_with_view(robust_request_text(head)))
    hidden, visible = request.context_view
    assert hidden.declaration == ViewDeclaration(
        "docs/reviews", HIDDEN, "earlier verdicts must not anchor this independent review")
    assert hidden.phases == ("broad_review", "focused_review")
    assert visible.declaration == ViewDeclaration("docs/reviews/README.md", VISIBLE)
    assert hidden.applies_to("broad_review") and not hidden.applies_to("implement")


@pytest.mark.parametrize(("entry", "message"), [
    ("{path: docs, state: hidden, pattern: '*.md'}", r"context_view\[0\] has unknown fields: pattern"),
    ("{path: docs, state: editable}", r"context_view\[0\]\.state must be one of: visible, retrievable, hidden"),
    ("{path: docs}", r"context_view\[0\] is missing fields: state"),
    ("{path: 'docs/*.md', state: hidden}", r"context_view\[0\]\.path must be one literal"),
    ("{path: docs/.git, state: hidden}", r"context_view\[0\]\.path must be one literal"),
    ("{path: .git, state: hidden}", r"context_view\[0\]\.path must be one literal"),
    ("{path: ., state: hidden}", r"context_view\[0\]\.path must be one literal"),
    ("{path: /docs, state: hidden}", r"context_view\[0\]\.path must be one literal"),
    ("{path: docs/, state: hidden}", r"context_view\[0\]\.path must be one literal"),
    ("{path: docs/../src, state: hidden}", r"context_view\[0\]\.path must be one literal"),
    ("{path: '', state: hidden}", r"context_view\[0\]\.path must be one literal"),
    ("{path: docs, state: hidden, reason: \"two\\nlines\"}", r"reason must be one non-empty line of at most 200"),
    ("{path: docs, state: hidden, reason: ' '}", r"reason must be one non-empty line"),
    ("{path: docs, state: hidden, reason: " + "x" * 201 + "}", r"reason must be one non-empty line of at most 200"),
    ("{path: docs, state: hidden, phases: []}", r"phases must be a non-empty list of executing phase names"),
    ("{path: docs, state: hidden, phases: [implement, implement]}", r"phases names a phase more than once"),
    ("{path: docs, state: hidden, phases: [7]}", r"phases\[0\] must be a single-line phase name"),
])
def test_every_malformed_entry_is_refused_by_name(repository, entry, message):
    head = git(repository, "rev-parse", "HEAD")
    with pytest.raises(CommissionError, match=message):
        consumer_request_from_yaml(robust_request_text(head) + f"context_view:\n  - {entry}\n")


@pytest.mark.parametrize(("block", "message"), [
    ("context_view: []\n", r"context_view must be a non-empty list"),
    ("context_view: {path: docs, state: hidden}\n", r"context_view must be a non-empty list"),
    ("context_view:\n" + "".join(f"  - {{path: d{index}, state: hidden}}\n" for index in range(65)),
     r"context_view holds more than 64 declarations"),
])
def test_the_list_shape_and_its_bound_are_refused_by_name(repository, block, message):
    head = git(repository, "rev-parse", "HEAD")
    with pytest.raises(CommissionError, match=message):
        consumer_request_from_yaml(robust_request_text(head) + block)


def test_sixty_four_entries_are_admitted(repository):
    head = git(repository, "rev-parse", "HEAD")
    block = "context_view:\n" + "".join(f"  - {{path: d{index}, state: hidden}}\n" for index in range(64))
    assert len(consumer_request_from_yaml(robust_request_text(head) + block).context_view) == 64


# -- the compiler and the profile (TX-7, TX-8) ------------------------------------


def test_without_the_key_every_compiled_byte_is_unchanged_and_the_key_touches_only_the_profile(repository):
    head = git(repository, "rev-parse", "HEAD")
    config = consumer_config_from_yaml(config_text())
    plain = compile_commission(consumer_request_from_yaml(robust_request_text(head)), config, repository=repository)
    viewed = compile_commission(
        consumer_request_from_yaml(_with_view(robust_request_text(head))), config, repository=repository)
    assert "context_view" not in plain.texts[plain.paths["profile"]]
    assert all(not phase.context_view
               for phase in workflow_profile_from_yaml(plain.texts[plain.paths["profile"]]).phases.values())
    changed = sorted(path for path in plain.texts if plain.texts[path] != viewed.texts[path])
    assert changed == sorted([plain.paths["profile"], plain.paths["manifest"]])
    # The profile with the key is the profile without it plus the per-phase key.
    stripped = yaml.safe_load(viewed.texts[viewed.paths["profile"]])
    for phase in stripped["phases"].values():
        phase.pop("context_view", None)
    assert stripped == yaml.safe_load(plain.texts[plain.paths["profile"]])
    assert viewed.manifest["digests"][viewed.paths["profile"]] != plain.manifest["digests"][plain.paths["profile"]]


def test_the_compiler_projects_each_phases_entries_sorted_with_their_reasons(repository):
    head = git(repository, "rev-parse", "HEAD")
    block = A2_VIEW + "  - {path: src, state: hidden, phases: [broad_review]}\n  - {path: docs/zeta, state: hidden}\n"
    compiled = compile_commission(consumer_request_from_yaml(_with_view(robust_request_text(head), block)),
                                  consumer_config_from_yaml(config_text()), repository=repository)
    phases = yaml.safe_load(compiled.texts[compiled.paths["profile"]])["phases"]
    assert phases["implement"]["context_view"] == [{"path": "docs/zeta", "state": "hidden"}]
    assert phases["correct"]["context_view"] == [{"path": "docs/zeta", "state": "hidden"}]
    assert phases["broad_review"]["context_view"] == [
        {"path": "docs/reviews", "state": "hidden",
         "reason": "earlier verdicts must not anchor this independent review"},
        {"path": "docs/reviews/README.md", "state": "visible"},
        {"path": "docs/zeta", "state": "hidden"},
        {"path": "src", "state": "hidden"},
    ]
    profile = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]])
    assert profile.phases["focused_review"].context_view == (
        ViewDeclaration("docs/reviews", HIDDEN, "earlier verdicts must not anchor this independent review"),
        ViewDeclaration("docs/reviews/README.md", VISIBLE),
        ViewDeclaration("docs/zeta", HIDDEN),
    )


def test_the_projection_does_not_depend_on_the_order_of_the_entries(repository):
    head = git(repository, "rev-parse", "HEAD")
    config = consumer_config_from_yaml(config_text())
    lines = ["  - {path: docs/b, state: hidden}\n", "  - {path: docs/a, state: visible}\n",
             "  - {path: docs, state: hidden, phases: [implement]}\n"]
    first = compile_commission(consumer_request_from_yaml(
        robust_request_text(head) + "context_view:\n" + "".join(lines)), config, repository=repository)
    second = compile_commission(consumer_request_from_yaml(
        robust_request_text(head) + "context_view:\n" + "".join(reversed(lines))), config, repository=repository)
    assert first.texts[first.paths["profile"]] == second.texts[second.paths["profile"]]


def test_a_phase_name_that_is_not_an_executing_phase_is_refused_by_name(repository):
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(
        robust_request_text(head) + "context_view:\n  - {path: docs, state: hidden, phases: [review]}\n")
    with pytest.raises(CommissionError, match=r"context_view\[0\]\.phases names a phase that is not an executing "
                                              r"phase of robust@v1: review \(executing phases: broad_review"):
        compile_commission(request, consumer_config_from_yaml(config_text()), repository=repository)


def test_the_same_path_twice_for_one_phase_is_refused_by_name_whatever_the_states(repository):
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_request_text(head) + (
        "context_view:\n  - {path: docs, state: hidden, phases: [implement, correct]}\n"
        "  - {path: docs, state: visible, phases: [correct]}\n"))
    with pytest.raises(CommissionError, match=rf"\({DUPLICATE_VIEW_PATH}\): the path docs is declared more than "
                                              r"once for phase correct"):
        compile_commission(request, consumer_config_from_yaml(config_text()), repository=repository)


def test_the_same_path_for_disjoint_phases_is_admitted(repository):
    head = git(repository, "rev-parse", "HEAD")
    request = consumer_request_from_yaml(robust_request_text(head) + (
        "context_view:\n  - {path: docs, state: hidden, phases: [implement]}\n"
        "  - {path: docs, state: visible, phases: [correct]}\n"))
    compiled = compile_commission(request, consumer_config_from_yaml(config_text()), repository=repository)
    phases = workflow_profile_from_yaml(compiled.texts[compiled.paths["profile"]]).phases
    assert phases["implement"].context_view == (ViewDeclaration("docs", HIDDEN),)
    assert phases["correct"].context_view == (ViewDeclaration("docs", VISIBLE),)
    assert phases["broad_review"].context_view == ()


def test_a_commission_with_the_key_is_admitted_and_pins_the_declaration(repository):
    _seed_reviews(repository)
    head = git(repository, "rev-parse", "HEAD")
    request_text = _with_view(robust_request_text(head))
    config = consumer_config_from_yaml(config_text())
    compiled = compile_commission(consumer_request_from_yaml(request_text), config, repository=repository)
    compiled.write_to(repository)
    (repository / "request.yaml").write_text(request_text, encoding="utf-8")
    (repository / "config.yaml").write_text(config_text(), encoding="utf-8")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: materialize a Commission with a context_view")
    envelope = resolve_execution(config, {}, compiled.phase_roles)
    _, result = verify_commission("request.yaml", "config.yaml", repository=repository,
                                  expected_head=git(repository, "rev-parse", "HEAD"), execution_envelope=envelope)
    admitted = result[6]
    assert admitted.phases["broad_review"].context_view[0].path == "docs/reviews"
    assert admitted.phases["implement"].context_view == ()


@pytest.mark.parametrize(("entries", "message"), [
    ("[{path: docs, state: hidden, phases: [implement]}]", r"context_view\[0\] has unknown fields: phases"),
    ("[{path: docs, state: hidden}, {path: docs, state: visible}]",
     rf"context_view refused \({DUPLICATE_VIEW_PATH}\): the path docs is declared more than once"),
    ("[]", r"context_view must be a non-empty list"),
    ("[{path: docs/.git/x, state: hidden}]", r"context_view\[0\]\.path must be one literal"),
])
def test_the_profile_parser_refuses_a_hand_edited_declaration_by_name(entries, message):
    text = f"""schema_version: 2
profile_id: p
revision: '1'
phases:
  implement:
    role: worker
    components: {{role: [worker], modifiers: [], repository_policy: []}}
    durable_artifact: none
    authorized_scope: [src]
    authorized_actions: [edit, commit]
    human_gates: []
    evidence: []
    review: null
    routes: {{done: {{effect: complete}}}}
    context_view: {entries}
"""
    with pytest.raises(ValidationError, match=message):
        workflow_profile_from_yaml(text)


# -- the effective view: refusals by name, with path and phase (TX-8) --------------


@pytest.mark.parametrize(("declarations", "kwargs", "name", "path"), [
    ([ViewDeclaration("docs/b", HIDDEN), ViewDeclaration("docs/a", VISIBLE)], {"boundary": "direct"},
     CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, "docs/a"),
    ([ViewDeclaration("docs", HIDDEN), ViewDeclaration("docs", VISIBLE)], {}, DUPLICATE_VIEW_PATH, "docs"),
    ([ViewDeclaration("docs", RETRIEVABLE), ViewDeclaration("docs/x", HIDDEN)], {"git_read": True},
     HIDDEN_PATH_READABLE_THROUGH_GIT_READ, "docs/x"),
    # CX4 removed `retrievable_not_available`: a retrievable path is served
    # (`test_retrieval_integration.py`); its other refusals stay.
    ([ViewDeclaration("docs", RETRIEVABLE)], {"facts": {"docs": ABSENT}}, VIEW_PATH_ABSENT, "docs"),
    ([ViewDeclaration("docs", RETRIEVABLE)], {"write_set": ViewWriteSet(directories=("docs",))},
     VIEW_DECLARATION_INSIDE_WRITE_GRANT, "docs"),
    ([ViewDeclaration("docs", HIDDEN)], {"facts": {"docs": ABSENT}}, VIEW_PATH_ABSENT, "docs"),
    ([ViewDeclaration("docs", HIDDEN)],
     {"facts": {"docs": ViewPathFact(ViewPathKind.UNSUPPORTED, "the path is or passes through a symlink (docs)")}},
     VIEW_PATH_NOT_SUPPORTED, "docs"),
    ([ViewDeclaration("docs/a.md", HIDDEN)], {"write_set": ViewWriteSet(files=("docs/a.md",))},
     VIEW_DECLARATION_INSIDE_WRITE_GRANT, "docs/a.md"),
    ([ViewDeclaration("docs/old", HIDDEN)], {"write_set": ViewWriteSet(directories=("docs",))},
     VIEW_DECLARATION_INSIDE_WRITE_GRANT, "docs/old"),
    ([ViewDeclaration("docs", HIDDEN)], {"write_set": ViewWriteSet(directories=("docs",))},
     VIEW_DECLARATION_INSIDE_WRITE_GRANT, "docs"),
])
def test_every_refusal_is_named_with_its_path_and_phase(declarations, kwargs, name, path):
    with pytest.raises(ContextViewRefusal) as caught:
        _view(declarations, **kwargs)
    assert caught.value.name == name and caught.value.path == path and caught.value.phase == "broad_review"
    assert str(caught.value).startswith(f"{name}: context_view path {path} for phase broad_review: ")


def test_a_hidden_path_is_refused_with_git_read_but_a_visible_one_is_not():
    assert _view([ViewDeclaration("docs", VISIBLE)], git_read=True).non_visible == ()
    assert _view([ViewDeclaration("docs", HIDDEN)], git_read=False).non_visible == ("docs",)


def test_without_declarations_nothing_is_read_or_refused_even_under_direct():
    assert effective_view("implement", (), path_facts={}, write_set=None, boundary="direct",
                          git_read_active=True, admission=True) == ContextView("implement")


def test_a_path_an_earlier_hop_removed_is_recorded_as_absent_and_has_no_effect():
    view = _view([ViewDeclaration("docs", HIDDEN), ViewDeclaration("docs/keep.md", VISIBLE),
                  ViewDeclaration("src/gone", HIDDEN)],
                 facts={"docs": ABSENT, "docs/keep.md": ABSENT, "src/gone": DIRECTORY}, admission=False)
    assert view.absent == ("docs", "docs/keep.md")
    assert view.non_visible == ("src/gone",) and view.visible_exceptions == ()
    assert [item.path for item in view.declarations] == ["src/gone"]


# -- resolution (TX-9) -------------------------------------------------------------


def test_the_most_specific_declaration_wins_and_only_roots_and_their_exceptions_are_carried():
    view = _view([ViewDeclaration("docs", HIDDEN), ViewDeclaration("docs/guide", VISIBLE),
                  ViewDeclaration("docs/guide/old", HIDDEN), ViewDeclaration("docs/x", HIDDEN),
                  ViewDeclaration("src", VISIBLE)])
    # docs/x lies inside docs with nothing visible between: no effect of its
    # own; src is visible anyway: no exception.
    assert view.non_visible == ("docs", "docs/guide/old")
    assert view.visible_exceptions == ("docs/guide",)


def test_write_grants_are_exact_exceptions_and_a_visible_declaration_over_one_is_not_carried_twice():
    write_set = ViewWriteSet(files=("docs/reviews/review_004.md",), directories=("docs/reviews/work",))
    view = _view([ViewDeclaration("docs/reviews", HIDDEN),
                  ViewDeclaration("docs/reviews/review_004.md", VISIBLE),
                  ViewDeclaration("docs/reviews/work", VISIBLE), ViewDeclaration("docs/reviews/work/x", VISIBLE),
                  ViewDeclaration("docs/reviews/README.md", VISIBLE)], write_set=write_set)
    assert view.non_visible == ("docs/reviews",)
    assert view.visible_exceptions == ("docs/reviews/README.md",)
    assert view.artifact_creations == ()


# -- CS-ESC-1 (a): an absent durable artifact in a masked directory ------------------


@pytest.mark.parametrize(("declarations", "directory"), [
    # the directory itself is hidden (the reviewer case of CS-MD-5)
    ([ViewDeclaration("docs/reviews", HIDDEN)], "docs/reviews"),
    # the directory holds a hidden path
    ([ViewDeclaration("docs/reviews/review_001.md", HIDDEN)], "docs/reviews"),
    # the directory lies inside a hidden one
    ([ViewDeclaration("docs", HIDDEN)], "docs/reviews"),
])
def test_an_absent_artifact_whose_directory_holds_a_non_visible_path_is_a_creation_grant(declarations, directory):
    write_set = ViewWriteSet(artifact_directories=(("docs/reviews/broad.md", directory),))
    view = _view(declarations, write_set=write_set)
    assert view.artifact_creations == ("docs/reviews/broad.md",)


@pytest.mark.parametrize("declarations", [
    [ViewDeclaration("src", HIDDEN)],
    [ViewDeclaration("docs", HIDDEN), ViewDeclaration("docs/reviews", VISIBLE)],
])
def test_every_other_absent_artifact_keeps_its_directory_grant(declarations):
    write_set = ViewWriteSet(artifact_directories=(("docs/reviews/broad.md", "docs/reviews"),))
    view = _view(declarations, write_set=write_set)
    assert view.artifact_creations == ()
    # The kept directory grant is a write grant: a visible declaration on it
    # is not carried as an exception a second time.
    assert "docs/reviews" not in view.visible_exceptions


# -- the property test of V-1 and V-2 (TX-9) -----------------------------------------

_TREE_DIRECTORIES = ("a", "a/b", "a/b/c", "a/d", "e", "e/f")
_TREE_FILES = ("a/x", "a/b/y", "a/b/c/z", "a/d/w", "e/v", "e/f/u", "top")


def _visible(path: str, view: ContextView, write_paths: tuple[str, ...]) -> bool:
    """The boundary's reading (`execution_boundary._view_plan`): a path takes
    the state of its nearest marked ancestor-or-self; a non-visible path marks
    it hidden, a visible exception and every write path visible."""
    marks = {**{item: False for item in view.non_visible}, **{item: True for item in view.visible_exceptions},
             **{item: True for item in write_paths}}
    candidate = path
    while candidate:
        if candidate in marks:
            return marks[candidate]
        candidate = candidate.rpartition("/")[0]
    return True


def _random_case(rng: random.Random):
    paths = list(_TREE_DIRECTORIES + _TREE_FILES)
    declarations = [ViewDeclaration(path, rng.choice((HIDDEN, VISIBLE)), rng.choice((None, "why")))
                    for path in rng.sample(paths, rng.randint(1, 6))]
    facts = {path: DIRECTORY if path in _TREE_DIRECTORIES else FILE for path in paths}
    files = tuple(rng.sample(_TREE_FILES, rng.randint(0, 2)))
    directories = tuple(item for item in rng.sample(_TREE_DIRECTORIES, rng.randint(0, 1))
                        if not any(item == other or item.startswith(f"{other}/") or other.startswith(f"{item}/")
                                   for other in files))
    creations = tuple(f"{directory}/new{index}" for index, directory in
                      enumerate(rng.sample(_TREE_DIRECTORIES, rng.randint(0, 2))))
    artifacts = tuple((f"{directory}/artifact{index}", directory) for index, directory in
                      enumerate(rng.sample(_TREE_DIRECTORIES, rng.randint(0, 2))))
    return declarations, facts, ViewWriteSet(files, directories, creations, artifacts)


def test_property_editable_is_visible_hidden_is_not_and_no_declaration_widens_the_write_set():
    rng = random.Random(20261213)
    accepted = refused = 0
    for _ in range(3000):
        declarations, facts, write_set = _random_case(rng)
        outcomes = []
        for order in (declarations, list(reversed(declarations)), rng.sample(declarations, len(declarations))):
            try:
                outcomes.append(effective_view("p", tuple(order), path_facts=facts, write_set=write_set,
                                               boundary="bubblewrap", git_read_active=False, admission=True))
            except ContextViewRefusal as error:
                outcomes.append((error.name, error.path))
        # Deterministic and order-independent.
        assert outcomes[0] == outcomes[1] == outcomes[2]
        view = outcomes[0]
        if isinstance(view, tuple):
            refused += 1
            continue
        accepted += 1
        converted = set(view.artifact_creations)
        # V-1: the only grant-shape change is CS-ESC-1 (a) -- an absent
        # artifact's directory grant becomes the artifact's own creation grant,
        # which lies inside that directory; nothing is added.
        assert converted <= {artifact for artifact, _ in write_set.artifact_directories}
        directories = (*write_set.directories,
                       *(directory for artifact, directory in write_set.artifact_directories
                         if artifact not in converted))
        write_paths = (*write_set.files, *directories, *write_set.creations, *sorted(converted))
        # V-2: EDITABLE is a subset of the visible view.
        for path in write_paths:
            assert _visible(path, view, write_paths), (path, view, write_set)
        # A declared hidden path is out of the view.
        for declaration in view.declarations:
            if declaration.state is HIDDEN:
                assert not _visible(declaration.path, view, write_paths), (declaration, view, write_set)
        # CS-ESC-1 (a): an artifact is converted exactly when its directory is
        # hidden by declaration or holds a hidden path; a converted artifact
        # exposes no undeclared entry of a hidden directory (unless that
        # directory is itself granted writable).
        for artifact, directory in write_set.artifact_directories:
            holds = (_declared_state(directory, view.declarations) is HIDDEN
                     or any(item.state is HIDDEN and item.path.startswith(f"{directory}/")
                            for item in view.declarations))
            assert (artifact in converted) == holds, (artifact, directory, view)
            if (artifact in converted and _declared_state(directory, view.declarations) is HIDDEN
                    and not any(directory == granted or directory.startswith(f"{granted}/")
                                for granted in write_set.directories)):
                assert not _visible(f"{directory}/masked-sibling", view, write_paths), (artifact, view)
        # A visible declaration inside a non-visible path stays visible.
        for declaration in view.declarations:
            if declaration.state is VISIBLE:
                assert _visible(declaration.path, view, write_paths)
    assert accepted > 300 and refused > 50


def _declared_state(path: str, declarations) -> ViewState:
    states = {item.path: item.state for item in declarations}
    candidate = path
    while candidate:
        if candidate in states:
            return states[candidate]
        candidate = candidate.rpartition("/")[0]
    return VISIBLE


# -- the launcher: checkout facts and the grant (TX-7, TX-10, TX-11) ------------------


def _a2_checkout(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    reviews = repo / "docs" / "reviews"
    reviews.mkdir(parents=True)
    (repo / ".git").mkdir()
    for name in ("review_001.md", "review_002.md", "review_003.md", "review_004.md", "README.md"):
        (reviews / name).write_text(f"{name}\n")
    (repo / "src").mkdir()
    (repo / "src" / "app.txt").write_text("app\n")
    return repo


def test_view_path_facts_read_the_checkout_without_following_a_symlink(tmp_path):
    repo = _a2_checkout(tmp_path)
    os.symlink("reviews", repo / "docs" / "link")
    os.mkfifo(repo / "docs" / "pipe")
    facts = view_path_facts(repo, ["docs/reviews", "docs/reviews/README.md", "docs/missing", "docs/link",
                                   "docs/link/README.md", "docs/reviews/README.md/x", "docs/pipe"])
    assert facts["docs/reviews"].kind is ViewPathKind.DIRECTORY
    assert facts["docs/reviews/README.md"].kind is ViewPathKind.FILE
    assert facts["docs/missing"].kind is ViewPathKind.ABSENT
    assert facts["docs/link"] == ViewPathFact(ViewPathKind.UNSUPPORTED, "the path is or passes through a symlink (docs/link)")
    assert facts["docs/link/README.md"].kind is ViewPathKind.UNSUPPORTED
    assert facts["docs/reviews/README.md/x"].kind is ViewPathKind.UNSUPPORTED
    assert facts["docs/pipe"].kind is ViewPathKind.UNSUPPORTED


def _grant(repo: Path, tmp_path: Path, scope, artifacts=(), view=None, mode="bubblewrap"):
    channel = tmp_path / "channel"
    channel.mkdir(exist_ok=True)
    return derive_boundary_grant(mode=mode, repository=repo, authorized_scope=scope, artifact_paths=artifacts,
                                 provider_channel=channel, context_view=view)


def test_without_a_view_or_with_an_empty_one_the_grant_is_unchanged(tmp_path):
    repo = _a2_checkout(tmp_path)
    scope, artifacts = ("docs/reviews/broad.md", "src/app.txt"), ("docs/reviews/broad.md",)
    plain = _grant(repo, tmp_path, scope, artifacts)
    assert _grant(repo, tmp_path, scope, artifacts, ContextView("broad_review")) == plain
    assert plain.writable_repository_paths == ("docs/reviews", "src/app.txt")
    assert plain.creatable_repository_paths == ()
    assert plain.non_visible_repository_paths == () and plain.visible_exception_repository_paths == ()


def test_the_a2_example_grants_the_new_review_as_a_creation_grant_and_nothing_else_changes(tmp_path):
    """CS-ESC-1 (a): the reviewer's absent durable artifact in the hidden
    directory is a creation grant for exactly that file; the existing review
    it also updates stays a staged file grant; the earlier reviews are
    removed from the view; the README is a visible exception."""
    repo = _a2_checkout(tmp_path)
    scope = ("docs/reviews/review_004.md", "docs/reviews/review_005.md")
    artifacts = scope
    declarations = (ViewDeclaration("docs/reviews", HIDDEN, "earlier verdicts"),
                    ViewDeclaration("docs/reviews/README.md", VISIBLE))
    entries = classify_writable_scope(repo, scope, artifacts)
    assert {(entry.entry, entry.kind) for entry in entries} == {
        ("docs/reviews/review_004.md", EXISTING_FILE), ("docs/reviews/review_005.md", DURABLE_ARTIFACT_DIRECTORY)}
    view = effective_context_view(phase="broad_review", declarations=declarations, repository=repo,
                                  scope_entries=entries, boundary="bubblewrap", git_read_active=False,
                                  admission=False)
    assert view.non_visible == ("docs/reviews",)
    assert view.visible_exceptions == ("docs/reviews/README.md",)
    assert view.artifact_creations == ("docs/reviews/review_005.md",)
    plain = _grant(repo, tmp_path, scope, artifacts)
    grant = _grant(repo, tmp_path, scope, artifacts, view)
    # Without the view: the directory grant today's mechanism derives.
    assert plain.writable_repository_paths == ("docs/reviews",)
    # With it: the existing file and the one new file, nothing wider.
    assert grant.writable_repository_paths == ("docs/reviews/review_004.md",)
    assert grant.creatable_repository_paths == ("docs/reviews/review_005.md",)
    assert grant.non_visible_repository_paths == ("docs/reviews",)
    assert grant.visible_exception_repository_paths == ("docs/reviews/README.md",)
    assert dataclasses.replace(grant, writable_repository_paths=plain.writable_repository_paths,
                               creatable_repository_paths=(), non_visible_repository_paths=(),
                               visible_exception_repository_paths=()) == plain
    validated = validate_grant(grant)
    assert validated.non_visible == (repo / "docs" / "reviews",)
    assert [item.target for item in validated.creatable] == [repo / "docs" / "reviews" / "review_005.md"]


def test_an_artifact_outside_any_non_visible_path_keeps_its_directory_grant(tmp_path):
    repo = _a2_checkout(tmp_path)
    scope = artifacts = ("docs/reviews/review_005.md",)
    declarations = (ViewDeclaration("src", HIDDEN),)
    view = effective_context_view(phase="broad_review", declarations=declarations, repository=repo,
                                  scope_entries=classify_writable_scope(repo, scope, artifacts),
                                  boundary="bubblewrap", git_read_active=False, admission=False)
    grant = _grant(repo, tmp_path, scope, artifacts, view)
    assert grant.writable_repository_paths == ("docs/reviews",) and grant.creatable_repository_paths == ()
    assert grant.non_visible_repository_paths == ("src",)


def test_a_view_computed_for_another_constellation_is_refused(tmp_path):
    repo = _a2_checkout(tmp_path)
    stale = ContextView("broad_review", non_visible=("docs/reviews",), artifact_creations=("docs/reviews/x.md",))
    with pytest.raises(BoundaryConfigurationError, match="not absent declared artifacts of this phase"):
        _grant(repo, tmp_path, ("src/app.txt",), (), stale)
    with pytest.raises(BoundaryConfigurationError, match="requires boundary: bubblewrap"):
        _grant(repo, tmp_path, ("src/app.txt",), (), ContextView("p", non_visible=("docs",)), mode="direct")


def test_apply_context_view_changes_only_the_named_artifacts(tmp_path):
    repo = _a2_checkout(tmp_path)
    scope = ("docs/reviews/new/deep.md", "src")
    entries = classify_writable_scope(repo, scope, ("docs/reviews/new/deep.md",))
    applied = apply_context_view(entries, ContextView("p", artifact_creations=("docs/reviews/new/deep.md",)))
    assert [(entry.entry, entry.kind, entry.granted, entry.missing_directories) for entry in applied] == [
        ("docs/reviews/new/deep.md", CREATE_FILE, "docs/reviews/new/deep.md", 1),
        ("src", EXISTING_DIRECTORY, "src", 0)]
    assert apply_context_view(entries, None) == entries


def test_property_the_derived_grant_never_widens_with_a_view(tmp_path):
    """V-1 on the real grant: over random declarations on one checkout, the
    grant with the view equals the grant without it, except that an absent
    artifact's directory grant may become that artifact's creation grant."""
    repo = _a2_checkout(tmp_path)
    (repo / "docs" / "reviews" / "old").mkdir()
    (repo / "docs" / "reviews" / "old" / "notes.md").write_text("notes\n")
    scope = ("docs/reviews/review_004.md", "docs/reviews/review_009.md", "src/new.txt")
    artifacts = ("docs/reviews/review_009.md",)
    candidates = ("docs", "docs/reviews", "docs/reviews/README.md", "docs/reviews/review_001.md",
                  "docs/reviews/old", "docs/reviews/old/notes.md", "src", "src/app.txt")
    plain = _grant(repo, tmp_path, scope, artifacts)
    entries = classify_writable_scope(repo, scope, artifacts)
    rng = random.Random(7)
    for _ in range(300):
        declarations = tuple(ViewDeclaration(path, rng.choice((HIDDEN, VISIBLE)))
                             for path in rng.sample(candidates, rng.randint(1, 4)))
        try:
            view = effective_context_view(phase="p", declarations=declarations, repository=repo,
                                          scope_entries=entries, boundary="bubblewrap", git_read_active=False,
                                          admission=True)
        except ContextViewRefusal:
            continue
        grant = _grant(repo, tmp_path, scope, artifacts, view)
        validate_grant(grant)
        if view.artifact_creations:
            assert grant.creatable_repository_paths == ("docs/reviews/review_009.md", "src/new.txt")
            assert grant.writable_repository_paths == ("docs/reviews/review_004.md",)
        else:
            assert grant.writable_repository_paths == plain.writable_repository_paths
            assert grant.creatable_repository_paths == plain.creatable_repository_paths


# -- the Front Door: plan display and refusals (TX-7, TX-8) -----------------------------


def _compiled(repository: Path, block: str | None, *, config: str | None = None):
    head = git(repository, "rev-parse", "HEAD")
    text = robust_request_text(head) if block is None else robust_request_text(head) + block
    request = consumer_request_from_yaml(text)
    consumer = consumer_config_from_yaml(config or config_text())
    compiled = compile_commission(request, consumer, repository=repository)
    envelope = resolve_execution(consumer, {}, compiled.phase_roles)
    return request, consumer, compiled, envelope


_BUBBLEWRAP = config_text() + "boundary: bubblewrap\n"


def test_without_the_key_the_plan_shows_nothing_and_its_output_is_unchanged(repository):
    request, consumer, compiled, envelope = _compiled(repository, None, config=_BUBBLEWRAP)
    assert plan_module.context_view_report(repository, compiled, envelope.configuration) is None
    assert plan_module.render_context_view_lines(None) == []
    task = plan_module.TaskDocument("t", "b", "a", "w", "e", "")
    common = dict(task=task, request=request, config=consumer, compiled=compiled, envelope=envelope)
    assert plan_module.render_plan_summary(**common) == plan_module.render_plan_summary(**common, context_view=None)
    assert "context_view" not in plan_module.render_plan_summary(**common)


def test_the_plan_shows_each_phases_view_its_exceptions_and_the_guarantee(repository):
    _seed_reviews(repository)
    request, consumer, compiled, envelope = _compiled(
        repository, A2_VIEW + "  - {path: checks, state: hidden, phases: [implement], reason: not needed}\n",
        config=_BUBBLEWRAP)
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal is None
    assert plan_module.render_context_view_lines(report) == [
        "context_view by phase (Commission; enforced under bubblewrap):",
        '  implement: hidden checks ("not needed"); git_read: inactive for this phase',
        '  broad_review: hidden docs/reviews ("earlier verdicts must not anchor this independent review"); '
        "visible docs/reviews/README.md; exceptions: docs/reviews/README.md (visible), "
        "docs/reviews/broad.md (writable, created); git_read: inactive for this phase",
        "  correct: none",
        '  focused_review: hidden docs/reviews ("earlier verdicts must not anchor this independent review"); '
        "visible docs/reviews/README.md; exceptions: docs/reviews/README.md (visible), "
        "docs/reviews/focused.md (writable, created); git_read: inactive for this phase",
        plan_module.HIDDEN_GUARANTEE,
    ]
    for word in ("confidential", "secret", "inaccessible"):
        assert word not in " ".join(report.lines).lower()
    summary = plan_module.render_plan_summary(
        task=plan_module.TaskDocument("t", "b", "a", "w", "e", ""), request=request, config=consumer,
        compiled=compiled, envelope=envelope, context_view=report)
    assert "context_view by phase (Commission; enforced under bubblewrap):" in summary


@pytest.mark.parametrize(("block", "config", "name", "path", "phase"), [
    (A2_VIEW, config_text(), CONTEXT_VIEW_REQUIRES_BUBBLEWRAP, "docs/reviews", "broad_review"),
    (A2_VIEW, _BUBBLEWRAP + "git_read: {phases: [focused_review]}\n", HIDDEN_PATH_READABLE_THROUGH_GIT_READ,
     "docs/reviews", "focused_review"),
    ("context_view:\n  - {path: docs/absent, state: retrievable, phases: [correct]}\n", _BUBBLEWRAP,
     VIEW_PATH_ABSENT, "docs/absent", "correct"),
    ("context_view:\n  - {path: docs/absent, state: hidden}\n", _BUBBLEWRAP, VIEW_PATH_ABSENT, "docs/absent",
     "implement"),
    ("context_view:\n  - {path: src, state: hidden, phases: [implement]}\n", _BUBBLEWRAP,
     VIEW_DECLARATION_INSIDE_WRITE_GRANT, "src", "implement"),
])
def test_the_plan_refuses_by_name_with_path_and_phase(repository, block, config, name, path, phase):
    _seed_reviews(repository)
    _, _, compiled, envelope = _compiled(repository, block, config=config)
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal.startswith(f"context_view refused: {name}: context_view path {path} for phase {phase}: ")
    assert any(line.startswith(f"  {phase}: REFUSED: {name}: context_view path {path} for phase {phase}")
               for line in report.lines)
    assert plan_module.HIDDEN_GUARANTEE not in report.lines


def test_a_symlinked_path_is_refused_as_not_supported(repository):
    os.symlink("src", repository / "src-link")
    git(repository, "add", ".")
    git(repository, "commit", "-q", "-m", "test: a symlink")
    _, _, compiled, envelope = _compiled(
        repository, "context_view:\n  - {path: src-link, state: hidden}\n", config=_BUBBLEWRAP)
    report = plan_module.context_view_report(repository, compiled, envelope.configuration)
    assert report.refusal.startswith(f"context_view refused: {VIEW_PATH_NOT_SUPPORTED}: context_view path src-link "
                                     "for phase implement: the path is or passes through a symlink (src-link)")
