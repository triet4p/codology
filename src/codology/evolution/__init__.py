"""Canonical semantic diff reporting and exact definition pairing."""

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
    "DEFINITION_SECTIONS",
    "REPORT_FORMAT",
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
    "diff_structure",
    "extract_definitions",
    "pair_revisions",
]
