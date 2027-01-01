"""Directional compatibility policy: separate wire/source verdicts and CLI exits."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from codology.evolution import (
    Decision,
    DiffStatus,
    MajorBumpPolicy,
    MetadataPolicy,
    PolicyInput,
    SourceAction,
    SourcePolicy,
    SupportScope,
    UnknownFieldPolicy,
    Verdict,
    diff_ir,
    evaluate_policy,
    parse_policy_input,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "conformance" / "evolution" / "fixtures" / "pinned"
VARIANTS = ROOT / "tests" / "fixtures" / "evolution" / "policy"
SAME_MAJOR_VARIANT = VARIANTS / "c-same-major.ir.json"
MANIFEST = PIN / "manifest.json"
IR_FORMAT = "codology.ir.minimal/2"
READER_BEFORE = "reader-1.0"
READER_AFTER = "reader-1.1"
RUST_AB_ERROR = (
    "E0063: missing field `safety_stock` in initializer of `replenishment_domain::Product`"
)
PRODUCT_FIELD_ROOT = "/objectTypes/replenishment.catalog/replenishment.product/fields"

type _Object = dict[str, object]


def _read_object(path: Path) -> _Object:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(_Object, value)


def _diff(before: Path, after: Path, before_revision: str, after_revision: str) -> Any:
    result = diff_ir(
        _read_object(before),
        _read_object(after),
        before_revision=before_revision,
        after_revision=after_revision,
    )
    assert result.status is DiffStatus.CHANGED
    return result


def _wire_evidence(
    reader_version: str = READER_AFTER,
    payload_revision: str = "1.0.0",
    ir_format: str = IR_FORMAT,
    outcome: str = "pass",
    reason: str = "B reads A valid payload; absent safety_stock preserved",
) -> dict[str, object]:
    return {
        "readerVersion": reader_version,
        "payloadRevision": payload_revision,
        "irFormat": ir_format,
        "outcome": outcome,
        "reason": reason,
    }


def _source_evidence(
    surface: str = "rust",
    call_site_version: str = READER_BEFORE,
    package_version: str = "1.0.0",
    outcome: str = "fail",
    reason: str = RUST_AB_ERROR,
) -> dict[str, object]:
    return {
        "surface": surface,
        "callSiteVersion": call_site_version,
        "packageVersion": package_version,
        "outcome": outcome,
        "reason": reason,
    }


def _policy_doc(
    *,
    before: str = "1.0.0",
    after: str = "1.0.0",
    reader_before: str = READER_BEFORE,
    reader_after: str = READER_AFTER,
    ir_formats: tuple[str, ...] = (IR_FORMAT,),
    reader_versions: tuple[str, ...] = (READER_BEFORE, READER_AFTER),
    unknown_read: str = "reject",
    unknown_write: str = "reject",
    metadata: str = "review",
    major_bump: str = "report",
    source_action: str = "block",
    surfaces: tuple[str, ...] = ("rust", "typescript"),
    wire_evidence: tuple[dict[str, object], ...] | None = None,
    source_evidence: tuple[dict[str, object], ...] | None = None,
) -> dict[str, object]:
    if wire_evidence is None:
        wire_evidence = (_wire_evidence(payload_revision=before),)
    if source_evidence is None:
        source_evidence = (
            _source_evidence(package_version=after, outcome="fail", reason=RUST_AB_ERROR),
            _source_evidence(
                surface="typescript", package_version=after, outcome="pass", reason="tsc exit 0"
            ),
        )
    return {
        "beforeRevision": before,
        "afterRevision": after,
        "beforeReaderVersion": reader_before,
        "afterReaderVersion": reader_after,
        "support": {"irFormats": list(ir_formats), "readerVersions": list(reader_versions)},
        "unknownFieldRead": unknown_read,
        "unknownFieldWrite": unknown_write,
        "metadataChange": metadata,
        "majorBump": major_bump,
        "sourcePolicy": {"surfaces": list(surfaces), "onViolation": source_action},
        "wireReadEvidence": list(wire_evidence),
        "sourceEvidence": list(source_evidence),
    }


def _cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "codology.evolution.cli", *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _policy_cli(
    tmp_path: Path,
    before: Path,
    after: Path,
    policy: _Object,
    *,
    before_revision: str = "1.0.0",
    after_revision: str = "1.0.0",
    human: bool = False,
) -> tuple[subprocess.CompletedProcess[str], _Object | None]:
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(json.dumps(policy), encoding="utf-8")
    args = [
        "policy",
        "--before-ir",
        str(before),
        "--after-ir",
        str(after),
        "--before-revision",
        before_revision,
        "--after-revision",
        after_revision,
        "--policy",
        str(policy_path),
    ]
    if not human:
        args.append("--json")
    completed = _cli(*args)
    payload = cast(_Object, json.loads(completed.stdout)) if not human else None
    return completed, payload


def _policy_from_doc(doc: _Object, diff: Any) -> Any:
    parsed, errors = parse_policy_input(doc)
    assert parsed is not None, errors
    return evaluate_policy(parsed, diff)


def test_a_to_b_wire_pass_and_source_violation_are_separate() -> None:
    diff = _diff(PIN / "a/ir.json", PIN / "b/ir.json", "1.0.0", "1.0.0")
    result = _policy_from_doc(_policy_doc(), diff)

    assert result.wire is Verdict.PASS
    assert result.source is Verdict.VIOLATION
    assert result.status is Decision.VIOLATION
    payload = result.to_dict()
    assert payload["verdicts"] == {"wire": "pass", "source": "violation"}
    assert payload["directions"]["reverseWire"] == "not_promised"
    surfaces = cast(list[_Object], payload["sourceSurfaces"])
    rust = next(item for item in surfaces if item["surface"] == "rust")
    ts = next(item for item in surfaces if item["surface"] == "typescript")
    assert rust["verdict"] == "violation" and RUST_AB_ERROR in cast(list[str], rust["reasons"])
    assert ts["verdict"] == "pass"
    assert payload["diff"] == diff.to_dict()
    assert result.canonical_bytes() == canonical_structural_ir_bytes(payload)

    reported = _policy_from_doc(_policy_doc(source_action="report"), diff)
    assert reported.wire is Verdict.PASS
    assert reported.source is Verdict.VIOLATION
    assert reported.status is Decision.NO_VIOLATION
    assert any(RUST_AB_ERROR in text for text in reported.diagnostics)


def test_cli_policy_exit_3_on_blocking_source_and_exit_1_on_report_only(tmp_path: Path) -> None:
    before = PIN / "a/ir.json"
    after = PIN / "b/ir.json"
    blocked, blocked_payload = _policy_cli(tmp_path, before, after, _policy_doc())
    assert blocked.returncode == 3, blocked.stderr
    assert blocked_payload is not None
    assert blocked_payload["status"] == "violation"
    assert blocked_payload["verdicts"] == {"wire": "pass", "source": "violation"}

    reported, reported_payload = _policy_cli(
        tmp_path, before, after, _policy_doc(source_action="report")
    )
    assert reported.returncode == 1, reported.stderr
    assert reported_payload is not None
    assert reported_payload["status"] == "no_violation"
    assert reported_payload["verdicts"] == {"wire": "pass", "source": "violation"}

    human, _ = _policy_cli(tmp_path, before, after, _policy_doc(), human=True)
    assert human.returncode == 3
    assert "wire=pass source=violation" in human.stdout
    assert RUST_AB_ERROR in human.stdout


def test_c_like_same_major_variant_blocked_citing_target_stock_removed(tmp_path: Path) -> None:
    manifest = _read_object(MANIFEST)
    files = cast(_Object, manifest["files"])
    c_hash = cast(_Object, files["c/ir.json"])["sha256"]
    assert hashlib.sha256((PIN / "c/ir.json").read_bytes()).hexdigest() == c_hash

    before = PIN / "a/ir.json"
    after = SAME_MAJOR_VARIANT
    diff = _diff(before, after, "1.0.0", "1.0.0")
    doc = _policy_doc(
        source_evidence=(
            _source_evidence(outcome="pass", reason=""),
            _source_evidence(surface="typescript", outcome="pass", reason=""),
        )
    )
    result = _policy_from_doc(doc, diff)
    assert result.wire is Verdict.VIOLATION
    assert result.source is Verdict.PASS
    assert result.status is Decision.VIOLATION
    joined = "\n".join(result.diagnostics)
    assert "field_removed" in joined
    assert f"{PRODUCT_FIELD_ROOT}/target_stock" in joined
    assert "field_added" in joined and "reorder_target" in joined

    completed, payload = _policy_cli(tmp_path, before, after, doc)
    assert completed.returncode == 3, completed.stderr
    assert payload is not None and payload["status"] == "violation"
    assert payload["verdicts"] == {"wire": "violation", "source": "pass"}


def test_new_major_breaking_is_reported_not_silent_and_blocking_is_declared(tmp_path: Path) -> None:
    before = PIN / "a/ir.json"
    after = PIN / "c/ir.json"
    diff = _diff(before, after, "1.0.0", "2.0.0")
    c_source_evidence = (
        _source_evidence(
            package_version="2.0.0",
            outcome="fail",
            reason="E0609: no field `target_stock` on type `replenishment_domain::Product`",
        ),
        _source_evidence(
            surface="typescript",
            package_version="2.0.0",
            outcome="fail",
            reason="TS2339: Property 'target_stock' does not exist on type 'Product'",
        ),
    )
    doc = _policy_doc(
        after="2.0.0",
        major_bump="report",
        source_evidence=c_source_evidence,
    )
    result = _policy_from_doc(doc, diff)
    assert result.wire is Verdict.VIOLATION
    assert result.source is Verdict.VIOLATION
    assert result.status is Decision.NO_VIOLATION
    breakages = "\n".join(result.reported_breakages)
    assert "target_stock" in breakages
    assert "major bump report" in breakages
    assert "E0609" in breakages and "TS2339" in breakages

    completed, payload = _policy_cli(tmp_path, before, after, doc, after_revision="2.0.0")
    assert completed.returncode == 1, completed.stderr
    assert payload is not None and payload["status"] == "no_violation"
    assert payload["reportedBreakages"]

    blocked_doc = {**doc, "majorBump": "block"}
    blocked, blocked_payload = _policy_cli(
        tmp_path, before, after, blocked_doc, after_revision="2.0.0"
    )
    assert blocked.returncode == 3, blocked.stderr
    assert blocked_payload is not None and blocked_payload["status"] == "violation"


@pytest.mark.parametrize(
    ("mutation", "expected_diagnostic", "expected_verdicts"),
    [
        ("missing_unknown_field_read", "unknownFieldRead", "not_evaluated"),
        ("missing_support", "support", "not_evaluated"),
        ("moving_revision", "beforeRevision", "not_evaluated"),
        ("out_of_scope_format", "outside the declared support scope", "not_evaluated"),
        ("out_of_scope_reader", "outside the declared support scope", "not_evaluated"),
        ("missing_wire_evidence", "wire read evidence", "wire_only"),
        ("missing_source_evidence", "no matching declared build evidence", "source_only"),
        ("undeclared_unknown_field_on_removal", "unknown-field read policy", "wire_only"),
    ],
)
def test_missing_or_out_of_scope_inputs_are_not_evaluated_and_exit_2(
    tmp_path: Path, mutation: str, expected_diagnostic: str, expected_verdicts: str
) -> None:
    before = PIN / "a/ir.json"
    after = (
        SAME_MAJOR_VARIANT
        if mutation == "undeclared_unknown_field_on_removal"
        else PIN / "b/ir.json"
    )
    doc = _policy_doc()
    if mutation == "missing_unknown_field_read":
        del doc["unknownFieldRead"]
    elif mutation == "missing_support":
        del doc["support"]
    elif mutation == "moving_revision":
        doc["beforeRevision"] = "latest"
    elif mutation == "out_of_scope_format":
        doc["support"] = {
            "irFormats": ["codology.ir.minimal/1"],
            "readerVersions": [READER_BEFORE, READER_AFTER],
        }
    elif mutation == "out_of_scope_reader":
        doc["afterReaderVersion"] = "reader-9.9"
    elif mutation == "missing_wire_evidence":
        doc["wireReadEvidence"] = []
    elif mutation == "missing_source_evidence":
        doc["sourceEvidence"] = [_source_evidence()]
    elif mutation == "undeclared_unknown_field_on_removal":
        doc["unknownFieldRead"] = "not_applicable"

    completed, payload = _policy_cli(tmp_path, before, after, doc)
    assert completed.returncode == 2, completed.stderr
    assert payload is not None
    assert payload["status"] == "not_evaluated"
    verdicts = cast(_Object, payload["verdicts"])
    if expected_verdicts == "wire_only":
        assert verdicts["wire"] == "not_evaluated"
    elif expected_verdicts == "source_only":
        assert verdicts["source"] == "not_evaluated"
    else:
        assert verdicts == {"wire": "not_evaluated", "source": "not_evaluated"}
    assert any(expected_diagnostic in text for text in cast(list[str], payload["diagnostics"]))


@pytest.mark.parametrize(
    ("label", "expected_index"),
    [
        ("wire_mixed", "wireReadEvidence[1]"),
        ("source_mixed", "sourceEvidence[1]"),
        ("wire_all_corrupt", "wireReadEvidence[0]"),
        ("source_all_corrupt", "sourceEvidence[0]"),
    ],
)
def test_malformed_evidence_entry_refuses_evaluation_even_alongside_valid_records(
    tmp_path: Path, label: str, expected_index: str
) -> None:
    doc = _policy_doc()
    if label == "wire_mixed":
        doc["wireReadEvidence"] = [_wire_evidence(), "corrupt-wire-entry"]
    elif label == "source_mixed":
        doc["sourceEvidence"] = [_source_evidence(), None]
    elif label == "wire_all_corrupt":
        doc["wireReadEvidence"] = ["corrupt-wire-entry", 42]
    elif label == "source_all_corrupt":
        doc["sourceEvidence"] = [[], "corrupt-source-entry"]

    parsed, errors = parse_policy_input(doc)
    assert parsed is None
    assert any(expected_index in error and "must be a JSON object" in error for error in errors)

    completed, payload = _policy_cli(tmp_path, PIN / "a/ir.json", PIN / "b/ir.json", doc)
    assert completed.returncode == 2, completed.stderr
    assert payload is not None
    assert payload["status"] == "not_evaluated"
    assert payload["verdicts"] == {"wire": "not_evaluated", "source": "not_evaluated"}
    assert any(expected_index in text for text in cast(list[str], payload["diagnostics"]))


def test_all_valid_evidence_keeps_evaluated_verdicts() -> None:
    doc = _policy_doc()
    parsed, errors = parse_policy_input(doc)
    assert parsed is not None, errors
    assert len(parsed.wire_read_evidence) == 1
    assert len(parsed.source_evidence) == 2
    result = evaluate_policy(parsed, _diff(PIN / "a/ir.json", PIN / "b/ir.json", "1.0.0", "1.0.0"))
    assert result.wire is Verdict.PASS
    assert result.source is Verdict.VIOLATION
    assert result.status is Decision.VIOLATION


def test_missing_baseline_or_malformed_policy_is_not_evaluated_and_exit_2(tmp_path: Path) -> None:
    before = tmp_path / "does-not-exist.json"
    after = PIN / "b/ir.json"
    completed, payload = _policy_cli(tmp_path, before, after, _policy_doc())
    assert completed.returncode == 2
    assert payload is not None and payload["status"] == "not_evaluated"
    assert payload["verdicts"] == {"wire": "not_evaluated", "source": "not_evaluated"}

    bad_policy = tmp_path / "bad-policy.json"
    bad_policy.write_text("{not json", encoding="utf-8")
    bad = _cli(
        "policy",
        "--before-ir",
        str(PIN / "a/ir.json"),
        "--after-ir",
        str(after),
        "--before-revision",
        "1.0.0",
        "--after-revision",
        "1.0.0",
        "--policy",
        str(bad_policy),
        "--json",
    )
    assert bad.returncode == 2
    assert json.loads(bad.stdout)["status"] == "not_evaluated"


def test_reverse_wire_direction_is_not_promised_from_forward_pass() -> None:
    diff = _diff(PIN / "a/ir.json", PIN / "b/ir.json", "1.0.0", "1.0.0")
    result = _policy_from_doc(_policy_doc(unknown_write="reject"), diff)
    assert result.wire is Verdict.PASS
    assert set(result.to_dict()["verdicts"]) == {"wire", "source"}
    assert result.to_dict()["directions"]["reverseWire"] == "not_promised"
    assert any("old-reads-new is not promised" in text for text in result.reported_breakages)


def test_policy_inputs_require_explicit_declarations_without_defaults() -> None:
    diff = _diff(PIN / "a/ir.json", PIN / "b/ir.json", "1.0.0", "1.0.0")
    parsed, errors = parse_policy_input({})
    assert parsed is None and errors
    assert "missing or invalid beforeRevision" in errors

    manual = PolicyInput(
        before_revision="1.0.0",
        after_revision="1.0.0",
        before_reader_version="reader-1.0",
        after_reader_version="reader-9.9",
        support=SupportScope((IR_FORMAT,), (READER_BEFORE, READER_AFTER)),
        unknown_field_read=UnknownFieldPolicy.REJECT,
        unknown_field_write=UnknownFieldPolicy.REJECT,
        metadata_change=MetadataPolicy.REVIEW,
        major_bump=MajorBumpPolicy.REPORT,
        source_policy=_source_policy(),
        wire_read_evidence=(),
        source_evidence=(),
    )
    result = evaluate_policy(manual, diff)
    assert result.status is Decision.NOT_EVALUATED
    assert any("outside the declared support scope" in text for text in result.diagnostics)


def _source_policy() -> SourcePolicy:
    return SourcePolicy(("rust", "typescript"), SourceAction.BLOCK)
