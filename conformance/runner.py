"""Run the shared baseline cases and report real outcomes per topology.

The runner exercises only the shipped consumer path. It never writes SQL from
the caller, never builds a stand-in provider and never reports a missing
backend as a pass.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal

from codology import (
    NoSharedTransaction,
    OrderBy,
    ReadDenied,
    UnsupportedSecureQuery,
    bind_action,
    query,
)
from codology.actions.engine import reconcile
from conformance.backends import MissingPrecondition
from conformance.fixtures import AMOUNT, REQUEST_KEY, as_values
from conformance.topology import Topology, target_topologies
from examples.atomic_approval import consumer as approval_consumer
from examples.atomic_approval.wiring import (
    APPROVE_KEY,
    ORDER_KEY,
    alice,
    bob,
    bound_approval,
    grants_for,
    linked_graph,
    outsider,
    published_snapshot,
    split_deployment,
)
from examples.break_glass_access import consumer as access_consumer
from examples.break_glass_access import wiring as access_wiring
from examples.procurement_finance import runtime

CaseName = Literal["main_slice", "approval_outbox_slice"]
CASES: tuple[CaseName, ...] = ("main_slice", "approval_outbox_slice")
DEFAULT_WORKSPACE = Path(".tmp/conformance")


class CaseStatus(StrEnum):
    """What the runner can honestly say about one case."""

    PASSED = "passed"
    FAILED = "failed"
    MISSING_PRECONDITION = "missing precondition"


@dataclass(frozen=True, slots=True)
class CaseResult:
    """One observed case result on one topology."""

    topology: str
    case: CaseName
    status: CaseStatus
    detail: str


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """All case results plus a derived, non-misleading verdict."""

    results: tuple[CaseResult, ...]

    @property
    def failed(self) -> tuple[CaseResult, ...]:
        return tuple(item for item in self.results if item.status is CaseStatus.FAILED)

    @property
    def missing(self) -> tuple[CaseResult, ...]:
        return tuple(
            item for item in self.results if item.status is CaseStatus.MISSING_PRECONDITION
        )

    @property
    def passed(self) -> tuple[CaseResult, ...]:
        return tuple(item for item in self.results if item.status is CaseStatus.PASSED)

    @property
    def exit_code(self) -> int:
        """Zero only when every target topology actually ran and passed."""
        if self.failed:
            return 1
        if self.missing:
            return 2
        return 0

    def summary(self) -> str:
        """Render each result and an explicit overall verdict."""
        lines = [
            f"{item.topology}/{item.case}: {item.status.value} — {item.detail}"
            for item in self.results
        ]
        if self.failed:
            verdict = "FAILED — at least one executed case did not meet its expected outcome."
        elif self.missing:
            verdict = (
                "INCOMPLETE — baseline cases passed where a backend was available; "
                "missing targets were not exercised and no substitute provider was used."
            )
        else:
            verdict = "COMPLETE — every target topology ran and met its expected outcome."
        lines.append(f"Outcome: {verdict}")
        return "\n".join(lines)


def _check(condition: bool, label: str) -> None:
    if not condition:
        raise AssertionError(label)


def run_main_slice(topology: Topology, database: Path) -> None:
    """Query, take refs, invoke, replay, reconcile and observe on one file."""
    expected = topology.expected.main
    provider = topology.new_provider(database)
    principal = alice()
    grants = grants_for(principal)

    pending = approval_consumer.find_orders(provider, principal, grants)
    _check(pending.count == expected.pending_count, f"pending count: {pending.count}")
    _check(
        tuple(row.key for row in pending.rows) == expected.pending_keys,
        f"pending keys: {tuple(row.key for row in pending.rows)}",
    )
    order_row = next((row for row in pending.rows if row.key == expected.pending_keys[0]), None)
    _check(order_row is not None, "the first expected order is not visible")
    if order_row is None:
        return
    budget_row = approval_consumer.find_budget(provider, principal, grants, expected.budget_key)
    _check(
        budget_row.instance_version == expected.budget_version,
        f"budget version before invoke: {budget_row.instance_version}",
    )

    order_ref = order_row.as_ref()
    budget_ref = budget_row.as_ref()
    limit_ref = approval_consumer.find_budget_limit(
        provider, principal, grants, expected.budget_key
    ).as_ref()
    result = approval_consumer.approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order_ref,
        budget=budget_ref,
        limit=limit_ref,
        reason="approved after budget check",
        amount=AMOUNT,
        request_key=REQUEST_KEY,
    )
    _check(result.attempt.code == expected.commit_code, f"invoke: {result.attempt.code}")
    _check(len(result.writes) == expected.write_count, f"write count: {len(result.writes)}")
    _check(
        all(write.rowcount == expected.rowcount for write in result.writes),
        "a guarded write did not match exactly one row",
    )
    _check(
        len({write.transaction for write in result.writes}) == 1,
        "writes did not share one transaction",
    )
    _check(result.execution is not None, "no execution record was returned")
    if result.execution is None:
        return
    execution_id = result.execution.execution_id

    replay = approval_consumer.approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order_ref,
        budget=budget_ref,
        limit=limit_ref,
        reason="approved after budget check",
        amount=AMOUNT,
        request_key=REQUEST_KEY,
    )
    _check(replay.attempt.code == expected.commit_code, f"replay: {replay.attempt.code}")
    _check(replay.execution is not None, "replay returned no execution record")
    if replay.execution is not None:
        _check(replay.execution.deduplicated, "replay did not reuse the stored execution")
        _check(
            replay.execution.execution_id == execution_id,
            "replay returned a different execution",
        )
    _check(replay.writes == (), "replay ran guarded writes again")

    stored = reconcile(
        provider=topology.new_provider(database),
        principal=principal,
        action=APPROVE_KEY,
        request_key=REQUEST_KEY,
    )
    _check(stored.execution is not None, "reconcile found no execution record")
    if stored.execution is not None:
        _check(stored.execution.execution_id == execution_id, "reconcile ids differ")

    still_pending = approval_consumer.find_orders(provider, principal, grants)
    approved = approval_consumer.find_orders(provider, principal, grants, status="APPROVED")
    _check(
        still_pending.count == expected.pending_count_after,
        f"pending after commit: {still_pending.count}",
    )
    _check(
        approved.count == expected.approved_count_after,
        f"approved after commit: {approved.count}",
    )

    observer = topology.require_observer(database)(database)
    order = as_values(observer.row("purchase_orders", expected.pending_keys[0]), "order")
    budget = as_values(observer.row("budgets", expected.budget_key), "budget")
    _check(order["status"] == "APPROVED", f"observed order status: {order['status']}")
    _check(
        order["version"] == expected.order_version_after,
        f"observed order version: {order['version']}",
    )
    _check(
        order["approved_amount"] == expected.approved_amount,
        f"observed approved amount: {order['approved_amount']}",
    )
    _check(
        budget["reserved"] == expected.approved_amount,
        f"observed reserved amount: {budget['reserved']}",
    )
    _check(
        budget["version"] == expected.order_version_after,
        f"observed budget version: {budget['version']}",
    )
    _check(
        observer.count("request_ledger") == expected.ledger_count,
        "ledger row count differs",
    )

    try:
        approval_consumer.find_orders(provider, outsider(), grants_for(outsider()))
    except ReadDenied:
        pass
    else:
        raise AssertionError("a principal without a read grant could query")
    narrow = approval_consumer.find_orders(
        provider, principal, grants_for(principal, scopes=("team-2",))
    )
    _check(
        tuple(row.key for row in narrow.rows) == expected.narrow_keys
        and narrow.count == expected.narrow_count,
        "a narrowed grant exposed rows or a count outside its scope",
    )
    try:
        query(
            provider=provider,
            principal=principal,
            grant=grants[ORDER_KEY],
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
            predicate=None,
            traverse="budget",
        )
    except UnsupportedSecureQuery:
        pass
    else:
        raise AssertionError("an unsupported traversal returned data")
    denied = approval_consumer.approve(
        provider=provider,
        linked=linked_graph(),
        bound=bound_approval(),
        principal=bob(),
        grants=grants_for(bob()),
        order=order_ref,
        budget=budget_ref,
        limit=limit_ref,
        reason="approved after budget check",
        amount=AMOUNT,
        request_key="tenant-a:bob:approve:PO-1:001",
    )
    _check(
        denied.attempt.code == expected.deny_code and denied.execution is None,
        f"invoke without approve: {denied.attempt.code}",
    )
    try:
        bind_action(published_snapshot(), split_deployment(), APPROVE_KEY)
    except NoSharedTransaction:
        pass
    else:
        raise AssertionError("split binding was accepted")


def run_approval_outbox_slice(topology: Topology, database: Path) -> None:
    """Wait, approve, resume, then observe business, ledger and outbox state."""
    expected = topology.expected.approval
    path = access_wiring.install(database, duration_minutes=expected.duration_minutes)
    host = access_wiring.open_host(path)
    observer = topology.require_observer(path)(path)

    request = access_consumer.grant_ref(host)
    session = access_consumer.session_ref(host)
    waiting = access_consumer.request_access(
        host, request_key=expected.request_key, request=request, session=session
    )
    _check(waiting.attempt.code == expected.awaiting_code, f"invoke: {waiting.attempt.code}")
    _check(waiting.execution is not None, "waiting execution has no record")
    if waiting.execution is None or waiting.execution.required_approval is None:
        return
    execution_id = waiting.execution.execution_id
    approval = waiting.execution.required_approval

    pending_grant = as_values(observer.row("grant_requests", expected.grant_key), "pending grant")
    _check(pending_grant["status"] == "PENDING", "grant changed before approval")
    _check(observer.count("outbox") == 0, "outbox was written while waiting")
    _check(observer.count("request_ledger") == expected.ledger_count, "no waiting ledger row")

    decision = access_consumer.approve_access(host, execution_id, approval)
    _check(decision.attempt.reason == "APPROVED", f"decision: {decision.attempt.reason}")
    decision_grant = as_values(observer.row("grant_requests", expected.grant_key), "after decision")
    _check(decision_grant["status"] == "PENDING", "approval alone committed business state")

    finished = access_consumer.resume_access(host, execution_id, approval.callback_key)
    _check(finished.attempt.code == expected.commit_code, f"resume: {finished.attempt.code}")
    grant = as_values(observer.row("grant_requests", expected.grant_key), "granted row")
    session_row = as_values(observer.row("audit_sessions", expected.session_key), "session row")
    _check(grant["status"] == expected.granted_status, f"grant status: {grant['status']}")
    _check(grant["version"] == expected.version_after, f"grant version: {grant['version']}")
    _check(
        session_row["status"] == expected.session_status,
        f"session status: {session_row['status']}",
    )
    _check(
        session_row["version"] == expected.version_after,
        f"session version: {session_row['version']}",
    )
    ledger = observer.rows("request_ledger")
    _check(
        len(ledger) == expected.ledger_count
        and ledger[0]["status"] == expected.committed_ledger_status,
        "ledger was not committed with the business writes",
    )
    _check(
        observer.count("outbox") == expected.outbox_count,
        "outbox intent was not committed with the business writes",
    )

    deliveries = access_consumer.relay_once(host)
    _check(len(deliveries) == 1, f"delivery count: {len(deliveries)}")
    _check(
        deliveries[0].status == expected.effect_status,
        f"delivery status: {deliveries[0].status}",
    )
    effects = observer.rows("effect_delivery")
    _check(
        len(effects) == 1 and effects[0]["status"] == expected.effect_status,
        "effect state does not match the committed outbox",
    )
    _check(
        observer.count("local_notifications") == expected.notification_count,
        "notification was not delivered once",
    )
    _check(access_consumer.relay_once(host) == (), "relay replay delivered again")


def run_case(topology: Topology, case: CaseName, workspace: Path) -> CaseResult:
    """Run one case on one topology, or name why it could not run."""
    if not topology.availability.available:
        return CaseResult(
            topology.name,
            case,
            CaseStatus.MISSING_PRECONDITION,
            "; ".join(topology.availability.missing),
        )
    database = workspace / topology.name / f"{case}.sqlite3"
    try:
        if case == "main_slice":
            topology.require_seed(database)(database)
            run_main_slice(topology, database)
        else:
            run_approval_outbox_slice(topology, database)
    except MissingPrecondition as exc:
        return CaseResult(topology.name, case, CaseStatus.MISSING_PRECONDITION, str(exc))
    except AssertionError as exc:
        return CaseResult(topology.name, case, CaseStatus.FAILED, str(exc))
    except Exception as exc:  # a real adapter failure is a failed case, never a pass
        return CaseResult(topology.name, case, CaseStatus.FAILED, f"{type(exc).__name__}: {exc}")
    return CaseResult(topology.name, case, CaseStatus.PASSED, "expected outcome observed")


def run_all(workspace: Path | None = None) -> RunOutcome:
    """Run every case on every target topology."""
    root = workspace if workspace is not None else DEFAULT_WORKSPACE
    return RunOutcome(
        tuple(run_case(topology, case, root) for topology in target_topologies() for case in CASES)
    )


def describe(argv: Sequence[str] | None = None) -> Path:
    """Resolve an optional scratch workspace from a CLI argument."""
    if argv:
        return Path(argv[0])
    return DEFAULT_WORKSPACE


__all__ = [
    "CASES",
    "DEFAULT_WORKSPACE",
    "CaseName",
    "CaseResult",
    "CaseStatus",
    "RunOutcome",
    "describe",
    "run_all",
    "run_approval_outbox_slice",
    "run_case",
    "run_main_slice",
]
