from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
import sys
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

from codology.author.compiler_api import CompilerExportError, export_structural_ir
from codology.declarations import Module, ObjectType
from codology.model.loading import ModuleDeclarations
from codology.model.snapshot import DefinitionKey
from codology.model.structural_ir import StructuralIrError, ValueReferenceType, read_structural_ir
from examples.replenishment import model as replenishment

_ROOT = Path(__file__).resolve().parents[1]
_MODEL_PATH = Path(__file__).parent / "fixtures" / "structural_ir_export_model.py"
_FIXTURE = Path(__file__).parent / "fixtures" / "structural-ir-v2-export.json"
_ROOT_KEYS = (
    "inventory.product@1.0.0",
    "inventory.catalog_warehouse@1.0.0",
    "inventory.alternate_supplier@1.0.0",
    "inventory.lookalike@1.0.0",
)
_CATALOG = {"identity": "inventory.catalog", "version": "1.0.0"}
_SUPPLY = {"identity": "inventory.supply", "version": "1.0.0"}


def _owner(identity: str) -> dict[str, str]:
    return _CATALOG if identity == "inventory.catalog" else _SUPPLY


def _scalar(name: str) -> dict[str, str]:
    return {"kind": "scalar", "name": name}


def _field(
    name: str,
    field_type: Mapping[str, object],
    *,
    required: bool | None = None,
    nullable: bool | None = None,
    unit: str | None = None,
) -> dict[str, object]:
    result: dict[str, object] = {"name": name, "type": dict(field_type)}
    if required is not None:
        result["required"] = required
    if nullable is not None:
        result["nullable"] = nullable
    if unit is not None:
        result["unit"] = unit
    return result


def _reference(identity: str) -> dict[str, str]:
    return {"identity": identity, "version": "1.0.0"}


def _export(kind: str, identity: str) -> dict[str, str]:
    return {"kind": kind, "identity": identity, "version": "1.0.0"}


def _object_type(
    identity: str,
    owner: str,
    fields: list[dict[str, object]],
    *,
    key_type: str | None = None,
    links: list[dict[str, object]] | None = None,
    implements: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    result: dict[str, object] = {
        "identity": identity,
        "version": "1.0.0",
        "kind": "ObjectType",
        "owner": _owner(owner),
        "fields": fields,
        "links": links or [],
        "implements": implements or [],
    }
    if key_type is not None:
        result["keyType"] = key_type
    return result


def _expected_document() -> dict[str, object]:
    money = {"kind": "valueRef", "target": _reference("inventory.money")}
    money_alt = {"kind": "valueRef", "target": _reference("inventory.money_alt")}
    tree = {"kind": "valueRef", "target": _reference("inventory.tree_node")}
    name = _field("name", _scalar("str"), required=True, nullable=False)
    return {
        "irFormat": "codology.ir.minimal/2",
        "modules": [
            {
                "identity": "inventory.catalog",
                "version": "1.0.0",
                "exports": [
                    _export("ObjectType", "inventory.catalog_warehouse"),
                    _export("ObjectType", "inventory.product"),
                    _export("ObjectType", "inventory.supplier"),
                    _export("Value", "inventory.money"),
                    _export("Value", "inventory.money_alt"),
                    _export("Value", "inventory.tree_node"),
                ],
            },
            {
                "identity": "inventory.supply",
                "version": "1.0.0",
                "exports": [
                    _export("Composition", "inventory.supply_heads"),
                    _export("Interface", "inventory.supply_head"),
                    _export("ObjectType", "inventory.alternate_supplier"),
                    _export("ObjectType", "inventory.lookalike"),
                    _export("ObjectType", "inventory.warehouse"),
                ],
            },
        ],
        "objectTypes": [
            _object_type(
                "inventory.alternate_supplier",
                "inventory.supply",
                [name],
                implements=[_reference("inventory.supply_head")],
            ),
            _object_type(
                "inventory.catalog_warehouse",
                "inventory.catalog",
                [name],
                key_type="LOCAL-WH",
            ),
            _object_type("inventory.lookalike", "inventory.supply", [name]),
            _object_type(
                "inventory.private_note",
                "inventory.catalog",
                [_field("note", _scalar("str"))],
            ),
            _object_type(
                "inventory.product",
                "inventory.catalog",
                [
                    _field("backup_limit", money_alt, required=True, nullable=False),
                    _field("credit_limit", money, required=True, nullable=False),
                    _field(
                        "receipt_label",
                        {
                            "kind": "inlineValue",
                            "fields": [
                                _field("code", _scalar("str"), required=True, nullable=False)
                            ],
                        },
                        required=False,
                        nullable=True,
                    ),
                    _field("reserve_limit", money, required=True, nullable=False),
                    _field(
                        "shipping_label",
                        {
                            "kind": "inlineValue",
                            "fields": [
                                _field("code", _scalar("str"), required=False, nullable=True)
                            ],
                        },
                        required=False,
                        nullable=True,
                    ),
                    _field("tree", tree, required=True, nullable=False),
                ],
                key_type="SKU",
                links=[
                    {
                        "name": "audit",
                        "target": {
                            "kind": "ObjectType",
                            "identity": "inventory.private_note",
                            "version": "1.0.0",
                        },
                        "cardinality": "many",
                        "required": False,
                        "navigable": False,
                        "visibility": "internal",
                    },
                    {
                        "name": "supplier",
                        "target": {
                            "kind": "ObjectType",
                            "identity": "inventory.supplier",
                            "version": "1.0.0",
                        },
                        "cardinality": "one",
                        "required": True,
                        "navigable": True,
                        "visibility": "exported",
                    },
                    {
                        "name": "warehouse",
                        "target": {
                            "kind": "ObjectType",
                            "identity": "inventory.warehouse",
                            "version": "1.0.0",
                        },
                        "cardinality": "one",
                        "required": True,
                        "navigable": True,
                        "visibility": "exported",
                    },
                ],
                implements=[],
            ),
            _object_type(
                "inventory.supplier",
                "inventory.catalog",
                [name],
                implements=[_reference("inventory.supply_head")],
            ),
            _object_type(
                "inventory.warehouse",
                "inventory.supply",
                [name],
                key_type="WH",
                implements=[_reference("inventory.supply_head")],
            ),
        ],
        "values": [
            {
                "identity": "inventory.money",
                "version": "1.0.0",
                "kind": "Value",
                "owner": _CATALOG,
                "fields": [
                    _field("amount", _scalar("int"), required=True, nullable=False, unit="cents"),
                    _field("currency", _scalar("str"), required=True, nullable=False),
                ],
            },
            {
                "identity": "inventory.money_alt",
                "version": "1.0.0",
                "kind": "Value",
                "owner": _CATALOG,
                "fields": [
                    _field("amount", _scalar("int"), required=True, nullable=False),
                    _field("currency", _scalar("str"), required=True, nullable=False),
                ],
            },
            {
                "identity": "inventory.tree_node",
                "version": "1.0.0",
                "kind": "Value",
                "owner": _CATALOG,
                "fields": [
                    _field("label", _scalar("str"), required=True, nullable=False),
                    _field(
                        "next",
                        {"kind": "valueRef", "target": _reference("inventory.tree_node")},
                    ),
                ],
            },
        ],
        "interfaces": [
            {
                "identity": "inventory.supply_head",
                "version": "1.0.0",
                "kind": "Interface",
                "owner": _SUPPLY,
                "fields": [name],
            }
        ],
        "compositions": [
            {
                "identity": "inventory.supply_heads",
                "version": "1.0.0",
                "kind": "Composition",
                "owner": _SUPPLY,
                "contract": _reference("inventory.supply_head"),
                "members": [
                    _reference("inventory.supplier"),
                    _reference("inventory.warehouse"),
                ],
            }
        ],
    }


def _model_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_structural_ir_fixture_model", _MODEL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _raw_fixture() -> dict[str, object]:
    decoded = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    assert isinstance(decoded, dict)
    return cast(dict[str, object], decoded)


def _records(document: dict[str, object], section: str) -> list[dict[str, object]]:
    values = document[section]
    assert isinstance(values, list)
    records = cast(list[object], values)
    return [cast(dict[str, object], value) for value in records]


def _index(records: list[dict[str, object]], identity: str) -> int:
    return next(index for index, record in enumerate(records) if record["identity"] == identity)


def _link_index(product: dict[str, object], name: str) -> int:
    links = cast(list[dict[str, object]], product["links"])
    return next(index for index, link in enumerate(links) if link["name"] == name)


def _assert_reader_error(document: dict[str, object], code: str, path: str) -> StructuralIrError:
    with pytest.raises(StructuralIrError) as raised:
        read_structural_ir(json.dumps(document, ensure_ascii=False))
    assert raised.value.code == code
    assert raised.value.path == path
    return raised.value


def test_structural_export_matches_complete_independent_declaration_oracle() -> None:
    model = _model_module()
    groups, roots = model.build_model()
    payload = export_structural_ir(groups, roots)

    assert payload == _FIXTURE.read_bytes()
    assert not payload.startswith(b"\xef\xbb\xbf")
    assert not payload.endswith(b"\n")
    assert json.loads(payload) == _expected_document()

    document = read_structural_ir(payload)
    product = document.object_type("inventory.product", "1.0.0")
    assert product is not None
    assert product.key_type == "SKU"
    assert product.owner.identity == "inventory.catalog"
    assert product.owner.version == "1.0.0"
    fields = {field.name: field for field in product.fields}
    credit_type = fields["credit_limit"].type
    assert isinstance(credit_type, ValueReferenceType)
    assert credit_type.target.identity == "inventory.money"
    assert fields["credit_limit"].required is True
    assert fields["credit_limit"].nullable is False
    assert fields["receipt_label"].required is False
    assert fields["receipt_label"].nullable is True
    assert fields["shipping_label"].required is False
    assert fields["shipping_label"].nullable is True
    tree_type = fields["tree"].type
    assert isinstance(tree_type, ValueReferenceType)
    assert tree_type.target.version == "1.0.0"
    links = {item.name: item for item in product.links}
    assert links["warehouse"].target.identity == "inventory.warehouse"
    assert links["warehouse"].target.version == "1.0.0"
    assert links["warehouse"].required is True
    assert links["warehouse"].navigable is True
    assert links["warehouse"].visibility == "exported"
    assert links["audit"].visibility == "internal"
    assert links["audit"].required is False
    assert document.object_type("inventory.catalog_warehouse", "1.0.0") is not None
    assert document.object_type("inventory.warehouse", "1.0.0") is not None
    alternate = document.object_type("inventory.alternate_supplier", "1.0.0")
    lookalike = document.object_type("inventory.lookalike", "1.0.0")
    assert alternate is not None and alternate.implements
    assert lookalike is not None and not lookalike.implements
    money_value = document.value("inventory.money", "1.0.0")
    assert money_value is not None
    assert money_value.fields[0].unit == "cents"
    assert document.value("inventory.money_alt", "1.0.0") is not None
    tree_node = document.value("inventory.tree_node", "1.0.0")
    assert tree_node is not None
    tree_reference = tree_node.fields[1].type
    assert isinstance(tree_reference, ValueReferenceType)
    assert tree_reference.target.identity == "inventory.tree_node"
    composition = document.composition("inventory.supply_heads", "1.0.0")
    assert composition is not None
    assert [member.identity for member in composition.members] == [
        "inventory.supplier",
        "inventory.warehouse",
    ]
    assert "inventory.alternate_supplier" not in {member.identity for member in composition.members}


def test_export_is_path_and_class_name_independent_for_the_same_pinned_facts(
    tmp_path: Path,
) -> None:
    model = _model_module()
    groups, roots = model.build_model()
    baseline = export_structural_ir(groups, roots)
    renamed_groups, renamed_roots = model.build_model(rename_supply_warehouse=True)
    renamed_payload = export_structural_ir(
        tuple(reversed(renamed_groups)),
        tuple(reversed(renamed_roots)),
    )
    assert renamed_payload == baseline

    first = tmp_path / "path-a" / "model.py"
    second = tmp_path / "nested" / "path-b" / "model.py"
    first.parent.mkdir(parents=True)
    second.parent.mkdir(parents=True)
    shutil.copyfile(_MODEL_PATH, first)
    shutil.copyfile(_MODEL_PATH, second)

    def cli_export(path: Path) -> subprocess.CompletedProcess[bytes]:
        root_arguments = [argument for root in _ROOT_KEYS for argument in ("--root", root)]
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "codology.author.cli",
                "export-structural",
                "--model",
                str(path),
                *root_arguments,
            ],
            cwd=_ROOT,
            capture_output=True,
            check=False,
        )

    first_result = cli_export(first)
    second_result = cli_export(second)
    assert first_result.returncode == 0, first_result.stderr.decode("utf-8")
    assert second_result.returncode == 0, second_result.stderr.decode("utf-8")
    assert first_result.stdout == second_result.stdout == baseline


def test_exporter_uses_real_replenishment_and_cross_module_linked_declarations() -> None:
    groups = (replenishment.REPLENISHMENT_GROUP, replenishment.PURCHASE_ORDER_GROUP)
    payload = export_structural_ir(groups, (replenishment.PURCHASE_ORDER,))
    document = read_structural_ir(payload)

    order = document.object_type("replenishment.purchase_order", "1.0.0")
    assert order is not None
    assert {item.name for item in order.links} == {"product", "supplier", "warehouse"}
    product = document.object_type("replenishment.product", "1.0.0")
    assert product is not None
    assert {item.name for item in product.links} == {"supplier", "warehouse"}
    assert document.interface("replenishment.supply_head", "1.0.0") is not None
    composition = document.composition("replenishment.supply_heads", "1.0.0")
    assert composition is not None
    assert {item.identity for item in composition.members} == {
        "replenishment.supplier",
        "replenishment.warehouse",
    }
    assert {module.identity for module in document.modules} == {
        "replenishment.catalog",
        "replenishment.purchase_order_catalog",
    }


def test_exported_document_mutations_are_visible_or_rejected_at_exact_edges() -> None:
    original = _raw_fixture()
    object_types = _records(original, "objectTypes")
    product_index = _index(object_types, "inventory.product")
    product = object_types[product_index]
    product_path = f"/objectTypes/{product_index}"

    missing_owner = copy.deepcopy(original)
    missing_product = _records(missing_owner, "objectTypes")[product_index]
    del missing_product["owner"]
    _assert_reader_error(missing_owner, "invalid_document", f"{product_path}/owner")

    wrong_owner = copy.deepcopy(original)
    wrong_product = _records(wrong_owner, "objectTypes")[product_index]
    wrong_product["owner"] = {"identity": "inventory.supply", "version": "1.0.0"}
    modules = _records(wrong_owner, "modules")
    catalog_index = _index(modules, "inventory.catalog")
    exports = cast(list[dict[str, object]], modules[catalog_index]["exports"])
    product_export = _index(exports, "inventory.product")
    _assert_reader_error(
        wrong_owner,
        "invalid_document",
        f"/modules/{catalog_index}/exports/{product_export}",
    )

    wrong_owner_version = copy.deepcopy(original)
    wrong_version_product = _records(wrong_owner_version, "objectTypes")[product_index]
    cast(dict[str, object], wrong_version_product["owner"])["version"] = "9.9.9"
    wrong_modules = _records(wrong_owner_version, "modules")
    wrong_catalog = wrong_modules[_index(wrong_modules, "inventory.catalog")]
    wrong_exports = cast(list[dict[str, object]], wrong_catalog["exports"])
    wrong_exports[:] = [
        export for export in wrong_exports if export["identity"] != "inventory.product"
    ]
    _assert_reader_error(
        wrong_owner_version,
        "missing_target",
        f"{product_path}/owner/version",
    )

    warehouse_index = _link_index(product, "warehouse")
    link_path = f"{product_path}/links/{warehouse_index}/target"
    wrong_kind = copy.deepcopy(original)
    wrong_kind_product = _records(wrong_kind, "objectTypes")[product_index]
    wrong_link = cast(list[dict[str, object]], wrong_kind_product["links"])[warehouse_index]
    cast(dict[str, object], wrong_link["target"])["kind"] = "Value"
    _assert_reader_error(wrong_kind, "wrong_kind", f"{link_path}/kind")

    missing_target = copy.deepcopy(original)
    missing_target_product = _records(missing_target, "objectTypes")[product_index]
    missing_link = cast(list[dict[str, object]], missing_target_product["links"])[warehouse_index]
    cast(dict[str, object], missing_link["target"])["version"] = "9.9.9"
    _assert_reader_error(missing_target, "missing_target", f"{link_path}/version")

    changed = copy.deepcopy(original)
    changed_product = _records(changed, "objectTypes")[product_index]
    changed_fields = cast(list[dict[str, object]], changed_product["fields"])
    credit_limit = next(field for field in changed_fields if field["name"] == "credit_limit")
    credit_limit["required"] = False
    cast(dict[str, object], credit_limit["type"])["target"] = {
        "identity": "inventory.money_alt",
        "version": "1.0.0",
    }
    updated = read_structural_ir(json.dumps(changed, ensure_ascii=False))
    updated_product = updated.object_type("inventory.product", "1.0.0")
    assert updated_product is not None
    changed_field = {field.name: field for field in updated_product.fields}["credit_limit"]
    assert changed_field.required is False
    changed_type = changed_field.type
    assert isinstance(changed_type, ValueReferenceType)
    assert changed_type.target.identity == "inventory.money_alt"


def test_legacy_export_remains_separate_from_the_structural_v2_route() -> None:
    from codology.author.compiler_api import export

    legacy = export(
        (replenishment.REPLENISHMENT_GROUP,),
        (DefinitionKey("replenishment.product", "1.0.0"),),
    )
    assert json.loads(legacy)["irFormat"] == "codology.ir.minimal/1"
    structural = export_structural_ir(
        (replenishment.REPLENISHMENT_GROUP,),
        (replenishment.PRODUCT,),
    )
    assert json.loads(structural)["irFormat"] == "codology.ir.minimal/2"


def test_exporter_rejects_unrepresentable_decimal_declaration_without_fallback() -> None:
    class DecimalRecord(ObjectType):
        identity = "descriptor.decimal_record"
        version = "1.0.0"
        amount: Decimal

    class DescriptorModule(Module):
        identity = "descriptor.module"
        version = "1.0.0"
        exports = (DecimalRecord,)

    group = ModuleDeclarations(DescriptorModule, (DecimalRecord,))
    with pytest.raises(CompilerExportError) as raised:
        export_structural_ir(
            (group,),
            (DefinitionKey("descriptor.decimal_record", "1.0.0"),),
        )
    diagnostic = raised.value.diagnostics[0]
    assert diagnostic.group == "ir-unsupported-fact"
    assert "faithful structural IR" in diagnostic.message
