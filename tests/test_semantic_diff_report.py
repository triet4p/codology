"""Tests for the canonical semantic diff report model and exact definition pairing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from codology.evolution import (
    REPORT_FORMAT,
    DeclaredRevision,
    Diagnostic,
    DiagnosticKind,
    DiffReport,
    Impact,
    MigrationNeed,
    PairingInputError,
    PairingKey,
    ReadDirection,
    ReportStatus,
    extract_definitions,
    pair_revisions,
)

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "conformance" / "evolution" / "fixtures"
_SECTIONS = {
    "ObjectType": "objectTypes",
    "Value": "values",
    "Interface": "interfaces",
    "Composition": "compositions",
}


def _definition(
    identity: str,
    *,
    kind: str = "ObjectType",
    version: str = "1.0.0",
    owner: str = "replenishment.catalog",
    owner_version: str = "1.0.0",
    **extra: object,
) -> dict[str, object]:
    return {
        "identity": identity,
        "version": version,
        "kind": kind,
        "owner": {"identity": owner, "version": owner_version},
        "exported": True,
        **extra,
    }


def _ir(
    definitions: list[dict[str, object]],
    *,
    ir_format: str = "codology.ir.minimal/1",
    exports: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    document: dict[str, object] = {"irFormat": ir_format}
    for section in _SECTIONS.values():
        document[section] = [
            item for item in definitions if _SECTIONS[cast(str, item["kind"])] == section
        ]
    document["modules"] = [
        {
            "identity": "replenishment.catalog",
            "version": "1.0.0",
            "exports": exports if exports is not None else [],
        }
    ]
    return document


def _baseline_definitions(
    *, python_class: str | None = None, source_path: str | None = None
) -> list[dict[str, object]]:
    extra: dict[str, str] = {}
    if python_class is not None:
        extra["pythonClass"] = python_class
    if source_path is not None:
        extra["sourcePath"] = source_path
    return [
        _definition(
            "replenishment.product",
            fields=[
                {"name": "on_hand", "logicalType": "int"},
                {"name": "target_stock", "logicalType": "int"},
            ],
            links=[
                {
                    "name": "supplier",
                    "cardinality": "one",
                    "required": True,
                    "navigable": True,
                    "visibility": "exported",
                    "target": {
                        "identity": "replenishment.supplier",
                        "version": "1.0.0",
                        "kind": "ObjectType",
                    },
                }
            ],
            **extra,
        ),
        _definition("replenishment.supplier", fields=[{"name": "name", "logicalType": "str"}]),
    ]


def test_declaration_class_path_and_order_do_not_create_fake_delta() -> None:
    before_doc = _ir(
        _baseline_definitions(python_class="ProductV1", source_path="a/model.py"),
        exports=[
            {"identity": "replenishment.product", "kind": "ObjectType", "version": "1.0.0"},
            {"identity": "replenishment.supplier", "kind": "ObjectType", "version": "1.0.0"},
        ],
    )
    reordered_definitions: list[dict[str, object]] = []
    for item in reversed(_baseline_definitions(python_class="ProductV2", source_path="b/other.py")):
        if "fields" in item:
            item = {**item, "fields": list(reversed(cast(list[object], item["fields"])))}
        if "links" in item:
            item = {**item, "links": list(reversed(cast(list[object], item["links"])))}
        reordered_definitions.append(item)
    after_doc = _ir(
        reordered_definitions,
        exports=[
            {"identity": "replenishment.supplier", "kind": "ObjectType", "version": "1.0.0"},
            {"identity": "replenishment.product", "kind": "ObjectType", "version": "1.0.0"},
        ],
    )

    result = pair_revisions(
        DeclaredRevision("baseline", before_doc),
        DeclaredRevision("candidate", after_doc),
    )
    control = pair_revisions(
        DeclaredRevision("baseline", before_doc),
        DeclaredRevision("candidate", before_doc),
    )

    assert result.report.status is ReportStatus.EVALUATED
    assert result.report.diagnostics == ()
    assert result.removed == () and result.added == ()
    assert len(result.pairs) == 2
    assert result.report.canonical_bytes() == control.report.canonical_bytes()
    assert [pair.key for pair in result.pairs] == [
        PairingKey("replenishment.catalog", "replenishment.product", "ObjectType"),
        PairingKey("replenishment.catalog", "replenishment.supplier", "ObjectType"),
    ]

    # Set iteration order also cannot change a diagnostic's canonical bytes.
    first = Diagnostic(
        identity="x",
        owner="owner@1.0.0",
        definition_kind="ObjectType",
        declared_before_revision="before",
        declared_after_revision="after",
        diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
        path="/objectTypes/0",
        before_value={"a", "b", "c"},
    )
    second = Diagnostic(
        identity="x",
        owner="owner@1.0.0",
        definition_kind="ObjectType",
        declared_before_revision="before",
        declared_after_revision="after",
        diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
        path="/objectTypes/0",
        before_value={"c", "a", "b"},
    )
    assert first.to_dict() == second.to_dict()


@pytest.mark.parametrize("change", ["identity", "kind"])
def test_identity_or_kind_change_refuses_pairing_with_candidates(change: str) -> None:
    before_doc = _ir(_baseline_definitions())
    if change == "identity":
        after_definitions = [
            _definition(
                "replenishment.item",
                fields=[
                    {"name": "on_hand", "logicalType": "int"},
                    {"name": "target_stock", "logicalType": "int"},
                ],
            ),
            _definition("replenishment.supplier", fields=[{"name": "name", "logicalType": "str"}]),
        ]
    else:
        after_definitions = [
            _definition(
                "replenishment.product",
                kind="Interface",
                fieldSpecs=[{"name": "on_hand", "logicalType": "int"}],
            ),
            _definition("replenishment.supplier", fields=[{"name": "name", "logicalType": "str"}]),
        ]
    after_doc = _ir(after_definitions)

    result = pair_revisions(
        DeclaredRevision("before", before_doc),
        DeclaredRevision("after", after_doc),
    )
    report = result.report
    kinds = {item.diagnostic_kind for item in report.diagnostics}

    assert report.status is ReportStatus.NOT_EVALUATED
    assert not report.evaluated
    assert result.pairs == () and report.paired_keys == ()
    assert DiagnosticKind.PAIRING_REFUSED in kinds
    assert DiagnosticKind.DEFINITION_REMOVED in kinds
    assert DiagnosticKind.DEFINITION_ADDED in kinds
    assert [item.identity for item in result.removed] == [
        "replenishment.product",
        "replenishment.supplier",
    ]
    assert [item.identity for item in result.added].count(
        "replenishment.item" if change == "identity" else "replenishment.product"
    ) == 1
    assert all(item.undetermined for item in report.diagnostics)
    assert all(item.source_impact is Impact.UNDETERMINED for item in report.diagnostics)
    assert all(item.migration_need is MigrationNeed.UNDETERMINED for item in report.diagnostics)


def test_ir_format_version_change_alone_is_not_a_definition_change() -> None:
    document = json.loads((FIXTURE_ROOT / "b" / "ir.json").read_text(encoding="utf-8"))
    as_v2 = {**document, "irFormat": "codology.ir.minimal/2"}

    cross = pair_revisions(DeclaredRevision("before", document), DeclaredRevision("after", as_v2))
    same_v1 = pair_revisions(
        DeclaredRevision("before", document), DeclaredRevision("after", document)
    )
    same_v2 = pair_revisions(DeclaredRevision("before", as_v2), DeclaredRevision("after", as_v2))

    assert cross.report.status is ReportStatus.EVALUATED
    assert cross.report.diagnostics == ()
    assert cross.report.before_ir_format == "codology.ir.minimal/1"
    assert cross.report.after_ir_format == "codology.ir.minimal/2"
    assert cross.report.paired_keys == same_v1.report.paired_keys == same_v2.report.paired_keys
    assert cross.report.diagnostics == same_v1.report.diagnostics

    def without_format(report: DiffReport) -> dict[str, object]:
        return {
            key: value
            for key, value in report.to_dict().items()
            if key not in ("beforeIrFormat", "afterIrFormat")
        }

    assert (
        without_format(same_v1.report)
        == without_format(same_v2.report)
        == without_format(cross.report)
    )


def test_incomplete_or_ambiguous_input_yields_not_evaluated_state() -> None:
    document = _ir(_baseline_definitions())

    missing_after = pair_revisions(
        DeclaredRevision("before", document), DeclaredRevision(None, document)
    )
    blank_before = pair_revisions(
        DeclaredRevision("   ", document), DeclaredRevision("after", document)
    )
    for result in (missing_after, blank_before):
        assert result.report.status is ReportStatus.NOT_EVALUATED
        assert result.report.diagnostics
        assert any(
            item.diagnostic_kind is DiagnosticKind.NOT_EVALUATED and item.path == ""
            for item in result.report.diagnostics
        )
        assert all(item.undetermined for item in result.report.diagnostics)

    duplicated = _ir([*_baseline_definitions(), _definition("replenishment.product")])
    duplicate_result = pair_revisions(
        DeclaredRevision("before", document),
        DeclaredRevision("after", duplicated),
    )
    assert duplicate_result.report.status is ReportStatus.NOT_EVALUATED
    assert any(
        "duplicate_pairing_key" in item.reason
        and item.diagnostic_kind is DiagnosticKind.NOT_EVALUATED
        for item in duplicate_result.report.diagnostics
    )
    with pytest.raises(PairingInputError) as caught:
        extract_definitions(duplicated)
    assert caught.value.code == "duplicate_pairing_key"

    malformed = _ir([{"identity": "broken", "version": "1.0.0", "kind": "ObjectType"}])
    malformed_result = pair_revisions(
        DeclaredRevision("before", document),
        DeclaredRevision("after", malformed),
    )
    assert malformed_result.report.status is ReportStatus.NOT_EVALUATED
    assert any("invalid_definition" in item.reason for item in malformed_result.report.diagnostics)

    empty_result = pair_revisions(
        DeclaredRevision("before", {}),
        DeclaredRevision("after", {}),
    )
    assert empty_result.report.status is ReportStatus.NOT_EVALUATED
    assert {item.path for item in empty_result.report.diagnostics if item.path.startswith("/")} == {
        "/irFormat",
        "/modules",
    }


def test_duplicate_pairing_key_across_sections_is_not_evaluated() -> None:
    document = _ir([_definition("replenishment.product", kind="Value")])
    cross_section = _ir([])
    cross_section["objectTypes"] = [_definition("replenishment.product", kind="Value")]
    cross_section["values"] = [_definition("replenishment.product", kind="Value")]

    with pytest.raises(PairingInputError) as caught:
        extract_definitions(cross_section)
    assert caught.value.code == "duplicate_pairing_key"
    assert caught.value.path == "/values/0"

    result = pair_revisions(
        DeclaredRevision("before", document),
        DeclaredRevision("after", cross_section),
    )
    assert result.report.status is ReportStatus.NOT_EVALUATED
    assert result.report.diagnostics
    assert any(
        item.diagnostic_kind is DiagnosticKind.NOT_EVALUATED
        and "duplicate_pairing_key" in item.reason
        and item.path == "/values/0"
        for item in result.report.diagnostics
    )


def test_identity_mismatch_refusal_reports_owner_version() -> None:
    before_doc = _ir([_definition("replenishment.product", version="2.0.0", owner_version="9.9.9")])
    after_doc = _ir([_definition("replenishment.item", version="2.0.0", owner_version="9.9.9")])
    result = pair_revisions(
        DeclaredRevision("before", before_doc),
        DeclaredRevision("after", after_doc),
    )
    refusals = [
        item
        for item in result.report.diagnostics
        if item.diagnostic_kind is DiagnosticKind.PAIRING_REFUSED
    ]
    assert len(refusals) == 1
    assert refusals[0].owner == "replenishment.catalog@9.9.9"
    assert all(item.owner == "replenishment.catalog@9.9.9" for item in result.report.diagnostics)


def test_report_serialization_is_canonical_and_complete() -> None:
    document = _ir(_baseline_definitions())
    result = pair_revisions(
        DeclaredRevision("before", document), DeclaredRevision("after", document)
    )
    report = result.report
    encoded = report.canonical_bytes()
    payload = json.loads(encoded)

    assert payload == report.to_dict()
    assert encoded.decode("utf-8") == json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    assert list(payload) == sorted(payload, key=lambda key: key.encode("utf-16-be"))
    assert payload["format"] == REPORT_FORMAT
    assert payload["status"] == "evaluated"
    assert payload["beforeRevision"] == "before"
    assert payload["afterRevision"] == "after"

    diagnostic = Diagnostic(
        identity="replenishment.product",
        owner="replenishment.catalog@1.0.0",
        definition_kind="ObjectType",
        declared_before_revision="before",
        declared_after_revision="after",
        diagnostic_kind=DiagnosticKind.PAIRING_REFUSED,
        path="/objectTypes/0",
        before_value="ObjectType",
        after_value="Interface",
        read_direction=ReadDirection.OLD_TO_NEW,
        read_impact=Impact.BREAKING,
        source_impact=Impact.BREAKING,
        reason="kind changed",
        known_dependencies=("replenishment.supplier",),
        known_consumers=("rust-consumer",),
        migration_need=MigrationNeed.REQUIRED,
        undetermined=False,
    )
    serialized = diagnostic.to_dict()
    assert set(serialized) == {
        "diagnosticKind",
        "identity",
        "owner",
        "definitionKind",
        "declaredBeforeRevision",
        "declaredAfterRevision",
        "path",
        "beforeValue",
        "afterValue",
        "readDirection",
        "readImpact",
        "sourceImpact",
        "reason",
        "knownDependencies",
        "knownConsumers",
        "migrationNeed",
        "undetermined",
    }
    assert serialized["readDirection"] == "old_to_new"
    assert serialized["migrationNeed"] == "required"
    assert list(serialized) == sorted(serialized, key=lambda key: key.encode("utf-16-be"))

    with pytest.raises(TypeError):
        Diagnostic(
            identity="x",
            owner=None,
            definition_kind=None,
            declared_before_revision=None,
            declared_after_revision=None,
            diagnostic_kind=DiagnosticKind.NOT_EVALUATED,
            path="",
            before_value=object(),
        ).to_dict()
