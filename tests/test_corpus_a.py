"""Contract tests for the frozen replenishment corpus bundle."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest

from codology import __version__
from codology.model.wire_seed import (
    BadInt64Value,
    MissingRequired,
    RefMismatch,
    SeedRef,
    WireSeedError,
    decode_payload,
)

_ROOT = Path(__file__).resolve().parents[1]
_CORPUS = _ROOT / "conformance" / "corpus-a"
_IR_SHA256 = "171c67af7b3b1aa885d37201836c7b55b4e02c9a5c163fe629a7ba281980525d"


def _read_json(path: Path) -> dict[str, object]:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _mapping(value: object) -> Mapping[str, object]:
    assert isinstance(value, Mapping)
    return cast(Mapping[str, object], value)


def _samples(manifest: Mapping[str, object]) -> list[Mapping[str, object]]:
    value = manifest["samples"]
    assert isinstance(value, list)
    samples = cast(list[object], value)
    return [_mapping(sample) for sample in samples]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sample_paths(manifest: Mapping[str, object]) -> list[str]:
    ir = _mapping(manifest["ir"])
    paths = [ir["file"]]
    paths.extend(sample["file"] for sample in _samples(manifest))
    assert all(isinstance(path, str) for path in paths)
    return cast(list[str], paths)


def test_manifest_pins_axes_tool_and_frozen_ir() -> None:
    manifest = _read_json(_CORPUS / "manifest.json")
    assert manifest["corpus"] == "codology.corpus-a/1"

    axes = _mapping(manifest["axes"])
    assert axes["irFormat"] == "codology.ir.minimal/1"
    assert axes["wireFormat"] == "codology.wire.seed/1"
    assert axes["definitions"] == [
        {"identity": "replenishment.product", "version": "1.0.0"},
        {"identity": "replenishment.warehouse", "version": "1.0.0"},
        {"identity": "replenishment.supplier", "version": "1.0.0"},
    ]

    tool = _mapping(manifest["tool"])
    assert tool["version"] == __version__
    assert tool["canonicalSha256"] == _IR_SHA256

    ir = _mapping(manifest["ir"])
    assert ir["sha256"] == _IR_SHA256
    ir_doc = _read_json(_CORPUS / cast(str, ir["file"]))
    assert ir_doc["irFormat"] == axes["irFormat"]


def test_manifest_hashes_and_exactly_covers_corpus_files() -> None:
    manifest = _read_json(_CORPUS / "manifest.json")
    listed_paths = _sample_paths(manifest)
    assert len(listed_paths) == len(set(listed_paths))

    ir = _mapping(manifest["ir"])
    expected_hashes: dict[str, object] = {cast(str, ir["file"]): ir["sha256"]}
    for sample in _samples(manifest):
        expected_hashes[cast(str, sample["file"])] = sample["sha256"]
    for relative_path in listed_paths:
        expected_sha256 = expected_hashes[relative_path]
        assert isinstance(expected_sha256, str)
        assert _sha256(_CORPUS / relative_path) == expected_sha256

    actual_paths = {
        path.relative_to(_CORPUS).as_posix()
        for directory in (_CORPUS / "ir", _CORPUS / "payloads")
        for path in directory.rglob("*")
        if path.is_file()
    }
    assert set(listed_paths) == actual_paths

    source = _mapping(manifest["source"])
    source_path = source["path"]
    source_sha256 = source["sha256"]
    assert isinstance(source_path, str)
    assert isinstance(source_sha256, str)
    assert _sha256(_ROOT / source_path) == source_sha256


def test_valid_payloads_decode_to_handwritten_expectations() -> None:
    manifest = _read_json(_CORPUS / "manifest.json")
    ir_file = cast(str, _mapping(manifest["ir"])["file"])
    ir_doc = _read_json(_CORPUS / ir_file)
    valid_samples = [sample for sample in _samples(manifest) if sample["kind"] == "valid"]
    assert {sample["file"] for sample in valid_samples} == {
        "payloads/valid-product.json",
        "payloads/valid-product-bounds.json",
    }

    for sample in valid_samples:
        payload = _read_json(_CORPUS / cast(str, sample["file"]))
        decoded = decode_payload(ir_doc, payload)
        expected = _mapping(sample["expected"])
        assert decoded.identity == "replenishment.product"
        assert decoded.version == "1.0.0"
        for name in ("on_hand", "reserved_stock", "target_stock"):
            assert decoded.values[name] == expected[name]

        expected_refs = _mapping(expected["refs"])
        for name in ("warehouse", "supplier"):
            expected_ref = _mapping(expected_refs[name])
            actual_ref = decoded.values[name]
            assert isinstance(actual_ref, SeedRef)
            assert actual_ref.kind == expected_ref["kind"]
            assert actual_ref.identity == expected_ref["identity"]
            assert actual_ref.version == expected_ref["version"]
            assert dict(actual_ref.key) == expected_ref["key"]


def test_error_payloads_raise_expected_wire_error_at_expected_path() -> None:
    manifest = _read_json(_CORPUS / "manifest.json")
    ir_file = cast(str, _mapping(manifest["ir"])["file"])
    ir_doc = _read_json(_CORPUS / ir_file)
    error_types: dict[str, type[WireSeedError]] = {
        "BadInt64Value": BadInt64Value,
        "MissingRequired": MissingRequired,
        "RefMismatch": RefMismatch,
    }
    error_samples = [sample for sample in _samples(manifest) if sample["kind"] == "error"]
    expected_errors = {
        "payloads/error-wrong-kind-ref.json": ("RefMismatch", "fields.warehouse"),
        "payloads/error-wrong-version-ref.json": ("RefMismatch", "fields.supplier"),
        "payloads/error-overflow.json": ("BadInt64Value", "fields.on_hand"),
        "payloads/error-missing-link.json": ("MissingRequired", "fields.supplier"),
    }
    assert {sample["file"] for sample in error_samples} == set(expected_errors)

    for sample in error_samples:
        payload = _read_json(_CORPUS / cast(str, sample["file"]))
        expected = _mapping(sample["expected"])
        error_name = expected["error"]
        error_path = expected["at"]
        assert isinstance(error_name, str)
        assert isinstance(error_path, str)
        assert (error_name, error_path) == expected_errors[cast(str, sample["file"])]
        with pytest.raises(error_types[error_name]) as raised:
            decode_payload(ir_doc, payload)
        assert type(raised.value).__name__ == error_name
        assert raised.value.path == error_path


def test_every_payload_declares_manifest_wire_format() -> None:
    manifest = _read_json(_CORPUS / "manifest.json")
    wire_format = _mapping(manifest["axes"])["wireFormat"]
    for sample in _samples(manifest):
        payload = _read_json(_CORPUS / cast(str, sample["file"]))
        assert payload["wireFormat"] == wire_format
