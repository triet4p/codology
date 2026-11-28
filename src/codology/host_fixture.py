"""Operator preparation of isolated synthetic business fixtures.

This console-side service creates one fresh file-backed SQLite database from the
shipped conformance DDL and seed rows. It never touches the authority store,
never imports an agent channel, and refuses any destination that is not a new,
explicitly named file inside the workspace fixture area.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections import Counter
from collections.abc import Mapping
from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

FIXTURE_ROOT = Path(".tmp/fixtures")
INTEGRATION_ROOT = Path(".tmp/omp-integration")
BINDINGS = ("declared", "field")
Binding = Literal["declared", "field"]

_ORDER_FIELDS = (
    "id",
    "tenant",
    "scope",
    "status",
    "approved_amount",
    "created_at",
    "version",
)
_BUDGET_FIELDS = ("id", "tenant", "scope", "ceiling", "reserved", "version")
_SIDECARS = ("-wal", "-shm", "-journal")


class FixturePrepError(Exception):
    """A fixture request was refused or failed; messages carry safe metadata only."""


@dataclass(frozen=True, slots=True)
class FixtureRequest:
    """One explicitly named synthetic business fixture to create."""

    target: str
    binding: Binding = "declared"


@dataclass(frozen=True, slots=True)
class _Columns:
    insert: tuple[str, ...]
    key: str
    tenant: str
    scope: str
    version: str


@dataclass(frozen=True, slots=True)
class _Layout:
    profile: str
    schema: str
    order_table: str
    budget_table: str
    ledger_table: str
    order: _Columns
    budget: _Columns
    order_columns: Mapping[str, str]
    budget_columns: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class FixtureReceipt:
    """Non-secret, reproducible metadata for one created fixture."""

    profile: str
    target: str
    business_keys: tuple[str, ...]
    tenants: tuple[str, ...]
    scopes: tuple[str, ...]
    row_counts: Mapping[str, int]
    system_columns: Mapping[str, Mapping[str, str]]
    schema_fingerprint: str
    seed_fingerprint: str

    def as_dict(self) -> dict[str, object]:
        """Return only metadata safe for a receipt, log or handoff."""
        return {
            "profile": self.profile,
            "kind": "synthetic",
            "target": self.target,
            "business_keys": list(self.business_keys),
            "tenants": list(self.tenants),
            "scopes": list(self.scopes),
            "row_counts": dict(self.row_counts),
            "system_columns": {
                name: dict(columns) for name, columns in self.system_columns.items()
            },
            "schema_fingerprint": self.schema_fingerprint,
            "seed_fingerprint": self.seed_fingerprint,
        }

    def as_json(self) -> str:
        """One deterministic line for the operator console."""
        return json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))


def _physical(columns: Mapping[str, str] | None, field: str) -> str:
    return field if columns is None else columns[field]


def _columns(columns: Mapping[str, str] | None, fields: tuple[str, ...]) -> _Columns:
    return _Columns(
        insert=tuple(_physical(columns, field) for field in fields),
        key=_physical(columns, "id"),
        tenant=_physical(columns, "tenant"),
        scope=_physical(columns, "scope"),
        version=_physical(columns, "version"),
    )


def _layout(binding: Binding) -> _Layout:
    """Select a published conformance DDL and its declared-to-physical map."""
    from conformance.field_fixture import BUDGET_FIELDS, FIELD_SCHEMA, ORDER_FIELDS
    from conformance.fixtures import SCHEMA

    if binding == "declared":
        order_columns = {field: field for field in _ORDER_FIELDS}
        budget_columns = {field: field for field in _BUDGET_FIELDS}
        return _Layout(
            profile="sqlite-file/declared",
            schema=SCHEMA,
            order_table="purchase_orders",
            budget_table="budgets",
            ledger_table="request_ledger",
            order=_columns(None, _ORDER_FIELDS),
            budget=_columns(None, _BUDGET_FIELDS),
            order_columns=order_columns,
            budget_columns=budget_columns,
        )
    if binding == "field":
        return _Layout(
            profile="sqlite-file/field",
            schema=FIELD_SCHEMA,
            order_table=ORDER_FIELDS.table,
            budget_table=BUDGET_FIELDS.table,
            ledger_table="ledger_entry",
            order=_columns(ORDER_FIELDS.fields, _ORDER_FIELDS),
            budget=_columns(BUDGET_FIELDS.fields, _BUDGET_FIELDS),
            order_columns=dict(ORDER_FIELDS.fields),
            budget_columns=dict(BUDGET_FIELDS.fields),
        )
    raise FixturePrepError("unknown fixture binding; expected declared or field.")


def _resolve_target(target: object, workspace: Path) -> tuple[Path, str]:
    """Require a new relative .sqlite3 file under the isolated fixture area."""
    if not isinstance(target, str) or not target.strip() or "\x00" in target:
        raise FixturePrepError("a fixture target must be an explicit relative path.")
    path = Path(target)
    if (
        path.is_absolute()
        or path.drive
        or (len(target) > 1 and target[1] == ":")
        or ".." in path.parts
        or path.suffix.lower() != ".sqlite3"
    ):
        raise FixturePrepError("a fixture target must be a relative path inside the fixture area.")
    base = Path(workspace).resolve()
    root = (base / FIXTURE_ROOT).resolve()
    integration = (base / INTEGRATION_ROOT).resolve()
    if not root.is_relative_to(base) or root.is_relative_to(integration):
        raise FixturePrepError("the workspace fixture area is not isolated.")
    resolved = (base / path).resolve()
    if (
        not resolved.is_relative_to(root)
        or resolved == root
        or resolved.is_relative_to(integration)
    ):
        raise FixturePrepError("a fixture target must be a new file under the fixture area.")
    if resolved.exists() or resolved.is_symlink():
        raise FixturePrepError("a fixture target already exists; refusing to overwrite it.")
    return resolved, target


def _seed(database: Path, layout: _Layout) -> None:
    """Apply the conformance DDL and seed rows to a freshly reserved file."""
    from conformance.fixtures import BUDGETS, ORDERS

    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(layout.schema)
        connection.executemany(
            f"INSERT INTO {layout.order_table} "
            f"({', '.join(layout.order.insert)}) VALUES (?, ?, ?, ?, ?, ?, ?)",
            tuple(
                (
                    row.key,
                    row.tenant,
                    row.scope,
                    row.status,
                    row.approved_amount,
                    row.created_at,
                    row.version,
                )
                for row in ORDERS
            ),
        )
        connection.executemany(
            f"INSERT INTO {layout.budget_table} "
            f"({', '.join(layout.budget.insert)}) VALUES (?, ?, ?, ?, ?, ?)",
            tuple(
                (row.key, row.tenant, row.scope, row.ceiling, row.reserved, row.version)
                for row in BUDGETS
            ),
        )
        connection.commit()


def _fingerprints(layout: _Layout) -> tuple[str, str]:
    """Fingerprint the published DDL and ordered seed rows, never credentials."""
    from conformance.fixtures import BUDGETS, ORDERS

    canonical_seed = json.dumps(
        tuple(
            (
                "purchase_order",
                row.key,
                row.tenant,
                row.scope,
                row.status,
                row.approved_amount,
                row.created_at,
                row.version,
            )
            for row in ORDERS
        )
        + tuple(
            ("budget", row.key, row.tenant, row.scope, row.ceiling, row.reserved, row.version)
            for row in BUDGETS
        ),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    schema = hashlib.sha256(layout.schema.encode("utf-8")).hexdigest()
    seed = hashlib.sha256(canonical_seed.encode("utf-8")).hexdigest()
    return schema, seed


def _verify(database: Path, request: FixtureRequest, layout: _Layout) -> dict[str, int]:
    """Read the result through a fresh read-only connection before publishing it."""
    from conformance.fixtures import BUDGETS, ORDERS, seed_shape

    if request.binding == "field":
        from conformance.field_fixture import FIELD_MAPS
        from conformance.fieldmap import validate_schema

        validate_schema(database, FIELD_MAPS)

    uri = database.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        counts: dict[str, int] = {}
        for table, seeds, columns in (
            (layout.order_table, ORDERS, layout.order),
            (layout.budget_table, BUDGETS, layout.budget),
        ):
            rows = connection.execute(
                f"SELECT {columns.key} AS k, {columns.tenant} AS t, "
                f"{columns.scope} AS s, {columns.version} AS v FROM {table}"
            ).fetchall()
            expected = Counter((row.key, row.tenant) for row in seeds)
            observed = Counter((str(row["k"]), str(row["t"])) for row in rows)
            if expected != observed:
                raise FixturePrepError(
                    f"seeded rows for {table} do not match the fixture contract."
                )
            by_identity = {(row.key, row.tenant): row for row in seeds}
            for row in rows:
                seed = by_identity[(str(row["k"]), str(row["t"]))]
                if type(row["s"]) is not str or type(row["v"]) is not int:
                    raise FixturePrepError(
                        f"seeded scope or revision has the wrong type in {table}."
                    )
                if row["s"] != seed.scope or row["v"] != seed.version:
                    raise FixturePrepError(f"seeded scope or revision drifted in {table}.")
            counts[table] = len(rows)
        found = connection.execute(f"SELECT COUNT(*) FROM {layout.ledger_table}").fetchone()
        if found is None or int(found[0]) != 0:
            raise FixturePrepError("the fixture ledger is not empty.")
        counts[layout.ledger_table] = 0
    shape = seed_shape()
    if not shape.tenants or not shape.scopes:
        raise FixturePrepError("the fixture shape has no tenant or scope.")
    return counts


def _remove_created(target: Path, preexisting: frozenset[Path]) -> None:
    """Remove only the file and sidecars this attempt created."""
    candidates = (target, *(target.with_name(target.name + suffix) for suffix in _SIDECARS))
    for candidate in candidates:
        if candidate in preexisting:
            continue
        with suppress(OSError):
            if candidate.exists():
                candidate.unlink()


def prepare_fixture(request: FixtureRequest, *, workspace: Path | None = None) -> FixtureReceipt:
    """Create and verify one synthetic business fixture; never overwrite data."""
    base = Path.cwd() if workspace is None else Path(workspace)
    target, relative = _resolve_target(request.target, base)
    target.parent.mkdir(parents=True, exist_ok=True)
    layout = _layout(request.binding)
    preexisting = frozenset(
        path
        for path in (target.with_name(target.name + suffix) for suffix in _SIDECARS)
        if path.exists()
    )
    created = False
    try:
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        created = True
        _seed(target, layout)
        counts = _verify(target, request, layout)
        schema_fingerprint, seed_fingerprint = _fingerprints(layout)
    except FileExistsError as error:
        raise FixturePrepError(
            "a fixture target already exists; refusing to overwrite it."
        ) from error
    except FixturePrepError:
        if created:
            _remove_created(target, preexisting)
        raise
    except (OSError, sqlite3.Error, ImportError, KeyError) as error:
        if created:
            _remove_created(target, preexisting)
        raise FixturePrepError(f"fixture seeding failed: {type(error).__name__}") from error
    from conformance.fixtures import BUDGETS, ORDERS, seed_shape

    shape = seed_shape()
    keys = tuple(sorted({row.key for row in (*ORDERS, *BUDGETS)}))
    return FixtureReceipt(
        profile=layout.profile,
        target=relative,
        business_keys=keys,
        tenants=shape.tenants,
        scopes=shape.scopes,
        row_counts=counts,
        system_columns={
            "purchase_orders": layout.order_columns,
            "budgets": layout.budget_columns,
        },
        schema_fingerprint=schema_fingerprint,
        seed_fingerprint=seed_fingerprint,
    )


__all__ = ["BINDINGS", "FixturePrepError", "FixtureReceipt", "FixtureRequest", "prepare_fixture"]
