"""PostgreSQL typed reads for a bound ``ValueCodec`` (conformance only).

The shipped ``TypedProvider`` preflights SQLite storage. This counterpart binds
the same public codec to an isolated server schema, refuses a codec whose
physical columns or nullability differ, and decodes through the existing
``ValueCodec`` so the value matrix is identical to the SQLite path.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from typing import cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology.adapters.value_codec import (
    CodecBindingError,
    StorageProfile,
    ValueCodec,
)
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from codology.read.query import (
    QueryPage,
    QueryRequest,
    QueryRow,
    ReadGrant,
    VersionedRef,
    issued_provenance,
)
from conformance.fieldmap import FieldMap
from conformance.postgres import PostgresConfig, PostgresReadProvider

_PG_TYPES: dict[LogicalType, frozenset[str]] = {
    LogicalType.TEXT: frozenset({"text", "character varying"}),
    LogicalType.INTEGER: frozenset({"bigint", "integer", "smallint"}),
    LogicalType.BOOLEAN: frozenset({"boolean"}),
    LogicalType.DECIMAL: frozenset({"bigint"}),
    LogicalType.MONEY: frozenset({"bigint"}),
    LogicalType.DATE: frozenset({"bigint"}),
    LogicalType.INSTANT: frozenset({"bigint"}),
    LogicalType.DURATION: frozenset({"bigint"}),
}


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def validate_codec_storage(codec: ValueCodec, config: PostgresConfig, schema: str) -> None:
    """Preflight table, physical columns, storage types and nullability."""
    if codec.storage is not StorageProfile.POSTGRESQL:
        raise CodecBindingError("this preflight expects a PostgreSQL codec binding.")
    with closing(_connect(config.observer_dsn)) as connection:
        found = connection.execute(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s",
            (schema, codec.table),
        ).fetchall()
    columns = {
        str(row["column_name"]): (str(row["data_type"]), str(row["is_nullable"]) == "YES")
        for row in found
    }
    if not columns:
        raise CodecBindingError("the bound table is absent from storage.")
    for name, field in codec.fields.items():
        found_type = columns.get(codec.columns[name])
        if found_type is None:
            raise CodecBindingError("a bound column is absent from storage.")
        if found_type[0] not in _PG_TYPES[field.logical_type]:
            raise CodecBindingError("a bound column has the wrong storage type.")
        if found_type[1] is not field.nullable:
            raise CodecBindingError("a bound column has the wrong nullability.")


class PostgresTypedProvider:
    """Apply the public ``ValueCodec`` to a real PostgreSQL read provider."""

    def __init__(
        self,
        inner: PostgresReadProvider,
        codecs: Sequence[ValueCodec],
        *,
        config: PostgresConfig,
        schema: str,
        maps: Sequence[FieldMap],
    ) -> None:
        by_identity: dict[str, ValueCodec] = {}
        for codec in codecs:
            validate_codec_storage(codec, config, schema)
            if codec.definition.identity in by_identity:
                raise CodecBindingError("one definition cannot have two typed bindings.")
            by_identity[codec.definition.identity] = codec
        self._inner = inner
        self._codecs = by_identity
        self._maps = {mapping.identity: mapping for mapping in maps}

    def codec_for(self, definition: DefinitionKey) -> ValueCodec | None:
        codec = self._codecs.get(definition.identity) if type(definition) is DefinitionKey else None
        return codec if codec is not None and codec.definition == definition else None

    def _codec(self, definition: DefinitionKey) -> ValueCodec:
        codec = self.codec_for(definition)
        if codec is None:
            raise CodecBindingError("no exact typed codec binding for this request.")
        return codec

    def _row(self, codec: ValueCodec, row: QueryRow[object]) -> QueryRow[object]:
        return QueryRow.issue(
            row.definition,
            row.key,
            row.instance_version,
            codec.decode_values(row.values),
            provenance=issued_provenance(row),
        )

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        codec = self._codec(request.definition)
        predicate = None if request.predicate is None else codec.encode_predicate(request.predicate)
        page = self._inner.fetch(replace(request, predicate=predicate))
        return QueryPage(
            rows=tuple(self._row(codec, row) for row in page.rows),
            count=page.count,
            next_cursor=page.next_cursor,
        )

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None:
        codec = self._codec(ref.definition)
        row = self._inner.resolve(ref, grant)
        return None if row is None else self._row(codec, row)

    def query_binding_fingerprint(self, definition: DefinitionKey) -> str | None:
        codec = self.codec_for(definition)
        mapping = self._maps.get(definition.identity) if codec is not None else None
        if codec is None or mapping is None or mapping.definition_version != definition.version:
            return None
        fields: list[list[object]] = []
        for name, field in codec.fields.items():
            spec = field.spec
            pin: object = None
            if spec is not None:
                pin = [
                    type(spec).__name__,
                    getattr(spec, "scale", None),
                    getattr(spec, "unit", None),
                    getattr(spec, "currency", None),
                    getattr(spec, "exponent", None),
                ]
            fields.append(
                [name, field.logical_type.value, pin, codec.columns[name], field.nullable]
            )
        payload = json.dumps(
            [
                [definition.identity, definition.version],
                codec.revision,
                codec.storage.value,
                codec.table,
                fields,
                sorted(mapping.fields.items()),
                mapping.key_column,
                mapping.version_column,
                mapping.tenant_column,
                mapping.scope_column,
            ],
            separators=(",", ":"),
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(payload.encode()).hexdigest()


def observer_snapshot(
    config: PostgresConfig, schema: str, tables: Sequence[str]
) -> Mapping[str, tuple[Mapping[str, object], ...]]:
    result: dict[str, tuple[Mapping[str, object], ...]] = {}
    with closing(_connect(config.observer_dsn)) as connection:
        connection.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        for table in tables:
            rows = connection.execute(
                sql.SQL("SELECT * FROM {} ORDER BY 1").format(sql.Identifier(table))
            ).fetchall()
            result[table] = tuple(cast(Mapping[str, object], row) for row in rows)
    return {name: tuple(dict(row) for row in rows) for name, rows in result.items()}


__all__ = ["PostgresTypedProvider", "observer_snapshot", "validate_codec_storage"]
