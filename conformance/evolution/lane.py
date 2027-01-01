"""Maintained evolution lane: digest integrity, A-anchor traceability and policy exit semantics.

Run from the repository root with ``uv run python -m conformance.evolution.lane``.
The lane reads ``conformance/evolution/registry.json`` and the byte-exact pinned
manifests; it never regenerates historical IRs, payloads, packages or consumer
sources. Exit 0 means every registered expectation matched, 1 means an observed
verdict diverged from the registry, and 2 means integrity or evaluation could not
complete (fail-closed, never default green).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from codology.model.structural_ir_export import canonical_structural_ir_bytes

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "conformance" / "evolution" / "registry.json"
EXIT_MATCH = 0
EXIT_DIVERGENCE = 1
EXIT_NOT_EVALUATED = 2

type _Object = dict[str, Any]


def _object(value: Any) -> _Object:
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return cast(_Object, value)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_json(path: Path) -> _Object:
    return _object(json.loads(path.read_text(encoding="utf-8")))


def _resolve(reference: str, *, base: Path = ROOT) -> Path:
    candidate = Path(reference)
    return candidate if candidate.is_absolute() else base / candidate


def _iter_hash_pins(node: Any, prefix: str = "") -> Iterator[tuple[str, str, str]]:
    """Yield (relative path, sha256, field path) for every digest pin in a manifest."""
    if isinstance(node, Mapping):
        mapping = cast(Mapping[str, Any], node)
        path_candidate = mapping.get("path")
        raw_path = path_candidate if isinstance(path_candidate, str) else mapping.get("file")
        digest = mapping.get("sha256")
        if isinstance(raw_path, str) and isinstance(digest, str):
            yield raw_path, digest, prefix
        for key, value in mapping.items():
            next_prefix = f"{prefix}.{key}" if prefix else str(key)
            yield from _iter_hash_pins(value, next_prefix)
    elif isinstance(node, list):
        for index, value in enumerate(cast(list[Any], node)):
            yield from _iter_hash_pins(value, f"{prefix}[{index}]")


def _check_integrity(registry: _Object) -> tuple[list[str], int]:
    """Verify the manifests and every original payload/package/consumer pin."""
    failures: list[str] = []
    checked = 0
    integrity = _object(registry["integrity"])
    excluded = {
        (str(item["manifest"]), str(item["observedSha256"]))
        for item in cast(list[Any], integrity.get("excludedHistoricalPins", ()))
    }
    for entry in cast(list[Any], integrity["manifests"]):
        manifest_ref = str(entry["path"])
        manifest_path = _resolve(manifest_ref)
        if not manifest_path.is_file():
            failures.append(f"missing manifest {manifest_ref}")
            continue
        observed_manifest_hash = _sha256(manifest_path)
        if observed_manifest_hash != entry["sha256"]:
            expected_hash = str(entry["sha256"])
            failures.append(
                f"manifest digest changed {manifest_ref}: "
                f"{observed_manifest_hash} != {expected_hash}"
            )
            continue
        checked += 1
        manifest = _read_json(manifest_path)
        pin_base = ROOT / str(entry.get("pinBase", ""))
        for rel_path, digest, field in _iter_hash_pins(manifest):
            if (manifest_ref, digest) in excluded:
                continue
            target = _resolve(rel_path)
            if not target.is_file():
                target = _resolve(rel_path, base=pin_base)
            if not target.is_file():
                failures.append(f"missing pinned original {manifest_ref} {field}: {rel_path}")
                continue
            observed = _sha256(target)
            if observed != digest:
                failures.append(
                    f"pinned original changed {manifest_ref} {field} {rel_path}: "
                    f"{observed} != {digest}"
                )
            checked += 1
        for item in cast(list[Any], integrity.get("excludedHistoricalPins", ())):
            if item["manifest"] != manifest_ref:
                continue
            observed_hash = str(item["observedSha256"])
            if observed_hash not in json.dumps(manifest):
                failures.append(
                    f"historical pin changed {manifest_ref} {item['field']}: {observed_hash} absent"
                )
    for baseline_id, baseline in cast(Mapping[str, Any], registry["baselines"]).items():
        record = _object(baseline)
        for label in ("ir", "wireIr", "payload"):
            reference = record.get(label)
            digest = cast(Mapping[str, Any], record.get("sha256", {})).get(label)
            if not isinstance(reference, str):
                continue
            target = _resolve(reference)
            if not target.is_file() or (isinstance(digest, str) and _sha256(target) != digest):
                failures.append(f"baseline digest changed {baseline_id}.{label}: {reference}")
            checked += 1
    return failures, checked


def _check_anchors(registry: _Object) -> tuple[list[str], int]:
    """Bind every non-A baseline and case to its declared anchor and revision."""
    failures: list[str] = []
    baselines = cast(Mapping[str, Any], registry["baselines"])
    checked = 0
    for baseline_id, raw in baselines.items():
        record = _object(raw)
        for anchor_kind in ("anchor", "pairAnchor", "wirePairAnchor"):
            anchor_id = record.get(anchor_kind)
            if anchor_id is None:
                continue
            if anchor_id not in baselines:
                failures.append(
                    f"{baseline_id}.{anchor_kind} references unknown baseline {anchor_id}"
                )
            checked += 1
    a_historical = _object(baselines["A-historical"])
    a_wire = _object(baselines["A-wire-pin"])
    for label in ("ir", "payload"):
        if _sha256(_resolve(str(a_historical[label]))) != _sha256(_resolve(str(a_wire[label]))):
            failures.append(f"A-wire-pin {label} is not byte-identical to A-historical")
        checked += 1
    for raw_case in cast(list[Any], registry["cases"]):
        case = _object(raw_case)
        before_id = str(case["beforeBaseline"])
        after_id = str(case["afterBaseline"])
        if before_id not in baselines or after_id not in baselines:
            failures.append(f"{case['id']} references an unknown baseline")
            continue
        after_record = _object(baselines[after_id])
        explicit_anchor = case.get("pairAnchor")
        if explicit_anchor is not None:
            if not isinstance(explicit_anchor, str) or explicit_anchor not in baselines:
                failures.append(
                    f"{case['id']} pairAnchor references unknown baseline {explicit_anchor}"
                )
                continue
            expected_anchor = explicit_anchor
        else:
            expected_anchor = str(after_record.get("pairAnchor", after_id))
        if not case.get("negativePairing") and before_id != expected_anchor:
            failures.append(
                f"{case['id']} pairs {after_id} with {before_id}, expected anchor {expected_anchor}"
            )
        before_record = _object(baselines[before_id])
        ir_digest = cast(Mapping[str, Any], before_record.get("sha256", {})).get("ir")
        if isinstance(ir_digest, str):
            before_path = before_record.get("ir")
            if isinstance(before_path, str) and _sha256(_resolve(before_path)) != ir_digest:
                failures.append(f"{case['id']} before anchor {before_id} digest changed")
        checked += 1
    return failures, checked


def _run_case(case: _Object, registry: _Object, temp_root: Path) -> tuple[_Object, int, list[str]]:
    """Run one registered diff/policy CLI case and compare its exit and verdict."""
    expected = _object(case["expected"])
    tool = str(case["tool"])
    argv: list[str] = [sys.executable, "-m", "codology.evolution.cli", tool]
    before = str(case["before"])
    after = str(case["after"])
    argv.extend(
        [
            "--before-ir",
            str(_resolve(before)),
            "--after-ir",
            str(_resolve(after)),
            "--before-revision",
            str(case["beforeRevision"]),
            "--after-revision",
            str(case["afterRevision"]),
        ]
    )
    if tool == "policy":
        policy_doc = _object(
            cast(Mapping[str, Any], registry["policyDocuments"])[str(case["policyRef"])]
        )
        policy_path = temp_root / f"{case['id']}.policy.json"
        policy_path.write_text(
            canonical_structural_ir_bytes(policy_doc).decode("utf-8"), encoding="utf-8"
        )
        argv.extend(["--policy", str(policy_path)])
    argv.append("--json")
    completed = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, check=False)
    reasons: list[str] = []
    if completed.returncode != expected["exit"]:
        reasons.append(f"exit {completed.returncode} != expected {expected['exit']}")
    try:
        payload = _object(json.loads(completed.stdout))
    except (ValueError, TypeError):
        reasons.append("missing or invalid canonical JSON on stdout")
        payload = {}
    actual_status = payload.get("status")
    if actual_status != expected["status"]:
        reasons.append(f"status {actual_status!r} != expected {expected['status']!r}")
    verdicts = _object(payload.get("verdicts", {}))
    for side in ("wire", "source"):
        if side in expected and verdicts.get(side) != expected[side]:
            reasons.append(f"{side} {verdicts.get(side)!r} != expected {expected[side]!r}")
    diagnostics = " ".join(str(item) for item in cast(list[Any], payload.get("diagnostics", ())))
    reported = " ".join(str(item) for item in cast(list[Any], payload.get("reportedBreakages", ())))
    embedded = _object(payload.get("diff", {}))
    embedded_report = _object(embedded.get("report", {}))
    embedded_diagnostics = cast(list[Any], embedded_report.get("diagnostics", ()))
    embedded_reasons = " ".join(str(item.get("reason", "")) for item in embedded_diagnostics)
    evidence_text = f"{diagnostics} {reported} {embedded_reasons}"
    expected_diagnostics: list[str] = []
    if "diagnostic" in expected:
        expected_diagnostics.append(str(expected["diagnostic"]))
    if "diagnostics" in expected:
        raw_diagnostics = expected["diagnostics"]
        if isinstance(raw_diagnostics, list):
            expected_diagnostics.extend(str(item) for item in cast(list[Any], raw_diagnostics))
        else:
            reasons.append("expected diagnostics must be a list")
    for needle in expected_diagnostics:
        if needle not in evidence_text:
            reasons.append(f"missing diagnostic {needle!r}")
    if completed.stderr.strip():
        reasons.append(f"stderr: {completed.stderr.strip()[:200]}")
    record: _Object = {
        "id": case["id"],
        "role": case.get("role", ""),
        "tool": tool,
        "before": before,
        "beforeRevision": case["beforeRevision"],
        "after": after,
        "afterRevision": case["afterRevision"],
        "expectedExit": expected["exit"],
        "observedExit": completed.returncode,
        "expectedStatus": expected["status"],
        "observedStatus": actual_status,
        "verdicts": verdicts,
        "status": "pass" if not reasons else "fail",
    }
    if reasons:
        record["reasons"] = reasons
    return record, completed.returncode, reasons


def run_lane(registry_path: Path = REGISTRY_PATH) -> tuple[int, _Object]:
    """Run integrity, anchors and every registered CLI case; return exit and report."""
    registry = _read_json(registry_path)
    integrity_failures, integrity_checked = _check_integrity(registry)
    anchor_failures, anchor_checked = _check_anchors(registry)
    cases: list[_Object] = []
    failures: list[str] = [*integrity_failures, *anchor_failures]
    exit_code = EXIT_NOT_EVALUATED if failures else EXIT_MATCH
    scratch = ROOT / ".tmp"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="evolution-lane-", dir=scratch) as temp_name:
        temp_root = Path(temp_name)
        for case in cast(list[Any], registry["cases"]):
            record, observed_exit, reasons = _run_case(_object(case), registry, temp_root)
            cases.append(record)
            failures.extend(f"{record['id']}: {reason}" for reason in reasons)
            if reasons and (
                observed_exit == EXIT_NOT_EVALUATED or integrity_failures or anchor_failures
            ):
                exit_code = EXIT_NOT_EVALUATED
            elif reasons and exit_code == EXIT_MATCH:
                exit_code = EXIT_DIVERGENCE
    try:
        registry_label = str(registry_path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        registry_label = str(registry_path)
    report: _Object = {
        "schema": "codology.evolution.lane-result/1",
        "registry": registry_label,
        "integrity": {
            "pinsChecked": integrity_checked,
            "anchorsChecked": anchor_checked,
            "status": "pass" if not (integrity_failures or anchor_failures) else "fail",
        },
        "cases": cases,
        "summary": {
            "total": len(cases),
            "passed": sum(1 for item in cases if item["status"] == "pass"),
            "exitCodesObserved": sorted({int(item["observedExit"]) for item in cases}),
        },
        "status": "pass" if not failures else ("not_evaluated" if exit_code == 2 else "fail"),
        "failures": failures,
    }
    return exit_code, report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    parser.add_argument("--list", action="store_true", help="list registered baselines and cases")
    arguments = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    registry = _read_json(arguments.registry)
    if arguments.list:
        for baseline_id, baseline in cast(Mapping[str, Any], registry["baselines"]).items():
            print(f"baseline {baseline_id} role={_object(baseline)['role']}")
        for case in cast(list[Any], registry["cases"]):
            entry = _object(case)
            print(
                f"case {entry['id']} tool={entry['tool']} "
                f"expectedExit={_object(entry['expected'])['exit']}"
            )
        return EXIT_MATCH
    exit_code, report = run_lane(arguments.registry)
    print(canonical_structural_ir_bytes(report).decode("utf-8"))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
