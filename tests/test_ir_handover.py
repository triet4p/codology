"""Checks for the durable minimal-IR handover fixture set.

Expected facts are transcribed by hand from the authoring declarations and the
oracle specification; no reader implementation is exercised here.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import cast

import pytest

from codology import DefinitionKey
from codology.model.ir import canonical_ir_bytes, project_ir
from examples.replenishment import model as replenishment

_HANDOVER_DIR = Path(__file__).resolve().parent.parent / "conformance" / "ir-minimal"
_MANIFEST = _HANDOVER_DIR / "expected.json"
_IR_FORMAT = "codology.ir.minimal/1"
_MANIFEST_FORMAT = "codology.ir-minimal-handover/1"
_REPLENISHMENT_SHA256 = "171c67af7b3b1aa885d37201836c7b55b4e02c9a5c163fe629a7ba281980525d"
_PRODUCT_KEY = DefinitionKey("replenishment.product", "1.0.0")
_PATH_SEGMENT = re.compile(r"\.([^.\[\]]+)|\[(\d+)\]")
_ERROR_GROUPS = frozenset(
    {
        "unsupported-format",
        "duplicate-identity",
        "missing-target",
        "wrong-kind",
        "missing-required-fact",
    }
)
# Hand-written from examples/replenishment/model.py and minimal-IR spec §5.1.
_DECLARED_PRODUCT_FIELDS: list[dict[str, object]] = [
    {"name": "name", "logicalType": "str"},
    {"name": "on_hand", "logicalType": "int"},
    {"name": "reserved_stock", "logicalType": "int"},
    {"name": "target_stock", "logicalType": "int"},
]


def _map(value: object) -> dict[str, object]:
    return cast(dict[str, object], value)


def _seq(value: object) -> list[object]:
    return cast(list[object], value)


def _manifest() -> dict[str, object]:
    return _map(json.loads(_MANIFEST.read_text(encoding="utf-8")))


def _entries() -> list[dict[str, object]]:
    return cast(list[dict[str, object]], _seq(_manifest()["samples"]))


def _entry(category: str) -> dict[str, object]:
    matches = [entry for entry in _entries() if entry["category"] == category]
    assert len(matches) == 1
    return matches[0]


def _sample_path(entry: dict[str, object]) -> Path:
    return _HANDOVER_DIR / cast(str, entry["path"])


def _document(entry: dict[str, object]) -> dict[str, object]:
    return _map(json.loads(_sample_path(entry).read_text(encoding="utf-8")))


def _segments(path: str) -> tuple[str | int, ...]:
    assert path.startswith("$")
    return tuple(name or int(index) for name, index in _PATH_SEGMENT.findall(path[1:]))


def _resolve(document: object, path: str) -> object:
    current = document
    for segment in _segments(path):
        current = _map(current)[segment] if isinstance(segment, str) else _seq(current)[segment]
    return current


def _changed_paths(
    left: object, right: object, prefix: tuple[str | int, ...] = ()
) -> set[tuple[str | int, ...]]:
    if isinstance(left, dict) and isinstance(right, dict):
        left_map, right_map = cast(dict[str, object], left), cast(dict[str, object], right)
        assert left_map.keys() == right_map.keys()
        paths: set[tuple[str | int, ...]] = set()
        for key in left_map:
            paths |= _changed_paths(left_map[key], right_map[key], (*prefix, key))
        return paths
    if isinstance(left, list) and isinstance(right, list):
        left_list, right_list = cast(list[object], left), cast(list[object], right)
        paths = set()
        for index in range(max(len(left_list), len(right_list))):
            if index >= len(left_list) or index >= len(right_list):
                paths.add((*prefix, index))
            else:
                paths |= _changed_paths(left_list[index], right_list[index], (*prefix, index))
        return paths
    return set() if left == right else {prefix}


def _product(document: dict[str, object]) -> dict[str, object]:
    matches = [
        _map(item)
        for item in _seq(document["objectTypes"])
        if _map(item)["identity"] == "replenishment.product" and _map(item)["version"] == "1.0.0"
    ]
    assert len(matches) == 1
    return matches[0]


def _error_entries() -> dict[str, dict[str, object]]:
    errors = {
        cast(str, _map(entry["error"])["group"]): entry
        for entry in _entries()
        if entry["category"] == "error"
    }
    assert set(errors) == _ERROR_GROUPS
    return errors


def test_manifest_pins_identity_and_exact_sample_coverage() -> None:
    manifest = _manifest()
    assert manifest["handoverFormat"] == _MANIFEST_FORMAT
    assert manifest["irFormat"] == _IR_FORMAT

    entries = _entries()
    paths = [cast(str, entry["path"]) for entry in entries]
    assert len(paths) == len(set(paths))
    present = sorted(
        path.relative_to(_HANDOVER_DIR).as_posix()
        for path in (_HANDOVER_DIR / "samples").rglob("*.json")
    )
    assert sorted(paths) == present
    assert sum(entry["category"] == "valid" for entry in entries) == 1
    assert sum(entry["category"] == "valid-variant" for entry in entries) == 1
    assert sum(entry["category"] == "error" for entry in entries) == 5

    for entry in entries:
        raw = _sample_path(entry).read_bytes()
        assert re.fullmatch(r"[0-9a-f]{64}", cast(str, entry["sha256"]))
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"]
    assert _entry("valid")["sha256"] == _REPLENISHMENT_SHA256


@pytest.mark.parametrize("category", ["valid", "valid-variant"])
def test_valid_samples_are_canonical_stable(category: str) -> None:
    entry = _entry(category)
    raw = _sample_path(entry).read_bytes()
    document = _map(json.loads(raw))
    assert entry["irFormat"] == _IR_FORMAT
    assert document["irFormat"] == _IR_FORMAT
    assert canonical_ir_bytes(document) == raw
    if category == "valid":
        expected = project_ir(replenishment.link_model(), [_PRODUCT_KEY])
        assert raw == canonical_ir_bytes(expected)


@pytest.mark.parametrize("category", ["valid", "valid-variant"])
def test_observations_match_valid_document_facts(category: str) -> None:
    entry = _entry(category)
    document = _document(entry)
    observations = _map(entry["observations"])
    product = _product(document)
    root = _map(observations["root"])

    assert (product["identity"], product["version"], product["kind"]) == (
        root["identity"],
        root["version"],
        root["kind"],
    )
    assert product["owner"] == observations["owner"]
    assert product["exported"] == observations["exported"]
    assert observations["fields"] == _DECLARED_PRODUCT_FIELDS
    assert _seq(product["fields"]) == _seq(observations["fields"])
    assert _seq(product["links"]) == _seq(observations["links"])
    links = _seq(product["links"])
    assert len(links) == 2
    assert {cast(str, _map(link)["name"]) for link in links} == {"supplier", "warehouse"}
    for link in links:
        entry_link = _map(link)
        assert entry_link["cardinality"] == "one"
        assert entry_link["required"] is True
        assert entry_link["navigable"] is True
        assert entry_link["visibility"] == "exported"
        assert _map(entry_link["target"])["kind"] == "ObjectType"


def test_variant_changes_exactly_one_declared_fact() -> None:
    baseline_entry, variant_entry = _entry("valid"), _entry("valid-variant")
    baseline, variant = _document(baseline_entry), _document(variant_entry)
    diff = _map(variant_entry["diff"])
    assert diff["fact"] == "Warehouse revision"
    assert diff["from"] == "1.0.0"
    assert diff["to"] == "1.1.0"

    expected_locations = {_segments(cast(str, location)) for location in _seq(diff["locations"])}
    assert _changed_paths(baseline, variant) == expected_locations
    for location in _seq(diff["locations"]):
        assert _resolve(baseline, cast(str, location)) == diff["from"]
        assert _resolve(variant, cast(str, location)) == diff["to"]

    baseline_obs, variant_obs = (
        _map(baseline_entry["observations"]),
        _map(variant_entry["observations"]),
    )
    assert _changed_paths(baseline_obs, variant_obs) == {("links", 1, "target", "version")}


def test_error_samples_pin_stable_groups_and_locations() -> None:
    baseline_raw = _sample_path(_entry("valid")).read_bytes()
    for group, entry in _error_entries().items():
        assert entry["provenance"] == "hand-written"
        assert entry["irFormat"] == _resolve(_document(entry), "$.irFormat")
        assert entry["irFormat"] == _IR_FORMAT or group == "unsupported-format"
        error = _map(entry["error"])
        assert error["group"] == group
        assert isinstance(error["location"], str)
        assert "message" not in error
        _resolve(_document(entry), error["location"])
        assert _sample_path(entry).read_bytes() != baseline_raw


def test_error_samples_expose_stated_defects() -> None:
    errors = _error_entries()
    baseline = _document(_entry("valid"))

    unsupported = errors["unsupported-format"]
    error = _map(unsupported["error"])
    document = _document(unsupported)
    assert _resolve(document, cast(str, error["location"])) == error["actual"]
    assert error["actual"] != _IR_FORMAT
    assert _changed_paths(baseline, document) == {("irFormat",)}

    duplicate = errors["duplicate-identity"]
    error = _map(duplicate["error"])
    document = _document(duplicate)
    duplicate_object = _map(_resolve(document, cast(str, error["location"]).rsplit(".", 1)[0]))
    duplicate_key = (duplicate_object["identity"], duplicate_object["version"])
    assert duplicate_key == (error["identity"], error["version"])
    assert (
        sum(
            (_map(obj)["identity"], _map(obj)["version"]) == duplicate_key
            for obj in _seq(document["objectTypes"])
        )
        == 2
    )
    assert _changed_paths(baseline, document) == {("objectTypes", 3)}

    missing = errors["missing-target"]
    error = _map(missing["error"])
    document = _document(missing)
    target = _map(_resolve(document, cast(str, error["location"])))
    target_key = (target["identity"], target["version"])
    assert target_key == (error["identity"], error["version"])
    defined = {
        (_map(obj)["identity"], _map(obj)["version"])
        for section in ("objectTypes", "interfaces", "compositions")
        for obj in _seq(document[section])
    }
    assert target_key not in defined
    assert _changed_paths(baseline, document) == {
        ("compositions", 0, "members", 1),
        ("modules", 0, "exports", 4),
        ("objectTypes", 2),
    }

    wrong = errors["wrong-kind"]
    error = _map(wrong["error"])
    document = _document(wrong)
    target = _map(_resolve(document, cast(str, error["location"]).rsplit(".", 1)[0]))
    assert (target["identity"], target["version"]) == (error["identity"], error["version"])
    assert _resolve(document, cast(str, error["location"])) == error["actual"]
    assert error["actual"] != error["expected"]
    definitions = [
        _map(obj)
        for obj in _seq(document["objectTypes"])
        if _map(obj)["identity"] == error["identity"] and _map(obj)["version"] == error["version"]
    ]
    assert len(definitions) == 1
    assert definitions[0]["kind"] == error["expected"]
    assert _changed_paths(baseline, document) == {("objectTypes", 0, "links", 1, "target", "kind")}

    missing_fact = errors["missing-required-fact"]
    error = _map(missing_fact["error"])
    document = _document(missing_fact)
    fields = _seq(_resolve(document, cast(str, error["location"])))
    names = {cast(str, _map(field)["name"]) for field in fields}
    assert error["missingFact"] not in names
    assert _DECLARED_PRODUCT_FIELDS[-1]["name"] == error["missingFact"]
    assert _changed_paths(baseline, document) == {("objectTypes", 0, "fields", 3)}
