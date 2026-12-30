from __future__ import annotations

import json
import random
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import cast

import pytest

from codology.author.name_mapping import (
    NameConflictError,
    NameMapping,
    Target,
    build_name_mapping,
)
from codology.model.structural_ir import read_structural_ir

ROOT = Path(__file__).resolve().parents[1]
STRUCTURAL_IR = ROOT / "tests" / "fixtures" / "structural-ir-v2-export.json"
TSC = ROOT / "native" / "typescript" / "node_modules" / "typescript" / "bin" / "tsc"


def _object(
    identity: str,
    *,
    version: str = "1.0.0",
    owner: str | None = None,
    fields: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    result: dict[str, object] = {
        "identity": identity,
        "version": version,
        "fields": fields if fields is not None else [],
        "links": [],
    }
    if owner is not None:
        result["owner"] = {"identity": owner, "version": "1.0.0"}
    return result


def _scalar_field(name: str) -> dict[str, object]:
    return {"name": name, "type": {"kind": "scalar", "name": "str"}}


def _inline_field(name: str, fields: list[dict[str, object]]) -> dict[str, object]:
    return {"name": name, "type": {"kind": "inlineValue", "fields": fields}}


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
    items = cast(list[object], shuffled["objectTypes"])
    rng.shuffle(items)
    for item in items:
        typed_item = cast(dict[str, object], item)
        _shuffle_fields(cast(object, typed_item.get("fields")), rng)
        links = typed_item.get("links")
        if isinstance(links, list):
            rng.shuffle(cast(list[object], links))
    return shuffled


def _compile_rust_fields(fields: dict[str, str]) -> None:
    rustc = shutil.which("rustc")
    if rustc is None:
        pytest.skip("rustc is not installed")
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nested-name-rust-", dir=scratch_root) as scratch:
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
    with tempfile.TemporaryDirectory(prefix="nested-name-ts-", dir=scratch_root) as scratch:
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
        for wire in ("order-id", "constructor", "__proto__", "type", "match"):
            if wire in fields:
                probe += (
                    f"if (out.result[{json.dumps(fields[wire])}] !== input[{json.dumps(wire)}]) "
                    f"throw new Error({json.dumps('escaped field lost value: ' + wire)});"
                )
        executed = subprocess.run([node, "-e", probe], cwd=scratch, capture_output=True, text=True)
        assert executed.returncode == 0, executed.stderr


def _nested_keyword_ir() -> dict[str, object]:
    return {
        "irFormat": "codology.ir.minimal/2",
        "objectTypes": [
            _object(
                "sales.catalog.order",
                owner="sales.catalog",
                fields=[
                    _inline_field(
                        "label",
                        [
                            _scalar_field("type"),
                            _scalar_field("self"),
                            _scalar_field("constructor"),
                            _scalar_field("order-id"),
                            _scalar_field("__proto__"),
                            _inline_field(
                                "sub", [_scalar_field("match"), _scalar_field("prototype")]
                            ),
                        ],
                    ),
                    _scalar_field("sku"),
                ],
            )
        ],
    }


def _scope(*segments: str) -> str:
    return "".join(f"{len(segment)}:{segment}" for segment in segments)


def _scoped_fields(mapping: NameMapping, owner: str, scope: str) -> dict[str, str]:
    return {
        entry.wire_name: entry.native_name
        for entry in mapping.entries_for(category="field", owner=owner, scope=scope)
    }


def test_nested_inline_fields_reverse_lookup_and_scope() -> None:
    document = cast(dict[str, object], json.loads(STRUCTURAL_IR.read_text(encoding="utf-8")))
    for target in ("rust", "typescript"):
        mapping = build_name_mapping(target, document)
        codes = mapping.resolve("code", category="field")
        assert len(codes) == 2
        assert {entry.scope for entry in codes} == {
            _scope("receipt_label"),
            _scope("shipping_label"),
        }
        assert all(entry.owner == "inventory.product@1.0.0" for entry in codes)
        assert all(entry.wire_name == "code" and entry.native_name == "code" for entry in codes)
        for scope in (_scope("receipt_label"), _scope("shipping_label")):
            scoped = mapping.resolve("code", category="field", scope=scope)
            assert len(scoped) == 1
            assert scoped[0].identity == "inventory.product"
            assert scoped[0].version == "1.0.0"
            assert scoped[0].wire_name == "code"


def test_nested_keyword_escaping_usable_for_both_targets() -> None:
    document = _nested_keyword_ir()
    original_bytes = json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    owner = "sales.catalog.order@1.0.0"
    rust_mapping = build_name_mapping("rust", document)
    ts_mapping = build_name_mapping("typescript", document)

    rust_scoped = _scoped_fields(rust_mapping, owner, _scope("label"))
    ts_scoped = _scoped_fields(ts_mapping, owner, _scope("label"))
    assert rust_scoped == {
        "type": "r#type",
        "self": "self_",
        "constructor": "constructor",
        "order-id": "order_id",
        "__proto__": "proto",
        "sub": "sub",
    }
    assert ts_scoped == {
        "type": "type",
        "self": "self",
        "constructor": "constructor_",
        "order-id": "order_id",
        "__proto__": "proto",
        "sub": "sub",
    }
    rust_deep = _scoped_fields(rust_mapping, owner, _scope("label", "sub"))
    ts_deep = _scoped_fields(ts_mapping, owner, _scope("label", "sub"))
    assert rust_deep == {"match": "r#match", "prototype": "prototype"}
    assert ts_deep == {"match": "match", "prototype": "prototype_"}

    for mapping in (rust_mapping, ts_mapping):
        cases = (
            (_scope("label"), rust_scoped if mapping.target == "rust" else ts_scoped),
            (_scope("label", "sub"), rust_deep if mapping.target == "rust" else ts_deep),
        )
        for scope, expected in cases:
            for wire_name, native_name in expected.items():
                resolved = mapping.resolve(native_name, category="field", owner=owner, scope=scope)
                assert len(resolved) == 1
                assert resolved[0].wire_name == wire_name
                assert resolved[0].identity == "sales.catalog.order"
                assert (
                    mapping.native_for(
                        owner, wire_name, category="field", kind="field", scope=scope
                    )
                    == native_name
                )
    assert json.dumps(document, sort_keys=True, separators=(",", ":")).encode() == original_bytes

    _compile_rust_fields({**rust_scoped, **rust_deep})
    _compile_ts_fields({**ts_scoped, **ts_deep})


@pytest.mark.parametrize(
    ("target", "first", "second", "expected_native"),
    [
        ("rust", "order-id", "order_id", "order_id"),
        ("rust", "self", "self_", "self_"),
        ("typescript", "order-id", "order_id", "order_id"),
        ("typescript", "constructor", "constructor_", "constructor_"),
    ],
)
def test_nested_collision_within_scope_reports_both_sources(
    target: Target, first: str, second: str, expected_native: str
) -> None:
    document = _nested_keyword_ir()
    definition = cast(dict[str, object], cast(list[object], document["objectTypes"])[0])
    fields = cast(list[dict[str, object]], definition["fields"])
    label = cast(dict[str, object], fields[0]["type"])
    label["fields"] = [_scalar_field(first), _scalar_field(second)]
    with pytest.raises(NameConflictError) as caught:
        build_name_mapping(target, document)
    # Privacy criterion: direct build_name_mapping tokenizes rejected wire names and
    # scopes in conflicts; nested normalization is verified on a non-colliding document.
    conflict = caught.value.conflict
    assert conflict.target == target
    assert conflict.category == "field"
    assert conflict.native_name == "<redacted>"
    assert len(conflict.sources) == 2
    assert {source.kind for source in conflict.sources} == {"field"}
    assert {source.scope for source in conflict.sources} == {"<redacted>"}
    assert {source.wire_name for source in conflict.sources} == {"<redacted>"}
    assert first not in str(caught.value) and second not in str(caught.value)
    single = _nested_keyword_ir()
    single_def = cast(dict[str, object], cast(list[object], single["objectTypes"])[0])
    single_fields = cast(list[dict[str, object]], single_def["fields"])
    cast(dict[str, object], single_fields[0]["type"])["fields"] = [_scalar_field(second)]
    assert build_name_mapping(target, single).resolve(
        expected_native, category="field", owner="sales.catalog.order@1.0.0", scope=_scope("label")
    )


def test_nested_same_name_across_owners_is_scoped_and_reverse_lookup_reports_both() -> None:
    document: dict[str, object] = {
        "irFormat": "codology.ir.minimal/2",
        "objectTypes": [
            _object(
                "alpha.catalog.sales-order",
                owner="alpha.catalog",
                fields=[_inline_field("label", [_scalar_field("order-id")])],
            ),
            _object(
                "beta.catalog.purchase-order",
                owner="beta.catalog",
                fields=[_inline_field("label", [_scalar_field("order_id")])],
            ),
        ],
    }
    for target in ("rust", "typescript"):
        mapping = build_name_mapping(target, document)
        all_matches = mapping.resolve("order_id", category="field")
        assert len(all_matches) == 2
        assert {entry.owner for entry in all_matches} == {
            "alpha.catalog.sales-order@1.0.0",
            "beta.catalog.purchase-order@1.0.0",
        }
        assert {entry.scope for entry in all_matches} == {_scope("label")}
        alpha = mapping.resolve(
            "order_id",
            category="field",
            owner="alpha.catalog.sales-order@1.0.0",
            scope=_scope("label"),
        )
        beta = mapping.resolve(
            "order_id",
            category="field",
            owner="beta.catalog.purchase-order@1.0.0",
            scope=_scope("label"),
        )
        assert len(alpha) == 1 and alpha[0].wire_name == "order-id"
        assert len(beta) == 1 and beta[0].wire_name == "order_id"


def _structural_document() -> dict[str, object]:
    return cast(dict[str, object], json.loads(STRUCTURAL_IR.read_text(encoding="utf-8")))


def _product_definition(document: dict[str, object]) -> dict[str, object]:
    return next(
        item
        for item in cast(list[dict[str, object]], document["objectTypes"])
        if item["identity"] == "inventory.product"
    )


def _inline(name: str, fields: list[dict[str, object]]) -> dict[str, object]:
    return {
        "name": name,
        "required": True,
        "nullable": False,
        "type": {"kind": "inlineValue", "fields": fields},
    }


def _scalar(name: str) -> dict[str, object]:
    return {
        "name": name,
        "required": True,
        "nullable": False,
        "type": {"kind": "scalar", "name": "str"},
    }


def test_slash_segment_scope_injective_for_valid_structural_ir() -> None:
    document = _structural_document()
    _product_definition(document)["fields"] = [
        _inline("a/b", [_scalar("code")]),
        _inline("a", [_inline("b", [_scalar("code")])]),
    ]
    read_structural_ir(json.dumps(document))
    owner = "inventory.product@1.0.0"
    slash_scope = _scope("a/b")
    nested_scope = _scope("a", "b")
    assert slash_scope != nested_scope

    for target in ("rust", "typescript"):
        mapping = build_name_mapping(target, document)
        codes = mapping.resolve("code", category="field")
        assert {entry.scope for entry in codes} == {slash_scope, nested_scope}
        for scope in (slash_scope, nested_scope):
            scoped = mapping.resolve("code", category="field", owner=owner, scope=scope)
            assert len(scoped) == 1
            assert scoped[0].identity == "inventory.product"
            assert scoped[0].version == "1.0.0"
            assert scoped[0].wire_name == "code"
            assert (
                mapping.native_for(owner, "code", category="field", kind="field", scope=scope)
                == "code"
            )
        baseline = mapping.entries
        for seed in range(6):
            assert build_name_mapping(target, _shuffle(document, seed)).entries == baseline


def test_slash_in_top_level_wire_name_does_not_alias() -> None:
    document = _structural_document()
    _product_definition(document)["fields"] = [
        _scalar("a/b"),
        _inline("a", [_inline("b", [_scalar("a/b")])]),
    ]
    read_structural_ir(json.dumps(document))
    owner = "inventory.product@1.0.0"
    nested_scope = _scope("a", "b")

    for target in ("rust", "typescript"):
        mapping = build_name_mapping(target, document)
        root = mapping.resolve("a_b", category="field", owner=owner, scope="")
        nested = mapping.resolve("a_b", category="field", owner=owner, scope=nested_scope)
        assert len(root) == 1 and root[0].wire_name == "a/b" and root[0].kind == "field"
        assert len(nested) == 1 and nested[0].wire_name == "a/b" and nested[0].kind == "field"
        assert root[0].scope == "" and nested[0].scope == nested_scope
        assert len(mapping.resolve("a_b", category="field")) == 2
        assert build_name_mapping(target, _shuffle(document, 3)).entries == mapping.entries


def test_true_collision_with_slash_scope_still_rejects() -> None:
    nested_document = _structural_document()
    _product_definition(nested_document)["fields"] = [
        _inline("a/b", [_scalar("order-id"), _scalar("order_id")])
    ]
    read_structural_ir(json.dumps(nested_document))
    top_level_document = _structural_document()
    _product_definition(top_level_document)["fields"] = [
        _scalar("a/b"),
        _scalar("a_b"),
    ]
    read_structural_ir(json.dumps(top_level_document))

    for target in ("rust", "typescript"):
        with pytest.raises(NameConflictError) as nested_conflict:
            build_name_mapping(target, nested_document)
        # Privacy criterion: scope and wire-name values in conflicts are tokenized
        # while source count, kind, and scope presence are preserved.
        assert "<redacted>" in str(nested_conflict.value)
        assert "order-id" not in str(nested_conflict.value)
        assert "order_id" not in str(nested_conflict.value)
        assert "a/b" not in str(nested_conflict.value)
        assert "scope '<redacted>'" in str(nested_conflict.value)
        assert len(nested_conflict.value.conflict.sources) == 2
        assert {source.kind for source in nested_conflict.value.conflict.sources} == {"field"}
        assert {source.wire_name for source in nested_conflict.value.conflict.sources} == {
            "<redacted>"
        }
        assert {source.scope for source in nested_conflict.value.conflict.sources} == {"<redacted>"}
        with pytest.raises(NameConflictError) as top_conflict:
            build_name_mapping(target, top_level_document)
        assert len(top_conflict.value.conflict.sources) == 2
        assert {source.wire_name for source in top_conflict.value.conflict.sources} == {
            "<redacted>"
        }
        assert {source.scope for source in top_conflict.value.conflict.sources} == {""}


def test_nested_order_shuffle_invariance_for_both_targets() -> None:
    structural = cast(dict[str, object], json.loads(STRUCTURAL_IR.read_text(encoding="utf-8")))
    nested_collision: dict[str, object] = {
        "irFormat": "codology.ir.minimal/2",
        "objectTypes": [
            _object(
                "sales.order",
                owner="sales.catalog",
                fields=[
                    _inline_field("label", [_scalar_field("order-id"), _scalar_field("order_id")])
                ],
            )
        ],
    }
    for target in ("rust", "typescript"):
        baseline = build_name_mapping(target, structural)
        for seed in range(6):
            assert (
                build_name_mapping(target, _shuffle(structural, seed)).entries == baseline.entries
            )
        with pytest.raises(NameConflictError) as baseline_conflict:
            build_name_mapping(target, nested_collision)
        for seed in range(6):
            with pytest.raises(NameConflictError) as shuffled_conflict:
                build_name_mapping(target, _shuffle(nested_collision, seed))
            assert str(shuffled_conflict.value) == str(baseline_conflict.value)
            assert (
                shuffled_conflict.value.conflict.sources == baseline_conflict.value.conflict.sources
            )
