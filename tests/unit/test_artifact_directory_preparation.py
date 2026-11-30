"""The trusted pre-dispatch preparation of a declared durable artifact's
parent directories (WI-WFC-BETA2-RAD-001,
``docs/backlog/BUG-WFC-CLAUDE-REVIEWER-NEW-ARTIFACT-DIRECTORY.adoc``).

Claude Code's headless permission layer can deny a compound shell write that
contains ``mkdir``, and a reviewer can then report the artifact as written
anyway. The correction is that WFC itself prepares -- deterministically,
before the provider runs -- exactly the missing parent directories of the
executing phase's own already-authorized artifact paths. These cases hold the
safety properties of that preparation at the launcher seam: own-phase-only
inputs, no content, no grant, no escape, idempotence, and a derived grant that
only ever gets narrower. The operator-level and dispatch-level counterparts
are in ``tests/unit/test_execution_boundary_dispatch_preflight.py``,
``tests/unit/test_operator.py`` and
``tests/integration/test_execution_boundary_dispatch.py``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from workflow_coordinator.execution_boundary import BoundaryConfigurationError
from workflow_coordinator.execution_launcher import (
    ArtifactDirectoryPlan,
    ArtifactDirectoryPreparationError,
    _materialize_artifact_directories,
    derive_boundary_grant,
    plan_artifact_directories,
    prepare_artifact_directories,
    validate_grant,
)


def _repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repo"
    (repository / ".git").mkdir(parents=True)
    (repository / "docs").mkdir()
    (repository / "docs" / "existing_record.adoc").write_text("a prior record\n")
    return repository


def _entries(repository: Path) -> list[str]:
    return sorted(
        str(path.relative_to(repository)) for path in repository.rglob("*")
        if ".git" not in path.relative_to(repository).parts
    )


def test_one_missing_parent_level_is_prepared_as_an_empty_directory(tmp_path: Path):
    """The reported failure constellation at the seam: the declared review
    artifact's directory does not exist, so the directory -- and only the
    directory -- is created. The artifact itself must stay absent, or the
    provider could never write it as a file."""
    repository = _repository(tmp_path)
    created = prepare_artifact_directories(
        repository=repository,
        authorized_scope=("docs/reviews/broad.adoc",),
        artifact_paths=("docs/reviews/broad.adoc",),
    )
    assert created == ("docs/reviews",)
    assert (repository / "docs" / "reviews").is_dir()
    assert not (repository / "docs" / "reviews").is_symlink()
    assert list((repository / "docs" / "reviews").iterdir()) == []
    assert not (repository / "docs" / "reviews" / "broad.adoc").exists()


def test_several_missing_parent_levels_are_prepared_outermost_first(tmp_path: Path):
    repository = _repository(tmp_path)
    created = prepare_artifact_directories(
        repository=repository,
        authorized_scope=("docs",),
        artifact_paths=("docs/reviews/2026/q4/broad.adoc",),
    )
    assert created == ("docs/reviews", "docs/reviews/2026", "docs/reviews/2026/q4")
    assert (repository / "docs" / "reviews" / "2026" / "q4").is_dir()
    assert not (repository / "docs" / "reviews" / "2026" / "q4" / "broad.adoc").exists()


def test_a_missing_top_level_parent_is_prepared_without_granting_the_repository_root(tmp_path: Path):
    """The degenerate depth: the artifact's only missing parent is a
    top-level directory. It is prepared as that directory alone; the
    repository root itself is never the prepared or granted path."""
    repository = _repository(tmp_path)
    created = prepare_artifact_directories(
        repository=repository,
        authorized_scope=("reviews/broad.adoc",),
        artifact_paths=("reviews/broad.adoc",),
    )
    assert created == ("reviews",)
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=repository,
        authorized_scope=("reviews/broad.adoc",), artifact_paths=("reviews/broad.adoc",),
    )
    assert grant.writable_repository_paths == ("reviews",)


def test_an_artifact_directly_at_the_repository_root_needs_and_gets_no_preparation(tmp_path: Path):
    repository = _repository(tmp_path)
    before = _entries(repository)
    assert prepare_artifact_directories(
        repository=repository, authorized_scope=("REVIEW.adoc",), artifact_paths=("REVIEW.adoc",),
    ) == ()
    assert _entries(repository) == before


def test_an_existing_parent_directory_is_left_exactly_as_it_is(tmp_path: Path):
    repository = _repository(tmp_path)
    (repository / "docs" / "reviews").mkdir()
    (repository / "docs" / "reviews" / "older.adoc").write_text("an older review\n")
    mode = (repository / "docs" / "reviews").stat().st_mode
    assert prepare_artifact_directories(
        repository=repository,
        authorized_scope=("docs/reviews/broad.adoc",),
        artifact_paths=("docs/reviews/broad.adoc",),
    ) == ()
    assert (repository / "docs" / "reviews").stat().st_mode == mode
    assert (repository / "docs" / "reviews" / "older.adoc").read_text() == "an older review\n"


@pytest.mark.parametrize("kind", ("file", "symlink", "directory"))
def test_an_artifact_path_that_already_exists_is_never_touched(tmp_path: Path, kind: str):
    """The update path: a repeated review writes over its existing artifact.
    Whatever is already at the artifact path -- a file, a symlink, even a
    directory -- is neither created, replaced nor followed here."""
    repository = _repository(tmp_path)
    (repository / "docs" / "reviews").mkdir()
    artifact = repository / "docs" / "reviews" / "broad.adoc"
    elsewhere = repository / "docs" / "target.adoc"
    elsewhere.write_text("the symlink target\n")
    if kind == "file":
        artifact.write_text("the previous review\n")
    elif kind == "symlink":
        artifact.symlink_to(elsewhere)
    else:
        artifact.mkdir()
    before = _entries(repository)
    assert prepare_artifact_directories(
        repository=repository,
        authorized_scope=("docs/reviews/broad.adoc",),
        artifact_paths=("docs/reviews/broad.adoc",),
    ) == ()
    assert _entries(repository) == before
    assert elsewhere.read_text() == "the symlink target\n"
    if kind == "file":
        assert artifact.read_text() == "the previous review\n"
    elif kind == "symlink":
        assert artifact.is_symlink()
    else:
        assert artifact.is_dir()


def test_preparation_is_idempotent_across_a_retry_and_a_shared_new_directory(tmp_path: Path):
    """A retried invocation, or a second artifact below the same new
    directory, must neither fail nor report a second creation."""
    repository = _repository(tmp_path)
    artifacts = ("docs/reviews/broad.adoc", "docs/reviews/focused/notes.adoc")
    first = prepare_artifact_directories(
        repository=repository, authorized_scope=("docs",), artifact_paths=artifacts,
    )
    assert first == ("docs/reviews", "docs/reviews/focused")
    second = prepare_artifact_directories(
        repository=repository, authorized_scope=("docs",), artifact_paths=artifacts,
    )
    assert second == ()
    assert sorted(p.name for p in (repository / "docs" / "reviews").iterdir()) == ["focused"]
    assert list((repository / "docs" / "reviews" / "focused").iterdir()) == []


def test_no_artifact_paths_means_no_filesystem_effect_at_all(tmp_path: Path):
    """The Worker-Hop property at this seam: an empty artifact set prepares
    nothing, whatever the authorized scope says."""
    repository = _repository(tmp_path)
    before = _entries(repository)
    assert prepare_artifact_directories(
        repository=repository, authorized_scope=("docs", "src/lib.rs"), artifact_paths=(),
    ) == ()
    assert _entries(repository) == before


def test_an_artifact_outside_the_executing_phases_authorized_scope_is_refused(tmp_path: Path):
    """No implicit widening of the Commission scope: the preparation accepts
    only artifact paths the executing phase is already authorized to write,
    and never derives authority from the artifact declaration alone."""
    repository = _repository(tmp_path)
    with pytest.raises(ArtifactDirectoryPreparationError, match="authorized scope"):
        prepare_artifact_directories(
            repository=repository,
            authorized_scope=("src",),
            artifact_paths=("docs/reviews/broad.adoc",),
        )
    assert not (repository / "docs" / "reviews").exists()


@pytest.mark.parametrize("constellation", (
    "symlinked-ancestor", "parent-traversal", "inner-traversal", "absolute", "empty",
    "git-administration", "file-in-place-of-directory", "symlink-in-place-of-directory",
))
def test_every_escape_attempt_is_refused_by_name_and_changes_nothing(tmp_path: Path, constellation: str):
    """Each hostile or unpreparable constellation is refused by name before
    anything is created, and neither the repository nor the symlink target
    outside it is changed."""
    repository = _repository(tmp_path)
    outside = tmp_path / "outside-tree"
    outside.mkdir()
    (outside / "sentinel.txt").write_text("outside the repository\n")
    artifact, scope = {
        "symlinked-ancestor": ("docs/reviews/broad.adoc", ("docs/reviews/broad.adoc",)),
        "parent-traversal": ("../outside-tree/broad.adoc", ("docs",)),
        "inner-traversal": ("docs/../../outside-tree/broad.adoc", ("docs",)),
        "absolute": (f"{outside}/broad.adoc", ("docs",)),
        "empty": ("", ("docs",)),
        "git-administration": (".git/hooks/broad.adoc", (".git",)),
        "file-in-place-of-directory": ("docs/reviews/broad.adoc", ("docs",)),
        "symlink-in-place-of-directory": ("docs/reviews/broad.adoc", ("docs",)),
    }[constellation]
    if constellation == "symlinked-ancestor":
        (repository / "docs" / "reviews").symlink_to(outside, target_is_directory=True)
    elif constellation == "file-in-place-of-directory":
        (repository / "docs" / "reviews").write_text("a file, not a directory\n")
    elif constellation == "symlink-in-place-of-directory":
        (repository / "docs" / "reviews").symlink_to(outside, target_is_directory=True)
    before = _entries(repository)
    outside_before = sorted(str(path.relative_to(outside)) for path in outside.rglob("*"))
    with pytest.raises(BoundaryConfigurationError):
        prepare_artifact_directories(
            repository=repository, authorized_scope=scope, artifact_paths=(artifact,),
        )
    assert _entries(repository) == before
    assert sorted(str(path.relative_to(outside)) for path in outside.rglob("*")) == outside_before
    assert (outside / "sentinel.txt").read_text() == "outside the repository\n"


def test_nothing_is_created_when_any_one_artifact_path_is_unpreparable(tmp_path: Path):
    """The whole read-only plan is built before the first directory exists,
    so a Hop whose artifact set contains one unpreparable path leaves the
    checkout exactly as it was -- not a partially prepared tree."""
    repository = _repository(tmp_path)
    # Deliberately sorts *after* the preparable artifact, so the refusal can
    # only come before any creation if the whole plan is built first.
    (repository / "docs" / "zblocked").write_text("a file, not a directory\n")
    before = _entries(repository)
    with pytest.raises(ArtifactDirectoryPreparationError):
        prepare_artifact_directories(
            repository=repository, authorized_scope=("docs",),
            artifact_paths=("docs/reviews/broad.adoc", "docs/zblocked/focused.adoc"),
        )
    assert _entries(repository) == before


def test_the_plan_itself_creates_nothing(tmp_path: Path):
    repository = _repository(tmp_path)
    before = _entries(repository)
    plans = plan_artifact_directories(
        repository=repository, authorized_scope=("docs",),
        artifact_paths=("docs/reviews/broad.adoc", "docs/existing_record.adoc", "docs/next.adoc"),
    )
    assert [(plan.artifact, plan.anchor, plan.missing_directories) for plan in plans] == [
        ("docs/reviews/broad.adoc", "docs", ("docs/reviews",)),
    ]
    assert _entries(repository) == before


@pytest.mark.parametrize("substituted", ("symlink", "file"))
def test_a_component_substituted_between_the_plan_and_the_creation_is_refused(
    tmp_path: Path, substituted: str,
):
    """The preparation descends from the plan's anchor with
    ``O_DIRECTORY | O_NOFOLLOW`` directory descriptors, so a component
    swapped in after the read-only plan was taken cannot redirect it. Driven
    directly against the materialisation step, which is the only way to
    occupy that window deterministically."""
    repository = _repository(tmp_path)
    outside = tmp_path / "outside-tree"
    outside.mkdir()
    if substituted == "symlink":
        (repository / "docs" / "reviews").symlink_to(outside, target_is_directory=True)
    else:
        (repository / "docs" / "reviews").write_text("a file\n")
    plan = ArtifactDirectoryPlan("docs/reviews/broad.adoc", "docs", ("docs/reviews",))
    with pytest.raises(ArtifactDirectoryPreparationError, match="not a real directory"):
        _materialize_artifact_directories(repository, plan)
    assert list(outside.iterdir()) == []


def test_a_symlinked_anchor_is_refused_when_the_descriptor_is_opened(tmp_path: Path):
    """The same window one level up: the plan's anchor itself replaced by a
    symlink is refused by ``O_NOFOLLOW``, never followed out of the
    repository."""
    repository = _repository(tmp_path)
    outside = tmp_path / "outside-tree"
    outside.mkdir()
    (repository / "linked").symlink_to(outside, target_is_directory=True)
    plan = ArtifactDirectoryPlan("linked/reviews/broad.adoc", "linked", ("linked/reviews",))
    with pytest.raises(ArtifactDirectoryPreparationError, match="cannot be opened"):
        _materialize_artifact_directories(repository, plan)
    assert list(outside.iterdir()) == []


def test_the_grant_derived_after_preparation_is_narrower_and_never_wider(tmp_path: Path):
    """Why the Coordinator prepares *before* deriving the grant: an absent
    declared artifact resolves to its nearest existing ancestor directory, so
    with the directory prepared the writable grant is the artifact's own
    parent instead of a higher ancestor. The preparation can therefore only
    narrow a grant, never widen one."""
    repository = _repository(tmp_path)
    scope = ("docs/reviews/broad.adoc",)
    without = derive_boundary_grant(
        mode="bubblewrap", repository=repository, authorized_scope=scope, artifact_paths=scope,
    )
    assert without.writable_repository_paths == ("docs",)
    prepare_artifact_directories(
        repository=repository, authorized_scope=scope, artifact_paths=scope,
    )
    with_preparation = derive_boundary_grant(
        mode="bubblewrap", repository=repository, authorized_scope=scope, artifact_paths=scope,
    )
    assert with_preparation.writable_repository_paths == ("docs/reviews",)
    assert with_preparation.creatable_repository_paths == ()


def test_a_grant_validated_before_the_preparation_stays_valid_and_unchanged(tmp_path: Path):
    """The ordering's other direction, stated as a property rather than a
    preference: even a grant derived and validated against the checkout as it
    was before the preparation remains validatable afterwards, and still
    names exactly the same writable path -- the prepared empty directory adds
    no mount and no grant."""
    repository = _repository(tmp_path)
    scope = ("docs/reviews/broad.adoc",)
    grant = derive_boundary_grant(
        mode="bubblewrap", repository=repository, authorized_scope=scope, artifact_paths=scope,
    )
    before = validate_grant(grant)
    prepare_artifact_directories(
        repository=repository, authorized_scope=scope, artifact_paths=scope,
    )
    after = validate_grant(grant)
    assert after.mounts == before.mounts
    assert [mount.source for mount in after.mounts if mount.source is not None] == [repository / "docs"]
    assert after.creatable == ()


def test_direct_mode_needs_no_grant_and_gets_only_empty_directory_structure(tmp_path: Path):
    """Under ``direct`` there is no private projection and no writable
    grant at all: the preparation is the same operation, in the Run's own
    checkout, which is the provider's workspace by definition. It still
    creates nothing but empty directories and no content."""
    repository = _repository(tmp_path)
    scope = ("docs/reviews/broad.adoc",)
    created = prepare_artifact_directories(
        repository=repository, authorized_scope=scope, artifact_paths=scope,
    )
    grant = derive_boundary_grant(
        mode="direct", repository=repository, authorized_scope=scope, artifact_paths=scope,
    )
    assert created == ("docs/reviews",)
    assert grant.writable_repository_paths == ()
    assert grant.creatable_repository_paths == ()
    assert _entries(repository) == ["docs", "docs/existing_record.adoc", "docs/reviews"]
    assert list((repository / "docs" / "reviews").iterdir()) == []
