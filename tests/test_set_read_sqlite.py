"""Real SQLite execution of one admitted global whole-set read.

Every case admits through the live host gate, executes through a file-backed
SQLite connection bound read-only, and observes the database through a separate
connection. The oracle is the declared Inbox fixture, not the driver's SQL.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Generator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from set_read_model import STATUS, SUBMITTED_AT, PurchaseOrder, Reviewable, groups
from set_read_support import (
    CHANNEL,
    CHILD,
    CONTRACT_KEY,
    EXPENSE_KEY,
    INBOX_KEY,
    MEMBERS,
    PURCHASE_KEY,
    SCOPE,
    TENANT,
    Fixture,
    build_fixture,
    default_fields,
    default_request,
    grant,
    make_binding,
    read_resources,
)

from codology.adapters.sqlite.set_read import (
    SetReadTableBinding,
    SQLiteSetReadBinding,
    SQLiteSetReadDriver,
)
from codology.declarations import Composition, Module, ObjectType
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.set_read_gate import SetReadHost, admit_set_read, read_set
from codology.model.linking import link
from codology.model.loading import DuplicateIdentity, ModuleDeclarations, load
from codology.model.read_manifest import pin_read_manifest, resolve_read_manifest
from codology.model.snapshot import DefinitionKey
from codology.read.query import AllOf, Comparison, OrderBy, QueryPage
from codology.read.set_read_compare import ExactStringComparator, UtcInstantComparator
from codology.read.set_read_contract import (
    SetFieldBinding,
    SetMemberBinding,
    SetReadDeployment,
    SetReadRequest,
)

Row = tuple[str, str, str, str, str, str]
PENDING = "PENDING_REVIEW"
ORACLE_ROWS: tuple[Row, ...] = (
    ("purchase_order", "PO-1", TENANT, SCOPE, PENDING, "2026-01-01T09:00:00Z"),
    ("expense_request", "EX-1", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
    ("purchase_order", "PO-2", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
    ("purchase_order", "PO-3", TENANT, SCOPE, "APPROVED", "2026-01-01T09:06:00Z"),
    ("purchase_order", "PO-HIDDEN", "other-tenant", SCOPE, PENDING, "2026-01-01T08:00:00Z"),
    ("expense_request", "EX-HIDDEN", TENANT, "other-scope", PENDING, "2026-01-01T08:01:00Z"),
)


def _production_fields() -> dict[str, SetFieldBinding]:
    return {
        "status": SetFieldBinding("status_text", str, None, ExactStringComparator()),
        "submitted_at": SetFieldBinding("submitted_at", datetime, "utc", UtcInstantComparator()),
    }


def _deployment() -> SetReadDeployment:
    fields = _production_fields()
    return SetReadDeployment(
        CONTRACT_KEY,
        (
            make_binding(PURCHASE_KEY, fields=fields),
            make_binding(EXPENSE_KEY, fields=fields),
        ),
    )


def _create_database(path: Path, rows: Sequence[Row], *, nocase: bool = False) -> None:
    status_type = "TEXT COLLATE NOCASE" if nocase else "TEXT"
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(
            f"""
            PRAGMA journal_mode=WAL;
            CREATE TABLE purchase_order (
                id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                status_text {status_type} NOT NULL,
                submitted_at TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT 'extra-field',
                PRIMARY KEY (tenant, id)
            );
            CREATE TABLE expense_request (
                id TEXT NOT NULL,
                revision INTEGER NOT NULL,
                tenant TEXT NOT NULL,
                scope TEXT NOT NULL,
                status_text {status_type} NOT NULL,
                submitted_at TEXT NOT NULL,
                PRIMARY KEY (tenant, id)
            );
            CREATE TABLE ledger (id TEXT PRIMARY KEY);
            CREATE TABLE outbox (id TEXT PRIMARY KEY);
            """
        )
        _insert(connection, rows)
        connection.commit()


def _insert(connection: sqlite3.Connection, rows: Sequence[Row]) -> None:
    for table, key, tenant, scope, status, instant in rows:
        connection.execute(
            f"INSERT INTO {table} "
            "(id, revision, tenant, scope, status_text, submitted_at) "
            "VALUES (?, 1, ?, ?, ?, ?)",
            (key, tenant, scope, status, instant),
        )


def _tables(deployment: SetReadDeployment) -> tuple[SetReadTableBinding, ...]:
    return (
        SetReadTableBinding.seal(
            definition=PURCHASE_KEY,
            member_binding=cast(SetMemberBinding, deployment.member(PURCHASE_KEY)),
            table="purchase_order",
            key_column="id",
            version_column="revision",
            tenant_column="tenant",
            scope_column="scope",
        ),
        SetReadTableBinding.seal(
            definition=EXPENSE_KEY,
            member_binding=cast(SetMemberBinding, deployment.member(EXPENSE_KEY)),
            table="expense_request",
            key_column="id",
            version_column="revision",
            tenant_column="tenant",
            scope_column="scope",
        ),
    )


@dataclass(slots=True)
class Case:
    fixture: Fixture
    deployment: SetReadDeployment
    database: Path
    connection: sqlite3.Connection
    binding: SQLiteSetReadBinding
    driver: SQLiteSetReadDriver
    host: SetReadHost

    def admit(self, request: SetReadRequest) -> object:
        return admit_set_read(
            host=self.host,
            closure=self.fixture.closure,
            deployment=self.deployment,
            request=request,
        )

    def fetch(self, request: SetReadRequest) -> QueryPage[object]:
        return self.driver.fetch(self.admit(request))


@contextmanager
def driver_case(
    tmp_path: Path,
    *,
    rows: Sequence[Row] = ORACLE_ROWS,
    max_steps: int = 1_000_000,
    cancel: Callable[[], bool] | None = None,
    nocase: bool = False,
    order_status: bool = False,
    fields: dict[str, SetFieldBinding] | None = None,
) -> Generator[Case]:
    fixture = build_fixture(tmp_path)
    deployment = (
        _deployment()
        if fields is None
        else SetReadDeployment(
            CONTRACT_KEY,
            (
                make_binding(PURCHASE_KEY, fields=fields),
                make_binding(EXPENSE_KEY, fields=fields),
            ),
        )
    )
    database = tmp_path / "inbox.sqlite3"
    _create_database(database, rows, nocase=nocase)
    binding = SQLiteSetReadBinding.seal(_tables(deployment), max_steps=max_steps)
    connection = sqlite3.connect(database, isolation_level=None)
    driver = SQLiteSetReadDriver(
        database=database, connection=connection, binding=binding, cancel=cancel
    )
    host = fixture.host
    if order_status:
        for definition in MEMBERS:
            grant(fixture.authority, "order", definition.identity, "status")
        policy = {
            "projection": ("status", "submitted_at"),
            "predicate": ("status", "submitted_at"),
            "order": ("status",),
        }
        config = HostReadAuthority(
            tuple(
                HostReadResource(
                    definition,
                    f"{definition.identity}.read",
                    (SCOPE,),
                    frozenset({"projection", "predicate", "order", "count", "cursor"}),
                    policy,
                )
                for definition in MEMBERS
            ),
            (),
        )
        host = SetReadHost.bind(
            config,
            fixture.registry_policy,
            fixture.ticket,
            child=CHILD,
            channel=CHANNEL,
        )
    try:
        yield Case(fixture, deployment, database, connection, binding, driver, host)
    finally:
        connection.close()


def _state(database: Path) -> tuple[int, int, int, int]:
    with closing(sqlite3.connect(database)) as observer:
        counts = tuple(
            observer.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("purchase_order", "expense_request", "ledger", "outbox")
        )
    return cast(tuple[int, int, int, int], counts)


def _keys(page: QueryPage[object]) -> tuple[str, ...]:
    return tuple(row.key for row in page.rows)


def _refused(call: Callable[[], object]) -> CodologyError:
    with pytest.raises(CodologyError) as caught:
        call()
    refusal = caught.value
    assert refusal.code in (ErrorCode.UNAVAILABLE, ErrorCode.UNSUPPORTED)
    assert refusal.phase == ErrorPhase.READ
    return refusal


def _writer(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database, timeout=5)
    connection.execute("PRAGMA busy_timeout=5000")
    return connection


def test_global_inbox_interleaves_concrete_types_with_one_statement_and_exact_count(
    tmp_path: Path,
) -> None:
    with driver_case(tmp_path) as case:
        before = _state(case.database)
        statements: list[str] = []
        case.connection.set_trace_callback(statements.append)
        request = default_request(limit=2, count_requested=True)
        first = read_set(
            provider=case.driver,
            host=case.host,
            closure=case.fixture.closure,
            deployment=case.deployment,
            request=request,
        )
        case.connection.set_trace_callback(None)

        assert _keys(first) == ("PO-1", "EX-1")
        assert tuple(row.definition for row in first.rows) == (PURCHASE_KEY, EXPENSE_KEY)
        assert first.count == 3
        assert first.next_cursor
        assert first.rows[0].values == {
            "status": PENDING,
            "submitted_at": datetime(2026, 1, 1, 9, 0, tzinfo=UTC),
        }
        assert "note" not in first.rows[0].values
        executed = [sql for sql in statements if sql.lstrip().upper().startswith("WITH")]
        assert len(executed) == 1
        assert "UNION ALL" in executed[0]
        assert "COUNT(*) OVER" not in executed[0]

        second = case.fetch(
            default_request(limit=2, count_requested=True, cursor=first.next_cursor)
        )
        assert _keys(second) == ("PO-2",)
        assert tuple(row.definition for row in second.rows) == (PURCHASE_KEY,)
        assert second.count == 3
        assert second.next_cursor is None
        assert _state(case.database) == before


def test_page_and_count_follow_live_writer_between_requests(tmp_path: Path) -> None:
    with driver_case(tmp_path) as case:
        first = case.fetch(default_request(limit=2, count_requested=True))
        assert first.count == 3
        assert first.next_cursor
        with closing(_writer(case.database)) as writer:
            _insert(
                writer,
                (
                    ("purchase_order", "PO-EARLY", TENANT, SCOPE, PENDING, "2026-01-01T08:30:00Z"),
                    ("purchase_order", "PO-LATE", TENANT, SCOPE, PENDING, "2026-01-01T09:10:00Z"),
                ),
            )
            writer.commit()

        second = case.fetch(
            default_request(limit=2, count_requested=True, cursor=first.next_cursor)
        )
        assert _keys(second) == ("PO-2", "PO-LATE")
        assert second.count == 5
        assert "PO-EARLY" not in _keys(second)


def test_explicit_read_transaction_keeps_one_view_until_it_ends(tmp_path: Path) -> None:
    with driver_case(tmp_path) as case:
        case.connection.execute("BEGIN")
        try:
            first = case.fetch(default_request(limit=2, count_requested=True))
            assert first.next_cursor
            with closing(_writer(case.database)) as writer:
                _insert(
                    writer,
                    (
                        (
                            "purchase_order",
                            "PO-LATE",
                            TENANT,
                            SCOPE,
                            PENDING,
                            "2026-01-01T09:10:00Z",
                        ),
                    ),
                )
                writer.commit()
            held = case.fetch(
                default_request(limit=2, count_requested=True, cursor=first.next_cursor)
            )
            assert _keys(held) == ("PO-2",)
            assert held.count == 3
        finally:
            case.connection.execute("ROLLBACK")

        renewed = case.fetch(
            default_request(limit=2, count_requested=True, cursor=first.next_cursor)
        )
        assert _keys(renewed) == ("PO-2", "PO-LATE")
        assert renewed.count == 4


def test_tie_break_uses_exact_type_version_and_same_type_key(tmp_path: Path) -> None:
    rows: tuple[Row, ...] = (
        ("purchase_order", "PO-A", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("expense_request", "SHARED", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("purchase_order", "SHARED", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("expense_request", "EX-B", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("expense_request", "EX-A", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("purchase_order", "PO-B", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
    )
    with driver_case(tmp_path, rows=rows) as case:
        page = case.fetch(default_request(limit=10, count_requested=True))
        assert _keys(page) == ("EX-A", "EX-B", "SHARED", "PO-A", "PO-B", "SHARED")
        assert tuple(row.definition for row in page.rows) == (
            EXPENSE_KEY,
            EXPENSE_KEY,
            EXPENSE_KEY,
            PURCHASE_KEY,
            PURCHASE_KEY,
            PURCHASE_KEY,
        )
        assert page.count == 6
        assert page.next_cursor is None


def test_empty_page_reports_exact_count_after_rows_are_removed(tmp_path: Path) -> None:
    rows: tuple[Row, ...] = (
        ("purchase_order", "PO-1", TENANT, SCOPE, PENDING, "2026-01-01T09:00:00Z"),
        ("expense_request", "EX-1", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("purchase_order", "PO-2", TENANT, SCOPE, PENDING, "2026-01-01T09:06:00Z"),
        ("purchase_order", "PO-3", TENANT, SCOPE, PENDING, "2026-01-01T09:07:00Z"),
    )
    with driver_case(tmp_path, rows=rows) as case:
        first = case.fetch(default_request(limit=2, count_requested=True))
        assert _keys(first) == ("PO-1", "EX-1")
        assert first.next_cursor
        with closing(_writer(case.database)) as writer:
            writer.execute("DELETE FROM purchase_order WHERE id IN ('PO-2', 'PO-3')")
            writer.commit()
        empty = case.fetch(default_request(limit=2, count_requested=True, cursor=first.next_cursor))
        assert empty.rows == ()
        assert empty.count == 2
        assert empty.next_cursor is None


def test_exact_string_order_ignores_column_collation(tmp_path: Path) -> None:
    rows: tuple[Row, ...] = (
        ("purchase_order", "P-A", TENANT, SCOPE, "a", "2026-01-01T09:00:00Z"),
        ("expense_request", "E-B", TENANT, SCOPE, "B", "2026-01-01T09:00:00Z"),
    )
    with driver_case(tmp_path, rows=rows, nocase=True, order_status=True) as case:
        page = case.fetch(
            SetReadRequest(
                projection=("status",),
                order=OrderBy("status", "asc"),
                limit=2,
                count_requested=True,
            )
        )
        assert _keys(page) == ("E-B", "P-A")
        assert tuple(str(row.values["status"]) for row in page.rows) == ("B", "a")
        assert page.count == 2


@pytest.mark.parametrize("mode", ["query_only", "wrong_file"])
def test_missing_read_view_refuses_whole_result(tmp_path: Path, mode: str) -> None:
    with driver_case(tmp_path) as case:
        request = case.admit(default_request(limit=2, count_requested=True))
        if mode == "query_only":
            case.connection.execute("PRAGMA query_only=OFF")
            refusal = _refused(lambda: case.driver.fetch(request))
        else:
            other = tmp_path / "other.sqlite3"
            _create_database(other, ORACLE_ROWS)
            with closing(sqlite3.connect(other)) as stranger:
                refusal = _refused(
                    lambda: SQLiteSetReadDriver(
                        database=case.database, connection=stranger, binding=case.binding
                    )
                )
        assert refusal.code == ErrorCode.UNAVAILABLE
        assert _state(case.database) == (4, 2, 0, 0)


@pytest.mark.parametrize("mode", ["before", "during"])
def test_cancellation_refuses_without_partial_result(tmp_path: Path, mode: str) -> None:
    calls = {"count": 0}

    def cancel() -> bool:
        calls["count"] += 1
        return mode == "before" or calls["count"] > 4

    with driver_case(tmp_path, cancel=cancel) as case:
        statements: list[str] = []
        case.connection.set_trace_callback(statements.append)
        refusal = _refused(lambda: case.fetch(default_request(limit=2, count_requested=True)))
        case.connection.set_trace_callback(None)
        assert refusal.code == ErrorCode.UNAVAILABLE
        assert not [sql for sql in statements if sql.lstrip().upper().startswith("WITH")]
        assert _state(case.database) == (4, 2, 0, 0)


@pytest.mark.parametrize("limit", [1, 5])
def test_over_work_bound_is_fixed_independent_of_page_size(tmp_path: Path, limit: int) -> None:
    with driver_case(tmp_path, max_steps=1) as case:
        refusal = _refused(lambda: case.fetch(default_request(limit=limit, count_requested=True)))
        assert refusal.code == ErrorCode.UNAVAILABLE
        assert _state(case.database) == (4, 2, 0, 0)


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("purchase_order", "submitted_at", "not-a-utc-instant"),
        ("purchase_order", "submitted_at", "2026-01-01T09:00:00+02:00"),
        ("expense_request", "id", ""),
    ],
)
def test_corrupt_authorized_order_or_key_data_refuses_the_whole_page(
    tmp_path: Path, table: str, column: str, value: str
) -> None:
    with driver_case(tmp_path) as case:
        with closing(_writer(case.database)) as writer:
            target = "PO-1" if table == "purchase_order" else "EX-1"
            writer.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?", (value, target))
            writer.commit()
        refusal = _refused(lambda: case.fetch(default_request(limit=2, count_requested=True)))
        assert refusal.code == ErrorCode.UNAVAILABLE
        assert _state(case.database) == (4, 2, 0, 0)


def test_continuation_rejects_tampering_and_rebound_requests(tmp_path: Path) -> None:
    with driver_case(tmp_path) as case:
        first = case.fetch(default_request(limit=2, count_requested=True))
        assert first.next_cursor
        statements: list[str] = []
        case.connection.set_trace_callback(statements.append)

        cursor = first.next_cursor
        tampered = cursor[:-2] + ("AA" if cursor[-2:] != "AA" else "BB")
        _refused(
            lambda: case.fetch(default_request(limit=2, count_requested=True, cursor=tampered))
        )
        _refused(lambda: case.fetch(default_request(limit=3, count_requested=True, cursor=cursor)))
        with closing(sqlite3.connect(case.database)) as rebound_connection:
            rebound_binding = SQLiteSetReadBinding.seal(_tables(case.deployment), max_steps=999_999)
            rebound = SQLiteSetReadDriver(
                database=case.database,
                connection=rebound_connection,
                binding=rebound_binding,
            )
            _refused(
                lambda: rebound.fetch(
                    case.admit(default_request(limit=2, count_requested=True, cursor=cursor))
                )
            )
        case.connection.set_trace_callback(None)
        assert not [sql for sql in statements if sql.lstrip().upper().startswith("WITH")]
        assert _state(case.database) == (4, 2, 0, 0)


def test_driver_refuses_physical_mapping_drift_before_sql(tmp_path: Path) -> None:
    with driver_case(tmp_path) as case:
        fields = default_fields()
        drifted = make_binding(
            PURCHASE_KEY,
            fields={
                "status": SetFieldBinding("status_drift", str, None, ExactStringComparator()),
                "submitted_at": fields["submitted_at"],
            },
        )
        tables = (
            SetReadTableBinding.seal(
                definition=PURCHASE_KEY,
                member_binding=drifted,
                table="purchase_order",
                key_column="id",
                version_column="revision",
                tenant_column="tenant",
                scope_column="scope",
            ),
            _tables(case.deployment)[1],
        )
        binding = SQLiteSetReadBinding.seal(tables, max_steps=1_000_000)
        with closing(sqlite3.connect(case.database)) as drifted_connection:
            driver = SQLiteSetReadDriver(
                database=case.database, connection=drifted_connection, binding=binding
            )
            refusal = _refused(
                lambda: driver.fetch(case.admit(default_request(limit=2, count_requested=True)))
            )
            assert refusal.code == ErrorCode.UNSUPPORTED
        assert _state(case.database) == (4, 2, 0, 0)


def test_nested_conjunction_predicate_is_pushed_down(tmp_path: Path) -> None:
    rows: tuple[Row, ...] = (
        ("purchase_order", "PO-1", TENANT, SCOPE, PENDING, "2026-01-01T09:00:00Z"),
        ("purchase_order", "PO-2", TENANT, SCOPE, "APPROVED", "2026-01-01T09:05:00Z"),
        ("expense_request", "EX-1", TENANT, SCOPE, PENDING, "2026-01-01T09:06:00Z"),
    )
    with driver_case(tmp_path, rows=rows) as case:
        page = case.fetch(
            default_request(
                limit=10,
                count_requested=True,
                predicate=AllOf(
                    (
                        Comparison("status", "==", PENDING),
                        Comparison(
                            "submitted_at",
                            ">=",
                            datetime(2026, 1, 1, 9, 5, tzinfo=UTC),
                        ),
                    )
                ),
            )
        )
        assert _keys(page) == ("EX-1",)
        assert page.count == 1


def test_typed_comparators_reject_coercion() -> None:
    text = ExactStringComparator()
    instant = UtcInstantComparator()
    assert text.compare("B", "a") < 0
    assert (
        instant.compare(
            datetime(2026, 1, 1, 9, 0, tzinfo=UTC),
            datetime(2026, 1, 1, 9, 0, tzinfo=UTC),
        )
        == 0
    )
    with pytest.raises(TypeError):
        text.compare("1", 1)
    with pytest.raises(ValueError):
        instant.compare(
            datetime(2026, 1, 1, 9, 0),
            datetime(2026, 1, 1, 9, 0, tzinfo=UTC),
        )


def test_same_identity_versions_require_separate_linked_deployments() -> None:
    """The version rank is real, but one admitted closure cannot span two versions.

    Load allows one version per identity in a linked graph, and manifest
    resolution selects one such deployment per pinned revision. This case is
    the concrete boundary evidence for why a consumer-visible same-identity
    version tie cannot be seeded without bypassing admission.
    """

    class PurchaseOrderV2(ObjectType):
        identity = PURCHASE_KEY.identity
        version = "2.0.0"
        keyType = "PO"
        implements = (Reviewable,)
        status = STATUS
        submitted_at = SUBMITTED_AT

    class ProcurementV2(Module):
        identity = "procurement_v2"
        version = "1.0.0"
        exports = (PurchaseOrderV2,)

    class InboxV2(Composition):
        identity = INBOX_KEY.identity
        version = "2.0.0"
        contract = Reviewable
        members = (PurchaseOrderV2,)

    class ApprovalV2(Module):
        identity = "approval_v2"
        version = "1.0.0"
        exports = (InboxV2,)

    v2_groups = (
        groups()[0],
        ModuleDeclarations(ProcurementV2, (PurchaseOrderV2,)),
        ModuleDeclarations(ApprovalV2, (InboxV2,)),
    )
    linked_v1 = link(load(*groups()))
    linked_v2 = link(load(*v2_groups))
    newest = DefinitionKey(PURCHASE_KEY.identity, "2.0.0")
    manifest_v2 = pin_read_manifest(linked_v2, DefinitionKey(INBOX_KEY.identity, "2.0.0"))
    resolved = resolve_read_manifest(manifest_v2, (linked_v1, linked_v2))
    assert tuple(
        (item.definition.identity, item.definition.version) for item in resolved.members
    ) == ((newest.identity, newest.version),)

    with pytest.raises(DuplicateIdentity):
        load(
            *groups(),
            ModuleDeclarations(ProcurementV2, (PurchaseOrderV2,)),
            ModuleDeclarations(ApprovalV2, (InboxV2,)),
        )


def test_cross_version_tie_order_reports_exact_identities_and_versions(
    tmp_path: Path,
) -> None:
    class ExpenseRequestV2(ObjectType):
        identity = EXPENSE_KEY.identity
        version = "2.0.0"
        keyType = "EX"
        implements = (Reviewable,)
        status = STATUS
        submitted_at = SUBMITTED_AT

    class FinanceV2(Module):
        identity = "finance_v2"
        version = "1.0.0"
        exports = (ExpenseRequestV2,)

    class InboxV2(Composition):
        identity = INBOX_KEY.identity
        version = "2.0.0"
        contract = Reviewable
        members = (PurchaseOrder, ExpenseRequestV2)

    class ApprovalV2(Module):
        identity = "approval_v2"
        version = "1.0.0"
        exports = (InboxV2,)

    precise = DefinitionKey(EXPENSE_KEY.identity, "2.0.0")
    inbox = DefinitionKey(INBOX_KEY.identity, "2.0.0")
    linked = link(
        load(
            groups()[0],
            groups()[1],
            ModuleDeclarations(FinanceV2, (ExpenseRequestV2,)),
            ModuleDeclarations(ApprovalV2, (InboxV2,)),
        )
    )
    closure = resolve_read_manifest(pin_read_manifest(linked, inbox), linked)
    fixture = build_fixture(tmp_path)
    resources = tuple(
        replace(resource, definition=precise) if resource.definition == EXPENSE_KEY else resource
        for resource in read_resources()
    )
    host = SetReadHost.bind(
        HostReadAuthority(resources, ()),
        fixture.registry_policy,
        fixture.ticket,
        child=CHILD,
        channel=CHANNEL,
    )
    fields = _production_fields()
    deployment = SetReadDeployment(
        CONTRACT_KEY,
        (
            make_binding(PURCHASE_KEY, fields=fields),
            make_binding(precise, fields=fields),
        ),
    )
    database = tmp_path / "cross-version.sqlite3"
    rows: tuple[Row, ...] = (
        ("purchase_order", "PO-A", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("expense_request", "EX-A", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("purchase_order", "PO-B", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
        ("expense_request", "EX-B", TENANT, SCOPE, PENDING, "2026-01-01T09:05:00Z"),
    )
    _create_database(database, rows)
    bindings = (
        SetReadTableBinding.seal(
            definition=PURCHASE_KEY,
            member_binding=cast(SetMemberBinding, deployment.member(PURCHASE_KEY)),
            table="purchase_order",
            key_column="id",
            version_column="revision",
            tenant_column="tenant",
            scope_column="scope",
        ),
        SetReadTableBinding.seal(
            definition=precise,
            member_binding=cast(SetMemberBinding, deployment.member(precise)),
            table="expense_request",
            key_column="id",
            version_column="revision",
            tenant_column="tenant",
            scope_column="scope",
        ),
    )
    before = _state(database)
    with closing(sqlite3.connect(database, isolation_level=None)) as connection:
        driver = SQLiteSetReadDriver(
            database=database,
            connection=connection,
            binding=SQLiteSetReadBinding.seal(bindings, max_steps=1_000_000),
        )
        first = read_set(
            provider=driver,
            host=host,
            closure=closure,
            deployment=deployment,
            request=default_request(limit=2, count_requested=True),
        )
        assert first.next_cursor
        assert tuple(
            (row.definition.identity, row.definition.version, row.key) for row in first.rows
        ) == (
            (EXPENSE_KEY.identity, "2.0.0", "EX-A"),
            (EXPENSE_KEY.identity, "2.0.0", "EX-B"),
        )
        assert first.count == 4

        second = driver.fetch(
            admit_set_read(
                host=host,
                closure=closure,
                deployment=deployment,
                request=default_request(limit=2, count_requested=True, cursor=first.next_cursor),
            )
        )
        assert tuple(
            (row.definition.identity, row.definition.version, row.key) for row in second.rows
        ) == (
            (PURCHASE_KEY.identity, "1.0.0", "PO-A"),
            (PURCHASE_KEY.identity, "1.0.0", "PO-B"),
        )
        assert second.count == 4
        assert second.next_cursor is None
    assert _state(database) == before
