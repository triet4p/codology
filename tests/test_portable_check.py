"""Portable checker parity against the three S69 codec oracles and CE vectors."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import copy
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from codology.author.cli import main as cli_main
from codology.author.json_schema_gen import SCHEMA_FILE
from codology.author.portable_check import (
    check_portable_payload,
)
from codology.model.structural_ir import StructuralIrError, decode_payload
from tests.test_cross_codec_exchange import _CASES, _ORACLE, _definition
from tests.test_json_schema_gen import _base_vector, _is_valid, _mutate, _schema_package, _validator

ROOT = Path(__file__).resolve().parents[1]
CODEC_IR = ROOT / "tests" / "fixtures" / "structural-ir-v2-codec.json"
EXCHANGE = ROOT / "tests" / "fixtures" / "exchange"
SECRET = "SECRET_EXPECTED_9F3A"
_WRITERS = ("python", "rust", "typescript")

_SCALARS: dict[str, str] = {
    "String": "str",
    "Boolean": "bool",
    "Int64": "int64",
    "Decimal": "decimal",
    "Money": "money",
    "Date": "date",
    "Instant": "instant",
    "Duration": "duration",
}
_SCALAR_CONSTRAINTS: dict[str, frozenset[str]] = {
    "str": frozenset(),
    "bool": frozenset(),
    "int64": frozenset(),
    "decimal": frozenset({"precision", "scale"}),
    "money": frozenset({"currency", "minor_unit_scale"}),
    "date": frozenset(),
    "instant": frozenset(),
    "duration": frozenset(),
}
_DEFINITION_ID = "fixture.cross_codec"
_DEFINITION_VERSION = "1.0.0"
_OWNER = {"identity": "fixture.catalog", "version": "1.0.0"}


class _NotExpressible(Exception):
    """Contract uses a codec construct outside checked structural IR /2."""


def _envelope(fields: dict[str, Any]) -> dict[str, Any]:
    return {
        "wireFormat": "codology.wire.structural/1",
        "identity": _DEFINITION_ID,
        "version": _DEFINITION_VERSION,
        "fields": fields,
    }


def _scalar_field_type(raw: dict[str, Any]) -> dict[str, Any]:
    name = _SCALARS[str(raw["type"])]
    constraints = cast(dict[str, Any], raw.get("constraints") or {})
    assert set(constraints).issubset(_SCALAR_CONSTRAINTS[name])
    descriptor: dict[str, Any] = {"kind": "scalar", "name": name}
    if constraints:
        descriptor["constraints"] = dict(constraints)
    return descriptor


def _expressible_spec(spec: dict[str, Any]) -> bool:
    kind = cast(str, spec["type"])
    if kind in _SCALARS:
        return True
    if kind == "Enum":
        return "open" in spec
    if kind == "Value":
        return all(
            _expressible_spec(item) for item in cast(list[dict[str, Any]], spec["valueFields"])
        )
    return False


def _case_specs(case: dict[str, Any]) -> list[dict[str, Any]]:
    contract = cast(dict[str, Any], case["contract"])
    if "fields" in contract:
        return [cast(dict[str, Any], item) for item in cast(list[Any], contract["fields"])]
    return [contract]


def _expressible(case: dict[str, Any]) -> bool:
    if case.get("readerKind") == "descriptor":
        return False
    return all(_expressible_spec(spec) for spec in _case_specs(case))


def _field_descriptor(spec: dict[str, Any]) -> dict[str, Any]:
    kind = cast(str, spec["type"])
    if kind in _SCALARS:
        field_type = _scalar_field_type(spec)
    elif kind == "Enum":
        if "open" not in spec:
            raise _NotExpressible("enum descriptor without mandatory open policy")
        field_type = {
            "kind": "enum",
            "open": spec["open"],
            "members": list(cast(list[str], spec["members"])),
        }
    elif kind == "Value":
        field_type = {
            "kind": "inlineValue",
            "fields": [
                _field_descriptor(item) for item in cast(list[dict[str, Any]], spec["valueFields"])
            ],
        }
    else:
        raise _NotExpressible(f"structural IR /2 has no {kind} field type")
    return {
        "name": cast(str, spec.get("field") or spec.get("name") or "value"),
        "required": cast(bool, spec.get("required", False)),
        "nullable": cast(bool, spec.get("nullable", False)),
        "type": field_type,
    }


def _ir_for_case(case: dict[str, Any]) -> str:
    """Project an IR-expressible exchange contract into one exact IR /2 document."""
    fields = [_field_descriptor(spec) for spec in _case_specs(case)]
    document: dict[str, Any] = {
        "irFormat": "codology.ir.minimal/2",
        "descriptorFormat": "codology.ir.descriptor/2",
        "modules": [
            {
                "identity": _OWNER["identity"],
                "version": _OWNER["version"],
                "exports": [
                    {
                        "kind": "ObjectType",
                        "identity": _DEFINITION_ID,
                        "version": _DEFINITION_VERSION,
                    }
                ],
            }
        ],
        "objectTypes": [
            {
                "identity": _DEFINITION_ID,
                "version": _DEFINITION_VERSION,
                "kind": "ObjectType",
                "owner": _OWNER,
                "keyType": "ID",
                "implements": [],
                "fields": fields,
                "links": [],
            }
        ],
        "values": [],
        "interfaces": [],
        "compositions": [],
    }
    return json.dumps(document, separators=(",", ":"), ensure_ascii=False)


def _oracle_code_path(case: dict[str, Any]) -> tuple[bool, str, str]:
    expected = cast(dict[str, Any], case["expected"])
    return (
        expected["decision"] == "accept",
        cast(str, expected.get("code", "")),
        cast(str, expected.get("path", "")),
    )


def _assert_oracle_match(ir_text: str, payload: str, case: dict[str, Any]) -> None:
    expected_accept, expected_code, expected_path = _oracle_code_path(case)
    result = check_portable_payload(
        ir_text.encode("utf-8"),
        payload.encode("utf-8"),
        definition=f"{_DEFINITION_ID}@{_DEFINITION_VERSION}",
    )
    assert result.ok is expected_accept
    if expected_accept:
        assert result.exit_code == 0 and result.diagnostic is None
        return
    assert result.exit_code == 1 and result.diagnostic is not None
    assert (result.diagnostic.code, result.diagnostic.path) == (expected_code, expected_path)
    assert result.diagnostic.actual != "" and result.diagnostic.expected != ""
    # Direct oracle parity against the Python S69 codec for the same descriptor.
    with pytest.raises(StructuralIrError) as raised:
        decode_payload(payload, _definition(case))
    assert (raised.value.code, raised.value.path) == (expected_code, expected_path)


def _cli(
    *arguments: str, cwd: Path = ROOT, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "codology.author.cli", *arguments],
        cwd=cwd,
        env=env,
        capture_output=True,
        check=False,
    )


def test_accepts_base_payload_and_preserves_canonical_output() -> None:
    ir = CODEC_IR.read_bytes()
    vector = _base_vector()
    shuffled = dict(reversed(list(vector.items())))
    shuffled["fields"] = dict(reversed(list(vector["fields"].items())))
    shuffled["fields"]["backups"] = list(reversed(shuffled["fields"]["backups"]))
    text = json.dumps(shuffled, separators=(",", ":"))
    result = check_portable_payload(ir, text.encode("utf-8"), definition="domain.product@1.0.0")
    assert result.ok and result.status == "valid" and result.exit_code == 0
    assert result.definition == {"identity": "domain.product", "version": "1.0.0"}
    assert result.diagnostic is None
    assert result.canonical is not None
    canonical = cast(dict[str, Any], json.loads(result.canonical))
    assert list(canonical) == sorted(canonical)
    assert list(canonical["fields"]) == sorted(canonical["fields"])
    assert canonical["fields"]["backups"] == sorted(
        canonical["fields"]["backups"], key=lambda item: json.dumps(item, sort_keys=True)
    )
    assert (
        check_portable_payload(ir, text, definition="domain.product@1.0.0").canonical
        == result.canonical
    )
    assert (
        check_portable_payload(ir, vector, definition="domain.product@1.0.0").canonical
        == result.canonical
    )


def test_parity_with_s69_oracles_on_hand_written_and_cross_payloads() -> None:
    expressible = [c for c in cast(list[dict[str, Any]], _ORACLE["cases"]) if _expressible(c)]
    assert len(expressible) == 21
    checked = 0
    for case in expressible:
        ir_text = _ir_for_case(case)
        if "rawWire" in case:
            _assert_oracle_match(ir_text, cast(str, case["rawWire"]), case)
            checked += 1
        for doc in cast(list[dict[str, str]], _ORACLE["oracleDocuments"]):
            if doc["caseId"] == case["id"]:
                _assert_oracle_match(ir_text, doc["payload"], case)
                checked += 1
    assert checked == 18


def test_parity_with_all_three_s69_writers_on_expressible_documents() -> None:
    cases = {cast(str, c["id"]): c for c in cast(list[dict[str, Any]], _ORACLE["cases"])}
    checked = 0
    for writer in _WRITERS:
        documents = cast(
            list[dict[str, str]],
            json.loads((EXCHANGE / f"{writer}.json").read_text(encoding="utf-8"))["documents"],
        )
        for doc in documents:
            case = cases[doc["caseId"]]
            if not _expressible(case):
                continue
            _assert_oracle_match(_ir_for_case(case), doc["payload"], case)
            checked += 1
    assert checked == 36


def test_descriptor_foreign_constraints_fail_closed_at_ir_stage() -> None:
    reader_cases = [
        c
        for c in cast(list[dict[str, Any]], _ORACLE["cases"])
        if c.get("readerKind") == "descriptor"
    ]
    assert len(reader_cases) == 3
    payload = json.dumps(_envelope({"cost": "12.50"}), separators=(",", ":")).encode("utf-8")
    for case in reader_cases:
        expected = cast(dict[str, Any], case["expected"])
        result = check_portable_payload(
            cast(str, case["descriptorDocument"]).encode("utf-8"), payload
        )
        assert not result.ok and result.exit_code == 2
        assert result.status == "invalid_ir" and result.diagnostic is not None
        assert result.diagnostic.stage == "ir"
        assert result.diagnostic.path == expected["path"]
        assert result.diagnostic.details.get("reader_code") == expected["code"]
    policy_case = _CASES["enum.policy-missing-raw"]
    policy_ir = _ir_for_case(
        {"contract": {"field": "state", "type": "Enum", "open": True, "members": ["draft"]}}
    ).replace('"open":true,', "")
    policy_result = check_portable_payload(
        policy_ir.encode("utf-8"),
        cast(str, policy_case["rawWire"]).encode("utf-8"),
        definition=f"{_DEFINITION_ID}@{_DEFINITION_VERSION}",
    )
    assert policy_result.ok is False and policy_result.exit_code == 2
    assert policy_result.status == "invalid_ir" and policy_result.diagnostic is not None
    assert policy_result.diagnostic.details.get("reader_code") == "invalid_descriptor"


def test_codec_only_contracts_are_rejected_by_ir_reader_without_silent_widening() -> None:
    codec_only = [
        c
        for c in cast(list[dict[str, Any]], _ORACLE["cases"])
        if not _expressible(c) and c.get("readerKind") != "descriptor"
    ]
    assert len(codec_only) == 11
    for case in codec_only:
        with pytest.raises(_NotExpressible):
            _ir_for_case(case)


def test_ce_counterexamples_schema_pass_and_portable_reject_exact_path_and_code() -> None:
    schema, scope, _ = _schema_package()
    validator = _validator(schema)
    assert scope["completePortableValidation"] is False
    ir = CODEC_IR.read_bytes()
    ce_vectors: list[tuple[str, Callable[[dict[str, Any]], None], str, str]] = [
        (
            "CE-1 max+1",
            lambda v: v["fields"].update({"seq": "9223372036854775808"}),
            "/fields/seq",
            "signed 64-bit integer",
        ),
        (
            "CE-1 min-1",
            lambda v: v["fields"].update({"seq": "-9223372036854775809"}),
            "/fields/seq",
            "signed 64-bit integer",
        ),
        (
            "CE-2 feb30",
            lambda v: v["fields"].update({"received_on": "2026-02-30"}),
            "/fields/received_on",
            "valid YYYY-MM-DD",
        ),
        (
            "CE-2 1900 leap",
            lambda v: v["fields"].update({"received_on": "1900-02-29"}),
            "/fields/received_on",
            "valid YYYY-MM-DD",
        ),
        (
            "CE-3 offset",
            lambda v: v["fields"]["stock"].update({"updated_at": "2026-01-01T00:30:00+14:30"}),
            "/fields/stock/updated_at",
            "offset up to ±14:00",
        ),
        (
            "CE-3 leap second",
            lambda v: v["fields"]["stock"].update({"updated_at": "2026-06-30T23:59:60Z"}),
            "/fields/stock/updated_at",
            "valid UTC-normalizable timestamp",
        ),
    ]
    for name, mutate, path, expected in ce_vectors:
        vector = _mutate(mutate)
        assert _is_valid(validator, vector), name
        result = check_portable_payload(
            ir,
            json.dumps(vector, separators=(",", ":")).encode("utf-8"),
            definition="domain.product@1.0.0",
        )
        assert not result.ok and result.status == "payload_invalid" and result.exit_code == 1, name
        assert result.diagnostic is not None
        assert (result.diagnostic.code, result.diagnostic.path) == ("invalid_value", path), name
        assert result.diagnostic.expected == expected, name
        assert result.diagnostic.actual == "str", name
    ce4 = json.dumps(_base_vector(), separators=(",", ":")).replace(
        '"sku":"SKU-1",', '"sku":"SKU-1","sku":"SKU-1",', 1
    )
    assert _is_valid(validator, json.loads(ce4))
    result = check_portable_payload(ir, ce4.encode("utf-8"), definition="domain.product@1.0.0")
    assert not result.ok and result.exit_code == 1 and result.diagnostic is not None
    assert (result.diagnostic.code, result.diagnostic.path) == (
        "duplicate_json_member",
        "/fields/sku",
    )


def test_checker_never_requires_a_generated_schema(tmp_path: Path) -> None:
    ir_path = tmp_path / "ir.json"
    payload_path = tmp_path / "payload.json"
    ir_path.write_bytes(CODEC_IR.read_bytes())
    payload_path.write_text(json.dumps(_base_vector(), separators=(",", ":")), encoding="utf-8")
    assert not (tmp_path / SCHEMA_FILE).exists()
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    valid = _cli(
        "check-payload",
        "--ir",
        str(ir_path),
        "--payload",
        str(payload_path),
        "--definition",
        "domain.product@1.0.0",
        "--json",
        cwd=tmp_path,
        env=env,
    )
    assert valid.returncode == 0
    assert (
        json.loads(valid.stdout)
        == check_portable_payload(
            ir_path.read_bytes(), payload_path.read_bytes(), definition="domain.product@1.0.0"
        ).to_dict()
    )
    assert not (tmp_path / SCHEMA_FILE).exists()
    bad = _mutate(lambda v: v["fields"].update({"seq": "9223372036854775808"}))
    payload_path.write_text(json.dumps(bad, separators=(",", ":")), encoding="utf-8")
    rejected = _cli(
        "check-payload",
        "--ir",
        str(ir_path),
        "--payload",
        str(payload_path),
        "--definition",
        "domain.product@1.0.0",
        "--json",
        cwd=tmp_path,
        env=env,
    )
    assert rejected.returncode == 1
    assert json.loads(rejected.stdout)["diagnostic"]["path"] == "/fields/seq"


def test_definition_identity_version_mismatch_and_selection_fail_closed() -> None:
    ir = CODEC_IR.read_bytes()
    vector = _base_vector()
    text = json.dumps(vector, separators=(",", ":")).encode("utf-8")
    wrong_id = _mutate(lambda v: v.update({"identity": "domain.other"}))
    r1 = check_portable_payload(
        ir, json.dumps(wrong_id).encode(), definition="domain.product@1.0.0"
    )
    assert r1.exit_code == 1 and r1.diagnostic is not None
    assert (r1.diagnostic.code, r1.diagnostic.path, r1.diagnostic.expected) == (
        "wrong_definition",
        "/identity",
        "domain.product",
    )
    wrong_version = _mutate(lambda v: v.update({"version": "1.1.0"}))
    r2 = check_portable_payload(
        ir, json.dumps(wrong_version).encode(), definition="domain.product@1.0.0"
    )
    assert r2.exit_code == 1 and r2.diagnostic is not None
    assert (r2.diagnostic.code, r2.diagnostic.path, r2.diagnostic.expected) == (
        "wrong_definition",
        "/version",
        "1.0.0",
    )
    cases: list[tuple[str | None, str]] = [
        (None, "ambiguous_definition"),
        ("domain.product@9.9.9", "missing_definition"),
        ("malformed-token", "invalid_definition"),
    ]
    for requested, code in cases:
        result = check_portable_payload(ir, text, definition=requested)
        assert result.exit_code == 2 and result.status == "invalid_definition"
        assert result.diagnostic is not None and result.diagnostic.code == code
    named = check_portable_payload(ir, text, definition="domain.stock_line@1.0.0")
    assert named.exit_code == 1 and named.diagnostic is not None
    assert (named.diagnostic.code, named.diagnostic.path) == ("wrong_definition", "/identity")


def test_cli_exit_classes_json_shape_and_privacy(tmp_path: Path) -> None:
    ir_path = tmp_path / "ir.json"
    payload_path = tmp_path / "payload.json"
    ir_path.write_bytes(CODEC_IR.read_bytes())
    payload_path.write_text(json.dumps(_base_vector(), separators=(",", ":")), encoding="utf-8")
    args = [
        "check-payload",
        "--ir",
        str(ir_path),
        "--payload",
        str(payload_path),
        "--definition",
        "domain.product@1.0.0",
        "--json",
    ]
    ok = _cli(*args)
    assert ok.returncode == 0
    assert json.loads(ok.stdout)["status"] == "valid"
    bad = _mutate(lambda v: v["fields"].update({"future": SECRET}))
    payload_path.write_text(json.dumps(bad, separators=(",", ":")), encoding="utf-8")
    rejected = _cli(*args)
    assert rejected.returncode == 1
    body = json.loads(rejected.stdout)
    assert body["diagnostic"]["code"] == "unknown_field"
    assert body["diagnostic"]["path"] == "/fields/future"
    assert SECRET not in rejected.stdout.decode("utf-8")
    assert SECRET not in rejected.stderr.decode("utf-8")
    missing = _cli(
        "check-payload",
        "--ir",
        str(tmp_path / "absent.json"),
        "--payload",
        str(payload_path),
        "--json",
    )
    assert missing.returncode == 2
    assert json.loads(missing.stdout)["code"] == "input_read_failed"
    usage = _cli("check-payload", "--ir", str(ir_path), "--bogus", SECRET, "--json")
    assert usage.returncode == 2
    assert SECRET not in usage.stdout.decode("utf-8") + usage.stderr.decode("utf-8")
    # In-process CLI entry returns the same exit classes.
    assert cli_main(args) == 1


def test_ir_failures_and_host_only_boundary() -> None:
    ir = CODEC_IR.read_bytes()
    vector = json.dumps(_base_vector(), separators=(",", ":")).encode("utf-8")
    legacy = copy.deepcopy(json.loads(ir))
    legacy["irFormat"] = "codology.ir.minimal/1"
    r1 = check_portable_payload(
        json.dumps(legacy).encode(), vector, definition="domain.product@1.0.0"
    )
    assert r1.exit_code == 2 and r1.status == "invalid_ir" and r1.diagnostic is not None
    assert r1.diagnostic.code == "unsupported_ir_version"
    dup = (
        '{"irFormat":"codology.ir.minimal/2","irFormat":"codology.ir.minimal/2",'
        + ir.decode("utf-8")[1:]
    )
    r2 = check_portable_payload(dup.encode("utf-8"), vector, definition="domain.product@1.0.0")
    assert r2.exit_code == 2 and r2.diagnostic is not None
    assert r2.diagnostic.code == "invalid_ir"
    assert r2.diagnostic.details.get("reader_code") == "invalid_json"
    assert r2.diagnostic.path == "/irFormat"
    # A valid wire payload is accepted without any live host state, grant or tenant.
    assert check_portable_payload(ir, vector, definition="domain.product@1.0.0").ok
    # Foreign scalar constraint and unknown scalar name fail closed.
    bad_desc = copy.deepcopy(json.loads(ir))
    bad_desc["objectTypes"][0]["fields"][0]["type"]["constraints"] = {"minInclusive": 3}
    r3 = check_portable_payload(
        json.dumps(bad_desc).encode(), vector, definition="domain.product@1.0.0"
    )
    assert r3.exit_code == 2 and r3.diagnostic is not None
    assert r3.diagnostic.details.get("reader_code") == "invalid_descriptor"
    bad_scalar = copy.deepcopy(json.loads(ir))
    bad_scalar["objectTypes"][0]["fields"][0]["type"] = {"kind": "scalar", "name": "bytes"}
    r4 = check_portable_payload(
        json.dumps(bad_scalar).encode(), vector, definition="domain.product@1.0.0"
    )
    assert r4.exit_code == 2 and r4.status == "invalid_definition"
    assert r4.diagnostic is not None and r4.diagnostic.code == "unsupported_descriptor"
    unknown_scalar = copy.deepcopy(json.loads(ir))
    unknown_scalar["objectTypes"][0]["fields"][0]["type"] = {"kind": "scalar", "name": "bogus"}
    r5 = check_portable_payload(
        json.dumps(unknown_scalar).encode(), vector, definition="domain.product@1.0.0"
    )
    assert r5.exit_code == 2 and r5.status == "invalid_ir"
    assert (
        r5.diagnostic is not None and r5.diagnostic.details.get("reader_code") == "unsupported_fact"
    )


def test_behavior_extension_is_validated_without_executing_handlers() -> None:
    ir = json.loads(CODEC_IR.read_text(encoding="utf-8"))
    vector = json.dumps(_base_vector(), separators=(",", ":")).encode("utf-8")
    ir["extensions"] = {
        "org.codology.behavior/1": {
            "behaviorExports": [],
            "functions": [],
            "actions": [],
            "effects": [],
        }
    }
    assert check_portable_payload(
        json.dumps(ir, separators=(",", ":")).encode("utf-8"),
        vector,
        definition="domain.product@1.0.0",
    ).ok
    ir["extensions"]["org.codology.behavior/1"]["future"] = [SECRET]
    result = check_portable_payload(
        json.dumps(ir, separators=(",", ":")).encode("utf-8"),
        vector,
        definition="domain.product@1.0.0",
    )
    assert result.exit_code == 2 and result.status == "invalid_ir"
    assert result.diagnostic is not None
    assert result.diagnostic.code == "unknown_behavior_field"
    assert result.diagnostic.actual == "str"
    assert SECRET not in result.to_json().decode("utf-8")


def test_ir_and_definition_stage_paths_redact_untrusted_members() -> None:
    ir = json.loads(CODEC_IR.read_text(encoding="utf-8"))
    vector = json.dumps(_base_vector(), separators=(",", ":")).encode("utf-8")
    ir["extensions"] = {
        "org.codology.behavior/" + SECRET: {
            "behaviorExports": [],
            "functions": [],
            "actions": [],
            "effects": [],
        }
    }
    result = check_portable_payload(
        json.dumps(ir, separators=(",", ":")).encode("utf-8"),
        vector,
        definition="domain.product@1.0.0",
    )
    assert result.exit_code == 2 and result.status == "invalid_ir"
    assert result.diagnostic is not None
    assert (result.diagnostic.code, result.diagnostic.path) == (
        "invalid_ir",
        "/extensions/redacted-member",
    )
    assert SECRET not in result.to_json().decode("utf-8")

    clean_ir = json.loads(CODEC_IR.read_text(encoding="utf-8"))
    definition_probe = check_portable_payload(
        json.dumps(clean_ir, separators=(",", ":")).encode("utf-8"),
        vector,
        definition="domain.product@" + SECRET,
    )
    assert definition_probe.exit_code == 2 and definition_probe.status == "invalid_definition"
    assert definition_probe.diagnostic is not None
    assert (definition_probe.diagnostic.code, definition_probe.diagnostic.path) == (
        "missing_definition",
        "/definition",
    )
    assert SECRET not in definition_probe.to_json().decode("utf-8")

    owner_probe = json.loads(json.dumps(clean_ir))
    owner_probe["objectTypes"][0]["owner"]["version"] = SECRET
    result = check_portable_payload(
        json.dumps(owner_probe, separators=(",", ":")).encode("utf-8"),
        vector,
        definition="domain.product@1.0.0",
    )
    assert result.exit_code == 2 and result.status == "invalid_ir"
    assert result.diagnostic is not None and result.diagnostic.path == "/modules/0/exports/0"
    assert SECRET not in result.to_json().decode("utf-8")


def test_nested_domain_ref_and_constraint_errors_are_value_free() -> None:
    ir = CODEC_IR.read_bytes()
    scenarios: list[tuple[Callable[[dict[str, Any]], None], str, str]] = [
        (
            lambda v: v["fields"]["dimensions"].update({"size": "9223372036854775808"}),
            "/fields/dimensions/size",
            "invalid_value",
        ),
        (
            lambda v: v["fields"]["stock"].update({"reserved": "-0.00"}),
            "/fields/stock/reserved",
            "invalid_value",
        ),
        (
            lambda v: v["fields"]["unit_price"].update({"currency": "usd"}),
            "/fields/unit_price",
            "invalid_value",
        ),
        (
            lambda v: v["fields"].update({"status": "cancelled"}),
            "/fields/status",
            "closed_enum_unknown_member",
        ),
        (
            lambda v: v["fields"]["warehouse"].update({"kind": "Supplier"}),
            "/fields/warehouse/kind",
            "wrong_ref_kind",
        ),
        (
            lambda v: v["fields"]["warehouse"].update({"version": "1.1.0"}),
            "/fields/warehouse/version",
            "wrong_ref_version",
        ),
        (
            lambda v: v["fields"]["warehouse"].update({"instance_version": SECRET}),
            "/fields/warehouse/instance_version",
            "unknown_field",
        ),
        (
            lambda v: v["fields"]["backups"].extend([copy.deepcopy(v["fields"]["warehouse"])] * 2),
            "/fields/backups/1",
            "duplicate_collection_item",
        ),
        (lambda v: v["fields"].update({"sku": None}), "/fields/sku", "null_not_allowed"),
        (lambda v: v["fields"].pop("sku"), "/fields/sku", "missing_required"),
    ]
    for mutate, path, code in scenarios:
        vector = _mutate(mutate)
        result = check_portable_payload(
            ir,
            json.dumps(vector, separators=(",", ":")).encode("utf-8"),
            definition="domain.product@1.0.0",
        )
        assert not result.ok and result.diagnostic is not None, path
        assert (result.diagnostic.code, result.diagnostic.path) == (code, path)
        assert SECRET not in result.to_json().decode("utf-8")
