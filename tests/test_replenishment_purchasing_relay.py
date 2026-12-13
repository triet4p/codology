"""Committed replenishment orders reach the purchasing receiver by relay.

Each journey commits a real local order trio (order, ledger, outbox intent)
in one local store, then relays the committed intent through the HTTP
connector to the separate-process purchasing receiver. The oracle reads
both stores directly and cross-checks identity, supplier, quantity,
delivery key and receipt; nothing is inferred from a local commit alone.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast

import pytest

from codology import EFFECT_READ_PERMISSION, Principal, read_effect_status
from codology.actions.ledger import serialize
from codology.actions.relay import (
    Delivery,
    InvalidOutboxMessage,
    OutboxMessage,
    deliver_committed,
)
from codology.adapters.sqlite.relay import SQLiteRelayStore, create_relay_schema
from examples.replenishment.binding import TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.purchasing_connector import (
    PURCHASING_TOKEN_ENV,
    PURCHASING_URL_ENV,
    ConnectorConfigError,
    PurchasingConnector,
    relay_committed_purchases,
)
from examples.replenishment.runtime import OrderReport, place_composed_order
from tests.test_purchasing_receiver import (
    _fresh_receiver,  # pyright: ignore[reportPrivateUsage]
    _read_store,  # pyright: ignore[reportPrivateUsage]
    _request,  # pyright: ignore[reportPrivateUsage]
    _start,  # pyright: ignore[reportPrivateUsage]
)

_REQUEST_KEY = "relay-journey-1"


def _placed(directory: Path, request_key: str = _REQUEST_KEY) -> tuple[Path, OrderReport]:
    database = create_fixture_database(directory / "local.sqlite3")
    report = place_composed_order(database, request_key)
    return database, report


def _relay_store(database: Path) -> SQLiteRelayStore:
    create_relay_schema(database)
    return SQLiteRelayStore(database)


def _connect_ro(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _outbox(
    database: Path,
) -> list[tuple[str, str, dict[str, object], str]]:
    with closing(_connect_ro(database)) as connection:
        rows = connection.execute(
            "SELECT id, dedup_id, payload, status FROM outbox ORDER BY id"
        ).fetchall()
    return [
        (
            str(row["id"]),
            str(row["dedup_id"]),
            cast(dict[str, object], json.loads(str(row["payload"]))),
            str(row["status"]),
        )
        for row in rows
    ]


def _local_order(database: Path) -> dict[str, object]:
    with closing(_connect_ro(database)) as connection:
        row = connection.execute(
            "SELECT id, product_id, warehouse_id, supplier_id, quantity, request_key "
            "FROM purchase_orders ORDER BY id"
        ).fetchone()
    assert row is not None
    return dict(row)


def _effect_rows(database: Path) -> list[tuple[str, str, int, str | None]]:
    with closing(_connect_ro(database)) as connection:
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
            str(row["dedup_id"]),
            str(row["status"]),
            int(cast(int, row["attempts"])),
            None if row["detail"] is None else str(row["detail"]),
        )
        for row in rows
    ]


def _expected_hash(document: dict[str, object]) -> str:
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _reader() -> Principal:
    return Principal("observer", TENANT, frozenset({EFFECT_READ_PERMISSION}))


def _connector(port: int, token: str) -> PurchasingConnector:
    return PurchasingConnector(f"http://127.0.0.1:{port}", token, timeout=5.0)


def _only(deliveries: tuple[Delivery, ...]) -> Delivery:
    assert len(deliveries) == 1
    return deliveries[0]


def _assert_remote_matches_local(
    database: Path, remote_database: Path, report: OrderReport
) -> dict[str, object]:
    """Cross-check the two stores field by field; return the remote row."""
    local = _local_order(database)
    payload_by_key = {
        row[1]: cast(dict[str, object], row[2]["payload"])
        for row in _outbox(database)
        if cast(dict[str, object], row[2]["payload"]).get("local_order_key") == report.order_id
    }
    assert len(payload_by_key) == 1
    dedup_id, payload = next(iter(payload_by_key.items()))
    document = next(row[2] for row in _outbox(database) if row[1] == dedup_id)
    assert payload["product_id"] == report.product_id
    assert payload["quantity"] == report.quantity
    assert payload["request_key"] == report.request_key
    assert local["id"] == report.order_id
    assert local["product_id"] == payload["product_id"]
    assert local["warehouse_id"] == payload["warehouse_id"]
    assert local["supplier_id"] == payload["supplier_id"]
    assert local["quantity"] == payload["quantity"] == report.quantity
    assert local["request_key"] == payload["request_key"] == report.request_key

    rows = _read_store(remote_database, dedup_id)
    assert len(rows) == 1
    remote = rows[0]
    assert remote["delivery_key"] == dedup_id
    assert remote["local_order_key"] == report.order_id
    assert remote["product_id"] == local["product_id"]
    assert remote["warehouse_id"] == local["warehouse_id"]
    assert remote["supplier_id"] == local["supplier_id"]
    assert remote["quantity"] == local["quantity"] == report.quantity
    assert remote["request_key"] == local["request_key"]
    assert remote["payload_hash"] == _expected_hash(document)
    assert isinstance(remote["receipt_id"], str) and remote["receipt_id"]
    assert isinstance(remote["remote_order_id"], str) and remote["remote_order_id"]
    return remote


def test_committed_intent_is_pending_until_the_receipt_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database, report = _placed(tmp_path)
    _, dedup_id, document, status = _outbox(database)[0]
    execution_id = str(document["execution_id"])
    assert status == "PENDING"

    receiver = _fresh_receiver(tmp_path)
    try:
        assert _read_store(receiver.database, dedup_id) == []
        store = _relay_store(database)
        pending = read_effect_status(store, _reader(), execution_id)
        assert len(pending) == 1
        assert pending[0].status == "PENDING" and pending[0].attempts == 0
        assert pending[0].detail is None

        monkeypatch.setenv(PURCHASING_URL_ENV, f"http://127.0.0.1:{receiver.port}")
        monkeypatch.setenv(PURCHASING_TOKEN_ENV, receiver.token)
        delivery = _only(relay_committed_purchases(database))

        remote = _assert_remote_matches_local(database, receiver.database, report)
        assert delivery.status == "DELIVERED" and delivery.recorded
        assert not delivery.replayed
        assert delivery.dedup_id == dedup_id
        assert delivery.detail == remote["receipt_id"]

        delivered = read_effect_status(store, _reader(), execution_id)
        assert len(delivered) == 1
        assert delivered[0].status == "DELIVERED" and delivered[0].attempts == 1
        assert delivered[0].detail == remote["receipt_id"]
        assert _outbox(database)[0][3] == "DELIVERED"
        assert _effect_rows(database) == [(dedup_id, "DELIVERED", 1, str(remote["receipt_id"]))]

        # A delivered effect is terminal: another pass sends nothing new.
        assert relay_committed_purchases(database) == ()
        assert len(_read_store(receiver.database, dedup_id)) == 1

        reconcile_status, reconciled = _request(
            receiver, "GET", f"/v1/purchase-orders/by-delivery-key/{dedup_id}"
        )
        assert reconcile_status == 200
        assert reconciled["receipt_id"] == remote["receipt_id"]
        assert reconciled["remote_order_id"] == remote["remote_order_id"]
        assert reconciled["payload_hash"] == remote["payload_hash"]
    finally:
        receiver.stop()

    restarted = _start(tmp_path / "receiver-restarted", receiver.database, receiver.token)
    try:
        rows = _read_store(restarted.database, dedup_id)
        assert len(rows) == 1
        assert rows[0]["receipt_id"] == remote["receipt_id"]
        assert rows[0]["remote_order_id"] == remote["remote_order_id"]
        assert rows[0]["payload_hash"] == remote["payload_hash"]
    finally:
        restarted.stop()


def test_receiver_down_keeps_pending_retry_then_delivers_with_the_same_key(
    tmp_path: Path,
) -> None:
    database, report = _placed(tmp_path)
    _, dedup_id, _, _ = _outbox(database)[0]

    receiver = _fresh_receiver(tmp_path)
    down_port = receiver.port
    receiver.stop()

    store = _relay_store(database)
    refused = _only(deliver_committed(store, _connector(down_port, receiver.token)))
    assert refused.status == "PENDING_RETRY" and refused.recorded
    assert refused.dedup_id == dedup_id
    assert _outbox(database)[0][3] == "PENDING_RETRY"
    assert _effect_rows(database)[0][:3] == (dedup_id, "PENDING_RETRY", 1)
    assert _read_store(receiver.database, dedup_id) == []

    restarted = _start(tmp_path / "receiver-back", receiver.database, receiver.token)
    try:
        delivered = _only(
            deliver_committed(
                SQLiteRelayStore(database), _connector(restarted.port, restarted.token)
            )
        )
        assert delivered.status == "DELIVERED" and delivered.recorded
        assert delivered.dedup_id == dedup_id
        assert not delivered.replayed
        assert _effect_rows(database)[0][:3] == (dedup_id, "DELIVERED", 2)
        remote = _assert_remote_matches_local(database, restarted.database, report)
        assert delivered.detail == remote["receipt_id"]
    finally:
        restarted.stop()


def test_an_ack_lost_after_the_receiver_committed_replays_to_one_order(
    tmp_path: Path,
) -> None:
    database, report = _placed(tmp_path)
    _, dedup_id, _, _ = _outbox(database)[0]
    receiver = _fresh_receiver(tmp_path)
    try:
        store = _relay_store(database)
        message = store.committed_messages()[0]
        # The receiver durably commits, but the sender side never records
        # the receipt (the crash/lost-ACK window): locally still pending.
        first_receipt = _connector(receiver.port, receiver.token).receive(message)
        assert _outbox(database)[0][3] == "PENDING"
        assert _effect_rows(database) == []
        assert len(_read_store(receiver.database, dedup_id)) == 1

        delivery = _only(
            deliver_committed(SQLiteRelayStore(database), _connector(receiver.port, receiver.token))
        )
        remote = _assert_remote_matches_local(database, receiver.database, report)
        assert delivery.status == "DELIVERED" and delivery.replayed and delivery.recorded
        assert delivery.detail == first_receipt.notification_id == remote["receipt_id"]
        assert len(_read_store(receiver.database, dedup_id)) == 1
    finally:
        receiver.stop()


def test_same_key_with_a_different_payload_fails_without_borrowing_the_receipt(
    tmp_path: Path,
) -> None:
    database, report = _placed(tmp_path)
    _, dedup_id, document, _ = _outbox(database)[0]
    receiver = _fresh_receiver(tmp_path)
    try:
        store = _relay_store(database)
        message = store.committed_messages()[0]
        # Seed the receiver under the same delivery key with another payload,
        # as a colliding second deployment hand-changing its store would.
        payload = dict(cast(dict[str, object], document["payload"]))
        payload["quantity"] = int(cast(int, payload["quantity"])) + 1
        tampered = dict(cast(dict[str, object], message.document))
        tampered["payload"] = payload
        seeded = _connector(receiver.port, receiver.token).receive(
            OutboxMessage(message.id, message.dedup_id, tampered, "PENDING", 0)
        )
        seeded_rows = _read_store(receiver.database, dedup_id)
        assert len(seeded_rows) == 1 and seeded_rows[0]["quantity"] == payload["quantity"]

        delivery = _only(
            deliver_committed(SQLiteRelayStore(database), _connector(receiver.port, receiver.token))
        )
        assert delivery.status == "FAILED" and delivery.recorded
        assert delivery.detail != seeded.notification_id
        assert _outbox(database)[0][3] == "FAILED"
        effect = _effect_rows(database)
        assert len(effect) == 1 and effect[0][1] == "FAILED"
        assert effect[0][3] != seeded.notification_id

        # The receiver still holds only the seeded order, untouched.
        rows = _read_store(receiver.database, dedup_id)
        assert len(rows) == 1
        assert rows[0]["receipt_id"] == seeded.notification_id
        assert rows[0]["payload_hash"] == _expected_hash(tampered)
        assert rows[0]["quantity"] == payload["quantity"]
        assert _local_order(database)["quantity"] == report.quantity

        # FAILED is terminal for the relay: no blind resend of the same key.
        assert (
            deliver_committed(SQLiteRelayStore(database), _connector(receiver.port, receiver.token))
            == ()
        )
    finally:
        receiver.stop()


def test_uncommitted_intent_never_reaches_the_transport(tmp_path: Path) -> None:
    database, report = _placed(tmp_path)
    _, dedup_id, document, _ = _outbox(database)[0]

    # An intent whose execution never committed (hand-inserted row racing a
    # rolled-back transaction) sits beside the real committed one.
    ghost = dict(document)
    ghost_payload = dict(cast(dict[str, object], document["payload"]))
    ghost_payload["local_order_key"] = "uncommitted-local-order"
    ghost["payload"] = ghost_payload
    ghost["execution_id"] = "uncommitted-execution"
    ghost["id"] = "uncommitted-execution:replenishment.purchase_order_submission"
    ghost["dedup_id"] = "uncommitted-delivery-key"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "INSERT INTO outbox (id, dedup_id, payload, status) VALUES (?, ?, ?, 'PENDING')",
            (ghost["id"], ghost["dedup_id"], serialize(ghost)),
        )
        connection.commit()

    receiver = _fresh_receiver(tmp_path)
    try:
        store = _relay_store(database)
        assert [m.dedup_id for m in store.committed_messages()] == [dedup_id]

        delivery = _only(deliver_committed(store, _connector(receiver.port, receiver.token)))
        assert delivery.status == "DELIVERED" and delivery.dedup_id == dedup_id
        _assert_remote_matches_local(database, receiver.database, report)
        assert _read_store(receiver.database, "uncommitted-delivery-key") == []

        statuses = {row[1]: row[3] for row in _outbox(database)}
        assert statuses[dedup_id] == "DELIVERED"
        assert statuses["uncommitted-delivery-key"] == "PENDING"
    finally:
        receiver.stop()


def test_a_wrong_token_is_permanent_and_stores_nothing(tmp_path: Path) -> None:
    database, _report = _placed(tmp_path)
    _, dedup_id, _, _ = _outbox(database)[0]
    receiver = _fresh_receiver(tmp_path)
    try:
        delivery = _only(
            deliver_committed(
                _relay_store(database), _connector(receiver.port, "not-the-lab-token")
            )
        )
        assert delivery.status == "FAILED" and delivery.recorded
        assert _outbox(database)[0][3] == "FAILED"
        effect = _effect_rows(database)
        assert len(effect) == 1 and effect[0][1] == "FAILED"
        assert effect[0][3] is not None and "401" in effect[0][3]
        assert _read_store(receiver.database, dedup_id) == []
        assert (
            deliver_committed(SQLiteRelayStore(database), _connector(receiver.port, receiver.token))
            == ()
        )
        assert _read_store(receiver.database, dedup_id) == []
    finally:
        receiver.stop()


@contextmanager
def _stub_receiver(status: int, body: bytes) -> Generator[str]:
    """Answer every POST with one canned response (receipt-validation cases)."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            self.rfile.read(length)
            self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _receipt_body(
    message: OutboxMessage,
    *,
    delivery_key: str | None = None,
    payload_hash: str | None = None,
) -> bytes:
    document = cast(dict[str, object], message.document)
    value: dict[str, object] = {
        "delivery_key": message.dedup_id if delivery_key is None else delivery_key,
        "remote_order_id": "lab-po-stub",
        "receipt_id": "lab-receipt-stub",
        "replayed": False,
        "payload_hash": _expected_hash(document) if payload_hash is None else payload_hash,
    }
    return json.dumps(value).encode("utf-8")


def test_the_connector_validates_receipts_the_real_receiver_cannot_fabricate(
    tmp_path: Path,
) -> None:
    """Malformed or lying receipts never become DELIVERED (stub transport).

    The real receiver always answers correctly, so these branches are driven
    against a canned-response HTTP server over a real socket; every outcome
    is still recorded through the real relay store beside the placed order.
    """

    def run_case(
        name: str,
        status: int,
        body: Callable[[OutboxMessage], bytes],
    ) -> tuple[Path, tuple[Delivery, ...]]:
        database, _report = _placed(tmp_path / name)
        store = _relay_store(database)
        message = store.committed_messages()[0]
        with _stub_receiver(status, body(message)) as base_url:
            connector = PurchasingConnector(base_url, "stub-token", timeout=5.0)
            return database, deliver_committed(store, connector)

    # A receipt for another delivery key: invalid, no attempt is recorded.
    def wrong_key(message: OutboxMessage) -> bytes:
        return _receipt_body(message, delivery_key="some-other-delivery-key")

    key_database, _ = _placed(tmp_path / "wrong-key-pending")
    key_store = _relay_store(key_database)
    key_message = key_store.committed_messages()[0]
    with (
        _stub_receiver(201, wrong_key(key_message)) as base_url,
        pytest.raises(InvalidOutboxMessage),
    ):
        deliver_committed(key_store, PurchasingConnector(base_url, "stub-token", timeout=5.0))
    assert _outbox(key_database)[0][3] == "PENDING"
    assert _effect_rows(key_database) == []

    # A receipt whose hash does not cover the sent document: retryable.
    def wrong_hash(message: OutboxMessage) -> bytes:
        return _receipt_body(message, payload_hash="sha256:" + "0" * 64)

    hash_database, hash_deliveries = run_case("wrong-hash", 201, wrong_hash)
    assert _only(hash_deliveries).status == "PENDING_RETRY"
    assert _outbox(hash_database)[0][3] == "PENDING_RETRY"

    # Unreadable and server-error responses are retryable, never delivered.
    garbled_database, garbled = run_case("garbled", 201, lambda _m: b"not-json{")
    assert _only(garbled).status == "PENDING_RETRY"
    assert _outbox(garbled_database)[0][3] == "PENDING_RETRY"

    server_database, server_error = run_case("server-error", 503, lambda _m: b'{"error": "down"}')
    assert _only(server_error).status == "PENDING_RETRY"
    assert _outbox(server_database)[0][3] == "PENDING_RETRY"

    # A client rejection is permanent: recorded FAILED, not retried.
    rejected_database, rejected = run_case("rejected", 422, lambda _m: b'{"error": "invalid"}')
    assert _only(rejected).status == "FAILED"
    assert _outbox(rejected_database)[0][3] == "FAILED"


def test_missing_host_configuration_is_refused_not_defaulted() -> None:
    with pytest.raises(ConnectorConfigError, match=PURCHASING_URL_ENV):
        PurchasingConnector.from_env(environ={})
    with pytest.raises(ConnectorConfigError, match=PURCHASING_TOKEN_ENV):
        PurchasingConnector.from_env(environ={PURCHASING_URL_ENV: "http://127.0.0.1:9"})
    with pytest.raises(ConnectorConfigError):
        PurchasingConnector("http://127.0.0.1:9", "")
    with pytest.raises(ConnectorConfigError):
        PurchasingConnector("ftp://127.0.0.1:9", "token")
    with pytest.raises(ConnectorConfigError):
        PurchasingConnector("http://127.0.0.1:9", "token", timeout=0)
    connector = PurchasingConnector.from_env(
        environ={
            PURCHASING_URL_ENV: "http://127.0.0.1:9",
            PURCHASING_TOKEN_ENV: "token",
        }
    )
    assert isinstance(connector, PurchasingConnector)


def test_importing_the_core_needs_no_purchasing_configuration() -> None:
    """The portable core imports cleanly without the connector or its env."""
    code = (
        "import sys\n"
        "import codology\n"
        "assert 'examples.replenishment.purchasing_connector' not in sys.modules\n"
        "assert 'examples.replenishment.purchasing_receiver' not in sys.modules\n"
        "print('core-import-ok')\n"
    )
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("REPL_LAB_PURCHASING_")
    }
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "core-import-ok" in completed.stdout
