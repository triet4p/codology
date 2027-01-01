"""B/C reconciliation on pinned IRs: exact deltas, declared impact and directional policy."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

from codology.evolution import (
    Decision,
    DiffStatus,
    ExternalConsumerState,
    Verdict,
    diff_ir,
    evaluate_policy,
    parse_policy_input,
)

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "conformance" / "evolution" / "fixtures" / "pinned"
POLICY_VARIANTS = ROOT / "tests" / "fixtures" / "evolution" / "policy"
IR_FORMAT = "codology.ir.minimal/2"
READER_BEFORE = "reader-1.0"
READER_AFTER = "reader-1.1"
PRODUCT = "replenishment.product"
PRODUCT_FIELD_ROOT = f"/objectTypes/replenishment.catalog/{PRODUCT}/fields"
EXPORT_PIN_PATH = f"/modules/replenishment.catalog/exports/ObjectType/{PRODUCT}"
B_REVISION = "1.0.0"
C_REVISION = "2.0.0"
UNCHANGED_FIELDS = ("name", "on_hand", "reserved_stock")

type _Object = dict[str, object]


def _read_object(path: Path) -> _Object:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(_Object, value)


def _cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "codology.evolution.cli", *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def _diff_cli(before: Path, after: Path, before_revision: str, after_revision: str) -> _Object:
    completed = _cli(
        "diff",
        "--before-ir",
        str(before),
        "--after-ir",
        str(after),
        "--before-revision",
        before_revision,
        "--after-revision",
        after_revision,
        "--json",
    )
    assert completed.returncode == 1, completed.stderr
    payload = json.loads(completed.stdout)
    assert isinstance(payload, dict)
    return cast(_Object, payload)


def _policy_cli(
    tmp_path: Path,
    before: Path,
    after: Path,
    before_revision: str,
    after_revision: str,
    policy: _Object,
) -> tuple[int, _Object]:
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(json.dumps(policy), encoding="utf-8")
    completed = _cli(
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
        "--json",
    )
    payload = json.loads(completed.stdout)
    assert isinstance(payload, dict)
    return completed.returncode, cast(_Object, payload)


def _policy_doc(
    *, after: str, major_bump: str = "report", source_action: str = "report"
) -> _Object:
    """Declare explicit policy inputs with observed B/C source build failures."""
    return {
        "beforeRevision": B_REVISION,
        "afterRevision": after,
        "beforeReaderVersion": READER_BEFORE,
        "afterReaderVersion": READER_AFTER,
        "support": {
            "irFormats": [IR_FORMAT],
            "readerVersions": [READER_BEFORE, READER_AFTER],
        },
        "unknownFieldRead": "reject",
        "unknownFieldWrite": "reject",
        "metadataChange": "review",
        "majorBump": major_bump,
        "sourcePolicy": {"surfaces": ["rust", "typescript"], "onViolation": source_action},
        "wireReadEvidence": [
            {
                "readerVersion": READER_AFTER,
                "payloadRevision": B_REVISION,
                "irFormat": IR_FORMAT,
                "outcome": "pass",
                "reason": "declared probe isolates field_removed policy rule",
            }
        ],
        "sourceEvidence": [
            {
                "surface": "rust",
                "callSiteVersion": READER_BEFORE,
                "packageVersion": after,
                "outcome": "fail",
                "reason": "E0609: no field `target_stock` on type `replenishment_domain::Product`",
            },
            {
                "surface": "typescript",
                "callSiteVersion": READER_BEFORE,
                "packageVersion": after,
                "outcome": "fail",
                "reason": "TS2339: Property 'target_stock' does not exist on type 'Product'",
            },
        ],
    }


def _c_like_ir(major_version: str) -> _Object:
    """Project pinned C field set under the declared major version without touching pin bytes."""
    doc = _read_object(PIN / "c/ir.json")
    object_types = cast(list[_Object], doc["objectTypes"])
    product = next(item for item in object_types if item["identity"] == PRODUCT)
    product["version"] = major_version
    modules = cast(list[_Object], doc["modules"])
    exports = cast(list[_Object], modules[0]["exports"])
    product_export = next(
        item for item in exports if item["identity"] == PRODUCT and item["kind"] == "ObjectType"
    )
    product_export["version"] = major_version
    return doc


def _assert_no_rename_claim(result: Any) -> None:
    diagnostics = result.report.diagnostics
    assert not any("rename mapping confirmed" in d.reason for d in diagnostics)
    field_deltas = [d for d in result.structural_deltas if d.delta_kind.startswith("field_")]
    assert field_deltas
    assert all("no rename mapping is assumed" in d.reason for d in field_deltas)
    kinds = [d.delta_kind for d in field_deltas]
    assert "rename" not in " ".join(kinds)


def test_b_to_c_diff_reports_exact_removals_and_addition_without_rename_inference(
    tmp_path: Path,
) -> None:
    before = PIN / "b/ir.json"
    after = PIN / "c/ir.json"
    b_to_c = diff_ir(
        _read_object(before),
        _read_object(after),
        before_revision=B_REVISION,
        after_revision=C_REVISION,
    )
    assert b_to_c.status is DiffStatus.CHANGED
    assert b_to_c.report.status.value == "evaluated"
    assert b_to_c.behavioral_deltas == ()

    # B added optional safety_stock; C does not carry it, so B->C has two removals.
    # No delta is invented for unchanged Product fields or for a rename equivalence.
    assert {(d.delta_kind, d.path) for d in b_to_c.structural_deltas} == {
        ("field_removed", f"{PRODUCT_FIELD_ROOT}/target_stock"),
        ("field_removed", f"{PRODUCT_FIELD_ROOT}/safety_stock"),
        ("field_added", f"{PRODUCT_FIELD_ROOT}/reorder_target"),
        ("module_export_pin_changed", EXPORT_PIN_PATH),
    }
    removed = {d.path: d for d in b_to_c.structural_deltas if d.delta_kind == "field_removed"}
    added = {d.path: d for d in b_to_c.structural_deltas if d.delta_kind == "field_added"}
    assert removed[f"{PRODUCT_FIELD_ROOT}/target_stock"].read_direction.value == "old_to_new"
    assert added[f"{PRODUCT_FIELD_ROOT}/reorder_target"].read_direction.value == "new_to_old"
    changed_pin = next(
        d for d in b_to_c.structural_deltas if d.delta_kind == "module_export_pin_changed"
    )
    assert changed_pin.before_value == {"module": "replenishment.catalog", "version": B_REVISION}
    assert changed_pin.after_value == {"module": "replenishment.catalog", "version": C_REVISION}
    assert not any(field in d.path for field in UNCHANGED_FIELDS for d in b_to_c.structural_deltas)
    _assert_no_rename_claim(b_to_c)

    # A->C isolates the target_stock -> reorder_target replacement without safety_stock.
    a_to_c = diff_ir(
        _read_object(PIN / "a/ir.json"),
        _read_object(after),
        before_revision=B_REVISION,
        after_revision=C_REVISION,
    )
    assert {(d.delta_kind, d.path) for d in a_to_c.structural_deltas} == {
        ("field_removed", f"{PRODUCT_FIELD_ROOT}/target_stock"),
        ("field_added", f"{PRODUCT_FIELD_ROOT}/reorder_target"),
        ("module_export_pin_changed", EXPORT_PIN_PATH),
    }
    _assert_no_rename_claim(a_to_c)

    cli = _diff_cli(before, after, B_REVISION, C_REVISION)
    assert cli["status"] == "changed"
    assert json.dumps(cli, sort_keys=True, separators=(",", ":")).encode("utf-8") == (
        b_to_c.canonical_bytes()
    )
    human = _cli(
        "diff",
        "--before-ir",
        str(before),
        "--after-ir",
        str(after),
        "--before-revision",
        B_REVISION,
        "--after-revision",
        C_REVISION,
    )
    assert human.returncode == 1
    assert "structural_delta=4 behavioral_delta=0" in human.stdout
    assert "no rename mapping is assumed" in human.stdout

    # Same-major C-like shape also yields the two separate field deltas under diff CLI.
    c_like_path = tmp_path / "c-same-major.json"
    c_like_doc = _c_like_ir(B_REVISION)
    assert c_like_doc == _read_object(POLICY_VARIANTS / "c-same-major.ir.json")
    c_like_path.write_text(json.dumps(c_like_doc), encoding="utf-8")
    same_major_diff = _diff_cli(before, c_like_path, B_REVISION, B_REVISION)
    assert same_major_diff["status"] == "changed"
    assert "rename mapping confirmed" not in json.dumps(same_major_diff)
    assert {
        d["deltaKind"] for d in same_major_diff["report"]["diagnostics"] if "deltaKind" in d
    } == {
        "field_removed",
        "field_added",
    }


def test_b_to_c_impact_is_limited_to_declared_graph_edges_and_review_surfaces() -> None:
    b_to_c = diff_ir(
        _read_object(PIN / "b/ir.json"),
        _read_object(PIN / "c/ir.json"),
        before_revision=B_REVISION,
        after_revision=C_REVISION,
    )
    impact = b_to_c.impact
    assert impact is not None
    assert [(item.owner_identity, item.identity, item.kind) for item in impact.changed] == [
        ("replenishment.catalog", PRODUCT, "ObjectType")
    ]
    affected = {(item.definition.identity, item.definition.kind): item for item in impact.affected}
    assert set(affected) == {
        ("replenishment.create_purchase_order", "Action"),
        ("replenishment.place_purchase_order_from_proposal", "Action"),
        ("replenishment.purchase_order", "ObjectType"),
    }
    assert all(item.direct and item.paths for item in affected.values())
    edge_kinds = {
        edge.edge_kind for item in affected.values() for path in item.paths for edge in path.edges
    }
    assert edge_kinds == {"param_type", "link"}

    report_impact = b_to_c.report.to_dict()["dependencyImpact"]
    edges = cast(list[_Object], report_impact["edges"])
    assert edges
    assert all(
        isinstance(edge["path"], str)
        and edge["path"].startswith(("/objectTypes/", "/extensions/", "/compositions/"))
        for edge in edges
    )
    assert any(edge["edgeKind"] == "reads" for edge in edges)
    assert any(edge["edgeKind"] == "calls" for edge in edges)

    # Functions carry a target_stock parameter name in behavior metadata, but no typed
    # edge to replenishment.product: they are review surfaces, not graph-proven field access.
    behavior = cast(
        _Object,
        cast(_Object, _read_object(PIN / "c/ir.json")["extensions"])["org.codology.behavior/1"],
    )
    functions = cast(list[_Object], behavior["functions"])
    assert {item["identity"] for item in functions} == {
        "replenishment.available_stock_shortage",
        "replenishment.replenishment_quantity",
    }
    assert all(
        any(param["name"] == "target_stock" for param in cast(list[_Object], item["params"]))
        for item in functions
    )
    function_keys = {(item["identity"], item["kind"]) for item in functions}
    assert function_keys.isdisjoint(affected)
    actions = cast(list[_Object], behavior["actions"])
    assert {item["identity"] for item in actions} == {
        "replenishment.create_purchase_order",
        "replenishment.place_purchase_order_from_proposal",
    }
    assert {
        "replenishment.create_purchase_order",
        "replenishment.place_purchase_order_from_proposal",
    } <= {identity for identity, kind in affected if kind == "Action"}


def test_impact_bounds_external_consumers_as_unknown_not_verified_empty() -> None:
    before = _read_object(PIN / "b/ir.json")
    after = _read_object(PIN / "c/ir.json")
    unknown = diff_ir(before, after, before_revision=B_REVISION, after_revision=C_REVISION)
    verified = diff_ir(
        before,
        after,
        before_revision=B_REVISION,
        after_revision=C_REVISION,
        external_consumer_state=ExternalConsumerState.VERIFIED_EMPTY,
    )
    assert unknown.report.external_consumer_state is ExternalConsumerState.UNKNOWN
    assert unknown.impact is not None
    assert unknown.impact.external_consumer_state is ExternalConsumerState.UNKNOWN
    assert unknown.impact.undetermined is True
    assert unknown.canonical_bytes() != verified.canonical_bytes()

    report_impact = unknown.report.to_dict()["dependencyImpact"]
    assert report_impact["externalConsumerState"] == "unknown"
    assert report_impact["undetermined"] is True
    assert "External consumers beyond the declared IR graph are unknown" in cast(
        str, report_impact["reason"]
    )
    assert "not verified absence" in cast(str, report_impact["reason"])
    assert "Handler bodies and runtime behavior remain undetermined" in cast(
        str, report_impact["reason"]
    )

    out_of_scope = [
        d.to_dict() for d in unknown.report.diagnostics if d.diagnostic_kind.value == "out_of_scope"
    ]
    assert len(out_of_scope) == 1
    item = out_of_scope[0]
    assert item["knownConsumers"] == []
    assert item["knownDependencies"] == []
    assert item["undetermined"] is True
    assert item["readImpact"] == "undetermined"
    assert item["sourceImpact"] == "undetermined"
    assert item["migrationNeed"] == "undetermined"
    assert (
        "Handler implementations, runtime side effects, business safety, "
        "policy verdicts and transitive impact are not represented" in cast(str, item["reason"])
    )


def test_same_major_b_to_c_like_policy_blocks_citing_field_removal(tmp_path: Path) -> None:
    before = PIN / "b/ir.json"
    c_like_path = tmp_path / "c-same-major.json"
    c_like_path.write_text(json.dumps(_c_like_ir(B_REVISION)), encoding="utf-8")
    doc = _policy_doc(after=B_REVISION, source_action="report")
    parsed, errors = parse_policy_input(doc)
    assert parsed is not None, errors
    diff = diff_ir(
        _read_object(before),
        _read_object(c_like_path),
        before_revision=B_REVISION,
        after_revision=B_REVISION,
    )
    assert diff.status is DiffStatus.CHANGED
    result = evaluate_policy(parsed, diff)
    # S72 policy semantics: violation on same-major field removal exits 3 (diff changed exits 1).
    assert result.wire is Verdict.VIOLATION
    assert result.status is Decision.VIOLATION
    joined = "\n".join(result.diagnostics)
    assert f"same-major wire violation: field_removed {PRODUCT_FIELD_ROOT}/target_stock" in joined
    assert f"field_added {PRODUCT_FIELD_ROOT}/reorder_target" in joined

    exit_code, payload = _policy_cli(tmp_path, before, c_like_path, B_REVISION, B_REVISION, doc)
    assert exit_code == 3, payload
    assert payload["status"] == "violation"
    assert payload["verdicts"]["wire"] == "violation"
    assert f"{PRODUCT_FIELD_ROOT}/target_stock" in "\n".join(
        cast(list[str], payload["diagnostics"])
    )

    # Blocking source policy on the same pair is likewise a violation.
    blocked_code, blocked = _policy_cli(
        tmp_path,
        before,
        c_like_path,
        B_REVISION,
        B_REVISION,
        {**doc, "sourcePolicy": {"surfaces": ["rust", "typescript"], "onViolation": "block"}},
    )
    assert blocked_code == 3
    assert blocked["status"] == "violation"

    # The frozen S72 same-major variant (A->C-like) shows the same field removal pair.
    variant_doc = _policy_doc(after=B_REVISION, source_action="report")
    variant_exit, variant_payload = _policy_cli(
        tmp_path,
        PIN / "a/ir.json",
        POLICY_VARIANTS / "c-same-major.ir.json",
        B_REVISION,
        B_REVISION,
        variant_doc,
    )
    assert variant_exit == 3
    assert (
        f"same-major wire violation: field_removed {PRODUCT_FIELD_ROOT}/target_stock"
        in "\n".join(cast(list[str], variant_payload["diagnostics"]))
    )


def test_cross_major_b_to_c_distinguishes_expected_breaking_by_declared_major_bump(
    tmp_path: Path,
) -> None:
    """Declared rule (policy.py): same-major blocks; major bump reports or blocks."""
    before = PIN / "b/ir.json"
    after = PIN / "c/ir.json"
    doc = _policy_doc(after=C_REVISION, major_bump="report", source_action="block")
    parsed, errors = parse_policy_input(doc)
    assert parsed is not None, errors
    diff = diff_ir(
        _read_object(before),
        _read_object(after),
        before_revision=B_REVISION,
        after_revision=C_REVISION,
    )
    result = evaluate_policy(parsed, diff)
    assert result.wire is Verdict.VIOLATION
    assert result.source is Verdict.VIOLATION
    assert result.status is Decision.NO_VIOLATION
    breakages = "\n".join(result.reported_breakages)
    assert "major bump report:" in breakages
    assert f"field_removed {PRODUCT_FIELD_ROOT}/target_stock" in breakages
    assert f"field_removed {PRODUCT_FIELD_ROOT}/safety_stock" in breakages
    assert f"field_added {PRODUCT_FIELD_ROOT}/reorder_target" in breakages
    assert "E0609" in breakages and "TS2339" in breakages

    exit_code, payload = _policy_cli(tmp_path, before, after, B_REVISION, C_REVISION, doc)
    assert exit_code == 1, payload
    assert payload["status"] == "no_violation"
    assert payload["reportedBreakages"]
    assert payload["verdicts"] == {"wire": "violation", "source": "violation"}

    blocked_code, blocked = _policy_cli(
        tmp_path,
        before,
        after,
        B_REVISION,
        C_REVISION,
        {**doc, "majorBump": "block"},
    )
    assert blocked_code == 3, blocked
    assert blocked["status"] == "violation"
