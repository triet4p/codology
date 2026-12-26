"""Field evolution over frozen Corpus A."""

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

from codology.author.rust_domain_gen import generate as generate_rust
from codology.author.ts_domain_gen import generate as generate_typescript
from codology.model.wire_seed import (
    SeedInstance,
    SeedRef,
    WireSeedError,
    decode_payload,
    encode_payload,
)

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "conformance" / "corpus-a"
A_IR_PATH = CORPUS / "ir" / "replenishment.ir.json"
A_PAYLOAD_PATH = CORPUS / "payloads" / "valid-product.json"
RUST_ROOT = ROOT / "native" / "rust"
RUST_BRIDGE_MANIFEST = ROOT / "tests" / "wire_seed_exchange" / "rust" / "Cargo.toml"
RUST_CONSUMER_MANIFEST = RUST_ROOT / "consumer" / "Cargo.toml"
RUST_CONSUMER_SOURCE = RUST_ROOT / "consumer" / "src" / "main.rs"
TYPESCRIPT_ROOT = ROOT / "native" / "typescript"
TYPESCRIPT_CONSUMER_SOURCE = TYPESCRIPT_ROOT / "consumer" / "src" / "main.ts"
TYPESCRIPT_CONSUMER_JS = TYPESCRIPT_ROOT / "consumer" / "dist" / "main.js"
NPM = "npm.cmd" if os.name == "nt" else "npm"
PRODUCT = "replenishment.product"
A_VERSION = "1.0.0"
B_VERSION = "1.1.0"
C_VERSION = "2.0.0"
LANGUAGES = ("python", "rust", "typescript")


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


def _read_object(path: Path) -> dict[str, object]:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict), f"expected a JSON object in {path}"
    return cast(dict[str, object], value)


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def _product(document: Mapping[str, object]) -> dict[str, object]:
    raw_types = document.get("objectTypes")
    assert isinstance(raw_types, list)
    for candidate in cast(list[object], raw_types):
        if isinstance(candidate, dict):
            definition = cast(dict[str, object], candidate)
            if definition.get("identity") == PRODUCT:
                return definition
    raise AssertionError(f"{PRODUCT} is missing from the IR")


def _evolved_ir(a_document: Mapping[str, object]) -> dict[str, object]:
    document = copy.deepcopy(dict(a_document))
    product = _product(document)
    fields = product.get("fields")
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


def _expected_record(safety_stock: str | None = None) -> dict[str, object]:
    values: dict[str, object] = {
        "name": "Atlas",
        "on_hand": "9007199254740993",
        "reserved_stock": "3",
        "target_stock": "10",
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
    }
    if safety_stock is not None:
        values["safety_stock"] = safety_stock
    return {"identity": PRODUCT, "version": A_VERSION, "values": values}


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


def _bridge_command(language: str, mode: str, ir_path: Path, data_path: Path) -> list[str]:
    arguments = [mode, str(ir_path), str(data_path)]
    if language == "rust":
        return [
            "cargo",
            "run",
            "--quiet",
            "--locked",
            "--manifest-path",
            str(RUST_BRIDGE_MANIFEST),
            "--",
            *arguments,
        ]
    assert language == "typescript"
    return ["node", str(ROOT / "tests" / "wire_seed_exchange" / "exchange.mjs"), *arguments]


def _bridge_error(result: subprocess.CompletedProcess[str]) -> tuple[str, str]:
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
    *,
    env: dict[str, str],
) -> tuple[dict[str, object] | None, tuple[str, str] | None]:
    if language == "python":
        try:
            instance = decode_payload(ir, _read_object(payload_path))
            return _python_summary(instance), None
        except WireSeedError as error:
            return None, (type(error).__name__, error.path)
    result = _run(_bridge_command(language, "decode", ir_path, payload_path), ROOT, env=env)
    if result.returncode != 0:
        return None, _bridge_error(result)
    observation = json.loads(result.stdout)
    assert isinstance(observation, dict), f"bridge returned a non-object: {result.stdout}"
    return cast(dict[str, object], observation), None


def _python_value(name: str, value: object) -> object:
    if name in {"on_hand", "reserved_stock", "target_stock", "safety_stock"}:
        assert isinstance(value, str)
        return int(value)
    if isinstance(value, dict):
        reference = cast(dict[str, object], value)
        if reference.get("kind") == "ObjectType":
            kind = reference.get("kind")
            identity = reference.get("identity")
            version = reference.get("version")
            raw_key = reference.get("key")
            assert isinstance(kind, str)
            assert isinstance(identity, str)
            assert isinstance(version, str)
            assert isinstance(raw_key, dict)
            key = cast(dict[str, object], raw_key)
            return SeedRef(
                kind=kind,
                identity=identity,
                version=version,
                key={
                    key_name: _python_value(key_name, key_value)
                    for key_name, key_value in key.items()
                },
            )
        return reference
    return value


def _encode_decoded(
    language: str,
    ir: Mapping[str, object],
    ir_path: Path,
    summary: Mapping[str, object],
    scratch: Path,
    *,
    env: dict[str, str],
) -> dict[str, object]:
    if language == "python":
        values = summary.get("values")
        assert isinstance(values, dict)
        native_values = {
            name: _python_value(name, value)
            for name, value in cast(dict[str, object], values).items()
        }
        encoded = encode_payload(
            ir,
            str(summary["identity"]),
            str(summary["version"]),
            native_values,
        )
        return encoded
    record_path = scratch / f"{language}-decoded-record.json"
    _write_json(record_path, summary)
    command = _bridge_command(language, "encode", ir_path, record_path)
    result = _run(command, ROOT, env=env)
    _assert_succeeded(result, command)
    encoded = json.loads(result.stdout)
    assert isinstance(encoded, dict), f"bridge returned a non-object: {result.stdout}"
    return cast(dict[str, object], encoded)


def _consumer_command(ir_path: Path, payload_path: Path, out_path: Path | None = None) -> list[str]:
    command = [
        "cargo",
        "run",
        "--quiet",
        "--locked",
        "--manifest-path",
        str(RUST_CONSUMER_MANIFEST),
        "--",
    ]
    command.extend(["--ir", str(ir_path), "--payload", str(payload_path)])
    if out_path is not None:
        command.extend(["--out", str(out_path)])
    return command


def _toml_string(value: Path) -> str:
    return json.dumps(str(value))


@pytest.fixture(scope="module")
def native_target() -> Iterator[Path]:
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="optional-evolution-", dir=scratch_root) as name:
        work = Path(name)
        env = os.environ.copy()
        env["CARGO_TARGET_DIR"] = str(work / "cargo-target")
        rust_command = [
            "cargo",
            "build",
            "--locked",
            "--manifest-path",
            str(RUST_BRIDGE_MANIFEST),
        ]
        _assert_succeeded(_run(rust_command, RUST_ROOT, env=env), rust_command)
        rust_consumer_command = [
            "cargo",
            "build",
            "--locked",
            "--manifest-path",
            str(RUST_CONSUMER_MANIFEST),
        ]
        _assert_succeeded(_run(rust_consumer_command, RUST_ROOT, env=env), rust_consumer_command)
        for workspace in (
            "@codology/minimal-ir",
            "@codology/wire-seed",
            "@codology/replenishment-domain",
            "@codology/replenishment-consumer",
        ):
            command = [NPM, "run", "build", "--workspace", workspace]
            _assert_succeeded(_run(command, TYPESCRIPT_ROOT), command)
        yield work


def test_optional_nonnullable_evolution_preserves_a_and_observes_compatibility(
    native_target: Path,
) -> None:
    a_ir = _read_object(A_IR_PATH)
    a_payload = _read_object(A_PAYLOAD_PATH)
    b_ir = _evolved_ir(a_ir)
    b_product = _product(b_ir)
    a_product = _product(a_ir)
    a_fields = a_product.get("fields")
    b_fields = b_product.get("fields")
    assert isinstance(a_fields, list) and isinstance(b_fields, list)
    assert cast(list[object], b_fields)[:-1] == cast(list[object], a_fields)
    assert cast(list[object], b_fields)[-1] == {
        "name": "safety_stock",
        "logicalType": "int",
        "required": False,
        "nullable": False,
    }
    assert b_product["version"] == a_product["version"] == A_VERSION
    assert next(
        field
        for field in cast(list[dict[str, object]], b_fields)
        if field["name"] == "target_stock"
    ) == next(
        field
        for field in cast(list[dict[str, object]], a_fields)
        if field["name"] == "target_stock"
    )

    ir_path = native_target / "replenishment-b.ir.json"
    _write_json(ir_path, b_ir)
    payload_paths: dict[str, Path] = {"absent": A_PAYLOAD_PATH}
    case_values: dict[str, str | None] = {"absent": None, "zero": "0", "positive": "7"}
    for label, value in (("zero", "0"), ("positive", "7"), ("null", None)):
        payload_path = native_target / f"payload-b-{label}.json"
        _write_json(payload_path, _payload_variant(a_payload, value))
        payload_paths[label] = payload_path

    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(native_target / "cargo-target")
    for label, value in case_values.items():
        payload_path = payload_paths[label]
        expected = _expected_record(value)
        for language in LANGUAGES:
            summary, error = _decode(language, b_ir, ir_path, payload_path, env=env)
            assert error is None, f"{language} rejected B {label} case: {error}"
            assert summary == expected, f"{language} did not preserve B {label} logical values"
            expected_fields = _read_object(payload_path).get("fields")
            assert isinstance(expected_fields, dict)
            round_trip = _encode_decoded(language, b_ir, ir_path, expected, native_target, env=env)
            assert round_trip["fields"] == expected_fields

    for language in LANGUAGES:
        summary, error = _decode(language, b_ir, ir_path, payload_paths["null"], env=env)
        assert summary is None
        assert error is not None and error[0] == "NullNotAllowed", (
            f"{language} did not reject null in non-nullable safety_stock: {error}"
        )

    # The unchanged Rust A reader dynamically decodes B's IR. If it accepts a
    # B value, its write-back must retain the extra field rather than losing it.
    for label, value in case_values.items():
        output_path = native_target / f"rust-a-writeback-{label}.json"
        command = _consumer_command(ir_path, payload_paths[label], output_path)
        result = _run(command, RUST_ROOT, env=env)
        _assert_succeeded(result, command)
        written = _read_object(output_path)
        fields = written.get("fields")
        assert isinstance(fields, dict)
        fields = cast(dict[str, object], fields)
        assert fields.get("target_stock") == "10"
        if value is None:
            assert "safety_stock" not in fields
        else:
            assert fields.get("safety_stock") == value

    # The unchanged TypeScript A reader uses its generated A package, which
    # checks the exact field set before decoding the payload.
    for label in ("absent", "zero", "positive"):
        command = [
            "node",
            str(TYPESCRIPT_CONSUMER_JS),
            "--ir",
            str(ir_path),
            "--payload",
            str(payload_paths[label]),
        ]
        result = _run(command, TYPESCRIPT_ROOT)
        assert result.returncode != 0
        assert "GeneratedSchemaMismatch" in result.stderr
        assert "fields" in result.stderr and "expected 4 fields" in result.stderr
        assert "found 5 fields" in result.stderr

    # A separate version-only mismatch is rejected by A before the malformed
    # payload reaches its wire decoder; same-version B above is a field mismatch.
    versioned_ir = copy.deepcopy(b_ir)
    _product(versioned_ir)["version"] = B_VERSION
    versioned_ir_path = native_target / "replenishment-b-versioned.ir.json"
    _write_json(versioned_ir_path, versioned_ir)
    malformed_payload = native_target / "malformed-payload.json"
    malformed_payload.write_text("{", encoding="utf-8")
    version_command = [
        "node",
        str(TYPESCRIPT_CONSUMER_JS),
        "--ir",
        str(versioned_ir_path),
        "--payload",
        str(malformed_payload),
    ]
    version_result = _run(version_command, TYPESCRIPT_ROOT)
    assert version_result.returncode != 0
    assert "does not define replenishment.product@1.0.0 for metadata" in version_result.stderr
    assert "invalid payload" not in version_result.stderr

    # Rebuild exactly the unchanged A source against generated B package types.
    rust_b = native_target / "rust-b"
    (rust_b / "src").mkdir(parents=True)
    (rust_b / "Cargo.toml").write_text(
        '[package]\nname = "replenishment-domain"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (rust_b / "src" / "lib.rs").write_text(generate_rust(b_ir), encoding="utf-8")
    compat_manifest = native_target / "rust-source-compat" / "Cargo.toml"
    compat_manifest.parent.mkdir()
    compat_manifest.write_text(
        "\n".join(
            [
                "[package]",
                'name = "optional-evolution-source-compat"',
                'version = "0.1.0"',
                'edition = "2021"',
                "",
                "[[bin]]",
                'name = "replenishment-consumer"',
                f"path = {_toml_string(RUST_CONSUMER_SOURCE)}",
                "",
                "[dependencies]",
                f"codology-ir = {{ path = {_toml_string(RUST_ROOT / 'ir')} }}",
                f"codology-wire = {{ path = {_toml_string(RUST_ROOT / 'wire')} }}",
                f"replenishment-domain = {{ path = {_toml_string(rust_b)} }}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    rust_compat_command = [
        "cargo",
        "check",
        "--offline",
        "--manifest-path",
        str(compat_manifest),
    ]
    rust_compat = _run(rust_compat_command, RUST_ROOT, env=env)
    assert rust_compat.returncode != 0
    assert "missing field" in rust_compat.stderr and "safety_stock" in rust_compat.stderr
    assert "Product" in rust_compat.stderr

    ts_b_source = native_target / "typescript-b" / "index.ts"
    ts_b_source.parent.mkdir()
    ts_b_source.write_text(generate_typescript(b_ir), encoding="utf-8")
    ts_config = native_target / "typescript-source-compat.json"
    ts_config.write_text(
        json.dumps(
            {
                "extends": str(TYPESCRIPT_ROOT / "tsconfig.base.json"),
                "compilerOptions": {
                    "noEmit": True,
                    "baseUrl": str(TYPESCRIPT_ROOT),
                    "typeRoots": [str(TYPESCRIPT_ROOT / "node_modules" / "@types")],
                    "paths": {
                        "@codology/replenishment-domain": [str(ts_b_source)],
                        "@codology/minimal-ir": [
                            str(TYPESCRIPT_ROOT / "ir" / "dist" / "index.d.ts")
                        ],
                        "@codology/wire-seed": [
                            str(TYPESCRIPT_ROOT / "wire" / "dist" / "src" / "index.d.ts")
                        ],
                    },
                },
                "files": [str(TYPESCRIPT_CONSUMER_SOURCE)],
                "include": [],
            }
        ),
        encoding="utf-8",
    )
    ts_compat_command = [
        "node",
        str(TYPESCRIPT_ROOT / "node_modules" / "typescript" / "bin" / "tsc"),
        "--project",
        str(ts_config),
    ]
    _assert_succeeded(_run(ts_compat_command, TYPESCRIPT_ROOT), ts_compat_command)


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


def test_breaking_evolution_rejects_old_payload_and_old_callers(
    native_target: Path,
) -> None:
    a_ir = _read_object(A_IR_PATH)
    c_ir = _breaking_ir(a_ir)
    c_product = _product(c_ir)
    assert c_product["identity"] == PRODUCT
    assert c_product["version"] == C_VERSION
    assert c_product["fields"] == [
        {"name": "name", "logicalType": "str"},
        {"name": "on_hand", "logicalType": "int"},
        {"name": "reserved_stock", "logicalType": "int"},
        {
            "name": "reorder_target",
            "logicalType": "int",
            "required": True,
            "nullable": False,
        },
    ]

    c_ir_path = native_target / "replenishment-c.ir.json"
    _write_json(c_ir_path, c_ir)
    c_payload_path = native_target / "product-c-valid.payload.json"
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
    _write_json(c_payload_path, c_payload)
    expected_c_record = {
        "identity": PRODUCT,
        "version": C_VERSION,
        "values": {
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

    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(native_target / "cargo-target")
    for language in LANGUAGES:
        summary, error = _decode(language, c_ir, c_ir_path, c_payload_path, env=env)
        assert error is None, f"{language} rejected the handwritten C payload: {error}"
        assert summary == expected_c_record, (
            f"{language} did not preserve the handwritten C contract values"
        )

    # The original A bytes are passed directly to C. Its old version is not
    # defined by C, so this failure occurs before field-name validation.
    for language in LANGUAGES:
        summary, error = _decode(language, c_ir, c_ir_path, A_PAYLOAD_PATH, env=env)
        assert summary is None
        assert error == ("UnknownDefinition", "payload.identity/version"), (
            f"{language} did not distinguish the unsupported old definition version: {error}"
        )

    # Match the C envelope while retaining the old wire name to reveal that
    # target_stock itself is unknown under C.
    old_named_payload = _read_object(A_PAYLOAD_PATH)
    old_named_payload["version"] = C_VERSION
    old_named_path = native_target / "product-c-old-name.payload.json"
    _write_json(old_named_path, old_named_payload)

    # Match the envelope and remove the old name to isolate the new required
    # field's absence from the version rejection above.
    missing_reorder_payload = copy.deepcopy(old_named_payload)
    raw_missing_fields = missing_reorder_payload.get("fields")
    assert isinstance(raw_missing_fields, dict)
    missing_fields = cast(dict[str, object], raw_missing_fields)
    del missing_fields["target_stock"]
    missing_reorder_path = native_target / "product-c-missing-required.payload.json"
    _write_json(missing_reorder_path, missing_reorder_payload)

    expected_errors = (
        (old_named_path, "UnknownField", "fields.target_stock"),
        (missing_reorder_path, "MissingRequired", "fields.reorder_target"),
    )
    for language in LANGUAGES:
        for payload_path, expected_code, expected_path in expected_errors:
            summary, error = _decode(language, c_ir, c_ir_path, payload_path, env=env)
            assert summary is None
            assert error == (expected_code, expected_path), (
                f"{language} did not report {expected_code} at {expected_path}: {error}"
            )

    rust_c = native_target / "rust-c"
    (rust_c / "src").mkdir(parents=True)
    (rust_c / "Cargo.toml").write_text(
        '[package]\nname = "replenishment-domain"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    (rust_c / "src" / "lib.rs").write_text(generate_rust(c_ir), encoding="utf-8")
    rust_compat_manifest = native_target / "rust-source-compat-c" / "Cargo.toml"
    rust_compat_manifest.parent.mkdir()
    rust_compat_manifest.write_text(
        "\n".join(
            [
                "[package]",
                'name = "breaking-evolution-source-compat"',
                'version = "0.1.0"',
                'edition = "2021"',
                "",
                "[[bin]]",
                'name = "replenishment-consumer"',
                f"path = {_toml_string(RUST_CONSUMER_SOURCE)}",
                "",
                "[dependencies]",
                f"codology-ir = {{ path = {_toml_string(RUST_ROOT / 'ir')} }}",
                f"codology-wire = {{ path = {_toml_string(RUST_ROOT / 'wire')} }}",
                f"replenishment-domain = {{ path = {_toml_string(rust_c)} }}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    rust_compat_command = [
        "cargo",
        "check",
        "--offline",
        "--manifest-path",
        str(rust_compat_manifest),
    ]
    rust_compat = _run(rust_compat_command, RUST_ROOT, env=env)
    rust_diagnostics = rust_compat.stdout + rust_compat.stderr
    assert rust_compat.returncode != 0, "the unchanged Rust A caller compiled against C"
    assert "target_stock" in rust_diagnostics, rust_diagnostics
    assert "reorder_target" in rust_diagnostics, rust_diagnostics

    ts_c_source = native_target / "typescript-c" / "index.ts"
    ts_c_source.parent.mkdir()
    ts_c_source.write_text(generate_typescript(c_ir), encoding="utf-8")
    ts_config = native_target / "typescript-source-compat-c.json"
    ts_config.write_text(
        json.dumps(
            {
                "extends": str(TYPESCRIPT_ROOT / "tsconfig.base.json"),
                "compilerOptions": {
                    "noEmit": True,
                    "baseUrl": str(TYPESCRIPT_ROOT),
                    "typeRoots": [str(TYPESCRIPT_ROOT / "node_modules" / "@types")],
                    "paths": {
                        "@codology/replenishment-domain": [str(ts_c_source)],
                        "@codology/minimal-ir": [
                            str(TYPESCRIPT_ROOT / "ir" / "dist" / "index.d.ts")
                        ],
                        "@codology/wire-seed": [
                            str(TYPESCRIPT_ROOT / "wire" / "dist" / "src" / "index.d.ts")
                        ],
                    },
                },
                "files": [str(TYPESCRIPT_CONSUMER_SOURCE)],
                "include": [],
            }
        ),
        encoding="utf-8",
    )
    ts_compat_command = [
        "node",
        str(TYPESCRIPT_ROOT / "node_modules" / "typescript" / "bin" / "tsc"),
        "--project",
        str(ts_config),
    ]
    ts_compat = _run(ts_compat_command, TYPESCRIPT_ROOT)
    ts_diagnostics = ts_compat.stdout + ts_compat.stderr
    assert ts_compat.returncode != 0, "the unchanged TypeScript A caller typechecked against C"
    assert "target_stock" in ts_diagnostics, ts_diagnostics
