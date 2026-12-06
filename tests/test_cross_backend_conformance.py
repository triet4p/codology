"""Same host path, two FIELD-mapped real backends, independent state.

Every case builds the identical authority store, verifier-bound session, live
policy, tool schemas, declarations and handlers; only the provider and observer
change (file-backed SQLite FIELD vs a private PostgreSQL FIELD schema). Each
assertion reads business, ledger and outbox state from an independent connection
on both success and refusal paths.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from cross_backend_support import (
    BACKENDS,
    HANDLER_COUNTS,
    POSTGRES,
    REQUEST_KEY,
    SUBJECT,
    TENANT_A,
    Case,
    body,
    build_case,
    first_handle,
    refused,
    reset_counts,
)

from conformance.field_fixture import FIELD_MAPS, ORDER_FIELDS

BEFORE: tuple[object, ...] = ("PENDING_APPROVAL", None, 1, 0, 1, 0, "PENDING_APPROVAL")
AFTER: tuple[object, ...] = ("APPROVED", 40_000, 2, 40_000, 2, 1, "PENDING_APPROVAL")


@pytest.fixture(autouse=True)
def _counts() -> None:
    reset_counts()


def handles(case: Case) -> tuple[str, str]:
    order, _ = first_handle(case.query("procurement.purchase_order"))
    budget, _ = first_handle(case.query("finance.budget"))
    return order, budget


@pytest.mark.parametrize("backend", BACKENDS)
def test_allow_chain_matches_on_both_backends(tmp_path: Path, backend: str) -> None:
    case = build_case(backend, tmp_path / backend)
    assert case.state() == BEFORE

    page = body(case.query("procurement.purchase_order"))
    assert page["count"] == 2
    rows = cast(list[dict[str, object]], page["rows"])
    assert [row["key"] for row in rows] == ["PO-1", "PO-2"]
    assert rows[0]["fields"] == {
        "status": "PENDING_APPROVAL",
        "approved_amount": None,
    }
    budget_page = body(case.query("finance.budget"))
    assert budget_page["count"] == 1

    order, budget = handles(case)
    resolved = cast(
        dict[str, object], body(case.resolve("procurement.purchase_order", order))["row"]
    )
    assert resolved["key"] == "PO-1"
    assert resolved["revision"] == 1

    invoked = body(case.invoke_order(order, budget))
    assert invoked["status"] == "COMMITTED"
    assert invoked["deduplicated"] is False
    assert invoked["children"] == ["finance.reserve_budget"]
    assert case.state() == AFTER
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)

    recorded = body(case.record_execution())
    assert recorded["replayed"] is True
    assert recorded["status"] == "COMMITTED"
    assert recorded["request_key"] == REQUEST_KEY

    statements = tuple(item.statement for item in case.writes.statements)
    assert len(statements) == 2
    assert any('"po_doc"' in text or "po_doc" in text for text in statements)
    assert any('"budget_doc"' in text or "budget_doc" in text for text in statements)
    for item in case.writes.statements:
        assert "tenant_id" in item.statement and "scope_id" in item.statement
        assert SUBJECT in item.parameters or TENANT_A in item.parameters


@pytest.mark.parametrize("backend", BACKENDS)
def test_source_revocation_blocks_read_invoke_and_record(tmp_path: Path, backend: str) -> None:
    case = build_case(backend, tmp_path / backend)
    order, budget = handles(case)

    case.authority.revoke_permission(
        SUBJECT, TENANT_A, "query", "procurement.purchase_order", "read", "team-1", actor="operator"
    )
    refused(case.query("procurement.purchase_order"), "read refused")
    refused(case.resolve("procurement.purchase_order", order), "read refused")
    assert case.state() == BEFORE
    assert not case.writes.statements

    case.authority.grant_permission(
        SUBJECT, TENANT_A, "query", "procurement.purchase_order", "read", "team-1", actor="operator"
    )
    case.authority.revoke_permission(
        SUBJECT,
        TENANT_A,
        "invoke",
        "procurement.approve_purchase_order",
        "approve",
        "team-1",
        actor="operator",
    )
    refused(case.invoke_order(order, budget), "invoke refused")
    assert case.state() == BEFORE
    assert not case.writes.statements
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)

    case.authority.grant_permission(
        SUBJECT,
        TENANT_A,
        "invoke",
        "procurement.approve_purchase_order",
        "approve",
        "team-1",
        actor="operator",
    )
    assert body(case.invoke_order(order, budget, "revocation-record-1"))["status"] == "COMMITTED"
    committed = case.state()
    case.authority.revoke_permission(
        SUBJECT,
        TENANT_A,
        "record",
        "procurement.approve_purchase_order",
        "approve",
        "team-1",
        actor="operator",
    )
    refused(case.record_execution("revocation-record-1"), "record refused")
    assert case.state() == committed


@pytest.mark.parametrize("backend", BACKENDS)
def test_replay_and_stale_ref_leave_no_second_write(tmp_path: Path, backend: str) -> None:
    case = build_case(backend, tmp_path / backend)
    order, budget = handles(case)
    first = body(case.invoke_order(order, budget))
    assert first["status"] == "COMMITTED"
    assert first["deduplicated"] is False
    assert case.state() == AFTER

    replay = body(case.invoke_order(order, budget))
    assert replay["deduplicated"] is True
    assert replay["execution_id"] == first["execution_id"]
    assert case.state() == AFTER
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (1, 1)

    stale = case.invoke_order(order, budget, "stale-after-commit")
    assert stale.is_error is True
    assert case.state() == AFTER
    assert len(case.writes.statements) == 2


@pytest.mark.parametrize("backend", BACKENDS)
def test_wrong_tenant_session_can_not_use_issued_ref(tmp_path: Path, backend: str) -> None:
    from codology.host.authority.login import LoginIdentity
    from codology.host.rpc import HostToolCall

    case = build_case(backend, tmp_path / backend)
    order, _ = handles(case)
    other = case.registry.open(
        LoginIdentity("cross-backend-tenant-b", 1),
        tenant="tenant-b",
        child="cross-backend-child",
        channel="cross-backend-pipe",
    )
    other_grants = case.registry.authorize(
        other, child="cross-backend-child", channel="cross-backend-pipe"
    )
    reply = case.read.dispatch(
        HostToolCall(
            "cross-tenant-resolve",
            "toolu-cross",
            "host_read_resolve",
            {"definition": "procurement.purchase_order", "handle": order},
        ),
        other_grants,
    )
    refused(reply, "read refused")
    assert case.state() == BEFORE
    assert not case.writes.statements


def test_environment_and_field_mapping_are_recorded(tmp_path: Path) -> None:
    sqlite = build_case("sqlite-field", tmp_path / "sqlite")
    postgres = build_case(POSTGRES, tmp_path / "postgres")

    for case in (sqlite, postgres):
        assert case.environment["python"].startswith("3.")
        assert case.environment["backend"] == case.backend
        assert "read_only" in case.environment
    assert "driver" in postgres.environment
    assert "server" in postgres.environment
    assert "isolation" in postgres.environment
    assert "schema" in postgres.environment
    assert sqlite.environment["driver"] == "sqlite3"

    # Both physical bindings rename every declared business column; the ledger
    # table is renamed while its adapter-owned columns stay fixed.
    assert ORDER_FIELDS.table == "po_doc"
    assert ORDER_FIELDS.physical("id") == "po_key"
    assert ORDER_FIELDS.physical("version") == "rev"
    assert ORDER_FIELDS.physical("tenant") == "tenant_id"
    assert ORDER_FIELDS.physical("scope") == "scope_id"
    assert ORDER_FIELDS.physical("status") == "po_status"
    assert ORDER_FIELDS.physical("created_at") == "created_epoch"
    assert FIELD_MAPS[1].table == "budget_doc"
    assert FIELD_MAPS[1].physical("reserved") == "reserved_minor"
