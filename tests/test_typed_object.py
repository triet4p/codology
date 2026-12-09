"""Focused checks for typed object materialization at the authorized read boundary.

The runtime surface lives in ``codology.read.typed_object``. The renamed-column
fixture reused here is a conformance/demo utility; declarations, public API
calls and the provider are the shipped runtime path.
"""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import shutil
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from codology import (
    BoundAction,
    Capability,
    DefinitionKey,
    Deployment,
    Enlistment,
    FieldGrant,
    FieldSpec,
    FieldValueRejected,
    KeyEntry,
    KeyLedger,
    LinkedDeclarations,
    LogicalKey,
    LogicalSchema,
    MinorMoney,
    ModuleDeclarations,
    ObjectMaterializationError,
    OrderBy,
    Principal,
    ProjectionRefused,
    Provider,
    QueryPage,
    QueryRequest,
    QueryRow,
    ReadRequest,
    SecureQueryProvider,
    TypedObject,
    TypedPage,
    VersionedRef,
    bind_action,
    link,
    load,
    query,
    snapshot,
)
from codology.actions.engine import HandlerCtx, ResolvedObject, ScopedEngineProvider, invoke
from codology.adapters.sqlite.provider import DuplicateKey
from codology.adapters.sqlite.storage import StorageBinding, StorageMapping
from codology.adapters.sqlite.typed_provider import (
    KeyUniquenessProof,
    ObjectMaterializer,
    inspect_unique_key,
)
from codology.adapters.value_codec import ValueCodec
from codology.declarations import Action, Module, ObjectRef
from codology.host.authority.keys import HostKeyRegistry
from codology.read.query import ReadDenied, issue_provenance
from codology.read.schema import project_row, query_projection
from codology.read.typed_object import (
    _SEAL,
)
from examples.atomic_approval.consumer import find_orders, typed_objects
from examples.atomic_approval.wiring import (
    BUDGET_KEY,
    ORDER_KEY,
    READ_ORDER,
    SCOPE,
    SESSION,
    TENANT_A,
    TENANT_B,
    alice,
    grants_for,
    provision_typed_keys,
    typed_read_gate,
    typed_value_codecs,
)
from examples.procurement_finance import runtime
from tests.test_temporal_value_codec import (
    _TEMPORAL_SCHEMA,
    _build_database,
    _change,
    _provider,
)

_OBSERVED: list[dict[str, str]] = []
_HANDLER_STATE: dict[str, ObjectMaterializer] = {}


class ObserveOrder(Action):
    """A real declared action whose handler materializes its resolved object."""

    identity = "typed.observe_order"
    version = "1.0.0"
    order: ObjectRef[runtime.PurchaseOrder]
    reads = (runtime.PurchaseOrder,)
    writes = (runtime.PurchaseOrder,)
    permission = READ_ORDER

    def handler(self, ctx: HandlerCtx, order: runtime.PurchaseOrder) -> None:
        resolved = cast(ResolvedObject[runtime.PurchaseOrder], order)
        handler_materializer = _HANDLER_STATE["materializer"]
        typed = handler_materializer.from_resolved(resolved)
        _OBSERVED.append({name: type(value).__name__ for name, value in typed.values.items()})
        ctx.require(
            typed.identity == LogicalKey(ORDER_KEY, TENANT_A, "PO-1"), reason="identity_mismatch"
        )
        ctx.uow.register_mutation(order, status=typed.status, expectedVersion=resolved.version)


class Observed(Module):
    """Owner of the observe action and the order type it reads."""

    identity = "typed"
    version = "1.0.0"
    exports = (runtime.PurchaseOrder, ObserveOrder)


def pytest_runtest_setup() -> None:
    _OBSERVED.clear()


def _order_codec() -> ValueCodec:
    return typed_value_codecs()[0]


def _schema() -> LogicalSchema:
    return LogicalSchema(
        ORDER_KEY,
        runtime.PurchaseOrder,
        {
            name: FieldSpec(spec.validator, required=spec.required, nullable=spec.nullable)
            for name, spec in _order_codec().fields.items()
        },
    )


def _authority(names: tuple[str, ...] | None = None) -> FieldGrant:
    fields = _order_codec().fields
    return FieldGrant(ORDER_KEY, frozenset(names if names is not None else fields))


def _keys() -> KeyLedger:
    return KeyLedger(
        (
            KeyEntry(ORDER_KEY, TENANT_A, "PO-1"),
            KeyEntry(ORDER_KEY, TENANT_A, "PO-2"),
            KeyEntry(ORDER_KEY, TENANT_B, "PO-9"),
            KeyEntry(ORDER_KEY, TENANT_B, "PO-1"),
            KeyEntry(BUDGET_KEY, TENANT_A, "B-1"),
            KeyEntry(BUDGET_KEY, TENANT_A, "PO-1"),
            KeyEntry(BUDGET_KEY, TENANT_B, "B-1"),
        )
    )


def _host_keys(database: Path) -> HostKeyRegistry:
    registry = HostKeyRegistry(_provider(database), (ORDER_KEY, BUDGET_KEY))
    for entry in _keys().entries:
        registry.issue(entry)
    return registry


def _proof(database: Path) -> KeyUniquenessProof:
    codec = _order_codec()
    return inspect_unique_key(
        database,
        ORDER_KEY,
        table=codec.table,
        tenant_column="tenant_id",
        key_column="po_key",
    )


def _materializer(
    database: Path,
    *,
    authority: FieldGrant | None = None,
    keys: KeyLedger | HostKeyRegistry | None = None,
) -> ObjectMaterializer:
    return ObjectMaterializer(
        (_order_codec(),),
        keys if keys is not None else _host_keys(database),
        authority=authority if authority is not None else _authority(),
        proofs=(_proof(database),),
    )


def _read(
    database: Path,
    materializer: ObjectMaterializer | None = None,
    authority: FieldGrant | None = None,
    names: tuple[str, ...] | None = None,
    *,
    limit: int = 20,
    cursor: str | None = None,
    provider: SecureQueryProvider | None = None,
    schema: LogicalSchema | None = None,
) -> TypedPage[object]:
    principal = alice()
    selected = names if names is not None else tuple(_order_codec().fields)
    return (materializer or _materializer(database, authority=authority)).query_objects(
        provider=provider if provider is not None else _provider(database),
        principal=principal,
        grant=grants_for(principal)[ORDER_KEY],
        schema=schema if schema is not None else _schema(),
        request=ReadRequest(selected),
        order=OrderBy("created_at"),
        limit=limit,
        cursor=cursor,
        count_requested=True,
    )


def _copy_without_key_constraint(source: Path, target: Path) -> Path:
    """A real copy with the same rows and DDL except the key constraint."""
    shutil.copyfile(source, target)
    order_ddl = _TEMPORAL_SCHEMA.split("CREATE TABLE budget_doc")[0].replace(
        ",\n    PRIMARY KEY (tenant_id, po_key)", ""
    )
    with closing(sqlite3.connect(target)) as connection:
        rows = connection.execute("SELECT * FROM po_doc ORDER BY po_key").fetchall()
        connection.execute("DROP TABLE po_doc")
        connection.executescript(order_ddl)
        connection.executemany(
            f"INSERT INTO po_doc VALUES ({', '.join('?' for _ in rows[0])})", rows
        )
        connection.commit()
    return target


class _MisboundProvider:
    """A real provider whose declared storage mapping is the wrong one."""

    def __init__(self, inner: object, binding: StorageBinding) -> None:
        self._inner = cast(SecureQueryProvider, inner)
        self._binding = binding

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        return self._inner.fetch(request)

    def storage_binding(self, definition: DefinitionKey) -> StorageBinding:
        return self._binding


class _OpaqueProvider:
    """A real provider that cannot declare its storage identity."""

    def __init__(self, inner: object) -> None:
        self._inner = cast(SecureQueryProvider, inner)

    def fetch(self, request: QueryRequest) -> QueryPage[object]:
        return self._inner.fetch(request)


def _bound_observe() -> tuple[LinkedDeclarations, DefinitionKey, BoundAction]:
    linked = link(
        load(
            ModuleDeclarations(Observed, (runtime.PurchaseOrder, ObserveOrder)),
            ModuleDeclarations(
                runtime.Finance, (runtime.Budget, runtime.BudgetLimit, runtime.ReserveBudget)
            ),
        )
    )
    action = DefinitionKey(cast(str, ObserveOrder.identity), cast(str, ObserveOrder.version))
    deployment = Deployment(
        providers=(Provider("orders-db", "sqlite", frozenset({Capability.ATOMIC_TRANSACTION})),),
        enlistments=(Enlistment(ORDER_KEY.identity, "orders-db", SESSION),),
        delegations=(),
    )
    return linked, action, bind_action(snapshot(linked), deployment, action)


def test_typed_objects_carry_exact_codec_types_and_logical_identity(tmp_path: Path) -> None:
    page = _read(_build_database(tmp_path / "read.sqlite3"))
    assert isinstance(page, TypedPage)
    assert page.count == 2
    assert [obj.key for obj in page.objects] == ["PO-1", "PO-2"]

    obj = page.objects[0]
    assert isinstance(obj, TypedObject)
    assert obj.definition == ORDER_KEY
    assert obj.tenant == TENANT_A
    assert obj.definition.version == "1.0.0"
    assert type(obj.revision) is int and obj.revision == 1
    assert type(obj.definition.version) is str
    assert obj.identity == LogicalKey(ORDER_KEY, TENANT_A, "PO-1")
    assert type(obj.status) is str
    assert type(obj.active) is bool
    assert obj.approved_amount is None
    assert type(obj.created_at) is datetime and obj.created_at.tzinfo is UTC
    assert type(obj.effective_on) is date and type(obj.effective_on) is not datetime
    assert type(obj.settlement_window) is timedelta
    assert obj.settlement_amount == MinorMoney("USD", 123_456)
    assert type(obj.discount_rate) is Decimal and obj.discount_rate == Decimal("12.50")
    assert "created_epoch" not in obj.values and "po_status" not in obj.values
    assert "version" not in obj.values and "tenant" not in obj.values
    assert "PO-1" not in repr(obj) and TENANT_A not in repr(obj)
    assert type(obj.ref).__name__ == "VersionedRef"
    assert obj.ref.key == obj.key and obj.ref.instance_version == obj.revision


def test_provider_row_projection_and_handler_share_semantic_types(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "paths.sqlite3")
    provider = _provider(database)
    principal = alice()
    grants = grants_for(principal)
    materializer = _materializer(database)
    names = ("status", "active", "created_at")

    page = materializer.query_objects(
        provider=provider,
        principal=principal,
        grant=grants[ORDER_KEY],
        schema=_schema(),
        request=ReadRequest(names),
        order=OrderBy("created_at"),
        count_requested=True,
    )
    projected = page.objects[0]
    assert set(projected.values) == set(names)
    assert "approved_amount" not in projected.values
    assert projected.values["active"] is True
    assert type(projected.created_at) is datetime

    full = _read(_build_database(tmp_path / "full.sqlite3")).objects[0]
    from_row = materializer.from_row(find_orders(provider, principal, grants).rows[0])
    projected_page = query_projection(
        provider=provider,
        principal=principal,
        grant=grants[ORDER_KEY],
        schema=_schema(),
        request=ReadRequest(names),
        authority=_authority(),
        order=OrderBy("created_at"),
    ).rows[0]
    from_projected = materializer.from_projection(projected_page.projection, projected_page.ref)
    for name in names:
        assert type(from_row.values[name]) is type(projected.values[name])
        assert from_projected.values[name] == projected.values[name]
    assert from_row.identity == full.identity
    assert from_row.revision == full.revision
    assert from_row.codec_revision == full.codec_revision


def test_actual_handler_materializes_the_same_typed_object(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "handler.sqlite3")
    _HANDLER_STATE["materializer"] = _materializer(database)
    provider = _provider(database)
    principal = alice()
    grants = grants_for(principal)
    ref: VersionedRef[object] = find_orders(provider, principal, grants).rows[0].as_ref()
    linked, action, bound = _bound_observe()
    result = invoke(
        linked=linked,
        action=action,
        bound=bound,
        provider=cast(ScopedEngineProvider, provider),
        principal=principal,
        grants=grants,
        parameters={"order": ref},
    )
    assert result.attempt.code == "COMMITTED"

    read_types = {
        name: type(value).__name__
        for name, value in _read(_build_database(tmp_path / "compare.sqlite3"))
        .objects[0]
        .values.items()
    }
    assert len(_OBSERVED) == 1 and _OBSERVED[0] == read_types


def test_unique_key_proof_is_required_and_duplicates_fail_closed(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "proof.sqlite3")
    _ = _proof(database)

    twins = _build_database(tmp_path / "twins.sqlite3")
    with closing(sqlite3.connect(twins)) as connection:
        connection.execute("DROP TABLE po_doc")
        order_ddl = _TEMPORAL_SCHEMA.split("CREATE TABLE budget_doc")[0].replace(
            ",\n    PRIMARY KEY (tenant_id, po_key)", ""
        )
        connection.executescript(order_ddl)
        connection.executemany(
            "INSERT INTO po_doc (po_key, tenant_id, scope_id, po_status, approved_amt, "
            "created_epoch, rev, po_active, po_settlement_minor, po_discount_coeff, "
            "po_effective_day, po_window_us) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (("DUP", TENANT_A, SCOPE, "PENDING_APPROVAL", None, 1, 1, 1, 0, 0, 0, 0),) * 2,
        )
        connection.commit()
    with pytest.raises(ObjectMaterializationError) as unproven:
        _proof(twins)
    assert "DUP" not in str(unproven.value)
    with pytest.raises(ObjectMaterializationError):
        _materializer(twins)

    sparse = KeyLedger((KeyEntry(BUDGET_KEY, TENANT_A, "B-1"),))
    with pytest.raises(ObjectMaterializationError) as missing:
        _read(database, materializer=_materializer(database, keys=sparse))
    assert "PO-1" not in str(missing.value) and TENANT_A not in str(missing.value)
    with pytest.raises(ObjectMaterializationError) as duplicate:
        KeyLedger((KeyEntry(ORDER_KEY, TENANT_A, "PO-1"), KeyEntry(ORDER_KEY, TENANT_A, "PO-1")))
    assert "PO-1" not in str(duplicate.value)
    with pytest.raises(ObjectMaterializationError):
        _read(twins)
    with pytest.raises(DuplicateKey):
        query(
            provider=_provider(twins),
            principal=alice(),
            grant=grants_for(alice())[ORDER_KEY],
            from_=ORDER_KEY,
            target=runtime.PurchaseOrder,
            order=OrderBy("created_at"),
        )


def test_partial_index_is_not_a_proof_and_stale_ddl_refuses(tmp_path: Path) -> None:
    partial = _build_database(tmp_path / "partial.sqlite3")
    order_ddl = _TEMPORAL_SCHEMA.split("CREATE TABLE budget_doc")[0].replace(
        ",\n    PRIMARY KEY (tenant_id, po_key)", ""
    )
    with closing(sqlite3.connect(partial)) as connection:
        connection.execute("DROP TABLE po_doc")
        connection.executescript(order_ddl)
        connection.execute(
            "CREATE UNIQUE INDEX po_partial ON po_doc(tenant_id, po_key) "
            "WHERE tenant_id != 'excluded'"
        )
        connection.commit()
    with pytest.raises(ObjectMaterializationError) as refused:
        _proof(partial)
    assert "excluded" not in str(refused.value) and "po_partial" not in str(refused.value)

    database = _build_database(tmp_path / "stale.sqlite3")
    proof = _proof(database)
    assert proof.matches_storage()
    stale_materializer = ObjectMaterializer(
        (_order_codec(),), _keys(), authority=_authority(), proofs=(proof,)
    )
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("DROP TABLE po_doc")
        connection.executescript(order_ddl)
        connection.execute(
            "INSERT INTO po_doc (po_key, tenant_id, scope_id, po_status, approved_amt, "
            "created_epoch, rev, po_active, po_settlement_minor, po_discount_coeff, "
            "po_effective_day, po_window_us) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("PO-1", TENANT_A, SCOPE, "PENDING_APPROVAL", None, 1, 1, 1, 0, 0, 0, 0),
        )
        connection.commit()
    assert not proof.matches_storage()
    with pytest.raises(ObjectMaterializationError):
        _read(database, materializer=stale_materializer)


def test_uniqueness_holds_across_pages_requests_and_threads(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "across.sqlite3")
    first = _read(database, limit=1)
    assert len(first.objects) == 1 and first.next_cursor is not None
    second = _read(database, limit=1, cursor=first.next_cursor)
    assert len(second.objects) == 1
    assert {obj.key for obj in first.objects}.isdisjoint(obj.key for obj in second.objects)

    with ThreadPoolExecutor(max_workers=4) as pool:

        def _repeat(index: int) -> TypedPage[object]:
            return _read(database)

        pages = list(pool.map(_repeat, range(8)))
    keys = [obj.key for page in pages for obj in page.objects]
    assert all(len({obj.key for obj in page.objects}) == len(page.objects) for page in pages)
    assert Counter(keys) == {"PO-1": 8, "PO-2": 8}


def test_caller_cannot_supply_authority_or_ledger_at_read_time(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "authority.sqlite3")
    narrow = _materializer(database, authority=_authority(("active",)))
    forged = QueryRow.issue(
        ORDER_KEY,
        "PO-1",
        1,
        {"status": "PENDING_APPROVAL", "tax_id": "SECRET"},
        provenance=issue_provenance(TENANT_A, (SCOPE,)),
    )
    with pytest.raises(ObjectMaterializationError) as denied:
        narrow.from_row(forged)
    assert "SECRET" not in str(denied.value) and "tax_id" not in str(denied.value)

    principal = alice()
    provider = _provider(database)
    gate = typed_read_gate(provider, keys=provision_typed_keys(provider))
    with pytest.raises(ReadDenied):
        gate.objects(
            provider=provider,
            principal=Principal("viewer", TENANT_A, frozenset()),
            grant=grants_for(principal)[ORDER_KEY],
            schema=_schema(),
            request=ReadRequest(("status",)),
            order=OrderBy("created_at"),
        )


def test_projection_ref_binding_rejects_mixed_rows(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "binding.sqlite3")
    principal = alice()
    rows = find_orders(_provider(database), principal, grants_for(principal)).rows
    projection = project_row(_schema(), rows[0], ReadRequest(("status",)), _authority(("status",)))
    with pytest.raises(ObjectMaterializationError):
        _materializer(database).from_projection(projection, rows[1].as_ref())


@pytest.mark.parametrize("contract", ("required", "nullable"))
def test_typed_projection_refuses_schema_codec_contract_drift_before_provider_access(
    tmp_path: Path, contract: str
) -> None:
    database = _build_database(tmp_path / f"{contract}.sqlite3")
    schema = _schema()
    fields = dict(schema.fields)
    active = fields["active"]
    fields["active"] = FieldSpec(
        active.accepts,
        required=not active.required if contract == "required" else active.required,
        nullable=not active.nullable if contract == "nullable" else active.nullable,
    )
    drifted = LogicalSchema(ORDER_KEY, runtime.PurchaseOrder, fields)

    with pytest.raises(ObjectMaterializationError, match="typed codec binding"):
        _read(
            database,
            schema=drifted,
            names=("active",),
            provider=cast(SecureQueryProvider, object()),
        )


def test_seal_forgery_cannot_gain_data_without_a_live_grant(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "seal.sqlite3")
    forged: TypedObject[object] = TypedObject(
        ORDER_KEY,
        "PO-1",
        TENANT_A,
        1,
        {"status": "PENDING_APPROVAL"},
        _SEAL,
        issue_provenance(TENANT_A, (SCOPE,)),
        1,
    )
    assert forged.ref.key == "PO-1"  # seal is a misuse guard, not an authority
    linked, action, bound = _bound_observe()
    result = invoke(
        linked=linked,
        action=action,
        bound=bound,
        provider=cast(ScopedEngineProvider, _provider(database)),
        principal=Principal("viewer", TENANT_A, frozenset()),
        grants=grants_for(Principal("viewer", TENANT_A, frozenset())),
        parameters={"order": forged.ref},
    )
    assert result.attempt.code == "DENIED"


def test_same_key_in_another_type_or_tenant_is_a_distinct_identity(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "scope.sqlite3")
    provider = _provider(database)
    other = Principal("outsider-b", TENANT_B, frozenset({READ_ORDER}))
    grants = grants_for(other, scopes=(SCOPE, "team-2"))
    page = _materializer(database).query_objects(
        provider=provider,
        principal=other,
        grant=grants[ORDER_KEY],
        schema=_schema(),
        request=ReadRequest(("status",)),
        order=OrderBy("created_at"),
    )
    assert {obj.key for obj in page.objects} == {"PO-1", "PO-9"}
    cross = next(obj for obj in page.objects if obj.key == "PO-1")
    assert cross.identity == LogicalKey(ORDER_KEY, TENANT_B, "PO-1")
    assert cross.identity != LogicalKey(BUDGET_KEY, TENANT_A, "PO-1")

    tenant_a_row = find_orders(provider, alice(), grants_for(alice())).rows[0]
    with pytest.raises(ObjectMaterializationError):
        _materializer(database).from_row(tenant_a_row, tenant=TENANT_B)


def test_corruption_and_denied_fields_refuse_without_leaking_values(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "corrupt.sqlite3")
    _change(database, "po_active", 2, "PO-2")
    with pytest.raises(FieldValueRejected) as corrupt:
        _read(database)
    text = str(corrupt.value)
    assert "po_active" not in text and TENANT_A not in text

    denied = _authority(("status",))
    with pytest.raises(ProjectionRefused) as refused:
        _read(_build_database(tmp_path / "denied.sqlite3"), authority=denied)
    assert "created_at" not in str(refused.value)

    row = find_orders(
        _provider(_build_database(tmp_path / "row.sqlite3")), alice(), grants_for(alice())
    ).rows[0]
    with pytest.raises(ObjectMaterializationError):
        _materializer(tmp_path / "row.sqlite3", authority=denied).from_row(row)


def test_issued_object_is_immutable_and_performs_no_lazy_provider_work(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "typed.sqlite3")
    obj = _read(database).objects[0]
    with pytest.raises(TypeError):
        obj.values["status"] = "MUTATED"  # type: ignore[index]
    with pytest.raises(AttributeError):
        _ = obj.tax_id

    database.unlink()
    assert obj.status == "PENDING_APPROVAL"
    assert type(obj.settlement_amount) is MinorMoney
    assert obj.ref.key == "PO-1"

    no_grant = Principal("viewer", TENANT_A, frozenset())
    linked, action, bound = _bound_observe()
    result = invoke(
        linked=linked,
        action=action,
        bound=bound,
        provider=cast(ScopedEngineProvider, _provider(_build_database(tmp_path / "deny.sqlite3"))),
        principal=no_grant,
        grants=grants_for(no_grant),
        parameters={"order": obj.ref},
    )
    assert result.attempt.code == "DENIED"


def test_shipped_consumer_exposes_typed_objects_through_host_gate(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "consumer.sqlite3")
    principal = alice()
    provider = _provider(database)
    page = typed_objects(
        provider,
        principal,
        grants_for(principal),
        gate=typed_read_gate(provider, keys=provision_typed_keys(provider)),
    )
    assert page.count == 2
    obj = page.objects[0]
    assert obj.identity == LogicalKey(ORDER_KEY, TENANT_A, "PO-1")
    assert type(obj.active) is bool
    assert type(obj.settlement_amount) is MinorMoney
    assert type(obj.discount_rate) is Decimal


def test_retired_host_key_is_excluded_from_typed_active_set(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "retired-key.sqlite3")
    principal = alice()
    provider = _provider(database)
    keys = provision_typed_keys(provider)
    issued = typed_objects(
        provider, principal, grants_for(principal), gate=typed_read_gate(provider, keys=keys)
    )
    retired_ref = next(item.ref for item in issued.objects if item.key == "PO-1")
    keys.retire(KeyEntry(ORDER_KEY, TENANT_A, "PO-1"), expected_revision=1)

    page = typed_objects(
        provider,
        principal,
        grants_for(principal),
        gate=typed_read_gate(provider, keys=keys),
    )
    assert {item.key for item in page.objects} == {"PO-2"}
    assert page.count == 1
    assert page.next_cursor is None
    row = provider.resolve(retired_ref, grants_for(principal)[ORDER_KEY])
    assert row is not None
    projection = project_row(_schema(), row, ReadRequest(("status",)), _authority(("status",)))
    with pytest.raises(ObjectMaterializationError):
        _materializer(database, keys=keys).from_projection(projection, retired_ref)


def test_proof_from_one_database_does_not_certify_an_unconstrained_database(
    tmp_path: Path,
) -> None:
    source = _build_database(tmp_path / "constrained.sqlite3")
    other = _copy_without_key_constraint(source, tmp_path / "unconstrained.sqlite3")
    with pytest.raises(ObjectMaterializationError):
        _proof(other)
    with pytest.raises(ObjectMaterializationError):
        _read(other, materializer=_materializer(source))

    provider = _provider(source)
    gate = typed_read_gate(provider, keys=provision_typed_keys(provider))
    with pytest.raises(ObjectMaterializationError):
        typed_objects(_provider(other), alice(), grants_for(alice()), gate=gate)


def test_identical_ddl_in_a_separate_database_is_not_the_same_proof(tmp_path: Path) -> None:
    source = _build_database(tmp_path / "source.sqlite3")
    copy = tmp_path / "copy.sqlite3"
    shutil.copyfile(source, copy)
    assert _proof(source).storage != _proof(copy).storage
    with pytest.raises(ObjectMaterializationError):
        _read(copy, materializer=_materializer(source))


def test_wrong_provider_mapping_or_missing_identity_fails_closed(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "mapping.sqlite3")
    provider = _provider(database)
    binding = provider.storage_binding(ORDER_KEY)
    assert binding is not None
    wrong = StorageBinding(
        binding.identity,
        StorageMapping(
            binding.mapping.table,
            binding.mapping.tenant_column,
            "version",
            binding.mapping.revision_column,
        ),
    )
    materializer = _materializer(database)
    principal = alice()
    for candidate in (
        _MisboundProvider(provider, wrong),
        _OpaqueProvider(provider),
    ):
        with pytest.raises(ObjectMaterializationError):
            materializer.query_objects(
                provider=cast(SecureQueryProvider, candidate),
                principal=principal,
                grant=grants_for(principal)[ORDER_KEY],
                schema=_schema(),
                request=ReadRequest(tuple(_order_codec().fields)),
                order=OrderBy("created_at"),
            )


def test_same_database_reopen_and_aliases_are_accepted(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "same.sqlite3")
    provider = _provider(database)
    gate = typed_read_gate(provider, keys=provision_typed_keys(provider))
    hard = tmp_path / "same-hard.sqlite3"
    hard.hardlink_to(database)
    sym = tmp_path / "same-sym.sqlite3"
    sym.symlink_to(database)
    principal = alice()
    for provider in (_provider(database), _provider(hard), _provider(sym)):
        page = typed_objects(provider, principal, grants_for(principal), gate=gate)
        assert [obj.key for obj in page.objects] == ["PO-1", "PO-2"]


def test_replacing_the_proven_file_refuses_on_the_next_read(tmp_path: Path) -> None:
    database = _build_database(tmp_path / "swap.sqlite3")
    proof = _proof(database)
    materializer = _materializer(database)
    assert proof.matches_storage()
    replacement = _build_database(tmp_path / "replacement.sqlite3")
    replacement.replace(database)
    assert not proof.matches_storage()
    with pytest.raises(ObjectMaterializationError):
        _read(database, materializer=materializer)
