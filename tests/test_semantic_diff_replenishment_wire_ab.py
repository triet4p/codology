"""Directional wire-compatibility measurements against the frozen baseline."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

import pytest
from test_semantic_diff_replenishment_full_a import (
    _FrozenA,
    _obj,
    _read_object,
    _run,
)
from test_semantic_diff_replenishment_full_a import (
    frozen_a as frozen_a_baseline,
)

__all__ = ["frozen_a_baseline"]

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "conformance" / "evolution" / "fixtures" / "pinned"
A_WIRE_IR = PIN / "a" / "wire.ir.json"
B_WIRE_IR = PIN / "b" / "wire.ir.json"
B_VERSIONED_WIRE_IR = PIN / "b" / "wire.versioned.ir.json"
PRODUCT = "replenishment.product"
A_VERSION = "1.0.0"
B_VERSIONED = "1.1.0"

A_PAYLOADS = {
    "A-oracle": PIN / "a-full" / "payloads" / "valid-oracle.json",
    "A-valid": PIN / "a" / "payload-valid.json",
    "A-bounds": PIN / "a-full" / "payloads" / "valid-product-bounds.json",
}
B_PAYLOADS = {
    "B-absent": PIN / "b" / "payload-absent.json",
    "B-zero": PIN / "b" / "payload-zero.json",
    "B-positive": PIN / "b" / "payload-positive.json",
    "B-null": PIN / "b" / "payload-null.json",
}

type _Object = dict[str, object]

_DESCRIPTION_TO_ERROR = {
    "unknown field or link": "UnknownField",
    "null is not allowed": "NullNotAllowed",
    "required value is absent": "MissingRequired",
    "unknown definition or invalid definition fact": "UnknownDefinition",
    "unsupported wire format": "UnsupportedWireFormat",
    "value has the wrong type": "WrongValueType",
    "wire integer is not a canonical signed 64-bit value": "BadInt64",
    "reference does not match the exact link target": "RefMismatch",
    "reference key is invalid": "BadRefKey",
}

_FIELD_ERRORS = {
    "UnknownField",
    "NullNotAllowed",
    "MissingRequired",
    "WrongValueType",
    "BadInt64",
    "BadInt64Value",
    "BadRefKey",
    "RefMismatch",
    "GeneratedSchemaMismatch",
    "UnsupportedLogicalType",
}
_VERSION_FORMAT_ERRORS = {
    "UnknownDefinition",
    "UnsupportedWireFormat",
    "INVALID_IR",
}

_WIRE_PATH = re.compile(r'wire seed path "([^"]+)": (.+)')
_GENERATED_MISMATCH = re.compile(r"GeneratedSchemaMismatch at ([^:]+):")
_ERROR_CODE = re.compile(r"error\[([A-Z_]+)\]:")


@dataclass(frozen=True, slots=True)
class _Observation:
    direction: str
    reader: str
    case: str
    payload: str
    outcome: str
    reason_class: str
    error: str
    path: str
    detail: str
    fields: dict[str, str] | None = None
    round_trip_fields: dict[str, str] | None = None


def _payload_label(path: Path) -> str:
    if path.is_relative_to(ROOT):
        return str(path.relative_to(ROOT)).replace("\\", "/")
    return path.name


def _text_fields(fields: object) -> dict[str, str]:
    assert isinstance(fields, dict)
    return {
        str(name): json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for name, value in cast(_Object, fields).items()
    }


def _classify(outcome: str, error: str) -> str:
    if outcome == "accepted":
        return "accepted"
    if error in _FIELD_ERRORS:
        return "field_error"
    if error in _VERSION_FORMAT_ERRORS:
        return "version_format_mismatch"
    return "other"


def _native_error(result: object) -> tuple[str, str, str]:
    stderr = cast(str, result.stderr).strip()
    detail = stderr.splitlines()[-1] if stderr else ""
    match = _WIRE_PATH.search(detail)
    if match is not None:
        path, description = match.group(1), match.group(2)
        if description.startswith("unknown object type"):
            return "UnknownDefinition", path, detail
        return _DESCRIPTION_TO_ERROR.get(description, description), path, detail
    match = _GENERATED_MISMATCH.search(detail)
    if match is not None:
        return "GeneratedSchemaMismatch", match.group(1), detail
    if "IR does not define" in detail:
        return "INVALID_IR", "IR.metadata", detail
    match = _ERROR_CODE.search(detail)
    if match is not None:
        return match.group(1), "", detail
    return "UNPARSED", "", detail


def _observation(
    direction: str,
    reader: str,
    case: str,
    payload: str,
    *,
    error: str = "",
    path: str = "",
    detail: str = "",
    fields: dict[str, str] | None = None,
    round_trip_fields: dict[str, str] | None = None,
) -> _Observation:
    outcome = "rejected" if error else "accepted"
    return _Observation(
        direction,
        reader,
        case,
        payload,
        outcome,
        _classify(outcome, error),
        error,
        path,
        detail,
        fields,
        round_trip_fields,
    )


def _measure_python(
    direction: str,
    reader: str,
    case: str,
    payload: Path,
    ir: _Object,
    wire_seed: object,
    *,
    round_trip: bool = True,
) -> _Observation:
    payload_doc = _read_object(payload)
    fields = _text_fields(_obj(payload_doc["fields"]))
    try:
        instance = wire_seed.decode_payload(ir, payload_doc)  # type: ignore[attr-defined]
    except wire_seed.WireSeedError as exc:  # type: ignore[attr-defined]
        return _observation(
            direction,
            reader,
            case,
            _payload_label(payload),
            error=type(exc).__name__,
            path=exc.path,
            detail=str(exc),
        )
    written = None
    if round_trip:
        encoded = wire_seed.encode_payload(  # type: ignore[attr-defined]
            ir,
            instance.identity,
            instance.version,
            instance.values,
        )
        written = _text_fields(_obj(encoded["fields"]))
    return _observation(
        direction,
        reader,
        case,
        _payload_label(payload),
        fields=fields,
        round_trip_fields=written,
    )


def _measure_native(
    direction: str,
    reader: str,
    case: str,
    payload: Path,
    ir_path: Path,
    command_prefix: list[str],
    cwd: Path,
    out: Path | None,
    *,
    env: dict[str, str] | None = None,
) -> _Observation:
    command = [*command_prefix, "--ir", str(ir_path), "--payload", str(payload)]
    if out is not None:
        command.extend(["--out", str(out)])
    result = _run(command, cwd, env=env)
    relative = _payload_label(payload)
    if result.returncode != 0:
        error, path, detail = _native_error(result)
        return _observation(
            direction, reader, case, relative, error=error, path=path, detail=detail
        )
    fields = _text_fields(_obj(_read_object(payload)["fields"]))
    written = _text_fields(_obj(_read_object(out)["fields"])) if out is not None else None
    return _observation(direction, reader, case, relative, fields=fields, round_trip_fields=written)


def _derived_control(source: Path, destination: Path, *, changes: dict[str, str]) -> Path:
    payload = _read_object(source)
    payload.update(changes)
    destination.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
    )
    return destination


@pytest.fixture(scope="module")
def measurements(
    frozen_a_baseline: _FrozenA,  # noqa: F811 - imported session fixture
    tmp_path_factory: pytest.TempPathFactory,
) -> list[_Observation]:
    scratch = tmp_path_factory.mktemp("wire-ab")
    frozen_a = frozen_a_baseline
    a_ir = _read_object(A_WIRE_IR)
    b_ir = _read_object(B_WIRE_IR)
    rows: list[_Observation] = []

    # Reader B: the immutable wire_seed codec driven by the pinned B wire IR.
    for case, path in [*A_PAYLOADS.items(), *B_PAYLOADS.items()]:
        rows.append(
            _measure_python(
                "B<-A/B",
                "python-wire-seed[b/wire.ir.json]",
                case,
                path,
                b_ir,
                frozen_a.wire_seed,
            )
        )

    # Original reader A bound to the pinned A wire IR, on B payloads plus
    # version-only and format-only mismatch controls.
    version_only = _derived_control(
        B_PAYLOADS["B-absent"],
        scratch / "b-version-only.json",
        changes={"version": B_VERSIONED},
    )
    format_only = _derived_control(
        B_PAYLOADS["B-absent"],
        scratch / "b-format-only.json",
        changes={"wireFormat": "codology.wire.seed/2"},
    )
    a_cases = {**B_PAYLOADS, "version-only": version_only, "format-only": format_only}
    for case, path in a_cases.items():
        rows.append(
            _measure_python(
                "A<-B",
                "python-frozen-a[a/wire.ir.json]",
                case,
                path,
                a_ir,
                frozen_a.wire_seed,
            )
        )
        rows.append(
            _measure_native(
                "A<-B",
                "rust-frozen-a[a/wire.ir.json]",
                case,
                path,
                A_WIRE_IR,
                [str(frozen_a.rust_consumer)],
                frozen_a.root,
                scratch / f"rust-a-out-{case}.json",
                env=frozen_a.cargo_env,
            )
        )
        rows.append(
            _measure_native(
                "A<-B",
                "typescript-frozen-a[a/wire.ir.json]",
                case,
                path,
                A_WIRE_IR,
                ["node", str(frozen_a.ts_main_js)],
                frozen_a.ts_root,
                scratch / f"ts-a-out-{case}.json",
            )
        )

    # Version-only IR control: A's generated TypeScript schema guard rejects
    # the @1.1.0 IR before any payload decode.
    rows.append(
        _measure_native(
            "A<-B",
            "typescript-frozen-a[a/wire.ir.json]",
            "versioned-ir-control",
            PIN / "b" / "malformed.payload.json",
            B_VERSIONED_WIRE_IR,
            ["node", str(frozen_a.ts_main_js)],
            frozen_a.ts_root,
            None,
        )
    )

    # Dynamic-IR mode: the unchanged Rust A reader is IR-driven, so it
    # tolerates B's field set when handed B's IR; check its write-back.
    for case, path in B_PAYLOADS.items():
        rows.append(
            _measure_native(
                "A(dynamic)<-B",
                "rust-frozen-a[b/wire.ir.json]",
                case,
                path,
                B_WIRE_IR,
                [str(frozen_a.rust_consumer)],
                frozen_a.root,
                scratch / f"rust-dynamic-out-{case}.json",
                env=frozen_a.cargo_env,
            )
        )
        rows.append(
            _measure_native(
                "A(generated)<-B",
                "typescript-frozen-a[b/wire.ir.json]",
                case,
                path,
                B_WIRE_IR,
                ["node", str(frozen_a.ts_main_js)],
                frozen_a.ts_root,
                scratch / f"ts-generated-out-{case}.json",
            )
        )

    report = os.environ.get("WIRE_AB_REPORT")
    if report:
        Path(report).write_text(
            json.dumps([asdict(row) for row in rows], ensure_ascii=False, sort_keys=True, indent=2)
            + "\n",
            encoding="utf-8",
        )
    return rows


def _row(rows: list[_Observation], reader: str, case: str) -> _Observation:
    return next(row for row in rows if row.reader == reader and row.case == case)


def test_reader_b_keeps_absent_distinct_from_zero_positive_and_rejects_null(
    measurements: list[_Observation],
) -> None:
    reader = "python-wire-seed[b/wire.ir.json]"
    for case in ("A-oracle", "A-valid", "A-bounds", "B-absent"):
        row = _row(measurements, reader, case)
        assert row.outcome == "accepted" and row.reason_class == "accepted"
        assert "safety_stock" not in (row.fields or {})
        assert row.round_trip_fields == row.fields

    zero = _row(measurements, reader, "B-zero")
    positive = _row(measurements, reader, "B-positive")
    assert zero.fields is not None and zero.fields["safety_stock"] == '"0"'
    assert positive.fields is not None and positive.fields["safety_stock"] == '"7"'
    assert zero.round_trip_fields == zero.fields
    assert positive.round_trip_fields == positive.fields

    null = _row(measurements, reader, "B-null")
    assert null.outcome == "rejected" and null.reason_class == "field_error"
    assert null.error == "NullNotAllowed" and null.path == "fields.safety_stock"


def test_reader_b_business_values_match_frozen_oracle(
    frozen_a_baseline: _FrozenA,  # noqa: F811 - imported session fixture
) -> None:
    b_ir = _read_object(B_WIRE_IR)
    frozen_a = frozen_a_baseline
    decoded = frozen_a.wire_seed.decode_payload(
        b_ir, _read_object(PIN / "a-full" / "payloads" / "valid-oracle.json")
    )
    values = decoded.values
    assert "safety_stock" not in values
    available = cast(int, values["on_hand"]) - cast(int, values["reserved_stock"])
    shortage = max(0, cast(int, values["target_stock"]) - available)
    assert (available, shortage) == (2, 8)


def test_original_reader_a_separates_field_errors_from_version_or_format_mismatch(
    measurements: list[_Observation],
) -> None:
    readers = (
        "python-frozen-a[a/wire.ir.json]",
        "rust-frozen-a[a/wire.ir.json]",
        "typescript-frozen-a[a/wire.ir.json]",
    )
    for reader in readers:
        absent = _row(measurements, reader, "B-absent")
        assert absent.outcome == "accepted" and absent.reason_class == "accepted"
        assert "safety_stock" not in (absent.fields or {})
        assert absent.round_trip_fields == absent.fields

        for case in ("B-zero", "B-positive", "B-null"):
            row = _row(measurements, reader, case)
            assert row.outcome == "rejected" and row.reason_class == "field_error", (reader, case)
            assert "safety_stock" in row.path, (reader, case, row.path)

        for case in ("version-only", "format-only"):
            row = _row(measurements, reader, case)
            assert row.outcome == "rejected" and row.reason_class == "version_format_mismatch", (
                reader,
                case,
            )
            assert "safety_stock" not in row.path

    guard = _row(measurements, readers[2], "versioned-ir-control")
    assert guard.outcome == "rejected" and guard.reason_class == "version_format_mismatch"
    assert "IR does not define replenishment.product@1.0.0 for metadata" in guard.detail


def test_dynamic_reader_a_round_trip_is_read_tolerance_not_write_safety(
    measurements: list[_Observation],
) -> None:
    rust = "rust-frozen-a[b/wire.ir.json]"
    ts = "typescript-frozen-a[b/wire.ir.json]"
    for case in ("B-absent", "B-zero", "B-positive"):
        row = _row(measurements, rust, case)
        assert row.outcome == "accepted" and row.reason_class == "accepted"
        assert row.round_trip_fields == row.fields
        assert row.round_trip_fields is not None
        if case == "B-absent":
            assert "safety_stock" not in row.round_trip_fields
        elif case == "B-zero":
            assert row.round_trip_fields["safety_stock"] == '"0"'
        else:
            assert row.round_trip_fields["safety_stock"] == '"7"'

        generated = _row(measurements, ts, case)
        assert generated.outcome == "rejected" and generated.reason_class == "field_error"
        assert generated.error == "GeneratedSchemaMismatch"
        assert generated.path == "replenishment.product@1.0.0.fields"
        assert "expected 4 fields; found 5 fields" in generated.detail

    null = _row(measurements, rust, "B-null")
    assert null.outcome == "rejected" and null.reason_class == "field_error"
    assert null.error == "NullNotAllowed" and null.path == "fields.safety_stock"


def test_no_measurement_synthesizes_default_for_absent_safety_stock(
    measurements: list[_Observation],
) -> None:
    for row in measurements:
        if row.case in {"A-oracle", "A-valid", "A-bounds", "B-absent"}:
            assert row.fields is None or "safety_stock" not in row.fields
            assert row.round_trip_fields is None or "safety_stock" not in row.round_trip_fields
        for mapping in (row.fields, row.round_trip_fields):
            assert mapping is None or mapping.get("safety_stock") != "0"
            assert mapping is None or mapping.get("safety_stock") != "null"
