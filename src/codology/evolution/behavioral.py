"""Behavioral contract deltas over paired declared behavior IR records.

Only fields declared in the behavior ``/1`` extension are compared. Handler
bodies, business outcomes, policy verdicts and transitive dependency impact are
outside this layer and remain explicitly undetermined.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import cast

from codology.evolution.behavioral_compare import (
    compare_action,
    compare_behavior_exports,
    compare_effect,
    compare_function,
)
from codology.evolution.behavioral_model import (
    _EXTENSION_POINTER,
    _OUT_OF_SCOPE_REASON,
    BEHAVIOR_EXTENSION,
    BehavioralContext,
    BehavioralDelta,
    BehavioralGroup,
    BehaviorRecord,
    _BehaviorRefusal,
    behavior_extension,
    pair_records,
    read_records,
    validate_extension_shape,
)
from codology.evolution.diff import DeclaredRevision, PairingResult, pair_revisions
from codology.evolution.report import (
    Diagnostic,
    DiagnosticKind,
    DiffReport,
    Impact,
    MigrationNeed,
    ReadDirection,
    ReportStatus,
)
from codology.evolution.structural import escape_pointer
from codology.model.structural_ir_export import canonical_structural_ir_bytes


@dataclass(frozen=True, slots=True)
class BehavioralDiffResult:
    """Exact pairing, ordered behavioral deltas and the merged canonical report."""

    pairing: PairingResult
    deltas: tuple[BehavioralDelta, ...]
    report: DiffReport
    refusal_code: str | None = None


def _out_of_scope_diagnostic(
    before_revision: str | None, after_revision: str | None, detail: str = ""
) -> Diagnostic:
    return Diagnostic(
        identity="",
        owner=None,
        definition_kind=None,
        declared_before_revision=before_revision,
        declared_after_revision=after_revision,
        diagnostic_kind=DiagnosticKind.OUT_OF_SCOPE,
        path=_EXTENSION_POINTER,
        read_direction=ReadDirection.NOT_APPLICABLE,
        read_impact=Impact.UNDETERMINED,
        source_impact=Impact.UNDETERMINED,
        reason=f"{_OUT_OF_SCOPE_REASON} {detail}".strip(),
        migration_need=MigrationNeed.UNDETERMINED,
        undetermined=True,
    )


def _sort_diagnostics(diagnostics: Iterable[Diagnostic]) -> tuple[Diagnostic, ...]:
    return tuple(
        sorted(diagnostics, key=lambda item: canonical_structural_ir_bytes({"d": item.to_dict()}))
    )


def _refused_report(pairing: PairingResult, refusal: _BehaviorRefusal) -> BehavioralDiffResult:
    before_revision = pairing.report.before_revision
    after_revision = pairing.report.after_revision
    diagnostic = Diagnostic(
        identity="",
        owner=None,
        definition_kind=None,
        declared_before_revision=before_revision,
        declared_after_revision=after_revision,
        diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
        path=refusal.path,
        reason=f"{refusal.code}: {refusal.message}",
        undetermined=True,
    )
    report = DiffReport(
        status=ReportStatus.NOT_EVALUATED,
        before_revision=before_revision,
        after_revision=after_revision,
        before_ir_format=pairing.report.before_ir_format,
        after_ir_format=pairing.report.after_ir_format,
        diagnostics=_sort_diagnostics(
            (diagnostic, _out_of_scope_diagnostic(before_revision, after_revision))
        ),
    )
    return BehavioralDiffResult(
        pairing=pairing, deltas=(), report=report, refusal_code=refusal.code
    )


def _compare_behavior_phase(
    behavior_pairs: tuple[tuple[BehaviorRecord, BehaviorRecord], ...],
    removed: tuple[BehaviorRecord, ...],
    added: tuple[BehaviorRecord, ...],
    before_extension: Mapping[str, object],
    after_extension: Mapping[str, object],
) -> list[BehavioralDelta]:
    deltas: list[BehavioralDelta] = []
    for before_record, after_record in behavior_pairs:
        ctx = BehavioralContext(after_record, deltas)
        if after_record.kind == "Function":
            compare_function(ctx, before_record.body, after_record.body)
        elif after_record.kind == "Action":
            compare_action(ctx, before_record.body, after_record.body)
        else:
            compare_effect(ctx, before_record.body, after_record.body)
    for record in removed:
        deltas.append(
            BehavioralDelta(
                group=BehavioralGroup.BEHAVIOR_DEFINITION,
                delta_kind=f"{record.kind.lower()}_removed",
                path=f"{_EXTENSION_POINTER}/{record.section}/"
                f"{escape_pointer(record.key.owner_identity)}/{escape_pointer(record.identity)}",
                before_value=record.descriptor(),
                after_value=None,
                read_direction=ReadDirection.OLD_TO_NEW,
                reason=f"{record.kind} {record.identity}@{record.version} was removed; "
                "no replacement definition is declared in IR.",
                identity=record.identity,
                owner=record.owner,
                definition_kind=record.kind,
            )
        )
    for record in added:
        deltas.append(
            BehavioralDelta(
                group=BehavioralGroup.BEHAVIOR_DEFINITION,
                delta_kind=f"{record.kind.lower()}_added",
                path=f"{_EXTENSION_POINTER}/{record.section}/"
                f"{escape_pointer(record.key.owner_identity)}/{escape_pointer(record.identity)}",
                before_value=None,
                after_value=record.descriptor(),
                read_direction=ReadDirection.NEW_TO_OLD,
                reason=f"{record.kind} {record.identity}@{record.version} is newly declared; "
                "no prior definition is declared in IR.",
                identity=record.identity,
                owner=record.owner,
                definition_kind=record.kind,
            )
        )
    compare_behavior_exports(before_extension, after_extension, deltas)
    return deltas


def diff_behavior_pairing(
    before: DeclaredRevision, after: DeclaredRevision, pairing: PairingResult
) -> BehavioralDiffResult:
    """Compute behavioral deltas using an already established exact pairing."""
    if not pairing.report.evaluated:
        return BehavioralDiffResult(pairing=pairing, deltas=(), report=pairing.report)
    try:
        before_extension = behavior_extension(before.document)
        after_extension = behavior_extension(after.document)
        if before_extension is None or after_extension is None:
            missing = [
                side
                for side, extension in (("before", before_extension), ("after", after_extension))
                if extension is None
            ]
            raise _BehaviorRefusal(
                "behavior_extension_missing",
                f"behavior /1 extension missing on {', '.join(missing)} side(s).",
                _EXTENSION_POINTER,
            )
        validate_extension_shape(before_extension)
        validate_extension_shape(after_extension)
        before_records = read_records(before_extension)
        after_records = read_records(after_extension)
        behavior_pairs, removed, added = pair_records(before_records, after_records)
        deltas = _compare_behavior_phase(
            behavior_pairs, removed, added, before_extension, after_extension
        )
    except _BehaviorRefusal as refusal:
        return _refused_report(pairing, refusal)

    before_revision = pairing.report.before_revision
    after_revision = pairing.report.after_revision
    ordered = tuple(
        sorted(
            deltas,
            key=lambda item: canonical_structural_ir_bytes(
                {"d": item.to_diagnostic(before_revision, after_revision).to_dict()}
            ),
        )
    )
    diagnostics = (
        pairing.report.diagnostics
        + tuple(item.to_diagnostic(before_revision, after_revision) for item in ordered)
        + (_out_of_scope_diagnostic(before_revision, after_revision),)
    )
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
    return BehavioralDiffResult(pairing=pairing, deltas=ordered, report=report)


def diff_behavior(before: DeclaredRevision, after: DeclaredRevision) -> BehavioralDiffResult:
    """Compute exact behavioral contract deltas over two declared IR revisions."""
    if not isinstance(cast(object, before), DeclaredRevision):
        raise TypeError("diff_behavior() expects a DeclaredRevision for 'before'.")
    if not isinstance(cast(object, after), DeclaredRevision):
        raise TypeError("diff_behavior() expects a DeclaredRevision for 'after'.")
    return diff_behavior_pairing(before, after, pair_revisions(before, after))


__all__ = [
    "BEHAVIOR_EXTENSION",
    "BehavioralDelta",
    "BehavioralDiffResult",
    "BehavioralGroup",
    "diff_behavior",
    "diff_behavior_pairing",
]
