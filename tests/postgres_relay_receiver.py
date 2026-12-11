"""Process-local loopback receiver with a durable, independent SQLite store."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def serve(database: Path, ready: Path, events: Path, release: Path, mode: str) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as connection:
        connection.executescript(
            "CREATE TABLE receipts (dedup_id TEXT PRIMARY KEY, intent TEXT NOT NULL, "
            "notification_id TEXT NOT NULL);"
            "CREATE TABLE effects (effect_id INTEGER PRIMARY KEY, dedup_id TEXT NOT NULL, "
            "intent TEXT NOT NULL);"
        )
        connection.commit()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path.startswith("/receipt?"):
                from urllib.parse import parse_qs, urlparse

                query = parse_qs(urlparse(self.path).query)
                dedup_id = query.get("dedup_id", [""])[0]
                expected = query.get("intent", [""])[0]
                if mode == "unresolved":
                    self._reply(200, {"decision": "UNRESOLVED"})
                    return
                try:
                    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
                        prior = connection.execute(
                            "SELECT intent FROM receipts WHERE dedup_id = ?", (dedup_id,)
                        ).fetchone()
                except sqlite3.Error:
                    self._reply(503, {"decision": "UNTRUSTED"})
                    return
                if prior is None:
                    self._reply(200, {"decision": "SAFE_TO_RETRY"})
                elif prior[0] == expected:
                    self._reply(200, {"decision": "DELIVERED"})
                else:
                    self._reply(200, {"decision": "UNTRUSTED"})
                return
            if self.path.startswith("/evidence?"):
                from urllib.parse import parse_qs, urlparse

                query = parse_qs(urlparse(self.path).query)
                dedup_id = query.get("dedup_id", [""])[0]
                try:
                    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
                        prior = connection.execute(
                            "SELECT intent, notification_id FROM receipts WHERE dedup_id = ?",
                            (dedup_id,),
                        ).fetchone()
                except sqlite3.Error:
                    self._reply(503, {"error": "receipt store is unreadable"})
                    return
                if prior is None:
                    self._reply(200, {"found": False, "dedup_id": dedup_id})
                    return
                try:
                    document = json.loads(prior[0])["intent"]
                    canonical = json.dumps(
                        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                    )
                except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                    self._reply(503, {"error": "stored receipt intent is unreadable"})
                    return
                self._reply(
                    200,
                    {
                        "found": True,
                        "dedup_id": dedup_id,
                        "notification_id": prior[1],
                        "intent_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                    },
                )
                return
            self.send_error(404)

        def do_POST(self) -> None:
            if self.path != "/receive":
                self.send_error(404)
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                dedup_id = body["dedup_id"]
                intent = json.dumps(body, sort_keys=True, separators=(",", ":"))
                if mode == "permanent_reject":
                    self._reply(422, {"error": "permanent rejection"})
                    return
                if mode == "transient_before_commit":
                    self._reply(503, {"error": "transient before commit"})
                    return
                with sqlite3.connect(database, timeout=5) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    prior = connection.execute(
                        "SELECT intent, notification_id FROM receipts WHERE dedup_id = ?",
                        (dedup_id,),
                    ).fetchone()
                    if prior is not None:
                        if prior[0] != intent:
                            connection.rollback()
                            self._reply(409, {"error": "dedup ID intent mismatch"})
                            return
                        notification_id = str(prior[1])
                        replayed = True
                    else:
                        notification_id = f"notice:{dedup_id}"
                        connection.execute(
                            "INSERT INTO effects (dedup_id, intent) VALUES (?, ?)",
                            (dedup_id, intent),
                        )
                        connection.execute(
                            "INSERT INTO receipts (dedup_id, intent, notification_id) "
                            "VALUES (?, ?, ?)",
                            (dedup_id, intent, notification_id),
                        )
                        connection.commit()
                        replayed = False
                if mode == "commit_then_hold" and not replayed:
                    events.write_text("receiver_committed\n", encoding="utf-8")
                    deadline = time.monotonic() + 40
                    while time.monotonic() < deadline and not release.exists():
                        time.sleep(0.01)
                    if not release.exists():
                        self._reply(504, {"error": "ack barrier timed out"})
                        return
                if mode == "wrong_ack_after_commit" and not replayed:
                    dedup_id = f"wrong:{dedup_id}"
                self._reply(
                    200,
                    {
                        "dedup_id": dedup_id,
                        "notification_id": notification_id,
                        "replayed": replayed,
                    },
                )
            except (KeyError, TypeError, ValueError, json.JSONDecodeError):
                self._reply(400, {"error": "invalid receiver request"})
            except (BrokenPipeError, ConnectionResetError):
                return

        def _reply(self, status: int, value: dict[str, object]) -> None:
            payload = json.dumps(value).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    ready.write_text(json.dumps({"port": server.server_port}) + "\n", encoding="utf-8")
    try:
        server.serve_forever(poll_interval=0.05)
    finally:
        server.server_close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--ready", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument(
        "--mode",
        choices=(
            "normal",
            "transient_before_commit",
            "permanent_reject",
            "commit_then_hold",
            "wrong_ack_after_commit",
            "unresolved",
        ),
        required=True,
    )
    args = parser.parse_args()
    serve(args.database, args.ready, args.events, args.release, args.mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
