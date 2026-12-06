"""Shared fixture helpers for the governed queue-read matrix.

These helpers only operate on run-owned fixtures and on the independent oracle
data passed to them. They never choose an expected result for a case.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from codology import DefinitionKey
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.model.read_manifest import PinnedReadManifest
from codology.model.snapshot import SnapshotEntry
from codology.read.query import QueryPage
from codology.read.set_read_contract import AdmittedSetRead
from conformance.queue_read_evidence import LabRoles, StateSnapshot
from examples.domain_read.fixture import QueueFixture

CASES: tuple[str, ...] = (
    "author_snapshot",
    "pin_inspect_evolution",
    "global_inbox",
    "continuation_live",
    "function_and_ref",
    "two_domain_layout",
)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(slots=True)
class Entry:
    """One built domain/layout fixture and its run-owned support."""

    fixture: QueueFixture
    spec: Mapping[str, object]
    state: StateSnapshot
    roles: LabRoles
    root: Path
    document: Mapping[str, object]


def check(condition: bool, label: str) -> None:
    """Turn a failed case observation into a named failure."""
    if not condition:
        raise AssertionError(label)


def sql_name(value: object) -> str:
    """Accept only simple fixture identifiers in generated SQL."""
    name = cast(str, value)
    check(_IDENTIFIER.fullmatch(name) is not None, "unsafe SQL name")
    return name


def member_keys(spec: Mapping[str, object]) -> tuple[DefinitionKey, ...]:
    """Read exact member keys from the independent fixture data."""
    return tuple(
        DefinitionKey(cast(str, item["identity"]), cast(str, item["version"]))
        for item in cast(list[Mapping[str, object]], spec["members"])
    )


def edges(entry: SnapshotEntry, field: str) -> tuple[tuple[str, str], ...]:
    """Read one exact published edge field without its Python class identity."""
    return tuple(
        (cast(str, item.target_identity), cast(str, item.target_version))
        for item in entry.dependencies
        if item.field == field
    )


def trace(fixture: QueueFixture) -> dict[str, object]:
    """Record the provider and handler trace owned by the fixture."""
    return {
        "provider_calls": fixture.provider_calls,
        "handler_sessions": fixture.observer.opened,
        "session_outcomes": tuple(fixture.observer.closed),
    }


def tokens(spec: Mapping[str, object], layout: str) -> tuple[str, ...]:
    """Names a public refusal must not disclose."""
    layout_spec = cast(Mapping[str, object], cast(Mapping[str, object], spec["layouts"])[layout])
    tables = cast(Mapping[str, object], layout_spec["tables"])
    names: list[str] = []
    for item in cast(list[Mapping[str, object]], spec["members"]):
        table = cast(Mapping[str, object], tables[cast(str, item["identity"])])
        names.extend(cast(str, table[name]) for name in ("table", "status", "submitted_at"))
    names.append(cast(str, layout_spec["shape_twin"]))
    names.extend(item.identity for item in member_keys(spec))
    return tuple(dict.fromkeys(names))


def grant_lab_permission(
    fixture: QueueFixture,
    spec: Mapping[str, object],
    roles: LabRoles,
    operation: str,
    definition: str,
    action: str,
) -> None:
    """Grant one exact action as the run's provisioner role."""
    fixture.authority.grant_permission(
        cast(str, spec["subject"]),
        cast(str, spec["tenant"]),
        operation,
        definition,
        action,
        cast(str, spec["scope"]),
        actor=roles.provisioner,
    )


def revoke_lab_permission(
    fixture: QueueFixture,
    spec: Mapping[str, object],
    roles: LabRoles,
    operation: str,
    definition: str,
    action: str,
) -> None:
    """Revoke one exact action as the run's provisioner role."""
    fixture.authority.revoke_permission(
        cast(str, spec["subject"]),
        cast(str, spec["tenant"]),
        operation,
        definition,
        action,
        cast(str, spec["scope"]),
        actor=roles.provisioner,
    )


def typed_values(values: Mapping[str, object]) -> bool:
    """Check the logical projection types without importing the engine oracle."""
    instant = values["submitted_at"]
    return (
        type(values["status"]) is str
        and isinstance(instant, datetime)
        and instant.tzinfo is not None
        and instant.utcoffset() == UTC.utcoffset(None)
        and "note" not in values
    )


def _first_table(spec: Mapping[str, object], layout: str) -> Mapping[str, object]:
    layout_spec = cast(Mapping[str, object], cast(Mapping[str, object], spec["layouts"])[layout])
    tables = cast(Mapping[str, object], layout_spec["tables"])
    first = cast(list[Mapping[str, object]], spec["members"])[0]
    return cast(Mapping[str, object], tables[cast(str, first["identity"])])


def insert_row(
    fixture: QueueFixture,
    spec: Mapping[str, object],
    layout: str,
    key: str,
    status: str,
    instant: str,
) -> None:
    """Commit one scratch row through a connection outside the engine session."""
    table = _first_table(spec, layout)
    columns = (
        table["key"],
        table["revision"],
        table["tenant"],
        table["scope"],
        table["status"],
        table["submitted_at"],
    )
    statement = (
        f"INSERT INTO {sql_name(table['table'])} "
        f"({', '.join(sql_name(item) for item in columns)}) VALUES (?, 1, ?, ?, ?, ?)"
    )
    with closing(sqlite3.connect(fixture.database)) as connection:
        connection.execute(statement, (key, spec["tenant"], spec["scope"], status, instant))
        connection.commit()


def delete_row(fixture: QueueFixture, spec: Mapping[str, object], layout: str, key: str) -> None:
    """Remove one scratch row through a separate connection."""
    table = _first_table(spec, layout)
    statement = f"DELETE FROM {sql_name(table['table'])} WHERE {sql_name(table['key'])} = ?"
    with closing(sqlite3.connect(fixture.database)) as connection:
        connection.execute(statement, (key,))
        connection.commit()


def restore_revision(
    fixture: QueueFixture,
    spec: Mapping[str, object],
    layout: str,
    key: str,
) -> None:
    """Restore a scratch row's revision after a stale-ref refusal probe."""
    table = _first_table(spec, layout)
    statement = (
        f"UPDATE {sql_name(table['table'])} SET {sql_name(table['revision'])} = 1 "
        f"WHERE {sql_name(table['key'])} = ?"
    )
    with closing(sqlite3.connect(fixture.database)) as connection:
        connection.execute(statement, (key,))
        connection.commit()


class EmptyCatalog:
    """A trusted catalog that genuinely has no pinned artifact."""

    def find(self, reference: str) -> PinnedReadManifest | None:
        return None


class FailingProvider:
    """A read-phase refusal probe; never used as a positive provider."""

    def __init__(self, fixture: QueueFixture) -> None:
        self.fixture = fixture

    def fetch(self, request: AdmittedSetRead) -> QueryPage[object]:
        self.fixture.provider.fetch(request)
        raise CodologyError(ErrorCode.UNAVAILABLE, ErrorPhase.READ)


__all__ = [
    "CASES",
    "EmptyCatalog",
    "Entry",
    "FailingProvider",
    "check",
    "delete_row",
    "edges",
    "grant_lab_permission",
    "insert_row",
    "member_keys",
    "restore_revision",
    "revoke_lab_permission",
    "sql_name",
    "tokens",
    "trace",
    "typed_values",
]
