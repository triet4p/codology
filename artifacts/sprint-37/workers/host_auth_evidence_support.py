"""Support helpers for the host-auth evidence runner: counting provider
probe, independent SQLite observer, and the conditional-approval wiring
(read resources / invoke contract) shared by the runner's cases."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from codology.actions.ledger import EXECUTION_READ_PERMISSION
from codology.adapters.sqlite.audit import recorder_for_provider
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.policy import PermissionClaim
from codology.host.business import HostReadToolset, ReadResource
from codology.host.invoke import InvokeContract
from codology.read.query import OrderBy
from examples.conditional_approval import database, declarations as d, wiring

SCOPE = database.SCOPE
ORDER_READ = "purchase_order.read"
BUDGET_READ = "budget.read"
WRITE_PERMISSION = "field.write"
APPROVAL_ACTION = "approve"


class Probe:
    """Count real provider calls while delegating unchanged."""

    def __init__(self, inner: SQLiteProvider) -> None:
        self.inner = inner
        self.fetch_calls = 0
        self.resolve_calls = 0
        self.begin_calls = 0

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)

    def fetch(self, request: object) -> object:
        self.fetch_calls += 1
        return self.inner.fetch(request)  # type: ignore[attr-defined]

    def resolve(self, ref: object, grant: object) -> object:
        self.resolve_calls += 1
        return self.inner.resolve(ref, grant)  # type: ignore[attr-defined]

    def begin(self, plan: object) -> object:
        self.begin_calls += 1
        return self.inner.begin(plan)  # type: ignore[attr-defined]

    def reset(self) -> None:
        self.fetch_calls = self.resolve_calls = self.begin_calls = 0

    def total(self) -> int:
        return self.fetch_calls + self.resolve_calls + self.begin_calls


def read_resources() -> tuple[ReadResource, ...]:
    return (
        ReadResource(
            wiring.ORDER_KEY,
            d.PurchaseOrder,
            (PermissionClaim(d.ORDER, "read", ORDER_READ),),
            (SCOPE,),
            ("status", "amount"),
            OrderBy("status"),
        ),
        ReadResource(
            wiring.BUDGET_KEY,
            d.Budget,
            (PermissionClaim(d.BUDGET, "read", BUDGET_READ),),
            (SCOPE,),
            ("ceiling", "reserved"),
            OrderBy("ceiling"),
        ),
    )


def invoke_contract(provider: Probe) -> InvokeContract:
    graph = wiring.current_graph()
    return InvokeContract(
        action=wiring.ROOT_KEY,
        order=wiring.ORDER_KEY,
        budget=wiring.BUDGET_KEY,
        linked=graph,
        bound=wiring.bound_root(graph),
        provider=provider,  # type: ignore[arg-type]
        claims=(
            PermissionClaim(d.ROOT, APPROVAL_ACTION, d.APPROVE_PERMISSION),
            PermissionClaim(d.RESERVE, "reserve", d.RESERVE_PERMISSION),
        ),
        read_claims={
            wiring.ORDER_KEY: PermissionClaim(d.ORDER, "read", ORDER_READ),
            wiring.BUDGET_KEY: PermissionClaim(d.BUDGET, "read", BUDGET_READ),
        },
        write_claims={
            wiring.ORDER_KEY: (PermissionClaim(d.ORDER, "status", WRITE_PERMISSION),),
            wiring.BUDGET_KEY: (PermissionClaim(d.BUDGET, "reserved", WRITE_PERMISSION),),
        },
        record_claim=PermissionClaim(d.ROOT, APPROVAL_ACTION, EXECUTION_READ_PERMISSION),
        scopes=(SCOPE,),
        currency="USD",
        amount_parameter=None,
        audit_recorder=recorder_for_provider(provider),
    )


def observer(path: Path) -> dict[str, object]:
    """Independent read-only snapshot outside the engine."""
    uri = "file:" + path.as_posix() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        orders = [dict(r) for r in conn.execute("SELECT * FROM purchase_orders ORDER BY id")]
        budgets = [dict(r) for r in conn.execute("SELECT * FROM budgets ORDER BY id")]
        counts: dict[str, int] = {}
        tables = [
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        ]
        for table in tables:
            low = table.lower()
            if any(mark in low for mark in ("execution", "decision", "outbox", "ledger")):
                counts[table] = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        return {"orders": orders, "budgets": budgets, "counts": counts}


def body_of(reply: object) -> dict[str, object] | None:
    texts = getattr(reply, "texts", ())
    if not texts:
        return None
    try:
        value = json.loads(texts[0])
    except (TypeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None
