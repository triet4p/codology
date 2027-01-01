"""Continuation of a pending request keeps its pinned revision on file-backed SQLite.

A pending approval wait stores the exact revision manifest of the root Action
and its logic closure in the request ledger. This module proves, through
independent read-only SQLite observers, that the pending record is not a
commit (the business rows and outbox stay untouched while waiting), that
continuing it after a newer revision is loaded still runs the pinned revision
and handler, that live requester, read-grant and approver authority are
rechecked before any write, and that a pin which cannot be resolved (pinned
revision removed, manifest bytes corrupted, or pin retargeted) fails closed
with the newer revision's handler never running. Every refusal case runs on a
database copy and leaves its tables and file bytes identical.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from resume_support import (
    APPROVE_PERMISSION,
    BUDGET_KEY,
    OLD_GRAPH,
    ORDER_KEY,
    READ,
    REQUEST_KEY,
    RESERVE,
    RESERVE_KEY,
    RESERVE_PERMISSION,
    ROLE,
    ROOT,
    ROOT_KEY,
    SCOPE,
    TENANT,
    Budget,
    HostAuthority,
    NotifyWarehouse,
    OrderApprovedPayload,
    PurchaseOrder,
    approver,
    database,
    deployment,
    grants,
    parameters,
    principal,
    provider,
    update,
)

from codology import (
    DefinitionKey,
    ModuleDeclarations,
    Principal,
    ReadGrant,
    bind_action,
    decode_awaiting,
    decode_manifest,
    encode_awaiting,
    encode_manifest,
    link,
    load,
    manifest_digest,
    payload_of,
    snapshot,
)
from codology.actions.decision import approve
from codology.actions.engine import ActionResult, HandlerCtx, ResolvedObject, invoke
from codology.actions.ledger import deserialize
from codology.actions.resume import resume
from codology.actions.waiting import AwaitingExecution, RequiredApproval
from codology.adapters.sqlite.resume import ResumeSQLiteProvider
from codology.declarations import Action, Module, ObjectRef, all_of
from codology.declarations.behavior import Approval, Param
from codology.model.linking import LinkedDeclarations

NEWER_ROOT_KEY = DefinitionKey(ROOT, "2.1.0")
NEWER_RESERVE_KEY = DefinitionKey(RESERVE, "1.1.0")
_NEWER_HANDLER_CALLS: list[str] = []

_PENDING_ORDER: tuple[object, ...] = ("PO-1", TENANT, SCOPE, "PENDING", 120_000, 1, 1)
_PENDING_BUDGET: tuple[object, ...] = ("B-1", TENANT, SCOPE, 1_000_000, 0, 1)
_COMMITTED_ORDER: tuple[object, ...] = ("PO-1", TENANT, SCOPE, "APPROVED", 120_000, 1, 2)
_COMMITTED_BUDGET: tuple[object, ...] = ("B-1", TENANT, SCOPE, 1_000_000, 120_000, 2)

_UNRESOLVABLE_DETAIL = "the pinned artifact set cannot be resolved safely."
_DIGEST_DETAIL = "the pinned manifest digest does not match its bytes."
_BOUND_ROOT_DETAIL = "the bound plan is not the pinned root revision."


class ReserveBudgetNewer(Action):
    """Newer child revision whose distinct reservation must never run on a pinned resume."""

    identity = RESERVE
    version = "1.1.0"

    budget: ObjectRef[Budget]
    amount: int
    expectedVersion: int

    reads = (Budget,)
    writes = (Budget,)
    permission = RESERVE_PERMISSION

    def handler(self, ctx: HandlerCtx, budget: Budget, amount: int, expectedVersion: int) -> None:
        _NEWER_HANDLER_CALLS.append("child")
        ctx.require(budget.reserved + amount <= budget.ceiling, reason="budget_insufficient")
        ctx.uow.register_mutation(
            budget, reserved=budget.reserved + amount, expectedVersion=expectedVersion
        )


class ApproveOrderNewer(Action):
    """Newer root revision with an observably different handler and value."""

    identity = ROOT
    version = "2.1.0"

    order: ObjectRef[PurchaseOrder]
    budget: ObjectRef[Budget]
    reason: str

    reads = (PurchaseOrder, Budget)
    writes = (PurchaseOrder,)
    calls = (RESERVE,)
    permission = APPROVE_PERMISSION
    effects = (NotifyWarehouse,)
    approval = Approval.conditional(
        when=all_of(Param("order").amount >= 100_000, Param("reason") != ""),
        role=ROLE,
        self_approval=False,
    )

    def handler(self, ctx: HandlerCtx, order: PurchaseOrder, budget: Budget, reason: str) -> None:
        _NEWER_HANDLER_CALLS.append("root")
        ctx.require(order.status == "PENDING", reason="order_not_pending")
        ctx.require(bool(reason.strip()), reason="reason_required")
        later_amount = order.amount + 1_000
        ctx.call(RESERVE, budget=budget, amount=later_amount, expectedVersion=budget.version)
        ctx.uow.register_mutation(order, status="APPROVED_LATER", expectedVersion=order.version)
        ctx.uow.enqueue_effect(
            NotifyWarehouse,
            payload=payload_of(
                OrderApprovedPayload,
                order=cast(ResolvedObject[PurchaseOrder], order).ref,
                approved_amount=later_amount,
            ),
        )


class ProcurementNewer(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder, ApproveOrderNewer, OrderApprovedPayload, NotifyWarehouse)


class FinanceNewer(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (Budget, ReserveBudgetNewer)


NEWER_GRAPH = link(
    load(
        ModuleDeclarations(
            ProcurementNewer,
            (PurchaseOrder, ApproveOrderNewer, OrderApprovedPayload, NotifyWarehouse),
        ),
        ModuleDeclarations(FinanceNewer, (Budget, ReserveBudgetNewer)),
    )
)


@dataclass(frozen=True, slots=True)
class _Pending:
    """One waiting execution over its file-backed SQLite database."""

    path: Path
    provider: ResumeSQLiteProvider
    waiting: ActionResult
    authority: HostAuthority

    @property
    def execution_id(self) -> str:
        assert self.waiting.execution is not None
        return self.waiting.execution.execution_id

    @property
    def approval(self) -> RequiredApproval:
        assert self.waiting.execution is not None
        approval = self.waiting.execution.required_approval
        assert approval is not None
        return approval


def _snapshot(path: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Ordered row dump of every table in the file, via a read-only connection."""
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as connection:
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


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ledger_row(path: Path) -> tuple[object, ...]:
    with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as connection:
        found = connection.execute(
            "SELECT tenant, principal, action, request_key, intent_fingerprint, execution_id, "
            "action_version, status, payload FROM request_ledger WHERE request_key = ?",
            (REQUEST_KEY,),
        ).fetchall()
    assert len(found) == 1
    return tuple(found[0])


def _awaiting(path: Path) -> AwaitingExecution:
    waiting = decode_awaiting(str(_ledger_row(path)[8]))
    assert waiting is not None
    return waiting


def _document(payload: str) -> dict[str, object]:
    decoded = deserialize(payload)
    assert decoded is not None
    return dict(decoded)


def _copy(source: Path, destination: Path) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination


def _replace_awaiting(path: Path, waiting: AwaitingExecution) -> None:
    update(
        path,
        "UPDATE request_ledger SET payload = ? WHERE execution_id = ?",
        (encode_awaiting(waiting), waiting.execution_id),
    )


def _assert_pending_business(path: Path) -> None:
    """Assert the waiting record is not committed in the business tables or outbox."""
    tables = _snapshot(path)
    assert tables["purchase_orders"] == (_PENDING_ORDER,)
    assert tables["budgets"] == (_PENDING_BUDGET,)
    assert tables["outbox"] == ()
    assert tables["approval_resume_outcomes"] == ()
    row = _ledger_row(path)
    assert row[6] == ROOT_KEY.version
    assert row[7] == "AWAITING_APPROVAL"


def _pending(root: Path, *, amount: int = 120_000) -> _Pending:
    root.mkdir(parents=True, exist_ok=True)
    path = database(root, amount=amount)
    pro = provider(path)
    waiting = invoke(
        linked=OLD_GRAPH,
        action=ROOT_KEY,
        bound=bind_action(snapshot(OLD_GRAPH), deployment(), ROOT_KEY),
        provider=pro,
        principal=principal(APPROVE_PERMISSION, RESERVE_PERMISSION),
        grants=grants(),
        parameters=parameters(pro),
        request_key=REQUEST_KEY,
    )
    assert waiting.attempt.code == "AWAITING_APPROVAL"
    assert waiting.execution is not None and waiting.execution.required_approval is not None
    return _Pending(path=path, provider=pro, waiting=waiting, authority=HostAuthority())


def _approve(target: _Pending) -> None:
    approval = target.approval
    decision = approve(
        provider=target.provider,
        authority_provider=target.authority,
        principal=approver(),
        execution_id=target.execution_id,
        callback_key=approval.callback_key,
        expected_intent_fingerprint=approval.intent_fingerprint,
        reason="budget confirmed",
    )
    assert decision.decision is not None


def _resume(
    target: _Pending,
    *,
    path: Path | None = None,
    revisions: tuple[LinkedDeclarations, ...] = (NEWER_GRAPH, OLD_GRAPH),
    bound: tuple[LinkedDeclarations, DefinitionKey] = (OLD_GRAPH, ROOT_KEY),
    caller: Principal | None = None,
    authority: HostAuthority | None = None,
    read_grants: dict[DefinitionKey, ReadGrant] | None = None,
) -> ActionResult:
    linked, action = bound
    return resume(
        provider=provider(path or target.path),
        revisions=revisions,
        bound=bind_action(snapshot(linked), deployment(), action),
        principal=caller or principal(APPROVE_PERMISSION, RESERVE_PERMISSION),
        grants=read_grants if read_grants is not None else grants(),
        execution_id=target.execution_id,
        callback_key=target.approval.callback_key,
        authority_provider=authority or target.authority,
    )


def _invoke_unconditional(
    root: Path, linked: LinkedDeclarations, action: DefinitionKey, amount: int
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = database(root, amount=amount)
    pro = provider(path)
    result = invoke(
        linked=linked,
        action=action,
        bound=bind_action(snapshot(linked), deployment(), action),
        provider=pro,
        principal=principal(APPROVE_PERMISSION, RESERVE_PERMISSION),
        grants=grants(),
        parameters=parameters(pro),
        request_key=REQUEST_KEY,
    )
    assert result.attempt.code == "COMMITTED"
    return path


def test_revision_pair_produces_observably_different_rows(tmp_path: Path) -> None:
    """Control: the pinned and newer revisions commit distinct rows and calls."""
    _NEWER_HANDLER_CALLS.clear()
    pinned = _invoke_unconditional(tmp_path / "pinned", OLD_GRAPH, ROOT_KEY, 99_999)
    assert _NEWER_HANDLER_CALLS == []
    pinned_tables = _snapshot(pinned)
    assert pinned_tables["purchase_orders"] == (("PO-1", TENANT, SCOPE, "APPROVED", 99_999, 1, 2),)
    assert pinned_tables["budgets"] == (("B-1", TENANT, SCOPE, 1_000_000, 99_999, 2),)
    assert _ledger_row(pinned)[6] == ROOT_KEY.version

    newer = _invoke_unconditional(tmp_path / "newer", NEWER_GRAPH, NEWER_ROOT_KEY, 99_999)
    assert _NEWER_HANDLER_CALLS == ["root", "child"]
    newer_tables = _snapshot(newer)
    assert newer_tables["purchase_orders"] == (
        ("PO-1", TENANT, SCOPE, "APPROVED_LATER", 99_999, 1, 2),
    )
    assert newer_tables["budgets"] == (("B-1", TENANT, SCOPE, 1_000_000, 100_999, 2),)
    outbox = newer_tables["outbox"]
    assert len(outbox) == 1
    document = _document(str(outbox[0][2]))
    assert document["action"] == {"identity": ROOT, "version": NEWER_ROOT_KEY.version}
    assert cast(dict[str, object], document["payload"])["approved_amount"] == 100_999
    assert _ledger_row(newer)[6] == NEWER_ROOT_KEY.version


def test_pending_request_stays_uncommitted_until_resume_commits_under_pinned_revision(
    tmp_path: Path,
) -> None:
    """Pending writes no business rows; continuation keeps running the pinned revision."""
    _NEWER_HANDLER_CALLS.clear()
    target = _pending(tmp_path / "pending")
    _assert_pending_business(target.path)
    tables = _snapshot(target.path)
    assert tables["approval_decisions"] == ()
    assert tables["approval_audit"] == ()

    row = _ledger_row(target.path)
    assert row[0:4] == (TENANT, "alice", ROOT, REQUEST_KEY)
    assert row[5] == target.execution_id
    awaiting = _awaiting(target.path)
    assert awaiting.execution_id == target.execution_id
    assert awaiting.action == ROOT_KEY
    pinned = decode_manifest(awaiting.pinned_manifest)
    assert pinned.root.key == ROOT_KEY
    assert {entry.key for entry in pinned.children} == {RESERVE_KEY}
    assert awaiting.material_intent.manifest_digest == manifest_digest(pinned)

    _approve(target)
    _assert_pending_business(target.path)
    assert len(_snapshot(target.path)["approval_decisions"]) == 1
    pending_ledger = _ledger_row(target.path)
    assert pending_ledger[7] == "AWAITING_APPROVAL"

    result = _resume(target)

    assert result.attempt.code == "COMMITTED"
    assert result.execution is not None
    assert result.execution.execution_id == target.execution_id
    assert result.execution.status == "COMMITTED"
    assert result.execution.action == ROOT_KEY
    assert result.execution.children == (RESERVE_KEY,)
    committed_manifest = decode_manifest(result.execution.pinned_manifest or "")
    assert committed_manifest.root.key == ROOT_KEY
    assert {entry.key for entry in committed_manifest.children} == {RESERVE_KEY}
    ledger = _ledger_row(target.path)
    assert ledger[4] == pending_ledger[4]
    assert ledger[5] == target.execution_id
    assert ledger[6] == ROOT_KEY.version
    assert ledger[7] == "COMMITTED"

    committed = _snapshot(target.path)
    assert committed["purchase_orders"] == (_COMMITTED_ORDER,)
    assert committed["budgets"] == (_COMMITTED_BUDGET,)
    outbox = committed["outbox"]
    assert len(outbox) == 1
    assert outbox[0][0] == f"{target.execution_id}:{NotifyWarehouse.identity}"
    assert outbox[0][3] == "PENDING"
    document = _document(str(outbox[0][2]))
    assert document["action"] == {"identity": ROOT, "version": ROOT_KEY.version}
    assert cast(dict[str, object], document["payload"])["approved_amount"] == 120_000
    outcomes = committed["approval_resume_outcomes"]
    assert len(outcomes) == 1 and outcomes[0][2] == "COMMITTED"
    assert _NEWER_HANDLER_CALLS == []


def test_pending_continuation_rechecks_live_authority_on_copies(tmp_path: Path) -> None:
    """Revoked requester, read-grant or approver authority refuses without writes."""
    _NEWER_HANDLER_CALLS.clear()
    target = _pending(tmp_path / "authority")
    _approve(target)
    copies = tmp_path / "copies"

    caller_copy = _copy(target.path, copies / "caller.sqlite3")
    before = _snapshot(caller_copy)
    before_sha = _sha256(caller_copy)
    caller_denied = _resume(target, path=caller_copy, caller=principal(RESERVE_PERMISSION))
    assert caller_denied.attempt.code == "DENIED"
    assert (
        caller_denied.attempt.detail == "the requester lacks the action's live invoke permission."
    )
    assert caller_denied.execution is None
    assert _snapshot(caller_copy) == before
    assert _sha256(caller_copy) == before_sha
    _assert_pending_business(caller_copy)

    grant_copy = _copy(target.path, copies / "grant.sqlite3")
    before = _snapshot(grant_copy)
    before_sha = _sha256(grant_copy)
    exotic_grants = {
        ORDER_KEY: ReadGrant("alice", ORDER_KEY, TENANT, ("other-scope",), READ),
        BUDGET_KEY: ReadGrant("alice", BUDGET_KEY, TENANT, ("other-scope",), READ),
    }
    grant_denied = _resume(target, path=grant_copy, read_grants=exotic_grants)
    assert grant_denied.attempt.code == "DENIED"
    assert grant_denied.attempt.detail == "the resume has no live read grant in the approval scope."
    assert grant_denied.execution is None
    assert _snapshot(grant_copy) == before
    assert _sha256(grant_copy) == before_sha
    _assert_pending_business(grant_copy)

    approver_copy = _copy(target.path, copies / "approver.sqlite3")
    before = _snapshot(approver_copy)
    before_sha = _sha256(approver_copy)
    permission_denied = _resume(target, path=approver_copy, authority=HostAuthority(permissions=()))
    assert permission_denied.attempt.code == "DENIED"
    assert permission_denied.attempt.detail == "the approver lacks the live approval permission."
    role_denied = _resume(target, path=approver_copy, authority=HostAuthority(roles=()))
    assert role_denied.attempt.code == "DENIED"
    assert role_denied.attempt.detail == "the approver lacks the live approval role."
    assert permission_denied.execution is None and role_denied.execution is None
    assert _snapshot(approver_copy) == before
    assert _sha256(approver_copy) == before_sha
    _assert_pending_business(approver_copy)
    assert _NEWER_HANDLER_CALLS == []

    committed = _resume(target)
    assert committed.attempt.code == "COMMITTED"
    assert committed.execution is not None
    assert committed.execution.execution_id == target.execution_id
    assert _ledger_row(target.path)[6] == ROOT_KEY.version
    tables = _snapshot(target.path)
    assert tables["purchase_orders"] == (_COMMITTED_ORDER,)
    assert tables["budgets"] == (_COMMITTED_BUDGET,)
    assert len(tables["outbox"]) == 1
    assert _NEWER_HANDLER_CALLS == []


def test_unresolvable_pin_fails_closed_without_newer_fallback_on_copies(tmp_path: Path) -> None:
    """Missing or corrupted pins are named denials and never fall back to the newer revision."""
    _NEWER_HANDLER_CALLS.clear()
    target = _pending(tmp_path / "pin")
    _approve(target)
    original_before = _snapshot(target.path)
    original_sha = _sha256(target.path)
    copies = tmp_path / "copies"

    removed = _copy(target.path, copies / "removed.sqlite3")
    before = _snapshot(removed)
    before_sha = _sha256(removed)
    missing_denied = _resume(target, path=removed, revisions=(NEWER_GRAPH,))
    assert missing_denied.attempt.code == "DENIED"
    assert missing_denied.attempt.detail == _UNRESOLVABLE_DETAIL
    assert missing_denied.execution is None
    assert _snapshot(removed) == before
    assert _sha256(removed) == before_sha
    _assert_pending_business(removed)
    assert _NEWER_HANDLER_CALLS == []

    recovered = _resume(target, path=removed)
    assert recovered.attempt.code == "COMMITTED"
    assert recovered.execution is not None
    assert recovered.execution.execution_id == target.execution_id
    assert _ledger_row(removed)[6] == ROOT_KEY.version
    removed_tables = _snapshot(removed)
    assert removed_tables["purchase_orders"] == (_COMMITTED_ORDER,)
    assert removed_tables["budgets"] == (_COMMITTED_BUDGET,)
    assert _NEWER_HANDLER_CALLS == []

    corrupted = _copy(target.path, copies / "corrupted.sqlite3")
    corrupted_waiting = _awaiting(corrupted)
    _replace_awaiting(
        corrupted,
        replace(corrupted_waiting, pinned_manifest=corrupted_waiting.pinned_manifest[:-12]),
    )
    before = _snapshot(corrupted)
    before_sha = _sha256(corrupted)
    corrupted_denied = _resume(target, path=corrupted)
    assert corrupted_denied.attempt.code == "DENIED"
    assert corrupted_denied.attempt.detail == _UNRESOLVABLE_DETAIL
    assert corrupted_denied.execution is None
    assert _snapshot(corrupted) == before
    assert _sha256(corrupted) == before_sha
    _assert_pending_business(corrupted)
    assert _NEWER_HANDLER_CALLS == []

    swapped = _copy(target.path, copies / "swapped.sqlite3")
    swapped_waiting = _awaiting(swapped)
    swapped_manifest = decode_manifest(swapped_waiting.pinned_manifest)
    retargeted = encode_manifest(
        replace(swapped_manifest, root=replace(swapped_manifest.root, version="2.1.0"))
    )
    _replace_awaiting(swapped, replace(swapped_waiting, pinned_manifest=retargeted))
    before = _snapshot(swapped)
    before_sha = _sha256(swapped)
    swapped_denied = _resume(target, path=swapped)
    assert swapped_denied.attempt.code == "DENIED"
    assert swapped_denied.attempt.detail == _DIGEST_DETAIL
    assert swapped_denied.execution is None
    assert _snapshot(swapped) == before
    assert _sha256(swapped) == before_sha
    _assert_pending_business(swapped)
    assert _NEWER_HANDLER_CALLS == []

    rebound = _copy(target.path, copies / "rebound.sqlite3")
    before = _snapshot(rebound)
    before_sha = _sha256(rebound)
    rebound_denied = _resume(target, path=rebound, bound=(NEWER_GRAPH, NEWER_ROOT_KEY))
    assert rebound_denied.attempt.code == "DENIED"
    assert rebound_denied.attempt.detail == _BOUND_ROOT_DETAIL
    assert rebound_denied.execution is None
    assert _snapshot(rebound) == before
    assert _sha256(rebound) == before_sha
    _assert_pending_business(rebound)
    assert _NEWER_HANDLER_CALLS == []

    assert _snapshot(target.path) == original_before
    assert _sha256(target.path) == original_sha
    committed = _resume(target)
    assert committed.attempt.code == "COMMITTED"
    assert committed.execution is not None
    assert committed.execution.execution_id == target.execution_id
    assert _ledger_row(target.path)[6] == ROOT_KEY.version
    final_tables = _snapshot(target.path)
    assert final_tables["purchase_orders"] == (_COMMITTED_ORDER,)
    assert final_tables["budgets"] == (_COMMITTED_BUDGET,)
    assert _NEWER_HANDLER_CALLS == []
