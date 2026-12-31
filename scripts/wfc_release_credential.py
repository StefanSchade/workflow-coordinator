#!/usr/bin/env python3
"""The ES-7 statuses credential: the token file and the external G7 prerequisites.

The fine-grained token of ES-7 (docs/developer_guide/ch04_release_management.adoc,
anchor `status-credential`) lets the Operator post the commit status
`wfc/release-qualification`. The maintainer hands it over as a temporary *token
file*; the Operator names only its path. This module is imported by
``scripts/wfc_release_q1.py`` (``post-status`` and ``probe``, the only two
places that read the token) and by ``scripts/wfc_release_closure.py`` (which
checks and removes the registered file but never reads its content). It has no
command line, no network access and no dependency beyond the standard library;
the GitHub reads of the prerequisite check go through a ``Reader`` of
``scripts/wfc_release_facts.py`` that the caller passes in.

The token file is used only if it is all of these, each a named refusal
otherwise: present (``token_file_missing``), not a symbolic link
(``token_file_symlink``), a regular file (``token_file_not_regular``), owned by
the current user (``token_file_foreign_owner``), not readable or writable by
group or others -- mode 0600 or stricter (``token_file_permissions``) -- with one
name only (``token_file_hard_linked``: another hard link could lie anywhere), and
not inside a Git work tree, judged by a ``.git`` entry in the file's directory or
one of its parents (``token_file_in_work_tree``); its content is not empty
(``token_file_empty``) and is exactly one token of visible ASCII characters, at
most surrounded by whitespace (``token_file_malformed``). The file is opened
without following a link and checked again on the open descriptor
(``token_file_changed``); an error reading it is ``token_file_unreadable``.
No detail ever contains the content, and ``mask`` replaces the token in any
text the callers print.
"""

from __future__ import annotations

import datetime
import errno
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

MAX_TOKEN_FILE_BYTES = 4096
# The token must stay valid this many days after the probe: a release runs from
# the preflight through the tag, Q1 and the gate's five hours to the approval.
MIN_REMAINING_DAYS = 3
STATUS_ACCOUNT_VARIABLE = "WFC_RELEASE_STATUS_ACCOUNT"
PYPI_ENVIRONMENT = "pypi"
MASK = "***"

SATISFIED, FAILED, UNREADABLE = "satisfied", "failed", "unreadable"

_TOKEN = re.compile(r"[\x21-\x7e]+")
_EXPIRY_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?")


class CredentialRefusal(Exception):
    """A named refusal about the token file: a stable ``code`` and a ``detail``
    that never contains the token."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class TokenFile:
    """The checked token file: its location and identity (device, inode)."""

    path: Path
    device: int
    inode: int


def mask(text: str, *secrets: str | None) -> str:
    """``text`` with every non-empty secret replaced by ``***``."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, MASK)
    return text


def work_tree_of(path: Path) -> Path | None:
    """The nearest directory at or above ``path``'s directory holding a ``.git`` entry."""
    directory = Path(path).parent
    for candidate in (directory, *directory.parents):
        if os.path.lexists(candidate / ".git"):
            return candidate
    return None


def _check_status(info: os.stat_result, name: str) -> None:
    if stat.S_ISLNK(info.st_mode):
        raise CredentialRefusal("token_file_symlink", f"{name} is a symbolic link; the token "
                                "file must be the regular file itself")
    if not stat.S_ISREG(info.st_mode):
        raise CredentialRefusal("token_file_not_regular", f"{name} is not a regular file")
    if info.st_uid != os.geteuid():
        raise CredentialRefusal("token_file_foreign_owner", f"{name} is not owned by the "
                                "current user")
    if info.st_mode & 0o077:
        raise CredentialRefusal("token_file_permissions", f"{name} has mode "
                                f"{stat.S_IMODE(info.st_mode):04o}: group or others may "
                                "access it; owner-only is 0600 or stricter (chmod 600)")
    if info.st_nlink != 1:
        raise CredentialRefusal("token_file_hard_linked", f"{name} has {info.st_nlink} names "
                                "(hard links); another name could lie inside a work tree")


def inspect_token_file(path: Path | str) -> TokenFile:
    """Check the token file's properties without reading its content."""
    given = Path(os.path.abspath(path))
    name = given.name or str(given)
    try:
        info = os.lstat(given)
    except FileNotFoundError as error:
        raise CredentialRefusal("token_file_missing", f"{name} does not exist") from error
    except OSError as error:
        raise CredentialRefusal("token_file_unreadable", f"{name} cannot be examined: "
                                f"{error.__class__.__name__}") from error
    _check_status(info, name)
    located = Path(os.path.realpath(given.parent)) / given.name
    if work_tree_of(located) is not None:
        raise CredentialRefusal("token_file_in_work_tree", f"{name} lies inside a Git work "
                                "tree; keep it outside every work tree and outside the "
                                "repository")
    return TokenFile(located, info.st_dev, info.st_ino)


def read_token_file(path: Path | str) -> tuple[str, TokenFile]:
    """The token and the checked file; the content is never part of any message."""
    checked = inspect_token_file(path)
    name = checked.path.name
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) \
        | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(checked.path, flags)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise CredentialRefusal("token_file_symlink", f"{name} became a symbolic link "
                                    "while it was checked") from error
        raise CredentialRefusal("token_file_unreadable", f"{name} cannot be opened: "
                                f"{error.__class__.__name__}") from error
    try:
        info = os.fstat(descriptor)
        if (info.st_dev, info.st_ino) != (checked.device, checked.inode):
            raise CredentialRefusal("token_file_changed", f"{name} was replaced while it was "
                                    "checked")
        _check_status(info, name)
        raw = os.read(descriptor, MAX_TOKEN_FILE_BYTES + 1)
    except OSError as error:
        raise CredentialRefusal("token_file_unreadable", f"{name} cannot be read: "
                                f"{error.__class__.__name__}") from error
    finally:
        os.close(descriptor)
    if len(raw) > MAX_TOKEN_FILE_BYTES:
        raise CredentialRefusal("token_file_malformed", f"{name} is longer than "
                                f"{MAX_TOKEN_FILE_BYTES} bytes; it holds one token only")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as error:
        raise CredentialRefusal("token_file_malformed", f"{name} holds characters that are "
                                "not ASCII; it holds one token only") from error
    words = text.split()
    if not words:
        raise CredentialRefusal("token_file_empty", f"{name} is empty")
    if len(words) != 1 or not _TOKEN.fullmatch(words[0]):
        raise CredentialRefusal("token_file_malformed", f"{name} holds more than one token or "
                                "other content; it holds the token and at most trailing "
                                "whitespace")
    return words[0], checked


def still_registered(path: Path | str, device: int, inode: int) -> TokenFile:
    """The registered token file, checked again before cleanup removes it: the same
    file (device and inode) with the same safe properties; a refusal otherwise."""
    checked = inspect_token_file(path)
    if (checked.device, checked.inode) != (device, inode):
        raise CredentialRefusal("token_file_changed", f"{checked.path.name} is not the file "
                                "that was registered")
    return checked


def parse_expiry(text: str | None) -> datetime.date | None:
    """The date of an expiry text such as ``2027-01-31 12:00:00 UTC`` (or ``2027-01-31``)."""
    match = _EXPIRY_DATE.fullmatch(text.strip()) if isinstance(text, str) else None
    if match is None:
        return None
    try:
        return datetime.date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


# -------------------------------------------------------- the prerequisites

@dataclass(frozen=True)
class Prerequisite:
    """One external G7 prerequisite: ``satisfied``, ``failed`` or ``unreadable``.

    ``carriable`` names an unreadable item that the release order's settings
    sentence may carry; it is never satisfied by being unreadable.
    """

    name: str
    state: str
    code: str
    detail: str
    carriable: bool = False


def check_prerequisites(*, token_reader, read_reader, status_account: str | None,
                        today: datetime.date) -> list[Prerequisite]:
    """Read-only checks of the external G7 prerequisites, before the tag.

    ``token_reader`` reads with the statuses token, ``read_reader`` with the
    optional GitHub read token (or none). Each item is satisfied only by a value
    that was read and is right; what cannot be read is ``unreadable``.
    """
    items: list[Prerequisite] = []
    owner = token_reader.token_owner()
    login = owner.value["login"] if owner.ok else None
    if owner.ok:
        items.append(Prerequisite("ES-7 token accepted by GitHub", SATISFIED, "",
                                  f"it belongs to the login {login}"))
    elif owner.absent:
        items.append(Prerequisite("ES-7 token accepted by GitHub", FAILED, "credential_invalid",
                                  f"{owner.detail}: expired, revoked or not the token; ask the "
                                  "maintainer for a new token file"))
    else:
        items.append(Prerequisite("ES-7 token accepted by GitHub", UNREADABLE,
                                  "credential_unreadable", f"{owner.source}: {owner.detail}"))
    if status_account is not None and login is not None and status_account != login:
        items.append(Prerequisite("ES-7 token login equals the release order's account",
                                  FAILED, "credential_login_mismatch",
                                  f"the token belongs to {login}, the order names "
                                  f"{status_account}; the gate would refuse the status"))
    if owner.ok:
        items.append(_expiry_item(owner.value["expiry"], today))
        items.append(_reach_item(token_reader.commit_status_access("main")))
    items.append(_variable_item(read_reader.repository_variable(STATUS_ACCOUNT_VARIABLE),
                                login, status_account))
    items.append(_environment_item(read_reader.environment_protection(PYPI_ENVIRONMENT)))
    return items


def _expiry_item(expiry: str | None, today: datetime.date) -> Prerequisite:
    name = "ES-7 token expiry"
    if expiry is None:
        return Prerequisite(name, UNREADABLE, "credential_expiry_unreported", "GitHub sent no "
                            "github-authentication-token-expiration header (a token without an "
                            "expiry sends none); the date the maintainer recorded stands",
                            carriable=True)
    date = parse_expiry(expiry)
    if date is None:
        return Prerequisite(name, UNREADABLE, "credential_expiry_unrecognised", "the expiry "
                            "header holds no date this check recognises", carriable=True)
    if date < today + datetime.timedelta(days=MIN_REMAINING_DAYS):
        return Prerequisite(name, FAILED, "credential_expiring", f"it expires on "
                            f"{date.isoformat()}, fewer than {MIN_REMAINING_DAYS} days from "
                            f"{today.isoformat()}; ask the maintainer for a renewed token "
                            "before the tag")
    return Prerequisite(name, SATISFIED, "", f"expires {date.isoformat()} (as GitHub reports "
                        "it); record this date for the completion report")


def _reach_item(fact) -> Prerequisite:
    name = "ES-7 token reads the commit statuses of this repository"
    if fact.ok:
        return Prerequisite(name, SATISFIED, "", "the statuses of main are readable with it; a "
                            "public repository answers this read for any valid token, so the "
                            "write permission shows only at the first post")
    if fact.absent:
        return Prerequisite(name, FAILED, "credential_repository_unreachable",
                            f"{fact.source}: {fact.detail}; the token must select this "
                            "repository with Commit statuses: read and write")
    return Prerequisite(name, UNREADABLE, "credential_unreadable", f"{fact.source}: {fact.detail}")


def _variable_item(fact, login: str | None, order_account: str | None) -> Prerequisite:
    name = f"repository variable {STATUS_ACCOUNT_VARIABLE} equals the token's login"
    if fact.absent:
        return Prerequisite(name, FAILED, "status_account_unset", "the variable is not set (or "
                            "not visible to the read token); the gate fails closed with "
                            "`account_unset`")
    if not fact.ok:
        return Prerequisite(name, UNREADABLE, "status_account_unreadable",
                            f"{fact.source}: {fact.detail}; reading it needs the optional read "
                            "token with Variables: read", carriable=True)
    if login is None:
        # the token's login was not read: the order's account never stands in for it
        if order_account is not None and fact.value != order_account:
            return Prerequisite(name, FAILED, "status_account_mismatch", f"the variable names "
                                f"{fact.value!r}, the release order names {order_account}; the "
                                "token's login was not read")
        return Prerequisite(name, UNREADABLE, "status_account_unreadable", "the variable is "
                            "set, but the token's login was not read, so it is not compared")
    if fact.value != login:
        return Prerequisite(name, FAILED, "status_account_mismatch", f"the variable names "
                            f"{fact.value!r}, the token belongs to {login}; the gate would "
                            "refuse the status as a foreign writer")
    return Prerequisite(name, SATISFIED, "", f"the variable names {login}")


def _environment_item(fact) -> Prerequisite:
    name = f"`{PYPI_ENVIRONMENT}` environment has a required-reviewer rule"
    if not fact.ok:
        return Prerequisite(name, UNREADABLE, "environment_unreadable",
                            f"{fact.source}: {fact.detail}", carriable=True)
    if not fact.value.get("required_reviewers"):
        return Prerequisite(name, FAILED, "environment_reviewer_missing", "the environment "
                            "shows no required reviewer (G8)")
    reviewers = ", ".join(fact.value.get("reviewers") or []) or "rule present"
    return Prerequisite(name, SATISFIED, "", f"required reviewer: {reviewers}")
