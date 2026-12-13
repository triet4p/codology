"""Published ``order`` on the lab PostgreSQL profile, observed independently.

Env-gated on ``REPL_LAB_PG_URL`` (the lab owner connection, used only by
this fixture's observer session and never printed): the published
``order --profile postgres-lab`` path binds the guarded-create selection,
invokes the same order Action through the engine exactly once per scoped
request key, and reads the committed purchase order back through a fresh
typed reader. A profile selection without the create capability refuses
at bind with no row and no ledger entry. Replay through a new process
returns the stored result; the same key with a changed intent is refused
as key misuse. It skips when the env is absent; a skip is never evidence.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import psycopg
import pytest
from psycopg import sql

from codology.actions.results import KEY_MISUSE_DETAIL
from codology.adapters.postgres.binding import PostgresCapability
from examples.replenishment.action import CREATE_PURCHASE_ORDER
from examples.replenishment.read_profile import (
    ProfileRefused,
    bind_postgres_lab_order,
)
from examples.replenishment.runtime import (
    ORDERER_IDENTITY,
    OrderRefused,
    place_postgres_order,
)
from tests.test_postgres_create import (
    _counts,  # pyright: ignore[reportPrivateUsage]
    _grant_missing,  # pyright: ignore[reportPrivateUsage]
    _qualified,  # pyright: ignore[reportPrivateUsage]
)

pytestmark = pytest.mark.skipif(
    not os.environ.get("REPL_LAB_PG_URL"),
    reason="REPL_LAB_PG_URL is not set; the lab PostgreSQL order publish case is not evaluated.",
)

REPO_ROOT = Path(__file__).resolve().parents[1]
_RUN = uuid.uuid4().hex[:8]
_PATTERN = f"publish-{_RUN}-%"


@pytest.fixture(scope="module")
def owner() -> Iterator[psycopg.Connection[tuple[Any, ...]]]:
    connection = psycopg.connect(os.environ["REPL_LAB_PG_URL"], autocommit=True)
    _grant_missing(connection, "repl_reader")
    _grant_missing(connection, "repl_writer")
    try:
        yield connection
    finally:
        connection.execute(
            sql.SQL("DELETE FROM {} WHERE request_key LIKE %s").format(
                _qualified("purchase_orders")
            ),
            (_PATTERN,),
        )
        connection.execute(
            sql.SQL("DELETE FROM {} WHERE principal = %s AND request_key LIKE %s").format(
                _qualified("request_ledger")
            ),
            (ORDERER_IDENTITY, _PATTERN),
        )
        connection.close()


def _order_rows(
    owner_connection: psycopg.Connection[tuple[Any, ...]], request_key: str
) -> list[tuple[Any, ...]]:
    return owner_connection.execute(
        sql.SQL(
            "SELECT id, tenant, scope, version, quantity, product_id, warehouse_id, "
            "supplier_id, request_key FROM {} WHERE request_key = %s"
        ).format(_qualified("purchase_orders")),
        (request_key,),
    ).fetchall()


def test_order_profile_without_create_capability_refuses_at_bind(
    owner: psycopg.Connection[tuple[Any, ...]],
) -> None:
    before = _counts(owner)
    with pytest.raises(ProfileRefused, match="guarded-create capability is not selected"):
        bind_postgres_lab_order(
            capabilities=frozenset(
                {PostgresCapability.READ_REF, PostgresCapability.LINK, PostgresCapability.ATOMIC}
            )
        )
    assert _counts(owner) == before


def _set_table_privilege(
    owner_connection: psycopg.Connection[tuple[Any, ...]],
    *,
    grant: bool,
    role: str,
    privilege: Literal["INSERT", "SELECT"],
    table: str,
) -> None:
    statement = sql.SQL("GRANT {} ON {} TO {}") if grant else sql.SQL("REVOKE {} ON {} FROM {}")
    owner_connection.execute(
        statement.format(sql.SQL(privilege), _qualified(table), sql.Identifier(role))
    )


def test_order_bind_refuses_when_a_lab_grant_is_revoked(
    owner: psycopg.Connection[tuple[Any, ...]],
) -> None:
    before = _counts(owner)
    cases: tuple[tuple[str, Literal["INSERT", "SELECT"], str, str], ...] = (
        ("repl_writer", "INSERT", "purchase_orders", "repl_writer lacks INSERT on repl_lab"),
        ("repl_reader", "SELECT", "purchase_orders", "repl_reader lacks SELECT on repl_lab"),
    )
    for role, privilege, table, message in cases:
        _set_table_privilege(owner, grant=False, role=role, privilege=privilege, table=table)
        try:
            with pytest.raises(ProfileRefused, match=message):
                bind_postgres_lab_order()
        finally:
            _set_table_privilege(owner, grant=True, role=role, privilege=privilege, table=table)
        assert _counts(owner) == before


def test_place_postgres_order_commits_replays_and_refuses_key_mismatch(
    owner: psycopg.Connection[tuple[Any, ...]],
) -> None:
    request_key = f"publish-{_RUN}-order"
    before = _counts(owner)
    outcome = place_postgres_order(request_key)
    assert outcome.deduplicated is False
    assert outcome.order.id == outcome.order_id
    assert outcome.order.request_key == request_key
    assert outcome.order.quantity == outcome.quantity > 0
    assert outcome.order.product.id == outcome.product_id
    assert _counts(owner) == (before[0] + 1, before[1] + 1)

    rows = _order_rows(owner, request_key)
    assert len(rows) == 1
    row = rows[0]
    assert str(row[0]) == outcome.order_id
    assert (str(row[1]), str(row[2]), int(row[3]), int(row[4])) == (
        "lab",
        "lab",
        1,
        outcome.quantity,
    )
    assert str(row[5]) == outcome.order.product.id
    assert str(row[6]) == outcome.order.warehouse.id
    assert str(row[7]) == outcome.order.supplier.id
    ledger = owner.execute(
        sql.SQL(
            "SELECT principal, action, status FROM {} WHERE principal = %s AND request_key = %s"
        ).format(_qualified("request_ledger")),
        (ORDERER_IDENTITY, request_key),
    ).fetchall()
    assert [(str(r[0]), str(r[1]), str(r[2])) for r in ledger] == [
        (ORDERER_IDENTITY, CREATE_PURCHASE_ORDER.identity, "COMMITTED")
    ]

    replay = place_postgres_order(request_key)
    assert replay.deduplicated is True
    assert replay.order_id == outcome.order_id
    assert replay.order == outcome.order
    assert _counts(owner) == (before[0] + 1, before[1] + 1)

    saved = owner.execute(
        sql.SQL(
            "SELECT on_hand, target_stock, version FROM {} WHERE tenant = %s AND id = %s"
        ).format(_qualified("products")),
        ("lab", outcome.product_id),
    ).fetchone()
    assert saved is not None
    try:
        owner.execute(
            sql.SQL(
                "UPDATE {} SET on_hand = %s, version = %s WHERE tenant = %s AND id = %s"
            ).format(_qualified("products")),
            (int(saved[0]) - 2, int(saved[2]) + 1, "lab", outcome.product_id),
        )
        with pytest.raises(OrderRefused) as refused:
            place_postgres_order(request_key)
        assert refused.value.code == "DENIED"
        assert KEY_MISUSE_DETAIL in str(refused.value)
        assert _counts(owner) == (before[0] + 1, before[1] + 1)
        assert len(_order_rows(owner, request_key)) == 1
    finally:
        owner.execute(
            sql.SQL(
                "UPDATE {} SET on_hand = %s, target_stock = %s, version = %s "
                "WHERE tenant = %s AND id = %s"
            ).format(_qualified("products")),
            (int(saved[0]), int(saved[1]), int(saved[2]), "lab", outcome.product_id),
        )


def test_order_command_publishes_and_replays_through_a_new_process(
    owner: psycopg.Connection[tuple[Any, ...]],
) -> None:
    request_key = f"publish-{_RUN}-cli"
    before = _counts(owner)
    first = subprocess.run(
        [
            sys.executable,
            "-m",
            "examples.replenishment",
            "order",
            "--profile",
            "postgres-lab",
            "--request-key",
            request_key,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert first.returncode == 0, first.stderr
    assert first.stderr == ""
    report = json.loads(first.stdout)
    assert report["request_key"] == request_key
    assert int(report["quantity"]) > 0
    assert _counts(owner) == (before[0] + 1, before[1] + 1)
    assert len(_order_rows(owner, request_key)) == 1

    second = subprocess.run(
        [
            sys.executable,
            "-m",
            "examples.replenishment",
            "order",
            "--profile",
            "postgres-lab",
            "--request-key",
            request_key,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert second.returncode == 0, second.stderr
    lines = second.stdout.splitlines()
    assert lines[0].startswith(f"replay: stored result returned for request key {request_key!r}")
    assert json.loads("\n".join(lines[1:])) == report
    assert _counts(owner) == (before[0] + 1, before[1] + 1)
    assert len(_order_rows(owner, request_key)) == 1
