from __future__ import annotations

import hashlib
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORPUS_MANIFEST_SHA256 = "a75be1a6dcaa31cc5bd469664ff5faaf1727b02ac1bf3016d43e0cce9e54595c"


def test_rust_workspace_is_pinned_and_linked_to_corpus() -> None:
    workspace_path = ROOT / "native" / "rust" / "Cargo.toml"
    toolchain_path = ROOT / "native" / "rust" / "rust-toolchain.toml"
    lock_path = ROOT / "native" / "rust" / "Cargo.lock"

    assert workspace_path.is_file()
    assert toolchain_path.is_file()
    assert "1.100.0" in toolchain_path.read_text(encoding="utf-8")

    workspace = tomllib.loads(workspace_path.read_text(encoding="utf-8"))
    assert workspace["workspace"]["members"] == [
        "ir",
        "wire",
        "generated/replenishment-domain",
        "consumer",
    ]

    assert lock_path.is_file(), "run cargo build or cargo test to generate the lockfile"
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    locked_packages = {package["name"] for package in lock["package"]}
    assert {"codology-ir", "codology-wire", "replenishment-domain", "serde_json"} <= locked_packages

    manifest = ROOT / "conformance" / "corpus-a" / "manifest.json"
    actual_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert actual_digest == CORPUS_MANIFEST_SHA256
