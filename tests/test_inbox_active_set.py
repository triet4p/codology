"""Global Inbox active set over the host's key registry on both domains and layouts.

A separate read-only connection computes every expected page from the seeded
manifest and the committed registry. All cursors and refs come from earlier
public reads; this runner never fabricates a token or post-filters a page.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import ExitStack, closing
from dataclasses import astuple, dataclass
from datetime import datetime
from itertools import product
from pathlib import Path
from typing import cast

import pytest

from codology import Principal
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.set_read import SQLiteSetReadBinding, SQLiteSetReadDriver
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.keys import HostKeyRegistry
from codology.host.read.function_call import FunctionCallDenied, call_function
from codology.host.read.function_set_read import FunctionSetPage, FunctionSetReads
from codology.host.read.set_read_query import SetReadPage
from codology.read.mapping import ResourceBinding
from codology.read.query import QueryPage
from codology.read.set_read_contract import AdmittedSetRead, SetReadProvider
from codology.read.typed_object import KeyEntry
from examples.domain_read.consumer import ConsumerPage
from examples.domain_read.fixture import QueueFixture, queue_fixture
from examples.domain_read.manifest import DomainSpec, load_manifest
from examples.domain_read.request import PENDING, queue_request

ROOT = Path(__file__).resolve().parents[1]
_DOMAIN_LAYOUTS = tuple(product(("procurement_finance", "library"), ("standard", "field_remap")))
_APPROVED = "APPROVED"
_VECTORS: list[dict[str, object]] = []
_Page = ConsumerPage | SetReadPage | FunctionSetPage


@dataclass(frozen=True, slots=True)
class _Row:
    identity: str
    tenant: str
    scope: str
    key: str
    status: str
    instant: str
    revision: int


@dataclass(frozen=True, slots=True)
class _Oracle:
    spec: DomainSpec
    layout: str
    rows: tuple[_Row, ...]
    states: dict[tuple[str, str, str], str]

    def rank(self) -> dict[str, int]:
        members = sorted(self.spec.members, key=lambda member: member.key.identity)
        return {member.key.identity: index for index, member in enumerate(members)}

    def active(self, status: str) -> tuple[_Row, ...]:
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
            "values": tuple({"status": row.status, "submitted_at": row.instant} for row in window),
            "count": len(active) if count_requested else None,
            "cursor": bool(window and len(active) > start + limit),
        }

    def digest(self) -> str:
        document = [
            [list(astuple(row)) for row in self.rows],
            sorted((list(key), state) for key, state in self.states.items()),
        ]
        return hashlib.sha256(_document(document).encode("utf-8")).hexdigest()


def _document(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _instant(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    return str(value)


def _render(page: _Page) -> dict[str, object]:
    if isinstance(page, ConsumerPage):
        keys = page.keys
        definitions = page.definitions
        values: tuple[Mapping[str, object], ...] = page.values
        count = page.count
        has_cursor = page.has_cursor
    else:
        rows = page.rows
        keys = tuple(row.key for row in rows)
        definitions = tuple((row.definition.identity, row.definition.version) for row in rows)
        values = tuple(row.values for row in rows)
        count = page.count
        has_cursor = page.next_cursor is not None
    return {
        "keys": keys,
        "definitions": definitions,
        "values": tuple(
            {"status": str(item["status"]), "submitted_at": _instant(item["submitted_at"])}
            for item in values
        ),
        "count": count,
        "cursor": has_cursor,
    }


def _observe(fixture: QueueFixture) -> _Oracle:
    layout = fixture.spec.layouts[fixture.layout]
    with closing(sqlite3.connect(f"{fixture.database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        rows: list[_Row] = []
        for member in fixture.spec.members:
            table = layout.tables[member.key.identity]
            found = connection.execute(
                f"SELECT {table.key}, {table.tenant}, {table.scope}, {table.status}, "
                f"{table.submitted_at}, {table.revision} FROM {table.table}"
            ).fetchall()
            rows.extend(
                _Row(member.key.identity, tenant, scope, key, status, instant, int(revision))
                for key, tenant, scope, status, instant, revision in found
            )
        states = connection.execute(
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry"
        ).fetchall()
    return _Oracle(
        fixture.spec,
        fixture.layout,
        tuple(rows),
        {
            (str(identity), str(tenant), str(key)): str(state)
            for identity, tenant, key, state in states
        },
    )


def _record(
    fixture: QueueFixture,
    vector: str,
    *,
    expected: object,
    observed: object,
    observer_digest: str,
    verdict: str,
) -> None:
    _VECTORS.append(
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


def _page_case(
    fixture: QueueFixture,
    vector: str,
    *,
    status: str = PENDING,
    limit: int = 2,
    cursor: str | None = None,
    after_key: str | None = None,
    count_requested: bool = True,
    function: bool = False,
) -> _Page:
    oracle = _observe(fixture)
    expected = oracle.expected_page(
        status,
        limit=limit,
        after_key=after_key,
        count_requested=count_requested,
    )
    if function:
        assert status == PENDING and count_requested
        page = cast(_Page, fixture.invoke(cursor or "").value)
    else:
        page = cast(
            _Page,
            fixture.read(
                queue_request(
                    cursor,
                    status=status,
                    limit=limit,
                    count_requested=count_requested,
                )
            ),
        )
    observed = _render(page)
    _record(
        fixture,
        vector,
        expected=expected,
        observed=observed,
        observer_digest=oracle.digest(),
        verdict="PASS" if expected == observed else "FAIL",
    )
    return page


def _refusal_case(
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
    before = _observe(fixture)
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
    except (CodologyError, FunctionCallDenied) as exc:
        refused_code = getattr(getattr(exc, "code", None), "value", None)
        refused_phase = getattr(getattr(exc, "phase", None), "value", None)
        message = str(exc).lower()
        observed: dict[str, object] = {
            "refusal": "refused",
            "code": refused_code,
            "phase": refused_phase,
            "keys": (),
            "count": None,
            "cursor": False,
            "state_unchanged": _observe(fixture).digest() == before.digest(),
            "no_leak": not any(token.lower() in message for token in leak_tokens),
            "no_fetch": fixture.provider_calls == calls,
        }
    else:
        rendered = _render(cast(_Page, result))
        observed = {
            "refusal": None,
            "code": None,
            "phase": None,
            "keys": rendered["keys"],
            "count": rendered["count"],
            "cursor": rendered["cursor"],
            "state_unchanged": _observe(fixture).digest() == before.digest(),
            "no_leak": False,
            "no_fetch": fixture.provider_calls == calls,
        }
    _record(
        fixture,
        vector,
        expected=expected,
        observed=observed,
        observer_digest=before.digest(),
        verdict="PASS" if expected == observed else "FAIL",
    )


def _leak_tokens(fixture: QueueFixture) -> tuple[str, ...]:
    layout = fixture.spec.layouts[fixture.layout]
    names = [table.table for table in layout.tables.values()]
    names.extend(member.key.identity for member in fixture.spec.members)
    names.extend(row.key for row in fixture.spec.rows)
    return tuple(dict.fromkeys((*names, "sqlite", "suspended", "registry", "lifecycle")))


def _retire(fixture: QueueFixture, identity: str, key: str, tenant: str | None = None) -> None:
    oracle = _observe(fixture)
    definition = fixture.spec.member(identity).key
    row = next(
        item
        for item in oracle.rows
        if item.identity == identity
        and item.key == key
        and (tenant is None or item.tenant == tenant)
    )
    fixture.keys.retire(KeyEntry(definition, row.tenant, key), row.revision)


def _walk(fixture: QueueFixture, vector: str, *, function: bool) -> None:
    cursor: str | None = None
    after: str | None = None
    sequences: list[dict[str, object]] = []
    for step in range(1, 5):
        page = _page_case(
            fixture,
            f"{vector}.{step}",
            cursor=cursor,
            after_key=after,
            function=function,
        )
        rendered = _render(page)
        sequences.append(
            {
                "keys": rendered["keys"],
                "count": rendered["count"],
                "cursor": rendered["cursor"],
            }
        )
        next_cursor = None if isinstance(page, ConsumerPage) else page.next_cursor
        if next_cursor is None:
            break
        after = cast(str, cast(tuple[object, ...], rendered["keys"])[-1])
        cursor = next_cursor
    else:
        raise AssertionError("the walk did not reach a terminal page")
    oracle = _observe(fixture)
    expected = {
        "keys": tuple(row.key for row in oracle.active(PENDING)),
        "pages": len(sequences),
        "count": len(oracle.active(PENDING)),
        "terminal": True,
    }
    observed = {
        "keys": tuple(key for item in sequences for key in cast(tuple[str, ...], item["keys"])),
        "pages": len(sequences),
        "count": sequences[0]["count"],
        "terminal": not cast(bool, sequences[-1]["cursor"]),
    }
    _record(
        fixture,
        f"{vector}.summary",
        expected=expected,
        observed=observed,
        observer_digest=oracle.digest(),
        verdict="PASS" if expected == observed else "FAIL",
    )


def _delete_state(fixture: QueueFixture, identity: str, key: str) -> None:
    with closing(sqlite3.connect(fixture.database)) as connection:
        connection.execute(
            "DELETE FROM codology_host_key_registry WHERE definition_identity = ? "
            "AND canonical_key = ?",
            (identity, key),
        )
        connection.commit()


def _corrupt_state(fixture: QueueFixture, identity: str, key: str) -> None:
    states = tuple(
        (identity, tenant, key, state)
        for (identity, tenant, key), state in _observe(fixture).states.items()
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


def _binding_provider(fixture: QueueFixture, path: Path) -> SQLiteProvider:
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


class _Provider:
    def __init__(self, driver: SQLiteSetReadDriver) -> None:
        self.driver = driver
        self.calls = 0

    def fetch(self, request: AdmittedSetRead) -> QueryPage[object]:
        self.calls += 1
        return self.driver.fetch(request)


def _foreign_registry(fixture: QueueFixture, path: Path) -> HostKeyRegistry:
    return HostKeyRegistry(_binding_provider(fixture, path), fixture.member_keys)


def _foreign_driver(fixture: QueueFixture, path: Path) -> SQLiteSetReadDriver:
    binding = cast(
        SQLiteSetReadBinding, object.__getattribute__(fixture.provider.driver, "_binding")
    )
    return SQLiteSetReadDriver(database=path, connection=sqlite3.connect(path), binding=binding)


def _foreign_reads(fixture: QueueFixture, provider: SetReadProvider) -> FunctionSetReads:
    return FunctionSetReads(
        host=fixture.host,
        function=fixture.function,
        dependency=fixture.composition,
        permission=f"{fixture.function.identity}.invoke",
        function_reference=fixture.spec.function_pin,
        set_reference=fixture.spec.composition_pin,
        catalog=fixture.catalog,
        deployments=fixture.linked,
        deployment=fixture.deployment,
        provider=provider,
        page=fixture.reads.page_contract,
        observer=fixture.observer,
    )


def _function_with(fixture: QueueFixture, reads: FunctionSetReads, principal: Principal) -> object:
    return call_function(
        published=fixture.published,
        bound=fixture.bound_function,
        linked=fixture.linked,
        principal=principal,
        contract=fixture.function_contract,
        parameters={"cursor": ""},
        set_reads=reads,
    )


def _run(domain: str, layout: str, tmp_path: Path, stack: ExitStack) -> None:
    fixture = stack.enter_context(queue_fixture(domain, layout, tmp_path / "main"))
    manifest = load_manifest().domain(domain).expected
    initial = _observe(fixture)
    locked = {
        "keys": tuple(row.key for row in initial.active(PENDING)[:2]),
        "count": len(initial.active(PENDING)),
    }
    provisioned = {"keys": manifest.first_page, "count": manifest.count}
    _record(
        fixture,
        "A2.oracle_locked_before_calls",
        expected=provisioned,
        observed=locked,
        observer_digest=initial.digest(),
        verdict="PASS" if locked == provisioned else "FAIL",
    )

    first_direct = _page_case(fixture, "A2.direct_first_page")
    first_function = _page_case(fixture, "A2.function_first_page", function=True)
    _record(
        fixture,
        "A2.direct_and_function_agree",
        expected=_render(first_direct),
        observed=_render(first_function),
        observer_digest=_observe(fixture).digest(),
        verdict="PASS" if _render(first_direct) == _render(first_function) else "FAIL",
    )
    _walk(fixture, "A2.direct_keyset_walk", function=False)
    _walk(fixture, "A2.function_keyset_walk", function=True)
    _page_case(fixture, "A2.tie_break_direct", status=_APPROVED, limit=1)

    issued_by_key = {
        item.key: item for item in fixture.materialize(queue_request(limit=10)).objects
    }
    continuation = stack.enter_context(queue_fixture(domain, layout, tmp_path / "continuation"))
    direct_first: SetReadPage = continuation.read(queue_request(limit=1))
    function_first: FunctionSetPage = continuation.invoke().value
    assert direct_first.next_cursor is not None
    assert function_first.next_cursor is not None
    unreturned = _observe(continuation).active(PENDING)[2]
    _retire(continuation, unreturned.identity, unreturned.key)
    _page_case(
        continuation,
        "A2.direct_continuation_after_retire",
        cursor=direct_first.next_cursor,
        after_key=direct_first.rows[0].key,
        limit=1,
    )
    _page_case(
        continuation,
        "A2.function_continuation_after_retire",
        cursor=function_first.next_cursor,
        after_key=function_first.rows[-1].key,
        function=True,
    )
    retired_ref = issued_by_key[unreturned.key]
    active_key = next(row.key for row in initial.active(PENDING) if row.key != unreturned.key)
    active_ref = issued_by_key[active_key]
    expected_refs = {
        "retired": "refused",
        "active": [
            active_ref.identity.definition.identity,
            active_ref.identity.tenant,
            active_ref.identity.value,
        ],
        "active_revision": active_ref.revision,
    }
    try:
        continuation.resolve(retired_ref.ref, retired_ref.identity.definition)
        retired_result = "resolved"
    except (CodologyError, FunctionCallDenied):
        retired_result = "refused"
    resolved = continuation.resolve(active_ref.ref, active_ref.identity.definition)
    observed_refs = {
        "retired": retired_result,
        "active": [resolved.definition.identity, resolved.tenant, resolved.key],
        "active_revision": resolved.revision,
    }
    _record(
        continuation,
        "A2.issued_refs_retired_and_active_exact",
        expected=expected_refs,
        observed=observed_refs,
        observer_digest=_observe(continuation).digest(),
        verdict="PASS" if expected_refs == observed_refs else "FAIL",
    )

    terminal = stack.enter_context(queue_fixture(domain, layout, tmp_path / "terminal"))
    for row in terminal.spec.rows:
        _retire(terminal, row.member, row.key, row.tenant or terminal.spec.tenant)
    _page_case(terminal, "A2.all_retired_direct")
    _page_case(terminal, "A2.all_retired_function", function=True)

    tokens = _leak_tokens(fixture)
    missing = stack.enter_context(queue_fixture(domain, layout, tmp_path / "missing"))
    missing_key = _observe(missing).active(PENDING)[1].key
    missing_identity = next(
        row.identity for row in _observe(missing).rows if row.key == missing_key
    )
    _delete_state(missing, missing_identity, missing_key)
    _refusal_case(
        missing,
        "A3.missing_lifecycle_record_direct",
        lambda: missing.read(queue_request()),
        code=ErrorCode.UNAVAILABLE.value,
        phase=ErrorPhase.READ.value,
        leak_tokens=tokens,
        no_fetch=False,
    )
    _refusal_case(
        missing,
        "A3.missing_lifecycle_record_function",
        lambda: missing.invoke(),
        leak_tokens=tokens,
        no_fetch=False,
    )

    corrupt = stack.enter_context(queue_fixture(domain, layout, tmp_path / "corrupt"))
    corrupt_key = _observe(corrupt).active(PENDING)[1].key
    corrupt_identity = next(
        row.identity for row in _observe(corrupt).rows if row.key == corrupt_key
    )
    _corrupt_state(corrupt, corrupt_identity, corrupt_key)
    _refusal_case(
        corrupt,
        "A3.invalid_lifecycle_record_direct",
        lambda: corrupt.read(queue_request()),
        code=ErrorCode.UNSUPPORTED.value,
        phase=ErrorPhase.READ.value,
        leak_tokens=tokens,
        no_fetch=False,
    )
    _refusal_case(
        corrupt,
        "A3.invalid_lifecycle_record_function",
        lambda: corrupt.invoke(),
        leak_tokens=tokens,
        no_fetch=False,
    )

    misbound_key = stack.enter_context(queue_fixture(domain, layout, tmp_path / "misbound-key"))
    foreign_path = tmp_path / "foreign-key.sqlite3"
    shutil.copyfile(misbound_key.database, foreign_path)
    original_registry = misbound_key.host.keys
    object.__setattr__(misbound_key.host, "keys", _foreign_registry(misbound_key, foreign_path))
    _refusal_case(
        misbound_key,
        "A3.registry_storage_mismatch_direct",
        lambda: misbound_key.read(queue_request()),
        code=ErrorCode.UNSUPPORTED.value,
        phase=ErrorPhase.READ.value,
        leak_tokens=tokens,
        no_fetch=False,
    )
    _refusal_case(
        misbound_key,
        "A3.registry_storage_mismatch_function",
        lambda: misbound_key.invoke(),
        leak_tokens=tokens,
        no_fetch=False,
    )
    object.__setattr__(misbound_key.host, "keys", original_registry)

    misbound_storage = stack.enter_context(
        queue_fixture(domain, layout, tmp_path / "misbound-store")
    )
    foreign_store = tmp_path / "foreign-store.sqlite3"
    shutil.copyfile(misbound_storage.database, foreign_store)
    bad_provider = _Provider(_foreign_driver(misbound_storage, foreign_store))
    _refusal_case(
        misbound_storage,
        "A3.provider_storage_mismatch_direct",
        lambda: misbound_storage.query_for(provider=bad_provider).query(queue_request()),
        code=ErrorCode.UNSUPPORTED.value,
        phase=ErrorPhase.READ.value,
        leak_tokens=tokens,
        no_fetch=True,
    )
    _refusal_case(
        misbound_storage,
        "A3.provider_storage_mismatch_function",
        lambda: _function_with(
            misbound_storage,
            _foreign_reads(misbound_storage, bad_provider),
            misbound_storage.principal(),
        ),
        leak_tokens=tokens,
        no_fetch=True,
    )

    revoked = stack.enter_context(queue_fixture(domain, layout, tmp_path / "revoked"))
    revoked_cursor = cast(str, revoked.read(queue_request()).next_cursor)
    member_identity = revoked.member_keys[0].identity
    revoked_principal = revoked.principal()
    for row in revoked.spec.rows:
        if row.member == member_identity:
            _retire(revoked, row.member, row.key, row.tenant or revoked.spec.tenant)
    revoked.revoke("query", member_identity, "read")
    _refusal_case(
        revoked,
        "A3.revoke_member_after_retire_direct",
        lambda: revoked.read(queue_request(revoked_cursor)),
        code=ErrorCode.DENIED.value,
        phase=ErrorPhase.PREFLIGHT.value,
        leak_tokens=tokens,
    )
    _refusal_case(
        revoked,
        "A3.revoke_member_after_retire_function",
        lambda: revoked.invoke(revoked_cursor, principal=revoked_principal),
        leak_tokens=tokens,
    )

    separation = stack.enter_context(queue_fixture(domain, layout, tmp_path / "separation"))
    direct_cursor = cast(str, separation.read(queue_request()).next_cursor)
    function_cursor = separation.invoke().value.next_cursor
    _refusal_case(
        separation,
        "A3.function_cursor_rejected_by_direct",
        lambda: separation.read(queue_request(function_cursor)),
        code=ErrorCode.UNAVAILABLE.value,
        phase=ErrorPhase.READ.value,
    )
    _refusal_case(
        separation,
        "A3.direct_cursor_rejected_by_function",
        lambda: separation.invoke(direct_cursor),
        leak_tokens=tokens,
    )

    allowed = stack.enter_context(queue_fixture(domain, layout, tmp_path / "function-denied"))
    allowed_principal = allowed.principal()
    allowed.revoke("function", allowed.function.identity, "invoke")
    direct_page = allowed.read(queue_request())
    _refusal_case(
        allowed,
        "A3.function_denied_direct_allowed",
        lambda: allowed.invoke(principal=allowed_principal),
        leak_tokens=tokens,
    )
    expected_allowed = {"direct_rows": True, "count": len(_observe(allowed).active(PENDING))}
    observed_allowed = {"direct_rows": bool(direct_page.rows), "count": direct_page.count}
    _record(
        allowed,
        "A3.direct_remains_allowed",
        expected=expected_allowed,
        observed=observed_allowed,
        observer_digest=_observe(allowed).digest(),
        verdict="PASS" if expected_allowed == observed_allowed else "FAIL",
    )


def _report(domain: str, layout: str, vectors: list[dict[str, object]]) -> dict[str, object]:
    source_files = (
        "src/codology/read/set_read_contract.py",
        "src/codology/host/read/set_read_gate.py",
        "src/codology/adapters/sqlite/set_read.py",
        "src/codology/adapters/sqlite/set_read_active.py",
        "src/codology/host/authority/keys.py",
        "examples/domain_read/fixture.py",
    )
    hashes = {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in source_files}
    members = load_manifest().domain(domain).members
    return {
        "task_id": "S24-T02",
        "attempt_id": "T02-A1",
        "revision": {
            "source_revision": os.environ.get("CODOLOGY_SOURCE_REVISION", "unspecified"),
            "source_sha256": hashes,
        },
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "mode": "uv offline editable, real host/adapter gates",
        },
        "fixture": {
            "domain": domain,
            "layout": layout,
            "manifest_sha256": hashlib.sha256(
                (ROOT / "examples/domain_read/manifest.json").read_bytes()
            ).hexdigest(),
            "members": [[member.key.identity, member.key.version] for member in members],
            "observer": "separate mode=ro connection with query_only",
        },
        "vectors": vectors,
        "summary": {
            "evaluated": len(vectors),
            "passed": sum(item["verdict"] == "PASS" for item in vectors),
            "failed": sum(item["verdict"] == "FAIL" for item in vectors),
        },
    }


@pytest.mark.parametrize(
    ("domain", "layout"), _DOMAIN_LAYOUTS, ids=["-".join(pair) for pair in _DOMAIN_LAYOUTS]
)
def test_inbox_global_active_set(domain: str, layout: str, tmp_path: Path) -> None:
    _VECTORS.clear()
    with ExitStack() as stack:
        _run(domain, layout, tmp_path, stack)
    report = _report(domain, layout, list(_VECTORS))
    output = Path(
        os.environ.get(
            "CODOLOGY_T02_REPORT",
            str(ROOT / f"artifacts/sprint-24/t02-inbox-active-set-report-{domain}-{layout}.json"),
        )
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    failures = [item for item in _VECTORS if item["verdict"] != "PASS"]
    assert not failures, f"{domain}/{layout}: {failures}"


__all__: tuple[str, ...] = ()
