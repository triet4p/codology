"""Typed object materialization at the authorized read boundary.

This is the runtime surface for typed object instances. It composes one pinned
logical schema with the codec bindings of the same exact definition, then
builds sealed, immutable handles from authorized rows, typed projections and
engine-resolved objects. Every handle carries a logical key bound to its
definition and tenant, and a state revision that is distinct from the
definition version. Values are decoded eagerly; an issued object performs no
provider work, holds no grant and never fills a missing or denied value.

Keys, field authority and the proof of a physical unique `(tenant, key)`
constraint are bound once by the host into an ``ObjectMaterializer`` and an
``ObjectReadGate``; callers of the public gate cannot replace them per request.
Uniqueness across pages, requests and processes comes from that database
constraint, proven by DDL inspection of one exact file — not from an in-process
set or from a path the caller supplies. Before any provider work, the gate
requires the provider to declare the file identity and physical table and
columns it reads, and refuses a proof from any other file or mapping, even one
with identical DDL. If no such constraint is proven, no object is issued.
Seals and provenance are in-process misuse guards, not a Python sandbox: the
enforced boundary is the live grant recheck at resolve/invoke, provider
tenant/scope filtering and the database constraint. A caller who constructs
its own gate is acting as the host, which this surface does not claim to
prevent.

The FIELD mapping under ``conformance`` is a fixture utility used to exercise
renamed physical columns. It is not part of this runtime surface and no typed
capability is inferred from it.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Protocol, cast

from codology.read.query import (
    AllOf,
    Comparison,
    DefinitionKey,
    Issuance,
    OrderBy,
    Principal,
    QueryPredicate,
    QueryRow,
    ReadGrant,
    SecureQueryProvider,
    VersionedRef,
    authorize_read,
    issued_provenance,
)
from codology.read.schema import (
    FieldAuthority,
    LogicalSchema,
    ReadProjection,
    ReadRequest,
    checked_fields,
    query_projection,
)
from codology.storage import StorageBinding, StorageIdentity, StorageIdentityError
from codology.value_codec import ValueCodec

_SEAL: object = object()
_PROOF_SEAL: object = object()
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ObjectMaterializationError(ValueError):
    """A read cannot become a typed object; nothing is issued or exposed."""


@dataclass(frozen=True, slots=True)
class LogicalKey:
    """A host-issued key bound to one exact definition and one tenant."""

    definition: DefinitionKey
    tenant: str
    value: str

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise ObjectMaterializationError("a logical key needs a version-explicit definition.")
        for label, text in (("tenant", self.tenant), ("key", self.value)):
            if type(text) is not str or not text.strip():
                raise ObjectMaterializationError(f"a logical key needs a non-empty {label}.")

    def __repr__(self) -> str:
        return f"LogicalKey(definition={self.definition!r}, tenant=<redacted>, key=<redacted>)"


@dataclass(frozen=True, slots=True, eq=False)
class TypedObject[T]:
    """A sealed, immutable typed instance of one authorized read.

    The handle is a bounded working set for one request. ``ref`` is a typed
    handle back to the source row and carries no authority; resolve and invoke
    always check live authority again. The seal is a misuse guard, not a
    security boundary.
    """

    definition: DefinitionKey
    key: str
    tenant: str
    instance_version: int
    values: Mapping[str, object]
    _seal: object = field(repr=False, compare=False)
    _provenance: Issuance = field(repr=False, compare=False)
    _codec_revision: int = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _SEAL:
            raise ObjectMaterializationError("typed objects are issued by an authorized read.")
        if type(self.definition) is not DefinitionKey:
            raise ObjectMaterializationError("a typed object needs a version-explicit definition.")
        if type(self.instance_version) is not int:
            raise ObjectMaterializationError("a typed object needs an integer state revision.")
        if type(self._codec_revision) is not int:
            raise ObjectMaterializationError("a typed object needs an integer codec revision.")
        if not isinstance(cast(object, self.values), Mapping):
            raise ObjectMaterializationError("typed values must be a mapping.")
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    @property
    def identity(self) -> LogicalKey:
        return LogicalKey(self.definition, self.tenant, self.key)

    @property
    def revision(self) -> int:
        """The state revision of the source row, not the definition version."""
        return self.instance_version

    @property
    def codec_revision(self) -> int:
        return self._codec_revision

    @property
    def ref(self) -> VersionedRef[T]:
        return cast(
            VersionedRef[T],
            VersionedRef.issue(
                self.definition,
                self.key,
                self.instance_version,
                provenance=self._provenance,
            ),
        )

    def __getattr__(self, name: str) -> object:
        values = object.__getattribute__(self, "values")
        if name in values:
            return values[name]
        raise AttributeError("this typed object has no such field.")

    def __dir__(self) -> list[str]:
        return sorted(
            {
                "codec_revision",
                "definition",
                "identity",
                "instance_version",
                "key",
                "ref",
                "revision",
                "tenant",
                "values",
                *self.values,
            }
        )

    def __repr__(self) -> str:
        return (
            f"TypedObject(definition={self.definition!r}, "
            f"fields={tuple(self.values)!r}, revision={self.instance_version!r})"
        )


class KeyAuthority(Protocol):
    """Current host authority over which logical keys exist for a definition."""

    def permits(self, definition: DefinitionKey, tenant: str, key: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class KeyEntry:
    """One host-issued logical key for a definition and tenant."""

    definition: DefinitionKey
    tenant: str
    key: str

    def __post_init__(self) -> None:
        _ = LogicalKey(self.definition, self.tenant, self.key)


@dataclass(frozen=True, slots=True)
class KeyLedger:
    """Immutable in-memory allowlist; durable lifecycle belongs to the host registry."""

    entries: tuple[KeyEntry, ...]
    _issued: frozenset[tuple[str, str, str]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        entries = tuple(self.entries)
        issued: set[tuple[str, str, str]] = set()
        for entry in entries:
            if type(entry) is not KeyEntry:
                raise ObjectMaterializationError("a key ledger needs explicit key entries.")
            triple = (entry.definition.identity, entry.tenant, entry.key)
            if triple in issued:
                raise ObjectMaterializationError(
                    "a logical key is issued twice for one definition and tenant."
                )
            issued.add(triple)
        object.__setattr__(self, "entries", entries)
        object.__setattr__(self, "_issued", frozenset(issued))

    def permits(self, definition: DefinitionKey, tenant: str, key: str) -> bool:
        return (definition.identity, tenant, key) in self._issued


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


@dataclass(frozen=True, slots=True)
class TypedPage[T]:
    """A page of typed objects with the count and cursor of the same query."""

    objects: tuple[TypedObject[T], ...]
    count: int | None
    next_cursor: str | None


class ResolvedView(Protocol):
    """The engine-resolved shape a handler uses to materialize a typed object."""

    @property
    def definition(self) -> DefinitionKey: ...

    @property
    def key(self) -> str: ...

    @property
    def version(self) -> int: ...

    @property
    def values(self) -> Mapping[str, object]: ...

    @property
    def ref(self) -> VersionedRef[object]: ...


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
        return TypedObject(
            identity.definition,
            identity.value,
            identity.tenant,
            revision,
            values,
            _SEAL,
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
        )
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


__all__ = [
    "KeyAuthority",
    "KeyEntry",
    "KeyLedger",
    "KeyUniquenessProof",
    "LogicalKey",
    "ObjectMaterializationError",
    "ObjectMaterializer",
    "ObjectReadGate",
    "TypedObject",
    "TypedPage",
    "inspect_unique_key",
]
