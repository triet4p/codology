"""Binding surface for an external read adapter.

The host declares one exact published snapshot, one physical mapping per
resource (a pinned value codec plus the system columns and declared links),
an explicit narrow capability selection and a mapping version, then passes
them with an explicit adapter factory to :func:`bind_external_adapter`.
The SDK checks the declaration against the snapshot and the selection
against the factory's provider before any business read runs, and hands
back a bound object whose every operation rechecks the selected capability
before touching a row.

There is deliberately no registry and no environment lookup on this
surface: the factory is an explicit argument, called once, and may close
over whatever transport the host owns. (Selecting an installed plugin
distribution by pinned metadata is a separate host act through
``codology.plugins``; it does not change this binding surface.) The
surface is read-only by construction — the capability vocabulary has no
write member, and the read-engine view handed to
planning exposes mapped resources and scoped resolution only, never a
transaction opener.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Protocol, cast

from codology.adapters.value_codec import CODEC_REVISION, ValueCodec
from codology.model.snapshot import DefinitionKey, Snapshot, UnknownDefinition
from codology.read.link_plan import LinkRouteAuthority, LinkRoutePlan
from codology.read.link_traversal import (
    LinkNodeLifecycleProof,
    LinkTraversalAdapter,
    LinkTraversalLimits,
    LinkTraversalObserver,
    LinkTraversalResult,
    execute_link_route,
)
from codology.read.query import (
    LinkBinding,
    Principal,
    QueryPage,
    QueryRequest,
    QueryRow,
    ReadGrant,
    VersionedRef,
)
from codology.read.query_policy import QueryPolicy

if TYPE_CHECKING:
    from codology.actions.ports import ReadEngineProvider

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_BINDING_SEAL = object()

_ALL_CAPABILITIES = frozenset({"query", "link"})


class AdapterBindingError(ValueError):
    """An external read binding cannot be established or used as declared."""


class InvalidAdapterRequest(AdapterBindingError):
    """The host declaration or factory argument is malformed."""


class AdapterMappingRefused(AdapterBindingError):
    """The declared mapping does not match the published snapshot or itself."""


class AdapterCapabilityRefused(AdapterBindingError):
    """A required read capability was not selected or is not provided."""


class ReadCapability(StrEnum):
    """The narrow read capabilities a host may explicitly select.

    ``QUERY`` covers typed fetch and scoped reference resolution under a
    live grant. ``LINK`` covers governed traversal of declared links and
    additionally requires ``QUERY``. No write member exists.
    """

    QUERY = "query"
    LINK = "link"


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidAdapterRequest(f"{label} must be a non-empty string.")
    return value


def _identifier(value: object, label: str) -> str:
    text = _text(value, label)
    if not _IDENTIFIER.fullmatch(text):
        raise InvalidAdapterRequest(f"{label} must be a plain SQL identifier; got {text!r}.")
    return text


@dataclass(frozen=True, slots=True)
class AdapterResource:
    """One exact definition version mapped onto one physical source.

    The codec pins the definition version, the codec revision, each field's
    logical type and validator, and each field's physical column. The four
    system columns are declared explicitly and must stay distinct from one
    another and from every codec column. Links are physical mapping claims
    for declared links; they are never inferred from a bare foreign key.
    """

    codec: ValueCodec
    key_column: str
    tenant_column: str
    scope_column: str
    revision_column: str
    links: tuple[LinkBinding, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.codec), ValueCodec):
            raise InvalidAdapterRequest("a resource needs a host-pinned ValueCodec.")
        names = (
            _identifier(self.key_column, "key_column"),
            _identifier(self.tenant_column, "tenant_column"),
            _identifier(self.scope_column, "scope_column"),
            _identifier(self.revision_column, "revision_column"),
        )
        if len(set(names)) != len(names):
            raise InvalidAdapterRequest("a resource's system columns must be distinct.")
        if set(names) & set(self.codec.columns.values()):
            raise InvalidAdapterRequest("a system column must not reuse a codec physical column.")
        links = tuple(self.links)
        seen: set[str] = set()
        for link in links:
            if not isinstance(cast(object, link), LinkBinding):
                raise InvalidAdapterRequest("resource links must be LinkBinding instances.")
            if link.name in seen:
                raise InvalidAdapterRequest(
                    f"link {link.name!r} is mapped twice on {self.definition.identity!r}."
                )
            seen.add(link.name)
        object.__setattr__(self, "key_column", names[0])
        object.__setattr__(self, "tenant_column", names[1])
        object.__setattr__(self, "scope_column", names[2])
        object.__setattr__(self, "revision_column", names[3])
        object.__setattr__(self, "links", links)

    @property
    def definition(self) -> DefinitionKey:
        return self.codec.definition

    @property
    def table(self) -> str:
        return self.codec.table

    @property
    def columns(self) -> tuple[str, ...]:
        """The logical field names this mapping declares for the definition."""
        return tuple(self.codec.fields)


@dataclass(frozen=True, slots=True)
class AdapterBindingRequest:
    """The complete host declaration accepted by :func:`bind_external_adapter`.

    Shape is checked here; agreement with the published snapshot, link
    targets and capability prerequisites is checked at bind time, before
    the factory is called.
    """

    snapshot: Snapshot
    resources: tuple[AdapterResource, ...]
    capabilities: frozenset[ReadCapability]
    mapping_version: str

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.snapshot), Snapshot):
            raise InvalidAdapterRequest("a binding needs a published snapshot.")
        resources = tuple(self.resources)
        if not resources:
            raise InvalidAdapterRequest("a binding needs at least one mapped resource.")
        seen_definitions: set[DefinitionKey] = set()
        seen_tables: set[str] = set()
        for resource in resources:
            if not isinstance(cast(object, resource), AdapterResource):
                raise InvalidAdapterRequest("resources must be AdapterResource instances.")
            if resource.definition in seen_definitions or resource.table in seen_tables:
                raise InvalidAdapterRequest("a definition or physical table is mapped twice.")
            seen_definitions.add(resource.definition)
            seen_tables.add(resource.table)
        object.__setattr__(self, "resources", resources)
        capabilities = frozenset(self.capabilities)
        for capability in capabilities:
            if capability not in _ALL_CAPABILITIES or not isinstance(
                cast(object, capability), ReadCapability
            ):
                raise InvalidAdapterRequest("an unknown capability was selected.")
        if not capabilities:
            raise InvalidAdapterRequest("at least one capability must be selected.")
        object.__setattr__(self, "capabilities", capabilities)
        object.__setattr__(self, "mapping_version", _text(self.mapping_version, "mapping_version"))


class ExternalReadProvider(Protocol):
    """The read port an adapter factory returns for the QUERY capability."""

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        """Return only rows allowed by the request's grant, typed by the codec."""
        ...

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        """Resolve an issued reference only under its issuing grant."""
        ...


class AdapterFactory(Protocol):
    """Builds a read provider from the host's explicit binding request.

    Called exactly once per bind, after the declaration preflight passes.
    The factory may close over host-owned transport; the SDK reads no
    environment and supplies no endpoint, role or credential default.
    """

    def __call__(self, request: AdapterBindingRequest) -> ExternalReadProvider: ...


def _published(snapshot: Snapshot, definition: DefinitionKey, label: str) -> None:
    try:
        snapshot.lookup(definition.identity, definition.version)
    except UnknownDefinition:
        raise AdapterMappingRefused(
            f"{label} {definition.identity!r}@{definition.version!r} is not in the "
            "published snapshot."
        ) from None


def _preflight(request: AdapterBindingRequest) -> None:
    """Refuse drift and unmet prerequisites before the factory is called."""
    mapped = {resource.definition for resource in request.resources}
    for resource in request.resources:
        _published(request.snapshot, resource.definition, "mapped definition")
        if resource.codec.revision != CODEC_REVISION:
            raise AdapterMappingRefused(
                f"resource {resource.definition.identity!r} pins codec revision "
                f"{resource.codec.revision!r}; expected {CODEC_REVISION!r}."
            )
        for link in resource.links:
            _published(request.snapshot, link.target, "link target")
            if link.target not in mapped:
                raise AdapterMappingRefused(
                    f"link {link.name!r} on {resource.definition.identity!r} targets "
                    f"{link.target.identity!r}@{link.target.version!r}, which is not a "
                    "mapped resource."
                )
    if ReadCapability.LINK in request.capabilities:
        if ReadCapability.QUERY not in request.capabilities:
            raise AdapterCapabilityRefused(
                "the link capability must also select the query capability."
            )
        if not any(resource.links for resource in request.resources):
            raise AdapterCapabilityRefused(
                "the link capability was selected but no resource declares a link."
            )


def _missing_methods(provider: object, names: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(name for name in names if not callable(getattr(provider, name, None)))


def bind_external_adapter(
    request: AdapterBindingRequest,
    factory: AdapterFactory | Callable[[AdapterBindingRequest], ExternalReadProvider],
) -> BoundExternalAdapter:
    """Bind an external read adapter from an explicit host declaration.

    Mapping drift and unmet capability prerequisites refuse during the
    preflight, before the factory runs. A selected capability the returned
    provider does not implement refuses at bind as well: selection is the
    host's explicit declaration and is never inferred from the provider.
    """
    if not isinstance(cast(object, request), AdapterBindingRequest):
        raise InvalidAdapterRequest("bind_external_adapter needs an AdapterBindingRequest.")
    if not callable(factory):
        raise InvalidAdapterRequest("bind_external_adapter needs a callable adapter factory.")
    _preflight(request)
    try:
        provider = factory(request)
    except Exception:
        raise AdapterBindingError(
            "the adapter factory refused to build a provider for this binding."
        ) from None
    if cast(object, provider) is None:
        raise InvalidAdapterRequest("the adapter factory returned no provider.")
    if ReadCapability.QUERY in request.capabilities:
        missing = _missing_methods(cast(object, provider), ("fetch", "resolve"))
        if missing:
            raise AdapterCapabilityRefused(
                "the query capability was selected but the provider does not implement: "
                + ", ".join(missing)
                + "."
            )
    if ReadCapability.LINK in request.capabilities:
        missing = _missing_methods(cast(object, provider), ("supports_route", "execute_route"))
        if missing:
            raise AdapterCapabilityRefused(
                "the link capability was selected but the provider does not implement: "
                + ", ".join(missing)
                + "."
            )
    return BoundExternalAdapter(request, provider, _seal=_BINDING_SEAL)


class _ExternalReadEngineView:
    """Mapped resources plus scoped resolution, and nothing else.

    Handed to planning a preview, this view structurally cannot open a
    writer transaction, claim a ledger key or reach the adapter's fetch
    and link executors.
    """

    __slots__ = ("_bound",)

    def __init__(self, bound: BoundExternalAdapter) -> None:
        self._bound = bound

    @property
    def resources(self) -> Mapping[str, AdapterResource]:
        return self._bound.resources

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        return self._bound.resolve(ref, grant)


class BoundExternalAdapter:
    """A bound external read adapter: selected capabilities only, rechecked.

    Implements the core read port (``fetch``) so the governed ``query``
    entry points run through this binding. ``close`` is idempotent and
    closes the factory-built provider when it exposes ``close``.
    """

    __slots__ = (
        "_closed",
        "_provider",
        "_request",
        "_resources_by_definition",
        "_resources_by_identity",
    )

    def __init__(
        self,
        request: AdapterBindingRequest,
        provider: ExternalReadProvider,
        _seal: object = None,
    ) -> None:
        if _seal is not _BINDING_SEAL:
            raise TypeError("bound adapters are issued by bind_external_adapter only.")
        self._request = request
        self._provider = provider
        self._closed = False
        self._resources_by_definition = MappingProxyType(
            {resource.definition: resource for resource in request.resources}
        )
        self._resources_by_identity = MappingProxyType(
            {resource.definition.identity: resource for resource in request.resources}
        )

    @property
    def request(self) -> AdapterBindingRequest:
        return self._request

    @property
    def capabilities(self) -> frozenset[ReadCapability]:
        return self._request.capabilities

    @property
    def resources(self) -> Mapping[str, AdapterResource]:
        """Mapped resources by exact definition identity."""
        return self._resources_by_identity

    @property
    def mapping_version(self) -> str:
        return self._request.mapping_version

    def require(self, capability: ReadCapability) -> None:
        """Refuse unless ``capability`` was explicitly selected for this binding."""
        if not isinstance(cast(object, capability), ReadCapability):
            raise TypeError("capability must be a ReadCapability member.")
        if self._closed:
            raise AdapterBindingError("the external adapter binding is closed.")
        if capability not in self._request.capabilities:
            raise AdapterCapabilityRefused(
                f"capability {capability.value!r} was not selected for this binding."
            )

    def _mapped(self, definition: DefinitionKey) -> AdapterResource:
        resource = self._resources_by_definition.get(definition)
        if resource is None:
            raise AdapterMappingRefused(
                f"definition {definition.identity!r}@{definition.version!r} is not mapped "
                "by this binding."
            )
        return resource

    def codec_for(self, definition: DefinitionKey) -> ValueCodec:
        """The pinned codec for one mapped definition; unmapped definitions refuse."""
        return self._mapped(definition).codec

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        """Delegate one authorized fetch after capability and mapping checks."""
        self.require(ReadCapability.QUERY)
        self._mapped(request.definition)
        return self._provider.fetch(request)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        """Delegate one scoped resolution after capability and mapping checks."""
        self.require(ReadCapability.QUERY)
        self._mapped(ref.definition)
        return self._provider.resolve(ref, grant)

    def execute_link_route[T](
        self,
        *,
        plan: LinkRoutePlan,
        principal: Principal,
        grants: Mapping[DefinitionKey, ReadGrant],
        policies: Mapping[DefinitionKey, QueryPolicy],
        target_type: type[T],
        authority: LinkRouteAuthority,
        limits: LinkTraversalLimits,
        observer: LinkTraversalObserver | None = None,
        lifecycle: LinkNodeLifecycleProof | None = None,
    ) -> LinkTraversalResult[T]:
        """Execute one governed Link route through the core executor.

        Refuses before the provider is touched when the link capability was
        not selected or a route endpoint is not mapped by this binding.
        """
        self.require(ReadCapability.LINK)
        self._mapped(plan.source)
        self._mapped(plan.target)
        return execute_link_route(
            adapter=cast(LinkTraversalAdapter, self._provider),
            plan=plan,
            principal=principal,
            grants=grants,
            policies=policies,
            target_type=target_type,
            authority=authority,
            limits=limits,
            observer=observer,
            lifecycle=lifecycle,
        )

    def read_engine_provider(self) -> ReadEngineProvider:
        """The read-only engine view: mapped resources and scoped resolution."""
        if self._closed:
            raise AdapterBindingError("the external adapter binding is closed.")
        return cast("ReadEngineProvider", _ExternalReadEngineView(self))

    def close(self) -> None:
        """Close the binding and the provider it owns; safe to call twice."""
        if self._closed:
            return
        self._closed = True
        close = getattr(cast(object, self._provider), "close", None)
        if callable(close):
            close()

    def __enter__(self) -> BoundExternalAdapter:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


__all__ = [
    "AdapterBindingError",
    "AdapterBindingRequest",
    "AdapterCapabilityRefused",
    "AdapterFactory",
    "AdapterMappingRefused",
    "AdapterResource",
    "BoundExternalAdapter",
    "ExternalReadProvider",
    "InvalidAdapterRequest",
    "ReadCapability",
    "bind_external_adapter",
]
