"""Claude Code CLI transport with a restricted noninteractive profile."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import stat
import subprocess
# Kept as this module's attribute: the root selection's platform default is
# `tempfile.gettempdir`, which callers patch through this module.
import tempfile  # noqa: F401
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, ClassVar, Mapping

from .api_access import (
    ACCESS_API_KEY,
    ACCESS_SUBSCRIPTION,
    AUTHENTICATION_PROBE_TIMEOUT_SECONDS,
    AuthenticationCheck,
    api_key_settings,
    evaluate_authentication,
    max_budget_usd_value,
    redact_key_file,
    redact_key_file_path,
)
from .provider_limits import (
    Classification,
    api_billing_sentence,
    classify_claude_wrapper,
    limit_sentence,
)
from .adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    AgentExecutionOutcome,
    AgentExecutionRequest,
    ExecutionNotStartedError,
)
from .execution_boundary import EXTERNAL_SCRATCH_DESTINATION
from .git_read_server import GitReadEndpoint
from .mcp_bridge import BridgeEndpoint
from .mcp_sidecar_common import SidecarEndpoint
from .retrieval_server import RetrievalEndpoint
from .execution_launcher import (
    BUBBLEWRAP,
    WORK_AREA_FALLBACK_ROOT,
    WORK_AREA_SHORT_ROOT,
    BoundaryGrant,
    LaunchPlan,
    StartedSignal,
    close_started_signal_write_end,
    create_work_area,
    direct_grant,
    discard,
    finish,
    open_started_signal,
    prepare,
    provider_started,
    release_work_area,
    work_area_root,
    work_area_token,
)
from .model import (
    ModelUsage,
    NO_USAGE_REPORTED,
    ResultContractKind,
    ServerToolRequests,
    UsageRecord,
    admits_result_contract_version,
    coerce_cost_basis,
    coerce_cost_usd,
    coerce_token_count,
    usage_coverage_for,
)
from .persistence import atomic_write_json
from .resource_plan import (
    CLAUDE_CLI,
    CLAUDE_GIT_READ_PROFILE,
    CLAUDE_LAUNCH_PROFILE,
    DevelopmentPlan,
    ProviderStateDeclaration,
    compose_environment,
    validate_adapter_environment_names,
    validate_claude_extra_environment_names,
)
from .structured_result_schema import structured_result_envelope_schema


class ClaudeCliError(ExecutionNotStartedError, RuntimeError):
    """A local pre-launch Claude setup or launch failure."""


class ClaudeAuthenticationRefused(ClaudeCliError):
    """The pre-dispatch probe found an effective authentication method that
    does not match the phase's access; the provider never started."""


_TOOLS = "Read,Glob,Grep,Edit,Write,Bash,WebFetch,WebSearch"

# The Git read capability's MCP configuration file in the provider channel
# (FTR-WFC-GIT-READ-MCP-SIDECAR S3), written only for an invocation that
# holds a Git read endpoint.
GIT_READ_MCP_CONFIG = "git-read-mcp.json"
# The shared MCP configuration file of an invocation with the retrieval
# capability (CX4 of FTR-WFC-CONTEXT-SCULPTING, CS-MD-10): one entry per
# active WFC server. A Git-only invocation keeps `GIT_READ_MCP_CONFIG`.
WFC_MCP_CONFIG = "wfc-mcp.json"

# The names this adapter declares beyond the WFC base (`PATH`, `HOME`, `USER`,
# `LANG`) and its scratch variables, which `resource_plan.compose_environment`
# composes for both adapters: none. The operator adds names through
# WFC_CLAUDE_EXTRA_ENV_NAMES. Copied names only: the adapter's fixed
# assignments are `resource_plan.CLAUDE_LAUNCH_PROFILE` (every invocation) and
# `resource_plan.CLAUDE_GIT_READ_PROFILE` (with any WFC MCP endpoint: Git read,
# retrieval or both).
ENVIRONMENT_NAMES: tuple[str, ...] = ()


def launch_extra_environment_names(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The comma-separated ``WFC_CLAUDE_EXTRA_ENV_NAMES`` of ``environ``
    (default: this process's); read once at construction, and by the
    dispatch frame's pre-dispatch name check."""
    value = (os.environ if environ is None else environ).get("WFC_CLAUDE_EXTRA_ENV_NAMES", "")
    return tuple(name.strip() for name in value.split(",")) if value else ()

# Claude Code derives its own per-session IPC directory from TMPDIR (keyed by
# uid, the launch cwd with "/" replaced by "-", and a session UUID) and binds
# AF_UNIX sockets inside it for the Bash tool's sandbox bridge. AF_UNIX socket
# paths are capped at 108 bytes (`sockaddr_un.sun_path`); WFC's own ambient
# TMPDIR is a long, human-readable, Attempt-scoped scratch/state directory
# name, and inheriting it reliably pushes that derived path past the kernel
# limit, failing the sandbox bridge even for trivial commands. Give the
# subprocess a short, invocation-scoped TMPDIR instead of inheriting it.
_SHORT_TMP_ROOT = WORK_AREA_SHORT_ROOT

# Unprivileged, WFC-owned fallback used only when the ambient TMPDIR/TMP/TEMP
# (or, failing those, the platform tempfile default) resolves to
# _SHORT_TMP_ROOT itself -- e.g. the stock Ubuntu/WSL default with none of
# those set, or an operator explicitly setting TMPDIR=/tmp -- which would
# otherwise make the short symlink and its own real target the same path.
# Historically mirrored create_attempt_scratch()'s own unprivileged
# `~/wfc-scratch` default (the now-retired `scripts/wfc_op.py` Harness).
_WFC_FALLBACK_SCRATCH_ROOT = WORK_AREA_FALLBACK_ROOT


def _external_scratch_root() -> Path:
    """The work-area root (`execution_launcher.work_area_root`): the
    large-capacity, Attempt-isolated scratch WFC's own launch exports via
    TMPDIR/TMP/TEMP (FD-08), else the platform default; never a path that
    resolves to _SHORT_TMP_ROOT, for which _WFC_FALLBACK_SCRATCH_ROOT is used.
    Both are read here at call time."""
    return work_area_root(short_root=_SHORT_TMP_ROOT, fallback=_WFC_FALLBACK_SCRATCH_ROOT)


def _supersede_or_reject_leftover(path: Path, description: str) -> None:
    """Deterministically clear a leftover at a WFC-derived, invocation-scoped
    path (e.g. after an unclean prior shutdown of the same invocation),
    without ever touching a path this process does not itself own."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if info.st_uid != os.geteuid():
        raise ClaudeCliError(f"{description} already exists and is not owned by the current user: {path}")
    if stat.S_ISDIR(info.st_mode):
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _remove_scratch_path(path: Path) -> None:
    """Best-effort removal of either the short TMPDIR symlink or the real
    scratch directory it points at. Never raises, so a failure removing one
    cleanup target can never suppress the other cleanup step or mask an
    in-flight exception from the caller's try block."""
    try:
        if path.is_symlink():
            path.unlink(missing_ok=True)
        else:
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _bounded(value: str, limit: int = 16_384) -> str:
    return value[-limit:]


# The figures summed over ``modelUsage`` and read from ``usage``, by the name
# a ``UsageRecord`` gives them: (name, ``modelUsage`` key, path inside ``usage``).
_HEADLINE_FIGURES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("input_tokens", "inputTokens", ("input_tokens",)),
    ("output_tokens", "outputTokens", ("output_tokens",)),
    ("cache_read_tokens", "cacheReadInputTokens", ("cache_read_input_tokens",)),
    ("cache_creation_tokens", "cacheCreationInputTokens", ("cache_creation_input_tokens",)),
    ("reasoning_output_tokens", "thinkingTokens", ("output_tokens_details", "thinking_tokens")),
    ("cache_creation_5m_tokens", "cacheCreationEphemeral5mInputTokens",
     ("cache_creation", "ephemeral_5m_input_tokens")),
    ("cache_creation_1h_tokens", "cacheCreationEphemeral1hInputTokens",
     ("cache_creation", "ephemeral_1h_input_tokens")),
    ("web_search", "webSearchRequests", ("server_tool_use", "web_search_requests")),
    ("web_fetch", "webFetchRequests", ("server_tool_use", "web_fetch_requests")),
)
# The token figures whose presence shows that ``usage`` carries real counts.
_USAGE_TOKEN_FIGURES = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")


def _server_tool_requests(figures: Mapping[str, int | None]) -> ServerToolRequests | None:
    web_search, web_fetch = figures.get("web_search"), figures.get("web_fetch")
    return None if web_search is None and web_fetch is None else ServerToolRequests(web_search, web_fetch)


def _nested(mapping: object, path: tuple[str, ...]) -> object:
    for key in path:
        if not isinstance(mapping, dict):
            return None
        mapping = mapping.get(key)
    return mapping


def _claude_model_usage(model_usage: object, *, estimate: bool = False) -> tuple[ModelUsage, ...]:
    """Project Claude's ``modelUsage`` (keyed by model id) defensively; an
    entry whose own shape is wrong is skipped, never raised. ``estimate``
    (an ``api_key`` invocation) also carries the CLI's own ``costUSD`` and
    ``costBasis``."""

    if not isinstance(model_usage, dict):
        return ()
    entries = []
    for model_id, raw_entry in model_usage.items():
        if not isinstance(model_id, str) or not model_id or not isinstance(raw_entry, dict):
            continue
        figures = {name: coerce_token_count(raw_entry.get(key)) for name, key, _ in _HEADLINE_FIGURES}
        entries.append(
            ModelUsage(
                model=model_id,
                input_tokens=figures["input_tokens"],
                output_tokens=figures["output_tokens"],
                cache_read_tokens=figures["cache_read_tokens"],
                cache_creation_tokens=figures["cache_creation_tokens"],
                reasoning_output_tokens=figures["reasoning_output_tokens"],
                cache_creation_5m_tokens=figures["cache_creation_5m_tokens"],
                cache_creation_1h_tokens=figures["cache_creation_1h_tokens"],
                server_tool_requests=_server_tool_requests(figures),
                estimated_cost_usd=coerce_cost_usd(raw_entry.get("costUSD")) if estimate else None,
                cost_basis=coerce_cost_basis(raw_entry.get("costBasis")) if estimate else None,
            )
        )
    return tuple(sorted(entries, key=lambda item: item.model))


def _model_figures(entry: ModelUsage) -> dict[str, int | None]:
    figures: dict[str, int | None] = {
        name: getattr(entry, name) for name, _, _ in _HEADLINE_FIGURES if hasattr(entry, name)
    }
    requests = entry.server_tool_requests
    figures["web_search"] = None if requests is None else requests.web_search
    figures["web_fetch"] = None if requests is None else requests.web_fetch
    return figures


def _headline_figures(usage: object, models: tuple[ModelUsage, ...]) -> dict[str, int | None]:
    """The invocation's figures: the sum over ``modelUsage`` when it is
    present (it also counts internal calls ``usage`` omits, and on a budget
    stop it is the only one that carries the real counts), else ``usage``.

    A figure is summed only when every model entry reports it. Otherwise it
    comes from ``usage`` -- except when ``usage`` carries no positive token
    count at all while ``modelUsage`` has entries (the budget-stop shape): its
    zeros are then "empty", not measured, and the figure stays unknown rather
    than becoming a complete zero."""

    from_usage = {
        name: coerce_token_count(_nested(usage, path)) for name, _, path in _HEADLINE_FIGURES
    }
    if not models:
        return from_usage
    usage_is_empty = not any(from_usage[name] for name in _USAGE_TOKEN_FIGURES)
    from_models = [_model_figures(entry) for entry in models]
    figures: dict[str, int | None] = {}
    for name, _, _ in _HEADLINE_FIGURES:
        values = [item[name] for item in from_models]
        if all(value is not None for value in values):
            figures[name] = sum(values)
        else:
            figures[name] = None if usage_is_empty else from_usage[name]
    return figures


def _estimate_from_wrapper(wrapper: dict, models: tuple[ModelUsage, ...]) -> tuple[float | None, str | None]:
    """The CLI's own ``total_cost_usd`` and the one ``costBasis`` its model
    entries share (``None`` when they differ or none is given); never a sum
    or a price computed here."""

    bases = {entry.cost_basis for entry in models if entry.cost_basis is not None}
    return coerce_cost_usd(wrapper.get("total_cost_usd")), bases.pop() if len(bases) == 1 else None


def _wrapper_object(stdout: str) -> dict | None:
    """The wrapper when stdout parses as one JSON object, else ``None``."""

    try:
        wrapper = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    return wrapper if isinstance(wrapper, dict) else None


def _usage_from_wrapper_stdout(stdout: str, access: str | None = None) -> UsageRecord:
    """Parse Claude's token usage from the full, un-bounded wrapper stdout.

    Independent of ``_candidate_from_wrapper``'s success criteria: the
    invocation's cost already occurred even when the wrapper reports failure
    (an error result, a budget stop), so usage is read whenever the wrapper
    itself parses as a JSON object, never gated on ``type``/``subtype``/
    ``is_error``. The headline figures are the sums over ``modelUsage`` when
    it is present (`_headline_figures`). ``access`` is stamped on the record;
    for ``api_key`` it also carries the CLI's own estimate (``total_cost_usd``,
    per-model ``costUSD`` and ``costBasis``), never for any other access.
    """

    unreported = NO_USAGE_REPORTED if access is None else replace(NO_USAGE_REPORTED, access=access)
    try:
        wrapper = json.loads(stdout)
    except (json.JSONDecodeError, ValueError, RecursionError):
        return unreported
    if not isinstance(wrapper, dict):
        return unreported
    estimate = access == ACCESS_API_KEY
    models = _claude_model_usage(wrapper.get("modelUsage"), estimate=estimate)
    figures = _headline_figures(wrapper.get("usage"), models)
    cost, basis = _estimate_from_wrapper(wrapper, models) if estimate else (None, None)
    return UsageRecord(
        coverage=usage_coverage_for(figures["input_tokens"], figures["output_tokens"]),
        input_tokens=figures["input_tokens"],
        output_tokens=figures["output_tokens"],
        cache_read_tokens=figures["cache_read_tokens"],
        cache_creation_tokens=figures["cache_creation_tokens"],
        reasoning_output_tokens=figures["reasoning_output_tokens"],
        # Claude's ``input_tokens`` is reported net of both cache read and
        # cache creation (see the fixture README and the verification
        # record); never includes them the way Codex's does.
        input_includes_cache_read=False,
        per_model=models,
        access=access,
        server_tool_requests=_server_tool_requests(figures),
        cache_creation_5m_tokens=figures["cache_creation_5m_tokens"],
        cache_creation_1h_tokens=figures["cache_creation_1h_tokens"],
        turns=coerce_token_count(wrapper.get("num_turns")),
        estimated_cost_usd=cost,
        cost_basis=basis,
    )


@dataclass(frozen=True)
class ClaudeCliAdapter:
    """Concrete Claude Code implementation of the unchanged execution port."""

    # No provider-state declaration (`resource_plan.ProviderStateDeclaration`,
    # slice S4): Claude needs no Coordinator-created provider home.
    PROVIDER_STATE: ClassVar[ProviderStateDeclaration | None] = None

    result_directory: Path
    model: str
    reasoning_effort: str
    executable: str = "claude"
    extra_environment_names: tuple[str, ...] = field(default_factory=launch_extra_environment_names)
    # None (the default) means today's unisolated behaviour: this adapter
    # does not and cannot choose the boundary; it reads grant.mode alone,
    # through the launcher seam, and refuses by name on an unrecognised one.
    boundary: BoundaryGrant | None = None
    # The invocation's resolved consumer declaration (S6 of FTR-WFC-
    # CONTROLLED-DEVELOPMENT-EXECUTION), set by the Coordinator's dispatch
    # frame: its consumer variables join the composed environment and its
    # read-only resources join the generated settings' allowRead in both
    # modes (S7 for direct). None (the default) leaves the launch exactly as
    # before S6.
    development: DevelopmentPlan | None = None
    # S2 and S3 of FTR-WFC-ANTHROPIC-API-ADAPTER. ``access`` is the phase's
    # billing path; ``api_key`` adds the operator's key file (admitted by the
    # dispatch frame from its metadata, never read here), the helper and the
    # credential denial to the settings and ``--max-budget-usd`` to the argv.
    # Under ``bubblewrap`` the grant must bind that key file, read-only at
    # its own path, as its one credential (S3). The defaults leave the
    # launch exactly as before S2.
    access: str = ACCESS_SUBSCRIPTION
    max_budget_usd: str | None = None
    api_key_file: Path | None = None
    # D5(a): run the CLI's own ``auth status --json`` for this launch, through
    # the provider's own launch plan (under ``bubblewrap`` its view), before
    # the provider starts and refuse a method that does not match ``access``
    # (always on for ``api_key``; the dispatch frame turns it on for every
    # Claude Hop). The observer receives each check, to record it per Hop.
    check_authentication: bool = False
    authentication_observer: Callable[[AgentExecutionRequest, AuthenticationCheck], None] | None = field(
        default=None, compare=False)
    # FTR-WFC-GIT-READ-MCP-SIDECAR S3: the invocation's Git read endpoint,
    # set by the dispatch frame only for a phase where the capability is
    # active (a declared phase under bubblewrap). It is the one switch for
    # every launch change of the capability, so no invocation gets the MCP
    # registration without the launch-profile variant or the other way
    # round: the MCP configuration file and `--mcp-config`, the tools in
    # `--allowedTools` and in the settings' allow list, and the MD-10 (a)
    # variant -- `--safe-mode` omitted (it disables every `--mcp-config`
    # server, observed in OP-1), `--disable-slash-commands` and the
    # environment `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1` and
    # `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` added. None (the default) launches
    # the qualified profile, `--safe-mode` included, byte for byte as before.
    git_read: GitReadEndpoint | None = None
    # CX4 of FTR-WFC-CONTEXT-SCULPTING: the invocation's retrieval endpoint,
    # set by the dispatch frame only for a phase whose effective view has a
    # retrievable root (CS-MD-10). Any WFC endpoint selects the one MD-10 (a)
    # variant; with this one the MCP file is the shared `WFC_MCP_CONFIG` with
    # one entry per active server, and `--allowedTools` and the settings'
    # allow list carry the union of their tools. None (the default) leaves
    # every launch -- the Git-only one included -- byte for byte as before.
    retrieval: RetrievalEndpoint | None = None
    # GM-S4b of FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION: the
    # invocation's *delivered* external MCP services, set by the dispatch
    # frame from the probe's outcome only -- one endpoint per service the
    # probe found available, in declaration order, after the two WFC
    # endpoints. Each is one more entry of the shared MCP configuration file
    # and its tools join `--allowedTools` and the settings' allow list; any
    # WFC endpoint selects the one MD-10 (a) variant, so a bridged service
    # introduces no new one. Empty (the default) leaves every launch -- the
    # Git-only and the retrieval one included -- byte for byte as before.
    mcp_services: tuple[BridgeEndpoint, ...] = ()

    def __post_init__(self) -> None:
        validate_claude_extra_environment_names(self.extra_environment_names)
        validate_adapter_environment_names(CLAUDE_CLI, ENVIRONMENT_NAMES)
        if self.development is not None and not isinstance(self.development, DevelopmentPlan):
            raise ValueError("Claude CLI development must be a resolved DevelopmentPlan")
        for name, endpoint, kind in (("git_read", self.git_read, GitReadEndpoint),
                                     ("retrieval", self.retrieval, RetrievalEndpoint)):
            if endpoint is not None and not isinstance(endpoint, kind):
                raise ValueError(f"Claude CLI {name} must be a {kind.__name__}")
        if not isinstance(self.mcp_services, tuple) or not all(
                isinstance(endpoint, BridgeEndpoint) for endpoint in self.mcp_services):
            raise ValueError("Claude CLI mcp_services must be a tuple of BridgeEndpoint")
        servers = [endpoint.server for endpoint in self.mcp_services]
        if len(set(servers)) != len(servers):
            raise ValueError("Claude CLI mcp_services must name each service once")
        for name, value in (("model", self.model), ("reasoning_effort", self.reasoning_effort)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Claude CLI {name} must be explicit and non-empty")
            if value.splitlines() != [value] or "\0" in value:
                raise ValueError(f"Claude CLI {name} must be a single-line value")
        if self.access == ACCESS_API_KEY:
            max_budget_usd_value(self.max_budget_usd, context="Claude CLI max_budget_usd")
        elif self.access != ACCESS_SUBSCRIPTION:
            raise ValueError(f"Claude CLI access must be subscription or api_key, got: {self.access!r}")
        elif self.max_budget_usd is not None or self.api_key_file is not None:
            raise ValueError("Claude CLI max_budget_usd and api_key_file belong to access api_key only")

    def argv(
        self, request: AgentExecutionRequest, serialized_schema: str, settings: Path
    ) -> tuple[str, ...]:
        # The cap goes to the CLI as the exact decimal text pinned in the
        # envelope. Assumption, needs live qualification (L2): how the CLI
        # stops on reaching it (documented as an estimate-based stop).
        cap = ("--max-budget-usd", str(self.max_budget_usd)) if self.access == ACCESS_API_KEY else ()
        # Without a WFC endpoint: the qualified profile. With one: the
        # MD-10 (a) variant and the MCP registration, both options in the
        # `=` form, because they are variadic and would otherwise take the
        # positional prompt (observed for `--tools`, OP-1). A Git-only
        # invocation registers today's file; any invocation with the
        # retrieval endpoint the shared one (CS-MD-10).
        if not self.endpoints:
            profile: tuple[str, ...] = ("--safe-mode",)
            registration: tuple[str, ...] = ()
        else:
            profile = ("--disable-slash-commands",)
            registration = (
                f"--mcp-config={self.result_directory / self.mcp_configuration_name()}",
                "--allowedTools=" + ",".join(self.mcp_tool_names()),
            )
        return (
            self.executable, "-p", "--output-format", "json", "--json-schema", serialized_schema,
            "--model", self.model, "--effort", self.reasoning_effort,
            "--restricted", *profile, "--strict-mcp-config", *registration, "--tools", _TOOLS,
            "--settings", str(settings), "--permission-mode", "acceptEdits",
            "--permission-prompts", "none", "--no-session-persistence", *cap, request.prompt,
        )

    @property
    def endpoints(self) -> tuple[SidecarEndpoint, ...]:
        """The MCP endpoints this invocation holds, Git read first, then
        retrieval, then every delivered bridged service in declaration order:
        the sequence every registration is written for, once (GM-S1). Empty
        without one, and then the launch is the qualified profile."""
        return (
            *(endpoint for endpoint in (self.git_read, self.retrieval) if endpoint is not None),
            *self.mcp_services,
        )

    @staticmethod
    def _mcp_server(endpoint: SidecarEndpoint) -> dict[str, object]:
        """One MCP configuration entry: the relay as a stdio server with the
        provider's per-call timeout in milliseconds (Git read's lies above
        the sidecar's own 15 s, retrieval's above its 30 s compute bound)."""
        return {
            "type": "stdio", "command": endpoint.command, "args": list(endpoint.args),
            "timeout": endpoint.timeout_seconds * 1000,
        }

    def git_read_mcp_configuration(self) -> dict[str, object]:
        """The MCP configuration file of an invocation with a Git read
        endpoint: one stdio server -- the relay -- with the provider's
        per-call timeout in milliseconds above the sidecar's own 15 s."""
        if self.git_read is None:
            raise ValueError("Claude CLI holds no Git read endpoint")
        return {"mcpServers": {self.git_read.server: self._mcp_server(self.git_read)}}

    def mcp_configuration_name(self) -> str:
        """The MCP configuration file of an invocation with an endpoint:
        today's `GIT_READ_MCP_CONFIG` for Git read alone, the shared
        `WFC_MCP_CONFIG` whenever the retrieval endpoint or a bridged service
        is held."""
        return GIT_READ_MCP_CONFIG if self.retrieval is None and not self.mcp_services else WFC_MCP_CONFIG

    def mcp_tool_names(self) -> tuple[str, ...]:
        """The union of the active WFC servers' provider-side tool names,
        Git read first: `--allowedTools` and the settings' allow list."""
        return tuple(name for endpoint in self.endpoints for name in endpoint.tool_names())

    def mcp_configuration(self) -> dict[str, object]:
        """The MCP configuration file's content: `git_read_mcp_configuration`
        for Git read alone, byte for byte; otherwise one stdio server -- the
        relay -- per active server, Git read first, each with its provider
        per-call timeout in milliseconds (the retrieval server's 40 s lies
        above its 30 s compute bound per request; a bridged service's lies
        above its own declared per-call time)."""
        if self.retrieval is None and not self.mcp_services:
            return self.git_read_mcp_configuration()
        return {"mcpServers": {endpoint.server: self._mcp_server(endpoint) for endpoint in self.endpoints}}

    def authentication_argv(self, settings: Path) -> tuple[str, ...]:
        """The pre-dispatch probe: the same executable, restricted to the same
        generated settings, which must precede the ``auth`` subcommand (P0).
        Makes no request (P0). Assumption, needs live qualification (L2):
        that ``auth status`` honours a settings *file* path as it was
        observed to honour the same settings inline."""
        return (self.executable, "--restricted", "--settings", str(settings), "auth", "status", "--json")

    @staticmethod
    def _launch_plan(
        grant: BoundaryGrant, argv: tuple[str, ...], cwd: Path, environment: Mapping[str, str],
        started_signal: StartedSignal | None,
    ) -> LaunchPlan:
        """The one launch-plan construction of the provider call and of the
        pre-dispatch probe: the same grant (under ``bubblewrap`` the same
        view), working directory and composed environment; only the command
        and the started-signal pipe differ."""
        return LaunchPlan(grant, argv, cwd, environment,
                          status_fd=None if started_signal is None else started_signal.write_fd)

    def _authentication_check(
        self, grant: BoundaryGrant, settings: Path, cwd: Path, environment: Mapping[str, str],
    ) -> AuthenticationCheck:
        """Run and judge the probe through the provider's own launch plan, so
        it observes what the provider will see: under ``bubblewrap`` inside
        the same view, with its own started-signal pipe (S3). Nothing it
        writes into a staged view is carried back. The CLI's output is
        judged here and never kept. Assumption, needs live qualification
        (L2): that the real CLI's status command runs inside the view and
        reports there the method its ``-p`` launch would use."""
        started_signal = open_started_signal() if grant.mode == BUBBLEWRAP else None
        prepared = None
        try:
            try:
                prepared = prepare(self._launch_plan(
                    grant, self.authentication_argv(settings), cwd, environment, started_signal))
                child = subprocess.Popen(
                    prepared.argv, cwd=prepared.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True, start_new_session=True, env=prepared.environment,
                    pass_fds=() if started_signal is None else (started_signal.write_fd,),
                )
            except OSError:
                return AuthenticationCheck(self.access, None, None, "refused",
                                           "the status command could not start")
            finally:
                if started_signal is not None:
                    close_started_signal_write_end(started_signal)
            timed_out = False
            try:
                stdout, _ = child.communicate(timeout=AUTHENTICATION_PROBE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                timed_out = True
                with contextlib.suppress(OSError):
                    os.killpg(child.pid, signal.SIGKILL)
                stdout, _ = child.communicate()
            if (started_signal is not None and not timed_out and child.returncode != 0
                    and not provider_started(started_signal)):
                # bwrap's own setup failed: the status command never ran.
                return AuthenticationCheck(self.access, None, None, "refused",
                                           "the status command could not start inside the bubblewrap view")
            return evaluate_authentication(
                self.access, stdout=stdout or "", returncode=child.returncode, timed_out=timed_out)
        finally:
            if started_signal is not None:
                with contextlib.suppress(OSError):
                    os.close(started_signal.read_fd)
            discard(prepared)

    @staticmethod
    def _settings(
        request: AgentExecutionRequest, scratch: str, resources: tuple[str, ...] = (),
    ) -> dict[str, object]:
        """``scratch`` is the path the child itself will see: the real host
        directory when unisolated, or the fixed in-view destination
        (``/tmp/s``) when the boundary is in force (<<provider>>).
        ``resources`` are the invocation's read-only development resources
        (S6, S7), in either mode at their own host paths (under bubblewrap
        the view binds them there); they are allowed for reading only, after
        the scratch, which re-allows a resource under the home directory
        inside ``denyRead`` (<<target-composition>>). Nothing else changes:
        writes stay the scratch alone, and the tool policy is the same.
        Empty, the settings are exactly as before S6."""
        return {
            "sandbox": {
                "enabled": True,
                "failIfUnavailable": True,
                "allowUnsandboxedCommands": False,
                "filesystem": {
                    "denyRead": ["~/"],
                    "allowRead": [str(request.repository.resolve()), scratch, *resources],
                    "allowWrite": [scratch],
                },
                # Claude 2.1.322 merges WebFetch(domain:*) below into the Bash
                # proxy allowlist. This requests broad networking, including
                # potential intranet access, not public-only containment.
                "network": {"allowedDomains": []},
            },
            "permissions": {
                # Restricted mode confines file tools to the working directory.
                "allow": ["Edit", "Write", "WebFetch(domain:*)", "WebSearch", "Bash(curl:*)"],
                "deny": [],
                "blockReadsOutsideWorkingDirectories": True,
            },
        }

    @staticmethod
    def _invocation_token(request: AgentExecutionRequest) -> str:
        invocation = request.invocation
        return work_area_token(invocation.run_id, invocation.hop_id, invocation.invocation_id)

    @classmethod
    def _short_subprocess_tmp_dir(cls, request: AgentExecutionRequest) -> Path:
        """A short, deterministic per-invocation TMPDIR symlink path; see
        `_SHORT_TMP_ROOT`. Its real target is `_external_scratch_dir()`."""
        return _SHORT_TMP_ROOT / f"wfc-claude-{cls._invocation_token(request)}"

    @classmethod
    def _external_scratch_dir(cls, request: AgentExecutionRequest) -> Path:
        """The invocation's work area as this adapter provisions it when the
        Coordinator provided none; the Coordinator's dispatch frame creates
        it at this same path. See `_external_scratch_root()`."""
        return _external_scratch_root() / f"wfc-claude-{cls._invocation_token(request)}"

    @staticmethod
    def _candidate_from_wrapper(stdout: str) -> str | None:
        """Return only Claude's successful structured-output member, verbatim."""
        try:
            wrapper = json.loads(stdout)
        except json.JSONDecodeError:
            return None
        if not isinstance(wrapper, dict):
            return None
        if wrapper.get("type") != "result" or wrapper.get("subtype") != "success":
            return None
        if wrapper.get("is_error") is not False:
            return None
        structured_output = wrapper.get("structured_output")
        if not isinstance(structured_output, dict):
            return None
        return json.dumps(structured_output)

    def execute(self, request: AgentExecutionRequest) -> AgentExecutionOutcome:
        if request.result_contract != ROUTING_RESULT_ENVELOPE_CONTRACT:
            raise ClaudeCliError(f"unsupported result contract: {request.result_contract}")
        if request.result_contract_kind not in set(ResultContractKind):
            raise ClaudeCliError(f"unsupported result contract kind: {request.result_contract_kind}")
        if request.timeout_seconds <= 0:
            raise ClaudeCliError("timeout must be positive")
        if not admits_result_contract_version(request.result_contract_kind, request.contract_version):
            raise ClaudeCliError("unsupported result contract version")
        if not request.permitted_routes:
            raise ClaudeCliError(
                "current phase has no permitted routes; refusing to dispatch an unroutable invocation"
            )
        if self.access == ACCESS_API_KEY:
            if self.api_key_file is None:
                raise ClaudeCliError(
                    "access api_key needs the key file admitted from WFC_ANTHROPIC_API_KEY_FILE")
            if self.boundary is not None and self.boundary.mode != "direct" and tuple(
                    Path(path) for path in self.boundary.readable_host_paths) != (Path(self.api_key_file),):
                # S3: the key file replaces the subscription credential as the
                # view's one read-only credential bind; anything else is refused
                # before a file is written or a process started.
                raise ClaudeCliError(
                    "access api_key under bubblewrap binds the admitted key file as the invocation's only "
                    "credential; the grant binds another credential or a second one")
        tmp_dir = self._short_subprocess_tmp_dir(request)
        # The Coordinator's dispatch frame creates and removes the work area
        # and hands it over on the grant; only an adapter used outside that
        # frame provisions (and then removes) its own, through the same
        # mechanism.
        provided = None if self.boundary is None else self.boundary.external_scratch
        own_area = None
        if provided is None:
            real_dir = self._external_scratch_dir(request)
            _supersede_or_reject_leftover(real_dir, "external scratch target")
        else:
            real_dir = provided
        _supersede_or_reject_leftover(tmp_dir, "short TMPDIR symlink")
        started_signal = None
        prepared = None
        staging_notes: tuple[str, ...] = ()
        written_settings: dict[str, object] | None = None
        try:
            try:
                if provided is None:
                    own_area = create_work_area(real_dir.parent, real_dir.name)
                    real_dir = own_area.path
                tmp_dir.symlink_to(real_dir, target_is_directory=True)
                schema = self.result_directory / "structured-result.schema.json"
                settings = self.result_directory / "claude-closed-settings.json"
                schema_object = structured_result_envelope_schema(
                    request.invocation, request.contract_version, request.result_contract_kind,
                    permitted_routes=request.permitted_routes,
                    finding_authority=request.finding_authority,
                )
                if self.boundary is not None and self.boundary.mode != "direct":
                    # Inside the view the real scratch directory is bound at
                    # the fixed short destination; settings and the child's
                    # TMPDIR both name that in-view path (<<provider>>).
                    scratch_for_settings = scratch_for_child_env = str(EXTERNAL_SCRATCH_DESTINATION)
                    grant = replace(self.boundary, external_scratch=real_dir)
                else:
                    # Unisolated: byte-identical to today. Settings name the
                    # real host scratch directory; the child's own TMPDIR
                    # stays the short symlink for the AF_UNIX path-length
                    # reason documented on _SHORT_TMP_ROOT above.
                    scratch_for_settings = str(real_dir)
                    scratch_for_child_env = str(tmp_dir)
                    grant = self.boundary if self.boundary is not None else direct_grant(request.repository.resolve())
                started_signal = open_started_signal() if grant.mode == BUBBLEWRAP else None
                # The declared read-only resources are allowed for reading in
                # Claude's own sandbox in both modes: under bubblewrap the
                # view binds them as well; under direct the sandbox is the
                # only layer, and without this its `~/` read denial hides a
                # resource under the home directory (S7, <<target-composition>>).
                readable = (
                    tuple(str(path) for path in self.development.readable_paths)
                    if self.development is not None else ())
                atomic_write_json(schema, schema_object)
                generated = self._settings(request, scratch_for_settings, readable)
                if self.endpoints:
                    # The shape that worked in OP-1c: the tools both on the
                    # command line and in the settings' allow list. No
                    # allowRead entry for the channel: Claude's command
                    # sandbox does not confine the stdio server (OP-1d).
                    generated["permissions"]["allow"].extend(self.mcp_tool_names())
                    atomic_write_json(self.result_directory / self.mcp_configuration_name(),
                                      self.mcp_configuration())
                if self.access == ACCESS_API_KEY:
                    # The helper reads the key file in the CLI's own process
                    # (L1: outside the sandbox that confines agent commands,
                    # under direct); the path joins the read denials. Under
                    # bubblewrap the view binds the file read-only at the same
                    # path, so the settings are those of direct. Assumption,
                    # needs live qualification (L2): that the helper runs and
                    # reads the file inside the view.
                    generated = api_key_settings(generated, self.api_key_file)
                atomic_write_json(settings, generated)
                written_settings = generated
                # The always-on assignment follows the MD-10 (a) variant's
                # two, so that variant's names keep their place; any WFC
                # endpoint selects the variant (CS-MD-10).
                environment = dict(compose_environment(
                    adapter=CLAUDE_CLI, mode=grant.mode, launch_environment=os.environ,
                    declared_names=ENVIRONMENT_NAMES, scratch=scratch_for_child_env,
                    extra_names=self.extra_environment_names, development=self.development,
                    profile=(CLAUDE_GIT_READ_PROFILE if self.endpoints else ()) + CLAUDE_LAUNCH_PROFILE,
                ).environment)
                if self.check_authentication or self.access == ACCESS_API_KEY:
                    check = self._authentication_check(
                        grant, settings, request.repository.resolve(), environment)
                    if self.authentication_observer is not None:
                        self.authentication_observer(request, check)
                    if check.outcome == "refused":
                        raise ClaudeAuthenticationRefused(check.refusal())
                plan = self._launch_plan(
                    grant,
                    self.argv(
                        request,
                        json.dumps(schema_object, separators=(",", ":"), sort_keys=True),
                        settings,
                    ),
                    request.repository.resolve(),
                    environment,
                    started_signal,
                )
                prepared = prepare(plan)
                child = subprocess.Popen(
                    prepared.argv,
                    cwd=prepared.cwd,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    start_new_session=True, env=prepared.environment,
                    pass_fds=() if started_signal is None else (started_signal.write_fd,),
                )
            except ClaudeCliError:
                raise
            except (OSError, ValueError) as error:
                raise ClaudeCliError("local pre-acceptance executable launch failure") from error
            finally:
                if started_signal is not None:
                    close_started_signal_write_end(started_signal)
            try:
                stdout, stderr = child.communicate(timeout=request.timeout_seconds)
                timed_out = False
            except subprocess.TimeoutExpired:
                timed_out = True
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    stdout, stderr = child.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    stdout, stderr = child.communicate()
            started = provider_started(started_signal) if started_signal is not None else True
            if not timed_out and child.returncode != 0 and not started:
                # The started-signal pipe never received an `exit-code`
                # document: bwrap's own setup failed before the provider
                # ever ran (not-started), proven by a descriptor the
                # confined process can neither write nor withdraw -- never
                # by guessing from stderr text.
                raise ClaudeCliError("execution boundary failed before the provider started")
        finally:
            if started_signal is not None:
                with contextlib.suppress(OSError):
                    os.close(started_signal.read_fd)
            if written_settings is not None and self.access == ACCESS_API_KEY:
                # The provider has exited (or never started): the retained
                # settings, which the archive copies, keep the helper's shape
                # but no longer name the key file. Should this rewrite fail,
                # the archive's privacy guard refuses the unredacted copy.
                with contextlib.suppress(OSError):
                    atomic_write_json(settings, redact_key_file(written_settings, self.api_key_file))
            # The process has exited (or never started): carry authorized
            # staged files back and drop the staging directory, before the
            # caller observes the repository.
            staging_notes = finish(prepared)
            # tmp_dir is normally a symlink (shutil.rmtree() refuses to
            # operate on one, silently no-oping under ignore_errors=True)
            # but may be a plain directory if symlink creation itself never
            # completed; it is never the work area itself. Removed first and
            # best-effort, so it cannot suppress the work area's removal.
            _remove_scratch_path(tmp_dir)
            if own_area is not None:
                # Fail closed: a work area that cannot be removed safely
                # raises `WorkAreaCleanupError` here rather than being left
                # behind silently.
                release_work_area(own_area)
        stdout = stdout or ""
        stderr = stderr or ""
        candidate = None if timed_out or child.returncode != 0 else self._candidate_from_wrapper(stdout)
        usage = _usage_from_wrapper_stdout(stdout, self.access)
        diagnostics = () if child.returncode == 0 and not timed_out else (
            "Claude CLI timed out" if timed_out else f"Claude CLI exited {child.returncode}",
        )
        # The wrapper is parsed once for the classification, which runs on every access mode
        # (FTR-WFC-PROVIDER-LIMIT-DETECTION L1). Diagnostics only: the class
        # reaches no charge, route or recovery, and `unknown` adds nothing.
        wrapper = None if timed_out else _wrapper_object(stdout)
        classification = classify_claude_wrapper(
            wrapper, timed_out=timed_out, returncode=child.returncode,
            max_budget_usd=self.max_budget_usd)
        if self.access == ACCESS_API_KEY:
            billing = self._billing_stop(wrapper, classification)
            diagnostics += () if billing is None else (billing,)
            # The helper's own failure message names the key file on stderr
            # (L1); neither tail may carry the path out of the invocation.
            stdout = redact_key_file_path(stdout, self.api_key_file)
            stderr = redact_key_file_path(stderr, self.api_key_file)
        else:
            sentence = limit_sentence(classification)
            diagnostics += () if sentence is None else (sentence,)
        diagnostics += staging_notes
        return AgentExecutionOutcome(
            candidate, child.returncode, timed_out, _bounded(stdout), _bounded(stderr), diagnostics,
            usage=usage,
        )

    def _billing_stop(self, wrapper: dict | None, classification: Classification) -> str | None:
        """The billing-relevant stop named by the CLI's structured result,
        for the `api_key` path (the sentences of
        `api_access.billing_stop_diagnostic`, byte for byte); diagnostics
        only, the outcome and the recovery are unchanged."""
        if wrapper is None:
            return None
        return api_billing_sentence(classification, wrapper, max_budget_usd=self.max_budget_usd)
