"""Post-restore effect containment on an isolated PostgreSQL server.

A backup is taken before a durable receiver commits meaning, the effect is then
delivered, and the old backup is restored into a new scratch database. The relay
must stay closed until containment reconciles an authentic receipt, and must
stay quarantined when the receipt is missing or retention cannot be trusted.
The retention dry-run is exercised through the same restored state.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, LiteralString, cast
from urllib.parse import quote

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

import codology
from codology.actions.ledger import serialize
from codology.actions.outbox import EffectEnvelope, EffectIntent
from codology.adapters.postgres.containment import (
    BackupReference,
    PostgresRewindContainment,
    ReceiptEvidence,
    RestorePoint,
)
from codology.adapters.postgres.redrive import create_redrive_schema
from codology.adapters.postgres.relay import create_relay_schema
from codology.model.snapshot import DefinitionKey

DSN_ENV = "CODOLOGY_TEST_POSTGRES_DSN"
OBSERVER_DSN_ENV = "CODOLOGY_TEST_POSTGRES_OBSERVER_DSN"
ADMIN_DSN_ENV = "CODOLOGY_TEST_POSTGRES_ADMIN_DSN"
SCHEMA_PREFIX_ENV = "CODOLOGY_TEST_POSTGRES_SCHEMA"
OBSERVER_ROLE_ENV = "CODOLOGY_TEST_POSTGRES_OBSERVER_ROLE"
WORK_ENV = "CODOLOGY_CONTAINMENT_WORK_DIR"
EVIDENCE_ENV = "CODOLOGY_CONTAINMENT_EVIDENCE"
EXPECTED_ORIGIN_ENV = "CODOLOGY_CONTAINMENT_EXPECTED_ORIGIN"
PG_BIN_ENV = "CODOLOGY_TEST_PG_BIN"

_WORKER = Path(__file__).with_name("postgres_relay_worker.py")
_RECEIVER = Path(__file__).with_name("postgres_relay_receiver.py")
_TENANT = "tenant-a"
_EVIDENCE: dict[str, Any] = {"cases": {}}


@dataclass(frozen=True, slots=True)
class Rig:
    dsn: str
    observer_dsn: str
    admin_dsn: str
    schema: str
    observer_role: str
    work: Path
    host: str
    port: int
    writer_user: str
    writer_password: str
    observer_user: str
    observer_password: str


@dataclass(slots=True)
class Worker:
    process: subprocess.Popen[bytes]
    events: Path
    error_path: Path
    error: Any = field(repr=False)


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} must name an isolated PostgreSQL endpoint")
    return value


def _identifier(value: str, label: str) -> str:
    if len(value) > 40 or not value.replace("_", "a").isalnum() or not value[0].isalpha():
        raise RuntimeError(f"{label} must be a short plain identifier")
    return value


def _schema_ddl(schema: str) -> str:
    qualified = f'"{schema}"'
    return (
        f"CREATE TABLE {qualified}.outbox ("
        "id TEXT PRIMARY KEY, tenant TEXT NOT NULL, dedup_id TEXT NOT NULL UNIQUE, "
        "payload TEXT NOT NULL, status TEXT NOT NULL);"
        f"CREATE TABLE {qualified}.request_ledger ("
        "request_key TEXT PRIMARY KEY, tenant TEXT NOT NULL, execution_id TEXT NOT NULL UNIQUE, "
        "action_version TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL);"
    )


@pytest.fixture
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Rig]:
    dsn = _required(DSN_ENV)
    observer_dsn = _required(OBSERVER_DSN_ENV)
    admin_dsn = _required(ADMIN_DSN_ENV)
    observer_role = _identifier(_required(OBSERVER_ROLE_ENV), "observer role")
    prefix = _identifier(os.environ.get(SCHEMA_PREFIX_ENV, "contain"), "schema prefix")
    schema = f"{prefix}_{secrets.token_hex(3)}"
    work = Path(os.environ.get(WORK_ENV) or tmp_path_factory.mktemp("containment"))
    work.mkdir(parents=True, exist_ok=True)
    writer = conninfo_to_dict(dsn)
    observer = conninfo_to_dict(observer_dsn)
    with psycopg.connect(dsn) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(cast(LiteralString, _schema_ddl(schema)))
        connection.commit()
    create_relay_schema(dsn, schema=schema)
    create_redrive_schema(dsn, schema=schema)
    _grant_observer(dsn, schema, observer_role)
    observed = Rig(
        dsn,
        observer_dsn,
        admin_dsn,
        schema,
        observer_role,
        work,
        str(writer["host"]),
        int(str(writer["port"])),
        str(writer["user"]),
        str(writer.get("password", "")),
        str(observer["user"]),
        str(observer.get("password", "")),
    )
    _EVIDENCE["environment"] = _environment(observed)
    try:
        yield observed
    finally:
        with psycopg.connect(dsn) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
            )
            connection.commit()


def _grant_observer(dsn: str, schema: str, role: str) -> None:
    with psycopg.connect(dsn) as connection:
        connection.execute(
            sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                sql.Identifier(schema), sql.Identifier(role)
            )
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(
                sql.Identifier(schema), sql.Identifier(role)
            )
        )
        connection.commit()


def _environment(rig: Rig) -> dict[str, object]:
    expected = os.environ.get(EXPECTED_ORIGIN_ENV)
    origin = Path(codology.__file__).resolve()
    if expected:
        purelib = Path(expected).resolve()
        assert purelib in origin.parents, f"package origin {origin} is not installed"
        assert (Path.cwd() / "src") not in origin.parents, "the source tree won the import"
    with psycopg.connect(rig.dsn) as connection:
        row = connection.execute("SELECT version()").fetchone()
    assert row is not None
    return {
        "origin": str(origin),
        "psycopg": psycopg.__version__,
        "python": sys.version.split()[0],
        "server": str(row[0]),
        "schema": rig.schema,
        "observer_role": rig.observer_role,
    }


def _record(case: str, **observed: object) -> None:
    cast(dict[str, object], _EVIDENCE["cases"])[case] = {
        "result": "pass",
        "observed": observed,
    }
    path = os.environ.get(EVIDENCE_ENV)
    if path:
        Path(path).write_text(
            json.dumps(_EVIDENCE, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


def _observe(dsn: str, statement: str, params: Sequence[object] = ()) -> list[tuple[object, ...]]:
    with psycopg.connect(dsn) as connection:
        return [
            tuple(row)
            for row in connection.execute(cast(LiteralString, statement), params).fetchall()
        ]


def _pairs(rows: list[tuple[object, ...]]) -> dict[str, object]:
    return {str(row[0]): row[1] for row in rows}


def _envelope(execution_id: str, dedup_id: str) -> EffectEnvelope:
    intent = EffectIntent(
        DefinitionKey("notification.local", "1"),
        {"message": f"notice for {execution_id}"},
        dedup_id,
    )
    return EffectEnvelope(intent, execution_id, DefinitionKey("purchase_order.approve", "1"), None)


def _seed(
    rig: Rig,
    execution_id: str,
    *,
    status: str = "PENDING",
    ledger_status: str = "COMMITTED",
) -> tuple[str, str]:
    dedup_id = f"dedup-{execution_id}"
    envelope = _envelope(execution_id, dedup_id)
    with psycopg.connect(rig.dsn) as connection:
        connection.execute(
            cast(
                LiteralString,
                f'INSERT INTO "{rig.schema}".request_ledger '
                "(request_key, tenant, execution_id, action_version, status, payload) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
            ),
            (
                f"key:{execution_id}",
                _TENANT,
                execution_id,
                "purchase_order.approve@1",
                ledger_status,
                "{}",
            ),
        )
        connection.execute(
            cast(
                LiteralString,
                f'INSERT INTO "{rig.schema}".outbox '
                "(id, tenant, dedup_id, payload, status) VALUES (%s, %s, %s, %s, %s)",
            ),
            (envelope.id, _TENANT, dedup_id, serialize(envelope.document()), status),
        )
        connection.commit()
    return envelope.id, dedup_id


def _spawn(rig: Rig, dsn: str, role: str, name: str, *args: object) -> Worker:
    events = rig.work / f"{name}.jsonl"
    error_path = rig.work / f"{name}.err"
    for path in (events, error_path):
        if path.exists():
            path.unlink()
    error = error_path.open("wb")
    environment = dict(os.environ)
    environment["CODOLOGY_RELAY_SCHEMA"] = rig.schema
    environment["CODOLOGY_TEST_POSTGRES_DSN"] = dsn
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.Popen(
        [sys.executable, str(_WORKER), role, str(events), *map(str, args)],
        cwd=rig.work,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=error,
    )
    return Worker(process, events, error_path, error)


def _events(worker: Worker) -> list[dict[str, Any]]:
    if not worker.events.exists():
        return []
    found: list[dict[str, Any]] = []
    for line in worker.events.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            found.append(cast(dict[str, Any], item))
    return found


def _diagnostics(worker: Worker) -> str:
    tail = worker.error_path.read_text(encoding="utf-8", errors="replace")[-1200:]
    return f"exit={worker.process.poll()} events={_events(worker)} stderr={tail}"


def _wait_event(worker: Worker, name: str, *, timeout: float = 60.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for event in _events(worker):
            if event.get("event") == name:
                return event
        if worker.process.poll() is not None:
            break
        time.sleep(0.01)
    raise AssertionError(f"event {name!r} was not observed: {_diagnostics(worker)}")


def _finish(worker: Worker, *, timeout: float = 120.0) -> None:
    try:
        code = worker.process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        worker.process.kill()
        raise AssertionError(f"worker did not finish: {_diagnostics(worker)}") from None
    finally:
        worker.error.close()
    if code != 0:
        raise AssertionError(f"worker failed: {_diagnostics(worker)}")


def _kill(worker: Worker) -> int:
    worker.process.kill()
    code = worker.process.wait(timeout=10)
    worker.error.close()
    return code


def _start_receiver(
    rig: Rig, name: str, mode: str
) -> tuple[subprocess.Popen[bytes], Path, Path, Path, int]:
    root = rig.work / f"receiver-{name}"
    root.mkdir()
    database = root / "receiver.sqlite"
    ready = root / "ready.json"
    events = root / "events"
    release = root / "release"
    stderr = (root / "stderr.log").open("wb")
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
        cwd=rig.work,
        env=dict(os.environ),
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
    assert ready.exists(), f"receiver did not start; stderr={root / 'stderr.log'}"
    port = int(json.loads(ready.read_text(encoding="utf-8"))["port"])
    return process, database, events, release, port


def _stop_receiver(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    process.wait(timeout=10)


def _receiver_counts(database: Path, dedup_id: str) -> tuple[int, int]:
    with sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True) as connection:
        effects = int(
            connection.execute(
                "SELECT count(*) FROM effects WHERE dedup_id = ?", (dedup_id,)
            ).fetchone()[0]
        )
        receipts = int(
            connection.execute(
                "SELECT count(*) FROM receipts WHERE dedup_id = ?", (dedup_id,)
            ).fetchone()[0]
        )
    return effects, receipts


class HttpEvidence:
    def __init__(self, port: int) -> None:
        self._port = port

    def evidence(self, dedup_id: str) -> ReceiptEvidence | None:
        import http.client

        connection = http.client.HTTPConnection("127.0.0.1", self._port, timeout=15)
        try:
            connection.request("GET", f"/evidence?dedup_id={quote(dedup_id)}")
            response = connection.getresponse()
            payload = json.loads(response.read())
        finally:
            connection.close()
        if response.status != 200 or not payload.get("found"):
            return None
        return ReceiptEvidence(
            str(payload["dedup_id"]),
            str(payload["intent_sha256"]),
            str(payload["notification_id"]),
        )


def _pg_bin(name: str) -> Path:
    root = Path(_required(PG_BIN_ENV))
    binary = root / f"{name}.exe"
    if not binary.is_file():
        raise RuntimeError(f"required PostgreSQL utility is missing: {binary}")
    return binary


def _run_pg(name: str, arguments: list[str]) -> None:
    result = subprocess.run(
        [str(_pg_bin(name)), *arguments],
        text=True,
        capture_output=True,
        timeout=240,
        check=False,
    )
    assert result.returncode == 0, f"{name} failed: {(result.stdout + result.stderr)[-1800:]}"


def _backup(rig: Rig, path: Path) -> None:
    _run_pg(
        "pg_dump",
        [
            "--format=custom",
            "--no-owner",
            "--no-acl",
            "--schema",
            rig.schema,
            "--file",
            str(path),
            "--dbname",
            rig.dsn,
        ],
    )


def _drop_scratch(rig: Rig, database: str) -> None:
    with psycopg.connect(rig.admin_dsn, autocommit=True) as admin:
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database))
        )


def _restore(rig: Rig, path: Path, writer_dsn: str) -> None:
    _run_pg(
        "pg_restore",
        ["--no-owner", "--no-acl", "--exit-on-error", "--dbname", writer_dsn, str(path)],
    )
    _grant_observer(writer_dsn, rig.schema, rig.observer_role)


def _fingerprint(rig: Rig, dsn: str) -> str:
    import hashlib

    rows: dict[str, list[dict[str, object]]] = {}
    names = (
        "outbox",
        "request_ledger",
        "relay_claim",
        "relay_attempt",
        "relay_containment",
        "relay_containment_event",
    )
    for table in names:
        with psycopg.connect(dsn) as connection:
            cursor = connection.execute(
                sql.SQL("SELECT * FROM {}.{}").format(
                    sql.Identifier(rig.schema), sql.Identifier(table)
                )
            )
            columns = [str(item[0]) for item in cursor.description or ()]
            rows[table] = sorted(
                (dict(zip(columns, row, strict=True)) for row in cursor.fetchall()),
                key=lambda row: json.dumps(row, sort_keys=True, default=str),
            )
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def test_rewind_with_surviving_receipt_reconciles_and_dedups(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    execution = f"exec-rewind-receipt-{tag}"
    _, dedup_id = _seed(rig, execution)
    ledger_before = _observe(
        rig.observer_dsn,
        f'SELECT status, payload FROM "{rig.schema}".request_ledger WHERE execution_id = %s',
        (execution,),
    )
    backup = rig.work / f"pre-delivery-{tag}.dump"
    _backup(rig, backup)
    receiver, receiver_db, events, release, port = _start_receiver(rig, tag, "commit_then_hold")
    database = f"scratch_{tag}_{secrets.token_hex(3)}"
    try:
        sender = _spawn(
            rig, rig.dsn, "deliver_http", f"pre-delivery-{tag}", f"relay-{tag}", port, 1
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not events.exists():
            if sender.process.poll() is not None:
                break
            time.sleep(0.01)
        assert events.exists(), _diagnostics(sender)
        assert events.read_text(encoding="utf-8").strip() == "receiver_committed"
        assert _receiver_counts(receiver_db, dedup_id) == (1, 1)
        assert _kill(sender) != 0
        release.write_text("release\n", encoding="utf-8")
        source = _pairs(
            _observe(
                rig.observer_dsn,
                f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
                (dedup_id,),
            )
        )
        assert source == {dedup_id: "PENDING"}
        with psycopg.connect(rig.admin_dsn, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(database), sql.Identifier(rig.writer_user)
                )
            )
        writer_dsn = make_conninfo(
            host=rig.host,
            port=rig.port,
            dbname=database,
            user=rig.writer_user,
            password=rig.writer_password,
        )
        observer_dsn = make_conninfo(
            host=rig.host,
            port=rig.port,
            dbname=database,
            user=rig.observer_user,
            password=rig.observer_password,
        )
        _restore(rig, backup, writer_dsn)
        restored = _pairs(
            _observe(
                observer_dsn,
                f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
                (dedup_id,),
            )
        )
        assert restored == {dedup_id: "PENDING"}
        containment = PostgresRewindContainment(writer_dsn, schema=rig.schema)
        point = RestorePoint(f"restore-{tag}", backup.name, datetime.now(UTC), "VERIFIED")
        records = containment.begin_rewind(point)
        assert len(records) == 1
        assert records[0].state == "QUARANTINED"
        assert records[0].duplicate_risk is True
        blocked = _spawn(rig, writer_dsn, "deliver_http", f"blocked-{tag}", f"relay-{tag}", port, 1)
        blocked_event = _wait_event(blocked, "delivered")
        _finish(blocked)
        assert cast(list[dict[str, Any]], blocked_event["deliveries"]) == []
        assert _receiver_counts(receiver_db, dedup_id) == (1, 1)
        evidence = HttpEvidence(port).evidence(dedup_id)
        assert evidence is not None
        reconciled = containment.reconcile(
            point, tenant=_TENANT, dedup_id=dedup_id, receipt=evidence
        )
        assert reconciled.state == "RECONCILED"
        assert reconciled.duplicate_risk is False
        assert reconciled.notification_id == f"notice:{dedup_id}"
        retry = _spawn(rig, writer_dsn, "deliver_http", f"replay-{tag}", f"relay-{tag}", port, 1)
        retry_event = _wait_event(retry, "delivered")
        _finish(retry)
        delivery = cast(list[dict[str, Any]], retry_event["deliveries"])[0]
        assert delivery["status"] == "DELIVERED" and delivery["replayed"] is True
        assert retry_event["action_handler_calls"] == 0
        assert _receiver_counts(receiver_db, dedup_id) == (1, 1)
        outbox_after = _pairs(
            _observe(
                observer_dsn,
                f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
                (dedup_id,),
            )
        )
        assert outbox_after == {dedup_id: "DELIVERED"}
        ledger_after = _observe(
            observer_dsn,
            f'SELECT status, payload FROM "{rig.schema}".request_ledger WHERE execution_id = %s',
            (execution,),
        )
        assert ledger_after == ledger_before
        assert _observe(observer_dsn, f'SELECT count(*) FROM "{rig.schema}".outbox') == [(1,)]
        _record(
            "rewind_receipt_survives_reconcile_dedup",
            receiver_effects=1,
            receiver_receipts=1,
            quarantined_before_reconcile=True,
            quarantine_reason=records[0].reason,
            reconciled_reason=reconciled.reason,
            blocked_worker_deliveries=0,
            replayed_receipt=True,
            final_outbox="DELIVERED",
            action_handler_calls=0,
            ledger_unchanged=ledger_after == ledger_before,
        )
    finally:
        _stop_receiver(receiver)
        _drop_scratch(rig, database)


def test_missing_receipt_and_retention_mismatch_stay_quarantined(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    first = f"exec-missing-{tag}"
    second = f"exec-retention-{tag}"
    _, missing = _seed(rig, first)
    _, mismatched = _seed(rig, second)
    backup = rig.work / f"pre-delivery-two-{tag}.dump"
    _backup(rig, backup)
    receiver, receiver_db, _, release, port = _start_receiver(rig, tag, "normal")
    database = f"scratch_{tag}_{secrets.token_hex(3)}"
    try:
        sender = _spawn(rig, rig.dsn, "deliver_http", f"two-{tag}", f"relay-{tag}", port, 2)
        sent = _wait_event(sender, "delivered")
        _finish(sender)
        assert len(cast(list[dict[str, Any]], sent["deliveries"])) == 2
        assert _receiver_counts(receiver_db, missing) == (1, 1)
        assert _receiver_counts(receiver_db, mismatched) == (1, 1)
        with sqlite3.connect(receiver_db) as connection:
            connection.execute("DELETE FROM receipts WHERE dedup_id = ?", (missing,))
            connection.commit()
        assert _receiver_counts(receiver_db, missing) == (1, 0)
        with psycopg.connect(rig.admin_dsn, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(database), sql.Identifier(rig.writer_user)
                )
            )
        writer_dsn = make_conninfo(
            host=rig.host,
            port=rig.port,
            dbname=database,
            user=rig.writer_user,
            password=rig.writer_password,
        )
        observer_dsn = make_conninfo(
            host=rig.host,
            port=rig.port,
            dbname=database,
            user=rig.observer_user,
            password=rig.observer_password,
        )
        _restore(rig, backup, writer_dsn)
        containment = PostgresRewindContainment(writer_dsn, schema=rig.schema)
        point = RestorePoint(f"restore-{tag}", backup.name, datetime.now(UTC), "VERIFIED")
        records = containment.begin_rewind(point)
        assert {item.dedup_id for item in records} == {missing, mismatched}
        assert all(item.duplicate_risk for item in records)
        missing_record = containment.reconcile(
            point, tenant=_TENANT, dedup_id=missing, receipt=None
        )
        assert missing_record.state == "QUARANTINED"
        assert missing_record.reason == "receipt_missing"
        assert missing_record.duplicate_risk is True
        assert missing_record.escalation is not None
        assert "do not release" in missing_record.escalation
        evidence = HttpEvidence(port).evidence(mismatched)
        assert evidence is not None
        mismatch_point = RestorePoint(
            point.restore_point_id, point.backup_id, point.created_at, "MISMATCH"
        )
        mismatch_record = containment.reconcile(
            mismatch_point, tenant=_TENANT, dedup_id=mismatched, receipt=evidence
        )
        assert mismatch_record.state == "QUARANTINED"
        assert mismatch_record.reason == "receiver_retention_mismatch"
        assert mismatch_record.duplicate_risk is True
        blocked = _spawn(
            rig, writer_dsn, "deliver_http", f"blocked-two-{tag}", f"relay-{tag}", port, 5
        )
        blocked_event = _wait_event(blocked, "delivered")
        _finish(blocked)
        assert cast(list[dict[str, Any]], blocked_event["deliveries"]) == []
        assert _receiver_counts(receiver_db, missing) == (1, 0)
        assert _receiver_counts(receiver_db, mismatched) == (1, 1)
        outbox_after = _pairs(
            _observe(
                observer_dsn,
                f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = ANY(%s)',
                ([missing, mismatched],),
            )
        )
        assert outbox_after == {missing: "PENDING", mismatched: "PENDING"}
        assert _observe(observer_dsn, f'SELECT count(*) FROM "{rig.schema}".outbox') == [(2,)]
        states = _observe(
            observer_dsn,
            f"SELECT dedup_id, state, reason, duplicate_risk, escalation "
            f'FROM "{rig.schema}".relay_containment WHERE dedup_id = ANY(%s) ORDER BY dedup_id',
            ([missing, mismatched],),
        )
        assert {str(row[0]) for row in states} == {missing, mismatched}
        assert all(str(row[1]) == "QUARANTINED" for row in states)
        assert all(bool(row[3]) for row in states)
        assert all(row[4] for row in states)
        _record(
            "rewind_missing_receipt_and_retention_mismatch_quarantine",
            missing_receipt_effects=1,
            missing_receipt_receipts=0,
            retention_mismatch_effects=1,
            retention_mismatch_receipts=1,
            blocked_worker_deliveries=0,
            outbox_unchanged="PENDING",
            action_handler_calls=0,
            duplicate_risk_recorded=True,
            escalation_recorded=True,
            quarantine={
                missing: missing_record.reason,
                mismatched: mismatch_record.reason,
            },
            escalation=missing_record.escalation,
        )
    finally:
        release.write_text("release\n", encoding="utf-8")
        _stop_receiver(receiver)
        _drop_scratch(rig, database)


def test_retention_dry_run_holds_backup_and_redrive_state(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    pending_execution = f"exec-dry-pending-{tag}"
    hold_execution = f"exec-dry-hold-{tag}"
    failed_execution = f"exec-dry-failed-{tag}"
    needed_execution = f"exec-dry-needed-{tag}"
    eligible_execution = f"exec-dry-eligible-{tag}"
    _, eligible = _seed(rig, eligible_execution)
    _, needed = _seed(rig, needed_execution)
    receiver, receiver_db, _, release, port = _start_receiver(rig, tag, "normal")
    database = f"scratch_{tag}_{secrets.token_hex(3)}"
    try:
        sender = _spawn(rig, rig.dsn, "deliver_http", f"eligible-{tag}", f"relay-{tag}", port, 5)
        delivered_event = _wait_event(sender, "delivered")
        _finish(sender)
        sent_ids = {
            str(item["dedup_id"])
            for item in cast(list[dict[str, Any]], delivered_event["deliveries"])
        }
        assert sent_ids == {eligible, needed}
        _, pending = _seed(rig, pending_execution)
        _, held = _seed(rig, hold_execution)
        failed_outbox, failed = _seed(rig, failed_execution, status="FAILED")
        with psycopg.connect(rig.dsn) as connection:
            connection.execute(
                cast(
                    LiteralString,
                    f'INSERT INTO "{rig.schema}".relay_claim '
                    "(dedup_id, id, owner, attempt, expires_at) "
                    "VALUES (%s, %s, %s, %s, now() + interval '1 hour')",
                ),
                (held, _envelope(hold_execution, held).id, "retention-holder", 1),
            )
            connection.execute(
                cast(
                    LiteralString,
                    f'INSERT INTO "{rig.schema}".relay_redrive_audit '
                    "(audit_id, request_id, actor, tenant, reason, outbox_id, dedup_id, attempts) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                ),
                (
                    f"audit-{tag}",
                    f"request-{tag}",
                    "ops-a",
                    _TENANT,
                    "observed redrive window",
                    failed_outbox,
                    failed,
                    1,
                ),
            )
            connection.commit()
        backup = rig.work / f"dry-run-{tag}.dump"
        _backup(rig, backup)
        with psycopg.connect(rig.admin_dsn, autocommit=True) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(
                    sql.Identifier(database), sql.Identifier(rig.writer_user)
                )
            )
        writer_dsn = make_conninfo(
            host=rig.host,
            port=rig.port,
            dbname=database,
            user=rig.writer_user,
            password=rig.writer_password,
        )
        observer_dsn = make_conninfo(
            host=rig.host,
            port=rig.port,
            dbname=database,
            user=rig.observer_user,
            password=rig.observer_password,
        )
        _restore(rig, backup, writer_dsn)
        containment = PostgresRewindContainment(writer_dsn, schema=rig.schema)
        point = RestorePoint(f"restore-{tag}", backup.name, datetime.now(UTC), "VERIFIED")
        containment.begin_rewind(point)
        before = _fingerprint(rig, observer_dsn)
        eligible_evidence = HttpEvidence(port).evidence(eligible)
        needed_evidence = HttpEvidence(port).evidence(needed)
        assert eligible_evidence is not None and needed_evidence is not None
        plan = containment.retention_dry_run(
            now=datetime.now(UTC),
            redrive_window_seconds=3600,
            backups=(
                BackupReference(
                    backup.name,
                    point.restore_point_id,
                    point.created_at,
                    (pending, needed),
                    3600,
                ),
            ),
            receiver_receipts={eligible: eligible_evidence, needed: needed_evidence},
        )
        decisions = {item.dedup_id: item for item in plan.decisions}
        assert decisions[pending].decision == "HOLD"
        assert "unprocessed_outbox" in decisions[pending].reasons
        assert "quarantined_effect" in decisions[pending].reasons
        assert "receiver_dedup_missing_for_backup" in decisions[pending].reasons
        assert decisions[held].decision == "HOLD"
        assert "relay_hold" in decisions[held].reasons
        assert decisions[failed].decision == "HOLD"
        assert "redrive_window" in decisions[failed].reasons
        assert decisions[needed].decision == "HOLD"
        assert "receiver_dedup_needed_by_backup" in decisions[needed].reasons
        assert decisions[eligible].decision == "ELIGIBLE_ARCHIVE_PRUNE"
        assert plan.relay_holds == (held,)
        assert set(plan.receiver_dedup_held) == {pending, needed}
        after = _fingerprint(rig, observer_dsn)
        assert after == before
        assert _receiver_counts(receiver_db, eligible) == (1, 1)
        assert _observe(observer_dsn, f'SELECT count(*) FROM "{rig.schema}".outbox') == [(5,)]
        _record(
            "retention_dry_run_holds_rewind_state",
            decisions={
                key: {"decision": item.decision, "reasons": list(item.reasons)}
                for key, item in decisions.items()
            },
            relay_holds=list(plan.relay_holds),
            receiver_dedup_held=list(plan.receiver_dedup_held),
            pending_held=True,
            relay_hold_held=True,
            redrive_window_held=True,
            receiver_dedup_needed_held="receiver_dedup_needed_by_backup"
            in decisions[needed].reasons,
            receiver_dedup_missing_held="receiver_dedup_missing_for_backup"
            in decisions[pending].reasons,
            eligible_terminal=eligible,
            state_unchanged=after == before,
            receiver_effects_unchanged=_receiver_counts(receiver_db, eligible) == (1, 1),
        )
    finally:
        release.write_text("release\n", encoding="utf-8")
        _stop_receiver(receiver)
        _drop_scratch(rig, database)
