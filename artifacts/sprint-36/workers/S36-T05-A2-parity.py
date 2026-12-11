"""Durable before/after parity harness for the S36-T05 invoke split.

Materializes the base engine (git 20af074) and the candidate worktree engine
into separate scratch trees, runs the same scenario driver under both, and
compares SQL text + bind parameters, outcomes/exceptions, handler-run counts,
and final physical DB rows (business + ledger + outbox tables).

Usage: uv run python artifacts/sprint-36/workers/S36-T05-A2-parity.py
Reads/writes only under <repo>/.tmp/ and this file's JSON sibling.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BASE_REV = "20af0748c9849550eeee477978595610585443f4"
REPO = Path(__file__).resolve().parents[3]
OUT_JSON = Path(__file__).with_name("S36-T05-A2-parity.json")
SCRATCH = REPO / ".tmp" / "s36-t05-a2-parity"
ENGINE_REL = "src/codology/actions/engine.py"

DRIVER = r'''
from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from codology import (
    BoundAction,
    Capability,
    Comparison,
    DefinitionKey,
    Deployment,
    Enlistment,
    LinkedDeclarations,
    ModuleDeclarations,
    OrderBy,
    Principal,
    Provider,
    ReadGrant,
    VersionedRef,
    bind_action,
    link,
    load,
    query,
    snapshot,
)
from codology.actions.engine import HandlerCtx, ResolvedObject, invoke
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.declarations import Action, Module, ObjectRef, ObjectType, Param
from codology.declarations.behavior import Approval
from codology.read.mapping import ResourceBinding

ORDER = "procurement.purchase_order"
BUDGET = "finance.budget"
ORDER_KEY = DefinitionKey(ORDER, "1.0.0")
BUDGET_KEY = DefinitionKey(BUDGET, "1.0.0")
APPROVE_KEY = DefinitionKey("procurement.approve_order", "1.1.0")
DUAL_KEY = DefinitionKey("procurement.approve_and_reserve", "1.1.0")
CALL_KEY = DefinitionKey("procurement.call_reserve", "1.1.0")
RESERVE_KEY = DefinitionKey("finance.reserve_budget", "1.0.0")
REJECT_KEY = DefinitionKey("procurement.reject_after_child", "1.0.0")
WAITING_KEY = DefinitionKey("procurement.approve_waiting", "1.0.0")
SESSION = "sqlite:main"
TENANT = "A"
SCOPE = "team1"
APPROVE = "purchase_order.approve"
RESERVE = "budget.reserve"
READ = "purchase_order.read"
HEX32 = re.compile(r"[0-9a-f]{32}")
HEX64 = re.compile(r"[0-9a-f]{64}")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?")

REAL_CONNECT = sqlite3.connect
LOG: list = []
HOOK: Callable | None = None
RUNS = [0]
TXN: dict = {}


def norm(value):
    if isinstance(value, str):
        return TIMESTAMP.sub("TS", HEX64.sub("FP", HEX32.sub("EXEC", value)))
    if isinstance(value, bytes):
        try:
            return {"bytes": norm(value.decode("utf-8"))}
        except UnicodeDecodeError:
            return {"bytes_len": len(value)}
    if isinstance(value, (list, tuple)):
        return [norm(item) for item in value]
    return value


class RecordingConnection:
    def __init__(self, real):
        object.__setattr__(self, "_real", real)

    def execute(self, sql, parameters=()):
        LOG.append([norm(sql), norm(list(parameters))])
        return self._real.execute(sql, parameters)

    def executemany(self, sql, seq):
        seq = list(seq)
        LOG.append([norm(sql), norm(seq)])
        return self._real.executemany(sql, seq)

    def executescript(self, script):
        LOG.append([norm(script), []])
        return self._real.executescript(script)

    def cursor(self, *args, **kwargs):
        return self._real.cursor(*args, **kwargs)

    def __enter__(self):
        self._real.__enter__()
        return self

    def __exit__(self, *args):
        return self._real.__exit__(*args)

    def __getattr__(self, name):
        return getattr(self._real, name)

    def __setattr__(self, name, value):
        setattr(self._real, name, value)


def recording_connect(*args, **kwargs):
    return RecordingConnection(REAL_CONNECT(*args, **kwargs))


class PurchaseOrder(ObjectType):
    identity = ORDER
    version = "1.0.0"
    keyType = "PO"
    status: str
    approved_amount: int


class Budget(ObjectType):
    identity = BUDGET
    version = "1.0.0"
    keyType = "B"
    balance: int


class ApproveOrder(Action):
    identity = APPROVE_KEY.identity
    version = APPROVE_KEY.version
    order: ObjectRef[PurchaseOrder]
    reason: str
    reads = (PurchaseOrder,)
    writes = (PurchaseOrder,)
    permission = APPROVE

    def handler(self, ctx: HandlerCtx, order: PurchaseOrder, reason: str) -> None:
        RUNS[0] += 1
        if HOOK is not None:
            HOOK(ctx, cast(ResolvedObject[object], order), reason)
            return
        ctx.require(order.status == "PENDING_APPROVAL", reason="order_not_pending")
        ctx.require(bool(reason.strip()), reason="reason_required")
        ctx.uow.register_mutation(
            order, status="APPROVED", approved_amount=40_000, expectedVersion=order.version
        )


class ApproveAndReserve(Action):
    identity = DUAL_KEY.identity
    version = DUAL_KEY.version
    order: ObjectRef[PurchaseOrder]
    budget: ObjectRef[Budget]
    reads = (PurchaseOrder, Budget)
    writes = (PurchaseOrder, Budget)
    permission = APPROVE

    def handler(self, ctx: HandlerCtx, order: PurchaseOrder, budget: Budget) -> None:
        RUNS[0] += 1
        ctx.uow.register_mutation(
            order, status="APPROVED", approved_amount=40_000, expectedVersion=order.version
        )
        ctx.uow.register_mutation(
            budget, balance=60_000, expectedVersion=cast(ResolvedObject[object], budget).version
        )


class ReserveBudget(Action):
    identity = RESERVE_KEY.identity
    version = RESERVE_KEY.version
    budget: ObjectRef[Budget]
    reads = (Budget,)
    writes = (Budget,)
    permission = RESERVE

    def handler(self, ctx: HandlerCtx, budget: Budget) -> None:
        RUNS[0] += 1
        ctx.uow.register_mutation(
            budget, balance=60_000, expectedVersion=cast(ResolvedObject[object], budget).version
        )


class CallReserve(Action):
    identity = CALL_KEY.identity
    version = CALL_KEY.version
    order: ObjectRef[PurchaseOrder]
    budget: ObjectRef[Budget]
    reads = (PurchaseOrder, Budget)
    writes = (PurchaseOrder,)
    calls = (RESERVE_KEY.identity,)
    permission = APPROVE

    def handler(self, ctx: HandlerCtx, order: PurchaseOrder, budget: Budget) -> None:
        RUNS[0] += 1
        ctx.call(RESERVE_KEY.identity, budget=budget)
        ctx.uow.register_mutation(
            order, status="APPROVED", approved_amount=40_000, expectedVersion=order.version
        )


class RejectAfterChild(Action):
    identity = REJECT_KEY.identity
    version = REJECT_KEY.version
    order: ObjectRef[PurchaseOrder]
    budget: ObjectRef[Budget]
    reads = (PurchaseOrder, Budget)
    writes = (PurchaseOrder,)
    calls = (RESERVE_KEY.identity,)
    permission = APPROVE

    def handler(self, ctx: HandlerCtx, order: PurchaseOrder, budget: Budget) -> None:
        RUNS[0] += 1
        ctx.call(RESERVE_KEY.identity, budget=budget)
        ctx.require(False, reason="after_child_reject")


class ApproveWaiting(Action):
    identity = WAITING_KEY.identity
    version = WAITING_KEY.version
    order: ObjectRef[PurchaseOrder]
    reason: str
    reads = (PurchaseOrder,)
    writes = (PurchaseOrder,)
    permission = APPROVE
    approval = Approval.conditional(
        when=Param("reason") != "", role="finance_director", self_approval=False
    )

    def handler(self, ctx: HandlerCtx, order: PurchaseOrder, reason: str) -> None:
        RUNS[0] += 1
        ctx.require(order.status == "PENDING_APPROVAL", reason="order_not_pending")
        ctx.uow.register_mutation(
            order, status="APPROVED", approved_amount=40_000, expectedVersion=order.version
        )


class Procurement(Module):
    identity = "procurement"
    version = "1.0.0"
    exports = (PurchaseOrder, ApproveOrder, ApproveAndReserve, CallReserve, RejectAfterChild, ApproveWaiting)


class Finance(Module):
    identity = "finance"
    version = "1.0.0"
    exports = (Budget, ReserveBudget)


SCHEMA = """
CREATE TABLE purchase_orders (
    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    status TEXT NOT NULL, approved_amount INTEGER, created_at INTEGER NOT NULL,
    version INTEGER NOT NULL
);
CREATE TABLE budgets (
    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    balance INTEGER NOT NULL, version INTEGER NOT NULL
);
CREATE TABLE request_ledger (
    tenant TEXT NOT NULL, principal TEXT NOT NULL, action TEXT NOT NULL,
    request_key TEXT NOT NULL, intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL, action_version TEXT NOT NULL,
    status TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
CREATE TABLE outbox (id TEXT PRIMARY KEY, dedup_id TEXT NOT NULL, payload TEXT NOT NULL);
"""


def seed(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = REAL_CONNECT(path)
    try:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT INTO purchase_orders (id, tenant, scope, status, approved_amount,"
            " created_at, version) VALUES ('PO-1', 'A', 'team1', 'PENDING_APPROVAL', NULL, 1, 1)"
        )
        conn.execute(
            "INSERT INTO budgets (id, tenant, scope, balance, version)"
            " VALUES ('B-1', 'A', 'team1', 100000, 1)"
        )
        conn.commit()
    finally:
        conn.close()


def provider(path: Path) -> SQLiteProvider:
    return SQLiteProvider(
        path,
        SESSION,
        (
            ResourceBinding(ORDER, "1.0.0", "purchase_orders", ("status", "approved_amount"),
                            tenant_column="tenant", scope_column="scope"),
            ResourceBinding(BUDGET, "1.0.0", "budgets", ("balance",),
                            tenant_column="tenant", scope_column="scope"),
        ),
    )


def linked() -> LinkedDeclarations:
    return link(
        load(
            ModuleDeclarations(Procurement, (PurchaseOrder, ApproveOrder, ApproveAndReserve, CallReserve, RejectAfterChild, ApproveWaiting)),
            ModuleDeclarations(Finance, (Budget, ReserveBudget)),
        )
    )


def bound(action: DefinitionKey, *, delegated: bool = False) -> BoundAction:
    from codology import DelegationGrant, DelegationPrincipal
    grants = (
        (DelegationGrant(action.identity, RESERVE_KEY.identity, RESERVE,
                         DelegationPrincipal.REQUESTER),)
        if delegated else ()
    )
    deployment = Deployment(
        providers=(Provider("orders-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(Enlistment(ORDER, "orders-db", SESSION), Enlistment(BUDGET, "orders-db", SESSION)),
        delegations=grants,
    )
    return bind_action(snapshot(linked()), deployment, action)


def principal(*permissions: str) -> Principal:
    return Principal("alice", TENANT, frozenset({READ, *permissions}))


def grant(definition: DefinitionKey, scopes: tuple = (SCOPE,)) -> ReadGrant:
    return ReadGrant("alice", definition, TENANT, scopes, READ)


def ref(prov: SQLiteProvider, princ: Principal, gr: ReadGrant, definition: DefinitionKey):
    predicate = Comparison("status", "==", "PENDING_APPROVAL") if definition == ORDER_KEY else None
    page = query(provider=prov, principal=princ, grant=gr, from_=definition,
                 target=PurchaseOrder if definition == ORDER_KEY else Budget,
                 order=OrderBy("created_at") if definition == ORDER_KEY else OrderBy("id"),
                 predicate=predicate, limit=1)
    assert len(page.rows) == 1
    return page.rows[0].as_ref()


def txn_id(raw: str) -> str:
    if raw not in TXN:
        TXN[raw] = f"T{len(TXN)}"
    return TXN[raw]


def outcome_of(result) -> dict:
    ex = result.execution
    return {
        "code": result.attempt.code,
        "detail": norm(result.attempt.detail),
        "reason": norm(result.attempt.reason),
        "request_key": result.attempt.request_key,
        "fingerprint": norm(result.attempt.intent_fingerprint),
        "execution": None if ex is None else {
            "status": ex.status,
            "deduplicated": ex.deduplicated,
            "action": [ex.action.identity, ex.action.version],
            "children": [[c.identity, c.version] for c in ex.children],
            "committed": [[c.resource, c.key, c.version, norm(str(c.changes))] for c in ex.committed],
        },
        "writes": [[w.resource, w.key, w.rowcount, txn_id(w.transaction)] for w in result.writes],
    }


def call(path: Path, action: DefinitionKey, params: Mapping, **kwargs) -> dict:
    princ = kwargs.pop("principal", None) or principal(APPROVE, RESERVE)
    scopes = kwargs.pop("scopes", (SCOPE,))
    delegated = kwargs.pop("delegated", False)
    LOG.clear()
    try:
        result = invoke(
            linked=linked(), action=action, bound=bound(action, delegated=delegated),
            provider=provider(path), principal=princ,
            grants={ORDER_KEY: grant(ORDER_KEY, scopes), BUDGET_KEY: grant(BUDGET_KEY, scopes)},
            parameters=params, **kwargs,
        )
        body = outcome_of(result)
    except Exception as exc:  # harness records escapes instead of hiding them
        body = {"exception": type(exc).__name__, "message": norm(str(exc))}
    return {"outcome": body, "sql": list(LOG)}


def dump_db(path: Path) -> dict:
    conn = REAL_CONNECT(path)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()]
        return {t: [norm(list(row)) for row in conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall()]
                for t in tables}
    finally:
        conn.close()


def run_scenario(root: Path, name: str, build) -> dict:
    global HOOK
    HOOK = None
    RUNS[0] = 0
    TXN.clear()
    path = root / f"{name}.sqlite3"
    seed(path)
    invokes = build(path)
    return {"invokes": invokes, "handler_runs": RUNS[0], "db": dump_db(path)}


def main() -> None:
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    sqlite3.connect = recording_connect  # provider lookups resolve at call time
    prov = lambda p: provider(p)  # noqa: E731
    scenarios: dict = {}

    def s_commit(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, APPROVE_KEY, {"order": r, "reason": "approved after budget check"})]
    scenarios["commit_once"] = run_scenario(root, "commit_once", s_commit)

    def s_replay(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        params = {"order": r, "reason": "approved"}
        return [call(p, APPROVE_KEY, params, request_key="rk-replay-1"),
                call(p, APPROVE_KEY, params, request_key="rk-replay-1")]
    scenarios["replay_same_key"] = run_scenario(root, "replay_same_key", s_replay)

    def s_changed(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, APPROVE_KEY, {"order": r, "reason": "approved"}, request_key="rk-change-1"),
                call(p, APPROVE_KEY, {"order": r, "reason": "changed"}, request_key="rk-change-1")]
    scenarios["changed_intent_same_key"] = run_scenario(root, "changed_intent_same_key", s_changed)

    def s_badfp(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, APPROVE_KEY, {"order": r, "reason": "approved"},
                     request_key="rk-fp-1", intent_fingerprint="bogus")]
    scenarios["intent_fingerprint_mismatch"] = run_scenario(root, "intent_fingerprint_mismatch", s_badfp)

    def s_perm(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, APPROVE_KEY, {"order": r, "reason": "ok"}, principal=principal())]
    scenarios["permission_lost_after_query"] = run_scenario(root, "permission_lost_after_query", s_perm)

    def s_scope(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, APPROVE_KEY, {"order": r, "reason": "ok"}, scopes=("team2",))]
    scenarios["revoked_scope"] = run_scenario(root, "revoked_scope", s_scope)

    def s_wrongtype(p):
        br = ref(prov(p), principal(APPROVE), grant(BUDGET_KEY), BUDGET_KEY)
        return [call(p, APPROVE_KEY, {"order": br, "reason": "ok"})]
    scenarios["wrong_ref_type"] = run_scenario(root, "wrong_ref_type", s_wrongtype)

    def s_wrongver(p):
        orig = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        wrong = VersionedRef.issue(DefinitionKey(ORDER, "9.9.9"), orig.key,
                                   orig.instance_version, provenance=orig._seal)
        return [call(p, APPROVE_KEY, {"order": wrong, "reason": "ok"})]
    scenarios["wrong_ref_version"] = run_scenario(root, "wrong_ref_version", s_wrongver)

    def s_stale(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        conn = REAL_CONNECT(p)
        try:
            conn.execute("UPDATE purchase_orders SET version = version + 1 WHERE id = 'PO-1'")
            conn.commit()
        finally:
            conn.close()
        return [call(p, APPROVE_KEY, {"order": r, "reason": "ok"})]
    scenarios["stale_ref"] = run_scenario(root, "stale_ref", s_stale)

    def s_bizreject(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, APPROVE_KEY, {"order": r, "reason": "  "})]
    scenarios["business_reject"] = run_scenario(root, "business_reject", s_bizreject)

    def s_world(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        def interfere(ctx, order, reason):
            conn = REAL_CONNECT(p)
            try:
                conn.execute("UPDATE purchase_orders SET status = 'CANCELLED', version = version + 1 WHERE id = 'PO-1'")
                conn.commit()
            finally:
                conn.close()
            ctx.uow.register_mutation(order, status="APPROVED", approved_amount=40_000,
                                      expectedVersion=order.version)
        global HOOK
        HOOK = interfere
        return [call(p, APPROVE_KEY, {"order": r, "reason": "ok"})]
    scenarios["world_change_stale"] = run_scenario(root, "world_change_stale", s_world)

    def s_dual(p):
        oref = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        bref = ref(prov(p), principal(APPROVE), grant(BUDGET_KEY), BUDGET_KEY)
        return [call(p, DUAL_KEY, {"order": oref, "budget": bref})]
    scenarios["dual_write_one_txn"] = run_scenario(root, "dual_write_one_txn", s_dual)

    def s_child(p):
        oref = ref(prov(p), principal(APPROVE, RESERVE), grant(ORDER_KEY), ORDER_KEY)
        bref = ref(prov(p), principal(APPROVE, RESERVE), grant(BUDGET_KEY), BUDGET_KEY)
        denied = call(p, CALL_KEY, {"order": oref, "budget": bref},
                      principal=principal(APPROVE), delegated=True)
        allowed = call(p, CALL_KEY, {"order": oref, "budget": bref}, delegated=True)
        return [denied, allowed]
    scenarios["child_call_permission"] = run_scenario(root, "child_call_permission", s_child)

    def s_field(p):
        r = ref(prov(p), principal(APPROVE, RESERVE), grant(ORDER_KEY), ORDER_KEY)
        def authorize(definition, fields):
            if definition == ORDER_KEY and fields <= frozenset({"status"}):
                return
            raise PermissionError("field write denied")
        return [call(p, APPROVE_KEY, {"order": r, "reason": "approved"}, write_authorizer=authorize)]
    scenarios["field_authorizer_denies"] = run_scenario(root, "field_authorizer_denies", s_field)

    def s_undeclared(p):
        oref = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        bref = ref(prov(p), principal(APPROVE), grant(BUDGET_KEY), BUDGET_KEY)
        def stray(ctx, order, reason):
            budget = ctx.resolve(bref)
            ctx.uow.register_mutation(budget, balance=0, expectedVersion=budget.version)
        global HOOK
        HOOK = stray
        return [call(p, APPROVE_KEY, {"order": oref, "reason": "ok"})]
    scenarios["undeclared_write_denied"] = run_scenario(root, "undeclared_write_denied", s_undeclared)

    def s_nomutation(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        def noop(ctx, order, reason):
            return None
        global HOOK
        HOOK = noop
        return [call(p, APPROVE_KEY, {"order": r, "reason": "ok"})]
    scenarios["no_mutation_registered"] = run_scenario(root, "no_mutation_registered", s_nomutation)

    def s_stranger(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        stranger = Principal("stranger", TENANT, frozenset({READ, APPROVE}))
        return [call(p, APPROVE_KEY, {"order": r, "reason": "ok"}, principal=stranger)]
    scenarios["stranger_no_leak"] = run_scenario(root, "stranger_no_leak", s_stranger)

    def s_badparams(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, APPROVE_KEY, {"order": r})]
    scenarios["missing_parameter"] = run_scenario(root, "missing_parameter", s_badparams)

    def s_child_reject(p):
        oref = ref(prov(p), principal(APPROVE, RESERVE), grant(ORDER_KEY), ORDER_KEY)
        bref = ref(prov(p), principal(APPROVE, RESERVE), grant(BUDGET_KEY), BUDGET_KEY)
        return [call(p, REJECT_KEY, {"order": oref, "budget": bref}, delegated=True)]
    scenarios["child_then_reject"] = run_scenario(root, "child_then_reject", s_child_reject)

    def s_awaiting_replay(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        params = {"order": r, "reason": "approved"}
        return [call(p, WAITING_KEY, params, request_key="rk-wait-1"),
                call(p, WAITING_KEY, params, request_key="rk-wait-1")]
    scenarios["awaiting_first_and_replay"] = run_scenario(root, "awaiting_first_and_replay", s_awaiting_replay)

    def s_awaiting_changed(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, WAITING_KEY, {"order": r, "reason": "approved"}, request_key="rk-wait-2"),
                call(p, WAITING_KEY, {"order": r, "reason": "changed"}, request_key="rk-wait-2")]
    scenarios["awaiting_changed_intent"] = run_scenario(root, "awaiting_changed_intent", s_awaiting_changed)

    def s_awaiting_nokey(p):
        r = ref(prov(p), principal(APPROVE), grant(ORDER_KEY), ORDER_KEY)
        return [call(p, WAITING_KEY, {"order": r, "reason": "approved"})]
    scenarios["awaiting_no_request_key"] = run_scenario(root, "awaiting_no_request_key", s_awaiting_nokey)

    print(json.dumps(scenarios, sort_keys=True))


if __name__ == "__main__":
    main()
'''


def normalize(value):
    if isinstance(value, str):
        return re.sub(r"[0-9a-f]{32}", "EXEC", value)
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in value.items()}
    return value


def build_tree(label: str, *, base: bool) -> Path:
    dest = SCRATCH / label / "src"
    shutil.copytree(REPO / "src", dest)
    if base:
        engine = dest / "codology" / "actions" / "engine.py"
        engine.write_text(
            subprocess.run(
                ["git", "show", f"{BASE_REV}:{ENGINE_REL}"],
                cwd=REPO, check=True, capture_output=True, text=True,
            ).stdout,
            encoding="utf-8",
        )
    return dest


def run_driver(label: str, src: Path) -> dict:
    driver = SCRATCH / "driver.py"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(src) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONHASHSEED"] = "0"
    proc = subprocess.run(
        [sys.executable, str(driver), str(SCRATCH / f"{label}-out")],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=600, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"driver[{label}] failed rc={proc.returncode}\n{proc.stderr[-4000:]}")
    return json.loads(proc.stdout)


def main() -> int:
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    SCRATCH.mkdir(parents=True)
    (SCRATCH / "driver.py").write_text(DRIVER, encoding="utf-8")
    base = normalize(run_driver("base", build_tree("base", base=True)))
    cand = normalize(run_driver("cand", build_tree("cand", base=False)))
    names = sorted(set(base) | set(cand))
    scenarios = {}
    mismatches = []
    for name in names:
        identical = base.get(name) == cand.get(name)
        if not identical:
            mismatches.append(name)
        scenarios[name] = {
            "identical": identical,
            "base": base.get(name),
            "candidate": cand.get(name),
        }
    candidate_engine = REPO / ENGINE_REL
    report = {
        "base_rev": BASE_REV,
        "candidate_engine_sha256": hashlib.sha256(candidate_engine.read_bytes()).hexdigest(),
        "scenario_count": len(names),
        "identical_count": len(names) - len(mismatches),
        "mismatches": mismatches,
        "scenarios": scenarios,
    }
    OUT_JSON.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"{'PASS' if not mismatches else 'FAIL'}: "
        f"{report['identical_count']}/{report['scenario_count']} identical "
        f"(mismatches={mismatches}) -> {OUT_JSON}"
    )
    return 0 if not mismatches else 1


if __name__ == "__main__":
    raise SystemExit(main())
