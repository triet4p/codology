"""Reference purchasing receiver lab: a separate HTTP process with its own store.

The receiver owns one SQLite file and accepts purchase-order submission
documents over loopback HTTP/1.1. It is never imported by the host process
that sends to it: both sides meet only at the socket and at their separate
stores, so an order can be verified by reading the receiver store directly
while the sender side observes nothing but HTTP responses.

Operator usage:

- Set ``REPL_LAB_PURCHASING_TOKEN`` in the receiver process environment; the
  bearer token for the single lab account. The receiver refuses to start
  without it and never writes it to its store or logs.
- Run ``python -m examples.replenishment.purchasing_receiver --database
  <store path>``. ``--host`` must be loopback; ``--port 0`` picks an
  ephemeral port and ``--ready-file`` publishes the chosen base URL as JSON.

Endpoints: ``POST /v1/purchase-orders`` commits one remote order plus its
receipt in a single receiver transaction, keyed by
``(account_id, delivery_key)`` where the delivery key is the submission
document's ``dedup_id`` and must match the ``Idempotency-Key`` header.
Replaying the same key with the same document returns the stored receipt
with ``replayed: true`` and creates nothing; the same key with a different
document is rejected with 409 and never returns the earlier receipt. ``GET``
routes under ``/v1/purchase-orders/`` reconcile by delivery key or by
remote order id without creating anything.

Lost-ACK injection (lab only): start with ``--allow-drop-ack`` and send a
POST with header ``X-Lab-Drop-Ack: 1``. The receiver commits the order
durably, then closes the connection without any response, reproducing the
window where the sender saw no acknowledgement for a received order. The
header is ignored unless the flag was given at startup.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sqlite3
import sys
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import cast
from urllib.parse import unquote, urlsplit

TOKEN_ENV = "REPL_LAB_PURCHASING_TOKEN"
DROP_ACK_HEADER = "X-Lab-Drop-Ack"
ACCOUNT_ID = "lab"
EFFECT_IDENTITY = "replenishment.purchase_order_submission"
EFFECT_VERSION = "1.0.0"
ACTION_IDENTITY = "replenishment.place_purchase_order_from_proposal"
ACTION_VERSION = "1.0.0"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
MAX_BODY_BYTES = 1_000_000
_TOP_LEVEL_FIELDS = frozenset(
    {"id", "effect", "execution_id", "action", "approver", "dedup_id", "payload"}
)
_PAYLOAD_FIELDS = frozenset(
    {"local_order_key", "product_id", "warehouse_id", "supplier_id", "quantity", "request_key"}
)
_PAYLOAD_TEXT_FIELDS = _PAYLOAD_FIELDS - {"quantity"}


@dataclass(frozen=True)
class ReceiverConfig:
    """Runtime wiring for one receiver process; the token stays in memory only."""

    database: Path
    host: str
    port: int
    ready_file: Path | None
    allow_drop_ack: bool
    token: str


def payload_hash(document: dict[str, object]) -> str:
    """Hash the canonical submission document exactly as stored and returned."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _derived_id(kind: str, delivery_key: str) -> str:
    digest = hashlib.sha256(f"{kind}:{ACCOUNT_ID}:{delivery_key}".encode()).hexdigest()
    return f"lab-{kind}-{digest[:32]}"


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_document(raw: object) -> tuple[dict[str, object] | None, int, str]:
    """Return the document, or a permanent-rejection status and reason."""
    if not isinstance(raw, dict):
        return None, 400, "submission document must be a JSON object"
    document = cast(dict[str, object], raw)
    if set(document) != set(_TOP_LEVEL_FIELDS):
        return None, 400, "submission document fields do not match the lab contract"
    for field in ("id", "execution_id", "dedup_id"):
        if not _is_text(document[field]):
            return None, 400, f"{field} must be a non-empty string"
    approver = document["approver"]
    if approver is not None and not _is_text(approver):
        return None, 400, "approver must be null or a non-empty string"
    for label, identity, version in (
        ("effect", EFFECT_IDENTITY, EFFECT_VERSION),
        ("action", ACTION_IDENTITY, ACTION_VERSION),
    ):
        raw_part = document[label]
        if not isinstance(raw_part, dict):
            return None, 400, f"{label} must hold exactly identity and version"
        part = cast(dict[str, object], raw_part)
        if set(part) != {"identity", "version"}:
            return None, 400, f"{label} must hold exactly identity and version"
        if not _is_text(part["identity"]) or not _is_text(part["version"]):
            return None, 400, f"{label} identity and version must be non-empty strings"
        if part["identity"] != identity or part["version"] != version:
            return None, 422, f"{label} does not match the lab contract"
    raw_payload = document["payload"]
    if not isinstance(raw_payload, dict):
        return None, 400, "payload fields do not match the lab contract"
    payload = cast(dict[str, object], raw_payload)
    if set(payload) != set(_PAYLOAD_FIELDS):
        return None, 400, "payload fields do not match the lab contract"
    for field in sorted(_PAYLOAD_TEXT_FIELDS):
        if not _is_text(payload[field]):
            return None, 400, f"payload.{field} must be a non-empty string"
    quantity = payload["quantity"]
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        return None, 400, "payload.quantity must be an integer"
    if quantity <= 0:
        return None, 422, "payload.quantity must be positive"
    return document, 0, ""


def _initialize_store(database: Path) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database, timeout=5)) as connection, connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS purchase_orders ("
            "account_id TEXT NOT NULL, "
            "delivery_key TEXT NOT NULL, "
            "remote_order_id TEXT NOT NULL UNIQUE, "
            "receipt_id TEXT NOT NULL UNIQUE, "
            "payload_hash TEXT NOT NULL, "
            "document_json TEXT NOT NULL, "
            "local_order_key TEXT NOT NULL, "
            "product_id TEXT NOT NULL, "
            "warehouse_id TEXT NOT NULL, "
            "supplier_id TEXT NOT NULL, "
            "quantity INTEGER NOT NULL, "
            "request_key TEXT NOT NULL, "
            "received_at TEXT NOT NULL, "
            "PRIMARY KEY (account_id, delivery_key))"
        )


def _connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database, timeout=5)
    connection.row_factory = sqlite3.Row
    return connection


def _order_view(row: sqlite3.Row) -> dict[str, object]:
    return {
        "delivery_key": row["delivery_key"],
        "remote_order_id": row["remote_order_id"],
        "receipt_id": row["receipt_id"],
        "replayed": True,
        "payload_hash": row["payload_hash"],
        "local_order_key": row["local_order_key"],
        "product_id": row["product_id"],
        "warehouse_id": row["warehouse_id"],
        "supplier_id": row["supplier_id"],
        "quantity": row["quantity"],
        "request_key": row["request_key"],
        "received_at": row["received_at"],
    }


def serve(config: ReceiverConfig) -> None:
    """Run the receiver until terminated; its store survives restarts."""
    _initialize_store(config.database)
    database = config.database
    token = config.token

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if not self._authorized():
                self._reply(401, {"error": "unauthorized"})
                return
            segments = [unquote(part) for part in urlsplit(self.path).path.split("/") if part]
            row: sqlite3.Row | None = None
            try:
                with closing(_connect(database)) as connection:
                    if len(segments) == 4 and segments[:3] == [
                        "v1",
                        "purchase-orders",
                        "by-delivery-key",
                    ]:
                        row = connection.execute(
                            "SELECT * FROM purchase_orders "
                            "WHERE account_id = ? AND delivery_key = ?",
                            (ACCOUNT_ID, segments[3]),
                        ).fetchone()
                    elif len(segments) == 3 and segments[:2] == ["v1", "purchase-orders"]:
                        row = connection.execute(
                            "SELECT * FROM purchase_orders "
                            "WHERE account_id = ? AND remote_order_id = ?",
                            (ACCOUNT_ID, segments[2]),
                        ).fetchone()
                    else:
                        self._reply(404, {"error": "not found"})
                        return
            except sqlite3.Error:
                self._reply(503, {"error": "receiver store unavailable"})
                return
            if row is None:
                self._reply(404, {"error": "purchase order not found"})
                return
            self._reply(200, _order_view(row))

        def do_POST(self) -> None:
            if not self._authorized():
                self._reply(401, {"error": "unauthorized"})
                return
            if urlsplit(self.path).path != "/v1/purchase-orders":
                self._reply(404, {"error": "not found"})
                return
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                self._reply(400, {"error": "Content-Type must be application/json"})
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._reply(400, {"error": "invalid Content-Length"})
                return
            if length < 0 or length > MAX_BODY_BYTES:
                self._reply(400, {"error": "request body out of range"})
                return
            try:
                raw: object = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._reply(400, {"error": "request body is not valid JSON"})
                return
            document, status, reason = _validate_document(raw)
            if document is None:
                self._reply(status, {"error": reason})
                return
            delivery_key = cast(str, document["dedup_id"])
            if self.headers.get("Idempotency-Key") != delivery_key:
                self._reply(400, {"error": "Idempotency-Key must equal dedup_id"})
                return
            payload = cast(dict[str, object], document["payload"])
            digest = payload_hash(document)
            remote_order_id = _derived_id("po", delivery_key)
            receipt_id = _derived_id("receipt", delivery_key)
            outcome: tuple[int, dict[str, object]] | None = None
            try:
                with closing(_connect(database)) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    prior = connection.execute(
                        "SELECT remote_order_id, receipt_id, payload_hash FROM purchase_orders "
                        "WHERE account_id = ? AND delivery_key = ?",
                        (ACCOUNT_ID, delivery_key),
                    ).fetchone()
                    if prior is not None:
                        connection.rollback()
                        if prior["payload_hash"] != digest:
                            outcome = (
                                409,
                                {"error": "delivery key already received with a different payload"},
                            )
                        else:
                            outcome = (
                                200,
                                {
                                    "delivery_key": delivery_key,
                                    "remote_order_id": prior["remote_order_id"],
                                    "receipt_id": prior["receipt_id"],
                                    "replayed": True,
                                    "payload_hash": digest,
                                },
                            )
                    else:
                        connection.execute(
                            "INSERT INTO purchase_orders (account_id, delivery_key, "
                            "remote_order_id, receipt_id, payload_hash, document_json, "
                            "local_order_key, product_id, warehouse_id, supplier_id, "
                            "quantity, request_key, received_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                ACCOUNT_ID,
                                delivery_key,
                                remote_order_id,
                                receipt_id,
                                digest,
                                json.dumps(
                                    document,
                                    sort_keys=True,
                                    separators=(",", ":"),
                                    ensure_ascii=True,
                                ),
                                payload["local_order_key"],
                                payload["product_id"],
                                payload["warehouse_id"],
                                payload["supplier_id"],
                                payload["quantity"],
                                payload["request_key"],
                                datetime.now(UTC).isoformat(),
                            ),
                        )
                        connection.commit()
                        outcome = (
                            201,
                            {
                                "delivery_key": delivery_key,
                                "remote_order_id": remote_order_id,
                                "receipt_id": receipt_id,
                                "replayed": False,
                                "payload_hash": digest,
                            },
                        )
            except sqlite3.Error:
                self._reply(503, {"error": "receiver store unavailable"})
                return
            assert outcome is not None
            if config.allow_drop_ack and self.headers.get(DROP_ACK_HEADER, "").strip().lower() in {
                "1",
                "once",
                "true",
            }:
                self._drop_connection()
                return
            self._reply(outcome[0], outcome[1])

        def do_PUT(self) -> None:
            self._reply(404, {"error": "not found"})

        def do_DELETE(self) -> None:
            self._reply(404, {"error": "not found"})

        def do_PATCH(self) -> None:
            self._reply(404, {"error": "not found"})

        def _authorized(self) -> bool:
            presented = self.headers.get("Authorization", "")
            return hmac.compare_digest(presented, f"Bearer {token}")

        def _drop_connection(self) -> None:
            self.close_connection = True
            with suppress(OSError):
                self.connection.shutdown(2)
            with suppress(OSError):
                self.connection.close()

        def _reply(self, status: int, value: dict[str, object]) -> None:
            body = json.dumps(value).encode("utf-8")
            self.close_connection = True
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

    bind_host = "127.0.0.1" if config.host == "localhost" else config.host
    server = ThreadingHTTPServer((bind_host, config.port), Handler)
    server.daemon_threads = True
    base_url = f"http://{bind_host}:{server.server_port}"
    if config.ready_file is not None:
        config.ready_file.parent.mkdir(parents=True, exist_ok=True)
        staged_ready = config.ready_file.with_name(config.ready_file.name + ".tmp")
        staged_ready.write_text(
            json.dumps({"port": server.server_port, "base_url": base_url}) + "\n",
            encoding="utf-8",
        )
        staged_ready.replace(config.ready_file)
    print(f"purchasing receiver listening on {base_url}", flush=True)
    try:
        server.serve_forever(poll_interval=0.05)
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reference purchasing receiver lab.")
    parser.add_argument("--database", type=Path, required=True, help="receiver SQLite store path")
    parser.add_argument("--host", default="127.0.0.1", help="loopback bind host")
    parser.add_argument("--port", type=int, default=0, help="bind port; 0 picks an ephemeral port")
    parser.add_argument("--ready-file", type=Path, help="publish port and base URL as JSON here")
    parser.add_argument(
        "--allow-drop-ack",
        action="store_true",
        help="honour the lab-only X-Lab-Drop-Ack header (commit, then drop the ACK)",
    )
    args = parser.parse_args(argv)
    token = os.environ.get(TOKEN_ENV, "")
    if not token.strip():
        parser.error(f"{TOKEN_ENV} must be set to the lab account token")
    if args.host not in LOOPBACK_HOSTS:
        parser.error("--host must be 127.0.0.1 or localhost")
    serve(
        ReceiverConfig(
            database=args.database,
            host=args.host,
            port=args.port,
            ready_file=args.ready_file,
            allow_drop_ack=args.allow_drop_ack,
            token=token,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
