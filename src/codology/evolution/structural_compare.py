"""Deterministic structural and wire diff over two declared IR revisions."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from codology.evolution.behavioral import BehavioralDelta, diff_behavior_pairing
from codology.evolution.diff import DeclaredRevision, PairingResult, pair_revisions
from codology.evolution.report import Diagnostic, DiagnosticKind, DiffReport
from codology.evolution.structural import (
    ComparisonContext,
    StructuralDelta,
    compare_field_groups,
)
from codology.evolution.structural_edges import (
    compare_composition_group,
    compare_definition_export,
    compare_interface_group,
    compare_link_group,
    compare_module_exports,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes


@dataclass(frozen=True, slots=True)
class StructuralDiffResult:
    """Exact pairing, ordered structural deltas and the merged canonical report."""

    pairing: PairingResult
    deltas: tuple[StructuralDelta, ...]
    report: DiffReport
    behavioral_deltas: tuple[BehavioralDelta, ...] = ()


def _sort_diagnostics(diagnostics: Iterable[Diagnostic]) -> tuple[Diagnostic, ...]:
    return tuple(
        sorted(diagnostics, key=lambda item: canonical_structural_ir_bytes({"d": item.to_dict()}))
    )


def _compare_pair(ctx: ComparisonContext) -> None:
    compare_field_groups(ctx)
    compare_link_group(ctx)
    compare_definition_export(ctx)
    compare_interface_group(ctx)
    if ctx.pair.key.kind == "Composition":
        compare_composition_group(ctx)


def diff_structure(before: DeclaredRevision, after: DeclaredRevision) -> StructuralDiffResult:
    """Compute exact structural/wire deltas over unambiguously paired definitions.

    Returns the pairing result untouched when pairing is not evaluated; no
    structural delta is guessed for renamed definitions or malformed documents.
    """
    pairing = pair_revisions(before, after)
    deltas: list[StructuralDelta] = []
    if pairing.report.evaluated:
        for pair in pairing.pairs:
            ctx = ComparisonContext(pair=pair, deltas=deltas)
            _compare_pair(ctx)
        deltas.extend(compare_module_exports(before.document, after.document))
    before_revision = pairing.report.before_revision
    after_revision = pairing.report.after_revision
    ordered_deltas = tuple(
        sorted(
            deltas,
            key=lambda item: canonical_structural_ir_bytes(
                {"d": item.to_diagnostic(before_revision, after_revision).to_dict()}
            ),
        )
    )
    delta_diagnostics = tuple(
        delta.to_diagnostic(before_revision, after_revision) for delta in ordered_deltas
    )
    behavioral = diff_behavior_pairing(before, after, pairing)
    if not behavioral.report.evaluated and behavioral.refusal_code != "behavior_extension_missing":
        return StructuralDiffResult(
            pairing=pairing, deltas=(), report=behavioral.report, behavioral_deltas=()
        )
    behavioral_deltas = behavioral.deltas if behavioral.report.evaluated else ()
    behavioral_diagnostics: tuple[Diagnostic, ...] = ()
    if behavioral.report.evaluated:
        behavioral_diagnostics = tuple(
            delta.to_diagnostic(before_revision, after_revision) for delta in behavioral_deltas
        ) + tuple(
            item
            for item in behavioral.report.diagnostics
            if item.diagnostic_kind is DiagnosticKind.OUT_OF_SCOPE
        )
    diagnostics = pairing.report.diagnostics + delta_diagnostics + behavioral_diagnostics
    report = DiffReport(
        status=pairing.report.status,
        before_revision=before_revision,
        after_revision=after_revision,
        before_ir_format=pairing.report.before_ir_format,
        after_ir_format=pairing.report.after_ir_format,
        diagnostics=_sort_diagnostics(diagnostics),
        paired_keys=pairing.report.paired_keys,
        removed_candidates=pairing.report.removed_candidates,
        added_candidates=pairing.report.added_candidates,
    )
    return StructuralDiffResult(
        pairing=pairing,
        deltas=ordered_deltas,
        report=report,
        behavioral_deltas=behavioral_deltas,
    )


__all__ = ["StructuralDiffResult", "diff_structure"]
