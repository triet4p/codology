from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.read.durable_issuer import (
    DurableLocatorIssueRefused,
    DurableLocatorIssueUnknown,
    HostDurableLocatorIssuer,
)
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveRefused,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
)
from codology.host.rpc import ToolReply
from codology.read.query import VersionedRef
from codology.read.typed_object import KeyEntry
from examples.conditional_approval import database, wiring
from examples.conditional_approval import declarations as d
from examples.conditional_approval.durable_budget import (
    ActionBudgetDurableInvoker,
    ActionBudgetLocatorIssuer,
    budget_read_authority,
)
from examples.conditional_approval.host_acceptance_observer import observe
from examples.conditional_approval.host_acceptance_support import (
    CHANNEL,
    CHILD,
    FUNCTION_ONLY,
    NO_BUDGET_READ,
    NO_DELEGATION,
    REQUESTER,
    SCOPE,
    TENANT,
    Fixture,
    RequesterHost,
    handle_keys,
    make_fixture,
    make_requester,
)

_NAMESPACE = "budget-locator-lab"
_ISSUER = "budget-issuer"
_AUDIENCE = "budget-resolver"
_RESOLVER_CREDENTIAL = "budget-resolver-credential-0001"
_HOST_NAMESPACE = "conditional-approval-host"
_LINEAGE = "conditional-approval"
_PIN_REFERENCE = "action-budget-pin"
_ISSUER_CREDENTIAL = "budget-issuer-credential-0001"
_TRUST_ROOT = b"budget-locator-lab-trust-root-2026"
_NOW = 2_000_000_000.0
_DEFAULT_PIN = object()
_OPERATION = OperationIdentity(wiring.ROOT_KEY.identity, wiring.ROOT_KEY.version, "Action")
_TRUSTED_ARTIFACTS = {
    d.ROOT: "sha256:94c76b3e144601d9826c8d97888eaf574fe4af16a6e19536207773802bbf2d85",
    d.ORDER: "sha256:dfea988bc7a74e7862713d2d983062d8e428fab6c790939f299ca4845a940c74",
    d.BUDGET: "sha256:14a09d4229a10a0ec6cb07472cc38800b0af9f92bee891d344347ac959091770",
    d.RESERVE: "sha256:59ed6f88793b952afc4c3e2cf63ac75c36a308543174733997f2e148d92f724c",
}


class _PinCatalog:
    def __init__(self, pin: TrustedOperationPin | None) -> None:
        self.pin = pin

    def find(self, reference: str) -> TrustedOperationPin | None:
        return self.pin if reference == _PIN_REFERENCE else None


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _trusted_pin(
    *, kind: str = "Action", version: str = "2.0.0", bad_closure: bool = False
) -> TrustedOperationPin:
    operation = OperationIdentity(d.ROOT, version, kind)  # type: ignore[arg-type]
    root_artifact = inspect.getsource(d.ApprovePurchaseOrder).encode("utf-8")
    assert _digest(root_artifact) == _TRUSTED_ARTIFACTS[d.ROOT]
    dependencies = (d.PurchaseOrder, d.Budget, d.ReserveBudget)
    pins: list[DependencyPin] = []
    artifacts: list[tuple[str, str, bytes]] = []
    for dependency in dependencies:
        content = inspect.getsource(dependency).encode("utf-8")
        expected_digest = _TRUSTED_ARTIFACTS[cast(str, dependency.identity)]
        assert _digest(content) == expected_digest
        pins.append(
            DependencyPin(
                cast(str, dependency.identity), cast(str, dependency.version), expected_digest
            )
        )
        artifacts.append((cast(str, dependency.identity), cast(str, dependency.version), content))
    if bad_closure:
        identity, dependency_version, content = artifacts[0]
        artifacts[0] = (identity, dependency_version, content + b" changed")
    ordered = tuple(sorted(pins))
    ordered_artifacts = tuple(sorted(artifacts))
    artifact_digest = _TRUSTED_ARTIFACTS[d.ROOT]
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": operation.kind,
            },
            "artifact_digest": artifact_digest,
            "dependencies": [
                {"identity": item.identity, "version": item.version, "digest": item.digest}
                for item in ordered
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest,
        manifest_digest=_digest(manifest),
        artifact_bytes=root_artifact,
        artifact_digest=artifact_digest,
        dependencies=ordered,
        dependency_artifacts=ordered_artifacts,
    )


def _setup(
    tmp_path: Path,
    *,
    subject: str = REQUESTER,
    pin: object = _DEFAULT_PIN,
    default_next: bool = False,
):
    fixture = make_fixture(tmp_path, "durable-budget", amount=99_999, layout="standard")
    host = make_requester(fixture, subject=subject, default_next=default_next)
    business_provider = host.raw_provider
    keys = HostKeyRegistry(business_provider, (wiring.BUDGET_KEY,))
    entry = KeyEntry(wiring.BUDGET_KEY, TENANT, "B-1")
    keys.issue(entry)

    store_path = tmp_path / "durable-locators.sqlite3"
    store = SQLiteDurableLocatorStore(store_path, namespace_id=_NAMESPACE, trust_root=_TRUST_ROOT)
    store.initialize()
    trust = ResolverTrustStore(tmp_path / "resolver-trust.sqlite3")
    trust.initialize()
    trust.enroll(
        host_id=_ISSUER,
        role="issuer",
        namespace=_NAMESPACE,
        audience=_AUDIENCE,
        credential=_ISSUER_CREDENTIAL,
        expires_at=_NOW + 100,
    )
    issuer = HostDurableLocatorIssuer(
        store,
        trust,
        namespace_id=_NAMESPACE,
        issuer_credential=_ISSUER_CREDENTIAL,
        host_namespace=_HOST_NAMESPACE,
        lineage=_LINEAGE,
        pin_reference=_PIN_REFERENCE,
        operation=_OPERATION,
        pins=_PinCatalog(_trusted_pin() if pin is _DEFAULT_PIN else pin),  # type: ignore[arg-type]
        clock=lambda: _NOW,
    )
    budget_issuer = ActionBudgetLocatorIssuer(
        business_provider,
        host.policy,
        host.ticket,
        keys,
        issuer,
        child=CHILD,
        channel=CHANNEL,
    )
    return fixture, host, keys, entry, store_path, store, budget_issuer


def _record_count(path: Path) -> int:
    with sqlite3.connect(path) as connection:
        return int(connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0])


def test_issue_returns_locator_for_manifest_budget_and_preserves_business_state(
    tmp_path: Path,
) -> None:
    fixture, host, _keys, _entry, store_path, _store, reader = _setup(tmp_path)
    try:
        before = observe(fixture.business, fixture.layout)
        locator = reader.issue("workflow-budget-001")
        after = observe(fixture.business, fixture.layout)

        assert locator and "B-1" not in locator and _PIN_REFERENCE not in locator
        assert after == before
        observer = SQLiteDurableLocatorStore(
            store_path, namespace_id=_NAMESPACE, trust_root=_TRUST_ROOT
        )
        record = observer.get(locator, namespace_id=_NAMESPACE, audience=_AUDIENCE)
        assert record.namespace_id == _NAMESPACE
        assert record.issuer_id == _ISSUER
        assert record.lineage == _LINEAGE
        assert record.audience == _AUDIENCE
        assert record.pin_reference == _PIN_REFERENCE
        assert record.target.kind == "object"
        assert record.target.definition_identity == wiring.BUDGET_KEY.identity
        assert record.target.definition_version == wiring.BUDGET_KEY.version
        assert record.target.host_namespace == _HOST_NAMESPACE
        assert record.target.tenant == TENANT
        assert record.target.scope == SCOPE
        assert record.target.canonical_key == "B-1"
        assert record.target.observed_revision == 1
        assert _record_count(store_path) == 1
    finally:
        host.close()


@pytest.mark.parametrize(
    "case",
    ("no_read_grant", "retired", "missing_pin", "wrong_kind", "wrong_version", "bad_closure"),
)
def test_issue_refuses_without_locator_record_or_business_changes(
    tmp_path: Path, case: str
) -> None:
    pin = {
        "missing_pin": None,
        "wrong_kind": _trusted_pin(kind="Function"),
        "wrong_version": _trusted_pin(version="9.9.9"),
        "bad_closure": _trusted_pin(bad_closure=True),
    }.get(case)
    subject = NO_BUDGET_READ if case == "no_read_grant" else REQUESTER
    fixture, host, keys, entry, store_path, _store, reader = _setup(
        tmp_path, subject=subject, pin=pin
    )
    try:
        if case == "retired":
            keys.retire(entry, expected_revision=1)
        before = observe(fixture.business, fixture.layout)
        with pytest.raises(DurableLocatorIssueRefused):
            reader.issue("workflow-budget-denied")
        after = observe(fixture.business, fixture.layout)

        assert after == before
        assert _record_count(store_path) == 0
    finally:
        host.close()


def test_issue_unknown_commit_blocks_retry_until_reconciled(tmp_path: Path) -> None:
    fixture, host, _keys, _entry, store_path, store, reader = _setup(tmp_path)

    class LostConfirmation:
        def __init__(self) -> None:
            self.lost = False

        def __getattr__(self, name: str) -> object:
            return getattr(store, name)

        def confirm_issuance(self, entries: object) -> None:
            if not self.lost:
                self.lost = True
                raise RuntimeError("lost confirmation")
            store.confirm_issuance(entries)  # type: ignore[arg-type]

    try:
        before = observe(fixture.business, fixture.layout)
        issuer = reader._issuer  # pyright: ignore[reportPrivateUsage]
        issuer._store = LostConfirmation()  # type: ignore[attr-defined]
        with pytest.raises(DurableLocatorIssueUnknown):
            reader.issue("workflow-budget-unknown")
        pending = issuer.pending_operations()
        assert pending
        with pytest.raises(DurableLocatorIssueUnknown):
            reader.issue("workflow-budget-retry")
        assert observe(fixture.business, fixture.layout) == before
        assert issuer.reconcile(pending[0]) is not None
        assert issuer.pending_operations() == ()
        assert _record_count(store_path) == 1
    finally:
        host.close()


@dataclass(slots=True)
class _InvokeEnv:
    fixture: Fixture
    host: RequesterHost
    store: SQLiteDurableLocatorStore
    store_path: Path
    issuer: ActionBudgetLocatorIssuer
    resolver: HostDurableLocatorResolver
    invoker: ActionBudgetDurableInvoker


def _invoke_setup(
    tmp_path: Path,
    *,
    subject: str = REQUESTER,
    resolve_pin: object = _DEFAULT_PIN,
    default_next: bool = False,
    operation: object = _OPERATION,
) -> _InvokeEnv:
    fixture, host, keys, _entry, store_path, store, issuer = _setup(
        tmp_path, subject=subject, default_next=default_next
    )
    trust = ResolverTrustStore(tmp_path / "resolver-trust.sqlite3")
    trust.enroll(
        host_id=_AUDIENCE,
        role="resolver",
        namespace=_NAMESPACE,
        audience=_AUDIENCE,
        credential=_RESOLVER_CREDENTIAL,
        expires_at=_NOW + 100,
    )
    resolver = HostDurableLocatorResolver(
        DurableResolveContract(
            authority=budget_read_authority(),
            reader=SQLiteExactReader(host.raw_provider),
            keys=keys,
            resources=(
                DurableResolveResource(wiring.BUDGET_KEY, d.Budget, ("ceiling", "reserved")),
            ),
            operation=operation,  # type: ignore[arg-type]
            pins=(
                None
                if operation is None
                else _PinCatalog(
                    _trusted_pin() if resolve_pin is _DEFAULT_PIN else resolve_pin  # type: ignore[arg-type]
                )
            ),
        ),
        store,
        trust,
        namespace_id=_NAMESPACE,
        host_id=_AUDIENCE,
        resolver_credential=_RESOLVER_CREDENTIAL,
        host_namespace=_HOST_NAMESPACE,
        pin_reference=_PIN_REFERENCE,
        clock=lambda: _NOW,
    )
    invoker = ActionBudgetDurableInvoker(
        host.invoke, resolver, host.policy, host.ticket, child=CHILD, channel=CHANNEL
    )
    return _InvokeEnv(fixture, host, store, store_path, issuer, resolver, invoker)


def _body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _refused(reply: ToolReply, *canaries: str) -> None:
    assert reply.is_error is True
    assert reply.texts == ("invoke refused",)
    text = " ".join(reply.texts)
    for canary in canaries:
        assert canary not in text


def _invoke(
    env: _InvokeEnv,
    locator: str,
    order_handle: str,
    *,
    request_key: str = wiring.REQUEST_KEY,
) -> ToolReply:
    return env.invoker.invoke(
        locator,
        order_handle,
        reason="budget approval requested",
        request_key=request_key,
        grants=env.host.grants(),
    )


_EXPECTED_ORDERS = (
    ("PO-1", database.TENANT, database.SCOPE, "APPROVED", 99_999, 2),
    ("PO-9", database.FOREIGN_TENANT, database.SCOPE, "PENDING", 150_000, 1),
    ("PO-SCOPE-CANARY", database.TENANT, "scope-canary", "CANARY_SCOPE_SENTINEL", 11, 1),
)
_EXPECTED_BUDGETS = (
    ("B-1", database.TENANT, database.SCOPE, 1_000_000, 99_999, 2),
    ("B-9", database.FOREIGN_TENANT, database.SCOPE, 1_000_000, 0, 1),
)


def test_invoke_durable_budget_commits_the_exact_pinned_action(tmp_path: Path) -> None:
    env = _invoke_setup(tmp_path)
    locator = env.issuer.issue("workflow-invoke-001")
    order_handle, _budget_handle = handle_keys(env.host)
    observed: list[object] = []
    env.host.raw_provider.write_observer = observed.append
    before = observe(env.fixture.business, env.fixture.layout)
    try:
        reply = _invoke(env, locator, order_handle)
        body = _body(reply)
        after = observe(env.fixture.business, env.fixture.layout)

        assert body["status"] == "COMMITTED"
        assert body["deduplicated"] is False
        assert body["request_key"] == wiring.REQUEST_KEY
        children = cast(list[object], body["children"])
        assert wiring.RESERVE_KEY.identity in children
        committed = cast(list[object], body["committed"])
        written = {
            (cast(dict[str, object], item)["resource"], cast(dict[str, object], item)["key"])
            for item in committed
        }
        assert written == {
            (wiring.ORDER_KEY.identity, "PO-1"),
            (wiring.BUDGET_KEY.identity, "B-1"),
        }

        assert after.orders == _EXPECTED_ORDERS
        assert after.budgets == _EXPECTED_BUDGETS
        assert after.decisions == before.decisions == ()
        assert after.audit == before.audit == ()
        assert after.resume_outcomes == before.resume_outcomes == ()
        assert len(after.ledger) == 1
        tenant, principal, action, request_key, execution_id, action_version, status = after.ledger[
            0
        ]
        assert (tenant, principal, action, request_key, action_version, status) == (
            TENANT,
            REQUESTER,
            d.ROOT,
            wiring.REQUEST_KEY,
            "2.0.0",
            "COMMITTED",
        )
        assert execution_id and locator not in cast(str, execution_id)
        assert len(after.outbox) == 1
        assert after.outbox[0][2] == "PENDING"
        assert len(observed) == 2
        assert len({statement.transaction for statement in observed}) == 1  # type: ignore[attr-defined]
    finally:
        env.host.close()


@pytest.mark.parametrize(
    "case",
    (
        "missing_pin",
        "no_pin_config",
        "wrong_kind",
        "wrong_version",
        "bad_closure",
        "binding_version",
    ),
)
def test_invoke_durable_refuses_pin_or_binding_mismatch_before_business_lookup(
    tmp_path: Path, case: str
) -> None:
    pin = {
        "missing_pin": None,
        "wrong_kind": _trusted_pin(kind="Function"),
        "wrong_version": _trusted_pin(version="9.9.9"),
        "bad_closure": _trusted_pin(bad_closure=True),
    }.get(case)
    env = _invoke_setup(
        tmp_path,
        resolve_pin=pin,
        default_next=case == "binding_version",
        operation=None if case == "no_pin_config" else _OPERATION,
    )
    locator = env.issuer.issue("workflow-invoke-denied")
    order_handle, _budget_handle = handle_keys(env.host)
    fetches = env.host.provider.fetch_calls
    before = observe(env.fixture.business, env.fixture.layout)
    try:
        _refused(_invoke(env, locator, order_handle), locator, _PIN_REFERENCE)
        after = observe(env.fixture.business, env.fixture.layout)

        assert after == before
        assert env.host.provider.fetch_calls == fetches
        assert env.host.provider.begin_calls == 0
        assert _record_count(env.store_path) == 1
    finally:
        env.host.close()


@pytest.mark.parametrize("subject", (FUNCTION_ONLY, NO_DELEGATION))
def test_invoke_durable_requires_its_own_action_authority(tmp_path: Path, subject: str) -> None:
    env = _invoke_setup(tmp_path, subject=subject)
    locator = env.issuer.issue("workflow-invoke-authority")
    order_handle, _budget_handle = handle_keys(env.host)
    fetches = env.host.provider.fetch_calls
    before = observe(env.fixture.business, env.fixture.layout)
    try:
        _refused(_invoke(env, locator, order_handle), locator, _PIN_REFERENCE)
        after = observe(env.fixture.business, env.fixture.layout)

        assert after == before
        assert env.host.provider.fetch_calls == fetches
        assert env.host.provider.begin_calls == 0
    finally:
        env.host.close()


def test_invoke_durable_stale_budget_revision_is_refused_without_writes(tmp_path: Path) -> None:
    env = _invoke_setup(tmp_path)
    locator = env.issuer.issue("workflow-invoke-stale")
    order_handle, _budget_handle = handle_keys(env.host)
    fetches = env.host.provider.fetch_calls
    with sqlite3.connect(env.fixture.business) as connection:
        connection.execute(
            "UPDATE budgets SET version = version + 1 WHERE tenant = ? AND id = 'B-1'",
            (TENANT,),
        )
    before = observe(env.fixture.business, env.fixture.layout)
    try:
        _refused(_invoke(env, locator, order_handle), locator, _PIN_REFERENCE)
        after = observe(env.fixture.business, env.fixture.layout)

        assert after == before
        assert env.host.provider.fetch_calls == fetches
        assert env.host.provider.begin_calls == 0
        assert after.ledger == after.outbox == ()
    finally:
        env.host.close()


@pytest.mark.parametrize(
    ("operation", "definition", "action"),
    (
        ("invoke", d.ROOT, "approve"),
        ("query", d.BUDGET, "read"),
        ("write", d.ORDER, "status"),
    ),
)
def test_invoke_durable_revocation_after_planning_rolls_back_the_full_unit(
    tmp_path: Path, operation: str, definition: str, action: str
) -> None:
    env = _invoke_setup(tmp_path)
    locator = env.issuer.issue("workflow-invoke-revocation")
    order_handle, _budget_handle = handle_keys(env.host)
    before = observe(env.fixture.business, env.fixture.layout)
    observed: list[object] = []

    def revoke_on_write(statement: object) -> None:
        observed.append(statement)
        if len(observed) == 2:
            env.host.authority.revoke_permission(
                REQUESTER, TENANT, operation, definition, action, SCOPE, actor="operator"
            )

    env.host.raw_provider.write_observer = revoke_on_write
    try:
        reply = _invoke(env, locator, order_handle)
        _refused(reply, locator, _PIN_REFERENCE, "PO-1", "approved_amount")
        after = observe(env.fixture.business, env.fixture.layout)

        assert after == before
        assert after.ledger == after.outbox == ()
        assert len(observed) == 2
    finally:
        env.host.close()


def test_invoke_durable_rejects_a_forged_or_retargeted_budget_ref(tmp_path: Path) -> None:
    env = _invoke_setup(tmp_path)
    order_handle, _budget_handle = handle_keys(env.host)
    before = observe(env.fixture.business, env.fixture.layout)
    try:
        forged = VersionedRef.issue(wiring.ORDER_KEY, "PO-1", 1)
        reply = env.host.invoke.invoke_durable(
            order_handle,
            forged,
            reason="budget approval requested",
            request_key=wiring.REQUEST_KEY,
            grants=env.host.grants(),
        )
        _refused(reply, "PO-1", _PIN_REFERENCE)
        assert observe(env.fixture.business, env.fixture.layout) == before

        locator = env.issuer.issue("workflow-invoke-retarget")
        snapshot = env.resolver.authority.snapshot(
            env.host.policy,
            env.host.ticket,
            child=CHILD,
            channel=CHANNEL,
            declared={},
            boundary=PrincipalBoundary(env.host.policy),
        )
        with pytest.raises(DurableResolveRefused):
            env.resolver.resolve(
                locator,
                snapshot=snapshot,
                expected_definition=wiring.ORDER_KEY,
                revision="exact",
            )
        assert observe(env.fixture.business, env.fixture.layout) == before
    finally:
        env.host.close()
