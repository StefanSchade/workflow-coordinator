"""The authorized implementation identity is separate from source-commit provenance.

BUG-WFC-SAME-RUN-RESUME-REFUSED-BY-MOVING-SOURCE-COMMIT-IN-SELF-DEVELOPMENT:
``implementation_identity()`` keeps recording ``source_commit`` (where the
bytes came from), but only the version, the implementation tree digest and the
resource digests authorize anything, and ``same_authorized_implementation`` is
the one pure comparison for them. The lifecycle-level behaviour (preview and
resume agreeing) is pinned in ``test_mechanical_recovery_lifecycle.py`` and
``test_lifecycle_controller.py``; this module pins the comparison itself and
the compatibility of records written before the separation.
"""

from __future__ import annotations

import json

import pytest

from workflow_coordinator import implementation_identity as identity

TREE = "1" * 64
RESOURCES = {"agent_operating_contract_v7.txt": "a" * 64, "roles/worker.txt": "b" * 64}

# The shape every journal and archive written before the separation holds: the
# four keys of ``implementation_identity()``, ``source_commit`` included.
OLD_RECORD = {
    "version": "0.1.0b4", "source_commit": "c" * 40,
    "implementation_tree_sha256": TREE, "resources": RESOURCES,
}


def record(**changes):
    return {**OLD_RECORD, **changes}


def test_the_authorization_relevant_fields_exclude_source_commit():
    assert set(identity.AUTHORIZATION_IDENTITY_FIELDS) == {"version", "implementation_tree_sha256", "resources"}
    assert "source_commit" not in identity.AUTHORIZATION_IDENTITY_FIELDS


def test_the_identity_record_still_carries_source_commit_as_provenance():
    live = identity.implementation_identity()
    assert set(live) == {"version", "source_commit", "implementation_tree_sha256", "resources"}
    assert live["source_commit"] is None or len(live["source_commit"]) == 40


def test_an_identical_record_is_the_same_implementation():
    assert identity.same_authorized_implementation(record(), record())
    live = identity.implementation_identity()
    assert identity.same_authorized_implementation(live, live)


@pytest.mark.parametrize("moved", ["d" * 40, None])
def test_a_moved_source_commit_alone_is_the_same_implementation(moved):
    assert identity.same_authorized_implementation(record(), record(source_commit=moved))
    assert identity.same_authorized_implementation(record(source_commit=moved), record())


def test_a_changed_tree_digest_is_a_different_implementation():
    assert not identity.same_authorized_implementation(record(), record(implementation_tree_sha256="2" * 64))


def test_a_changed_resource_digest_is_a_different_implementation():
    changed = {**RESOURCES, "roles/worker.txt": "e" * 64}
    assert not identity.same_authorized_implementation(record(), record(resources=changed))
    removed = {"roles/worker.txt": RESOURCES["roles/worker.txt"]}
    assert not identity.same_authorized_implementation(record(), record(resources=removed))


def test_a_changed_version_is_a_different_implementation():
    assert not identity.same_authorized_implementation(record(), record(version="0.1.0b5"))


@pytest.mark.parametrize("field", ["version", "implementation_tree_sha256", "resources"])
def test_a_change_is_not_masked_by_a_moved_source_commit(field):
    other = {"version": "0.1.0b5", "implementation_tree_sha256": "2" * 64, "resources": {}}[field]
    assert not identity.same_authorized_implementation(record(), record(source_commit="d" * 40, **{field: other}))


def test_an_old_format_record_round_trips_through_json_and_compares_with_a_current_one():
    """A journal/archive record is JSON on disk; a record written before the
    separation compares with today's record by the new comparison alone."""
    stored = json.loads(json.dumps(OLD_RECORD))
    assert identity.same_authorized_implementation(stored, record(source_commit="d" * 40))
    assert identity.same_authorized_implementation(stored, record(source_commit=None))


def test_a_record_without_source_commit_and_one_with_unknown_keys_still_compare():
    oldest = {key: value for key, value in OLD_RECORD.items() if key != "source_commit"}
    assert identity.same_authorized_implementation(oldest, OLD_RECORD)
    assert identity.same_authorized_implementation(OLD_RECORD, {**OLD_RECORD, "future_provenance": "x"})


@pytest.mark.parametrize("field", ["version", "implementation_tree_sha256", "resources"])
def test_a_record_missing_an_authorization_field_is_never_the_same(field):
    incomplete = {key: value for key, value in OLD_RECORD.items() if key != field}
    assert not identity.same_authorized_implementation(incomplete, OLD_RECORD)
    assert not identity.same_authorized_implementation(OLD_RECORD, incomplete)
    assert not identity.same_authorized_implementation(incomplete, incomplete)


@pytest.mark.parametrize("other", [None, "0" * 64, [], ["version"], 0])
def test_a_record_that_is_not_a_mapping_is_never_the_same(other):
    assert not identity.same_authorized_implementation(other, OLD_RECORD)
    assert not identity.same_authorized_implementation(OLD_RECORD, other)
    assert not identity.same_authorized_implementation(other, other)


def test_the_comparison_does_not_mutate_either_record():
    first, second = record(), record(source_commit="d" * 40)
    before = json.dumps([first, second], sort_keys=True)
    identity.same_authorized_implementation(first, second)
    assert json.dumps([first, second], sort_keys=True) == before
