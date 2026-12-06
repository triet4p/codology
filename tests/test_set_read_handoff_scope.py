"""Same canonical key in two scopes under separate host-owned physical mappings.

The canonical ``(tenant, key)`` uniqueness proof binds one physical table per
scope. This fixture gives the same concrete definition/tenant/key to a review
mapping and an audit mapping, then exercises resolve under both live authorities
with independent exact-reader spies and a separate DB observer.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from set_read_support import (
    CHANNEL,
    CHILD,
    EXPENSE_KEY,
    PURCHASE_KEY,
    SCOPE,
    SUBJECT,
    TENANT,
    Fixture,
    build_fixture,
    default_deployment,
    default_request,
    read_resources,
)

from codology import (
    DefinitionKey,
    LogicalSchema,
)
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.adapters.sqlite.typed_provider import inspect_unique_key
from codology.adapters.value_codec import ValueCodec
from codology.declarations import ObjectType
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.read.authority import HostReadAuthority
from codology.model.value_types import LogicalType
from codology.read.exact_read import ExactRowReader
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryRow, issued_provenance
from codology.read.schema import FieldSpec
from codology.read.set_read_compare import decode_utc_instant
from codology.read.set_read_contract import SetMemberBinding, SetReadDeployment, SetReadRequest
from codology.read.typed_object import (
    KeyEntry,
    KeyLedger,
    LogicalKey,
)
from codology.host.read.set_read_gate import SetReadHost, admit_set_read
from codology.host.read.set_read_handoff import HandoffBinding, HandoffResource, SetReadHandoff

SESSION = "sqlite:scope-handoff"
PROJECTED = ("status", "submitted_at")
PENDING = "PENDING_REVIEW"
REVIEW_INSTANT = "2026-01-01T09:00:00Z"
AUDIT_INSTANT = "2026-01-01T09:30:00Z"


class TypedPurchaseOrder(ObjectType):
    identity = PURCHASE_KEY.identity
    version = PURCHASE_KEY.version
    status: str
    submitted_at: datetime


class TypedExpenseRequest(ObjectType):
    identity = EXPENSE_KEY.identity
    version = EXPENSE_KEY.version
    status: str
    submitted_at: datetime


class CountingReader:
    """Exact-reader spy; every preflight refusal must leave it untouched."""

    def __init__(self, inner: ExactRowReader) -> None:
        self.inner = inner
        self.calls: list[tuple[DefinitionKey, str, str, str, tuple[str, ...]]] = []

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        self.calls.append((definition, key, tenant, scope, fields))
        return self.inner.read_exact(definition, key, tenant=tenant, scope=scope, fields=fields)


class CanonicalProjectionCodec:
    """Decode the set-read canonical UTC text into an aware instant."""

    def __init__(self, codec: ValueCodec) -> None:
        self.codec = codec

    def decode_value(self, name: str, physical: object) -> object:
        if name == "submitted_at":
            return decode_utc_instant(physical)
        return self.codec.decode_value(name, physical)


@dataclass(slots=True)
class Case:
    root: Path
    fixture: Fixture
    database: Path
    connection: sqlite3.Connection
    deployment: SetReadDeployment
    request: SetReadRequest
    review_host: SetReadHost
    audit_host: SetReadHost
    review_binding: HandoffBinding
    audit_binding: HandoffBinding
    review_reader: CountingReader
    audit_reader: CountingReader
    review_driver: SQLiteSetReadDriver
    audit_driver: SQLiteSetReadDriver


def _accepts_instant(value: object) -> bool:
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() == timedelta(0)
    )


def _resource(
    definition: DefinitionKey,
    target: type[object],
    table: str,
    reader: CountingReader,
) -> HandoffResource:
    schema = LogicalSchema(
        definition,
        target,
        {
            "status": FieldSpec(lambda value: type(value) is str),
            "submitted_at": FieldSpec(_accepts_instant),
        },
    )
    codec = ValueCodec.bind(
        schema,
        types={"status": LogicalType.TEXT, "submitted_at": LogicalType.INSTANT},
        columns={"status": "status_text", "submitted_at": "submitted_at"},
        table=table,
    )
    return HandoffResource(
        definition, schema, PROJECTED, codec, reader, CanonicalProjectionCodec(codec)
    )


def _binding(database: Path, reader: CountingReader, *, purchase_table: str) -> HandoffBinding:
    resources = (
        _resource(PURCHASE_KEY, TypedPurchaseOrder, purchase_table, reader),
        _resource(EXPENSE_KEY, TypedExpenseRequest, "expense_request", reader),
    )
    proofs = tuple(
        inspect_unique_key(
            database, definition, table=table, tenant_column="tenant", key_column="id"
        )
        for definition, table in (
            (PURCHASE_KEY, purchase_table),
            (EXPENSE_KEY, "expense_request"),
        )
    )
    keys = KeyLedger(
        (
            KeyEntry(PURCHASE_KEY, TENANT, "PO-2"),
            KeyEntry(EXPENSE_KEY, TENANT, "EX-1"),
        )
    )
    return HandoffBinding(resources, keys, proofs)


def _create_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(
            """
            CREATE TABLE purchase_order (
                id TEXT NOT NULL, revision INTEGER NOT NULL, tenant TEXT NOT NULL,
                scope TEXT NOT NULL, status_text TEXT NOT NULL, submitted_at TEXT NOT NULL,
                PRIMARY KEY (tenant, id)
            );
            CREATE TABLE purchase_order_audit (
                id TEXT NOT NULL, revision INTEGER NOT NULL, tenant TEXT NOT NULL,
                scope TEXT NOT NULL, status_text TEXT NOT NULL, submitted_at TEXT NOT NULL,
                PRIMARY KEY (tenant, id)
            );
            CREATE TABLE expense_request (
                id TEXT NOT NULL, revision INTEGER NOT NULL, tenant TEXT NOT NULL,
                scope TEXT NOT NULL, status_text TEXT NOT NULL, submitted_at TEXT NOT NULL,
                PRIMARY KEY (tenant, id)
            );
            CREATE TABLE ledger (id TEXT PRIMARY KEY);
            CREATE TABLE outbox (id TEXT PRIMARY KEY);
            """
        )
        connection.execute(
            "INSERT INTO purchase_order VALUES ('PO-2', 1, ?, ?, ?, ?)",
            (TENANT, SCOPE, PENDING, REVIEW_INSTANT),
        )
        connection.execute(
            "INSERT INTO purchase_order_audit VALUES ('PO-2', 1, ?, 'audit', ?, ?)",
            (TENANT, PENDING, AUDIT_INSTANT),
        )
        connection.execute(
            "INSERT INTO expense_request VALUES ('EX-1', 1, ?, ?, ?, ?)",
            (TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        )
        connection.commit()


def _state(database: Path) -> tuple[object, ...]:
    tables = ("purchase_order", "purchase_order_audit", "expense_request", "ledger", "outbox")
    with closing(sqlite3.connect(database)) as connection:
        return tuple(
            connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall() for table in tables
        )


def _scopes(handle: object) -> tuple[str, ...]:
    seal = issued_provenance(handle)
    assert seal is not None
    return tuple(seal.scopes)


def _grant_scope(fixture: Fixture, scope: str) -> None:
    for definition in (PURCHASE_KEY, EXPENSE_KEY):
        authority = fixture.authority
        authority.grant_permission(
            SUBJECT, TENANT, "query", definition.identity, "read", scope, actor="operator"
        )
        for operation in ("projection", "predicate", "order", "count", "cursor"):
            authority.grant_permission(
                SUBJECT,
                TENANT,
                operation,
                definition.identity,
                operation,
                scope,
                actor="operator",
            )
        for field in PROJECTED:
            authority.grant_permission(
                SUBJECT, TENANT, "projection", definition.identity, field, scope, actor="operator"
            )
            authority.grant_permission(
                SUBJECT, TENANT, "predicate", definition.identity, field, scope, actor="operator"
            )
        authority.grant_permission(
            SUBJECT,
            TENANT,
            "order",
            definition.identity,
            "submitted_at",
            scope,
            actor="operator",
        )


def _host(fixture: Fixture, *, scope: str) -> SetReadHost:
    config = HostReadAuthority(read_resources(scopes=(scope,)), ())
    return SetReadHost.bind(
        config, fixture.registry_policy, fixture.ticket, child=CHILD, channel=CHANNEL
    )


def _table_binding(
    deployment: SetReadDeployment, *, definition: DefinitionKey, table: str
) -> SetReadTableBinding:
    return SetReadTableBinding.seal(
        definition=definition,
        member_binding=cast(SetMemberBinding, deployment.member(definition)),
        table=table,
        key_column="id",
        version_column="revision",
        tenant_column="tenant",
        scope_column="scope",
    )


def _driver(
    database: Path, connection: sqlite3.Connection, deployment: SetReadDeployment, *, table: str
) -> SQLiteSetReadDriver:
    tables = (
        _table_binding(deployment, definition=PURCHASE_KEY, table=table),
        _table_binding(deployment, definition=EXPENSE_KEY, table="expense_request"),
    )
    return SQLiteSetReadDriver(
        database=database,
        connection=connection,
        binding=SQLiteSetReadBinding.seal(tables, max_steps=1_000_000),
    )


def _reader(database: Path, *, table: str) -> CountingReader:
    provider = SQLiteProvider(
        database,
        SESSION,
        (
            ResourceBinding(
                PURCHASE_KEY.identity,
                PURCHASE_KEY.version,
                table,
                ("status_text", "submitted_at"),
                key_column="id",
                version_column="revision",
                tenant_column="tenant",
                scope_column="scope",
            ),
        ),
    )
    return CountingReader(SQLiteExactReader(provider))


@contextmanager
def scope_case(tmp_path: Path) -> Generator[Case]:
    fixture = build_fixture(tmp_path)
    database = tmp_path / "scope.sqlite3"
    _create_database(database)
    _grant_scope(fixture, "audit")
    connection = sqlite3.connect(database, isolation_level=None)
    deployment = default_deployment()
    review_reader = _reader(database, table="purchase_order")
    audit_reader = _reader(database, table="purchase_order_audit")
    try:
        yield Case(
            tmp_path,
            fixture,
            database,
            connection,
            deployment,
            default_request(),
            _host(fixture, scope=SCOPE),
            _host(fixture, scope="audit"),
            _binding(database, review_reader, purchase_table="purchase_order"),
            _binding(database, audit_reader, purchase_table="purchase_order_audit"),
            review_reader,
            audit_reader,
            _driver(database, connection, deployment, table="purchase_order"),
            _driver(database, connection, deployment, table="purchase_order_audit"),
        )
    finally:
        connection.close()


def test_same_key_in_other_scope_resolves_only_under_live_scope_authority(
    tmp_path: Path,
) -> None:
    with scope_case(tmp_path) as case:
        before = _state(case.database)
        review_admitted = admit_set_read(
            host=case.review_host,
            closure=case.fixture.closure,
            deployment=case.deployment,
            request=case.request,
        )
        review_page = case.review_driver.fetch(review_admitted)
        assert [row.key for row in review_page.rows] == ["PO-2", "EX-1"]
        assert {_scopes(row) for row in review_page.rows} == {(SCOPE,)}
        review_values = review_page.rows[0].values

        audit_admitted = admit_set_read(
            host=case.audit_host,
            closure=case.fixture.closure,
            deployment=case.deployment,
            request=case.request,
        )
        audit_page = case.audit_driver.fetch(audit_admitted)
        assert [row.key for row in audit_page.rows] == ["PO-2"]
        assert {_scopes(row) for row in audit_page.rows} == {("audit",)}
        audit_obj = (
            SetReadHandoff(case.audit_host, case.audit_binding)
            .materialize(audit_admitted, audit_page)
            .objects[0]
        )
        assert (audit_obj.definition, audit_obj.key) == (PURCHASE_KEY, "PO-2")
        assert audit_obj.identity == LogicalKey(PURCHASE_KEY, TENANT, "PO-2")
        assert audit_obj.submitted_at != review_values["submitted_at"]
        assert _scopes(audit_obj.ref) == ("audit",)
        assert case.review_reader.calls == [] and case.audit_reader.calls == []

        with pytest.raises(CodologyError) as wrong_scope:
            SetReadHandoff(case.review_host, case.review_binding).resolve(
                audit_obj.ref, expected_definition=PURCHASE_KEY
            )
        assert wrong_scope.value.code == ErrorCode.DENIED
        assert wrong_scope.value.phase == ErrorPhase.READ
        assert case.review_reader.calls == [] and case.audit_reader.calls == []

        resolved = SetReadHandoff(case.audit_host, case.audit_binding).resolve(
            audit_obj.ref, expected_definition=PURCHASE_KEY
        )
        assert (resolved.definition, resolved.key, resolved.scope) == (
            PURCHASE_KEY,
            "PO-2",
            "audit",
        )
        assert resolved.values["submitted_at"] == audit_obj.submitted_at
        assert resolved.values["submitted_at"] != review_values["submitted_at"]
        assert _scopes(resolved.ref) == ("audit",)
        assert case.audit_reader.calls == [
            (PURCHASE_KEY, "PO-2", TENANT, "audit", ("status_text", "submitted_at"))
        ]
        assert case.review_reader.calls == []
        assert _state(case.database) == before
