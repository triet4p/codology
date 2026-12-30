from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import cast

import pytest

from codology.author.name_mapping import (
    NameConflictError,
    NameMapping,
    NameMappingError,
    Target,
    build_name_mapping,
)

ROOT = Path(__file__).resolve().parents[1]
CORPUS_IR = ROOT / "conformance" / "corpus-a" / "ir" / "replenishment.ir.json"
STRUCTURAL_IR = ROOT / "tests" / "fixtures" / "structural-ir-v2-export.json"
GENERATED_RUST = ROOT / "native" / "rust" / "generated" / "replenishment-domain" / "src" / "lib.rs"
GENERATED_TS = (
    ROOT / "native" / "typescript" / "generated" / "replenishment-domain" / "src" / "index.ts"
)
TSC = ROOT / "native" / "typescript" / "node_modules" / "typescript" / "bin" / "tsc"


def _field(name: str, logical_type: str = "str") -> dict[str, object]:
    return {"name": name, "logicalType": logical_type}


def _object(
    identity: str,
    *,
    version: str = "1.0.0",
    owner: str | None = None,
    fields: list[dict[str, object]] | None = None,
    links: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    result: dict[str, object] = {
        "identity": identity,
        "version": version,
        "fields": fields if fields is not None else [],
        "links": links if links is not None else [],
    }
    if owner is not None:
        result["owner"] = {"identity": owner, "version": "1.0.0"}
    return result


def _ir(object_types: list[dict[str, object]]) -> dict[str, object]:
    return {"irFormat": "codology.ir.minimal/1", "objectTypes": object_types}


def _shuffle_fields(raw_fields: object, rng: random.Random) -> None:
    if not isinstance(raw_fields, list):
        return
    typed_fields = cast(list[object], raw_fields)
    rng.shuffle(typed_fields)
    for item in typed_fields:
        if not isinstance(item, dict):
            continue
        member_type = cast(dict[str, object], item).get("type")
        if isinstance(member_type, dict):
            nested = cast(dict[str, object], member_type).get("fields")
            if isinstance(nested, list):
                _shuffle_fields(cast(list[object], nested), rng)


def _shuffle(document: dict[str, object], seed: int) -> dict[str, object]:
    shuffled = cast(dict[str, object], json.loads(json.dumps(document)))
    rng = random.Random(seed)
    for collection in ("objectTypes", "values", "interfaces", "compositions"):
        items = shuffled.get(collection)
        if isinstance(items, list):
            typed_items = cast(list[object], items)
            rng.shuffle(typed_items)
            for item in typed_items:
                if isinstance(item, dict):
                    typed_item = cast(dict[str, object], item)
                    _shuffle_fields(cast(object, typed_item.get("fields")), rng)
                    for members in ("links",):
                        nested = typed_item.get(members)
                        if isinstance(nested, list):
                            rng.shuffle(cast(list[object], nested))
    return shuffled


def _rust_struct_members(source: str, type_name: str) -> tuple[str, ...]:
    pattern = r"^pub struct " + re.escape(type_name) + r" \{([\s\S]*?)^\}$"
    match = re.search(pattern, source, re.MULTILINE)
    assert match is not None, f"missing generated Rust struct {type_name}"
    return tuple(
        re.findall(
            r"^    pub ([A-Za-z_][A-Za-z0-9_]*|r#[A-Za-z_][A-Za-z0-9_]*):",
            match.group(1),
            re.MULTILINE,
        )
    )


def _ts_interface_members(source: str, type_name: str) -> tuple[str, ...]:
    pattern = r"^export interface " + re.escape(type_name) + r" \{([\s\S]*?)^\}$"
    match = re.search(pattern, source, re.MULTILINE)
    assert match is not None, f"missing generated TypeScript interface {type_name}"
    return tuple(re.findall(r"^  ([A-Za-z_$][A-Za-z0-9_$]*)\??:", match.group(1), re.MULTILINE))


def _native_fields(mapping: NameMapping, owner: str) -> dict[str, str]:
    return {
        entry.wire_name: entry.native_name
        for entry in mapping.entries_for(category="field", owner=owner)
    }


def _keyword_ir() -> dict[str, object]:
    return _ir(
        [
            _object(
                "sales.catalog.order",
                owner="sales.catalog",
                fields=[
                    _field("type"),
                    _field("self", "int"),
                    _field("super", "int"),
                    _field("crate"),
                    _field("match"),
                    _field("order-id", "int"),
                    _field("constructor"),
                    _field("prototype"),
                    _field("__proto__"),
                    _field("class"),
                ],
            )
        ]
    )


def test_pinned_generators_agree_with_mapping_per_owner_on_corpus() -> None:
    document = cast(dict[str, object], json.loads(CORPUS_IR.read_text(encoding="utf-8")))
    rust_mapping = build_name_mapping("rust", document)
    ts_mapping = build_name_mapping("typescript", document)
    rust_source = GENERATED_RUST.read_text(encoding="utf-8")
    ts_source = GENERATED_TS.read_text(encoding="utf-8")
    object_types = cast(list[dict[str, object]], document["objectTypes"])

    for definition in object_types:
        identity = cast(str, definition["identity"])
        version = cast(str, definition["version"])
        owner = f"{identity}@{version}"
        fields = cast(list[dict[str, object]], definition["fields"])
        links = cast(list[dict[str, object]], definition.get("links", []))
        for target, mapping, source, reader in (
            ("rust", rust_mapping, rust_source, _rust_struct_members),
            ("typescript", ts_mapping, ts_source, _ts_interface_members),
        ):
            type_name = mapping.native_for(owner, identity, category="type", kind="object_type")
            prefix = mapping.native_for(owner, identity, category="type", kind="constant_prefix")
            if target == "rust":
                assert f'pub const {prefix}_IDENTITY: &str = "{identity}";' in source
                assert f'pub const {prefix}_VERSION: &str = "{version}";' in source
            else:
                assert f'export const {prefix}_IDENTITY =\n  "{identity}" as const;' in source
                assert f'export const {prefix}_VERSION =\n  "{version}" as const;' in source
            expected_members: list[str] = []
            for field in fields:
                wire_name = cast(str, field["name"])
                native = mapping.native_for(owner, wire_name, category="field", kind="field")
                expected_members.append(native)
                reverse = mapping.resolve(native, category="field", owner=owner, scope="")
                assert len(reverse) == 1 and reverse[0].wire_name == wire_name
            for link in links:
                wire_name = cast(str, link["name"])
                native = mapping.native_for(owner, wire_name, category="field", kind="link")
                expected_members.append(native)
                reverse = mapping.resolve(native, category="field", owner=owner, scope="")
                assert len(reverse) == 1 and reverse[0].wire_name == wire_name
            assert reader(source, type_name) == tuple(expected_members), (
                f"{target} owner {owner} mapped members disagree with generated {type_name}"
            )


def _compile_rust_fields(fields: dict[str, str]) -> None:
    rustc = shutil.which("rustc")
    if rustc is None:
        pytest.skip("rustc is not installed")
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="name-mapping-rust-", dir=scratch_root) as scratch:
        source = Path(scratch) / "escaped.rs"
        lines = ["#![allow(dead_code)]", "pub struct Escaped {"]
        lines.extend(f"    pub {native}: String," for native in fields.values())
        lines.extend(
            [
                "}",
                "pub fn wire_keys() -> Vec<&'static str> {",
                "    vec![" + ", ".join(json.dumps(key) for key in fields) + "]",
                "}",
            ]
        )
        source.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = subprocess.run(
            [rustc, "--edition", "2021", "--crate-type", "lib", str(source)],
            cwd=scratch,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


def _compile_ts_fields(fields: dict[str, str]) -> None:
    node = shutil.which("node")
    if node is None or not TSC.is_file():
        pytest.skip("TypeScript toolchain is not installed")
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="name-mapping-ts-", dir=scratch_root) as scratch:
        source = Path(scratch) / "escaped.ts"
        interface_lines = [f"  {native}: string;" for native in fields.values()]
        value_lines = [
            f"    {native}: input[{json.dumps(wire)}] as string," for wire, native in fields.items()
        ]
        encode_lines = [
            f"  wire[{json.dumps(wire)}] = value.{native};" for wire, native in fields.items()
        ]
        decode_lines = [
            f"    {native}: wire[{json.dumps(wire)}] as string," for wire, native in fields.items()
        ]
        source.write_text(
            "\n".join(
                [
                    "export interface Escaped {",
                    *interface_lines,
                    "}",
                    "export function roundTrip(input: Record<string, unknown>):",
                    "  { wire: Record<string, unknown>; result: Escaped } {",
                    "  const value: Escaped = {",
                    *value_lines,
                    "  };",
                    "  const wire: Record<string, unknown> = {};",
                    *encode_lines,
                    "  const result: Escaped = {",
                    *decode_lines,
                    "  };",
                    "  return { wire, result };",
                    "}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        compiled = subprocess.run(
            [node, str(TSC), "--strict", "--target", "es2022", "--module", "commonjs", str(source)],
            cwd=scratch,
            capture_output=True,
            text=True,
            check=False,
        )
        assert compiled.returncode == 0, compiled.stdout + compiled.stderr
        payload = {wire: f"value-{wire}" for wire in fields}
        probe = (
            "const mod = require('./escaped.js');"
            f"const input = {json.dumps(payload)};"
            "const out = mod.roundTrip(input);"
            "if (JSON.stringify(Object.keys(out.wire)) !== JSON.stringify(Object.keys(input))) "
            "throw new Error('wire keys changed');"
            "if (JSON.stringify(out.wire) !== JSON.stringify(input)) "
            "throw new Error('wire payload changed');"
        )
        for wire in ("order-id", "constructor", "__proto__", "type"):
            if wire in fields:
                probe += (
                    f"if (out.result[{json.dumps(fields[wire])}] !== input[{json.dumps(wire)}]) "
                    f"throw new Error({json.dumps('escaped field lost value: ' + wire)});"
                )
        executed = subprocess.run([node, "-e", probe], cwd=scratch, capture_output=True, text=True)
        assert executed.returncode == 0, executed.stderr


def test_rust_keyword_escapes_are_usable_and_wire_names_unchanged() -> None:
    document = _keyword_ir()
    original_wire_bytes = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    mapping = build_name_mapping("rust", document)
    owner = "sales.catalog.order@1.0.0"
    fields = _native_fields(mapping, owner)

    assert fields == {
        "type": "r#type",
        "self": "self_",
        "super": "super_",
        "crate": "crate_",
        "match": "r#match",
        "order-id": "order_id",
        "constructor": "constructor",
        "prototype": "prototype",
        "__proto__": "proto",
        "class": "r#class",
    }
    for wire_name, native_name in fields.items():
        resolved = mapping.resolve(native_name, category="field", owner=owner)
        assert len(resolved) == 1
        assert resolved[0].wire_name == wire_name
        assert resolved[0].identity == "sales.catalog.order"
        assert resolved[0].version == "1.0.0"
        assert resolved[0].module == "sales.catalog@1.0.0"
    assert (
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode() == original_wire_bytes
    )

    _compile_rust_fields(fields)


def test_typescript_keyword_and_unsafe_escapes_are_usable_and_wire_names_unchanged() -> None:
    document = _keyword_ir()
    original_wire_bytes = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    mapping = build_name_mapping("typescript", document)
    owner = "sales.catalog.order@1.0.0"
    fields = _native_fields(mapping, owner)

    assert fields == {
        "type": "type",
        "self": "self",
        "super": "super",
        "crate": "crate",
        "match": "match",
        "order-id": "order_id",
        "constructor": "constructor_",
        "prototype": "prototype_",
        "__proto__": "proto",
        "class": "class",
    }
    for wire_name, native_name in fields.items():
        resolved = mapping.resolve(native_name, category="field", owner=owner)
        assert len(resolved) == 1
        assert resolved[0].wire_name == wire_name
        assert resolved[0].owner == owner
    assert (
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode() == original_wire_bytes
    )

    _compile_ts_fields(fields)


@pytest.mark.parametrize(
    ("target", "first", "second", "expected_native"),
    [
        ("rust", "order-id", "order_id", "order_id"),
        ("rust", "self", "self_", "self_"),
        ("rust", "OrderId", "order_id", "order_id"),
        ("typescript", "order-id", "order_id", "order_id"),
        ("typescript", "constructor", "constructor_", "constructor_"),
        ("typescript", "__proto__", "proto", "proto"),
    ],
)
def test_post_normalization_collisions_report_both_sources(
    target: Target, first: str, second: str, expected_native: str
) -> None:
    # Privacy criterion: direct build_name_mapping tokenizes rejected values in both
    # NameConflictError.message and .conflict. Normalization is verified separately on
    # a non-colliding document so expected_native remains covered.
    document = _ir([_object("sales.order", fields=[_field(first), _field(second)])])

    with pytest.raises(NameConflictError) as caught:
        build_name_mapping(target, document)

    conflict = caught.value.conflict
    assert conflict.target == target
    assert conflict.category == "field"
    assert conflict.native_name == "<redacted>"
    assert len(conflict.sources) == 2
    assert {source.kind for source in conflict.sources} == {"field"}
    assert all(
        source.wire_name == "<redacted>"
        and source.owner == "<redacted>"
        and source.identity == "<redacted>"
        and source.version == "<redacted>"
        and source.module == "<redacted>"
        and source.path == "<redacted>"
        for source in conflict.sources
    )
    assert first not in str(caught.value) and second not in str(caught.value)
    assert "<redacted>" in str(caught.value)
    single = build_name_mapping(target, _ir([_object("sales.order", fields=[_field(second)])]))
    assert single.resolve(expected_native, category="field", owner="sales.order@1.0.0")


def test_same_name_in_different_owners_is_scoped_and_reverse_lookup_reports_both() -> None:
    document = _ir(
        [
            _object(
                "alpha.catalog.sales-order",
                owner="alpha.catalog",
                fields=[_field("name"), _field("order-id", "int")],
            ),
            _object(
                "beta.catalog.purchase-order",
                owner="beta.catalog",
                fields=[_field("name"), _field("order_id", "int")],
            ),
        ]
    )
    for target in ("rust", "typescript"):
        mapping = build_name_mapping(target, document)
        assert mapping.resolve("name", category="field") == tuple(
            sorted(
                mapping.resolve("name", category="field"),
                key=lambda entry: (entry.owner, entry.wire_name),
            )
        )
        all_names = mapping.resolve("name", category="field")
        assert {entry.owner for entry in all_names} == {
            "alpha.catalog.sales-order@1.0.0",
            "beta.catalog.purchase-order@1.0.0",
        }
        assert {entry.module for entry in all_names} == {
            "alpha.catalog@1.0.0",
            "beta.catalog@1.0.0",
        }
        alpha = mapping.resolve("name", category="field", owner="alpha.catalog.sales-order@1.0.0")
        beta = mapping.resolve("name", category="field", owner="beta.catalog.purchase-order@1.0.0")
        assert len(alpha) == 1 and len(beta) == 1
        assert alpha[0].identity == "alpha.catalog.sales-order" and alpha[0].wire_name == "name"
        assert beta[0].identity == "beta.catalog.purchase-order" and beta[0].wire_name == "name"
        assert mapping.native_for(
            "alpha.catalog.sales-order@1.0.0", "order-id", category="field", kind="field"
        ) == mapping.native_for(
            "beta.catalog.purchase-order@1.0.0", "order_id", category="field", kind="field"
        )


def test_shuffled_declaration_order_yields_identical_mapping_and_conflicts() -> None:
    document = _ir(
        [
            _object(
                "sales.catalog.purchase-order",
                owner="sales.catalog",
                fields=[_field("type"), _field("order-id", "int"), _field("sku")],
                links=[
                    {
                        "name": "supplier",
                        "target": {
                            "kind": "ObjectType",
                            "identity": "sales.catalog.supplier",
                            "version": "1.0.0",
                        },
                    }
                ],
            ),
            _object(
                "sales.catalog.supplier",
                owner="sales.catalog",
                fields=[_field("name"), _field("self", "int")],
            ),
            _object(
                "procurement.catalog.stock-item",
                owner="procurement.catalog",
                fields=[_field("sku"), _field("class")],
            ),
        ]
    )
    colliding = _ir(
        [
            _object("sales.order", fields=[_field("order-id"), _field("order_id")]),
            _object("procurement.order", fields=[_field("type"), _field("self")]),
        ]
    )
    for target in ("rust", "typescript"):
        baseline = build_name_mapping(target, document)
        for seed in range(6):
            assert build_name_mapping(target, _shuffle(document, seed)).entries == baseline.entries
            for entry in baseline.entries:
                assert baseline.resolve(
                    entry.native_name, category=entry.category, owner=entry.owner
                ) == build_name_mapping(target, _shuffle(document, seed)).resolve(
                    entry.native_name, category=entry.category, owner=entry.owner
                )
        with pytest.raises(NameConflictError) as baseline_conflict:
            build_name_mapping(target, colliding)
        for seed in range(6):
            with pytest.raises(NameConflictError) as shuffled_conflict:
                build_name_mapping(target, _shuffle(colliding, seed))
            assert str(shuffled_conflict.value) == str(baseline_conflict.value)
            assert (
                shuffled_conflict.value.conflict.sources == baseline_conflict.value.conflict.sources
            )


def test_namespace_version_and_type_collision_policy() -> None:
    document = _ir(
        [
            _object(
                "sales.catalog.order",
                version="2.1.0",
                owner="sales.catalog",
                fields=[_field("sku")],
            )
        ]
    )
    for target in ("rust", "typescript"):
        mapping = build_name_mapping(target, document)
        type_entry = mapping.resolve("Order", category="type")
        assert len(type_entry) == 1
        assert type_entry[0].identity == "sales.catalog.order"
        assert type_entry[0].version == "2.1.0"
        assert type_entry[0].wire_name == "sales.catalog.order"
        assert type_entry[0].module == "sales.catalog@1.0.0"
        prefix_entry = mapping.resolve("ORDER", category="type")
        assert len(prefix_entry) == 1 and prefix_entry[0].kind == "constant_prefix"

        multiple_versions = _shuffle(document, 1)
        cast(list[dict[str, object]], multiple_versions["objectTypes"]).append(
            _object("sales.catalog.order", version="2.2.0")
        )
        with pytest.raises(NameMappingError, match="multiple versions"):
            build_name_mapping(target, multiple_versions)

        cross_owner = _ir(
            [
                _object("sales.catalog.order", version="2.1.0", owner="sales.catalog"),
                _object("procurement.catalog.order", version="1.0.0", owner="procurement.catalog"),
            ]
        )
        with pytest.raises(NameConflictError) as type_conflict:
            build_name_mapping(target, cross_owner)
        # Conflict source values are tokenized at the naming authority (privacy criterion).
        assert len(type_conflict.value.conflict.sources) == 2
        assert {source.owner for source in type_conflict.value.conflict.sources} == {"<redacted>"}
        assert "<redacted>" in str(type_conflict.value)

        constant_collision = _ir(
            [
                _object("sales.fooBAR"),
                _object("sales.fooBar"),
            ]
        )
        with pytest.raises(NameConflictError, match="constant prefix"):
            build_name_mapping(target, constant_collision)

        ref_collision = _ir(
            [
                _object("sales.supplier", fields=[_field("name")]),
                _object("sales.supplier_ref"),
            ]
        )
        # Privacy criterion: identity-derived type names are tokenized in conflicts.
        with pytest.raises(NameConflictError, match="emitted for both"):
            build_name_mapping(target, ref_collision)

    with pytest.raises(NameMappingError, match="shadows a prelude or reserved type"):
        build_name_mapping("rust", _ir([_object("other.string")]))


def test_wire_payload_names_byte_identical_before_and_after_mapping() -> None:
    document = cast(dict[str, object], json.loads(CORPUS_IR.read_text(encoding="utf-8")))
    before = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    rust_mapping = build_name_mapping("rust", document)
    ts_mapping = build_name_mapping("typescript", document)
    after = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert before.encode("utf-8") == after.encode("utf-8")

    payload = cast(
        dict[str, object],
        json.loads(
            (ROOT / "conformance" / "corpus-a" / "payloads" / "valid-product.json").read_text(
                encoding="utf-8"
            )
        ),
    )
    payload_before = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    for mapping in (rust_mapping, ts_mapping):
        owner = "replenishment.product@1.0.0"
        wire_names = {
            entry.wire_name for entry in mapping.entries_for(category="field", owner=owner)
        }
        assert wire_names == {
            "name",
            "on_hand",
            "reserved_stock",
            "target_stock",
            "supplier",
            "warehouse",
        }
        assert set(cast(dict[str, object], payload["fields"])) <= wire_names
    assert (
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8") == payload_before
    )


def test_module_namespace_rules_and_collisions() -> None:
    document: dict[str, object] = {
        "irFormat": "codology.ir.minimal/1",
        "modules": [
            {"identity": "sales.stock_catalog", "version": "1.0.0"},
            {"identity": "procurement.supply", "version": "2.0.0"},
        ],
        "objectTypes": [],
    }
    rust = build_name_mapping("rust", document)
    ts = build_name_mapping("typescript", document)
    assert rust.resolve("stock_catalog", category="module")[0].identity == "sales.stock_catalog"
    assert ts.resolve("stock-catalog", category="module")[0].identity == "sales.stock_catalog"
    assert rust.resolve("supply", category="module")[0].version == "2.0.0"
    assert ts.resolve("supply", category="module")[0].version == "2.0.0"

    colliding = cast(dict[str, object], json.loads(json.dumps(document)))
    cast(list[dict[str, object]], colliding["modules"]).append(
        {"identity": "finance.stock-catalog", "version": "1.0.0"}
    )
    cases: tuple[tuple[Target, str], ...] = (
        ("rust", "stock_catalog"),
        ("typescript", "stock-catalog"),
    )
    for target, expected_native in cases:
        assert build_name_mapping(target, document).resolve(expected_native, category="module")
        with pytest.raises(NameConflictError) as caught:
            build_name_mapping(target, colliding)
        # Conflict source values are tokenized at the naming authority (privacy criterion).
        assert caught.value.conflict.category == "module"
        assert caught.value.conflict.native_name == "<redacted>"
        assert len(caught.value.conflict.sources) == 2
        assert {source.identity for source in caught.value.conflict.sources} == {"<redacted>"}
        assert "<redacted>" in str(caught.value)


def test_structural_ir_v2_validated_fixture_mapping() -> None:
    document = cast(dict[str, object], json.loads(STRUCTURAL_IR.read_text(encoding="utf-8")))
    for target in ("rust", "typescript"):
        baseline = build_name_mapping(target, document)
        assert build_name_mapping(target, _shuffle(document, 7)).entries == baseline.entries
        amount = baseline.resolve("amount", category="field", owner="inventory.money@1.0.0")
        assert len(amount) == 1
        assert amount[0].identity == "inventory.money"
        assert amount[0].wire_name == "amount"
        money = baseline.resolve("Money", category="type")
        assert any(
            entry.identity == "inventory.money" and entry.version == "1.0.0" for entry in money
        )
