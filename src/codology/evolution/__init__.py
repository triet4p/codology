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

__all__ = [
    "DEFINITION_SECTIONS",
    "REPORT_FORMAT",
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
    "extract_definitions",
    "pair_revisions",
]
