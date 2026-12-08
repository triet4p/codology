"""SQLite execution of one admitted global whole-set read.

One bound read-only SQLite binding executes every admitted member in one
statement with exact typed comparators and a coherent filtered count.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from json import dumps, loads
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.set_read_active import check_active_sets
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    AllOf,
    Comparison,
    QueryPage,
    QueryPredicate,
    QueryRow,
    issue_provenance,
)
from codology.read.set_read_compare import (
    CanonicalKeyComparator,
    decode_canonical_key,
    decode_utc_instant,
    encode_canonical_key,
    encode_utc_instant,
    require_canonical_key,
)
from codology.read.set_read_contract import (
    AdmittedMember,
    AdmittedSetRead,
    SetComparator,
    SetFieldBinding,
    SetMemberBinding,
    SetReadCapability,
    member_binding_digest,
)

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_OPERATORS = frozenset({"==", "!=", ">", ">=", "<", "<="})
_CURSOR_KEY = secrets.token_bytes(32)
_KEY_COMPARATOR = CanonicalKeyComparator()


class _DataRefused(Exception):
    pass


def _refused() -> CodologyError:
    return CodologyError(ErrorCode.UNAVAILABLE, ErrorPhase.READ)


def _unsupported() -> CodologyError:
    return CodologyError(ErrorCode.UNSUPPORTED, ErrorPhase.READ)


def _identifier(value: object, label: str) -> str:
    if type(value) is not str or not _IDENTIFIER.fullmatch(value):
        raise _unsupported()
    return value


def _quoted(value: str) -> str:
    return '"' + value + '"'


def _document(value: object) -> str:
    return dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _type_id(value: type[object]) -> str:
    return f"{value.__module__}.{value.__qualname__}"


def _digest(value: object) -> str:
    return hashlib.sha256(_document(value).encode("utf-8")).hexdigest()


def _table_digest(record: SetReadTableBinding) -> str:
    return _digest(
        [
            [record.definition.identity, record.definition.version],
            record.member_binding.revision,
            record.table,
            record.key_column,
            record.version_column,
            record.tenant_column,
            record.scope_column,
        ]
    )


@dataclass(frozen=True, slots=True)
class SetReadTableBinding:
    definition: DefinitionKey
    member_binding: SetMemberBinding
    table: str
    key_column: str
    version_column: str
    tenant_column: str
    scope_column: str
    revision: str

    def __post_init__(self) -> None:
        if type(self.definition) is not DefinitionKey:
            raise TypeError("definition must be a version-explicit DefinitionKey.")
        if type(self.member_binding) is not SetMemberBinding:
            raise TypeError("member_binding must be a SetMemberBinding.")
        if self.member_binding.definition != self.definition:
            raise ValueError("the table binding must name its member binding's definition.")
        _identifier(self.table, "table")
        _identifier(self.key_column, "key column")
        _identifier(self.version_column, "version column")
        _identifier(self.tenant_column, "tenant column")
        _identifier(self.scope_column, "scope column")

    @classmethod
    def seal(
        cls,
        *,
        definition: DefinitionKey,
        member_binding: SetMemberBinding,
        table: str,
        key_column: str,
        version_column: str,
        tenant_column: str,
        scope_column: str,
    ) -> SetReadTableBinding:
        record = cls(
            definition,
            member_binding,
            table,
            key_column,
            version_column,
            tenant_column,
            scope_column,
            "",
        )
        return replace(record, revision=_table_digest(record))


@dataclass(frozen=True, slots=True)
class SQLiteSetReadBinding:
    tables: tuple[SetReadTableBinding, ...]
    max_steps: int
    revision: str

    def __post_init__(self) -> None:
        tables = tuple(self.tables)
        if not tables or any(type(table) is not SetReadTableBinding for table in tables):
            raise ValueError("tables must hold at least one SetReadTableBinding.")
        definitions = tuple(table.definition for table in tables)
        if len(set(definitions)) != len(definitions):
            raise ValueError("each member definition may be bound once.")
        if type(self.max_steps) is not int or self.max_steps < 1:
            raise ValueError("max_steps must be a positive work bound.")
        ordered = tuple(
            sorted(tables, key=lambda table: (table.definition.identity, table.definition.version))
        )
        object.__setattr__(self, "tables", ordered)

    @classmethod
    def seal(cls, tables: Sequence[SetReadTableBinding], *, max_steps: int) -> SQLiteSetReadBinding:
        binding = cls(tuple(tables), max_steps, "")
        return replace(
            binding,
            revision=_digest(
                [
                    max_steps,
                    [
                        [[table.definition.identity, table.definition.version], table.revision]
                        for table in binding.tables
                    ],
                ]
            ),
        )


def _codec(field: SetFieldBinding) -> str:
    if field.logical_type is str and field.unit is None:
        return "text"
    if field.logical_type is datetime and field.unit == "utc":
        return "instant"
    raise _unsupported()


def _decode_raw(value: object, codec: str) -> object:
    if value is None:
        raise _DataRefused()
    if codec == "text":
        if type(value) is not str:
            raise _DataRefused()
        return value
    if codec == "instant":
        return decode_utc_instant(value)
    if codec == "key":
        return decode_canonical_key(value)
    raise _DataRefused()


def _value_token(value: object, codec: str) -> str:
    if codec == "text":
        if type(value) is not str:
            raise _DataRefused()
        return "s:" + dumps(value, ensure_ascii=False, separators=(",", ":"))
    if codec == "instant":
        return "i:" + encode_utc_instant(value)
    raise _DataRefused()


def _decode_token(token: object, codec: str) -> object:
    if type(token) is not str or len(token) < 3:
        raise _DataRefused()
    prefix, payload = token[0], token[2:]
    if prefix == "k" and codec == "key":
        return decode_canonical_key(token)
    if prefix == "s" and codec == "text":
        value = loads(payload)
        if type(value) is not str:
            raise _DataRefused()
        return value
    if prefix == "i" and codec == "instant":
        return decode_utc_instant(payload)
    raise _DataRefused()


def _guard[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    def wrapped(*values: P.args, **kwargs: P.kwargs) -> R:
        try:
            return function(*values, **kwargs)
        except Exception as exc:
            raise _DataRefused() from exc

    return wrapped


def _order_token_handler(codec: str) -> Callable[[object], str]:
    def token(raw: object) -> str:
        return _value_token(_decode_raw(raw, codec), codec)

    return _guard(token)


def _version_handler(raw: object) -> int:
    if type(raw) is not int or raw < 0:
        raise _DataRefused()
    return raw


def _key_handler(raw: object) -> str:
    return encode_canonical_key(raw)


def _as_int(value: object) -> int:
    if type(value) is not int:
        raise _DataRefused()
    return value


def _predicate_handler(
    codec: str, comparator: SetComparator
) -> Callable[[object, object, object], int]:
    def matches(raw: object, operation: object, operand: object) -> int:
        if type(operation) is not str or operation not in _OPERATORS:
            raise _DataRefused()
        left = _decode_raw(raw, codec)
        right = _decode_token(operand, codec)
        order = comparator.compare(left, right)
        if operation == "==":
            return int(order == 0)
        if operation == "!=":
            return int(order != 0)
        if operation == ">":
            return int(order > 0)
        if operation == ">=":
            return int(order >= 0)
        if operation == "<":
            return int(order < 0)
        return int(order <= 0)

    return _guard(matches)


def _collation_handler(codec: str, comparator: SetComparator) -> Callable[[object, object], int]:
    def compare(left: object, right: object) -> int:
        return comparator.compare(_decode_token(left, codec), _decode_token(right, codec))

    return _guard(compare)


def _after_handler(
    codec: str, comparator: SetComparator, count: int
) -> Callable[[object, object, object, object, object], int]:
    def after(
        order_token: object, rank: object, key_token: object, payload: object, direction: object
    ) -> int:
        if type(rank) is not int or not 0 <= rank < count:
            raise _DataRefused()
        if type(direction) is not str or direction not in ("asc", "desc"):
            raise _DataRefused()
        if type(payload) is not str:
            raise _DataRefused()
        decoded = cast(object, loads(payload))
        if not isinstance(decoded, list) or len(cast(list[object], decoded)) != 3:
            raise _DataRefused()
        after_order, after_rank, after_key = cast(list[object], decoded)
        if (
            type(after_rank) is not int
            or not 0 <= after_rank < count
            or type(after_order) is not str
            or type(after_key) is not str
        ):
            raise _DataRefused()
        order = comparator.compare(
            _decode_token(order_token, codec), _decode_token(after_order, codec)
        )
        if order != 0:
            return int(order > 0 if direction == "asc" else order < 0)
        if rank != after_rank:
            return int(rank > after_rank)
        key = _KEY_COMPARATOR.compare(
            _decode_token(key_token, "key"), _decode_token(after_key, "key")
        )
        return int(key > 0)

    return _guard(after)


def _comparisons(predicate: QueryPredicate | None) -> tuple[Comparison, ...]:
    if predicate is None:
        return ()
    if type(predicate) is Comparison:
        return (predicate,)
    if type(predicate) is AllOf:
        found: list[Comparison] = []
        for part in predicate.parts:
            found.extend(_comparisons(part))
        return tuple(found)
    raise _unsupported()


def _issue_cursor(scope: str, order_token: str, rank: int, key_token: str) -> str:
    position = [scope, order_token, rank, key_token]
    document = _document(position).encode("utf-8")
    signature = hmac.new(_CURSOR_KEY, document, hashlib.sha256).hexdigest()
    payload = _document([position, signature]).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _read_cursor(cursor: object, scope: str) -> tuple[str, int, str]:
    if type(cursor) is not str or not cursor:
        raise _refused()
    try:
        decoded = cast(object, loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))))
        if not isinstance(decoded, list) or len(cast(list[object], decoded)) != 2:
            raise _DataRefused()
        position, signature = cast(list[object], decoded)
        if type(signature) is not str:
            raise _DataRefused()
        expected = hmac.new(
            _CURSOR_KEY, _document(position).encode("utf-8"), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise _DataRefused()
        if not isinstance(position, list) or len(cast(list[object], position)) != 4:
            raise _DataRefused()
        found_scope, order_token, rank, key_token = cast(list[object], position)
    except (TypeError, ValueError, UnicodeDecodeError, _DataRefused) as exc:
        raise _refused() from exc
    if found_scope != scope or type(order_token) is not str or type(key_token) is not str:
        raise _refused()
    if type(rank) is not int or rank < 0:
        raise _refused()
    return order_token, rank, key_token


@dataclass(frozen=True, slots=True)
class _Compiled:
    order_codec: str
    order_collation: str
    key_collation: str
    after_name: str
    predicates: Mapping[tuple[int, str], str]
    projections: Mapping[tuple[int, str], str]
    order_names: Mapping[int, str]
    key_names: Mapping[int, str]
    version_names: Mapping[int, str]


class SQLiteSetReadDriver:
    def __init__(
        self,
        *,
        database: Path,
        connection: sqlite3.Connection,
        binding: SQLiteSetReadBinding,
        cancel: Callable[[], bool] | None = None,
    ) -> None:
        if cancel is not None and not callable(cancel):
            raise TypeError("cancel must be a callable or None.")
        path = database.resolve()
        if not path.is_file():
            raise _refused()
        try:
            attached = connection.execute("PRAGMA database_list").fetchall()
            if not attached or not isinstance(attached[0][2], str):
                raise _refused()
            if Path(attached[0][2]).resolve() != path:
                raise _refused()
            connection.execute("PRAGMA query_only = ON")
        except sqlite3.Error as exc:
            raise _refused() from exc
        self._database = path
        self._connection = connection
        self._binding = binding
        self._cancel = cancel

    def _check_session(self) -> None:
        try:
            found = self._connection.execute("PRAGMA query_only").fetchone()
        except sqlite3.Error as exc:
            raise _refused() from exc
        if found is None or found[0] != 1:
            raise _refused()

    def _compile(self, request: AdmittedSetRead) -> _Compiled:
        members = tuple(
            sorted(
                request.members,
                key=lambda member: (member.definition.identity, member.definition.version),
            )
        )
        tables = self._binding.tables
        order_field = request.request.order.field
        signatures: set[tuple[str, str, type[object]]] = set()
        for member, table in zip(members, tables, strict=True):
            if (
                table.definition != member.definition
                or table.member_binding.definition != member.definition
                or table.member_binding.contract != request.contract
                or member_binding_digest(table.member_binding) != member.mapping_revision
            ):
                raise _unsupported()
            if SetReadCapability.READ_VIEW not in member.capabilities:
                raise _unsupported()
            if request.request.limit > member.bounds.max_limit:
                raise _unsupported()
            field = table.member_binding.fields.get(order_field)
            if field is None or field.comparator is None:
                raise _unsupported()
            if field.comparator.revision != member.order_comparator.revision:
                raise _unsupported()
            codec = _codec(field)
            comparator = member.order_comparator
            signatures.add((codec, comparator.revision, comparator.logical_type))
        if len(signatures) != 1:
            raise _unsupported()
        order_codec = next(iter(signatures))[0]

        connection = self._connection
        predicates: dict[tuple[int, str], str] = {}
        projections: dict[tuple[int, str], str] = {}
        order_names: dict[int, str] = {}
        key_names: dict[int, str] = {}
        version_names: dict[int, str] = {}
        predicate_codecs: dict[str, tuple[str, SetComparator]] = {}
        projection_codecs: dict[str, str] = {}
        for comparison in _comparisons(request.request.predicate):
            if comparison.field in predicate_codecs:
                continue
            codec, comparator = self._member_codec(members, tables, comparison.field)
            predicate_codecs[comparison.field] = (codec, comparator)
        for name in request.request.projection:
            projection_codecs[name] = self._member_codec(members, tables, name)[0]

        try:
            for index, (member, table) in enumerate(zip(members, tables, strict=True)):
                order_field_binding = table.member_binding.fields[order_field]
                order_name = f"set_read_order_{index}"
                key_name = f"set_read_key_{index}"
                version_name = f"set_read_version_{index}"
                connection.create_function(
                    order_name,
                    1,
                    _order_token_handler(_codec(order_field_binding)),
                    deterministic=True,
                )
                connection.create_function(key_name, 1, _guard(_key_handler), deterministic=True)
                connection.create_function(
                    version_name, 1, _guard(_version_handler), deterministic=True
                )
                connection.create_collation(
                    f"exact_order_{index}",
                    _collation_handler(order_codec, member.order_comparator),
                )
                connection.create_collation("exact_key", _collation_handler("key", _KEY_COMPARATOR))
                order_names[index] = order_name
                key_names[index] = key_name
                version_names[index] = version_name
                for field_name, (codec, comparator) in predicate_codecs.items():
                    name = f"set_read_pred_{index}_{len(predicates)}"
                    connection.create_function(
                        name, 3, _predicate_handler(codec, comparator), deterministic=True
                    )
                    predicates[(index, field_name)] = name
                for field_name, codec in projection_codecs.items():
                    name = f"set_read_proj_{index}_{len(projections)}"
                    connection.create_function(
                        name, 1, _order_token_handler(codec), deterministic=True
                    )
                    projections[(index, field_name)] = name
            connection.create_function(
                "set_read_after",
                5,
                _after_handler(
                    order_codec,
                    members[0].order_comparator,
                    len(members),
                ),
                deterministic=True,
            )
        except sqlite3.Error as exc:
            raise _refused() from exc

        return _Compiled(
            order_codec,
            "exact_order_0",
            "exact_key",
            "set_read_after",
            predicates,
            projections,
            order_names,
            key_names,
            version_names,
        )

    def _member_codec(
        self,
        members: Sequence[AdmittedMember],
        tables: Sequence[SetReadTableBinding],
        field: str,
    ) -> tuple[str, SetComparator]:
        codecs: set[str] = set()
        revisions: set[str] = set()
        comparator: SetComparator | None = None
        for _, table in zip(members, tables, strict=True):
            binding = table.member_binding.fields.get(field)
            if binding is None or binding.comparator is None:
                raise _unsupported()
            codecs.add(_codec(binding))
            revisions.add(binding.comparator.revision)
            comparator = binding.comparator
        if len(codecs) != 1 or len(revisions) != 1 or comparator is None:
            raise _unsupported()
        return next(iter(codecs)), comparator

    def _cursor_scope(self, request: AdmittedSetRead, compiled: _Compiled) -> str:
        return _digest(
            [
                request.revision,
                self._binding.revision,
                [table.revision for table in self._binding.tables],
                [
                    [member.definition.identity, member.definition.version]
                    for member in request.members
                ],
                [
                    None if member.active_set is None else list(member.active_set.scope())
                    for member in request.members
                ],
                [
                    compiled.order_codec,
                    _type_id(request.members[0].order_comparator.logical_type),
                    _KEY_COMPARATOR.revision,
                ],
            ]
        )

    def _base_conditions(
        self,
        request: AdmittedSetRead,
        compiled: _Compiled,
        members: Sequence[AdmittedMember],
        tables: Sequence[SetReadTableBinding],
        index: int,
    ) -> tuple[list[str], list[object]]:
        member, table = members[index], tables[index]
        placeholders = ", ".join("?" for _ in member.scopes)
        conditions = [
            f"t.{_quoted(table.tenant_column)} = ?",
            f"t.{_quoted(table.scope_column)} IN ({placeholders})",
        ]
        parameters: list[object] = [member.tenant, *member.scopes]
        for comparison in _comparisons(request.request.predicate):
            column = table.member_binding.fields[comparison.field].column
            codec, _ = self._member_codec(members, tables, comparison.field)
            conditions.append(
                f"{compiled.predicates[(index, comparison.field)]}({_quoted(column)}, ?, ?) = 1"
            )
            parameters.extend([comparison.op, _value_token(comparison.value, codec)])
        return conditions, parameters

    def _statement(
        self,
        request: AdmittedSetRead,
        compiled: _Compiled,
        after: tuple[str, int, str] | None,
    ) -> tuple[str, tuple[object, ...]]:
        members = tuple(
            sorted(
                request.members,
                key=lambda member: (member.definition.identity, member.definition.version),
            )
        )
        tables = self._binding.tables
        projections = request.request.projection
        selects: list[str] = []
        parameters: list[object] = []
        for index, (member, table) in enumerate(zip(members, tables, strict=True)):
            selected: list[str] = []
            for position, field in enumerate(projections):
                column = table.member_binding.fields[field].column
                selected.append(
                    f"{compiled.projections[(index, field)]}({_quoted(column)}) AS p{position}"
                )
            order_column = table.member_binding.fields[request.request.order.field].column
            selected.extend(
                [
                    f"{compiled.order_names[index]}({_quoted(order_column)}) AS o",
                    f"{compiled.key_names[index]}({_quoted(table.key_column)}) AS k",
                    f"{compiled.version_names[index]}({_quoted(table.version_column)}) AS v",
                    f"t.{_quoted(table.tenant_column)} AS tn",
                    f"t.{_quoted(table.scope_column)} AS sc",
                    f"{index} AS r",
                ]
            )
            conditions, values = self._base_conditions(request, compiled, members, tables, index)
            parameters.extend(values)
            claim = member.active_set
            if claim is not None:
                state_table = _identifier(claim.state_table, "state table")
                state_definition = _identifier(claim.definition_column, "definition column")
                state_tenant = _identifier(claim.tenant_column, "state tenant column")
                state_key = _identifier(claim.key_column, "state key column")
                state_column = _identifier(claim.state_column, "state column")
                conditions.append(
                    f"EXISTS (SELECT 1 FROM {_quoted(state_table)} AS state "
                    f"WHERE state.{_quoted(state_definition)} = ? "
                    f"AND state.{_quoted(state_tenant)} = t.{_quoted(table.tenant_column)} "
                    f"AND state.{_quoted(state_key)} = t.{_quoted(table.key_column)} "
                    f"AND state.{_quoted(state_column)} = ?)"
                )
                parameters.extend([claim.definition_identity, claim.active_state])
            selects.append(
                f"SELECT {', '.join(selected)} FROM {_quoted(table.table)} AS t "
                f"WHERE {' AND '.join(conditions)}"
            )

        page_where = ""
        if after is not None:
            page_where = f" WHERE {compiled.after_name}(o, r, k, ?, ?) = 1"
            parameters.extend(
                [_document([after[0], after[1], after[2]]), request.request.order.direction]
            )
        parameters.append(request.request.limit + 1)

        direction = "ASC" if request.request.order.direction == "asc" else "DESC"
        statement = (
            f"WITH filtered AS ({' UNION ALL '.join(selects)}), "
            f"metrics AS (SELECT COUNT(*) AS total FROM filtered), "
            f"page AS (SELECT * FROM filtered{page_where} "
            f"ORDER BY o COLLATE {compiled.order_collation} {direction}, r ASC, "
            f"k COLLATE {compiled.key_collation} ASC LIMIT ?), "
            f"anchor AS (SELECT 1 AS one) "
            f"SELECT p.r, p.k, p.v, p.tn, p.sc, p.o, m.total, "
            + ", ".join(f"p.p{position}" for position in range(len(projections)))
            + " FROM metrics AS m CROSS JOIN anchor LEFT JOIN page AS p ON anchor.one = 1 "
            f"ORDER BY p.o COLLATE {compiled.order_collation} {direction}, p.r ASC, "
            f"p.k COLLATE {compiled.key_collation} ASC"
        )
        return statement, tuple(parameters)

    def _run(self, statement: str, parameters: tuple[object, ...]) -> list[tuple[object, ...]]:
        steps = 0

        def progress() -> int:
            nonlocal steps
            steps += 1
            if self._cancel is not None:
                try:
                    cancelled = self._cancel()
                except Exception:
                    cancelled = True
                if cancelled:
                    return 1
            if steps > self._binding.max_steps:
                return 1
            return 0

        self._connection.set_progress_handler(progress, 1)
        try:
            return self._connection.execute(statement, parameters).fetchall()
        except (sqlite3.Error, _DataRefused, ValueError, TypeError) as exc:
            raise _refused() from exc
        finally:
            self._connection.set_progress_handler(None, 0)

    def fetch(self, request: object) -> QueryPage[object]:
        if not isinstance(request, AdmittedSetRead):
            raise _unsupported()
        self._check_session()
        if self._cancel is not None:
            try:
                if self._cancel():
                    raise _refused()
            except CodologyError:
                raise
            except Exception as exc:
                raise _refused() from exc

        compiled = self._compile(request)
        ordered_members = tuple(
            sorted(
                request.members,
                key=lambda member: (member.definition.identity, member.definition.version),
            )
        )
        check_active_sets(
            connection=self._connection,
            database=self._database,
            members=ordered_members,
            tables=self._binding.tables,
            conditions_for=lambda index: self._base_conditions(
                request, compiled, ordered_members, self._binding.tables, index
            ),
            run=self._run,
        )
        scope = self._cursor_scope(request, compiled)
        if request.request.cursor is not None:
            order_token, rank, key_token = _read_cursor(request.request.cursor, scope)
            _decode_token(order_token, compiled.order_codec)
            _decode_token(key_token, "key")
            if not 0 <= rank < len(request.members):
                raise _refused()
            after: tuple[str, int, str] | None = (order_token, rank, key_token)
        else:
            after = None

        statement, parameters = self._statement(request, compiled, after)
        records = self._run(statement, parameters)
        members = tuple(
            sorted(
                request.members,
                key=lambda member: (member.definition.identity, member.definition.version),
            )
        )
        columns = ("r", "k", "v", "tn", "sc", "o", "total")
        if any(len(record) != len(columns) + len(request.request.projection) for record in records):
            raise _refused()

        rows: list[QueryRow[object]] = []
        counts: set[int] = set()
        order_tokens: list[str] = []
        ranks: list[int] = []
        key_tokens: list[str] = []
        try:
            for record in records:
                rank = record[0]
                if rank is None:
                    counts.add(_as_int(record[6]))
                    continue
                if type(rank) is not int or not 0 <= rank < len(members):
                    raise _DataRefused()
                counts.add(_as_int(record[6]))
                key = require_canonical_key(_decode_token(record[1], "key"))
                version = _version_handler(record[2])
                tenant, scope_value = record[3], record[4]
                member = members[rank]
                if (
                    type(tenant) is not str
                    or type(scope_value) is not str
                    or tenant != member.tenant
                    or scope_value not in member.scopes
                ):
                    raise _DataRefused()
                values: dict[str, object] = {}
                for position, field in enumerate(request.request.projection):
                    values[field] = _decode_token(
                        record[7 + position],
                        _codec(self._binding.tables[rank].member_binding.fields[field]),
                    )
                rows.append(
                    QueryRow.issue(
                        member.definition,
                        key,
                        version,
                        values,
                        provenance=issue_provenance(tenant, (scope_value,)),
                    )
                )
                order_tokens.append(cast(str, record[5]))
                ranks.append(rank)
                key_tokens.append(cast(str, record[1]))
        except (sqlite3.Error, _DataRefused, ValueError, TypeError, KeyError) as exc:
            raise _refused() from exc
        if len(counts) != 1:
            raise _refused()
        count = counts.pop()
        if count < 0:
            raise _refused()
        page = rows[: request.request.limit]
        next_cursor: str | None = None
        if len(rows) > request.request.limit and page:
            next_cursor = _issue_cursor(
                scope,
                order_tokens[request.request.limit - 1],
                ranks[request.request.limit - 1],
                key_tokens[request.request.limit - 1],
            )
        return QueryPage(
            rows=tuple(page),
            count=count if request.request.count_requested else None,
            next_cursor=next_cursor,
        )


__all__ = [
    "SQLiteSetReadBinding",
    "SQLiteSetReadDriver",
    "SetReadTableBinding",
]
