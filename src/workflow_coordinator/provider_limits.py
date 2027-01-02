"""Classification of a failed provider invocation; the rules are Claude's.

The class vocabulary names no provider; the rules do. Only Claude Hops are
classified (the Claude adapter and the API-access path call
`classify_claude_wrapper`), and a provider without rules here stays
unclassified (design: ``docs/backlog/FTR-WFC-PROVIDER-LIMIT-DETECTION.adoc``,
slice L1). A pure
function reads the transport facts an adapter already holds and returns a
`Classification`: one class of a closed vocabulary, the rule that matched, and
the HTTP status if one was read. The class is a *name for a stop*; it is
diagnostics only. It changes no charge, admission, route, recovery or Finding
authority, and nothing in the core reads it (PL-1, PL-2, PL-5, PL-7).

Provider output is untrusted. The module therefore never returns, logs or
records any part of it (PL-4): a class is an enum member, a rule is an enum
member, a status is an integer inside the HTTP range, and a sentence is fixed
text. The two figures an API sentence can carry -- the configured cap and the
CLI's estimate of an overshoot -- are an operator's own decimal and a number
rendered through ``Decimal``; ``billing_stop_diagnostic`` has always named
them and its sentences stay byte-identical (AC-L1-2); a figure longer than
any plausible dollar amount is left out. Nothing here performs
I/O, and a wrapper that matches no rule is `ProviderLimitClass.UNKNOWN`, which
has no sentence (PL-3).

The Claude rules are the ones ``api_access.billing_stop_diagnostic`` carried
before slice L1, moved and not rewritten: the same text patterns, the same
order, the same bounded text. The adapter's subscription path reaches them
through the same function (`classify_claude_wrapper`).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from .model import CoordinatorValue


class ProviderLimitClass(CoordinatorValue):
    """The closed vocabulary of the design. ``UNKNOWN`` is the default."""

    RATE_LIMITED_WINDOW = "rate_limited_window"
    OVERLOADED = "overloaded"
    CREDIT_EXHAUSTED = "credit_exhausted"
    SPEND_LIMIT_REACHED = "spend_limit_reached"
    PER_INVOCATION_BUDGET_REACHED = "per_invocation_budget_reached"
    CREDENTIAL_REJECTED = "credential_rejected"
    HOP_TIMEOUT = "hop_timeout"
    UNKNOWN = "unknown"


class ClassificationRule(CoordinatorValue):
    """The identifier of the rule that matched: a name, never the matched text.

    The evidence each rule rests on (FTR-WFC-PROVIDER-LIMIT-DETECTION, open
    question OQ-5; every text rule is sensitive to the installed CLI version,
    which is unrecorded -- Q-VERSION):

    * ``claude.budget_stop`` -- hypothesis; the adapter's own "Assumption,
      needs live qualification" about how the CLI stops at the cap (CH-4).
    * ``claude.credit_balance`` -- one deliberate experiment (incident I20).
    * ``claude.spend_limit``, ``claude.key_helper_failing``,
      ``claude.key_rejected`` -- hypotheses, as inherited from the API path.
    * ``claude.http_429_or_rate_limit`` -- HTTP 429 with a nonzero exit is
      recorded in prose for two dated Runs; no subscription wrapper has been
      quoted (CH-1, Q-CLAUDE-SUB).
    * ``claude.http_529_or_overloaded`` -- hypothesis.
    * ``wfc.hop_timeout`` -- verified: WFC's own cap, not the provider's.
    """

    CLAUDE_BUDGET_STOP = "claude.budget_stop"
    CLAUDE_CREDIT_BALANCE = "claude.credit_balance"
    CLAUDE_SPEND_LIMIT = "claude.spend_limit"
    CLAUDE_KEY_HELPER_FAILING = "claude.key_helper_failing"
    CLAUDE_KEY_REJECTED = "claude.key_rejected"
    CLAUDE_HTTP_429_OR_RATE_LIMIT = "claude.http_429_or_rate_limit"
    CLAUDE_HTTP_529_OR_OVERLOADED = "claude.http_529_or_overloaded"
    WFC_HOP_TIMEOUT = "wfc.hop_timeout"


@dataclass(frozen=True)
class Classification:
    """The class, the rule that matched (``None`` for ``UNKNOWN``) and the
    HTTP status if one was read, and nothing else."""

    limit_class: ProviderLimitClass
    rule: ClassificationRule | None = None
    status: int | None = None


UNCLASSIFIED = Classification(ProviderLimitClass.UNKNOWN)

# The bounded part of the CLI's ``result`` and ``errors`` text that is matched.
CLAUDE_TEXT_LIMIT = 2_000
_CLAUDE_ERRORS_READ = 8
_HTTP_STATUS_RANGE = range(100, 600)
# The longest rendered dollar figure of the overshoot clause (characters).
_OVERSHOOT_FIGURE_LIMIT = 40


def _http_status(wrapper: Mapping[str, Any]) -> int | None:
    status = wrapper.get("api_error_status")
    return status if isinstance(status, int) and not isinstance(status, bool) else None


def _claude_text(wrapper: Mapping[str, Any]) -> str:
    parts = []
    result, errors = wrapper.get("result"), wrapper.get("errors")
    if isinstance(result, str):
        parts.append(result[:CLAUDE_TEXT_LIMIT])
    if isinstance(errors, list):
        parts.extend(
            item[:CLAUDE_TEXT_LIMIT] for item in errors[:_CLAUDE_ERRORS_READ] if isinstance(item, str)
        )
    return "\n".join(parts).lower()


def _is_error_result(wrapper: Mapping[str, Any]) -> bool:
    subtype = wrapper.get("subtype")
    return wrapper.get("is_error") is True or (isinstance(subtype, str) and subtype.startswith("error"))


def classify_claude_wrapper(
    wrapper: Mapping[str, Any] | None,
    *,
    timed_out: bool,
    returncode: int | None,
    max_budget_usd: str | None,
) -> Classification:
    """Classify the Claude CLI's structured result (``--output-format json``).

    ``timed_out`` is WFC's own per-Hop cap and is checked first: a timed-out
    invocation has no trustworthy wrapper and its class is ``HOP_TIMEOUT``
    whatever stdout holds. Otherwise only an error result is read (a
    successful result's text is the model's), from ``subtype``,
    ``terminal_reason``, ``api_error_status`` and the bounded ``result`` and
    ``errors`` text, in the order ``billing_stop_diagnostic`` always used.
    Anything else, including a missing or non-mapping wrapper, is ``UNKNOWN``.

    ``returncode`` and ``max_budget_usd`` are accepted so one call states every
    transport fact the adapter holds, and no rule reads them: an exit status is
    no evidence of a limit, and the cap shapes only an API sentence."""

    if timed_out is True:
        return Classification(ProviderLimitClass.HOP_TIMEOUT, ClassificationRule.WFC_HOP_TIMEOUT)
    if not isinstance(wrapper, Mapping) or not _is_error_result(wrapper):
        return UNCLASSIFIED
    status = _http_status(wrapper)
    recorded_status = status if status in _HTTP_STATUS_RANGE else None

    def named(limit_class: ProviderLimitClass, rule: ClassificationRule) -> Classification:
        return Classification(limit_class, rule, recorded_status)

    if wrapper.get("subtype") == "error_max_budget_usd" or wrapper.get("terminal_reason") == "budget_exhausted":
        return named(ProviderLimitClass.PER_INVOCATION_BUDGET_REACHED, ClassificationRule.CLAUDE_BUDGET_STOP)
    text = _claude_text(wrapper)
    if "credit balance" in text and "too low" in text:
        return named(ProviderLimitClass.CREDIT_EXHAUSTED, ClassificationRule.CLAUDE_CREDIT_BALANCE)
    if "enforced_spend_limit_reached" in text or "spend limit" in text or "api usage limits" in text:
        return named(ProviderLimitClass.SPEND_LIMIT_REACHED, ClassificationRule.CLAUDE_SPEND_LIMIT)
    if "apikeyhelper script is failing" in text:
        return named(ProviderLimitClass.CREDENTIAL_REJECTED, ClassificationRule.CLAUDE_KEY_HELPER_FAILING)
    if status == 401 or "invalid x-api-key" in text or "invalid api key" in text:
        return named(ProviderLimitClass.CREDENTIAL_REJECTED, ClassificationRule.CLAUDE_KEY_REJECTED)
    if status == 429:
        return named(ProviderLimitClass.RATE_LIMITED_WINDOW, ClassificationRule.CLAUDE_HTTP_429_OR_RATE_LIMIT)
    if status == 529:
        return named(ProviderLimitClass.OVERLOADED, ClassificationRule.CLAUDE_HTTP_529_OR_OVERLOADED)
    if "rate limit" in text:
        return named(ProviderLimitClass.RATE_LIMITED_WINDOW, ClassificationRule.CLAUDE_HTTP_429_OR_RATE_LIMIT)
    if "overloaded" in text:
        return named(ProviderLimitClass.OVERLOADED, ClassificationRule.CLAUDE_HTTP_529_OR_OVERLOADED)
    return Classification(ProviderLimitClass.UNKNOWN, None, recorded_status)


# -- sentences ---------------------------------------------------------------

# One fixed sentence per class for a path that is not an API-billed one. A
# class without an entry has no sentence: ``UNKNOWN`` by PL-3, and
# ``HOP_TIMEOUT`` because the adapter's own "timed out" line already names it.
_FACT_PREFIX = "Provider limit "
_FACT_SUFFIX = (
    "; read from provider output, which WFC does not verify, and diagnostics only: the Hop's "
    "charge and the recovery are unchanged"
)
_CLASS_FACT = {
    ProviderLimitClass.RATE_LIMITED_WINDOW:
        "the CLI's result reports HTTP 429 or a rate limit",
    ProviderLimitClass.OVERLOADED:
        "the CLI's result reports HTTP 529 or an overload",
    ProviderLimitClass.CREDIT_EXHAUSTED:
        "the CLI's result reports a credit balance that is too low",
    ProviderLimitClass.SPEND_LIMIT_REACHED:
        "the CLI's result reports a spend limit or an API usage limit",
    ProviderLimitClass.PER_INVOCATION_BUDGET_REACHED:
        "the CLI's result reports the per-invocation budget as reached",
    ProviderLimitClass.CREDENTIAL_REJECTED:
        "the CLI's result reports a rejected key (HTTP 401), an invalid key or a failing key helper",
}


def limit_sentence(classification: Classification) -> str | None:
    """The fixed sentence for a class, or ``None`` when the class has none."""

    fact = _CLASS_FACT.get(classification.limit_class)
    if fact is None:
        return None
    return f"{_FACT_PREFIX}({classification.limit_class.value}): {fact}{_FACT_SUFFIX}"


# The API path's sentences, keyed by rule: the text ``billing_stop_diagnostic``
# returned before slice L1, byte for byte. Two rules share the rate-limit
# sentence and two classes therefore share it.
API_BILLING_PREFIX = "API billing stop: "
_API_SENTENCE = {
    ClassificationRule.CLAUDE_CREDIT_BALANCE: (
        f"{API_BILLING_PREFIX}credit exhausted (Credit balance too low): add credit in the "
        "Console or raise the limit before the next Hop"
    ),
    ClassificationRule.CLAUDE_SPEND_LIMIT: (
        f"{API_BILLING_PREFIX}a spend limit or tier cap was reached (enforced_spend_limit_reached "
        "or an API usage limit): raise the Console workspace or organization limit, or wait "
        "for its reset"
    ),
    ClassificationRule.CLAUDE_KEY_HELPER_FAILING: (
        f"{API_BILLING_PREFIX}the API key helper failed (Your apiKeyHelper script is failing): the "
        "key file may be missing or unreadable"
    ),
    ClassificationRule.CLAUDE_KEY_REJECTED: (
        f"{API_BILLING_PREFIX}the API key was rejected (HTTP 401): it may be invalid or revoked"
    ),
    ClassificationRule.CLAUDE_HTTP_429_OR_RATE_LIMIT: (
        f"{API_BILLING_PREFIX}rate limit or overload (HTTP 429 or 529) after the CLI's own "
        "retries: wait, then continue"
    ),
}
_API_SENTENCE[ClassificationRule.CLAUDE_HTTP_529_OR_OVERLOADED] = _API_SENTENCE[
    ClassificationRule.CLAUDE_HTTP_429_OR_RATE_LIMIT
]


def _budget_overshoot(wrapper: Mapping[str, Any], max_budget_usd: str | None) -> str:
    """``"; the CLI's estimate was USD X, about USD Y over the cap"`` when both
    are known and the estimate exceeds the cap, else the empty string. Both
    figures are estimates at the CLI's list price."""

    total = wrapper.get("total_cost_usd")
    if max_budget_usd is None or isinstance(total, bool) or not isinstance(total, (int, float)):
        return ""
    try:
        estimate, cap = Decimal(repr(total)), Decimal(max_budget_usd)
        # A NaN cap compares by raising; an unusable cap names no overshoot,
        # like an unparsable one.
        if not estimate.is_finite() or not cap.is_finite() or estimate <= cap:
            return ""
        figures = format(estimate, "f"), format(estimate - cap, "f")
    except (InvalidOperation, ValueError):
        return ""
    # The estimate is a number the provider supplied (PL-4): a figure longer
    # than any plausible dollar amount is not rendered, so no sentence can
    # carry an arbitrarily long run of input digits.
    if any(len(figure) > _OVERSHOOT_FIGURE_LIMIT for figure in figures):
        return ""
    return (f"; the CLI's estimate was USD {figures[0]}, about USD "
            f"{figures[1]} over the cap (estimates, not the bill)")


def api_billing_sentence(
    classification: Classification,
    wrapper: Mapping[str, Any],
    *,
    max_budget_usd: str | None,
) -> str | None:
    """The ``api_key`` path's sentence for a classification, or ``None``.

    Fixed text plus, for the budget stop only, the configured cap and the
    CLI's estimate of an overshoot: a subscription Hop has no cap, so its
    caller passes ``None`` and the sentence is the generic one, exactly as a
    ``None`` cap always was."""

    rule = classification.rule
    if rule is ClassificationRule.CLAUDE_BUDGET_STOP:
        cap = "the configured cap" if max_budget_usd is None else f"the configured cap of USD {max_budget_usd}"
        return (f"{API_BILLING_PREFIX}the per-invocation cap was reached (error_max_budget_usd, "
                f"budget_exhausted): the CLI stops on its own estimate against {cap}, so the "
                f"invocation overshoots it and is charged{_budget_overshoot(wrapper, max_budget_usd)}")
    return _API_SENTENCE.get(rule) if rule is not None else None
