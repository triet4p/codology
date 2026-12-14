"""Process-separated SQLite smoke lane for durable host resolution.

Run from the repository root with ``uv run python tests/run_durable_process.py``.
The two workers receive only generated lab credentials and the locator envelope;
there is no external credential or user-provisioning dependency.
"""

from __future__ import annotations

import gc
import hashlib
import hmac
import inspect
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from host_s9_support import (
    CHANNEL,
    CHILD,
    FUNCTION_KEY,
    ROUTE_TARGET_KEY,
    HostRouteSummary,
    RouteTarget,
    build,
    open_session,
)
from key_lifecycle_support import lifecycle_registry

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.errors import CodologyError
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.read.authority import HostReadAuthority
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.read.governed_read import GovernedReader
from codology.host.read.link import HostLinkReadToolset
from codology.host.read.link_contract import LinkReadResource
from codology.host.read.operation_pin import (
    DependencyPin,
    OperationIdentity,
    TrustedOperationPin,
    resolve_operation_pin,
)
from codology.model.snapshot import DefinitionKey
from codology.read.exact_read import ExactRowReader
from codology.read.query import QueryRow
from codology.read.typed_object import KeyEntry
from examples.governed_read import model as domain_model
from examples.governed_read import wiring as domain_wiring
from examples.governed_read.mapping import bindings_for

_NAMESPACE = "durable-runner-namespace"
_AUDIENCE = "resolver-host-b"
_HOST_NAMESPACE = "durable-runner-host-namespace"
_PIN = "durable-runner-operation-pin"
_DEFAULT_PIN = "durable-runner-default-pin"
_NOW = 2_000_000_000.0
_TRUST_ROOT = b"durable-runner-lab-trust-root-2026"
C2 = "C-2"
_TRUSTED_FUNCTION_ARTIFACT_DIGEST = (
    "sha256:f305977f82cbe91248f639a21bef4396db24cdd0e31c0ce9a0abff427161301a"
)


class _PinCatalog:
    """Host-owned catalog with exact and optional valid-default artifacts."""

    def __init__(
        self,
        reference: str,
        pin: TrustedOperationPin | None,
        *,
        default_reference: str | None = None,
        default_pin: TrustedOperationPin | None = None,
    ) -> None:
        self._reference = reference
        self._pin = pin
        self._default_reference = default_reference
        self._default_pin = default_pin

    def find(self, pin_reference: str) -> TrustedOperationPin | None:
        if pin_reference == self._reference:
            return self._pin
        if pin_reference == self._default_reference:
            return self._default_pin
        return None


class _ObservedExactReader:
    """Count exact-reader calls without changing the production reader behavior."""

    def __init__(self, reader: ExactRowReader) -> None:
        self._reader = reader
        self.provider_reads = 0

    def read_exact(
        self,
        definition: DefinitionKey,
        key: str,
        *,
        tenant: str,
        scope: str,
        fields: tuple[str, ...],
    ) -> QueryRow[object] | None:
        self.provider_reads += 1
        return self._reader.read_exact(definition, key, tenant=tenant, scope=scope, fields=fields)


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _trusted_function_pin() -> tuple[OperationIdentity, TrustedOperationPin]:
    operation = OperationIdentity(FUNCTION_KEY.identity, FUNCTION_KEY.version, "Function")
    artifact = inspect.getsource(HostRouteSummary).encode("utf-8")
    artifact_digest = _digest(artifact)
    if artifact_digest != _TRUSTED_FUNCTION_ARTIFACT_DIGEST:
        raise RuntimeError("trusted Function artifact digest changed")
    manifest = json.dumps(
        {
            "format": "codology.operation-pin/1",
            "operation": {
                "identity": operation.identity,
                "version": operation.version,
                "kind": operation.kind,
            },
            "artifact_digest": artifact_digest,
            "dependencies": [],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return operation, TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest,
        manifest_digest=_digest(manifest),
        artifact_bytes=artifact,
        artifact_digest=artifact_digest,
        dependencies=(),
        dependency_artifacts=(),
    )


def _domain_operation_pin(
    spec: domain_model.DomainSpec,
) -> tuple[OperationIdentity, TrustedOperationPin] | None:
    if spec.name == "library":
        operation = OperationIdentity(
            domain_model.SUMMARY.identity, domain_model.SUMMARY.version, "Function"
        )
        artifact_type = domain_model.LibrarySummary
        closure_types = (
            domain_model.Member,
            domain_model.Loan,
            domain_model.Reservation,
            domain_model.Book,
        )
        trusted = {
            "guide.library_summary": (
                "sha256:4488e9c6266a61ca13b79c1cbc0e359f8906f22d652301dc1975ff0d6aa3bcc4"
            ),
            "guide.library_member": (
                "sha256:add4ec324d32b5be4e45204d8d89184d259b3ecb7fb2976e014f78fafdfbade4"
            ),
            "guide.library_loan": (
                "sha256:993481f7f5a0f497da408e2d0b22b83f52b833160c9e59450bf60d9a22f16501"
            ),
            "guide.library_reservation": (
                "sha256:12cca3382ad2d925ecded213535ee1a0e44fb65dad92efd55668fbd61330f023"
            ),
            "guide.library_book": (
                "sha256:c666f233de7692f85cf261f5db31480ae898f07d98c934f7eea4de8efe51eefe"
            ),
        }
    elif spec.name == "procurement-finance":
        operation = OperationIdentity(
            domain_model.FINANCE_ROUTE_SUMMARY.identity,
            domain_model.FINANCE_ROUTE_SUMMARY.version,
            "Function",
        )
        artifact_type = domain_model.FinanceRouteSummary
        closure_types = (domain_model.FinanceBudgetPool,)
        trusted = {
            "finance.budget_capacity_summary": (
                "sha256:78aff7996a3161cf80fbc5385bcb4accbb1955b537683157ef32a4efdc09fde7"
            ),
            "finance.budget_pool": (
                "sha256:1f9bee9e9a6007d1b81762777831fffd947b2b7e7da267ecc8596225462d3cd2"
            ),
        }
    else:
        return None
    artifact = inspect.getsource(artifact_type).encode("utf-8")
    artifact_digest = _digest(artifact)
    if artifact_digest != trusted[operation.identity]:
        raise RuntimeError("trusted domain operation artifact digest changed")
    dependencies: list[DependencyPin] = []
    dependency_artifacts: list[tuple[str, str, bytes]] = []
    for dependency_type in closure_types:
        content = inspect.getsource(dependency_type).encode("utf-8")
        digest = _digest(content)
        if digest != trusted[cast(str, dependency_type.identity)]:
            raise RuntimeError("trusted domain dependency artifact digest changed")
        dependencies.append(
            DependencyPin(
                cast(str, dependency_type.identity), cast(str, dependency_type.version), digest
            )
        )
        dependency_artifacts.append(
            (cast(str, dependency_type.identity), cast(str, dependency_type.version), content)
        )
    ordered_dependencies = tuple(sorted(dependencies))
    ordered_artifacts = tuple(sorted(dependency_artifacts))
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
                {
                    "identity": dependency.identity,
                    "version": dependency.version,
                    "digest": dependency.digest,
                }
                for dependency in ordered_dependencies
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return operation, TrustedOperationPin(
        operation=operation,
        manifest_bytes=manifest,
        manifest_digest=_digest(manifest),
        artifact_bytes=artifact,
        artifact_digest=artifact_digest,
        dependencies=ordered_dependencies,
        dependency_artifacts=ordered_artifacts,
    )


def _observer(database: Path, locator_db: Path, locator: str) -> dict[str, object]:
    """Read fixture and lifecycle state through independent SQLite connections."""
    with closing(sqlite3.connect(database)) as connection:
        row = connection.execute(
            "SELECT id, tenant, scope, version, label, rank FROM route_targets WHERE id = ?",
            (C2,),
        ).fetchone()
    with closing(sqlite3.connect(locator_db)) as connection:
        record = connection.execute(
            "SELECT record_id, state FROM durable_locator_lifecycle WHERE record_id = ?",
            (locator,),
        ).fetchone()
    return {
        "target_present": row is not None,
        "target_revision": row[3] if row is not None else None,
        "target_projection": {"label": row[4], "rank": row[5]} if row else None,
        "locator_record_present": record is not None,
        "locator_status": record[1] if record else None,
    }


def _worker(payload: Mapping[str, object]) -> dict[str, object]:
    """Execute one host role in this process from generated, run-local config."""
    role = payload.get("role")
    root = Path(cast(str, payload["root"]))
    run_token = cast(str, payload["run_token"])
    marker = root / ".run-token"
    if not marker.is_file() or marker.read_text(encoding="utf-8") != run_token:
        raise RuntimeError("worker target is not owned by this run")
    trust_path = Path(cast(str, payload["trust_path"]))
    locator_path = Path(cast(str, payload["locator_path"]))
    trust = ResolverTrustStore(trust_path)
    store = SQLiteDurableLocatorStore(locator_path, namespace_id=_NAMESPACE, trust_root=_TRUST_ROOT)
    host_root = root / ("host-a" if role in ("issuer", "issuer-restart") else "host-b")
    if role in ("issuer", "provision-resolver"):
        host_root.mkdir(parents=True)
    if role not in ("issuer", "issuer-restart", "provision-resolver", "resolver"):
        raise ValueError("unsupported worker role")
    fixture = build(host_root, create=role not in ("issuer-restart", "resolver"))
    if role == "provision-resolver":
        return {"host_provisioned": True}
    session = open_session(fixture.authority)
    if role == "issuer-restart":
        trust.issuer_configuration(
            cast(str, payload["issuer_credential"]),
            namespace=_NAMESPACE,
            now=_NOW,
        )
        tools = HostLinkReadToolset(fixture.link_contract)
        tools.bind(session.ticket, child=CHILD, channel=CHANNEL, policy=session.policy)
        page = GovernedReader(tools, session.grants).read(
            DefinitionKey("conformance.route_source", "1.0.0"),
            links=("children", "target"),
            count=True,
        )
        return {"keys": [row.key for row in page.rows], "count": page.count}
    if role == "issuer":
        issuer = HostDurableLocatorIssuer(
            store,
            trust,
            namespace_id=_NAMESPACE,
            issuer_credential=cast(str, payload["issuer_credential"]),
            host_namespace=_HOST_NAMESPACE,
            lineage="runner-lineage",
            pin_reference=_PIN,
            clock=lambda: _NOW,
        )
        tools = HostLinkReadToolset(fixture.link_contract, durable_issuer=issuer)
        tools.bind(session.ticket, child=CHILD, channel=CHANNEL, policy=session.policy)
        reader = GovernedReader(tools, session.grants)
        source = DefinitionKey("conformance.route_source", "1.0.0")
        links = ("children", "target")
        explicit = reader.read(source, links=links, limit=1, count=True)
        explicit_next = reader.read(
            source, links=links, limit=1, count=True, cursor=explicit.next_cursor
        )
        discovered = reader.read(source, target=ROUTE_TARGET_KEY, limit=1, count=True)
        page = reader.issue(source, operation_ref="runner-page", links=links, count=True)
        locator = page.rows[0].locator
        transfer_key = (root / "shared" / "transfer.key").read_bytes()
        envelope = {
            "locator": locator,
            "mac": hmac.new(transfer_key, locator.encode(), hashlib.sha256).hexdigest(),
        }
        return {
            "envelope": envelope,
            "count": page.count,
            "explicit": {
                "keys": [row.key for row in explicit.rows],
                "next_keys": [row.key for row in explicit_next.rows],
                "count": explicit.count,
                "next_count": explicit_next.count,
                "has_cursor": explicit.next_cursor is not None,
            },
            "discovered": {
                "keys": [row.key for row in discovered.rows],
                "count": discovered.count,
            },
        }
    if role != "resolver":
        raise ValueError("unsupported worker role")
    operation, pin = _trusted_function_pin()
    contract = DurableResolveContract(
        authority=fixture.read_authority,
        keys=fixture.key_registry,
        reader=SQLiteExactReader(fixture.provider),
        resources=(DurableResolveResource(ROUTE_TARGET_KEY, RouteTarget, ("label", "rank")),),
        operation=operation,
        pins=_PinCatalog(_PIN, pin),
    )
    resolver = HostDurableLocatorResolver(
        contract,
        store,
        trust,
        namespace_id=_NAMESPACE,
        host_id="resolver-host-b",
        resolver_credential=cast(str, payload["resolver_credential"]),
        host_namespace=_HOST_NAMESPACE,
        pin_reference=_PIN,
        clock=lambda: _NOW,
    )
    tools = HostLinkReadToolset(fixture.link_contract, durable_resolver=resolver)
    tools.bind(session.ticket, child=CHILD, channel=CHANNEL, policy=session.policy)
    reader = GovernedReader(tools, session.grants)
    envelope = cast(dict[str, str], payload["envelope"])
    transfer_key = (root / "shared" / "transfer.key").read_bytes()
    unsigned = envelope["locator"].encode()
    if not hmac.compare_digest(
        envelope["mac"], hmac.new(transfer_key, unsigned, hashlib.sha256).hexdigest()
    ):
        raise PermissionError("authenticated locator transfer rejected")
    resolved = reader.resolve_durable(ROUTE_TARGET_KEY, envelope["locator"])
    missing_contract = DurableResolveContract(
        authority=fixture.read_authority,
        keys=fixture.key_registry,
        reader=SQLiteExactReader(fixture.provider),
        resources=(DurableResolveResource(ROUTE_TARGET_KEY, RouteTarget, ("label", "rank")),),
        operation=operation,
        pins=_PinCatalog(_PIN, None),
    )
    missing_resolver = HostDurableLocatorResolver(
        missing_contract,
        store,
        trust,
        namespace_id=_NAMESPACE,
        host_id="resolver-host-b",
        resolver_credential=cast(str, payload["resolver_credential"]),
        host_namespace=_HOST_NAMESPACE,
        pin_reference=_PIN,
        clock=lambda: _NOW,
    )
    missing_tools = HostLinkReadToolset(fixture.link_contract, durable_resolver=missing_resolver)
    missing_tools.bind(session.ticket, child=CHILD, channel=CHANNEL, policy=session.policy)
    missing_reader = GovernedReader(missing_tools, session.grants)
    try:
        missing_reader.resolve_durable(ROUTE_TARGET_KEY, envelope["locator"])
        missing_pin_refused = False
    except CodologyError as refusal:
        missing_pin_refused = refusal.code.value == "DENIED" and refusal.phase.value == "read"
    return {
        "definition": resolved.definition.identity,
        "key": resolved.key,
        "revision": resolved.revision,
        "projection": dict(resolved.fields),
        "fresh_ref": cast(object, resolved.ref) is not None,
        "missing_exact_pin_refused": missing_pin_refused,
    }


def _domain_worker(payload: Mapping[str, object]) -> dict[str, object]:
    role = cast(str, payload["role"])
    root = Path(cast(str, payload["root"]))
    run_token = cast(str, payload["run_token"])
    marker = root / ".run-token"
    if not marker.is_file() or marker.read_text(encoding="utf-8") != run_token:
        raise RuntimeError("domain worker target is not owned by this run")
    spec = domain_model.DOMAINS[cast(str, payload["domain"])]
    layout = cast(str, payload["layout"])
    host_label = cast(str, payload.get("host_label", ""))
    side = "a" if role in ("domain-issuer", "domain-issue-existing", "domain-restart") else "b"
    host_name = (
        f"{spec.name}-{host_label}-host-{side}" if host_label else f"{spec.name}-host-{side}"
    )
    host_root = root / host_name
    create = role in ("domain-issuer", "domain-provision-resolver")
    tenant = cast(str, payload.get("tenant", domain_wiring.TENANT))
    scope = cast(str, payload.get("scope", domain_wiring.SCOPE))
    resolver_host_id = cast(str, payload.get("resolver_host_id", "resolver-host-b"))
    trust = ResolverTrustStore(Path(cast(str, payload["trust_path"])))
    locator_path = Path(cast(str, payload["locator_path"]))
    store = SQLiteDurableLocatorStore(
        locator_path,
        namespace_id=_NAMESPACE,
        trust_root=_TRUST_ROOT,
    )
    pin_bundle = _domain_operation_pin(spec)
    pin_operation, issuer_pin = pin_bundle if pin_bundle is not None else (None, None)
    issuer: HostDurableLocatorIssuer | None = None
    if role in ("domain-issuer", "domain-issue-existing", "domain-key-lifecycle"):
        issuer = HostDurableLocatorIssuer(
            store,
            trust,
            namespace_id=_NAMESPACE,
            issuer_credential=cast(str, payload["issuer_credential"]),
            host_namespace=_HOST_NAMESPACE,
            lineage=cast(str, payload.get("lineage", f"runner-{spec.name}")),
            pin_reference=_PIN,
            operation=pin_operation,
            pins=_PinCatalog(_PIN, issuer_pin) if issuer_pin is not None else None,
            clock=lambda: _NOW,
        )

    observed_reader: _ObservedExactReader | None = None

    def resolver_factory(
        authority: HostReadAuthority,
        provider: SQLiteProvider,
        resources: tuple[LinkReadResource, ...],
        keys: HostKeyRegistry,
    ) -> HostDurableLocatorResolver:
        nonlocal observed_reader
        target = next(resource for resource in resources if resource.definition == spec.target)
        operation, pin = pin_bundle if pin_bundle is not None else (None, None)
        observed_reader = _ObservedExactReader(SQLiteExactReader(provider))
        pin_mode = cast(str, payload.get("pin_mode", "exact"))
        pins = (
            _PinCatalog(
                _PIN,
                None if pin_mode == "missing" else pin,
                default_reference=_DEFAULT_PIN,
                default_pin=pin,
            )
            if pin is not None
            else None
        )
        contract = DurableResolveContract(
            authority=authority,
            reader=observed_reader,
            keys=keys,
            resources=(
                DurableResolveResource(target.definition, target.target, target.projection),
            ),
            operation=operation,
            pins=pins,
        )
        return HostDurableLocatorResolver(
            contract,
            store,
            trust,
            namespace_id=_NAMESPACE,
            host_id=resolver_host_id,
            resolver_credential=cast(str, payload["resolver_credential"]),
            host_namespace=_HOST_NAMESPACE,
            pin_reference=_PIN,
            clock=lambda: _NOW,
        )

    host = domain_wiring.build(
        host_root,
        spec,
        layout=layout,
        durable_issuer=issuer,
        durable_resolver_factory=resolver_factory if role == "domain-resolver" else None,
        create=create,
        tenant=tenant,
        scope=scope,
    )
    if role == "domain-provision-resolver":
        return {"host_provisioned": True}
    result: dict[str, object] = {}
    if role == "domain-key-lifecycle":
        key = cast(str, payload["lifecycle_key"])
        entry = KeyEntry(spec.target, tenant, key)
        lifecycle = cast(str, payload["lifecycle"])
        if lifecycle not in ("retired", "purged"):
            raise ValueError("unsupported key lifecycle scenario")
        lifecycle_registry(host.key_registry).retire(entry, expected_revision=1)
        if lifecycle == "purged":
            if spec.name == "procurement-finance":
                with closing(sqlite3.connect(host.database)) as connection:
                    connection.execute("PRAGMA foreign_keys = ON")
                    connection.execute(
                        "DELETE FROM procurement_orders WHERE tenant = ? AND scope = ?",
                        (tenant, scope),
                    )
                    connection.execute(
                        "DELETE FROM finance_budgets WHERE tenant = ? AND scope = ?",
                        (tenant, scope),
                    )
                    connection.execute(
                        "DELETE FROM finance_budget_pools WHERE tenant = ? AND scope = ?",
                        (tenant, scope),
                    )
                    connection.commit()
            lifecycle_registry(host.key_registry).purge(entry)
        result = {"lifecycle": lifecycle}
        if lifecycle == "retired":

            def _record_count() -> int:
                with closing(sqlite3.connect(locator_path)) as connection:
                    return int(
                        connection.execute(
                            "SELECT count(*) FROM durable_locator_record"
                        ).fetchone()[0]
                    )

            before = _record_count()
            read_page = host.reader.read(spec.source, links=spec.links, count=True)
            issue_page = host.reader.issue(
                spec.source,
                operation_ref=f"lifecycle-{lifecycle}",
                links=spec.links,
                count=True,
            )
            result["read_empty"] = (
                not read_page.rows and read_page.count == 0 and read_page.next_cursor is None
            )
            result["issue_empty"] = (
                not issue_page.rows and issue_page.count == 0 and issue_page.next_cursor is None
            )
            result["records_unchanged"] = _record_count() == before
    if role == "domain-key-lifecycle":
        return result
    if role == "domain-restart":
        page = host.reader.read(spec.source, links=spec.links, count=True)
        trust.issuer_configuration(
            cast(str, payload["issuer_credential"]),
            namespace=_NAMESPACE,
            now=_NOW,
        )
        return {"keys": [row.key for row in page.rows], "count": page.count}
    if role in ("domain-issuer", "domain-issue-existing"):
        page = host.reader.read(spec.source, links=spec.links, count=True)
        durable = host.reader.issue(
            spec.source,
            operation_ref=f"runner-{cast(str, payload.get('lineage', spec.name))}",
            links=spec.links,
            count=True,
        )
        locator = durable.rows[0].locator
        transfer_key = (root / "shared" / "transfer.key").read_bytes()
        return {
            "envelope": {
                "locator": locator,
                "mac": hmac.new(transfer_key, locator.encode(), hashlib.sha256).hexdigest(),
            },
            "session_handle": page.rows[0].handle,
            "count": durable.count,
            "keys": [row.key for row in page.rows],
            "projection": dict(page.rows[0].fields),
        }
    if role != "domain-resolver":
        raise ValueError("unsupported domain worker role")
    envelope = cast(dict[str, str], payload["envelope"])
    transfer_key = (root / "shared" / "transfer.key").read_bytes()
    if not hmac.compare_digest(
        envelope["mac"],
        hmac.new(transfer_key, envelope["locator"].encode(), hashlib.sha256).hexdigest(),
    ):
        raise PermissionError("authenticated domain locator transfer rejected")
    if "session_handle" in payload:
        handle = cast(str, payload["session_handle"])
        handle_mac = cast(str, payload["session_handle_mac"])
        if not hmac.compare_digest(
            handle_mac, hmac.new(transfer_key, handle.encode(), hashlib.sha256).hexdigest()
        ):
            raise PermissionError("authenticated handle probe rejected")
        try:
            host.reader.resolve(spec.target, handle)
        except CodologyError as refusal:
            return {
                "refused": True,
                "code": refusal.code.value,
                "phase": refusal.phase.value,
                "handle_refused_in_fresh_process": True,
            }
        return {"refused": False, "handle_refused_in_fresh_process": False}
    operation, pin = pin_bundle if pin_bundle is not None else (None, None)
    default_pin_valid = False
    if cast(str, payload.get("pin_mode", "exact")) == "missing":
        if operation is None or pin is None:
            raise RuntimeError("missing-pin vector has no valid default operation artifact")
        catalog = _PinCatalog(_PIN, None, default_reference=_DEFAULT_PIN, default_pin=pin)
        default_pin_valid = (
            resolve_operation_pin(_DEFAULT_PIN, operation, catalog, required=True) is not None
        )
    expect_refusal = payload.get("expect_refusal") is True
    try:
        resolved = host.reader.resolve_durable(spec.target, envelope["locator"])
    except CodologyError as refusal:
        if not expect_refusal:
            raise
        return {
            "refused": True,
            "code": refusal.code.value,
            "phase": refusal.phase.value,
            "provider_reads": 0 if observed_reader is None else observed_reader.provider_reads,
            "default_pin_valid": default_pin_valid,
            "operation_pin_status": "verified" if pin_bundle is not None else "not applicable",
            "key_active_after_reopen": (
                host.key_registry.permits(spec.target, tenant, cast(str, payload["lifecycle_key"]))
                if payload.get("check_key_state") is True
                else None
            ),
        }
    if expect_refusal:
        return {
            "refused": False,
            "provider_reads": 0 if observed_reader is None else observed_reader.provider_reads,
            "default_pin_valid": default_pin_valid,
        }
    return {
        "definition": resolved.definition.identity,
        "key": resolved.key,
        "revision": resolved.revision,
        "projection": dict(resolved.fields),
        "fresh_ref": cast(object, resolved.ref) is not None,
        "operation_pin_status": "verified" if pin_bundle is not None else "not applicable",
        "provider_reads": 0 if observed_reader is None else observed_reader.provider_reads,
    }


def _sqlite_snapshot_digest(path: Path) -> str:
    """Hash every committed table row through a fresh read-only observer connection."""
    snapshot: list[tuple[str, list[tuple[object, ...]]]] = []
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA query_only = ON")
        names = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for (raw_name,) in names:
            name = str(raw_name)
            quoted = name.replace('"', '""')
            columns = [
                str(row[1])
                for row in connection.execute(f'PRAGMA table_info("{quoted}")').fetchall()
            ]
            order = ", ".join('"' + column.replace('"', '""') + '"' for column in columns)
            rows = connection.execute(f'SELECT * FROM "{quoted}" ORDER BY {order}').fetchall()
            snapshot.append((name, [tuple(row) for row in rows]))
    content = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return _digest(content)


def _domain_observer(payload: Mapping[str, object]) -> dict[str, object]:
    spec = domain_model.DOMAINS[cast(str, payload["domain"])]
    bindings = bindings_for(spec, cast(str, payload["layout"]))
    binding = next(item for item in bindings if item.identity == spec.target.identity)
    locator = cast(str, payload["locator"])
    store = SQLiteDurableLocatorStore(
        Path(cast(str, payload["locator_path"])),
        namespace_id=_NAMESPACE,
        trust_root=_TRUST_ROOT,
    )
    record = store.get(locator, namespace_id=_NAMESPACE, audience=_AUDIENCE)
    database = Path(cast(str, payload["database"]))
    columns = (
        binding.key_column,
        binding.version_column,
        binding.tenant_column,
        binding.scope_column,
        *binding.columns,
    )
    selected = ", ".join(f'"{column}"' for column in columns)
    with closing(sqlite3.connect(database)) as connection:
        row = connection.execute(
            f'SELECT {selected} FROM "{binding.table}" '
            f'WHERE "{binding.key_column}" = ? AND "{binding.tenant_column}" = ? '
            f'AND "{binding.scope_column}" = ?',
            (record.target.canonical_key, record.target.tenant, record.target.scope),
        ).fetchone()
        shadow_scope = payload.get("shadow_scope")
        shadow_target_present = None
        if isinstance(shadow_scope, str):
            shadow_target_present = (
                connection.execute(
                    f'SELECT 1 FROM "{binding.table}" '
                    f'WHERE "{binding.key_column}" = ? AND "{binding.tenant_column}" = ? '
                    f'AND "{binding.scope_column}" = ?',
                    (record.target.canonical_key, record.target.tenant, shadow_scope),
                ).fetchone()
                is not None
            )
    with closing(sqlite3.connect(Path(cast(str, payload["locator_path"])))) as connection:
        lifecycle = connection.execute(
            "SELECT state FROM durable_locator_lifecycle WHERE record_id = ?",
            (locator,),
        ).fetchone()
    return {
        "target_present": row is not None,
        "target_key": row[0] if row else None,
        "target_revision": row[1] if row else None,
        "target_projection": (
            dict(zip(spec.projection[spec.target.identity], row[4:], strict=True)) if row else None
        ),
        "shadow_target_present": shadow_target_present,
        "business_state_digest": _sqlite_snapshot_digest(database),
        "locator_state_digest": _sqlite_snapshot_digest(Path(cast(str, payload["locator_path"]))),
        "locator_status": lifecycle[0] if lifecycle else None,
    }


def _observer_worker(payload: Mapping[str, object]) -> dict[str, object]:
    root = Path(cast(str, payload["root"]))
    run_token = cast(str, payload["run_token"])
    marker = root / ".run-token"
    if not marker.is_file() or marker.read_text(encoding="utf-8") != run_token:
        raise RuntimeError("observer target is not owned by this run")
    if "domain" in payload:
        return _domain_observer(payload)
    return _observer(
        Path(cast(str, payload["database"])),
        Path(cast(str, payload["locator_path"])),
        cast(str, payload["locator"]),
    )


def _child(payload: Mapping[str, object], *, mode: str = "--worker") -> dict[str, object]:
    inherited = {
        name: os.environ[name]
        for name in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if name in os.environ
    }
    inherited["PYTHONPATH"] = os.pathsep.join(sys.path)
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), mode],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
        env=inherited,
    )
    if result.returncode:
        detail = result.stderr[-1000:].strip()
        raise RuntimeError(f"host worker failed ({result.returncode}): {detail}")
    decoded = json.loads(result.stdout)
    if not isinstance(decoded, dict):
        raise RuntimeError("host worker returned an invalid result")
    return cast(dict[str, object], decoded)


def _vector_suites() -> dict[str, dict[str, object]]:
    """Run the focused public API vectors that complement the process lane."""
    suites: dict[str, tuple[str, ...]] = {
        "typed-read-and-identity": (
            "tests/test_governed_read_surface.py",
            "tests/test_host_durable_resolve.py",
            "tests/test_exact_read.py",
            "tests/test_typed_object.py",
            "tests/test_value_codec.py",
            "tests/test_temporal_value_codec.py",
            "tests/test_host_keys.py",
            "tests/test_procurement_finance_integration.py",
        ),
        "governed-link-traversal": (
            "tests/test_governed_read_example.py",
            "tests/test_host_link_policy.py",
            "tests/test_link_discovery.py",
            "tests/test_link_traversal.py",
            "tests/test_link_query.py",
            "tests/test_link_execution.py",
            "tests/test_link_ri.py",
        ),
        "durable-trust-and-pin-refusal": (
            "tests/test_durable_locator.py",
            "tests/test_host_durable_locator.py",
            "tests/test_host_resolver_trust.py",
            "tests/test_host_operation_pin.py",
            "tests/test_host_durable_resolve.py",
        ),
    }
    environment = {
        name: os.environ[name]
        for name in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if name in os.environ
    }
    environment["PYTHONPATH"] = os.pathsep.join(sys.path)
    results: dict[str, dict[str, object]] = {}
    for name, paths in suites.items():
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", *paths],
            cwd=Path(__file__).resolve().parents[1],
            text=True,
            capture_output=True,
            check=False,
            timeout=180,
            env=environment,
        )
        summary = result.stdout.strip().splitlines()
        tail = summary[-1] if summary else ""
        status = "passed" if result.returncode == 0 and " passed" in tail else "failed"
        if result.returncode and "No module named 'pytest'" in result.stderr:
            status = "blocked"
        results[name] = {
            "status": status,
            "exit_code": result.returncode,
            "summary": tail,
            "files": list(paths),
        }
    return results


def _run_domain_lane(
    common: Mapping[str, object],
    domain: str,
    issuer_credential: str,
    resolver_credential: str,
    transfer_key: bytes,
    resolver_layout: str,
) -> dict[str, object]:
    expected = {
        "library": {
            "keys": ["B-2", "B-1"],
            "target_key": "B-2",
            "projection": {"label": "manual-v2", "rank": 4},
        },
        "clinic": {
            "keys": ["F-1", "F-2"],
            "target_key": "F-1",
            "projection": {"label": "finding-one", "rank": 1},
        },
        "procurement-finance": {
            "keys": ["POOL-1"],
            "target_key": "POOL-1",
            "projection": {"label": "central-fund", "capacity": 1200},
        },
    }[domain]
    lane = {**common, "domain": domain}
    issued = _child(
        {
            **lane,
            "role": "domain-issuer",
            "layout": "primary",
            "issuer_credential": issuer_credential,
        }
    )
    restarted = _child(
        {
            **lane,
            "role": "domain-restart",
            "layout": "primary",
            "issuer_credential": issuer_credential,
        }
    )
    provisioned = _child({**lane, "role": "domain-provision-resolver", "layout": resolver_layout})
    envelope = cast(dict[str, str], issued["envelope"])
    locator = envelope["locator"]
    database = (
        Path(cast(str, common["root"])) / f"{domain}-host-b" / f"{domain}-{resolver_layout}.sqlite3"
    )
    observer_input = {
        **lane,
        "database": str(database),
        "layout": resolver_layout,
        "locator": locator,
    }
    before = _child(observer_input, mode="--observer")
    if not hmac.compare_digest(
        envelope["mac"],
        hmac.new(transfer_key, locator.encode(), hashlib.sha256).hexdigest(),
    ):
        raise PermissionError("provisioner rejected domain locator envelope")
    resolved = _child(
        {
            **lane,
            "role": "domain-resolver",
            "layout": resolver_layout,
            "resolver_credential": resolver_credential,
            "envelope": envelope,
        }
    )
    after = _child(observer_input, mode="--observer")
    observer_unchanged = before == after
    passed = (
        provisioned.get("host_provisioned") is True
        and issued.get("count") == len(expected["keys"])
        and issued.get("keys") == expected["keys"]
        and restarted == {"keys": expected["keys"], "count": len(expected["keys"])}
        and resolved.get("definition") == domain_model.DOMAINS[domain].target.identity
        and resolved.get("key") == expected["target_key"]
        and resolved.get("projection") == expected["projection"]
        and resolved.get("fresh_ref") is True
        and before.get("target_present") is True
        and before.get("target_key") == expected["target_key"]
        and before.get("target_projection") == expected["projection"]
        and before.get("locator_status") == "active"
        and observer_unchanged
    )
    return {
        "status": "passed" if passed else "failed",
        "domain": domain,
        "issuer_process_exited_and_restarted": True,
        "resolver_host_distinct": True,
        "issuer_layout": "primary",
        "resolver_layout": resolver_layout,
        "expected": expected,
        "observed": {
            "issuer_count": issued.get("count"),
            "issuer_keys": issued.get("keys"),
            "restart": restarted,
            "resolved": {
                key: resolved.get(key)
                for key in ("definition", "key", "revision", "projection", "fresh_ref")
            },
            "observer": after,
            "observer_unchanged": observer_unchanged,
        },
        "operation_pin_status": resolved.get("operation_pin_status"),
    }


def _run_domain_refusal_matrix(
    common: Mapping[str, object],
    issuer_credential: str,
    resolver_credential: str,
    transfer_key: bytes,
) -> list[dict[str, object]]:
    domain = "procurement-finance"
    spec = domain_model.DOMAINS[domain]
    base = {**common, "domain": domain, "layout": "primary"}
    root = Path(cast(str, common["root"]))

    def issue(
        *,
        host_label: str = "",
        tenant: str = domain_wiring.TENANT,
        scope: str = domain_wiring.SCOPE,
        lineage: str = "",
    ) -> dict[str, object]:
        return _child(
            {
                **base,
                "role": "domain-issuer" if host_label else "domain-issue-existing",
                "host_label": host_label,
                "tenant": tenant,
                "scope": scope,
                "issuer_credential": issuer_credential,
                "lineage": f"runner-{domain}-{lineage}" if lineage else f"runner-{domain}",
            }
        )

    def execute(
        name: str,
        issued: Mapping[str, object],
        *,
        expected_code: str = "DENIED",
        expected_provider_reads: int | None = 0,
        resolver_host_id: str = "resolver-host-b",
        resolver_credential: str = resolver_credential,
        resolver_label: str = "",
        pin_mode: str = "exact",
        lifecycle: str | None = None,
        session_handle: str | None = None,
        expected_target_present: bool = True,
        shadow_scope: str | None = None,
        check_key_state: bool = False,
        revoke_before_resolve: bool = False,
    ) -> dict[str, object]:
        envelope = cast(dict[str, str], issued["envelope"])
        locator = envelope["locator"]
        host_name = f"{domain}-{resolver_label}-host-b" if resolver_label else f"{domain}-host-b"
        database = root / host_name / f"{domain}-primary.sqlite3"
        if resolver_label:
            provisioned = _child(
                {
                    **base,
                    "role": "domain-provision-resolver",
                    "host_label": resolver_label,
                }
            )
            if provisioned.get("host_provisioned") is not True:
                raise RuntimeError("negative resolver fixture was not provisioned")
        if name == "stale-exact-revision":
            binding = next(
                item
                for item in bindings_for(spec, "primary")
                if item.identity == spec.target.identity
            )
            with closing(sqlite3.connect(database)) as connection:
                changed = connection.execute(
                    f'UPDATE "{binding.table}" SET "{binding.version_column}" = '
                    f'"{binding.version_column}" + 1 WHERE "{binding.key_column}" = ? '
                    f'AND "{binding.tenant_column}" = ? AND "{binding.scope_column}" = ?',
                    ("POOL-1", domain_wiring.TENANT, domain_wiring.SCOPE),
                ).rowcount
                connection.commit()
            if changed != 1:
                raise RuntimeError("stale fixture target was not updated exactly once")
        prepared: Mapping[str, object] | None = None
        if lifecycle is not None:
            prepared = _child(
                {
                    **base,
                    "role": "domain-key-lifecycle",
                    "host_label": resolver_label,
                    "lifecycle": lifecycle,
                    "lifecycle_key": "POOL-1",
                    "issuer_credential": issuer_credential,
                }
            )
            if prepared.get("lifecycle") != lifecycle:
                raise RuntimeError("target lifecycle setup did not complete")
        observer_input = {
            **base,
            "database": str(database),
            "locator": locator,
        }
        if shadow_scope is not None:
            observer_input["shadow_scope"] = shadow_scope
        before = _child(observer_input, mode="--observer")
        if revoke_before_resolve:
            ResolverTrustStore(Path(cast(str, common["trust_path"]))).revoke(resolver_host_id)
        resolver_payload: dict[str, object] = {
            **base,
            "role": "domain-resolver",
            "host_label": resolver_label,
            "resolver_host_id": resolver_host_id,
            "resolver_credential": resolver_credential,
            "envelope": envelope,
            "expect_refusal": True,
            "pin_mode": pin_mode,
            "check_key_state": check_key_state,
            "lifecycle_key": "POOL-1",
        }
        if session_handle is not None:
            resolver_payload["session_handle"] = session_handle
            resolver_payload["session_handle_mac"] = hmac.new(
                transfer_key, session_handle.encode(), hashlib.sha256
            ).hexdigest()
        outcome = _child(resolver_payload)
        after = _child(observer_input, mode="--observer")
        provider_reads = outcome.get("provider_reads")
        observer_unchanged = before == after
        passed = (
            outcome.get("refused") is True
            and outcome.get("code") == expected_code
            and outcome.get("phase") == "read"
            and (expected_provider_reads is None or provider_reads == expected_provider_reads)
            and before.get("target_present") is expected_target_present
            and before.get("locator_status") == "active"
            and observer_unchanged
        )
        if lifecycle == "retired" and prepared is not None:
            passed = (
                passed
                and prepared.get("read_empty") is True
                and prepared.get("issue_empty") is True
                and prepared.get("records_unchanged") is True
            )
        if shadow_scope is not None:
            passed = passed and before.get("shadow_target_present") is True
        if pin_mode == "missing":
            passed = passed and outcome.get("default_pin_valid") is True
        if check_key_state:
            passed = passed and outcome.get("key_active_after_reopen") is False
        if session_handle is not None:
            passed = passed and outcome.get("handle_refused_in_fresh_process") is True
        return {
            "id": name,
            "status": "passed" if passed else "failed",
            "expected": {
                "public_code": expected_code,
                "phase": "read",
                "provider_reads": expected_provider_reads,
                "target_present": expected_target_present,
            },
            "observed": {
                "refused": outcome.get("refused"),
                "public_code": outcome.get("code"),
                "phase": outcome.get("phase"),
                "provider_reads": provider_reads,
                "default_pin_valid": outcome.get("default_pin_valid"),
                "handle_refused_in_fresh_process": outcome.get("handle_refused_in_fresh_process"),
                "key_active_after_reopen": outcome.get("key_active_after_reopen"),
                "lifecycle_read_empty": (None if prepared is None else prepared.get("read_empty")),
                "lifecycle_issue_empty": (
                    None if prepared is None else prepared.get("issue_empty")
                ),
                "lifecycle_records_unchanged": (
                    None if prepared is None else prepared.get("records_unchanged")
                ),
                "target_present": before.get("target_present"),
                "shadow_target_present": before.get("shadow_target_present"),
                "business_state_unchanged": (
                    before.get("business_state_digest") == after.get("business_state_digest")
                ),
                "locator_state_unchanged": (
                    before.get("locator_state_digest") == after.get("locator_state_digest")
                ),
                "observer_unchanged": observer_unchanged,
            },
        }

    revoked_credential = secrets.token_urlsafe(32)
    revoked_host = "resolver-host-b-revoked"
    ResolverTrustStore(Path(cast(str, common["trust_path"]))).enroll(
        host_id=revoked_host,
        role="resolver",
        namespace=_NAMESPACE,
        audience=_AUDIENCE,
        credential=revoked_credential,
        expires_at=_NOW + 1000,
    )
    results = [
        execute(
            "wrong-tenant-canary",
            issue(
                lineage="wrong-tenant-canary", host_label="wrong-tenant-a", tenant="tenant-canary"
            ),
        ),
        execute(
            "wrong-scope-canary",
            issue(lineage="wrong-scope-canary", host_label="wrong-scope-a", scope="scope-canary"),
            expected_target_present=False,
            shadow_scope=domain_wiring.SCOPE,
        ),
        execute(
            "revoked-resolver-enrollment",
            issue(lineage="revoked-resolver-enrollment"),
            resolver_host_id=revoked_host,
            resolver_credential=revoked_credential,
            revoke_before_resolve=True,
        ),
        execute(
            "stale-exact-revision",
            issue(lineage="stale-exact-revision"),
            expected_code="CONFLICT",
            expected_provider_reads=1,
            resolver_label="stale",
        ),
        execute(
            "missing-exact-pin-valid-default",
            issue(lineage="missing-exact-pin-valid-default"),
            pin_mode="missing",
        ),
    ]
    handle_issued = issue(lineage="prior-session-handle")
    session_handle = handle_issued.get("session_handle")
    if not isinstance(session_handle, str) or not session_handle:
        raise RuntimeError("issuer did not produce a session-bound host handle")
    results.append(
        execute(
            "prior-session-handle",
            handle_issued,
            expected_provider_reads=None,
            session_handle=session_handle,
        )
    )
    results.append(
        execute(
            "retired-target",
            issue(lineage="retired-target"),
            lifecycle="retired",
            check_key_state=True,
            resolver_label="retired",
        )
    )
    results.append(
        execute(
            "purged-target",
            issue(lineage="purged-target"),
            lifecycle="purged",
            resolver_label="purged",
            expected_target_present=False,
            check_key_state=True,
        )
    )
    return results


def run() -> dict[str, object]:
    """Provision two hosts, transfer an authenticated locator, and observe state."""
    scratch = Path.cwd() / ".tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="codology-durable-", dir=scratch))
    run_token = secrets.token_urlsafe(24)
    run_id = secrets.token_hex(12)
    (root / ".run-token").write_text(run_token, encoding="utf-8")
    try:
        trust_path = root / "shared" / "trust.sqlite3"
        locator_path = root / "shared" / "locators.sqlite3"
        trust_path.parent.mkdir(parents=True)
        transfer_key = secrets.token_bytes(32)
        (trust_path.parent / "transfer.key").write_bytes(transfer_key)
        trust = ResolverTrustStore(trust_path)
        trust.initialize()
        issuer_credential = secrets.token_urlsafe(32)
        resolver_credential = secrets.token_urlsafe(32)
        trust.enroll(
            host_id="issuer-host-a",
            role="issuer",
            namespace=_NAMESPACE,
            audience=_AUDIENCE,
            credential=issuer_credential,
            expires_at=_NOW + 1000,
        )
        trust.enroll(
            host_id="resolver-host-b",
            role="resolver",
            namespace=_NAMESPACE,
            audience=_AUDIENCE,
            credential=resolver_credential,
            expires_at=_NOW + 1000,
        )
        SQLiteDurableLocatorStore(
            locator_path, namespace_id=_NAMESPACE, trust_root=_TRUST_ROOT
        ).initialize()
        common: dict[str, object] = {
            "root": str(root),
            "trust_path": str(trust_path),
            "locator_path": str(locator_path),
            "run_token": run_token,
        }
        issued = _child({**common, "role": "issuer", "issuer_credential": issuer_credential})
        restarted = _child(
            {
                **common,
                "role": "issuer-restart",
                "issuer_credential": issuer_credential,
            }
        )
        provisioned = _child({**common, "role": "provision-resolver"})
        envelope = cast(dict[str, str], issued["envelope"])
        locator = envelope["locator"]
        observer_input: dict[str, object] = {
            **common,
            "database": str(root / "host-b" / "routes.sqlite3"),
            "locator": locator,
        }
        observer_before = _child(observer_input, mode="--observer")
        broker_mac = hmac.new(
            transfer_key, envelope["locator"].encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(envelope["mac"], broker_mac):
            raise PermissionError("provisioner rejected locator envelope")
        resolved = _child(
            {
                **common,
                "role": "resolver",
                "resolver_credential": resolver_credential,
                "envelope": envelope,
            }
        )
        observer_after = _child(observer_input, mode="--observer")
        domain_transfers = (
            _run_domain_lane(
                common,
                "library",
                issuer_credential,
                resolver_credential,
                transfer_key,
                "remapped",
            ),
            _run_domain_lane(
                common,
                "clinic",
                issuer_credential,
                resolver_credential,
                transfer_key,
                "primary",
            ),
            _run_domain_lane(
                common,
                "procurement-finance",
                issuer_credential,
                resolver_credential,
                transfer_key,
                "primary",
            ),
        )
        domain_transfers_passed = all(lane["status"] == "passed" for lane in domain_transfers)
        refusal_matrix = _run_domain_refusal_matrix(
            common, issuer_credential, resolver_credential, transfer_key
        )
        refusal_statuses = {cast(str, vector["status"]) for vector in refusal_matrix}
        refusal_matrix_passed = bool(refusal_matrix) and refusal_statuses == {"passed"}
        observer = observer_after
        vectors = _vector_suites()
        vector_statuses = {cast(str, result["status"]) for result in vectors.values()}
        vectors_passed = bool(vectors) and vector_statuses == {"passed"}
        observer_unchanged = all(
            observer_before.get(field) == observer_after.get(field)
            for field in (
                "target_present",
                "target_revision",
                "target_projection",
                "locator_record_present",
                "locator_status",
            )
        )
        passed = (
            provisioned.get("host_provisioned") is True
            and observer_unchanged
            and domain_transfers_passed
            and refusal_matrix_passed
            and restarted.get("count") == 2
            and restarted.get("keys") == ["C-2", "C-1"]
            and issued.get("count") == 2
            and issued.get("explicit")
            == {
                "keys": ["C-2"],
                "next_keys": ["C-1"],
                "count": 2,
                "next_count": 2,
                "has_cursor": True,
            }
            and issued.get("discovered") == {"keys": ["C-2"], "count": 2}
            and resolved.get("definition") == ROUTE_TARGET_KEY.identity
            and resolved.get("key") == C2
            and resolved.get("projection") == {"label": "second-target", "rank": 1}
            and resolved.get("fresh_ref") is True
            and observer["target_present"] is True
            and observer["locator_record_present"] is True
            and observer["locator_status"] == "active"
            and resolved.get("missing_exact_pin_refused") is True
        )
        return {
            "status": (
                "passed"
                if passed and vectors_passed and refusal_matrix_passed
                else "blocked"
                if "blocked" in vector_statuses or "blocked" in refusal_statuses
                else "failed"
                if not passed or "failed" in vector_statuses
                else "blocked"
            ),
            "profile": "M2-process-separated-sqlite-smoke",
            "run_id": run_id,
            "domains": [
                "conformance-route",
                "governed-read-library",
                "governed-read-clinic",
                "procurement-finance-versioned-route",
            ],
            "backend": "file-backed-sqlite",
            "fixture": "conformance-route-sqlite-v1",
            "runtime": {
                "python": sys.version.split()[0],
                "sqlite": sqlite3.sqlite_version,
            },
            "source": {
                "runner_digest": _digest(Path(__file__).read_bytes()),
                "function_artifact_digest": _TRUSTED_FUNCTION_ARTIFACT_DIGEST,
            },
            "issuer_process_exited_before_resolve": True,
            "resolver_host_distinct": True,
            "issuer_restarted_before_host_b_resolve": True,
            "scenario": "authorized-exact-resolve",
            "expected": {
                "definition": ROUTE_TARGET_KEY.identity,
                "key": C2,
                "revision": 1,
                "projection": {"label": "second-target", "rank": 1},
            },
            "observed": {
                "issuer_restart": {
                    "count": restarted.get("count"),
                    "keys": restarted.get("keys"),
                },
                "issued_count": issued.get("count"),
                "resolved": {
                    key: resolved.get(key)
                    for key in (
                        "definition",
                        "key",
                        "revision",
                        "projection",
                        "fresh_ref",
                        "missing_exact_pin_refused",
                    )
                },
                "observer": observer,
                "observer_unchanged": observer_unchanged,
                "routes": {
                    "explicit": issued.get("explicit"),
                    "discovered": issued.get("discovered"),
                },
            },
            "domain_transfers": list(domain_transfers),
            "refusal_matrix": refusal_matrix,
            "vector_suites": vectors,
            "limitations": [
                "cross-process lanes cover real Library (standard to remapped), Clinic and "
                "versioned Procurement/Finance PurchaseOrder→Budget→BudgetPool routes; "
                "refusal suites "
                "run the named A1-A4 vectors",
                "operation pins are checked from exact Library and Finance fixture source/artifact "
                "closures; Clinic has no operation pin requirement",
                "direct wrong-tenant, stale, lifecycle, revoked and prior-session vectors run in "
                "distinct child processes with independent before/after observer digests; field/"
                "hop negatives stay in focused public-boundary suites",
                "the process boundary is not OS isolation",
                "M3 installed-wheel and production claims are not made",
            ],
        }
    finally:
        gc.collect()
        shutil.rmtree(root, ignore_errors=False)


def main() -> int:
    if len(sys.argv) == 2 and sys.argv[1] in ("--worker", "--observer"):
        payload = json.load(sys.stdin)
        if sys.argv[1] == "--observer":
            handler = _observer_worker
        else:
            role = cast(str, payload.get("role", ""))
            handler = _domain_worker if role.startswith("domain-") else _worker
        print(json.dumps(handler(cast(Mapping[str, object], payload))))
        return 0
    try:
        result = run()
    except (OSError, ModuleNotFoundError, subprocess.TimeoutExpired) as error:
        result = {
            "status": "blocked",
            "profile": "M2-process-separated-sqlite-smoke",
            "reason": type(error).__name__,
        }
    except Exception as error:
        result = {
            "status": "failed",
            "profile": "M2-process-separated-sqlite-smoke",
            "reason": type(error).__name__,
        }
    print(json.dumps(result, sort_keys=True))
    return {"passed": 0, "failed": 1, "blocked": 2}[cast(str, result["status"])]


if __name__ == "__main__":
    raise SystemExit(main())
