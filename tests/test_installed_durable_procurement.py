"""Installed-candidate Procurement fast/approval happy and deny matrix."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import shutil
from typing import cast

import pytest
from durable_workflows_candidate_support import (
    EXPECTED_ROOT_DIGEST,
    LAYOUTS,
    PROC_APPROVAL_BUDGET,
    PROC_APPROVAL_ORDER,
    PROC_FAST_BUDGET,
    PROC_FAST_ORDER,
    PROC_PIN_REFERENCE,
    PROC_RESOLVER_B_HOST,
    PROC_RESOLVER_HOST,
    PROC_SEED_BUDGET,
    PROC_SEED_ORDER,
    _child,
    _Installed,
    _sha256,
    proc_seed,
    record_case,
)
from durable_workflows_observers import (
    proc_observe,
    proc_record,
)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_procurement_fast_restart_happy(installed: _Installed, layout: str) -> None:
    work, locator, seed = proc_seed(
        installed, layout, "proc-fast", {"operation_ref": f"op-fast-{layout}"}
    )
    try:
        before = proc_observe(work, layout)
        assert (
            before["order"] == PROC_SEED_ORDER
            and before["budget"] == PROC_SEED_BUDGET
            and before["ledger"] == []
        )
        record = proc_record(work, locator, PROC_RESOLVER_HOST)
        assert (
            record["key"] == "B-1"
            and record["observed_revision"] == 1
            and record["pin_reference"] == PROC_PIN_REFERENCE
        )
        result = _child(
            installed,
            "procurement",
            "invoke",
            layout,
            work,
            {"request_key": f"fast-{layout}"},
            locator=locator,
        )
        assert result["status"] == "COMMITTED" and result["pid"] != seed["pid"]
        after = proc_observe(work, layout)
        assert after["order"] == PROC_FAST_ORDER and after["budget"] == PROC_FAST_BUDGET
        assert after["limit"] == ("B-1", 100_000, 1) and after["other_tenant"] == (
            "PENDING_APPROVAL",
            7,
        )
        assert after["outbox_tables"] == []
        ledger = cast(list[tuple[object, ...]], after["ledger"])
        assert len(ledger) == 1 and ledger[0][4] == "COMMITTED" and ledger[0][3] == f"fast-{layout}"
        record_case(
            "procurement",
            layout,
            "fast_happy_restart",
            {"order": PROC_FAST_ORDER, "budget": PROC_FAST_BUDGET},
            {"order": after["order"], "budget": after["budget"], "record": record},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_procurement_fast_cross_host(installed: _Installed, layout: str) -> None:
    work, locator, _seed = proc_seed(
        installed, layout, "proc-cross", {"resolver": "b", "operation_ref": f"op-cross-{layout}"}
    )
    try:
        before = proc_observe(work, layout)
        record = proc_record(work, locator, PROC_RESOLVER_B_HOST)
        assert record["audience"] == PROC_RESOLVER_B_HOST
        wrong = _child(
            installed,
            "procurement",
            "invoke",
            layout,
            work,
            {"resolver": "a", "request_key": f"cross-a-{layout}"},
            locator=locator,
        )
        assert wrong["is_error"] is True
        unenrolled = _child(
            installed,
            "procurement",
            "invoke",
            layout,
            work,
            {"resolver": "unenrolled", "request_key": f"cross-unenrolled-{layout}"},
            locator=locator,
        )
        assert unenrolled["is_error"] is True
        assert proc_observe(work, layout) == before
        result = _child(
            installed,
            "procurement",
            "invoke",
            layout,
            work,
            {"resolver": "b", "request_key": f"cross-{layout}"},
            locator=locator,
        )
        assert result["status"] == "COMMITTED"
        after = proc_observe(work, layout)
        assert after["order"] == PROC_FAST_ORDER and after["budget"] == PROC_FAST_BUDGET
        record_case(
            "procurement",
            layout,
            "fast_happy_cross_host",
            {
                "order": PROC_FAST_ORDER,
                "budget": PROC_FAST_BUDGET,
                "audience": PROC_RESOLVER_B_HOST,
            },
            {
                "order": after["order"],
                "budget": after["budget"],
                "wrong_audience_error": wrong["is_error"],
                "unenrolled_error": unenrolled["is_error"],
            },
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_procurement_approval_restart_happy(installed: _Installed, layout: str) -> None:
    work, locator, _seed = proc_seed(
        installed,
        layout,
        "proc-appr",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": f"op-appr-{layout}"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            layout,
            work,
            {"request_key": f"appr-{layout}"},
            locator=locator,
        )
        assert pending_invoke["status"] == "AWAITING_APPROVAL"
        execution_id = str(pending_invoke["execution_id"])
        pending = proc_observe(work, layout)
        assert pending["order"] == ("PENDING_APPROVAL", None, 120_000, 1)
        assert pending["budget"] == PROC_SEED_BUDGET
        assert (
            len(cast(list[tuple[object, ...]], pending["ledger"])) == 1
            and cast(list[tuple[object, ...]], pending["ledger"])[0][4] == "AWAITING_APPROVAL"
        )
        # The retained closure root is the real admitted wheel, byte for byte.
        root_digest = cast(dict[str, str], pending["closure_roots"])[f"appr-{layout}"]
        assert root_digest == EXPECTED_ROOT_DIGEST
        blob = work / "closure" / "blobs" / root_digest.removeprefix("sha256:")
        assert blob.is_file() and _sha256(blob) == root_digest
        resume = _child(
            installed,
            "procurement",
            "decide_resume",
            layout,
            work,
            {"decision": "approve"},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], resume["events"])
        assert cast(dict[str, object], events[-1]["resume"])["body"] == {
            "execution_id": execution_id,
            "status": "COMMITTED",
        }  # type: ignore[attr-defined]
        after = proc_observe(work, layout)
        assert after["order"] == PROC_APPROVAL_ORDER and after["budget"] == PROC_APPROVAL_BUDGET
        assert after["limit"] == ("B-1", 200_000, 2)
        record_case(
            "procurement",
            layout,
            "approval_happy_restart",
            {
                "pending_order": ("PENDING_APPROVAL", None, 120_000, 1),
                "order": PROC_APPROVAL_ORDER,
                "budget": PROC_APPROVAL_BUDGET,
                "closure_root": EXPECTED_ROOT_DIGEST,
            },
            {
                "pending": pending["order"],
                "order": after["order"],
                "budget": after["budget"],
                "closure_root": root_digest,
                "events": events,
            },
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_procurement_approval_cross_host_standard(installed: _Installed) -> None:
    work, locator, _seed = proc_seed(
        installed,
        "standard",
        "proc-appr-cross",
        {
            "resolver": "b",
            "settlement": 120_000,
            "ceiling": 200_000,
            "operation_ref": "op-appr-cross",
        },
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            "standard",
            work,
            {"resolver": "b", "request_key": "appr-cross"},
            locator=locator,
        )
        assert pending_invoke["status"] == "AWAITING_APPROVAL"
        execution_id = str(pending_invoke["execution_id"])
        resume = _child(
            installed,
            "procurement",
            "decide_resume",
            "standard",
            work,
            {"resolver": "b", "decision": "approve"},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], resume["events"])
        assert cast(dict[str, object], events[-1]["resume"])["body"] == {
            "execution_id": execution_id,
            "status": "COMMITTED",
        }  # type: ignore[attr-defined]
        after = proc_observe(work, "standard")
        assert after["order"] == PROC_APPROVAL_ORDER and after["budget"] == PROC_APPROVAL_BUDGET
        record_case(
            "procurement",
            "standard",
            "approval_happy_cross_host",
            {"order": PROC_APPROVAL_ORDER, "budget": PROC_APPROVAL_BUDGET},
            {"order": after["order"], "budget": after["budget"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_procurement_fast_deny_insufficient_limit(installed: _Installed, layout: str) -> None:
    work, locator, _seed = proc_seed(
        installed,
        layout,
        "proc-fast-deny",
        {"ceiling": 30_000, "operation_ref": f"op-deny-{layout}"},
    )
    try:
        before = proc_observe(work, layout)
        result = _child(
            installed,
            "procurement",
            "invoke",
            layout,
            work,
            {"request_key": f"deny-{layout}"},
            locator=locator,
        )
        assert result["is_error"] is True
        after = proc_observe(work, layout)
        assert after == before
        assert (
            after["order"] == PROC_SEED_ORDER
            and after["limit"] == ("B-1", 30_000, 2)
            and after["ledger"] == []
        )
        record_case(
            "procurement",
            layout,
            "fast_deny_insufficient",
            {"is_error": True, "order": PROC_SEED_ORDER, "limit": ("B-1", 30_000, 2)},
            {
                "is_error": result["is_error"],
                "order": after["order"],
                "limit": after["limit"],
                "ledger": after["ledger"],
            },
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_procurement_approval_deny_reject(installed: _Installed, layout: str) -> None:
    work, locator, _seed = proc_seed(
        installed,
        layout,
        "proc-appr-deny",
        {"settlement": 120_000, "ceiling": 200_000, "operation_ref": f"op-apdeny-{layout}"},
    )
    try:
        pending_invoke = _child(
            installed,
            "procurement",
            "invoke",
            layout,
            work,
            {"request_key": f"apdeny-{layout}"},
            locator=locator,
        )
        assert pending_invoke["status"] == "AWAITING_APPROVAL"
        execution_id = str(pending_invoke["execution_id"])
        result = _child(
            installed,
            "procurement",
            "decide_resume",
            layout,
            work,
            {"decision": "reject"},
            execution_id=execution_id,
        )
        events = cast(list[dict[str, object]], result["events"])
        decide_event = cast(dict[str, object], events[0]["decide"])
        resume_event = cast(dict[str, object], events[-1]["resume"])  # type: ignore[attr-defined]
        # The reject decision itself ends the execution REJECTED; a later resume
        # on the terminal execution refuses without mutating business state.
        assert decide_event == {"decide_error": False, "decision": "REJECT"}
        assert resume_event["is_error"] is True
        after = proc_observe(work, layout)
        assert (
            after["order"] == ("PENDING_APPROVAL", None, 120_000, 1)
            and after["budget"] == PROC_SEED_BUDGET
        )
        ledger = cast(list[tuple[object, ...]], after["ledger"])
        assert len(ledger) == 1 and ledger[0][4] == "REJECTED"
        record_case(
            "procurement",
            layout,
            "approval_deny_reject",
            {"status": "REJECTED", "order": ("PENDING_APPROVAL", None, 120_000, 1)},
            {"resume": resume_event, "order": after["order"], "ledger": ledger},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_procurement_field_remapped_limit_refuses(installed: _Installed) -> None:
    work, locator, _seed = proc_seed(
        installed, "field", "proc-remap", {"limit_ref": "B-9", "operation_ref": "op-remap-1"}
    )
    try:
        before = proc_observe(work, "field")
        result = _child(
            installed,
            "procurement",
            "invoke",
            "field",
            work,
            {"request_key": "remap-1"},
            locator=locator,
        )
        assert result["is_error"] is True
        assert proc_observe(work, "field") == before
        record_case(
            "procurement",
            "field",
            "remapped_limit_source",
            {"is_error": True, "unchanged": True},
            {"is_error": result["is_error"], "order": before["order"]},
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
