from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest

from codology import (
    Capability,
    DefinitionKey,
    LinkBinding,
    Provider,
    ValidationPhase,
    validate_modules,
)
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
from codology.declarations import Link, Module, ObjectType
from codology.model.loading import ModuleDeclarations
from codology.read.mapping import ResourceBinding


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest) -> Iterator[Path]:
    """Keep migration scratch inside the workspace, never in the OS temp area."""
    name = f"{request.node.name}-{uuid4().hex[:8]}"
    root = Path(".tmp") / "migration-tests" / name
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


MEMBER = DefinitionKey("fixture.member", "1.0.0")
LOAN = DefinitionKey("fixture.loan", "1.0.0")
SAMPLE = DefinitionKey("fixture.sample", "1.0.0")
ALIQUOT = DefinitionKey("fixture.aliquot", "1.0.0")


class Member(ObjectType):
    identity = MEMBER.identity
    version = MEMBER.version
    label: str


class Loan(ObjectType):
    identity = LOAN.identity
    version = LOAN.version
    owner = Link["fixture.member", "one", "navigable", "optional"]


class Sample(ObjectType):
    identity = SAMPLE.identity
    version = SAMPLE.version
    label: str


class Aliquot(ObjectType):
    identity = ALIQUOT.identity
    version = ALIQUOT.version
    sample = Link["fixture.sample", "one", "navigable", "optional"]


class Library(Module):
    identity = "fixture.library"
    version = "1.0.0"
    exports = (Member, Loan)


class Clinic(Module):
    identity = "fixture.clinic"
    version = "1.0.0"
    exports = (Sample, Aliquot)


_SCHEMA = """
CREATE TABLE members (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
CREATE TABLE loans (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    owner TEXT, version INTEGER NOT NULL, PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, owner) REFERENCES members (tenant, id));
CREATE TABLE samples (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
CREATE TABLE aliquots (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    sample_id TEXT, version INTEGER NOT NULL, PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, sample_id) REFERENCES samples (tenant, id));
CREATE TABLE ledger (
    execution_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, status TEXT NOT NULL);
"""

# Identical key values in two tenants and in two scopes of one tenant are valid.
_MEMBERS = (
    ("M-1", "A", "team1", "alpha", 1),
    ("M-1", "B", "team1", "beta", 3),
    ("M-2", "A", "team2", "gamma", 2),
)
_LOANS = (
    ("L-1", "A", "team1", "M-1", 1),
    ("L-2", "A", "team2", "M-2", 1),
    ("L-3", "A", "team1", None, 4),
    ("L-4", "B", "team1", "M-1", 2),
)
_SAMPLES = (("S-1", "A", "team1", "sample", 5), ("S-1", "B", "team1", "other", 6))
_ALIQUOTS = (
    ("Q-1", "A", "team1", "S-1", 1),
    ("Q-2", "A", "team1", None, 2),
    ("Q-3", "B", "team1", "S-1", 3),
)
_LEDGER = (("E-1", "A", "AWAITING_APPROVAL"), ("E-2", "B", "COMMITTED"))


def _validation():
    return validate_modules(
        ModuleDeclarations(Library, (Member, Loan)),
        ModuleDeclarations(Clinic, (Sample, Aliquot)),
    )


def _before() -> tuple[ResourceBinding, ...]:
    return (
        ResourceBinding(
            MEMBER.identity,
            MEMBER.version,
            "members",
            ("label",),
            tenant_column="tenant",
            scope_column="scope",
        ),
        ResourceBinding(
            LOAN.identity,
            LOAN.version,
            "loans",
            ("owner",),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("owner", MEMBER, "navigable", "owner"),),
        ),
        ResourceBinding(
            SAMPLE.identity,
            SAMPLE.version,
            "samples",
            ("label",),
            tenant_column="tenant",
            scope_column="scope",
        ),
        ResourceBinding(
            ALIQUOT.identity,
            ALIQUOT.version,
            "aliquots",
            ("sample_id",),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("sample", SAMPLE, "navigable", "sample_id"),),
        ),
    )


def _after() -> tuple[ResourceBinding, ...]:
    return (
        ResourceBinding(
            MEMBER.identity,
            MEMBER.version,
            "records_member",
            ("label", "note", "external_id"),
            key_column="member_key",
            version_column="revision",
            tenant_column="tenant_id",
            scope_column="scope_id",
        ),
        ResourceBinding(
            LOAN.identity,
            LOAN.version,
            "records_loan",
            ("owner_key",),
            key_column="loan_key",
            version_column="revision",
            tenant_column="tenant_id",
            scope_column="scope_id",
            links=(LinkBinding("owner", MEMBER, "navigable", "owner_key"),),
        ),
        ResourceBinding(
            SAMPLE.identity,
            SAMPLE.version,
            "records_sample",
            ("label",),
            key_column="sample_key",
            version_column="revision",
            tenant_column="tenant_id",
            scope_column="scope_id",
        ),
        ResourceBinding(
            ALIQUOT.identity,
            ALIQUOT.version,
            "records_aliquot",
            ("sample_key",),
            key_column="aliquot_key",
            version_column="revision",
            tenant_column="tenant_id",
            scope_column="scope_id",
            links=(LinkBinding("sample", SAMPLE, "navigable", "sample_key"),),
        ),
    )


def _additions() -> tuple[AddColumn, ...]:
    return (
        AddColumn(MEMBER.identity, "note", "TEXT", "backfilled"),
        AddColumn(MEMBER.identity, "external_id", "TEXT", None),
    )


def _plan(**changes: object) -> SchemaMigration:
    values: dict[str, object] = {
        "name": "fixture.remap",
        "from_version": "data-v1",
        "to_version": "data-v2",
        "before": _before(),
        "after": _after(),
        "additions": _additions(),
    }
    values.update(changes)
    return SchemaMigration(**values)  # type: ignore[arg-type]


def _database(root: Path, corruption: str | None = None) -> Path:
    path = root / "business.sqlite3"
    with sqlite3.connect(path) as connection:
        schema = _SCHEMA
        if corruption == "duplicate":
            schema = schema.replace(
                "label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));\n"
                "CREATE TABLE loans",
                "label TEXT NOT NULL, version INTEGER NOT NULL);\nCREATE TABLE loans",
                1,
            )
        connection.executescript(schema)
        connection.executemany("INSERT INTO members VALUES (?, ?, ?, ?, ?)", _MEMBERS)
        connection.executemany("INSERT INTO loans VALUES (?, ?, ?, ?, ?)", _LOANS)
        connection.executemany("INSERT INTO samples VALUES (?, ?, ?, ?, ?)", _SAMPLES)
        connection.executemany("INSERT INTO aliquots VALUES (?, ?, ?, ?, ?)", _ALIQUOTS)
        connection.executemany("INSERT INTO ledger VALUES (?, ?, ?)", _LEDGER)
        if corruption == "duplicate":
            connection.execute("INSERT INTO members VALUES ('M-1', 'A', 'team3', 'dup', 1)")
        elif corruption == "dangling":
            connection.execute("INSERT INTO loans VALUES ('L-9', 'A', 'team1', 'MISSING', 1)")
        elif corruption == "cross_tenant":
            connection.execute("UPDATE loans SET owner = 'M-2' WHERE id = 'L-4'")
        elif corruption == "missing":
            connection.execute("DELETE FROM samples WHERE id = 'S-1' AND tenant = 'A'")
        elif corruption == "schema":
            connection.execute("ALTER TABLE members RENAME COLUMN tenant TO tenant_x")
    return path


def _host(root: Path, database: Path, *, adopt: bool = True) -> MigrationHost:
    return MigrationHost(
        database=database,
        rollback_point=root / "rollback.sqlite3",
        scratch_root=root / "scratch",
        validation=_validation(),
        provider=Provider("fixture-provider", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),
        backend=StorageProfile.SQLITE,
        adopt_unmarked_source=adopt,
        expected_counts={
            MEMBER.identity: 3,
            LOAN.identity: 4,
            SAMPLE.identity: 2,
            ALIQUOT.identity: 3,
        },
    )


def _observe(database: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Independent observer: read raw bytes through a fresh read-only connection."""
    uri = database.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        tables = {
            name: tuple(connection.execute(f"SELECT * FROM {name} ORDER BY 1, 2").fetchall())
            for name in ("ledger",)
        }
        found = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        for table in sorted(found - {"ledger", "codology_schema_version"}):
            tables[table] = tuple(connection.execute(f"SELECT * FROM {table}").fetchall())
    return tables


def _codes(diagnostics: object) -> set[str]:
    return {item.code for item in diagnostics}  # type: ignore[attr-defined]


def test_preflight_rehearses_on_shadow_without_changing_live_file(tmp_path: Path) -> None:
    database = _database(tmp_path)
    before_state = _observe(database)
    host = _host(tmp_path, database)
    report = preflight_migration(_plan(), host)

    assert report.ok, report.diagnostics
    assert report.source is not None and report.rehearsed is not None
    assert report.source.digest == report.rehearsed.digest
    assert report.source.counts == report.rehearsed.counts
    assert report.shadow is not None and report.shadow.is_file()
    assert _observe(database) == before_state
    shadow_state = _observe(report.shadow)
    assert "records_member" in shadow_state
    assert "members" not in shadow_state
    assert not (tmp_path / "rollback.sqlite3").exists()


def test_apply_preserves_logical_rows_revision_tenant_and_links(tmp_path: Path) -> None:
    database = _database(tmp_path)
    host = _host(tmp_path, database)
    plan = _plan()
    preflight = preflight_migration(plan, host)
    assert preflight.ok, preflight.diagnostics
    assert preflight.rehearsed is not None
    before_state = _observe(database)

    report = apply_migration(plan, host, preflight)

    assert report.applied.digest == preflight.rehearsed.digest
    assert {count for _, count in report.applied.counts} == {3, 4, 2}
    assert all(
        label in " ".join(report.steps)
        for label in ("member_key", "revision", "tenant_id", "scope_id", "owner_key")
    )
    assert report.rollback_point.is_file()
    after_state = _observe(database)
    assert after_state["ledger"] == before_state["ledger"]
    members = after_state["records_member"]
    assert [row[0:5] for row in members] == [row[0:5] for row in before_state["members"]]
    assert [row[5] for row in members] == ["backfilled"] * 3
    assert [row[6] for row in members] == [None] * 3
    assert [row[0:5] for row in after_state["records_loan"]] == [
        row[0:5] for row in before_state["loans"]
    ]
    assert [row[0:5] for row in after_state["records_aliquot"]] == [
        row[0:5] for row in before_state["aliquots"]
    ]
    with sqlite3.connect(database) as connection:
        marker = connection.execute(
            "SELECT schema_version FROM codology_schema_version WHERE name = ?",
            ("schema",),
        ).fetchone()
        assert marker == ("data-v2",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_rollback_point_restores_original_file_out_of_band(tmp_path: Path) -> None:
    database = _database(tmp_path)
    host = _host(tmp_path, database)
    plan = _plan()
    preflight = preflight_migration(plan, host)
    assert preflight.ok
    original = _observe(database)
    report = apply_migration(plan, host, preflight)

    restored = tmp_path / "restored.sqlite3"
    with sqlite3.connect(report.rollback_point) as source, sqlite3.connect(restored) as target:
        source.backup(target)
    assert _observe(restored) == original
    assert "members" in _observe(restored)
    assert "records_member" in _observe(database)
    with pytest.raises(MigrationRejected) as error:
        apply_migration(plan, host, preflight)
    assert "schema_drift" in _codes(error.value.diagnostics)


@pytest.mark.parametrize(
    ("corruption", "expected"),
    [
        ("duplicate", "duplicate_key"),
        ("dangling", "dangling_reference"),
        ("cross_tenant", "cross_tenant_reference"),
        ("missing", "record_missing"),
        ("schema", "mapping_drift"),
    ],
)
def test_corrupt_or_drifted_source_blocks_before_any_write(
    tmp_path: Path, corruption: str, expected: str
) -> None:
    database = _database(tmp_path, corruption)
    host = _host(tmp_path, database)
    original = _observe(database)
    preflight = preflight_migration(_plan(), host)

    assert not preflight.ok
    assert expected in _codes(preflight.diagnostics)
    assert _observe(database) == original
    assert not (tmp_path / "rollback.sqlite3").exists()
    with pytest.raises(MigrationRejected):
        apply_migration(_plan(), host, preflight)


def test_stale_binding_and_version_cannot_read_migrated_schema(tmp_path: Path) -> None:
    database = _database(tmp_path)
    host = _host(tmp_path, database)
    plan = _plan()
    preflight = preflight_migration(plan, host)
    assert preflight.ok
    apply_migration(plan, host, preflight)

    current = require_binding_version(host, _after(), "data-v2")
    assert current.ok, current.diagnostics
    stale_map = require_binding_version(host, _before(), "data-v2")
    assert not stale_map.ok
    assert "mapping_drift" in _codes(stale_map.diagnostics)
    stale_version = require_binding_version(host, _after(), "data-v1")
    assert "schema_version_drift" in _codes(stale_version.diagnostics)
    assert any(item.phase is ValidationPhase.PREFLIGHT for item in stale_version.diagnostics)


def test_declaration_refuses_codec_key_link_and_addition_changes(tmp_path: Path) -> None:
    database = _database(tmp_path)
    host = _host(tmp_path, database)
    currency = _after()
    object.__setattr__(currency[0], "currency", "VND")
    definition_version = _after()
    object.__setattr__(definition_version[0], "version", "2.0.0")
    changed_link = _after()
    object.__setattr__(changed_link[1].links[0], "target", SAMPLE)
    shifted = _after()
    object.__setattr__(shifted[0], "columns", ("note", "label", "external_id"))

    cases = (
        (_plan(after=currency), "codec_changed"),
        (_plan(after=definition_version), "definition_version_changed"),
        (_plan(after=changed_link), "link_target_changed"),
        (_plan(after=shifted), "addition_mismatch"),
        (_plan(before=(*_before(), _before()[0])), "duplicate_identity"),
        (_plan(from_version="data-v1", to_version="data-v1"), "version_unchanged"),
    )
    for plan, code in cases:
        assert code in _codes(preflight_migration(plan, host).diagnostics)


def test_unmarked_source_needs_adoption_and_a_second_migration_chains(tmp_path: Path) -> None:
    database = _database(tmp_path)
    unmarked = preflight_migration(_plan(), _host(tmp_path, database, adopt=False))
    assert "schema_version_unknown" in _codes(unmarked.diagnostics)
    host = _host(tmp_path, database)
    first = preflight_migration(_plan(), host)
    assert first.ok
    apply_migration(_plan(), host, first)

    second_host = replace(
        host,
        rollback_point=tmp_path / "rollback2.sqlite3",
        adopt_unmarked_source=False,
    )
    second_addition = AddColumn(MEMBER.identity, "region", "TEXT", "unknown")
    extended = tuple(
        replace(binding, columns=(*binding.columns, "region"))
        if binding.identity == MEMBER.identity
        else binding
        for binding in _after()
    )
    second = SchemaMigration(
        "fixture.additive", "data-v2", "data-v3", _after(), extended, (second_addition,)
    )
    second_preflight = preflight_migration(second, second_host)
    assert second_preflight.ok, second_preflight.diagnostics
    second_report = apply_migration(second, second_host, second_preflight)
    assert second_report.from_version == "data-v2"
    assert second_report.to_version == "data-v3"
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT schema_version FROM codology_schema_version WHERE name = ?",
            ("schema",),
        ).fetchone() == ("data-v3",)
        assert connection.execute("SELECT region FROM records_member").fetchall() == [
            ("unknown",),
            ("unknown",),
            ("unknown",),
        ]
