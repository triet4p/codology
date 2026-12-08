"""Non-interactive host-side probe for exact Link-to-SQLite binding.

The caller selects one declared domain, one physical layout and one probe
vector. The report contains only logical definitions, digests and booleans;
physical names, cursors, handles and credentials are never emitted.
"""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import argparse
import dataclasses
import hashlib
import json
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Protocol, cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from codology import DefinitionKey  # noqa: E402
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.errors import CodologyError  # noqa: E402
from codology.host.read.governed_read import GovernedReader  # noqa: E402
from codology.host.read.link import HostLinkReadToolset  # noqa: E402
from codology.read.link_graph import BoundLinkGraph  # noqa: E402
from codology.read.mapping import ResourceBinding  # noqa: E402
from conformance.links import prove_link_mapping  # noqa: E402
from examples.governed_read import consumer, mapping, model, wiring  # noqa: E402
from examples.governed_read.model import DomainSpec  # noqa: E402


class _Page(Protocol):
    """The minimal page surface shared by host and consumer read results."""

    @property
    def rows(self) -> Sequence[object]: ...

    @property
    def count(self) -> int | None: ...


class _Row(Protocol):
    """One projected row in a read page."""

    @property
    def key(self) -> str: ...

    @property
    def fields(self) -> Mapping[str, object]: ...


VECTORS = (
    "bound_page",
    "bad_fk_binding",
    "bad_fk_schema",
    "foreign_proof",
    "schema_drift",
    "endpoint_version",
)


def _digest(document: object) -> str:
    payload = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def _definition(definition: DefinitionKey) -> list[str]:
    return [definition.identity, definition.version]


def _mapping_document(bindings: Sequence[ResourceBinding]) -> object:
    return [
        [
            binding.identity,
            binding.version,
            binding.table,
            binding.key_column,
            binding.version_column,
            binding.tenant_column,
            binding.scope_column,
            list(binding.columns),
            [
                [
                    link.name,
                    link.target.identity,
                    link.target.version,
                    link.traversal,
                    link.foreign_key,
                    link.unique_target,
                    link.foreign_key_side,
                ]
                for link in binding.links
            ],
        ]
        for binding in sorted(bindings, key=lambda item: (item.identity, item.version))
    ]


def _graph_document(graph: BoundLinkGraph) -> dict[str, object]:
    resources = [
        {
            "definition": _definition(definition),
            "owner": resource.owner,
            "exported": resource.exported,
            "tenant_and_scope_mapped": (
                resource.tenant_column is not None and resource.scope_column is not None
            ),
        }
        for definition, resource in sorted(
            graph.resources.items(), key=lambda item: (item[0].identity, item[0].version)
        )
    ]
    edges = [
        {
            "source": _definition(edge.source),
            "name": edge.name,
            "target": _definition(edge.target),
            "cardinality": edge.cardinality,
            "optionality": edge.optionality,
            "visibility": edge.visibility,
            "foreign_key_side": edge.foreign_key_side,
            "unique_target": edge.unique_target,
        }
        for edge in graph.edges
    ]
    return {"resources": resources, "edges": edges}


def _first_fk(graph: BoundLinkGraph, bindings: Sequence[ResourceBinding]) -> tuple[str, str]:
    """Return the physical table and column that carry the first route FK."""
    edge = graph.edges[0]
    by_identity = {binding.identity: binding for binding in bindings}
    owner = edge.source if edge.foreign_key_side == "source" else edge.target
    binding = by_identity[owner.identity]
    assert binding.version == owner.version
    return binding.table, edge.foreign_key


def _rename_fk(database: Path, graph: BoundLinkGraph, bindings: Sequence[ResourceBinding]) -> None:
    table, column = _first_fk(graph, bindings)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(f'ALTER TABLE "{table}" RENAME COLUMN "{column}" TO "{column}_drift"')
        connection.commit()


def _page_document(page: _Page) -> dict[str, object] | None:
    return {
        "count": page.count,
        "rows": [
            {"key": row.key, "fields": dict(row.fields)} for row in cast(Sequence[_Row], page.rows)
        ],
    }


def _safe_read(
    reader: GovernedReader,
    source: DefinitionKey,
    *,
    links: Sequence[str] | None = None,
    target: DefinitionKey | None = None,
) -> dict[str, object] | None:
    try:
        page = reader.read(source, links=links, target=target, limit=10, count=True, cursor=None)
    except CodologyError:
        return None
    return _page_document(page)


def _foreign_reader(
    host: wiring.ExampleHost, bindings: Sequence[ResourceBinding], database: Path
) -> GovernedReader:
    """Bind the host session to a wheel adapter holding another file's proof."""
    foreign_proof = prove_link_mapping(host.spec.declarations, bindings, database)
    provider = SQLiteProvider(host.database, model.SESSION, bindings)
    adapter = SQLiteLinkRouteAdapter(provider, foreign_proof)
    contract = host.link_tools._contract
    patched = dataclasses.replace(contract, adapter=adapter)
    toolset = HostLinkReadToolset(patched)
    toolset.bind(host.session, child=wiring.CHILD, channel=wiring.CHANNEL, policy=host.policy)
    return GovernedReader(toolset, host.grants)


def probe(spec: DomainSpec, layout: str, vector: str, root: Path) -> dict[str, object]:
    """Run one probe in an already-installed candidate, using the host wiring."""
    root.mkdir(parents=True, exist_ok=False)
    host = wiring.build(root / "host", spec, layout=layout)
    bindings = mapping.bindings_for(spec, layout)
    proof = prove_link_mapping(spec.declarations, bindings, host.database)
    provider = SQLiteProvider(host.database, model.SESSION, bindings)
    graph = proof.graph
    reader_host = consumer.GovernedReadConsumer(host)

    result: dict[str, object] = {"domain": spec.name, "layout": layout, "vector": vector}
    if vector == "bound_page":
        explicit = reader_host.read(spec.source, links=spec.links, count=True)
        discovered = reader_host.read(spec.source, target=spec.target, count=True)
        resolved = reader_host.resolve(spec.target, explicit.rows[0].handle)
        result.update(
            {
                "graph": _graph_document(graph),
                "mapping_digest": _digest(_mapping_document(bindings)),
                "proof": {
                    "ddl_digest": proof.ddl_digest,
                    "edge_count": len(proof.graph.edges),
                    "edges_bind_file": all(proof.binds(provider, edge) for edge in graph.edges),
                },
                "explicit": _page_document(explicit),
                "discovered": _page_document(discovered),
                "resolved": {"key": resolved.key, "fields": dict(resolved.fields)},
            }
        )
        return result

    if vector == "bad_fk_binding":
        broken = tuple(
            dataclasses.replace(
                binding,
                links=tuple(
                    dataclasses.replace(link, foreign_key="unmapped_reference")
                    for link in binding.links
                ),
            )
            if binding.identity == spec.source.identity
            else binding
            for binding in bindings
        )
        try:
            prove_link_mapping(spec.declarations, broken, host.database)
            bound = True
        except (ValueError, TypeError):
            bound = False
        result.update({"preflight_bound": bound, "page_returned": False})
        return result

    if vector == "bad_fk_schema":
        altered = mapping.build_database(root / "altered", spec, layout)
        _rename_fk(altered, graph, bindings)
        try:
            prove_link_mapping(spec.declarations, bindings, altered)
            bound = True
        except (ValueError, TypeError):
            bound = False
        result.update({"preflight_bound": bound, "fk_drift_injected": True, "page_returned": False})
        return result

    if vector == "foreign_proof":
        other = mapping.build_database(root / "other", spec, layout)
        reader = _foreign_reader(host, bindings, other)
        page = _safe_read(reader, spec.source, links=spec.links)
        result.update({"proof_from_other_file": True, "page": page})
        return result

    if vector == "schema_drift":
        _rename_fk(host.database, graph, bindings)
        page = _safe_read(host.reader, spec.source, links=spec.links)
        result.update({"fk_drift_injected": True, "page": page})
        return result

    if vector == "endpoint_version":
        wrong_source = DefinitionKey(spec.source.identity, "0.0.0")
        wrong_target = DefinitionKey(spec.target.identity, "0.0.0")
        source_page = _safe_read(host.reader, wrong_source, links=spec.links)
        target_page = _safe_read(host.reader, spec.source, target=wrong_target)
        result.update(
            {
                "wrong_source_page": source_page,
                "wrong_target_page": target_page,
            }
        )
        return result

    raise ValueError("unknown probe vector")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", choices=tuple(model.DOMAINS), required=True)
    parser.add_argument("--layout", choices=("primary", "remapped"), required=True)
    parser.add_argument("--vector", choices=VECTORS, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    arguments = parser.parse_args()
    report = probe(
        model.DOMAINS[arguments.domain], arguments.layout, arguments.vector, arguments.root
    )
    arguments.report.parent.mkdir(parents=True, exist_ok=True)
    arguments.report.write_text(
        json.dumps(report, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
