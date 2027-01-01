"""Deterministic pairing of definitions across two declared IR revisions.

Pairing uses only real IR fields (``owner.identity``, ``identity``, ``kind``)
and explicitly declared before/after revisions; a moving default or latest
revision is never inferred. This module computes no structural, behavioral or
dependency delta: incomplete or ambiguous input produces a not-evaluated
report with explicit diagnostics rather than a clean empty report.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, cast

from codology.evolution.report import (
    DefinitionPair,
    DefinitionRecord,
    Diagnostic,
    DiagnosticKind,
    DiffReport,
    PairingKey,
    ReportStatus,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes

DEFINITION_SECTIONS: Final = ("objectTypes", "values", "interfaces", "compositions")


class PairingInputError(ValueError):
    """One IR document or declared revision is malformed or ambiguous."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        path: str,
        before_value: object = None,
        after_value: object = None,
    ) -> None:
        super().__init__(f"{code} at {path!r}: {message}")
        self.code = code
        self.detail = message
        self.path = path
        self.before_value = before_value
        self.after_value = after_value


@dataclass(frozen=True, slots=True)
class DeclaredRevision:
    """One explicitly declared revision and its IR document.

    ``revision`` is an opaque, caller-declared identifier (for example a pinned
    baseline name). An empty or missing value makes the comparison
    not-evaluated; no latest revision is ever substituted.
    """

    revision: str | None
    document: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class PairingResult:
    """Exact pairing outcome together with its canonical report."""

    report: DiffReport
    pairs: tuple[DefinitionPair, ...]
    removed: tuple[DefinitionRecord, ...]
    added: tuple[DefinitionRecord, ...]


def _ir_format(document: Mapping[str, object]) -> str | None:
    value = document.get("irFormat")
    return value if type(value) is str and value.strip() else None


def _text(value: object, path: str) -> str:
    if type(value) is not str or not value.strip():
        raise PairingInputError("invalid_definition", "expected a non-empty string.", path=path)
    return value


def _record(entry: object, section: str, index: int, ir_format: str | None) -> DefinitionRecord:
    path = f"/{section}/{index}"
    if not isinstance(entry, Mapping):
        raise PairingInputError("invalid_definition", "expected a definition object.", path=path)
    item = cast(Mapping[object, object], entry)
    identity = _text(item.get("identity"), f"{path}/identity")
    version = _text(item.get("version"), f"{path}/version")
    kind = _text(item.get("kind"), f"{path}/kind")
    owner_raw = item.get("owner")
    if not isinstance(owner_raw, Mapping):
        raise PairingInputError(
            "invalid_definition", "owner must be an object.", path=f"{path}/owner"
        )
    owner = cast(Mapping[object, object], owner_raw)
    owner_identity = _text(owner.get("identity"), f"{path}/owner/identity")
    owner_version = _text(owner.get("version"), f"{path}/owner/version")
    exported_raw = item.get("exported")
    exported: bool | None = None
    if exported_raw is not None:
        if type(exported_raw) is not bool:
            raise PairingInputError(
                "invalid_definition", "exported must be a boolean.", path=f"{path}/exported"
            )
        exported = exported_raw
    return DefinitionRecord(
        key=PairingKey(owner_identity, identity, kind),
        version=version,
        owner_version=owner_version,
        exported=exported,
        path=path,
        body={str(key): value for key, value in item.items()},
        ir_format=ir_format,
    )


def _read_records(
    document: Mapping[str, object],
) -> tuple[list[DefinitionRecord], list[PairingInputError]]:
    """Read real IR definition fields in deterministic order, collecting errors."""
    records: list[DefinitionRecord] = []
    errors: list[PairingInputError] = []
    ir_format: str | None = None
    if "irFormat" not in document:
        errors.append(
            PairingInputError("invalid_ir_format", "irFormat is required.", path="/irFormat")
        )
    else:
        raw_format = document["irFormat"]
        if type(raw_format) is not str or not raw_format.strip():
            errors.append(
                PairingInputError(
                    "invalid_ir_format", "irFormat must be a non-empty string.", path="/irFormat"
                )
            )
        else:
            ir_format = raw_format
    modules = document.get("modules")
    if not isinstance(modules, list):
        errors.append(
            PairingInputError("invalid_section", "modules must be an array.", path="/modules")
        )
    seen: dict[PairingKey, DefinitionRecord] = {}
    for section in DEFINITION_SECTIONS:
        entries = document.get(section)
        if entries is None:
            continue
        if not isinstance(entries, list):
            errors.append(
                PairingInputError(
                    "invalid_section", f"{section} must be an array.", path=f"/{section}"
                )
            )
            continue
        for index, entry in enumerate(cast(list[object], entries)):
            try:
                record = _record(entry, section, index, ir_format)
            except PairingInputError as error:
                errors.append(error)
                continue
            first = seen.get(record.key)
            if first is not None:
                errors.append(
                    PairingInputError(
                        "duplicate_pairing_key",
                        "the same (owner.identity, identity, kind) occurs more than once.",
                        path=record.path,
                        before_value=first.descriptor(),
                        after_value=record.descriptor(),
                    )
                )
                continue
            seen[record.key] = record
            records.append(record)
    records.sort(key=lambda item: (item.key, item.version, item.owner_version, item.path))
    return records, errors


def extract_definitions(document: Mapping[str, object]) -> tuple[DefinitionRecord, ...]:
    """Read and validate all definitions from one IR document.

    Raises ``PairingInputError`` on the first malformed or duplicate entry.
    """
    records, errors = _read_records(document)
    if errors:
        raise errors[0]
    return tuple(records)


def _sort_diagnostics(diagnostics: Iterable[Diagnostic]) -> tuple[Diagnostic, ...]:
    return tuple(
        sorted(diagnostics, key=lambda item: canonical_structural_ir_bytes({"d": item.to_dict()}))
    )


def _diagnostic(
    *,
    diagnostic_kind: DiagnosticKind,
    before_revision: str | None,
    after_revision: str | None,
    path: str,
    identity: str = "",
    owner: str | None = None,
    definition_kind: str | None = None,
    before_value: object = None,
    after_value: object = None,
    reason: str = "",
) -> Diagnostic:
    return Diagnostic(
        identity=identity,
        owner=owner,
        definition_kind=definition_kind,
        declared_before_revision=before_revision,
        declared_after_revision=after_revision,
        diagnostic_kind=diagnostic_kind,
        path=path,
        before_value=before_value,
        after_value=after_value,
        reason=reason,
        undetermined=True,
    )


def _candidate(
    *,
    added: bool,
    record: DefinitionRecord,
    before_revision: str | None,
    after_revision: str | None,
    reason: str,
) -> Diagnostic:
    kind = DiagnosticKind.DEFINITION_ADDED if added else DiagnosticKind.DEFINITION_REMOVED
    return _diagnostic(
        diagnostic_kind=kind,
        before_revision=before_revision,
        after_revision=after_revision,
        path=record.path,
        identity=record.identity,
        owner=record.owner,
        definition_kind=record.kind,
        before_value=None if added else record.descriptor(),
        after_value=record.descriptor() if added else None,
        reason=reason,
    )


def _not_evaluated(
    before: DeclaredRevision,
    after: DeclaredRevision,
    before_records: list[DefinitionRecord],
    after_records: list[DefinitionRecord],
    diagnostics: Iterable[Diagnostic],
) -> PairingResult:
    before_keys = tuple(sorted({item.key for item in before_records}))
    after_keys = tuple(sorted({item.key for item in after_records}))
    all_diagnostics = list(diagnostics)
    seen_candidates = {
        (item.diagnostic_kind, item.path, item.identity)
        for item in all_diagnostics
        if item.diagnostic_kind
        in (DiagnosticKind.DEFINITION_REMOVED, DiagnosticKind.DEFINITION_ADDED)
    }
    for record in before_records:
        marker = (DiagnosticKind.DEFINITION_REMOVED, record.path, record.identity)
        if marker not in seen_candidates:
            seen_candidates.add(marker)
            all_diagnostics.append(
                _candidate(
                    added=False,
                    record=record,
                    before_revision=before.revision,
                    after_revision=after.revision,
                    reason="comparison was not evaluated; removed candidate only.",
                )
            )
    for record in after_records:
        marker = (DiagnosticKind.DEFINITION_ADDED, record.path, record.identity)
        if marker not in seen_candidates:
            seen_candidates.add(marker)
            all_diagnostics.append(
                _candidate(
                    added=True,
                    record=record,
                    before_revision=before.revision,
                    after_revision=after.revision,
                    reason="comparison was not evaluated; added candidate only.",
                )
            )
    report = DiffReport(
        status=ReportStatus.NOT_EVALUATED,
        before_revision=before.revision,
        after_revision=after.revision,
        before_ir_format=_ir_format(before.document),
        after_ir_format=_ir_format(after.document),
        diagnostics=_sort_diagnostics(all_diagnostics),
        paired_keys=(),
        removed_candidates=before_keys,
        added_candidates=after_keys,
    )
    return PairingResult(
        report=report,
        pairs=(),
        removed=tuple(before_records),
        added=tuple(after_records),
    )


def pair_revisions(before: DeclaredRevision, after: DeclaredRevision) -> PairingResult:
    """Pair definitions across two explicitly declared IR revisions.

    Returns ``ReportStatus.EVALUATED`` only when both declared revisions are
    present, both IR documents are well-formed and unambiguous, and no identity
    or kind change needs a confirmed mapping. Otherwise returns
    ``ReportStatus.NOT_EVALUATED`` with removed/added candidate diagnostics and
    no paired definitions.
    """
    if not isinstance(cast(object, before), DeclaredRevision):
        raise TypeError("pair_revisions() expects a DeclaredRevision for 'before'.")
    if not isinstance(cast(object, after), DeclaredRevision):
        raise TypeError("pair_revisions() expects a DeclaredRevision for 'after'.")
    if not isinstance(cast(object, before.document), Mapping):
        raise TypeError("DeclaredRevision.document must be a mapping IR document.")
    if not isinstance(cast(object, after.document), Mapping):
        raise TypeError("DeclaredRevision.document must be a mapping IR document.")

    before_records, before_errors = _read_records(before.document)
    after_records, after_errors = _read_records(after.document)
    diagnostics: list[Diagnostic] = []
    for error in before_errors:
        diagnostics.append(
            _diagnostic(
                diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
                before_revision=before.revision,
                after_revision=after.revision,
                path=error.path,
                before_value=error.before_value,
                after_value=error.after_value,
                reason=(
                    f"before IR input is incomplete or ambiguous: {error.code} ({error.detail})."
                ),
            )
        )
    for error in after_errors:
        diagnostics.append(
            _diagnostic(
                diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
                before_revision=before.revision,
                after_revision=after.revision,
                path=error.path,
                before_value=error.before_value,
                after_value=error.after_value,
                reason=(
                    f"after IR input is incomplete or ambiguous: {error.code} ({error.detail})."
                ),
            )
        )

    before_revision = (
        before.revision.strip()
        if isinstance(before.revision, str) and before.revision.strip()
        else None
    )
    after_revision = (
        after.revision.strip()
        if isinstance(after.revision, str) and after.revision.strip()
        else None
    )
    if before_revision is None or after_revision is None:
        diagnostics.append(
            _diagnostic(
                diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
                before_revision=before_revision,
                after_revision=after_revision,
                path="",
                before_value=before_revision,
                after_value=after_revision,
                reason=(
                    "declared before and after revisions are required; "
                    "no latest revision is inferred."
                ),
            )
        )
        return _not_evaluated(before, after, before_records, after_records, diagnostics)

    if diagnostics:
        return _not_evaluated(before, after, before_records, after_records, diagnostics)

    before_map = {item.key: item for item in before_records}
    after_map = {item.key: item for item in after_records}
    before_only = sorted(set(before_map) - set(after_map))
    after_only = sorted(set(after_map) - set(before_map))

    conflicted_before: set[PairingKey] = set()
    conflicted_after: set[PairingKey] = set()

    before_by_identity = {(key.owner_identity, key.identity): key for key in before_only}
    after_by_identity = {(key.owner_identity, key.identity): key for key in after_only}
    for identity_key in sorted(set(before_by_identity) & set(after_by_identity)):
        b_key = before_by_identity[identity_key]
        a_key = after_by_identity[identity_key]
        conflicted_before.add(b_key)
        conflicted_after.add(a_key)
        diagnostics.append(
            _diagnostic(
                diagnostic_kind=DiagnosticKind.PAIRING_REFUSED,
                before_revision=before_revision,
                after_revision=after_revision,
                path=after_map[a_key].path,
                identity=b_key.identity,
                owner=before_map[b_key].owner,
                definition_kind=b_key.kind,
                before_value=before_map[b_key].kind,
                after_value=after_map[a_key].kind,
                reason="definition kind changed for the same owner and identity; pairing refuses.",
            )
        )
        diagnostics.append(
            _candidate(
                added=False,
                record=before_map[b_key],
                before_revision=before_revision,
                after_revision=after_revision,
                reason="kind mismatch; removed candidate pending an explicit mapping decision.",
            )
        )
        diagnostics.append(
            _candidate(
                added=True,
                record=after_map[a_key],
                before_revision=before_revision,
                after_revision=after_revision,
                reason="kind mismatch; added candidate pending an explicit mapping decision.",
            )
        )

    def _signature(
        key: PairingKey, records: dict[PairingKey, DefinitionRecord]
    ) -> tuple[str, str, str]:
        return (key.owner_identity, records[key].version, key.kind)

    unmatched_before = [key for key in before_only if key not in conflicted_before]
    unmatched_after = [key for key in after_only if key not in conflicted_after]
    before_groups: dict[tuple[str, str, str], list[PairingKey]] = {}
    after_groups: dict[tuple[str, str, str], list[PairingKey]] = {}
    for key in unmatched_before:
        before_groups.setdefault(_signature(key, before_map), []).append(key)
    for key in unmatched_after:
        after_groups.setdefault(_signature(key, after_map), []).append(key)

    for signature in sorted(set(before_groups) & set(after_groups)):
        b_keys = before_groups[signature]
        a_keys = after_groups[signature]
        conflicted_before.update(b_keys)
        conflicted_after.update(a_keys)
        diagnostics.append(
            _diagnostic(
                diagnostic_kind=DiagnosticKind.PAIRING_REFUSED,
                before_revision=before_revision,
                after_revision=after_revision,
                path=after_map[a_keys[0]].path,
                identity="",
                owner=before_map[b_keys[0]].owner,
                definition_kind=signature[2],
                before_value=[before_map[key].identity for key in b_keys],
                after_value=[after_map[key].identity for key in a_keys],
                reason=(
                    "unmatched definitions share owner, version and kind; "
                    "identity mapping is ambiguous."
                ),
            )
        )
        for key in b_keys:
            diagnostics.append(
                _candidate(
                    added=False,
                    record=before_map[key],
                    before_revision=before_revision,
                    after_revision=after_revision,
                    reason="identity mapping is ambiguous; removed candidate only.",
                )
            )
        for key in a_keys:
            diagnostics.append(
                _candidate(
                    added=True,
                    record=after_map[key],
                    before_revision=before_revision,
                    after_revision=after_revision,
                    reason="identity mapping is ambiguous; added candidate only.",
                )
            )

    if diagnostics:
        return _not_evaluated(before, after, before_records, after_records, diagnostics)

    common = sorted(set(before_map) & set(after_map))
    clean_removed = sorted(set(before_only))
    clean_added = sorted(set(after_only))
    for key in clean_removed:
        diagnostics.append(
            _candidate(
                added=False,
                record=before_map[key],
                before_revision=before_revision,
                after_revision=after_revision,
                reason=(
                    "definition exists on the declared before revision only; "
                    "impact is not evaluated here."
                ),
            )
        )
    for key in clean_added:
        diagnostics.append(
            _candidate(
                added=True,
                record=after_map[key],
                before_revision=before_revision,
                after_revision=after_revision,
                reason=(
                    "definition exists on the declared after revision only; "
                    "impact is not evaluated here."
                ),
            )
        )
    report = DiffReport(
        status=ReportStatus.EVALUATED,
        before_revision=before_revision,
        after_revision=after_revision,
        before_ir_format=_ir_format(before.document),
        after_ir_format=_ir_format(after.document),
        diagnostics=_sort_diagnostics(diagnostics),
        paired_keys=tuple(common),
        removed_candidates=tuple(clean_removed),
        added_candidates=tuple(clean_added),
    )
    return PairingResult(
        report=report,
        pairs=tuple(DefinitionPair(key, before_map[key], after_map[key]) for key in common),
        removed=tuple(before_map[key] for key in clean_removed),
        added=tuple(after_map[key] for key in clean_added),
    )


__all__ = [
    "DEFINITION_SECTIONS",
    "DeclaredRevision",
    "PairingInputError",
    "PairingResult",
    "extract_definitions",
    "pair_revisions",
]
