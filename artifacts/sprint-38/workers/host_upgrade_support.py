# ruff: noqa: E402
"""Host upgrade wiring for the S38-T06 upgrade runner.

Plays the trusted host parent like the T03/T04/T05 supports, but drives
only the upgrade concern on the admitted candidate: a pinned consumer
execution stays AWAITING_APPROVAL (pin ``2.0.0``) while the host applies
one approved additive schema lineage (nullable ``memo`` column,
``data-v1 -> data-v2``) through the real versioned SQLite migration
facade, then replays/resumes/commits that same pending execution under
the upgraded schema. Two history-changing migration declarations
(definition-version and codec changes) must be refused at preflight
with the live file untouched, and the default serving path afterwards
stays on ``data-v2``: the rollback point created at apply time is
never restored over the live file and no reverse migration runs.
Every vector snapshots the independent observer around the step.
"""

from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from host_deny_support import (
    body,
    call,
    fresh_fixture,
    handle_for,
    invoke_args,
    obs,
    query_budgets,
    query_orders,
)
from host_journey_support import Reporter, rec
from host_resume_support import _committed_ok, _pending_ok, _pin_of, record
from host_surface_evidence_support import both_resources, make_requester_host
from host_surface_scenarios_main import decide_approve

from codology import Capability, Provider, validate_modules
from codology.adapters.sqlite.schema_migration import (
    AddColumn,
    MigrationHost,
    SchemaMigration,
    apply_migration,
    preflight_migration,
    require_binding_version,
)
from codology.adapters.value_codec import StorageProfile
from codology.host.invoke import INVOKE_TOOL_NAME
from codology.host.workflow import RESUME_TOOL_NAME
from codology.model.loading import ModuleDeclarations
from codology.read.mapping import ResourceBinding
from examples.conditional_approval import declarations as d

UPGRADE_VECTORS = (
    "upgrade-setup-pending-pin",
    "upgrade-host-ddl-normalized",
    "upgrade-additive-preflight",
    "upgrade-additive-apply",
    "upgrade-additive-preserves-rows",
    "upgrade-gate-accepts-upgraded-schema",
    "upgrade-gate-rejects-old-mapping",
    "upgrade-pending-replay-after-upgrade",
    "upgrade-pending-resume-committed-after-upgrade",
    "upgrade-committed-replay-after-upgrade",
    "upgrade-breaking-definition-version-denied",
    "upgrade-breaking-codec-denied",
    "upgrade-default-rollback-no-restore",
)

ACTION = "procurement.approve_purchase_order"
PIN = "2.0.0"
ORDER_BEFORE = ResourceBinding(
    d.ORDER,
    "1.0.0",
    "purchase_orders",
    ("status", "amount"),
    tenant_column="tenant",
    scope_column="scope",
)
BUDGET_BINDING = ResourceBinding(
    d.BUDGET,
    "1.0.0",
    "budgets",
    ("ceiling", "reserved"),
    tenant_column="tenant",
    scope_column="scope",
)
ORDER_AFTER = replace(ORDER_BEFORE, columns=("status", "amount", "memo"))
BEFORE_BINDINGS = (ORDER_BEFORE, BUDGET_BINDING)
AFTER_BINDINGS = (ORDER_AFTER, BUDGET_BINDING)


def _validation() -> object:
    return validate_modules(
        ModuleDeclarations(d.Procurement, (d.PurchaseOrder,)),
        ModuleDeclarations(d.Finance, (d.Budget,)),
    )


def _counts(database: Path) -> dict[str, int]:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA query_only = ON")
        orders = int(connection.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0])
        budgets = int(connection.execute("SELECT COUNT(*) FROM budgets").fetchone()[0])
    return {d.ORDER: orders, d.BUDGET: budgets}


def _host(fixture: object, rollback_name: str, scratch_name: str) -> MigrationHost:
    root = fixture.root  # type: ignore[attr-defined]
    return MigrationHost(
        database=fixture.business,  # type: ignore[attr-defined]
        rollback_point=root / rollback_name,
        scratch_root=root / scratch_name,
        validation=_validation(),  # type: ignore[arg-type]
        provider=Provider("s38-t06-upgrade", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),
        backend=StorageProfile.SQLITE,
        adopt_unmarked_source=True,
        expected_counts=_counts(fixture.business),  # type: ignore[attr-defined]
    )


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _codes(diagnostics: object) -> tuple[str, ...]:
    return tuple(sorted({str(item.code) for item in diagnostics}))  # type: ignore[attr-defined]


def _fail_remaining(reporter: Reporter, reason: str, vectors: tuple[str, ...]) -> None:
    for vector in vectors:
        rec(reporter, vector, False, reason)


def _run_upgrade(reporter: Reporter, run_root: Path, passwords: dict[str, str]) -> None:
    fixture = fresh_fixture(reporter, run_root, "upgrade-main", passwords, amount=120_000)
    request_key = "tenant-a:app-inbox:approve:PO-1:t06-upgrade"

    execution_id = ""
    bundle1 = make_requester_host(
        fixture, "app", passwords, suffix="-t06a1", resources=both_resources()
    )
    try:
        order = handle_for(query_orders(bundle1), "PO-1")
        budget = handle_for(query_budgets(bundle1), "B-1")
        reply = call(bundle1, INVOKE_TOOL_NAME, invoke_args(order, budget, request_key))
        ibody = body(reply) or {}
        execution_id = str(ibody.get("execution_id", ""))
        state = obs(fixture)
        rec(
            reporter,
            "upgrade-setup-pending-pin",
            getattr(reply, "is_error", True) is False
            and ibody.get("status") == "AWAITING_APPROVAL"
            and bool(execution_id)
            and _pending_ok(state, 120_000),
            f"status={ibody.get('status')} pin={_pin_of(state)} "
            f"execution_present={bool(execution_id)}",
        )
    finally:
        bundle1.close()
    if not execution_id:
        _fail_remaining(reporter, "no execution_id from setup invoke", UPGRADE_VECTORS[1:])
        return

    # The migration facade audits the live DDL it is handed: NOT NULL
    # key/version/tenant/scope columns and a unique tenant/key
    # constraint. The accepted fixture schema declares plain
    # ``id TEXT PRIMARY KEY`` instead, so the host (DDL owner) first
    # rebuilds the two business tables with identical columns and
    # rows under the auditable constraint shape, in one transaction,
    # while the pending execution and its pin stay untouched.
    before_normalized = obs(fixture)
    normalize_error = ""
    try:
        with closing(sqlite3.connect(fixture.business)) as connection:  # type: ignore[attr-defined]
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "CREATE TABLE purchase_orders_new (id TEXT NOT NULL, tenant TEXT NOT NULL,"
                " scope TEXT NOT NULL, status TEXT NOT NULL, amount INTEGER NOT NULL,"
                " created_at INTEGER NOT NULL, version INTEGER NOT NULL,"
                " PRIMARY KEY (tenant, id))"
            )
            connection.execute("INSERT INTO purchase_orders_new SELECT * FROM purchase_orders")
            connection.execute("DROP TABLE purchase_orders")
            connection.execute("ALTER TABLE purchase_orders_new RENAME TO purchase_orders")
            connection.execute(
                "CREATE TABLE budgets_new (id TEXT NOT NULL, tenant TEXT NOT NULL,"
                " scope TEXT NOT NULL, ceiling INTEGER NOT NULL, reserved INTEGER NOT NULL,"
                " version INTEGER NOT NULL, PRIMARY KEY (tenant, id))"
            )
            connection.execute("INSERT INTO budgets_new SELECT * FROM budgets")
            connection.execute("DROP TABLE budgets")
            connection.execute("ALTER TABLE budgets_new RENAME TO budgets")
            connection.commit()
    except Exception as exc:  # report type only
        normalize_error = type(exc).__name__
    with closing(sqlite3.connect(fixture.business)) as connection:  # type: ignore[attr-defined]
        connection.execute("PRAGMA query_only = ON")
        pk_columns = [
            str(row[1])
            for row in sorted(
                (r for r in connection.execute("PRAGMA table_info(purchase_orders)") if r[5]),
                key=lambda r: r[5],
            )
        ]
    normalized_ok = (
        not normalize_error
        and pk_columns == ["tenant", "id"]
        and obs(fixture) == before_normalized
        and _pending_ok(obs(fixture), 120_000)
    )
    rec(
        reporter,
        "upgrade-host-ddl-normalized",
        normalized_ok,
        f"pk_columns={','.join(pk_columns) or '-'} "
        f"observer_unchanged={obs(fixture) == before_normalized} "
        f"pin={_pin_of(obs(fixture))}" + (f" error={normalize_error}" if normalize_error else ""),
    )
    if not normalized_ok:
        _fail_remaining(reporter, "host DDL normalization failed", UPGRADE_VECTORS[2:])
        return

    before_migration = obs(fixture)
    plan = SchemaMigration(
        "procurement.additive-memo",
        "data-v1",
        "data-v2",
        BEFORE_BINDINGS,
        AFTER_BINDINGS,
        (AddColumn(d.ORDER, "memo", "TEXT", None),),
    )
    host = _host(fixture, "upgrade-rollback.sqlite3", "upgrade-scratch")
    preflight = preflight_migration(plan, host)
    rec(
        reporter,
        "upgrade-additive-preflight",
        preflight.ok,
        f"ok={preflight.ok} codes={','.join(_codes(preflight.diagnostics)) or '-'} "
        f"observer_unchanged={obs(fixture) == before_migration}",
    )
    backup_digest = ""
    applied = False
    if preflight.ok:
        try:
            report = apply_migration(plan, host, preflight)
            applied = True
            backup_digest = _digest(host.rollback_point)
            detail = (
                f"steps={len(report.steps)} backup_created={host.rollback_point.is_file()} "
                f"counts_equal={report.source.counts == report.applied.counts}"
            )
        except Exception as exc:  # report type only; never leak values or paths
            detail = f"error={type(exc).__name__}"
        rec(reporter, "upgrade-additive-apply", applied, detail)
    else:
        rec(reporter, "upgrade-additive-apply", False, "preflight not ok; apply not attempted")
    if not applied:
        _fail_remaining(reporter, "additive migration not applied", UPGRADE_VECTORS[4:])
        return

    with closing(sqlite3.connect(fixture.business)) as connection:  # type: ignore[attr-defined]
        connection.execute("PRAGMA query_only = ON")
        columns = [str(row[1]) for row in connection.execute("PRAGMA table_info(purchase_orders)")]
        memo_nulls = int(
            connection.execute(
                "SELECT COUNT(*) FROM purchase_orders WHERE memo IS NULL"
            ).fetchone()[0]
        )
        total = int(connection.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0])
    after_apply = obs(fixture)
    rec(
        reporter,
        "upgrade-additive-preserves-rows",
        after_apply == before_migration
        and "memo" in columns
        and memo_nulls == total
        and _pin_of(after_apply) == PIN,
        f"observer_unchanged={after_apply == before_migration} memo_present={'memo' in columns} "
        f"memo_nulls={memo_nulls}/{total} pin={_pin_of(after_apply)}",
    )

    gate_new = require_binding_version(host, AFTER_BINDINGS, "data-v2")
    rec(
        reporter,
        "upgrade-gate-accepts-upgraded-schema",
        gate_new.ok,
        f"ok={gate_new.ok} codes={','.join(_codes(gate_new.diagnostics)) or '-'}",
    )
    gate_old = require_binding_version(host, BEFORE_BINDINGS, "data-v1")
    rec(
        reporter,
        "upgrade-gate-rejects-old-mapping",
        not gate_old.ok,
        f"ok={gate_old.ok} codes={','.join(_codes(gate_old.diagnostics)) or '-'}",
    )

    decided_ok = False
    bundle2 = make_requester_host(
        fixture, "app", passwords, suffix="-t06a2", resources=both_resources()
    )
    try:
        order2 = handle_for(query_orders(bundle2), "PO-1")
        budget2 = handle_for(query_budgets(bundle2), "B-1")
        before_replay = obs(fixture)
        replay = call(bundle2, INVOKE_TOOL_NAME, invoke_args(order2, budget2, request_key))
        rbody = body(replay) or {}
        state2 = obs(fixture)
        rec(
            reporter,
            "upgrade-pending-replay-after-upgrade",
            getattr(replay, "is_error", True) is False
            and rbody.get("status") == "AWAITING_APPROVAL"
            and rbody.get("execution_id") == execution_id
            and _pending_ok(state2, 120_000)
            and state2 == before_replay,
            f"replay={rbody.get('status')} same_execution="
            f"{rbody.get('execution_id') == execution_id} pin={_pin_of(state2)} "
            f"observer_unchanged={state2 == before_replay}",
        )
        decided, _dbody = decide_approve(fixture, passwords, bundle2.resume_provider, execution_id)
        decided_ok = getattr(decided, "is_error", True) is False
    finally:
        bundle2.close()

    bundle3 = make_requester_host(
        fixture, "app", passwords, suffix="-t06a3", resources=both_resources()
    )
    try:
        resumed = call(bundle3, RESUME_TOOL_NAME, {"execution_id": execution_id})
        rsbody = body(resumed) or {}
        state3 = obs(fixture)
        rec(
            reporter,
            "upgrade-pending-resume-committed-after-upgrade",
            decided_ok
            and getattr(resumed, "is_error", True) is False
            and rsbody.get("status") == "COMMITTED"
            and rsbody.get("execution_id") == execution_id
            and _committed_ok(state3, 120_000)
            and len(state3.decisions) == 1,  # type: ignore[attr-defined]
            f"resume={rsbody.get('status')} pin={_pin_of(state3)} "
            f"decisions={len(state3.decisions)}",  # type: ignore[attr-defined]
        )
        before_record = obs(fixture)
        recorded, _rreply = record(bundle3, request_key)
        state4 = obs(fixture)
        rec(
            reporter,
            "upgrade-committed-replay-after-upgrade",
            recorded.get("status") == "COMMITTED"
            and recorded.get("execution_id") == execution_id
            and recorded.get("action") == ACTION
            and recorded.get("replayed") is True
            and _pin_of(state4) == PIN
            and state4 == before_record,
            f"record={recorded.get('status')} same_execution="
            f"{recorded.get('execution_id') == execution_id} pin={_pin_of(state4)} "
            f"observer_unchanged={state4 == before_record}",
        )
    finally:
        bundle3.close()

    breaking = (
        (
            "upgrade-breaking-definition-version-denied",
            SchemaMigration(
                "procurement.breaking-definition-version",
                "data-v2",
                "data-v3",
                AFTER_BINDINGS,
                (replace(ORDER_AFTER, version="2.0.0"), BUDGET_BINDING),
            ),
            "definition_version_changed",
        ),
        (
            "upgrade-breaking-codec-denied",
            SchemaMigration(
                "procurement.breaking-codec",
                "data-v2",
                "data-v3",
                AFTER_BINDINGS,
                (replace(ORDER_AFTER, currency="USD"), BUDGET_BINDING),
            ),
            "codec_changed",
        ),
    )
    for index, (vector, bad_plan, expected_code) in enumerate(breaking, start=1):
        bad_host = _host(
            fixture,
            f"upgrade-breaking-{index}-rollback.sqlite3",
            f"upgrade-breaking-{index}-scratch",
        )
        before_bad = obs(fixture)
        bad_preflight = preflight_migration(bad_plan, bad_host)
        codes = _codes(bad_preflight.diagnostics)
        state_bad = obs(fixture)
        rec(
            reporter,
            vector,
            not bad_preflight.ok
            and expected_code in codes
            and state_bad == before_bad
            and _committed_ok(state_bad, 120_000)
            and not bad_host.rollback_point.exists(),
            f"codes={','.join(codes) or '-'} observer_unchanged={state_bad == before_bad} "
            f"backup_created={bad_host.rollback_point.exists()} pin={_pin_of(state_bad)}",
        )

    with closing(sqlite3.connect(host.rollback_point)) as connection:
        connection.execute("PRAGMA query_only = ON")
        backup_rows = connection.execute("SELECT status FROM request_ledger").fetchall()
    backup_status = str(backup_rows[0][0]) if len(backup_rows) == 1 else "unexpected"
    live = obs(fixture)
    gate_default = require_binding_version(host, AFTER_BINDINGS, "data-v2")
    rec(
        reporter,
        "upgrade-default-rollback-no-restore",
        gate_default.ok
        and _committed_ok(live, 120_000)
        and backup_status == "AWAITING_APPROVAL"
        and backup_digest
        and _digest(host.rollback_point) == backup_digest,
        f"default_schema=data-v2 gate_ok={gate_default.ok} restored=False "
        f"backup_ledger={backup_status} live_ledger=COMMITTED pin={_pin_of(live)}",
    )


def run_upgrade_vectors(reporter: Reporter, *, run_root: Path, passwords: dict[str, str]) -> None:
    _run_upgrade(reporter, run_root, passwords)
