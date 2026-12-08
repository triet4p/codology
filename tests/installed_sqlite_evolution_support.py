"""Read-only snapshots and the typed outbox-intent assertion for the evolution lane.

Covers the forward-migrated business lineage: one read-only snapshot helper
over both the migration `outbox` table and the engine `approval_outbox`
table, plus the assertion that each resume commit writes exactly one typed
approval intent and that replay adds none.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

__all__ = ["_assert_outbox_intent", "_observe"]


def _observe(database: Path) -> dict[str, object]:
    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        assert connection.execute("PRAGMA query_only").fetchone() == (1,)
        tables = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(purchase_orders)")}
        source = "source_reference" if "source_reference" in columns else "NULL"
        orders = connection.execute(
            f"SELECT id, tenant, status, approved_amount, version, {source} "
            "FROM purchase_orders ORDER BY id"
        ).fetchall()
        budgets = connection.execute(
            "SELECT id, tenant, ceiling, reserved, version FROM budgets ORDER BY id"
        ).fetchall()
        ledger = connection.execute(
            "SELECT tenant, principal, action, request_key, execution_id, "
            "action_version, status, payload FROM request_ledger ORDER BY request_key"
        ).fetchall()
        marker = (
            connection.execute(
                "SELECT name, schema_version, ddl_digest FROM codology_schema_version ORDER BY name"
            ).fetchall()
            if "codology_schema_version" in tables
            else []
        )
        snapshots: dict[str, object] = {
            "schema": connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            ).fetchall(),
            "schema_marker": marker,
            "orders": orders,
            "budgets": budgets,
            "ledger": ledger,
            "foreign_keys": connection.execute("PRAGMA foreign_key_check").fetchall(),
        }
        for table in (
            "approval_decisions",
            "approval_audit",
            "approval_resume_outcomes",
            "audit_log",
            "outbox",
            "approval_outbox",
        ):
            snapshots[table] = (
                connection.execute(f'SELECT * FROM "{table}" ORDER BY 1').fetchall()
                if table in tables
                else []
            )
        return snapshots


def _assert_outbox_intent(
    before: Mapping[str, object],
    after: Mapping[str, object],
    execution_id: str,
    order_id: str,
) -> None:
    """One resume commit writes exactly one typed approval intent; replay adds none."""
    before_rows = cast(list[tuple[object, ...]], before["approval_outbox"])
    after_rows = cast(list[tuple[object, ...]], after["approval_outbox"])
    assert len(after_rows) == len(before_rows) + 1
    row = next(item for item in after_rows if str(item[0]).startswith(execution_id + ":"))
    assert row[0] == f"{execution_id}:procurement.purchase_order_approved"
    assert row[3] == "PENDING"
    document = cast(dict[str, object], json.loads(str(row[2])))
    assert document["effect"] == {
        "identity": "procurement.purchase_order_approved",
        "version": "1.0.0",
    }
    assert document["execution_id"] == execution_id
    assert document["action"] == {
        "identity": "procurement.approve_purchase_order",
        "version": "1.1.0",
    }
    assert document["approver"] == "finance-approver"
    payload = cast(dict[str, object], document["payload"])
    assert payload["approved_amount"] == 40_000
    assert order_id in json.dumps(payload["order"])
