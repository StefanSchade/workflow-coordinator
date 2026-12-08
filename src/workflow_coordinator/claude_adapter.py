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
)
from .adapter import (
    ROUTING_RESULT_ENVELOPE_CONTRACT,
    AgentExecutionOutcome,
    AgentExecutionRequest,
    ExecutionNotStartedError,
)
from .execution_boundary import EXTERNAL_SCRATCH_DESTINATION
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
    UsageRecord,
    admits_result_contract_version,
    coerce_token_count,
    usage_coverage_for,
)
from .persistence import atomic_write_json
from .resource_plan import (
    CLAUDE_CLI,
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

# The names this adapter declares beyond the WFC base (`PATH`, `HOME`, `USER`,
# `LANG`) and its scratch variables, which `resource_plan.compose_environment`
# composes for both adapters: none. The operator adds names through
# WFC_CLAUDE_EXTRA_ENV_NAMES.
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


def _claude_model_usage(model_usage: object) -> tuple[ModelUsage, ...]:
    """Project Claude's ``modelUsage`` (keyed by model id) defensively; an
    entry whose own shape is wrong is skipped, never raised."""

    if not isinstance(model_usage, dict):
        return ()
    entries = []
    for model_id, raw_entry in model_usage.items():
        if not isinstance(model_id, str) or not model_id or not isinstance(raw_entry, dict):
            continue
        entries.append(
            ModelUsage(
                model=model_id,
                input_tokens=coerce_token_count(raw_entry.get("inputTokens")),
                output_tokens=coerce_token_count(raw_entry.get("outputTokens")),
                cache_read_tokens=coerce_token_count(raw_entry.get("cacheReadInputTokens")),
                cache_creation_tokens=coerce_token_count(raw_entry.get("cacheCreationInputTokens")),
                reasoning_output_tokens=coerce_token_count(raw_entry.get("thinkingTokens")),
            )
        )
    return tuple(sorted(entries, key=lambda item: item.model))


def _usage_from_wrapper_stdout(stdout: str) -> UsageRecord:
    """Parse Claude's token usage from the full, un-bounded wrapper stdout.

    Independent of ``_candidate_from_wrapper``'s success criteria: the
    invocation's cost already occurred even when the wrapper reports failure,
    so usage is read whenever the wrapper itself parses as a JSON object,
    never gated on ``type``/``subtype``/``is_error``. A monetary field such
    as ``total_cost_usd``/``costUSD`` is never read here.
    """

    try:
        wrapper = json.loads(stdout)
    except (json.JSONDecodeError, ValueError, RecursionError):
        return NO_USAGE_REPORTED
    if not isinstance(wrapper, dict):
        return NO_USAGE_REPORTED
    usage = wrapper.get("usage")
    input_tokens = output_tokens = cache_read_tokens = cache_creation_tokens = None
    reasoning_output_tokens = None
    if isinstance(usage, dict):
        input_tokens = coerce_token_count(usage.get("input_tokens"))
        output_tokens = coerce_token_count(usage.get("output_tokens"))
        cache_read_tokens = coerce_token_count(usage.get("cache_read_input_tokens"))
        cache_creation_tokens = coerce_token_count(usage.get("cache_creation_input_tokens"))
        details = usage.get("output_tokens_details")
        if isinstance(details, dict):
            reasoning_output_tokens = coerce_token_count(details.get("thinking_tokens"))
    return UsageRecord(
        coverage=usage_coverage_for(input_tokens, output_tokens),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_creation_tokens=cache_creation_tokens,
        reasoning_output_tokens=reasoning_output_tokens,
        # Claude's ``input_tokens`` is reported net of both cache read and
        # cache creation (see the fixture README and the verification
        # record); never includes them the way Codex's does.
        input_includes_cache_read=False,
        per_model=_claude_model_usage(wrapper.get("modelUsage")),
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

    def __post_init__(self) -> None:
        validate_claude_extra_environment_names(self.extra_environment_names)
        validate_adapter_environment_names(CLAUDE_CLI, ENVIRONMENT_NAMES)
        if self.development is not None and not isinstance(self.development, DevelopmentPlan):
            raise ValueError("Claude CLI development must be a resolved DevelopmentPlan")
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
        return (
            self.executable, "-p", "--output-format", "json", "--json-schema", serialized_schema,
            "--model", self.model, "--effort", self.reasoning_effort,
            "--restricted", "--safe-mode", "--strict-mcp-config", "--tools", _TOOLS,
            "--settings", str(settings), "--permission-mode", "acceptEdits",
            "--permission-prompts", "none", "--no-session-persistence", *cap, request.prompt,
        )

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
                environment = dict(compose_environment(
                    adapter=CLAUDE_CLI, mode=grant.mode, launch_environment=os.environ,
                    declared_names=ENVIRONMENT_NAMES, scratch=scratch_for_child_env,
                    extra_names=self.extra_environment_names, development=self.development,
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
        usage = _usage_from_wrapper_stdout(stdout)
        diagnostics = () if child.returncode == 0 and not timed_out else (
            "Claude CLI timed out" if timed_out else f"Claude CLI exited {child.returncode}",
        )
        diagnostics += staging_notes
        return AgentExecutionOutcome(
            candidate, child.returncode, timed_out, _bounded(stdout), _bounded(stderr), diagnostics,
            usage=usage,
        )
