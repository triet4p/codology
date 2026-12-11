"""PostgreSQL relay claim, restart and fencing evidence on an isolated server.

The relay is the experimental host-run path in ``codology.adapters.postgres.relay``.
Every scenario uses the real PostgreSQL outbox/ledger tables, independent
writer/observer roles and real OS worker processes. Claim order is established
with event files and a barrier, not by sleeping to create a race. A receiver is
local and recording; no external destination is claimed.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
import pytest

import codology
from codology.actions.ledger import serialize
from codology.actions.outbox import EffectEnvelope, EffectIntent
from codology.adapters.postgres.relay import (
    PostgresRelayStore,
    create_relay_schema,
)
from codology.model.snapshot import DefinitionKey

DSN_ENV = "CODOLOGY_TEST_POSTGRES_DSN"
OBSERVER_DSN_ENV = "CODOLOGY_TEST_POSTGRES_OBSERVER_DSN"
SCHEMA_PREFIX_ENV = "CODOLOGY_TEST_POSTGRES_SCHEMA"
OBSERVER_ROLE_ENV = "CODOLOGY_TEST_POSTGRES_OBSERVER_ROLE"
WORK_ENV = "CODOLOGY_RELAY_WORK_DIR"
EVIDENCE_ENV = "CODOLOGY_RELAY_EVIDENCE"
EXPECTED_ORIGIN_ENV = "CODOLOGY_RELAY_EXPECTED_ORIGIN"

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_WORKER = Path(__file__).with_name("postgres_relay_worker.py")
_TENANT = "tenant-a"
_EVIDENCE: dict[str, Any] = {"cases": {}}


@dataclass(frozen=True, slots=True)
class Rig:
    dsn: str
    observer_dsn: str
    schema: str
    observer_role: str
    work: Path


@dataclass(slots=True)
class Worker:
    role: str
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
    if len(value) > 40 or not _IDENTIFIER.fullmatch(value):
        raise RuntimeError(f"{label} must be a short plain identifier")
    return value


def _schema_ddl(schema: str) -> str:
    qualified = f'"{schema}"'
    return (
        f"CREATE TABLE {qualified}.outbox ("
        "id TEXT PRIMARY KEY, "
        "tenant TEXT NOT NULL, "
        "dedup_id TEXT NOT NULL UNIQUE, "
        "payload TEXT NOT NULL, "
        "status TEXT NOT NULL);"
        f"CREATE TABLE {qualified}.request_ledger ("
        "request_key TEXT PRIMARY KEY, "
        "tenant TEXT NOT NULL, "
        "execution_id TEXT NOT NULL UNIQUE, "
        "action_version TEXT NOT NULL, "
        "status TEXT NOT NULL, "
        "payload TEXT NOT NULL);"
    )


@pytest.fixture
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Rig]:
    dsn = _required(DSN_ENV)
    observer_dsn = _required(OBSERVER_DSN_ENV)
    observer_role = _identifier(_required(OBSERVER_ROLE_ENV), "observer role")
    prefix = _identifier(os.environ.get(SCHEMA_PREFIX_ENV, "relaytest"), "schema prefix")
    schema = f"{prefix}_{secrets.token_hex(3)}"
    work = Path(os.environ.get(WORK_ENV) or tmp_path_factory.mktemp("relay"))
    work.mkdir(parents=True, exist_ok=True)
    with psycopg.connect(dsn) as connection:
        _execute(connection, f'CREATE SCHEMA "{schema}"')
        _execute(connection, _schema_ddl(schema))
        connection.commit()
    create_relay_schema(dsn, schema=schema)
    with psycopg.connect(dsn) as connection:
        _execute(connection, f'GRANT USAGE ON SCHEMA "{schema}" TO "{observer_role}"')
        _execute(
            connection,
            f'GRANT SELECT ON ALL TABLES IN SCHEMA "{schema}" TO "{observer_role}"',
        )
        connection.commit()
    observed = Rig(dsn, observer_dsn, schema, observer_role, work)
    _EVIDENCE["environment"] = _environment(observed)
    yield observed
    with psycopg.connect(dsn) as connection:
        _execute(connection, f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        connection.commit()


def _environment(rig: Rig) -> dict[str, object]:
    expected = os.environ.get(EXPECTED_ORIGIN_ENV)
    origin = Path(codology.__file__).resolve()
    if expected:
        purelib = Path(expected).resolve()
        assert purelib in origin.parents, f"package origin {origin} is not installed"
        assert (Path.cwd() / "src") not in origin.parents, "the source tree won the import"
    with psycopg.connect(rig.dsn) as connection:
        row = _execute(connection, "SELECT version()").fetchone()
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
    cases = cast(dict[str, object], _EVIDENCE["cases"])
    cases[case] = {"result": "pass", "observed": observed}
    path = os.environ.get(EVIDENCE_ENV)
    if path:
        Path(path).write_text(
            json.dumps(_EVIDENCE, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


def _execute(
    connection: psycopg.Connection[Any],
    statement: str,
    params: Sequence[object] = (),
) -> psycopg.Cursor[Any]:
    if params:
        return connection.execute(cast(LiteralString, statement), params)
    return connection.execute(cast(LiteralString, statement))


def _observer(rig: Rig, statement: str, params: Sequence[object] = ()) -> list[tuple[object, ...]]:
    with psycopg.connect(rig.observer_dsn) as connection:
        return [tuple(row) for row in _execute(connection, statement, params).fetchall()]


def _pairs(rows: list[tuple[object, ...]]) -> dict[str, object]:
    return {str(row[0]): row[1] for row in rows}


def _envelope(execution_id: str, dedup_id: str) -> EffectEnvelope:
    intent = EffectIntent(
        DefinitionKey("notification.local", "1"),
        {"message": f"notice for {execution_id}"},
        dedup_id,
    )
    return EffectEnvelope(intent, execution_id, DefinitionKey("purchase_order.approve", "1"), None)


def _insert(
    connection: psycopg.Connection[Any],
    schema: str,
    execution_id: str,
    *,
    ledger_status: str = "COMMITTED",
    payload: str | None = None,
) -> str:
    dedup_id = f"dedup-{execution_id}"
    envelope = _envelope(execution_id, dedup_id)
    stored = serialize(envelope.document()) if payload is None else payload
    _execute(
        connection,
        f'INSERT INTO "{schema}".request_ledger '
        "(request_key, tenant, execution_id, action_version, status, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (
            f"key:{execution_id}",
            _TENANT,
            execution_id,
            "purchase_order.approve@1",
            ledger_status,
            "{}",
        ),
    )
    _execute(
        connection,
        f'INSERT INTO "{schema}".outbox '
        "(id, tenant, dedup_id, payload, status) VALUES (%s, %s, %s, %s, 'PENDING')",
        (envelope.id, _TENANT, dedup_id, stored),
    )
    return dedup_id


def _seed(
    rig: Rig,
    execution_id: str,
    *,
    ledger_status: str = "COMMITTED",
    payload: str | None = None,
) -> str:
    with psycopg.connect(rig.dsn) as connection:
        dedup_id = _insert(
            connection,
            rig.schema,
            execution_id,
            ledger_status=ledger_status,
            payload=payload,
        )
        connection.commit()
    return dedup_id


def _spawn(rig: Rig, role: str, name: str, *args: object) -> Worker:
    events = rig.work / f"{name}.jsonl"
    error_path = rig.work / f"{name}.err"
    for path in (events, error_path):
        if path.exists():
            path.unlink()
    error = error_path.open("wb")
    environment = dict(os.environ)
    environment["CODOLOGY_RELAY_SCHEMA"] = rig.schema
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.Popen(
        [sys.executable, str(_WORKER), role, str(events), *map(str, args)],
        cwd=rig.work,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=error,
    )
    return Worker(role, process, events, error_path, error)


def _events(worker: Worker) -> list[dict[str, Any]]:
    if not worker.events.exists():
        return []
    found: list[dict[str, Any]] = []
    for line in worker.events.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            found.append(cast(dict[str, Any], item))
    return found


def _diagnostics(worker: Worker) -> str:
    tail = ""
    if worker.error_path.exists():
        tail = worker.error_path.read_text(encoding="utf-8", errors="replace")[-1200:]
    return f"role={worker.role} exit={worker.process.poll()} events={_events(worker)} stderr={tail}"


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
        worker.process.wait(timeout=10)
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


def _barrier(rig: Rig, name: str) -> Path:
    return rig.work / f"{name}.go"


def _claim_event(worker: Worker) -> dict[str, Any]:
    event = _wait_event(worker, "claimed")
    claim = event.get("claim")
    assert isinstance(claim, dict), _diagnostics(worker)
    return cast(dict[str, Any], claim)


def test_claims_only_committed_deliverable_intents(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    committed = f"exec-committed-{tag}"
    pending = f"exec-pending-{tag}"
    uncommitted = f"exec-uncommitted-{tag}"
    committed_dedup = _seed(rig, committed)
    pending_dedup = _seed(rig, pending, ledger_status="AWAITING_APPROVAL")
    with psycopg.connect(rig.dsn) as open_transaction:
        uncommitted_dedup = _insert(open_transaction, rig.schema, uncommitted)
        store = PostgresRelayStore(rig.dsn, schema=rig.schema)
        claims = store.claim(f"committed-{tag}", limit=20, lease_seconds=30.0)
        assert [claim.dedup_id for claim in claims] == [committed_dedup]
        assert store.record_attempt(claims[0], "FAILED", "observed claim release") is True
        still_hidden = store.claim(f"hidden-{tag}", limit=20, lease_seconds=30.0)
        assert committed_dedup not in {claim.dedup_id for claim in still_hidden}
        assert pending_dedup not in {claim.dedup_id for claim in still_hidden}
        assert uncommitted_dedup not in {claim.dedup_id for claim in still_hidden}
        open_transaction.commit()
    store = PostgresRelayStore(rig.dsn, schema=rig.schema)
    visible = store.claim(f"visible-{tag}", limit=20, lease_seconds=30.0)
    assert [claim.dedup_id for claim in visible] == [uncommitted_dedup]
    outbox = _pairs(
        _observer(
            rig,
            f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = ANY(%s)',
            ([committed_dedup, pending_dedup, uncommitted_dedup],),
        )
    )
    assert outbox == {
        committed_dedup: "FAILED",
        pending_dedup: "PENDING",
        uncommitted_dedup: "PENDING",
    }
    _record(
        "committed_deliverable_only",
        committed_claimed=True,
        pending_never_claimed=True,
        uncommitted_invisible=True,
        uncommitted_claimed_after_commit=True,
        observed_outbox={str(key): str(value) for key, value in outbox.items()},
    )


def test_durable_claim_os_kill_reclaim_and_fencing(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    execution = f"exec-kill-{tag}"
    dedup_id = _seed(rig, execution)
    release = rig.work / f"holder-{tag}.release"
    holder = _spawn(rig, "hold", f"holder-{tag}", f"holder-{tag}", 4.0, release, 120)
    claim = _claim_event(holder)
    assert claim["dedup_id"] == dedup_id
    assert claim["owner"] == f"holder-{tag}"
    assert claim["attempt"] == 1
    second = _spawn(
        rig,
        "claim_once",
        f"second-{tag}",
        f"second-{tag}",
        _barrier(rig, f"second-{tag}"),
        20,
    )
    _wait_event(second, "ready")
    _barrier(rig, f"second-{tag}").write_text("go\n", encoding="utf-8")
    second_claim = _wait_event(second, "claimed")
    assert second_claim["claims"] == []
    _finish(second)
    owner_before = _observer(
        rig,
        f'SELECT owner, attempt FROM "{rig.schema}".relay_claim WHERE dedup_id = %s',
        (dedup_id,),
    )
    assert owner_before == [(f"holder-{tag}", 1)]
    code = _kill(holder)
    assert code != 0
    rescuer = _spawn(rig, "reclaim", f"rescuer-{tag}", f"rescuer-{tag}", 30.0, 30)
    _wait_event(rescuer, "recorded", timeout=60)
    _finish(rescuer)
    rescued = _claim_event(rescuer)
    assert rescued["owner"] == f"rescuer-{tag}"
    assert rescued["attempt"] == 2
    claim_state = _observer(
        rig,
        f'SELECT owner, attempt FROM "{rig.schema}".relay_claim WHERE dedup_id = %s',
        (dedup_id,),
    )
    assert claim_state == [(None, 2)]
    outbox_state = _observer(
        rig,
        f'SELECT status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
        (dedup_id,),
    )
    assert outbox_state == [("DELIVERED",)]
    attempt_state = _observer(
        rig,
        f'SELECT status, attempts, detail FROM "{rig.schema}".relay_attempt WHERE dedup_id = %s',
        (dedup_id,),
    )
    assert attempt_state == [("DELIVERED", 1, f"notice:{dedup_id}")]
    stale_source = rig.work / f"holder-{tag}.claim.json"
    stale_source.write_text(json.dumps(claim), encoding="utf-8")
    stale = _spawn(rig, "stale", f"stale-{tag}", stale_source)
    _wait_event(stale, "recorded")
    _finish(stale)
    stale_result = _wait_event(stale, "recorded")
    assert stale_result["recorded"] is False
    unchanged = _observer(
        rig,
        f'SELECT status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
        (dedup_id,),
    )
    assert unchanged == [("DELIVERED",)]
    attempts_unchanged = _observer(
        rig,
        f'SELECT status, attempts, detail FROM "{rig.schema}".relay_attempt WHERE dedup_id = %s',
        (dedup_id,),
    )
    assert attempts_unchanged == [("DELIVERED", 1, f"notice:{dedup_id}")]
    _record(
        "durable_claim_os_kill_reclaim_fencing",
        second_worker_saw_active_claim=True,
        killed_owner=str(claim["owner"]),
        reclaimed_attempt=int(rescued["attempt"]),
        stale_record_refused=True,
        final_outbox=outbox_state[0][0],
        final_attempts=attempt_state[0][1],
    )


def test_no_business_transaction_across_receiver_io(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    execution = f"exec-send-{tag}"
    dedup_id = _seed(rig, execution)
    release = rig.work / f"send-{tag}.release"
    sender = _spawn(rig, "send_block", f"sender-{tag}", f"sender-{tag}", release, 120)
    _wait_event(sender, "send_started")
    sessions = _observer(
        rig,
        "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'codology.relay.%'",
    )
    locks = _observer(
        rig,
        "SELECT count(*) FROM pg_locks locks "
        "JOIN pg_stat_activity activity ON activity.pid = locks.pid "
        "WHERE activity.application_name LIKE 'codology.relay.%'",
    )
    in_transaction = _observer(
        rig,
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE application_name LIKE 'codology.relay.%' "
        "AND state LIKE 'idle in transaction%'",
    )
    assert sessions == [(0,)]
    assert locks == [(0,)]
    assert in_transaction == [(0,)]
    release.write_text("go\n", encoding="utf-8")
    _wait_event(sender, "delivered", timeout=60)
    _finish(sender)
    delivered = _wait_event(sender, "delivered")
    assert delivered["deliveries"] == [
        {
            "id": f"{execution}:notification.local",
            "dedup_id": dedup_id,
            "status": "DELIVERED",
            "recorded": True,
        }
    ]
    outbox_state = _observer(
        rig,
        f'SELECT status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
        (dedup_id,),
    )
    assert outbox_state == [("DELIVERED",)]
    _record(
        "no_business_transaction_across_receiver_io",
        relay_sessions_during_receiver=0,
        relay_locks_during_receiver=0,
        relay_idle_in_transaction=0,
        delivery_status="DELIVERED",
        final_outbox="DELIVERED",
    )


def test_poison_row_is_not_delivered_and_reports_healthy_rows(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    poison_execution = f"a-poison-{tag}"
    healthy_execution = f"z-healthy-{tag}"
    poison_dedup = _seed(rig, poison_execution, payload="{not-json")
    healthy_dedup = _seed(rig, healthy_execution)
    worker = _spawn(rig, "deliver_batch", f"batch-{tag}", f"batch-{tag}", 20)
    _wait_event(worker, "delivered", timeout=60)
    _finish(worker)
    event = _wait_event(worker, "delivered")
    deliveries = {
        str(item["dedup_id"]): item for item in cast(list[dict[str, Any]], event["deliveries"])
    }
    assert set(deliveries) == {poison_dedup, healthy_dedup}
    assert deliveries[poison_dedup]["status"] == "FAILED"
    assert deliveries[poison_dedup]["recorded"] is True
    assert deliveries[healthy_dedup]["status"] == "DELIVERED"
    assert deliveries[healthy_dedup]["recorded"] is True
    received = {
        str(item["dedup_id"]) for item in _events(worker) if item.get("event") == "received"
    }
    assert received == {healthy_dedup}
    statuses = _pairs(
        _observer(
            rig,
            f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = ANY(%s)',
            ([poison_dedup, healthy_dedup],),
        )
    )
    assert statuses == {poison_dedup: "FAILED", healthy_dedup: "DELIVERED"}
    attempts = _pairs(
        _observer(
            rig,
            f'SELECT dedup_id, attempts FROM "{rig.schema}".relay_attempt WHERE dedup_id = ANY(%s)',
            ([poison_dedup, healthy_dedup],),
        )
    )
    assert attempts == {poison_dedup: 1, healthy_dedup: 1}
    _record(
        "poison_row_isolated",
        poison_outbox="FAILED",
        healthy_outbox="DELIVERED",
        poison_received=False,
        healthy_received=True,
        poison_attempts=1,
        healthy_attempts=1,
        deliveries=len(deliveries),
    )


def test_worker_package_origin_matches_test_process(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    _seed(rig, f"exec-origin-{tag}")
    worker = _spawn(
        rig,
        "claim_once",
        f"origin-{tag}",
        f"origin-{tag}",
        _barrier(rig, f"origin-{tag}"),
        5,
    )
    _wait_event(worker, "ready")
    _barrier(rig, f"origin-{tag}").write_text("go\n", encoding="utf-8")
    _wait_event(worker, "claimed")
    _finish(worker)
    environment = _wait_event(worker, "environment")
    assert Path(str(environment["origin"])).resolve() == Path(codology.__file__).resolve()
    _record(
        "worker_package_origin",
        worker_origin=str(environment["origin"]),
        test_origin=str(Path(codology.__file__).resolve()),
    )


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
            str(Path(__file__).with_name("postgres_relay_receiver.py")),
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
    assert ready.exists(), f"receiver did not start; stderr={stderr.name}"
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


def _delivery_event(worker: Worker) -> dict[str, Any]:
    return _wait_event(worker, "delivered", timeout=30)


@pytest.mark.parametrize(
    ("mode", "expected"),
    (
        ("transient_before_commit", "PENDING_RETRY"),
        ("permanent_reject", "FAILED"),
    ),
)
def test_external_receiver_rejections_preserve_business_state(
    rig: Rig, mode: str, expected: str
) -> None:
    tag = secrets.token_hex(4)
    execution = f"exec-{mode}-{tag}"
    dedup_id = _seed(rig, execution)
    before = _observer(
        rig,
        f'SELECT status, payload FROM "{rig.schema}".request_ledger WHERE execution_id = %s',
        (execution,),
    )
    receiver, database, _, _, port = _start_receiver(rig, tag, mode)
    try:
        worker = _spawn(rig, "deliver_http", f"receiver-{mode}-{tag}", f"relay-{tag}", port, 1)
        event = _delivery_event(worker)
        _finish(worker)
        delivered = cast(list[dict[str, Any]], event["deliveries"])
        assert len(delivered) == 1 and delivered[0]["status"] == expected
        assert delivered[0]["recorded"] is True
        assert event["action_handler_calls"] == 0
        assert _receiver_counts(database, dedup_id) == (0, 0)
        after = _observer(
            rig,
            f'SELECT status, payload FROM "{rig.schema}".request_ledger WHERE execution_id = %s',
            (execution,),
        )
        assert after == before
        assert _pairs(
            _observer(
                rig,
                f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
                (dedup_id,),
            )
        ) == {dedup_id: expected}
    finally:
        _stop_receiver(receiver)
    _record(
        f"external_receiver_{mode}",
        outbox=expected,
        receiver_effects=0,
        receiver_receipts=0,
        business_ledger="unchanged",
        action_handler_calls=0,
    )


def test_external_receiver_lost_ack_deduplicates_after_sender_restart(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    execution = f"exec-lost-ack-{tag}"
    dedup_id = _seed(rig, execution)
    ledger_before = _observer(
        rig,
        f'SELECT status, payload FROM "{rig.schema}".request_ledger WHERE execution_id = %s',
        (execution,),
    )
    receiver, database, events, release, port = _start_receiver(rig, tag, "commit_then_hold")
    try:
        sender = _spawn(rig, "deliver_http", f"lost-ack-{tag}", f"relay-{tag}", port, 1)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not events.exists():
            if sender.process.poll() is not None:
                break
            time.sleep(0.01)
        assert events.exists(), _diagnostics(sender)
        assert events.read_text(encoding="utf-8").strip() == "receiver_committed"
        assert _receiver_counts(database, dedup_id) == (1, 1)
        assert _kill(sender) != 0
        release.write_text("release\n", encoding="utf-8")
        with psycopg.connect(rig.dsn) as connection:
            _execute(
                connection,
                f'UPDATE "{rig.schema}".relay_claim SET expires_at = now() WHERE dedup_id = %s',
                (dedup_id,),
            )
            connection.commit()
        restarted = _spawn(rig, "deliver_http", f"restart-lost-ack-{tag}", f"relay-{tag}", port, 1)
        event = _delivery_event(restarted)
        _finish(restarted)
        delivery = cast(list[dict[str, Any]], event["deliveries"])[0]
        assert delivery["status"] == "DELIVERED"
        assert delivery["replayed"] is True
        assert delivery["recorded"] is True
        assert event["action_handler_calls"] == 0
        ledger_after = _observer(
            rig,
            f'SELECT status, payload FROM "{rig.schema}".request_ledger WHERE execution_id = %s',
            (execution,),
        )
        assert ledger_after == ledger_before
        assert _receiver_counts(database, dedup_id) == (1, 1)
        assert _pairs(
            _observer(
                rig,
                f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
                (dedup_id,),
            )
        ) == {dedup_id: "DELIVERED"}
        _record(
            "external_receiver_lost_ack_restart",
            stable_dedup_id=dedup_id,
            receiver_effects=1,
            receiver_receipts=1,
            retry_ack="replayed",
            outbox="DELIVERED",
            action_handler_calls=0,
        )
    finally:
        release.write_text("release\n", encoding="utf-8")
        _stop_receiver(receiver)


def test_external_receiver_wrong_ack_is_unresolved_then_mismatch_is_refused(rig: Rig) -> None:
    tag = secrets.token_hex(4)
    execution = f"exec-wrong-ack-{tag}"
    dedup_id = _seed(rig, execution)
    ledger_before = _observer(
        rig,
        f'SELECT status, payload FROM "{rig.schema}".request_ledger WHERE execution_id = %s',
        (execution,),
    )
    receiver, database, _, _, port = _start_receiver(rig, tag, "wrong_ack_after_commit")
    try:
        first = _spawn(rig, "deliver_http", f"wrong-ack-{tag}", f"relay-{tag}", port, 1)
        event = _delivery_event(first)
        _finish(first)
        first_delivery = cast(list[dict[str, Any]], event["deliveries"])[0]
        assert first_delivery["status"] == "PENDING_RETRY"
        assert first_delivery["recorded"] is True
        assert event["action_handler_calls"] == 0
        assert _receiver_counts(database, dedup_id) == (1, 1)
        assert _pairs(
            _observer(
                rig,
                f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
                (dedup_id,),
            )
        ) == {dedup_id: "PENDING_RETRY"}
        with psycopg.connect(rig.dsn) as connection:
            _execute(
                connection,
                f'UPDATE "{rig.schema}".relay_claim SET expires_at = now() WHERE dedup_id = %s',
                (dedup_id,),
            )
            connection.commit()
        retry = _spawn(rig, "deliver_http", f"retry-wrong-ack-{tag}", f"relay-{tag}", port, 1)
        retry_event = _delivery_event(retry)
        _finish(retry)
        retry_delivery = cast(list[dict[str, Any]], retry_event["deliveries"])[0]
        assert retry_delivery["status"] == "DELIVERED" and retry_delivery["replayed"] is True
        assert _receiver_counts(database, dedup_id) == (1, 1)
        assert retry_event["action_handler_calls"] == 0

        with psycopg.connect(rig.dsn) as connection:
            row = _execute(
                connection,
                f'SELECT payload FROM "{rig.schema}".outbox WHERE dedup_id = %s',
                (dedup_id,),
            ).fetchone()
            assert row is not None
            document = json.loads(str(row[0]))
            document["payload"]["message"] = "different intent"
            _execute(
                connection,
                f'UPDATE "{rig.schema}".outbox SET payload = %s, '
                "status = 'PENDING' WHERE dedup_id = %s",
                (serialize(document), dedup_id),
            )
            connection.commit()
        with psycopg.connect(rig.dsn) as connection:
            connection.execute(
                cast(
                    LiteralString,
                    f'UPDATE "{rig.schema}".relay_claim SET expires_at = now() WHERE dedup_id = %s',
                ),
                (dedup_id,),
            )
            connection.commit()
        mismatch = _spawn(rig, "deliver_http", f"payload-mismatch-{tag}", f"relay-{tag}", port, 1)
        mismatch_event = _delivery_event(mismatch)
        _finish(mismatch)
        mismatch_delivery = cast(list[dict[str, Any]], mismatch_event["deliveries"])[0]
        assert mismatch_delivery["status"] == "FAILED"
        assert mismatch_event["action_handler_calls"] == 0
        assert "mismatch" in str(mismatch_delivery["detail"])
        assert _receiver_counts(database, dedup_id) == (1, 1)
        assert _pairs(
            _observer(
                rig,
                f'SELECT dedup_id, status FROM "{rig.schema}".outbox WHERE dedup_id = %s',
                (dedup_id,),
            )
        ) == {dedup_id: "FAILED"}
        ledger_after = _observer(
            rig,
            f'SELECT status, payload FROM "{rig.schema}".request_ledger WHERE execution_id = %s',
            (execution,),
        )
        assert ledger_after == ledger_before
        _record(
            "external_receiver_wrong_ack_and_payload_mismatch",
            wrong_ack_effects=1,
            unresolved_outbox="PENDING_RETRY",
            replay_outbox="DELIVERED",
            mismatched_intent="FAILED",
            receiver_effects=1,
            receiver_receipts=1,
        )
    finally:
        _stop_receiver(receiver)
