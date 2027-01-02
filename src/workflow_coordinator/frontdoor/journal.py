"""The lifecycle journal's location and identity, and the ownership lock.

The framing, append and read discipline itself now lives in the core, at
``workflow_coordinator.hop_journal``, and is re-exported below under every
name this module used to define. It moved because the Hop journal needs
exactly the same guarantees and ``frontdoor`` may import the core but never
the reverse; a second copy of this framing would be a second set of
crash-consistency bugs to find. Nothing about the behaviour changed in the
move. What stays here is what is the Front Door's own: why this journal
exists, where it lives, how a checkout is identified, and the ownership lock
that is not part of the record log at all.

The journal is the only durable memory ``frontdoor.lifecycle`` has across
process death: every step it takes writes an "intent" record before the
step's real-world effect and a completion record after, so a later ``resume``
can tell exactly how far a previous, now-dead controller got.  Nothing here
decides workflow semantics; it only stores and replays facts.

Location: ``$XDG_STATE_HOME/wfc`` (fallback ``~/.local/state/wfc``), keyed by
a stable identity of the *canonical* checkout -- the resolved Git top-level
plus the resolved Git common directory -- so two different working-tree
paths that are actually the same checkout (for example reached through a
symlink) share one identity, while two distinct checkouts never collide.

The on-disk format, the short-write and torn-tail discipline, and the
locking that makes the "only the last record may be torn" invariant
actually true are documented where that code now lives, in
``workflow_coordinator.hop_journal``; they are not restated here.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Re-exported, not reimplemented: the framed record log this module used to
# define now lives in the core so the Hop journal can share the one
# implementation (see this module's docstring). Every public and private
# name earlier callers and tests used stays importable from here; code that
# needs to *patch* one of these helpers must patch it on
# ``workflow_coordinator.hop_journal``, where the code that calls it lives.
from ..hop_journal import (  # noqa: F401
    _RECORD_HEADER_SEP,
    Journal,
    JournalCorruptionError,
    JournalError,
    JournalRecord,
    _frame,
    _is_valid_frame_at,
    _read_all_from_fd,
    _record_bytes,
    _scan,
    _ScanResult,
    _tail_hides_a_recoverable_record,
    _write_all,
)


class JournalRootError(JournalError):
    """The configured journal root is not a safe location."""


def state_home() -> Path:
    configured = os.environ.get("XDG_STATE_HOME")
    base = Path(configured) if configured else Path.home() / ".local" / "state"
    return base / "wfc"


def _git_common_dir(repository: Path) -> Path:
    completed = subprocess.run(
        ("git", "-C", str(repository), "rev-parse", "--git-common-dir"),
        text=True, capture_output=True, check=True,
    )
    common = Path(completed.stdout.strip())
    return (repository / common).resolve() if not common.is_absolute() else common.resolve()


@dataclass(frozen=True)
class CanonicalCheckout:
    checkout_id: str
    toplevel: Path
    git_common_dir: Path


def checkout_identity(toplevel: Path, git_common_dir: Path) -> str:
    """The one definition of the canonical checkout digest.

    Extracted so that a caller which must reason about a checkout that does
    not exist yet (``frontdoor.prepare_checkout``, deciding whether a *target
    path* would reproduce a spent checkout identity) computes the identity
    from this same definition rather than a second copy of it.  Both
    arguments must already be resolved; ``canonical_checkout`` below is the
    only resolver.
    """

    return hashlib.sha256(f"{toplevel}\n{git_common_dir}".encode("utf-8")).hexdigest()


def canonical_checkout(repository: Path) -> CanonicalCheckout:
    """Identify ``repository`` by its resolved Git facts, not its given path.

    Hashing the resolved top-level *and* the resolved Git common directory
    (rather than either alone) means a symlinked working tree and a linked
    worktree both map to the one checkout identity their shared object store
    actually represents.
    """

    from ..git_facts import repository_identity

    toplevel = repository_identity(repository)
    common = _git_common_dir(toplevel)
    return CanonicalCheckout(
        checkout_id=checkout_identity(toplevel, common), toplevel=toplevel, git_common_dir=common,
    )


def _is_within_or_equal(candidate: Path, boundary: Path) -> bool:
    return candidate == boundary or boundary in candidate.parents


def _disjoint(a: Path, b: Path) -> bool:
    return not (_is_within_or_equal(a, b) or _is_within_or_equal(b, a))


def require_disjoint_journal_root(journal_root: Path, checkout: CanonicalCheckout) -> None:
    """Refuse a journal root that is, contains, or is contained by the repository."""

    resolved = journal_root.resolve()
    if not _disjoint(resolved, checkout.toplevel) or not _disjoint(resolved, checkout.git_common_dir):
        raise JournalRootError(
            f"journal root is not disjoint from the repository: {resolved}"
        )


def checkout_directory(checkout: CanonicalCheckout, *, root: Path | None = None) -> Path:
    base = root if root is not None else state_home()
    return base / "checkouts" / checkout.checkout_id


@dataclass(frozen=True)
class LockHandle:
    """An open file descriptor holding the per-checkout exclusive ``flock``.

    Keep this object (and its fd) alive for as long as this process may be
    the sole authority over the checkout; closing it (``release_lock``) is
    the only way to give it up early. Passing ``handle.fd`` to a child via
    ``subprocess.Popen(..., pass_fds=(handle.fd,))`` lets that child keep the
    same lock held purely by holding the same open file description, even
    after this process exits without ever calling ``release_lock``.
    """

    fd: int
    path: Path


def journal_path(checkout_dir: Path) -> Path:
    """The shared definition of a checkout's journal file name.

    ``frontdoor.lifecycle`` opens it for the checkout it operates on;
    ``frontdoor.prepare_checkout`` asks whether it already exists for the
    checkout identity a *target path* would have.  Callers that derive the
    path here can never look at different files; not every Front Door module
    does, and one that spells the name itself must be kept equal by hand.
    """

    return checkout_dir / "journal.jsonl"


def lock_path(checkout_dir: Path) -> Path:
    return checkout_dir / "lock"


def try_acquire_lock(checkout_dir: Path) -> LockHandle | None:
    """Attempt one non-blocking exclusive acquire; ``None`` if already held."""

    checkout_dir.mkdir(parents=True, exist_ok=True)
    path = lock_path(checkout_dir)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return LockHandle(fd=descriptor, path=path)


def release_lock(handle: LockHandle) -> None:
    try:
        fcntl.flock(handle.fd, fcntl.LOCK_UN)
    finally:
        os.close(handle.fd)


def query_lock_held(checkout_dir: Path) -> bool:
    """Report whether some process currently holds the ownership lock.

    This is ownership evidence only: not process supervision and not a
    quiescence proof. A held lock means a process launched by some lifecycle
    attempt on this checkout may still be running. A free lock means no such
    holder remains right now -- it does *not* prove an engine was never
    started; after any launch attempt of unknown outcome, the lifecycle
    refuses to launch again rather than trust a free lock alone (DG-3,
    2026-11-19). This is the one query BP4b's candidate-preservation slice
    is published to use.
    """

    handle = try_acquire_lock(checkout_dir)
    if handle is None:
        return True
    release_lock(handle)
    return False
