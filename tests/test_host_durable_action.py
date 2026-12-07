from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
from pathlib import Path

import pytest

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.read.durable_issuer import (
    DurableLocatorIssueRefused,
    DurableLocatorIssueUnknown,
    HostDurableLocatorIssuer,
)
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
)
from codology.read.typed_object import KeyEntry
from examples.conditional_approval import declarations as d, wiring
from examples.conditional_approval.durable_budget import ActionBudgetLocatorIssuer
from examples.conditional_approval.host_acceptance_observer import _observe
from examples.conditional_approval.host_acceptance_support import (
    CHILD,
    CHANNEL,
    NO_BUDGET_READ,
    REQUESTER,
    SCOPE,
    TENANT,
    _fixture,
    _requester,
)

_NAMESPACE = "budget-locator-lab"
_ISSUER = "budget-issuer"
_AUDIENCE = "budget-resolver"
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
        expected_digest = _TRUSTED_ARTIFACTS[dependency.identity]
        assert _digest(content) == expected_digest
        pins.append(DependencyPin(dependency.identity, dependency.version, expected_digest))
        artifacts.append((dependency.identity, dependency.version, content))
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


def _setup(tmp_path: Path, *, subject: str = REQUESTER, pin: object = _DEFAULT_PIN):
    fixture = _fixture(tmp_path, "durable-budget", amount=99_999, layout="standard")
    host = _requester(fixture, subject=subject)
    business_provider = host.raw_provider
    keys = HostKeyRegistry(business_provider, (wiring.BUDGET_KEY,))
    entry = KeyEntry(wiring.BUDGET_KEY, TENANT, "B-1")
    keys.issue(entry)

    store_path = tmp_path / "durable-locators.sqlite3"
    store = SQLiteDurableLocatorStore(
        store_path, namespace_id=_NAMESPACE, trust_root=_TRUST_ROOT
    )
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


def test_issue_returns_locator_for_manifest_budget_and_preserves_business_state(tmp_path: Path) -> None:
    fixture, host, _keys, _entry, store_path, _store, reader = _setup(tmp_path)
    try:
        before = _observe(fixture.business, fixture.layout)
        locator = reader.issue("workflow-budget-001")
        after = _observe(fixture.business, fixture.layout)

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


@pytest.mark.parametrize("case", ("no_read_grant", "retired", "missing_pin", "wrong_kind", "wrong_version", "bad_closure"))
def test_issue_refuses_without_locator_record_or_business_changes(tmp_path: Path, case: str) -> None:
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
        before = _observe(fixture.business, fixture.layout)
        with pytest.raises(DurableLocatorIssueRefused):
            reader.issue("workflow-budget-denied")
        after = _observe(fixture.business, fixture.layout)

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
        before = _observe(fixture.business, fixture.layout)
        reader._issuer._store = LostConfirmation()  # type: ignore[attr-defined]
        with pytest.raises(DurableLocatorIssueUnknown):
            reader.issue("workflow-budget-unknown")
        pending = reader._issuer.pending_operations()
        assert pending
        with pytest.raises(DurableLocatorIssueUnknown):
            reader.issue("workflow-budget-retry")
        assert _observe(fixture.business, fixture.layout) == before
        assert reader._issuer.reconcile(pending[0]) is not None
        assert reader._issuer.pending_operations() == ()
        assert _record_count(store_path) == 1
    finally:
        host.close()
