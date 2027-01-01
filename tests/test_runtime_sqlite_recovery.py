"""SQLite recovery classification on stored data for the replenishment profile.

Every case drives the real composed order profile against a fresh file-backed
SQLite database and observes the file only through independent read-only
connections. After the simulated incident the in-process wiring is discarded
and the file is reopened, then reconciled through the stored scoped ledger,
order row, outbox intent and (for the relay) the receiver's durable receipt.

Each observed state is classified into one of four named outcomes:

- ``not-written``: the attempt returned a confirmed refusal with a durable
  rollback (zero order/ledger/outbox rows, key unconsumed) — retry the same
  key and intent.
- ``committed``: the execution committed and its stored result replays; no
  duplicate row or second intent is created.
- ``needs-retry``: the committed intent was never accepted by the receiver
  (closed port, receiver store empty) — resending the same delivery key is
  safe and sends it once.
- ``needs-stop(reconcile)``: the outcome is ambiguous or conflicting (lost
  commit acknowledgement, lost relay ACK with a receiver row, key misuse,
  unsupported downgrade) — stop retrying blindly and reconcile, or restore
  the host-owned rollback point.

The literal absence of a ledger record is never claimed as a rollback:
``reconcile_composed_order`` reports ``UNKNOWN`` for it. Upgrade coverage
runs the supported additive SQLite migration on a backup copy only and
records the rollback/downgrade limits before irreversible steps.
"""

from __future__ import annotations

import gc
import http.client
import json
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import validate_modules
from codology.actions.binding import Capability, Provider
from codology.actions.ledger import DuplicateRequest, LedgerUnitOfWork
from codology.actions.outbox import OutboxUnitOfWork
from codology.adapters.sqlite.guard_check import ConstraintViolation
from codology.adapters.sqlite.migration_support import MigrationRejected
from codology.adapters.sqlite.relay import SQLiteRelayStore, create_relay_schema
from codology.adapters.sqlite.schema_migration import (
    AddColumn,
    MigrationHost,
    SchemaMigration,
    apply_migration,
    preflight_migration,
    require_binding_version,
)
from codology.adapters.value_codec import StorageProfile
from codology.model.validation import AuthorValidation
from codology.read.mapping import ResourceBinding
from examples.replenishment.action import (
    ORDER_GROUP,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PURCHASE_ORDER_SUBMISSION,
)
from examples.replenishment.binding import (
    ORDER_BINDINGS,
    PROVIDER_NAME,
    PURCHASE_ORDER_BINDING,
    TENANT,
)
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    PURCHASE_ORDER_GROUP,
    REPLENISHMENT_GROUP,
    SUPPLIER,
    WAREHOUSE,
)
from examples.replenishment.order_binding import EFFECT_DEDUP
from examples.replenishment.order_context import (
    create_composed_order_context,
    invoke_composed_order,
)
from examples.replenishment.purchasing_connector import (
    PurchasingConnector,
    reconcile_committed_purchases,
    relay_committed_purchases,
)
from examples.replenishment.recovery import (
    disposition_for_attempt,
    reconcile_composed_order,
)
from examples.replenishment.runtime import OrderReport, place_composed_order
from tests.runtime_sqlite_recovery_support import (
    DENIED_DETAIL,
    ORDER_QUANTITY,
    PRODUCT_ID,
    REQUEST_KEY,
    TRIO_TABLES,
    UNKNOWN_COMMIT_DETAIL,
    LostAckProvider,
    classify_attempt,
    classify_reconcile,
    classify_relay,
    connect_ro,
    effect_rows,
    intent_trio,
    invoke_order,
    ledger_for_key,
    mutate_database,
    outbox_status,
    post_without_receipt,
    prepare_order,
    remote_observation,
    sample_entry,
    sample_envelope,
    schema_of,
    sha256_of,
    single_intent,
    snapshot_database,
    trio_counts,
    unit_plan,
)
from tests.test_purchasing_receiver import (
    _fresh_receiver,  # pyright: ignore[reportPrivateUsage]
    _read_store,  # pyright: ignore[reportPrivateUsage]
    _start,  # pyright: ignore[reportPrivateUsage]
)


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest) -> Iterator[Path]:
    """Keep scratch databases and migration files inside the workspace."""
    name = f"{request.node.name}-{uuid4().hex[:8]}"
    root = (Path(".tmp") / "runtime-sqlite-recovery" / name).resolve()
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_committed_state_is_recovered_after_reopen_and_replays_without_duplicates(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    prepared = prepare_order(database)
    result = invoke_order(prepared, REQUEST_KEY)

    assert result.attempt.code == "COMMITTED"
    assert result.execution is not None and result.execution.deduplicated is False
    assert classify_attempt(result) == "committed"
    execution_id = result.execution.execution_id
    order_id = next(
        change.key
        for change in result.execution.committed
        if change.resource == PURCHASE_ORDER.identity
    )
    committed = snapshot_database(database)
    assert trio_counts(committed) == (1, 1, 1)
    assert committed["outbox"][0][3] == "PENDING"

    # Reopen: discard every in-process object and read the file through fresh connections.
    del prepared, result
    gc.collect()
    assert snapshot_database(database) == committed
    ledger = ledger_for_key(database, REQUEST_KEY)
    assert len(ledger) == 1
    tenant, _principal, action, key, _fingerprint, ledger_execution, _version, status, _payload = (
        ledger[0]
    )
    assert (tenant, action, key, ledger_execution, status) == (
        TENANT,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        REQUEST_KEY,
        execution_id,
        "COMMITTED",
    )
    order = committed["purchase_orders"][0]
    assert order[0] == order_id and order[7] == REQUEST_KEY and order[6] == ORDER_QUANTITY
    intent_id, _dedup_id, raw_document, _intent_status = committed["outbox"][0]
    assert intent_id == f"{execution_id}:{PURCHASE_ORDER_SUBMISSION.identity}"
    document = cast(dict[str, object], json.loads(cast(str, raw_document)))
    assert document["execution_id"] == execution_id
    assert cast(dict[str, object], document["payload"])["local_order_key"] == order_id

    recovered = reconcile_composed_order(database, REQUEST_KEY)
    assert recovered.state == "COMMITTED"
    assert classify_reconcile(recovered) == "committed"
    assert recovered.report == OrderReport(
        order_id=order_id,
        request_key=REQUEST_KEY,
        product_id=PRODUCT_ID,
        quantity=ORDER_QUANTITY,
    )

    # Replay with a fresh context returns the stored result and writes nothing new.
    replay = invoke_order(prepare_order(database), REQUEST_KEY)
    assert replay.attempt.code == "COMMITTED"
    assert classify_attempt(replay) == "committed"
    assert replay.execution is not None and replay.execution.deduplicated is True
    assert replay.execution.execution_id == execution_id
    assert snapshot_database(database) == committed
    assert len(ledger_for_key(database, REQUEST_KEY)) == 1


@pytest.mark.parametrize(
    "table",
    ["request_ledger", "outbox"],
    ids=["ledger-abort", "outbox-abort"],
)
def test_rolled_back_write_is_not_written_after_reopen_and_same_key_commits_once(
    tmp_path: Path, table: str
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    mutate_database(
        database,
        f"CREATE TRIGGER reject_write BEFORE INSERT ON {table} "
        f"BEGIN SELECT RAISE(ABORT, 'recovery injected failure at {table}'); END",
    )
    prepared = prepare_order(database)
    before = snapshot_database(database)
    schema_before = schema_of(database)
    sha_before = sha256_of(database)

    result = invoke_order(prepared, REQUEST_KEY)

    assert result.attempt.code == "DENIED"
    assert result.attempt.detail == DENIED_DETAIL
    assert result.attempt.reason is None
    assert result.execution is None
    assert result.writes == ()
    assert classify_attempt(result) == "not-written"

    # Reopen: the rollback is durable and the request key was never claimed.
    del prepared, result
    gc.collect()
    assert snapshot_database(database) == before
    assert schema_of(database) == schema_before
    assert sha256_of(database) == sha_before
    for name in TRIO_TABLES:
        assert before[name] == ()
    assert ledger_for_key(database, REQUEST_KEY) == ()
    for suffix in ("-journal", "-wal", "-shm"):
        assert not Path(f"{database}{suffix}").exists()

    # Absence alone is not a claimed rollback: reconcile reports UNKNOWN, mints nothing.
    unreconciled = reconcile_composed_order(database, REQUEST_KEY)
    assert unreconciled.state == "UNKNOWN"
    assert unreconciled.report is None
    assert classify_reconcile(unreconciled) == "needs-stop(reconcile)"
    assert snapshot_database(database) == before

    # The key is unconsumed: remove the host trigger and retry the same key once.
    mutate_database(database, "DROP TRIGGER reject_write")
    retry = invoke_order(prepare_order(database), REQUEST_KEY)
    assert retry.attempt.code == "COMMITTED"
    assert classify_attempt(retry) == "committed"
    assert retry.execution is not None and retry.execution.deduplicated is False
    assert trio_counts(snapshot_database(database)) == (1, 1, 1)
    recovered = reconcile_composed_order(database, REQUEST_KEY)
    assert recovered.state == "COMMITTED"
    assert classify_reconcile(recovered) == "committed"


def test_commit_outcome_unknown_needs_reconcile_and_resolves_without_duplicate_order(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    prepared = prepare_order(database)
    fired: list[str] = []
    provider = LostAckProvider(prepared.context.wiring.provider, fired)
    faulty_context = replace(
        prepared.context, wiring=replace(prepared.context.wiring, provider=provider)
    )

    result = invoke_composed_order(
        faulty_context,
        product=prepared.product,
        warehouse=prepared.warehouse,
        supplier=prepared.supplier,
        quantity=prepared.quantity,
        reason=prepared.reason,
        request_key=REQUEST_KEY,
    )

    assert fired == ["after_commit"]
    assert result.attempt.code == "UNKNOWN"
    assert result.attempt.detail == UNKNOWN_COMMIT_DETAIL
    assert result.attempt.reason is None
    assert result.execution is None
    assert disposition_for_attempt(result).state == "UNKNOWN"
    assert classify_attempt(result) == "needs-stop(reconcile)"

    # The physical commit landed even though the caller was told nothing: one
    # trio is durable and no delivery receipt exists yet.
    landed = snapshot_database(database)
    assert trio_counts(landed) == (1, 1, 1)
    assert "effect_delivery" not in landed

    # Reopen: discard the fault provider and its in-memory outcome.
    del prepared, faulty_context, provider, result
    gc.collect()
    assert snapshot_database(database) == landed

    # Reconciling the original key against the stored scoped ledger resolves it.
    recovered = reconcile_composed_order(database, REQUEST_KEY)
    assert recovered.state == "COMMITTED"
    assert classify_reconcile(recovered) == "committed"
    assert recovered.report is not None
    assert recovered.report.order_id == landed["purchase_orders"][0][0]
    assert recovered.report.quantity == ORDER_QUANTITY
    assert recovered.report.product_id == PRODUCT_ID

    # The same key and intent now replay the stored result; no second order.
    replay = invoke_order(prepare_order(database), REQUEST_KEY)
    assert replay.attempt.code == "COMMITTED"
    assert classify_attempt(replay) == "committed"
    assert replay.execution is not None and replay.execution.deduplicated is True
    assert replay.execution.execution_id == ledger_for_key(database, REQUEST_KEY)[0][5]
    assert snapshot_database(database) == landed


def test_relay_lost_ack_needs_reconcile_and_delivers_with_one_receiver_order(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    report = place_composed_order(database, REQUEST_KEY)
    create_relay_schema(database)
    before = intent_trio(database)
    _intent_id, dedup_id, document = single_intent(database)
    assert outbox_status(database) == "PENDING"
    assert effect_rows(database) == []

    receiver = _fresh_receiver(tmp_path, allow_drop_ack=True)
    try:
        with pytest.raises((http.client.HTTPException, ConnectionError)):
            post_without_receipt(receiver.port, receiver.token, dedup_id, document)
        received = _read_store(receiver.database, dedup_id)
        assert len(received) == 1
        receipt_id = cast(str, received[0]["receipt_id"])
        remote_order_id = cast(str, received[0]["remote_order_id"])
        assert received[0]["local_order_key"] == report.order_id
        assert received[0]["request_key"] == REQUEST_KEY
        assert received[0]["quantity"] == ORDER_QUANTITY

        # Sender stayed PENDING with no local receipt: a lost ACK is not "not
        # sent" and not "delivered" — hold and reconcile, never resend blindly.
        assert outbox_status(database) == "PENDING"
        assert effect_rows(database) == []
        assert intent_trio(database) == before
        observation = remote_observation(receiver.port, receiver.token, database)
        assert observation.state == "CONFIRMED"
        assert observation.receipt is not None
        assert observation.receipt.notification_id == receipt_id
        assert classify_relay(outbox_status(database), observation.state) == (
            "needs-stop(reconcile)"
        )
        # The lookup alone records no local receipt.
        assert effect_rows(database) == [] and outbox_status(database) == "PENDING"

        # Reconciliation validates the durable receipt and records DELIVERED.
        connector = PurchasingConnector(
            f"http://127.0.0.1:{receiver.port}", receiver.token, timeout=5.0
        )
        deliveries = reconcile_committed_purchases(database, connector)
        assert len(deliveries) == 1
        delivery = deliveries[0]
        assert (delivery.dedup_id, delivery.status, delivery.recorded, delivery.replayed) == (
            dedup_id,
            "DELIVERED",
            True,
            True,
        )
        assert delivery.detail == receipt_id
        assert outbox_status(database) == "DELIVERED"
        assert effect_rows(database) == [(dedup_id, "DELIVERED", 1, receipt_id)]
        assert intent_trio(database) == before
        reconciled_rows = _read_store(receiver.database, dedup_id)
        assert len(reconciled_rows) == 1
        assert reconciled_rows[0]["receipt_id"] == receipt_id
        assert reconciled_rows[0]["remote_order_id"] == remote_order_id
        assert classify_relay(outbox_status(database), "CONFIRMED") == "committed"

        # Terminal across reopen: a later pass sends nothing and the receiver
        # still holds the one order for this delivery key.
        del connector, deliveries, delivery, reconciled_rows, observation
        gc.collect()
        assert effect_rows(database) == [(dedup_id, "DELIVERED", 1, receipt_id)]
        reopened = PurchasingConnector(
            f"http://127.0.0.1:{receiver.port}", receiver.token, timeout=5.0
        )
        assert reconcile_committed_purchases(database, reopened) == ()
        assert len(_read_store(receiver.database, dedup_id)) == 1
        assert intent_trio(database) == before
    finally:
        receiver.stop()


def test_relay_not_sent_retries_and_sends_exactly_once(tmp_path: Path) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    report = place_composed_order(database, REQUEST_KEY)
    create_relay_schema(database)
    before = intent_trio(database)
    _intent_id, dedup_id, _document = single_intent(database)

    receiver = _fresh_receiver(tmp_path)
    remote_database, dead_port, token = receiver.database, receiver.port, receiver.token
    receiver.stop()
    assert _read_store(remote_database, dedup_id) == []

    dead = PurchasingConnector(f"http://127.0.0.1:{dead_port}", token, timeout=2.0)
    refused = relay_committed_purchases(database, dead)

    assert len(refused) == 1
    first = refused[0]
    assert (first.dedup_id, first.status, first.recorded) == (dedup_id, "PENDING_RETRY", True)
    # Nothing reached the receiver and no local row was added.
    assert _read_store(remote_database, dedup_id) == []
    assert outbox_status(database) == "PENDING_RETRY"
    assert [(row[0], row[1]) for row in effect_rows(database)] == [(dedup_id, "PENDING_RETRY")]
    assert intent_trio(database) == before
    assert classify_relay(outbox_status(database), "ABSENT") == "needs-retry"

    restarted = _start(tmp_path / "receiver-back", remote_database, token)
    try:
        live = PurchasingConnector(
            f"http://127.0.0.1:{restarted.port}", restarted.token, timeout=5.0
        )
        message = SQLiteRelayStore(database).committed_messages()[0]
        observation = live.classify_remote(message)
        assert observation.state == "ABSENT"
        assert observation.receipt is None
        # The reconcile pass confirms absence, then sends the same document once.
        delivered = reconcile_committed_purchases(database, live)
        assert len(delivered) == 1
        delivery = delivered[0]
        assert (delivery.dedup_id, delivery.status, delivery.recorded, delivery.replayed) == (
            dedup_id,
            "DELIVERED",
            True,
            False,
        )
        rows = _read_store(restarted.database, dedup_id)
        assert len(rows) == 1
        assert rows[0]["local_order_key"] == report.order_id
        assert rows[0]["request_key"] == REQUEST_KEY
        assert rows[0]["quantity"] == ORDER_QUANTITY
        receipt_id = cast(str, rows[0]["receipt_id"])
        assert delivery.detail == receipt_id
        assert outbox_status(database) == "DELIVERED"
        assert effect_rows(database) == [(dedup_id, "DELIVERED", 2, receipt_id)]
        assert intent_trio(database) == before
        assert classify_relay(outbox_status(database), "CONFIRMED") == "committed"

        # Terminal: a second pass sends nothing and the receiver holds one order.
        assert reconcile_committed_purchases(database, live) == ()
        assert len(_read_store(restarted.database, dedup_id)) == 1
        assert intent_trio(database) == before
    finally:
        restarted.stop()


def _upgraded_order_bindings() -> tuple[ResourceBinding, ...]:
    """The order mapping with the additive nullable column on purchase_orders."""
    return (
        *ORDER_BINDINGS[:3],
        replace(
            PURCHASE_ORDER_BINDING,
            columns=(*PURCHASE_ORDER_BINDING.columns, "source_reference"),
        ),
    )


def _migration_host(root: Path, database: Path, validation: AuthorValidation) -> MigrationHost:
    return MigrationHost(
        database=database,
        rollback_point=root / "rollback.sqlite3",
        scratch_root=root / "scratch",
        validation=validation,
        provider=Provider(
            PROVIDER_NAME,
            "sqlite",
            frozenset({Capability.ATOMIC_TRANSACTION, Capability.OUTBOX}),
            EFFECT_DEDUP,
        ),
        backend=StorageProfile.SQLITE,
        adopt_unmarked_source=True,
        expected_counts={
            WAREHOUSE.identity: 1,
            SUPPLIER.identity: 1,
            PRODUCT.identity: 2,
            PURCHASE_ORDER.identity: 1,
        },
    )


def test_additive_upgrade_on_backup_copy_preserves_data_and_keeps_original_untouched(
    tmp_path: Path,
) -> None:
    root = tmp_path / "upgrade"
    original = create_fixture_database(root / "original.sqlite3")
    report_before = place_composed_order(original, REQUEST_KEY)
    original_sha = sha256_of(original)
    original_snapshot = snapshot_database(original)
    assert trio_counts(original_snapshot) == (1, 1, 1)

    copy = root / "upgrade-copy.sqlite3"
    shutil.copy2(original, copy)
    assert sha256_of(copy) == original_sha
    before = snapshot_database(copy)
    schema_before = schema_of(copy)

    validation = validate_modules(REPLENISHMENT_GROUP, PURCHASE_ORDER_GROUP, ORDER_GROUP)
    assert validation.ok, validation.diagnostics
    host = _migration_host(root, copy, validation)
    upgraded = _upgraded_order_bindings()
    plan = SchemaMigration(
        name="replenishment.additive-source-reference",
        from_version="inventory-v1",
        to_version="inventory-v2",
        before=ORDER_BINDINGS,
        after=upgraded,
        additions=(AddColumn(PURCHASE_ORDER.identity, "source_reference", "TEXT"),),
    )

    # Rollback limits recorded before any irreversible step: the migration
    # facade owns no automatic schema downgrade, erases no history and rewrites
    # no committed record; the only rollback is restoring the host-owned
    # rollback point file, which does not exist until apply starts.
    assert not host.rollback_point.exists()
    preflight = preflight_migration(plan, host)
    assert preflight.ok, preflight.diagnostics
    assert preflight.source is not None and preflight.rehearsed is not None
    assert preflight.source.digest == preflight.rehearsed.digest
    assert preflight.source.counts == preflight.rehearsed.counts
    assert preflight.shadow is not None and preflight.shadow.is_file()
    # Preflight is rehearsal only: copy, original and rollback point untouched.
    assert snapshot_database(copy) == before and schema_of(copy) == schema_before
    assert sha256_of(copy) == original_sha
    assert sha256_of(original) == original_sha and snapshot_database(original) == original_snapshot
    assert not host.rollback_point.exists()

    applied = apply_migration(plan, host, preflight)
    assert applied.from_version == "inventory-v1"
    assert applied.to_version == "inventory-v2"
    assert applied.applied.digest == preflight.rehearsed.digest
    assert applied.rollback_point == host.rollback_point.resolve()
    assert applied.rollback_point.is_file()
    # The rollback point is the pre-upgrade copy, row for row.
    assert snapshot_database(applied.rollback_point) == before
    assert schema_of(applied.rollback_point) == schema_before

    after = snapshot_database(copy)
    for name in ("warehouses", "suppliers", "products", "request_ledger", "outbox"):
        assert after[name] == before[name]
    assert after["purchase_orders"] == tuple((*row, None) for row in before["purchase_orders"])
    assert "codology_schema_version" in after
    with closing(connect_ro(copy)) as connection:
        columns = {
            str(row[1]): row for row in connection.execute("PRAGMA table_info(purchase_orders)")
        }
        assert columns["source_reference"][3] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        marker = connection.execute(
            "SELECT schema_version FROM codology_schema_version WHERE name = 'schema'"
        ).fetchone()
        assert marker == ("inventory-v2",)
    # The original stays byte-identical through preflight and apply on the copy.
    assert sha256_of(original) == original_sha
    assert snapshot_database(original) == original_snapshot
    for suffix in ("-journal", "-wal", "-shm"):
        assert not Path(f"{copy}{suffix}").exists()

    # The upgraded schema is readable and writable through the runtime.
    assert require_binding_version(host, upgraded, "inventory-v2").ok
    stale = require_binding_version(host, upgraded, "inventory-v1")
    assert not stale.ok
    assert "schema_version_drift" in {item.code for item in stale.diagnostics}
    recovered = reconcile_composed_order(copy, REQUEST_KEY)
    assert recovered.state == "COMMITTED"
    assert classify_reconcile(recovered) == "committed"
    assert recovered.report == report_before
    new_result = invoke_order(prepare_order(copy), "runtime-recovery-upgraded-2")
    assert new_result.attempt.code == "COMMITTED"
    assert classify_attempt(new_result) == "committed"
    assert trio_counts(snapshot_database(copy)) == (2, 2, 2)
    assert ledger_for_key(copy, "runtime-recovery-upgraded-2")[0][7] == "COMMITTED"
    with closing(sqlite3.connect(copy)) as connection:
        connection.execute(
            "UPDATE purchase_orders SET source_reference = ? WHERE id = ?",
            ("recovery-note", report_before.order_id),
        )
        connection.commit()
    with closing(connect_ro(copy)) as connection:
        note = connection.execute(
            "SELECT source_reference FROM purchase_orders WHERE id = ?",
            (report_before.order_id,),
        ).fetchone()
    assert note == ("recovery-note",)

    # Downgrade is unsupported by the facade: the reversed declaration is
    # refused before any write (needs-stop), and re-applying the forward plan
    # to an already-upgraded file is refused as schema drift. The named
    # handling is to stop and restore the host-owned rollback point
    # out-of-band into a new file, never to rewind the live file in place.
    before_downgrade = snapshot_database(copy)
    before_downgrade_sha = sha256_of(copy)
    backward = SchemaMigration(
        name="replenishment.remove-source-reference",
        from_version="inventory-v2",
        to_version="inventory-v1",
        before=upgraded,
        after=ORDER_BINDINGS,
    )
    refused_downgrade = preflight_migration(backward, host)
    assert not refused_downgrade.ok
    assert "field_set_changed" in {item.code for item in refused_downgrade.diagnostics}
    assert snapshot_database(copy) == before_downgrade
    assert sha256_of(copy) == before_downgrade_sha
    with pytest.raises(MigrationRejected) as reapply:
        apply_migration(plan, host, preflight)
    assert "schema_drift" in {item.code for item in reapply.value.diagnostics}
    assert snapshot_database(copy) == before_downgrade

    restored = root / "restored.sqlite3"
    with (
        closing(sqlite3.connect(host.rollback_point)) as source_connection,
        closing(sqlite3.connect(restored)) as target_connection,
    ):
        source_connection.backup(target_connection)
    assert snapshot_database(restored) == before
    assert schema_of(restored) == schema_before
    assert sha256_of(original) == original_sha
    assert snapshot_database(original) == original_snapshot


def test_ledger_claim_maps_only_a_real_key_violation_to_duplicate_request(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    context = create_composed_order_context(database)
    unit = cast(LedgerUnitOfWork, context.wiring.provider.begin(unit_plan()))
    try:
        unit.record(sample_entry("runtime-recovery-f1", "execution-1"))
        with pytest.raises(DuplicateRequest):
            unit.record(sample_entry("runtime-recovery-f1", "execution-2"))
    finally:
        unit.rollback()
        unit.close()
    assert ledger_for_key(database, "runtime-recovery-f1") == ()


def test_host_constraint_rejection_on_ledger_is_not_a_duplicate_request(tmp_path: Path) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    mutate_database(
        database,
        "CREATE TRIGGER reject_ledger BEFORE INSERT ON request_ledger "
        "BEGIN SELECT RAISE(ABORT, 'host rejected the ledger claim'); END",
    )
    context = create_composed_order_context(database)
    unit = cast(LedgerUnitOfWork, context.wiring.provider.begin(unit_plan()))
    try:
        with pytest.raises(ConstraintViolation):
            unit.record(sample_entry("runtime-recovery-f1", "execution-1"))
    finally:
        unit.rollback()
        unit.close()
    assert ledger_for_key(database, "runtime-recovery-f1") == ()


def test_outbox_constraint_rejection_is_a_typed_violation_not_a_driver_error(
    tmp_path: Path,
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    mutate_database(
        database,
        "CREATE TRIGGER reject_outbox BEFORE INSERT ON outbox "
        "BEGIN SELECT RAISE(ABORT, 'host rejected the outbox intent'); END",
    )
    context = create_composed_order_context(database)
    unit = cast(OutboxUnitOfWork, context.wiring.provider.begin(unit_plan()))
    try:
        with pytest.raises(ConstraintViolation):
            unit.record_effect(sample_envelope())
    finally:
        unit.rollback()
        unit.close()
    with closing(connect_ro(database)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM outbox").fetchone() == (0,)
