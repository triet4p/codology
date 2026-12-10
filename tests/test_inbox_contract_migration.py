"""Forward queue-schema migration readiness on staged copies only.

Each cell builds a baseline database, stages one consistent copy, and runs
the gated assessment: independent observation, migration preflight, FK and
snapshot re-checks before any write, one forward apply, post-migration
observation, and baseline plus extended-additive binding preflights on the
expanded schema. Refusal cases prove the gate stays closed, the default
stays on the baseline contract, and nothing is dispatched.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology.adapters.sqlite.migration_support import MigrationRejected
from codology.adapters.sqlite.schema_migration import apply_migration, preflight_migration
from examples.inbox_contract import contract as descriptor
from examples.inbox_contract.migration import (
    FROM_VERSION,
    TO_VERSION,
    anchor_identity,
    assess,
    build_baseline_database,
    migration_host,
    migration_plan,
    stage_copy,
)
from examples.inbox_contract.observer import expected_canonical, observe

DOMAINS = ("procurement_finance", "library")
LAYOUTS = ("standard", "field_remap")
_CASES: list[dict[str, object]] = []


@pytest.fixture(autouse=True, scope="session")
def _write_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_INBOX_MIGRATION_REPORT")
    if report_path:
        payload = {
            "mapping_revision": {"from": FROM_VERSION, "to": TO_VERSION},
            "cases": _CASES,
        }
        Path(report_path).write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest) -> Iterator[Path]:
    root = Path(".tmp") / "inbox-contract-migration" / f"{request.node.name}-{uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _anchor_binding(domain: str, layout: str) -> dict[str, object]:
    raw = descriptor.BINDINGS["baseline"][domain][layout][anchor_identity(domain)]
    return raw


def _cell(root: Path, domain: str, layout: str) -> tuple[Path, Path, Path, Path]:
    cell_root = root / f"{domain}-{layout}"
    source = build_baseline_database(cell_root / "source.sqlite3", domain, layout)
    staged = stage_copy(source, cell_root / "staged.sqlite3")
    return source, staged, cell_root / "rollback.sqlite3", cell_root / "scratch"


def _record(case: str, report: dict[str, object], **extra: object) -> dict[str, object]:
    entry: dict[str, object] = {"case": case, **report, **extra}
    _CASES.append(entry)
    return entry


def _execute(path: Path, statement: str, parameters: tuple[object, ...] = ()) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(statement, parameters)
        connection.commit()


def test_forward_migration_readiness_matrix(tmp_path: Path) -> None:
    """Both domains on both layouts migrate once and preflight B1 and B2."""
    for domain in DOMAINS:
        for layout in LAYOUTS:
            source, staged, rollback, scratch = _cell(tmp_path, domain, layout)
            report = assess(
                domain,
                layout,
                source=source,
                staged=staged,
                rollback_point=rollback,
                scratch_root=scratch,
            )
            _record(
                f"positive:{domain}:{layout}",
                report,
                paths={
                    "source": source.as_posix(),
                    "staged": staged.as_posix(),
                    "rollback": rollback.as_posix(),
                },
            )
            assert report["ready"] is True, report["reasons"]
            assert report["reasons"] == []
            assert report["default"] == "baseline"
            assert report["default_after"] == "baseline"
            assert report["cutover"] is False
            assert report["handler_calls"] == 0
            assert report["dispatched"] is False
            assert report["added_column_all_null"] is True
            assert report["foreign_key_violations_before"] == 0
            assert report["foreign_key_violations_after"] == 0
            assert report["source_digest"] == report["rollback_digest"]
            assert report["marker_before"] == [FROM_VERSION, report["source_ddl_digest"]]
            marker_after = cast(list[str], report["marker_after"])
            assert marker_after == [TO_VERSION, report["applied_ddl_digest"]]
            bindings = cast(dict[str, dict[str, object]], report["bindings"])
            assert bindings["baseline_at_new_revision"]["ok"] is True
            assert bindings["extended_additive_at_new_revision"]["ok"] is True
            stale = bindings["baseline_at_old_revision"]
            assert stale["ok"] is False
            assert stale["codes"] == ["preflight:schema_version_drift"]
            breaking = bindings["extended_breaking"]
            assert breaking["ok"] is False
            assert "preflight:mapping_drift" in cast(list[str], breaking["codes"])

            source_observation = observe(source, domain, layout)
            assert source_observation.canonical == expected_canonical(domain)
            assert source_observation.digest == report["source_digest"]
            staged_observation = observe(staged, domain, layout)
            assert staged_observation.canonical == source_observation.canonical
            assert staged_observation.adjunct_rows == source_observation.adjunct_rows
            assert staged_observation.marker == tuple(marker_after)
            assert observe(rollback, domain, layout).digest == report["source_digest"]


def test_refusals_keep_default_on_baseline(tmp_path: Path) -> None:
    """Drift, schema damage, wrong marker, FK breaks and tampering refuse."""
    pf = "procurement_finance"

    def run_case(
        name: str,
        domain: str,
        layout: str,
        tamper: str,
        expected: str,
    ) -> None:
        source, staged, rollback, scratch = _cell(tmp_path / name, domain, layout)
        binding = _anchor_binding(domain, layout)
        table = cast(str, binding["table"])
        key_column = cast(str, binding["key"])
        anchor_key = "PO-1" if domain == pf else "BR-1"
        statements = {
            "drift_row": (
                f"UPDATE {table} SET {binding['status']} = 'DRIFTED' "
                f"WHERE {key_column} = '{anchor_key}'"
            ),
            "drift_revision": (
                f"UPDATE {table} SET {binding['revision']} = 99 WHERE {key_column} = '{anchor_key}'"
            ),
            "missing_column": f"ALTER TABLE {table} DROP COLUMN {binding['status']}",
            "wrong_mapping_revision": (
                "UPDATE codology_schema_version SET schema_version = 'inbox-mapping-v99'"
            ),
            "foreign_key_break": (
                "INSERT INTO audit_log VALUES "
                f"('AUD-{name}', 'tenant-x', 1, 'dangling', 'NOPE-404')"
            ),
            "tampered_audit_ledger": "UPDATE audit_log SET event = 'tampered'",
        }
        _execute(staged, statements[tamper])
        if tamper == "tampered_audit_ledger":
            _execute(staged, "UPDATE request_ledger SET status = 'REWRITTEN'")
        tampered_digest = (
            None if tamper == "missing_column" else observe(staged, domain, layout).digest
        )
        report = assess(
            domain,
            layout,
            source=source,
            staged=staged,
            rollback_point=rollback,
            scratch_root=scratch,
        )
        _record(
            name,
            report,
            paths={"source": source.as_posix(), "staged": staged.as_posix()},
        )
        assert report["ready"] is False
        reasons = cast(list[str], report["reasons"])
        assert any(expected in reason for reason in reasons), reasons
        assert report["default"] == "baseline"
        assert report["default_after"] == "baseline"
        assert report["cutover"] is False
        assert report["handler_calls"] == 0
        assert report["dispatched"] is False
        assert not rollback.exists()
        assert observe(source, domain, layout).digest == report["source_digest"]
        if tamper != "missing_column":
            assert observe(staged, domain, layout).digest == tampered_digest

    run_case("drift_row", pf, "standard", "drift_row", "observer_drift")
    run_case("drift_revision", pf, "standard", "drift_revision", "observer_drift")
    run_case("missing_column", "library", "standard", "missing_column", "mapping_drift")
    run_case(
        "wrong_mapping_revision",
        pf,
        "field_remap",
        "wrong_mapping_revision",
        "schema_version_drift",
    )
    run_case(
        "foreign_key_break", "library", "field_remap", "foreign_key_break", "foreign_key_broken"
    )
    run_case(
        "tampered_audit_ledger",
        pf,
        "field_remap",
        "tampered_audit_ledger",
        "observer_drift",
    )


def test_drift_after_preflight_blocks_apply(tmp_path: Path) -> None:
    """A row changed after readiness preflight refuses the apply itself."""
    domain, layout = "procurement_finance", "standard"
    source, staged, rollback, scratch = _cell(tmp_path, domain, layout)
    plan = migration_plan(domain, layout)
    host = migration_host(domain, staged, rollback, scratch)
    preflight = preflight_migration(plan, host)
    assert preflight.ok, preflight.diagnostics
    binding = _anchor_binding(domain, layout)
    _execute(
        staged,
        f"UPDATE {binding['table']} SET {binding['status']} = 'DRIFTED' "
        f"WHERE {binding['key']} = 'PO-1'",
    )
    drifted_digest = observe(staged, domain, layout).digest
    with pytest.raises(MigrationRejected) as error:
        apply_migration(plan, host, preflight)
    codes = sorted({item.code for item in error.value.diagnostics})
    _CASES.append(
        {
            "case": "drift_after_preflight",
            "domain": domain,
            "layout": layout,
            "ready": False,
            "reasons": [f"apply:{code}" for code in codes],
            "default": "baseline",
            "default_after": "baseline",
            "cutover": False,
            "handler_calls": 0,
            "dispatched": False,
            "source_digest": preflight.source.digest if preflight.source is not None else None,
            "staged_digest_after_refusal": observe(staged, domain, layout).digest,
            "paths": {"source": source.as_posix(), "staged": staged.as_posix()},
        }
    )
    assert codes == ["backup_unverified"]
    assert observe(staged, domain, layout).digest == drifted_digest
    assert rollback.is_file()
