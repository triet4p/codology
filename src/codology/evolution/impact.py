"""Cycle-safe dependency impact over declared structural and behavior IR edges.

Impact is computed only from exact IR references: Link targets, Interface and
Composition edges, field value references, and Function/Action/Effect child
pins. A reverse dependency walk from changed definitions yields directly and
transitively affected definitions together with ordered edge paths back to a
change. Consumers outside the declared graph are never inferred.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Protocol, cast

from codology.evolution.behavioral import diff_behavior
from codology.evolution.behavioral_model import BEHAVIOR_EXTENSION, BehavioralDelta
from codology.evolution.diff import DEFINITION_SECTIONS, DeclaredRevision, pair_revisions
from codology.evolution.report import (
    AffectedDefinition,
    DependencyImpact,
    Diagnostic,
    DiffReport,
    ExternalConsumerState,
    ImpactEdge,
    ImpactPath,
    PairingKey,
)
from codology.evolution.structural import (
    StructuralDelta,
    as_array,
    as_mapping,
    as_text,
    escape_pointer,
)
from codology.evolution.structural_compare import diff_structure
from codology.model.structural_ir_export import canonical_structural_ir_bytes

_STRUCTURE_KINDS: dict[str, str] = {
    "objectTypes": "ObjectType",
    "values": "Value",
    "interfaces": "Interface",
    "compositions": "Composition",
}
_KIND_SECTIONS: dict[str, str] = {kind: section for section, kind in _STRUCTURE_KINDS.items()}
_BEHAVIOR_KINDS: dict[str, str] = {
    "functions": "Function",
    "actions": "Action",
    "effects": "Effect",
}
_BEHAVIOR_SECTIONS: dict[str, str] = {kind: section for section, kind in _BEHAVIOR_KINDS.items()}
_BEHAVIOR_POINTER: str = f"/extensions/{escape_pointer(BEHAVIOR_EXTENSION)}"
_UNKNOWN_REASON = (
    "External consumers beyond the declared IR graph are unknown; empty lists in diagnostic "
    "fields are not verified absence. Handler bodies and runtime behavior remain undetermined."
)
_VERIFIED_REASON = (
    "External consumers beyond the declared IR graph were explicitly verified empty by the "
    "caller; graph impact covers declared IR edges only."
)


class _Serializable(Protocol):
    def to_dict(self) -> dict[str, object]: ...


def _canonical_order[T: _Serializable](items: Iterable[T]) -> tuple[T, ...]:
    return tuple(
        sorted(items, key=lambda item: canonical_structural_ir_bytes({"v": item.to_dict()}))
    )


@dataclass(frozen=True, slots=True)
class DependencyGraph:
    """Exact declared IR dependency edges and unresolved reference pointers."""

    edges: tuple[ImpactEdge, ...]
    definitions: frozenset[PairingKey]
    unresolved: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "edges", _canonical_order(self.edges))
        object.__setattr__(self, "definitions", frozenset(self.definitions))
        object.__setattr__(self, "unresolved", tuple(sorted(set(self.unresolved))))


@dataclass(frozen=True, slots=True)
class DependencyImpactResult:
    """Computed graph impact together with the merged canonical diff report."""

    impact: DependencyImpact
    report: DiffReport


class _GraphBuilder:
    """Read real IR definitions and their exact declared child references."""

    def __init__(self, document: Mapping[str, object]) -> None:
        self.document = document
        self.definitions: dict[PairingKey, Mapping[str, object]] = {}
        self.by_kind_identity: dict[tuple[str, str], PairingKey] = {}
        self.edges: list[ImpactEdge] = []
        self.unresolved: list[str] = []
        self._index()

    @property
    def behavior_extension(self) -> Mapping[str, object] | None:
        extensions = as_mapping(self.document.get("extensions"))
        if BEHAVIOR_EXTENSION not in extensions:
            return None
        return as_mapping(extensions[BEHAVIOR_EXTENSION])

    def _index(self) -> None:
        for section in DEFINITION_SECTIONS:
            kind = _STRUCTURE_KINDS[section]
            for entry in as_array(self.document.get(section)):
                self._add_definition(as_mapping(entry), kind)
        extension = self.behavior_extension
        if extension is not None:
            for section, kind in _BEHAVIOR_KINDS.items():
                for entry in as_array(extension.get(section)):
                    self._add_definition(as_mapping(entry), kind)

    def _add_definition(self, body: Mapping[str, object], default_kind: str) -> None:
        identity = as_text(body.get("identity"))
        owner_identity = as_text(as_mapping(body.get("owner")).get("identity"))
        kind = as_text(body.get("kind")) or default_kind
        if (
            identity is None
            or owner_identity is None
            or kind not in (set(_KIND_SECTIONS) | set(_BEHAVIOR_SECTIONS))
        ):
            return
        key = PairingKey(owner_identity, identity, kind)
        self.definitions[key] = body
        self.by_kind_identity[(kind, identity)] = key

    def _root(self, key: PairingKey) -> str:
        owner = escape_pointer(key.owner_identity)
        identity = escape_pointer(key.identity)
        if key.kind in _BEHAVIOR_SECTIONS:
            return f"{_BEHAVIOR_POINTER}/{_BEHAVIOR_SECTIONS[key.kind]}/{owner}/{identity}"
        return f"/{_KIND_SECTIONS[key.kind]}/{owner}/{identity}"

    def _emit(
        self, source: PairingKey, raw: object, expected: frozenset[str], edge_kind: str, path: str
    ) -> None:
        item = as_mapping(raw)
        identity = as_text(item.get("identity"))
        declared_kind = as_text(item.get("kind"))
        if identity is None or (declared_kind is not None and declared_kind not in expected):
            self.unresolved.append(path)
            return
        if declared_kind is not None:
            target = self.by_kind_identity.get((declared_kind, identity))
        elif len(expected) == 1:
            target = self.by_kind_identity.get((next(iter(expected)), identity))
        else:
            target = None
        if target is None:
            self.unresolved.append(path)
            return
        self.edges.append(ImpactEdge(source, target, edge_kind, path))

    def _descriptor_edge(
        self,
        source: PairingKey,
        descriptor: Mapping[str, object],
        path: str,
        edge_kind: str,
    ) -> None:
        kind = as_text(descriptor.get("kind"))
        if kind == "inlineValue":
            self._field_type_edges(source, descriptor.get("fields"), f"{path}/fields", edge_kind)
        elif kind == "valueRef":
            self._emit(
                source,
                descriptor.get("target"),
                frozenset({"Value"}),
                edge_kind,
                f"{path}/target/version",
            )
        elif kind in ("objectRef", "objectType"):
            self._emit(
                source,
                descriptor.get("target"),
                frozenset({"ObjectType"}),
                edge_kind,
                f"{path}/target/version",
            )

    def _field_type_edges(
        self,
        source: PairingKey,
        fields_raw: object,
        path: str,
        edge_kind: str,
    ) -> None:
        for entry in as_array(fields_raw):
            field = as_mapping(entry)
            name = as_text(field.get("name"))
            if name is not None:
                self._descriptor_edge(
                    source,
                    as_mapping(field.get("type")),
                    f"{path}/{escape_pointer(name)}/type",
                    edge_kind,
                )

    def _reference_set(
        self,
        source: PairingKey,
        raw: object,
        edge: str,
        expected: frozenset[str],
    ) -> None:
        root = self._root(source)
        for entry in as_array(raw):
            item = as_mapping(entry)
            kind = as_text(item.get("kind"))
            identity = as_text(item.get("identity"))
            if kind is None or identity is None:
                self.unresolved.append(f"{root}/{edge}")
                continue
            self._emit(
                source,
                item,
                expected,
                edge,
                f"{root}/{edge}/{escape_pointer(kind)}/{escape_pointer(identity)}/version",
            )

    def _structural_edges(self, key: PairingKey, body: Mapping[str, object]) -> None:
        root = self._root(key)
        self._field_type_edges(key, body.get("fields"), f"{root}/fields", "field_value_ref")
        for entry in as_array(body.get("links")):
            link = as_mapping(entry)
            name = as_text(link.get("name"))
            if name is not None:
                self._emit(
                    key,
                    link.get("target"),
                    frozenset({"ObjectType"}),
                    "link",
                    f"{root}/links/{escape_pointer(name)}/target/version",
                )
        for index, entry in enumerate(as_array(body.get("implements"))):
            identity = as_text(as_mapping(entry).get("identity"))
            label = identity if identity is not None else str(index)
            self._emit(
                key,
                entry,
                frozenset({"Interface"}),
                "implements",
                f"{root}/implements/{escape_pointer(label)}/version",
            )
        if key.kind == "Composition":
            self._emit(
                key,
                body.get("contract"),
                frozenset({"Interface"}),
                "composition_contract",
                f"{root}/contract/version",
            )
            for index, entry in enumerate(as_array(body.get("members"))):
                identity = as_text(as_mapping(entry).get("identity"))
                label = identity if identity is not None else str(index)
                self._emit(
                    key,
                    entry,
                    frozenset({"ObjectType"}),
                    "composition_member",
                    f"{root}/members/{escape_pointer(label)}/version",
                )

    def _behavior_edges(self, key: PairingKey, body: Mapping[str, object]) -> None:
        root = self._root(key)
        for entry in as_array(body.get("params")):
            param = as_mapping(entry)
            name = as_text(param.get("name"))
            if name is not None:
                self._descriptor_edge(
                    key,
                    as_mapping(param.get("type")),
                    f"{root}/params/{escape_pointer(name)}/type",
                    "param_type",
                )
        if key.kind == "Function" and "result" in body:
            self._descriptor_edge(
                key, as_mapping(body.get("result")), f"{root}/result", "result_type"
            )
        self._reference_set(key, body.get("reads"), "reads", frozenset({"ObjectType"}))
        self._reference_set(key, body.get("writes"), "writes", frozenset({"ObjectType"}))
        self._reference_set(key, body.get("calls"), "calls", frozenset({"Action", "Function"}))
        self._reference_set(key, body.get("effects"), "effects", frozenset({"Effect"}))
        if key.kind == "Function" and body.get("dependency") is not None:
            self._emit(
                key,
                body.get("dependency"),
                frozenset({"Composition"}),
                "dependency",
                f"{root}/dependency/version",
            )
        if key.kind == "Effect" and body.get("payload") is not None:
            self._emit(
                key,
                body.get("payload"),
                frozenset({"Value"}),
                "payload",
                f"{root}/payload/version",
            )

    def build(self) -> DependencyGraph:
        for key, body in self.definitions.items():
            if key.kind in _KIND_SECTIONS:
                self._structural_edges(key, body)
            else:
                self._behavior_edges(key, body)
        return DependencyGraph(
            edges=_canonical_order(self.edges),
            definitions=frozenset(self.definitions),
            unresolved=tuple(sorted(set(self.unresolved))),
        )


def collect_dependency_edges(document: Mapping[str, object]) -> DependencyGraph:
    """Extract exact dependency edges from one declared structural/behavior IR document."""
    if not isinstance(cast(object, document), Mapping):
        raise TypeError("collect_dependency_edges() expects a mapping IR document.")
    return _GraphBuilder(document).build()


def _changed_keys(
    structure_deltas: Iterable[StructuralDelta],
    behavior_deltas: Iterable[BehavioralDelta],
    builder: _GraphBuilder,
) -> tuple[tuple[PairingKey, ...], tuple[str, ...]]:
    changed: set[PairingKey] = set()
    unresolved: list[str] = []
    for delta in (*structure_deltas, *behavior_deltas):
        if not delta.identity or delta.definition_kind is None:
            continue
        owner_identity = delta.owner.partition("@")[0] if delta.owner else None
        if owner_identity is None:
            key = builder.by_kind_identity.get((delta.definition_kind, delta.identity))
            if key is None:
                unresolved.append(delta.path)
                continue
        else:
            key = PairingKey(owner_identity, delta.identity, delta.definition_kind)
        changed.add(key)
    return tuple(sorted(changed)), tuple(sorted(set(unresolved)))


def _compute_impact(
    graph: DependencyGraph,
    changed: tuple[PairingKey, ...],
    external_consumer_state: ExternalConsumerState,
    unresolved: tuple[str, ...],
) -> DependencyImpact:
    changed_set = set(changed)
    forward: dict[PairingKey, list[ImpactEdge]] = {}
    reverse: dict[PairingKey, list[ImpactEdge]] = {}
    for edge in graph.edges:
        forward.setdefault(edge.source, []).append(edge)
        reverse.setdefault(edge.target, []).append(edge)

    visited: set[PairingKey] = set(changed_set)
    predecessor: dict[PairingKey, ImpactEdge] = {}
    queue: deque[PairingKey] = deque(sorted(changed_set))
    while queue:
        current = queue.popleft()
        for edge in reverse.get(current, ()):
            source = edge.source
            if source in visited:
                continue
            visited.add(source)
            predecessor[source] = edge
            queue.append(source)

    affected: list[AffectedDefinition] = []
    for node in sorted(visited - changed_set):
        walk: list[ImpactEdge] = []
        path_nodes: set[PairingKey] = {node}
        cursor = node
        while cursor not in changed_set:
            edge = predecessor[cursor]
            walk.append(edge)
            path_nodes.add(edge.target)
            cursor = edge.target
        walk_set = set(walk)
        cycle_edges = [
            edge
            for member in sorted(path_nodes)
            for edge in forward.get(member, ())
            if edge.source in path_nodes and edge.target in path_nodes and edge not in walk_set
        ]
        affected.append(
            AffectedDefinition(
                definition=node,
                direct=len(walk) == 1,
                paths=(ImpactPath(tuple(walk), _canonical_order(cycle_edges)),),
            )
        )

    undetermined = (
        external_consumer_state is ExternalConsumerState.UNKNOWN
        or bool(graph.unresolved)
        or bool(unresolved)
    )
    if external_consumer_state is ExternalConsumerState.VERIFIED_EMPTY:
        reason = _VERIFIED_REASON
    else:
        reason = _UNKNOWN_REASON
    if graph.unresolved or unresolved:
        reason = f"{reason} Unresolved references: {len(graph.unresolved) + len(unresolved)}."
    return DependencyImpact(
        changed=changed,
        affected=_canonical_order(affected),
        edges=graph.edges,
        external_consumer_state=external_consumer_state,
        undetermined=undetermined,
        reason=reason,
    )


def _merged_diagnostics(*reports: DiffReport) -> tuple[Diagnostic, ...]:
    seen: dict[bytes, Diagnostic] = {}
    for report in reports:
        for diagnostic in report.diagnostics:
            seen[canonical_structural_ir_bytes({"d": diagnostic.to_dict()})] = diagnostic
    return tuple(seen[key] for key in sorted(seen))


def diff_dependency_impact(
    before: DeclaredRevision,
    after: DeclaredRevision,
    *,
    external_consumer_state: ExternalConsumerState = ExternalConsumerState.UNKNOWN,
) -> DependencyImpactResult:
    """Compute cycle-safe direct and transitive impact over two declared IR revisions."""
    if not isinstance(cast(object, before), DeclaredRevision):
        raise TypeError("diff_dependency_impact() expects a DeclaredRevision for 'before'.")
    if not isinstance(cast(object, after), DeclaredRevision):
        raise TypeError("diff_dependency_impact() expects a DeclaredRevision for 'after'.")
    structure = diff_structure(before, after)
    behavior = diff_behavior(before, after)
    pairing = pair_revisions(before, after)
    graph = collect_dependency_edges(after.document)
    diagnostics = _merged_diagnostics(structure.report, behavior.report)

    if not pairing.report.evaluated:
        impact = DependencyImpact(
            changed=(),
            affected=(),
            edges=graph.edges,
            external_consumer_state=external_consumer_state,
            undetermined=True,
            reason=(
                "Declared revisions could not be unambiguously paired; no impact is inferred. "
                + (
                    _VERIFIED_REASON
                    if external_consumer_state is ExternalConsumerState.VERIFIED_EMPTY
                    else _UNKNOWN_REASON
                )
            ),
        )
    else:
        builder = _GraphBuilder(after.document)
        changed, unresolved = _changed_keys(structure.deltas, behavior.deltas, builder)
        impact = _compute_impact(graph, changed, external_consumer_state, unresolved)

    report = replace(
        structure.report,
        diagnostics=diagnostics,
        paired_keys=pairing.report.paired_keys,
        removed_candidates=pairing.report.removed_candidates,
        added_candidates=pairing.report.added_candidates,
        dependency_impact=impact,
        external_consumer_state=impact.external_consumer_state,
    )
    return DependencyImpactResult(impact=impact, report=report)


__all__ = [
    "BEHAVIOR_EXTENSION",
    "DependencyGraph",
    "DependencyImpactResult",
    "collect_dependency_edges",
    "diff_dependency_impact",
]
