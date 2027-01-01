"""Independent-processor checks for generated Draft 2020-12 JSON Schema payloads."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import copy
import hashlib
import importlib.metadata
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import jsonschema
import pytest

from codology import GenerateError, generate_package
from codology.author.json_schema_gen import SCHEMA_FILE, SCOPE_FILE
from codology.author.json_schema_scope import JSON_SCHEMA_DIALECT, JSON_SCHEMA_PROFILE
from codology.model.structural_ir import (
    ScalarFieldType,
    ScalarKeyShape,
    StructuralIrDocument,
    StructuralIrError,
    ValueReferenceType,
    decode_payload,
    read_structural_ir,
    validate_scalar_payload,
)
from tests.test_compiler_cli import _generate, _snapshot

ROOT = Path(__file__).resolve().parents[1]
CODEC_IR = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"
SECRET = "SECRET_EXPECTED_9F3A"
PRODUCT_REF = "domain.product@1.0.0"


def _schema_package(
    definition: str | None = PRODUCT_REF, options: dict[str, object] | None = None
) -> tuple[dict[str, Any], dict[str, Any], bytes]:
    effective: dict[str, Any] = {"definition": definition}
    if options is not None:
        effective.update(options)
    package = generate_package(CODEC_IR.read_bytes(), target="json-schema", options=effective)
    schema = cast(dict[str, Any], json.loads(package.files[SCHEMA_FILE]))
    scope = cast(dict[str, Any], json.loads(package.files[SCOPE_FILE]))
    return schema, scope, package.to_json()


def _validator(schema: dict[str, Any]) -> jsonschema.Draft202012Validator:
    assert jsonschema.Draft202012Validator.check_schema(schema) is None
    return jsonschema.Draft202012Validator(schema)


def _is_valid(validator: jsonschema.Draft202012Validator, instance: object) -> bool:
    # The jsonschema stub overload exposes an Unknown-typed is_valid member.
    return cast(Callable[[object], bool], getattr(validator, "is_valid"))(instance)  # noqa: B009


def _base_vector() -> dict[str, Any]:
    return {
        "wireFormat": "codology.wire.structural/1",
        "identity": "domain.product",
        "version": "1.0.0",
        "fields": {
            "sku": "SKU-1",
            "seq": "1",
            "active_flag": True,
            "unit_price": {"minor_units": "1250", "currency": "USD", "minor_unit_scale": "2"},
            "on_hand": "12.50",
            "status": "active",
            "channel": "web",
            "note": None,
            "backorder_reason": None,
            "type": "box",
            "order-id": "o-1",
            "stock": {
                "reserved": "1.00",
                "backorder": "0.00",
                "updated_at": "2026-01-01T00:00:00Z",
            },
            "dimensions": {"size": "10", "label": {"type": "crate"}},
            "received_on": "2026-01-01",
            "lead_time": {"value": "1000000", "unit": "microsecond"},
            "warehouse": {
                "kind": "ObjectType",
                "identity": "domain.warehouse",
                "version": "1.0.0",
                "key": "WH-01",
            },
            "supplier": {
                "kind": "ObjectType",
                "identity": "domain.supplier",
                "version": "1.0.0",
                "key": "SU-01",
            },
            "backups": [],
        },
    }


def _mutate(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    vector = _base_vector()
    change(vector)
    return vector


def test_dialect_id_and_scope_manifest_publish_exact_subset() -> None:
    schema, scope, _ = _schema_package()
    validator = _validator(schema)

    assert schema["$schema"] == JSON_SCHEMA_DIALECT
    assert schema["$id"] == (
        "urn:codology:json-schema:payload:1:domain.product:1.0.0"
        ":ir=codology.ir.minimal%2F2:descriptor=codology.ir.descriptor%2F2"
        ":schema=codology.json-schema.payload/1"
    )
    assert all(isinstance(ref, str) and ref.startswith("#/$defs/") for ref in _refs(schema))
    assert "format" not in json.dumps(schema)
    assert "format" not in scope["assertedKeywords"]
    assert scope["schemaProfile"] == JSON_SCHEMA_PROFILE
    assert scope["dialect"] == JSON_SCHEMA_DIALECT
    assert scope["completePortableValidation"] is False
    assert scope["definition"] == {"identity": "domain.product", "version": "1.0.0"}
    assert scope["schemaId"] == schema["$id"]
    assert scope["counterexamples"] == ["CE-1", "CE-2", "CE-3", "CE-4"]
    assert len(scope["constraints"]) == 56
    assert {row["id"] for row in scope["constraints"]} == {
        f"C{number:02d}" for number in range(1, 57)
    }
    statuses = {row["id"]: row["status"] for row in scope["constraints"]}
    assert statuses["C22"] == "schema_full"
    assert statuses["C23"] == "schema_full"
    assert statuses["C43"] == "schema_full"
    assert statuses["C46"] == "schema_partial"
    assert statuses["C53"] == "schema_full"
    assert statuses["C50"] == "schema_full"
    assert statuses["C31"] == "outside_schema"
    assert statuses["C39"] == "outside_schema"
    assert statuses["C41"] == "outside_schema"
    assert statuses["C54"] == "outside_schema"
    assert statuses["C18"] == "host_only"
    assert statuses["C51"] == "outside_schema"
    assert statuses["C52"] == "not_applicable"
    asserted = set(scope["assertedConstraintIds"])
    assert {"C19", "C22", "C23", "C30", "C43", "C53"}.issubset(asserted)
    assert not ({"C31", "C39", "C41", "C54", "C18"} & asserted)
    assert _is_valid(validator, _base_vector())


def _refs(value: object) -> list[str]:
    if isinstance(value, dict):
        items = cast(dict[str, object], value)
        ref = items.get("$ref")
        return [
            *([ref] if isinstance(ref, str) else []),
            *(found for child in items.values() for found in _refs(child)),
        ]
    if isinstance(value, list):
        return [found for child in cast(list[object], value) for found in _refs(child)]
    return []


def test_independent_processor_validates_layered_vectors_on_generated_output() -> None:
    schema, _, _ = _schema_package()
    validator = _validator(schema)
    assert importlib.metadata.version("jsonschema") >= "4.23"

    assert _is_valid(validator, _base_vector())
    assert _is_valid(validator, _mutate(lambda v: v["fields"].update({"note": "hello"})))
    assert _is_valid(validator, _mutate(lambda v: v["fields"].pop("note")))
    assert _is_valid(
        validator,
        _mutate(lambda v: v["fields"].update({"active_flag": False, "seq": "0", "sku": ""})),
    )
    assert _is_valid(validator, _mutate(lambda v: v["fields"].update({"channel": "reviewed"})))
    assert _is_valid(
        validator,
        _mutate(
            lambda v: v["fields"]["backups"].append(
                {
                    "kind": "ObjectType",
                    "identity": "domain.warehouse",
                    "version": "1.0.0",
                    "key": "WH-02",
                }
            )
        ),
    )

    rejections: list[tuple[str, Callable[[dict[str, Any]], None]]] = [
        ("C19 wrong wireFormat", lambda v: v.update({"wireFormat": "codology.wire.seed/1"})),
        ("C20 wrong version", lambda v: v.update({"version": "1.1.0"})),
        ("C21 unknown envelope member", lambda v: v.update({"future": True})),
        ("C22 required missing", lambda v: v["fields"].pop("sku")),
        ("C23 non-nullable null", lambda v: v["fields"].update({"sku": None})),
        ("C23 nullable inner null", lambda v: v["fields"]["dimensions"].update({"size": None})),
        ("C24 falsy coercion", lambda v: v["fields"].update({"active_flag": 0})),
        ("C26 bool string", lambda v: v["fields"].update({"active_flag": "false"})),
        ("C27 str number", lambda v: v["fields"].update({"sku": 1})),
        ("C30 int64 negative zero", lambda v: v["fields"].update({"seq": "-0"})),
        ("C30 int64 JSON number", lambda v: v["fields"].update({"seq": 9007199254740993})),
        ("C32 decimal exponent", lambda v: v["fields"].update({"on_hand": "1e5"})),
        ("C33 decimal negative zero", lambda v: v["fields"].update({"on_hand": "-0.00"})),
        ("C34 declared scale", lambda v: v["fields"].update({"on_hand": "12.5"})),
        ("C35 money extra member", lambda v: v["fields"]["unit_price"].update({"locale": "en"})),
        (
            "C36 money lowercase currency",
            lambda v: v["fields"]["unit_price"].update({"currency": "usd"}),
        ),
        (
            "C37 money const scale",
            lambda v: v["fields"]["unit_price"].update({"minor_unit_scale": "3"}),
        ),
        ("C38 date grammar", lambda v: v["fields"].update({"received_on": "2026/01/01"})),
        (
            "C40 instant grammar",
            lambda v: v["fields"]["stock"].update({"updated_at": "2026-01-01T00:00:00"}),
        ),
        ("C42 duration unit", lambda v: v["fields"]["lead_time"].update({"unit": "millisecond"})),
        ("C43 closed enum unknown", lambda v: v["fields"].update({"status": "cancelled"})),
        ("C43 closed enum non-string", lambda v: v["fields"].update({"status": 1})),
        ("C44 open enum non-string", lambda v: v["fields"].update({"channel": 7})),
        ("C46 nested unknown field", lambda v: v["fields"]["dimensions"].update({"future": 1})),
        (
            "C49 one cardinality array",
            lambda v: v["fields"].update({"warehouse": [v["fields"]["warehouse"]]}),
        ),
        (
            "C49 many cardinality single",
            lambda v: v["fields"].update({"backups": v["fields"]["warehouse"]}),
        ),
        (
            "C48 ref wrong identity",
            lambda v: v["fields"]["warehouse"].update({"identity": "domain.supplier"}),
        ),
        ("C48 ref wrong key type", lambda v: v["fields"]["warehouse"].update({"key": 1})),
        ("C53 unknown field", lambda v: v["fields"].update({"future": True})),
        (
            "C50 duplicate many ref",
            lambda v: v["fields"].update({"backups": [v["fields"]["warehouse"]] * 2}),
        ),
    ]
    for label, mutation in rejections:
        assert not _is_valid(validator, _mutate(mutation)), label


@pytest.mark.parametrize(
    ("case", "path", "value"),
    [
        ("CE-1 int64 overflow", ("fields", "seq"), "9223372036854775808"),
        ("CE-1 int64 underflow", ("fields", "seq"), "-9223372036854775809"),
        ("CE-2 impossible day", ("fields", "received_on"), "2026-02-30"),
        (
            "CE-3 invalid offset",
            ("fields", "stock", "updated_at"),
            "2026-01-01T00:30:00+14:30",
        ),
    ],
)
def test_counterexamples_schema_accepts_what_portable_rejects(
    case: str, path: tuple[str, ...], value: str
) -> None:
    schema, scope, _ = _schema_package()
    validator = _validator(schema)
    vector = _base_vector()
    cursor: dict[str, Any] = vector
    for part in path[:-1]:
        cursor = cast(dict[str, Any], cursor[part])
    cursor[path[-1]] = value
    assert _is_valid(validator, vector), case
    pointer = "/" + "/".join(path)
    unproven = {item["id"] for item in scope["unprovenConstraintIds"]}
    assert {"C31", "C39", "C41"}.issubset(unproven)

    document = read_structural_ir(CODEC_IR.read_text(encoding="utf-8"))
    definition = document.object_type("domain.product", "1.0.0")
    assert definition is not None
    with pytest.raises(StructuralIrError) as raised:
        validate_scalar_payload(
            _scalar_type_for(document, path),
            value,
            path=pointer,
        )
    assert raised.value.code == "payload_invalid"
    assert raised.value.path == pointer

    shapes = {
        item.key: ScalarKeyShape("str")
        for item in document.object_types
        if item.key_type is not None
    }
    with pytest.raises(StructuralIrError) as codec_error:
        decode_payload(vector, definition, document, key_shapes=shapes)
    assert codec_error.value.path == pointer
    assert {"invalid_value", "payload_invalid"}.intersection({codec_error.value.code})


def _scalar_type_for(document: StructuralIrDocument, path: tuple[str, ...]) -> ScalarFieldType:
    definition = document.object_type("domain.product", "1.0.0")
    assert definition is not None
    if path == ("fields", "seq"):
        field = next(item for item in definition.fields if item.name == "seq")
    elif path == ("fields", "received_on"):
        field = next(item for item in definition.fields if item.name == "received_on")
    else:
        stock = next(item for item in definition.fields if item.name == "stock")
        assert isinstance(stock.type, ValueReferenceType)
        target = document.value(stock.type.target.identity, stock.type.target.version)
        assert target is not None
        field = next(item for item in target.fields if item.name == "updated_at")
    assert isinstance(field.type, ScalarFieldType)
    return field.type


def test_scope_marks_c51_unproven_for_many_link_definitions() -> None:
    _, scope, _ = _schema_package(PRODUCT_REF)
    rows = {row["id"]: row for row in scope["constraints"]}
    assert rows["C50"]["status"] == "schema_full"
    assert rows["C51"]["status"] == "outside_schema"
    assert rows["C51"]["layer"] == "S3 portable_non_schema"
    assert rows["C51"]["applicable"] is True
    assert "C51" in {item["id"] for item in scope["unprovenConstraintIds"]}
    assert "C51" not in scope["assertedConstraintIds"]
    assert rows["C52"]["status"] == "not_applicable"

    _, tree_scope, _ = _schema_package("domain.tree_node@1.0.0")
    tree_rows = {row["id"]: row for row in tree_scope["constraints"]}
    assert tree_rows["C51"]["status"] == "not_applicable"
    assert tree_rows["C52"]["status"] == "not_applicable"


def test_ce4_duplicate_member_passes_parsed_schema_and_fails_raw_scanner() -> None:
    schema, scope, _ = _schema_package()
    validator = _validator(schema)
    raw = json.dumps(_base_vector(), separators=(",", ":"))
    duplicated = raw.replace('"sku":"SKU-1"', '"sku":"SKU-1","sku":"SKU-2"', 1)
    assert duplicated != raw
    assert _is_valid(validator, json.loads(duplicated))
    assert "C54" in {item["id"] for item in scope["unprovenConstraintIds"]}

    document = read_structural_ir(CODEC_IR.read_text(encoding="utf-8"))
    definition = document.lookup("domain.product", "1.0.0")
    assert definition is not None
    shapes = {
        item.key: ScalarKeyShape("str")
        for item in document.object_types
        if item.key_type is not None
    }
    with pytest.raises(StructuralIrError) as raised:
        decode_payload(duplicated, definition, document, key_shapes=shapes)
    assert raised.value.code == "duplicate_json_member"
    assert raised.value.path == "/fields/sku"


def test_recursive_named_value_schema_validates_nested_records() -> None:
    schema, _, _ = _schema_package("domain.tree_node@1.0.0")
    validator = _validator(schema)
    valid = {
        "wireFormat": "codology.wire.structural/1",
        "identity": "domain.tree_node",
        "version": "1.0.0",
        "fields": {"label": "root", "next": {"label": "leaf"}},
    }
    assert _is_valid(validator, valid)
    invalid = copy.deepcopy(valid)
    nested = cast(dict[str, Any], cast(dict[str, Any], invalid["fields"])["next"])
    nested["next"] = {"label": 7}
    assert not _is_valid(validator, invalid)


def test_generation_is_byte_identical_across_input_forms_and_processes() -> None:
    _, _, expected = _schema_package()
    direct = generate_package(
        CODEC_IR.read_bytes(), target="json-schema", options={"definition": PRODUCT_REF}
    )
    document = json.loads(CODEC_IR.read_text(encoding="utf-8"))
    reversed_document = dict(reversed(list(document.items())))
    assert (
        generate_package(
            reversed_document, target="json-schema", options={"definition": PRODUCT_REF}
        ).to_json()
        == expected
    )
    assert (
        generate_package(
            CODEC_IR.read_text(encoding="utf-8"),
            target="json-schema",
            options={"definition": PRODUCT_REF},
        ).to_json()
        == expected
    )
    with_source = generate_package(
        CODEC_IR.read_bytes(),
        target="json-schema",
        options={"definition": PRODUCT_REF, "include_source_ir": True},
    )
    assert with_source.files[SCHEMA_FILE] == direct.files[SCHEMA_FILE]
    assert "source-ir.json" in with_source.files

    probe = (
        "import hashlib, sys\n"
        "from pathlib import Path\n"
        "from codology import generate_package\n"
        "p = generate_package(Path(sys.argv[1]).read_bytes(), target='json-schema', "
        "options={'definition': sys.argv[2]})\n"
        "print(hashlib.sha256(p.to_json()).hexdigest(), p.digest)\n"
    )
    outputs = [
        subprocess.run(
            [sys.executable, "-c", probe, str(CODEC_IR), PRODUCT_REF],
            cwd=ROOT,
            capture_output=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        ).stdout.strip()
        for seed in ("1", "77")
    ]
    assert outputs[0] == outputs[1]
    assert outputs[0].decode().split()[0] == hashlib.sha256(expected).hexdigest()


def test_wrong_ir_and_non_preserving_mappings_fail_without_partial_schema() -> None:
    valid = json.loads(CODEC_IR.read_text(encoding="utf-8"))
    bad_version = copy.deepcopy(valid)
    bad_version["irFormat"] = "codology.ir.minimal/1"
    missing_nullable = copy.deepcopy(valid)
    del missing_nullable["objectTypes"][0]["fields"][0]["nullable"]
    legacy_bytes: dict[str, Any] = {
        "irFormat": "codology.ir.minimal/2",
        "descriptorFormat": "codology.ir.descriptor/1",
        "modules": [
            {
                "identity": "domain.legacy",
                "version": "1.0.0",
                "exports": [{"kind": "ObjectType", "identity": "domain.blob", "version": "1.0.0"}],
            }
        ],
        "objectTypes": [
            {
                "identity": "domain.blob",
                "version": "1.0.0",
                "kind": "ObjectType",
                "owner": {"identity": "domain.legacy", "version": "1.0.0"},
                "keyType": "ID",
                "implements": [],
                "fields": [
                    {
                        "name": "payload",
                        "required": True,
                        "nullable": False,
                        "type": {"kind": "scalar", "name": "bytes"},
                    }
                ],
                "links": [],
            }
        ],
        "values": [],
        "interfaces": [],
        "compositions": [],
    }
    no_key_type = copy.deepcopy(valid)
    del no_key_type["objectTypes"][1]["keyType"]

    cases = [
        (json.dumps(bad_version), None, "unsupported_ir_version", "ir"),
        (json.dumps(missing_nullable), PRODUCT_REF, "invalid_ir", "ir"),
        (json.dumps(valid), None, "generation_failed", "generation"),
        (json.dumps(valid), f"domain.product@{SECRET}", "generation_failed", "generation"),
        (json.dumps(legacy_bytes), "domain.blob@1.0.0", "generation_failed", "generation"),
        (json.dumps(no_key_type), PRODUCT_REF, "generation_failed", "generation"),
    ]
    for source, definition, code, stage in cases:
        options: dict[str, object] = {}
        if definition is not None:
            options["definition"] = definition
        with pytest.raises(GenerateError) as raised:
            generate_package(source, target="json-schema", options=options)
        diagnostic = raised.value.diagnostic
        encoded = diagnostic.to_json()
        assert diagnostic.code == code
        assert diagnostic.stage == stage
        assert SECRET not in encoded.decode("utf-8")
        assert "schema.json" not in encoded.decode("utf-8")
        if code == "generation_failed":
            assert diagnostic.details["backend"] == "json-schema"
            assert diagnostic.details["backend_code"] in {
                "ambiguous_definition",
                "missing_definition",
                "unsupported_scalar",
                "unsupported_key_shape",
            }


def test_invalid_definition_option_is_value_free() -> None:
    with pytest.raises(GenerateError) as raised:
        generate_package(
            CODEC_IR.read_bytes(),
            target="json-schema",
            options={"definition": f"no-at-sign-{SECRET}"},
        )
    diagnostic = raised.value.diagnostic
    assert diagnostic.code == "invalid_option"
    assert diagnostic.path == "options.definition"
    assert SECRET not in diagnostic.to_json().decode("utf-8")


def test_cli_generate_json_schema_matches_api_and_preserves_exit_classes(tmp_path: Path) -> None:
    output = tmp_path / "schema"
    expected = generate_package(
        CODEC_IR.read_bytes(), target="json-schema", options={"definition": PRODUCT_REF}
    )
    result = _generate(
        CODEC_IR,
        "json-schema",
        output,
        "--option",
        f"definition={PRODUCT_REF}",
        "--manifest",
        ".codology-package.json",
    )
    assert result.returncode == 0
    assert result.stdout == expected.to_json() + b"\n"
    assert {
        name: content
        for name, content in _snapshot(output).items()
        if name != ".codology-package.json"
    } == dict(expected.files)

    verified = subprocess.run(
        [
            sys.executable,
            "-m",
            "codology.author.cli",
            "verify",
            "--ir",
            str(CODEC_IR),
            "--target",
            "json-schema",
            "--out",
            str(output),
            "--option",
            f"definition={PRODUCT_REF}",
            "--json",
        ],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    assert verified.returncode == 0
    assert json.loads(verified.stdout)["status"] == "fresh"

    bad_target = _generate(CODEC_IR, "jsonschema", tmp_path / "bad-target")
    assert bad_target.returncode == 1
    assert json.loads(bad_target.stdout)["code"] == "unsupported_target"

    missing = _generate(
        CODEC_IR,
        "json-schema",
        tmp_path / "bad-definition",
        "--option",
        "definition=domain.product@9.9.9",
    )
    assert missing.returncode == 2
    assert json.loads(missing.stdout)["details"]["backend_code"] == "missing_definition"
    assert not (tmp_path / "bad-definition").exists()
