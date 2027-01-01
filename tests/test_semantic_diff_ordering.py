"""Regression tests for canonical emission order of structural deltas."""

from __future__ import annotations

import copy
from typing import cast

from codology.evolution import (
    DeclaredRevision,
    DeltaGroup,
    DiagnosticKind,
    StructuralDelta,
    diff_structure,
)
from codology.model.structural_ir_export import canonical_structural_ir_bytes

type _Object = dict[str, object]
type _Objects = list[_Object]


def _obj(value: object) -> _Object:
    return cast(_Object, value)


def _objs(value: object) -> _Objects:
    return cast(_Objects, value)


def _document() -> _Object:
    return {
        "irFormat": "codology.ir.minimal/2",
        "descriptorFormat": "codology.ir.descriptor/2",
        "modules": [
            {
                "identity": "replenishment.catalog",
                "version": "1.0.0",
                "exports": [
                    {
                        "kind": "ObjectType",
                        "identity": "replenishment.product",
                        "version": "1.0.0",
                    },
                    {
                        "kind": "Interface",
                        "identity": "replenishment.supply_head",
                        "version": "1.0.0",
                    },
                    {
                        "kind": "Composition",
                        "identity": "replenishment.supply_heads",
                        "version": "1.0.0",
                    },
                ],
            }
        ],
        "objectTypes": [
            {
                "identity": "replenishment.product",
                "version": "1.0.0",
                "kind": "ObjectType",
                "owner": {"identity": "replenishment.catalog", "version": "1.0.0"},
                "exported": True,
                "fields": [
                    {
                        "name": "amount",
                        "type": {"kind": "scalar", "name": "decimal"},
                        "required": True,
                        "nullable": False,
                        "unit": "USD",
                    },
                    {
                        "name": "status",
                        "type": {"kind": "enum", "open": False, "members": ["ready", "done"]},
                        "required": False,
                        "nullable": True,
                    },
                ],
                "links": [
                    {
                        "name": "supplier",
                        "target": {
                            "identity": "replenishment.supplier",
                            "version": "1.0.0",
                            "kind": "ObjectType",
                        },
                        "cardinality": "many",
                        "required": False,
                        "navigable": True,
                        "visibility": "exported",
                    }
                ],
                "implements": [{"identity": "replenishment.supply_head", "version": "1.0.0"}],
            }
        ],
        "values": [],
        "interfaces": [
            {
                "identity": "replenishment.supply_head",
                "version": "1.0.0",
                "kind": "Interface",
                "owner": {"identity": "replenishment.catalog", "version": "1.0.0"},
                "exported": True,
                "fields": [],
            }
        ],
        "compositions": [
            {
                "identity": "replenishment.supply_heads",
                "version": "1.0.0",
                "kind": "Composition",
                "owner": {"identity": "replenishment.catalog", "version": "1.0.0"},
                "exported": True,
                "contract": {"identity": "replenishment.supply_head", "version": "1.0.0"},
                "members": [{"identity": "replenishment.supplier", "version": "1.0.0"}],
            }
        ],
    }


def _cross_group_change(after: _Object) -> None:
    product = _objs(after["objectTypes"])[0]
    product["exported"] = False
    fields = _objs(product["fields"])
    fields[0]["unit"] = "EUR"
    _obj(fields[1]["type"])["members"] = ["ready", "archived"]
    fields[1]["required"] = True
    fields.append(
        {
            "name": "safety_stock",
            "type": {"kind": "scalar", "name": "int64"},
            "required": False,
            "nullable": False,
        }
    )
    _objs(product["links"])[0]["cardinality"] = "one"
    product["implements"] = [{"identity": "replenishment.supply_head", "version": "2.0.0"}]
    composition = _objs(after["compositions"])[0]
    _obj(composition["contract"])["version"] = "2.0.0"
    _objs(composition["members"])[0]["version"] = "2.0.0"
    _objs(_objs(after["modules"])[0]["exports"])[0]["version"] = "2.0.0"


def test_deltas_across_all_groups_are_canonical_bytes_sorted() -> None:
    before = _document()
    after = _document()
    _cross_group_change(after)
    result = diff_structure(DeclaredRevision("before", before), DeclaredRevision("after", after))

    assert result.report.evaluated
    assert {item.group for item in result.deltas} == set(DeltaGroup)

    def sort_key(delta: StructuralDelta) -> bytes:
        return canonical_structural_ir_bytes(
            {"d": delta.to_diagnostic("before", "after").to_dict()}
        )

    assert result.deltas == tuple(sorted(result.deltas, key=sort_key))
    diagnostic_tuple = tuple(item.to_diagnostic("before", "after") for item in result.deltas)
    report_deltas = tuple(
        item
        for item in result.report.diagnostics
        if item.diagnostic_kind is DiagnosticKind.STRUCTURAL_DELTA
    )
    assert report_deltas == diagnostic_tuple


def test_deltas_match_canonical_diagnostics_when_documents_are_reordered() -> None:
    before = _document()
    after = _document()
    _cross_group_change(after)
    reordered = copy.deepcopy(after)
    module = _objs(reordered["modules"])[0]
    module["exports"] = list(reversed(_objs(module["exports"])))
    product = _objs(reordered["objectTypes"])[0]
    product["fields"] = list(reversed(_objs(product["fields"])))
    first = diff_structure(DeclaredRevision("before", before), DeclaredRevision("after", after))
    second = diff_structure(
        DeclaredRevision("before", before), DeclaredRevision("after", reordered)
    )
    assert first.deltas == second.deltas
    assert first.report.canonical_bytes() == second.report.canonical_bytes()
