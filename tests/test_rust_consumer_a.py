from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path
from typing import cast

from codology.model.wire_seed import SeedRef, encode_payload

ROOT = Path(__file__).resolve().parents[1]
CORPUS_MANIFEST_SHA256 = "a75be1a6dcaa31cc5bd469664ff5faaf1727b02ac1bf3016d43e0cce9e54595c"


def test_rust_consumer_bundle_is_pinned_to_corpus_a() -> None:
    bundle_path = ROOT / "conformance" / "rust-consumer-a" / "manifest.json"
    bundle = cast(dict[str, object], json.loads(bundle_path.read_text(encoding="utf-8")))

    files = cast(list[dict[str, str]], bundle["files"])
    file_paths = {entry["path"] for entry in files}
    required_files = {
        "src/codology/author/rust_domain_gen.py",
        "native/rust/Cargo.lock",
        "native/rust/Cargo.toml",
        "native/rust/consumer/Cargo.toml",
        "native/rust/consumer/src/main.rs",
        "native/rust/consumer/tests/consumer.rs",
        "native/rust/generated/replenishment-domain/Cargo.toml",
        "native/rust/generated/replenishment-domain/src/lib.rs",
        "native/rust/ir/Cargo.toml",
        "native/rust/ir/src/lib.rs",
        "native/rust/rust-toolchain.toml",
        "native/rust/wire/Cargo.toml",
        "native/rust/wire/src/lib.rs",
        "native/rust/wire/src/tests.rs",
        "conformance/corpus-a/manifest.json",
        "conformance/corpus-a/ir/replenishment.ir.json",
        "conformance/corpus-a/payloads/valid-product.json",
        "conformance/corpus-a/payloads/error-wrong-kind-ref.json",
        "conformance/corpus-a/payloads/valid-product-bounds.json",
        "conformance/corpus-a/payloads/error-wrong-version-ref.json",
        "conformance/corpus-a/payloads/error-overflow.json",
        "conformance/corpus-a/payloads/error-missing-link.json",
        "conformance/ir-minimal/samples/variant/warehouse-v1.1.0.ir.json",
    }
    assert required_files <= file_paths
    for entry in files:
        path = ROOT / entry["path"]
        assert path.is_file()
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]

    toolchain = tomllib.loads(
        (ROOT / "native" / "rust" / "rust-toolchain.toml").read_text(encoding="utf-8")
    )
    bundle_toolchain = cast(dict[str, str], bundle["toolchain"])
    assert bundle_toolchain["channel"] == toolchain["toolchain"]["channel"]

    generator = cast(dict[str, str], bundle["generator"])
    assert generator == {
        "module": "codology.author.rust_domain_gen",
        "path": "src/codology/author/rust_domain_gen.py",
        "version": "0.1.0",
    }
    assert bundle["options"] == "none (generator defaults)"

    lock = tomllib.loads((ROOT / "native" / "rust" / "Cargo.lock").read_text(encoding="utf-8"))
    packages = cast(list[dict[str, str]], lock["package"])
    versions = {package["name"]: package["version"] for package in packages}
    expected_packages = {
        "codology-ir",
        "codology-wire",
        "replenishment-domain",
        "replenishment-consumer",
    }
    assert expected_packages <= set(versions)
    assert bundle["dependencies"] == {
        "serde": versions["serde"],
        "serde_json": versions["serde_json"],
    }

    corpus = cast(dict[str, object], bundle["corpus"])
    corpus_manifest = cast(dict[str, str], corpus["manifest"])
    assert corpus_manifest == {
        "path": "conformance/corpus-a/manifest.json",
        "sha256": CORPUS_MANIFEST_SHA256,
    }
    assert corpus["id"] == "codology.corpus-a/1"
    assert corpus["irFormat"] == "codology.ir.minimal/1"
    assert corpus["wireFormat"] == "codology.wire.seed/1"


def test_python_encoded_payload_runs_through_rust_consumer() -> None:
    ir_path = ROOT / "conformance" / "corpus-a" / "ir" / "replenishment.ir.json"
    ir_doc = cast(dict[str, object], json.loads(ir_path.read_text(encoding="utf-8")))
    payload = encode_payload(
        ir_doc,
        "replenishment.product",
        "1.0.0",
        {
            "name": "CrossLang",
            "on_hand": 42,
            "reserved_stock": 2,
            "target_stock": 50,
            "warehouse": SeedRef(
                kind="ObjectType",
                identity="replenishment.warehouse",
                version="1.0.0",
                key={"name": "WH-02"},
            ),
            "supplier": SeedRef(
                kind="ObjectType",
                identity="replenishment.supplier",
                version="1.0.0",
                key={"name": "SU-02"},
            ),
        },
    )
    scratch_root = ROOT / ".tmp"
    scratch_root.mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="rust-consumer-a-", dir=scratch_root))
    try:
        payload_path = scratch / "python-product.json"
        output_path = scratch / "rust-product.json"
        payload_path.write_text(json.dumps(payload), encoding="utf-8")
        command = [
            "cargo",
            "run",
            "--quiet",
            "--manifest-path",
            "native/rust/Cargo.toml",
            "-p",
            "replenishment-consumer",
            "--bin",
            "replenishment-consumer",
            "--",
            "--ir",
            str(ir_path),
            "--payload",
            str(payload_path),
            "--out",
            str(output_path),
        ]

        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)

        # 50 - (42 - 2) = 10.
        assert result.returncode == 0, result.stderr
        assert "shortage: 10" in result.stdout
        assert json.loads(output_path.read_text(encoding="utf-8")) == payload
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
