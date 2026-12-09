"""Per-phase provider access for Claude Hops: subscription or API billing.

Slices S2 and S3 of FTR-WFC-ANTHROPIC-API-ADAPTER: the deterministic decisions about
the ``access`` binding field and its ``max_budget_usd`` cap, the admission of
the operator's key file by its metadata alone, the expected effective
authentication method of the pre-dispatch probe (the two-field rule), the
settings entries an ``api_key`` launch adds, and the value-agnostic
key-shape redaction. Nothing here starts a process, and nothing here ever
opens the key file: WFC handles its path and its ``lstat`` facts only.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

ACCESS_SUBSCRIPTION = "subscription"
ACCESS_API_KEY = "api_key"
ACCESS_MODES = (ACCESS_SUBSCRIPTION, ACCESS_API_KEY)
# The source label of an access mode no precedence layer named.
DEFAULT_ACCESS_SOURCE = "wfc:default"

# The launch-shell variable naming the operator's key file (reserved by S1 as
# part of ``WFC_ANTHROPIC_*``; never composed into a provider environment).
API_KEY_FILE_VARIABLE = "WFC_ANTHROPIC_API_KEY_FILE"

# What the retained copy of an ``api_key`` invocation's generated settings
# names instead of the key file's path, once the provider has exited.
REDACTED_KEY_FILE = f"<{API_KEY_FILE_VARIABLE}>"

_DECIMAL = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")


class ApiAccessError(ValueError):
    """A named refusal of an access selection or of the key file."""


def max_budget_usd_value(value: Any, *, context: str) -> str:
    """The cap as the exact decimal text the operator gave, validated.

    A plain positive decimal (``0.50``, ``2``): no sign, exponent or
    grouping. A YAML number is accepted and spelled as Python's shortest
    round-trip text (``1.00`` becomes ``1.0``); quote it to keep a spelling.
    The text is passed to the CLI unchanged, never through a float."""

    if isinstance(value, bool):
        raise ApiAccessError(f"{context} must be a positive decimal number of US dollars")
    if isinstance(value, int):
        value = str(value)
    elif isinstance(value, float):
        value = repr(value)
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value):
        raise ApiAccessError(
            f"{context} must be a positive decimal number of US dollars such as 0.50, got: {value!r}")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:  # pragma: no cover - the pattern admits only decimals
        raise ApiAccessError(f"{context} is not a decimal: {value!r}") from error
    if amount <= 0:
        raise ApiAccessError(f"{context} must be greater than zero, got: {value}")
    return value


def check_access_selection(
    *, adapter: str, access: str, max_budget_usd: str | None, context: str,
) -> None:
    """Refuse an inadmissible access selection by name (the FTR's
    <<access-field>> rules and D7(a)). Both boundary modes admit
    ``api_key`` since slice S3: under ``bubblewrap`` the key file is the
    invocation's one credential bind (`operator._invocation_credential`)."""

    if access not in ACCESS_MODES:
        raise ApiAccessError(f"{context}.access must be one of: {', '.join(ACCESS_MODES)}, got: {access!r}")
    if access == ACCESS_SUBSCRIPTION:
        if max_budget_usd is not None:
            raise ApiAccessError(
                f"{context}.max_budget_usd is set but access is subscription: the cap applies to "
                "API-billed (access: api_key) phases only")
        return
    if adapter != "claude_cli":
        raise ApiAccessError(
            f"{context}: access api_key is available for the claude_cli adapter only, not {adapter}")
    if max_budget_usd is None:
        raise ApiAccessError(
            f"{context}: access api_key requires max_budget_usd, the per-invocation spend cap in US "
            "dollars (an estimate-based stop, not a hard limit)")


# -- the key file: path and metadata only -----------------------------------

def _overlaps(path: Path, location: Path) -> bool:
    pure, other = PurePosixPath(str(path)), PurePosixPath(str(location))
    return pure == other or other in pure.parents or pure in other.parents


def admit_api_key_file(
    environ: Mapping[str, str], *, protected: Mapping[str, Path], resources: Sequence[Path] = (),
) -> Path:
    """The operator's key file, admitted by ``lstat`` facts alone.

    Refuses by name, never printing the path or anything of the file: the
    variable unset or empty; a path that is not absolute and canonical (no
    symlink anywhere on it, no ``.``/``..``); not a regular file; not owned
    by this process's user; any group or other permission bit set (mode
    ``0600`` or ``0400``); not readable by its owner; overlapping a
    ``protected`` location (label to canonical path) or a development
    resource. The file is never opened, so its content never enters WFC."""

    value = environ.get(API_KEY_FILE_VARIABLE, "")
    if not value:
        raise ApiAccessError(
            f"{API_KEY_FILE_VARIABLE} is unset or empty; an access: api_key phase needs it to name the "
            "operator's key file (exported in the shell that runs wfc only)")
    path = Path(value)
    if not path.is_absolute() or os.path.normpath(value) != value:
        raise ApiAccessError(f"{API_KEY_FILE_VARIABLE} must be an absolute, normalized path")
    try:
        info = os.lstat(path)
        canonical = os.path.realpath(path) == value
    except OSError as error:
        raise ApiAccessError(
            f"{API_KEY_FILE_VARIABLE} names no accessible file ({error.strerror or 'not found'})") from None
    if stat.S_ISLNK(info.st_mode):
        raise ApiAccessError(f"{API_KEY_FILE_VARIABLE} names a symbolic link; name the regular file itself")
    if not canonical:
        raise ApiAccessError(
            f"{API_KEY_FILE_VARIABLE} is not canonical: a directory on its path is a symbolic link")
    if not stat.S_ISREG(info.st_mode):
        raise ApiAccessError(f"{API_KEY_FILE_VARIABLE} does not name a regular file")
    if info.st_uid != os.geteuid():
        raise ApiAccessError(f"{API_KEY_FILE_VARIABLE} names a file not owned by the operator running wfc")
    mode = stat.S_IMODE(info.st_mode)
    if mode & 0o077:
        raise ApiAccessError(
            f"{API_KEY_FILE_VARIABLE} names a file readable or writable by group or others (mode "
            f"{mode:04o}); restrict it to the owner, for example chmod 600")
    if not mode & stat.S_IRUSR:
        raise ApiAccessError(f"{API_KEY_FILE_VARIABLE} names a file its owner cannot read (mode {mode:04o})")
    for label, location in protected.items():
        if _overlaps(path, Path(location)):
            raise ApiAccessError(f"{API_KEY_FILE_VARIABLE} names a file inside the {label}; keep the key "
                                 "file outside every repository, Run state and temporary area")
    for resource in resources:
        if _overlaps(path, Path(resource)):
            raise ApiAccessError(f"{API_KEY_FILE_VARIABLE} names a file overlapping a declared "
                                 "development resource")
    return path


# -- the generated settings of an api_key launch ----------------------------

def api_key_helper_command(key_file: Path) -> str:
    """The ``apiKeyHelper`` command: the CLI reads the file, WFC never does."""

    return f"cat -- {shlex.quote(str(key_file))}"


def api_key_settings(settings: Mapping[str, Any], key_file: Path) -> dict[str, Any]:
    """``settings`` plus the helper and the credential denial.

    The key path joins the sandbox's ``filesystem.denyRead`` and the
    documented ``sandbox.credentials.files`` entry with ``mode: deny``
    (dossier S04, S05). Assumption, needs live qualification (L2): that
    this CLI version accepts and enforces ``sandbox.credentials.files``, and
    that agent-executed commands therefore cannot read the key file."""

    updated = json.loads(json.dumps(settings))
    sandbox = updated["sandbox"]
    sandbox["filesystem"]["denyRead"] = [*sandbox["filesystem"]["denyRead"], str(key_file)]
    sandbox["credentials"] = {"files": [{"path": str(key_file), "mode": "deny"}]}
    updated["apiKeyHelper"] = api_key_helper_command(key_file)
    return updated


def redact_key_file(settings: Mapping[str, Any], key_file: Path) -> dict[str, Any]:
    """The retained form of an ``api_key`` launch's settings: every mention
    of the key path replaced by `REDACTED_KEY_FILE`, so the provider channel
    (which the archive copies) never keeps the path."""

    return api_key_settings(_without_key_file(settings, key_file), Path(REDACTED_KEY_FILE))


def _without_key_file(settings: Mapping[str, Any], key_file: Path) -> dict[str, Any]:
    plain = json.loads(json.dumps(settings))
    plain.pop("apiKeyHelper", None)
    sandbox = plain["sandbox"]
    sandbox.pop("credentials", None)
    sandbox["filesystem"]["denyRead"] = [
        entry for entry in sandbox["filesystem"]["denyRead"] if entry != str(key_file)]
    return plain


def settings_name_a_key_file(text: str) -> bool:
    """True when a retained Claude settings document still carries an
    ``apiKeyHelper`` other than the redacted one (the archive guard)."""

    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return False
    if not isinstance(data, dict) or "apiKeyHelper" not in data:
        return False
    return data["apiKeyHelper"] != api_key_helper_command(Path(REDACTED_KEY_FILE))


# -- the effective authentication method (D5(a), the two-field rule) --------

# The values `claude auth status --json` documents for ``authMethod`` (dossier
# a-auth-commands) and the two ``apiKeySource`` values the P0 probe observed.
# Anything else is recorded as ``unrecognized``: provider output is never
# copied into a record or a message as free text.
AUTH_METHODS = ("none", "claude.ai", "oauth_token", "api_key", "api_key_helper", "third_party")
API_KEY_SOURCES = ("ANTHROPIC_API_KEY", "apiKeyHelper")
UNRECOGNIZED = "unrecognized"

EXPECTED_AUTHENTICATION = {
    ACCESS_SUBSCRIPTION: ("claude.ai", None),
    ACCESS_API_KEY: ("api_key_helper", "apiKeyHelper"),
}

# How long the probe may take; it makes no request (P0), so this bounds a
# hung CLI only.
AUTHENTICATION_PROBE_TIMEOUT_SECONDS = 20.0


@dataclass(frozen=True)
class AuthenticationCheck:
    """One evaluated probe: enum values only, never a path or a key."""

    access: str
    auth_method: str | None
    api_key_source: str | None
    # "matched" or "refused"; records of Runs before slice S3 may also hold
    # "not_run" (the probe was not yet run under bubblewrap).
    outcome: str
    reason: str | None = None

    @property
    def matched(self) -> bool:
        return self.outcome == "matched"

    def to_record(self) -> dict[str, object]:
        expected_method, expected_source = EXPECTED_AUTHENTICATION[self.access]
        record: dict[str, object] = {
            "expected_auth_method": expected_method, "auth_method": self.auth_method,
            "api_key_source": self.api_key_source, "outcome": self.outcome,
        }
        if expected_source is not None:
            record["expected_api_key_source"] = expected_source
        if self.reason is not None:
            record["reason"] = self.reason
        return record

    def refusal(self) -> str:
        """The operator-facing refusal: expected and found enum values, and
        what to do; nothing of the environment or the CLI's output."""

        expected_method, expected_source = EXPECTED_AUTHENTICATION[self.access]
        expected = f"authMethod {expected_method}" + (
            f" with apiKeySource {expected_source}" if expected_source else "")
        if self.reason is not None:
            found = self.reason
        else:
            found = f"authMethod {self.auth_method or 'absent'}, apiKeySource {self.api_key_source or 'absent'}"
        remedy = (
            "log the CLI in to the subscription and remove every other credential it could prefer (an "
            "ANTHROPIC_* variable, an apiKeyHelper in managed settings, a Console login's saved key)"
            if self.access == ACCESS_SUBSCRIPTION else
            "make sure no ANTHROPIC_API_KEY or other credential outranks the key file's helper (shell, "
            "managed settings) and that the CLI supports apiKeyHelper"
        )
        return (
            f"the Claude CLI's effective authentication does not match access {self.access}: expected "
            f"{expected}, found {found}; nothing was started or charged. {remedy}, then resume")


def _enum(value: object, admitted: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) and value in admitted else UNRECOGNIZED


def evaluate_authentication(
    access: str, *, stdout: str, returncode: int | None, timed_out: bool,
) -> AuthenticationCheck:
    """Judge one ``auth status --json`` run by the two-field rule: an API
    phase needs ``authMethod == api_key_helper`` and ``apiKeySource ==
    apiKeyHelper``; a subscription phase needs ``authMethod == claude.ai``.
    A timeout, a non-zero exit or unparsable output is a refusal."""

    if timed_out:
        return AuthenticationCheck(access, None, None, "refused", "the status command timed out")
    try:
        data = json.loads(stdout)
    except (ValueError, RecursionError):
        data = None
    method = source = None
    if isinstance(data, dict):
        method = _enum(data.get("authMethod"), AUTH_METHODS)
        source = _enum(data.get("apiKeySource"), API_KEY_SOURCES)
    if returncode != 0:
        return AuthenticationCheck(access, method, source, "refused",
                                   f"the status command exited {returncode}")
    if not isinstance(data, dict) or method is None:
        return AuthenticationCheck(access, method, source, "refused",
                                   "the status command printed no parsable authMethod")
    expected_method, expected_source = EXPECTED_AUTHENTICATION[access]
    matched = method == expected_method and (expected_source is None or source == expected_source)
    return AuthenticationCheck(access, method, source, "matched" if matched else "refused")


# -- key-shaped strings (value-agnostic; WFC never knows the key) ----------

# ``sk-ant-`` followed by at least 20 key characters: the shape of an
# Anthropic key, long enough that a prose mention of the prefix is no match.
KEY_SHAPE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")
KEY_SHAPE_MARKER = "[redacted: Anthropic key shape]"


def redact_key_shapes(text: str) -> tuple[str, int]:
    """``text`` with every key-shaped string replaced by `KEY_SHAPE_MARKER`,
    and how many were replaced (the count is recorded, never the string)."""

    return KEY_SHAPE.subn(KEY_SHAPE_MARKER, text)


def contains_key_shape(data: bytes | str) -> bool:
    text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else data
    return KEY_SHAPE.search(text) is not None


def redact_key_file_path(text: str, key_file: Path) -> str:
    """``text`` with the key file's path replaced by `REDACTED_KEY_FILE`
    (the helper's own failure message names it on stderr)."""

    return text.replace(str(key_file), REDACTED_KEY_FILE)


# -- billing stops (S4) ---------------------------------------------------

# The bounded part of the CLI's ``result`` and ``errors`` text that is matched;
# the matched text is never echoed: a diagnostic is a fixed sentence.
BILLING_STOP_TEXT_LIMIT = 2_000
_BILLING_PREFIX = "API billing stop: "


def _budget_overshoot(wrapper: Mapping[str, Any], max_budget_usd: str | None) -> str:
    """``"; the CLI's estimate was USD X, about USD Y over the cap"`` when both
    are known and the estimate exceeds the cap, else the empty string. Both
    figures are estimates at the CLI's list price."""

    total = wrapper.get("total_cost_usd")
    if max_budget_usd is None or isinstance(total, bool) or not isinstance(total, (int, float)):
        return ""
    try:
        estimate, cap = Decimal(repr(total)), Decimal(max_budget_usd)
    except InvalidOperation:
        return ""
    if not estimate.is_finite() or estimate <= cap:
        return ""
    return (f"; the CLI's estimate was USD {format(estimate, 'f')}, about USD "
            f"{format(estimate - cap, 'f')} over the cap (estimates, not the bill)")


def billing_stop_diagnostic(wrapper: Mapping[str, Any], *, max_budget_usd: str | None) -> str | None:
    """Name the billing-relevant stop of an ``api_key`` invocation from the
    CLI's structured error result, or ``None``.

    Read from ``subtype``/``terminal_reason``/``api_error_status`` and the
    bounded ``result``/``errors`` text, and only for an error result (a
    successful result's text is the model's). The returned sentence is fixed
    text plus the configured cap and the CLI's estimate: it never repeats
    provider text, a credential or a path."""

    subtype, reason = wrapper.get("subtype"), wrapper.get("terminal_reason")
    if not (wrapper.get("is_error") is True or (isinstance(subtype, str) and subtype.startswith("error"))):
        return None
    if subtype == "error_max_budget_usd" or reason == "budget_exhausted":
        cap = "the configured cap" if max_budget_usd is None else f"the configured cap of USD {max_budget_usd}"
        return (f"{_BILLING_PREFIX}the per-invocation cap was reached (error_max_budget_usd, "
                f"budget_exhausted): the CLI stops on its own estimate against {cap}, so the "
                f"invocation overshoots it and is charged{_budget_overshoot(wrapper, max_budget_usd)}")
    parts = []
    result, errors = wrapper.get("result"), wrapper.get("errors")
    if isinstance(result, str):
        parts.append(result[:BILLING_STOP_TEXT_LIMIT])
    if isinstance(errors, list):
        parts.extend(item[:BILLING_STOP_TEXT_LIMIT] for item in errors[:8] if isinstance(item, str))
    text = "\n".join(parts).lower()
    status = wrapper.get("api_error_status")
    status = status if isinstance(status, int) and not isinstance(status, bool) else None
    if "credit balance" in text and "too low" in text:
        return (f"{_BILLING_PREFIX}credit exhausted (Credit balance too low): add credit in the "
                "Console or raise the limit before the next Hop")
    if "enforced_spend_limit_reached" in text or "spend limit" in text or "api usage limits" in text:
        return (f"{_BILLING_PREFIX}a spend limit or tier cap was reached (enforced_spend_limit_reached "
                "or an API usage limit): raise the Console workspace or organization limit, or wait "
                "for its reset")
    if "apikeyhelper script is failing" in text:
        return (f"{_BILLING_PREFIX}the API key helper failed (Your apiKeyHelper script is failing): the "
                "key file may be missing or unreadable")
    if status == 401 or "invalid x-api-key" in text or "invalid api key" in text:
        return (f"{_BILLING_PREFIX}the API key was rejected (HTTP 401): it may be invalid or revoked")
    if status in (429, 529) or "overloaded" in text or "rate limit" in text:
        return (f"{_BILLING_PREFIX}rate limit or overload (HTTP 429 or 529) after the CLI's own "
                "retries: wait, then continue")
    return None
