"""WI-API-S4-001: Claude usage extraction with the L2-based corrections and the
S4 figures, from synthetic CLI result JSON only (no provider is ever run).

The shapes follow the operator's live observations
(``l1-live-check-results.adoc``, ``l2-live-qualification-results.adoc``):
the budget stop has a zero top-level ``usage`` next to a ``modelUsage`` with
the real counts, and the CLI's own estimate is ``total_cost_usd`` and the
per-model ``costUSD`` with ``costBasis``.
"""

from __future__ import annotations

import copy
import json

import pytest

from workflow_coordinator.claude_adapter import _usage_from_wrapper_stdout
from workflow_coordinator.model import (
    NO_USAGE_REPORTED,
    ServerToolRequests,
    UsageCoverage,
)

HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"


def _usage(**overrides) -> dict:
    usage = {
        "input_tokens": 2,
        "output_tokens": 4,
        "cache_read_input_tokens": 9074,
        "cache_creation_input_tokens": 12736,
        "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 12736},
        "output_tokens_details": {"thinking_tokens": 0},
        "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0},
    }
    usage.update(overrides)
    return usage


def _entry(**overrides) -> dict:
    entry = {
        "inputTokens": 2,
        "outputTokens": 4,
        "cacheReadInputTokens": 9074,
        "cacheCreationInputTokens": 12736,
        "cacheCreationEphemeral5mInputTokens": 0,
        "cacheCreationEphemeral1hInputTokens": 12736,
        "thinkingTokens": 0,
        "webSearchRequests": 0,
        "costUSD": 0.00264014,
        "costBasis": "list",
        "provider": "firstParty",
    }
    entry.update(overrides)
    return entry


def _wrapper(**overrides) -> dict:
    wrapper = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "num_turns": 1,
        "total_cost_usd": 0.00264014,
        "usage": _usage(),
        "modelUsage": {HAIKU: _entry()},
    }
    wrapper.update(overrides)
    return wrapper


# The live budget stop of L2 run R4, written from the observed field list:
# top-level usage all zero, modelUsage with the real figures and no
# cacheReadInputTokens entry.
def _budget_stop() -> dict:
    return {
        "type": "result",
        "subtype": "error_max_budget_usd",
        "is_error": True,
        "terminal_reason": "budget_exhausted",
        "errors": ["Reached maximum budget ($0.001)"],
        "num_turns": 1,
        "total_cost_usd": 0.001857,
        "usage": {
            "input_tokens": 0, "output_tokens": 0,
            "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
        },
        "modelUsage": {HAIKU: {
            "inputTokens": 2, "outputTokens": 106, "cacheCreationInputTokens": 14429,
            "costUSD": 0.001857, "costBasis": "list",
        }},
    }


def _parse(wrapper, access=None):
    return _usage_from_wrapper_stdout(wrapper if isinstance(wrapper, str) else json.dumps(wrapper), access)


class TestSuccessWithModelUsageAndCost:
    def test_api_key_carries_every_figure_and_the_clis_own_estimate(self):
        usage = _parse(_wrapper(), "api_key")
        assert usage.coverage is UsageCoverage.COMPLETE
        assert (usage.input_tokens, usage.output_tokens) == (2, 4)
        assert (usage.cache_read_tokens, usage.cache_creation_tokens) == (9074, 12736)
        assert usage.reasoning_output_tokens == 0
        assert (usage.cache_creation_5m_tokens, usage.cache_creation_1h_tokens) == (0, 12736)
        assert usage.server_tool_requests == ServerToolRequests(web_search=0, web_fetch=0)
        assert usage.turns == 1
        assert usage.access == "api_key"
        assert usage.estimated_cost_usd == 0.00264014
        assert usage.cost_basis == "list"
        [entry] = usage.per_model
        assert (entry.model, entry.estimated_cost_usd, entry.cost_basis) == (HAIKU, 0.00264014, "list")
        assert (entry.cache_creation_5m_tokens, entry.cache_creation_1h_tokens) == (0, 12736)
        assert entry.server_tool_requests == ServerToolRequests(web_search=0, web_fetch=None)

    def test_subscription_carries_tokens_only_and_never_an_estimate(self):
        usage = _parse(_wrapper(), "subscription")
        assert usage.access == "subscription"
        assert (usage.input_tokens, usage.output_tokens, usage.cache_creation_tokens) == (2, 4, 12736)
        assert usage.turns == 1
        assert usage.estimated_cost_usd is None and usage.cost_basis is None
        [entry] = usage.per_model
        assert entry.estimated_cost_usd is None and entry.cost_basis is None

    def test_without_an_access_nothing_monetary_is_read(self):
        usage = _parse(_wrapper())
        assert usage.access is None
        assert usage.estimated_cost_usd is None and usage.per_model[0].estimated_cost_usd is None

    def test_the_estimate_is_the_clis_total_not_a_sum_computed_here(self):
        wrapper = _wrapper(total_cost_usd=1.25)  # deliberately unequal to the per-model figure
        assert _parse(wrapper, "api_key").estimated_cost_usd == 1.25

    def test_a_missing_total_is_unknown_not_summed_from_the_models(self):
        wrapper = _wrapper()
        del wrapper["total_cost_usd"]
        usage = _parse(wrapper, "api_key")
        assert usage.estimated_cost_usd is None
        assert usage.per_model[0].estimated_cost_usd == 0.00264014


class TestBudgetStopTheL2Shape:
    def test_zero_top_level_usage_next_to_real_model_usage_is_not_complete_zeros(self):
        usage = _parse(_budget_stop(), "api_key")
        assert usage.input_tokens == 2
        assert usage.output_tokens == 106
        assert usage.cache_creation_tokens == 14429
        assert usage.coverage is UsageCoverage.COMPLETE
        assert (usage.input_tokens, usage.output_tokens) != (0, 0)

    def test_a_figure_the_model_entry_did_not_report_stays_unknown_never_zero(self):
        usage = _parse(_budget_stop(), "api_key")
        # the entry has no cacheReadInputTokens/thinkingTokens and ``usage``
        # is empty: the zeros of ``usage`` are not a measurement.
        assert usage.cache_read_tokens is None
        assert usage.reasoning_output_tokens is None
        assert usage.cache_creation_5m_tokens is None and usage.cache_creation_1h_tokens is None
        assert usage.server_tool_requests is None

    def test_the_estimate_and_the_overshoot_basis_are_recorded_for_api_key(self):
        usage = _parse(_budget_stop(), "api_key")
        assert usage.estimated_cost_usd == 0.001857 and usage.cost_basis == "list"
        assert usage.turns == 1

    def test_a_subscription_record_of_the_same_result_has_the_tokens_and_no_estimate(self):
        usage = _parse(_budget_stop(), "subscription")
        assert (usage.input_tokens, usage.output_tokens) == (2, 106)
        assert usage.estimated_cost_usd is None and usage.cost_basis is None

    def test_model_usage_entry_missing_the_output_figure_is_partial_not_complete_zero(self):
        wrapper = _budget_stop()
        del wrapper["modelUsage"][HAIKU]["outputTokens"]
        usage = _parse(wrapper, "api_key")
        assert usage.output_tokens is None
        assert usage.input_tokens == 2
        assert usage.coverage is UsageCoverage.PARTIAL

    def test_genuinely_empty_usage_with_empty_model_usage_stays_the_reported_zeros(self):
        # L1 run 2 (helper failure): no request was made; both are empty. The
        # zeros are the CLI's own report, the contract is unchanged.
        wrapper = {
            "type": "result", "subtype": "success", "is_error": True, "api_error_status": 401,
            "total_cost_usd": 0, "modelUsage": {},
            "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0},
        }
        usage = _parse(wrapper, "api_key")
        assert usage.coverage is UsageCoverage.COMPLETE
        assert (usage.input_tokens, usage.output_tokens) == (0, 0)
        assert usage.estimated_cost_usd == 0.0
        assert usage.per_model == ()


class TestErrorResults:
    def test_an_error_result_with_usage_is_read(self):
        wrapper = _wrapper(subtype="error_during_execution", is_error=True)
        usage = _parse(wrapper, "api_key")
        assert usage.coverage is UsageCoverage.COMPLETE and usage.input_tokens == 2

    def test_an_error_result_without_any_usage_field_is_none_coverage(self):
        wrapper = {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "x"}
        usage = _parse(wrapper, "api_key")
        assert usage.coverage is UsageCoverage.NONE
        assert usage.input_tokens is None and usage.output_tokens is None
        assert usage.cache_read_tokens is None and usage.cache_creation_tokens is None
        assert usage.per_model == () and usage.turns is None
        assert usage.estimated_cost_usd is None
        assert usage.access == "api_key"


class TestRobustness:
    def test_unknown_fields_everywhere_change_nothing(self):
        base = _parse(_wrapper(), "api_key")
        noisy = _wrapper(future_field={"a": [1, 2]}, another=None)
        noisy["usage"]["future_usage_field"] = "x"
        noisy["usage"]["server_tool_use"]["web_future_requests"] = 9
        noisy["modelUsage"][HAIKU]["futureModelField"] = [1]
        assert _parse(noisy, "api_key") == base

    def test_a_result_without_usage_fields_is_none_coverage_never_zero(self):
        usage = _parse({"type": "result", "subtype": "success", "is_error": False, "num_turns": 3}, "subscription")
        assert usage.coverage is UsageCoverage.NONE
        for value in (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens,
                      usage.cache_creation_tokens, usage.reasoning_output_tokens,
                      usage.cache_creation_5m_tokens, usage.cache_creation_1h_tokens,
                      usage.server_tool_requests, usage.estimated_cost_usd):
            assert value is None
        assert usage.turns == 3 and usage.access == "subscription"

    @pytest.mark.parametrize("access", ["api_key", "subscription"])
    def test_a_timeout_has_no_result_so_usage_is_unknown(self, access):
        usage = _parse("", access)
        assert usage.coverage is UsageCoverage.NONE
        assert usage.input_tokens is None and usage.estimated_cost_usd is None and usage.per_model == ()
        assert usage.access == access

    def test_without_an_access_the_unreported_record_is_the_shared_constant(self):
        assert _parse("") == NO_USAGE_REPORTED
        assert _parse("not json") == NO_USAGE_REPORTED

    @pytest.mark.parametrize("bad", ["0.1", -1.0, True, float("inf"), 1e12, None, [], {}])
    def test_an_estimate_of_any_other_shape_is_unknown(self, bad):
        wrapper = _wrapper(total_cost_usd=bad)
        wrapper["modelUsage"][HAIKU]["costUSD"] = bad
        text = json.dumps(wrapper).replace("Infinity", "1e999")
        usage = _parse(text, "api_key")
        assert usage.estimated_cost_usd is None
        assert usage.per_model[0].estimated_cost_usd is None

    @pytest.mark.parametrize("bad", ["List Price!", "", "x" * 40, 3, None, "/home/user/path", "9list"])
    def test_a_cost_basis_of_any_other_shape_is_dropped(self, bad):
        wrapper = _wrapper()
        wrapper["modelUsage"][HAIKU]["costBasis"] = bad
        usage = _parse(wrapper, "api_key")
        assert usage.cost_basis is None and usage.per_model[0].cost_basis is None

    def test_a_non_integer_turn_count_is_unknown(self):
        assert _parse(_wrapper(num_turns="2"), "api_key").turns is None
        assert _parse(_wrapper(num_turns=True), "api_key").turns is None


class TestHeadlineFiguresAreTheModelUsageSums:
    def test_mixed_models_are_summed_and_kept_per_model(self):
        wrapper = _wrapper()
        wrapper["modelUsage"] = {
            SONNET: _entry(inputTokens=10, outputTokens=20, cacheReadInputTokens=100,
                           cacheCreationInputTokens=300, thinkingTokens=5, costUSD=0.5),
            HAIKU: _entry(inputTokens=1, outputTokens=2, cacheReadInputTokens=3,
                          cacheCreationInputTokens=4, thinkingTokens=1, costUSD=0.25),
        }
        usage = _parse(wrapper, "api_key")
        assert (usage.input_tokens, usage.output_tokens) == (11, 22)
        assert (usage.cache_read_tokens, usage.cache_creation_tokens) == (103, 304)
        assert usage.reasoning_output_tokens == 6
        assert [entry.model for entry in usage.per_model] == [HAIKU, SONNET]
        assert [entry.estimated_cost_usd for entry in usage.per_model] == [0.25, 0.5]
        assert usage.cost_basis == "list"

    def test_the_sum_includes_calls_the_top_level_usage_omits(self):
        wrapper = _wrapper()
        wrapper["modelUsage"] = {
            HAIKU: _entry(inputTokens=2, outputTokens=4),
            SONNET: _entry(inputTokens=5, outputTokens=9),  # an internal call
        }
        usage = _parse(wrapper, "subscription")
        assert (usage.input_tokens, usage.output_tokens) == (7, 13)

    def test_models_of_different_bases_leave_the_invocation_basis_unknown(self):
        wrapper = _wrapper()
        wrapper["modelUsage"] = {HAIKU: _entry(costBasis="list"), SONNET: _entry(costBasis="managed")}
        usage = _parse(wrapper, "api_key")
        assert usage.cost_basis is None
        assert [entry.cost_basis for entry in usage.per_model] == ["list", "managed"]

    def test_a_figure_one_entry_lacks_comes_from_usage_when_usage_carries_counts(self):
        wrapper = _wrapper(usage=_usage(output_tokens_details={"thinking_tokens": 7}))
        del wrapper["modelUsage"][HAIKU]["thinkingTokens"]
        usage = _parse(wrapper, "api_key")
        assert usage.reasoning_output_tokens == 7
        assert usage.output_tokens == 4

    def test_with_no_model_usage_the_figures_come_from_usage_as_before(self):
        wrapper = _wrapper()
        del wrapper["modelUsage"]
        usage = _parse(wrapper, "api_key")
        assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens) == (2, 4, 9074)
        assert usage.per_model == ()
        assert usage.estimated_cost_usd == 0.00264014 and usage.cost_basis is None


class TestCacheCreationSplitAndServerTools:
    def test_the_five_minute_and_one_hour_split_is_summed_over_models(self):
        wrapper = _wrapper()
        wrapper["modelUsage"] = {
            HAIKU: _entry(cacheCreationEphemeral5mInputTokens=100, cacheCreationEphemeral1hInputTokens=0),
            SONNET: _entry(cacheCreationEphemeral5mInputTokens=20, cacheCreationEphemeral1hInputTokens=30),
        }
        usage = _parse(wrapper, "api_key")
        assert (usage.cache_creation_5m_tokens, usage.cache_creation_1h_tokens) == (120, 30)
        assert [(e.cache_creation_5m_tokens, e.cache_creation_1h_tokens) for e in usage.per_model] == [
            (100, 0), (20, 30)]

    def test_the_split_falls_back_to_usage_when_the_entries_do_not_report_it(self):
        wrapper = _wrapper(usage=_usage(cache_creation={
            "ephemeral_5m_input_tokens": 7000, "ephemeral_1h_input_tokens": 5736}))
        for key in ("cacheCreationEphemeral5mInputTokens", "cacheCreationEphemeral1hInputTokens"):
            del wrapper["modelUsage"][HAIKU][key]
        usage = _parse(wrapper, "subscription")
        assert (usage.cache_creation_5m_tokens, usage.cache_creation_1h_tokens) == (7000, 5736)

    def test_server_tool_requests_are_summed_over_models_and_fall_back_for_fetch(self):
        wrapper = _wrapper(usage=_usage(server_tool_use={"web_search_requests": 5, "web_fetch_requests": 4}))
        wrapper["modelUsage"] = {
            HAIKU: _entry(webSearchRequests=3),
            SONNET: _entry(webSearchRequests=2),
        }
        usage = _parse(wrapper, "api_key")
        # web_search: both entries report it (3 + 2); web_fetch: no entry does, so ``usage``.
        assert usage.server_tool_requests == ServerToolRequests(web_search=5, web_fetch=4)
        assert [entry.server_tool_requests for entry in usage.per_model] == [
            ServerToolRequests(3, None), ServerToolRequests(2, None)]

    def test_per_model_fetch_requests_are_read_when_present(self):
        wrapper = _wrapper()
        wrapper["modelUsage"][HAIKU]["webFetchRequests"] = 6
        usage = _parse(wrapper, "api_key")
        assert usage.per_model[0].server_tool_requests == ServerToolRequests(0, 6)
        assert usage.server_tool_requests == ServerToolRequests(0, 6)

    def test_no_server_tool_figure_anywhere_is_none_not_zero(self):
        wrapper = _wrapper()
        del wrapper["usage"]["server_tool_use"]
        del wrapper["modelUsage"][HAIKU]["webSearchRequests"]
        usage = _parse(wrapper, "api_key")
        assert usage.server_tool_requests is None and usage.per_model[0].server_tool_requests is None

    def test_wrong_typed_split_figures_are_unknown(self):
        wrapper = _wrapper()
        wrapper["modelUsage"][HAIKU]["cacheCreationEphemeral5mInputTokens"] = "0"
        wrapper["usage"]["cache_creation"]["ephemeral_5m_input_tokens"] = -1
        usage = _parse(wrapper, "api_key")
        assert usage.cache_creation_5m_tokens is None
        assert usage.cache_creation_1h_tokens == 12736


def test_the_input_wrapper_is_never_modified_by_parsing():
    wrapper = _budget_stop()
    before = copy.deepcopy(wrapper)
    _parse(wrapper, "api_key")
    assert wrapper == before
