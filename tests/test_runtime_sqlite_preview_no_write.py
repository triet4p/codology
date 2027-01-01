"""Decision and preview write nothing on the file-backed SQLite profile.

Every table of the fixture database — warehouses, suppliers, products,
purchase orders, request ledger and outbox — is dumped from an independent
read-only SQLite connection before and after computing decisions,
proposals and both preview entry points. The rows and schema stay identical,
no ledger row claims the previewed request key, and no outbox intent is
enqueued; previewed values match the order and effect a subsequent real
invoke commits under the same key. That invoke is a fresh execution (not a
replay stub) and creates exactly one order, one ledger entry and, for the
composed root, one outbox intent. A preview without sufficient authority is
denied with no plan, no writes and no key consumption.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.actions.planning import PreviewResult, preview_result
from codology.actions.ports import Assignment, GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import (
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.session import HostSession, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadGrant
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION,
    PURCHASE_ORDER_SUBMISSION,
)
from examples.replenishment.binding import SCOPE, TENANT
from examples.replenishment.decision import decide_database
from examples.replenishment.explained_proposals import proposals_for_database
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import PRODUCT, PURCHASE_ORDER
from examples.replenishment.order_binding import bind_composed_order, bind_order
from examples.replenishment.order_context import (
    OrderContext,
    create_composed_order_context,
    create_order_context,
    invoke_composed_order,
    invoke_create_order,
)
from examples.replenishment.reserved_fixture import create_reserved_fixture_database
from examples.replenishment.runtime import (
    _ReadOnlyOrderProvider,  # pyright: ignore[reportPrivateUsage]
    guarded_snapshot,
    preview_composed_order,
    preview_order,
)

_REQUEST_KEY = "preview-no-write-1"
_DENIED_KEY = "preview-no-write-denied-1"
_REQUIRED_TABLES = (
    "outbox",
    "products",
    "purchase_orders",
    "request_ledger",
    "suppliers",
    "warehouses",
)
_PRODUCT_ID = "product-1"
_HOST_SUBJECT = "host-previewer"
_HOST_CHILD = "child-preview"
_HOST_CHANNEL = "pipe-preview"
_WRITE_FIELDS = ("product_id", "warehouse_id", "supplier_id", "quantity", "request_key")


def _fixture(tmp_path: Path) -> Path:
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    assert set(_REQUIRED_TABLES) <= set(_snapshot(database))
    return database


def _tables(connection: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    )


def _snapshot(database: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Ordered row dump of every table in the file, via a read-only connection."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        snapshot: dict[str, tuple[tuple[object, ...], ...]] = {}
        for name in _tables(connection):
            quoted = name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted}" ORDER BY rowid').fetchall()
            snapshot[name] = tuple(tuple(row) for row in rows)
        return snapshot


def _schema(database: Path) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall()
    return tuple(tuple(row) for row in rows)


def _ledger_for_key(database: Path, request_key: str) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT tenant, principal, action, request_key, intent_fingerprint, execution_id, "
            "action_version, status, payload FROM request_ledger WHERE request_key = ? "
            "ORDER BY tenant, principal, action, request_key",
            (request_key,),
        ).fetchall()
    return tuple(tuple(row) for row in rows)


def _fields(assignments: Sequence[Assignment]) -> dict[str, object]:
    return {assignment.column: assignment.value for assignment in assignments}


def _expected_fields(request_key: str) -> dict[str, object]:
    return {
        "product_id": _PRODUCT_ID,
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 7,
        "request_key": request_key,
    }


def _only_create_fields(result: PreviewResult) -> dict[str, object]:
    assert len(result.creates) == 1
    return _fields(result.creates[0].values)


def _first_shortage(database: Path) -> str:
    proposal = next((item for item in decide_database(database) if item.quantity > 0), None)
    assert proposal is not None
    return proposal.product.id


def _parameters(context: OrderContext, database: Path, request_key: str) -> dict[str, object]:
    product_id = _first_shortage(database)
    _report, product_ref, warehouse_ref, supplier_ref, quantity = guarded_snapshot(
        context, product_id
    )
    return {
        "product": product_ref,
        "warehouse": warehouse_ref,
        "supplier": supplier_ref,
        "quantity": quantity,
        "reason": "thiếu hàng" if quantity > 0 else "đã đủ",
        "request_key": request_key,
    }


def _invoke_first_shortage(
    database: Path, request_key: str, *, composed: bool
) -> tuple[ActionResult, int]:
    product_id = _first_shortage(database)
    context = (
        create_composed_order_context(database) if composed else create_order_context(database)
    )
    _report, product_ref, warehouse_ref, supplier_ref, quantity = guarded_snapshot(
        context, product_id
    )
    reason = "thiếu hàng" if quantity > 0 else "đã đủ"
    if composed:
        result = invoke_composed_order(
            context,
            product=product_ref,
            warehouse=warehouse_ref,
            supplier=supplier_ref,
            quantity=quantity,
            reason=reason,
            request_key=request_key,
        )
    else:
        result = invoke_create_order(
            context,
            product=product_ref,
            warehouse=warehouse_ref,
            supplier=supplier_ref,
            quantity=quantity,
            reason=reason,
            request_key=request_key,
        )
    return result, quantity


@dataclass(frozen=True, slots=True)
class _HostWorld:
    authority: AuthorityStore
    sessions: SessionRegistry
    ticket: HostSession
    policy: HostPolicyAuthority


def _host_world(root: Path) -> _HostWorld:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        _HOST_SUBJECT, "host-previewer@example.test", actor="operator", credential_hash="hash-v1"
    )
    authority.create_tenant(TENANT, "Lab", actor="operator")
    authority.add_membership(_HOST_SUBJECT, TENANT, actor="operator")
    for field in _WRITE_FIELDS:
        authority.grant_permission(
            _HOST_SUBJECT, TENANT, "write", PURCHASE_ORDER.identity, field, SCOPE, actor="operator"
        )
    sessions = SessionRegistry(authority)
    ticket = sessions.open(
        LoginIdentity(_HOST_SUBJECT, 1), tenant=TENANT, child=_HOST_CHILD, channel=_HOST_CHANNEL
    )
    return _HostWorld(authority, sessions, ticket, HostPolicyAuthority(sessions))


def _host_plan_authorizer(
    world: _HostWorld,
) -> Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]:
    def authorize_plan(
        writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]
    ) -> None:
        if writes:
            raise PermissionError("the composed root writes only through its child.")
        for create in creates:
            if create.resource != PURCHASE_ORDER.identity:
                raise PermissionError("field write denied.")
            fields = {assignment.column for assignment in create.values}
            if not fields or not fields <= frozenset(_WRITE_FIELDS):
                raise PermissionError("field write denied.")
            for field in sorted(fields):
                target = OperationTarget(
                    operation="write",
                    definition=PURCHASE_ORDER,
                    claims=(PermissionClaim(PURCHASE_ORDER.identity, field, "field.write"),),
                    scopes=(SCOPE,),
                )
                try:
                    world.policy.authorize(
                        world.ticket,
                        child=_HOST_CHILD,
                        channel=_HOST_CHANNEL,
                        target=target,
                    )
                except PolicyRefused:
                    raise PermissionError("field write denied.") from None

    return authorize_plan


def test_decision_and_proposal_computation_write_nothing(tmp_path: Path) -> None:
    database = _fixture(tmp_path)
    before = _snapshot(database)
    schema_before = _schema(database)

    proposals = decide_database(database)
    assert [(item.product.id, item.quantity) for item in proposals] == [
        ("product-1", 7),
        ("product-2", 0),
    ]
    assert _snapshot(database) == before
    assert _schema(database) == schema_before

    reserved = create_reserved_fixture_database(tmp_path / "reserved.sqlite")
    reserved_before = _snapshot(reserved)
    reserved_schema = _schema(reserved)
    explained = proposals_for_database(reserved)
    assert [(item.product.key, item.quantity) for item in explained] == [
        ("product-1", 5),
        ("product-2", 10),
        ("product-3", 0),
    ]
    assert _snapshot(reserved) == reserved_before
    assert _schema(reserved) == reserved_schema
    assert "request_ledger" not in reserved_before
    assert "outbox" not in reserved_before


def test_preview_paths_write_nothing_and_composed_invoke_commits_exactly_once(
    tmp_path: Path,
) -> None:
    database = _fixture(tmp_path)
    before = _snapshot(database)
    schema_before = _schema(database)

    single = preview_order(database, _REQUEST_KEY)
    assert single.kind == "planned"
    assert single.would_create
    assert single.detail is None
    assert single.writes == ()
    assert single.effects == ()
    assert single.children == ()
    assert _only_create_fields(single) == _expected_fields(_REQUEST_KEY)
    assert _snapshot(database) == before
    assert _schema(database) == schema_before
    assert _ledger_for_key(database, _REQUEST_KEY) == ()
    assert _snapshot(database)["outbox"] == ()

    composed = preview_composed_order(database, _REQUEST_KEY)
    preview_repr = repr(composed)
    assert composed.kind == "planned"
    assert composed.would_create
    assert composed.detail is None
    assert composed.writes == ()
    assert composed.children == (CREATE_PURCHASE_ORDER,)
    assert _only_create_fields(composed) == _expected_fields(_REQUEST_KEY)
    assert len(composed.effects) == 1
    outline = composed.effects[0]
    assert outline.effect == PURCHASE_ORDER_SUBMISSION
    assert _fields(outline.payload) == _expected_fields(_REQUEST_KEY)
    assert "local_order_key" not in preview_repr
    assert _snapshot(database) == before
    assert _schema(database) == schema_before
    assert _ledger_for_key(database, _REQUEST_KEY) == ()

    result, quantity = _invoke_first_shortage(database, _REQUEST_KEY, composed=True)
    assert quantity == 7
    assert result.attempt.code == "COMMITTED"
    assert result.attempt.detail is None
    assert result.execution is not None
    execution = result.execution
    assert execution.status == "COMMITTED"
    assert execution.deduplicated is False
    committed = next(
        (change for change in execution.committed if change.resource == PURCHASE_ORDER.identity),
        None,
    )
    assert committed is not None
    assert _fields(committed.changes) == _expected_fields(_REQUEST_KEY)
    order_id = committed.key

    after = _snapshot(database)
    assert _schema(database) == schema_before
    for unchanged in ("warehouses", "suppliers", "products"):
        assert after[unchanged] == before[unchanged]
    assert after["purchase_orders"] == (
        (
            order_id,
            TENANT,
            SCOPE,
            "product-1",
            "warehouse-1",
            "supplier-1",
            quantity,
            _REQUEST_KEY,
            1,
        ),
    )
    assert len(after["request_ledger"]) == 1
    ledger_row = after["request_ledger"][0]
    assert ledger_row[0:4] == (
        TENANT,
        execution.requester.identity,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        _REQUEST_KEY,
    )
    assert ledger_row[4] == result.attempt.intent_fingerprint
    assert ledger_row[5] == execution.execution_id
    assert ledger_row[6] == "1.0.0"
    assert ledger_row[7] == "COMMITTED"
    assert len(after["outbox"]) == 1
    intent_id, dedup_id, raw_document, intent_status = after["outbox"][0]
    assert intent_status == "PENDING"
    assert intent_id == f"{execution.execution_id}:{PURCHASE_ORDER_SUBMISSION.identity}"
    document = cast(dict[str, object], json.loads(cast(str, raw_document)))
    assert document["execution_id"] == execution.execution_id
    assert document["effect"] == {
        "identity": PURCHASE_ORDER_SUBMISSION.identity,
        "version": PURCHASE_ORDER_SUBMISSION.version,
    }
    payload = cast(dict[str, object], document["payload"])
    assert {name: payload[name] for name in _expected_fields(_REQUEST_KEY)} == _fields(
        outline.payload
    )
    assert payload["local_order_key"] == order_id
    assert order_id not in preview_repr
    assert execution.execution_id not in preview_repr
    assert str(dedup_id) not in preview_repr


def test_single_preview_writes_nothing_then_single_invoke_commits_exactly_once(
    tmp_path: Path,
) -> None:
    database = _fixture(tmp_path)
    before = _snapshot(database)
    schema_before = _schema(database)

    preview = preview_order(database, _REQUEST_KEY)
    assert preview.kind == "planned"
    assert _only_create_fields(preview) == _expected_fields(_REQUEST_KEY)
    assert _snapshot(database) == before
    assert _schema(database) == schema_before
    assert _ledger_for_key(database, _REQUEST_KEY) == ()

    result, quantity = _invoke_first_shortage(database, _REQUEST_KEY, composed=False)
    assert quantity == 7
    assert result.attempt.code == "COMMITTED"
    assert result.execution is not None
    execution = result.execution
    assert execution.deduplicated is False
    committed = next(
        (change for change in execution.committed if change.resource == PURCHASE_ORDER.identity),
        None,
    )
    assert committed is not None
    assert _fields(committed.changes) == _only_create_fields(preview)
    order_id = committed.key

    after = _snapshot(database)
    assert _schema(database) == schema_before
    for unchanged in ("warehouses", "suppliers", "products", "outbox"):
        assert after[unchanged] == before[unchanged]
    assert after["purchase_orders"] == (
        (
            order_id,
            TENANT,
            SCOPE,
            "product-1",
            "warehouse-1",
            "supplier-1",
            quantity,
            _REQUEST_KEY,
            1,
        ),
    )
    assert len(after["request_ledger"]) == 1
    ledger_row = after["request_ledger"][0]
    assert ledger_row[0:4] == (
        TENANT,
        execution.requester.identity,
        CREATE_PURCHASE_ORDER.identity,
        _REQUEST_KEY,
    )
    assert ledger_row[4] == result.attempt.intent_fingerprint
    assert ledger_row[5] == execution.execution_id
    assert ledger_row[7] == "COMMITTED"


def test_preview_with_insufficient_grant_is_denied_without_writes(tmp_path: Path) -> None:
    database = _fixture(tmp_path)
    before = _snapshot(database)
    schema_before = _schema(database)

    world = _host_world(tmp_path)
    allowed = preview_composed_order(
        database, _DENIED_KEY, authorize_plan=_host_plan_authorizer(world)
    )
    assert allowed.kind == "planned"
    assert _only_create_fields(allowed) == _expected_fields(_DENIED_KEY)
    assert _snapshot(database) == before
    assert _schema(database) == schema_before
    assert _ledger_for_key(database, _DENIED_KEY) == ()

    world.authority.revoke_permission(
        _HOST_SUBJECT,
        TENANT,
        "write",
        PURCHASE_ORDER.identity,
        "quantity",
        SCOPE,
        actor="operator",
    )
    denied = preview_composed_order(
        database, _DENIED_KEY, authorize_plan=_host_plan_authorizer(world)
    )
    assert denied.kind == "denied"
    assert denied.detail == "the plan authority refused this plan."
    assert denied.creates == ()
    assert denied.writes == ()
    assert denied.children == ()
    assert denied.effects == ()
    assert _PRODUCT_ID not in repr(denied)
    assert _snapshot(database) == before
    assert _schema(database) == schema_before
    assert _ledger_for_key(database, _DENIED_KEY) == ()

    context = create_order_context(database)
    wiring = bind_composed_order(database)
    parameters = _parameters(context, database, _DENIED_KEY)
    full_permissions = frozenset(
        set(context.principal.permissions) | {PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION}
    )
    wrong_scope_grants = dict(context.grants)
    product_grant = wrong_scope_grants[PRODUCT]
    wrong_scope_grants[PRODUCT] = ReadGrant(
        product_grant.principal,
        product_grant.definition,
        product_grant.tenant,
        ("other-scope",),
        product_grant.permission,
    )
    core_cases: tuple[tuple[Principal, dict[DefinitionKey, ReadGrant], str], ...] = (
        (
            Principal(
                context.principal.identity,
                context.principal.tenant,
                full_permissions - {PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION},
            ),
            dict(context.grants),
            "the requester lacks the action's invoke permission.",
        ),
        (
            Principal(context.principal.identity, context.principal.tenant, full_permissions),
            {key: value for key, value in context.grants.items() if key != PRODUCT},
            "no current read grant covers this ref's definition.",
        ),
        (
            Principal(context.principal.identity, context.principal.tenant, full_permissions),
            wrong_scope_grants,
            "the ref is outside the current tenant or scope.",
        ),
    )
    for principal, grants, detail in core_cases:
        result = preview_result(
            linked=wiring.linked,
            action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
            bound=wiring.bound,
            provider=_ReadOnlyOrderProvider(wiring.provider),
            principal=principal,
            grants=grants,
            parameters=parameters,
        )
        assert result.kind == "denied"
        assert result.detail == detail
        assert result.creates == ()
        assert result.writes == ()
        assert result.children == ()
        assert result.effects == ()
        assert _PRODUCT_ID not in repr(result)
        assert _snapshot(database) == before
        assert _schema(database) == schema_before
        assert _ledger_for_key(database, _DENIED_KEY) == ()

    single_wiring = bind_order(database)
    single_denied = preview_result(
        linked=single_wiring.linked,
        action=CREATE_PURCHASE_ORDER,
        bound=single_wiring.bound,
        provider=_ReadOnlyOrderProvider(single_wiring.provider),
        principal=Principal(
            context.principal.identity,
            context.principal.tenant,
            frozenset(set(context.principal.permissions) - {CREATE_PURCHASE_ORDER_PERMISSION}),
        ),
        grants=context.grants,
        parameters=parameters,
    )
    assert single_denied.kind == "denied"
    assert single_denied.detail == "the requester lacks the action's invoke permission."
    assert single_denied.creates == ()
    assert _snapshot(database) == before
    assert _schema(database) == schema_before
    assert _ledger_for_key(database, _DENIED_KEY) == ()
