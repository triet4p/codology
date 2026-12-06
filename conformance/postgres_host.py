"""One FIELD-mapped PostgreSQL provider for the real host gates.

The host read, invoke and record toolsets consume a single object exposing
``fetch``/``resolve``/``begin``/``lookup`` (see ``ScopedEngineProvider`` and
``ResolvableProvider``). The conformance PostgreSQL adapters already prove each
port separately: ``PostgresReadProvider`` owns the scoped read path and
``PostgresWriteProvider`` owns the bound transaction and ledger path. This
module composes those proven ports into the surface the unchanged host gates
consume; it adds no SQL, policy, declaration or handler logic.

Both backends use the same renamed FIELD columns, so a host turn that succeeds
on SQLite and PostgreSQL proves the business layer and host path are independent
of the storage binding, while the two physical schemas and their observers stay
separate.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from codology.adapters.sqlite.guarded_sql import WriteStatement
from codology.read.query import QueryPage, QueryRequest
from conformance.commit_fault import CommitProbe
from conformance.field_fixture import FIELD_MAPS
from conformance.fieldmap import FieldMap
from conformance.guarded_writes import WriteStatementLog
from conformance.postgres import PostgresConfig, PostgresReadProvider
from conformance.postgres_unit import PostgresWriteProvider

__all__ = ["PostgresHostProvider"]


class PostgresHostProvider(PostgresWriteProvider):
    """Scoped read port composed with the proven PostgreSQL write/ledger port."""

    def __init__(
        self,
        *,
        config: PostgresConfig,
        case: Path,
        session: str = "postgres:field",
        maps: Sequence[FieldMap] = FIELD_MAPS,
        statement_log: WriteStatementLog | None = None,
        commit_probe: CommitProbe | None = None,
        outbox_table: str | None = None,
        effect_dedup: str | None = None,
    ) -> None:
        super().__init__(
            config=config,
            case=case,
            session=session,
            maps=maps,
            statement_log=statement_log,
            commit_probe=commit_probe,
            outbox_table=outbox_table,
            effect_dedup=effect_dedup,
        )
        self._fetcher = PostgresReadProvider(config=config, case=case, maps=maps)
        self._statement_log = statement_log

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        """Answer an authorized query on the read-only FIELD endpoint."""
        return self._fetcher.fetch(request)

    def observed_writes(self) -> tuple[WriteStatement, ...]:
        """Return the guarded statements the driver was about to execute."""
        if self._statement_log is None:
            return ()
        return tuple(self._statement_log.statements)
