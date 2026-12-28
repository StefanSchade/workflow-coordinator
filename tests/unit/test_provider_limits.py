"""Slice L1 of FTR-WFC-PROVIDER-LIMIT-DETECTION: the provider-neutral classifier.

Pure and fixture-driven: no provider, no network, no sleep. Covered: the closed
vocabulary, one wrapper per class for the Claude shape, the rule that matched,
the precedence the API path always had, `unknown` as the default (PL-3), the
no-echo property over every branch (PL-4, AC-L1-4) and the module's purity.
The API-path sentences themselves are characterized in ``test_api_access.py``;
the adapter's use of the classifier is exercised in
``test_claude_api_usage_execute_s4.py``.
"""

from __future__ import annotations

import copy
import dataclasses
import random
from pathlib import Path

import pytest

from workflow_coordinator import provider_limits
from workflow_coordinator.provider_limits import (
    CLAUDE_TEXT_LIMIT,
    Classification,
    ClassificationRule,
    ProviderLimitClass,
    api_billing_sentence,
    classify_claude_wrapper,
    limit_sentence,
)

MARKER = "ZZ-MARKER-5f3a"
CLASS, RULE = ProviderLimitClass, ClassificationRule


def classify(wrapper, *, timed_out=False, returncode=1, max_budget_usd=None) -> Classification:
    return classify_claude_wrapper(
        wrapper, timed_out=timed_out, returncode=returncode, max_budget_usd=max_budget_usd)


def test_the_vocabulary_is_the_closed_set_of_the_design():
    assert {member.value for member in ProviderLimitClass} == {
        "rate_limited_window", "overloaded", "credit_exhausted", "spend_limit_reached",
        "per_invocation_budget_reached", "credential_rejected", "hop_timeout", "unknown"}
    assert {member.value for member in ClassificationRule} == {
        "claude.budget_stop", "claude.credit_balance", "claude.spend_limit", "claude.key_helper_failing",
        "claude.key_rejected", "claude.http_429_or_rate_limit", "claude.http_529_or_overloaded",
        "wfc.hop_timeout"}


# One wrapper per class, shaped from the observed field list (BUDGET_STOP in the S4 tests).
CLASS_CASES = [
    ({"is_error": True, "api_error_status": 429, "result": "usage limit"},
     CLASS.RATE_LIMITED_WINDOW, RULE.CLAUDE_HTTP_429_OR_RATE_LIMIT, 429),
    ({"is_error": True, "result": "You have hit a rate limit"},
     CLASS.RATE_LIMITED_WINDOW, RULE.CLAUDE_HTTP_429_OR_RATE_LIMIT, None),
    ({"is_error": True, "api_error_status": 529},
     CLASS.OVERLOADED, RULE.CLAUDE_HTTP_529_OR_OVERLOADED, 529),
    ({"is_error": True, "errors": ["Overloaded"]},
     CLASS.OVERLOADED, RULE.CLAUDE_HTTP_529_OR_OVERLOADED, None),
    ({"is_error": True, "api_error_status": 400, "result": "Your credit balance is too low"},
     CLASS.CREDIT_EXHAUSTED, RULE.CLAUDE_CREDIT_BALANCE, 400),
    ({"is_error": True, "errors": ["x enforced_spend_limit_reached x"]},
     CLASS.SPEND_LIMIT_REACHED, RULE.CLAUDE_SPEND_LIMIT, None),
    ({"is_error": True, "result": "workspace spend limit"},
     CLASS.SPEND_LIMIT_REACHED, RULE.CLAUDE_SPEND_LIMIT, None),
    ({"is_error": True, "result": "API usage limits"},
     CLASS.SPEND_LIMIT_REACHED, RULE.CLAUDE_SPEND_LIMIT, None),
    ({"subtype": "error_max_budget_usd", "is_error": True},
     CLASS.PER_INVOCATION_BUDGET_REACHED, RULE.CLAUDE_BUDGET_STOP, None),
    ({"subtype": "error_during_execution", "terminal_reason": "budget_exhausted"},
     CLASS.PER_INVOCATION_BUDGET_REACHED, RULE.CLAUDE_BUDGET_STOP, None),
    ({"is_error": True, "api_error_status": 401},
     CLASS.CREDENTIAL_REJECTED, RULE.CLAUDE_KEY_REJECTED, 401),
    ({"is_error": True, "result": "invalid x-api-key"},
     CLASS.CREDENTIAL_REJECTED, RULE.CLAUDE_KEY_REJECTED, None),
    ({"is_error": True, "errors": ["Invalid API key"]},
     CLASS.CREDENTIAL_REJECTED, RULE.CLAUDE_KEY_REJECTED, None),
    ({"is_error": True, "api_error_status": 401, "result": "Your apiKeyHelper script is failing"},
     CLASS.CREDENTIAL_REJECTED, RULE.CLAUDE_KEY_HELPER_FAILING, 401),
]


@pytest.mark.parametrize(("wrapper", "limit_class", "rule", "status"), CLASS_CASES)
def test_each_class_is_established_by_its_rule_from_a_claude_wrapper(wrapper, limit_class, rule, status):
    assert classify(wrapper) == Classification(limit_class, rule, status)


def test_the_same_wrapper_classifies_the_same_on_every_budget_and_exit_status():
    wrapper = {"is_error": True, "api_error_status": 429}
    expected = Classification(CLASS.RATE_LIMITED_WINDOW, RULE.CLAUDE_HTTP_429_OR_RATE_LIMIT, 429)
    for cap in (None, "0.50", "not-a-number"):
        for returncode in (None, 0, 1, -15):
            assert classify(wrapper, max_budget_usd=cap, returncode=returncode) == expected


def test_every_rule_is_exercised_by_a_fixture():
    seen = {case[2] for case in CLASS_CASES} | {classify({}, timed_out=True).rule}
    assert seen == set(ClassificationRule)


def test_the_hop_timeout_is_wfcs_own_cap_and_wins_over_any_wrapper():
    expected = Classification(CLASS.HOP_TIMEOUT, RULE.WFC_HOP_TIMEOUT)
    assert classify(None, timed_out=True) == expected
    assert classify({}, timed_out=True) == expected
    assert classify({"is_error": True, "api_error_status": 429}, timed_out=True) == expected
    assert classify({"subtype": "error_max_budget_usd"}, timed_out=True, returncode=-15) == expected


@pytest.mark.parametrize(("wrapper", "winner"), [
    ({"subtype": "error_max_budget_usd", "result": "credit balance is too low"}, RULE.CLAUDE_BUDGET_STOP),
    ({"is_error": True, "result": "credit balance is too low; spend limit"}, RULE.CLAUDE_CREDIT_BALANCE),
    ({"is_error": True, "result": "spend limit; apiKeyHelper script is failing"}, RULE.CLAUDE_SPEND_LIMIT),
    ({"is_error": True, "api_error_status": 401, "result": "rate limit; apiKeyHelper script is failing"},
     RULE.CLAUDE_KEY_HELPER_FAILING),
    ({"is_error": True, "api_error_status": 401, "result": "rate limit"}, RULE.CLAUDE_KEY_REJECTED),
    ({"is_error": True, "api_error_status": 401, "result": "overloaded"}, RULE.CLAUDE_KEY_REJECTED),
    ({"is_error": True, "api_error_status": 429, "result": "overloaded"}, RULE.CLAUDE_HTTP_429_OR_RATE_LIMIT),
    ({"is_error": True, "api_error_status": 529, "result": "rate limit"}, RULE.CLAUDE_HTTP_529_OR_OVERLOADED),
])
def test_the_rule_order_is_the_one_the_api_path_always_had(wrapper, winner):
    assert classify(wrapper).rule is winner


UNMATCHED = [
    None,
    "a string",
    ["is_error", True],
    {},
    {"is_error": True},
    {"is_error": "true", "result": "rate limit"},
    {"subtype": "success", "result": "rate limit"},
    {"type": "result", "subtype": "success", "is_error": False,
     "result": "Your credit balance is too low (quoted by the model)"},
    {"is_error": True, "result": "something else went wrong"},
    {"is_error": True, "api_error_status": "429"},
    {"is_error": True, "api_error_status": True},
    {"is_error": True, "result": 7, "errors": "credit balance is too low"},
    {"is_error": True, "errors": ["x"] * 8 + ["credit balance is too low"]},
    {"is_error": True, "result": "x" * (CLAUDE_TEXT_LIMIT + 1) + " rate limit"},
]


@pytest.mark.parametrize("wrapper", UNMATCHED, ids=repr)
def test_text_that_matches_no_rule_is_unknown_by_default(wrapper):
    classification = classify(wrapper)
    assert classification.limit_class is CLASS.UNKNOWN and classification.rule is None
    assert limit_sentence(classification) is None
    assert api_billing_sentence(classification, wrapper if isinstance(wrapper, dict) else {},
                                max_budget_usd="0.50") is None


def test_an_unrelated_http_status_is_read_but_never_promotes_a_class():
    assert classify({"is_error": True, "api_error_status": 500, "result": "internal error"}) == Classification(
        CLASS.UNKNOWN, None, 500)


@pytest.mark.parametrize("status", [10 ** 30, -429, 0, 99, 600])
def test_a_status_outside_the_http_range_is_not_recorded(status):
    classification = classify({"is_error": True, "api_error_status": status, "result": "rate limit"})
    assert classification == Classification(CLASS.RATE_LIMITED_WINDOW, RULE.CLAUDE_HTTP_429_OR_RATE_LIMIT, None)


def test_only_the_bounded_start_of_the_text_is_read():
    padding = "x" * CLAUDE_TEXT_LIMIT
    assert classify({"is_error": True, "result": padding + "rate limit"}).limit_class is CLASS.UNKNOWN
    assert classify({"is_error": True, "result": "rate limit" + padding}).limit_class is CLASS.RATE_LIMITED_WINDOW


def test_classification_does_not_mutate_its_input():
    wrapper = {"is_error": True, "api_error_status": 429, "errors": ["rate limit", {"x": [1, 2]}], "usage": {"a": 1}}
    snapshot = copy.deepcopy(wrapper)
    classify(wrapper)
    api_billing_sentence(classify(wrapper), wrapper, max_budget_usd="0.50")
    assert wrapper == snapshot


# -- sentences -----------------------------------------------------------------

SENTENCE_CLASSES = [member for member in ProviderLimitClass
                    if member not in (CLASS.UNKNOWN, CLASS.HOP_TIMEOUT)]


def test_every_class_with_a_sentence_has_one_distinct_fixed_sentence_and_the_others_have_none():
    sentences = {member: limit_sentence(Classification(member)) for member in ProviderLimitClass}
    assert sentences[CLASS.UNKNOWN] is None and sentences[CLASS.HOP_TIMEOUT] is None
    named = [sentences[member] for member in SENTENCE_CLASSES]
    assert all(isinstance(sentence, str) and sentence for sentence in named)
    assert len(set(named)) == len(named)
    for member in SENTENCE_CLASSES:
        assert sentences[member].startswith(f"Provider limit ({member.value}): ")
        assert "unchanged" in sentences[member]


def test_a_sentence_depends_on_the_class_alone():
    for member in SENTENCE_CLASSES:
        assert limit_sentence(Classification(member)) == limit_sentence(
            Classification(member, RULE.CLAUDE_BUDGET_STOP, 429))


def test_the_api_sentence_is_defined_for_every_rule_that_names_an_api_stop():
    for rule in ClassificationRule:
        sentence = api_billing_sentence(Classification(CLASS.UNKNOWN, rule), {}, max_budget_usd="0.50")
        if rule is RULE.WFC_HOP_TIMEOUT:
            assert sentence is None
        else:
            assert sentence is not None and sentence.startswith("API billing stop: ")


def test_the_cap_dependent_clause_is_reachable_only_where_a_cap_exists():
    wrapper = {"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 0.5}
    classification = classify(wrapper)
    capped = api_billing_sentence(classification, wrapper, max_budget_usd="0.25")
    uncapped = api_billing_sentence(classification, wrapper, max_budget_usd=None)
    assert "about USD 0.25 over the cap" in capped
    assert "the configured cap," in uncapped and "over the cap" not in uncapped
    assert "USD" not in limit_sentence(classification) and "cap" not in limit_sentence(classification)


@pytest.mark.parametrize("cap", ["NaN", "sNaN", "-NaN", "Infinity", "not-a-number", ""])
def test_an_unusable_cap_names_no_overshoot_and_never_raises(cap):
    wrapper = {"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 2}
    sentence = api_billing_sentence(classify(wrapper), wrapper, max_budget_usd=cap)
    assert sentence.startswith("API billing stop: the per-invocation cap was reached")
    assert "over the cap" not in sentence and "estimate was" not in sentence


@pytest.mark.parametrize("total", [10 ** 60, 10 ** 4000, 1e300, 1e41,
                                   float("inf"), float("nan"), float("-inf")])
def test_an_estimate_longer_than_any_dollar_amount_is_not_rendered(total):
    wrapper = {"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": total}
    sentence = api_billing_sentence(classify(wrapper), wrapper, max_budget_usd="0.50")
    assert "the configured cap of USD 0.50, so the invocation overshoots it and is charged" in sentence
    assert sentence.endswith("is charged") and len(sentence) < 400


def test_a_plausible_estimate_is_still_rendered_beside_its_cap():
    wrapper = {"subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 1234.5}
    sentence = api_billing_sentence(classify(wrapper), wrapper, max_budget_usd="0.50")
    assert sentence.endswith("; the CLI's estimate was USD 1234.5, about USD 1234.00 over the cap "
                             "(estimates, not the bill)")


# -- PL-4: no input text is ever echoed -------------------------------------------

# A fragment per rule, so that the generated text still matches a rule while
# it carries the marker; and fragments that match none.
_MATCHING = [
    ("claude.budget_stop", {"subtype": "error_max_budget_usd", "is_error": True}),
    ("claude.budget_stop", {"subtype": "error_during_execution", "terminal_reason": "budget_exhausted"}),
    ("claude.credit_balance", {"is_error": True, "result": "Your credit balance is too low"}),
    ("claude.spend_limit", {"is_error": True, "result": "enforced_spend_limit_reached"}),
    ("claude.spend_limit", {"is_error": True, "result": "spend limit"}),
    ("claude.spend_limit", {"is_error": True, "result": "api usage limits"}),
    ("claude.key_helper_failing", {"is_error": True, "result": "Your apiKeyHelper script is failing"}),
    ("claude.key_rejected", {"is_error": True, "api_error_status": 401}),
    ("claude.key_rejected", {"is_error": True, "result": "invalid x-api-key"}),
    ("claude.http_429_or_rate_limit", {"is_error": True, "api_error_status": 429}),
    ("claude.http_429_or_rate_limit", {"is_error": True, "result": "rate limit"}),
    ("claude.http_529_or_overloaded", {"is_error": True, "api_error_status": 529}),
    ("claude.http_529_or_overloaded", {"is_error": True, "result": "overloaded"}),
    (None, {"is_error": True, "result": "nothing recognizable"}),
    (None, {"is_error": True, "api_error_status": 500}),
    (None, {"type": "result", "subtype": "success", "is_error": False, "result": "rate limit"}),
    (None, {}),
]
_SHAPES = [
    lambda base, m: {**base, "result": f"{m} {base.get('result', '')} {m}"},
    lambda base, m: {**base, "errors": [m, f"{base.get('result', '')}{m}", {"nested": m}, m * 3]},
    lambda base, m: {**base, "note": m, "usage": {"input_tokens": 1, "note": m}, "modelUsage": {m: {}}},
    lambda base, m: {**base, "terminal_reason": base.get("terminal_reason", m)},
    lambda base, m: {**base, "subtype": base.get("subtype", f"error_{m}")},
    lambda base, m: {**base, "result": base.get("result", "") + m.upper() + m.lower(), "errors": [m.upper()]},
    lambda base, m: {**base, "api_error_status": base.get("api_error_status", m)},
    lambda base, m: {**base, "total_cost_usd": base.get("total_cost_usd", m)},
]


def _every_output(wrapper, marker_free_cap="0.50"):
    for timed_out in (False, True):
        classification = classify(wrapper, timed_out=timed_out)
        yield classification
        yield repr(classification)
        yield str(classification.limit_class.value)
        yield limit_sentence(classification)
        yield api_billing_sentence(classification, wrapper, max_budget_usd=marker_free_cap)
        yield api_billing_sentence(classification, wrapper, max_budget_usd=None)


def _assert_no_echo(wrapper, outputs=_every_output):
    for output in outputs(wrapper):
        if isinstance(output, Classification):
            assert dataclasses.is_dataclass(output) and isinstance(output.limit_class, ProviderLimitClass)
            assert output.rule is None or isinstance(output.rule, ClassificationRule)
            assert output.status is None or (type(output.status) is int and 100 <= output.status < 600)
        elif output is not None:
            assert isinstance(output, str)
            assert MARKER.lower() not in output.lower()


@pytest.mark.parametrize(("rule", "base"), _MATCHING, ids=lambda value: value if isinstance(value, str) else "")
def test_no_branch_echoes_a_marker_planted_in_any_field(rule, base, caplog, capsys):
    caplog.set_level(0)
    for shape in _SHAPES:
        wrapper = shape(base, MARKER)
        classification = classify(wrapper)
        if rule is not None and shape is _SHAPES[0]:
            assert classification.rule is ClassificationRule(rule)
        _assert_no_echo(wrapper)
    assert caplog.records == []
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_the_property_holds_for_generated_text_around_every_rule():
    generator = random.Random(20261226)
    alphabet = ["", " ", "\n", MARKER, MARKER.upper(), "'", '"', "{", "%s", "{0}", "\\", "é", "/home/x"]
    for _ in range(300):
        rule, base = generator.choice(_MATCHING)
        junk = lambda: "".join(generator.choice(alphabet) for _ in range(generator.randint(1, 6)))  # noqa: E731
        wrapper = {**base, "result": junk() + base.get("result", "") + junk(),
                   "errors": [junk(), base.get("result", "") + junk()], "extra": junk()}
        if MARKER not in repr(wrapper):
            wrapper["extra"] = MARKER
        _assert_no_echo(wrapper)
        if rule is not None and "result" in base:
            assert classify(wrapper).rule is not None


@pytest.mark.parametrize("leak", [
    lambda wrapper: [f"stopped: {wrapper['result']}"],
    lambda wrapper: [repr(wrapper)],
    lambda wrapper: [Classification(CLASS.UNKNOWN, None, 10 ** 30)],
    lambda wrapper: [Classification(CLASS.UNKNOWN, None, True)],
    lambda wrapper: [Classification("rate_limited_window")],
], ids=["sentence", "repr", "huge-status", "bool-status", "bare-string-class"])
def test_the_property_check_itself_fails_on_an_echo(leak):
    with pytest.raises(AssertionError):
        _assert_no_echo({"is_error": True, "result": f"rate limit {MARKER}"}, outputs=leak)


def test_a_hostile_cap_is_the_operators_own_value_and_the_only_input_text_a_sentence_carries():
    wrapper = {"subtype": "error_max_budget_usd", "is_error": True, "result": MARKER, "total_cost_usd": 1}
    sentence = api_billing_sentence(classify(wrapper), wrapper, max_budget_usd="0.50")
    assert MARKER not in sentence and "the configured cap of USD 0.50" in sentence


def test_the_module_performs_no_io_and_writes_no_log():
    source = Path(provider_limits.__file__).read_text(encoding="utf-8")
    for forbidden in ("import logging", "import os", "import subprocess", "import socket", "print(", "open(",
                      "time.sleep", "import time", "import random"):
        assert forbidden not in source, forbidden
