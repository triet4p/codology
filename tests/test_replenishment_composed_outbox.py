"""Composed replenishment root: the submission intent commits with the order.

The root declares one typed submission effect and enqueues it after the
child registers its create, taking the created row identity the child
returns through the declared call. The engine writes the intent in the
same transaction as the child's order row and the root's ledger entry:
a plan denial before staging, a revoked authority at the commit recheck
and a business rejection all leave none of the three rows behind, and a
deployment or provider missing its outbox session, capability or dedup
store refuses instead of silently committing a local-only order. An
independent read-only observer reads all three tables directly.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from codology import bind_action, snapshot
from codology.actions.binding import (
    OUTBOX_RESOURCE,
    Capability,
    EffectSessionMismatch,
    Enlistment,
    MissingCapability,
    Provider,
)
from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.adapters.sqlite.provider import SQLiteProvider
from examples.replenishment.action import (
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PURCHASE_ORDER_SUBMISSION,
    link_order_model,
)
from examples.replenishment.binding import ORDER_BINDINGS, PROVIDER_NAME, SESSION
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import (
    PRODUCT,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)
from examples.replenishment.order_binding import composed_order_deployment
from examples.replenishment.order_context import invoke_create_order
from examples.replenishment.runtime import (
    OrderRefused,
    place_composed_order,
)
from tests.test_replenishment_parent_child_bind import (
    _invoke_root,  # pyright: ignore[reportPrivateUsage]
    _setup,  # pyright: ignore[reportPrivateUsage]
)

_REQUEST_KEY = "composed-outbox-1"
_PRODUCT_ID = "product-1"


def _journey_database(tmp_path: Path) -> Path:
    return create_fixture_database(tmp_path / "composed-outbox.sqlite3")


def _trio(database: Path) -> tuple[tuple[tuple[object, ...], ...], ...]:
    """Orders, ledger and outbox rows as an independent observer reads them."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        orders = tuple(
            connection.execute(
                "SELECT id, product_id, warehouse_id, supplier_id, quantity, request_key "
                "FROM purchase_orders ORDER BY id"
            ).fetchall()
        )
        ledger = tuple(
            connection.execute(
                "SELECT execution_id, status FROM request_ledger ORDER BY request_key"
            ).fetchall()
        )
        outbox = tuple(
            connection.execute(
                "SELECT id, dedup_id, payload, status FROM outbox ORDER BY id"
            ).fetchall()
        )
    return orders, ledger, outbox


def _empty(database: Path) -> bool:
    return _trio(database) == ((), (), ())


def test_commit_writes_order_ledger_and_one_intent_together(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    assert _empty(database)

    report = place_composed_order(database, _REQUEST_KEY)

    orders, ledger, outbox = _trio(database)
    assert len(orders) == 1
    order_id = orders[0][0]
    assert order_id == report.order_id
    assert orders[0][1:] == (_PRODUCT_ID, "warehouse-1", "supplier-1", 7, _REQUEST_KEY)
    assert len(ledger) == 1
    execution_id, ledger_status = ledger[0]
    assert ledger_status == "COMMITTED"
    assert len(outbox) == 1
    intent_id, dedup_id, raw_document, intent_status = outbox[0]
    document = cast(dict[str, object], json.loads(cast(str, raw_document)))
    assert intent_id == f"{execution_id}:{PURCHASE_ORDER_SUBMISSION.identity}"
    assert document["effect"] == {
        "identity": PURCHASE_ORDER_SUBMISSION.identity,
        "version": PURCHASE_ORDER_SUBMISSION.version,
    }
    assert document["execution_id"] == execution_id
    assert document["action"] == {
        "identity": PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        "version": PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version,
    }
    assert document["approver"] is None
    assert document["dedup_id"] == dedup_id
    assert isinstance(dedup_id, str) and len(dedup_id) == 64
    assert document["payload"] == {
        "local_order_key": order_id,
        "product_id": _PRODUCT_ID,
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 7,
        "request_key": _REQUEST_KEY,
    }
    assert intent_status == "PENDING"


def test_plan_denial_before_staging_writes_none_of_the_three(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)

    def deny(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        raise PermissionError("plan denied")

    with pytest.raises(OrderRefused) as excinfo:
        place_composed_order(database, _REQUEST_KEY, authorize_plan=deny)

    assert excinfo.value.code == "DENIED"
    assert _empty(database)


def test_recheck_denial_after_staging_rolls_back_all_three(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    calls = 0

    def deny_at_recheck(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise PermissionError("authority revoked while the unit staged")

    with pytest.raises(OrderRefused) as excinfo:
        place_composed_order(database, _REQUEST_KEY, authorize_plan=deny_at_recheck)

    assert excinfo.value.code == "DENIED"
    assert calls == 2
    assert _empty(database)


def test_business_rejection_writes_none_of_the_three(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path, "outbox-rejected.sqlite3")

    result = _invoke_root(wiring=wiring, context=context, quantity=0)

    assert result.attempt.code == "REJECTED"
    assert result.attempt.detail == "quantity_must_be_positive"
    assert _empty(database)


def test_same_request_replays_one_intent_other_request_mints_its_own(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)

    first = place_composed_order(database, _REQUEST_KEY)
    after_first = _trio(database)
    replay = place_composed_order(database, _REQUEST_KEY)

    assert replay.order_id == first.order_id
    assert _trio(database) == after_first
    orders, _ledger, outbox = after_first
    assert len(orders) == 1 and len(outbox) == 1

    second = place_composed_order(database, "composed-outbox-2")
    orders, ledger, outbox = _trio(database)
    assert len(orders) == 2 and len(ledger) == 2 and len(outbox) == 2
    assert second.order_id != first.order_id
    dedup_ids = {row[1] for row in outbox}
    assert len(dedup_ids) == 2
    payloads = [
        cast(dict[str, object], cast(dict[str, object], json.loads(cast(str, row[2])))["payload"])
        for row in outbox
    ]
    assert {payload["local_order_key"] for payload in payloads} == {row[0] for row in orders}
    assert {payload["request_key"] for payload in payloads} == {
        _REQUEST_KEY,
        "composed-outbox-2",
    }


def test_provider_without_dedup_store_refuses_the_whole_commit(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path, "outbox-no-dedup.sqlite3")
    unconfigured = replace(
        wiring,
        provider=SQLiteProvider(database, SESSION, ORDER_BINDINGS),
    )

    result = _invoke_root(wiring=unconfigured, context=context)

    assert result.attempt.code == "UNKNOWN"
    assert result.attempt.reason == "NOT_COMMITTED"
    assert _empty(database)


def test_binding_refuses_missing_outbox_capability_enlistment_and_session(
    tmp_path: Path,
) -> None:
    database = _journey_database(tmp_path)
    published = snapshot(link_order_model())
    deployment = composed_order_deployment()

    no_capability = replace(
        deployment,
        providers=(
            Provider(
                PROVIDER_NAME,
                "sqlite",
                frozenset({Capability.ATOMIC_TRANSACTION}),
                "sqlite:outbox",
            ),
        ),
    )
    with pytest.raises(MissingCapability, match="outbox"):
        bind_action(published, no_capability, PLACE_PURCHASE_ORDER_FROM_PROPOSAL)

    no_enlistment = replace(
        deployment,
        enlistments=tuple(
            item for item in deployment.enlistments if item.resource != OUTBOX_RESOURCE
        ),
    )
    with pytest.raises(EffectSessionMismatch, match="enlistment"):
        bind_action(published, no_enlistment, PLACE_PURCHASE_ORDER_FROM_PROPOSAL)

    split_session = replace(
        deployment,
        enlistments=tuple(
            Enlistment(item.resource, item.provider, "sqlite:elsewhere")
            if item.resource == OUTBOX_RESOURCE
            else item
            for item in deployment.enlistments
        ),
    )
    with pytest.raises(EffectSessionMismatch, match="same transaction"):
        bind_action(published, split_session, PLACE_PURCHASE_ORDER_FROM_PROPOSAL)

    assert _empty(database)


def test_child_only_creation_writes_no_intent(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path, "outbox-child-only.sqlite3")
    product = context.read_row(PRODUCT, Product, _PRODUCT_ID)
    result = invoke_create_order(
        context,
        product=product.as_ref(),
        warehouse=context.read_ref(
            WAREHOUSE,
            Warehouse,
            cast(str, product.values["warehouse_id"]),
        ),
        supplier=context.read_ref(
            SUPPLIER,
            Supplier,
            cast(str, product.values["supplier_id"]),
        ),
        quantity=7,
        reason="shortage",
        request_key="child-only-1",
    )

    assert result.attempt.code == "COMMITTED"
    orders, ledger, outbox = _trio(database)
    assert len(orders) == 1 and len(ledger) == 1
    assert outbox == ()
    assert wiring.bound.action == PLACE_PURCHASE_ORDER_FROM_PROPOSAL
