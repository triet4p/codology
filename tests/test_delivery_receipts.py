"""Committed-intent delivery to a real receiver on the installed candidate.

The parent is the lab operator and independent observer. Business commits
and relay sends run in fresh children of the installed candidate over a
byte-pinned conditional-approval application; the receiver is a separate
process-role writing its own database file. Verdicts come only from
read-only literals in the two databases. Faults sit at the receiver's named
``before_write`` / ``after_write`` barriers; no sleep decides an outcome.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from delivery_receipt_support import (
    ACTION_IDENTITY,
    ACTION_VERSION,
    CASES,
    EFFECT_IDENTITY,
    EFFECT_VERSION,
    ORDER_ONE_AMOUNT,
    ORDER_TWO_AMOUNT,
    TENANT,
    backup_db,
    business_observe,
    commit_of,
    deliveries_of,
    receiver_observe,
    record_case,
    run_delivery_child_pid,
    sha256_file,
    single_outbox_row,
    stage_delivery_app,
)
from pending_restart_support import PINNED_REVISION, CandidatePair, Provisioned, pair_facts

REQUEST_ONE = "tenant-a:alice:approve:PO-1:001"
REQUEST_TWO = "tenant-a:alice:approve:PO-2:001"


@pytest.fixture(autouse=True, scope="session")
def _write_delivery_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_DELIVERY_RECEIPT_REPORT")
    if report_path:
        payload = {
            "pinned_revision": PINNED_REVISION,
            "effect_action": f"{ACTION_IDENTITY}@{ACTION_VERSION}",
            "effect_identity": f"{EFFECT_IDENTITY}@{EFFECT_VERSION}",
            "receiver": "separate_sqlite_database_file",
            "claims": CASES,
        }
        Path(report_path).write_text(
            json.dumps(payload, sort_keys=True, indent=1) + "\n", encoding="utf-8"
        )


@pytest.fixture
def work_root(tmp_path: Path) -> Path:
    root = tmp_path / "delivery-receipts"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _world(
    pair: CandidatePair, root: Path, name: str, *, seed_second: bool = False
) -> tuple[Path, Path, Path, dict[str, str]]:
    world = root / name
    world.mkdir(parents=True)
    app = world / "app"
    digests = stage_delivery_app(app)
    return app, world / "business.sqlite3", world / "receiver.sqlite3", digests


def _seed_commit(
    pair: CandidatePair,
    app: Path,
    business: Path,
    receiver: Path,
    *,
    order: str = "PO-1",
    seed_second: bool = False,
) -> tuple[int, dict[str, object]]:
    pid, report = run_delivery_child_pid(
        pair,
        app,
        "seed_commit",
        business=business,
        receiver=receiver,
        order=order,
        seed_second=seed_second,
    )
    commit = commit_of(report)
    assert commit["code"] == "COMMITTED", report
    assert isinstance(commit["execution_id"], str) and commit["execution_id"], report
    return pid, report


def _ledger_row(observed: dict[str, object], request_key: str) -> tuple[object, ...]:
    rows = [
        row for row in cast(list[tuple[object, ...]], observed["ledger"]) if row[3] == request_key
    ]
    assert len(rows) == 1, observed["ledger"]
    return rows[0]


def test_happy_delivery_writes_one_notification_and_one_receipt(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    pair = provisioned_pair.pairs["baseline"]
    app, business, receiver, digests = _world(pair, work_root, "happy")
    pid_commit, seeded = _seed_commit(pair, app, business, receiver)
    execution_id = str(commit_of(seeded)["execution_id"])

    before = business_observe(business)
    assert _ledger_row(before, REQUEST_ONE) == (
        TENANT,
        "alice",
        ACTION_IDENTITY,
        REQUEST_ONE,
        execution_id,
        "COMMITTED",
    ), before["ledger"]
    outbox_id, dedup_id, outbox_status = single_outbox_row(before)
    assert (outbox_status, str(outbox_id)) == ("PENDING", f"{execution_id}:{EFFECT_IDENTITY}")
    assert before["effect_delivery"] == []
    assert before["orders"] == [("PO-1", "APPROVED", ORDER_ONE_AMOUNT, 2)]
    assert before["budgets"] == [("B-1", 1_000_000, ORDER_ONE_AMOUNT, 2)]
    assert receiver_observe(receiver)["notifications"] == []
    assert receiver_observe(receiver)["inbox"] == []

    pid_relay, relayed = run_delivery_child_pid(
        pair, app, "relay", business=business, receiver=receiver, execution_id=execution_id
    )
    assert deliveries_of(relayed) == [
        {
            "id": f"{execution_id}:{EFFECT_IDENTITY}",
            "dedup_id": dedup_id,
            "status": "DELIVERED",
            "replayed": False,
            "recorded": True,
            "detail": f"notice:{dedup_id}",
        }
    ], relayed
    states = cast(list[dict[str, object]], relayed.get("effect_states") or [])
    assert states == [
        {
            "id": f"{execution_id}:{EFFECT_IDENTITY}",
            "dedup_id": dedup_id,
            "status": "DELIVERED",
            "attempts": 1,
            "detail": f"notice:{dedup_id}",
        }
    ], relayed

    after = business_observe(business)
    assert after["outbox"] == [(f"{execution_id}:{EFFECT_IDENTITY}", dedup_id, "DELIVERED")]
    assert after["effect_delivery"] == [
        (f"{execution_id}:{EFFECT_IDENTITY}", dedup_id, "DELIVERED", 1, f"notice:{dedup_id}")
    ]
    assert after["ledger"] == before["ledger"]
    received = receiver_observe(receiver)
    assert received["notifications"] == [
        {
            "id": f"notice:{dedup_id}",
            "dedup_id": dedup_id,
            "action_identity": ACTION_IDENTITY,
            "action_version": ACTION_VERSION,
            "effect_identity": EFFECT_IDENTITY,
            "effect_version": EFFECT_VERSION,
            "execution_id": execution_id,
            "approved_amount": ORDER_ONE_AMOUNT,
            "order_key": "PO-1",
        }
    ], received
    assert received["inbox"] == [(dedup_id, f"notice:{dedup_id}")]

    record_case(
        "happy_delivery_one_notification_one_receipt",
        fault_barrier="none",
        child_pids={"commit": pid_commit, "relay": pid_relay},
        execution_id=execution_id,
        request_key=REQUEST_ONE,
        dedup_id=dedup_id,
        outbox_id=str(outbox_id),
        ledger_rows=1,
        notifications=1,
        dedup_receipts=1,
        effect_status="DELIVERED",
        stage_digests=digests,
        candidate=pair_facts(pair),
        wheel_digest=provisioned_pair.wheel_digest,
        build_digests=list(provisioned_pair.build_digests),
    )


def test_transient_before_write_then_redrive_after_restart_delivers_once(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    pair = provisioned_pair.pairs["baseline"]
    app, business, receiver, digests = _world(pair, work_root, "transient")
    pid_commit, seeded = _seed_commit(pair, app, business, receiver)
    execution_id = str(commit_of(seeded)["execution_id"])
    _, dedup_id, _ = single_outbox_row(business_observe(business))

    pid_failed, failed = run_delivery_child_pid(
        pair,
        app,
        "relay",
        business=business,
        receiver=receiver,
        fault="before_write",
        execution_id=execution_id,
    )
    assert deliveries_of(failed) == [
        {
            "id": f"{execution_id}:{EFFECT_IDENTITY}",
            "dedup_id": dedup_id,
            "status": "PENDING_RETRY",
            "replayed": False,
            "recorded": True,
            "detail": "receiver unavailable before write",
        }
    ], failed
    pending = business_observe(business)
    assert pending["outbox"] == [(f"{execution_id}:{EFFECT_IDENTITY}", dedup_id, "PENDING_RETRY")]
    assert pending["effect_delivery"] == [
        (
            f"{execution_id}:{EFFECT_IDENTITY}",
            dedup_id,
            "PENDING_RETRY",
            1,
            "receiver unavailable before write",
        )
    ]
    assert receiver_observe(receiver)["notifications"] == []
    assert receiver_observe(receiver)["inbox"] == []

    pid_redrive, redriven = run_delivery_child_pid(
        pair, app, "relay", business=business, receiver=receiver, execution_id=execution_id
    )
    assert deliveries_of(redriven)[0]["status"] == "DELIVERED", redriven
    assert deliveries_of(redriven)[0]["replayed"] is False, redriven

    after = business_observe(business)
    assert after["effect_delivery"] == [
        (f"{execution_id}:{EFFECT_IDENTITY}", dedup_id, "DELIVERED", 2, f"notice:{dedup_id}")
    ]
    assert after["ledger"] == pending["ledger"]
    received = receiver_observe(receiver)
    assert len(cast(list[object], received["notifications"])) == 1, received
    assert received["inbox"] == [(dedup_id, f"notice:{dedup_id}")]

    record_case(
        "transient_before_write_redrive_after_restart",
        fault_barrier="before_write",
        child_pids={"commit": pid_commit, "failed_relay": pid_failed, "redrive": pid_redrive},
        execution_id=execution_id,
        request_key=REQUEST_ONE,
        dedup_id=dedup_id,
        failed_status="PENDING_RETRY",
        notifications_after_failure=0,
        notifications_after_redrive=1,
        dedup_receipts=1,
        effect_status="DELIVERED",
        attempts=2,
        ledger_rows=1,
        stage_digests=digests,
        candidate=pair_facts(pair),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_lost_ack_after_receiver_commit_redelivers_duplicate_without_second_effect(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    pair = provisioned_pair.pairs["baseline"]
    app, business, receiver, digests = _world(pair, work_root, "lost-ack")
    pid_commit, seeded = _seed_commit(pair, app, business, receiver)
    execution_id = str(commit_of(seeded)["execution_id"])
    _, dedup_id, _ = single_outbox_row(business_observe(business))

    pid_lost, lost = run_delivery_child_pid(
        pair,
        app,
        "relay",
        business=business,
        receiver=receiver,
        fault="after_write",
        execution_id=execution_id,
    )
    assert deliveries_of(lost) == [
        {
            "id": f"{execution_id}:{EFFECT_IDENTITY}",
            "dedup_id": dedup_id,
            "status": "PENDING_RETRY",
            "replayed": False,
            "recorded": True,
            "detail": "acknowledgement lost after durable write",
        }
    ], lost
    # The receiver committed before the acknowledgement was lost.
    received_first = receiver_observe(receiver)
    assert len(cast(list[object], received_first["notifications"])) == 1, received_first
    assert received_first["inbox"] == [(dedup_id, f"notice:{dedup_id}")]
    business_before_redelivery = business_observe(business)

    pid_redrive, redriven = run_delivery_child_pid(
        pair, app, "relay", business=business, receiver=receiver, execution_id=execution_id
    )
    assert deliveries_of(redriven) == [
        {
            "id": f"{execution_id}:{EFFECT_IDENTITY}",
            "dedup_id": dedup_id,
            "status": "DELIVERED",
            "replayed": True,
            "recorded": True,
            "detail": f"notice:{dedup_id}",
        }
    ], redriven

    after = business_observe(business)
    assert after["ledger"] == business_before_redelivery["ledger"]
    assert after["orders"] == business_before_redelivery["orders"]
    assert after["budgets"] == business_before_redelivery["budgets"]
    assert len(cast(list[object], after["ledger"])) == 1
    assert after["effect_delivery"] == [
        (
            f"{execution_id}:{EFFECT_IDENTITY}",
            dedup_id,
            "DELIVERED",
            2,
            f"notice:{dedup_id}",
        )
    ]
    received_after = receiver_observe(receiver)
    assert received_after["notifications"] == received_first["notifications"]
    assert received_after["inbox"] == [(dedup_id, f"notice:{dedup_id}")]

    record_case(
        "lost_ack_redelivery_returns_duplicate_receipt",
        fault_barrier="after_write",
        child_pids={"commit": pid_commit, "lost_ack_relay": pid_lost, "redrive": pid_redrive},
        execution_id=execution_id,
        request_key=REQUEST_ONE,
        dedup_id=dedup_id,
        first_status="PENDING_RETRY",
        notifications_after_receiver_commit=1,
        redelivery_replayed=True,
        notifications_after_redelivery=1,
        ledger_rows=1,
        action_rerun=False,
        stage_digests=digests,
        candidate=pair_facts(pair),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_restore_before_send_dedups_by_existing_receipt(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    pair = provisioned_pair.pairs["baseline"]
    app, business, receiver, digests = _world(pair, work_root, "restore-dedup")
    pid_commit, seeded = _seed_commit(pair, app, business, receiver)
    execution_id = str(commit_of(seeded)["execution_id"])
    pre_send = business_observe(business)
    _, dedup_id, _ = single_outbox_row(pre_send)
    assert pre_send["effect_delivery"] == []

    backup = work_root / "restore-dedup-backup" / "business.sqlite3"
    backup_db(business, backup)

    pid_send, sent = run_delivery_child_pid(
        pair, app, "relay", business=business, receiver=receiver, execution_id=execution_id
    )
    assert deliveries_of(sent)[0]["status"] == "DELIVERED", sent
    received_first = receiver_observe(receiver)
    assert len(cast(list[object], received_first["notifications"])) == 1

    restored_dir = work_root / "restore-dedup-restored"
    restored_dir.mkdir(parents=True)
    restored_business = restored_dir / "business.sqlite3"
    shutil.copy2(backup, restored_business)
    assert sha256_file(restored_business) == sha256_file(backup)
    restored_pre_send = business_observe(restored_business)
    assert restored_pre_send == pre_send, (restored_pre_send, pre_send)

    pid_redrive, redriven = run_delivery_child_pid(
        pair,
        app,
        "relay",
        business=restored_business,
        receiver=receiver,
        execution_id=execution_id,
    )
    assert deliveries_of(redriven) == [
        {
            "id": f"{execution_id}:{EFFECT_IDENTITY}",
            "dedup_id": dedup_id,
            "status": "DELIVERED",
            "replayed": True,
            "recorded": True,
            "detail": f"notice:{dedup_id}",
        }
    ], redriven

    restored_after = business_observe(restored_business)
    assert len(cast(list[object], restored_after["ledger"])) == 1
    assert restored_after["ledger"] == pre_send["ledger"]
    assert restored_after["effect_delivery"] == [
        (f"{execution_id}:{EFFECT_IDENTITY}", dedup_id, "DELIVERED", 1, f"notice:{dedup_id}")
    ]
    received_after = receiver_observe(receiver)
    assert received_after["notifications"] == received_first["notifications"]
    assert received_after["inbox"] == [(dedup_id, f"notice:{dedup_id}")]

    record_case(
        "restore_before_send_dedups_by_receipt",
        fault_barrier="restore_business_to_pre_send_backup",
        backup_method="sqlite_backup_api",
        child_pids={"commit": pid_commit, "first_send": pid_send, "redrive": pid_redrive},
        execution_id=execution_id,
        request_key=REQUEST_ONE,
        dedup_id=dedup_id,
        dedup_stable_across_restore=True,
        notifications=1,
        dedup_receipts=1,
        redrive_replayed=True,
        ledger_rows=1,
        stage_digests=digests,
        candidate=pair_facts(pair),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_missing_receipt_quarantines_intent_other_intent_delivers(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    pair = provisioned_pair.pairs["baseline"]
    app, business, receiver, digests = _world(pair, work_root, "quarantine", seed_second=True)
    pid_commit, seeded = _seed_commit(pair, app, business, receiver, seed_second=True)
    execution_id_one = str(commit_of(seeded)["execution_id"])
    pre_send = business_observe(business)
    rows_one = [
        row
        for row in cast(list[tuple[object, ...]], pre_send["outbox"])
        if str(row[0]).startswith(execution_id_one)
    ]
    assert len(rows_one) == 1, pre_send["outbox"]
    dedup_one = str(rows_one[0][1])
    assert pre_send["orders"] == [
        ("PO-1", "APPROVED", ORDER_ONE_AMOUNT, 2),
        ("PO-2", "PENDING", ORDER_TWO_AMOUNT, 1),
    ]

    backup = work_root / "quarantine-backup" / "business.sqlite3"
    backup_db(business, backup)

    pid_send, sent = run_delivery_child_pid(
        pair, app, "relay", business=business, receiver=receiver, execution_id=execution_id_one
    )
    assert deliveries_of(sent)[0]["dedup_id"] == dedup_one, sent
    assert len(cast(list[object], receiver_observe(receiver)["notifications"])) == 1

    # Operator turn: the receipt is missing/unknown, so the intent is
    # quarantined for this destination instead of being resent blind.
    lost_receiver = work_root / "quarantine" / "receiver-lost.sqlite3"
    receiver.rename(lost_receiver)
    assert not receiver.exists()
    restored_dir = work_root / "quarantine-restored"
    restored_dir.mkdir(parents=True)
    restored_business = restored_dir / "business.sqlite3"
    shutil.copy2(backup, restored_business)
    restored = business_observe(restored_business)
    assert restored["outbox"] == pre_send["outbox"]
    quarantine_record = {
        "dedup_id": dedup_one,
        "execution_id": execution_id_one,
        "reason": "receipt_missing_or_unknown_after_restore_before_send",
        "action": "do_not_resend_quarantined_intent",
    }
    record_path = work_root / "quarantine" / "quarantine.json"
    record_path.write_text(json.dumps(quarantine_record, sort_keys=True, indent=1) + "\n", "utf-8")
    assert json.loads(record_path.read_text("utf-8")) == quarantine_record

    pid_second_commit, second = run_delivery_child_pid(
        pair, app, "commit", business=restored_business, receiver=receiver, order="PO-2"
    )
    execution_id_two = str(commit_of(second)["execution_id"])
    assert commit_of(second)["code"] == "COMMITTED", second
    mid = business_observe(restored_business)
    rows_two = [
        row
        for row in cast(list[tuple[object, ...]], mid["outbox"])
        if str(row[0]).startswith(execution_id_two)
    ]
    assert len(rows_two) == 1, mid["outbox"]
    dedup_two = str(rows_two[0][1])
    assert dedup_two != dedup_one

    pid_relay, relayed = run_delivery_child_pid(
        pair,
        app,
        "relay",
        business=restored_business,
        receiver=receiver,
        execution_id=execution_id_two,
        quarantine_dedup=dedup_one,
    )
    assert relayed.get("quarantined_dedup_id") == dedup_one, relayed
    assert deliveries_of(relayed) == [
        {
            "id": f"{execution_id_two}:{EFFECT_IDENTITY}",
            "dedup_id": dedup_two,
            "status": "DELIVERED",
            "replayed": False,
            "recorded": True,
            "detail": f"notice:{dedup_two}",
        }
    ], relayed

    after = business_observe(restored_business)
    outbox_by_dedup = {
        str(row[1]): str(row[2]) for row in cast(list[tuple[object, ...]], after["outbox"])
    }
    assert outbox_by_dedup == {dedup_one: "PENDING", dedup_two: "DELIVERED"}, after["outbox"]
    assert after["effect_delivery"] == [
        (f"{execution_id_two}:{EFFECT_IDENTITY}", dedup_two, "DELIVERED", 1, f"notice:{dedup_two}")
    ]
    assert len(cast(list[object], after["ledger"])) == 2
    assert after["orders"] == [
        ("PO-1", "APPROVED", ORDER_ONE_AMOUNT, 2),
        ("PO-2", "APPROVED", ORDER_TWO_AMOUNT, 2),
    ]
    assert after["budgets"] == [("B-1", 1_000_000, ORDER_ONE_AMOUNT + ORDER_TWO_AMOUNT, 3)]
    received = receiver_observe(receiver)
    notifications = cast(list[dict[str, object]], received["notifications"])
    assert len(notifications) == 1 and notifications[0]["dedup_id"] == dedup_two, received
    assert notifications[0]["order_key"] == "PO-2"
    assert notifications[0]["approved_amount"] == ORDER_TWO_AMOUNT
    assert received["inbox"] == [(dedup_two, f"notice:{dedup_two}")]

    record_case(
        "missing_receipt_quarantines_intent_other_delivers",
        fault_barrier="receiver_receipt_missing_after_restore_before_send",
        backup_method="sqlite_backup_api",
        child_pids={
            "commit": pid_commit,
            "first_send": pid_send,
            "second_commit": pid_second_commit,
            "relay_other": pid_relay,
        },
        quarantined=quarantine_record,
        quarantined_status="PENDING",
        other_dedup_id=dedup_two,
        other_execution_id=execution_id_two,
        other_status="DELIVERED",
        notifications_in_new_receiver=1,
        blind_resend_of_quarantined=False,
        ledger_rows=2,
        stage_digests=digests,
        candidate=pair_facts(pair),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_effect_read_gate_authorized_and_relay_authority_boundary(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    pair = provisioned_pair.pairs["baseline"]
    app, business, receiver, digests = _world(pair, work_root, "grants")
    pid_commit, seeded = _seed_commit(pair, app, business, receiver)
    execution_id = str(commit_of(seeded)["execution_id"])
    _, dedup_id, _ = single_outbox_row(business_observe(business))
    pid_relay, relayed = run_delivery_child_pid(
        pair, app, "relay", business=business, receiver=receiver, execution_id=execution_id
    )
    assert deliveries_of(relayed)[0]["status"] == "DELIVERED", relayed

    pid_reader, reader_report = run_delivery_child_pid(
        pair,
        app,
        "effect_status",
        business=business,
        receiver=receiver,
        execution_id=execution_id,
        principal_choice="reader",
    )
    assert reader_report.get("denied") is False, reader_report
    assert cast(list[dict[str, object]], reader_report.get("effect_states") or []) == [
        {
            "id": f"{execution_id}:{EFFECT_IDENTITY}",
            "dedup_id": dedup_id,
            "status": "DELIVERED",
            "attempts": 1,
            "detail": f"notice:{dedup_id}",
        }
    ], reader_report

    before_denied = business_observe(business)
    pid_outsider, outsider_report = run_delivery_child_pid(
        pair,
        app,
        "effect_status",
        business=business,
        receiver=receiver,
        execution_id=execution_id,
        principal_choice="outsider",
    )
    assert outsider_report.get("denied") is True, outsider_report
    assert outsider_report.get("error_type") == "EffectReadDenied", outsider_report
    pid_requester, requester_report = run_delivery_child_pid(
        pair,
        app,
        "effect_status",
        business=business,
        receiver=receiver,
        execution_id=execution_id,
        principal_choice="requester",
    )
    assert requester_report.get("denied") is True, requester_report
    assert requester_report.get("error_type") == "EffectReadDenied", requester_report
    assert business_observe(business) == before_denied

    record_case(
        "effect_read_gate_authorized_reads_only",
        child_pids={
            "commit": pid_commit,
            "relay": pid_relay,
            "reader": pid_reader,
            "outsider_denied": pid_outsider,
            "requester_denied": pid_requester,
        },
        execution_id=execution_id,
        request_key=REQUEST_ONE,
        dedup_id=dedup_id,
        reader_status="DELIVERED",
        outsider_error="EffectReadDenied",
        requester_without_effect_read_error="EffectReadDenied",
        state_unchanged_after_denied_reads=True,
        stage_digests=digests,
        candidate=pair_facts(pair),
        wheel_digest=provisioned_pair.wheel_digest,
    )
    record_case(
        "relay_redrive_principal_grant",
        verdict="blocked",
        reason="locked_relay_entry_takes_store_and_receiver_only_no_principal_gate",
        relay_authority="operator_role_procedure_only",
        child_pids={"relay": pid_relay},
        execution_id=execution_id,
        dedup_id=dedup_id,
    )
