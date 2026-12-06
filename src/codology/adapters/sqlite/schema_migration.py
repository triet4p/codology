"""Versioned SQLite schema/data migration with preflight and rollback point.

The host owns DDL, data and restore decisions. This facade audits the live
file, rehearses exact renames, additive columns and declared same-unit scale
moves on a shadow copy, then applies them to the real file in one transaction
with verification inside it. A file-backed rollback point is kept before the
first write; nothing here automatically downgrades a schema, erases history or
rewrites committed work.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from codology.adapters.sqlite.migration_plan import resource_plans
from codology.adapters.sqlite.migration_support import (
    AddColumn,
    DataDigest,
    MarkerState,
    MigrationDiagnostic,
    MigrationHost,
    MigrationPhase,
    MigrationPreflight,
    MigrationRejected,
    MigrationReport,
    SchemaMigration,
    apply_ddl,
    apply_representation,
    audit_rows,
    converted_rows,
    ddl_digest,
    diagnostic,
    digest_rows,
    logical_rows,
    marker_state,
    open_readonly,
    reject,
    skipped_additions,
    write_marker,
)
from codology.adapters.sqlite.preflight import HostPreflight, PreflightReport, preflight_binding
from codology.adapters.sqlite.representation import RepresentationChange
from codology.adapters.value_codec import StorageProfile
from codology.model.validation import (
    AuthorValidation,
    ValidationDiagnostic,
    ValidationPhase,
)
from codology.read.mapping import ResourceBinding

# --- Declaration ---------------------------------------------------------


# --- Live orchestration --------------------------------------------------


def _check_paths(host: MigrationHost) -> tuple[MigrationDiagnostic, ...]:
    issues: list[MigrationDiagnostic] = []
    root = Path(".").resolve()
    if not all(
        path.resolve().is_relative_to(root)
        for path in (host.database, host.rollback_point, host.scratch_root)
    ):
        issues.append(
            diagnostic(
                MigrationPhase.PREFLIGHT,
                "outside_workspace",
                "migration files must stay inside the workspace.",
            )
        )
    if not host.database.is_file():
        issues.append(
            diagnostic(
                MigrationPhase.PREFLIGHT, "database_missing", "the declared SQLite file is absent."
            )
        )
    if host.rollback_point.exists() or host.rollback_point.resolve() == host.database.resolve():
        issues.append(
            diagnostic(
                MigrationPhase.PREFLIGHT,
                "rollback_point_unavailable",
                "the rollback point must be a new, distinct file.",
            )
        )
    if host.backend is not StorageProfile.SQLITE or host.provider.kind != "sqlite":
        issues.append(
            diagnostic(
                MigrationPhase.PREFLIGHT,
                "unsupported_backend",
                "only the SQLite file scope is migrated here.",
            )
        )
    if not host.validation.ok:
        issues.append(
            diagnostic(
                MigrationPhase.PREFLIGHT,
                "static_validation_required",
                "static validation must pass before a migration starts.",
            )
        )
    return tuple(issues)


def _safe_audit(
    connection: sqlite3.Connection, bindings: Sequence[ResourceBinding]
) -> tuple[MigrationDiagnostic, ...]:
    """Turn a broken audited DDL into a refusal instead of a raw driver error."""
    try:
        return audit_rows(connection, bindings)
    except sqlite3.Error:
        return (
            diagnostic(
                MigrationPhase.VERIFY,
                "mapping_drift",
                "the audited DDL could not be read; no migration was applied.",
            ),
        )


def _source_state(
    plan: SchemaMigration, host: MigrationHost
) -> tuple[MarkerState, str, tuple[MigrationDiagnostic, ...]]:
    issues: list[MigrationDiagnostic] = []
    with closing(open_readonly(host.database)) as connection:
        state = marker_state(connection)
        digest = ddl_digest(connection)
    if state.status not in ("absent", "current"):
        issues.append(
            diagnostic(
                MigrationPhase.PREFLIGHT,
                "schema_marker_drift",
                "the schema marker is unreadable or has no entry.",
            )
        )
    elif state.status == "absent" and not host.adopt_unmarked_source:
        issues.append(
            diagnostic(
                MigrationPhase.PREFLIGHT,
                "schema_version_unknown",
                "an unmarked source needs explicit host adoption.",
            )
        )
    elif state.status == "current":
        if state.version != plan.from_version:
            issues.append(
                diagnostic(
                    MigrationPhase.PREFLIGHT,
                    "schema_version_drift",
                    "the live schema version is not the migration source.",
                )
            )
        if state.ddl_digest != digest:
            issues.append(
                diagnostic(
                    MigrationPhase.PREFLIGHT,
                    "schema_drift",
                    "the live DDL differs from the marker's checked digest.",
                )
            )
    return state, digest, tuple(issues)


def _mapping_report(
    validation: AuthorValidation, host: MigrationHost, bindings: Sequence[ResourceBinding]
) -> PreflightReport:
    return preflight_binding(
        validation,
        HostPreflight(host.backend, host.database, bindings, host.provider),
    )


def preflight_migration(plan: SchemaMigration, host: MigrationHost) -> MigrationPreflight:
    """Audit the live file and rehearse the full migration on a shadow copy.

    No live DDL or data is changed. A passing result carries the file-backed
    source digest and the exact digest the live file must have after apply.
    """
    try:
        resources = resource_plans(plan)
    except MigrationRejected as error:
        return MigrationPreflight(diagnostics=error.diagnostics)
    issues = list(_check_paths(host))
    if issues:
        return MigrationPreflight(diagnostics=tuple(issues))

    _, source_ddl, state_issues = _source_state(plan, host)
    issues.extend(state_issues)
    source_report = _mapping_report(host.validation, host, plan.before)
    issues.extend(
        diagnostic(MigrationPhase.PREFLIGHT, item.code, item.message)
        for item in source_report.diagnostics
    )
    with closing(open_readonly(host.database)) as connection:
        issues.extend(_safe_audit(connection, plan.before))
        source_rows = logical_rows(connection, plan.before)
    source = digest_rows(source_rows)
    expected_rows, conversion_issues = converted_rows(source_rows, resources)
    issues.extend(conversion_issues)
    expected = None if conversion_issues else digest_rows(expected_rows)
    if host.expected_counts is not None and dict(source.counts) != host.expected_counts:
        issues.append(
            diagnostic(
                MigrationPhase.PREFLIGHT,
                "record_missing",
                "the live row counts differ from the host's independent baseline.",
            )
        )
    if issues:
        return MigrationPreflight(
            diagnostics=tuple(issues), source=source, source_ddl_digest=source_ddl
        )

    scratch_root = host.scratch_root.resolve()
    scratch_root.mkdir(parents=True, exist_ok=True)
    shadow = scratch_root / f"{plan.name}.shadow.sqlite3"
    if shadow.exists():
        shadow.unlink()
    with (
        closing(open_readonly(host.database)) as source_connection,
        closing(sqlite3.connect(shadow)) as shadow_connection,
    ):
        source_connection.backup(shadow_connection)
    rehearsed: DataDigest | None = None
    try:
        with closing(sqlite3.connect(shadow)) as connection:
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute("BEGIN IMMEDIATE")
            apply_ddl(connection, resources)
            apply_representation(connection, resources)
            write_marker(connection, plan.to_version, ddl_digest(connection))
            issues.extend(_safe_audit(connection, plan.after))
            rehearsed = digest_rows(
                logical_rows(connection, plan.after, skipped_additions(resources))
            )
            if expected is None or rehearsed != expected:
                issues.append(
                    diagnostic(
                        MigrationPhase.VERIFY,
                        "record_changed",
                        "the rehearsal changed a logical row, key, revision or target value.",
                    )
                )
            connection.commit()
    except (sqlite3.Error, MigrationRejected) as error:
        if isinstance(error, MigrationRejected):
            issues.extend(error.diagnostics)
        else:
            issues.append(diagnostic(MigrationPhase.APPLY, "ddl_refused", str(error)))
        return MigrationPreflight(
            diagnostics=tuple(issues), source=source, source_ddl_digest=source_ddl, shadow=shadow
        )
    if issues:
        return MigrationPreflight(
            diagnostics=tuple(issues), source=source, source_ddl_digest=source_ddl, shadow=shadow
        )

    target_report = preflight_binding(
        host.validation,
        HostPreflight(host.backend, shadow, plan.after, host.provider),
    )
    issues.extend(
        diagnostic(MigrationPhase.PREFLIGHT, item.code, item.message)
        for item in target_report.diagnostics
    )
    return MigrationPreflight(
        diagnostics=tuple(issues),
        source=source,
        rehearsed=rehearsed,
        source_ddl_digest=source_ddl,
        shadow=shadow,
    )


def apply_migration(
    plan: SchemaMigration, host: MigrationHost, preflight: MigrationPreflight
) -> MigrationReport:
    """Apply a checked migration to the real SQLite file in one transaction.

    A file-backed backup is taken before the first DDL statement and kept as
    the host-owned rollback point. Verification failure rolls the transaction
    back; after a successful commit no history, ledger or pending record is
    rewritten and no schema is silently downgraded.
    """
    reject(preflight.diagnostics)
    if (
        not preflight.ok
        or preflight.source is None
        or preflight.rehearsed is None
        or preflight.source_ddl_digest is None
    ):
        raise MigrationRejected(
            (
                diagnostic(
                    MigrationPhase.PREFLIGHT,
                    "preflight_required",
                    "a passing preflight is required before apply.",
                ),
            )
        )
    resources = resource_plans(plan)
    state, digest, state_issues = _source_state(plan, host)
    adopted = state.status == "absent" and host.adopt_unmarked_source
    current = state.status == "current" and state.version == plan.from_version
    if state_issues or not (adopted or current) or digest != preflight.source_ddl_digest:
        raise MigrationRejected(
            (
                diagnostic(
                    MigrationPhase.PREFLIGHT,
                    "schema_drift",
                    "the live file drifted after preflight; nothing was applied.",
                ),
            )
        )

    rollback = host.rollback_point.resolve()
    rollback.parent.mkdir(parents=True, exist_ok=True)
    if rollback.exists():
        raise MigrationRejected(
            (
                diagnostic(
                    MigrationPhase.APPLY,
                    "rollback_point_unavailable",
                    "the rollback point already exists.",
                ),
            )
        )
    with (
        closing(open_readonly(host.database)) as source_connection,
        closing(sqlite3.connect(rollback)) as backup_connection,
    ):
        source_connection.backup(backup_connection)
    with closing(open_readonly(rollback)) as backup_connection:
        if digest_rows(logical_rows(backup_connection, plan.before)) != preflight.source:
            raise MigrationRejected(
                (
                    diagnostic(
                        MigrationPhase.APPLY,
                        "backup_unverified",
                        "the rollback point does not match the source.",
                    ),
                )
            )

    with closing(sqlite3.connect(host.database)) as connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("BEGIN IMMEDIATE")
        try:
            ddl_steps = apply_ddl(connection, resources)
            conversion_steps = apply_representation(connection, resources)
            steps = (*ddl_steps, *conversion_steps)
            write_marker(connection, plan.to_version, ddl_digest(connection))
            issues = _safe_audit(connection, plan.after)
            applied = digest_rows(
                logical_rows(connection, plan.after, skipped_additions(resources))
            )
            if issues or applied != preflight.rehearsed:
                reject(
                    (
                        *issues,
                        diagnostic(
                            MigrationPhase.VERIFY,
                            "verify_failed",
                            "the live result differs from the rehearsal.",
                        ),
                    )
                )
            connection.commit()
        except BaseException:
            connection.rollback()
            raise

    with closing(open_readonly(host.database)) as connection:
        state = marker_state(connection)
        final_ddl = ddl_digest(connection)
        issues = _safe_audit(connection, plan.after)
        checks = connection.execute("PRAGMA foreign_key_check").fetchall()
        applied = digest_rows(logical_rows(connection, plan.after, skipped_additions(resources)))
    if state.version != plan.to_version or issues or checks or applied != preflight.rehearsed:
        raise MigrationRejected(
            (
                diagnostic(
                    MigrationPhase.VERIFY,
                    "verify_failed",
                    "the committed file does not match the rehearsal.",
                ),
            )
        )
    return MigrationReport(
        plan.name,
        plan.from_version,
        plan.to_version,
        preflight.source,
        applied,
        rollback,
        preflight.source_ddl_digest,
        final_ddl,
        steps,
    )


def require_binding_version(
    host: MigrationHost, bindings: Sequence[ResourceBinding], expected_version: str
) -> PreflightReport:
    """Gate a read on the exact schema version and the exact mapped columns.

    Both a stale mapping (old tables/columns) and a stale version marker are
    refused, so a binding issued before a remap cannot read the new schema.
    """
    with closing(open_readonly(host.database)) as connection:
        state = marker_state(connection)
    report = _mapping_report(host.validation, host, bindings)
    issues = list(report.diagnostics)
    if state.status != "current" or state.version != expected_version:
        issues.insert(
            0,
            ValidationDiagnostic(
                ValidationPhase.PREFLIGHT,
                "schema_version_drift",
                "the host schema version does not match the binding's expected version.",
            ),
        )
    if issues:
        return PreflightReport(diagnostics=tuple(issues))
    return report


__all__ = [
    "AddColumn",
    "DataDigest",
    "MigrationDiagnostic",
    "MigrationHost",
    "MigrationPhase",
    "MigrationPreflight",
    "MigrationRejected",
    "MigrationReport",
    "RepresentationChange",
    "SchemaMigration",
    "apply_migration",
    "preflight_migration",
    "require_binding_version",
]
