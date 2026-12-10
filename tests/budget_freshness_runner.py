"""Installed-candidate derived-read vectors, run only in an installed-wheel child.

This module is staged beside a byte-pinned copy of the Procurement/Finance
application and executed with the candidate environment's interpreter. Each
invocation is one fresh process for one layout and scenario: it commits one
real reservation through the consumer/engine surfaces, then reports what the
consumer, projection, Function and typed-provider reads serve or refuse for
the persisted derived group. It computes no expected business value: served
values are reported verbatim and the parent test owns every expectation,
reading the SQLite files itself through raw connections.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sqlite3
import sys
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))
if str(_APP / "tests") not in sys.path:
    sys.path.insert(0, str(_APP / "tests"))

import codology  # noqa: E402
from codology import DefinitionKey, FieldGrant, Principal, ReadGrant  # noqa: E402
from codology.adapters.sqlite.typed_provider import TypedProvider  # noqa: E402
from codology.money import MinorMoney  # noqa: E402
from codology.read.function_read import (  # noqa: E402
    FunctionReadProvider,
    FunctionReadRejected,
    FunctionReads,
    FunctionReadSession,
)
from codology.read.query import (  # noqa: E402
    Comparison,
    OrderBy,
    QueryPage,
    QueryRequest,
    SecureQueryProvider,
)
from codology.read.query_policy import QueryPolicy  # noqa: E402
from codology.read.schema import ProjectionRefused, ReadRequest, query_projection  # noqa: E402
from conformance.field_fixture import (  # noqa: E402
    BUDGET_FIELDS,
    FIELD_SCHEMA,
    LIMIT_FIELDS,
    ORDER_FIELDS,
    build_field_database,
    field_provider,
)
from conformance.fieldmap import FieldMappedProvider, FixtureValueMismatch  # noqa: E402
from examples.atomic_approval import consumer  # noqa: E402
from examples.atomic_approval.database import build_database  # noqa: E402
from examples.atomic_approval.wiring import (  # noqa: E402
    BUDGET_KEY,
    SESSION,
    TENANT_A,
    alice,
    bound_approval,
    budget_field_grant,
    budget_read_policy,
    grants_for,
    linked_graph,
    sqlite_provider,
    typed_budget_schema,
    typed_value_codecs,
)
from examples.procurement_finance import runtime  # noqa: E402

NOSERVE_KEY = "tenant-a:alice:approve:PO-1:installed-noserve"
NOSERVE_AMOUNT = 40_000
# Hand-computed from the seed manifest (ceiling 100_000, reserved before 0):
# one 40_000 reservation stores 60_000 with provenance BL-1@1/100_000/40_000.
STORED_DERIVED = 60_000
DERIVED_FIELDS = (
    "available_after_reservation",
    "available_source_key",
    "available_source_revision",
    "available_source_ceiling_minor",
    "available_reserved_after_minor",
)


def _provider(layout: str, database: Path) -> object:
    if layout == "standard":
        return sqlite_provider(database)
    return field_provider(database)


def _build(layout: str, database: Path) -> Path:
    if layout == "standard":
        return build_database(database)
    return build_field_database(database)


def _refs(provider: object, principal: object, grants: object) -> tuple[object, object, object]:
    order = next(row for row in consumer.find_orders(provider, principal, grants).rows)  # type: ignore[arg-type]
    budget = consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
    limit = consumer.find_budget_limit(provider, principal, grants, "B-1")  # type: ignore[arg-type]
    return order.as_ref(), budget.as_ref(), limit.as_ref()


def _world_after_commit(
    layout: str, work: Path
) -> tuple[Path, object, Principal, dict[DefinitionKey, ReadGrant]]:
    database = _build(layout, work / "business.sqlite3")
    provider = _provider(layout, database)
    principal = alice()
    grants = grants_for(principal)
    order_ref, budget_ref, limit_ref = _refs(provider, principal, grants)
    result = consumer.approve(
        provider=provider,  # type: ignore[arg-type]
        linked=linked_graph(),
        bound=bound_approval(),
        principal=principal,
        grants=grants,
        order=order_ref,  # type: ignore[arg-type]
        budget=budget_ref,  # type: ignore[arg-type]
        limit=limit_ref,  # type: ignore[arg-type]
        reason="installed no-serve check",
        amount=MinorMoney("USD", NOSERVE_AMOUNT),
        request_key=NOSERVE_KEY,
    )
    assert result.attempt.code == "COMMITTED"
    return database, provider, principal, grants


class _CountingProvider:
    """Delegating provider that records fetches; a refusal must precede work."""

    def __init__(self, inner: SecureQueryProvider) -> None:
        self._inner = inner
        self.fetches = 0

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        self.fetches += 1
        return self._inner.fetch(request)

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


def _project(
    provider: object,
    principal: Principal,
    grants: dict[DefinitionKey, ReadGrant],
    *,
    selected: tuple[str, ...] = ("ceiling", "reserved"),
    order_field: str = "ceiling",
    predicate: Comparison | None = None,
    authority: FieldGrant | None = None,
) -> tuple[int | None, tuple[dict[str, object], ...]]:
    filters = (predicate.field,) if isinstance(predicate, Comparison) else ()
    page = query_projection(
        provider=cast(SecureQueryProvider, provider),
        principal=principal,
        grant=grants[BUDGET_KEY],
        schema=typed_budget_schema(),
        request=ReadRequest(selected, filters=filters, order=(order_field,)),
        authority=authority if authority is not None else budget_field_grant(),
        order=OrderBy(order_field),
        predicate=predicate,
        limit=5,
        count_requested=True,
    )
    return page.count, tuple(dict(row.projection.values) for row in page.rows)


class _BudgetAuthority:
    """Live Function authority over exactly the consumer budget grant."""

    def __init__(self, principal: Principal, grants: Mapping[DefinitionKey, ReadGrant]) -> None:
        self._principal = principal
        self._grants = grants

    def read_grant(self, definition: DefinitionKey) -> ReadGrant | None:
        return self._grants.get(definition)

    def query_policy(self, definition: DefinitionKey) -> QueryPolicy | None:
        if definition != BUDGET_KEY:
            return None
        return budget_read_policy(self._principal)

    def permits_definition(self, definition: DefinitionKey) -> bool:
        return definition == BUDGET_KEY

    def permits_link(self, source: DefinitionKey, name: str, target: DefinitionKey) -> bool:
        return False


def _function_session(
    provider: object,
    principal: Principal,
    grants: Mapping[DefinitionKey, ReadGrant],
) -> FunctionReadSession:
    reads = FunctionReads(
        provider=cast(FunctionReadProvider, provider),
        authority=_BudgetAuthority(principal, grants),
    )
    return FunctionReadSession(
        reads,
        principal,
        (BUDGET_KEY,),
        function=DefinitionKey("finance.budget_summary", "1.0.0"),
    )


def _derived_present(values: Mapping[str, object]) -> list[str]:
    return [name for name in DERIVED_FIELDS if name in values]


def _no_serve(layout: str, work: Path) -> dict[str, object]:
    _, provider, principal, grants = _world_after_commit(layout, work)
    row = consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
    consumer_report = {
        "keys": sorted(row.values),
        "derived_present": _derived_present(row.values),
        "ceiling": row.values.get("ceiling"),
        "reserved": row.values.get("reserved"),
        "version": row.instance_version,
    }
    count, projected = _project(provider, principal, grants)
    counting = _CountingProvider(cast(SecureQueryProvider, provider))

    def refusal(**kwargs: object) -> str:
        try:
            _project(counting, principal, grants, **kwargs)  # type: ignore[arg-type]
        except ProjectionRefused:
            return "ProjectionRefused"
        return "NO-REFUSAL"

    refusals = [
        refusal(selected=("available_after_reservation",)),
        refusal(predicate=Comparison("available_after_reservation", "==", STORED_DERIVED)),
        refusal(order_field="available_reserved_after_minor"),
    ]
    session = _function_session(provider, principal, grants)
    try:
        page = session.query(
            runtime.Budget,
            order=OrderBy("id"),
            predicate=Comparison("id", "==", "B-1"),
            limit=1,
            count_requested=True,
        )
        function_row = page.rows[0]
        function_report: dict[str, object] = {
            "count": page.count,
            "keys": sorted(function_row.values),
            "derived_present": _derived_present(function_row.values),
            "ceiling": function_row.values.get("ceiling"),
            "reserved": function_row.values.get("reserved"),
        }
        ref = consumer.find_budget(provider, principal, grants).as_ref()  # type: ignore[arg-type]
        resolved = session.resolve(ref)
        function_report["resolved_derived_present"] = (
            _derived_present(resolved.values) if resolved is not None else None
        )

        def function_refusal(**kwargs: object) -> str:
            try:
                session.query(runtime.Budget, **kwargs)  # type: ignore[arg-type]
            except FunctionReadRejected:
                return "FunctionReadRejected"
            return "NO-REFUSAL"

        function_report["refusals"] = [
            function_refusal(
                order=OrderBy("id"),
                predicate=Comparison("available_after_reservation", "==", STORED_DERIVED),
            ),
            function_refusal(order=OrderBy("available_source_revision")),
        ]
    finally:
        session.close()
    return {
        "consumer": consumer_report,
        "projection": {"count": count, "rows": [dict(item) for item in projected]},
        "projection_refusals": refusals,
        "fetches_after_refusals": counting.fetches,
        "function": function_report,
    }


def _no_serve_corrupt(layout: str, work: Path) -> dict[str, object]:
    database, provider, principal, grants = _world_after_commit(layout, work)
    with closing(sqlite3.connect(database)) as connection:
        if layout == "standard":
            connection.execute(
                "UPDATE budgets SET available_after_reservation = 'corrupt', "
                "available_source_key = 'corrupt-key' WHERE id = 'B-1'"
            )
        else:
            connection.execute(
                "UPDATE budget_doc SET avail_after_minor = 'corrupt' WHERE budget_key = 'B-1'"
            )
        connection.commit()

    def attempt(kind: str) -> dict[str, object]:
        try:
            if kind == "consumer":
                found = consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
                return {
                    "status": "ok",
                    "keys": sorted(found.values),
                    "derived_present": _derived_present(found.values),
                    "ceiling": found.values.get("ceiling"),
                    "reserved": found.values.get("reserved"),
                }
            proj_count, projected = _project(provider, principal, grants)
            return {
                "status": "ok",
                "count": proj_count,
                "rows": [dict(item) for item in projected],
            }
        except Exception as exc:  # report the exact refusal class to the parent
            return {"status": "error", "error": type(exc).__name__}

    return {"consumer": attempt("consumer"), "projection": attempt("projection")}


_TYPED_SCHEMA = FIELD_SCHEMA.replace(
    "    reserved_minor INTEGER NOT NULL,\n",
    "    reserved_minor INTEGER NOT NULL,\n    budget_commitment_minor INTEGER NOT NULL,\n",
    1,
)
_TYPED_BUDGET_FIELDS = replace(
    BUDGET_FIELDS,
    fields={**dict(BUDGET_FIELDS.fields), "commitment_limit": "budget_commitment_minor"},
    value_types={**dict(BUDGET_FIELDS.value_types), "commitment_limit": int},
)


def _render(value: object) -> object:
    if isinstance(value, MinorMoney):
        return {"type": "MinorMoney", "currency": value.currency, "minor": value.minor}
    return value


def _typed_read(layout: str, work: Path) -> dict[str, object]:
    assert layout == "field"
    database = work / "business.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(_TYPED_SCHEMA)
        connection.execute(
            "INSERT INTO budget_doc (budget_key, tenant_id, scope_id, ceiling_minor, "
            "reserved_minor, budget_commitment_minor, avail_after_minor, avail_src_key, "
            "avail_src_rev, avail_ceiling_minor, avail_reserved_minor, rev) "
            "VALUES ('B-1', 'tenant-a', 'team-1', 100000, 40000, 5000000, "
            "60000, 'BL-1', 1, 100000, 40000, 2)"
        )
        connection.commit()
    inner = FieldMappedProvider(
        database=database,
        session=SESSION,
        maps=(ORDER_FIELDS, _TYPED_BUDGET_FIELDS, LIMIT_FIELDS),
        ledger_table="ledger_entry",
    )
    provider: object = TypedProvider(inner, (typed_value_codecs()[1],), database=database)
    principal = alice()
    grants = grants_for(principal)
    row = consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
    count, projected = _project(
        provider,
        principal,
        grants,
        selected=("ceiling", "reserved", "commitment_limit"),
    )
    values = {name: _render(row.values.get(name)) for name in sorted(row.values)}
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE budget_doc SET avail_after_minor = 'corrupt' WHERE budget_key = 'B-1'"
        )
        connection.commit()
    corrupt_error = "NO-ERROR"
    try:
        consumer.find_budget(provider, principal, grants)  # type: ignore[arg-type]
    except FixtureValueMismatch:
        corrupt_error = "FixtureValueMismatch"
    return {
        "keys": sorted(row.values),
        "derived_present": _derived_present(row.values),
        "values": values,
        "projection": {
            "count": count,
            "rows": [
                {key: _render(item) for key, item in projected_row.items()}
                for projected_row in projected
            ],
        },
        "corrupt_error": corrupt_error,
    }


def _origin() -> dict[str, object]:
    origin = Path(codology.__file__).resolve()
    in_site_packages = any(part == "site-packages" for part in origin.parts)
    inventory = sorted(
        (item.metadata["Name"].lower().replace("_", "-"), item.version)
        for item in importlib.metadata.distributions()
        if item.metadata["Name"]
    )
    return {
        "origin_in_site_packages": in_site_packages,
        "origin_is_source_tree": "src" in origin.parts
        and origin.name == "__init__.py"
        and "codology" in origin.parts,
        "inventory": [list(item) for item in inventory],
        "tenant": TENANT_A,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--layout", required=True, choices=("standard", "field"))
    parser.add_argument(
        "--scenario",
        required=True,
        choices=("no-serve", "no-serve-corrupt", "typed-read"),
    )
    parser.add_argument("--work", required=True)
    args = parser.parse_args()
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    if args.scenario == "no-serve":
        outcome = _no_serve(args.layout, work)
    elif args.scenario == "no-serve-corrupt":
        outcome = _no_serve_corrupt(args.layout, work)
    else:
        outcome = _typed_read(args.layout, work)
    report: dict[str, object] = {
        "layout": args.layout,
        "scenario": args.scenario,
        "outcome": outcome,
        "origin": _origin(),
    }
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
