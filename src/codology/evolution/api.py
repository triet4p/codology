"""Single public Python entry for canonical semantic diff over declared IRs.

The facade combines structural, behavioral and dependency impact evaluation into
one machine-readable result. It never renders text, infers a moving revision, or
issues a compatibility/policy verdict: observed deltas stay separate from policy
evaluation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import cast

from codology.evolution.behavioral import BehavioralDelta, diff_behavior
from codology.evolution.diff import DeclaredRevision
from codology.evolution.impact import diff_dependency_impact
from codology.evolution.report import (
    DependencyImpact,
    Diagnostic,
    DiagnosticKind,
    DiffReport,
    ExternalConsumerState,
    ReportStatus,
)
from codology.evolution.structural import StructuralDelta
from codology.evolution.structural_compare import diff_structure
from codology.model.structural_ir_export import canonical_structural_ir_bytes

type _IrInput = DeclaredRevision | Mapping[str, object] | None


class DiffStatus(StrEnum):
    """Three explicit API outcomes, distinct from the report evaluation states."""

    UNCHANGED = "unchanged"
    CHANGED = "changed"
    NOT_EVALUATED = "not_evaluated"


@dataclass(frozen=True, slots=True)
class DiffResult:
    """Machine-readable diff outcome together with its canonical report."""

    status: DiffStatus
    report: DiffReport
    structural_deltas: tuple[StructuralDelta, ...] = ()
    behavioral_deltas: tuple[BehavioralDelta, ...] = ()
    impact: DependencyImpact | None = None

    def to_dict(self) -> dict[str, object]:
        """Return a canonical, JSON-serializable dict with status and full report."""
        return _canonical_object({"status": self.status.value, "report": self.report.to_dict()})

    def canonical_bytes(self) -> bytes:
        """Return byte-exact compact UTF-8 JSON for this result."""
        return canonical_structural_ir_bytes(self.to_dict())


def _canonical_object(members: Mapping[str, object]) -> dict[str, object]:
    return dict(sorted(members.items(), key=lambda item: item[0].encode("utf-16-be")))


def _ir_format(document: Mapping[str, object]) -> str | None:
    value = document.get("irFormat")
    return value if type(value) is str and value.strip() else None


def _declared(side: _IrInput, revision: str | None) -> DeclaredRevision:
    if isinstance(side, DeclaredRevision):
        raw = cast(object, side.document)
        document: Mapping[str, object] = (
            cast(Mapping[str, object], raw) if isinstance(raw, Mapping) else {}
        )
        return DeclaredRevision(revision if revision is not None else side.revision, document)
    if side is None:
        return DeclaredRevision(revision, {})
    return DeclaredRevision(revision, side)


def _invalid_report(before: DeclaredRevision, after: DeclaredRevision, reason: str) -> DiffReport:
    diagnostic = Diagnostic(
        identity="",
        owner=None,
        definition_kind=None,
        declared_before_revision=before.revision,
        declared_after_revision=after.revision,
        diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
        path="",
        reason=reason,
    )
    return DiffReport(
        status=ReportStatus.NOT_EVALUATED,
        before_revision=before.revision,
        after_revision=after.revision,
        before_ir_format=_ir_format(before.document),
        after_ir_format=_ir_format(after.document),
        diagnostics=(diagnostic,),
    )


def _status(
    report: DiffReport,
    structural_deltas: tuple[StructuralDelta, ...],
    behavioral_deltas: tuple[BehavioralDelta, ...],
) -> DiffStatus:
    if (
        report.status is not ReportStatus.EVALUATED
        or any(item.diagnostic_kind is DiagnosticKind.NOT_EVALUATED for item in report.diagnostics)
        or any(
            item.diagnostic_kind is DiagnosticKind.PAIRING_REFUSED for item in report.diagnostics
        )
    ):
        return DiffStatus.NOT_EVALUATED
    observed_change = (
        bool(structural_deltas)
        or bool(behavioral_deltas)
        or any(
            item.diagnostic_kind
            in (DiagnosticKind.DEFINITION_REMOVED, DiagnosticKind.DEFINITION_ADDED)
            for item in report.diagnostics
        )
    )
    return DiffStatus.CHANGED if observed_change else DiffStatus.UNCHANGED


def diff_ir(
    before: _IrInput,
    after: _IrInput,
    *,
    before_revision: str | None = None,
    after_revision: str | None = None,
    external_consumer_state: ExternalConsumerState = ExternalConsumerState.UNKNOWN,
) -> DiffResult:
    """Evaluate structural, behavioral and dependency impact over two declared IRs.

    Either side may be a ``DeclaredRevision`` or a raw IR mapping with its
    revision supplied via ``before_revision``/``after_revision``. Missing sides,
    undeclared revisions, malformed IR or ambiguous pairing produce
    ``DiffStatus.NOT_EVALUATED`` with diagnostics instead of raising.
    """
    declared_before = _declared(before, before_revision)
    declared_after = _declared(after, after_revision)
    try:
        structure = diff_structure(declared_before, declared_after)
        behavior = diff_behavior(declared_before, declared_after)
        impact_result = diff_dependency_impact(
            declared_before,
            declared_after,
            external_consumer_state=external_consumer_state,
        )
        report = impact_result.report
        structural_deltas = structure.deltas
        behavioral_deltas = behavior.deltas
        impact = impact_result.impact
    except (TypeError, ValueError) as error:
        report = _invalid_report(declared_before, declared_after, str(error))
        structural_deltas = ()
        behavioral_deltas = ()
        impact = None

    status = _status(report, structural_deltas, behavioral_deltas)
    if status is DiffStatus.NOT_EVALUATED:
        if report.status is not ReportStatus.NOT_EVALUATED:
            report = replace(report, status=ReportStatus.NOT_EVALUATED)
        return DiffResult(status=status, report=report)

    return DiffResult(
        status=status,
        report=report,
        structural_deltas=structural_deltas,
        behavioral_deltas=behavioral_deltas,
        impact=impact,
    )


__all__ = [
    "DiffResult",
    "DiffStatus",
    "diff_ir",
]
