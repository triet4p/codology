"""Build deterministic B/C experiment inputs from the frozen Corpus A baseline.

The generated fixtures describe reproducible experiments, not immutable B/C
consumer packages or published bundles.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures"
A_IR_PATH = ROOT / "conformance" / "corpus-a" / "ir" / "replenishment.ir.json"
A_PAYLOAD_PATH = ROOT / "conformance" / "corpus-a" / "payloads" / "valid-product.json"
PRODUCT = "replenishment.product"
A_VERSION = "1.0.0"
B_VERSION = "1.1.0"
C_VERSION = "2.0.0"


def _read_object(path: Path) -> dict[str, object]:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict), f"expected a JSON object in {path}"
    return cast(dict[str, object], value)


def _product(document: Mapping[str, object]) -> dict[str, object]:
    raw_types = document.get("objectTypes")
    assert isinstance(raw_types, list)
    for candidate in cast(list[object], raw_types):
        if isinstance(candidate, dict):
            definition = cast(dict[str, object], candidate)
            if definition.get("identity") == PRODUCT:
                return definition
    raise AssertionError(f"{PRODUCT} is missing from the IR")


def _optional_ir(a_document: Mapping[str, object]) -> dict[str, object]:
    document = copy.deepcopy(dict(a_document))
    fields = _product(document).get("fields")
    assert isinstance(fields, list)
    cast(list[object], fields).append(
        {"name": "safety_stock", "logicalType": "int", "required": False, "nullable": False}
    )
    return document


def _payload_variant(a_payload: Mapping[str, object], safety_stock: object) -> dict[str, object]:
    payload = copy.deepcopy(dict(a_payload))
    fields = payload.get("fields")
    assert isinstance(fields, dict)
    cast(dict[str, object], fields)["safety_stock"] = safety_stock
    return payload


def _breaking_ir(a_document: Mapping[str, object]) -> dict[str, object]:
    document = copy.deepcopy(dict(a_document))
    product = _product(document)
    raw_fields = product.get("fields")
    assert isinstance(raw_fields, list)
    fields = cast(list[object], raw_fields)
    indexes: list[int] = []
    for index, raw_field in enumerate(fields):
        if isinstance(raw_field, dict):
            field = cast(dict[str, object], raw_field)
            if field.get("name") == "target_stock":
                indexes.append(index)
    assert len(indexes) == 1, "Corpus A must define target_stock exactly once"
    fields[indexes[0]] = {
        "name": "reorder_target",
        "logicalType": "int",
        "required": True,
        "nullable": False,
    }
    product["version"] = C_VERSION
    raw_modules = document.get("modules")
    assert isinstance(raw_modules, list)
    updated_exports = 0
    for raw_module in cast(list[object], raw_modules):
        if not isinstance(raw_module, dict):
            continue
        module = cast(dict[str, object], raw_module)
        raw_exports = module.get("exports")
        if not isinstance(raw_exports, list):
            continue
        for raw_export in cast(list[object], raw_exports):
            if not isinstance(raw_export, dict):
                continue
            export = cast(dict[str, object], raw_export)
            if export.get("identity") == PRODUCT:
                assert export.get("version") == A_VERSION
                export["version"] = C_VERSION
                updated_exports += 1
    assert updated_exports == 1, "the C module must export the changed Product version"
    return document


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def build_experiment_fixtures() -> dict[str, bytes]:
    """Return the exact durable input bytes for the reproducible B/C experiments."""
    a_ir = _read_object(A_IR_PATH)
    a_payload = _read_object(A_PAYLOAD_PATH)
    b_ir = _optional_ir(a_ir)
    b_versioned_ir = copy.deepcopy(b_ir)
    _product(b_versioned_ir)["version"] = B_VERSION

    c_ir = _breaking_ir(a_ir)
    c_payload = {
        "wireFormat": "codology.wire.seed/1",
        "identity": PRODUCT,
        "version": C_VERSION,
        "fields": {
            "name": "Atlas",
            "on_hand": "9007199254740993",
            "reserved_stock": "3",
            "reorder_target": "12",
            "warehouse": {
                "kind": "ObjectType",
                "identity": "replenishment.warehouse",
                "version": A_VERSION,
                "key": {"name": "WH-01"},
            },
            "supplier": {
                "kind": "ObjectType",
                "identity": "replenishment.supplier",
                "version": A_VERSION,
                "key": {"name": "SU-01"},
            },
        },
    }
    c_old_name_payload = copy.deepcopy(a_payload)
    c_old_name_payload["version"] = C_VERSION
    c_missing_reorder_payload = copy.deepcopy(c_old_name_payload)
    missing_fields = c_missing_reorder_payload.get("fields")
    assert isinstance(missing_fields, dict)
    del cast(dict[str, object], missing_fields)["target_stock"]

    return {
        "b/ir.json": _json_bytes(b_ir),
        "b/versioned.ir.json": _json_bytes(b_versioned_ir),
        "b/payload-zero.json": _json_bytes(_payload_variant(a_payload, "0")),
        "b/payload-positive.json": _json_bytes(_payload_variant(a_payload, "7")),
        "b/payload-null.json": _json_bytes(_payload_variant(a_payload, None)),
        "b/malformed.payload.json": b"{",
        "c/ir.json": _json_bytes(c_ir),
        "c/payload-valid.json": _json_bytes(c_payload),
        "c/payload-old-name.json": _json_bytes(c_old_name_payload),
        "c/payload-missing-reorder.json": _json_bytes(c_missing_reorder_payload),
    }


def write_experiment_fixtures(output: Path) -> int:
    """Write generated experiment inputs below ``output`` and return file count."""
    fixtures = build_experiment_fixtures()
    for relative_path, content in fixtures.items():
        target = output / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return len(fixtures)
