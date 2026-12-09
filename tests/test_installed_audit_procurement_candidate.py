"""Installed-candidate Procurement audit matrix (see support)."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from installed_audit_candidate_support import _Installed, audit_case_root, audit_child, record_case
from installed_audit_observers import _FACT_KEYS, _facts, _rows


def _proc_po(work: Path, database_name: str = "atomic.sqlite3") -> tuple[object, ...]:
    return _rows(
        work / database_name, "SELECT status, version FROM purchase_orders WHERE id = 'PO-1'"
    )[0]


# --- Procurement: Action (standard) ------------------------------------------


def test_procurement_fast_happy_and_replay(audit_installed: _Installed) -> None:
    with audit_case_root("proc-fast") as work:
        report = audit_child(audit_installed, "procurement", "fast_happy_replay", "standard", work)
        assert report["status"] == "COMMITTED" and report["replay_status"] == "COMMITTED"
        assert report["replay_deduplicated"] is True
        assert _proc_po(work) == ("APPROVED", 2)
        ledger = _rows(work / "atomic.sqlite3", "SELECT execution_id, status FROM request_ledger")
        assert ledger == [(report["execution_id"], "COMMITTED")]
        committed = [r for r in _facts(work / "atomic.sqlite3") if r[9] == "COMMITTED"]
        assert len(committed) == 1 and committed[0][11] == report["execution_id"]
        record_case(
            "procurement",
            "standard",
            "fast_happy_replay",
            {"COMMITTED": 1},
            {"execution_id": report["execution_id"]},
        )


def test_procurement_fast_denials_record_without_writes(audit_installed: _Installed) -> None:
    for vector in (
        "fast_missing_permission",
        "fast_dependency_missing_grant",
        "fast_wrong_scope_grants",
    ):
        with audit_case_root(f"proc-{vector}") as work:
            report = audit_child(audit_installed, "procurement", vector, "standard", work)
            assert report["status"] == "DENIED", (vector, report)
            assert _proc_po(work) == ("PENDING_APPROVAL", 1)
            assert _rows(work / "atomic.sqlite3", "SELECT count(*) FROM request_ledger") == [(0,)]
            denied = [r for r in _facts(work / "atomic.sqlite3") if r[9] == "DENIED"]
            assert len(denied) == 1 and denied[0][5] == "action_invoke"
            record_case(
                "procurement",
                "standard",
                vector,
                {"DENIED": 1, "unchanged": True},
                {"status": "DENIED"},
            )


def test_procurement_approval_chain_records_each_seam(audit_installed: _Installed) -> None:
    with audit_case_root("proc-appr-happy") as work:
        report = audit_child(
            audit_installed, "procurement", "approval_happy_resume_replay", "standard", work
        )
        assert report["status"] == "AWAITING_APPROVAL"
        assert report["decide_status"] == "AWAITING_APPROVAL"
        assert report["resume_status"] == "COMMITTED" and report["replay_status"] == "COMMITTED"
        assert _proc_po(work, "conditional.sqlite3") == ("APPROVED", 2)
        facts = [r for r in _facts(work / "conditional.sqlite3") if r[11] == report["execution_id"]]
        kinds = [(r[5], r[8], r[9]) for r in facts]
        assert kinds == [
            ("action_invoke", "ALLOW", "AWAITING_APPROVAL"),
            ("approval_decision", "ALLOW", "AWAITING_APPROVAL"),
            ("action_resume", "ALLOW", "COMMITTED"),
        ]
        record_case(
            "procurement",
            "standard",
            "approval_happy_resume_replay",
            {"chain": kinds},
            {"status": "COMMITTED"},
        )


def test_procurement_approval_self_decide_denied(audit_installed: _Installed) -> None:
    with audit_case_root("proc-appr-self") as work:
        report = audit_child(
            audit_installed, "procurement", "approval_waiting_selfdeny", "standard", work
        )
        assert report["status"] == "AWAITING_APPROVAL" and report["decide_status"] == "DENIED"
        assert _proc_po(work, "conditional.sqlite3") == ("PENDING", 1)
        facts = [r for r in _facts(work / "conditional.sqlite3") if r[11] == report["execution_id"]]
        assert [(r[5], r[9]) for r in facts] == [
            ("action_invoke", "AWAITING_APPROVAL"),
            ("approval_decision", "DENIED"),
        ]
        ledger = _rows(
            work / "conditional.sqlite3",
            "SELECT status FROM request_ledger WHERE execution_id = ?",
            (report["execution_id"],),
        )
        assert ledger == [("AWAITING_APPROVAL",)]
        record_case(
            "procurement",
            "standard",
            "approval_waiting_selfdeny",
            {"DENIED decision": 1},
            {"status": "DENIED"},
        )


def test_procurement_resume_after_revoke_reapproves_without_commit(
    audit_installed: _Installed,
) -> None:
    with audit_case_root("proc-appr-revoke") as work:
        report = audit_child(
            audit_installed, "procurement", "approval_resume_revoked", "standard", work
        )
        assert report["resume_status"] == "AWAITING_APPROVAL"
        assert _proc_po(work, "conditional.sqlite3") == ("PENDING", 1)
        facts = [r for r in _facts(work / "conditional.sqlite3") if r[11] == report["execution_id"]]
        assert (facts[-1][5], facts[-1][9]) == ("action_resume", "REAPPROVAL")
        assert not [r for r in facts if r[9] == "COMMITTED"]
        record_case(
            "procurement",
            "standard",
            "approval_resume_revoked",
            {"REAPPROVAL": 1},
            {"status": "REAPPROVAL"},
        )


# --- Procurement: FIELD remap -------------------------------------------------


def test_procurement_field_fast_happy_and_denied(audit_installed: _Installed) -> None:
    with audit_case_root("proc-field-happy") as work:
        report = audit_child(audit_installed, "procurement", "field_fast_happy", "field", work)
        assert report["status"] == "COMMITTED"
        database = work / "field.sqlite3"
        assert _rows(
            database,
            "SELECT po_status, rev FROM po_doc WHERE po_key = 'PO-1' AND tenant_id = 'tenant-a'",
        ) == [("APPROVED", 2)]
        assert _rows(database, "SELECT execution_id, status FROM ledger_entry") == [
            (report["execution_id"], "COMMITTED")
        ]
        committed = [r for r in _facts(database) if r[9] == "COMMITTED"]
        assert len(committed) == 1 and committed[0][11] == report["execution_id"]
        changes = json.loads(str(committed[0][12]))
        assert {c[0] for c in changes} <= {"procurement.purchase_order", "finance.budget"}
        assert "po_doc" not in str(committed[0])
        record_case(
            "procurement",
            "field",
            "field_fast_happy",
            {"COMMITTED": 1},
            {"execution_id": report["execution_id"]},
        )
    with audit_case_root("proc-field-deny") as work:
        report = audit_child(
            audit_installed, "procurement", "field_fast_missing_permission", "field", work
        )
        assert report["status"] == "DENIED"
        database = work / "field.sqlite3"
        assert _rows(
            database,
            "SELECT po_status, rev FROM po_doc WHERE po_key = 'PO-1' AND tenant_id = 'tenant-a'",
        ) == [("PENDING_APPROVAL", 1)]
        assert _rows(database, "SELECT count(*) FROM ledger_entry") == [(0,)]
        denied = [r for r in _facts(database) if r[9] == "DENIED"]
        assert len(denied) == 1
        record_case(
            "procurement",
            "field",
            "field_fast_missing_permission",
            {"DENIED": 1, "unchanged": True},
            {"status": "DENIED"},
        )


# --- Procurement: audit read/export after restart ----------------------------


def test_procurement_audit_read_and_export_after_restart(audit_installed: _Installed) -> None:
    with audit_case_root("proc-audit") as work:
        committed = audit_child(
            audit_installed, "procurement", "fast_happy_replay", "standard", work
        )
        execution_id = str(committed["execution_id"])
        read_report = audit_child(
            audit_installed,
            "procurement",
            "audit_read_atomic",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert read_report["status"] == "OK"
        body = cast(dict[str, object], read_report["body"])
        facts = cast(list[dict[str, object]], body["facts"])
        assert len(facts) == 1 and set(facts[0]) == _FACT_KEYS
        assert "40000" not in str(read_report["reply_text"])
        assert "approved after budget check" not in str(read_report["reply_text"])
        export_report = audit_child(
            audit_installed,
            "procurement",
            "audit_export_happy_proc",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert export_report["status"] == "OK"
        export_body = cast(dict[str, object], export_report["body"])
        assert [
            f["correlation_id"] for f in cast(list[dict[str, object]], export_body["facts"])
        ] == [execution_id]
        record_case(
            "procurement",
            "standard",
            "audit_read_atomic",
            {"facts": 1},
            {"execution_id": execution_id},
        )
        record_case(
            "procurement", "standard", "audit_export_happy_proc", {"facts": 1}, {"status": "OK"}
        )


def test_procurement_audit_export_readonly_and_continuation_revoke(
    audit_installed: _Installed,
) -> None:
    with audit_case_root("proc-audit-ro") as work:
        committed = audit_child(
            audit_installed, "procurement", "fast_happy_replay", "standard", work
        )
        execution_id = str(committed["execution_id"])
        report = audit_child(
            audit_installed,
            "procurement",
            "audit_export_readonly_proc",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert report["status"] == "REFUSED" and report["text"] == "audit export refused"
        started = [
            r
            for r in _facts(work / "atomic.sqlite3")
            if r[5] == "audit_export" and r[9] == "STARTED"
        ]
        assert started == []
        cont = audit_child(
            audit_installed, "procurement", "audit_continuation_revoke_proc", "standard", work
        )
        assert cont["status"] == "REFUSED"
        record_case(
            "procurement",
            "standard",
            "audit_export_readonly_proc",
            {"STARTED": 0},
            {"status": "REFUSED"},
        )
        record_case(
            "procurement",
            "standard",
            "audit_continuation_revoke_proc",
            {"refused": True},
            {"status": "REFUSED"},
        )


def test_procurement_audit_read_conditional_after_restart(audit_installed: _Installed) -> None:
    with audit_case_root("proc-audit-cond") as work:
        committed = audit_child(
            audit_installed, "procurement", "approval_happy_resume_replay", "standard", work
        )
        execution_id = str(committed["execution_id"])
        report = audit_child(
            audit_installed,
            "procurement",
            "audit_read_conditional",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert report["status"] == "OK"
        body = cast(dict[str, object], report["body"])
        facts = cast(list[dict[str, object]], body["facts"])
        assert [f["outcome_class"] for f in facts] == [
            "AWAITING_APPROVAL",
            "AWAITING_APPROVAL",
            "COMMITTED",
        ]
        record_case(
            "procurement",
            "standard",
            "audit_read_conditional",
            {"facts": 3},
            {"execution_id": execution_id},
        )
