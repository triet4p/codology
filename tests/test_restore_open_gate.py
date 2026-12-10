"""Open-after-restore gate on the installed candidate pair (FIELD remap).

The parent acts as lab host-operator: after every writer child has
exited it takes a consistent backup through the SQLite backup API
(never a live file copy), restores the backup artifacts into a fresh
scratch root, attaches the *live* authority/trust stores, and lets an
independent read-only observer compare the restored anchor against the
stop-point anchor before any write is opened. Corrupt artifacts and a
pre-cutover anchor mismatch quarantine the lane: no child is opened on
the quarantined copy and the live originals stay byte-identical.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from durable_workflows_observers import proc_observe, proc_record
from pending_restart_support import (
    PINNED_REVISION,
    Provisioned,
    pair_facts,
    run_child,
    sealed_revision,
)
from restore_open_support import (
    APPROVAL_BUDGET,
    APPROVAL_LIMIT,
    APPROVAL_ORDER,
    APPROVE_IDENTITY,
    APPROVER,
    CASES,
    FAST_BUDGET,
    FAST_LIMIT,
    FAST_ORDER,
    ISSUER_B_HOST,
    PROC_SCOPE,
    PROC_TENANT,
    RESOLVER_B_HOST,
    anchor_diff,
    anchor_observe,
    approver_grant_present,
    assert_pending_snapshot,
    attach_live_inputs,
    backup_file_hashes,
    closure_files,
    decide_resume_child,
    live_file_hashes,
    pending_rows,
    pending_world,
    record_case,
    registry_rows,
    reply_events,
    restore_backup,
    resume_body,
    resume_reply,
    ro_connect,
    seed_locator,
    sha256_file,
    take_backup,
)

from codology.adapters.sqlite.storage import StorageBoundProvider
from codology.host.authority.keys import HostKeyRegistry, HostKeyRegistryError
from codology.host.authority.store import AuthorityStore
from codology.read.typed_object import KeyEntry
from conformance.field_fixture import field_provider
from examples.atomic_approval.wiring import BUDGET_KEY


@pytest.fixture(autouse=True, scope="session")
def _write_restore_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_RESTORE_OPEN_REPORT")
    if report_path:
        payload = {
            "pinned_revision": PINNED_REVISION,
            "domain": "procurement_finance",
            "layout": "field",
            "library_domain": "library",
            "library_layouts": ["standard", "remapped"],
            "claims": CASES,
        }
        Path(report_path).write_text(
            json.dumps(payload, sort_keys=True, indent=1) + "\n", encoding="utf-8"
        )


@pytest.fixture
def work_root(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "restore-open"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_restore_reopens_pending_exactly(provisioned_pair: Provisioned, work_root: Path) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    extended = provisioned_pair.pairs["extended"]
    work = work_root / "happy-live"
    work.mkdir(parents=True)
    pids, locator, execution_id, request_key = pending_world(
        baseline, work, operation_ref="op-restore-happy", request_key="restore-happy-1"
    )
    assert_pending_snapshot(work)
    sealed = sealed_revision(work)
    assert sealed == baseline.revision, sealed
    record_before = proc_record(work, locator, RESOLVER_B_HOST)
    assert record_before["audience"] == RESOLVER_B_HOST, record_before
    assert record_before["issuer"] == ISSUER_B_HOST, record_before
    assert record_before["key"] == "B-1", record_before
    anchor_live = anchor_observe(work, locator)
    assert anchor_live["integrity"] == {
        "business.sqlite3": "ok",
        "durable-locators.sqlite3": "ok",
    }, anchor_live["integrity"]
    assert anchor_live["foreign_key_check"] == {
        "business.sqlite3": [],
        "durable-locators.sqlite3": [],
    }, anchor_live["foreign_key_check"]
    live_hashes_at_stop = live_file_hashes(work)

    backup_dir = work_root / "happy-backup"
    take_backup(work, backup_dir)
    backup_hashes = backup_file_hashes(backup_dir)
    scratch = work_root / "happy-scratch"
    restore_backup(backup_dir, scratch)
    scratch_hashes = live_file_hashes(scratch)
    assert scratch_hashes["business.sqlite3"] == backup_hashes["business.sqlite3"]
    assert scratch_hashes["durable-locators.sqlite3"] == (backup_hashes["durable-locators.sqlite3"])
    assert scratch_hashes["closure"] == backup_hashes["closure"]
    attach_live_inputs(work, scratch)

    anchor_restored = anchor_observe(scratch, locator)
    assert anchor_diff(anchor_live, anchor_restored) == [], anchor_diff(
        anchor_live, anchor_restored
    )
    assert pending_rows(scratch) == [
        {
            "request_key": request_key,
            "execution_id": execution_id,
            "status": "AWAITING_APPROVAL",
            "sealed_revision": baseline.revision,
            "closure_root_digest": baseline.wheel_digest,
        }
    ], pending_rows(scratch)
    assert proc_record(scratch, locator, RESOLVER_B_HOST) == record_before

    pids["restored_resume"], resumed = decide_resume_child(
        extended, scratch, execution_id, {"decision": "approve"}
    )
    assert resume_body(resume_reply(resumed)["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, resumed
    committed = proc_observe(scratch, "field")
    assert committed["order"] == APPROVAL_ORDER, committed
    assert committed["budget"] == APPROVAL_BUDGET, committed
    assert committed["limit"] == APPROVAL_LIMIT, committed
    ledger = cast(list[tuple[object, ...]], committed["ledger"])
    assert len(ledger) == 1 and ledger[0][3] == request_key and ledger[0][4] == "COMMITTED", (
        committed
    )
    assert live_file_hashes(work) == live_hashes_at_stop

    pids["restored_replay"], replayed = decide_resume_child(
        baseline, scratch, execution_id, {"decision": "none"}
    )
    assert resume_body(resume_reply(replayed)["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, replayed
    assert proc_observe(scratch, "field") == committed

    record_case(
        "restore_reopens_exact_pending",
        stop_barrier="writers_stopped_before_backup",
        backup_method="sqlite_backup_api",
        child_pids=pids,
        sealed_revision=sealed,
        closure_root_digest=baseline.wheel_digest,
        locator_record=record_before,
        anchor_diff_fields=[],
        anchor_field_groups=[
            "backup_artifact_file_sha256",
            "closure_files",
            "tables_business",
            "tables_locators",
            "integrity",
            "foreign_key_check",
            "snapshot",
            "registry",
            "pending",
            "locator_record",
            "enrollment",
        ],
        execution_id=execution_id,
        request_key=request_key,
        ledger_rows=1,
        handler_delta_inferred=1,
        live_originals_byte_identical_after_scratch_resume=True,
        create_candidate=pair_facts(baseline),
        resume_candidate=pair_facts(extended),
        build_digests=list(provisioned_pair.build_digests),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_corrupt_backup_and_closure_quarantine(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    work = work_root / "corrupt-live"
    work.mkdir(parents=True)
    _pids, locator, execution_id, request_key = pending_world(
        baseline, work, operation_ref="op-restore-corrupt", request_key="restore-corrupt-1"
    )
    assert_pending_snapshot(work)
    anchor_live = anchor_observe(work, locator)
    live_hashes = live_file_hashes(work)

    backup_dir = work_root / "corrupt-backup"
    take_backup(work, backup_dir)
    recorded = backup_file_hashes(backup_dir)

    # Variant 1: tampered business backup (ledger status rewritten).
    with closing(sqlite3.connect(backup_dir / "business.sqlite3")) as connection:
        connection.execute(
            "UPDATE ledger_entry SET status = 'COMMITTED' WHERE request_key = ?",
            (request_key,),
        )
        connection.commit()
    scratch_business = work_root / "corrupt-business-scratch"
    restore_backup(backup_dir, scratch_business)
    attach_live_inputs(work, scratch_business)
    diff_business = anchor_diff(anchor_live, anchor_observe(scratch_business, locator))
    assert diff_business, "tampered business backup must mismatch the anchor"
    assert any("tables_business" in path or "snapshot" in path for path in diff_business), (
        diff_business
    )
    assert sha256_file(scratch_business / "business.sqlite3") != recorded["business.sqlite3"]

    # Variant 2: tampered closure blob in a fresh backup artifact copy.
    backup_dir2 = work_root / "corrupt-backup-2"
    take_backup(work, backup_dir2)
    recorded2 = backup_file_hashes(backup_dir2)
    recorded_closure = cast(dict[str, str], recorded2["closure"])
    assert recorded_closure, "sealed pending must retain closure blobs"
    victim_rel = sorted(recorded_closure)[0]
    victim = backup_dir2 / "closure" / victim_rel
    content = bytearray(victim.read_bytes())
    assert content
    content[0] ^= 0xFF
    victim.write_bytes(bytes(content))
    scratch_closure = work_root / "corrupt-closure-scratch"
    restore_backup(backup_dir2, scratch_closure)
    attach_live_inputs(work, scratch_closure)
    diff_closure = anchor_diff(anchor_live, anchor_observe(scratch_closure, locator))
    assert diff_closure, "tampered closure must mismatch the anchor"
    assert any("closure_files" in path for path in diff_closure), diff_closure
    assert closure_files(scratch_closure)[victim_rel] != recorded_closure[victim_rel]

    # Quarantine: no child was opened on either corrupt copy; live intact.
    assert live_file_hashes(work) == live_hashes
    assert_pending_snapshot(work)
    assert sealed_revision(work) == baseline.revision

    record_case(
        "corrupt_backup_and_closure_quarantine",
        stop_barrier="writers_stopped_before_backup",
        backup_method="sqlite_backup_api",
        quarantine_reasons={
            "business_backup": "ledger_status_tampered_anchor_mismatch",
            "closure_blob": "closure_file_digest_mismatch",
        },
        anchor_diff_fields_business=diff_business,
        anchor_diff_fields_closure=diff_closure,
        tampered_closure_file=victim_rel,
        opened_on_corrupt_copy=False,
        live_originals_byte_identical=True,
        execution_id=execution_id,
        request_key=request_key,
        pending_status="AWAITING_APPROVAL",
        candidate=pair_facts(baseline),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_revoke_after_anchor_refuses_until_regrant(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    extended = provisioned_pair.pairs["extended"]
    work = work_root / "revoke-live"
    work.mkdir(parents=True)
    _pids, locator, execution_id, request_key = pending_world(
        baseline, work, operation_ref="op-restore-revoke", request_key="restore-revoke-1"
    )
    anchor_live = anchor_observe(work, locator)
    assert anchor_live["approver_grant_present"] is True, anchor_live

    backup_dir = work_root / "revoke-backup"
    take_backup(work, backup_dir)
    scratch = work_root / "revoke-scratch"
    restore_backup(backup_dir, scratch)

    # Named barrier: operator revokes the approver grant in the LIVE
    # authority after the anchor; the restored copy attaches live state.
    authority = AuthorityStore(work / "authority.sqlite3")
    authority.revoke_permission(
        APPROVER,
        PROC_TENANT,
        "approval",
        APPROVE_IDENTITY,
        "approve",
        PROC_SCOPE,
        actor="operator",
    )
    assert approver_grant_present(work / "authority.sqlite3") is False
    attach_live_inputs(work, scratch)

    anchor_revoked = anchor_observe(scratch, locator)
    for field in (
        "closure_files",
        "tables_business",
        "tables_locators",
        "integrity",
        "foreign_key_check",
        "snapshot",
        "registry",
        "pending",
        "enrollment",
    ):
        assert anchor_revoked[field] == anchor_live[field], field
    assert anchor_revoked["approver_grant_present"] is False
    assert anchor_revoked["tables_authority"] != anchor_live["tables_authority"]

    before_refused = proc_observe(scratch, "field")
    _pid, refused = decide_resume_child(extended, scratch, execution_id, {"decision": "approve"})
    decide_event = reply_events(refused)[0]
    assert decide_event["decide"]["decide_error"] is True, refused  # type: ignore[index]
    assert proc_observe(scratch, "field") == before_refused
    assert pending_rows(scratch)[0]["status"] == "AWAITING_APPROVAL"

    # Operator regrants in the live store; re-attach, then one commit.
    authority.grant_permission(
        APPROVER,
        PROC_TENANT,
        "approval",
        APPROVE_IDENTITY,
        "approve",
        PROC_SCOPE,
        actor="operator",
    )
    assert approver_grant_present(work / "authority.sqlite3") is True
    attach_live_inputs(work, scratch)
    _pid2, resumed = decide_resume_child(extended, scratch, execution_id, {"decision": "approve"})
    assert resume_body(resume_reply(resumed)["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, resumed
    committed = proc_observe(scratch, "field")
    assert committed["order"] == APPROVAL_ORDER, committed
    assert committed["budget"] == APPROVAL_BUDGET, committed
    ledger = cast(list[tuple[object, ...]], committed["ledger"])
    assert len(ledger) == 1 and ledger[0][3] == request_key and ledger[0][4] == "COMMITTED", (
        committed
    )
    pids_extra = {"refused_decide": _pid, "regranted_resume": _pid2}

    record_case(
        "revoke_after_anchor_refuses_then_regrant_commits",
        stop_barrier="writers_stopped_before_backup",
        fault_barrier="revoke_after_anchor_in_live_authority",
        backup_method="sqlite_backup_api",
        live_inputs="authority_and_trust_attached_live_never_restored",
        approver_grant_at_anchor=True,
        approver_grant_after_revoke=False,
        approver_grant_after_regrant=True,
        refused_decide_error=True,
        pending_preserved_after_refusal=True,
        child_pids=pids_extra,
        execution_id=execution_id,
        request_key=request_key,
        ledger_rows=1,
        handler_delta_inferred=1,
        create_candidate=pair_facts(baseline),
        resume_candidate=pair_facts(extended),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_retired_and_purged_keys_survive_restore(
    provisioned_pair: Provisioned, work_root: Path
) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    work = work_root / "registry-live"
    work.mkdir(parents=True)
    seed_pid, locator = seed_locator(
        baseline, work, {"settlement": 40_000, "operation_ref": "op-restore-registry"}
    )

    # Parent-side operator fixture seeding, before the stop point: two
    # spare budget rows whose keys are retired / purged through the real
    # registry API on the live database.
    database = work / "business.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        for spare in ("B-2", "B-3"):
            connection.execute(
                "INSERT INTO budget_doc (budget_key, tenant_id, scope_id, ceiling_minor, "
                "reserved_minor, avail_after_minor, avail_src_key, avail_src_rev, "
                "avail_ceiling_minor, avail_reserved_minor, rev) "
                "VALUES (?, ?, ?, 50000, 0, NULL, NULL, NULL, NULL, NULL, 1)",
                (spare, PROC_TENANT, PROC_SCOPE),
            )
        connection.commit()
    registry = HostKeyRegistry(cast(StorageBoundProvider, field_provider(database)), (BUDGET_KEY,))
    retired_entry = KeyEntry(BUDGET_KEY, PROC_TENANT, "B-2")
    purged_entry = KeyEntry(BUDGET_KEY, PROC_TENANT, "B-3")
    registry.issue(retired_entry)
    registry.retire(retired_entry, expected_revision=1)
    registry.issue(purged_entry)
    registry.retire(purged_entry, expected_revision=1)
    registry.purge(purged_entry)
    assert registry.permits(BUDGET_KEY, PROC_TENANT, "B-1") is True
    assert registry.permits(BUDGET_KEY, PROC_TENANT, "B-2") is False
    assert registry.permits(BUDGET_KEY, PROC_TENANT, "B-3") is False

    expected_registry = [
        (BUDGET_KEY.identity, PROC_TENANT, "B-1", "active"),
        (BUDGET_KEY.identity, PROC_TENANT, "B-2", "retired"),
        (BUDGET_KEY.identity, PROC_TENANT, "B-3", "purged"),
    ]
    assert [tuple(r) for r in registry_rows(work)] == expected_registry
    with closing(ro_connect(database)) as connection:
        budget_rows = connection.execute(
            "SELECT budget_key, ceiling_minor, reserved_minor, rev FROM budget_doc "
            "WHERE tenant_id = ? ORDER BY budget_key",
            (PROC_TENANT,),
        ).fetchall()
    assert [tuple(r) for r in budget_rows] == [
        ("B-1", 100_000, 0, 1),
        ("B-2", 50_000, 0, 2),
        ("PO-1", 100_000, 0, 7),
    ], budget_rows

    anchor_live = anchor_observe(work, locator, audience="budget-resolver")
    backup_dir = work_root / "registry-backup"
    take_backup(work, backup_dir)
    scratch = work_root / "registry-scratch"
    restore_backup(backup_dir, scratch)
    attach_live_inputs(work, scratch)
    anchor_restored = anchor_observe(scratch, locator, audience="budget-resolver")
    assert anchor_diff(anchor_live, anchor_restored) == [], anchor_diff(
        anchor_live, anchor_restored
    )

    restored_registry = HostKeyRegistry(
        cast(StorageBoundProvider, field_provider(scratch / "business.sqlite3")),
        (BUDGET_KEY,),
    )
    assert restored_registry.permits(BUDGET_KEY, PROC_TENANT, "B-1") is True, (
        "active key must stay authorized"
    )
    assert restored_registry.permits(BUDGET_KEY, PROC_TENANT, "B-2") is False
    assert restored_registry.permits(BUDGET_KEY, PROC_TENANT, "B-3") is False
    assert restored_registry.is_retired(BUDGET_KEY, PROC_TENANT, "B-2") is True
    for entry in (retired_entry, purged_entry):
        try:
            restored_registry.issue(entry)
        except HostKeyRegistryError as error:
            assert "cannot be issued again" in str(error), error
        else:
            raise AssertionError(f"retired/purged key reissued: {entry.key}")

    # The active key still opens writes on the restored copy (fast path).
    invoke_pid, invoked = run_child(
        baseline,
        "invoke",
        scratch,
        {"request_key": "restore-registry-fast-1", "reason": "budget confirmed"},
        locator=locator,
    )
    assert invoked["status"] == "COMMITTED", invoked
    restored = proc_observe(scratch, "field")
    assert restored["order"] == FAST_ORDER, restored
    assert restored["budget"] == FAST_BUDGET, restored
    assert restored["limit"] == FAST_LIMIT, restored

    record_case(
        "retired_and_purged_keys_not_reissued",
        stop_barrier="writers_stopped_before_backup",
        fault_barrier="retire_purge_before_stop_on_live_registry",
        backup_method="sqlite_backup_api",
        seed_pid=seed_pid,
        invoke_pid=invoke_pid,
        registry_rows=expected_registry,
        budget_rows=[list(r) for r in budget_rows],
        permits_after_restore={"B-1": True, "B-2": False, "B-3": False},
        reissue_refused=["B-2", "B-3"],
        anchor_diff_fields=[],
        candidate=pair_facts(baseline),
        wheel_digest=provisioned_pair.wheel_digest,
    )


def test_pre_cutover_backup_is_not_current(provisioned_pair: Provisioned, work_root: Path) -> None:
    baseline = provisioned_pair.pairs["baseline"]
    extended = provisioned_pair.pairs["extended"]
    work = work_root / "precut-live"
    work.mkdir(parents=True)
    _pids, locator, execution_id, request_key = pending_world(
        baseline, work, operation_ref="op-restore-precut", request_key="restore-precut-1"
    )
    anchor_pre = anchor_observe(work, locator)
    backup_dir = work_root / "precut-backup"
    take_backup(work, backup_dir)

    # Cutover commit happens on the live originals afterwards.
    _pid, resumed = decide_resume_child(extended, work, execution_id, {"decision": "approve"})
    assert resume_body(resume_reply(resumed)["resume"]) == {
        "execution_id": execution_id,
        "status": "COMMITTED",
    }, resumed
    live_now = proc_observe(work, "field")
    assert live_now["order"] == APPROVAL_ORDER, live_now
    anchor_live_now = anchor_observe(work, locator)
    live_hashes_now = live_file_hashes(work)

    # Opening the pre-cutover backup as the current database must
    # quarantine: its anchor no longer matches the live ledger head.
    scratch = work_root / "precut-scratch"
    restore_backup(backup_dir, scratch)
    attach_live_inputs(work, scratch)
    anchor_pre_restored = anchor_observe(scratch, locator)
    assert anchor_diff(anchor_pre, anchor_pre_restored) == [], anchor_diff(
        anchor_pre, anchor_pre_restored
    )
    diff_vs_live = anchor_diff(anchor_live_now, anchor_pre_restored)
    assert diff_vs_live, "pre-cutover anchor must diverge from the live head"
    assert any("pending" in path for path in diff_vs_live), diff_vs_live
    assert any("snapshot.ledger" in path for path in diff_vs_live), diff_vs_live
    assert any("tables_business" in path for path in diff_vs_live), diff_vs_live

    # No write was opened on the pre-cutover copy; live history intact.
    assert pending_rows(scratch)[0]["status"] == "AWAITING_APPROVAL"
    assert live_file_hashes(work) == live_hashes_now
    live_after = proc_observe(work, "field")
    assert live_after["order"] == APPROVAL_ORDER, live_after
    ledger = cast(list[tuple[object, ...]], live_after["ledger"])
    assert len(ledger) == 1 and ledger[0][4] == "COMMITTED", live_after

    record_case(
        "pre_cutover_backup_not_rollback",
        stop_barrier="writers_stopped_before_backup",
        backup_method="sqlite_backup_api",
        quarantine_reason="pre_cutover_anchor_vs_live_head_mismatch",
        anchor_diff_fields_vs_live=diff_vs_live,
        pre_cutover_backup_self_consistent=True,
        opened_for_write_on_pre_cutover=False,
        live_head_status="COMMITTED",
        live_originals_byte_identical=True,
        execution_id=execution_id,
        request_key=request_key,
        create_candidate=pair_facts(baseline),
        resume_candidate=pair_facts(extended),
        wheel_digest=provisioned_pair.wheel_digest,
    )
