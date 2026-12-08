"""Engine read boundary: authorize a query, push it down, then paginate and count.

A consumer never reads rows from an adapter directly. The engine checks the
principal's live read grant, accepts only a small predicate language with a
provable pushdown, and binds each cursor to the authorized query context. Rows
and counts are produced by the adapter from the same filtered set; the engine
adds no silent postfilter and exposes no unfiltered count.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import Literal, Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from codology.money import MinorMoney
from codology.read.query_policy import (
    QueryPolicy,
    authorize_query_policy,
    predicate_field_names,
)

CompareOp = Literal["==", "!=", ">", ">=", "<", "<="]
Direction = Literal["asc", "desc"]
TraversalKind = Literal["navigable", "internal"]

_COMPARE_OPS = frozenset({"==", "!=", ">", ">=", "<", "<="})
_EQUALITY_OPS = frozenset({"==", "!="})

_DIRECTIONS = frozenset({"asc", "desc"})

ACTIVE_SET_TABLE = "codology_host_key_registry"
ACTIVE_SET_DEFINITION_COLUMN = "definition_identity"
ACTIVE_SET_TENANT_COLUMN = "tenant"
ACTIVE_SET_KEY_COLUMN = "canonical_key"
ACTIVE_SET_STATE_COLUMN = "state"
ACTIVE_SET_KNOWN_STATES = ("active", "retired", "purged")


@dataclass(frozen=True, slots=True)
class ActiveSetFilter:
    """A host claim the adapter must push into the whole candidate set.

    The claim names the shared lifecycle table and the exact storage whose
    evidence it carries. It is not authority by itself: the adapter still
    checks the storage binding and refuses any row whose lifecycle state is
    missing or unrecognized.
    """

    definition_identity: str
    state_table: str
    definition_column: str
    tenant_column: str
    key_column: str
    state_column: str
    active_state: str
    known_states: tuple[str, ...]
    storage: object

    def __post_init__(self) -> None:
        for label, name in (
            ("definition identity", self.definition_identity),
            ("state table", self.state_table),
            ("definition column", self.definition_column),
            ("tenant column", self.tenant_column),
            ("key column", self.key_column),
            ("state column", self.state_column),
            ("active state", self.active_state),
        ):
            if type(name) is not str or not name.strip():
                raise ActiveSetUnavailable(f"the active set claim has no {label}.")
        if (
            type(self.known_states) is not tuple
            or not self.known_states
            or any(type(state) is not str or not state for state in self.known_states)
            or self.active_state not in self.known_states
            or self.storage is None
        ):
            raise ActiveSetUnavailable("the active set claim is not usable.")

    def scope(self) -> tuple[object, ...]:
        """Cursor-bound identity of this claim; never carries row data."""
        return (
            self.definition_identity,
            self.state_table,
            self.definition_column,
            self.tenant_column,
            self.key_column,
            self.state_column,
            self.active_state,
            self.known_states,
            str(self.storage),
        )


_TRAVERSALS = frozenset({"navigable", "internal"})
_AGGREGATE_OPERATIONS = frozenset({"count"})
_SYSTEM_FIELDS = frozenset({"id", "key", "version", "tenant", "scope"})

_ISSUANCE_KEY = secrets.token_bytes(32)


def _issuance_signature(
    definition: DefinitionKey, key: str, instance_version: int, seal: Issuance
) -> bytes:
    """Bind a ref's identity and provenance so in-process tampering voids issuance."""
    payload = json.dumps(
        [
            [definition.identity, definition.version],
            key,
            instance_version,
            seal.tenant,
            list(seal.scopes),
        ],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    return hmac.new(_ISSUANCE_KEY, payload, hashlib.sha256).digest()


class Issuance:
    """In-process provenance of an issued row or ref; never serialized.

    It records only the tenant and scope of the row behind the handle. It is
    not authority: resolve still re-checks the caller's live read grant.
    """

    __slots__ = ("tenant", "scopes")

    def __init__(self, tenant: str, scopes: tuple[str, ...]) -> None:
        self.tenant = tenant
        self.scopes = scopes


def issue_provenance(tenant: str, scopes: tuple[str, ...]) -> Issuance:
    """Bind an issued handle to the tenant and scope of its source row."""
    return Issuance(tenant, tuple(scopes))


def issued_provenance(handle: object) -> Issuance | None:
    """Return a handle's issuance provenance, or None for a caller-built handle."""
    seal = getattr(handle, "_seal", None)
    return seal if isinstance(seal, Issuance) else None


class UnsupportedSecureQuery(ValueError):
    """A query cannot be answered without leaking rows outside the policy."""


class ActiveSetUnavailable(UnsupportedSecureQuery):
    """The lifecycle proof for the candidate set cannot be established."""


class ReadDenied(PermissionError):
    """The principal does not hold the live read grant for this definition."""


class InvalidCursor(ValueError):
    """A cursor is malformed or belongs to a different authorized query."""


def _require_text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


@dataclass(frozen=True, slots=True)
class Principal:
    """An authenticated caller whose permissions are checked at query time."""

    identity: str
    tenant: str
    permissions: frozenset[str]

    def __post_init__(self) -> None:
        _require_text(self.identity, "Principal.identity")
        _require_text(self.tenant, "Principal.tenant")
        permissions = frozenset(self.permissions)
        for permission in permissions:
            _require_text(permission, "Principal.permissions entry")
        object.__setattr__(self, "permissions", permissions)


@dataclass(frozen=True, slots=True)
class ReadGrant:
    """Host-issued read authority, checked against the principal on every query."""

    principal: str
    definition: DefinitionKey
    tenant: str
    scopes: tuple[str, ...]
    permission: str

    def __post_init__(self) -> None:
        _require_text(self.principal, "ReadGrant.principal")
        if type(self.definition) is not DefinitionKey:
            raise TypeError("ReadGrant.definition must be a version-explicit DefinitionKey.")
        _require_text(self.tenant, "ReadGrant.tenant")
        _require_text(self.permission, "ReadGrant.permission")
        scopes = tuple(self.scopes)
        if not scopes:
            raise ValueError("ReadGrant.scopes must name at least one permitted scope.")
        for scope in scopes:
            _require_text(scope, "ReadGrant.scopes entry")
        object.__setattr__(self, "scopes", scopes)


@dataclass(frozen=True, slots=True)
class Comparison:
    """One supported, fully pushdown-able field comparison."""

    field: str
    op: CompareOp
    value: object

    def __post_init__(self) -> None:
        _require_text(self.field, "Comparison.field")
        if self.op not in _COMPARE_OPS:
            raise UnsupportedSecureQuery(
                f"comparison operator {self.op!r} has no verified pushdown."
            )
        if not _is_operand(self.value):
            raise UnsupportedSecureQuery(
                "comparison operands must be a supported scalar or typed value."
            )


@dataclass(frozen=True, slots=True)
class AllOf:
    """Conjunction of supported comparisons."""

    parts: tuple[QueryPredicate, ...]

    def __post_init__(self) -> None:
        parts = tuple(self.parts)
        if not parts:
            raise UnsupportedSecureQuery("all_of needs at least one predicate.")
        for part in parts:
            if type(part) is not Comparison and type(part) is not AllOf:
                raise UnsupportedSecureQuery(f"unsupported predicate node {type(part).__name__}.")
        object.__setattr__(self, "parts", parts)


type QueryPredicate = Comparison | AllOf


@dataclass(frozen=True, slots=True)
class OrderBy:
    """Explicit total-order prefix; the adapter always adds the key as tie-break."""

    field: str
    direction: Direction = "asc"

    def __post_init__(self) -> None:
        _require_text(self.field, "OrderBy.field")
        if self.direction not in _DIRECTIONS:
            raise UnsupportedSecureQuery(f"unsupported sort direction {self.direction!r}.")


@dataclass(frozen=True, slots=True)
class LinkBinding:
    """Physical mapping claim for one declared link of a mapped resource.

    ``target`` is the version-explicit destination definition.
    ``foreign_key_side`` names the endpoint table storing ``foreign_key``.
    ``unique_target`` is a source-side constraint limiting each target to one
    source; target-side mappings use ``many`` cardinality.
    """

    name: str
    target: DefinitionKey
    traversal: TraversalKind
    foreign_key: str
    unique_target: bool = False
    foreign_key_side: Literal["source", "target"] = "source"

    def __post_init__(self) -> None:
        _require_text(self.name, "LinkBinding.name")
        _require_text(self.foreign_key, "LinkBinding.foreign_key")
        if self.traversal not in _TRAVERSALS:
            raise ValueError(f"unsupported traversal kind {self.traversal!r}.")
        if self.foreign_key_side not in ("source", "target"):
            raise ValueError("LinkBinding.foreign_key_side must be 'source' or 'target'.")
        if not isinstance(cast(object, self.unique_target), bool):
            raise TypeError("LinkBinding.unique_target must be a boolean.")


@dataclass(frozen=True, slots=True)
class VersionedRef[T]:
    """Reference issued from an authorized row: definition, version and row version."""

    definition: DefinitionKey
    key: str
    instance_version: int
    _seal: object = field(repr=False, compare=False)
    _signature: bytes = field(repr=False, compare=False, default=b"")

    def __post_init__(self) -> None:
        if not isinstance(self._seal, Issuance):
            raise ValueError("references are issued by authorized query rows only.")
        if type(self.definition) is not DefinitionKey:
            raise TypeError("VersionedRef.definition must be a DefinitionKey.")
        _require_text(self.key, "VersionedRef.key")
        if type(self.instance_version) is not int:
            raise TypeError("VersionedRef.instance_version must be an integer.")
        expected = _issuance_signature(self.definition, self.key, self.instance_version, self._seal)
        if not hmac.compare_digest(self._signature, expected):
            object.__setattr__(self, "_signature", b"")

    @classmethod
    def issue(
        cls,
        definition: DefinitionKey,
        key: str,
        instance_version: int,
        *,
        provenance: object | None = None,
    ) -> VersionedRef[object]:
        """Issue a ref from a row; in-process only, carrying no authority by itself."""
        seal = provenance if isinstance(provenance, Issuance) else Issuance("", ())
        signature = _issuance_signature(definition, key, instance_version, seal)
        return cls(definition, key, instance_version, seal, signature)


@dataclass(frozen=True, slots=True)
class QueryRow[T]:
    """One authorized row; ``as_ref`` is the only way to obtain a versioned ref."""

    definition: DefinitionKey
    key: str
    instance_version: int
    values: Mapping[str, object]
    _seal: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self._seal, Issuance):
            raise ValueError("query rows are issued by the query adapter only.")
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    @classmethod
    def issue(
        cls,
        definition: DefinitionKey,
        key: str,
        instance_version: int,
        values: Mapping[str, object],
        *,
        provenance: object | None = None,
    ) -> QueryRow[object]:
        seal = provenance if isinstance(provenance, Issuance) else Issuance("", ())
        return cls(definition, key, instance_version, values, seal)

    def as_ref(self) -> VersionedRef[T]:
        return cast(
            VersionedRef[T],
            VersionedRef.issue(
                self.definition, self.key, self.instance_version, provenance=self._seal
            ),
        )


@dataclass(frozen=True, slots=True)
class QueryPage[T]:
    """Rows, optional filtered count, and an opaque cursor for the next page."""

    rows: tuple[QueryRow[T], ...]
    count: int | None
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class CursorPosition:
    """The last row's order value and key, decoded from an opaque cursor."""

    order_value: str | int | None
    key: str


@dataclass(frozen=True, slots=True)
class QueryRequest:
    """The complete, already-authorized request handed to a read adapter."""

    definition: DefinitionKey
    grant: ReadGrant
    predicate: QueryPredicate | None
    order: OrderBy
    after: CursorPosition | None
    limit: int
    count_requested: bool
    traverse: str | None
    cursor_scope: str
    active: ActiveSetFilter | None = None


class SecureQueryProvider(Protocol):
    """Core-owned read port: fetch only rows allowed by the request's grant."""

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        """Return policy-filtered rows and count; never expose a raw query."""
        ...


def query[T](
    *,
    provider: SecureQueryProvider,
    principal: Principal,
    grant: ReadGrant,
    from_: DefinitionKey,
    target: type[T],
    order: OrderBy,
    predicate: QueryPredicate | None = None,
    cursor: str | None = None,
    limit: int = 20,
    count_requested: bool = False,
    traverse: str | None = None,
    policy: QueryPolicy | None = None,
    active: ActiveSetFilter | None = None,
) -> QueryPage[T]:
    """Authorize, validate and push down one typed read of the allowed set."""
    _authorize(principal, grant, from_)
    if (
        getattr(target, "identity", None) != from_.identity
        or getattr(target, "version", None) != from_.version
    ):
        raise UnsupportedSecureQuery(
            f"target type does not match {from_.identity!r}@{from_.version!r}."
        )
    if type(limit) is not int or limit < 1:
        raise UnsupportedSecureQuery("limit must be a positive integer.")
    if predicate is not None:
        _validate_predicate(predicate)
    if active is not None and type(active) is not ActiveSetFilter:
        raise ActiveSetUnavailable("the active set claim is invalid.")
    if traverse is not None:
        _require_text(traverse, "traverse")

    if policy is not None:
        operations = ["projection", "order", "cursor"]
        if predicate is not None:
            operations.append("predicate")
        if count_requested:
            operations.append("count")
        used_fields = {
            "order": (order.field,),
            "predicate": () if predicate is None else predicate_field_names(predicate),
        }
        try:
            authorize_query_policy(
                policy,
                principal=principal,
                grant=grant,
                definition=from_,
                operations=operations,
                fields=used_fields,
            )
        except PermissionError as exc:
            raise ReadDenied(str(exc)) from None
    if predicate is not None:
        _validate_typed_predicate(predicate, provider, from_)

    binding = _binding_fingerprint(provider, from_)
    scope = _cursor_scope(
        from_,
        grant,
        predicate,
        order,
        traverse,
        policy.revision if policy is not None else None,
        binding,
        active.scope() if active is not None else None,
    )
    after = _decode_cursor(cursor, scope) if cursor is not None else None
    request = QueryRequest(
        definition=from_,
        grant=grant,
        predicate=predicate,
        order=order,
        after=after,
        limit=limit,
        count_requested=count_requested,
        traverse=traverse,
        cursor_scope=scope,
        active=active,
    )
    page = provider.fetch(request)
    if page.next_cursor is not None:
        _decode_cursor(page.next_cursor, scope)
    if policy is not None:
        page = _redact_page(page, policy)
    return cast(QueryPage[T], page)


def aggregate[T](
    *,
    provider: SecureQueryProvider,
    principal: Principal,
    grant: ReadGrant,
    from_: DefinitionKey,
    target: type[T],
    order: OrderBy,
    operation: str,
    predicate: QueryPredicate | None = None,
    policy: QueryPolicy | None = None,
) -> int:
    """Compute one supported aggregate over the whole authorized logical set.

    ``count`` is the only aggregate selected by the profile. The result is the
    filtered authorized count produced by the provider, never a page size, a
    raw provider read, or an inference from returned rows. Every other
    operation is refused before the provider is called.
    """
    if type(operation) is not str or operation not in _AGGREGATE_OPERATIONS:
        raise UnsupportedSecureQuery("unsupported aggregate operation.")
    page = query(
        provider=provider,
        principal=principal,
        grant=grant,
        from_=from_,
        target=target,
        order=order,
        predicate=predicate,
        limit=1,
        count_requested=True,
        policy=policy,
    )
    count = page.count
    if type(count) is not int:
        raise UnsupportedSecureQuery("the aggregate result is not usable.")
    return count


def _redact_page[T](page: QueryPage[T], policy: QueryPolicy) -> QueryPage[T]:
    """Drop fields the current policy does not allow from issued rows."""
    allowed = set(policy.visible_fields("projection")) | _SYSTEM_FIELDS
    rows = tuple(
        replace(row, values={name: value for name, value in row.values.items() if name in allowed})
        for row in page.rows
    )
    return QueryPage(rows=rows, count=page.count, next_cursor=page.next_cursor)


def issue_cursor(scope: str, order_value: object, key: str) -> str:
    """Create an opaque cursor bound to one authorized query context."""
    if order_value is not None and type(order_value) not in (str, int):
        raise UnsupportedSecureQuery("a cursor needs a str, int or null order value.")
    _require_text(key, "cursor key")
    payload = json.dumps(
        [scope, [order_value, key]], separators=(",", ":"), ensure_ascii=False
    ).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _authorize(principal: Principal, grant: ReadGrant, from_: DefinitionKey) -> None:
    if (
        grant.principal != principal.identity
        or grant.tenant != principal.tenant
        or grant.definition != from_
        or grant.permission not in principal.permissions
    ):
        raise ReadDenied(
            f"principal {principal.identity!r} has no live read grant for "
            f"{from_.identity!r}@{from_.version!r}."
        )


def authorize_read(principal: Principal, grant: ReadGrant, definition: DefinitionKey) -> None:
    """Check the principal's live read authority before any scoped row access."""
    _authorize(principal, grant, definition)


def is_issued_ref(ref: object) -> bool:
    """Whether a ref still carries the issuance bound to its identity and provenance."""
    if type(ref) is not VersionedRef:
        return False
    typed = cast(VersionedRef[object], ref)
    seal = getattr(typed, "_seal", None)
    if not isinstance(seal, Issuance) or not seal.tenant or not seal.scopes:
        return False
    signature = getattr(typed, "_signature", b"")
    expected = _issuance_signature(typed.definition, typed.key, typed.instance_version, seal)
    return hmac.compare_digest(signature, expected)


class _FieldCodecView(Protocol):
    logical_type: object
    nullable: bool


class _CodecView(Protocol):
    def codec_for(self, name: str) -> _FieldCodecView: ...


def _provider_codec(provider: object, definition: DefinitionKey) -> _CodecView | None:
    method = getattr(provider, "codec_for", None)
    if not callable(method):
        return None
    try:
        codec = method(definition)
    except Exception:
        return None
    return cast(_CodecView, codec) if getattr(codec, "definition", None) == definition else None


def _binding_fingerprint(provider: object, definition: DefinitionKey) -> str | None:
    method = getattr(provider, "query_binding_fingerprint", None)
    if not callable(method):
        return None
    try:
        fingerprint = method(definition)
    except Exception:
        raise UnsupportedSecureQuery("the query binding cannot be proven.") from None
    if fingerprint is None:
        return None
    if not isinstance(fingerprint, str) or not fingerprint:
        raise UnsupportedSecureQuery("the query binding cannot be proven.")
    return fingerprint


def _is_typed_value(value: object) -> bool:
    return type(value) in (bool, Decimal, date, datetime, timedelta)


def _is_operand(value: object) -> bool:
    return value is None or type(value) in (str, int, MinorMoney) or _is_typed_value(value)


def _comparisons(predicate: QueryPredicate) -> tuple[Comparison, ...]:
    if type(predicate) is Comparison:
        return (predicate,)
    if type(predicate) is AllOf:
        found: list[Comparison] = []
        for part in predicate.parts:
            found.extend(_comparisons(part))
        return tuple(found)
    return ()


def _validate_typed_predicate(
    predicate: QueryPredicate, provider: object, definition: DefinitionKey
) -> None:
    """Refuse typed operands without an exact codec, before any provider work."""

    codec: _CodecView | None = None
    for comparison in _comparisons(predicate):
        value = comparison.value
        if value is not None and not _is_typed_value(value):
            continue
        if codec is None:
            codec = _provider_codec(provider, definition)
            if codec is None:
                raise UnsupportedSecureQuery("a typed predicate needs an exact codec binding.")
        try:
            field = codec.codec_for(comparison.field)
        except Exception:
            raise UnsupportedSecureQuery("a typed predicate field has no pinned codec.") from None
        logical_type = field.logical_type
        if value is None:
            if not field.nullable or comparison.op not in _EQUALITY_OPS:
                raise UnsupportedSecureQuery("a NULL predicate needs nullable equality.")
        elif logical_type is LogicalType.BOOLEAN:
            if type(value) is not bool or comparison.op not in _EQUALITY_OPS:
                raise UnsupportedSecureQuery("boolean predicates support equality only.")
        elif logical_type is LogicalType.INTEGER:
            if type(value) is not int:
                raise UnsupportedSecureQuery("an integer predicate needs an exact integer.")
        elif logical_type is LogicalType.TEXT:
            if type(value) is not str:
                raise UnsupportedSecureQuery("a text predicate needs an exact string.")
        elif logical_type is LogicalType.DECIMAL:
            if type(value) is not Decimal:
                raise UnsupportedSecureQuery("a decimal predicate needs an exact decimal.")
        elif logical_type is LogicalType.MONEY:
            if type(value) is not MinorMoney:
                raise UnsupportedSecureQuery("a money predicate needs an exact money value.")
        elif logical_type is LogicalType.DATE:
            if type(value) is not date:
                raise UnsupportedSecureQuery("a date predicate needs an exact date.")
        elif logical_type is LogicalType.INSTANT:
            if type(value) is not datetime:
                raise UnsupportedSecureQuery("an instant predicate needs an exact instant.")
        elif logical_type is LogicalType.DURATION:
            if type(value) is not timedelta:
                raise UnsupportedSecureQuery("a duration predicate needs an exact duration.")
        else:
            raise UnsupportedSecureQuery("a typed predicate field has no supported codec.")


def _validate_predicate(predicate: QueryPredicate) -> None:
    if type(predicate) is Comparison:
        if predicate.op not in _COMPARE_OPS or not _is_operand(predicate.value):
            raise UnsupportedSecureQuery("predicate has no verified pushdown.")
        return
    if type(predicate) is AllOf:
        for part in predicate.parts:
            _validate_predicate(part)
        return
    raise UnsupportedSecureQuery(f"unsupported predicate type {type(predicate).__name__}.")


def _canonical(value: object) -> object:
    if isinstance(value, MinorMoney):
        return {"money": [value.currency, value.minor]}
    if value is None or type(value) in (str, int, bool):
        return value
    if type(value) is Decimal:
        return {"decimal": str(value)}
    if type(value) is datetime:
        return {"instant": value.isoformat()}
    if type(value) is date:
        return {"date": value.isoformat()}
    if type(value) is timedelta:
        microseconds = value.days * 86_400_000_000 + value.seconds * 1_000_000
        return {"duration": microseconds + value.microseconds}
    raise UnsupportedSecureQuery("cursor context contains a non-canonical value.")


def _canonical_predicate(predicate: QueryPredicate | None) -> object:
    if predicate is None:
        return None
    if type(predicate) is Comparison:
        return ["cmp", predicate.field, predicate.op, _canonical(predicate.value)]
    if type(predicate) is AllOf:
        return ["all", [_canonical_predicate(part) for part in predicate.parts]]
    raise UnsupportedSecureQuery(f"unsupported predicate type {type(predicate).__name__}.")


def _cursor_scope(
    definition: DefinitionKey,
    grant: ReadGrant,
    predicate: QueryPredicate | None,
    order: OrderBy,
    traverse: str | None,
    policy_revision: str | None = None,
    binding_fingerprint: str | None = None,
    active_scope: object | None = None,
) -> str:
    payload = json.dumps(
        [
            [definition.identity, definition.version],
            [grant.principal, grant.tenant, list(grant.scopes), grant.permission],
            _canonical_predicate(predicate),
            [order.field, order.direction],
            traverse,
            policy_revision,
            binding_fingerprint,
            active_scope,
        ],
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _decode_cursor(cursor: str, scope: str) -> CursorPosition:
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        found_scope, position = payload
        order_value, key = position
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        raise InvalidCursor("cursor is malformed.") from exc
    if found_scope != scope or not isinstance(key, str):
        raise InvalidCursor("cursor does not belong to this authorized query.")
    if order_value is not None and type(order_value) not in (str, int):
        raise InvalidCursor("cursor position is invalid.")
    return CursorPosition(order_value, key)


__all__ = [
    "AllOf",
    "ActiveSetFilter",
    "ActiveSetUnavailable",
    "aggregate",
    "Comparison",
    "CursorPosition",
    "InvalidCursor",
    "LinkBinding",
    "OrderBy",
    "Principal",
    "QueryPolicy",
    "QueryPredicate",
    "QueryRequest",
    "QueryRow",
    "ReadDenied",
    "ReadGrant",
    "SecureQueryProvider",
    "authorize_read",
    "issue_provenance",
    "issued_provenance",
    "VersionedRef",
    "is_issued_ref",
    "query",
]
