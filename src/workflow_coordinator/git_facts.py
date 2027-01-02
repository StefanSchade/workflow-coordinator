"""Direct Git facts and fail-closed Slice-2 transaction checks.

This is deliberately a small seam: every value below is obtained from Git, not
from an invocation result.  It neither invokes an agent nor repairs a checkout.
"""

from __future__ import annotations

import errno
import json
import os
import re
import subprocess
import hashlib
import stat
import tempfile
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from pathlib import PurePosixPath
from typing import Callable

from .model import CommitIntent, CommitPlan


class GitPreflightError(RuntimeError):
    """The repository is not a safe boundary for a coordinator Hop."""


class TrustedCommitError(GitPreflightError):
    """The narrow Coordinator-owned commit boundary refused or could not commit."""

    def __init__(self, message: str, *, delta: GitDelta | None = None) -> None:
        super().__init__(message)
        self.delta = delta


@dataclass(frozen=True)
class GitFacts:
    repository: Path
    head: str
    tracked_changes: tuple[str, ...]
    untracked_changes: tuple[str, ...]
    unresolved_submodules: tuple[str, ...]

    @property
    def clean(self) -> bool:
        return not self.tracked_changes and not self.untracked_changes


@dataclass(frozen=True)
class GitDelta:
    base_head: str
    end_head: str
    actual_commits: tuple[str, ...]
    changed_paths: tuple[str, ...]
    claimed_commits: tuple[str, ...]
    claim_mismatch: bool
    anomalies: tuple[str, ...]


@dataclass(frozen=True)
class TrustedCommit:
    """The only factual result of the Coordinator's one-commit write surface."""

    commit: str
    delta: GitDelta


@dataclass(frozen=True)
class NewPathCommitIntent:
    """A Coordinator-owned request to commit exact, newly created leaf files.

    Unlike ``model.CommitIntent`` (an agent's semantic request materialized
    inside a Hop), this is supplied directly by a Coordinator-owned caller
    acting outside any Hop -- the Front Door's Commission commit, the archive
    port -- and is never agent-authored.
    """

    paths: tuple[str, ...]
    subject: str


@dataclass(frozen=True)
class SalvageObject:
    """One untrusted, byte-addressed candidate object; never Git authority."""

    object_id: str
    path: str | None
    kind: str
    content: bytes
    content_kind: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


def salvage_inventory(
    repository: Path,
    *,
    base_head: str,
    allowed_paths: tuple[str, ...],
    max_objects: int = 128,
    max_object_bytes: int = 1_048_576,
    max_total_bytes: int = 8_388_608,
) -> tuple[SalvageObject, ...]:
    """Read a bounded candidate delta without touching Git or the worktree.

    The caller owns publication; this function deliberately has no write path.
    """
    identity = repository_identity(repository)
    _reject_unsafe_scope_special_files(identity, allowed_paths)
    # Git may refresh an index while comparing it with the worktree, even for
    # `diff`/`ls-files`.  Give the whole capture an isolated index copy so a
    # platform-specific refresh can never touch the registered checkout.
    copied_index = _isolated_index_copy(identity, prefix="wfc-salvage-index-")
    try:
        capture_env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_INDEX_FILE": str(copied_index)}
        if _run_git(identity, "cat-file", "-e", f"{base_head}^{{commit}}", env=capture_env).returncode:
            raise GitPreflightError("salvage base HEAD is not a commit")
        return _salvage_inventory_with_index(
            identity, base_head=base_head, allowed_paths=allowed_paths,
            max_objects=max_objects, max_object_bytes=max_object_bytes,
            max_total_bytes=max_total_bytes, env=capture_env,
        )
    finally:
        try:
            os.unlink(copied_index)
        except FileNotFoundError:
            pass


def _salvage_inventory_with_index(
    identity: Path, *, base_head: str, allowed_paths: tuple[str, ...], max_objects: int,
    max_object_bytes: int, max_total_bytes: int, env: dict[str, str],
) -> tuple[SalvageObject, ...]:
    """Capture helper using an isolated caller-owned Git index copy."""
    if not allowed_paths:
        raise GitPreflightError("salvage requires an explicit authorized scope")
    if max_objects < 1 or max_object_bytes < 1 or max_total_bytes < 1:
        raise GitPreflightError("salvage limits must be positive")
    def capture_git(*args: str, check: bool = True) -> str:
        completed = _run_git(identity, *args, env=env)
        if check and completed.returncode:
            raise GitPreflightError(completed.stderr.strip() or "Git command failed")
        return completed.stdout.strip()

    changed = tuple(filter(None, capture_git("diff", "--no-renames", "--no-ext-diff", "--name-only", base_head).splitlines()))
    outside = [
        path for path in changed
        if not any(path == root or path.startswith(f"{root.rstrip('/')}/") for root in allowed_paths)
    ]
    if outside:
        raise GitPreflightError("salvage tracked path is outside authorized scope: " + ", ".join(outside))
    binary_tracked = any(
        line.startswith("-\t") or line.split("\t", 1)[0] == "-"
        for line in capture_git("diff", "--no-renames", "--numstat", "--no-ext-diff", base_head).splitlines()
    )
    for path in changed:
        # A tracked change is not implicitly safe merely because Git can encode
        # it in a diff.  Existing worktree objects must remain ordinary files
        # below the checkout; deletions have no object to dereference.
        candidate = identity / path
        if not candidate.exists() and not candidate.is_symlink():
            continue
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(identity)
            metadata = candidate.lstat()
        except (OSError, ValueError) as error:
            raise GitPreflightError(f"salvage tracked path is unsafe: {path}") from error
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise GitPreflightError(f"salvage tracked path is not a regular in-repository file: {path}")
        if metadata.st_size > max_object_bytes:
            raise GitPreflightError(f"salvage tracked object exceeds size limit: {path}")
    diff = _run_git(identity, "diff", "--no-renames", "--binary", "--no-ext-diff", base_head, env=env).stdout.encode("utf-8")
    objects: list[SalvageObject] = []
    total_bytes = 0
    if diff:
        if len(diff) > max_object_bytes:
            raise GitPreflightError("salvage tracked diff exceeds object size limit")
        if len(diff) > max_total_bytes:
            raise GitPreflightError("salvage total bytes exceeds limit")
        objects.append(SalvageObject(
            "tracked-diff", None, "tracked_diff", diff,
            "binary" if binary_tracked else "text",
        ))
        total_bytes += len(diff)
        if len(objects) > max_objects:
            raise GitPreflightError("salvage object count exceeds limit")
    names = tuple(filter(None, capture_git("ls-files", "--others", "--exclude-standard").splitlines()))
    for path in names:
        if not any(path == root or path.startswith(f"{root.rstrip('/')}/") for root in allowed_paths):
            raise GitPreflightError(f"salvage untracked path is outside authorized scope: {path}")
        candidate = identity / path
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(identity)
            metadata = candidate.lstat()
        except (OSError, ValueError) as error:
            raise GitPreflightError(f"salvage path is unsafe: {path}") from error
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise GitPreflightError(f"salvage path is not a regular in-repository file: {path}")
        if metadata.st_size > max_object_bytes:
            raise GitPreflightError(f"salvage object exceeds size limit: {path}")
        try:
            content = resolved.read_bytes()
        except OSError as error:
            raise GitPreflightError(f"salvage path cannot be read: {path}") from error
        if len(content) != metadata.st_size or len(content) > max_object_bytes:
            raise GitPreflightError(f"salvage path changed during capture: {path}")
        if total_bytes + len(content) > max_total_bytes:
            raise GitPreflightError("salvage total bytes exceeds limit")
        try:
            content_kind = "text" if "\x00" not in content.decode("utf-8") else "binary"
        except UnicodeDecodeError:
            content_kind = "binary"
        objects.append(SalvageObject(
            f"untracked:{path}", path, "untracked_file", content, content_kind,
        ))
        total_bytes += len(content)
        if len(objects) > max_objects:
            raise GitPreflightError("salvage object count exceeds limit")
    return tuple(objects)


def _reject_unsafe_scope_special_files(repository: Path, allowed_paths: tuple[str, ...]) -> None:
    """Fail closed for special filesystem objects Git does not report as untracked.

    ``git ls-files --others`` omits objects such as FIFOs on some platforms.
    They are still candidate material below the authorized path and must not be
    silently ignored as though export had established a safe complete view.
    """
    def inspect(path: Path, *, display: str) -> None:
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            return
        except OSError as error:
            raise GitPreflightError(f"salvage path cannot be inspected: {display}") from error
        if stat.S_ISDIR(metadata.st_mode):
            try:
                with os.scandir(path) as entries:
                    for entry in entries:
                        inspect(Path(entry.path), display=f"{display.rstrip('/')}/{entry.name}")
            except OSError as error:
                raise GitPreflightError(f"salvage path cannot be inspected: {display}") from error
            return
        if not stat.S_ISREG(metadata.st_mode):
            raise GitPreflightError(f"salvage path is not a regular in-repository file: {display}")

    for allowed in allowed_paths:
        inspect(repository / allowed, display=allowed)


def salvage_omissions(repository: Path, *, allowed_paths: tuple[str, ...]) -> tuple[str, ...]:
    """Return auditable non-captured ignored paths without reading their bytes."""
    identity = repository_identity(repository)
    if not allowed_paths:
        raise GitPreflightError("salvage requires an explicit authorized scope")
    copied_index = _isolated_index_copy(identity, prefix="wfc-salvage-omissions-index-")
    try:
        completed = _run_git(
            identity, "ls-files", "--others", "--ignored", "--exclude-standard",
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_INDEX_FILE": str(copied_index)},
        )
        if completed.returncode:
            raise GitPreflightError(completed.stderr.strip() or "Git command failed")
        ignored = tuple(filter(None, completed.stdout.splitlines()))
    finally:
        try:
            os.unlink(copied_index)
        except FileNotFoundError:
            pass
    return tuple(
        f"ignored path omitted: {path}"
        for path in ignored
        if any(path == root or path.startswith(f"{root.rstrip('/')}/") for root in allowed_paths)
    )


_CONVENTIONAL_SUBJECT = re.compile(r"^[a-z][a-z0-9-]*(?:\([^)]+\))?!?: ")


GitCommand = Callable[..., str]


def _run_git(
    repository: Path,
    *args: str,
    env: dict[str, str] | None = None,
    trusted: bool = False,
) -> subprocess.CompletedProcess[str]:
    configuration = (
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "commit.gpgSign=false",
        "-c",
        "core.fsmonitor=false",
    ) if trusted else ()
    return subprocess.run(
        ("git", "-C", str(repository), *configuration, *args),
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        shell=False,
    )


def _run_git_raw(
    repository: Path, *args: str, env: dict[str, str] | None = None, trusted: bool = False,
) -> subprocess.CompletedProcess[bytes]:
    """Like ``_run_git`` but with undecoded stdout/stderr.

    A worktree path need not be valid UTF-8; a strict text decode of Git's
    output (as ``_run_git`` performs) raises ``UnicodeDecodeError`` for such a
    path, which would otherwise escape candidate preservation as an unhandled
    exception rather than a named, journaled refusal. This read-only helper
    lets a caller decode such output itself, with ``os.fsdecode`` symmetry.
    Git also reports an unindexable path (for example one it cannot open) in
    *stderr*, so any preservation-owned command that can fail on worktree
    content -- not only the status read -- needs this same undecoded path.
    """
    configuration = (
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "commit.gpgSign=false",
        "-c",
        "core.fsmonitor=false",
    ) if trusted else ()
    return subprocess.run(
        ("git", "-C", str(repository), *configuration, *args),
        check=False,
        text=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        shell=False,
    )


def _git(repository: Path, *args: str, check: bool = True) -> str:
    completed = _run_git(repository, *args)
    if check and completed.returncode:
        raise GitPreflightError(completed.stderr.strip() or "Git command failed")
    return completed.stdout.strip()


def _readonly_git(repository: Path, *args: str, check: bool = True) -> str:
    """Observe Git with optional index locks disabled.

    Git's otherwise read-only porcelain may refresh the index.  Salvage and
    ordinary observation promise not to alter the checkout, so keep those
    calls on this lock-free read path rather than the trusted-commit path.
    """
    environment = dict(os.environ)
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    completed = _run_git(repository, *args, env=environment)
    if check and completed.returncode:
        raise GitPreflightError(completed.stderr.strip() or "Git command failed")
    return completed.stdout.strip()


def _trusted_git_environment() -> dict[str, str]:
    """Keep ordinary process settings but remove every inherited Git control."""

    return {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}


def _trusted_git(repository: Path, *args: str, check: bool = True) -> str:
    """Run one internal trusted-commit Git command with fixed execution policy.

    This private helper is deliberately not a generic Git service.  It removes
    inherited Git routing/configuration controls, resolves hooks to ``/dev/null``
    (a non-writable non-directory), disables commit signing and fsmonitor, and
    never invokes a shell.  ``trusted_commit`` uses it for every Git subprocess it
    starts; read-only public observation intentionally retains ordinary Git policy.
    """

    completed = _run_git(
        repository,
        *args,
        env=_trusted_git_environment(),
        trusted=True,
    )
    if check and completed.returncode:
        raise GitPreflightError(completed.stderr.strip() or "Git command failed")
    return completed.stdout.strip()


def _git_succeeds(repository: Path, *args: str) -> bool:
    return _run_git(repository, *args).returncode == 0


def _trusted_git_succeeds(repository: Path, *args: str) -> bool:
    return _run_git(
        repository,
        *args,
        env=_trusted_git_environment(),
        trusted=True,
    ).returncode == 0


def _repository_identity(repository: Path, *, git_command: GitCommand) -> Path:
    """Return Git's resolved work-tree identity, rejecting non-repositories."""

    return Path(git_command(repository, "rev-parse", "--show-toplevel")).resolve()


def repository_identity(repository: Path) -> Path:
    return _repository_identity(repository, git_command=_readonly_git)


def repository_head(repository: Path) -> str:
    """Return HEAD using only ref plumbing, never a working-tree status read.

    Unlike ``observe_repository``, this runs no ``git status`` (or any other
    command that can consult a repository-configured ``core.fsmonitor``
    helper) -- it is nothing but ``git rev-parse HEAD``.
    """

    identity = _repository_identity(repository, git_command=_readonly_git)
    return _readonly_git(identity, "rev-parse", "HEAD")


def _contains_identity_token(subject: str, identity: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_-]){re.escape(identity)}(?![A-Za-z0-9_-])", subject) is not None


def commit_subject_error(subject: str, *, work_item_id: str, hop_id: str) -> str | None:
    """Apply the existing ordinary workflow-commit subject postcondition early."""

    if subject != subject.strip() or "\n" in subject or "\r" in subject:
        return "commit subject must be one non-empty line"
    if not _CONVENTIONAL_SUBJECT.match(subject):
        return "commit subject is not Conventional-Commit-compatible"
    if not _contains_identity_token(subject, work_item_id) or not _contains_identity_token(subject, hop_id):
        return "commit subject lacks WorkItem/Hop identity"
    return None


# --------------------------------------------------------------------------
# Coordinator-composed commit messages (FTR-WFC-STRUCTURED-COMMIT-MESSAGES).
#
# The agent supplies only semantic text (``CommitIntent.subject``); identity
# and process metadata come from the Coordinator's own data. The message is
# one subject line and, separated by one blank line, one trailer block. Git
# never reads the first paragraph as trailers, and every checked value is a
# single line, so no agent text can add, end or continue a trailer line.
# --------------------------------------------------------------------------

#: The trailer keys of a Hop's trusted commit, in the order they are written.
#: ``WFC-Requested-Route`` is the agent's own request at commit time; the
#: applied route exists only after the commit, the Evidence and routing, so no
#: commit can carry it.
HOP_COMMIT_TRAILER_KEYS = ("WFC-Work-Item", "WFC-Hop", "WFC-Phase", "WFC-Requested-Route")

#: The one trailer key of a Coordinator-originated (non-Hop) commit.
COMMIT_KIND_TRAILER_KEY = "WFC-Commit-Kind"


@dataclass(frozen=True)
class CommitMessage:
    """A composed commit message: one subject line and one trailer block.

    ``text`` is exactly what the trusted commit writes and what the
    post-commit observation must read back. An optional body
    (FTR-WFC-COMMIT-INTENT-BODY, not implemented) would be one more,
    separately validated paragraph between the subject and the trailer
    block; the trailer block stays the last paragraph.
    """

    subject: str
    trailers: tuple[tuple[str, str], ...] = ()

    @property
    def text(self) -> str:
        paragraphs = [self.subject]
        if self.trailers:
            paragraphs.append("\n".join(f"{key}: {value}" for key, value in self.trailers))
        return "\n\n".join(paragraphs)


def identity_suffix(*, work_item_id: str, hop_id: str) -> str:
    """The fixed identity suffix the Coordinator appends to a Hop subject."""

    return f"[{work_item_id}/{hop_id}]"


def _single_line_error(text: str, *, what: str) -> str | None:
    """Refuse anything that is not one trimmed, printable, encodable line.

    Beyond CR and LF this also refuses every other control character and the
    Unicode line and paragraph separators, so no value can look like more than
    one line to any reader, and lone surrogates that cannot reach Git intact.
    """

    if not text or text != text.strip() or "\n" in text or "\r" in text:
        return f"{what} must be one non-empty line"
    if any(unicodedata.category(character) in {"Cc", "Zl", "Zp"} for character in text):
        return f"{what} contains a control or line-separator character"
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return f"{what} is not encodable text"
    return None


def _checked_trailers(trailers: tuple[tuple[str, str], ...]) -> tuple[tuple[str, str], ...]:
    for key, value in trailers:
        if error := _single_line_error(value, what=f"{key} trailer value"):
            raise TrustedCommitError(error)
    return trailers


def compose_hop_commit_message(
    subject: str, *, work_item_id: str, hop_id: str, phase: str, requested_route: str,
) -> CommitMessage:
    """Compose a Hop's trusted commit message from the agent's semantic subject.

    The subject stays one Conventional-Commit-compatible line. A subject that
    already names both the WorkItem and the Hop as tokens (the legacy shape)
    is kept unchanged; any other gets the fixed suffix ``[WORK_ITEM/HOP]``.
    The four trailers carry only Coordinator-held values. ``requested_route``
    is the one agent-chosen value among them; like every value it must be one
    line, otherwise the commit is refused before anything is staged.
    """

    if error := _single_line_error(subject, what="commit subject"):
        raise TrustedCommitError(error)
    if not _CONVENTIONAL_SUBJECT.match(subject):
        raise TrustedCommitError("commit subject is not Conventional-Commit-compatible")
    legacy = _contains_identity_token(subject, work_item_id) and _contains_identity_token(subject, hop_id)
    composed = subject if legacy else f"{subject} {identity_suffix(work_item_id=work_item_id, hop_id=hop_id)}"
    if error := commit_subject_error(composed, work_item_id=work_item_id, hop_id=hop_id):
        raise TrustedCommitError(error)
    trailers = _checked_trailers(
        tuple(zip(HOP_COMMIT_TRAILER_KEYS, (work_item_id, hop_id, phase, requested_route)))
    )
    return CommitMessage(subject=composed, trailers=trailers)


def compose_coordinator_commit_message(
    subject: str, *, work_item_id: str, hop_id: str, commit_kind: str | None,
) -> CommitMessage:
    """Compose a Coordinator-originated commit message; the subject is never changed.

    The subject is validated exactly as before (``commit_subject_error``) and
    kept byte for byte, because a Commission retry adopts its commit by exact
    subject. ``commit_kind``, when given, adds the one ``WFC-Commit-Kind``
    trailer; without it the message is the bare subject, as before.
    """

    if error := commit_subject_error(subject, work_item_id=work_item_id, hop_id=hop_id):
        raise TrustedCommitError(error)
    trailers = () if commit_kind is None else ((COMMIT_KIND_TRAILER_KEY, commit_kind),)
    return CommitMessage(subject=subject, trailers=_checked_trailers(trailers))


def _commit_message(identity: Path, message: CommitMessage) -> None:
    """Write the one commit with exactly the composed message.

    ``--cleanup=verbatim`` keeps a repository's ``commit.cleanup`` or
    ``core.commentChar`` from rewriting a Coordinator-composed line.
    """

    try:
        _trusted_git(identity, "commit", "--no-verify", "--cleanup=verbatim", "-m", message.text, "--")
    except GitPreflightError as error:
        raise TrustedCommitError(f"commit failed: {error}") from error


def _observed_message(identity: Path, commit: str) -> str:
    """The complete committed message, read back for the post-commit check."""

    return _trusted_git(identity, "show", "-s", "--format=%B", commit)


def _normalized_path(path: str, *, context: str, allow_root: bool = False) -> str:
    if not path or path != path.strip() or "\\" in path:
        raise TrustedCommitError(f"{context} must be a normalized repository-relative path")
    candidate = PurePosixPath(path)
    if candidate.is_absolute() or any(part in {"", ".", ".."} for part in candidate.parts):
        raise TrustedCommitError(f"{context} must not escape the repository")
    normalized = candidate.as_posix()
    if normalized == "." and not allow_root:
        raise TrustedCommitError(f"{context} must name an explicit file path")
    if normalized != path:
        raise TrustedCommitError(f"{context} is ambiguous after normalization")
    return normalized


def _validated_intent_paths(intent: CommitIntent, allowed_paths: tuple[str, ...]) -> tuple[str, ...]:
    paths = tuple(_normalized_path(path, context="commit intent path") for path in intent.paths)
    if len(set(paths)) != len(paths):
        raise TrustedCommitError("commit intent has duplicate paths")
    scope = tuple(
        _normalized_path(path, context="authorized scope", allow_root=True) for path in allowed_paths
    )
    for path in paths:
        if not any(allowed == "." or path == allowed or path.startswith(f"{allowed}/") for allowed in scope):
            raise TrustedCommitError(f"commit intent path is outside authorized scope: {path}")
    return paths


def _changed_worktree_paths(
    repository: Path, *, git_command: GitCommand = _git
) -> tuple[str, ...]:
    """Return every non-ignored path differing from HEAD without broad staging."""

    modified = tuple(
        filter(None, git_command(repository, "diff", "--no-ext-diff", "--name-only", "HEAD").splitlines())
    )
    untracked = tuple(
        filter(None, git_command(repository, "ls-files", "--others", "--exclude-standard").splitlines())
    )
    return tuple(dict.fromkeys((*modified, *untracked)))


def _staged_paths(repository: Path, *, git_command: GitCommand = _git) -> tuple[str, ...]:
    """Return every staged leaf path, rename-blind like the other observations.

    ``--no-renames`` is not cosmetic here: with rename detection enabled a
    same-content delete plus add is reported as the destination only, so an
    exact-leaf comparison against a CommitIntent naming both leaves refused a
    legitimate rename (BUG-WFC-TRUSTED-COMMIT-RENAME-RECONCILIATION). Every
    other path projection in this module already passes the flag; staying
    rename-blind admits nothing, because the source leaf's authorization and
    its dirty state are checked on their own.
    """

    return tuple(
        filter(
            None,
            git_command(
                repository, "diff", "--no-renames", "--no-ext-diff", "--cached", "--name-only"
            ).splitlines(),
        )
    )


_REGULAR_STAGE_MODES = {"100644", "100755"}


def _staged_non_regular_paths(
    repository: Path, paths: tuple[str, ...], *, git_command: GitCommand
) -> tuple[str, ...]:
    """Return staged paths whose index entry mode is not an ordinary file.

    Guards the narrow window between the pre-staging ``lstat`` validation and
    the commit itself: a path swapped for a symlink (or anything else) right
    before ``git add`` staged it must never reach the committed tree, even
    though ``git add`` already staged it.
    """

    output = git_command(repository, "ls-files", "--stage", "--", *paths)
    offending: list[str] = []
    for line in filter(None, output.splitlines()):
        mode, remainder = line.split(" ", 1)
        _, path = remainder.split("\t", 1)
        if mode not in _REGULAR_STAGE_MODES:
            offending.append(path)
    return tuple(offending)


def _observe_repository(repository: Path, *, git_command: GitCommand) -> GitFacts:
    """Independently observe HEAD and Git's tracked/non-ignored worktree state."""

    identity = _repository_identity(repository, git_command=git_command)
    status = git_command(identity, "status", "--porcelain=v1", "--untracked-files=all")
    tracked: list[str] = []
    untracked: list[str] = []
    for line in status.splitlines():
        if line.startswith("?? "):
            untracked.append(line[3:])
        elif line:
            tracked.append(line)
    submodules = tuple(
        line for line in git_command(identity, "submodule", "status").splitlines() if line[:1] in {"-", "+"}
    )
    return GitFacts(
        repository=identity,
        head=git_command(identity, "rev-parse", "HEAD"),
        tracked_changes=tuple(tracked),
        untracked_changes=tuple(untracked),
        unresolved_submodules=submodules,
    )


#: The fixed Git lock and in-progress-operation markers whose presence makes
#: every other Git observation untrustworthy for a *mutating* decision
#: (checkpoint G6). A stale ``index.lock`` from a crashed Git process, or a
#: half-finished merge/rebase/cherry-pick, is exactly the state R-3 must
#: refuse rather than reason about.
GIT_DIRECTORY_LOCK_NAMES = (
    "index.lock",
    "HEAD.lock",
    "config.lock",
    "packed-refs.lock",
    "shallow.lock",
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "REBASE_HEAD",
    "BISECT_LOG",
    "rebase-merge",
    "rebase-apply",
)


def git_lock_files(repository: Path) -> tuple[str, ...]:
    """Observe, read-only, which Git locks or in-progress operations exist.

    Returns the names found, relative to the Git directory, in a stable
    order; an empty tuple means none of the fixed names above is present and
    no reference lock exists under ``refs/`` or ``logs/``. Bounded by
    construction: a fixed name list plus two narrow reference-tree walks,
    never a walk of the object store.

    Raises ``GitPreflightError`` when the Git directory itself cannot be
    resolved -- a caller must treat "cannot be evaluated" as "a lock may
    exist", never as "none".
    """

    identity = _repository_identity(repository, git_command=_readonly_git)
    directory = Path(_readonly_git(identity, "rev-parse", "--absolute-git-dir"))
    found: list[str] = []
    for name in GIT_DIRECTORY_LOCK_NAMES:
        if (directory / name).exists():
            found.append(name)
    for subdirectory in ("refs", "logs"):
        root = directory / subdirectory
        if not root.is_dir():
            continue
        try:
            found.extend(
                str(path.relative_to(directory)) for path in sorted(root.rglob("*.lock"))
            )
        except OSError:
            found.append(f"{subdirectory}/<unreadable>")
    return tuple(dict.fromkeys(found))


def observe_repository(repository: Path) -> GitFacts:
    identity = _repository_identity(repository, git_command=_readonly_git)
    copied_index = _isolated_index_copy(identity, prefix="wfc-observe-index-")
    try:
        environment = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_INDEX_FILE": str(copied_index)}

        def observation_git(repo: Path, *args: str, check: bool = True) -> str:
            completed = _run_git(repo, *args, env=environment)
            if check and completed.returncode:
                raise GitPreflightError(completed.stderr.strip() or "Git command failed")
            return completed.stdout.strip()

        return _observe_repository(identity, git_command=observation_git)
    finally:
        try:
            os.unlink(copied_index)
        except FileNotFoundError:
            pass


#: D4 (FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION, I-6, slice S5): agent-written
#: Git-ignored state inside a Hop's writable repository grants. The tracked and
#: non-ignored observation above never sees an ignored path, so a planted
#: ignored script, a changed ignored configuration or a poisoned ignored cache
#: would reach a later gate without passing scope or the trusted commit. The
#: Coordinator therefore fingerprints the ignored entries inside the grants
#: before the provider is dispatched and again before trusted evidence, and
#: refuses any difference by name. Nothing here deletes, moves or repairs a
#: path; it only reads.
#:
#: Bounds. The walk visits only what Git reports as ignored inside the grants
#: (so an ignored ``target/`` outside every grant is never entered) and stops
#: at ``IGNORED_STATE_MAX_ENTRIES`` entries per snapshot, failing closed by
#: name rather than skipping the rest. A regular file's content is hashed only
#: up to ``IGNORED_STATE_CONTENT_HASH_MAX_BYTES`` (the realistic carriers --
#: scripts, configuration, bytecode -- are small), so one snapshot reads at
#: most ``max_entries * content bound`` bytes.
IGNORED_STATE_MAX_ENTRIES = 20_000
IGNORED_STATE_CONTENT_HASH_MAX_BYTES = 64 * 1024
#: How many changed paths one diagnostic names; the rest is a count.
IGNORED_STATE_DIAGNOSTIC_MAX_PATHS = 20

IGNORED_STATE_CREATED = "created"
IGNORED_STATE_MODIFIED = "modified"
IGNORED_STATE_DELETED = "deleted"
IGNORED_STATE_TYPE_CHANGED = "type changed"

#: The stable leading text of the two D4 anomalies. The reducer turns either
#: into the existing ``mechanical_preemption:`` human stop, exactly like the
#: dirty-worktree anomaly, so ``wfc resume`` refuses it by the same predicate.
IGNORED_STATE_ANOMALY = "agent-written Git-ignored state inside writable repository grants"
IGNORED_STATE_UNCHECKED_ANOMALY = (
    "Git-ignored state inside writable repository grants could not be checked"
)
IGNORED_STATE_REFUSAL = "refused before trusted evidence"


class IgnoredStateCheckError(GitPreflightError):
    """The ignored-state fact could not be established: Git failed, an entry
    could not be inspected, or the bounded walk was exhausted. Never read as
    "nothing changed"."""


@dataclass(frozen=True)
class IgnoredStateSnapshot:
    """Coordinator-held fingerprints of every Git-ignored entry inside the
    writable grants, at one moment. Held in Coordinator memory only, never in
    the repository view, so the agent can neither read nor influence it.

    ``entries`` is ``(path, grant, fingerprint)``, sorted by path. A
    fingerprint's first element is the entry type. Directories carry their
    permission bits; symlinks their target (never followed); regular files
    permission bits, size, ``mtime_ns``, ``ctime_ns``, inode and -- up to the
    content bound -- a SHA-256 of their bytes. ``ctime_ns`` and the inode are
    the conservative fallback for a larger file: an unprivileged writer can
    reset ``mtime`` but not ``ctime``, and a replace-by-rename changes the
    inode. Unchanged state is identical by construction: reading a file or
    listing a directory changes none of these fields.
    """

    grants: tuple[str, ...]
    entries: tuple[tuple[str, str, tuple[object, ...]], ...]


@dataclass(frozen=True)
class IgnoredStateChange:
    path: str
    grant: str
    kind: str


def _within(path: str, root: str) -> bool:
    """``path`` is ``root`` or lies below it; ``.`` is the whole repository."""

    return root == "." or path == root or path.startswith(f"{root}/")


def _open_parent_nofollow(root_fd: int, relative: str) -> tuple[int, str] | None:
    """A descriptor of ``relative``'s parent directory reached from
    ``root_fd`` without following any symlink, plus the leaf name; ``None``
    when a component is absent, not a directory or a symlink (the entry is
    then not repository state inside the grant)."""

    parts = relative.split("/")
    descriptor = os.dup(root_fd)
    for name in parts[:-1]:
        try:
            following = os.open(
                name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
            )
        except (FileNotFoundError, NotADirectoryError):
            os.close(descriptor)
            return None
        except OSError as error:
            os.close(descriptor)
            if error.errno == errno.ELOOP:
                return None
            raise IgnoredStateCheckError(
                f"{relative!r} cannot be inspected: {error}"
            ) from error
        os.close(descriptor)
        descriptor = following
    return descriptor, parts[-1]


def _content_digest(dir_fd: int, name: str, info: os.stat_result) -> str:
    """SHA-256 of a small regular file, opened without following a symlink
    and without blocking; a file that is not the one just ``lstat``-ed, or
    cannot be read, gets a fixed marker, which differs from every digest."""

    try:
        descriptor = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd
        )
    except OSError:
        return "unreadable"
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or opened.st_ino != info.st_ino:
            return "replaced-while-read"
        digest = hashlib.sha256()
        remaining = IGNORED_STATE_CONTENT_HASH_MAX_BYTES + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(remaining, 65536))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
        return digest.hexdigest()
    except OSError:
        return "unreadable"
    finally:
        os.close(descriptor)


def _ignored_fingerprint(dir_fd: int, name: str) -> tuple[object, ...] | None:
    try:
        info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise IgnoredStateCheckError(f"{name!r} cannot be inspected: {error}") from error
    mode = info.st_mode
    permissions = stat.S_IMODE(mode)
    if stat.S_ISDIR(mode):
        return ("directory", permissions)
    if stat.S_ISLNK(mode):
        try:
            return ("symlink", os.readlink(name, dir_fd=dir_fd))
        except OSError as error:
            raise IgnoredStateCheckError(f"{name!r} cannot be inspected: {error}") from error
    if stat.S_ISREG(mode):
        digest = (
            _content_digest(dir_fd, name, info)
            if info.st_size <= IGNORED_STATE_CONTENT_HASH_MAX_BYTES
            else None
        )
        return (
            "file", permissions, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_ino, digest,
        )
    return (
        f"special:{stat.S_IFMT(mode):o}", permissions, info.st_mtime_ns, info.st_ctime_ns,
        info.st_ino,
    )


def _ignored_roots(identity: Path, grants: tuple[str, ...]) -> tuple[str, ...]:
    """What Git itself reports as ignored inside ``grants``: individual files
    and directories that match an ignore pattern, never their content (so an
    ignored tree is listed once, not walked by Git). Git's own ignore rules
    decide; nothing here matches a pattern."""

    copied_index = _isolated_index_copy(identity, prefix="wfc-ignored-state-index-")
    try:
        environment = {
            **os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_INDEX_FILE": str(copied_index),
        }
        completed = _run_git_raw(
            identity,
            "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
            "--literal-pathspecs",
            "status", "--porcelain=v1", "-z", "--no-renames",
            "--ignored=matching", "--untracked-files=normal",
            "--", *grants,
            env=environment,
        )
    finally:
        try:
            os.unlink(copied_index)
        except FileNotFoundError:
            pass
    if completed.returncode:
        raise IgnoredStateCheckError(
            "git status could not list ignored paths: "
            + (completed.stderr.decode("utf-8", "backslashreplace").strip() or "Git command failed")
        )
    tokens = completed.stdout.split(b"\0")
    roots: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if len(token) < 4:
            continue
        status, path = token[:2], token[3:]
        if status[:1] in {b"R", b"C"}:
            index += 1  # the rename/copy source is its own NUL-terminated token
            continue
        if status == b"!!":
            roots.append(os.fsdecode(path).rstrip("/"))
    return tuple(roots)


def snapshot_ignored_state(
    repository: Path, grants: tuple[str, ...], *, max_entries: int | None = None,
) -> IgnoredStateSnapshot:
    """Fingerprint every Git-ignored entry inside ``grants`` (disjoint,
    canonical repository-relative paths; ``.`` is the whole repository).

    An ignored directory that contains a grant is entered only at that grant,
    so nothing outside the grants is ever examined. The walk never follows a
    symlink: directories are opened ``O_NOFOLLOW`` relative to their parent's
    descriptor, and a symlink is recorded by its target. Raises
    ``IgnoredStateCheckError`` -- fail closed -- when Git fails, an entry
    cannot be inspected, or more than ``max_entries`` entries are found.
    """

    if not grants:
        return IgnoredStateSnapshot((), ())
    if max_entries is None:
        max_entries = IGNORED_STATE_MAX_ENTRIES
    identity = _repository_identity(repository, git_command=_readonly_git)
    # A grant below a symlinked or non-directory component holds no part of
    # the repository tree (possible only under ``direct``, where nothing
    # refused it); Git would refuse the pathspec, so it is not asked.
    walkable = tuple(grant for grant in grants if _grant_in_tree(identity, grant))
    starts: dict[str, str] = {}
    for root in (_ignored_roots(identity, walkable) if walkable else ()):
        for grant in walkable:
            if _within(root, grant):
                starts.setdefault(root, grant)
            elif _within(grant, root):
                starts.setdefault(grant, grant)
    ordered = sorted(starts)
    starts = {
        path: starts[path] for path in ordered
        if not any(other != path and _within(path, other) for other in ordered)
    }
    entries: list[tuple[str, str, tuple[object, ...]]] = []

    def admit(path: str, grant: str, fingerprint: tuple[object, ...]) -> None:
        if len(entries) >= max_entries:
            raise IgnoredStateCheckError(
                f"more than {max_entries} Git-ignored entries inside the writable grants "
                f"(reached at {_render_path(path)}, grant {grant}); the bounded walk is "
                "exhausted, and the rest is refused rather than skipped"
            )
        entries.append((path, grant, fingerprint))

    try:
        root_fd = os.open(identity, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise IgnoredStateCheckError(f"the repository cannot be opened: {error}") from error
    try:
        for start, grant in starts.items():
            opened = _open_parent_nofollow(root_fd, start)
            if opened is None:
                continue
            parent_fd, leaf = opened
            try:
                fingerprint = _ignored_fingerprint(parent_fd, leaf)
                if fingerprint is None:
                    continue
                admit(start, grant, fingerprint)
                if fingerprint[0] == "directory":
                    _walk_ignored_directory(parent_fd, leaf, start, grant, admit)
            finally:
                os.close(parent_fd)
    except RecursionError as error:
        raise IgnoredStateCheckError(
            "the ignored directory tree inside the writable grants is too deep to walk"
        ) from error
    finally:
        os.close(root_fd)
    entries.sort(key=lambda item: item[0])
    return IgnoredStateSnapshot(tuple(grants), tuple(entries))


def _walk_ignored_directory(parent_fd: int, name: str, path: str, grant: str, admit) -> None:
    """Depth-first walk below one ignored directory, opened ``O_NOFOLLOW``
    relative to its parent's descriptor at every level, so a directory
    swapped for a symlink is never entered."""

    try:
        descriptor = os.open(
            name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd
        )
    except (FileNotFoundError, NotADirectoryError):
        return
    except OSError as error:
        if error.errno == errno.ELOOP:
            return
        raise IgnoredStateCheckError(f"{_render_path(path)} cannot be inspected: {error}") from error
    try:
        try:
            with os.scandir(descriptor) as listing:
                names = sorted(entry.name for entry in listing)
        except OSError as error:
            raise IgnoredStateCheckError(f"{_render_path(path)} cannot be listed: {error}") from error
        for child in names:
            child_path = f"{path}/{child}"
            fingerprint = _ignored_fingerprint(descriptor, child)
            if fingerprint is None:
                continue
            admit(child_path, grant, fingerprint)
            if fingerprint[0] == "directory":
                _walk_ignored_directory(descriptor, child, child_path, grant, admit)
    finally:
        os.close(descriptor)


def _grant_in_tree(identity: Path, grant: str) -> bool:
    """Every ancestor component of ``grant`` is a real directory (the grant
    itself may be anything, or absent)."""

    if grant == ".":
        return True
    cursor = identity
    for name in grant.split("/")[:-1]:
        cursor = cursor / name
        try:
            if not stat.S_ISDIR(os.lstat(cursor).st_mode):
                return False
        except FileNotFoundError:
            return True  # absent below here: nothing to list, nothing refused
        except OSError as error:
            raise IgnoredStateCheckError(f"grant {grant!r} cannot be inspected: {error}") from error
    return True


def _ignored_entry_exists(identity: Path, path: str) -> bool:
    root_fd = os.open(identity, os.O_RDONLY | os.O_DIRECTORY)
    try:
        opened = _open_parent_nofollow(root_fd, path)
        if opened is None:
            return False
        parent_fd, leaf = opened
        try:
            os.stat(leaf, dir_fd=parent_fd, follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False
        finally:
            os.close(parent_fd)
    finally:
        os.close(root_fd)


def ignored_state_changes(
    repository: Path, before: IgnoredStateSnapshot, after: IgnoredStateSnapshot,
) -> tuple[IgnoredStateChange, ...]:
    """Every difference between two snapshots of the same grants, by path.

    Created, modified (content, permission or metadata), type changed and
    deleted entries are changes. An entry Git no longer reports as ignored
    but that still exists is not: it is then tracked or non-ignored, so scope,
    the trusted commit and the worktree observation already govern it.
    """

    if before.grants != after.grants:
        raise IgnoredStateCheckError("ignored-state snapshots of different grants cannot be compared")
    earlier = {path: (grant, fingerprint) for path, grant, fingerprint in before.entries}
    later = {path: (grant, fingerprint) for path, grant, fingerprint in after.entries}
    identity: Path | None = None
    changes: list[IgnoredStateChange] = []
    for path in sorted(set(earlier) | set(later)):
        if path not in earlier:
            changes.append(IgnoredStateChange(path, later[path][0], IGNORED_STATE_CREATED))
            continue
        grant, fingerprint = earlier[path]
        if path not in later:
            if identity is None:
                identity = _repository_identity(repository, git_command=_readonly_git)
            if not _ignored_entry_exists(identity, path):
                changes.append(IgnoredStateChange(path, grant, IGNORED_STATE_DELETED))
            continue
        current = later[path][1]
        if current[0] != fingerprint[0]:
            changes.append(IgnoredStateChange(path, grant, IGNORED_STATE_TYPE_CHANGED))
        elif current != fingerprint:
            changes.append(IgnoredStateChange(path, grant, IGNORED_STATE_MODIFIED))
    return tuple(changes)


def _render_path(path: str) -> str:
    """A path as diagnostic text: undecodable bytes and control characters
    escaped, so a crafted name cannot break the stop-reason line."""

    text = os.fsencode(path).decode("utf-8", "backslashreplace")
    if text.isprintable() and ";" not in text:
        return text
    return json.dumps(text)


def ignored_state_anomaly(changes: tuple[IgnoredStateChange, ...]) -> str | None:
    """The named, bounded refusal text for agent-written ignored state, or
    ``None`` when nothing changed."""

    if not changes:
        return None
    shown = changes[:IGNORED_STATE_DIAGNOSTIC_MAX_PATHS]
    items = "; ".join(
        f"{change.kind} {_render_path(change.path)} (grant {change.grant})" for change in shown
    )
    hidden = len(changes) - len(shown)
    more = f"; and {hidden} more not listed" if hidden else ""
    noun = "path" if len(changes) == 1 else "paths"
    return f"{IGNORED_STATE_ANOMALY} ({len(changes)} {noun}), {IGNORED_STATE_REFUSAL}: {items}{more}"


def ignored_state_unchecked_anomaly(error: Exception) -> str:
    return f"{IGNORED_STATE_UNCHECKED_ANOMALY}, {IGNORED_STATE_REFUSAL}: {error}"


def preflight_hop(
    repository: Path, *, expected_repository: Path, expected_head: str
) -> GitFacts:
    """Check the auditable pre-Hopf boundary before any state write/invocation."""

    facts = observe_repository(repository)
    anomalies: list[str] = []
    if facts.repository != expected_repository.resolve():
        anomalies.append("repository identity mismatch")
    if facts.head != expected_head:
        anomalies.append("unexpected HEAD movement")
    if facts.tracked_changes:
        anomalies.append("dirty tracked state")
    if facts.untracked_changes:
        anomalies.append("non-ignored untracked state")
    if facts.unresolved_submodules:
        anomalies.append("unresolved submodule identity")
    if anomalies:
        raise GitPreflightError("; ".join(anomalies))
    return facts


def preflight_state_root(repository: Path, state_root: Path) -> None:
    """Require the state-root candidate to be ignored by a tracked .gitignore.

    ``git check-ignore`` alone is deliberately insufficient: its verbose source
    must itself be a tracked `.gitignore`, excluding `.git/info/exclude`.
    """

    identity = repository_identity(repository)
    candidate = state_root if state_root.is_absolute() else identity / state_root
    try:
        relative = candidate.resolve().relative_to(identity).as_posix()
    except ValueError as error:
        raise GitPreflightError("configured state root must be inside this repository") from error
    probe = f"{relative}/.coordinator-preflight"
    completed = subprocess.run(
        ("git", "-C", str(identity), "check-ignore", "-v", "--no-index", probe),
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        raise GitPreflightError(
            "configured state root requires a tracked repository .gitignore rule"
        )
    source = completed.stdout.split("\t", 1)[0].rsplit(":", 2)[0]
    source_path = Path(source)
    if not source_path.is_absolute():
        source_path = identity / source_path
    try:
        source_relative = source_path.resolve().relative_to(identity).as_posix()
    except ValueError:
        source_relative = ""
    tracked = subprocess.run(
        ("git", "-C", str(identity), "ls-files", "--error-unmatch", "--", source_relative),
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).returncode == 0
    if not source_relative.endswith(".gitignore") or not tracked:
        raise GitPreflightError(
            "configured state root requires a tracked repository .gitignore rule; local excludes do not qualify"
        )
    clean_authority = subprocess.run(
        ("git", "-C", str(identity), "diff", "--quiet", "HEAD", "--", source_relative),
        check=False,
    ).returncode == 0
    if not clean_authority:
        raise GitPreflightError(
            "configured state root authority .gitignore must be committed and clean"
        )


def _observe_hop(
    repository: Path,
    *,
    base_head: str,
    claimed_commits: tuple[str, ...] = (),
    allowed_paths: tuple[str, ...] = (),
    pinned_paths: tuple[str, ...] = (),
    max_commits: int | None = None,
    claims_existing_commits: bool = True,
    git_command: GitCommand,
    git_succeeds: Callable[..., bool],
) -> GitDelta:
    """Observe the post-invocation range and classify repository anomalies."""

    facts = _observe_repository(repository, git_command=git_command)
    identity = facts.repository
    anomalies: list[str] = []
    base_is_commit = git_succeeds(identity, "cat-file", "-e", f"{base_head}^{{commit}}")
    if not base_is_commit:
        anomalies.append("unresolved base anchor")
        commits: tuple[str, ...] = ()
        changed: tuple[str, ...] = ()
    else:
        ancestor = git_succeeds(identity, "merge-base", "--is-ancestor", base_head, facts.head)
        if not ancestor:
            anomalies.append("divergent or rewritten ancestry")
            commits = ()
            changed = ()
        else:
            commits = tuple(
                git_command(identity, "rev-list", "--reverse", f"{base_head}..{facts.head}").splitlines()
            )
            changed = tuple(
                git_command(identity, "diff", "--no-renames", "--no-ext-diff", "--name-only", f"{base_head}..{facts.head}").splitlines()
            )
            merges = git_command(identity, "rev-list", "--merges", f"{base_head}..{facts.head}")
            if merges:
                anomalies.append("forbidden merge commit")
    if facts.tracked_changes:
        anomalies.append("dirty tracked state")
    if facts.untracked_changes:
        anomalies.append("non-ignored untracked state")
    if facts.unresolved_submodules:
        anomalies.append("unresolved submodule identity")
    if max_commits is not None and len(commits) > max_commits:
        anomalies.append("commit safety-cap breach")
    if allowed_paths:
        for path in changed:
            if not any(path == allowed or path.startswith(f"{allowed.rstrip('/')}/") for allowed in allowed_paths):
                anomalies.append(f"out-of-scope changed path: {path}")
    for path in changed:
        if path in pinned_paths:
            anomalies.append(f"pinned policy/profile mutation: {path}")
    return GitDelta(
        base_head=base_head,
        end_head=facts.head,
        actual_commits=commits,
        changed_paths=changed,
        claimed_commits=claimed_commits,
        # An empty claim is still a claim mismatch on historical agent-owned
        # commit paths.  The Coordinator-created path explicitly opts out: the
        # agent made semantic intent, not a claim that a commit already existed.
        claim_mismatch=claims_existing_commits and tuple(claimed_commits) != commits,
        anomalies=tuple(anomalies),
    )


def observe_hop(
    repository: Path,
    *,
    base_head: str,
    claimed_commits: tuple[str, ...] = (),
    allowed_paths: tuple[str, ...] = (),
    pinned_paths: tuple[str, ...] = (),
    max_commits: int | None = None,
    claims_existing_commits: bool = True,
) -> GitDelta:
    return _observe_hop(
        repository,
        base_head=base_head,
        claimed_commits=claimed_commits,
        allowed_paths=allowed_paths,
        pinned_paths=pinned_paths,
        max_commits=max_commits,
        claims_existing_commits=claims_existing_commits,
        git_command=_git,
        git_succeeds=_git_succeeds,
    )


def _configured_external_filters(repository: Path) -> tuple[str, ...]:
    """Return effective clean/process filter keys that could execute at ``git add``.

    A worktree ``.gitattributes`` file can select a named filter, while the
    executable clean/process command lives in Git configuration.  Trusted mutation
    therefore refuses any such effective configuration rather than allowing
    agent-authored attributes to select an operator-configured process.
    """

    configured = _trusted_git(
        repository,
        "config",
        "--null",
        "--name-only",
        "--get-regexp",
        r"^filter\..*\.(clean|process)$",
        check=False,
    )
    return tuple(filter(None, configured.split("\0")))


def commit_plan_for_intent(
    *, message: CommitMessage, paths: tuple[str, ...], base_head: str,
) -> CommitPlan:
    """Name the prepared commit, before anything is staged.

    ``paths`` is the already validated, scope-checked path tuple, so this
    function neither re-derives authority nor widens it.  ``message`` is the
    already composed message, so the plan names the commit exactly as it is
    then written.  The result is an observation of what the Coordinator is
    about to commit; it authorizes nothing.

    It reads no file (N4): the per-path content identity this used to
    compute was never compared with anything, because K4 refuses a commit
    that no ``commit_observed`` record names rather than adopting it.
    """

    return CommitPlan(
        subject=message.subject, base_head=base_head, paths=tuple(paths), message=message.text,
    )


def _is_worktree_directory(repository: Path, path: str) -> bool:
    """True only when ``path`` is an ordinary directory; any ``OSError`` is False."""

    try:
        return stat.S_ISDIR((repository / path).lstat().st_mode)
    except OSError:
        return False


def trusted_commit(
    repository: Path,
    *,
    expected_repository: Path,
    base_head: str,
    allowed_paths: tuple[str, ...],
    intent: CommitIntent,
    work_item_id: str,
    hop_id: str,
    phase: str,
    requested_route: str,
    before_mutation: Callable[[CommitPlan], None] | None = None,
) -> TrustedCommit:
    """Create exactly one ordinary commit over an already-mutated explicit path set.

    This is intentionally the sole Git write surface for an agent Hop's
    changes; Coordinator-owned writes outside a Hop go elsewhere.  It validates
    all semantic and worktree facts before staging and exposes no agent-selected
    argv or broad-tree operation.

    The message is composed by ``compose_hop_commit_message`` from the
    agent's semantic subject and ``work_item_id``, ``hop_id``, ``phase`` and
    the agent's ``requested_route``; the commit plan and the post-commit
    observation both use that composed message.

    ``before_mutation``, when given, is called exactly once with the
    read-only commit plan after every pre-staging check has passed and
    *before the first mutating Git command*, and anything it raises
    propagates with the repository still untouched.  That ordering is the
    point: it is the one place where a write-ahead record of "this exact
    commit is about to be made" can be made durable while it is still true
    that no commit exists.  It is a notification, not a second gate: it
    receives no authority, and returning from it changes nothing about the
    checks already made or the staging that follows.

    An intent path that is a directory can never equal a leaf Git reports, so
    it is refused; when such a path is among the intent paths with no
    reported change, the refusal names every such directory with the same
    ``commit intent path is a directory, not a leaf file`` text that
    ``bounded_path_commit`` uses, instead of the leaves beneath it or the
    generic "no worktree mutation" text.  That only changes the text of a
    refusal that already happens: the check is keyed on the intent paths
    Git does not report as changed and runs before the first mutating Git
    command, so the set of intents that reach a commit is unchanged.  It does
    not decide BUG-WFC-COMMIT-INTENT-DIRECTORY-PATH-RECONCILIATION's open
    choice between its Option 1 and Option 2; it only names the refusal.
    """

    identity = _repository_identity(repository, git_command=_trusted_git)
    if identity != expected_repository.resolve():
        raise TrustedCommitError("repository identity mismatch")
    if filters := _configured_external_filters(identity):
        raise TrustedCommitError(
            "configured clean/process filter is not permitted for trusted commit: "
            + ", ".join(filters)
        )
    facts = _observe_repository(identity, git_command=_trusted_git)
    if facts.head != base_head:
        raise TrustedCommitError("unexpected HEAD movement")
    if facts.unresolved_submodules:
        raise TrustedCommitError("unresolved submodule identity")
    message = compose_hop_commit_message(
        intent.subject, work_item_id=work_item_id, hop_id=hop_id,
        phase=phase, requested_route=requested_route,
    )
    paths = _validated_intent_paths(intent, allowed_paths)
    if _staged_paths(identity, git_command=_trusted_git):
        raise TrustedCommitError("pre-existing staged state")
    actual_paths = _changed_worktree_paths(identity, git_command=_trusted_git)
    unexpected = sorted(set(actual_paths) - set(paths))
    missing = sorted(set(paths) - set(actual_paths))
    directories = [path for path in missing if _is_worktree_directory(identity, path)]
    if directories:
        raise TrustedCommitError(
            "; ".join(f"commit intent path is a directory, not a leaf file: {path}" for path in directories)
        )
    if unexpected:
        raise TrustedCommitError(f"unexpected dirty path: {', '.join(unexpected)}")
    if missing:
        raise TrustedCommitError(f"commit intent path has no worktree mutation: {', '.join(missing)}")

    if before_mutation is not None:
        before_mutation(
            commit_plan_for_intent(message=message, paths=paths, base_head=base_head)
        )

    try:
        _trusted_git(identity, "add", "--", *paths)
    except GitPreflightError as error:
        raise TrustedCommitError(f"staging failed: {error}") from error
    staged = _staged_paths(identity, git_command=_trusted_git)
    if set(staged) != set(paths):
        raise TrustedCommitError("staged paths differ from commit intent")
    if _trusted_git(identity, "rev-parse", "HEAD") != base_head:
        raise TrustedCommitError("unexpected HEAD movement before commit")
    _commit_message(identity, message)

    delta = _observe_hop(
        identity,
        base_head=base_head,
        allowed_paths=allowed_paths,
        max_commits=1,
        claims_existing_commits=False,
        git_command=_trusted_git,
        git_succeeds=_trusted_git_succeeds,
    )
    invalid = (
        len(delta.actual_commits) != 1
        or delta.actual_commits[0] != delta.end_head
        or set(delta.changed_paths) != set(paths)
        or _observed_message(identity, delta.end_head) != message.text
        or bool(delta.anomalies)
    )
    if invalid:
        raise TrustedCommitError("post-commit observation does not match commit intent", delta=delta)
    return TrustedCommit(commit=delta.end_head, delta=delta)


# --------------------------------------------------------------------------
# BP4b: bounded, non-authoritative candidate preservation.
#
# A NEW additive seam only -- it touches no code above this line. It reuses
# the existing trusted-execution and scope-safety primitives but never stages
# into, nor reads as truth, the registered index; it writes only a private
# temporary index, new blob/tree/commit objects and -- on success -- one
# create-only ref. Branch, HEAD, the live index, the worktree, the stash and
# Git configuration are never touched. Capture is never adoption, acceptance,
# scope widening or Finding transfer, and its quiescence source is always
# ``"unattested"``. Locking (the BP4a ownership ``flock``) is owned entirely
# by the caller in ``frontdoor.preservation``; this function assumes nothing
# about it.
# --------------------------------------------------------------------------


class PreservationRefused(GitPreflightError):
    """A candidate-preservation capture predicate failed; the repository is unchanged."""


@dataclass(frozen=True)
class PreservedCandidate:
    """The one factual result of ``preserve_candidate``."""

    status: str  # "preserved" or "not_needed"
    ref: str | None
    commit: str | None
    tree: str | None
    file_count: int
    bytes_total: int
    quiescence: str = "unattested"


PRESERVATION_MAX_FILES = 2048
PRESERVATION_MAX_TOTAL_BYTES = 64 * 1024 * 1024

_SAFE_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _isolated_index_copy(identity: Path, *, prefix: str) -> Path:
    """A throwaway copy of the live index; reads through it never touch the real one.

    The copy's mtime must match the live index file's own mtime, not the time
    of the copy. Git's own racy-clean protection (the defence against a
    same-second, same-size worktree edit being wrongly read as clean) decides
    whether to trust a cache entry's stat by comparing that entry's mtime
    against the *index file's* mtime. A plain byte copy stamps a fresh, later
    mtime on the copy, which can quietly defeat that protection and make
    ``git status`` read through the copy report a genuinely dirty path as
    clean. ``copy2`` carries the original mtime forward so the copy is exactly
    as racy-safe as the live index it stands in for. Shared by every call site
    that hands Git an isolated index copy; ``prefix`` keeps each site's own
    ``mkstemp`` naming.
    """

    index_location = Path(_readonly_git(identity, "rev-parse", "--git-path", "index"))
    if not index_location.is_absolute():
        index_location = identity / index_location
    descriptor, copied_index = tempfile.mkstemp(prefix=prefix)
    os.close(descriptor)
    try:
        if index_location.exists():
            shutil.copy2(index_location, copied_index)
    except BaseException:
        try:
            os.unlink(copied_index)
        except FileNotFoundError:
            pass
        raise
    return Path(copied_index)


_FILTER_KEY_PATTERN = re.compile(rb"^filter\..*\.(clean|process)$")


def _configured_external_filters_byte_safe(repository: Path) -> tuple[str, ...]:
    """Byte-safe counterpart of ``_configured_external_filters`` for preservation only.

    ``_configured_external_filters`` (frozen BP4a code, shared with
    ``trusted_commit`` and ``bounded_path_commit``) asks Git's own
    ``--get-regexp`` to find the key. That query depends on the active
    locale: under a UTF-8 locale Git's regex engine does not match a
    configured filter key whose subsection is not valid UTF-8, even though
    Git still applies that filter when building a tree. ``git config --list
    -z`` instead returns every key as raw, NUL-separated bytes with no
    locale-dependent matching, so candidate preservation reads it directly
    and applies the identical key pattern itself.
    """

    completed = _run_git_raw(
        repository, "config", "--list", "-z", env=_trusted_git_environment(), trusted=True,
    )
    if completed.returncode:
        raise PreservationRefused(os.fsdecode(completed.stderr).strip() or "Git command failed")
    matches: list[str] = []
    for entry in filter(None, completed.stdout.split(b"\0")):
        key = entry.split(b"\n", 1)[0]
        if _FILTER_KEY_PATTERN.match(key):
            matches.append(os.fsdecode(key))
    return tuple(matches)


def _build_candidate_tree(identity: Path, *, base_head: str, changed_paths: tuple[str, ...]) -> str:
    """Write one tree object: ``base_head`` overlaid with the worktree content of ``changed_paths``.

    Builds into a fresh private temporary index on every call -- never the
    registered index -- and discards that index file immediately after.
    """

    descriptor, private_index = tempfile.mkstemp(prefix="wfc-preserve-tree-")
    os.close(descriptor)
    try:
        env = {**_trusted_git_environment(), "GIT_OPTIONAL_LOCKS": "0", "GIT_INDEX_FILE": private_index}

        def build_git(*args: str) -> bytes:
            completed = _run_git_raw(identity, *args, env=env, trusted=True)
            if completed.returncode:
                raise PreservationRefused(os.fsdecode(completed.stderr).strip() or "Git command failed")
            return completed.stdout.rstrip(b"\n")

        build_git("read-tree", base_head)
        if changed_paths:
            build_git("add", "-A", "--", *changed_paths)
        return os.fsdecode(build_git("write-tree"))
    finally:
        try:
            os.unlink(private_index)
        except FileNotFoundError:
            pass


def preserve_candidate(
    repository: Path,
    *,
    expected_repository: Path,
    base_head: str,
    allowed_paths: tuple[str, ...],
    run_id: str,
    max_files: int = PRESERVATION_MAX_FILES,
    max_total_bytes: int = PRESERVATION_MAX_TOTAL_BYTES,
) -> PreservedCandidate:
    """Capture unadopted worktree content as one inert, non-authoritative ref.

    Every refusal below leaves branch, HEAD, the live index, the worktree and
    every other ref byte-identical. The ownership-lock boundary is the
    caller's responsibility (``frontdoor.preservation``); this function
    performs no Git write beyond the private temporary index used to build
    the candidate tree, the new tree/commit objects, and -- on success -- one
    create-only ``refs/wfc/preserved/<run_id>/<n>``.
    """

    if not _SAFE_RUN_ID.fullmatch(run_id):
        raise PreservationRefused("run id is not a safe ref path component")
    if not allowed_paths:
        raise PreservationRefused("preservation requires an explicit authorized scope")
    identity = _repository_identity(repository, git_command=_readonly_git)
    if identity != expected_repository.resolve():
        raise PreservationRefused("repository identity mismatch")
    if filters := _configured_external_filters_byte_safe(identity):
        raise PreservationRefused(
            "configured clean/process filter is not permitted for candidate preservation: "
            + ", ".join(filters)
        )

    copied_index = _isolated_index_copy(identity, prefix="wfc-preserve-index-")
    try:
        read_env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_INDEX_FILE": str(copied_index)}

        def read_git(*args: str) -> str:
            completed = _run_git(identity, *args, env=read_env)
            if completed.returncode:
                raise PreservationRefused(completed.stderr.strip() or "Git command failed")
            # Only the trailing newline is incidental; a leading status-line
            # character (for example the significant leading space of a
            # porcelain " M path" entry) must never be eaten by a blanket
            # ``str.strip()``.
            return completed.stdout.rstrip("\n")

        def read_git_raw(*args: str) -> bytes:
            completed = _run_git_raw(identity, *args, env=read_env)
            if completed.returncode:
                raise PreservationRefused(os.fsdecode(completed.stderr).strip() or "Git command failed")
            return completed.stdout.rstrip(b"\n")

        if read_git("rev-parse", "HEAD") != base_head:
            raise PreservationRefused("unexpected HEAD movement since classification")
        # ``-z`` (not the newline-terminated default) is required here: Git's
        # default porcelain output applies C-style quoting to any path with a
        # space, a quote, a backslash or a non-ASCII byte (core.quotePath),
        # and the quoted literal would then fail the in_scope() containment
        # test for an ordinary in-scope filename.  ``-z`` reports every path
        # verbatim, NUL-separated, with no quoting to undo. The read is raw
        # bytes, decoded with ``os.fsdecode`` (not Git's own text decode),
        # because a worktree path need not be valid UTF-8 and a strict decode
        # would raise instead of yielding a refusal or a capture.
        status = read_git_raw("status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
        raw_entries = status.split(b"\0") if status else []
        if raw_entries and raw_entries[-1] == b"":
            raw_entries.pop()
        entries = [os.fsdecode(entry) for entry in raw_entries]
        tracked_paths: list[str] = []
        untracked_paths: list[str] = []
        for entry in entries:
            if entry.startswith("?? "):
                untracked_paths.append(entry[3:])
            elif entry:
                tracked_paths.append(entry[3:])
        submodules = tuple(
            line for line in os.fsdecode(read_git_raw("submodule", "status")).splitlines()
            if line[:1] in {"-", "+"}
        )
        if submodules:
            raise PreservationRefused("unresolved submodule identity")
        if not tracked_paths and not untracked_paths:
            return PreservedCandidate(
                status="not_needed", ref=None, commit=None, tree=None, file_count=0, bytes_total=0,
            )
    finally:
        try:
            os.unlink(copied_index)
        except FileNotFoundError:
            pass

    changed_paths = tuple(sorted(dict.fromkeys((*tracked_paths, *untracked_paths))))
    try:
        scope = tuple(_normalized_path(path, context="authorized scope", allow_root=True) for path in allowed_paths)
    except GitPreflightError as error:
        raise PreservationRefused(str(error)) from error

    def in_scope(path: str) -> bool:
        return any(root == "." or path == root or path.startswith(f"{root}/") for root in scope)

    outside = [path for path in changed_paths if not in_scope(path)]
    if outside:
        raise PreservationRefused("preservation path is outside authorized scope: " + ", ".join(outside))

    try:
        _reject_unsafe_scope_special_files(identity, allowed_paths)
    except GitPreflightError as error:
        raise PreservationRefused(str(error)) from error

    file_count = 0
    total_bytes = 0
    for path in changed_paths:
        candidate = identity / path
        if not candidate.exists() and not candidate.is_symlink():
            continue  # a tracked deletion has no worktree object to size-check.
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(identity)
            metadata = candidate.lstat()
        except (OSError, ValueError) as error:
            raise PreservationRefused(f"preservation path is unsafe: {path}") from error
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise PreservationRefused(f"preservation path is not a regular in-repository file: {path}")
        file_count += 1
        total_bytes += metadata.st_size
    if file_count > max_files:
        raise PreservationRefused(f"preservation file count exceeds limit: {file_count} > {max_files}")
    if total_bytes > max_total_bytes:
        raise PreservationRefused(f"preservation total bytes exceeds limit: {total_bytes} > {max_total_bytes}")

    first_tree = _build_candidate_tree(identity, base_head=base_head, changed_paths=changed_paths)
    second_tree = _build_candidate_tree(identity, base_head=base_head, changed_paths=changed_paths)
    if first_tree != second_tree:
        raise PreservationRefused("worktree is not stable: two consecutive tree observations differed")
    tree = second_tree

    try:
        existing = _trusted_git(
            identity, "for-each-ref", "--format=%(refname)%09%(objectname)%09%(tree)",
            f"refs/wfc/preserved/{run_id}/",
        )
    except GitPreflightError as error:
        raise PreservationRefused(str(error)) from error
    used_indices: list[int] = []
    for line in filter(None, existing.splitlines()):
        name, commit_name, tree_name = line.split("\t")
        suffix = name.rsplit("/", 1)[-1]
        if suffix.isdigit():
            used_indices.append(int(suffix))
        if tree_name == tree:
            return PreservedCandidate(
                status="preserved", ref=name, commit=commit_name, tree=tree,
                file_count=file_count, bytes_total=total_bytes,
            )

    message = (
        f"wfc preserve: non-authoritative candidate capture for {run_id} "
        "(quiescence unattested; not adoption)"
    )
    try:
        commit = _trusted_git(identity, "commit-tree", tree, "-p", base_head, "-m", message)
    except GitPreflightError as error:
        raise PreservationRefused(str(error)) from error

    next_index = max(used_indices, default=0) + 1
    attempts_remaining = len(used_indices) + 8
    while True:
        candidate_ref = f"refs/wfc/preserved/{run_id}/{next_index}"
        try:
            _trusted_git(identity, "update-ref", candidate_ref, commit, "")
        except GitPreflightError as error:
            attempts_remaining -= 1
            if attempts_remaining <= 0:
                raise PreservationRefused(f"could not create a preservation ref: {error}") from error
            next_index += 1
            continue
        return PreservedCandidate(
            status="preserved", ref=candidate_ref, commit=commit, tree=tree,
            file_count=file_count, bytes_total=total_bytes,
        )


def bounded_path_commit(
    repository: Path,
    *,
    expected_repository: Path,
    base_head: str,
    allowed_paths: tuple[str, ...],
    intent: NewPathCommitIntent,
    work_item_id: str,
    hop_id: str,
    commit_kind: str | None = None,
) -> TrustedCommit:
    """Commit only exactly named, newly created leaf files; refuse everything else.

    A narrower sibling of ``trusted_commit`` for Coordinator-owned callers
    acting outside an agent Hop.  It reuses the same trusted Git execution
    policy, hook/filter refusal, message writing and post-commit observation;
    its message comes from ``compose_coordinator_commit_message``, which
    keeps the Coordinator's subject unchanged and adds only the optional
    ``WFC-Commit-Kind`` trailer named by ``commit_kind``.  It additionally
    refuses any intent path that already names a blob at ``base_head`` --
    there is no "existing file" case here; modification and deletion of an
    already-tracked path are both refused the same way, by that one check,
    and only exact new leaves are ever committed.  A directory-shaped path is
    refused with a clear diagnostic rather than expanded to the files beneath
    it -- this does not decide
    BUG-WFC-COMMIT-INTENT-DIRECTORY-PATH-RECONCILIATION's open choice between
    its Option 1 and Option 2, it only keeps this narrower primitive on
    Option 1's leaf-exact side of that choice.
    """

    identity = _repository_identity(repository, git_command=_trusted_git)
    if identity != expected_repository.resolve():
        raise TrustedCommitError("repository identity mismatch")
    if filters := _configured_external_filters(identity):
        raise TrustedCommitError(
            "configured clean/process filter is not permitted for bounded path commit: "
            + ", ".join(filters)
        )
    facts = _observe_repository(identity, git_command=_trusted_git)
    if facts.head != base_head:
        raise TrustedCommitError("unexpected HEAD movement")
    if facts.unresolved_submodules:
        raise TrustedCommitError("unresolved submodule identity")
    message = compose_coordinator_commit_message(
        intent.subject, work_item_id=work_item_id, hop_id=hop_id, commit_kind=commit_kind,
    )
    paths = _validated_intent_paths(intent, allowed_paths)
    for path in paths:
        if _trusted_git_succeeds(identity, "cat-file", "-e", f"{base_head}:{path}"):
            raise TrustedCommitError(f"commit intent path already exists at base HEAD: {path}")
        try:
            lstat = (identity / path).lstat()
        except FileNotFoundError:
            raise TrustedCommitError(f"commit intent path does not exist in the worktree: {path}") from None
        if stat.S_ISDIR(lstat.st_mode):
            raise TrustedCommitError(f"commit intent path is a directory, not a leaf file: {path}")
        if stat.S_ISLNK(lstat.st_mode) or not stat.S_ISREG(lstat.st_mode):
            raise TrustedCommitError(f"commit intent path is not a regular file: {path}")
    if _staged_paths(identity, git_command=_trusted_git):
        raise TrustedCommitError("pre-existing staged state")
    actual_paths = _changed_worktree_paths(identity, git_command=_trusted_git)
    unexpected = sorted(set(actual_paths) - set(paths))
    missing = sorted(set(paths) - set(actual_paths))
    if unexpected:
        raise TrustedCommitError(f"unexpected dirty path: {', '.join(unexpected)}")
    if missing:
        raise TrustedCommitError(f"commit intent path has no worktree mutation: {', '.join(missing)}")

    try:
        _trusted_git(identity, "add", "--", *paths)
    except GitPreflightError as error:
        raise TrustedCommitError(f"staging failed: {error}") from error
    staged = _staged_paths(identity, git_command=_trusted_git)
    if set(staged) != set(paths):
        raise TrustedCommitError("staged paths differ from commit intent")
    if swapped := _staged_non_regular_paths(identity, paths, git_command=_trusted_git):
        raise TrustedCommitError(
            "staged path is no longer a regular file (validated, then swapped before "
            "commit); left staged in the index but not committed: " + ", ".join(swapped)
        )
    if _trusted_git(identity, "rev-parse", "HEAD") != base_head:
        raise TrustedCommitError("unexpected HEAD movement before commit")
    _commit_message(identity, message)

    delta = _observe_hop(
        identity,
        base_head=base_head,
        allowed_paths=allowed_paths,
        max_commits=1,
        claims_existing_commits=False,
        git_command=_trusted_git,
        git_succeeds=_trusted_git_succeeds,
    )
    invalid = (
        len(delta.actual_commits) != 1
        or delta.actual_commits[0] != delta.end_head
        or set(delta.changed_paths) != set(paths)
        or _observed_message(identity, delta.end_head) != message.text
        or bool(delta.anomalies)
    )
    if invalid:
        raise TrustedCommitError("post-commit observation does not match commit intent", delta=delta)
    return TrustedCommit(commit=delta.end_head, delta=delta)
