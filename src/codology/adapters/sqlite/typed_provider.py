"""SQLite-backed typed object materialization at the authorized read boundary.

The logical object and key records live in :mod:`codology.read.typed_object`.
This module owns the parts that require an exact sealed SQLite proof: file
identity and DDL inspection for ``(tenant, key)`` uniqueness, and the
materializer/gate that binds a provider to that proof before any object is
issued. Uniqueness across pages, requests and processes comes from the proven
database constraint, not from an in-process set or a caller-supplied path.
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
from typing import cast

from codology.adapters.sqlite.storage import (
    StorageBinding,
    StorageIdentity,
    StorageIdentityError,
)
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
from codology.read.typed_object import (
    KeyAuthority,
    LogicalKey,
    ObjectMaterializationError,
    TypedObject,
    TypedPage,
    ResolvedView,
    issue_typed_object,
)
from codology.value_codec import ValueCodec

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
    "KeyUniquenessProof",
    "ObjectMaterializer",
    "ObjectReadGate",
    "inspect_unique_key",
]
