"""Per-request authority for query operations and logical fields.

A policy is a snapshot of the host's current authority for one principal and
one pinned definition. The host issues a fresh snapshot for every request; the
engine checks it before calling a read provider and binds the snapshot into the
cursor scope, so revoking an operation or field invalidates an outstanding
page cursor. Nothing here opens a database, refreshes authority, or names a
hidden field in a refusal.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from types import MappingProxyType
from typing import Protocol, cast

from codology.model.snapshot import DefinitionKey

QUERY_OPERATIONS = frozenset({"projection", "predicate", "order", "count", "cursor", "aggregate"})
_DENIAL = "the query is not authorized by current policy."


class QueryAuthority(Protocol):
    """Current per-request authority for operations and fields of a definition."""

    def permits(
        self, definition: DefinitionKey, operation: str, name: str | None = None
    ) -> bool: ...


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _sequence(value: object) -> Sequence[object] | None:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        return None
    return cast(Sequence[object], value)


def _mapping(value: object) -> Mapping[object, object] | None:
    if not isinstance(value, Mapping):
        return None
    return cast(Mapping[object, object], value)


@dataclass(frozen=True, slots=True)
class FieldQueryAuthority:
    """Treat a field-only authority as allowing every read operation.

    Field grants already cover projection, filter and sort; a definition-level
    read grant covers count and cursor on the same authorized set. This adapter
    keeps that existing contract when a governed projection path supplies only
    a field authority.
    """

    fields: object

    def permits(self, definition: DefinitionKey, operation: str, name: str | None = None) -> bool:
        if operation not in QUERY_OPERATIONS:
            return False
        if name is None:
            return True
        permits = getattr(self.fields, "permits", None)
        if not callable(permits):
            return False
        try:
            return permits(definition, name) is True
        except Exception:
            return False


@dataclass(frozen=True, slots=True)
class QueryPolicy:
    """Authorized operations and fields for one principal, tenant and definition."""

    definition: DefinitionKey
    principal: str
    tenant: str
    operations: frozenset[str]
    fields: Mapping[str, frozenset[str]]
    revision: str

    def __post_init__(self) -> None:
        if (
            not self.principal
            or not self.tenant
            or not self.revision
            or not self.operations <= QUERY_OPERATIONS
        ):
            raise PermissionError(_DENIAL)
        fields: dict[str, frozenset[str]] = {}
        for operation, names in self.fields.items():
            if operation not in QUERY_OPERATIONS or any(not _text(name) for name in names):
                raise PermissionError(_DENIAL)
            fields[operation] = names
        object.__setattr__(self, "fields", MappingProxyType(fields))

    def permits(self, operation: str, name: str | None = None) -> bool:
        """Answer only for an authorized operation and an explicitly named field."""
        if operation not in self.operations:
            return False
        if name is None:
            return True
        return name in self.fields.get(operation, ())

    def visible_fields(self, operation: str = "projection") -> tuple[str, ...]:
        """Names this policy allows for one operation; denied names are not listed."""
        if operation not in self.operations:
            return ()
        return tuple(sorted(self.fields.get(operation, ())))


def predicate_field_names(predicate: object) -> tuple[str, ...]:
    """Field names an outgoing predicate actually uses, without reading values."""
    if predicate is None:
        return ()
    field = _text(getattr(predicate, "field", None))
    if field is not None:
        return (field,)
    parts = getattr(predicate, "parts", None)
    if isinstance(parts, tuple):
        names: list[str] = []
        for part in cast(tuple[object, ...], parts):
            names.extend(predicate_field_names(part))
        return tuple(names)
    raise PermissionError(_DENIAL)


def issue_query_policy(
    authority: QueryAuthority | None,
    *,
    definition: DefinitionKey,
    principal: object,
    tenant: object,
    candidates: object,
) -> QueryPolicy:
    """Snapshot current authority, failing closed when a source is unavailable.

    ``candidates`` names the fields each operation would use. A field that is
    not granted is simply absent from the snapshot; the gate refuses a request
    that actually uses it. Operation grants are asked with no field name.
    """
    principal_name = _text(principal)
    tenant_name = _text(tenant)
    candidate_map = _mapping(candidates)
    if (
        authority is None
        or type(definition) is not DefinitionKey
        or principal_name is None
        or tenant_name is None
        or candidate_map is None
    ):
        raise PermissionError(_DENIAL)
    permits = getattr(authority, "permits", None)
    if not callable(permits):
        raise PermissionError(_DENIAL)

    granted: set[str] = set()
    allowed: dict[str, frozenset[str]] = {}
    for raw_operation, raw_names in candidate_map.items():
        operation = _text(raw_operation)
        names = _sequence(raw_names)
        if operation is None or operation not in QUERY_OPERATIONS or names is None:
            raise PermissionError(_DENIAL)
        try:
            operation_allowed = permits(definition, operation, None) is True
        except Exception:
            raise PermissionError(_DENIAL) from None
        if not operation_allowed:
            continue
        granted.add(operation)
        permitted: set[str] = set()
        for raw_name in names:
            name = _text(raw_name)
            if name is None:
                raise PermissionError(_DENIAL)
            try:
                if permits(definition, operation, name) is True:
                    permitted.add(name)
            except Exception:
                raise PermissionError(_DENIAL) from None
        allowed[operation] = frozenset(permitted)

    fingerprint = sha256(
        dumps(
            [
                [definition.identity, definition.version],
                principal_name,
                tenant_name,
                sorted(granted),
                {op: sorted(names) for op, names in allowed.items()},
            ],
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return QueryPolicy(
        definition, principal_name, tenant_name, frozenset(granted), allowed, fingerprint
    )


def authorize_query_policy(
    policy: QueryPolicy,
    *,
    principal: object,
    grant: object,
    definition: DefinitionKey,
    operations: object,
    fields: object,
) -> None:
    """Refuse a request whose operations or fields are outside the live policy."""
    requested = _sequence(operations)
    field_map = _mapping(fields)
    if (
        type(policy) is not QueryPolicy
        or type(definition) is not DefinitionKey
        or policy.definition != definition
        or getattr(grant, "definition", None) != definition
        or policy.principal != getattr(principal, "identity", None)
        or getattr(grant, "principal", None) != getattr(principal, "identity", None)
        or policy.tenant != getattr(principal, "tenant", None)
        or policy.tenant != getattr(grant, "tenant", None)
        or requested is None
        or field_map is None
    ):
        raise PermissionError(_DENIAL)
    for raw_operation in requested:
        operation = _text(raw_operation)
        if operation is None or not policy.permits(operation):
            raise PermissionError(_DENIAL)
    for raw_operation, raw_names in field_map.items():
        operation = _text(raw_operation)
        names = _sequence(raw_names)
        if operation is None or names is None or not policy.permits(operation):
            raise PermissionError(_DENIAL)
        for raw_name in names:
            name = _text(raw_name)
            if name is None or not policy.permits(operation, name):
                raise PermissionError(_DENIAL)


__all__ = [
    "QUERY_OPERATIONS",
    "FieldQueryAuthority",
    "QueryAuthority",
    "QueryPolicy",
    "authorize_query_policy",
    "issue_query_policy",
    "predicate_field_names",
]
