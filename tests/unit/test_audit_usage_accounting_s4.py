"""WI-API-S4-001: the audit's and the report's usage accounting by access mode.

Synthetic archived Attempts (``tests/fixtures/bp6``) with ``usage.json``
records shaped as ``serialization.usage_record_to_data`` writes them. Three
kinds of figure are kept apart: measured tokens, the provider's estimate
(``api_key`` only, never added across access modes) and the bill (the
Console's, never present here).
"""

from __future__ import annotations

import hashlib
import json

import pytest

from tests.fixtures.bp6 import archive_builder as ab
from workflow_coordinator.frontdoor import audit as au
from workflow_coordinator.frontdoor import report as rp

SENTINEL_KEY_PATH = "/home/example/.secrets/anthropic.key"


def _access_record(hop_id: str, access: str) -> dict:
    record = {
        "run_id": "RUN-1", "hop_id": hop_id, "invocation_id": f"INV-{hop_id}", "phase": "implement",
        "adapter": "claude_cli", "boundary": "direct", "access": access,
        "authentication": {"outcome": "matched"},
    }
    if access == "api_key":
        record.update(max_budget_usd="0.50", key_file="admitted")
    return record


def _audit(tmp_path, hops, access_records=None):
    attempt_dir = ab.build_attempt(tmp_path, hops=hops)
    if access_records is not None:
        manifest_path = attempt_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        checkout = next(
            entry["path"].split("/")[2] for entry in manifest["copied_files"]
            if entry["path"].startswith("run/checkouts/"))
        relpath = f"run/checkouts/{checkout}/provider-access.json"
        data = json.dumps({"schema_version": 1, "records": access_records}).encode()
        (attempt_dir / relpath).write_bytes(data)
        manifest["copied_files"].append({
            "path": relpath, "source": "/state/" + relpath,
            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return au.project_audit(attempt_dir)


def _hop(hop_id, role, **usage):
    return ab.HopSpec(hop_id=hop_id, sequence=int(hop_id[1:]), role=role, usage=ab.usage_record(role=role, **usage))


def _api(cost, **usage):
    return {"access": "api_key", "estimated_cost_usd": cost, "cost_basis": "list", **usage}


def _mixed_hops():
    return [
        _hop("H001", "worker", input_tokens=10, output_tokens=5, **_api(0.01)),
        _hop("H002", "independent_reviewer", input_tokens=1, output_tokens=1, **_api(0.02)),
        _hop("H003", "worker", input_tokens=100, output_tokens=50, access="subscription"),
    ]


class TestPerHopProjection:
    def test_an_api_key_hop_projects_the_additions_and_the_estimate(self, tmp_path):
        model_entry = {
            "model": "claude-haiku-5-5", "input_tokens": 2, "output_tokens": 4, "cache_read_tokens": 9,
            "cache_creation_tokens": 13, "reasoning_output_tokens": 0,
            "cache_creation_5m_tokens": 3, "cache_creation_1h_tokens": 10,
            "server_tool_requests": {"web_search": 1, "web_fetch": None},
            "estimated_cost_usd": 0.0019, "cost_basis": "list",
        }
        hops = [_hop(
            "H001", "worker", input_tokens=2, output_tokens=4, per_model=[model_entry],
            cache_creation_5m_tokens=3, cache_creation_1h_tokens=10, turns=2,
            server_tool_requests={"web_search": 1, "web_fetch": None}, **_api(0.0019))]
        [hop] = _audit(tmp_path, hops)["hops"]
        usage = hop["usage"]
        assert usage["access"] == "api_key" and usage["turns"] == 2
        assert (usage["estimated_cost_usd"], usage["cost_basis"]) == (0.0019, "list")
        assert (usage["cache_creation_5m_tokens"], usage["cache_creation_1h_tokens"]) == (3, 10)
        assert usage["server_tool_requests"] == {"web_search": 1, "web_fetch": None}
        assert usage["per_model"] == [model_entry]

    def test_a_subscription_record_that_carries_an_estimate_is_projected_without_it(self, tmp_path):
        hops = [_hop("H001", "worker", access="subscription", estimated_cost_usd=1.0, cost_basis="list",
                     per_model=[{"model": "m", "input_tokens": 1, "output_tokens": 1, "cache_read_tokens": None,
                                 "cache_creation_tokens": None, "reasoning_output_tokens": None,
                                 "estimated_cost_usd": 1.0, "cost_basis": "list"}])]
        usage = _audit(tmp_path, hops)["hops"][0]["usage"]
        assert usage["access"] == "subscription"
        assert "estimated_cost_usd" not in json.dumps(usage) and "cost_basis" not in json.dumps(usage)

    def test_a_record_without_the_additions_projects_exactly_as_before(self, tmp_path):
        audit = _audit(tmp_path, [_hop("H001", "worker", input_tokens=2, output_tokens=4)])
        assert set(audit["hops"][0]["usage"]) == {
            "coverage", "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens",
            "reasoning_output_tokens", "input_includes_cache_read", "per_model"}
        assert set(audit["usage"]) == {"coverage_counts", "totals", "by_role", "by_model"}
        assert set(audit["usage"]["totals"]) == {
            "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens",
            "reasoning_output_tokens"}
        assert "billed_usage_unmeasured" not in audit["limits"]

    @pytest.mark.parametrize("bad", [True, -1, "3", 1.5, None])
    def test_a_malformed_addition_is_dropped_not_projected(self, tmp_path, bad):
        hops = [_hop("H001", "worker", access="api_key", turns=bad, cache_creation_5m_tokens=bad,
                     estimated_cost_usd=bad if bad != 1.5 else -1.0, cost_basis="List Price!")]
        usage = _audit(tmp_path, hops)["hops"][0]["usage"]
        for key in ("turns", "cache_creation_5m_tokens", "estimated_cost_usd", "cost_basis"):
            assert key not in usage


class TestAggregationByAccess:
    def test_tokens_are_totalled_per_access_mode(self, tmp_path):
        usage = _audit(tmp_path, _mixed_hops())["usage"]
        assert set(usage["by_access"]) == {"api_key", "subscription"}
        assert usage["by_access"]["api_key"]["input_tokens"] == {"value": 11, "lower_bound": False}
        assert usage["by_access"]["api_key"]["output_tokens"] == {"value": 6, "lower_bound": False}
        assert usage["by_access"]["subscription"]["input_tokens"] == {"value": 100, "lower_bound": False}
        # the Run-wide token total still spans the modes (tokens are tokens)
        assert usage["totals"]["input_tokens"] == {"value": 111, "lower_bound": False}

    def test_the_estimate_total_is_api_key_only_and_labelled(self, tmp_path):
        usage = _audit(tmp_path, _mixed_hops())["usage"]
        assert usage["by_access"]["api_key"]["estimated_cost_usd"] == {
            "value": 0.03, "lower_bound": False, "basis": ["list"], "access": "api_key"}
        assert "estimated_cost_usd" not in usage["by_access"]["subscription"]

    def test_estimates_are_never_added_across_modes_or_into_the_run_total(self, tmp_path):
        usage = _audit(tmp_path, _mixed_hops())["usage"]
        assert "estimated_cost_usd" not in usage["totals"]
        # the worker role spans both modes: its estimate covers its api_key Hop only
        worker = usage["by_role"]["worker"]["estimated_cost_usd"]
        assert worker["value"] == 0.01 and worker["access"] == "api_key"
        assert usage["by_role"]["independent_reviewer"]["estimated_cost_usd"]["value"] == 0.02

    def test_the_implementation_to_assurance_ratio_is_derivable_from_by_role(self, tmp_path):
        hops = [_hop("H001", "worker", input_tokens=10, output_tokens=5, **_api(0.06)),
                _hop("H002", "independent_reviewer", input_tokens=1, output_tokens=1, **_api(0.02))]
        by_role = _audit(tmp_path, hops)["usage"]["by_role"]
        assert by_role["worker"]["estimated_cost_usd"]["value"] / (
            by_role["independent_reviewer"]["estimated_cost_usd"]["value"]) == pytest.approx(3.0)

    def test_by_model_carries_the_api_key_estimate_of_that_model(self, tmp_path):
        hops = [_hop("H001", "worker", model="claude-haiku-5-5", **_api(0.01), input_tokens=1, output_tokens=1),
                _hop("H002", "worker", model="claude-sonnet-5-5", **_api(0.5), input_tokens=1, output_tokens=1)]
        by_model = _audit(tmp_path, hops)["usage"]["by_model"]
        assert by_model["claude-haiku-5-5"]["estimated_cost_usd"]["value"] == 0.01
        assert by_model["claude-sonnet-5-5"]["estimated_cost_usd"]["value"] == 0.5

    def test_the_estimate_sum_is_exact_decimal_not_float_accumulation(self, tmp_path):
        hops = [_hop(f"H00{n}", "worker", **_api(0.1), input_tokens=1, output_tokens=1) for n in (1, 2, 3)]
        value = _audit(tmp_path, hops)["usage"]["by_access"]["api_key"]["estimated_cost_usd"]["value"]
        assert value == 0.3  # 0.1 + 0.1 + 0.1 == 0.30000000000000004 in floats

    def test_an_api_key_hop_without_an_estimate_makes_the_total_a_lower_bound(self, tmp_path):
        hops = [_hop("H001", "worker", **_api(0.01), input_tokens=1, output_tokens=1),
                _hop("H002", "worker", access="api_key", input_tokens=1, output_tokens=1)]
        figure = _audit(tmp_path, hops)["usage"]["by_access"]["api_key"]["estimated_cost_usd"]
        assert figure["value"] == 0.01 and figure["lower_bound"] is True

    def test_no_estimate_known_at_all_is_null_never_zero(self, tmp_path):
        hops = [_hop("H001", "worker", access="api_key", input_tokens=1, output_tokens=1)]
        figure = _audit(tmp_path, hops)["usage"]["by_access"]["api_key"]["estimated_cost_usd"]
        assert figure == {"value": None, "lower_bound": False, "basis": [], "access": "api_key"}

    def test_a_hop_naming_no_access_is_counted_as_unspecified(self, tmp_path):
        hops = [_hop("H001", "worker", **_api(0.01), input_tokens=1, output_tokens=1),
                _hop("H002", "worker", adapter="codex_cli", input_tokens=7, output_tokens=7)]
        by_access = _audit(tmp_path, hops)["usage"]["by_access"]
        assert by_access["unspecified"]["input_tokens"] == {"value": 7, "lower_bound": False}
        assert "estimated_cost_usd" not in by_access["unspecified"]

    def test_an_archive_in_which_no_hop_names_its_access_has_no_by_access(self, tmp_path):
        hops = [_hop("H001", "worker", input_tokens=1, output_tokens=1)]
        assert "by_access" not in _audit(tmp_path, hops)["usage"]

    def test_the_access_comes_from_provider_access_when_the_record_names_none(self, tmp_path):
        hops = [_hop("H001", "worker", input_tokens=4, output_tokens=4),
                _hop("H002", "worker", input_tokens=9, output_tokens=9)]
        audit = _audit(tmp_path, hops, [_access_record("H001", "api_key"), _access_record("H002", "subscription")])
        by_access = audit["usage"]["by_access"]
        assert by_access["api_key"]["input_tokens"]["value"] == 4
        assert by_access["subscription"]["input_tokens"]["value"] == 9
        # an archive that predates the estimate: api_key, nothing estimated
        assert by_access["api_key"]["estimated_cost_usd"]["value"] is None
        assert "access" not in audit["hops"][0]["usage"]  # the hop entry stays as recorded

    def test_the_records_own_access_outranks_provider_access(self, tmp_path):
        hops = [_hop("H001", "worker", access="subscription", input_tokens=4, output_tokens=4)]
        audit = _audit(tmp_path, hops, [_access_record("H001", "api_key")])
        assert set(audit["usage"]["by_access"]) == {"subscription"}

    def test_the_optional_token_metrics_appear_only_when_reported(self, tmp_path):
        hops = [_hop("H001", "worker", access="subscription", cache_creation_5m_tokens=5,
                     cache_creation_1h_tokens=0, server_tool_requests={"web_search": 2, "web_fetch": None},
                     input_tokens=1, output_tokens=1),
                _hop("H002", "worker", access="subscription", cache_creation_5m_tokens=7,
                     input_tokens=1, output_tokens=1)]
        totals = _audit(tmp_path, hops)["usage"]["totals"]
        assert totals["cache_creation_5m_tokens"] == {"value": 12, "lower_bound": False}
        assert totals["cache_creation_1h_tokens"] == {"value": 0, "lower_bound": True}
        assert totals["web_search_requests"] == {"value": 2, "lower_bound": True}
        assert "web_fetch_requests" not in totals


class TestBilledUsageUnmeasured:
    def test_an_api_key_hop_with_no_measured_usage_names_the_limit_and_the_hop(self, tmp_path):
        hops = [_hop("H001", "worker", **_api(0.01), input_tokens=1, output_tokens=1),
                _hop("H002", "worker", access="api_key", coverage="none", input_tokens=None, output_tokens=None)]
        audit = _audit(tmp_path, hops)
        assert "billed_usage_unmeasured" in audit["limits"]
        assert audit["usage"]["billed_usage_unmeasured_hops"] == ["H002"]
        assert "usage_partially_reported" in audit["limits"]

    def test_a_subscription_hop_with_no_usage_keeps_todays_limits(self, tmp_path):
        hops = [_hop("H001", "worker", access="subscription", coverage="none", input_tokens=None,
                     output_tokens=None)]
        audit = _audit(tmp_path, hops)
        assert "billed_usage_unmeasured" not in audit["limits"]
        assert "billed_usage_unmeasured_hops" not in audit["usage"]
        assert "usage_not_reported" in audit["limits"]

    def test_an_api_key_hop_with_measured_usage_does_not_name_it(self, tmp_path):
        hops = [_hop("H001", "worker", **_api(0.01), input_tokens=1, output_tokens=1)]
        assert "billed_usage_unmeasured" not in _audit(tmp_path, hops)["limits"]

    def test_the_access_of_an_unmeasured_hop_may_come_from_provider_access(self, tmp_path):
        # the L2 timeout Run (R3): a record of coverage none, access only in provider-access.json
        hops = [_hop("H001", "worker", coverage="none", input_tokens=None, output_tokens=None)]
        audit = _audit(tmp_path, hops, [_access_record("H001", "api_key")])
        assert "billed_usage_unmeasured" in audit["limits"]
        assert audit["usage"]["billed_usage_unmeasured_hops"] == ["H001"]


class TestReport:
    def test_an_api_key_run_reports_the_estimate_labelled_and_per_mode(self, tmp_path):
        report = rp.build_report(_audit(tmp_path, _mixed_hops()))
        text = rp.render_report_text(report)
        lines = text.splitlines()
        assert "usage total input=111 output=56" in lines
        assert "usage mode  api_key  input=11 output=6 estimate USD 0.03 (api_key Hops only, list)" in lines
        assert "usage mode  subscription  input=100 output=50" in lines
        assert ("usage role  worker  input=110 output=55 estimate USD 0.01 (api_key Hops only, list)") in lines
        assert any(line.startswith("usage note") and "never the bill" in line and "Console's" in line
                   for line in lines)
        # a cost figure never appears without the word "estimate"
        for line in lines:
            if "USD" in line and not line.startswith("access "):
                assert "estimate" in line
        assert report["usage"]["by_access"]["api_key"]["estimated_cost_usd"]["value"] == 0.03

    def test_the_estimate_is_not_rendered_in_scientific_notation_or_rounded(self, tmp_path):
        hops = [_hop("H001", "worker", **_api(0.00063596), input_tokens=1, output_tokens=1)]
        text = rp.render_report_text(rp.build_report(_audit(tmp_path, hops)))
        assert "estimate USD 0.00063596 (api_key Hops only, list)" in text

    def test_a_lower_bound_estimate_is_marked(self, tmp_path):
        hops = [_hop("H001", "worker", **_api(0.01), input_tokens=1, output_tokens=1),
                _hop("H002", "worker", access="api_key", input_tokens=1, output_tokens=1)]
        text = rp.render_report_text(rp.build_report(_audit(tmp_path, hops)))
        assert "estimate USD 0.01+ (api_key Hops only, list)" in text

    def test_a_subscription_only_run_shows_no_cost_figure_and_no_note(self, tmp_path):
        hops = [_hop("H001", "worker", access="subscription", input_tokens=3, output_tokens=2)]
        text = rp.render_report_text(rp.build_report(_audit(tmp_path, hops)))
        assert "usage mode  subscription  input=3 output=2" in text
        assert "USD" not in text and "estimate" not in text and "usage note" not in text

    def test_an_unmeasured_api_key_hop_is_reported_even_when_nothing_was_reported(self, tmp_path):
        hops = [_hop("H001", "worker", access="api_key", coverage="none", input_tokens=None, output_tokens=None)]
        report = rp.build_report(_audit(tmp_path, hops))
        assert report["usage"] is None  # nothing was measured: the earlier wording is kept
        assert report["billed_usage_unmeasured"] == ["H001"]
        text = rp.render_report_text(report)
        assert not any(line.startswith("usage ") for line in text.splitlines())
        line = next(line for line in text.splitlines() if line.startswith("unmeasured"))
        assert "H001" in line and "its usage is unknown and cost of unknown amount may have been incurred" in line
        assert "limits: " in text and "billed_usage_unmeasured" in text

    def test_a_run_without_s4_figures_reports_exactly_as_before(self, tmp_path):
        report = rp.build_report(_audit(tmp_path, [_hop("H001", "worker", input_tokens=2, output_tokens=4)]))
        assert set(report["usage"]) == {"coverage_counts", "totals", "by_role"}
        assert "billed_usage_unmeasured" not in report
        text = rp.render_report_text(report)
        assert "usage mode" not in text and "unmeasured" not in text and "estimate" not in text

    def test_neither_the_audit_nor_the_report_carries_a_credential_or_a_key_path(self, tmp_path):
        audit = _audit(tmp_path, _mixed_hops(), [_access_record("H001", "api_key")])
        report = rp.build_report(audit)
        rendered = json.dumps(audit) + rp.render_report_json(report) + rp.render_report_text(report)
        assert "sk-ant-" not in rendered and SENTINEL_KEY_PATH not in rendered
        assert ".secrets" not in rendered and "apiKeyHelper" not in rendered
