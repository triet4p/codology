"""Subprocess worker for the process-separated durable Action lane.

Each mode opens real file-backed host resources, performs one bounded step,
prints a JSON object, and exits.  The parent pytest process moves only the
opaque locator between workers; no grant, ref or session handle is forwarded
for a positive case.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveRefused,
    DurableResolveResource,
    DurableTargetStale,
    HostDurableLocatorResolver,
)
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
)
from examples.conditional_approval import declarations as d
from examples.conditional_approval import wiring
from examples.conditional_approval.durable_budget import (
    ActionBudgetDurableInvoker,
    ActionBudgetLocatorIssuer,
    budget_read_authority,
)
from examples.conditional_approval.host_acceptance_support import (
    CHANNEL,
    CHILD,
    Fixture,
    RequesterHost,
    handle_keys,  # pyright: ignore[reportPrivateUsage]
    make_requester,  # pyright: ignore[reportPrivateUsage]
)

NAMESPACE = "durable-action-process"
HOST_NAMESPACE = "conditional-approval-host"
LINEAGE = "conditional-approval"
PIN_REFERENCE = "action-budget-pin"
NOW = 2_000_000_000.0
TRUST_ROOT = b"durable-action-process-trust-root-2026"

ISSUER = "durable-action-issuer"
ISSUER_CREDENTIAL = "durable-action-issuer-credential-0001"
RESOLVER = "durable-action-resolver"
RESOLVER_CREDENTIAL = "durable-action-resolver-credential-0001"
UNENROLLED_CREDENTIAL = "durable-action-unenrolled-credential-0001"
ISSUER_B = "durable-action-issuer-b"
ISSUER_B_CREDENTIAL = "durable-action-issuer-b-credential-0001"
RESOLVER_B = "durable-action-resolver-b"
RESOLVER_B_CREDENTIAL = "durable-action-resolver-b-credential-0001"

OPERATION = OperationIdentity(wiring.ROOT_KEY.identity, wiring.ROOT_KEY.version, "Action")
TRUSTED_ARTIFACTS = {
    d.ROOT: "sha256:94c76b3e144601d9826c8d97888eaf574fe4af16a6e19536207773802bbf2d85",
    d.ORDER: "sha256:dfea988bc7a74e7862713d2d983062d8e428fab6c790939f299ca4845a940c74",
    d.BUDGET: "sha256:14a09d4229a10a0ec6cb07472cc38800b0af9f92bee891d344347ac959091770",
    d.RESERVE: "sha256:59ed6f88793b952afc4c3e2cf63ac75c36a308543174733997f2e148d92f724c",
}


class PinCatalog:
    def __init__(self, pin: TrustedOperationPin | None) -> None:
        self._pin = pin

    def find(self, pin_reference: str) -> TrustedOperationPin | None:
        return self._pin if pin_reference == PIN_REFERENCE else None


def digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def trusted_pin() -> TrustedOperationPin:
    root_artifact = inspect.getsource(d.ApprovePurchaseOrder).encode("utf-8")
    assert digest(root_artifact) == TRUSTED_ARTIFACTS[d.ROOT]
    dependencies = (d.PurchaseOrder, d.Budget, d.ReserveBudget)
    pins: list[DependencyPin] = []
    artifacts: list[tuple[str, str, bytes]] = []
    for dependency in dependencies:
        identity = cast(str, dependency.identity)
        version = cast(str, dependency.version)
        content = inspect.getsource(dependency).encode("utf-8")
        expected = TRUSTED_ARTIFACTS[identity]
        assert digest(content) == expected
        pins.append(DependencyPin(identity, version, expected))
        artifacts.append((identity, version, content))
    ordered = tuple(sorted(pins))
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": OPERATION.identity,
                "version": OPERATION.version,
                "kind": OPERATION.kind,
            },
            "artifact_digest": TRUSTED_ARTIFACTS[d.ROOT],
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
        operation=OPERATION,
        manifest_bytes=manifest,
        manifest_digest=digest(manifest),
        artifact_bytes=root_artifact,
        artifact_digest=TRUSTED_ARTIFACTS[d.ROOT],
        dependencies=ordered,
        dependency_artifacts=tuple(sorted(artifacts)),
    )


@dataclass(frozen=True, slots=True)
class Case:
    root: Path
    fixture: Fixture
    store_path: Path
    trust_path: Path
    issuer_id: str
    issuer_credential: str
    resolver_id: str
    resolver_credential: str
    audience: str


def payload_text(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value


def case_from(payload: dict[str, object]) -> Case:
    fixture = Fixture(
        Path(cast(str, payload["root"])),
        Path(cast(str, payload["business"])),
        Path(cast(str, payload["authority"])),
        cast(str, payload["layout"]),
    )
    return Case(
        root=fixture.root,
        fixture=fixture,
        store_path=Path(cast(str, payload["store_path"])),
        trust_path=Path(cast(str, payload["trust_path"])),
        issuer_id=cast(str, payload["issuer_id"]),
        issuer_credential=cast(str, payload["issuer_credential"]),
        resolver_id=cast(str, payload["resolver_id"]),
        resolver_credential=cast(str, payload["resolver_credential"]),
        audience=cast(str, payload["audience"]),
    )


def resolver(host: RequesterHost, case: Case) -> HostDurableLocatorResolver:
    return HostDurableLocatorResolver(
        DurableResolveContract(
            authority=budget_read_authority(),
            reader=SQLiteExactReader(host.raw_provider),
            keys=HostKeyRegistry(host.raw_provider, (wiring.BUDGET_KEY,)),
            resources=(
                DurableResolveResource(wiring.BUDGET_KEY, d.Budget, ("ceiling", "reserved")),
            ),
            operation=OPERATION,
            pins=PinCatalog(trusted_pin()),
        ),
        SQLiteDurableLocatorStore(case.store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT),
        ResolverTrustStore(case.trust_path),
        namespace_id=NAMESPACE,
        host_id=case.resolver_id,
        resolver_credential=case.resolver_credential,
        host_namespace=HOST_NAMESPACE,
        pin_reference=PIN_REFERENCE,
        clock=lambda: NOW,
    )


def probe_worker(
    host: RequesterHost,
    target: HostDurableLocatorResolver,
    payload: dict[str, object],
) -> dict[str, object]:
    expected = (
        wiring.ORDER_KEY if payload.get("expected_definition") == "order" else wiring.BUDGET_KEY
    )
    snapshot = target.authority.snapshot(
        host.policy,
        host.ticket,
        child=CHILD,
        channel=CHANNEL,
        declared={},
        boundary=PrincipalBoundary(host.policy),
    )
    try:
        resolved = target.resolve(
            cast(str, payload["locator"]),
            snapshot=snapshot,
            expected_definition=expected,
            revision="exact",
        )
    except DurableTargetStale:
        return {"outcome": "stale", "reason": None}
    except DurableResolveRefused as exc:
        return {"outcome": "refused", "reason": exc.reason}
    return {
        "outcome": "resolved",
        "definition_identity": resolved.definition.identity,
        "definition_version": resolved.definition.version,
        "key": resolved.key,
        "revision": resolved.revision,
        "scope": resolved.scope,
        "values": dict(resolved.values),
    }


def issue_worker(payload: dict[str, object]) -> dict[str, object]:
    case = case_from(payload)
    host = make_requester(
        case.fixture,
        subject=cast(str, payload["subject"]),
        tenant=cast(str, payload["tenant"]),
    )
    try:
        issuer = HostDurableLocatorIssuer(
            SQLiteDurableLocatorStore(
                case.store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
            ),
            ResolverTrustStore(case.trust_path),
            namespace_id=NAMESPACE,
            issuer_credential=case.issuer_credential,
            host_namespace=HOST_NAMESPACE,
            lineage=LINEAGE,
            pin_reference=PIN_REFERENCE,
            operation=OPERATION,
            pins=PinCatalog(trusted_pin()),
            clock=lambda: NOW,
        )
        budget_issuer = ActionBudgetLocatorIssuer(
            host.raw_provider,
            host.policy,
            host.ticket,
            HostKeyRegistry(host.raw_provider, (wiring.BUDGET_KEY,)),
            issuer,
            child=CHILD,
            channel=CHANNEL,
        )
        order_handle, budget_handle = handle_keys(host)
        locator = budget_issuer.issue(cast(str, payload["operation_ref"]))
        return {
            "locator": locator,
            "order_handle": order_handle,
            "budget_handle": budget_handle,
        }
    finally:
        host.close()


def probe_handler(payload: dict[str, object]) -> dict[str, object]:
    case = case_from(payload)
    host = make_requester(
        case.fixture,
        subject=cast(str, payload["subject"]),
        tenant=cast(str, payload["tenant"]),
    )
    try:
        return {"probe": probe_worker(host, resolver(host, case), payload)}
    finally:
        host.close()


def invoke_handler(payload: dict[str, object]) -> dict[str, object]:
    case = case_from(payload)
    host = make_requester(
        case.fixture,
        subject=cast(str, payload["subject"]),
        tenant=cast(str, payload["tenant"]),
    )
    try:
        target = resolver(host, case)
        probe = probe_worker(host, target, payload) if payload.get("probe") else None
        invoker = ActionBudgetDurableInvoker(
            host.invoke,
            target,
            host.policy,
            host.ticket,
            child=CHILD,
            channel=CHANNEL,
        )
        if payload.get("order_mode") == "old":
            order_handle = payload_text(payload, "old_order_handle")
        else:
            order_handle, _unused = handle_keys(host)
        locator = (
            payload_text(payload, "old_budget_handle")
            if payload.get("locator_mode") == "old_budget_handle"
            else payload_text(payload, "locator")
        )
        reply = invoker.invoke(
            locator,
            order_handle,
            reason="budget approval requested",
            request_key=wiring.REQUEST_KEY,
            grants=host.grants(),
        )
        if reply.is_error:
            return {
                "probe": probe,
                "reply": {"outcome": "refused", "texts": list(reply.texts)},
            }
        return {
            "probe": probe,
            "reply": {"outcome": "committed", "body": json.loads(reply.texts[0])},
        }
    finally:
        host.close()


HANDLERS = {
    "issue": issue_worker,
    "probe": probe_handler,
    "invoke": invoke_handler,
}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in HANDLERS:
        print(json.dumps({"status": "worker_error", "error": "unknown mode"}))
        return 2
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("payload must be an object")
        result = HANDLERS[sys.argv[1]](cast(dict[str, object], payload))
        result["status"] = "ok"
        result["pid"] = os.getpid()
    except Exception as exc:  # pragma: no cover - surfaced as a blocked worker.
        print(json.dumps({"status": "worker_error", "error": f"{type(exc).__name__}: {exc}"}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
