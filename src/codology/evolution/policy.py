"""Directional compatibility policy over canonical semantic diff reports.

Two surfaces receive independent verdicts: wire (new reader reads old valid
data) and source (old call site built against the new generated package). The
reverse wire direction is never inferred from the forward verdict. Every policy
input is explicit and evidence-bound; missing, ambiguous or out-of-scope inputs
produce ``not_evaluated`` rather than a default success.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, cast

from codology.evolution.api import DiffResult, DiffStatus
from codology.evolution.report import DiagnosticKind, ReadDirection, ReportStatus
from codology.model.structural_ir_export import canonical_structural_ir_bytes

POLICY_RESULT_FORMAT: Final = "codology.evolution.policy-result/1"
WIRE_DIRECTION: Final = "new_reads_old"
SOURCE_DIRECTION: Final = "old_call_site_against_new_package"
REVERSE_DIRECTION: Final = "not_promised"

_WIRE_GROUPS: Final = frozenset(
    {"field_constraint", "presence", "domain_scalar_enum", "unit_scale", "link"}
)
_METADATA_GROUPS: Final = frozenset({"export", "interface", "composition"})


class Verdict(StrEnum):
    """One evaluated compatibility surface."""

    PASS = "pass"
    VIOLATION = "violation"
    NOT_EVALUATED = "not_evaluated"


class Decision(StrEnum):
    """Machine-readable CI disposition."""

    NO_VIOLATION = "no_violation"
    VIOLATION = "violation"
    NOT_EVALUATED = "not_evaluated"


class UnknownFieldPolicy(StrEnum):
    """Declared handling of a field unknown to the reading or writing side."""

    REJECT = "reject"
    IGNORE = "ignore"
    PRESERVE = "preserve"
    NOT_APPLICABLE = "not_applicable"


class MetadataPolicy(StrEnum):
    """Declared handling of module/export/contract pin changes."""

    BLOCK = "block"
    REVIEW = "review"
    NOT_APPLICABLE = "not_applicable"


class MajorBumpPolicy(StrEnum):
    """Declared handling of violations observed at a new major revision."""

    BLOCK = "block"
    REPORT = "report"


class SourceAction(StrEnum):
    """Whether a source/API violation blocks or is only reported."""

    BLOCK = "block"
    REPORT = "report"


class ReadOutcome(StrEnum):
    """Observed outcome of a declared wire read probe."""

    PASS = "pass"
    FAIL = "fail"


class BuildOutcome(StrEnum):
    """Observed outcome of building an old call site against a new package."""

    PASS = "pass"
    FAIL = "fail"


@dataclass(frozen=True, slots=True)
class SupportScope:
    """IR formats and reader versions allowed to be checked."""

    ir_formats: tuple[str, ...]
    reader_versions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SourcePolicy:
    """Declared source/API surfaces and their blocking action."""

    surfaces: tuple[str, ...]
    on_violation: SourceAction


@dataclass(frozen=True, slots=True)
class WireReadEvidence:
    """One observed read probe of an old valid payload by a declared new reader."""

    reader_version: str
    payload_revision: str
    ir_format: str
    outcome: ReadOutcome
    reason: str = ""


@dataclass(frozen=True, slots=True)
class SourceBuildEvidence:
    """One observed build of a declared old call site against a new package."""

    surface: str
    call_site_version: str
    package_version: str
    outcome: BuildOutcome
    reason: str = ""


@dataclass(frozen=True, slots=True)
class PolicyInput:
    """Complete, explicit policy inputs for one directional evaluation."""

    before_revision: str
    after_revision: str
    before_reader_version: str
    after_reader_version: str
    support: SupportScope
    unknown_field_read: UnknownFieldPolicy
    unknown_field_write: UnknownFieldPolicy
    metadata_change: MetadataPolicy
    major_bump: MajorBumpPolicy
    source_policy: SourcePolicy
    wire_read_evidence: tuple[WireReadEvidence, ...] = ()
    source_evidence: tuple[SourceBuildEvidence, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Return a canonical JSON-able representation of declared inputs."""
        return _canonical_object(
            {
                "beforeRevision": self.before_revision,
                "afterRevision": self.after_revision,
                "beforeReaderVersion": self.before_reader_version,
                "afterReaderVersion": self.after_reader_version,
                "supportedIrFormats": list(self.support.ir_formats),
                "supportedReaderVersions": list(self.support.reader_versions),
                "unknownFieldRead": self.unknown_field_read.value,
                "unknownFieldWrite": self.unknown_field_write.value,
                "metadataChange": self.metadata_change.value,
                "majorBump": self.major_bump.value,
                "sourcePolicy": {
                    "surfaces": list(self.source_policy.surfaces),
                    "onViolation": self.source_policy.on_violation.value,
                },
                "wireReadEvidence": [
                    {
                        "readerVersion": item.reader_version,
                        "payloadRevision": item.payload_revision,
                        "irFormat": item.ir_format,
                        "outcome": item.outcome.value,
                        "reason": item.reason,
                    }
                    for item in self.wire_read_evidence
                ],
                "sourceEvidence": [
                    {
                        "surface": item.surface,
                        "callSiteVersion": item.call_site_version,
                        "packageVersion": item.package_version,
                        "outcome": item.outcome.value,
                        "reason": item.reason,
                    }
                    for item in self.source_evidence
                ],
            }
        )


@dataclass(frozen=True, slots=True)
class SurfaceVerdict:
    """Verdict and reasons for one declared source/API surface."""

    surface: str
    verdict: Verdict
    reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return _canonical_object(
            {"surface": self.surface, "verdict": self.verdict.value, "reasons": list(self.reasons)}
        )


@dataclass(frozen=True, slots=True)
class PolicyResult:
    """Machine-readable directional policy outcome bound to one diff result."""

    status: Decision
    wire: Verdict
    source: Verdict
    diagnostics: tuple[str, ...]
    source_surfaces: tuple[SurfaceVerdict, ...] = ()
    reported_breakages: tuple[str, ...] = ()
    inputs: PolicyInput | None = None
    diff: DiffResult | None = None

    def to_dict(self) -> dict[str, object]:
        """Return a canonical, JSON-serializable policy result with its diff."""
        payload: dict[str, object] = {
            "format": POLICY_RESULT_FORMAT,
            "status": self.status.value,
            "directions": {
                "wire": WIRE_DIRECTION,
                "source": SOURCE_DIRECTION,
                "reverseWire": REVERSE_DIRECTION,
            },
            "verdicts": {"wire": self.wire.value, "source": self.source.value},
            "sourceSurfaces": [item.to_dict() for item in self.source_surfaces],
            "reportedBreakages": list(self.reported_breakages),
            "diagnostics": list(self.diagnostics),
            "inputs": self.inputs.to_dict() if self.inputs is not None else None,
            "diff": self.diff.to_dict() if self.diff is not None else None,
        }
        return _canonical_object(payload)

    def canonical_bytes(self) -> bytes:
        """Return byte-exact compact UTF-8 JSON for this policy result."""
        return canonical_structural_ir_bytes(self.to_dict())


def _canonical_object(members: Mapping[str, object]) -> dict[str, object]:
    return dict(sorted(members.items(), key=lambda item: item[0].encode("utf-16-be")))


def _dedupe(items: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def _revision_major(revision: str) -> int | None:
    if revision.strip().lower() == "latest":
        return None
    parts = revision.split(".")
    if len(parts) != 3 or not all(
        part and all(char in "0123456789" for char in part) for part in parts
    ):
        return None
    major = int(parts[0])
    return major if major > 0 else None


def _is_declared_name(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip().lower() != "latest"


def _not_evaluated(
    reasons: Sequence[str],
    *,
    inputs: PolicyInput | None = None,
    diff: DiffResult | None = None,
    source_surfaces: tuple[SurfaceVerdict, ...] = (),
) -> PolicyResult:
    return PolicyResult(
        status=Decision.NOT_EVALUATED,
        wire=Verdict.NOT_EVALUATED,
        source=Verdict.NOT_EVALUATED,
        diagnostics=_dedupe(tuple(reasons)),
        source_surfaces=source_surfaces,
        inputs=inputs,
        diff=diff,
    )


def _input_reasons(item: PolicyInput) -> tuple[str, ...]:
    reasons: list[str] = []
    before_major = _revision_major(item.before_revision)
    after_major = _revision_major(item.after_revision)
    if before_major is None:
        reasons.append("declared before revision must be an explicit numeric major.minor.patch")
    if after_major is None:
        reasons.append("declared after revision must be an explicit numeric major.minor.patch")
    if not _is_declared_name(item.before_reader_version):
        reasons.append("declared before reader version is missing or uses a moving label")
    if not _is_declared_name(item.after_reader_version):
        reasons.append("declared after reader version is missing or uses a moving label")
    if not item.support.ir_formats or not all(
        _is_declared_name(value) for value in item.support.ir_formats
    ):
        reasons.append("declared support scope must list at least one IR format")
    if not item.support.reader_versions or not all(
        _is_declared_name(value) for value in item.support.reader_versions
    ):
        reasons.append("declared support scope must list at least one reader version")
    if item.before_reader_version not in item.support.reader_versions:
        reasons.append("before reader version is outside the declared support scope")
    if item.after_reader_version not in item.support.reader_versions:
        reasons.append("after reader version is outside the declared support scope")
    if not item.source_policy.surfaces or not all(
        _is_declared_name(value) for value in item.source_policy.surfaces
    ):
        reasons.append("declared source policy must list at least one surface")
    return tuple(reasons)


def _diff_reasons(item: PolicyInput, diff_result: DiffResult) -> tuple[str, ...]:
    if diff_result.status is DiffStatus.NOT_EVALUATED:
        return ("diff itself was not evaluated",)
    report = diff_result.report
    if report.status is not ReportStatus.EVALUATED:
        return ("diff report is not evaluated",)
    reasons: list[str] = []
    if report.before_revision != item.before_revision:
        reasons.append("declared before revision does not match the diff report")
    if report.after_revision != item.after_revision:
        reasons.append("declared after revision does not match the diff report")
    for label, value in (
        ("before", report.before_ir_format),
        ("after", report.after_ir_format),
    ):
        if value is None or value not in item.support.ir_formats:
            reasons.append(f"{label} IR format is outside the declared support scope")
    for diagnostic in report.diagnostics:
        if diagnostic.diagnostic_kind in (
            DiagnosticKind.NOT_EVALUATED,
            DiagnosticKind.PAIRING_REFUSED,
        ):
            reasons.append(f"diff diagnostic not evaluated: {diagnostic.reason}")
    return _dedupe(tuple(reasons))


def _wire_verdict(
    item: PolicyInput, diff_result: DiffResult
) -> tuple[Verdict, tuple[str, ...], tuple[str, ...]]:
    """Return (verdict, diagnostics, reported breakages) for new reader / old data."""
    report = diff_result.report
    undetermined: list[str] = []
    violations: list[str] = []
    reported: list[str] = []
    candidates = [
        entry
        for entry in item.wire_read_evidence
        if entry.reader_version == item.after_reader_version
        and entry.payload_revision == item.before_revision
        and entry.ir_format == report.after_ir_format
        and entry.ir_format in item.support.ir_formats
    ]
    if not candidates:
        undetermined.append(
            "no declared wire read evidence for the declared reader, payload revision and IR format"
        )
    else:
        first = candidates[0]
        if any(entry != first for entry in candidates[1:]):
            undetermined.append("conflicting declared wire read evidence")
        elif first.outcome is ReadOutcome.FAIL:
            violations.append(f"wire read failed: {first.reason or 'declared probe failure'}")

    for diagnostic in report.diagnostics:
        kind = diagnostic.delta_kind
        group = diagnostic.delta_group
        path = diagnostic.path
        if diagnostic.diagnostic_kind in (
            DiagnosticKind.DEFINITION_REMOVED,
            DiagnosticKind.DEFINITION_ADDED,
        ):
            if diagnostic.diagnostic_kind is DiagnosticKind.DEFINITION_REMOVED:
                violations.append(f"definition removed under the declared revision: {path}")
            else:
                reported.append(f"definition added: {path}")
            continue
        if kind is None or group is None:
            continue
        citation = f"{kind} {path}: {diagnostic.reason}".rstrip(": ")
        if group in _METADATA_GROUPS and diagnostic.read_direction is ReadDirection.NOT_APPLICABLE:
            if item.metadata_change is MetadataPolicy.BLOCK:
                violations.append(f"metadata change blocked: {citation}")
            elif item.metadata_change is MetadataPolicy.REVIEW:
                reported.append(f"metadata change requires review: {citation}")
            else:
                undetermined.append(f"metadata change has no declared policy: {citation}")
            continue
        if group not in _WIRE_GROUPS:
            undetermined.append(f"delta group outside the declared wire scope: {citation}")
            continue
        if diagnostic.undetermined:
            undetermined.append(f"delta impact undetermined: {citation}")
            continue
        if kind == "field_removed":
            if item.unknown_field_read is UnknownFieldPolicy.NOT_APPLICABLE:
                undetermined.append(
                    f"field removal has no declared unknown-field read policy: {citation}"
                )
            elif item.unknown_field_read is UnknownFieldPolicy.REJECT:
                violations.append(f"same-major wire violation: {citation}")
            else:
                reported.append(f"field removed under declared unknown-field tolerance: {citation}")
            continue
        if kind == "field_added":
            after_fields = _as_object_mapping(diagnostic.after_value)
            required = after_fields is not None and after_fields.get("required") is True
            if required:
                violations.append(f"required field added for old data: {citation}")
            else:
                reported.append(f"optional field added: {citation}")
            continue
        if diagnostic.read_direction is ReadDirection.OLD_TO_NEW:
            reported.append(f"reverse-direction delta (not promised): {citation}")
            continue
        if diagnostic.read_direction in (
            ReadDirection.NEW_TO_OLD,
            ReadDirection.NOT_APPLICABLE,
        ):
            violations.append(f"same-major wire violation: {citation}")

    verdict = (
        Verdict.NOT_EVALUATED if undetermined else Verdict.VIOLATION if violations else Verdict.PASS
    )
    return verdict, _dedupe(tuple((*undetermined, *violations))), _dedupe(tuple(reported))


def _source_verdict(
    item: PolicyInput,
) -> tuple[Verdict, tuple[SurfaceVerdict, ...], tuple[str, ...]]:
    """Return (verdict, per-surface verdicts, diagnostics) from declared build evidence."""
    surfaces: list[SurfaceVerdict] = []
    diagnostics: list[str] = []
    for surface in item.source_policy.surfaces:
        candidates = [
            entry
            for entry in item.source_evidence
            if entry.surface == surface
            and entry.call_site_version == item.before_reader_version
            and entry.package_version == item.after_revision
        ]
        if not candidates:
            surfaces.append(
                SurfaceVerdict(
                    surface,
                    Verdict.NOT_EVALUATED,
                    ("no declared build evidence for this surface, call site and package",),
                )
            )
            diagnostics.append(f"source surface {surface}: no matching declared build evidence")
            continue
        first = candidates[0]
        if any(entry != first for entry in candidates[1:]):
            surfaces.append(
                SurfaceVerdict(surface, Verdict.NOT_EVALUATED, ("conflicting build evidence",))
            )
            diagnostics.append(f"source surface {surface}: conflicting declared build evidence")
            continue
        if first.outcome is BuildOutcome.FAIL:
            reason = first.reason or "declared build failure"
            surfaces.append(SurfaceVerdict(surface, Verdict.VIOLATION, (reason,)))
            diagnostics.append(f"source surface {surface}: {reason}")
        else:
            surfaces.append(SurfaceVerdict(surface, Verdict.PASS))
    if any(surface.verdict is Verdict.NOT_EVALUATED for surface in surfaces):
        return Verdict.NOT_EVALUATED, tuple(surfaces), _dedupe(tuple(diagnostics))
    if any(surface.verdict is Verdict.VIOLATION for surface in surfaces):
        return Verdict.VIOLATION, tuple(surfaces), _dedupe(tuple(diagnostics))
    return Verdict.PASS, tuple(surfaces), _dedupe(tuple(diagnostics))


def evaluate_policy(item: PolicyInput, diff_result: DiffResult) -> PolicyResult:
    """Evaluate directional wire and source verdicts with explicit blocking rules.

    The forward wire direction is ``new_reads_old``; the reverse direction is
    never inferred. ``not_evaluated`` dominates whenever an input, evidence
    binding, undetermined delta or diff evaluation is incomplete.
    """
    reasons = list(_input_reasons(item))
    reasons.extend(_diff_reasons(item, diff_result))
    if reasons:
        return _not_evaluated(reasons, inputs=item, diff=diff_result)

    before_major = _revision_major(item.before_revision)
    after_major = _revision_major(item.after_revision)
    assert before_major is not None and after_major is not None
    if after_major < before_major:
        return _not_evaluated(
            ("after major is lower than before major; downgrade is not evaluated",),
            inputs=item,
            diff=diff_result,
        )

    wire, wire_diagnostics, report_items = _wire_verdict(item, diff_result)
    reported = list(report_items)
    source, surfaces, source_diagnostics = _source_verdict(item)
    all_diagnostics = _dedupe((*wire_diagnostics, *source_diagnostics))

    same_major = before_major == after_major
    blocking = False
    if same_major:
        blocking = wire is Verdict.VIOLATION or (
            source is Verdict.VIOLATION and item.source_policy.on_violation is SourceAction.BLOCK
        )
    elif item.major_bump is MajorBumpPolicy.BLOCK:
        blocking = wire is Verdict.VIOLATION or source is Verdict.VIOLATION
    else:
        for text in (*wire_diagnostics, *source_diagnostics):
            reported.append(f"major bump report: {text}")

    if item.unknown_field_write is UnknownFieldPolicy.REJECT and any(
        diagnostic.delta_kind == "field_added" for diagnostic in diff_result.report.diagnostics
    ):
        reported.append(
            "reverse-direction write policy rejects new fields unknown to old readers; "
            "old-reads-new is not promised and cannot be inferred from the forward verdict"
        )

    if wire is Verdict.NOT_EVALUATED or source is Verdict.NOT_EVALUATED:
        status = Decision.NOT_EVALUATED
    elif blocking:
        status = Decision.VIOLATION
    else:
        status = Decision.NO_VIOLATION

    return PolicyResult(
        status=status,
        wire=wire,
        source=source,
        diagnostics=all_diagnostics,
        source_surfaces=surfaces,
        reported_breakages=_dedupe(tuple(reported)),
        inputs=item,
        diff=diff_result,
    )


def _as_object_mapping(value: object) -> Mapping[str, object] | None:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else None


def _parse_enum[E: StrEnum](value: object, enum_type: type[E]) -> E | None:
    if isinstance(value, str):
        try:
            return enum_type(value)
        except ValueError:
            return None
    return None


def _parse_text(value: object) -> str | None:
    return cast(str, value).strip() if _is_declared_name(value) else None


def _parse_text_tuple(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list):
        return None
    parsed = [_parse_text(item) for item in cast(list[object], value)]
    if not parsed or any(item is None for item in parsed):
        return None
    return tuple(cast(str, item) for item in parsed)


def _parse_reason(mapping: Mapping[str, object]) -> str:
    value = mapping.get("reason")
    return value if isinstance(value, str) else ""


def _parse_evidence_list(
    value: object, label: str, errors: list[str]
) -> list[Mapping[str, object]]:
    if not isinstance(value, list):
        errors.append(f"missing or invalid {label}")
        return []
    parsed: list[Mapping[str, object]] = []
    for index, item in enumerate(cast(list[object], value)):
        mapping = _as_object_mapping(item)
        if mapping is None:
            errors.append(f"invalid {label}[{index}]: entry must be a JSON object")
            continue
        parsed.append(mapping)
    return parsed


def parse_policy_input(
    document: Mapping[str, object],
) -> tuple[PolicyInput | None, tuple[str, ...]]:
    """Parse an explicit camelCase policy document; never fill missing defaults."""
    errors: list[str] = []

    def text(key: str) -> str:
        value = _parse_text(document.get(key))
        if value is None:
            errors.append(f"missing or invalid {key}")
            return ""
        return value

    def enum[E: StrEnum](key: str, enum_type: type[E]) -> E | None:
        value = _parse_enum(document.get(key), enum_type)
        if value is None:
            errors.append(f"missing or invalid {key}")
        return value

    before_revision = text("beforeRevision")
    after_revision = text("afterRevision")
    before_reader_version = text("beforeReaderVersion")
    after_reader_version = text("afterReaderVersion")
    unknown_read = enum("unknownFieldRead", UnknownFieldPolicy)
    unknown_write = enum("unknownFieldWrite", UnknownFieldPolicy)
    metadata_change = enum("metadataChange", MetadataPolicy)
    major_bump = enum("majorBump", MajorBumpPolicy)

    support_raw = _as_object_mapping(document.get("support"))
    support: SupportScope | None = None
    if support_raw is None:
        errors.append("missing or invalid support")
    else:
        ir_formats = _parse_text_tuple(support_raw.get("irFormats"))
        reader_versions = _parse_text_tuple(support_raw.get("readerVersions"))
        if ir_formats is None:
            errors.append("missing or invalid support.irFormats")
        if reader_versions is None:
            errors.append("missing or invalid support.readerVersions")
        if ir_formats is not None and reader_versions is not None:
            support = SupportScope(ir_formats, reader_versions)

    source_raw = _as_object_mapping(document.get("sourcePolicy"))
    source_policy: SourcePolicy | None = None
    if source_raw is None:
        errors.append("missing or invalid sourcePolicy")
    else:
        surfaces = _parse_text_tuple(source_raw.get("surfaces"))
        action = _parse_enum(source_raw.get("onViolation"), SourceAction)
        if surfaces is None:
            errors.append("missing or invalid sourcePolicy.surfaces")
        if action is None:
            errors.append("missing or invalid sourcePolicy.onViolation")
        if surfaces is not None and action is not None:
            source_policy = SourcePolicy(surfaces, action)

    wire_evidence: list[WireReadEvidence] = []
    for entry in _parse_evidence_list(
        document.get("wireReadEvidence", []), "wireReadEvidence", errors
    ):
        outcome = _parse_enum(entry.get("outcome"), ReadOutcome)
        reader = _parse_text(entry.get("readerVersion"))
        payload_revision = _parse_text(entry.get("payloadRevision"))
        ir_format = _parse_text(entry.get("irFormat"))
        if outcome is None or reader is None or payload_revision is None or ir_format is None:
            errors.append("invalid wireReadEvidence entry")
            continue
        wire_evidence.append(
            WireReadEvidence(reader, payload_revision, ir_format, outcome, _parse_reason(entry))
        )

    build_evidence: list[SourceBuildEvidence] = []
    for entry in _parse_evidence_list(document.get("sourceEvidence", []), "sourceEvidence", errors):
        outcome = _parse_enum(entry.get("outcome"), BuildOutcome)
        surface = _parse_text(entry.get("surface"))
        call_site = _parse_text(entry.get("callSiteVersion"))
        package = _parse_text(entry.get("packageVersion"))
        if outcome is None or surface is None or call_site is None or package is None:
            errors.append("invalid sourceEvidence entry")
            continue
        build_evidence.append(
            SourceBuildEvidence(surface, call_site, package, outcome, _parse_reason(entry))
        )

    if (
        errors
        or support is None
        or source_policy is None
        or unknown_read is None
        or unknown_write is None
        or metadata_change is None
        or major_bump is None
    ):
        return None, _dedupe(tuple(errors))

    return (
        PolicyInput(
            before_revision=before_revision,
            after_revision=after_revision,
            before_reader_version=before_reader_version,
            after_reader_version=after_reader_version,
            support=support,
            unknown_field_read=unknown_read,
            unknown_field_write=unknown_write,
            metadata_change=metadata_change,
            major_bump=major_bump,
            source_policy=source_policy,
            wire_read_evidence=tuple(wire_evidence),
            source_evidence=tuple(build_evidence),
        ),
        (),
    )


__all__ = [
    "POLICY_RESULT_FORMAT",
    "REVERSE_DIRECTION",
    "SOURCE_DIRECTION",
    "WIRE_DIRECTION",
    "BuildOutcome",
    "Decision",
    "MajorBumpPolicy",
    "MetadataPolicy",
    "PolicyInput",
    "PolicyResult",
    "ReadOutcome",
    "SourceAction",
    "SourceBuildEvidence",
    "SourcePolicy",
    "SupportScope",
    "SurfaceVerdict",
    "UnknownFieldPolicy",
    "Verdict",
    "WireReadEvidence",
    "evaluate_policy",
    "parse_policy_input",
]
