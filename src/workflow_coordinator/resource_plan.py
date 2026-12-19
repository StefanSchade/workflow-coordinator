"""Per-invocation resource plan: the resource vocabulary of
`docs/backlog/FTR-WFC-CONTROLLED-DEVELOPMENT-EXECUTION.adoc` (<<target-classes>>)
and its pure resolver (<<target-sources>>).

Slice S1 describes today's launch and changes none of it.
`resolve_resource_plan` reads only values the launcher and the adapters
already hold -- the `BoundaryGrant` (mode, repository, scope and creation
grants, provider channel, provider executables, authentication path, external
scratch, private ``/tmp`` size), the adapter kind, the invocation's work area
(since S2 created by the Coordinator; `work_area_required` says which
launches reference one) and the environment composition -- and names what
one invocation consists of: the existing categories (system view, repository, scope and
creation grants, private ``/tmp``, provider channel, provider executables)
alongside the record's classes (toolchain, dependency store, work area,
provider state, credential, development environment).

The resolver is pure: it reads no environment variable, touches no file
system and starts no process; same inputs, same plan. Effects stay at the
existing boundaries. Nothing consumes a plan yet: `LaunchPlan.resources`
carries one, defaults to ``None`` and is read by no launch, so the `bwrap`
arguments, provider settings and environments stay exactly today's (pinned by
``tests/unit/test_launch_golden_baseline.py``; AC-1). The record's
declaration sources -- Consumer Config, launch environment, adapter code --
are later slices' additional keyword inputs; none is read here.

Paths are `PurePosixPath` values, absolute and lexically canonical (no ``.``
or ``..`` component, no repeated or trailing separator) in the plan's own
representation; symlinks are not resolved, since that would read the file
system. The plan holds environment *names* taken from the launch environment,
never their values, so it cannot carry a credential value; the operator's
authentication path -- for an ``access: api_key`` Claude phase its key file
(S3 of FTR-WFC-ANTHROPIC-API-ADAPTER) -- is a read-only
`ResourceClass.CREDENTIAL` resource, never a development resource (I-5).

Slice S3 adds the one environment composition both adapters launch with
(<<target-environment>>, D5): `compose_environment` turns the launch
environment it is handed, the adapter's code-declared names, the Claude
operator names of ``WFC_CLAUDE_EXTRA_ENV_NAMES`` and the invocation's scratch
fact into the provider process's exact environment plus a per-name source
record. It also holds the code-owned reserved-name table
(`RESERVED_ENVIRONMENT_NAMES`, `validate_name`), which no consumer input
reaches yet (S6), and the adapter-declaration check
(`validate_adapter_environment_names`).

Slice S4 adds the adapter's provider-state declaration
(`ProviderStateDeclaration`; <<codex>>, D7): adapter code -- never a
consumer, I-1 -- declares that it needs a writable per-invocation
provider-state area, the provider-owned environment variable that names it,
and at most one `CredentialPlacement`, the one constrained shape that shows
the operator's already-granted authentication file read-only inside that
area. `validate_provider_state_declaration` checks a declaration against the
adapter using it; `provider_state_required` says which launches create the
area (``bubblewrap`` only); `compose_environment` assigns the variable;
`resolve_resource_plan` describes the area (`ResourceClass.PROVIDER_STATE`)
and the placed credential. The Coordinator's dispatch frame creates and
removes the area through the S2 work-area lifecycle, and
`execution_boundary` binds it; neither knows which provider declared it.

Slice S6 adds the consumer's declaration (<<target-sources>>,
<<authority-config>>): `development_environment_from_data` parses the
optional ``development_environment`` key of the Consumer Config and of the
execution envelope strictly into a `DevelopmentEnvironment`, whose
`DevelopmentEnvironment.to_data` is the normalized form the envelope pins
(D2). `resolve_development_environment` turns it, the launch environment and
the executing phase into a `DevelopmentPlan`: the read-only `toolchain` and
`dependency_store` paths named by their ``path_from`` variables, the
resolved ``shared`` values and ``path_prepend`` entries, the ``agent_only``
templates and the store-selection checks of <<target-store-selection>>,
each a named refusal on mismatch. The plan holds no launch value except the
resolved paths and the store-selecting values, which by the check equal the
launch environment's own. `compose_environment` adds its consumer part and
`resolve_resource_plan` describes its resources. The file-system half of
validation (existence, canonical form, the I-2 overlap list) is
`execution_boundary.check_readable_resources`; nothing here is language- or
tool-specific (FR-9).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Mapping

from .execution_boundary import (
    EXTERNAL_SCRATCH_DESTINATION,
    PROVIDER_STATE_DESTINATION,
    BoundaryConfigurationError,
    credential_placement_name,
)
from .execution_launcher import BOUNDARY_MODES, BUBBLEWRAP, DIRECT, BoundaryGrant


class ResourcePlanError(ValueError):
    """Named refusal: the inputs cannot be described as a resource plan."""


# The adapter kinds an `ExecutionBinding` admits (`serialization`).
CLAUDE_CLI = "claude_cli"
CODEX_CLI = "codex_cli"
ADAPTER_KINDS = (CLAUDE_CLI, CODEX_CLI)


class ResourceClass(Enum):
    """One resource category; declaration order is the plan's order.

    The first seven are today's categories, named as they are
    (<<target-classes>>: "the vocabulary only names them"); the rest are the
    record's classes. `DEVELOPMENT_ENVIRONMENT` is carried by
    `ResourcePlan.environment`, never by a `Resource`."""

    SYSTEM_VIEW = "system_view"
    REPOSITORY = "repository"
    SCOPE_GRANT = "scope_grant"
    CREATION_GRANT = "creation_grant"
    PRIVATE_TMP = "private_tmp"
    PROVIDER_CHANNEL = "provider_channel"
    PROVIDER_EXECUTABLE = "provider_executable"
    TOOLCHAIN = "toolchain"
    DEPENDENCY_STORE = "dependency_store"
    WORK_AREA = "work_area"
    PROVIDER_STATE = "provider_state"
    CREDENTIAL = "credential"
    DEVELOPMENT_ENVIRONMENT = "development_environment"


class Access(Enum):
    """What the launch gives the provider process at a resource. Under
    ``direct`` this is what the provider's own sandbox and the operator
    decide; WFC enforces it only under ``bubblewrap`` (<<boundary-modes>>)."""

    READ_ONLY = "read-only"
    WRITABLE = "writable"


class Origin(Enum):
    """Who declares a resource today (the record's "Declared by")."""

    COORDINATOR = "coordinator"
    OPERATOR = "operator"
    ADAPTER = "adapter"
    COMMISSION = "commission"
    # A development resource (S6): named and classed by the Consumer Config,
    # its path supplied by the operator's launch environment.
    CONSUMER = "consumer"


# The record's "Mode" column for its classes and today's fixed access for the
# existing categories; a class absent here (repository, provider channel)
# admits either access.
_CLASS_ACCESS: dict[ResourceClass, Access] = {
    ResourceClass.SYSTEM_VIEW: Access.READ_ONLY,
    ResourceClass.SCOPE_GRANT: Access.WRITABLE,
    ResourceClass.CREATION_GRANT: Access.WRITABLE,
    ResourceClass.PRIVATE_TMP: Access.WRITABLE,
    ResourceClass.PROVIDER_EXECUTABLE: Access.READ_ONLY,
    ResourceClass.TOOLCHAIN: Access.READ_ONLY,
    ResourceClass.DEPENDENCY_STORE: Access.READ_ONLY,
    ResourceClass.WORK_AREA: Access.WRITABLE,
    ResourceClass.PROVIDER_STATE: Access.WRITABLE,
    ResourceClass.CREDENTIAL: Access.READ_ONLY,
}

# Generated by the boundary itself; no host source path.
_GENERATED_CLASSES = frozenset({ResourceClass.SYSTEM_VIEW, ResourceClass.PRIVATE_TMP})

_CLASS_ORDER = {resource_class: index for index, resource_class in enumerate(ResourceClass)}

_ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def canonical_path(value: object, *, what: str) -> PurePosixPath:
    """``value`` as an absolute, lexically canonical `PurePosixPath`, or a
    `ResourcePlanError` naming ``what``. Never consults the file system."""
    if not isinstance(value, (str, PurePosixPath)) and not hasattr(value, "__fspath__"):
        raise ResourcePlanError(f"{what} is not a path: {value!r}")
    text = value if isinstance(value, str) else str(value)
    if not text.startswith("/"):
        raise ResourcePlanError(f"{what} must be an absolute path: {text!r}")
    if "\0" in text or (text != "/" and (text.endswith("/") or "//" in text)):
        raise ResourcePlanError(f"{what} is not a canonical path: {text!r}")
    path = PurePosixPath(text)
    if any(part in (".", "..") for part in text.split("/")) or str(path) != text:
        raise ResourcePlanError(f"{what} is not a canonical path: {text!r}")
    return path


@dataclass(frozen=True)
class Resource:
    """One named resource of an invocation.

    ``path`` is the host path; ``None`` only for a category the boundary
    generates itself (system view, private ``/tmp``). ``destination`` is the
    in-view path when it differs from ``path`` (the external scratch at
    ``/tmp/s``, the private ``/tmp``); ``None`` means path-identity, or no
    view at all under ``direct``."""

    resource_class: ResourceClass
    path: PurePosixPath | None
    access: Access
    origin: Origin
    destination: PurePosixPath | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.resource_class, ResourceClass):
            raise ResourcePlanError(f"unknown resource class: {self.resource_class!r}")
        if self.resource_class is ResourceClass.DEVELOPMENT_ENVIRONMENT:
            raise ResourcePlanError(
                "the development environment is carried by ResourcePlan.environment, not by a Resource")
        if not isinstance(self.access, Access):
            raise ResourcePlanError(f"unknown resource access: {self.access!r}")
        if not isinstance(self.origin, Origin):
            raise ResourcePlanError(f"unknown resource origin: {self.origin!r}")
        required = _CLASS_ACCESS.get(self.resource_class)
        if required is not None and self.access is not required:
            raise ResourcePlanError(
                f"a {self.resource_class.value} resource is {required.value}, never {self.access.value}")
        if self.path is None:
            if self.resource_class not in _GENERATED_CLASSES:
                raise ResourcePlanError(f"a {self.resource_class.value} resource requires a host path")
        else:
            object.__setattr__(self, "path", canonical_path(
                self.path, what=f"{self.resource_class.value} path"))
        if self.destination is not None:
            object.__setattr__(self, "destination", canonical_path(
                self.destination, what=f"{self.resource_class.value} destination"))

    def sort_key(self) -> tuple[int, str, str]:
        """The plan's order: class, then path, then destination."""
        return (_CLASS_ORDER[self.resource_class], "" if self.path is None else str(self.path),
                "" if self.destination is None else str(self.destination))


@dataclass(frozen=True)
class EnvironmentPlan:
    """The development-environment class: how the provider process's
    environment is composed, without any value read from the launch
    environment.

    ``inherits_launch_environment`` describes a launch that passes no
    ``env`` to the process; since S3 (D5) no adapter launches that way.
    Otherwise the environment is ``passed_names`` -- each copied from the launch
    environment when present there, in this order -- followed by
    ``assigned``, WFC-set ``(name, value)`` pairs such as an adapter's
    provider-state variable (S4) and the scratch variables. The two are
    disjoint; an inherited environment lists neither passed names."""

    inherits_launch_environment: bool = False
    passed_names: tuple[str, ...] = ()
    assigned: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.inherits_launch_environment, bool):
            raise ResourcePlanError("inherits_launch_environment must be a boolean")
        if not isinstance(self.passed_names, tuple) or not isinstance(self.assigned, tuple):
            raise ResourcePlanError("environment names and assignments must be tuples")
        assigned_names: list[str] = []
        for pair in self.assigned:
            if (not isinstance(pair, tuple) or len(pair) != 2 or not isinstance(pair[1], str)
                    or "\0" in pair[1]):
                raise ResourcePlanError(f"invalid environment assignment: {pair!r}")
            assigned_names.append(pair[0])
        for name in (*self.passed_names, *assigned_names):
            if not isinstance(name, str) or not _ENVIRONMENT_NAME.fullmatch(name):
                raise ResourcePlanError(f"invalid environment name: {name!r}")
        every = (*self.passed_names, *assigned_names)
        duplicated = sorted({name for name in every if every.count(name) > 1})
        if duplicated:
            raise ResourcePlanError(
                f"environment names are passed or assigned more than once: {', '.join(duplicated)}")
        if self.inherits_launch_environment and self.passed_names:
            raise ResourcePlanError(
                "an inherited launch environment passes every name; listing passed names contradicts it")


@dataclass(frozen=True)
class ResourcePlan:
    """What one invocation consists of, in the record's vocabulary.

    ``resources`` are ordered by class (`ResourceClass` order), then path,
    then destination, independent of input order. ``tmp_size_bytes`` is the
    private ``/tmp`` tmpfs cap under ``bubblewrap``, ``None`` under
    ``direct``."""

    adapter: str
    mode: str
    resources: tuple[Resource, ...]
    environment: EnvironmentPlan
    tmp_size_bytes: int | None = None

    def of_class(self, resource_class: ResourceClass) -> tuple[Resource, ...]:
        """The plan's resources of one class, in plan order."""
        return tuple(item for item in self.resources if item.resource_class is resource_class)


def _relative_scope_paths(repository: PurePosixPath, entries: object, *, what: str) -> list[PurePosixPath]:
    if not isinstance(entries, tuple):
        raise ResourcePlanError(f"{what} must be a tuple")
    paths: list[PurePosixPath] = []
    for entry in entries:
        if not isinstance(entry, str) or not entry or entry.startswith("/"):
            raise ResourcePlanError(f"{what} entry is not a repository-relative path: {entry!r}")
        paths.append(canonical_path(f"{repository}/{entry}", what=f"{what} entry {entry!r}"))
    return paths


def _host_paths(entries: object, *, what: str) -> list[PurePosixPath]:
    if not isinstance(entries, tuple):
        raise ResourcePlanError(f"{what} must be a tuple")
    return [canonical_path(entry, what=what) for entry in entries]


def _overlaps(path: PurePosixPath, other: PurePosixPath) -> bool:
    return path == other or path in other.parents or other in path.parents


def work_area_required(adapter: str, mode: str, *, development: bool = False) -> bool:
    """Whether a launch of ``adapter`` under ``mode`` references a work area.

    Claude names it in its settings and its ``TMPDIR`` in both modes; Codex
    sees it as the ``/tmp/s`` bind, and its ``TMPDIR``, under ``bubblewrap``
    only. Codex under ``direct`` gets none: its temporary variables stay the
    launch environment's own (`compose_environment`) -- unless the
    invocation receives a development declaration (``development``, S6),
    which always comes with a work area (<<target-classes>>)."""
    if adapter not in ADAPTER_KINDS:
        raise ResourcePlanError(f"unknown adapter kind: {adapter!r}")
    if mode not in BOUNDARY_MODES:
        raise ResourcePlanError(f"unrecognised boundary mode: {mode!r}")
    return adapter == CLAUDE_CLI or mode == BUBBLEWRAP or bool(development)


# -- Provider state (S4; <<codex>>, D7) ---------------------------------------


@dataclass(frozen=True)
class CredentialPlacement:
    """The one constrained credential shape an adapter may declare: the
    operator's already-granted authentication file (``readable_host_paths``,
    `ResourceClass.CREDENTIAL`), bound read-only at ``destination`` -- one
    plain file name -- inside the provider-state area. Never a copy, never
    writable, never a development resource, never named in an environment
    (I-5); ``access`` exists only to refuse anything but read-only."""

    destination: str
    access: Access = Access.READ_ONLY

    def __post_init__(self) -> None:
        if self.access is not Access.READ_ONLY:
            raise ResourcePlanError(
                f"a credential placement is read-only, never {getattr(self.access, 'value', self.access)} (I-5)")
        try:
            credential_placement_name(self.destination)
        except BoundaryConfigurationError as error:
            raise ResourcePlanError(str(error)) from None


@dataclass(frozen=True)
class ProviderStateDeclaration:
    """An adapter's code-declared provider-state need (I-1: the adapter is
    the only declaring authority, a consumer never is).

    ``adapter`` is the declaring adapter kind; ``environment_name`` the
    variable that points the provider at the area's view destination -- an
    adapter-declarable name under `validate_adapter_environment_names` (for
    Codex its own ``CODEX_*`` family); ``credential_placements`` at most one
    `CredentialPlacement`."""

    adapter: str
    environment_name: str
    credential_placements: tuple[CredentialPlacement, ...] = ()

    def __post_init__(self) -> None:
        if self.adapter not in ADAPTER_KINDS:
            raise ResourcePlanError(f"unknown adapter kind: {self.adapter!r}")
        validate_adapter_environment_names(self.adapter, (self.environment_name,))
        if not isinstance(self.credential_placements, tuple) or not all(
                isinstance(item, CredentialPlacement) for item in self.credential_placements):
            raise ResourcePlanError("credential placements must be a tuple of CredentialPlacement")
        if len(self.credential_placements) > 1:
            raise ResourcePlanError(
                f"{self.adapter} declares {len(self.credential_placements)} credential placements; "
                "at most one is admitted")

    @property
    def credential_placement(self) -> str | None:
        """The one placement's file name, or ``None``."""
        return self.credential_placements[0].destination if self.credential_placements else None


def validate_provider_state_declaration(
    adapter: str, declaration: object,
) -> ProviderStateDeclaration | None:
    """``declaration`` if ``adapter`` may use it: ``None``, or a
    `ProviderStateDeclaration` that ``adapter`` itself declared. Another
    adapter's declaration is refused by name (I-1)."""
    if adapter not in ADAPTER_KINDS:
        raise ResourcePlanError(f"unknown adapter kind: {adapter!r}")
    if declaration is None:
        return None
    if not isinstance(declaration, ProviderStateDeclaration):
        raise ResourcePlanError(f"not a ProviderStateDeclaration: {declaration!r}")
    if declaration.adapter != adapter:
        raise ResourcePlanError(
            f"the provider-state declaration of {declaration.adapter} cannot be used by {adapter}; "
            "only the declaring adapter's own code declares provider state (I-1)")
    return declaration


def provider_state_required(adapter: str, mode: str, declaration: object) -> bool:
    """Whether a launch of ``adapter`` under ``mode`` gets a provider-state
    area: only when the adapter declares one, and only under ``bubblewrap``,
    whose view otherwise offers no writable provider home. Under ``direct``
    the provider keeps its own home, which isolation there leaves to the
    operator (<<boundary-modes>>)."""
    if mode not in BOUNDARY_MODES:
        raise ResourcePlanError(f"unrecognised boundary mode: {mode!r}")
    return validate_provider_state_declaration(adapter, declaration) is not None and mode == BUBBLEWRAP


def resolve_resource_plan(
    *,
    adapter: str,
    grant: BoundaryGrant,
    environment: EnvironmentPlan,
    work_area: object | None = None,
    coordinator_work_area: object | None = None,
    provider_state: ProviderStateDeclaration | None = None,
    development: DevelopmentPlan | None = None,
) -> ResourcePlan:
    """Describe one invocation's launch as a `ResourcePlan`; pure.

    ``development`` is the invocation's resolved consumer declaration (S6):
    each of its resources becomes a read-only `ResourceClass.TOOLCHAIN` or
    `ResourceClass.DEPENDENCY_STORE` resource of `Origin.CONSUMER` at its own
    path. Under ``bubblewrap`` the grant's ``readable_resource_paths`` must
    be exactly those paths; a grant carrying them without the plan, or a
    direct grant carrying any, is refused.

    ``provider_state`` is the adapter's own declaration (S4). A grant that
    carries a provider-state area or a credential placement without it, a
    placement other than the declared one, another adapter's declaration,
    or a ``bubblewrap`` grant missing the area the declaration requires is
    refused; the area becomes a `ResourceClass.PROVIDER_STATE` resource at
    `execution_boundary.PROVIDER_STATE_DESTINATION`, and the placement a
    second, read-only `ResourceClass.CREDENTIAL` entry of the same
    authentication path at its destination inside the area.

    ``grant`` is the invocation's `BoundaryGrant` as the adapter launches
    it. ``work_area`` is a scratch the adapter provisioned for itself (used
    outside the Coordinator's dispatch frame); ``coordinator_work_area`` is
    the area the Coordinator created for the invocation (S2), described with
    `Origin.COORDINATOR`. At most one of the two is given. A grant's own
    ``external_scratch`` names the same directory, and they must agree.
    ``environment`` is the adapter's environment composition.

    Under ``direct`` a launch reads nothing from the grant but the
    repository, so a direct grant carrying a view-only category (scope or
    creation grants, provider channel, provider executables) is refused
    rather than silently dropped -- so is a restricted view (non-visible
    paths or visible exceptions, CX1 of FTR-WFC-CONTEXT-SCULPTING), which a
    direct launch cannot build; the authentication path is kept as the
    operator's credential. Every other unknown or inadmissible input --
    unknown adapter kind or mode, a non-canonical path, a populated
    ``writable_host_paths`` (I-3), a non-positive ``/tmp`` size, an
    environment assignment naming a credential path (I-5) -- is a
    `ResourcePlanError`."""
    if adapter not in ADAPTER_KINDS:
        raise ResourcePlanError(f"unknown adapter kind: {adapter!r}")
    if not isinstance(grant, BoundaryGrant):
        raise ResourcePlanError(f"not a BoundaryGrant: {grant!r}")
    if not isinstance(environment, EnvironmentPlan):
        raise ResourcePlanError(f"not an EnvironmentPlan: {environment!r}")
    mode = grant.mode
    if mode not in BOUNDARY_MODES:
        raise ResourcePlanError(f"unrecognised boundary mode: {mode!r}")
    if grant.writable_host_paths:
        raise ResourcePlanError("writable_host_paths is reserved and stays refused (I-3)")
    repository = canonical_path(grant.repository, what="repository")

    scope = _relative_scope_paths(repository, grant.writable_repository_paths, what="writable scope")
    creations = _relative_scope_paths(repository, grant.creatable_repository_paths, what="creation grant")
    non_visible = _relative_scope_paths(repository, grant.non_visible_repository_paths, what="non-visible path")
    visible_exceptions = _relative_scope_paths(
        repository, grant.visible_exception_repository_paths, what="visible exception")
    credentials = _host_paths(grant.readable_host_paths, what="authentication path")
    explicit = _host_paths(grant.provider_executable_paths, what="provider executable path")
    automatic = _host_paths(grant.provider_executable_automatic_paths, what="provider executable path")
    channel = None if grant.provider_channel is None else canonical_path(
        grant.provider_channel, what="provider channel")
    granted_resources = _host_paths(grant.readable_resource_paths, what="development resource path")
    if development is not None and not isinstance(development, DevelopmentPlan):
        raise ResourcePlanError(f"not a DevelopmentPlan: {development!r}")
    declared_resources = () if development is None else development.resources
    if mode == BUBBLEWRAP and sorted(granted_resources) != sorted(item.path for item in declared_resources):
        raise ResourcePlanError(
            "the grant's read-only development resources are not the invocation's declared ones")

    if work_area is not None and coordinator_work_area is not None:
        raise ResourcePlanError(
            "a work area is either the adapter's own or the Coordinator's, never both")
    work_area_origin = Origin.ADAPTER if coordinator_work_area is None else Origin.COORDINATOR
    if coordinator_work_area is not None:
        work_area = coordinator_work_area
    scratch = None if work_area is None else canonical_path(work_area, what="work area")
    if grant.external_scratch is not None:
        granted = canonical_path(grant.external_scratch, what="external scratch")
        if scratch is not None and scratch != granted:
            raise ResourcePlanError(
                f"the grant's external scratch {granted} and the adapter's work area {scratch} differ")
        scratch = granted

    declaration = validate_provider_state_declaration(adapter, provider_state)
    state_area = None if grant.provider_state is None else canonical_path(
        grant.provider_state, what="provider state area")
    placement = grant.credential_placement
    if (state_area is not None or placement is not None) and declaration is None:
        raise ResourcePlanError(
            "the grant carries provider state, which only the adapter's own code declares (I-1)")
    if placement is not None:
        try:
            credential_placement_name(placement)
        except BoundaryConfigurationError as error:
            raise ResourcePlanError(str(error)) from None
        if state_area is None:
            raise ResourcePlanError("a credential placement requires a provider state area")
    if declaration is not None and mode == BUBBLEWRAP:
        if state_area is None:
            raise ResourcePlanError(f"{adapter} declares provider state, but the grant carries no area")
        if placement != declaration.credential_placement:
            raise ResourcePlanError(
                f"the grant's credential placement {placement!r} is not the one {adapter} declares "
                f"({declaration.credential_placement!r})")
        if placement is not None and len(credentials) != 1:
            raise ResourcePlanError(
                f"{adapter} places the authentication path, which requires exactly one; "
                f"{len(credentials)} configured")

    resources: list[Resource] = []
    if mode == DIRECT:
        carried = [name for name, present in (
            ("writable scope", scope), ("creation grants", creations), ("provider channel", channel),
            ("provider executables", explicit or automatic), ("provider state", state_area),
            ("development resources", granted_resources), ("non-visible paths", non_visible),
            ("visible exceptions", visible_exceptions)) if present]
        if carried:
            raise ResourcePlanError(
                f"a direct launch reads nothing from the grant, which carries {', '.join(carried)}")
        resources.append(Resource(ResourceClass.REPOSITORY, repository, Access.WRITABLE, Origin.COORDINATOR))
        tmp_size_bytes = None
    else:
        tmp_size_bytes = grant.tmp_size_bytes
        if not isinstance(tmp_size_bytes, int) or isinstance(tmp_size_bytes, bool) or tmp_size_bytes <= 0:
            raise ResourcePlanError("tmp_size_bytes must be a positive integer")
        resources.append(Resource(ResourceClass.SYSTEM_VIEW, None, Access.READ_ONLY, Origin.COORDINATOR))
        resources.append(Resource(ResourceClass.REPOSITORY, repository, Access.READ_ONLY, Origin.COORDINATOR))
        resources.extend(Resource(ResourceClass.SCOPE_GRANT, path, Access.WRITABLE, Origin.COMMISSION)
                         for path in scope)
        resources.extend(Resource(ResourceClass.CREATION_GRANT, path, Access.WRITABLE, Origin.COMMISSION)
                         for path in creations)
        resources.append(Resource(ResourceClass.PRIVATE_TMP, None, Access.WRITABLE, Origin.COORDINATOR,
                                  PurePosixPath("/tmp")))
        if channel is not None:
            resources.append(Resource(
                ResourceClass.PROVIDER_CHANNEL, channel,
                Access.WRITABLE if grant.provider_channel_writable else Access.READ_ONLY, Origin.COORDINATOR))
        resources.extend(Resource(ResourceClass.PROVIDER_EXECUTABLE, path, Access.READ_ONLY, Origin.OPERATOR)
                         for path in explicit)
        resources.extend(Resource(ResourceClass.PROVIDER_EXECUTABLE, path, Access.READ_ONLY, Origin.COORDINATOR)
                         for path in automatic if path not in explicit)
    if scratch is not None:
        resources.append(Resource(
            ResourceClass.WORK_AREA, scratch, Access.WRITABLE, work_area_origin,
            EXTERNAL_SCRATCH_DESTINATION if mode == BUBBLEWRAP else None))
    resources.extend(Resource(ResourceClass.CREDENTIAL, path, Access.READ_ONLY, Origin.OPERATOR)
                     for path in credentials)
    for item in declared_resources:
        for path in (repository, *credentials, *([] if scratch is None else [scratch]),
                     *([] if channel is None else [channel])):
            if _overlaps(item.path, path):
                raise ResourcePlanError(f"the development resource {item.name} ({item.path}) overlaps {path}")
        resources.append(Resource(item.resource_class, item.path, Access.READ_ONLY, Origin.CONSUMER))
    placed: PurePosixPath | None = None
    if state_area is not None:
        for path in (repository, *credentials, *([] if scratch is None else [scratch]),
                     *([] if channel is None else [channel]), *(item.path for item in declared_resources)):
            if _overlaps(state_area, path):
                raise ResourcePlanError(f"the provider state area {state_area} overlaps {path}")
        resources.append(Resource(
            ResourceClass.PROVIDER_STATE, state_area, Access.WRITABLE, Origin.ADAPTER,
            PROVIDER_STATE_DESTINATION))
        if placement is not None:
            placed = PROVIDER_STATE_DESTINATION / placement
            resources.append(Resource(
                ResourceClass.CREDENTIAL, credentials[0], Access.READ_ONLY, Origin.OPERATOR, placed))

    for name, value in environment.assigned:
        if value.startswith("/") and any(_overlaps(PurePosixPath(value), path) for path in credentials):
            raise ResourcePlanError(f"environment assignment {name} names the credential path (I-5)")
        if placed is not None and value.startswith("/") and (
                PurePosixPath(value) == placed or placed in PurePosixPath(value).parents):
            raise ResourcePlanError(f"environment assignment {name} names the placed credential (I-5)")

    ordered = tuple(sorted(resources, key=Resource.sort_key))
    for earlier, later in zip(ordered, ordered[1:]):
        if earlier.resource_class is later.resource_class and earlier.path == later.path \
                and earlier.destination == later.destination and earlier.path is not None:
            raise ResourcePlanError(f"{later.resource_class.value} path named twice: {later.path}")
    return ResourcePlan(adapter, mode, ordered, environment, tmp_size_bytes)


# -- Environment composition (S3; <<target-environment>>, D5) -----------------

# The WFC base: copied from the launch environment when present, in this order.
BASE_ENVIRONMENT_NAMES = ("PATH", "HOME", "USER", "LANG")
# The scratch variables: set to the invocation's scratch when it has one.
SCRATCH_ENVIRONMENT_NAMES = ("TMPDIR", "TMP", "TEMP")

# A consumer development name follows the preparation hook's rule
# (`frontdoor.prepare_checkout.DECLARATION_NAME_RE`). An adapter-declared name
# follows the portable shell grammar instead, because the proxy convention
# has lower-case names (``https_proxy``) that a provider honours.
CONSUMER_NAME_GRAMMAR = re.compile(r"[A-Z][A-Z0-9_]*")
ADAPTER_NAME_GRAMMAR = _ENVIRONMENT_NAME


class EnvironmentNameError(ResourcePlanError):
    """Named refusal: an environment name is malformed or reserved."""


class ReservedClass(Enum):
    """Why a name is kept from a consumer declaration."""

    WFC_OWNED = "wfc_owned"
    RUNTIME_CONTROL = "runtime_control"
    PROVIDER_OWNED = "provider_owned"
    INJECTION = "injection"


@dataclass(frozen=True)
class ReservedName:
    """One entry of the reserved-name table: an exact name, or a family
    written ``PREFIX*``. ``owner`` is the adapter kind of a provider-owned
    entry; that adapter alone may declare names inside it."""

    pattern: str
    reserved_class: ReservedClass
    owner: str | None = None

    def matches(self, name: str) -> bool:
        if self.pattern.endswith("*"):
            return name.startswith(self.pattern[:-1])
        return name == self.pattern


_WFC = ReservedClass.WFC_OWNED
_CONTROL = ReservedClass.RUNTIME_CONTROL
_INJECTION = ReservedClass.INJECTION

# The one code-owned table (<<target-environment>>). Runtime control variables
# are covered as families; the Runtime reads WFC_BOUNDARY_AUTHENTICATION_PATH,
# WFC_BOUNDARY_PROVIDER_EXECUTABLE_PATHS, WFC_CLAUDE_EXTRA_ENV_NAMES,
# WFC_PREPARE_PATH_PREPEND and, since S2, WFC_WORK_AREA_MAX_BYTES and
# WFC_WORK_AREA_MAX_FILES. The whole WFC_* prefix is deliberately not reserved:
# a consumer project (WFC's own development included) may name its own
# variables WFC_*, and the product knows none of them. Injection names
# make a dynamic loader, a runtime or a shell load or run code the process did
# not name itself; the composed environment reaches the provider process and
# its shells, not only the consumer's tools. `ANTHROPIC_*` and
# `CLAUDE_CONFIG_DIR` are the Claude CLI's credential selectors (an API key, a
# bearer token, a profile, an endpoint, another credential store): they decide
# which billing path a Run is charged to, so they are provider-owned and
# neither a consumer nor the operator's extra names may pass them
# (`credential_selector_entry`); `WFC_ANTHROPIC_*` is Runtime control for the
# API-access slices of FTR-WFC-ANTHROPIC-API-ADAPTER, and `WFC_MCP_*` is the
# one reserved prefix a Consumer Config's `mcp_services` credential reference
# must use (GM-Q-5, decided 2026-12-17; GM-S4a of
# FTR-WFC-GENERIC-EXTERNAL-MCP-SERVICE-INTEGRATION): the variable holds the
# path of a token file on the operator's host, so reserving the family is
# what keeps a consumer declaration or an operator extra-name list from
# passing such a variable into a provider environment. Matching is
# case-sensitive, as is the environment on Linux: `anthropic_api_key` is not a
# selector the CLI reads. The two names of `CLAUDE_GIT_READ_PROFILE` are
# listed by name before their family: the Claude adapter assigns them itself
# for an invocation with the Git read capability (FTR-WFC-GIT-READ-MCP-SIDECAR
# S3, MD-10), so neither a consumer nor the operator's extra names may supply
# or override them. `CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR` is listed for the
# same reason: the Claude adapter assigns it for every invocation
# (`CLAUDE_LAUNCH_PROFILE`, WI-CCW-001).
RESERVED_ENVIRONMENT_NAMES: tuple[ReservedName, ...] = (
    ReservedName("PATH", _WFC),
    ReservedName("HOME", _WFC),
    ReservedName("TMPDIR", _WFC),
    ReservedName("TMP", _WFC),
    ReservedName("TEMP", _WFC),
    ReservedName("WFC_BOUNDARY_*", _CONTROL),
    ReservedName("WFC_CLAUDE_*", _CONTROL),
    ReservedName("WFC_PREPARE_*", _CONTROL),
    ReservedName("WFC_WORK_AREA_*", _CONTROL),
    ReservedName("WFC_ANTHROPIC_*", _CONTROL),
    ReservedName("WFC_MCP_*", _CONTROL),
    ReservedName("CLAUDE_CODE_DISABLE_CLAUDE_MDS", ReservedClass.PROVIDER_OWNED, CLAUDE_CLI),
    ReservedName("CLAUDE_CODE_DISABLE_AUTO_MEMORY", ReservedClass.PROVIDER_OWNED, CLAUDE_CLI),
    ReservedName("CLAUDE_CODE_*", ReservedClass.PROVIDER_OWNED, CLAUDE_CLI),
    ReservedName("CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR", ReservedClass.PROVIDER_OWNED, CLAUDE_CLI),
    ReservedName("ANTHROPIC_*", ReservedClass.PROVIDER_OWNED, CLAUDE_CLI),
    ReservedName("CLAUDE_CONFIG_DIR", ReservedClass.PROVIDER_OWNED, CLAUDE_CLI),
    ReservedName("CODEX_*", ReservedClass.PROVIDER_OWNED, CODEX_CLI),
    ReservedName("LD_*", _INJECTION),
    ReservedName("DYLD_*", _INJECTION),
    ReservedName("GCONV_PATH", _INJECTION),
    ReservedName("NODE_OPTIONS", _INJECTION),
    ReservedName("BASH_ENV", _INJECTION),
    ReservedName("ENV", _INJECTION),
    ReservedName("BASH_FUNC_*", _INJECTION),
    ReservedName("SHELLOPTS", _INJECTION),
    ReservedName("BASHOPTS", _INJECTION),
    ReservedName("PERL5OPT", _INJECTION),
    ReservedName("RUBYOPT", _INJECTION),
    ReservedName("JAVA_TOOL_OPTIONS", _INJECTION),
)

# The environment of the Claude launch-profile variant for an invocation with
# the Git read capability (FTR-WFC-GIT-READ-MCP-SIDECAR S3, MD-10 (a)): with
# `--safe-mode` omitted, these documented switches keep `CLAUDE.md` files and
# auto memory out of the Hop. Assigned by the Claude adapter only when it holds
# a Git read endpoint; defence in depth, not the observed reason the planted
# customizations stayed out in probe OP-6 (`--restricted` was).
CLAUDE_GIT_READ_PROFILE: tuple[tuple[str, str], ...] = (
    ("CLAUDE_CODE_DISABLE_CLAUDE_MDS", "1"),
    ("CLAUDE_CODE_DISABLE_AUTO_MEMORY", "1"),
)

# The Claude adapter's fixed launch-profile assignment for every invocation,
# in both boundary modes, with or without the Git read capability (WI-CCW-001,
# BUG-WFC-AGENT-WRITTEN-IGNORED-STATE): the documented CLI switch that returns
# Bash to the project working directory after each command, so a `cd` does not
# persist between Bash calls. Observed with Claude Code 2.1.322: without it the
# CLI creates `.claude/.cc-writes` in the persisted Bash working directory,
# which can lie inside a writable grant and stop the Run on the ignored-state
# check (D4), which is unchanged.
CLAUDE_LAUNCH_PROFILE: tuple[tuple[str, str], ...] = (
    ("CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR", "1"),
)

# The names the Claude adapter assigns itself; none may be passed through
# `WFC_CLAUDE_EXTRA_ENV_NAMES`.
_CLAUDE_PROFILE_NAMES = frozenset(name for name, _ in CLAUDE_GIT_READ_PROFILE + CLAUDE_LAUNCH_PROFILE)

# A name is credential-class when one of its ``_``-separated words is one of
# these. Deliberately broad: it is applied to adapter declarations, where a
# false positive costs an explicit code change and a miss could hand a
# provider a secret by WFC's doing (I-5).
_CREDENTIAL_WORDS = frozenset({
    "TOKEN", "TOKENS", "SECRET", "SECRETS", "PASSWORD", "PASSWORDS", "PASSWD", "PASSPHRASE",
    "CREDENTIAL", "CREDENTIALS", "KEY", "KEYS", "APIKEY", "AUTH", "OAUTH", "AUTHENTICATION",
    "COOKIE", "COOKIES", "NETRC",
})


def reserved_entry(name: str) -> ReservedName | None:
    """The first table entry matching ``name`` exactly (case-sensitive),
    else ``None``."""
    return next((entry for entry in RESERVED_ENVIRONMENT_NAMES if entry.matches(name)), None)


def is_reserved(name: str) -> bool:
    """Whether ``name`` is in the reserved-name table."""
    return reserved_entry(name) is not None


def is_credential_name(name: str) -> bool:
    """Whether ``name``, compared case-insensitively, is credential-class."""
    return any(word in _CREDENTIAL_WORDS for word in name.upper().split("_"))


# The table entries that are the Claude CLI's credential selectors.
CREDENTIAL_SELECTOR_PATTERNS = ("ANTHROPIC_*", "CLAUDE_CONFIG_DIR")


def credential_selector_entry(name: str) -> ReservedName | None:
    """The table entry when ``name`` is a Claude credential selector
    (``ANTHROPIC_*``, ``CLAUDE_CONFIG_DIR``), else ``None``; case-sensitive."""
    entry = reserved_entry(name)
    return entry if entry is not None and entry.pattern in CREDENTIAL_SELECTOR_PATTERNS else None


def _selector_reason(where: str) -> str:
    """Why a credential selector is refused and what to do instead; ``where``
    names the declaration the operator edits."""
    return (
        "it selects which credential or credential store the Claude CLI uses, and with it the billing "
        "path of a Run (an API key or token bills per token instead of the subscription); WFC reserves "
        f"it and provides no way to run Claude on API billing. Remove it from {where}: Claude runs use "
        "the CLI's own subscription login")


def validate_name(name: object) -> str:
    """``name`` if a consumer may declare it: the grammar
    ``[A-Z][A-Z0-9_]*`` and no reserved entry; else `EnvironmentNameError`.
    Applies to every consumer variable and ``path_from`` name."""
    if not isinstance(name, str) or not CONSUMER_NAME_GRAMMAR.fullmatch(name):
        raise EnvironmentNameError(f"environment name {name!r} does not match [A-Z][A-Z0-9_]*")
    entry = reserved_entry(name)
    if entry is not None:
        message = f"environment name {name} is reserved ({entry.reserved_class.value}: {entry.pattern})"
        if credential_selector_entry(name) is not None:
            message += f": {_selector_reason('the development_environment declaration')}"
        raise EnvironmentNameError(message)
    return name


def validate_adapter_environment_names(adapter: str, names: object) -> tuple[str, ...]:
    """``names`` if ``adapter`` may declare them in code; else
    `EnvironmentNameError` (I-5, I-9).

    The table applies case-insensitively, with one explicit exemption: a
    provider-owned family is declarable by its owning adapter (``CODEX_*`` by
    Codex). Credential-class names, names of the WFC base and repeated names
    are refused."""
    if adapter not in ADAPTER_KINDS:
        raise ResourcePlanError(f"unknown adapter kind: {adapter!r}")
    if not isinstance(names, tuple):
        raise EnvironmentNameError(f"{adapter} environment names must be a tuple")
    seen: set[str] = set()
    for name in names:
        if not isinstance(name, str) or not ADAPTER_NAME_GRAMMAR.fullmatch(name):
            raise EnvironmentNameError(f"{adapter} declares an invalid environment name: {name!r}")
        if name in seen:
            raise EnvironmentNameError(f"{adapter} declares the environment name {name} twice")
        seen.add(name)
        if name.upper() in BASE_ENVIRONMENT_NAMES:
            raise EnvironmentNameError(f"{adapter} declares {name}, which the WFC base already composes")
        entry = reserved_entry(name.upper())
        if entry is not None and not (
                entry.reserved_class is ReservedClass.PROVIDER_OWNED and entry.owner == adapter):
            message = f"{adapter} declares the reserved name {name} ({entry.reserved_class.value}: {entry.pattern})"
            if credential_selector_entry(name.upper()) is not None:
                message += f"; it is a credential selector that only {entry.owner} may declare"
            raise EnvironmentNameError(message)
        if is_credential_name(name):
            raise EnvironmentNameError(f"{adapter} declares the credential-class name {name} (I-5)")
    return names


def refuse_claude_extra_environment_selectors(names: tuple[str, ...]) -> None:
    """Refuse by name every entry of ``WFC_CLAUDE_EXTRA_ENV_NAMES`` that is a
    Claude credential selector (``ANTHROPIC_*``, ``CLAUDE_CONFIG_DIR``) or
    Runtime control of the API-access slices (``WFC_ANTHROPIC_*``); other
    entries are not judged here (`validate_claude_extra_environment_names`).
    Case-sensitive, like the environment; an `EnvironmentNameError`."""
    for name in names:
        if not isinstance(name, str) or not _ENVIRONMENT_NAME.fullmatch(name):
            continue
        if credential_selector_entry(name) is not None:
            raise EnvironmentNameError(
                f"WFC_CLAUDE_EXTRA_ENV_NAMES names {name}, a Claude credential selector: "
                f"{_selector_reason('WFC_CLAUDE_EXTRA_ENV_NAMES')}")
        entry = reserved_entry(name)
        if entry is not None and entry.pattern == "WFC_ANTHROPIC_*":
            raise EnvironmentNameError(
                f"WFC_CLAUDE_EXTRA_ENV_NAMES names {name}, which is reserved Runtime control "
                f"({entry.pattern}) for WFC's own use and never reaches the provider; remove it from "
                "WFC_CLAUDE_EXTRA_ENV_NAMES")


def validate_claude_extra_environment_names(names: object) -> tuple[str, ...]:
    """``names`` if valid as ``WFC_CLAUDE_EXTRA_ENV_NAMES`` entries, under the
    rule that predates S3 and is kept for compatibility: the portable
    grammar, no ``CLAUDE_CODE_*``, no scratch variable, no name the Claude
    adapter assigns itself (`CLAUDE_LAUNCH_PROFILE`,
    `CLAUDE_GIT_READ_PROFILE`); and, by name, no credential selector and no
    ``WFC_ANTHROPIC_*`` (`refuse_claude_extra_environment_selectors`)."""
    if not isinstance(names, tuple):
        raise EnvironmentNameError("Claude CLI extra environment names must be a tuple")
    refuse_claude_extra_environment_selectors(names)
    for name in names:
        if (not isinstance(name, str) or not _ENVIRONMENT_NAME.fullmatch(name)
                or name.startswith("CLAUDE_CODE_") or name in SCRATCH_ENVIRONMENT_NAMES
                or name in _CLAUDE_PROFILE_NAMES):
            raise EnvironmentNameError(f"invalid or reserved Claude CLI extra environment name: {name!r}")
    return names


class EnvironmentSource(Enum):
    """Where a composed name came from."""

    BASE = "wfc_base"
    ADAPTER = "adapter"
    PROVIDER_STATE = "provider_state"
    EXTRA_NAMES = "wfc_claude_extra_env_names"
    CONSUMER = "consumer"
    SCRATCH = "wfc_scratch"


@dataclass(frozen=True)
class ComposedEnvironment:
    """The provider process's exact environment.

    ``environment`` is a read-only view of a mapping no caller holds;
    ``sources`` names the source of every name in it, in its order; ``plan``
    is the same composition as an `EnvironmentPlan` (names copied, present or
    not, and WFC's assignments)."""

    environment: Mapping[str, str]
    sources: tuple[tuple[str, EnvironmentSource], ...]
    plan: EnvironmentPlan

    def source_of(self, name: str) -> EnvironmentSource | None:
        return dict(self.sources).get(name)


def compose_environment(
    *,
    adapter: str,
    mode: str,
    launch_environment: Mapping[str, str],
    declared_names: tuple[str, ...],
    scratch: str | None,
    extra_names: tuple[str, ...] = (),
    development: DevelopmentPlan | None = None,
    provider_state: ProviderStateDeclaration | None = None,
    profile: tuple[tuple[str, str], ...] = (),
) -> ComposedEnvironment:
    """Compose the provider process's environment; pure, and nothing from
    ``launch_environment`` passes unless named here.

    Order (<<target-environment>>): the WFC base names, ``declared_names``
    (the adapter's code-declared list), the adapter's provider-state
    variable, ``extra_names`` (Claude's ``WFC_CLAUDE_EXTRA_ENV_NAMES``), the
    consumer part, then the scratch variables. Each named value is copied
    when present; a name named again keeps its first place and source.
    ``provider_state`` is the adapter's own declaration (S4): where
    `provider_state_required`, its variable is assigned the area's view
    destination, `execution_boundary.PROVIDER_STATE_DESTINATION`, never a
    value of the launch environment and never the placed credential; a
    declared variable also listed in ``declared_names`` is refused.
    ``scratch`` is the path the child sees
    as its scratch and sets ``TMPDIR``/``TMP``/``TEMP``; ``None`` -- only for a
    launch referencing no work area (`work_area_required`), Codex under
    ``direct`` without a development declaration -- copies the launch
    environment's own instead.

    ``development`` is the invocation's resolved consumer declaration (S6).
    Its ``shared`` values and its ``agent_only`` values, with ``{work}``
    replaced by ``scratch`` (the work area as the child sees it), are
    assigned after the extra names, ``shared`` first, each in name order. A
    consumer name the composition already owns is refused, never
    overridden (`check_development_names`). ``PATH`` stays the launch
    environment's own: the plan's store-selection check proved it begins
    with the declared ``path_prepend`` entries.

    ``profile`` is the adapter's own fixed launch-profile assignments: for
    every Claude invocation `CLAUDE_LAUNCH_PROFILE`, preceded by
    `CLAUDE_GIT_READ_PROFILE` for one with the Git read capability
    (FTR-WFC-GIT-READ-MCP-SIDECAR S3, MD-10; WI-CCW-001). Each name must be a
    provider-owned reserved name of ``adapter``, so no consumer or extra name
    can collide with it; the values are assigned after the adapter's
    declared names. Empty -- every Codex launch -- assigns nothing.

    ``launch_environment`` is only read; the result shares no mutable object
    with it. Every inadmissible input is a `ResourcePlanError`."""
    if adapter not in ADAPTER_KINDS:
        raise ResourcePlanError(f"unknown adapter kind: {adapter!r}")
    if mode not in BOUNDARY_MODES:
        raise ResourcePlanError(f"unrecognised boundary mode: {mode!r}")
    if not isinstance(launch_environment, Mapping):
        raise ResourcePlanError("the launch environment must be a mapping")
    declared = validate_adapter_environment_names(adapter, declared_names)
    profile_assignment = _profile_assignment(adapter, profile, declared)
    state_assignment: tuple[tuple[str, str], ...] = ()
    if provider_state_required(adapter, mode, provider_state) and provider_state is not None:
        if provider_state.environment_name in declared:
            raise ResourcePlanError(
                f"{adapter} declares {provider_state.environment_name} both as a copied name and as "
                "its provider-state variable")
        state_assignment = ((provider_state.environment_name, str(PROVIDER_STATE_DESTINATION)),)
    extra = validate_claude_extra_environment_names(extra_names)
    if extra and adapter != CLAUDE_CLI:
        raise ResourcePlanError("WFC_CLAUDE_EXTRA_ENV_NAMES applies to the Claude adapter only")
    if development is not None and not isinstance(development, DevelopmentPlan):
        raise ResourcePlanError(f"not a DevelopmentPlan: {development!r}")
    if work_area_required(adapter, mode, development=development is not None):
        if not isinstance(scratch, str):
            raise ResourcePlanError(f"a {adapter} launch under {mode} requires its scratch as a path string")
        canonical_path(scratch, what="scratch")
        if mode == BUBBLEWRAP and scratch != str(EXTERNAL_SCRATCH_DESTINATION):
            raise ResourcePlanError(
                f"under bubblewrap the scratch is {EXTERNAL_SCRATCH_DESTINATION}, not {scratch!r}")
    elif scratch is not None:
        raise ResourcePlanError(f"a {adapter} launch under {mode} references no scratch")
    consumer: tuple[tuple[str, str], ...] = ()
    if development is not None:
        check_development_names(development, adapter=adapter, mode=mode, declared_names=declared,
                                extra_names=extra, provider_state=provider_state)
        consumer = development.consumer_environment(scratch)

    passed: list[str] = []
    environment: dict[str, str] = {}
    sources: list[tuple[str, EnvironmentSource]] = []

    def copy(name: str, source: EnvironmentSource) -> None:
        if name in passed:
            return
        passed.append(name)
        if name in launch_environment:
            value = launch_environment[name]
            if not isinstance(value, str) or "\0" in value:
                raise ResourcePlanError(f"the launch environment's {name} is not a valid value")
            environment[name] = value
            sources.append((name, source))

    for name in BASE_ENVIRONMENT_NAMES:
        copy(name, EnvironmentSource.BASE)
    for name in declared:
        copy(name, EnvironmentSource.ADAPTER)
    for name, value in profile_assignment:
        environment[name] = value
        sources.append((name, EnvironmentSource.ADAPTER))
    for name, value in state_assignment:
        environment[name] = value
        sources.append((name, EnvironmentSource.PROVIDER_STATE))
    for name in extra:
        copy(name, EnvironmentSource.EXTRA_NAMES)
    for name, value in consumer:
        environment[name] = value
        sources.append((name, EnvironmentSource.CONSUMER))
    assigned: tuple[tuple[str, str], ...] = profile_assignment + state_assignment + consumer
    if scratch is None:
        for name in SCRATCH_ENVIRONMENT_NAMES:
            copy(name, EnvironmentSource.SCRATCH)
    else:
        scratch_assigned = tuple((name, scratch) for name in SCRATCH_ENVIRONMENT_NAMES)
        for name, value in scratch_assigned:
            environment[name] = value
            sources.append((name, EnvironmentSource.SCRATCH))
        assigned += scratch_assigned
    return ComposedEnvironment(
        MappingProxyType(environment), tuple(sources),
        EnvironmentPlan(passed_names=tuple(passed), assigned=assigned))


def _profile_assignment(
    adapter: str, profile: object, declared: tuple[str, ...],
) -> tuple[tuple[str, str], ...]:
    """``profile`` if every entry is a distinct provider-owned reserved name
    of ``adapter`` with a single-line value, not also a copied name; else a
    `ResourcePlanError`."""
    if not isinstance(profile, tuple):
        raise ResourcePlanError(f"{adapter} launch-profile assignments must be a tuple")
    seen: set[str] = set()
    for item in profile:
        if not (isinstance(item, tuple) and len(item) == 2 and all(isinstance(part, str) for part in item)):
            raise ResourcePlanError(f"{adapter} launch-profile assignment is not a (name, value) pair: {item!r}")
        name, value = item
        entry = reserved_entry(name)
        if (entry is None or entry.reserved_class is not ReservedClass.PROVIDER_OWNED or entry.owner != adapter
                or credential_selector_entry(name) is not None):
            raise ResourcePlanError(f"{adapter} may not assign {name!r} as a launch-profile variable")
        if name in seen or name in declared:
            raise ResourcePlanError(f"{adapter} assigns the launch-profile variable {name} twice")
        if "\0" in value or value.splitlines() not in ([value], []):
            raise ResourcePlanError(f"{adapter} launch-profile variable {name} must have a single-line value")
        seen.add(name)
    return profile


def check_development_names(
    development: DevelopmentPlan,
    *,
    adapter: str,
    mode: str,
    declared_names: tuple[str, ...],
    extra_names: tuple[str, ...] = (),
    provider_state: ProviderStateDeclaration | None = None,
) -> None:
    """Refuse a consumer variable whose name the ``adapter``'s composition
    already owns; pure. Owned are the WFC base, ``declared_names``, the
    provider-state variable where `provider_state_required`, ``extra_names``
    and the scratch variables. `compose_environment` applies it at launch;
    the dispatch frame applies it with the same inputs before anything is
    created (AC-7, I-9). A clash is a `DevelopmentEnvironmentError` naming
    every clashing name."""
    if adapter not in ADAPTER_KINDS:
        raise ResourcePlanError(f"unknown adapter kind: {adapter!r}")
    if mode not in BOUNDARY_MODES:
        raise ResourcePlanError(f"unrecognised boundary mode: {mode!r}")
    if not isinstance(development, DevelopmentPlan):
        raise ResourcePlanError(f"not a DevelopmentPlan: {development!r}")
    declared = validate_adapter_environment_names(adapter, declared_names)
    extra = validate_claude_extra_environment_names(extra_names)
    state: tuple[str, ...] = ()
    if provider_state_required(adapter, mode, provider_state) and provider_state is not None:
        state = (provider_state.environment_name,)
    owned = {*BASE_ENVIRONMENT_NAMES, *declared, *state, *extra, *SCRATCH_ENVIRONMENT_NAMES}
    clashing = sorted(name for name, _ in (*development.shared, *development.agent_only) if name in owned)
    if clashing:
        raise DevelopmentEnvironmentError(
            f"the development environment declares {', '.join(clashing)}, which the {adapter} "
            "composition already sets; a consumer value never overrides it")


# -- Consumer-declared development resources (S6; <<authority-config>>) ------

DEVELOPMENT_ENVIRONMENT_KEY = "development_environment"

# The two classes a consumer may declare; every other class is refused by
# name: a work area is WFC's own, provider state is adapter code's (I-1), a
# credential is never a development resource (I-5).
DEVELOPMENT_RESOURCE_CLASSES: Mapping[str, ResourceClass] = MappingProxyType({
    ResourceClass.TOOLCHAIN.value: ResourceClass.TOOLCHAIN,
    ResourceClass.DEPENDENCY_STORE.value: ResourceClass.DEPENDENCY_STORE,
})
_REFUSED_CLASS_REASONS = {
    ResourceClass.WORK_AREA.value: "the work area is WFC's own; declare its budgets under work_area",
    ResourceClass.PROVIDER_STATE.value: "provider state is declared only by adapter code (I-1)",
    ResourceClass.CREDENTIAL.value: "a credential is never a development resource (I-5)",
}

RESOURCE_NAME_GRAMMAR = re.compile(r"[a-z][a-z0-9-]{0,63}")
_PLACEHOLDER = re.compile(r"\{(?:resource:(?P<resource>[^{}]*)|(?P<work>work))\}")
WORK_PLACEHOLDER = "{work}"

# WFC limits for the declaration (named refusals beyond them). A file budget
# above the work-area measurement's own scan cap could not be reported.
MAX_DEVELOPMENT_RESOURCES = 32
MAX_DEVELOPMENT_VARIABLES = 64
MAX_PATH_PREPEND_ENTRIES = 16
MAX_DEVELOPMENT_VALUE_BYTES = 4096
MAX_WORK_AREA_BUDGET_MIB = 1024 * 1024
MAX_WORK_AREA_BUDGET_FILES = 1_000_000

_TOP_LEVEL_KEYS = ("resources", "work_area", "path_prepend", "shared", "agent_only", "phases")
_RESOURCE_KEYS = ("class", "path_from")
_WORK_AREA_KEYS = ("budget_mib", "budget_files")


class DevelopmentEnvironmentError(ResourcePlanError):
    """Named refusal: a development declaration or its resolution is
    inadmissible (FR-7, I-9)."""


@dataclass(frozen=True)
class DeclaredResource:
    """One consumer-declared resource: a name, a read-only class, and the
    launch-environment variable whose value is its host path (the Consumer
    Config never holds a host path)."""

    name: str
    resource_class: ResourceClass
    path_from: str


@dataclass(frozen=True)
class DevelopmentEnvironment:
    """The normalized ``development_environment`` declaration.

    ``resources`` are in name order; ``shared`` and ``agent_only`` are
    ``(name, value)`` pairs in name order whose values may hold the
    placeholders their map admits; ``path_prepend`` keeps its declared order;
    ``phases`` is ``None`` when every executing phase receives the
    declaration, else the restricting names in sorted order. Budgets are
    ``None`` when not declared (the WFC default applies)."""

    resources: tuple[DeclaredResource, ...] = ()
    work_area_budget_mib: int | None = None
    work_area_budget_files: int | None = None
    path_prepend: tuple[str, ...] = ()
    shared: tuple[tuple[str, str], ...] = ()
    agent_only: tuple[tuple[str, str], ...] = ()
    phases: tuple[str, ...] | None = None

    def applies_to(self, phase: str) -> bool:
        """Whether ``phase`` receives the declaration (<<target-phases>>)."""
        return self.phases is None or phase in self.phases

    def to_data(self) -> dict[str, object]:
        """The normalized mapping the execution envelope pins (D2): fixed key
        order, empty parts omitted, so equal declarations are equal bytes."""
        data: dict[str, object] = {}
        if self.resources:
            data["resources"] = {
                item.name: {"class": item.resource_class.value, "path_from": item.path_from}
                for item in self.resources}
        budget = {key: value for key, value in (
            ("budget_mib", self.work_area_budget_mib), ("budget_files", self.work_area_budget_files))
            if value is not None}
        if budget:
            data["work_area"] = budget
        if self.path_prepend:
            data["path_prepend"] = list(self.path_prepend)
        if self.shared:
            data["shared"] = dict(self.shared)
        if self.agent_only:
            data["agent_only"] = dict(self.agent_only)
        if self.phases is not None:
            data["phases"] = list(self.phases)
        return data


def _refuse(context: str, message: str) -> DevelopmentEnvironmentError:
    return DevelopmentEnvironmentError(f"{context}: {message}")


def _string_keyed_mapping(value: object, *, context: str, allowed: tuple[str, ...] | None = None) -> dict:
    if not isinstance(value, Mapping):
        raise _refuse(context, "must be a mapping")
    if not all(isinstance(key, str) for key in value):
        raise _refuse(context, "must have string keys")
    if allowed is not None:
        unknown = sorted(set(value) - set(allowed))
        if unknown:
            raise _refuse(context, f"unknown key(s): {', '.join(unknown)}; admitted: {', '.join(allowed)}")
    return dict(value)


def _variable_name(name: object, *, context: str) -> str:
    """A consumer variable name: the hook grammar, not reserved (S3's table),
    not credential-class (I-5)."""
    try:
        validate_name(name)
    except EnvironmentNameError as error:
        raise _refuse(context, str(error)) from None
    if is_credential_name(name):
        raise _refuse(context, f"{name} is a credential-class name; a credential is never a development "
                               "variable (I-5)")
    return name


def _value_text(value: object, *, context: str) -> str:
    if not isinstance(value, str):
        raise _refuse(context, f"must be a string (quote it in YAML), not {type(value).__name__}")
    if len(value.encode("utf-8")) > MAX_DEVELOPMENT_VALUE_BYTES:
        raise _refuse(context, f"is over the {MAX_DEVELOPMENT_VALUE_BYTES}-byte limit")
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
        raise _refuse(context, "contains a control character")
    return value


def _placeholders(value: str, *, context: str, resources: Mapping[str, DeclaredResource],
                  admit_resource: bool, admit_work: bool) -> None:
    """Enforce where each placeholder may appear
    (<<target-store-selection>>, rule 1) and that it is well formed."""
    for match in _PLACEHOLDER.finditer(value):
        if match.group("work") is not None:
            if not admit_work:
                raise _refuse(context, "{work} may appear only in agent_only values: a store selector "
                                       "never points into the work area")
            continue
        if not admit_resource:
            raise _refuse(context, "{resource:...} may appear only in shared values and path_prepend: "
                                   "a value that names a store is a selector and belongs in shared")
        if match.group("resource") not in resources:
            raise _refuse(context, f"names the undeclared resource {match.group('resource')!r}")
    rest = _PLACEHOLDER.sub("", value)
    if "{" in rest or "}" in rest:
        raise _refuse(context, "has a brace outside the placeholders {resource:NAME} and {work}")


def _positive_bounded(value: object, *, context: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > maximum:
        raise _refuse(context, f"must be a positive integer of at most {maximum}")
    return value


def _path_prepend_entry(entry: object, *, context: str, resources: Mapping[str, DeclaredResource]) -> str:
    text = _value_text(entry, context=context)
    _placeholders(text, context=context, resources=resources, admit_resource=True, admit_work=False)
    if not text.startswith(("/", "{resource:")) or ":" in _PLACEHOLDER.sub("", text):
        raise _refuse(context, "must be an absolute directory or begin with {resource:NAME}, without ':'")
    try:
        canonical_path(_PLACEHOLDER.sub("/x", text), what=context)
    except ResourcePlanError as error:
        raise _refuse(context, f"does not resolve to a canonical path ({error})") from None
    return text


def development_environment_from_data(
    value: object, *, context: str = DEVELOPMENT_ENVIRONMENT_KEY,
) -> DevelopmentEnvironment:
    """Parse one ``development_environment`` mapping strictly; pure.

    Unknown keys, a refused class, a malformed or reserved name, a
    credential-class name, a placeholder in a map that does not admit it, a
    reference to an undeclared resource, a name in both maps, a declaration
    that declares nothing and every value beyond the WFC limits are each a
    `DevelopmentEnvironmentError` naming the key."""
    data = _string_keyed_mapping(value, context=context, allowed=_TOP_LEVEL_KEYS)

    resources: dict[str, DeclaredResource] = {}
    if "resources" in data:
        raw = _string_keyed_mapping(data["resources"], context=f"{context}.resources")
        if len(raw) > MAX_DEVELOPMENT_RESOURCES:
            raise _refuse(f"{context}.resources", f"declares more than {MAX_DEVELOPMENT_RESOURCES} resources")
        for name in sorted(raw):
            where = f"{context}.resources.{name}"
            if not RESOURCE_NAME_GRAMMAR.fullmatch(name):
                raise _refuse(where, "a resource name must match [a-z][a-z0-9-]{0,63}")
            entry = _string_keyed_mapping(raw[name], context=where, allowed=_RESOURCE_KEYS)
            missing = [key for key in _RESOURCE_KEYS if key not in entry]
            if missing:
                raise _refuse(where, f"missing key(s): {', '.join(missing)}")
            declared_class = entry["class"]
            if isinstance(declared_class, str) and declared_class in _REFUSED_CLASS_REASONS:
                raise _refuse(f"{where}.class", f"{declared_class} is not declarable: "
                                                f"{_REFUSED_CLASS_REASONS[declared_class]}")
            if not isinstance(declared_class, str) or declared_class not in DEVELOPMENT_RESOURCE_CLASSES:
                raise _refuse(f"{where}.class", f"must be one of: {', '.join(DEVELOPMENT_RESOURCE_CLASSES)}")
            resources[name] = DeclaredResource(
                name, DEVELOPMENT_RESOURCE_CLASSES[declared_class],
                _variable_name(entry["path_from"], context=f"{where}.path_from"))

    budget_mib = budget_files = None
    if "work_area" in data:
        budget = _string_keyed_mapping(data["work_area"], context=f"{context}.work_area", allowed=_WORK_AREA_KEYS)
        if "budget_mib" in budget:
            budget_mib = _positive_bounded(
                budget["budget_mib"], context=f"{context}.work_area.budget_mib", maximum=MAX_WORK_AREA_BUDGET_MIB)
        if "budget_files" in budget:
            budget_files = _positive_bounded(
                budget["budget_files"], context=f"{context}.work_area.budget_files",
                maximum=MAX_WORK_AREA_BUDGET_FILES)

    path_prepend: list[str] = []
    if "path_prepend" in data:
        raw_entries = data["path_prepend"]
        if not isinstance(raw_entries, list):
            raise _refuse(f"{context}.path_prepend", "must be a list")
        if len(raw_entries) > MAX_PATH_PREPEND_ENTRIES:
            raise _refuse(f"{context}.path_prepend", f"has more than {MAX_PATH_PREPEND_ENTRIES} entries")
        for index, entry in enumerate(raw_entries):
            where = f"{context}.path_prepend[{index}]"
            text = _path_prepend_entry(entry, context=where, resources=resources)
            if text in path_prepend:
                raise _refuse(where, f"repeats the entry {text!r}")
            path_prepend.append(text)

    maps: dict[str, tuple[tuple[str, str], ...]] = {}
    for key, admit_resource in (("shared", True), ("agent_only", False)):
        pairs: list[tuple[str, str]] = []
        if key in data:
            raw = _string_keyed_mapping(data[key], context=f"{context}.{key}")
            if len(raw) > MAX_DEVELOPMENT_VARIABLES:
                raise _refuse(f"{context}.{key}", f"declares more than {MAX_DEVELOPMENT_VARIABLES} variables")
            for name in sorted(raw):
                where = f"{context}.{key}.{name}"
                _variable_name(name, context=where)
                if name in BASE_ENVIRONMENT_NAMES:
                    raise _refuse(where, f"{name} is composed by the WFC base from the launch environment; "
                                         "a consumer value never overrides it")
                text = _value_text(raw[name], context=where)
                _placeholders(text, context=where, resources=resources,
                              admit_resource=admit_resource, admit_work=not admit_resource)
                pairs.append((name, text))
        maps[key] = tuple(pairs)
    both = sorted({name for name, _ in maps["shared"]} & {name for name, _ in maps["agent_only"]})
    if both:
        raise _refuse(context, f"{', '.join(both)} declared both shared and agent_only")

    phases: tuple[str, ...] | None = None
    if "phases" in data:
        raw_phases = data["phases"]
        if not isinstance(raw_phases, list) or not raw_phases:
            raise _refuse(f"{context}.phases", "must be a non-empty list of executing phase names")
        for index, phase in enumerate(raw_phases):
            if not isinstance(phase, str) or not phase or phase.splitlines() != [phase] or phase != phase.strip():
                raise _refuse(f"{context}.phases[{index}]", "must be a single-line phase name")
        if len(set(raw_phases)) != len(raw_phases):
            raise _refuse(f"{context}.phases", "names a phase more than once")
        phases = tuple(sorted(raw_phases))

    if not (resources or path_prepend or maps["shared"] or maps["agent_only"]):
        raise _refuse(context, "declares no resource, path_prepend entry or variable")
    return DevelopmentEnvironment(
        resources=tuple(resources[name] for name in sorted(resources)),
        work_area_budget_mib=budget_mib, work_area_budget_files=budget_files,
        path_prepend=tuple(path_prepend), shared=maps["shared"], agent_only=maps["agent_only"],
        phases=phases,
    )


class StoreSelectionOutcome(Enum):
    """The result of one store-selection check (<<target-store-selection>>)."""

    EQUAL = "equal"
    DIFFERS = "differs"
    MISSING = "missing"
    PREFIX = "prefix"
    NOT_A_PREFIX = "not_a_prefix"

    @property
    def passed(self) -> bool:
        return self in (StoreSelectionOutcome.EQUAL, StoreSelectionOutcome.PREFIX)


@dataclass(frozen=True)
class StoreSelectionCheck:
    """One comparison against the launch environment the gates inherit:
    a ``shared`` name (``value`` its resolved value), or a ``path_prepend``
    entry (``name`` is ``entry N``, ``value`` the resolved entry)."""

    kind: str
    name: str
    value: str
    outcome: StoreSelectionOutcome

    def describe(self) -> str:
        """One line naming the check and its outcome; never the launch value."""
        if self.kind == "shared":
            return {
                StoreSelectionOutcome.EQUAL: f"shared {self.name}: equals the launch environment",
                StoreSelectionOutcome.DIFFERS: f"shared {self.name}: resolves to {self.value!r}, which differs "
                                               "from the launch environment's value",
                StoreSelectionOutcome.MISSING: f"shared {self.name}: the launch environment does not set it, "
                                               "so the gates would not see it",
            }[self.outcome]
        return {
            StoreSelectionOutcome.PREFIX: f"path_prepend {self.name} {self.value}: the launch PATH begins "
                                          "with it in this position",
            StoreSelectionOutcome.NOT_A_PREFIX: f"path_prepend {self.name} {self.value}: not in this position "
                                                "of the launch PATH, which must begin with every entry, in order",
            StoreSelectionOutcome.MISSING: f"path_prepend {self.name} {self.value}: the launch environment "
                                           "sets no PATH",
        }[self.outcome]


@dataclass(frozen=True)
class ResolvedResource:
    """A declared resource with the host path its ``path_from`` names."""

    name: str
    resource_class: ResourceClass
    path_from: str
    path: PurePosixPath


@dataclass(frozen=True)
class DevelopmentPlan:
    """One invocation's resolved development declaration (S6).

    ``shared`` and ``path_prepend`` are resolved and passed their checks
    (``checks``); ``agent_only`` keeps ``{work}`` until the work area is
    known (`consumer_environment`)."""

    phase: str
    resources: tuple[ResolvedResource, ...]
    path_prepend: tuple[str, ...]
    shared: tuple[tuple[str, str], ...]
    agent_only: tuple[tuple[str, str], ...]
    checks: tuple[StoreSelectionCheck, ...]
    work_area_budget_mib: int | None = None
    work_area_budget_files: int | None = None

    @property
    def readable_paths(self) -> tuple[PurePosixPath, ...]:
        """The read-only host paths, in resource-name order."""
        return tuple(item.path for item in self.resources)

    def consumer_environment(self, work: str | None) -> tuple[tuple[str, str], ...]:
        """The consumer part of the composed environment: ``shared``, then
        ``agent_only`` with ``{work}`` replaced by ``work`` (the work area
        as the child sees it)."""
        if not isinstance(work, str) or not work:
            raise DevelopmentEnvironmentError("an agent_only value needs the work area the child sees")
        return self.shared + tuple(
            (name, value.replace(WORK_PLACEHOLDER, work)) for name, value in self.agent_only)


def _substitute(value: str, paths: Mapping[str, PurePosixPath]) -> str:
    return _PLACEHOLDER.sub(
        lambda match: match.group(0) if match.group("work") else str(paths[match.group("resource")]), value)


def check_store_selection(
    shared: tuple[tuple[str, str], ...], path_prepend: tuple[str, ...], launch_environment: Mapping[str, str],
) -> tuple[StoreSelectionCheck, ...]:
    """Compare resolved ``shared`` values and ``path_prepend`` entries with
    the launch environment the gates inherit; pure. Byte for byte; a name
    the launch environment lacks is ``missing``, never equal."""
    checks: list[StoreSelectionCheck] = []
    for name, value in shared:
        if name not in launch_environment:
            outcome = StoreSelectionOutcome.MISSING
        elif launch_environment[name] == value:
            outcome = StoreSelectionOutcome.EQUAL
        else:
            outcome = StoreSelectionOutcome.DIFFERS
        checks.append(StoreSelectionCheck("shared", name, value, outcome))
    launch_path = launch_environment.get("PATH")
    entries = None if launch_path is None else launch_path.split(":")
    for index, value in enumerate(path_prepend):
        if entries is None:
            outcome = StoreSelectionOutcome.MISSING
        elif index < len(entries) and entries[index] == value:
            outcome = StoreSelectionOutcome.PREFIX
        else:
            outcome = StoreSelectionOutcome.NOT_A_PREFIX
        checks.append(StoreSelectionCheck("path_prepend", f"entry {index + 1}", value, outcome))
    return tuple(checks)


def resolve_development_environment(
    declaration: DevelopmentEnvironment | None, *, phase: str, launch_environment: Mapping[str, str],
) -> DevelopmentPlan | None:
    """The executing ``phase``'s `DevelopmentPlan`, or ``None`` when nothing
    is declared or ``phases`` excludes it; pure.

    Each resource's path is its ``path_from`` value in
    ``launch_environment``: set, absolute, lexically canonical, never ``/``
    and disjoint from every other resource. An ``agent_only`` constant that
    names a resource is refused. ``shared`` values and ``path_prepend``
    entries are resolved and checked by `check_store_selection`. Every
    failure is a `DevelopmentEnvironmentError` naming the resource, variable
    or entry; failing checks are named together."""
    if declaration is None:
        return None
    if not isinstance(declaration, DevelopmentEnvironment):
        raise DevelopmentEnvironmentError(f"not a DevelopmentEnvironment: {declaration!r}")
    if not isinstance(launch_environment, Mapping):
        raise DevelopmentEnvironmentError("the launch environment must be a mapping")
    if not declaration.applies_to(phase):
        return None
    resolved: list[ResolvedResource] = []
    for item in declaration.resources:
        raw = launch_environment.get(item.path_from)
        if not raw:
            raise DevelopmentEnvironmentError(
                f"development resource {item.name}: the launch environment does not set {item.path_from} "
                "(its path_from); the operator supplies the host path there, normally by sourcing the "
                "checkout's launch-env.sh")
        try:
            path = canonical_path(raw, what=f"development resource {item.name} ({item.path_from})")
        except ResourcePlanError as error:
            raise DevelopmentEnvironmentError(str(error)) from None
        if path == PurePosixPath("/"):
            raise DevelopmentEnvironmentError(f"development resource {item.name} must not be /")
        for other in resolved:
            if _overlaps(path, other.path):
                raise DevelopmentEnvironmentError(
                    f"development resources {other.name} ({other.path}) and {item.name} ({path}) overlap")
        resolved.append(ResolvedResource(item.name, item.resource_class, item.path_from, path))
    paths = {item.name: item.path for item in resolved}
    for name, value in declaration.agent_only:
        if value.startswith("/") and WORK_PLACEHOLDER not in value and any(
                PurePosixPath(value) == path or path in PurePosixPath(value).parents for path in paths.values()):
            raise DevelopmentEnvironmentError(
                f"agent_only {name} names a declared resource; a value that names a store is a selector "
                "and belongs in shared")
    shared = tuple((name, _substitute(value, paths)) for name, value in declaration.shared)
    path_prepend = tuple(_substitute(entry, paths) for entry in declaration.path_prepend)
    checks = check_store_selection(shared, path_prepend, launch_environment)
    failed = [check.describe() for check in checks if not check.outcome.passed]
    if failed:
        raise DevelopmentEnvironmentError(
            "store selection differs from the launch environment the gates inherit: " + "; ".join(failed))
    return DevelopmentPlan(
        phase=phase, resources=tuple(resolved), path_prepend=path_prepend, shared=shared,
        agent_only=declaration.agent_only, checks=checks,
        work_area_budget_mib=declaration.work_area_budget_mib,
        work_area_budget_files=declaration.work_area_budget_files,
    )


def development_record(
    plan: DevelopmentPlan, identities: Mapping[PurePosixPath, Mapping[str, object]] | None = None,
) -> dict[str, object]:
    """The invocation record's development part (I-8): names, classes,
    resolved paths, identity facts and check outcomes -- never a variable
    value."""
    identities = identities or {}
    return {
        "phase": plan.phase,
        "resources": [
            {"name": item.name, "class": item.resource_class.value, "path_from": item.path_from,
             "path": str(item.path),
             **({"identity": dict(identities[item.path])} if item.path in identities else {})}
            for item in plan.resources],
        "path_prepend": list(plan.path_prepend),
        "shared": [name for name, _ in plan.shared],
        "agent_only": [name for name, _ in plan.agent_only],
        "store_selection": [
            {"kind": check.kind, "name": check.name, "outcome": check.outcome.value} for check in plan.checks],
    }
