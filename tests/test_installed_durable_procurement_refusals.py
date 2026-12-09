"""Installed-candidate Procurement refusal, replay and reauth matrix."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from typing import cast

from durable_workflows_candidate_support import (
    PROC_APPROVAL_BUDGET,
    PROC_APPROVAL_ORDER,
    PROC_TENANT,
    _child,
    _Installed,
    proc_seed,
    record_case,
)
from durable_workflows_observers import (
    proc_observe,
    proc_parent_set_ceiling,
)


def test_procurement_refusals_standard(installed: _Installed) -> None:
    # Wrong operation pin.
    work, locator, _s = proc_seed(installed, "standard", "proc-pin", {"operation_ref": "op-pin-1"})
    try:
        before = proc_observe(work, "standard")
        result = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"pin": "wrong", "request_key": "pin-1"},
            locator=locator,
        )
        assert result["is_error"] is True and proc_observe(work, "standard") == before
        record_case(
            "procurement",
            "standard",
            "pin_wrong",
            {"is_error": True, "unchanged": True},
            {"is_error": result["is_error"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # Missing settlement amount: the host cannot derive amount_minor.
    work, locator, _s = proc_seed(
        installed, "standard", "proc-noamt", {"settlement": None, "operation_ref": "op-noamt-1"}
    )
    try:
        result = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "noamt-1"},
            locator=locator,
        )
        assert result["is_error"] is True
        after = proc_observe(work, "standard")
        assert after["order"] == ("PENDING_APPROVAL", None, None, 1) and after["ledger"] == []
        record_case(
            "procurement",
            "standard",
            "missing_settlement",
            {"is_error": True, "order": ("PENDING_APPROVAL", None, None, 1)},
            {"is_error": result["is_error"], "order": after["order"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # Stale Budget locator: budget revision advances after issuance.
    work, locator, _s = proc_seed(
        installed, "standard", "proc-stale", {"operation_ref": "op-stale-1"}
    )
    try:
        with closing(sqlite3.connect(work / "business.sqlite3")) as c:
            c.execute(
                "UPDATE budgets SET version = version + 1 WHERE tenant = ? AND id = 'B-1'",
                (PROC_TENANT,),
            )
            c.commit()
        result = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "stale-1"},
            locator=locator,
        )
        assert result["is_error"] is True
        after = proc_observe(work, "standard")
        assert (
            after["budget"] == (100_000, 0, None, None, None, None, None, 2)
            and after["ledger"] == []
        )
        record_case(
            "procurement",
            "standard",
            "stale_budget_locator",
            {"is_error": True, "budget_revision": 2},
            {"is_error": result["is_error"], "budget": after["budget"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # Revoked Budget field-write at the invoke gate.
    work, locator, _s = proc_seed(
        installed, "standard", "proc-revoke", {"operation_ref": "op-revoke-1"}
    )
    try:
        before = proc_observe(work, "standard")
        result = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"revoke_write": True, "request_key": "revoke-1"},
            locator=locator,
        )
        assert result["is_error"] is True and proc_observe(work, "standard") == before
        record_case(
            "procurement",
            "standard",
            "revoked_field_write_fast",
            {"is_error": True, "unchanged": True},
            {"is_error": result["is_error"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_procurement_pending_replay(installed: _Installed) -> None:
    work, locator, _s = proc_seed(
        installed,
        "standard",
        "proc-replay",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": "op-replay-1"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "replay-1"},
            locator=locator,
        )
        assert pending_invoke["status"] == "AWAITING_APPROVAL"
        execution_id = str(pending_invoke["execution_id"])
        pending = proc_observe(work, "standard")
        second = _child(
            installed, "procurement", "issue", "standard", work, {"operation_ref": "op-replay-2"}
        )
        replay = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "replay-1"},
            locator=str(second["locator"]),
        )
        assert replay["status"] == "AWAITING_APPROVAL" and replay["execution_id"] == execution_id
        different = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "replay-1", "reason": "a different reason"},
            locator=str(second["locator"]),
        )
        assert different["is_error"] is True
        assert proc_observe(work, "standard") == pending
        record_case(
            "procurement",
            "standard",
            "pending_replay_same_and_other_intent",
            {"same": "AWAITING_APPROVAL", "other_error": True, "unchanged": True},
            {
                "same_status": replay["status"],
                "same_execution": replay["execution_id"] == execution_id,
                "other_error": different["is_error"],
            },
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_procurement_commit_adjacent_revoke_at_resume(installed: _Installed) -> None:
    work, locator, _s = proc_seed(
        installed,
        "standard",
        "proc-revoke-resume",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": "op-rr-1"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "rr-1"},
            locator=locator,
        )
        execution_id = str(pending_invoke["execution_id"])
        pending = proc_observe(work, "standard")
        denied = _child(
            installed,
            "procurement",
            "decide_resume",
            "standard",
            work,
            {"decision": "approve", "resume_hook": "revoke_derived_once"},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], denied["events"])
        assert cast(dict[str, object], cast(dict[str, object], events[-1]["resume"])["body"]) == {
            "execution_id": execution_id,
            "status": "DENIED",
        }  # type: ignore[attr-defined]
        assert proc_observe(work, "standard") == pending
        committed = _child(
            installed,
            "procurement",
            "decide_resume",
            "standard",
            work,
            {"decision": "none", "regrant_derived": True},
            execution_id=execution_id,
        )
        events2 = cast(list[dict[str, object]], committed["events"])
        assert cast(dict[str, object], cast(dict[str, object], events2[-1]["resume"])["body"]) == {
            "execution_id": execution_id,
            "status": "COMMITTED",
        }  # type: ignore[attr-defined]
        after = proc_observe(work, "standard")
        assert after["order"] == PROC_APPROVAL_ORDER and after["budget"] == PROC_APPROVAL_BUDGET
        record_case(
            "procurement",
            "standard",
            "commit_adjacent_revoke_at_resume",
            {"first": "DENIED", "pending_unchanged": True, "final_order": PROC_APPROVAL_ORDER},
            {"first": "DENIED", "order": after["order"], "budget": after["budget"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_procurement_changed_closure_and_wrong_storage(installed: _Installed) -> None:
    work, locator, _s = proc_seed(
        installed,
        "standard",
        "proc-closure",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": "op-closure-1"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "closure-1"},
            locator=locator,
        )
        execution_id = str(pending_invoke["execution_id"])
        pending = proc_observe(work, "standard")
        root_digest = cast(dict[str, str], pending["closure_roots"])["closure-1"]
        blob = work / "closure" / "blobs" / root_digest.removeprefix("sha256:")
        with blob.open("ab") as stream:
            stream.write(b"tampered")
        result = _child(
            installed,
            "procurement",
            "decide_resume",
            "standard",
            work,
            {"decision": "approve"},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], result["events"])
        assert cast(dict[str, object], events[-1]["resume"])["is_error"] is True  # type: ignore[attr-defined]
        assert proc_observe(work, "standard") == pending
        record_case(
            "procurement",
            "standard",
            "changed_closure_refuses_resume",
            {"resume_error": True, "unchanged": True},
            {"is_error": cast(dict[str, object], events[-1]["resume"])["is_error"]},
        )  # type: ignore[attr-defined]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    work, locator, _s = proc_seed(
        installed,
        "standard",
        "proc-wrongdb",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": "op-wrongdb-1"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "wrongdb-1"},
            locator=locator,
        )
        execution_id = str(pending_invoke["execution_id"])
        pending = proc_observe(work, "standard")
        other = work / "other.sqlite3"
        shutil.copyfile(work / "business.sqlite3", other)
        result = _child(
            installed,
            "procurement",
            "decide_resume",
            "standard",
            work,
            {"decision": "approve", "gate_database": str(other)},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], result["events"])
        assert cast(dict[str, object], events[-1]["resume"])["is_error"] is True  # type: ignore[attr-defined]
        assert proc_observe(work, "standard") == pending
        record_case(
            "procurement",
            "standard",
            "wrong_storage_gate",
            {"resume_error": True, "unchanged": True},
            {"is_error": cast(dict[str, object], events[-1]["resume"])["is_error"]},
        )  # type: ignore[attr-defined]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_procurement_freshness_reapproval_at_resume(installed: _Installed) -> None:
    work, locator, _s = proc_seed(
        installed,
        "standard",
        "proc-fresh",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": "op-fresh-1"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "fresh-1"},
            locator=locator,
        )
        execution_id = str(pending_invoke["execution_id"])
        proc_parent_set_ceiling(work, "standard", 150_000)
        result = _child(
            installed,
            "procurement",
            "decide_resume",
            "standard",
            work,
            {"decision": "approve", "second_cycle": True},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], result["events"])
        statuses = [
            cast(
                dict[str, object],
                cast(dict[str, object], e.get("resume", e.get("resume2", {})))["body"],
            ).get("status")
            for e in events
            if "resume" in e or "resume2" in e
        ]  # type: ignore[attr-defined]
        assert statuses == ["AWAITING_APPROVAL", "COMMITTED"], statuses
        after = proc_observe(work, "standard")
        assert after["order"] == PROC_APPROVAL_ORDER
        assert after["budget"] == (100_000, 120_000, 30_000, "BL-1", 3, 150_000, 120_000, 2)
        assert after["limit"] == ("B-1", 150_000, 3)
        record_case(
            "procurement",
            "standard",
            "live_freshness_reapproval",
            {
                "statuses": ["AWAITING_APPROVAL", "COMMITTED"],
                "budget": (100_000, 120_000, 30_000, "BL-1", 3, 150_000, 120_000, 2),
            },
            {"statuses": statuses, "budget": after["budget"], "limit": after["limit"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_procurement_committed_resume_replay_and_revoked_approver(installed: _Installed) -> None:
    work, locator, _s = proc_seed(
        installed,
        "standard",
        "proc-replay2",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": "op-replay2-1"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "replay2-1"},
            locator=locator,
        )
        execution_id = str(pending_invoke["execution_id"])
        result = _child(
            installed,
            "procurement",
            "decide_resume",
            "standard",
            work,
            {"decision": "approve", "resume_replay": True},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], result["events"])
        bodies = [
            cast(dict[str, object], cast(dict[str, object], e[k])["body"])
            for e in events
            for k in ("resume", "resume_replay")
            if k in e
        ]  # type: ignore[attr-defined]
        assert [b.get("status") for b in bodies] == ["COMMITTED", "COMMITTED"]
        settled = proc_observe(work, "standard")
        assert settled["order"] == PROC_APPROVAL_ORDER
        record_case(
            "procurement",
            "standard",
            "committed_resume_replay_no_rerun",
            {"statuses": ["COMMITTED", "COMMITTED"]},
            {"statuses": [b.get("status") for b in bodies], "order": settled["order"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
    work, locator, _s = proc_seed(
        installed,
        "standard",
        "proc-aprevoke",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": "op-aprevoke-1"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"request_key": "aprevoke-1"},
            locator=locator,
        )
        execution_id = str(pending_invoke["execution_id"])
        result = _child(
            installed,
            "procurement",
            "decide_resume",
            "standard",
            work,
            {"decision": "approve", "revoke_approver_first": True},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], result["events"])
        first = cast(dict[str, object], events[0]["revoked_approver_decide"])  # type: ignore[attr-defined]
        assert first.get("decide_error") is True, first
        after = proc_observe(work, "standard")
        assert after["order"] == PROC_APPROVAL_ORDER
        record_case(
            "procurement",
            "standard",
            "revoked_approver_then_regrant",
            {"first_decide_error": True, "final_order": PROC_APPROVAL_ORDER},
            {"first": first, "order": after["order"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
