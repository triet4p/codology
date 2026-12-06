"""File-backed SQLite fixtures for bounded multi-hop Link route evidence."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from codology.adapters.value_codec import StorageProfile, ValueCodec
from codology.declarations import Link, Module, ObjectType
from codology.model.linking import LinkedDeclarations, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey
from codology.model.value_types import LogicalType
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from codology.read.schema import FieldSpec, LogicalSchema

ROUTE_SESSION = "sqlite:link-routes"
ROUTE_SOURCE_KEY = DefinitionKey("conformance.route_source", "1.0.0")
ROUTE_MIDDLE_KEY = DefinitionKey("conformance.route_middle", "1.0.0")
ROUTE_TARGET_KEY = DefinitionKey("conformance.route_target", "1.0.0")
ROUTE_TENANT = "tenant-route"
ROUTE_SCOPE = "scope-route"


class RouteSource(ObjectType):
    """One source whose declared children are stored on the target endpoint."""

    identity = ROUTE_SOURCE_KEY.identity
    version = ROUTE_SOURCE_KEY.version
    label: str
    children = Link["conformance.route_middle", "many", "navigable", "optional"]


class RouteMiddle(ObjectType):
    """A fan-out member with an optional source-side target reference."""

    identity = ROUTE_MIDDLE_KEY.identity
    version = ROUTE_MIDDLE_KEY.version
    label: str
    target = Link["conformance.route_target", "one", "navigable", "optional"]
    back = Link["conformance.route_source", "one", "navigable", "required"]


class RouteTarget(ObjectType):
    """The distinct target object returned after all route hops authorize."""

    identity = ROUTE_TARGET_KEY.identity
    version = ROUTE_TARGET_KEY.version
    label: str
    rank: int
    effective: date


class RouteSourceModule(Module):
    identity = "conformance.route_source_module"
    version = "1.0.0"
    exports = (RouteSource,)


class RouteMiddleModule(Module):
    identity = "conformance.route_middle_module"
    version = "1.0.0"
    exports = (RouteMiddle,)


class RouteTargetModule(Module):
    identity = "conformance.route_target_module"
    version = "1.0.0"
    exports = (RouteTarget,)


ROUTE_SCHEMA = """
CREATE TABLE route_sources (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE route_targets (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    rank INTEGER NOT NULL,
    effective INTEGER NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE route_middles (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    target_id TEXT,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, source_id) REFERENCES route_sources (tenant, id),
    FOREIGN KEY (tenant, target_id) REFERENCES route_targets (tenant, id)
);
CREATE TABLE request_ledger (
    tenant TEXT NOT NULL,
    principal TEXT NOT NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    action_version TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);
CREATE TABLE outbox (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
"""

ROUTE_SOURCE_BINDING = ResourceBinding(
    ROUTE_SOURCE_KEY.identity,
    ROUTE_SOURCE_KEY.version,
    "route_sources",
    ("label",),
    tenant_column="tenant",
    scope_column="scope",
    links=(
        LinkBinding(
            "children",
            ROUTE_MIDDLE_KEY,
            "navigable",
            "source_id",
            foreign_key_side="target",
        ),
    ),
)
ROUTE_MIDDLE_BINDING = ResourceBinding(
    ROUTE_MIDDLE_KEY.identity,
    ROUTE_MIDDLE_KEY.version,
    "route_middles",
    ("label", "source_id", "target_id"),
    tenant_column="tenant",
    scope_column="scope",
    links=(
        LinkBinding("target", ROUTE_TARGET_KEY, "navigable", "target_id"),
        LinkBinding("back", ROUTE_SOURCE_KEY, "navigable", "source_id"),
    ),
)
ROUTE_TARGET_BINDING = ResourceBinding(
    ROUTE_TARGET_KEY.identity,
    ROUTE_TARGET_KEY.version,
    "route_targets",
    ("label", "rank", "effective"),
    tenant_column="tenant",
    scope_column="scope",
)
ROUTE_BINDINGS: tuple[ResourceBinding, ...] = (
    ROUTE_SOURCE_BINDING,
    ROUTE_MIDDLE_BINDING,
    ROUTE_TARGET_BINDING,
)


def route_declarations() -> LinkedDeclarations:
    """Link the three exact, exported fixture definitions through public declarations."""
    return link(
        load(
            ModuleDeclarations(RouteSourceModule, (RouteSource,)),
            ModuleDeclarations(RouteMiddleModule, (RouteMiddle,)),
            ModuleDeclarations(RouteTargetModule, (RouteTarget,)),
        )
    )


ROUTE_TARGET_DAYS = {
    "C-1": (date(2024, 1, 10) - date(1970, 1, 1)).days,
    "C-2": (date(2023, 12, 1) - date(1970, 1, 1)).days,
}


def route_target_codec() -> ValueCodec:
    """Bind the target's exact logical fields to their pinned SQLite storage."""
    schema = LogicalSchema(
        ROUTE_TARGET_KEY,
        RouteTarget,
        {
            "label": FieldSpec(lambda value: type(value) is str),
            "rank": FieldSpec(lambda value: type(value) is int),
            "effective": FieldSpec(lambda value: type(value) is date),
        },
    )
    return ValueCodec.bind(
        schema,
        types={
            "label": LogicalType.TEXT,
            "rank": LogicalType.INTEGER,
            "effective": LogicalType.DATE,
        },
        columns={"label": "label", "rank": "rank", "effective": "effective"},
        table="route_targets",
        storage=StorageProfile.SQLITE,
    )


def build_route_database(path: Path) -> Path:
    """Create the real, constrained SQLite route fixture at a fresh path."""
    database = Path(path)
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        raise FileExistsError("the route fixture destination must be new.")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(ROUTE_SCHEMA)
        connection.executemany(
            "INSERT INTO route_sources VALUES (?, ?, ?, ?, ?)",
            (
                ("A-1", ROUTE_TENANT, ROUTE_SCOPE, "source-one", 1),
                ("A-2", ROUTE_TENANT, ROUTE_SCOPE, "source-two", 1),
            ),
        )
        connection.executemany(
            "INSERT INTO route_targets VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                (
                    "C-1",
                    ROUTE_TENANT,
                    ROUTE_SCOPE,
                    "shared-target",
                    2,
                    ROUTE_TARGET_DAYS["C-1"],
                    1,
                ),
                (
                    "C-2",
                    ROUTE_TENANT,
                    ROUTE_SCOPE,
                    "second-target",
                    1,
                    ROUTE_TARGET_DAYS["C-2"],
                    1,
                ),
            ),
        )
        connection.executemany(
            "INSERT INTO route_middles VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                ("B-1", ROUTE_TENANT, ROUTE_SCOPE, "branch-one", 1, "A-1", "C-1"),
                ("B-2", ROUTE_TENANT, ROUTE_SCOPE, "branch-two", 1, "A-1", "C-1"),
                ("B-3", ROUTE_TENANT, ROUTE_SCOPE, "branch-three", 1, "A-1", "C-2"),
                ("B-4", ROUTE_TENANT, ROUTE_SCOPE, "optional-target-absent", 1, "A-1", None),
            ),
        )
        connection.commit()
    return database


@dataclass(frozen=True, slots=True)
class RouteObserver:
    """Read fixture state via fresh connections independent of route execution."""

    database: Path

    def snapshot(self) -> Mapping[str, tuple[tuple[object, ...], ...]]:
        tables = ("route_sources", "route_middles", "route_targets", "request_ledger", "outbox")
        result: dict[str, tuple[tuple[object, ...], ...]] = {}
        with closing(sqlite3.connect(self.database)) as connection:
            for table in tables:
                rows = connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                result[table] = tuple(tuple(row) for row in rows)
        return result


__all__ = [
    "ROUTE_BINDINGS",
    "ROUTE_MIDDLE_KEY",
    "ROUTE_SCHEMA",
    "ROUTE_SCOPE",
    "ROUTE_SESSION",
    "ROUTE_SOURCE_KEY",
    "ROUTE_TARGET_DAYS",
    "ROUTE_TARGET_KEY",
    "ROUTE_TENANT",
    "RouteMiddle",
    "RouteObserver",
    "RouteSource",
    "RouteTarget",
    "build_route_database",
    "route_declarations",
    "route_target_codec",
]
