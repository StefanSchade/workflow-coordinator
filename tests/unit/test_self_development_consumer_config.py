"""BP7 C1: the committed self-development Consumer Config and its guidance.

``.wfc/config.yaml`` and ``.wfc/governance/repository-policy.md`` are
maintainer-owned baseline inputs (not Worker scope); this module only verifies
them against the real parser, per the BP7 cutover plan's C1 acceptance
(``docs/cold_storage/backlog/post-0.1.0b1/beta1_bp7_cutover_plan.adoc``, <<config-recommendation>> and
<<sequence>> C1). Every assertion below names an exact committed value so a
change to that value -- not just a missing block -- fails the test.

The committed configuration is now format 2. The historical format-1 input
is retained as a fixture for the migration and refusal checks; the live config
is checked separately against the maintainer-authorized phase-independent
Sonnet default and unchanged non-execution settings.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from workflow_coordinator import commissioning
from workflow_coordinator.commissioning import CommissionError
from workflow_coordinator.frontdoor.config import (
    EvidenceSettings,
    consumer_config_from_yaml,
    resolve_evidence,
    resolve_execution,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CONFIG_PATH = _REPO_ROOT / ".wfc" / "config.yaml"
_GUIDANCE_PATH = _REPO_ROOT / ".wfc" / "governance" / "repository-policy.md"

LEGACY_CONFIG_TEXT = 'schema_version: 1\nrepository_name: workflow-coordinator\ngovernance_dir: .wfc/governance\nwork_item_scope_ceiling:\n  - src\n  - tests\n  - scripts\n  - docs\n  - README.md\n  - pyproject.toml\n  - Makefile\n  - project_memory/canonical/concerns.json\n  - project_memory/canonical/concern_events.json\n  - project_memory/canonical/concern_event_xrefs.json\n  - project_memory/canonical/decisions.json\n  - examples/consumer-demo\nmax_autonomous_hops: 32\ndefault_execution:\n  worker:\n    adapter: claude_cli\n    model: claude-sonnet-5\n    reasoning: high\n  independent_reviewer:\n    adapter: claude_cli\n    model: claude-opus-5\n    reasoning: high\nevidence:\n  repository: ../workflow-coordinator-run-evidence\n  raw: commit\n'

# The proposed migration of the committed file, value for value: the format
# number, one role-free default binding replacing the two role entries, and
# the per-phase review choice the role map could not express. Every other key
# is carried over verbatim.
MIGRATED_CONFIG_TEXT = """schema_version: 2
repository_name: workflow-coordinator
governance_dir: .wfc/governance
work_item_scope_ceiling:
  - src
  - tests
  - scripts
  - docs
  - README.md
  - pyproject.toml
  - Makefile
  - project_memory/canonical/concerns.json
  - project_memory/canonical/concern_events.json
  - project_memory/canonical/concern_event_xrefs.json
  - project_memory/canonical/decisions.json
  - examples/consumer-demo
max_autonomous_hops: 32
default_execution:
  adapter: claude_cli
  model: claude-sonnet-5
  reasoning: high
phase_execution:
  broad_review: {model: claude-opus-5}
  focused_review: {model: claude-opus-5}
evidence:
  repository: ../workflow-coordinator-run-evidence
  raw: commit
"""


def _load_config():
    return consumer_config_from_yaml(MIGRATED_CONFIG_TEXT)


def test_legacy_config_is_the_retired_format_and_names_its_migration():
    """Measured on the historical fixture: it is refused, by format number,
    with the migration -- never silently reinterpreted under phase-only
    rules. Migrating it is the maintainer's own commit."""

    with pytest.raises(CommissionError) as error:
        consumer_config_from_yaml(LEGACY_CONFIG_TEXT)
    message = str(error.value)
    assert "schema_version 1 is the retired role-keyed execution format" in message
    assert "this Runtime supports format 2 only" in message
    assert "execution selection is phase-only" in message


# The only three keys the migration is allowed to touch.
_EXECUTION_KEYS = frozenset({"schema_version", "default_execution", "phase_execution"})


def test_the_proposed_migration_changes_only_the_execution_keys():
    """Measured against the historical fixture, so the example remains stable
    while the every-value assertions below read the proposal: strip the three
    execution keys and the two texts must describe the identical config."""

    committed = yaml.safe_load(LEGACY_CONFIG_TEXT)
    proposed = yaml.safe_load(MIGRATED_CONFIG_TEXT)
    assert committed["schema_version"] == 1 and proposed["schema_version"] == 2
    assert "phase_execution" not in committed
    assert {key: value for key, value in committed.items() if key not in _EXECUTION_KEYS} == {
        key: value for key, value in proposed.items() if key not in _EXECUTION_KEYS
    }


def test_the_proposed_migration_preserves_every_committed_effective_binding():
    """No silent alteration of a human-authorized binding: for every phase
    ``robust@v1`` executes, the migrated config resolves to exactly the
    binding the committed role map gave that phase's role. The migration is a
    re-expression, not a re-decision -- which is why it is safe for the
    maintainer to apply in one commit."""

    committed_roles = yaml.safe_load(LEGACY_CONFIG_TEXT)["default_execution"]
    template = commissioning._consumer_program_template("robust", "v1")
    phase_roles = {name: phase["role"] for name, phase in template["phases"].items()}
    # Every executing phase of the program, from the program itself.
    phases = tuple(name for name in phase_roles if name in {
        "implement", "broad_review", "correct", "focused_review",
    })
    assert set(phases) == {"implement", "broad_review", "correct", "focused_review"}

    bindings = resolve_execution(_load_config(), {}, phases).configuration.phase_bindings
    for name in phases:
        expected = committed_roles[phase_roles[name]]
        assert {
            "adapter": bindings[name].adapter,
            "model": bindings[name].model,
            "reasoning": bindings[name].reasoning,
        } == expected, name


def test_committed_config_matches_authorized_migration():
    committed = yaml.safe_load(_CONFIG_PATH.read_text(encoding="utf-8"))
    legacy = yaml.safe_load(LEGACY_CONFIG_TEXT)
    assert committed["schema_version"] == 2
    assert committed["default_execution"] == {
        "adapter": "claude_cli", "model": "claude-sonnet-5", "reasoning": "high",
    }
    assert "phase_execution" not in committed
    # 2026-12-23: the maintainer added `boundary` and `development_environment`
    # after the migration; they are not part of what the migration re-expressed.
    _later = _EXECUTION_KEYS | {"boundary", "development_environment"}
    assert {k: v for k, v in committed.items() if k not in _later} == {
        k: v for k, v in legacy.items() if k not in _EXECUTION_KEYS
    }
    consumer_config_from_yaml(_CONFIG_PATH.read_text(encoding="utf-8"))


def test_proposed_migration_parses_without_error():
    config = _load_config()
    assert config.schema_version == 2


def test_proposed_migration_keeps_repository_name_and_governance_dir():
    config = _load_config()
    assert config.repository_name == "workflow-coordinator"
    assert config.governance_dir == ".wfc/governance"


def test_proposed_migration_keeps_scope_ceiling_and_hop_limit():
    config = _load_config()
    assert config.work_item_scope_ceiling == (
        "src", "tests", "scripts", "docs", "README.md", "pyproject.toml", "Makefile",
        "project_memory/canonical/concerns.json", "project_memory/canonical/concern_events.json", "project_memory/canonical/concern_event_xrefs.json", "project_memory/canonical/decisions.json",
        "examples/consumer-demo",
    )
    assert config.max_autonomous_hops == 32


def test_proposed_migration_binds_execution_by_phase_only():
    config = _load_config()
    assert config.default_execution == {
        "adapter": "claude_cli", "model": "claude-sonnet-5", "reasoning": "high",
    }
    assert config.phase_execution == {
        "broad_review": {"model": "claude-opus-5"},
        "focused_review": {"model": "claude-opus-5"},
    }
    # Resolved against robust@v1's executing phases: the Worker phases keep
    # the default model and both review phases take the reviewing one, with
    # no role anywhere in the resolution.
    envelope = resolve_execution(
        config, {}, ("implement", "broad_review", "correct", "focused_review"),
    )
    assert {
        phase: binding.model for phase, binding in envelope.configuration.phase_bindings.items()
    } == {
        "implement": "claude-sonnet-5", "correct": "claude-sonnet-5",
        "broad_review": "claude-opus-5", "focused_review": "claude-opus-5",
    }


def test_resolve_evidence_resolves_to_the_sibling_evidence_repository_with_commit_raw():
    config = _load_config()
    repository_root = Path("/payload/workflow-coordinator")
    # Pure function: an absent HOME/XDG_DATA_HOME must not matter, since the
    # committed config always names an explicit, non-default evidence block.
    settings = resolve_evidence(config, repository_root, {})
    assert settings == EvidenceSettings(
        path=repository_root.parent / "workflow-coordinator-run-evidence",
        raw="commit",
    )


@pytest.mark.parametrize("text", [MIGRATED_CONFIG_TEXT, None])
def test_config_text_contains_no_absolute_or_home_path(text):
    text = _CONFIG_PATH.read_text(encoding="utf-8") if text is None else text
    assert "/home/" not in text
    for line in text.splitlines():
        value = line.split(":", 1)[-1].strip().strip("'\"")
        assert not value.startswith("/"), f"absolute path value in config: {line!r}"


def test_committed_guidance_document_exists_and_is_non_empty():
    assert _GUIDANCE_PATH.is_file()
    assert _GUIDANCE_PATH.read_text(encoding="utf-8").strip() != ""
