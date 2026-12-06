from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from codology import Capability, DefinitionKey, LinkBinding, Provider, validate_modules
from codology.adapters.sqlite.migration_support import DataDigest
from codology.adapters.sqlite.representation import RepresentationChange
from codology.adapters.sqlite.schema_migration import (
    MigrationHost,
    MigrationRejected,
    SchemaMigration,
    apply_migration,
    preflight_migration,
    require_binding_version,
)
from codology.adapters.value_codec import DecimalUnit, StorageProfile
from codology.declarations import Link, Module, ObjectType
from codology.model.loading import ModuleDeclarations
from codology.read.mapping import ResourceBinding


@pytest.fixture
def tmp_path(request: pytest.FixtureRequest) -> Iterator[Path]:
    """Keep migration scratch inside the workspace, never in the OS temp area."""
    name = f"{request.node.name}-{uuid4().hex[:8]}"
    root = Path(".tmp") / "representation-tests" / name
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


OWNER = DefinitionKey("fixture.owner", "1.0.0")
ENTRY = DefinitionKey("fixture.entry", "1.0.0")


class Owner(ObjectType):
    identity = OWNER.identity
    version = OWNER.version
    label: str


class Entry(ObjectType):
    identity = ENTRY.identity
    version = ENTRY.version
    label: str
    amount: Decimal
    owner = Link["fixture.owner", "one", "navigable", "optional"]


class Books(Module):
    identity = "fixture.books"
    version = "1.0.0"
    exports = (Owner, Entry)


_SCHEMA = """
CREATE TABLE owners (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY (tenant, id));
CREATE TABLE entries (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, amount INTEGER NOT NULL, owner TEXT,
    version INTEGER NOT NULL, PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, owner) REFERENCES owners (tenant, id));
CREATE TABLE ledger (
    execution_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE approval (
    execution_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, decision TEXT NOT NULL);
CREATE TABLE outbox (
    dedup_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, status TEXT NOT NULL);
"""

_OWNERS = (("O-1", "A", "team1", "alpha", 1), ("O-1", "B", "team1", "beta", 2))
_ENTRIES = (
    ("E-1", "A", "team1", "first", 1234, "O-1", 1),
    ("E-1", "B", "team1", "second", 0, "O-1", 3),
    ("E-2", "A", "team1", "third", -5, None, 2),
    ("E-3", "A", "team2", "fourth", 100, "O-1", 4),
)
_LEDGER = (("X-1", "A", "AWAITING_APPROVAL"), ("X-2", "B", "COMMITTED"))
_APPROVAL = (("X-2", "B", "APPROVED"),)
_OUTBOX = (("D-1", "A", "PENDING"),)
_COUNTS = {OWNER.identity: 2, ENTRY.identity: 4}


def _validation():
    return validate_modules(ModuleDeclarations(Books, (Owner, Entry)))


def _before() -> tuple[ResourceBinding, ...]:
    return (
        ResourceBinding(
            OWNER.identity,
            OWNER.version,
            "owners",
            ("label",),
            tenant_column="tenant",
            scope_column="scope",
        ),
        ResourceBinding(
            ENTRY.identity,
            ENTRY.version,
            "entries",
            ("label", "amount", "owner"),
            tenant_column="tenant",
            scope_column="scope",
            links=(LinkBinding("owner", OWNER, "navigable", "owner"),),
        ),
    )


def _after() -> tuple[ResourceBinding, ...]:
    return (
        ResourceBinding(
            OWNER.identity,
            OWNER.version,
            "records_owner",
            ("label",),
            key_column="owner_key",
            version_column="revision",
            tenant_column="tenant_id",
            scope_column="scope_id",
        ),
        ResourceBinding(
            ENTRY.identity,
            ENTRY.version,
            "records_entry",
            ("label", "amount_minor", "owner_key"),
            key_column="entry_key",
            version_column="revision",
            tenant_column="tenant_id",
            scope_column="scope_id",
            links=(LinkBinding("owner", OWNER, "navigable", "owner_key"),),
        ),
    )


def _after_entry(**changes: object) -> tuple[ResourceBinding, ...]:
    return tuple(
        replace(binding, **changes) if binding.identity == ENTRY.identity else binding  # type: ignore[arg-type]
        for binding in _after()
    )


def _change(from_scale: int = 2, to_scale: int = 3, **kwargs: object) -> RepresentationChange:
    values: dict[str, object] = {
        "identity": ENTRY.identity,
        "field": "amount_minor",
        "from_scale": from_scale,
        "to_scale": to_scale,
    }
    values.update(kwargs)
    return RepresentationChange(**values)  # type: ignore[arg-type]


def _plan(
    *,
    changes: tuple[RepresentationChange, ...] | None = None,
    after: tuple[ResourceBinding, ...] | None = None,
    name: str = "fixture.scale",
) -> SchemaMigration:
    return SchemaMigration(
        name,
        "data-v1",
        "data-v2",
        _before(),
        _after() if after is None else after,
        changes=(_change(),) if changes is None else changes,
    )


def _database(
    root: Path,
    *,
    entries: tuple[tuple[object, ...], ...] = _ENTRIES,
    corruption: str | None = None,
) -> Path:
    path = root / "business.sqlite3"
    schema = _SCHEMA
    if corruption == "duplicate":
        schema = schema.replace(
            "amount INTEGER NOT NULL, owner TEXT,\n    version INTEGER NOT NULL, "
            "PRIMARY KEY (tenant, id),",
            "amount INTEGER NOT NULL, owner TEXT,\n    version INTEGER NOT NULL,",
            1,
        )
    with sqlite3.connect(path) as connection:
        connection.executescript(schema)
        connection.executemany("INSERT INTO owners VALUES (?, ?, ?, ?, ?)", _OWNERS)
        connection.executemany("INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?)", entries)
        connection.executemany("INSERT INTO ledger VALUES (?, ?, ?)", _LEDGER)
        connection.executemany("INSERT INTO approval VALUES (?, ?, ?)", _APPROVAL)
        connection.executemany("INSERT INTO outbox VALUES (?, ?, ?)", _OUTBOX)
        if corruption == "duplicate":
            connection.execute(
                "INSERT INTO entries VALUES ('E-1', 'A', 'team9', 'dup', 1, NULL, 1)"
            )
        elif corruption == "dangling":
            connection.execute(
                "INSERT INTO entries VALUES ('E-9', 'A', 'team1', 'bad', 1, 'MISSING', 1)"
            )
        elif corruption == "missing":
            connection.execute("DELETE FROM entries WHERE id = 'E-1' AND tenant = 'B'")
    return path


def _host(
    root: Path,
    database: Path,
    *,
    counts: dict[str, int] | None = None,
) -> MigrationHost:
    return MigrationHost(
        database=database,
        rollback_point=root / "rollback.sqlite3",
        scratch_root=root / "scratch",
        validation=_validation(),
        provider=Provider("fixture-provider", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),
        backend=StorageProfile.SQLITE,
        adopt_unmarked_source=True,
        expected_counts=_COUNTS if counts is None else counts,
    )


def _observe(database: Path) -> dict[str, tuple[tuple[object, ...], ...]]:
    """Independent observer: raw rows through a fresh read-only connection."""
    uri = database.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        found = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        return {
            name: tuple(connection.execute(f'SELECT * FROM "{name}"').fetchall())
            for name in sorted(found)
        }


def _raw_digest(rows: dict[str, tuple[tuple[object, ...], ...]]) -> str:
    return json.dumps(rows, separators=(",", ":"), default=str, sort_keys=True)


def _amounts(
    database: Path,
    *,
    table: str = "entries",
    column: str = "amount",
    key: str = "id",
    tenant: str = "tenant",
) -> list[tuple[object, ...]]:
    with sqlite3.connect(database) as connection:
        return connection.execute(
            f'SELECT "{tenant}", "{key}", "{column}" FROM "{table}" ORDER BY 1, 2'
        ).fetchall()


def _codes(diagnostics: object) -> set[str]:
    return {item.code for item in diagnostics}  # type: ignore[attr-defined]


def test_exact_scale_increase_rehearses_verifies_and_applies(tmp_path: Path) -> None:
    database = _database(tmp_path)
    host = _host(tmp_path, database)
    plan = _plan()
    before = _observe(database)

    preflight = preflight_migration(plan, host)

    assert preflight.ok, preflight.diagnostics
    assert preflight.source is not None and preflight.rehearsed is not None
    assert preflight.rehearsed.digest != preflight.source.digest
    assert dict(preflight.source.counts) == dict(preflight.rehearsed.counts)
    assert _raw_digest(_observe(database)) == _raw_digest(before)
    assert not (tmp_path / "rollback.sqlite3").exists()

    report = apply_migration(plan, host, preflight)

    assert report.applied.digest == preflight.rehearsed.digest
    assert any("amount_minor" in step and "scale 2 -> 3" in step for step in report.steps)
    assert _amounts(
        database,
        table="records_entry",
        column="amount_minor",
        key="entry_key",
        tenant="tenant_id",
    ) == [("A", "E-1", 12340), ("A", "E-2", -50), ("A", "E-3", 1000), ("B", "E-1", 0)]
    assert _amounts(
        database,
        table="records_owner",
        column="label",
        key="owner_key",
        tenant="tenant_id",
    ) == [("A", "O-1", "alpha"), ("B", "O-1", "beta")]
    after = _observe(database)
    for name in ("ledger", "approval", "outbox"):
        assert after[name] == before[name]
    assert "entries" not in after and "records_entry" in after
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT schema_version FROM codology_schema_version WHERE name = ?", ("schema",)
        ).fetchone() == ("data-v2",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute(
            "SELECT entry_key, tenant_id, revision FROM records_entry ORDER BY 1, 2"
        ).fetchall() == [
            ("E-1", "A", 1),
            ("E-1", "B", 3),
            ("E-2", "A", 2),
            ("E-3", "A", 4),
        ]
    assert report.rollback_point.is_file()
    assert require_binding_version(host, _after(), "data-v2").ok
    stale_mapping = require_binding_version(host, _before(), "data-v2")
    stale_version = require_binding_version(host, _after(), "data-v1")
    assert "mapping_drift" in _codes(stale_mapping.diagnostics)
    assert "schema_version_drift" in _codes(stale_version.diagnostics)


def test_exact_scale_decrease_requires_divisibility(tmp_path: Path) -> None:
    entries = (
        ("E-1", "A", "team1", "first", 12340, "O-1", 1),
        ("E-1", "B", "team1", "second", 0, None, 3),
        ("E-2", "A", "team1", "third", -50, None, 2),
        ("E-3", "A", "team2", "fourth", 1000, "O-1", 4),
    )
    database = _database(tmp_path, entries=entries)
    host = _host(tmp_path, database)
    plan = _plan(changes=(_change(3, 2),))

    preflight = preflight_migration(plan, host)
    assert preflight.ok, preflight.diagnostics
    assert preflight.rehearsed is not None
    report = apply_migration(plan, host, preflight)

    assert report.applied.digest == preflight.rehearsed.digest
    assert _amounts(
        database,
        table="records_entry",
        column="amount_minor",
        key="entry_key",
        tenant="tenant_id",
    ) == [("A", "E-1", 1234), ("A", "E-2", -5), ("A", "E-3", 100), ("B", "E-1", 0)]


@pytest.mark.parametrize(
    ("entries", "change", "expected"),
    [
        (
            (("E-1", "A", "team1", "first", 1235, None, 1),),
            _change(3, 2),
            "inexact_conversion",
        ),
        (
            (("E-1", "A", "team1", "first", "not-a-number", None, 1),),
            _change(2, 3),
            "nonconvertible_value",
        ),
        (
            (("E-1", "A", "team1", "first", 10**18, None, 1),),
            _change(0, 1),
            "value_out_of_range",
        ),
    ],
)
def test_nonconvertible_or_out_of_range_data_blocks_before_any_write(
    tmp_path: Path,
    entries: tuple[tuple[object, ...], ...],
    change: RepresentationChange,
    expected: str,
) -> None:
    database = _database(tmp_path, entries=entries)
    host = _host(tmp_path, database, counts={OWNER.identity: 2, ENTRY.identity: len(entries)})
    plan = _plan(changes=(change,))
    before = _observe(database)

    preflight = preflight_migration(plan, host)

    assert not preflight.ok
    assert expected in _codes(preflight.diagnostics)
    assert _raw_digest(_observe(database)) == _raw_digest(before)
    assert not (tmp_path / "rollback.sqlite3").exists()
    with pytest.raises(MigrationRejected):
        apply_migration(plan, host, preflight)


@pytest.mark.parametrize(
    ("corruption", "expected"),
    [
        ("duplicate", "duplicate_key"),
        ("dangling", "dangling_reference"),
        ("missing", "record_missing"),
    ],
)
def test_audit_blocks_duplicate_dangling_and_missing_rows_with_scale_change(
    tmp_path: Path, corruption: str, expected: str
) -> None:
    database = _database(tmp_path, corruption=corruption)
    host = _host(tmp_path, database)
    plan = _plan()
    before = _observe(database)

    preflight = preflight_migration(plan, host)

    assert not preflight.ok
    assert expected in _codes(preflight.diagnostics)
    assert _raw_digest(_observe(database)) == _raw_digest(before)
    assert not (tmp_path / "rollback.sqlite3").exists()
    with pytest.raises(MigrationRejected):
        apply_migration(plan, host, preflight)


def test_identity_key_link_cardinality_and_visibility_changes_are_refused(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path)
    host = _host(tmp_path, database)
    link = _after()[1].links[0]
    identity = tuple(
        replace(binding, identity="fixture.ghost")
        if binding.identity == ENTRY.identity
        else binding
        for binding in _after()
    )
    cases: tuple[tuple[str, SchemaMigration], ...] = (
        ("identity_set_changed", _plan(after=identity)),
        (
            "definition_version_changed",
            _plan(after=_after_entry(version="2.0.0")),
        ),
        ("key_conversion_refused", _plan(changes=(_change(field="entry_key"),))),
        ("identity_conversion_refused", _plan(changes=(_change(field="tenant_id"),))),
        ("link_conversion_refused", _plan(changes=(_change(field="owner_key"),))),
        (
            "unit_change_refused",
            _plan(
                changes=(
                    _change(from_unit=DecimalUnit.UNITLESS, to_unit=DecimalUnit.PERCENT_POINT),
                )
            ),
        ),
        ("scale_unchanged", _plan(changes=(_change(2, 2),))),
        ("conversion_field_missing", _plan(changes=(_change(field="amount"),))),
        (
            "duplicate_conversion",
            _plan(changes=(_change(2, 3), _change(2, 4))),
        ),
        (
            "link_cardinality_changed",
            _plan(after=_after_entry(links=(replace(link, unique_target=True),))),
        ),
        (
            "link_visibility_changed",
            _plan(after=_after_entry(links=(replace(link, traversal="internal"),))),
        ),
        (
            "link_side_changed",
            _plan(after=_after_entry(links=(replace(link, foreign_key_side="target"),))),
        ),
        (
            "link_target_changed",
            _plan(after=_after_entry(links=(replace(link, target=ENTRY),))),
        ),
        ("link_set_changed", _plan(after=_after_entry(links=()))),
    )

    for code, plan in cases:
        preflight = preflight_migration(plan, host)
        assert code in _codes(preflight.diagnostics), (code, preflight.diagnostics)


def test_verification_failure_rolls_back_ddl_and_converted_data(tmp_path: Path) -> None:
    database = _database(tmp_path)
    host = _host(tmp_path, database)
    plan = _plan()
    preflight = preflight_migration(plan, host)
    assert preflight.ok and preflight.rehearsed is not None
    before = _observe(database)
    tampered = replace(
        preflight,
        rehearsed=DataDigest("0" * 64, preflight.rehearsed.counts),
    )

    with pytest.raises(MigrationRejected) as error:
        apply_migration(plan, host, tampered)

    assert "verify_failed" in _codes(error.value.diagnostics)
    assert _raw_digest(_observe(database)) == _raw_digest(before)
    assert "entries" in _observe(database) and "records_entry" not in _observe(database)
    assert _amounts(database)[0] == ("A", "E-1", 1234)


def test_rollback_point_restores_old_representation_and_post_migration_rows_are_not_kept(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path)
    host = _host(tmp_path, database)
    plan = _plan()
    preflight = preflight_migration(plan, host)
    assert preflight.ok
    before = _observe(database)
    report = apply_migration(plan, host, preflight)

    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO records_entry (entry_key, tenant_id, scope_id, label, amount_minor, "
            "owner_key, revision) VALUES ('E-4', 'A', 'team1', 'new', 9990, NULL, 1)"
        )
    live_snapshot = _observe(database)

    restored = tmp_path / "restored.sqlite3"
    with sqlite3.connect(report.rollback_point) as source, sqlite3.connect(restored) as target:
        source.backup(target)

    restored_state = _observe(restored)
    assert _raw_digest(restored_state) == _raw_digest(before)
    assert _amounts(restored) == [
        ("A", "E-1", 1234),
        ("A", "E-2", -5),
        ("A", "E-3", 100),
        ("B", "E-1", 0),
    ]
    assert _raw_digest(_observe(database)) == _raw_digest(live_snapshot)
    assert ("A", "E-4", 9990) in _amounts(
        database,
        table="records_entry",
        column="amount_minor",
        key="entry_key",
        tenant="tenant_id",
    )
    with pytest.raises(MigrationRejected) as error:
        apply_migration(plan, host, preflight)
    assert "schema_drift" in _codes(error.value.diagnostics)
