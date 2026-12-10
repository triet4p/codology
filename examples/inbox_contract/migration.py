"""Forward-only schema migration and readiness assessment for queue files.

One versioned plan per domain and layout adds the single nullable concrete
column the extended bundle declares on its anchor member. The plan is purely
physical: definition versions stay at the baseline ones, while a separate
mapping revision marker moves from ``inbox-mapping-v1`` to
``inbox-mapping-v2``. There is no down-migration.

``assess`` is the readiness gate. It observes the source database
independently, preflights the migration on the staged copy, re-checks the
staged file (foreign keys, integrity, exact snapshot) before any write,
applies the migration exactly once, then verifies the result with the
observer and by preflighting both the baseline and the extended-additive
bindings on the expanded schema. Any refusal leaves the default on the
baseline contract and dispatches nothing; this module never flips a default.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast

from codology import validate_modules
from codology.actions.binding import Provider
from codology.adapters.sqlite.migration_support import (
    AddColumn,
    MigrationDiagnostic,
    MigrationHost,
    MigrationRejected,
    SchemaMigration,
    ddl_digest,
    write_marker,
)
from codology.adapters.sqlite.preflight import HostPreflight, PreflightReport, preflight_binding
from codology.adapters.sqlite.schema_migration import (
    apply_migration,
    preflight_migration,
    require_binding_version,
)
from codology.adapters.value_codec import StorageProfile
from codology.model.validation import AuthorValidation, ValidationDiagnostic
from codology.read.mapping import ResourceBinding
from examples.domain_read.manifest import load_manifest
from examples.inbox_contract import baseline, extended
from examples.inbox_contract import contract as descriptor
from examples.inbox_contract.observer import (
    Observation,
    connect_readonly,
    expected_canonical,
    observe,
)

FROM_VERSION = "inbox-mapping-v1"
TO_VERSION = "inbox-mapping-v2"
_PROVIDER = Provider("queue-db", "sqlite", frozenset())
_ANCHOR = {
    "procurement_finance": descriptor.PO_ID,
    "library": descriptor.BR_ID,
}
_BASELINE_KEYS = {
    descriptor.PO_ID: baseline.PO,
    descriptor.EX_ID: baseline.EX,
    descriptor.BR_ID: baseline.BR,
    descriptor.ILL_ID: baseline.ILL,
}
_ADDITIVE_KEYS = {
    descriptor.PO_ID: extended.PO,
    descriptor.BR_ID: extended.BR,
}
_BREAKING_KEYS = {
    **_ADDITIVE_KEYS,
    descriptor.EX_ID: baseline.EX,
    descriptor.ILL_ID: baseline.ILL,
    descriptor.SI_ID: extended.SUPPLIER_INVOICE,
    descriptor.BAR_ID: extended.BOOK_ACQUISITION,
}


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _text(binding: Mapping[str, object], name: str) -> str:
    return cast(str, binding[name])


def anchor_identity(domain: str) -> str:
    """The member that carries the new nullable column in one domain."""
    try:
        return _ANCHOR[domain]
    except KeyError:
        raise ValueError(f"unknown domain: {domain}") from None


def note_column(domain: str, layout: str) -> str:
    """The physical column the forward migration adds for one domain/layout."""
    binding = descriptor.BINDINGS["extended"][domain][layout][anchor_identity(domain)]
    extra = cast(dict[str, str], binding["extra"])
    if len(extra) != 1:
        raise ValueError("the anchor member must declare exactly one added column.")
    return next(iter(extra.values()))


def _member(
    identity: str,
    binding: Mapping[str, object],
    version: str,
    *,
    include_extra: bool,
) -> ResourceBinding:
    columns = [_text(binding, "status"), _text(binding, "submitted_at")]
    if include_extra:
        extra = cast(dict[str, str], binding["extra"])
        columns.extend(extra[name] for name in sorted(extra))
    return ResourceBinding(
        identity,
        version,
        _text(binding, "table"),
        tuple(columns),
        key_column=_text(binding, "key"),
        version_column=_text(binding, "revision"),
        tenant_column=_text(binding, "tenant"),
        scope_column=_text(binding, "scope"),
    )


def baseline_bindings(domain: str, layout: str) -> tuple[ResourceBinding, ...]:
    """Exact baseline bindings: baseline versions, no added column."""
    raw = descriptor.BINDINGS["baseline"][domain][layout]
    return tuple(
        _member(identity, raw[identity], _BASELINE_KEYS[identity].version, include_extra=False)
        for identity in sorted(raw)
    )


def expanded_bindings(domain: str, layout: str) -> tuple[ResourceBinding, ...]:
    """Baseline versions on the expanded schema (the migration destination)."""
    raw = descriptor.BINDINGS["extended"][domain][layout]
    anchor = anchor_identity(domain)
    return tuple(
        _member(
            identity,
            raw[identity],
            _BASELINE_KEYS[identity].version,
            include_extra=identity == anchor,
        )
        for identity in sorted(raw)
        if identity in _BASELINE_KEYS
    )


def additive_bindings(domain: str, layout: str) -> tuple[ResourceBinding, ...]:
    """Extended-additive bindings: anchor at its new version, others retained.

    Only the two baseline members are bound; the breaking member's table is
    not created by this migration, so the breaking contract is not bound here.
    """
    raw = descriptor.BINDINGS["extended"][domain][layout]
    anchor = anchor_identity(domain)
    return tuple(
        _member(
            identity,
            raw[identity],
            _ADDITIVE_KEYS[identity].version
            if identity in _ADDITIVE_KEYS
            else _BASELINE_KEYS[identity].version,
            include_extra=identity == anchor,
        )
        for identity in sorted(raw)
        if identity in _BASELINE_KEYS
    )


def breaking_bindings(domain: str, layout: str) -> tuple[ResourceBinding, ...]:
    """Extended breaking bindings, including the new member's own table."""
    raw = descriptor.BINDINGS["extended"][domain][layout]
    anchor = anchor_identity(domain)
    return tuple(
        _member(
            identity,
            raw[identity],
            _BREAKING_KEYS[identity].version,
            include_extra=identity == anchor,
        )
        for identity in sorted(raw)
    )


def migration_plan(domain: str, layout: str) -> SchemaMigration:
    """The one forward, additive-only plan for a domain/layout cell."""
    return SchemaMigration(
        name=f"queue.{domain}.additive-note",
        from_version=FROM_VERSION,
        to_version=TO_VERSION,
        before=baseline_bindings(domain, layout),
        after=expanded_bindings(domain, layout),
        additions=(AddColumn(anchor_identity(domain), note_column(domain, layout), "TEXT"),),
    )


_VALIDATIONS: dict[tuple[str, str], AuthorValidation] = {}


def validation_for(domain: str, contract_name: str) -> AuthorValidation:
    """Static validation of one exact load set, cached per domain/contract."""
    key = (domain, contract_name)
    cached = _VALIDATIONS.get(key)
    if cached is not None:
        return cached
    if contract_name == "baseline":
        groups = baseline.groups(domain)
    elif contract_name == "additive":
        groups = extended.contracts(domain)["additive"]
    elif contract_name == "breaking":
        groups = extended.contracts(domain)["breaking"]
    else:
        raise ValueError(f"unknown contract: {contract_name}")
    validation = validate_modules(*groups)
    _VALIDATIONS[key] = validation
    return validation


def migration_host(
    domain: str,
    database: Path,
    rollback_point: Path,
    scratch_root: Path,
    *,
    contract_name: str = "baseline",
) -> MigrationHost:
    """Host inputs for one staged file: no adoption of unmarked sources."""
    spec = load_manifest().domain(domain)
    counts = Counter(row.member for row in spec.rows)
    return MigrationHost(
        database=database,
        rollback_point=rollback_point,
        scratch_root=scratch_root,
        validation=validation_for(domain, contract_name),
        provider=_PROVIDER,
        backend=StorageProfile.SQLITE,
        adopt_unmarked_source=False,
        expected_counts=dict(counts),
    )


def build_baseline_database(path: Path, domain: str, layout: str) -> Path:
    """Create a baseline queue database exactly as the descriptor pins it.

    Member tables carry the baseline columns only. The request ledger, audit
    log and outbox are seeded with one row each; audit and outbox reference
    the anchor member's key inside the domain tenant. The file is sealed
    with the baseline mapping-revision marker before it is handed out.
    """
    spec = load_manifest().domain(domain)
    layout_spec = spec.layouts[layout]
    bindings = descriptor.BINDINGS["baseline"][domain][layout]
    anchor = anchor_identity(domain)
    anchor_binding = bindings[anchor]
    anchor_table = _text(anchor_binding, "table")
    anchor_tenant = _text(anchor_binding, "tenant")
    anchor_key = _text(anchor_binding, "key")
    statements: list[str] = []
    for identity in sorted(bindings):
        binding = bindings[identity]
        table = _text(binding, "table")
        statements.append(
            f"CREATE TABLE {_quote(table)} ("
            f"{_quote(_text(binding, 'key'))} TEXT NOT NULL, "
            f"{_quote(_text(binding, 'revision'))} INTEGER NOT NULL, "
            f"{_quote(_text(binding, 'tenant'))} TEXT NOT NULL, "
            f"{_quote(_text(binding, 'scope'))} TEXT NOT NULL, "
            f"{_quote(_text(binding, 'status'))} TEXT NOT NULL, "
            f"{_quote(_text(binding, 'submitted_at'))} TEXT NOT NULL, "
            f"PRIMARY KEY ({_quote(_text(binding, 'tenant'))}, "
            f"{_quote(_text(binding, 'key'))}))"
        )
    statements.append(
        "CREATE TABLE request_ledger ("
        "tenant TEXT NOT NULL, principal TEXT NOT NULL, action TEXT NOT NULL, "
        "request_key TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL, "
        "PRIMARY KEY (tenant, principal, action, request_key))"
    )
    statements.append(
        "CREATE TABLE audit_log ("
        "event_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, revision INTEGER NOT NULL, "
        "event TEXT NOT NULL, member_key TEXT NOT NULL, "
        f"FOREIGN KEY (tenant, member_key) REFERENCES {_quote(anchor_table)} "
        f"({_quote(anchor_tenant)}, {_quote(anchor_key)}))"
    )
    statements.append(
        "CREATE TABLE outbox ("
        "message_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, status TEXT NOT NULL, "
        "payload TEXT NOT NULL, member_key TEXT NOT NULL, "
        f"FOREIGN KEY (tenant, member_key) REFERENCES {_quote(anchor_table)} "
        f"({_quote(anchor_tenant)}, {_quote(anchor_key)}))"
    )
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    anchor_seed = next(row.key for row in spec.rows if row.member == anchor and row.tenant is None)
    with closing(sqlite3.connect(target)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript("".join(f"{statement};" for statement in statements))
        for row in spec.rows:
            table_spec = layout_spec.tables[row.member]
            connection.execute(
                f"INSERT INTO {_quote(table_spec.table)} ("
                f"{_quote(table_spec.key)}, {_quote(table_spec.revision)}, "
                f"{_quote(table_spec.tenant)}, {_quote(table_spec.scope)}, "
                f"{_quote(table_spec.status)}, {_quote(table_spec.submitted_at)}) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    row.key,
                    row.revision,
                    row.tenant or spec.tenant,
                    row.scope or spec.scope,
                    row.status,
                    row.submitted_at,
                ),
            )
        connection.execute(
            "INSERT INTO request_ledger VALUES (?, ?, ?, ?, ?, ?)",
            (spec.tenant, "operator", "queue.review", f"{domain}-seed-1", "COMMITTED", "seed"),
        )
        connection.execute(
            "INSERT INTO audit_log VALUES (?, ?, ?, ?, ?)",
            (f"AUD-{domain}-1", spec.tenant, 1, "seed-recorded", anchor_seed),
        )
        connection.execute(
            "INSERT INTO outbox VALUES (?, ?, ?, ?, ?)",
            (f"OUT-{domain}-1", spec.tenant, "PENDING", "seed-event", anchor_seed),
        )
        connection.commit()
        write_marker(connection, FROM_VERSION, ddl_digest(connection))
        connection.commit()
    return target


def stage_copy(source: Path, staged: Path) -> Path:
    """Take one consistent staged copy through the SQLite backup API."""
    target = Path(staged)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    with (
        closing(connect_readonly(Path(source))) as source_connection,
        closing(sqlite3.connect(target)) as staged_connection,
    ):
        source_connection.backup(staged_connection)
    return target


def _codes(
    diagnostics: Sequence[MigrationDiagnostic | ValidationDiagnostic],
) -> list[str]:
    return [f"{item.phase.value}:{item.code}" for item in diagnostics]


def _binding_summary(report: PreflightReport) -> dict[str, object]:
    return {"ok": report.ok, "codes": _codes(report.diagnostics)}


def _same_baseline(before: Observation, after: Observation) -> list[str]:
    """Names of the sections that drifted between two pre-migration snapshots."""
    drifted: list[str] = []
    if before.canonical != after.canonical:
        drifted.append("canonical_rows")
    if before.adjunct_rows != after.adjunct_rows:
        drifted.append("ledger_audit_outbox")
    if before.columns != after.columns:
        drifted.append("schema_columns")
    if before.marker != after.marker:
        drifted.append("mapping_marker")
    if before.tables != after.tables:
        drifted.append("tables")
    return drifted


def _post_migration_problems(
    domain: str, layout: str, before: Observation, after: Observation
) -> list[str]:
    problems: list[str] = []
    if after.canonical != before.canonical:
        problems.append("canonical_rows_changed")
    if after.adjunct_rows != before.adjunct_rows:
        problems.append("ledger_audit_outbox_changed")
    if after.marker is None or after.marker[0] != TO_VERSION:
        problems.append("mapping_marker_version")
    elif after.marker[1] != after.ddl_digest:
        problems.append("mapping_marker_digest")
    anchor_table = _text(
        descriptor.BINDINGS["baseline"][domain][layout][anchor_identity(domain)], "table"
    )
    note = note_column(domain, layout)
    anchor_columns = {
        name: (kind, notnull) for name, kind, notnull in after.columns.get(anchor_table, ())
    }
    if note not in anchor_columns:
        problems.append("added_column_missing")
    else:
        kind, notnull = anchor_columns[note]
        if kind.upper() != "TEXT" or notnull != 0:
            problems.append("added_column_shape")
        index = [name for name, _, _ in after.columns[anchor_table]].index(note)
        if any(row[index] is not None for row in after.rows.get(anchor_table, ())):
            problems.append("added_column_not_null")
    for table in before.tables:
        if table == anchor_table or table == "codology_schema_version":
            continue
        if after.columns.get(table) != before.columns.get(table):
            problems.append(f"columns_changed:{table}")
    if after.foreign_key_check:
        problems.append("foreign_key_check")
    if after.integrity_check != "ok":
        problems.append("integrity_check")
    return problems


def assess(
    domain: str,
    layout: str,
    *,
    source: Path,
    staged: Path,
    rollback_point: Path,
    scratch_root: Path,
) -> dict[str, object]:
    """Run the gated readiness assessment on one prepared staged copy.

    The report is JSON-shaped. ``ready`` is true only when the migration
    preflight, the independent pre-write checks, the post-migration
    observation and both binding preflights pass. The default named in the
    report always stays on the baseline contract in this lane: readiness is
    evidenced here, flipping a default is a separate, later step.
    """
    plan = migration_plan(domain, layout)
    host = migration_host(domain, staged, rollback_point, scratch_root)
    report: dict[str, object] = {
        "domain": domain,
        "layout": layout,
        "ready": False,
        "reasons": [],
        "default": "baseline",
        "default_after": "baseline",
        "cutover": False,
        "handler_calls": 0,
        "dispatched": False,
        "mapping_revision": {"from": FROM_VERSION, "to": TO_VERSION},
        "migration_name": plan.name,
        "source_digest": None,
        "staged_before_digest": None,
        "staged_after_digest": None,
        "rollback_digest": None,
        "marker_before": None,
        "marker_after": None,
        "foreign_key_violations_before": None,
        "foreign_key_violations_after": None,
        "added_column": note_column(domain, layout),
        "added_column_all_null": None,
    }

    def refuse(reasons: list[str]) -> dict[str, object]:
        report["ready"] = False
        report["reasons"] = reasons
        return report

    source_observation = observe(Path(source), domain, layout)
    report["source_digest"] = source_observation.digest
    report["marker_before"] = list(source_observation.marker or ())
    if source_observation.canonical != expected_canonical(domain):
        return refuse(["verify:seed_mismatch"])
    if source_observation.foreign_key_check or source_observation.integrity_check != "ok":
        return refuse(["verify:source_state_broken"])

    try:
        preflight = preflight_migration(plan, host)
        preflight_codes = _codes(preflight.diagnostics)
    except sqlite3.Error:
        return refuse(["preflight:mapping_drift"])
    if not preflight.ok:
        return refuse(preflight_codes or ["preflight:refused"])
    report["reasons"] = []

    try:
        staged_before = observe(Path(staged), domain, layout)
    except sqlite3.Error:
        return refuse(["verify:observer_drift"])
    report["staged_before_digest"] = staged_before.digest
    report["foreign_key_violations_before"] = len(staged_before.foreign_key_check)
    if staged_before.integrity_check != "ok":
        return refuse(["verify:integrity_failed"])
    if staged_before.foreign_key_check:
        return refuse(["verify:foreign_key_broken"])
    drifted = _same_baseline(source_observation, staged_before)
    if drifted:
        report["drifted_sections"] = drifted
        return refuse(["verify:observer_drift"])

    try:
        applied = apply_migration(plan, host, preflight)
    except MigrationRejected as error:
        return refuse(_codes(error.diagnostics) or ["apply:refused"])
    report["migration_steps"] = list(applied.steps)
    report["source_ddl_digest"] = applied.source_ddl_digest
    report["applied_ddl_digest"] = applied.applied_ddl_digest

    staged_after = observe(Path(staged), domain, layout)
    report["staged_after_digest"] = staged_after.digest
    report["marker_after"] = list(staged_after.marker or ())
    report["foreign_key_violations_after"] = len(staged_after.foreign_key_check)
    anchor_table = _text(
        descriptor.BINDINGS["baseline"][domain][layout][anchor_identity(domain)], "table"
    )
    note = note_column(domain, layout)
    anchor_names = [name for name, _, _ in staged_after.columns.get(anchor_table, ())]
    if note in anchor_names:
        note_index = anchor_names.index(note)
        report["added_column_all_null"] = all(
            row[note_index] is None for row in staged_after.rows.get(anchor_table, ())
        )
    problems = _post_migration_problems(domain, layout, source_observation, staged_after)
    if problems:
        report["post_migration_problems"] = problems
        return refuse(["verify:post_migration_observer_mismatch"])

    if observe(Path(source), domain, layout).digest != source_observation.digest:
        return refuse(["verify:source_changed"])
    rollback_observation = observe(applied.rollback_point, domain, layout)
    report["rollback_digest"] = rollback_observation.digest
    if _same_baseline(source_observation, rollback_observation):
        return refuse(["verify:rollback_mismatch"])

    baseline_report = require_binding_version(host, baseline_bindings(domain, layout), TO_VERSION)
    additive_host = replace(
        host,
        database=Path(staged),
        validation=validation_for(domain, "additive"),
    )
    additive_report = require_binding_version(
        additive_host, additive_bindings(domain, layout), TO_VERSION
    )
    stale_report = require_binding_version(host, baseline_bindings(domain, layout), FROM_VERSION)
    breaking_report = preflight_binding(
        validation_for(domain, "breaking"),
        HostPreflight(
            StorageProfile.SQLITE,
            Path(staged),
            breaking_bindings(domain, layout),
            _PROVIDER,
        ),
    )
    report["bindings"] = {
        "baseline_at_new_revision": _binding_summary(baseline_report),
        "extended_additive_at_new_revision": _binding_summary(additive_report),
        "baseline_at_old_revision": _binding_summary(stale_report),
        "extended_breaking": _binding_summary(breaking_report),
    }
    if not baseline_report.ok or not additive_report.ok:
        return refuse(["preflight:binding_refused"])
    report["ready"] = True
    report["reasons"] = []
    return report


__all__ = [
    "FROM_VERSION",
    "TO_VERSION",
    "additive_bindings",
    "anchor_identity",
    "assess",
    "baseline_bindings",
    "breaking_bindings",
    "build_baseline_database",
    "expanded_bindings",
    "migration_host",
    "migration_plan",
    "note_column",
    "stage_copy",
    "validation_for",
]
