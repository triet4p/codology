"""Installed-candidate host audit matrix for both domains (see support).

Every expectation is judged through independent read-only observers over
the business database files — audit rows, ledger rows and business rows —
never through the recording or gate code under test. Tool replies are
compared against the stored facts; trace text alone proves nothing.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from installed_audit_candidate_support import (
    EXPECTED_INVENTORY,
    EXPECTED_REVISION,
    EXPECTED_ROOT_DIGEST,
    _CaseRoot,
    _Installed,
    _Provisioned,
    audit_case_root,
    audit_child,
    record_case,
)
from installed_audit_observers import _FACT_KEYS, _facts, _rows

_LIB_PHYSICAL = {
    "standard": ("lib_loans", "status"),
    "remapped": ("loan_record_v2", "status_value"),
}


def _lib_db(work: Path, layout: str) -> Path:
    name = "primary" if layout == "standard" else "remapped"
    return work / f"library-{name}.sqlite3"


def _lib_loan(work: Path, layout: str) -> tuple[object, ...]:
    table, status = _LIB_PHYSICAL[layout]
    return _rows(
        _lib_db(work, layout), f'SELECT "{status}", version FROM "{table}" WHERE id = ?', ("L-9",)
    )[0]


def _lib_ledger(work: Path, layout: str, action: str) -> list[tuple[object, ...]]:
    return _rows(
        _lib_db(work, layout),
        "SELECT execution_id, status FROM request_ledger WHERE action = ? ORDER BY rowid",
        (action,),
    )


# --- provisioning ------------------------------------------------------------


def test_provisioned_root_builds_are_independent_and_identical(
    audit_provisioned: _Provisioned,
) -> None:
    first, second = audit_provisioned.build_digests
    assert first == second == EXPECTED_ROOT_DIGEST
    assert len(audit_provisioned.snapshot) == 40
    assert audit_provisioned.pins.revision == audit_provisioned.snapshot
    assert EXPECTED_REVISION == "845b537790caaf502561e57fd4011f9d9d0aad79"


def test_installed_candidate_is_one_admission_one_install(
    audit_installed: _Installed, audit_provisioned: _Provisioned
) -> None:
    assert audit_installed.candidate.inventory == EXPECTED_INVENTORY
    origin = Path(audit_installed.candidate.module_origin)
    assert "site-packages" in origin.parts
    assert audit_installed.python.is_file()


# --- Library: Function -------------------------------------------------------


def test_library_function_happy_records_completed_fact(audit_installed: _Installed) -> None:
    with audit_case_root("lib-fn-happy") as work:
        report = audit_child(audit_installed, "library", "function_happy", "standard", work)
        assert report["status"] == "OK" and report["result"] == 10
        assert int(cast(int, report["provider_calls"])) > 0
        facts = [r for r in _facts(_lib_db(work, "standard")) if r[5] == "function_call"]
        assert len(facts) == 1
        fact = facts[0]
        assert (fact[6], fact[8], fact[9]) == ("guide.library_summary", "ALLOW", "COMPLETED")
        assert fact[11] == report["call_id"]
        assert json.loads(str(fact[4])) == ["scope-guide"]
        record_case(
            "library", "standard", "function_happy", {"COMPLETED fact": 1}, {"call_id": fact[11]}
        )


def test_library_function_missing_invoke_denied_without_provider_calls(
    audit_installed: _Installed,
) -> None:
    with audit_case_root("lib-fn-deny") as work:
        report = audit_child(
            audit_installed, "library", "function_missing_invoke", "standard", work
        )
        assert report["status"] == "REFUSED"
        assert report["provider_calls"] == 0
        facts = [r for r in _facts(_lib_db(work, "standard")) if r[5] == "function_call"]
        assert len(facts) == 1 and (facts[0][8], facts[0][9]) == ("DENIED", "DENIED")
        record_case(
            "library",
            "standard",
            "function_missing_invoke",
            {"provider_calls": 0, "DENIED": 1},
            {"provider_calls": 0},
        )


def test_library_function_dependency_denied(audit_installed: _Installed) -> None:
    with audit_case_root("lib-fn-dep") as work:
        report = audit_child(
            audit_installed, "library", "function_dependency_denied", "standard", work
        )
        assert report["status"] == "REFUSED"
        facts = [r for r in _facts(_lib_db(work, "standard")) if r[5] == "function_call"]
        assert facts and all(r[9] != "COMPLETED" for r in facts)
        record_case(
            "library",
            "standard",
            "function_dependency_denied",
            {"status": "REFUSED", "no_completed": True},
            {"status": report["status"], "provider_calls": report["provider_calls"]},
        )


# --- Library: Action ---------------------------------------------------------


def test_library_action_happy_and_replay(audit_installed: _Installed) -> None:
    with audit_case_root("lib-act-replay") as work:
        report = audit_child(audit_installed, "library", "action_replay", "standard", work)
        assert report["status"] == "COMMITTED" and report["replay_status"] == "COMMITTED"
        assert report["replay_deduplicated"] is True
        execution_id = report["execution_id"]
        assert _lib_loan(work, "standard") == ("RETURNED", 3)
        assert _lib_ledger(work, "standard", "guide.library_return_loan") == [
            (execution_id, "COMMITTED")
        ]
        committed = [r for r in _facts(_lib_db(work, "standard")) if r[9] == "COMMITTED"]
        assert len(committed) == 1 and committed[0][11] == execution_id
        assert json.loads(str(committed[0][12])) == [["guide.library_loan", "L-9", 2]]
        record_case(
            "library",
            "standard",
            "action_happy_replay",
            {"COMMITTED facts": 1},
            {"execution_id": execution_id},
        )


def test_library_action_missing_invoke_records_denied(audit_installed: _Installed) -> None:
    with audit_case_root("lib-act-noinvoke") as work:
        report = audit_child(audit_installed, "library", "action_missing_invoke", "standard", work)
        assert report["status"] == "REFUSED"
        assert _lib_loan(work, "standard") == ("LENT", 2)
        assert _lib_ledger(work, "standard", "guide.library_return_loan") == []
        denied = [r for r in _facts(_lib_db(work, "standard")) if r[9] == "DENIED"]
        assert len(denied) == 1 and denied[0][2] == "guide-creator"
        record_case(
            "library",
            "standard",
            "action_missing_invoke",
            {"DENIED": 1, "unchanged": True},
            {"status": "REFUSED"},
        )


def test_library_action_wrong_scope_records_denied(audit_installed: _Installed) -> None:
    with audit_case_root("lib-act-scope") as work:
        report = audit_child(audit_installed, "library", "action_wrong_scope", "standard", work)
        assert report["status"] == "REFUSED"
        assert _lib_loan(work, "standard") == ("LENT", 2)
        assert _lib_ledger(work, "standard", "guide.library_return_loan") == []
        denied = [r for r in _facts(_lib_db(work, "standard")) if r[9] == "DENIED"]
        assert len(denied) == 1 and json.loads(str(denied[0][4])) == ["scope-other"]
        record_case(
            "library",
            "standard",
            "action_wrong_scope",
            {"DENIED": 1, "unchanged": True},
            {"status": "REFUSED"},
        )


def test_library_action_missing_read_records_denied(audit_installed: _Installed) -> None:
    with audit_case_root("lib-act-read") as work:
        report = audit_child(audit_installed, "library", "action_missing_read", "standard", work)
        assert report["status"] == "REFUSED"
        assert _lib_loan(work, "standard") == ("LENT", 2)
        assert _lib_ledger(work, "standard", "guide.library_return_loan") == []
        denied = [r for r in _facts(_lib_db(work, "standard")) if r[9] == "DENIED"]
        assert len(denied) == 1
        record_case(
            "library",
            "standard",
            "action_missing_read",
            {"DENIED": 1, "unchanged": True},
            {"status": "REFUSED"},
        )


def test_library_action_revoke_write_at_commit_rolls_back(audit_installed: _Installed) -> None:
    with audit_case_root("lib-act-revoke") as work:
        report = audit_child(audit_installed, "library", "action_revoke_write", "standard", work)
        assert report["status"] == "DENIED"
        assert _lib_loan(work, "standard") == ("LENT", 2)
        assert _lib_ledger(work, "standard", "guide.library_return_loan") == []
        denied = [r for r in _facts(_lib_db(work, "standard")) if r[9] == "DENIED"]
        assert len(denied) == 1 and denied[0][8] == "DENIED"
        record_case(
            "library",
            "standard",
            "action_revoke_write",
            {"DENIED": 1, "unchanged": True},
            {"status": "DENIED"},
        )


def test_library_action_stale_ref_is_distinct_from_commit(audit_installed: _Installed) -> None:
    with audit_case_root("lib-act-stale") as work:
        report = audit_child(audit_installed, "library", "action_stale", "standard", work)
        assert report["status"] == "StalePlan"
        assert _lib_loan(work, "standard")[0] == "LENT"
        assert _lib_ledger(work, "standard", "guide.library_return_loan") == []
        record_case(
            "library",
            "standard",
            "action_stale",
            {"no_commit": True, "unchanged_except_parent_bump": True},
            {"status": report["status"], "row": _lib_loan(work, "standard")},
        )


# --- Library: remapped layout ------------------------------------------------


def test_library_remapped_action_happy(audit_installed: _Installed) -> None:
    with audit_case_root("lib-remap-happy") as work:
        report = audit_child(audit_installed, "library", "action_happy", "remapped", work)
        assert report["status"] == "COMMITTED"
        assert _lib_loan(work, "remapped") == ("RETURNED", 3)
        committed = [r for r in _facts(_lib_db(work, "remapped")) if r[9] == "COMMITTED"]
        assert len(committed) == 1 and committed[0][11] == report["execution_id"]
        record_case(
            "library",
            "remapped",
            "action_happy",
            {"COMMITTED": 1},
            {"execution_id": report["execution_id"]},
        )


def test_library_remapped_revoke_write_rolls_back(audit_installed: _Installed) -> None:
    with audit_case_root("lib-remap-revoke") as work:
        report = audit_child(audit_installed, "library", "action_revoke_write", "remapped", work)
        assert report["status"] == "DENIED"
        assert _lib_loan(work, "remapped") == ("LENT", 2)
        assert _lib_ledger(work, "remapped", "guide.library_return_loan") == []
        record_case(
            "library",
            "remapped",
            "action_revoke_write",
            {"DENIED": 1, "unchanged": True},
            {"status": "DENIED"},
        )


# --- Library: audit read/export (restart in a fresh child) -------------------


def _lib_committed_work(
    inst: _Installed, name: str, layout: str = "standard"
) -> tuple[_CaseRoot, str]:

    ctx = audit_case_root(name)
    work = ctx.__enter__()
    report = audit_child(inst, "library", "action_happy", layout, work)
    assert report["status"] == "COMMITTED"
    return ctx, str(report["execution_id"])


def test_library_audit_read_after_restart_matches_store(audit_installed: _Installed) -> None:
    ctx, execution_id = _lib_committed_work(audit_installed, "lib-audit-read")
    with ctx as work:
        report = audit_child(
            audit_installed,
            "library",
            "audit_read_return",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert report["status"] == "OK"
        body = cast(dict[str, object], report["body"])
        facts = cast(list[dict[str, object]], body["facts"])
        assert len(facts) == 1 and set(facts[0]) == _FACT_KEYS
        assert facts[0]["correlation_id"] == execution_id
        assert facts[0]["changes"] == [
            {"resource": "guide.library_loan", "key": "L-9", "version": 2}
        ]
        assert "loan-new" not in str(report["reply_text"])
        stored = [r for r in _facts(_lib_db(work, "standard")) if r[11] == execution_id]
        assert len(stored) == 1 and facts[0]["event_id"] == stored[0][0]
        record_case(
            "library",
            "standard",
            "audit_read_return",
            {"facts": 1},
            {"event_id": facts[0]["event_id"]},
        )


def test_library_audit_read_remapped_after_restart(audit_installed: _Installed) -> None:
    ctx, execution_id = _lib_committed_work(audit_installed, "lib-audit-remap", "remapped")
    with ctx as work:
        report = audit_child(
            audit_installed,
            "library",
            "audit_read_return",
            "remapped",
            work,
            {"correlation": execution_id},
        )
        assert report["status"] == "OK"
        body = cast(dict[str, object], report["body"])
        facts = cast(list[dict[str, object]], body["facts"])
        assert len(facts) == 1 and facts[0]["outcome_class"] == "COMMITTED"
        record_case(
            "library", "remapped", "audit_read_return", {"facts": 1}, {"execution_id": execution_id}
        )


def test_library_audit_business_only_and_wrong_scope_refused(audit_installed: _Installed) -> None:
    for vector in ("audit_business_only", "audit_wrong_scope_auditor"):
        ctx, execution_id = _lib_committed_work(audit_installed, f"lib-audit-{vector}")
        with ctx as work:
            before = _facts(_lib_db(work, "standard"))
            report = audit_child(
                audit_installed, "library", vector, "standard", work, {"correlation": execution_id}
            )
            assert report["status"] == "REFUSED" and report["text"] == "audit read refused"
            after = _facts(_lib_db(work, "standard"))
            denied = [r for r in after if r[5] == "audit_read" and r[9] == "DENIED"]
            assert len(after) == len(before) + 1 and len(denied) == 1
            record_case(
                "library",
                "standard",
                vector,
                {"refused": "audit read refused"},
                {"status": "REFUSED"},
            )


def test_library_audit_continuation_revoke_and_malformed_cursor(
    audit_installed: _Installed,
) -> None:
    for vector in ("audit_continuation_revoke", "audit_malformed_cursor"):
        ctx, _execution_id = _lib_committed_work(audit_installed, f"lib-cont-{vector}")
        with ctx as work:
            report = audit_child(audit_installed, "library", vector, "standard", work)
            assert report["status"] == "REFUSED" and report["text"] == "audit read refused"
            page1 = cast(dict[str, object], report["page1"])
            assert page1["facts"] and page1["next_cursor"]
            record_case(
                "library",
                "standard",
                vector,
                {"refused": "audit read refused"},
                {"status": "REFUSED"},
            )


def test_library_audit_self_declared_tenant_refused(audit_installed: _Installed) -> None:
    ctx, execution_id = _lib_committed_work(audit_installed, "lib-audit-selfdecl")
    with ctx as work:
        report = audit_child(
            audit_installed,
            "library",
            "audit_self_declared",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert report["status"] == "REFUSED" and report["text"] == "audit read refused"
        record_case(
            "library",
            "standard",
            "audit_self_declared",
            {"refused": "audit read refused"},
            {"status": "REFUSED"},
        )


def test_library_audit_export_happy_traced_before_bytes(audit_installed: _Installed) -> None:
    ctx, execution_id = _lib_committed_work(audit_installed, "lib-export")
    with ctx as work:
        report = audit_child(
            audit_installed,
            "library",
            "audit_export_happy",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert report["status"] == "OK"
        body = cast(dict[str, object], report["body"])
        assert set(body) == {"status", "export_id", "facts"}
        facts = cast(list[dict[str, object]], body["facts"])
        assert [f["correlation_id"] for f in facts] == [execution_id]
        store = _facts(_lib_db(work, "standard"))
        kinds = [(r[5], r[8], r[9]) for r in store if r[5] == "audit_export"]
        assert kinds == [
            ("audit_export", "ALLOW", "STARTED"),
            ("audit_export", "ALLOW", "COMPLETED"),
        ]
        assert "loan-new" not in str(report["reply_text"])
        record_case(
            "library",
            "standard",
            "audit_export_happy",
            {"STARTED->COMPLETED": True},
            {"export_id": body["export_id"]},
        )


def test_library_audit_export_readonly_denied_no_started(audit_installed: _Installed) -> None:
    ctx, execution_id = _lib_committed_work(audit_installed, "lib-export-ro")
    with ctx as work:
        before = _facts(_lib_db(work, "standard"))
        report = audit_child(
            audit_installed,
            "library",
            "audit_export_readonly",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert report["status"] == "REFUSED" and report["text"] == "audit export refused"
        after = _facts(_lib_db(work, "standard"))
        new = after[len(before) :]
        assert len(new) == 1 and (new[0][5], new[0][9]) == ("audit_export", "DENIED")
        record_case(
            "library", "standard", "audit_export_readonly", {"STARTED": 0}, {"status": "REFUSED"}
        )


def test_library_audit_unavailable_and_corrupt_and_missing(audit_installed: _Installed) -> None:
    ctx, execution_id = _lib_committed_work(audit_installed, "lib-audit-down")
    with ctx as work:
        report = audit_child(
            audit_installed,
            "library",
            "audit_unavailable",
            "standard",
            work,
            {"correlation": execution_id},
        )
        assert report["status"] == "REFUSED" and report["text"] == "audit read refused"
        report_missing = audit_child(
            audit_installed,
            "library",
            "audit_missing_correlation",
            "standard",
            work,
            {"correlation": "exec-absent-xyz"},
        )
        body_missing = cast(dict[str, object], report_missing["body"])
        assert body_missing == {"status": "EVIDENCE_MISSING", "correlation_id": "exec-absent-xyz"}
        record_case(
            "library",
            "standard",
            "audit_unavailable",
            {"refused": "audit read refused"},
            {"status": "REFUSED"},
        )
        record_case(
            "library",
            "standard",
            "audit_missing_correlation",
            {"EVIDENCE_MISSING": True},
            {"status": "EVIDENCE_MISSING"},
        )
    ctx2, execution_id2 = _lib_committed_work(audit_installed, "lib-audit-corrupt")
    with ctx2 as work:
        report = audit_child(
            audit_installed,
            "library",
            "audit_corrupt",
            "standard",
            work,
            {"correlation": execution_id2},
        )
        body = cast(dict[str, object], report["body"])
        assert body == {"status": "EVIDENCE_MISSING", "correlation_id": execution_id2}
        stored = [r for r in _facts(_lib_db(work, "standard")) if r[11] == execution_id2]
        assert stored[0][12] == '{"broken"'
        record_case(
            "library",
            "standard",
            "audit_corrupt",
            {"EVIDENCE_MISSING": True},
            {"status": "EVIDENCE_MISSING"},
        )
