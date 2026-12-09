"""Focused checks for the FIELD binding fixture and its declared-name codec.

Every case uses the shipped declarations, handlers and consumer. Only tables and
columns are renamed, so a passing shared runner proves the mapping seam rather
than a rewritten business layer.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from codology.actions.binding import Capability, SessionPlan
from codology.actions.ports import Assignment, Condition, GuardedWrite
from codology.adapters.sqlite.provider import CurrencyMismatch
from codology.money import MinorMoney
from codology.read.query import Comparison, OrderBy, UnsupportedSecureQuery, query
from conformance.field_fixture import (
    BUDGET_FIELDS,
    FIELD_SCHEMA,
    ORDER_FIELDS,
    FieldObserver,
    build_field_database,
    field_provider,
    field_topology,
)
from conformance.fieldmap import (
    FixtureValueMismatch,
    MappingDrift,
    UnmappedField,
)
from conformance.runner import CaseStatus, run_case
from examples.atomic_approval.consumer import find_orders
from examples.atomic_approval.wiring import (
    BUDGET_KEY,
    ORDER_KEY,
    SESSION,
    alice,
    grants_for,
)
from examples.procurement_finance import runtime

_BUDGET_PLAN = SessionPlan(
    "approval-db",
    SESSION,
    frozenset({Capability.ATOMIC_TRANSACTION}),
    (BUDGET_KEY,),
)


def _columns(database: Path, table: str) -> set[str]:
    with closing(sqlite3.connect(database)) as connection:
        return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}


def test_field_topology_runs_the_shared_main_slice_over_renamed_columns(tmp_path: Path) -> None:
    result = run_case(field_topology(), "main_slice", tmp_path / "run")
    assert result.status is CaseStatus.PASSED, result.detail

    database = tmp_path / "run" / "sqlite-field" / "main_slice.sqlite3"
    order_columns = _columns(database, "po_doc")
    assert "po_status" in order_columns and "status" not in order_columns
    assert "created_epoch" in order_columns and "created_at" not in order_columns
    assert "rev" in order_columns and "version" not in order_columns


def test_projection_returns_only_declared_names_with_fixture_types(tmp_path: Path) -> None:
    provider = field_provider(build_field_database(tmp_path / "projection.sqlite3"))
    principal = alice()
    page = find_orders(provider, principal, grants_for(principal))

    assert page.count == 2
    assert len(page.rows) == 2
    physical = set(ORDER_FIELDS.fields.values())
    for row in page.rows:
        assert not (set(row.values) & physical)
        assert {
            "id",
            "version",
            "tenant",
            "scope",
            "status",
            "approved_amount",
            "created_at",
        } <= set(row.values)
        assert isinstance(row.key, str)
        assert type(row.values["status"]) is str
        assert type(row.values["created_at"]) is int
        assert row.values["approved_amount"] is None or type(row.values["approved_amount"]) is int
        assert isinstance(row.instance_version, int)


def test_filter_order_and_cursor_use_declared_names(tmp_path: Path) -> None:
    provider = field_provider(build_field_database(tmp_path / "cursor.sqlite3"))
    principal = alice()
    grants = grants_for(principal)

    first = find_orders(provider, principal, grants, limit=1)
    second = find_orders(provider, principal, grants, limit=1, cursor=first.next_cursor)
    assert [row.key for row in first.rows] == ["PO-1"]
    assert [row.key for row in second.rows] == ["PO-2"]
    assert first.next_cursor is not None


def test_resolve_keeps_declared_values_for_the_handler(tmp_path: Path) -> None:
    database = build_field_database(tmp_path / "resolve.sqlite3")
    provider = field_provider(database)
    principal = alice()
    grants = grants_for(principal)
    row = find_orders(provider, principal, grants).rows[0]

    resolved = provider.resolve(row.as_ref(), grants[ORDER_KEY])
    assert resolved is not None
    assert resolved.key == row.key
    assert resolved.instance_version == row.instance_version
    assert not (set(resolved.values) & set(ORDER_FIELDS.fields.values()))
    for declared in ("id", "version", "status", "approved_amount", "created_at"):
        assert resolved.values[declared] == row.values[declared]


def test_unmapped_filter_and_order_fields_are_refused_before_count(tmp_path: Path) -> None:
    database = build_field_database(tmp_path / "unmapped.sqlite3")
    provider = field_provider(database)
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    observer = FieldObserver(database)

    with pytest.raises(UnmappedField):
        query(
            provider=provider,
            principal=principal,
            grant=grant,
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
            predicate=Comparison("not_a_field", "==", "x"),
            count_requested=True,
        )
    with pytest.raises(UnmappedField):
        query(
            provider=provider,
            principal=principal,
            grant=grant,
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("not_a_field"),
            count_requested=True,
        )
    assert observer.count("purchase_orders") == 5


def test_missing_or_wrong_version_binding_refuses_read(tmp_path: Path) -> None:
    from conformance.fieldmap import FieldMappedProvider

    database = build_field_database(tmp_path / "binding.sqlite3")
    principal = alice()
    grant = grants_for(principal)[ORDER_KEY]
    observer = FieldObserver(database)

    without_order = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=(BUDGET_FIELDS,),
        ledger_table="ledger_entry",
    )
    with pytest.raises(UnsupportedSecureQuery):
        query(
            provider=without_order,
            principal=principal,
            grant=grant,
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
        )

    wrong_version = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=(replace(ORDER_FIELDS, definition_version="9.9.9"), BUDGET_FIELDS),
        ledger_table="ledger_entry",
    )
    with pytest.raises(UnsupportedSecureQuery):
        query(
            provider=wrong_version,
            principal=principal,
            grant=grant,
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
        )
    assert observer.count("purchase_orders") == 5


def test_ddl_drift_and_wrong_storage_type_are_refused_at_preflight(tmp_path: Path) -> None:
    renamed = build_field_database(tmp_path / "drift.sqlite3")
    with closing(sqlite3.connect(renamed)) as connection:
        connection.execute("ALTER TABLE po_doc RENAME COLUMN approved_amt TO amount_wrong")
        connection.commit()
    with pytest.raises(MappingDrift):
        field_provider(renamed)

    wrong_type_database = tmp_path / "wrong-type.sqlite3"
    with closing(sqlite3.connect(wrong_type_database)) as connection:
        connection.executescript(FIELD_SCHEMA.replace("approved_amt INTEGER", "approved_amt TEXT"))
        connection.commit()
    with pytest.raises(MappingDrift):
        field_provider(wrong_type_database)


def test_null_and_wrong_typed_stored_values_are_refused(tmp_path: Path) -> None:
    nullable_schema = FIELD_SCHEMA.replace("po_status TEXT NOT NULL", "po_status TEXT")
    null_database = build_field_database(tmp_path / "null.sqlite3", schema=nullable_schema)
    with closing(sqlite3.connect(null_database)) as connection:
        connection.execute("UPDATE po_doc SET po_status = NULL WHERE po_key = 'PO-1'")
        connection.commit()
    null_provider = field_provider(null_database)
    principal = alice()
    with pytest.raises(FixtureValueMismatch):
        query(
            provider=null_provider,
            principal=principal,
            grant=grants_for(principal)[ORDER_KEY],
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
        )

    text_database = build_field_database(tmp_path / "text.sqlite3")
    with closing(sqlite3.connect(text_database)) as connection:
        connection.execute("UPDATE po_doc SET created_epoch = 'not-epoch' WHERE po_key = 'PO-1'")
        connection.commit()
    text_provider = field_provider(text_database)
    with pytest.raises(FixtureValueMismatch):
        find_orders(text_provider, principal, grants_for(principal))


def test_guarded_write_uses_declared_fields_on_renamed_columns(tmp_path: Path) -> None:
    database = build_field_database(tmp_path / "write.sqlite3")
    provider = field_provider(database)
    unit = provider.begin(_BUDGET_PLAN)
    try:
        result = unit.apply(
            GuardedWrite(
                resource=BUDGET_KEY.identity,
                key="B-1",
                expected_version=1,
                changes=(Assignment("reserved", "set", MinorMoney("USD", 1000)),),
                conditions=(Condition("ceiling", ">=", 1000),),
                tenant="tenant-a",
                scopes=("team-1",),
            )
        )
        assert result.rowcount == 1
        unit.commit()
    finally:
        unit.close()

    observer = FieldObserver(database)
    row = observer.row("budgets", "B-1")
    assert row is not None
    assert row["reserved"] == 1000
    assert row["version"] == 2
    assert _columns(database, "budget_doc") == {
        "budget_key",
        "tenant_id",
        "scope_id",
        "ceiling_minor",
        "reserved_minor",
        "avail_after_minor",
        "avail_src_key",
        "avail_src_rev",
        "avail_ceiling_minor",
        "avail_reserved_minor",
        "rev",
    }


def test_wrong_currency_and_unmapped_write_leave_state_unchanged(tmp_path: Path) -> None:
    database = build_field_database(tmp_path / "currency.sqlite3")
    observer = FieldObserver(database)
    before = observer.row("budgets", "B-1")
    provider = field_provider(database)
    unit = provider.begin(_BUDGET_PLAN)
    try:
        with pytest.raises(CurrencyMismatch):
            unit.apply(
                GuardedWrite(
                    resource=BUDGET_KEY.identity,
                    key="B-1",
                    expected_version=1,
                    changes=(Assignment("reserved", "set", MinorMoney("EUR", 1000)),),
                    tenant="tenant-a",
                    scopes=("team-1",),
                )
            )
        with pytest.raises(UnmappedField):
            unit.apply(
                GuardedWrite(
                    resource=BUDGET_KEY.identity,
                    key="B-1",
                    expected_version=1,
                    changes=(Assignment("not_a_field", "set", 1000),),
                    tenant="tenant-a",
                    scopes=("team-1",),
                )
            )
        unit.rollback()
    finally:
        unit.close()
    assert observer.row("budgets", "B-1") == before
