"""SQLite transaction atomicity for the composed order Action with an Effect.

Every case drives the real composed order root against a fresh file-backed
SQLite fixture and observes the file only through independent read-only
connections: full table snapshots enumerate every non-internal table from
``sqlite_master`` and dump its rows in rowid order. A successful invoke
commits exactly one purchase order, one request-ledger entry and one pending
outbox intent with coherent key, product and quantity — the intent is not a
delivery. Failures injected after the child order row has been staged and
before the physical commit — a commit-phase plan-authorization refusal, a
commit-time freshness-guard mismatch and SQLite write-boundary abort triggers
— leave every table row-identical to the pre-invoke snapshot, consume no
request key, and a later retry under the same key commits exactly once. The
database is reopened (fresh connections after collecting the provider) to
show commit durability and rollback durability. The relay is exercised as a
separate concern: a committed intent is not a delivery, a wire send without a
validated receipt leaves the local state intent-only, and ``DELIVERED``
appears only after the receiver's durable receipt row is read and recorded.
"""

from __future__ import annotations

import gc
import hashlib
import http.client
import json
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from codology.actions.engine import invoke
from codology.actions.ports import Assignment, GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult
from codology.adapters.sqlite.relay import create_relay_schema
from codology.model.snapshot import DefinitionKey
from codology.read.query import VersionedRef
from examples.replenishment.action import (
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PURCHASE_ORDER_SUBMISSION,
)
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import PURCHASE_ORDER, Product, Supplier, Warehouse
from examples.replenishment.order_context import (
    OrderContext,
    create_composed_order_context,
    invoke_composed_order,
)
from examples.replenishment.purchasing_connector import (
    PurchasingConnector,
    reconcile_committed_purchases,
    relay_committed_purchases,
)
from examples.replenishment.runtime import (
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
    place_composed_order,
)
from tests.test_purchasing_receiver import (
    _fresh_receiver,  # pyright: ignore[reportPrivateUsage]
    _read_store,  # pyright: ignore[reportPrivateUsage]
)

_REQUEST_KEY = "runtime-atomicity-1"
_PRODUCT_ID = "product-1"
_REQUIRED_TABLES = (
    "outbox",
    "products",
    "purchase_orders",
    "request_ledger",
    "suppliers",
    "warehouses",
)
_TRIO_TABLES = ("purchase_orders", "request_ledger", "outbox")
_RELAY_TABLES = ("effect_delivery", "local_notifications", "notification_inbox")
_DENIED_DETAIL = "invoke request was refused by the engine gate."
_STALE_DETAIL = "the resolved world changed; re-read and recompute before retrying."
_WRITE_FIELDS = frozenset({"product_id", "warehouse_id", "supplier_id", "quantity", "request_key"})


@dataclass(frozen=True, slots=True)
class _Prepared:
    """The guarded inputs one composed order invoke consumes."""

    context: OrderContext
    product: VersionedRef[Product]
    warehouse: VersionedRef[Warehouse]
    supplier: VersionedRef[Supplier]
    quantity: int
    reason: str


def _tables(connection: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    )


def _snapshot(database: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Ordered row dump of every table in the file, via a read-only connection."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        snapshot: dict[str, tuple[tuple[object, ...], ...]] = {}
        for name in _tables(connection):
            quoted = name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted}" ORDER BY rowid').fetchall()
            snapshot[name] = tuple(tuple(row) for row in rows)
        return snapshot


def _schema(database: Path) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
    return tuple(tuple(row) for row in rows)


def _sha256(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def _connecting_ro(database: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)


def _ledger_for_key(database: Path, request_key: str) -> tuple[tuple[object, ...], ...]:
    with closing(_connecting_ro(database)) as connection:
        rows = connection.execute(
            "SELECT tenant, principal, action, request_key, intent_fingerprint, execution_id, "
            "action_version, status, payload FROM request_ledger WHERE request_key = ? "
            "ORDER BY tenant, principal, action, request_key",
            (request_key,),
        ).fetchall()
    return tuple(tuple(row) for row in rows)


def _mutate(database: Path, *statements: str) -> None:
    """Land one direct SQL statement (DDL or DML) as an independent actor."""
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for statement in statements:
            connection.execute(statement)
        connection.commit()


def _fields(assignments: Sequence[Assignment]) -> dict[str, object]:
    return {assignment.column: assignment.value for assignment in assignments}


def _expected_fields(request_key: str) -> dict[str, object]:
    return {
        "product_id": _PRODUCT_ID,
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 7,
        "request_key": request_key,
    }


def _prepare(database: Path) -> _Prepared:
    """Assemble the composed context and guarded inputs for the fixture shortage."""
    context, _report, product_ref, warehouse_ref, supplier_ref, proposal = _guarded_shortage(
        database, create_composed_order_context(database)
    )
    return _Prepared(
        context=context,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=proposal.quantity,
        reason=proposal.reason,
    )


def _invoke(
    prepared: _Prepared,
    request_key: str,
    *,
    authorize_plan: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
) -> ActionResult:
    return invoke_composed_order(
        prepared.context,
        product=prepared.product,
        warehouse=prepared.warehouse,
        supplier=prepared.supplier,
        quantity=prepared.quantity,
        reason=prepared.reason,
        request_key=request_key,
        authorize_plan=authorize_plan,
    )


def _invoke_with_authorizer(
    prepared: _Prepared,
    request_key: str,
    write_authorizer: Callable[[DefinitionKey, frozenset[str]], None],
) -> ActionResult:
    context = prepared.context
    return invoke(
        linked=context.wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=context.wiring.bound,
        provider=context.wiring.provider,
        principal=context.principal,
        grants=context.grants,
        parameters={
            "product": prepared.product,
            "warehouse": prepared.warehouse,
            "supplier": prepared.supplier,
            "quantity": prepared.quantity,
            "reason": prepared.reason,
            "request_key": request_key,
        },
        request_key=request_key,
        write_authorizer=write_authorizer,
    )


def _assert_committed_trio(
    database: Path, result: ActionResult, request_key: str
) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Assert the committed order, ledger entry and pending outbox intent agree."""
    assert result.attempt.code == "COMMITTED"
    assert result.attempt.detail is None
    assert result.execution is not None
    execution = result.execution
    assert execution.status == "COMMITTED"
    assert execution.deduplicated is False
    fields = _expected_fields(request_key)
    committed = next(
        (change for change in execution.committed if change.resource == PURCHASE_ORDER.identity),
        None,
    )
    assert committed is not None
    assert _fields(committed.changes) == fields

    snapshot = _snapshot(database)
    assert set(_REQUIRED_TABLES) <= set(snapshot)
    assert set(_RELAY_TABLES).isdisjoint(snapshot)
    orders = snapshot["purchase_orders"]
    ledger = snapshot["request_ledger"]
    outbox = snapshot["outbox"]
    assert len(orders) == 1
    assert len(ledger) == 1
    assert len(outbox) == 1

    order_id = orders[0][0]
    assert order_id == committed.key
    assert orders[0] == (
        order_id,
        TENANT,
        SCOPE,
        _PRODUCT_ID,
        "warehouse-1",
        "supplier-1",
        7,
        request_key,
        1,
    )
    ledger_tenant, principal, action, ledger_key, fingerprint, execution_id, version, status, _ = (
        ledger[0]
    )
    assert (ledger_tenant, principal, action, ledger_key) == (
        TENANT,
        execution.requester.identity,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        request_key,
    )
    assert fingerprint == result.attempt.intent_fingerprint
    assert execution_id == execution.execution_id
    assert version == PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version
    assert status == "COMMITTED"

    intent_id, dedup_id, raw_document, intent_status = outbox[0]
    assert intent_status == "PENDING"
    assert intent_id == f"{execution_id}:{PURCHASE_ORDER_SUBMISSION.identity}"
    document = cast(dict[str, object], json.loads(cast(str, raw_document)))
    assert document["id"] == intent_id
    assert document["dedup_id"] == dedup_id
    assert document["execution_id"] == execution_id
    assert document["effect"] == {
        "identity": PURCHASE_ORDER_SUBMISSION.identity,
        "version": PURCHASE_ORDER_SUBMISSION.version,
    }
    assert document["action"] == {
        "identity": PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        "version": PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version,
    }
    assert document["approver"] is None
    payload = cast(dict[str, object], document["payload"])
    assert {name: payload[name] for name in fields} == fields
    assert payload["local_order_key"] == order_id
    assert payload["quantity"] == orders[0][6] == 7
    assert payload["request_key"] == orders[0][7] == request_key
    return snapshot


def _assert_all_or_nothing(
    database: Path,
    before_rows: dict[str, tuple[tuple[object, ...], ...]],
    before_schema: tuple[tuple[object, ...], ...],
    before_sha256: str,
    request_key: str = _REQUEST_KEY,
) -> None:
    """Assert every table, the schema and the file bytes match the pre-invoke world."""
    after = _snapshot(database)
    assert after == before_rows
    for name in _TRIO_TABLES:
        assert after[name] == before_rows[name] == ()
    assert _ledger_for_key(database, request_key) == ()
    assert _schema(database) == before_schema
    assert _sha256(database) == before_sha256
    for suffix in ("-journal", "-wal", "-shm"):
        assert not Path(f"{database}{suffix}").exists()
    # Reopen durability: release any in-process reference and read the file anew.
    gc.collect()
    assert _snapshot(database) == before_rows


def _assert_retry_commits(database: Path, request_key: str = _REQUEST_KEY) -> None:
    """A rolled-back attempt must not consume the key: the same key commits once."""
    prepared = _prepare(database)
    result = _invoke(prepared, request_key)
    snapshot = _assert_committed_trio(database, result, request_key)
    assert len(snapshot["purchase_orders"]) == 1
    assert len(snapshot["request_ledger"]) == 1
    assert len(snapshot["outbox"]) == 1


def _row_count(snapshot: dict[str, tuple[tuple[object, ...], ...]], name: str) -> int:
    return len(snapshot[name])


def test_composed_order_success_commits_order_ledger_and_pending_intent_together(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    before = _snapshot(database)
    schema_before = _schema(database)
    prepared = _prepare(database)
    assert _snapshot(database) == before

    result = _invoke(prepared, _REQUEST_KEY)

    after = _assert_committed_trio(database, result, _REQUEST_KEY)
    for unchanged in ("warehouses", "suppliers", "products"):
        assert after[unchanged] == before[unchanged]
    assert [_row_count(before, name) for name in _TRIO_TABLES] == [0, 0, 0]
    assert [_row_count(after, name) for name in _TRIO_TABLES] == [1, 1, 1]
    assert _schema(database) == schema_before
    # The intent must not be presented as a delivery without receipt handling.
    assert after["outbox"][0][3] == "PENDING"
    assert "effect_delivery" not in after

    # Reopen durability: dispose the in-process wiring, read the closed file anew.
    del prepared, result
    gc.collect()
    reopened = _snapshot(database)
    assert reopened == after
    assert len(_ledger_for_key(database, _REQUEST_KEY)) == 1
    with closing(_connecting_ro(database)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    for suffix in ("-journal", "-wal", "-shm"):
        assert not Path(f"{database}{suffix}").exists()


def test_commit_phase_plan_authorization_failure_rolls_back_all_three(tmp_path: Path) -> None:
    """Fault point: the commit-phase plan recheck after all three writes are staged."""
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    prepared = _prepare(database)
    before = _snapshot(database)
    schema_before = _schema(database)
    sha_before = _sha256(database)
    observed: list[dict[str, tuple[tuple[object, ...], ...]]] = []
    seen_plans: list[tuple[GuardedCreate, ...]] = []

    def authorize_plan(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        assert writes == ()
        seen_plans.append(creates)
        observed.append(_snapshot(database))
        if len(seen_plans) == 2:
            raise PermissionError("commit-phase authority recheck refused the staged plan.")

    result = _invoke(prepared, _REQUEST_KEY, authorize_plan=authorize_plan)

    # Two judgments: pre-staging, then the commit-phase recheck after the child
    # create, ledger entry and outbox intent were written inside the open unit.
    assert len(seen_plans) == 2
    assert all(len(creates) == 1 for creates in seen_plans)
    create = seen_plans[0][0]
    assert (create.resource, create.tenant, create.scopes) == (
        PURCHASE_ORDER.identity,
        TENANT,
        (SCOPE,),
    )
    assert _fields(create.values) == _expected_fields(_REQUEST_KEY)
    # An independent read-only connection sees none of the staged rows at either
    # judgment, and the rollback leaves the file byte-identical to pre-invoke.
    assert observed == [before, before]
    assert result.attempt.code == "DENIED"
    assert result.attempt.detail == _DENIED_DETAIL
    assert result.attempt.reason is None
    assert result.execution is None
    assert result.writes == ()
    _assert_all_or_nothing(database, before, schema_before, sha_before)
    _assert_retry_commits(database)


def test_commit_freshness_guard_failure_after_staging_rolls_back_all_three(
    tmp_path: Path,
) -> None:
    """Fault point: the in-transaction freshness guard check after staging.

    A host DDL trigger mutates the guarded product row when the child order row
    is inserted; the staged order, ledger entry and outbox intent must all roll
    back when the commit-time guard proves the pinned product row is stale.
    """
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    _mutate(
        database,
        "CREATE TRIGGER reserve_after_order AFTER INSERT ON purchase_orders "
        "BEGIN "
        "UPDATE products SET reserved_stock = reserved_stock + NEW.quantity, "
        "version = version + 1 "
        "WHERE tenant = NEW.tenant AND id = NEW.product_id; "
        "END",
    )
    prepared = _prepare(database)
    before = _snapshot(database)
    schema_before = _schema(database)
    sha_before = _sha256(database)

    result = _invoke(prepared, _REQUEST_KEY)

    assert result.attempt.code == "StalePlan"
    assert result.attempt.detail == _STALE_DETAIL
    assert result.attempt.reason is None
    assert result.execution is None
    assert result.writes == ()
    _assert_all_or_nothing(database, before, schema_before, sha_before)
    # The trigger's product update rolled back with the order row it fired on.
    assert _snapshot(database)["products"] == before["products"]

    _mutate(database, "DROP TRIGGER reserve_after_order")
    _assert_retry_commits(database)


@pytest.mark.parametrize(
    ("table", "raised"),
    [
        ("purchase_orders", False),
        ("request_ledger", False),
        ("outbox", True),
    ],
    ids=["create-abort", "ledger-abort", "outbox-abort"],
)
def test_sqlite_write_boundary_abort_rolls_back_every_staged_row(
    tmp_path: Path, table: str, raised: bool
) -> None:
    """Fault point: SQLite aborts a staged INSERT at the write boundary.

    The trigger aborts at the child create, the ledger claim or the outbox
    intent; in the latter two cases earlier writes are already staged inside
    the same transaction and must roll back with the aborting one.
    """
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    _mutate(
        database,
        f"CREATE TRIGGER reject_write BEFORE INSERT ON {table} "
        f"BEGIN SELECT RAISE(ABORT, 'injected write failure at {table}'); END",
    )
    prepared = _prepare(database)
    before = _snapshot(database)
    schema_before = _schema(database)
    sha_before = _sha256(database)

    if raised:
        with pytest.raises(sqlite3.IntegrityError, match=f"injected write failure at {table}"):
            _invoke(prepared, _REQUEST_KEY)
    else:
        result = _invoke(prepared, _REQUEST_KEY)
        assert result.attempt.code == "DENIED"
        assert result.execution is None
        assert result.writes == ()

    _assert_all_or_nothing(database, before, schema_before, sha_before)
    _mutate(database, "DROP TRIGGER reject_write")
    _assert_retry_commits(database)


def test_mid_handler_refusal_during_child_registration_discards_unit(tmp_path: Path) -> None:
    """Fault point: the child's guarded registration is refused while the root handler runs."""
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    prepared = _prepare(database)
    before = _snapshot(database)
    schema_before = _schema(database)
    sha_before = _sha256(database)
    calls: list[tuple[str, frozenset[str]]] = []

    def refuse_create(definition: DefinitionKey, fields: frozenset[str]) -> None:
        calls.append((definition.identity, fields))
        raise PermissionError("mid-handler write authorization refused.")

    result = _invoke_with_authorizer(prepared, _REQUEST_KEY, refuse_create)

    assert calls == [(PURCHASE_ORDER.identity, _WRITE_FIELDS)]
    assert result.attempt.code == "DENIED"
    assert result.attempt.detail == _DENIED_DETAIL
    assert result.execution is None
    assert result.writes == ()
    _assert_all_or_nothing(database, before, schema_before, sha_before)
    _assert_retry_commits(database)


def _intent_trio(database: Path) -> dict[str, list[tuple[object, ...]]]:
    """Local order, ledger and intent rows excluding relay-owned outbox status."""
    with closing(_connecting_ro(database)) as connection:
        orders = [
            tuple(row)
            for row in connection.execute(
                "SELECT id, product_id, warehouse_id, supplier_id, quantity, request_key "
                "FROM purchase_orders ORDER BY id"
            ).fetchall()
        ]
        ledger = [
            tuple(row)
            for row in connection.execute(
                "SELECT execution_id, status, tenant, principal, action, request_key "
                "FROM request_ledger ORDER BY execution_id"
            ).fetchall()
        ]
        intents = [
            tuple(row)
            for row in connection.execute(
                "SELECT id, dedup_id, payload FROM outbox ORDER BY id"
            ).fetchall()
        ]
    return {"orders": orders, "ledger": ledger, "intents": intents}


def _single_intent(database: Path) -> tuple[str, str, dict[str, object]]:
    with closing(_connecting_ro(database)) as connection:
        rows = connection.execute("SELECT id, dedup_id, payload FROM outbox ORDER BY id").fetchall()
    assert len(rows) == 1
    row = rows[0]
    return str(row[0]), str(row[1]), cast(dict[str, object], json.loads(str(row[2])))


def _outbox_status(database: Path) -> str:
    with closing(_connecting_ro(database)) as connection:
        rows = connection.execute("SELECT status FROM outbox ORDER BY id").fetchall()
    assert len(rows) == 1
    return str(rows[0][0])


def _effect_rows(database: Path) -> list[tuple[str, str, int, str | None]]:
    with closing(_connecting_ro(database)) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'effect_delivery'"
        ).fetchone()
        if exists is None:
            return []
        rows = connection.execute(
            "SELECT dedup_id, status, attempts, detail FROM effect_delivery ORDER BY dedup_id"
        ).fetchall()
    return [
        (
            str(row[0]),
            str(row[1]),
            int(cast(int, row[2])),
            None if row[3] is None else str(row[3]),
        )
        for row in rows
    ]


def _post_without_receipt(
    port: int, token: str, dedup_id: str, document: dict[str, object]
) -> None:
    """POST the committed document verbatim; the receiver drops the ACK."""
    body = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(
            "POST",
            "/v1/purchase-orders",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": dedup_id,
                "Authorization": f"Bearer {token}",
                "X-Lab-Drop-Ack": "1",
            },
        )
        response = connection.getresponse()
        response.read()
    finally:
        connection.close()


def test_relay_transport_failure_without_receipt_keeps_intent_undelivered(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    place_composed_order(database, _REQUEST_KEY)
    create_relay_schema(database)
    before = _intent_trio(database)
    intent_id, dedup_id, document = _single_intent(database)
    assert _outbox_status(database) == "PENDING"
    assert _effect_rows(database) == []

    receiver = _fresh_receiver(tmp_path)
    remote_database, dead_port, token = receiver.database, receiver.port, receiver.token
    receiver.stop()

    connector = PurchasingConnector(f"http://127.0.0.1:{dead_port}", token, timeout=2.0)
    deliveries = relay_committed_purchases(database, connector)

    assert len(deliveries) == 1
    delivery = deliveries[0]
    assert (delivery.id, delivery.dedup_id, delivery.status, delivery.recorded) == (
        intent_id,
        dedup_id,
        "PENDING_RETRY",
        True,
    )
    # No receiver receipt row exists and the local store keeps only the intent.
    assert _read_store(remote_database, dedup_id) == []
    assert _outbox_status(database) == "PENDING_RETRY"
    assert _effect_rows(database) == [(dedup_id, "PENDING_RETRY", 1, delivery.detail)]
    assert _intent_trio(database) == before
    assert document["dedup_id"] == dedup_id


def test_delivery_is_claimed_only_after_receiver_receipt_row_is_recorded(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    report = place_composed_order(database, _REQUEST_KEY)
    create_relay_schema(database)
    before = _intent_trio(database)
    _intent_id, dedup_id, document = _single_intent(database)
    assert _outbox_status(database) == "PENDING"
    assert _effect_rows(database) == []

    receiver = _fresh_receiver(tmp_path, allow_drop_ack=True)
    receipt_id = ""
    try:
        # The wire send reaches the receiver, which commits its order and its
        # receipt, then drops the ACK: no receipt reaches the sender.
        with pytest.raises((http.client.HTTPException, ConnectionError)):
            _post_without_receipt(receiver.port, receiver.token, dedup_id, document)
        received = _read_store(receiver.database, dedup_id)
        assert len(received) == 1
        receipt_id = cast(str, received[0]["receipt_id"])
        assert received[0]["local_order_key"] == report.order_id
        assert received[0]["product_id"] == _PRODUCT_ID
        assert received[0]["quantity"] == report.quantity == 7
        assert received[0]["request_key"] == report.request_key == _REQUEST_KEY

        # Without the validated receipt the local state stays intent-only.
        assert _outbox_status(database) == "PENDING"
        assert _effect_rows(database) == []
        assert _intent_trio(database) == before

        # A relay pass validates the receiver's durable receipt and only then
        # records DELIVERED beside the committed intent.
        connector = PurchasingConnector(
            f"http://127.0.0.1:{receiver.port}", receiver.token, timeout=5.0
        )
        deliveries = reconcile_committed_purchases(database, connector)
        assert len(deliveries) == 1
        delivery = deliveries[0]
        assert (delivery.dedup_id, delivery.status, delivery.recorded, delivery.replayed) == (
            dedup_id,
            "DELIVERED",
            True,
            True,
        )
        assert delivery.detail == receipt_id
        assert _outbox_status(database) == "DELIVERED"
        assert _effect_rows(database) == [(dedup_id, "DELIVERED", 1, receipt_id)]
        assert len(_read_store(receiver.database, dedup_id)) == 1
        assert _intent_trio(database) == before
    finally:
        receiver.stop()

    # Reopen durability of the recorded delivery state in the local store.
    gc.collect()
    assert _effect_rows(database) == [(dedup_id, "DELIVERED", 1, receipt_id)]
    assert _outbox_status(database) == "DELIVERED"
    assert _intent_trio(database) == before
