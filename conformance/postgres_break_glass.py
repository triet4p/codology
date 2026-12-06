"""PostgreSQL break-glass approval/outbox fixture for the real host gates.

It reuses the shipped break-glass declarations, handlers, binding and the
already-proven PostgreSQL outbox fixture, then adds the durable decision,
attempt and resume-outcome tables the resume port needs. The provider composes
the proven approval ports with the FIELD read port, exactly as the cross-backend
host provider does for the procurement slice. No host gate, policy or handler is
rewritten here.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import LiteralString, cast

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from codology.read.query import QueryPage, QueryRequest
from conformance.guarded_writes import WriteStatementLog
from conformance.postgres import PostgresConfig, PostgresReadProvider, schema_for
from conformance.postgres_approval_ports import PostgresApprovalProvider
from conformance.postgres_outbox import (
    MAPS,
    OUTBOX_TABLE,
    SESSION,
)
from conformance.postgres_outbox import (
    build_fixture as build_outbox_fixture,
)
from examples.break_glass_access import wiring

DECISION_TABLE = "approval_decision"
ATTEMPT_TABLE = "approval_attempt"
OUTCOME_TABLE = "approval_outcome"

APPROVAL_DDL = """
CREATE TABLE approval_decision (
    callback_key TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    reason TEXT NOT NULL,
    principal TEXT NOT NULL,
    approval TEXT NOT NULL,
    authority_revision TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE approval_attempt (
    attempt_id TEXT PRIMARY KEY,
    callback_key TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    principal TEXT NOT NULL,
    code TEXT NOT NULL,
    detail TEXT,
    decision TEXT,
    intent_fingerprint TEXT,
    recorded_at TEXT NOT NULL
);
CREATE TABLE approval_outcome (
    callback_key TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT,
    recorded_at TEXT NOT NULL
);
"""

__all__ = [
    "DECISION_TABLE",
    "ATTEMPT_TABLE",
    "OUTCOME_TABLE",
    "OUTBOX_TABLE",
    "PostgresBreakGlassResumeProvider",
    "build_fixture",
    "bound_root",
    "independent_state",
]


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    raw = psycopg.connect(dsn, row_factory=dict_row)  # pyright: ignore[reportArgumentType]
    return cast(psycopg.Connection[DictRow], raw)


def build_fixture(config: PostgresConfig, case: Path) -> Mapping[str, str]:
    """Seed the break-glass business/outbox schema plus approval persistence."""
    info = build_outbox_fixture(config, case)
    schema = schema_for(case, config)
    with closing(_connect(config.writer_dsn)) as connection:
        connection.autocommit = True
        connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL(cast(LiteralString, APPROVAL_DDL)))
        connection.execute(
            sql.SQL("UPDATE grant_doc SET duration_mins = 90 WHERE grant_key = 'AGR-1'")
        )
        for role in (config.reader_role, config.observer_role):
            connection.execute(
                sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(
                    sql.Identifier(schema), sql.Identifier(role)
                )
            )
    return {
        "schema": schema,
        "ddl_sha256": info.ddl_sha256,
        "seed_sha256": info.seed_sha256,
        "approval_ddl_sha256": __import__("hashlib").sha256(APPROVAL_DDL.encode()).hexdigest(),
    }


class PostgresBreakGlassResumeProvider(PostgresApprovalProvider):
    """Break-glass write, decision, resume and scoped read ports on PostgreSQL."""

    def __init__(
        self,
        config: PostgresConfig,
        case: Path,
        *,
        statement_log: WriteStatementLog | None = None,
    ) -> None:
        super().__init__(
            config=config,
            case=case,
            session=SESSION,
            maps=MAPS,
            outbox_table=OUTBOX_TABLE,
            effect_dedup=SESSION,
        )
        self._fetcher = PostgresReadProvider(config=config, case=case, maps=MAPS)
        self._statement_log = statement_log
        if statement_log is not None:
            self._observer = statement_log.record

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        return self._fetcher.fetch(request)


def bound_root() -> object:
    """Bind the shipped break-glass root action to the PostgreSQL deployment."""
    from codology.actions.binding import bind_action
    from conformance.postgres_outbox import deployment

    return bind_action(wiring.published_snapshot(), deployment(), wiring.ROOT_KEY)


def independent_state(config: PostgresConfig, case: Path) -> tuple[object, ...]:
    """Read durable break-glass state on the observer role, outside every unit."""
    schema = schema_for(case, config)
    names = (
        "grant_doc",
        "session_doc",
        "ledger_entry",
        OUTBOX_TABLE,
        DECISION_TABLE,
        ATTEMPT_TABLE,
        OUTCOME_TABLE,
    )
    counts: list[object] = []
    with closing(_connect(config.observer_dsn)) as connection:
        connection.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        for name in names:
            found = connection.execute(
                sql.SQL("SELECT COUNT(*) AS count FROM {}").format(sql.Identifier(name))
            ).fetchone()
            assert found is not None
            counts.append(int(found["count"]))
    return tuple(counts)
