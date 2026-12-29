"""Input-resolving JSON Pointers for backend codec error locations.

Backend diagnostics locate an offending field or link by its source-order
position in the checked structural IR input document, never by interpolating
IR `name` scalar values into the pointer.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import cast

from codology.model.structural_ir import InlineValueType, StructuralField, StructuralKey


def _records(raw: object) -> list[Mapping[str, object]]:
    if not isinstance(raw, list):
        return []
    items = cast(list[object], raw)
    return [cast(Mapping[str, object], item) for item in items if isinstance(item, Mapping)]


def _entries(document: Mapping[str, object], section: str) -> list[Mapping[str, object]]:
    return _records(document.get(section))


def canonical_definition_pointer(
    document: Mapping[str, object], owner: StructuralKey
) -> tuple[str, Mapping[str, object]] | None:
    """Return the input pointer and object of one ObjectType or Value definition."""
    for section in ("objectTypes", "values"):
        for index, entry in enumerate(_entries(document, section)):
            if entry.get("identity") == owner.identity and entry.get("version") == owner.version:
                return f"/{section}/{index}", entry
    return None


def canonical_field_pointer(
    document: Mapping[str, object],
    owner: StructuralKey,
    chain: Sequence[StructuralField],
) -> str | None:
    """Build an input-resolving JSON Pointer for one field or nested inline field.

    `chain` runs from a definition's own `fields` through any nested
    `inlineValue` `type/fields`, carrying exact parsed field objects so each
    segment is the source-order index of that `name` in the canonical input.
    """
    location = canonical_definition_pointer(document, owner)
    if location is None or not chain:
        return None
    pointer, definition = location
    raw_fields = definition.get("fields")
    if not isinstance(raw_fields, list):
        return None
    fields_list = cast(list[object], raw_fields)
    records = _records(fields_list)
    if len(records) != len(fields_list):
        return None
    segments: list[str] = pointer.split("/")[1:] + ["fields"]
    for position, field in enumerate(chain):
        match = next(
            (index for index, entry in enumerate(records) if entry.get("name") == field.name),
            None,
        )
        if match is None:
            return None
        segments.append(str(match))
        if position + 1 < len(chain):
            if not isinstance(field.type, InlineValueType):
                return None
            raw_nested = records[match].get("type")
            if not isinstance(raw_nested, Mapping):
                return None
            nested = cast(Mapping[str, object], raw_nested)
            raw_nested_fields = nested.get("fields")
            if not isinstance(raw_nested_fields, list):
                return None
            nested_list = cast(list[object], raw_nested_fields)
            segments.extend(["type", "fields"])
            records = _records(nested_list)
            if len(records) != len(nested_list):
                return None
    return "/" + "/".join(segments)


def canonical_link_pointer(
    document: Mapping[str, object], owner: StructuralKey, name: str
) -> str | None:
    """Build an input-resolving JSON Pointer for one declared Link."""
    location = canonical_definition_pointer(document, owner)
    if location is None:
        return None
    pointer, definition = location
    raw_links = definition.get("links")
    if not isinstance(raw_links, list):
        return None
    records = _records(cast(list[object], raw_links))
    match = next((index for index, entry in enumerate(records) if entry.get("name") == name), None)
    return None if match is None else f"{pointer}/links/{match}"


__all__ = ["canonical_definition_pointer", "canonical_field_pointer", "canonical_link_pointer"]
