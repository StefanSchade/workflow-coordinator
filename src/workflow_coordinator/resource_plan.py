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
authentication path is a read-only `ResourceClass.CREDENTIAL` resource, never
a development resource (I-5).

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


def work_area_required(adapter: str, mode: str) -> bool:
    """Whether a launch of ``adapter`` under ``mode`` references a work area.

    Claude names it in its settings and its ``TMPDIR`` in both modes; Codex
    sees it as the ``/tmp/s`` bind, and its ``TMPDIR``, under ``bubblewrap``
    only. Codex under ``direct`` gets none: its temporary variables stay the
    launch environment's own (`compose_environment`)."""
    if adapter not in ADAPTER_KINDS:
        raise ResourcePlanError(f"unknown adapter kind: {adapter!r}")
    if mode not in BOUNDARY_MODES:
        raise ResourcePlanError(f"unrecognised boundary mode: {mode!r}")
    return adapter == CLAUDE_CLI or mode == BUBBLEWRAP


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
) -> ResourcePlan:
    """Describe one invocation's launch as a `ResourcePlan`; pure.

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
    rather than silently dropped; the authentication path is kept as the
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
    credentials = _host_paths(grant.readable_host_paths, what="authentication path")
    explicit = _host_paths(grant.provider_executable_paths, what="provider executable path")
    automatic = _host_paths(grant.provider_executable_automatic_paths, what="provider executable path")
    channel = None if grant.provider_channel is None else canonical_path(
        grant.provider_channel, what="provider channel")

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
            ("provider executables", explicit or automatic), ("provider state", state_area)) if present]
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
    placed: PurePosixPath | None = None
    if state_area is not None:
        for path in (repository, *credentials, *([] if scratch is None else [scratch]),
                     *([] if channel is None else [channel])):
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
# its shells, not only the consumer's tools.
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
    ReservedName("CLAUDE_CODE_*", ReservedClass.PROVIDER_OWNED, CLAUDE_CLI),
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


def validate_name(name: object) -> str:
    """``name`` if a consumer may declare it: the grammar
    ``[A-Z][A-Z0-9_]*`` and no reserved entry; else `EnvironmentNameError`.
    Nothing calls this for a consumer before S6."""
    if not isinstance(name, str) or not CONSUMER_NAME_GRAMMAR.fullmatch(name):
        raise EnvironmentNameError(f"environment name {name!r} does not match [A-Z][A-Z0-9_]*")
    entry = reserved_entry(name)
    if entry is not None:
        raise EnvironmentNameError(
            f"environment name {name} is reserved ({entry.reserved_class.value}: {entry.pattern})")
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
            raise EnvironmentNameError(
                f"{adapter} declares the reserved name {name} ({entry.reserved_class.value}: {entry.pattern})")
        if is_credential_name(name):
            raise EnvironmentNameError(f"{adapter} declares the credential-class name {name} (I-5)")
    return names


def validate_claude_extra_environment_names(names: object) -> tuple[str, ...]:
    """``names`` if valid as ``WFC_CLAUDE_EXTRA_ENV_NAMES`` entries, under the
    rule that predates S3 and is kept for compatibility: the portable
    grammar, no ``CLAUDE_CODE_*``, no scratch variable."""
    if not isinstance(names, tuple):
        raise EnvironmentNameError("Claude CLI extra environment names must be a tuple")
    for name in names:
        if (not isinstance(name, str) or not _ENVIRONMENT_NAME.fullmatch(name)
                or name.startswith("CLAUDE_CODE_") or name in SCRATCH_ENVIRONMENT_NAMES):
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
    consumer: tuple[tuple[str, str], ...] = (),
    provider_state: ProviderStateDeclaration | None = None,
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
    ``direct`` -- copies the launch environment's own instead. ``consumer`` is
    refused until S6 fills it. ``launch_environment`` is only read; the result
    shares no mutable object with it. Every inadmissible input is a
    `ResourcePlanError`."""
    if adapter not in ADAPTER_KINDS:
        raise ResourcePlanError(f"unknown adapter kind: {adapter!r}")
    if mode not in BOUNDARY_MODES:
        raise ResourcePlanError(f"unrecognised boundary mode: {mode!r}")
    if not isinstance(launch_environment, Mapping):
        raise ResourcePlanError("the launch environment must be a mapping")
    declared = validate_adapter_environment_names(adapter, declared_names)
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
    if consumer != ():
        raise ResourcePlanError("a consumer development environment is not admitted yet (slice S6)")
    if work_area_required(adapter, mode):
        if not isinstance(scratch, str):
            raise ResourcePlanError(f"a {adapter} launch under {mode} requires its scratch as a path string")
        canonical_path(scratch, what="scratch")
        if mode == BUBBLEWRAP and scratch != str(EXTERNAL_SCRATCH_DESTINATION):
            raise ResourcePlanError(
                f"under bubblewrap the scratch is {EXTERNAL_SCRATCH_DESTINATION}, not {scratch!r}")
    elif scratch is not None:
        raise ResourcePlanError(f"a {adapter} launch under {mode} references no scratch")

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
    for name, value in state_assignment:
        environment[name] = value
        sources.append((name, EnvironmentSource.PROVIDER_STATE))
    for name in extra:
        copy(name, EnvironmentSource.EXTRA_NAMES)
    assigned: tuple[tuple[str, str], ...] = state_assignment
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
