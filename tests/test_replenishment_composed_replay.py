"""Composed root replay: a scoped key returns its stored root result, once.

The coordinating root commits through the same core request ledger as
every invoke: tenant, principal and action scope the key; the action
revision and the canonical intent fingerprint bind what may replay. A
new process over the same file with the same scope, revision, intent
and key receives the stored root execution and creates nothing; the
same key with a changed intent is key misuse and receives no stored
result; the same key under a different principal scope or through the
pre-existing order action is not the root's replay at all — that
attempt receives no stored result and commits nothing, because the
business table's unique request key rolls its staging back, while the
original scope keeps replaying its own record; the same key on an
independent target commits and replays there independently. Evidence
is an independent read-only observer over orders and
ledger plus, where available, the host plan judgment count and the
replay classification — never a comparison of order identities across
stores, which may coincide without any dedup.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult
from codology.read.query import Principal, ReadGrant
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
)
from examples.replenishment.binding import (
    ORDERER_IDENTITY,
    SCOPE,
    TENANT,
    read_permission,
)
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import PRODUCT, PURCHASE_ORDER, SUPPLIER, WAREHOUSE
from examples.replenishment.runtime import (
    OrderContext,
    OrderRefused,
    _guarded_shortage,  # pyright: ignore[reportPrivateUsage]
    create_composed_order_context,
    invoke_composed_order,
    place_composed_order,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
_REQUEST_KEY = "composed-replay-1"
_OTHER_IDENTITY = "lab-orderer-second"
_DEFINITIONS = (WAREHOUSE, SUPPLIER, PRODUCT, PURCHASE_ORDER)

type Observed = tuple[tuple[tuple[Any, ...], ...], tuple[tuple[Any, ...], ...]]
_COMPOSED_SCRIPT = """
import json
import sys
from pathlib import Path

from examples.replenishment.runtime import place_composed_order

calls = 0


def record_plan(writes, creates):
    global calls
    calls += 1


report = place_composed_order(
    Path(sys.argv[1]), sys.argv[2], authorize_plan=record_plan
)
print(
    json.dumps(
        {
            "order_id": report.order_id,
            "request_key": report.request_key,
            "product_id": report.product_id,
            "quantity": report.quantity,
            "authorize_calls": calls,
        }
    )
)
"""


def _journey_database(tmp_path: Path, name: str = "composed-replay.sqlite3") -> Path:
    return create_fixture_database(tmp_path / name)


def _observed(database: Path) -> Observed:
    """Orders and ledger over one file, via a fresh read-only connection."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        orders = tuple(
            connection.execute(
                "SELECT id, tenant, scope, product_id, warehouse_id, supplier_id, "
                "quantity, request_key, version FROM purchase_orders ORDER BY id"
            ).fetchall()
        )
        ledger = tuple(
            connection.execute(
                "SELECT tenant, principal, action, action_version, request_key, "
                "intent_fingerprint, execution_id, status FROM request_ledger "
                "ORDER BY action, principal"
            ).fetchall()
        )
    return (orders, ledger)


def _invoke_root(
    database: Path,
    *,
    quantity: int = 7,
    request_key: str = _REQUEST_KEY,
    context: OrderContext | None = None,
) -> tuple[ActionResult, list[tuple[GuardedCreate, ...]]]:
    """Invoke the root under a freshly assembled composed context.

    Each call re-reads the guarded proposal through a new context and
    wiring over the same file, so a later call stands in for a restarted
    process over durable state, not for retained in-memory answers.
    """
    seen: list[tuple[GuardedCreate, ...]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append(creates)

    context, _product, product_ref, warehouse_ref, supplier_ref, proposal = _guarded_shortage(
        database, context or create_composed_order_context(database)
    )
    result = invoke_composed_order(
        context,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=quantity,
        reason=proposal.reason,
        request_key=request_key,
        authorize_plan=record_plan,
    )
    return result, seen


def _other_scope_context(context: OrderContext) -> OrderContext:
    """The same composed authority under a different principal scope."""
    principal = Principal(_OTHER_IDENTITY, TENANT, context.principal.permissions)
    grants = MappingProxyType(
        {
            definition: ReadGrant(
                _OTHER_IDENTITY,
                definition,
                TENANT,
                (SCOPE,),
                read_permission(definition),
            )
            for definition in _DEFINITIONS
        }
    )
    return replace(context, principal=principal, grants=grants)


def _composed_in_new_process(database: Path, request_key: str) -> dict[str, Any]:
    completed = subprocess.run(
        [sys.executable, "-c", _COMPOSED_SCRIPT, str(database), request_key],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def _order_in_new_process(database: Path, request_key: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "examples.replenishment",
            "order",
            "--db",
            str(database),
            "--request-key",
            request_key,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def _order_replayed(completed: subprocess.CompletedProcess[str]) -> bool:
    lines = completed.stdout.splitlines()
    return bool(lines) and lines[0].startswith("replay:")


def test_new_process_replays_root_result_without_new_rows(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    assert _observed(database) == ((), ())

    first = _composed_in_new_process(database, _REQUEST_KEY)
    # A fresh commit plans and judges the child's create twice.
    assert first["authorize_calls"] == 2
    committed = _observed(database)
    assert [len(rows) for rows in committed] == [1, 1]
    ledger_row = committed[1][0]
    assert ledger_row[:5] == (
        TENANT,
        ORDERER_IDENTITY,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version,
        _REQUEST_KEY,
    )
    assert ledger_row[7] == "COMMITTED"

    # A new interpreter over the same file: the stored result comes back
    # and the plan is never judged again, because no handler ran.
    second = _composed_in_new_process(database, _REQUEST_KEY)
    assert second["authorize_calls"] == 0
    assert {key: second[key] for key in second if key != "authorize_calls"} == {
        key: first[key] for key in first if key != "authorize_calls"
    }
    assert _observed(database) == committed


def test_restart_replays_stored_execution_under_same_scope_revision_intent(
    tmp_path: Path,
) -> None:
    database = _journey_database(tmp_path)
    first, first_seen = _invoke_root(database)
    assert first.attempt.code == "COMMITTED"
    assert first.execution is not None
    assert first.execution.deduplicated is False
    assert len(first_seen) == 2
    committed = _observed(database)
    assert committed[1][0][6] == first.execution.execution_id

    replayed, replay_seen = _invoke_root(database)
    assert replayed.attempt.code == "COMMITTED"
    assert replayed.execution is not None
    assert replayed.execution.deduplicated is True
    assert replayed.execution.execution_id == first.execution.execution_id
    assert replayed.execution.action == PLACE_PURCHASE_ORDER_FROM_PROPOSAL
    assert replayed.execution.committed[0].key == committed[0][0][0]
    assert replay_seen == []
    assert _observed(database) == committed


def test_same_key_changed_intent_receives_no_stored_result(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    first, _seen = _invoke_root(database)
    assert first.attempt.code == "COMMITTED"
    committed = _observed(database)
    stored_fingerprint = committed[1][0][5]

    # Same scope, revision and key; only the intent (quantity) changes.
    changed, seen = _invoke_root(database, quantity=8)
    assert changed.attempt.code == "DENIED"
    assert changed.attempt.reason == "KEY_MISUSE"
    assert changed.execution is None
    assert changed.attempt.intent_fingerprint != stored_fingerprint
    assert seen == []
    assert _observed(database) == committed


def test_same_key_under_other_principal_scope_receives_no_stored_result(
    tmp_path: Path,
) -> None:
    database = _journey_database(tmp_path)
    first, _seen = _invoke_root(database)
    assert first.attempt.code == "COMMITTED"
    assert first.execution is not None
    committed = _observed(database)

    context = _other_scope_context(create_composed_order_context(database))
    other, other_seen = _invoke_root(database, context=context)
    # A different ledger scope does not receive the first scope's result:
    # the attempt begins its own planning (the plan is judged once) and
    # is then refused — the business table's unique request key rolls
    # the staged create back, leaving the original order and ledger
    # row exactly as committed.
    assert other.attempt.code == "DENIED"
    assert other.execution is None
    assert len(other_seen) == 1
    assert _observed(database) == committed

    # The original scope still replays its own stored execution.
    replayed, replay_seen = _invoke_root(database)
    assert replayed.execution is not None
    assert replayed.execution.deduplicated is True
    assert replayed.execution.execution_id == first.execution.execution_id
    assert replay_seen == []
    assert _observed(database) == committed


def test_same_key_on_independent_target_commits_there_not_from_first(
    tmp_path: Path,
) -> None:
    first_target = _journey_database(tmp_path, "first.sqlite3")
    second_target = _journey_database(tmp_path, "second.sqlite3")
    assert _observed(first_target) == ((), ())
    assert _observed(second_target) == ((), ())

    first = _composed_in_new_process(first_target, _REQUEST_KEY)
    assert first["authorize_calls"] == 2
    first_committed = _observed(first_target)
    assert [len(rows) for rows in first_committed] == [1, 1]
    assert _observed(second_target) == ((), ())

    # Same key and intent on an independently created target: a fresh
    # commit recorded in that target's own ledger. Order identities are
    # deliberately not compared across stores — coincidence is not dedup.
    second = _composed_in_new_process(second_target, _REQUEST_KEY)
    assert second["authorize_calls"] == 2
    second_committed = _observed(second_target)
    assert [len(rows) for rows in second_committed] == [1, 1]
    assert _observed(first_target) == first_committed
    # The same intent is recorded independently in each store's ledger.
    assert first_committed[1][0][5] == second_committed[1][0][5]
    assert first_committed[1][0][6] != second_committed[1][0][6]


def test_existing_order_key_is_not_migrated_to_root(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)

    committed = _order_in_new_process(database, _REQUEST_KEY)
    assert committed.returncode == 0, committed.stderr
    assert not _order_replayed(committed)
    after_order = _observed(database)
    assert [len(rows) for rows in after_order] == [1, 1]
    assert after_order[1][0][2] == CREATE_PURCHASE_ORDER.identity

    # The existing entry still replays within its own scope on re-run.
    replayed = _order_in_new_process(database, _REQUEST_KEY)
    assert replayed.returncode == 0, replayed.stderr
    assert _order_replayed(replayed)
    assert _observed(database) == after_order

    # The same key through the root is a different action scope: the
    # root does not receive the existing entry's result. Its own attempt
    # is refused and rolled back by the business table's unique request
    # key, so the existing entry's order and ledger row stand alone.
    seen: list[tuple[GuardedCreate, ...]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append(creates)

    with pytest.raises(OrderRefused) as excinfo:
        place_composed_order(database, _REQUEST_KEY, authorize_plan=record_plan)
    assert excinfo.value.code == "DENIED"
    assert len(seen) == 1
    assert _observed(database) == after_order

    # The root itself still commits and replays on the same file under
    # its own key, in its own action scope beside the existing entry.
    root_key = "composed-replay-root-1"
    report = place_composed_order(database, root_key, authorize_plan=record_plan)
    assert report.request_key == root_key
    assert len(seen) == 3
    orders, ledger = _observed(database)
    assert [len(rows) for rows in (orders, ledger)] == [2, 2]
    assert {row[2] for row in ledger} == {
        CREATE_PURCHASE_ORDER.identity,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
    }
    assert len({row[5] for row in ledger}) == 2

    root_committed = (orders, ledger)
    again = _composed_in_new_process(database, root_key)
    assert again["authorize_calls"] == 0
    assert again["order_id"] == report.order_id
    assert _observed(database) == root_committed


def test_root_key_does_not_replay_through_existing_order_entry(tmp_path: Path) -> None:
    database = _journey_database(tmp_path)
    seen: list[tuple[GuardedCreate, ...]] = []

    def record_plan(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        seen.append(creates)

    place_composed_order(database, _REQUEST_KEY, authorize_plan=record_plan)
    assert len(seen) == 2
    after_root = _observed(database)
    assert [len(rows) for rows in after_root] == [1, 1]
    assert after_root[1][0][2] == PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity

    # The existing entry does not receive the root's stored result under
    # the same key: its attempt is refused and rolled back by the
    # business table's unique request key, and the root's record stands
    # alone.
    committed = _order_in_new_process(database, _REQUEST_KEY)
    assert committed.returncode != 0
    assert not _order_replayed(committed)
    assert _observed(database) == after_root

    # Under its own key the existing entry still commits on the same
    # file, and its re-run then replays in its own scope, unchanged.
    order_key = "composed-replay-order-1"
    committed = _order_in_new_process(database, order_key)
    assert committed.returncode == 0, committed.stderr
    assert not _order_replayed(committed)
    orders, ledger = _observed(database)
    assert [len(rows) for rows in (orders, ledger)] == [2, 2]
    assert {row[2] for row in ledger} == {
        CREATE_PURCHASE_ORDER.identity,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
    }

    after_order = (orders, ledger)
    replayed = _order_in_new_process(database, order_key)
    assert replayed.returncode == 0, replayed.stderr
    assert _order_replayed(replayed)
    assert _observed(database) == after_order
