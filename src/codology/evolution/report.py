"""Typed, canonically serializable semantic diff report model.

A report records the declared before/after revisions, the exact pairing outcome,
and ordered diagnostics. It carries no compatibility certificate: each
diagnostic states what was evaluated, which read direction or source/API surface
it concerns, and whether impact, consumers or migration need remain
undetermined.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, cast

from codology.model.structural_ir_export import canonical_structural_ir_bytes

REPORT_FORMAT: Final = "codology.evolution.diff-report/1"


class ReportStatus(StrEnum):
    """Whether the two declared revisions could be unambiguously paired."""

    EVALUATED = "evaluated"
    NOT_EVALUATED = "not_evaluated"


class DiagnosticKind(StrEnum):
    """Machine-readable diagnostic category carried by one report entry."""

    NOT_EVALUATED = "not_evaluated"
    PAIRING_REFUSED = "pairing_refused"
    DEFINITION_REMOVED = "definition_removed"
    DEFINITION_ADDED = "definition_added"
    STRUCTURAL_DELTA = "structural_delta"
    BEHAVIORAL_DELTA = "behavioral_delta"
    OUT_OF_SCOPE = "out_of_scope"


class ReadDirection(StrEnum):
    """Direction of data reading that a diagnostic describes."""

    NEW_TO_OLD = "new_to_old"
    OLD_TO_NEW = "old_to_new"
    NOT_APPLICABLE = "not_applicable"


class Impact(StrEnum):
    """Observed or undetermined impact on one compatibility surface."""

    NONE = "none"
    MINOR = "minor"
    BREAKING = "breaking"
    UNDETERMINED = "undetermined"


class MigrationNeed(StrEnum):
    """Whether a consumer, data or deployment migration is known to be needed."""

    NONE = "none"
    REQUIRED = "required"
    UNDETERMINED = "undetermined"


class ExternalConsumerState(StrEnum):
    """Whether consumers outside the declared IR graph were audited.

    ``UNKNOWN`` means no complete external-consumer inventory was supplied, so
    an empty consumer list is never a claim that no consumer exists.
    ``VERIFIED_EMPTY`` is an explicit caller assertion of a completed audit.
    """

    UNKNOWN = "unknown"
    VERIFIED_EMPTY = "verified_empty"


@dataclass(frozen=True, slots=True)
class ImpactEdge:
    """One declared IR dependency edge from a dependent definition to a dependency."""

    source: PairingKey
    target: PairingKey
    edge_kind: str
    path: str

    def to_dict(self) -> dict[str, object]:
        return _canonical_mapping(
            {
                "source": self.source.to_dict(),
                "target": self.target.to_dict(),
                "edgeKind": self.edge_kind,
                "path": self.path,
            }
        )


@dataclass(frozen=True, slots=True)
class ImpactPath:
    """Ordered edges from an affected definition to a changed definition.

    ``cycle_edges`` retains any closing/back edges among the path nodes that
    are not part of the terminating dependency walk, so cycles remain visible
    as evidence without extending the walk indefinitely.
    """

    edges: tuple[ImpactEdge, ...]
    cycle_edges: tuple[ImpactEdge, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "edges", tuple(self.edges))
        object.__setattr__(self, "cycle_edges", tuple(self.cycle_edges))

    def to_dict(self) -> dict[str, object]:
        return _canonical_mapping(
            {
                "edges": [edge.to_dict() for edge in self.edges],
                "cycleEdges": [edge.to_dict() for edge in self.cycle_edges],
            }
        )


@dataclass(frozen=True, slots=True)
class AffectedDefinition:
    """One definition affected directly or transitively by a declared change."""

    definition: PairingKey
    direct: bool
    paths: tuple[ImpactPath, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "paths", tuple(self.paths))

    def to_dict(self) -> dict[str, object]:
        return _canonical_mapping(
            {
                "definition": self.definition.to_dict(),
                "direct": self.direct,
                "paths": [item.to_dict() for item in self.paths],
            }
        )


@dataclass(frozen=True, slots=True)
class DependencyImpact:
    """Graph impact over declared IR dependency edges only."""

    changed: tuple[PairingKey, ...]
    affected: tuple[AffectedDefinition, ...]
    edges: tuple[ImpactEdge, ...]
    external_consumer_state: ExternalConsumerState = ExternalConsumerState.UNKNOWN
    undetermined: bool = True
    reason: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "changed", tuple(sorted(set(self.changed))))
        object.__setattr__(self, "affected", tuple(self.affected))
        object.__setattr__(self, "edges", tuple(self.edges))

    def to_dict(self) -> dict[str, object]:
        return _canonical_mapping(
            {
                "changed": [item.to_dict() for item in self.changed],
                "affected": [item.to_dict() for item in self.affected],
                "edges": [edge.to_dict() for edge in self.edges],
                "externalConsumerState": self.external_consumer_state.value,
                "undetermined": self.undetermined,
                "reason": self.reason,
            }
        )


def _canonical_mapping(members: Mapping[str, object]) -> dict[str, object]:
    """Order object properties by UTF-16 code units, as required by JCS."""
    entries = list(members.items())
    entries.sort(key=lambda item: item[0].encode("utf-16-be"))
    return dict(entries)


def _canonical_sort_key(value: object, path: str) -> bytes:
    return canonical_structural_ir_bytes({"v": _normalize_json(value, path)})


def _normalize_json(value: object, path: str) -> object:
    """Normalize a report value to a canonical, JSON-able representation."""
    if value is None or type(value) is bool or type(value) is str:
        return value
    if type(value) is int or type(value) is float:
        return value
    if isinstance(value, (set, frozenset)):
        ordered = sorted(
            cast(Iterable[object], value), key=lambda item: _canonical_sort_key(item, path)
        )
        return [_normalize_json(item, f"{path}/{index}") for index, item in enumerate(ordered)]
    if isinstance(value, (list, tuple)):
        return [
            _normalize_json(item, f"{path}/{index}")
            for index, item in enumerate(cast(Iterable[object], value))
        ]
    if isinstance(value, Mapping):
        members = cast(Mapping[object, object], value)
        result: dict[str, object] = {}
        for key, child in members.items():
            if type(key) is not str:
                raise TypeError(f"report value at {path!r} has a non-string object key.")
            result[key] = _normalize_json(child, f"{path}/{key}")
        return _canonical_mapping(result)
    raise TypeError(f"report value at {path!r} has no canonical JSON form: {type(value).__name__}.")


@dataclass(frozen=True, slots=True, order=True)
class PairingKey:
    """Exact definition pairing key derived from real IR fields.

    ``owner_identity`` is the owning module identity (``owner.identity``), not
    its version; definition and owner versions are changeable values reported
    on either side, never part of the pairing key.
    """

    owner_identity: str
    identity: str
    kind: str

    def to_dict(self) -> dict[str, object]:
        return _canonical_mapping(
            {
                "ownerIdentity": self.owner_identity,
                "identity": self.identity,
                "kind": self.kind,
            }
        )


@dataclass(frozen=True, slots=True)
class DefinitionRecord:
    """One definition read from an IR document, with its exact IR pointer."""

    key: PairingKey
    version: str
    owner_version: str
    exported: bool | None
    path: str
    body: Mapping[str, object]
    ir_format: str | None

    @property
    def identity(self) -> str:
        return self.key.identity

    @property
    def owner(self) -> str:
        return f"{self.key.owner_identity}@{self.owner_version}"

    @property
    def kind(self) -> str:
        return self.key.kind

    def descriptor(self) -> dict[str, object]:
        """Canonical candidate descriptor without source-order-dependent paths."""
        return _canonical_mapping(
            {
                "ownerIdentity": self.key.owner_identity,
                "ownerVersion": self.owner_version,
                "identity": self.identity,
                "kind": self.kind,
                "version": self.version,
            }
        )


@dataclass(frozen=True, slots=True)
class DefinitionPair:
    """One unambiguously paired definition across the two declared revisions."""

    key: PairingKey
    before: DefinitionRecord
    after: DefinitionRecord


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """One ordered, machine-readable entry of a semantic diff report."""

    identity: str
    owner: str | None
    definition_kind: str | None
    declared_before_revision: str | None
    declared_after_revision: str | None
    diagnostic_kind: DiagnosticKind
    path: str
    before_value: object = None
    after_value: object = None
    read_direction: ReadDirection = ReadDirection.NOT_APPLICABLE
    read_impact: Impact = Impact.UNDETERMINED
    source_impact: Impact = Impact.UNDETERMINED
    reason: str = ""
    known_dependencies: tuple[str, ...] = ()
    known_consumers: tuple[str, ...] = ()
    migration_need: MigrationNeed = MigrationNeed.UNDETERMINED
    undetermined: bool = True
    delta_group: str | None = None
    delta_kind: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "known_dependencies", tuple(self.known_dependencies))
        object.__setattr__(self, "known_consumers", tuple(self.known_consumers))

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "diagnosticKind": self.diagnostic_kind.value,
            "identity": self.identity,
            "owner": self.owner,
            "definitionKind": self.definition_kind,
            "declaredBeforeRevision": self.declared_before_revision,
            "declaredAfterRevision": self.declared_after_revision,
            "path": self.path,
            "beforeValue": _normalize_json(self.before_value, "beforeValue"),
            "afterValue": _normalize_json(self.after_value, "afterValue"),
            "readDirection": self.read_direction.value,
            "readImpact": self.read_impact.value,
            "sourceImpact": self.source_impact.value,
            "reason": self.reason,
            "knownDependencies": list(self.known_dependencies),
            "knownConsumers": list(self.known_consumers),
            "migrationNeed": self.migration_need.value,
            "undetermined": self.undetermined,
        }
        if self.delta_group is not None:
            payload["deltaGroup"] = self.delta_group
        if self.delta_kind is not None:
            payload["deltaKind"] = self.delta_kind
        return _canonical_mapping(payload)


@dataclass(frozen=True, slots=True)
class DiffReport:
    """Stable, canonical report over two explicitly declared IR revisions."""

    status: ReportStatus
    before_revision: str | None
    after_revision: str | None
    before_ir_format: str | None
    after_ir_format: str | None
    diagnostics: tuple[Diagnostic, ...]
    paired_keys: tuple[PairingKey, ...] = ()
    removed_candidates: tuple[PairingKey, ...] = ()
    added_candidates: tuple[PairingKey, ...] = ()
    dependency_impact: DependencyImpact | None = None
    external_consumer_state: ExternalConsumerState = ExternalConsumerState.UNKNOWN

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))
        object.__setattr__(self, "paired_keys", tuple(sorted(set(self.paired_keys))))
        object.__setattr__(self, "removed_candidates", tuple(sorted(set(self.removed_candidates))))
        object.__setattr__(self, "added_candidates", tuple(sorted(set(self.added_candidates))))
        if self.dependency_impact is not None:
            object.__setattr__(
                self, "external_consumer_state", self.dependency_impact.external_consumer_state
            )

    @property
    def evaluated(self) -> bool:
        return self.status is ReportStatus.EVALUATED

    def to_dict(self) -> dict[str, object]:
        """Return a deterministic, JSON-able dict with canonical key ordering."""
        return _canonical_mapping(
            {
                "format": REPORT_FORMAT,
                "status": self.status.value,
                "beforeRevision": self.before_revision,
                "afterRevision": self.after_revision,
                "beforeIrFormat": self.before_ir_format,
                "afterIrFormat": self.after_ir_format,
                "diagnostics": [item.to_dict() for item in self.diagnostics],
                "pairedKeys": [item.to_dict() for item in self.paired_keys],
                "removedCandidates": [item.to_dict() for item in self.removed_candidates],
                "addedCandidates": [item.to_dict() for item in self.added_candidates],
                "externalConsumerState": self.external_consumer_state.value,
                **(
                    {"dependencyImpact": self.dependency_impact.to_dict()}
                    if self.dependency_impact is not None
                    else {}
                ),
            }
        )

    def canonical_bytes(self) -> bytes:
        """Return byte-exact canonical UTF-8 JSON for this report."""
        return canonical_structural_ir_bytes(self.to_dict())


__all__ = [
    "REPORT_FORMAT",
    "AffectedDefinition",
    "DefinitionPair",
    "DefinitionRecord",
    "DependencyImpact",
    "Diagnostic",
    "DiagnosticKind",
    "DiffReport",
    "ExternalConsumerState",
    "Impact",
    "ImpactEdge",
    "ImpactPath",
    "MigrationNeed",
    "PairingKey",
    "ReadDirection",
    "ReportStatus",
]
