"""Canonical UTF-8 JSON encoding for the minimal IR document.

The pinned digest guards the byte-level contract for the replenishment slice in
``examples/replenishment/model.py``; the encoding rules live in
``codology.model.ir.canonical_ir_bytes`` and
``docs/dev/minimal-ir-specification.md``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import replace
from typing import cast

import pytest

from codology import DefinitionKey, ModuleDeclarations, link, load
from codology.model.ir import IrError, IrNonCanonicalValue, canonical_ir_bytes, project_ir
from codology.model.linking import LinkedDeclarations
from examples.replenishment import model as replenishment

_PRODUCT_KEY = DefinitionKey("replenishment.product", "1.0.0")
_PINNED_REPLENISHMENT_SHA256 = "171c67af7b3b1aa885d37201836c7b55b4e02c9a5c163fe629a7ba281980525d"

# Exact structural key vocabulary of the replenishment IR slice; any extra key
# would introduce build or environment metadata into the canonical bytes.
_EXPECTED_KEYS = frozenset(
    {
        "cardinality",
        "compositions",
        "contract",
        "exported",
        "exports",
        "fieldSpecs",
        "fields",
        "identity",
        "implements",
        "interfaces",
        "irFormat",
        "kind",
        "links",
        "logicalType",
        "members",
        "modules",
        "name",
        "navigable",
        "nullable",
        "objectTypes",
        "owner",
        "required",
        "target",
        "version",
        "visibility",
    }
)
_PROVENANCE_KEYS = frozenset(
    {
        "author",
        "build",
        "builtAt",
        "buildTime",
        "createdAt",
        "absolutePath",
        "filePath",
        "generatedAt",
        "host",
        "hostname",
        "machine",
        "path",
        "provenance",
        "sourceFile",
        "timestamp",
        "toolVersion",
        "user",
    }
)


def _mapping(value: object) -> dict[str, object]:
    return cast(dict[str, object], value)


def _sequence(value: object) -> list[object]:
    return cast(list[object], value)


def _canonical_replenishment() -> bytes:
    return canonical_ir_bytes(project_ir(replenishment.link_model(), [_PRODUCT_KEY]))


def _reordered_linked() -> LinkedDeclarations:
    reversed_group = ModuleDeclarations(
        replenishment.Replenishment, tuple(reversed(replenishment.DEFINITIONS))
    )
    reversed_linked = link(load(reversed_group))
    reversed_items = replace(
        reversed_linked, all_definitions=tuple(reversed(reversed_linked.all_definitions))
    )
    return replace(reversed_items, references=tuple(reversed(reversed_items.references)))


def _collect_keys(value: object, into: set[str]) -> None:
    if isinstance(value, dict):
        for key, child in cast(dict[str, object], value).items():
            into.add(key)
            _collect_keys(child, into)
    elif isinstance(value, list):
        for child in cast(list[object], value):
            _collect_keys(child, into)


def _assert_keys_sorted(value: object) -> None:
    if isinstance(value, dict):
        mapping = cast(dict[str, object], value)
        assert list(mapping) == sorted(mapping)
        for child in mapping.values():
            _assert_keys_sorted(child)
    elif isinstance(value, list):
        for child in cast(list[object], value):
            _assert_keys_sorted(child)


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
        assert len(left_list) == len(right_list)
        paths = set()
        for index, (before_item, after_item) in enumerate(zip(left_list, right_list, strict=True)):
            paths |= _changed_paths(before_item, after_item, (*prefix, index))
        return paths
    return set() if left == right else {prefix}


def _diff_span(left: str, right: str) -> tuple[int, int, int]:
    """Return the minimal divergent span as (start, left_end, right_end)."""
    limit = min(len(left), len(right))
    start = 0
    while start < limit and left[start] == right[start]:
        start += 1
    suffix = 0
    while suffix < limit - start and left[len(left) - 1 - suffix] == right[len(right) - 1 - suffix]:
        suffix += 1
    return start, len(left) - suffix, len(right) - suffix


def test_c1_reordered_inputs_produce_identical_pinned_canonical_bytes() -> None:
    baseline = _canonical_replenishment()
    reordered = _reordered_linked()

    assert canonical_ir_bytes(project_ir(reordered, [_PRODUCT_KEY])) == baseline
    assert canonical_ir_bytes(project_ir(reordered, [_PRODUCT_KEY, _PRODUCT_KEY])) == baseline

    # Object key order in the document mapping is meaningless for canonical bytes.
    document = project_ir(reordered, [_PRODUCT_KEY])
    product = _mapping(_sequence(document["objectTypes"])[0])
    reversed_object = dict(reversed(list(product.items())))
    shuffled = dict(reversed(list(document.items())))
    shuffled["objectTypes"] = [reversed_object, *_sequence(document["objectTypes"])[1:]]
    assert canonical_ir_bytes(shuffled) == baseline

    assert hashlib.sha256(baseline).hexdigest() == _PINNED_REPLENISHMENT_SHA256


def test_c2_canonical_bytes_carry_no_path_timestamp_or_provenance() -> None:
    raw = _canonical_replenishment()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert not raw.endswith(b"\n")
    assert b": " not in raw
    assert b", " not in raw

    text = raw.decode("utf-8")
    assert not re.search(r"(?:[A-Za-z]:[/\\]|/home/|/Users/|file://)", text)
    assert not re.search(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", text)

    decoded = json.loads(text)
    keys: set[str] = set()
    _collect_keys(decoded, keys)
    assert not (keys & _PROVENANCE_KEYS)
    assert keys == _EXPECTED_KEYS
    _assert_keys_sorted(decoded)


def test_c3_single_version_fact_change_moves_only_that_literal() -> None:
    document = project_ir(replenishment.link_model(), [_PRODUCT_KEY])
    changed = copy.deepcopy(document)
    _mapping(_sequence(changed["objectTypes"])[0])["version"] = "1.1.0"

    before = canonical_ir_bytes(document).decode("utf-8")
    after = canonical_ir_bytes(changed).decode("utf-8")
    assert before != after
    assert _changed_paths(document, changed) == {("objectTypes", 0, "version")}

    start, left_end, right_end = _diff_span(before, after)
    version_prefix = '"version":"1.'
    version_suffix = '.0"'
    assert before[start - len(version_prefix) : left_end + len(version_suffix)] == (
        '"version":"1.0.0"'
    )
    assert after[start - len(version_prefix) : right_end + len(version_suffix)] == (
        '"version":"1.1.0"'
    )


def test_c3_tampered_logical_type_changes_only_target_stock_fact() -> None:
    linked = replenishment.link_model()
    product_definition = next(
        item.definition
        for item in linked.all_definitions
        if item.definition.identity == _PRODUCT_KEY.identity
    )
    tampered_linked = replace(
        linked,
        all_definitions=tuple(
            replace(item, hints={**item.hints, "target_stock": str})
            if item.definition is product_definition
            else item
            for item in linked.all_definitions
        ),
    )
    baseline = project_ir(linked, [_PRODUCT_KEY])
    tampered = project_ir(tampered_linked, [_PRODUCT_KEY])

    fields = _sequence(_mapping(_sequence(baseline["objectTypes"])[0])["fields"])
    target_stock_index = next(
        index for index, entry in enumerate(fields) if _mapping(entry)["name"] == "target_stock"
    )
    assert _changed_paths(baseline, tampered) == {
        ("objectTypes", 0, "fields", target_stock_index, "logicalType")
    }

    before = canonical_ir_bytes(baseline).decode("utf-8")
    after = canonical_ir_bytes(tampered).decode("utf-8")
    start, left_end, right_end = _diff_span(before, after)
    field_prefix = '{"logicalType":"'
    field_suffix = '","name":"target_stock"}'
    assert before[start - len(field_prefix) : left_end + len(field_suffix)] == (
        '{"logicalType":"int","name":"target_stock"}'
    )
    assert after[start - len(field_prefix) : right_end + len(field_suffix)] == (
        '{"logicalType":"str","name":"target_stock"}'
    )


@pytest.mark.parametrize(
    ("document", "expected_path"),
    [
        ({"objectTypes": [{"version": 1.0}]}, "$.objectTypes[0].version"),
        ({"modules": [{1: "unexpected"}]}, "$.modules[0][1]"),
        ({"objectTypes": [{"name": b"Product"}]}, "$.objectTypes[0].name"),
        ({"exports": {"product", "warehouse"}}, "$.exports"),
        ({"modules": ()}, "$.modules"),
        ({"owner": object()}, "$.owner"),
        (cast(dict[str, object], {3: "unexpected"}), "$[3]"),
    ],
)
def test_c4_non_json_native_values_fail_closed_with_path(
    document: dict[str, object], expected_path: str
) -> None:
    with pytest.raises(IrNonCanonicalValue) as raised:
        canonical_ir_bytes(document)
    assert isinstance(raised.value, IrError)
    assert raised.value.path == expected_path
    assert expected_path in str(raised.value)


def test_c5_round_trip_preserves_document_and_encodes_unicode_as_utf8() -> None:
    document = project_ir(replenishment.link_model(), [_PRODUCT_KEY])
    raw = canonical_ir_bytes(document)
    assert json.loads(raw) == document

    unicode_doc = copy.deepcopy(document)
    label = "tồn kho"
    unicode_product = _mapping(_sequence(unicode_doc["objectTypes"])[0])
    _mapping(_sequence(unicode_product["fields"])[0])["name"] = label
    unicode_raw = canonical_ir_bytes(unicode_doc)
    assert json.loads(unicode_raw) == unicode_doc
    assert label.encode("utf-8") in unicode_raw
    assert b"\\u" not in unicode_raw
    assert not unicode_raw.startswith(b"\xef\xbb\xbf")

    native = {"b": True, "i": 42, "n": None, "s": "x", "arr": [1, "a"]}
    native_raw = canonical_ir_bytes(native)
    assert native_raw == b'{"arr":[1,"a"],"b":true,"i":42,"n":null,"s":"x"}'
    assert json.loads(native_raw) == native
