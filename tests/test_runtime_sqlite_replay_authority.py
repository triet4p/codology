"""Replay preserves intent and rechecks current authority on file-backed SQLite.

Each case drives the composed replenishment order flow over fresh file-backed
SQLite fixtures and observes the business file only through independent
read-only connections (full table snapshots, the key's ledger row, file
sha256). Replay after discarding live objects and rebuilding authority,
session, policy and engine wiring from the files returns the stored execution
with the same ids, values and execution id, flagged deduplicated, creating no
second order, ledger entry or outbox intent. Changed quantity, product or
reason under the same key is ``KEY_MISUSE`` with no writes; another grant
scope, principal or tenant cannot obtain the first scope's result. Revoking
live execute authority refuses replay before any stored result is returned
(root/child invoke claims at the host, the invoked action's permission at the
engine), and restoring it re-allows replay. Execute authority and
result-access authority are separate gates: invoke/replay proceeds under
execute authority alone, while ``reconcile`` and the host record gate need
``execution.read`` and withhold business details when it is missing.
"""

from __future__ import annotations

import gc
import hashlib
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

import pytest

from codology.actions.ledger import EXECUTION_READ_PERMISSION, intent_fingerprint
from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.results import ActionResult, reconcile
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import (
    HostAuthorityDecision,
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
)
from codology.host.authority.session import HostSession, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadGrant, VersionedRef
from examples.replenishment.action import (
    CREATE_PURCHASE_ORDER,
    CREATE_PURCHASE_ORDER_PERMISSION,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
    PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION,
)
from examples.replenishment.binding import ORDERER_IDENTITY, SCOPE, TENANT, read_permission
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.host_order import (
    HostOrderOutcome,
    HostOrderRefused,
    place_composed_order_via_host,
)
from examples.replenishment.model import (
    PRODUCT,
    PURCHASE_ORDER,
    SUPPLIER,
    WAREHOUSE,
    Product,
    Supplier,
    Warehouse,
)
from examples.replenishment.order_context import (
    OrderContext,
    create_composed_order_context,
    invoke_composed_order,
)
from examples.replenishment.runtime import OrderRefused, guarded_snapshot

_REQUEST_KEY = "runtime-replay-1"
_SECOND_KEY = "runtime-replay-2"
_PRODUCT_ID = "product-1"
_SUBJECT = "host-orderer"
_SCOPE_ONLY_SUBJECT = "host-orderer-wrong-scope"
_OTHER_PRINCIPAL = "host-orderer-second"
_FOREIGN_SUBJECT = "host-orderer-foreign"
_OTHER_SCOPE = "other-scope"
_OTHER_TENANT = "other-tenant"
_CHILD = "child-replay-1"
_CHANNEL = "pipe-replay-1"
_UNIFORM_REFUSAL = "host policy did not authorize this operation"
_KEY_MISUSE_DETAIL = "the request key and intent do not match the stored result."
_WRITE_FIELDS = ("product_id", "warehouse_id", "supplier_id", "quantity", "request_key")
_READ_DEFINITIONS = (PRODUCT, WAREHOUSE, SUPPLIER, PURCHASE_ORDER)
_TRIO = ("purchase_orders", "request_ledger", "outbox")
_INVOKE_CLAIMS = (
    PermissionClaim(
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        "invoke",
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION,
    ),
    PermissionClaim(
        CREATE_PURCHASE_ORDER.identity,
        "invoke",
        CREATE_PURCHASE_ORDER_PERMISSION,
    ),
)
_GRANT_TUPLES = (
    ("invoke", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE),
    ("invoke", CREATE_PURCHASE_ORDER.identity, "invoke", SCOPE),
    *(("query", definition.identity, "read", SCOPE) for definition in _READ_DEFINITIONS),
    *(("write", PURCHASE_ORDER.identity, field, SCOPE) for field in _WRITE_FIELDS),
    ("record", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE),
)


@dataclass(frozen=True, slots=True)
class _World:
    """Authority store, live policy and session for one test subject."""

    store: AuthorityStore
    policy: HostPolicyAuthority
    ticket: HostSession


@dataclass(frozen=True, slots=True)
class _Params:
    """One composed order intent assembled from guarded reads."""

    context: OrderContext
    product: VersionedRef[Product]
    warehouse: VersionedRef[Warehouse]
    supplier: VersionedRef[Supplier]
    quantity: int
    reason: str


def _snapshot(database: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Ordered row dump of every table in the file, via a read-only connection."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        names = tuple(
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        )
        snapshot: dict[str, tuple[tuple[object, ...], ...]] = {}
        for name in names:
            quoted = name.replace('"', '""')
            rows = connection.execute(f'SELECT * FROM "{quoted}" ORDER BY rowid').fetchall()
            snapshot[name] = tuple(tuple(row) for row in rows)
        return snapshot


def _sha256(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def _ledger_rows(database: Path, request_key: str) -> tuple[tuple[object, ...], ...]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT tenant, principal, action, request_key, intent_fingerprint, execution_id, "
            "action_version, status, payload FROM request_ledger WHERE request_key = ? "
            "ORDER BY tenant, principal, action",
            (request_key,),
        ).fetchall()
    return tuple(tuple(row) for row in rows)


def _mutate(database: Path, *statements: str) -> None:
    """Land one direct SQL statement (DDL or DML) as an independent actor."""
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for statement in statements:
            connection.execute(statement)
        connection.commit()


def _grant_all(
    store: AuthorityStore,
    subject: str,
    *,
    tenant: str = TENANT,
    scope: str = SCOPE,
) -> None:
    for operation, definition, action, _ in _GRANT_TUPLES:
        store.grant_permission(
            subject, tenant, operation, definition, action, scope, actor="operator"
        )


def _seed_authority(root: Path) -> Path:
    """Persist the authority file with primary, scope-isolated, peer and foreign subjects."""
    path = root / "authority.sqlite3"
    store = AuthorityStore(path)
    store.initialize()
    store.create_tenant(TENANT, "Lab", actor="operator")
    store.create_tenant(_OTHER_TENANT, "Other", actor="operator")
    for subject, login, tenant in (
        (_SUBJECT, "host-orderer@example.test", TENANT),
        (_SCOPE_ONLY_SUBJECT, "wrong-scope-orderer@example.test", TENANT),
        (_OTHER_PRINCIPAL, "second-orderer@example.test", TENANT),
        (_FOREIGN_SUBJECT, "foreign-orderer@example.test", _OTHER_TENANT),
    ):
        store.create_account(subject, login, actor="operator", credential_hash="hash-v1")
        store.add_membership(subject, tenant, actor="operator")
    _grant_all(store, _SUBJECT)
    _grant_all(store, _OTHER_PRINCIPAL)
    _grant_all(store, _SCOPE_ONLY_SUBJECT, scope=_OTHER_SCOPE)
    _grant_all(store, _FOREIGN_SUBJECT, tenant=_OTHER_TENANT)
    return path


def _world(authority_path: Path, subject: str = _SUBJECT, *, tenant: str = TENANT) -> _World:
    """Open fresh authority, session and policy objects over the persisted store."""
    store = AuthorityStore(authority_path)
    sessions = SessionRegistry(store)
    ticket = sessions.open(LoginIdentity(subject, 1), tenant=tenant, child=_CHILD, channel=_CHANNEL)
    return _World(store=store, policy=HostPolicyAuthority(sessions), ticket=ticket)


def _database(root: Path, name: str = "replenishment.sqlite3") -> Path:
    return create_fixture_database(root / name)


def _place(world: _World, database: Path, request_key: str = _REQUEST_KEY) -> HostOrderOutcome:
    return place_composed_order_via_host(
        database,
        request_key,
        authority=world.policy,
        ticket=world.ticket,
        child=_CHILD,
        channel=_CHANNEL,
    )


def _host_context(database: Path, world: _World) -> OrderContext:
    """Rebuild the host-minted principal and read grants for the composed root."""

    def authorize(target: OperationTarget) -> HostAuthorityDecision:
        return world.policy.authorize(world.ticket, child=_CHILD, channel=_CHANNEL, target=target)

    invoke_decision = authorize(
        OperationTarget(
            operation="invoke",
            definition=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
            claims=_INVOKE_CLAIMS,
            scopes=(SCOPE,),
        )
    )
    identity = invoke_decision.principal.identity
    tenant = invoke_decision.principal.tenant
    permissions = set(invoke_decision.principal.permissions)
    grants: dict[DefinitionKey, ReadGrant] = {}
    for definition in _READ_DEFINITIONS:
        decision = authorize(
            OperationTarget(
                operation="query",
                definition=definition,
                claims=(PermissionClaim(definition.identity, "read", read_permission(definition)),),
                scopes=(SCOPE,),
            )
        )
        assert (decision.principal.identity, decision.principal.tenant) == (identity, tenant)
        permissions |= decision.principal.permissions
        grants[definition] = decision.read_grant
    return replace(
        create_composed_order_context(database),
        principal=Principal(identity, tenant, frozenset(permissions)),
        grants=MappingProxyType(grants),
    )


def _params(
    database: Path,
    *,
    product_id: str = _PRODUCT_ID,
    quantity: int | None = None,
    reason: str | None = None,
    context: OrderContext | None = None,
) -> _Params:
    """Assemble the composed intent from guarded reads under ``context``."""
    context = context or create_composed_order_context(database)
    _report, product_ref, warehouse_ref, supplier_ref, derived = guarded_snapshot(
        context, product_id
    )
    return _Params(
        context=context,
        product=product_ref,
        warehouse=warehouse_ref,
        supplier=supplier_ref,
        quantity=derived if quantity is None else quantity,
        reason=("thiếu hàng" if derived > 0 else "đã đủ") if reason is None else reason,
    )


def _intent(params: _Params, request_key: str) -> str:
    return intent_fingerprint(
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        {
            "product": params.product,
            "warehouse": params.warehouse,
            "supplier": params.supplier,
            "quantity": params.quantity,
            "reason": params.reason,
            "request_key": request_key,
        },
    )


def _invoke_core(
    params: _Params,
    request_key: str,
    *,
    authorize_plan: Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None]
    | None = None,
) -> ActionResult:
    return invoke_composed_order(
        params.context,
        product=params.product,
        warehouse=params.warehouse,
        supplier=params.supplier,
        quantity=params.quantity,
        reason=params.reason,
        request_key=request_key,
        authorize_plan=authorize_plan,
    )


def _plan_recorder() -> tuple[
    list[tuple[GuardedCreate, ...]],
    Callable[[tuple[GuardedWrite, ...], tuple[GuardedCreate, ...]], None],
]:
    calls: list[tuple[GuardedCreate, ...]] = []

    def record(writes: tuple[GuardedWrite, ...], creates: tuple[GuardedCreate, ...]) -> None:
        calls.append(creates)

    return calls, record


def test_host_replay_after_reopen_returns_stored_result_without_second_writes(
    tmp_path: Path,
) -> None:
    authority_path = _seed_authority(tmp_path)
    database = _database(tmp_path)
    world = _world(authority_path)

    committed = _place(world, database)
    assert committed.status == "COMMITTED"
    assert committed.result_visible is True
    assert committed.request_key == _REQUEST_KEY
    assert committed.order_id is not None
    assert committed.product_id == _PRODUCT_ID
    assert committed.quantity == 7
    before = _snapshot(database)
    assert [len(before[name]) for name in _TRIO] == [1, 1, 1]
    before_sha = _sha256(database)
    ledger_before = _ledger_rows(database, _REQUEST_KEY)
    assert len(ledger_before) == 1
    stored = ledger_before[0]
    assert stored[:4] == (
        TENANT,
        _SUBJECT,
        PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity,
        _REQUEST_KEY,
    )
    assert stored[6] == PLACE_PURCHASE_ORDER_FROM_PROPOSAL.version
    assert stored[7] == "COMMITTED"
    assert before["purchase_orders"] == (
        (
            committed.order_id,
            TENANT,
            SCOPE,
            _PRODUCT_ID,
            "warehouse-1",
            "supplier-1",
            7,
            _REQUEST_KEY,
            1,
        ),
    )
    assert before["outbox"][0][0] == f"{stored[5]}:replenishment.purchase_order_submission"
    assert before["outbox"][0][3] == "PENDING"

    # Reopen: discard the live world and rebuild authority, session, policy
    # and engine wiring from the files before replaying the same key.
    del world
    gc.collect()
    reopened = _world(authority_path)
    host_context = _host_context(database, reopened)
    params = _params(database, context=host_context)
    assert params.quantity == 7
    assert _intent(params, _REQUEST_KEY) == stored[4]

    replay = _place(reopened, database)
    assert replay.status == "COMMITTED"
    assert replay.result_visible is True
    assert replay.order_id == committed.order_id
    assert replay.product_id == committed.product_id
    assert replay.quantity == committed.quantity
    assert replay.request_key == _REQUEST_KEY
    assert _snapshot(database) == before
    assert _sha256(database) == before_sha
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

    # The engine replay returns the same stored execution, flagged deduplicated,
    # without judging the plan, running handlers or writing anything.
    seen, record = _plan_recorder()
    engine_replay = _invoke_core(params, _REQUEST_KEY, authorize_plan=record)
    assert engine_replay.attempt.code == "COMMITTED"
    assert engine_replay.attempt.detail is None
    assert engine_replay.attempt.request_key == _REQUEST_KEY
    assert engine_replay.attempt.intent_fingerprint == stored[4]
    assert engine_replay.execution is not None
    assert engine_replay.execution.deduplicated is True
    assert engine_replay.execution.execution_id == stored[5]
    assert engine_replay.execution.action == PLACE_PURCHASE_ORDER_FROM_PROPOSAL
    assert engine_replay.execution.committed[0].key == committed.order_id
    assert {
        assignment.column: assignment.value
        for assignment in engine_replay.execution.committed[0].changes
    } == {
        "product_id": _PRODUCT_ID,
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 7,
        "request_key": _REQUEST_KEY,
    }
    assert engine_replay.writes == ()
    assert seen == []
    assert _snapshot(database) == before
    assert _sha256(database) == before_sha
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before


def test_changed_intent_under_same_key_is_refused_and_keeps_stored_result(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path)
    original = _params(database)
    first = _invoke_core(original, _REQUEST_KEY)
    assert first.attempt.code == "COMMITTED"
    assert first.execution is not None
    assert first.execution.deduplicated is False
    assert first.execution.execution_id is not None
    committed = _snapshot(database)
    assert [len(committed[name]) for name in _TRIO] == [1, 1, 1]
    ledger_before = _ledger_rows(database, _REQUEST_KEY)
    stored_fingerprint = ledger_before[0][4]

    # Intent equality from code: the hash binds the action revision and every
    # canonical parameter, so the same rows rebuilt into fresh refs give the
    # stored fingerprint, while quantity, product and reason changes each
    # produce a different fingerprint.
    assert _intent(original, _REQUEST_KEY) == stored_fingerprint
    sha_before = _sha256(database)
    variants: tuple[tuple[str, _Params], ...] = (
        ("quantity", replace(original, quantity=8)),
        (
            "product",
            _params(
                database,
                product_id="product-2",
                quantity=original.quantity,
                reason=original.reason,
            ),
        ),
        ("reason", replace(original, reason="khác")),
    )
    for label, variant in variants:
        variant_fingerprint = _intent(variant, _REQUEST_KEY)
        assert variant_fingerprint != stored_fingerprint, label
        seen, record = _plan_recorder()
        refused = _invoke_core(variant, _REQUEST_KEY, authorize_plan=record)
        assert refused.attempt.code == "DENIED", label
        assert refused.attempt.reason == "KEY_MISUSE", label
        assert refused.attempt.detail == _KEY_MISUSE_DETAIL, label
        assert refused.attempt.request_key == _REQUEST_KEY, label
        assert refused.attempt.intent_fingerprint == variant_fingerprint, label
        assert refused.execution is None, label
        assert refused.writes == (), label
        assert seen == [], label
        assert _snapshot(database) == committed, label
        assert _sha256(database) == sha_before, label
        assert _ledger_rows(database, _REQUEST_KEY) == ledger_before, label

    # The original stored result is intact and still replays under its intent.
    replayed = _invoke_core(original, _REQUEST_KEY)
    assert replayed.attempt.code == "COMMITTED"
    assert replayed.execution is not None
    assert replayed.execution.deduplicated is True
    assert replayed.execution.execution_id == first.execution.execution_id
    assert _snapshot(database) == committed
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before


def test_host_replay_with_drifted_derived_intent_is_key_misuse(tmp_path: Path) -> None:
    authority_path = _seed_authority(tmp_path)
    database = _database(tmp_path)
    world = _world(authority_path)
    committed = _place(world, database)
    assert committed.order_id is not None
    original_snapshot = _snapshot(database)
    ledger_before = _ledger_rows(database, _REQUEST_KEY)

    # The host recomputes the intent from current rows; a changed stock input
    # changes the derived quantity and therefore the intent under this key.
    _mutate(
        database,
        "UPDATE products SET on_hand = 1 WHERE tenant = 'lab' AND id = 'product-1'",
    )
    drifted_snapshot = _snapshot(database)
    assert drifted_snapshot != original_snapshot
    with pytest.raises(OrderRefused) as caught:
        _place(_world(authority_path), database)
    assert caught.value.code == "DENIED"
    assert caught.value.reason == "KEY_MISUSE"
    assert str(caught.value) == f"DENIED: {_KEY_MISUSE_DETAIL}"
    assert _snapshot(database) == drifted_snapshot
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

    # Restoring the stock input restores the stored intent and its replay.
    _mutate(
        database,
        "UPDATE products SET on_hand = 3 WHERE tenant = 'lab' AND id = 'product-1'",
    )
    assert _snapshot(database) == original_snapshot
    replay = _place(_world(authority_path), database)
    assert replay.status == "COMMITTED"
    assert replay.result_visible is True
    assert replay.order_id == committed.order_id
    assert _snapshot(database) == original_snapshot


def test_different_scope_cannot_obtain_stored_result_and_writes_nothing(
    tmp_path: Path,
) -> None:
    authority_path = _seed_authority(tmp_path)
    database = _database(tmp_path)
    world = _world(authority_path)
    committed = _place(world, database)
    assert committed.order_id is not None
    before = _snapshot(database)
    ledger_before = _ledger_rows(database, _REQUEST_KEY)

    # Valid grants at another scope do not reach the committed scope.
    wrong_scope = _world(authority_path, _SCOPE_ONLY_SUBJECT)
    with pytest.raises(HostOrderRefused) as refused:
        _place(wrong_scope, database)
    assert str(refused.value) == _UNIFORM_REFUSAL
    assert _snapshot(database) == before
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

    # A different principal in the same tenant is a different ledger scope:
    # it finds no stored record under the key and its own attempt is refused
    # and rolled back, so it obtains no result from the first scope.
    other_principal = _world(authority_path, _OTHER_PRINCIPAL)
    with pytest.raises(OrderRefused) as other_refused:
        _place(other_principal, database)
    assert other_refused.value.code == "DENIED"
    assert _snapshot(database) == before
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

    # Core authority in another tenant holds a valid grant set there, but the
    # refs issued from this tenant are outside its scope: refused before any
    # handler runs and before anything is staged.
    lab_params = _params(database)
    foreign_tenant = replace(
        lab_params.context,
        principal=Principal(
            ORDERER_IDENTITY, _OTHER_TENANT, lab_params.context.principal.permissions
        ),
        grants=MappingProxyType(
            {
                definition: ReadGrant(
                    ORDERER_IDENTITY,
                    definition,
                    _OTHER_TENANT,
                    (SCOPE,),
                    read_permission(definition),
                )
                for definition in _READ_DEFINITIONS
            }
        ),
    )
    foreign_result = _invoke_core(replace(lab_params, context=foreign_tenant), _REQUEST_KEY)
    assert foreign_result.attempt.code == "DENIED"
    assert foreign_result.attempt.detail == "the ref is outside the current tenant or scope."
    assert foreign_result.attempt.reason is None
    assert foreign_result.execution is None
    assert foreign_result.writes == ()
    assert _snapshot(database) == before
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

    # Host authority in another tenant resolves no rows at all: not-found
    # before the engine runs, with nothing written.
    foreign_world = _world(authority_path, _FOREIGN_SUBJECT, tenant=_OTHER_TENANT)
    with pytest.raises(LookupError):
        _place(foreign_world, database)
    assert _snapshot(database) == before
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

    # The original scope still replays its own stored execution.
    replayed = _place(_world(authority_path), database)
    assert replayed.status == "COMMITTED"
    assert replayed.result_visible is True
    assert replayed.order_id == committed.order_id
    assert _snapshot(database) == before


def test_revoked_execute_authority_refuses_replay_and_restore_reallows_it(
    tmp_path: Path,
) -> None:
    authority_path = _seed_authority(tmp_path)
    database = _database(tmp_path)
    world = _world(authority_path)
    committed = _place(world, database)
    assert committed.order_id is not None
    before = _snapshot(database)
    ledger_before = _ledger_rows(database, _REQUEST_KEY)

    root_grant = ("invoke", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE)
    child_grant = ("invoke", CREATE_PURCHASE_ORDER.identity, "invoke", SCOPE)
    for grant in (root_grant, child_grant):
        world.store.revoke_permission(_SUBJECT, TENANT, *grant, actor="operator")
        with pytest.raises(HostOrderRefused) as refused:
            _place(world, database)
        assert str(refused.value) == _UNIFORM_REFUSAL
        assert _snapshot(database) == before
        assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

        world.store.grant_permission(_SUBJECT, TENANT, *grant, actor="operator")
        replayed = _place(world, database)
        assert replayed.status == "COMMITTED"
        assert replayed.result_visible is True
        assert replayed.order_id == committed.order_id
        assert replayed.product_id == committed.product_id
        assert replayed.quantity == committed.quantity
        assert _snapshot(database) == before
        assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

    # The engine gate rechecks the invoked action's live invoke permission
    # before the ledger lookup and returns no stored result when it is gone.
    core_database = _database(tmp_path, "core.sqlite3")
    original = _params(core_database)
    first = _invoke_core(original, _REQUEST_KEY)
    assert first.attempt.code == "COMMITTED"
    assert first.execution is not None
    core_before = _snapshot(core_database)
    permissions = original.context.principal.permissions
    assert PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION in permissions
    no_execute = replace(
        original,
        context=replace(
            original.context,
            principal=Principal(
                ORDERER_IDENTITY,
                TENANT,
                permissions - {PLACE_PURCHASE_ORDER_FROM_PROPOSAL_PERMISSION},
            ),
        ),
    )
    seen, record = _plan_recorder()
    denied = _invoke_core(no_execute, _REQUEST_KEY, authorize_plan=record)
    assert denied.attempt.code == "DENIED"
    assert denied.attempt.detail == "the requester lacks the action's invoke permission."
    assert denied.attempt.reason is None
    assert denied.execution is None
    assert denied.writes == ()
    assert seen == []
    assert _snapshot(core_database) == core_before

    seen_again, record_again = _plan_recorder()
    replayed_core = _invoke_core(original, _REQUEST_KEY, authorize_plan=record_again)
    assert replayed_core.attempt.code == "COMMITTED"
    assert replayed_core.execution is not None
    assert replayed_core.execution.deduplicated is True
    assert replayed_core.execution.execution_id == first.execution.execution_id
    assert seen_again == []
    assert _snapshot(core_database) == core_before


def test_result_access_gate_is_separate_from_execute_authority(tmp_path: Path) -> None:
    authority_path = _seed_authority(tmp_path)
    database = _database(tmp_path)
    world = _world(authority_path)
    committed = _place(world, database)
    assert committed.result_visible is True
    assert committed.order_id is not None
    before = _snapshot(database)
    ledger_before = _ledger_rows(database, _REQUEST_KEY)

    record_grant = ("record", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE)
    world.store.revoke_permission(_SUBJECT, TENANT, *record_grant, actor="operator")

    # Execute authority is intact: the replay returns the stored execution to
    # the engine, commits nothing, and the host withholds every business detail.
    hidden = _place(world, database)
    assert hidden.status == "COMMITTED"
    assert hidden.request_key == _REQUEST_KEY
    assert hidden.result_visible is False
    assert hidden.order_id is None
    assert hidden.product_id is None
    assert hidden.quantity is None
    assert _snapshot(database) == before
    assert _ledger_rows(database, _REQUEST_KEY) == ledger_before

    # A fresh key still commits under execute authority alone; only the
    # presented result is withheld, and the commit stands durably.
    hidden_new = _place(world, database, _SECOND_KEY)
    assert hidden_new.status == "COMMITTED"
    assert hidden_new.result_visible is False
    assert hidden_new.order_id is None
    assert hidden_new.product_id is None
    assert hidden_new.quantity is None
    after_second = _snapshot(database)
    assert [len(after_second[name]) for name in _TRIO] == [2, 2, 2]
    assert len(_ledger_rows(database, _SECOND_KEY)) == 1

    # Restoring the result-read grant makes replay present both stored results.
    world.store.grant_permission(_SUBJECT, TENANT, *record_grant, actor="operator")
    visible = _place(world, database)
    assert visible.status == "COMMITTED"
    assert visible.result_visible is True
    assert visible.order_id == committed.order_id
    assert visible.product_id == committed.product_id
    assert visible.quantity == committed.quantity
    visible_second = _place(world, database, _SECOND_KEY)
    assert visible_second.status == "COMMITTED"
    assert visible_second.result_visible is True
    assert visible_second.order_id is not None
    assert visible_second.product_id == _PRODUCT_ID
    assert visible_second.quantity == 7
    assert _snapshot(database) == after_second

    # Contrast: revoking execute authority refuses before the engine runs and
    # yields no outcome object at all, unlike the withheld-result outcome above.
    invoke_grant = ("invoke", PLACE_PURCHASE_ORDER_FROM_PROPOSAL.identity, "invoke", SCOPE)
    world.store.revoke_permission(_SUBJECT, TENANT, *invoke_grant, actor="operator")
    with pytest.raises(HostOrderRefused):
        _place(world, database)
    world.store.grant_permission(_SUBJECT, TENANT, *invoke_grant, actor="operator")
    assert _snapshot(database) == after_second

    # Core gates: invoke replay is gated by execute authority; stored-result
    # lookup by reconcile is gated by execution.read, independently.
    core_database = _database(tmp_path, "core.sqlite3")
    params = _params(core_database)
    first = _invoke_core(params, _REQUEST_KEY)
    assert first.attempt.code == "COMMITTED"
    assert first.execution is not None
    stored_id = first.execution.execution_id
    core_before = _snapshot(core_database)
    context = params.context
    assert EXECUTION_READ_PERMISSION not in context.principal.permissions
    provider = context.wiring.provider

    replayed = _invoke_core(params, _REQUEST_KEY)
    assert replayed.attempt.code == "COMMITTED"
    assert replayed.execution is not None
    assert replayed.execution.deduplicated is True
    assert replayed.execution.execution_id == stored_id
    assert replayed.writes == ()

    denied_read = reconcile(
        provider=provider,
        principal=context.principal,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        request_key=_REQUEST_KEY,
    )
    assert denied_read.attempt.code == "DENIED"
    assert denied_read.attempt.detail == "read authority for execution records is required."
    assert denied_read.execution is None

    reader = Principal(ORDERER_IDENTITY, TENANT, frozenset({EXECUTION_READ_PERMISSION}))
    read_result = reconcile(
        provider=provider,
        principal=reader,
        action=PLACE_PURCHASE_ORDER_FROM_PROPOSAL,
        request_key=_REQUEST_KEY,
    )
    assert read_result.attempt.code == "COMMITTED"
    assert read_result.execution is not None
    assert read_result.execution.deduplicated is True
    assert read_result.execution.execution_id == stored_id

    # A reader holding execution.read but no invoke permission can look the
    # record up, yet cannot invoke or replay the action.
    reader_only = replace(
        params,
        context=replace(params.context, principal=reader),
    )
    denied_execute = _invoke_core(reader_only, _REQUEST_KEY)
    assert denied_execute.attempt.code == "DENIED"
    assert denied_execute.attempt.detail == "the requester lacks the action's invoke permission."
    assert denied_execute.execution is None
    assert denied_execute.writes == ()
    assert _snapshot(core_database) == core_before
