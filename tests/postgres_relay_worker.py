"""Process entry points for the isolated PostgreSQL relay claim lab.

Each invocation is one real OS process with its own relay connections. The
parent test synchronizes through explicit event files, never by sleeping to
order a race. This helper is test infrastructure, not part of the package.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import Literal

import psycopg

from codology.actions.relay import (
    DeliveryStatus,
    OutboxMessage,
    PermanentDelivery,
    Receipt,
    TransientDelivery,
)
from codology.adapters.postgres.relay import Claim, PostgresRelayStore, deliver_claimed

Role = Literal[
    "hold",
    "claim_once",
    "reclaim",
    "stale",
    "send_block",
    "deliver_batch",
    "deliver_http",
]


class WorkerFailure(RuntimeError):
    """The worker did not reach the state its scenario requires."""


def _events(path: Path) -> Callable[..., None]:
    def write(event: str, **fields: object) -> None:
        line = json.dumps({"event": event, **fields}, sort_keys=True) + "\n"
        with path.open("a", encoding="utf-8") as stream:
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())

    return write


def _store() -> PostgresRelayStore:
    return PostgresRelayStore(
        os.environ["CODOLOGY_TEST_POSTGRES_DSN"],
        schema=os.environ["CODOLOGY_RELAY_SCHEMA"],
    )


def _wait_for(path: Path, *, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.01)
    raise WorkerFailure(f"barrier {path.name} did not appear within {timeout:.0f}s")


def _claim_fields(claim: Claim) -> dict[str, object]:
    return {
        "id": claim.id,
        "dedup_id": claim.dedup_id,
        "owner": claim.owner,
        "attempt": claim.attempt,
        "expires_at": claim.expires_at.isoformat(),
        "poison": claim.problem,
    }


class RecordingReceiver:
    """A local receiver that records each notification for the observer."""

    def __init__(self, write: Callable[..., None]) -> None:
        self._write = write
        self._seen: set[str] = set()

    def receive(self, message: OutboxMessage) -> Receipt:
        replayed = message.dedup_id in self._seen
        self._seen.add(message.dedup_id)
        self._write(
            "received",
            id=message.id,
            dedup_id=message.dedup_id,
            replayed=replayed,
        )
        return Receipt(message.dedup_id, f"notice:{message.dedup_id}", replayed)


class HttpReceiver:
    """Send one relay intent to the independent durable receiver process."""

    def __init__(self, host: str, port: int) -> None:
        self._host = host
        self._port = port

    def receive(self, message: OutboxMessage) -> Receipt:
        import http.client

        connection = http.client.HTTPConnection(self._host, self._port, timeout=15)
        try:
            body = json.dumps(
                {
                    "dedup_id": message.dedup_id,
                    "intent": dict(message.document),
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            connection.request(
                "POST",
                "/receive",
                body=body,
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            payload = json.loads(response.read())
            if response.status == 503:
                raise TransientDelivery(str(payload.get("error", "receiver unavailable")))
            if response.status in (409, 422):
                raise PermanentDelivery(str(payload.get("error", "receiver rejected intent")))
            if response.status != 200:
                raise TransientDelivery(f"receiver returned HTTP {response.status}")
            return Receipt(
                str(payload["dedup_id"]),
                str(payload["notification_id"]),
                bool(payload["replayed"]),
            )
        finally:
            connection.close()


class BlockingReceiver:
    """Signals the parent before returning, so the parent can inspect sessions."""

    def __init__(
        self,
        write: Callable[..., None],
        *,
        release: Path,
        timeout: float,
    ) -> None:
        self._write = write
        self._release = release
        self._timeout = timeout

    def receive(self, message: OutboxMessage) -> Receipt:
        self._write("send_started", id=message.id, dedup_id=message.dedup_id)
        _wait_for(self._release, timeout=self._timeout)
        self._write("send_released", dedup_id=message.dedup_id)
        return Receipt(message.dedup_id, f"notice:{message.dedup_id}", False)


def _run_deliver_http(
    write: Callable[..., None], store: PostgresRelayStore, args: list[str]
) -> None:
    owner, port, limit = args[0], int(args[1]), int(args[2])
    if len(args) > 3:
        barrier = Path(args[3])
        write("ready_to_send")
        _wait_for(barrier, timeout=30.0)

    action_handler_calls = 0

    def count_invocations(frame: FrameType, event: str, arg: object) -> None:
        nonlocal action_handler_calls
        if (
            event == "call"
            and frame.f_globals.get("__name__") == "codology.actions.engine"
            and frame.f_code.co_name == "invoke"
        ):
            action_handler_calls += 1

    sys.setprofile(count_invocations)
    try:
        deliveries = deliver_claimed(
            store,
            HttpReceiver("127.0.0.1", port),
            owner=owner,
            limit=limit,
            lease_seconds=60.0,
        )
    finally:
        sys.setprofile(None)
    write(
        "delivered",
        deliveries=[
            {
                "id": item.id,
                "dedup_id": item.dedup_id,
                "status": item.status,
                "recorded": item.recorded,
                "replayed": item.replayed,
                "detail": item.detail,
            }
            for item in deliveries
        ],
        action_handler_calls=action_handler_calls,
    )


def _environment(write: Callable[..., None]) -> None:
    import codology

    with psycopg.connect(os.environ["CODOLOGY_TEST_POSTGRES_DSN"]) as connection:
        row = connection.execute("SELECT version()").fetchone()
    write(
        "environment",
        origin=str(Path(codology.__file__).resolve()),
        psycopg=psycopg.__version__,
        python=sys.version.split()[0],
        server=None if row is None else str(row[0]),
    )


def _run_hold(write: Callable[..., None], store: PostgresRelayStore, args: list[str]) -> None:
    owner, lease, release, timeout = args[0], float(args[1]), Path(args[2]), float(args[3])
    claims = store.claim(owner, limit=1, lease_seconds=lease)
    if len(claims) != 1:
        raise WorkerFailure(f"the holder expected exactly one claim, saw {len(claims)}")
    write("claimed", claim=_claim_fields(claims[0]))
    write("ready")
    _wait_for(release, timeout=timeout)
    recorded = store.record_attempt(claims[0], "DELIVERED", "holder released")
    write("recorded", recorded=recorded)


def _run_claim_once(write: Callable[..., None], store: PostgresRelayStore, args: list[str]) -> None:
    owner, barrier, limit = args[0], Path(args[1]), int(args[2])
    write("ready")
    _wait_for(barrier, timeout=30.0)
    claims = store.claim(owner, limit=limit, lease_seconds=30.0)
    write("claimed", claims=[_claim_fields(claim) for claim in claims])


def _run_reclaim(write: Callable[..., None], store: PostgresRelayStore, args: list[str]) -> None:
    owner, lease, timeout = args[0], float(args[1]), float(args[2])
    deadline = time.monotonic() + timeout
    claims: tuple[Claim, ...] = ()
    while time.monotonic() < deadline:
        claims = store.claim(owner, limit=1, lease_seconds=lease)
        if claims:
            break
        time.sleep(0.02)
    if len(claims) != 1:
        raise WorkerFailure("the rescuer could not reclaim the expired lease")
    claim = claims[0]
    write("claimed", claim=_claim_fields(claim))
    receiver = RecordingReceiver(write)
    status: DeliveryStatus = "FAILED"
    detail = claim.problem
    if claim.message is not None:
        receipt = receiver.receive(claim.message)
        status = "DELIVERED"
        detail = receipt.notification_id
    recorded = store.record_attempt(claim, status, detail)
    write("recorded", recorded=recorded, status=status)


def _run_stale(write: Callable[..., None], store: PostgresRelayStore, args: list[str]) -> None:
    source = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    claim = Claim(
        str(source["id"]),
        str(source["dedup_id"]),
        str(source["owner"]),
        int(source["attempt"]),
        datetime.fromisoformat(str(source["expires_at"])),
        problem="stale claim reference",
    )
    recorded = store.record_attempt(claim, "PENDING_RETRY", "stale worker overwrite")
    write("recorded", recorded=recorded)


def _run_send_block(write: Callable[..., None], store: PostgresRelayStore, args: list[str]) -> None:
    owner, release, timeout = args[0], Path(args[1]), float(args[2])
    receiver = BlockingReceiver(write, release=release, timeout=timeout)
    deliveries = deliver_claimed(store, receiver, owner=owner, limit=1, lease_seconds=60.0)
    write(
        "delivered",
        deliveries=[
            {
                "id": item.id,
                "dedup_id": item.dedup_id,
                "status": item.status,
                "recorded": item.recorded,
            }
            for item in deliveries
        ],
    )


def _run_deliver_batch(
    write: Callable[..., None], store: PostgresRelayStore, args: list[str]
) -> None:
    owner, limit = args[0], int(args[1])
    receiver = RecordingReceiver(write)
    deliveries = deliver_claimed(store, receiver, owner=owner, limit=limit, lease_seconds=60.0)
    write(
        "delivered",
        deliveries=[
            {
                "id": item.id,
                "dedup_id": item.dedup_id,
                "status": item.status,
                "recorded": item.recorded,
                "detail": item.detail,
            }
            for item in deliveries
        ],
    )


_RUNNERS = {
    "hold": _run_hold,
    "claim_once": _run_claim_once,
    "reclaim": _run_reclaim,
    "stale": _run_stale,
    "send_block": _run_send_block,
    "deliver_batch": _run_deliver_batch,
    "deliver_http": _run_deliver_http,
}


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("usage: postgres_relay_worker <role> <events> [args...]", file=sys.stderr)
        return 2
    role, events_path, *args = argv
    runner = _RUNNERS.get(role)
    if runner is None:
        print(f"unknown worker role {role!r}", file=sys.stderr)
        return 2
    events = Path(events_path)
    events.parent.mkdir(parents=True, exist_ok=True)
    write = _events(events)
    try:
        _environment(write)
        runner(write, _store(), args)
    except Exception as exc:
        write("failed", error=f"{type(exc).__name__}: {exc}")
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
