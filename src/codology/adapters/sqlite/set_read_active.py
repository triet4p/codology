"""Lifecycle proof preflight for whole-set and traversed SQLite reads.

The host supplies one claim per exact member. The adapter still checks that
each claim binds this file and a proven lifecycle table, and that every
candidate row has a known state before any count or page is executed.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

from codology.adapters.sqlite.storage import StorageIdentity
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    ACTIVE_SET_DEFINITION_COLUMN,
    ACTIVE_SET_KEY_COLUMN,
    ACTIVE_SET_KNOWN_STATES,
    ACTIVE_SET_STATE_COLUMN,
    ACTIVE_SET_TABLE,
    ACTIVE_SET_TENANT_COLUMN,
    ActiveSetFilter,
)
from codology.read.set_read_contract import AdmittedMember

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class _TableBinding(Protocol):
    @property
    def table(self) -> str: ...

    @property
    def tenant_column(self) -> str: ...

    @property
    def key_column(self) -> str: ...


def _refused() -> CodologyError:
    return CodologyError(ErrorCode.UNAVAILABLE, ErrorPhase.READ)


def _unsupported() -> CodologyError:
    return CodologyError(ErrorCode.UNSUPPORTED, ErrorPhase.READ)


def _identifier(value: object, label: str) -> str:
    if type(value) is not str or not _IDENTIFIER.fullmatch(value):
        raise _unsupported()
    return value


def _quoted(value: str) -> str:
    return '"' + value + '"'


def validate_active_set_claim(
    *,
    connection: sqlite3.Connection,
    database: Path,
    claim: ActiveSetFilter,
    definition: DefinitionKey,
) -> None:
    """Check one host lifecycle claim against this file and registry schema."""
    if (
        type(claim) is not ActiveSetFilter
        or claim.definition_identity != definition.identity
        or claim.state_table != ACTIVE_SET_TABLE
        or claim.definition_column != ACTIVE_SET_DEFINITION_COLUMN
        or claim.tenant_column != ACTIVE_SET_TENANT_COLUMN
        or claim.key_column != ACTIVE_SET_KEY_COLUMN
        or claim.state_column != ACTIVE_SET_STATE_COLUMN
        or claim.known_states != ACTIVE_SET_KNOWN_STATES
        or type(claim.storage) is not StorageIdentity
    ):
        raise _unsupported()
    try:
        own_storage = StorageIdentity.of(database)
    except Exception:
        raise _refused() from None
    if claim.storage != own_storage:
        raise _unsupported()
    state_table = _identifier(claim.state_table, "state table")
    state_definition = _identifier(claim.definition_column, "definition column")
    state_tenant = _identifier(claim.tenant_column, "state tenant column")
    state_key = _identifier(claim.key_column, "state key column")
    state_column = _identifier(claim.state_column, "state column")
    actual = tuple(
        (str(row[1]), str(row[2]).upper(), int(row[3]), int(row[5]))
        for row in connection.execute(f"PRAGMA table_info({state_table})").fetchall()
    )
    expected = (
        (state_definition, "TEXT", 1, 1),
        (state_tenant, "TEXT", 1, 2),
        (state_key, "TEXT", 1, 3),
        (state_column, "TEXT", 1, 0),
    )
    schema = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (state_table,),
    ).fetchone()
    normalized = (
        "" if schema is None or schema[0] is None else " ".join(str(schema[0]).upper().split())
    )
    expected_check = (
        f"CHECK ({state_column.upper()} IN ("
        + ", ".join(f"'{state.upper()}'" for state in claim.known_states)
        + "))"
    )
    if actual != expected or expected_check not in normalized:
        raise _unsupported()


def check_active_sets(
    *,
    connection: sqlite3.Connection,
    database: Path,
    members: Sequence[AdmittedMember],
    tables: Sequence[_TableBinding],
    conditions_for: Callable[[int], tuple[list[str], list[object]]],
    run: Callable[[str, tuple[object, ...]], list[tuple[object, ...]]],
) -> None:
    """Refuse the whole request if any candidate row lacks proven lifecycle state."""
    ordered = tuple(
        sorted(
            members,
            key=lambda member: (member.definition.identity, member.definition.version),
        )
    )
    seen: set[tuple[object, ...]] = set()
    for index, member in enumerate(ordered):
        claim = member.active_set
        if claim is None:
            continue
        scope = claim.scope()
        if scope in seen:
            continue
        seen.add(scope)
        validate_active_set_claim(
            connection=connection, database=database, claim=claim, definition=member.definition
        )
        conditions, parameters = conditions_for(index)
        placeholders = ", ".join("?" for _ in claim.known_states)
        statement = (
            f"SELECT 1 FROM {_quoted(tables[index].table)} AS t "
            f"WHERE {' AND '.join(conditions)} "
            f"AND NOT EXISTS (SELECT 1 FROM {_quoted(claim.state_table)} AS state "
            f"WHERE state.{_quoted(claim.definition_column)} = ? "
            f"AND state.{_quoted(claim.tenant_column)} = t.{_quoted(tables[index].tenant_column)} "
            f"AND state.{_quoted(claim.key_column)} = t.{_quoted(tables[index].key_column)} "
            f"AND state.{_quoted(claim.state_column)} IN ({placeholders})) LIMIT 1"
        )
        arguments = (*parameters, claim.definition_identity, *claim.known_states)
        if run(statement, arguments):
            raise _refused()


__all__ = ["check_active_sets", "validate_active_set_claim"]
