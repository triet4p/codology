"""Portable contract for one whole-set read over an exact Composition.

A whole-set read evaluates one logical request over every exact member of a
version-pinned structural Composition. The host fixes, before any authority is
derived, each member's physical field mapping, value comparator, page bound and
provider capability. Those records describe a deployment; they are not grants.
The admission gate still reads one live host authority snapshot and checks
every member, field and operation, and only the resulting admitted request
reaches a provider.

The provider port carries a normalized logical request plus the approved
tenant/scope context of each member. It never carries SQL, a connection, a
collation, a caller-supplied grant or a row-level authorization decision.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from hashlib import sha256
from json import dumps
from types import MappingProxyType
from typing import Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    ActiveSetFilter,
    AllOf,
    Comparison,
    OrderBy,
    QueryPage,
    QueryPredicate,
)

_MAX_NAME_LENGTH = 256
_MAX_CURSOR_LENGTH = 4096


class SetReadCapability(StrEnum):
    """One provider capability a whole-set execution must claim."""

    PROJECTION = "projection"
    PREDICATE = "predicate"
    ORDER = "order"
    COUNT = "count"
    CURSOR = "cursor"
    READ_VIEW = "read_view"


class SetComparator(Protocol):
    """One exact typed comparator bound to a logical field.

    ``revision`` identifies the comparator implementation, ``logical_type`` is
    the exact logical type it orders, and ``compare`` returns a negative,
    zero or positive integer. The admission gate checks the declared type and
    revision before a provider may use the comparator.
    """

    revision: str
    logical_type: type[object]

    def compare(self, left: object, right: object) -> int: ...


def _text(value: object, label: str, maximum: int = _MAX_NAME_LENGTH) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or value != value.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ValueError(f"{label} must be one bounded, explicit value.")
    return value


def _key(value: object, label: str) -> DefinitionKey:
    if type(value) is not DefinitionKey:
        raise TypeError(f"{label} must be a version-explicit DefinitionKey.")
    return value


def _type_id(value: type[object]) -> str:
    return f"{value.__module__}.{value.__qualname__}"


@dataclass(frozen=True, slots=True)
class SetFieldBinding:
    """One contract field's physical column, exact type and value comparator."""

    column: str
    logical_type: type[object]
    unit: str | None
    comparator: SetComparator | None

    def __post_init__(self) -> None:
        column = _text(self.column, "column")
        if not isinstance(cast(object, self.logical_type), type):
            raise TypeError("logical_type must be a class.")
        if self.unit is not None:
            _text(self.unit, "unit")
        if self.comparator is not None:
            revision = getattr(self.comparator, "revision", None)
            logical_type = getattr(self.comparator, "logical_type", None)
            compare = getattr(self.comparator, "compare", None)
            if (
                not isinstance(revision, str)
                or not revision
                or len(revision) > _MAX_NAME_LENGTH
                or not isinstance(logical_type, type)
                or not callable(compare)
            ):
                raise TypeError(
                    "a comparator must declare a bounded revision, an exact logical type "
                    "and compare()."
                )
        object.__setattr__(self, "column", column)


@dataclass(frozen=True, slots=True)
class SetBounds:
    """The provider's declared maximum page size for one member."""

    max_limit: int

    def __post_init__(self) -> None:
        if type(self.max_limit) is not int or self.max_limit < 1:
            raise ValueError("max_limit must be a positive integer.")


@dataclass(frozen=True, slots=True)
class SetMemberBinding:
    """The host-fixed read binding of one exact concrete member.

    ``revision`` seals the record: the admission gate recomputes the digest
    from the definition, contract, field bindings, bounds and capabilities.
    A changed column, type, unit, comparator, bound or capability with the old
    revision is refused as drift before any provider work.
    """

    definition: DefinitionKey
    contract: DefinitionKey
    fields: Mapping[str, SetFieldBinding]
    bounds: SetBounds | None
    capabilities: frozenset[SetReadCapability]
    revision: str

    def __post_init__(self) -> None:
        _key(self.definition, "definition")
        _key(self.contract, "contract")
        raw_fields = cast(object, self.fields)
        if not isinstance(raw_fields, Mapping):
            raise TypeError("fields must map contract field names to bindings.")
        fields: dict[str, SetFieldBinding] = {}
        for raw_name, raw_binding in cast(Mapping[object, object], raw_fields).items():
            name = _text(raw_name, "field name")
            if type(raw_binding) is not SetFieldBinding:
                raise TypeError("every field binding must be a SetFieldBinding.")
            fields[name] = raw_binding
        if self.bounds is not None and type(self.bounds) is not SetBounds:
            raise TypeError("bounds must be a SetBounds or None.")
        raw_capabilities = cast(object, self.capabilities)
        if not isinstance(raw_capabilities, frozenset):
            raise TypeError("capabilities must be a frozenset of SetReadCapability values.")
        capabilities: set[SetReadCapability] = set()
        for capability in cast(frozenset[object], raw_capabilities):
            if not isinstance(capability, SetReadCapability):
                raise TypeError("capabilities must name declared read capabilities.")
            capabilities.add(capability)
        object.__setattr__(self, "fields", MappingProxyType(fields))
        object.__setattr__(self, "capabilities", frozenset(capabilities))

    @classmethod
    def seal(
        cls,
        *,
        definition: DefinitionKey,
        contract: DefinitionKey,
        fields: Mapping[str, SetFieldBinding],
        bounds: SetBounds | None,
        capabilities: Sequence[SetReadCapability],
    ) -> SetMemberBinding:
        """Build one binding and compute the revision that seals its content."""
        binding = cls(
            _key(definition, "definition"),
            _key(contract, "contract"),
            fields,
            bounds,
            frozenset(capabilities),
            "",
        )
        return replace(binding, revision=member_binding_digest(binding))


def _comparator_document(comparator: SetComparator | None) -> object:
    if comparator is None:
        return None
    revision = getattr(comparator, "revision", None)
    logical_type = getattr(comparator, "logical_type", None)
    if not isinstance(revision, str) or not isinstance(logical_type, type):
        return None
    return [revision, _type_id(logical_type)]


def member_binding_digest(binding: SetMemberBinding) -> str:
    """Digest every fact one member binding declares, excluding its revision."""
    document = [
        [binding.definition.identity, binding.definition.version],
        [binding.contract.identity, binding.contract.version],
        [
            [
                name,
                field.column,
                _type_id(field.logical_type),
                field.unit,
                _comparator_document(field.comparator),
            ]
            for name, field in sorted(binding.fields.items())
        ],
        None if binding.bounds is None else binding.bounds.max_limit,
        sorted(capability.value for capability in binding.capabilities),
    ]
    payload = dumps(document, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SetReadDeployment:
    """Host-fixed read bindings for the concrete members of one contract."""

    contract: DefinitionKey
    members: tuple[SetMemberBinding, ...]

    def __post_init__(self) -> None:
        _key(self.contract, "contract")
        members = tuple(self.members)
        if any(type(member) is not SetMemberBinding for member in members):
            raise TypeError("members must hold SetMemberBinding values.")
        definitions = tuple(member.definition for member in members)
        if len(set(definitions)) != len(definitions):
            raise ValueError("each member definition may be bound once.")
        object.__setattr__(self, "members", members)

    def member(self, definition: DefinitionKey) -> SetMemberBinding | None:
        """Return the exact bound member, or ``None``."""
        if type(definition) is not DefinitionKey:
            return None
        for member in self.members:
            if member.definition == definition:
                return member
        return None


@dataclass(frozen=True, slots=True)
class SetReadRequest:
    """One normalized logical whole-set request, before authority is checked."""

    projection: tuple[str, ...]
    order: OrderBy
    predicate: QueryPredicate | None = None
    limit: int = 20
    count_requested: bool = False
    cursor: str | None = None

    def __post_init__(self) -> None:
        raw = cast(object, self.projection)
        if isinstance(raw, str | bytes) or not isinstance(raw, Sequence):
            raise TypeError("projection must be a sequence of field names.")
        projection = tuple(cast(Sequence[object], raw))
        if not projection:
            raise ValueError("projection must select at least one contract field.")
        names = tuple(_text(name, "projection field") for name in projection)
        if len(set(names)) != len(names):
            raise ValueError("projection fields must be distinct.")
        if type(self.order) is not OrderBy:
            raise TypeError("order must be an OrderBy.")
        if self.predicate is not None and type(self.predicate) not in (Comparison, AllOf):
            raise TypeError("predicate must be a supported comparison tree.")
        if type(self.limit) is not int or self.limit < 1:
            raise ValueError("limit must be a positive integer.")
        if type(self.count_requested) is not bool:
            raise TypeError("count_requested must be a boolean.")
        if self.cursor is not None:
            cursor = _text(self.cursor, "cursor", _MAX_CURSOR_LENGTH)
            object.__setattr__(self, "cursor", cursor)
        object.__setattr__(self, "projection", names)


@dataclass(frozen=True, slots=True)
class AdmittedMember:
    """One member whose authority, mapping and capability were preflighted.

    Only the approved tenant/scope context crosses the port; the live grant
    and field policy remain inside the admission gate.
    """

    definition: DefinitionKey
    tenant: str
    scopes: tuple[str, ...]
    policy_revision: str
    mapping_revision: str
    order_comparator: SetComparator
    bounds: SetBounds
    capabilities: frozenset[SetReadCapability]
    active_set: ActiveSetFilter | None = None

    def __post_init__(self) -> None:
        _key(self.definition, "definition")
        if not self.tenant or not self.scopes or not self.policy_revision:
            raise ValueError("an admitted member needs tenant, scope and policy revision.")
        if not self.mapping_revision:
            raise ValueError("an admitted member needs a sealed mapping revision.")
        if self.active_set is not None and type(self.active_set) is not ActiveSetFilter:
            raise TypeError("the active set must be a host lifecycle claim.")

    def document(self) -> object:
        """Canonical facts that bind continuation to this member decision."""
        comparator = self.order_comparator
        logical_type = getattr(comparator, "logical_type", None)
        return [
            [self.definition.identity, self.definition.version],
            self.tenant,
            list(self.scopes),
            self.policy_revision,
            self.mapping_revision,
            [
                getattr(comparator, "revision", None),
                _type_id(logical_type) if isinstance(logical_type, type) else "",
            ],
            self.bounds.max_limit,
            sorted(capability.value for capability in self.capabilities),
            None if self.active_set is None else list(self.active_set.scope()),
        ]


@dataclass(frozen=True, slots=True)
class AdmittedSetRead:
    """The complete, already-authorized whole-set request handed to a provider."""

    contract: DefinitionKey
    root: DefinitionKey
    closure: str
    members: tuple[AdmittedMember, ...]
    principal: str
    tenant: str
    request: SetReadRequest
    authority_revision: str
    revision: str

    def __post_init__(self) -> None:
        _key(self.contract, "contract")
        _key(self.root, "root")
        if not self.closure or not self.principal or not self.tenant or not self.revision:
            raise ValueError("an admitted request needs closure, principal, tenant and revision.")
        members = tuple(self.members)
        if not members or any(type(member) is not AdmittedMember for member in members):
            raise TypeError("members must hold at least one AdmittedMember.")
        if type(self.request) is not SetReadRequest:
            raise TypeError("request must be a SetReadRequest.")
        object.__setattr__(self, "members", members)


class SetReadProvider(Protocol):
    """Core-owned whole-set read port.

    ``fetch`` executes exactly the admitted request over every admitted member
    in one logical operation. It must not widen, shrink or re-authorize the
    member set, decide authorization row by row, or return a partial page,
    count or cursor after a refusal or failure.
    """

    def fetch(self, request: AdmittedSetRead) -> QueryPage[object]:
        """Return the authorized page, optional filtered count and continuation."""
        ...


__all__ = [
    "AdmittedMember",
    "AdmittedSetRead",
    "SetBounds",
    "SetComparator",
    "SetFieldBinding",
    "SetMemberBinding",
    "SetReadCapability",
    "SetReadDeployment",
    "SetReadProvider",
    "SetReadRequest",
    "member_binding_digest",
]
