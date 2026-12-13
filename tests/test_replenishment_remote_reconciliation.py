"""Remote outcomes that cannot be reconciled stay held, never delivered.

Each case commits one real local order trio (order, ledger, outbox intent)
and then drives the reconcile-before-resend relay pass. The classification
comes from a lookup by the committed delivery key; only a verified outcome
(confirmed absent, or confirmed present so the resend replays the same
remote order) may send. An unavailable lookup, an unusable receipt or a
refusal holds or fails the intent beside its committed row without sending
anything, and an independent read of the receiver store is the oracle for
what the remote side actually holds.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import sqlite3
import threading
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast

import pytest

from codology.actions.relay import Delivery, OutboxMessage
from codology.adapters.sqlite.relay import SQLiteRelayStore, create_relay_schema
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.purchasing_connector import (
    PurchasingConnector,
    reconcile_committed_purchases,
)
from examples.replenishment.runtime import OrderReport, place_composed_order
from tests.test_purchasing_receiver import (
    _fresh_receiver,  # pyright: ignore[reportPrivateUsage]
    _read_store,  # pyright: ignore[reportPrivateUsage]
    _start,  # pyright: ignore[reportPrivateUsage]
)
from tests.test_replenishment_relay_recovery import (
    _effect_rows,  # pyright: ignore[reportPrivateUsage]
    _intent,  # pyright: ignore[reportPrivateUsage]
    _send_committed_document_with_dropped_ack,  # pyright: ignore[reportPrivateUsage]
    _trio,  # pyright: ignore[reportPrivateUsage]
)

_REQUEST_KEY = "remote-reconciliation-1"
_TOKEN = "stub-token"


def _placed(directory: Path) -> tuple[Path, OrderReport]:
    database = create_fixture_database(directory / "local.sqlite3")
    report = place_composed_order(database, _REQUEST_KEY)
    create_relay_schema(database)
    return database, report


def _expected_hash(document: dict[str, object]) -> str:
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _receipt_body(
    document: dict[str, object],
    *,
    delivery_key: str | None = None,
    payload_hash: str | None = None,
    receipt_id: str = "lab-receipt-stub",
    replayed: bool = False,
) -> bytes:
    value: dict[str, object] = {
        "delivery_key": cast(str, document["dedup_id"]) if delivery_key is None else delivery_key,
        "remote_order_id": "lab-po-stub",
        "receipt_id": receipt_id,
        "replayed": replayed,
        "payload_hash": _expected_hash(document) if payload_hash is None else payload_hash,
    }
    return json.dumps(value).encode("utf-8")


@dataclass
class _StubControl:
    """Programmable canned responses plus the observed request methods."""

    requests: list[str] = field(default_factory=list[str])
    get_status: int = 503
    get_body: bytes = b'{"error": "down"}'
    post_status: int = 201
    post_body: bytes = b""


@contextmanager
def _stub_receiver() -> Generator[tuple[str, _StubControl]]:
    """Answer GET/POST with canned responses over a real socket, recording calls."""
    control = _StubControl()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            return

        def _answer(self, status: int, body: bytes) -> None:
            self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            control.requests.append("GET")
            self._answer(control.get_status, control.get_body)

        def do_POST(self) -> None:
            control.requests.append("POST")
            length = int(self.headers.get("Content-Length", "0") or "0")
            self.rfile.read(length)
            self._answer(control.post_status, control.post_body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", control
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _outbox_status(database: Path) -> str:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        row = connection.execute("SELECT status FROM outbox").fetchone()
    assert row is not None
    return str(row[0])


def _only(deliveries: tuple[Delivery, ...]) -> Delivery:
    assert len(deliveries) == 1
    return deliveries[0]


def _connector(base_url: str) -> PurchasingConnector:
    return PurchasingConnector(base_url, _TOKEN, timeout=5.0)


def _message(database: Path) -> OutboxMessage:
    return SQLiteRelayStore(database).committed_messages()[0]


def test_unavailable_lookup_holds_without_sending_then_verified_absence_sends(
    tmp_path: Path,
) -> None:
    database, _report = _placed(tmp_path)
    _row_id, dedup_id, _payload, document = _intent(database)
    before = _trio(database)
    valid_receipt = _receipt_body(document)

    with _stub_receiver() as (base_url, control):
        connector = _connector(base_url)
        # The receiver cannot answer the lookup (503): the outcome is
        # unknown, so nothing may be sent and nothing counts as delivered.
        control.get_status = 503
        control.post_body = valid_receipt
        observation = connector.classify_remote(_message(database))
        assert observation.state == "UNKNOWN" and observation.receipt is None
        control.requests.clear()

        held = _only(reconcile_committed_purchases(database, connector))
        assert held.status == "PENDING_RETRY" and held.recorded
        assert held.dedup_id == dedup_id
        assert "unknown" in str(held.detail)
        assert control.requests == ["GET"]  # looked up, never sent blind
        assert _outbox_status(database) == "PENDING_RETRY"
        effects = _effect_rows(database)
        assert len(effects) == 1 and effects[0][1] == "PENDING_RETRY"
        assert effects[0][3] is not None and "unknown" in effects[0][3]
        assert _trio(database) == before

        # The receiver now confirms absence under this delivery key: the
        # unchanged document may be sent exactly once, after the lookup.
        control.get_status = 404
        control.get_body = b'{"error": "absent"}'
        control.requests.clear()
        delivered = _only(reconcile_committed_purchases(database, connector))
        assert delivered.status == "DELIVERED" and delivered.recorded
        assert delivered.detail == "lab-receipt-stub"
        assert delivered.replayed is False
        assert control.requests == ["GET", "POST"]
        assert _outbox_status(database) == "DELIVERED"
        assert _effect_rows(database) == [(dedup_id, "DELIVERED", 2, "lab-receipt-stub")]
        assert _trio(database) == before

        # DELIVERED is terminal: no further lookup or send happens.
        control.requests.clear()
        assert reconcile_committed_purchases(database, connector) == ()
        assert control.requests == []


def test_mismatched_lookup_receipt_holds_without_sending(tmp_path: Path) -> None:
    def wrong_hash(document: dict[str, object]) -> bytes:
        return _receipt_body(document, payload_hash="sha256:" + "0" * 64)

    def wrong_key(document: dict[str, object]) -> bytes:
        return _receipt_body(document, delivery_key="some-other-key")

    def garbled(_document: dict[str, object]) -> bytes:
        return b"not-json{"

    cases: tuple[Callable[[dict[str, object]], bytes], ...] = (wrong_hash, wrong_key, garbled)
    for index, make_body in enumerate(cases):
        database, _report = _placed(tmp_path / f"case-{index}")
        _row_id, dedup_id, _payload, document = _intent(database)
        before = _trio(database)

        with _stub_receiver() as (base_url, control):
            connector = _connector(base_url)
            control.get_status = 200
            control.get_body = make_body(document)
            control.post_body = _receipt_body(document)

            observation = connector.classify_remote(_message(database))
            assert observation.state == "RECEIPT_MISMATCH" and observation.receipt is None
            control.requests.clear()

            held = _only(reconcile_committed_purchases(database, connector))
            assert held.status == "PENDING_RETRY" and held.recorded
            assert "mismatch" in str(held.detail)
            assert control.requests == ["GET"]  # held, never resent blind
            assert _outbox_status(database) == "PENDING_RETRY"
            effects = _effect_rows(database)
            assert (
                len(effects) == 1 and effects[0][0] == dedup_id and effects[0][1] == "PENDING_RETRY"
            )
            assert effects[0][3] is not None and "mismatch" in effects[0][3]
            assert _trio(database) == before


def test_refused_lookup_fails_without_sending_and_stays_terminal(tmp_path: Path) -> None:
    database, _report = _placed(tmp_path)
    _row_id, dedup_id, _payload, document = _intent(database)
    before = _trio(database)

    with _stub_receiver() as (base_url, control):
        connector = _connector(base_url)
        control.get_status = 401
        control.get_body = b'{"error": "unauthorized"}'
        control.post_body = _receipt_body(document)

        observation = connector.classify_remote(_message(database))
        assert observation.state == "REFUSED" and observation.receipt is None
        control.requests.clear()

        refused = _only(reconcile_committed_purchases(database, connector))
        assert refused.status == "FAILED" and refused.recorded
        assert refused.detail != "lab-receipt-stub"
        assert "refused" in str(refused.detail)
        # A refusal is classified and terminal, distinct from delivered:
        # nothing was sent, and no later reconcile pass sends either.
        assert control.requests == ["GET"]
        assert _outbox_status(database) == "FAILED"
        effects = _effect_rows(database)
        assert len(effects) == 1 and effects[0][1] == "FAILED" and effects[0][0] == dedup_id
        assert _trio(database) == before

        control.requests.clear()
        assert reconcile_committed_purchases(database, connector) == ()
        assert control.requests == []


def test_reobserved_remote_order_records_its_receipt_without_a_second_order(
    tmp_path: Path,
) -> None:
    database, report = _placed(tmp_path)
    _row_id, dedup_id, _payload, document = _intent(database)
    before = _trio(database)

    receiver = _fresh_receiver(tmp_path, allow_drop_ack=True)
    remote_database = receiver.database
    token = receiver.token
    try:
        with pytest.raises((http.client.HTTPException, ConnectionError)):
            _send_committed_document_with_dropped_ack(receiver.port, token, dedup_id, document)
    finally:
        receiver.stop()

    # The receiver committed one order and its receipt; locally nothing
    # has been recorded against the intent.
    observed = _read_store(remote_database, dedup_id)
    assert len(observed) == 1
    first = observed[0]
    assert _effect_rows(database) == []
    assert _outbox_status(database) == "PENDING"

    # While the receiver cannot be asked, reconcile holds the intent as
    # unknown: not delivered, not resent, intent kept beside its row.
    down = PurchasingConnector("http://127.0.0.1:1", token, timeout=2.0)
    held = _only(reconcile_committed_purchases(database, down))
    assert held.status == "PENDING_RETRY" and held.recorded
    assert "unknown" in str(held.detail)
    assert _trio(database) == before
    assert len(_read_store(remote_database, dedup_id)) == 1

    restarted = _start(tmp_path / "receiver-back", remote_database, token)
    try:
        connector = PurchasingConnector(f"http://127.0.0.1:{restarted.port}", token, timeout=5.0)
        # The same remote order is re-observed under the committed key.
        observation = connector.classify_remote(_message(database))
        assert observation.state == "CONFIRMED"
        assert observation.receipt is not None
        assert observation.receipt.notification_id == first["receipt_id"]
        assert _effect_rows(database)[0][1] == "PENDING_RETRY"  # lookup alone records nothing new

        delivered = _only(reconcile_committed_purchases(database, connector))
        assert delivered.status == "DELIVERED" and delivered.recorded
        assert delivered.replayed is True
        assert delivered.detail == first["receipt_id"]

        # The replay created no second remote order: the independent
        # oracle still sees exactly the first order and receipt, and the
        # local receipt recorded is scoped to that same remote order.
        rows = _read_store(restarted.database, dedup_id)
        assert len(rows) == 1
        assert rows[0]["receipt_id"] == first["receipt_id"]
        assert rows[0]["remote_order_id"] == first["remote_order_id"]
        assert rows[0]["payload_hash"] == _expected_hash(document)
        assert rows[0]["local_order_key"] == report.order_id
        assert rows[0]["request_key"] == report.request_key
        assert _trio(database) == before
        assert _effect_rows(database) == [(dedup_id, "DELIVERED", 2, first["receipt_id"])]
    finally:
        restarted.stop()
