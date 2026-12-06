"""Mandatory safety groups on the same host path over both FIELD backends.

Split/wrong session, missing capability, read-only writer, a racing contender,
reconcile UNKNOWN and the ledger are driven through the exact host toolsets used
by the allow chain. PostgreSQL uses its real read-only role; SQLite has no DB
role, so that one axis is deliberately not fabricated on SQLite and is recorded
as such in the conformance record instead.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import psycopg
import pytest
from cross_backend_support import (
    BACKENDS,
    HANDLER_COUNTS,
    POSTGRES,
    TENANT_A,
    Case,
    body,
    build_case,
    first_handle,
    reset_counts,
)
from psycopg import sql

from codology.actions.binding import MissingCapability
from codology.host.authority.login import LoginIdentity
from codology.host.rpc import HostToolCall
from conformance.postgres import load_config

BEFORE: tuple[object, ...] = ("PENDING_APPROVAL", None, 1, 0, 1, 0, "PENDING_APPROVAL")


@pytest.fixture(autouse=True)
def _counts() -> None:
    reset_counts()


def handles(case: Case) -> tuple[str, str]:
    order, _ = first_handle(case.query("procurement.purchase_order"))
    budget, _ = first_handle(case.query("finance.budget"))
    return order, budget


def assert_no_write(case: Case, before: tuple[object, ...]) -> None:
    assert case.state() == before
    assert not case.writes.statements
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)


@pytest.mark.parametrize("backend", BACKENDS)
def test_wrong_session_is_refused_before_any_write(tmp_path: Path, backend: str) -> None:
    case = build_case(backend, tmp_path / backend, session="wrong_session")
    order, budget = handles(case)
    reply = case.invoke_order(order, budget)
    assert reply.is_error is True
    assert_no_write(case, BEFORE)


@pytest.mark.parametrize("backend", BACKENDS)
def test_missing_capability_refuses_at_binding(tmp_path: Path, backend: str) -> None:
    with pytest.raises(MissingCapability):
        build_case(backend, tmp_path / backend, capabilities=frozenset())


def test_read_only_writer_role_is_refused(tmp_path: Path) -> None:
    case = build_case(POSTGRES, tmp_path / POSTGRES, read_only=True)
    order, budget = handles(case)
    reply = case.invoke_order(order, budget)
    assert reply.is_error is True
    assert_no_write(case, BEFORE)


@pytest.mark.parametrize("backend", BACKENDS)
def test_racing_contender_rolls_back_the_whole_unit(tmp_path: Path, backend: str) -> None:
    case = build_case(backend, tmp_path / backend)
    order, budget = handles(case)
    config = load_config() if backend == POSTGRES else None
    if config is None:
        with closing(sqlite3.connect(case.root / "business.sqlite3")) as connection:
            connection.execute(
                "UPDATE po_doc SET rev = rev + 1 WHERE po_key = ? AND tenant_id = ?",
                ("PO-1", TENANT_A),
            )
            connection.commit()
    else:
        with closing(psycopg.connect(config.writer_dsn)) as connection:
            connection.execute(
                sql.SQL("SET search_path TO {}").format(sql.Identifier(case.environment["schema"]))
            )
            connection.execute(
                sql.SQL("UPDATE po_doc SET rev = rev + 1 WHERE po_key = %s AND tenant_id = %s"),
                ("PO-1", TENANT_A),
            )
            connection.commit()
    contended = case.state()
    assert contended[2] == 2
    reply = case.invoke_order(order, budget, "contended-invoke")
    assert reply.is_error is True
    assert case.state() == contended
    assert not case.writes.statements
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)


@pytest.mark.parametrize("backend", BACKENDS)
def test_reconcile_missing_key_is_unknown_without_handler(tmp_path: Path, backend: str) -> None:
    case = build_case(backend, tmp_path / backend)
    reply = case.record_execution("never-committed-key")
    assert reply.is_error is False
    assert body(reply)["status"] == "UNKNOWN"
    assert case.state() == BEFORE
    assert (HANDLER_COUNTS["root"], HANDLER_COUNTS["child"]) == (0, 0)


@pytest.mark.parametrize("backend", BACKENDS)
def test_ledger_commits_once_and_is_not_shared_across_tenants(tmp_path: Path, backend: str) -> None:
    case = build_case(backend, tmp_path / backend)
    order, budget = handles(case)
    assert body(case.invoke_order(order, budget))["status"] == "COMMITTED"
    assert case.state()[5] == 1
    once = case.state()

    other = case.registry.open(
        LoginIdentity("cross-backend-tenant-b", 1),
        tenant="tenant-b",
        child="cross-backend-child",
        channel="cross-backend-pipe",
    )
    other_grants = case.registry.authorize(
        other, child="cross-backend-child", channel="cross-backend-pipe"
    )
    reply = case.record.dispatch(
        HostToolCall(
            "cross-tenant-record",
            "toolu-cross-record",
            "host_business_record",
            {"request_key": "cross-backend-approve-1"},
        ),
        other_grants,
    )
    assert reply.is_error is True or body(reply)["status"] == "UNKNOWN"
    assert case.state() == once
