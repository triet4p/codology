"""Logical read schema: enforced field contracts and redacted projections.

A schema pins one definition version and declares the logical value fields a
reader may use. Each field states its enforced contract (value validator,
required, nullable) separately from its descriptive metadata. A read request
selects fields and names the fields used for filtering and sorting; the host
supplies the authority for that request. Nothing here opens a provider, grants
access, or fills a missing value with a default.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Protocol, cast

from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    ActiveSetFilter,
    AllOf,
    AnyOf,
    Comparison,
    OrderBy,
    Principal,
    QueryPage,
    QueryPredicate,
    QueryRow,
    ReadGrant,
    SecureQueryProvider,
    VersionedRef,
    issued_provenance,
    query,
)
from codology.read.query_policy import FieldQueryAuthority, issue_query_policy

_MISSING: object = object()
_RESERVED = frozenset(
    {
        "definition",
        "describe",
        "fields",
        "instance_version",
        "key",
        "ref",
        "schema",
        "selected",
        "values",
        "version",
    }
)


class SchemaError(ValueError):
    """A declared schema or field contract is malformed; no read may proceed."""


class ProjectionRefused(PermissionError):
    """A read request was refused before any field value was exposed."""


class FieldValueRejected(ValueError):
    """A value violates an enforced field contract; no projected object is issued."""


class FieldAuthority(Protocol):
    """Current, per-request authority for named fields of one definition."""

    def permits(self, definition: DefinitionKey, name: str) -> bool: ...


def _accepts(validator: Callable[[object], bool], value: object) -> bool:
    try:
        return validator(value) is True
    except Exception:
        return False


def _field_name(value: object, label: str = "field") -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or value.startswith("_")
        or value in _RESERVED
    ):
        raise SchemaError(f"{label} must be a plain logical field name.")
    return value


def _names(value: object, label: str, *, allow_empty: bool) -> tuple[str, ...]:
    if isinstance(value, str | bytes) or not isinstance(value, Sequence):
        raise SchemaError(f"{label} must be a sequence of field names.")
    names = tuple(cast(Sequence[object], value))
    if not allow_empty and not names:
        raise SchemaError(f"{label} must name at least one field.")
    if len(set(names)) != len(names):
        raise SchemaError(f"{label} cannot repeat a field name.")
    return tuple(_field_name(name, label) for name in names)


@dataclass(frozen=True, slots=True)
class FieldGrant:
    """One host-supplied field authority for a pinned definition."""

    definition: DefinitionKey
    allowed: frozenset[str]

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise SchemaError("a field grant needs a version-explicit DefinitionKey.")
        allowed = frozenset(self.allowed)
        for name in allowed:
            _field_name(name, "allowed field")
        object.__setattr__(self, "allowed", allowed)

    def permits(self, definition: DefinitionKey, name: str) -> bool:
        """Answer only for this exact definition and an explicitly named field."""
        return self.definition == definition and name in self.allowed


def _empty_descriptive() -> Mapping[str, object]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class FieldSpec:
    """Enforced field contract plus descriptive metadata that grants nothing.

    ``accepts`` decides the value type; the schema does not choose a supported
    type set. ``default`` is declared metadata and is never applied on read.
    """

    accepts: Callable[[object], bool]
    required: bool = True
    nullable: bool = False
    default: object = _MISSING
    descriptive: Mapping[str, object] = field(default_factory=_empty_descriptive)

    def __post_init__(self) -> None:
        if not callable(self.accepts):
            raise SchemaError("a field spec needs a callable value validator.")
        if type(self.required) is not bool or type(self.nullable) is not bool:
            raise SchemaError("required and nullable must be booleans.")
        descriptive = dict(self.descriptive)
        for key, value in descriptive.items():
            if not isinstance(cast(object, key), str) or not key.strip():
                raise SchemaError("descriptive metadata keys must be non-empty strings.")
            if value is not None and type(value) not in (str, int, bool):
                raise SchemaError("descriptive metadata values must be simple scalars.")
        object.__setattr__(self, "descriptive", MappingProxyType(descriptive))
        if self.default is not _MISSING:
            if self.default is None and not self.nullable:
                raise SchemaError("a non-nullable field cannot declare a None default.")
            if self.default is not None and not _accepts(self.accepts, self.default):
                raise SchemaError("a declared default does not satisfy the field validator.")


@dataclass(frozen=True, slots=True)
class LogicalSchema:
    """Frozen logical shape of one pinned object definition."""

    definition: DefinitionKey
    target: type[object]
    fields: Mapping[str, FieldSpec]

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise SchemaError("a schema needs a version-explicit DefinitionKey.")
        if not isinstance(cast(object, self.target), type):
            raise SchemaError("a schema needs a declaration class as its target.")
        if (
            getattr(self.target, "identity", None) != self.definition.identity
            or getattr(self.target, "version", None) != self.definition.version
        ):
            raise SchemaError("the target does not match the pinned definition.")
        declared = getattr(self.target, "properties", None)
        links = getattr(self.target, "links", {})
        if not isinstance(declared, Mapping) or not isinstance(links, Mapping):
            raise SchemaError("the target must expose declared object properties.")
        fields = dict(self.fields)
        if not fields:
            raise SchemaError("a schema needs at least one field.")
        for name, spec in fields.items():
            _field_name(name)
            if name in links:
                raise SchemaError("a declared link is not a logical value field.")
            if name not in declared:
                raise SchemaError("a schema field is not declared by the target.")
            if type(spec) is not FieldSpec:
                raise SchemaError("every schema field needs a FieldSpec.")
        object.__setattr__(self, "fields", MappingProxyType(fields))


@dataclass(frozen=True, slots=True)
class ReadRequest:
    """Fields selected for a read and fields used by its filter and sort."""

    selected: tuple[str, ...]
    filters: tuple[str, ...] = ()
    order: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "selected", _names(self.selected, "selected", allow_empty=False))
        object.__setattr__(self, "filters", _names(self.filters, "filters", allow_empty=True))
        object.__setattr__(self, "order", _names(self.order, "order", allow_empty=True))


def _permits(authority: FieldAuthority | None, definition: DefinitionKey, name: str) -> bool:
    if authority is None:
        return False
    permits = getattr(authority, "permits", None)
    if not callable(permits):
        return False
    try:
        return permits(definition, name) is True
    except Exception:
        return False


def checked_fields(
    schema: LogicalSchema,
    request: ReadRequest,
    authority: FieldAuthority | None,
    *,
    extra: Sequence[object] = (),
) -> tuple[str, ...]:
    """Validate every named field before a value is read; refuse as one request."""
    if type(schema) is not LogicalSchema or type(request) is not ReadRequest:
        raise ProjectionRefused("the read request was refused.")
    names: tuple[object, ...] = (
        *request.selected,
        *request.filters,
        *request.order,
        *extra,
    )
    for name in names:
        if (
            not isinstance(name, str)
            or name not in schema.fields
            or not _permits(authority, schema.definition, name)
        ):
            raise ProjectionRefused("the read request was refused by current field authority.")
    return request.selected


def _predicate_fields(predicate: QueryPredicate | None) -> tuple[str, ...]:
    if predicate is None:
        return ()
    if type(predicate) is Comparison:
        return (predicate.field,)
    if type(predicate) is AllOf or type(predicate) is AnyOf:
        names: list[str] = []
        for part in predicate.parts:
            names.extend(_predicate_fields(part))
        return tuple(names)
    raise ProjectionRefused("the read request was refused.")


def _query_fields(order: OrderBy, predicate: QueryPredicate | None) -> tuple[str, ...]:
    """Field names the outgoing query actually uses, before any provider read."""
    order_field = getattr(order, "field", None)
    if not isinstance(order_field, str):
        raise ProjectionRefused("the read request was refused.")
    return (order_field, *_predicate_fields(predicate))


@dataclass(frozen=True, slots=True, eq=False)
class ReadProjection:
    """A handler-facing view of only the selected, validated fields."""

    definition: DefinitionKey
    _fields: Mapping[str, FieldSpec] = field(repr=False)
    _values: Mapping[str, object] = field(repr=False)
    row_key: str | None = field(default=None)
    tenant: str | None = field(default=None)
    revision: int | None = field(default=None)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_fields", MappingProxyType(dict(self._fields)))
        object.__setattr__(self, "_values", MappingProxyType(dict(self._values)))

    @property
    def selected(self) -> tuple[str, ...]:
        return tuple(self._values)

    @property
    def values(self) -> Mapping[str, object]:
        """Only selected values; an unselected field has no key here."""
        return self._values

    def __getattr__(self, name: str) -> object:
        values = object.__getattribute__(self, "_values")
        if name in values:
            return values[name]
        raise AttributeError("this projection has no such field.")

    def __dir__(self) -> list[str]:
        return sorted({"definition", "describe", "selected", "values", *self._values})

    def describe(self) -> Mapping[str, Mapping[str, object]]:
        """Descriptive metadata for selected fields only, with no validators."""
        return MappingProxyType(
            {name: MappingProxyType(dict(self._fields[name].descriptive)) for name in self._values}
        )

    def __repr__(self) -> str:
        return f"ReadProjection(definition={self.definition!r}, fields={self.selected!r})"


def project(
    schema: LogicalSchema,
    values: Mapping[str, object],
    request: ReadRequest,
    authority: FieldAuthority | None,
) -> ReadProjection:
    """Build a projection or fail closed; defaults never fill missing fields."""
    selected = checked_fields(schema, request, authority)
    if not isinstance(cast(object, values), Mapping):
        raise FieldValueRejected("projection values must be a mapping.")
    exposed: dict[str, object] = {}
    for name in selected:
        spec = schema.fields[name]
        if name not in values:
            if spec.required:
                raise FieldValueRejected("a required field is missing.")
            continue
        value = values[name]
        if value is None:
            if not spec.nullable:
                raise FieldValueRejected("a non-nullable field is NULL.")
        elif not _accepts(spec.accepts, value):
            raise FieldValueRejected("a field value violates its declared contract.")
        exposed[name] = value
    return ReadProjection(
        schema.definition,
        {name: schema.fields[name] for name in selected},
        exposed,
    )


def project_row(
    schema: LogicalSchema,
    row: QueryRow[object],
    request: ReadRequest,
    authority: FieldAuthority | None,
) -> ReadProjection:
    """Project one already-authorized row of the schema's pinned definition."""
    if not isinstance(cast(object, row), QueryRow) or row.definition != schema.definition:
        raise ProjectionRefused("the row is not from the schema's definition.")
    provenance = issued_provenance(row)
    return replace(
        project(schema, row.values, request, authority),
        row_key=row.key,
        tenant=None if provenance is None else provenance.tenant,
        revision=row.instance_version,
    )


def visible_fields(
    schema: LogicalSchema,
    authority: FieldAuthority | None,
) -> tuple[str, ...]:
    """Names the current authority may see; denied fields are not enumerated."""
    if type(schema) is not LogicalSchema:
        return ()
    return tuple(name for name in schema.fields if _permits(authority, schema.definition, name))


def describe_projection(projection: ReadProjection) -> Mapping[str, Mapping[str, object]]:
    """Diagnostics view: selected fields only, never hidden or denied ones."""
    if not isinstance(cast(object, projection), ReadProjection):
        return MappingProxyType({})
    return projection.describe()


@dataclass(frozen=True, slots=True)
class ProjectedRow:
    """One projected row with the versioned ref issued from its source row."""

    ref: VersionedRef[object]
    projection: ReadProjection


@dataclass(frozen=True, slots=True)
class ProjectedPage:
    """Projected rows with the count and cursor produced by the same query."""

    rows: tuple[ProjectedRow, ...]
    count: int | None
    next_cursor: str | None


def query_projection(
    *,
    provider: SecureQueryProvider,
    principal: Principal,
    grant: ReadGrant,
    schema: LogicalSchema,
    request: ReadRequest,
    authority: FieldAuthority | None,
    order: OrderBy,
    predicate: QueryPredicate | None = None,
    cursor: str | None = None,
    limit: int = 20,
    count_requested: bool = False,
    active: ActiveSetFilter | None = None,
) -> ProjectedPage:
    """Run the public authorized query, then project each row through the schema.

    Every field used by the request and by the actual order/predicate is checked
    against current field authority before `query()` reaches the provider. The
    raw `QueryRow` is never returned; each projected row carries only its
    versioned ref and the redacted `ReadProjection`.
    """
    if grant.definition != schema.definition:
        raise ProjectionRefused("the read grant is not for the schema's definition.")
    checked_fields(schema, request, authority, extra=_query_fields(order, predicate))
    policy = issue_query_policy(
        FieldQueryAuthority(authority),
        definition=schema.definition,
        principal=principal.identity,
        tenant=principal.tenant,
        candidates={
            "projection": request.selected,
            "predicate": _predicate_fields(predicate),
            "order": (order.field,),
            "count": (),
            "cursor": (),
        },
    )
    page: QueryPage[object] = query(
        provider=provider,
        principal=principal,
        grant=grant,
        from_=schema.definition,
        target=schema.target,
        order=order,
        predicate=predicate,
        cursor=cursor,
        limit=limit,
        count_requested=count_requested,
        policy=policy,
        active=active,
    )
    return ProjectedPage(
        tuple(
            ProjectedRow(row.as_ref(), project_row(schema, row, request, authority))
            for row in page.rows
        ),
        page.count,
        page.next_cursor,
    )


class ResolvedView(Protocol):
    """The resolved-object shape a handler needs to project a read view."""

    @property
    def definition(self) -> DefinitionKey: ...

    @property
    def values(self) -> Mapping[str, object]: ...


def project_resolved(
    schema: LogicalSchema,
    resolved: ResolvedView,
    request: ReadRequest,
    authority: FieldAuthority | None,
) -> ReadProjection:
    """Project one engine-resolved object for a declared handler.

    The structural view is satisfied by `ResolvedObject`; importing the engine
    here would pull runtime ports into the declaration-side schema module.
    """
    if resolved.definition != schema.definition:
        raise ProjectionRefused("the resolved object is not from the schema's definition.")
    return project(schema, resolved.values, request, authority)
