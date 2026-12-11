"""Durable locator resolution: exact target, live authority and fresh local refs."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from host_s9_support import (
    CHANNEL,
    CHILD,
    SUBJECT,
    Fixture,
    LiveSession,
    build,
    grant,
    open_session,
    revoke,
)

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.read.authority import (
    HostFunctionGrant,
    HostLinkGrant,
    HostReadAuthority,
    HostReadResource,
)
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveRefused,
    DurableResolveResource,
    DurableTargetStale,
    HostDurableLocatorResolver,
    ProjectedCodec,
)
from codology.host.read.link import (
    LINK_DURABLE_RESOLVE_TOOL_NAME,
    LINK_QUERY_TOOL_NAME,
    HostLinkReadToolset,
)
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    OperationPinCatalog,
    TrustedOperationPin,
)
from codology.host.rpc import HostToolCall, ToolReply
from codology.model.snapshot import DefinitionKey
from codology.read.durable_locator import (
    LocatorTarget,
    new_locator_record,
)
from codology.read.exact_read import ExactRowReader
from codology.read.query import is_issued_ref, issued_provenance
from conformance.link_routes import (
    ROUTE_BINDINGS,
    ROUTE_MIDDLE_KEY,
    ROUTE_SCOPE,
    ROUTE_SESSION,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
    ROUTE_TENANT,
    RouteTarget,
)

NAMESPACE = "durable-namespace"
ISSUER = "issuer-host"
RESOLVER = "resolver-host"
ISSUER_CREDENTIAL = "issuer-credential-independent-0001"
RESOLVER_CREDENTIAL = "resolver-credential-independent-0002"
TRUST_ROOT = b"independent durable locator trust root 000000000000000000000"
HOST_NAMESPACE = "route-host-a"
PIN = "trusted-route-pin"
NOW = 10_000.0
STORE_FILE = "locators.sqlite3"


class Env:
    """One file-backed host with durable issuance and a resolver trust store."""

    def __init__(self, root: Path) -> None:
        self.root = root
        fixture_root = root / "fixture"
        fixture_root.mkdir(parents=True, exist_ok=True)
        self.fixture: Fixture = build(fixture_root)
        self.trust = ResolverTrustStore(root / "trust.sqlite3")
        self.trust.initialize()
        self.trust.enroll(
            host_id=ISSUER,
            role="issuer",
            namespace=NAMESPACE,
            audience=RESOLVER,
            credential=ISSUER_CREDENTIAL,
            expires_at=NOW + 1_000,
        )
        self.trust.enroll(
            host_id=RESOLVER,
            role="resolver",
            namespace=NAMESPACE,
            audience=RESOLVER,
            credential=RESOLVER_CREDENTIAL,
            expires_at=NOW + 1_000,
        )
        self.store_path = root / STORE_FILE
        self.store = SQLiteDurableLocatorStore(
            self.store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
        )
        self.store.initialize()
        self.session: LiveSession = open_session(self.fixture.authority)
        issuer = HostDurableLocatorIssuer(
            self.store,
            self.trust,
            namespace_id=NAMESPACE,
            issuer_credential=ISSUER_CREDENTIAL,
            host_namespace=HOST_NAMESPACE,
            lineage="route-workflow",
            pin_reference=PIN,
            clock=lambda: NOW,
        )
        self.issue_tools = HostLinkReadToolset(self.fixture.link_contract, durable_issuer=issuer)
        self.issue_tools.bind(
            self.session.ticket, child=CHILD, channel=CHANNEL, policy=self.session.policy
        )


def _env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def _dispatch(
    tools: HostLinkReadToolset,
    session: LiveSession,
    name: str,
    arguments: dict[str, object],
    *,
    call_id: str = "call",
) -> ToolReply:
    return tools.dispatch(
        HostToolCall(call_id, "toolu-" + call_id, name, arguments), session.grants
    )


def _body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False
    assert len(reply.texts) == 1
    value = json.loads(reply.texts[0])
    assert isinstance(value, dict)
    return cast(dict[str, object], value)


def _issue_page(env: Env) -> dict[str, object]:
    reply = _dispatch(
        env.issue_tools,
        env.session,
        LINK_QUERY_TOOL_NAME,
        {
            "source": ROUTE_SOURCE_KEY.identity,
            "links": ["children", "target"],
            "limit": 10,
            "count": True,
            "durable": True,
            "operation_ref": "resolve-issue",
        },
        call_id="durable-page",
    )
    return _body(reply)


def _locators(env: Env) -> dict[str, str]:
    body = _issue_page(env)
    rows = cast(list[dict[str, str]], body["rows"])
    assert body["count"] == 2
    locators: dict[str, str] = {}
    for row in rows:
        record = env.store.get(row["locator"], namespace_id=NAMESPACE, audience=RESOLVER)
        locators[record.target.canonical_key] = row["locator"]
    assert set(locators) == {"C-1", "C-2"}
    return locators


def _snapshot(env: Env, authority: HostReadAuthority | None = None):
    configured = env.fixture.read_authority if authority is None else authority
    return configured.snapshot(
        env.session.policy,
        env.session.ticket,
        child=CHILD,
        channel=CHANNEL,
        declared={},
        boundary=PrincipalBoundary(env.session.policy),
    )


class CountingReader:
    """Delegating reader that records the exact lookup it was asked to perform."""

    def __init__(self, inner: SQLiteExactReader) -> None:
        self.inner = inner
        self.calls: list[tuple[DefinitionKey, str, str, str, tuple[str, ...]]] = []

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ):
        self.calls.append((definition, key, tenant, scope, fields))
        return self.inner.read_exact(definition, key, tenant=tenant, scope=scope, fields=fields)


def _resolver(
    env: Env,
    *,
    reader: object | None = None,
    authority: HostReadAuthority | None = None,
    allow_current_state: bool = False,
    codec: object | None = None,
    operation: object | None = None,
    pins: object | None = None,
    pin_reference: str | None = PIN,
    host_id: str = RESOLVER,
    credential: str = RESOLVER_CREDENTIAL,
    trust: ResolverTrustStore | None = None,
    clock: object | None = None,
) -> HostDurableLocatorResolver:
    configured = env.fixture.read_authority if authority is None else authority
    configured_reader = (
        cast(ExactRowReader, reader)
        if reader is not None
        else SQLiteExactReader(env.fixture.provider)
    )
    contract = DurableResolveContract(
        keys=env.fixture.key_registry,
        authority=configured,
        reader=configured_reader,
        resources=(
            DurableResolveResource(
                ROUTE_TARGET_KEY, RouteTarget, ("label", "rank"), allow_current_state
            ),
        ),
        codec=cast(ProjectedCodec | None, codec),
        operation=cast(OperationIdentity | None, operation),
        pins=cast(OperationPinCatalog | None, pins),
    )
    return HostDurableLocatorResolver(
        contract,
        env.store,
        trust if trust is not None else env.trust,
        namespace_id=NAMESPACE,
        host_id=host_id,
        resolver_credential=credential,
        host_namespace=HOST_NAMESPACE,
        pin_reference=pin_reference,
        clock=cast(Callable[[], float], clock) if clock is not None else lambda: NOW,
    )


def _resolve_tools(env: Env, resolver: HostDurableLocatorResolver) -> HostLinkReadToolset:
    tools = HostLinkReadToolset(env.fixture.link_contract, durable_resolver=resolver)
    tools.bind(env.session.ticket, child=CHILD, channel=CHANNEL, policy=env.session.policy)
    return tools


def _record_count(path: Path) -> int:
    with sqlite3.connect(path) as connection:
        return int(connection.execute("SELECT COUNT(*) FROM durable_locator_record").fetchone()[0])


def _advance_target(path: Path, key: str, *, revision: int, label: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE route_targets SET label = ?, version = ? WHERE id = ?",
            (label, revision, key),
        )
        connection.commit()


def _scoped_authority(authority: HostReadAuthority, scope: str) -> HostReadAuthority:
    return HostReadAuthority(
        tuple(
            HostReadResource(
                resource.definition,
                resource.read_permission,
                (scope,),
                resource.operations,
                resource.fields,
            )
            for resource in authority.resources
        ),
        tuple(
            HostLinkGrant(link.source, link.name, link.target, (scope,)) for link in authority.links
        ),
        tuple(
            HostFunctionGrant(function.function, function.permission, (scope,))
            for function in authority.functions
        ),
    )


def test_resolve_issues_a_fresh_ref_from_the_exact_authorized_row(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    resolver = _resolver(env, reader=reader)
    observer_before = env.fixture.observer.snapshot()
    records_before = _record_count(env.store_path)

    first = resolver.resolve(
        locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
    )

    assert first.definition == ROUTE_TARGET_KEY
    assert first.key == "C-1"
    assert first.revision == 1
    assert first.scope == ROUTE_SCOPE
    assert dict(first.values) == {"label": "shared-target", "rank": 2}
    assert is_issued_ref(first.ref)
    provenance = issued_provenance(first.ref)
    assert provenance is not None
    assert provenance.tenant == ROUTE_TENANT
    assert provenance.scopes == (ROUTE_SCOPE,)
    assert (first.ref.definition, first.ref.key, first.ref.instance_version) == (
        ROUTE_TARGET_KEY,
        "C-1",
        1,
    )
    assert reader.calls == [(ROUTE_TARGET_KEY, "C-1", ROUTE_TENANT, ROUTE_SCOPE, ("label", "rank"))]

    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            cast(object, first.ref),  # type: ignore[arg-type]
            snapshot=_snapshot(env),
            expected_definition=ROUTE_TARGET_KEY,
        )

    second = resolver.resolve(
        locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
    )
    assert second.ref is not first.ref
    assert second.ref == first.ref
    assert _record_count(env.store_path) == records_before
    assert env.fixture.observer.snapshot() == observer_before

    tools = _resolve_tools(env, resolver)
    reply = _dispatch(
        tools,
        env.session,
        LINK_DURABLE_RESOLVE_TOOL_NAME,
        {"definition": ROUTE_TARGET_KEY.identity, "locator": locators["C-2"]},
        call_id="durable-resolve",
    )
    assert _body(reply) == {
        "definition": ROUTE_TARGET_KEY.identity,
        "key": "C-2",
        "revision": 1,
        "fields": {"label": "second-target", "rank": 1},
    }


def test_wrong_type_or_target_and_revoked_grant_refuse_before_the_provider(
    tmp_path: Path,
) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    resolver = _resolver(env, reader=reader)

    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_SOURCE_KEY
        )
    assert reader.calls == []

    revoke(env.fixture.authority, "query", ROUTE_TARGET_KEY.identity, "read")
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []
    grant(env.fixture.authority, "query", ROUTE_TARGET_KEY.identity, "read")

    other = open_session(env.fixture.authority, tenant=_tenant(env, "tenant-other"))
    other_snapshot = env.fixture.read_authority.snapshot(
        other.policy,
        other.ticket,
        child=CHILD,
        channel=CHANNEL,
        declared={},
        boundary=PrincipalBoundary(other.policy),
    )
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-1"], snapshot=other_snapshot, expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []

    other_scope = "scope-other"
    env.fixture.authority.grant_permission(
        SUBJECT,
        ROUTE_TENANT,
        "query",
        ROUTE_TARGET_KEY.identity,
        "read",
        other_scope,
        actor="operator",
    )
    scoped = _scoped_authority(env.fixture.read_authority, other_scope)
    scoped_resolver = _resolver(env, reader=reader, authority=scoped)
    with pytest.raises(DurableResolveRefused):
        scoped_resolver.resolve(
            locators["C-1"], snapshot=_snapshot(env, scoped), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []


def _tenant(env: Env, tenant: str) -> str:
    env.fixture.authority.create_tenant(tenant, "Other tenant", actor="operator")
    env.fixture.authority.add_membership(SUBJECT, tenant, actor="operator")
    for definition in (ROUTE_SOURCE_KEY, ROUTE_MIDDLE_KEY, ROUTE_TARGET_KEY):
        env.fixture.authority.grant_permission(
            SUBJECT,
            tenant,
            "query",
            definition.identity,
            "read",
            ROUTE_SCOPE,
            actor="operator",
        )
    env.fixture.authority.grant_permission(
        SUBJECT,
        tenant,
        "projection",
        ROUTE_TARGET_KEY.identity,
        "projection",
        ROUTE_SCOPE,
        actor="operator",
    )
    return tenant


def test_pin_mismatch_or_missing_refuses_before_the_provider(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))

    changed = _resolver(env, reader=reader, pin_reference="different-pin")
    with pytest.raises(DurableResolveRefused):
        changed.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []

    without_pin = new_locator_record(
        namespace_id=NAMESPACE,
        issuer_id=ISSUER,
        lineage="route-workflow",
        audience=RESOLVER,
        target=LocatorTarget(
            kind="object",
            definition_identity=ROUTE_TARGET_KEY.identity,
            definition_version=ROUTE_TARGET_KEY.version,
            host_namespace=HOST_NAMESPACE,
            tenant=ROUTE_TENANT,
            canonical_key="C-1",
            scope=ROUTE_SCOPE,
            observed_revision=1,
        ),
        pin_reference=None,
    )
    unpinged = env.store.persist(without_pin, "synthetic-missing-pin")
    with pytest.raises(DurableResolveRefused):
        _resolver(env, reader=reader).resolve(
            unpinged, snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []


def test_lifecycle_revocation_and_record_tamper_refuse(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    resolver = _resolver(env, reader=reader)

    env.store.revoke(locators["C-1"], namespace_id=NAMESPACE)
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []

    with sqlite3.connect(env.store_path) as connection:
        connection.execute(
            "UPDATE durable_locator_record SET integrity = ? WHERE record_id = ?",
            (b"0" * 32, locators["C-2"]),
        )
        connection.commit()
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-2"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []


def test_revoked_or_unavailable_trust_refuses_before_the_provider(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    resolver = _resolver(env, reader=reader)

    expired = _resolver(env, reader=reader, clock=lambda: NOW + 5_000)
    with pytest.raises(DurableResolveRefused):
        expired.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []

    env.trust.revoke(ISSUER)
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []

    env.trust.revoke(RESOLVER)
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-2"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []


def test_wrong_resolver_enrollment_or_audience_refuses(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))

    wrong_host = _resolver(env, reader=reader, host_id="other-resolver")
    with pytest.raises(DurableResolveRefused):
        wrong_host.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []

    mismatch = ResolverTrustStore(tmp_path / "trust-2.sqlite3")
    mismatch.initialize()
    mismatch.enroll(
        host_id=RESOLVER,
        role="resolver",
        namespace=NAMESPACE,
        audience="other-audience",
        credential=RESOLVER_CREDENTIAL,
        expires_at=NOW + 1_000,
    )
    wrong_audience = _resolver(env, reader=reader, trust=mismatch)
    with pytest.raises(DurableResolveRefused):
        wrong_audience.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


class PinCatalog:
    def __init__(self, records: dict[str, TrustedOperationPin]) -> None:
        self.records = records

    def find(self, pin_reference: str) -> TrustedOperationPin | None:
        return self.records.get(pin_reference)


def _operation_pin(kind: str = "Function") -> tuple[TrustedOperationPin, OperationIdentity]:
    operation = OperationIdentity("route.summary", "1", kind)  # type: ignore[arg-type]
    artifact = b"actual route summary handler bytes"
    child = b"actual route dependency bytes"
    dependency = DependencyPin("shared.amount", "1", _digest(child))
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": operation.kind,
            },
            "artifact_digest": _digest(artifact),
            "dependencies": [
                {
                    "identity": dependency.identity,
                    "version": dependency.version,
                    "digest": dependency.digest,
                }
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return (
        TrustedOperationPin(
            operation=operation,
            manifest_bytes=manifest,
            manifest_digest=_digest(manifest),
            artifact_bytes=artifact,
            artifact_digest=_digest(artifact),
            dependencies=(dependency,),
            dependency_artifacts=((dependency.identity, dependency.version, child),),
        ),
        operation,
    )


def test_exact_operation_pin_is_verified_before_the_provider(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    pin, operation = _operation_pin()
    accepted = _resolver(env, reader=reader, operation=operation, pins=PinCatalog({PIN: pin}))

    resolved = accepted.resolve(
        locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
    )
    assert resolved.key == "C-1"
    calls = len(reader.calls)

    wrong_pin, _ = _operation_pin("Action")
    wrong = _resolver(env, reader=reader, operation=operation, pins=PinCatalog({PIN: wrong_pin}))
    with pytest.raises(DurableResolveRefused):
        wrong.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    missing = _resolver(env, reader=reader, operation=operation, pins=PinCatalog({}))
    with pytest.raises(DurableResolveRefused):
        missing.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert len(reader.calls) == calls


def test_stale_only_after_authorization_and_current_state_contract(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    exact = _resolver(env, reader=reader)
    _advance_target(env.fixture.database, "C-1", revision=2, label="advanced-target")

    with pytest.raises(DurableTargetStale):
        exact.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    with pytest.raises(DurableResolveRefused):
        exact.resolve(
            locators["C-1"],
            snapshot=_snapshot(env),
            expected_definition=ROUTE_TARGET_KEY,
            revision="current",
        )

    tools = _resolve_tools(env, exact)
    stale = _dispatch(
        tools,
        env.session,
        LINK_DURABLE_RESOLVE_TOOL_NAME,
        {"definition": ROUTE_TARGET_KEY.identity, "locator": locators["C-1"]},
        call_id="stale",
    )
    assert stale.is_error is True
    assert stale.texts == ("durable target stale",)

    current_resolver = _resolver(env, reader=reader, allow_current_state=True)
    current = current_resolver.resolve(
        locators["C-1"],
        snapshot=_snapshot(env),
        expected_definition=ROUTE_TARGET_KEY,
        revision="current",
    )
    assert current.revision == 2
    assert dict(current.values) == {"label": "advanced-target", "rank": 2}

    calls = len(reader.calls)
    revoke(env.fixture.authority, "query", ROUTE_TARGET_KEY.identity, "read")
    with pytest.raises(DurableResolveRefused):
        exact.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert len(reader.calls) == calls


def test_missing_target_and_mapping_drift_refuse_without_retarget(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    resolver = _resolver(env, reader=reader)

    with sqlite3.connect(env.fixture.database) as connection:
        connection.execute("DELETE FROM route_middles WHERE target_id = 'C-1'")
        connection.execute("DELETE FROM route_targets WHERE id = 'C-1'")
        connection.commit()
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )

    target_binding = next(
        binding for binding in ROUTE_BINDINGS if binding.identity == ROUTE_TARGET_KEY.identity
    )
    drifted = replace(target_binding, columns=("label",))
    drifed_provider = SQLiteProvider(
        env.fixture.database,
        ROUTE_SESSION,
        tuple(
            drifted if binding.identity == ROUTE_TARGET_KEY.identity else binding
            for binding in ROUTE_BINDINGS
        ),
    )
    drifted_resolver = _resolver(env, reader=SQLiteExactReader(drifed_provider))
    with pytest.raises(DurableResolveRefused):
        drifted_resolver.resolve(
            locators["C-2"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )


def test_denied_projection_field_refuses_without_exact_provider_read(tmp_path: Path) -> None:
    env = _env(tmp_path)
    locators = _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    resolver = _resolver(env, reader=reader)

    revoke(env.fixture.authority, "projection", ROUTE_TARGET_KEY.identity, "rank")
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            locators["C-1"], snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []


def test_duplicate_exact_rows_and_replayed_handles_refuse(tmp_path: Path) -> None:
    env = _env(tmp_path)
    _locators(env)
    reader = CountingReader(SQLiteExactReader(env.fixture.provider))
    resolver = _resolver(env, reader=reader)

    with pytest.raises(DurableResolveRefused):
        resolver.resolve(
            "not-a-locator", snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY
        )
    assert reader.calls == []

    page = _dispatch(
        env.issue_tools,
        env.session,
        LINK_QUERY_TOOL_NAME,
        {
            "source": ROUTE_SOURCE_KEY.identity,
            "links": ["children", "target"],
            "limit": 1,
            "count": False,
        },
        call_id="ephemeral",
    )
    handle = cast(list[dict[str, str]], _body(page)["rows"])[0]["handle"]
    with pytest.raises(DurableResolveRefused):
        resolver.resolve(handle, snapshot=_snapshot(env), expected_definition=ROUTE_TARGET_KEY)
    assert reader.calls == []
