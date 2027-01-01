"""Canonical semantic diff reporting and exact definition pairing."""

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
from codology.evolution.report import (
    REPORT_FORMAT,
    DefinitionPair,
    DefinitionRecord,
    Diagnostic,
    DiagnosticKind,
    DiffReport,
    Impact,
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
    "BehavioralDelta",
    "BehavioralDiffResult",
    "BehavioralGroup",
    "DeltaGroup",
    "DeclaredRevision",
    "DefinitionPair",
    "DefinitionRecord",
    "Diagnostic",
    "DiagnosticKind",
    "DiffReport",
    "Impact",
    "MigrationNeed",
    "PairingInputError",
    "PairingKey",
    "PairingResult",
    "ReadDirection",
    "ReportStatus",
    "StructuralDelta",
    "StructuralDiffResult",
    "diff_behavior",
    "diff_behavior_pairing",
    "diff_structure",
    "extract_definitions",
    "pair_revisions",
]
