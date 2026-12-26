"""Cross-codec wire checks; run with ``uv run pytest tests/test_wire_seed_exchange.py -q``.

The Rust and TypeScript bridge commands require their native toolchains and the
pinned TypeScript workspace dependencies. Integer inputs in bridge records are
decimal strings only to keep the test transport lossless; each bridge converts
them to its language's native integer type before calling the production codec.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import cast

import pytest

from codology.model.wire_seed import (
    SeedInstance,
    SeedRef,
    WireSeedError,
    decode_payload,
    encode_payload,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "wire_seed_exchange" / "fixtures"
CORPUS = ROOT / "conformance" / "corpus-a"
BASE_IR_PATH = CORPUS / "ir" / "replenishment.ir.json"
RUST_MANIFEST = ROOT / "tests" / "wire_seed_exchange" / "rust" / "Cargo.toml"
TYPESCRIPT_ROOT = ROOT / "native" / "typescript"
TYPESCRIPT_BRIDGE = ROOT / "tests" / "wire_seed_exchange" / "exchange.mjs"
NPM = "npm.cmd" if os.name == "nt" else "npm"
LANGUAGES = ("python", "rust", "typescript")
INT64_FIELDS = frozenset({"on_hand", "reserved_stock", "target_stock", "safety_stock"})


def _run(
    command: list[str],
    cwd: Path,
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def _assert_succeeded(result: subprocess.CompletedProcess[str], command: list[str]) -> None:
    assert result.returncode == 0, (
        f"command failed ({result.returncode}): {' '.join(command)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


@pytest.fixture(scope="module", autouse=True)
def _build_native_bridges() -> None:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    target = scratch_root / "wire-seed-exchange-target"
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(target)
    rust_command = [
        "cargo",
        "build",
        "--locked",
        "--manifest-path",
        str(RUST_MANIFEST),
    ]
    _assert_succeeded(_run(rust_command, ROOT / "native" / "rust", env=env), rust_command)

    for workspace in ("@codology/minimal-ir", "@codology/wire-seed"):
        command = [NPM, "run", "build", "--workspace", workspace]
        _assert_succeeded(_run(command, TYPESCRIPT_ROOT), command)


def _read_object(path: Path) -> dict[str, object]:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict), f"expected a JSON object in {path}"
    return cast(dict[str, object], value)


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _variant_ir() -> dict[str, object]:
    document = copy.deepcopy(_read_object(BASE_IR_PATH))
    raw_types = document.get("objectTypes")
    assert isinstance(raw_types, list)
    product: dict[str, object] | None = None
    for candidate in cast(list[object], raw_types):
        if not isinstance(candidate, dict):
            continue
        definition = cast(dict[str, object], candidate)
        if definition.get("identity") == "replenishment.product":
            product = definition
            break
    assert product is not None
    raw_fields = product.get("fields")
    assert isinstance(raw_fields, list)
    fields = cast(list[object], raw_fields)
    fields.extend(
        [
            {"name": "safety_stock", "logicalType": "int", "required": False, "nullable": False},
            {"name": "review_note", "logicalType": "str", "required": False, "nullable": True},
            {"name": "carrier_id", "logicalType": "str", "required": True, "nullable": True},
        ]
    )
    return document


def _write_variant_ir(scratch: Path) -> Path:
    path = scratch / "field-state-ir.json"
    path.write_text(_canonical_json(_variant_ir()), encoding="utf-8")
    return path


def _python_value(name: str, value: object) -> object:
    if value is None:
        return None
    if name in INT64_FIELDS:
        assert isinstance(value, str)
        return int(value)
    if isinstance(value, dict):
        reference = cast(dict[str, object], value)
        kind = reference.get("kind")
        identity = reference.get("identity")
        version = reference.get("version")
        key = reference.get("key")
        assert isinstance(kind, str) and isinstance(identity, str) and isinstance(version, str)
        assert isinstance(key, dict)
        key_values = cast(dict[str, object], key)
        native_key = {
            key_name: _python_value(key_name, key_value)
            for key_name, key_value in key_values.items()
        }
        return SeedRef(kind, identity, version, native_key)
    if type(value) in (str, bool):
        return value
    raise AssertionError(f"unsupported native record value for {name}: {value!r}")


def _python_record(record_path: Path) -> tuple[str, str, dict[str, object]]:
    record = _read_object(record_path)
    identity = record.get("identity")
    version = record.get("version")
    raw_values = record.get("values")
    assert isinstance(identity, str) and isinstance(version, str) and isinstance(raw_values, dict)
    values = {
        name: _python_value(name, value)
        for name, value in cast(dict[str, object], raw_values).items()
    }
    return identity, version, values


def _logical_value(value: object) -> object:
    if isinstance(value, SeedRef):
        return {
            "kind": value.kind,
            "identity": value.identity,
            "version": value.version,
            "key": {name: _logical_value(item) for name, item in value.key.items()},
        }
    if type(value) is int:
        return str(value)
    if type(value) in (str, bool) or value is None:
        return value
    raise AssertionError(f"unsupported decoded value: {value!r}")


def _python_summary(instance: SeedInstance) -> dict[str, object]:
    return {
        "identity": instance.identity,
        "version": instance.version,
        "values": {name: _logical_value(value) for name, value in instance.values.items()},
    }


def _python_encode(ir: Mapping[str, object], record_path: Path) -> str:
    identity, version, values = _python_record(record_path)
    payload = encode_payload(ir, identity, version, values)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _native_command(language: str, mode: str, ir_path: Path, data_path: Path) -> list[str]:
    arguments = [mode, str(ir_path), str(data_path)]
    if language == "rust":
        return [
            "cargo",
            "run",
            "--quiet",
            "--locked",
            "--manifest-path",
            str(RUST_MANIFEST),
            "--",
            *arguments,
        ]
    assert language == "typescript"
    return ["node", str(TYPESCRIPT_BRIDGE), *arguments]


def _run_native(
    language: str,
    mode: str,
    ir_path: Path,
    data_path: Path,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(ROOT / ".tmp" / "wire-seed-exchange-target")
    cwd = ROOT / "native" / "rust" if language == "rust" else ROOT
    return _run(_native_command(language, mode, ir_path, data_path), cwd, env=env)


def _error_from_bridge(result: subprocess.CompletedProcess[str]) -> tuple[str, str]:
    for line in reversed(result.stderr.splitlines()):
        if line.startswith("ERR|"):
            parts = line.split("|", maxsplit=2)
            if len(parts) == 3:
                return parts[1], parts[2]
    return "BridgeError", result.stderr.strip()


def _decode(
    language: str,
    ir: Mapping[str, object],
    ir_path: Path,
    payload_path: Path,
) -> tuple[dict[str, object] | None, tuple[str, str] | None]:
    if language == "python":
        try:
            raw_payload = _read_object(payload_path)
            instance = decode_payload(ir, raw_payload)
            return _python_summary(instance), None
        except WireSeedError as error:
            return None, (type(error).__name__, error.path)

    result = _run_native(language, "decode", ir_path, payload_path)
    if result.returncode != 0:
        return None, _error_from_bridge(result)
    observation = json.loads(result.stdout)
    assert isinstance(observation, dict), f"bridge returned a non-object: {result.stdout}"
    return cast(dict[str, object], observation), None


def _encode(
    language: str,
    ir: Mapping[str, object],
    ir_path: Path,
    record_path: Path,
) -> str:
    if language == "python":
        return _python_encode(ir, record_path)
    result = _run_native(language, "encode", ir_path, record_path)
    command = _native_command(language, "encode", ir_path, record_path)
    _assert_succeeded(result, command)
    return result.stdout.strip()


def _base_expected(
    on_hand: str, reserved_stock: str, target_stock: str, *, name: str = "Atlas"
) -> dict[str, object]:
    return {
        "identity": "replenishment.product",
        "version": "1.0.0",
        "values": {
            "name": name,
            "on_hand": on_hand,
            "reserved_stock": reserved_stock,
            "target_stock": target_stock,
            "warehouse": {
                "kind": "ObjectType",
                "identity": "replenishment.warehouse",
                "version": "1.0.0",
                "key": {"name": "WH-01"},
            },
            "supplier": {
                "kind": "ObjectType",
                "identity": "replenishment.supplier",
                "version": "1.0.0",
                "key": {"name": "SU-01"},
            },
        },
    }


@pytest.fixture
def scratch_directory() -> Iterator[Path]:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="wire-seed-exchange-", dir=scratch_root) as name:
        yield Path(name)


def test_readers_accept_handwritten_positive_payloads(scratch_directory: Path) -> None:
    base_ir = _read_object(BASE_IR_PATH)
    variant_ir_path = _write_variant_ir(scratch_directory)
    variant_ir = _read_object(variant_ir_path)
    cases = [
        (
            base_ir,
            BASE_IR_PATH,
            CORPUS / "payloads" / "valid-product.json",
            _base_expected("9007199254740993", "3", "10"),
        ),
        (
            base_ir,
            BASE_IR_PATH,
            CORPUS / "payloads" / "valid-product-bounds.json",
            _base_expected("-9223372036854775808", "0", "9007199254740993", name="Boundary"),
        ),
        (
            variant_ir,
            variant_ir_path,
            FIXTURES / "with-null.payload.json",
            _read_object(FIXTURES / "with-null.record.json"),
        ),
        (
            variant_ir,
            variant_ir_path,
            FIXTURES / "optional-absent.payload.json",
            _read_object(FIXTURES / "optional-absent.record.json"),
        ),
    ]
    for ir, ir_path, payload_path, expected in cases:
        for language in LANGUAGES:
            observation, error = _decode(language, ir, ir_path, payload_path)
            assert error is None, f"{language} rejected {payload_path.name}: {error}"
            assert observation == expected, f"{language} changed {payload_path.name}: {observation}"


def test_six_cross_codec_directions_match_independent_oracles(scratch_directory: Path) -> None:
    ir_path = _write_variant_ir(scratch_directory)
    ir = _read_object(ir_path)
    cases = (
        (FIXTURES / "with-null.record.json", FIXTURES / "with-null.payload.json"),
        (FIXTURES / "optional-absent.record.json", FIXTURES / "optional-absent.payload.json"),
    )

    for record_path, wire_oracle_path in cases:
        expected = _read_object(record_path)
        wire_oracle = _canonical_json(_read_object(wire_oracle_path))
        for source in LANGUAGES:
            encoded = _encode(source, ir, ir_path, record_path)
            assert _canonical_json(json.loads(encoded)) == wire_oracle, (
                f"{source} changed canonical wire values for {record_path.name}"
            )
            payload_path = scratch_directory / f"{record_path.stem}-{source}.json"
            payload_path.write_text(encoded, encoding="utf-8")
            for target in LANGUAGES:
                if target == source:
                    continue
                observation, error = _decode(target, ir, ir_path, payload_path)
                assert error is None, f"{source} -> {target} rejected payload: {error}"
                assert observation == expected, f"{source} -> {target} changed logical values"


def test_every_reader_rejects_wrong_refs_overflow_and_missing_fields(
    scratch_directory: Path,
) -> None:
    base_ir = _read_object(BASE_IR_PATH)
    variant_ir_path = _write_variant_ir(scratch_directory)
    variant_ir = _read_object(variant_ir_path)
    cases: list[tuple[Mapping[str, object], Path, Path, str, str]] = [
        (
            base_ir,
            BASE_IR_PATH,
            CORPUS / "payloads" / "error-wrong-kind-ref.json",
            "RefMismatch",
            "fields.warehouse",
        ),
        (
            base_ir,
            BASE_IR_PATH,
            CORPUS / "payloads" / "error-wrong-version-ref.json",
            "RefMismatch",
            "fields.supplier",
        ),
        (
            base_ir,
            BASE_IR_PATH,
            CORPUS / "payloads" / "error-overflow.json",
            "BadInt64Value",
            "fields.on_hand",
        ),
        (
            base_ir,
            BASE_IR_PATH,
            CORPUS / "payloads" / "error-missing-link.json",
            "MissingRequired",
            "fields.supplier",
        ),
        (
            variant_ir,
            variant_ir_path,
            FIXTURES / "missing-required-field.payload.json",
            "MissingRequired",
            "fields.target_stock",
        ),
    ]

    for filename, value, expected_path in (
        ("underflow.json", "-9223372036854775809", "fields.on_hand"),
        ("required-null.json", None, "fields.target_stock"),
        ("wrong-identity.json", "replenishment.supplier", "fields.warehouse"),
    ):
        payload = _read_object(FIXTURES / "with-null.payload.json")
        fields = cast(dict[str, object], payload["fields"])
        if filename == "wrong-identity.json":
            warehouse = cast(dict[str, object], fields["warehouse"])
            warehouse["identity"] = value
            expected_code = "RefMismatch"
        elif filename == "required-null.json":
            fields["target_stock"] = value
            expected_code = "NullNotAllowed"
        else:
            fields["on_hand"] = value
            expected_code = "BadInt64Value"
        path = scratch_directory / filename
        path.write_text(_canonical_json(payload), encoding="utf-8")
        cases.append((variant_ir, variant_ir_path, path, expected_code, expected_path))

    for ir, ir_path, payload_path, expected_code, expected_path in cases:
        for language in LANGUAGES:
            observation, error = _decode(language, ir, ir_path, payload_path)
            assert observation is None, f"{language} accepted {payload_path.name}"
            assert error == (expected_code, expected_path), (
                f"{language} rejected {payload_path.name} for {error}, "
                f"expected {(expected_code, expected_path)}"
            )
