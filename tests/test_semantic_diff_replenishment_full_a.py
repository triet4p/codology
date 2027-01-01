"""Independent business oracle and runnable counter-evidence for the frozen full A baseline."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / "conformance" / "evolution" / "fixtures" / "pinned"
FULL_A = PIN / "a-full"
MANIFEST = PIN / "manifest.json"
A_WIRE_IR = PIN / "a" / "wire.ir.json"
NPM = "npm.cmd" if os.name == "nt" else "npm"

type _Object = dict[str, object]


@dataclass(frozen=True, slots=True)
class _FrozenA:
    """Frozen A sources materialized verbatim plus built native A readers."""

    root: Path
    rust_consumer: Path
    cargo_env: dict[str, str]
    ts_main_js: Path
    ts_root: Path
    tsc: Path
    wire_seed: ModuleType


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _obj(value: object) -> _Object:
    return cast(_Object, value)


def _read_object(path: Path) -> _Object:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict), f"expected a JSON object in {path}"
    return cast(_Object, value)


def _run(
    command: list[str], cwd: Path, *, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)


def _assert_succeeded(result: subprocess.CompletedProcess[str], command: list[str]) -> None:
    assert result.returncode == 0, (
        f"command failed ({result.returncode}): {' '.join(command)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _materialize_bundle(root: Path, bundle_path: Path) -> _Object:
    """Write every byte-exact file carried by a frozen A JSON bundle."""
    bundle = _read_object(bundle_path)
    assert bundle["irFormat"] == bundle["bundleFormat"] == "codology.frozen-a-bundle/1"
    files = _obj(bundle["files"])
    for relative, raw in files.items():
        record = _obj(raw)
        text = cast(str, record["text"])
        data = text.encode("utf-8")
        assert len(data) == record["bytes"], relative
        assert hashlib.sha256(data).hexdigest() == record["sha256"], relative
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
    return bundle


@pytest.fixture(scope="session")
def frozen_a() -> Iterator[_FrozenA]:
    """Materialize frozen A originals and build both native A readers from those bytes only."""
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="frozen-full-a-", dir=scratch_root))
    try:
        bundles = {
            "declarations": _materialize_bundle(work, FULL_A / "frozen-a-declarations.json"),
            "rust": _materialize_bundle(work, FULL_A / "frozen-a-rust.json"),
            "typescript": _materialize_bundle(work, FULL_A / "frozen-a-typescript.json"),
        }
        assert [bundles[name]["baseCommit"] for name in bundles] == [
            _obj(_read_object(MANIFEST)["fullA"])["baseCommit"]
        ] * 3

        rust_root = work / "native" / "rust"
        cargo_target = work / "cargo-target"
        cargo_env = os.environ.copy()
        cargo_env["CARGO_TARGET_DIR"] = str(cargo_target)
        cargo_command = [
            "cargo",
            "build",
            "--locked",
            "--offline",
            "--manifest-path",
            str(rust_root / "Cargo.toml"),
            "-p",
            "replenishment-consumer",
            "--bin",
            "replenishment-consumer",
        ]
        rust_result = _run(cargo_command, rust_root, env=cargo_env)
        if rust_result.returncode != 0 and "offline" in (rust_result.stdout + rust_result.stderr):
            cargo_command.remove("--offline")
            rust_result = _run(cargo_command, rust_root, env=cargo_env)
        _assert_succeeded(rust_result, cargo_command)
        suffix = ".exe" if os.name == "nt" else ""
        rust_consumer = cargo_target / "debug" / f"replenishment-consumer{suffix}"
        assert rust_consumer.is_file()

        ts_root = work / "native" / "typescript"
        install = [NPM, "ci", "--offline", "--no-audit", "--no-fund"]
        install_result = _run(install, ts_root)
        if install_result.returncode != 0 and "ENOTCACHED" in (
            install_result.stdout + install_result.stderr
        ):
            install = [NPM, "ci", "--no-audit", "--no-fund"]
            install_result = _run(install, ts_root)
        _assert_succeeded(install_result, install)
        for workspace in (
            "@codology/minimal-ir",
            "@codology/wire-seed",
            "@codology/replenishment-domain",
        ):
            command = [NPM, "run", "build", "--workspace", workspace]
            _assert_succeeded(_run(command, ts_root), command)
        main_config = ts_root / "consumer" / "tsconfig.main.json"
        main_config.write_text(
            json.dumps(
                {
                    "extends": "../tsconfig.base.json",
                    "compilerOptions": {
                        "rootDir": "src",
                        "outDir": "dist",
                        "noEmitOnError": True,
                    },
                    "include": ["src/main.ts"],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        tsc = ts_root / "node_modules" / "typescript" / "bin" / "tsc"
        command = ["node", str(tsc), "--project", str(main_config)]
        _assert_succeeded(_run(command, ts_root), command)
        ts_main_js = ts_root / "consumer" / "dist" / "main.js"
        assert ts_main_js.is_file()

        frozen_reader_path = work / "src" / "codology" / "model" / "wire_seed.py"
        spec = importlib.util.spec_from_file_location("frozen_a_wire_seed", frozen_reader_path)
        assert spec is not None and spec.loader is not None
        wire_seed = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = wire_seed
        spec.loader.exec_module(wire_seed)
        assert wire_seed.WIRE_FORMAT == "codology.wire.seed/1"

        yield _FrozenA(work, rust_consumer, cargo_env, ts_main_js, ts_root, tsc, wire_seed)
    finally:
        sys.modules.pop("frozen_a_wire_seed", None)
        shutil.rmtree(work, ignore_errors=True)


def _parse_lines(output: str) -> dict[str, str]:
    lines: dict[str, str] = {}
    for line in output.strip().splitlines():
        if ": " in line:
            key, value = line.split(": ", 1)
            lines[key] = value
    return lines


def _run_native_readers(
    frozen_a: _FrozenA, payload: Path
) -> tuple[subprocess.CompletedProcess[str], subprocess.CompletedProcess[str]]:
    rust_result = _run(
        [
            str(frozen_a.rust_consumer),
            "--ir",
            str(A_WIRE_IR),
            "--payload",
            str(payload),
        ],
        frozen_a.root,
        env=frozen_a.cargo_env,
    )
    ts_result = _run(
        ["node", str(frozen_a.ts_main_js), "--ir", str(A_WIRE_IR), "--payload", str(payload)],
        frozen_a.ts_root,
    )
    return rust_result, ts_result


def test_frozen_a_bundles_bind_originals_provenance_and_payload_corpus() -> None:
    manifest = _read_object(MANIFEST)
    files = _obj(manifest["files"])
    full_a = _obj(manifest["fullA"])
    bundles = _obj(full_a["bundles"])
    provenance = _obj(full_a["provenance"])
    corpus = _obj(full_a["payloadCorpus"])

    assert full_a["baseCommit"] == "6e1d4a257dc1a63058f123e93a8f75cae0f3262e"
    assert manifest["base"]["commit"] == "0ea6f22759f4c766a68170475ec62104e560a689"
    assert files["a/wire.ir.json"]["sha256"] == _obj(provenance["historicalCorpus"])["irSha256"]

    bundle_entries: dict[str, _Object] = {}
    for name, record in bundles.items():
        entry = _obj(record)
        path = PIN / name
        assert _sha256(path) == files[name]["sha256"] == entry["sha256"]
        assert _read_object(path)["irFormat"] == full_a["bundleFormat"]
        bundle_entries[name] = _obj(_read_object(path)["files"])

    declarations = bundle_entries["a-full/frozen-a-declarations.json"]
    rust = bundle_entries["a-full/frozen-a-rust.json"]
    typescript = bundle_entries["a-full/frozen-a-typescript.json"]
    all_entries = declarations | rust | typescript

    def pinned_sha(record: object) -> str:
        return str(_obj(record)["sha256"])

    assert declarations["examples/replenishment/model.py"]["sha256"] == pinned_sha(
        _obj(provenance["declarationPin"])["model"]
    )
    assert declarations["examples/replenishment/action.py"]["sha256"] == pinned_sha(
        _obj(provenance["declarationPin"])["action"]
    )
    assert declarations["src/codology/model/wire_seed.py"]["sha256"] == pinned_sha(
        provenance["pythonReader"]
    )
    for tool in _obj(provenance["pinnedToolSourcesNotUsedToRegenerateA"]).values():
        pin = _obj(tool)
        assert all_entries[pin["path"]]["sha256"] == pin["sha256"]
    for target, pins in (
        ("rust", _obj(provenance["generatedDomainPackages"])),
        ("rust", _obj(provenance["unmodifiedCallers"])),
        ("typescript", _obj(provenance["generatedDomainPackages"])),
        ("typescript", _obj(provenance["unmodifiedCallers"])),
    ):
        bundle = rust if target == "rust" else typescript
        pin = _obj(pins[target])
        assert bundle[pin["path"]]["sha256"] == pinned_sha(pin)

    expected_warehouse = {
        "kind": "ObjectType",
        "identity": "replenishment.warehouse",
        "version": "1.0.0",
        "key": {"name": "WH-01"},
    }
    expected_supplier = {
        "kind": "ObjectType",
        "identity": "replenishment.supplier",
        "version": "1.0.0",
        "key": {"name": "SU-01"},
    }
    expected_keys = {
        "name",
        "on_hand",
        "reserved_stock",
        "target_stock",
        "warehouse",
        "supplier",
    }
    positive = _obj(corpus["positive"])
    negative = _obj(corpus["negative"])
    for name in [*positive, *negative]:
        path = PIN / name
        assert _sha256(path) == files[name]["sha256"]
        payload = _read_object(path)
        fields = _obj(payload["fields"])
        assert payload["wireFormat"] == "codology.wire.seed/1"
        assert payload["identity"] == "replenishment.product"
        assert payload["version"] == "1.0.0"
        assert set(fields) <= expected_keys
        if name != "a-full/payloads/error-missing-required.json":
            assert set(fields) == expected_keys
        if name != "a-full/payloads/error-wrong-ref-kind.json":
            assert fields["warehouse"] == expected_warehouse
        if name not in {
            "a-full/payloads/error-missing-required.json",
            "a-full/payloads/error-wrong-ref-version.json",
        }:
            assert fields["supplier"] == expected_supplier


def test_frozen_a_business_oracle_3_1_10(frozen_a: _FrozenA) -> None:
    """Independent expectation: on_hand=3, reserved_stock=1, target_stock=10 -> 2 and 8."""
    wire_ir = _read_object(A_WIRE_IR)
    payload = _read_object(FULL_A / "payloads" / "valid-oracle.json")
    decoded = frozen_a.wire_seed.decode_payload(wire_ir, payload)
    values = decoded.values
    assert values["name"] == "Oracle"
    assert values["on_hand"] == 3
    assert values["reserved_stock"] == 1
    assert values["target_stock"] == 10
    available = cast(int, values["on_hand"]) - cast(int, values["reserved_stock"])
    shortage = max(0, cast(int, values["target_stock"]) - available)
    assert (available, shortage) == (2, 8)

    assert _obj(_obj(_read_object(MANIFEST)["fullA"])["payloadCorpus"])["positive"][
        "a-full/payloads/valid-oracle.json"
    ]["expected"] == {
        "on_hand": 3,
        "reserved_stock": 1,
        "target_stock": 10,
        "available": 2,
        "shortage": 8,
    }

    rust_result, ts_result = _run_native_readers(
        frozen_a, FULL_A / "payloads" / "valid-oracle.json"
    )
    _assert_succeeded(rust_result, ["replenishment-consumer", "--ir", A_WIRE_IR.name])
    _assert_succeeded(ts_result, ["node", "main.js", "--ir", A_WIRE_IR.name])
    rust_lines, ts_lines = _parse_lines(rust_result.stdout), _parse_lines(ts_result.stdout)
    for lines in (rust_lines, ts_lines):
        assert lines["product"] == "Oracle"
        assert lines["available"] == "2"
        assert lines["shortage"] == "8"
    # Rust A caller prints IR metadata plus the computed result; TS A caller
    # additionally prints decoded scalar fields and typed destination ref keys.
    assert rust_lines["field on_hand"] == "int"
    assert rust_lines["field reserved_stock"] == "int"
    assert rust_lines["field target_stock"] == "int"
    assert "link warehouse -> replenishment.warehouse@1.0.0 required=true" in rust_result.stdout
    assert "link supplier -> replenishment.supplier@1.0.0 required=true" in rust_result.stdout
    assert ts_lines["on_hand"] == "3"
    assert ts_lines["reserved_stock"] == "1"
    assert ts_lines["target_stock"] == "10"
    assert ts_lines["warehouse"].endswith("key.name=WH-01")
    assert ts_lines["supplier"].endswith("key.name=SU-01")


def test_frozen_a_positive_corpus_decodes_via_frozen_reader(frozen_a: _FrozenA) -> None:
    wire_ir = _read_object(A_WIRE_IR)
    expected = _obj(_obj(_read_object(MANIFEST)["fullA"])["payloadCorpus"])["positive"]
    for name in ("a-full/payloads/valid-product.json", "a-full/payloads/valid-product-bounds.json"):
        payload = _read_object(PIN / name)
        decoded = frozen_a.wire_seed.decode_payload(wire_ir, payload)
        values = decoded.values
        for field, want in _obj(_obj(expected[name])["expected"]).items():
            assert values[field] == want, (name, field)


def test_frozen_a_negative_corpus_rejected_by_frozen_readers(frozen_a: _FrozenA) -> None:
    wire_ir = _read_object(A_WIRE_IR)
    negative = _obj(_obj(_read_object(MANIFEST)["fullA"])["payloadCorpus"])["negative"]
    for name, record in negative.items():
        entry = _obj(record)
        payload = PIN / name
        with pytest.raises(frozen_a.wire_seed.WireSeedError) as excinfo:
            frozen_a.wire_seed.decode_payload(wire_ir, _read_object(payload))
        assert type(excinfo.value).__name__ == entry["expectedError"], name
        assert excinfo.value.path == entry["at"], name

        rust_result = _run(
            [
                str(frozen_a.rust_consumer),
                "--ir",
                str(A_WIRE_IR),
                "--payload",
                str(payload),
            ],
            frozen_a.root,
            env=frozen_a.cargo_env,
        )
        ts_result = _run(
            ["node", str(frozen_a.ts_main_js), "--ir", str(A_WIRE_IR), "--payload", str(payload)],
            frozen_a.ts_root,
        )
        assert rust_result.returncode != 0 and "error:" in rust_result.stderr, name
        assert ts_result.returncode != 0 and "error[" in ts_result.stderr, name
        assert "shortage:" not in rust_result.stdout and "shortage:" not in ts_result.stdout, name
