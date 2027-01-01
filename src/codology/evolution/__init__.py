"""Canonical semantic diff reporting, exact definition pairing and public API."""

from codology.evolution.api import (
    DiffResult,
    DiffStatus,
    diff_ir,
)
from codology.evolution.behavioral import (
    BEHAVIOR_EXTENSION,
    BehavioralDelta,
    BehavioralDiffResult,
    BehavioralGroup,
    diff_behavior,
    diff_behavior_pairing,
)
from codology.evolution.diff import (
    DEFINITION_SECTIONS,
    DeclaredRevision,
    PairingInputError,
    PairingResult,
    extract_definitions,
    pair_revisions,
)
from codology.evolution.impact import (
    DependencyGraph,
    DependencyImpactResult,
    collect_dependency_edges,
    diff_dependency_impact,
)
from codology.evolution.report import (
    REPORT_FORMAT,
    AffectedDefinition,
    DefinitionPair,
    DefinitionRecord,
    DependencyImpact,
    Diagnostic,
    DiagnosticKind,
    DiffReport,
    ExternalConsumerState,
    Impact,
    ImpactEdge,
    ImpactPath,
    MigrationNeed,
    PairingKey,
    ReadDirection,
    ReportStatus,
)
from codology.evolution.structural import (
    DeltaGroup,
    StructuralDelta,
)
from codology.evolution.structural_compare import (
    StructuralDiffResult,
    diff_structure,
)

__all__ = [
    "BEHAVIOR_EXTENSION",
    "DEFINITION_SECTIONS",
    "REPORT_FORMAT",
    "AffectedDefinition",
    "BehavioralDelta",
    "BehavioralDiffResult",
    "BehavioralGroup",
    "DeltaGroup",
    "DependencyGraph",
    "DependencyImpact",
    "DependencyImpactResult",
    "DeclaredRevision",
    "DefinitionPair",
    "DefinitionRecord",
    "Diagnostic",
    "DiagnosticKind",
    "DiffReport",
    "DiffResult",
    "DiffStatus",
    "ExternalConsumerState",
    "Impact",
    "ImpactEdge",
    "ImpactPath",
    "MigrationNeed",
    "PairingInputError",
    "PairingKey",
    "PairingResult",
    "ReadDirection",
    "ReportStatus",
    "StructuralDelta",
    "StructuralDiffResult",
    "collect_dependency_edges",
    "diff_behavior",
    "diff_behavior_pairing",
    "diff_dependency_impact",
    "diff_ir",
    "diff_structure",
    "extract_definitions",
    "pair_revisions",
]
