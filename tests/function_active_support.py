"""Observer and gate helpers for read-only Function active-set evidence.

The observer recomputes expected pages from a separate read-only connection.
Cursors and refs captured by these helpers come from real calls; no token is
fabricated and no returned page is filtered after execution.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import astuple, dataclass
from datetime import datetime
from itertools import product
from pathlib import Path
from typing import cast

from codology import DefinitionKey, Principal
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.set_read import SQLiteSetReadDriver
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.read.function_call import FunctionCallDenied, call_function
from codology.host.read.function_set_read import (
    FunctionPageContract,
    FunctionSetPage,
    FunctionSetReadDenied,
    FunctionSetReads,
)
from codology.host.read.set_read_query import SetReadPage
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryPage
from codology.read.set_read_contract import AdmittedSetRead, SetReadProvider
from codology.read.typed_object import KeyEntry
from examples.domain_read.fixture import QueueFixture
from examples.domain_read.manifest import DomainSpec
from examples.domain_read.request import LIMIT, PROJECTION, queue_request

ROOT = Path(__file__).resolve().parents[1]
DOMAINS = ("procurement_finance", "library")
LAYOUTS = ("standard", "field_remap")
DOMAIN_LAYOUTS = tuple(product(DOMAINS, LAYOUTS))
APPROVED = "APPROVED"
PENDING = "PENDING_REVIEW"
VECTORS: list[dict[str, object]] = []
Page = FunctionSetPage | SetReadPage


@dataclass(frozen=True, slots=True)
class Row:
    identity: str
    tenant: str
    scope: str
    key: str
    status: str
    instant: str
    revision: int


@dataclass(frozen=True, slots=True)
class Oracle:
    spec: DomainSpec
    layout: str
    rows: tuple[Row, ...]
    states: dict[tuple[str, str, str], str]

    def rank(self) -> dict[str, int]:
        members = sorted(self.spec.members, key=lambda member: member.key.identity)
        return {member.key.identity: index for index, member in enumerate(members)}

    def active(self, status: str) -> tuple[Row, ...]:
        order = self.rank()
        chosen = [
            row
            for row in self.rows
            if (row.tenant, row.scope, row.status) == (self.spec.tenant, self.spec.scope, status)
            and self.states.get((row.identity, row.tenant, row.key)) == "active"
        ]
        return tuple(sorted(chosen, key=lambda row: (row.instant, order[row.identity], row.key)))

    def expected_page(
        self,
        status: str,
        *,
        limit: int = 1,
        after_key: str | None = None,
        count_requested: bool = True,
    ) -> dict[str, object]:
        active = self.active(status)
        start = 0
        if after_key is not None:
            start = next(index + 1 for index, row in enumerate(active) if row.key == after_key)
        window = active[start : start + limit]
        return {
            "keys": tuple(row.key for row in window),
            "definitions": tuple(
                (row.identity, self.spec.member(row.identity).key.version) for row in window
            ),
            "revisions": tuple(row.revision for row in window),
            "values": tuple({"status": row.status, "submitted_at": row.instant} for row in window),
            "count": len(active) if count_requested else None,
            "cursor": bool(window and len(active) > start + limit),
        }

    def digest(self) -> str:
        document = [
            [list(astuple(row)) for row in self.rows],
            sorted((list(key), state) for key, state in self.states.items()),
        ]
        return hashlib.sha256(document_text(document).encode("utf-8")).hexdigest()


def document_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def instant(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def observe(fixture: QueueFixture) -> Oracle:
    layout = fixture.spec.layouts[fixture.layout]
    with closing(sqlite3.connect(f"{fixture.database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        rows: list[Row] = []
        for member in fixture.spec.members:
            table = layout.tables[member.key.identity]
            found = connection.execute(
                f"SELECT {table.key}, {table.tenant}, {table.scope}, {table.status}, "
                f"{table.submitted_at}, {table.revision} FROM {table.table}"
            ).fetchall()
            rows.extend(
                Row(member.key.identity, tenant, scope, key, status, instant, int(revision))
                for key, tenant, scope, status, instant, revision in found
            )
        states = connection.execute(
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry"
        ).fetchall()
    return Oracle(
        fixture.spec,
        fixture.layout,
        tuple(rows),
        {
            (str(identity), str(tenant), str(key)): str(state)
            for identity, tenant, key, state in states
        },
    )


def render(page: Page) -> dict[str, object]:
    rows = page.rows
    return {
        "keys": tuple(row.key for row in rows),
        "definitions": tuple((row.definition.identity, row.definition.version) for row in rows),
        "revisions": tuple(row.instance_version for row in rows),
        "values": tuple(
            {
                "status": str(row.values["status"]),
                "submitted_at": instant(row.values["submitted_at"]),
            }
            for row in rows
        ),
        "count": page.count,
        "cursor": page.next_cursor is not None,
    }


def record(
    fixture: QueueFixture,
    vector: str,
    *,
    expected: object,
    observed: object,
    observer_digest: str,
    verdict: str,
) -> None:
    VECTORS.append(
        {
            "vector": vector,
            "domain": fixture.spec.name,
            "layout": fixture.layout,
            "expected": expected,
            "observed": observed,
            "observer_digest": observer_digest,
            "verdict": verdict,
        }
    )


def invoke(
    fixture: QueueFixture,
    cursor: str = "",
    *,
    principal: Principal | None = None,
    reads: FunctionSetReads | None = None,
) -> FunctionSetPage:
    result = call_function(
        published=fixture.published,
        bound=fixture.bound_function,
        linked=fixture.linked,
        principal=fixture.principal() if principal is None else principal,
        contract=fixture.function_contract,
        parameters={"cursor": cursor},
        set_reads=fixture.reads if reads is None else reads,
    )
    return cast(FunctionSetPage, result.value)


def page_case(
    fixture: QueueFixture,
    vector: str,
    *,
    status: str = PENDING,
    limit: int = LIMIT,
    cursor: str | None = None,
    after_key: str | None = None,
    count_requested: bool = True,
    function: bool = True,
) -> Page:
    oracle = observe(fixture)
    expected = oracle.expected_page(
        status, limit=limit, after_key=after_key, count_requested=count_requested
    )
    if function:
        assert status == PENDING and count_requested
        page: Page = invoke(fixture, cursor or "")
    else:
        page = fixture.read(
            queue_request(cursor, status=status, limit=limit, count_requested=count_requested)
        )
    observed = render(page)
    record(
        fixture,
        vector,
        expected=expected,
        observed=observed,
        observer_digest=oracle.digest(),
        verdict="PASS" if expected == observed else "FAIL",
    )
    return page


def refusal_case(
    fixture: QueueFixture,
    vector: str,
    call: Callable[[], object],
    *,
    code: str | None = None,
    phase: str | None = None,
    leak_tokens: tuple[str, ...] = (),
    no_fetch: bool = True,
    calls_before: int | None = None,
) -> None:
    before = observe(fixture)
    calls = fixture.provider_calls if calls_before is None else calls_before
    expected: dict[str, object] = {
        "refusal": "refused",
        "code": code,
        "phase": phase,
        "keys": (),
        "count": None,
        "cursor": False,
        "state_unchanged": True,
        "no_leak": True,
        "no_fetch": no_fetch,
    }
    try:
        result = call()
    except (CodologyError, FunctionCallDenied, FunctionSetReadDenied) as exc:
        refused_code = getattr(getattr(exc, "code", None), "value", None)
        refused_phase = getattr(getattr(exc, "phase", None), "value", None)
        message = str(exc).lower()
        observed = {
            "refusal": "refused",
            "code": refused_code if code is not None else None,
            "phase": refused_phase if phase is not None else None,
            "keys": (),
            "count": None,
            "cursor": False,
            "state_unchanged": observe(fixture).digest() == before.digest(),
            "no_leak": not any(token.lower() in message for token in leak_tokens),
            "no_fetch": fixture.provider_calls == calls,
        }
    else:
        shown = render(cast(Page, result))
        observed = {
            "refusal": None,
            "code": None,
            "phase": None,
            "keys": shown["keys"],
            "count": shown["count"],
            "cursor": shown["cursor"],
            "state_unchanged": observe(fixture).digest() == before.digest(),
            "no_leak": False,
            "no_fetch": fixture.provider_calls == calls,
        }
    record(
        fixture,
        vector,
        expected=expected,
        observed=observed,
        observer_digest=before.digest(),
        verdict="PASS" if expected == observed else "FAIL",
    )


def leak_tokens(fixture: QueueFixture) -> tuple[str, ...]:
    layout = fixture.spec.layouts[fixture.layout]
    names = [table.table for table in layout.tables.values()]
    names.extend(member.key.identity for member in fixture.spec.members)
    names.extend(row.key for row in fixture.spec.rows)
    return tuple(dict.fromkeys((*names, "sqlite", "suspended", "registry", "lifecycle")))


def retire(fixture: QueueFixture, identity: str, key: str, tenant: str | None = None) -> None:
    oracle = observe(fixture)
    definition = fixture.spec.member(identity).key
    row = next(
        item
        for item in oracle.rows
        if item.identity == identity
        and item.key == key
        and (tenant is None or item.tenant == tenant)
    )
    fixture.keys.retire(KeyEntry(definition, row.tenant, key), row.revision)


def delete_state(fixture: QueueFixture, identity: str, key: str) -> None:
    with closing(sqlite3.connect(fixture.database)) as connection:
        connection.execute(
            "DELETE FROM codology_host_key_registry WHERE definition_identity = ? "
            "AND canonical_key = ?",
            (identity, key),
        )
        connection.commit()


def corrupt_state(fixture: QueueFixture, identity: str, key: str) -> None:
    states = tuple(
        (identity, tenant, key, state)
        for (identity, tenant, key), state in observe(fixture).states.items()
    )
    with closing(sqlite3.connect(fixture.database)) as connection:
        connection.execute("DROP TABLE codology_host_key_registry")
        connection.execute(
            "CREATE TABLE codology_host_key_registry ("
            "definition_identity TEXT NOT NULL, tenant TEXT NOT NULL, "
            "canonical_key TEXT NOT NULL, state TEXT NOT NULL "
            "CHECK (state IN ('active', 'retired', 'purged', 'suspended')), "
            "PRIMARY KEY (definition_identity, tenant, canonical_key)) WITHOUT ROWID"
        )
        connection.executemany(
            "INSERT INTO codology_host_key_registry VALUES (?, ?, ?, ?)",
            tuple(
                (a, b, c, "suspended" if (a, c) == (identity, key) else state)
                for a, b, c, state in states
            ),
        )
        connection.commit()


def binding_provider(fixture: QueueFixture, path: Path) -> SQLiteProvider:
    layout = fixture.spec.layouts[fixture.layout]
    bindings = tuple(
        ResourceBinding(
            member.key.identity,
            member.key.version,
            layout.tables[member.key.identity].table,
            (
                layout.tables[member.key.identity].status,
                layout.tables[member.key.identity].submitted_at,
            ),
            key_column=layout.tables[member.key.identity].key,
            version_column=layout.tables[member.key.identity].revision,
            tenant_column=layout.tables[member.key.identity].tenant,
            scope_column=layout.tables[member.key.identity].scope,
        )
        for member in fixture.spec.members
    )
    return SQLiteProvider(path, f"foreign:{fixture.spec.name}", bindings)


def reads_with(
    fixture: QueueFixture,
    *,
    provider: SetReadProvider | None = None,
    dependency: DefinitionKey | None = None,
    function: DefinitionKey | None = None,
) -> FunctionSetReads:
    selected = fixture.composition if dependency is None else dependency
    page = (
        fixture.reads.page_contract
        if selected == fixture.composition
        else FunctionPageContract(selected, PROJECTION, fixture.member_keys, True)
    )
    return FunctionSetReads(
        host=fixture.host,
        function=fixture.function if function is None else function,
        dependency=selected,
        permission=f"{fixture.function.identity}.invoke",
        function_reference=fixture.spec.function_pin,
        set_reference=fixture.spec.composition_pin,
        catalog=fixture.catalog,
        deployments=fixture.linked,
        deployment=fixture.deployment,
        provider=fixture.provider if provider is None else provider,
        page=page,
        observer=fixture.observer,
    )


def admitted_view(admitted: AdmittedSetRead) -> dict[str, object]:
    predicate = admitted.request.predicate
    return {
        "contract": [admitted.contract.identity, admitted.contract.version],
        "root": [admitted.root.identity, admitted.root.version],
        "closure": admitted.closure,
        "members": [member.document() for member in admitted.members],
        "principal": admitted.principal,
        "tenant": admitted.tenant,
        "request": {
            "projection": list(admitted.request.projection),
            "order": [admitted.request.order.field, admitted.request.order.direction],
            "predicate": None if predicate is None else astuple(predicate),
            "limit": admitted.request.limit,
            "count_requested": admitted.request.count_requested,
            "cursor": admitted.request.cursor is not None,
        },
        "authority_revision": admitted.authority_revision,
        "revision": admitted.revision,
    }


class Spy:
    """Capture the exact admitted request each path hands to one provider."""

    __slots__ = ("_inner", "admitted", "calls")

    def __init__(self, inner: SetReadProvider) -> None:
        self._inner = inner
        self.admitted: list[dict[str, object]] = []
        self.calls = 0

    def fetch(self, request: object) -> QueryPage[object]:
        admitted = cast(AdmittedSetRead, request)
        self.admitted.append(admitted_view(admitted))
        self.calls += 1
        return self._inner.fetch(admitted)


class Failing:
    """A provider refusal during one Function fetch."""

    __slots__ = ("calls",)

    def __init__(self) -> None:
        self.calls = 0

    def fetch(self, request: object) -> QueryPage[object]:
        self.calls += 1
        raise CodologyError(ErrorCode.UNAVAILABLE, ErrorPhase.READ)


class Provider:
    """Count fetches against a provider bound to another storage file."""

    __slots__ = ("driver", "calls")

    def __init__(self, driver: SQLiteSetReadDriver) -> None:
        self.driver = driver
        self.calls = 0

    def fetch(self, request: object) -> QueryPage[object]:
        self.calls += 1
        return self.driver.fetch(request)


def shared_gate_case(fixture: QueueFixture, vector: str) -> None:
    spy = Spy(fixture.provider)
    direct = fixture.query_for(provider=spy).query(queue_request(limit=LIMIT))
    function = invoke(fixture, reads=reads_with(fixture, provider=spy))
    same_admitted = len(spy.admitted) == 2 and spy.admitted[0] == spy.admitted[1]
    same_page = render(direct) == render(function)
    same = same_admitted and direct.admission == function.admission and same_page
    record(
        fixture,
        vector,
        expected={
            "same_admitted_request": True,
            "same_admission": True,
            "same_page": True,
            "fetch_calls": 2,
        },
        observed={
            "same_admitted_request": same_admitted,
            "same_admission": direct.admission == function.admission,
            "same_page": same_page,
            "fetch_calls": spy.calls,
        },
        observer_digest=observe(fixture).digest(),
        verdict="PASS" if same else "FAIL",
    )


def function_refs_case(fixture: QueueFixture, vector: str) -> None:
    page = invoke(fixture)
    oracle = observe(fixture)
    row = max(page.rows, key=lambda item: item.key)
    oracle_row = next(item for item in oracle.active(PENDING) if item.key == row.key)
    resolved = fixture.handoff.resolve(row.as_ref(), expected_definition=row.definition)
    expected = {
        "definition": [row.definition.identity, row.definition.version],
        "tenant": fixture.spec.tenant,
        "key": oracle_row.key,
        "revision": oracle_row.revision,
        "values": {"status": PENDING, "submitted_at": oracle_row.instant},
    }
    observed = {
        "definition": [resolved.definition.identity, resolved.definition.version],
        "tenant": resolved.tenant,
        "key": resolved.key,
        "revision": resolved.revision,
        "values": {
            "status": str(resolved.values["status"]),
            "submitted_at": instant(resolved.values["submitted_at"]),
        },
    }
    record(
        fixture,
        vector,
        expected=expected,
        observed=observed,
        observer_digest=oracle.digest(),
        verdict="PASS" if expected == observed else "FAIL",
    )


def walk(fixture: QueueFixture, vector: str) -> None:
    cursor: str | None = None
    after: str | None = None
    sequences: list[dict[str, object]] = []
    for step in range(1, 6):
        page = page_case(fixture, f"{vector}.{step}", cursor=cursor, after_key=after)
        shown = render(page)
        sequences.append(
            {"keys": shown["keys"], "count": shown["count"], "cursor": shown["cursor"]}
        )
        next_cursor = page.next_cursor
        if next_cursor is None:
            break
        after = cast(tuple[str, ...], shown["keys"])[-1]
        cursor = next_cursor
    else:
        raise AssertionError("the Function walk did not reach a terminal page")
    oracle = observe(fixture)
    active = oracle.active(PENDING)
    expected = {
        "keys": tuple(row.key for row in active),
        "pages": len(sequences),
        "count": len(active),
        "terminal": True,
    }
    observed = {
        "keys": tuple(key for item in sequences for key in cast(tuple[str, ...], item["keys"])),
        "pages": len(sequences),
        "count": sequences[0]["count"],
        "terminal": not cast(bool, sequences[-1]["cursor"]),
    }
    record(
        fixture,
        f"{vector}.summary",
        expected=expected,
        observed=observed,
        observer_digest=oracle.digest(),
        verdict="PASS" if expected == observed else "FAIL",
    )


__all__ = [
    "APPROVED",
    "DOMAIN_LAYOUTS",
    "Failing",
    "PENDING",
    "Provider",
    "ROOT",
    "Spy",
    "VECTORS",
    "binding_provider",
    "corrupt_state",
    "delete_state",
    "document_text",
    "function_refs_case",
    "invoke",
    "leak_tokens",
    "observe",
    "page_case",
    "reads_with",
    "record",
    "refusal_case",
    "render",
    "retire",
    "shared_gate_case",
    "walk",
]
