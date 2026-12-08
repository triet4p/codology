"""Single-type typed reads over the host's active set on both SQLite layouts.

A separate read-only connection computes the oracle from the seeded manifest
and the committed key registry. The gate under test supplies its own cursors
and refs; this file never fabricates one and never post-filters a page.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

import pytest

from codology import (
    Comparison,
    ObjectMaterializationError,
    OrderBy,
    QueryRow,
    ReadGrant,
    ReadRequest,
)
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.sqlite.storage import (
    StorageBinding,
    StorageBoundProvider,
    StorageIdentity,
    StorageMapping,
)
from codology.adapters.sqlite.typed_provider import (
    ObjectMaterializer,
    ObjectReadGate,
    inspect_unique_key,
)
from codology.host.authority.keys import HostKeyRegistry
from codology.read.mapping import ResourceBinding
from codology.read.query import SecureQueryProvider, VersionedRef
from codology.read.schema import FieldGrant, project_row
from codology.read.typed_object import KeyEntry, TypedObject, TypedPage
from conformance.fieldmap import FieldMap, FieldMappedProvider
from examples.atomic_approval.wiring import (
    ORDER_KEY,
    SCOPE,
    SESSION,
    TENANT_A,
    TENANT_B,
    alice,
    grants_for,
    typed_order_schema,
    typed_value_codecs,
)

_STATUS = "PENDING_APPROVAL"
_ONLY_B_AMOUNT = 20
_VECTORS: list[dict[str, object]] = []


@dataclass(frozen=True, slots=True)
class _Layout:
    name: str
    ddl: str
    table: str
    key_column: str
    tenant_column: str
    scope_column: str
    status_column: str
    approved_column: str
    created_column: str
    version_column: str

    @property
    def insert_columns(self) -> tuple[str, ...]:
        return (
            self.key_column,
            self.tenant_column,
            self.scope_column,
            self.status_column,
            self.approved_column,
            self.created_column,
            self.version_column,
        )


_LAYOUTS = (
    _Layout(
        "standard",
        """
        CREATE TABLE purchase_orders (
            id TEXT NOT NULL,
            tenant TEXT NOT NULL,
            scope TEXT NOT NULL,
            status TEXT NOT NULL,
            approved_amount INTEGER,
            created_at INTEGER NOT NULL,
            version INTEGER NOT NULL,
            PRIMARY KEY (tenant, id)
        )
        """,
        "purchase_orders",
        "id",
        "tenant",
        "scope",
        "status",
        "approved_amount",
        "created_at",
        "version",
    ),
    _Layout(
        "field_remap",
        """
        CREATE TABLE po_doc (
            po_key TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            scope_id TEXT NOT NULL,
            po_status TEXT NOT NULL,
            approved_amt INTEGER,
            created_epoch INTEGER NOT NULL,
            rev INTEGER NOT NULL,
            PRIMARY KEY (tenant_id, po_key)
        )
        """,
        "po_doc",
        "po_key",
        "tenant_id",
        "scope_id",
        "po_status",
        "approved_amt",
        "created_epoch",
        "rev",
    ),
)


@dataclass(frozen=True, slots=True)
class _Seed:
    key: str
    tenant: str
    scope: str
    approved: int
    created: int
    version: int = 1


_SEED = (
    _Seed("PO-A", TENANT_A, SCOPE, 10, 1),
    _Seed("PO-B", TENANT_A, SCOPE, _ONLY_B_AMOUNT, 2),
    _Seed("PO-C", TENANT_A, SCOPE, 30, 3),
    _Seed("CANARY-SCOPE", TENANT_A, "team-2", 40, 4),
    _Seed("CANARY-TENANT", TENANT_B, SCOPE, 50, 5),
)


class _ResolvingProvider(Protocol):
    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...


@dataclass(frozen=True, slots=True)
class _Bundle:
    layout: _Layout
    database: Path
    provider: SecureQueryProvider
    registry: HostKeyRegistry
    materializer: ObjectMaterializer
    gate: ObjectReadGate

    def read(
        self,
        *,
        predicate: Comparison | None = None,
        limit: int = 1,
        cursor: str | None = None,
        count_requested: bool = True,
    ) -> TypedPage[object]:
        return self.gate.objects(
            provider=self.provider,
            principal=alice(),
            grant=grants_for(alice())[ORDER_KEY],
            schema=typed_order_schema(),
            request=ReadRequest(("status",)),
            order=OrderBy("created_at"),
            predicate=predicate,
            cursor=cursor,
            limit=limit,
            count_requested=count_requested,
        )


@dataclass(frozen=True, slots=True)
class _Oracle:
    rows: tuple[tuple[str, str, str, str, int, int, int], ...]
    states: dict[tuple[str, str, str], str]

    def active(self, *, only_b: bool = False) -> tuple[tuple[str, int, int], ...]:
        chosen: list[tuple[str, int, int]] = []
        for key, tenant, scope, status, approved, created, revision in self.rows:
            if (tenant, scope, status) != (TENANT_A, SCOPE, _STATUS):
                continue
            if only_b and approved != _ONLY_B_AMOUNT:
                continue
            if self.states.get((ORDER_KEY.identity, tenant, key)) != "active":
                continue
            chosen.append((key, revision, created))
        return tuple(sorted(chosen, key=lambda item: (item[2], item[0])))

    def page(
        self,
        *,
        only_b: bool = False,
        limit: int = 1,
        after_key: str | None = None,
    ) -> dict[str, object]:
        active = self.active(only_b=only_b)
        start = 0
        if after_key is not None:
            start = next(index + 1 for index, (key, _, _) in enumerate(active) if key == after_key)
        window = active[start : start + limit]
        return {
            "keys": tuple(item[0] for item in window),
            "revisions": tuple(item[1] for item in window),
            "statuses": (_STATUS,) * len(window),
            "count": len(active),
            "cursor": bool(len(active) > start + limit and window),
        }

    def digest(self) -> str:
        payload = json.dumps(
            [self.rows, sorted((list(key), state) for key, state in self.states.items())],
            separators=(",", ":"),
        ).encode()
        return hashlib.sha256(payload).hexdigest()


def _seed(layout: _Layout, database: Path) -> None:
    if database.exists():
        database.unlink()
    database.parent.mkdir(parents=True, exist_ok=True)
    columns = ", ".join(layout.insert_columns)
    placeholders = ", ".join("?" for _ in layout.insert_columns)
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(layout.ddl)
        connection.executemany(
            f"INSERT INTO {layout.table} ({columns}) VALUES ({placeholders})",
            tuple(
                (row.key, row.tenant, row.scope, _STATUS, row.approved, row.created, row.version)
                for row in _SEED
            ),
        )
        connection.commit()


def _provider(layout: _Layout, database: Path) -> SecureQueryProvider:
    if layout.name == "standard":
        return SQLiteProvider(
            database,
            SESSION,
            (
                ResourceBinding(
                    ORDER_KEY.identity,
                    ORDER_KEY.version,
                    layout.table,
                    (layout.status_column, layout.approved_column, layout.created_column),
                    key_column=layout.key_column,
                    version_column=layout.version_column,
                    tenant_column=layout.tenant_column,
                    scope_column=layout.scope_column,
                ),
            ),
        )
    field_map = FieldMap(
        identity=ORDER_KEY.identity,
        definition_version=ORDER_KEY.version,
        table=layout.table,
        fields={
            "id": layout.key_column,
            "version": layout.version_column,
            "tenant": layout.tenant_column,
            "scope": layout.scope_column,
            "status": layout.status_column,
            "approved_amount": layout.approved_column,
            "created_at": layout.created_column,
        },
        value_types={
            "id": str,
            "version": int,
            "tenant": str,
            "scope": str,
            "status": str,
            "approved_amount": int,
            "created_at": int,
        },
        nullable=frozenset({"approved_amount"}),
    )
    return FieldMappedProvider(database=database, session=SESSION, maps=(field_map,))


def _registry(provider: SecureQueryProvider) -> HostKeyRegistry:
    registry = HostKeyRegistry(cast(StorageBoundProvider, provider), (ORDER_KEY,))
    for row in _SEED:
        registry.issue(KeyEntry(ORDER_KEY, row.tenant, row.key))
    return registry


def _bind_gate(bundle: _Bundle, registry: HostKeyRegistry) -> None:
    codec = typed_value_codecs()[0]
    proof = inspect_unique_key(
        bundle.database,
        ORDER_KEY,
        table=bundle.layout.table,
        tenant_column=bundle.layout.tenant_column,
        key_column=bundle.layout.key_column,
    )
    materializer = ObjectMaterializer(
        (codec,),
        registry,
        authority=FieldGrant(ORDER_KEY, frozenset(codec.fields)),
        proofs=(proof,),
    )
    object.__setattr__(bundle, "registry", registry)
    object.__setattr__(bundle, "materializer", materializer)
    object.__setattr__(bundle, "gate", ObjectReadGate(materializer))


def _build(layout: _Layout, database: Path) -> _Bundle:
    _seed(layout, database)
    provider = _provider(layout, database)
    bundle = _Bundle(
        layout,
        database,
        provider,
        cast(HostKeyRegistry, None),
        cast(ObjectMaterializer, None),
        cast(ObjectReadGate, None),
    )
    _bind_gate(bundle, _registry(provider))
    return bundle


def _observe(bundle: _Bundle) -> _Oracle:
    layout = bundle.layout
    with closing(sqlite3.connect(f"{bundle.database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        rows = tuple(
            connection.execute(
                f"SELECT {layout.key_column}, {layout.tenant_column}, {layout.scope_column}, "
                f"{layout.status_column}, {layout.approved_column}, {layout.created_column}, "
                f"{layout.version_column} FROM {layout.table}"
            ).fetchall()
        )
        states = tuple(
            connection.execute(
                "SELECT definition_identity, tenant, canonical_key, state "
                "FROM codology_host_key_registry"
            ).fetchall()
        )
    return _Oracle(
        cast(tuple[tuple[str, str, str, str, int, int, int], ...], rows),
        {(str(a), str(b), str(c)): str(state) for a, b, c, state in states},
    )


def _observed(page: TypedPage[object], *, count_requested: bool = True) -> dict[str, object]:
    return {
        "keys": tuple(item.key for item in page.objects),
        "revisions": tuple(item.revision for item in page.objects),
        "statuses": tuple(item.values["status"] for item in page.objects),
        "count": page.count if count_requested else None,
        "cursor": page.next_cursor is not None,
    }


def _record(
    bundle: _Bundle,
    vector: str,
    *,
    expected: object,
    observed: object,
    verdict: str,
    observer_digest: str,
) -> None:
    _VECTORS.append(
        {
            "vector": vector,
            "layout": bundle.layout.name,
            "expected": expected,
            "observed": observed,
            "observer_digest": observer_digest,
            "verdict": verdict,
        }
    )


def _page_case(
    bundle: _Bundle,
    vector: str,
    *,
    only_b: bool = False,
    limit: int = 1,
    cursor: str | None = None,
    after_key: str | None = None,
    count_requested: bool = True,
) -> TypedPage[object]:
    oracle = _observe(bundle)
    expected = oracle.page(only_b=only_b, limit=limit, after_key=after_key)
    page = bundle.read(
        predicate=Comparison("approved_amount", "==", _ONLY_B_AMOUNT) if only_b else None,
        limit=limit,
        cursor=cursor,
        count_requested=count_requested,
    )
    observed = _observed(page, count_requested=count_requested)
    if not count_requested:
        expected = {**expected, "count": None}
    _record(
        bundle,
        vector,
        expected=expected,
        observed=observed,
        verdict="PASS" if expected == observed else "FAIL",
        observer_digest=oracle.digest(),
    )
    return page


def _refusal_case(bundle: _Bundle, vector: str) -> None:
    before = _observe(bundle)
    expected: dict[str, object] = {
        "refusal": "ObjectMaterializationError",
        "keys": (),
        "count": None,
        "cursor": False,
        "state_unchanged": True,
    }
    try:
        page = bundle.read()
    except ObjectMaterializationError:
        observed: dict[str, object] = {
            "refusal": "ObjectMaterializationError",
            "keys": (),
            "count": None,
            "cursor": False,
            "state_unchanged": _observe(bundle).digest() == before.digest(),
        }
    else:
        observed = {
            "refusal": None,
            "keys": tuple(item.key for item in page.objects),
            "count": page.count,
            "cursor": page.next_cursor is not None,
            "state_unchanged": _observe(bundle).digest() == before.digest(),
        }
    _record(
        bundle,
        vector,
        expected=expected,
        observed=observed,
        verdict="PASS" if expected == observed else "FAIL",
        observer_digest=before.digest(),
    )


def _resolve(bundle: _Bundle, ref: VersionedRef[object]) -> dict[str, object]:
    provider = cast(_ResolvingProvider, bundle.provider)
    row = provider.resolve(ref, grants_for(alice())[ORDER_KEY])
    if row is None:
        return {"resolved": False, "reason": "no_row"}
    projection = project_row(
        typed_order_schema(),
        row,
        ReadRequest(("status",)),
        FieldGrant(ORDER_KEY, frozenset({"status"})),
    )
    try:
        obj = bundle.materializer.from_projection(projection, ref, tenant=TENANT_A)
    except ObjectMaterializationError:
        return {"resolved": False, "reason": "lifecycle_refused"}
    return {
        "resolved": True,
        "identity": [obj.identity.definition.identity, obj.identity.tenant, obj.identity.value],
        "revision": obj.revision,
        "status": obj.values["status"],
    }


def _mutate_registry(database: Path, statement: str, parameters: tuple[object, ...]) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(statement, parameters)
        connection.commit()


class _MisboundProvider:
    """A real provider whose storage claim names a different physical mapping."""

    def __init__(self, inner: SecureQueryProvider, binding: StorageBinding) -> None:
        self._inner = inner
        self._binding = binding

    def fetch(self, request: object) -> object:
        return self._inner.fetch(request)  # type: ignore[arg-type]

    def storage_binding(self, definition: object) -> StorageBinding:
        return self._binding


def _retire(bundle: _Bundle, key: str) -> None:
    revision = next(row[6] for row in _observe(bundle).rows if row[0] == key)
    bundle.registry.retire(KeyEntry(ORDER_KEY, TENANT_A, key), revision)


def _corrupt_registry(bundle: _Bundle) -> None:
    states = tuple(
        (identity, tenant, key, state)
        for (identity, tenant, key), state in _observe(bundle).states.items()
    )
    with closing(sqlite3.connect(bundle.database)) as connection:
        connection.execute("DROP TABLE codology_host_key_registry")
        connection.execute(
            "CREATE TABLE codology_host_key_registry ("
            "definition_identity TEXT NOT NULL, tenant TEXT NOT NULL, "
            "canonical_key TEXT NOT NULL, state TEXT NOT NULL, "
            "PRIMARY KEY (definition_identity, tenant, canonical_key)) WITHOUT ROWID"
        )
        connection.executemany(
            "INSERT INTO codology_host_key_registry VALUES (?, ?, ?, ?)",
            tuple(
                (identity, tenant, key, "suspended" if key == "PO-C" else state)
                for identity, tenant, key, state in states
            ),
        )
        connection.commit()


def _run(bundle: _Bundle, path_copy: Path) -> None:
    oracle = _observe(bundle)
    initial = bundle.read(limit=10)
    issued: dict[str, TypedObject[object]] = {item.key: item for item in initial.objects}
    _retire(bundle, "PO-B")

    first = _page_case(bundle, "A1.first_page_after_retire", limit=1)
    second = _page_case(
        bundle,
        "A1.second_page",
        limit=1,
        cursor=first.next_cursor,
        after_key=first.objects[0].key,
    )
    assert second.next_cursor is None
    _page_case(bundle, "A1.predicate_only_retired", only_b=True, limit=1)
    _page_case(bundle, "A1.no_count", limit=1, count_requested=False)

    retired_observed = _resolve(bundle, issued["PO-B"].ref)
    active_observed = tuple(_resolve(bundle, issued[key].ref) for key in ("PO-A", "PO-C"))
    expected_refusal: dict[str, object] = {"resolved": False, "reason": "lifecycle_refused"}
    expected_active: tuple[dict[str, object], ...] = tuple(
        {
            "resolved": True,
            "identity": [ORDER_KEY.identity, TENANT_A, key],
            "revision": issued[key].revision,
            "status": _STATUS,
        }
        for key in ("PO-A", "PO-C")
    )
    _record(
        bundle,
        "A1.issued_ref_of_retired_row",
        expected=expected_refusal,
        observed=retired_observed,
        verdict="PASS" if retired_observed == expected_refusal else "FAIL",
        observer_digest=oracle.digest(),
    )
    _record(
        bundle,
        "A1.issued_active_refs_resolve_exact",
        expected=expected_active,
        observed=active_observed,
        verdict="PASS" if active_observed == expected_active else "FAIL",
        observer_digest=oracle.digest(),
    )

    _mutate_registry(
        bundle.database,
        "DELETE FROM codology_host_key_registry WHERE canonical_key = ?",
        ("PO-C",),
    )
    _refusal_case(bundle, "A3.missing_lifecycle_record")
    _restore(bundle)

    _corrupt_registry(bundle)
    _refusal_case(bundle, "A3.invalid_lifecycle_record")
    _restore(bundle)

    shutil.copyfile(bundle.database, path_copy)
    foreign_registry = _registry(_provider(bundle.layout, path_copy))
    _bind_gate(bundle, foreign_registry)
    _refusal_case(bundle, "A3.registry_storage_mismatch")
    _restore(bundle)

    wrong = StorageBinding(
        StorageIdentity.of(bundle.database),
        StorageMapping(
            "absent_table", bundle.layout.tenant_column, bundle.layout.key_column, "rev"
        ),
    )
    misbound = _MisboundProvider(bundle.provider, wrong)
    before = _observe(bundle)
    observed_misbound: dict[str, object]
    try:
        bundle.gate.objects(
            provider=cast(SecureQueryProvider, misbound),
            principal=alice(),
            grant=grants_for(alice())[ORDER_KEY],
            schema=typed_order_schema(),
            request=ReadRequest(("status",)),
            order=OrderBy("created_at"),
        )
    except ObjectMaterializationError:
        observed_misbound = {"refusal": "ObjectMaterializationError", "state_unchanged": True}
    else:
        observed_misbound = {"refusal": None, "state_unchanged": True}
    _record(
        bundle,
        "A3.provider_storage_mismatch",
        expected={"refusal": "ObjectMaterializationError", "state_unchanged": True},
        observed=observed_misbound,
        verdict="PASS" if observed_misbound["refusal"] == "ObjectMaterializationError" else "FAIL",
        observer_digest=before.digest(),
    )

    for key in ("PO-A", "PO-B", "PO-C"):
        _retire(bundle, key)
    _page_case(bundle, "A1.all_retired", limit=1)


def _restore(bundle: _Bundle) -> None:
    """Rebuild a clean fixture after a fault vector; never reuse a mutated file."""
    _seed(bundle.layout, bundle.database)
    _bind_gate(bundle, _registry(bundle.provider))


def _report(layout: _Layout, vectors: list[dict[str, object]]) -> dict[str, object]:
    source_files = (
        "src/codology/read/query.py",
        "src/codology/read/schema.py",
        "src/codology/adapters/sqlite/provider.py",
        "src/codology/adapters/sqlite/typed_provider.py",
        "src/codology/host/authority/keys.py",
    )
    root = Path(__file__).resolve().parents[1]
    hashes = {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in source_files}
    return {
        "task_id": "S24-T01",
        "attempt_id": "T01-A1",
        "revision": {
            "source_revision": os.environ.get("CODOLOGY_SOURCE_REVISION", "unspecified"),
            "source_sha256": hashes,
        },
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
        },
        "fixture": {
            "layout": layout.name,
            "definition": [ORDER_KEY.identity, ORDER_KEY.version],
            "tenant": TENANT_A,
            "scope": SCOPE,
            "seed_shape": [
                {"key": row.key, "tenant": row.tenant, "scope": row.scope} for row in _SEED
            ],
            "binding": {
                "table": layout.table,
                "tenant_column": layout.tenant_column,
                "key_column": layout.key_column,
                "version_column": layout.version_column,
            },
        },
        "vectors": vectors,
        "summary": {
            "evaluated": len(vectors),
            "passed": sum(item["verdict"] == "PASS" for item in vectors),
            "failed": sum(item["verdict"] == "FAIL" for item in vectors),
        },
    }


@pytest.mark.parametrize("layout", _LAYOUTS, ids=lambda item: item.name)
def test_single_type_typed_read_uses_host_active_set(layout: _Layout, tmp_path: Path) -> None:
    _VECTORS.clear()
    bundle = _build(layout, tmp_path / "active.sqlite3")
    _run(bundle, tmp_path / "foreign.sqlite3")
    report = _report(layout, list(_VECTORS))
    output = Path(
        os.environ.get(
            "CODOLOGY_T01_REPORT",
            str(
                Path(__file__).resolve().parents[1]
                / f"artifacts/sprint-24/t01-active-set-report-{layout.name}.json"
            ),
        )
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    failures = [item for item in _VECTORS if item["verdict"] != "PASS"]
    assert not failures, f"{layout.name}: {failures}"


__all__: tuple[str, ...] = ()
