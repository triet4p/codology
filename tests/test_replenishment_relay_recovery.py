"""Relay recovery across a process restart in the two transport-error windows.

Each case commits one real local order trio (order, ledger, outbox intent),
fails the delivery once, then discards every in-process relay object and
runs the next relay pass in a fresh subprocess over the same local store
file. Recovery resends the committed document unchanged under its own
delivery key; no action is dispatched again and no local order, ledger row
or intent is added. The receiver store is read back through an independent
read-only connection as the oracle for what was actually received.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from codology.adapters.sqlite.relay import SQLiteRelayStore, create_relay_schema
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.purchasing_connector import (
    PURCHASING_TOKEN_ENV,
    PURCHASING_URL_ENV,
    PurchasingConnector,
)
from examples.replenishment.runtime import OrderReport, place_composed_order
from tests.test_purchasing_receiver import (
    _fresh_receiver,  # pyright: ignore[reportPrivateUsage]
    _read_store,  # pyright: ignore[reportPrivateUsage]
    _start,  # pyright: ignore[reportPrivateUsage]
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_REQUEST_KEY = "relay-recovery-1"

_RELAY_PROGRAM = (
    "import json, sys\n"
    "from examples.replenishment.purchasing_connector import relay_committed_purchases\n"
    "done = relay_committed_purchases(sys.argv[1])\n"
    "print(json.dumps([{"
    "'dedup_id': d.dedup_id, 'status': d.status, 'replayed': d.replayed, "
    "'recorded': d.recorded, 'detail': d.detail} for d in done]))\n"
)


def _connect_ro(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _placed(directory: Path) -> tuple[Path, OrderReport]:
    database = create_fixture_database(directory / "local.sqlite3")
    report = place_composed_order(database, _REQUEST_KEY)
    create_relay_schema(database)
    return database, report


def _intent(database: Path) -> tuple[str, str, str, dict[str, object]]:
    """The one committed intent: row id, delivery key, exact payload, document."""
    with closing(_connect_ro(database)) as connection:
        rows = connection.execute("SELECT id, dedup_id, payload FROM outbox ORDER BY id").fetchall()
    assert len(rows) == 1
    row = rows[0]
    return (
        str(row["id"]),
        str(row["dedup_id"]),
        str(row["payload"]),
        cast(dict[str, object], json.loads(str(row["payload"]))),
    )


def _trio(database: Path) -> dict[str, list[tuple[object, ...]]]:
    """Local order, ledger and intent rows, excluding relay-owned status.

    Recovery may advance the outbox/effect status, but it must never add a
    local order, a ledger row or a second intent, and the intent payload
    bytes must stay identical.
    """
    with closing(_connect_ro(database)) as connection:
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


def _relay_process(database: Path, base_url: str, token: str) -> list[dict[str, object]]:
    """One relay pass in a fresh process, configured only via the environment.

    The restarted process receives no request key and no order identity: it
    can only re-read the committed intent from the local store and resend it
    under the intent's own delivery key.
    """
    create_relay_schema(database)
    env = {
        **os.environ,
        PURCHASING_URL_ENV: base_url,
        PURCHASING_TOKEN_ENV: token,
    }
    completed = subprocess.run(
        [sys.executable, "-c", _RELAY_PROGRAM, str(database)],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    parsed: object = json.loads(completed.stdout.strip())
    assert isinstance(parsed, list)
    return cast(list[dict[str, object]], parsed)


def _only(passed: list[dict[str, object]]) -> dict[str, object]:
    assert len(passed) == 1
    return passed[0]


def _send_committed_document_with_dropped_ack(
    port: int, token: str, dedup_id: str, document: dict[str, object]
) -> None:
    """POST the committed document verbatim; the receiver drops the reply."""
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


def test_restart_recovers_after_a_transport_failure_before_accept(tmp_path: Path) -> None:
    database, report = _placed(tmp_path)
    _, dedup_id, _, document = _intent(database)
    assert dedup_id != report.request_key
    before = _trio(database)

    receiver = _fresh_receiver(tmp_path)
    remote_database = receiver.database
    down_port = receiver.port
    down_token = receiver.token
    receiver.stop()

    refused = _only(_relay_process(database, f"http://127.0.0.1:{down_port}", down_token))
    assert refused["status"] == "PENDING_RETRY" and refused["recorded"] is True
    assert refused["dedup_id"] == dedup_id
    # Nothing reached the receiver and nothing local was added.
    assert _read_store(remote_database, dedup_id) == []
    assert _trio(database) == before
    assert _effect_rows(database) == [(dedup_id, "PENDING_RETRY", 1, refused["detail"])]

    restarted = _start(tmp_path / "receiver-back", remote_database, down_token)
    try:
        connector = PurchasingConnector(
            f"http://127.0.0.1:{restarted.port}", restarted.token, timeout=5.0
        )
        message = SQLiteRelayStore(database).committed_messages()[0]
        assert message.dedup_id == dedup_id
        # Reconcile first: the receiver never accepted this delivery key.
        assert connector.lookup(message) is None
        assert _trio(database) == before

        delivered = _only(
            _relay_process(database, f"http://127.0.0.1:{restarted.port}", restarted.token)
        )
        assert delivered["status"] == "DELIVERED" and delivered["recorded"] is True
        assert delivered["replayed"] is False
        assert delivered["dedup_id"] == dedup_id

        rows = _read_store(restarted.database, dedup_id)
        assert len(rows) == 1
        remote = rows[0]
        assert remote["delivery_key"] == dedup_id
        assert remote["local_order_key"] == report.order_id
        assert remote["quantity"] == report.quantity
        assert remote["request_key"] == report.request_key
        assert remote["payload_hash"] == _expected_hash(document)
        assert delivered["detail"] == remote["receipt_id"]

        # Recovery resent the same intent: local trio unchanged, one attempt
        # recorded for the restarted pass on top of the failed one.
        assert _trio(database) == before
        assert _effect_rows(database) == [(dedup_id, "DELIVERED", 2, remote["receipt_id"])]

        # DELIVERED is terminal for the restarted relay as well.
        assert _relay_process(database, f"http://127.0.0.1:{restarted.port}", restarted.token) == []
        assert len(_read_store(restarted.database, dedup_id)) == 1
        assert _trio(database) == before
    finally:
        restarted.stop()


def test_restart_recovers_after_accept_when_the_ack_is_lost_before_local_receipt(
    tmp_path: Path,
) -> None:
    database, report = _placed(tmp_path)
    _, dedup_id, _, document = _intent(database)
    assert dedup_id != report.request_key
    before = _trio(database)

    receiver = _fresh_receiver(tmp_path, allow_drop_ack=True)
    remote_database = receiver.database
    token = receiver.token
    try:
        with pytest.raises((http.client.HTTPException, ConnectionError)):
            _send_committed_document_with_dropped_ack(receiver.port, token, dedup_id, document)
    finally:
        receiver.stop()

    # The receiver committed order and receipt; the sender recorded nothing.
    observed = _read_store(remote_database, dedup_id)
    assert len(observed) == 1
    first = observed[0]
    assert first["payload_hash"] == _expected_hash(document)
    assert _effect_rows(database) == []
    assert _trio(database) == before

    restarted = _start(tmp_path / "receiver-restarted", remote_database, token)
    try:
        connector = PurchasingConnector(
            f"http://127.0.0.1:{restarted.port}", restarted.token, timeout=5.0
        )
        message = SQLiteRelayStore(database).committed_messages()[0]
        assert message.dedup_id == dedup_id and message.attempts == 0
        # Reconcile before resending: the durable remote order is found by
        # the committed intent's delivery key, with its first receipt.
        found = connector.lookup(message)
        assert found is not None
        assert found.dedup_id == dedup_id
        assert found.notification_id == first["receipt_id"]
        assert found.replayed is True
        # The lookup alone records no local receipt.
        assert _effect_rows(database) == []
        assert _trio(database) == before

        delivered = _only(
            _relay_process(database, f"http://127.0.0.1:{restarted.port}", restarted.token)
        )
        assert delivered["status"] == "DELIVERED" and delivered["recorded"] is True
        assert delivered["replayed"] is True
        assert delivered["dedup_id"] == dedup_id
        assert delivered["detail"] == first["receipt_id"]

        rows = _read_store(restarted.database, dedup_id)
        assert len(rows) == 1
        assert rows[0]["receipt_id"] == first["receipt_id"]
        assert rows[0]["remote_order_id"] == first["remote_order_id"]
        assert rows[0]["payload_hash"] == first["payload_hash"]
        assert rows[0]["local_order_key"] == report.order_id
        assert rows[0]["request_key"] == report.request_key

        # Exactly one local receipt is recorded by the recovery pass; the
        # dropped send left no attempt behind and the trio never grew.
        assert _trio(database) == before
        assert _effect_rows(database) == [(dedup_id, "DELIVERED", 1, first["receipt_id"])]

        assert _relay_process(database, f"http://127.0.0.1:{restarted.port}", restarted.token) == []
        assert len(_read_store(restarted.database, dedup_id)) == 1
        assert _trio(database) == before
    finally:
        restarted.stop()
