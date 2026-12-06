"""Bind live host authority to the governed read, Link and Function gates.

The host declares which exact definitions, field operations and directed Link
edges a session may use. For one read request the authority service reads one
consistent live grant snapshot through the host policy boundary and exposes
only the narrow principals, read grants and field policies the existing gates
consume. Nothing here caches a grant, accepts an identity from a caller or
turns a ref/cursor into authority.

A field operation is granted only when the live snapshot contains both the
operation tuple and, for an operation that names fields, the exact field tuple.
A Link edge is a separate tuple from its target definition, so authority over
one node or edge never implies another. A Function call has its own tuple and
its dependency reads are checked again for every operation inside the call.
Metadata inspection is a separate operation over one exact definition and its
named fields/members; read, Link and Function grants never imply it, and it
never implies a read grant.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from types import MappingProxyType
from typing import cast, final

from codology.host.authority.policy import HostGrantSnapshot, HostPolicyAuthority, PolicyRefused
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadGrant
from codology.read.query_policy import QUERY_OPERATIONS, QueryPolicy

READ_OPERATION = "query"
READ_ACTION = "read"
EDGE_OPERATION = "edge"
FUNCTION_OPERATION = "function"
FUNCTION_ACTION = "invoke"
METADATA_OPERATION = "metadata"
METADATA_ACTION = "inspect"
FIELD_ACTION_PREFIX = "field:"
MEMBER_ACTION_PREFIX = "member:"
MAX_TEXT_LENGTH = 256


class HostReadAuthorityError(Exception):
    """The host read configuration or live grant snapshot is unusable."""


def _text(value: object, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_TEXT_LENGTH
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ValueError(f"{label} must be one bounded, explicit value.")
    return value


def _scopes(value: object, label: str) -> tuple[str, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise TypeError(f"{label} must be a sequence of scope names.")
    scopes = tuple(_text(scope, label) for scope in cast(Sequence[object], value))
    if not scopes or len(set(scopes)) != len(scopes):
        raise ValueError(f"{label} must hold distinct, explicit scope names.")
    return scopes


def _key(value: object, label: str) -> DefinitionKey:
    if type(value) is not DefinitionKey:
        raise TypeError(f"{label} must be a version-explicit DefinitionKey.")
    return value


def _metadata_field_action(name: object) -> str:
    return _text(f"{FIELD_ACTION_PREFIX}{_text(name, 'field name')}", "field action")


def _metadata_member_action(member: object) -> str:
    key = _key(member, "member")
    return _text(f"{MEMBER_ACTION_PREFIX}{key.identity}@{key.version}", "member action")


@dataclass(frozen=True, slots=True)
class HostReadResource:
    """One exact definition and the field operations the host may grant."""

    definition: DefinitionKey
    read_permission: str
    scopes: tuple[str, ...]
    operations: frozenset[str]
    fields: Mapping[str, tuple[str, ...]]

    def __post_init__(self) -> None:
        _key(self.definition, "definition")
        _text(self.read_permission, "read_permission")
        scopes = _scopes(self.scopes, "scopes")
        raw_operations = cast(frozenset[object], cast(object, self.operations))
        if not isinstance(cast(object, raw_operations), frozenset) or any(
            not isinstance(operation, str) for operation in raw_operations
        ):
            raise TypeError("operations must be a frozenset of operation names.")
        operations = frozenset(cast(frozenset[str], raw_operations))
        if not operations <= QUERY_OPERATIONS:
            raise ValueError("operations must name supported query operations.")
        if not isinstance(cast(object, self.fields), Mapping):
            raise TypeError("fields must map operations to field names.")
        fields: dict[str, tuple[str, ...]] = {}
        for raw_operation, raw_names in self.fields.items():
            operation = _text(raw_operation, "field operation")
            if operation not in operations:
                raise ValueError("a field operation must also be granted.")
            names = tuple(_text(name, "field name") for name in raw_names)
            if len(set(names)) != len(names):
                raise ValueError("field names must be distinct.")
            fields[operation] = names
        object.__setattr__(self, "scopes", scopes)
        object.__setattr__(self, "operations", operations)
        object.__setattr__(self, "fields", MappingProxyType(fields))


@dataclass(frozen=True, slots=True)
class HostLinkGrant:
    """One exact directed Link edge and the scopes that may traverse it."""

    source: DefinitionKey
    name: str
    target: DefinitionKey
    scopes: tuple[str, ...]

    def __post_init__(self) -> None:
        _key(self.source, "source")
        _text(self.name, "name")
        _key(self.target, "target")
        object.__setattr__(self, "scopes", _scopes(self.scopes, "scopes"))


@dataclass(frozen=True, slots=True)
class HostFunctionGrant:
    """One exact Function revision, its invoke permission and scopes."""

    function: DefinitionKey
    permission: str
    scopes: tuple[str, ...]

    def __post_init__(self) -> None:
        _key(self.function, "function")
        _text(self.permission, "permission")
        object.__setattr__(self, "scopes", _scopes(self.scopes, "scopes"))


@dataclass(frozen=True, slots=True)
class HostMetadataGrant:
    """One exact metadata inspection grant for a declaration revision.

    Only the named fields and members are visible, and each of them needs its
    own live permission tuple; the root tuple alone reveals no inventory.
    """

    definition: DefinitionKey
    scopes: tuple[str, ...]
    fields: tuple[str, ...] = ()
    members: tuple[DefinitionKey, ...] = ()

    def __post_init__(self) -> None:
        _key(self.definition, "definition")
        scopes = _scopes(self.scopes, "scopes")
        fields = tuple(_text(name, "field") for name in self.fields)
        if len(set(fields)) != len(fields):
            raise ValueError("metadata field names must be distinct.")
        members = tuple(_key(member, "member") for member in self.members)
        if len(set(members)) != len(members):
            raise ValueError("metadata member keys must be distinct.")
        object.__setattr__(self, "scopes", scopes)
        object.__setattr__(self, "fields", fields)
        object.__setattr__(self, "members", members)


@dataclass(frozen=True, slots=True)
class HostReadAuthority:
    """Host-declared read resources, Link edges, Function and metadata grants."""

    resources: tuple[HostReadResource, ...]
    links: tuple[HostLinkGrant, ...]
    functions: tuple[HostFunctionGrant, ...] = ()
    metadata: tuple[HostMetadataGrant, ...] = ()

    def __post_init__(self) -> None:
        resources = tuple(self.resources)
        links = tuple(self.links)
        functions = tuple(self.functions)
        metadata = tuple(self.metadata)
        if any(type(resource) is not HostReadResource for resource in resources):
            raise TypeError("resources must hold HostReadResource values.")
        if any(type(link) is not HostLinkGrant for link in links):
            raise TypeError("links must hold HostLinkGrant values.")
        if any(type(function) is not HostFunctionGrant for function in functions):
            raise TypeError("functions must hold HostFunctionGrant values.")
        if any(type(grant) is not HostMetadataGrant for grant in metadata):
            raise TypeError("metadata must hold HostMetadataGrant values.")
        identities = tuple(resource.definition.identity for resource in resources)
        if len(set(identities)) != len(identities):
            raise ValueError("each definition may be declared once.")
        edges = tuple((link.source, link.name, link.target) for link in links)
        if len(set(edges)) != len(edges):
            raise ValueError("each directed Link edge may be declared once.")
        function_keys = tuple(function.function for function in functions)
        if len(set(function_keys)) != len(function_keys):
            raise ValueError("each Function may be declared once.")
        metadata_keys = tuple(grant.definition for grant in metadata)
        if len(set(metadata_keys)) != len(metadata_keys):
            raise ValueError("each definition may have one metadata grant.")
        object.__setattr__(self, "resources", resources)
        object.__setattr__(self, "links", links)
        object.__setattr__(self, "functions", functions)
        object.__setattr__(self, "metadata", metadata)

    def resource(self, definition: DefinitionKey) -> HostReadResource | None:
        """Return the exact declared resource for a definition, or ``None``."""
        if type(definition) is not DefinitionKey:
            return None
        for resource in self.resources:
            if resource.definition == definition:
                return resource
        return None

    def link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> HostLinkGrant | None:
        """Return the exact declared Link edge, or ``None``."""
        for edge in self.links:
            if edge.source == source and edge.name == name and edge.target == target:
                return edge
        return None

    def function(self, function: DefinitionKey) -> HostFunctionGrant | None:
        """Return the exact declared Function grant, or ``None``."""
        if type(function) is not DefinitionKey:
            return None
        for grant in self.functions:
            if grant.function == function:
                return grant
        return None

    def metadata_grant(self, definition: DefinitionKey) -> HostMetadataGrant | None:
        """Return the exact declared metadata grant, or ``None``."""
        if type(definition) is not DefinitionKey:
            return None
        for grant in self.metadata:
            if grant.definition == definition:
                return grant
        return None

    def snapshot(
        self,
        policy: HostPolicyAuthority,
        ticket: HostSession,
        *,
        child: object,
        channel: object,
        declared: Mapping[str, object],
        boundary: PrincipalBoundary,
    ) -> HostReadSnapshot:
        """Read one live grant snapshot after refusing caller-declared identity."""
        if not isinstance(cast(object, policy), HostPolicyAuthority) or not isinstance(
            cast(object, boundary), PrincipalBoundary
        ):
            raise TypeError("a host policy and principal boundary are required.")
        try:
            boundary.check_declared(declared)
            live = policy.snapshot(ticket, child=child, channel=channel)
        except PolicyRefused:
            raise
        except Exception:
            raise PolicyRefused("authority") from None
        return HostReadSnapshot(self, live)


@dataclass(frozen=True, slots=True)
class HostReadSnapshot:
    """One request-scoped live authority snapshot bound to a host read config."""

    config: HostReadAuthority
    live: HostGrantSnapshot

    def __post_init__(self) -> None:
        if not isinstance(cast(object, self.config), HostReadAuthority):
            raise TypeError("config must be HostReadAuthority.")
        if not isinstance(cast(object, self.live), HostGrantSnapshot):
            raise TypeError("live must be a HostGrantSnapshot.")

    def _permits(
        self, operation: str, definition: DefinitionKey, action: str, scopes: Sequence[str]
    ) -> bool:
        try:
            return all(
                self.live.permits(operation, definition.identity, action, scope) for scope in scopes
            )
        except Exception:
            return False

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None:
        """Return a live read grant for one exact declared definition."""
        resource = self.config.resource(definition)
        if resource is None or not self._permits(
            READ_OPERATION, definition, READ_ACTION, resource.scopes
        ):
            return None
        try:
            return ReadGrant(
                self.live.subject,
                definition,
                self.live.tenant,
                resource.scopes,
                resource.read_permission,
            )
        except (TypeError, ValueError):
            return None

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None:
        """Build a field policy from the live snapshot, never from cached grants."""
        resource = self.config.resource(definition)
        if resource is None or self.read_grant(definition) is None:
            return None
        operations: set[str] = set()
        fields: dict[str, frozenset[str]] = {}
        for operation in sorted(resource.operations):
            if not self._permits(operation, definition, operation, resource.scopes):
                continue
            operations.add(operation)
            names = tuple(
                name
                for name in resource.fields.get(operation, ())
                if self._permits(operation, definition, name, resource.scopes)
            )
            fields[operation] = frozenset(names)
        revision = sha256(
            dumps(
                [
                    [definition.identity, definition.version],
                    self.live.fingerprint(),
                    resource.read_permission,
                    list(resource.scopes),
                    sorted(operations),
                    {operation: sorted(names) for operation, names in fields.items()},
                ],
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        ).hexdigest()
        try:
            return QueryPolicy(
                definition,
                self.live.subject,
                self.live.tenant,
                frozenset(operations),
                fields,
                revision,
            )
        except (TypeError, ValueError):
            return None

    def principal(
        self,
        definitions: Sequence[DefinitionKey],
        *,
        extra_permissions: Sequence[str] = (),
    ) -> Principal | None:
        """Build one principal whose permissions cover every node read grant."""
        permissions = set(extra_permissions)
        try:
            for definition in tuple(definitions):
                grant = self.read_grant(definition)
                if grant is None:
                    return None
                permissions.add(grant.permission)
            return Principal(self.live.subject, self.live.tenant, frozenset(permissions))
        except (TypeError, ValueError):
            return None

    def permits_definition(self, definition: DefinitionKey) -> bool:
        """Whether this snapshot grants the exact definition read currently."""
        return self.read_grant(definition) is not None

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        """Whether this snapshot grants the exact directed edge and target read."""
        edge = self.config.link(source, name, target)
        if edge is None:
            return False
        if not self._permits(EDGE_OPERATION, source, name, edge.scopes):
            return False
        return self.permits_definition(target)

    def function_grant(self, function: DefinitionKey) -> HostFunctionGrant | None:
        """Return the declared Function grant if the live snapshot permits it."""
        grant = self.config.function(function)
        if grant is None:
            return None
        if not self._permits(FUNCTION_OPERATION, function, FUNCTION_ACTION, grant.scopes):
            return None
        return grant

    def _metadata_permits(self, definition: DefinitionKey, action: str) -> bool:
        grant = self.config.metadata_grant(definition)
        if grant is None:
            return False
        return self._permits(METADATA_OPERATION, definition, action, grant.scopes)

    def permits_metadata(self, definition: DefinitionKey) -> bool:
        """Whether the exact definition's metadata is currently inspectable."""
        return self._metadata_permits(definition, METADATA_ACTION)

    def permits_metadata_field(self, definition: DefinitionKey, name: str) -> bool:
        """Whether one exact declared metadata field is currently visible."""
        grant = self.config.metadata_grant(definition)
        if grant is None or name not in grant.fields:
            return False
        return self._metadata_permits(definition, _metadata_field_action(name))

    def permits_metadata_member(self, definition: DefinitionKey, member: DefinitionKey) -> bool:
        """Whether one exact declared member is currently visible."""
        grant = self.config.metadata_grant(definition)
        if grant is None or member not in grant.members:
            return False
        return self._metadata_permits(definition, _metadata_member_action(member))

    def function_principal(
        self, function: DefinitionKey, *, dependencies: Sequence[DefinitionKey]
    ) -> Principal | None:
        """Build the call principal from live Function and dependency grants."""
        grant = self.function_grant(function)
        if grant is None:
            return None
        principal = self.principal(dependencies, extra_permissions=(grant.permission,))
        if principal is None or grant.permission not in principal.permissions:
            return None
        return principal


@final
class HostFunctionReadAuthority:
    """Live Function read authority that re-reads the host source per operation."""

    __slots__ = (
        "_policy",
        "_ticket",
        "_child",
        "_channel",
        "_config",
        "_dependencies",
        "_boundary",
    )

    def __init__(
        self,
        policy: HostPolicyAuthority,
        ticket: HostSession,
        *,
        child: object,
        channel: object,
        config: HostReadAuthority,
        dependencies: Sequence[DefinitionKey],
    ) -> None:
        if not isinstance(cast(object, policy), HostPolicyAuthority):
            raise TypeError("a host policy authority is required.")
        if not isinstance(cast(object, config), HostReadAuthority):
            raise TypeError("a host read authority is required.")
        checked = tuple(dependencies)
        if any(type(definition) is not DefinitionKey for definition in checked):
            raise TypeError("dependencies must be exact DefinitionKeys.")
        self._policy = policy
        self._ticket = ticket
        self._child = child
        self._channel = channel
        self._config = config
        self._dependencies = frozenset(checked)
        self._boundary = PrincipalBoundary(policy)

    def _snapshot(self) -> HostReadSnapshot:
        return self._config.snapshot(
            self._policy,
            self._ticket,
            child=self._child,
            channel=self._channel,
            declared={},
            boundary=self._boundary,
        )

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None:
        """Return a live read grant for one declared dependency."""
        if definition not in self._dependencies:
            return None
        try:
            return self._snapshot().read_grant(definition)
        except Exception:
            return None

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None:
        """Return a live field policy for one declared dependency."""
        if definition not in self._dependencies:
            return None
        try:
            return self._snapshot().query_policy(definition)
        except Exception:
            return None

    def permits_definition(self, definition: DefinitionKey) -> bool:
        """Whether the exact dependency definition is currently readable."""
        if definition not in self._dependencies:
            return False
        try:
            return self._snapshot().permits_definition(definition)
        except Exception:
            return False

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        """Whether the exact directed Link edge is currently traversable."""
        try:
            return self._snapshot().permits_link(source, name, target)
        except Exception:
            return False


__all__ = [
    "EDGE_OPERATION",
    "FUNCTION_ACTION",
    "FUNCTION_OPERATION",
    "HostFunctionGrant",
    "HostFunctionReadAuthority",
    "HostLinkGrant",
    "HostMetadataGrant",
    "METADATA_ACTION",
    "METADATA_OPERATION",
    "HostReadAuthority",
    "HostReadAuthorityError",
    "HostReadResource",
    "HostReadSnapshot",
    "READ_ACTION",
    "READ_OPERATION",
]
