"""Concrete row/ref handoff: authorized projection, exact resolve and refusal edges.

Every case runs the real admission gate and SQLite driver on a file-backed
database. A separate connection observes business rows, revisions, ledger and
outbox; an exact-reader spy observes whether a refusal touched the provider.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator, MutableMapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from set_read_model import ExpenseRequest, PurchaseOrder, groups
from set_read_support import (
    EXPENSE_KEY,
    PURCHASE_KEY,
    SCOPE,
    TENANT,
    Fixture,
    build_fixture,
    default_deployment,
    default_request,
    open_other_tenant,
    revoke,
)

from codology import (
    BoundAction,
    Capability,
    DefinitionKey,
    Deployment,
    Enlistment,
    LinkedDeclarations,
    LogicalSchema,
    ModuleDeclarations,
    Principal,
    Provider,
    QueryPage,
    ReadGrant,
    VersionedRef,
    bind_action,
    link,
    load,
    snapshot,
)
from codology.actions.engine import invoke
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.adapters.sqlite.typed_provider import inspect_unique_key
from codology.adapters.value_codec import ValueCodec
from codology.declarations import Action, Module, ObjectRef, ObjectType
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.model.value_types import LogicalType
from codology.read.exact_read import ExactRowReader
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryRow, issue_provenance, issued_provenance
from codology.read.schema import FieldSpec
from codology.read.set_read_compare import decode_utc_instant
from codology.read.set_read_contract import (
    AdmittedSetRead,
    SetMemberBinding,
    SetReadDeployment,
    SetReadRequest,
)
from codology.read.typed_object import (
    KeyEntry,
    KeyLedger,
    LogicalKey,
)
from codology.host.read.set_read_gate import admit_set_read
from codology.host.read.set_read_handoff import (
    HandoffBinding,
    HandoffResource,
    ResolvedHandoff,
    SetReadHandoff,
)

Row = tuple[str, str, str, str, str, str]
PENDING = "PENDING_REVIEW"
SESSION = "sqlite:handoff"
PROJECTED = ("status", "submitted_at")
ORACLE: tuple[Row, ...] = (
    ("purchase_order", "PO-1", TENANT, SCOPE, PENDING, "2026-01-01T09:00:00Z"),
    ("expense_request", "EX-1", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
    ("purchase_order", "PO-2", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
    ("purchase_order", "PO-3", TENANT, SCOPE, "APPROVED", "2026-01-01T09:06:00Z"),
    ("expense_request", "PO-1", TENANT, SCOPE, PENDING, "2026-01-01T09:07:00Z"),
    ("purchase_order", "PO-CANARY", TENANT, "other-scope", PENDING, "2026-01-01T08:00:00Z"),
    ("purchase_order", "PO-HIDDEN", "other-tenant", SCOPE, PENDING, "2026-01-01T08:01:00Z"),
)


class TypedPurchaseOrder(ObjectType):
    """Annotated schema target for the purchase member."""

    identity = PURCHASE_KEY.identity
    version = PURCHASE_KEY.version
    status: str
    submitted_at: datetime


class TypedExpenseRequest(ObjectType):
    """Annotated schema target for the expense member."""

    identity = EXPENSE_KEY.identity
    version = EXPENSE_KEY.version
    status: str
    submitted_at: datetime


_HANDLER_CALLS: list[str] = []


class InspectRow(Action):
    """Read-only action used only to observe the existing invoke gate."""

    identity = "handoff.inspect_row"
    version = "1.0.0"
    row: ObjectRef[PurchaseOrder]
    reads = (PurchaseOrder, ExpenseRequest)
    writes = ()
    permission = "handoff.inspect"

    def handler(self, ctx: object, row: PurchaseOrder) -> None:
        _HANDLER_CALLS.append("handler")


class InspectModule(Module):
    identity = "handoff"
    version = "1.0.0"
    exports = (InspectRow,)


class CountingReader:
    """S13 exact reader with a call log; no lookup may happen on a refusal."""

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


@dataclass(slots=True)
class Case:
    root: Path
    fixture: Fixture
    database: Path
    deployment: SetReadDeployment
    connection: sqlite3.Connection
    driver: SQLiteSetReadDriver
    binding: HandoffBinding
    reader: CountingReader
    handoff: SetReadHandoff

    def read(
        self, request: SetReadRequest | None = None
    ) -> tuple[AdmittedSetRead, QueryPage[object]]:
        admitted = admit_set_read(
            host=self.fixture.host,
            closure=self.fixture.closure,
            deployment=self.deployment,
            request=default_request() if request is None else request,
        )
        return admitted, self.driver.fetch(admitted)


def _create_database(path: Path, rows: Sequence[Row] = ORACLE) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE purchase_order (
                id TEXT NOT NULL, revision INTEGER NOT NULL, tenant TEXT NOT NULL,
                scope TEXT NOT NULL, status_text TEXT NOT NULL, submitted_at TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT 'extra-field', PRIMARY KEY (tenant, id)
            );
            CREATE TABLE expense_request (
                id TEXT NOT NULL, revision INTEGER NOT NULL, tenant TEXT NOT NULL,
                scope TEXT NOT NULL, status_text TEXT NOT NULL, submitted_at TEXT NOT NULL,
                PRIMARY KEY (tenant, id)
            );
            CREATE VIEW purchase_order_view AS SELECT id, revision, tenant, scope,
                status_text AS status, submitted_at FROM purchase_order;
            CREATE VIEW expense_request_view AS SELECT id, revision, tenant, scope,
                status_text AS status, submitted_at FROM expense_request;
            CREATE TABLE ledger (id TEXT PRIMARY KEY);
            CREATE TABLE outbox (id TEXT PRIMARY KEY);
            """
        )
        for table, key, tenant, scope, status, instant in rows:
            connection.execute(
                f"INSERT INTO {table} (id, revision, tenant, scope, status_text, submitted_at) "
                "VALUES (?, 1, ?, ?, ?, ?)",
                (key, tenant, scope, status, instant),
            )
        connection.commit()


def _state(database: Path) -> tuple[object, ...]:
    with closing(sqlite3.connect(database)) as connection:
        orders = connection.execute("SELECT * FROM purchase_order ORDER BY tenant, id").fetchall()
        expenses = connection.execute(
            "SELECT * FROM expense_request ORDER BY tenant, id"
        ).fetchall()
        ledger = connection.execute("SELECT * FROM ledger ORDER BY id").fetchall()
        outbox = connection.execute("SELECT * FROM outbox ORDER BY id").fetchall()
    return orders, expenses, ledger, outbox


def _bump(database: Path, table: str, key: str) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(f"UPDATE {table} SET revision = revision + 1 WHERE id = ?", (key,))
        connection.commit()


def _accepts_instant(value: object) -> bool:
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() == timedelta(0)
    )


def _schema(definition: DefinitionKey, target: type[object]) -> LogicalSchema:
    return LogicalSchema(
        definition,
        target,
        {
            "status": FieldSpec(lambda value: type(value) is str),
            "submitted_at": FieldSpec(_accepts_instant),
        },
    )


def _codec(schema: LogicalSchema, table: str) -> ValueCodec:
    return ValueCodec.bind(
        schema,
        types={"status": LogicalType.TEXT, "submitted_at": LogicalType.INSTANT},
        columns={"status": "status_text", "submitted_at": "submitted_at"},
        table=table,
    )


def _keys() -> KeyLedger:
    return KeyLedger(
        (
            KeyEntry(PURCHASE_KEY, TENANT, "PO-1"),
            KeyEntry(PURCHASE_KEY, TENANT, "PO-2"),
            KeyEntry(PURCHASE_KEY, TENANT, "PO-3"),
            KeyEntry(EXPENSE_KEY, TENANT, "EX-1"),
            KeyEntry(EXPENSE_KEY, TENANT, "PO-1"),
        )
    )


def _exact_provider(database: Path) -> SQLiteProvider:
    return SQLiteProvider(
        database,
        SESSION,
        (
            ResourceBinding(
                PURCHASE_KEY.identity,
                PURCHASE_KEY.version,
                "purchase_order",
                ("status_text", "submitted_at"),
                key_column="id",
                version_column="revision",
                tenant_column="tenant",
                scope_column="scope",
            ),
            ResourceBinding(
                EXPENSE_KEY.identity,
                EXPENSE_KEY.version,
                "expense_request",
                ("status_text", "submitted_at"),
                key_column="id",
                version_column="revision",
                tenant_column="tenant",
                scope_column="scope",
            ),
        ),
    )


class CanonicalProjectionCodec:
    """Decode the set-read UTC text projection back to an aware instant."""

    def __init__(self, codec: ValueCodec) -> None:
        self.codec = codec

    def decode_value(self, name: str, physical: object) -> object:
        if name == "submitted_at":
            return decode_utc_instant(physical)
        return self.codec.decode_value(name, physical)


def _resource(
    definition: DefinitionKey,
    target: type[object],
    table: str,
    reader: CountingReader,
) -> HandoffResource:
    schema = _schema(definition, target)
    codec = _codec(schema, table)
    return HandoffResource(
        definition, schema, PROJECTED, codec, reader, CanonicalProjectionCodec(codec)
    )


def _binding(database: Path, reader: CountingReader) -> HandoffBinding:
    resources = tuple(
        _resource(definition, target, table, reader)
        for definition, target, table in (
            (PURCHASE_KEY, TypedPurchaseOrder, "purchase_order"),
            (EXPENSE_KEY, TypedExpenseRequest, "expense_request"),
        )
    )
    proofs = tuple(
        inspect_unique_key(
            database, definition, table=table, tenant_column="tenant", key_column="id"
        )
        for definition, table in (
            (PURCHASE_KEY, "purchase_order"),
            (EXPENSE_KEY, "expense_request"),
        )
    )
    return HandoffBinding(resources, _keys(), proofs)


def _tables(deployment: SetReadDeployment) -> tuple[SetReadTableBinding, ...]:
    return tuple(
        SetReadTableBinding.seal(
            definition=definition,
            member_binding=cast(SetMemberBinding, deployment.member(definition)),
            table=table,
            key_column="id",
            version_column="revision",
            tenant_column="tenant",
            scope_column="scope",
        )
        for definition, table in (
            (PURCHASE_KEY, "purchase_order"),
            (EXPENSE_KEY, "expense_request"),
        )
    )


@contextmanager
def handoff_case(tmp_path: Path) -> Generator[Case]:
    fixture = build_fixture(tmp_path)
    database = tmp_path / "inbox.sqlite3"
    _create_database(database)
    deployment = default_deployment()
    connection = sqlite3.connect(database, isolation_level=None)
    driver = SQLiteSetReadDriver(
        database=database,
        connection=connection,
        binding=SQLiteSetReadBinding.seal(_tables(deployment), max_steps=1_000_000),
    )
    reader = CountingReader(SQLiteExactReader(_exact_provider(database)))
    binding = _binding(database, reader)
    try:
        yield Case(
            tmp_path,
            fixture,
            database,
            deployment,
            connection,
            driver,
            binding,
            reader,
            SetReadHandoff(fixture.host, binding),
        )
    finally:
        connection.close()


def _action_wiring(
    database: Path,
) -> tuple[LinkedDeclarations, DefinitionKey, BoundAction, SQLiteProvider]:
    linked = link(load(*groups(), ModuleDeclarations(InspectModule, (InspectRow,))))
    action = DefinitionKey(cast(str, InspectRow.identity), cast(str, InspectRow.version))
    deployment = Deployment(
        providers=(Provider("inbox-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(
            Enlistment(PURCHASE_KEY.identity, "inbox-db", SESSION),
            Enlistment(EXPENSE_KEY.identity, "inbox-db", SESSION),
        ),
        delegations=(),
    )
    provider = SQLiteProvider(
        database,
        SESSION,
        tuple(
            ResourceBinding(
                definition.identity,
                definition.version,
                table,
                PROJECTED,
                key_column="id",
                version_column="revision",
                tenant_column="tenant",
                scope_column="scope",
            )
            for definition, table in (
                (PURCHASE_KEY, "purchase_order_view"),
                (EXPENSE_KEY, "expense_request_view"),
            )
        ),
    )
    return linked, action, bind_action(snapshot(linked), deployment, action), provider


def _principal(identity: str, *permissions: str) -> Principal:
    return Principal(identity, TENANT, frozenset({"handoff.read", *permissions}))


def _grants(identity: str) -> dict[DefinitionKey, ReadGrant]:
    return {
        definition: ReadGrant(identity, definition, TENANT, (SCOPE,), "handoff.read")
        for definition in (PURCHASE_KEY, EXPENSE_KEY)
    }


def test_materialize_only_granted_typed_projection_from_concrete_rows(
    tmp_path: Path,
) -> None:
    with handoff_case(tmp_path) as case:
        before = _state(case.database)
        admitted, page = case.read()
        handoff = case.handoff.materialize(admitted, page)

        assert handoff.count == 4
        assert handoff.admission == admitted.revision
        assert handoff.next_cursor is None
        assert [obj.key for obj in handoff.objects] == ["PO-1", "EX-1", "PO-2", "PO-1"]
        assert [obj.definition for obj in handoff.objects] == [
            PURCHASE_KEY,
            EXPENSE_KEY,
            PURCHASE_KEY,
            EXPENSE_KEY,
        ]
        for obj in handoff.objects:
            assert set(obj.values) == set(PROJECTED)
            assert type(obj.status) is str
            assert _accepts_instant(obj.submitted_at)
            assert obj.identity == LogicalKey(obj.definition, TENANT, obj.key)
            seal = issued_provenance(obj.ref)
            assert seal is not None
            assert (seal.tenant, tuple(seal.scopes)) == (TENANT, (SCOPE,))
            source = next(
                row for row in page.rows if row.definition == obj.definition and row.key == obj.key
            )
            assert (
                obj.ref.definition,
                obj.ref.key,
                obj.ref.instance_version,
            ) == (source.definition, source.key, source.instance_version)
            assert "note" not in obj.values
        assert case.reader.calls == []
        assert _state(case.database) == before


def test_row_canaries_and_unissued_keys_never_reach_the_handoff(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        before = _state(case.database)
        admitted, page = case.read()
        handoff = case.handoff.materialize(admitted, page)
        assert not any(obj.key in ("PO-CANARY", "PO-HIDDEN") for obj in handoff.objects)
        assert not any(row.key in ("PO-CANARY", "PO-HIDDEN") for row in page.rows)

        canary = QueryRow.issue(
            PURCHASE_KEY,
            "PO-CANARY",
            1,
            {"status": PENDING, "submitted_at": datetime(2026, 1, 1, tzinfo=UTC)},
            provenance=issue_provenance(TENANT, (SCOPE,)),
        )
        with pytest.raises(CodologyError) as refused:
            case.handoff.materialize(admitted, QueryPage((canary,), None, None))
        assert refused.value.code == ErrorCode.DENIED
        assert case.reader.calls == []
        assert _state(case.database) == before


def test_same_key_across_type_and_tenant_keeps_distinct_identities(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        admitted, page = case.read()
        handoff = case.handoff.materialize(admitted, page)
        purchase = next(
            obj for obj in handoff.objects if obj.definition == PURCHASE_KEY and obj.key == "PO-1"
        )
        expense = next(
            obj for obj in handoff.objects if obj.definition == EXPENSE_KEY and obj.key == "PO-1"
        )
        assert purchase.key == expense.key
        assert purchase.identity != expense.identity
        assert purchase.identity == LogicalKey(PURCHASE_KEY, TENANT, "PO-1")
        assert expense.identity == LogicalKey(EXPENSE_KEY, TENANT, "PO-1")

        with pytest.raises(CodologyError) as refused:
            case.handoff.resolve(purchase.ref, expected_definition=EXPENSE_KEY)
        assert refused.value.code == ErrorCode.DENIED
        assert case.reader.calls == []

        outsider = open_other_tenant(case.fixture)
        other_handoff = SetReadHandoff(case.fixture.host_for(ticket=outsider), case.binding)
        with pytest.raises(CodologyError) as tenant_denied:
            other_handoff.resolve(purchase.ref, expected_definition=PURCHASE_KEY)
        assert tenant_denied.value.code == ErrorCode.DENIED
        assert case.reader.calls == []


def test_exact_resolve_reads_one_concrete_row_and_reissues_its_ref(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        before = _state(case.database)
        admitted, page = case.read()
        first = case.handoff.materialize(admitted, page).objects[0]
        resolved: ResolvedHandoff = case.handoff.resolve(
            first.ref, expected_definition=PURCHASE_KEY
        )

        assert (resolved.definition, resolved.tenant, resolved.scope) == (
            PURCHASE_KEY,
            TENANT,
            SCOPE,
        )
        assert (resolved.key, resolved.revision) == ("PO-1", 1)
        assert dict(resolved.values) == dict(first.values)
        assert (resolved.ref.definition, resolved.ref.key, resolved.ref.instance_version) == (
            PURCHASE_KEY,
            "PO-1",
            1,
        )
        assert len(case.reader.calls) == 1
        assert case.reader.calls[0][:4] == (PURCHASE_KEY, "PO-1", TENANT, SCOPE)
        assert case.reader.calls[0][4] == ("status_text", "submitted_at")
        assert _state(case.database) == before


def test_raw_claims_and_tampered_refs_refuse_before_exact_lookup(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        admitted, page = case.read()
        issued = case.handoff.materialize(admitted, page).objects[0].ref
        claims: tuple[object, ...] = (
            {"definition": PURCHASE_KEY, "key": "PO-1", "instance_version": 1},
            "PO-1",
            VersionedRef.issue(PURCHASE_KEY, "PO-1", 1),
            replace(issued, instance_version=99),
        )
        for claim in claims:
            with pytest.raises(CodologyError) as refused:
                case.handoff.resolve(claim, expected_definition=PURCHASE_KEY)
            assert refused.value.code == ErrorCode.DENIED
            assert refused.value.phase == ErrorPhase.PREFLIGHT
        assert case.reader.calls == []


def test_wrong_target_definition_and_version_never_reach_provider(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        admitted, page = case.read()
        issued = case.handoff.materialize(admitted, page).objects[0].ref

        with pytest.raises(CodologyError) as wrong_type:
            case.handoff.resolve(issued, expected_definition=EXPENSE_KEY)
        assert wrong_type.value.code == ErrorCode.DENIED
        with pytest.raises(CodologyError) as wrong_version:
            case.handoff.resolve(
                issued, expected_definition=DefinitionKey(PURCHASE_KEY.identity, "2.0.0")
            )
        assert wrong_version.value.code == ErrorCode.UNSUPPORTED
        assert case.reader.calls == []


def test_authorized_stale_is_refused_without_refresh(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        admitted, page = case.read()
        issued = case.handoff.materialize(admitted, page).objects[0].ref
        _bump(case.database, "purchase_order", "PO-1")
        after = _state(case.database)

        for _ in range(2):
            with pytest.raises(CodologyError) as stale:
                case.handoff.resolve(issued, expected_definition=PURCHASE_KEY)
            assert stale.value.code == ErrorCode.CONFLICT
            assert stale.value.phase == ErrorPhase.READ
        assert len(case.reader.calls) == 2
        assert _state(case.database) == after


def test_revoked_and_denied_field_authority_refuse_before_lookup(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        admitted, page = case.read()
        issued = case.handoff.materialize(admitted, page).objects[0].ref
        revoke(case.fixture.authority, "query", PURCHASE_KEY.identity, "read")

        with pytest.raises(CodologyError) as revoked:
            case.handoff.materialize(admitted, page)
        assert revoked.value.code == ErrorCode.DENIED
        with pytest.raises(CodologyError) as resolve_denied:
            case.handoff.resolve(issued, expected_definition=PURCHASE_KEY)
        assert resolve_denied.value.code == ErrorCode.DENIED
        assert case.reader.calls == []


def test_denied_projection_field_is_not_fetched_lazily(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        admitted, page = case.read()
        issued = case.handoff.materialize(admitted, page).objects[0].ref
        revoke(case.fixture.authority, "projection", PURCHASE_KEY.identity, "status")

        with pytest.raises(CodologyError) as denied:
            case.handoff.materialize(admitted, page)
        assert denied.value.code == ErrorCode.DENIED
        with pytest.raises(CodologyError) as resolve_denied:
            case.handoff.resolve(issued, expected_definition=PURCHASE_KEY)
        assert resolve_denied.value.code == ErrorCode.DENIED
        assert case.reader.calls == []


def test_materialized_objects_perform_no_lazy_provider_work(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        admitted, page = case.read()
        objects = case.handoff.materialize(admitted, page).objects
        case.connection.close()
        case.database.unlink()

        assert objects[0].status == PENDING
        assert objects[0].submitted_at == datetime(2026, 1, 1, 9, tzinfo=UTC)
        assert objects[0].ref.key == "PO-1"
        with pytest.raises(TypeError):
            cast(MutableMapping[str, object], objects[0].values)["status"] = "MUTATED"
        assert case.reader.calls == []


def test_existing_action_gate_refuses_wrong_target_and_read_only_before_handler(
    tmp_path: Path,
) -> None:
    with handoff_case(tmp_path) as case:
        before = _state(case.database)
        admitted, page = case.read()
        objects = case.handoff.materialize(admitted, page).objects
        purchase = next(obj for obj in objects if obj.definition == PURCHASE_KEY)
        expense = next(obj for obj in objects if obj.definition == EXPENSE_KEY)
        linked, action, bound, provider = _action_wiring(case.database)
        _HANDLER_CALLS.clear()

        wrong = invoke(
            linked=linked,
            action=action,
            bound=bound,
            provider=provider,
            principal=_principal("alice", "handoff.inspect"),
            grants=_grants("alice"),
            parameters={"row": expense.ref},
        )
        assert wrong.attempt.code == "DENIED"
        assert wrong.execution is None and wrong.writes == ()

        read_only = invoke(
            linked=linked,
            action=action,
            bound=bound,
            provider=provider,
            principal=_principal("viewer"),
            grants=_grants("viewer"),
            parameters={"row": purchase.ref},
        )
        assert read_only.attempt.code == "DENIED"
        assert read_only.execution is None and read_only.writes == ()
        assert _HANDLER_CALLS == []
        assert _state(case.database) == before


def test_handoff_never_creates_a_durable_locator(tmp_path: Path) -> None:
    with handoff_case(tmp_path) as case:
        admitted, page = case.read()
        objects = case.handoff.materialize(admitted, page).objects
        resolved = case.handoff.resolve(objects[0].ref, expected_definition=PURCHASE_KEY)

        assert isinstance(resolved.ref, VersionedRef)
        assert not any("locator" in path.name for path in case.root.iterdir())
        assert all(isinstance(obj.ref, VersionedRef) for obj in objects)
