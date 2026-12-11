from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import cast
from uuid import uuid4

import pytest

from codology import DefinitionKey, OrderBy, ReadGrant, query, validate_modules
from codology.adapters.sqlite.migration_support import ddl_digest, open_readonly
from codology.adapters.sqlite.preflight import HostPreflight, preflight_binding
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.schema_migration import (
    AddColumn,
    MigrationHost,
    MigrationRejected,
    SchemaMigration,
    apply_migration,
    preflight_migration,
    require_binding_version,
)
from codology.adapters.value_codec import StorageProfile
from codology.artifacts.channel import ArtifactRef
from codology.artifacts.revision_resolution import (
    Compatibility,
    LogicComponent,
    MovingVersion,
    RevisionCatalog,
    RevisionRecord,
    UnknownRevision,
)
from codology.declarations import Module
from codology.host.exact_binding import PinAuthority, graph_fingerprint, select_pin
from codology.model.loading import ModuleDeclarations
from codology.model.validation import AuthorValidation
from codology.read.mapping import ResourceBinding
from examples.atomic_approval import consumer, wiring
from examples.evolution_binding import lab
from examples.evolution_candidate import b1 as candidate_b1
from examples.evolution_candidate import b2 as candidate_b2
from examples.procurement_finance import runtime


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest) -> Iterator[Path]:
    root = Path(".tmp") / "additive-sqlite-migration" / f"{request.node.name}-{uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


class ProcurementB2(Module):
    identity = runtime.Procurement.identity
    version = candidate_b2.VERSION
    exports = (candidate_b2.PurchaseOrder,)


@dataclass(frozen=True, slots=True)
class Candidate:
    module: ModuleType
    validation: AuthorValidation
    bindings: tuple[ResourceBinding, ...]
    compatibility_bindings: tuple[ResourceBinding, ...]
    record: RevisionRecord


def b2_validation() -> AuthorValidation:
    return validate_modules(
        ModuleDeclarations(ProcurementB2, (candidate_b2.PurchaseOrder,)),
        ModuleDeclarations(
            runtime.Finance,
            (runtime.Budget, runtime.BudgetLimit, runtime.ReserveBudget, runtime.SetBudgetLimit),
        ),
    )


def before_bindings() -> tuple[ResourceBinding, ...]:
    return lab.resources()


def _expanded_b1() -> tuple[ResourceBinding, ...]:
    before = before_bindings()
    order = replace(before[0], columns=(*before[0].columns, "source_reference"))
    return (order, *before[1:])


def b2_bindings() -> tuple[ResourceBinding, ...]:
    expanded = _expanded_b1()
    return (replace(expanded[0], version=candidate_b2.PurchaseOrder.version), *expanded[1:])


def migration_plan() -> SchemaMigration:
    return SchemaMigration(
        name="procurement.additive-source-reference",
        from_version="data-v1",
        to_version="data-v2",
        before=before_bindings(),
        after=_expanded_b1(),
        additions=(AddColumn(lab.ORDER_KEY.identity, "source_reference", "TEXT"),),
    )


def _candidate(
    module: ModuleType,
    validation: AuthorValidation,
    bindings: Sequence[ResourceBinding],
    compatibility_bindings: Sequence[ResourceBinding],
    schema_digest: str,
) -> Candidate:
    module_digest = (
        "sha256:" + hashlib.sha256(Path(cast(str, module.__file__)).read_bytes()).hexdigest()
    )
    mapping = tuple(
        (
            item.identity,
            item.version,
            item.table,
            item.columns,
            item.key_column,
            item.version_column,
            item.tenant_column,
            item.scope_column,
        )
        for item in bindings
    )
    mapping_digest = (
        "sha256:"
        + hashlib.sha256(json.dumps(mapping, separators=(",", ":")).encode("utf-8")).hexdigest()
    )
    linked = validation.linked
    assert linked is not None
    graph_digest, _ = graph_fingerprint(linked)
    version = str(module.VERSION)
    definition = module.PurchaseOrder
    component = LogicComponent(definition.identity, definition.version, "root", module_digest)
    record = RevisionRecord(
        revision=f"{definition.identity}-{version}",
        wheel=ArtifactRef("wheel", f"evolution-candidate-{version}", version),
        ontology=ArtifactRef("ontology", f"procurement-domain-{version}", version),
        wheel_digest=module_digest,
        ontology_digest=module_digest,
        compatibility=Compatibility(mapping_digest, schema_digest, graph_digest),
        logic=(component,),
    )
    return Candidate(module, validation, tuple(bindings), tuple(compatibility_bindings), record)


def _candidate_for(
    catalog: RevisionCatalog, revision: str, candidates: Sequence[Candidate]
) -> Candidate:
    record = catalog.find(revision)
    assert record is not None
    return next(candidate for candidate in candidates if candidate.record == record)


def _b1_consumer(candidate: Candidate, database: Path) -> list[tuple[str, object]]:
    provider = SQLiteProvider(database, wiring.SESSION, candidate.compatibility_bindings)
    principal = wiring.alice()
    page = consumer.find_orders(provider, principal, wiring.grants_for(principal))
    return [(row.key, row.values["status"]) for row in page.rows]


def add_audit_outbox(path: Path) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE audit_log (
                event_id TEXT PRIMARY KEY, tenant TEXT NOT NULL,
                revision INTEGER NOT NULL, event TEXT NOT NULL,
                purchase_order_id TEXT NOT NULL,
                FOREIGN KEY (tenant, purchase_order_id) REFERENCES purchase_orders (tenant, id)
            );
            CREATE TABLE outbox (
                message_id TEXT PRIMARY KEY, tenant TEXT NOT NULL,
                status TEXT NOT NULL, payload TEXT NOT NULL,
                purchase_order_id TEXT NOT NULL,
                FOREIGN KEY (tenant, purchase_order_id) REFERENCES purchase_orders (tenant, id)
            );
            INSERT INTO audit_log VALUES (
                'AUD-1', 'tenant-a', 4, 'approval-recorded', 'PO-1'
            );
            INSERT INTO outbox VALUES (
                'OUT-1', 'tenant-a', 'PENDING', 'approval-event', 'PO-1'
            );
            """
        )


type _Observed = tuple[
    tuple[tuple[object, ...], ...],
    tuple[tuple[str, tuple[tuple[object, ...], ...]], ...],
    tuple[tuple[object, ...], ...],
    str,
    tuple[tuple[object, ...], ...],
]


def _observe(path: Path) -> _Observed:
    """Observe schema, marker, rows and FK state through a separate read-only connection."""
    with open_readonly(path) as connection:
        schema = tuple(
            connection.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            ).fetchall()
        )
        tables = tuple(
            (name, tuple(connection.execute(f'SELECT * FROM "{name}" ORDER BY 1, 2').fetchall()))
            for name in ("request_ledger", "audit_log", "outbox", "purchase_orders", "budgets")
        )
        marker_table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("codology_schema_version",),
        ).fetchone()
        marker = (
            tuple(
                connection.execute(
                    "SELECT name, schema_version, ddl_digest "
                    "FROM codology_schema_version ORDER BY name"
                ).fetchall()
            )
            if marker_table is not None
            else ()
        )
        foreign_keys = tuple(connection.execute("PRAGMA foreign_key_check").fetchall())
        observed_ddl_digest = ddl_digest(connection)
        return schema, tables, marker, observed_ddl_digest, foreign_keys


def migration_host(root: Path, database: Path) -> MigrationHost:
    return MigrationHost(
        database=database,
        rollback_point=root / "backup.sqlite3",
        scratch_root=root / "scratch",
        validation=lab.validation(),
        provider=lab.deployment_provider(),
        backend=StorageProfile.SQLITE,
        adopt_unmarked_source=True,
        expected_counts={
            lab.ORDER_KEY.identity: 3,
            lab.BUDGET_KEY.identity: 2,
            lab.LIMIT_KEY.identity: 3,
        },
    )


def test_unchanged_consumer_routes_through_b2_default_and_exact_b1_pin(
    tmp_path: Path,
) -> None:
    source = lab.build_database(tmp_path / "source.sqlite3")
    add_audit_outbox(source)
    staging = tmp_path / "staging.sqlite3"
    shutil.copyfile(source, staging)
    before = _observe(staging)
    plan = migration_plan()
    host = migration_host(tmp_path, staging)

    migration = preflight_migration(plan, host)
    assert migration.ok, migration.diagnostics
    assert migration.shadow is not None
    with closing(open_readonly(migration.shadow)) as shadow_connection:
        target_ddl = ddl_digest(shadow_connection)
    b1_candidate = _candidate(
        candidate_b1, lab.validation(), before_bindings(), before_bindings(), target_ddl
    )
    b2_candidate = _candidate(
        candidate_b2, b2_validation(), b2_bindings(), before_bindings(), target_ddl
    )
    candidates = (b1_candidate, b2_candidate)
    initial_catalog = RevisionCatalog(
        tuple(candidate.record for candidate in candidates),
        b1_candidate.record.revision,
    )
    b1_pin = initial_catalog.pin_for(b1_candidate.record.revision)
    b2_pin = initial_catalog.pin_for(b2_candidate.record.revision)
    resolved_b1_before = _candidate_for(initial_catalog, b1_pin.revision, candidates)
    resolved_b2_before = _candidate_for(initial_catalog, b2_pin.revision, candidates)
    assert resolved_b1_before.record != resolved_b2_before.record
    assert initial_catalog.find(b1_pin.revision) == resolved_b1_before.record
    assert initial_catalog.find(b2_pin.revision) == resolved_b2_before.record
    with pytest.raises(UnknownRevision):
        initial_catalog.pin_for("unadmitted-revision")
    with pytest.raises(MovingVersion):
        initial_catalog.pin_for("latest")

    b1_ready = preflight_binding(
        resolved_b1_before.validation,
        HostPreflight(
            StorageProfile.SQLITE,
            migration.shadow,
            resolved_b1_before.bindings,
            host.provider,
        ),
    )
    b2_ready = preflight_binding(
        resolved_b2_before.validation,
        HostPreflight(
            StorageProfile.SQLITE,
            migration.shadow,
            resolved_b2_before.bindings,
            host.provider,
        ),
    )
    assert b1_ready.ok, b1_ready.diagnostics
    assert b2_ready.ok, b2_ready.diagnostics
    assert not host.rollback_point.exists()
    assert _observe(staging) == before

    report = apply_migration(plan, host, migration)
    assert report.from_version == plan.from_version
    assert report.to_version == plan.to_version
    assert report.rollback_point.is_file()
    assert _observe(report.rollback_point) == before
    b1_live = require_binding_version(host, b1_candidate.bindings, plan.to_version)
    b2_host = replace(host, validation=b2_candidate.validation)
    b2_live = require_binding_version(b2_host, b2_candidate.bindings, plan.to_version)
    assert b1_live.ok, b1_live.diagnostics
    assert b2_live.ok, b2_live.diagnostics

    catalog = RevisionCatalog(
        tuple(candidate.record for candidate in candidates),
        b2_candidate.record.revision,
    )
    b2_pin = select_pin(catalog, PinAuthority.NEW_REQUEST)
    exact_b1_pin = select_pin(catalog, PinAuthority.EXPLICIT, revision=b1_candidate.record.revision)
    resolved_b2 = _candidate_for(catalog, b2_pin.revision, candidates)
    resolved_b1 = _candidate_for(catalog, exact_b1_pin.revision, candidates)
    assert resolved_b2.record == b2_candidate.record
    assert resolved_b2.module is candidate_b2
    assert resolved_b1.record == b1_candidate.record
    assert resolved_b1.module is candidate_b1

    after = _observe(staging)
    before_tables = dict(before[1])
    after_tables = dict(after[1])
    assert after_tables["request_ledger"] == before_tables["request_ledger"]
    assert after_tables["audit_log"] == before_tables["audit_log"]
    assert after_tables["outbox"] == before_tables["outbox"]
    assert after_tables["purchase_orders"] == tuple(
        (*row, None) for row in before_tables["purchase_orders"]
    )
    assert after_tables["budgets"] == before_tables["budgets"]
    assert after[2][0][1] == plan.to_version
    assert after[2][0][2] == after[3]
    assert after[4] == ()
    ddl_by_table = {str(row[1]): str(row[3]) for row in after[0] if row[0] == "table"}
    assert "REFERENCES purchase_orders (tenant, id)" in ddl_by_table["audit_log"]
    assert "REFERENCES purchase_orders (tenant, id)" in ddl_by_table["outbox"]
    with open_readonly(staging) as connection:
        columns = {row[1]: row for row in connection.execute("PRAGMA table_info(purchase_orders)")}
        assert columns["source_reference"][3] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert _observe(source) == before

    expected_projection = [(key, "PENDING_APPROVAL") for key in ("PO-1", "PO-2")]
    assert _b1_consumer(resolved_b2, staging) == expected_projection
    assert _b1_consumer(resolved_b1, staging) == expected_projection

    with sqlite3.connect(staging) as connection:
        connection.execute(
            "UPDATE purchase_orders SET source_reference = ? WHERE id = ?",
            ("supplier-note-canary", "PO-1"),
        )
        connection.commit()
    b2_provider = SQLiteProvider(staging, wiring.SESSION, resolved_b2.bindings)
    b2_definition = DefinitionKey(
        resolved_b2.module.PurchaseOrder.identity,
        resolved_b2.module.PurchaseOrder.version,
    )
    principal = wiring.alice()
    b2_grant = ReadGrant(
        principal.identity,
        b2_definition,
        principal.tenant,
        (wiring.SCOPE,),
        wiring.READ_ORDER,
    )
    b2_page = query(
        provider=b2_provider,
        principal=principal,
        grant=b2_grant,
        from_=b2_definition,
        target=resolved_b2.module.PurchaseOrder,
        order=OrderBy("status"),
        limit=10,
    )
    canary_row = next(row for row in b2_page.rows if row.key == "PO-1")
    assert canary_row.values["source_reference"] == "supplier-note-canary"


def test_drift_after_readiness_blocks_cutover_without_touching_staging(tmp_path: Path) -> None:
    source = lab.build_database(tmp_path / "source.sqlite3")
    add_audit_outbox(source)
    staging = tmp_path / "staging.sqlite3"
    shutil.copyfile(source, staging)
    plan = migration_plan()
    host = migration_host(tmp_path, staging)
    ready = preflight_migration(plan, host)
    assert ready.ok, ready.diagnostics
    assert ready.shadow is not None
    clean_shadow = _observe(ready.shadow)
    with sqlite3.connect(staging) as connection:
        connection.execute("UPDATE purchase_orders SET status = 'DRIFT' WHERE id = 'PO-1'")
    drifted = _observe(staging)

    with pytest.raises(MigrationRejected) as error:
        apply_migration(plan, host, ready)
    assert {item.code for item in error.value.diagnostics} == {"backup_unverified"}
    assert _observe(staging) == drifted
    assert host.rollback_point.is_file()
    assert _observe(host.rollback_point) == drifted
    assert clean_shadow != drifted
