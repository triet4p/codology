from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from codology.model.wire_seed import SeedRef, decode_payload, encode_payload

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BUNDLE_MANIFEST = REPOSITORY_ROOT / "conformance/typescript-consumer-a/manifest.json"
NPM = "npm.cmd" if os.name == "nt" else "npm"
REQUIRED_INPUTS = {
    "native/typescript/package.json",
    "native/typescript/package-lock.json",
    "native/typescript/tsconfig.base.json",
    "native/typescript/ir/package.json",
    "native/typescript/ir/tsconfig.json",
    "native/typescript/ir/src/index.ts",
    "native/typescript/wire/package.json",
    "native/typescript/wire/tsconfig.json",
    "native/typescript/wire/src/index.ts",
    "native/typescript/wire/tests/node-builtins.d.ts",
    "native/typescript/wire/tests/wire.test.ts",
    "native/typescript/generated/replenishment-domain/package.json",
    "native/typescript/generated/replenishment-domain/tsconfig.json",
    "native/typescript/generated/replenishment-domain/src/index.ts",
    "native/typescript/consumer/package.json",
    "native/typescript/consumer/tsconfig.json",
    "native/typescript/consumer/src/main.ts",
    "conformance/corpus-a/manifest.json",
    "conformance/corpus-a/ir/replenishment.ir.json",
    "conformance/corpus-a/payloads/valid-product.json",
    "conformance/corpus-a/payloads/valid-product-bounds.json",
    "conformance/corpus-a/payloads/error-missing-link.json",
    "src/codology/author/ts_domain_gen.py",
    "src/codology/model/wire_seed.py",
}


def _run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)


def _assert_succeeded(result: subprocess.CompletedProcess[str], command: list[str]) -> None:
    assert result.returncode == 0, (
        f"command failed ({result.returncode}): {' '.join(command)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def _run_consumer(
    workspace: Path,
    ir_path: Path,
    payload_path: Path,
    *extra_arguments: str,
) -> subprocess.CompletedProcess[str]:
    return _run(
        [
            "node",
            str(workspace / "consumer/dist/main.js"),
            "--ir",
            str(ir_path),
            "--payload",
            str(payload_path),
            *extra_arguments,
        ],
        workspace,
    )


def test_typescript_consumer_bundle_clean_copy_and_cross_language_payload() -> None:
    manifest = json.loads(BUNDLE_MANIFEST.read_text(encoding="utf-8"))
    pinned_files = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
    assert set(pinned_files) == REQUIRED_INPUTS
    assert manifest["toolchain"] == {
        "node": "v22.23.4",
        "npm": "12.2.1",
        "typescript": "Version 5.9.3",
    }
    generator = manifest["generator"]
    assert generator == {
        "module": "codology.author.ts_domain_gen",
        "path": "src/codology/author/ts_domain_gen.py",
        "version": "0.1.0",
        "sha256": pinned_files["src/codology/author/ts_domain_gen.py"],
    }
    assert manifest["options"] == "none (generator defaults)"
    assert manifest["generated"] == {
        "package": "native/typescript/generated/replenishment-domain",
        "source": {
            "path": "native/typescript/generated/replenishment-domain/src/index.ts",
            "sha256": pinned_files["native/typescript/generated/replenishment-domain/src/index.ts"],
        },
    }
    corpus_manifest_path = REPOSITORY_ROOT / manifest["corpus"]["manifest"]["path"]
    assert (
        hashlib.sha256(corpus_manifest_path.read_bytes()).hexdigest()
        == manifest["corpus"]["manifest"]["sha256"]
    )

    scratch_root = REPOSITORY_ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="typescript-consumer-a-", dir=scratch_root
    ) as scratch_name:
        scratch = Path(scratch_name)
        clean_copy = scratch / "clean-copy"
        for relative_path, expected_digest in pinned_files.items():
            source = REPOSITORY_ROOT / relative_path
            assert hashlib.sha256(source.read_bytes()).hexdigest() == expected_digest, relative_path
            destination = clean_copy / relative_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)

        typescript_root = clean_copy / "native/typescript"
        for name, command in (
            ("node", ["node", "--version"]),
            ("npm", [NPM, "--version"]),
        ):
            version_result = _run(command, typescript_root)
            _assert_succeeded(version_result, command)
            assert version_result.stdout.strip() == manifest["toolchain"][name]
        offline_install = [NPM, "ci", "--offline", "--no-audit", "--no-fund"]
        install_result = _run(offline_install, typescript_root)
        if install_result.returncode != 0:
            install_output = f"{install_result.stdout}\n{install_result.stderr}"
            if "ENOTCACHED" not in install_output:
                _assert_succeeded(install_result, offline_install)
            install = [NPM, "ci", "--no-audit", "--no-fund"]
            install_result = _run(install, typescript_root)
            _assert_succeeded(install_result, install)
        else:
            install = offline_install
        _assert_succeeded(install_result, install)

        tsc_command = [
            "node",
            str(typescript_root / "node_modules/typescript/bin/tsc"),
            "--version",
        ]
        tsc_result = _run(tsc_command, typescript_root)
        _assert_succeeded(tsc_result, tsc_command)
        assert tsc_result.stdout.strip() == manifest["toolchain"]["typescript"]

        for workspace_name in (
            "@codology/minimal-ir",
            "@codology/wire-seed",
            "@codology/replenishment-domain",
            "@codology/replenishment-consumer",
        ):
            command = [NPM, "run", "build", "--workspace", workspace_name]
            _assert_succeeded(_run(command, typescript_root), command)

        corpus_root = clean_copy / "conformance/corpus-a"
        ir_path = corpus_root / "ir/replenishment.ir.json"
        valid_path = corpus_root / "payloads/valid-product.json"
        error_path = corpus_root / "payloads/error-missing-link.json"
        bounds_path = corpus_root / "payloads/valid-product-bounds.json"

        roundtrip_path = scratch / "canonical-payload.json"
        valid_result = _run_consumer(
            typescript_root,
            ir_path,
            valid_path,
            "--out",
            str(roundtrip_path),
        )
        assert valid_result.returncode == 0, valid_result.stderr
        assert "product: Atlas" in valid_result.stdout
        assert "warehouse: replenishment.warehouse@1.0.0 key.name=WH-01" in valid_result.stdout
        assert "supplier: replenishment.supplier@1.0.0 key.name=SU-01" in valid_result.stdout
        assert "on_hand: 9007199254740993" in valid_result.stdout
        assert "reserved_stock: 3" in valid_result.stdout
        assert "target_stock: 10" in valid_result.stdout
        assert "available: 9007199254740990" in valid_result.stdout
        assert "shortage: 0" in valid_result.stdout

        ir_document = json.loads(ir_path.read_text(encoding="utf-8"))
        decoded_corpus_payload = decode_payload(
            ir_document,
            json.loads(valid_path.read_text(encoding="utf-8")),
        )
        expected_canonical_payload = encode_payload(
            ir_document,
            decoded_corpus_payload.identity,
            decoded_corpus_payload.version,
            decoded_corpus_payload.values,
        )
        assert json.loads(roundtrip_path.read_text(encoding="utf-8")) == expected_canonical_payload

        error_output_path = scratch / "invalid-payload-output.json"
        error_result = _run_consumer(
            typescript_root,
            ir_path,
            error_path,
            "--out",
            str(error_output_path),
        )
        assert error_result.returncode != 0
        assert error_result.stdout == ""
        assert error_result.stderr.startswith("error[INVALID_PAYLOAD]:")
        assert not error_output_path.exists()

        bounds_result = _run_consumer(typescript_root, ir_path, bounds_path)
        assert bounds_result.returncode == 0, bounds_result.stderr
        assert "on_hand: -9223372036854775808" in bounds_result.stdout
        assert "target_stock: 9007199254740993" in bounds_result.stdout
        assert "shortage: 9232379236109516801" in bounds_result.stdout

        malformed_ir_path = scratch / "malformed-ir.json"
        malformed_ir_path.write_text("{}", encoding="utf-8")
        invalid_ir_output = scratch / "invalid-ir-output.json"
        invalid_ir_result = _run_consumer(
            typescript_root,
            malformed_ir_path,
            valid_path,
            "--out",
            str(invalid_ir_output),
        )
        assert invalid_ir_result.returncode != 0
        assert invalid_ir_result.stdout == ""
        assert invalid_ir_result.stderr.startswith("error[INVALID_IR]:")
        assert not invalid_ir_output.exists()

        output_directory = scratch / "existing-output-directory"
        output_directory.mkdir()
        output_failure = _run_consumer(
            typescript_root,
            ir_path,
            valid_path,
            "--out",
            str(output_directory),
        )
        assert output_failure.returncode != 0
        assert output_failure.stdout == ""
        assert output_failure.stderr.startswith("error[OUTPUT_ERROR]:")
        assert output_directory.is_dir()
        assert not list(scratch.glob(f".{output_directory.name}.tmp.*"))

        python_product_values: dict[str, object] = {
            "name": "Python encoded",
            "on_hand": 10,
            "reserved_stock": 5,
            "warehouse": SeedRef(
                "ObjectType",
                "replenishment.warehouse",
                "1.0.0",
                {"name": "WH-PY"},
            ),
            "supplier": SeedRef(
                "ObjectType",
                "replenishment.supplier",
                "1.0.0",
                {"name": "SU-PY"},
            ),
        }
        # 20 - (10 - 5) = 15.
        # 25 - (10 - 5) = 20.
        for target_stock, expected_shortage in ((20, 15), (25, 20)):
            python_product_values["target_stock"] = target_stock
            python_product_payload = encode_payload(
                ir_document,
                "replenishment.product",
                "1.0.0",
                python_product_values,
            )
            python_payload_path = scratch / f"python-encoded-{target_stock}.json"
            python_payload_path.write_text(
                json.dumps(python_product_payload, separators=(",", ":")),
                encoding="utf-8",
            )
            cross_language_result = _run_consumer(typescript_root, ir_path, python_payload_path)
            assert cross_language_result.returncode == 0, cross_language_result.stderr
            assert "product: Python encoded" in cross_language_result.stdout
            assert "on_hand: 10" in cross_language_result.stdout
            assert "reserved_stock: 5" in cross_language_result.stdout
            assert f"target_stock: {target_stock}" in cross_language_result.stdout
            assert f"shortage: {expected_shortage}" in cross_language_result.stdout
