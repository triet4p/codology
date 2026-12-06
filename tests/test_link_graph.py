"""Versioned Link binding, explicit optionality and directed graph behavior."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from codology.declarations import Declaration, Link, Module, ObjectType
from codology.model.linking import NotExported, link
from codology.model.loading import ModuleDeclarations, load
from codology.model.snapshot import DefinitionKey
from codology.read.link_graph import LinkMappingDrift, bind_link_graph
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding
from conformance.links import validate_link_bindings

_NODE_A = DefinitionKey("graph.node_a", "1.0.0")
_NODE_B = DefinitionKey("graph.node_b", "1.0.0")
_NODE_C = DefinitionKey("graph.node_c", "1.0.0")


class NodeA(ObjectType):
    identity = _NODE_A.identity
    version = _NODE_A.version
    primary = Link["graph.node_b", "one", "navigable", "optional"]
    private = Link["graph.node_b", "one", "internal", "optional"]


class NodeB(ObjectType):
    identity = _NODE_B.identity
    version = _NODE_B.version
    next = Link["graph.node_c", "one", "navigable", "required"]


class NodeC(ObjectType):
    identity = _NODE_C.identity
    version = _NODE_C.version
    label: str


class GraphModule(Module):
    identity = "graph"
    version = "1.0.0"
    exports = (NodeA, NodeB, NodeC)


_GRAPH_SCHEMA = """
CREATE TABLE node_c (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    label TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id)
);
CREATE TABLE node_b (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    next_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, next_id) REFERENCES node_c (tenant, id)
);
CREATE TABLE node_a (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL,
    scope TEXT NOT NULL,
    primary_id TEXT,
    private_id TEXT,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, primary_id) REFERENCES node_b (tenant, id),
    FOREIGN KEY (tenant, private_id) REFERENCES node_b (tenant, id)
);
"""

_GRAPH_BINDINGS = (
    ResourceBinding(
        _NODE_A.identity,
        _NODE_A.version,
        "node_a",
        ("primary_id", "private_id"),
        tenant_column="tenant",
        scope_column="scope",
        links=(
            LinkBinding("primary", _NODE_B, "navigable", "primary_id"),
            LinkBinding("private", _NODE_B, "internal", "private_id"),
        ),
    ),
    ResourceBinding(
        _NODE_B.identity,
        _NODE_B.version,
        "node_b",
        ("next_id",),
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("next", _NODE_C, "navigable", "next_id"),),
    ),
    ResourceBinding(
        _NODE_C.identity,
        _NODE_C.version,
        "node_c",
        ("label",),
        tenant_column="tenant",
        scope_column="scope",
    ),
)


def _linked_graph():
    return link(load(ModuleDeclarations(GraphModule, (NodeA, NodeB, NodeC))))


def _database(path: Path, schema: str = _GRAPH_SCHEMA) -> Path:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(schema)
    return path


def test_schema_foreign_key_does_not_create_an_undeclared_edge(tmp_path: Path) -> None:
    schema = _GRAPH_SCHEMA.replace(
        "    private_id TEXT,\n    version INTEGER NOT NULL,",
        "    private_id TEXT,\n    ghost_id TEXT,\n    version INTEGER NOT NULL,",
    ).replace(
        "    FOREIGN KEY (tenant, private_id) REFERENCES node_b (tenant, id)\n);",
        "    FOREIGN KEY (tenant, private_id) REFERENCES node_b (tenant, id),\n"
        "    FOREIGN KEY (tenant, ghost_id) REFERENCES node_c (tenant, id)\n);",
    )
    database = _database(tmp_path / "unbound-fk.sqlite3", schema)
    graph = validate_link_bindings(_linked_graph(), _GRAPH_BINDINGS, database)

    assert tuple((edge.source, edge.name, edge.target) for edge in graph.edges) == (
        (_NODE_A, "primary", _NODE_B),
        (_NODE_A, "private", _NODE_B),
        (_NODE_B, "next", _NODE_C),
    )


def test_link_graph_binds_multiple_directed_hops_to_exact_versions(tmp_path: Path) -> None:
    database = _database(tmp_path / "links.sqlite3")
    graph = validate_link_bindings(_linked_graph(), _GRAPH_BINDINGS, database)

    assert tuple((edge.source, edge.name, edge.target) for edge in graph.edges) == (
        (_NODE_A, "primary", _NODE_B),
        (_NODE_A, "private", _NODE_B),
        (_NODE_B, "next", _NODE_C),
    )
    assert graph.outgoing(_NODE_A) == graph.edges[:2]
    assert graph.outgoing(_NODE_B) == graph.edges[2:]
    assert graph.outgoing(_NODE_C) == ()
    assert graph.outgoing(DefinitionKey(_NODE_A.identity, "2.0.0")) == ()
    assert graph.resources[_NODE_B].exported
    assert graph.edges[0].cardinality == "one"
    assert graph.edges[0].optionality == "optional"
    assert graph.edges[0].visibility == "navigable"
    assert graph.edges[0].foreign_key == "primary_id"
    assert graph.edges[1].visibility == "internal"
    assert graph.edges[2].optionality == "required"
    assert graph.edges[2].unique_target is False


def test_foreign_key_does_not_create_an_undeclared_inverse(tmp_path: Path) -> None:
    database = _database(tmp_path / "inverse.sqlite3")
    graph = validate_link_bindings(_linked_graph(), _GRAPH_BINDINGS, database)

    assert graph.outgoing(_NODE_C) == ()
    assert all(edge.source != _NODE_C for edge in graph.edges)


def test_target_without_unique_tenant_key_is_refused(tmp_path: Path) -> None:
    schema = _GRAPH_SCHEMA.replace(
        "    PRIMARY KEY (tenant, id)\n);\nCREATE TABLE node_b",
        "    PRIMARY KEY (id)\n);\nCREATE TABLE node_b",
    )
    database = _database(tmp_path / "weak-target-key.sqlite3", schema)

    with pytest.raises(LinkMappingDrift, match="unique"):
        validate_link_bindings(_linked_graph(), _GRAPH_BINDINGS, database)


def test_link_legacy_syntax_remains_static_but_cannot_bind_implicit_optionality() -> None:
    class LegacyTarget(ObjectType):
        identity = "legacy.target"
        version = "1.0.0"
        label: str

    class LegacySource(ObjectType):
        identity = "legacy.source"
        version = "1.0.0"
        target = Link["legacy.target", "one", "navigable"]

    class LegacyModule(Module):
        identity = "legacy"
        version = "1.0.0"
        exports = (LegacySource, LegacyTarget)

    assert LegacySource.links["target"].optionality is None
    with pytest.raises(LinkMappingDrift, match="must declare optionality"):
        bind_link_graph(
            link(load(ModuleDeclarations(LegacyModule, (LegacySource, LegacyTarget)))),
            (
                ResourceBinding(
                    "legacy.source",
                    "1.0.0",
                    "legacy_sources",
                    ("target_id",),
                    tenant_column="tenant",
                    scope_column="scope",
                    links=(
                        LinkBinding(
                            "target",
                            DefinitionKey("legacy.target", "1.0.0"),
                            "navigable",
                            "target_id",
                        ),
                    ),
                ),
                ResourceBinding(
                    "legacy.target",
                    "1.0.0",
                    "legacy_targets",
                    ("label",),
                    tenant_column="tenant",
                    scope_column="scope",
                ),
            ),
        )


def test_cross_module_link_to_unexported_target_is_refused_even_when_internal() -> None:
    class PrivateTarget(ObjectType):
        identity = "private.target"
        version = "1.0.0"

    class Source(ObjectType):
        identity = "public.source"
        version = "1.0.0"
        target = Link["private.target", "one", "internal", "optional"]

    class PrivateModule(Module):
        identity = "private"
        version = "1.0.0"
        exports: tuple[type[Declaration], ...] = ()

    class PublicModule(Module):
        identity = "public"
        version = "1.0.0"
        exports = (Source,)

    with pytest.raises(NotExported):
        link(
            load(
                ModuleDeclarations(PublicModule, (Source,)),
                ModuleDeclarations(PrivateModule, (PrivateTarget,)),
            )
        )


def test_source_foreign_key_cannot_bind_many_cardinality() -> None:
    class Target(ObjectType):
        identity = "many.target"
        version = "1.0.0"
        label: str

    class Source(ObjectType):
        identity = "many.source"
        version = "1.0.0"
        targets = Link["many.target", "many", "navigable", "optional"]

    class ManyModule(Module):
        identity = "many"
        version = "1.0.0"
        exports = (Source, Target)

    with pytest.raises(LinkMappingDrift, match="only supports cardinality 'one'"):
        bind_link_graph(
            link(load(ModuleDeclarations(ManyModule, (Source, Target)))),
            (
                ResourceBinding(
                    "many.source",
                    "1.0.0",
                    "many_sources",
                    ("target_id",),
                    tenant_column="tenant",
                    scope_column="scope",
                    links=(
                        LinkBinding(
                            "targets",
                            DefinitionKey("many.target", "1.0.0"),
                            "navigable",
                            "target_id",
                        ),
                    ),
                ),
                ResourceBinding(
                    "many.target",
                    "1.0.0",
                    "many_targets",
                    ("label",),
                    tenant_column="tenant",
                    scope_column="scope",
                ),
            ),
        )


@pytest.mark.parametrize(
    "schema, reason",
    [
        (_GRAPH_SCHEMA.replace("scope TEXT NOT NULL", "scope TEXT", 1), "scope"),
        (_GRAPH_SCHEMA.replace("primary_id TEXT,", "primary_id TEXT NOT NULL,"), "optionality"),
        (_GRAPH_SCHEMA.replace("next_id TEXT NOT NULL", "next_id TEXT"), "optionality"),
        (_GRAPH_SCHEMA.replace("PRIMARY KEY (tenant, id)", "PRIMARY KEY (id)"), "unique"),
    ],
)
def test_sqlite_preflight_refuses_weak_link_schema(
    tmp_path: Path, schema: str, reason: str
) -> None:
    database = _database(tmp_path / f"weak-{reason}.sqlite3", schema)

    with pytest.raises(LinkMappingDrift, match=reason):
        validate_link_bindings(_linked_graph(), _GRAPH_BINDINGS, database)
