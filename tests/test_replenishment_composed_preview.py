"""Composed replenishment preview: the effect-declaring root is outside preview.

The coordinating root declares a submission effect, and effect-declaring
actions sit outside the preview planning contract: their meaning is
completed only by publication in the committing transaction. The composed
preview therefore returns a typed denial carrying no plan before any
handler runs — the plan authority is never consulted, and no order row, no
ledger entry and no outbox intent appears. The refused preview claims
nothing, so the same request key still commits through a separate composed
invoke afterwards. An independent read-only observer sees orders, ledger
and outbox before and after every case.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from codology.actions.planning import preview_result
from codology.actions.ports import GuardedCreate, GuardedWrite
from examples.replenishment.action import PLACE_PURCHASE_ORDER_FROM_PROPOSAL
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.runtime import (
    _ReadOnlyOrderProvider,  # pyright: ignore[reportPrivateUsage]
    place_composed_order,
    preview_composed_order,
)
from tests.test_replenishment_parent_child_bind import (
    _observed,  # pyright: ignore[reportPrivateUsage]
    _parameters,  # pyright: ignore[reportPrivateUsage]
    _principal,  # pyright: ignore[reportPrivateUsage]
    _setup,  # pyright: ignore[reportPrivateUsage]
)

_REQUEST_KEY = "composed-preview-1"
_PRODUCT_ID = "product-1"
_EFFECT_DETAIL = "an effect-declaring action is outside the preview planning contract."

AuthorizePlan = Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]


def _journey_database(tmp_path: Path) -> Path:
    return create_fixture_database(tmp_path / "composed-preview.sqlite3")


def _digest(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def _outbox_rows(database: Path) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        return tuple(connection.execute("SELECT id, dedup_id, status FROM outbox").fetchall())


def test_composed_preview_denies_effect_root_then_invoke_commits(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    before = _observed(database)
    digest_before = _digest(database)
    seen: list[tuple[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append((writes, creates))

    result = preview_composed_order(database, _REQUEST_KEY, authorize_plan=record_plan)

    assert result.kind == "denied"
    assert result.detail == _EFFECT_DETAIL
    assert result.creates == () and result.writes == () and result.children == ()
    assert not result.would_create
    assert _PRODUCT_ID not in repr(result)
    # The planning contract refuses before any handler or plan authority
    # runs, and nothing is claimed: no row, no ledger, no intent, no change.
    assert seen == []
    assert _observed(database) == before == ((), ())
    assert _outbox_rows(database) == ()
    assert _digest(database) == digest_before

    # The refused preview claimed nothing and granted nothing: the same key
    # still commits through the separate invoke.
    report = place_composed_order(database, _REQUEST_KEY)

    assert (report.product_id, report.quantity, report.request_key) == (
        _PRODUCT_ID,
        7,
        _REQUEST_KEY,
    )
    orders, ledger = _observed(database)
    assert orders == (
        (TENANT, SCOPE, _PRODUCT_ID, "warehouse-1", "supplier-1", 7, _REQUEST_KEY, 1),
    )
    assert len(ledger) == 1
    assert ledger[0][2] == PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity
    assert len(_outbox_rows(database)) == 1


def test_composed_preview_denied_without_child_permission_and_no_plan(tmp_path: Path) -> None:
    database, context, wiring = _setup(tmp_path)
    before = _observed(database)
    seen: list[tuple[GuardedCreate, ...]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append(creates)

    result = preview_result(
        linked=wiring.linked,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        bound=wiring.bound,
        provider=_ReadOnlyOrderProvider(wiring.provider),
        principal=_principal(context, child_permission=False),
        grants=context.grants,
        parameters=_parameters(context),
        authorize_plan=record_plan,
    )

    assert result.kind == "denied"
    assert result.detail == _EFFECT_DETAIL
    assert result.creates == () and result.writes == () and result.children == ()
    assert _PRODUCT_ID not in repr(result)
    assert seen == []
    assert _observed(database) == before
    assert _outbox_rows(database) == ()


@pytest.mark.parametrize("request_key", ["", "   "])
def test_composed_preview_rejects_empty_request_key(tmp_path: Path, request_key: str) -> None:
    database = _journey_database(tmp_path)

    with pytest.raises(ValueError, match="request_key must be a non-empty string"):
        preview_composed_order(database, request_key)

    assert _observed(database) == ((), ())
    assert _outbox_rows(database) == ()
