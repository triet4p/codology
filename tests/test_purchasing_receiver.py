"""Purchasing receiver lab observed from outside its process.

Each case launches the receiver as a separate process on loopback with its
own SQLite store, sends submission documents over a real socket, and then
reads the receiver store through an independent read-only connection: the
store, not any HTTP response, is the oracle for what was received. Restart
cases stop and relaunch the process against the same store file.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

_RECEIVER_SCRIPT = (
    Path(__file__).resolve().parent.parent / "examples" / "replenishment" / "purchasing_receiver.py"
)
_TOKEN_ENV = "REPL_LAB_PURCHASING_TOKEN"
_DELIVERY_KEY = "lab-delivery-0001"


@dataclass
class _Receiver:
    process: subprocess.Popen[bytes]
    port: int
    database: Path
    token: str

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=10)


def _start(
    directory: Path,
    database: Path,
    token: str,
    *,
    allow_drop_ack: bool = False,
) -> _Receiver:
    directory.mkdir(parents=True, exist_ok=True)
    ready = directory / "ready.json"
    stderr = (directory / "stderr.log").open("wb")
    command = [
        sys.executable,
        str(_RECEIVER_SCRIPT),
        "--database",
        str(database),
        "--ready-file",
        str(ready),
    ]
    if allow_drop_ack:
        command.append("--allow-drop-ack")
    process = subprocess.Popen(
        command,
        cwd=directory,
        env={**os.environ, _TOKEN_ENV: token},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=stderr,
    )
    stderr.close()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not ready.exists():
        if process.poll() is not None:
            break
        time.sleep(0.01)
    assert ready.exists(), f"receiver did not start; stderr in {directory / 'stderr.log'}"
    port = int(json.loads(ready.read_text(encoding="utf-8"))["port"])
    return _Receiver(process=process, port=port, database=database, token=token)


def _document(
    delivery_key: str = _DELIVERY_KEY,
    *,
    quantity: int = 7,
    local_order_key: str = "lab-local-order-0001",
) -> dict[str, object]:
    return {
        "id": "lab-execution-0001:replenishment.purchase_order_submission",
        "effect": {"identity": "replenishment.purchase_order_submission", "version": "1.0.0"},
        "execution_id": "lab-execution-0001",
        "action": {
            "identity": "replenishment.place_purchase_order_from_proposal",
            "version": "1.0.0",
        },
        "approver": None,
        "dedup_id": delivery_key,
        "payload": {
            "local_order_key": local_order_key,
            "product_id": "product-1",
            "warehouse_id": "warehouse-1",
            "supplier_id": "supplier-1",
            "quantity": quantity,
            "request_key": "lab-request-0001",
        },
    }


def _expected_hash(document: dict[str, object]) -> str:
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _request(
    receiver: _Receiver,
    method: str,
    path: str,
    document: dict[str, object] | None = None,
    *,
    token: str | None = None,
    idempotency_key: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, object]]:
    headers: dict[str, str] = {}
    body: bytes | None = None
    if document is not None:
        body = json.dumps(document).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Idempotency-Key"] = idempotency_key or cast(str, document["dedup_id"])
    presented = receiver.token if token is None else token
    if presented:
        headers["Authorization"] = f"Bearer {presented}"
    if extra_headers:
        headers.update(extra_headers)
    connection = http.client.HTTPConnection("127.0.0.1", receiver.port, timeout=10)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        parsed: dict[str, object] = json.loads(raw) if raw else {}
        return response.status, parsed
    finally:
        connection.close()


def _read_store(database: Path, delivery_key: str = _DELIVERY_KEY) -> list[dict[str, object]]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT delivery_key, remote_order_id, receipt_id, payload_hash, "
            "local_order_key, product_id, warehouse_id, supplier_id, quantity, "
            "request_key, received_at FROM purchase_orders WHERE delivery_key = ?",
            (delivery_key,),
        ).fetchall()
    return [dict(row) for row in rows]


def _fresh_receiver(tmp_path: Path, *, allow_drop_ack: bool = False) -> _Receiver:
    return _start(
        tmp_path / "receiver",
        tmp_path / "receiver.sqlite",
        secrets.token_urlsafe(24),
        allow_drop_ack=allow_drop_ack,
    )


def test_post_stores_order_and_receipt_surviving_restart(tmp_path: Path) -> None:
    receiver = _fresh_receiver(tmp_path)
    document = _document()
    try:
        status, receipt = _request(receiver, "POST", "/v1/purchase-orders", document)
        assert status == 201
        assert receipt["replayed"] is False
        assert receipt["delivery_key"] == _DELIVERY_KEY
        assert receipt["payload_hash"] == _expected_hash(document)
        assert receipt["remote_order_id"]
        assert receipt["receipt_id"]
        rows = _read_store(receiver.database)
        assert len(rows) == 1
        stored = rows[0]
        assert stored["remote_order_id"] == receipt["remote_order_id"]
        assert stored["receipt_id"] == receipt["receipt_id"]
        assert stored["payload_hash"] == _expected_hash(document)
        assert stored["local_order_key"] == "lab-local-order-0001"
        assert stored["product_id"] == "product-1"
        assert stored["warehouse_id"] == "warehouse-1"
        assert stored["supplier_id"] == "supplier-1"
        assert stored["quantity"] == 7
        assert stored["request_key"] == "lab-request-0001"
        assert stored["received_at"]
        by_key_status, by_key = _request(
            receiver, "GET", f"/v1/purchase-orders/by-delivery-key/{_DELIVERY_KEY}"
        )
        assert by_key_status == 200
        assert by_key["receipt_id"] == receipt["receipt_id"]
        by_id_status, by_id = _request(
            receiver, "GET", f"/v1/purchase-orders/{receipt['remote_order_id']}"
        )
        assert by_id_status == 200
        assert by_id["delivery_key"] == _DELIVERY_KEY
    finally:
        receiver.stop()
    restarted = _start(tmp_path / "receiver-restarted", receiver.database, receiver.token)
    try:
        rows = _read_store(restarted.database)
        assert len(rows) == 1
        assert rows[0]["payload_hash"] == _expected_hash(document)
        status, reconciled = _request(
            restarted, "GET", f"/v1/purchase-orders/by-delivery-key/{_DELIVERY_KEY}"
        )
        assert status == 200
        assert reconciled["receipt_id"] == stored["receipt_id"]
        assert reconciled["remote_order_id"] == stored["remote_order_id"]
    finally:
        restarted.stop()


def test_same_key_same_payload_replays_without_a_second_order(tmp_path: Path) -> None:
    receiver = _fresh_receiver(tmp_path)
    try:
        first_status, first = _request(receiver, "POST", "/v1/purchase-orders", _document())
        second_status, second = _request(receiver, "POST", "/v1/purchase-orders", _document())
        assert first_status == 201
        assert second_status == 200
        assert second["replayed"] is True
        assert second["receipt_id"] == first["receipt_id"]
        assert second["remote_order_id"] == first["remote_order_id"]
        assert len(_read_store(receiver.database)) == 1
    finally:
        receiver.stop()


def test_same_key_different_payload_never_borrows_the_old_receipt(tmp_path: Path) -> None:
    receiver = _fresh_receiver(tmp_path)
    try:
        _, first = _request(receiver, "POST", "/v1/purchase-orders", _document())
        status, conflict = _request(receiver, "POST", "/v1/purchase-orders", _document(quantity=9))
        assert status == 409
        assert "receipt_id" not in conflict
        assert "remote_order_id" not in conflict
        assert str(first["receipt_id"]) not in json.dumps(conflict)
        rows = _read_store(receiver.database)
        assert len(rows) == 1
        assert rows[0]["quantity"] == 7
        assert rows[0]["payload_hash"] == _expected_hash(_document())
    finally:
        receiver.stop()


def test_dropped_ack_after_commit_resends_to_one_replayed_order(tmp_path: Path) -> None:
    receiver = _fresh_receiver(tmp_path, allow_drop_ack=True)
    try:
        with pytest.raises((http.client.HTTPException, ConnectionError)):
            _request(
                receiver,
                "POST",
                "/v1/purchase-orders",
                _document(),
                extra_headers={"X-Lab-Drop-Ack": "1"},
            )
        rows = _read_store(receiver.database)
        assert len(rows) == 1
        status, replayed = _request(receiver, "POST", "/v1/purchase-orders", _document())
        assert status == 200
        assert replayed["replayed"] is True
        assert replayed["receipt_id"] == rows[0]["receipt_id"]
        assert replayed["remote_order_id"] == rows[0]["remote_order_id"]
        assert len(_read_store(receiver.database)) == 1
        reconcile_status, reconciled = _request(
            receiver, "GET", f"/v1/purchase-orders/by-delivery-key/{_DELIVERY_KEY}"
        )
        assert reconcile_status == 200
        assert reconciled["receipt_id"] == rows[0]["receipt_id"]
    finally:
        receiver.stop()


def test_receiver_rejects_without_storing(tmp_path: Path) -> None:
    receiver = _fresh_receiver(tmp_path)
    try:
        status, _ = _request(
            receiver, "POST", "/v1/purchase-orders", _document(), token="not-the-lab-token"
        )
        assert status == 401
        status, _ = _request(receiver, "POST", "/v1/purchase-orders", _document(), token="")
        assert status == 401
        status, _ = _request(
            receiver,
            "POST",
            "/v1/purchase-orders",
            _document(),
            idempotency_key="some-other-key",
        )
        assert status == 400
        status, _ = _request(receiver, "POST", "/v1/purchase-orders", _document(quantity=0))
        assert status == 422
        status, _ = _request(receiver, "GET", "/v1/purchase-orders/by-delivery-key/never-delivered")
        assert status == 404
        assert _read_store(receiver.database) == []
    finally:
        receiver.stop()


def test_receiver_answers_http_1_1(tmp_path: Path) -> None:
    receiver = _fresh_receiver(tmp_path)
    try:
        connection = http.client.HTTPConnection("127.0.0.1", receiver.port, timeout=10)
        try:
            connection.request(
                "GET",
                f"/v1/purchase-orders/by-delivery-key/{_DELIVERY_KEY}",
                headers={"Authorization": f"Bearer {receiver.token}"},
            )
            response = connection.getresponse()
            response.read()
            assert response.status == 404
            assert response.version == 11
        finally:
            connection.close()
    finally:
        receiver.stop()


def test_receiver_rejects_ipv6_loopback_host_with_a_clear_error(tmp_path: Path) -> None:
    ready = tmp_path / "ready.json"
    completed = subprocess.run(  # noqa: S603 - fixed interpreter and script arguments
        [
            sys.executable,
            str(_RECEIVER_SCRIPT),
            "--database",
            str(tmp_path / "receiver.sqlite"),
            "--host",
            "::1",
            "--ready-file",
            str(ready),
        ],
        cwd=tmp_path,
        env={**os.environ, _TOKEN_ENV: secrets.token_urlsafe(24)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 2
    assert "--host must be 127.0.0.1 or localhost" in completed.stderr
    assert not ready.exists()
