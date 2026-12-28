"""WI-API-S4-001: billing-stop diagnostics, the usage record of an executed
``api_key`` / ``subscription`` invocation, and its persistence.

A scripted stand-in executable stands for the CLI: it prints the synthetic
result JSON it is told to print (shaped from the operator's live L1/L2
observations) and never contacts anything. No real CLI and no credential are
involved; the key file named below is a path only and is never created.
"""

from __future__ import annotations

import json
import stat
import tempfile
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from workflow_coordinator import claude_adapter as claude_adapter_module
from workflow_coordinator import operator
from workflow_coordinator.adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    AgentExecutionRequest,
    Invocation,
)
from workflow_coordinator.api_access import (
    BILLING_STOP_TEXT_LIMIT,
    REDACTED_KEY_FILE,
    billing_stop_diagnostic,
)
from workflow_coordinator.claude_adapter import ClaudeCliAdapter
from workflow_coordinator.model import UsageCoverage

STAND_IN = textwrap.dedent("""\
    #!/usr/bin/env python3
    import json, sys, time
    argv = sys.argv[1:]
    spec = json.load(open(__SPEC__))
    if "auth" in argv:
        settings = json.load(open(argv[argv.index("--settings") + 1]))
        if "apiKeyHelper" in settings:
            print(json.dumps({"loggedIn": True, "authMethod": "api_key_helper", "apiKeySource": "apiKeyHelper"}))
        else:
            print(json.dumps({"loggedIn": True, "authMethod": "claude.ai"}))
        sys.exit(0)
    if spec.get("sleep"):
        time.sleep(spec["sleep"])
    sys.stdout.write(spec.get("stdout", ""))
    sys.stderr.write(spec.get("stderr", ""))
    sys.exit(spec.get("exit", 0))
""")

HAIKU = "claude-haiku-5-5"

# The provider-neutral sentence of each class, spelled out so that a changed
# word fails here (FTR-WFC-PROVIDER-LIMIT-DETECTION L1).
_LIMIT_TAIL = (
    "; read from provider output, which WFC does not verify, and diagnostics only: the Hop's charge "
    "and the recovery are unchanged"
)
_LIMIT_SENTENCES = {
    "rate_limited_window":
        "Provider limit (rate_limited_window): the CLI's result reports HTTP 429 or a rate limit" + _LIMIT_TAIL,
    "overloaded":
        "Provider limit (overloaded): the CLI's result reports HTTP 529 or an overload" + _LIMIT_TAIL,
    "credit_exhausted":
        "Provider limit (credit_exhausted): the CLI's result reports a credit balance that is too low"
        + _LIMIT_TAIL,
    "spend_limit_reached":
        "Provider limit (spend_limit_reached): the CLI's result reports a spend limit or an API usage limit"
        + _LIMIT_TAIL,
    "per_invocation_budget_reached":
        "Provider limit (per_invocation_budget_reached): the CLI's result reports the per-invocation budget "
        "as reached" + _LIMIT_TAIL,
    "credential_rejected":
        "Provider limit (credential_rejected): the CLI's result reports a rejected key (HTTP 401), an invalid "
        "key or a failing key helper" + _LIMIT_TAIL,
}

# The L2 budget stop (run R4), from the observed field list.
BUDGET_STOP = {
    "type": "result", "subtype": "error_max_budget_usd", "is_error": True,
    "terminal_reason": "budget_exhausted", "errors": ["Reached maximum budget ($0.001)"],
    "num_turns": 1, "total_cost_usd": 0.001857,
    "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
              "cache_creation_input_tokens": 0},
    "modelUsage": {HAIKU: {"inputTokens": 2, "outputTokens": 106, "cacheCreationInputTokens": 14429,
                           "costUSD": 0.001857, "costBasis": "list"}},
}
SUCCESS = {
    "type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "total_cost_usd": 0.0031,
    "usage": {"input_tokens": 6, "output_tokens": 1911, "cache_read_input_tokens": 30536,
              "cache_creation_input_tokens": 16504},
    "modelUsage": {HAIKU: {"inputTokens": 6, "outputTokens": 1911, "cacheReadInputTokens": 30536,
                           "cacheCreationInputTokens": 16504, "costUSD": 0.0031, "costBasis": "list"}},
}


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    tmp_path = tmp_path.resolve()
    coordinator_tmp, short = tmp_path / "coordinator-tmp", tmp_path / "short"
    for directory in (coordinator_tmp, short):
        directory.mkdir()
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, str(coordinator_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(coordinator_tmp))
    monkeypatch.setattr(claude_adapter_module, "_SHORT_TMP_ROOT", short)
    for name in ("WFC_CLAUDE_EXTRA_ENV_NAMES", "WFC_BOUNDARY_AUTHENTICATION_PATH",
                 "WFC_WORK_AREA_MAX_BYTES", "WFC_WORK_AREA_MAX_FILES"):
        monkeypatch.delenv(name, raising=False)
    provider = tmp_path / "provider"
    provider.mkdir()
    spec, executable = provider / "spec.json", provider / "claude"
    executable.write_text(STAND_IN.replace("__SPEC__", repr(str(spec))), encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    repository = tmp_path / "repo"
    repository.mkdir()

    def script(**fields) -> None:
        spec.write_text(json.dumps(fields), encoding="utf-8")

    # A path only: the adapter never reads the file and the stand-in never runs the helper.
    key_file = tmp_path / "secrets" / "anthropic.key"
    return SimpleNamespace(tmp_path=tmp_path, executable=executable, script=script,
                           repository=repository, key_file=key_file)


def _request(host, timeout: float = 30) -> AgentExecutionRequest:
    return AgentExecutionRequest(
        Invocation("RUN-S4", "H001", "INV-H001"), "a bounded task", host.repository,
        ROUTING_RESULT_ENVELOPE_CONTRACT, timeout, permitted_routes=("verify",))


def _adapter(host, access: str, **fields) -> ClaudeCliAdapter:
    channel = host.tmp_path / f"channel-{access}"
    channel.mkdir(exist_ok=True)
    extra = (
        {"max_budget_usd": "0.001", "api_key_file": host.key_file} if access == "api_key" else {})
    return ClaudeCliAdapter(
        channel, model="m", reasoning_effort="high", executable=str(host.executable), access=access,
        **{**extra, **fields})


# -- the pure classifier -------------------------------------------------------

@pytest.mark.parametrize(("wrapper", "expected"), [
    ({"is_error": True, "api_error_status": 400,
      "result": "Your credit balance is too low to access the Anthropic API."}, "credit exhausted"),
    ({"is_error": True, "api_error_status": 429,
      "errors": ["... enforced_spend_limit_reached ..."]}, "a spend limit or tier cap was reached"),
    ({"is_error": True, "api_error_status": 401, "terminal_reason": "api_error",
      "result": "Your apiKeyHelper script is failing"}, "the API key helper failed"),
    ({"is_error": True, "api_error_status": 401, "result": "Invalid API key"}, "rejected (HTTP 401)"),
    ({"is_error": True, "api_error_status": 429, "result": "rate limited"}, "rate limit or overload"),
    ({"is_error": True, "api_error_status": 529, "result": "Overloaded"}, "rate limit or overload"),
    ({"subtype": "error_max_budget_usd", "is_error": True, "terminal_reason": "budget_exhausted",
      "errors": ["Reached maximum budget ($0.001)"]}, "the per-invocation cap was reached"),
    ({"subtype": "error_during_execution", "terminal_reason": "budget_exhausted"},
     "the per-invocation cap was reached"),
])
def test_each_billing_stop_is_named(wrapper, expected):
    diagnostic = billing_stop_diagnostic(wrapper, max_budget_usd="0.50")
    assert diagnostic is not None and diagnostic.startswith("API billing stop: ")
    assert expected in diagnostic


@pytest.mark.parametrize("wrapper", [
    {"type": "result", "subtype": "success", "is_error": False,
     "result": "Your credit balance is too low (the model is quoting a document)"},
    {"is_error": True, "result": "something else went wrong"},
    {"is_error": True, "api_error_status": 500, "result": "internal error"},
    {"is_error": True},
    {},
])
def test_a_success_and_an_unrelated_failure_name_no_billing_stop(wrapper):
    assert billing_stop_diagnostic(wrapper, max_budget_usd="0.50") is None


def test_the_budget_stop_names_the_cap_and_the_overshoot_as_an_estimate():
    wrapper = dict(BUDGET_STOP)
    diagnostic = billing_stop_diagnostic(wrapper, max_budget_usd="0.001")
    assert "the configured cap of USD 0.001" in diagnostic
    assert "the CLI's estimate was USD 0.001857, about USD 0.000857 over the cap" in diagnostic
    assert "estimates, not the bill" in diagnostic


@pytest.mark.parametrize("total", [0.0005, 0.001, None, "0.002", True])
def test_the_overshoot_is_named_only_when_the_estimate_exceeds_the_cap(total):
    wrapper = {**BUDGET_STOP, "total_cost_usd": total}
    diagnostic = billing_stop_diagnostic(wrapper, max_budget_usd="0.001")
    assert "the per-invocation cap was reached" in diagnostic and "over the cap" not in diagnostic


def test_an_unknown_cap_is_named_without_an_amount():
    diagnostic = billing_stop_diagnostic(BUDGET_STOP, max_budget_usd=None)
    assert "the configured cap," in diagnostic and "over the cap" not in diagnostic


def test_a_diagnostic_never_repeats_provider_text_a_path_or_a_key_shape():
    hostile = f"Credit balance is too low {'/home/example/.secrets/anthropic.key'} sk-ant-{'a' * 30} <script>"
    diagnostic = billing_stop_diagnostic(
        {"is_error": True, "api_error_status": 400, "result": hostile, "errors": [hostile]},
        max_budget_usd="0.50")
    assert diagnostic is not None
    for fragment in ("/home/", "sk-ant-", ".secrets", "script", "anthropic.key"):
        assert fragment not in diagnostic


def test_only_the_bounded_start_of_the_result_text_is_matched():
    padding = "x" * (BILLING_STOP_TEXT_LIMIT + 10)
    assert billing_stop_diagnostic(
        {"is_error": True, "result": padding + " credit balance too low"}, max_budget_usd="1") is None
    assert billing_stop_diagnostic(
        {"is_error": True, "result": "credit balance too low " + padding}, max_budget_usd="1") is not None


# -- an executed invocation -------------------------------------------------------

def test_an_api_key_budget_stop_is_recorded_with_its_real_usage_and_named(host):
    host.script(stdout=json.dumps(BUDGET_STOP), exit=1)
    outcome = _adapter(host, "api_key").execute(_request(host))
    assert outcome.candidate_result is None and outcome.returncode == 1
    assert outcome.diagnostics[0] == "Claude CLI exited 1"
    assert outcome.diagnostics[1].startswith("API billing stop: the per-invocation cap was reached")
    assert "the configured cap of USD 0.001" in outcome.diagnostics[1]
    usage = outcome.usage
    assert usage.coverage is UsageCoverage.COMPLETE
    assert (usage.input_tokens, usage.output_tokens, usage.cache_creation_tokens) == (2, 106, 14429)
    assert (usage.access, usage.estimated_cost_usd, usage.cost_basis) == ("api_key", 0.001857, "list")


def test_a_subscription_invocation_gets_no_billing_diagnostic_and_no_estimate(host):
    host.script(stdout=json.dumps({**BUDGET_STOP, "result": "Credit balance is too low"}), exit=1)
    outcome = _adapter(host, "subscription").execute(_request(host))
    # L1 of FTR-WFC-PROVIDER-LIMIT-DETECTION: this subscription wrapper used to
    # add nothing; it is now named by the provider-neutral sentence of its
    # class, still without any API billing wording, cap or estimate.
    assert outcome.diagnostics == ("Claude CLI exited 1", _LIMIT_SENTENCES["per_invocation_budget_reached"])
    assert not any("API billing" in line or "USD" in line for line in outcome.diagnostics)
    usage = outcome.usage
    assert (usage.input_tokens, usage.output_tokens) == (2, 106)
    assert usage.access == "subscription" and usage.estimated_cost_usd is None and usage.cost_basis is None


# -- the subscription path classifies too (FTR-WFC-PROVIDER-LIMIT-DETECTION L1) ------

def _error_wrapper(**fields) -> dict:
    return {"type": "result", "subtype": "error_during_execution", "is_error": True, "num_turns": 1,
            "total_cost_usd": 0, "usage": {"input_tokens": 3, "output_tokens": 5}, **fields}


@pytest.mark.parametrize(("fields", "limit_class"), [
    ({"api_error_status": 429, "result": "usage limit reached"}, "rate_limited_window"),
    ({"result": "You have hit a rate limit"}, "rate_limited_window"),
    ({"api_error_status": 529}, "overloaded"),
    ({"result": "Overloaded"}, "overloaded"),
    ({"api_error_status": 400, "result": "Your credit balance is too low to access the Anthropic API."},
     "credit_exhausted"),
    ({"errors": ["... enforced_spend_limit_reached ..."]}, "spend_limit_reached"),
    ({"subtype": "error_max_budget_usd", "terminal_reason": "budget_exhausted"},
     "per_invocation_budget_reached"),
    ({"api_error_status": 401}, "credential_rejected"),
    ({"result": "Your apiKeyHelper script is failing"}, "credential_rejected"),
])
def test_a_subscription_limit_wrapper_is_named_by_its_class_in_the_diagnostics(host, fields, limit_class):
    host.script(stdout=json.dumps(_error_wrapper(**fields)), exit=1)
    outcome = _adapter(host, "subscription").execute(_request(host))
    # AC-L1-1: the fixed sentence follows the existing transport line, and nothing else is added.
    assert outcome.diagnostics == ("Claude CLI exited 1", _LIMIT_SENTENCES[limit_class])
    assert outcome.timed_out is False and outcome.candidate_result is None and outcome.returncode == 1


def test_a_subscription_429_names_no_cap_and_no_estimate_in_its_sentence(host):
    host.script(stdout=json.dumps(_error_wrapper(api_error_status=429, total_cost_usd=9.5)), exit=1)
    sentence = _adapter(host, "subscription").execute(_request(host)).diagnostics[1]
    assert "USD" not in sentence and "cap" not in sentence and "estimate" not in sentence


@pytest.mark.parametrize("stdout", [
    json.dumps(_error_wrapper(result="something else went wrong")),
    json.dumps(_error_wrapper(api_error_status=500, result="internal error")),
    json.dumps(_error_wrapper(api_error_status=True)),
    json.dumps(SUCCESS | {"result": "Credit balance is too low (quoted by the model)"}),
    json.dumps([_error_wrapper(api_error_status=429)]),
    "Not JSON at all: HTTP 429 rate limit",
    "",
])
def test_an_unmatched_subscription_wrapper_is_unknown_and_adds_no_sentence(host, stdout):
    host.script(stdout=stdout, exit=1)
    outcome = _adapter(host, "subscription").execute(_request(host))
    assert outcome.diagnostics == ("Claude CLI exited 1",)


def test_a_successful_subscription_invocation_adds_no_diagnostic(host):
    host.script(stdout=json.dumps(SUCCESS), exit=0)
    assert _adapter(host, "subscription").execute(_request(host)).diagnostics == ()


def test_a_subscription_timeout_keeps_its_one_transport_line(host):
    host.script(sleep=30)
    outcome = _adapter(host, "subscription").execute(_request(host, timeout=1))
    assert outcome.timed_out is True and outcome.diagnostics == ("Claude CLI timed out",)


def test_the_classification_changes_nothing_but_the_diagnostics(host):
    """The same refusal with and without a recognizable limit differs in the
    diagnostics only: the usage, the candidate, the exit status and the
    timeout fact -- everything a charge or a recovery reads -- are equal."""
    matched, unmatched = {}, {}
    for outcomes, fields in ((matched, {"api_error_status": 429}), (unmatched, {"api_error_status": 418})):
        host.script(stdout=json.dumps(_error_wrapper(**fields)), exit=1)
        outcomes["outcome"] = _adapter(host, "subscription").execute(_request(host))
    one, other = matched["outcome"], unmatched["outcome"]
    assert len(one.diagnostics) == 2 and len(other.diagnostics) == 1
    assert (one.candidate_result, one.returncode, one.timed_out, one.usage) == (
        other.candidate_result, other.returncode, other.timed_out, other.usage)


def test_hostile_provider_text_is_never_echoed_into_a_subscription_diagnostic(host):
    marker = "ZZ-MARKER-5f3a"
    hostile = f"{marker} rate limit {marker} /home/example/.secrets/anthropic.key sk-ant-{'a' * 30}"
    host.script(stdout=json.dumps(_error_wrapper(api_error_status=429, result=hostile, errors=[hostile],
                                                 subtype="error_during_execution")), exit=1)
    outcome = _adapter(host, "subscription").execute(_request(host))
    assert outcome.diagnostics == ("Claude CLI exited 1", _LIMIT_SENTENCES["rate_limited_window"])
    assert all(fragment not in " ".join(outcome.diagnostics)
               for fragment in (marker, "/home/", "sk-ant-", "anthropic.key"))


def test_the_same_wrapper_on_the_api_path_keeps_its_api_billing_sentence_and_gains_no_second_line(host):
    host.script(stdout=json.dumps(_error_wrapper(api_error_status=429)), exit=1)
    outcome = _adapter(host, "api_key").execute(_request(host))
    assert outcome.diagnostics == (
        "Claude CLI exited 1",
        "API billing stop: rate limit or overload (HTTP 429 or 529) after the CLI's own retries: wait, "
        "then continue")


def test_an_api_key_success_carries_the_estimate_and_no_billing_diagnostic(host):
    host.script(stdout=json.dumps(SUCCESS), exit=0)
    outcome = _adapter(host, "api_key").execute(_request(host))
    assert outcome.diagnostics == ()
    assert (outcome.usage.estimated_cost_usd, outcome.usage.turns) == (0.0031, 2)
    assert outcome.usage.per_model[0].estimated_cost_usd == 0.0031


@pytest.mark.parametrize("access", ["api_key", "subscription"])
def test_a_timeout_has_no_result_so_usage_is_unmeasured_and_the_signal_order_is_unchanged(host, access):
    host.script(sleep=30)
    outcome = _adapter(host, access).execute(_request(host, timeout=1))
    assert outcome.timed_out is True and outcome.stdout == ""
    assert outcome.diagnostics[0] == "Claude CLI timed out"
    assert not any("billing stop" in line for line in outcome.diagnostics)
    assert outcome.usage.coverage is UsageCoverage.NONE
    assert outcome.usage.input_tokens is None and outcome.usage.estimated_cost_usd is None
    assert outcome.usage.access == access
    # SIGTERM, not SIGINT: the stand-in died of the signal the adapter always sent first.
    assert outcome.returncode == -15


def test_the_key_file_path_the_helper_failure_names_never_leaves_the_invocation(host):
    key = str(host.key_file)
    result = {"type": "result", "subtype": "success", "is_error": True, "api_error_status": 401,
              "terminal_reason": "api_error", "result": "Your apiKeyHelper script is failing",
              "total_cost_usd": 0, "modelUsage": {}, "usage": {"input_tokens": 0, "output_tokens": 0}}
    host.script(stdout=json.dumps({**result, "note": key}),
                stderr=f"apiKeyHelper failed: exited 1: cat: {key}: No such file or directory\n", exit=1)
    outcome = _adapter(host, "api_key").execute(_request(host))
    for text in (outcome.stdout, outcome.stderr, " ".join(outcome.diagnostics)):
        assert key not in text
    assert REDACTED_KEY_FILE in outcome.stderr and REDACTED_KEY_FILE in outcome.stdout
    assert "the API key helper failed" in outcome.diagnostics[1]
    # the CLI reported nothing was consumed: its zeros stay the reported figures
    assert (outcome.usage.input_tokens, outcome.usage.output_tokens) == (0, 0)


# -- persistence ------------------------------------------------------------------

def _persist(tmp_path: Path, outcome, binding) -> dict:
    operator._persist_usage_record(
        tmp_path, run_id="RUN-S4", hop_id="H001", invocation_id="INV-H001", role="worker",
        binding=binding, outcome=outcome)
    return json.loads((tmp_path / "usage.json").read_text())["records"]["H001"]


def test_the_persisted_api_key_record_carries_access_and_the_estimate(host):
    host.script(stdout=json.dumps(BUDGET_STOP), exit=1)
    outcome = _adapter(host, "api_key").execute(_request(host))
    record = _persist(host.tmp_path, outcome, {"adapter": "claude_cli", "model": HAIKU})
    assert record["access"] == "api_key"
    assert (record["input_tokens"], record["output_tokens"], record["cache_creation_tokens"]) == (2, 106, 14429)
    assert "cache_read_tokens" in record and record["cache_read_tokens"] is None
    assert (record["estimated_cost_usd"], record["cost_basis"], record["turns"]) == (0.001857, "list", 1)
    assert record["per_model"][0]["estimated_cost_usd"] == 0.001857
    assert str(host.key_file) not in json.dumps(record)


def test_the_persisted_subscription_record_has_tokens_only(host):
    host.script(stdout=json.dumps(SUCCESS), exit=0)
    outcome = _adapter(host, "subscription").execute(_request(host))
    record = _persist(host.tmp_path, outcome, {"adapter": "claude_cli", "model": HAIKU})
    assert record["access"] == "subscription" and record["input_tokens"] == 6
    assert "estimated_cost_usd" not in json.dumps(record) and "cost_basis" not in json.dumps(record)
