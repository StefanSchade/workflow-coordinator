#!/usr/bin/env python3
"""Create a disposable WFC consumer demo workspace.

Standard library only. Writes exclusively inside the workspace directory
named on the command line; never deletes or overwrites anything; refuses a
target inside any Git work tree. Calls the installed ``wfc`` for every
WFC-owned write (``wfc init``); this script never writes a Consumer Config
or a Commission itself. It does seed the Evidence repository itself, with a
repository-local identity, before calling ``wfc init`` -- which then adopts
it (a documented ``wfc init`` outcome) rather than creating it, so the one
commit that step makes never depends on a host Git identity. With
``--evidence-repository PATH`` (or the ``evidence_repository`` parameter of
``create_workspace``, the importable entry) the kit seeds no Evidence
repository of its own: ``wfc init`` creates the one at ``PATH`` or adopts it
when it already exists, so one persistent Evidence repository outside the
workspace can serve several workspaces (``scripts/wfc_release_q1.py``). See
``docs/backlog/FTR-WFC-CONSUMER-DEMO-WORKSPACE.adoc`` for the specification
this implements (slice S1) and
``docs/backlog/BUG-WFC-CONSUMER-DEMO-KIT-GIT-IDENTITY.adoc`` for why.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

KIT_DIR = Path(__file__).resolve().parent
SEED_DIR = KIT_DIR / "seed"
REQUESTS_TEMPLATE_DIR = KIT_DIR / "requests"
MARKER_NAME = "WFC-DEMO-WORKSPACE"
GUIDANCE_PATH = ".wfc/governance/repository-policy.md"
DEMO_IDENTITY_NAME = "WFC Demo"
DEMO_IDENTITY_EMAIL = "wfc-demo@example.invalid"
# Duplicated from ``workflow_coordinator.frontdoor.config.evidence_gitignore_block``
# (the kit imports only the standard library): the exact managed block a
# freshly *created* Evidence repository carries, so the repository the kit
# seeds and ``wfc init`` adopts is byte-identical to one ``wfc init`` would
# have created itself.
EVIDENCE_GITIGNORE_BLOCK = (
    "# >>> wfc managed evidence raw-retention block (do not edit by hand) >>>\n"
    "archive/**/manifest.json\n"
    "archive/**/run/**\n"
    "archive/**/ops/**\n"
    "# <<< wfc managed evidence raw-retention block <<<\n"
)


class PreflightError(Exception):
    """A preflight check failed; nothing was created."""


class StepError(Exception):
    """A later step failed; the partial workspace is left in place."""


def _resolve_wfc(explicit: str | None) -> str:
    if explicit:
        return explicit
    from_env = os.environ.get("WFC_BIN")
    if from_env:
        return from_env
    return "wfc"


def _wfc_version_json(wfc_bin: str) -> str:
    try:
        result = subprocess.run(
            [wfc_bin, "--version", "--json"], capture_output=True, text=True
        )
    except OSError as error:
        raise PreflightError(f"could not run `{wfc_bin} --version --json`: {error}") from error
    if result.returncode != 0:
        raise PreflightError(
            f"`{wfc_bin} --version --json` exited {result.returncode}: {result.stderr.strip()}"
        )
    try:
        parsed = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise PreflightError(
            f"`{wfc_bin} --version --json` did not print a JSON object: {error}"
        ) from error
    if not isinstance(parsed, dict):
        raise PreflightError(f"`{wfc_bin} --version --json` did not print a JSON object")
    return result.stdout.strip()


def _nearest_existing_ancestor(path: Path) -> Path:
    candidate = path
    while not candidate.exists():
        if candidate.parent == candidate:
            return candidate
        candidate = candidate.parent
    return candidate


def _is_inside_git_work_tree(path: Path) -> bool:
    ancestor = _nearest_existing_ancestor(path)
    result = subprocess.run(
        ["git", "-C", str(ancestor), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True,
    )
    return result.returncode == 0


def _is_within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _check_evidence_repository(evidence: Path, workspace: Path) -> None:
    """Refuse an explicit Evidence repository location that cannot work, before
    anything is created: inside the workspace (it must outlive it), not a
    directory, or non-empty without being a Git repository root with an
    ``archive/`` directory (which ``wfc init`` would refuse after the workspace
    exists)."""
    if _is_within(evidence, workspace):
        raise PreflightError(
            f"the Evidence repository must be outside the workspace: {evidence} (workspace {workspace})"
        )
    if not evidence.exists():
        return
    if not evidence.is_dir():
        raise PreflightError(f"Evidence repository location exists and is not a directory: {evidence}")
    is_evidence_repository = (evidence / "archive").is_dir() and (evidence / ".git").exists()
    if any(evidence.iterdir()) and not is_evidence_repository:
        raise PreflightError(
            f"Evidence repository location is non-empty and is not a WFC Evidence repository: {evidence}"
        )


def _preflight(workspace: Path, wfc_bin: str, evidence_repository: Path | None = None) -> str:
    if sys.version_info < (3, 10):
        raise PreflightError(f"Python 3.10 or newer is required (found {sys.version.split()[0]})")
    if shutil.which("git") is None:
        raise PreflightError("`git` was not found on PATH")
    version_json = _wfc_version_json(wfc_bin)
    if workspace.exists():
        if not workspace.is_dir():
            raise PreflightError(f"workspace target exists and is not a directory: {workspace}")
        if any(workspace.iterdir()):
            raise PreflightError(f"workspace target exists and is not empty: {workspace}")
    elif not workspace.parent.is_dir():
        raise PreflightError(f"workspace target's parent directory does not exist: {workspace.parent}")
    if _is_inside_git_work_tree(workspace):
        raise PreflightError(f"workspace target is inside a Git work tree: {workspace}")
    if evidence_repository is not None:
        _check_evidence_repository(evidence_repository, workspace)
    return version_json


def _git(repository: Path, *args: str) -> None:
    result = subprocess.run(
        ("git", "-C", str(repository), "-c", "commit.gpgsign=false", *args),
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise StepError(f"`git {' '.join(args)}` failed in {repository}: {result.stderr.strip()}")


def _create_greeter_repository(workspace: Path) -> Path:
    greeter = workspace / "greeter"
    greeter.mkdir()
    _git(greeter, "init", "-q", "-b", "main")
    _git(greeter, "config", "user.name", DEMO_IDENTITY_NAME)
    _git(greeter, "config", "user.email", DEMO_IDENTITY_EMAIL)
    shutil.copytree(SEED_DIR, greeter, dirs_exist_ok=True)
    _git(greeter, "add", "-A")
    _git(greeter, "commit", "-q", "-m", "chore: seed demo repository")
    return greeter


def _create_evidence_repository(workspace: Path) -> Path:
    """Seed ``greeter-evidence`` with its own identity before ``wfc init`` runs.

    ``wfc init --evidence-repository`` creates a new Evidence repository or
    adopts an existing valid one (a Git repository root with an ``archive/``
    directory); both are documented outcomes. Seeding it here, exactly as
    ``_create_greeter_repository`` seeds ``greeter``, means the one commit
    this makes carries a repository-local identity the kit controls, so the
    later adopt step needs nothing from ``HOME`` or any ``XDG_*`` location.
    """
    evidence = workspace / "greeter-evidence"
    evidence.mkdir()
    archive_dir = evidence / "archive"
    archive_dir.mkdir()
    (archive_dir / ".gitkeep").write_text("", encoding="utf-8")
    (evidence / ".gitignore").write_text(EVIDENCE_GITIGNORE_BLOCK, encoding="utf-8")
    _git(evidence, "init", "-q", "-b", "main")
    _git(evidence, "config", "user.name", DEMO_IDENTITY_NAME)
    _git(evidence, "config", "user.email", DEMO_IDENTITY_EMAIL)
    _git(evidence, "add", "--", "archive/.gitkeep", ".gitignore")
    _git(evidence, "commit", "-q", "-m", "chore: initialize WFC Evidence repository")
    return evidence


def _run_wfc_init(wfc_bin: str, greeter: Path, evidence_location: str = "../greeter-evidence") -> None:
    # `wfc init` writes `boundary: bubblewrap` unless told otherwise. The kit's
    # rehearsals run a scripted stand-in for the provider on any host, so they
    # state `direct` explicitly and need no `bwrap`.
    result = subprocess.run(
        [
            wfc_bin, "init",
            "--repository", str(greeter),
            "--scope-ceiling", "greeter",
            "--scope-ceiling", "tests",
            "--scope-ceiling", "docs",
            "--max-autonomous-hops", "6",
            "--boundary", "direct",
            "--evidence-repository", evidence_location,
        ],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise StepError(f"`wfc init` failed: {result.stdout.strip()}\n{result.stderr.strip()}")
    _git(greeter, "add", ".wfc/config.yaml")
    _git(greeter, "commit", "-q", "-m", "chore: add WFC Consumer Config")


def _run_baseline_check(greeter: Path) -> None:
    result = subprocess.run(["sh", "checks/check.sh"], cwd=greeter, capture_output=True, text=True)
    if result.returncode != 0:
        raise StepError(
            f"`sh checks/check.sh` failed in the seeded repository: {result.stdout.strip()}\n"
            f"{result.stderr.strip()}"
        )
    status = subprocess.run(
        ("git", "-C", str(greeter), "status", "--porcelain"), capture_output=True, text=True,
    )
    if status.stdout.strip():
        raise StepError(
            "`sh checks/check.sh` left the tree unclean (a file Git does not ignore changed): "
            f"{status.stdout.strip()}"
        )


def _guidance_commit(greeter: Path) -> str:
    result = subprocess.run(
        ("git", "-C", str(greeter), "log", "-1", "--format=%H", "--", GUIDANCE_PATH),
        capture_output=True, text=True,
    )
    commit = result.stdout.strip()
    if result.returncode != 0 or not commit:
        raise StepError(f"could not resolve the guidance source commit for {GUIDANCE_PATH}")
    return commit


def _render_requests(workspace: Path) -> Path:
    destination = workspace / "requests"
    destination.mkdir()
    commit = _guidance_commit(workspace / "greeter")
    for template in sorted(REQUESTS_TEMPLATE_DIR.iterdir()):
        text = template.read_text(encoding="utf-8")
        text = text.replace("{{GUIDANCE_COMMIT}}", commit)
        (destination / template.name).write_text(text, encoding="utf-8")
    return destination


def _write_marker(workspace: Path, version_json: str) -> None:
    marker = workspace / MARKER_NAME
    marker.write_text(f"kit: {KIT_DIR}\nwfc --version --json: {version_json}\n", encoding="utf-8")


def _git_filter_notice(greeter: Path) -> str | None:
    result = subprocess.run(
        ("git", "config", "--get-regexp", r"^filter\..*\.(clean|process)$"),
        cwd=greeter, capture_output=True, text=True,
    )
    if not result.stdout.strip():
        return None
    return (
        "NOTICE: a Git filter (Git LFS included) is configured on this machine:\n"
        f"{result.stdout.strip()}\n"
        "A live Run will refuse its trusted commits while such a filter is configured. "
        "A rehearsal is affected only when the filter is configured at system level."
    )


def _print_layout(workspace: Path, version_json: str, evidence_repository: Path | None = None) -> None:
    print(f"{workspace}/")
    print(f"├── {MARKER_NAME}       marker: kit path, `wfc --version --json` output")
    print("├── greeter/                 consumer repository, branch main, no remote")
    print("│   └── .wfc/config.yaml     written by `wfc init`, committed by the kit")
    if evidence_repository is None:
        print("├── greeter-evidence/        Evidence repository, seeded by the kit, adopted by `wfc init`, no remote")
    print("├── requests/                rendered task documents and Consumer Requests")
    print("└── rehearsal-home/          HOME of rehearsals only; WFC lifecycle state lands here")
    print()
    if evidence_repository is not None:
        print(f"Evidence repository (outside the workspace, created or adopted by `wfc init`): {evidence_repository}")
        print()
    print(f"installed WFC version: {json.loads(version_json)['version']}")
    print()
    print("Next steps:")
    print(f"  python3 {KIT_DIR / 'rehearse.py'} {workspace} <scenario>   (offline, scripted; see scenarios/*.json)")
    print("  docs/operator_manual/ch09_consumer_quickstart/ for a live Run with your own")
    print("  provider credentials, in a fresh worktree of your own (a sibling of greeter/).")


def create_workspace(workspace: Path, wfc_bin: str, evidence_repository: Path | None = None) -> int:
    """Create the workspace and return the exit code (0, 1 or 2).

    ``evidence_repository`` is the importable form of ``--evidence-repository``:
    ``None`` keeps the default (the kit seeds ``greeter-evidence`` inside the
    workspace); a path puts the Evidence repository there instead, created by
    ``wfc init`` or adopted when it already is one. A relative path is resolved
    against the current directory.
    """
    if evidence_repository is not None:
        evidence_repository = Path(evidence_repository).resolve()
    try:
        version_json = _preflight(workspace, wfc_bin, evidence_repository)
    except PreflightError as error:
        print(f"make_workspace.py: {error}", file=sys.stderr)
        return 2

    workspace.mkdir(exist_ok=True)
    try:
        greeter = _create_greeter_repository(workspace)
        if evidence_repository is None:
            _create_evidence_repository(workspace)
            _run_wfc_init(wfc_bin, greeter)
        else:
            _run_wfc_init(wfc_bin, greeter, str(evidence_repository))
        _run_baseline_check(greeter)
        _render_requests(workspace)
        (workspace / "rehearsal-home").mkdir()
        _write_marker(workspace, version_json)
    except StepError as error:
        print(f"make_workspace.py: {error}", file=sys.stderr)
        print(f"the partial workspace was left in place: {workspace}", file=sys.stderr)
        print("remove it and start again; nothing is cleaned up automatically.", file=sys.stderr)
        return 1

    _print_layout(workspace, version_json, evidence_repository)
    notice = _git_filter_notice(workspace / "greeter")
    if notice:
        print()
        print(notice)
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path, help="path to the workspace directory to create")
    parser.add_argument("--wfc", default=None, help="the `wfc` executable (else $WFC_BIN, else PATH)")
    parser.add_argument(
        "--evidence-repository", type=Path, default=None, metavar="PATH",
        help="put the Evidence repository at PATH, outside the workspace, instead of seeding "
             "greeter-evidence inside it: `wfc init` creates it there or adopts it when it "
             "already is an Evidence repository (default: the kit seeds greeter-evidence)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    wfc_bin = _resolve_wfc(args.wfc)
    return create_workspace(args.workspace.resolve(), wfc_bin, args.evidence_repository)


if __name__ == "__main__":
    raise SystemExit(main())
