"""Authorized terminal-effect redrive against PostgreSQL and a real receiver."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any, LiteralString, cast
from urllib.parse import urlencode
from urllib.request import urlopen

import psycopg
import pytest

import codology
from codology.actions.ledger import serialize
from codology.actions.outbox import EffectEnvelope, EffectIntent
from codology.actions.relay import OutboxMessage, PermanentDelivery, Receipt, TransientDelivery
from codology.adapters.postgres.redrive import (
    PostgresRedrive,
    ReceiptDecision,
    RedriveDenied,
    create_redrive_schema,
)
from codology.adapters.postgres.relay import (
    PostgresRelayStore,
    create_relay_schema,
    deliver_claimed,
)
from codology.model.snapshot import DefinitionKey

DSN_ENV = "CODOLOGY_TEST_POSTGRES_DSN"
OBSERVER_DSN_ENV = "CODOLOGY_TEST_POSTGRES_OBSERVER_DSN"
OBSERVER_ROLE_ENV = "CODOLOGY_TEST_POSTGRES_OBSERVER_ROLE"
WORK_ENV = "CODOLOGY_RELAY_WORK_DIR"
_RECEIVER = Path(__file__).with_name("postgres_relay_receiver.py")


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} must name an isolated PostgreSQL endpoint")
    return value


def _execute(
    connection: psycopg.Connection[Any], statement: str, params: Sequence[object] = ()
) -> psycopg.Cursor[Any]:
    if params:
        return connection.execute(cast(LiteralString, statement), params)
    return connection.execute(cast(LiteralString, statement))


class GrantSource:
    def authorize(self, actor: str, tenant: str, permission: str) -> bool:
        return permission == "effect.redrive" and (actor, tenant) == ("ops-a", "tenant-a")


class HttpReceiptVerifier:
    def __init__(self, port: int) -> None:
        self._port = port

    def verify(self, dedup_id: str, document: Mapping[str, object]) -> ReceiptDecision:
        intent = json.dumps(
            {"dedup_id": dedup_id, "intent": dict(document)}, sort_keys=True, separators=(",", ":")
        )
        query = urlencode({"dedup_id": dedup_id, "intent": intent})
        with urlopen(f"http://127.0.0.1:{self._port}/receipt?{query}", timeout=5) as response:
            return cast(ReceiptDecision, str(json.loads(response.read())["decision"]))


class BarrierReceiptVerifier:
    def __init__(self, delegate: HttpReceiptVerifier) -> None:
        self._delegate = delegate
        self._barrier = Barrier(2)

    def verify(self, dedup_id: str, document: Mapping[str, object]) -> ReceiptDecision:
        self._barrier.wait(timeout=10)
        return self._delegate.verify(dedup_id, document)


class BarrierAuthorizer:
    def __init__(self) -> None:
        self._barrier = Barrier(2)

    def authorize(self, actor: str, tenant: str, permission: str) -> bool:
        self._barrier.wait(timeout=10)
        return GrantSource().authorize(actor, tenant, permission)


class HttpReceiver:
    def __init__(self, port: int) -> None:
        self._port = port

    def receive(self, message: OutboxMessage) -> Receipt:
        from http.client import HTTPConnection

        connection = HTTPConnection("127.0.0.1", self._port, timeout=5)
        body = json.dumps(
            {"dedup_id": message.dedup_id, "intent": dict(message.document)},
            sort_keys=True,
            separators=(",", ":"),
        )
        try:
            connection.request("POST", "/receive", body, {"Content-Type": "application/json"})
            response = connection.getresponse()
            value = json.loads(response.read())
            if response.status == 503:
                raise TransientDelivery(str(value.get("error", "receiver unavailable")))
            if response.status == 422:
                raise PermanentDelivery(str(value.get("error", "receiver rejected intent")))
            if response.status != 200:
                raise TransientDelivery(f"receiver returned HTTP {response.status}")
            return Receipt(
                str(value["dedup_id"]), str(value["notification_id"]), bool(value["replayed"])
            )
        finally:
            connection.close()


@pytest.fixture
def redrive_rig() -> Iterator[tuple[str, str, str, Path]]:
    dsn = _required(DSN_ENV)
    observer_dsn = _required(OBSERVER_DSN_ENV)
    observer_role = _required(OBSERVER_ROLE_ENV)
    schema = "redrive_" + secrets.token_hex(4)
    work = Path(_required(WORK_ENV)) / ("redrive_" + secrets.token_hex(4))
    work.mkdir(parents=True)
    with psycopg.connect(dsn) as connection:
        _execute(connection, f'CREATE SCHEMA "{schema}"')
        _execute(
            connection,
            f'CREATE TABLE "{schema}".outbox ('
            "id TEXT PRIMARY KEY, tenant TEXT NOT NULL, dedup_id TEXT NOT NULL UNIQUE, "
            "payload TEXT NOT NULL, status TEXT NOT NULL)",
        )
        _execute(
            connection,
            f'CREATE TABLE "{schema}".request_ledger ('
            "request_key TEXT PRIMARY KEY, tenant TEXT NOT NULL, "
            "execution_id TEXT NOT NULL UNIQUE, "
            "action_version TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL)",
        )
        _execute(
            connection,
            f'CREATE TABLE "{schema}".business_state (tenant TEXT, '
            "object_key TEXT, revision INTEGER, value TEXT)",
        )
        _execute(
            connection,
            f'CREATE TABLE "{schema}".approval_state (tenant TEXT, '
            "execution_id TEXT, status TEXT, actor TEXT)",
        )
        _execute(connection, f'GRANT USAGE ON SCHEMA "{schema}" TO "{observer_role}"')
        _execute(
            connection, f'GRANT SELECT ON ALL TABLES IN SCHEMA "{schema}" TO "{observer_role}"'
        )
        connection.commit()
    create_relay_schema(dsn, schema=schema)
    create_redrive_schema(dsn, schema=schema)

    with psycopg.connect(dsn) as connection:
        _execute(
            connection, f'GRANT SELECT ON ALL TABLES IN SCHEMA "{schema}" TO "{observer_role}"'
        )
        connection.commit()
    yield dsn, observer_dsn, schema, work
    with psycopg.connect(dsn) as connection:
        _execute(connection, f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        connection.commit()


def _document(execution_id: str, dedup_id: str, outbox_id: str) -> dict[str, object]:
    envelope = EffectEnvelope(
        EffectIntent(
            DefinitionKey("notification.local", "1"),
            {"message": f"notice {execution_id}"},
            dedup_id,
        ),
        execution_id,
        DefinitionKey("purchase_order.approve", "1"),
        None,
    )
    document = envelope.document()
    document["id"] = outbox_id
    return document


def _seed(
    dsn: str, schema: str, suffix: str, tenant: str = "tenant-a"
) -> tuple[str, str, dict[str, object]]:
    execution_id = f"execution-{suffix}"
    outbox_id = f"outbox-{suffix}"
    dedup_id = f"dedup-{suffix}"
    document = _document(execution_id, dedup_id, outbox_id)
    with psycopg.connect(dsn) as connection:
        _execute(
            connection,
            f'INSERT INTO "{schema}".request_ledger '
            "(request_key, tenant, execution_id, action_version, status, payload) "
            "VALUES (%s, %s, %s, %s, 'COMMITTED', '{}')",
            (f"request-{suffix}", tenant, execution_id, "purchase_order.approve@1"),
        )
        _execute(
            connection,
            f'INSERT INTO "{schema}".outbox (id, tenant, dedup_id, payload, status) '
            "VALUES (%s, %s, %s, %s, 'FAILED')",
            (outbox_id, tenant, dedup_id, serialize(document)),
        )
        _execute(
            connection,
            f'INSERT INTO "{schema}".relay_attempt (dedup_id, id, status, attempts, detail) '
            "VALUES (%s, %s, 'FAILED', 1, 'permanent rejection')",
            (dedup_id, outbox_id),
        )
        _execute(
            connection,
            f'INSERT INTO "{schema}".business_state VALUES (%s, %s, 4, %s)',
            (tenant, "po-1", "approved"),
        )
        _execute(
            connection,
            f'INSERT INTO "{schema}".approval_state VALUES (%s, %s, %s, %s)',
            (tenant, execution_id, "APPROVED", "manager"),
        )
        connection.commit()
    return outbox_id, dedup_id, document


def _start_receiver(work: Path, mode: str) -> tuple[subprocess.Popen[bytes], int, Path]:
    database = work / f"receiver-{mode}.sqlite"
    ready = work / f"receiver-{mode}.ready"
    events = work / f"receiver-{mode}.events"
    release = work / f"receiver-{mode}.release"
    process = subprocess.Popen(
        [
            sys.executable,
            str(_RECEIVER),
            "--database",
            str(database),
            "--ready",
            str(ready),
            "--events",
            str(events),
            "--release",
            str(release),
            "--mode",
            mode,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and process.poll() is None and not ready.exists():
        time.sleep(0.02)
    if not ready.exists():
        process.kill()
        process.wait(timeout=5)
        raise AssertionError("receiver process did not become ready")
    return process, int(json.loads(ready.read_text(encoding="utf-8"))["port"]), database


def _stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    process.wait(timeout=10)
    if process.stderr is not None:
        process.stderr.close()


def _observer(
    observer_dsn: str, statement: str, params: Sequence[object] = ()
) -> list[tuple[object, ...]]:
    with psycopg.connect(observer_dsn) as connection:
        return [tuple(row) for row in _execute(connection, statement, params).fetchall()]


def _snapshot(observer_dsn: str, schema: str, tenant: str, execution_id: str) -> tuple[object, ...]:
    business = _observer(
        observer_dsn, f'SELECT * FROM "{schema}".business_state WHERE tenant = %s', (tenant,)
    )
    approval = _observer(
        observer_dsn,
        f'SELECT * FROM "{schema}".approval_state WHERE execution_id = %s',
        (execution_id,),
    )
    ledger = _observer(
        observer_dsn,
        f'SELECT tenant, execution_id, status, payload FROM "{schema}".request_ledger '
        "WHERE execution_id = %s",
        (execution_id,),
    )
    return tuple(business), tuple(approval), tuple(ledger)


def _all_snapshot(observer_dsn: str, schema: str) -> tuple[object, ...]:
    queries = (
        ("business_state", "tenant, object_key, revision"),
        ("approval_state", "tenant, execution_id"),
        ("request_ledger", "request_key"),
        ("outbox", "id"),
        ("relay_claim", "dedup_id"),
        ("relay_attempt", "dedup_id"),
        ("relay_redrive_audit", "audit_id"),
    )
    return tuple(
        tuple(_observer(observer_dsn, f'SELECT * FROM "{schema}".{table} ORDER BY {order}'))
        for table, order in queries
    )


def test_redrive_authorizes_exact_effect_without_repeating_business_work(
    redrive_rig: tuple[str, str, str, Path],
) -> None:
    dsn, observer_dsn, schema, work = redrive_rig
    normal_proc, normal_port, normal_db = _start_receiver(work, "normal")
    reject_proc, reject_port, _ = _start_receiver(work, "permanent_reject")
    unresolved_proc, unresolved_port, _ = _start_receiver(work, "unresolved")
    handler_calls = 0

    def count_invocations(frame: Any, event: str, arg: object) -> None:
        nonlocal handler_calls
        if (
            event == "call"
            and frame.f_globals.get("__name__") == "codology.actions.engine"
            and frame.f_code.co_name == "invoke"
        ):
            handler_calls += 1

    sys.setprofile(count_invocations)
    try:
        outbox_id, dedup_id, document = _seed(dsn, schema, "retry")
        failed_id, failed_dedup, failed_document = _seed(dsn, schema, "fail-again")
        _, held_dedup, _ = _seed(dsn, schema, "held")
        _, untrusted_dedup, untrusted_document = _seed(dsn, schema, "untrusted")
        _, delivered_dedup, delivered_document = _seed(dsn, schema, "delivered")
        _, tenant_b_dedup, _ = _seed(dsn, schema, "tenant-b", "tenant-b")

        # Receiver-side durable state distinguishes a trusted no-receipt retry,
        # a delivered effect and a same-ID/different-intent receipt.
        HttpReceiver(normal_port).receive(
            OutboxMessage(
                "outbox-delivered", delivered_dedup, delivered_document, "PENDING_RETRY", 1
            )
        )
        alternate = dict(untrusted_document)
        alternate["payload"] = {"message": "different committed bytes"}
        HttpReceiver(normal_port).receive(
            OutboxMessage("outbox-untrusted", untrusted_dedup, alternate, "PENDING_RETRY", 1)
        )

        with psycopg.connect(dsn) as connection:
            _execute(
                connection,
                f'INSERT INTO "{schema}".relay_claim (dedup_id, id, owner, attempt, expires_at) '
                "VALUES (%s, %s, 'worker', 1, now() + interval '1 minute')",
                (held_dedup, "outbox-held"),
            )
            connection.commit()

        before = _snapshot(observer_dsn, schema, "tenant-a", "execution-retry")
        verifier = HttpReceiptVerifier(normal_port)
        operations = PostgresRedrive(
            dsn, schema=schema, authorizer=GrantSource(), receipt_verifier=verifier
        )
        preview = operations.preview("ops-a", "tenant-a", dedup_id)
        assert (preview.outbox_id, preview.dedup_id, dict(preview.payload), preview.attempts) == (
            outbox_id,
            dedup_id,
            document["payload"],
            1,
        )
        assert _snapshot(observer_dsn, schema, "tenant-a", "execution-retry") == before

        refusal_cases = (
            (lambda: operations.preview("viewer", "tenant-a", dedup_id), "role"),
            (lambda: operations.preview("ops-a", "tenant-b", dedup_id), "tenant"),
            (lambda: operations.preview("ops-a", "tenant-a", untrusted_dedup), "untrusted receipt"),
            (lambda: operations.preview("ops-a", "tenant-a", delivered_dedup), "delivered"),
            (lambda: operations.preview("ops-a", "tenant-a", held_dedup), "worker-held"),
            (lambda: operations.preview("ops-a", "tenant-a", tenant_b_dedup), "cross-tenant row"),
            (
                lambda: PostgresRedrive(
                    dsn,
                    schema=schema,
                    authorizer=GrantSource(),
                    receipt_verifier=HttpReceiptVerifier(unresolved_port),
                ).preview("ops-a", "tenant-a", dedup_id),
                "unresolved receipt",
            ),
        )
        for _invoke, _case in refusal_cases:
            snapshot = _all_snapshot(observer_dsn, schema)
            with pytest.raises(RedriveDenied):
                _invoke()
            assert _all_snapshot(observer_dsn, schema) == snapshot
            assert handler_calls == 0

        receipt = operations.authorize(
            "ops-a",
            "tenant-a",
            dedup_id,
            reason="verified receiver has no receipt",
            request_id="request-redrive-retry",
        )
        assert receipt.actor == "ops-a" and receipt.reason == "verified receiver has no receipt"
        with pytest.raises(RedriveDenied):
            operations.authorize(
                "ops-a", "tenant-a", dedup_id, reason="repeat", request_id="request-redrive-retry-2"
            )
        durable = _observer(
            observer_dsn,
            f"SELECT actor, tenant, reason, outbox_id, dedup_id, attempts "
            f'FROM "{schema}".relay_redrive_audit',
        )
        assert durable == [
            ("ops-a", "tenant-a", "verified receiver has no receipt", outbox_id, dedup_id, 1)
        ]
        unchanged = _observer(
            observer_dsn,
            f'SELECT id, dedup_id, payload, status FROM "{schema}".outbox WHERE dedup_id = %s',
            (dedup_id,),
        )
        assert unchanged == [(outbox_id, dedup_id, serialize(document), "PENDING_RETRY")]
        assert _snapshot(observer_dsn, schema, "tenant-a", "execution-retry") == before

        # Two independent sender processes pass a barrier before claiming. Only
        # one may send, and neither process invokes business code.
        barrier = work / "send-release"
        worker_script = Path(__file__).with_name("postgres_relay_worker.py")
        workers: list[tuple[subprocess.Popen[bytes], Path, Path]] = []
        for index in range(2):
            events = work / f"redrive-sender-{index}.jsonl"
            error = work / f"redrive-sender-{index}.err"
            env = dict(os.environ)
            env["CODOLOGY_RELAY_SCHEMA"] = schema
            process = subprocess.Popen(
                [
                    sys.executable,
                    str(worker_script),
                    "deliver_http",
                    str(events),
                    f"redrive-sender-{index}",
                    str(normal_port),
                    "1",
                    str(barrier),
                ],
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=error.open("wb"),
            )
            workers.append((process, events, error))
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if all(
                events.exists() and "ready_to_send" in events.read_text(encoding="utf-8")
                for _, events, _ in workers
            ):
                break
            if any(process.poll() is not None for process, _, _ in workers):
                raise AssertionError("a concurrent sender exited before the barrier")
            time.sleep(0.02)
        else:
            raise AssertionError("concurrent senders did not reach the barrier")
        barrier.touch()
        sender_events: list[dict[str, object]] = []
        for process, events, error in workers:
            code = process.wait(timeout=60)
            error_text = error.read_text(encoding="utf-8", errors="replace")[-1200:]
            if code != 0:
                raise AssertionError(f"concurrent sender failed: {error_text}")
            error.unlink(missing_ok=True)
            sender_events.extend(
                cast(dict[str, object], json.loads(line))
                for line in events.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        observed_sends = [
            delivery
            for event in sender_events
            for delivery in cast(list[dict[str, object]], event.get("deliveries", []))
        ]
        assert len(observed_sends) == 1
        assert observed_sends[0]["dedup_id"] == dedup_id
        assert observed_sends[0]["status"] == "DELIVERED"
        assert (
            sum(int(cast(int, event.get("action_handler_calls", 0))) for event in sender_events)
            == 0
        )
        assert _snapshot(observer_dsn, schema, "tenant-a", "execution-retry") == before
        attempts = _observer(
            observer_dsn,
            f'SELECT attempts, status FROM "{schema}".relay_attempt WHERE dedup_id = %s',
            (dedup_id,),
        )
        assert attempts == [(2, "DELIVERED")]
        assert HttpReceiptVerifier(normal_port).verify(dedup_id, document) == "DELIVERED"
        import sqlite3

        with sqlite3.connect(f"file:{normal_db}?mode=ro", uri=True) as receiver_observer:
            assert receiver_observer.execute(
                "SELECT count(*) FROM effects WHERE dedup_id = ?", (dedup_id,)
            ).fetchone() == (1,)

        # A later external permanent failure remains an effect failure only.
        fail_receipt = operations.authorize(
            "ops-a",
            "tenant-a",
            failed_dedup,
            reason="receiver confirms no effect receipt",
            request_id="request-redrive-fail",
        )
        assert fail_receipt.dedup_id == failed_dedup
        failed_before = _snapshot(observer_dsn, schema, "tenant-a", "execution-fail-again")
        second = deliver_claimed(
            PostgresRelayStore(dsn, schema=schema),
            HttpReceiver(reject_port),
            owner="redrive-fails-again",
        )
        assert [(item.dedup_id, item.status, item.recorded) for item in second] == [
            (failed_dedup, "FAILED", True)
        ]
        assert _snapshot(observer_dsn, schema, "tenant-a", "execution-fail-again") == failed_before
        assert _observer(
            observer_dsn,
            f'SELECT attempts, status FROM "{schema}".relay_attempt WHERE dedup_id = %s',
            (failed_dedup,),
        ) == [(2, "FAILED")]
        assert _observer(
            observer_dsn,
            f'SELECT status FROM "{schema}".request_ledger WHERE execution_id = %s',
            ("execution-fail-again",),
        ) == [("COMMITTED",)]
        assert _observer(
            observer_dsn,
            f'SELECT id, dedup_id, payload FROM "{schema}".outbox WHERE dedup_id = %s',
            (failed_dedup,),
        ) == [(failed_id, failed_dedup, serialize(failed_document))]
        concurrent_outbox, concurrent_dedup, concurrent_document = _seed(
            dsn, schema, "concurrent-redrive"
        )
        concurrent_before = _snapshot(
            observer_dsn, schema, "tenant-a", "execution-concurrent-redrive"
        )
        outbox_count_before = _observer(observer_dsn, f'SELECT count(*) FROM "{schema}".outbox')[0][
            0
        ]
        concurrent_ops = PostgresRedrive(
            dsn,
            schema=schema,
            authorizer=BarrierAuthorizer(),
            receipt_verifier=BarrierReceiptVerifier(HttpReceiptVerifier(normal_port)),
        )

        def authorize_competing(request_id: str) -> str:
            try:
                concurrent_ops.authorize(
                    "ops-a",
                    "tenant-a",
                    concurrent_dedup,
                    reason="concurrent operator redrive",
                    request_id=request_id,
                )
                return "authorized"
            except RedriveDenied:
                return "refused"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    authorize_competing,
                    ("request-concurrent-a", "request-concurrent-b"),
                )
            )
        assert sorted(results) == ["authorized", "refused"]
        assert (
            _snapshot(observer_dsn, schema, "tenant-a", "execution-concurrent-redrive")
            == concurrent_before
        )
        assert (
            _observer(observer_dsn, f'SELECT count(*) FROM "{schema}".outbox')[0][0]
            == outbox_count_before
        )
        assert _observer(
            observer_dsn,
            f'SELECT count(*) FROM "{schema}".relay_redrive_audit WHERE dedup_id = %s',
            (concurrent_dedup,),
        ) == [(1,)]
        assert _observer(
            observer_dsn,
            f'SELECT id, dedup_id, payload, status FROM "{schema}".outbox WHERE dedup_id = %s',
            (concurrent_dedup,),
        ) == [
            (concurrent_outbox, concurrent_dedup, serialize(concurrent_document), "PENDING_RETRY")
        ]
        assert handler_calls == 0
        with psycopg.connect(dsn) as connection:
            version_row = connection.execute("SELECT version()").fetchone()
            assert version_row is not None
            server = str(version_row[0])
        evidence_path = Path(_required("CODOLOGY_RELAY_EVIDENCE"))
        evidence_path.write_text(
            json.dumps(
                {
                    "environment": {
                        "origin": str(Path(codology.__file__).resolve()),
                        "python": sys.version.split()[0],
                        "psycopg": psycopg.__version__,
                        "server": server,
                    },
                    "cases": {
                        "redrive_authorization": {
                            "result": "pass",
                            "observed": {
                                "actor": receipt.actor,
                                "reason": receipt.reason,
                                "outbox_id": receipt.outbox_id,
                                "dedup_id": receipt.dedup_id,
                                "payload_unchanged": unchanged[0][2] == serialize(document),
                            },
                        },
                        "redrive_refusals": {
                            "result": "pass",
                            "observed": {
                                "refused": [name for _, name in refusal_cases],
                                "observer_snapshots_unchanged": True,
                            },
                        },
                        "concurrent_dedup_sends": {
                            "result": "pass",
                            "observed": {
                                "sender_processes": len(workers),
                                "receiver_effects": 1,
                                "send_attempts": attempts[0][0],
                                "handler_invocations": handler_calls,
                            },
                        },
                        "redrive_attempt_progression": {
                            "result": "pass",
                            "observed": {
                                "before": 1,
                                "after": attempts[0][0],
                                "dedup_id": dedup_id,
                            },
                        },
                        "effect_failure_preserves_commit": {
                            "result": "pass",
                            "observed": {
                                "effect_status": "FAILED",
                                "attempts": 2,
                                "execution_status": "COMMITTED",
                                "business_ledger_approval_unchanged": True,
                            },
                        },
                        "concurrent_redrives": {
                            "result": "pass",
                            "observed": {
                                "requests": 2,
                                "authorized": results.count("authorized"),
                                "refused": results.count("refused"),
                                "new_outbox_intents": 0,
                                "durable_audits": 1,
                                "dedup_id": concurrent_dedup,
                            },
                        },
                        "worker_package_origin": {
                            "result": "pass",
                            "observed": {
                                "test_process_origin": str(Path(codology.__file__).resolve()),
                                "sender_origins": [
                                    str(event["origin"])
                                    for event in sender_events
                                    if event.get("event") == "environment"
                                ],
                            },
                        },
                    },
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
    finally:
        sys.setprofile(None)
        _stop(normal_proc)
        _stop(reject_proc)
        _stop(unresolved_proc)
