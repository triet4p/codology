"""Independent read-only SQLite snapshots for the host acceptance lane."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from examples.conditional_approval.host_acceptance_support import ObservedState


def observe(path: Path, layout: str) -> ObservedState:
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA query_only = ON")
        if layout == "standard":
            orders = connection.execute(
                "SELECT id, tenant, scope, status, amount, version FROM purchase_orders ORDER BY id"
            ).fetchall()
            budgets = connection.execute(
                "SELECT id, tenant, scope, ceiling, reserved, version FROM budgets ORDER BY id"
            ).fetchall()
        else:
            orders = connection.execute(
                "SELECT order_key, tenant_code, scope_code, state, face_value, revision_no "
                "FROM procurement_orders ORDER BY order_key"
            ).fetchall()
            budgets = connection.execute(
                "SELECT budget_key, tenant_code, scope_code, cap_value, "
                "reserved_value, revision_no "
                "FROM finance_budgets ORDER BY budget_key"
            ).fetchall()
        ledger = connection.execute(
            "SELECT tenant, principal, action, request_key, execution_id, action_version, status "
            "FROM request_ledger ORDER BY request_key"
        ).fetchall()
        decisions = connection.execute(
            "SELECT callback_key, execution_id, decision, intent_fingerprint, principal "
            "FROM approval_decisions ORDER BY callback_key"
        ).fetchall()
        audit = connection.execute(
            "SELECT callback_key, execution_id, principal, code, decision "
            "FROM approval_audit ORDER BY attempt_id"
        ).fetchall()
        outcomes = connection.execute(
            "SELECT callback_key, execution_id, outcome FROM approval_resume_outcomes "
            "ORDER BY callback_key"
        ).fetchall()
        outbox = connection.execute(
            "SELECT dedup_id, payload, status FROM outbox ORDER BY dedup_id"
        ).fetchall()
    return ObservedState(
        tuple(tuple(row) for row in orders),
        tuple(tuple(row) for row in budgets),
        tuple(tuple(row) for row in ledger),
        tuple(tuple(row) for row in decisions),
        tuple(tuple(row) for row in audit),
        tuple(tuple(row) for row in outcomes),
        tuple(tuple(row) for row in outbox),
    )
