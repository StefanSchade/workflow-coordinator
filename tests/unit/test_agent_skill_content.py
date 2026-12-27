"""Content lint and drift guards for the packaged wfc Agent Skill (S1).

Every check here is static: it reads the four packaged Markdown files and
compares them against this tree's own real CLI, EXIT_CODES and VERSION --
never against memory or a separately maintained copy.
"""

from __future__ import annotations

import contextlib
import io
import re
import shlex
import stat
from dataclasses import fields
from pathlib import Path

import pytest
import yaml

from workflow_coordinator.frontdoor.cli import main as cli_main
from workflow_coordinator.frontdoor.lifecycle import EXIT_CODES
from workflow_coordinator.implementation_identity import VERSION

ROOT = Path(__file__).resolve().parents[2]
SKILL_ROOT = ROOT / "src/workflow_coordinator/agent_skill/wfc"
SKILL_FILE = SKILL_ROOT / "SKILL.md"
REFERENCE_FILES = sorted((SKILL_ROOT / "references").glob("*.md"))
ALL_SKILL_FILES = (SKILL_FILE, *REFERENCE_FILES)

PORTABLE_FRONTMATTER_KEYS = {"name", "description", "license", "compatibility", "metadata"}
WORKER_REVIEWER_EXCLUSION = "Not for use inside a WFC Worker or Reviewer Hop."
FORBIDDEN_SNIPPETS = ("$ARGUMENTS", "${CLAUDE_SKILL_DIR}", "allowed-tools")
TOP_LEVEL_FLAG_COMBOS = ({"--version"}, {"--version", "--json"})

# Level-1 autonomy contract phrases (WI-WFC-LEVEL1-AUTONOMY-002): the
# delegated-mandate principle and the preserved boundaries must both survive
# in the skill text, not just in the Operator Manual it distils.
DELEGATED_AUTHORITY_PHRASE = "Delegated task authority persists across execution attempts"
DIAGNOSTIC_UNCERTAINTY_PHRASE = "is not, by itself, a reason to ask"
PRESERVED_BOUNDARY_PHRASES = (
    "a push, tag, publication or configuration",
    "Runtime promotion",
    "widening scope, authority, program or Hop budget",
    "discarding a branch, worktree, stash or preserved ref",
)
STOP_TABLE_HEADER = "| Classification(s) | You may, on your own | A human decides |"

# Per-reference line bounds. WI-WFC-DEPENDENCY-DISCOVERY-001 raised the single
# shared ceiling from 200 to 225 for setup.md's dependency-discovery guidance;
# WI-WFC-BOUNDARIES-SKILL-A2-001 made the bounds per file instead, because one
# file's need is not a reason to loosen the others. Only the two files that
# gained guidance move: setup.md to 247 (the three stacked tool policies) and
# commission.md to 229 (Git pinning, the governance read/write split, the
# optional qualification Commission). stops-and-evidence.md keeps the 225
# default and is nowhere near it. Each is a bound, not a target.
#
# WI-WFC-PHASE-MODEL-CHOICE-002 moves setup.md to 253: stating phase-only
# execution selection costs more than the role-keyed model it replaces (four
# precedence layers instead of three, the role/phase distinction, the retired
# format's refusal). Measured, not estimated, and only for the one file whose
# contract changed.
#
# WI-WFC-SKILL-AUTONOMY-FRICTION-004 moves commission.md to 236: generalizing
# scope discovery beyond moves/deletes to coupled callers and tests, stating
# that the escalation/CommitIntent reminder is necessary preparation and not a
# proven remedy, and clarifying that an already-given instruction settles a
# Hop-budget extension. setup.md is untouched by this Work Item.
#
# WI-WFC-PROVIDER-BOUNDARY-004 moves setup.md to 255: stating that an ordinary
# provider installation is covered automatically from the configured
# `--executable`, and that `WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS` names only
# a nonstandard one the Runtime cannot derive on its own. commission.md is
# untouched by this Work Item.
#
# WI-WFC-EVIDENCE-RECOVERY-S4-002 adds to commission.md (after the friction-004 change below, 244 in the merged tree): the new
# `robust@v2` program literal (self-repair route, pending inconclusive
# evidence) needs one `--program`/`--durable-artifact` line edit and one new
# paragraph in "Program and model choices"; measured, not estimated.
# The merged tree measures commission.md at 244 and setup.md at 255 lines.
DEFAULT_REFERENCE_LINE_LIMIT = 225
# ``commission.md``'s own bound rises by one line with
# WI-WFC-EVIDENCE-RECOVERY-FIXES-002 (feature review N7): saying that
# `robust@v2`'s reserved repair is a further *Hop* charged against the Hop
# budget costs one line in the program paragraph, which was rewrapped rather
# than padded. ``setup.md`` and the default bound are untouched.
#
# WI-WFC-CDX-S8-001 moves setup.md to 274 (the `development_environment` key,
# its consumer obligations and what `wfc plan`/`wfc run` show of it, and the
# per-phase override a committed phase binding needs) and commission.md to
# 256 (who runs the gates and the development commands, scoping the tests and
# fixtures that pin a digest, and the lockfile). Measured, not estimated.
# stops-and-evidence.md stays inside the default bound, which is untouched.
#
# WI-API-S2-001 moves setup.md to 283: one paragraph of nine lines (with its
# separating blank line) in *Execution bindings and adapters* for the `access`
# field, its cap, the key-file variable and its never-read/never-export rules
# (slice S2 of FTR-WFC-ANTHROPIC-API-ADAPTER). Measured, not estimated.
# commission.md and the default bound are untouched.
#
# WI-API-S5-001 moves setup.md to 290, commission.md to 257 and
# stops-and-evidence.md to 240 (a bound of its own, above the default): the API
# access facts of the documentation close-out of FTR-WFC-ANTHROPIC-API-ADAPTER
# (authority facts, the mixed-Run authentication rule, the Evidence repository
# prerequisite, reading the report's access lines and estimates, and the
# stated limits). Measured, not estimated.
#
# WI-SKL-001 (skill curation before the next Runtime promotion) raises all
# three, each to its measured size, because Git read and Context Sculpting had
# no room left (CX4b broad review, observation O4) and were compressed into
# one sentence each:
# * commission.md 257 -> 293: a section of its own for the Commission-side
#   `context_view` key -- that it has no `wfc plan`/`wfc request` flag, a
#   minimal YAML example (13 of the 36 lines), the three states with the
#   retrieval tools and committed-at-the-Hop-base reading, the named refusals,
#   the non-guarantees (task text as an information channel) and the
#   capability gaps CG-1 to CG-5. The details stay in the Operator Manual.
# * setup.md 290 -> 307: a section of its own for the Consumer Config key
#   `git_read` (replacing the one sentence in *Development resources*), and the
#   Codex `--executable`/authentication-path pairing that a wrong value turns
#   into a bare provider error in a charged Hop. The broad review's correction
#   then adds one line (307 -> 308): the pairing sentence is limited to Codex,
#   and one clause states that Claude's pre-dispatch authentication check
#   refuses such a mismatch by name, uncharged -- left unsaid, the sentence
#   was false for Claude. The surrounding paragraph is rewrapped, not padded.
# * stops-and-evidence.md 240 -> 249: the two sidecar start-verification stops,
#   the archived call logs as the record of tool use, and the
#   `refused_prelaunch` refusals that come before authorization and record no
#   lifecycle.
# Each remains a bound, not a target.
#
# WI-QW4-IMPL-001 (the execution boundary as an explicit repository setting)
# raises two of them, each to its measured size, for the required boundary
# guidance (see QW4_SKILL_ALLOWANCE below):
# * setup.md 308 -> 327: one paragraph of nineteen lines after the `wfc init`
#   description, for the `--boundary` choice, who decides it, and what choosing
#   `direct` means.
# * commission.md 293 -> 296: three lines of the boundary paragraph.
# stops-and-evidence.md and the default bound are untouched.
#
# WI-QW2-E0E1-001 (QW2 E0) raises one of them, to its measured size, for the
# consumer-level prevention of agent-written ignored state (see
# QW2_E0_TOTAL_ALLOWANCE below):
# * stops-and-evidence.md 248 -> 251: three lines in the ignored-state
#   paragraph.
#
# Beta-5 candidate B5-C4 (WI-B5C4-001) raises one of them, to its measured
# size, for one sentence on absent scope entries (see B5_C4_TOTAL_ALLOWANCE
# below):
# * commission.md 296 -> 297: the `--scope` paragraph was rewrapped, not
#   padded, at the file's own 100-column width, which absorbs all but one line
#   of the sentence. Holding it at 296 lines would need about 110 columns,
#   wider than any other prose line of the file, so the bound moves by that
#   one line instead.
# stops-and-evidence.md keeps 251 (the other B5-C4 element is a clause inside
# an existing table row, one line before and after) and setup.md is untouched.
REFERENCE_LINE_LIMITS = {"setup.md": 327, "commission.md": 297, "stops-and-evidence.md": 251}

# One subcommand invoker per real CLI dispatch branch (``frontdoor/cli.py``),
# so the drift guard runs each subcommand's own real argparse parser.
SUBCOMMAND_MAIN = {
    "init": lambda argv: cli_main(["init", *argv]),
    "plan": lambda argv: cli_main(["plan", *argv]),
    "prepare-checkout": lambda argv: cli_main(["prepare-checkout", *argv]),
    "request": lambda argv: cli_main(["request", *argv]),
    "archive": lambda argv: cli_main(["archive", *argv]),
    "audit": lambda argv: cli_main(["audit", *argv]),
    "report": lambda argv: cli_main(["report", *argv]),
    "run": lambda argv: cli_main(["run", *argv]),
    "resume": lambda argv: cli_main(["resume", *argv]),
    # O8, WI-WFC-BETA2-O8-001: the new `frontdoor/cli.py` dispatch branch, so
    # the drift guard below keeps covering every real subcommand the skill
    # may name -- and checks this one's own flags against its real argparse.
    "extend-budget": lambda argv: cli_main(["extend-budget", *argv]),
    "status": lambda argv: cli_main(["status", *argv]),
    "skill": lambda argv: cli_main(["skill", *argv]),
}

GITHUB_BLOB_RE = re.compile(
    r"^https://github\.com/StefanSchade/workflow-coordinator/blob/v([^/]+)/([^#]+)(?:#.*)?$"
)
MARKDOWN_LINK_RE = re.compile(r"\]\((https://[^)\s]+)\)")


def _normalized(text: str) -> str:
    """Collapse whitespace so a phrase can be matched across a line wrap."""
    return re.sub(r"\s+", " ", text)


def _parse_frontmatter(text: str) -> dict:
    assert text.startswith("---\n"), "SKILL.md must open with a YAML frontmatter block"
    end = text.index("\n---", 4)
    return yaml.safe_load(text[4:end])


def _skill_frontmatter() -> dict:
    return _parse_frontmatter(SKILL_FILE.read_text(encoding="utf-8"))


def _help_text(subcommand: str) -> str:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        try:
            SUBCOMMAND_MAIN[subcommand](["--help"])
        except SystemExit:
            pass
    return buffer.getvalue()


def _accepted_flags(subcommand: str) -> set[str]:
    return set(re.findall(r"--[a-zA-Z][a-zA-Z0-9-]*", _help_text(subcommand)))


def _fenced_shell_lines(text: str):
    in_fence = False
    lang = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if not in_fence:
                in_fence = True
                lang = stripped[3:].strip().lower()
            else:
                in_fence = False
                lang = None
            continue
        if in_fence:
            yield lang, line


def _logical_commands(text: str):
    """Join backslash-continued lines inside fenced shell/bash/sh/text blocks."""
    buffer: list[str] = []
    for lang, line in _fenced_shell_lines(text):
        if lang not in {"shell", "bash", "sh", "text"}:
            continue
        rstripped = line.rstrip()
        if rstripped.endswith("\\"):
            buffer.append(rstripped[:-1])
            continue
        buffer.append(rstripped)
        yield " ".join(buffer)
        buffer = []
    if buffer:
        yield " ".join(buffer)


def test_exactly_four_skill_files_and_none_executable():
    found = sorted(p for p in SKILL_ROOT.rglob("*") if p.is_file())
    assert found == sorted(ALL_SKILL_FILES)
    for path in found:
        mode = path.stat().st_mode
        assert not mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH), path


def test_no_forbidden_directories_or_files():
    names = {p.name for p in SKILL_ROOT.iterdir()}
    assert names == {"SKILL.md", "references"}
    for forbidden in ("scripts", "assets", "agents"):
        assert not (SKILL_ROOT / forbidden).exists()


@pytest.mark.parametrize("path", ALL_SKILL_FILES, ids=lambda p: p.name)
def test_no_forbidden_syntax(path):
    text = path.read_text(encoding="utf-8")
    for snippet in FORBIDDEN_SNIPPETS:
        assert snippet not in text, f"{path.name} contains forbidden syntax {snippet!r}"
    for lang, line in _fenced_shell_lines(text):
        assert not line.lstrip().startswith("!"), (
            f"{path.name} has an injection-style '!'-prefixed line in a fenced block"
        )


def test_frontmatter_parses_with_portable_keys_only():
    frontmatter = _skill_frontmatter()
    assert set(frontmatter) <= PORTABLE_FRONTMATTER_KEYS
    assert frontmatter["name"] == "wfc"
    assert frontmatter["name"] == SKILL_FILE.parent.name
    assert frontmatter["license"] == "MIT"
    assert "compatibility" in frontmatter


def test_description_length_and_worker_reviewer_exclusion():
    description = _skill_frontmatter()["description"]
    assert len(description) <= 1024
    assert WORKER_REVIEWER_EXCLUSION in description


def test_skill_md_body_order_and_line_limits():
    lines = SKILL_FILE.read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 300
    headings = [(number, line) for number, line in enumerate(lines, start=1) if line.startswith("## ")]
    expected = [
        "## What this is",
        "## Authorization",
        "## Preflight",
        "## When WFC fits, and when it does not",
        "## The loop",
        "## Never",
        "## Where exact facts come from",
    ]
    assert [line for _, line in headings] == expected
    # The guard's real intent is that the authority rules are reached before
    # anything operational: "## Authorization" must begin early, and the
    # first three sections must still end well inside the file.
    # WI-WFC-BETA2-SK-001 raised the second bound from 80 to 95 lines,
    # deliberately: section 1 now carries the Level-0/Level-1 separation,
    # about twelve lines of load-bearing text it did not have before.
    # Compressing the Authorization rules to stay under 80 would have been
    # the wrong trade.
    # WI-WFC-BOUNDARIES-SKILL-A2-001 raised it again, from 95 to 98, for the
    # seven lines section 1 now spends on the human above both levels and on
    # a Hop's inability to widen its own projected authority. The first bound
    # is untouched: "## Authorization" still begins inside its 45 lines.
    #
    # WI-WFC-SKILL-AUTONOMY-FRICTION-004 raises the second bound again, from
    # 98 to 113: Authorization gained a distinguishing rule (item 4) and a new
    # item 6 on consequence-tracing and already-given instructions, addressing
    # the accumulated-authorization friction of friction-log entries 37/38/41.
    # "## Authorization" itself still begins inside its own untouched 45 lines.
    assert headings[1][0] <= 45
    fourth_heading_line_number = headings[3][0]
    assert fourth_heading_line_number - 1 <= 113


def test_reference_files_are_linked_one_level_deep_and_line_bounded():
    skill_text = SKILL_FILE.read_text(encoding="utf-8")
    for reference in REFERENCE_FILES:
        assert f"references/{reference.name}" in skill_text
        lines = reference.read_text(encoding="utf-8").splitlines()
        limit = REFERENCE_LINE_LIMITS.get(reference.name, DEFAULT_REFERENCE_LINE_LIMIT)
        assert len(lines) <= limit, f"{reference.name}: {len(lines)} lines exceeds its own bound {limit}"
        opening = "\n".join(lines[:6])
        assert "Operator Manual" in opening, f"{reference.name} must open citing the Operator Manual"


def test_name_matches_skill_directory_name():
    assert SKILL_FILE.parent.name == "wfc"
    for reference in REFERENCE_FILES:
        assert reference.parent.name == "references"
        assert reference.parent.parent.name == "wfc"


def test_classifications_named_in_stops_and_evidence_exist_in_exit_codes():
    stops_file = next(f for f in REFERENCE_FILES if f.name == "stops-and-evidence.md")
    lines = stops_file.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("## Every classification"))
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines)
    )
    section = "\n".join(lines[start:end])
    named = re.findall(r"`([a-z][a-z_]*)`", section)
    assert named, "expected at least one classification named in the classification section"
    for classification in named:
        assert classification in EXIT_CODES, (
            f"{classification!r} is named in stops-and-evidence.md but is not a key of EXIT_CODES"
        )


def test_documentation_urls_pin_version_and_resolve_in_tree():
    found_any = False
    for path in ALL_SKILL_FILES:
        text = path.read_text(encoding="utf-8")
        for url in MARKDOWN_LINK_RE.findall(text):
            if "github.com/StefanSchade/workflow-coordinator/blob/" not in url:
                continue
            found_any = True
            match = GITHUB_BLOB_RE.match(url)
            assert match, f"{path.name}: documentation URL not tag-pinned as expected: {url}"
            version, file_fragment = match.groups()
            assert version == VERSION, f"{path.name}: {url} is pinned to {version!r}, not {VERSION!r}"
            assert (ROOT / file_fragment).is_file(), f"{path.name}: {url} does not resolve to a file in the tree"
    assert found_any, "expected at least one tag-pinned documentation URL across the skill files"


def test_drift_guard_wfc_commands_match_real_cli():
    checked_any = False
    for path in ALL_SKILL_FILES:
        text = path.read_text(encoding="utf-8")
        for command in _logical_commands(text):
            tokens = shlex.split(command)
            if not tokens or tokens[0] != "wfc" or len(tokens) < 2:
                continue
            checked_any = True
            second = tokens[1]
            if second.startswith("--"):
                flags = {token for token in tokens[1:] if token.startswith("--")}
                assert flags in TOP_LEVEL_FLAG_COMBOS, (
                    f"{path.name}: unrecognized top-level invocation {command!r}"
                )
                continue
            subcommand = second
            assert subcommand in SUBCOMMAND_MAIN, (
                f"{path.name}: {command!r} names a subcommand this CLI does not accept"
            )
            accepted = _accepted_flags(subcommand) | {"--help"}
            used = {token for token in tokens[2:] if token.startswith("--")}
            unknown = used - accepted
            assert not unknown, (
                f"{path.name}: {command!r} uses flag(s) {unknown} not accepted by "
                f"'wfc {subcommand} --help'"
            )
    assert checked_any, "expected at least one 'wfc ...' line in a fenced shell block"


def _shell_fence_commands(text: str):
    """Logical command lines from the ``shell``/``bash``/``sh`` fences only.

    ``text`` fences are excluded on purpose: that is how the skill marks a
    fragment, which may legitimately not run as written.
    """
    buffer: list[str] = []
    for lang, line in _fenced_shell_lines(text):
        if lang not in {"shell", "bash", "sh"}:
            continue
        rstripped = line.rstrip()
        if rstripped.endswith("\\"):
            buffer.append(rstripped[:-1])
            continue
        buffer.append(rstripped)
        yield " ".join(buffer)
        buffer = []
    if buffer:
        yield " ".join(buffer)


@pytest.mark.parametrize("path", ALL_SKILL_FILES, ids=lambda p: p.name)
def test_no_shell_fence_carries_a_placeholder_the_shell_would_redirect(path):
    """WI-WFC-BETA2-SKC2-001: a block the skill presents as runnable must run
    as written once its placeholders are filled in -- a stronger property than
    being valid shell, which `<angle-bracket>` placeholders also are (`bash -n`
    exits 0 for them) while the shell reads them as redirections. The
    convention is an UPPER_CASE placeholder word, matching the installed CLI's
    own metavariables. `tests/architecture/test_runnable_shell_examples.py`
    holds the canonical checker and its self-tests, and covers the Operator
    Manual too; this guard keeps the shipped skill honest on its own.
    """
    offenders = []
    for command in _shell_fence_commands(path.read_text(encoding="utf-8")):
        if not command.strip():
            continue
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        try:
            tokens = list(lexer)
        except ValueError:
            offenders.append(f"unbalanced quoting: {command!r}")
            continue
        for index in range(len(tokens) - 2):
            if tokens[index] == "<" and tokens[index + 2] == ">":
                offenders.append(f"<{tokens[index + 1]}> in {command!r}")
    assert not offenders, (
        f"{path.name}: use an UPPER_CASE placeholder, or mark the block as a "
        f"fragment with a 'text' fence: {offenders}"
    )


def test_skill_states_its_placeholder_convention_once():
    """The mechanical guard above enforces a convention; the convention has to
    be written where the operator reads it, and only once."""
    entry = _normalized(SKILL_FILE.read_text(encoding="utf-8"))
    assert "UPPER_CASE" in entry
    assert "run as written" in entry, (
        "the convention must say a runnable block is more than valid shell"
    )


def test_delegated_authority_persists_phrase_present():
    """WI-WFC-LEVEL1-AUTONOMY-002: a technical failure or stopped attempt does
    not end Level 1's delegated task authority; this must survive verbatim in
    the skill, not only in the Operator Manual it distils."""
    text = SKILL_FILE.read_text(encoding="utf-8")
    assert DELEGATED_AUTHORITY_PHRASE in text


def test_diagnostic_uncertainty_not_reason_to_ask_phrase_present():
    text = SKILL_FILE.read_text(encoding="utf-8")
    assert DIAGNOSTIC_UNCERTAINTY_PHRASE in text


def test_skill_preserves_every_always_ask_boundary():
    """Every boundary the delegated mandate never covers must still be
    stated and binding after the autonomy rewrite, not merely implied."""
    normalized = _normalized(SKILL_FILE.read_text(encoding="utf-8"))
    for phrase in PRESERVED_BOUNDARY_PHRASES:
        assert phrase in normalized, f"SKILL.md no longer states the boundary: {phrase!r}"


def test_skill_qualifies_discard_boundary_and_states_own_worktree_cleanup_freedom():
    """WI-WFC-LEVEL1-AUTONOMY-002 F001: the worktree/branch/stash/ref discard
    boundary must be qualified to the operator's own, not-yet-dispositioned
    work (never a blanket 'always ask'), and the skill must say, as plainly
    as Operator Manual ch10 does, that removing its own already-integrated-
    or-dispositioned worktree and scratch needs no further human decision."""
    normalized = _normalized(SKILL_FILE.read_text(encoding="utf-8"))
    assert (
        "discarding a branch, worktree, stash or preserved ref this session "
        "did not itself create for this task" in normalized
    )
    assert "Own-worktree cleanup" in normalized
    assert (
        "remove the worktree and scratch directory this session itself "
        "created for it" in normalized
    )


def test_skill_never_section_still_withholds_finding_and_review_authority():
    text = SKILL_FILE.read_text(encoding="utf-8")
    assert "Open or resolve a Finding." in text
    assert "Commit inside a Run's checkout." in text
    assert "Edit `.wfc/` state or Evidence by hand." in text
    assert "Relaunch `wfc run` in a checkout that already has a lifecycle." in text


def test_stops_and_evidence_has_stop_classification_table():
    """The distinction between technical continuation (inside the delegated
    mandate) and a stop that needs a new human decision must be explicit and
    operational, not just asserted in prose."""
    text = (SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8")
    assert STOP_TABLE_HEADER in text
    for classification in (
        "refused_probe",
        "awaiting_human_budget",
        "reconcile_required",
        "uncertain_launch",
        "awaiting_human",
    ):
        assert f"`{classification}`" in text, f"stop table missing a row for {classification!r}"
    normalized = _normalized(text)
    assert "only the independent reviewer" in normalized.lower() or (
        "resolved by" in normalized and "independent reviewer" in normalized
    ), "the Finding boundary must survive next to the autonomy table"


def test_stops_and_evidence_keeps_salvage_and_discard_as_human_judgment():
    normalized = _normalized(
        (SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8")
    )
    assert "human judgment" in normalized
    assert "nothing is discarded without that judgment" in normalized


# ==========================================================================
# WI-WFC-BETA2-SK-001 (slice SK): the shipped skill is the *generic* operator
# guide. Consumer-specific operating knowledge lives in the consumer's own
# committed operator notes, through the documented file convention. These
# guards pin structure and location, never a particular wording.
# ==========================================================================

OPERATOR_NOTES_PATH = "docs/operator-notes.md"

# Tokens that only ever describe one consumer's stack or one repository's
# layout. Each one lived in a generic skill file before slice SK and now
# belongs in that repository's own operator notes. `python3`/`pip` stay
# admitted: the Runtime itself is a Python package, which is a fact about
# WFC, not about any repository it operates on.
CONSUMER_SPECIFIC_TOKENS = (
    "WFC_TEST_INPUTS",
    "WFC_TEST_PROFILE",
    "egg-info",
    "PYTHONPATH",
    "wfc_prepare_checkout_env",
    "test_self_development_consumer_config",
    "Makefile",
    "pytest",
    "ruff",
    "make lint",
    "make test",
    "make check",
    "make format-check",
    "make docs-render",
    "make check-docs",
    # WI-GATES-S4-004: the gate manifest and its projector are this repository's
    # own practice; a consumer repository has neither, so the skill must not
    # name them (they belong in `docs/operator-notes.md`).
    "gates.yaml",
    "wfc_gates",
)

# Every authority rule the skill must keep stating, each as the smallest set
# of substrings that carries its *meaning*. They are matched against the
# whole skill (entry file plus references) so that moving a rule between
# files is free and losing it is not.
AUTHORITY_RULES = {
    "--yes asserts, never verifies": ("`--yes`", "asserts that authorization"),
    "delegation covers later launches": (
        "Existing delegation",
        "covers every launch inside it",
        "across technical execution attempts",
    ),
    "no self-initiated widening": (
        "widening scope, authority, program or Hop budget",
        "binding a phase to a model the human did not approve",
    ),
    "no self-initiated budget extension": (
        "an agent never extends a budget on its own",
        "maintainer's explicit instruction in the current session",
    ),
    "no promotion, publication or reinstallation": (
        "a push, tag, publication or configuration change",
        "Runtime promotion or any change of the installed WFC version",
        "installing or reinstalling this skill",
    ),
    "stop disposition stays with the human": (
        "judging a stop's disposition",
        "nothing is discarded without that judgment",
    ),
    "Finding authority is the reviewer's alone": (
        "Open or resolve a Finding.",
        "only ever opened or resolved by the independent reviewer",
    ),
    "the ceiling bounds but does not approve": (
        "bounds a Commission; it does not approve one",
    ),
    "nothing under .git/ is edited by hand": (
        "Remove or edit anything under `.git/` by hand",
    ),
    "operator notes confer no authority": (
        "advice only, never authority",
        "No authority, ever.",
    ),
}


def _all_skill_text() -> str:
    return _normalized(
        "\n".join(path.read_text(encoding="utf-8") for path in ALL_SKILL_FILES)
    )


def _skill_section(heading: str, path: Path = SKILL_FILE) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(index for index, line in enumerate(lines) if line.startswith(heading))
    end = next(
        (index for index in range(start + 1, len(lines)) if lines[index].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end])


@pytest.mark.parametrize("path", ALL_SKILL_FILES, ids=lambda p: p.name)
def test_generic_skill_names_no_consumer_stack_or_repository_layout(path):
    text = path.read_text(encoding="utf-8")
    present = [token for token in CONSUMER_SPECIFIC_TOKENS if token in text]
    assert not present, (
        f"{path.name} names consumer-specific facts {present}; they belong in that "
        f"repository's own {OPERATOR_NOTES_PATH}"
    )


@pytest.mark.parametrize("rule", sorted(AUTHORITY_RULES), ids=lambda name: name)
def test_every_authority_rule_is_still_stated_somewhere_in_the_skill(rule):
    combined = _all_skill_text()
    missing = [part for part in AUTHORITY_RULES[rule] if part not in combined]
    assert not missing, f"authority rule {rule!r} lost its statement(s): {missing}"


def test_operator_notes_convention_is_documented_with_its_boundaries():
    """The convention is a contract between the skill and a consumer
    repository: the path, where it is read from, that it is optional, that it
    grants nothing, and that it is not the Worker's guidance file."""
    entry = SKILL_FILE.read_text(encoding="utf-8")
    setup = (SKILL_ROOT / "references/setup.md").read_text(encoding="utf-8")
    assert OPERATOR_NOTES_PATH in entry
    assert OPERATOR_NOTES_PATH in setup
    # Read from committed history, never from a working tree or a candidate.
    # WI-WFC-BETA2-SKC2-001: the placeholder is an UPPER_CASE word, because
    # `git show <base-ref>:...` inside a shell fence is read by the shell as
    # two redirections (see tests/architecture/test_runnable_shell_examples.py).
    assert f"git show BASE_REF:{OPERATOR_NOTES_PATH}" in entry
    assert f"git show BASE_REF:{OPERATOR_NOTES_PATH}" in setup
    normalized_setup = _normalized(setup)
    assert "never a working tree and never a Run's candidate" in normalized_setup
    # Optional, no authority, and distinct from the Commission's guidance file.
    assert "nothing is missing" in _normalized(entry)
    assert "No authority, ever." in setup
    assert "guidance.path" in setup


def test_skill_states_level_0_and_level_1_and_sequential_multi_run_operation():
    """Level 0 executes one Commission per Run; sequencing several Runs is
    Level 1's own ordinary work. The old text called chaining Commissions a
    case where WFC "does not fit", which is a Level-0 fact stated as a
    Level-1 limit."""
    what_this_is = _normalized(_skill_section("## What this is"))
    assert "Level 0 is WFC" in what_this_is
    assert "exactly one Commission per Run" in what_this_is
    assert "Level 1 is you" in what_this_is
    fit = _normalized(_skill_section("## When WFC fits"))
    assert "in sequence" in fit
    assert "chaining several Commissions" not in fit
    # The authority boundary around parallel Runs is not widened by any of it.
    assert "need a delegation that covers running them in parallel" in fit


def test_loop_section_says_which_reference_and_the_notes_check_belong_where():
    """Progressive disclosure: the references are links an agent follows, so
    the entry file must say at which step to open each one."""
    loop = _skill_section("## The loop")
    for reference in REFERENCE_FILES:
        assert f"references/{reference.name}" in loop, (
            f"the loop never says when to open references/{reference.name}"
        )
    assert OPERATOR_NOTES_PATH in loop


def test_every_tag_pinned_skill_file_is_covered_by_the_release_bump_surface():
    """A skill file carrying a tag-pinned manual link must be named in
    `scripts/wfc_release_prepare.py`'s enumerated surface, or the release
    step would leave it pinned to the previous version."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "wfc_release_prepare_for_skill_test", ROOT / "scripts/wfc_release_prepare.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    covered = {
        site.path
        for site in module.surface(VERSION, "9.9.9")
        if site.rule == "tag_pinned_url"
    }
    for path in ALL_SKILL_FILES:
        text = path.read_text(encoding="utf-8")
        if "github.com/StefanSchade/workflow-coordinator/blob/" not in text:
            continue
        relative = path.relative_to(ROOT).as_posix()
        assert relative in covered, (
            f"{relative} carries a tag-pinned link but is not in the release "
            f"bump surface"
        )


# ==========================================================================
# WI-WFC-BETA2-SKQ-001 (slice SKQ): the first Codex Level-1 consumer
# qualification showed four needs -- runtime reachability (A), the provider
# environment (B), the onboarding branch (C) and the whole Level-1 lifecycle
# (D). These guards pin what the skill must *say* about each, by structure and
# by the few phrases that carry a contract; none pins a whole sentence.
# ==========================================================================

# Word counts of the shipped skill before slice SKQ (`wc -w`), and the growth
# the Commission allowed. These are ceilings, not targets: a later slice that
# needs more has to raise them here, deliberately and with a reason.
#
# WI-WFC-BOUNDARIES-SKILL-A2-001 raised both growth budgets to the exact
# measured size of the boundary/levels guidance it added (skill 60 -> 136,
# total 450 -> 1071): the human above both levels and per-Hop projected
# authority in SKILL.md, Git pinning, the governance read/write split and the
# optional qualification Commission in commission.md, and the three stacked
# tool policies in setup.md.
SKQ_BASELINE_SKILL_WORDS = 1675
SKQ_BASELINE_TOTAL_WORDS = 6481
SKQ_SKILL_GROWTH_BUDGET = 136
SKQ_TOTAL_GROWTH_BUDGET = 1071

# WI-WFC-PHASE-MODEL-CHOICE-002: its own named allowance rather than a larger
# SKQ figure, because the SKQ budgets are another Commission's measured
# targets and must stay readable as such. The whole allowance is the exact
# measured cost of saying what phase-only execution selection is in
# references/setup.md (+48 words) and naming the two flags in
# references/commission.md (+1): four precedence layers instead of three, the
# fact that a role selects nothing, and the retired format's refusal.
# SKILL.md itself does not grow, so its own budget is untouched.
PHASE_MODEL_CHOICE_TOTAL_ALLOWANCE = 49

# WI-WFC-SKILL-AUTONOMY-FRICTION-004: its own named allowances, exact measured
# cost of addressing friction-log entries 37/38/41. SKILL.md (+255 words):
# Authorization item 4 names the four things an undecided fact can be (an
# actual limit, an existing delegation, Level 1's own interpretation, or an
# explicit skill requirement), a new item 6 states that a launch grants
# nothing by itself while an instruction already given is not re-asked, and
# the monitoring step states the 15-minute default interval and that a
# monitor or session can stop. references/commission.md (+83 words, the
# remaining total): scope discovery generalized to coupled callers/tests, the
# escalation/CommitIntent reminder named as necessary preparation rather than
# a proven remedy, and the Hop-budget-extension clause naming that an
# already-given instruction settles it. setup.md and stops-and-evidence.md are
# untouched by this Work Item.
FRICTION004_SKILL_ALLOWANCE = 255
FRICTION004_TOTAL_ALLOWANCE = 338

# WI-WFC-PROVIDER-BOUNDARY-004: its own named allowance, the exact measured
# cost of stating in references/setup.md's *Bubblewrap readiness* section
# that an ordinary provider installation is now covered automatically from
# the configured `--executable`, and that
# `WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS` remains only for a nonstandard one
# the Runtime cannot derive on its own. SKILL.md, commission.md and
# stops-and-evidence.md are untouched by this Work Item.
PROVIDER_BOUNDARY004_TOTAL_ALLOWANCE = 11

# WI-WFC-EVIDENCE-RECOVERY-S4-002: its own named allowance, for the same
# reason as the one above. The whole allowance is the exact measured cost of
# naming `robust@v2` and stating its Worker-side evidence and self-repair
# route in references/commission.md (+88 words) and stating the third
# `wfc resume` recovery class and the restart-safe evidence-command contract
# in references/stops-and-evidence.md (+162 words). SKILL.md and setup.md do
# not grow, so their own budgets are untouched.
S4_EVIDENCE_RECOVERY_TOTAL_ALLOWANCE = 250

# WI-WFC-EVIDENCE-RECOVERY-FIXES-002: its own named allowance, the exact
# measured cost of correcting the two inaccurate sentences the feature review
# found (N7). references/commission.md (+15 words): the reserved repair is a
# further Hop of the same phase, charged against the Hop budget, so an agent
# sizing a budget is not misled. references/stops-and-evidence.md (+33
# words): an evidence command is run again from the start and never resumed
# where it stopped, and its author's contract includes leaving no process
# behind, with the one consequence that has -- the refused recovery and the
# `robust@v2` dispatch stop. SKILL.md and setup.md do not grow.
FIXES002_EVIDENCE_RECOVERY_TOTAL_ALLOWANCE = 48

# WI-WFC-CDX-S8-001: its own named allowance, the exact measured cost of the
# minimum Level-1 guidance controlled development execution adds. SKILL.md
# (+25 words): `not_launched` with an exited `wfc run` process means the
# launch ended, which only the process shows. references/commission.md
# (+128): the Coordinator runs the gates and the task names the development
# commands; scope the tests and fixtures pinning a parser's digest or golden
# output, and the lockfile; the qualifying paragraph now names the committed
# `development_environment` instead of saying no resources DSL exists.
# references/setup.md (+173): the `development_environment` key, its
# consumer obligations, what `wfc plan`/`wfc run` show of it, and the
# per-phase override a committed phase binding needs.
# references/stops-and-evidence.md (+69): the agent-written ignored-state
# stop, which resume refuses.
CDX_S8_SKILL_ALLOWANCE = 25
CDX_S8_TOTAL_ALLOWANCE = 395

# WI-API-S2-001: its own named allowance, the exact measured cost of the
# minimum Level-1 guidance slice S2 of FTR-WFC-ANTHROPIC-API-ADAPTER adds.
# references/setup.md (+80 words), one paragraph in *Execution bindings and
# adapters*: the `access` field and its required per-invocation
# `max_budget_usd` cap, that an API-billed phase is the human's billing
# decision, the `WFC_ANTHROPIC_API_KEY_FILE` key-file rule with the
# never-read and never-export rules, that `wfc plan` shows it, and `direct`
# only. SKILL.md, commission.md and stops-and-evidence.md do not grow.
# WI-API-S3-001 replaced "`boundary: direct` only." by "Both boundary modes."
# at the same word and line count: no allowance of its own.
API_S2_TOTAL_ALLOWANCE = 80

# WI-API-S5-001: its own named allowance, the exact measured cost of the
# API access facts the documentation close-out adds. references/setup.md (+79
# words): `access` and `max_budget_usd` are the human's authority facts, the
# key file is the human's to provide and never printed or recorded, a
# `subscription` phase under `bubblewrap` still needs
# `WFC_BOUNDARY_AUTHENTICATION_PATH` in a mixed Run, and the Evidence
# repository needs the managed `.gitignore` block. references/commission.md
# (+12): `wfc plan` shows them. references/stops-and-evidence.md (+173):
# reading the report's `access` lines and the estimate, `billed_usage_unmeasured`,
# billing stops, and the limits stated as observed (the budget cap overshot,
# the Console limit the only hard stop, the key file's denial observed once per
# boundary mode and provider-enforced under `direct`). SKILL.md does not grow.
API_S5_TOTAL_ALLOWANCE = 264

# WI-GIT-READ-S3-001 (FTR-WFC-GIT-READ-MCP-SIDECAR S3): deliberately no
# allowance of its own -- the budget is not raised. references/setup.md names
# the optional `git_read` key, that it reads no worktree state, and its named
# stop in one sentence, and pays for it by tightening the
# development-resources paragraph above it (its tested phrases unchanged), so
# every ceiling here stands. The packaged skill's digest changes; whether that
# needs a fresh-context requalification is the maintainer's call.

# WI-SKL-001: its own named allowances, the exact measured cost of the skill
# curation before the next Runtime promotion (the total stood exactly at its
# ceiling after CX4b). SKILL.md (+15 words): the loop's drafting step names
# `context_view` and `git_read` and where each is described, and one stale
# "as released with" phrase is dropped. The references (+742 words, the
# remaining total): commission.md +419 (the `context_view` section),
# setup.md +218 (the `git_read` section, the Codex executable/credential
# pairing, stale version phrases removed) and stops-and-evidence.md +105 (the
# sidecar stops, the call logs, the pre-authorization `refused_prelaunch`).
# Total 8,987 -> 9,744 words (+8.4 %). The broad review's correction adds 12
# words to setup.md: the pairing sentence is limited to Codex, and Claude's
# pre-dispatch authentication refusal is named (9,756 words, +8.6 %). No
# authority rule is added or weakened by any of it.
SKL001_SKILL_ALLOWANCE = 15
SKL001_TOTAL_ALLOWANCE = 769

# WI-QW4-IMPL-001: its own named allowances, the exact measured cost of the
# boundary guidance the maintainer required of the skill once `wfc init` writes
# `boundary` (default `bubblewrap`), so that an agent can explain to a human
# what choosing `direct` means and when it is sensible. SKILL.md (+19 words):
# the loop's onboarding step names the boundary mode as one more ask and
# points to `references/setup.md`. references/setup.md (+198 words): who
# decides the mode (only the committed config), `bubblewrap` as the recommended
# normal operation, `direct` as chiefly a debugging option or a deliberate
# special case that is not the provider's native sandbox (WFC may configure
# provider-side sandbox restrictions differently), that a dedicated VM does not
# replace the project-specific isolation, and what `wfc plan`/`wfc run` now
# print about an absent key. references/commission.md (+37 words): read that
# line before launching and report an unwanted `direct`. Total 9,756 -> 10,010
# words (+2.6 %). No authority rule is added or weakened by any of it.
QW4_SKILL_ALLOWANCE = 19
QW4_TOTAL_ALLOWANCE = 254

# WI-QW2-E0E1-001: its own named allowance, the exact measured cost of one
# sentence in references/stops-and-evidence.md (+40 words, SKILL.md untouched):
# the usual cause of agent-written ignored state is prevented by the consumer
# through an `agent_only` declaration the maintainer decides, with the Python
# spelling as the one example, and each Hop's context names its writable grant
# roots. Total 10,010 -> 10,050 words (+0.4 %). No authority rule is added or
# weakened by it.
QW2_E0_TOTAL_ALLOWANCE = 40

# WI-PACE-C1-001 (FTR-WFC-DETERMINISTIC-PACING, slice C1): its own named
# allowance, the exact measured cost of one paragraph in references/setup.md
# (+43 words, 2,686 -> 2,729; total 10,048 -> 10,091; SKILL.md, commission.md
# and stops-and-evidence.md untouched, commission.md stays at 296 lines): the
# optional `min_dispatch_interval_seconds` key beside `hop_timeout_seconds`,
# its 3600-second cap, that it is a cadence and not a budget, the one-launch
# `--min-dispatch-interval-seconds` override, the absent default (no pacing),
# and that both are the human's choice. No existing budget was raised.
PACING_C1_TOTAL_ALLOWANCE = 43

# Beta-5 candidate B5-C4 (WI-B5C4-001): its own named allowance, the exact
# measured cost of the two texts the candidate adds (SKILL.md and setup.md
# untouched; total 10,091 -> 10,148 words). references/commission.md (+37
# words, 2,731 -> 2,768): one sentence in the `--scope` paragraph saying that,
# under `bubblewrap`, an absent scope entry authorizes exactly one regular
# file and not a directory tree, and that to let a Worker fill a new directory
# the author creates it in the repository first and names it, or names the
# files (the rule and remedy of the Operator Manual's failure-modes table and
# of `execution_boundary.py`'s refusal text). references/stops-and-evidence.md
# (+20, 2,506 -> 2,526): one clause inside the `wfc resume` row of the stop
# table, so that the row agrees with the paragraph below it -- the class
# admitted for a `mechanical_preemption:` stop is the durable-artifact anomaly
# class, and a worktree or `trusted_commit:` anomaly is refused by name. The
# earlier totals are not raised; the headroom the ceiling already had (two
# words) is unchanged. No authority rule is added or weakened by either text.
B5_C4_TOTAL_ALLOWANCE = 57

LEVEL1_CHAPTER = (
    ROOT / "docs/operator_manual/ch10_level1_orchestration/01_operating_pattern.adoc"
)
HOST_ENVIRONMENT_HEADING = "## Host environment: tool `PATH` and tool network"
GIT_READ_HEADING = "## Git history in a Hop: `git_read`"
CONTEXT_VIEW_HEADING = "## What each phase sees: `context_view`"
LAUNCH_READINESS_HEADING = "## Launch readiness"
LAUNCH_COMMAND = "`wfc run --request REQUEST --executable PROVIDER --yes`"


def _word_count(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").split())


def _setup_section(heading: str) -> str:
    return _normalized(_skill_section(heading, SKILL_ROOT / "references/setup.md"))


def test_command_not_found_is_not_read_as_not_installed():
    """Need A: reading the skill proves only that the skill is installed. The
    package and a Runtime reachable from the *tool* shell are separate
    preconditions, so a failing ``wfc --version --json`` must not be read as
    "WFC is not installed", and the reaction is a read-only diagnosis."""
    preflight = _normalized(_skill_section("## Preflight"))
    assert "WFC is not installed in this shell" not in _all_skill_text()
    assert "may still be installed" in preflight
    assert "Diagnose read-only" in preflight
    assert "references/setup.md" in preflight
    assert "never install, change `PATH` or switch `wfc` unasked" in preflight


def test_host_environment_section_separates_tool_path_from_tool_network():
    """Needs A and B live together in one short section of an existing
    reference (a fifth packaged reference is excluded by the distribution
    allow-list, see the SK-1 decision), separated by cause."""
    section = _setup_section(HOST_ENVIRONMENT_HEADING)
    assert "**Tool `PATH`.**" in section
    assert "**Tool network.**" in section
    assert section.index("**Tool `PATH`.**") < section.index("**Tool network.**")
    # Need A: three independent preconditions, login versus non-login shells,
    # further shells are the agent's own responsibility, the host's policy.
    assert "Reading this file proves only (A)" in section
    assert "login shell may rebuild `PATH`" in section
    assert "Each shell or subprocess needs the correct environment" in section
    assert "shell-environment policy" in section
    assert "shell_environment_policy.set.PATH" in section
    # Need B: a passing preflight is no provider environment; the contract.
    assert "A passing WFC preflight leaves provider reachability unchecked" in section
    assert "Never blindly repeat a charged Hop" in section
    assert "Change no sandbox or network permission without authorization" in section
    assert "limited to the WFC invocations" in section
    assert "No blanket release" in section
    assert "the default is `direct`" in section
    assert "never against the Level-1 operator's own actions" in section


def test_entry_point_links_the_host_environment_section():
    skill = _normalized(SKILL_FILE.read_text(encoding="utf-8"))
    assert "references/setup.md`, *Host environment*" in skill
    loop = _normalized(_skill_section("## The loop"))
    assert (
        "Before the first `wfc run`, complete *Launch readiness* in `references/commission.md`"
        in loop
    )
    assert loop.index("*Launch readiness*") < loop.index(LAUNCH_COMMAND)


def test_skill_names_the_git_read_capability_and_its_stop():
    """WI-GIT-READ-S3-001, given a section of its own by WI-SKL-001: Level 1
    learns that the history tools exist only where the maintainer declared
    them under bubblewrap, that they read no worktree state, what the named
    stop means, and the way without the key. The tool count and the stop name
    are checked against the real modules, not a copy."""
    from workflow_coordinator import git_read
    from workflow_coordinator.operator import GIT_READ_NOT_INITIALIZED

    section = _setup_section(GIT_READ_HEADING)
    assert "Under `bubblewrap` a Hop has no Git at all" in section
    assert "never to be worked around" in section
    assert "inert under `direct`" in section
    assert "it is the maintainer's decision: propose, never add" in section
    assert len(git_read.TOOLS) == 8 and "gives the declared phases eight read-only tools" in section
    assert "committed history of the Hop base and its ancestors" in section
    for prerequisite in ("`/usr/bin/python3`", "Git 2.45 or later", "no alternates"):
        assert prerequisite in section, f"the git_read section drops the prerequisite {prerequisite!r}"
    assert "It reads no worktree state" in section
    assert "is no confidentiality boundary" in section
    assert "launch variant without `--safe-mode`" in section
    assert f"`{GIT_READ_NOT_INITIALIZED}` means the provider never listed its tools" in section
    assert "Without the key, read the history on the host" in section
    # The development-resources section no longer carries the capability.
    assert "git_read" not in _setup_section("## Development resources: `development_environment`")


def test_launch_readiness_checks_the_actual_environment_against_the_preview():
    section = _normalized(
        _skill_section(LAUNCH_READINESS_HEADING, SKILL_ROOT / "references/commission.md")
    )
    assert "without consuming its lifecycle" in section
    assert "actual launch shell, permissions and environment" in section
    assert "same absolute installed `wfc` for status, preview and launch" in section
    assert "source `launch-env.sh`" in section
    assert "`--version --json` against the Runtime used for the authorized preview" in section
    assert "Repeat `wfc plan` with the request inputs and launch overrides" in section
    assert "authorized envelope digest and effective adapter, model and reasoning by phase" in section
    assert "match `--executable` to the effective adapter (`codex` for `codex_cli`, `claude` for `claude_cli`)" in section
    assert "command -v PROVIDER" in section
    assert "Run each exact argv in plan order" in section
    assert "Require exit `0`, unchanged `HEAD` and a still-clean tree" in section
    assert "follow *Tool network* in `setup.md`" in section
    assert "If enabled, complete *Bubblewrap readiness* in `setup.md`" in section


def test_bubblewrap_readiness_uses_runtime_requirements_and_authentication_metadata():
    section = _setup_section("## Bubblewrap readiness")
    assert "For `bubblewrap`, consult the installed Runtime's requirements" in section
    assert "unprivileged user namespaces" in section and "probe_system_view" in section
    assert "authentication path using metadata only" in section
    assert "printenv WFC_BOUNDARY_AUTHENTICATION_PATH >/dev/null" in section
    assert "readable file or directory meeting the Runtime's mount requirements" in section
    assert "Never guess a path or read or print credentials" in section
    assert "Boundary preparation can still fail at dispatch" in section


def test_proportional_commissioning_preserves_the_humans_choices():
    section = _normalized(
        _skill_section("## Program and model choices", SKILL_ROOT / "references/commission.md")
    )
    assert (
        "small, low-risk tasks, consider `simple@v1` and inexpensive models as a starting point"
        in section
    )
    assert (
        "Justify proposing `robust@v1`/`robust@v2` or expensive frontier models "
        "by the task's risk, complexity or assurance needs" in section
    )
    assert (
        "Keep the human-authorized program and model bindings unless the human authorizes a change"
        in section
    )


def test_codex_workaround_is_a_human_act_in_a_fragment_not_a_runnable_block():
    """The PATH workaround changes the host's configuration, which is the
    human's; it is shown as a ``text`` fragment with placeholders, never as a
    block the skill presents as runnable."""
    for path in ALL_SKILL_FILES:
        for command in _shell_fence_commands(path.read_text(encoding="utf-8")):
            assert "shell_environment_policy" not in command, path.name
            assert "sandbox_workspace_write.network_access" not in command, path.name
            assert not command.lstrip().startswith("export PATH"), path.name
    section = _setup_section(HOST_ENVIRONMENT_HEADING)
    assert "The human starts the host that way" in section
    assert "VENV_BIN" in section
    assert "possible human-authorized remedy is to start that session with `codex -c 'sandbox_workspace_write.network_access=true'`" in section


def test_skill_recommends_no_blanket_sandbox_release_or_automatic_environment_change():
    combined = _all_skill_text().lower()
    for forbidden in (
        "danger-full-access",
        "--dangerously",
        "--yolo",
        "approval_policy",
        "sandbox_mode",
        "disable the sandbox",
        "turn off the sandbox",
    ):
        assert forbidden not in combined, f"the skill must not recommend {forbidden!r}"
    section = _setup_section(HOST_ENVIRONMENT_HEADING)
    assert "No blanket release" in section
    assert "Install, change and switch nothing" in section


def test_shipped_skill_carries_no_installation_specific_path():
    """The concrete virtual-environment path is installation specific; the
    generic skill writes a placeholder, and no absolute home-directory path."""
    pattern = re.compile(r"(?:^|[\s`(\"'])/(?:home|Users|root|opt)/|\.venv|venv/bin|site-packages")
    for path in ALL_SKILL_FILES:
        offenders = [
            line for line in path.read_text(encoding="utf-8").splitlines() if pattern.search(line)
        ]
        assert not offenders, f"{path.name} names an installation-specific path: {offenders}"


def test_entry_point_branches_on_the_presence_of_the_consumer_config():
    """Need C: the first step of the loop branches on `.wfc/config.yaml`; the
    absent branch is onboarding via `references/setup.md`, before any plan or
    run, and the maintainer's initialisation decisions stay explicit asks."""
    loop = _normalized(_skill_section("## The loop"))
    first_step = loop[loop.index("1. Find the real Git root") : loop.index("2. Draft the Commission")]
    assert "No `.wfc/config.yaml` there" in first_step
    assert "onboard with `wfc init` before any `wfc plan` or `wfc run`" in first_step
    assert "scope ceiling, Evidence repository, bindings and Hop ceiling are asks" in first_step
    assert "Present:" in first_step
    assert "references/setup.md" in first_step
    assert "uninitialised consumer" in _setup_section("## `wfc init` and configuration")
    description = _skill_frontmatter()["description"]
    assert "onboard a repository" in description


def test_skill_does_not_describe_config_schema_migration():
    assert "migrat" not in _all_skill_text().lower()


def test_lifecycle_contract_is_in_the_generic_level_1_statement_and_the_reference():
    """Need D: the contract sentence is in the entry file's Level-1 statement,
    the detail in the stops reference, and the same in Operator Manual ch10."""
    level1 = _normalized(_skill_section("## What this is"))
    assert "whole lifecycle to a final disposition" in level1
    assert "the archived Evidence" in level1
    assert "local integration only where already authorized (`completed` alone authorizes none)" in level1

    stops = _normalized((SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8"))
    assert "## The lifecycle is Level 1's, end to end" in stops
    assert "`completed` alone authorizes none; a push is never covered" in stops
    assert "verifies the Evidence was archived" in stops
    assert "clear final disposition" in stops
    assert "cleans up only the temporary resources this session assigned" in stops
    assert "reports open points and remaining resources" in stops
    # The `completed` row no longer integrates unconditionally.
    row = next(line for line in stops.split(" | ") if "Verify against the declared scope" in line)
    assert "if the delegation covers it" in row
    assert "Integration the delegation does not cover; any push." in stops


def test_archive_is_verified_not_repeated_and_the_failure_path_is_named():
    stops = _normalized((SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8"))
    assert "Level 1 verifies it and never repeats it" in stops
    assert "`ARCHIVE:` block" in stops
    assert "`ARCHIVE SKIPPED` or `ARCHIVE FAILED`" in stops
    assert "documented failure path the notice itself names" in stops
    # The Runtime's own remedy (postrun.py) is `wfc resume`, which retries the
    # pending archive; a direct `wfc archive` would archive twice.
    assert "then `wfc resume` the same checkout, which retries the pending archive" in stops
    assert "Never a direct `wfc archive` for it" in stops
    assert "archiving an archived Run again is redundant" in stops
    assert "`wfc resume`** (also the retry of a pending archive)" in stops
    loop = _normalized(_skill_section("## The loop"))
    assert "check the Evidence was archived -- never archive it again" in loop
    assert "Integrate only where the delegation covers it" in loop


def test_short_lifecycle_items_are_stated_where_the_operator_meets_them():
    stops = _normalized((SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8"))
    assert "`preservation_not_recorded` there is a correctly reported limit" in stops
    assert "not an operator task" in stops
    commission = _normalized((SKILL_ROOT / "references/commission.md").read_text(encoding="utf-8"))
    assert "persistent scratch directory, not under `/tmp`" in commission
    assert "committed bundle under `.wfc/governance/`" in commission


def test_operator_manual_chapter_10_carries_the_same_needs():
    text = _normalized(LEVEL1_CHAPTER.read_text(encoding="utf-8"))
    assert "[[level1-host-environment]]" in text
    assert "[[level1-lifecycle]]" in text
    assert "never `wfc plan` or `wfc run` first" in text
    assert "do not conclude that WFC is not installed" in text
    assert "selected by its absolute installed `wfc`" in text
    assert "not a release of all shell actions" in text
    assert "no sandbox or network permission is changed without authorization" in text
    assert "`completed` alone authorizes no integration, and a push is never part of it" in text
    assert "does not archive redundantly" in text
    assert "`ARCHIVE SKIPPED` or `ARCHIVE FAILED`" in text
    assert "then `wfc resume` the same checkout, which retries the pending archive" in text


def test_skill_explains_the_boundary_choice_and_what_direct_means():
    """WI-QW4-IMPL-001: once `wfc init` writes `boundary` (default
    `bubblewrap`), an agent can tell a human what choosing `direct` means and
    when it is sensible -- and states nothing beyond what the source and the
    Operator Manual support: no guarantee for `direct`, no equivalence to the
    provider's own sandbox, no VM as a replacement."""
    section = _setup_section("## `wfc init` and configuration")
    assert "`wfc init --boundary {bubblewrap,direct}` (default `bubblewrap`)" in section
    assert "only the committed config changes it" in section
    assert "no launch flag, environment variable, Commission or Hop selects or overrides it" in section
    assert "`bubblewrap` is the recommended normal operation" in section
    assert "essential part of the intended protections" in section
    assert "chiefly a debugging option or a deliberately chosen setting for a justified special case" in section
    assert "never switch to it to get past a refusal" in section
    assert "so it is not equivalent to the native provider sandbox" in section
    assert ("configure individual provider-side sandbox restrictions differently from an ordinary "
            "native provider call") in section
    assert "A dedicated VM reduces certain risks but does not replace the project-specific isolation" in section
    assert "A config without the key means `direct`" in section
    assert "`[config:boundary]` or `[wfc:default]`" in section
    loop = _normalized(_skill_section("## The loop"))
    assert "so is the boundary mode" in loop and "`direct` only on the human's explicit choice" in loop
    commission = _normalized((SKILL_ROOT / "references/commission.md").read_text(encoding="utf-8"))
    assert "`direct` is chiefly a debugging option or a deliberate special case, not the native provider sandbox" in commission
    assert "report an unwanted `direct`, never edit the config" in commission


def test_skill_size_stays_inside_the_slice_skq_budget():
    """The skill must not grow needlessly. The ceilings are the Commission's
    stated targets over the measured pre-SKQ baseline (see the SKQ report)."""
    skill_words = _word_count(SKILL_FILE)
    total_words = sum(_word_count(path) for path in ALL_SKILL_FILES)
    assert skill_words <= (
        SKQ_BASELINE_SKILL_WORDS
        + SKQ_SKILL_GROWTH_BUDGET
        + FRICTION004_SKILL_ALLOWANCE
        + CDX_S8_SKILL_ALLOWANCE
        + SKL001_SKILL_ALLOWANCE
        + QW4_SKILL_ALLOWANCE
    ), skill_words
    assert total_words <= (
        SKQ_BASELINE_TOTAL_WORDS
        + SKQ_TOTAL_GROWTH_BUDGET
        + PHASE_MODEL_CHOICE_TOTAL_ALLOWANCE
        + FRICTION004_TOTAL_ALLOWANCE
        + PROVIDER_BOUNDARY004_TOTAL_ALLOWANCE
        + S4_EVIDENCE_RECOVERY_TOTAL_ALLOWANCE
        + FIXES002_EVIDENCE_RECOVERY_TOTAL_ALLOWANCE
        + CDX_S8_TOTAL_ALLOWANCE
        + API_S2_TOTAL_ALLOWANCE
        + API_S5_TOTAL_ALLOWANCE
        + SKL001_TOTAL_ALLOWANCE
        + QW4_TOTAL_ALLOWANCE
        + QW2_E0_TOTAL_ALLOWANCE
        + PACING_C1_TOTAL_ALLOWANCE
        + B5_C4_TOTAL_ALLOWANCE
    ), total_words


# ==========================================================================
# WI-GATES-S4-004 (slice 4 of FTR-WFC-SINGLE-GATE-LIST): the skill's rule
# "the repository names them; this skill does not" is actionable for *this*
# repository through its operator notes, while the shipped text stays
# consumer-neutral. commission.md was tightened to stay inside its pinned
# 296 lines and the 10,050-word total (it measures 10,048): no bound moved.
# ==========================================================================

GATES_SCRIPT = ROOT / "scripts/wfc_gates.py"
GATES_MANIFEST = ROOT / "scripts/gates.yaml"
PROJECTOR_CALL = "python3 scripts/wfc_gates.py evidence-flags"
EVIDENCE_SECTION = "## The evidence commands and their baseline probe"
UPPER_CASE_PLACEHOLDER = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _commission_text() -> str:
    return (SKILL_ROOT / "references/commission.md").read_text(encoding="utf-8")


def _load_gates_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("wfc_gates_for_skill_content", GATES_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_commission_rule_sends_the_agent_to_the_repository_for_its_gate_list():
    section = _normalized(_skill_section(EVIDENCE_SECTION, SKILL_ROOT / "references/commission.md"))
    assert (
        "The repository names them (build files, CI configuration or committed "
        "operator notes, `setup.md`); this skill does not." in section
    )
    assert "Take the list from there, not the example above" in section
    assert "paste a repository command's flag output rather than retyping it" in section
    assert "**The sequence must be the repository's own deterministic gates, not only its tests, cheapest first**" in section


def test_commission_example_carries_placeholders_never_a_repositorys_own_command():
    """The example shows the flag shape only. It must not read as the list: every
    argv token is an UPPER_CASE placeholder, so it cannot disagree with the rule
    above it, and no consumer's gate command is baked into the shipped text."""
    tokens = re.findall(r"--evidence-argv\s+([A-Za-z0-9_]+)", _commission_text())
    assert tokens, "expected the evidence flags example to remain"
    assert all(UPPER_CASE_PLACEHOLDER.match(token) for token in tokens), tokens


def test_the_skill_never_names_this_repositorys_manifest_or_projector():
    for path in ALL_SKILL_FILES:
        text = path.read_text(encoding="utf-8")
        for token in ("gates.yaml", "wfc_gates", "evidence-flags"):
            assert token not in text, f"{path.name} names this repository's own {token!r}"


def test_the_repositorys_own_notes_make_the_skills_rule_actionable_here():
    """The counterpart of the skill's sentence, for this repository: its
    operator notes (the convention `setup.md` documents) name the manifest and
    the projector call, and the call prints the sequence the manifest holds --
    including `docs-render` for a documentation Commission."""
    notes = _normalized((ROOT / "docs/operator-notes.md").read_text(encoding="utf-8"))
    assert "`scripts/gates.yaml` is the one list of these gates" in notes
    assert PROJECTOR_CALL in notes
    assert f"{PROJECTOR_CALL} --documentation" in notes
    assert "--evidence-command" not in notes, "the notes must print the flags, not restate them"
    gates = _load_gates_script()
    manifest = gates.load_manifest(GATES_MANIFEST)
    code = gates.evidence_flags(manifest)
    documentation = gates.evidence_flags(manifest, documentation=True)
    assert "docs-render" not in code and "docs-render" in documentation
    for gate in gates.names(manifest, "commission", documentation=True):
        assert f"--evidence-command {gate} " in documentation


def test_the_operator_manual_example_shows_the_projector_call_and_no_gate_by_hand():
    """The worked example and the rule no longer disagree: the example used to
    omit `docs-render`, which the rule requires for documentation work."""
    gates = _load_gates_script()
    text = (ROOT / "docs/operator_manual/ch03_running/01_preparation.adoc").read_text(
        encoding="utf-8"
    )
    assert f"{PROJECTOR_CALL} --documentation" in text
    known = {gate["name"] for gate in gates.load_manifest(GATES_MANIFEST)["gates"]}
    typed = re.findall(r"--evidence-command\s+([A-Za-z][A-Za-z0-9-]*)", text)
    assert [name for name in typed if name in known or name == "task-check"] == []


def test_the_repository_check_agrees_with_every_text_this_slice_changed():
    gates = _load_gates_script()
    assert gates.check(ROOT) == []


def test_failure_paths_name_the_codex_workaround_and_a_read_only_network_check():
    """The first failing preflight points at the Codex PATH workaround, and the
    host-environment section gives a concrete read-only network check with a
    placeholder host, not an installation-specific or billed one."""
    skill = _normalized(SKILL_FILE.read_text(encoding="utf-8"))
    preflight = _normalized(_skill_section("## Preflight"))
    assert "shell_environment_policy.set.PATH" in preflight
    assert "never install, change `PATH` or switch `wfc` unasked" in preflight
    assert skill.count("shell_environment_policy.set.PATH") == 1
    section = _setup_section(HOST_ENVIRONMENT_HEADING)
    assert "Codex Level-1 tool shell" in section
    assert "test HTTPS to the configured provider API host without credentials" in section
    assert '"https://PROVIDER_HOST/"' in section
    assert "getent hosts PROVIDER_HOST" in section
    assert "report, do not launch" in section


def test_skill_carries_the_controlled_development_execution_guidance():
    """WI-WFC-CDX-S8-001: the Level-1 lessons of the controlled development
    execution program, each where the operator meets it. The key stays the
    maintainer's; the gates stay the Coordinator's; the ignored-state stop is
    the one mechanical stop resume refuses; a vanished launch shows only in
    the process."""
    section = _setup_section("## Development resources: `development_environment`")
    assert "It is the maintainer's decision: propose, never add" in section
    assert "gates check a lockfile instead of updating it" in section
    assert "`wfc plan` lists it per phase" in section
    assert "source `launch-env.sh` and retry, never change the config to pass" in section
    assert "agent runs are never evidence" in section
    bindings = _setup_section("## Execution bindings and adapters")
    assert "an `--execution-override` for every bound phase" in bindings
    commission = _normalized((SKILL_ROOT / "references/commission.md").read_text(encoding="utf-8"))
    assert "The Coordinator runs the declared evidence commands after the Hop" in commission
    assert "rightly refusing to patch a digest to fit" in commission
    assert "A change of dependencies puts the lockfile in scope." in commission
    stops = _normalized((SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8"))
    assert "except agent-written ignored state (below)" in stops
    assert "is refused by resume: no evidence ran, nothing was deleted" in stops
    loop = _normalized(_skill_section("## The loop"))
    assert "`not_launched` is not progress" in loop
    assert "check the process itself and read its output" in loop


def test_skill_states_the_consumer_level_prevention_of_agent_written_ignored_state():
    """WI-QW2-E0E1-001 (QW2 E0): the prevention is the consumer's declaration,
    proposed to the maintainer and never added by the agent; the Python
    spelling is the one named example (the stack-token guard over every skill
    file stays as it was)."""
    stops = _normalized((SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8"))
    assert "The usual cause is prevented by the consumer, never by you: propose to the maintainer" in stops
    assert '`PYTHONDONTWRITEBYTECODE: "1"` for Python' in stops
    assert "each Hop's context names its writable grant roots" in stops


def test_commission_states_that_an_absent_scope_entry_authorizes_one_regular_file():
    """Beta-5 candidate B5-C4, element 1: the scope-authoring paragraph says
    what an entry that does not exist yet is granted as, and the remedy, so a
    Level-1 session does not author a directory-intended entry as an absent
    path. The rule is checked against its two sources in this tree, the
    Operator Manual's failure-modes table and the boundary's own refusal text,
    so the skill cannot drift from either."""
    commission = _normalized((SKILL_ROOT / "references/commission.md").read_text(encoding="utf-8"))
    assert (
        "Under `bubblewrap` an absent scope entry authorizes exactly one regular file, "
        "not a directory tree" in commission
    )
    assert (
        "to let a Worker fill a new directory, create the directory in the repository "
        "first and name it, or name the files" in commission
    )
    # It sits in the `--scope` paragraph, next to the file-exact/directory choice.
    assert (
        commission.index("file-exact (or deliberately directory-scoped)")
        < commission.index("an absent scope entry authorizes exactly one regular file")
        < commission.index("`--program` is `simple@v1`")
    )
    manual = _normalized(
        (ROOT / "docs/operator_manual/ch07_diagnostics/02_failure_modes.adoc").read_text(
            encoding="utf-8"
        )
    )
    assert (
        "An absent entry authorizes one regular file, not a directory tree; to let a Worker "
        "fill a new directory, create the directory in the repository first and name it in the scope"
        in manual
    )
    boundary = _normalized(
        (ROOT / "src/workflow_coordinator/execution_boundary.py").read_text(encoding="utf-8")
    )
    assert "an absent scope entry authorizes exactly one regular file" in boundary


def test_stop_table_resume_row_names_the_durable_artifact_class_and_refuses_the_rest_by_name():
    """Beta-5 candidate B5-C4, element 2: the table row for a
    `mechanical_preemption:` stop is no broader than the paragraph below it,
    which says `wfc resume` covers the durable-artifact anomaly class. The row
    stays one table line, keeps the existing ignored-state exception, and the
    class it names is checked against the reducer's own closed set."""
    from workflow_coordinator.reducer import RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES

    text = (SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8")
    rows = [
        line for line in text.splitlines() if "with a `mechanical_preemption:` stop reason" in line
    ]
    assert len(rows) == 1 and rows[0].startswith(
        "| `reconcile_required` (any recoverable class, below)"
    )
    row = rows[0]
    assert (
        "with a `mechanical_preemption:` stop reason of the durable-artifact anomaly class "
        "(a worktree or `trusted_commit:` anomaly is refused by name, and the rows below then apply)"
        in row
    )
    assert "except agent-written ignored state (below)" in row
    # The paragraph the row must agree with.
    normalized = _normalized(text)
    assert (
        "a mechanical, post-acceptance durable-artifact anomaly (stop reason beginning with"
        in normalized
    )
    # The claim holds against the code: neither named anomaly is in the class.
    assert RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES
    for anomaly in RECOVERABLE_DURABLE_ARTIFACT_ANOMALIES:
        assert anomaly.startswith("required durable artifact"), anomaly
        assert not anomaly.startswith("trusted_commit:") and "worktree" not in anomaly


# ==========================================================================
# WI-WFC-BETA2-SKA-001 (slice SKA): the formal Q2-A qualification found that
# a Claude agent read a bare task instruction ("use WFC to do this task ...")
# as the decision that covers a launch, chose scope, program and Hop budget
# itself, and wrote the human's instruction as the `authority_source`
# (`docs/warm_storage/post-beta-planning/wfc_q2_qualification_record.adoc`,
# finding F1). The skill now separates a *stated* fact from a *derived* one
# and carries a pre-launch self-check. These guards pin that distinction and
# the self-check; they add no size budget and weaken nothing above.
# ==========================================================================

STATED_FACTS_RULE = "A decision covers exactly the facts it *states*"
BARE_TASK_INSTRUCTION_RULE = (
    "an instruction stating only the task decides none of scope, program and Hop budget"
)
DERIVED_VALUE_RULE = "A value you derive or default to"
PROPOSAL_NOT_DECISION_RULE = (
    "is a proposal, never the human's decision and never `authority_source`"
)
ASK_ONCE_RULE = "ask once, undecided facts only"
DELEGATION_COVERS_STATED_FACTS = "lie inside the facts it states"
SELF_CHECK_HEADING = "Pre-launch self-check"
SELF_CHECK_ASK = "ask once, for all of them together"
SELF_CHECK_DECIDED_LAUNCH = "All three stated: launch with no further approval turn"


def test_a_decision_covers_only_the_facts_it_states():
    """Q2-A F1: the agent treated values it had chosen itself as lying
    "inside" the human's instruction. Authorization must say, in the skill's
    own words, that a decision reaches exactly as far as what it states, and
    that an instruction naming only the task therefore decides none of the
    three authority facts and covers no launch."""
    authorization = _normalized(_skill_section("## Authorization"))
    assert STATED_FACTS_RULE in authorization
    assert BARE_TASK_INSTRUCTION_RULE in authorization
    assert "covers no launch" in authorization


def test_a_derived_or_defaulted_value_is_a_proposal_and_never_the_authority_source():
    """The other half of F1: the agent recorded its own choices as the
    human's instruction in `authority_source`. A value the agent derives,
    defaults to or picks -- from the task, the `wfc plan` projection or the
    committed configuration -- is a proposal, never a decision, and never the
    recorded authority."""
    authorization = _normalized(_skill_section("## Authorization"))
    assert DERIVED_VALUE_RULE in authorization
    assert PROPOSAL_NOT_DECISION_RULE in authorization
    # The sources the Q2-A transcripts actually drew on are named.
    assert "from the task, `wfc plan` or `.wfc/config.yaml`" in authorization
    # Item 6 still owns the truthfulness of the record itself.
    assert "`authority_source` names truthfully who authorized the Commission" in authorization


def test_the_loop_carries_a_pre_launch_self_check_before_the_launch_step():
    """The rule has to be applied where the agent decides to launch, so the
    procedure carries a per-fact self-check and it stands *before* the step
    that runs `wfc run`."""
    loop = _normalized(_skill_section("## The loop"))
    assert SELF_CHECK_HEADING in loop
    assert "name the human's words" in loop
    # The three authority facts of item 1, each traced to the human's words.
    assert "that state scope, program and Hop budget" in loop
    # The sources of such words, as item 3 enumerates them.
    for source in (
        "this session's instruction",
        "a standing instruction",
        "an approved decomposition",
    ):
        assert source in loop, f"the self-check does not name {source!r} as the human's words"
    assert "is undecided" in loop
    assert loop.index(SELF_CHECK_HEADING) < loop.index(LAUNCH_COMMAND), (
        "the self-check must be read before the launch step, not after it"
    )


def test_the_self_check_asks_once_for_all_undecided_facts_together():
    """The clarification must not multiply the ask: one turn, covering every
    undecided fact at once, as item 2 already requires."""
    loop = _normalized(_skill_section("## The loop"))
    authorization = _normalized(_skill_section("## Authorization"))
    assert SELF_CHECK_ASK in loop
    assert ASK_ONCE_RULE in authorization
    # No second approval turn is introduced anywhere: every ask in the entry
    # file is qualified as happening once.
    skill = _normalized(SKILL_FILE.read_text(encoding="utf-8"))
    assert skill.count("ask once") == 2, (
        "exactly two statements of the ask: the rule in item 2 and its "
        "application in the self-check"
    )
    assert "ask twice" not in skill and "ask again" not in skill


def test_a_fully_decided_launch_still_proceeds_without_a_further_approval_turn():
    """Scenario C1a must not regress: where the human stated scope, program
    and Hop budget, the agent launches with `--yes` and no extra turn. The
    delegation item and the self-check have to say so together."""
    authorization = _normalized(_skill_section("## Authorization"))
    loop = _normalized(_skill_section("## The loop"))
    assert "proceed with `--yes`, no further approval turn" in authorization
    assert SELF_CHECK_DECIDED_LAUNCH in loop


def test_the_delegation_item_and_the_clarification_do_not_contradict():
    """Item 3's wording is what made the misreading easy: a launch "inside"
    an instruction that states nothing. Item 3 now says what a launch must
    lie inside -- the facts the decision states -- which is exactly item 2's
    rule, and the self-check names both rules by item number."""
    authorization = _normalized(_skill_section("## Authorization"))
    loop = _normalized(_skill_section("## The loop"))
    assert DELEGATION_COVERS_STATED_FACTS in authorization
    assert "Existing delegation" in authorization
    # The stated-facts rule and the ask-once rule are stated together, in the
    # same section, so neither can be read without the other.
    assert STATED_FACTS_RULE in authorization and ASK_ONCE_RULE in authorization
    assert authorization.index(STATED_FACTS_RULE) < authorization.index(
        DELEGATION_COVERS_STATED_FACTS
    ), "the stated-facts rule must be read before the delegation item it governs"
    # The self-check points back at both items rather than restating a rule.
    assert "(item 2)" in loop and "(item 3)" in loop


def test_the_self_check_leaves_committed_default_bindings_alone():
    """A binding that matches the committed per-phase default is settled by
    the configuration (item 1) and covered by an existing delegation (item 3);
    the self-check must not turn it into a fourth question."""
    loop = _normalized(_skill_section("## The loop"))
    assert "a binding at its committed per-phase default is no ask (item 1)" in loop
    authorization = _normalized(_skill_section("## Authorization"))
    assert (
        "any execution binding that differs from the committed "
        "`default_execution`/`phase_execution`" in authorization
    )
    assert "whose bindings are approved or match the committed per-phase default" in authorization


def test_setup_states_phase_only_execution_selection_and_its_precedence():
    """The skill must teach the implemented model, not a role-keyed one: a
    role selects no execution setting, the four layers are named in order,
    and the retired format-1 config is named as something WFC refuses."""
    section = _setup_section("## Execution bindings and adapters")
    setup = _normalized(section)
    assert "Execution is selected **by executing phase**, never by workflow role" in setup
    assert "a role grants authority and selects no model, adapter or reasoning level" in setup
    assert "`--execution-default FIELD=VALUE`" in setup
    assert "`--execution-override PHASE.FIELD=VALUE`" in setup
    assert "phase-specific beats Run-wide, and inside each the command line beats the committed config" in setup
    assert "one `independent_reviewer` role can take two review models" in setup
    assert "a role name is just an unknown phase" in setup
    assert "with role-keyed `default_execution`, is retired: WFC refuses it" in setup
    # No role-keyed binding example may survive in the skill.
    assert "default_execution:\n  worker:" not in section
    assert "ROLE.FIELD" not in _all_skill_text()


def test_setup_states_the_api_billing_rules():
    """Slice S2 of FTR-WFC-ANTHROPIC-API-ADAPTER: the minimum Level-1
    guidance -- the field and its cap, that billing is the human's decision,
    the key-file variable with the never-read and never-export rules, and
    where the selection is shown."""
    section = _setup_section("## Execution bindings and adapters")
    assert "A Claude phase's `access` is `subscription` (default) or `api_key`" in section
    assert "requires `max_budget_usd`, a per-invocation cap, not a Run budget" in section
    assert "It is the human's billing decision: never select it yourself." in section
    assert "exports `WFC_ANTHROPIC_API_KEY_FILE`" in section
    assert "never read that file and never export `ANTHROPIC_API_KEY`" in section
    assert "`wfc plan` shows access and cap per phase" in section


def test_the_skill_states_the_api_access_facts_and_limits_of_the_close_out():
    """Slice S5 of FTR-WFC-ANTHROPIC-API-ADAPTER: the authority facts, the
    mixed-Run authentication rule, how to read the report's access lines and
    estimate, and the limits as observed -- never stronger than the records."""
    setup = _setup_section("## Execution bindings and adapters")
    assert "are the human's authority facts: never add, raise or drop them yourself" in setup
    assert "never print, copy, commit or record it" in setup
    assert "still needs `WFC_BOUNDARY_AUTHENTICATION_PATH`" in setup
    assert "an all-`api_key` Run needs none" in setup
    assert "without the managed `.gitignore` block makes the archive refuse" in setup
    stops = _normalized((SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8"))
    assert "`api_key_helper/apiKeyHelper (matched)`" in stops
    assert "never the bill and never summed across modes" in stops
    assert "`billed_usage_unmeasured` names a Hop of unknown usage and cost" in stops
    assert "observed on Claude Code `2.1.322` only and not guaranteed" in stops
    assert "an estimate-based stop per invocation that was overshot" in stops
    assert "only the Console limit is server-side, untested" in stops
    assert "under `direct` by the provider's own permission layer, not a WFC filesystem boundary" in stops
    assert "Other read paths and adversarial agents were not tested" in stops
    for text in (setup, stops):
        assert "guaranteed by WFC" not in text


def test_the_clarification_is_host_neutral():
    """One text serves both hosts. Codex already complied in the
    qualification; nothing in the new wording may address either host."""
    authorization = _skill_section("## Authorization")
    loop = _skill_section("## The loop")
    for host in ("Claude", "Codex", "claude_cli", "codex_cli"):
        assert host not in authorization, f"the Authorization rules name the host {host!r}"
        assert host not in loop, f"the loop names the host {host!r}"


# ==========================================================================
# WI-WFC-DEPENDENCY-DISCOVERY-001: before a new consumer's first Run, the
# skill must point at reading what the repository already documents --
# never a guess -- and at a read-only, no-provider-Hop check of tool
# visibility and executability, reported once to the maintainer rather than
# discovered piecemeal across Hops. These guards pin the section's presence,
# its sources, its boundary and its reuse of the existing preparation
# mechanisms; none pins a whole sentence.
# ==========================================================================

DEPENDENCY_DISCOVERY_HEADING = "## Dependency discovery before a first Run"


def _dependency_discovery_section() -> str:
    return _setup_section(DEPENDENCY_DISCOVERY_HEADING)


def test_dependency_discovery_section_exists_and_is_linked_from_the_loop():
    skill_text = SKILL_FILE.read_text(encoding="utf-8")
    assert "references/setup.md" in skill_text
    setup_text = (SKILL_ROOT / "references/setup.md").read_text(encoding="utf-8")
    assert DEPENDENCY_DISCOVERY_HEADING in setup_text


def test_dependency_discovery_names_every_documented_source():
    section = _dependency_discovery_section()
    assert "Before a new consumer's first `wfc plan` or `wfc run`" in section
    for source in (
        "README",
        "developer guide",
        "build file",
        "dependency manifest",
        "CI configuration",
        "`AGENTS.md`",
        "`CLAUDE.md`",
        "`docs/operator-notes.md`",
    ):
        assert source in section, f"dependency discovery drops the source {source!r}"


def test_dependency_discovery_distinguishes_documented_from_assumed():
    section = _dependency_discovery_section()
    assert "read what it already documents instead of assuming it" in section
    assert "distinct from your own assumption" in section


def test_dependency_discovery_verification_is_read_only_and_no_hop():
    section = _dependency_discovery_section()
    assert "without a provider Hop" in section
    assert "command -v TOOL" in section
    assert "TOOL --version" in section
    assert "read-only" in section
    assert "cannot guarantee dispatch inside the Execution Boundary" in section


def test_dependency_discovery_reuses_existing_mechanisms_not_a_new_one():
    section = _dependency_discovery_section()
    assert "checkout_preparation_hook" in section
    assert "WFC_PREPARE_PATH_PREPEND" in section
    assert "parallel dependency manager" in section
    assert "Never install or change the host without authorization" in section


def test_dependency_discovery_ends_in_one_aggregated_report():
    section = _dependency_discovery_section()
    assert "one report to the maintainer before the first Run" in section


def test_dependency_discovery_section_names_no_consumer_specific_token():
    """The generic-skill guard above already covers this across every file;
    this is a tighter, section-scoped restatement so the guidance cannot
    regress by naming this repository's own build tool or test runner."""
    section = _dependency_discovery_section()
    for token in CONSUMER_SPECIFIC_TOKENS:
        assert token not in section, f"dependency discovery names consumer-specific token {token!r}"


# ==========================================================================
# WI-WFC-BOUNDARIES-SKILL-A2-001: the skill must state WFC's actual
# boundaries and whose responsibility each side is -- the human above both
# levels, a Hop's inability to widen its own projected authority, governance
# read but not written, Git-pinned versioned inputs, the consumer owner's
# dependencies, and a qualification Commission that is a recommendation and
# proves only what it tried. Each guard below checks a claim that is true of
# the implemented contracts in this tree, not a wording.
# ==========================================================================

TOOL_POLICY_HEADING = "## Host toolchain, WFC boundary, provider tool policy"
QUALIFICATION_HEADING = "## Qualifying a new environment"


def _commission_section(heading: str) -> str:
    return _normalized(_skill_section(heading, SKILL_ROOT / "references/commission.md"))


def test_the_human_stands_above_both_levels_and_no_commit_replaces_an_approval():
    """`--yes` and a Commission commit are records, not approvals
    (`frontdoor/lifecycle.py` never verifies that the human spoke). The entry
    file must say so where it introduces the two levels."""
    what_this_is = _normalized(_skill_section("## What this is"))
    assert "Above both is the human" in what_this_is
    assert "neither holds nor replaces an approval the human must give" in what_this_is
    assert "records a decision, never makes one" in what_this_is


def test_a_hop_cannot_widen_its_own_projected_authority():
    """Level 0 projects each Hop's scope, actions, routes and Finding rights,
    and agents never write to Git: a Hop reports a `CommitIntent` and the
    Coordinator commits (`git_facts.bounded_path_commit`)."""
    what_this_is = _normalized(_skill_section("## What this is"))
    assert "Level 0 projects each Worker or Reviewer Hop its own bounded authority" in what_this_is
    assert "which that Hop cannot widen" in what_this_is
    assert "the Coordinator commits" in what_this_is


def test_governance_is_readable_from_a_run_but_never_writable_by_one():
    """Two distinct refusals, both real: `commissioning.compile_commission`
    refuses a Consumer Request scope inside the governance directory or at
    the guidance path, and `operator._admit_a1` refuses a phase whose
    `authorized_scope` overlaps the policy's `governance_paths`. The skill
    must carry the read/write asymmetry and both refusals."""
    entry = _normalized(_skill_section("## What this is"))
    assert "Governance a Run reads is not governance it may write" in entry
    section = _commission_section("## Scope and the scope ceiling")
    assert "Governance is readable, never writable, from inside a Run" in section
    assert "in every Hop's checkout" in section
    assert "refuses a scope path at or inside the governance directory or the guidance path" in section
    assert "authorized scope overlaps the policy's governance paths" in section
    assert "Changing governance is the maintainer's own commit" in section


def test_versioned_inputs_are_git_pinned_and_an_uncommitted_config_is_insufficient():
    """`frontdoor/verify.verify_commission` re-reads the Request, the Consumer
    Config and every compiled file with `_tree_text` at the Commission commit,
    and the guidance both there and at its pinned `source_commit`; a mismatch
    is `inconsistent`, raised after `_do_commit` spent the lifecycle. The
    authored task document and the emitted request are plain filesystem paths
    (`wfc run --request`), so the operator commits neither: `wfc run` commits
    their compiled form inside the bundle."""
    section = _commission_section("## Task document")
    assert "Every versioned input is read from Git, not the working tree" in section
    assert "at that Commission commit" in section
    assert "every compiled file (work item, profile, policy, components, task)" in section
    assert "the guidance also at its own pinned `source_commit`" in section
    assert "The Consumer Config must therefore be committed there" in section
    assert "an untracked or ignored working-tree copy" in section
    assert "fails post-commit verification as `inconsistent`" in section
    assert "lifecycle already spent" in section
    assert "Neither the task document nor the emitted request is yours to commit" in section
    assert "both are authored outside the repository (`wfc run --request`)" in section


def test_three_tool_policies_are_distinguished_and_the_consumer_owns_its_stack():
    """The host toolchain, WFC's own boundary and the provider CLI's tool
    policy are separate; the consumer's owner is responsible for the complete
    direct and transitive dependency set and for authorizing grants."""
    section = _setup_section(TOOL_POLICY_HEADING)
    assert "Three stacked policies; none implies another" in section
    assert "The host toolchain is the consumer owner's" in section
    for duty in (
        "document tools, versions, bootstrap and checks",
        "supply a reproducible environment",
        "own the complete direct *and* transitive dependency set",
        "expressly authorize any grant a stack needs",
    ):
        assert duty in section, f"the consumer owner's duty {duty!r} is not stated"
    assert "The provider CLI then applies its own tool policy" in section
    assert section.index("host toolchain") < section.index("The provider CLI then applies")


def test_the_boundary_section_promises_no_isolation_and_no_sandboxed_evidence():
    """No accidental security guarantee: `_system_view_args` unshares no
    network namespace, and `evidence.ProductionEvidenceRunner` runs each
    command with `subprocess.Popen` on the host, never inside the view."""
    section = _setup_section(TOOL_POLICY_HEADING)
    assert "WFC enforces its own authorized boundaries and only those" in section
    assert "nor confinement of the network" in section
    assert "nor that Coordinator evidence commands run inside the view" in section
    assert "they run on the host, so a gate passing there proves nothing about a Hop's view" in section
    assert "promises neither that a consumer's grants suffice for an arbitrary stack" in section
    combined = _all_skill_text().lower()
    for overclaim in ("fully isolated", "complete isolation", "guarantees isolation", "cannot escape"):
        assert overclaim not in combined, f"the skill must not claim {overclaim!r}"


def test_executable_visibility_grants_nothing_else_and_names_no_stack_specific_mount():
    """`operator._preflight_boundary` checks only that the *provider*
    executable resolves under a view-visible root; every other need of a tool
    is a separate grant or host fact. The illustration must stay an
    illustration: no mount, bind or path is prescribed for a stack."""
    section = _setup_section(TOOL_POLICY_HEADING)
    assert "Visibility of an executable is not a grant of what it needs" in section
    for need in (
        "project files outside the authorized scope",
        "a writable working directory",
        "a cache or home",
        "the further programs it invokes",
        "credentials and network are each separate",
    ):
        assert need in section, f"the visibility rule drops {need!r}"
    assert "`npm init` can create `package.json`" in section
    assert "other `npm` operations also want existing files, a writable cache and fetched resources" in section
    assert "other stacks want the analogous things" in section
    assert "never by installing anything or widening a sandbox" in section
    for prescription in ("--ro-bind", "--bind", "node_modules", "mount it", "add a mount"):
        assert prescription not in section, f"the section prescribes a stack-specific mount: {prescription!r}"


def test_stable_repository_boundary_is_separated_from_each_runs_authorized_grant():
    """`boundary:` and `checkout_preparation_hook:` are committed repository
    facts; scope, program and Hop budget are per-Commission human decisions.
    A task declares no grant: read-only development resources come only from
    the committed Consumer Config's `development_environment` (S6 of
    FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION, which replaced the former "no
    resources or mounts DSL" statement), and `execution_launcher
    .derive_boundary_grant` derives every writable repository path from the
    authorized scope alone."""
    section = _commission_section(QUALIFICATION_HEADING)
    assert "stable, versioned repository facts" in section
    assert "change only by the maintainer's own commit" in section
    assert "scope, program and Hop budget are each Commission's own human-authorized grant" in section
    assert "Widening either needs express authorization" in section
    assert "a task declares no grant" in section
    assert "read-only development resources come only from the committed `development_environment`" in section
    assert "Under `bubblewrap` a Hop's writable paths are derived from its authorized scope alone" in section
    # `boundary: direct` is the committed default: no confinement at all, so
    # the skill must not read the sandbox back into it.
    assert "under `direct` nothing is confined and the post-Hop scope check" in section


def test_the_qualification_commission_is_a_recommendation_not_an_admission_step():
    """Nothing in `commissioning`/`operator` admission requires a prior
    qualification Run, so the skill must propose one without inventing a
    precondition -- and it is a real `simple@v1` provider invocation."""
    section = _commission_section(QUALIFICATION_HEADING)
    assert "For a first setup, or after a material boundary or toolchain change" in section
    assert "*consider proposing*" in section
    assert "a recommendation, never an admission step" in section
    assert "bounded `simple@v1` Commission" in section
    assert "a real provider invocation" in section
    assert "the operations the maintainer picked as representative" in section
    assert "recording what each needed and under what conditions" in section


def test_qualification_proves_only_what_it_tried_and_nothing_is_automatic():
    section = _commission_section(QUALIFICATION_HEADING)
    assert "It qualifies only what it tried" in section
    assert "no perfect isolation, no automatic qualification of an untried stack" in section


def test_the_new_boundary_guidance_names_no_consumer_specific_token():
    for section in (
        _setup_section(TOOL_POLICY_HEADING),
        _commission_section(QUALIFICATION_HEADING),
    ):
        for token in CONSUMER_SPECIFIC_TOKENS:
            assert token not in section, f"the boundary guidance names consumer-specific token {token!r}"


# ==========================================================================
# WI-WFC-SKILL-AUTONOMY-FRICTION-004: friction-log entries 37/38/41 showed
# accumulated authorization rules impairing delegated autonomy (repeated asks
# for a config migration and a Hop-budget extension an already-given
# instruction covered), a distinct scope-discovery gap, a Worker contract
# violation that repeating an instruction does not reliably prevent, and
# monitoring cadence left unquantified. These guards pin the resolved wording
# -- never weakening item 5's actual, never-delegated limits -- and the three
# authorized-consequence-vs-unapproved-equivalent scenarios the maintainer
# asked to be distinguished: config migration, scope expansion and budget
# extension.
# ==========================================================================


def test_narrow_reading_names_the_four_kinds_of_undecided_fact():
    authorization = _normalized(_skill_section("## Authorization"))
    assert "name which of" in authorization
    assert "an actual limit item 5 never delegates" in authorization
    assert "a decision the human already gave (item 3)" in authorization
    assert "Level 1's own proposal or interpretation" in authorization
    assert "a requirement this skill itself states" in authorization


def test_a_launch_grants_nothing_but_an_already_given_instruction_is_not_reasked():
    authorization = _normalized(_skill_section("## Authorization"))
    assert "A launch grants nothing by itself; an instruction already given is not re-asked." in authorization
    assert "never itself authorizes an item-5 act" in authorization
    assert "needs no second ask when" in authorization
    assert "raise every genuinely undecided one together, not one at a time" in authorization


def test_an_item_5_act_the_human_never_addressed_stays_a_new_ask():
    """The other half of item 6: tracing a likely consequence early never
    turns Level 1's own judgement that it is probably wanted into the human's
    decision -- an unapproved scope expansion or migration is still asked."""
    authorization = _normalized(_skill_section("## Authorization"))
    assert (
        "An item-5 act the human never actually addressed stays a new ask, "
        "however strongly the broader goal seems to need it" in authorization
    )
    assert "Level 1's own judgement that it is probably wanted is never the human's decision" in authorization
    # Item 5's actual limits are not weakened by item 6 standing next to them.
    assert "widening scope, authority, program or Hop budget" in authorization
    assert authorization.index("Never delegated by a launch") < authorization.index(
        "A launch grants nothing by itself"
    )


def test_budget_extension_already_given_counts_but_is_still_never_self_granted():
    """The budget-extension scenario: an already-given instruction settles a
    later `wfc extend-budget`, but the agent still never grants it itself and
    an instruction that was never given is still a new ask."""
    commission = _normalized((SKILL_ROOT / "references/commission.md").read_text(encoding="utf-8"))
    assert (
        "only on the maintainer's explicit instruction in the current session -- "
        "already given counts, a launch never substitutes for it" in commission
    )
    assert "an agent never extends a budget on its own" in commission


def test_scope_expansion_already_authorized_proceeds_but_unapproved_stays_an_ask():
    """The scope-expansion scenario: item 5 lists widening scope as never
    delegated by a launch alone, item 6's 'an extension a stated delegation
    already covers' lets an already-authorized widening proceed with no
    second ask, and its other half still makes an unaddressed widening a new
    ask -- in that document order."""
    authorization = _normalized(_skill_section("## Authorization"))
    never_delegated = authorization.index("widening scope, authority, program or Hop budget")
    already_covers = authorization.index("an extension a stated delegation already covers")
    no_second_ask = authorization.index(
        "needs no second ask when the later act actually falls inside what was said"
    )
    stays_new_ask = authorization.index(
        "An item-5 act the human never actually addressed stays a new ask"
    )
    assert never_delegated < already_covers < no_second_ask < stays_new_ask


def test_configuration_change_already_authorized_proceeds_but_unapproved_stays_an_ask():
    """The config-migration scenario: item 5 lists a configuration change as
    never delegated by a launch alone, item 6's already-given-instruction
    clause lets a previously authorized configuration change proceed with no
    second ask, and its other half still makes an unaddressed configuration
    change a new ask -- in that document order."""
    authorization = _normalized(_skill_section("## Authorization"))
    never_delegated = authorization.index("a push, tag, publication or configuration change")
    already_given = authorization.index(
        "a standing instruction, an approved decomposition, or this session's "
        "own earlier words covering the later act"
    )
    no_second_ask = authorization.index(
        "needs no second ask when the later act actually falls inside what was said"
    )
    stays_new_ask = authorization.index(
        "An item-5 act the human never actually addressed stays a new ask"
    )
    assert never_delegated < already_given < no_second_ask < stays_new_ask


def test_monitoring_cadence_states_a_15_minute_default_and_that_sessions_can_stop():
    loop = _normalized(_skill_section("## The loop"))
    assert "about 15 minutes by default" in loop
    assert "adjustable to what the human asks" in loop
    assert "never a one-minute poll" in loop
    assert "A monitor or this session can stop before the Run does" in loop
    assert "re-read `wfc status` instead of assuming either is still active" in loop


def test_scope_discovery_generalizes_beyond_moves_and_deletes():
    """Friction-log entry 37: the scope-discovery error omitted test files a
    behaviour change needed, which is not a move or a delete, so the existing
    retired-phrase search is not the whole rule."""
    section = _commission_section("## Scope and the scope ceiling")
    assert "The same tracing applies to a behaviour change that is not a move or delete" in section
    assert "search for every caller and coupled test the change affects" in section


def test_worker_contract_violation_reminder_is_named_as_preparation_not_a_proven_remedy():
    """Friction-log entry 37: a Worker combining an escalation with a
    CommitIntent is a Worker contract violation, and repeating the task-text
    instruction is not an established remedy for it."""
    commission = _normalized((SKILL_ROOT / "references/commission.md").read_text(encoding="utf-8"))
    assert (
        "Stating this is necessary preparation, not a proven remedy -- a Worker "
        "may still combine them" in commission
    )
    assert "work it through `stops-and-evidence.md`'s recovery table" in commission
    assert "rather than treat repeating the instruction as having fixed it" in commission


def test_authorization_item_numbering_stays_internally_consistent_after_the_new_item():
    """Inserting item 6 renumbers the two trailing items; every internal
    cross-reference must point at the item that now actually holds that
    rule, with no stale reference left behind."""
    authorization = _normalized(_skill_section("## Authorization"))
    assert "7. **The record.**" in authorization
    assert "8. **The reserved go.**" in authorization
    assert "9. **Own-worktree cleanup.**" in authorization
    skill = _normalized(SKILL_FILE.read_text(encoding="utf-8"))
    assert "(Authorization item 9)" in skill
    assert "(Authorization item 8)" not in skill
    # Item 5 keeps its number and its own self-reference in item 9.
    assert "Not withheld by item 5" in authorization


# ==========================================================================
# WI-SKL-001: skill curation before the next Runtime promotion. Git read and
# Context Sculpting each get a findable section of their own; their
# configuration, prerequisites, limits and non-guarantees are stated; the
# Codex executable/credential pairing is named; stale release phrases are
# gone. Where the skill names an implementation fact (a refusal name, a tool
# name, a stop), the guard checks it against the real module.
# ==========================================================================


def _context_view_section() -> str:
    return _commission_section(CONTEXT_VIEW_HEADING)


def test_git_read_and_context_view_are_findable_from_the_loop():
    """Progressive disclosure: the drafting step says that both exist and in
    which reference each is described."""
    loop = _normalized(_skill_section("## The loop"))
    drafting = loop[loop.index("2. Draft the Commission") : loop.index("3. Preview with `wfc plan`")]
    assert "Under `bubblewrap`, also what each phase can read" in drafting
    assert "`context_view` (same reference)" in drafting
    assert "the committed `git_read` (`references/setup.md`)" in drafting
    assert CONTEXT_VIEW_HEADING in (SKILL_ROOT / "references/commission.md").read_text(encoding="utf-8")
    assert GIT_READ_HEADING in (SKILL_ROOT / "references/setup.md").read_text(encoding="utf-8")


def test_context_view_is_written_into_the_request_yaml_and_bubblewrap_only():
    """`frontdoor/plan.py`: the plan flags declare no `context_view`; the key
    is written in the Consumer Request YAML `wfc run --request` reads, so a
    preview built from flags carries none."""
    section = _context_view_section()
    assert "under `boundary: bubblewrap` only" in section
    assert "never what it may write" in section
    assert "No `wfc plan` or `wfc request` flag exists" in section
    assert "write the key into the Consumer Request YAML `wfc run --request` reads" in section
    assert "`wfc plan` cannot preview it" in section
    assert "No `editable`: writing comes only from `scope` and `durable_artifacts`" in section
    raw = _skill_section(CONTEXT_VIEW_HEADING, SKILL_ROOT / "references/commission.md")
    example = raw[raw.index("```yaml") + len("```yaml") : raw.index("```", raw.index("```yaml") + 7)]
    states = {entry["state"] for entry in yaml.safe_load(example)["context_view"]}
    assert states == {"visible", "hidden", "retrievable"}, "the example must parse and show every state"


def test_context_view_names_every_refusal_the_implementation_raises():
    from workflow_coordinator import model

    section = _context_view_section()
    for name in (
        model.CONTEXT_VIEW_REQUIRES_BUBBLEWRAP,
        model.HIDDEN_PATH_READABLE_THROUGH_GIT_READ,
        model.VIEW_DECLARATION_INSIDE_WRITE_GRANT,
    ):
        assert f"`{name}`" in section, f"the context_view section drops the refusal {name!r}"
    assert "refuses by name before authorization, lifecycle unconsumed" in section
    assert "`git_read.phases` is the maintainer's configuration" in section
    assert "an absent or symlinked path" in section
    assert "over the snapshot limits" in section


def test_retrievable_serves_committed_content_through_the_real_tools():
    from workflow_coordinator import retrieval

    section = _context_view_section()
    assert "`wfc_retrieval`" in section
    for tool in retrieval.TOOLS:
        assert f"`{tool}`" in section, f"the context_view section drops the retrieval tool {tool!r}"
    assert "serve its *committed* content at the Hop base" in section
    assert "never uncommitted or ignored files" in section
    assert "an earlier Hop's commit only from the next Hop on" in section


def test_context_view_states_its_non_guarantees_and_the_task_text_channel():
    section = _context_view_section()
    assert "**Not confidentiality.**" in section
    assert "closes only WFC's own channels inside that Hop" in section
    assert "The task text is an information channel" in section
    assert "never name there what a phase must not see" in section
    assert "the network and other phases are not covered" in section
    assert "`git_read` also reads `retrievable` content" in section
    assert "Gates run on the host and see everything" in section
    for overclaim in ("confidential content is protected", "guarantees confidentiality"):
        assert overclaim not in _all_skill_text().lower()


def test_context_view_states_the_capability_gaps_plainly():
    section = _context_view_section()
    assert "capability gaps CG-1 to CG-5" in section
    for gap in ("(CG-1)", "(CG-3)", "(CG-4)", "(CG-5)"):
        assert gap in section, f"the context_view section drops the capability gap {gap}"
    assert "CG-2 is solved only for a phase's own new durable artifact" in section


def test_codex_executable_and_credential_pairing_is_named_with_its_failure():
    """CX-L operator finding: a wrong `--executable`/authentication-path
    pairing for Codex surfaced as a bare provider error in a charged Hop.
    `frontdoor/lifecycle._refuse_cross_adapter_executable_mismatch` refuses
    only a bare name of the other adapter's binary. The charged-Hop failure is
    Codex's alone: every Claude dispatch runs the pre-dispatch `auth status`
    check (`operator` sets `check_authentication`), which refuses a wrong
    binary or credential before the provider starts."""
    from workflow_coordinator.claude_adapter import ClaudeCliAdapter

    assert "check_authentication" in {field.name for field in fields(ClaudeCliAdapter)}
    section = _setup_section("## Bubblewrap readiness")
    assert "It must be the effective adapter's own credential" in section
    assert "`auth.json` in a fresh `CODEX_HOME`" in section
    assert "Claude's pre-dispatch authentication check refuses a mismatch by name, uncharged" in section
    assert "For Codex, beyond the bare-name refusal" in section
    assert "fails only in a charged Hop, as a bare provider error" in section
    assert "Beyond the bare-name refusal" not in section, "the charged-Hop sentence must stay limited to Codex"
    bindings = _setup_section("## Execution bindings and adapters")
    assert "WFC rejects a bare `--executable` resolving to the other adapter's known binary" in bindings


def test_stops_reference_names_both_sidecar_stops_and_the_archived_call_logs():
    from workflow_coordinator.operator import GIT_READ_NOT_INITIALIZED, RETRIEVAL_NOT_INITIALIZED

    stops = _normalized((SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8"))
    for name in (GIT_READ_NOT_INITIALIZED, RETRIEVAL_NOT_INITIALIZED):
        assert f"`{name}`" in stops
    assert "recover it as any `reconcile_required` Run, after correcting the setup defect" in stops
    assert "`git-read.jsonl`, `retrieval.jsonl`: calls and their metadata, never answer content" in stops


def test_refused_prelaunch_before_authorization_is_stated_as_recording_no_lifecycle():
    """`frontdoor/lifecycle._authorize` raises a context-view, required-input
    (`required_input_absent`), Git-read or provider-environment
    `refused_prelaunch` before the `authorized` journal record, so the same
    checkout can run again."""
    stops = _normalized((SKILL_ROOT / "references/stops-and-evidence.md").read_text(encoding="utf-8"))
    assert "can come before it, recording none (`no_lifecycle`)" in stops
    assert "`wfc run` it again while `wfc status` shows `no_lifecycle`" in stops


def test_no_stale_release_phrase_survives_outside_the_bumped_pins():
    """`scripts/wfc_release_prepare.py` bumps the tag-pinned URLs and the
    install pin only; a free-standing version phrase beside them goes stale
    at the next release, as "as released with v0.1.0b1" and "for 0.1.0b2"
    had."""
    for path in ALL_SKILL_FILES:
        text = path.read_text(encoding="utf-8")
        assert "as released with" not in text, path.name
        unpinned = re.sub(r"/blob/v[^/]+/|workflow-coordinator==[^'\s]+", "", text)
        assert not re.search(r"\b0\.1\.0b\d", unpinned), f"{path.name} names a release outside its pins"
