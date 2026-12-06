"""Focused read/resolve comparison over SQLite FIELD and a real PostgreSQL server.

The same authorized consumer call runs on both deployments. Only the physical
provider and schema differ; no later write, invoke or approval case is executed
here.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from codology.read.query import (
    Comparison,
    OrderBy,
    QueryPredicate,
    QueryRow,
    ReadGrant,
    SecureQueryProvider,
    VersionedRef,
    query,
)
from conformance.field_fixture import build_field_database, field_provider
from conformance.postgres import (
    FixtureInfo,
    PostgresConfig,
    PostgresObserver,
    PostgresReadProvider,
    ReadStatementLog,
    build_fixture,
    load_config,
    server_record,
)
from examples.atomic_approval.wiring import ORDER_KEY, alice, grants_for
from examples.procurement_finance import runtime


class ReadProvider(SecureQueryProvider, Protocol):
    """Read ports needed for an authorized row and its ref resolution."""

    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...


@dataclass(frozen=True, slots=True)
class ReadSnapshot:
    """Observable outcome of one authorized read, independent of its backend."""

    keys: tuple[str, ...]
    count: int | None
    next_cursor: str | None
    definitions: tuple[tuple[str, str], ...]
    versions: tuple[int, ...]
    values: tuple[Mapping[str, object], ...]
    resolved: tuple[tuple[str, int] | None, ...]


@dataclass(frozen=True, slots=True)
class PairResult:
    """Both observed snapshots plus the physical facts needed to interpret them."""

    sqlite: ReadSnapshot
    postgres: ReadSnapshot
    sqlite_second_page: ReadSnapshot
    postgres_second_page: ReadSnapshot
    fixture: FixtureInfo
    statements: tuple[str, ...]
    observer_orders: int
    observer_budgets: int

    @property
    def matches(self) -> bool:
        return self.sqlite == self.postgres and self.sqlite_second_page == self.postgres_second_page


def _resolved(
    provider: ReadProvider, row: QueryRow[object], grant: ReadGrant
) -> tuple[str, int] | None:
    found = provider.resolve(row.as_ref(), grant)
    return None if found is None else (found.key, found.instance_version)


def snapshot(
    provider: ReadProvider,
    *,
    grant: ReadGrant,
    definition: type[runtime.PurchaseOrder],
    order: OrderBy,
    predicate: QueryPredicate,
    limit: int = 2,
    cursor: str | None = None,
) -> ReadSnapshot:
    """Read one page, issue refs and resolve every row under the live grant."""
    page = query(
        provider=provider,
        principal=alice(),
        grant=grant,
        from_=ORDER_KEY,
        target=definition,
        order=order,
        predicate=predicate,
        cursor=cursor,
        limit=limit,
        count_requested=True,
    )
    rows: tuple[QueryRow[object], ...] = cast(tuple[QueryRow[object], ...], page.rows)
    resolved: tuple[tuple[str, int] | None, ...] = tuple(
        _resolved(provider, row, grant) for row in rows
    )
    return ReadSnapshot(
        keys=tuple(row.key for row in rows),
        count=page.count,
        next_cursor=page.next_cursor,
        definitions=tuple((row.definition.identity, row.definition.version) for row in rows),
        versions=tuple(row.instance_version for row in rows),
        values=tuple(dict(row.values) for row in rows),
        resolved=resolved,
    )


def run_pair(
    config: PostgresConfig,
    case: Path,
    workspace: Path,
    scopes: tuple[str, ...] = ("team-1",),
) -> PairResult:
    """Seed both deployments and compare the same consumer read on each."""
    case = Path(case)
    sqlite_path = build_field_database(workspace / f"{case.name}.sqlite3")
    fixture = build_fixture(config, case)
    log = ReadStatementLog()
    sqlite_provider = field_provider(sqlite_path)
    pg_provider = PostgresReadProvider(config=config, case=case, statement_log=log)
    principal = alice()
    grants = grants_for(principal, scopes=scopes)
    order = OrderBy("created_at")
    predicate = Comparison("status", "==", "PENDING_APPROVAL")

    first_sqlite = snapshot(
        sqlite_provider,
        grant=grants[ORDER_KEY],
        definition=runtime.PurchaseOrder,
        order=order,
        predicate=predicate,
    )
    first_pg = snapshot(
        pg_provider,
        grant=grants[ORDER_KEY],
        definition=runtime.PurchaseOrder,
        order=order,
        predicate=predicate,
    )
    second_sqlite = snapshot(
        sqlite_provider,
        grant=grants[ORDER_KEY],
        definition=runtime.PurchaseOrder,
        order=order,
        predicate=predicate,
        cursor=first_sqlite.next_cursor,
    )
    second_pg = snapshot(
        pg_provider,
        grant=grants[ORDER_KEY],
        definition=runtime.PurchaseOrder,
        order=order,
        predicate=predicate,
        cursor=first_pg.next_cursor,
    )
    observer = PostgresObserver(config, case)
    return PairResult(
        sqlite=first_sqlite,
        postgres=first_pg,
        sqlite_second_page=second_sqlite,
        postgres_second_page=second_pg,
        fixture=fixture,
        statements=tuple(log.statements),
        observer_orders=observer.count("purchase_orders"),
        observer_budgets=observer.count("budgets"),
    )


def describe(result: PairResult) -> str:
    """Render non-secret facts and the observed comparison."""
    lines = [
        f"fixture schema: {result.fixture.schema}",
        f"ddl sha256: {result.fixture.ddl_sha256}",
        f"seed sha256: {result.fixture.seed_sha256}",
        f"observed rows: orders={result.observer_orders} budgets={result.observer_budgets}",
        f"sqlite page 1: keys={result.sqlite.keys} count={result.sqlite.count}",
        f"postgres page 1: keys={result.postgres.keys} count={result.postgres.count}",
        f"sqlite page 2: keys={result.sqlite_second_page.keys}",
        f"postgres page 2: keys={result.postgres_second_page.keys}",
        f"statements sent: {len(result.statements)}",
        f"outcome: {'MATCH' if result.matches else 'MISMATCH'}",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI for a single paired read; config lives only in host environment."""
    args = tuple(argv) if argv is not None else ()
    config = load_config()
    case = Path(args[0]) if args else Path("secure-read")
    workspace = Path(args[1]) if len(args) > 1 else Path(".tmp/conformance")
    result = run_pair(config, case, workspace)
    record = server_record(config)
    for key in ("python", "os", "driver", "server", "isolation"):
        print(f"{key}: {record[key]}")
    print(describe(result))
    return 0 if result.matches else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
