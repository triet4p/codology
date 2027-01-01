"""Shared observation and fault-injection helpers for SQLite recovery tests.

Observation never writes: every snapshot, schema dump, row dump and hash uses
an independent read-only connection. The fault provider wraps a real SQLite
provider and loses only the commit acknowledgement after a genuine physical
commit; staging, rollback and the transaction itself stay the real adapter.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from codology.actions.binding import Capability, SessionPlan
from codology.actions.ledger import LedgerEntry, RequestScope
from codology.actions.outbox import EffectEnvelope, EffectIntent
from codology.actions.ports import CommitOutcomeUnknown, UnitOfWork
from codology.actions.results import ActionResult
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.relay import SQLiteRelayStore
from codology.read.query import VersionedRef
from examples.replenishment.action import (
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PURCHASE_ORDER_SUBMISSION,
)
from examples.replenishment.binding import ORDERER_IDENTITY, PROVIDER_NAME, SESSION, TENANT
from examples.replenishment.model import Product, Supplier, Warehouse
from examples.replenishment.order_context import (
    OrderContext,
    create_composed_order_context,
    invoke_composed_order,
)
from examples.replenishment.purchasing_connector import PurchasingConnector, RemoteObservation
from examples.replenishment.recovery import ComposedOrderRecovery, disposition_for_attempt
from examples.replenishment.runtime import (
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
)

REQUEST_KEY = "runtime-recovery-1"
PRODUCT_ID = "product-1"
ORDER_QUANTITY = 7
TRIO_TABLES = ("purchase_orders", "request_ledger", "outbox")
DENIED_DETAIL = "invoke request was refused by the engine gate."
UNKNOWN_COMMIT_DETAIL = "the commit outcome was not confirmed; reconcile before retrying."

Classification = Literal["not-written", "committed", "needs-retry", "needs-stop(reconcile)"]


@dataclass(frozen=True, slots=True)
class Prepared:
    """The guarded inputs one composed order invoke consumes."""

    context: OrderContext
    product: VersionedRef[Product]
    warehouse: VersionedRef[Warehouse]
    supplier: VersionedRef[Supplier]
    quantity: int
    reason: str


def connect_ro(database: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)


def snapshot_database(database: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Ordered row dump of every table in the file, via a read-only connection."""
    with closing(connect_ro(database)) as connection:
        names = tuple(
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        )
        snapshot: dict[str, tuple[tuple[object, ...], ...]] = {}
        for name in names:
            quoted = name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted}" ORDER BY rowid').fetchall()
            snapshot[name] = tuple(tuple(row) for row in rows)
        return snapshot


def schema_of(database: Path) -> tuple[tuple[object, ...], ...]:
    with closing(connect_ro(database)) as connection:
        rows = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
    return tuple(tuple(row) for row in rows)


def sha256_of(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def mutate_database(database: Path, *statements: str) -> None:
    """Land direct SQL statements (host DDL or DML) as an independent actor."""
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for statement in statements:
            connection.execute(statement)
        connection.commit()


def ledger_for_key(database: Path, request_key: str) -> tuple[tuple[object, ...], ...]:
    with closing(connect_ro(database)) as connection:
        rows = connection.execute(
            "SELECT tenant, principal, action, request_key, intent_fingerprint, execution_id, "
            "action_version, status, payload FROM request_ledger WHERE request_key = ? "
            "ORDER BY tenant, principal, action, request_key",
            (request_key,),
        ).fetchall()
    return tuple(tuple(row) for row in rows)


def trio_counts(snapshot: dict[str, tuple[tuple[object, ...], ...]]) -> tuple[int, int, int]:
    return (
        len(snapshot["purchase_orders"]),
        len(snapshot["request_ledger"]),
        len(snapshot["outbox"]),
    )


def prepare_order(database: Path) -> Prepared:
    """Assemble the composed context and guarded inputs for the fixture shortage."""
    context, _report, product_ref, warehouse_ref, supplier_ref, proposal = _guarded_shortage(
        database, create_composed_order_context(database)
    )
    return Prepared(
        context=context,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=proposal.quantity,
        reason=proposal.reason,
    )


def invoke_order(prepared: Prepared, request_key: str) -> ActionResult:
    return invoke_composed_order(
        prepared.context,
        product=prepared.product,
        warehouse=prepared.warehouse,
        supplier=prepared.supplier,
        quantity=prepared.quantity,
        reason=prepared.reason,
        request_key=request_key,
    )


def classify_attempt(result: ActionResult) -> Classification:
    """Name the durable meaning of one returned invoke outcome.

    Only a committed execution is ``committed``. A confirmed refusal or a
    provider-confirmed not-committed outcome is ``not-written`` and may be
    retried with the same key. An ambiguous ``UNKNOWN`` (lost acknowledgement)
    or a key-misuse conflict means stop and reconcile, never blind retry.
    """
    disposition = disposition_for_attempt(result)
    if disposition.state == "COMMITTED":
        return "committed"
    if disposition.state in ("CONFIRMED_NOT_COMMITTED", "REFUSED"):
        return "not-written"
    return "needs-stop(reconcile)"


def classify_reconcile(recovered: ComposedOrderRecovery) -> Classification:
    """Name what a fresh-context reconcile over the stored file establishes."""
    if recovered.state == "COMMITTED":
        return "committed"
    return "needs-stop(reconcile)"


def classify_relay(sender_status: str, remote_state: str) -> Classification:
    """Name the relay state from the local sender status and the remote oracle."""
    if sender_status == "DELIVERED" and remote_state == "CONFIRMED":
        return "committed"
    if sender_status == "PENDING_RETRY" and remote_state == "ABSENT":
        return "needs-retry"
    return "needs-stop(reconcile)"


def intent_trio(database: Path) -> dict[str, list[tuple[object, ...]]]:
    """Local order, ledger and intent rows excluding relay-owned outbox status."""
    with closing(connect_ro(database)) as connection:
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


def single_intent(database: Path) -> tuple[str, str, dict[str, object]]:
    with closing(connect_ro(database)) as connection:
        rows = connection.execute("SELECT id, dedup_id, payload FROM outbox ORDER BY id").fetchall()
    assert len(rows) == 1
    row = rows[0]
    return str(row[0]), str(row[1]), cast(dict[str, object], json.loads(str(row[2])))


def outbox_status(database: Path) -> str:
    with closing(connect_ro(database)) as connection:
        rows = connection.execute("SELECT status FROM outbox ORDER BY id").fetchall()
    assert len(rows) == 1
    return str(rows[0][0])


def effect_rows(database: Path) -> list[tuple[str, str, int, str | None]]:
    with closing(connect_ro(database)) as connection:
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


def post_without_receipt(port: int, token: str, dedup_id: str, document: dict[str, object]) -> None:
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


def remote_observation(port: int, token: str, database: Path) -> RemoteObservation:
    """Classify the receiver's durable state for the one committed intent."""
    connector = PurchasingConnector(f"http://127.0.0.1:{port}", token, timeout=5.0)
    message = SQLiteRelayStore(database).committed_messages()[0]
    return connector.classify_remote(message)


class LostAckUnit:
    """Delegate every unit call to the real SQLite unit, losing the commit acknowledgement."""

    def __init__(self, inner: UnitOfWork, fired: list[str]) -> None:
        self._inner = inner
        self._fired = fired

    def __getattr__(self, name: str) -> object:
        return cast(object, getattr(self._inner, name))

    def commit(self) -> None:
        self._inner.commit()
        self._fired.append("after_commit")
        raise CommitOutcomeUnknown(
            "simulated lost commit acknowledgement after a real physical commit"
        )


class LostAckProvider(SQLiteProvider):
    """The real SQLite provider whose commit acknowledgement is lost after the commit."""

    _fired: list[str]

    def __init__(self, inner: SQLiteProvider, fired: list[str]) -> None:
        self.__dict__.update(inner.__dict__)
        self._fired = fired

    def begin(self, plan: SessionPlan) -> UnitOfWork:
        return cast(UnitOfWork, LostAckUnit(super().begin(plan), self._fired))


def unit_plan() -> SessionPlan:
    return SessionPlan(
        PROVIDER_NAME,
        SESSION,
        frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
        (),
    )


def sample_entry(request_key: str, execution_id: str) -> LedgerEntry:
    return LedgerEntry(
        RequestScope(TENANT, ORDERER_IDENTITY, PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity),
        request_key,
        "intent-fingerprint",
        execution_id,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version,
        "COMMITTED",
        "{}",
    )


def sample_envelope() -> EffectEnvelope:
    return EffectEnvelope(
        EffectIntent(PURCHASE_ORDER_SUBMISSION, {"local_order_key": "order-1"}, "dedup-1"),
        "execution-1",
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        None,
    )
