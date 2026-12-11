"""SQLite-backed typed object materialization and typed provider wrapper.

The logical object and key records live in :mod:`codology.read.typed_object`;
the shared physical encodings live in :mod:`codology.adapters.value_codec`.
This module owns the parts that require an exact sealed SQLite proof: file
identity and DDL inspection for ``(tenant, key)`` uniqueness, the
materializer/gate that binds a provider to that proof before any object is
issued, and the SQLite-specific typed provider wrapper and storage preflight.
Uniqueness across pages, requests and processes comes from the proven database
constraint, not from an in-process set or a caller-supplied path.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Protocol, cast

from codology.actions.audit import AuditFact
from codology.actions.binding import SessionPlan
from codology.actions.ledger import LedgerEntry, LedgerUnitOfWork, RequestScope
from codology.actions.outbox import EffectEnvelope, OutboxUnitOfWork
from codology.actions.ports import ApplyResult, GuardedWrite, TransactionUnavailable, UnitOfWork
from codology.adapters.sqlite.guard_check import TypedGuardCheck
from codology.adapters.sqlite.storage import (
    StorageBinding,
    StorageIdentity,
    StorageIdentityError,
)
from codology.adapters.value_codec import (
    _BAD_STORED_TYPE,  # pyright: ignore[reportPrivateUsage]
    _CONFLICTING_PIN,  # pyright: ignore[reportPrivateUsage]
    _UNKNOWN_FIELD,  # pyright: ignore[reportPrivateUsage]
    CodecBindingError,
    DecimalSpec,
    MoneySpec,
    StorageProfile,
    ValueCodec,
)
from codology.model.value_types import LogicalType
from codology.read.query import (
    ActiveSetFilter,
    ActiveSetUnavailable,
    AllOf,
    Comparison,
    DefinitionKey,
    Issuance,
    OrderBy,
    Principal,
    QueryPage,
    QueryPredicate,
    QueryRequest,
    QueryRow,
    ReadGrant,
    SecureQueryProvider,
    UnsupportedSecureQuery,
    VersionedRef,
    authorize_read,
    issued_provenance,
)
from codology.read.schema import (
    FieldAuthority,
    FieldValueRejected,
    LogicalSchema,
    ReadProjection,
    ReadRequest,
    checked_fields,
    query_projection,
)
from codology.read.typed_object import (
    KeyAuthority,
    LogicalKey,
    ObjectMaterializationError,
    ResolvedView,
    TypedObject,
    TypedPage,
    issue_typed_object,
)

_PROOF_SEAL: object = object()
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class KeyUniquenessProof:
    """Evidence that one exact storage file enforces one key per tenant."""

    definition: DefinitionKey
    table: str
    tenant_column: str
    key_column: str
    storage: StorageIdentity
    ddl_digest: str
    _seal: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _PROOF_SEAL:
            raise ObjectMaterializationError("a key proof comes from storage inspection.")
        if type(self.definition) is not DefinitionKey:
            raise ObjectMaterializationError("a key proof needs a version-explicit definition.")
        if type(self.storage) is not StorageIdentity or type(self.ddl_digest) is not str:
            raise ObjectMaterializationError("a key proof needs a file identity and DDL digest.")

    def matches_storage(self) -> bool:
        """Whether the inspected DDL and the exact file are still current."""
        try:
            current = StorageIdentity.of(Path(self.storage.path))
            if current != self.storage:
                return False
            return _ddl_digest(Path(self.storage.path), self.table) == self.ddl_digest
        except (StorageIdentityError, sqlite3.Error, OSError):
            return False

    def binds(self, binding: StorageBinding | None) -> bool:
        """Whether this proof certifies the exact file and mapping a provider reads."""
        return (
            type(binding) is StorageBinding
            and self.storage == binding.identity
            and (self.table, self.tenant_column, self.key_column)
            == (
                binding.mapping.table,
                binding.mapping.tenant_column,
                binding.mapping.key_column,
            )
            and self.matches_storage()
        )


def _ddl_digest(database: Path, table: str) -> str:
    with closing(sqlite3.connect(database)) as connection:
        rows = connection.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE tbl_name = ? ORDER BY type, name",
            (table,),
        ).fetchall()
    document = [[str(row[0]), str(row[1]), None if row[2] is None else str(row[2])] for row in rows]
    return hashlib.sha256(json.dumps(document, separators=(",", ":")).encode("utf-8")).hexdigest()


def inspect_unique_key(
    database: object,
    definition: DefinitionKey,
    *,
    table: str,
    tenant_column: str,
    key_column: str,
) -> KeyUniquenessProof:
    """Prove an actual SQLite UNIQUE index or PK on exactly (tenant, key).

    The proof is a snapshot of trusted DDL: a second process opening the same
    file sees the same constraint, so duplicate exclusion does not depend on
    this process's state or on an in-page ``seen`` set. No matching constraint
    is a hard refusal, not a fallback to client-side deduplication.
    """
    try:
        storage = StorageIdentity.of(database)
    except StorageIdentityError:
        raise ObjectMaterializationError("key proof needs an exact storage file.") from None
    database_path = Path(storage.path)
    if type(definition) is not DefinitionKey:
        raise ObjectMaterializationError("key proof needs a version-explicit definition.")
    for label, name in (
        ("table", table),
        ("tenant column", tenant_column),
        ("key column", key_column),
    ):
        if type(name) is not str or not _IDENTIFIER.fullmatch(name):
            raise ObjectMaterializationError(f"a key proof needs a plain {label} identifier.")
    try:
        with closing(sqlite3.connect(database_path)) as connection:
            found = connection.execute(f"PRAGMA index_list({table})").fetchall()
            for index in found:
                if not bool(index[2]):
                    continue
                if len(index) > 4 and bool(index[4]):
                    continue
                name = str(index[1])
                if not _IDENTIFIER.fullmatch(name):
                    continue
                definition_sql = connection.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
                ).fetchone()
                if (
                    definition_sql is not None
                    and definition_sql[0] is not None
                    and " WHERE " in str(definition_sql[0]).upper()
                ):
                    continue
                columns = {
                    str(info[2])
                    for info in connection.execute(f"PRAGMA index_info({name})").fetchall()
                }
                if columns == {tenant_column, key_column}:
                    return KeyUniquenessProof(
                        definition,
                        table,
                        tenant_column,
                        key_column,
                        storage,
                        _ddl_digest(database_path, table),
                        _PROOF_SEAL,
                    )
    except sqlite3.Error:
        raise ObjectMaterializationError("key uniqueness could not be proven in storage.") from None
    raise ObjectMaterializationError("no unique tenant and key constraint was proven in storage.")


def _accepts(validator: object, value: object) -> bool:
    if not callable(validator):
        return False
    try:
        return cast(bool, validator(value)) is True
    except Exception:
        return False


def _permits(authority: FieldAuthority | None, definition: DefinitionKey, name: str) -> bool:
    if authority is None:
        return False
    permits = getattr(authority, "permits", None)
    if not callable(permits):
        return False
    try:
        return cast(bool, permits(definition, name)) is True
    except Exception:
        return False


def _used_fields(order: OrderBy, predicate: QueryPredicate | None) -> tuple[str, ...]:
    """Names the outgoing query actually uses, checked before any provider work."""
    order_field = getattr(order, "field", None)
    if not isinstance(order_field, str):
        raise ObjectMaterializationError("the read request was refused.")
    names = [order_field]

    def collect(item: QueryPredicate | None) -> None:
        if item is None:
            return
        if type(item) is Comparison:
            names.append(item.field)
            return
        if type(item) is AllOf:
            for part in item.parts:
                collect(part)
            return
        raise ObjectMaterializationError("the read request was refused.")

    collect(predicate)
    return tuple(names)


class ObjectMaterializer:
    """Build typed objects with host-bound authority and proven key storage."""

    __slots__ = ("_codecs", "_keys", "_authority", "_proofs")

    def __init__(
        self,
        codecs: Sequence[ValueCodec],
        keys: KeyAuthority,
        *,
        authority: FieldAuthority,
        proofs: Sequence[KeyUniquenessProof],
    ) -> None:
        if not isinstance(cast(object, codecs), Sequence):
            raise ObjectMaterializationError("codec bindings must be a sequence.")
        if not isinstance(cast(object, proofs), Sequence) or not proofs:
            raise ObjectMaterializationError("a proven unique key constraint is required.")
        by_definition: dict[DefinitionKey, ValueCodec] = {}
        for codec in codecs:
            if type(codec) is not ValueCodec:
                raise ObjectMaterializationError("every binding must be a ValueCodec.")
            if codec.definition in by_definition:
                raise ObjectMaterializationError("one definition cannot have two object codecs.")
            by_definition[codec.definition] = codec
        if not by_definition:
            raise ObjectMaterializationError("an object materializer needs a codec binding.")
        key_permits = getattr(keys, "permits", None)
        field_permits = getattr(authority, "permits", None)
        if not callable(key_permits) or not callable(field_permits):
            raise ObjectMaterializationError("host key and field authority are required.")
        proven: dict[DefinitionKey, KeyUniquenessProof] = {}
        for proof in proofs:
            if type(proof) is not KeyUniquenessProof:
                raise ObjectMaterializationError("every proof comes from storage inspection.")
            proven[proof.definition] = proof
        for definition in by_definition:
            if definition not in proven:
                raise ObjectMaterializationError(
                    "no proven unique key constraint for a bound definition."
                )
        self._codecs = MappingProxyType(by_definition)
        self._proofs = MappingProxyType(proven)
        self._keys = keys
        self._authority = authority

    def _codec(self, definition: object) -> ValueCodec:
        codec = self._codecs.get(definition) if type(definition) is DefinitionKey else None
        if codec is None:
            raise ObjectMaterializationError("no typed codec binds this definition.")
        return codec

    def _identity(
        self,
        definition: DefinitionKey,
        key: object,
        provenance: Issuance | None,
        tenant: str | None,
    ) -> LogicalKey:
        if definition not in self._proofs:
            raise ObjectMaterializationError("no proven unique key constraint for this read.")
        if not self._proofs[definition].matches_storage():
            raise ObjectMaterializationError("the key proof no longer matches storage.")
        if not isinstance(key, str) or not key.strip():
            raise ObjectMaterializationError("an object key is missing from the read.")
        if not isinstance(provenance, Issuance):
            raise ObjectMaterializationError("the read has no issuance provenance.")
        source_tenant = provenance.tenant
        if type(source_tenant) is not str or not source_tenant.strip():
            raise ObjectMaterializationError("the read has no issuance tenant.")
        if tenant is not None and source_tenant != tenant:
            raise ObjectMaterializationError("the read is outside the requested tenant.")
        identity = LogicalKey(definition, source_tenant, key)
        try:
            issued = self._keys.permits(definition, source_tenant, key) is True
        except Exception:
            issued = False
        if not issued:
            raise ObjectMaterializationError("the object key is not currently issued.")
        return identity

    def _check_projection_binding(
        self,
        codec: ValueCodec,
        schema: LogicalSchema,
        request: ReadRequest,
    ) -> None:
        """Require selected author fields to match codec nullability semantics."""
        for name in request.selected:
            field_codec = codec.fields.get(name)
            field_spec = schema.fields[name]
            if (
                field_codec is None
                or field_codec.required != field_spec.required
                or field_codec.nullable != field_spec.nullable
            ):
                raise ObjectMaterializationError(
                    "the selected projection does not match its typed codec binding."
                )

    def _fields(self, codec: ValueCodec, values: Mapping[str, object]) -> dict[str, object]:
        exposed: dict[str, object] = {}
        for name, spec in codec.fields.items():
            if name not in values:
                continue
            if not _permits(self._authority, codec.definition, name):
                raise ObjectMaterializationError("a field is not currently readable.")
            value = values[name]
            if value is None:
                if not spec.nullable:
                    raise ObjectMaterializationError(
                        "a field value violates its declared contract."
                    )
            elif not _accepts(spec.validator, value):
                raise ObjectMaterializationError("a field value violates its declared contract.")
            exposed[name] = value
        return exposed

    def _issue(
        self,
        codec: ValueCodec,
        identity: LogicalKey,
        revision: object,
        values: Mapping[str, object],
        provenance: Issuance,
    ) -> TypedObject[object]:
        if type(revision) is not int:
            raise ObjectMaterializationError("the object revision is not an integer.")
        return issue_typed_object(
            identity.definition,
            identity.value,
            identity.tenant,
            revision,
            values,
            provenance,
            codec.revision,
        )

    def _verify_provider(self, provider: object, definition: DefinitionKey) -> None:
        """Refuse a read whose provider storage is not the proven storage."""
        proof = self._proofs.get(definition)
        if proof is None:
            raise ObjectMaterializationError("no proven unique key constraint for this read.")
        method = getattr(provider, "storage_binding", None)
        if not callable(method):
            raise ObjectMaterializationError("the provider cannot prove its storage binding.")
        try:
            binding = cast(StorageBinding | None, method(definition))
        except Exception:
            raise ObjectMaterializationError(
                "the provider cannot prove its storage binding."
            ) from None
        if not proof.binds(binding):
            raise ObjectMaterializationError("the key proof does not bind this provider's storage.")

    def from_row(
        self,
        row: QueryRow[object],
        *,
        tenant: str | None = None,
    ) -> TypedObject[object]:
        """Materialize one authorized, already-typed provider row."""
        if type(row) is not QueryRow:
            raise ObjectMaterializationError("only an authorized query row can be materialized.")
        codec = self._codec(row.definition)
        provenance = issued_provenance(row)
        identity = self._identity(row.definition, row.key, provenance, tenant)
        values = self._fields(codec, row.values)
        return self._issue(
            codec, identity, row.instance_version, values, cast(Issuance, provenance)
        )

    def from_projection(
        self,
        projection: ReadProjection,
        ref: VersionedRef[object],
        *,
        tenant: str | None = None,
    ) -> TypedObject[object]:
        """Materialize one projection bound by its source row to an issued ref."""
        if type(projection) is not ReadProjection or type(ref) is not VersionedRef:
            raise ObjectMaterializationError("a projection and its issued ref are required.")
        if projection.definition != ref.definition:
            raise ObjectMaterializationError("the projection and ref disagree on definition.")
        provenance = issued_provenance(ref)
        source_tenant = None if provenance is None else provenance.tenant
        if (
            projection.row_key is None
            or projection.tenant is None
            or projection.revision is None
            or projection.row_key != ref.key
            or projection.tenant != source_tenant
            or projection.revision != ref.instance_version
        ):
            raise ObjectMaterializationError("the projection is not bound to the issued ref row.")
        codec = self._codec(ref.definition)
        identity = self._identity(ref.definition, ref.key, provenance, tenant)
        values = self._fields(codec, projection.values)
        return self._issue(
            codec, identity, ref.instance_version, values, cast(Issuance, provenance)
        )

    def from_resolved(
        self,
        resolved: ResolvedView,
        *,
        tenant: str | None = None,
    ) -> TypedObject[object]:
        """Materialize the typed object a handler sees from an engine-resolved row."""
        definition = resolved.definition
        key = resolved.key
        revision = resolved.version
        values = resolved.values
        ref = resolved.ref
        if type(definition) is not DefinitionKey or type(ref) is not VersionedRef:
            raise ObjectMaterializationError("the resolved object has no issued ref or definition.")
        if not isinstance(cast(object, values), Mapping):
            raise ObjectMaterializationError("the resolved object has no typed values.")
        codec = self._codec(definition)
        provenance = issued_provenance(ref)
        identity = self._identity(definition, key, provenance, tenant)
        typed = self._fields(codec, values)
        return self._issue(codec, identity, revision, typed, cast(Issuance, provenance))

    def _active_filter(self, definition: DefinitionKey) -> ActiveSetFilter:
        method = getattr(self._keys, "active_set", None)
        if not callable(method):
            raise ObjectMaterializationError("the host lifecycle authority is unavailable.")
        try:
            claim = method(definition)
        except Exception:
            raise ObjectMaterializationError(
                "the host lifecycle authority could not be read."
            ) from None
        if type(claim) is not ActiveSetFilter:
            raise ObjectMaterializationError("the host lifecycle claim is invalid.")
        return claim

    def query_objects(
        self,
        *,
        provider: SecureQueryProvider,
        principal: Principal,
        grant: ReadGrant,
        schema: LogicalSchema,
        request: ReadRequest,
        order: OrderBy,
        predicate: QueryPredicate | None = None,
        cursor: str | None = None,
        limit: int = 20,
        count_requested: bool = False,
    ) -> TypedPage[object]:
        """Run the authorized projection gate, then issue typed objects.

        The within-page check refuses a repeated key in one response before any
        object is issued. Cross-page, cross-request and cross-process exclusion
        is enforced by the proven database constraint, not by this local set.
        """
        if grant.definition != schema.definition:
            raise ObjectMaterializationError("the read grant is not for the schema's definition.")
        checked_fields(schema, request, self._authority, extra=_used_fields(order, predicate))
        codec = self._codec(schema.definition)
        self._check_projection_binding(codec, schema, request)
        self._verify_provider(provider, schema.definition)
        claim = self._active_filter(schema.definition)
        try:
            page = query_projection(
                provider=provider,
                principal=principal,
                grant=grant,
                schema=schema,
                request=request,
                authority=self._authority,
                order=order,
                predicate=predicate,
                cursor=cursor,
                limit=limit,
                count_requested=count_requested,
                active=claim,
            )
        except ActiveSetUnavailable:
            raise ObjectMaterializationError("the active set could not be proven.") from None
        prepared: list[tuple[LogicalKey, object, dict[str, object], Issuance]] = []
        seen: set[str] = set()
        for row in page.rows:
            provenance = issued_provenance(row.ref)
            identity = self._identity(row.ref.definition, row.ref.key, provenance, grant.tenant)
            if identity.value in seen:
                raise ObjectMaterializationError(
                    "a duplicate logical key was refused before any object was issued."
                )
            seen.add(identity.value)
            values = self._fields(codec, row.projection.values)
            provenance = cast(Issuance, provenance)
            prepared.append((identity, row.ref.instance_version, values, provenance))
        objects = tuple(self._issue(codec, *item) for item in prepared)
        return TypedPage(objects, page.count, page.next_cursor)


class ObjectReadGate:
    """Host-owned public entry that reauthorizes every typed read request."""

    __slots__ = ("_materializer",)

    def __init__(self, materializer: ObjectMaterializer) -> None:
        if type(materializer) is not ObjectMaterializer:
            raise ObjectMaterializationError("a typed read gate needs a host-bound materializer.")
        self._materializer = materializer

    def objects(
        self,
        *,
        provider: SecureQueryProvider,
        principal: Principal,
        grant: ReadGrant,
        schema: LogicalSchema,
        request: ReadRequest,
        order: OrderBy,
        predicate: QueryPredicate | None = None,
        cursor: str | None = None,
        limit: int = 20,
        count_requested: bool = False,
    ) -> TypedPage[object]:
        """Recheck the principal's live grant before any provider work."""
        authorize_read(principal, grant, schema.definition)
        return self._materializer.query_objects(
            provider=provider,
            principal=principal,
            grant=grant,
            schema=schema,
            request=request,
            order=order,
            predicate=predicate,
            cursor=cursor,
            limit=limit,
            count_requested=count_requested,
        )


_SQLITE_STORAGE: dict[LogicalType, str] = {
    LogicalType.TEXT: "TEXT",
    LogicalType.INTEGER: "INTEGER",
    LogicalType.BOOLEAN: "INTEGER",
    LogicalType.DECIMAL: "INTEGER",
    LogicalType.MONEY: "INTEGER",
    LogicalType.DATE: "INTEGER",
    LogicalType.INSTANT: "INTEGER",
    LogicalType.DURATION: "INTEGER",
}


def validate_codec_storage(codec: ValueCodec, database: Path) -> None:
    """Preflight table, columns, storage types and nullability before any work."""
    if codec.storage is not StorageProfile.SQLITE:
        raise CodecBindingError("this codec binding preflights SQLite storage only.")
    with closing(sqlite3.connect(database)) as connection:
        found = connection.execute(f"PRAGMA table_info({codec.table})").fetchall()
    columns = {str(row[1]): (str(row[2]).upper(), bool(row[3])) for row in found}
    if not columns:
        raise CodecBindingError("the bound table is absent from storage.")
    for name, field_codec in codec.fields.items():
        info = columns.get(codec.columns[name])
        if info is None:
            raise CodecBindingError("a bound column is absent from storage.")
        if info[0] != _SQLITE_STORAGE[field_codec.logical_type]:
            raise CodecBindingError("a bound column has the wrong storage type.")
        if info[1] is field_codec.nullable:
            raise CodecBindingError("a bound column has the wrong nullability.")


class _Provider(Protocol):
    """The configured provider surface the typed boundary composes with."""

    resources: Mapping[str, object]

    def fetch(self, request: QueryRequest) -> QueryPage[object]: ...

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...

    def begin(self, plan: SessionPlan) -> UnitOfWork: ...

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None: ...

    def decision_unit(self) -> object: ...


@dataclass(frozen=True, slots=True)
class _LogicalResourceColumns:
    columns: tuple[str, ...]


def _physical_column(codec: ValueCodec, field: str) -> str:
    physical = codec.columns.get(field)
    if physical is not None:
        return physical
    if field in codec.passthrough:
        return field
    raise FieldValueRejected(_UNKNOWN_FIELD)


class TypedProvider:
    """Apply bound codecs to reads and guarded writes of a configured provider."""

    def __init__(self, inner: object, codecs: Sequence[ValueCodec], *, database: Path) -> None:
        if not isinstance(cast(object, codecs), Sequence):
            raise CodecBindingError("codec bindings must be a sequence.")
        by_identity: dict[str, ValueCodec] = {}
        for codec in codecs:
            if type(codec) is not ValueCodec:
                raise CodecBindingError("every binding must be a ValueCodec.")
            if codec.storage is not StorageProfile.SQLITE:
                raise CodecBindingError("this provider only hosts SQLite codec bindings.")
            validate_codec_storage(codec, database)
            identity = codec.definition.identity
            if identity in by_identity:
                raise CodecBindingError("one definition cannot have two codec bindings.")
            by_identity[identity] = codec
        money_pins: dict[str, int] = {}
        for codec in by_identity.values():
            for field_codec in codec.fields.values():
                if field_codec.logical_type is not LogicalType.MONEY:
                    continue
                money_spec = cast(MoneySpec, field_codec.spec)
                pinned = money_pins.get(money_spec.currency)
                if pinned is not None and pinned != money_spec.exponent:
                    raise CodecBindingError(_CONFLICTING_PIN)
                money_pins[money_spec.currency] = money_spec.exponent
        raw: object = getattr(inner, "resources", None)
        resources: Mapping[str, object] | None = (
            cast(Mapping[str, object], raw) if isinstance(raw, Mapping) else None
        )
        physical_query_fields: set[str] = set()
        logical_resources = {} if resources is None else dict(resources)
        if resources is not None:
            for identity, codec in by_identity.items():
                binding = resources.get(identity)
                if binding is None or getattr(binding, "version", None) != codec.definition.version:
                    raise CodecBindingError("a codec does not match the provider's pinned version.")
                columns = getattr(binding, "columns", ())
                if isinstance(columns, Sequence):
                    available = set(cast(Sequence[object], columns))
                    logical = set(codec.fields)
                    physical = set(codec.columns.values())
                    if not logical <= available and physical <= available and physical != logical:
                        physical_query_fields.add(identity)
                        logical_resources[identity] = _LogicalResourceColumns(tuple(codec.fields))
        self._inner = cast(_Provider, inner)
        self._codecs = by_identity
        self._physical_query_fields = frozenset(physical_query_fields)
        self._physical_resources: Mapping[str, object] = (
            resources if resources is not None else MappingProxyType({})
        )
        self.resources: Mapping[str, object] = MappingProxyType(logical_resources)

    def storage_binding(self, definition: DefinitionKey) -> StorageBinding | None:
        """Delegate the exact storage binding to the wrapped real provider."""
        method = getattr(self._inner, "storage_binding", None)
        if not callable(method) or type(definition) is not DefinitionKey:
            return None
        try:
            binding = method(definition)
        except Exception:
            return None
        return binding if type(binding) is StorageBinding else None

    def codec_for(self, definition: DefinitionKey) -> ValueCodec | None:
        codec = self._codecs.get(definition.identity) if type(definition) is DefinitionKey else None
        return codec if codec is not None and codec.definition == definition else None

    def query_binding_fingerprint(self, definition: DefinitionKey) -> str | None:
        """Prove the codec and inner field map behind one logical query."""
        codec = self.codec_for(definition)
        if codec is None:
            return None
        inner = getattr(self._inner, "query_binding_fingerprint", None)
        inner_scope = inner(definition) if callable(inner) else None
        resource = self._physical_resources.get(definition.identity)
        resource_columns = getattr(resource, "columns", ())
        binding_scope = (
            None
            if resource is None
            else [
                getattr(resource, "version", None),
                getattr(resource, "table", None),
                list(cast(Sequence[object], resource_columns))
                if isinstance(resource_columns, Sequence)
                else [],
                getattr(resource, "key_column", None),
                getattr(resource, "version_column", None),
                getattr(resource, "tenant_column", None),
                getattr(resource, "scope_column", None),
            ]
        )
        fields: list[list[object]] = []
        for name, field_codec in codec.fields.items():
            spec = field_codec.spec
            pin: object = None
            if isinstance(spec, DecimalSpec):
                pin = ["decimal", spec.scale, spec.unit.value]
            elif isinstance(spec, MoneySpec):
                pin = ["money", spec.currency, spec.exponent]
            fields.append(
                [
                    name,
                    field_codec.logical_type.value,
                    pin,
                    codec.columns[name],
                    field_codec.nullable,
                ]
            )
        payload = json.dumps(
            [
                [definition.identity, definition.version],
                codec.revision,
                codec.storage.value,
                codec.table,
                fields,
                sorted(codec.passthrough),
                inner_scope,
                binding_scope,
                definition.identity in self._physical_query_fields,
            ],
            separators=(",", ":"),
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def _codec(self, definition: DefinitionKey) -> ValueCodec:
        codec = self.codec_for(definition)
        if codec is None:
            raise UnsupportedSecureQuery("no exact typed codec binding for this request.")
        return codec

    def _physical_field(self, codec: ValueCodec, field: str) -> str:
        return _physical_column(codec, field)

    def _physical_predicate(self, codec: ValueCodec, predicate: QueryPredicate) -> QueryPredicate:
        if type(predicate) is Comparison:
            return replace(predicate, field=self._physical_field(codec, predicate.field))
        if type(predicate) is AllOf:
            return AllOf(tuple(self._physical_predicate(codec, part) for part in predicate.parts))
        raise UnsupportedSecureQuery("unsupported query predicate.")

    def _row(self, codec: ValueCodec, row: QueryRow[object]) -> QueryRow[object]:
        if type(row) is not QueryRow or row.definition != codec.definition:
            raise FieldValueRejected(_BAD_STORED_TYPE)
        row_values: Mapping[str, object] = row.values
        if row.definition.identity in self._physical_query_fields:
            translated = dict(row.values)
            for logical, physical in codec.columns.items():
                if physical in translated:
                    translated[logical] = translated.pop(physical)
            row_values = translated
        values = codec.decode_values(row_values)
        return QueryRow.issue(
            row.definition, row.key, row.instance_version, values, provenance=issued_provenance(row)
        )

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        codec = self._codec(request.definition)
        predicate = None if request.predicate is None else codec.encode_predicate(request.predicate)
        order = request.order
        if request.definition.identity in self._physical_query_fields:
            if predicate is not None:
                predicate = self._physical_predicate(codec, predicate)
            order = replace(order, field=self._physical_field(codec, order.field))
        page = self._inner.fetch(replace(request, predicate=predicate, order=order))
        rows = tuple(self._row(codec, row) for row in page.rows)
        return QueryPage(rows=rows, count=page.count, next_cursor=page.next_cursor)

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        codec = self._codec(ref.definition)
        row = self._inner.resolve(ref, grant)
        return None if row is None else self._row(codec, row)

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        return TypedUnit(self._inner.begin(plan), self._codecs, self._physical_query_fields)

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        return self._inner.lookup(scope, request_key)

    def decision_unit(self) -> object:
        return self._inner.decision_unit()


class TypedUnit(TypedGuardCheck):
    """One open transaction whose values pass through the bound codec."""

    def __init__(
        self,
        inner: UnitOfWork,
        codecs: Mapping[str, ValueCodec],
        physical_query_fields: frozenset[str] = frozenset(),
    ) -> None:
        self._inner = inner
        self._codecs = codecs
        self._physical_query_fields = physical_query_fields
        self._physical_column = _physical_column

    @property
    def transaction(self) -> str:
        return self._inner.transaction

    def lookup(self, scope: RequestScope, request_key: str) -> LedgerEntry | None:
        return cast(LedgerUnitOfWork, self._inner).lookup(scope, request_key)

    def record(self, entry: LedgerEntry) -> None:
        cast(LedgerUnitOfWork, self._inner).record(entry)

    def record_effect(self, envelope: EffectEnvelope) -> bool:
        return cast(OutboxUnitOfWork, self._inner).record_effect(envelope)

    def record_audit(self, fact: AuditFact) -> None:
        record_audit = getattr(self._inner, "record_audit", None)
        if not callable(record_audit):
            raise TransactionUnavailable("the wrapped transaction cannot record audit facts.")
        record_audit(fact)

    def apply(self, write: GuardedWrite) -> ApplyResult:
        codec = self._codecs.get(write.resource)
        if codec is None:
            raise FieldValueRejected(_UNKNOWN_FIELD)
        encoded = codec.encode_write(write)
        if write.resource in self._physical_query_fields:
            encoded = replace(
                encoded,
                changes=tuple(
                    replace(item, column=_physical_column(codec, item.column))
                    for item in encoded.changes
                ),
                conditions=tuple(
                    replace(item, column=_physical_column(codec, item.column))
                    for item in encoded.conditions
                ),
            )
        return self._inner.apply(encoded)

    def commit(self) -> None:
        self._inner.commit()

    def rollback(self) -> None:
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()


__all__ = [
    "KeyUniquenessProof",
    "ObjectMaterializer",
    "ObjectReadGate",
    "TypedProvider",
    "TypedUnit",
    "inspect_unique_key",
    "validate_codec_storage",
]
