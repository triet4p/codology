"""Typed view of the two-domain fixture manifest.

The manifest is the independent oracle: it owns each domain's identity,
grants, member set, physical layout and expected rows. The consumer and the
core read gates never read it; only the host fixture builder does.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.model.snapshot import DefinitionKey

MANIFEST_PATH = Path(__file__).with_name("manifest.json")
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class TableSpec:
    table: str
    status: str
    submitted_at: str
    key: str
    revision: str
    tenant: str
    scope: str

    def __post_init__(self) -> None:
        for name in (
            self.table,
            self.status,
            self.submitted_at,
            self.key,
            self.revision,
            self.tenant,
            self.scope,
        ):
            if not _IDENTIFIER.fullmatch(name):
                raise ValueError(f"a manifest identifier is not a SQLite identifier: {name!r}")


@dataclass(frozen=True, slots=True)
class LayoutSpec:
    tables: Mapping[str, TableSpec]
    shape_twin: str

    def __post_init__(self) -> None:
        if not _IDENTIFIER.fullmatch(self.shape_twin):
            raise ValueError("the shape-twin table is not a SQLite identifier.")


@dataclass(frozen=True, slots=True)
class MemberSpec:
    key: DefinitionKey
    prefix: str


@dataclass(frozen=True, slots=True)
class RowSpec:
    member: str
    key: str
    status: str
    submitted_at: str
    revision: int
    tenant: str | None = None
    scope: str | None = None


@dataclass(frozen=True, slots=True)
class Expected:
    first_page: tuple[str, ...]
    second_page: tuple[str, ...]
    count: int
    tie_status: str
    tie_page: tuple[str, ...]
    tie_count: int


@dataclass(frozen=True, slots=True)
class DomainSpec:
    name: str
    label: str
    subject: str
    tenant: str
    other_tenant: str
    scope: str
    other_scope: str
    read_permission: str
    child: str
    channel: str
    composition_pin: str
    function_pin: str
    members: tuple[MemberSpec, ...]
    layouts: Mapping[str, LayoutSpec]
    rows: tuple[RowSpec, ...]
    shape_rows: tuple[RowSpec, ...]
    expected: Expected

    def member(self, identity: str) -> MemberSpec:
        for member in self.members:
            if member.key.identity == identity:
                return member
        raise ValueError(f"{identity} is not a declared member of {self.name}.")


@dataclass(frozen=True, slots=True)
class FixtureManifest:
    interface: DefinitionKey
    layouts: tuple[str, ...]
    domains: Mapping[str, DomainSpec]

    def domain(self, name: str) -> DomainSpec:
        try:
            return self.domains[name]
        except KeyError:
            raise ValueError(f"unknown domain: {name}") from None


def cast_mapping(value: object) -> Mapping[str, object]:
    """Return a checked JSON object mapping."""
    if not isinstance(value, dict):
        raise ValueError("a manifest section must be a JSON object.")
    return cast(Mapping[str, object], value)


def _text(value: Mapping[str, object], name: str) -> str:
    raw = value[name]
    if not isinstance(raw, str) or not raw:
        raise ValueError(f"{name} must be a non-empty string.")
    return raw


def _optional_text(value: Mapping[str, object], name: str) -> str | None:
    raw = value.get(name)
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise ValueError(f"{name} must be a non-empty string when present.")
    return raw


def _integer(value: Mapping[str, object], name: str) -> int:
    raw = value[name]
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise ValueError(f"{name} must be an integer.")
    return raw


def _texts(value: Mapping[str, object], name: str) -> tuple[str, ...]:
    raw = value[name]
    if not isinstance(raw, list):
        raise ValueError(f"{name} must be a list of strings.")
    names: list[str] = []
    for item in cast(list[object], raw):
        if not isinstance(item, str):
            raise ValueError(f"{name} must be a list of strings.")
        names.append(item)
    return tuple(names)


def _mappings(value: object, name: str) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, list):
        raise ValueError(f"{name} must be a list of objects.")
    return tuple(cast_mapping(item) for item in cast(list[object], value))


def _key(value: Mapping[str, object], label: str) -> DefinitionKey:
    return DefinitionKey(_text(value, "identity"), _text(value, "version"))


def _row(raw: Mapping[str, object]) -> RowSpec:
    return RowSpec(
        member=_optional_text(raw, "member") or "",
        key=_text(raw, "key"),
        status=_text(raw, "status"),
        submitted_at=_text(raw, "submitted_at"),
        revision=_integer(raw, "revision"),
        tenant=_optional_text(raw, "tenant"),
        scope=_optional_text(raw, "scope"),
    )


def _table(raw: Mapping[str, object]) -> TableSpec:
    return TableSpec(
        table=_text(raw, "table"),
        status=_text(raw, "status"),
        submitted_at=_text(raw, "submitted_at"),
        key=_text(raw, "key"),
        revision=_text(raw, "revision"),
        tenant=_text(raw, "tenant"),
        scope=_text(raw, "scope"),
    )


def _layout(raw: Mapping[str, object]) -> LayoutSpec:
    tables = cast_mapping(raw["tables"])
    return LayoutSpec(
        {identity: _table(cast_mapping(table)) for identity, table in tables.items()},
        _text(raw, "shape_twin"),
    )


def _expected(raw: Mapping[str, object]) -> Expected:
    return Expected(
        first_page=_texts(raw, "first_page"),
        second_page=_texts(raw, "second_page"),
        count=_integer(raw, "count"),
        tie_status=_text(raw, "tie_status"),
        tie_page=_texts(raw, "tie_page"),
        tie_count=_integer(raw, "tie_count"),
    )


def _domain(name: str, raw: Mapping[str, object]) -> DomainSpec:
    layouts = cast_mapping(raw["layouts"])
    members = tuple(
        MemberSpec(_key(member, "member"), _text(member, "prefix"))
        for member in _mappings(raw["members"], "members")
    )
    return DomainSpec(
        name=name,
        label=_text(raw, "label"),
        subject=_text(raw, "subject"),
        tenant=_text(raw, "tenant"),
        other_tenant=_text(raw, "other_tenant"),
        scope=_text(raw, "scope"),
        other_scope=_text(raw, "other_scope"),
        read_permission=_text(raw, "read_permission"),
        child=_text(raw, "child"),
        channel=_text(raw, "channel"),
        composition_pin=_text(raw, "composition_pin"),
        function_pin=_text(raw, "function_pin"),
        members=members,
        layouts={layout: _layout(cast_mapping(value)) for layout, value in layouts.items()},
        rows=tuple(_row(row) for row in _mappings(raw["rows"], "rows")),
        shape_rows=tuple(_row(row) for row in _mappings(raw["shape_rows"], "shape_rows")),
        expected=_expected(cast_mapping(raw["expected"])),
    )


def load_manifest(path: Path = MANIFEST_PATH) -> FixtureManifest:
    """Load and check the checked-in fixture manifest."""
    payload = cast_mapping(json.loads(path.read_text(encoding="utf-8")))
    if payload.get("schema") != "domain-read-fixture/1":
        raise ValueError("unsupported fixture manifest schema.")
    raw_domains = cast_mapping(payload["domains"])
    return FixtureManifest(
        interface=_key(cast_mapping(payload["interface"]), "interface"),
        layouts=_texts(payload, "layouts"),
        domains={name: _domain(name, cast_mapping(raw)) for name, raw in raw_domains.items()},
    )


__all__ = [
    "MANIFEST_PATH",
    "DomainSpec",
    "Expected",
    "FixtureManifest",
    "LayoutSpec",
    "MemberSpec",
    "RowSpec",
    "TableSpec",
    "load_manifest",
]
